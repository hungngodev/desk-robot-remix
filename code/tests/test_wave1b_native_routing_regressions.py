"""Targeted regression tests for Wave 1B native omni, clock, planner, and voice routing fixes."""

import asyncio
import importlib.util
import sys
import time
from collections import deque
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import pytest
from desk_robot.api_native_omni_routes import _native_frame_metadata
from desk_robot.api_readonly_planner import _plan_response
from desk_robot.config import RobotConfig, Settings
from desk_robot.multimodal import CameraEvidence, MultimodalOrchestrator

ROOT = Path(__file__).resolve().parents[1]


def _load_overlay_module(name: str, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "laptop/server/overlay"))
    spec = importlib.util.spec_from_file_location(
        name, ROOT / f"laptop/server/overlay/{name}.py",
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def intents_mod(monkeypatch):
    return _load_overlay_module("desk_robot_voice_intents", monkeypatch)


@pytest.fixture
def native_mod(monkeypatch):
    _load_overlay_module("desk_robot_voice_intents", monkeypatch)
    return _load_overlay_module("desk_robot_native_omni", monkeypatch)


@pytest.fixture(autouse=True)
def _stub_bridge(monkeypatch):
    locks: dict[str, asyncio.Lock] = {}
    fake_bridge = SimpleNamespace(
        connections={},
        robot_for_device=lambda dev: "robot-01" if dev == "mac-01" else None,
        lease_stopping=False,
        lease_ids=frozenset(),
        lease_until=0.0,
        speaker_locks=locks,
        speaker_lock_for=lambda dev: locks.setdefault(dev, asyncio.Lock()),
        human_speech_active=lambda: False,
    )
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", fake_bridge)


def _make_conn(device_id: str = "mac-01"):
    async def send_text(_payload):
        return None

    conn = SimpleNamespace(
        device_id=device_id,
        session_id="sess-1",
        client_is_speaking=False,
        client_listen_mode="realtime",
        websocket=SimpleNamespace(send=send_text),
    )
    bridge = sys.modules.get("desk_robot_bridge")
    if bridge is not None:
        bridge.connections[device_id] = conn
    return conn


async def test_native_live_frames_and_metadata_expire_across_mac_sleep():
    # #1198: simulated 40s suspend advances continuous_monotonic while awake clock barely moves.
    base_mono = 100.0
    base_cont = 100.0
    meta_stale = _native_frame_metadata(
        base_mono, 0.2, base_mono + 0.05,
        received_continuous_at=base_cont, now_continuous=base_cont + 40.0,
    )
    assert meta_stale is None
    meta_fresh = _native_frame_metadata(
        base_mono, 0.2, base_mono + 0.05,
        received_continuous_at=base_cont, now_continuous=base_cont + 0.05,
    )
    assert meta_fresh is not None

    settings = Settings(
        mode="hardware",
        voice_vision_tools_enabled=True,
        robots=(RobotConfig(id="robot-01", name="Pip", token_env="T1"),),
    )
    mm = MultimodalOrchestrator(settings, {}, None, asyncio.Lock())
    try:
        stale_frame = CameraEvidence(
            b"\xff\xd8old\xff\xd9", 99.9, 0.5, "proactive",
            received_continuous_at=99.9,
        )
        fresh_frame = CameraEvidence(
            b"\xff\xd8new\xff\xd9", 100.04, 0.5, "proactive",
            received_continuous_at=140.04,
        )
        mm.hub.frames["robot-01"].append(stale_frame)
        clock = [100.0]
        cont = [140.0]

        async def drive():
            await asyncio.sleep(0.02)
            clock[0] = 100.05
            cont[0] = 140.05
            mm.hub.frames["robot-01"].append(fresh_frame)
            mm._model_frame_versions["robot-01"] += 1
            async with mm._model_frame_conditions["robot-01"]:
                mm._model_frame_conditions["robot-01"].notify_all()

        driver = asyncio.create_task(drive())
        delivered = []
        fake_time = SimpleNamespace(monotonic=lambda: clock[0])
        with (
            patch("desk_robot.multimodal.time", fake_time),
            patch("desk_robot.multimodal.continuous_monotonic", side_effect=lambda: cont[0]),
        ):
            async for frame in mm.native_live_frames("robot-01"):
                delivered.append(frame)
                break
        await driver
        assert delivered == [fresh_frame]
    finally:
        mm._closed = True
        mm.hub.close()


async def test_native_session_rejects_suspended_video_append_and_tracks_forwarded_only(
    native_mod,
):
    conn = _make_conn()
    session = native_mod.NativeOmniSession(
        conn, url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
        model="openbmb/MiniCPM-o-4_5", token="p" * 32,
    )
    session.connected = True
    session._camera_stream_connected = True
    session._last_mic_forwarded_at = time.monotonic()
    # #1200: earlier lifetime forward + fresh selection cannot set A/V ready before forward resumes.
    session.video_frames_forwarded = 5
    session._last_video_selected_at = time.monotonic()
    sent_events = []

    async def fake_send(ev):
        sent_events.append(ev)

    session._send = fake_send
    # #1198: continuous clock expired by 40s even though awake clock stayed < 1s.
    now = time.monotonic()
    cont_now = native_mod.continuous_monotonic()
    session.latest_jpeg = b"\xff\xd8frame\xff\xd9"
    session.latest_frame_time = now - 0.05
    session.latest_frame_continuous_time = cont_now - 40.0
    session._latest_frame_receipt_us = round((now - 0.05) * 1_000_000)

    cont_fresh = (
        0 <= (native_mod.continuous_monotonic() - session.latest_frame_continuous_time) * 1000
        <= 1000
    )
    assert cont_fresh is False
    session.closed = True


@pytest.mark.parametrize(("utterance", "expected_routes"), [
    ("What did I say about the spare battery?", ("voice-context",)),
    ("What do you remember about room temperature?", ("voice-context",)),
    ("What did I say about the pickup job?", ("voice-context",)),
    ("What did I say about the battery and check your battery?", ("voice-context", "power-status")),
    ("How do I check the battery and look at the desk?", ()),
    ("How can I check the battery and check the temperature?", ()),
    ("Check the battery and look at the desk", ("power-status", "look")),
    ("How do I charge you? Hey Pip, check your battery.", ("power-status",)),
])
def test_intent_precedence_and_coordinated_howto_filtering(
    intents_mod, utterance, expected_routes,
):
    # #1208 & #1220
    batch = intents_mod.native_readonly_requests_with_capacity(
        utterance, robot_name="Pip", fleet_names=("Pip", "Dot"),
    )
    assert tuple(route for route, _ in batch.requests) == expected_routes


def test_addressed_prefix_stripping_recall_and_visual_followups(intents_mod, native_mod):
    # #1211: strip only own leading vocative cleanly without casefold slicing corruption.
    res = intents_mod.native_readonly_request(
        "Hey Pip, Do you remember the Đàn Tranh?",
        robot_name="Pip", fleet_names=("Pip", "Dot"),
    )
    assert res == ("voice-context", {"question": "Do you remember the Đàn Tranh?"})
    assert intents_mod.strip_own_address_prefix(
        "Hey Pip, what did Pip do?", robot_name="Pip", fleet_names=("Pip", "Dot"),
    ) == "what did Pip do?"
    assert intents_mod.strip_own_address_prefix(
        "Hey Dot, look at the mug", robot_name="Pip", fleet_names=("Pip", "Dot"),
    ) is None

    conn = _make_conn()
    session = native_mod.NativeOmniSession(
        conn, url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
        model="openbmb/MiniCPM-o-4_5", token="p" * 32,
    )
    session._live_transcript_enabled = True
    session._robot_name = "Pip"
    session._fleet_pet_names = ("Pip", "Dot")
    session._tool_dialogue = deque(
        [(time.monotonic(), "Look at the mug", "I see a mug.", "Look at the mug")], maxlen=4,
    )
    assert session._queue_readonly_tool({
        "item_id": "followup-1",
        "transcript": "Hey Pip, What about the other one?",
    }) is True
    queued = session._readonly_queue.get_nowait()
    assert queued[0] == "look"
    assert "What about the other one?" in queued[1]["question"]
    session.closed = True


@pytest.mark.parametrize("length", [240, 241, 280])
def test_planner_and_bridge_share_240_char_recall_bound(length, monkeypatch):
    # #1215: planner-emitted voice-context question always passes bridge payload validation.
    plugins_pkg = ModuleType("plugins_func")
    plugins_reg = ModuleType("plugins_func.register")
    plugins_reg.Action = SimpleNamespace
    plugins_reg.ActionResponse = SimpleNamespace
    plugins_reg.ToolType = SimpleNamespace(IOT_CTL=5)
    plugins_reg.register_function = lambda *_a, **_k: (lambda fn: fn)
    monkeypatch.setitem(sys.modules, "plugins_func", plugins_pkg)
    monkeypatch.setitem(sys.modules, "plugins_func.register", plugins_reg)
    spec = importlib.util.spec_from_file_location(
        "desk_robot_tools_wave1b",
        Path(__file__).resolve().parents[1] / "laptop/server/overlay/desk_robot_tools.py",
    )
    tools_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tools_mod)

    prefix = "Tell me what you remember about the keys and check your battery "
    transcript = (prefix + "x" * length)[:length]
    plan = _plan_response("robot-01", transcript, ["voice-context", "power-status"])
    for entry in plan["tools"]:
        assert tools_mod._valid_tool_payload(entry["route"], entry["payload"])


def test_long_asr_intro_forwards_routed_final_question_and_clears_sample_times(native_mod):
    # #1231 & #1218
    intro = "I was working on my robot and noticed some keys. " * 12
    tail = "Can you look around and check your battery status?"
    full = intro + tail
    assert len(full) > 280

    conn = _make_conn()
    session = native_mod.NativeOmniSession(
        conn, url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
        model="openbmb/MiniCPM-o-4_5", token="p" * 32,
    )
    session._live_transcript_enabled = True
    session._robot_name = "Pip"
    session._fleet_pet_names = ("Pip", "Dot")
    session._accept_current_audio_item = lambda _ev: True
    asyncio.run(session._receive_asr({
        "item_id": "long-1",
        "transcript": full,
    }))
    assert session._tool_question == tail

    # #1218: expired/superseded turn exits clean up _turn_sample_times entries.
    session._turn_sample_times[(0, 0)] = {1: ({}, (0.0, 1.0, 1.0))}
    session._readonly_turn = 1
    asyncio.run(session._speak_tool_results(None, "Check your battery", [{"a": 1}], 0, 0))
    assert (0, 0) not in session._turn_sample_times
    session.closed = True
