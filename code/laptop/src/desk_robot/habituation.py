"""Bounded, volatile habituation for optional initiative and context only.

The existing camera policy is a sliding inactivity window: a repeat renews
its last-seen time, and habituation expires at exactly window_s of silence.
This is a candidate software policy, not a learned sensory or safety model.
"""
from __future__ import annotations

from typing import Generic, Hashable, TypeVar

from .sensor_event_contract import is_finite_number
from .sleep_clock import is_valid_clock_sample, validate_elapsed_with_sleep

K = TypeVar("K", bound=Hashable)


class HabituationWindow(Generic[K]):
    """Count sleep only between paired observations; never mix clock origins."""

    def __init__(self, window_s: float = 900.0, capacity: int = 64) -> None:
        if not is_finite_number(window_s) or window_s <= 0:
            raise ValueError("habituation window must be finite and positive")
        if type(capacity) is not int or capacity <= 0:
            raise ValueError("habituation capacity must be a positive integer")
        self._window_s = float(window_s)
        self._capacity = capacity
        self._entries: dict[K, tuple[float, float | None, int]] = {}
        self._epoch: tuple[int, int | None] | None = None

    def reset(self) -> None:
        self._entries.clear()
        self._epoch = None

    def close(self, key: K) -> None:
        """Close an active episode (e.g. observed object removal) so a return is fresh."""
        self._entries.pop(key, None)

    def keys(self) -> tuple[K, ...]:
        """Return currently tracked episode keys."""
        return tuple(self._entries)

    def begin_epoch(self, epoch: tuple[int, int | None]) -> None:
        if self._epoch != epoch:
            self.reset()
            self._epoch = epoch

    def _count(self, key: K, now: float, continuous_at: float | None) -> int | None:
        """Zero after inactivity; None when a sample cannot establish elapsed time."""
        if not is_finite_number(now) or (
            continuous_at is not None and (now < 0 or not is_valid_clock_sample(continuous_at))
        ):
            return None
        previous = self._entries.get(key)
        if previous is None:
            return 0
        seen, seen_continuous, count = previous
        if seen_continuous is None or continuous_at is None:
            # An explicit awake-only timestamp cannot acquire a second clock later.
            if now < seen:
                return None
            elapsed = now - seen
        else:
            elapsed, _ = validate_elapsed_with_sleep(
                seen, seen_continuous, now_monotonic=now, now_continuous=continuous_at,
            )
            if elapsed is None:
                return None
        return count if elapsed < self._window_s else 0

    def record(self, key: K, now: float, *, continuous_at: float | None = None) -> bool:
        """Record an admitted observation; reject invalid or regressing time."""
        count = self._count(key, now, continuous_at)
        if count is None:
            return False
        self._entries.pop(key, None)
        if len(self._entries) >= self._capacity:
            del self._entries[next(iter(self._entries))]
        self._entries[key] = (now, continuous_at, count + 1)
        return True

    def refresh_if_repeated(
        self, key: K, now: float, *, continuous_at: float | None = None,
    ) -> bool:
        """Suppress a repeat, without admitting a new stimulus prematurely."""
        count = self._count(key, now, continuous_at)
        if count is None:
            return True  # Invalid time cannot justify optional initiative.
        if not count:
            self._entries.pop(key, None)
            return False
        self.record(key, now, continuous_at=continuous_at)
        return True

    def recent_repeats(
        self, now: float, *, continuous_at: float | None = None,
    ) -> dict[K, int]:
        """Current burst counts, not lifetime frequencies or verified actions."""
        repeats = {}
        for key in self._entries:
            count = self._count(key, now, continuous_at)
            if count is None and continuous_at is not None:
                # A bad sleep clock cannot lift a still-active awake-time veto.
                # This read never renews the window or admits an observation.
                count = self._count(key, now, None)
            if count is not None and count >= 2:
                repeats[key] = count
        return repeats
