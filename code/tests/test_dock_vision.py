"""Docking cannot gain motion or charger authority from image geometry."""
import math

import pytest
from desk_robot.dock_vision import (
    DockAssessment,
    DockCameraCalibration,
    DockPose,
    assess_dock,
    detect_apriltag,
)


def _encoded_frame(format_name="JPEG", size=(640, 480)):
    from io import BytesIO

    from PIL import Image

    output = BytesIO()
    Image.new("L", size, 255).save(output, format=format_name)
    return output.getvalue()


def calibration():
    return DockCameraCalibration(
        fx=410, fy=410, cx=320, cy=240,
        tag_side_mm=60, marker_id=12,
    )



@pytest.mark.parametrize(("offset", "yaw", "expected"), [
    (40.0, 0.0, 40.0),
    (-40.0, 0.0, -40.0),
    (0.0, 5.0, 500 * math.sin(math.radians(5))),
    (0.0, -5.0, -500 * math.sin(math.radians(5))),
])
def test_measured_camera_mount_maps_tag_into_chassis_centerline(
    offset, yaw, expected,
):
    from dataclasses import replace

    camera = replace(
        calibration(),
        mount_lateral_offset_mm=offset, mount_yaw_deg=yaw,
    )
    pose = DockPose(0, 0, 500, 0.5, 1)
    assert abs(camera.chassis_lateral_mm(pose) - expected) < 1e-6
    # Reprojection error alone describes the CAMERA, not robot centerline.
    assert pose.x_mm == 0


@pytest.mark.parametrize(("offset", "yaw"), [
    (None, 0.0), (0.0, None), (True, 0), (0, False),
    ("20", 0), (0, "5"), (101, 0), (-101, 0),
    (0, 21), (0, -21), (float("nan"), 0),
    (0, float("inf")), (10 ** 1000, 0),
])
def test_unmeasured_or_invalid_camera_mount_cannot_be_used_to_steer(
    offset, yaw,
):
    from dataclasses import replace

    with pytest.raises(ValueError):
        replace(calibration(), mount_lateral_offset_mm=offset,
                mount_yaw_deg=yaw)
    with pytest.raises(ValueError, match="mounting geometry"):
        calibration().chassis_lateral_mm(
            DockPose(0, 0, 500, 0.5, 1),
        )




@pytest.mark.parametrize(("x_mm", "z_mm", "yaw_deg"), [
    (1.7e308, 1.7e308, 20.0),
    (-1.7e308, 1.7e308, -20.0),
])
def test_dock_camera_mount_transform_overflow_fails_closed(
    x_mm, z_mm, yaw_deg,
):
    """Finite pose components must not become infinite chassis steering data."""
    from dataclasses import replace

    camera = replace(calibration(), mount_lateral_offset_mm=0.0,
                     mount_yaw_deg=yaw_deg)
    pose = DockPose(x_mm, 0, z_mm, 0.5, 1)
    with pytest.raises(ValueError, match="lateral transform"):
        camera.chassis_lateral_mm(pose)
    assessment = assess_dock(None, now=1.1, target_distance_mm=120)
    assert assessment.phase == "hold"
    assert not assessment.motor_authorized and not assessment.charging_authorized


def test_camera_calibration_never_guesses_zero_or_nan_geometry():
    assert calibration().tag_side_mm == 60
    for value in (0, -10, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            DockCameraCalibration(value, 410, 320, 240, 60, 12)
    with pytest.raises(ValueError):
        DockCameraCalibration(410, 410, 320, 240, 0, 12)


def test_docking_assessment_never_returns_motor_or_charger_permission():
    assert assess_dock(None, now=1, target_distance_mm=120).phase == "hold"
    for x, z, error, at, phase in (
        (80, 400, 0.5, 1, "align"),
        (0, 400, 0.5, 1, "approach"),
        (0, 80, 0.5, 1, "hold"),
        (0, 400, 5.0, 1, "hold"),
        (0, 400, 0.5, 0, "hold"),
        (0, 400, 0.5, 2, "hold"),
    ):
        assessment = assess_dock(
            DockPose(x, 0, z, error, at),
            now=1.1, target_distance_mm=120,
        )
        assert assessment.phase == phase
        assert assessment.motor_authorized is False
        assert assessment.charging_authorized is False


def test_dock_pose_rejects_bad_geometry():
    for z in (0, -1, math.nan, math.inf):
        with pytest.raises(ValueError):
            DockPose(0, 0, z, 1, 1)
    assert not DockAssessment("align", "not a command").motor_authorized


def test_dock_vision_rejects_bad_frames_without_cv2_or_io():
    with pytest.raises(ValueError):
        detect_apriltag(b"", calibration(), captured_at=1)
    with pytest.raises(ValueError):
        detect_apriltag(b"hello", calibration(), captured_at=float("nan"))


def test_dock_vision_rejects_nonnumeric_timing_without_loading_cv2():
    for value in (None, "1", True, float("inf")):
        with pytest.raises(ValueError):
            detect_apriltag(b"jpeg", calibration(), captured_at=value)
        with pytest.raises(ValueError):
            detect_apriltag(b"jpeg", calibration(), captured_at=1,
                            max_reprojection_error_px=value)


def test_distortion_coefficients_are_validated_without_motion_authority():
    from dataclasses import replace

    base = calibration()
    assert replace(base, distortion_coeffs=(0.1, -0.05, 0.001, 0.002, 0.0)).distortion_coeffs[0] == 0.1
    for invalid in ((1.0,), (0.0, 0.0, float("nan"), 0.0),
                    (0.0, 0.0, True, 0.0), [0.0] * 5):
        with pytest.raises(ValueError):
            replace(base, distortion_coeffs=invalid)
    assessment = assess_dock(DockPose(0, 0, 300, 0.5, 1),
                             now=1.1, target_distance_mm=120)
    assert not assessment.motor_authorized and not assessment.charging_authorized




@pytest.mark.parametrize(("width", "height"), [
    (640, None), (None, 480), (True, 480),
    (640, "480"), (79, 480), (640, 1600),
])
def test_dock_calibration_refuses_incomplete_or_invalid_image_mode(width, height):
    from dataclasses import replace
    with pytest.raises(ValueError):
        replace(calibration(), image_width_px=width, image_height_px=height)


def test_dock_detector_rejects_camera_mode_change_before_apriltag_pose():
    """Matching distortion and focal lengths are invalid at another JPEG size."""
    from dataclasses import replace

    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    measured = replace(
        calibration(), image_width_px=640, image_height_px=480,
        distortion_coeffs=(0.18, -0.07, 0.003, -0.002, 0.01),
    )
    ok, jpeg = cv2.imencode(".jpg", np.zeros((240, 320), dtype=np.uint8))
    assert ok
    with pytest.raises(ValueError, match="resolution differs"):
        detect_apriltag(jpeg.tobytes(), measured, captured_at=5.0)


def test_measured_distortion_recovers_synthetic_apriltag_pose(monkeypatch):
    """Exercise the real OpenCV PnP path with projected distorted corners.

    This is synthetic geometry, not a calibrated XIAO camera or dock trial.
    """
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    distortion = (0.18, -0.07, 0.003, -0.002, 0.01)
    camera = DockCameraCalibration(
        fx=410, fy=410, cx=320, cy=240, tag_side_mm=60,
        marker_id=12, distortion_coeffs=distortion,
        image_width_px=640, image_height_px=480,
    )
    half = camera.tag_side_mm / 2
    object_points = np.array([
        [-half, half, 0], [half, half, 0],
        [half, -half, 0], [-half, -half, 0],
    ], dtype=np.float64)
    intrinsics = np.array([
        [camera.fx, 0, camera.cx], [0, camera.fy, camera.cy],
        [0, 0, 1],
    ], dtype=np.float64)
    # A real printed AprilTag faces the lens: its surface normal points
    # toward the camera, not away as in an inverted synthetic square.
    rotation = np.array([[math.pi - 0.08], [-0.04], [0.03]])
    translation = np.array([[14.0], [-8.0], [380.0]])
    corners, _ = cv2.projectPoints(
        object_points, rotation, translation, intrinsics,
        np.asarray(distortion, dtype=np.float64),
    )

    class SyntheticDetector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [corners.astype(np.float32).reshape(1, 4, 2)], np.array([[12]]), []

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", SyntheticDetector)
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    pose = detect_apriltag(jpeg.tobytes(), camera, captured_at=5.0)
    assert pose is not None
    assert abs(pose.x_mm - 14.0) < 0.1
    assert abs(pose.y_mm + 8.0) < 0.1
    assert abs(pose.z_mm - 380.0) < 0.5
    assert pose.reprojection_error_px < 0.1
    assessment = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert assessment.phase == "approach"
    assert assessment.motor_authorized is False
    assert assessment.charging_authorized is False


def test_real_printed_apriltag_faces_camera_before_dock_approach():
    """Use real OpenCV tag generation/detection, not a mocked marker ID."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    dictionary = cv2.aruco.getPredefinedDictionary(
        cv2.aruco.DICT_APRILTAG_36h11,
    )
    tag = cv2.aruco.generateImageMarker(dictionary, 12, 160)
    canvas = np.full((480, 640), 255, dtype=np.uint8)
    canvas[160:320, 240:400] = tag
    ok, jpeg = cv2.imencode(".jpg", canvas)
    assert ok
    cam = DockCameraCalibration(
        fx=410, fy=410, cx=320, cy=240, tag_side_mm=60,
        marker_id=12, image_width_px=640, image_height_px=480,
    )
    pose = detect_apriltag(jpeg.tobytes(), cam, captured_at=1.0)
    assert pose is not None
    assert abs(pose.x_mm) < 1
    assert abs(pose.y_mm) < 1
    assert 120 < pose.z_mm < 180
    assert pose.reprojection_error_px < 0.5
    decision = assess_dock(
        pose, now=1.05, target_distance_mm=120,
    )
    assert decision.phase == "approach"
    assert not decision.motor_authorized
    assert not decision.charging_authorized


def test_inverted_apriltag_plane_rejected_even_with_perfect_reprojection(monkeypatch):
    """A mirrored/back-facing tag cannot become a physical approach target."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    half = 30.0
    square = np.array([
        [-half, half, 0], [half, half, 0],
        [half, -half, 0], [-half, -half, 0],
    ], dtype=np.float64)
    K = np.array([[410, 0, 320], [0, 410, 240], [0, 0, 1]], dtype=np.float64)
    # Exactly inverted face. IPPE recovers a legitimate low-error PnP
    # solution, but its normal points AWAY from the camera.
    image_points, _ = cv2.projectPoints(
        square, np.zeros((3, 1)), np.array([[0.], [0.], [380.]]),
        K, np.zeros(5),
    )

    class BackFacingDetector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [
                image_points.astype(np.float32).reshape(1, 4, 2),
            ], np.array([[12]], dtype=np.int32), []

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", BackFacingDetector)
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    assert detect_apriltag(
        jpeg.tobytes(), calibration(), captured_at=5.0,
    ) is None
    decision = assess_dock(None, now=5.1, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized
    assert not decision.charging_authorized



@pytest.mark.parametrize("field", [
    "fx", "fy", "cx", "cy", "tag_side_mm", "distortion_coeffs",
])
def test_unrepresentable_measured_camera_number_is_rejected(field):
    from dataclasses import replace
    huge = 10 ** 1000
    change = {field: (0.0, 0.0, huge, 0.0) if field == "distortion_coeffs" else huge}
    with pytest.raises(ValueError):
        replace(calibration(), **change)


@pytest.mark.parametrize("field", [
    "x_mm", "y_mm", "z_mm", "reprojection_error_px", "captured_at",
])
def test_unrepresentable_pose_number_is_rejected(field):
    from dataclasses import replace
    pose = DockPose(0, 0, 300, 0.5, 1)
    with pytest.raises(ValueError):
        replace(pose, **{field: 10 ** 1000})


@pytest.mark.parametrize("field", [
    "now", "target_distance_mm", "max_age_seconds", "lateral_tolerance_mm",
])
def test_unrepresentable_assessment_number_never_grants_motion(field):
    options = dict(now=1.1, target_distance_mm=120,
                   max_age_seconds=0.2, lateral_tolerance_mm=15)
    options[field] = 10 ** 1000
    with pytest.raises(ValueError):
        assess_dock(DockPose(0, 0, 300, 0.5, 1), **options)


@pytest.mark.parametrize("field", ["captured_at", "max_reprojection_error_px"])
def test_unrepresentable_detector_timing_rejected_before_cv2(field):
    options = dict(captured_at=1, max_reprojection_error_px=3)
    options[field] = 10 ** 1000
    with pytest.raises(ValueError):
        detect_apriltag(b"jpeg", calibration(), **options)


@pytest.mark.parametrize(("cx", "cy", "error"), [
    pytest.param(640, 240, "optical center", id="cx-outside-frame"),
    pytest.param(320, 480, "optical center", id="cy-outside-frame"),
    pytest.param(10 ** 1000, 240, "cx must be finite", id="cx-overflow"),
    pytest.param(320, 10 ** 1000, "cy must be finite", id="cy-overflow"),
])
def test_measured_dock_optical_center_must_be_inside_capture(cx, cy, error):
    """Invalid principal points cannot authorize contact approach."""
    from dataclasses import replace

    with pytest.raises(ValueError, match=error):
        replace(calibration(), image_width_px=640, image_height_px=480,
                cx=cx, cy=cy)
    assessment = assess_dock(None, now=1, target_distance_mm=120)
    assert assessment.phase == "hold"
    assert not assessment.motor_authorized and not assessment.charging_authorized


@pytest.mark.parametrize("bad_corner", [
    (float("nan"), 120.0), (float("inf"), 120.0),
    (-1.0, 120.0), (640.0, 120.0),
    (100.0, -1.0), (100.0, 480.0),
])
def test_corrupt_or_off_frame_tag_corners_cannot_reach_pnp(monkeypatch, bad_corner):
    """Reject a detector's invalid geometry before native pose estimation."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    class BadDetector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            points = np.array([[
                [100.0, 100.0], [140.0, 100.0],
                [140.0, 140.0], [100.0, 140.0],
            ]], dtype=np.float64)
            points[0, 0] = bad_corner
            return [points], np.array([[12]]), []

    def forbidden_pnp(*args, **kwargs):
        pytest.fail("Invalid corners reached native solvePnP")

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", BadDetector)
    monkeypatch.setattr(cv2, "solvePnP", forbidden_pnp)
    monkeypatch.setattr(cv2, "solvePnPGeneric", forbidden_pnp)
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    assert detect_apriltag(jpeg.tobytes(), calibration(), captured_at=5) is None
    decision = assess_dock(None, now=5.1, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized and not decision.charging_authorized


@pytest.mark.parametrize("bad_points", [
    [], [[1.0, 2.0]] * 3, [[1.0, 2.0]] * 5,
    [[1.0, 2.0, 3.0]] * 4,
    [[1.0, 2.0]] * 2 + [["not-a-number", 3.0]] + [[1.0, 2.0]],
    [[10 ** 1000, 2.0]] * 4,
])
def test_malformed_detector_corner_shape_never_reaches_pnp(monkeypatch, bad_points):
    """A damaged native detector result must not crash or authorize docking."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    class MalformedDetector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [bad_points], np.array([[12]]), []

    def forbidden_pnp(*args, **kwargs):
        pytest.fail("Malformed detector corners reached solvePnP")

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", MalformedDetector)
    monkeypatch.setattr(cv2, "solvePnP", forbidden_pnp)
    monkeypatch.setattr(cv2, "solvePnPGeneric", forbidden_pnp)
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    pose = detect_apriltag(jpeg.tobytes(), calibration(), captured_at=5)
    assert pose is None
    decision = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized and not decision.charging_authorized


@pytest.mark.parametrize("bad_ids", [
    [[12.0]], [[True]], [[12, 12]], [[12], [12]],
    [[float("nan")]], [["12"]], [12], [],
])
def test_malformed_detector_ids_cannot_select_dock_pose(monkeypatch, bad_ids):
    """Corrupt native marker IDs must not reach pose estimation or authority."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    class BadIdsDetector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            corners = [np.array([[
                [100.0, 100.0], [140.0, 100.0],
                [140.0, 140.0], [100.0, 140.0],
            ]], dtype=np.float32)]
            return corners, np.asarray(bad_ids), []

    def forbidden_pnp(*args, **kwargs):
        pytest.fail("Corrupt detector IDs reached solvePnP")

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", BadIdsDetector)
    monkeypatch.setattr(cv2, "solvePnP", forbidden_pnp)
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    pose = detect_apriltag(jpeg.tobytes(), calibration(), captured_at=5)
    assert pose is None
    decision = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized and not decision.charging_authorized


@pytest.mark.parametrize("failure_stage", ["detect", "solve", "project"])
def test_native_opencv_failure_fails_closed_without_pose_authority(monkeypatch, failure_stage):
    """A native detector or PnP error cannot become an approach observation."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    class Detector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            if failure_stage == "detect":
                raise cv2.error("simulated native detector failure")
            points = np.array([[[100., 100.], [140., 100.],
                                [140., 140.], [100., 140.]]], dtype=np.float32)
            return [points], np.array([[12]], dtype=np.int32), []

    def solve(*args, **kwargs):
        if failure_stage == "solve":
            raise cv2.error("simulated native solve failure")
        return 1, [np.zeros((3, 1))], [np.array([[0.], [0.], [400.]])], None

    def project(*args, **kwargs):
        raise cv2.error("simulated native projection failure")

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", Detector)
    monkeypatch.setattr(cv2, "solvePnPGeneric", solve)
    monkeypatch.setattr(cv2, "projectPoints", project)
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    pose = detect_apriltag(jpeg.tobytes(), calibration(), captured_at=5)
    assert pose is None
    assessment = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert assessment.phase == "hold"
    assert assessment.motor_authorized is False
    assert assessment.charging_authorized is False


@pytest.mark.parametrize("bad_corners", [
    None, 12, (1, 2, 3), {"marker": 12},
])
def test_corrupt_detector_corner_container_fails_closed(monkeypatch, bad_corners):
    """Native detector output cannot crash the observation safety boundary."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    class CorruptDetector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return bad_corners, np.array([[12]], dtype=np.int32), []

    def forbidden_pnp(*args, **kwargs):
        pytest.fail("Malformed corners reached native pose estimation")

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", CorruptDetector)
    monkeypatch.setattr(cv2, "solvePnP", forbidden_pnp)
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    pose = detect_apriltag(jpeg.tobytes(), calibration(), captured_at=5)
    assert pose is None
    decision = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized
    assert not decision.charging_authorized


@pytest.mark.parametrize("decode_failure", ["native_error", "empty_frame"])
def test_dock_jpeg_decode_failure_cannot_authorize_motion(monkeypatch, decode_failure):
    """A failed native JPEG decode never reaches marker detection or motor authority."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")

    def corrupt_decode(*args, **kwargs):
        if decode_failure == "native_error":
            raise cv2.error("simulated JPEG decoder failure")
        return None

    def forbidden_dictionary(*args, **kwargs):
        pytest.fail("Failed JPEG reached AprilTag detection")

    monkeypatch.setattr(cv2, "imdecode", corrupt_decode)
    monkeypatch.setattr(cv2.aruco, "getPredefinedDictionary", forbidden_dictionary)
    if decode_failure == "native_error":
        pose = detect_apriltag(_encoded_frame(), calibration(), captured_at=5)
        assert pose is None
    else:
        with pytest.raises(ValueError, match="Invalid JPEG frame"):
            detect_apriltag(_encoded_frame(), calibration(), captured_at=5)
        pose = None
    assessment = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert assessment.phase == "hold"
    assert not assessment.motor_authorized
    assert not assessment.charging_authorized


@pytest.mark.parametrize("failure_stage", ["dictionary", "constructor"])
def test_native_apriltag_setup_failure_cannot_reach_pose_or_motion(monkeypatch, failure_stage):
    """A failed OpenCV detector initialization is not a trusted dock sighting."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    def broken_dictionary(*args, **kwargs):
        raise cv2.error("injected dictionary failure")

    class BrokenDetector:
        def __init__(self, dictionary):
            raise cv2.error("injected detector construction failure")

    def forbidden_pnp(*args, **kwargs):
        pytest.fail("Detector setup failure reached pose estimation")

    if failure_stage == "dictionary":
        monkeypatch.setattr(cv2.aruco, "getPredefinedDictionary", broken_dictionary)
    else:
        monkeypatch.setattr(cv2.aruco, "ArucoDetector", BrokenDetector)
    monkeypatch.setattr(cv2, "solvePnP", forbidden_pnp)
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    pose = detect_apriltag(jpeg.tobytes(), calibration(), captured_at=5)
    assert pose is None
    decision = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized
    assert not decision.charging_authorized


@pytest.mark.parametrize("points", [
    [[100., 100.], [100., 100.], [140., 140.], [100., 140.]],
    [[100., 100.], [140., 140.], [140., 100.], [100., 140.]],
    [[100., 100.], [101., 100.], [101., 101.], [100., 101.]],
    # Both have nonzero polygon area and edges longer than two pixels.
    [[100., 100.], [160., 100.], [120., 120.], [100., 160.]],
    [[100., 100.], [160., 150.], [160., 100.], [100., 160.]],
    # Convex but counterclockwise: violates the native detector contract.
    [[100., 100.], [100., 140.], [140., 140.], [140., 100.]],
])
def test_degenerate_dock_quad_rejected_before_native_pnp(monkeypatch, points):
    """Collapsed, crossed, concave and subpixel tags cannot provide a pose."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    class Detector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [np.asarray(points, dtype=np.float32).reshape(1, 4, 2)], (
                np.array([[12]], dtype=np.int32)), []

    def forbidden_pnp(*args, **kwargs):
        pytest.fail("Degenerate AprilTag reached solvePnP")

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", Detector)
    monkeypatch.setattr(cv2, "solvePnP", forbidden_pnp)
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    pose = detect_apriltag(jpeg.tobytes(), calibration(), captured_at=5)
    assert pose is None
    decision = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized
    assert not decision.charging_authorized


@pytest.mark.parametrize("bad_frame", [
    None, 1, [],
    pytest.param("one_dimensional", id="one-dimensional"),
    pytest.param("three_dimensional", id="three-dimensional"),
    pytest.param("empty_width", id="empty-width"),
])
def test_native_decoder_malformed_frame_shape_fails_closed(monkeypatch, bad_frame):
    """A decoder result without a 2D grayscale image cannot reach ArUco."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    if bad_frame == "one_dimensional":
        bad_frame = np.zeros(8, dtype=np.uint8)
    elif bad_frame == "three_dimensional":
        bad_frame = np.zeros((8, 8, 3), dtype=np.uint8)
    elif bad_frame == "empty_width":
        bad_frame = np.zeros((8, 0), dtype=np.uint8)

    def forbidden_dictionary(*args, **kwargs):
        pytest.fail("Malformed JPEG frame reached marker detection")

    monkeypatch.setattr(cv2, "imdecode", lambda *args, **kwargs: bad_frame)
    monkeypatch.setattr(cv2.aruco, "getPredefinedDictionary", forbidden_dictionary)
    with pytest.raises(ValueError, match="Invalid JPEG frame"):
        detect_apriltag(_encoded_frame(), calibration(), captured_at=5)
    decision = assess_dock(None, now=5.1, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized and not decision.charging_authorized


@pytest.mark.parametrize("bad_dtype", ["float32", "float64", "int16", "bool"])
def test_native_jpeg_decoder_non_uint8_frame_cannot_reach_detector(monkeypatch, bad_dtype):
    """A corrupt native decoder must not feed unexpected pixel types to ArUco."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    def corrupt_decode(*args, **kwargs):
        return np.zeros((480, 640), dtype=bad_dtype)

    def forbidden_detector(*args, **kwargs):
        pytest.fail("Non uint8 decoded frame reached native AprilTag detector")

    monkeypatch.setattr(cv2, "imdecode", corrupt_decode)
    monkeypatch.setattr(cv2.aruco, "getPredefinedDictionary", forbidden_detector)
    with pytest.raises(ValueError, match="Invalid JPEG frame"):
        detect_apriltag(_encoded_frame(), calibration(), captured_at=5)
    decision = assess_dock(None, now=5.1, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized and not decision.charging_authorized


@pytest.mark.parametrize("malformed_result", [
    None,
    (),
    ([],),
    ([], None),
    ([], None, [], "unexpected fourth field"),
    42,
])
def test_malformed_native_detector_result_fails_closed(monkeypatch, malformed_result):
    """Unexpected native return arity must never reach PnP or docking authority."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    class CorruptDetector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return malformed_result

    def forbidden_pnp(*args, **kwargs):
        pytest.fail("Malformed native detector result reached solvePnP")

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", CorruptDetector)
    monkeypatch.setattr(cv2, "solvePnP", forbidden_pnp)
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    pose = detect_apriltag(jpeg.tobytes(), calibration(), captured_at=5)
    assert pose is None
    decision = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized and not decision.charging_authorized


def test_dock_calibration_adds_identity_without_shifting_positional_mount():
    """New source labels must not reinterpret old positional mount geometry."""
    calibration = DockCameraCalibration(
        410, 410, 320, 240, 60, 1, None, 640, 480, "OV5640", 12.0, 2.0,
    )
    assert calibration.mount_lateral_offset_mm == 12.0
    assert calibration.mount_yaw_deg == 2.0
    assert calibration.robot_id is None
    assert calibration.head_device_id is None


@pytest.mark.parametrize("distance_mm", [80, 150, 400, 1000, 1900])
@pytest.mark.parametrize("yaw_deg", [0, 1, 10, 30, 44])
def test_front_facing_planar_pose_at_expected_distances(monkeypatch, distance_mm, yaw_deg):
    """Real OpenCV PnP on ideal projected corners, not a hardware trial."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    camera = DockCameraCalibration(410, 410, 320, 240, 60, 12)
    square = np.array([[-30., 30., 0.], [30., 30., 0.],
                       [30., -30., 0.], [-30., -30., 0.]])
    intrinsics = np.array([[410., 0, 320], [0, 410., 240], [0, 0, 1]])
    yaw = math.radians(yaw_deg)
    rotation = np.array([[math.cos(yaw), 0, math.sin(yaw)], [0, 1, 0],
                         [-math.sin(yaw), 0, math.cos(yaw)]]) @ np.diag([1., -1., -1.])
    corners, _ = cv2.projectPoints(
        square, cv2.Rodrigues(rotation)[0], np.array([0., 0., float(distance_mm)]),
        intrinsics, np.zeros(5),
    )

    class Detector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [corners.astype(np.float32).reshape(1, 4, 2)], np.array([[12]]), []

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", Detector)
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    pose = detect_apriltag(jpeg.tobytes(), camera, captured_at=5)
    assert pose is not None
    assert abs(pose.x_mm) < 1.0
    assert abs(pose.y_mm) < 1.0
    assert abs(pose.z_mm - distance_mm) < 1.0
    assert pose.reprojection_error_px <= 3.0


@pytest.mark.parametrize(("angle_deg", "native_corruption"), [
    (0, False), (110, False), (0, True),
])
def test_accurate_back_facing_or_overtilted_pose_does_not_retry(
    monkeypatch, angle_deg, native_corruption,
):
    """Reject reversed corner winding and independently reject a bad pose normal."""
    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    import numpy as np

    camera = DockCameraCalibration(410, 410, 320, 240, 60, 12)
    square = np.array([[-30., 30., 0.], [30., 30., 0.],
                       [30., -30., 0.], [-30., -30., 0.]])
    intrinsics = np.array([[410., 0, 320], [0, 410., 240], [0, 0, 1]])
    rvec = np.array([[math.radians(angle_deg)], [0.], [0.]])
    tvec = np.array([[0.], [0.], [400.]])
    # A real back-facing plane has reversed corner winding and must not
    # reach PnP. To exercise the normal gate independently, inject a
    # corrupt native result with physically valid clockwise observations.
    observed_rotation = np.array([[math.pi], [0.], [0.]]) if native_corruption else rvec
    corners, _ = cv2.projectPoints(square, observed_rotation, tvec, intrinsics, np.zeros(5))

    class Detector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [corners.astype(np.float32).reshape(1, 4, 2)], np.array([[12]]), []

    methods = []

    def solve(*args, flags):
        methods.append(flags)
        return 1, [rvec], [tvec], None

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", Detector)
    monkeypatch.setattr(cv2, "solvePnPGeneric", solve)
    monkeypatch.setattr(
        cv2, "solvePnP",
        lambda *args, flags: (methods.append(flags), True, rvec, tvec)[1:],
    )
    if native_corruption:
        monkeypatch.setattr(cv2, "projectPoints", lambda *args: (corners, None))
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    assert detect_apriltag(jpeg.tobytes(), camera, captured_at=5) is None
    expected_methods = [] if angle_deg == 0 and not native_corruption else [
        cv2.SOLVEPNP_IPPE_SQUARE,
    ]
    assert methods == expected_methods


@pytest.mark.parametrize("orientation", range(1, 9))
def test_apriltag_pose_uses_encoded_sensor_coordinates(orientation):
    """EXIF display rotation must not change metric tag position or image mode."""
    import io

    import numpy as np
    from PIL import Image

    cv2 = pytest.importorskip("cv2")
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
    canvas = np.full((480, 640), 255, dtype=np.uint8)
    canvas[160:320, 100:260] = cv2.aruco.generateImageMarker(dictionary, 12, 160)
    camera = DockCameraCalibration(
        410, 410, 320, 240, 60, 12, image_width_px=640, image_height_px=480,
    )
    image = Image.fromarray(canvas)
    exif = image.getexif()
    exif[274] = orientation
    output = io.BytesIO()
    image.save(output, format="JPEG", exif=exif)
    pose = detect_apriltag(output.getvalue(), camera, captured_at=1.0)
    assert pose is not None
    assert pose.x_mm == pytest.approx(-53.02, abs=1.0)
    assert pose.z_mm == pytest.approx(154.72, abs=2.0)
    assert pose.reprojection_error_px < 0.5
    assessment = assess_dock(pose, now=1.05, target_distance_mm=120)
    assert assessment.phase == "align"
    assert not assessment.motor_authorized
    assert not assessment.charging_authorized


@pytest.mark.parametrize("corner_error_px", [0.0, 3.0, 5.0])
def test_apriltag_reprojection_limits_each_corner(monkeypatch, corner_error_px):
    """A small pooled RMS cannot hide one badly reprojected marker corner."""
    import numpy as np

    cv2 = pytest.importorskip("cv2")
    square = np.array([
        [-30, 30, 0], [30, 30, 0], [30, -30, 0], [-30, -30, 0],
    ], dtype=np.float64)
    k = np.array([[410, 0, 320], [0, 410, 240], [0, 0, 1]], dtype=np.float64)
    rotation = np.array([[math.pi], [0.0], [0.0]])
    translation = np.array([[0.0], [0.0], [400.0]])
    points, _ = cv2.projectPoints(square, rotation, translation, k, np.zeros(5))
    observed = points.astype(np.float32).reshape(1, 4, 2)

    class Detector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [observed], np.array([[12]], dtype=np.int32), []

    # Isolate the acceptance gate from platform-dependent PnP convergence.
    # The other three corners are exact, so RMS for 5 px is only 2.5 px.
    projected = observed.astype(np.float64).reshape(4, 1, 2).copy()
    projected[0, 0, 0] += corner_error_px
    monkeypatch.setattr(cv2.aruco, "ArucoDetector", Detector)
    monkeypatch.setattr(
        cv2, "solvePnPGeneric",
        lambda *a, **kw: (1, [rotation], [translation], None),
    )
    monkeypatch.setattr(cv2, "projectPoints", lambda *a: (projected, None))
    ok, jpeg = cv2.imencode(".jpg", np.zeros((480, 640), dtype=np.uint8))
    assert ok
    camera = DockCameraCalibration(410, 410, 320, 240, 60, 12)
    pose = detect_apriltag(jpeg.tobytes(), camera, captured_at=1.0)
    if corner_error_px > 3:
        assert pose is None
        assert assess_dock(pose, now=1.05, target_distance_mm=120).phase == "hold"
    else:
        assert pose is not None
        assert pose.reprojection_error_px == pytest.approx(corner_error_px / 2)


@pytest.mark.parametrize(("format_name", "size", "measured", "error"), [
    ("PNG", (640, 480), True, "Invalid JPEG frame"),
    ("JPEG", (320, 240), True, "resolution differs"),
    ("JPEG", (4097, 80), False, "Invalid JPEG frame"),
])
def test_dock_header_preflight_rejects_before_native_decode(
    monkeypatch, format_name, size, measured, error,
):
    """Wrong codec or raster must not allocate a native image or enter PnP."""
    from dataclasses import replace

    cv2 = pytest.importorskip("cv2")
    jpeg = _encoded_frame(format_name, size)
    camera = calibration()
    if measured:
        camera = replace(camera, image_width_px=640, image_height_px=480)

    def forbidden_decode(*args, **kwargs):
        pytest.fail("Invalid camera header reached OpenCV imdecode")

    monkeypatch.setattr(cv2, "imdecode", forbidden_decode)
    with pytest.raises(ValueError, match=error):
        detect_apriltag(jpeg, camera, captured_at=5)
    decision = assess_dock(None, now=5.1, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized
    assert not decision.charging_authorized


def test_dock_native_raster_must_match_encoded_dimensions(monkeypatch):
    """Even a legacy unmeasured frame cannot silently change raster dimensions."""
    import numpy as np

    cv2 = pytest.importorskip("cv2")
    jpeg = _encoded_frame()
    monkeypatch.setattr(cv2, "imdecode", lambda *args: np.zeros((240, 320), np.uint8))

    def forbidden_detector(*args):
        pytest.fail("Mismatched decoded raster reached AprilTag")

    monkeypatch.setattr(cv2.aruco, "getPredefinedDictionary", forbidden_detector)
    with pytest.raises(ValueError, match="resolution differs from encoded image"):
        detect_apriltag(jpeg, calibration(), captured_at=5)


@pytest.mark.parametrize("detected_id", [13, 14, 15, 16])
def test_detect_apriltag_rejects_wrong_valid_integer_marker_id(monkeypatch, detected_id):
    import numpy as np

    cv2 = pytest.importorskip("cv2")
    corners = [np.array([[[280.0, 200.0], [360.0, 200.0], [360.0, 280.0], [280.0, 280.0]]], dtype=np.float32)]

    class WrongIdDetector:
        def __init__(self, *_a):
            pass

        def detectMarkers(self, _gray):
            return corners, np.array([[detected_id]], dtype=np.int32), []

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", WrongIdDetector)
    monkeypatch.setattr(cv2, "solvePnP", lambda *a, **kw: pytest.fail("Wrong marker reached solvePnP"))
    pose = detect_apriltag(_encoded_frame(), calibration(), captured_at=2.0)
    assert pose is None
    decision = assess_dock(pose, now=2.05, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized
    assert not decision.charging_authorized


@pytest.mark.parametrize(("x_mm", "expected_phase"), [
    (-200.0, "hold"), (200.0, "align"),
])
def test_distorted_off_axis_tag_requires_face_to_viewing_ray(monkeypatch, x_mm, expected_phase):
    """The same axial tilt can yield a grazing or nearly head-on view."""
    import numpy as np

    cv2 = pytest.importorskip("cv2", reason="dock vision tests require the optional vision extra")
    distortion = (0.18, -0.07, 0.003, -0.002, 0.01)
    camera = DockCameraCalibration(
        410, 410, 320, 240, 60, 12, distortion,
        image_width_px=640, image_height_px=480,
    )
    angle = math.radians(35)
    rotation = np.array([
        [math.cos(angle), 0, math.sin(angle)],
        [0, 1, 0],
        [-math.sin(angle), 0, math.cos(angle)],
    ]) @ np.diag([1., -1., -1.])
    square = np.array([
        [-30., 30., 0.], [30., 30., 0.], [30., -30., 0.], [-30., -30., 0.],
    ])
    intrinsics = np.array([[410., 0, 320], [0, 410., 240], [0, 0, 1]])
    corners, _ = cv2.projectPoints(
        square, cv2.Rodrigues(rotation)[0], np.array([x_mm, 0., 400.]),
        intrinsics, np.asarray(distortion),
    )

    class Detector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [corners.astype(np.float32).reshape(1, 4, 2)], np.array([[12]]), []

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", Detector)
    pose = detect_apriltag(_encoded_frame(), camera, captured_at=5.0)
    assert (pose is None) == (expected_phase == "hold")
    assessment = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert assessment.phase == expected_phase
    assert not assessment.motor_authorized
    assert not assessment.charging_authorized


@pytest.mark.parametrize(("left", "top", "width", "height", "reaches_pnp"), [
    (2.9, 100, 40, 40, False),
    (3, 100, 40, 40, True),
    (596.1, 100, 40, 40, False),
    (596, 100, 40, 40, True),
    (100, 2.9, 40, 40, False),
    (100, 3, 40, 40, True),
    (100, 436.1, 40, 40, False),
    (100, 436, 40, 40, True),
    (100, 100, 7.9, 40, False),
    (100, 100, 8, 40, True),
    (100, 100, 40, 7.9, False),
    (100, 100, 40, 8, True),
])
def test_dock_tag_minimum_raster_footprint(
    monkeypatch, left, top, width, height, reaches_pnp,
):
    """Even in-frame corners need a full marker footprint and border margin."""
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    points = np.array([[
        [left, top], [left + width, top],
        [left + width, top + height], [left, top + height],
    ]], dtype=np.float64)

    class Detector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [points], np.array([[12]], dtype=np.int32), []

    calls = []

    def solve(*args, **kwargs):
        calls.append(True)
        return 0, (), (), None

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", Detector)
    monkeypatch.setattr(cv2, "solvePnPGeneric", solve)
    pose = detect_apriltag(_encoded_frame(), calibration(), captured_at=5)
    assert bool(calls) is reaches_pnp
    assert pose is None
    assessment = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert assessment.phase == "hold"
    assert not assessment.motor_authorized and not assessment.charging_authorized


@pytest.mark.parametrize(("error_px", "accepted"), [(1.0, True), (1.25, True), (1.26, False)])
def test_small_dock_tag_reprojection_is_bounded_by_cell_footprint(monkeypatch, error_px, accepted):
    """A sub-three-pixel residual can still exceed one cell of a distant tag."""
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    camera = DockCameraCalibration(410, 410, 320, 240, 20, 12)
    points = np.array([[[315., 235.], [325., 235.], [325., 245.], [315., 245.]]])
    projected = points.reshape(4, 1, 2).copy()
    projected[0, 0, 0] += error_px

    class Detector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [points], np.array([[12]], dtype=np.int32), []

    rvec = np.array([[math.pi], [0.], [0.]])
    tvec = np.array([[0.], [0.], [820.]])
    monkeypatch.setattr(cv2.aruco, "ArucoDetector", Detector)
    monkeypatch.setattr(
        cv2, "solvePnPGeneric", lambda *a, **kw: (1, [rvec], [tvec], None),
    )
    monkeypatch.setattr(cv2, "projectPoints", lambda *a: (projected, None))
    pose = detect_apriltag(_encoded_frame(), camera, captured_at=0)
    assert (pose is not None) is accepted
    if accepted:
        assert pose.reprojection_error_px == pytest.approx(error_px / 2)
    assessment = assess_dock(pose, now=0.2, target_distance_mm=120)
    assert assessment.phase == ("approach" if accepted else "hold")
    assert not assessment.motor_authorized and not assessment.charging_authorized
    for now in (-0.001, math.nextafter(0.2, math.inf)):
        assert assess_dock(pose, now=now, target_distance_mm=120).phase == "hold"


@pytest.mark.parametrize("invalid", ["missing_id", "mirrored"])
def test_dock_tag_missing_id_or_mirror_cannot_reach_pnp(monkeypatch, invalid):
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    points = np.array([[[280., 200.], [360., 200.], [360., 280.], [280., 280.]]])
    ids = np.array([[12]], dtype=np.int32)
    if invalid == "missing_id":
        ids = None
    else:
        points = points[:, ::-1]

    class Detector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [points], ids, []

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", Detector)
    monkeypatch.setattr(cv2, "solvePnP", lambda *a, **kw: pytest.fail("Invalid tag reached PnP"))
    pose = detect_apriltag(_encoded_frame(), calibration(), captured_at=5)
    assert pose is None
    assessment = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert assessment.phase == "hold"
    assert not assessment.motor_authorized and not assessment.charging_authorized


def test_dock_camera_mount_forward_offset_and_chassis_pose_with_yaw():
    """chassis_forward_mm and chassis_pose rotate/offset both (x, z) coordinates."""
    import math

    from desk_robot.dock_vision import DockCameraCalibration, DockPose

    for yaw in (10.0, -10.0):
        cal = DockCameraCalibration(
            fx=410, fy=410, cx=320, cy=240, tag_side_mm=60, marker_id=1,
            mount_lateral_offset_mm=15.0,
            mount_forward_offset_mm=-25.0,
            mount_yaw_deg=yaw,
        )
        pose = DockPose(x_mm=12.0, y_mm=-3.0, z_mm=180.0, reprojection_error_px=0.5, captured_at=1.0)
        rad = math.radians(yaw)
        expected_forward = -25.0 + (
            pose.z_mm * math.cos(-rad) - (-pose.x_mm) * math.sin(-rad)
        )
        expected_lateral = 15.0 + (
            pose.x_mm * math.cos(rad) + pose.z_mm * math.sin(rad)
        )
        assert cal.chassis_forward_mm(pose) == pytest.approx(expected_forward, abs=1e-6)
        chassis = cal.chassis_pose(pose)
        assert chassis.x_mm == pytest.approx(expected_lateral, abs=1e-6)
        assert chassis.z_mm == pytest.approx(expected_forward, abs=1e-6)
        assert chassis.y_mm == pose.y_mm

    incomplete = DockCameraCalibration(
        fx=410, fy=410, cx=320, cy=240, tag_side_mm=60, marker_id=1,
        mount_lateral_offset_mm=0.0, mount_yaw_deg=0.0, mount_forward_offset_mm=None,
    )
    sample = DockPose(x_mm=0.0, y_mm=0.0, z_mm=150.0, reprojection_error_px=0.2, captured_at=1.0)
    with pytest.raises(ValueError, match="unmeasured"):
        incomplete.chassis_pose(sample)

    behind_stop = DockCameraCalibration(
        fx=410, fy=410, cx=320, cy=240, tag_side_mm=60, marker_id=1,
        mount_lateral_offset_mm=0.0, mount_yaw_deg=0.0, mount_forward_offset_mm=-160.0,
    )
    with pytest.raises(ValueError, match="not positive"):
        behind_stop.chassis_pose(sample)

    for bad in (True, float("nan"), -251.0, 251.0):
        with pytest.raises(ValueError):
            DockCameraCalibration(
                fx=410, fy=410, cx=320, cy=240, tag_side_mm=60, marker_id=1,
                mount_forward_offset_mm=bad,
            )


@pytest.mark.parametrize("dtype", ["U16", "complex128", "object"])
def test_coercible_nonreal_dock_corners_never_reach_pnp(monkeypatch, dtype):
    """Native output must contain real numeric coordinates, not coercible data."""
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    points = np.array([[
        [100., 100.], [140., 100.], [140., 140.], [100., 140.],
    ]], dtype=dtype)

    class Detector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [points], np.array([[12]], dtype=np.int32), []

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", Detector)
    monkeypatch.setattr(cv2, "solvePnP", lambda *a, **kw: pytest.fail("Invalid dtype reached PnP"))
    pose = detect_apriltag(_encoded_frame(), calibration(), captured_at=5)
    assert pose is None
    decision = assess_dock(pose, now=5.1, target_distance_mm=120)
    assert decision.phase == "hold"
    assert not decision.motor_authorized and not decision.charging_authorized


@pytest.mark.parametrize(
    ("view_name", "tx", "ty", "tz", "yaw_deg", "max_xyz_err_mm"),
    [
        ("near", 0.0, 0.0, 160.0, 0.0, 6.0),
        # Stay clear of the default 15.0 mm lateral_tolerance_mm boundary so
        # dual-IPPE tilt under noise does not straddle approach/align (#426),
        # yet small enough that IPPE's clean radial bias stays < 0.05 px
        # (analytic: 0.030 px at 10 mm, 0.043 px at 15 mm, 0.068 px at 25 mm).
        ("far", 10.0, -5.0, 650.0, 0.0, 35.0),
        ("oblique_pos25", -10.0, 5.0, 320.0, 25.0, 18.0),
        ("oblique_neg25", 10.0, -5.0, 320.0, -25.0, 18.0),
        ("edge_frame", -195.0, -115.0, 320.0, 5.0, 15.0),
    ],
)
def test_detect_apriltag_noisy_corners_across_range_oblique_and_edge_views(
    monkeypatch, view_name, tx, ty, tz, yaw_deg, max_xyz_err_mm,
):
    """Real projectPoints + solvePnP behavior under corner noise; covariance remains open."""
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    cal = DockCameraCalibration(
        fx=410.0, fy=410.0, cx=320.0, cy=240.0, tag_side_mm=60.0, marker_id=12,
        distortion_coeffs=(0.0, 0.0, 0.0, 0.0, 0.0),
        image_width_px=640, image_height_px=480,
    )
    matrix, dist = cal.opencv_parameters()
    intrinsics = np.array(matrix, dtype=np.float64)
    distortion = np.asarray(dist, dtype=np.float64).reshape(-1, 1)
    side = cal.tag_side_mm / 2.0
    object_points = np.array([
        [-side, side, 0.0], [side, side, 0.0],
        [side, -side, 0.0], [-side, -side, 0.0],
    ], dtype=np.float64)

    # Rotate printed tag toward camera (pi around X), then oblique yaw around Y.
    yaw = math.radians(yaw_deg)
    rot_x_pi = np.array([[1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, -1.0]])
    rot_y = np.array([
        [math.cos(yaw), 0.0, math.sin(yaw)],
        [0.0, 1.0, 0.0],
        [-math.sin(yaw), 0.0, math.cos(yaw)],
    ])
    rvec_true, _ = cv2.Rodrigues(rot_y @ rot_x_pi)
    tvec_true = np.array([[tx], [ty], [tz]], dtype=np.float64)
    projected, _ = cv2.projectPoints(
        object_points, rvec_true, tvec_true, intrinsics, distortion,
    )
    clean_corners = projected.reshape(1, 4, 2)

    detected_box = {"points": clean_corners}

    class StubDetector:
        def __init__(self, dictionary):
            pass

        def detectMarkers(self, frame):
            return [detected_box["points"]], np.array([[12]], dtype=np.int32), []

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", StubDetector)
    frame = _encoded_frame()

    clean_pose = detect_apriltag(frame, cal, captured_at=10.0)
    assert clean_pose is not None, f"clean projection rejected for {view_name}"
    assert math.hypot(clean_pose.x_mm - tx, clean_pose.y_mm - ty) < 1.0
    assert abs(clean_pose.z_mm - tz) < 1.0
    assert clean_pose.reprojection_error_px < 0.05

    # Inject deterministic sub-pixel corner noise and run real solvePnP.
    subpixel_noise = np.array([
        [[0.25, -0.20], [-0.25, 0.25], [0.20, 0.25], [-0.20, -0.25]],
    ], dtype=np.float64)
    detected_box["points"] = clean_corners + subpixel_noise
    noisy_pose = detect_apriltag(frame, cal, captured_at=10.0)
    assert noisy_pose is not None, f"sub-pixel noise rejected for {view_name}"
    assert noisy_pose.reprojection_error_px > clean_pose.reprojection_error_px
    assert (noisy_pose.x_mm, noisy_pose.y_mm, noisy_pose.z_mm) != (
        clean_pose.x_mm, clean_pose.y_mm, clean_pose.z_mm,
    )
    assert abs(noisy_pose.x_mm - tx) <= max_xyz_err_mm
    assert abs(noisy_pose.y_mm - ty) <= max_xyz_err_mm
    assert abs(noisy_pose.z_mm - tz) <= max_xyz_err_mm
    decision = assess_dock(noisy_pose, now=10.1, target_distance_mm=120)
    assert decision.motor_authorized is False and decision.charging_authorized is False

    # Large non-rigid corner noise exceeds residual budget and fails closed.
    large_noise = np.array([
        [[18.0, -14.0], [-14.0, 18.0], [16.0, 14.0], [-16.0, -16.0]],
    ], dtype=np.float64)
    detected_box["points"] = clean_corners + large_noise
    rejected_pose = detect_apriltag(frame, cal, captured_at=10.0)
    assert rejected_pose is None
    hold_decision = assess_dock(rejected_pose, now=10.1, target_distance_mm=120)
    assert hold_decision.phase == "hold"
    assert not hold_decision.motor_authorized and not hold_decision.charging_authorized


@pytest.mark.parametrize(
    ("tvecs_mm", "target_distance_mm", "expect_pose"),
    [
        # Agree on approach phase and stay within 5 mm -> accepted (lowest error).
        ([(0.0, 0.0, 300.0), (1.0, 0.0, 301.0)], 120.0, True),
        # Disagree across approach vs align boundary -> hold (None).
        ([(5.0, 0.0, 300.0), (22.0, 0.0, 300.0)], 120.0, False),
        # Disagree across approach vs hold distance boundary -> hold (None).
        ([(0.0, 0.0, 118.0), (0.0, 0.0, 130.0)], 120.0, False),
        # Even sub-millimeter spread straddling lateral_tolerance_mm (15.0 mm)
        # holds with and without target_distance_mm (#426).
        ([(14.728, -5.0, 646.5), (15.05, -5.09, 646.6)], None, False),
        ([(14.728, -5.0, 646.5), (15.05, -5.09, 646.6)], 120.0, False),
        # Without target_distance_mm, spread > 5 mm still fails closed -> None.
        ([(0.0, 0.0, 290.0), (0.0, 0.0, 300.0)], None, False),
    ],
)
def test_solvepnp_generic_dual_candidate_ambiguity_holds(
    monkeypatch, tvecs_mm, target_distance_mm, expect_pose,
):
    import sys
    import types

    import numpy as np

    corners = np.array(
        [[[260.0, 180.0], [380.0, 180.0], [380.0, 300.0], [260.0, 300.0]]],
        dtype=np.float64,
    )
    rvec = np.array([[math.pi], [0.0], [0.0]])
    tvecs = [np.array([[x], [y], [z]], dtype=np.float64) for x, y, z in tvecs_mm]
    iterative_called = []

    class FakeAruco:
        DICT_APRILTAG_36h11 = 1

        @staticmethod
        def getPredefinedDictionary(_name):
            return object()

        class ArucoDetector:
            def __init__(self, _dictionary):
                pass

            def detectMarkers(self, _frame):
                return [corners], np.array([[12]], dtype=np.int32), []

    fake_cv2 = types.SimpleNamespace(
        error=RuntimeError,
        IMREAD_GRAYSCALE=0,
        IMREAD_IGNORE_ORIENTATION=128,
        SOLVEPNP_IPPE_SQUARE=7,
        SOLVEPNP_ITERATIVE=0,
        aruco=FakeAruco,
        imdecode=lambda _buf, _flags: np.zeros((480, 640), dtype=np.uint8),
        solvePnPGeneric=lambda *a, **kw: (len(tvecs), [rvec] * len(tvecs), tvecs, None),
        solvePnP=lambda *a, **kw: (iterative_called.append(True), (False, None, None))[1],
        projectPoints=lambda *a: (corners.reshape(4, 1, 2), None),
        Rodrigues=lambda _r: (np.diag([1.0, -1.0, -1.0]), None),
    )
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    pose = detect_apriltag(
        _encoded_frame(), calibration(), captured_at=1.0,
        target_distance_mm=target_distance_mm,
    )
    assert (pose is not None) is expect_pose
    assert not iterative_called
    if not expect_pose:
        decision = assess_dock(pose, now=1.05, target_distance_mm=120.0)
        assert decision.phase == "hold"
        assert not decision.motor_authorized and not decision.charging_authorized
