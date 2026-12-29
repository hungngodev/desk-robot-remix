"""Offline commissioning of the first Sense head."""

import ipaddress
import os
import re
import tempfile
import tomllib
from pathlib import Path
from urllib.parse import urlparse

from .config import Settings, api_credentials, secret
from .private_files import is_head_token, read_private_env

_LAN = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def _head_url(value: str) -> str:
    try:
        address = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        address = None
    if address is None or not any(address in network for network in _LAN):
        raise ValueError("Use the Sense head's private LAN IPv4 address (--head-ip)")
    return f"http://{address}:8081"


def _station_mac(value: str) -> str:
    # Pinned Xiaozhi sends the station MAC in lowercase, with colons.
    mac = value.lower()
    if (
        not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", mac)
        or mac == "00:00:00:00:00:00"
        or int(mac[:2], 16) & 1
    ):
        raise ValueError("Set --device-id to the Sense Wi-Fi MAC (six colon-separated octets)")
    return mac


def pip_profile(head_ip: str, device_id: str) -> tuple[str, Settings]:
    """Render only validated address literals. Keep credentials in local.env."""
    profile = f'''mode = "hardware"

[[robots]]
id = "robot-01"
name = "Pip"
head_url = "{_head_url(head_ip)}"
device_id = "{_station_mac(device_id)}"
token_env = "DESK_ROBOT_HEAD_01_TOKEN"
voice = "af_heart"
persona = "You are Pip, a curious, observant desk companion."
motion_enabled = false
'''
    return profile, Settings.model_validate(tomllib.loads(profile))


def validate_pair_files(profile: Path, credentials: Path, settings: Settings) -> None:
    """Avoid rotating, shadowing or duplicating existing generated credentials."""
    if profile.exists() or profile.is_symlink():
        raise ValueError("Configuration already exists. Review it with desk-robot doctor.")
    if credentials.resolve() == profile.resolve():
        raise ValueError("Use separate files for --config and --secrets")
    values = read_private_env(credentials)
    seen = set()
    for name in settings.credential_env_names():
        token = values.get(name)
        if name in os.environ and os.environ[name] != token:
            raise ValueError(f"Unset the conflicting {name} before pairing")
        if token is None:
            continue
        if not is_head_token(token) or token in seen:
            raise ValueError("Pairing requires distinct, generated local credentials")
        seen.add(token)


def publish_profile(path: Path, profile: str) -> None:
    """Publish an owner-only TOML atomically, without replacing any existing entry."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent) as stream:
        stream.write(profile)
        stream.flush()
        os.fsync(stream.fileno())
        os.link(stream.name, path)


def validate_serve_profile(settings: Settings, *, implicit_config: bool) -> None:
    """Bare serve is the guided Unit 1 path. Explicit profiles also support fleets."""
    if settings.mode != "hardware":
        if implicit_config:
            raise ValueError("Use launch for the virtual pet or pass --config for a simulation")
        return
    if any(robot.motion_enabled for robot in settings.robots):
        raise ValueError("Set motion_enabled = false before starting hardware")
    if any(not robot.device_id for robot in settings.robots):
        raise ValueError("Set device_id for each paired head. Remove sample or unbuilt heads.")
    if implicit_config:
        if len(settings.robots) != 1:
            raise ValueError("Expected one paired head. Pass --config explicitly for a fleet.")
        robot = settings.robots[0]
        if _station_mac(robot.device_id) != robot.device_id:
            raise ValueError("Pair the Sense Wi-Fi station MAC as device_id in lowercase")
        if robot.head_url != _head_url(urlparse(robot.head_url).hostname or ""):
            raise ValueError("Use the paired Sense LAN head_url on port 8081")


def validate_serve_credentials(settings: Settings) -> None:
    """Check both sides of the Mac, Xiaozhi and Sense credential contract."""
    api_credentials(settings)
    if settings.mode == "hardware":
        secret(settings.speech_bridge_token_env)
        for robot in settings.robots:
            if not is_head_token(os.environ.get(robot.token_env, "")):
                raise ValueError(
                    f"Check {robot.token_env} against the head's private build settings"
                )
