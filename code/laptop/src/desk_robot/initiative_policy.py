"""Pure admission rules for the existing fleet initiative owner."""
from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from .observation_policy import receipt_age_is_current
from .personality_policy import (
    PersonalityProfile,
    fleet_speech_elapsed,
    profile_waits_beyond_fleet_floor,
)


def _valid_clock_value(value: object) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def _unset_stamp(value: object) -> bool:
    return type(value) is float and value == -math.inf


def _receipt_fence_allows(stamp: float, offered_at: float) -> bool:
    """Only an unset fence or a valid earlier monotonic stamp permits initiative."""
    return _unset_stamp(stamp) or (_valid_clock_value(stamp) and stamp <= offered_at)


def receipt_veto(
    *, now: float, offered_at: float, max_age: float, quiet_changed_at: float,
    latest_human_turn: Callable[[], float] | None,
    received_continuous_at: float | None = None,
    now_continuous: float | None = None,
    offered_turn_epoch: int | None = None,
    current_turn_epoch: Callable[[], int] | None = None,
    offered_quiet_revision: int | None = None,
    current_quiet_revision: Callable[[], int] | None = None,
) -> str | None:
    """Persistence and quiet toggles must not renew a receipt's lifetime."""
    if not _valid_clock_value(offered_at) or not receipt_age_is_current(
        received_at=offered_at,
        now=now,
        max_age=max_age,
        received_continuous_at=received_continuous_at,
        now_continuous=now_continuous,
    ):
        return "event_expired_before_admission"
    if not _receipt_fence_allows(quiet_changed_at, offered_at):
        return "quiet_transition_superseded_event"
    if offered_turn_epoch is not None or current_turn_epoch is not None:
        if current_turn_epoch is None:
            return "human_turn_superseded_event"
        try:
            active_epoch = current_turn_epoch()
        except Exception:
            return "human_turn_superseded_event"
        if offered_turn_epoch is None:
            if active_epoch is not None:
                return "human_turn_superseded_event"
        elif (
            type(offered_turn_epoch) is not int
            or offered_turn_epoch < 0
            or type(active_epoch) is not int
            or active_epoch < 0
            or active_epoch != offered_turn_epoch
        ):
            return "human_turn_superseded_event"
    if latest_human_turn is not None:
        try:
            human_at = latest_human_turn()
        except Exception:
            # A failed floor probe cannot authorize speech. Cancellation propagates.
            return "human_turn_superseded_event"
        if not _receipt_fence_allows(human_at, offered_at):
            return "human_turn_superseded_event"
    if offered_quiet_revision is not None:
        if (
            type(offered_quiet_revision) is not int
            or offered_quiet_revision < 0
            or current_quiet_revision is None
        ):
            return "quiet_transition_superseded_event"
        try:
            active_quiet_rev = current_quiet_revision()
        except Exception:
            return "quiet_transition_superseded_event"
        if type(active_quiet_rev) is not int or active_quiet_rev != offered_quiet_revision:
            return "quiet_transition_superseded_event"
    return None


def first_initiative_veto(*rules: tuple[str, Callable[[], bool]]) -> str | None:
    """Evaluate ordered predicates lazily; the first blocker owns the reason."""
    for reason, blocked in rules:
        if blocked():
            return reason
    return None


def quiet_veto_rules(
    *, local_quiet: bool, scheduled_quiet: bool,
) -> tuple[tuple[str, Callable[[], bool]], ...]:
    """Shared ordered manual/scheduled quiet rules across speech and activity."""
    return (
        ("manual_quiet", lambda: local_quiet),
        ("scheduled_quiet_hours", lambda: scheduled_quiet),
    )


def quiet_voice_reason(
    *, local_quiet: bool, scheduled_quiet: bool, human_active: Callable[[], bool],
) -> str | None:
    """Silence is a hard veto, independent of the available speech budget."""
    return first_initiative_veto(
        *quiet_veto_rules(local_quiet=local_quiet, scheduled_quiet=scheduled_quiet),
        ("human_floor_busy", human_active),
    )


def cooldown_pending(
    *, now: float, last: float, interval: float, prior_elapsed: float = 0.0,
) -> bool:
    """Invalid clocks block optional budget; older epochs do not consume it."""
    if (not _valid_clock_value(now) or not _valid_clock_value(interval)
            or not _valid_clock_value(prior_elapsed)):
        return True
    if _unset_stamp(last):
        return False if prior_elapsed == 0.0 else prior_elapsed < interval
    if not _valid_clock_value(last):
        return True
    elapsed = now - last
    return elapsed >= 0 and 0 <= elapsed + prior_elapsed < interval


def event_budget_reason(
    *, now: float, previous_event_at: float, fleet_spoken_at: float,
    event_window: float, speech_interval: float,
    fleet_prior_elapsed: float = 0.0,
) -> str | None:
    """Distinguish same-event deduplication from the shared speech floor."""
    return first_initiative_veto(
        ("duplicate_event_cooldown", lambda: cooldown_pending(
            now=now, last=previous_event_at, interval=event_window,
        )),
        ("fleet_speech_cooldown", lambda: cooldown_pending(
            now=now, last=fleet_spoken_at, interval=speech_interval,
            prior_elapsed=fleet_prior_elapsed,
        )),
    )


def battery_warning_pending(*, now: float, last: float) -> bool:
    """Minimum per-pet battery speech interval, independent of general speech settings."""
    return cooldown_pending(now=now, last=last, interval=120.0)


def event_cooldown(
    *, camera_derived: bool, direct_interaction: bool,
    speech_interval: float, interaction_interval: float,
) -> float:
    """Only deliberate noncamera interactions get the shorter budget."""
    if not _valid_clock_value(speech_interval):
        return math.inf
    if not camera_derived and direct_interaction:
        if not _valid_clock_value(interaction_interval):
            return math.inf
        return min(speech_interval, interaction_interval)
    return speech_interval


_CAMERA_SCENE_FILLER = frozenset({
    "a", "an", "the", "i", "we", "my", "our", "there", "is", "are", "was",
    "were", "have", "has", "see", "saw", "seen", "notice", "noticed",
    "show", "shows", "showed", "appeared", "appears", "just", "now", "new",
})
# Reordering these clauses or erasing spatial prepositions can change the
# scene or reverse motion direction, while adjacency synonyms still match.
_CAMERA_SCENE_ORDER_SENSITIVE = frozenset({
    "not", "no", "left", "right", "behind", "front", "under", "over", "above", "below",
    "inside", "outside", "before", "after", "moved", "moving", "approached",
    "leaving", "turned", "rotated", "vanished", "disappeared", "removed",
    "picked", "dropped", "fell", "on", "in", "at", "by", "near", "beside",
    "to", "from", "into", "onto", "toward", "towards", "away",
})


def _camera_text(description: str) -> str:
    return " ".join(unicodedata.normalize("NFC", description.casefold()).split())


def camera_scene_signature(description: str) -> str:
    """Group cautious lexical paraphrases without erasing spatial relations."""
    normalized = _camera_text(description)
    if not normalized.isascii():
        return normalized
    canonical = re.sub(
        r"\b(?:beside|next\s+to|close\s+to|adjacent\s+to)\b", "near", normalized,
    )
    words = re.findall(r"[a-z0-9]+", canonical)
    content = [word for word in words if word not in _CAMERA_SCENE_FILLER]
    if len(content) < 2:
        return normalized
    if any(word in _CAMERA_SCENE_ORDER_SENSITIVE for word in words):
        return " ".join(content)
    return " ".join(sorted(content))


def event_identity(
    *, robot_id: str, kind: str, description: str, camera_derived: bool,
    physical_event: bool,
) -> tuple[tuple[str | None, str, str], str]:
    """Separate physical eyewitnesses; camera dedup is a speech budget only."""
    owner = robot_id if not camera_derived and physical_event else None
    signature = (
        camera_scene_signature(description) if camera_derived
        else " ".join(description.casefold().split())
    )
    key = (owner, kind, ("camera:" if camera_derived else "other:") + signature)
    return key, signature


_EVENT_WINDOW_CAPACITY = 64


def event_window_has_capacity(
    entries: dict[tuple[str | None, str, str], float],
    key: tuple[str | None, str, str], *, now: float, window: float,
) -> bool:
    """Make room only by expiring old keys, never evict live admission fences."""
    if not _valid_clock_value(now) or not _valid_clock_value(window):
        return False
    if len(entries) >= _EVENT_WINDOW_CAPACITY:
        for expired in [
            key for key, stamp in entries.items()
            if not cooldown_pending(now=now, last=stamp, interval=window)
        ]:
            del entries[expired]
    return key in entries or len(entries) < _EVENT_WINDOW_CAPACITY


@dataclass(frozen=True)
class ActivityLocalVetoInput:
    """Immutable snapshot evaluated for deterministic activity reconsideration."""

    now: float
    group_last_spoken: float
    personality_wait_anchor: float | None
    personality_profile: PersonalityProfile
    speech_cooldown: float
    local_quiet: bool
    scheduled_quiet: bool
    dock_charging_inhibited: bool | Callable[[], bool]
    last_battery_low: bool | None
    group_last_spoken_prior_elapsed: float = 0.0


@dataclass(frozen=True)
class ActivityLocalVetoResult:
    """First matching local veto reason and synchronous anchor update."""

    reason: str | None
    personality_wait_anchor: float | None


def evaluate_activity_local_veto(
    inputs: ActivityLocalVetoInput,
) -> ActivityLocalVetoResult:
    """Pure ordered local activity veto matching PetController lazy evaluation."""
    elapsed = fleet_speech_elapsed(
        inputs.now,
        inputs.group_last_spoken,
        prior_elapsed=inputs.group_last_spoken_prior_elapsed,
    )
    anchor = inputs.personality_wait_anchor
    if (
        inputs.group_last_spoken_prior_elapsed == 0.0
        and anchor is not None
        and math.isfinite(inputs.group_last_spoken)
        and inputs.group_last_spoken < anchor
    ):
        anchor = inputs.group_last_spoken
    wait_elapsed = (
        fleet_speech_elapsed(
            inputs.now,
            anchor,
            prior_elapsed=(
                inputs.group_last_spoken_prior_elapsed
                if anchor == inputs.group_last_spoken else 0.0
            ),
        )
        if anchor is not None else None
    )

    def _dock_blocked() -> bool:
        probe = inputs.dock_charging_inhibited
        return bool(probe() if callable(probe) else probe)

    def _personality_wait() -> bool:
        nonlocal anchor
        waits = profile_waits_beyond_fleet_floor(
            inputs.personality_profile,
            elapsed=elapsed, base=inputs.speech_cooldown,
            wait_elapsed=wait_elapsed,
        )
        if waits and anchor is None and math.isfinite(inputs.group_last_spoken):
            anchor = inputs.group_last_spoken
        return waits

    reason = first_initiative_veto(
        *quiet_veto_rules(
            local_quiet=bool(inputs.local_quiet),
            scheduled_quiet=bool(inputs.scheduled_quiet),
        ),
        ("dock_charging_inhibited", _dock_blocked),
        ("battery_low", lambda: bool(inputs.last_battery_low)),
        ("invalid_fleet_speech_clock", lambda: elapsed is None),
        ("personality_cooldown", _personality_wait),
    )
    return ActivityLocalVetoResult(reason=reason, personality_wait_anchor=anchor)


_OSCILLATION_VERBS = frozenset({
    "moved", "moving", "swaying", "swayed", "shifting", "shifted",
    "fluttering", "fluttered", "waving", "waved", "rustling", "rustled",
})
_STATE_CHANGE_GUARDS = frozenset({
    "not", "no", "never", "left", "right",
    "vanished", "disappeared", "removed", "picked", "dropped", "fell",
    "approached",
})


def visual_episode_identity(
    kind: str,
    description: str,
    *,
    source_epoch: str = "",
    region_key: str = "",
) -> str:
    """Conservative visual episode key scoping recurring paraphrases to one epoch+region."""
    normalized = _camera_text(description)
    if not normalized.isascii():
        return f"{source_epoch}|{region_key}|{kind}|{normalized}"
    canonical = re.sub(
        r"\b(?:by|beside|next\s+to|close\s+to|adjacent\s+to)\b", "near", normalized,
    )
    words = re.findall(r"[a-z0-9]+", canonical)
    has_state_guard = any(w in _STATE_CHANGE_GUARDS for w in words)
    content: list[str] = []
    for word in words:
        if word in _CAMERA_SCENE_FILLER:
            continue
        if (
            not has_state_guard
            and len(word) >= 5
            and word.endswith("s")
            and not word.endswith(("ss", "us", "is"))
        ):
            word = word[:-1]
        if not has_state_guard and word in _OSCILLATION_VERBS:
            word = "oscillated"
        content.append(word)
    if len(content) < 2:
        sig = normalized
    elif any(word in _CAMERA_SCENE_ORDER_SENSITIVE for word in words):
        sig = " ".join(content)
    else:
        sig = " ".join(sorted(content))
    return f"{source_epoch}|{region_key}|{kind}|{sig}"
