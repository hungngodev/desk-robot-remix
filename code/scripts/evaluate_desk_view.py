"""Offline MuJoCo visibility and desk dwell from a synthetic point trace.

From code/ run: uv run --extra lab python scripts/evaluate_desk_view.py --hz 30
Compare with --eye-distance-mm 800 or --sigma-mm 90 for an uncertain estimate.
The eye point is centered horizontally. The spread is an assumed Gaussian
standard deviation in each desk axis, not a measured gaze-model error.
All positions are in mm from the body origin except eye distance, measured
forward from the lens. This tests geometry only, without estimating human gaze.
"""

import argparse
import json
import math

import numpy as np
from desk_robot.desk_lab import LabDesk
from desk_robot.dock_vision import DockCameraCalibration
from desk_robot.gaze import GazeDwell, GazeFrame, GazeView
from desk_robot.spatial_projection import FloorProjectionCalibration, ProjectionError
from desk_robot.virtual_desk import PET_CAMERA_HEIGHT, PET_CAMERA_WIDTH

# (Known duration in milliseconds, target XY in body coordinates). None marks
# an unobserved interval. Each new target starts a fresh synthetic observation.
_TRACE = (
    (1750, (150, 40)), (1250, (250, -140)), (1000, None),
    (1000, (55, 0)), (1000, (220, 0)), (1000, (790, 0)),
)
_CELL_MM = 100


def _durations_us(duration_ms: int, hz: int):
    """Clip the final sample at the known change instead of crediting a full frame."""
    end = duration_ms * 1000
    for i in range(math.ceil(duration_ms * hz / 1000)):
        yield min(end, (i + 1) * 1_000_000 // hz) - i * 1_000_000 // hz


def _axis_mass(center: float, size: float, sigma: int) -> list[float]:
    """Integrate each cell. Leave probability beyond either edge unassigned."""
    edges = [
        math.erf((min(i * _CELL_MM, size) - center) / (math.sqrt(2) * sigma))
        for i in range(math.ceil(size / _CELL_MM) + 1)
    ]
    return [(b - a) / 2 for a, b in zip(edges[:-1], edges[1:], strict=True)]


def evaluate(
    *, hz: int = 10, eye_height_mm: int = 450, eye_distance_mm: int = 1000, sigma_mm: int = 1,
) -> dict:
    """Replay the same seven seconds at a chosen sample rate in a stationary lab."""
    if not 1 <= hz <= 240 or not 1 <= eye_height_mm <= 2000 or not 1 <= eye_distance_mm <= 5000:
        raise ValueError("Use 1–240 Hz, eye height 1–2000 mm and distance 1–5000 mm")
    if type(sigma_mm) is not int or not 1 <= sigma_mm <= 500:
        raise ValueError("Use an assumed desk spread of 1–500 mm")
    world = LabDesk()
    data = world._scene()
    model = world._model
    cam = model.camera("eyes").id
    width, height = PET_CAMERA_WIDTH, PET_CAMERA_HEIGHT
    position = data.cam_xpos[cam]
    lens = 1000 * position - (world.x_mm, world.y_mm, 0)
    rotation = data.cam_xmat[cam].reshape(3, 3)
    half = math.radians(model.cam_fovy[cam] / 2)
    pitch = math.asin(rotation[2, 2])
    focal = height / (2 * math.tan(half))
    near = model.vis.map.znear * model.stat.extent
    far = model.vis.map.zfar * model.stat.extent
    # In-memory fixture only. PID and tag fields exercise the existing lens
    # contract. The calibration is measured from this model, never exported.
    intrinsics = DockCameraCalibration(
        fx=focal, fy=focal, cx=width / 2, cy=height / 2, tag_side_mm=50, marker_id=0,
        image_width_px=width, image_height_px=height, distortion_coeffs=(0.0,) * 5,
        camera_sensor_pid="OV5640", mount_lateral_offset_mm=-float(lens[1]),
        mount_yaw_deg=math.degrees(math.atan2(rotation[1, 2], -rotation[0, 2])),
    )
    floor = FloorProjectionCalibration(
        lens=intrinsics, calibration_id="synthetic-lab", measured=True, uncertainty_mm=1,
        camera_height_mm=float(lens[2]), camera_forward_offset_mm=float(lens[0]),
        pitch_down_deg=math.degrees(pitch), valid_pixel_roi=(0, 0, width, height),
        valid_forward_mm=(-world.x_mm, world.width_mm - world.x_mm),
        valid_lateral_mm=(-world.y_mm, world.height_mm - world.y_mm),
    )

    def visible(x, y, z):
        ray = (np.array([x, y, z]) - lens) / 1000
        right, up, back = ray @ rotation
        if not near < -back < far:
            return "out_of_frame", None
        u, v = float(width / 2 - focal * right / back), float(height / 2 + focal * up / back)
        if not (0 <= u < width and 0 <= v < height):
            return "out_of_frame", (u, v)
        distance = np.linalg.norm(ray)
        hit = world._mj.mj_ray(model, data, position, ray / distance, None, 1, -1, None)
        if 0 <= hit < distance - 1e-8:
            return "occluded", (u, v)
        return "visible", (u, v)

    eye, pixel = visible(lens[0] + eye_distance_mm, 0, eye_height_mm)
    view = GazeView("virtual", "game", world.world_epoch, consent_epoch=1)
    dwell = GazeDwell(math.ceil(world.height_mm / _CELL_MM), math.ceil(world.width_mm / _CELL_MM))
    dwell.bind(view)
    seq = now_us = 0
    max_error = None
    trace = []
    for duration_ms, target in _TRACE:
        if target is None:
            reason, uv = "gap", None
        else:
            x, y = target
            on_desk = (0 <= world.x_mm + x < world.width_mm
                       and 0 <= world.y_mm + y < world.height_mm)
            reason, uv = visible(x, y, 0) if on_desk else ("off_desk", None)
        mass = ()
        evidence = reason
        if reason == "visible" and eye != "visible":
            evidence = "eye_" + eye
        elif reason == "visible":
            try:
                point = floor.project(*uv, image_width=width, image_height=height,
                                      camera_sensor_pid=intrinsics.camera_sensor_pid)
            except ProjectionError:
                evidence = "unprojectable"
            else:
                max_error = max(max_error or 0.0, math.hypot(point.x_mm - x, point.y_mm - y))
                rows = _axis_mass(world.y_mm + point.y_mm, world.height_mm, sigma_mm)
                cols = _axis_mass(world.x_mm + point.x_mm, world.width_mm, sigma_mm)
                mass = tuple(tuple(r * c for c in cols) for r in rows)
                evidence = "tracked"
        for dt in _durations_us(duration_ms, hz):
            seq += 1
            frame = GazeFrame(view, seq, now_us, now_us + dt, mass, evidence, 1 if mass else None)
            now_us += dt
            if not dwell.observe(frame, now_us=now_us):
                raise ValueError("Synthetic gaze sample rejected")
        report = dwell.report(view, now_us=now_us)
        trace.append({"duration_ms": duration_ms, "target_mm": target,
                      "visibility": reason, "pixel": uv,
                      "instantaneous": report.pop("instantaneous"),
                      "summary": dwell.summary(view, now_us=now_us)})

    return {
        "source": "synthetic MuJoCo targets and eye point, no measured gaze",
        "camera": {
            "lens_xyz_mm": lens.tolist(), "image_px": [width, height],
            "pitch_down_deg": math.degrees(pitch), "vertical_fov_deg": math.degrees(2 * half),
            "horizontal_fov_deg": math.degrees(2 * math.atan(width / (2 * focal))),
            "desk_start_x_mm": lens[0] + lens[2] / math.tan(half + pitch),
        },
        "eye": {"height_mm": eye_height_mm, "distance_mm": eye_distance_mm,
                "visibility": eye, "row_px": pixel[1] if pixel else None},
        "trace": trace, "hz": hz, "sigma_mm": sigma_mm,
        "max_projection_error_mm": max_error,
        "desk_grid": {"cell_mm": _CELL_MM, "rows": "+Y from 0", "columns": "+X from 0",
                      "body_origin_mm": [world.x_mm, world.y_mm]},
        **report,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hz", type=int, default=10)
    parser.add_argument("--eye-height-mm", type=int, default=450)
    parser.add_argument("--eye-distance-mm", type=int, default=1000)
    parser.add_argument("--sigma-mm", type=int, default=1)
    try:
        print(json.dumps(evaluate(**vars(parser.parse_args())), allow_nan=False))
    except ValueError as error:
        parser.error(str(error))
