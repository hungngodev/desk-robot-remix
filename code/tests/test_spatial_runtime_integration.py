"""Guide 90 end-to-end cross-layer integration replays for spatial navigation and recall."""

from __future__ import annotations

import asyncio
import math
import time
from io import BytesIO

import pytest
from desk_robot.api import create_app
from desk_robot.controller import OperationError
from desk_robot.memory import CameraProvenance
from desk_robot.object_search import SearchViewpoint
from desk_robot.object_targets import ObjectEvidence
from desk_robot.route_planner import SafetyEnvelope
from desk_robot.spatial_grid import RangeCellBatch
from desk_robot.spatial_memory import SpatialEvidence
from desk_robot.spatial_pose import PoseError
from desk_robot.vision import Detection
from fastapi.testclient import TestClient
from PIL import Image


def _valid_jpeg() -> bytes:
    output = BytesIO()
    Image.new("RGB", (640, 480)).save(output, format="JPEG")
    return output.getvalue()


class SpatialHead:
    """Fake WROOM + Sense head providing bounded pose ticks, range status, and JPEG frames."""

    def __init__(self, robot_id: str):
        self.robot_id = robot_id
        self.monotonic = time.monotonic
        self.commands: list[str] = []
        self.armed = False
        self.pose_seq = 0
        self._last_sample_us = 0
        self.body_boot = 7
        self.origin = 11
        self.head_boot = 21
        self.x_mm = 0
        self.y_mm = 0
        self.yaw_mrad = 0
        self.replay_pose = False
        self.safety_fault = "none"
        self.safety_ready = True
        self.front_mm = 700
        self.frame_seq = 0

    async def status(self):
        return {
            "robot_id": self.robot_id,
            "backend": "stepper_28byj48",
            "armed": self.armed,
            "watchdog_ms": 500,
            "safety": {
                "required": True,
                "ready": self.safety_ready,
                "fault": self.safety_fault,
            },
            "ranges": {
                "present_mask": 31,
                "valid_mask": 31,
                "mm": [50, 50, 50, 50, self.front_mm],
                "age_ms": [5, 5, 5, 5, 5],
            },
            "imu": {
                "family": 1,
                "boot_id": self.body_boot,
                "valid": True,
                "age_ms": 10,
                "acc": [0, 0, 16384],
                "gyro": [0, 0, 0],
            },
            "touch": {"active": False},
        }

    async def pose_status(self):
        if not self.replay_pose:
            self.pose_seq += 1
            self._last_sample_us = max(
                self._last_sample_us + 1, int(self.monotonic() * 1_000_000),
            )
        return {
            "robot_id": self.robot_id,
            "v": 2, "heading_quality": "valid", "xy_quality": "valid",
            "quality": "valid",
            "body_boot": self.body_boot,
            "origin": self.origin,
            "head_boot": self.head_boot,
            "seq": self.pose_seq,
            "sample_us": self._last_sample_us,
            "x_mm": self.x_mm,
            "y_mm": self.y_mm,
            "yaw_mrad": self.yaw_mrad,
        }

    async def snapshot(self):
        self.frame_seq += 1
        return _valid_jpeg()

    async def command(self, cmd: str):
        from desk_robot.command_framing import expected_ack

        self.commands.append(cmd)
        if cmd == "arm":
            self.armed = True
        elif cmd == "halt":
            self.armed = False
        elif cmd == "drive 20 20 100":
            self.x_mm += 20
        return {"ok": True, "robot_id": self.robot_id, "reply": expected_ack(cmd)}


def _seed_safe_grid(
    spatial,
    robot_id: str,
    head: SpatialHead,
    *,
    width: int = 8,
    height: int = 8,
    map_to_odom=None,
    first_receipt_us: int | None = None,
) -> int:
    env = SafetyEnvelope(
        footprint_radius_mm=3,
        localization_error_mm=2,
        stopping_margin_mm=2,
        swept_turn_radius_mm=15,
        geometry_qualified=True,
    )
    spatial.bind_qualified_grid(
        robot_id,
        body_boot=head.body_boot,
        origin_id=str(head.origin),
        anchor_id="tag-1",
        calibration_id="cal-1",
        camera_boot=head.head_boot,
        width=width,
        height=height,
        envelope=env,
        ttl_us=5_000_000,
        anchored=True,
        map_to_odom=map_to_odom,
    )
    cells = tuple((x, y) for y in range(height) for x in range(width))
    now_us = spatial.now_us()
    # A replacement grid keeps the same body clock even if the pose reader was held.
    sample_us = 100_000 if first_receipt_us is None else 100_000 + now_us - first_receipt_us
    spatial.record_range_batch(
        robot_id,
        RangeCellBatch(
            robot_id=robot_id,
            body_boot=head.body_boot,
            origin_id=str(head.origin),
            epoch=spatial.state(robot_id).epoch,
            calibration_id="cal-1",
            kind="floor_supported",
            lane=0,
            sequence=1,
            sample_us=sample_us,
            received_us=now_us,
            geometry_qualified=True,
            cells=cells,
        ),
        now_us=now_us,
    )
    spatial.record_range_batch(
        robot_id,
        RangeCellBatch(
            robot_id=robot_id,
            body_boot=head.body_boot,
            origin_id=str(head.origin),
            epoch=spatial.state(robot_id).epoch,
            calibration_id="cal-1",
            kind="obstacle_clear",
            lane=4,
            sequence=1,
            sample_us=sample_us,
            received_us=now_us,
            geometry_qualified=True,
            cells=cells,
        ),
        now_us=now_us,
    )
    return now_us


@pytest.mark.parametrize("elapsed,advance", [(250_000, False), (250_001, False), (250_001, True)])
async def test_same_boot_grid_clock(settings, monkeypatch, elapsed, advance):
    from desk_robot.runtime import Runtime
    from desk_robot.spatial_grid import GridEvidenceError

    rt = Runtime(settings)
    try:
        head = SpatialHead("robot-01")
        clock = rt.spatial.now_us()
        monkeypatch.setattr(rt.spatial, "now_us", lambda: clock)
        first = _seed_safe_grid(rt.spatial, head.robot_id, head)
        clock += elapsed
        if not advance and elapsed > 250_000:
            with pytest.raises(GridEvidenceError, match="ToF source clock diverged"):
                _seed_safe_grid(rt.spatial, head.robot_id, head)
            assert not rt.spatial.state(head.robot_id).grid.anchored
        else:
            _seed_safe_grid(
                rt.spatial, head.robot_id, head, first_receipt_us=first if advance else None,
            )
            assert rt.spatial.state(head.robot_id).grid.anchored
    finally:
        await rt.close()


def test_spatial_endpoints_and_navigation_fail_closed_by_default(settings, tokens, tmp_path):
    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    app = create_app(settings)
    op = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    tool = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}

    with TestClient(app) as client:
        grid = client.get("/v1/robots/robot-01/spatial/grid", headers=tool).json()
        assert grid["initialized"] is False
        assert grid["navigation_authorized"] is False
        assert grid["motor_authorized"] is False

        mem = client.get(
            "/v1/robots/robot-01/spatial/memory",
            params={"object_key": "key"},
            headers=tool,
        ).json()
        assert mem["status"] == "unknown"
        assert mem["navigation_authorized"] is False

        # Enable motion without anchored grid -> refused BEFORE permit consumption.
        assert client.post("/v1/robots/robot-01/enable", headers=op).status_code == 200
        assert "robot-01" in app.state.runtime.coordinator.permits
        denied = client.post(
            "/v1/robots/robot-01/navigate",
            headers=op,
            json={"goal": [2, 2], "start": [2, 2]},
        )
        assert denied.status_code == 409
        assert "robot-01" in app.state.runtime.coordinator.permits

        # Tool token cannot POST /navigate.
        assert (
            client.post(
                "/v1/robots/robot-01/navigate",
                headers=tool,
                json={"goal": [2, 2], "start": [2, 2]},
            ).status_code
            == 403
        )

        # In hardware mode, memory recall endpoint respects voice_memory_tools_enabled.
        settings.mode = "hardware"
        settings.voice_memory_tools_enabled = False
        assert (
            client.get(
                "/v1/robots/robot-01/spatial/memory",
                params={"object_key": "key"},
                headers=tool,
            ).status_code
            == 403
        )


@pytest.mark.parametrize("observation", ["seen", "missing", "camera_failed", "expired"])
def test_api_spatial_search_navigate_and_target_confirmation(
    settings, tokens, tmp_path, monkeypatch, observation,
):
    """End-to-end API navigate uses SearchViewpoint -> plan_route -> live head steps -> detector verification."""
    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"

    app = create_app(settings)
    op = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    tool = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}

    class FakeKeyVision:
        def __init__(self, detected: bool):
            self.detected = detected

        async def detect(self, _jpeg: bytes, target: str):
            if not self.detected:
                return []
            return [Detection(label=target, confidence=0.95, box=(100.0, 100.0, 220.0, 220.0))]

    with TestClient(app) as client:
        rt = app.state.runtime
        robot = settings.robots[0]
        robot.dock_turn_sign = 1
        robot.dock_forward_sign = 1
        head = SpatialHead("robot-01")
        rt.coordinator.heads["robot-01"] = head
        rt.pet.heads["robot-01"] = head
        rt.coordinator.vision = FakeKeyVision(observation in {"seen", "expired"})
        original_snapshot = head.snapshot
        original_confirm = rt.spatial.confirm_target_frame
        if observation == "expired":
            orig_now_us = rt.spatial.now_us
            clock_offset_us = [0]
            monkeypatch.setattr(
                rt.spatial, "now_us", lambda: orig_now_us() + clock_offset_us[0],
            )

            async def delayed_confirm(*args, **kwargs):
                receipt = await original_confirm(*args, **kwargs)
                clock_offset_us[0] += 300_000
                return receipt

            monkeypatch.setattr(rt.spatial, "confirm_target_frame", delayed_confirm)
        if observation == "camera_failed":
            async def unavailable_snapshot():
                raise TimeoutError("Injected camera interruption")

            head.snapshot = unavailable_snapshot
        rt.coordinator.set_voice_state(monitor_enforced=False, monitor_ready=True)

        _seed_safe_grid(rt.spatial, "robot-01", head)
        st = rt.spatial.state("robot-01")
        # Record a durable eyewitness memory + spatial sighting so last_seen works.
        now_wall = time.time()
        assert rt.memory.remember(
            "robot-01",
            "evt-key-1",
            "Brass key near lamp",
            kind="key",
            source_robot="robot-01",
            witnessed=True,
            observed_at=now_wall,
            confidence=0.63,
            camera_provenance=CameraProvenance(
                received_at=now_wall,
                interpreted_at=now_wall,
                source_identity=(head.head_boot, 1, 100),
            ),
        )
        # Historical/in-memory camera observation yields "last_seen" search hint -> SearchViewpoint.
        obs_us = max(2_000_000, rt.spatial.now_us())
        past_receipt_us = obs_us - 1_000_000
        rt.spatial.record_object_sighting(
            "robot-01",
            ObjectEvidence(
                robot_id="robot-01",
                label="key",
                source="camera_seen",
                seen_at_wall_s=now_wall - 10.0,
                receipt_us=past_receipt_us,
                origin_id=st.origin_id,
                epoch=st.epoch,
                anchor_id=st.anchor_id,
                calibration_id=st.calibration_id,
                camera_boot=st.camera_boot,
                host_boot_id=rt.spatial.host_boot_id,
                camera_grant=settings.camera_consent_generation,
                frame_seq=1,
                floor_mm=(80, 60),
                projection_qualified=True,
                confidence=0.93,
                captured_us=past_receipt_us - 50,
            ),
            event_id="evt-key-1",
            spatial_evidence=SpatialEvidence(
                object_key="key",
                observed_at=now_wall,
                body_boot=head.body_boot,
                origin_id=st.origin_id,
                pose_seq=1,
                pose_sample_us=100,
                camera_boot=st.camera_boot,
                camera_seq=1,
                camera_complete_us=100,
                calibration_id=st.calibration_id,
                x_mm=80,
                y_mm=60,
                yaw_mrad=0,
                uncertainty_mm=20,
            ),
        )
        rt.spatial.register_viewpoint(
            "robot-01",
            SearchViewpoint(
                robot_id="robot-01",
                origin_id=st.origin_id,
                epoch=st.epoch,
                anchor_id=st.anchor_id,
                calibration_id=st.calibration_id,
                viewpoint_id="vp-key-1",
                cell=(3, 2),
                heading=0,
                priority=1,
                previously_reachable=True,
                inspected_in_request=False,
            ),
        )

        # Read-only APIs expose memory pending_localization and bounded grid counts.
        mem = client.get(
            "/v1/robots/robot-01/spatial/memory",
            params={"object_key": "key"},
            headers=tool,
        ).json()
        assert mem["status"] == "pending_localization"
        assert mem["observed_at"] == now_wall
        assert mem["age_s"] >= 0
        assert mem["episode_confidence"] == 0.63
        assert mem["body_boot"] == head.body_boot
        assert mem["origin_id"] == st.origin_id
        assert mem["navigation_authorized"] is False
        assert mem["motor_authorized"] is False
        assert mem["arrived"] is False

        grid = client.get("/v1/robots/robot-01/spatial/grid", headers=tool).json()
        assert grid["initialized"] is True
        assert grid["anchored"] is True
        assert grid["cell_counts"]["safe"] > 0

        # Execute bounded navigation to search viewpoint (2, 2) -> (3, 2) and confirm target visually.
        assert client.post("/v1/robots/robot-01/enable", headers=op).status_code == 200
        nav = client.post(
            "/v1/robots/robot-01/navigate",
            headers=op,
            json={"label": "key", "start": [2, 2], "heading": 0},
        )
        assert nav.status_code == 202, nav.text
        job_id = nav.json()["id"]

        for _ in range(40):
            job = client.get(f"/v1/jobs/{job_id}", headers=tool).json()
            if job["state"] in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(0.05)

        assert job["state"] == "succeeded", (
            observation, job["error"], job["events"], tuple(head.commands), head.frame_seq,
        )
        expected = {
            "seen": "target_seen_unverified_location",
            "missing": "not_found_after_search",
            "camera_failed": "no_current_sighting",
            "expired": "no_current_sighting",
        }[observation]
        assert job["result"]["status"] == expected
        assert job["result"]["arrived"] is False
        assert job["result"]["target_observed"] is (observation == "seen")
        assert job["result"]["search_exhausted"] is (observation == "missing")
        assert job["result"]["last_seen_at_wall_s"] == now_wall - 10.0
        assert job["result"]["final_cell_verified"] is False
        if observation == "camera_failed":
            assert job["result"]["reason"] == "camera_unavailable"
        if observation == "expired":
            assert job["result"]["reason"] == "frame_expired"
            assert len(st.observations) == 1
            monkeypatch.setattr(rt.spatial, "confirm_target_frame", original_confirm)
        head.snapshot = original_snapshot
        assert job["result"]["motor_authorized"] is False
        assert job["result"]["physical_acceptance_pass"] is False
        assert "arm" in head.commands and "halt" in head.commands
        assert any(cmd.startswith("drive ") for cmd in head.commands)

        # Occluded / moved target never falsely reports arrived=True.
        rt.coordinator.vision = FakeKeyVision(False)
        assert client.post("/v1/robots/robot-01/enable", headers=op).status_code == 200
        nav_missing = client.post(
            "/v1/robots/robot-01/navigate",
            headers=op,
            json={"label": "key", "goal": [3, 2], "start": [2, 2], "heading": 0},
        )
        assert nav_missing.status_code == 202
        job_id_2 = nav_missing.json()["id"]
        for _ in range(40):
            job2 = client.get(f"/v1/jobs/{job_id_2}", headers=tool).json()
            if job2["state"] in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(0.05)
        assert job2["state"] == "succeeded", (
            "follow-up", job2["error"], job2["events"], tuple(head.commands), head.frame_seq,
        )
        assert job2["result"]["status"] == "no_current_sighting"
        assert job2["result"]["arrived"] is False
        assert job2["result"]["target_observed"] is False


async def test_spatial_navigation_halts_on_pickup_invalidation_and_pose_replay(settings, tmp_path):
    """Pickup handling_tilt invalidates map epoch and halts navigation; replayed pose fails closed."""
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    robot = settings.robots[0]
    robot.motion_enabled = True
    rt = Runtime(settings)
    head = SpatialHead("robot-01")
    rt.coordinator.heads["robot-01"] = head
    rt.pet.heads["robot-01"] = head
    try:
        _seed_safe_grid(rt.spatial, "robot-01", head)
        # Replayed pose sequence invalidates map epoch immediately.
        rt.spatial.observe_pose("robot-01", await head.pose_status())
        head.replay_pose = True
        with pytest.raises(Exception, match="Pose sequence"):
            rt.spatial.observe_pose("robot-01", await head.pose_status())
        assert rt.spatial.state("robot-01").grid.anchored is False
        with pytest.raises(OperationError, match="unanchored_or_stale_map"):
            rt.coordinator.navigate("robot-01", goal=(5, 2), start=(2, 2), heading=0)

        # Re-anchor grid under new body origin, then simulate pickup handling_tilt mid-navigation.
        head.replay_pose = False
        head.origin += 1
        head.pose_seq += 1
        with pytest.raises(Exception, match="origin"):
            rt.spatial.observe_pose("robot-01", await head.pose_status())
        _seed_safe_grid(rt.spatial, "robot-01", head)

        drive_injections = 0

        class DelayOnceHead(SpatialHead):
            async def command(self, cmd: str):
                nonlocal drive_injections
                receipt = await super().command(cmd)
                if cmd.startswith("drive "):
                    drive_injections += 1
                    rt.pet._notify_sensor("robot-01", "handling_tilt")
                return receipt

        delayed_head = DelayOnceHead("robot-01")
        delayed_head.origin = head.origin
        delayed_head.pose_seq = head.pose_seq
        rt.coordinator.heads["robot-01"] = delayed_head
        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate("robot-01", goal=(6, 2), start=(2, 2), heading=0)
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        assert job.state == "failed"
        assert "invalidated" in (job.error or "")
        assert rt.spatial.state("robot-01").grid.anchored is False
        assert drive_injections == 1
        assert sum(1 for c in delayed_head.commands if c.startswith("drive ")) == 1
        assert delayed_head.commands.index("halt") > max(
            i for i, c in enumerate(delayed_head.commands) if c.startswith("drive ")
        )

        # Also exercise pickup invalidation during second-edge pose IO after 1 clean drive.
        delayed_head.origin += 1
        delayed_head.pose_seq += 1
        with pytest.raises(Exception, match="origin"):
            rt.spatial.observe_pose("robot-01", await delayed_head.pose_status())
        _seed_safe_grid(rt.spatial, "robot-01", delayed_head)

        class SecondEdgePickupHead(SpatialHead):
            def __init__(self, robot_id: str):
                super().__init__(robot_id)
                self.drives = 0
                self.triggered = False

            async def command(self, cmd: str):
                receipt = await super().command(cmd)
                if cmd.startswith("drive "):
                    self.drives += 1
                return receipt

            async def pose_status(self):
                if self.drives >= 1 and not self.triggered:
                    self.triggered = True
                    rt.pet._notify_sensor("robot-01", "handling_tilt")
                return await super().pose_status()

        edge2_head = SecondEdgePickupHead("robot-01")
        edge2_head.origin = delayed_head.origin
        edge2_head.pose_seq = delayed_head.pose_seq
        rt.coordinator.heads["robot-01"] = edge2_head
        await rt.coordinator.operator_arm("robot-01")
        job2 = rt.coordinator.navigate("robot-01", goal=(5, 2), start=(2, 2), heading=0)
        await asyncio.wait_for(rt.coordinator.tasks[job2.id], timeout=5)
        assert job2.state == "failed"
        assert sum(1 for c in edge2_head.commands if c.startswith("drive ")) == 1
        assert "halt" in edge2_head.commands
    finally:
        await rt.close()


def test_api_navigate_defer_on_voice_and_stop_discard(settings, tokens, tmp_path):
    """defer_on_voice queues /navigate safely during human speech and STOP discards it."""
    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    app = create_app(settings)
    op = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}

    with TestClient(app) as client:
        rt = app.state.runtime
        head = SpatialHead("robot-01")
        rt.coordinator.heads["robot-01"] = head
        _seed_safe_grid(rt.spatial, "robot-01", head)
        assert client.post("/v1/robots/robot-01/enable", headers=op).status_code == 200
        rt.coordinator.set_voice_state(
            monitor_enforced=True,
            monitor_ready=True,
            active_robots=frozenset({"robot-01"}),
        )
        deferred = client.post(
            "/v1/robots/robot-01/navigate",
            headers=op,
            params={"defer_on_voice": "true"},
            json={"goal": [3, 2], "start": [2, 2]},
        )
        assert deferred.status_code == 202
        assert deferred.json()["state"] == "deferred_for_voice"
        assert head.commands == []

        assert client.post("/v1/robots/robot-01/stop", headers=op).status_code == 200
        req_id = deferred.json()["id"]
        assert rt.coordinator._deferred_requests[req_id].state == "discarded"


async def test_spatial_navigate_barrier_cancellation_and_pre_pickup_rejection(
    settings, tmp_path, monkeypatch,
):
    """STOP between route pulses prevents pulse 2; pickup invalidates old frames without map resurrection."""
    from desk_robot.object_detector import DetectorFrame
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    robot = settings.robots[0]
    robot.motion_enabled = True
    async def fake_sizes(_frames, *, max_bytes):
        return ((640, 480),)

    monkeypatch.setattr("desk_robot.controller.validated_camera_sizes", fake_sizes)

    class FixedVision:
        async def detect(self, _jpeg: bytes, target: str):
            return [Detection(label=target, confidence=0.95, box=(100.0, 100.0, 220.0, 220.0))]

    rt = Runtime(settings)
    first_drive_seen = asyncio.Event()
    release_first_drive = asyncio.Event()

    class BarrierHead(SpatialHead):
        async def command(self, cmd: str):
            receipt = await super().command(cmd)
            if cmd.startswith("drive "):
                first_drive_seen.set()
                await asyncio.wait_for(release_first_drive.wait(), timeout=5)
            return receipt

    head = BarrierHead("robot-01")
    rt.coordinator.heads["robot-01"] = head
    rt.pet.heads["robot-01"] = head
    try:
        _seed_safe_grid(rt.spatial, "robot-01", head)
        pre_pickup_epoch = rt.spatial.state("robot-01").epoch
        pre_pickup_origin = rt.spatial.state("robot-01").origin_id
        pre_pickup_anchor = rt.spatial.state("robot-01").anchor_id

        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate("robot-01", goal=(6, 2), start=(2, 2), heading=0)
        await asyncio.wait_for(first_drive_seen.wait(), timeout=5)
        await rt.coordinator.stop("robot-01")
        release_first_drive.set()
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        assert job.state == "cancelled"
        assert sum(1 for c in head.commands if c.startswith("drive ")) == 1
        assert "halt" in head.commands

        # Late pre-pickup camera frame submitted after handling_tilt pickup
        # must fail closed at detector confirmation without touching the map or memory.
        now_us = rt.spatial.now_us()
        rt.pet._notify_sensor("robot-01", "handling_tilt")
        assert rt.spatial.state("robot-01").grid.anchored is False
        pre_pickup_frame = DetectorFrame(
            robot_id="robot-01",
            session_id="operator-session",
            turn_id="operator-turn",
            origin_id=pre_pickup_origin,
            epoch=pre_pickup_epoch,
            anchor_id=pre_pickup_anchor,
            calibration_id="cal-1",
            camera_boot=head.head_boot,
            host_boot_id=rt.spatial.host_boot_id,
            camera_grant=settings.camera_consent_generation,
            frame_seq=99,
            captured_us=max(1, now_us - 50),
            received_us=now_us,
            seen_at_wall_s=time.time(),
            jpeg=_valid_jpeg(),
        )
        receipt = await rt.spatial.confirm_target_frame(
            FixedVision(),
            pre_pickup_frame,
            label="candy",
            model_qualified=True,
            safety_clear=lambda: False,
            request_is_current=lambda: rt.spatial.state("robot-01").epoch == pre_pickup_epoch,
        )
        assert receipt.status == "rejected"
        assert receipt.reason in ("safety_preempted", "request_invalidated", "camera_or_map_changed")
        assert receipt.may_execute is False
        assert receipt.arrived is False
        assert rt.spatial.state("robot-01").grid.anchored is False
        assert rt.spatial.spatial_memory.last_seen("robot-01", "candy", now=time.time()) is None
    finally:
        release_first_drive.set()
        await rt.close()


@pytest.mark.parametrize("change", ["epoch", "camera_boot", "camera_grant", "turn", None])
async def test_detector_revalidates_live_owner_after_inference(
    settings, monkeypatch, change,
):
    """A running job cannot revive a result from an earlier spatial owner."""
    from desk_robot.object_detector import DetectorFrame
    from desk_robot.runtime import Runtime

    settings.voice_vision_tools_enabled = True
    rt = Runtime(settings)
    entered, release = asyncio.Event(), asyncio.Event()
    live = True
    task = None

    class HeldVision:
        async def detect(self, _jpeg: bytes, target: str):
            entered.set()
            await release.wait()
            return [Detection(label=target, confidence=0.95, box=(10, 10, 40, 40))]

    try:
        robot_id = settings.robots[0].id
        _seed_safe_grid(rt.spatial, robot_id, SpatialHead(robot_id))
        st = rt.spatial.state(robot_id)
        now_us = rt.spatial.now_us()
        monkeypatch.setattr(rt.spatial, "now_us", lambda: now_us)
        frame = DetectorFrame(
            robot_id=robot_id,
            session_id="operator-session",
            turn_id="operator-turn",
            origin_id=st.origin_id,
            epoch=st.epoch,
            anchor_id=st.anchor_id,
            calibration_id=st.calibration_id,
            camera_boot=st.camera_boot,
            host_boot_id=rt.spatial.host_boot_id,
            camera_grant=settings.camera_consent_generation,
            frame_seq=1,
            captured_us=now_us,
            received_us=now_us,
            seen_at_wall_s=time.time(),
            jpeg=_valid_jpeg(),
        )
        task = asyncio.create_task(rt.spatial.confirm_target_frame(
            HeldVision(), frame, label="key", model_qualified=True,
            safety_clear=lambda: True, request_is_current=lambda: live,
        ))
        await asyncio.wait_for(entered.wait(), timeout=1)
        if change == "epoch":
            rt.spatial.invalidate_robot(robot_id, reason="test_epoch_changed")
        elif change == "camera_boot":
            st.camera_boot += 1
        elif change == "camera_grant":
            settings.voice_vision_tools_enabled = False
            settings.voice_vision_tools_enabled = True
        elif change == "turn":
            live = False
        release.set()
        receipt = await asyncio.wait_for(task, timeout=1)
        if change is None:
            assert receipt.status == "camera_seen"
            assert receipt.evidence is not None
        else:
            assert receipt.status == "rejected"
            assert receipt.reason == "request_invalidated"
            assert receipt.evidence is None
        assert receipt.may_execute is False
        assert receipt.arrived is False
        assert not st.observations
    finally:
        release.set()
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await rt.close()


async def test_navigation_rechecks_swept_neighbor_after_pose_io(settings, tmp_path):
    """An unsafe cell outside the centerline vetoes the pending turn."""
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    robot = settings.robots[0]
    robot.motion_enabled = True
    rt = Runtime(settings)

    class HazardHead(SpatialHead):
        async def pose_status(self):
            st = rt.spatial.state("robot-01")
            now_us = rt.spatial.now_us()
            rt.spatial.record_range_batch(
                "robot-01",
                RangeCellBatch(
                    "robot-01", self.body_boot, st.origin_id, st.epoch,
                    st.calibration_id, 0, 2, 200_000, now_us,
                    "floor_unsafe", ((1, 2),), True,
                ),
                now_us=now_us,
            )
            return await super().pose_status()

    head = HazardHead("robot-01")
    rt.coordinator.heads["robot-01"] = head
    try:
        _seed_safe_grid(rt.spatial, "robot-01", head)
        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate("robot-01", start=(2, 2), goal=(2, 3))
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        assert job.state == "failed"
        assert "route clearance or validity lost" in (job.error or "")
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
        assert "halt" in head.commands
    finally:
        await rt.close()


async def test_navigation_consumes_real_typed_pose_receipt(settings, tmp_path):
    from desk_robot.runtime import Runtime
    from desk_robot.spatial_pose import PoseError, PoseFence

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    rt = Runtime(settings)
    head = SpatialHead("robot-01")
    try:
        _seed_safe_grid(rt.spatial, "robot-01", head)
        fence = PoseFence("robot-01")
        fence.observe(await head.pose_status(), time.monotonic())
        receipt = fence.observe(await head.pose_status(), time.monotonic())
        assert rt.spatial.observe_pose(
            "robot-01", receipt, source_fence=fence,
        ) is receipt
        assert rt.spatial.state("robot-01").grid.anchored
        with pytest.raises(PoseError, match="not current"):
            rt.spatial.observe_pose("robot-01", receipt, source_fence=fence)
        assert not rt.spatial.state("robot-01").grid.anchored
    finally:
        await rt.close()


async def test_plan_callback_rejects_in_place_epoch_change(settings, tmp_path, monkeypatch):
    from desk_robot.route_planner import plan_route
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    rt = Runtime(settings)
    head = SpatialHead("robot-01")
    try:
        _seed_safe_grid(rt.spatial, "robot-01", head)

        def invalidate_during_plan(*args, **kwargs):
            rt.spatial.invalidate_robot("robot-01", reason="pickup")
            return plan_route(*args, **kwargs)

        monkeypatch.setattr("desk_robot.spatial_runtime.plan_route", invalidate_during_plan)
        route, _, _ = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), goal=(3, 2),
        )
        assert route.status == "rejected"
        assert not route.may_execute
        assert not rt.spatial.state("robot-01").grid.anchored
    finally:
        await rt.close()


class _HardwarePoseHead(SpatialHead):
    """Hardware-contract test head emitting typed PoseReceipts through a PoseFence."""

    def __init__(
        self,
        robot_id: str,
        *,
        x_mm: int = 0,
        y_mm: int = 0,
        yaw_mrad: int = 0,
        ignore_turn: bool = False,
        freeze_forward_after: int | None = None,
    ):
        from desk_robot.spatial_pose import PoseFence

        super().__init__(robot_id)
        self.x_mm = x_mm
        self.y_mm = y_mm
        self.yaw_mrad = yaw_mrad
        self.pose_fence = PoseFence(robot_id)
        self.ignore_turn = ignore_turn
        self.freeze_forward_after = freeze_forward_after
        self._forward_count = 0

    async def pose_status(self):
        payload = await super().pose_status()
        return self.pose_fence.observe(payload, self.monotonic())

    async def command(self, cmd: str):
        import math

        from desk_robot.command_framing import expected_ack

        self.commands.append(cmd)
        if cmd == "arm":
            self.armed = True
        elif cmd == "halt":
            self.armed = False
        elif cmd == "drive 20 20 100":
            self._forward_count += 1
            if self.freeze_forward_after is None or self._forward_count <= self.freeze_forward_after:
                theta = self.yaw_mrad / 1000.0
                self.x_mm += round(20 * math.cos(theta))
                self.y_mm += round(20 * math.sin(theta))
        elif cmd == "drive 20 -20 100" and not self.ignore_turn:
            self.yaw_mrad = round(math.remainder(self.yaw_mrad / 1000.0 + math.pi / 2, math.tau) * 1000.0)
        elif cmd == "drive -20 20 100" and not self.ignore_turn:
            self.yaw_mrad = round(math.remainder(self.yaw_mrad / 1000.0 - math.pi / 2, math.tau) * 1000.0)
        return {"ok": True, "robot_id": self.robot_id, "reply": expected_ack(cmd)}


async def _setup_hardware_pose_runtime(settings, tmp_path, head: _HardwarePoseHead, map_to_odom):
    from types import SimpleNamespace

    from desk_robot.multimodal import CameraEvidence
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    robot = settings.robots[0]
    robot.head_url = "http://192.168.1.51:8001"
    robot.voice = "voice-1"
    robot.motor_backend = "stepper_28byj48"
    robot.motion_enabled = True
    robot.dock_turn_sign = 1
    robot.dock_forward_sign = 1
    settings.robots = [robot]
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True

    rt = Runtime(settings)

    async def _noop_interrupt(_robot):
        return True

    rt.conversation.speaker = SimpleNamespace(interrupt=_noop_interrupt)
    rt.coordinator.heads["robot-01"] = head
    rt.pet.heads["robot-01"] = head
    head.seed_receipt_us = _seed_safe_grid(rt.spatial, "robot-01", head, map_to_odom=map_to_odom)
    rt.coordinator.multimodal = SimpleNamespace(
        stream_owns_camera=lambda _id: True,
        status=lambda _id: {"camera_stream_connected": True},
        hub=SimpleNamespace(
            frames={
                "robot-01": [
                    CameraEvidence(
                        jpeg=_valid_jpeg(),
                        received_at=head.monotonic(),
                        motion_fraction=0.0,
                        source="proactive",
                        source_identity=(head.head_boot, 1, 1),
                    )
                ]
            }
        ),
    )
    # Prime continuous PoseFence baseline so subsequent pose_status() is current.
    await head.pose_status()
    return rt


@pytest.mark.parametrize("turn_sign", [-1, 1], ids=["aligned", "inverted"])
async def test_shifted_route_checks_body_turn_before_forward(settings, tmp_path, turn_sign):
    from desk_robot.spatial_frames import PlanarTransform

    class BodyPose(_HardwarePoseHead):
        async def status(self):
            result = await super().status()
            result["setup"] = {"imu": True, "lift": True, "grip": True, "dir": True}
            return result

        async def command(self, cmd):
            receipt = await super().command(cmd)
            if cmd in ("drive 20 -20 100", "drive -20 20 100"):
                left, right = map(int, cmd.split()[1:3])
                self.yaw_mrad += round(math.copysign(1000 * math.pi / 2, right - left))
            return receipt

    rid = "robot-01"
    head = BodyPose(rid, x_mm=20, y_mm=-20, ignore_turn=True)
    transform = PlanarTransform("map", "odom", 40.0, 20.0, math.pi / 2)
    rt = await _setup_hardware_pose_runtime(settings, tmp_path, head, transform)
    try:
        settings.robots[0].dock_turn_sign = turn_sign
        await rt.coordinator.operator_arm(rid)
        job = rt.coordinator.navigate(rid, goal=(2, 2))
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        drives = [cmd for cmd in head.commands if cmd.startswith("drive ")]
        if turn_sign == 1:
            assert job.state == "failed"
            assert "diverges from route state" in (job.error or "")
            assert drives == ["drive 20 -20 100"]
            assert (head.x_mm, head.y_mm, head.yaw_mrad) == (20, -20, -1571)
            assert not rt.spatial.state(rid).grid.anchored
        else:
            assert job.state == "succeeded", job.error
            assert drives == ["drive -20 20 100", "drive 20 20 100"]
            assert (head.x_mm, head.y_mm, head.yaw_mrad) == (20, 0, 1571)
            assert job.result["final_cell"] == (2, 2)
            assert job.result["final_heading"] == 2
    finally:
        await rt.close()


async def test_hardware_navigate_derives_shifted_start_and_heading_from_localized_pose(settings, tmp_path):
    """Hardware navigation derives initial cell and heading from map_to_odom + live PoseReceipt."""
    import math

    from desk_robot.spatial_frames import PlanarTransform

    # map<-odom rotated +90 deg and shifted: odom (20, -20, 0) -> map (60, 40, +pi/2) -> cell (3, 2), heading 1 (+Y).
    head = _HardwarePoseHead("robot-01", x_mm=20, y_mm=-20, yaw_mrad=0)
    map_to_odom = PlanarTransform("map", "odom", 40.0, 20.0, math.pi / 2)
    rt = await _setup_hardware_pose_runtime(settings, tmp_path, head, map_to_odom)
    try:
        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate("robot-01", goal=(3, 3))
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        assert job.state == "succeeded", job.error
        assert job.result["status"] == "waypoint_reached"
        assert job.result["final_cell"] == (3, 3)
        assert job.result["final_heading"] == 1
        assert [c for c in head.commands if c.startswith("drive ")] == ["drive 20 20 100"]
    finally:
        await rt.close()


async def test_hardware_navigate_rejects_shifted_start_or_heading_before_any_drive(settings, tmp_path):
    """Caller start=(0,0), heading=0 must fail closed with zero pulses when live pose is elsewhere."""
    from desk_robot.spatial_frames import PlanarTransform

    head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=20, yaw_mrad=1571)
    map_to_odom = PlanarTransform("map", "odom", 0.0, 0.0, 0.0)
    rt = await _setup_hardware_pose_runtime(settings, tmp_path, head, map_to_odom)
    try:
        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate("robot-01", goal=(1, 0), start=(0, 0), heading=0)
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        assert job.state == "failed"
        assert "diverges from route state" in (job.error or "")
        assert not any(c.startswith("drive ") for c in head.commands)
        assert rt.spatial.state("robot-01").grid.anchored is False
        assert rt.spatial.state("robot-01").map_to_odom is None
    finally:
        await rt.close()


@pytest.mark.parametrize("failure_mode", ["failed_turn", "failed_forward"])
async def test_hardware_navigate_halts_on_mid_route_odometry_divergence(
    settings, tmp_path, failure_mode,
):
    """Missing turn (simulation) or unachieved forward step (hardware) halts on divergence."""
    from desk_robot.spatial_frames import PlanarTransform

    if failure_mode == "failed_turn":
        head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=0, ignore_turn=True)
        goal = (2, 3)  # Requires turn at (2, 2) to heading 1 before stepping to (2, 3).
    else:
        head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=0, freeze_forward_after=1)
        goal = (5, 2)  # Pulse 1 reaches (3,2), pulse 2 stalls at (3,2), pre-pulse 3 halts on (3,2) != (4,2).
    map_to_odom = PlanarTransform("map", "odom", 0.0, 0.0, 0.0)
    rt = await _setup_hardware_pose_runtime(settings, tmp_path, head, map_to_odom)
    if failure_mode == "failed_turn":
        # Guarded WROOM hardware profiles refuse differential turns before motion;
        # exercise mid-route turn divergence under localized simulation mode.
        rt.settings.mode = "simulation"
        rt.coordinator.settings.mode = "simulation"
    try:
        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate("robot-01", goal=goal)
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        assert job.state == "failed"
        assert "diverges from route state" in (job.error or "")
        if failure_mode == "failed_turn":
            assert [c for c in head.commands if c.startswith("drive ")] == ["drive 20 -20 100"]
        else:
            assert [c for c in head.commands if c.startswith("drive ")] == ["drive 20 20 100", "drive 20 20 100"]
        assert "halt" in head.commands
        assert rt.spatial.state("robot-01").grid.anchored is False
        assert rt.spatial.state("robot-01").map_to_odom is None
    finally:
        await rt.close()


async def test_hardware_navigate_refuses_missing_map_to_odom(settings, tmp_path):
    """Hardware navigation refuses to start when map_to_odom is unbound."""
    head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=0)
    rt = await _setup_hardware_pose_runtime(settings, tmp_path, head, map_to_odom=None)
    try:
        await rt.coordinator.operator_arm("robot-01")
        with pytest.raises(OperationError, match="map-to-odom localization unqualified"):
            rt.coordinator.navigate("robot-01", goal=(3, 2))
        assert head.commands == []
    finally:
        await rt.close()


def test_f036_first_unit_anchoring_split_and_reanchor_replay(tmp_path):
    """F036 keeps first-unit AprilTag anchoring required while testing fail-closed re-anchor."""
    from desk_robot.spatial_bracket import validate_stationary_bracket
    from desk_robot.spatial_frames import (
        PlanarTransform,
        map_odom_transform,
        odom_base_transform,
    )
    from desk_robot.spatial_pose import PoseFence
    from desk_robot.spatial_runtime import SpatialRuntime

    # Trusted JPEG/pose bracket -> anchor -> pickup invalidation -> fresh re-anchor.
    class FakeSettings:
        def __init__(self, memory_dir):
            self.memory_dir = memory_dir
            self.robots = [type("R", (), {"id": "robot-01"})()]

        def robot(self, rid):
            assert rid == "robot-01"
            return self.robots[0]

    from desk_robot.memory import MemoryStore

    store = MemoryStore(tmp_path / "mem", ["robot-01"])
    spatial = SpatialRuntime(FakeSettings(tmp_path / "mem"), store)
    fence = PoseFence("robot-01")
    t0 = 1000.0
    before = fence.observe(
        {
            "robot_id": "robot-01", "v": 2,
            "heading_quality": "valid", "xy_quality": "valid", "body_boot": 7, "origin": 11,
            "head_boot": 21, "seq": 1, "sample_us": 100_000,
            "x_mm": 0, "y_mm": 0, "yaw_mrad": 0, "quality": "valid",
        },
        t0,
        request_started_at=t0 - 0.01,
    )
    after = fence.observe(
        {
            "robot_id": "robot-01", "v": 2,
            "heading_quality": "valid", "xy_quality": "valid", "body_boot": 7, "origin": 11,
            "head_boot": 21, "seq": 2, "sample_us": 380_000,
            "x_mm": 0, "y_mm": 0, "yaw_mrad": 0, "quality": "valid",
        },
        t0 + 0.28,
        request_started_at=t0 + 0.27,
    )
    bracket = validate_stationary_bracket(
        fence=fence, before=before, after=after,
        previous_camera=(21, 1, 100), camera=(21, 2, 200),
        camera_received_at=t0 + 0.11,
        stream_generation_before=1, stream_generation_after=1,
        motion_epoch_before=1, motion_epoch_after=1,
        disarmed_before=True, disarmed_after=True,
        now=t0 + 0.28, max_optical_lag_s=0.10, max_body_lag_s=0.15,
    )
    map_base = PlanarTransform("map", "base_link", 40.0, 20.0, 0.0)
    map_to_odom = map_odom_transform(map_base, bracket.odom_base)
    env = SafetyEnvelope(3, 2, 2, 15, True)
    spatial.bind_qualified_grid(
        "robot-01", body_boot=7, origin_id="11", anchor_id="tag-1",
        calibration_id="cal-1", camera_boot=21, width=6, height=6,
        envelope=env, ttl_us=5_000_000, anchored=True, map_to_odom=map_to_odom,
    )
    assert spatial.state("robot-01").grid.anchored is True
    assert spatial.state("robot-01").map_to_odom == map_to_odom

    # Pickup invalidates the anchor and map_to_odom (fail closed).
    spatial.invalidate_robot("robot-01", reason="pickup")
    assert spatial.state("robot-01").grid.anchored is False
    assert spatial.state("robot-01").map_to_odom is None

    # Origin transition (11 -> 12) raises PoseError to retire old origin and
    # force re-anchoring; the subsequent two continuous frames in origin 12
    # establish the new bracket safely without motion.
    with pytest.raises(Exception, match="re-anchor required"):
        fence.observe(
            {
                "robot_id": "robot-01", "v": 2,
                "heading_quality": "valid",
                "xy_quality": "valid", "body_boot": 7, "origin": 12,
                "head_boot": 21, "seq": 3, "sample_us": 820_000,
                "x_mm": 10, "y_mm": 0, "yaw_mrad": 0, "quality": "valid",
            },
            t0 + 0.72,
            request_started_at=t0 + 0.71,
        )
    b2 = fence.observe(
        {
            "robot_id": "robot-01", "v": 2,
            "heading_quality": "valid", "xy_quality": "valid", "body_boot": 7, "origin": 12,
            "head_boot": 21, "seq": 4, "sample_us": 1_100_000,
            "x_mm": 10, "y_mm": 0, "yaw_mrad": 0, "quality": "valid",
        },
        t0 + 1.0,
        request_started_at=t0 + 0.99,
    )
    a2 = fence.observe(
        {
            "robot_id": "robot-01", "v": 2,
            "heading_quality": "valid", "xy_quality": "valid", "body_boot": 7, "origin": 12,
            "head_boot": 21, "seq": 5, "sample_us": 1_380_000,
            "x_mm": 10, "y_mm": 0, "yaw_mrad": 0, "quality": "valid",
        },
        t0 + 1.28,
        request_started_at=t0 + 1.27,
    )
    br2 = validate_stationary_bracket(
        fence=fence, before=b2, after=a2,
        previous_camera=(21, 2, 200), camera=(21, 3, 300),
        camera_received_at=t0 + 1.11,
        stream_generation_before=1, stream_generation_after=1,
        motion_epoch_before=2, motion_epoch_after=2,
        disarmed_before=True, disarmed_after=True,
        now=t0 + 1.28, max_optical_lag_s=0.10, max_body_lag_s=0.15,
    )
    new_map_to_odom = map_odom_transform(
        PlanarTransform("map", "base_link", 40.0, 20.0, 0.0),
        br2.odom_base,
    )
    assert a2.origin == 12
    assert b2.body_boot == 7 and odom_base_transform(a2) == br2.odom_base
    spatial.bind_qualified_grid(
        "robot-01", body_boot=7, origin_id="12", anchor_id="tag-1",
        calibration_id="cal-1", camera_boot=21, width=6, height=6,
        envelope=env, ttl_us=5_000_000, anchored=True, map_to_odom=new_map_to_odom,
    )
    assert spatial.state("robot-01").grid.anchored is True
    assert spatial.state("robot-01").origin_id == "12"
    assert spatial.state("robot-01").map_to_odom == new_map_to_odom


@pytest.mark.parametrize("stage", ["before_arm", "after_pose", "slow_preflight"])
async def test_hardware_navigation_retires_goal_on_body_reboot(
    settings, tmp_path, stage, monkeypatch,
):
    """Distinguish stale preflight from a reboot before arming or after pose."""
    from types import SimpleNamespace

    from desk_robot import controller, spatial_runtime
    from desk_robot.spatial_frames import PlanarTransform

    # Model transport time independently of host scheduling and asyncio deadlines.
    clock = 100.0
    replay = SimpleNamespace(monotonic=lambda: clock, time=time.time)
    monkeypatch.setattr(controller, "time", replay)
    monkeypatch.setattr(controller, "continuous_monotonic", replay.monotonic)
    monkeypatch.setattr(spatial_runtime, "time", replay)
    granted = False

    class RebootHead(_HardwarePoseHead):
        async def status(self):
            nonlocal clock
            body = await super().status()
            clock += 0.210 if granted and stage == "slow_preflight" else 0.005
            if stage == "after_pose" and self.pose_seq >= 3:
                self.body_boot = 8
                body["imu"]["boot_id"] = self.body_boot
            return body

    head = RebootHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=0)
    head.monotonic = replay.monotonic
    transform = PlanarTransform("map", "odom", 0.0, 0.0, 0.0)
    rt = await _setup_hardware_pose_runtime(settings, tmp_path, head, transform)
    try:
        await rt.coordinator.operator_arm("robot-01")
        granted = True
        if stage == "before_arm":
            head.body_boot = 8
        job = rt.coordinator.navigate("robot-01", goal=(3, 2))
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        assert job.state == "failed"
        expected = "six-axis IMU missing or stale" if stage == "slow_preflight" else "WROOM boot changed"
        assert expected in (job.error or "")
        assert not any(command.startswith("drive ") for command in head.commands)
        if stage != "after_pose":
            assert "arm" not in head.commands
        assert "halt" in head.commands
        assert not head.armed
        assert "robot-01" not in rt.coordinator.permits
        if stage != "slow_preflight":
            assert not rt.spatial.state("robot-01").grid.anchored
            assert rt.spatial.state("robot-01").map_to_odom is None
    finally:
        await rt.close()


async def test_hardware_navigation_rejects_pose_expired_during_health_io(
    settings, tmp_path, monkeypatch,
):
    """A fresh body health response must not renew older localization evidence."""
    from desk_robot.spatial_frames import PlanarTransform

    head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=0)
    transform = PlanarTransform("map", "odom", 0.0, 0.0, 0.0)
    rt = await _setup_hardware_pose_runtime(settings, tmp_path, head, transform)
    health = rt.coordinator._assert_armed_health

    async def delayed_health(robot_id, **kwargs):
        body = await health(robot_id, **kwargs)
        if head.pose_seq == 3:
            # The third sample is the first edge's verified pose. Keep the
            # map, camera and body verdict valid while its 250 ms age expires.
            await asyncio.sleep(0.27)
        return body

    monkeypatch.setattr(rt.coordinator, "_assert_armed_health", delayed_health)
    try:
        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate("robot-01", goal=(3, 2))
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        assert job.state == "failed"
        assert "pose receipt expired" in (job.error or "")
        assert not any(c.startswith("drive ") for c in head.commands)
        assert "halt" in head.commands
        assert not rt.spatial.state("robot-01").grid.anchored
    finally:
        await rt.close()


@pytest.mark.parametrize("hazard_kind", ["clean", "floor_unsafe", "front_obstacle"])
async def test_three_cell_straight_route_revalidates_later_edges_independently(
    settings, tmp_path, hazard_kind,
):
    """DRX-070: multi-edge route reaches goal in 3 drives cleanly, or aborts after 1 drive on later edge loss."""
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    robot = settings.robots[0]
    robot.motion_enabled = True
    rt = Runtime(settings)

    class MultiEdgeHead(SpatialHead):
        def __init__(self, robot_id: str):
            super().__init__(robot_id)
            self.drive_count = 0
            self.injected = False

        async def command(self, cmd: str):
            receipt = await super().command(cmd)
            if cmd.startswith("drive "):
                self.drive_count += 1
            return receipt

        async def pose_status(self):
            if hazard_kind != "clean" and self.drive_count >= 1 and not self.injected:
                self.injected = True
                st = rt.spatial.state("robot-01")
                now_us = rt.spatial.now_us()
                rt.spatial.record_range_batch(
                    "robot-01",
                    RangeCellBatch(
                        robot_id="robot-01",
                        body_boot=self.body_boot,
                        origin_id=st.origin_id,
                        epoch=st.epoch,
                        calibration_id=st.calibration_id,
                        kind=("floor_unsafe" if hazard_kind == "floor_unsafe" else "obstacle_hit"),
                        lane=(2 if hazard_kind == "floor_unsafe" else 4),
                        sequence=2,
                        sample_us=200_000,
                        received_us=now_us,
                        geometry_qualified=True,
                        cells=((4, 2),),
                    ),
                    now_us=now_us,
                )
            return await super().pose_status()

    head = MultiEdgeHead("robot-01")
    rt.coordinator.heads["robot-01"] = head
    try:
        _seed_safe_grid(rt.spatial, "robot-01", head)
        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate("robot-01", goal=(5, 2), start=(2, 2), heading=0)
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        drives = [c for c in head.commands if c.startswith("drive ")]
        if hazard_kind == "clean":
            assert job.state == "succeeded"
            assert len(drives) == 3
        else:
            assert job.state == "failed"
            assert "route clearance or validity lost" in (job.error or "")
            assert len(drives) == 1
            assert "halt" in head.commands
    finally:
        await rt.close()


def test_explicit_goal_report_only_target_omits_eyewitness_timestamp(
    settings, tokens, tmp_path, monkeypatch,
):
    """DRX-170 API check: report_only / user_reported target has no camera eyewitness timestamp."""
    from desk_robot.object_targets import ObjectEvidence

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    app = create_app(settings)
    op = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    tool = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
    async def fake_sizes(_frames, *, max_bytes):
        return ((640, 480),)

    monkeypatch.setattr("desk_robot.controller.validated_camera_sizes", fake_sizes)

    class MissingVision:
        async def detect(self, _jpeg: bytes, _target: str):
            return []

    with TestClient(app) as client:
        rt = app.state.runtime
        rt.coordinator.vision = MissingVision()
        head = SpatialHead("robot-01")
        rt.coordinator.heads["robot-01"] = head
        _seed_safe_grid(rt.spatial, "robot-01", head)
        now_wall = time.time()
        rt.spatial.record_object_sighting(
            "robot-01",
            ObjectEvidence(
                robot_id="robot-01",
                label="key",
                source="user_reported",
                seen_at_wall_s=now_wall - 10.0,
            ),
        )
        assert client.post("/v1/robots/robot-01/enable", headers=op).status_code == 200
        resp = client.post(
            "/v1/robots/robot-01/navigate",
            headers=op,
            json={"label": "key", "goal": [3, 2], "start": [2, 2], "heading": 0},
        )
        assert resp.status_code == 202
        job_id = resp.json()["id"]
        for _ in range(40):
            job = client.get(f"/v1/jobs/{job_id}", headers=tool).json()
            if job["state"] in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(0.05)
        assert job["state"] == "succeeded"
        assert job["result"]["status"] == "no_current_sighting"
        assert job["result"]["last_seen_at_wall_s"] is None
        assert job["result"]["arrived"] is False
        assert job["result"]["motor_authorized"] is False


@pytest.mark.parametrize("late_error", [False, True])
async def test_navigation_discards_pose_after_map_epoch_replacement(
    settings, tmp_path, monkeypatch, late_error,
):
    """A retired pose request cannot update or invalidate a replacement map."""
    from desk_robot.spatial_frames import PlanarTransform

    head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=0)
    transform = PlanarTransform("map", "odom", 0.0, 0.0, 0.0)
    rt = await _setup_hardware_pose_runtime(settings, tmp_path, head, transform)
    original_pose = head.pose_status
    entered = asyncio.Event()
    release = asyncio.Event()

    async def delayed_pose():
        receipt = await original_pose()
        entered.set()
        await release.wait()
        if late_error:
            raise OSError("Retired pose request failed")
        return receipt

    monkeypatch.setattr(head, "pose_status", delayed_pose)
    try:
        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate("robot-01", goal=(3, 2))
        await asyncio.wait_for(entered.wait(), timeout=2)
        old_epoch = rt.spatial.state("robot-01").epoch
        _seed_safe_grid(
            rt.spatial, "robot-01", head, map_to_odom=transform,
            first_receipt_us=head.seed_receipt_us,
        )
        replacement = rt.spatial.state("robot-01")
        replacement_epoch = replacement.epoch
        replacement_grid = replacement.grid
        assert replacement_epoch > old_epoch
        release.set()
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        assert job.state == "failed"
        assert "spatial map invalidated during pose read" in (job.error or "")
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
        assert "halt" in head.commands
        current = rt.spatial.state("robot-01")
        assert current.epoch == replacement_epoch
        assert current.grid is replacement_grid
        assert current.grid.anchored
        assert current.last_navigation_pose is None
    finally:
        release.set()
        await rt.close()


@pytest.mark.parametrize("replace_map", [False, True])
async def test_navigation_cancellation_respects_map_epoch(
    settings, tmp_path, monkeypatch, replace_map,
):
    """Cancellation invalidates its own map, never a replacement anchor."""
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    robot_id = "robot-01"
    robot = settings.robots[0]
    robot.motion_enabled = True
    robot.dock_turn_sign = 1
    robot.dock_forward_sign = 1
    rt = Runtime(settings)
    head = SpatialHead(robot_id)
    rt.coordinator.heads[robot_id] = head
    rt.coordinator.set_voice_state(monitor_enforced=False, monitor_ready=True)
    entered = asyncio.Event()
    release = asyncio.Event()
    original_confirm = rt.spatial.confirm_target_frame

    async def delayed_confirm(*args, **kwargs):
        entered.set()
        await release.wait()
        return await original_confirm(*args, **kwargs)

    monkeypatch.setattr(rt.spatial, "confirm_target_frame", delayed_confirm)
    try:
        first_receipt_us = _seed_safe_grid(rt.spatial, robot_id, head)
        rt.spatial.record_object_sighting(
            robot_id,
            ObjectEvidence(
                robot_id=robot_id,
                label="key",
                source="user_reported",
                seen_at_wall_s=time.time(),
            ),
        )
        await rt.coordinator.operator_arm(robot_id)
        job = rt.coordinator.navigate(
            robot_id, label="key", goal=(3, 2), start=(2, 2), heading=0,
        )
        await asyncio.wait_for(entered.wait(), timeout=5)
        old_epoch = rt.spatial.state(robot_id).epoch
        drives = [cmd for cmd in head.commands if cmd.startswith("drive ")]
        if replace_map:
            _seed_safe_grid(rt.spatial, robot_id, head, first_receipt_us=first_receipt_us)
        current = rt.spatial.state(robot_id)
        epoch = current.epoch
        grid = current.grid
        assert (epoch > old_epoch) == replace_map
        await rt.coordinator.stop(robot_id)
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        assert job.state == "cancelled"
        assert "halt" in head.commands
        assert [cmd for cmd in head.commands if cmd.startswith("drive ")] == drives
        current = rt.spatial.state(robot_id)
        if replace_map:
            assert current.epoch == epoch
            assert current.grid is grid
            assert current.grid.anchored
        else:
            assert current.epoch == epoch + 1
            assert current.invalidated_reason == "navigation_cancelled"
            assert not current.grid.anchored
    finally:
        release.set()
        await rt.close()


@pytest.mark.parametrize("revocation", ["motion_enabled", "map_invalidated"])
async def test_navigation_rechecks_qualification_after_pose_io(settings, tmp_path, revocation):
    """Revoking operator authority or map epoch during pose IO must prevent dispatch."""
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    robot = settings.robots[0]
    robot.motion_enabled = True
    rt = Runtime(settings)

    class RevokingHead(SpatialHead):
        async def pose_status(self):
            receipt = await super().pose_status()
            if revocation == "motion_enabled":
                robot.motion_enabled = False
            else:
                rt.spatial.invalidate_robot("robot-01", reason="pickup")
            return receipt

    head = RevokingHead("robot-01")
    rt.coordinator.heads["robot-01"] = head
    try:
        _seed_safe_grid(rt.spatial, "robot-01", head)
        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate("robot-01", start=(2, 2), goal=(3, 2))
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        assert job.state == "failed"
        expected = (
            "motion_enabled=false" if revocation == "motion_enabled"
            else "spatial map invalidated"
        )
        assert expected in (job.error or "")
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
        assert "halt" in head.commands
    finally:
        await rt.close()


@pytest.mark.parametrize("stage", ["validation", "detector"])
@pytest.mark.parametrize("cancel_parent", [False, True])
async def test_spatial_detector_distinguishes_child_and_owner_cancellation(
    settings, monkeypatch, stage, cancel_parent,
):
    """An internal cancellation is not a STOP from the navigation owner."""
    from desk_robot.object_detector import DetectorFrame
    from desk_robot.runtime import Runtime

    rt = Runtime(settings)
    entered, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
    task = None

    async def interrupted_child(*_args, **_kwargs):
        entered.set()
        try:
            await release.wait()
            raise asyncio.CancelledError
        finally:
            finished.set()

    async def valid_sizes(*_args, **_kwargs):
        return ((640, 480),)

    class HeldVision:
        async def detect(self, jpeg: bytes, target: str):
            assert stage == "detector"
            return await interrupted_child(jpeg, target)

    monkeypatch.setattr(
        "desk_robot.object_detector.validated_camera_sizes",
        interrupted_child if stage == "validation" else valid_sizes,
    )
    try:
        robot_id = settings.robots[0].id
        _seed_safe_grid(rt.spatial, robot_id, SpatialHead(robot_id))
        st = rt.spatial.state(robot_id)
        now_us = rt.spatial.now_us()
        monkeypatch.setattr(rt.spatial, "now_us", lambda: now_us)
        frame = DetectorFrame(
            robot_id=robot_id,
            session_id="operator-session",
            turn_id="operator-turn",
            origin_id=st.origin_id,
            epoch=st.epoch,
            anchor_id=st.anchor_id,
            calibration_id=st.calibration_id,
            camera_boot=st.camera_boot,
            host_boot_id=rt.spatial.host_boot_id,
            camera_grant=settings.camera_consent_generation,
            frame_seq=1,
            captured_us=now_us,
            received_us=now_us,
            seen_at_wall_s=time.time(),
            jpeg=_valid_jpeg(),
        )
        task = asyncio.create_task(rt.spatial.confirm_target_frame(
            HeldVision(), frame, label="key", model_qualified=True,
            safety_clear=lambda: True, request_is_current=lambda: True,
        ))
        await asyncio.wait_for(entered.wait(), timeout=1)
        if cancel_parent:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=1)
        else:
            release.set()
            receipt = await asyncio.wait_for(task, timeout=1)
            assert receipt.status == "rejected"
            assert receipt.reason == (
                "camera_validation_cancelled" if stage == "validation" else "detector_cancelled"
            )
            assert receipt.evidence is None
            assert receipt.may_execute is False
            assert receipt.arrived is False
        await asyncio.wait_for(finished.wait(), timeout=1)
        assert not st.observations
    finally:
        release.set()
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("motor_backend", ["stepper_28byj48", "dc_pwm_guarded"])
async def test_hardware_guarded_navigate_refuses_turn_route_pre_drive(
    settings, tmp_path, motor_backend,
):
    """Guarded hardware profiles refuse routes requiring differential turns pre-drive."""
    from desk_robot.controller import OperationError
    from desk_robot.spatial_frames import PlanarTransform

    head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=0)
    orig_status = head.status

    async def status_with_backend():
        result = await orig_status()
        result["backend"] = motor_backend
        return result

    head.status = status_with_backend
    rt = await _setup_hardware_pose_runtime(
        settings, tmp_path, head, PlanarTransform("map", "odom", 0.0, 0.0, 0.0),
    )
    settings.robots[0].motor_backend = motor_backend
    rt.coordinator._last_body_status["robot-01"] = await head.status()
    try:
        with pytest.raises(
            OperationError, match="guarded WROOM profile prohibits unqualified differential turn",
        ):
            rt.coordinator.navigate(
                "robot-01", start=(2, 2), heading=0, goal=(3, 3),
            )
        assert not any(cmd.startswith("drive ") for cmd in head.commands)

        with pytest.raises(
            OperationError, match="guarded WROOM profile prohibits unqualified differential turn",
        ):
            rt.coordinator.navigate(
                "robot-01", start=(2, 2), heading=0, goal=(3, 2), goal_heading=1,
            )
        assert not any(cmd.startswith("drive ") for cmd in head.commands)

        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate(
            "robot-01", start=(2, 2), heading=0, goal=(3, 2), goal_heading=0,
        )
        await rt.coordinator.tasks[job.id]
        assert job.state == "succeeded", job.error
    finally:
        await rt.close()


@pytest.mark.parametrize("motor_backend", ["stepper_28byj48", "dc_pwm_guarded"])
async def test_hardware_guarded_navigate_allows_turn_when_setup_dir_qualified(
    settings, tmp_path, motor_backend,
):
    """Guarded hardware profiles permit bounded turns once WROOM setup.dir is true."""
    from desk_robot.spatial_frames import PlanarTransform

    head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=0)
    orig_status = head.status

    async def status_with_dir_setup():
        result = await orig_status()
        result["backend"] = motor_backend
        result["setup"] = {"imu": True, "lift": True, "grip": True, "dir": True}
        return result

    head.status = status_with_dir_setup
    rt = await _setup_hardware_pose_runtime(
        settings, tmp_path, head, PlanarTransform("map", "odom", 0.0, 0.0, 0.0),
    )
    settings.robots[0].motor_backend = motor_backend
    try:
        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate(
            "robot-01", start=(2, 2), heading=0, goal=(2, 3), goal_heading=1,
        )
        await rt.coordinator.tasks[job.id]
        assert job.state == "succeeded", job.error
        assert "drive 20 -20 100" in head.commands
    finally:
        await rt.close()


@pytest.mark.parametrize(
    "bad_tol",
    [
        float("nan"),
        float("inf"),
        -float("inf"),
        -0.01,
        math.nextafter(0.0, -math.inf),
        math.pi / 4,
        math.pi / 2,
        True,
        False,
        "0.2",
        None,
        10**400,
    ],
)
async def test_localized_pose_cell_heading_rejects_invalid_yaw_tolerance(
    settings, tmp_path, bad_tol,
):
    from desk_robot.spatial_frames import PlanarTransform
    from desk_robot.spatial_pose import PoseError

    head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=600)
    rt = await _setup_hardware_pose_runtime(
        settings, tmp_path, head, PlanarTransform("map", "odom", 0.0, 0.0, 0.0),
    )
    try:
        receipt = await head.pose_status()
        with pytest.raises(PoseError, match="Invalid lattice yaw tolerance"):
            rt.spatial.localized_pose_cell_heading(
                "robot-01", receipt, yaw_tolerance_rad=bad_tol,
            )
    finally:
        await rt.close()


async def test_localized_pose_cell_heading_accepts_valid_yaw_tolerance_boundaries(
    settings, tmp_path,
):
    from desk_robot.spatial_frames import PlanarTransform

    head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=0)
    rt = await _setup_hardware_pose_runtime(
        settings, tmp_path, head, PlanarTransform("map", "odom", 0.0, 0.0, 0.0),
    )
    try:
        receipt = await head.pose_status()
        assert rt.spatial.localized_pose_cell_heading(
            "robot-01", receipt, yaw_tolerance_rad=0.0,
        ) == ((2, 2), 0)
        assert rt.spatial.localized_pose_cell_heading(
            "robot-01", receipt, yaw_tolerance_rad=math.nextafter(math.pi / 4, 0.0),
        ) == ((2, 2), 0)
    finally:
        await rt.close()


async def test_hardware_object_search_rejects_before_any_viewpoint_drive(settings, tmp_path):
    from desk_robot.object_search import SearchViewpoint
    from desk_robot.spatial_frames import PlanarTransform

    head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=0)
    rt = await _setup_hardware_pose_runtime(
        settings, tmp_path, head, PlanarTransform("map", "odom", 0.0, 0.0, 0.0),
    )
    settings.voice_memory_tools_enabled = True
    try:
        st = rt.spatial.state("robot-01")
        rt.spatial.register_viewpoint(
            "robot-01",
            SearchViewpoint(
                robot_id="robot-01",
                origin_id=st.origin_id,
                epoch=st.epoch,
                anchor_id=st.anchor_id,
                calibration_id=st.calibration_id,
                viewpoint_id="vp-cup-1",
                cell=(3, 2),
                heading=0,
                priority=1,
                previously_reachable=True,
                inspected_in_request=False,
            ),
        )
        from desk_robot.operations import OperationError

        await rt.coordinator.operator_arm("robot-01")
        with pytest.raises(OperationError, match="camera_stationarity_unproven"):
            rt.coordinator.navigate("robot-01", start=(2, 2), heading=0, label="cup")
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
    finally:
        await rt.close()


async def test_spatial_runtime_enforces_per_target_search_attempt_budget_and_cooldown(
    settings, tmp_path, monkeypatch,
):
    """PR #17 #4725160533: owner-level search budget caps repeated proposals while hint stays fresh."""
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    rt = Runtime(settings)
    head = SpatialHead("robot-01")
    try:
        base_us = rt.spatial.now_us()
        clock = [base_us]
        monkeypatch.setattr(rt.spatial, "now_us", lambda: clock[0])
        _seed_safe_grid(rt.spatial, "robot-01", head)
        st = rt.spatial.state("robot-01")
        rt.spatial.register_viewpoint(
            "robot-01",
            SearchViewpoint(
                robot_id="robot-01",
                origin_id=st.origin_id,
                epoch=st.epoch,
                anchor_id=st.anchor_id,
                calibration_id=st.calibration_id,
                viewpoint_id="vp-keys-1",
                cell=(4, 2),
                heading=0,
                priority=1,
                previously_reachable=True,
                inspected_in_request=False,
            ),
        )
        # Seed fresh historical hints (older than live sighting, younger than 30s hint cap).
        for seq, target_label in ((1, "keys"), (2, "candy")):
            assert rt.spatial.record_object_sighting(
                "robot-01",
                ObjectEvidence(
                    robot_id="robot-01",
                    label=target_label,
                    source="camera_seen",
                    seen_at_wall_s=time.time() - 5.0,
                    receipt_us=base_us - 4_000_000,
                    captured_us=base_us - 4_000_000,
                    origin_id=st.origin_id,
                    epoch=st.epoch,
                    anchor_id=st.anchor_id,
                    calibration_id=st.calibration_id,
                    camera_boot=st.camera_boot,
                    host_boot_id=rt.spatial.host_boot_id,
                    camera_grant=settings.camera_consent_generation,
                    frame_seq=seq,
                    floor_mm=(160, 80),
                    projection_qualified=True,
                    confidence=0.92,
                ),
            )

        assert rt.spatial.max_search_attempts == 3
        assert rt.spatial.search_cooldown_us == 30_000_000
        # Use a 2s cooldown window in this test so the 30s object hint stays fresh across expiry.
        rt.spatial.search_cooldown_us = 2_000_000

        # Up to default 3 attempts are proposed; 4th within cooldown is rejected.
        for idx in range(3):
            clock[0] = base_us + idx * 100_000
            route, target, search = rt.spatial.plan_navigation(
                "robot-01", start=(2, 2), heading=0, label="keys",
                now_us=clock[0],
            )
            assert route.status == "planned"
            assert search is not None and search.status == "viewpoint_proposal"
            assert target is not None

        clock[0] = base_us + 500_000
        blocked, _, blocked_search = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="keys",
            now_us=clock[0],
        )
        assert blocked.status == "rejected"
        assert blocked.reason == "search_cooldown_active"
        assert blocked_search is None

        # A distinct target label retains its own independent attempt budget.
        clock[0] = base_us + 600_000
        other_route, _, other_search = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="candy",
            now_us=clock[0],
        )
        assert other_route.status == "planned"
        assert other_search is not None and other_search.status == "viewpoint_proposal"

        # After cooldown elapses (with fresh grid range batch), search resumes.
        delta_us = 2_500_000
        clock[0] = base_us + delta_us
        after_cooldown_us = clock[0]
        cells = tuple((x, y) for y in range(8) for x in range(8))
        rt.spatial.record_range_batch(
            "robot-01",
            RangeCellBatch(
                robot_id="robot-01", body_boot=head.body_boot, origin_id=st.origin_id,
                epoch=st.epoch, calibration_id=st.calibration_id, kind="floor_supported",
                lane=0, sequence=2, sample_us=100_000 + delta_us,
                received_us=after_cooldown_us, geometry_qualified=True, cells=cells,
            ),
            now_us=after_cooldown_us,
        )
        rt.spatial.record_range_batch(
            "robot-01",
            RangeCellBatch(
                robot_id="robot-01", body_boot=head.body_boot, origin_id=st.origin_id,
                epoch=st.epoch, calibration_id=st.calibration_id, kind="obstacle_clear",
                lane=4, sequence=2, sample_us=100_000 + delta_us,
                received_us=after_cooldown_us, geometry_qualified=True, cells=cells,
            ),
            now_us=after_cooldown_us,
        )
        resumed, _, resumed_search = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="keys",
            now_us=after_cooldown_us,
        )
        assert resumed.status == "planned"
        assert resumed_search is not None and resumed_search.status == "viewpoint_proposal"

        # Rebinding or invalidating resets attempt counters immediately.
        rt.spatial.invalidate_robot("robot-01", reason="pickup")
        assert rt.spatial.state("robot-01").search_attempts == {}
    finally:
        await rt.close()


async def test_unverified_traction_loss_invalidates_spatial_runtime_and_blocks_navigation(
    settings,
    tmp_path,
):
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    robot = settings.robots[0]
    robot.motion_enabled = True
    rt = Runtime(settings)
    head = SpatialHead("robot-01")
    rt.coordinator.heads["robot-01"] = head
    rt.pet.heads["robot-01"] = head
    try:
        _seed_safe_grid(rt.spatial, "robot-01", head)
        rt.spatial.observe_pose("robot-01", await head.pose_status())
        valid_pose = rt.spatial.observe_pose("robot-01", await head.pose_status())
        assert valid_pose.qualified_xy is True

        # Body reports heading-valid but xy_quality="unavailable" (e.g. lifted spin
        # or unverified slip without fresh GroundTractionAttestation). Mac must
        # reject navigation continuity and never reuse prior XY pose.
        slipped = await head.pose_status()
        slipped.update({"xy_quality": "unavailable", "quality": "unavailable"})
        with pytest.raises(
            PoseError,
            match="Pose origin, head boot or quality differs from anchored map",
        ):
            rt.spatial.observe_pose("robot-01", slipped)
        state = rt.spatial.state("robot-01")
        assert state.last_navigation_pose is None
        assert state.grid.anchored is False
        assert state.invalidated_reason is not None
        with pytest.raises(OperationError, match="unanchored_or_stale_map"):
            rt.coordinator.navigate("robot-01", goal=(5, 2), start=(2, 2), heading=0)
    finally:
        await rt.close()


async def test_retired_and_duplicate_sightings_do_not_reset_cooldown_or_evict(
    settings, tmp_path, monkeypatch,
):
    """#848: stale-epoch or replayed sightings never clear cooldown or evict unique records."""
    from dataclasses import replace

    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    rt = Runtime(settings)
    head = SpatialHead("robot-01")
    try:
        base_us = rt.spatial.now_us()
        clock = [base_us]
        monkeypatch.setattr(rt.spatial, "now_us", lambda: clock[0])
        _seed_safe_grid(rt.spatial, "robot-01", head)
        st = rt.spatial.state("robot-01")
        old_origin, old_epoch, old_anchor, old_cal, old_boot = (
            st.origin_id, st.epoch, st.anchor_id, st.calibration_id, st.camera_boot,
        )
        # Rebind after pickup so the old epoch is retired.
        rt.spatial.invalidate_robot("robot-01", reason="pickup")
        _seed_safe_grid(rt.spatial, "robot-01", head)
        st = rt.spatial.state("robot-01")
        assert st.epoch > old_epoch

        rt.spatial.register_viewpoint(
            "robot-01",
            SearchViewpoint(
                robot_id="robot-01", origin_id=st.origin_id, epoch=st.epoch,
                anchor_id=st.anchor_id, calibration_id=st.calibration_id,
                viewpoint_id="vp-keys", cell=(4, 2), heading=0, priority=1,
                previously_reachable=True, inspected_in_request=False,
            ),
        )
        wallet = ObjectEvidence(
            robot_id="robot-01", label="wallet", source="camera_seen",
            seen_at_wall_s=time.time() - 4.0, receipt_us=base_us - 3_000_000,
            captured_us=base_us - 3_000_000, origin_id=st.origin_id, epoch=st.epoch,
            anchor_id=st.anchor_id, calibration_id=st.calibration_id,
            camera_boot=st.camera_boot, host_boot_id=rt.spatial.host_boot_id,
            camera_grant=settings.camera_consent_generation, frame_seq=10,
            floor_mm=(160, 80), projection_qualified=True, confidence=0.9,
        )
        keys_cur = replace(wallet, label="keys", frame_seq=11)
        assert rt.spatial.record_object_sighting("robot-01", wallet) is True
        assert rt.spatial.record_object_sighting("robot-01", keys_cur) is True
        # Contradictory same-frame negative for same label is still accepted as distinct.
        keys_neg = replace(keys_cur, source="camera_not_seen")
        assert rt.spatial.record_object_sighting("robot-01", keys_neg) is True

        # Replay duplicate 70 times: must not evict wallet.
        for _ in range(70):
            assert rt.spatial.record_object_sighting("robot-01", keys_cur) is False
        assert any(obs.label == "wallet" for obs in st.observations)

        # Exhaust search budget (3 attempts -> cooldown).
        for idx in range(3):
            clock[0] = base_us + idx * 100_000
            route, _, _ = rt.spatial.plan_navigation(
                "robot-01", start=(2, 2), heading=0, label="keys", now_us=clock[0],
            )
            assert route.status == "planned"
        clock[0] = base_us + 500_000
        blocked, _, _ = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="keys", now_us=clock[0],
        )
        assert blocked.reason == "search_cooldown_active"

        # Late retired-epoch positive must NOT clear cooldown or enter cache.
        stale = replace(
            keys_cur, origin_id=old_origin, epoch=old_epoch,
            anchor_id=old_anchor, calibration_id=old_cal,
            camera_boot=old_boot, frame_seq=99,
        )
        assert rt.spatial.record_object_sighting("robot-01", stale) is False
        still_blocked, _, _ = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="keys", now_us=clock[0],
        )
        assert still_blocked.reason == "search_cooldown_active"

        # Fresh current-epoch positive DOES clear cooldown.
        fresh = replace(keys_cur, frame_seq=12, receipt_us=base_us + 400_000)
        assert rt.spatial.record_object_sighting("robot-01", fresh) is True
        assert "keys" not in st.search_attempts
    finally:
        await rt.close()


async def test_target_conditioned_viewpoint_ranking_in_spatial_runtime(
    settings, tmp_path, monkeypatch,
):
    """#710: shared candidate list selects east view for east hint and west view for west hint."""
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    rt = Runtime(settings)
    head = SpatialHead("robot-01")
    try:
        base_us = rt.spatial.now_us()
        monkeypatch.setattr(rt.spatial, "now_us", lambda: base_us)
        _seed_safe_grid(rt.spatial, "robot-01", head)
        st = rt.spatial.state("robot-01")
        for vid, heading in (("a-east", 0), ("z-west", 2)):
            rt.spatial.register_viewpoint(
                "robot-01",
                SearchViewpoint(
                    robot_id="robot-01", origin_id=st.origin_id, epoch=st.epoch,
                    anchor_id=st.anchor_id, calibration_id=st.calibration_id,
                    viewpoint_id=vid, cell=(4, 2), heading=heading, priority=1,
                    previously_reachable=True, inspected_in_request=False,
                ),
            )
        for seq, label, floor_mm in ((1, "key", (240, 50)), (2, "candy", (10, 50))):
            assert rt.spatial.record_object_sighting(
                "robot-01",
                ObjectEvidence(
                    robot_id="robot-01", label=label, source="camera_seen",
                    seen_at_wall_s=time.time() - 4.0,
                    receipt_us=base_us - 3_000_000, captured_us=base_us - 3_000_000,
                    origin_id=st.origin_id, epoch=st.epoch,
                    anchor_id=st.anchor_id, calibration_id=st.calibration_id,
                    camera_boot=st.camera_boot, host_boot_id=rt.spatial.host_boot_id,
                    camera_grant=settings.camera_consent_generation,
                    frame_seq=seq, floor_mm=floor_mm,
                    projection_qualified=True, confidence=0.9,
                ),
            )
        _, _, key_search = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="key", now_us=base_us,
        )
        _, _, candy_search = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="candy", now_us=base_us,
        )
        assert key_search is not None and key_search.viewpoint_id == "a-east"
        assert candy_search is not None and candy_search.viewpoint_id == "z-west"
    finally:
        await rt.close()


async def test_request_local_viewpoint_cursor_advances_only_after_verified_negative(
    settings, tmp_path, monkeypatch,
):
    """#1158: request-local inspected poses skip aliases and reset on new turn/epoch."""
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    rt = Runtime(settings)
    head = SpatialHead("robot-01")
    try:
        base_us = rt.spatial.now_us()
        monkeypatch.setattr(rt.spatial, "now_us", lambda: base_us)
        _seed_safe_grid(rt.spatial, "robot-01", head)
        rt.spatial.max_search_attempts = 10
        st = rt.spatial.state("robot-01")
        for vid, cell, heading, prio in (
            ("vp-a", (3, 2), 0, 0),
            ("vp-a-alias", (3, 2), 0, 1),
            ("vp-b", (4, 2), 0, 2),
        ):
            rt.spatial.register_viewpoint(
                "robot-01",
                SearchViewpoint(
                    robot_id="robot-01", origin_id=st.origin_id, epoch=st.epoch,
                    anchor_id=st.anchor_id, calibration_id=st.calibration_id,
                    viewpoint_id=vid, cell=cell, heading=heading, priority=prio,
                    previously_reachable=True, inspected_in_request=False,
                ),
            )
        assert rt.spatial.record_object_sighting(
            "robot-01",
            ObjectEvidence(
                robot_id="robot-01", label="key", source="camera_seen",
                seen_at_wall_s=time.time() - 4.0,
                receipt_us=base_us - 3_000_000, captured_us=base_us - 3_000_000,
                origin_id=st.origin_id, epoch=st.epoch,
                anchor_id=st.anchor_id, calibration_id=st.calibration_id,
                camera_boot=st.camera_boot, host_boot_id=rt.spatial.host_boot_id,
                camera_grant=settings.camera_consent_generation,
                frame_seq=1, floor_mm=(200, 50),
                projection_qualified=True, confidence=0.9,
            ),
        )
        # First proposal selects vp-a.
        r1, _, s1 = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="key",
            session_id="s1", turn_id="t1", now_us=base_us,
        )
        assert r1.status == "planned" and s1 is not None and s1.viewpoint_id == "vp-a"

        # Mismatched owner/pose tokens do not mark vp-a inspected.
        common = dict(
            label="key", session_id="s1", turn_id="t1", viewpoint_id="vp-a",
            cell=(3, 2), heading=0, expected_epoch=st.epoch,
            expected_origin_id=st.origin_id, expected_anchor_id=st.anchor_id,
            expected_calibration_id=st.calibration_id,
            expected_camera_boot=st.camera_boot,
            expected_camera_grant=settings.camera_consent_generation,
        )
        assert rt.spatial.record_viewpoint_inspected(
            "robot-01", **{**common, "expected_epoch": st.epoch + 1},
        ) is False
        assert rt.spatial.record_viewpoint_inspected(
            "robot-01", **{**common, "expected_camera_boot": st.camera_boot + 1},
        ) is False
        assert rt.spatial.record_viewpoint_inspected(
            "robot-01", **{**common, "cell": (4, 2)},
        ) is False
        _, _, still_a = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="key",
            session_id="s1", turn_id="t1", now_us=base_us,
        )
        assert still_a is not None and still_a.viewpoint_id == "vp-a"

        # Verified negative at vp-a skips both vp-a and vp-a-alias -> proposes vp-b.
        assert rt.spatial.record_viewpoint_inspected("robot-01", **common) is True
        r2, _, s2 = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="key",
            session_id="s1", turn_id="t1", now_us=base_us,
        )
        assert r2.status == "planned" and s2 is not None and s2.viewpoint_id == "vp-b"

        # New turn does not inherit coverage from t1.
        r_new_turn, _, s_new_turn = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="key",
            session_id="s1", turn_id="t2", now_us=base_us,
        )
        assert r_new_turn.status == "planned" and s_new_turn is not None
        assert s_new_turn.viewpoint_id == "vp-a"

        # Marking vp-b inspected exhausts s1/t1.
        assert rt.spatial.record_viewpoint_inspected(
            "robot-01", **{**common, "viewpoint_id": "vp-b", "cell": (4, 2)},
        ) is True
        r_done, _, s_done = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="key",
            session_id="s1", turn_id="t1", now_us=base_us,
        )
        assert r_done.status == "rejected" and s_done is not None
        assert s_done.reason == "no_reachable_uninspected_viewpoint"

        # Invalidation clears inspected_viewpoints.
        rt.spatial.invalidate_robot("robot-01", reason="pickup")
        assert st.inspected_viewpoints == {}
    finally:
        await rt.close()


async def test_controller_navigate_advances_cursor_on_admitted_negative(
    settings, tmp_path,
):
    """#1158: Coordinator.navigate advances cursor only after admitted camera_not_seen."""
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    robot = settings.robots[0]
    robot.motion_enabled = True
    rt = Runtime(settings)
    head = SpatialHead("robot-01")
    rt.coordinator.heads["robot-01"] = head
    rt.coordinator.set_voice_state(monitor_enforced=False, monitor_ready=True)
    async def empty_detect(_jpeg: bytes, _target: str):
        return []

    async def fail_detect(_jpeg: bytes, _target: str):
        raise RuntimeError("detector error")

    rt.coordinator.vision.detect = fail_detect
    try:
        _seed_safe_grid(rt.spatial, "robot-01", head)
        st = rt.spatial.state("robot-01")
        for vid, cell, prio in (("vp-a", (2, 2), 0), ("vp-b", (3, 2), 1)):
            rt.spatial.register_viewpoint(
                "robot-01",
                SearchViewpoint(
                    robot_id="robot-01", origin_id=st.origin_id, epoch=st.epoch,
                    anchor_id=st.anchor_id, calibration_id=st.calibration_id,
                    viewpoint_id=vid, cell=cell, heading=0, priority=prio,
                    previously_reachable=True, inspected_in_request=False,
                ),
            )
        base_us = rt.spatial.now_us()
        assert rt.spatial.record_object_sighting(
            "robot-01",
            ObjectEvidence(
                robot_id="robot-01", label="key", source="camera_seen",
                seen_at_wall_s=time.time() - 4.0,
                receipt_us=base_us - 3_000_000, captured_us=base_us - 3_000_000,
                origin_id=st.origin_id, epoch=st.epoch,
                anchor_id=st.anchor_id, calibration_id=st.calibration_id,
                camera_boot=st.camera_boot, host_boot_id=rt.spatial.host_boot_id,
                camera_grant=settings.camera_consent_generation,
                frame_seq=1, floor_mm=(200, 50),
                projection_qualified=True, confidence=0.9,
            ),
        )
        await rt.coordinator.operator_arm("robot-01")
        # Failed detection must NOT mark vp-a inspected.
        j_fail = rt.coordinator.navigate(
            "robot-01", label="key", start=(2, 2), heading=0,
            session_id="s1", turn_id="t1",
        )
        await asyncio.wait_for(rt.coordinator.tasks[j_fail.id], timeout=5)
        assert j_fail.result["search_viewpoint_id"] == "vp-a"
        assert ("s1", "t1", "key") not in st.inspected_viewpoints

        # Definitive empty detection marks vp-a inspected.
        rt.coordinator.vision.detect = empty_detect
        await rt.coordinator.operator_arm("robot-01")
        j1 = rt.coordinator.navigate(
            "robot-01", label="key", start=(2, 2), heading=0,
            session_id="s1", turn_id="t1",
        )
        await asyncio.wait_for(rt.coordinator.tasks[j1.id], timeout=5)
        assert j1.result["search_viewpoint_id"] == "vp-a"
        assert j1.result["search_exhausted"] is False
        assert ((2, 2), 0) in st.inspected_viewpoints[("s1", "t1", "key")]

        # Second navigate in same session/turn advances to vp-b and exhausts.
        await rt.coordinator.operator_arm("robot-01")
        j2 = rt.coordinator.navigate(
            "robot-01", label="key", start=(2, 2), heading=0,
            session_id="s1", turn_id="t1",
        )
        await asyncio.wait_for(rt.coordinator.tasks[j2.id], timeout=5)
        assert j2.result["search_viewpoint_id"] == "vp-b"
        assert j2.result["search_exhausted"] is True
    finally:
        await rt.close()


async def test_plan_navigation_async_off_loop_and_queued_preemption_fence(
    settings, tmp_path, monkeypatch,
):
    """#904: async planning runs off-loop and discards proposal on queued preemption."""
    import threading

    import desk_robot.spatial_runtime as spatial_mod
    from desk_robot.runtime import Runtime

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    rt = Runtime(settings)
    head = SpatialHead("robot-01")
    entered = threading.Event()
    release = threading.Event()
    orig_compute = spatial_mod._compute_navigation_plan

    def gated_compute(**kwargs):
        entered.set()
        release.wait(timeout=2.0)
        return orig_compute(**kwargs)

    try:
        _seed_safe_grid(rt.spatial, "robot-01", head)
        st = rt.spatial.state("robot-01")
        rt.spatial.register_viewpoint(
            "robot-01",
            SearchViewpoint(
                robot_id="robot-01", origin_id=st.origin_id, epoch=st.epoch,
                anchor_id=st.anchor_id, calibration_id=st.calibration_id,
                viewpoint_id="vp-a", cell=(3, 2), heading=0, priority=0,
                previously_reachable=True, inspected_in_request=False,
            ),
        )
        base_us = rt.spatial.now_us()
        assert rt.spatial.record_object_sighting(
            "robot-01",
            ObjectEvidence(
                robot_id="robot-01", label="key", source="camera_seen",
                seen_at_wall_s=time.time() - 4.0,
                receipt_us=base_us - 3_000_000, captured_us=base_us - 3_000_000,
                origin_id=st.origin_id, epoch=st.epoch,
                anchor_id=st.anchor_id, calibration_id=st.calibration_id,
                camera_boot=st.camera_boot, host_boot_id=rt.spatial.host_boot_id,
                camera_grant=settings.camera_consent_generation,
                frame_seq=1, floor_mm=(200, 50),
                projection_qualified=True, confidence=0.9,
            ),
        )
        monkeypatch.setattr(spatial_mod, "_compute_navigation_plan", gated_compute)
        loop = asyncio.get_running_loop()
        plan_task = asyncio.create_task(
            rt.spatial.plan_navigation_async(
                "robot-01", start=(2, 2), heading=0, label="key",
                session_id="s1", turn_id="t1", now_us=base_us,
            ),
        )
        heartbeats = 0
        for _ in range(20):
            if entered.is_set() and heartbeats >= 2:
                break
            await asyncio.sleep(0.01)
            heartbeats += 1
        assert entered.is_set() and heartbeats >= 2

        # Queue invalidation before releasing the worker; the post-completion yield
        # must process it and discard the stale proposal without counting an attempt.
        loop.call_soon(
            lambda: rt.spatial.invalidate_robot("robot-01", reason="stop_preempt"),
        )
        release.set()
        route, _, search = await plan_task
        assert route.status == "rejected" and route.reason == "request_invalidated"
        assert search is None
        assert st.search_attempts == {}

        # Fresh epoch recovers cleanly.
        monkeypatch.setattr(spatial_mod, "_compute_navigation_plan", orig_compute)
        _seed_safe_grid(rt.spatial, "robot-01", head)
        fresh_route, _, _ = await rt.spatial.plan_navigation_async(
            "robot-01", start=(2, 2), heading=0, goal=(3, 2),
        )
        assert fresh_route.status == "planned"
    finally:
        release.set()
        await rt.close()


async def test_confirm_target_frame_forwards_vision_weights_sha256(
    settings, tmp_path, monkeypatch,
):
    """#1121: confirm_target_frame defaults model_qualified=True and forwards configured SHA-256."""
    from desk_robot import spatial_runtime as spatial_mod
    from desk_robot.object_detector import DetectorFrame, DetectorReceipt
    from desk_robot.runtime import Runtime

    digest = "a" * 64
    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    settings.vision_weights_sha256 = digest
    rt = Runtime(settings)
    head = SpatialHead("robot-01")
    captured: dict[str, object] = {}

    async def fake_detect(detector, frame, query, owner, **kwargs):
        captured.update(kwargs)
        return DetectorReceipt("rejected", "test_stub")

    monkeypatch.setattr(spatial_mod, "detect_object_frame", fake_detect)
    try:
        _seed_safe_grid(rt.spatial, "robot-01", head)
        st = rt.spatial.state("robot-01")
        now_us = rt.spatial.now_us()
        frame = DetectorFrame(
            robot_id="robot-01",
            session_id="operator-session",
            turn_id="operator-turn",
            origin_id=st.origin_id,
            epoch=st.epoch,
            anchor_id=st.anchor_id,
            calibration_id="cal-1",
            camera_boot=head.head_boot,
            host_boot_id=rt.spatial.host_boot_id,
            camera_grant=settings.camera_consent_generation,
            frame_seq=1,
            captured_us=max(1, now_us - 50),
            received_us=now_us,
            seen_at_wall_s=time.time(),
            jpeg=_valid_jpeg(),
        )
        await rt.spatial.confirm_target_frame(
            object(),
            frame,
            label="keys",
            safety_clear=lambda: True,
            request_is_current=lambda: True,
        )
        assert captured["model_qualified"] is True
        assert captured["qualified_model_sha256"] == digest
    finally:
        await rt.close()


async def test_optional_room_station_degrades_without_pyserial(
    settings, tmp_path, monkeypatch,
):
    """#1121: optional room station degrades cleanly when pyserial is unavailable."""
    import sys

    from desk_robot.runtime import Runtime

    settings.mode = "hardware"
    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    settings.room_station_enabled = True
    settings.room_station_port = "/dev/cu.usbmodem1234"
    for robot in settings.robots:
        robot.device_id = None
    monkeypatch.setitem(sys.modules, "serial", None)
    rt = Runtime(settings)
    rt.multimodal = None
    try:
        await rt.start()
        assert rt.room_station_degraded is True
        assert rt.room_station_last_error == "pyserial_unavailable"
    finally:
        rt.coordinator.heads.clear()
        await rt.close()


async def test_hardware_read_only_viewpoint_planning_succeeds_without_execute(
    settings, tmp_path,
):
    """#1144: hardware read-only plan_navigation returns non-executable viewpoint proposal."""
    from desk_robot.spatial_frames import PlanarTransform

    head = _HardwarePoseHead("robot-01", x_mm=40, y_mm=40, yaw_mrad=0)
    rt = await _setup_hardware_pose_runtime(
        settings, tmp_path, head, PlanarTransform("map", "odom", 0.0, 0.0, 0.0),
    )
    settings.voice_memory_tools_enabled = True
    try:
        st = rt.spatial.state("robot-01")
        now_us = rt.spatial.now_us()
        rt.spatial.register_viewpoint(
            "robot-01",
            SearchViewpoint(
                robot_id="robot-01",
                origin_id=st.origin_id,
                epoch=st.epoch,
                anchor_id=st.anchor_id,
                calibration_id=st.calibration_id,
                viewpoint_id="vp-cup-1",
                cell=(3, 2),
                heading=0,
                priority=1,
                previously_reachable=True,
                inspected_in_request=False,
            ),
        )
        st.observations.append(
            ObjectEvidence(
                robot_id="robot-01",
                label="cup",
                source="camera_seen",
                seen_at_wall_s=time.time() - 5.0,
                floor_mm=(120, 80),
                origin_id=st.origin_id,
                epoch=st.epoch,
                anchor_id=st.anchor_id,
                calibration_id=st.calibration_id,
                camera_boot=st.camera_boot,
                host_boot_id=rt.spatial.host_boot_id,
                camera_grant=settings.camera_consent_generation,
                frame_seq=1,
                projection_qualified=True,
                confidence=0.92,
                captured_us=now_us - 4_000_000,
                receipt_us=now_us - 4_000_000,
            ),
        )
        route, _, search = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="cup",
        )
        assert route.status == "planned"
        assert route.may_execute is False
        assert search is not None and search.status == "viewpoint_proposal"
        await rt.coordinator.operator_arm("robot-01")
        with pytest.raises(OperationError, match="camera_stationarity_unproven"):
            rt.coordinator.navigate("robot-01", start=(2, 2), heading=0, label="cup")
    finally:
        await rt.close()


@pytest.mark.asyncio
async def test_spatial_host_suspend_clears_clock_reference_and_rejects_stale_query(
    settings, tmp_path, monkeypatch,
):
    from desk_robot import spatial_runtime
    from desk_robot.runtime import Runtime

    awake = 100.0
    cont = 500.0
    monkeypatch.setattr(spatial_runtime, "time", type("T", (), {
        "monotonic": staticmethod(lambda: awake),
        "time": staticmethod(time.time),
    }))
    monkeypatch.setattr(spatial_runtime, "continuous_monotonic", lambda: cont)
    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    rt = await Runtime.create(settings)
    try:
        head = SpatialHead("robot-01")
        _seed_safe_grid(rt.spatial, "robot-01", head)
        assert rt.spatial.state("robot-01").grid._clock_reference
        admitted = rt.spatial.make_query("robot-01", label="cup", horizon_us=500_000)
        # Advance continuous clock while awake clock stands still (host suspend).
        cont += 2.0
        route, _, _ = rt.spatial.plan_navigation(
            "robot-01", start=(2, 2), heading=0, label="cup", query=admitted,
        )
        assert route.status == "rejected" and route.reason == "host_suspend"
        assert rt.spatial.state("robot-01").grid._clock_reference == {}
        assert rt.spatial.state("robot-01").invalidated_reason == "host_suspend"
    finally:
        await rt.close()


@pytest.mark.parametrize("backend", ["desk", "mujoco"])
@pytest.mark.parametrize(
    "localized,stalled,elapsed_ms",
    [(False, True, 50), (False, False, 50), (True, True, 50),
     (True, False, 50), (True, False, 33), (True, False, 72), (True, False, 165)],
)
async def test_virtual_waypoint_requires_measured_travel(
    settings, tmp_path, monkeypatch, backend, localized, stalled, elapsed_ms,
):
    from types import SimpleNamespace

    from desk_robot import controller, spatial_runtime, virtual_desk
    from desk_robot.runtime import Runtime
    from desk_robot.spatial_frames import PlanarTransform

    if backend == "mujoco":
        pytest.importorskip("mujoco")
    settings.memory_dir = tmp_path / "memory"
    settings.virtual_interactive = True
    settings.virtual_world = backend
    settings.pet_autostart_enabled = False
    settings.robots = [settings.robot("robot-01")]
    rt = await Runtime.create(settings)
    try:
        robot_id = "robot-01"
        await rt.apply_owner_permissions(robot_id, camera_enabled=True, motion_enabled=True)
        head = rt.coordinator.heads[robot_id]
        head._clock = None
        world = head.world
        # Age pose and map receipts with the stepped world, independent of renderer stalls.
        epoch = time.monotonic() - world.clock.now_s
        continuous_epoch = spatial_runtime.continuous_monotonic() - world.clock.now_s
        replay = SimpleNamespace(monotonic=lambda: epoch + world.clock.now_s, time=time.time)
        for module in (controller, spatial_runtime, virtual_desk):
            monkeypatch.setattr(module, "time", replay)
        for module in (controller, spatial_runtime):
            monkeypatch.setattr(module, "continuous_monotonic", lambda: continuous_epoch + world.clock.now_s)
        world.set_wheel_stall(stalled)
        world.x_mm = world.y_mm = 310
        transform = PlanarTransform("map", "odom", -260, -260, 0) if localized else None
        _seed_safe_grid(rt.spatial, robot_id, world, map_to_odom=transform)
        await head.pose_status()
        world.step(1)

        class Clock:
            def __getattr__(self, name):
                return getattr(asyncio, name)

            async def sleep(self, delay):
                if delay == 0.05:
                    world.step(elapsed_ms)
                else:
                    await asyncio.Event().wait()

        monkeypatch.setattr(controller, "asyncio", Clock())
        await rt.coordinator.operator_arm(robot_id)
        if not localized:
            with pytest.raises(OperationError, match="localization"):
                rt.coordinator.navigate(robot_id, goal=(3, 2), start=(2, 2), heading=0)
            assert not any(c.startswith("drive ") for c in head.commands)
            return
        job = rt.coordinator.navigate(robot_id, goal=(3, 2), start=(2, 2), heading=0)
        await rt.coordinator.tasks[job.id]
        drives = [c for c in head.commands if c.startswith("drive ")]
        assert not any(world.motor)
        assert set(drives) == {"drive 40 40 200"}, job.error
        if elapsed_ms == 165:
            assert job.state == "failed" and "missed virtual drive renewal" in job.error
            assert len(drives) == 1
        elif stalled:
            assert job.state == "failed" and "progress" in job.error
            assert 800 < len(drives) * elapsed_ms <= 800 + elapsed_ms
            assert world.x_mm == 310
        else:
            assert job.state == "succeeded", job.error
            assert job.result["arrived"] and job.result["final_cell"] == (3, 2)
            assert 320 <= world.x_mm < 340
            assert len(drives) > 1
    finally:
        await rt.close()
