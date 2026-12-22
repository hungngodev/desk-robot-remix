"""Behavioral tests for stationary capture brackets, Sense clock mapping, and range ingestion."""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace

import pytest
from desk_robot.object_detector import DetectorFrame
from desk_robot.object_targets import ObjectEvidence
from desk_robot.route_planner import SafetyEnvelope
from desk_robot.spatial_bracket import BracketError
from desk_robot.spatial_capture import (
    VerifiedStationaryCapture,
    bracket_matches_frame,
    capture_stationary_frame,
    ingest_live_range_frame,
    map_sense_timestamp_us,
)
from desk_robot.spatial_frames import PlanarTransform
from desk_robot.spatial_grid import CELL_MM
from desk_robot.spatial_pose import PoseFence
from desk_robot.spatial_runtime import SpatialRuntime
from desk_robot.vision import Detection
from PIL import Image


def _jpeg_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (32, 32), (180, 120, 60)).save(buf, format="JPEG")
    return buf.getvalue()


def _hardware_runtime(tmp_path) -> SpatialRuntime:
    settings = SimpleNamespace(
        mode="hardware",
        robots=[SimpleNamespace(id="robot-01")],
        voice_vision_tools_enabled=True,
        voice_memory_tools_enabled=True,
        camera_consent_generation=1,
    )
    runtime = SpatialRuntime(settings, None)
    runtime.bind_qualified_grid(
        "robot-01",
        anchor_id="tag-1",
        map_to_odom=PlanarTransform("map", "odom", 0.0, 0.0, 0.0),
        body_boot=9,
        origin_id="3",
        calibration_id="cal-1",
        camera_boot=12,
        width=40,
        height=40,
        envelope=SafetyEnvelope(3, 2, 2, 15, True),
        anchored=True,
    )
    return runtime


def _pose_packet(
    seq: int,
    *,
    body_boot: int = 9,
    origin: int = 3,
    head_boot: int = 12,
    x_mm: int = 100,
    y_mm: int = 100,
    yaw_mrad: int = 0,
    sample_us: int | None = None,
) -> dict:
    return {
        "robot_id": "robot-01",
        "v": 2,
        "heading_quality": "valid",
        "xy_quality": "valid",
        "body_boot": body_boot,
        "origin": origin,
        "seq": seq,
        "sample_us": (1_000_000 if seq == 1 else 1_140_000) if sample_us is None else sample_us,
        "x_mm": x_mm,
        "y_mm": y_mm,
        "yaw_mrad": yaw_mrad,
        "quality": "valid",
        "head_boot": head_boot,
    }


def _make_verified_capture(
    runtime: SpatialRuntime,
    *,
    base_s: float = 10.0,
    session_id: str = "operator-session",
    turn_id: str = "operator-turn",
) -> VerifiedStationaryCapture:
    st = runtime.state("robot-01")
    origin = int(st.origin_id)
    fence = PoseFence("robot-01")
    before = fence.observe(
        _pose_packet(
            1, body_boot=st.body_boot, origin=origin, head_boot=st.camera_boot,
            sample_us=1_000_000,
        ),
        received_at=base_s,
        request_started_at=base_s - 0.02,
    )
    after = fence.observe(
        _pose_packet(
            2, body_boot=st.body_boot, origin=origin, head_boot=st.camera_boot,
            sample_us=1_140_000,
        ),
        received_at=base_s + 0.14,
        request_started_at=base_s + 0.12,
    )
    captured_us = round((base_s + 0.04) * 1_000_000)
    frame = DetectorFrame(
        robot_id="robot-01",
        session_id=session_id,
        turn_id=turn_id,
        origin_id=st.origin_id,
        epoch=st.epoch,
        anchor_id=st.anchor_id,
        calibration_id=st.calibration_id,
        camera_boot=st.camera_boot,
        host_boot_id=runtime.host_boot_id,
        camera_grant=runtime.settings.camera_consent_generation,
        frame_seq=5,
        captured_us=captured_us,
        received_us=captured_us + 20_000,
        seen_at_wall_s=1_800_000_000,
        jpeg=_jpeg_bytes(),
    )
    return capture_stationary_frame(
        frame=frame,
        fence=fence,
        before=before,
        after=after,
        previous_camera=(st.camera_boot, 4, 1_000),
        camera=(st.camera_boot, 5, 2_000),
        camera_received_at=base_s + 0.06,
        stream_generation_before=1,
        stream_generation_after=1,
        motion_epoch_before=1,
        motion_epoch_after=1,
        disarmed_before=True,
        disarmed_after=True,
        now=base_s + 0.15,
        max_optical_lag_s=0.04,
        max_body_lag_s=0.05,
    )


def test_map_sense_timestamp_us_bounds_and_errors():
    estimate = map_sense_timestamp_us(
        500_000,
        host_sent_us=10_000_000,
        host_received_us=10_010_000,
        sense_reply_us=510_000,
    )
    assert estimate.rtt_us == 10_000
    assert estimate.uncertainty_us == 5_000
    assert estimate.host_capture_us == 9_995_000

    with pytest.raises(ValueError, match="round-trip"):
        map_sense_timestamp_us(
            500_000,
            host_sent_us=10_000_000,
            host_received_us=10_100_000,
            sense_reply_us=510_000,
            max_rtt_us=20_000,
        )
    with pytest.raises(ValueError, match="Non-monotonic"):
        map_sense_timestamp_us(
            600_000,
            host_sent_us=10_000_000,
            host_received_us=10_010_000,
            sense_reply_us=510_000,
        )


def test_capture_stationary_frame_rejects_motion_and_frame_mismatch(tmp_path):
    rt = _hardware_runtime(tmp_path)
    st = rt.state("robot-01")
    before = st.pose_fence.observe(_pose_packet(1, x_mm=100), 10.0, request_started_at=9.98)
    moved_after = st.pose_fence.observe(_pose_packet(2, x_mm=105), 10.14, request_started_at=10.12)
    dummy = DetectorFrame(
        "robot-01", "s", "t", st.origin_id, st.epoch, st.anchor_id,
        st.calibration_id, 12, rt.host_boot_id, 1, 5,
        10_040_000, 10_060_000, 1_800_000_000, _jpeg_bytes(),
    )
    with pytest.raises(BracketError, match="changed odometry"):
        capture_stationary_frame(
            frame=dummy,
            fence=st.pose_fence,
            before=before,
            after=moved_after,
            previous_camera=(12, 4, 1_000),
            camera=(12, 5, 2_000),
            camera_received_at=10.06,
            stream_generation_before=1,
            stream_generation_after=1,
            motion_epoch_before=1,
            motion_epoch_after=1,
            disarmed_before=True,
            disarmed_after=True,
            now=10.15,
            max_optical_lag_s=0.04,
            max_body_lag_s=0.05,
        )

    valid = _make_verified_capture(_hardware_runtime(tmp_path))
    assert bracket_matches_frame(valid.bracket, valid.frame) is None
    assert (
        bracket_matches_frame(valid.bracket, replace(valid.frame, frame_seq=99))
        == "camera_stationarity_unproven"
    )


async def test_hardware_runtime_accepts_verified_bracket_and_rejects_unproven(
    tmp_path, monkeypatch,
):
    rt = _hardware_runtime(tmp_path)
    capture = _make_verified_capture(rt)
    clock_us = capture.frame.received_us + 10_000
    monkeypatch.setattr(rt, "now_us", lambda: clock_us)

    class StubVision:
        async def detect(self, _jpeg, label):
            return [Detection(label=label, confidence=0.92, box=(4.0, 4.0, 24.0, 24.0))]

    unproven = await rt.confirm_target_frame(
        StubVision(), capture.frame, label="key", model_qualified=True,
        safety_clear=lambda: True, request_is_current=lambda: True,
    )
    assert unproven.status == "rejected"
    assert unproven.reason == "camera_stationarity_unproven"

    proven = await rt.confirm_target_frame(
        StubVision(), capture.frame, label="key", model_qualified=True,
        safety_clear=lambda: True, request_is_current=lambda: True,
        stationary_bracket=capture.bracket,
    )
    assert proven.status == "camera_seen"
    assert proven.evidence is not None
    assert rt.record_object_sighting("robot-01", proven.evidence) is False
    assert rt.record_object_sighting(
        "robot-01", proven.evidence, stationary_bracket=capture.bracket,
    ) is True
    assert rt.state("robot-01").observations == [proven.evidence]


def test_ingest_live_range_frame_updates_cells_and_fails_closed(tmp_path):
    rt = _hardware_runtime(tmp_path)
    st = rt.state("robot-01")
    fence = PoseFence("robot-01")
    st.pose_fence = fence
    fence.observe(
        _pose_packet(1, x_mm=200, y_mm=200, yaw_mrad=0, sample_us=920_000), received_at=9.92,
    )
    pose = fence.observe(
        _pose_packet(2, x_mm=200, y_mm=200, yaw_mrad=0, sample_us=1_000_000), received_at=10.0,
    )
    body_status = {
        "robot_id": "robot-01",
        "ranges": {"mm": [50, 50, 50, 50, 200], "age_ms": [5, 5, 5, 5, 10], "valid_mask": 31},
        "side_ranges": {"mm": [160, 180, 140], "age_ms": [8, 8, 8], "valid_mask": 7},
    }
    assert ingest_live_range_frame(
        rt, robot_id="robot-01", body_status=body_status, body_boot=9,
        sequence=1, sample_us=1_000_000, received_us=10_050_000,
        pose_receipt=pose, geometry_qualified=False,
    ) == ()

    batches = ingest_live_range_frame(
        rt, robot_id="robot-01", body_status=body_status, body_boot=9,
        sequence=1, sample_us=1_000_000, received_us=10_050_000,
        pose_receipt=pose, geometry_qualified=True,
    )
    assert [b.lane for b in batches] == [4, 5, 6, 7]
    assert st.grid is not None
    # Forward 200 mm -> (400, 200); left -> (200, 360); right -> (200, 20); rear -> (60, 200).
    for cx, cy in (
        (400 // CELL_MM, 200 // CELL_MM),
        (200 // CELL_MM, (200 + 160) // CELL_MM),
        (200 // CELL_MM, (200 - 180) // CELL_MM),
        ((200 - 140) // CELL_MM, 200 // CELL_MM),
    ):
        assert st.grid.log_odds(cx, cy) == pytest.approx(1.2)

    stale_status = {
        "robot_id": "robot-01",
        "ranges": {"mm": [50, 50, 50, 50, 200], "age_ms": [5, 5, 5, 5, 400], "valid_mask": 31},
        "side_ranges": {"mm": [160, 180, 140], "age_ms": [8, 8, 8], "valid_mask": 0},
    }
    assert ingest_live_range_frame(
        rt, robot_id="robot-01", body_status=stale_status, body_boot=9,
        sequence=2, sample_us=1_020_000, received_us=10_070_000,
        pose_receipt=pose, geometry_qualified=True,
    ) == ()


def test_hardware_navigate_records_verified_stationary_capture_evidence(
    settings, tmp_path,
):
    import asyncio
    import time

    from desk_robot.spatial_frames import PlanarTransform
    from test_spatial_runtime_integration import _HardwarePoseHead, _setup_hardware_pose_runtime

    async def _run():
        head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=0)
        rt = await _setup_hardware_pose_runtime(
            settings, tmp_path, head, PlanarTransform("map", "odom", 0.0, 0.0, 0.0),
        )
        settings.voice_memory_tools_enabled = True
        settings.voice_vision_tools_enabled = True
        settings.robots[0].object_detector_qualified = True

        class StubVision:
            async def detect(self, _jpeg, label):
                return [Detection(label=label, confidence=0.95, box=(4.0, 4.0, 24.0, 24.0))]

        rt.coordinator.vision = StubVision()
        try:
            await rt.coordinator.operator_arm("robot-01")
            job_no_capture = rt.coordinator.navigate(
                "robot-01", start=(2, 2), heading=0, goal=(2, 2), label="key",
            )
            await rt.coordinator.tasks[job_no_capture.id]
            assert job_no_capture.result["reason"] == "camera_capture_clock_unmapped"

            async def _provide_capture(
                robot_id: str, session_id: str, turn_id: str,
            ) -> VerifiedStationaryCapture:
                assert robot_id == "robot-01"
                base_s = time.monotonic()
                await asyncio.sleep(0.07)
                return _make_verified_capture(
                    rt.spatial, base_s=base_s,
                    session_id=session_id, turn_id=turn_id,
                )

            rt.coordinator.stationary_capture = _provide_capture
            await rt.coordinator.operator_arm("robot-01")
            job = rt.coordinator.navigate(
                "robot-01", start=(2, 2), heading=0, goal=(2, 2), label="key",
            )
            await rt.coordinator.tasks[job.id]
            assert job.state == "succeeded", job.error
            assert job.result["status"] == "target_seen_unverified_location"
            assert job.result["reason"] == "metric_target_location_unverified"
            assert any(
                ev.label == "key" and ev.source == "camera_seen"
                for ev in rt.spatial.state("robot-01").observations
            )

            async def _unproven_capture(_robot_id: str, _s: str, _t: str) -> None:
                return None

            rt.coordinator.stationary_capture = _unproven_capture
            await rt.coordinator.operator_arm("robot-01")
            job_unproven = rt.coordinator.navigate(
                "robot-01", start=(2, 2), heading=0, goal=(2, 2), label="key",
            )
            await rt.coordinator.tasks[job_unproven.id]
            assert job_unproven.result["reason"] == "camera_stationarity_unproven"
        finally:
            await rt.close()

    asyncio.run(_run())


def test_verified_sighting_helper_is_reexported():
    assert ObjectEvidence is not None
