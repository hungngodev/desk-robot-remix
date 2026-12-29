"""Exercise Pip commissioning with a fresh checkout layout and no hardware."""

import json
import stat
import sys

import pytest
from desk_robot import cli
from desk_robot.config import load_settings
from desk_robot.private_files import read_private_env

PAIR = ("pair", "--head-ip", "10.0.4.32", "--device-id", "84:FC:E6:12:34:56")


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli.os, "environ", cli.os.environ.copy())
    for name in (
        "DESK_ROBOT_API_TOKEN", "DESK_ROBOT_TOOL_TOKEN",
        "DESK_ROBOT_SPEECH_TOKEN", "DESK_ROBOT_HEAD_01_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "config/local.toml"


def invoke(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["desk-robot", *args])
    cli.main()


def test_preview_and_pair_one_pip_without_network(checkout, monkeypatch, capsys):
    def no_network(*args, **kwargs):
        pytest.fail("Pairing attempted to contact a device")

    monkeypatch.setattr(cli.socket, "socket", no_network)
    invoke(monkeypatch, *PAIR, "--check-only")
    assert json.loads(capsys.readouterr().out)["check_only"] is True
    assert not checkout.parent.exists()

    invoke(monkeypatch, *PAIR)
    output = capsys.readouterr()
    settings = load_settings(checkout)
    assert settings.mode == "hardware"
    robot, = settings.robots
    assert (robot.id, robot.name) == ("robot-01", "Pip")
    assert robot.head_url == "http://10.0.4.32:8081"
    assert robot.device_id == "84:fc:e6:12:34:56"
    assert not robot.motion_enabled and robot.motor_backend is None
    credentials = checkout.with_name("local.env")
    for path in (checkout, credentials):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    tokens = read_private_env(credentials)
    assert set(tokens) == set(settings.credential_env_names())
    assert len(set(tokens.values())) == 4
    for token in tokens.values():
        assert token not in output.out + output.err + checkout.read_text()


def test_bare_serve_never_falls_back_to_the_example(checkout, monkeypatch, capsys):
    checkout.parent.mkdir()
    example = checkout.with_name("robots.example.toml")
    example.write_text('mode = "hardware"\n[[robots]]\nid = "robot-01"\nname = "Pip"\n'
                       'token_env = "DESK_ROBOT_HEAD_01_TOKEN"\nvoice = "af_heart"\n')
    monkeypatch.setattr(
        cli, "_run_uvicorn_server", lambda *a, **kw: pytest.fail("served fake profile"),
    )
    with pytest.raises(SystemExit) as exc:
        invoke(monkeypatch, "serve")
    assert exc.value.code == 1
    assert "desk-robot pair" in capsys.readouterr().err
    assert not checkout.exists()


def test_serve_uses_paired_profile_and_checks_credentials(checkout, monkeypatch, capsys):
    import httpx
    import uvicorn
    from fastapi.testclient import TestClient

    invoke(monkeypatch, *PAIR)
    capsys.readouterr()
    starts = []
    tokens = read_private_env(checkout.with_name("local.env"))

    commands = []

    async def offline(self, request):
        if request.url.path == "/api/command":
            commands.append(json.loads(request.content))
            assert request.url.host == "10.0.4.32"
            assert request.headers["authorization"] == (
                "Bearer " + tokens["DESK_ROBOT_HEAD_01_TOKEN"]
            )
            return httpx.Response(200, json={
                "ok": True, "robot_id": "robot-01", "reply": "OK halt",
            })
        if request.url.path == "/interrupt":
            device = json.loads(request.content)["device_id"]
            assert device == "84:fc:e6:12:34:56"
            assert request.headers["authorization"] == "Bearer " + tokens["DESK_ROBOT_SPEECH_TOKEN"]
            return httpx.Response(200, json={
                "device_id": device, "interrupted": True, "head_flush_requested": True,
                "head_flush_acknowledged": True, "head_queue_drained": True,
                "queued_pcm_samples": 0, "flush_generation": 1,
            })
        return httpx.Response(503, request=request)

    def run(app, **kwargs):
        starts.append(kwargs)
        with TestClient(app) as client:
            response = client.get(
                "/v1/health", headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
            )
            assert response.status_code == 200
            health = response.json()
            assert health["mode"] == "hardware" and health["runtime_ready"]
            assert health["physical_acceptance_pass"] is False

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", offline)
    monkeypatch.setattr(uvicorn, "run", run)
    invoke(monkeypatch, "serve", "--check-only")
    assert not starts and not commands
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "hardware"
    assert report["robot_ids"] == ["robot-01"]
    assert report["motion_enabled"] is False
    assert report["physical_test_status"] == "not run"
    invoke(monkeypatch, "serve")
    assert len(starts) == 1 and starts[0]["host"] == "127.0.0.1"
    assert commands == [{"command": "halt"}]  # Normal lifespan shutdown only.


@pytest.mark.parametrize(("field", "value"), [
    ("--head-ip", "localhost"),
    ("--head-ip", "8.8.8.8"),
    ("--head-ip", "127.0.0.1"),
    ("--head-ip", "192.168.0.7:8081/"),
    ("--device-id", "mac"),
    ("--device-id", "00:00:00:00:00:00"),
    ("--device-id", "FF:FF:FF:FF:FF:FF"),
])
def test_invalid_pairing_writes_nothing(checkout, monkeypatch, field, value):
    args = list(PAIR)
    args[args.index(field) + 1] = value
    with pytest.raises(SystemExit) as exc:
        invoke(monkeypatch, *args)
    assert exc.value.code == 1
    assert not checkout.parent.exists()


def test_pair_preserves_existing_credentials_and_refuses_overwrite(checkout, monkeypatch):
    checkout.parent.mkdir()
    env = checkout.with_name("local.env")
    token = "x" * 40
    env.write_text(f"DESK_ROBOT_HEAD_01_TOKEN={token}\n")
    env.chmod(0o600)
    invoke(monkeypatch, *PAIR)
    assert read_private_env(env)["DESK_ROBOT_HEAD_01_TOKEN"] == token
    contents = (checkout.read_bytes(), env.read_bytes())
    with pytest.raises(SystemExit) as exc:
        invoke(monkeypatch, *PAIR[:-1], "24:ab:cd:ef:00:01")
    assert exc.value.code == 1
    assert (checkout.read_bytes(), env.read_bytes()) == contents


@pytest.mark.parametrize("explicit", [True, False])
@pytest.mark.parametrize(("old", "bad"), [
    ("motion_enabled = false", "motion_enabled = true"),
    ("10.0.4.32", "192.168.1.101"),
])
def test_serve_refuses_motion_or_unpaired_example(
    checkout, monkeypatch, capsys, explicit, old, bad,
):
    invoke(monkeypatch, *PAIR)
    profile = checkout.read_text().replace(old, bad)
    if old == "10.0.4.32":
        profile = profile.replace("84:fc:e6:12:34:56", "")
    checkout.write_text(profile)
    capsys.readouterr()
    args = ["--config", str(checkout)] if explicit else []
    with pytest.raises(SystemExit) as exc:
        invoke(monkeypatch, *args, "serve", "--check-only")
    assert exc.value.code == 1
    assert not capsys.readouterr().out


def test_paired_head_bearer_must_match_firmware_format(checkout, monkeypatch, capsys):
    invoke(monkeypatch, *PAIR)
    capsys.readouterr()
    token = "bad-for-firmware+" * 3
    monkeypatch.setenv("DESK_ROBOT_HEAD_01_TOKEN", token)
    with pytest.raises(SystemExit) as exc:
        invoke(monkeypatch, "serve", "--check-only")
    assert exc.value.code == 1
    assert token not in capsys.readouterr().err


def test_private_sense_build_uses_paired_identity_by_default(checkout, monkeypatch, capsys):
    import importlib.util
    from pathlib import Path

    code = Path(__file__).resolve().parents[1]
    source = code / "firmware/head/private_config.py"
    spec = importlib.util.spec_from_file_location("head_pairing", source)
    provisioning = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(provisioning)
    root = checkout.parents[1]
    board = root / "firmware/head/build/xiaozhi-sense/main/boards/desk-robot/desk-robot-sense-s3"
    board.mkdir(parents=True)
    (board / "config.json").write_bytes((code / "firmware/head/sense/config.json").read_bytes())
    invoke(monkeypatch, *PAIR)
    monkeypatch.setattr(provisioning, "ROOT", root)
    monkeypatch.setattr(sys, "argv", [
        "private_config.py", "--robot", "robot-01", "--server-ip", "10.0.4.10",
    ])
    provisioning.main()
    output = capsys.readouterr()
    token = read_private_env(checkout.with_name("local.env"))["DESK_ROBOT_HEAD_01_TOKEN"]
    settings = json.loads((board / "config.private.json").read_text())
    options = settings["builds"][0]["sdkconfig_append"]
    assert 'CONFIG_DESK_ROBOT_ID="robot-01"' in options
    assert f'CONFIG_DESK_ROBOT_TOKEN="{token}"' in options
    assert 'CONFIG_OTA_URL="http://10.0.4.10:8003/xiaozhi/ota/"' in options
    assert "CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED=n" in options
    assert "CONFIG_DESK_ROBOT_AEC_PCM_CAPTURE_ENABLED=n" in options
    assert token not in output.out + output.err


@pytest.mark.parametrize("state", ["short", "duplicate", "shadowed"])
def test_pair_rejects_unusable_existing_credentials_without_mutation(
    checkout, monkeypatch, capsys, state,
):
    checkout.parent.mkdir()
    env = checkout.with_name("local.env")
    token = "short" if state == "short" else "x" * 40
    original = f"DESK_ROBOT_HEAD_01_TOKEN={token}\n"
    if state == "duplicate":
        original += f"DESK_ROBOT_API_TOKEN={token}\n"
    if state == "shadowed":
        monkeypatch.setenv("DESK_ROBOT_HEAD_01_TOKEN", "y" * 40)
    env.write_text(original)
    env.chmod(0o600)
    for args in (("--check-only",), ()):
        with pytest.raises(SystemExit) as exc:
            invoke(monkeypatch, *PAIR, *args)
        assert exc.value.code == 1
        output = capsys.readouterr()
        assert token not in output.out + output.err
        assert not checkout.exists()
        assert env.read_text() == original
