import cmath
import math
from dataclasses import replace

import pytest
from desk_robot.spatial_frames import (
    PlanarTransform,
    map_odom_transform,
    odom_base_transform,
)
from desk_robot.spatial_pose import PoseFence


@pytest.mark.parametrize("yaw_mrad", [-3142, -2356, -1571, -785, 0, 785, 1571, 2356, 3142])
@pytest.mark.parametrize("x_sign,y_sign", [(1, 1), (-1, 1), (-1, -1), (1, -1)])
def test_signed_receipt_and_reanchor_round_trip(yaw_mrad, x_sign, y_sign):
    packet = {
        "robot_id": "robot-01", "v": 2,
        "heading_quality": "valid", "xy_quality": "valid", "body_boot": 9, "origin": 3,
        "seq": 1, "sample_us": 1_000_000, "x_mm": x_sign * 137,
        "y_mm": y_sign * 83, "yaw_mrad": yaw_mrad, "quality": "valid", "head_boot": 12,
    }
    fence = PoseFence("robot-01")
    fence.observe(packet, 10.0)
    packet.update(seq=2, sample_us=1_100_000)
    receipt = fence.observe(packet, 10.1)
    assert fence.current(10.1) is receipt
    odom = odom_base_transform(receipt)
    translation = complex(packet["x_mm"], packet["y_mm"])
    rotation = cmath.rect(1, yaw_mrad / 1000)
    correction = PlanarTransform("map", "odom", -231, 179, -1.13)
    map_rotation = cmath.rect(1, -1.13)
    map_translation = complex(-231, 179)
    composed = correction.compose(odom)
    recovered = map_odom_transform(composed, odom)
    assert (recovered.x_mm, recovered.y_mm, recovered.yaw_rad) == pytest.approx(
        (-231, 179, -1.13), abs=1e-9,
    )
    for point in (complex(31, 19), complex(-31, 19), complex(-31, -19), complex(31, -19)):
        expected_odom = translation + rotation * point
        expected_map = map_translation + map_rotation * expected_odom
        local = odom.point(point.real, point.imag)
        world = composed.point(point.real, point.imag)
        assert local == pytest.approx((expected_odom.real, expected_odom.imag), abs=1e-9)
        assert world == pytest.approx((expected_map.real, expected_map.imag), abs=1e-9)
        assert correction.point(*local) == pytest.approx(world, abs=1e-9)
        assert composed.inverse().point(*world) == pytest.approx(
            (point.real, point.imag), abs=1e-9,
        )
        assert odom.inverse().point(*correction.inverse().point(*world)) == pytest.approx(
            (point.real, point.imag), abs=1e-9,
        )
    assert odom.compose(odom.inverse()) == PlanarTransform("odom", "odom", 0, 0, 0)
    assert odom.inverse().compose(odom) == PlanarTransform("base_link", "base_link", 0, 0, 0)
    assert math.cos(odom.yaw_rad) == pytest.approx(rotation.real, abs=1e-12)
    assert math.sin(odom.yaw_rad) == pytest.approx(rotation.imag, abs=1e-12)
    assert fence.needs_reanchor
    assert fence.current(10.1) is receipt


@pytest.mark.parametrize(("u", "v"), [(320.0, 240.0), (380.0, 260.0), (280.0, 300.0)])
def test_camera_pixel_to_base_odom_map_round_trip(u, v):
    """Chain pixel -> base_link -> odom -> map with synthetic math-only geometry."""
    from desk_robot.dock_vision import DockCameraCalibration
    from desk_robot.spatial_projection import FloorProjectionCalibration, ProjectionError

    lens = DockCameraCalibration(
        fx=400.0, fy=400.0, cx=320.0, cy=240.0, tag_side_mm=50.0, marker_id=4,
        distortion_coeffs=(0.0, 0.0, 0.0, 0.0, 0.0),
        image_width_px=640, image_height_px=480,
        camera_sensor_pid="OV5640", mount_lateral_offset_mm=15.0, mount_yaw_deg=12.0,
    )
    unmeasured = FloorProjectionCalibration(
        lens=lens, calibration_id="synthetic-math-only",
        camera_height_mm=100.0, camera_forward_offset_mm=20.0, pitch_down_deg=30.0,
        valid_pixel_roi=(0, 0, 640, 480),
        valid_forward_mm=(-1000.0, 1000.0), valid_lateral_mm=(-1000.0, 1000.0),
        uncertainty_mm=12.0, measured=False,
    )
    assert unmeasured.measured is False
    with pytest.raises(ProjectionError, match="Actual measured camera geometry required"):
        unmeasured.project(
            u, v, image_width=640, image_height=480, camera_sensor_pid="OV5640",
        )

    # Mark unit-test-only synthetic geometry as measured; never a physical qualification.
    cal = replace(unmeasured, calibration_id="synthetic-math-unit-only", measured=True)

    projected = cal.project(
        u, v, image_width=640, image_height=480, camera_sensor_pid="OV5640",
    )

    # Independent trigonometry without importing spatial_frames helpers.
    right = (u - 320.0) / 400.0
    down = (v - 240.0) / 400.0
    pitch = math.radians(30.0)
    ray_x = math.cos(-pitch) - (-down) * math.sin(-pitch)
    ray_z = math.sin(-pitch) + (-down) * math.cos(-pitch)
    ray_y = -right
    scale = 100.0 / (-ray_z)
    yaw_mount = math.radians(12.0)
    fwd = ray_x * math.cos(-yaw_mount) - ray_y * math.sin(-yaw_mount)
    lat = ray_x * math.sin(-yaw_mount) + ray_y * math.cos(-yaw_mount)
    exp_base_x = 20.0 + scale * fwd
    exp_base_y = -15.0 + scale * lat
    assert (projected.x_mm, projected.y_mm) == pytest.approx(
        (exp_base_x, exp_base_y), abs=1e-9,
    )

    fence = PoseFence("robot-01")
    packet = {
        "robot_id": "robot-01", "v": 2, "heading_quality": "valid", "xy_quality": "valid",
        "body_boot": 4, "origin": 2, "seq": 1, "sample_us": 1_000_000,
        "x_mm": 135, "y_mm": -80, "yaw_mrad": 785, "quality": "valid", "head_boot": 9,
    }
    fence.observe(packet, 10.0)
    receipt = fence.observe({**packet, "seq": 2, "sample_us": 1_100_000}, 10.1)
    odom_base = odom_base_transform(receipt)
    map_odom = PlanarTransform("map", "odom", -210.0, 145.0, -0.65)
    map_base = map_odom.compose(odom_base)

    odom_xy = odom_base.point(projected.x_mm, projected.y_mm)
    map_xy = map_base.point(projected.x_mm, projected.y_mm)

    c_odom, s_odom = math.cos(785 / 1000), math.sin(785 / 1000)
    exp_odom_x = 135.0 + c_odom * exp_base_x - s_odom * exp_base_y
    exp_odom_y = -80.0 + s_odom * exp_base_x + c_odom * exp_base_y
    assert odom_xy == pytest.approx((exp_odom_x, exp_odom_y), abs=1e-9)

    c_map, s_map = math.cos(-0.65), math.sin(-0.65)
    exp_map_x = -210.0 + c_map * exp_odom_x - s_map * exp_odom_y
    exp_map_y = 145.0 + s_map * exp_odom_x + c_map * exp_odom_y
    assert map_xy == pytest.approx((exp_map_x, exp_map_y), abs=1e-9)
    assert fence.needs_reanchor is True


def test_camera_pixel_projection_rejects_invalid_resolution_or_ray():
    from desk_robot.dock_vision import DockCameraCalibration
    from desk_robot.spatial_projection import FloorProjectionCalibration, ProjectionError

    lens = DockCameraCalibration(
        fx=400.0, fy=400.0, cx=320.0, cy=240.0, tag_side_mm=50.0, marker_id=4,
        distortion_coeffs=(0.0, 0.0, 0.0, 0.0, 0.0),
        image_width_px=640, image_height_px=480,
        camera_sensor_pid="OV5640", mount_lateral_offset_mm=0.0, mount_yaw_deg=0.0,
    )
    cal = FloorProjectionCalibration(
        lens=lens, calibration_id="synthetic-math-unit-only",
        camera_height_mm=100.0, camera_forward_offset_mm=0.0, pitch_down_deg=30.0,
        valid_pixel_roi=(0, 0, 640, 480),
        valid_forward_mm=(-1000.0, 1000.0), valid_lateral_mm=(-1000.0, 1000.0),
        uncertainty_mm=10.0, measured=True,
    )
    with pytest.raises(ProjectionError, match="resolution"):
        cal.project(320, 240, image_width=320, image_height=240, camera_sensor_pid="OV5640")
    with pytest.raises(ProjectionError, match="PID"):
        cal.project(320, 240, image_width=640, image_height=480, camera_sensor_pid="OV3660")
    with pytest.raises(ProjectionError, match="visible floor crop"):
        cal.project(640, 240, image_width=640, image_height=480, camera_sensor_pid="OV5640")
    with pytest.raises(ProjectionError, match="horizon"):
        cal.project(320, 10, image_width=640, image_height=480, camera_sensor_pid="OV5640")
    unmeasured = replace(cal, calibration_id="synthetic-math-only", measured=False)
    with pytest.raises(ProjectionError, match="measured"):
        unmeasured.project(
            320, 240, image_width=640, image_height=480, camera_sensor_pid="OV5640",
        )
