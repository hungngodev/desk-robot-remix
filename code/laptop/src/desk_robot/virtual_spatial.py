"""Ephemeral, body-relative surveys for the two interactive virtual rigs.

A simulated depth raster augments the eight point samples. RGB never grants
floor support. No dock localization, persistent map or hardware admission.
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING, Callable

from PIL import Image

from .calibration import Calibration
from .dock_vision import DockCameraCalibration
from .object_search import SearchViewpoint
from .route_planner import SafetyEnvelope, clearance_rows
from .spatial_bracket import validate_stationary_bracket
from .spatial_capture import _valid_lane_reading, ingest_live_range_frame
from .spatial_frames import PlanarTransform, map_odom_transform
from .spatial_grid import CELL_MM, RangeCellBatch, SpatialGrid
from .spatial_projection import FloorProjectionCalibration, ProjectionError
from .virtual_desk import (
    CRITICAL_SAMPLE_MS,
    DEPTH_PITCH_MM,
    DEPTH_PIXELS,
    FLOOR_TOF_HEIGHT_MM,
    JAW_CENTER_MM,
    JAW_HALF_LENGTH_MM,
    JAW_HALF_WIDTH_MM,
    JAW_SIDE_MM,
    PET_CAMERA_FOV_Y,
    PET_CAMERA_HEIGHT,
    PET_CAMERA_PITCH,
    PET_CAMERA_WIDTH,
    PET_CAMERA_X_MM,
    PET_CAMERA_Z_MM,
    HonestDeskVision,
    VirtualDeskHead,
)

if TYPE_CHECKING:
    from .spatial_runtime import SpatialRuntime

CALIBRATION = "virtual-local-depth-v1"
# Bound the outermost jaw corner and allow for pose rounding and one more
# discrete update at pulse termination. Virtual steppers have no coast.
_RADIUS = math.ceil(math.hypot(
    JAW_CENTER_MM + JAW_HALF_LENGTH_MM, JAW_SIDE_MM + JAW_HALF_WIDTH_MM,
))
_ENVELOPE = SafetyEnvelope(_RADIUS, 1, 2, _RADIUS, geometry_qualified=True)
_CENTER = 16
_WIDTH = 2 * _CENTER + 1


@dataclass(frozen=True, slots=True)
class VirtualSurvey:
    received_us: int
    required_cells: int
    downward_ray_cells: int
    synthetic_floor_cells: int


class VirtualDepthGrid(SpatialGrid):
    """Separate replay clocks for the simulated raster's two derived layers."""

    _extra_channels = frozenset({(8, "floor_supported"), (9, "obstacle_clear")})


def _projection(calibration: Calibration) -> FloorProjectionCalibration:
    """Cross-check the interactive profile against the renderer's optical model."""
    w, h = PET_CAMERA_WIDTH, PET_CAMERA_HEIGHT
    if (not calibration.simulation_only or not calibration.measured
            or (calibration.image_width, calibration.image_height) != (w, h)):
        raise ValueError("Not a calibrated interactive virtual camera")
    f = h / (2 * math.tan(math.radians(PET_CAMERA_FOV_Y / 2)))
    # The simulated lens uses the existing projection contract. Its nominal
    # tag dimensions are unused and cannot qualify a dock observation.
    lens = DockCameraCalibration(
        f, f, w / 2, h / 2, tag_side_mm=40, marker_id=0,
        image_width_px=w, image_height_px=h, camera_sensor_pid="OV5640",
        distortion_coeffs=(0., 0., 0., 0.), mount_yaw_deg=0, mount_lateral_offset_mm=0,
    )
    projection = FloorProjectionCalibration(
        lens, CALIBRATION, PET_CAMERA_Z_MM, PET_CAMERA_X_MM, math.degrees(PET_CAMERA_PITCH),
        (0, 0, w, h), (50, 310), (-280, 280), uncertainty_mm=40, measured=True,
    )
    # The pickup homography uses points on a 10 mm target plane, not z=0.
    for (u, v), (left, forward) in zip(
        calibration.pixel_points, calibration.ground_points_mm, strict=True,
    ):
        point = projection.project(u, v, image_width=w, image_height=h, camera_sensor_pid="OV5640")
        scale = (PET_CAMERA_Z_MM - 10) / PET_CAMERA_Z_MM
        expected = PET_CAMERA_X_MM + scale * (point.x_mm - PET_CAMERA_X_MM)
        if math.hypot(forward - expected, left - point.y_mm * scale) > 1:
            raise ValueError("Virtual camera geometry mismatch")
    return projection


def _healthy(body: dict, robot_id: str) -> bool:
    if not isinstance(body, dict):
        return False
    max_age = CRITICAL_SAMPLE_MS - 1
    safety = body.get("safety")
    ranges = body.get("ranges")
    return (
        body.get("robot_id") == robot_id and body.get("provenance_source") == "virtual"
        and body.get("armed") is False and body.get("motor") == {"m0": 0, "m1": 0}
        and isinstance(safety, dict) and safety.get("ready") is True
        and safety.get("fault") == "none" and isinstance(body.get("imu"), dict)
        and isinstance(ranges, dict) and ranges.get("present_mask") == 31
        and ranges.get("valid_mask") == 31
        and all(
            _valid_lane_reading(ranges, lane, 5, max_age_ms=max_age) == FLOOR_TOF_HEIGHT_MM
            for lane in range(4)
        )
        and _valid_lane_reading(ranges, 4, 5, max_age_ms=max_age) is not None
    )


async def survey(
    runtime: SpatialRuntime, head: VirtualDeskHead, calibration: Calibration,
    stream_generation: int, current: Callable[[], bool],
) -> VirtualSurvey | None:
    robot_id = head.id
    state = runtime.state(robot_id)
    projection = _projection(calibration)
    revision, motion = head.survey_revision, head.motion_epoch
    if not _healthy(await head.status(), robot_id):
        raise ValueError("Virtual survey requires fresh disarmed range channels")
    # Require two actual camera acquisitions. Record the optical time at the
    # synchronous simulator render, not when JPEG encoding finishes.
    baseline = await head.snapshot()
    previous = head.camera_identity
    before = await head.pose_status()
    await asyncio.sleep(0.003)
    if not current() or revision != head.survey_revision:
        return None
    depth = head.depth_frame()
    if not current():
        return None
    optical_time = time.monotonic()
    jpeg = await head.snapshot()
    camera = head.camera_identity
    await asyncio.sleep(0.015)
    if not current() or revision != head.survey_revision:
        return None
    after = await head.pose_status()
    body = await head.status()
    if not current() or revision != head.survey_revision:
        return None
    if (not _healthy(body, robot_id) or body["imu"].get("boot_id") != after.body_boot
            or not isinstance(depth.depth_mm, tuple) or len(depth.depth_mm) != len(DEPTH_PIXELS)
            or type(depth.sample_us) is not int or type(depth.received_us) is not int
            or not before.sample_us < depth.sample_us <= camera[2] < after.sample_us
            or DEPTH_PITCH_MM != CELL_MM):
        raise ValueError("Incomplete virtual survey")
    for image in (baseline, jpeg):
        with Image.open(BytesIO(image)) as frame:
            if frame.format != "JPEG" or frame.size != (PET_CAMERA_WIDTH, PET_CAMERA_HEIGHT):
                raise ValueError("Virtual survey image changed")
            frame.verify()
    times = dict(
        before=before, after=after, previous_camera=previous, camera=camera,
        camera_received_at=optical_time, stream_generation_before=stream_generation,
        stream_generation_after=stream_generation, motion_epoch_before=motion,
        motion_epoch_after=head.motion_epoch, disarmed_before=True, disarmed_after=True,
        max_body_lag_s=0.010, max_optical_lag_s=0.001,
    )
    bracket = validate_stationary_bracket(fence=head.pose_fence, now=time.monotonic(), **times)
    center = (_CENTER + 0.5) * CELL_MM
    transform = map_odom_transform(
        PlanarTransform("map", "base_link", center, center, 0), bracket.odom_base,
    )
    # A new local origin cannot inherit a different survey's cells or sightings.
    anchor = f"virtual-local-{after.body_boot}-{after.origin}-{after.seq}"
    grid = runtime.bind_qualified_grid(
        robot_id, body_boot=after.body_boot, origin_id=str(after.origin), anchor_id=anchor,
        calibration_id=CALIBRATION, camera_boot=camera[0], width=_WIDTH, height=_WIDTH,
        envelope=_ENVELOPE, ttl_us=5_000_000, anchored=True, map_to_odom=transform,
    )
    runtime.observe_pose(robot_id, after, source_fence=head.pose_fence)
    runtime.bind_floor_projection(robot_id, projection)
    # A complete floor echo establishes both support and unobstructed depth
    # for that pixel only. The ordinary single-ray channels can still veto it.
    clear = tuple(
        (_CENTER + dx, _CENTER + dy)
        for (dx, dy), mm in zip(DEPTH_PIXELS, depth.depth_mm, strict=True)
        if type(mm) is int and mm == FLOOR_TOF_HEIGHT_MM
    )
    synthetic_floor = ()
    for lane, kind in VirtualDepthGrid._extra_channels:
        runtime.record_range_batch(robot_id, RangeCellBatch(
            robot_id, after.body_boot, state.origin_id, state.epoch, CALIBRATION,
            lane, before.seq, depth.sample_us, depth.received_us, kind, clear, True,
        ))
        if kind == "floor_supported":
            synthetic_floor = clear
    ingest_live_range_frame(
        runtime, robot_id=robot_id, body_status=body, body_boot=after.body_boot,
        sequence=after.seq, sample_us=after.sample_us, received_us=runtime.now_us(),
        pose_receipt=after, geometry_qualified=True,
    )
    goal = (_CENTER + 1, _CENTER)
    route, _, _ = runtime.plan_navigation(
        robot_id, start=(_CENTER, _CENTER), heading=0, goal=goal,
    )
    if route.status == "planned":
        runtime.register_viewpoint(robot_id, SearchViewpoint(
            robot_id, state.origin_id, state.epoch, anchor, CALIBRATION,
            "forward", goal, 1, True, heading=0,
        ))
    # A pre-request stationary observation is only a search hint. The
    # coordinator must obtain a new image at the destination to confirm it.
    for color, shape, (x0, _, x1, y1) in HonestDeskVision._blobs(jpeg):
        label = f"{color} {'keys' if shape == 'key' else shape}"
        try:
            _, _, sighting = runtime.project_stationary_sighting(
                robot_id, label=label, confidence=0.92, u_px=(x0 + x1) / 2, v_px=y1,
                image_width=PET_CAMERA_WIDTH, image_height=PET_CAMERA_HEIGHT,
                camera_sensor_pid=projection.lens.camera_sensor_pid, **times,
            )
        except ProjectionError:
            continue
        runtime.record_object_sighting(robot_id, sighting, stationary_bracket=bracket)
    # This fresh local map is aligned with the stationary body. Count the
    # planner's full swept squares, even where the raster had no return.
    # A valid downward point touches a cell but cannot certify its area.
    required = {
        (x + dx, y + dy)
        for x, y in ((_CENTER, _CENTER), goal)
        for dy, reach in clearance_rows(_ENVELOPE.clearance_mm, CELL_MM)
        for dx in range(-reach, reach + 1)
    }
    rays = {
        grid.cell_at_mm(center + dx, center + dy) for dx, dy in head.world.floor_sites_mm()
    }
    return VirtualSurvey(
        depth.received_us, len(required), len(required & rays),
        len(required.intersection(synthetic_floor)),
    )
