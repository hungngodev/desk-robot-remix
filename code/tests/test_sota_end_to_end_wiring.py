"""End-to-end integration tests verifying all five SOTA subsystems run on live paths."""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import sys
import time
import types
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.async_tool_scheduler import AsyncToolLease
from desk_robot.brain_arbiter import (
    EvidenceClaimGrant,
    ReceptivitySnapshot,
    claim_grant_allows,
)
from desk_robot.conversation import Conversation
from desk_robot.dock_vision import DockCameraCalibration
from desk_robot.memory import MemoryStore
from desk_robot.operations import OperationError
from desk_robot.pet import PetController
from desk_robot.route_planner import SafetyEnvelope
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.spatial_bracket import BracketError
from desk_robot.spatial_frames import PlanarTransform, map_odom_transform
from desk_robot.spatial_projection import FloorProjectionCalibration
from desk_robot.spatial_runtime import SpatialRuntime
from desk_robot.vision import SceneChange

ROOT = Path(__file__).resolve().parents[1]


def _load_bridge(monkeypatch):
    from desk_robot import realtime_omni_protocol as wire_protocol

    monkeypatch.setitem(sys.modules, "desk_robot_omni_wire", wire_protocol)
    monkeypatch.syspath_prepend(str(ROOT / "laptop/server/overlay"))
    spec = importlib.util.spec_from_file_location(
        "test_e2e_bridge", ROOT / "laptop/server/overlay/desk_robot_bridge.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    monkeypatch.setitem(sys.modules, spec.name, module)
    core = types.ModuleType("core")
    core.__path__ = []
    utils = types.ModuleType("core.utils")
    utils.__path__ = []
    dialogue = types.ModuleType("core.utils.dialogue")

    class Message:
        def __init__(self, role, content=None, uniq_id=None, tool_calls=None, tool_call_id=None):
            self.role = role
            self.content = content
            self.uniq_id = uniq_id
            self.tool_calls = tool_calls
            self.tool_call_id = tool_call_id

    dialogue.Message = Message
    monkeypatch.setitem(sys.modules, "core", core)
    monkeypatch.setitem(sys.modules, "core.utils", utils)
    monkeypatch.setitem(sys.modules, "core.utils.dialogue", dialogue)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", "s" * 40)
    monkeypatch.setenv(
        "DESK_ROBOT_DEVICE_MAP", '{"robot-01": "mac-01", "robot-02": "mac-02"}'
    )
    spec.loader.exec_module(module)
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", module)
    return module


def _load_native(monkeypatch, bridge=None):
    if bridge is None:
        locks: dict[str, asyncio.Lock] = {}
        bridge = SimpleNamespace(
            connections={},
            robot_for_device=lambda dev: "robot-01" if dev == "mac-01" else None,
            lease_stopping=False,
            lease_ids=frozenset(),
            lease_until=0.0,
            speaker_locks=locks,
            speaker_lock_for=lambda dev: locks.setdefault(dev, asyncio.Lock()),
            human_speech_active=lambda: False,
            voice_turn_generation={"mac-01": 1},
            BRIDGE_SESSION_ID="bridge_s1",
        )
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", bridge)
    monkeypatch.syspath_prepend(str(ROOT / "laptop/server/overlay"))
    spec = importlib.util.spec_from_file_location(
        "desk_robot_native_omni_e2e",
        ROOT / "laptop/server/overlay/desk_robot_native_omni.py",
    )
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module, bridge


@pytest.mark.asyncio
async def test_memory_admission_wired_through_runtime_conversation_and_api(fleet, tokens):
    rt = await Runtime.create(fleet)
    try:
        app = create_app(fleet, runtime=rt)
        async with app.router.lifespan_context(app):
            r1 = fleet.robot("robot-01")
            r2 = fleet.robot("robot-02")
            await rt.conversation._persist_spoken_turn(
                r1, "Look, a brass key on the desk!", [r1, r2],
            )
            assert rt.memory_admission.metrics()["admitted_optional_count"] == 2
            assert any("brass key" in entry.summary for entry in rt.memory.recent("robot-01"))
            assert any("brass key" in entry.summary for entry in rt.memory.recent("robot-02"))

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                res = await client.put(
                    "/v1/pet/robot-01/core-memory/favorite_snack",
                    json={"value": "espresso beans"},
                    headers={"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"},
                )
                assert res.status_code == 200
                assert res.json()["changed"] is True
            assert rt.memory_admission.metrics()["committed_required_count"] >= 1
            assert any(
                fact.slot == "favorite_snack" and fact.value == "espresso beans"
                for fact in rt.memory.core_facts("robot-01")
            )
    finally:
        if not rt._closed:
            await rt.close()
    assert rt.memory_admission.metrics()["sealed"] is True
    assert rt.process_shutdown_confirmed is True


@pytest.mark.asyncio
@pytest.mark.parametrize(("source", "reported_backend"), [
    ("preflight", "stepper_28byj48"),
    ("active_health", "stepper_28byj48"),
    ("accepted_receipt", "stepper_28byj48"),
    ("preflight", "dc_pwm_guarded"),
])
@pytest.mark.parametrize("work_state", ["queued", "running", "swallows_cancel", "completed"])
async def test_current_body_fault_revokes_runtime_optional_work(
    fleet, source, reported_backend, work_state,
):
    rt = await Runtime.create(fleet)
    entered, release = asyncio.Event(), asyncio.Event()

    async def work():
        entered.set()
        if work_state == "completed":
            return {"current": True}
        try:
            await release.wait()
        except asyncio.CancelledError:
            if work_state != "swallows_cancel":
                raise
            await release.wait()
        return {"current": True}

    now = time.monotonic()
    lease = AsyncToolLease(
        "fault-target", "status", "robot-01", "head-session", 1, 0,
        "WHEN_IDLE", now, now + 30,
    )
    peer = AsyncToolLease(
        "unaffected-peer", "status", "robot-02", "peer-session", 1, 0,
        "WHEN_IDLE", now, now + 30,
    )
    owned = AsyncToolLease(
        "coordinator-owned", "status", "robot-01", "head-session", 1, 0,
        "WHEN_IDLE", now, now + 30, coordinator_owned=True,
    )
    scheduler = rt.tool_scheduler
    # Real host ownership with controlled head I/O, not a hardware-startup trial.
    rt.settings.mode = "hardware"
    robot = rt.settings.robot("robot-01")
    robot.motion_enabled = True
    robot.motor_backend = "stepper_28byj48"
    body = {
        "robot_id": "robot-01", "backend": reported_backend,
        "armed": source == "active_health", "touch": {"active": False},
        "safety": {"required": True, "ready": False, "fault": "floor_out_of_range"},
    }

    async def status():
        return body

    rt.coordinator.heads["robot-01"].status = status
    scheduler.admit(peer, release.wait, request_signature=peer.tool_call_id)
    scheduler.admit(owned, release.wait, request_signature=owned.tool_call_id)
    scheduler.admit(lease, work, request_signature=lease.tool_call_id)
    try:
        if work_state == "completed":
            assert await scheduler.await_retired(lease.tool_call_id)
            assert scheduler.result(lease.tool_call_id) == {"current": True}
        elif work_state != "queued":
            await asyncio.wait_for(entered.wait(), timeout=1)

        if source == "accepted_receipt":
            rt.coordinator._record_local_fault("robot-01", body)
        else:
            with pytest.raises(OperationError):
                if source == "preflight":
                    await rt.coordinator.operator_arm("robot-01")
                else:
                    await rt.coordinator._assert_armed_health("robot-01")

        assert not scheduler.can_publish_context(
            lease.tool_call_id, now=time.monotonic(), current_turn_gen=1,
            current_connection_id="head-session", current_consent_epoch=0,
        )
        with pytest.raises(OperationError, match="local fault latched"):
            await rt.coordinator.operator_arm("robot-01")
        release.set()
        assert await scheduler.await_retired(lease.tool_call_id)
        assert await scheduler.await_retired(peer.tool_call_id)
        assert await scheduler.await_retired(owned.tool_call_id)
        assert scheduler.result(lease.tool_call_id) is None
        assert scheduler.state(peer.tool_call_id) == "succeeded"
        assert scheduler.state(owned.tool_call_id) == "succeeded"
    finally:
        release.set()
        await rt.close()


@pytest.mark.asyncio
async def test_async_tool_scheduler_wired_in_runtime_stop_and_native_omni_batch(
    fleet, monkeypatch, tokens
):
    rt = await Runtime.create(fleet)
    try:
        started = asyncio.Event()

        async def blocked_read():
            started.set()
            await asyncio.sleep(10.0)
            return {"robot_id": "robot-01"}

        now = time.monotonic()
        lease_r1 = AsyncToolLease(
            tool_call_id="r1-stop-test",
            route="status",
            robot_id="robot-01",
            connection_id="c1",
            turn_gen=1,
            consent_epoch=0,
            delivery_policy="WHEN_IDLE",
            created_at=now,
            deadline_at=now + 10.0,
        )
        lease_r2 = AsyncToolLease(
            tool_call_id="r2-unaffected",
            route="status",
            robot_id="robot-02",
            connection_id="c2",
            turn_gen=1,
            consent_epoch=0,
            delivery_policy="WHEN_IDLE",
            created_at=now,
            deadline_at=now + 10.0,
        )
        rt.tool_scheduler.admit(lease_r1, blocked_read, now=now)
        rt.tool_scheduler.admit(lease_r2, lambda: asyncio.sleep(10.0), now=now)
        await started.wait()

        # Coordinator P0 stop on robot-01 preempts only robot-01 read-only leases.
        await rt.coordinator.stop("robot-01")
        assert await rt.tool_scheduler.await_retired("r1-stop-test", timeout=1.0) is True
        assert rt.tool_scheduler.state("r1-stop-test") == "cancelled"
        assert rt.tool_scheduler.state("r2-unaffected") == "running"
    finally:
        await rt.close()

    # Overlay _run_readonly_batch routes allowed reads via AsyncToolScheduler.
    native, bridge = _load_native(monkeypatch)
    plugins_pkg = types.ModuleType("plugins_func")
    plugins_pkg.__path__ = []
    funcs_pkg = types.ModuleType("plugins_func.functions")
    funcs_pkg.__path__ = []
    tools_mod = types.ModuleType("plugins_func.functions.desk_robot_tools")

    slow_entered = asyncio.Event()

    async def fake_call(conn, route, payload):
        _ = conn, payload
        if route == "status":
            return {
                "robot_id": "robot-01",
                "backend": "stepper_28byj48",
                "armed": False,
                "safety": {"ready": True, "fault": "none"},
                "ranges": {"valid_mask": 0, "mm": [0] * 5, "age_ms": [0] * 5},
                "motor_authorized": False,
            }
        slow_entered.set()
        await asyncio.sleep(10.0)
        return {"robot_id": "robot-01", "motor_authorized": False}

    tools_mod.call = fake_call
    monkeypatch.setitem(sys.modules, "plugins_func", plugins_pkg)
    monkeypatch.setitem(sys.modules, "plugins_func.functions", funcs_pkg)
    monkeypatch.setitem(sys.modules, "plugins_func.functions.desk_robot_tools", tools_mod)

    sent_ws: list[str] = []

    class FakeWs:
        async def send(self, msg):
            sent_ws.append(msg)

    conn = SimpleNamespace(
        device_id="mac-01",
        session_id="sess-e2e-1",
        client_listen_mode="realtime",
        conn_from_mqtt_gateway=False,
        client_is_speaking=False,
        websocket=FakeWs(),
    )
    bridge.connections["mac-01"] = conn
    session = native.NativeOmniSession(
        conn, url="ws://127.0.0.1:9001/v1/realtime?duplex=1", model="openbmb/MiniCPM-o-4_5",
        token=tokens["DESK_ROBOT_TOOL_TOKEN"],
    )
    session.connected = True
    native._sessions["mac-01"] = session

    facts = await session._run_readonly_batch([("status", {}, 0, 0)])
    assert len(facts) == 1
    assert session.native_readonly_tools_completed == 1
    assert session._tool_scheduler.state("robot-01:0:0:1:status") == "succeeded"

    slow_task = asyncio.create_task(session._run_readonly_batch([("power-status", {}, 0, 0)]))
    await slow_entered.wait()
    assert await native.suspend_proactive_for_operator(conn) is True
    assert session._pet_quiet is True
    await asyncio.wait_for(slow_task, timeout=1.0)
    assert session._tool_scheduler.state("robot-01:0:0:2:power-status") == "cancelled"


@pytest.mark.asyncio
async def test_duplex_arbiter_and_stop_latency_wired_in_overlay_and_bridge(monkeypatch, tokens):
    bridge = _load_bridge(monkeypatch)
    native, _ = _load_native(monkeypatch, bridge=bridge)

    sent_ws: list[str] = []
    fail_send = [False]

    class FakeWs:
        async def send(self, msg):
            if fail_send[0]:
                raise OSError("socket disconnected")
            sent_ws.append(msg)

    conn = SimpleNamespace(
        device_id="mac-01",
        session_id="sess-e2e-2",
        client_listen_mode="realtime",
        conn_from_mqtt_gateway=False,
        client_is_speaking=True,
        websocket=FakeWs(),
    )
    bridge.connections["mac-01"] = conn
    session = native.NativeOmniSession(
        conn, url="ws://127.0.0.1:9001/v1/realtime?duplex=1", model="openbmb/MiniCPM-o-4_5",
        token=tokens["DESK_ROBOT_TOOL_TOKEN"],
    )
    native._sessions["mac-01"] = session

    # Overlap pauses unsolicited P3 until barge resolves it.
    assert session.note_voice_overlap() == "pending_overlap"
    assert native.passive_speech_allowed("robot-01") is False
    await session.barge()
    assert native.passive_speech_allowed("robot-01") is True
    st = native.status("mac-01")
    assert st["stop_traces_recorded"] >= 1
    assert st["stop_unconfirmed_deliveries"] == 1
    trace = native._stop_latency_recorder.recent()[-1]
    assert trace.robot_id == "robot-01"
    assert trace.connection_id == session._head_session_id
    assert trace.stop_sent_at is not None
    assert trace.onset_at is trace.vad_commit_at is trace.fence_at is None
    assert trace.head_received_at is trace.digital_cutoff_at is None
    assert trace.confirmed_delivery is trace.confirmed_drain is False
    assert all(value is None for value in trace.hop_durations_ms().values())

    fail_send[0] = True
    with pytest.raises(OSError):
        await native.flush_head(session, force=True)
    st_fail = native.status("mac-01")
    assert st_fail["stop_unconfirmed_deliveries"] == 2
    assert native._stop_latency_recorder.recent()[-1].stop_sent_at is None

    fail_send[0] = False
    for adapter in (None, native):
        await bridge._send_urgent_flush_stop(conn, adapter)
        bridge_trace = bridge._bridge_stop_latency_recorder.recent()[-1]
        assert bridge_trace.robot_id == "robot-01"
        assert bridge_trace.connection_id == conn.session_id
        assert bridge_trace.stop_sent_at is not None
        assert bridge_trace.playback_gen is None
        assert bridge_trace.onset_at is bridge_trace.vad_commit_at is bridge_trace.fence_at is None
        assert bridge_trace.head_received_at is bridge_trace.digital_cutoff_at is None
        assert bridge_trace.confirmed_delivery is bridge_trace.confirmed_drain is False
        assert all(value is None for value in bridge_trace.hop_durations_ms().values())
        fail_send[0] = True
        with pytest.raises(OSError):
            await bridge._send_urgent_flush_stop(conn, adapter)
        assert bridge._bridge_stop_latency_recorder.recent()[-1].stop_sent_at is None
        fail_send[0] = False


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_send", [False, True])
@pytest.mark.parametrize("entrypoint", ["barge", "_reserve_tool_speech"])
async def test_native_stop_attempts_head_flush_when_wire_bookkeeping_fails(
    monkeypatch, tokens, fail_send, entrypoint,
):
    bridge = _load_bridge(monkeypatch)
    native, _ = _load_native(monkeypatch, bridge=bridge)
    sent = []

    class FakeWs:
        async def send(self, message):
            sent.append(message)
            if fail_send:
                raise OSError("head disconnected")

    conn = SimpleNamespace(
        device_id="mac-01", session_id="wire-failure", client_is_speaking=True,
        client_listen_mode="realtime", conn_from_mqtt_gateway=False, websocket=FakeWs(),
    )
    bridge.connections["mac-01"] = conn
    session = native.NativeOmniSession(
        conn, url="ws://127.0.0.1:9001/v1/realtime?duplex=1", model="openbmb/MiniCPM-o-4_5",
        token=tokens["DESK_ROBOT_TOOL_TOKEN"],
    )
    native._sessions["mac-01"] = session
    native._output_owner = "mac-01"
    before_generation = session._generation

    def failed_interrupt():
        raise RuntimeError("Retiring response ledger exhausted")

    monkeypatch.setattr(session.wire, "interrupt", failed_interrupt)
    with pytest.raises((RuntimeError, OSError)):
        await getattr(session, entrypoint)()
    assert session._generation > before_generation
    assert len(sent) == 1
    assert '"state": "stop"' in sent[0]
    assert native._output_owner == native._output_owner_unverified == "mac-01"
    trace = native._stop_latency_recorder.recent()[-1]
    assert (trace.stop_sent_at is None) is fail_send
    assert trace.head_received_at is trace.digital_cutoff_at is None
    assert trace.confirmed_delivery is False


@pytest.mark.parametrize(("event", "transition", "sends"), [
    ("whistle", "absent", 1),
    ("whistle", "receptive", 1),
    ("whistle", "refresh", 1),
    ("whistle", "peer_focus", 1),
    ("whistle", "focus", 1),
    ("whistle", "focus_clear", 1),
    ("whistle", "dismiss", 0),
    ("whistle", "dismiss_at_send", 0),
    ("whistle", "withdraw", 0),
    ("whistle", "expired", 0),
    ("whistle", "expired_refresh", 0),
    ("whistle", "wrong_session", 0),
    ("whistle", "consent", 0),
    ("scheduled", "receptive", 1),
    ("scheduled", "focus_clear", 1),
    ("scheduled", "before_start", 1),
    ("touch", "focus", 1),
    ("camera_touch", "focus", 1),
    ("battery_low", "focus", 1),
])
async def test_supplied_receptivity_at_passive_delivery(
    fleet, tmp_path, monkeypatch, event, transition, sends,
):
    from dataclasses import replace

    from desk_robot import pet as pet_module

    now = time.monotonic()
    monkeypatch.setattr(pet_module, "time", SimpleNamespace(monotonic=lambda: now, time=time.time))
    entered, release = asyncio.Event(), asyncio.Event()
    robot_id = "robot-01"
    ready = ReceptivitySnapshot(
        source_id="focus-sensor", observed_at=now, expires_at=now + 1,
        consent_epoch=fleet.camera_consent_generation, connection_epoch=3,
        deep_focus=False, uncertainty=0.1, reason="available",
    )
    focused = replace(ready, deep_focus=True)
    dismissed = replace(ready, dismissed_until=now + 1)

    from desk_robot.proactive_brain import BrainDecision

    class Chat:
        async def decide(self, _context, _available_tools, *, turn_generation=0):
            entered.set()
            await release.wait()
            return BrainDecision(
                action="speak",
                text="Want a tiny desk break?",
                turn_generation=turn_generation,
            )

    handoff = []

    class Speaker(SimulatedSpeaker):
        async def say(self, robot, text, *, permission_check=None, utterance_id=None):
            if transition == "dismiss_at_send":
                pet.update_receptivity(robot_id, dismissed)
                handoff.append(permission_check())
            await super().say(
                robot, text, permission_check=permission_check, utterance_id=utterance_id,
            )

    memory = MemoryStore(tmp_path, [r.id for r in fleet.robots])
    speaker = Speaker()
    pet = PetController(
        fleet, {}, Conversation(fleet, Chat(), speaker, memory=memory),
        memory, SimpleNamespace(), speech_cooldown=0.0, interaction_cooldown=0.0,
    )
    state = pet.states[robot_id]
    state.enabled, state.generation = True, 3
    pet.voice_monitor_ready = True
    try:
        if transition != "absent":
            pet.update_receptivity(robot_id, ready)
        if event == "whistle":
            assert await pet.observe_sound_event(robot_id, event)
        elif event == "scheduled":
            await pet._reconsider_activity()
        else:
            change = SceneChange("touch" if event == "camera_touch" else event, "Hello", 1.0)
            assert pet._consider_speech(robot_id, change, 3, camera_derived=event == "camera_touch")
        task = pet._speech_task
        assert task is not None
        if transition != "before_start":
            await asyncio.wait_for(entered.wait(), timeout=2)
        if transition == "focus_clear" and event == "whistle":
            assert not await pet.observe_sound_event(robot_id, "sound_clap")
            assert state.deferred_speech_candidate is not None
        if transition in {"focus", "focus_clear", "before_start"}:
            pet.update_receptivity(robot_id, focused)
            if transition != "focus":
                pet.update_receptivity(robot_id, ready)
        elif transition == "peer_focus":
            pet.update_receptivity("robot-02", focused)
        elif transition == "dismiss":
            pet.update_receptivity(robot_id, dismissed)
        elif transition == "wrong_session":
            pet.update_receptivity(robot_id, replace(ready, connection_epoch=4))
        elif transition == "consent":
            pet.update_receptivity(robot_id, replace(ready, consent_epoch=ready.consent_epoch + 1))
        elif transition == "withdraw":
            pet.update_receptivity(robot_id, None)
        elif transition.startswith("expired"):
            now += 1.1
        if transition in {"refresh", "expired_refresh"}:
            pet.update_receptivity(robot_id, replace(ready, observed_at=now, expires_at=now + 2))
        if not (transition == "focus_clear" and event == "whistle"):
            assert state.deferred_speech_candidate is None
        release.set()
        await asyncio.wait_for(task, timeout=2)
        assert entered.is_set() is True
        assert len(speaker.spoken) == state.spoken == sends
        if transition == "dismiss_at_send":
            assert handoff == [False]
        else:
            assert state.last_error is None
        if transition == "expired_refresh":
            assert await pet.observe_sound_event(robot_id, "sound_clap")
            await asyncio.wait_for(pet._speech_task, timeout=2)
            assert len(speaker.spoken) == state.spoken == 1
    finally:
        release.set()
        await pet.close()


@pytest.mark.asyncio
async def test_brain_arbiter_regions_receptivity_and_turn_lease_wired_in_pet(fleet, tmp_path):
    from desk_robot.proactive_brain import BrainDecision

    entered_gen = asyncio.Event()
    release_gen = asyncio.Event()

    class ControllableChat:
        async def decide(self, _context, _available_tools, *, turn_generation=0):
            entered_gen.set()
            await release_gen.wait()
            return BrainDecision(
                action="speak",
                text="I spotted a shiny cup on the desk.",
                mood="none",
                turn_generation=turn_generation,
            )

        async def reply(self, _history):
            return "Nice mug!"

    memory = MemoryStore(tmp_path / "pet-mem", [r.id for r in fleet.robots])
    speaker = SimulatedSpeaker()
    pet = PetController(
        fleet, {}, Conversation(fleet, ControllableChat(), speaker, memory=memory),
        memory, SimpleNamespace(), speech_cooldown=0.0, interaction_cooldown=0.0,
    )
    try:
        pet.voice_monitor_ready = True
        pet.states["robot-01"].enabled = True
        pet.states["robot-01"].generation = 3

        assert pet.brain_region_snapshot("robot-01").allows_proactive_output() is True

        now = time.monotonic()
        busy_snap = ReceptivitySnapshot(
            source_id="focus-sensor",
            observed_at=now - 1.0,
            expires_at=now + 30.0,
            consent_epoch=fleet.camera_consent_generation,
            connection_epoch=3,
            deep_focus=True,
            uncertainty=0.1,
            reason="deep_focus_active",
        )
        pet.update_receptivity("robot-01", busy_snap)
        # deep_focus is advisory context only; proactive output stays permitted.
        assert pet.brain_region_snapshot("robot-01", now=now).allows_proactive_output() is True
        assert pet._consider_speech(
            "robot-01", SceneChange("scene", "Desk chair moved", 0.99), 3,
        ) is True
        await asyncio.wait_for(entered_gen.wait(), timeout=2.0)
        release_gen.set()
        await asyncio.wait_for(pet._speech_task, timeout=2.0)
        entered_gen.clear()
        release_gen.clear()

        # Direct touch bypasses optional receptivity; generation bump revokes lease.
        assert pet._consider_speech(
            "robot-01", SceneChange("touch", "Touched on the head", 1.0), 3,
        ) is True
        await asyncio.wait_for(entered_gen.wait(), timeout=2.0)
        pet.states["robot-01"].generation = 4
        release_gen.set()
        if pet._speech_task is not None:
            await asyncio.wait_for(pet._speech_task, timeout=2.0)
        assert speaker.spoken == []

        grant = EvidenceClaimGrant(
            robot_id="robot-01",
            evidence_id="ev-1",
            kind="status",
            source_boot=1,
            acquisition_id=4,
            acquired_at=now,
            field_expires_at=now + 5.0,
            consent_epoch=fleet.camera_consent_generation,
            logical_turn_id=4,
            qualified=True,
            measured_fields={"percent": 82},
        )
        assert claim_grant_allows(
            grant, robot_id="robot-01", now=now + 1.0,
            consent_epoch=fleet.camera_consent_generation, logical_turn_id=4,
        ) is True
    finally:
        await pet.close()


def test_spatial_runtime_stationary_bracket_and_floor_projection_wired(settings, tmp_path):
    store = MemoryStore(tmp_path / "spatial-mem", ["robot-01"])
    spatial = SpatialRuntime(settings, store)
    fence = spatial.state("robot-01").pose_fence
    t0 = 1000.0
    before = fence.observe(
        {
            "robot_id": "robot-01", "v": 2,
            "heading_quality": "valid", "xy_quality": "valid",
            "body_boot": 5, "origin": 9, "head_boot": 17,
            "seq": 1, "sample_us": 100_000,
            "x_mm": 0, "y_mm": 0, "yaw_mrad": 0, "quality": "valid",
        },
        t0,
        request_started_at=t0 - 0.01,
    )
    after = fence.observe(
        {
            "robot_id": "robot-01", "v": 2,
            "heading_quality": "valid", "xy_quality": "valid",
            "body_boot": 5, "origin": 9, "head_boot": 17,
            "seq": 2, "sample_us": 380_000,
            "x_mm": 0, "y_mm": 0, "yaw_mrad": 0, "quality": "valid",
        },
        t0 + 0.28,
        request_started_at=t0 + 0.27,
    )
    env = SafetyEnvelope(3, 2, 2, 15, True)
    map_to_odom = map_odom_transform(
        PlanarTransform("map", "base_link", 40.0, 20.0, 0.0),
        PlanarTransform("odom", "base_link", 0.0, 0.0, 0.0),
    )
    spatial.bind_qualified_grid(
        "robot-01", body_boot=5, origin_id="9", anchor_id="tag-1",
        calibration_id="sample-cal-1", camera_boot=17, width=8, height=8,
        envelope=env, ttl_us=5_000_000, anchored=True, map_to_odom=map_to_odom,
    )
    lens = DockCameraCalibration(
        fx=400, fy=400, cx=320, cy=240, tag_side_mm=50, marker_id=4,
        distortion_coeffs=(0.0, 0.0, 0.0, 0.0, 0.0),
        image_width_px=640, image_height_px=480,
        camera_sensor_pid="OV5640", mount_lateral_offset_mm=0,
        mount_yaw_deg=0,
    )
    cal = FloorProjectionCalibration(
        lens=lens, calibration_id="sample-cal-1", camera_height_mm=100,
        camera_forward_offset_mm=0, pitch_down_deg=30,
        valid_pixel_roi=(0, 0, 640, 480), valid_forward_mm=(-1000, 1000),
        valid_lateral_mm=(-1000, 1000), uncertainty_mm=10, measured=True,
    )
    spatial.bind_floor_projection("robot-01", cal)
    bracket, projected, evidence = spatial.project_stationary_sighting(
        "robot-01",
        label="keys",
        confidence=0.92,
        u_px=320,
        v_px=240,
        image_width=640,
        image_height=480,
        camera_sensor_pid="OV5640",
        before=before,
        after=after,
        previous_camera=(17, 1, 100),
        camera=(17, 2, 200),
        camera_received_at=t0 + 0.11,
        now=t0 + 0.28,
    )
    assert bracket.camera_identity == (17, 2, 200)
    assert projected.x_mm == pytest.approx(173.205, abs=0.05)
    assert evidence.floor_mm == (213, 20)
    assert spatial.record_object_sighting("robot-01", evidence) is True

    # Stale expected epoch / anchor / grant must reject valid bracket (#920).
    bound_epoch = spatial.state("robot-01").epoch
    with pytest.raises(ValueError, match="Spatial epoch changed"):
        spatial.project_stationary_sighting(
            "robot-01",
            label="keys", confidence=0.92, u_px=320, v_px=240,
            image_width=640, image_height=480, camera_sensor_pid="OV5640",
            before=before, after=after, previous_camera=(17, 1, 100),
            camera=(17, 2, 200), camera_received_at=t0 + 0.11, now=t0 + 0.28,
            expected_epoch=bound_epoch - 1,
        )
    with pytest.raises(ValueError, match="Spatial anchor changed"):
        spatial.project_stationary_sighting(
            "robot-01",
            label="keys", confidence=0.92, u_px=320, v_px=240,
            image_width=640, image_height=480, camera_sensor_pid="OV5640",
            before=before, after=after, previous_camera=(17, 1, 100),
            camera=(17, 2, 200), camera_received_at=t0 + 0.11, now=t0 + 0.28,
            expected_anchor_id="tag-old",
        )
    with pytest.raises(ValueError, match="Camera consent grant changed"):
        spatial.project_stationary_sighting(
            "robot-01",
            label="keys", confidence=0.92, u_px=320, v_px=240,
            image_width=640, image_height=480, camera_sensor_pid="OV5640",
            before=before, after=after, previous_camera=(17, 1, 100),
            camera=(17, 2, 200), camera_received_at=t0 + 0.11, now=t0 + 0.28,
            expected_camera_grant=999,
        )

    # Moving pose between bracket endpoints must fail closed.
    moved = fence.observe(
        {
            "robot_id": "robot-01", "v": 2,
            "heading_quality": "valid", "xy_quality": "valid",
            "body_boot": 5, "origin": 9, "head_boot": 17,
            "seq": 3, "sample_us": 420_000,
            "x_mm": 12, "y_mm": 0, "yaw_mrad": 0, "quality": "valid",
        },
        t0 + 0.32,
        request_started_at=t0 + 0.31,
    )
    with pytest.raises(BracketError):
        spatial.project_stationary_sighting(
            "robot-01",
            label="keys",
            confidence=0.92,
            u_px=320,
            v_px=240,
            image_width=640,
            image_height=480,
            camera_sensor_pid="OV5640",
            before=after,
            after=moved,
            previous_camera=(17, 2, 200),
            camera=(17, 3, 300),
            camera_received_at=t0 + 0.29,
            now=t0 + 0.32,
        )

    # Hardware mode derives projection admission from measured calibration and explicit
    # live bracket evidence instead of strict_physical_release_approved (#1144).
    hw_settings = SimpleNamespace(
        mode="hardware",
        robots=[SimpleNamespace(id="robot-01")],
        camera_consent_generation=1,
        voice_vision_tools_enabled=True,
        voice_memory_tools_enabled=True,
        strict_physical_release_approved=False,
    )
    hw_spatial = SpatialRuntime(hw_settings, store)
    hw_spatial.bind_qualified_grid(
        "robot-01",
        body_boot=5, origin_id="9", anchor_id="tag-1",
        calibration_id=cal.calibration_id, camera_boot=17,
        width=8, height=8, envelope=env, ttl_us=5_000_000,
        anchored=True, map_to_odom=map_to_odom,
    )
    hw_fence = hw_spatial.state("robot-01").pose_fence
    hw_before = hw_fence.observe(
        {
            "robot_id": "robot-01", "v": 2,
            "heading_quality": "valid", "xy_quality": "valid",
            "body_boot": 5, "origin": 9, "head_boot": 17,
            "seq": 1, "sample_us": 100_000,
            "x_mm": 0, "y_mm": 0, "yaw_mrad": 0, "quality": "valid",
        },
        t0,
        request_started_at=t0 - 0.01,
    )
    hw_after = hw_fence.observe(
        {
            "robot_id": "robot-01", "v": 2,
            "heading_quality": "valid", "xy_quality": "valid",
            "body_boot": 5, "origin": 9, "head_boot": 17,
            "seq": 2, "sample_us": 380_000,
            "x_mm": 0, "y_mm": 0, "yaw_mrad": 0, "quality": "valid",
        },
        t0 + 0.28,
        request_started_at=t0 + 0.27,
    )
    unmeasured_cal = FloorProjectionCalibration(
        lens=lens, calibration_id="unmeasured-cal", camera_height_mm=100,
        camera_forward_offset_mm=0, pitch_down_deg=30,
        valid_pixel_roi=(0, 0, 640, 480), valid_forward_mm=(-1000, 1000),
        valid_lateral_mm=(-1000, 1000), uncertainty_mm=10, measured=False,
    )
    with pytest.raises(ValueError, match="measured calibration"):
        hw_spatial.bind_floor_projection("robot-01", unmeasured_cal)
    hw_spatial.bind_floor_projection("robot-01", cal)
    with pytest.raises(ValueError, match="explicit stream, epoch, and disarm evidence"):
        hw_spatial.project_stationary_sighting(
            "robot-01",
            label="keys",
            confidence=0.92,
            u_px=320,
            v_px=240,
            image_width=640,
            image_height=480,
            camera_sensor_pid="OV5640",
            before=hw_before,
            after=hw_after,
            previous_camera=(17, 1, 100),
            camera=(17, 2, 200),
            camera_received_at=t0 + 0.11,
            now=t0 + 0.28,
        )
    hw_bracket, hw_point, hw_evidence = hw_spatial.project_stationary_sighting(
        "robot-01",
        label="keys",
        confidence=0.92,
        u_px=320,
        v_px=240,
        image_width=640,
        image_height=480,
        camera_sensor_pid="OV5640",
        before=hw_before,
        after=hw_after,
        previous_camera=(17, 1, 100),
        camera=(17, 2, 200),
        camera_received_at=t0 + 0.11,
        stream_generation_before=1,
        stream_generation_after=1,
        motion_epoch_before=1,
        motion_epoch_after=1,
        disarmed_before=True,
        disarmed_after=True,
        now=t0 + 0.28,
    )
    assert hw_bracket.camera_identity == (17, 2, 200)
    assert hw_evidence.floor_mm is not None
    assert hw_point.frame == "base_link"
    assert hw_evidence.projection_qualified is True

    # Rebind to origin "10", anchor "tag-2" with same camera boot & calibration:
    # pose_fence invalidates so old origin-9 bracket cannot be stamped with origin 10 (#920).
    rebind_before = fence.observe(
        {
            "robot_id": "robot-01", "v": 2,
            "heading_quality": "valid", "xy_quality": "valid",
            "body_boot": 5, "origin": 9, "head_boot": 17,
            "seq": 4, "sample_us": 520_000,
            "x_mm": 12, "y_mm": 0, "yaw_mrad": 0, "quality": "valid",
        },
        t0 + 0.40,
        request_started_at=t0 + 0.39,
    )
    rebind_after = fence.observe(
        {
            "robot_id": "robot-01", "v": 2,
            "heading_quality": "valid", "xy_quality": "valid",
            "body_boot": 5, "origin": 9, "head_boot": 17,
            "seq": 5, "sample_us": 780_000,
            "x_mm": 12, "y_mm": 0, "yaw_mrad": 0, "quality": "valid",
        },
        t0 + 0.66,
        request_started_at=t0 + 0.65,
    )
    spatial.bind_qualified_grid(
        "robot-01", body_boot=5, origin_id="10", anchor_id="tag-2",
        calibration_id="sample-cal-1", camera_boot=17, width=8, height=8,
        envelope=env, ttl_us=5_000_000, anchored=True, map_to_odom=map_to_odom,
    )
    with pytest.raises((BracketError, ValueError)):
        spatial.project_stationary_sighting(
            "robot-01",
            label="keys", confidence=0.92, u_px=320, v_px=240,
            image_width=640, image_height=480, camera_sensor_pid="OV5640",
            before=rebind_before, after=rebind_after, previous_camera=(17, 3, 300),
            camera=(17, 4, 400), camera_received_at=t0 + 0.50, now=t0 + 0.66,
        )


def test_ast_zero_unwired_sota_subsystems():
    """Guard against SOTA subsystems regressing back to zero production callers."""
    prod_dirs = [ROOT / "laptop/src/desk_robot", ROOT / "laptop/server/overlay"]
    refs_by_file: dict[Path, set[str]] = {}
    for directory in prod_dirs:
        for path in directory.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            names: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Name):
                    names.add(node.id)
                elif isinstance(node, ast.Attribute):
                    names.add(node.attr)
                elif isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        names.add(alias.name)
            refs_by_file[path.resolve()] = names

    required_symbols = {
        "MemoryAdmissionController": ROOT / "laptop/src/desk_robot/memory_worker.py",
        "AsyncToolScheduler": ROOT / "laptop/src/desk_robot/async_tool_scheduler.py",
        "AsyncToolLease": ROOT / "laptop/src/desk_robot/async_tool_scheduler.py",
        "ProgressAckPolicy": ROOT / "laptop/src/desk_robot/async_tool_scheduler.py",
        "validate_readonly_observation_plan": (
            ROOT / "laptop/src/desk_robot/async_tool_scheduler.py"
        ),
        "OverlapDecisionArbiter": ROOT / "laptop/src/desk_robot/duplex_turn_arbiter.py",
        "OverlapKey": ROOT / "laptop/src/desk_robot/duplex_turn_arbiter.py",
        "StopLatencyRecorder": ROOT / "laptop/src/desk_robot/duplex_turn_arbiter.py",
        "StopLatencyTrace": ROOT / "laptop/src/desk_robot/duplex_turn_arbiter.py",
        "MicPreRollBuffer": ROOT / "laptop/src/desk_robot/duplex_turn_arbiter.py",
        "BrainRegionSnapshot": ROOT / "laptop/src/desk_robot/brain_arbiter.py",
        "ScopedTurnLease": ROOT / "laptop/src/desk_robot/brain_arbiter.py",
        "ReceptivitySnapshot": ROOT / "laptop/src/desk_robot/brain_arbiter.py",
        "evaluate_receptivity": ROOT / "laptop/src/desk_robot/brain_arbiter.py",
        "claim_grant_allows": ROOT / "laptop/src/desk_robot/brain_arbiter.py",
        "ProactiveBidTracker": ROOT / "laptop/src/desk_robot/brain_arbiter.py",
        "EvidenceClaimGrant": ROOT / "laptop/src/desk_robot/brain_arbiter.py",
        "qualitative_claim_violates_grant": ROOT / "laptop/src/desk_robot/brain_arbiter.py",
        "validate_stationary_bracket": ROOT / "laptop/src/desk_robot/spatial_bracket.py",
        "FloorProjectionCalibration": ROOT / "laptop/src/desk_robot/spatial_projection.py",
    }
    missing = [
        symbol
        for symbol, def_path in required_symbols.items()
        if not any(
            symbol in names
            for path, names in refs_by_file.items()
            if path != def_path.resolve()
        )
    ]
    assert missing == [], f"Unwired SOTA symbols with zero production callers: {missing}"
