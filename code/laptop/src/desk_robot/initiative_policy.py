"""Pure admission rules for the existing fleet initiative owner."""
from __future__ import annotations

import math
import re
from collections.abc import Callable

from .observation_policy import receipt_age_is_current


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
) -> str | None:
    """Persistence and quiet toggles must not renew a receipt's lifetime."""
    if not _valid_clock_value(offered_at) or not receipt_age_is_current(
        received_at=offered_at, now=now, max_age=max_age,
    ):
        return "event_expired_before_admission"
    if not _receipt_fence_allows(quiet_changed_at, offered_at):
        return "quiet_transition_superseded_event"
    if latest_human_turn is not None:
        try:
            human_at = latest_human_turn()
        except Exception:
            # A failed floor probe cannot authorize speech. Cancellation propagates.
            return "human_turn_superseded_event"
        if not _receipt_fence_allows(human_at, offered_at):
            return "human_turn_superseded_event"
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


def quiet_voice_veto(
    *, local_quiet: bool, scheduled_quiet: bool, human_active: Callable[[], bool],
) -> bool:
    """Compatibility predicate for callers that only require a boolean."""
    return quiet_voice_reason(
        local_quiet=local_quiet, scheduled_quiet=scheduled_quiet, human_active=human_active,
    ) is not None


def cooldown_pending(*, now: float, last: float, interval: float) -> bool:
    """Invalid clocks block optional budget; older epochs do not consume it."""
    if not _valid_clock_value(now) or not _valid_clock_value(interval):
        return True
    if _unset_stamp(last):
        return False
    if not _valid_clock_value(last):
        return True
    return 0 <= now - last < interval


def event_budget_reason(
    *, now: float, previous_event_at: float, fleet_spoken_at: float,
    event_window: float, speech_interval: float,
) -> str | None:
    """Distinguish same-event deduplication from the shared speech floor."""
    return first_initiative_veto(
        ("duplicate_event_cooldown", lambda: cooldown_pending(
            now=now, last=previous_event_at, interval=event_window,
        )),
        ("fleet_speech_cooldown", lambda: cooldown_pending(
            now=now, last=fleet_spoken_at, interval=speech_interval,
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
    "not", "no", "left", "right", "behind", "front", "under", "over",
    "inside", "outside", "before", "after", "moved", "moving", "approached",
    "leaving", "turned", "rotated", "vanished", "disappeared", "removed",
    "picked", "dropped", "fell", "on", "in", "at", "by", "near", "beside",
    "to", "from", "into", "onto", "toward", "towards", "away",
})


def camera_scene_signature(description: str) -> str:
    """Group cautious lexical paraphrases without erasing spatial relations."""
    normalized = " ".join(description.casefold().split())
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
