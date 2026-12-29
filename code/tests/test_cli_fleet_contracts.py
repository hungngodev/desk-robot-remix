"""Consolidated cli fleet contract tests."""

import json
import os
import random
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from desk_robot import cli
from desk_robot.api import create_app
from desk_robot.cli import _inspect_context, _inspect_look
from desk_robot.conversation import Conversation
from desk_robot.fleet_identity import device_identity_key
from desk_robot.memory import MemoryStore
from desk_robot.motion_authority import StopConfirmationTracker
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
from fastapi.testclient import TestClient

# --- Merged from test_cli_demo_startup.py ---

@pytest.fixture(params=["simulation.toml", "fleet.simulation.toml"])
def demo_config(tmp_path, request):
    source = cli.ROOT / "config"
    config = tmp_path / "code/config" / request.param
    config.parent.mkdir(parents=True)
    for path in (config, config.with_name("calibration.simulation.json")):
        path.write_bytes((source / path.name).read_bytes())
    return config


def test_demo_cli_names_equal_daily_quiet_hours(demo_config, monkeypatch, capsys):
    demo_config.write_text(
        'pet_quiet_hours = ["22:00", "22:00"]\n' + demo_config.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", ["desk-robot", "--config", str(demo_config), "demo"])

    with pytest.raises(SystemExit) as exc:
        cli.main()

    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert captured.err == "Invalid configuration: pet_quiet_hours (value_error)\n"
    assert not captured.out


async def test_shipped_demo_memory_is_separate_from_hardware(demo_config, tmp_path):
    simulation = cli.load_settings(demo_config)
    ids = [robot.id for robot in simulation.robots]
    assert simulation.memory_dir.resolve().is_relative_to(tmp_path)
    assert simulation.trials_file.is_relative_to(tmp_path)
    roots = set()
    for name in ("fleet.hardware.example.toml", "fleet.example.toml", "robots.example.toml"):
        template = demo_config.with_name(name)
        template.write_bytes((cli.ROOT / "config" / name).read_bytes())
        hardware = cli.load_settings(template)
        assert [robot.id for robot in hardware.robots][:len(ids)] == ids
        roots.add(hardware.memory_dir.resolve())
    physical_dir = tmp_path / "code/data/private/memory"
    assert physical_dir in roots
    original = MemoryStore(physical_dir, ids)
    assert original.remember(
        ids[0], "sentinel", "Fixture note", kind="note", source_robot=ids[0], witnessed=True,
    )

    await cli.demo(simulation)

    physical = MemoryStore(physical_dir, ids)
    simulated = MemoryStore(simulation.memory_dir, ids)
    assert simulation.memory_dir.resolve() not in roots
    assert physical.get_episode(ids[0], "sentinel").summary == "Fixture note"
    assert [physical.count(robot) for robot in ids] == [1] + [0] * (len(ids) - 1)
    assert simulated.get_episode(ids[0], "sentinel") is None
    assert all(simulated.count(robot) > 0 for robot in ids)


@pytest.mark.parametrize("contents,mode,explicit", [
    (None, None, False),
    ("broken", 0o600, False),
    ("DESK_ROBOT_DEMO_MARKER=test", 0o644, False),
    ("DESK_ROBOT_DEMO_MARKER=test", 0o600, False),
    ("broken", 0o600, True),
])
def test_demo_dispatch_skips_private_file(
    demo_config, monkeypatch, contents, mode, explicit,
):
    env = demo_config.with_name("explicit.env" if explicit else "local.env")
    if contents is not None:
        env.write_text(contents)
        env.chmod(mode)
    args = ["desk-robot", "--config", str(demo_config)]
    if explicit:
        args.extend(["--secrets", str(env)])
    monkeypatch.setattr(sys, "argv", [*args, "demo"])
    monkeypatch.delenv("DESK_ROBOT_DEMO_MARKER", raising=False)
    monkeypatch.setattr(cli, "read_private_env", lambda _: pytest.fail("demo read credentials"))

    class DemoStarted(Exception):
        pass

    async def start(settings):
        assert settings.mode == "simulation"
        raise DemoStarted

    monkeypatch.setattr(cli, "demo", start)
    with pytest.raises(DemoStarted):
        cli.main()
    assert os.getenv("DESK_ROBOT_DEMO_MARKER") is None


def test_demo_cli_with_private_file_still_runs_offline(demo_config, monkeypatch, capsys):
    env = demo_config.with_name("local.env")
    env.write_text("DESK_ROBOT_DEMO_MARKER=test")
    env.chmod(0o600)
    monkeypatch.delenv("DESK_ROBOT_DEMO_MARKER", raising=False)
    monkeypatch.setattr(sys, "argv", ["desk-robot", "--config", str(demo_config), "demo"])
    cli.main()
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "simulation" and report["physical_acceptance_pass"] is False
    assert report["pickup"]["state"] == "succeeded"
    assert len(report["conversation"]) == (6 if demo_config.name == "simulation.toml" else 10)
    assert os.getenv("DESK_ROBOT_DEMO_MARKER") is None


def test_demo_rejects_hardware_before_env_or_runtime(monkeypatch, capsys):
    config = cli.ROOT / "config/robots.example.toml"
    monkeypatch.setattr(sys, "argv", ["desk-robot", "--config", str(config), "demo"])
    monkeypatch.setattr(cli, "read_private_env", lambda _: pytest.fail("demo read credentials"))
    monkeypatch.setattr(cli.Runtime, "create", lambda _: pytest.fail("demo started hardware"))
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    assert "Demo requires the simulation config" in capsys.readouterr().err


@pytest.mark.parametrize("command", [["serve"], ["status", "robot-01"]])
@pytest.mark.parametrize("contents,mode,error", [
    ("broken", 0o600, "malformed"), ("DESK_ROBOT_DEMO_MARKER=test", 0o644, "owner-only"),
])
def test_simulation_service_keeps_private_file_checks(
    demo_config, monkeypatch, capsys, command, contents, mode, error,
):
    def unexpected_dispatch(*args, **kwargs):
        pytest.fail("Invalid private file reached server or client dispatch")

    env = demo_config.with_name("local.env")
    env.write_text(contents)
    env.chmod(mode)
    monkeypatch.setattr(cli, "_run_uvicorn_server", unexpected_dispatch)
    monkeypatch.setattr(cli, "request", unexpected_dispatch)
    monkeypatch.setattr(sys, "argv", ["desk-robot", "--config", str(demo_config), *command])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    assert error in capsys.readouterr().err


@pytest.mark.asyncio
async def test_demo_awaits_runtime_factory(settings, monkeypatch):
    class StartupInterrupted(Exception):
        pass

    class RuntimeProbe:
        def __init__(self, config):
            pytest.fail("Demo must not initialize SQLite synchronously")

        @classmethod
        async def create(cls, config):
            assert config is settings
            raise StartupInterrupted

    monkeypatch.setattr(cli, "Runtime", RuntimeProbe)
    with pytest.raises(StartupInterrupted):
        await cli.demo(settings)


# --- Merged from test_cli_doctor_dispatch.py ---

@pytest.mark.parametrize("robot_id", ["robot-02", "robot-99", ""])
def test_local_doctor_rejects_robot_before_loading_config(robot_id, monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        pytest.fail("Invalid local selection must stop before configuration or diagnostics")

    monkeypatch.setattr(cli, "load_settings", unexpected)
    monkeypatch.setattr(cli, "load_env", unexpected)
    monkeypatch.setattr(cli, "_doctor_report", unexpected)
    monkeypatch.setattr(sys, "argv", ["desk-robot", "doctor", "--robot", robot_id])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    output = capsys.readouterr()
    assert not output.out
    assert "usage:" in output.err and "--robot requires --live or --look" in output.err


@pytest.mark.parametrize(("flags", "expected_id", "expected_look"), [
    ([], None, None),
    (["--live"], "robot-01", False),
    (["--look"], "robot-01", True),
    (["--live", "--look"], "robot-01", True),
    (["--live", "--robot", "robot-02"], "robot-02", False),
    (["--look", "--robot", "robot-02"], "robot-02", True),
    (["--live", "--look", "--robot", "robot-02"], "robot-02", True),
])
def test_doctor_only_requests_live_media_when_requested(
    flags, expected_id, expected_look, monkeypatch, capsys, tmp_path,
):
    settings = cli.load_settings(cli.ROOT / "config/robots.example.toml")
    calls = []

    async def inspect(config, robot_id, *, look, base_url):
        assert config is settings
        calls.append((robot_id, look, base_url))
        return {"motor_armed_or_charging_verified": False}

    monkeypatch.setattr(cli, "load_settings", lambda _: settings)
    selected_secrets = tmp_path / "selected.env"
    selected_secrets.touch(mode=0o600)
    monkeypatch.setattr(cli, "inspect_live_media", inspect)
    monkeypatch.setattr(sys, "argv", [
        "desk-robot", "--secrets", str(selected_secrets),
        "--url", "http://127.0.0.1:9876", "doctor", *flags,
    ])
    cli.main()
    assert selected_secrets.read_bytes() == b""
    report = json.loads(capsys.readouterr().out)
    assert report["physical_test_status"] == "not run"
    assert [r["id"] for r in report["robots"]] == [f"robot-{n:02}" for n in range(1, 6)]
    if expected_look is None:
        assert calls == []
        assert "live_media" not in report
    else:
        assert calls == [(expected_id, expected_look, "http://127.0.0.1:9876")]
        assert report["live_media"] == {"motor_armed_or_charging_verified": False}


@pytest.mark.parametrize(
    ("enabled", "port", "available", "expected"),
    [
        (False, None, False, "disabled"),
        (True, None, False, "device_unavailable"),
        (True, "/dev/tty.test", False, "device_unavailable"),
        (True, "/dev/tty.test", True, "device_present_not_verified"),
    ],
)
def test_doctor_reports_degraded_optional_subsystems_without_hardware(
    enabled, port, available, expected, monkeypatch, capsys, tmp_path,
):
    settings = SimpleNamespace(
        mode="hardware", coordinator_token_env="DRX_TEST_OPERATOR",
        tools_token_env="DRX_TEST_TOOLS", robots=[], room_station_enabled=enabled,
        room_station_port=port, trials_file=tmp_path / "physical-trials.csv",
    )
    probes = []

    def check_device(value):
        probes.append(value)
        if not available:
            raise ValueError("device unavailable")

    monkeypatch.setattr(cli, "load_settings", lambda _: settings)
    monkeypatch.setattr(cli, "load_env", lambda _path, *, missing_ok: None)
    monkeypatch.setattr(cli.shutil, "which", lambda _: None)
    monkeypatch.setattr(cli, "require_local_serial_device", check_device)
    monkeypatch.delenv("DRX_TEST_OPERATOR", raising=False)
    monkeypatch.delenv("DRX_TEST_TOOLS", raising=False)
    monkeypatch.setattr(sys, "argv", ["desk-robot", "doctor"])
    cli.main()
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert not captured.err
    assert report["room_station"]["status"] == expected
    assert ("next_action" in report["room_station"]) == (expected == "device_unavailable")
    assert probes == ([port] if enabled and port else [])
    assert report["ollama_installed"] is False
    assert report["ffmpeg_installed"] is False
    assert report["credentials_present"] is False
    assert "credentials_next_action" in report
    assert report["physical_test_status"] == "not run"
    assert "live_media" not in report


# --- Merged from test_cli_live_response_shapes.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("packet", [None, [], "unavailable", 503, True])
@pytest.mark.parametrize(
    ("probe", "method", "path", "diagnostic"),
    [
        (_inspect_context, "GET", "interaction-context", "source context contract"),
        (_inspect_look, "POST", "look", "actuator boundary invalid"),
    ],
)
async def test_live_probe_rejects_non_object_json(packet, probe, method, path, diagnostic):
    calls = []

    def respond(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json=packet) if packet is not None else httpx.Response(
            200, content=b"null", headers={"content-type": "application/json"},
        )

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:8765", transport=httpx.MockTransport(respond),
    ) as client:
        with pytest.raises(ValueError, match=diagnostic):
            await probe(client, "pet")
    assert calls == [(method, f"/v1/pet/pet/{path}")]


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [None, 42, [], {}, True, "", " \t\n", "x" * 301])
async def test_live_look_requires_text_and_bounds_output(answer):
    packet = {
        "robot_id": "pet",
        "source": "authenticated_xiao_camera_and_local_vlm",
        "frames_used": 1,
        "motor_authorized": False,
        "charging_authorized": False,
        "answer": answer,
    }
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=packet))
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8765", transport=transport) as client:
        if isinstance(answer, str) and answer.strip():
            assert await _inspect_look(client, "pet") == {
                "live_tool_tested": True, "visual_answer": answer[:300],
            }
        else:
            with pytest.raises(ValueError, match="actuator boundary invalid"):
                await _inspect_look(client, "pet")


# --- Merged from test_cli_signal_drain.py ---

@pytest.mark.parametrize("port", ["-1", "65536"])
def test_cli_serve_rejects_invalid_port_before_startup(monkeypatch, capsys, port):
    from desk_robot import api, cli

    def unexpected(*_args, **_kwargs):
        pytest.fail("invalid serve port reached startup")

    monkeypatch.setattr(cli, "load_settings", unexpected)
    monkeypatch.setattr(cli, "load_env", unexpected)
    monkeypatch.setattr(api, "create_app", unexpected)
    monkeypatch.setattr(sys, "argv", ["desk-robot", "serve", "--port", port])
    with pytest.raises(SystemExit) as error:
        cli.main()

    assert error.value.code == 2
    stderr = capsys.readouterr().err
    assert "--port must be between 0 and 65535" in stderr
    assert "Traceback" not in stderr


@pytest.mark.parametrize("port", [None, 0, 1, 65535])
def test_cli_serve_bounds_request_drain_before_runtime_cleanup(monkeypatch, port):
    import uvicorn
    from desk_robot import api, cli

    config = cli.ROOT / "config/simulation.toml"
    app = object()
    calls = []
    monkeypatch.setattr(cli, "load_env", lambda _path, *, missing_ok: None)
    monkeypatch.setattr(api, "create_app", lambda config: app)
    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: calls.append((args, kwargs)))
    argv = ["desk-robot", "--config", str(config), "serve"]
    if port is not None:
        argv.extend(["--port", str(port)])
    monkeypatch.setattr(sys, "argv", argv)

    cli.main()

    assert calls == [((app,), {
        "host": "127.0.0.1", "port": 8765 if port is None else port,
        "timeout_graceful_shutdown": 1,
    })]


# Use the actual CLI and Uvicorn signal handlers, but never construct hardware.
_SIGNAL_CHILD = '''
import asyncio
import sys
from pathlib import Path
from desk_robot import api, cli

trace = Path(sys.argv[1])
def record(event):
    with trace.open("a") as stream:
        stream.write(event + "\\n")

async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        assert (await receive())["type"] == "lifespan.startup"
        await send({"type": "lifespan.startup.complete"})
        assert (await receive())["type"] == "lifespan.shutdown"
        record("cleanup")
        await send({"type": "lifespan.shutdown.complete"})
    elif scope["type"] == "http":
        record("request")
        try:
            await asyncio.Event().wait()
        finally:
            record("cancelled")

config = cli.ROOT / "config/simulation.toml"
cli.load_env = lambda _path, *, missing_ok: None
api.create_app = lambda settings: app
sys.argv = ["desk-robot", "--config", str(config), "serve", "--port", "0"]
cli.main()
'''


def _wait_for_child(predicate, process, log, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and process.poll() is None:
        if result := predicate():
            return result
        time.sleep(0.02)
    pytest.fail(f"Child did not reach expected state: {log.read_text()}")


def test_cli_sigint_cancels_pending_request_and_runs_lifespan(tmp_path):
    trace = tmp_path / "trace"
    log = tmp_path / "server.log"
    with log.open("wb") as output, subprocess.Popen(
        [sys.executable, "-c", _SIGNAL_CHILD, str(trace)],
        stdin=subprocess.DEVNULL, stdout=output, stderr=output,
    ) as process:
        try:
            port = _wait_for_child(
                lambda: re.search(r"Uvicorn running on http://127\.0\.0\.1:(\d+)",
                                  log.read_text()), process, log,
            )
            with socket.create_connection(("127.0.0.1", int(port.group(1))), timeout=3) as conn:
                conn.sendall(b"GET /blocked HTTP/1.1\r\nHost: localhost\r\n\r\n")
                _wait_for_child(lambda: trace.exists() and trace.read_text() == "request\n",
                                process, log)
                process.send_signal(signal.SIGINT)
                code = process.wait(timeout=6)
                assert code in (0, -signal.SIGINT, 128 + signal.SIGINT)
            assert trace.read_text().splitlines() == ["request", "cancelled", "cleanup"]
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3)


# --- Merged from test_fleet_config_identity.py ---

HARDWARE = Path(__file__).resolve().parents[1] / "config/fleet.hardware.example.toml"


@pytest.mark.parametrize("alias", ["AA:BB:CC:DD:EE:01", "aa-bb-cc-dd-ee-01", "aabbccddee01"])
def test_mac_identity_key_aliases(alias):
    assert device_identity_key(alias) == device_identity_key("aa:bb:cc:dd:ee:01")
    assert device_identity_key(alias) != device_identity_key("aa:bb:cc:dd:ee:02")


def test_opaque_device_ids_remain_distinct():
    assert device_identity_key("Head-A") == "head-a"
    assert device_identity_key("Head-A") != device_identity_key("HeadA")
    assert device_identity_key("") == ""


@pytest.mark.parametrize(
    ("field", "first", "second"),
    [
        ("device_id", "aa:bb:cc:dd:ee:01", "AA-BB-CC-DD-EE-01"),
        ("device_id", "aa:bb:cc:dd:ee:01", "aabbccddee01"),
        ("device_id", "Head-A", "head-a"),
        ("dock_beacon_id", 1, 1),
        ("id", "robot-01", "ROBOT-01"),
        ("head_url", "http://192.0.2.1:8081", "http://192.0.2.1:8082"),
    ],
)
def test_hardware_config_rejects_duplicate_identity(field, first, second):
    from desk_robot.config import ConfigurationError, load_settings

    with HARDWARE.open("rb") as stream:
        robots = tomllib.load(stream)["robots"]
    robots[0][field] = first
    robots[1][field] = second
    with pytest.raises(ConfigurationError):
        load_settings(HARDWARE, overrides={"robots": robots})


def test_hardware_config_preserves_literal_device_routing():
    from desk_robot.config import load_settings

    with HARDWARE.open("rb") as stream:
        robots = tomllib.load(stream)["robots"]
    robots[0]["device_id"] = "AA:BB:CC:DD:EE:01"
    robots[1]["device_id"] = "aa-bb-cc-dd-ee-02"
    settings = load_settings(HARDWARE, overrides={"robots": robots})
    assert [robot.device_id for robot in settings.robots] == [
        "AA:BB:CC:DD:EE:01", "aa-bb-cc-dd-ee-02", "", "", "",
    ]


# --- Merged from test_fleet_dialogue_operator_auth.py ---

def test_tool_credential_cannot_preempt_fleet_or_claim_operator_origin(
    settings, tokens, monkeypatch,
):
    app = create_app(settings)
    with TestClient(app) as client:
        calls = []

        async def interrupt(robot_id):
            calls.append(("interrupt", robot_id))

        async def run(robot_ids, topic, utterances):
            calls.append(("run", tuple(robot_ids), topic, utterances))
            return [{"robot_id": robot_ids[0], "text": "Hello"}]

        monkeypatch.setattr(app.state.runtime.pet, "interrupt", interrupt)
        monkeypatch.setattr(app.state.runtime.conversation, "run", run)
        body = {
            "robot_ids": ["robot-01", "robot-02"],
            "topic": "Start a two-pet chat", "utterances": 2,
        }
        tool = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
        human = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
        denied = client.post("/v1/conversation", json=body, headers=tool)
        assert denied.status_code == 403
        assert calls == []  # No fleet speech or pet interruption.
        allowed = client.post("/v1/conversation", json=body, headers=human)
        assert allowed.status_code == 200
        assert allowed.json()["transcript"][0]["text"] == "Hello"
        assert calls[-1] == (
            "run", ("robot-01", "robot-02"), "Start a two-pet chat", 2,
        )
        assert sum(row[0] == "interrupt" for row in calls) == len(settings.robots)


@pytest.mark.parametrize(("sharing", "social", "callback"), [
    (False, False, True),
    (True, False, True),
    (True, True, False),
])
async def test_direct_hardware_social_requires_all_grants(settings, sharing, social, callback):
    settings.mode = "hardware"
    settings.fleet_text_sharing_enabled = sharing
    settings.fleet_social_autonomy_enabled = social
    speaker = SimulatedSpeaker()
    agent = Conversation(settings, SimulatedChat(), speaker)
    with pytest.raises(RuntimeError, match="Group conversation consent revoked"):
        await agent.run(
            ["robot-01", "robot-02"], "Peer chat", 2,
            origin="autonomous_social",
            permission_check=(lambda: True) if callback else None,
        )
    assert agent.active is None
    assert agent.histories == {}
    assert not speaker.spoken


# --- Merged from test_fleet_sqlite_contention.py ---

IDS = [f"robot-{i:02}" for i in range(1, 6)]
WORDS = ("amber", "birch", "cobalt", "dahlia", "elm")


def _insert(db, robot_id, word, index):
    db.execute(
        "INSERT INTO memories "
        "(event_id,source_robot,witnessed,kind,summary,observed_at,confidence) "
        "VALUES (?,?,1,'observation',?,?,1)",
        (f"event_{index}", robot_id, word, index),
    )


@pytest.mark.parametrize("journal_mode", ["delete", "wal"])
def test_five_private_writers_hold_transactions_simultaneously(tmp_path, journal_mode):
    store = MemoryStore(tmp_path, IDS)
    # Fresh databases use rollback journaling. Exercise existing WAL databases
    # too without requiring a global production journal-mode migration.
    if journal_mode == "wal":
        for robot_id in IDS:
            with store._connect(robot_id) as db:
                assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)

    writers_ready = threading.Barrier(len(IDS), timeout=10)
    readers_done = threading.Barrier(len(IDS), timeout=10)

    def workload(robot_id, word):
        for index in range(20):
            with store._connect(robot_id) as db:
                assert db.execute("PRAGMA journal_mode").fetchone() == (journal_mode,)
                assert db.execute("PRAGMA busy_timeout").fetchone() == (3000,)
                assert db.execute("PRAGMA secure_delete").fetchone() == (1,)
                db.execute("BEGIN IMMEDIATE")
                _insert(db, robot_id, word, index)
                if index == 0:
                    # Every writer must acquire its real SQLite write lock
                    # before ANY commit. A shared database cannot pass this.
                    writers_ready.wait()
                    with store._connect(robot_id) as reader:
                        assert reader.execute("SELECT count(*) FROM memories").fetchone() == (0,)
                    readers_done.wait()
            with store._connect(robot_id) as reader:
                count = reader.execute("SELECT count(*) FROM memories").fetchone()
                assert count == (index + 1,)

    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs = [
            pool.submit(workload, robot_id, word)
            for robot_id, word in zip(IDS, WORDS, strict=True)
        ]
        for job in jobs:
            job.result(timeout=30)

    # Reused event IDs must not collide or leak into another pet's FTS index.
    for robot_id, word in zip(IDS, WORDS, strict=True):
        with store._connect(robot_id) as db:
            assert db.execute(
                "SELECT DISTINCT source_robot,summary FROM memories"
            ).fetchall() == [(robot_id, word)]
            for candidate in WORDS:
                assert db.execute(
                    "SELECT count(*) FROM memories_fts WHERE memories_fts MATCH ?",
                    (candidate,),
                ).fetchone() == (20 if candidate == word else 0,)
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_busy_writer_is_local_to_one_pet(tmp_path):
    store = MemoryStore(tmp_path, IDS)

    def write(robot_id):
        with store._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            _insert(db, robot_id, "local", 0)

    with ThreadPoolExecutor(max_workers=5) as pool:
        with store._connect(IDS[0]) as locked:
            locked.execute("BEGIN IMMEDIATE")
            blocked = pool.submit(write, IDS[0])
            peers = [pool.submit(write, robot_id) for robot_id in IDS[1:]]
            for peer in peers:
                peer.result(timeout=10)
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                blocked.result(timeout=10)
            assert locked.execute("SELECT count(*) FROM memories").fetchone() == (0,)
        # The failed writer did not poison future writes or affect peer data.
        write(IDS[0])
    for robot_id in IDS:
        with store._connect(robot_id) as db:
            assert db.execute("SELECT source_robot FROM memories").fetchall() == [(robot_id,)]


# --- Merged from test_fleet_stop_chaos.py ---

@pytest.mark.parametrize("seed", [0, 17, 1146, 20261126])
def test_five_pet_stop_receipt_chaos(seed):
    rng = random.Random(seed)
    robots = [f"robot-{i:02}" for i in range(1, 6)]
    tracker = StopConfirmationTracker(robots)
    last_failed = dict.fromkeys(robots, False)
    for _ in range(25):
        outstanding = {robot: set() for robot in robots}
        latest = {}
        receipts = []
        # All five pets have two overlapping STOP attempts before any receipt.
        for robot in rng.sample(robots * 2, 10):
            generation = tracker.begin(robot)
            outstanding[robot].add(generation)
            latest[robot] = generation
            receipts.append((robot, generation, rng.choice([False, True])))
            assert tracker.fleet_block_reason(None) is not None
        rng.shuffle(receipts)
        for robot, generation, acknowledged in receipts:
            tracker.finish(robot, generation, acknowledged=acknowledged)
            outstanding[robot].remove(generation)
            if generation == latest[robot]:
                last_failed[robot] = not acknowledged
            expected = {
                pet: bool(outstanding[pet]) or last_failed[pet] for pet in robots
            }
            assert {pet: tracker.blocked(pet) for pet in robots} == expected
            assert tracker.blocked() == any(expected.values())
            assert (tracker.fleet_block_reason(None) is not None) == any(expected.values())
            assert tracker.fleet_block_reason("active-job") is not None
        assert not tracker.pending

    # A successful fresh STOP from every pet is necessary to clear failures.
    for robot in robots:
        tracker.finish(robot, tracker.begin(robot), acknowledged=True)
        last_failed[robot] = False
        assert tracker.blocked() == any(last_failed.values())
    assert tracker.fleet_block_reason(None) is None
    assert tracker.fleet_block_reason("active-job") is not None
