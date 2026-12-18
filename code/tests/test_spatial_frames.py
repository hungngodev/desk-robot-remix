import math
from dataclasses import replace

import pytest
from desk_robot.spatial_frames import (
    FrameError,
    PlanarTransform,
    map_odom_transform,
    odom_base_transform,
)
from desk_robot.spatial_pose import PoseReceipt, decode_pose


def test_positive_rotation_and_inverse():
    transform = PlanarTransform("map", "odom", 100, 50, math.pi / 2)
    assert transform.point(20, 0) == pytest.approx((100, 70))
    assert transform.inverse().point(100, 70) == pytest.approx((20, 0))
    assert transform.compose(transform.inverse()) == PlanarTransform(
        "map", "map", 0, 0, 0,
    )


@pytest.mark.parametrize("trial", range(10))
def test_reanchor_replay_preserves_continuous_body_pose(trial):
    # Synthetic measured-location inputs, independently generated from a
    # cardinal rotation and a translated origin. Not physical error trials.
    odom = PlanarTransform("odom", "base_link", 20 + trial, -30 + trial, 0)
    initial = PlanarTransform("map", "base_link", 20 + trial, -30 + trial, 0)
    first = map_odom_transform(initial, odom)
    assert first.point(0, 0) == pytest.approx((0, 0))
    measured = PlanarTransform(
        "map", "base_link", 200 - odom.y_mm, 80 + odom.x_mm, math.pi / 2,
    )
    corrected = map_odom_transform(measured, odom)
    assert corrected.point(0, 0) == pytest.approx((200, 80))
    assert corrected.yaw_rad == pytest.approx(math.pi / 2)
    actual = corrected.compose(odom)
    assert (actual.x_mm, actual.y_mm, actual.yaw_rad) == pytest.approx(
        (measured.x_mm, measured.y_mm, measured.yaw_rad),
    )
    assert odom == PlanarTransform("odom", "base_link", 20 + trial, -30 + trial, 0)
    # A subsequent +10 mm local step is continuous even after correction.
    next_odom = PlanarTransform("odom", "base_link", odom.x_mm + 10, odom.y_mm, 0)
    next_map = corrected.compose(next_odom)
    assert (next_map.x_mm, next_map.y_mm) == pytest.approx(
        (measured.x_mm, measured.y_mm + 10),
    )


def test_typed_receipt_units_and_wrapped_yaw():
    packet = {
        "robot_id": "robot-01", "v": 2,
        "heading_quality": "valid", "xy_quality": "valid", "body_boot": 9, "origin": 3,
        "seq": 1, "sample_us": 100, "x_mm": 25, "y_mm": -30,
        "yaw_mrad": 3142, "quality": "valid", "head_boot": 12,
    }
    receipt = decode_pose(packet, "robot-01", 100.0)
    transform = odom_base_transform(receipt)
    assert (transform.x_mm, transform.y_mm) == (25, -30)
    assert transform.yaw_rad == pytest.approx(3.142 - math.tau)
    packet["quality"] = "degraded"
    with pytest.raises(FrameError):
        odom_base_transform(decode_pose(packet, "robot-01", 100.0))


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), True, 10**400, "20"])
def test_invalid_transform_numbers_rejected(bad):
    with pytest.raises(FrameError):
        PlanarTransform("map", "odom", bad, 0, 0)


def test_bad_frames_cycles_and_bounds_rejected():
    a = PlanarTransform("map", "odom", 10, 0, 0)
    with pytest.raises(FrameError):
        a.compose(a)
    with pytest.raises(FrameError):
        a.compose(PlanarTransform("odom", "map", 10, 0, 0))
    with pytest.raises(FrameError):
        map_odom_transform(a, a)
    with pytest.raises(FrameError):
        PlanarTransform("map", "other", 0, 0, 0)
    with pytest.raises(FrameError):
        PlanarTransform("map", "map", 1, 0, 0)
    with pytest.raises(FrameError):
        a.point(1_000_000, 0)


@pytest.mark.parametrize("odom_yaw,map_yaw,expected_yaw,origin_xy,forward_xy", [
    (math.pi / 2, math.pi, math.pi / 2, (170, 60), (90, 100)),
    (-math.pi / 2, -math.pi, -math.pi / 2, (30, 140), (90, 100)),
    (3 * math.pi / 4, -3 * math.pi / 4, math.pi / 2, (170, 60),
     (100 - 10 / math.sqrt(2), 100 - 10 / math.sqrt(2))),
])
def test_reanchor_with_turned_odometry(odom_yaw, map_yaw, expected_yaw, origin_xy, forward_xy):
    odom = PlanarTransform("odom", "base_link", 40, 70, odom_yaw)
    measured = PlanarTransform("map", "base_link", 100, 100, map_yaw)
    correction = map_odom_transform(measured, odom)
    assert (correction.x_mm, correction.y_mm) == pytest.approx(origin_xy)
    assert correction.yaw_rad == pytest.approx(expected_yaw)
    assert correction.point(40, 70) == pytest.approx((100, 100))
    # An actual +10 mm forward step in the already turned odom frame.
    next_odom = PlanarTransform("odom", "base_link",
                                40 + 10 * math.cos(odom_yaw),
                                70 + 10 * math.sin(odom_yaw), odom_yaw)
    next_map = correction.compose(next_odom)
    assert (next_map.x_mm, next_map.y_mm) == pytest.approx(forward_xy)


@pytest.mark.parametrize("field,bad", [
    ("body_boot", 0), ("body_boot", -1), ("body_boot", True),
    ("body_boot", 1 << 32), ("origin", 1 << 32), ("origin", 10**400),
    ("origin", 0), ("origin", -1), ("origin", True),
])
def test_direct_receipt_rejects_invalid_frame_identity(field, bad):
    receipt = PoseReceipt("robot-01", 9, 3, 1, 100, 25, -30, 0, "valid", 100.0, 12,
        v=2, heading_quality="valid", xy_quality="valid")
    with pytest.raises(FrameError, match="Valid identified odometry receipt required"):
        odom_base_transform(replace(receipt, **{field: bad}))


@pytest.mark.parametrize("coord", [100, 900_000])
def test_map_odom_identical_turned_inputs_avoid_inverse_overflow_and_drift(coord):
    yaw = math.pi / 4
    map_base = PlanarTransform("map", "base_link", coord, coord, yaw)
    odom_base = PlanarTransform("odom", "base_link", coord, coord, yaw)
    correction = map_odom_transform(map_base, odom_base)
    assert (correction.x_mm, correction.y_mm, correction.yaw_rad) == (0.0, 0.0, 0.0)


def test_map_odom_rejects_out_of_bounds_final_correction():
    map_base = PlanarTransform("map", "base_link", 900_000, 900_000, math.pi / 4)
    odom_base = PlanarTransform("odom", "base_link", -900_000, -900_000, -math.pi / 4)
    with pytest.raises(FrameError):
        map_odom_transform(map_base, odom_base)


def test_direct_receipt_rejects_non_string_quality_without_comparison():
    class UnexpectedQuality:
        def __ne__(self, other):
            raise AssertionError("invalid quality must not be compared")

    receipt = PoseReceipt("robot-01", 9, 3, 1, 100, 25, -30, 0, "valid", 100.0, 12,
        v=2, heading_quality="valid", xy_quality="valid")
    with pytest.raises(FrameError, match="Valid identified odometry receipt required"):
        odom_base_transform(replace(receipt, quality=UnexpectedQuality()))


@pytest.mark.parametrize("boot,origin,head", [(1, 1, 0), (0xffffffff,) * 3])
def test_direct_receipt_accepts_frame_identity_limits(boot, origin, head):
    receipt = PoseReceipt("robot-01", boot, origin, 1, 100, 25, -30, 0, "valid", 100.0, head,
        v=2, heading_quality="valid", xy_quality="valid")
    assert odom_base_transform(receipt) == PlanarTransform("odom", "base_link", 25, -30, 0)
