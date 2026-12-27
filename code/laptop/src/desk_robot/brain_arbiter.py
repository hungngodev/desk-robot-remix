"""Orthogonal brain arbitration, interruptibility, bid backoff and claim grants."""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from .json_strict import is_finite_number
from .json_strict import is_nonnegative_finite_number as _valid_stamp

LifecycleState = Literal["paused", "running", "draining", "closed"]
FloorState = Literal["unknown", "idle", "active", "hold"]
SpeakerResourceState = Literal[
    "idle", "reserved", "generating", "transmitting", "draining", "stop_unconfirmed",
]
VisionResourceState = Literal["idle", "background", "direct", "retiring"]
PriorityTier = Literal["P0", "P1", "P2", "P3"]

_LIFECYCLE_STATES = frozenset({"paused", "running", "draining", "closed"})
_FLOOR_STATES = frozenset({"unknown", "idle", "active", "hold"})
_SPEAKER_STATES = frozenset({
    "idle", "reserved", "generating", "transmitting", "draining", "stop_unconfirmed",
})
_VISION_STATES = frozenset({"idle", "background", "direct", "retiring"})
_PRIORITY_TIERS = frozenset({"P0", "P1", "P2", "P3"})

_LITERAL_QUALITATIVE_BATTERY_RE = re.compile(
    r"\b(?:my\s+)?(?:battery|charge|cell|fuel\s*gauge|power)\s+"
    r"(?:is\s+getting|are\s+getting|is\s+running|is|are|looks|feels|getting|running)\s+"
    r"(?:very\s+|nearly\s+|almost\s+|completely\s+)?"
    r"(?P<state>low|critical|empty|dead|full|fully\s+charged|charging|depleted|drained)\b",
    re.IGNORECASE,
)
_SOCIAL_METAPHOR_RE = re.compile(
    r"\b(?:social\s+battery|in\s+charge\s+of|charged\s+atmosphere"
    r"|low[-\s]?key|take\s+charge|free\s+of\s+charge"
    r"|i\s+(?:can\s+)?see\s+(?:what\s+you\s+mean|your\s+point|(?:why|how)\s+you\b))\b",
    re.IGNORECASE,
)
_EXACT_DISTANCE_CLAIM_RE = re.compile(
    r"(?<![\w.,])(?P<value>[-+−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|[-+−]?\.\d+)\s*"
    r"(?P<unit>mm|millimeters?|cm|centimeters?|m|meters?)\s+"
    r"(?:away|from|ahead|close|closer|far|farther)\b",
    re.IGNORECASE,
)
_PRESENT_SIGHT_RE = re.compile(
    r"\b(?:i(?:['’]m|\s+am)\s+seeing|i\s+(?:can\s+)?see|i\s+spot(?:ted)?|looking\s+at)\b",
    re.IGNORECASE,
)
_COMPLETED_GRASP_RE = re.compile(
    r"\bi(?:['’]ve|\s+have)?\s+(?:just\s+)?(?:picked\s+up|grasped|lifted|grabbed)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class BrainRegionSnapshot:
    """Orthogonal state regions per pet; never grants WROOM motor authority."""

    robot_id: str
    lifecycle: LifecycleState
    quiet: bool
    deep_focus: bool
    consent_epochs: tuple[tuple[str, int], ...]
    fleet_human_floor: FloorState
    speaker_resource: SpeakerResourceState
    vision_resource: VisionResourceState
    wroom_motion_independent: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.robot_id, str) or not self.robot_id:
            raise ValueError("robot_id must be a non-empty string")
        if self.lifecycle not in _LIFECYCLE_STATES:
            raise ValueError(f"Invalid lifecycle state: {self.lifecycle!r}")
        if self.fleet_human_floor not in _FLOOR_STATES:
            raise ValueError(f"Invalid floor state: {self.fleet_human_floor!r}")
        if self.speaker_resource not in _SPEAKER_STATES:
            raise ValueError(f"Invalid speaker state: {self.speaker_resource!r}")
        if self.vision_resource not in _VISION_STATES:
            raise ValueError(f"Invalid vision state: {self.vision_resource!r}")
        if self.wroom_motion_independent is not True:
            raise ValueError("WROOM motor authority must stay independent of Mac brain regions")

    def allows_proactive_output(self) -> bool:
        """True only when orthogonal regions simultaneously permit optional P3 speech."""
        return (
            self.lifecycle == "running"
            and not self.quiet
            and not self.deep_focus
            and self.fleet_human_floor == "idle"
            and self.speaker_resource == "idle"
        )

    def allows_concurrent_safety_and_perception(self) -> bool:
        """Direct safety monitoring and sensing remain live unless draining/closed."""
        return self.lifecycle in {"paused", "running"}


@dataclass(frozen=True)
class ScopedTurnLease:
    """Immutable lease binding session, source turn, consent and focus epochs."""

    robot_id: str
    session_id: str
    owner_id: str
    source_turn_gen: int
    logical_turn_id: str
    consent_revision: int
    focus_epoch: int
    issued_at: float
    deadline_at: float
    priority: PriorityTier = "P3"

    def __post_init__(self) -> None:
        if self.priority not in _PRIORITY_TIERS:
            raise ValueError(f"Invalid priority tier: {self.priority!r}")
        if not (_valid_stamp(self.issued_at) and _valid_stamp(self.deadline_at)):
            raise ValueError("Lease clocks must be finite non-negative numbers")

    def is_valid(
        self,
        now: float,
        *,
        current_session_id: str,
        current_turn_gen: int,
        current_consent_revision: int,
        current_focus_epoch: int,
        current_robot_id: str | None = None,
    ) -> bool:
        """Verify monotonic deadline and every orthogonal ownership fence."""
        if not _valid_stamp(now):
            return False
        if current_robot_id is not None and current_robot_id != self.robot_id:
            return False
        return (
            self.issued_at <= now <= self.deadline_at
            and self.session_id == current_session_id
            and self.source_turn_gen == current_turn_gen
            and self.consent_revision == current_consent_revision
            and self.focus_epoch == current_focus_epoch
        )


@dataclass(frozen=True)
class ReceptivitySnapshot:
    """Ephemeral, bounded task-receptivity observation separated from hard floor fences."""

    source_id: str
    observed_at: float
    expires_at: float
    consent_epoch: int
    connection_epoch: int
    deep_focus: bool | None
    uncertainty: float
    reason: str
    dismissed_until: float = -math.inf


def evaluate_receptivity(
    snapshot: ReceptivitySnapshot | None,
    *,
    now: float,
    current_consent_epoch: int,
    current_connection_epoch: int,
    manual_quiet: bool,
    scheduled_quiet: bool,
    human_vad_active: bool,
    advisory_breakpoint: bool = False,
    focus_exempt: bool = False,
) -> tuple[bool, str]:
    """Arbitrate hard floor fences separately from advisory receptivity cues."""
    if manual_quiet:
        return False, "manual_quiet"
    if scheduled_quiet:
        return False, "scheduled_quiet_hours"
    if human_vad_active:
        return False, "human_floor_busy"
    if snapshot is None:
        return False, "missing_receptivity_snapshot"
    if (
        not _valid_stamp(now)
        or not _valid_stamp(snapshot.observed_at)
        or not _valid_stamp(snapshot.expires_at)
        or now < snapshot.observed_at
        or now > snapshot.expires_at
        or snapshot.consent_epoch != current_consent_epoch
        or snapshot.connection_epoch != current_connection_epoch
    ):
        return False, "stale_or_mismatched_receptivity"
    if (
        type(snapshot.dismissed_until) in (int, float)
        and math.isfinite(snapshot.dismissed_until)
        and now < snapshot.dismissed_until
    ):
        return False, "explicit_dismissal_snooze"
    if not focus_exempt and snapshot.deep_focus is True:
        return False, "deep_focus_active"
    if snapshot.deep_focus is None and not advisory_breakpoint:
        return False, "uncertain_receptivity"
    return True, snapshot.reason or "receptive"


def backoff_seconds(streak: int) -> float:
    """Bounded exponential P3 backoff: 120, 240, 480, 960, 1800 seconds."""
    if type(streak) is not int:
        raise ValueError("Backoff streak must be an integer")
    clamped = min(max(streak, 0), 4)
    return min(1800.0, 120.0 * float(2 ** clamped))


_NEUTRAL_OUTCOME_REASONS = frozenset({
    "neutral",
    "intentional_silence",
    "stale_evidence",
    "peer_refusal",
    "revoked_fence",
    "operational_exception",
    "unknown",
    "not_transmitted",
})


@dataclass
class ProactiveBidRecord:
    """Outcome-scoped tracking for one optional proactive bid."""

    bid_id: str
    robot_id: str
    category: str
    generation: int
    response_seeking: bool
    delivery_confirmed: bool
    voice_monitored: bool
    user_present: bool
    issued_at: float
    response_window_end: float
    finalized: bool = False
    outcome_reason: str | None = None
    # A candidate may exist before it reaches the speaker. Playback confirmation
    # may re-anchor the response window, but never changes this send boundary.
    transmitted_at: float | None = None


class ProactiveBidTracker:
    """Tracks P3 response-seeking bid outcomes without false-positive penalties."""

    MAX_RECORDS = 128
    _DEFAULT_MAX_AGE = object()

    def __init__(self, *, idle_decay_interval_s: float = 3600.0) -> None:
        if not is_finite_number(idle_decay_interval_s) or idle_decay_interval_s <= 0:
            raise ValueError("Idle decay interval must be finite and positive")
        self._idle_decay_interval_s = float(idle_decay_interval_s)
        self._bids: dict[str, ProactiveBidRecord] = {}
        self._streaks: dict[tuple[str, str], int] = {}
        self._blocked_until: dict[tuple[str, str], float] = {}
        self._last_penalty_at: dict[tuple[str, str], float] = {}
        self._fleet_blocked_until: float = -math.inf
        self._fleet_streak: int = 0
        self._fleet_last_penalty_at: float = -math.inf
        self.neutral_outcome_counts: dict[str, int] = {}
        self.last_neutral_reason: str | None = None

    def record_bid(
        self,
        *,
        bid_id: str,
        robot_id: str,
        category: str,
        generation: int,
        response_seeking: bool,
        delivery_confirmed: bool,
        voice_monitored: bool,
        user_present: bool,
        issued_at: float,
        response_window_s: float = 60.0,
    ) -> ProactiveBidRecord:
        if not _valid_stamp(issued_at) or not _valid_stamp(response_window_s):
            raise ValueError("Invalid proactive bid timestamps")
        if bid_id in self._bids:
            return self._bids[bid_id]
        record = ProactiveBidRecord(
            bid_id=bid_id,
            robot_id=robot_id,
            category=category,
            generation=generation,
            response_seeking=bool(response_seeking),
            delivery_confirmed=bool(delivery_confirmed),
            voice_monitored=bool(voice_monitored),
            user_present=bool(user_present),
            issued_at=float(issued_at),
            response_window_end=float(issued_at) + float(response_window_s),
            transmitted_at=float(issued_at) if delivery_confirmed else None,
        )
        while len(self._bids) >= self.MAX_RECORDS:
            del self._bids[next(iter(self._bids))]
        self._bids[bid_id] = record
        return record

    def confirm_delivery(
        self, bid_id: str, *, confirmed_at: float | None = None,
    ) -> bool:
        bid = self._bids.get(bid_id)
        if bid is None or bid.finalized or bid.transmitted_at is None:
            return False
        if confirmed_at is not None:
            if not _valid_stamp(confirmed_at):
                return False
            window = max(0.0, bid.response_window_end - bid.issued_at)
            bid.issued_at = float(confirmed_at)
            bid.response_window_end = float(confirmed_at) + window
        bid.delivery_confirmed = True
        return True

    def cancel_neutral(self, bid_id: str, reason: str = "neutral") -> bool:
        """Finalize a bid neutrally (safety/quiet/consent/peer abort never penalizes)."""
        bid = self._bids.get(bid_id)
        if bid is None or bid.finalized:
            return False
        normalized = (
            reason if isinstance(reason, str) and reason in _NEUTRAL_OUTCOME_REASONS
            else "unknown"
        )
        bid.finalized = True
        bid.outcome_reason = normalized
        self.neutral_outcome_counts[normalized] = (
            self.neutral_outcome_counts.get(normalized, 0) + 1
        )
        self.last_neutral_reason = normalized
        return True

    def neutral_outcome_summary(self) -> dict[str, object]:
        """Return bounded counts and latest normalized neutral reason without text."""
        return {
            "counts": dict(self.neutral_outcome_counts),
            "last_reason": self.last_neutral_reason,
        }

    def cancel_pending_for_robot(self, robot_id: str, reason: str = "neutral") -> int:
        """Neutrally finalize all unfinalized bids belonging to robot_id."""
        cancelled = 0
        for bid_id in list(self._bids):
            bid = self._bids.get(bid_id)
            if bid is not None and not bid.finalized and bid.robot_id == robot_id:
                if self.cancel_neutral(bid_id, reason=reason):
                    cancelled += 1
        return cancelled

    def active_bid_for_robot(
        self, robot_id: str, *, bid_id: str | None = None, feedback_at: float | None = None,
    ) -> ProactiveBidRecord | None:
        """Find an active bid, ignoring unsent candidates for captured feedback."""
        bids = reversed(self._bids.values()) if bid_id is None else (self._bids.get(bid_id),)
        for bid in bids:
            if bid is None or bid.finalized or bid.robot_id != robot_id:
                continue
            if feedback_at is None:
                return bid
            if bid.transmitted_at is not None:
                # Do not retarget an older reply to an earlier bid once a
                # newer one was sent.
                return bid if bid.transmitted_at <= feedback_at else None
        return None

    def record_engagement(
        self,
        robot_id: str,
        category: str | None = None,
        *,
        bid_id: str | None = None,
        current_generation: int | None = None,
    ) -> bool:
        """Recover backoff on genuine attributable human engagement."""
        changed = False
        if bid_id is not None:
            bid = self._bids.get(bid_id)
            if bid is None or bid.finalized or bid.robot_id != robot_id:
                return False
            if category is not None and category != bid.category:
                return False
            if current_generation is not None and bid.generation != current_generation:
                return False
            bid.finalized = True
            category = bid.category
            changed = True
        for key in list(self._streaks):
            if key[0] == robot_id and (category is None or key[1] == category):
                current = self._streaks.get(key, 0)
                if current > 0:
                    self._streaks[key] = max(0, current - 1)
                    changed = True
                self._blocked_until[key] = -math.inf
        if self._fleet_streak > 0:
            self._fleet_streak = max(0, self._fleet_streak - 1)
            self._fleet_blocked_until = -math.inf
            changed = True
        return changed

    def record_decline(
        self,
        robot_id: str,
        category: str,
        now: float,
        *,
        bid_id: str | None = None,
        current_generation: int | None = None,
    ) -> float:
        """Explicit user decline immediately advances backoff."""
        if not _valid_stamp(now):
            raise ValueError("Invalid decline timestamp")
        if bid_id is not None:
            bid = self._bids.get(bid_id)
            if (
                bid is None
                or bid.finalized
                or bid.robot_id != robot_id
                or bid.category != category
                or (current_generation is not None and bid.generation != current_generation)
            ):
                return 0.0
            bid.finalized = True
        return self._apply_penalty((robot_id, category), now)

    def _apply_penalty(self, key: tuple[str, str], now: float) -> float:
        self._decay_idle(key, now)
        if key not in self._streaks and len(self._streaks) >= self.MAX_RECORDS:
            oldest_key = min(
                self._streaks,
                key=lambda k: self._last_penalty_at.get(k, -math.inf),
            )
            self._streaks.pop(oldest_key, None)
            self._blocked_until.pop(oldest_key, None)
            self._last_penalty_at.pop(oldest_key, None)
        streak = self._streaks.get(key, 0)
        wait = backoff_seconds(streak)
        self._streaks[key] = min(streak + 1, 5)
        self._blocked_until[key] = max(self._blocked_until.get(key, -math.inf), now + wait)
        self._last_penalty_at[key] = max(now, self._last_penalty_at.get(key, -math.inf))

        fleet_wait = backoff_seconds(self._fleet_streak)
        self._fleet_streak = min(self._fleet_streak + 1, 5)
        self._fleet_blocked_until = max(self._fleet_blocked_until, now + min(fleet_wait, wait))
        self._fleet_last_penalty_at = max(now, self._fleet_last_penalty_at)
        return wait

    def finalize_unanswered(self, bid_id: str, now: float, *, current_generation: int) -> bool:
        """Advance backoff at most once if all no-response qualifications hold."""
        if not _valid_stamp(now):
            return False
        bid = self._bids.get(bid_id)
        if bid is None or bid.finalized:
            return False
        if now < bid.response_window_end:
            return False
        bid.finalized = True
        if (
            not bid.response_seeking
            or not bid.delivery_confirmed
            or not bid.voice_monitored
            or not bid.user_present
            or bid.generation != current_generation
        ):
            return False
        self._apply_penalty((bid.robot_id, bid.category), bid.response_window_end)
        return True

    def sweep_expired(self, now: float, *, generation_for: Mapping[str, int]) -> int:
        """Finalize any bids whose response window closed at or before now."""
        advanced = 0
        for bid_id in list(self._bids):
            bid = self._bids.get(bid_id)
            if bid is None or bid.finalized or now < bid.response_window_end:
                continue
            gen = generation_for.get(bid.robot_id)
            if gen is not None and self.finalize_unanswered(bid_id, now, current_generation=gen):
                advanced += 1
        return advanced

    def _decay_idle(self, key: tuple[str, str], now: float) -> None:
        if not _valid_stamp(now):
            return

        def recover(streak: int, anchor: float) -> tuple[int, float]:
            # One boundary at a time keeps floating-point additions identical
            # for sparse and frequent polls. A streak has at most five steps.
            if math.isfinite(anchor) and now > anchor:
                while streak:
                    boundary = anchor + self._idle_decay_interval_s
                    if boundary > now:
                        break
                    streak -= 1
                    anchor = boundary
            return streak, anchor

        if key in self._streaks:
            self._streaks[key], self._last_penalty_at[key] = recover(
                self._streaks[key], self._last_penalty_at[key],
            )
        self._fleet_streak, self._fleet_last_penalty_at = recover(
            self._fleet_streak, self._fleet_last_penalty_at,
        )

    def blocked_reason(self, robot_id: str, category: str, now: float) -> str | None:
        """Return P3 backoff veto reason for (robot_id, category) or fleet optional floor."""
        if not _valid_stamp(now):
            return "invalid_fleet_speech_clock"
        key = (robot_id, category)
        self._decay_idle(key, now)
        if now < self._blocked_until.get(key, -math.inf):
            return "proactive_bid_backoff"
        if now < self._fleet_blocked_until:
            return "proactive_fleet_backoff"
        return None

    def streak(self, robot_id: str, category: str) -> int:
        return self._streaks.get((robot_id, category), 0)

    def has_persisted_state(self) -> bool:
        return self._fleet_streak > 0 or any(s > 0 for s in self._streaks.values())

    def export_metadata(self, *, wall_now: float, mono_now: float) -> dict[str, object]:
        """Export bounded wall-clock-relative penalty metadata without pending bids."""
        if not (_valid_stamp(wall_now) and _valid_stamp(mono_now)):
            return {}
        max_idle = self._idle_decay_interval_s * 5.0
        pets: list[dict[str, object]] = []
        for (robot_id, category), streak in sorted(self._streaks.items()):
            if streak <= 0:
                continue
            if len(pets) == 32:
                break
            until = self._blocked_until.get((robot_id, category), -math.inf)
            rem = max(0.0, until - mono_now) if math.isfinite(until) else 0.0
            last_pen = self._last_penalty_at.get((robot_id, category), mono_now)
            idle_elapsed = (
                min(max(0.0, mono_now - last_pen), max_idle)
                if math.isfinite(last_pen) else 0.0
            )
            # Unpolled pairs can still have a positive streak that import would clear.
            if idle_elapsed // self._idle_decay_interval_s >= streak:
                continue
            pets.append({
                "robot_id": robot_id[:40],
                "category": category[:40],
                "streak": min(int(streak), 5),
                "remaining_s": min(round(rem, 3), 1800.0),
                "idle_elapsed_s": idle_elapsed,
            })
        fleet_rem = (
            min(max(0.0, self._fleet_blocked_until - mono_now), 1800.0)
            if math.isfinite(self._fleet_blocked_until) else 0.0
        )
        fleet_idle = (
            min(max(0.0, mono_now - self._fleet_last_penalty_at), max_idle)
            if math.isfinite(self._fleet_last_penalty_at) else 0.0
        )
        return {
            "version": 1,
            "exported_wall_at": float(wall_now),
            "fleet_streak": min(int(self._fleet_streak), 5),
            "fleet_remaining_s": round(fleet_rem, 3),
            "fleet_idle_elapsed_s": fleet_idle,
            "pets": pets,
        }

    def import_metadata(
        self, payload: object, *, wall_now: float, mono_now: float,
        max_age_s: object = _DEFAULT_MAX_AGE,
    ) -> bool:
        """By default retain snapshots until even a full streak has decayed."""
        max_idle = self._idle_decay_interval_s * 5.0
        if max_age_s is self._DEFAULT_MAX_AGE:
            max_age_s = max_idle
        if (
            not isinstance(payload, Mapping)
            or payload.get("version") != 1
            or not _valid_stamp(wall_now)
            or not _valid_stamp(mono_now)
            or not _valid_stamp(max_age_s)
        ):
            return False
        exported = payload.get("exported_wall_at")
        if not _valid_stamp(exported):
            return False
        age = wall_now - float(exported)
        if age < 0 or age > max_age_s:
            return False
        fleet_streak = payload.get("fleet_streak", 0)
        fleet_rem = payload.get("fleet_remaining_s", 0.0)
        fleet_idle = payload.get("fleet_idle_elapsed_s", 0.0)
        pets = payload.get("pets", [])
        if (
            type(fleet_streak) is not int or not 0 <= fleet_streak <= 5
            or not _valid_stamp(fleet_rem) or fleet_rem > 1800.0
            or not _valid_stamp(fleet_idle) or fleet_idle > max_idle
            or not isinstance(pets, list) or len(pets) > 32
        ):
            return False
        parsed_pets: list[tuple[tuple[str, str], int, float, float]] = []
        for entry in pets:
            if not isinstance(entry, Mapping):
                return False
            rid = entry.get("robot_id")
            cat = entry.get("category")
            streak = entry.get("streak")
            rem = entry.get("remaining_s")
            idle_el = entry.get("idle_elapsed_s", 0.0)
            if (
                not isinstance(rid, str) or not 1 <= len(rid) <= 40
                or not isinstance(cat, str) or not 1 <= len(cat) <= 40
                or type(streak) is not int or not 0 <= streak <= 5
                or not _valid_stamp(rem) or rem > 1800.0
                or not _valid_stamp(idle_el) or idle_el > max_idle
            ):
                return False
            total_idle = float(idle_el) + age
            decay_steps = (
                int(total_idle // self._idle_decay_interval_s)
                if self._idle_decay_interval_s > 0 else 0
            )
            decayed_streak = max(0, streak - decay_steps)
            rem_idle = (
                total_idle % self._idle_decay_interval_s
                if self._idle_decay_interval_s > 0 else 0.0
            )
            rem_left = float(rem) - age
            until = (
                mono_now + rem_left if (decayed_streak > 0 and rem_left > 0) else -math.inf
            )
            parsed_pets.append(((rid, cat), decayed_streak, until, mono_now - rem_idle))
        fleet_total_idle = float(fleet_idle) + age
        fleet_decay = (
            int(fleet_total_idle // self._idle_decay_interval_s)
            if self._idle_decay_interval_s > 0 else 0
        )
        self._fleet_streak = max(0, fleet_streak - fleet_decay)
        adjusted_fleet = float(fleet_rem) - age
        self._fleet_blocked_until = (
            mono_now + adjusted_fleet
            if (self._fleet_streak > 0 and adjusted_fleet > 0)
            else -math.inf
        )
        if self._fleet_streak > 0:
            fleet_rem_idle = (
                fleet_total_idle % self._idle_decay_interval_s
                if self._idle_decay_interval_s > 0 else 0.0
            )
            self._fleet_last_penalty_at = mono_now - fleet_rem_idle
        else:
            self._fleet_last_penalty_at = -math.inf
        for key, streak, until, last_pen in parsed_pets:
            if streak > 0:
                self._streaks[key] = streak
                self._blocked_until[key] = until
                self._last_penalty_at[key] = last_pen
            else:
                self._streaks.pop(key, None)
                self._blocked_until.pop(key, None)
                self._last_penalty_at.pop(key, None)
        return True


@dataclass(frozen=True)
class EvidenceClaimGrant:
    """Immutable per-utterance evidence grant scoping factual spoken claims."""

    robot_id: str
    evidence_id: str
    kind: str
    source_boot: int | None
    acquisition_id: int | str
    acquired_at: float
    field_expires_at: float
    consent_epoch: int
    logical_turn_id: int | str
    qualified: bool
    measured_fields: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        from types import MappingProxyType

        object.__setattr__(self, "measured_fields", MappingProxyType(dict(self.measured_fields)))


def claim_grant_allows(
    grant: EvidenceClaimGrant | None,
    *,
    robot_id: str,
    now: float,
    consent_epoch: int,
    logical_turn_id: int | str,
    required_field: str | None = None,
) -> bool:
    """Validate ownership, monotonic per-field expiry, consent and logical turn."""
    if grant is None or not isinstance(grant, EvidenceClaimGrant):
        return False
    if (
        not _valid_stamp(now)
        or not _valid_stamp(grant.acquired_at)
        or not _valid_stamp(grant.field_expires_at)
    ):
        return False
    if (
        grant.robot_id != robot_id
        or not grant.evidence_id
        or grant.acquisition_id in (None, "")
        or (grant.source_boot is not None
            and (type(grant.source_boot) is not int or grant.source_boot <= 0))
        or grant.consent_epoch != consent_epoch
        or grant.logical_turn_id != logical_turn_id
        or not grant.acquired_at <= now <= grant.field_expires_at
    ):
        return False
    if required_field is not None:
        return required_field in grant.measured_fields
    return True


def _battery_claim_violates_grant(claimed: str, fields: Mapping[str, object]) -> bool:
    pct = fields.get("percent")
    if pct is None and type(fields.get("soc_centi")) is int:
        pct = fields["soc_centi"] / 100.0
    if "full" in claimed:
        return fields.get("charge_state") != "full"
    if claimed == "charging":
        return not (fields.get("charging") is True or fields.get("charge_state") == "charging")
    # Low charge alone does not establish an empty or otherwise critical battery.
    return claimed != "low" or not (
        fields.get("battery_low") is True
        or fields.get("charge_state") == "low"
        or (is_finite_number(pct) and pct <= 25)
    )


def _distance_claim_violates_grant(distance: re.Match[str], measured: object) -> bool:
    unit = distance.group("unit").lower()
    scale = 1 if unit.startswith(("mm", "milli")) else (
        10 if unit.startswith("c") else 1000
    )
    claimed_mm = float(distance.group("value").replace("−", "-").replace(",", "")) * scale
    return (
        not is_finite_number(measured)
        or measured < 0
        or not math.isclose(claimed_mm, measured, rel_tol=0.0, abs_tol=1e-6)
    )


def qualitative_claim_violates_grant(
    text: str,
    grant: EvidenceClaimGrant | None,
    *,
    now: float,
    robot_id: str,
    consent_epoch: int,
    logical_turn_id: int | str,
) -> bool:
    """Reject unsupported qualitative charge, exact range, or memory-as-sight claims."""
    if not isinstance(text, str):
        return True
    normalized = " ".join(text.split())
    if not normalized:
        return False
    cleaned_for_idiom = _SOCIAL_METAPHOR_RE.sub("", normalized)
    scope = dict(
        robot_id=robot_id, now=now, consent_epoch=consent_epoch, logical_turn_id=logical_turn_id,
    )
    for battery_match in _LITERAL_QUALITATIVE_BATTERY_RE.finditer(cleaned_for_idiom):
        if not claim_grant_allows(grant, **scope) or grant.kind not in {
            "battery_low", "status", "aux_status", "fuel_gauge",
        }:
            return True
        state = battery_match.group("state").lower()
        if _battery_claim_violates_grant(state, grant.measured_fields):
            return True
    for distance in _EXACT_DISTANCE_CLAIM_RE.finditer(normalized):
        if not claim_grant_allows(grant, **scope, required_field="tof_range_mm"):
            return True
        if _distance_claim_violates_grant(distance, grant.measured_fields["tof_range_mm"]):
            return True
    if _PRESENT_SIGHT_RE.search(cleaned_for_idiom):
        if not claim_grant_allows(grant, **scope, required_field="visual_observation"):
            return True
        observation = grant.measured_fields["visual_observation"]
        if not isinstance(observation, str) or not observation.strip():
            return True
    if _COMPLETED_GRASP_RE.search(normalized):
        if (not claim_grant_allows(grant, **scope, required_field="physical_grasp_verified")
                or grant.measured_fields["physical_grasp_verified"] is not True):
            return True
    return False
