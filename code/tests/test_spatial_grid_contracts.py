"""Consolidated spatial grid contract tests."""

import cmath
import math
import random
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from desk_robot import spatial_projection
from desk_robot.dock_vision import DockCameraCalibration
from desk_robot.memory import MemoryStore
from desk_robot.object_detector import DetectorFrame, DetectorReceipt
from desk_robot.object_targets import ObjectEvidence
from desk_robot.route_planner import (
    GridSnapshot,
    RouteRequest,
    RouteResult,
    SafetyEnvelope,
    plan_route,
)
from desk_robot.spatial_bracket import BracketError, validate_stationary_bracket
from desk_robot.spatial_frames import (
    FrameError,
    PlanarTransform,
    map_odom_transform,
    odom_base_transform,
    rotate_xy,
    wrap_yaw_rad,
)
from desk_robot.spatial_grid import CELL_MM, GridEvidenceError, RangeCellBatch, SpatialGrid
from desk_robot.spatial_pose import PoseFence, PoseReceipt
from desk_robot.spatial_runtime import SpatialRuntime

# --- Merged from test_spatial_anchor_relocation.py ---

@pytest.mark.parametrize("anchor_id", ["tag-1", "tag-2"])
def test_anchor_correction_retires_ghost_wall(tmp_path, anchor_id):
    robot_id = "robot-01"
    settings = SimpleNamespace(robots=[SimpleNamespace(id=robot_id)])
    runtime = SpatialRuntime(settings, MemoryStore(tmp_path, [robot_id]))
    binding = dict(
        body_boot=7, origin_id="11", calibration_id="cal-1", camera_boot=21,
        width=6, height=6, envelope=SafetyEnvelope(3, 2, 2, 15, True),
        anchored=True,
    )
    before = runtime.bind_qualified_grid(
        robot_id, anchor_id="tag-1", map_to_odom=PlanarTransform("map", "odom", 0, 0, 0),
        **binding,
    )
    wall = (2, 2)
    hit = RangeCellBatch(
        robot_id, 7, "11", before.epoch, "cal-1", 4, 1,
        100_000, 1_000_000, "obstacle_hit", (wall,), True,
    )
    floor = replace(hit, lane=0, kind="floor_supported")
    runtime.record_range_batch(robot_id, floor, now_us=1_000_000)
    runtime.record_range_batch(robot_id, hit, now_us=1_000_000)
    assert before.state(*wall, now_us=1_000_000) == "occupied"
    assert before.log_odds(*wall) == pytest.approx(1.2)

    # One-cell map-to-odom correction, with the same body/head/calibration.
    # Even reuse of the same tag ID must create a distinct map epoch.
    corrected = runtime.bind_qualified_grid(
        robot_id, anchor_id=anchor_id,
        map_to_odom=PlanarTransform("map", "odom", CELL_MM, 0, 0), **binding,
    )
    assert corrected is not before
    assert corrected.epoch == before.epoch + 1
    assert corrected.state(*wall, now_us=1_100_000) == "unknown"
    assert corrected.log_odds(*wall) == 0.0
    with pytest.raises(GridEvidenceError):
        runtime.record_range_batch(robot_id, hit, now_us=1_100_000)

    new_wall = (wall[0] + 1, wall[1])
    fresh = replace(
        hit, epoch=corrected.epoch, sequence=2, sample_us=200_000,
        received_us=1_100_000, cells=(new_wall,),
    )
    runtime.record_range_batch(
        robot_id, replace(fresh, lane=0, kind="floor_supported"), now_us=1_100_000,
    )
    runtime.record_range_batch(robot_id, fresh, now_us=1_100_000)
    snapshot = corrected.snapshot(now_us=1_100_000)
    assert snapshot.anchored and snapshot.anchor_id == anchor_id
    assert snapshot.support.count("occupied") == 1
    assert snapshot.support[wall[1] * snapshot.width + wall[0]] == "unknown"
    assert snapshot.support[new_wall[1] * snapshot.width + new_wall[0]] == "occupied"


# --- Merged from test_spatial_bracket_intermediate.py ---

@pytest.mark.parametrize('delta', [0, 1, -1])
def test_intermediate_motion(delta):
    fence = PoseFence('robot-01')
    packet = dict(robot_id='robot-01', v=2, heading_quality="valid", xy_quality="valid",
                body_boot=9, origin=3, seq=1,
                  sample_us=1_000_000, x_mm=25, y_mm=-30, yaw_mrad=1000,
                  quality='valid', head_boot=12)
    fence.observe(packet, 100.0, request_started_at=99.99)
    before = fence.observe(dict(packet, seq=2, sample_us=1_100_000), 100.1,
                           request_started_at=100.09)
    fence.observe(dict(packet, seq=3, sample_us=1_200_000, x_mm=25 + delta),
                  100.2, request_started_at=100.19)
    after = fence.observe(dict(packet, seq=4, sample_us=1_300_000), 100.3,
                          request_started_at=100.27)
    kwargs = dict(fence=fence, before=before, after=after,
                  previous_camera=(12, 7, 9000), camera=(12, 8, 10000),
                  camera_received_at=100.2, stream_generation_before=1,
                  stream_generation_after=1, motion_epoch_before=4, motion_epoch_after=4,
                  disarmed_before=True, disarmed_after=True, now=100.31,
                  max_optical_lag_s=0.05, max_body_lag_s=0.05)
    if delta:
        with pytest.raises(BracketError, match='changed odometry'):
            validate_stationary_bracket(**kwargs)
    else:
        assert validate_stationary_bracket(**kwargs).odom_base.x_mm == 25


def test_after_source_lag_must_fit_measured_bracket_budget():
    fence = PoseFence('robot-01')
    packet = dict(robot_id='robot-01', v=2, heading_quality="valid", xy_quality="valid",
                body_boot=9, origin=3, seq=1,
                  sample_us=1_000_000, x_mm=25, y_mm=-30, yaw_mrad=1000,
                  quality='valid', head_boot=12)
    fence.observe(packet, 100.0, request_started_at=99.99)
    before = fence.observe(dict(packet, seq=2, sample_us=1_100_000), 100.1,
                           request_started_at=100.09)
    # The HTTP response is fast but the WROOM source only advanced 40 ms.
    after = fence.observe(dict(packet, seq=3, sample_us=1_140_000), 100.3,
                          request_started_at=100.27)
    assert fence.current(100.31) is after
    with pytest.raises(BracketError, match='source freshness'):
        validate_stationary_bracket(
            fence=fence, before=before, after=after,
            previous_camera=(12, 7, 9000), camera=(12, 8, 10000),
            camera_received_at=100.2, stream_generation_before=1,
            stream_generation_after=1, motion_epoch_before=4, motion_epoch_after=4,
            disarmed_before=True, disarmed_after=True, now=100.31,
            max_optical_lag_s=0.05, max_body_lag_s=0.05,
        )
    assert fence.needs_reanchor
    assert fence.current(100.31) is None


# --- Merged from test_spatial_calibration_epoch.py ---

def test_returning_to_calibration_cannot_restore_old_evidence():
    grid = SpatialGrid('robot-01', 7, 'odom-1', 'tag-4', 'camera-a', 4, 3)
    floor = RangeCellBatch('robot-01', 7, 'odom-1', 0, 'camera-a', 0, 1,
                           100_000, 1_000_000, 'floor_supported', ((1, 1),), True)
    clear = replace(floor, lane=4, kind='obstacle_clear')
    grid.record(floor, now_us=1_000_000)
    grid.record(clear, now_us=1_000_000)
    assert grid.state(1, 1, now_us=1_000_001) == 'safe'
    grid.invalidate_calibration('camera-b')
    grid.invalidate_calibration('camera-a')
    assert grid.state(1, 1, now_us=1_000_002) == 'out_of_calibration'
    assert grid.snapshot(now_us=1_000_002).support[5] == 'unsafe'
    floor = replace(floor, epoch=2, sequence=2, sample_us=200_000,
                    received_us=1_100_000)
    grid.record(floor, now_us=1_100_000)
    assert grid.state(1, 1, now_us=1_100_000) == 'out_of_calibration'
    hit = replace(floor, lane=4, kind='obstacle_hit')
    grid.record(hit, now_us=1_100_000)
    assert grid.log_odds(1, 1) == pytest.approx(1.2)
    assert grid.state(1, 1, now_us=1_100_000) == 'occupied'


def test_calibration_and_same_boot_origin_transitions_preserve_clock_offset(tmp_path):
    from pathlib import Path

    from desk_robot.config import load_settings
    from desk_robot.memory import MemoryStore
    from desk_robot.route_planner import SafetyEnvelope
    from desk_robot.spatial_runtime import SpatialRuntime

    for mode in ("calibration", "same_boot_origin"):
        grid = SpatialGrid('r', 7, 'o', 'a', 'c', 3, 3)
        floor = RangeCellBatch('r', 7, 'o', 0, 'c', 0, 1,
                               1_000_000, 2_000_000, 'floor_supported', ((1, 1),), True)
        clear = replace(floor, lane=4, kind='obstacle_clear')
        grid.record(floor, now_us=2_000_000)
        grid.record(clear, now_us=2_000_000)
        assert grid.state(1, 1, now_us=2_000_000) == 'safe'

        if mode == "calibration":
            grid.invalidate_calibration('c-new')
            next_origin, next_cal = 'o', 'c-new'
        else:
            grid.invalidate_origin(7, 'new-origin')
            next_origin, next_cal = 'new-origin', 'c'

        lagged_floor = RangeCellBatch(
            'r', 7, next_origin, 1, next_cal, 0, 2,
            1_100_000, 2_500_000, 'floor_supported', ((1, 1),), True,
        )
        with pytest.raises(GridEvidenceError, match="source clock diverged"):
            grid.record(lagged_floor, now_us=2_500_000)
        assert grid.state(1, 1, now_us=2_500_000) != 'safe'

    # True WROOM reboot changes body_boot and resets the clock baseline cleanly.
    reboot_grid = SpatialGrid('r', 7, 'o', 'a', 'c', 3, 3)
    reboot_grid.record(
        RangeCellBatch('r', 7, 'o', 0, 'c', 0, 1,
                       1_000_000, 2_000_000, 'floor_supported', ((1, 1),), True),
        now_us=2_000_000,
    )
    reboot_grid.invalidate_origin(8, 'reboot-origin')
    reboot_grid.record(
        RangeCellBatch('r', 8, 'reboot-origin', 1, 'c', 0, 1,
                       1_100_000, 2_500_000, 'floor_supported', ((1, 1),), True),
        now_us=2_500_000,
    )
    assert reboot_grid.state(1, 1, now_us=2_500_000) == 'unknown'

    # Replacing the SpatialGrid in SpatialRuntime for unchanged body_boot retains offset.
    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config/fleet.simulation.toml"
    )
    memory = MemoryStore(tmp_path, [r.id for r in settings.robots])
    runtime = SpatialRuntime(settings, memory)
    env = SafetyEnvelope(3, 2, 2, 15, True)
    runtime.bind_qualified_grid(
        "robot-01", body_boot=7, origin_id="o1", anchor_id="a1",
        calibration_id="c1", camera_boot=10, width=3, height=3, envelope=env,
        anchored=True,
    )
    epoch1 = runtime.state("robot-01").epoch
    runtime.record_range_batch(
        "robot-01",
        RangeCellBatch("robot-01", 7, "o1", epoch1, "c1", 0, 1,
                       1_000_000, 2_000_000, "floor_supported", ((1, 1),), True),
        now_us=2_000_000,
    )
    runtime.bind_qualified_grid(
        "robot-01", body_boot=7, origin_id="o2", anchor_id="a1",
        calibration_id="c2", camera_boot=10, width=3, height=3, envelope=env,
        anchored=True,
    )
    epoch2 = runtime.state("robot-01").epoch
    with pytest.raises(GridEvidenceError, match="source clock diverged"):
        runtime.record_range_batch(
            "robot-01",
            RangeCellBatch("robot-01", 7, "o2", epoch2, "c2", 0, 1,
                           1_100_000, 2_500_000, "floor_supported", ((1, 1),), True),
            now_us=2_500_000,
        )


# --- Merged from test_spatial_frame_properties.py ---

@pytest.mark.parametrize("seed", [740, 741, 742, 743])
def test_rigid_transform_properties(seed):
    rng = random.Random(seed)
    for index in range(256):
        yaw = rng.uniform(-math.pi, math.pi)
        if index < 5:
            yaw = (-math.pi, -math.pi / 2, 0, math.pi / 2, math.pi)[index]
        other_yaw = rng.uniform(-math.pi, math.pi)
        a = complex(rng.uniform(-200_000, 200_000), rng.uniform(-200_000, 200_000))
        b = complex(rng.uniform(-200_000, 200_000), rng.uniform(-200_000, 200_000))
        p = complex(rng.uniform(-100_000, 100_000), rng.uniform(-100_000, 100_000))
        ab = PlanarTransform("map", "odom", a.real, a.imag, yaw)
        bc = PlanarTransform("odom", "base_link", b.real, b.imag, other_yaw)
        ba = ab.inverse()
        assert (ba.parent, ba.child) == ("odom", "map")
        assert ab.compose(ba) == PlanarTransform("map", "map", 0, 0, 0)
        assert ba.compose(ab) == PlanarTransform("odom", "odom", 0, 0, 0)
        expected = a + cmath.exp(1j * yaw) * p
        assert complex(*ab.point(p.real, p.imag)) == pytest.approx(expected, abs=1e-8, rel=0)
        assert complex(*ba.point(expected.real, expected.imag)) == pytest.approx(
            p, abs=1e-8, rel=0,
        )
        ac = ab.compose(bc)
        expected_chain = a + cmath.exp(1j * yaw) * (b + cmath.exp(1j * other_yaw) * p)
        assert complex(*ac.point(p.real, p.imag)) == pytest.approx(
            expected_chain, abs=1e-8, rel=0,
        )
        assert (ac.parent, ac.child) == ("map", "base_link")
        recovered = map_odom_transform(ac, bc)
        assert complex(recovered.x_mm, recovered.y_mm) == pytest.approx(a, abs=1e-8, rel=0)
        assert math.remainder(recovered.yaw_rad - yaw, math.tau) == pytest.approx(0, abs=1e-12)


def test_inverse_and_composition_do_not_expand_coordinate_domain():
    # The inverse of an admissible pose can fall outside the bounded square.
    edge = PlanarTransform("map", "odom", 1_000_000, 1_000_000, math.pi / 4)
    with pytest.raises(FrameError):
        edge.inverse()
    step = PlanarTransform("odom", "base_link", 1, 0, 0)
    boundary = PlanarTransform("map", "odom", 1_000_000, 0, 0)
    with pytest.raises(FrameError):
        boundary.compose(step)
    assert boundary.compose(boundary.inverse()) == PlanarTransform("map", "map", 0, 0, 0)


# --- Merged from test_spatial_geometry_helpers.py ---

@pytest.mark.parametrize(("angle", "expected"), [
    (math.pi, math.pi), (-math.pi, -math.pi),
    (3 * math.pi, -math.pi), (-3 * math.pi, math.pi),
    (3.142, 3.142 - math.tau), (-3.142, math.tau - 3.142),
    (math.tau, 0.0),
])
def test_wrap_yaw_rad_endpoints(angle: float, expected: float) -> None:
    assert wrap_yaw_rad(angle) == pytest.approx(expected)


@pytest.mark.parametrize(("angle", "expected"), [
    (math.pi / 2, (-4, 3)), (-math.pi / 2, (4, -3)),
    (math.pi, (-3, -4)), (0.0, (3, 4)),
])
def test_rotate_xy_axes(angle: float, expected: tuple[int, int]) -> None:
    assert rotate_xy(3, 4, angle) == pytest.approx(expected)


@pytest.mark.parametrize("angle", [-math.pi, -0.3, 0.0, 0.3, math.pi])
def test_transform_round_trip(angle: float) -> None:
    transform = PlanarTransform("map", "odom", 40, -70, angle)
    assert transform.inverse().point(*transform.point(100, 200)) == pytest.approx((100, 200))
    assert transform.compose(transform.inverse()) == PlanarTransform("map", "map", 0, 0, 0)


@pytest.mark.parametrize("yaw_mrad", [-3142, 3142])
def test_raw_receipt_yaw_preserved_until_frame_conversion(yaw_mrad: int) -> None:
    receipt = PoseReceipt("robot-01", 9, 3, 1, 100, 25, -30, yaw_mrad, "valid", 1.0, 12,
        v=2, heading_quality="valid", xy_quality="valid")
    assert receipt.yaw_rad == yaw_mrad / 1000.0
    transform = odom_base_transform(receipt)
    expected = yaw_mrad / 1000.0 - math.copysign(math.tau, yaw_mrad)
    assert transform.yaw_rad == pytest.approx(expected)
    assert transform.point(0, 0) == pytest.approx((25, -30))


# --- Merged from test_spatial_grid_bounds.py ---

FAR_CELL = 10**12 // CELL_MM  # One billion metres, converted to cell units.


def grid_1(width=64, height=64):
    return SpatialGrid("robot-01", 7, "odom-1", "tag-4", "cal-1", width, height)


def evidence_1(cells, sequence=1):
    return RangeCellBatch(
        "robot-01", 7, "odom-1", 0, "cal-1", 4, sequence,
        100_000 + sequence, 1_000_000 + sequence, "obstacle_hit", cells, True,
    )


@pytest.mark.parametrize("size", [0, 65, 10_000 // CELL_MM + 1, FAR_CELL, -FAR_CELL])
@pytest.mark.parametrize("axis", [0, 1])
def test_grid_dimensions_reject_impossible_desk_extent(size, axis):
    dimensions = [64, 64]
    dimensions[axis] = size
    with pytest.raises(ValueError, match="bounded spatial grid"):
        grid_1(*dimensions)


@pytest.mark.parametrize("point", [
    (FAR_CELL, 0), (-FAR_CELL, 0), (0, FAR_CELL), (0, -FAR_CELL),
    (501, 0), (0, 501), (64, 0), (0, 64), (-1, 0), (0, -1),
    (True, 0), (0, 1.0), ([], 0),
])
def test_invalid_coordinates_cannot_write_or_read_evidence(point):
    g = grid_1()
    first = evidence_1(((0, 0),))
    g.record(first, now_us=first.received_us)
    candidate = evidence_1(((0, 0), (1, 1), point), sequence=2)
    before = g.snapshot(now_us=candidate.received_us)
    with pytest.raises(GridEvidenceError):
        g.record(candidate, now_us=candidate.received_us)
    assert g.snapshot(now_us=candidate.received_us) == before
    assert len(g._cells) == 1
    assert g.log_odds(0, 0) == pytest.approx(1.2)
    assert g.log_odds(1, 1) == 0.0
    with pytest.raises(ValueError):
        g.state(*point, now_us=candidate.received_us)
    with pytest.raises(ValueError):
        g.log_odds(*point)
    # The rejected batch must not consume the source sequence.
    valid = replace(candidate, cells=((1, 1),))
    g.record(valid, now_us=valid.received_us)
    assert g.log_odds(1, 1) == pytest.approx(1.2)
    assert len(g._cells) == 2
    assert g.log_odds(0, 0) == pytest.approx(1.2)


def test_full_grid_stays_bounded_under_repeated_observations():
    g = grid_1()
    cells = tuple((x, y) for y in range(64) for x in range(64))
    for sequence, start in enumerate(range(0, len(cells), 256), 1):
        batch = evidence_1(cells[start:start + 256], sequence)
        g.record(batch, now_us=batch.received_us)
    assert len(g._cells) == 4096
    assert len(g.snapshot(now_us=batch.received_us).support) == 4096
    assert all(g.log_odds(*cell) == pytest.approx(1.2) for cell in cells)
    repeat = evidence_1(cells[:256], sequence + 1)
    g.record(repeat, now_us=repeat.received_us)
    assert len(g._cells) == 4096
    assert all(g.log_odds(*cell) == pytest.approx(2.4) for cell in cells[:256])
    assert all(g.log_odds(*cell) == pytest.approx(1.2) for cell in cells[256:])


# --- Merged from test_spatial_grid_clock_identity.py ---

def test_first_forward_lane_cannot_hide_old_conversion():
    grid = SpatialGrid('r', 1, 'o', 'a', 'c', 3, 3)
    floor = RangeCellBatch('r', 1, 'o', 0, 'c', 0, 1, 1_000_000, 2_000_000,
                           'floor_supported', ((1, 1),), True)
    grid.record(floor, now_us=2_000_000)
    grid.anchored = True
    old = replace(floor, lane=4, kind='obstacle_clear', sample_us=100_000)
    with pytest.raises(GridEvidenceError, match='clock diverged'):
        grid.record(old, now_us=2_000_000)
    assert not grid.anchored
    assert grid.state(1, 1, now_us=2_000_000) != 'safe'


@pytest.mark.parametrize('fields', [{'body_boot': True}, {'epoch': False}])
def test_boolean_identity_not_accepted(fields):
    grid = SpatialGrid('r', 1, 'o', 'a', 'c', 3, 3)
    floor = RangeCellBatch('r', 1, 'o', 0, 'c', 0, 1, 1_000_000, 2_000_000,
                           'floor_supported', ((1, 1),), True)
    with pytest.raises(GridEvidenceError):
        grid.record(replace(floor, **fields), now_us=2_000_000)
    assert grid.state(1, 1, now_us=2_000_000) == 'unknown'


def test_later_lane_reveals_old_initial_floor_sample():
    grid = SpatialGrid('r', 1, 'o', 'a', 'c', 3, 3)
    floor = RangeCellBatch('r', 1, 'o', 0, 'c', 0, 1, 100_000, 2_000_000,
                           'floor_supported', ((1, 1),), True)
    grid.record(floor, now_us=2_000_000)
    clear = replace(floor, lane=4, kind='obstacle_clear', sample_us=1_000_000)
    grid.record(clear, now_us=2_000_000)
    assert grid.state(1, 1, now_us=2_000_000) == 'stale'
    fresh = replace(floor, sequence=2, sample_us=1_010_000, received_us=2_010_000)
    grid.record(fresh, now_us=2_010_000)
    assert grid.state(1, 1, now_us=2_010_000) == 'safe'


# --- Merged from test_spatial_grid_metric_bounds.py ---

def grid_2():
    return SpatialGrid("robot-01", 7, "odom-1", "tag-4", "cal-1", 4, 3)


@pytest.mark.parametrize("axis", [0, 1])
@pytest.mark.parametrize("coordinate", [-20, -1, -0.001, math.nextafter(0.0, -1.0)])
def test_negative_metric_coordinates_never_alias_cell_zero(axis, coordinate):
    point = [0.0, 0.0]
    point[axis] = coordinate
    with pytest.raises(ValueError, match="outside map"):
        grid_2().cell_at_mm(*point)


@pytest.mark.parametrize("axis,extent", [(0, 80), (1, 60)])
def test_metric_cells_have_half_open_bounds(axis, extent):
    g = grid_2()
    assert g.snapshot(now_us=0).cell_mm == CELL_MM == 20
    point = [0.0, 0.0]
    for boundary in range(20, extent, 20):
        point[axis] = math.nextafter(boundary, 0.0)
        assert g.cell_at_mm(*point)[axis] == boundary // 20 - 1
        point[axis] = boundary
        assert g.cell_at_mm(*point)[axis] == boundary // 20
    point[axis] = math.nextafter(extent, 0.0)
    assert g.cell_at_mm(*point)[axis] == extent // 20 - 1
    for coordinate in (extent, math.nextafter(extent, math.inf), 10**1000):
        point[axis] = coordinate
        with pytest.raises(ValueError, match="outside map"):
            g.cell_at_mm(*point)


@pytest.mark.parametrize("coordinate", [math.nan, math.inf, -math.inf, True, "20"])
@pytest.mark.parametrize("axis", [0, 1])
def test_non_metric_coordinates_are_rejected(axis, coordinate):
    point = [0, 0]
    point[axis] = coordinate
    with pytest.raises(ValueError, match="outside map"):
        grid_2().cell_at_mm(*point)


def test_rectangular_grid_metric_lookup_preserves_xy_order():
    g = grid_2()
    assert g.cell_at_mm(79.5, 59.5) == (3, 2)
    assert g.cell_at_mm(20, 40) == (1, 2)
    assert g.cell_at_mm(0, -0.0) == (0, 0)
    assert g.state(*g.cell_at_mm(79.5, 59.5), now_us=0) == "unknown"
    assert g.log_odds(*g.cell_at_mm(79.5, 59.5)) == 0.0


# --- Merged from test_spatial_grid_order.py ---

def grid_3():
    return SpatialGrid('robot-01', 7, 'odom-1', 'tag-4', 'camera-abc', 4, 3)


def evidence_2(kind, lane, sample_us, received_us, cells=((1, 1),)):
    return RangeCellBatch('robot-01', 7, 'odom-1', 0, 'camera-abc', lane, 1,
                          sample_us, received_us, kind, cells, True)


@pytest.mark.parametrize('kind, hazard, lane, hazard_lane, expected', [
    ('floor_supported', 'floor_unsafe', 0, 1, 'unsafe'),
    ('obstacle_clear', 'obstacle_hit', 4, 5, 'occupied'),
])
@pytest.mark.parametrize('sample_us, received_us', [
    (100_000, 1_100_000),  # stale capture, later receipt
    (200_000, 1_050_000),  # tied capture, earlier receipt
    (200_000, 1_100_000),  # tied capture, later receipt
])
def test_cross_lane_delayed_clearance_cannot_replace_hazard(
    kind, hazard, lane, hazard_lane, expected, sample_us, received_us,
):
    g = grid_3()
    if kind == 'floor_supported':
        g.record(evidence_2('obstacle_clear', 4, 100_000, 1_000_000), now_us=1_000_000)
    else:
        g.record(evidence_2('floor_supported', 0, 100_000, 1_000_000), now_us=1_000_000)
    g.record(evidence_2(hazard, hazard_lane, 200_000, 1_060_000), now_us=1_060_000)
    with pytest.raises(GridEvidenceError, match='cell evidence'):
        g.record(evidence_2(kind, lane, sample_us, received_us, ((2, 1), (1, 1))),
                 now_us=1_100_000)
    assert g.state(1, 1, now_us=1_100_000) == expected
    assert (2, 1) not in g._cells
    assert g.snapshot(now_us=1_100_000).observed_at_us == 1_060_000


def test_later_floor_support_can_requalify_cell():
    g = grid_3()
    g.record(evidence_2('obstacle_clear', 4, 100_000, 1_000_000), now_us=1_000_000)
    g.record(evidence_2('floor_unsafe', 1, 200_000, 1_060_000), now_us=1_060_000)
    g.record(evidence_2('floor_supported', 0, 300_000, 1_100_000), now_us=1_100_000)
    assert g.state(1, 1, now_us=1_100_000) == 'safe'


# --- Merged from test_spatial_motion_blur_gate.py ---

@pytest.fixture
def runtime():
    settings = SimpleNamespace(
        mode="hardware",
        robots=[SimpleNamespace(id="robot-01")],
        voice_vision_tools_enabled=True,
        voice_memory_tools_enabled=True,
        camera_consent_generation=1,
    )
    return SpatialRuntime(settings, None)


async def test_direct_hardware_frame_cannot_bypass_stationarity(runtime, monkeypatch):
    infer = AsyncMock()
    monkeypatch.setattr("desk_robot.spatial_runtime.detect_object_frame", infer)
    frame = DetectorFrame(
        "robot-01", "operator-session", "operator-turn", "unanchored", 1,
        "unanchored", "uncalibrated", 0, runtime.host_boot_id, 1, 1,
        1_000_000, 1_000_000, 1_800_000_000, b"frame",
    )
    monkeypatch.setattr(runtime, "now_us", lambda: 1_000_000)
    receipt = await runtime.confirm_target_frame(
        Mock(), frame, label="key", model_qualified=True,
        safety_clear=lambda: True, request_is_current=lambda: True,
    )
    assert receipt.status == "rejected"
    assert receipt.reason == "camera_stationarity_unproven"
    assert receipt.evidence is None and receipt.box is None
    assert not receipt.may_execute and not receipt.arrived
    infer.assert_not_called()


@pytest.mark.parametrize("source,with_sidecar", [
    ("camera_seen", False), ("camera_not_seen", False),
    ("camera_seen", True), ("camera_not_seen", True), ("user_reported", True),
])
def test_unproven_camera_observation_never_reaches_memory(
    runtime, monkeypatch, source, with_sidecar,
):
    attach = Mock(return_value=True)
    monkeypatch.setattr(runtime.spatial_memory, "attach", attach)
    evidence = ObjectEvidence(
        "robot-01", "key", source, 1_800_000_000,
        captured_us=1_000_000 if source != "user_reported" else None,
        receipt_us=1_000_000 if source != "user_reported" else None,
        floor_mm=(40, 60) if source == "camera_seen" else None,
        projection_qualified=source == "camera_seen", confidence=0.95,
    )
    assert runtime.record_object_sighting(
        "robot-01", evidence, event_id="episode",
        spatial_evidence=Mock() if with_sidecar else None,
    ) is False
    assert runtime.state("robot-01").observations == []
    attach.assert_not_called()


@pytest.mark.parametrize("mode,source", [
    ("simulation", "camera_seen"), ("hardware", "user_reported"),
])
def test_synthetic_replay_and_user_report_are_not_camera_attestations(
    runtime, mode, source, monkeypatch,
):
    monkeypatch.setattr(runtime, "now_us", lambda: 0)
    runtime.settings.mode = mode
    evidence = ObjectEvidence("robot-01", "key", source, 1_800_000_000)
    assert runtime.record_object_sighting("robot-01", evidence) is True
    if source == "user_reported":
        evidence = replace(evidence, host_boot_id=runtime.host_boot_id, reported_us=0)
    assert runtime.state("robot-01").observations == [evidence]
    assert not runtime.record_object_sighting("robot-01", replace(evidence, reported_us=1))
    if source == "user_reported":
        assert not runtime.record_object_sighting("robot-01", replace(evidence, reported_us=None))
    assert runtime.state("robot-01").observations == [evidence]


@pytest.mark.parametrize("capture,report_wall,expected", [
    (940_000, 1_700_000_000, "user_reported"),  # Mac wall clock moved back.
    (940_000, 1_800_000_000, "user_reported"),
    (960_000, 1_900_000_000, "last_seen"),  # New capture after an inflated report.
    (950_000, 1_900_000_000, "historical_order_uncertain"),
])
def test_report_order_tracks_admission_not_wall_or_detector_completion(
    runtime, monkeypatch, capture, report_wall, expected,
):
    runtime.settings.mode = "simulation"
    grid = runtime.bind_qualified_grid(
        "robot-01", body_boot=7, origin_id="11", anchor_id="tag-1", calibration_id="cal-1",
        camera_boot=21, width=12, height=12, envelope=SafetyEnvelope(3, 2, 2, 15, True),
        anchored=True,
    )
    report = ObjectEvidence("robot-01", "key", "user_reported", report_wall)
    monkeypatch.setattr(runtime, "now_us", lambda: 950_000)
    assert runtime.record_object_sighting("robot-01", report)
    camera = ObjectEvidence(
        "robot-01", "key", "camera_seen", 1_800_000_000,
        captured_us=capture, receipt_us=990_000, host_boot_id=runtime.host_boot_id,
        camera_boot=21, camera_grant=1, frame_seq=3, confidence=0.9,
        origin_id="11", epoch=grid.epoch, anchor_id="tag-1", calibration_id="cal-1",
        floor_mm=(120, 220), projection_qualified=True,
    )
    monkeypatch.setattr(runtime, "now_us", lambda: 1_300_000)
    assert runtime.record_object_sighting("robot-01", camera)
    rows = runtime.state("robot-01").observations
    for _ in range(2):
        route, target, search = runtime.plan_navigation("robot-01", label="key")
        assert route.status == "rejected" and search is None
        if expected == "historical_order_uncertain":
            assert target.reason == expected and target.seen_at_wall_s is None
        else:
            assert target.status == expected
            assert target.seen_at_wall_s == (
                report_wall if expected == "user_reported" else camera.seen_at_wall_s
            )
        assert target.search_hint_mm == (camera.floor_mm if expected == "last_seen" else None)
        assert not target.may_execute and not target.arrived and target.confirmed_floor_mm is None
        rows.reverse()


async def test_pending_synthetic_inference_loses_authority_on_hardware_mode(runtime, monkeypatch):
    runtime.settings.mode = "simulation"
    frame = DetectorFrame(
        "robot-01", "operator-session", "operator-turn", "unanchored", 1,
        "unanchored", "uncalibrated", 0, runtime.host_boot_id, 1, 1,
        1_000_000, 1_000_000, 1_800_000_000, b"frame",
    )
    monkeypatch.setattr(runtime, "now_us", lambda: 1_000_000)

    async def infer(*args, request_is_current, **kwargs):
        assert request_is_current()
        runtime.settings.mode = "hardware"
        assert not request_is_current()
        return DetectorReceipt("rejected", "request_invalidated")

    monkeypatch.setattr("desk_robot.spatial_runtime.detect_object_frame", infer)
    receipt = await runtime.confirm_target_frame(
        Mock(), frame, label="key", model_qualified=True,
        safety_clear=lambda: True, request_is_current=lambda: True,
    )
    assert receipt.reason == "request_invalidated"
    assert receipt.evidence is None


# --- Merged from test_spatial_projection_rotation_reuse.py ---

@pytest.mark.parametrize("pitch,yaw", [(15, -15), (30, 15), (60, 0)])
def test_projection_reuses_rotation_for_both_planes(monkeypatch, pitch, yaw):
    lens = DockCameraCalibration(
        400, 400, 320, 240, 50, 4, (0.0,) * 5, 640, 480, "OV5640", 11, yaw,
    )
    cal = spatial_projection.FloorProjectionCalibration(
        lens, "rotation-test", 100, 23, pitch, (0, 0, 640, 480),
        (-1000, 1000), (-1000, 1000), 10, measured=True,
    )
    calls = []

    def track_rotation(x, y, angle):
        calls.append((x, y, angle))
        return rotate_xy(x, y, angle)

    monkeypatch.setattr(spatial_projection, "rotate_xy", track_rotation)
    result = cal.project(440, 320, image_width=640, image_height=480,
                         camera_sensor_pid="OV5640")
    p, a = math.radians(pitch), math.radians(yaw)
    # Independent pitch/yaw equations preserve the signed camera convention.
    ray_x = math.cos(p) - 0.2 * math.sin(p)
    ray_z = -math.sin(p) - 0.2 * math.cos(p)
    scale = 100 / -ray_z
    assert result.x_mm == pytest.approx(23 + scale * (ray_x * math.cos(a) - 0.3 * math.sin(a)))
    assert result.y_mm == pytest.approx(-11 + scale * (-ray_x * math.sin(a) - 0.3 * math.cos(a)))
    assert len(calls) == 2
    assert calls[0] == pytest.approx((1.0, -0.2, -p))
    assert calls[1] == pytest.approx((ray_x, -0.3, -a))


# --- Merged from test_spatial_route_frame_contract.py ---

@pytest.mark.parametrize(
    "heading,delta",
    [(0, (1, 0)), (1, (0, 1)), (2, (-1, 0)), (3, (0, -1))],
)
def test_cardinal_route_heading_matches_map_axes(heading, delta):
    grid = GridSnapshot(
        robot_id="robot-01", origin_id="origin-1", epoch=1,
        anchor_id="tag-1", calibration_id="cal-1", width=15, height=15,
        cell_mm=20, support=("safe",) * 225, observed_at_us=500,
        expires_at_us=4000, anchored=True,
    )
    start = (7, 7)
    goal = (start[0] + delta[0], start[1] + delta[1])
    request = RouteRequest(
        robot_id=grid.robot_id, origin_id=grid.origin_id, epoch=grid.epoch,
        anchor_id=grid.anchor_id, session_id="session-1", turn_id="turn-1",
        start=start, heading=heading, goal=goal, deadline_us=3000,
        goal_heading=heading,
    )
    envelope = SafetyEnvelope(3, 2, 2, 32, True)
    result = plan_route(grid, request, envelope, now_us=1000)
    assert result.status == "planned"
    assert result.cells == (start, goal)
    assert result.final_heading == heading
    assert result.may_execute is False


# --- Merged from test_spatial_runtime.py ---

@pytest.fixture
def spatial(tmp_path, monkeypatch):
    settings = SimpleNamespace(robots=[SimpleNamespace(id="robot-01")])
    runtime = SpatialRuntime(settings, MemoryStore(tmp_path / "mem", ["robot-01"]))
    grid = runtime.bind_qualified_grid(
        "robot-01", body_boot=7, origin_id="11", anchor_id="tag-1",
        calibration_id="cal-1", camera_boot=21, width=6, height=6,
        envelope=SafetyEnvelope(3, 2, 2, 15, True), anchored=True,
    )

    def unexpected_snapshot(**kwargs):
        pytest.fail("Invalid timing must be rejected before reading the grid")

    monkeypatch.setattr(grid, "to_route_snapshot", unexpected_snapshot)
    return runtime


@pytest.mark.parametrize("field", ["now_us", "horizon_us"])
@pytest.mark.parametrize(
    "bad", [float("nan"), float("inf"), -float("inf"), -1, True, False, 1.5, "100"],
)
def test_navigation_rejects_invalid_timing(spatial, field, bad):
    timing = {"now_us": 100, "horizon_us": 100}
    timing[field] = bad
    assert spatial.plan_navigation("robot-01", goal=(2, 2), **timing) == (
        RouteResult("rejected", "invalid_budget"), None, None,
    )


@pytest.mark.parametrize("bad", [0, None])
def test_navigation_rejects_nonpositive_or_missing_horizon(spatial, bad):
    assert spatial.plan_navigation(
        "robot-01", goal=(2, 2), now_us=100, horizon_us=bad,
    ) == (RouteResult("rejected", "invalid_budget"), None, None)


def test_navigation_rejects_invalid_implicit_clock(spatial, monkeypatch):
    monkeypatch.setattr(spatial, "now_us", lambda: float("nan"))
    assert spatial.plan_navigation("robot-01", label="cup") == (
        RouteResult("rejected", "invalid_budget"), None, None,
    )
