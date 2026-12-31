import math
from dataclasses import replace

import pytest
from desk_robot.dock_vision import DockCameraCalibration
from desk_robot.spatial_projection import FloorProjectionCalibration, ProjectionError


def calibration(**overrides):
    lens = DockCameraCalibration(
        fx=400, fy=400, cx=320, cy=240, tag_side_mm=50, marker_id=4,
        distortion_coeffs=(0.0, 0.0, 0.0, 0.0, 0.0),
        image_width_px=640, image_height_px=480,
        camera_sensor_pid="OV5640", mount_lateral_offset_mm=0,
        mount_yaw_deg=0,
    )
    return FloorProjectionCalibration(
        lens=lens, calibration_id="sample-cal-1", camera_height_mm=100,
        camera_forward_offset_mm=0, pitch_down_deg=30,
        valid_pixel_roi=(0, 0, 640, 480), valid_forward_mm=(-1000, 1000),
        valid_lateral_mm=(-1000, 1000), uncertainty_mm=10,
        measured=True, **overrides,
    )


def project(cal, u, v):
    return cal.project(u, v, image_width=640, image_height=480,
                       camera_sensor_pid="OV5640")


def test_optical_center_hits_measured_floor_and_positive_ray_directions():
    cal = calibration()
    center = project(cal, 320, 240)
    assert center.x_mm == pytest.approx(173.2050807569)
    assert center.y_mm == pytest.approx(0)
    right = project(cal, 420, 240)
    assert right.x_mm == pytest.approx(center.x_mm)
    assert right.y_mm == pytest.approx(-50)
    down = project(cal, 320, 320)
    assert down.x_mm < center.x_mm
    assert down.y_mm == pytest.approx(0)


def test_mount_yaw_right_rotates_forward_ray_towards_negative_y():
    cal = calibration()
    # Keep the positive yaw fixture inside DockCameraCalibration's measured
    # mount envelope, rather than bypassing the production +/-20 degree gate.
    new_lens = replace(cal.lens, mount_yaw_deg=15)
    rotated = project(replace(cal, lens=new_lens), 320, 240)
    assert rotated.x_mm == pytest.approx(167.3032607476, abs=0.01)
    assert rotated.y_mm == pytest.approx(-44.8287736084, abs=0.01)


def test_mount_yaw_outside_measured_limits_cannot_project():
    cal = calibration()
    with pytest.raises(ValueError, match="mount offset or yaw outside measured limits"):
        replace(cal.lens, mount_yaw_deg=45)
    with pytest.raises(ValueError, match="mount offset or yaw outside measured limits"):
        replace(cal.lens, mount_yaw_deg=-45)


def test_horizon_grazing_and_crop_rejected():
    cal = calibration()
    with pytest.raises(ProjectionError, match="grazes"):
        project(cal, 320, 9)
    # Off-axis ray with raw -ray_z > 0.15 (0.164415) but normalized
    # downward component < 0.15 (0.128381) must still be rejected as grazing,
    # while adjacent (600, 100) with normalized 0.155052 projects cleanly.
    low_cam = replace(cal, camera_height_mm=10)
    with pytest.raises(ProjectionError, match="grazes"):
        project(low_cam, 600, 85)
    valid_edge = project(low_cam, 600, 100)
    assert valid_edge.x_mm == pytest.approx(52.8732, abs=1e-3)
    assert valid_edge.y_mm == pytest.approx(-35.5526, abs=1e-3)
    with pytest.raises(ProjectionError, match="crop"):
        project(replace(cal, valid_pixel_roi=(100, 100, 540, 400)), 10, 200)
    with pytest.raises(ProjectionError, match="floor region"):
        project(replace(cal, valid_forward_mm=(0, 100)), 320, 240)


def test_camera_identity_and_resolution_are_strict():
    cal = calibration()
    with pytest.raises(ProjectionError, match="PID or resolution"):
        cal.project(320, 240, image_width=320, image_height=240,
                    camera_sensor_pid="OV5640")
    with pytest.raises(ProjectionError, match="PID or resolution"):
        cal.project(320, 240, image_width=640, image_height=480,
                    camera_sensor_pid="OV3660")


def test_unmeasured_mount_lens_or_window_cannot_project():
    cal = calibration()
    with pytest.raises(ProjectionError, match="Actual measured"):
        project(replace(cal, measured=False), 320, 240)
    with pytest.raises(ProjectionError, match="incomplete"):
        replace(cal, lens=replace(cal.lens, distortion_coeffs=None))
    with pytest.raises(ProjectionError, match="resolution"):
        replace(cal, valid_pixel_roi=(0, 0, 700, 480))


def test_distortion_uses_opencv_when_present():
    cv2 = pytest.importorskip("cv2")
    assert cv2 is not None
    cal = calibration()
    distorted = replace(cal, lens=replace(cal.lens,
                        distortion_coeffs=(0.1, -0.03, 0.0, 0.0, 0.0)))
    result = project(distorted, 320, 240)
    assert result.x_mm == pytest.approx(173.2050807569)

def test_off_axis_distortion_changes_metric_projection():
    pytest.importorskip("cv2")
    cal = calibration()
    distorted = replace(cal, lens=replace(cal.lens,
                        distortion_coeffs=(0.1, -0.03, 0.0, 0.0, 0.0)))
    # Brown-Conrady forward distortion of normalized ray (0.45, 0.25).
    # At the optical center distortion is zero, so the center-only test
    # cannot detect an implementation that silently uses a pinhole model.
    result = project(distorted, 504.390785, 342.439325)
    assert result.x_mm == pytest.approx(103.4220286821, abs=0.01)
    assert result.y_mm == pytest.approx(-62.8047468673, abs=0.01)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), 10**400, True])
@pytest.mark.parametrize("axis", [0, 1])
def test_invalid_pixel_coordinates_are_rejected(value, axis):
    pixel = [320, 240]
    pixel[axis] = value
    with pytest.raises(ProjectionError, match="crop"):
        project(calibration(), *pixel)


@pytest.mark.parametrize("pitch", [-30, 0, 90, float("nan"), float("inf")])
def test_invalid_camera_pitch_rejected(pitch):
    with pytest.raises(ProjectionError, match="pitch_down_deg"):
        replace(calibration(), pitch_down_deg=pitch)


@pytest.mark.parametrize("axis", ["fx", "fy"])
@pytest.mark.parametrize("value", [-400, 0, float("nan"), float("inf")])
def test_invalid_focal_length_rejected(axis, value):
    with pytest.raises(ValueError):
        replace(calibration().lens, **{axis: value})


def test_horizon_and_exact_grazing_limit_are_rejected():
    cal = replace(calibration(), pitch_down_deg=15)
    horizon_v = cal.lens.cy - cal.lens.fy * math.tan(math.radians(15))
    for v in (horizon_v - 1, horizon_v, horizon_v + 1):
        with pytest.raises(ProjectionError, match="grazes"):
            project(cal, 320, v)

    # At the optical center the ray has unit length. Set its measured
    # minimum to exactly the computed downward component, not a rounded angle.
    pitch = math.radians(cal.pitch_down_deg)
    downward = math.sin(pitch) / math.sqrt(math.cos(pitch)**2 + math.sin(pitch)**2)
    boundary = replace(cal, min_downward_ray=downward)
    with pytest.raises(ProjectionError, match="grazes"):
        project(boundary, 320, 240)
    accepted = project(replace(boundary, min_downward_ray=downward - 1e-6), 320, 240)
    assert accepted.x_mm == pytest.approx(cal.camera_height_mm / math.tan(pitch))


@pytest.mark.parametrize(
    ("forward", "right", "yaw"), [(23, 11, 15), (-23, -11, -15)],
)
def test_signed_camera_mount_translation(forward, right, yaw):
    # Synthetic optical center at 45 degrees: horizontal reach equals height.
    cal = calibration()
    lens = replace(cal.lens, mount_lateral_offset_mm=right, mount_yaw_deg=yaw)
    cal = replace(
        cal, lens=lens, camera_height_mm=80, camera_forward_offset_mm=forward,
        pitch_down_deg=45,
    )
    result = project(cal, cal.lens.cx, cal.lens.cy)
    assert result.x_mm == pytest.approx(forward + 80 * math.cos(math.radians(yaw)))
    assert result.y_mm == pytest.approx(-right - 80 * math.sin(math.radians(yaw)))


@pytest.mark.parametrize("identity", ["caf\u00e9", "cal-\uff11", "cal-\u00b2"])
def test_non_ascii_calibration_identity_rejected(identity):
    with pytest.raises(ProjectionError, match="Invalid calibration identity"):
        replace(calibration(), calibration_id=identity)


@pytest.mark.parametrize("identity", ["A", "Cal_1-v2", "a" * 96])
def test_ascii_calibration_identity_preserved(identity):
    cal = replace(calibration(), calibration_id=identity)
    assert project(cal, 320, 240).calibration_id == identity


def test_lab_dwell_projects_the_same_seconds_across_camera_rates():
    pytest.importorskip("mujoco")
    from evaluate_desk_view import evaluate

    slow = evaluate(hz=2)
    fast = evaluate(hz=37)
    assert slow["dwell_s"] == fast["dwell_s"]
    for result in (slow, fast):
        # Table coordinates (450, 340) and (550, 160) in 100 mm cells.
        grid = result["dwell_s"]
        assert grid[3][4] == 1.75 and grid[1][5] == 1.25
        assert sum(map(sum, grid)) == 3
        assert result["unknown_s"] == 4
        assert result["unknown_by_reason_s"] == {
            "out_of_frame": 1, "occluded": 1, "off_desk": 1, "gap": 1,
        }
        assert result["coverage"] == pytest.approx(3 / 7)
        assert result["max_projection_error_mm"] < 1e-6
        reasons = {tuple(t["target_mm"]): t["visibility"] for t in result["trace"]
                   if t["target_mm"] is not None}
        assert reasons[55, 0] == "out_of_frame"
        assert reasons[220, 0] == "occluded"  # desk under the red key
        assert reasons[790, 0] == "off_desk"


def test_lab_dwell_abstains_when_only_the_target_is_in_view():
    pytest.importorskip("mujoco")
    from evaluate_desk_view import evaluate

    near = evaluate(eye_height_mm=450, eye_distance_mm=800)
    assert near["eye"]["visibility"] == "out_of_frame"
    assert near["trace"][0]["visibility"] == "visible"
    assert near["max_projection_error_mm"] is None
    assert near["coverage"] == 0
    assert near["unknown_s"] == near["elapsed_s"]
    assert sum(map(sum, near["dwell_s"])) == 0
    farther = evaluate(eye_height_mm=450, eye_distance_mm=900)
    assert farther["eye"]["visibility"] == "visible"
    assert 0 < farther["eye"]["row_px"] < 2
    assert 68 < farther["camera"]["desk_start_x_mm"] < 69
    assert farther["coverage"] > 0


def test_uncertain_desk_replay_conserves_seconds_and_reports_unknown():
    pytest.importorskip("mujoco")
    from evaluate_desk_view import evaluate

    slow = evaluate(hz=2, sigma_mm=90)
    fast = evaluate(hz=37, sigma_mm=90)
    for a, b in zip(slow["dwell_s"], fast["dwell_s"], strict=True):
        assert a == pytest.approx(b)
    for result in (slow, fast):
        assert 0 < result["dwell_s"][3][4] < 1.75
        assert result["dwell_s"][3][3] > 0
        assert result["unknown_s"] > 4
        assert sum(map(sum, result["dwell_s"])) + result["unknown_s"] == pytest.approx(7)
        first, _, gap, *_ = result["trace"]
        prob = first["instantaneous"]["probability"]
        assert sum(map(sum, prob)) + first["instantaneous"]["unknown_mass"] == pytest.approx(1)
        assert first["summary"]["ambiguous"]
        assert gap["summary"] is None
        assert gap["instantaneous"]["unknown_mass"] == 1


@pytest.mark.parametrize("reason", ["blink", "absent", "occluded", "unsynchronized"])
def test_gaze_requires_contiguous_observed_intervals_and_keeps_ties_ambiguous(reason):
    from desk_robot.gaze import GazeDwell, GazeFrame, GazeView

    view = GazeView("head", "desk", 2, 7)
    dwell = GazeDwell(1, 2)
    a = GazeFrame(view, 1, 0, 100_000, ((0.4, 0.4),), track_id=1)
    assert not dwell.observe(a, now_us=100_000)
    dwell.bind(view)
    assert dwell.observe(a, now_us=100_000)
    summary = dwell.summary(view, now_us=100_000)
    assert summary["ambiguous"] and len(summary["hotspots"]) == 2
    assert summary["unknown_mass"] == pytest.approx(0.2)
    assert not dwell.observe(a, now_us=100_001)
    missing = GazeFrame(view, 2, 100_000, 300_000, reason=reason)
    assert dwell.observe(missing, now_us=300_000)
    assert dwell.summary(view, now_us=300_000) is None
    b = replace(a, seq=3, start_us=500_000, end_us=600_000, mass=((1.0, 0.0),))
    assert dwell.observe(b, now_us=600_000)
    report = dwell.report(view, now_us=600_000)
    assert report["dwell_s"][0] == pytest.approx([0.14, 0.04])
    assert report["coverage"] == pytest.approx(0.3)
    assert report["unknown_s"] == pytest.approx(0.42)
    assert report["unknown_by_reason_s"]["gap"] == pytest.approx(0.2)
    assert report["unknown_by_reason_s"][reason] == pytest.approx(0.2)
    assert dwell.summary(view, now_us=1_100_001) is None


def test_gaze_revision_consent_and_track_changes_clear_and_reject_late_results():
    from desk_robot.gaze import GazeDwell, GazeFrame, GazeView

    dwell = GazeDwell(1, 1)
    old = GazeView("virtual", "game", 1, 1)
    frame = GazeFrame(old, 1, 0, 10, ((1.0,),), track_id=2)
    dwell.bind(old)
    assert dwell.observe(frame, now_us=10)
    for current in (GazeView("mac", "desk", 1, 1), GazeView("mac", "desk", 2, 1),
                    GazeView("mac", "desk", 2, 2), GazeView("mac", "viewport", 2, 2)):
        assert dwell.summary(current, now_us=10) is None
        dwell.bind(current)
        assert dwell.report(old, now_us=10) is None
        assert not dwell.observe(frame, now_us=10)
        frame = replace(frame, view=current)
        assert not dwell.observe(frame, now_us=9)
        assert not dwell.observe(frame, now_us=500_011)
        assert dwell.observe(frame, now_us=10)
        assert dwell.summary(current, now_us=10)["hotspots"][0]["dwell_s"] == 0.00001
        old = current
    assert dwell.observe(replace(frame, seq=2, start_us=10, end_us=30, track_id=3), now_us=30)
    assert dwell.report(old, now_us=30)["elapsed_s"] == 0.00002
    dwell.bind(None)
    assert dwell.report(old, now_us=30) is None
    assert not dwell.observe(frame, now_us=30)
