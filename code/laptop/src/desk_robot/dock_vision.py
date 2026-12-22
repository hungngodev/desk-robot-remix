"""Dock-marker perception adapter using OpenCV's established AprilTag dictionary.

This module performs calibrated geometric observation only. It never starts a
Coordinator job, arms the body, selects an actuator command, or tells a charging
controller to energize contacts. The robot's existing WROOM cliff/bumper/lease
path remains the sole movement authority.

Reuse: OpenCV's ArUco detector and SOLVEPNP_IPPE_SQUARE implementation.
https://docs.opencv.org/4.x/d5/dae/tutorial_aruco_detection.html
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

from .calibration import parse_aware_utc_datetime
from .dock_timing import DOCK_OBSERVATION_MAX_AGE_S, dock_age_is_fresh
from .json_strict import is_finite_number as _finite_number
from .spatial_frames import rotate_xy
from .vision import check_camera_jpeg


@dataclass(frozen=True)
class DockCameraCalibration:
    """Real measured camera intrinsics and physical marker side length."""

    fx: float
    fy: float
    cx: float
    cy: float
    tag_side_mm: float
    marker_id: int
    distortion_coeffs: tuple[float, ...] | None = None
    image_width_px: int | None = None
    image_height_px: int | None = None
    # Camera PID is calibration provenance, not a self-attested motor permit.
    camera_sensor_pid: str | None = None
    # Measured camera lens offset relative to the chassis centerline, right
    # positive, and horizontal yaw pointing right relative to chassis forward.
    # Image intrinsics alone cannot establish either mounting dimension.
    mount_lateral_offset_mm: float | None = None
    mount_yaw_deg: float | None = None
    # Append rather than shifting existing positional mount parameters.
    # Recorded builder provenance, not cryptographic camera attestation.
    robot_id: str | None = None
    head_device_id: str | None = None
    # Signed base_link +X position (mm) of camera optical center relative to the
    # chassis dock-stop origin (+ ahead of origin, - recessed behind front edge).
    mount_forward_offset_mm: float | None = None
    beacon_id: int | None = None
    expires_at: str | None = None

    def __post_init__(self):
        for name in ("fx", "fy", "cx", "cy", "tag_side_mm"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} must be a measured finite number")
            if not _finite_number(value):
                raise ValueError(f"{name} must be finite")
        if self.fx <= 0 or self.fy <= 0 or not 10 <= self.tag_side_mm <= 250:
            raise ValueError("Camera focal lengths and physical tag size are invalid")
        if self.cx < 0 or self.cy < 0:
            raise ValueError("Camera optical center must be nonnegative")
        if ((self.image_width_px is None) !=
                (self.image_height_px is None)):
            raise ValueError("Dock calibration must specify both image dimensions")
        if self.image_width_px is not None and (
            type(self.image_width_px) is not int
            or type(self.image_height_px) is not int
            or not 80 <= self.image_width_px <= 2048
            or not 80 <= self.image_height_px <= 1536
        ):
            raise ValueError("Invalid measured dock camera image resolution")
        if self.image_width_px is not None and (
            self.cx >= self.image_width_px or self.cy >= self.image_height_px
        ):
            raise ValueError("Dock optical center lies outside measured image")
        # Match calibrate_dock_camera.fit_corners: loaded measured intrinsics
        # must not bypass the fitter's resolution-relative focal envelope.
        if self.image_width_px is not None and (
            not self.image_width_px * .1 <= self.fx <= self.image_width_px * 10
            or not self.image_height_px * .1 <= self.fy <= self.image_height_px * 10
        ):
            raise ValueError("Dock camera focal lengths outside measured resolution envelope")
        if self.camera_sensor_pid is not None and self.camera_sensor_pid not in (
            "OV3660", "OV5640"
        ):
            raise ValueError("Dock camera calibration names unsupported camera PID")
        for field_name in ("robot_id", "head_device_id"):
            value = getattr(self, field_name)
            if value is not None and (
                type(value) is not str or not value.strip()
                or value.strip() != value or len(value) > 160
            ):
                raise ValueError(f"Invalid dock calibration {field_name}")
        if self.distortion_coeffs is not None:
            if (not isinstance(self.distortion_coeffs, tuple)
                    or len(self.distortion_coeffs) not in (4, 5, 8, 12, 14)
                    or any(type(v) not in (int, float) or not _finite_number(v)
                           for v in self.distortion_coeffs)):
                raise ValueError("Invalid measured camera distortion coefficients")
        if type(self.marker_id) is not int or not 0 <= self.marker_id < 587:
            raise ValueError("AprilTag 36h11 marker ID out of range")
        # A measured offset and yaw are a pair. Never silently treat the
        # missing side of a mount calibration as a perfect centerline.
        if ((self.mount_lateral_offset_mm is None)
                != (self.mount_yaw_deg is None)):
            raise ValueError("Camera mount lateral offset and yaw must both be measured")
        if self.mount_lateral_offset_mm is not None:
            if (type(self.mount_lateral_offset_mm) not in (int, float)
                    or type(self.mount_yaw_deg) not in (int, float)
                    or not _finite_number(self.mount_lateral_offset_mm)
                    or not _finite_number(self.mount_yaw_deg)
                    or not -100 <= self.mount_lateral_offset_mm <= 100
                    or not -20 <= self.mount_yaw_deg <= 20):
                raise ValueError("Camera mount offset or yaw outside measured limits")
        if self.mount_forward_offset_mm is not None:
            if (type(self.mount_forward_offset_mm) not in (int, float)
                    or not _finite_number(self.mount_forward_offset_mm)
                    or not -250 <= self.mount_forward_offset_mm <= 250):
                raise ValueError("Camera mount offset or yaw outside measured limits")
        if self.beacon_id is not None and (
            type(self.beacon_id) is not int or not 1 <= self.beacon_id <= 5
        ):
            raise ValueError("Dock calibration beacon_id out of range")
        if self.expires_at is not None:
            parse_aware_utc_datetime(
                self.expires_at, label="Dock calibration expires_at",
            )

    def opencv_parameters(
        self,
    ) -> tuple[tuple[tuple[float, float, float], ...], tuple[float, ...]]:
        """Shared pinhole matrix and distortion in OpenCV coefficient order.

        Legacy dock observations may use zero distortion; floor projection
        still requires explicitly measured coefficients before calling this.
        """
        matrix = (
            (self.fx, 0.0, self.cx),
            (0.0, self.fy, self.cy),
            (0.0, 0.0, 1.0),
        )
        coefficients = self.distortion_coeffs
        return matrix, coefficients if coefficients is not None else (0.0,) * 5

    def chassis_lateral_mm(self, pose: DockPose) -> float:
        """Transform the AprilTag camera x/z into the drive centerline.

        A pose is a camera observation, not a chassis alignment. The
        operator must first measure the lens position and yaw on the actual
        assembled frame before this geometry may steer wheels.
        """
        if self.mount_lateral_offset_mm is None or self.mount_yaw_deg is None:
            raise ValueError("Dock chassis camera mounting geometry unmeasured")
        yaw = math.radians(self.mount_yaw_deg)
        # Camera x is right-positive and z is forward; base y is left-positive.
        _, left = rotate_xy(pose.z_mm, -pose.x_mm, -yaw)
        lateral = self.mount_lateral_offset_mm - left
        # Individually finite native pose values can overflow when transformed.
        # Never pass an infinite chassis offset into a docking alignment gate.
        if not math.isfinite(lateral):
            raise ValueError("Dock chassis lateral transform is not finite")
        return lateral

    def chassis_forward_mm(self, pose: DockPose) -> float:
        """Transform AprilTag pose into chassis forward distance from stop origin."""
        if (self.mount_lateral_offset_mm is None
                or self.mount_forward_offset_mm is None
                or self.mount_yaw_deg is None):
            raise ValueError("Dock chassis camera mounting geometry unmeasured")
        yaw = math.radians(self.mount_yaw_deg)
        forward, _ = rotate_xy(pose.z_mm, -pose.x_mm, -yaw)
        chassis_z = self.mount_forward_offset_mm + forward
        if not math.isfinite(chassis_z):
            raise ValueError("Dock chassis forward transform is not finite")
        return chassis_z

    def chassis_pose(self, pose: DockPose) -> DockPose:
        """Transform both horizontal AprilTag coordinates into chassis frame."""
        lateral = self.chassis_lateral_mm(pose)
        forward = self.chassis_forward_mm(pose)
        if forward <= 0:
            raise ValueError("Dock marker forward distance is not positive from stop origin")
        return DockPose(
            lateral, pose.y_mm, forward,
            pose.reprojection_error_px, pose.captured_at,
        )


@dataclass(frozen=True)
class DockPose:
    """Camera-relative tag location, not a robot position measurement."""

    x_mm: float
    y_mm: float
    z_mm: float
    reprojection_error_px: float
    captured_at: float

    def __post_init__(self):
        for value in (self.x_mm, self.y_mm, self.z_mm,
                      self.reprojection_error_px, self.captured_at):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("Dock pose contains nonnumeric values")
            if not _finite_number(value):
                raise ValueError("Dock pose must be finite")
        if self.z_mm <= 0 or self.reprojection_error_px < 0:
            raise ValueError("Dock pose must be physically meaningful")


class DockFrameRejected(ValueError):
    """An unusable camera image, not a failure of the detector worker."""


def _evaluate_pnp_candidate(
    cv2,
    np,
    object_points,
    image_points,
    intrinsics,
    distortion,
    rvec,
    tvec,
    corner_error_budget_px: float,
    captured_at: float,
) -> tuple[str, DockPose | None]:
    """Validate one planar PnP candidate against residual and physical ray bounds."""
    try:
        projected, _ = cv2.projectPoints(
            object_points, rvec, tvec, intrinsics, distortion,
        )
        normal = cv2.Rodrigues(rvec)[0][:, 2]
        projected = np.asarray(projected, dtype=np.float64).reshape(4, 2)
        translation = np.asarray(tvec, dtype=np.float64).reshape(3)
    except (cv2.error, ValueError, TypeError, IndexError, OverflowError):
        return "geometry_fail", None
    # A pooled RMS can hide one bad corner (5 px / sqrt(4) = 2.5 px).
    # Every corner must satisfy the budget; retain RMS in the pose receipt.
    residual = projected - image_points
    corner_errors = np.hypot(residual[:, 0], residual[:, 1])
    if (not np.isfinite(corner_errors).all()
            or np.any(corner_errors > corner_error_budget_px)):
        return "residual_fail", None
    error = float(np.sqrt(np.mean(corner_errors ** 2)))
    # The physical printed face must point toward the camera. A good
    # reprojection is not permission to relax the existing angle gate.
    if (normal.shape != (3,) or not np.isfinite(normal).all()
            or normal[2] > -math.cos(math.radians(45))):
        return "geometry_fail", None
    x_mm, y_mm, z_mm = [float(v) for v in translation]
    if (not all(_finite_number(v) for v in (x_mm, y_mm, z_mm))
            or not 30 <= z_mm <= 2000):
        return "geometry_fail", None
    # Optical-axis tilt alone misses grazing views of off-center tags.
    # Compare the printed-face normal with the actual ray to the lens.
    incidence = -float(normal @ (translation / math.hypot(x_mm, y_mm, z_mm)))
    if not math.isfinite(incidence) or incidence < math.cos(math.radians(45)):
        return "geometry_fail", None
    return "accepted", DockPose(x_mm, y_mm, z_mm, error, captured_at)


def _select_unambiguous_pose(
    accepted: list[DockPose],
    calibration: DockCameraCalibration,
    *,
    captured_at: float,
    target_distance_mm: float | None = None,
    lateral_tolerance_mm: float = 15.0,
) -> DockPose | None:
    """Return a pose only when plausible planar candidates agree across bounds."""
    if not accepted:
        return None
    if len(accepted) == 1:
        return accepted[0]
    transformed: list[DockPose] = []
    for candidate in accepted:
        try:
            if calibration.mount_lateral_offset_mm is not None:
                if calibration.mount_forward_offset_mm is not None:
                    transformed.append(calibration.chassis_pose(candidate))
                else:
                    transformed.append(DockPose(
                        calibration.chassis_lateral_mm(candidate),
                        candidate.y_mm, candidate.z_mm,
                        candidate.reprojection_error_px, candidate.captured_at,
                    ))
            else:
                transformed.append(candidate)
        except ValueError:
            return None
    if target_distance_mm is not None:
        phases = {
            assess_dock(
                pose, now=captured_at, target_distance_mm=target_distance_mm,
                lateral_tolerance_mm=lateral_tolerance_mm,
            ).phase
            for pose in transformed
        }
        if len(phases) > 1:
            return None
    else:
        xs = [pose.x_mm for pose in transformed]
        zs = [pose.z_mm for pose in transformed]
        sides = {abs(x) > lateral_tolerance_mm for x in xs}
        if len(sides) > 1 or (max(xs) - min(xs) > 5.0) or (max(zs) - min(zs) > 5.0):
            return None
    return min(accepted, key=lambda pose: pose.reprojection_error_px)


def detect_apriltag(
    jpeg: bytes,
    calibration: DockCameraCalibration,
    *,
    captured_at: float,
    max_reprojection_error_px: float = 3.0,
    target_distance_mm: float | None = None,
    lateral_tolerance_mm: float = 15.0,
) -> DockPose | None:
    """Use OpenCV AprilTag 36h11 + square PnP, never a guessed distance.

    Requires explicit calibration from the actual XIAO Sense camera. No
    detector is loaded for any other command or on startup. Returns None if a
    valid marker pose is unavailable or untrusted. The original image is not
    written to disk and no motors are touched.
    """
    if (not isinstance(jpeg, bytes) or not 0 < len(jpeg) <= 512000
            or any(type(v) not in (int, float) or not _finite_number(v)
                   for v in (captured_at, max_reprojection_error_px))
            or not 0 < max_reprojection_error_px <= 10):
        raise ValueError("Invalid bounded camera frame or timing")
    # imdecode accepts other image formats and allocates the decoded raster.
    # Reuse the camera header gate before invoking the native decoder.
    try:
        # Dock AprilTag decodes encoded sensor pixels via IMREAD_IGNORE_ORIENTATION.
        encoded_size = check_camera_jpeg(
            jpeg, max_bytes=512000, allow_noncanonical_exif=True,
        )
    except (OSError, ValueError):
        encoded_size = None
    # An expired calibration is not a recoverable frame rejection.
    if calibration.expires_at is not None:
        expires_dt = parse_aware_utc_datetime(
            calibration.expires_at, label="Dock calibration expires_at",
        )
        if datetime.now(UTC) >= expires_dt:
            raise ValueError("Dock calibration expired; re-calibrate before use")
    if encoded_size is None:
        raise DockFrameRejected("Invalid JPEG frame")
    if (calibration.image_width_px is not None
            and encoded_size != (calibration.image_width_px, calibration.image_height_px)):
        raise DockFrameRejected("Dock JPEG resolution differs from measured intrinsics")
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise RuntimeError("Install the existing vision extra for OpenCV AprilTag") from exc
    try:
        # Intrinsics describe the encoded sensor coordinates, not EXIF display
        # orientation. A 180-degree rotation even preserves image dimensions.
        frame = cv2.imdecode(
            np.frombuffer(jpeg, dtype=np.uint8),
            cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION,
        )
    except cv2.error:
        return None  # A native decoder failure is not a trusted dock observation
    if frame is None:
        raise DockFrameRejected("Invalid JPEG frame")
    if (not isinstance(frame, np.ndarray)
            or frame.ndim != 2 or frame.dtype != np.uint8 or frame.size == 0
            or frame.shape[0] < 1 or frame.shape[1] < 1):
        raise ValueError("Invalid JPEG frame")
    # OpenCV intrinsics and distortion belong to one exact capture mode.
    # Camera mode changes invalidate pose geometry, not just image quality.
    if (frame.shape[1], frame.shape[0]) != encoded_size:
        raise ValueError("Dock JPEG resolution differs from encoded image")
    try:
        dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
        detector = cv2.aruco.ArucoDetector(dictionary)
        corners, ids, _rejected = detector.detectMarkers(frame)
    except (cv2.error, TypeError, ValueError):
        return None  # Malformed native detector result is not a dock observation
    if ids is None:
        return None
    # A native detector may return IDs alongside missing or malformed corners.
    # Validate the container before calling len() or indexing a marker.
    if not isinstance(corners, (list, tuple)):
        return None
    # Native detector IDs must be a one-column integer array matching corners.
    # Never truncate floats, accept booleans, or index with a corrupt ID list.
    if (not isinstance(ids, np.ndarray) or ids.ndim != 2
            or ids.shape != (len(corners), 1)
            or ids.dtype.kind not in ("i", "u")):
        return None
    candidates = [i for i, marker in enumerate(ids[:, 0])
                  if marker == calibration.marker_id]
    if len(candidates) != 1:
        return None
    # A detector can return corrupt or off-frame corners. Never feed them to
    # native PnP or treat the resulting pose as an approach observation.
    # Native detectors may return a corrupt corner count or nonnumeric shape.
    # Reject it before reshape or solvePnP; neither is a motion authority.
    try:
        raw_points = np.asarray(corners[candidates[0]])
        # Reject coercible non-real detector data before converting to float64.
        # Numeric strings, object arrays and complex values are not pixel coordinates.
        if raw_points.dtype.kind not in ("i", "u", "f"):
            return None
        raw_points = raw_points.astype(np.float64, copy=False)
    except (IndexError, TypeError, ValueError, OverflowError):
        return None
    if raw_points.size != 8 or raw_points.shape not in ((1, 4, 2), (4, 2)):
        return None
    image_points = raw_points.reshape(4, 2)
    # Independently enforce OpenCV's default minDistanceToBorder (3 px).
    # https://docs.opencv.org/4.x/d1/dcd/structcv_1_1aruco_1_1DetectorParameters.html
    border_px = 3
    if (not np.isfinite(image_points).all()
            or np.any(image_points[:, 0] < border_px)
            or np.any(image_points[:, 0] > frame.shape[1] - 1 - border_px)
            or np.any(image_points[:, 1] < border_px)
            or np.any(image_points[:, 1] > frame.shape[0] - 1 - border_px)):
        return None
    # 36h11 has six data cells and one border cell on each side. A projected
    # edge shorter than eight pixels is below one pixel per cell on average.
    # This is a conservative raster heuristic, not calibrated pose covariance.
    edges = np.roll(image_points, -1, axis=0) - image_points
    shortest_edge_px = float(np.min(np.hypot(edges[:, 0], edges[:, 1])))
    marker_cells = 8
    if shortest_edge_px < marker_cells:
        return None
    corner_error_budget_px = min(max_reprojection_error_px, shortest_edge_px / marker_cells)
    x, y = image_points[:, 0], image_points[:, 1]
    signed_twice_area = np.sum(x * np.roll(y, -1) - y * np.roll(x, -1))
    if not np.isfinite(signed_twice_area) or abs(signed_twice_area) < 32.0:
        return None
    # Area alone does not reject asymmetric bowties or concave quads.
    # ArucoDetector returns clockwise corners in image coordinates (y down).
    turns = (edges[:, 0] * np.roll(edges[:, 1], -1)
             - edges[:, 1] * np.roll(edges[:, 0], -1))
    if (not np.isfinite(turns).all()
            or not np.all(turns > 0)):
        return None
    side = calibration.tag_side_mm / 2
    object_points = np.array([
        [-side, side, 0], [side, side, 0],
        [side, -side, 0], [-side, -side, 0],
    ], dtype=np.float64)
    matrix, coefficients = calibration.opencv_parameters()
    intrinsics = np.array(matrix, dtype=np.float64)
    distortion = np.asarray(coefficients, dtype=np.float64).reshape(-1, 1)
    # Evaluate both planar IPPE_SQUARE solutions before accepting a pose.
    # Only retry once with iterative PnP when every IPPE candidate fails
    # corner reprojection (OpenCV #30402); reliable but ambiguous or
    # out-of-envelope planar poses must hold rather than fall back.
    try:
        count, rvecs, tvecs, _reproj = cv2.solvePnPGeneric(
            object_points, image_points, intrinsics, distortion,
            flags=cv2.SOLVEPNP_IPPE_SQUARE,
        )
    except (cv2.error, ValueError, TypeError, IndexError, OverflowError):
        return None
    if (type(count) is not int or count <= 0
            or not isinstance(rvecs, (list, tuple))
            or not isinstance(tvecs, (list, tuple))
            or len(rvecs) < count or len(tvecs) < count):
        return None
    accepted: list[DockPose] = []
    saw_geometry_fail = False
    for rvec, tvec in zip(rvecs[:count], tvecs[:count], strict=True):
        verdict, pose = _evaluate_pnp_candidate(
            cv2, np, object_points, image_points, intrinsics, distortion,
            rvec, tvec, corner_error_budget_px, captured_at,
        )
        if verdict == "accepted" and pose is not None:
            accepted.append(pose)
        elif verdict == "geometry_fail":
            saw_geometry_fail = True
    if accepted:
        return _select_unambiguous_pose(
            accepted, calibration, captured_at=captured_at,
            target_distance_mm=target_distance_mm,
            lateral_tolerance_mm=lateral_tolerance_mm,
        )
    if saw_geometry_fail:
        return None
    try:
        success, rvec, tvec = cv2.solvePnP(
            object_points, image_points, intrinsics, distortion,
            flags=cv2.SOLVEPNP_ITERATIVE,
        )
        if not success:
            return None
    except (cv2.error, ValueError, TypeError, IndexError, OverflowError):
        return None
    verdict, pose = _evaluate_pnp_candidate(
        cv2, np, object_points, image_points, intrinsics, distortion,
        rvec, tvec, corner_error_budget_px, captured_at,
    )
    return pose if verdict == "accepted" else None


@dataclass(frozen=True)
class DockAssessment:
    """An operator-readable analysis, explicitly NOT a drive command."""

    phase: str
    reason: str
    motor_authorized: bool = False
    charging_authorized: bool = False


def assess_dock(
    pose: DockPose | None, *,
    now: float,
    target_distance_mm: float,
    max_age_seconds: float = DOCK_OBSERVATION_MAX_AGE_S,
    lateral_tolerance_mm: float = 15.0,
) -> DockAssessment:
    """Plan only; never infer docking contact from an AprilTag image.

    Distance to final contacts, clearance, bumper transition and real charger
    sensing all require their own qualified gates. Even a good pose can only
    recommend an alignment phase, not issue a WROOM motor permit.
    """
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not _finite_number(v) for v in
           (now, target_distance_mm, max_age_seconds, lateral_tolerance_mm)):
        raise ValueError("Invalid dock assessment parameters")
    if not 50 <= target_distance_mm <= 500 or not 0 < max_age_seconds <= 1:
        raise ValueError("Dock approach calibration outside bounds")
    if not 2 <= lateral_tolerance_mm <= 100:
        raise ValueError("Dock lateral tolerance outside bounds")
    if pose is None:
        return DockAssessment(
            "hold", "No identified, calibrated target; IR-only/dead-reckoning fallback unqualified"
        )
    age = now - pose.captured_at
    if not dock_age_is_fresh(age, max_age_seconds):
        return DockAssessment("hold", "Marker observation stale or from the future")
    if pose.reprojection_error_px > 3:
        return DockAssessment("hold", "Marker geometry untrusted")
    if pose.z_mm <= target_distance_mm:
        return DockAssessment("hold", "Approach limit reached; physical contacts unverified")
    if abs(pose.x_mm) > lateral_tolerance_mm:
        return DockAssessment(
            "align", "Marker offset requires separately qualified swept turn"
        )
    return DockAssessment(
        "approach", "Marker centered; require full floor and bumper guard"
    )
