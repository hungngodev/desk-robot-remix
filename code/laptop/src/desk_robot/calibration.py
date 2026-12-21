from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import re
import stat
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Self

import numpy as np
from numpy.typing import NDArray
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    StrictFloat,
    model_validator,
)

from .json_strict import make_unique_pairs_hook
from .private_files import is_private_robot_id, read_private_text, replace_private_text

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_MAX_EXPIRED_DIGESTS = 64


def calibration_digest(contents: str) -> str:
    """Stable SHA-256 digest of a serialized calibration payload."""
    return hashlib.sha256(contents.encode("utf-8")).hexdigest()


def parse_aware_utc_datetime(value: object, *, label: str = "expires_at") -> datetime:
    """Require an ISO-8601 timezone-aware timestamp normalized to UTC."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Invalid timezone-aware {label}")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Invalid timezone-aware {label}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label} must include timezone offset")
    return parsed.astimezone(UTC)


def _read_expiry_state(
    sidecar: Path, *, label: str,
) -> tuple[datetime | None, list[str]]:
    try:
        raw = read_private_text(sidecar)
    except FileNotFoundError:
        return None, []
    try:
        state = json.loads(raw, object_pairs_hook=_unique_calibration_json_fields)
    except ValueError as exc:
        raise ValueError(f"{label} expiry state is corrupt") from exc
    if (not isinstance(state, dict) or type(state.get("version")) is not int
            or state["version"] != 1):
        raise ValueError(f"{label} expiry state is corrupt")
    if set(state) != {"version", "high_water_utc", "expired_digests"}:
        raise ValueError(f"{label} expiry state is corrupt")
    hw_raw = state["high_water_utc"]
    if hw_raw is None:
        raise ValueError(f"{label} expiry state is corrupt")
    high_water = parse_aware_utc_datetime(hw_raw, label=f"{label} high_water_utc")
    digests = state["expired_digests"]
    if (
        not isinstance(digests, list)
        or len(digests) > _MAX_EXPIRED_DIGESTS
        or any(not isinstance(item, str) or _HEX64_RE.fullmatch(item) is None for item in digests)
    ):
        raise ValueError(f"{label} expiry state is corrupt")
    return high_water, digests


def verify_durable_calibration_expiry(
    path: Path,
    digest: str,
    expires_at: datetime,
    *,
    now_utc: datetime,
    label: str = "Calibration",
    monotonic_expired: bool = False,
) -> None:
    """Serialize the complete state transaction across processes and threads."""
    lock_path = path.with_name(f".{path.name}.expiry_state.lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise ValueError(f"{label} expiry lock must be an owner-only regular file")
        fcntl.flock(fd, fcntl.LOCK_EX)
        _verify_durable_calibration_expiry_unlocked(
            path, digest, expires_at, now_utc=now_utc, label=label,
            monotonic_expired=monotonic_expired,
        )
    finally:
        os.close(fd)


def _verify_durable_calibration_expiry_unlocked(
    path: Path,
    digest: str,
    expires_at: datetime,
    *,
    now_utc: datetime,
    label: str = "Calibration",
    monotonic_expired: bool = False,
) -> None:
    """Enforce persistent high-water UTC and expired-digest latching on disk."""
    sidecar = path.with_name(f".{path.name}.expiry_state.json")
    high_water, expired = _read_expiry_state(sidecar, label=label)
    if digest in expired:
        raise ValueError(f"{label} expired; re-calibrate before use")
    if high_water is not None and now_utc < high_water:
        raise ValueError(
            f"{label} wall clock rolled back before recorded high-water time; "
            "re-calibrate before use"
        )
    new_hw = now_utc if high_water is None or now_utc > high_water else high_water
    if (
        monotonic_expired
        or now_utc >= expires_at
        or (high_water is not None and high_water >= expires_at)
    ):
        updated = [*[d for d in expired if d != digest], digest][-_MAX_EXPIRED_DIGESTS:]
        replace_private_text(sidecar, json.dumps({
            "version": 1,
            "high_water_utc": new_hw.isoformat(),
            "expired_digests": updated,
        }), fsync_dir=True)
        raise ValueError(f"{label} expired; re-calibrate this robot before use")
    if high_water is None or now_utc > high_water:
        replace_private_text(sidecar, json.dumps({
            "version": 1,
            "high_water_utc": new_hw.isoformat(),
            "expired_digests": expired,
        }), fsync_dir=True)


def check_expiry_deadline(
    *,
    expires_at: datetime | None,
    expiry_deadline: float | None,
    expired_latched: bool,
    source_path: Path | None,
    source_digest: str | None,
    label: str = "Calibration",
    durable: bool = True,
) -> tuple[float | None, bool]:
    """Shared in-process monotonic clamp + durable anti-rollback check."""
    if expires_at is None:
        return expiry_deadline, expired_latched
    if expired_latched:
        raise ValueError(f"{label} expired; re-calibrate this robot before use")
    now_utc = datetime.now(UTC)
    now_mono = monotonic()
    remaining = (expires_at - now_utc).total_seconds()
    deadline = now_mono + remaining
    new_deadline = (
        deadline if expiry_deadline is None or deadline < expiry_deadline else expiry_deadline
    )
    expired = now_utc >= expires_at or now_mono >= new_deadline
    if source_path is not None and source_digest is not None and (durable or expired):
        verify_durable_calibration_expiry(
            source_path, source_digest, expires_at, now_utc=now_utc, label=label,
            monotonic_expired=now_mono >= new_deadline,
        )
    if expired:
        raise ValueError(f"{label} expired; re-calibrate this robot before use")
    return new_deadline, False


_unique_calibration_json_fields = make_unique_pairs_hook("Duplicate calibration JSON field: ")


class Calibration(BaseModel):
    simulation_only: bool = Field(default=False, strict=True)
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    measured: bool = Field(default=False, strict=True)
    # Bind physical measurements to the configured robot, not the file path.
    # Explicit operator expiry; legacy files have no known expiry.
    expires_at: AwareDatetime | None = None
    _expiry_deadline: float | None = PrivateAttr(default=None)
    _expired_latched: bool = PrivateAttr(default=False)
    _source_path: Path | None = PrivateAttr(default=None)
    _source_digest: str | None = PrivateAttr(default=None)
    image_width: int = Field(gt=0, strict=True)
    image_height: int = Field(gt=0, strict=True)
    pixel_points: list[tuple[StrictFloat, StrictFloat]] = Field(min_length=4)
    ground_points_mm: list[tuple[StrictFloat, StrictFloat]] = Field(min_length=4)
    work_area_mm: tuple[StrictFloat, StrictFloat, StrictFloat, StrictFloat]
    grip_ground_mm: tuple[StrictFloat, StrictFloat]
    # Conservative measured lower bound over the loaded jaw/lift sweep, after
    # desk unevenness, assembly tolerance and measurement error are deducted.
    # A 2D homography or commanded servo angle cannot supply this evidence.
    pickup_floor_clearance_mm: float | None = Field(default=None, strict=True, gt=0)
    lifted_roi_px: tuple[StrictFloat, StrictFloat, StrictFloat, StrictFloat]
    grip_open: int = Field(default=60, strict=True, ge=60, le=120)
    grip_closed: int = Field(default=110, strict=True, ge=60, le=120)
    # Configure measured FSR on ADS1115 channel 1 before a real grip.
    grip_force_delta_raw: int | None = Field(default=None, strict=True, ge=50, le=20000)
    grip_force_limit_raw: int | None = Field(default=None, strict=True, ge=100, le=30000)
    grip_force_sign: int = Field(default=1, strict=True)
    # WROOM permits at most four servo degrees per completed jaw conversion.
    # Do not let the Mac assume a larger physical angle than firmware moved.
    grip_step_deg: int = Field(default=4, strict=True, ge=1, le=4)
    lift_down: int = Field(default=60, strict=True, ge=60, le=120)
    lift_up: int = Field(default=110, strict=True, ge=60, le=120)
    alignment_tolerance_mm: float = Field(default=8, gt=0, le=30)
    min_confidence: float = Field(default=0.45, ge=0.1, le=1)
    min_lift_displacement_px: float = Field(default=20, ge=5)
    max_reprojection_error_mm: float = Field(default=3, gt=0, le=10)
    servo_settle_seconds: float = Field(default=2, ge=0.5, le=5)
    hold_seconds: float = Field(default=0.7, ge=0.5, le=3)
    # Confirm motor polarity on stands before setting measured=true.
    turn_sign: int = Field(default=1, strict=True)
    forward_sign: int = Field(default=1, strict=True)
    # Recorded physical owner metadata, never an implicit motion permit.
    robot_id: str | None = Field(default=None, strict=True, min_length=1, max_length=160)
    head_device_id: str | None = Field(default=None, strict=True, min_length=1, max_length=160)

    @model_validator(mode="after")
    def geometry(self) -> Self:
        if self.robot_id is not None and not is_private_robot_id(self.robot_id):
            raise ValueError("Invalid calibration robot_id")
        if len(self.pixel_points) != len(self.ground_points_mm):
            raise ValueError("Calibration point pairs must have equal length")
        for x, y in self.pixel_points:
            if not 0 <= x < self.image_width or not 0 <= y < self.image_height:
                raise ValueError("Calibration points outside image")
        x0, y0, x1, y1 = self.work_area_mm
        a, b, c, d = self.lifted_roi_px
        if (
            not x0 < x1
            or not y0 < y1
            or not (0 <= a < c <= self.image_width and 0 <= b < d <= self.image_height)
        ):
            raise ValueError("Work area and lifted ROI must be valid rectangles")
        if self.grip_force_sign not in {-1, 1}:
            raise ValueError("FSR polarity must be 1 or -1")
        if (self.grip_force_delta_raw is None) != (self.grip_force_limit_raw is None):
            raise ValueError("Measured gripper contact and upper limit must both be set")
        if (self.grip_force_delta_raw is not None
                and self.grip_force_limit_raw <= self.grip_force_delta_raw):
            raise ValueError("Gripper force ceiling must exceed contact threshold")
        if self.grip_open == self.grip_closed:
            raise ValueError("Gripper open and close cannot be identical")
        if self.lift_down == self.lift_up:
            raise ValueError("Lift down and up cannot be identical")
        if self.turn_sign not in {-1, 1} or self.forward_sign not in {-1, 1}:
            raise ValueError("Motor polarity signs must be -1 or 1")
        for field_name in ("robot_id", "head_device_id"):
            value = getattr(self, field_name)
            if value is not None and value.strip() != value:
                raise ValueError(
                    f"Calibration {field_name} must not have leading or trailing whitespace"
                )
        if not self.within(self.grip_ground_mm):
            raise ValueError("Gripping point outside work area")
        self.matrix()  # reject degenerate or inaccurate point pairs immediately
        return self

    def matrix(self) -> NDArray[np.float64]:
        source = np.array(self.pixel_points, dtype=float)
        target = np.array(self.ground_points_mm, dtype=float)
        if np.linalg.matrix_rank(np.column_stack((source, np.ones(len(source))))) < 3:
            raise ValueError("Calibration points are collinear")
        rows = []
        # Finite input coordinates can still overflow the products. Reject
        # the derived values before passing them into LAPACK.
        with np.errstate(over="ignore", invalid="ignore"):
            for (x, y), (u, v) in zip(source, target, strict=True):
                rows.extend((
                    [x, y, 1, 0, 0, 0, -u * x, -u * y],
                    [0, 0, 0, x, y, 1, -v * x, -v * y],
                ))
        design = np.array(rows)
        if not np.isfinite(design).all():
            raise ValueError("Nonfinite calibration design")
        if np.linalg.matrix_rank(design) < 8:
            raise ValueError("Degenerate homography point pairs")
        h = np.append(np.linalg.lstsq(design, target.reshape(-1), rcond=None)[0], 1).reshape(3, 3)
        if not np.isfinite(h).all() or abs(np.linalg.det(h)) < 1e-12:
            raise ValueError("Invalid homography")
        # A linear denominator w(x, y) crosses or approaches zero inside the
        # convex hull iff its min and max at correspondence vertices do.
        ws = h[2, 0] * source[:, 0] + h[2, 1] * source[:, 1] + h[2, 2]
        if not np.isfinite(ws).all() or (float(ws.min()) <= 1e-6 and float(ws.max()) >= -1e-6):
            raise ValueError("Degenerate homography denominator across calibration hull")
        projected = np.c_[source, np.ones(len(source))] @ h.T
        if np.any(np.abs(projected[:, 2]) < 1e-9):
            raise ValueError("Singular calibration projection")
        errors = np.linalg.norm(projected[:, :2] / projected[:, 2:3] - target, axis=1)
        if max(errors) > self.max_reprojection_error_mm:
            raise ValueError("Calibration reprojection error exceeds threshold")
        return h

    def ground(self, point: tuple[float, float]) -> tuple[float, float]:
        p = self.matrix() @ np.array([*point, 1.0])
        if abs(p[2]) < 1e-9:
            raise ValueError("Point projects to infinity")
        result = (float(p[0] / p[2]), float(p[1] / p[2]))
        if not all(math.isfinite(v) for v in result):
            raise ValueError("Invalid projection")
        return result

    def within(self, point: tuple[float, float]) -> bool:
        x0, y0, x1, y1 = self.work_area_mm
        return x0 <= point[0] <= x1 and y0 <= point[1] <= y1

    def verify_ready(self, *, robot_id: str | None = None) -> None:
        """Validate readiness; robot-scoped callers must supply the exact routing ID."""
        if not self.measured:
            raise ValueError(
                "Calibration is an unmeasured example; measure this robot before pickup"
            )

        self._verify_expiry()

        if robot_id is not None:
            if not is_private_robot_id(robot_id):
                raise ValueError("Invalid requested calibration robot_id")
            if self.robot_id is None and not self.simulation_only:
                raise ValueError("Calibration has no robot_id; re-calibrate this robot")
            if self.robot_id is not None and self.robot_id != robot_id:
                raise ValueError("Calibration robot_id does not match requested robot")

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other):
            return NotImplemented
        return all(
            getattr(self, name) == getattr(other, name)
            for name in type(self).model_fields
        )

    def _verify_expiry(self) -> None:
        try:
            self._expiry_deadline, self._expired_latched = check_expiry_deadline(
                expires_at=self.expires_at,
                expiry_deadline=self._expiry_deadline,
                expired_latched=self._expired_latched,
                source_path=self._source_path,
                source_digest=self._source_digest,
                label="Calibration",
            )
        except ValueError as exc:
            if "expired" in str(exc):
                self._expired_latched = True
            raise

    def has_pickup_floor_clearance(self) -> bool:
        """Require positive measured sweep clearance, not object thickness."""
        margin = self.pickup_floor_clearance_mm
        return self.measured is True and type(margin) is float and 0 < margin < math.inf

    @classmethod
    def load(cls, path: Path) -> Self:
        contents = path.read_text()
        # Pydantic accepts repeated JSON keys with the final value winning.
        # Refuse ambiguous measured permission and point geometry first, then
        # retain Pydantic's existing strict JSON model validation behavior.
        json.loads(contents, object_pairs_hook=_unique_calibration_json_fields)
        model = cls.model_validate_json(contents)
        model._source_path = path
        model._source_digest = calibration_digest(contents)
        return model

    def save(self, path: Path) -> None:
        serialized = json.dumps(self.model_dump(mode="json"), indent=2) + "\n"
        replace_private_text(path, serialized, fsync_dir=True)
        self._source_path = path
        self._source_digest = calibration_digest(serialized)
