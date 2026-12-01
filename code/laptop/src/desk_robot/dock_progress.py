"""Bound repeated approach pulses without granting motion authority."""


import math


class DockApproachProgress:
    """Job-local counter owned by one sequential docking coroutine."""

    def __init__(self) -> None:
        self.best_distance_mm: float | None = None
        self.failed_attempts = 0

    def observe(self, distance_mm: float) -> bool:
        """Request HOLD for invalid range or three non-improving observations."""
        # Match DockPose's numeric contract without accepting bool or custom
        # comparison methods. Huge Python integers can overflow isfinite.
        if type(distance_mm) not in (int, float) or distance_mm <= 0:
            return True
        try:
            if not math.isfinite(distance_mm):
                return True
        except OverflowError:
            return True
        if self.best_distance_mm is None or distance_mm < self.best_distance_mm:
            self.best_distance_mm = distance_mm
            self.failed_attempts = 0
        else:
            self.failed_attempts += 1
        return self.failed_attempts >= 3
