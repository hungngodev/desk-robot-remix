"""Pure admission and settlement for optional OLED cues, not an emotion model."""
from __future__ import annotations

import array
import math
from dataclasses import dataclass

from .sleep_clock import is_valid_clock_sample

MODEL_MOODS = ("neutral", "happy", "thinking", "surprised")


@dataclass(frozen=True, slots=True)
class ExpressionStyle:
    """Compact head-local idle timing/movement preferences (no prompts or history)."""

    blink_cadence_s: float = 4.0
    gaze_curiosity: float = 0.5
    resting_mood: str = "neutral"

    def __post_init__(self) -> None:
        if (
            not is_valid_clock_sample(self.blink_cadence_s)
            or not 1.5 <= self.blink_cadence_s <= 12.0
        ):
            raise ValueError("blink_cadence_s must be in [1.5, 12.0]")
        if not is_valid_clock_sample(self.gaze_curiosity) or not 0.0 <= self.gaze_curiosity <= 1.0:
            raise ValueError("gaze_curiosity must be in [0.0, 1.0]")
        if self.resting_mood not in MODEL_MOODS:
            raise ValueError(f"Unsupported resting_mood: {self.resting_mood!r}")

    def as_dict(self) -> dict[str, float | str]:
        return {
            "blink_cadence_s": round(float(self.blink_cadence_s), 2),
            "gaze_curiosity": round(float(self.gaze_curiosity), 2),
            "resting_mood": self.resting_mood,
        }


def derive_expression_style(character: str) -> ExpressionStyle:
    """Map plain-language character traits to compact head-local idle timing."""
    text = character.casefold() if isinstance(character, str) else ""
    curiosity = 0.5
    cadence = 4.0
    mood = "neutral"
    if any(w in text for w in ("curious", "playful", "energetic", "excited", "mischievous")):
        curiosity = 0.8
        cadence = 3.0
        mood = "happy"
    elif any(w in text for w in ("calm", "sleepy", "quiet", "shy", "chill", "relaxed")):
        curiosity = 0.25
        cadence = 5.5
        mood = "neutral"
    elif any(w in text for w in ("thoughtful", "analytical", "studious", "focused")):
        curiosity = 0.45
        cadence = 4.5
        mood = "thinking"
    return ExpressionStyle(
        blink_cadence_s=cadence,
        gaze_curiosity=curiosity,
        resting_mood=mood,
    )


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


def simulated_face_state(event: str) -> str:
    """Map a simulated head's known mood event to the displayed face state."""
    mood = event.removeprefix("mood:")
    if model_mood_event(mood) == event:
        return mood
    return event.removeprefix("face_")


def speech_envelope_level(pcm16: bytes) -> float:
    """Compute normalized RMS amplitude [0.0, 1.0] from mono 16-bit LE PCM bytes."""
    if not isinstance(pcm16, (bytes, bytearray)) or not pcm16:
        return 0.0
    if len(pcm16) % 2 != 0:
        raise ValueError("PCM16 payload must have an even byte length")
    samples = array.array("h")
    samples.frombytes(pcm16)
    rms = math.sqrt(sum(float(s) * float(s) for s in samples) / len(samples))
    return max(0.0, min(1.0, rms / 16384.0))


def resolve_face_state(
    mood: str = "neutral",
    *,
    resting_mood: str = "neutral",
    speaking: bool = False,
    listening: bool = False,
    quiet: bool = False,
    stopped: bool = False,
    fault: bool = False,
) -> str:
    """Resolve displayed face state with strict safety/listening priority."""
    if stopped or fault:
        return "stopped"
    if listening:
        return "listening"
    if speaking:
        return "speaking"
    if quiet:
        return "quiet"
    if mood in MODEL_MOODS:
        return mood
    return resting_mood if resting_mood in MODEL_MOODS else "neutral"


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
