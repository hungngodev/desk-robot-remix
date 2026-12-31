"""Targeted regression tests for Wave 1B memory, arbiter, and pet initiative fixes."""

import asyncio
import json
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from desk_robot.brain_arbiter import ProactiveBidTracker, backoff_seconds
from desk_robot.brain_context import (
    compose_brain_context,
    memory_provenance_label,
    repeated_spontaneous_line,
)
from desk_robot.config import RobotConfig, Settings
from desk_robot.conversation import Conversation
from desk_robot.memory import CoreFact, MemoryStore, match_curated_fact
from desk_robot.multimodal import CameraFrameHub
from desk_robot.pet import PetController
from desk_robot.proactive_brain import BrainDecision
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.vision import SceneChange
from proactive_prompt_fixture import capture_proactive_prompt


class _StubChat:
    def __init__(self, reply_text: str = "Got it, thank you."):
        self.reply_text = reply_text
        self.prompts: list[object] = []

    async def reply(self, history):
        self.prompts.append(history)
        return self.reply_text

    async def decide(self, context, available_tools, *, turn_generation=0):
        self.prompts.append(context)
        return BrainDecision(
            action="speak",
            text=self.reply_text,
            turn_generation=turn_generation,
        )


class _StubScene:
    async def compare(self, _before, _after):
        return None


def _make_settings(
    tmp_path,
    *,
    num_robots: int = 2,
    sharing: bool = True,
    social: bool = True,
) -> Settings:
    robots = tuple(
        RobotConfig(
            id=f"robot-0{idx + 1}",
            name=f"Pet{idx + 1}",
            token_env=f"DESK_ROBOT_{idx + 1}_TOKEN",
        )
        for idx in range(num_robots)
    )
    return Settings(
        mode="simulation",
        robots=robots,
        memory_dir=tmp_path / "memory",
        fleet_text_sharing_enabled=sharing,
        fleet_social_autonomy_enabled=social,
    )


def _enable_all_pets(pet: PetController, generation: int = 3) -> None:
    pet.set_voice_monitor_ready(True)
    for robot_id, state in pet.states.items():
        state.enabled = True
        state.generation = generation
        state.last_safety_fault = "none"
        state.last_safety_ready = True
        pet.states[robot_id].generation = generation


def test_supersede_and_rollover_retirement_in_memory_store(tmp_path):
    store = MemoryStore(tmp_path / "mem", ["robot-01"])
    base = time.time() - 100
    assert store.remember(
        "robot-01", "ev_green", "Owner prefers green tea in the morning",
        kind="conversation", source_robot="robot-01", witnessed=True, observed_at=base,
    )
    assert store.remember(
        "robot-01", "ev_oolong", "Owner switched to oolong tea",
        kind="conversation", source_robot="robot-01", witnessed=True, observed_at=base + 1,
    )
    assert store.remember(
        "robot-01", "ev_chamomile", "Owner wants chamomile",
        kind="conversation", source_robot="robot-01", witnessed=True, observed_at=base + 2,
    )
    assert store.consolidate_semantic_fact(
        "robot-01", fact_key="tea_v0", predicate="drink_pref", value="green tea",
        source_event_ids=["ev_green"], confidence=0.9, consent_epoch=1, verified_at=base,
    ) is not None
    v1 = store.supersede_semantic_fact(
        "robot-01", old_fact_key="tea_v0", new_fact_key="tea_v1", predicate="drink_pref",
        value="oolong tea", source_event_ids=["ev_oolong"], confidence=0.95,
        consent_epoch=1, verified_at=base + 1,
    )
    assert v1 is not None
    # #1199: stale supersession of tea_v0 must fail cleanly without activating chamomile.
    assert store.supersede_semantic_fact(
        "robot-01", old_fact_key="tea_v0", new_fact_key="tea_v2", predicate="drink_pref",
        value="chamomile", source_event_ids=["ev_chamomile"], confidence=0.95,
        consent_epoch=1, verified_at=base + 2,
    ) is None
    active_keys = {f.fact_key for f in store.active_semantic_facts("robot-01", limit=64)}
    assert "tea_v1" in active_keys
    assert "tea_v2" not in active_keys

    # #1201: filling past 64-row capacity must not resurrect tea_v0 or evict tea_v1.
    for idx in range(63):
        ev_id = f"ev_fill_{idx}"
        assert store.remember(
            "robot-01", ev_id, f"Unrelated item number {idx}",
            kind="key", source_robot="robot-01", witnessed=True, observed_at=base + 3 + idx,
        )
        assert store.consolidate_semantic_fact(
            "robot-01", fact_key=f"fill_{idx}", predicate="note", value=f"val {idx}",
            source_event_ids=[ev_id], confidence=0.8, consent_epoch=1,
            verified_at=base + 3 + idx,
        ) is not None
    assert store.consolidate_semantic_fact(
        "robot-01", fact_key="tea_v0", predicate="drink_pref", value="green tea",
        source_event_ids=["ev_green"], confidence=0.9, consent_epoch=1, verified_at=base + 200,
    ) is None
    after_keys = {f.fact_key for f in store.active_semantic_facts("robot-01", limit=64)}
    assert "tea_v0" not in after_keys
    assert "tea_v1" in after_keys
    assert store.forget_episode("robot-01", "ev_green")
    assert store.consolidate_semantic_fact(
        "robot-01", fact_key="tea_v0", predicate="drink_pref", value="green tea",
        source_event_ids=["ev_green"], confidence=0.9, consent_epoch=1, verified_at=base + 201,
    ) is None


def test_recent_unicode_fts_and_curated_role_matching(tmp_path):
    store = MemoryStore(tmp_path / "mem", ["robot-01"])
    now = time.time()
    # #1221: future-dated row (written before NTP rewind) must not displace valid recent rows.
    assert store.remember(
        "robot-01", "ev_valid", "Saw the silver key on the desk",
        kind="key", source_robot="robot-01", witnessed=True, observed_at=now - 5,
    )
    with patch("desk_robot.memory.time.time", return_value=now + 3600):
        assert store.remember(
            "robot-01", "ev_future", "Clock glitch far in the future",
            kind="key", source_robot="robot-01", witnessed=True, observed_at=now + 3600,
        )
    recent_ids = [item.event_id for item in store.recent("robot-01", limit=1)]
    assert recent_ids == ["ev_valid"]

    # #1226: Unicode sharp-s matches under SQLite FTS5 unicode61.
    assert store.remember(
        "robot-01", "ev_street", "Met near Goethestraße last Friday",
        kind="conversation", source_robot="robot-01", witnessed=True, observed_at=now - 2,
    )
    assert [m.event_id for m in store.search("robot-01", "Goethestraße", limit=3)] == ["ev_street"]

    # #1239: Role-scoped slots do not cross-answer opposite roles.
    pip = CoreFact("robot-01", "robot_name", "Pip", now)
    maya = CoreFact("robot-01", "owner_name", "Maya", now + 1)
    assert match_curated_fact([pip], "Do you remember the owner name?") is None
    assert match_curated_fact([pip], "Do you remember my name?") is None
    assert match_curated_fact([pip], "Do you remember the robot name?") == pip
    assert match_curated_fact([maya], "Do you remember the robot name?") is None
    assert match_curated_fact([pip, maya], "Do you remember my name?") == maya
    assert match_curated_fact([maya, pip], "Do you remember your name?") == pip


def test_operator_edited_utterance_not_treated_as_transmitted_words(tmp_path):
    store = MemoryStore(tmp_path / "mem", ["robot-01"])
    now = time.time()
    assert store.remember(
        "robot-01", "ev_utt", "Do you want a desk check?",
        kind="own_utterance", source_robot="robot-01", witnessed=True, observed_at=now - 60,
    )
    assert store.correct_episode("robot-01", "ev_utt", "Let's read the weather together.")
    recent = store.recent("robot-01", limit=6)
    assert recent[0].operator_edited is True
    assert "Operator-edited" in memory_provenance_label(recent[0])
    ctx = compose_brain_context(recent, [], ())
    assert "I sent for speech (playback unverified)" not in ctx.recent
    assert not repeated_spontaneous_line(
        "Let's read the weather together.", recent, now_wall=time.time(),
    )
    # Unedited own_utterance remains deduplicated normally.
    assert store.remember(
        "robot-01", "ev_unedited", "Time for a quick stretch!",
        kind="own_utterance", source_robot="robot-01", witnessed=True, observed_at=now - 10,
    )
    recent2 = store.recent("robot-01", limit=6)
    assert repeated_spontaneous_line("Time for a quick stretch!", recent2, now_wall=time.time())


async def test_proactive_context_scoping_and_evicted_recall_filtering(tmp_path):
    settings = _make_settings(tmp_path, sharing=False, social=False)
    store = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
    hub = CameraFrameHub([r.id for r in settings.robots], room_settings=settings)
    conv = Conversation(settings, _StubChat(), SimulatedSpeaker(), memory=store)
    pet = PetController(settings, {}, conv, store, _StubScene())
    pet.multimodal = SimpleNamespace(
        hub=hub, latest_fleet_human_turn_at=lambda: -float("inf"),
        latest_fleet_human_turn_generation=lambda: 0,
    )
    _enable_all_pets(pet)
    base = time.time() - 500
    assert store.remember(
        "robot-01", "own_key", "Indigo notebook under the bookshelf",
        kind="key", source_robot="robot-01", witnessed=True, observed_at=base,
    )
    for idx in range(14):
        assert store.remember(
            "robot-01", f"peer_{idx}", f"Peer silver key report {idx}",
            kind="peer_report", source_robot="robot-02", witnessed=False,
            observed_at=base + 1 + idx,
        )
    try:
        # #1202: own memory retained before limit=12 even with 14 newer peer rows.
        _, context = await capture_proactive_prompt(
            pet, "robot-01", SceneChange("touch_tap", "silver key notebook", 1.0),
        )
        assert "Indigo notebook under the bookshelf" in context["historical_context"]
        assert "Peer silver key" not in context["historical_context"]

        # #1230: evicted memory_recall tool receipt stays excluded from proactive prompt.
        hub.remember_tool(
            "robot-01", "memory_recall", "Indigo notebook under the bookshelf", time.monotonic(),
        )
        for idx in range(250):
            store.remember(
                "robot-01", f"tap_{idx}", f"Routine desk tap {idx}",
                kind="touch_tap", source_robot="robot-01", witnessed=True,
                observed_at=base + 20 + idx,
            )
        assert store.get_episode("robot-01", "own_key") is None
        system, context = await capture_proactive_prompt(
            pet, "robot-01", SceneChange("touch_tap", "Someone tapped me", 1.0),
        )
        assert "Indigo notebook under the bookshelf" not in system + json.dumps(context)

    finally:
        await pet.close()
        hub.close()


async def test_repeat_suppression_survives_sqlite_operational_error(tmp_path):
    settings = _make_settings(tmp_path, num_robots=1, sharing=False, social=False)
    store = MemoryStore(settings.memory_dir, ["robot-01"])
    conv = Conversation(settings, _StubChat(), SimulatedSpeaker(), memory=store)
    pet = PetController(settings, {}, conv, store, _StubScene())
    _enable_all_pets(pet)
    try:
        def fail_remember(*_args, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

        with patch.object(store, "remember", side_effect=fail_remember):
            await pet._record_transmitted_proactive_speech(
                "robot-01", pet.states["robot-01"],
                "The sunny corner looks cozy today!",
                change=SceneChange("touch_tap", "Someone tapped me", 1.0),
                generation=3, scheduled_activity=False, room_context_used=False,
                permitted=lambda: True,
            )
        assert pet.states["robot-01"].spoken == 1
        assert pet.states["robot-01"].last_error is not None
        sent = [line for line, _ in pet.states["robot-01"].recent_optional_transmissions]
        assert repeated_spontaneous_line(
            "The sunny corner looks cozy today!", (), now_wall=time.time(),
            recent_transmitted=sent,
        )
    finally:
        await pet.close()


@pytest.mark.parametrize(("bad_field", "expected_group", "expected_social"), [
    ("group_last_spoken_wall", float("-inf"), 90.0),
    ("social_last_started_wall", 95.0, float("-inf")),
])
def test_invalid_cooldown_timestamp_keeps_other_cooldowns(
    tmp_path, bad_field, expected_group, expected_social,
):
    settings = _make_settings(tmp_path, num_robots=1, sharing=False, social=False)
    settings.mode = "hardware"
    store = MemoryStore(settings.memory_dir, ["robot-01"])
    conv = Conversation(settings, _StubChat(), SimulatedSpeaker(), memory=store)
    wall = 1_750_000_000
    snapshot = {
        "group_last_spoken_wall": wall - 5,
        "social_last_started_wall": wall - 10,
        "proactive_bids": {
            "version": 1, "exported_wall_at": wall, "fleet_streak": 1, "fleet_remaining_s": 45,
        },
    }
    snapshot[bad_field] = 10**309
    (settings.memory_dir / ".fleet_speech_cooldowns.json").write_text(
        json.dumps(snapshot), encoding="utf-8",
    )
    with patch("desk_robot.pet.time", time=lambda: wall, monotonic=lambda: 100.0):
        pet = PetController(settings, {}, conv, store, _StubScene())
    assert pet._group_last_spoken == expected_group
    assert pet._social_last_started == expected_social
    bids = pet.proactive_bids
    bids.set_backoff_enabled(True, robot_id="robot-01")
    assert bids.blocked_reason("robot-01", "scene", 144.0) == "proactive_fleet_backoff"
    assert bids.blocked_reason("robot-01", "scene", 145.0) is None


def test_pre_reboot_persisted_cooldown_resumes_after_expiry(tmp_path):
    settings = _make_settings(tmp_path, num_robots=1, sharing=False, social=False)
    settings.mode = "hardware"
    settings.memory_dir.mkdir(parents=True, exist_ok=True)
    wall_now = 1_750_000_000.0
    (settings.memory_dir / ".fleet_speech_cooldowns.json").write_text(
        json.dumps({"group_last_spoken_wall": wall_now - 300.0}),
        encoding="utf-8",
    )
    store = MemoryStore(settings.memory_dir, ["robot-01"])
    conv = Conversation(settings, _StubChat(), SimulatedSpeaker(), memory=store)
    clock = [10.0]
    with (
        patch("desk_robot.pet.time.time", return_value=wall_now),
        patch("desk_robot.pet.time.monotonic", side_effect=lambda: clock[0]),
    ):
        pet = PetController(settings, {}, conv, store, _StubScene(), speech_cooldown=120.0)
        assert pet._group_last_spoken >= 0.0
        reason_expired = pet._activity_local_veto("robot-01", 10.0)
        assert reason_expired is None
        clock[0] = 400.0
        assert pet._activity_local_veto("robot-01", 400.0) is None

    # Partially elapsed (50s of 120s) enforces exact remaining 70s.
    (settings.memory_dir / ".fleet_speech_cooldowns.json").write_text(
        json.dumps({"group_last_spoken_wall": wall_now - 50.0}),
        encoding="utf-8",
    )
    clock2 = [10.0]
    with (
        patch("desk_robot.pet.time.time", return_value=wall_now),
        patch("desk_robot.pet.time.monotonic", side_effect=lambda: clock2[0]),
    ):
        pet2 = PetController(settings, {}, conv, store, _StubScene(), speech_cooldown=120.0)
        assert pet2._group_last_spoken_prior_elapsed == pytest.approx(50.0, abs=2.0)


def test_bid_backoff_and_quiet_hours_and_punctuated_declines(tmp_path):
    # #1212: unanswered bid penalty anchors to response_window_end, not delayed sweep.
    tracker = ProactiveBidTracker(backoff_enabled=True)
    tracker.record_bid(
        bid_id="b1", robot_id="robot-01", category="scene", generation=1,
        response_seeking=True, delivery_confirmed=True, voice_monitored=True,
        user_present=True, issued_at=100.0, response_window_s=60.0,
    )
    wait = backoff_seconds(0)
    assert tracker.finalize_unanswered("b1", 260.0, current_generation=1)
    assert tracker._blocked_until[("robot-01", "scene")] == pytest.approx(160.0 + wait)

    # #1214 & #1217 in PetController
    settings = _make_settings(tmp_path, num_robots=1, sharing=False, social=False)
    store = MemoryStore(settings.memory_dir, ["robot-01"])
    conv = Conversation(settings, _StubChat(), SimulatedSpeaker(), memory=store)
    pet = PetController(settings, {}, conv, store, _StubScene())
    _enable_all_pets(pet)
    pet.proactive_bids.record_bid(
        bid_id="robot-01:1", robot_id="robot-01", category="scene", generation=3,
        response_seeking=True, delivery_confirmed=True, voice_monitored=True,
        user_present=True, issued_at=100.0, response_window_s=60.0,
    )
    pet._bid_fences["robot-01:1"] = (False, 0, conv.stop_generation)
    with patch.object(pet, "_quiet_hours_active", return_value=True):
        assert pet.sweep_proactive_bids(200.0) == 0
    assert pet.proactive_bids.streak("robot-01", "scene") == 0

    for idx, phrase in enumerate(("No, thanks.", "No, thank you!", "Don\u2019t bother.")):
        bid_id = f"robot-01:dec:{idx}"
        pet.proactive_bids.record_bid(
            bid_id=bid_id, robot_id="robot-01", category="scene", generation=3,
            response_seeking=True, delivery_confirmed=True, voice_monitored=True,
            user_present=True, issued_at=300.0 + idx * 1000, response_window_s=60.0,
        )
        assert pet.observe_human_response(
            "robot-01", phrase, bid_id=bid_id, now=310.0 + idx * 1000,
        ) == "decline"


@pytest.mark.parametrize(("transcript", "expected"), [
    ("Yes, tell me now and remind me later.", "engagement"),
    ("Tell me about the “maybe later” option now.", "engagement"),
    ("Later.", "decline"),
    ("Later, please!", "decline"),
    pytest.param("Để sau nhé.", "decline", id="vi-later"),
    pytest.param("De sau nhe.", "decline", id="vi-later-plain"),
    pytest.param("Được, kể mình nghe đi.", "engagement", id="vi-accept"),
    pytest.param("Giải thích cụm “để sau nhé” đi.", "engagement", id="vi-mention"),
    ("Maybe later, thank you.", "decline"),
    ("Not now; remind me later.", "decline"),
    ("Okay.", None),
])
async def test_proactive_feedback_distinguishes_deferral_from_later_mentions(
    tmp_path, transcript, expected,
):
    settings = _make_settings(tmp_path, num_robots=1, sharing=False, social=False)
    rid = settings.robots[0].id
    store = MemoryStore(settings.memory_dir, [rid])
    prompt = "Would you like a desk update?"
    speaker = SimulatedSpeaker()
    conv = Conversation(settings, _StubChat(prompt), speaker, memory=store)
    pet = PetController(settings, {}, conv, store, _StubScene())
    _enable_all_pets(pet)
    try:
        assert pet._consider_speech(
            rid, SceneChange("person", "Someone at the desk", 1.0),
            pet.states[rid].generation, camera_derived=True,
        )
        task = pet._speech_task
        assert task is not None
        await asyncio.wait_for(task, timeout=5.0)
        assert speaker.spoken == [(rid, prompt)]
        tracker = pet.proactive_bids
        tracker.set_backoff_enabled(True, robot_id=rid)
        bid = tracker.active_bid_for_robot(rid)
        assert bid is not None and bid.response_seeking and not bid.delivery_confirmed
        observed_at = bid.issued_at + 1.0
        assert pet.observe_human_response(rid, transcript, now=observed_at) == expected
        assert bid.finalized is (expected is not None)
        assert tracker.streak(rid, "person") == int(expected == "decline")
        assert tracker.blocked_reason(rid, "unrelated", observed_at) == (
            "proactive_fleet_backoff" if expected == "decline" else None
        )
    finally:
        try:
            await pet.close()
        finally:
            conv.memory_admission.close()


async def test_petting_deep_focus_fleet_backoff_and_social_grant_isolation(tmp_path):
    # #1228: focused initiator declines peer invitation, keeps single-pet petting reply.
    settings = _make_settings(tmp_path, num_robots=2, sharing=True, social=True)
    store = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
    speaker = SimulatedSpeaker()
    conv = Conversation(settings, _StubChat(), speaker, memory=store)
    pet = PetController(settings, {}, conv, store, _StubScene())
    _enable_all_pets(pet, generation=3)
    try:
        await pet.set_deep_focus("robot-01", True)
        assert pet._consider_speech(
            "robot-01", SceneChange("petting_zone", "Pad 3 was touched", 1.0), 3,
        )
        await asyncio.wait_for(pet._speech_task, 3)
        assert [r for r, _ in speaker.spoken] == ["robot-01", "robot-02"]
    finally:
        await pet.close()

    # #1232: fleet backoff blocks peer promotion on direct petting without silencing touched pet,
    # and a mid-turn decline before segment 2 blocks the peer segment.
    settings2 = _make_settings(tmp_path / "s2", num_robots=2, sharing=True, social=True)
    store2 = MemoryStore(settings2.memory_dir, [r.id for r in settings2.robots])
    speaker2 = SimulatedSpeaker()
    conv2 = Conversation(settings2, _StubChat("Happy to see you!"), speaker2, memory=store2)
    pet2 = PetController(settings2, {}, conv2, store2, _StubScene())
    pet2.proactive_bids.set_backoff_enabled(True, robot_id="robot-01")
    pet2.proactive_bids.set_backoff_enabled(True, robot_id="robot-02")
    _enable_all_pets(pet2, generation=3)
    try:
        pet2.proactive_bids.record_decline("robot-01", "scene", time.monotonic())
        assert pet2._consider_speech(
            "robot-01", SceneChange("petting_zone", "Pad 3 was touched", 1.0), 3,
        )
        await asyncio.wait_for(pet2._speech_task, 3)
        assert [r for r, _ in speaker2.spoken] == ["robot-01"]
        assert pet2._social_round == 0

        # Clear decline and trigger mid-turn decline after first segment of social chat.
        pet2.proactive_bids = ProactiveBidTracker(backoff_enabled=True)
        pet2._group_last_spoken = -float("inf")
        pet2._social_last_started = -float("inf")

        class _MidturnDeclineSpeaker(SimulatedSpeaker):
            async def say(self, robot, text, *, permission_check=None):
                await super().say(robot, text, permission_check=permission_check)
                if robot.id == "robot-01":
                    pet2.proactive_bids.record_decline("robot-01", "scene", time.monotonic())

        mid_speaker = _MidturnDeclineSpeaker()
        conv2.speaker = mid_speaker
        assert pet2._consider_speech(
            "robot-01", SceneChange("petting_zone", "Gentle double pat", 1.0), 3,
        )
        await asyncio.wait_for(pet2._speech_task, 3)
        assert [r for r, _ in mid_speaker.spoken] == ["robot-01"]
    finally:
        await pet2.close()

    # #1238: revoke + regrant before queued task or deferred retry retires old social dialogue.
    settings3 = _make_settings(tmp_path / "s3", num_robots=2, sharing=True, social=True)
    store3 = MemoryStore(settings3.memory_dir, [r.id for r in settings3.robots])
    speaker3 = SimulatedSpeaker()
    conv3 = Conversation(settings3, _StubChat(), speaker3, memory=store3)
    pet3 = PetController(settings3, {}, conv3, store3, _StubScene())
    _enable_all_pets(pet3, generation=3)
    try:
        assert pet3._consider_speech(
            "robot-01", SceneChange("petting_zone", "Pad 3 was touched", 1.0), 3,
        )
        task = pet3._speech_task
        before = settings3.fleet_social_autonomy_generation
        settings3.fleet_social_autonomy_enabled = False
        settings3.fleet_social_autonomy_enabled = True
        assert settings3.fleet_social_autonomy_generation == before + 1
        await asyncio.wait_for(task, 3)
        assert "robot-02" not in [r for r, _ in speaker3.spoken]

        # Deferred busy-floor case: toggle False->True while gated by busy speech task.
        gate = asyncio.Event()

        async def hold():
            await gate.wait()

        pet3._group_last_spoken = -float("inf")
        pet3._social_last_started = -float("inf")
        pet3._speech_tasks["robot-01"] = asyncio.create_task(hold())
        pet3._consider_speech(
            "robot-01", SceneChange("petting_zone", "Pad 2 touched while busy", 1.0), 3,
        )
        waiter = pet3.states["robot-01"].deferred_speech_task
        assert waiter is not None
        settings3.fleet_social_autonomy_enabled = False
        settings3.fleet_social_autonomy_enabled = True
        gate.set()
        await asyncio.wait_for(waiter, 3)
        if pet3._speech_task is not None:
            await asyncio.wait_for(pet3._speech_task, 3)
        assert "robot-02" not in [r for r, _ in speaker3.spoken]

        # Off-at-admission while busy, enabled before releasing floor: still no peer.
        gate2 = asyncio.Event()

        async def hold2():
            await gate2.wait()

        settings3.fleet_social_autonomy_enabled = False
        pet3._group_last_spoken = -float("inf")
        pet3._social_last_started = -float("inf")
        pet3._speech_tasks["robot-01"] = asyncio.create_task(hold2())
        pet3._consider_speech(
            "robot-01", SceneChange("petting_zone", "Pad 1 touched while off", 1.0), 3,
        )
        waiter2 = pet3.states["robot-01"].deferred_speech_task
        assert waiter2 is not None
        settings3.fleet_social_autonomy_enabled = True
        gate2.set()
        await asyncio.wait_for(waiter2, 3)
        if pet3._speech_task is not None:
            await asyncio.wait_for(pet3._speech_task, 3)
        assert "robot-02" not in [r for r, _ in speaker3.spoken]
    finally:
        await pet3.close()
