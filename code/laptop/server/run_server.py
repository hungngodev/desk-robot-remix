"""Run an installed, overlaid Xiaozhi server with this project's private device mapping."""

import argparse
import json
import os
import re
import runpy
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]

# Standalone launcher uses Xiaozhi's interpreter, not the Mac package venv.
sys.path.insert(0, str(ROOT / "laptop/src"))
from desk_robot.fleet_identity import (  # noqa: E402
    device_identity_key,
    valid_unique_robot_ids,
)
from desk_robot.private_files import (  # noqa: E402
    is_private_robot_id,
    read_private_env,
    read_private_text,
)
from desk_robot.realtime_omni_protocol import coordinator_base_url  # noqa: E402


def fleet_device_and_voice_maps(robots: list[dict]) -> tuple[dict[str, str], dict[str, str]]:
    """Bind each native voice to a trusted configured Xiaozhi device."""
    devices: dict[str, str] = {}
    voices: dict[str, str] = {}
    seen_device_keys: set[str] = set()
    for robot in robots:
        if not isinstance(robot, dict):
            raise ValueError("Each fleet robot needs an object config")
        device = robot.get("device_id", "")
        if device == "":
            continue  # Unprovisioned siblings do not own a live voice.
        robot_id = robot.get("id")
        voice = robot.get("voice")
        if (not is_private_robot_id(robot_id)
                or not isinstance(device, str) or not device.strip()
                or not isinstance(voice, str)
                or re.fullmatch(r"[a-z]{2}_[a-z][a-z0-9_]{0,31}", voice) is None):
            raise ValueError("Provisioned robot needs an ID, device and Kokoro voice")
        # Python also treats U+001C..U+001F as spaces; the Mac device field does not.
        if re.fullmatch(r"[\S\x1c-\x1f]+", device) is None:
            raise ValueError("Configured device_id must not contain whitespace")
        assert isinstance(robot_id, str)
        device_key = device_identity_key(device)
        if (not valid_unique_robot_ids([*devices.keys(), robot_id])
                or device_key in seen_device_keys):
            raise ValueError("Xiaozhi device and robot identities must be unique")
        if voice in voices.values():
            raise ValueError("Provisioned Xiaozhi fleet voices must be distinct")
        seen_device_keys.add(device_key)
        devices[robot_id] = device
        voices[robot_id] = voice
    if not devices:
        raise ValueError("Enter at least the first head's Xiaozhi device ID")
    return devices, voices


def fleet_character_map(robots: list[dict]) -> dict[tuple[str, str], str]:
    """Extract trusted pet display names and personas for provisioned heads."""
    characters: dict[tuple[str, str], str] = {}
    for robot in robots:
        if not isinstance(robot, dict) or robot.get("device_id", "") == "":
            continue
        robot_id = robot.get("id")
        if not is_private_robot_id(robot_id):
            raise ValueError("Provisioned robot needs an ID, device and Kokoro voice")
        assert isinstance(robot_id, str)
        lines = []
        for label, field in (("Robot name", "name"), ("Character persona", "persona")):
            value = robot.get(field)
            if value is None:
                continue
            if not isinstance(value, str):
                raise ValueError(f"Provisioned robot {field} must be a string")
            cleaned = value.strip()
            # Persona is prompt text, not a single-line display name.
            allowed_controls = "\t\n" if field == "persona" else "\t"
            if any(ord(ch) < 32 and ch not in allowed_controls for ch in cleaned):
                raise ValueError(f"Provisioned robot {field} cannot contain control characters")
            if cleaned:
                lines.append(f"{label}: {cleaned}")
        if lines:
            characters[robot_id, robot["device_id"]] = "\n".join(lines)
    return characters


def verified_xiaozhi_auth_config(path: Path) -> None:
    """Refuse native pet identity if upstream could bypass device token auth.

    Pinned Xiaozhi WebSocketServer._handle_auth accepts unsigned device IDs
    when auth.enabled is false or the ID is whitelisted. The Mac voice and
    private MCP mapping assumes that device IDs were token authenticated.
    Check the effective local config before any server or pet is registered.
    """
    try:
        config = yaml.safe_load(read_private_text(path))
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ValueError("Cannot verify private Xiaozhi authentication config") from None
    if not isinstance(config, dict) or config.get("read_config_from_api") is not False:
        raise ValueError("Fleet Xiaozhi must use verified local server config")
    manager = config.get("manager-api", {})
    if not isinstance(manager, dict) or manager.get("url") not in (None, ""):
        raise ValueError("Fleet Xiaozhi local server cannot use manager-api")
    server = config.get("server")
    if not isinstance(server, dict):
        raise ValueError("Private Xiaozhi server settings missing")
    auth = server.get("auth")
    if not isinstance(auth, dict) or auth.get("enabled") is not True:
        raise ValueError("Fleet Xiaozhi requires device token authentication")
    # The upstream whitelist deliberately bypasses token checks even when
    # auth.enabled is true. It cannot authorize a private fleet head.
    if auth.get("allowed_devices") != []:
        raise ValueError("Fleet Xiaozhi must disable device auth whitelist")
    key = server.get("auth_key")
    if (not isinstance(key, str) or len(key.strip()) < 32
            or key == "LOCAL_RANDOM_SECRET"):
        raise ValueError("Set a private non-placeholder Xiaozhi auth_key")


def verified_xiaozhi_fleet_tts_config(path: Path) -> None:
    """Reject cloud streaming TTS profiles for the configured fleet."""
    try:
        config = yaml.safe_load(read_private_text(path))
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ValueError("Cannot verify private Xiaozhi TTS config") from None
    selected = config.get("selected_module") if isinstance(config, dict) else None
    tts = selected.get("TTS") if isinstance(selected, dict) else None
    if tts != "CustomTTS":
        raise ValueError(
            "Fleet Xiaozhi requires selected_module.TTS=CustomTTS (local Kokoro); "
            "cloud streaming profiles are isolated single-head benchmarks only"
        )


def _extract_voice_names(payload: object) -> set[str] | None:
    items = payload.get("voices") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return None
    names: set[str] = set()
    for item in items:
        if isinstance(item, str) and item.strip():
            names.add(item.strip())
        elif isinstance(item, dict):
            name = item.get("id") if isinstance(item.get("id"), str) else item.get("name")
            if isinstance(name, str) and name.strip():
                names.add(name.strip())
    return names


def check_kokoro_voice_availability(
    voices: dict[str, str],
    base_url: str,
    *,
    api_key: str = "",
    timeout_s: float = 2.0,
) -> dict[str, object]:
    """Read-only GET /v1/audio/voices readiness probe for provisioned robots."""
    url = base_url.strip().rstrip("/")
    if not url:
        return {
            "config_valid": bool(voices),
            "inventory_verified": False,
            "status": "unreachable",
            "missing_voices": [],
            "per_robot": {r: {"voice": v, "available": None} for r, v in voices.items()},
        }
    headers = {"Accept": "application/json"}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    req = urllib.request.Request(f"{url}/v1/audio/voices", headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if getattr(resp, "status", 200) != 200:
                raise ValueError("Non-200 voice inventory status")
            payload = json.loads(resp.read(262_144).decode("utf-8"))
    except (OSError, TimeoutError, UnicodeDecodeError, ValueError, urllib.error.URLError):
        return {
            "config_valid": bool(voices),
            "inventory_verified": False,
            "status": "unreachable",
            "missing_voices": [],
            "per_robot": {r: {"voice": v, "available": None} for r, v in voices.items()},
        }
    available = _extract_voice_names(payload)
    if available is None:
        return {
            "config_valid": bool(voices),
            "inventory_verified": False,
            "status": "malformed_response",
            "missing_voices": [],
            "per_robot": {r: {"voice": v, "available": None} for r, v in voices.items()},
        }
    per_robot = {r: {"voice": v, "available": v in available} for r, v in voices.items()}
    missing = sorted(v for r, v in voices.items() if v not in available)
    return {
        "config_valid": bool(voices),
        "inventory_verified": not missing,
        "status": "missing_voices" if missing else "verified",
        "missing_voices": missing,
        "per_robot": per_robot,
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=ROOT / "config/local.toml")
    p.add_argument("--secrets", type=Path,
                   help="Private credentials file (default: local.env beside --config)")
    args = p.parse_args()
    try:
        with args.config.open("rb") as source:
            config = tomllib.load(source)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        p.error("Cannot read fleet configuration; check the path and UTF-8 TOML syntax")
    try:
        secrets_path = args.secrets
        if secrets_path is None:
            secrets_path = args.config.resolve().with_name("local.env")
        try:
            credentials = read_private_env(secrets_path, missing_ok=args.secrets is None)
        except FileNotFoundError:
            p.error("The file specified with --secrets does not exist")
        except OSError:
            p.error("Cannot read private credentials; check the selected path and permissions")
        mapping, voices = fleet_device_and_voice_maps(config["robots"])
        characters = fleet_character_map(config["robots"])
        for key, value in credentials.items():
            os.environ.setdefault(key, value)
        coordinator_url = coordinator_base_url()
    except (OSError, KeyError, TypeError, ValueError) as exc:
        p.error(str(exc))
    os.environ["DESK_ROBOT_DEVICE_MAP"] = json.dumps(mapping)
    os.environ["DESK_ROBOT_NATIVE_VOICE_MAP"] = json.dumps(voices)
    os.environ["DESK_ROBOT_COORDINATOR_URL"] = coordinator_url
    server = ROOT / "laptop/server/build/xiaozhi/main/xiaozhi-server"
    local_config = server / "data/.config.yaml"
    try:
        config_is_file = local_config.is_file()
    except OSError:
        p.error("Cannot check data/.config.yaml; check the server directory permissions")
    if not config_is_file:
        p.error("Create data/.config.yaml using config/xiaozhi.local.example.yaml first")
    try:
        verified_xiaozhi_auth_config(local_config)
        verified_xiaozhi_fleet_tts_config(local_config)
        from install_overlay import verify_installed_overlay

        verify_installed_overlay(
            ROOT / "upstream/xiaozhi-esp32-server", server.parent.parent,
        )
    except ValueError as exc:
        p.error(str(exc))
    try:
        os.chdir(server)
    except OSError:
        p.error("Cannot enter the installed Xiaozhi server directory; check path and permissions")
    sys.path.insert(0, str(server))
    runpy.run_path(str(server / "app.py"), run_name="__main__",
                   init_globals={"_desk_voice_characters": characters})


if __name__ == "__main__":
    main()
