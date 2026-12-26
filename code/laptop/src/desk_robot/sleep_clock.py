"""Sleep-aware monotonic timing helpers for Mac hardware deadlines.

On macOS, ``time.monotonic()`` backs onto ``mach_absolute_time()``, which stops
advancing while the host sleeps. ``time.CLOCK_MONOTONIC`` advances across
Mac sleep (``mach_continuous_time``) and Linux ``time.CLOCK_BOOTTIME`` similarly
accounts for suspend intervals. Comparing both clocks prevents stalled deadlines
or stale camera receipts from remaining valid after a laptop wake.
"""
from __future__ import annotations

import math
import sys
import time
from dataclasses import dataclass


def continuous_clock_supported() -> bool:
    """Return True when the OS exposes a suspend-inclusive monotonic clock."""
    return (
        (sys.platform == "darwin" and hasattr(time, "CLOCK_MONOTONIC"))
        or hasattr(time, "CLOCK_BOOTTIME")
    )


def is_valid_clock_sample(value: object) -> bool:
    """Reject booleans, non-numeric values, non-finite values, and negatives."""
    if type(value) not in (int, float):
        return False
    try:
        seconds = float(value)
    except OverflowError:
        return False
    return math.isfinite(seconds) and seconds >= 0.0


def continuous_monotonic_sample() -> tuple[float, bool]:
    """Return ``(seconds, is_continuous)`` with explicit fallback provenance."""
    if sys.platform == "darwin" and hasattr(time, "CLOCK_MONOTONIC"):
        return time.clock_gettime(time.CLOCK_MONOTONIC), True
    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME), True
    return time.monotonic(), False


def continuous_monotonic() -> float:
    """Return a monotonic clock in seconds that includes host sleep when available."""
    sample, _ = continuous_monotonic_sample()
    return sample


@dataclass(frozen=True, slots=True)
class ClockStamp:
    """Paired awake monotonic and optional suspend-inclusive clock samples."""

    awake_s: float
    continuous_s: float | None = None

    def elapsed_since(self, start: ClockStamp) -> tuple[float | None, str | None]:
        """Return validated ``(elapsed_seconds, error_reason)`` since ``start``.

        Delegates to ``validate_elapsed_with_sleep``; if ``start.continuous_s`` is
        set and ``self.continuous_s`` is ``None``, that helper reads
        ``continuous_monotonic()``.
        """
        return validate_elapsed_with_sleep(
            start.awake_s,
            start.continuous_s,
            now_monotonic=self.awake_s,
            now_continuous=self.continuous_s,
        )


def validate_elapsed_with_sleep(
    start_monotonic: float,
    start_continuous: float | None = None,
    *,
    now_monotonic: float | None = None,
    now_continuous: float | None = None,
    require_continuous: bool = False,
    continuous_provenance: bool | None = None,
) -> tuple[float | None, str | None]:
    """Return ``(elapsed_seconds, error_reason)`` across awake and sleep clocks.

    Any missing, non-finite, negative, or regressed clock fails closed so
    ``NaN`` or clock regression can never pass an ``elapsed <= max_age`` check.
    """
    if not is_valid_clock_sample(start_monotonic):
        return None, "invalid_monotonic_clock"
    try:
        mono_now = time.monotonic() if now_monotonic is None else now_monotonic
    except OSError:
        return None, "invalid_monotonic_clock"
    if not is_valid_clock_sample(mono_now):
        return None, "invalid_monotonic_clock"
    try:
        elapsed = float(mono_now) - float(start_monotonic)
    except OverflowError:
        return None, "invalid_monotonic_clock"
    if not math.isfinite(elapsed) or elapsed < 0.0:
        return None, "regressed_monotonic_clock"

    if require_continuous and (
        start_continuous is None
        or continuous_provenance is False
        or (now_continuous is None and not continuous_clock_supported())
    ):
        return None, "suspend_clock_unavailable"

    if start_continuous is not None:
        if not is_valid_clock_sample(start_continuous):
            return None, "invalid_continuous_clock"
        try:
            cont_now = continuous_monotonic() if now_continuous is None else now_continuous
        except OSError:
            return None, "suspend_clock_unavailable"
        if not is_valid_clock_sample(cont_now):
            return None, "invalid_continuous_clock"
        try:
            cont_elapsed = float(cont_now) - float(start_continuous)
        except OverflowError:
            return None, "invalid_continuous_clock"
        if not math.isfinite(cont_elapsed) or cont_elapsed < 0.0:
            return None, "regressed_continuous_clock"
        if cont_elapsed > elapsed:
            elapsed = cont_elapsed
    return elapsed, None


def elapsed_with_sleep(
    start_monotonic: float,
    start_continuous: float | None = None,
    *,
    now_monotonic: float | None = None,
    now_continuous: float | None = None,
) -> float:
    """Return maximum elapsed seconds across monotonic and sleep-aware clocks.

    Returns ``math.inf`` on invalid, non-finite, negative, or regressed clocks so
    callers fail closed.
    """
    elapsed, reason = validate_elapsed_with_sleep(
        start_monotonic,
        start_continuous,
        now_monotonic=now_monotonic,
        now_continuous=now_continuous,
    )
    if reason is not None or elapsed is None:
        return math.inf
    return elapsed
