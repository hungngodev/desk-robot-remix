"""Deterministic integration & unit tests for Wave C full-duplex turn arbitration.

Covers RFCs #210, #211, #214, #215, #220 (software), #227, #232, #233 (software), #234.
No real hardware, audio devices, or external network calls.
"""
from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import sys
import time
import types
from pathlib import Path
from queue import Queue
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api_memory_mutations import create_memory_mutation_owner
from desk_robot.attention import AttentionLedger
from desk_robot.duplex_turn_arbiter import (
    MicPreRollBuffer,
    OverlapDecisionArbiter,
    OverlapKey,
    StopLatencyRecorder,
    StopLatencyTrace,
)
from desk_robot.handling import HandlingGate
from desk_robot.live_voice_events import VoiceEventListener, VoiceInterruptEvent
from desk_robot.realtime_omni_protocol import OmniDuplexWire
from desk_robot.runtime import Runtime
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str):
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"test_script_{name}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _load_bridge(monkeypatch):
    from desk_robot import realtime_omni_protocol as wire_protocol

    monkeypatch.setitem(sys.modules, "desk_robot_omni_wire", wire_protocol)
    monkeypatch.syspath_prepend(str(ROOT / "laptop/server/overlay"))
    spec = importlib.util.spec_from_file_location(
        "test_sota_bridge", ROOT / "laptop/server/overlay/desk_robot_bridge.py"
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
        "DESK_ROBOT_DEVICE_MAP", json.dumps({"robot-01": "mac-01", "robot-02": "mac-02"})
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
        "desk_robot_native_omni",
        ROOT / "laptop/server/overlay/desk_robot_native_omni.py",
    )
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    monkeypatch.setitem(sys.modules, "desk_robot_native_omni", module)
    spec.loader.exec_module(module)
    return module, bridge


def _emit_audio_response(wire: OmniDuplexWire, response_id: str, ms: int = 200) -> None:
    if wire._interrupted or wire._needs_new_input:
        wire.append_audio(b"\x01\x00" * 960, speech=True)
        wire.commit(final=True)
    next_epoch = max(wire._server_epoch_seen, wire._min_server_epoch or 0)
    wire.handle_event({
        "type": "response.created",
        "epoch": next_epoch,
        "response": {"id": response_id},
    })
    wire.handle_event(_pcm16_delta_event(response_id, ms=ms, epoch=next_epoch))


def _pcm16_delta_event(response_id: str, ms: int = 200, *, epoch: int = 0) -> dict:
    pcm = b"\x01\x00" * (OmniDuplexWire.OUTPUT_RATE * ms // 1000)
    return {
        "type": "response.output_audio.delta",
        "response_id": response_id,
        "format": "pcm16",
        "sample_rate_hz": OmniDuplexWire.OUTPUT_RATE,
        "metadata": {"epoch": epoch},
        "delta": base64.b64encode(pcm).decode("ascii"),
    }


def _imu_sample(
    *,
    acc=(0, 0, 16384),
    boot_id=1,
    sample_ms=1,
    low_g_valid=True,
    low_g_irq=False,
    low_g_seq=0,
):
    return {
        "motor": {"m0": 0, "m1": 0},
        "drive_ms": 0,
        "imu": {
            "family": 4,
            "gyro_id": 0x68,
            "aux_id": 0,
            "valid": True,
            "acc": list(acc),
            "gyro": [0, 0, 0],
            "age_ms": 10,
            "boot_id": boot_id,
            "sample_ms": sample_ms,
            "low_g_valid": low_g_valid,
            "low_g_irq": low_g_irq,
            "low_g_seq": low_g_seq,
        },
    }


def test_overlap_decision_arbiter_backchannel_vs_interrupt():
    arbiter = OverlapDecisionArbiter(max_pending_s=0.45)
    k1 = OverlapKey("conn-1", "robot-01", output_generation=3, candidate_generation=1)
    assert arbiter.begin_overlap(k1, now=10.0) == "pending_overlap"
    assert arbiter.suppress_unsolicited_p3("robot-01", now=10.2) is True

    # Listener backchannel while robot speaking does NOT commit human turn.
    assert arbiter.resolve(k1, now=10.2, transcript="uh-huh", robot_speaking=True) == (
        "backchannel",
        False,
    )
    # Duplicate resolution of same key is idempotent no-op.
    assert arbiter.resolve(k1, now=10.3, transcript="uh-huh", robot_speaking=True) == (
        "backchannel",
        False,
    )

    # Same word when robot is NOT speaking (e.g. answering a question) commits turn once.
    k2 = OverlapKey("conn-1", "robot-01", output_generation=3, candidate_generation=2)
    arbiter.begin_overlap(k2, now=11.0)
    assert arbiter.resolve(k2, now=11.1, transcript="yes", robot_speaking=False) == (
        "interrupt",
        True,
    )
    assert arbiter.resolve(k2, now=11.2, transcript="yes", robot_speaking=False) == (
        "interrupt",
        False,
    )

    # Explicit stop / correction commits immediately.
    k3 = OverlapKey("conn-1", "robot-01", output_generation=4, candidate_generation=3)
    arbiter.begin_overlap(k3, now=12.0)
    assert arbiter.resolve(k3, now=12.05, transcript="yeah wait actually", robot_speaking=True) == (
        "interrupt",
        True,
    )

    # Timeout / classifier failure / safety active all fail safe to interrupt.
    k4 = OverlapKey("conn-1", "robot-01", output_generation=5, candidate_generation=4)
    arbiter.begin_overlap(k4, now=13.0)
    assert arbiter.resolve(k4, now=13.5, transcript="", robot_speaking=True) == (
        "interrupt",
        True,
    )

    k5 = OverlapKey("conn-1", "robot-01", output_generation=6, candidate_generation=5)
    arbiter.begin_overlap(k5, now=14.0)
    assert arbiter.resolve(k5, now=14.1, classifier_failed=True) == ("interrupt", True)

    k6 = OverlapKey("conn-2", "robot-02", output_generation=1, candidate_generation=1)
    arbiter.begin_overlap(k6, now=15.0)
    arbiter.invalidate_connection("conn-2", robot_id="robot-02")
    assert arbiter.suppress_unsolicited_p3("robot-02", now=15.1) is False
    assert arbiter.resolve(k6, now=15.1, connection_current=False) == ("unknown", False)


@pytest.mark.parametrize("disconnect", [False, True])
def test_retired_overlap_candidates_do_not_evict_a_pending_peer(disconnect):
    arbiter = OverlapDecisionArbiter()
    pending = OverlapKey("conn-1", "robot-01", 0, 1)
    arbiter.begin_overlap(pending, now=10.0)

    for index in range(arbiter.MAX_ENTRIES):
        retired = OverlapKey("conn-2", "robot-02", 0, index)
        arbiter.begin_overlap(retired, now=10.1 + index * 0.001)
        if disconnect:
            arbiter.invalidate_connection("conn-2", robot_id="robot-02")
        else:
            arbiter.retire_key(retired)
        assert arbiter.entry_state(retired) is None

    assert arbiter.suppress_unsolicited_p3("robot-01", now=10.3)
    assert arbiter.resolve(pending, now=10.46, timed_out=True) == ("interrupt", True)
    assert arbiter.resolve(pending, now=10.46, timed_out=True) == ("interrupt", False)


def test_overlap_capacity_still_evicts_oldest_retained_decision():
    arbiter = OverlapDecisionArbiter()
    keys = [
        OverlapKey("conn-1", "robot-01", 0, index)
        for index in range(arbiter.MAX_ENTRIES + 1)
    ]
    oldest = keys[0]
    arbiter.begin_overlap(oldest, now=10.0)
    assert arbiter.resolve(oldest, now=10.1, transcript="wait") == ("interrupt", True)
    arbiter.retire_key(oldest)

    for key in keys[1:-1]:
        arbiter.begin_overlap(key, now=10.2)
    # Committed decisions occupy the bounded ledger and reads do not refresh their order.
    assert arbiter.begin_overlap(oldest, now=10.3) == "interrupt"
    assert arbiter.resolve(oldest, now=10.3, transcript="wait") == ("interrupt", False)
    arbiter.begin_overlap(keys[-1], now=10.4)
    assert arbiter.entry_state(oldest) is None
    assert arbiter.resolve(oldest, now=10.4, transcript="wait") == ("unknown", False)
    assert all(arbiter.entry_state(key) == "pending_overlap" for key in keys[1:])


@pytest.mark.asyncio
async def test_retried_vad_event_idempotent_and_preserves_current_asr():
    """#210 & #214: retrying same source turn must not wipe active ASR or double-count."""
    runtime = Runtime.__new__(Runtime)
    runtime.settings = SimpleNamespace(robots=[SimpleNamespace(id="robot-01")])
    runtime.attention = AttentionLedger(["robot-01"])
    runtime.pet = SimpleNamespace(interrupt=lambda _rid: asyncio.sleep(0))
    runtime.conversation = SimpleNamespace(stop=lambda: asyncio.sleep(0))

    runtime.attention.begin_topic("robot-01", "active goal", 5.0)
    ev1 = VoiceInterruptEvent(
        robot_id="robot-01",
        kind="speech_start",
        seq=5,
        voice_turn_generation=2,
        bridge_session_id="sess_a",
    )
    await runtime._on_voice_interrupt("robot-01", "speech_start", ev1)
    start_turns = runtime.attention._state("robot-01").human_turns
    assert start_turns == 1

    # Human finishes speaking their new words right before a retry of seq=5 arrives.
    now = time.monotonic() + 0.05
    assert runtime.attention.heard(
        "robot-01",
        "omni_001122334455_0123456789abcdef0123",
        "check the mug on desk",
        now,
        consent_generation=1,
    )
    await runtime._on_voice_interrupt("robot-01", "speech_start", ev1)
    assert runtime.attention._state("robot-01").human_turns == 1
    assert runtime.attention.heard_is_current("robot-01", now) is True
    assert runtime.attention._state("robot-01").asr == "check the mug on desk"

    # Superseded speech_end from earlier gen or old session must NOT clear voice_active.
    stale_end = VoiceInterruptEvent(
        "robot-01", "speech_end", seq=4, voice_turn_generation=1, bridge_session_id="sess_a"
    )
    await runtime._on_voice_interrupt("robot-01", "speech_end", stale_end)
    assert runtime.attention._state("robot-01").voice_active is True

    old_session_end = VoiceInterruptEvent(
        "robot-01", "speech_end", seq=9, voice_turn_generation=5, bridge_session_id="sess_old"
    )
    await runtime._on_voice_interrupt("robot-01", "speech_end", old_session_end)
    assert runtime.attention._state("robot-01").voice_active is True

    # Matching session/gen speech_end DOES clear voice_active.
    curr_end = VoiceInterruptEvent(
        "robot-01", "speech_end", seq=6, voice_turn_generation=2, bridge_session_id="sess_a"
    )
    await runtime._on_voice_interrupt("robot-01", "speech_end", curr_end)
    assert runtime.attention._state("robot-01").voice_active is False


@pytest.mark.asyncio
async def test_listener_header_propagation_and_backward_compat_two_arg_callback():
    received_3: list[VoiceInterruptEvent] = []
    received_2: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("bootstrap") == "1":
            return httpx.Response(
                200,
                json={"cursor": 0, "events": [], "reset": False, "lost": False,
                      "active_human_robots": [], "voice_turn_generations": {"robot-01": 1}},
                headers={"X-Desk-Robot-Bridge-Session": "br_hex01",
                         "X-Desk-Robot-Event-Timestamps": "{}"},
            )
        return httpx.Response(
            200,
            json={
                "cursor": 1,
                "events": [{"seq": 1, "robot_id": "robot-01", "kind": "speech_start",
                            "source": "xiaozhi_server_vad", "voice_turn_generation": 2}],
                "reset": False,
                "lost": False,
                "active_human_robots": ["robot-01"],
                "voice_turn_generations": {"robot-01": 2},
            },
            headers={
                "X-Desk-Robot-Bridge-Session": "br_hex01",
                "X-Desk-Robot-Event-Timestamps": '{"1": 987654321}',
            },
        )

    async def cb3(robot_id: str, kind: str, event: VoiceInterruptEvent) -> None:
        assert (robot_id, kind) == (event.robot_id, event.kind)
        received_3.append(event)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        listener3 = VoiceEventListener(
            client, url="http://127.0.0.1:9999", token="t" * 32,
            robot_ids={"robot-01"}, on_interrupt=cb3,
        )
        await listener3.poll()
        await listener3.poll()
        await asyncio.sleep(0.02)

    assert len(received_3) == 1
    assert received_3[0] == VoiceInterruptEvent(
        robot_id="robot-01",
        kind="speech_start",
        seq=1,
        voice_turn_generation=2,
        bridge_session_id="br_hex01",
        source_event_at_us=987654321,
    )

    async def cb2(robot_id: str, kind: str) -> None:
        received_2.append((robot_id, kind))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        listener2 = VoiceEventListener(
            client, url="http://127.0.0.1:9999", token="t" * 32,
            robot_ids={"robot-01"}, on_interrupt=cb2,
        )
        await listener2.poll()
        await listener2.poll()
        await asyncio.sleep(0.02)

    assert received_2 == [("robot-01", "speech_start")]


def test_native_spoken_route_rejects_stale_turn_and_attention_clear_owner_token(settings):
    from desk_robot.api_native_omni_routes import register_native_omni_routes

    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings._camera_consent_started_at = 1.0
    attention = AttentionLedger(["robot-01"])
    remembered: list[str] = []

    class FakeHub:
        def remember_native_spoken(self, _rid, event_id, _text, _at):
            remembered.append(event_id)
            return True

    runtime = SimpleNamespace(
        attention=attention,
        multimodal=SimpleNamespace(hub=FakeHub()),
        _voice_turn_generations={"robot-01": 5},
    )
    app = FastAPI()
    app.state.runtime = runtime
    register_native_omni_routes(
        app,
        settings,
        authorize=lambda: None,
        coordinator=lambda: SimpleNamespace(robot=lambda _r: None),
        apply_mutation=create_memory_mutation_owner(app, settings),
        native_pet_speech_policy=lambda *_a: {},
    )
    client = TestClient(app)
    base_url = "/v1/pet/robot-01/omni-spoken"

    # Stale turn generation (4 < 5): rejected BEFORE remember_native_spoken.
    stale_resp = client.post(
        base_url,
        json={
            "event_id": "omni_sent_001122334455_0123456789abcdef0123",
            "model_text": "stale answer",
            "sent_at_us": 2_000_000,
            "source_turn_generation": 4,
            "bridge_session_id": "br_s1",
            "response_id": "resp_old",
        },
    )
    assert stale_resp.status_code == 200
    assert stale_resp.json()["ephemeral_context_added"] is False
    assert remembered == []

    # Current turn generation (5 == 5) accepted when Attention accepts.
    curr_resp = client.post(
        base_url,
        json={
            "event_id": "omni_sent_001122334455_abcdef01234567890123",
            "model_text": "current answer",
            "sent_at_us": 5_000_000,
            "source_turn_generation": 5,
            "response_id": "resp_curr",
        },
    )
    assert curr_resp.status_code == 200
    assert curr_resp.json()["ephemeral_context_added"] is True
    assert len(remembered) == 1

    # Current turn generation but Attention.sent returns False (e.g., human started speaking later):
    attention.human_started("robot-01", 10.0, source_turn_gen=6, bridge_session_id="br_s1")
    runtime._voice_turn_generations["robot-01"] = 6
    rejected_attn = client.post(
        base_url,
        json={
            "event_id": "omni_sent_001122334455_fedcba98765432100123",
            "model_text": "older than human voice_at",
            "sent_at_us": 5_000_001,
            "source_turn_generation": 6,
        },
    )
    assert rejected_attn.status_code == 200
    assert rejected_attn.json()["ephemeral_context_added"] is False

    # Missing source_turn_generation on a tracked runtime is rejected without hub write.
    missing_gen = client.post(
        base_url,
        json={
            "event_id": "omni_sent_001122334455_1234567890abcdef0123",
            "model_text": "missing generation bypass attempt",
            "sent_at_us": 6_000_000,
        },
    )
    assert missing_gen.status_code == 200
    assert missing_gen.json()["ephemeral_context_added"] is False

    # Wrong bridge_session_id vs active runtime voice_events or attention turn is rejected.
    runtime.voice_events = SimpleNamespace(_bridge_session_id="br_s1")
    wrong_sess = client.post(
        base_url,
        json={
            "event_id": "omni_sent_001122334455_2234567890abcdef0123",
            "model_text": "old session text",
            "sent_at_us": 11_000_000,
            "source_turn_generation": 6,
            "bridge_session_id": "br_stale",
            "response_id": "resp_6a",
        },
    )
    assert wrong_sess.status_code == 200
    assert wrong_sess.json()["ephemeral_context_added"] is False

    # Valid turn + matching session succeeds; replaying response_id fails even on new event_id.
    ok_resp = client.post(
        base_url,
        json={
            "event_id": "omni_sent_001122334455_3234567890abcdef0123",
            "model_text": "grounded sixth turn",
            "sent_at_us": 12_000_000,
            "source_turn_generation": 6,
            "bridge_session_id": "br_s1",
            "response_id": "resp_6b",
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["ephemeral_context_added"] is True
    dup_response_id = client.post(
        base_url,
        json={
            "event_id": "omni_sent_001122334455_4234567890abcdef0123",
            "model_text": "replayed response id",
            "sent_at_us": 12_500_000,
            "source_turn_generation": 6,
            "bridge_session_id": "br_s1",
            "response_id": "resp_6b",
        },
    )
    assert dup_response_id.status_code == 200
    assert dup_response_id.json()["ephemeral_context_added"] is False

    # Owner token fences stale cleanup from clearing newer owner.
    attention.set_owner_token("robot-01", 42)
    attention.clear("robot-01", owner_token=7)
    assert attention._state("robot-01").owner_token == 42
    attention.clear("robot-01", owner_token=42)
    assert attention._state("robot-01").owner_token is None


@pytest.mark.parametrize("age", [0.125, 1.5, 1.501, 60.0, -1.0])
def test_idle_onset_freezes_only_current_preroll_across_sleep(monkeypatch, age):
    native, bridge = _load_native(monkeypatch, bridge=_load_bridge(monkeypatch))
    monkeypatch.setenv("DESK_ROBOT_OMNI_ROBOTS", "robot-01")
    conn = SimpleNamespace(device_id="mac-01", session_id="one", client_listen_mode="auto")
    bridge.connections["mac-01"] = conn
    bridge.lease_ids = frozenset({"mac-02"})  # Silent peer holds the lease.
    bridge.lease_until = 405.0
    forwarded = []
    native._sessions["mac-01"] = SimpleNamespace(
        conn=conn, closed=False, queue_mic=lambda frame, voice: forwarded.append(frame),
    )
    now = SimpleNamespace(awake=100.0, continuous=1000.0)
    clock = SimpleNamespace(
        monotonic=lambda: now.awake, monotonic_ns=lambda: int(now.awake * 1e9),
    )
    monkeypatch.setattr(native, "time", clock)
    monkeypatch.setattr(bridge, "time", clock)
    monkeypatch.setattr(native, "continuous_monotonic", lambda: now.continuous)

    def feed(frame, voice):
        bridge.observe_idle_human_voice(conn, voice, frame)
        assert native.route_audio(conn, frame, voice)

    a, b, c, d = (label * 32 for label in (b"A", b"B", b"C", b"D"))
    feed(a, False)
    now.awake += 0.0625
    now.continuous += age - 0.0625
    feed(b, True)
    now.awake += 0.0625
    now.continuous += 0.0625
    feed(c, True)
    assert bridge.fleet_human_generation == 1
    assert not forwarded
    bridge.lease_ids = frozenset()
    feed(d, True)
    assert forwarded == ([a, b, c, d] if 0 <= age <= 1.5 else [b, c, d])


@pytest.mark.asyncio
async def test_mic_preroll_buffer_and_route_audio_onset_preservation(monkeypatch):
    buf = MicPreRollBuffer(max_age_s=1.5)
    # 7 * 60ms = 420ms -> ring keeps last 5 frames (300ms)
    chunks = [bytes([i + 1]) * 1920 for i in range(7)]
    for i in range(6):
        assert buf.stage_frame(
            chunks[i],
            have_voice=(i >= 4),
            captured_at=10.0 + i * 0.06,
            captured_continuous_at=100.0 + i * 0.06,
            seq=i + 1,
            connection_id="c1",
            robot_id="robot-01",
            consent_epoch=1,
            now=10.0 + i * 0.06,
        )
    assert buf.commit_onset(
        10.35, now_continuous=100.35, connection_id="c1", robot_id="robot-01", consent_epoch=1,
    )
    assert buf.stage_frame(
        chunks[6], have_voice=True, captured_at=10.36, captured_continuous_at=100.36, seq=7,
        connection_id="c1", robot_id="robot-01", consent_epoch=1, now=10.36,
    )
    drained = buf.drain_ordered(10.40, connection_id="c1", robot_id="robot-01", consent_epoch=1)
    # 5 ring frames (chunks[1:6]) + 1 post-onset live frame (chunks[6]) == exact bytes preserved.
    assert [f.pcm for f in drained] == chunks[1:]
    # Draining twice does not duplicate already-forwarded audio.
    assert buf.drain_ordered(10.41, connection_id="c1", robot_id="robot-01", consent_epoch=1) == []

    # Now verify real desk_robot_native_omni.route_audio end-to-end with confirmed onset.
    module, bridge = _load_native(monkeypatch)
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setenv("DESK_ROBOT_OMNI_ROBOTS", "robot-01")
    forwarded: list[tuple[bytes, bool]] = []
    conn = SimpleNamespace(
        device_id="mac-01",
        session_id="sock-1",
        microphone_privacy_muted=False,
        microphone_privacy_epoch=1,
    )
    bridge.connections["mac-01"] = conn
    bridge.lease_ids = frozenset({"mac-02"})
    bridge.lease_until = 100.4
    module._sessions["mac-01"] = SimpleNamespace(
        conn=conn,
        closed=False,
        queue_mic=lambda pcm, hv: forwarded.append((pcm, hv)),
    )

    f1 = b"\x11" * 1920
    f2 = b"\x22" * 1920
    f3 = b"\x33" * 1920
    f4 = b"\x44" * 1920
    assert module.route_audio(conn, f1, False) is True
    assert module.route_audio(conn, f2, True) is True
    assert forwarded == []
    assert module.mark_human_onset_for_preroll("mac-01") is True
    clock.now = 100.06
    assert module.route_audio(conn, f3, True) is True
    assert forwarded == []

    # Release lease within max_age_s -> staged pre-roll + live FIFO drain strictly before f4.
    clock.now = 100.5
    assert module.route_audio(conn, f4, True) is True
    assert [p for p, _ in forwarded] == [f1, f2, f3, f4]

    # Expired frames past max_age_s are dropped safely instead of replaying stale audio.
    forwarded.clear()
    bridge.lease_until = 102.0
    assert module.route_audio(conn, f1, True) is True
    assert module.mark_human_onset_for_preroll("mac-01") is True
    clock.now = 103.0
    assert module.route_audio(conn, f4, True) is True
    assert [p for p, _ in forwarded] == [f4]

    # Privacy mute revokes/clears any uncommitted buffered frames cleanly.
    forwarded.clear()
    bridge.lease_until = 110.0
    assert module.route_audio(conn, f1, True) is True
    conn.microphone_privacy_muted = True
    assert module.mark_human_onset_for_preroll("mac-01") is False
    clock.now = 111.0
    conn.microphone_privacy_muted = False
    assert module.route_audio(conn, f4, True) is True
    assert [p for p, _ in forwarded] == [f4]


@pytest.mark.asyncio
async def test_bench_head_audio_coverage_and_barge_strict_zero_gate(monkeypatch):
    bench = _load_script("bench_head_audio")
    barge = _load_script("check_barge_in_trials")

    # Sparse/gapped clock yields coverage_complete=False even with valid counters.
    clock = [0.0]
    ns_times = [0]
    sleep_calls = [0]

    async def fake_sleep(_d):
        sleep_calls[0] += 1
        step = 1.4 if sleep_calls[0] == 1 else 0.7
        clock[0] += step
        ns_times[0] += int(step * 1_000_000_000)

    class FakeHead:
        def __init__(self):
            self.n = 0

        async def audio_reference_status(self):
            idx = self.n
            self.n += 1
            return {
                "robot_id": "robot-01",
                "boot": 1,
                "reference_underflow_reads": 0,
                "reference_overwrite_reads": 0,
                "discarded_stale_writes": 0,
                "short_output_writes": 0,
                "microphone_frames_read": 100 + idx * 22400,
                "speaker_frames_accepted": 200 + idx * 44800,
                "sample_time_us": ns_times[0] // 1000,
                "reference_integrity_failed": False,
                "microphone_privacy_muted": False,
                "microphone_privacy_epoch": 1,
                "speaker_playback_verified": False,
                "aec_physically_qualified": False,
            }

    monkeypatch.setattr(bench, "time", SimpleNamespace(
        monotonic=lambda: clock[0],
        monotonic_ns=lambda: ns_times[0],
    ))
    monkeypatch.setattr(bench.asyncio, "sleep", fake_sleep)
    report = await bench.measure(FakeHead(), "robot-01", seconds=2.0, poll_period_s=0.2)
    assert report["gap_count"] == 1
    assert report["max_poll_gap_s"] == pytest.approx(1.4)
    assert report["counter_rate_within_tolerance"] is True
    assert report["reference_software_integrity_observed"] is True
    assert report["coverage_complete"] is False

    # Missing false_vad_starts fails strict gate even when legacy gate passes.
    records = []
    for d in (50, 100):
        offset = 0 if d == 50 else 30000
        for n in range(20):
            base_t = offset + n * 1000
            records.append({
                "kind": "human",
                "id": f"trial-{d}-{n}",
                "volume": ("low", "medium", "high")[n % 3],
                "human_onset_ms": base_t,
                "vad_arrival_ms": base_t + 50,
                "abort_dispatch_ms": base_t + 70,
                "head_queue_clear_ms": base_t + 100,
                "i2s_stop_ms": base_t + 110,
                "audible_stop_ms": base_t + 200,
                "audible_robot_speech_at_onset": True,
                "new_utterance_captured": True,
                "new_intent_correct": True,
                "utterance_beginning_intelligible": True,
                "obsolete_audio_never_resumed": True,
                "interruption_position": ("early", "late")[n % 2],
                "load_profile": ("voice_only", "camera_wifi", "motors_servos_stand")[n % 3],
                "speaker_id": ("speaker_a", "speaker_b")[n % 2],
                "conversation_turn": 1 + n // 4,
                "speaker_distance_cm": d,
                "room_noise_db_a": 32,
                "robot_id": "robot-01",
                "firmware_commit": "sha-test",
                "audio_config_id": "cfg-1",
                "mic_speaker_placement_id": "mount-v1",
            })
    records.append({
        "kind": "robot_only",
        "duration_seconds": 600,
        "self_interruptions": 0,
        "robot_speech_seconds": 120,
        "robot_speech_seconds_by_minute": [12.0] * 10,
        "robot_speech_volumes_observed": ["low", "medium", "high"],
        "audible_robot_speech_observed": True,
        "robot_id": "robot-01",
        "firmware_commit": "sha-test",
        "audio_config_id": "cfg-1",
        "mic_speaker_placement_id": "mount-v1",
    })
    records.append({
        "kind": "quiet",
        "duration_seconds": 600,
        "quiet_mode_enabled": True,
        "unsolicited_speech_events": 0,
        "unsolicited_motion_events": 0,
        "robot_id": "robot-01",
        "firmware_commit": "sha-test",
        "audio_config_id": "cfg-1",
        "mic_speaker_placement_id": "mount-v1",
    })
    ev_missing = barge.evaluate(records)
    assert ev_missing["meets_proposed_gate"] is True
    assert ev_missing["strict_zero_false_vad_gate"] is False

    records[-2]["false_vad_starts"] = 0
    ev_explicit_zero = barge.evaluate(records)
    assert ev_explicit_zero["strict_zero_false_vad_gate"] is True


def test_retiring_playback_target_finalizes_zero_equal_unknown_and_bounds():
    wire = OmniDuplexWire()
    _emit_audio_response(wire, "resp_1", ms=400)
    gen0 = wire.epoch
    ack1 = wire.playback_ack(response_id="resp_1", actually_played_ms=120)
    assert ack1["played_ms"] == 120

    # Interrupt creates retiring target preserving response_id/gen/generated_bytes/last_played_ms.
    wire.interrupt()
    assert wire.response_id is None
    with pytest.raises(ValueError):
        wire.playback_ack(response_id="resp_1", actually_played_ms=240)

    # Final cutoff equal to last acknowledged played_ms (120) succeeds on retiring target.
    fin1 = wire.finalize_interrupted_playback(
        response_id="resp_1", generation=gen0, played_ms=120
    )
    assert fin1 == {
        "type": "playback.finalized",
        "response_id": "resp_1",
        "generation": gen0,
        "played_ms": 120,
        "committed_ms": 120,
        "cutoff_unknown": False,
        "history_requires_reconciliation": False,
    }
    # Double finalize rejected.
    with pytest.raises(ValueError):
        wire.finalize_interrupted_playback(
            response_id="resp_1", generation=gen0, played_ms=120
        )

    # Generated audio stopped at 0 ms before any speaker progress: 0 is valid terminal cutoff.
    _emit_audio_response(wire, "resp_2", ms=200)
    gen1 = wire.epoch
    wire.interrupt()
    fin2 = wire.finalize_interrupted_playback(
        response_id="resp_2", generation=gen1, played_ms=0
    )
    assert fin2["played_ms"] == 0 and fin2["cutoff_unknown"] is False

    # Unknown cutoff explicitly marks cutoff_unknown without fabricating 0.
    _emit_audio_response(wire, "resp_3", ms=200)
    gen2 = wire.epoch
    wire.interrupt()
    fin3 = wire.finalize_interrupted_playback(
        response_id="resp_3", generation=gen2, cutoff_unknown=True
    )
    assert fin3["played_ms"] is None
    assert fin3["cutoff_unknown"] is True
    assert fin3["history_requires_reconciliation"] is True

    # Overflowing unfinalized retiring targets fails closed.
    for i in range(wire.MAX_RETIRING_TARGETS):
        _emit_audio_response(wire, f"resp_ov_{i}", ms=100)
        wire.interrupt()
    _emit_audio_response(wire, "resp_ov_overflow", ms=100)
    with pytest.raises(RuntimeError, match="Retiring playback ledger capacity exceeded"):
        wire.interrupt()


def test_handling_typed_low_g_conflict_and_attention_reconciles_order():
    gate = HandlingGate()
    for i in range(8):
        gate.observe(
            _imu_sample(boot_id=1, sample_ms=1 + i),
            100.0 + i * 0.15,
            hardware=True,
        )
    assert gate.reference is not None
    saved_last_at = gate.last_at
    assert gate.last_native_low_g == (True, True, False, 0)

    # Same boot_id & sample_ms with Python-equal mismatched types (1 vs True, 0 vs False, 0.0 vs 0).
    typed_alias = _imu_sample(
        boot_id=1, sample_ms=8, low_g_valid=1, low_g_irq=0, low_g_seq=0.0
    )
    assert gate.observe(typed_alias, 99.0, hardware=True) == ()
    assert gate.reference is None
    assert gate.last_at == saved_last_at

    # Chronological insertion when delayed reconciles_pending arrives after routine contact.
    ledger = AttentionLedger(["robot-01"])
    ledger.begin_topic("robot-01", "active", 10.0)
    assert ledger.heard(
        "robot-01",
        "omni_001122334455_abcdef01234567890123",
        "tell me a story",
        11.0,
        consent_generation=1,
    )
    ledger.human_started("robot-01", 12.0, source_turn_gen=1)
    assert ledger._state("robot-01").pending_interrupted_asr is not None

    # Routine non-handling contact edge arrives with t=12.6 FIRST.
    assert ledger.sensor("robot-01", "contact", 12.6) is True
    # Delayed handling edge arrives with t=12.3 (within [11.0, 17.0] reconciliation window).
    assert ledger.sensor("robot-01", "handling_tilt", 12.3) is True
    assert ledger._state("robot-01").interrupted_asr is not None
    stamps = [edge[1] for edge in ledger._state("robot-01").sensor_edges]
    assert stamps == sorted(stamps)


def test_stop_latency_recorder_and_bridge_floor_ownership(monkeypatch):
    recorder = StopLatencyRecorder(maxlen=4)
    trace = StopLatencyTrace(
        robot_id="robot-01",
        connection_id="c1",
        turn_gen=2,
        playback_gen=1,
        stop_gen=1,
        onset_at=10.0,
        vad_commit_at=10.03,
        fence_at=10.035,
        stop_enqueued_at=10.04,
        stop_sent_at=10.05,
        digital_cutoff_at=10.09,
        acoustic_cutoff_at=None,
        confirmed_delivery=False,
    )
    recorder.record(trace)
    hops = trace.hop_durations_ms()
    assert hops["onset_to_vad_commit_ms"] == pytest.approx(30.0)
    assert hops["onset_to_digital_cutoff_ms"] == pytest.approx(90.0)
    assert hops["onset_to_acoustic_cutoff_ms"] is None
    assert recorder.unconfirmed_deliveries == 1

    # #234: bridge respects owns_speech_floor (idle native connected session allows lease).
    bridge = _load_bridge(monkeypatch)
    native, _ = _load_native(monkeypatch, bridge)
    native.passive_speech_allowed = lambda: True
    bridge.connections["mac-01"] = SimpleNamespace(
        device_id="mac-01",
        session_id="s1",
        client_is_speaking=False,
        calling=False,
        tts=SimpleNamespace(tts_text_queue=Queue(), tts_audio_queue=Queue()),
    )
    idle_session = SimpleNamespace(
        conn=bridge.connections["mac-01"],
        closed=False,
        connected=True,
        _user_was_talking=False,
        _tool_speech_turn=None,
        _pending_audio_commits=(),
        _asr_item_turns={},
        _readonly_queue=asyncio.Queue(),
        _readonly_inflight=None,
        outgoing=asyncio.Queue(),
        _outgoing_bytes=0,
        wire=SimpleNamespace(response_id=None, _retiring_targets={}),
    )
    native._sessions["mac-01"] = idle_session
    assert native.active("mac-01") is True
    assert native.owns_speech_floor("mac-01") is False

    # Lease succeeds while native is idle.
    bridge._grant_session_lease(frozenset({"mac-01"}), True, "lease-tok-1")
    assert bridge.lease_ids == frozenset({"mac-01"})

    # Busy / connecting native still blocks Mac lease.
    idle_session.connected = False
    assert native.owns_speech_floor("mac-01") is True
    with pytest.raises(RuntimeError, match="Native realtime model owns"):
        bridge._grant_session_lease(frozenset({"mac-01"}), True, "lease-tok-2")


@pytest.mark.asyncio
async def test_native_claim_speaker_respects_active_bridge_lease(monkeypatch):
    module, bridge = _load_native(monkeypatch)
    conn = SimpleNamespace(
        device_id="mac-01", session_id="s1", client_listen_mode="realtime"
    )
    bridge.connections["mac-01"] = conn
    session = module.NativeOmniSession(
        conn, url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
        model="openbmb/MiniCPM-o-4_5", token="p" * 32,
    )
    bridge.lease_ids = frozenset({"mac-02"})
    bridge.lease_until = module.time.monotonic() + 10.0
    assert await module.claim_speaker(session) is False
    bridge.lease_ids = frozenset()
    bridge.lease_stopping = True
    assert await module.claim_speaker(session) is False
    bridge.lease_stopping = False
    assert await module.claim_speaker(session) is True


@pytest.mark.parametrize("prefix", ["yeah", "...", "-", "uh-huh"])
def test_partial_acknowledgment_can_become_stop(prefix):
    arbiter = OverlapDecisionArbiter()
    key = OverlapKey("connection", "robot-01", 1, 1)
    arbiter.begin_overlap(key, now=10.0)
    arbiter.resolve(key, now=10.05, transcript=prefix)
    assert arbiter.suppress_unsolicited_p3("robot-01", now=10.08)
    assert arbiter.resolve(key, now=10.1, transcript="actually stop") == ("interrupt", True)
    assert arbiter.resolve(key, now=10.2, transcript="actually stop") == ("interrupt", False)


@pytest.mark.parametrize("token", ["...", "-"])
def test_punctuation_does_not_resolve_overlap(token):
    arbiter = OverlapDecisionArbiter()
    key = OverlapKey("connection", "robot-01", 1, 1)
    arbiter.begin_overlap(key, now=10.0)
    assert arbiter.resolve(key, now=10.1, transcript=token) == ("pending_overlap", False)
    assert arbiter.suppress_unsolicited_p3("robot-01", now=10.2)


@pytest.mark.parametrize(("spoken", "now", "robot_speaking", "safety_active"), [
    ("ừ?", 10.41, True, False),
    ("ừ...", 10.41, True, False),
    ("ừ,", 10.41, True, False),
    ("Hey Pip, ừ", 10.41, True, False),
    ("ừ, dừng lại", 10.41, True, False),
    ("khoan đã", 10.41, True, False),
    ("ừ", 10.45, True, False),
    ("ừ", 10.41, False, False),
    ("ừ", 10.41, True, True),
])
def test_vietnamese_acknowledgment_does_not_retire_an_interruption(
    spoken, now, robot_speaking, safety_active,
):
    arbiter = OverlapDecisionArbiter()
    key = OverlapKey("conn-1", "robot-01", output_generation=1, candidate_generation=1)
    arbiter.begin_overlap(key, now=10.0)
    assert arbiter.resolve(
        key, now=now, transcript=spoken, robot_speaking=robot_speaking,
        safety_active=safety_active,
    ) == ("interrupt", True)


def test_standalone_backchannel_settles_without_flipping_to_interrupt_on_expiry():
    arbiter = OverlapDecisionArbiter(max_pending_s=0.45)
    key = OverlapKey("connection", "robot-01", 1, 1)
    arbiter.begin_overlap(key, now=10.0)
    assert arbiter.resolve(key, now=10.05, transcript="yeah") == ("backchannel", False)
    assert arbiter.suppress_unsolicited_p3("robot-01", now=10.1) is True
    assert arbiter.resolve(key, now=10.6, transcript="") == ("backchannel", False)
    assert arbiter.suppress_unsolicited_p3("robot-01", now=10.6) is False


@pytest.mark.parametrize("at", [10.45, 10.46, 10.6])
@pytest.mark.parametrize("settle_first", [False, True])
def test_current_overlap_accepts_late_correction_after_backchannel(at, settle_first):
    arbiter = OverlapDecisionArbiter(max_pending_s=0.45)
    key = OverlapKey("connection", "robot-01", 1, 1)
    arbiter.begin_overlap(key, now=10.0)
    assert arbiter.resolve(key, now=10.05, transcript="yeah") == ("backchannel", False)
    if settle_first:
        assert arbiter.resolve(key, now=10.45, timed_out=True) == ("backchannel", False)
    assert arbiter.resolve(key, now=at, transcript="actually wait") == ("interrupt", True)
    assert arbiter.resolve(key, now=at, transcript="actually wait") == ("interrupt", False)
    assert not arbiter.suppress_unsolicited_p3("robot-01", now=at)


def test_late_final_acknowledgment_and_retired_connection():
    arbiter = OverlapDecisionArbiter()
    key = OverlapKey("old-connection", "robot-01", 1, 1)
    arbiter.begin_overlap(key, now=10.0)
    assert arbiter.resolve(key, now=10.6, transcript="yeah") == ("interrupt", True)
    assert not arbiter.suppress_unsolicited_p3("robot-01", now=10.6)
    assert arbiter.resolve(
        key, now=10.7, transcript="actually stop", connection_current=False,
    ) == ("unknown", False)
    assert arbiter.resolve(key, now=10.8, transcript="actually stop") == ("unknown", False)


@pytest.mark.asyncio
@pytest.mark.parametrize("admission", ["predicate", "native", "external"])
async def test_expired_overlap_veto_survives_until_owner_resolves(monkeypatch, admission):
    native, bridge = _load_native(monkeypatch)
    conn = SimpleNamespace(
        device_id="mac-01", session_id="deadline", client_listen_mode="realtime",
        client_is_speaking=False,
    )
    bridge.connections["mac-01"] = conn
    session = native.NativeOmniSession(
        conn, url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
        model="openbmb/MiniCPM-o-4_5", token="p" * 32,
    )
    native._sessions["mac-01"] = session
    clock = [10.0]
    monkeypatch.setattr(native, "time", SimpleNamespace(
        monotonic=lambda: clock[0], monotonic_ns=lambda: int(clock[0] * 1_000_000_000),
    ))
    assert session.note_voice_overlap() == "pending_overlap"
    key = session._active_overlap_key

    async def allowed():
        if admission == "native":
            return await native.claim_speaker(session, passive=True)
        if admission == "external":
            return await native.begin_external_speech(conn, passive=True)
        return native.passive_speech_allowed("robot-01")

    assert await allowed() is False
    for clock[0] in (10.45, 10.46, 20.0):
        assert await allowed() is False
    assert native._overlap_arbiter.begin_overlap(key, now=clock[0]) == "interrupt"
    assert native.passive_speech_allowed("robot-02") is True
    assert native._overlap_arbiter.resolve(key, now=clock[0], transcript="yeah") == (
        "interrupt", True,
    )
    assert native._overlap_arbiter.resolve(key, now=clock[0], transcript="actually stop") == (
        "interrupt", False,
    )
    assert native.passive_speech_allowed("robot-01") is True
    # The optional veto never delays the existing higher-priority speech path.
    assert await native.claim_speaker(session, passive=False) is True


@pytest.mark.parametrize("read_first", [False, True])
def test_overlap_deadline_resolution_is_order_independent_and_commits_once(read_first):
    arbiter = OverlapDecisionArbiter(max_pending_s=0.5)
    key = OverlapKey("connection", "robot-01", 1, 1)
    arbiter.begin_overlap(key, now=10.0)
    if read_first:
        assert arbiter.suppress_unsolicited_p3("robot-01", now=10.5) is True
    assert arbiter.resolve(key, now=10.5, transcript="yeah") == ("interrupt", True)
    assert arbiter.resolve(key, now=10.5, timed_out=True) == ("interrupt", False)
    assert arbiter.resolve(key, now=11.0, transcript="yeah") == ("interrupt", False)
    assert not arbiter.suppress_unsolicited_p3("robot-01", now=11.0)


def test_overlap_revocation_is_a_scope_fence_without_a_new_human_turn():
    arbiter = OverlapDecisionArbiter()
    key = OverlapKey("connection", "robot-01", 1, 1)
    arbiter.begin_overlap(key, now=10.0)
    for at in (10.1, 10.2):
        assert arbiter.resolve(key, now=at, consent_revoked=True) == ("interrupt", False)
    assert arbiter.resolve(key, now=10.3, transcript="stop") == ("unknown", False)


def test_settled_backchannel_still_yields_to_current_safety_once():
    arbiter = OverlapDecisionArbiter()
    key = OverlapKey("connection", "robot-01", 1, 1)
    arbiter.begin_overlap(key, now=10.0)
    assert arbiter.resolve(key, now=10.1, transcript="yeah") == ("backchannel", False)
    assert not arbiter.suppress_unsolicited_p3("robot-01", now=10.6)
    assert arbiter.resolve(key, now=10.6, safety_active=True) == ("interrupt", True)
    assert arbiter.resolve(key, now=10.6, safety_active=True) == ("interrupt", False)


def _make_overlap_test_session(
    native, bridge, *, device_id="mac-01", session_id="sess-1", privacy_epoch=1,
):
    sent: list[str] = []

    class FakeWs:
        async def send(self, msg):
            sent.append(msg)

    conn = SimpleNamespace(
        device_id=device_id,
        session_id=session_id,
        client_listen_mode="realtime",
        conn_from_mqtt_gateway=False,
        client_is_speaking=True,
        client_abort=False,
        microphone_privacy_muted=False,
        microphone_privacy_epoch=privacy_epoch,
        websocket=FakeWs(),
    )
    bridge.voice_turn_generation.setdefault(device_id, 0)
    bridge.connections[device_id] = conn
    session = native.NativeOmniSession(
        conn,
        url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
        model="openbmb/MiniCPM-o-4_5",
        token="p" * 32,
    )
    session.connected = True
    session._live_transcript_enabled = True
    native._sessions[device_id] = session
    return session, conn, sent


def _model_socket(native, events):
    class ModelSocket:
        def __aiter__(self):
            async def reader():
                for event in events:
                    yield SimpleNamespace(
                        type=native.aiohttp.WSMsgType.TEXT,
                        data=json.dumps(event),
                    )
            return reader()

    return ModelSocket()



@pytest.mark.asyncio
@pytest.mark.parametrize("stop_failed", [False, True])
async def test_mac_session_after_native_response_finishes(monkeypatch, stop_failed):
    from aiohttp.test_utils import TestClient as BridgeClient
    from aiohttp.test_utils import TestServer

    native, bridge = _load_native(monkeypatch, bridge=_load_bridge(monkeypatch))
    session, conn, packets = _make_overlap_test_session(native, bridge)
    conn.client_is_speaking = conn.calling = False
    session._pet_autonomy_enabled = True
    peer = SimpleNamespace(
        device_id="mac-02",
        client_is_speaking=False,
        calling=False,
        tts=SimpleNamespace(tts_text_queue=Queue(), tts_audio_queue=Queue()),
    )
    bridge.register(peer)
    stop_entered, release_stop, drained = (asyncio.Event() for _ in range(3))

    async def head_send(packet):
        if isinstance(packet, str) and json.loads(packet)["state"] == "stop":
            stop_entered.set()
            await release_stop.wait()
            if stop_failed:
                raise OSError("synthetic head STOP failed")
        packets.append(packet)

    conn.websocket.send = head_send
    original_get = session.outgoing.get

    async def get_outgoing():
        if session.outgoing.empty():
            drained.set()
        return await original_get()

    monkeypatch.setattr(session.outgoing, "get", get_outgoing)
    monkeypatch.setitem(sys.modules, "opuslib_next", SimpleNamespace(
        Encoder=lambda *_: SimpleNamespace(encode=lambda *_: b"synthetic-opus"),
        APPLICATION_AUDIO="audio",
    ))

    async def model(*events):
        session._socket = _model_socket(native, events)
        await session._receive_model()

    credentials = {"Authorization": "Bearer " + "s" * 40}
    request = {"enabled": True, "device_ids": [peer.device_id], "lease_id": "a" * 32}
    async with BridgeClient(TestServer(bridge.create_app())) as client:
        async def grant():
            async with client.post("/session", headers=credentials, json=request) as result:
                if result.ok:
                    return result.status, await result.json()
                return result.status, await result.text()

        await model({"type": "response.created", "response_id": "native", "epoch": 0})
        assert (await grant())[0] == 409  # Active model generation, no PCM yet.
        done = {"type": "response.done", "response_id": "native"}
        await model(_pcm16_delta_event("native"), done, _pcm16_delta_event("native"), done)
        assert session.wire.response_id == "native" and not session.wire.accept_output
        assert session.model_chunks == 1 and session.outgoing.qsize() == 2
        assert (await grant())[0] == 409  # Terminal event arrived, host queue still owns bytes.
        player = asyncio.create_task(session._play())
        try:
            await asyncio.wait_for(stop_entered.wait(), 1)
            assert native._output_owner == conn.device_id and session.outgoing.empty()
            assert (await grant())[0] == 409  # Queue consumed, STOP still on the wire.
            release_stop.set()
            if stop_failed:
                with pytest.raises(OSError, match="synthetic head STOP failed"):
                    await asyncio.wait_for(player, 1)
                await session._shutdown()
                assert native._output_owner_unverified == conn.device_id
                assert (await grant())[0] == 409
            else:
                await asyncio.wait_for(drained.wait(), 1)
                assert native._output_owner is None and not conn.client_is_speaking
                assert session.wire.response_id == "native"  # Historical identity is not ownership.
                status, receipt = await grant()
                assert status == 200, receipt
                assert receipt["enabled"] and receipt["lease_id"] == request["lease_id"]
                assert [json.loads(p)["state"] for p in packets if isinstance(p, str)] == [
                    "start", "stop",
                ]
                assert any(isinstance(p, bytes) for p in packets)
        finally:
            release_stop.set()
            player.cancel()
            await asyncio.gather(player, return_exceptions=True)


async def _drive_overlap_utterance(session, *, frames=1):
    commit_sent = asyncio.Event()
    forwarded_events: list[dict] = []

    async def send(event):
        forwarded_events.append(event)
        if event.get("type") == "input_audio_buffer.commit":
            commit_sent.set()

    session._send = send
    mic = asyncio.create_task(session._send_mic())
    try:
        for _ in range(frames):
            session.queue_mic(bytes(640), True)
        session.queue_mic(bytes(9600), False)
        await asyncio.wait_for(commit_sent.wait(), timeout=1.0)
        async with asyncio.timeout(1.0):
            while session._user_was_talking:
                await asyncio.sleep(0)
    finally:
        mic.cancel()
        await asyncio.gather(mic, return_exceptions=True)
    return forwarded_events


@pytest.mark.asyncio
@pytest.mark.parametrize(("spoken", "interrupt"), [
    ("mm-hm", False), ("huh.", False), ("Ừ.", False), ("u\u031b\u0300", False),
    ("Huh?", True), ("Huh？", True), ("Ừ?", True),
])
async def test_native_overlap_distinguishes_backchannels_from_questions(
    monkeypatch, spoken, interrupt,
):
    from desk_robot.async_tool_scheduler import AsyncToolLease, AsyncToolScheduler

    native, bridge = _load_native(monkeypatch)
    clock = [10.0]
    monkeypatch.setattr(native, "time", SimpleNamespace(
        monotonic=lambda: clock[0], monotonic_ns=lambda: int(clock[0] * 1_000_000_000),
    ))
    session, conn, sent = _make_overlap_test_session(native, bridge)
    scheduler = AsyncToolScheduler(clock=lambda: clock[0])
    session._tool_scheduler = scheduler
    entered, release = asyncio.Event(), asyncio.Event()

    async def active_tool():
        entered.set()
        await release.wait()
        return "active-ok"

    scheduler.admit(
        AsyncToolLease("t0", "look", "robot-01", conn.session_id, 0, 0, "WHEN_IDLE", 10.0, 20.0),
        active_tool,
    )
    await entered.wait()
    inflight_task = asyncio.create_task(release.wait())
    session._readonly_inflight = inflight_task
    try:
        await _drive_overlap_utterance(session, frames=4)
        assert session._active_overlap_key is not None
        assert session._overlap_timer is not None
        assert session._readonly_turn == 0
        assert scheduler.state("t0") == "running"
        assert not inflight_task.cancelled()
        assert native.passive_speech_allowed("robot-01") is False

        clock[0] = 10.41  # 80 ms of speech, 300 ms of silence, then a short ASR delay.
        completion = {"type": "conversation.item.input_audio_transcription.completed",
                      "item_id": "bc1", "transcript": spoken}
        session._socket = _model_socket(native, [{**completion, "item_id": "unmatched"}])
        await session._receive_model()
        assert session._overlap_timer is not None and not sent
        assert session._last_human_transcript == "" and session._heard_queue.empty()

        session._socket = _model_socket(native, [
            {"type": "input_audio_buffer.committed", "item_id": "bc1", "event": {"turn_id": 0}},
            completion, completion,
        ])
        await session._receive_model()

        assert session._overlap_timer is None
        if interrupt:
            assert session._readonly_turn == session._generation == 1
            assert len(sent) == 1 and json.loads(sent[0])["state"] == "stop"
            assert await scheduler.await_retired("t0")
            assert scheduler.state("t0") == "cancelled"
            assert session._last_human_transcript == spoken
            heard = session._heard_queue.get_nowait()
            assert heard.transcript == spoken
            assert heard.native_turn == 1
            assert session._heard_queue.empty() and session._readonly_queue.empty()
            return

        # A timely acknowledgment preserves the active tool, turn, and speech.
        assert session._readonly_turn == 0
        assert session._generation == 0
        assert scheduler.state("t0") == "running"
        assert not inflight_task.cancelled()
        assert sent == []
        assert session._readonly_queue.empty()
        assert session._last_human_transcript == ""
        clock[0] = 10.5
        assert native.passive_speech_allowed("robot-01") is True
    finally:
        release.set()
        session._clear_overlap_state(invalidate_connection=True)
        await asyncio.gather(inflight_task, return_exceptions=True)
        await scheduler.await_retired("t0")


@pytest.mark.asyncio
@pytest.mark.parametrize("via_barge", [True, False])
async def test_native_overlap_stop_immediate_and_asr_commits_once(monkeypatch, via_barge):
    from desk_robot.async_tool_scheduler import AsyncToolLease, AsyncToolScheduler

    native, bridge = _load_native(monkeypatch)
    clock = [20.0]
    monkeypatch.setattr(native, "time", SimpleNamespace(
        monotonic=lambda: clock[0], monotonic_ns=lambda: int(clock[0] * 1_000_000_000),
    ))
    session, conn, sent = _make_overlap_test_session(native, bridge)
    scheduler = AsyncToolScheduler(clock=lambda: clock[0])
    session._tool_scheduler = scheduler
    entered, release = asyncio.Event(), asyncio.Event()

    async def active_tool():
        entered.set()
        await release.wait()
        return "stopped"

    scheduler.admit(
        AsyncToolLease("t0", "look", "robot-01", conn.session_id, 0, 0, "WHEN_IDLE", 20.0, 30.0),
        active_tool,
    )
    await entered.wait()
    try:
        await _drive_overlap_utterance(session)
        assert session._overlap_timer is not None
        assert scheduler.state("t0") == "running"
        clock[0] = 20.1
        if via_barge:
            assert await native.on_barge(conn) is True
        else:
            session._socket = _model_socket(native, [
                {"type": "input_audio_buffer.committed", "item_id": "st1",
                 "event": {"turn_id": 0}},
                {"type": "conversation.item.input_audio_transcription.completed",
                 "item_id": "st1", "transcript": "stop"},
            ])
            await session._receive_model()

        assert session._overlap_timer is None
        assert session._active_overlap_key is None
        assert await scheduler.await_retired("t0")
        assert scheduler.state("t0") == "cancelled"
        assert session._readonly_turn == 1
        assert session._direct_reply_available is False
        assert session._readonly_queue.empty()
        assert len(sent) == 1 and '"state": "stop"' in sent[0]
        assert native.passive_speech_allowed("robot-01") is True
    finally:
        release.set()
        session._clear_overlap_state(invalidate_connection=True)
        await scheduler.await_retired("t0")


@pytest.mark.asyncio
async def test_native_overlap_genuine_correction_commits_once_and_queues_new_tool(monkeypatch):
    from desk_robot.async_tool_scheduler import AsyncToolLease, AsyncToolScheduler

    native, bridge = _load_native(monkeypatch)
    clock = [30.0]
    monkeypatch.setattr(native, "time", SimpleNamespace(
        monotonic=lambda: clock[0], monotonic_ns=lambda: int(clock[0] * 1_000_000_000),
    ))
    session, conn, sent = _make_overlap_test_session(native, bridge)
    scheduler = AsyncToolScheduler(clock=lambda: clock[0])
    session._tool_scheduler = scheduler
    entered, release = asyncio.Event(), asyncio.Event()

    async def old_tool():
        entered.set()
        await release.wait()
        return "old"

    scheduler.admit(
        AsyncToolLease("old", "look", "robot-01", conn.session_id, 0, 0, "WHEN_IDLE", 30.0, 40.0),
        old_tool,
    )
    await entered.wait()
    try:
        await _drive_overlap_utterance(session)
        assert session._readonly_turn == 0
        assert scheduler.state("old") == "running"

        clock[0] = 30.15
        session._socket = _model_socket(native, [
            {"type": "input_audio_buffer.committed", "item_id": "c1", "event": {"turn_id": 0}},
            {"type": "conversation.item.input_audio_transcription.completed",
             "item_id": "c1", "transcript": "check your battery status"},
        ])
        await session._receive_model()

        assert session._overlap_timer is None
        assert session._active_overlap_key is None
        assert await scheduler.await_retired("old")
        assert scheduler.state("old") == "cancelled"
        assert session._readonly_turn == 1
        assert len(sent) == 1 and '"state": "stop"' in sent[0]
        assert session._last_human_transcript == "check your battery status"
        queued = session._readonly_queue.get_nowait()
        assert queued[0] == "power-status"
        assert queued[2:] == (session._generation, session._readonly_turn)
        assert session._tool_speech_turn == (session._generation, session._readonly_turn)
    finally:
        release.set()
        session._clear_overlap_state(invalidate_connection=True)
        await scheduler.await_retired("old")


@pytest.mark.asyncio
async def test_native_overlap_ambiguous_silence_and_punctuation_fire_bounded_deadline(monkeypatch):
    from desk_robot.async_tool_scheduler import AsyncToolLease, AsyncToolScheduler

    native, bridge = _load_native(monkeypatch)
    monkeypatch.setattr(native, "_overlap_arbiter", OverlapDecisionArbiter(max_pending_s=0.05))
    session, conn, sent = _make_overlap_test_session(native, bridge)
    scheduler = AsyncToolScheduler()
    session._tool_scheduler = scheduler
    entered, release = asyncio.Event(), asyncio.Event()

    async def active_tool():
        entered.set()
        await release.wait()
        return "running"

    now = time.monotonic()
    scheduler.admit(
        AsyncToolLease(
            "t0", "look", "robot-01", conn.session_id, 0, 0, "WHEN_IDLE", now, now + 60.0,
        ),
        active_tool,
    )
    await entered.wait()
    try:
        key_state = session.note_voice_overlap(deadline_s=0.05)
        assert key_state == "pending_overlap"
        key = session._active_overlap_key
        assert key is not None and session._overlap_timer is not None
        assert native.passive_speech_allowed("robot-01") is False

        # Punctuation alone does not settle ambiguity or cancel the bounded timer.
        session._pending_audio_commits.append((session._input_generation, session._readonly_turn))
        session._socket = _model_socket(native, [
            {"type": "input_audio_buffer.committed", "item_id": "p1", "event": {"turn_id": 0}},
            {"type": "conversation.item.input_audio_transcription.completed",
             "item_id": "p1", "transcript": "..."},
        ])
        await session._receive_model()
        assert session._active_overlap_key == key
        assert session._overlap_timer is not None
        assert scheduler.state("t0") == "running"
        assert sent == []

        # Wait for the real bounded loop.call_later deadline callback to commit once.
        async with asyncio.timeout(1.0):
            while session._active_overlap_key is not None or not sent:
                await asyncio.sleep(0.01)

        assert await scheduler.await_retired("t0")
        assert scheduler.state("t0") == "cancelled"
        assert session._readonly_turn == 1
        assert len(sent) == 1 and '"state": "stop"' in sent[0]
        assert native.passive_speech_allowed("robot-01") is True
        # Repeating deadline callback for the same key is inert.
        assert await session._handle_overlap_deadline(key) is False
        assert len(sent) == 1
    finally:
        release.set()
        session._clear_overlap_state(invalidate_connection=True)
        await scheduler.await_retired("t0")


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["sent", "failed", "cancelled", "replaced"])
async def test_overlap_flush_holds_speaker_through_model_eof(monkeypatch, outcome):
    native, bridge = _load_native(monkeypatch, bridge=_load_bridge(monkeypatch))
    session, conn, _ = _make_overlap_test_session(native, bridge)
    peer, other, peer_packets = _make_overlap_test_session(
        native, bridge, device_id="mac-02", session_id="other",
    )
    other.client_is_speaking = False
    entered, release, cleaning = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def held_stop(packet):
        assert json.loads(packet)["flush"]
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cleaning.set()
            await release.wait()
            raise
        if outcome == "failed":
            raise OSError("lost transport")

    initial_send = conn.websocket.send
    conn.websocket.send = held_stop
    assert session.note_voice_overlap(deadline_s=0) == "pending_overlap"
    conn.client_is_speaking = False  # Ordinary STOP already sent, decoder flush outstanding.
    await asyncio.wait_for(entered.wait(), 1)
    session._socket = _model_socket(native, [])
    await session._run_model_receiver()
    shutdown = asyncio.create_task(session._shutdown())
    try:
        await asyncio.sleep(0)
        assert not shutdown.done()
        (deadline,) = session._request_worker_cancellation()
        assert not deadline.cancelling()
        if outcome == "cancelled":
            deadline.cancel()
            await asyncio.wait_for(cleaning.wait(), 1)
            assert session._request_worker_cancellation() == [deadline]
            assert deadline.cancelling() == 1
        if outcome == "replaced":
            replacement, conn, _ = _make_overlap_test_session(native, bridge, session_id="new")
            assert not replacement._request_worker_cancellation()
        assert not await native.begin_external_speech(other)
        assert not await native.claim_speaker(peer)
        assert not peer_packets
    finally:
        release.set()
        await shutdown

    assert deadline.done()
    if outcome != "sent":
        assert native._output_owner_unverified == session.device
        assert not await native.begin_external_speech(other)
        if outcome != "replaced":
            conn.websocket.send = initial_send
        await native.send_external_urgent_stop(conn)
    assert await native.begin_external_speech(other)
    await native.end_external_speech(other)


@pytest.mark.asyncio
@pytest.mark.parametrize("order", ["failed", "new_session", "unregistered", "clean_reconnect"])
async def test_overlap_completion_rechecks_decoder_owner(monkeypatch, order):
    native, bridge = _load_native(monkeypatch, bridge=_load_bridge(monkeypatch))
    session, conn, _ = _make_overlap_test_session(native, bridge)
    if order == "failed":
        async def lost_stop(packet):
            raise OSError("lost transport")
        conn.websocket.send = lost_stop

    waiting = asyncio.Queue()
    lock = native._output_owner_lock
    acquire = lock.acquire

    async def queued_acquire():
        waiting.put_nowait(asyncio.current_task())
        return await acquire()

    async with lock:
        monkeypatch.setattr(lock, "acquire", queued_acquire)
        assert session.note_voice_overlap(deadline_s=0) == "pending_overlap"
        conn.client_is_speaking = False
        deadline = await asyncio.wait_for(waiting.get(), 1)
        if order == "failed":
            shutdown = asyncio.create_task(session._shutdown())
            assert await asyncio.wait_for(waiting.get(), 1) is shutdown
        else:
            native._output_owner = session.device
            if order == "new_session":
                _make_overlap_test_session(native, bridge, session_id="new")
            else:
                bridge.unregister(conn)
            if order == "clean_reconnect":
                bridge.register(SimpleNamespace(device_id=session.device))
            else:
                native._output_owner_unverified = session.device
    if order == "failed":
        await shutdown
    else:
        await deadline
    expected = None if order == "clean_reconnect" else session.device
    assert native._output_owner == native._output_owner_unverified == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("invalidate", [False, True])
async def test_native_overlap_deadline_survives_retired_peer_candidates(monkeypatch, invalidate):
    native, bridge = _load_native(monkeypatch)
    robots = {"mac-01": "robot-01", "mac-02": "robot-02"}
    monkeypatch.setattr(bridge, "robot_for_device", robots.get)
    now = [20.0]
    monkeypatch.setattr(native, "time", SimpleNamespace(
        monotonic=lambda: now[0], monotonic_ns=lambda: int(now[0] * 1_000_000_000),
    ))
    monkeypatch.setattr(native, "_preroll_continuous_time", lambda: now[0])
    speaker, conn, sent = _make_overlap_test_session(native, bridge)
    peer, _, peer_sent = _make_overlap_test_session(
        native, bridge, device_id="mac-02", session_id="peer-session",
    )
    remote = []
    monkeypatch.setattr(speaker, "_schedule_remote_cancel", remote.extend)

    try:
        assert speaker.note_voice_overlap() == "pending_overlap"
        key = speaker._active_overlap_key
        assert key is not None
        for index in range(native._overlap_arbiter.MAX_ENTRIES):
            now[0] = 20.1 + index * 0.001
            assert peer.note_voice_overlap() == "pending_overlap"
            peer._clear_overlap_state(
                invalidate_connection=invalidate, retire_active=not invalidate,
            )

        now[0] = 20.46
        # Drive the real callback directly instead of waiting for real time.
        assert await speaker._handle_overlap_deadline(key)
        assert [json.loads(packet) for packet in sent] == [{
            "type": "tts", "state": "stop", "flush": True, "session_id": conn.session_id,
        }]
        assert [event["type"] for event in remote] == [
            "response.cancel", "output_audio_buffer.clear",
        ]
        assert peer_sent == []
        assert not await speaker._handle_overlap_deadline(key)
        assert len(sent) == 1 and len(remote) == 2
    finally:
        speaker._clear_overlap_state(invalidate_connection=True)
        peer._clear_overlap_state(invalidate_connection=True)


@pytest.mark.asyncio
async def test_native_overlap_exact_deadline_repeated_resolution_and_late_transcript(monkeypatch):
    from desk_robot.async_tool_scheduler import AsyncToolLease, AsyncToolScheduler

    native, bridge = _load_native(monkeypatch)
    clock = [50.0]
    monkeypatch.setattr(native, "time", SimpleNamespace(
        monotonic=lambda: clock[0], monotonic_ns=lambda: int(clock[0] * 1_000_000_000),
    ))

    # Part A: exact deadline now == deadline_at commits once and cannot downgrade "mm-hm".
    session, conn, sent = _make_overlap_test_session(native, bridge)
    scheduler = AsyncToolScheduler(clock=lambda: clock[0])
    session._tool_scheduler = scheduler
    entered, release = asyncio.Event(), asyncio.Event()

    async def tool_work():
        entered.set()
        await release.wait()
        return "v"

    scheduler.admit(
        AsyncToolLease("t0", "look", "robot-01", conn.session_id, 0, 0, "WHEN_IDLE", 50.0, 60.0),
        tool_work,
    )
    await entered.wait()
    try:
        await _drive_overlap_utterance(session)
        key = session._active_overlap_key
        assert key is not None
        clock[0] = 50.45  # Exact boundary: 50.0 + 0.45
        assert native.passive_speech_allowed("robot-01") is False

        dup = {"type": "conversation.item.input_audio_transcription.completed",
               "item_id": "exact1", "transcript": "mm-hm"}
        session._socket = _model_socket(native, [
            {"type": "input_audio_buffer.committed", "item_id": "exact1", "event": {"turn_id": 0}},
            dup,
            dup,
        ])
        await session._receive_model()

        assert await scheduler.await_retired("t0")
        assert scheduler.state("t0") == "cancelled"
        assert session._readonly_turn == 1
        assert len(sent) == 1 and '"state": "stop"' in sent[0]
        assert await session._handle_overlap_deadline(key) is False
        assert native._overlap_arbiter.resolve(key, now=50.5, transcript="mm-hm") == (
            "interrupt", False,
        )
        assert native.passive_speech_allowed("robot-01") is True
    finally:
        release.set()
        session._clear_overlap_state(invalidate_connection=True)
        await scheduler.await_retired("t0")

    # Part B: late transcript after deadline already committed is dropped as stale.
    clock[0] = 60.0
    s2, conn2, sent2 = _make_overlap_test_session(native, bridge, session_id="sess-late")
    try:
        await _drive_overlap_utterance(s2)
        key2 = s2._active_overlap_key
        assert key2 is not None
        clock[0] = 60.5
        assert await s2._handle_overlap_deadline(key2) is True
        assert s2._readonly_turn == 1
        assert len(sent2) == 1
        dropped_before = s2.native_readonly_tools_dropped
        clock[0] = 60.7
        s2._socket = _model_socket(native, [
            {"type": "input_audio_buffer.committed", "item_id": "late1", "event": {"turn_id": 0}},
            {"type": "conversation.item.input_audio_transcription.completed",
             "item_id": "late1", "transcript": "actually check your battery status"},
        ])
        await s2._receive_model()
        assert s2.native_readonly_tools_dropped == dropped_before + 1
        assert s2._readonly_queue.empty()
        assert len(sent2) == 1
        assert s2._readonly_turn == 1
    finally:
        s2._clear_overlap_state(invalidate_connection=True)


@pytest.mark.asyncio
async def test_native_overlap_reconnect_revoke_regrant_and_timer_retirement(monkeypatch):
    from desk_robot.async_tool_scheduler import AsyncToolLease, AsyncToolScheduler

    native, bridge = _load_native(monkeypatch)
    clock = [70.0]
    monkeypatch.setattr(native, "time", SimpleNamespace(
        monotonic=lambda: clock[0], monotonic_ns=lambda: int(clock[0] * 1_000_000_000),
    ))

    # 1. Reconnect retires old timer/candidate and cannot disturb replacement session.
    s_disc, conn_disc, sent_disc = _make_overlap_test_session(
        native, bridge, session_id="conn-disc",
    )
    assert s_disc.note_voice_overlap(onset_at=70.0) == "pending_overlap"
    assert s_disc._overlap_timer is not None
    native.unregister(conn_disc)
    assert s_disc.closed is True
    assert s_disc._overlap_timer is None
    assert sent_disc == []
    assert native.passive_speech_allowed("robot-01") is True

    s1, conn1, sent1 = _make_overlap_test_session(native, bridge, session_id="conn-old")
    assert s1.note_voice_overlap(onset_at=70.0) == "pending_overlap"
    old_key = s1._active_overlap_key
    assert s1._overlap_timer is not None
    assert native.passive_speech_allowed("robot-01") is False

    s2, conn2, sent2 = _make_overlap_test_session(native, bridge, session_id="conn-new")
    # Even before unregister(conn1), replaced bridge.connections fences s1's deadline.
    clock[0] = 70.5
    assert await s1._handle_overlap_deadline(old_key) is False
    assert sent1 == [] and sent2 == []
    assert s1._overlap_timer is None
    assert native.passive_speech_allowed("robot-01") is True

    # 2. Privacy revoke + regrant fences pre-revoke candidate without committing a new turn.
    scheduler = AsyncToolScheduler(clock=lambda: clock[0])
    s2._tool_scheduler = scheduler
    entered, release = asyncio.Event(), asyncio.Event()

    async def post_regrant_tool():
        entered.set()
        await release.wait()
        return "fresh"

    try:
        clock[0] = 71.0
        assert s2.note_voice_overlap(onset_at=71.0) == "pending_overlap"
        revoked_key = s2._active_overlap_key
        assert s2._overlap_timer is not None
        conn2.microphone_privacy_muted = True
        conn2.microphone_privacy_epoch = 2
        # Revoke via route_audio / mark_human_onset immediately retires candidate & timer.
        assert native.mark_human_onset_for_preroll("mac-01") is False
        assert s2._overlap_timer is None
        assert s2._active_overlap_key is None
        assert s2._readonly_turn == 0
        assert sent2 == []

        # Regrant with incremented epoch; old candidate cannot fire or cancel a newer tool.
        conn2.microphone_privacy_muted = False
        conn2.microphone_privacy_epoch = 3
        scheduler.admit(
            AsyncToolLease(
                "t_regrant", "look", "robot-01", conn2.session_id, 0, 3, "WHEN_IDLE", 71.0, 90.0,
            ),
            post_regrant_tool,
        )
        await entered.wait()
        clock[0] = 71.6
        assert await s2._handle_overlap_deadline(revoked_key) is False
        assert scheduler.state("t_regrant") == "running"
        assert sent2 == []

        # Also verify epoch bump across revoke->regrant without intermediate callback fences timer.
        clock[0] = 72.0
        assert s2.note_voice_overlap(onset_at=72.0) == "pending_overlap"
        epoch_key = s2._active_overlap_key
        conn2.microphone_privacy_epoch = 4
        clock[0] = 72.6
        assert await s2._handle_overlap_deadline(epoch_key) is False
        assert s2._overlap_timer is None
        assert scheduler.state("t_regrant") == "running"
        assert sent2 == []

        # Close transition retires timer cleanly.
        clock[0] = 73.0
        assert s2.note_voice_overlap(onset_at=73.0) == "pending_overlap"
        assert s2._overlap_timer is not None
        s2.fail("Mac live context permission revoked")
        assert s2._overlap_timer is None
        assert s2._active_overlap_key is None
        assert native.passive_speech_allowed("robot-01") is True
    finally:
        release.set()
        s2._clear_overlap_state(invalidate_connection=True)
        await scheduler.await_retired("t_regrant")



@pytest.mark.asyncio
@pytest.mark.parametrize(("words", "reading"), [
    ("What is your humidity reading?", "valid"),
    ("How humid is it near you?", "valid"),
    ("Hey Pip, how humid is it around you right now?", "valid"),
    ("How humid is it near you?", "unsequenced"),
    ("How humid is it near you?", "invalid"),
    ("How humid is it around you?", "unavailable"),
    ("How humid is it right now?", None),
    ("How humid is it outside?", None),
    ("How humid is it in the terrarium?", None),
    ("How humid will it be near you tomorrow?", None),
    ("How humid was it near you yesterday?", None),
    ("How humid should it be near you?", None),
])
async def test_local_humidity_question_uses_measured_aux_read(monkeypatch, words, reading):
    native, bridge = _load_native(monkeypatch, bridge=_load_bridge(monkeypatch))
    session, conn, _ = _make_overlap_test_session(native, bridge)
    conn.client_is_speaking = False
    session._robot_name, session._fleet_pet_names = "Pip", ("Pip", "Dot")
    calls = []

    async def call(owner, route, payload):
        assert owner is conn
        calls.append((route, payload))
        if reading == "unavailable":
            return {"robot_id": "robot-01", "available": False}
        return {
            "robot_id": "robot-01", "power": {},
            "climate": {
                "valid": reading in {"valid", "unsequenced"}, "temp_centi": 2210,
                **({} if reading == "unsequenced" else {"seq": 7}),
                "rh_centi": 4825, "age_ms": 40,
            },
        }

    monkeypatch.setitem(sys.modules, "plugins_func.functions.desk_robot_tools", SimpleNamespace(
        call=call,
    ))
    await _drive_overlap_utterance(session)
    session._socket = _model_socket(native, [
        {"type": "input_audio_buffer.committed", "item_id": "humid", "event": {"turn_id": 0}},
        {"type": "conversation.item.input_audio_transcription.completed",
         "item_id": "humid", "transcript": words},
    ])
    await session._receive_model()

    batch = []
    while not session._readonly_queue.empty():
        batch.append(session._readonly_queue.get_nowait())
    facts = await session._run_readonly_batch(batch)
    await asyncio.gather(*tuple(session._pending_cancels))
    if reading is None:
        assert not calls and not facts and session._tool_speech_turn is None
        return

    assert calls == [("aux-status", {})]
    [fact] = facts
    if reading == "valid":
        assert fact["source"] == "validated_wroom_raw_aux_not_calibrated"
        assert fact["physical_acceptance_verified"] is False
        assert fact["sht41"] == {"temp_centi": 2210, "humidity_centi": 4825, "age_ms": 40}
    else:
        assert fact["available"] is False and "sht41" not in fact


@pytest.mark.asyncio
async def test_native_overlap_external_speaker_two_robots_preroll_and_retired_candidate(
    monkeypatch,
):
    from desk_robot.async_tool_scheduler import AsyncToolLease, AsyncToolScheduler

    native, bridge = _load_native(monkeypatch, bridge=_load_bridge(monkeypatch))
    monkeypatch.setenv("DESK_ROBOT_OMNI_ROBOTS", "robot-01,robot-02")
    clock = [80.0]
    monkeypatch.setattr(native, "time", SimpleNamespace(
        monotonic=lambda: clock[0], monotonic_ns=lambda: int(clock[0] * 1_000_000_000),
    ))
    s1, conn1, sent1 = _make_overlap_test_session(
        native, bridge, device_id="mac-01", session_id="s-r1",
    )
    s2, conn2, sent2 = _make_overlap_test_session(
        native, bridge, device_id="mac-02", session_id="s-r2",
    )
    scheduler1 = AsyncToolScheduler(clock=lambda: clock[0])
    scheduler2 = AsyncToolScheduler(clock=lambda: clock[0])
    s1._tool_scheduler = scheduler1
    s2._tool_scheduler = scheduler2
    e1, e2, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def work1():
        e1.set()
        await release.wait()
        return "r1"

    async def work2():
        e2.set()
        await release.wait()
        return "r2"

    scheduler1.admit(
        AsyncToolLease(
            "r1-t0", "look", "robot-01", conn1.session_id, 0, 0, "WHEN_IDLE", 80.0, 99.0,
        ),
        work1,
    )
    scheduler2.admit(
        AsyncToolLease(
            "r2-t0", "look", "robot-02", conn2.session_id, 0, 0, "WHEN_IDLE", 80.0, 99.0,
        ),
        work2,
    )
    await asyncio.gather(e1.wait(), e2.wait())

    try:
        # 1. Pre-roll preservation across lease release into overlap handling.
        bridge.lease_ids = frozenset({"mac-02"})
        bridge.lease_until = 80.2
        f1, f2, f3 = b"\x11" * 1920, b"\x22" * 1920, b"\x33" * 1920
        assert native.route_audio(conn1, f1, False) is True
        assert native.route_audio(conn1, f2, True) is True
        assert native.mark_human_onset_for_preroll("mac-01") is True
        clock[0] = 80.3
        assert native.route_audio(conn1, f3, True) is True
        appended: list[bytes] = []
        orig_append = s1.wire.append_audio

        def spy_append(pcm16k, **kwargs):
            appended.append(pcm16k)
            return orig_append(pcm16k, **kwargs)

        monkeypatch.setattr(s1.wire, "append_audio", spy_append)
        sent_events = asyncio.Event()

        async def send1(_ev):
            if len(appended) >= 3:
                sent_events.set()

        s1._send = send1
        mic = asyncio.create_task(s1._send_mic())
        try:
            await asyncio.wait_for(sent_events.wait(), timeout=1.0)
        finally:
            mic.cancel()
            await asyncio.gather(mic, return_exceptions=True)
        assert appended[:3] == [f1, f2, f3]
        assert s1._active_overlap_key is not None
        retired_key = s1._active_overlap_key
        s1._user_was_talking = False

        # 2. Two robots isolation + external speaker passive veto.
        assert native.passive_speech_allowed("robot-01") is False
        assert native.passive_speech_allowed("robot-02") is True
        assert await native.begin_external_speech(conn1, passive=True) is False

        # 3. Non-passive external speaker retires s1's pending overlap & timer cleanly.
        assert await native.begin_external_speech(conn1, passive=False) is True
        assert s1._overlap_timer is None
        assert s1._active_overlap_key is None
        await native.end_external_speech(conn1, stop_confirmed=True)
        assert native.passive_speech_allowed("robot-01") is True

        # 4. Retired candidate cannot cancel a newer tool on s1 or disturb robot-02.
        e_new = asyncio.Event()

        async def newer_work():
            e_new.set()
            await release.wait()
            return "newer"

        scheduler1.admit(
            AsyncToolLease(
                "r1-t1", "look", "robot-01", conn1.session_id,
                s1._readonly_turn, 0, "WHEN_IDLE", 80.4, 99.0,
            ),
            newer_work,
        )
        await e_new.wait()
        clock[0] = 81.0
        stops_before = len(sent1)
        assert await s1._handle_overlap_deadline(retired_key) is False
        assert scheduler1.state("r1-t1") == "running"
        assert scheduler2.state("r2-t0") == "running"
        assert len(sent1) == stops_before
        assert sent2 == []
    finally:
        release.set()
        s1._clear_overlap_state(invalidate_connection=True)
        s2._clear_overlap_state(invalidate_connection=True)
        await asyncio.gather(
            scheduler1.await_retired("r1-t0"),
            scheduler1.await_retired("r1-t1"),
            scheduler2.await_retired("r2-t0"),
        )


def test_proactive_bid_cancel_neutral_normalizes_reason_and_tracks_counts():
    from desk_robot.brain_arbiter import ProactiveBidTracker

    tracker = ProactiveBidTracker()
    for bid_id in ("b1", "b2", "b3"):
        tracker.record_bid(
            bid_id=bid_id, robot_id="robot-01", category="scene", generation=1,
            response_seeking=True, delivery_confirmed=True,
            voice_monitored=True, user_present=True, issued_at=10.0,
        )
    assert tracker.cancel_neutral("b1", reason="intentional_silence") is True
    assert tracker.cancel_neutral("b2", reason="revoked_fence") is True
    assert tracker.cancel_neutral("b3", reason="free-form-text") is True
    assert tracker.cancel_neutral("b1", reason="intentional_silence") is False
    assert tracker.cancel_neutral("missing", reason="intentional_silence") is False
    assert tracker.neutral_outcome_summary() == {
        "counts": {"intentional_silence": 1, "revoked_fence": 1, "unknown": 1},
        "last_reason": "unknown",
    }


@pytest.mark.asyncio
async def test_stop_trace_recorder_failures_increment_counters_without_blocking(monkeypatch):
    native, bridge = _load_native(monkeypatch, bridge=_load_bridge(monkeypatch))
    session, conn, sent = _make_overlap_test_session(native, bridge)

    def broken_record(_trace):
        raise RuntimeError("trace store down")

    monkeypatch.setattr(native._stop_latency_recorder, "record", broken_record)
    monkeypatch.setattr(bridge._bridge_stop_latency_recorder, "record", broken_record)
    before_native = native._stop_trace_record_failures
    before_bridge = bridge._bridge_stop_trace_record_failures

    await native.flush_head(session, force=True)
    await bridge._send_urgent_flush_stop(conn, native)

    assert len(sent) >= 2
    assert native._stop_trace_record_failures == before_native + 1
    assert bridge._bridge_stop_trace_record_failures == before_bridge + 1
    assert native.status("mac-01")["stop_trace_record_failures"] == before_native + 1


def test_overlap_arbiter_expires_across_continuous_sleep_when_monotonic_freezes():
    arbiter = OverlapDecisionArbiter(max_pending_s=0.45)
    k1 = OverlapKey("conn-1", "robot-01", output_generation=1, candidate_generation=1)
    assert arbiter.begin_overlap(k1, now=10.0, now_continuous=100.0) == "pending_overlap"
    assert arbiter.resolve(
        k1, now=10.1, now_continuous=100.1, transcript="uh-huh", robot_speaking=True,
    ) == ("backchannel", False)
    assert arbiter.suppress_unsolicited_p3("robot-01", now=10.2, now_continuous=100.4) is True
    assert arbiter.suppress_unsolicited_p3("robot-01", now=10.2, now_continuous=120.0) is False

    k2 = OverlapKey("conn-1", "robot-01", output_generation=1, candidate_generation=2)
    assert arbiter.begin_overlap(k2, now=11.0, now_continuous=200.0) == "pending_overlap"
    assert arbiter.is_expired_pending(k2, now=11.1, now_continuous=201.0) is True


def test_preroll_expires_across_continuous_sleep_and_route_audio_forwards_stamps(monkeypatch):
    buf = MicPreRollBuffer(max_age_s=1.5)
    pcm = b"\x11" * 1920
    assert buf.stage_frame(
        pcm, have_voice=False, captured_at=10.0, captured_continuous_at=100.0,
        seq=0, connection_id="c1", robot_id="robot-01", consent_epoch=1, now=10.1,
    )
    assert buf.commit_onset(
        10.2, now_continuous=100.2, connection_id="c1", robot_id="robot-01", consent_epoch=1,
    )
    assert buf.drain_ordered(
        10.3, now_continuous=102.0, connection_id="c1", robot_id="robot-01", consent_epoch=1,
    ) == []

    native, bridge = _load_native(monkeypatch, bridge=_load_bridge(monkeypatch))
    monkeypatch.setenv("DESK_ROBOT_OMNI_ROBOTS", "robot-01")
    session, conn, _ = _make_overlap_test_session(native, bridge)
    mono, cont = [50.0], [500.0]
    monkeypatch.setattr(native, "time", SimpleNamespace(
        monotonic=lambda: mono[0], monotonic_ns=lambda: int(mono[0] * 1_000_000_000),
    ))
    monkeypatch.setattr(native, "continuous_monotonic", lambda: cont[0])
    forwarded = []
    monkeypatch.setattr(
        session, "queue_mic",
        lambda frame, voice, *, captured_at=None, captured_continuous_at=None: forwarded.append(
            (frame, voice, captured_at, captured_continuous_at)
        ) or True,
    )
    bridge.lease_ids = frozenset({"mac-02"})
    bridge.lease_until = 50.2
    assert native.route_audio(conn, pcm, True) is True
    assert native.mark_human_onset_for_preroll("mac-01") is True
    mono[0] = 50.3
    cont[0] = 500.3
    assert native.route_audio(conn, b"\x22" * 1920, True) is True
    assert [(item[2], item[3]) for item in forwarded] == [(50.0, 500.0), (None, None)]
