"""A queued Mac drive cannot restart motion after its dispatch window expires."""

import asyncio
import time

import pytest
from desk_robot import operations
from desk_robot.command_framing import expected_ack
from desk_robot.operations import OperationError, dispatch_job_command


class QueuedHead:
    supports_dispatch_check = True

    def __init__(self):
        self.queued = asyncio.Event()
        self.release = asyncio.Event()
        self.sent = []

    async def command(self, command, *, dispatch_check):
        self.queued.set()
        await self.release.wait()
        dispatch_check()
        self.sent.append(command)
        return {"ok": True, "robot_id": "robot-01", "reply": expected_ack(command)}


@pytest.mark.asyncio
async def test_400ms_event_loop_stall_prevents_queued_drive():
    head = QueuedHead()
    task = asyncio.create_task(
        dispatch_job_command(head, "drive 20 20 250", lambda: None, robot_id="robot-01")
    )
    await head.queued.wait()
    time.sleep(0.4)  # deliberately starve the event loop, not merely this coroutine
    head.release.set()
    with pytest.raises(OperationError, match="Drive dispatch expired"):
        await task
    assert head.sent == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("command", "age", "expired"),
    [("drive 20 20", 0.249, False), ("drive 20 20", 0.250, True), ("halt", 0.4, False)],
)
async def test_dispatch_deadline_boundary(monkeypatch, command, age, expired):
    clock = [0.0]
    monkeypatch.setattr(operations, "monotonic", lambda: clock[0], raising=False)
    head = QueuedHead()
    task = asyncio.create_task(
        dispatch_job_command(head, command, lambda: None, robot_id="robot-01")
    )
    await head.queued.wait()
    clock[0] = age
    head.release.set()
    if expired:
        with pytest.raises(OperationError, match="Drive dispatch expired"):
            await task
        assert head.sent == []
    else:
        assert await task == {
            "ok": True, "robot_id": "robot-01", "reply": expected_ack(command),
        }
        assert head.sent == [command]


@pytest.mark.asyncio
@pytest.mark.parametrize("retire_at", ["before_send", "before_ack"])
async def test_retired_motion_epoch_rejects_old_drive_or_receipt(monkeypatch, retire_at):
    """A stale route segment must not survive an authority change at either boundary."""
    monkeypatch.setattr(operations, "monotonic", lambda: 0.0)
    epoch = 1
    admitted_epoch = epoch
    sent = []
    suspended = asyncio.Event()
    release = asyncio.Event()

    def check_authority():
        if epoch != admitted_epoch:
            raise asyncio.CancelledError

    class Head:
        supports_dispatch_check = True

        async def command(self, command, *, dispatch_check):
            if retire_at == "before_send":
                suspended.set()
                await release.wait()
            dispatch_check()
            sent.append(command)
            if retire_at == "before_ack":
                suspended.set()
                await release.wait()
            return {"ok": True, "robot_id": "robot-01", "reply": expected_ack(command)}

    old_command = "drive 20 20 100"
    task = asyncio.create_task(
        dispatch_job_command(Head(), old_command, check_authority, robot_id="robot-01")
    )
    await asyncio.wait_for(suspended.wait(), timeout=1)
    epoch += 1
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1)
    assert sent == ([old_command] if retire_at == "before_ack" else [])


@pytest.mark.asyncio
async def test_coordinator_stop_acknowledges_halt_and_retires_route_before_replacement_goal(
    fleet, tmp_path,
):
    """DRX-1295: STOP halts an in-flight route before replacement navigation on a fresh epoch."""
    from io import BytesIO

    from desk_robot.command_framing import expected_ack
    from desk_robot.route_planner import SafetyEnvelope
    from desk_robot.runtime import Runtime
    from desk_robot.spatial_grid import RangeCellBatch
    from PIL import Image

    jpeg_out = BytesIO()
    Image.new("RGB", (640, 480)).save(jpeg_out, format="JPEG")
    valid_jpeg = jpeg_out.getvalue()

    segment_drive_done = asyncio.Event()
    pose_after_drive_entered = asyncio.Event()
    release_late_pose = asyncio.Event()

    class ControlledHead:
        def __init__(self, robot_id: str):
            self.robot_id = robot_id
            self.commands: list[str] = []
            self.armed = False
            self.body_boot = 7
            self.origin = 11
            self.head_boot = 21
            self.pose_seq = 0
            self.sample_us = 0
            self.x_mm = 0
            self.phase = "first_route"

        async def status(self):
            return {
                "robot_id": self.robot_id,
                "backend": "stepper_28byj48",
                "armed": self.armed,
                "watchdog_ms": 500,
                "safety": {"required": True, "ready": True, "fault": "none"},
                "ranges": {
                    "present_mask": 31, "valid_mask": 31,
                    "mm": [50, 50, 50, 50, 700], "age_ms": [5, 5, 5, 5, 5],
                },
                "imu": {
                    "family": 1, "boot_id": self.body_boot, "valid": True,
                    "age_ms": 10, "acc": [0, 0, 16384], "gyro": [0, 0, 0],
                },
                "touch": {"active": False},
            }

        async def pose_status(self):
            if self.phase == "first_route" and segment_drive_done.is_set():
                pose_after_drive_entered.set()
                await release_late_pose.wait()
            self.pose_seq += 1
            self.sample_us += 25_000
            return {
                "robot_id": self.robot_id, "v": 2,
                "heading_quality": "valid", "xy_quality": "valid", "quality": "valid",
                "body_boot": self.body_boot, "origin": self.origin, "head_boot": self.head_boot,
                "seq": self.pose_seq, "sample_us": self.sample_us,
                "x_mm": self.x_mm, "y_mm": 0, "yaw_mrad": 0,
            }

        async def snapshot(self):
            return valid_jpeg

        async def command(self, cmd: str):
            self.commands.append(cmd)
            if cmd == "arm":
                self.armed = True
            elif cmd == "halt":
                self.armed = False
            elif cmd.startswith("drive "):
                self.x_mm += 20
                if self.phase == "first_route":
                    segment_drive_done.set()
            return {"ok": True, "robot_id": self.robot_id, "reply": expected_ack(cmd)}

    fleet.memory_dir = tmp_path / "memory"
    fleet.trials_file = tmp_path / "trials.jsonl"
    robot = fleet.robots[0]
    robot.spatial_navigation_qualified = True
    robot.motion_enabled = True
    rt = Runtime(fleet)
    head = ControlledHead("robot-01")
    rt.coordinator.heads["robot-01"] = head
    rt.pet.heads["robot-01"] = head

    envelope = SafetyEnvelope(
        footprint_radius_mm=3, localization_error_mm=2,
        stopping_margin_mm=2, swept_turn_radius_mm=15, geometry_qualified=True,
    )

    def _seed_grid(anchor_id: str) -> None:
        rt.spatial.bind_qualified_grid(
            "robot-01",
            body_boot=head.body_boot,
            origin_id=str(head.origin),
            anchor_id=anchor_id,
            calibration_id="cal-1",
            camera_boot=head.head_boot,
            width=8,
            height=8,
            envelope=envelope,
            ttl_us=5_000_000,
            anchored=True,
        )
        cells = tuple((x, y) for y in range(8) for x in range(8))
        now_us = rt.spatial.now_us()
        epoch = rt.spatial.state("robot-01").epoch
        for kind, lane in (("floor_supported", 0), ("obstacle_clear", 4)):
            rt.spatial.record_range_batch(
                "robot-01",
                RangeCellBatch(
                    robot_id="robot-01",
                    body_boot=head.body_boot,
                    origin_id=str(head.origin),
                    epoch=epoch,
                    calibration_id="cal-1",
                    kind=kind,
                    lane=lane,
                    sequence=1,
                    sample_us=100_000,
                    received_us=now_us,
                    geometry_qualified=True,
                    cells=cells,
                ),
                now_us=now_us,
            )

    try:
        _seed_grid("tag-1")
        epoch_v1 = rt.spatial.state("robot-01").epoch
        await rt.coordinator.operator_arm("robot-01")
        old_job = rt.coordinator.navigate("robot-01", goal=(5, 2), start=(2, 2), heading=0)

        await asyncio.wait_for(pose_after_drive_entered.wait(), timeout=5)
        await rt.coordinator.stop("robot-01")
        halt_index = len(head.commands) - 1
        assert head.commands[halt_index] == "halt"
        assert head.armed is False
        assert "robot-01" not in rt.coordinator.permits

        # Releasing any late waiter from the retired route cannot emit drives or win status.
        release_late_pose.set()
        await asyncio.wait_for(rt.coordinator.tasks[old_job.id], timeout=5)
        assert old_job.state == "cancelled"
        assert old_job.result is None
        assert len(head.commands) == halt_index + 1

        # Re-anchor localization on a fresh epoch before submitting a replacement goal.
        head.phase = "replacement_route"
        head.origin += 1
        with pytest.raises(Exception, match="origin"):
            rt.spatial.observe_pose("robot-01", await head.pose_status())
        _seed_grid("tag-2")
        epoch_v2 = rt.spatial.state("robot-01").epoch
        assert epoch_v2 > epoch_v1

        await rt.coordinator.operator_arm("robot-01")
        new_job = rt.coordinator.navigate("robot-01", goal=(4, 2), start=(2, 2), heading=0)
        await asyncio.wait_for(rt.coordinator.tasks[new_job.id], timeout=5)
        assert new_job.state == "succeeded"
        assert new_job.result["status"] == "waypoint_reached"
        assert new_job.result["arrived"] is True
        assert new_job.result["final_cell"] == (4, 2)
        assert new_job.result["physical_acceptance_pass"] is False
        post_halt_cmds = head.commands[halt_index + 1 :]
        assert post_halt_cmds[0] == "arm"
        assert any(cmd.startswith("drive ") for cmd in post_halt_cmds)
        assert old_job.state == "cancelled"
    finally:
        release_late_pose.set()
        await rt.close()
