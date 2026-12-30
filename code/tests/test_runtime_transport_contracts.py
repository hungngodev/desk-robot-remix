"""Consolidated runtime transport contract tests."""

import asyncio
import gc
import json
import math
import os
import sqlite3
import sys
import traceback
from contextlib import closing
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest
from desk_robot import cli
from desk_robot.api import _bounded_cleanup
from desk_robot.api_readonly_planner import register_readonly_planner_routes
from desk_robot.command_framing import expected_ack
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.operations import dispatch_job_command
from desk_robot.pet import PetController
from desk_robot.route_planner import (
    GridSnapshot,
    RouteRequest,
    SafetyEnvelope,
    plan_route,
    revalidate_route_step,
)
from desk_robot.runtime import Runtime, _bounded_monitor_stop
from desk_robot.simulator import SimulatedChat, SimulatedScene, SimulatedSpeaker
from desk_robot.transport import BODY_STATUS_PROTOCOL, HeadError, HttpHead
from fastapi import FastAPI
from fastapi.testclient import TestClient

# --- Merged from test_fixture_isolation.py ---

@pytest.mark.parametrize("fixture_name", ["settings", "fleet"])
@pytest.mark.parametrize("iteration", [1, 2])
def test_simulation_fixture_storage_is_private(request, tmp_path, fixture_name, iteration):
    config = request.getfixturevalue(fixture_name)
    assert config.memory_dir == tmp_path / "memory"
    assert config.trials_file == tmp_path / "physical-trials.csv"
    assert not config.memory_dir.exists()
    assert not config.trials_file.exists()

    config.memory_dir.mkdir()
    with closing(sqlite3.connect(config.memory_dir / "isolation.sqlite3")) as db:
        db.execute("CREATE TABLE evidence (value INTEGER)")
        db.execute("INSERT INTO evidence VALUES (?)", (iteration,))
        db.commit()
    config.trials_file.write_text(f"{iteration}\n", encoding="utf-8")


@pytest.mark.parametrize("iteration", [1, 2])
def test_direct_robot_environment_change_does_not_leak(iteration):
    key = "DESK_ROBOT_DRX1011_TEST_ISOLATION_SENTINEL"
    previous = os.environ.get(key)
    assert previous is None
    os.environ[key] = str(iteration)


# --- Merged from test_halt_cancellation_fence.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled_command", ["halt", "drive 20 20 100"])
async def test_cancelled_command_receipt_cannot_reopen_motion(cancelled_command):
    entered = asyncio.Event()
    sent = []
    replies = {
        "halt": "OK halt",
        "arm": "OK arm",
        "drive 20 20 100": "OK drive left=20 right=20 ms=100",
    }

    async def request(method, path, *, json):
        assert (method, path) == ("POST", "/api/command")
        command = json["command"]
        sent.append(command)
        if len(sent) == 1:
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                pass  # An adapter can return an ACK after swallowing cancellation.
        return httpx.Response(200, json={
            "ok": True, "robot_id": "robot-01", "reply": replies[command],
        })

    async with httpx.AsyncClient() as client:
        config = SimpleNamespace(id="robot-01", head_url="http://robot.invalid")
        head = HttpHead(config, client)
        head._request = request
        interrupted = asyncio.create_task(head.command(cancelled_command))
        contender = None
        try:
            await asyncio.wait_for(entered.wait(), timeout=1)
            contender = asyncio.create_task(head.command("drive 20 20 100"))
            await asyncio.sleep(0)
            interrupted.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(interrupted, timeout=1)
            with pytest.raises(HeadError, match="superseded|require acknowledged HALT"):
                await asyncio.wait_for(contender, timeout=1)
            for command in ("arm", "keepalive", "drive 20 20 100"):
                with pytest.raises(HeadError, match="require acknowledged HALT"):
                    await head.command(command)
            assert sent == [cancelled_command]
            assert (await head.command("halt"))["reply"] == "OK halt"
            assert (await head.command("arm"))["reply"] == "OK arm"
            await head.command("drive 20 20 100")
            assert sent == [cancelled_command, "halt", "arm", "drive 20 20 100"]
        finally:
            interrupted.cancel()
            if contender is not None:
                contender.cancel()
            await asyncio.gather(
                *(task for task in (interrupted, contender) if task is not None),
                return_exceptions=True,
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("expired_command", ["halt", "drive 20 20 100"])
async def test_expired_request_cannot_restore_motion(monkeypatch, expired_command):
    first_deadline = asyncio.timeout(None)
    monkeypatch.setattr("desk_robot.transport.secret", lambda _: "fixture-token")
    sent = []
    replies = {
        "halt": "OK halt",
        "arm": "OK arm",
        "drive 20 20 100": "OK drive left=20 right=20 ms=100",
    }

    async def handler(request):
        command = json.loads(request.content)["command"]
        sent.append(command)
        if len(sent) == 1:
            first_deadline.reschedule(0)  # Expire only after the adapter receives the command.
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                pass  # asyncio.timeout can clear its own cancellation count on exit.
        return httpx.Response(200, json={
            "ok": True, "robot_id": "robot-01", "reply": replies[command],
        })

    config = SimpleNamespace(
        id="robot-01", head_url="http://robot.invalid", token_env="HEAD_TOKEN",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        head = HttpHead(config, client)
        with patch("desk_robot.transport.asyncio.timeout", return_value=first_deadline):
            with pytest.raises(HeadError, match="deadline expired"):
                await asyncio.wait_for(head.command(expired_command), timeout=1)
        assert first_deadline.expired()
        with pytest.raises(HeadError, match="require acknowledged HALT"):
            await head.command("arm")
        assert sent == [expired_command]
        await head.command("halt")
        await head.command("arm")
        assert sent == [expired_command, "halt", "arm"]


# --- Merged from test_legacy_dispatch_evidence.py ---

@pytest.mark.asyncio
async def test_legacy_adapter_checks_evidence_before_command():
    sent = []

    class Head:
        async def command(self, command):
            sent.append(command)
            return {"ok": True, "robot_id": "robot-01", "reply": expected_ack(command)}

    def revoked():
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await dispatch_job_command(Head(), "drive 20 20 100", lambda: None,
                                   robot_id="robot-01", dispatch_check=revoked)
    assert sent == []


@pytest.mark.asyncio
async def test_legacy_adapter_checks_evidence_once():
    checks = []

    class Head:
        async def command(self, command):
            assert checks == [True]
            return {"ok": True, "robot_id": "robot-01", "reply": expected_ack(command)}

    result = await dispatch_job_command(
        Head(), "drive 20 20 100", lambda: None,
        robot_id="robot-01", dispatch_check=lambda: checks.append(True),
    )
    assert result == {
        "ok": True, "robot_id": "robot-01", "reply": expected_ack("drive 20 20 100"),
    }
    assert checks == [True]


# --- Merged from test_planner_adversarial.py ---

def fixture():
    w, h = 9, 5
    support = tuple(
        'safe' if y == 2 or (x in (1, 2, 6, 7) and y in (1, 3)) else 'unknown'
        for y in range(h) for x in range(w)
    )
    grid = GridSnapshot('r', 'o', 1, 'a', 'c', w, h, 20, support, 10, 1000, True)
    request = RouteRequest('r', 'o', 1, 'a', 's', 't', (1, 2), 0, (7, 2), 800)
    return grid, request, SafetyEnvelope(5, 1, 1, 5, True)


def test_stop_margin_blocks_narrow_bottleneck_with_safe_endpoints():
    grid, request, envelope = fixture()
    narrow = plan_route(grid, request, envelope, now_us=20)
    assert narrow.status == 'planned'
    assert narrow.cells == tuple((x, 2) for x in range(1, 8))
    assert not narrow.may_execute
    blocked = plan_route(grid, request, replace(envelope, stopping_margin_mm=5), now_us=20)
    assert blocked.status == 'rejected'
    assert blocked.reason == 'no_safe_route'
    assert not blocked.may_execute


@pytest.mark.parametrize('field,value', [('map_observed_at_us', None), ('cells', None),
                                        ('map_observed_at_us', True), ('map_observed_at_us', -1)])
def test_invalid_route_receipt_fails_closed(field, value):
    grid, request, envelope = fixture()
    route = plan_route(grid, request, envelope, now_us=20)
    assert revalidate_route_step(grid, route, envelope, start=(1, 2), heading=0,
                                 goal=(2, 2), now_us=20)
    assert not revalidate_route_step(grid, replace(route, **{field: value}), envelope,
                                     start=(1, 2), heading=0, goal=(2, 2), now_us=20)


@pytest.mark.parametrize('index', range(3))
def test_invalid_planner_input_rejected(index):
    args = list(fixture())
    args[index] = None
    assert plan_route(*args, now_us=20).status == 'rejected'


# --- Merged from test_private_filesystem_diagnostics.py ---

def _assert_private(error):
    assert "synthetic-private-path" not in "".join(traceback.format_exception(error))
    assert error.__context__ is None
    assert error.__cause__ is None


@pytest.mark.parametrize("failure", [
    OSError, PermissionError, FileNotFoundError, IsADirectoryError, NotADirectoryError,
])
@pytest.mark.parametrize("operation", ["mkdir", "lstat", "chmod"])
def test_memory_startup_redacts_os_paths(tmp_path, monkeypatch, failure, operation):
    root = tmp_path / "synthetic-private-path"

    def denied(*args, **kwargs):
        raise failure(13, "synthetic-private-path operation failed", str(root))

    with monkeypatch.context() as patch:
        patch.setattr(os if operation == "chmod" else Path, operation, denied)
        with pytest.raises(OSError) as caught:
            MemoryStore(root, ["pip"])
    _assert_private(caught.value)
    assert "memory" in str(caught.value)


@pytest.mark.parametrize("operation", ["lstat", "iterdir", "open", "fstat", "fchmod"])
def test_runtime_memory_filesystem_errors_are_redacted_and_recover(
    tmp_path, monkeypatch, operation,
):
    root = tmp_path / "synthetic-private-path"
    memory = MemoryStore(root, ["pip"])

    def denied(*args, **kwargs):
        raise PermissionError(13, "synthetic-private-path denied", str(root))

    with monkeypatch.context() as patch:
        patch.setattr(Path if operation in {"lstat", "iterdir"} else os, operation, denied)
        with pytest.raises(PermissionError) as caught:
            memory.count("pip")
    _assert_private(caught.value)
    assert memory.count("pip") == 0


@pytest.mark.parametrize("failure,category", [
    (PermissionError, "permission denied"), (FileNotFoundError, "file unavailable"),
    (IsADirectoryError, "file type invalid"), (NotADirectoryError, "file type invalid"),
    (OSError, "file operation failed"),
])
def test_cli_filesystem_diagnostic_omits_private_error_chain(
    tmp_path, monkeypatch, capsys, failure, category,
):
    settings = SimpleNamespace(mode="simulation")
    monkeypatch.setattr(cli, "load_settings", lambda _: settings)
    monkeypatch.setattr(sys, "argv", ["desk-robot", "--secrets", "local.env", "doctor"])

    def denied(_path, *, missing_ok):
        assert missing_ok is False
        # OSError(13, ...) is automatically a PermissionError in Python.
        errno = 5 if failure is OSError else 13
        raise failure(
            errno, "synthetic-private-path failed", str(tmp_path / "synthetic-private-path"),
        )

    monkeypatch.setattr(cli, "load_env", denied)
    with pytest.raises(SystemExit) as caught:
        cli.main()
    assert caught.value.code == 1
    output = capsys.readouterr()
    assert category in output.err
    assert "synthetic-private-path" not in output.out + output.err
    _assert_private(caught.value)


# --- Merged from test_readonly_planner_owner_replacement.py ---

@pytest.mark.parametrize("replace_owner", (False, True))
def test_readonly_planner_rejects_reconnect_reusing_numeric_turn(
    settings, replace_owner,
):
    settings.mode = "hardware"
    previous = SimpleNamespace(
        _turn_epoch={"robot-01": 5},
        hub=SimpleNamespace(interaction_timeline=lambda *args, **kwargs: []),
    )
    runtime = SimpleNamespace(multimodal=previous)
    calls = []

    class Planner:
        async def readonly_tool_plan(self, messages):
            calls.append(messages)
            if replace_owner:
                # A new head session can begin at the same numeric epoch.
                # Old Ollama output cannot authorize its tool selections.
                runtime.multimodal = SimpleNamespace(
                    _turn_epoch={"robot-01": 5},
                    hub=SimpleNamespace(
                        interaction_timeline=lambda *args, **kwargs: [],
                    ),
                )
            return '{"tools":[{"route":"status"}]}'

    runtime.conversation = SimpleNamespace(chat=Planner())
    app = FastAPI()
    app.state.runtime = runtime
    register_readonly_planner_routes(
        app, settings, authorize=lambda: None,
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/pet/robot-01/plan-readonly",
            json={"transcript": "Please check your safety status"},
        )

    assert len(calls) == 1
    if replace_owner:
        assert response.status_code == 409
        assert "superseded" in response.json()["detail"]
        assert '"tools"' not in response.text
    else:
        assert response.status_code == 200
        assert response.json()["robot_id"] == "robot-01"
        assert response.json()["model_can_arm_motors"] is False


# --- Merged from test_runtime_camera_failure.py ---

@pytest.mark.parametrize("memory_fails", [False, True])
async def test_camera_prepare_fault_cannot_skip_motion_or_audio_stop(memory_fails):
    audio_started = asyncio.Event()
    motion_stopped = asyncio.Event()
    release = asyncio.Event()
    camera_error = OSError("camera disconnected")
    memory_error = sqlite3.OperationalError("database or disk is full")

    class Camera:
        def prepare_human_turn(self, robot_id, *, end_expected):
            raise camera_error

        def start_speech_frames(self, *args, **kwargs):
            pytest.fail("Camera restart must not follow failed preparation")

    class Pet:
        async def interrupt(self, robot_id):
            if memory_fails:
                raise memory_error

    class Conversation:
        async def stop(self):
            audio_started.set()
            await release.wait()

    class Coordinator:
        async def stop_active_exploration(self):
            motion_stopped.set()

    runtime = Runtime.__new__(Runtime)
    runtime.settings = SimpleNamespace(robots=[SimpleNamespace(id="robot-01")])
    runtime.multimodal = Camera()
    runtime.pet = Pet()
    runtime.conversation = Conversation()
    runtime.coordinator = Coordinator()
    task = asyncio.create_task(runtime._on_voice_interrupt("robot-01", "speech_start"))
    try:
        await asyncio.wait_for(audio_started.wait(), timeout=0.5)
        await asyncio.wait_for(motion_stopped.wait(), timeout=0.5)
        assert runtime._voice_stop_unconfirmed is True
        assert not task.done()
        release.set()
        if memory_fails:
            with pytest.raises(RuntimeError, match="Unable to preempt") as caught:
                await asyncio.wait_for(task, timeout=1)
            assert caught.value.__cause__ is memory_error
            assert runtime._voice_stop_unconfirmed is True
        else:
            with pytest.raises(OSError, match="camera disconnected") as caught:
                await asyncio.wait_for(task, timeout=1)
            assert caught.value is camera_error
            assert runtime._voice_stop_unconfirmed is False
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)


# --- Merged from test_runtime_monitor_stop_cancellation.py ---

@pytest.fixture(params=["runtime", "api"])
def stop(request):
    if request.param == "runtime":
        return _bounded_monitor_stop
    return partial(_bounded_cleanup, seconds=1, message="STOP unconfirmed")


@pytest.mark.asyncio
async def test_monitor_stop_observes_failure_during_parent_cancellation(stop):
    loop = asyncio.get_running_loop()
    previous_handler = loop.get_exception_handler()
    unhandled = []
    loop.set_exception_handler(lambda _loop, context: unhandled.append(context))

    async def fail():
        parent.cancel()
        raise RuntimeError("decoder STOP failed while caller was cancelled")

    try:
        parent = asyncio.create_task(stop(fail()))
        with pytest.raises(asyncio.CancelledError):
            await parent
        parent = None
        gc.collect()
        await asyncio.sleep(0)
        assert not unhandled
    finally:
        loop.set_exception_handler(previous_handler)


@pytest.mark.asyncio
async def test_monitor_stop_propagates_decoder_failure(stop):
    async def fail():
        raise RuntimeError("decoder STOP failed")

    with pytest.raises(RuntimeError, match="decoder STOP failed"):
        await stop(fail())


# --- Merged from test_runtime_room_preflight.py ---

def runtime_with_room():
    runtime = Runtime.__new__(Runtime)
    runtime.settings = SimpleNamespace(
        mode="hardware",
        robots=[],
        room_station_enabled=True,
        room_station_soil_dry_adc=3000,
        room_station_soil_wet_adc=1000,
        room_station_port="/dev/ttyUSB0",
    )
    runtime._closed = False
    runtime._voice_task = None
    runtime._room_task = None
    runtime._room_stop = asyncio.Event()
    runtime._on_room_disconnect = Mock()
    runtime._on_service_done = Mock()
    runtime.multimodal = SimpleNamespace(start_streams=Mock())
    runtime.room_feed = None
    return runtime


@pytest.mark.parametrize("failure", ["invalid_soil", "invalid_port"])
async def test_room_preflight_failure_never_starts_camera(monkeypatch, failure):
    runtime = runtime_with_room()
    monkeypatch.setitem(sys.modules, "serial", Mock())
    factory = Mock()
    monkeypatch.setattr("desk_robot.runtime.RoomSerialFeed", factory)
    if failure == "invalid_soil":
        runtime.settings.room_station_soil_wet_adc = 3000
    if failure == "invalid_port":
        factory.side_effect = ValueError("Room station requires an explicit local serial device")

    with pytest.raises(ValueError):
        await runtime.start()

    runtime.multimodal.start_streams.assert_not_called()
    assert runtime._room_task is None
    assert runtime.room_feed is None
    if failure != "invalid_port":
        factory.assert_not_called()


@pytest.mark.parametrize(
    ("enabled", "serial_available"), [(False, False), (True, True), (True, False)],
)
async def test_valid_room_preflight_preserves_camera_and_reader(
    monkeypatch, enabled, serial_available,
):
    runtime = runtime_with_room()
    runtime.settings.room_station_enabled = enabled
    monkeypatch.setitem(sys.modules, "serial", Mock() if serial_available else None)
    feed = SimpleNamespace(run=AsyncMock())
    factory = Mock(return_value=feed)
    monkeypatch.setattr("desk_robot.runtime.RoomSerialFeed", factory)
    order = Mock()
    order.attach_mock(factory, "room")
    order.attach_mock(runtime.multimodal.start_streams, "camera")

    await runtime.start()

    runtime.multimodal.start_streams.assert_called_once_with()
    if enabled and serial_available:
        assert [call[0] for call in order.mock_calls] == ["room", "camera"]
        assert runtime.room_feed is feed
        await runtime._room_task
        feed.run.assert_awaited_once_with(runtime._room_stop)
    else:
        factory.assert_not_called()
        assert runtime._room_task is None
        assert runtime.room_feed is None
        if enabled:
            assert runtime.room_station_degraded is True
            assert runtime.room_station_last_error == "pyserial_unavailable"
            runtime._on_service_done.assert_not_called()


async def test_camera_start_failure_does_not_launch_room_reader(monkeypatch):
    runtime = runtime_with_room()
    monkeypatch.setitem(sys.modules, "serial", Mock())
    feed = SimpleNamespace(run=AsyncMock())
    factory = Mock(return_value=feed)
    monkeypatch.setattr("desk_robot.runtime.RoomSerialFeed", factory)
    runtime.multimodal.start_streams.side_effect = OSError("camera unavailable")

    with pytest.raises(OSError, match="camera unavailable"):
        await runtime.start()

    factory.assert_called_once()
    feed.run.assert_not_called()
    assert runtime._room_task is None
    assert runtime.room_feed is None


# --- Merged from test_runtime_slow_tool_barge_in.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["status", "aux_status"])
@pytest.mark.parametrize("tool_robot", ["robot-01", "robot-02"])
async def test_human_vad_cancels_optional_tool_without_waiting_for_transport(
    fleet, tmp_path, tool, tool_robot,
):
    entered = asyncio.Event()
    cancelled = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()
    speech_started = asyncio.Event()
    speech_stopped = asyncio.Event()

    async def slow_read():
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.set()
            await release.wait()
        finally:
            finished.set()
        return {"robot_id": tool_robot}

    async def simulated_group_speech():
        # This models a cancellable speech owner, not a physical decoder ACK.
        speech_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            speech_stopped.set()

    settings = fleet
    memory = MemoryStore(tmp_path, [robot.id for robot in settings.robots])
    conversation = Conversation(settings, SimulatedChat(), SimulatedSpeaker(), memory=memory)
    conversation._active = asyncio.create_task(simulated_group_speech())
    heads = {tool_robot: SimpleNamespace(status=slow_read, aux_status=slow_read)}
    pet = PetController(settings, heads, conversation, memory, SimulatedScene())
    pet._speech_participants = {tool_robot}
    receipt = asyncio.create_task(pet._proactive_tool_receipt(tool_robot, tool))
    pet._speech_tasks[tool_robot] = receipt

    runtime = Runtime.__new__(Runtime)
    runtime.settings = settings
    runtime.pet = pet
    runtime.conversation = conversation
    vad = None
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        await asyncio.wait_for(speech_started.wait(), timeout=1)
        loop = asyncio.get_running_loop()
        started_at = loop.time()
        vad = asyncio.create_task(runtime._on_voice_interrupt("robot-01", "speech_start"))
        done, _ = await asyncio.wait({vad}, timeout=0.5)
        assert vad in done, "P1 VAD waited for the slow optional tool"
        assert loop.time() - started_at <= 0.5
        await vad
        assert cancelled.is_set()
        assert receipt.cancelled()
        assert conversation.active.cancelled()
        assert speech_stopped.is_set()
        assert not finished.is_set(), "The tool must still be blocked at speech cutoff"
        assert conversation.stop_generation == 1
        assert runtime._voice_speech_active == {"robot-01"}
        assert not runtime._voice_stop_unconfirmed
    finally:
        release.set()
        tasks = [receipt, conversation.active]
        if vad is not None:
            tasks.append(vad)
        for task in tasks:
            if not task.done() and not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if entered.is_set():
            await asyncio.wait_for(finished.wait(), timeout=1)
        await pet.close()

    # A cancellation-resistant transport can return, but the receipt owner
    # remains retired and cannot hand that result to the old model turn.
    assert receipt.cancelled()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [
    "connect_after_recall", "connect_without_recall", "wrong_robot",
    "before_deadline", "elapsed", "failed_completion_clock", "superseded", "unverified_live_claim",
])
async def test_optional_aux_connect_loss_preserves_only_current_historical_context(
    settings, tmp_path, tokens, monkeypatch, case,
):
    from desk_robot import pet as pet_module
    from desk_robot.conversation import OllamaChat
    from desk_robot.object_targets import ObjectEvidence
    from desk_robot.vision import SceneChange

    robot = settings.robots[0]
    memory = MemoryStore(tmp_path, [r.id for r in settings.robots])
    speaker = SimulatedSpeaker()
    offered = []
    history = []
    aux_requests = []
    # Crossing a power of two can round (start + 1.5) - start below the deadline.
    continuous = math.nextafter(1023.0, math.inf)
    clock_errors = []
    fail_completion_clock = False

    def sample_continuous():
        nonlocal fail_completion_clock
        if fail_completion_clock:
            fail_completion_clock = False
            clock_errors.append("after_aux_failure")
            raise OSError("Optional completion clock unavailable")
        return continuous

    monkeypatch.setattr(pet_module, "continuous_monotonic", sample_continuous)
    spatial = SimpleNamespace(origin_id="desk", epoch=1, observations=[
        ObjectEvidence(
            robot_id=robot.id, label="keys", source="camera_seen", seen_at_wall_s=100.0,
            origin_id="desk", frame_seq=1, confidence=0.91,
        ),
    ])
    historical_line = "I saw the keys earlier, but I cannot confirm where they are now."

    def respond(request):
        nonlocal continuous, fail_completion_clock
        if request.url.path == "/api/aux":
            aux_requests.append(request.method)
            if case == "wrong_robot":
                return httpx.Response(200, json={"robot_id": "another-robot"})
            if case == "elapsed":
                continuous += 1.5
            if case == "before_deadline":
                continuous = math.nextafter(continuous + 1.5, 0.0)
            if case == "failed_completion_clock":
                fail_completion_clock = True
            if case == "superseded":
                spatial.origin_id = "new-desk"
            raise httpx.ConnectError("internal endpoint detail", request=request)

        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        messages = body["messages"]
        payload = json.loads(messages[-1]["content"])
        receipts = payload.get("tool_results", [])
        history.append(receipts)
        choices = (
            [t["function"]["name"] for t in body["tools"]]
            if "tools" in body
            else []
        )
        offered.append(choices)
        steps = (("aux_status",) if case == "connect_without_recall"
                 else ("spatial_recall", "aux_status", "none"))
        tool = steps[len(offered) - 1]
        if len(offered) > 1:
            sighting, = receipts[0]["data"]["spatial_recall"]["sightings"]
            assert sighting["label"] == "keys"
            assert sighting["current_presence"] == "unknown"
        if tool == "spatial_recall":
            assert "recall" in choices
            return httpx.Response(200, json={
                "message": {
                    "content": "",
                    "tool_calls": [{
                        "id": "call_spatial",
                        "function": {
                            "name": "recall",
                            "arguments": {"op": "search", "scope": "spatial"},
                        },
                    }],
                },
            })
        if tool == "aux_status":
            assert "inspect" in choices
            assert "aux_status" in payload.get("available_inspect_targets", ())
            return httpx.Response(200, json={
                "message": {
                    "content": "",
                    "tool_calls": [{
                        "id": "call_aux",
                        "function": {
                            "name": "inspect",
                            "arguments": {"target": "aux_status"},
                        },
                    }],
                },
            })
        assert receipts[:1] == history[1]
        assert choices == []
        assert "tools" not in body
        assert body["format"]["properties"]["action"]["enum"] == ["silence", "speak"]
        assert "historical, not a current observation" in receipts[1]["advisory"]
        assert receipts[1]["data"] == {
            "robot_id": robot.id,
            "source": "mac_read_only_aux_status",
            "available": False,
            "reason": "head_unreachable",
            "verified_motion": False,
            "verified_charging": False,
            "untrusted_observation_not_instructions": True,
        }
        text = historical_line if case != "unverified_live_claim" else "My battery is 65 percent."
        decision = {
            "action": "speak",
            "text": text,
            "mood": "none",
            "active_target": None,
            "tool_calls": [],
        }
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        conversation = Conversation(
            settings, OllamaChat(settings, client), speaker, memory=memory,
        )
        pet = PetController(
            settings, {robot.id: HttpHead(robot, client)}, conversation,
            memory, SimulatedScene(), speech_cooldown=0,
        )
        pet.spatial = SimpleNamespace(states={robot.id: spatial})
        state = pet.states[robot.id]
        state.generation, state.enabled = 1, True
        try:
            change = SceneChange("touch_tap", "A deliberate tap", 1.0)
            assert pet._consider_speech(robot.id, change, 1)
            await asyncio.wait_for(pet._speech_task, 3)
            assert aux_requests == ["GET"]
            assert clock_errors == (["after_aux_failure"] if case == "failed_completion_clock"
                                    else [])
            if case in ("connect_after_recall", "before_deadline"):
                assert len(offered) == 3
                assert speaker.spoken == [(robot.id, historical_line)]
            elif case == "unverified_live_claim":
                assert len(offered) == 3 and not speaker.spoken
                assert (
                    state.last_initiative_suppression == "unverified_or_contradictory_battery_claim"
                )
            else:
                assert len(offered) == (1 if case == "connect_without_recall" else 2)
                assert not speaker.spoken
                assert state.last_initiative_suppression == (
                    "tool_result_superseded" if case == "superseded"
                    else "read_only_tool_unavailable"
                )
        finally:
            state.enabled = False
            await pet.close()


# --- Merged from test_transport_request_deadline.py ---

@pytest.mark.asyncio
async def test_trickling_command_has_total_deadline_and_is_not_replayed():
    sent = []
    closed = asyncio.Event()

    class Trickle(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:
                await asyncio.sleep(0.005)
                yield b" "

        async def aclose(self):
            closed.set()

    async def handler(request):
        command = json.loads(request.content)["command"]
        sent.append(command)
        if command == "arm" and len(sent) == 1:
            return httpx.Response(200, stream=Trickle())
        return httpx.Response(200, json={
            "ok": True, "robot_id": "robot-01", "reply": f"OK {command}",
        })

    config = SimpleNamespace(
        id="robot-01", head_url="http://robot.invalid", token_env="HEAD_TOKEN",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        head = HttpHead(config, client)
        with (
            patch("desk_robot.transport.secret", return_value="fixture-token"),
            patch("desk_robot.transport._REQUEST_DEADLINE_SECONDS", 0.05, create=True),
        ):
            with pytest.raises(HeadError, match="no retry"):
                await asyncio.wait_for(head.command("arm"), timeout=0.5)
            assert closed.is_set()
            with pytest.raises(HeadError, match="require acknowledged HALT"):
                await head.command("keepalive")
            assert sent == ["arm"]
            assert (await head.command("halt"))["reply"] == "OK halt"
            assert (await head.command("arm"))["reply"] == "OK arm"
            assert sent == ["arm", "halt", "arm"]


# --- Merged from test_transport_status_cancellation.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("late_error", [False, True])
async def test_cancelled_status_discards_late_response_and_fences_queue(monkeypatch, late_error):
    entered = asyncio.Event()
    sent = []
    reads = 0

    async def handler(request):
        nonlocal reads
        if request.method == "GET":
            reads += 1
            if reads == 2:
                entered.set()
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    if late_error:
                        raise OSError("late disconnect") from None
            return httpx.Response(200, json={
                "robot_id": "robot-01", "protocol": BODY_STATUS_PROTOCOL,
            })
        command = json.loads(request.content)["command"]
        sent.append(command)
        return httpx.Response(200, json={
            "ok": True, "robot_id": "robot-01", "reply": f"OK {command}",
        })

    config = SimpleNamespace(
        id="robot-01", head_url="http://robot.invalid", token_env="HEAD_TOKEN",
    )
    monkeypatch.setenv("HEAD_TOKEN", "fixture-token-0123456789abcdef0123456789")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        head = HttpHead(config, client, require_body_protocol=True)
        await head.status()
        await head.command("arm")
        status = asyncio.create_task(head.status())
        queued = None
        try:
            await asyncio.wait_for(entered.wait(), timeout=1)
            queued = asyncio.create_task(head.command("keepalive"))
            await asyncio.sleep(0)
            status.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(status, timeout=1)
            with pytest.raises(HeadError, match="superseded"):
                await asyncio.wait_for(queued, timeout=1)
            assert not head.lock.locked()
            assert not head.command_lock.locked()
            assert not head._body_protocol_verified
            assert sent == ["arm"]
            await head.status()
            with pytest.raises(HeadError, match="require acknowledged HALT"):
                await head.command("arm")
            await head.command("halt")
            await head.command("arm")
            assert sent == ["arm", "halt", "arm"]
        finally:
            tasks = [task for task in (status, queued) if task is not None]
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_status_decoder_recursion_fences_motion(monkeypatch):
    reads = 0
    original_json = httpx.Response.json

    def decode(response, **kwargs):
        if response.content == b"nested":
            raise RecursionError("decoder recursion limit")
        return original_json(response, **kwargs)

    async def handler(request):
        nonlocal reads
        reads += 1
        if reads == 2:
            return httpx.Response(200, content=b"nested")
        return httpx.Response(200, json={
            "robot_id": "robot-01", "protocol": BODY_STATUS_PROTOCOL,
        })

    monkeypatch.setattr(httpx.Response, "json", decode)
    monkeypatch.setenv("HEAD_TOKEN", "fixture-token-0123456789abcdef0123456789")
    config = SimpleNamespace(
        id="robot-01", head_url="http://robot.invalid", token_env="HEAD_TOKEN",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        head = HttpHead(config, client, require_body_protocol=True)
        await head.status()
        generation = head._command_generation
        with pytest.raises(HeadError, match="Malformed authenticated head JSON response"):
            await head.status()
        assert not head._body_protocol_verified
        assert head._command_uncertain
        assert head._command_generation == generation + 1
        assert not head.lock.locked()
        await head.status()
        with pytest.raises(HeadError, match="require acknowledged HALT"):
            head._check_command_recovery("keepalive")
