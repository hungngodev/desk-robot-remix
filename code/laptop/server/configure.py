"""Write a private local-only provider configuration without printing credentials."""

import argparse
import ipaddress
import os
import secrets
import stat
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def load_local_template(path: Path) -> dict:
    """Reject malformed templates without including their contents in diagnostics."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ValueError("Cannot read local configuration template") from None
    server = data.get("server") if isinstance(data, dict) else None
    auth = server.get("auth") if isinstance(server, dict) else None
    if (
        not isinstance(auth, dict)
        or auth.get("enabled") is not True
        or auth.get("allowed_devices") != []
        or data.get("read_config_from_api") is not False
    ):
        raise ValueError(
            "Invalid local configuration template: require local device authentication"
        )
    port = server.setdefault("port", 8000)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid local configuration template: server.port must be 1 to 65535")
    # The pinned loader checks this URL before it merges local configuration.
    manager = data.get("manager-api", {})
    if not isinstance(manager, dict) or manager.get("url") not in (None, ""):
        raise ValueError("Local configuration template cannot use manager-api")
    return data


def enable_streaming_voice(config: dict, env: dict[str, str]) -> dict:
    """Select adapters already present in pinned xinnan Xiaozhi server.

    This uses upstream AliyunBLStreamASR and HuoshanDoubleStreamTTSV2.
    It does not add an audio transport or a native speech-to-speech model.
    Secrets stay in the local chmod 0600 YAML, never in the git repository.
    """
    keys = {
        "DASHSCOPE_API_KEY": "Aliyun realtime speech API key",
        "VOLCENGINE_TTS_APPID": "Volcengine speech app ID",
        "VOLCENGINE_TTS_ACCESS_TOKEN": "Volcengine speech token",
        "VOLCENGINE_TTS_SPEAKER": "an activated Volcengine speaker ID",
    }
    if not isinstance(env, dict):
        raise ValueError("Streaming profile needs a private environment mapping")
    missing = [
        key for key in keys if not isinstance(env.get(key), str) or not env[key].strip()
    ]
    if missing:
        raise ValueError(
            "Streaming profile needs private environment variables: "
            + ", ".join(missing)
        )
    if not isinstance(config, dict) or any(
        not isinstance(config.get(section), dict) for section in ("selected_module", "ASR", "TTS")
    ):
        raise ValueError("Streaming profile needs configuration mappings")
    config = dict(config)
    config["selected_module"] = dict(config["selected_module"])
    config["selected_module"]["ASR"] = "AliyunBLStreamASR"
    config["selected_module"]["TTS"] = "HuoshanDoubleStreamTTSV2"
    config["ASR"] = dict(config["ASR"])
    config["ASR"]["AliyunBLStreamASR"] = {
        "type": "aliyunbl_stream",
        "api_key": env["DASHSCOPE_API_KEY"].strip(),
        "model": "paraformer-realtime-v2",
        "format": "pcm",
        "sample_rate": 16000,
        "disfluency_removal_enabled": False,
        "semantic_punctuation_enabled": False,
        "max_sentence_silence": 800,
        "multi_threshold_mode_enabled": False,
        "punctuation_prediction_enabled": True,
        "inverse_text_normalization_enabled": True,
    }
    config["TTS"] = dict(config["TTS"])
    config["TTS"]["HuoshanDoubleStreamTTSV2"] = {
        "type": "huoshan_double_stream",
        "ws_url": "wss://openspeech.bytedance.com/api/v3/tts/bidirection",
        "appid": env["VOLCENGINE_TTS_APPID"].strip(),
        "access_token": env["VOLCENGINE_TTS_ACCESS_TOKEN"].strip(),
        "resource_id": "seed-tts-2.0",
        "speaker": env["VOLCENGINE_TTS_SPEAKER"].strip(),
        "enable_ws_reuse": True,
        "audio_params": {"speech_rate": 0, "loudness_rate": 0},
        "additions": {"post_process": {"pitch": 0}},
    }
    return config


def validate_selected_providers(data: dict, defaults_path: Path) -> None:
    """Resolve only the selected entries, without importing or launching providers."""
    try:
        defaults = yaml.safe_load(defaults_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ValueError("Cannot read installed Xiaozhi provider defaults") from None
    inherited = defaults.get("selected_module") if isinstance(defaults, dict) else None
    selected = data.get("selected_module", {})
    if not isinstance(inherited, dict) or not isinstance(selected, dict):
        raise ValueError("Xiaozhi selected_module must be a mapping")
    for role in ("VAD", "ASR", "LLM", "TTS", "Memory", "Intent"):
        name = selected.get(role, inherited.get(role))
        local, base = data.get(role, {}), defaults.get(role, {})
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"Invalid selected_module.{role}")
        if not isinstance(local, dict) or not isinstance(base, dict):
            raise ValueError(f"{role} providers must be a mapping")
        original = base.get(name)
        entry = local.get(name, original)
        if not isinstance(entry, dict):
            raise ValueError(f"Selected {role} provider must resolve to a mapping")
        # Xiaozhi inherits omitted fields, then uses the selected name if type is absent.
        fallback = original.get("type", name) if isinstance(original, dict) else name
        kind = entry.get("type", fallback)
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError(f"Invalid selected {role} provider type")


def write_private_config(target: Path, data: dict) -> None:
    """Publish complete YAML without replacing an existing configuration."""
    fd, temporary = tempfile.mkstemp(prefix=".configure-", dir=target.parent)
    try:
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                fd = -1  # The stream now owns the descriptor.
                yaml.safe_dump(data, stream, sort_keys=False)
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            if fd >= 0:
                os.close(fd)
        # A hard link publishes atomically and refuses to replace another writer.
        os.link(temporary, target)
    finally:
        os.unlink(temporary)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--server-ip", required=True)
    p.add_argument(
        "--streaming-profile", choices=["aliyun-volcengine"],
        help="Opt-in provider-backed streaming ASR/TTS; requires secret environment values"
    )
    args = p.parse_args()
    try:
        address = ipaddress.ip_address(args.server_ip)
    except ValueError:
        p.error("Use the Mac's reachable LAN IPv4 address")
    if (
        address.version != 4
        or address.is_loopback
        or address.is_unspecified
        or address.is_multicast
        or address.is_reserved
        or address in ipaddress.IPv4Network("0.0.0.0/8")
    ):
        p.error("Use the Mac's reachable LAN IPv4 address")
    try:
        data = load_local_template(ROOT / "config/xiaozhi.local.example.yaml")
    except ValueError as exc:
        p.error(str(exc))
    data["server"]["websocket"] = f"ws://{address}:{data['server']['port']}/xiaozhi/v1/"
    data["server"]["auth_key"] = secrets.token_urlsafe(32)
    if args.streaming_profile:
        try:
            data = enable_streaming_voice(data, dict(os.environ))
        except ValueError as exc:
            p.error(str(exc))
    target = ROOT / "laptop/server/build/xiaozhi/main/xiaozhi-server/data/.config.yaml"
    if not target.parent.parent.is_dir():
        p.error("Install the server overlay first")
    try:
        validate_selected_providers(data, target.parent.parent / "config.yaml")
    except ValueError as exc:
        p.error(str(exc))
    try:
        target.parent.mkdir(exist_ok=True)
    except FileExistsError:
        p.error("A non-directory entry occupies the installed Xiaozhi data path.")
    except OSError:
        p.error("Cannot create the installed Xiaozhi data directory; check build path permissions.")
    try:
        write_private_config(target, data)
    except FileExistsError:
        try:
            mode = target.lstat().st_mode
        except OSError:
            p.error(
                "Could not confirm what is at the private configuration path. No file was replaced."
            )
        if stat.S_ISDIR(mode):
            p.error("A directory occupies the private configuration path. No file was replaced.")
        if not stat.S_ISREG(mode):
            p.error(
                "The private configuration path is occupied by a non-regular entry. "
                "No file was replaced."
            )
        p.error(
            f"Private configuration already exists at {target}. Keep it in place. "
            "If the Mac's LAN address changed, see ../docs/guides/local-ai.md."
        )
    print(f"Private local provider settings created at {target}; credential hidden")


if __name__ == "__main__":
    main()
