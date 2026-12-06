"""SOTA brain arbitration, interruptibility, backoff, visual dedup and claim grant tests."""
from __future__ import annotations

import asyncio
import math
import time
from io import BytesIO
from types import SimpleNamespace

import pytest
from desk_robot.brain_arbiter import (
    BrainRegionSnapshot,
    EvidenceClaimGrant,
    ProactiveBidTracker,
    ReceptivitySnapshot,
    ScopedTurnLease,
    backoff_seconds,
    claim_grant_allows,
    evaluate_receptivity,
    qualitative_claim_violates_grant,
)
from desk_robot.conversation import Conversation
from desk_robot.conversation_consent import GroupContextConsent
from desk_robot.initiative_policy import (
    ActivityLocalVetoInput,
    evaluate_activity_local_veto,
    visual_episode_identity,
)
from desk_robot.memory import MemoryStore
from desk_robot.multimodal import CameraFrameHub
from desk_robot.pet import PetController
from desk_robot.room_station import ROOM_OBSERVATION_SOURCE, STATION, RoomObservation
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.vision import SceneChange, VisualChangeGate
from PIL import Image


def _jpeg_from_gray(gray: bytes) -> bytes:
    out = BytesIO()
    Image.frombytes("L", (64, 48), gray).save(out, "JPEG", quality=100)
    return out.getvalue()


def _patch_gray(gray: bytes, x: int, y: int, w: int, h: int, value: int) -> bytes:
    buf = bytearray(gray)
    for row in range(y, y + h):
        buf[row * 64 + x:row * 64 + x + w] = bytes([value]) * w
    return bytes(buf)


def test_orthogonal_brain_region_and_scoped_turn_lease():
    region = BrainRegionSnapshot(
        robot_id="robot-01",
        lifecycle="running",
        quiet=False,
        deep_focus=False,
        consent_epochs=(("camera", 2), ("memory", 3)),
        fleet_human_floor="idle",
        speaker_resource="idle",
        vision_resource="background",
    )
    assert region.allows_proactive_output() is True
    assert region.allows_concurrent_safety_and_perception() is True

    focused = BrainRegionSnapshot(
        robot_id="robot-01",
        lifecycle="running",
        quiet=False,
        deep_focus=True,
        consent_epochs=(("camera", 2),),
        fleet_human_floor="idle",
        speaker_resource="idle",
        vision_resource="background",
    )
    assert focused.allows_proactive_output() is False
    assert focused.allows_concurrent_safety_and_perception() is True

    with pytest.raises(ValueError, match="WROOM motor authority"):
        BrainRegionSnapshot(
            robot_id="robot-01",
            lifecycle="running",
            quiet=False,
            deep_focus=False,
            consent_epochs=(),
            fleet_human_floor="idle",
            speaker_resource="idle",
            vision_resource="idle",
            wroom_motion_independent=False,
        )

    lease = ScopedTurnLease(
        robot_id="robot-01",
        session_id="sess-1",
        owner_id="owner-a",
        source_turn_gen=4,
        logical_turn_id="turn-4",
        consent_revision=7,
        focus_epoch=1,
        issued_at=100.0,
        deadline_at=115.0,
        priority="P3",
    )
    assert lease.is_valid(
        105.0, current_session_id="sess-1", current_turn_gen=4,
        current_consent_revision=7, current_focus_epoch=1, current_robot_id="robot-01",
    )
    assert not lease.is_valid(
        116.0, current_session_id="sess-1", current_turn_gen=4,
        current_consent_revision=7, current_focus_epoch=1,
    )
    assert not lease.is_valid(
        105.0, current_session_id="sess-2", current_turn_gen=4,
        current_consent_revision=7, current_focus_epoch=1,
    )


def test_receptivity_snapshot_fences_missing_stale_and_dismissal():
    assert evaluate_receptivity(
        None, now=100.0, current_consent_epoch=1, current_connection_epoch=1,
        manual_quiet=False, scheduled_quiet=False, human_vad_active=False,
    ) == (False, "missing_receptivity_snapshot")

    snap = ReceptivitySnapshot(
        source_id="mac_policy",
        observed_at=95.0,
        expires_at=110.0,
        consent_epoch=2,
        connection_epoch=3,
        deep_focus=False,
        uncertainty=0.2,
        reason="task_breakpoint",
        dismissed_until=150.0,
    )
    # Explicit dismissal snooze cannot be undone by an advisory breakpoint cue.
    assert evaluate_receptivity(
        snap, now=100.0, current_consent_epoch=2, current_connection_epoch=3,
        manual_quiet=False, scheduled_quiet=False, human_vad_active=False,
        advisory_breakpoint=True,
    ) == (False, "explicit_dismissal_snooze")

    unsnoozed = ReceptivitySnapshot(
        source_id="mac_policy",
        observed_at=95.0,
        expires_at=110.0,
        consent_epoch=2,
        connection_epoch=3,
        deep_focus=None,
        uncertainty=0.6,
        reason="breakpoint_observed",
    )
    assert evaluate_receptivity(
        unsnoozed, now=100.0, current_consent_epoch=2, current_connection_epoch=3,
        manual_quiet=False, scheduled_quiet=False, human_vad_active=False,
        advisory_breakpoint=False,
    ) == (False, "uncertain_receptivity")
    assert evaluate_receptivity(
        unsnoozed, now=100.0, current_consent_epoch=2, current_connection_epoch=3,
        manual_quiet=False, scheduled_quiet=False, human_vad_active=False,
        advisory_breakpoint=True,
    ) == (True, "breakpoint_observed")
    assert evaluate_receptivity(
        unsnoozed, now=111.0, current_consent_epoch=2, current_connection_epoch=3,
        manual_quiet=False, scheduled_quiet=False, human_vad_active=False,
        advisory_breakpoint=True,
    ) == (False, "stale_or_mismatched_receptivity")


async def test_deep_focus_social_peer_segment_fences_and_exempt_battery_speech(
    fleet, tmp_path,
):
    """#207 / #208: focused peers excluded, mid-flight focus fenced, exempt battery survives."""
    fleet.fleet_text_sharing_enabled = True
    fleet.fleet_social_autonomy_enabled = True
    entered_gen = asyncio.Event()
    release_gen = asyncio.Event()

    class GatedChat:
        def __init__(self):
            self.replies = 0

        async def proactive_decision(self, _history):
            entered_gen.set()
            await release_gen.wait()
            return {"action": "speak", "text": "Look at that key!", "mood": "none", "tool": "none"}

        async def reply(self, _history):
            self.replies += 1
            return "Interesting key on the desk!"

    memory = MemoryStore(tmp_path, [r.id for r in fleet.robots])
    speaker = SimulatedSpeaker()
    pet = PetController(
        fleet, {}, Conversation(fleet, GatedChat(), speaker, memory=memory),
        memory, SimpleNamespace(), speech_cooldown=0.0, interaction_cooldown=0.0,
    )
    pet.voice_monitor_ready = True
    for rid in ("robot-01", "robot-02", "robot-03"):
        pet.states[rid].enabled = True
        pet.states[rid].generation = 5

    try:
        # 1. Focused peer (robot-02) is excluded by _social_peer; falls back to robot-03.
        await pet.set_deep_focus("robot-02", True)
        peer = pet._social_peer("robot-01", "key", time.monotonic())
        assert peer == "robot-03"
        await pet.set_deep_focus("robot-03", True)
        assert pet._social_peer("robot-01", "key", time.monotonic()) is None

        # 2. If peer enters deep_focus mid-generation, _speak_social blocks cleanly.
        await pet.set_deep_focus("robot-02", False)
        assert pet._consider_speech(
            "robot-01", SceneChange("key", "A flat brass key appeared", 0.99), 5,
        ) is True
        await asyncio.wait_for(entered_gen.wait(), timeout=2)
        await pet.set_deep_focus("robot-02", True)
        release_gen.set()
        if pet._speech_task is not None:
            await asyncio.wait_for(pet._speech_task, timeout=2)
        assert speaker.spoken == []
        assert pet._group_last_spoken == -math.inf

        # 3. Exempt battery_low speech survives set_deep_focus on source robot!
        entered_gen.clear()
        release_gen.clear()
        assert pet._consider_speech(
            "robot-01", SceneChange("battery_low", "Battery charge is low", 1.0), 5,
        ) is True
        await asyncio.wait_for(entered_gen.wait(), timeout=2)
        await pet.set_deep_focus("robot-01", True)
        assert pet._speech_task is not None
        release_gen.set()
        await asyncio.wait_for(pet._speech_task, timeout=2)
        assert pet.states["robot-01"].spoken >= 1
    finally:
        release_gen.set()
        for state in pet.states.values():
            state.enabled = False
        await pet.close()


def test_proactive_bid_tracker_exponential_backoff_neutral_and_restart_validation():
    """#218: exact backoff steps (120..1800), neutral aborts, 5-pet floor, bounded import."""
    assert [backoff_seconds(s) for s in range(7)] == [
        120.0, 240.0, 480.0, 960.0, 1800.0, 1800.0, 1800.0,
    ]
    tracker = ProactiveBidTracker(idle_decay_interval_s=3600.0)
    now = 1000.0

    # Ordinary non-question comments, unconfirmed delivery, missing monitoring -> strictly neutral.
    tracker.record_bid(
        bid_id="b-comment", robot_id="robot-01", category="scene", generation=1,
        response_seeking=False, delivery_confirmed=True, voice_monitored=True,
        user_present=True, issued_at=now, response_window_s=30.0,
    )
    assert tracker.finalize_unanswered("b-comment", now + 40.0, current_generation=1) is False
    assert tracker.streak("robot-01", "scene") == 0

    tracker.record_bid(
        bid_id="b-unconfirmed", robot_id="robot-01", category="scene", generation=1,
        response_seeking=True, delivery_confirmed=False, voice_monitored=True,
        user_present=True, issued_at=now, response_window_s=30.0,
    )
    assert tracker.finalize_unanswered("b-unconfirmed", now + 40.0, current_generation=1) is False
    assert tracker.streak("robot-01", "scene") == 0

    # Qualified unanswered bids escalate 120 -> 240 -> 480 -> 960 -> 1800.
    t = 2000.0
    expected_waits = [120.0, 240.0, 480.0, 960.0, 1800.0]
    for step, expected_wait in enumerate(expected_waits):
        bid_id = f"b-q-{step}"
        tracker.record_bid(
            bid_id=bid_id, robot_id="robot-01", category="scene", generation=1,
            response_seeking=True, delivery_confirmed=True, voice_monitored=True,
            user_present=True, issued_at=t, response_window_s=30.0,
        )
        assert tracker.finalize_unanswered(bid_id, t + 30.0, current_generation=1) is True
        # Second call cannot double count.
        assert tracker.finalize_unanswered(bid_id, t + 31.0, current_generation=1) is False
        # Rotating to robot-02 still sees fleet optional backoff until deadline!
        assert tracker.blocked_reason("robot-02", "scene", t + 30.0 + 1.0) is not None
        assert tracker.blocked_reason("robot-01", "scene", t + 30.0 + expected_wait - 0.1) == (
            "proactive_bid_backoff"
        )
        assert tracker.blocked_reason("robot-01", "scene", t + 30.0 + expected_wait) is None
        t += 30.0 + expected_wait

    # Atomic corrupt metadata rejection preserves live state.
    meta = tracker.export_metadata(wall_now=50000.0, mono_now=t)
    fresh = ProactiveBidTracker()
    assert fresh.import_metadata(meta, wall_now=50060.0, mono_now=200.0) is True
    assert fresh.streak("robot-01", "scene") == 5
    bad_meta = {"version": 1, "exported_wall_at": 50000.0, "fleet_streak": 0,
                "fleet_remaining_s": 0.0, "pets": [{"robot_id": "", "category": "x"}]}
    fresh_before = ProactiveBidTracker()
    assert fresh_before.import_metadata(bad_meta, wall_now=50010.0, mono_now=10.0) is False
    assert fresh_before._fleet_streak == 0


@pytest.mark.parametrize("field", [
    "exported_wall_at", "fleet_remaining_s", "remaining_s", "max_age_s",
])
@pytest.mark.parametrize("invalid", [
    10**400, True, float("nan"), float("inf"), "1", None, -1,
], ids=["unrepresentable", "boolean", "nan", "infinite", "string", "missing", "negative"])
def test_backoff_restore_rejects_bad_numbers_without_mutating_state(field, invalid):
    tracker = ProactiveBidTracker()
    payload = {
        "version": 1, "exported_wall_at": 50000.0, "fleet_streak": 2,
        "fleet_remaining_s": 100.0,
        "pets": [{"robot_id": "robot-01", "category": "scene", "streak": 2,
                  "remaining_s": 100.0}],
    }
    assert tracker.import_metadata(payload, wall_now=50000.0, mono_now=200.0)
    before = tracker.export_metadata(wall_now=50000.0, mono_now=200.0)
    kwargs = {"wall_now": 50000.0, "mono_now": 200.0}
    if field == "max_age_s":
        kwargs[field] = invalid
    elif field == "remaining_s":
        payload["pets"].append({
            "robot_id": "robot-02", "category": "touch", "streak": 1,
            "remaining_s": invalid,
        })
    else:
        payload[field] = invalid
    assert tracker.import_metadata(payload, **kwargs) is False
    assert tracker.export_metadata(wall_now=50000.0, mono_now=200.0) == before


def test_backoff_restore_accepts_zero_age_limit_and_exact_duration_bound():
    tracker = ProactiveBidTracker()
    payload = {
        "version": 1, "exported_wall_at": 50000, "fleet_streak": 2,
        "fleet_remaining_s": 1800,
        "pets": [{"robot_id": "robot-01", "category": "scene", "streak": 2,
                  "remaining_s": 1800}],
    }
    assert tracker.import_metadata(payload, wall_now=50000, mono_now=200, max_age_s=0)
    assert tracker.blocked_reason("robot-01", "scene", 1999) is not None
    assert tracker.blocked_reason("robot-01", "scene", 2000) is None


def test_pure_activity_local_veto_preserves_lazy_order_and_anchor():
    """#223: lazy probe order and clock-regression anchor preserved cleanly."""
    probed: list[bool] = []

    def dock_probe() -> bool:
        probed.append(True)
        return True

    # Quiet vetoes short-circuit before dock probe.
    res_quiet = evaluate_activity_local_veto(
        ActivityLocalVetoInput(
            now=100.0,
            group_last_spoken=90.0,
            personality_wait_anchor=95.0,
            personality_profile="calm",
            speech_cooldown=10.0,
            local_quiet=True,
            scheduled_quiet=False,
            dock_charging_inhibited=dock_probe,
            last_battery_low=False,
        )
    )
    assert res_quiet.reason == "manual_quiet"
    assert res_quiet.personality_wait_anchor == 90.0  # Pre-veto regression adjusted!
    assert probed == []

    # Calm profile sets anchor to group_last_spoken when waiting beyond base floor.
    res_calm = evaluate_activity_local_veto(
        ActivityLocalVetoInput(
            now=112.0,
            group_last_spoken=100.0,
            personality_wait_anchor=None,
            personality_profile="calm",
            speech_cooldown=10.0,
            local_quiet=False,
            scheduled_quiet=False,
            dock_charging_inhibited=False,
            last_battery_low=False,
        )
    )
    assert res_calm.reason == "personality_cooldown"
    assert res_calm.personality_wait_anchor == 100.0


def test_visual_recurring_region_nuisance_and_paraphrase_identity():
    """#224: swaying curtain A/B nuisance suppressed without swallowing silver key in same ROI."""
    gate = VisualChangeGate(min_changed_fraction=0.008, confirmations=2)
    base = bytes([110] * (64 * 48))
    curtain_b = _patch_gray(base, 16, 16, 12, 12, 240)
    key_roi = _patch_gray(curtain_b, 18, 18, 6, 6, 10)  # Novel small dark key inside same ROI!

    assert gate.observe_reduced(_jpeg_from_gray(base), base) is None
    # Cycle 1: A -> B (first confirmation, not recurring nuisance yet)
    assert gate.observe_reduced(_jpeg_from_gray(curtain_b), curtain_b) is None
    assert gate.observe_reduced(_jpeg_from_gray(curtain_b), curtain_b) is not None
    assert gate.last_is_recurring_nuisance is False
    # Cycle 2: B -> A (opposite polarity return)
    assert gate.observe_reduced(_jpeg_from_gray(base), base) is None
    assert gate.observe_reduced(_jpeg_from_gray(base), base) is not None
    # Cycle 3: A -> B again (recurring A/B nuisance detected!)
    assert gate.observe_reduced(_jpeg_from_gray(curtain_b), curtain_b) is None
    assert gate.observe_reduced(_jpeg_from_gray(curtain_b), curtain_b) is not None
    assert gate.last_is_recurring_nuisance is True
    # Novel small dark key inside same ROI must NOT be swallowed!
    assert gate.observe_reduced(_jpeg_from_gray(key_roi), key_roi) is None
    assert gate.observe_reduced(_jpeg_from_gray(key_roi), key_roi) is not None
    assert gate.last_is_recurring_nuisance is False

    # Paraphrase equivalence vs semantic opposites / distinct objects:
    ep1 = visual_episode_identity(
        "scene", "A curtain moved near the window", source_epoch="1:2", region_key="1:1",
    )
    ep2 = visual_episode_identity(
        "scene", "The curtains are swaying by the window", source_epoch="1:2", region_key="1:1",
    )
    ep3 = visual_episode_identity(
        "scene", "A curtain is shifting beside the window", source_epoch="1:2", region_key="1:1",
    )
    assert ep1 == ep2 == ep3
    ep_key = visual_episode_identity(
        "key", "A silver key appeared near the window", source_epoch="1:2", region_key="1:1",
    )
    ep_vanished = visual_episode_identity(
        "scene", "A curtain vanished near the window", source_epoch="1:2", region_key="1:1",
    )
    assert ep_key != ep1
    assert ep_vanished != ep1


def test_claim_scoped_evidence_grant_blocks_hallucinations_keeps_metaphor():
    """#235: qualitative charge/distance/memory-as-sight claims fenced without breaking idioms."""
    assert qualitative_claim_violates_grant(
        "My charge is getting low.", None,
        now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=5,
    ) is True
    assert qualitative_claim_violates_grant(
        "My social battery is getting low today!", None,
        now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=5,
    ) is False
    low_grant = EvidenceClaimGrant(
        robot_id="robot-01", evidence_id="ev-1", kind="aux_status",
        source_boot=1, acquisition_id=2, acquired_at=9.0, field_expires_at=12.0,
        consent_epoch=1, logical_turn_id=5, qualified=True,
        measured_fields={"soc_centi": 1200, "battery_low": True},
    )
    assert qualitative_claim_violates_grant(
        "My charge is getting low.", low_grant,
        now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=5,
    ) is False
    assert qualitative_claim_violates_grant(
        "The cup is 15 cm away from me.", low_grant,
        now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=5,
    ) is True
    mem_grant = EvidenceClaimGrant(
        robot_id="robot-01", evidence_id="mem-1", kind="memory",
        source_boot=None, acquisition_id=1, acquired_at=9.0, field_expires_at=20.0,
        consent_epoch=1, logical_turn_id=5, qualified=True, measured_fields={},
    )
    assert qualitative_claim_violates_grant(
        "I can see the red mug right now.", mem_grant,
        now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=5,
    ) is True
    assert claim_grant_allows(
        low_grant, robot_id="robot-01", now=13.0, consent_epoch=1, logical_turn_id=5,
    ) is False


def test_atomic_room_timeline_stamp_rejects_detached_after_disconnect(fleet, tmp_path):
    """#237: detached/revoked room timeline never falls back to unscoped consent.admit_room()."""
    fleet.room_station_context_enabled = True
    fleet.fleet_text_sharing_enabled = True
    hub = CameraFrameHub([r.id for r in fleet.robots], room_settings=fleet)
    obs = RoomObservation(
        seq=1,
        at_ms=1000,
        received_at=100.0,
        readings={"ld2410c": {"presence": True, "moving_cm": 50}},
        summary="Presence detected near desk",
        source=ROOM_OBSERVATION_SOURCE,
        station_id=STATION,
        motion_authorized=False,
        charging_authorized=False,
        person_identified=False,
    )
    hub.remember_room(obs)
    timeline, stamp = hub.interaction_timeline_with_room_stamp("robot-01", 102.0)
    assert any(item.get("channel") == "room_station" for item in timeline)
    assert stamp == (100.0, 0)

    hub.invalidate_room(epoch=1)
    timeline_after, stamp_after = hub.interaction_timeline_with_room_stamp("robot-01", 102.0)
    assert not any(item.get("channel") == "room_station" for item in timeline_after)
    assert stamp_after is None

    # Conversation must strip room_station if a stub hub exposes timeline without stamp!
    class DetachedStubHub:
        def interaction_timeline(self, robot_id, now, *, limit=10):
            return [{"channel": "room_station", "content": "presence"}]

        def admitted_room_stamp(self):
            return None

    conv = Conversation(
        fleet, SimpleNamespace(), SimulatedSpeaker(),
        memory=MemoryStore(tmp_path, [r.id for r in fleet.robots]),
    )
    conv.multimodal = SimpleNamespace(hub=DetachedStubHub())
    consent = GroupContextConsent(fleet)
    out = conv._group_media_timeline("robot-01", 10, consent)
    assert out == []
    assert consent.room_generation is None


def test_b02_proactive_bid_tracker_identity_scope_and_restart_idle_decay():
    """DRX-2392 / #340: enforce bid identity/generation scope and restart idle decay."""
    tracker = ProactiveBidTracker(idle_decay_interval_s=3600.0)
    tracker.record_bid(
        bid_id="b1", robot_id="robot-01", category="scene", generation=2,
        response_seeking=True, delivery_confirmed=True, voice_monitored=True,
        user_present=True, issued_at=100.0, response_window_s=30.0,
    )
    # Wrong category or stale generation cannot resolve bid_id.
    assert tracker.record_engagement(
        "robot-01", "touch", bid_id="b1", current_generation=2,
    ) is False
    assert tracker.record_engagement(
        "robot-01", "scene", bid_id="b1", current_generation=1,
    ) is False
    assert tracker.record_decline(
        "robot-01", "scene", 105.0, bid_id="unknown-bid", current_generation=2,
    ) == 0.0
    assert tracker.record_decline(
        "robot-02", "scene", 105.0, bid_id="b1", current_generation=2,
    ) == 0.0
    assert tracker.record_decline(
        "robot-01", "touch", 105.0, bid_id="b1", current_generation=2,
    ) == 0.0
    assert tracker.record_decline(
        "robot-01", "scene", 105.0, bid_id="b1", current_generation=1,
    ) == 0.0
    assert tracker.streak("robot-01", "scene") == 0

    # Matching identity + generation declines once, then duplicate is inert.
    assert tracker.record_decline(
        "robot-01", "scene", 105.0, bid_id="b1", current_generation=2,
    ) == 120.0
    assert tracker.record_decline(
        "robot-01", "scene", 106.0, bid_id="b1", current_generation=2,
    ) == 0.0
    assert tracker.streak("robot-01", "scene") == 1

    # Idle decay preserves elapsed age across process restart without resurrecting pending bids.
    tracker.record_decline("robot-01", "scene", 300.0)
    assert tracker.streak("robot-01", "scene") == 2
    meta = tracker.export_metadata(wall_now=10_000.0, mono_now=300.0 + 3000.0)
    assert meta["pets"][0]["idle_elapsed_s"] == 3000.0
    restored = ProactiveBidTracker(idle_decay_interval_s=3600.0)
    # 700 s offline -> 3700 s total idle -> decays streak 2 -> 1 cleanly!
    assert restored.import_metadata(meta, wall_now=10_700.0, mono_now=50.0) is True
    assert restored.streak("robot-01", "scene") == 1
    assert restored.active_bid_for_robot("robot-01") is None


@pytest.mark.asyncio
async def test_b02_pet_controller_live_proactive_bid_lifecycle_and_restart(
    fleet, tmp_path, monkeypatch,
):
    """B02 (#340/#281): full candidate -> transmit -> playback/response/revoke/restart."""
    import time as time_mod
    from contextlib import asynccontextmanager

    from desk_robot import pet as pet_module
    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.pet import PetController, SceneChange
    from desk_robot.simulator import SimulatedScene, SimulatedSpeaker

    clock = [1000.0]
    wall = [50_000.0]
    monkeypatch.setattr(pet_module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(pet_module.time, "time", lambda: wall[0])
    monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: clock[0])

    reply_text = [""]
    block_floor = [False]

    class Chat:
        async def proactive_decision(self, history, *, tools=None):
            if not reply_text[0]:
                return {"action": "silent", "text": "", "tool": "none"}
            return {"action": "speak", "text": reply_text[0], "tool": "none"}

    class TrackedSpeaker(SimulatedSpeaker):
        last_playback_confirmed = False

        @asynccontextmanager
        async def session(self, robots):
            yield

    memory = MemoryStore(tmp_path, [r.id for r in fleet.robots])
    speaker = TrackedSpeaker()
    conversation = Conversation(fleet, Chat(), speaker, memory=memory)

    orig_say_proactive = conversation.say_proactive

    async def gated_say_proactive(*args, **kwargs):
        if block_floor[0]:
            return False
        return await orig_say_proactive(*args, **kwargs)

    monkeypatch.setattr(conversation, "say_proactive", gated_say_proactive)
    pet = PetController(fleet, {}, conversation, memory, SimulatedScene())
    pet.voice_monitor_ready = True
    state = pet.states["robot-01"]
    state.enabled, state.generation = True, 1

    try:
        # 1. Candidate created then retired (model chose silent) -> strictly neutral.
        reply_text[0] = ""
        await pet._speak(
            "robot-01", SceneChange("person", "Someone walked up", 1.0), 1,
            offered_at=clock[0], offered_continuous_at=clock[0],
        )
        assert pet.proactive_bids.active_bid_for_robot("robot-01") is None
        assert pet.proactive_bids.streak("robot-01", "person") == 0

        # 2. Blocked floor (say_proactive returns False) -> strictly neutral.
        clock[0] += 5.0
        reply_text[0] = "Want me to look around?"
        block_floor[0] = True
        await pet._speak(
            "robot-01", SceneChange("person", "Someone walked up", 1.0), 1,
            offered_at=clock[0], offered_continuous_at=clock[0],
        )
        block_floor[0] = False
        assert pet.proactive_bids.active_bid_for_robot("robot-01") is None
        assert pet.proactive_bids.streak("robot-01", "person") == 0

        # 3. Transmitted response with UNAVAILABLE playback evidence -> neutral on timeout.
        clock[0] += 5.0
        speaker.last_playback_confirmed = False
        await pet._speak(
            "robot-01", SceneChange("person", "Someone arrived", 1.0), 1,
            offered_at=clock[0], offered_continuous_at=clock[0],
        )
        bid_unconfirmed = pet.proactive_bids.active_bid_for_robot("robot-01")
        assert bid_unconfirmed is not None
        assert bid_unconfirmed.response_seeking is True
        assert bid_unconfirmed.delivery_confirmed is False
        clock[0] += 65.0
        assert pet.sweep_proactive_bids(clock[0]) == 0
        assert bid_unconfirmed.finalized is True
        assert pet.proactive_bids.streak("robot-01", "person") == 0

        # 4. Transmitted response WITH verified playback + consent revoke -> neutral.
        clock[0] += 5.0
        reply_text[0] = "Should I check the desk?"
        await pet._speak(
            "robot-01", SceneChange("person", "Person at desk", 1.0), 1,
            offered_at=clock[0], offered_continuous_at=clock[0],
            camera_derived=True, camera_consent_generation=0,
        )
        bid_revoked = pet.proactive_bids.active_bid_for_robot("robot-01")
        assert bid_revoked is not None
        assert pet.confirm_proactive_delivery("robot-01", now=clock[0]) is True
        await pet.set_quiet("robot-01", True)
        assert bid_revoked.finalized is True
        assert pet.proactive_bids.streak("robot-01", "person") == 0
        await pet.set_quiet("robot-01", False)

        # 5. Verified playback + NO response -> advances backoff once (120s) and blocks P3.
        clock[0] += 5.0
        reply_text[0] = "Need a quick desk check?"
        speaker.last_playback_confirmed = True
        await pet._speak(
            "robot-01", SceneChange("person", "Back at desk", 1.0), 1,
            offered_at=clock[0], offered_continuous_at=clock[0],
        )
        bid_ignored = pet.proactive_bids.active_bid_for_robot("robot-01")
        assert bid_ignored is not None
        assert bid_ignored.delivery_confirmed is True
        clock[0] += 60.0
        assert pet.sweep_proactive_bids(clock[0]) == 1
        assert pet.proactive_bids.streak("robot-01", "person") == 1
        assert pet.proactive_bids.blocked_reason("robot-01", "person", clock[0] + 10.0) == (
            "proactive_bid_backoff"
        )

        # 6. Human response: positive engagement recovers streak; decline advances;
        # bare backchannel does not decline.
        clock[0] += 130.0
        reply_text[0] = "Want a battery update?"
        await pet._speak(
            "robot-01", SceneChange("person", "User returned", 1.0), 1,
            offered_at=clock[0], offered_continuous_at=clock[0],
        )
        assert pet.observe_human_response("robot-01", "mm-hm", now=clock[0] + 2.0) is None
        assert pet.observe_human_response(
            "robot-01", "Yes, tell me how it looks.", now=clock[0] + 3.0,
        ) == "engagement"
        assert pet.proactive_bids.streak("robot-01", "person") == 0

        clock[0] += 5.0
        reply_text[0] = "Want me to look at the keys?"
        await pet._speak(
            "robot-01", SceneChange("person", "User nearby", 1.0), 1,
            offered_at=clock[0], offered_continuous_at=clock[0],
        )
        assert pet.observe_human_response(
            "robot-01", "Not now, thanks.", now=clock[0] + 2.0,
        ) == "decline"
        assert pet.proactive_bids.streak("robot-01", "person") == 1

        # 7. Process restart persistence via existing hardware .fleet_speech_cooldowns.json.
        hw_dir = tmp_path / "hw_mem"
        hw_dir.mkdir()
        fleet.mode = "hardware"
        fleet.memory_dir = hw_dir
        pet._persist_fleet_cooldowns()
        if pet._cooldown_persist_task is not None:
            await pet._cooldown_persist_task
        cooldown_file = hw_dir / ".fleet_speech_cooldowns.json"
        assert cooldown_file.is_file()
        assert (cooldown_file.stat().st_mode & 0o777) == 0o600

        wall[0] += 10.0
        clock[0] = 200.0  # Fresh monotonic clock after process restart
        restarted = PetController(fleet, {}, conversation, memory, SimulatedScene())
        try:
            assert restarted.proactive_bids.streak("robot-01", "person") == 1
            assert restarted.proactive_bids.blocked_reason(
                "robot-01", "person", clock[0] + 5.0,
            ) == "proactive_bid_backoff"
            assert restarted.proactive_bids.active_bid_for_robot("robot-01") is None
        finally:
            await restarted.close()
    finally:
        await pet.close()
        await conversation.memory_admission.drain()
        _ = time_mod


@pytest.mark.asyncio
async def test_b02_native_omni_heard_route_and_hardware_consent_revoke(
    fleet, tmp_path, tokens,
):
    """B02: real /v1/pet/{id}/omni-heard route & hardware camera consent revocation."""
    import time as time_mod
    from contextlib import asynccontextmanager

    from desk_robot.api import create_app
    from desk_robot.pet import SceneChange, continuous_monotonic
    from desk_robot.simulator import SimulatedSpeaker
    from fastapi.testclient import TestClient

    fleet.memory_dir = tmp_path / "mem"
    app = create_app(fleet)
    with TestClient(app) as client:
        rt = app.state.runtime
        settings = rt.settings
        settings.mode = "hardware"
        settings.voice_vision_tools_enabled = True
        consent_gen = settings.camera_consent_generation
        rt._voice_turn_generations = {"robot-01": 1}
        pet = rt.pet
        pet.voice_monitor_ready = True
        pet.states["robot-01"].enabled = True
        pet.states["robot-01"].generation = 1

        class ConfirmSpeaker(SimulatedSpeaker):
            last_playback_confirmed = True
            supports_passive_speech_budget = True
            supports_permission_checks = True

            @asynccontextmanager
            async def session(self, robots, *, passive=None):
                _ = passive
                yield

            async def say(
                self, robot, text, *, permission_check=None, transmission_started=None,
            ):
                if permission_check is not None and not permission_check():
                    return
                if callable(transmission_started):
                    transmission_started()
                self.spoken.append((robot.id, text))

        lines = iter([
            "Want me to check your desk?",
            "Should I check your battery?",
            "Want me to look for your keys?",
        ])

        class AskChat:
            async def proactive_decision(self, history, *, tools=None):
                return {"action": "speak", "text": next(lines), "tool": "none"}

        pet.conversation.speaker = ConfirmSpeaker()
        pet.conversation.chat = AskChat()
        now = time_mod.monotonic()
        cont = continuous_monotonic()

        # 1. Hardware camera consent revoke cancels a confirmed bid neutrally before expiry.
        await pet._speak(
            "robot-01", SceneChange("person", "Person at desk", 1.0), 1,
            offered_at=now, offered_continuous_at=cont,
            camera_derived=True, camera_consent_generation=consent_gen,
        )
        bid_cam = pet.proactive_bids.active_bid_for_robot("robot-01")
        st0 = pet.states["robot-01"]
        assert bid_cam is not None and bid_cam.delivery_confirmed is True, (
            st0.last_error, st0.last_initiative_suppression, st0.spoken,
        )
        settings.voice_vision_tools_enabled = False
        assert settings.camera_consent_generation > consent_gen
        assert pet.sweep_proactive_bids(now + 120.0) == 0
        assert bid_cam.finalized is True
        assert pet.proactive_bids.streak("robot-01", "person") == 0

        # 2. Live /v1/pet/robot-01/omni-heard attributes explicit decline & engagement.
        settings.voice_vision_tools_enabled = True
        now2 = time_mod.monotonic()
        cont2 = continuous_monotonic()
        pet._group_last_spoken = -math.inf
        await pet._speak(
            "robot-01", SceneChange("person", "User returned", 1.0), 1,
            offered_at=now2, offered_continuous_at=cont2,
            camera_derived=False,
        )
        assert pet.proactive_bids.active_bid_for_robot("robot-01") is not None
        now_us = int(time_mod.monotonic() * 1_000_000)
        tool_headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
        resp = client.post(
            "/v1/pet/robot-01/omni-heard",
            headers=tool_headers,
            json={
                "event_id": "omni_" + "a" * 12 + "_" + "1" * 20,
                "transcript": "Not now, leave me alone.",
                "accepted_at_us": now_us,
                "audio_committed_at_us": now_us,
                "voice_turn_generation": 1,
            },
        )
        assert resp.status_code == 200
        assert pet.proactive_bids.streak("robot-01", "person") == 1
        assert pet.proactive_bids.active_bid_for_robot("robot-01") is None

        # Clear temporary block and confirm live engagement via /omni-heard recovers streak.
        pet.proactive_bids._blocked_until.clear()
        pet.proactive_bids._fleet_blocked_until = -math.inf
        pet._group_last_spoken = -math.inf
        now3 = time_mod.monotonic()
        cont3 = continuous_monotonic()
        await pet._speak(
            "robot-01", SceneChange("person", "User waved", 1.0), 1,
            offered_at=now3, offered_continuous_at=cont3,
            camera_derived=False,
        )
        now3_us = int(time_mod.monotonic() * 1_000_000)
        resp2 = client.post(
            "/v1/pet/robot-01/omni-heard",
            headers=tool_headers,
            json={
                "event_id": "omni_" + "a" * 12 + "_" + "2" * 20,
                "transcript": "Sure, tell me what you see.",
                "accepted_at_us": now3_us,
                "audio_committed_at_us": now3_us,
                "voice_turn_generation": 1,
            },
        )
        assert resp2.status_code == 200
        assert pet.proactive_bids.streak("robot-01", "person") == 0
        assert pet.proactive_bids.active_bid_for_robot("robot-01") is None
