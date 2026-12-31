"""Bound repeated approach pulses without granting motion authority."""


import math


class DockApproachProgress:
    """Job-local counter owned by one sequential docking coroutine.

    The default ``min_improvement_mm`` (1.0 mm) is a conservative software
    noise floor preventing sub-millimetre / one-ULP jitter from extending
    the pulse budget. This is neither calibrated precision nor a stall test.
    """

    def __init__(self, *, min_improvement_mm: float = 1.0) -> None:
        if type(min_improvement_mm) not in (int, float) or min_improvement_mm <= 0:
            raise ValueError("min_improvement_mm must be a positive finite number")
        try:
            if not math.isfinite(min_improvement_mm):
                raise ValueError("min_improvement_mm must be a positive finite number")
        except OverflowError as exc:
            raise ValueError("min_improvement_mm must be a positive finite number") from exc
        self.min_improvement_mm = float(min_improvement_mm)
        self.best_distance_mm: float | None = None
        self.failed_attempts = 0

    def observe(self, distance_mm: float) -> bool:
        """Request HOLD for invalid range or three observations without verified progress."""
        # Match DockPose's numeric contract without accepting bool or custom
        # comparison methods. Huge Python integers can overflow isfinite.
        if type(distance_mm) not in (int, float) or distance_mm <= 0:
            return True
        try:
            if not math.isfinite(distance_mm):
                return True
        except OverflowError:
            return True
        if (
            self.best_distance_mm is None
            or self.best_distance_mm - distance_mm >= self.min_improvement_mm
        ):
            self.best_distance_mm = distance_mm
            self.failed_attempts = 0
        else:
            self.failed_attempts += 1
        return self.failed_attempts >= 3
