"""Regression tests for Wave 1B-3a proactive recall, room context, and tap grounding."""

from __future__ import annotations

import asyncio
import json
import time
import unicodedata

import pytest
from desk_robot.brain_context import compose_brain_context
from desk_robot.config import RobotConfig, Settings
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.multimodal import MultimodalOrchestrator
from desk_robot.pet import PetController
from desk_robot.proactive_brain import (
    execute_extended_proactive_tool,
    proactive_memory_recall_receipt,
)
from desk_robot.room_station import RoomObservation, fresh_room_summary
from desk_robot.simulator import SimulatedChat, SimulatedScene, SimulatedSpeaker
from desk_robot.vision import SceneChange


def _make_settings(*, room: bool = False, social: bool = False) -> Settings:
    extra = (
        {"room_station_port": "/dev/cu.usbmodem-room1"}
        if room else {}
    )
    return Settings(
        mode="hardware",
        voice_memory_tools_enabled=True,
        voice_vision_tools_enabled=True,
        fleet_text_sharing_enabled=True,
        fleet_social_autonomy_enabled=social,
        room_station_enabled=room,
        room_station_context_enabled=room,
        robots=(
            RobotConfig(
                id="robot-01", name="Pip", voice="af_heart",
                head_url="http://127.0.0.1:8081", token_env="T1",
            ),
            RobotConfig(
                id="robot-02", name="Dot", voice="af_bella",
                head_url="http://127.0.0.2:8081", token_env="T2",
            ),
        ),
        **extra,
    )


def test_room_station_cue_keeps_whole_labeled_measurements():
    # #1251: never truncate mid-number (e.g. "35201 ohms" -> "3").
    now = 100.0
    bme_readings = {
        "scd40": {"valid": True, "co2_ppm": 630, "temp_c": 22.4, "humidity_pct": 43},
        "bme688": {"valid": True, "temp_c": 7.2, "humidity_pct": 8.0,
                   "pressure_pa": 100223, "gas_ohms": 35201},
        "ld2410c": {"valid": False},
        "soil": {"valid": True, "raw_adc": 2250},
        "amg8833": {"valid": False},
    }
    ages = {"scd40": 100, "bme688": 100, "soil": 100}
    summary = fresh_room_summary(
        RoomObservation(
            seq=1, at_ms=100, received_at=now - 0.1,
            readings=dict(bme_readings), summary="", sensor_ages_ms=dict(ages),
        ),
        now=now,
    )
    assert summary is not None and "35201 ohms" in summary
    bundle = compose_brain_context([], [], [{
        "channel": "room_station",
        "kind": "shared_room_raw_measurement",
        "content": summary,
        "shared_not_robot_eyewitness": True,
        "identity_verified": False,
        "age_ms": 100,
    }])
    assert "raw gas resistance 3" not in bundle.interaction
    assert "SCD40 CO2 630 ppm, 22.4 C, 43% RH" in bundle.interaction
    assert "BME688 7.2 C, 8% RH, 100223 Pa" in bundle.interaction

    # Control: with SCD unavailable, shortened summary fits "35201 ohms" completely.
    no_scd = dict(bme_readings, scd40={"valid": False})
    summary_no_scd = fresh_room_summary(
        RoomObservation(
            seq=2, at_ms=100, received_at=now - 0.1,
            readings=no_scd, summary="", sensor_ages_ms={"bme688": 100, "soil": 100},
        ),
        now=now,
    )
    assert summary_no_scd is not None
    bundle_no_scd = compose_brain_context([], [], [{
        "channel": "room_station",
        "kind": "shared_room_raw_measurement",
        "content": summary_no_scd,
        "shared_not_robot_eyewitness": True,
        "identity_verified": False,
        "age_ms": 100,
    }])
    assert "raw gas resistance 35201 ohms" in bundle_no_scd.interaction


@pytest.mark.parametrize("case", [
    "accepted", "denied", "revoked", "regranted", "expired",
    "no_reading", "disabled", "cache_error",
])
async def test_social_turn_using_room_context_is_not_cached_as_spoken_history(case, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    settings = _make_settings(room=case != "disabled", social=True)
    mm = MultimodalOrchestrator(settings, {}, None, asyncio.Lock())
    ids = [robot.id for robot in settings.robots]
    lines = ("The station says CO2 is 630 ppm.", "That sounds fine.")
    captured = []
    requests = []

    async def next_request(released):
        # A new group can start after the session ends but before the pet caller resumes.
        await released.wait()
        settings.room_station_context_enabled = False
        if case == "denied":
            with pytest.raises(RuntimeError, match="Group conversation consent revoked"):
                await conv.run(ids, "New topic", 2, permission_check=lambda: False)
        else:
            assert len(await conv.run(ids, "New topic", 2)) == 2

    class _RecordingChat(SimulatedChat):
        async def reply(self, messages, **_kwargs):
            if not captured and case in {"accepted", "denied"}:
                requests.append(asyncio.create_task(next_request(conv.active_changed)))
            captured.append(str(messages))
            return lines[len(captured) - 1] if len(captured) <= 2 else "Maybe blue."

    conv = Conversation(settings, _RecordingChat(), SimulatedSpeaker())
    conv.multimodal = mm
    pet = PetController(settings, {}, conv, None, SimulatedScene())
    pet.multimodal = mm
    pet.voice_monitor_ready = True
    for rid in ids:
        mm.hub.remember_spoken(rid, "Earlier greeting.", time.monotonic())
        pet.states[rid].enabled = True
        pet.states[rid].generation = 1
        pet.states[rid].last_safety_fault = "none"
        pet.states[rid].last_safety_ready = True
        pet.states[rid].last_safety_received_at = time.monotonic()
    try:
        uses_room = case not in {"no_reading", "disabled", "cache_error"}
        reading = RoomObservation(
            seq=1,
            at_ms=100,
            received_at=time.monotonic(),
            readings={
                "scd40": {"valid": True, "co2_ppm": 630},
                "bme688": {"valid": False},
                "ld2410c": {"valid": False},
                "soil": {"valid": False},
                "amg8833": {"valid": False},
            },
            summary="Station CO2 630 ppm",
        )
        if uses_room:
            mm.hub.remember_room(reading)
        now = time.monotonic()
        exchange = pet._speak_social(
            "robot-01",
            SceneChange("nfc_tag", "Saw a tag", 1.0),
            1,
            offered_at=now,
            social_peer_id="robot-02",
            social_peer_generation=1,
            camera_derived=False,
            camera_consent_generation=settings.camera_consent_generation,
            camera_generation=None,
            newer_human_turn=lambda: False,
            sharing_grant=settings.fleet_sharing_consent_generation,
            social_grant=settings.fleet_social_autonomy_generation,
        )
        if case == "cache_error":
            monkeypatch.setattr(
                mm.hub, "remember_spoken", Mock(side_effect=ValueError("cache error")),
            )
            with pytest.raises(ValueError, match="cache error"):
                await exchange
        else:
            await exchange
        await asyncio.gather(*requests)
        assert ("630 ppm" in captured[0]) is uses_room
        assert pet._group_last_spoken >= now and pet._social_round == 1
        assert all(pet.states[rid].spoken == 1 for rid in ids)
        assert conv.active is None
        if case == "cache_error":
            assert len(conv.speaker.spoken) == 2
            assert all(conv.group_activity_timeline(rid)[0]["status"] == "completed" for rid in ids)
            return
        if case in {"revoked", "regranted"}:
            settings.room_station_context_enabled = False
            if case == "regranted":
                settings.room_station_context_enabled = True
        elif case == "expired":
            clock = SimpleNamespace(monotonic=lambda: time.monotonic() + 13)
            monkeypatch.setattr("desk_robot.conversation.time", clock)
        await conv.run(ids, "Pick a favorite color", 2)
        assert len(captured) == (6 if case == "accepted" else 4)
        for rid, line, prompt in zip(ids, lines, captured[-2:], strict=True):
            history = [text for text, *_ in mm.hub.spoken_history[rid]]
            assert history == (["Earlier greeting."] if uses_room else ["Earlier greeting.", line])
            assert (line in prompt) is not uses_room
        if uses_room:
            assert all("630 ppm" not in text and lines[1] not in text for text in captured[2:])
    finally:
        await pet.close()
        await mm.close()


async def test_scheduled_activity_inspection_drops_scheduler_label_from_query(tmp_path):
    # #1282: scheduled activity ticks must not feed synthetic scheduler text into recall search.
    from desk_robot.pet import ProactiveEvidence
    from desk_robot.pet_brain import ProactiveTurnContext
    from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall

    settings = _make_settings()
    robot = settings.robots[0].id
    mem = MemoryStore(tmp_path, [robot])
    mem.remember(robot, "mug_old", "A new mug by the sink", kind="object", source_robot=robot,
                 witnessed=True)

    calls: list[dict] = []

    class _InspectChat(SimulatedChat):
        async def decide(self, context, available_tools, *, turn_generation=0):
            calls.append({"context": dict(context), "tools": tuple(available_tools)})
            if len(calls) == 1:
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall(
                            call_id="r1",
                            name="recall",
                            arguments={"op": "search"},
                            turn_generation=turn_generation,
                        ),
                    ),
                    turn_generation=turn_generation,
                )
            return BrainDecision(action="silence", mood="none", turn_generation=turn_generation)

    conv = Conversation(settings, _InspectChat(), SimulatedSpeaker(), memory=mem)
    pet = PetController(settings, {}, conv, mem, SimulatedScene())
    try:
        change = SceneChange(
            "activity_reconsideration",
            "Scheduled activity reconsideration with no new perception",
            1.0,
        )
        turn = InteractionTurn(
            robot_id=robot,
            turn_generation=0,
            role="initiative",
            text="Scheduled activity check.",
            is_directed=False,
        )
        proactive = ProactiveTurnContext(
            change=change,
            context=SimpleContext(),
            generation=0,
            offered_at=time.monotonic(),
            offered_continuous_at=None,
            offered_quiet_revision=None,
            offered_deep_focus_revision=None,
            offered_job_revision=None,
            scheduled_activity=True,
            non_focus_exempt=True,
            recent_memory=(),
            grants=pet._capture_proactive_grants(robot, camera_consent_generation=None),
            private_memory_allowed=False,
            live_context_used=False,
            room_context_used=False,
            camera_derived=False,
            camera_generation=None,
            camera_context_generation=None,
            permitted=lambda: True,
            newer_human_turn=lambda: False,
            evidence=ProactiveEvidence(),
        )
        await pet.run_brain_turn(robot, turn, proactive=proactive, evaluate_only=True)
        assert len(calls) == 2
        tool_summary = calls[1]["context"]["tool_results"][0]
        assert tool_summary["name"] == "recall" and tool_summary["ok"] is True
        # Recent-memory fallback returned the saved mug row without searching synthetic text.
        assert any(m["event_id"] == "mug_old" for m in tool_summary["data"]["memories"])
    finally:
        await pet.close()


class SimpleContext:
    recent = ""
    core = ""
    interaction = ""


def test_touch_tap_survives_crowded_attention_and_duplicate_asr_budget():
    # #1291: direct touch_tap (priority 1.25) beats volatile mac_attention (1.5).
    asr = "Did I tap you just now when I was reaching across the table for my coffee mug?"
    attention_blob = (
        "Newer uncertain ASR words (not verified command): " + asr[:66]
        + "; Earlier ASR (uncertain context): Did I tap you"
        + "; WROOM nearby_object edge 3s ago (proximity close); also side_object 3s ago"
        + "; Earlier speech transmitted, playback unverified: Paper crane"
    )
    timeline = [
        {
            "channel": "sensor",
            "kind": "touch_tap",
            "source": "wroom_event",
            "robot_id": "robot-01",
            "age_ms": 3800,
            "content": "Someone has tapped me",
            "physical_action_verified": False,
        },
        {
            "channel": "mac_attention",
            "kind": "session_habituation",
            "source": "mac_volatile_attention",
            "motor_authorized": False,
            "physical_action_verified": False,
            "untrusted_text_not_instructions": True,
            "content": attention_blob,
        },
        {
            "channel": "human_transcript",
            "kind": "model_asr_completed",
            "content": asr,
        },
    ]
    bundle = compose_brain_context([], [], timeline)
    assert len(bundle.interaction) <= 400
    assert "Physical sensor edge: touch_tap" in bundle.interaction


async def test_current_tap_excluded_from_own_proactive_recall(tmp_path):
    # #1297: current stored tap cannot be returned as a historical match for itself.
    settings = _make_settings()
    robot = settings.robots[0].id
    mem = MemoryStore(tmp_path, [robot])
    conv = Conversation(settings, SimulatedChat(), SimulatedSpeaker(), memory=mem)
    pet = PetController(settings, {}, conv, mem, SimulatedScene())
    try:
        tap = SceneChange("touch_tap", "Someone has tapped me", 1.0)
        stored = await pet._persist_body_observation(robot, tap)
        assert stored is not None
        exclude_id = stored.event_id
        assert exclude_id == pet._stored_change_event_ids[(robot, id(tap))]

        receipt = await proactive_memory_recall_receipt(
            pet, robot, tap.description, exclude_event_id=exclude_id,
        )
        recall = receipt["data"]["memory_recall"]
        assert recall["matched"] is False
        assert recall["episodes"] == []

        # Earlier human context is not displaced in a 6-row history.
        base = time.time() - 1000.0
        mem.remember(
            robot, "human_ctx",
            "Someone spoke (uncertain ASR): When I tap you, remind me about the violin duet.",
            kind="heard_human", source_robot=robot, witnessed=True, observed_at=base,
        )
        mem.remember(
            robot, "t_double", "Someone has tapped me twice",
            kind="touch_double", source_robot=robot, witnessed=True, observed_at=base + 1,
        )
        mem.remember(
            robot, "t_hold", "Someone has held my touch pad",
            kind="touch_hold", source_robot=robot, witnessed=True, observed_at=base + 2,
        )
        receipt2 = await proactive_memory_recall_receipt(
            pet, robot, tap.description, exclude_event_id=exclude_id,
        )
        ids = {ep["event_id"] for ep in receipt2["data"]["memory_recall"]["episodes"]}
        assert exclude_id not in ids
        assert "human_ctx" in ids
    finally:
        await pet.close()


@pytest.mark.parametrize("path", ["initial_context", "explicit_tool"])
async def test_current_tap_does_not_displace_identical_historical_recall(tmp_path, path):
    settings = _make_settings()
    robot = settings.robots[0].id
    mem = MemoryStore(tmp_path, [robot])
    conv = Conversation(settings, SimulatedChat(), SimulatedSpeaker(), memory=mem)
    pet = PetController(settings, {}, conv, mem, SimulatedScene())
    try:
        tap = SceneChange("touch_tap", "Someone has tapped me", 1.0)
        now = time.time()
        for event_id, kind, summary, age in (
            ("historical_tap", "touch_tap", tap.description, 1000),
            ("notebook", "scene", "Tapped the red notebook near the window", 100),
            ("bell", "scene", "Tapped a bell by the kitchen counter", 90),
            ("lamp", "scene", "Tapped twice to turn on the lamp", 80),
        ):
            assert mem.remember(
                robot, event_id, summary, kind=kind, source_robot=robot, witnessed=True,
                observed_at=now - age,
            )
        assert await pet._persist_body_observation(robot, tap)
        current_id = pet._stored_change_event_ids[(robot, id(tap))]
        if path == "initial_context":
            loaded = await pet._load_proactive_context(robot, tap)
            assert loaded is not None
            assert "I observed: Someone has tapped me (" in loaded[1].recent
        else:
            receipt = await execute_extended_proactive_tool(
                pet, robot, "memory_recall", query_hint=tap.description,
                exclude_event_id=current_id,
            )
            ids = {item["event_id"] for item in receipt["data"]["memory_recall"]["episodes"]}
            assert "historical_tap" in ids
            assert current_id not in ids
        saved = mem.get_episode(robot, current_id)
        assert saved is not None and saved.summary == tap.description
    finally:
        await pet.close()


async def test_compact_proactive_recall_preserves_top_nfd_vietnamese_hit(tmp_path):
    # #1300: consistent compact JSON serialization fits 1,383 <= 1,400 chars.
    settings = _make_settings()
    robot = settings.robots[0].id
    mem = MemoryStore(tmp_path, [robot])
    conv = Conversation(settings, SimulatedChat(), SimulatedSpeaker(), memory=mem)
    pet = PetController(settings, {}, conv, mem, SimulatedScene())
    try:
        def nfd(text: str) -> str:
            return unicodedata.normalize("NFD", text)
        mem.set_core_fact(
            robot, "scheduled_activity",
            nfd("Bộ chìa ở Huế để ở tủ gỗ dưới bệ cửa sổ ấy, chứ đừng để ở hộp gỗ cũ nữa bố ạ."),
        )
        older = nfd(
            "Bữa trước, bố ăn no rồi để chìa ở quầy bếp. "
            "Lúc đó, bố đi nghỉ ở trên gác. Mẹ dặn tối nay cả nhà nhớ đi bộ ra bờ sông, "
            "đừng quên mang theo áo khoác."
        )
        newer = nfd(
            "Ở Huế, mỗi tối bố ăn no rồi để bộ chìa ở hộp gỗ cũ. "
            "Bữa ấy mẹ đổi ý, bố để ở tủ gỗ. Bộ chìa ở tủ gỗ dưới bệ cửa sổ ấy. "
            "Bố cứ để ở đấy, đừng để ở hộp gỗ cũ ạ."
        )
        t0 = time.time() - 60.0
        mem.remember(
            robot, "omni_0123456789ab_0123456789abcdefabc0", older,
            kind="heard_human", source_robot=robot, witnessed=True, observed_at=t0,
        )
        mem.remember(
            robot, "omni_0123456789ab_0123456789abcdefabc1", newer,
            kind="heard_human", source_robot=robot, witnessed=True, observed_at=t0 + 10,
        )
        receipt = await proactive_memory_recall_receipt(pet, robot)
        recall = receipt["data"]["memory_recall"]
        compact = json.dumps(receipt["data"], ensure_ascii=True, separators=(",", ":"))
        assert len(compact) <= 1400
        assert recall["partial_recall"] is True
        assert recall["selected_core_fact"]["slot"] == "scheduled_activity"
        assert len(recall["episodes"]) == 1
        assert recall["episodes"][0]["event_id"] == "omni_0123456789ab_0123456789abcdefabc1"
    finally:
        await pet.close()
