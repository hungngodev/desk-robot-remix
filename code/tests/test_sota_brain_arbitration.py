"""SOTA brain arbitration, interruptibility, backoff, visual dedup and claim grant tests."""
from __future__ import annotations

import asyncio
import json
import math
import time
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace

import httpx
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
    qualitative_claim_rejection,
)
from desk_robot.conversation import Conversation
from desk_robot.conversation_consent import GroupContextConsent
from desk_robot.memory import MemoryStore
from desk_robot.multimodal import CameraFrameHub, MultimodalOrchestrator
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
    assert focused.allows_proactive_output() is True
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
    ) == (True, "uncertain_receptivity_advisory")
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

    from desk_robot.proactive_brain import BrainDecision

    class GatedChat:
        def __init__(self):
            self.replies = 0

        async def decide(self, _context, _available_tools, *, turn_generation=0):
            entered_gen.set()
            await release_gen.wait()
            return BrainDecision(
                action="speak",
                text="Look at that key!",
                mood="none",
                turn_generation=turn_generation,
            )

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
        # 1. deep_focus is advisory only, so peer selection keeps robot-02 eligible.
        await pet.set_deep_focus("robot-02", True)
        peer = pet._social_peer("robot-01", "key", time.monotonic())
        assert peer == "robot-02"
        await pet.set_deep_focus("robot-03", True)
        assert pet._social_peer("robot-01", "key", time.monotonic()) == "robot-02"

        # 2. Exempt battery_low speech survives set_deep_focus on source robot!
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
    tracker = ProactiveBidTracker(idle_decay_interval_s=3600.0, backoff_enabled=True)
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
    fresh = ProactiveBidTracker(backoff_enabled=True)
    assert fresh.import_metadata(meta, wall_now=50060.0, mono_now=200.0) is True
    assert fresh.streak("robot-01", "scene") == 5
    bad_meta = {"version": 1, "exported_wall_at": 50000.0, "fleet_streak": 0,
                "fleet_remaining_s": 0.0, "pets": [{"robot_id": "", "category": "x"}]}
    fresh_before = ProactiveBidTracker(backoff_enabled=True)
    assert fresh_before.import_metadata(bad_meta, wall_now=50010.0, mono_now=10.0) is False
    assert fresh_before._fleet_streak == 0


@pytest.mark.parametrize("field", [
    "exported_wall_at", "fleet_remaining_s", "remaining_s", "max_age_s",
    "fleet_idle_elapsed_s", "idle_elapsed_s",
])
@pytest.mark.parametrize("invalid", [
    10**400, True, math.nan, math.inf, -math.inf, "1", None, -1,
], ids=["unrepresentable", "boolean", "nan", "inf", "-inf", "string", "null", "negative"])
def test_backoff_restore_rejects_bad_numbers_without_mutating_state(field, invalid):
    tracker = ProactiveBidTracker(backoff_enabled=True)
    payload = {
        "version": 1, "exported_wall_at": 50000.0, "fleet_streak": 2,
        "fleet_remaining_s": 100.0,
        "pets": [{"robot_id": "robot-01", "category": "scene", "streak": 2,
                  "remaining_s": 100.0}],
    }
    assert tracker.import_metadata(payload, wall_now=50000.0, mono_now=200.0)
    before = tracker.export_metadata(wall_now=50000.0, mono_now=200.0)
    # A partial restore must be distinguishable from the live tracker.
    payload["fleet_remaining_s"] = 300.0
    payload["pets"][0]["remaining_s"] = 200.0
    payload["pets"].append({
        "robot_id": "robot-02", "category": "touch", "streak": 1,
        "remaining_s": 60.0, "idle_elapsed_s": 30.0,
    })
    kwargs = {"wall_now": 50000.0, "mono_now": 200.0}
    control = ProactiveBidTracker(backoff_enabled=True)
    assert control.import_metadata(payload, **kwargs)
    assert control.export_metadata(**kwargs) != before
    if field == "max_age_s":
        kwargs[field] = invalid
    elif field in ("remaining_s", "idle_elapsed_s"):
        payload["pets"][1][field] = invalid
    else:
        payload[field] = invalid
    assert tracker.import_metadata(payload, **kwargs) is False
    assert tracker.export_metadata(wall_now=50000.0, mono_now=200.0) == before


def test_backoff_restore_accepts_zero_age_limit_and_exact_duration_bound():
    tracker = ProactiveBidTracker(backoff_enabled=True)
    payload = {
        "version": 1, "exported_wall_at": 50000, "fleet_streak": 2,
        "fleet_remaining_s": 1800,
        "pets": [{"robot_id": "robot-01", "category": "scene", "streak": 2,
                  "remaining_s": 1800}],
    }
    assert tracker.import_metadata(payload, wall_now=50000, mono_now=200, max_age_s=0)
    assert tracker.blocked_reason("robot-01", "scene", 1999) is not None
    assert tracker.blocked_reason("robot-01", "scene", 2000) is None
    assert not tracker.import_metadata(payload, wall_now=50001, mono_now=201, max_age_s=0)


@pytest.mark.parametrize("interval", [3600, 900])
@pytest.mark.parametrize("field", ["fleet_idle_elapsed_s", "idle_elapsed_s", "snapshot_age"])
def test_restart_idle_limits_are_inclusive_and_independent(interval, field):
    tracker = ProactiveBidTracker(idle_decay_interval_s=interval, backoff_enabled=True)
    for _ in range(5):
        tracker.record_decline("A", "scene", 0)
        tracker.record_decline("B", "person", 0)
    saved = tracker.export_metadata(wall_now=0, mono_now=0)
    limit = interval * 5
    for age, streak in ((math.nextafter(limit, 0), 1), (limit, 0),
                        (math.nextafter(limit, math.inf), None)):
        wall = age if field == "snapshot_age" else 0
        if field != "snapshot_age":
            target = saved if field == "fleet_idle_elapsed_s" else saved["pets"][1]
            target[field] = age
        if streak is None:
            tracker.record_decline("C", "touch", 0)
            before = tracker.export_metadata(wall_now=wall, mono_now=0)
            assert not tracker.import_metadata(saved, wall_now=wall, mono_now=0)
            assert tracker.export_metadata(wall_now=wall, mono_now=0) == before
            continue
        assert tracker.import_metadata(saved, wall_now=wall, mono_now=0)
        assert tracker._fleet_streak == (5 if field == "idle_elapsed_s" else streak)
        assert tracker.streak("B", "person") == (5 if field == "fleet_idle_elapsed_s" else streak)


def test_visual_recurring_region_nuisance():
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


def test_claim_scoped_evidence_grant_blocks_hallucinations_keeps_metaphor():
    """#235: qualitative charge/distance/memory-as-sight claims fenced without breaking idioms."""
    assert qualitative_claim_rejection(
        "My charge is getting low.", None,
        now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=5,
    ) == "unverified_or_contradictory_battery_claim"
    assert qualitative_claim_rejection(
        "My social battery is getting low today!", None,
        now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=5,
    ) is None
    low_grant = EvidenceClaimGrant(
        robot_id="robot-01", evidence_id="ev-1", kind="aux_status",
        source_boot=1, acquisition_id=2, acquired_at=9.0, field_expires_at=12.0,
        consent_epoch=1, logical_turn_id=5, qualified=True,
        measured_fields={"soc_centi": 1200, "battery_low": True},
    )
    assert qualitative_claim_rejection(
        "My charge is getting low.", low_grant,
        now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=5,
    ) is None
    for state in ("critical", "empty", "dead", "depleted", "completely drained"):
        assert qualitative_claim_rejection(
            f"My battery is {state}.", low_grant,
            now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=5,
        ) == "unverified_or_contradictory_battery_claim"
    assert qualitative_claim_rejection(
        "The cup is 15 cm away from me.", low_grant,
        now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=5,
    ) == "unverified_distance_claim"
    mem_grant = EvidenceClaimGrant(
        robot_id="robot-01", evidence_id="mem-1", kind="memory",
        source_boot=None, acquisition_id=1, acquired_at=9.0, field_expires_at=20.0,
        consent_epoch=1, logical_turn_id=5, qualified=True, measured_fields={},
    )
    for opening in ("I can see", "I'm seeing", "I’m seeing", "I am seeing"):
        assert qualitative_claim_rejection(
            f"{opening} the red mug right now.", mem_grant,
            now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=5,
        ) == "unverified_visual_claim"
    for opening in ("I've grabbed", "I’ve grabbed", "I have grabbed"):
        assert qualitative_claim_rejection(
            f"{opening} the red mug.", mem_grant,
            now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=5,
        ) == "unverified_physical_action_claim"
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


@pytest.mark.parametrize("case", [
    "unknown", "foreign", "category", "stale", "declined", "engaged", "cancelled", "expired",
])
def test_b02_engagement_only_settles_the_matching_open_bid(case):
    tracker = ProactiveBidTracker(backoff_enabled=True)
    owner, peer = "robot-01", "robot-02"
    for robot in (owner, peer):
        tracker.record_decline(robot, "scene", 9.0)
        tracker.record_decline(robot, "scene", 10.0)
        tracker.record_bid(
            bid_id=robot + ":bid", robot_id=robot, category="scene", generation=2,
            response_seeking=True, delivery_confirmed=True, voice_monitored=True,
            user_present=True, issued_at=11.0, response_window_s=30.0 if robot == owner else 60.0,
        )
    bid = tracker.active_bid_for_robot(owner)
    other = tracker.active_bid_for_robot(peer)
    assert bid and other
    assert tracker._fleet_streak == 4
    assert tracker.streak(owner, "scene") == tracker.streak(peer, "scene") == 2

    if case == "declined":
        assert tracker.record_decline(
            owner, "scene", 12.0, bid_id=bid.bid_id, current_generation=2,
        ) > 0
    elif case == "engaged":
        assert tracker.record_engagement(owner, "scene", bid_id=bid.bid_id, current_generation=2)
        assert tracker.streak(owner, "scene") == 1 and tracker.streak(peer, "scene") == 2
        assert tracker._fleet_streak == 3 and tracker._fleet_blocked_until == -math.inf
        assert tracker._blocked_until == {(owner, "scene"): -math.inf, (peer, "scene"): 250.0}
    elif case == "cancelled":
        assert tracker.cancel_neutral(bid.bid_id)
    elif case == "expired":
        assert tracker.finalize_unanswered(bid.bid_id, 41.0, current_generation=2)

    closed = case in {"declined", "engaged", "cancelled", "expired"}
    assert bid.finalized is closed
    # Snapshot the records too: mutating a bid in place must not change the expected state.
    before = deepcopy(vars(tracker))
    assert tracker.record_engagement(
        peer if case == "foreign" else owner, "touch" if case == "category" else "scene",
        bid_id="unknown" if case == "unknown" else bid.bid_id,
        current_generation=1 if case == "stale" else 2,
    ) is False
    assert vars(tracker) == before
    assert tracker.active_bid_for_robot(owner) is (None if closed else bid)
    assert tracker.active_bid_for_robot(peer) is other


@pytest.mark.parametrize("poll", [None, "robot-01", "robot-02"])
@pytest.mark.parametrize("outcome", ["decline", "unanswered", "unverified"])
def test_bid_recovery_is_independent_of_who_was_polled(poll, outcome):
    tracker = ProactiveBidTracker(backoff_enabled=True)
    owner, peer = "robot-01", "robot-02"
    for stamp in (100, 300):
        tracker.record_decline(owner, "person", stamp)
    tracker.record_bid(
        bid_id="question", robot_id=owner, category="person", generation=1,
        response_seeking=True, delivery_confirmed=outcome != "unverified",
        voice_monitored=True, user_present=True, issued_at=3890,
    )
    if poll:
        assert tracker.blocked_reason(poll, "person", 3901) is None
    if outcome == "decline":
        at = 3910
        assert tracker.record_decline(owner, "person", at, bid_id="question") == 240
    else:
        at = 3950
        assert tracker.finalize_unanswered(
            "question", at, current_generation=1,
        ) is (outcome == "unanswered")
    if outcome != "unverified":
        assert tracker.blocked_reason(owner, "person", at + 239) == "proactive_bid_backoff"
        assert tracker.blocked_reason(peer, "scene", at + 239) == "proactive_fleet_backoff"
    for robot in (owner, peer):
        assert tracker.blocked_reason(robot, "person", at + 240) is None
    assert tracker.streak(owner, "person") == (1 if outcome == "unverified" else 2)


@pytest.mark.parametrize("start, interval, steps", [(0.01, 3600, 5), (1000, 0.1, 3)])
def test_fractional_boundaries_match_with_or_without_polls(start, interval, steps):
    sparse = ProactiveBidTracker(idle_decay_interval_s=interval, backoff_enabled=True)
    polled = ProactiveBidTracker(idle_decay_interval_s=interval, backoff_enabled=True)
    for tracker in (sparse, polled):
        for _ in range(5):
            tracker.record_decline("robot-01", "person", start)
    for i in range(1, steps):
        polled.blocked_reason("robot-01", "person", start + i * interval)
    stamp = start + steps * interval
    assert sparse.record_decline("robot-01", "person", stamp) == polled.record_decline(
        "robot-01", "person", stamp,
    )


def test_irregular_polls_keep_unused_idle_time_across_restart():
    tracker = ProactiveBidTracker(backoff_enabled=True)
    for stamp in (100, 300, 600):
        tracker.record_decline("robot-01", "person", stamp)
    assert tracker.blocked_reason("robot-01", "person", 6000) is None
    saved = tracker.export_metadata(wall_now=10_000, mono_now=6000)
    assert saved["pets"][0]["idle_elapsed_s"] == saved["fleet_idle_elapsed_s"] == 1800
    restarted = ProactiveBidTracker(backoff_enabled=True)
    assert restarted.import_metadata(saved, wall_now=10_000, mono_now=6000)
    for current in (tracker, restarted):
        for stamp, streak in ((7799, 2), (7800, 1), (7800, 1), (7801, 1)):
            assert current.blocked_reason("robot-01", "person", stamp) is None
            assert current.streak("robot-01", "person") == streak
            state = current.export_metadata(wall_now=12_000, mono_now=stamp)
            assert state["fleet_streak"] == streak
        assert current.record_decline("robot-01", "person", 7801) == 240


@pytest.mark.parametrize("saved_at, elapsed, expected", [
    (2700 + 1 / 2048, 3600, 3),
    (2700 - 1 / 2048, 3600 - 1 / 4096, 4),
])
def test_fractional_save_keeps_decline_boundary(saved_at, elapsed, expected):
    # Binary fractions isolate the save's rounding from clock arithmetic.
    live = ProactiveBidTracker(backoff_enabled=True)
    for stamp in (100, 1100, 2100, 3100):
        live.record_decline("robot-01", "person", stamp)
    saved = live.export_metadata(wall_now=10_000 + saved_at, mono_now=3100 + saved_at)
    restored = ProactiveBidTracker(backoff_enabled=True)
    assert restored.import_metadata(json.loads(json.dumps(saved)), wall_now=13_200, mono_now=50)

    for bids, now in ((live, 3100 + elapsed), (restored, 50 + elapsed - 3200)):
        wait = bids.record_decline("robot-01", "person", now)
        assert wait == backoff_seconds(expected)
        assert bids.blocked_reason("robot-02", "scene", now + wait - 1) == "proactive_fleet_backoff"
        assert bids.blocked_reason("robot-02", "scene", now + wait) is None


@pytest.mark.parametrize("interval", [0, -1, False, True, math.inf, math.nan])
def test_idle_decay_requires_a_positive_finite_interval(interval):
    with pytest.raises(ValueError):
        ProactiveBidTracker(idle_decay_interval_s=interval)


def test_streak_recovery_does_not_shorten_an_active_cooldown():
    tracker = ProactiveBidTracker(idle_decay_interval_s=0.1, backoff_enabled=True)
    tracker.record_decline("robot-01", "person", 0)
    assert tracker.blocked_reason("robot-01", "person", 0.1) == "proactive_bid_backoff"
    assert tracker.streak("robot-01", "person") == 0
    assert tracker.blocked_reason("robot-02", "person", 119) == "proactive_fleet_backoff"
    assert tracker.blocked_reason("robot-01", "person", 120) is None


def test_b02_proactive_bid_tracker_identity_scope_and_restart_idle_decay():
    """DRX-2392 / #340: enforce bid identity/generation scope and restart idle decay."""
    tracker = ProactiveBidTracker(idle_decay_interval_s=3600.0, backoff_enabled=True)
    tracker.record_bid(
        bid_id="b1", robot_id="robot-01", category="scene", generation=2,
        response_seeking=True, delivery_confirmed=True, voice_monitored=True,
        user_present=True, issued_at=100.0, response_window_s=30.0,
    )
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
    restored = ProactiveBidTracker(idle_decay_interval_s=3600.0, backoff_enabled=True)
    # 700 s offline -> 3700 s total idle -> decays streak 2 -> 1 cleanly!
    assert restored.import_metadata(meta, wall_now=10_700.0, mono_now=50.0) is True
    assert restored.streak("robot-01", "scene") == 1
    assert restored.active_bid_for_robot("robot-01") is None
    result = restored.export_metadata(wall_now=10_700, mono_now=50)
    assert result["fleet_streak"] == 1
    assert result["fleet_idle_elapsed_s"] == result["pets"][0]["idle_elapsed_s"] == 100


@pytest.mark.parametrize("saved_at", [3000, 3001])
async def test_save_timing_preserves_fleet_history(fleet, tmp_path, monkeypatch, saved_at):
    now = saved_at
    monkeypatch.setattr("desk_robot.pet.time", SimpleNamespace(
        monotonic=lambda: now, time=lambda: 10_000 + now,
    ))
    fleet.mode = "hardware"
    fleet.memory_dir = tmp_path
    pet = PetController(fleet, {}, None, None, None)
    pet.proactive_bids._backoff_enabled = True
    for stamp in (100, 300, 700, 1300, 2400):
        pet.proactive_bids.record_decline("robot-01", "person", stamp)
    pet._write_fleet_cooldowns_sync(*pet._build_fleet_cooldown_payload())

    now = 6601
    restarted = PetController(fleet, {}, None, None, None)
    restarted.proactive_bids._backoff_enabled = True
    try:
        for bids in (pet.proactive_bids, restarted.proactive_bids):
            assert bids.blocked_reason("robot-01", "person", now) is None
            assert bids.streak("robot-01", "person") == bids._fleet_streak == 4
            wait = bids.record_decline("robot-01", "person", now)
            assert wait == backoff_seconds(4)
            before = math.nextafter(now + wait, 0)
            assert bids.blocked_reason("robot-02", "scene", before) == "proactive_fleet_backoff"
            assert bids.blocked_reason("robot-02", "scene", now + wait) is None
    finally:
        await restarted.close()
        await pet.close()


@pytest.mark.parametrize("recovered_count", [31, 32])
@pytest.mark.parametrize("recovery", ["engagement", "idle"])
async def test_fleet_restart_preserves_live_backoff_after_recovered_pairs(
    fleet, tmp_path, monkeypatch, recovered_count, recovery,
):
    now = 31_000.0  # Allow even a full fleet streak to decay before the live pair.
    monkeypatch.setattr("desk_robot.pet.time", SimpleNamespace(
        monotonic=lambda: now, time=lambda: 10_000 + now,
    ))
    fleet.mode = "hardware"  # Select on-disk state; there are no devices in this test.
    fleet.memory_dir = tmp_path
    pet = PetController(fleet, {}, None, None, None)
    pet.proactive_bids._backoff_enabled = True
    ids = [robot.id for robot in fleet.robots]
    kinds = ("activity_reconsideration", "candy", "hand", "key",
             "object", "person", "scene", "whistle")
    earlier_pairs = [(rid, category) for rid in ids[:-1] for category in kinds]
    assert len(earlier_pairs) == 32

    try:
        tracker = pet.proactive_bids
        for index, (rid, category) in enumerate(earlier_pairs[:recovered_count]):
            stamp = 100.0 + 400.0 * index
            tracker.record_decline(rid, category, stamp)
            if recovery == "engagement":
                assert tracker.record_engagement(rid, category)
                assert tracker.streak(rid, category) == 0
        owner = ids[-1]
        tracker.record_decline(owner, "person", now - 300)
        assert tracker.record_decline(owner, "person", now) == 240
        assert tracker.blocked_reason(owner, "person", now) == "proactive_bid_backoff"
        pet._write_fleet_cooldowns_sync(*pet._build_fleet_cooldown_payload())
    finally:
        await pet.close()

    now += 30
    restarted = PetController(fleet, {}, None, None, None)
    restarted.proactive_bids._backoff_enabled = True
    try:
        restored = restarted.proactive_bids
        assert restored._fleet_streak == 2
        assert restored.blocked_reason(ids[0], "person", now) == "proactive_fleet_backoff"
        assert restored.blocked_reason(owner, "person", now) == "proactive_bid_backoff"
        assert restored.streak(owner, "person") == 2
        assert restored.blocked_reason(owner, "person", now + 210) is None
        assert restored.record_decline(owner, "person", now + 210) == 480
    finally:
        await restarted.close()


@pytest.mark.asyncio
async def test_b02_pet_controller_live_proactive_bid_lifecycle_and_restart(
    fleet, tmp_path, monkeypatch,
):
    """B02 (#340/#281): full candidate -> transmit -> playback/response/revoke/restart."""
    import time as time_mod
    from contextlib import asynccontextmanager

    from desk_robot import pet as pet_module
    from desk_robot import pet_brain as pet_brain_module
    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.pet import PetController, SceneChange
    from desk_robot.proactive_brain import BrainDecision
    from desk_robot.simulator import SimulatedScene, SimulatedSpeaker

    clock = [1000.0]
    wall = [50_000.0]
    monkeypatch.setattr(pet_module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(pet_module.time, "time", lambda: wall[0])
    monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: clock[0])
    monkeypatch.setattr(pet_brain_module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(pet_brain_module.time, "time", lambda: wall[0])
    monkeypatch.setattr(pet_brain_module, "continuous_monotonic", lambda: clock[0])

    reply_text = [""]
    block_floor = [False]

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            if not reply_text[0]:
                return BrainDecision(action="silence", turn_generation=turn_generation)
            return BrainDecision(
                action="speak", text=reply_text[0], turn_generation=turn_generation,
            )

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

        # A new frame isn't evidence anyone was there to hear an unrelated question.
        clock[0] += 500.0
        state.last_scene_frame_at = clock[0]
        reply_text[0] = "Would you like a desk update?"
        speaker._confirm_playback = True
        await pet._reconsider_activity()
        task = pet._speech_tasks.get("robot-01")
        assert task is not None
        await task
        bid = pet.proactive_bids.active_bid_for_robot("robot-01")
        assert bid is not None and bid.delivery_confirmed and bid.response_seeking
        clock[0] += 60.0
        assert pet.sweep_proactive_bids(clock[0]) == 0
        assert bid.finalized and not pet.proactive_bids.has_persisted_state()

        # 5. Verified playback + NO response -> advances backoff once (120s) and blocks P3.
        clock[0] += 5.0
        reply_text[0] = "Need a quick desk check?"
        speaker._confirm_playback = True
        await pet._speak(
            "robot-01", SceneChange("person", "Back at desk", 1.0), 1,
            offered_at=clock[0], offered_continuous_at=clock[0],
        )
        bid_ignored = pet.proactive_bids.active_bid_for_robot("robot-01")
        assert bid_ignored is not None
        assert bid_ignored.delivery_confirmed is True
        clock[0] += 60.0
        pet.proactive_bids.set_backoff_enabled(True, robot_id="robot-01")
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
        live_bid = pet.proactive_bids.active_bid_for_robot("robot-01")
        assert live_bid is not None and live_bid.issued_at == clock[0]
        assert pet.observe_human_response(
            "robot-01", "Not now, thanks.", now=clock[0] - 1.0,
        ) is None
        assert pet.proactive_bids.active_bid_for_robot("robot-01") is live_bid
        assert pet.proactive_bids.streak("robot-01", "person") == 0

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
        restarted.proactive_bids.set_backoff_enabled(True, robot_id="robot-01")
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


@pytest.mark.parametrize("pending_stage", ["model", "speaker"])
@pytest.mark.asyncio
async def test_feedback_waits_for_bid_transmission(fleet, tmp_path, monkeypatch, pending_stage):
    from desk_robot.pet import continuous_monotonic
    from desk_robot.proactive_brain import BrainDecision
    from desk_robot.simulator import SimulatedScene

    rid = "robot-01"
    pending = asyncio.Event()
    release_pending = asyncio.Event()
    accounting = asyncio.Event()
    release_accounting = asyncio.Event()
    model_silent = pending_stage == "model"

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            if model_silent:
                pending.set()
                await release_pending.wait()
                return BrainDecision(action="silence", turn_generation=turn_generation)
            return BrainDecision(
                action="speak",
                text="Want me to check the desk?",
                turn_generation=turn_generation,
            )

    class Speaker(SimulatedSpeaker):
        async def say(self, robot, text, *, permission_check=None, utterance_id=None):
            if pending_stage == "speaker":
                pending.set()
                await release_pending.wait()
            await super().say(
                robot, text, permission_check=permission_check, utterance_id=utterance_id,
            )

    async def hold_accounting(*args, **kwargs):
        accounting.set()
        await release_accounting.wait()

    memory = MemoryStore(tmp_path / "memory", [r.id for r in fleet.robots])
    speaker = Speaker()
    conversation = Conversation(fleet, Chat(), speaker, memory=memory)
    pet = PetController(fleet, {}, conversation, memory, SimulatedScene())
    pet.voice_monitor_ready = True
    pet.states[rid].enabled, pet.states[rid].generation = True, 1
    monkeypatch.setattr(pet, "_persist_transmitted_proactive_speech", hold_accounting)

    def offer():
        return asyncio.create_task(pet._speak(
            rid, SceneChange("person", "Someone came to the desk", 1.0), 1,
            offered_at=time.monotonic(), offered_continuous_at=continuous_monotonic(),
        ))

    speech = offer()
    try:
        await asyncio.wait_for(pending.wait(), 2)
        candidate = pet.proactive_bids.active_bid_for_robot(rid)
        assert candidate is not None and candidate.transmitted_at is None
        capture_at = time.monotonic()
        assert pet.observe_human_response(rid, "Not now", now=capture_at) is None
        assert pet.observe_human_response(rid, "Would you check?", bid_id=candidate.bid_id) is None
        assert not pet.confirm_proactive_delivery(rid, bid_id=candidate.bid_id, now=capture_at)
        assert not speaker.spoken
        assert not pet.proactive_bids.has_persisted_state()
        release_pending.set()
        if model_silent:
            await asyncio.wait_for(speech, 2)
            assert candidate.outcome_reason == "not_transmitted"
            assert not pet.proactive_bids.has_persisted_state()
            model_silent = False
            speech = offer()

        await asyncio.wait_for(accounting.wait(), 2)
        transmitted = pet.proactive_bids.active_bid_for_robot(rid)
        assert transmitted is not None and transmitted.transmitted_at > capture_at
        assert not transmitted.delivery_confirmed and len(speaker.spoken) == 1
        # The source timestamp, not receipt arrival or the recording await,
        # controls attribution. Verified playback remains a separate signal.
        assert pet.observe_human_response(rid, "Not now", now=capture_at) is None
        assert pet.observe_human_response(rid, "Not now") == "decline"
        assert pet.proactive_bids.streak(rid, "person") == 1
        assert pet.observe_human_response(rid, "Not now", bid_id=transmitted.bid_id) is None
    finally:
        release_pending.set()
        release_accounting.set()
        await asyncio.wait_for(speech, 2)
        await pet.close()


@pytest.mark.parametrize(
    "retirement",
    [
        "release_held",
        "late_feedback",
        "stop_then_bad_release",
        "optional_clock_error",
        "optional_clock_nan",
    ],
)
@pytest.mark.asyncio
async def test_bid_feedback_uses_bridge_send_before_lease_release(
    fleet, tmp_path, monkeypatch, retirement,
):
    from unittest.mock import patch

    from desk_robot import pet as pet_module
    from desk_robot import pet_brain as pet_brain_module
    from desk_robot.pet import continuous_monotonic
    from desk_robot.proactive_brain import BrainDecision
    from desk_robot.simulator import SimulatedScene
    from desk_robot.speech_adapters import KokoroHeadSpeaker
    from fastapi import FastAPI
    from fastapi.responses import Response

    rid = "robot-01"
    fleet.robot(rid).device_id = "test-head"
    monkeypatch.setenv(fleet.speech_bridge_token_env, "b" * 40)
    lease_closing = asyncio.Event()
    release_lease = asyncio.Event()
    bridge_submissions = []
    interrupts = []
    release_responses = []
    clock_faults = []
    clock_unavailable = retirement in {"optional_clock_error", "optional_clock_nan"}
    app = FastAPI()

    @app.post("/v1/audio/speech")
    async def synthesize():
        return Response(content=b"RIFF-inert-test", media_type="audio/wav")

    @app.post("/speak")
    async def submit(payload: dict):
        bridge_submissions.append(payload["device_id"])
        return {"device_id": payload["device_id"], "transmitted": True,
                "physical_playback_verified": False}

    @app.post("/session")
    async def speaker_session(payload: dict):
        if payload["enabled"]:
            return {**payload, "expires_in_seconds": 10}
        lease_closing.set()
        await release_lease.wait()
        receipt = {**payload, "expires_in_seconds": 0}
        if retirement == "stop_then_bad_release":
            receipt["lease_id"] = "different-lease"
        release_responses.append(receipt["lease_id"])
        return receipt

    @app.post("/interrupt")
    async def interrupt(payload: dict):
        interrupts.append(payload["device_id"])
        return {
            "device_id": payload["device_id"],
            "interrupted": True,
            "head_flush_requested": True,
        }

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            return BrainDecision(
                action="speak", text="Want a desk update?", turn_generation=turn_generation,
            )

    memory = MemoryStore(tmp_path / "memory", [r.id for r in fleet.robots])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client:
        speaker = KokoroHeadSpeaker(fleet, client)
        conversation = Conversation(fleet, Chat(), speaker, memory=memory)
        if clock_unavailable:
            original_say = conversation.say_proactive

            def bad_sample():
                clock_faults.append(retirement)
                if retirement == "optional_clock_error":
                    raise OSError("optional bid clock unavailable")
                return float("nan")

            async def fail_optional_clock(*args, on_transmitted, **kwargs):
                def with_bad_sample():
                    # The authoritative permission and transport clocks still
                    # run normally. Fail only Pet's optional handoff sample.
                    with (
                        patch.object(pet_module, "time", SimpleNamespace(monotonic=bad_sample)),
                        patch.object(
                            pet_brain_module, "time", SimpleNamespace(monotonic=bad_sample),
                        ),
                    ):
                        on_transmitted()

                return await original_say(*args, on_transmitted=with_bad_sample, **kwargs)

            monkeypatch.setattr(conversation, "say_proactive", fail_optional_clock)
        pet = PetController(fleet, {}, conversation, memory, SimulatedScene())
        pet.voice_monitor_ready = True
        state = pet.states[rid]
        state.enabled, state.generation = True, 1
        speech = asyncio.create_task(pet._speak(
            rid, SceneChange("person", "Someone came to the desk", 1.0), 1,
            offered_at=time.monotonic(), offered_continuous_at=continuous_monotonic(),
        ))
        try:
            await asyncio.wait_for(lease_closing.wait(), 2)
            assert bridge_submissions == ["test-head"] and not speech.done()
            captured_at = time.monotonic()
            bid = pet.proactive_bids.active_bid_for_robot(rid)
            assert bid is not None and not bid.delivery_confirmed
            if clock_unavailable:
                assert bid.transmitted_at is None and clock_faults == [retirement]
                assert pet.observe_human_response(rid, "Not now", now=captured_at) is None
            else:
                assert bid.transmitted_at is not None and bid.transmitted_at <= captured_at

            if retirement == "release_held":
                assert pet.observe_human_response(rid, "Not now", now=captured_at) == "decline"
            elif retirement == "stop_then_bad_release":
                await conversation.stop()
                assert pet.observe_human_response(rid, "Not now") is None
                assert bid.finalized and not pet.proactive_bids.has_persisted_state()

            release_lease.set()
            await asyncio.wait_for(speech, 2)
            assert len(release_responses) == 1 and not interrupts
            if retirement == "late_feedback":
                assert pet.observe_human_response(rid, "Not now", now=captured_at) == "decline"
            if retirement == "stop_then_bad_release":
                assert speaker.lease_retirement_uncertain
                assert "release unconfirmed" in state.last_error
                assert not pet.proactive_bids.has_persisted_state()
            else:
                assert not speaker.lease_retirement_uncertain and state.last_error is None
                if clock_unavailable:
                    assert state.spoken == 1
                    assert not conversation.speaker_stop_unconfirmed
                    assert pet.observe_human_response(rid, "Not now") is None
                    assert not pet.proactive_bids.has_persisted_state()
                else:
                    assert pet.proactive_bids.streak(rid, "person") == 1
            assert not bid.delivery_confirmed
        finally:
            release_lease.set()
            await asyncio.wait_for(speech, 2)
            await pet.close()


def test_bid_feedback_ignores_pending_candidate_but_not_newer_sent_bid():
    tracker = ProactiveBidTracker()
    common = {
        "robot_id": "robot-01", "category": "person", "generation": 1,
        "response_seeking": True, "voice_monitored": True, "user_present": True,
    }
    prior = tracker.record_bid(bid_id="prior", issued_at=10.0, delivery_confirmed=True, **common)
    pending = tracker.record_bid(
        bid_id="pending", issued_at=20.0, delivery_confirmed=False, **common,
    )
    assert tracker.active_bid_for_robot("robot-01") is pending
    assert tracker.active_bid_for_robot("robot-01", feedback_at=21.0) is prior
    assert tracker.active_bid_for_robot("robot-01", bid_id="pending", feedback_at=21.0) is None
    pending.transmitted_at = 22.0
    assert tracker.active_bid_for_robot("robot-01", feedback_at=21.0) is None
    assert tracker.active_bid_for_robot("robot-01", feedback_at=22.0) is pending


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

    fleet.memory_dir = tmp_path / "mem"
    fleet.mode = "hardware"
    fleet.voice_vision_tools_enabled = True
    app = create_app(fleet)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        rt = app.state.runtime
        rt.coordinator.shutdown_stop_failures = {}
        from unittest.mock import AsyncMock

        rt.coordinator.close = AsyncMock()
        settings = rt.settings
        consent_gen = settings.camera_consent_generation
        rt._voice_turn_generations = {"robot-01": 1}
        pet = rt.pet
        pet.voice_monitor_ready = True
        for robot in ("robot-01", "robot-02"):
            pet.states[robot].enabled = True
            pet.states[robot].generation = 1

        sending, release, interrupted = asyncio.Event(), asyncio.Event(), asyncio.Event()
        release.set()

        class ConfirmSpeaker(SimulatedSpeaker):
            def __init__(self):
                super().__init__(confirm_playback=True)
                self.last_playback_confirmed = True
            supports_passive_speech_budget = True
            supports_permission_checks = True
            # This fixture supplies only a head-wide confirmation, not an utterance receipt.
            supports_utterance_correlation = False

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
                if not release.is_set():
                    sending.set()
                    await release.wait()
                self.spoken.append((robot.id, text))

            async def interrupt(self, robot):
                interrupted.set()

        lines = iter([
            "Want me to check your desk?",
            "Should I check your battery?",
            "Would you like a desk update?",
            "Want me to look for your keys?",
        ])

        from desk_robot.proactive_brain import BrainDecision

        class AskChat:
            async def decide(self, context, available_tools, *, turn_generation=0):
                return BrainDecision(
                    action="speak", text=next(lines), turn_generation=turn_generation,
                )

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

        # The simulator starts without the hardware route's live context owner.
        rt.multimodal = MultimodalOrchestrator(
            settings, rt.coordinator.heads, pet.scene, pet._vision_lock,
        )
        url = "/v1/pet/robot-01/omni-heard"
        tool_headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
        early_us = time_mod.monotonic_ns() // 1000
        early = {
            "native_turn": 0,
            "event_id": "omni_" + "a" * 12 + "_" + "0" * 20,
            "transcript": "Not now, leave me alone.",
            "accepted_at_us": early_us,
            "audio_committed_at_us": early_us,
            "voice_turn_generation": 1,
        }
        initial = await client.post(url, headers=tool_headers, json=early)
        assert initial.json()["ephemeral_context_added"] and not initial.json()["stored"]
        now2 = time_mod.monotonic()
        cont2 = continuous_monotonic()
        pet._group_last_spoken = -math.inf
        await pet._speak(
            "robot-01", SceneChange("person", "User returned", 1.0), 1,
            offered_at=now2, offered_continuous_at=cont2,
            camera_derived=False,
        )
        bid = pet.proactive_bids.active_bid_for_robot("robot-01")
        assert bid is not None and bid.issued_at > early_us / 1_000_000
        # A retry of the old refusal cannot settle the new question or teach backoff.
        replay = await client.post(url, headers=tool_headers, json=early)
        assert replay.status_code == 200 and not replay.json()["ephemeral_context_added"]
        assert pet.proactive_bids.active_bid_for_robot("robot-01") is bid
        assert not pet.proactive_bids.has_persisted_state()
        if pet._cooldown_persist_task is not None:
            await pet._cooldown_persist_task
        path = fleet.memory_dir / ".fleet_speech_cooldowns.json"
        assert "proactive_bids" not in json.loads(path.read_text())

        now_us = time_mod.monotonic_ns() // 1000
        resp = await client.post(url, headers=tool_headers, json={
            **early, "event_id": "omni_" + "a" * 12 + "_" + "1" * 20,
            "accepted_at_us": now_us, "audio_committed_at_us": now_us,
        })
        assert resp.status_code == 200 and resp.json()["ephemeral_context_added"]
        assert pet.proactive_bids.streak("robot-01", "person") == 1
        assert pet.proactive_bids.active_bid_for_robot("robot-01") is None

        # Clear temporary block and confirm live engagement via /omni-heard recovers streak.
        pet.proactive_bids._blocked_until.clear()
        pet.proactive_bids._fleet_blocked_until = -math.inf
        pet._group_last_spoken = -math.inf

        # Voice onset must retire in-flight speech without scoring it as a reply.
        release.clear()
        assert pet._consider_speech("robot-01", SceneChange("person", "At desk", 1.0), 1)
        try:
            await asyncio.wait_for(sending.wait(), timeout=2)
            pending = pet.proactive_bids.active_bid_for_robot("robot-01")
            assert pending is not None and not interrupted.is_set()
            await asyncio.wait_for(rt._on_voice_interrupt("robot-01", "speech_start"), timeout=2)
            assert interrupted.is_set() and pending.finalized
            assert pet.proactive_bids.streak("robot-01", "person") == 1
        finally:
            release.set()
        await rt._on_voice_interrupt("robot-01", "speech_end")

        # The answer below belongs to a fresh, completed question, not the interrupted one.
        pet._group_last_spoken = -math.inf
        now3 = time_mod.monotonic()
        cont3 = continuous_monotonic()
        await pet._speak(
            "robot-01", SceneChange("person", "User waved", 1.0), 1,
            offered_at=now3, offered_continuous_at=cont3,
            camera_derived=False,
        )
        current = pet.proactive_bids.active_bid_for_robot("robot-01")
        assert current is not None and current.delivery_confirmed

        async def saved_bids():
            if pet._cooldown_persist_task is not None:
                await pet._cooldown_persist_task
            path = fleet.memory_dir / ".fleet_speech_cooldowns.json"
            return json.loads(path.read_text()).get("proactive_bids")

        saved = await saved_bids()
        assert saved["fleet_streak"] == 1
        assert pet.observe_human_response("robot-02", "Yes", bid_id=current.bid_id) is None
        assert pet.observe_human_response("robot-01", "Yes", bid_id=pending.bid_id) is None
        assert await saved_bids() == saved
        assert pet.proactive_bids.active_bid_for_robot("robot-01") is current

        punctuation_us = time_mod.monotonic_ns() // 1000
        punctuation = await client.post(url, headers=tool_headers, json={
            **early, "native_turn": 0, "event_id": "omni_" + "a" * 12 + "_" + "3" * 20,
            "transcript": "… ?!_-",
            "accepted_at_us": punctuation_us, "audio_committed_at_us": punctuation_us,
        })
        assert punctuation.status_code == 200 and punctuation.json()["ephemeral_context_added"]
        assert pet.proactive_bids.active_bid_for_robot("robot-01") is current
        assert await saved_bids() == saved

        now3_us = int(time_mod.monotonic() * 1_000_000)
        resp2 = await client.post(
            "/v1/pet/robot-01/omni-heard",
            headers=tool_headers,
            json={
                "native_turn": 0,
                "event_id": "omni_" + "a" * 12 + "_" + "2" * 20,
                "transcript": "Yes, tell me now and remind me later.",
                "accepted_at_us": now3_us,
                "audio_committed_at_us": now3_us,
                "voice_turn_generation": 1,
            },
        )
        assert resp2.status_code == 200
        assert current.finalized and await saved_bids() is None
        assert pet.observe_human_response("robot-01", "Yes", bid_id=current.bid_id) is None
        assert await saved_bids() is None
        assert pet.proactive_bids.streak("robot-01", "person") == 0
        assert pet.proactive_bids.active_bid_for_robot("robot-01") is None


def _build_drx3218_native_harness(monkeypatch):
    """Load real desk_robot_native_omni wired to an isolated loopback bridge stub."""
    import importlib.util
    import sys
    from pathlib import Path
    from queue import Queue

    overlay_dir = Path(__file__).resolve().parents[1] / "laptop/server/overlay"
    monkeypatch.syspath_prepend(str(overlay_dir))
    for name in ("desk_robot_voice_intents", "desk_robot_native_omni"):
        monkeypatch.delitem(sys.modules, name, raising=False)

    locks: dict[str, asyncio.Lock] = {}
    fake_bridge = SimpleNamespace(
        connections={},
        robot_for_device=lambda dev: {"mac-01": "robot-01", "mac-02": "robot-02"}.get(dev),
        lease_stopping=False,
        lease_ids=frozenset({"mac-01"}),
        lease_until=10_000.0,
        speaker_locks=locks,
        speaker_lock_for=lambda dev: locks.setdefault(dev, asyncio.Lock()),
        interrupt_generation={"mac-01": 0, "mac-02": 0},
        _human_active=False,
        human_speech_active=lambda: fake_bridge._human_active,
        muted=lambda dev: dev == "mac-01",
    )
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", fake_bridge)
    spec = importlib.util.spec_from_file_location(
        "desk_robot_native_omni", overlay_dir / "desk_robot_native_omni.py",
    )
    omni = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "desk_robot_native_omni", omni)
    spec.loader.exec_module(omni)

    sent: list[tuple[str, object]] = []
    fail_stop = [False]

    def make_conn(dev_id: str):
        class Socket:
            async def send(self, payload):
                if isinstance(payload, str) and '"stop"' in payload and fail_stop[0]:
                    raise ConnectionError("simulated head stop timeout")
                sent.append((dev_id, payload))

        c = SimpleNamespace(
            device_id=dev_id,
            client_is_speaking=False,
            calling=False,
            tts=SimpleNamespace(tts_text_queue=Queue(), tts_audio_queue=Queue()),
            client_abort=False,
            conn_from_mqtt_gateway=False,
            client_listen_mode="realtime",
            device_aec_configured=True,
            device_aec_reference_healthy=True,
            session_id=f"sess-{dev_id}",
            websocket=Socket(),
            clearSpeakStatus=lambda: setattr(c, "client_is_speaking", False),
        )
        return c

    c1, c2 = make_conn("mac-01"), make_conn("mac-02")
    fake_bridge.connections["mac-01"] = c1
    fake_bridge.connections["mac-02"] = c2
    peer = omni.NativeOmniSession(
        c2, url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
        model="openbmb/MiniCPM-o-4_5", token="p" * 32,
    )
    omni._sessions["mac-02"] = peer
    return omni, fake_bridge, c1, c2, peer, sent, fail_stop


def _omit_proactive_age_checks(monkeypatch):
    """Remove the turn and native age limits while retaining source permissions."""
    from desk_robot.pet import ProactiveEvidence

    monkeypatch.setattr(ProactiveEvidence, "permitted", ProactiveEvidence.sources_current)
    monkeypatch.setattr(ProactiveEvidence, "speech_claim_deadline", lambda self, *, turn_id: None)


async def _run_drx3218_schedule(
    fleet, tmp_path, tokens, monkeypatch, *,
    seed: int,
    schedule: list[tuple[str, str]],
    mutant: str | None = None,
):
    """Execute one deterministic cross-module schedule and verify every step oracle."""
    import copy
    import json as json_mod
    import random
    from contextlib import asynccontextmanager

    from desk_robot import (
        api_native_omni_routes,
        attention,
        config,
        conversation,
        memory,
        multimodal,
        pet_brain,
        sleep_clock,
    )
    from desk_robot import pet as pet_module
    from desk_robot.api import create_app
    from desk_robot.proactive_brain import BrainDecision, ToolCall

    run_fleet = copy.deepcopy(fleet)

    # Advance evidence time only at the replay's barriers. The scheduler's
    # real timeouts still detect a stuck speaker or database worker.
    clocks = {"mono": time.monotonic(), "cont": sleep_clock.continuous_monotonic(),
              "wall": time.time()}
    clock = SimpleNamespace(**{
        **vars(time),
        "monotonic": lambda: clocks["mono"],
        "monotonic_ns": lambda: int(clocks["mono"] * 1_000_000_000),
        "time": lambda: clocks["wall"],
    })
    for module in (api_native_omni_routes, attention, config, conversation,
                   memory, multimodal, pet_module, pet_brain):
        monkeypatch.setattr(module, "time", clock)
    monkeypatch.setattr(
        sleep_clock, "continuous_monotonic_sample", lambda: (clocks["cont"], True),
    )

    omni, bridge, c1, c2, peer, sent, fail_stop = _build_drx3218_native_harness(monkeypatch)
    monkeypatch.setattr(omni, "time", clock)
    monkeypatch.setattr(omni, "continuous_monotonic", lambda: clocks["cont"])
    monkeypatch.setattr(bridge, "lease_until", clocks["mono"] + 10_000.0)

    if mutant == "omit_evidence_permitted":
        # The quantity receipt has its own age check, independent of the
        # turn's evidence and the native deadline. Omit all three for this mutant.
        _omit_proactive_age_checks(monkeypatch)
        monkeypatch.setattr(pet_brain, "_claim_quantity_current", lambda receipt, field: True)
    if mutant == "omit_peer_admission_veto":
        monkeypatch.setattr(omni, "_peer_has_active_higher_priority_work", lambda _dev: False)

    run_fleet.memory_dir = tmp_path / f"mem_{seed}"
    run_fleet.memory_dir.mkdir(parents=True, exist_ok=True)
    app = create_app(run_fleet)
    trace: list[tuple[object, ...]] = []
    tool_headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}

    # Keep lifespan and ASGI client on the active pytest-asyncio event loop.
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        rt = app.state.runtime
        rt.coordinator.shutdown_stop_failures = {}
        from unittest.mock import AsyncMock

        rt.coordinator.close = AsyncMock()
        settings = rt.settings
        settings.mode = "hardware"
        settings.voice_vision_tools_enabled = True
        settings.voice_memory_tools_enabled = True
        rt._voice_turn_generations = {"robot-01": 1, "robot-02": 1}
        pet = rt.pet
        rt.multimodal = MultimodalOrchestrator(
            settings, rt.coordinator.heads, pet.scene, pet._vision_lock,
        )
        pet.voice_monitor_ready = True
        state = pet.states["robot-01"]
        state.enabled, state.generation = True, 1

        fuel_seq = [0]
        event_id_seq = [0]
        barriers = {
            "chat_entered": asyncio.Event(),
            "chat_release": asyncio.Event(),
            "session_entered": asyncio.Event(),
            "session_release": asyncio.Event(),
            "send_entered": asyncio.Event(),
            "send_release": asyncio.Event(),
        }
        mode = {"tool": "aux_status", "phrase": "My battery is at 12%."}

        def now_mono() -> float:
            return pet_module.time.monotonic()

        def now_cont() -> float:
            return pet_module.continuous_monotonic()

        def next_asr_stamp_us() -> int:
            # A human reply follows the exact send/confirmation boundary,
            # even when both clocks are frozen between scheduled steps.
            clocks["mono"] += 0.001
            clocks["cont"] += 0.001
            return int(now_mono() * 1_000_000)

        async def controlled_aux_status():
            fuel_seq[0] += 1
            soc_pct = 12 + fuel_seq[0]
            return {
                "robot_id": "robot-01",
                "force": {"boot_id": 7},
                "proximity": {"boot_id": 7},
                "power": {
                    "fuel_valid": True, "fuel_seq": fuel_seq[0],
                    "fuel_age_ms": 0, "soc_centi": soc_pct * 100, "cell_mv": 3700,
                },
            }

        monkeypatch.setattr(
            pet.heads["robot-01"], "aux_status", controlled_aux_status, raising=False,
        )

        class GatedChat:
            async def decide(self, context, available_tools, *, turn_generation=0):
                if (
                    not context.get("tool_results")
                    and "inspect" in available_tools
                    and mode["tool"] == "aux_status"
                ):
                    return BrainDecision(
                        action="tool",
                        tool_calls=(
                            ToolCall(
                                call_id="aux1",
                                name="inspect",
                                arguments={"target": "aux_status"},
                                turn_generation=turn_generation,
                            ),
                        ),
                        turn_generation=turn_generation,
                    )
                barriers["chat_entered"].set()
                await barriers["chat_release"].wait()
                return BrainDecision(
                    action="speak", text=mode["phrase"], turn_generation=turn_generation,
                )

        class NativeReplaySpeaker(SimulatedSpeaker):
            supports_permission_checks = True
            supports_passive_speech_budget = True
            supports_claim_deadlines = True
            # The native replay exercises admission/STOP, not correlated playback ACKs.
            supports_utterance_correlation = False
            last_playback_confirmed = False

            @asynccontextmanager
            async def session(self, robots, *, passive=False):
                _ = robots
                barriers["session_entered"].set()
                await barriers["session_release"].wait()
                yield passive

            async def say(
                self, robot, text, *, permission_check=None,
                claim_deadline=None,
            ):
                _ = robot
                barriers["send_entered"].set()
                await barriers["send_release"].wait()

                def deadline_fresh() -> bool:
                    if claim_deadline is None:
                        return True
                    elapsed = max(
                        now_mono() - float(claim_deadline["started_mono"]),
                        now_cont() - float(claim_deadline["started_cont"]),
                    )
                    return float(claim_deadline["source_age_s"]) + elapsed < float(
                        claim_deadline["max_age_s"]
                    )

                if permission_check is not None and not permission_check():
                    raise RuntimeError("Replay permission revoked before native admission")
                if not deadline_fresh():
                    raise RuntimeError("Replay claim deadline expired before native admission")

                generation = bridge.interrupt_generation[c1.device_id]
                leased = await omni.begin_external_speech(c1, passive=True)
                if not leased:
                    raise RuntimeError("Native admission denied")
                try:
                    if not deadline_fresh():
                        raise RuntimeError("Replay claim expired before START")

                    async def deliver_start():
                        await c1.websocket.send(json_mod.dumps({"type": "tts", "state": "start"}))

                    await omni.send_external_tts_control(
                        c1, generation, deliver_start, pre_send_check=deadline_fresh,
                    )
                    await omni.record_external_passive_start(c1)
                    await omni.send_external_opus(
                        c1, b"opus-pkt-1", generation, pre_send_check=deadline_fresh,
                    )
                    self.spoken.append(("robot-01", text))
                finally:
                    stop_confirmed = False
                    try:
                        async def deliver_stop():
                            await c1.websocket.send(
                                json_mod.dumps({"type": "tts", "state": "stop"}),
                            )

                        await omni.send_external_tts_control(
                            c1, generation, deliver_stop, terminal=True,
                        )
                        stop_confirmed = True
                    finally:
                        await omni.end_external_speech(c1, stop_confirmed=stop_confirmed)

            async def interrupt(self, *_args, **_kwargs):
                return None

        if mutant == "bypass_neutral_finalization":
            def buggy_cancel(bid_id: str, reason: str = "neutral") -> bool:
                _ = reason
                bid = pet.proactive_bids._bids.get(bid_id)
                if bid is None or bid.finalized:
                    return False
                bid.finalized = True
                pet.proactive_bids._apply_penalty((bid.robot_id, bid.category), now_mono())
                return True

            monkeypatch.setattr(pet.proactive_bids, "cancel_neutral", buggy_cancel)

        speaker = NativeReplaySpeaker()
        pet.conversation.speaker = speaker
        pet.conversation.chat = GatedChat()

        def snapshot(step: str) -> None:
            bid = pet.proactive_bids.active_bid_for_robot("robot-01")
            trace.append((
                step,
                len(speaker.spoken),
                pet.memory.count("robot-01"),
                pet.memory.count("robot-02"),
                None if bid is None else (bid.bid_id, bid.delivery_confirmed, bid.finalized),
                pet.proactive_bids.streak("robot-01", "person"),
                pet.proactive_bids.streak("robot-02", "person"),
                omni._output_owner_unverified,
                omni._last_passive_speech_started_at != float("-inf"),
                state.generation,
                settings.camera_consent_generation,
            ))

        def assert_oracle(
            ctx: str, *,
            prior_spoken: int,
            prior_mem: int,
            prior_streak: int,
            peer_was_active: bool,
            expected_neutral: bool = False,
            fuel_was_expired: bool = False,
        ) -> None:
            diag = f"ctx={ctx} seed={seed} clocks={clocks} gen={state.generation} trace={trace}"
            assert pet.memory.count("robot-02") == 0, diag
            assert pet.proactive_bids.streak("robot-02", "person") == 0, diag
            if peer_was_active and mutant is None:
                # Passive P3 must never clear peer P2 or advance past it.
                assert peer._tool_speech_turn == peer._readonly_turn, diag
                assert len(speaker.spoken) == prior_spoken, diag
            if fuel_was_expired and mutant is None:
                assert len(speaker.spoken) == prior_spoken, diag
                assert pet.memory.count("robot-01") == prior_mem, diag
            if expected_neutral and mutant is None:
                assert pet.proactive_bids.streak("robot-01", "person") <= prior_streak, diag
            if not expected_neutral and mutant is None:
                assert len(speaker.spoken) == prior_spoken + 1, diag

        for round_idx, (scenario_kind, post_action) in enumerate(schedule):
            clocks["mono"] += 15.0
            clocks["cont"] += 15.0
            clocks["wall"] += 15.0
            pet._group_last_spoken = float("-inf")
            pet._social_last_started = float("-inf")
            omni._last_passive_speech_started_at = float("-inf")
            pet.proactive_bids._blocked_until.clear()
            pet.proactive_bids._fleet_blocked_until = float("-inf")
            for b in barriers.values():
                b.clear()
            settings.voice_vision_tools_enabled = True
            consent_gen = settings.camera_consent_generation

            topics = (
                "cobalt mug", "linen binder", "amber lamp", "silver pen", "velvet pouch",
                "walnut stand", "copper coaster", "slate ruler", "maple tray", "jade pebble",
                "canvas tote", "brass clip",
            )
            topic = topics[round_idx % len(topics)]
            if scenario_kind == "non_fuel_positive":
                mode["tool"] = "none"
                mode["phrase"] = f"Shall I inspect that {topic}?"
            else:
                mode["tool"] = "aux_status"
                mode["phrase"] = (
                    f"My battery reads {12 + fuel_seq[0] + 1}% near the {topic}; should I charge?"
                )

            state.generation += 1
            rt._voice_turn_generations["robot-01"] = state.generation
            prior_spoken = len(speaker.spoken)
            prior_mem = pet.memory.count("robot-01")
            prior_streak = pet.proactive_bids.streak("robot-01", "person")
            offered_mono, offered_cont = now_mono(), now_cont()

            speak_task = asyncio.create_task(pet._speak(
                "robot-01",
                SceneChange("person", "Person checking battery?", 0.99),
                state.generation,
                offered_at=offered_mono,
                offered_continuous_at=offered_cont,
                camera_derived=True,
                camera_consent_generation=consent_gen,
            ))
            wait_chat = asyncio.create_task(barriers["chat_entered"].wait())
            done_chat, _ = await asyncio.wait(
                {speak_task, wait_chat}, timeout=2, return_when=asyncio.FIRST_COMPLETED,
            )
            assert barriers["chat_entered"].is_set(), (
                f"Round {round_idx} chat_entered did not fire: done={done_chat} "
                f"err={state.last_error} sup={state.last_initiative_suppression}"
            )
            snapshot(f"r{round_idx}:chat_entered:{scenario_kind}")

            barriers["chat_release"].set()

            wait_sess = asyncio.create_task(barriers["session_entered"].wait())
            await asyncio.wait(
                {speak_task, wait_sess}, timeout=2, return_when=asyncio.FIRST_COMPLETED,
            )
            assert barriers["session_entered"].is_set(), (
                f"Round {round_idx} session_entered did not fire: "
                f"err={state.last_error} sup={state.last_initiative_suppression}"
            )
            snapshot(f"r{round_idx}:session_entered")

            # Advance clock or inject contention during speaker acquisition.
            peer_active = False
            expected_neutral = scenario_kind not in {
                "fresh_fuel", "fuel_before_expiry", "non_fuel_positive",
            }
            fuel_expired = scenario_kind in {
                "fuel_exact_expiry", "fuel_after_expiry", "fuel_suspend_only",
            }
            if scenario_kind == "peer_p2":
                peer._tool_speech_turn = peer._readonly_turn
                peer_active = True
            elif scenario_kind == "p1_vad":
                bridge._human_active = True
            elif scenario_kind == "consent_revoke":
                settings.voice_vision_tools_enabled = False
            elif scenario_kind == "p0_stop":
                await pet.conversation.stop()
            elif scenario_kind == "p0_stop_fail":
                fail_stop[0] = True
                clocks["mono"] += 0.501
                clocks["cont"] += 0.501
                fuel_expired = True
            elif scenario_kind == "fuel_before_expiry":
                clocks["mono"] += 0.45
                clocks["cont"] += 0.45
                expected_neutral = False
                fuel_expired = False
            elif scenario_kind == "fuel_exact_expiry":
                clocks["mono"] += 0.50
                clocks["cont"] += 0.50
            elif scenario_kind == "fuel_after_expiry":
                clocks["mono"] += 0.55
                clocks["cont"] += 0.55
            elif scenario_kind == "fuel_suspend_only":
                clocks["cont"] += 0.55
            elif scenario_kind == "non_fuel_positive":
                clocks["mono"] += 0.75
                clocks["cont"] += 0.75

            barriers["session_release"].set()
            wait_send = asyncio.create_task(barriers["send_entered"].wait())
            done, _ = await asyncio.wait(
                {speak_task, wait_send}, timeout=2, return_when=asyncio.FIRST_COMPLETED,
            )
            if wait_send in done:
                snapshot(f"r{round_idx}:send_entered")
                barriers["send_release"].set()
            else:
                wait_send.cancel()
                await asyncio.gather(wait_send, return_exceptions=True)

            await asyncio.wait_for(speak_task, timeout=2)
            await pet.conversation.memory_admission.drain()
            snapshot(f"r{round_idx}:after_speak")
            assert_oracle(
                f"r{round_idx}:after_speak",
                prior_spoken=prior_spoken,
                prior_mem=prior_mem,
                prior_streak=prior_streak,
                peer_was_active=peer_active,
                expected_neutral=expected_neutral,
                fuel_was_expired=fuel_expired,
            )

            # Reset transient blockers cleanly after observing their effects.
            if peer_active:
                peer._tool_speech_turn = None
            bridge._human_active = False
            if fail_stop[0]:
                # Uncertain STOP preserves _output_owner_unverified unless STOP itself never ran.
                fail_stop[0] = False
                await omni.preempt_others_for_human(c2)
                assert omni._output_owner_unverified is None

            # Exercise post-speech playback confirmation, ASGI /omni-heard, sweep, and restart.
            active_bid = pet.proactive_bids.active_bid_for_robot("robot-01")
            if active_bid is not None and scenario_kind in {
                "fresh_fuel", "fuel_before_expiry", "non_fuel_positive",
            }:
                if post_action == "unconfirmed_sweep":
                    clocks["mono"] += 65.0
                    assert pet.sweep_proactive_bids(now_mono()) == 0
                    assert pet.proactive_bids.streak("robot-01", "person") == prior_streak
                elif post_action in {
                    "heard_engage", "heard_decline", "backchannel_sweep", "dup_playback",
                }:
                    assert pet.confirm_proactive_delivery("robot-01", now=now_mono()) is True
                    if post_action == "dup_playback":
                        # Duplicate confirmation cannot alter active bid or penalties.
                        assert pet.confirm_proactive_delivery(
                            "robot-01", now=now_mono() + 1.0,
                        ) is True
                        assert pet.proactive_bids.active_bid_for_robot("robot-01") is not None
                    elif post_action in {"heard_engage", "heard_decline"}:
                        event_id_seq[0] += 1
                        transcript = (
                            "Yes, tell me more."
                            if post_action == "heard_engage"
                            else "Not now, stop asking."
                        )
                        us = next_asr_stamp_us()
                        resp = await client.post(
                            "/v1/pet/robot-01/omni-heard",
                            headers=tool_headers,
                            json={
                                "native_turn": 0,
                                "event_id": f"omni_{'a' * 12}_{event_id_seq[0]:020d}",
                                "transcript": transcript,
                                "accepted_at_us": us,
                                "audio_committed_at_us": us,
                                "voice_turn_generation": state.generation,
                            },
                        )
                        assert resp.status_code == 200
                        # Late heard replay / duplicate event cannot double-score.
                        if post_action == "heard_decline":
                            assert (
                                pet.proactive_bids.streak("robot-01", "person")
                                == prior_streak + 1
                            )
                            event_id_seq[0] += 1
                            late_us = next_asr_stamp_us()
                            late = await client.post(
                                "/v1/pet/robot-01/omni-heard",
                                headers=tool_headers,
                                json={
                                    "native_turn": 0,
                                    "event_id": f"omni_{'a' * 12}_{event_id_seq[0]:020d}",
                                    "transcript": "Not now!",
                                    "accepted_at_us": late_us,
                                    "audio_committed_at_us": late_us,
                                    "voice_turn_generation": state.generation,
                                },
                            )
                            assert late.status_code == 200
                            assert (
                                pet.proactive_bids.streak("robot-01", "person")
                                == prior_streak + 1
                            )
                        else:
                            assert pet.proactive_bids.streak("robot-01", "person") == max(
                                0, prior_streak - 1,
                            )
                    else:
                        # Bare backchannel keeps bid open; sweep after 60s advances once.
                        event_id_seq[0] += 1
                        us = next_asr_stamp_us()
                        bc = await client.post(
                            "/v1/pet/robot-01/omni-heard",
                            headers=tool_headers,
                            json={
                                "native_turn": 0,
                                "event_id": f"omni_{'a' * 12}_{event_id_seq[0]:020d}",
                                "transcript": "mm-hm",
                                "accepted_at_us": us,
                                "audio_committed_at_us": us,
                                "voice_turn_generation": state.generation,
                            },
                        )
                        assert bc.status_code == 200
                        clocks["mono"] += 61.0
                        assert pet.sweep_proactive_bids(now_mono()) == 1
                        assert pet.proactive_bids.streak("robot-01", "person") == prior_streak + 1
                snapshot(f"r{round_idx}:post:{post_action}")

        # Verify restart durability without resurrecting active bids.
        pet._persist_fleet_cooldowns()
        if pet._cooldown_persist_task is not None:
            await pet._cooldown_persist_task
        restarted = PetController(
            settings, {}, pet.conversation, pet.memory, pet.scene,
        )
        try:
            assert restarted.proactive_bids.active_bid_for_robot("robot-01") is None
            assert restarted.proactive_bids.streak("robot-01", "person") == (
                pet.proactive_bids.streak("robot-01", "person")
            )
            snapshot("restarted")
        finally:
            await restarted.close()
    _ = random
    return trace


@pytest.mark.asyncio
@pytest.mark.parametrize("seed", [0, 1, 7, 42, 3218])
async def test_drx3218_seeded_proactive_bid_fuel_peer_admission_replay(
    fleet, tmp_path, tokens, monkeypatch, seed,
):
    """DRX-3218 (#625): deterministic twice-run seeded replay across bid, fuel, P2 & ASGI heard."""
    import random

    rng = random.Random(seed)
    scenarios = [
        "fresh_fuel", "fuel_before_expiry", "fuel_exact_expiry", "fuel_after_expiry",
        "fuel_suspend_only", "peer_p2", "p1_vad", "consent_revoke", "p0_stop",
        "non_fuel_positive",
    ]
    post_actions = [
        "unconfirmed_sweep", "heard_engage", "heard_decline",
        "backchannel_sweep", "dup_playback",
    ]
    schedule = [
        (rng.choice(scenarios), rng.choice(post_actions))
        for _ in range(8)
    ]
    schedule.append(("non_fuel_positive", "heard_engage"))

    with monkeypatch.context() as replay:
        trace_a = await _run_drx3218_schedule(
            fleet, tmp_path / "run_a", tokens, replay, seed=seed, schedule=schedule,
        )
    with monkeypatch.context() as replay:
        trace_b = await _run_drx3218_schedule(
            fleet, tmp_path / "run_b", tokens, replay, seed=seed, schedule=schedule,
        )
    assert trace_a == trace_b, (
        f"Non-deterministic seeded trace for seed={seed}: {trace_a} != {trace_b}"
    )


@pytest.mark.asyncio
async def test_drx3218_explicit_boundaries_and_stop_failure_oracle(
    fleet, tmp_path, tokens, monkeypatch,
):
    """DRX-3218 (#625): exact clock boundaries (0.499/0.500/0.501s), suspend, STOP fail, P2."""
    from contextlib import asynccontextmanager

    # 1. Explicit causal boundary matrix across fresh, exact 0.500s, >0.500s, suspend & P2.
    boundary_schedule = [
        ("fuel_before_expiry", "heard_decline"),
        ("fuel_exact_expiry", "unconfirmed_sweep"),
        ("fuel_after_expiry", "unconfirmed_sweep"),
        ("fuel_suspend_only", "unconfirmed_sweep"),
        ("peer_p2", "unconfirmed_sweep"),
        ("consent_revoke", "unconfirmed_sweep"),
        ("p1_vad", "unconfirmed_sweep"),
        ("non_fuel_positive", "backchannel_sweep"),
        ("fresh_fuel", "heard_engage"),
    ]
    with monkeypatch.context() as replay:
        trace = await _run_drx3218_schedule(
            fleet, tmp_path / "boundaries", tokens, replay,
            seed=3218, schedule=boundary_schedule,
        )
    assert trace[-1][0] == "restarted"

    # 2. Explicit failed terminal STOP in native admission retains _output_owner_unverified.
    omni, bridge, c1, c2, _peer, _sent, fail_stop = _build_drx3218_native_harness(monkeypatch)
    monkeypatch.setattr(omni, "time", SimpleNamespace(monotonic=lambda: 2000.0))
    monkeypatch.setattr(omni, "continuous_monotonic", lambda: 6000.0)
    monkeypatch.setattr(bridge, "lease_until", 12_000.0)

    class FailStopSpeaker(SimulatedSpeaker):
        supports_permission_checks = True
        supports_passive_speech_budget = True
        supports_claim_deadlines = True

        @asynccontextmanager
        async def session(self, robots, *, passive=False):
            _ = robots, passive
            yield

        async def say(self, robot, text, *, permission_check=None, claim_deadline=None):
            _ = robot, text, permission_check, claim_deadline
            assert await omni.begin_external_speech(c1, passive=True)
            fail_stop[0] = True
            stop_confirmed = False
            try:
                async def send_stop():
                    await c1.websocket.send('{"type":"tts","state":"stop"}')

                await omni.send_external_tts_control(c1, 0, send_stop, terminal=True)
                stop_confirmed = True
            finally:
                await omni.end_external_speech(c1, stop_confirmed=stop_confirmed)

    fail_stop_speaker = FailStopSpeaker()
    with pytest.raises(ConnectionError, match="simulated head stop timeout"):
        await fail_stop_speaker.say(fleet.robot("robot-01"), "test")
    assert omni._output_owner_unverified == "mac-01"
    assert await omni.begin_external_speech(c1, passive=True) is False
    fail_stop[0] = False
    await omni.preempt_others_for_human(c2)
    assert omni._output_owner_unverified is None


@pytest.mark.asyncio
async def test_drx3218_quantity_receipt_alone_rejects_expired_fuel(
    fleet, tmp_path, tokens, monkeypatch,
):
    """Even without a turn age check or native deadline, stale fuel cannot reach the speaker."""
    _omit_proactive_age_checks(monkeypatch)
    trace = await _run_drx3218_schedule(
        fleet, tmp_path, tokens, monkeypatch, seed=7,
        schedule=[("fuel_after_expiry", "unconfirmed_sweep"), ("fresh_fuel", "unconfirmed_sweep")],
    )
    assert [entry[0] for entry in trace if entry[0].endswith(":send_entered")] == [
        "r1:send_entered",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutant",
    ["omit_evidence_permitted", "omit_peer_admission_veto", "bypass_neutral_finalization"],
)
async def test_drx3218_candidate_mutants_fail_oracle(
    fleet, tmp_path, tokens, monkeypatch, mutant,
):
    """Proposed candidate mutants must fail the deterministic DRX-3218 oracle."""
    schedule = [
        ("fuel_after_expiry", "unconfirmed_sweep"),
        ("peer_p2", "unconfirmed_sweep"),
        ("consent_revoke", "unconfirmed_sweep"),
    ]
    trace = await _run_drx3218_schedule(
        fleet, tmp_path / f"mut_{mutant}", tokens, monkeypatch,
        seed=7, schedule=schedule, mutant=mutant,
    )
    after_steps = {entry[0]: entry for entry in trace}
    if mutant == "omit_evidence_permitted":
        # Expired fuel spoke despite elapsed >= 0.5s.
        assert after_steps["r0:after_speak"][1] > 0
    elif mutant == "omit_peer_admission_veto":
        # Passive P3 admitted even while peer P2 was active.
        assert after_steps["r1:after_speak"][1] > after_steps["r0:after_speak"][1]
    elif mutant == "bypass_neutral_finalization":
        # Consent revocation falsely bumped unanswered streak > 0.
        assert after_steps["r2:after_speak"][5] > 0


@pytest.mark.parametrize(
    ("elapsed_s", "expected_permitted"),
    [(0.4990234375, True), (0.5000000000, False), (0.5009765625, False)],
)
def test_drx3218_binary_exact_fuel_boundary_0499_0500_0501(
    monkeypatch, elapsed_s, expected_permitted,
):
    """Exact strict < 0.5s binary fuel boundary oracle without blocking event loops."""
    from desk_robot import pet as pet_module
    from desk_robot.pet import ProactiveEvidence

    now_val = [1000.0]
    cont_val = [5000.0]
    monkeypatch.setattr(pet_module.time, "monotonic", lambda: now_val[0])
    monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: cont_val[0])

    ev = ProactiveEvidence(
        received_at=1000.0,
        received_continuous_at=5000.0,
        source_age_s=0.0,
        claim_max_age_s=0.5,
        tool_permissions=[lambda: True],
    )
    now_val[0] = 1000.0 + elapsed_s
    cont_val[0] = 5000.0 + elapsed_s
    assert ev.permitted() is expected_permitted
    # Suspend-only advance on continuous clock alone also trips exact 0.500 boundary.
    now_val[0] = 1000.0
    assert ev.permitted() is expected_permitted


@pytest.mark.asyncio
async def test_drx3218_pet_cross_loop_persist_and_close_regression(fleet, tmp_path, monkeypatch):
    """Cross-loop _cooldown_persist_task must never crash another loop's schedule or close()."""
    import copy
    import json as json_mod
    import threading

    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.pet import PetController
    from desk_robot.simulator import SimulatedScene, SimulatedSpeaker

    hw_fleet = copy.deepcopy(fleet)
    hw_fleet.mode = "hardware"
    hw_fleet.memory_dir = tmp_path / "cross_loop_mem"
    hw_fleet.memory_dir.mkdir(parents=True, exist_ok=True)
    memory = MemoryStore(hw_fleet.memory_dir, [r.id for r in hw_fleet.robots])
    conversation = Conversation(hw_fleet, SimpleNamespace(), SimulatedSpeaker(), memory=memory)
    pet = PetController(hw_fleet, {}, conversation, memory, SimulatedScene())

    entered = threading.Event()
    release = threading.Event()
    original_commit = pet._commit_fleet_cooldowns_sync
    foreign_errors: list[BaseException] = []
    foreign_started = threading.Event()

    def gated_commit(write_seq, path, payload):
        if threading.get_ident() != threading.main_thread().ident:
            entered.set()
            assert release.wait(timeout=5.0)
        original_commit(write_seq, path, payload)

    monkeypatch.setattr(pet, "_commit_fleet_cooldowns_sync", gated_commit)

    def run_foreign_loop() -> None:
        loop = asyncio.new_event_loop()
        try:
            async def trigger() -> None:
                pet._social_last_started = time.monotonic()
                pet._schedule_persist_fleet_cooldowns()
                foreign_started.set()
                if pet._cooldown_persist_task is not None:
                    await asyncio.gather(pet._cooldown_persist_task, return_exceptions=True)

            loop.run_until_complete(trigger())
        except BaseException as exc:  # pragma: no cover - asserted empty below
            foreign_errors.append(exc)
        finally:
            loop.close()

    thread = threading.Thread(target=run_foreign_loop, daemon=True)
    thread.start()
    assert foreign_started.wait(timeout=5.0)
    assert entered.wait(timeout=5.0)
    try:
        # While foreign-loop _cooldown_persist_task is still in flight inside
        # asyncio.to_thread, another loop must persist and close() without error.
        assert pet._cooldown_persist_task is not None
        assert not pet._cooldown_persist_task.done()
        monkeypatch.setattr(pet, "_commit_fleet_cooldowns_sync", original_commit)
        pet._group_last_spoken = time.monotonic()
        pet._schedule_persist_fleet_cooldowns()
        await pet.close()
    finally:
        release.set()
        thread.join(timeout=5.0)

    assert not foreign_errors
    cooldown_file = hw_fleet.memory_dir / ".fleet_speech_cooldowns.json"
    assert cooldown_file.is_file()
    persisted = json_mod.loads(cooldown_file.read_text(encoding="utf-8"))
    assert "group_last_spoken_wall" in persisted


@pytest.mark.asyncio
async def test_wave7b_memory_conv_brain_regressions(tmp_path):
    """Compact regressions for #270, #332, #380, #820, #955, #980, and #1085."""
    from types import MappingProxyType, SimpleNamespace

    from desk_robot.api_memory_routes import _filter_voice_cues
    from desk_robot.brain_arbiter import EvidenceClaimGrant, claim_grant_allows
    from desk_robot.brain_context import _fresh_valid_safety_fault
    from desk_robot.memory import FICTIONAL_MEMORY_KINDS, MemoryStore
    from desk_robot.memory_worker import MemoryAdmissionController, MemoryWriteBackpressure
    from desk_robot.proactive_brain import proactive_memory_recall_receipt

    # Zero-compat: only canonical fictional_dream remains.
    assert FICTIONAL_MEMORY_KINDS == ("fictional_dream",)

    # #270: EvidenceClaimGrant snapshots measured_fields immutably and rejects bad boot/id.
    raw_fields = {"percent": 50}
    grant = EvidenceClaimGrant(
        robot_id="robot-01", evidence_id="ev-1", kind="status", source_boot=1,
        acquisition_id="acq-1", acquired_at=10.0, field_expires_at=20.0,
        consent_epoch=1, logical_turn_id=2, qualified=True, measured_fields=raw_fields,
    )
    assert isinstance(grant.measured_fields, MappingProxyType)
    raw_fields["percent"] = 99
    assert grant.measured_fields["percent"] == 50
    assert claim_grant_allows(
        grant, robot_id="robot-01", now=15.0, consent_epoch=1, logical_turn_id=2,
    ) is True
    bad_grant = EvidenceClaimGrant(
        robot_id="robot-01", evidence_id="ev-1", kind="status", source_boot=0,
        acquisition_id="acq-1", acquired_at=10.0, field_expires_at=20.0,
        consent_epoch=1, logical_turn_id=2, qualified=True, measured_fields={},
    )
    assert claim_grant_allows(
        bad_grant, robot_id="robot-01", now=15.0, consent_epoch=1, logical_turn_id=2,
    ) is False

    # #980: safety_fault requires source=="wroom_event" and int age_ms 0..8000.
    assert _fresh_valid_safety_fault({"channel": "sensor", "kind": "safety_fault"}) is False
    assert _fresh_valid_safety_fault({
        "channel": "sensor", "kind": "safety_fault", "source": "wroom_event",
    }) is False
    assert _fresh_valid_safety_fault({
        "channel": "sensor", "kind": "safety_fault", "source": "wroom_event", "age_ms": 100,
    }) is True

    # #1085: mutable robot_ids list is snapshotted once before DB initialization.
    ids = ["robot-01"]
    store = MemoryStore(tmp_path / "mem", ids)
    ids.append("robot-02")
    assert store.robot_ids == frozenset({"robot-01"})

    # #820: core_fact_mutations enforces 4096-row cap.
    with store._connect("robot-01") as db:
        db.executemany(
            "INSERT INTO core_fact_mutations(slot, generation) VALUES (?, 1)",
            [(f"s_{i}",) for i in range(4096)],
        )
        with pytest.raises(ValueError, match="ledger capacity reached"):
            store._advance_core_mutation(db, "overflow_slot")

    # #332: pending memory mutation aborts proactive recall before read.
    owner = SimpleNamespace(
        memory=store,
        settings=SimpleNamespace(
            mode="simulation", voice_memory_tools_enabled=True,
            voice_memory_consent_generation=0, fleet_text_sharing_enabled=False,
            fleet_sharing_consent_generation=0,
        ),
        conversation=SimpleNamespace(
            _private_memory_generation={"robot-01": 0},
            _has_pending_memory_mutations=lambda rid: rid == "robot-01",
        ),
    )
    with pytest.raises(RuntimeError, match="mutation in progress"):
        await proactive_memory_recall_receipt(owner, "robot-01")

    # #380: close() seals admission immediately.
    adm = MemoryAdmissionController()
    adm.close()
    with pytest.raises(MemoryWriteBackpressure, match="sealed"):
        await adm.submit_optional(
            request_id="req-1", robot_id="robot-01", source="mac", kind="status",
            consent_epoch=0, observed_at=0.0, write=lambda: None,
        )

    # #955: _filter_voice_cues accepts voice_turn_generations & robot_id cleanly.
    s_cfg = SimpleNamespace(
        camera_consent_generation=0, voice_vision_tools_enabled=True,
        camera_consent_started_at=0.0, room_station_context_enabled=False,
        room_station_consent_generation=0,
    )
    v_grant = SimpleNamespace(
        camera_consent_gen_at_start=0, vision_at_start=True,
        room_at_start=False, room_consent_gen_at_start=0,
    )
    assert _filter_voice_cues(
        s_cfg, v_grant, ([], [], []), voice_turn_generations={"robot-01": 3}, robot_id="robot-01",
    ) == ([], [], [])


@pytest.mark.asyncio
@pytest.mark.parametrize("pending_at", ["admission", "publication"])
async def test_proactive_recall_fences_a_real_pending_operator_patch(
    fleet, tokens, monkeypatch, pending_at,
):
    from threading import Event

    from desk_robot.api import create_app
    from desk_robot.proactive_brain import proactive_memory_recall_receipt

    fleet.voice_memory_tools_enabled = True
    app = create_app(fleet)
    robot, peer = "robot-01", "robot-02"
    url = f"/v1/pet/{robot}/memories/episode"
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    old, new = "Blue metronome on the shelf", "Red metronome in the drawer"
    peer_summary = "Silver metronome by the window"

    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        runtime = app.state.runtime
        store, pet = runtime.memory, runtime.pet
        for rid, summary in ((robot, old), (peer, peer_summary)):
            assert store.remember(
                rid, "episode", summary, kind="object", source_robot=rid, witnessed=True,
            )

        loop = asyncio.get_running_loop()
        edit_ready, read_ready = asyncio.Event(), asyncio.Event()
        edit_release, read_release = Event(), Event()
        reserve, search = store.reserve_episode_mutation, store.search
        reads = []

        def hold_reservation(robot_id, event_id, summary=None):
            assert (robot_id, event_id, summary) == (robot, "episode", new)
            loop.call_soon_threadsafe(edit_ready.set)
            assert edit_release.wait(6)
            return reserve(robot_id, event_id, summary)

        def hold_old_search(robot_id, query, **kwargs):
            reads.append(robot_id)
            rows = search(robot_id, query, **kwargs)
            if pending_at == "publication" and robot_id == robot and not read_release.is_set():
                assert [row.summary for row in rows] == [old]
                loop.call_soon_threadsafe(read_ready.set)
                assert read_release.wait(6)
            return rows

        monkeypatch.setattr(store, "reserve_episode_mutation", hold_reservation)
        monkeypatch.setattr(store, "search", hold_old_search)

        async def recall(rid):
            return await proactive_memory_recall_receipt(
                pet, rid, query_hint="metronome",
            )

        tasks = []
        try:
            if pending_at == "publication":
                reading = asyncio.create_task(recall(robot))
                tasks.append(reading)
                await asyncio.wait_for(read_ready.wait(), timeout=2)
            editing = asyncio.create_task(client.patch(
                url, json={"summary": new}, headers=operator,
            ))
            tasks.append(editing)
            await asyncio.wait_for(edit_ready.wait(), timeout=2)
            assert runtime.conversation._private_memory_generation[robot] == 0
            if pending_at == "admission":
                reading = asyncio.create_task(recall(robot))
                tasks.append(reading)
            read_release.set()
            with pytest.raises(RuntimeError, match="^Private memory mutation in progress$"):
                await reading
            assert reads == ([] if pending_at == "admission" else [robot])

            voice = await client.get(
                f"/v1/pet/{robot}/voice-context", params={"query": "metronome"}, headers=tool,
            )
            assert voice.status_code == 409
            assert voice.json() == {"detail": "Private memory mutation in progress"}
            other = (await recall(peer))["data"]["memory_recall"]
            assert [ep["summary"] for ep in other["episodes"]] == [peer_summary]
            assert not editing.done()
        finally:
            read_release.set()
            edit_release.set()
            await asyncio.gather(*tasks, return_exceptions=True)
        assert editing.result().status_code == 200
        assert editing.result().json()["corrected"] is True
        fresh = (await recall(robot))["data"]["memory_recall"]
        assert [ep["summary"] for ep in fresh["episodes"]] == [new]


@pytest.mark.parametrize(("text", "unsupported"), [
    ("I see a red key by the laptop.", True),
    ("The red keys are right next to the cup.", True),
    ("I spotted a red key behind the bottle.", True),
    ("I see a red key. Should I check near the laptop?", False),
    ("The red key is next to the mug?", False),
    ("I can't tell whether the red key is by the laptop.", False),
    ("You said the red key is by the laptop.", False),
])
def test_location_requires_more_than_pixel_labels(text, unsupported):
    from desk_robot.brain_arbiter import desk_sighting_reply

    data = {"source": "virtual_desk", "visible_matches": ["red key"]}
    result = {"name": "look", "ok": True, "data": data}
    reply = desk_sighting_reply(text, [result], desk_label="red key")
    if unsupported:
        assert "red key" in reply and "can't verify" in reply
    else:
        assert reply == text
    data["source"] = "webcam"
    assert desk_sighting_reply(text, [result], desk_label="red key") == text
