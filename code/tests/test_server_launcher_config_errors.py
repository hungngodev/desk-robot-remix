"""Malformed local fleet configuration must stop the launcher cleanly."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("content", [None, b'robots = [', b'\xff'])
def test_invalid_fleet_file_reports_cli_error(tmp_path, content):
    config = tmp_path / "fleet.toml"
    if content is not None:
        config.write_bytes(content)
    result = subprocess.run(
        [sys.executable, str(ROOT / "laptop/server/run_server.py"), "--config", str(config)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 2
    assert "Cannot read fleet configuration" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize(("explicit", "missing"), [(False, False), (True, False), (True, True)])
def test_launcher_credentials_follow_selected_config_from_other_cwd(tmp_path, explicit, missing):
    config_dir = tmp_path / "fleet"
    config_dir.mkdir()
    config = config_dir / "local.toml"
    config.write_text('[[robots]]\nid = "robot-01"\ndevice_id = "head-01"\nvoice = "af_heart"\n')
    working = tmp_path / "unrelated"
    working.mkdir()
    # A malformed file or missing explicit file fails before using the installed server.
    credentials = config_dir / ("custom.env" if explicit else "local.env")
    if not missing:
        credentials.write_text("EXAMPLE=one\nEXAMPLE=two\n")
        credentials.chmod(0o600)
    args = [sys.executable, str(ROOT / "laptop/server/run_server.py"),
            "--config", "../fleet/local.toml"]
    if explicit:
        args.extend(["--secrets", "../fleet/custom.env"])
    result = subprocess.run(
        args, cwd=working, capture_output=True, text=True, timeout=10, check=False,
    )
    assert result.returncode == 2
    expected = (
        "The file specified with --secrets does not exist"
        if missing else "Credential file contains a malformed or duplicate entry"
    )
    assert expected in result.stderr
    assert str(credentials) not in result.stderr
    assert "Traceback" not in result.stderr


@pytest.fixture
def launcher(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "drx1106_launcher", ROOT / "laptop/server/run_server.py",
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.syspath_prepend(str(ROOT / "laptop/src"))
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(("phase", "error"), [
    ("missing", "Create data/.config.yaml"),
    ("unreadable", "Cannot check data/.config.yaml"),
    ("auth", "requires device token authentication"),
    ("tts", "requires selected_module.TTS=CustomTTS"),
    ("overlay", "overlay out of date"),
    ("disappeared", "Cannot enter the installed Xiaozhi server directory"),
    ("app-error", None),
    ("valid", None),
    ("single-line-persona", None),
    ("multiline-persona", None),
    ("multiline-name", "Provisioned robot name cannot contain control characters"),
    ("nul-persona", "Provisioned robot persona cannot contain control characters"),
    ("cr-persona", "Provisioned robot persona cannot contain control characters"),
])
def test_launcher_preflight(launcher, tmp_path, monkeypatch, capsys, phase, error):
    server = tmp_path / "laptop/server/build/xiaozhi/main/xiaozhi-server"
    local = server / "data/.config.yaml"
    local.parent.mkdir(parents=True)
    settings = yaml.safe_load((ROOT / "config/xiaozhi.local.example.yaml").read_text())
    settings["server"]["auth_key"] = "x" * 40
    if phase == "auth":
        settings["server"]["auth"]["enabled"] = False
    if phase == "tts":
        settings["selected_module"]["TTS"] = "other"
    if phase != "missing":
        local.write_text(yaml.safe_dump(settings))
        local.chmod(0o600)
    fleet = tmp_path / "fleet.toml"
    # Configuration order need not match the order of either identity or voice.
    fleet_voices = [
        ("Pet-C", "head-04", "af_heart"),
        ("Pet-A", "head-02", "am_adam"),
        ("Unprovisioned", "", "am_michael"),
        ("Pet-D", "head-01", "af_nicole"),
        ("Pet-B", "head-03", "af_bella"),
    ]
    persona = "Nói tiếng Việt khi được hỏi.\nUse English when asked."
    fields = {
        "single-line-persona": 'name = "Píp"\npersona = "Nói tiếng Việt khi được hỏi."\n',
        "multiline-persona": f'name = "Píp"\npersona = """{persona}"""\n',
        "multiline-name": 'name = """Píp\nDot"""\n',
        "nul-persona": 'persona = "Nói tiếng Việt.\\u0000Use English."\n',
        "cr-persona": 'persona = "Nói tiếng Việt.\\rUse English."\n',
    }
    if phase in fields:
        fleet_voices = fleet_voices[:1]
    fleet.write_text("".join(
        f'[[robots]]\nid="{robot}"\ndevice_id="{head}"\nvoice="{voice}"\n'
        for robot, head, voice in fleet_voices
    ) + fields.get(phase, ""), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(launcher, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["run_server.py", "--config", str(fleet)])
    env = {"DESK_ROBOT_COORDINATOR_URL": "http://127.0.0.1:9876/"}
    monkeypatch.setattr(launcher.os, "environ", env)

    def verify(*_):
        if phase == "overlay":
            raise ValueError("overlay out of date")
        if phase == "disappeared":
            server.rename(tmp_path / "moved")

    overlay = SimpleNamespace(verify_installed_overlay=verify)
    monkeypatch.setitem(sys.modules, "install_overlay", overlay)
    def start_app(*args, **kwargs):
        assert json.loads(env["DESK_ROBOT_DEVICE_MAP"]) == {
            robot: head for robot, head, _ in fleet_voices if head
        }
        assert json.loads(env["DESK_ROBOT_NATIVE_VOICE_MAP"]) == {
            robot: voice for robot, head, voice in fleet_voices if head
        }
        if phase == "app-error":
            raise OSError("application failed")

    run = Mock(side_effect=start_app)
    monkeypatch.setattr(launcher.runpy, "run_path", run)
    if phase == "unreadable":
        monkeypatch.setattr(Path, "is_file", Mock(side_effect=PermissionError("private path")))
    if error:
        old_path = sys.path.copy()
        with pytest.raises(SystemExit) as exc:
            launcher.main()
        assert exc.value.code == 2
        diagnostic = capsys.readouterr().err
        assert error in diagnostic and "private path" not in diagnostic
        assert sys.path == old_path and Path.cwd() == tmp_path
        run.assert_not_called()
        return
    if phase == "app-error":
        with pytest.raises(OSError, match="application failed"):
            launcher.main()
    else:
        launcher.main()
    expected_characters = {}
    if phase in {"single-line-persona", "multiline-persona"}:
        if phase == "single-line-persona":
            persona = persona.splitlines()[0]
        expected_characters["Pet-C", "head-04"] = f"Robot name: Píp\nCharacter persona: {persona}"
    run.assert_called_once_with(
        str(server / "app.py"),
        run_name="__main__",
        init_globals={"_desk_voice_characters": expected_characters},
    )
    assert Path.cwd() == server and sys.path[0] == str(server)
    assert env["DESK_ROBOT_COORDINATOR_URL"] == "http://127.0.0.1:9876"


@pytest.mark.parametrize("device_id", [False, 0, None, [], {}])
def test_launcher_rejects_nonstring_unmapped_device(launcher, device_id):
    robots = [
        {"id": "robot-01", "device_id": "head-01", "voice": "af_heart"},
        {"id": "robot-02", "device_id": device_id, "voice": "af_bella"},
    ]
    with pytest.raises(ValueError, match="Provisioned robot needs an ID, device and Kokoro voice"):
        launcher.fleet_device_and_voice_maps(robots)


@pytest.mark.parametrize("bad_id", ["", " ", "../robot", "robot/01", "robot 01", "robot.01"])
def test_launcher_rejects_invalid_private_robot_ids(launcher, bad_id):
    robots = [{"id": bad_id, "device_id": "head-01", "voice": "af_heart"}]
    with pytest.raises(ValueError, match="Provisioned robot needs an ID, device and Kokoro voice"):
        launcher.fleet_device_and_voice_maps(robots)


def test_launcher_rejects_case_colliding_robot_ids(launcher):
    robots = [
        {"id": "Robot-01", "device_id": "head-01", "voice": "af_heart"},
        {"id": "robot-01", "device_id": "head-02", "voice": "af_bella"},
    ]
    with pytest.raises(ValueError, match="Xiaozhi device and robot identities must be unique"):
        launcher.fleet_device_and_voice_maps(robots)


@pytest.mark.parametrize(
    ("first_device", "second_device"),
    [
        ("AA:BB:CC:DD:EE:FF", "aa:bb:cc:dd:ee:ff"),
        ("aa:bb:cc:dd:ee:ff", "AA-BB-CC-DD-EE-FF"),
        ("aa:bb:cc:dd:ee:ff", "aabbccddeeff"),
        ("Head-01", "head-01"),
    ],
)
def test_launcher_rejects_normalized_device_collisions(launcher, first_device, second_device):
    robots = [
        {"id": "robot-01", "device_id": first_device, "voice": "af_heart"},
        {"id": "robot-02", "device_id": second_device, "voice": "af_bella"},
    ]
    with pytest.raises(ValueError, match="Xiaozhi device and robot identities must be unique"):
        launcher.fleet_device_and_voice_maps(robots)


@pytest.mark.parametrize("device_id", [
    " head-01", "head-01 ", "head 01", "head\t01", "head\n01", "head\u00a001",
])
def test_launcher_rejects_whitespace_in_copied_fleet(
    launcher, tmp_path, monkeypatch, capsys, device_id,
):
    fleet = tmp_path / "local.toml"
    example = (ROOT / "config/fleet.example.toml").read_text(encoding="utf-8")
    fleet.write_text(
        example.replace('device_id = ""', f'device_id = {json.dumps(device_id)}', 1),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", ["run_server.py", "--config", str(fleet)])
    monkeypatch.setattr(launcher.os, "environ", {})
    monkeypatch.setattr(launcher, "ROOT", tmp_path)
    with pytest.raises(SystemExit) as exc:
        launcher.main()
    assert exc.value.code == 2
    assert "Configured device_id must not contain whitespace" in capsys.readouterr().err
    assert "DESK_ROBOT_DEVICE_MAP" not in launcher.os.environ


@pytest.mark.parametrize("literal", ["Head_Mac-03", "head\x1c03"])
@pytest.mark.parametrize("unmapped", [{}, {"device_id": ""}])
def test_launcher_preserves_exact_routing_ids_and_unprovisioned_siblings(
    launcher, unmapped, literal,
):
    robots = [
        {"id": "Desk_Bot-01", "device_id": "AA:BB:CC:11:22:33", "voice": "af_heart"},
        {"id": "Desk_Bot-02", "voice": "af_bella", **unmapped},
        {"id": "Desk_Bot-03", "device_id": literal, "voice": "am_adam"},
    ]
    assert launcher.fleet_device_and_voice_maps(robots) == (
        {"Desk_Bot-01": "AA:BB:CC:11:22:33", "Desk_Bot-03": literal},
        {"Desk_Bot-01": "af_heart", "Desk_Bot-03": "am_adam"},
    )


def test_kokoro_voice_availability_probe_distinguishes_verified_missing_and_error(
    launcher, monkeypatch,
):
    """Verify #665: read-only GET /v1/audio/voices readiness helper."""
    seen_requests = []

    class FakeResp:
        def __init__(self, body, status=200):
            self._body = body
            self.status = status

        def read(self, _limit):
            return json.dumps(self._body).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    voices = {"robot-01": "af_heart", "robot-02": "am_adam"}

    monkeypatch.setattr(
        launcher.urllib.request,
        "urlopen",
        lambda req, timeout=2.0: (
            seen_requests.append((req.full_url, req.get_method(), req.get_header("Authorization")))
            or FakeResp({"voices": ["af_heart", {"id": "am_adam"}]})
        ),
    )
    ok = launcher.check_kokoro_voice_availability(voices, "http://127.0.0.1:8880", api_key="sec")
    assert ok["status"] == "verified" and ok["inventory_verified"] is True
    assert ok["missing_voices"] == []
    assert seen_requests[0][:2] == ("http://127.0.0.1:8880/v1/audio/voices", "GET")

    monkeypatch.setattr(
        launcher.urllib.request, "urlopen",
        lambda req, timeout=2.0: FakeResp({"voices": ["af_heart"]}),
    )
    missing = launcher.check_kokoro_voice_availability(voices, "http://127.0.0.1:8880")
    assert missing["status"] == "missing_voices" and missing["inventory_verified"] is False
    assert missing["missing_voices"] == ["am_adam"]

    monkeypatch.setattr(
        launcher.urllib.request, "urlopen",
        lambda req, timeout=2.0: FakeResp({"unexpected": 123}),
    )
    bad = launcher.check_kokoro_voice_availability(voices, "http://127.0.0.1:8880")
    assert bad["status"] == "malformed_response" and bad["inventory_verified"] is False

    monkeypatch.setattr(
        launcher.urllib.request, "urlopen",
        Mock(side_effect=TimeoutError("timed out")),
    )
    down = launcher.check_kokoro_voice_availability(voices, "http://127.0.0.1:8880")
    assert down["status"] == "unreachable" and down["inventory_verified"] is False
