import asyncio
import configparser
import json
import shlex
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import RawTestServer
from desk_robot.config import ConfigurationError, load_settings
from desk_robot.fleet_identity import device_identity_key, valid_unique_robot_ids

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT.parent / "docs/guides/five-robots.md"


@pytest.mark.parametrize("legacy", [False, True])
async def test_guide_curl_exit_status_and_json(legacy):
    guide = GUIDE.read_text(encoding="utf-8")
    commands = [
        block.split("\n```", 1)[0].replace("\\\n", "")
        for block in guide.split("```sh\n")[1:] if block.startswith("curl ")
    ]
    base = "http://127.0.0.1:8765"
    read = "/v1/pet/robot-01/memories?limit=12"
    assert len(commands) == 3  # Read and share must be separate copyable blocks.
    assert any(f"{q}{base}{read}{q}" in commands[0] for q in "'\"")
    assert "`-fsS`" in guide
    curl = shutil.which("curl")
    if not curl:
        pytest.skip("curl not installed")
    version = subprocess.check_output([curl, "-q", "--version"], timeout=5).split()[1]
    if not legacy and tuple(map(int, version.split(b".")[:2])) < (7, 76):
        pytest.skip("--fail-with-body requires curl 7.76+")

    async def echo(request):
        return web.json_response([request.method, request.raw_path], status=status)

    share = ["-H", "Content-Type: application/json", "-d",
             '{"to_robot":"robot-03","event_id":"<existing-event-id>"}']
    routes = [(read, [], []), ("/v1/pet/robot-01/share", ["-X", "POST"], share),
              ("/v1/conversation/stop", ["-X", "POST"], [])]
    async with RawTestServer(echo, host="127.0.0.1") as server:
        for command, (path, method, data) in zip(commands, routes, strict=True):
            # Validate the full argument list before replay; never evaluate guide shell code.
            args = shlex.split(command)
            assert args == [
                "curl", "--fail-with-body", "-sS", *method, base + path,
                "-H", "Authorization: Bearer $DESK_ROBOT_API_TOKEN", *data,
            ]
            args[args.index(base + path)] = str(server.make_url(path))
            args[args.index("-H") + 1] = "Authorization: Bearer synthetic"
            if legacy:
                args[1:3] = ["-fsS"]
            for status in (200, 403, 404, 422):
                result = await asyncio.to_thread(
                    subprocess.run, [curl, "-q", *args[1:]], env={"NO_PROXY": "*"},
                    capture_output=True, timeout=5,
                )
                assert result.returncode == (0 if status == 200 else 22), result.stderr
                if legacy and status != 200:
                    assert not result.stdout
                else:
                    assert json.loads(result.stdout) == ["POST" if method else "GET", path]


def test_guide_identity_table_matches_hardware_examples():
    guide = GUIDE.read_text(encoding="utf-8")
    rows = [
        tuple(cell.strip().strip("`") for cell in line.split("|")[1:-1])
        for line in guide.splitlines()
        if line.startswith("| robot-")
    ]
    assert [row[0] for row in rows] == [f"robot-{i:02}" for i in range(1, 6)]
    for example in ("fleet.example.toml", "fleet.hardware.example.toml", "robots.example.toml"):
        with (ROOT / "config" / example).open("rb") as stream:
            robots = tomllib.load(stream)["robots"]
        assert rows == [
            (
                robot["id"],
                robot["name"],
                robot["token_env"],
                robot["voice"],
                robot["personality_profile"],
            )
            for robot in robots
        ], example
    with (ROOT / "config/fleet.simulation.toml").open("rb") as stream:
        sim_robots = tomllib.load(stream)["robots"]
    assert all("personality_profile" not in robot for robot in sim_robots)
    assert "defaults to `balanced`" in guide


def test_hardware_template_leaves_optical_paw_reactions_unconfigured():
    settings = load_settings(ROOT / "config/fleet.hardware.example.toml")
    for robot in settings.robots:
        assert robot.paw_contact_ir_raw_threshold is None
        assert "paw_contact_interactions_qualified" not in robot.model_fields_set


def test_hardware_template_uses_selected_station_soil_pin():
    template = (ROOT / "config/fleet.hardware.example.toml").read_text(encoding="utf-8")
    station = ROOT / "firmware/room_station"
    profiles = configparser.ConfigParser(interpolation=None)
    profiles.read(station / "platformio.ini")
    guide = station / "README.md"
    selected = guide.read_text(encoding="utf-8").split("## Legacy Feather wiring reference", 1)[0]
    assert guide.relative_to(ROOT.parent).as_posix() in template
    assert profiles["platformio"]["default_envs"] in template
    for label in ("XIAO nRF52840", "A0 = D0 / P0.02"):
        assert label in selected and label in template
    assert "owned Feather" not in template and "D14" not in template
    config = tomllib.loads(template)
    assert config["room_station_enabled"] is config["room_station_context_enabled"] is False


@pytest.mark.parametrize("ids", [
    ["robot-01", "ROBOT-01"], ["robot-01", " robot-02"], ["COM1"], ["a" * 41],
])
def test_documented_robot_id_rejections(ids):
    assert not valid_unique_robot_ids(ids)


def test_documented_robot_id_acceptance():
    assert valid_unique_robot_ids(["Pip_01", "robot-02", "A" * 40])


def _copy_fleet(tmp_path, device_id):
    template = (ROOT / "config/fleet.example.toml").read_text(encoding="utf-8")
    config = tmp_path / "local.toml"
    config.write_text(
        template.replace('device_id = ""', f"device_id = {json.dumps(device_id)}", 1),
        encoding="utf-8",
    )
    return config


@pytest.mark.parametrize("device_id", [" Head-A", "Head-A ", "Head A", "Head\tA", "Head\u00a0A"])
def test_copied_fleet_rejects_whitespace_before_collision_check(tmp_path, device_id):
    config = _copy_fleet(tmp_path, device_id)
    with pytest.raises(ConfigurationError, match=r"robots\.0\.device_id"):
        load_settings(config)


def test_copied_fleet_preserves_exact_device_id_and_unbuilt_siblings(tmp_path):
    robots = load_settings(_copy_fleet(tmp_path, "Head-A")).robots
    assert [robot.device_id for robot in robots] == ["Head-A", "", "", "", ""]
    assert not any(robot.motion_enabled for robot in robots)


@pytest.mark.parametrize("device_id", [
    "AABBCCDDEEFF", "aa:bb:cc:dd:ee:ff", "AA-BB-CC-DD-EE-FF", " aabbccddeeff ",
])
def test_documented_device_id_collision_keys(device_id):
    assert device_identity_key(device_id) == "aabbccddeeff"


def test_documented_non_mac_device_id_collision_keys():
    assert device_identity_key(" Sense-Pip ") == "sense-pip"
    assert device_identity_key("sensepip") != device_identity_key("sense-pip")


def test_five_robots_guide_states_selected_stepper_profile_and_valid_links():
    import re

    from handbook_links import _assert_local_link

    opening = GUIDE.read_text(encoding="utf-8").split("## ", 1)[0]
    for token in ("28BYJ-48", "ULN2003", "esp32_full", "cutoff"):
        assert token in opening
    assert "not** selected" in opening or "not selected" in opening

    for target in re.findall(r"\]\(([^)\n]+)\)", GUIDE.read_text(encoding="utf-8")):
        if not target.startswith(("http://", "https://")):
            _assert_local_link(GUIDE, target)
