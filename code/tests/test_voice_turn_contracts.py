"""Consolidated voice turn contract tests."""

import json
import time
from types import SimpleNamespace

import pytest
from desk_robot.api_memory_routes import register_voice_context_route
from desk_robot.conversation import KokoroHeadSpeaker
from desk_robot.conversation_consent import GroupContextConsent
from desk_robot.live_turns import LiveTurns
from desk_robot.multimodal import CameraFrameHub
from desk_robot.room_station import RoomObservation
from desk_robot.streamed_ollama import ollama_speech_segments
from fastapi import FastAPI
from fastapi.testclient import TestClient

# --- Merged from test_group_asr_consent_boundary.py ---

def test_new_turn_for_one_robot_preserves_other_robots_current_context():
    settings = SimpleNamespace(
        mode="hardware", fleet_text_sharing_enabled=True,
        fleet_sharing_consent_generation=0, voice_memory_tools_enabled=False,
        voice_vision_tools_enabled=True, camera_consent_generation=0,
        camera_consent_started_at=10.0,
    )
    generations = {"robot-01": 1, "robot-02": 7}
    fence = GroupContextConsent.capture(
        settings, has_multimodal=True, voice_generations_fn=lambda: generations,
    )
    entries = [
        {"channel": "human_transcript", "robot_id": robot_id,
         "voice_turn_generation": generation, "source_at": 11.0}
        for robot_id, generation in generations.items()
    ]
    assert fence.filter_live_transcripts(entries, now=12.0) == entries
    generations["robot-02"] += 1
    assert fence.filter_live_transcripts(entries, now=12.1) == entries[:1]


@pytest.mark.parametrize("regrant", [False, True])
def test_group_asr_snapshot_revoked_before_brain_context(regrant):
    settings = SimpleNamespace(
        mode="hardware", fleet_text_sharing_enabled=True,
        fleet_sharing_consent_generation=0, voice_memory_tools_enabled=False,
        voice_vision_tools_enabled=True, camera_consent_generation=0,
        camera_consent_started_at=10.0,
    )
    fence = GroupContextConsent.capture(settings, has_multimodal=True)
    old = {"channel": "human_transcript", "source_at": 11.0, "content": "old"}
    fault = {"channel": "sensor", "source": "wroom_event"}
    assert fence.filter_live_transcripts([old, fault], now=12.0) == [old, fault]
    settings.voice_vision_tools_enabled = False
    settings.camera_consent_generation += 1
    assert fence.revoked(private_memory_current=True)
    if regrant:
        settings.voice_vision_tools_enabled = True
        settings.camera_consent_started_at = 13.0
    assert fence.revoked(private_memory_current=True)
    # Even a new group session must not admit the previous grant's queued ASR.
    fresh_fence = GroupContextConsent.capture(settings, has_multimodal=True)
    fresh = {"channel": "human_transcript", "source_at": 14.0, "content": "fresh"}
    assert fresh_fence.filter_live_transcripts([old, fault, fresh], now=15.0) == (
        [fault, fresh] if regrant else [fault]
    )


# --- Merged from test_group_relay_grant.py ---

@pytest.mark.parametrize("revoked", ["sharing", "camera"])
@pytest.mark.parametrize("regrant", [False, True])
def test_group_asr_cannot_borrow_replacement_grant(revoked, regrant):
    settings = SimpleNamespace(
        mode="hardware", fleet_text_sharing_enabled=True,
        fleet_sharing_consent_generation=0, voice_memory_tools_enabled=False,
        voice_vision_tools_enabled=True, camera_consent_generation=0,
        camera_consent_started_at=10.0,
    )
    fence = GroupContextConsent.capture(settings, has_multimodal=True)
    speech = {"channel": "human_transcript", "source_at": 14.0, "content": "private"}
    fault = {"channel": "sensor", "source": "wroom_event"}
    assert fence.filter_live_transcripts([speech, fault], now=15.0) == [speech, fault]
    if revoked == "sharing":
        settings.fleet_text_sharing_enabled = regrant
        settings.fleet_sharing_consent_generation += 1
    else:
        settings.voice_vision_tools_enabled = regrant
        settings.camera_consent_generation += 1
        settings.camera_consent_started_at = 13.0
    assert fence.filter_live_transcripts([speech, fault], now=15.0) == [fault]
    fresh = GroupContextConsent.capture(settings, has_multimodal=True)
    assert fresh.filter_live_transcripts([speech, fault], now=15.0) == (
        [speech, fault] if regrant else [fault]
    )


# --- Merged from test_kokoro_pre_synthesis_gate.py ---

@pytest.mark.asyncio
async def test_revoked_permission_never_starts_kokoro_or_bridge(settings):
    robot = settings.robots[0]
    calls = []

    class Client:
        async def post(self, *args, **kwargs):
            calls.append(("kokoro", args, kwargs))
            raise AssertionError("Revoked speech reached Kokoro")

    speaker = KokoroHeadSpeaker(settings, Client())

    async def unexpected_bridge(*args, **kwargs):
        calls.append(("bridge", args, kwargs))
        raise AssertionError("Revoked speech reached Xiaozhi")

    speaker._bridge = unexpected_bridge
    owned = speaker._lease_context.set("owned-test-lease")
    try:
        with pytest.raises(RuntimeError, match="revoked before synthesis"):
            await speaker.say(
                robot, "A private sentence from a revoked turn",
                permission_check=lambda: False,
            )
    finally:
        speaker._lease_context.reset(owned)

    assert calls == []


@pytest.mark.asyncio
async def test_current_permission_preserves_normal_synthesis_and_send(settings):
    robot = settings.robots[0]
    robot.device_id = "device-test"
    calls = []

    class Client:
        async def post(self, *args, **kwargs):
            calls.append(("kokoro", args, kwargs))
            return SimpleNamespace(
                content=b"RIFFtest",
                raise_for_status=lambda: None,
            )

    speaker = KokoroHeadSpeaker(settings, Client())

    async def bridge(route, payload):
        calls.append(("bridge", route, payload))
        return {
            "device_id": robot.device_id,
            "transmitted": True,
            "physical_playback_verified": False,
        }

    speaker._bridge = bridge
    owned = speaker._lease_context.set("owned-test-lease")
    try:
        await speaker.say(
            robot, "A permitted sentence", permission_check=lambda: True,
        )
    finally:
        speaker._lease_context.reset(owned)

    assert [call[0] for call in calls] == ["kokoro", "bridge"]
    assert calls[1][1] == "/speak"
    assert calls[1][2]["lease_id"] == "owned-test-lease"


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["synthesis", "transmission"])
async def test_permission_revoked_at_async_boundary_rejects_stale_speech(settings, phase):
    robot = settings.robots[0]
    robot.device_id = "device-test"
    allowed = True
    calls = []

    class Client:
        async def post(self, *args, **kwargs):
            nonlocal allowed
            calls.append("kokoro")
            if phase == "synthesis":
                allowed = False
            return SimpleNamespace(content=b"RIFFtest", raise_for_status=lambda: None)

    speaker = KokoroHeadSpeaker(settings, Client())

    async def bridge(route, payload):
        nonlocal allowed
        calls.append(route)
        assert phase == "transmission", "Revoked WAV reached the speech bridge"
        allowed = False
        return {
            "device_id": robot.device_id,
            "transmitted": True,
            "physical_playback_verified": False,
        }

    speaker._bridge = bridge
    owned = speaker._lease_context.set("owned-test-lease")
    try:
        with pytest.raises(RuntimeError, match=f"revoked during {phase}"):
            await speaker.say(robot, "Stale reply", permission_check=lambda: allowed)
    finally:
        speaker._lease_context.reset(owned)

    assert calls == (["kokoro"] if phase == "synthesis" else ["kokoro", "/speak"])


# --- Merged from test_live_turns_completion_contract.py ---

@pytest.mark.parametrize("invalid", [True, None, "2", 2.0, 1, 3])
def test_observation_completion_rejects_noncurrent_or_coerced_epoch(invalid):
    turns = LiveTurns(heartbeat_interval=1)
    turns.set_connected(True)
    turns.enable_proactivity(now=0)
    turns.offer_frame(b"jpeg", captured_at=1, now=1, connection_epoch=turns.connection_epoch)
    request = turns.poll_observation(now=1)
    assert request is not None
    assert request.epoch == 2
    assert not turns.finish_observation(invalid)
    assert turns.finish_observation(request.epoch)
    assert not turns.finish_observation(request.epoch)


def test_finished_generation_and_drained_host_queue_do_not_release_playback_owner():
    """Product definition, Yield: stay busy until adapter reports playback complete."""
    turns = LiveTurns(heartbeat_interval=1)
    turns.set_connected(True)
    turns.enable_proactivity(now=0)
    assert turns.offer_frame(
        b"first", captured_at=1, now=1, connection_epoch=turns.connection_epoch,
    )
    request = turns.poll_observation(now=1)
    assert request is not None
    assert turns.set_busy(request.epoch, model=True)
    assert turns.queue_audio(request.epoch, b"\x01\x00")
    assert turns.finish_observation(request.epoch)
    chunk = turns.pop_audio()
    assert chunk is not None and chunk.epoch == request.epoch
    assert turns.queued_audio_bytes == 0

    assert turns.offer_frame(b"next", captured_at=2, now=2, connection_epoch=turns.connection_epoch)
    assert turns.poll_observation(now=2) is None
    assert not turns.set_busy(request.epoch - 1, model=False)
    assert turns.poll_observation(now=2) is None

    # This represents the adapter's completion signal, not physical playback proof.
    assert turns.set_busy(request.epoch, model=False)
    following = turns.poll_observation(now=2)
    assert following is not None and following.epoch > request.epoch
    assert following.jpeg == b"next"


# --- Merged from test_live_turns_stale_capture.py ---

@pytest.mark.parametrize("clock", [float("nan"), float("inf"), 10**400, None])
@pytest.mark.parametrize("field", ["captured_at", "now"])
def test_retired_camera_rejects_invalid_clock_before_payload_validation(clock, field):
    value = LiveTurns()
    value.set_connected(True)
    retired = value.connection_epoch
    value.set_connected(False)
    value.set_connected(True)
    current = value.connection_epoch
    assert value.offer_frame(b"current", captured_at=2, now=2, connection_epoch=current)
    times = {"captured_at": 2, "now": 2}
    times[field] = clock
    assert not value.offer_frame(b"", connection_epoch=retired, **times)
    with pytest.raises(ValueError, match="finite monotonic"):
        value.offer_frame(b"", connection_epoch=current, **times)
    assert value.take_video_frame(now=2).jpeg == b"current"


# --- Merged from test_ollama_scheduling_boundary.py ---

async def _lines(packet):
    yield json.dumps(packet)


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["scheduling", "functionResponseScheduling",
                                   "function_response_scheduling"])
@pytest.mark.parametrize("value", ["SILENT", "INTERRUPT", "WHEN_IDLE", None])
@pytest.mark.parametrize("nested", [False, True])
async def test_foreign_scheduling_is_not_speech_authority(field, value, nested):
    packet = {"message": {"role": "assistant", "content": "Do not speak. "}, "done": True}
    (packet["message"] if nested else packet)[field] = value
    stream = ollama_speech_segments(_lines(packet))
    with pytest.raises(RuntimeError, match="scheduling"):
        await anext(stream)


@pytest.mark.asyncio
async def test_thinking_metadata_remains_private():
    packet = {"message": {"role": "assistant", "thinking": "Private reasoning",
                          "content": "Hello."}, "done": True}
    assert [s async for s in ollama_speech_segments(_lines(packet))] == ["Hello."]


# --- Merged from test_social_consent.py ---

@pytest.mark.parametrize(("sharing", "social", "callback", "allowed"), [
    (False, False, True, False),
    (False, True, True, False),
    (True, False, True, False),
    (True, True, False, False),
    (True, True, True, True),
])
def test_hardware_social_admission(sharing, social, callback, allowed):
    settings = SimpleNamespace(
        mode="hardware", fleet_text_sharing_enabled=sharing,
        fleet_social_autonomy_enabled=social, fleet_sharing_consent_generation=0,
        voice_memory_tools_enabled=False, voice_vision_tools_enabled=False,
    )
    fence = GroupContextConsent.capture(settings, has_multimodal=False)
    assert fence.allows_autonomous_social(has_permission_check=callback) is allowed
    settings.fleet_text_sharing_enabled = True
    settings.fleet_social_autonomy_enabled = True
    settings.fleet_sharing_consent_generation += 1
    assert not fence.allows_autonomous_social(has_permission_check=True)


# --- Merged from test_streamed_ollama_unicode.py ---

async def _frames(*texts):
    for index, text in enumerate(texts):
        yield json.dumps({
            "message": {"role": "assistant", "content": text},
            "done": index == len(texts) - 1,
        })


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["\ud800", "\udfff"])
async def test_invalid_unicode_frame_cannot_emit_even_a_valid_prefix(invalid):
    stream = ollama_speech_segments(_frames("A good sentence. " + invalid))
    with pytest.raises(RuntimeError, match="UTF-8"):
        await anext(stream)


@pytest.mark.asyncio
async def test_invalid_later_frame_does_not_promote_partial_turn():
    stream = ollama_speech_segments(_frames("Already sent. ", "\ud800"))
    assert await anext(stream) == "Already sent."
    with pytest.raises(RuntimeError, match="UTF-8"):
        await anext(stream)


@pytest.mark.asyncio
async def test_valid_non_ascii_and_supplementary_unicode_remain_speakable():
    assert [s async for s in ollama_speech_segments(_frames("Chào bạn 😀."))] == [
        "Chào bạn 😀."
    ]


# --- Merged from test_voice_context_room_grant.py ---

@pytest.mark.parametrize(
    "change",
    (
        None,
        "revoke_during_recent",
        "revoke_during_search",
        "revoke_during_core",
        "grant_during_recent",
    ),
)
def test_voice_context_room_grant_is_fenced_across_sqlite(settings, change):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    settings.room_station_context_enabled = change != "grant_during_recent"
    initial_generation = settings.room_station_consent_generation

    hub = CameraFrameHub(["robot-01"])
    hub.remember_room(RoomObservation(
        seq=1,
        at_ms=100,
        received_at=time.monotonic(),
        readings={},
        summary="ROOM PRIVATE: old USB observation",
    ))

    def maybe_change(stage):
        if change == f"revoke_during_{stage}":
            settings.room_station_context_enabled = False
            settings.room_station_context_enabled = True
        elif change == f"grant_during_{stage}":
            settings.room_station_context_enabled = True

    class Memory:
        def recent(self, robot_id, *, limit, own_only=False):
            assert robot_id == "robot-01" and limit == 6
            maybe_change("recent")
            return []

        def search(self, robot_id, query, *, limit, own_only=False):
            assert robot_id == "robot-01" and query == "room" and limit == 6
            maybe_change("search")
            return []

        def core_facts(self, robot_id, *, limit):
            expected_limit = 24 if change == "revoke_during_search" else 8
            assert (robot_id, limit) == ("robot-01", expected_limit)
            maybe_change("core")
            return []

    app = FastAPI()
    app.state.runtime = SimpleNamespace(
        memory=Memory(),
        multimodal=SimpleNamespace(hub=hub),
        conversation=SimpleNamespace(
            _private_memory_generation={"robot-01": 0},
        ),
    )
    def reject_unmarked_tool_validation(*args):
        # These five tests use ordinary dashboard access, never a signed
        # Xiaozhi request. Its turn checker must not run for this path.
        raise AssertionError("Unmarked voice-context request cannot be a tool receipt")

    register_voice_context_route(
        app,
        settings,
        authorize=lambda: None,
        requested_tool_context=lambda *args: None,
        remember_tool_context=lambda *args: None,
        current_tool_context=reject_unmarked_tool_validation,
    )
    with TestClient(app) as client:
        response = client.get(
            "/v1/pet/robot-01/voice-context",
            params={"query": "room"} if change == "revoke_during_search" else None,
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["no_new_motion_permission"] is True
    room_entries = [
        item for item in payload["current_interaction_timeline"]
        if item.get("channel") == "room_station"
    ]
    if change is None:
        assert room_entries
        assert "ROOM PRIVATE" in str(room_entries)
    else:
        assert room_entries == []
        assert "ROOM PRIVATE" not in response.text
    expected_revocations = int(bool(change and change.startswith("revoke_")))
    assert (
        settings.room_station_consent_generation
        == initial_generation + expected_revocations
    )
