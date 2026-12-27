"""Pure admission and settlement for optional OLED cues, not an emotion model."""
from __future__ import annotations

from dataclasses import dataclass

from .sleep_clock import is_valid_clock_sample

MODEL_MOODS = ("neutral", "happy", "thinking", "surprised")


def cooldown_pending(
    *, now: float, last: float, interval: float, prior_elapsed: float = 0.0,
) -> bool:
    """Canonical monotonic cooldown check shared by expression and pet helpers."""
    if (
        not is_valid_clock_sample(now)
        or not is_valid_clock_sample(interval)
        or not is_valid_clock_sample(prior_elapsed)
    ):
        return True
    if interval <= 0:
        return False
    if last == float("-inf"):
        return False if prior_elapsed == 0.0 else prior_elapsed < interval
    if not is_valid_clock_sample(last):
        return True
    elapsed = now - last
    return elapsed >= 0 and 0 <= elapsed + prior_elapsed < interval


def model_mood_event(mood: object) -> str | None:
    """Accept only an explicit model-selected cosmetic expression."""
    if type(mood) is str and mood in MODEL_MOODS:
        return "mood:" + mood
    return None


@dataclass(frozen=True, slots=True)
class FaceCueReservation:
    at: float
    previous_cue_at: float

    def settled_cue_at(self, current_cue_at: float, *, acknowledged: bool) -> float:
        """Undo only our own unacknowledged reservation, never a newer one."""
        if not acknowledged and current_cue_at == self.at:
            return self.previous_cue_at
        return current_cue_at


def reserve_face_cue(
    now: float, *, last_cue_at: float, last_attempt_at: float,
    cooldown_s: float, retry_s: float,
) -> FaceCueReservation | None:
    """Reserve both budgets; failed sends still consume the attempt budget."""
    if (
        cooldown_pending(now=now, last=last_cue_at, interval=cooldown_s)
        or cooldown_pending(now=now, last=last_attempt_at, interval=retry_s)
        or cooldown_s <= 0
        or retry_s <= 0
    ):
        return None
    return FaceCueReservation(at=now, previous_cue_at=last_cue_at)
