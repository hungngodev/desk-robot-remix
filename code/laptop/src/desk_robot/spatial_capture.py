"""Verified stationary camera capture brackets and live range ingestion.

Binds Sense monotonic capture timestamps into the Mac monotonic epoch via
bounded request/reply RTT, pairs frames against disarmed stationary PoseReceipts
from spatial_bracket.py, and projects fresh bounded range readings into 20 mm
SpatialGrid cells around an anchored localized pose.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .object_detector import DetectorFrame
from .object_targets import ObjectEvidence, valid_object_evidence
from .sensor_event_contract import is_finite_number
from .spatial_bracket import BracketError, StationaryBracket, validate_stationary_bracket
from .spatial_frames import FrameError, odom_base_transform
from .spatial_grid import RangeCellBatch
from .spatial_pose import PoseFence, PoseReceipt

if TYPE_CHECKING:
    from .spatial_runtime import SpatialRuntime

_MAX_US = (1 << 53) - 1
_MIN_RANGE_MM = 30
_MAX_RANGE_MM = 1300
_SIDE_LANE_ANGLES = (
    (0, 5, math.pi / 2),   # left -> grid lane 5
    (1, 6, -math.pi / 2),  # right -> grid lane 6
    (2, 7, math.pi),       # rear -> grid lane 7
)


@dataclass(frozen=True)
class ClockEstimate:
    """Sense capture timestamp mapped into the Mac monotonic microsecond epoch."""

    host_capture_us: int
    offset_us: int
    rtt_us: int
    uncertainty_us: int


@dataclass(frozen=True)
class VerifiedStationaryCapture:
    """One camera frame paired with its authenticated stationary pose bracket."""

    frame: DetectorFrame
    bracket: StationaryBracket


def map_sense_timestamp_us(
    sense_us: int,
    *,
    host_sent_us: int,
    host_received_us: int,
    sense_reply_us: int,
    max_rtt_us: int = 40_000,
) -> ClockEstimate:
    """Map one Sense monotonic capture clock into host monotonic microseconds."""
    values = (sense_us, host_sent_us, host_received_us, sense_reply_us, max_rtt_us)
    if any(type(v) is not int or v < 0 or v > _MAX_US for v in values) or max_rtt_us == 0:
        raise ValueError("Invalid monotonic clock mapping arguments")
    if host_received_us < host_sent_us or sense_reply_us < sense_us:
        raise ValueError("Non-monotonic Sense/host clock timestamps")
    rtt_us = host_received_us - host_sent_us
    if rtt_us > max_rtt_us:
        raise ValueError("Clock sync round-trip latency exceeded bound")
    offset_us = ((host_sent_us + host_received_us) // 2) - sense_reply_us
    host_capture_us = sense_us + offset_us
    if host_capture_us < 0 or host_capture_us > _MAX_US:
        raise ValueError("Mapped host capture timestamp outside valid range")
    return ClockEstimate(
        host_capture_us=host_capture_us,
        offset_us=offset_us,
        rtt_us=rtt_us,
        uncertainty_us=(rtt_us + 1) // 2,
    )


def capture_bounds_us(bracket: StationaryBracket) -> tuple[int, int]:
    """Round the stationary interval outwards on the Mac monotonic clock."""
    return (math.floor(bracket.earliest_image_at * 1_000_000),
            math.ceil(bracket.latest_image_at * 1_000_000))


def _within_bracket_window(bracket: StationaryBracket, captured_us: int) -> bool:
    lo_us, hi_us = capture_bounds_us(bracket)
    return lo_us <= captured_us <= hi_us


def bracket_matches_frame(
    bracket: StationaryBracket | None, frame: DetectorFrame,
) -> str | None:
    """Return None only when StationaryBracket proves frame stayed stationary."""
    if (
        not isinstance(bracket, StationaryBracket)
        or not isinstance(frame, DetectorFrame)
        or bracket.robot_id != frame.robot_id
        or bracket.body_boot <= 0
        or bracket.origin <= 0
        or bracket.before_seq >= bracket.after_seq
        or bracket.camera_identity[0] != frame.camera_boot
        or bracket.camera_identity[1] != frame.frame_seq
        or frame.received_us < frame.captured_us
        or not _within_bracket_window(bracket, frame.captured_us)
    ):
        return "camera_stationarity_unproven"
    return None


def bracket_matches_sighting(
    bracket: StationaryBracket | None,
    *,
    robot_id: str,
    camera_boot: int,
    evidence: ObjectEvidence,
) -> bool:
    """True only when StationaryBracket authenticates a hardware sighting."""
    if (
        not isinstance(bracket, StationaryBracket)
        or bracket.robot_id != robot_id
        or bracket.body_boot <= 0
        or bracket.origin <= 0
        or bracket.before_seq >= bracket.after_seq
        or bracket.camera_identity[0] != camera_boot
        or evidence.captured_us is None
        or (evidence.frame_seq is not None and bracket.camera_identity[1] != evidence.frame_seq)
    ):
        return False
    if evidence.capture_latest_us is not None:
        bounds = evidence.captured_us, evidence.capture_latest_us
        return valid_object_evidence(evidence) and bounds == capture_bounds_us(bracket)
    return _within_bracket_window(bracket, evidence.captured_us)


def capture_stationary_frame(
    *,
    frame: DetectorFrame,
    fence: PoseFence,
    before: PoseReceipt,
    after: PoseReceipt,
    previous_camera: tuple[int, int, int],
    camera: tuple[int, int, int],
    camera_received_at: float,
    stream_generation_before: int,
    stream_generation_after: int,
    motion_epoch_before: int,
    motion_epoch_after: int,
    disarmed_before: bool,
    disarmed_after: bool,
    now: float,
    max_optical_lag_s: float = 0.08,
    max_body_lag_s: float = 0.12,
) -> VerifiedStationaryCapture:
    """Validate a disarmed stationary capture bracket and bind it to frame."""
    bracket = validate_stationary_bracket(
        fence=fence,
        before=before,
        after=after,
        previous_camera=previous_camera,
        camera=camera,
        camera_received_at=camera_received_at,
        stream_generation_before=stream_generation_before,
        stream_generation_after=stream_generation_after,
        motion_epoch_before=motion_epoch_before,
        motion_epoch_after=motion_epoch_after,
        disarmed_before=disarmed_before,
        disarmed_after=disarmed_after,
        now=now,
        max_optical_lag_s=max_optical_lag_s,
        max_body_lag_s=max_body_lag_s,
    )
    if bracket_matches_frame(bracket, frame) is not None:
        raise BracketError("DetectorFrame does not match verified stationary bracket")
    return VerifiedStationaryCapture(frame=frame, bracket=bracket)


def _valid_lane_reading(
    group: object, idx: int, size: int, *, max_age_ms: int,
) -> int | None:
    if not isinstance(group, Mapping):
        return None
    valid_mask = group.get("valid_mask")
    mm = group.get("mm")
    age_ms = group.get("age_ms")
    if (
        type(valid_mask) is not int
        or not isinstance(mm, list)
        or not isinstance(age_ms, list)
        or len(mm) != size
        or len(age_ms) != size
        or (valid_mask & (1 << idx)) == 0
    ):
        return None
    dist, age = mm[idx], age_ms[idx]
    if (
        type(dist) is not int
        or type(age) is not int
        or not _MIN_RANGE_MM <= dist <= _MAX_RANGE_MM
        or not 0 <= age <= max_age_ms
    ):
        return None
    return dist


def _project_range_hit(
    state,
    *,
    x_mm: float,
    y_mm: float,
    angle_rad: float,
    distance_mm: int,
    lane: int,
    body_boot: int,
    sequence: int,
    sample_us: int,
    received_us: int,
) -> RangeCellBatch | None:
    if not all(is_finite_number(v) for v in (x_mm, y_mm, angle_rad)):
        return None
    hit_x = x_mm + distance_mm * math.cos(angle_rad)
    hit_y = y_mm + distance_mm * math.sin(angle_rad)
    try:
        cell = state.grid.cell_at_mm(hit_x, hit_y)
    except ValueError:
        return None
    return RangeCellBatch(
        robot_id=state.robot_id,
        body_boot=body_boot,
        origin_id=state.origin_id,
        epoch=state.epoch,
        calibration_id=state.calibration_id,
        lane=lane,
        sequence=sequence,
        sample_us=sample_us,
        received_us=received_us,
        kind="obstacle_hit",
        cells=(cell,),
        geometry_qualified=True,
    )


def ingest_live_range_frame(
    runtime: SpatialRuntime,
    *,
    robot_id: str,
    body_status: Mapping[str, object],
    body_boot: int,
    sequence: int,
    sample_us: int,
    received_us: int,
    pose_receipt: PoseReceipt | None = None,
    max_age_ms: int = 150,
    geometry_qualified: bool = False,
) -> tuple[RangeCellBatch, ...]:
    """Project valid fresh front/side WROOM ranges into the anchored SpatialGrid."""
    state = runtime.states.get(robot_id)
    if (
        geometry_qualified is not True
        or state is None
        or state.grid is None
        or not state.grid.anchored
        or state.map_to_odom is None
        or not isinstance(body_status, Mapping)
    ):
        return ()
    receipt = pose_receipt or state.pose_fence.current(received_us / 1_000_000)
    if (
        type(receipt) is not PoseReceipt
        or receipt.robot_id != robot_id
        or not receipt.qualified_xy
        or not state.pose_fence.owns_continuous_receipt(receipt)
    ):
        return ()
    try:
        map_base = state.map_to_odom.compose(odom_base_transform(receipt))
    except FrameError:
        return ()

    candidates: list[tuple[int, int, float]] = []
    front_dist = _valid_lane_reading(body_status.get("ranges"), 4, 5, max_age_ms=max_age_ms)
    if front_dist is not None:
        candidates.append((4, front_dist, map_base.yaw_rad))
    side_group = body_status.get("side_ranges")
    for idx, grid_lane, offset_rad in _SIDE_LANE_ANGLES:
        dist = _valid_lane_reading(side_group, idx, 3, max_age_ms=max_age_ms)
        if dist is not None:
            candidates.append((grid_lane, dist, map_base.yaw_rad + offset_rad))

    accepted: list[RangeCellBatch] = []
    for grid_lane, dist, angle_rad in candidates:
        batch = _project_range_hit(
            state,
            x_mm=map_base.x_mm,
            y_mm=map_base.y_mm,
            angle_rad=angle_rad,
            distance_mm=dist,
            lane=grid_lane,
            body_boot=body_boot,
            sequence=sequence,
            sample_us=sample_us,
            received_us=received_us,
        )
        if batch is not None:
            runtime.record_range_batch(robot_id, batch, now_us=received_us)
            accepted.append(batch)
    return tuple(accepted)
