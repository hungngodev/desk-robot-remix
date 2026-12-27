"""First-minute diagnostics remain read-only and give actionable failures."""

import json
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from desk_robot import calibration, cli
from desk_robot.api import create_app
from fastapi.testclient import TestClient


def _settings(**overrides):
    return SimpleNamespace(**{
        "mode": "hardware",
        "coordinator_token_env": "OPERATOR",
        "tools_token_env": "TOOLS",
        "speech_bridge_token_env": "SPEECH_BRIDGE",
        "robots": [SimpleNamespace(
            id="pet", motion_enabled=False, calibration=None, token_env="PET_HEAD",
        )],
        "room_station_enabled": False,
        "room_station_port": None,
        "trials_file": Path("physical-trials.csv"),
        **overrides,
    })


def _invoke(monkeypatch, settings, action):
    monkeypatch.setattr(cli, "load_settings", lambda _: settings)
    monkeypatch.setattr(cli, "load_env", lambda _path, *, missing_ok: None)
    monkeypatch.setattr(sys, "argv", ["desk-robot", action])
    cli.main()


def test_doctor_missing_serial_has_next_action(monkeypatch, capsys, tmp_path):
    port = "/dev/ttyACM999999999"
    settings = _settings(
        room_station_enabled=True, room_station_port=port, memory_dir=tmp_path / "memory",
    )
    _invoke(monkeypatch, settings, "doctor")
    output = capsys.readouterr()
    report = json.loads(output.out)
    assert report["room_station"]["status"] == "device_unavailable"
    assert "room_station_port" in report["room_station"]["next_action"]
    assert report["physical_test_status"] == "not run"
    assert not output.err
    assert list(tmp_path.iterdir()) == []


def test_doctor_disabled_station_does_not_probe(monkeypatch, capsys, tmp_path):
    def unexpected_probe(port):
        pytest.fail("Disabled room station must not be probed")

    monkeypatch.setattr(cli, "require_local_serial_device", unexpected_probe)
    trials_file = tmp_path / "physical-trials.csv"
    settings = _settings(trials_file=trials_file)
    _invoke(monkeypatch, settings, "doctor")
    missing = json.loads(capsys.readouterr().out)
    assert missing["room_station"]["status"] == "disabled"
    assert missing["physical_test_status"] == "not run"
    assert missing["trials_file"] == str(trials_file)
    assert missing["trials_file_present"] is False
    assert not trials_file.exists()

    trials_file.touch()
    _invoke(monkeypatch, settings, "doctor")
    present = json.loads(capsys.readouterr().out)
    assert present == {**missing, "trials_file_present": True}


def test_doctor_present_device_does_not_claim_hardware_verification(monkeypatch, capsys):
    monkeypatch.setattr(cli, "require_local_serial_device", lambda port: None)
    _invoke(monkeypatch, _settings(
        room_station_enabled=True, room_station_port="/dev/ttyACM0",
    ), "doctor")
    report = json.loads(capsys.readouterr().out)
    assert report["room_station"]["status"] == "device_present_not_verified"
    assert report["physical_test_status"] == "not run"


def test_demo_sqlite_startup_error_is_actionable(monkeypatch, capsys, tmp_path):
    async def unavailable_memory(settings):
        sqlite3.connect(tmp_path / "missing" / "pet.sqlite3")

    monkeypatch.setattr(cli.Runtime, "create", unavailable_memory)
    with pytest.raises(SystemExit) as stopped:
        _invoke(monkeypatch, _settings(mode="simulation"), "demo")
    assert stopped.value.code == 1
    output = capsys.readouterr()
    assert not output.out
    assert "memory_dir" in output.err
    assert "Traceback" not in output.err
    assert str(tmp_path) not in output.err


@pytest.mark.parametrize(("operator", "tool", "next_action"), [
    ("private-test-operator" * 3, "private-test-tool" * 3, None),
    (None, "private-test-tool" * 3, "secrets --add-missing"),
    ("private-test-operator" * 3, None, "secrets --add-missing"),
    ("private-test-shared" * 3, "private-test-shared" * 3, "tokens must be different"),
    ("private-test-short", "private-test-tool" * 3, "at least 32 characters"),
    ("private-test-invalid!" * 3, "private-test-tool" * 3, "valid ASCII bearer token"),
])
def test_doctor_credentials_guidance_preserves_private_values(
    monkeypatch, capsys, operator, tool, next_action,
):
    for name, value in (("OPERATOR", operator), ("TOOLS", tool)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    monkeypatch.delenv("SPEECH_BRIDGE", raising=False)
    monkeypatch.delenv("PET_HEAD", raising=False)
    _invoke(monkeypatch, _settings(), "doctor")
    output = capsys.readouterr()
    report = json.loads(output.out)
    assert report["credentials_present"] is (operator is not None and tool is not None)
    if next_action is None:
        assert "credentials_next_action" not in report
    else:
        assert next_action in report["credentials_next_action"]
    assert "private-test-" not in output.out + output.err


@pytest.mark.parametrize(("failure", "present", "status"), [
    ("absent", False, "missing"),
    ("disappeared", False, "missing"),
    ("unreadable", True, "unreadable"),
    ("invalid", True, "invalid_json"),
])
def test_doctor_fixture_presence_matches_read_result(
    monkeypatch, capsys, tmp_path, failure, present, status,
):
    path = tmp_path / "private-test-fixture.json"
    if failure != "absent":
        path.write_text('{"private-marker":', encoding="utf-8")
    read_text = Path.read_text

    def read_fixture(file, *args, **kwargs):
        if file == path:
            if failure == "disappeared":
                file.unlink()
            elif failure == "unreadable":
                raise PermissionError("private-marker")
        return read_text(file, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_fixture)
    settings = _settings(
        mode="simulation",
        robots=[SimpleNamespace(id="pet", motion_enabled=False, calibration=path)],
    )
    _invoke(monkeypatch, settings, "doctor")
    output = capsys.readouterr()
    assert json.loads(output.out)["robots"][0] == {
        "id": "pet",
        "motion_enabled": False,
        "calibration_file_present": present,
        "simulation_fixture_status": status,
    }
    assert not output.err and "private-marker" not in output.out
    assert path.is_file() is present


@pytest.mark.parametrize("config_name", ["simulation.toml", "fleet.simulation.toml"])
@pytest.mark.parametrize(("fixture", "status", "http"), [
    ("missing", "missing", 409),
    ("directory", "unreadable", 409),
    ("denied", "unreadable", 409),
    ('{"private-marker":', "invalid_json", 409),
    ("[]", "invalid_schema", 409),
    ({"measured": "private-marker"}, "invalid_schema", 409),
    ({"measured": False}, "unmeasured", 400),
    ({"robot_id": "robot-02"}, "identity_mismatch", 400),
    ({"head_device_id": "private-marker"}, "identity_mismatch", 409),
    ({"simulation_only": False}, "identity_mismatch", 400),
    ({"expires_at": "not-a-date"}, "invalid_schema", 409),
    ({"expires_at": "2029-12-31T23:59:59Z"}, "expired", 400),
    ({"expires_at": "2029-12-31T19:00:00-05:00"}, "expired", 400),
    ({"expires_at": "2030-01-01T00:00:01Z"}, "valid", 202),
    ({"simulation_only": False, "robot_id": "robot-01", "expires_at": "2099-01-01T00:00:00Z"},
     "valid", 202),
    ({}, "valid", 202),
])
def test_simulation_fixture_diagnostic_and_pickup(
    tmp_path, monkeypatch, capsys, tokens, config_name, fixture, status, http,
):
    source = cli.ROOT / "config"
    config = tmp_path / "code/config" / config_name
    config.parent.mkdir(parents=True)
    config.write_bytes((source / config_name).read_bytes())
    path = config.with_name("calibration.simulation.json")
    shipped = (source / path.name).read_text()
    if isinstance(fixture, dict):
        if "expires_at" in fixture:
            class FixtureClock(datetime):
                @classmethod
                def now(cls, tz=None):
                    assert tz is UTC
                    return cls(2030, 1, 1, tzinfo=UTC)

            monkeypatch.setattr(cli, "datetime", FixtureClock, raising=False)
            monkeypatch.setattr(calibration, "datetime", FixtureClock)
        path.write_text(json.dumps(json.loads(shipped) | fixture) if fixture else shipped)
    elif fixture == "directory":
        path.mkdir()
    elif fixture == "denied":
        path.write_text(shipped)
        read = Path.read_text

        def denied(file, *args, **kwargs):
            if file == path:
                raise PermissionError(f"private-marker: {file}")
            return read(file, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", denied)
    elif fixture != "missing":
        path.write_text(fixture)

    before = set(tmp_path.rglob("*"))
    monkeypatch.setattr(sys, "argv", ["desk-robot", "--config", str(config), "doctor"])
    cli.main()
    output = capsys.readouterr()
    assert not output.err and "private-marker" not in output.out and path.name not in output.out
    assert set(tmp_path.rglob("*")) == before  # No expiry state, lock or memory creation.
    robots = json.loads(output.out)["robots"]
    assert all(robot["calibration_file_present"] == path.is_file() for robot in robots)

    app = create_app(cli.load_settings(config))
    headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    with TestClient(app, headers=headers, raise_server_exceptions=False) as client:
        assert client.post("/v1/robots/robot-01/enable").status_code == 200
        coord = app.state.runtime.coordinator
        with patch.object(coord, "_submit", wraps=coord._submit) as submit:
            response = client.post("/v1/robots/robot-01/pickup", json={"target": "key"})
        assert response.status_code == http
        assert submit.call_count == (1 if http == 202 else 0)
        if http != 202:
            assert "calibration" in response.json()["error"].lower()
            assert "private-marker" not in response.text and str(tmp_path) not in response.text
            assert path.name not in response.text

    assert robots[0]["simulation_fixture_status"] == status
    if isinstance(fixture, dict) and "robot_id" in fixture:
        assert robots[1]["simulation_fixture_status"] == (
            "valid" if fixture["robot_id"] == "robot-02" else "identity_mismatch"
        )


@pytest.mark.parametrize("failure", ["missing_fixture", "malformed_fixture", "motion_disabled"])
def test_demo_admission_failure_exits_cleanly(settings, tmp_path, monkeypatch, capsys, failure):
    from desk_robot.conversation import Conversation

    if failure == "motion_disabled":
        settings.robots[0].motion_enabled = False
    else:
        path = tmp_path / "private-fixture.json"
        if failure == "malformed_fixture":
            path.write_text('{"measured": "private-marker"}')
        settings.robots[0].calibration = path
    closed = []
    close = cli.Runtime.close

    async def observe_close(runtime):
        had_jobs = bool(runtime.coordinator.jobs)
        await close(runtime)
        closed.append((runtime.client.is_closed, had_jobs))

    monkeypatch.setattr(cli.Runtime, "close", observe_close)
    monkeypatch.setattr(Conversation, "run", lambda *_: pytest.fail("Dialogue must not start"))
    with pytest.raises(SystemExit) as stopped:
        _invoke(monkeypatch, settings, "demo")
    assert stopped.value.code == 1 and closed == [(True, False)]
    output = capsys.readouterr()
    assert not output.out
    if failure == "motion_disabled":
        assert output.err == "motion_enabled=false; no arm sent\n"
    else:
        assert "calibration" in output.err.lower()
    assert "private-" not in output.err and str(tmp_path) not in output.err
    assert "Traceback" not in output.err
