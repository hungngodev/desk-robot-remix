"""Session-local, registered region probabilities and elapsed gaze dwell.

The owner binds one grid per pet and explicitly opted-in view. A producer must
supply observed intervals on the host monotonic clock. This module never opens
a camera, estimates a person's identity, writes history or authorizes an action.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from typing import Literal

import numpy as np

_MAX_AGE_US = 500_000
_MISSING = frozenset({
    "blink", "absent", "gap", "occluded", "out_of_frame", "off_desk", "unprojectable",
    "eye_occluded", "eye_out_of_frame", "unsynchronized", "ambiguous", "unknown",
    "lost_registration",
})


@dataclass(frozen=True, slots=True)
class GazeView:
    """Change revision after a camera, calibration, boot, pose or origin change."""

    source: Literal["head", "mac", "virtual"]
    space: Literal["desk", "viewport", "game"]
    revision: int
    consent_epoch: int

    def __post_init__(self) -> None:
        if ((self.source, self.space) not in (
            ("virtual", "game"), ("head", "desk"), ("mac", "desk"), ("mac", "viewport"),
        ) or any(type(v) is not int or v < 0 for v in (self.revision, self.consent_epoch))):
            raise ValueError("Invalid gaze source, space or revision")


@dataclass(frozen=True, slots=True)
class GazeFrame:
    """One observed interval. Unassigned probability stays unknown."""

    view: GazeView
    seq: int
    start_us: int
    end_us: int
    mass: tuple[tuple[float, ...], ...] = ()
    reason: str = "tracked"
    track_id: int | None = None  # session-local head region

    def __post_init__(self) -> None:
        if (not isinstance(self.view, GazeView)
                or any(type(v) is not int or v < 0 for v in (self.seq, self.start_us, self.end_us))
                or not 0 < self.end_us - self.start_us <= 1_000_000
                or type(self.mass) is not tuple):
            raise ValueError("Invalid gaze interval")
        if self.reason != "tracked":
            if self.reason not in _MISSING or self.mass or self.track_id is not None:
                raise ValueError("Missing gaze cannot carry an estimate")
            return
        if (type(self.track_id) is not int or self.track_id <= 0
                or not 1 <= len(self.mass) <= 64
                or any(type(row) is not tuple or not 1 <= len(row) <= 64
                       or len(row) != len(self.mass[0]) for row in self.mass)
                or any(type(p) not in (float, int) or not 0 <= p <= 1
                       for row in self.mass for p in row)
                or self.known_mass > 1 + 1e-12):
            raise ValueError("Invalid gaze track or probability map")

    @property
    def known_mass(self) -> float:
        return math.fsum(p for row in self.mass for p in row)


class GazeDwell:
    """Fixed-size transient maps. Gaps receive no probability from adjacent frames."""

    def __init__(self, rows: int, cols: int):
        if any(type(n) is not int or not 1 <= n <= 64 for n in (rows, cols)):
            raise ValueError("Invalid gaze grid dimensions")
        self._dwell_us = np.zeros((rows, cols))
        self.bind(None)

    def bind(self, view: GazeView | None) -> None:
        """Bind only under current consent. Revoke with None and rotate the epoch."""
        if view is not None and not isinstance(view, GazeView):
            raise ValueError("Invalid gaze binding")
        if view is not None and view == self._view:
            return
        self._view = view
        self._last: GazeFrame | None = None
        self._track: int | None = None
        self._start_us = 0
        self._dwell_us.fill(0)
        self._missing: Counter[str] = Counter()

    def observe(self, frame: GazeFrame, *, now_us: int) -> bool:
        if (not isinstance(frame, GazeFrame) or frame.view != self._view
                or type(now_us) is not int or not 0 <= now_us - frame.end_us <= _MAX_AGE_US
                or (frame.mass and (len(frame.mass), len(frame.mass[0])) != self._dwell_us.shape)):
            return False
        last = self._last
        if last and (frame.seq <= last.seq or frame.start_us < last.end_us):
            return False
        if frame.reason == "lost_registration":
            self.bind(None)
            return False
        if frame.track_id and self._track not in (None, frame.track_id):
            self.bind(None)
            self.bind(frame.view)
            last = None
        if last is None:
            self._start_us = frame.start_us
        elif frame.start_us > last.end_us:
            self._missing["gap"] += frame.start_us - last.end_us
        dt = frame.end_us - frame.start_us
        if frame.mass:
            self._track = frame.track_id
            self._dwell_us += np.array(frame.mass) * dt
            unknown = max(0.0, 1 - frame.known_mass)
            if unknown:
                self._missing["uncertain"] += unknown * dt
        else:
            self._missing[frame.reason] += dt
        self._last = frame
        return True

    def _current(self, view: GazeView, now_us: int) -> GazeFrame | None:
        frame = self._last
        if (frame and frame.view == view and type(now_us) is int
                and 0 <= now_us - frame.end_us <= _MAX_AGE_US):
            return frame
        return None

    def summary(self, view: GazeView, *, now_us: int) -> dict | None:
        """Only coarse, current evidence. Past dwell cannot supply a missing estimate."""
        frame = self._current(view, now_us)
        if frame is None or not frame.known_mass:
            return None
        ranked = sorted(
            ((p, r, c) for r, row in enumerate(frame.mass) for c, p in enumerate(row) if p),
            key=lambda cell: -cell[0],
        )
        return {
            "source": view.source, "space": view.space, "revision": view.revision,
            "seq": frame.seq, "captured_us": frame.end_us,
            "unknown_mass": max(0.0, 1 - frame.known_mass),
            "coverage": float(self._dwell_us.sum()) / (frame.end_us - self._start_us),
            "ambiguous": ranked[0][0] <= 0.5,
            "hotspots": [
                {"row": r, "col": c, "probability": p, "dwell_s": float(self._dwell_us[r, c]) / 1e6}
                for p, r, c in ranked[:3]
            ],
        }

    def report(self, view: GazeView, *, now_us: int) -> dict | None:
        """Local evaluation only. Never send full maps to a model or memory."""
        frame = self._current(view, now_us)
        if frame is None:
            return None
        elapsed = frame.end_us - self._start_us
        return {
            "elapsed_s": elapsed / 1e6, "coverage": float(self._dwell_us.sum()) / elapsed,
            "unknown_s": sum(self._missing.values()) / 1e6,
            "unknown_by_reason_s": {k: v / 1e6 for k, v in self._missing.items()},
            "dwell_s": (self._dwell_us / 1e6).tolist(),
            "instantaneous": {
                "seq": frame.seq, "captured_us": frame.end_us, "reason": frame.reason,
                "probability": (np.array(frame.mass) if frame.mass
                                else np.zeros(self._dwell_us.shape)).tolist(),
                "unknown_mass": max(0.0, 1 - frame.known_mass),
            },
        }
