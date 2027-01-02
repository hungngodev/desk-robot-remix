import asyncio
import time
from types import SimpleNamespace

import pytest
from desk_robot.controller import Coordinator, Job, OperationError
from desk_robot.simulator import SimulatedHead, SimulationVision


@pytest.fixture(autouse=True)
def selected_motor_backend_for_host_tests(settings):
    # Host fakes simulate a builder who verified the assembled motor driver.
    # Production config deliberately defaults to no motor profile grant.
    for robot in settings.robots:
        robot.motor_backend = "stepper_28byj48"


def make(settings):
    head = SimulatedHead("robot-01")
    heads = {"robot-01": head, "robot-02": SimulatedHead("robot-02")}
    return Coordinator(settings, heads, SimulationVision()), head


async def test_slow_pickup_visual_result_expires_without_motion(settings):
    """A correct but old YOLO box cannot become a fresh motor decision."""
    from desk_robot.calibration import Calibration
    from desk_robot.vision import Detection

    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    c, head = make(settings)
    jpeg = await head.snapshot()
    c.multimodal = SimpleNamespace(
        settings=settings,
        stream_owns_camera=lambda _id: True,
        motion_camera_scope=lambda _: lambda: True,
        status=lambda _id: {"camera_stream_connected": True},
        hub=SimpleNamespace(frames={"robot-01": [SimpleNamespace(
            source="proactive", jpeg=jpeg, received_at=time.monotonic()
        )]}),
    )

    class DelayedDetection:
        async def detect(self, jpeg, target):
            await asyncio.sleep(2.05)
            return [Detection(target, 0.99, (50.0, 50.0, 70.0, 70.0))]

    c.vision = DelayedDetection()
    calibration = Calibration.load(settings.robots[0].calibration)
    try:
        with pytest.raises(OperationError, match="visual evidence expired"):
            await c._observe("robot-01", "key", calibration)
        assert not any(cmd.startswith(("drive ", "grip ", "lift "))
                       for cmd in head.commands)
    finally:
        await c.close()


async def test_permit_is_operator_only_one_use_per_robot(settings):
    c, head = make(settings)
    try:
        with pytest.raises(OperationError, match="permit"):
            c.manual("robot-01", "drive 20 20 100")
        permit = await c.operator_arm("robot-01")
        assert not permit["physical_armed"] and head.commands == []
        with pytest.raises(OperationError, match="permit"):
            c.manual("robot-02", "drive 20 20 100")
        job = c.manual("robot-01", "drive 20 20 100")
        await c.tasks[job.id]
        assert job.state == "succeeded"
        assert head.commands[0] == "armdrive" and head.commands[-1] == "halt"
        assert head.commands.count("drive 20 20 100") == 1
        with pytest.raises(OperationError, match="permit"):
            c.manual("robot-01", "drive 20 20 100")
    finally:
        await c.close()


async def test_two_argument_drive_uses_firmware_default_duration(settings):
    c, head = make(settings)
    try:
        await c.operator_arm("robot-01")
        job = c.manual("robot-01", "drive 20 20")
        await c.tasks[job.id]
        assert job.state == "succeeded", job.error
        assert head.commands.count("drive 20 20") == 1
        assert head.commands[-1] == "halt"
        # This was once a post-command IndexError in the Mac coordinator.
        assert not any("IndexError" in event for event in job.events)
    finally:
        await c.close()


async def test_permit_expiry_motion_default_and_simulation_calibration(settings):
    c, head = make(settings)
    settings.robots[0].motion_enabled = False
    with pytest.raises(OperationError, match="motion_enabled"):
        await c.operator_arm("robot-01")
    settings.robots[0].motion_enabled = True
    c.permits["robot-01"] = time.monotonic() - 1
    with pytest.raises(OperationError, match="expired"):
        c.manual("robot-01", "lift 90")
    settings.mode = "hardware"
    with pytest.raises(OperationError, match="Simulation calibration"):
        c.pickup("robot-01", "key")
    assert head.commands == []


async def test_hardware_pickup_rejects_foreign_calibration_before_job(settings, tmp_path):
    import json

    data = json.loads(settings.robots[0].calibration.read_text())
    data.update(
        simulation_only=False, robot_id="robot-01", hold_seconds=3,
        grip_force_delta_raw=100, grip_force_limit_raw=500,
        pickup_floor_clearance_mm=0.25,
    )
    first = tmp_path / "unit-a.json"
    first.write_text(json.dumps(data))
    second = tmp_path / "unit-b.json"
    second.write_bytes(first.read_bytes())
    settings.robots[0].calibration = first
    settings.robots[1].calibration = second
    settings.mode = "hardware"
    c, head = make(settings)
    try:
        with pytest.raises(ValueError, match="does not match"):
            c.pickup("robot-02", "key")
        assert not c.jobs
        assert not head.commands
        assert not c.heads["robot-02"].commands
    finally:
        await c.close()


@pytest.mark.parametrize("failure", ["drive", "keepalive"])
async def test_uncertain_commands_not_retried_and_stop_finally(settings, failure):
    c, head = make(settings)
    head.fail_command = failure
    try:
        await c.operator_arm("robot-01")
        job = c.manual("robot-01", "drive 20 20 100")
        await c.tasks[job.id]
        assert job.state == "failed"
        assert head.commands[-1] == "halt"
        assert head.commands.count("drive 20 20 100") <= 1
    finally:
        await c.close()


@pytest.mark.parametrize("failure", ["drive", "keepalive"])
async def test_failed_motion_retires_deferred_request_after_halt_recovery(settings, failure):
    c, head = make(settings)
    robot_id = "robot-01"
    try:
        await c.operator_arm(robot_id)
        c.set_voice_state(active_robots={"robot-02"})
        request = c.defer_motion(
            robot_id, "manual",
            submit_fn=lambda: c.manual(robot_id, "drive 10 10 100"),
        )
        c.set_voice_state(active_robots=set())
        # A new explicit operation can win the fleet owner before the
        # deferred dispatcher runs. Its link failure must retire old intent.
        await c.operator_arm(robot_id)
        head.fail_command = failure
        job = c.manual(robot_id, "drive 20 20 100")
        await c.tasks[job.id]
        assert job.state == "failed"
        assert head.commands[-1] == "halt"
        assert request.state == "discarded"
        assert request.job_id is None
        head.fail_command = None
        assert await c.dispatch_next_deferred() is None
        assert "drive 10 10 100" not in head.commands
        assert len(c.jobs) == 1
    finally:
        await c.close()


async def test_cancel_queued_job_can_enable_next_job(settings):
    c, head = make(settings)
    try:
        await c.operator_arm("robot-01")
        job = c.manual("robot-01", "lift 110")
        await c.stop("robot-01")
        assert job.state == "cancelled"
        await c.operator_arm("robot-01")
        next_job = c.manual("robot-01", "drive 0 0 1")
        await c.tasks[next_job.id]
        assert next_job.state == "succeeded"
    finally:
        await c.close()


@pytest.mark.parametrize(("component_timeout", "reason"), [
    (None, "Motion job exceeded the configured time limit"),
    ("", "TimeoutError"),
    ("Lift adapter deadline", "Lift adapter deadline"),
])
async def test_deadline_cancels_work_and_stop(settings, monkeypatch, component_timeout, reason):
    settings.max_job_seconds = 1
    c, head = make(settings)
    if component_timeout is not None:
        command = head.command

        async def fail_lift(command_text, **kwargs):
            if command_text == "lift 110":
                raise TimeoutError(component_timeout)
            return await command(command_text, **kwargs)

        monkeypatch.setattr(head, "command", fail_lift)
    try:
        await c.operator_arm("robot-01")
        job = c.manual("robot-01", "lift 110")
        await c.tasks[job.id]
        assert job.state == "failed" and head.commands[-1] == "halt"
        assert job.result is None and job.error == reason
    finally:
        await c.close()


async def test_simulated_closed_loop_pickup_is_not_acceptance(settings):
    c, head = make(settings)
    try:
        await c.operator_arm("robot-01")
        job = c.pickup("robot-01", "key")
        await c.tasks[job.id]
        assert job.state == "succeeded", job.error
        assert job.result["visually_verified"]
        assert job.result["placed_visually_verified"]
        assert job.result["physical_acceptance_pass"] is False
        assert any(s.startswith("drive ") for s in head.commands)
        assert head.commands.count("grip 60") == 2  # initial opening and final release
        assert head.commands.count("lift 110") == 2  # held object, then jaw withdrawal
        assert head.commands.index("grip 110") < head.commands.index("lift 110")
        assert head.commands[-1] == "halt"
    finally:
        await c.close()


@pytest.mark.parametrize("fault", ["lost", "camera", "not_lifted"])
async def test_pickup_failures_stop(settings, fault):
    c, head = make(settings)
    if fault == "lost":
        head.show_target = False
    elif fault == "camera":
        head.fail_snapshot = True
    else:
        original = head.command

        async def no_lift(command):
            result = await original(command)
            head.lifted = False
            return result

        head.command = no_lift
    try:
        await c.operator_arm("robot-01")
        job = c.pickup("robot-01", "candy")
        await c.tasks[job.id]
        assert job.state == "failed" and head.commands[-1] == "halt"
        assert job.result is None
    finally:
        await c.close()


@pytest.mark.parametrize("fault", ["vanished_on_release", "stuck_in_jaws"])
async def test_pickup_does_not_report_success_without_verified_placement(settings, fault):
    c, head = make(settings)
    original = head.command
    openings = 0

    async def faulty_placement(command):
        nonlocal openings
        result = await original(command)
        if command == "grip 60":
            openings += 1
            if openings == 2 and fault == "vanished_on_release":
                head.show_target = False
        if command == "lift 110" and openings == 2 and fault == "stuck_in_jaws":
            head.lifted = True
        return result

    head.command = faulty_placement
    try:
        await c.operator_arm("robot-01")
        job = c.pickup("robot-01", "key")
        await c.tasks[job.id]
        assert openings == 2, job.error
        assert job.state == "failed"
        if fault == "vanished_on_release":
            assert "Lost or ambiguous target" in job.error
        else:
            assert "Placement unverified: object not stable on calibrated ground" in job.error
        assert job.result is None
        assert head.commands[-1] == "halt"
    finally:
        await c.close()


async def test_real_pickup_rejects_sub_three_second_hold(settings, tmp_path):
    import json

    original = settings.robots[0].calibration.read_text()
    config = json.loads(original)
    config["simulation_only"] = False
    config["robot_id"] = "robot-01"
    config["hold_seconds"] = 0.5
    measured = tmp_path / "measured.json"
    measured.write_text(json.dumps(config))
    settings.mode = "hardware"
    settings.robots[0].calibration = measured
    c, head = make(settings)
    try:
        # Pickup validates physical hold time before consuming a motion permit,
        # so no synthetic body preflight or arm is needed for this rejection.
        with pytest.raises(OperationError, match="three seconds"):
            c.pickup("robot-01", "key")
        assert head.commands == []
    finally:
        await c.close()


@pytest.mark.parametrize("mode", ["simulation", "hardware"])
async def test_color_cannot_downgrade_to_category_on_unsupported_camera(settings, mode):
    settings.mode = mode
    c, head = make(settings)
    try:
        with pytest.raises(OperationError, match="interactive"):
            await c.pickup_async("robot-01", "key", color="red")
        assert not head.commands and not c.jobs
    finally:
        await c.close()


@pytest.mark.parametrize("target", ["key", "candy", "coin", "card"])
async def test_pickup_refuses_unqualified_floor_clearance_before_motion(settings, tmp_path, target):
    import json

    config = json.loads(settings.robots[0].calibration.read_text())
    config.update(
        measured=True, simulation_only=False, hold_seconds=3, robot_id="robot-01",
        grip_force_delta_raw=100, grip_force_limit_raw=500,
    )
    measured = tmp_path / "uncleared.json"
    measured.write_text(json.dumps(config))
    settings.mode = "hardware"
    settings.robots[0].calibration = measured
    c, head = make(settings)
    try:
        reason = "floor clearance" if target in {"key", "candy"} else "key or candy"
        with pytest.raises(OperationError, match=reason):
            c.pickup("robot-01", target)
        assert not head.commands
    finally:
        await c.close()


async def test_emergency_stop_reaches_body_before_blocking_job_cleanup(settings):
    from desk_robot.controller import Job

    c, head = make(settings)
    stalled = asyncio.Event()
    entered = asyncio.Event()
    stop_sent = asyncio.Event()

    class ObservedHead(SimulatedHead):
        async def command(self, command):
            if command == "halt":
                stop_sent.set()
            return await super().command(command)

    c.heads["robot-01"] = ObservedHead("robot-01")

    async def cannot_cancel_quickly():
        entered.set()
        try:
            await asyncio.sleep(99)
        except asyncio.CancelledError:
            await stalled.wait()

    task = asyncio.create_task(cannot_cancel_quickly())
    job = Job("blocked-cleanup", "robot-01", "exploration", state="running")
    c.jobs[job.id], c.tasks[job.id] = job, task
    await asyncio.wait_for(entered.wait(), timeout=0.3)
    stopping = asyncio.create_task(c.stop("robot-01"))
    try:
        await asyncio.wait_for(stop_sent.wait(), timeout=0.2)
        assert not task.done()
        assert "robot-01" not in c.permits
    finally:
        stalled.set()
        await asyncio.wait_for(stopping, timeout=1)
        await c.close()
    assert job.state == "cancelled"


async def test_stop_keeps_peer_and_completed_jobs_untouched(settings):
    c, _ = make(settings)

    async def wait():
        await asyncio.Event().wait()

    active = asyncio.create_task(wait())
    peer = asyncio.create_task(wait())
    completed = asyncio.create_task(asyncio.sleep(0))
    await completed
    for jid, rid, state, task in (
        ("active", "robot-01", "running", active),
        ("peer", "robot-02", "running", peer),
        ("completed", "robot-01", "succeeded", completed),
    ):
        c.jobs[jid] = Job(jid, rid, "manual", state=state)
        c.tasks[jid] = task
    try:
        assert (await c.stop("robot-01"))["ok"] is True
        assert active.cancelled()
        assert c.jobs["active"].state == "cancelled"
        assert not peer.done()
        assert c.jobs["peer"].state == "running"
        assert c.jobs["completed"].state == "succeeded"
        assert c.jobs["completed"].error is None
    finally:
        await c.close()


async def test_cancel_running_job_stops_and_ends_keepalive(settings):
    c, head = make(settings)
    try:
        await c.operator_arm("robot-01")
        job = c.manual("robot-01", "lift 110")
        await asyncio.sleep(0.05)
        await c.stop("robot-01")
        assert job.state == "cancelled"
        count = len(head.commands)
        await asyncio.sleep(0.15)
        assert len(head.commands) == count
    finally:
        await c.close()

class HardwareStatusHead(SimulatedHead):
    """A simulated status transport, never a physical sensor or safety proof."""

    def __init__(self, robot_id):
        super().__init__(robot_id)
        self.body_status = {
            "robot_id": robot_id,
            "backend": "stepper_28byj48",
            "armed": False,
            "servo": {
                "lift": 90, "grip": 90, "lift_target": 90, "grip_target": 90,
                "settled": True, "attached": False, "position_source": "commanded",
            },
            "imu": {"family": 1, "gyro_id": 212, "aux_id": 73, "valid": True,
                    "acc": [0, 0, 16384], "gyro": [0, 0, 0], "age_ms": 20},
            "touch": {"active": False, "count": 0},
            "safety": {"required": True, "ready": True, "fault": "none"},
            "ranges": {
                "mm": [50, 50, 50, 50, 200],
                "age_ms": [10, 10, 10, 10, 10],
                "present_mask": 31,
                "valid_mask": 31,
            },
        }

    async def status(self):
        return self.body_status


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("backend", "dc_pwm"),
        ("robot_id", "robot-02"),
        ("armed", True),
        ("imu", {"family": 0, "valid": True, "acc": [0, 0, 16384],
                 "gyro": [0, 0, 0], "age_ms": 0}),
        ("imu", {"family": 1, "valid": False, "acc": [0, 0, 16384],
                 "gyro": [0, 0, 0], "age_ms": 0}),
        ("imu", {"family": 1, "valid": True, "acc": [0, 0, 16384],
                 "gyro": [0, 0, 0], "age_ms": 201}),
        ("imu", {"family": 1, "valid": True, "acc": [0, 0, 16384],
                 "gyro": [0, 0], "age_ms": 10}),
        ("touch", {"active": True}),
        ("touch", {}),
        ("safety", {"required": True, "ready": False, "fault": "stale_sample"}),
        ("ranges", {}),
        ("ranges", {"mm": [50] * 5, "age_ms": [0] * 5,
                    "present_mask": 31, "valid_mask": True}),
        ("ranges", {"mm": [50] * 5, "age_ms": [0] * 5,
                    "present_mask": 15, "valid_mask": 31}),
        ("ranges", {"mm": [50] * 5, "age_ms": [200] * 5,
                    "present_mask": 31, "valid_mask": 31}),
        ("ranges", {"mm": [0] * 5, "age_ms": [0] * 5,
                    "present_mask": 31, "valid_mask": 31}),
        ("power", {"fuel_valid": True, "cell_mv": 3200, "soc_centi": 400}),
        ("power", {"fuel_valid": True, "cell_mv": 3800, "soc_centi": 200}),
    ],
)
async def test_hardware_enable_fails_closed_on_unqualified_body_status(
    settings, field, replacement
):
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    head.body_status[field] = replacement
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        with pytest.raises(OperationError, match="Hardware preflight"):
            await coordinator.operator_arm("robot-01")
        assert "robot-01" not in coordinator.permits
        assert head.commands == []
    finally:
        await coordinator.close()


@pytest.mark.parametrize("lane", range(5))
@pytest.mark.parametrize("distance", [1, 29, 1301, 8190])
async def test_hardware_range_bounds_reject_contradictory_valid_masks(
    settings, monkeypatch, lane, distance,
):
    monkeypatch.setattr("desk_robot.controller.time", SimpleNamespace(monotonic=lambda: 100.0))
    monkeypatch.setattr("desk_robot.controller.continuous_monotonic", lambda: 100.0)
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    head.body_status["power"] = {
        "fuel_valid": True, "cell_mv": 3800, "soc_centi": 7000,
    }
    head.body_status["ranges"]["mm"][lane] = distance
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        with pytest.raises(OperationError, match="stale or malformed ranging"):
            await coordinator.operator_arm("robot-01")
        assert "robot-01" not in coordinator.permits
        assert not head.commands
        head.body_status["armed"] = True
        with pytest.raises(OperationError, match="local sensor or corridor"):
            await coordinator._assert_armed_health("robot-01")
    finally:
        await coordinator.close()


@pytest.mark.parametrize(("lane", "distance", "accepted"), [
    (0, 30, True),
    (1, 30, True),
    (2, 30, True),
    (3, 30, True),
    (4, 30, False),
    (4, 31, True),
])
async def test_hardware_lane4_rejects_30mm_while_floor_lanes_accept_30mm(
    settings, lane, distance, accepted,
):
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    head.body_status["power"] = {
        "fuel_valid": True, "cell_mv": 3800, "soc_centi": 7000,
    }
    head.body_status["ranges"]["mm"] = [50, 50, 50, 50, 260]
    head.body_status["ranges"]["mm"][lane] = distance
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        if accepted:
            permit = await coordinator.operator_arm("robot-01")
            assert permit["operator_permit"] is True
            head.body_status["armed"] = True
            assert await coordinator._assert_armed_health(
                "robot-01", require_front_clearance=False,
            )
        else:
            with pytest.raises(OperationError, match="stale or malformed ranging"):
                await coordinator.operator_arm("robot-01")
            assert "robot-01" not in coordinator.permits
            assert not head.commands
            head.body_status["armed"] = True
            for clearance in (False, True):
                with pytest.raises(OperationError, match="local sensor or corridor"):
                    await coordinator._assert_armed_health(
                        "robot-01", require_front_clearance=clearance,
                    )
    finally:
        await coordinator.close()


@pytest.mark.parametrize("power", [
    {"fuel_valid": True, "cell_mv": "0", "soc_centi": None},
    {"fuel_valid": True, "cell_mv": True, "soc_centi": 7000},
    {"fuel_valid": True, "cell_mv": 3800, "soc_centi": False},
    {"fuel_valid": True, "cell_mv": None, "soc_centi": 7000},
    {"fuel_valid": True, "cell_mv": 3800},
    {"fuel_valid": True, "soc_centi": 7000},
    {"fuel_valid": True, "cell_mv": 2499, "soc_centi": 7000},
    {"fuel_valid": True, "cell_mv": 4501, "soc_centi": 7000},
    {"fuel_valid": True, "cell_mv": 3800, "soc_centi": -1},
    {"fuel_valid": True, "cell_mv": 3800, "soc_centi": 10001},
    {"fuel_valid": "true", "cell_mv": 3800, "soc_centi": 7000},
    {"cell_mv": 3800, "soc_centi": 7000},
    "unexpected string",
])
async def test_valid_claimed_fuel_requires_typed_physical_range_in_both_paths(
    settings, power,
):
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    head.body_status["power"] = power
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        with pytest.raises(OperationError, match="Hardware preflight: malformed battery"):
            await coordinator.operator_arm("robot-01")
        assert coordinator.permits.get("robot-01") is None
        assert not head.commands
        head.body_status["armed"] = True
        with pytest.raises(OperationError, match="Operation blocked: malformed battery"):
            await coordinator._assert_armed_health("robot-01")
    finally:
        await coordinator.close()


@pytest.mark.parametrize("power", [
    {"fuel_valid": False},
    {"fuel_valid": True, "cell_mv": 3800, "soc_centi": 7000},
])
async def test_optional_unavailable_or_healthy_fuel_keeps_existing_arming_path(
    settings, power,
):
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    head.body_status["power"] = power
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        permit = await coordinator.operator_arm("robot-01")
        assert permit["operator_permit"] is True
        head.body_status["armed"] = True
        assert await coordinator._assert_armed_health("robot-01")
    finally:
        await coordinator.close()


async def test_hardware_running_health_rejects_depleted_battery(settings):
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    head.body_status["armed"] = True
    head.body_status["power"] = {"fuel_valid": True, "cell_mv": 3200, "soc_centi": 500}
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        with pytest.raises(OperationError, match="battery depleted"):
            await coordinator._assert_armed_health("robot-01")
    finally:
        await coordinator.close()





async def test_full_guarded_dc_path_is_not_confused_with_unprotected_pwm(settings):
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    head.body_status["backend"] = "dc_pwm_guarded"
    settings.robots[0].motor_backend = "dc_pwm_guarded"
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        permit = await coordinator.operator_arm("robot-01")
        assert permit["operator_permit"] is True
        assert not head.commands
        # Real sensor fault still refuses the same guarded DC backend.
        head.body_status["safety"]["ready"] = False
        with pytest.raises(OperationError, match="Hardware preflight"):
            await coordinator.operator_arm("robot-01")
        assert not head.commands
        assert coordinator.permits.get("robot-01") is None
    finally:
        await coordinator.close()

async def test_hardware_motion_requires_new_safety_status_at_execution(settings):
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        permit = await coordinator.operator_arm("robot-01")
        assert permit["operator_permit"] and head.commands == []
        # Touch happens after the operator allows the job but before it runs.
        head.body_status["touch"]["active"] = True
        job = coordinator.manual("robot-01", "drive 20 20 100")
        await coordinator.tasks[job.id]
        assert job.state == "failed"
        assert "Hardware preflight" in job.error
        assert not {"arm", "armdrive"}.intersection(head.commands)
        assert not any(cmd.startswith("drive") for cmd in head.commands)
        assert head.commands[-1] == "halt"
        assert "robot-01" not in coordinator.permits
    finally:
        await coordinator.close()


async def test_hardware_motion_permitted_only_when_all_status_fields_clear(settings):
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        await coordinator.operator_arm("robot-01")
        job = coordinator.manual("robot-01", "drive 0 0 10")
        await coordinator.tasks[job.id]
        assert job.state == "succeeded", job.error
        assert head.commands[0] == "armdrive"
        assert head.commands[-1] == "halt"
        assert head.commands.count("drive 0 0 10") == 1
    finally:
        await coordinator.close()


async def test_exploration_persists_under_one_permit_until_explicit_stop(settings):
    c, head = make(settings)
    settings.max_job_seconds = 1
    try:
        with pytest.raises(OperationError, match="permit"):
            c.explore("robot-01")
        await c.operator_arm("robot-01")
        job = c.explore("robot-01")
        async with asyncio.timeout(4):
            while head.commands.count("drive 20 20 100") < 3:
                await asyncio.sleep(.01)
        assert job.state == "running"
        async with asyncio.timeout(2):
            while head.commands.count("stop") < 3:
                await asyncio.sleep(.01)
        assert head.commands.count("stop") >= 3
        assert head.commands.count("armdrive") == 1
        assert c.tasks[job.id].done() is False
        await c.stop("robot-01")
        assert job.state == "cancelled"
        assert head.commands[-1] == "halt"
        assert c.permits.get("robot-01") is None
    finally:
        await c.close()


async def test_exploration_session_survives_301_seconds(settings, monkeypatch):
    """B015: the one-use admission grant is not a running session deadline."""
    c, head = make(settings)
    settings.max_job_seconds = 1
    started = asyncio.Event()

    async def hold_exploration(_job):
        started.set()
        await asyncio.Future()

    async def hold_transport(*_args):
        await asyncio.Future()

    # Isolate the outer job deadline from the independent keepalive and
    # camera IO deadlines, exercised by the other exploration regressions.
    monkeypatch.setattr(c, "_explore", hold_exploration)
    monkeypatch.setattr(c, "_keepalive", hold_transport)
    monkeypatch.setattr(c, "_watch_keepalive", hold_transport)
    try:
        await c.operator_arm("robot-01")
        job = c.explore("robot-01")
        await asyncio.wait_for(started.wait(), timeout=2)
        loop = asyncio.get_running_loop()
        real_time = loop.time
        with monkeypatch.context() as clock:
            clock.setattr(loop, "time", lambda: real_time() + 301)
            # Let due event-loop timers and cancellation callbacks run.
            await asyncio.sleep(0.01)
            assert job.state == "running"
            assert not c.tasks[job.id].done()
            assert head.commands.count("armdrive") == 1
            assert "robot-01" not in c.permits
            await c.stop("robot-01")
            assert job.state == "cancelled"
            assert head.commands[-1] == "halt"
    finally:
        await c.close()


async def test_authenticated_human_preempts_running_exploration_without_rearming(settings):
    c, head = make(settings)
    try:
        await c.operator_arm("robot-01")
        historical = c.explore("robot-01")
        await c.stop("robot-01")
        historical_receipt = historical.data()
        assert historical_receipt["state"] == "cancelled"

        prior_pulses = head.commands.count("drive 20 20 100")
        await c.operator_arm("robot-01")
        job = c.explore("robot-01")
        async with asyncio.timeout(3):
            while head.commands.count("drive 20 20 100") == prior_pulses:
                await asyncio.sleep(0.01)
        stopped = await c.stop_active_exploration()
        assert stopped == ("robot-01",)
        assert historical.data() == historical_receipt
        assert job.state in {"cancelled", "failed"}
        assert c.permits.get("robot-01") is None
        assert head.commands[-1] == "halt"
        assert any("preempted by live human" in event for event in job.events)
        before = head.commands.count("drive 20 20 100")
        await asyncio.sleep(0.2)
        assert head.commands.count("drive 20 20 100") == before
        # A repeated VAD event must not send another motor command.
        previous_count = len(head.commands)
        assert await c.stop_active_exploration() == ()
        assert len(head.commands) == previous_count
    finally:
        await c.close()


@pytest.mark.parametrize("pulse", [0, 1])
@pytest.mark.parametrize(
    ("fence", "message"),
    [
        ("voice", "Voice priority"),
        ("disabled", "motion_enabled=false"),
        ("dock", "seated or powered on dock"),
        ("job", "job no longer owns motion"),
    ],
)
async def test_exploration_rechecks_motion_authority_after_health_io(
    settings, pulse, fence, message, simulated_motion_clock,
):
    c, head = make(settings)
    started, resume = asyncio.Event(), asyncio.Event()
    original_health = c._assert_armed_health
    health_reads = 0

    async def gated_health(robot_id, *, require_front_clearance=False):
        nonlocal health_reads
        health_reads += 1
        result = await original_health(
            robot_id, require_front_clearance=require_front_clearance,
        )
        if health_reads == 2 * (pulse + 1):
            started.set()
            await resume.wait()
        return result

    c._assert_armed_health = gated_health
    try:
        await c.operator_arm("robot-01")
        job = c.explore("robot-01")
        await asyncio.wait_for(started.wait(), timeout=3)
        assert head.commands.count("drive 20 20 100") == pulse
        # Exercise the synchronous authority fence before any separately
        # scheduled STOP/cancellation can reach this suspended operation.
        if fence == "voice":
            c.set_voice_state(active_robots={"robot-02"})
        elif fence == "disabled":
            settings.robots[0].motion_enabled = False
        elif fence == "dock":
            c._dock_charging_inhibited = {"robot-01": True}
        else:
            job.state = "cancelled"
        resume.set()
        await asyncio.wait_for(c.tasks[job.id], timeout=3)
        assert job.state == "failed"
        assert message in job.error
        assert head.commands.count("drive 20 20 100") == pulse
        assert head.commands.count("armdrive") == 1
        assert head.commands[-1] == "halt"
        assert c._fleet_motion_owner is None
    finally:
        resume.set()
        await c.close()


async def test_human_voice_roaming_stop_does_not_cancel_manual_gripper(settings):
    c, head = make(settings)
    try:
        await c.operator_arm("robot-01")
        job = c.manual("robot-01", "grip 90")
        async with asyncio.timeout(1):
            while job.state == "queued":
                await asyncio.sleep(0)
        assert job.state == "running"
        commands_before = list(head.commands)
        assert await c.stop_active_exploration() == ()
        assert head.commands == commands_before
        assert job.state == "running"
    finally:
        await c.close()


async def test_voice_roaming_stop_fault_remains_unconfirmed(settings):
    c, head = make(settings)
    try:
        await c.operator_arm("robot-01")
        job = c.explore("robot-01")
        async with asyncio.timeout(3):
            while head.commands.count("drive 20 20 100") == 0:
                await asyncio.sleep(0.01)
        head.fail_command = "halt"
        with pytest.raises(OperationError, match="STOP unconfirmed"):
            await c.stop_active_exploration()
        assert any("preempted by live human" in event for event in job.events)
        # Never claim a successful physical stop when the transport ACK failed.
    finally:
        head.fail_command = None
        await c.close()


async def test_exploration_drops_on_body_disarm_and_never_rearms(settings):
    c, head = make(settings)
    await c.operator_arm("robot-01")
    original = head.status
    calls = 0
    async def status():
        nonlocal calls
        calls += 1
        data = await original()
        if calls >= 2:
            data["armed"] = False
        return data
    head.status = status
    try:
        job = c.explore("robot-01")
        await asyncio.wait_for(c.tasks[job.id], 4)
        assert job.state == "failed"
        assert "disarmed" in job.error
        assert head.commands.count("armdrive") == 1
        assert head.commands[-1] == "halt"
    finally:
        await c.close()


async def test_exploration_rechecks_body_after_slow_camera_before_drive(settings):
    """A new cliff fault after a JPEG must stop the robot without a pulse."""
    c, head = make(settings)
    old_snapshot = head.snapshot

    async def disarm_during_camera():
        image = await old_snapshot()
        head.armed = False
        return image

    head.snapshot = disarm_during_camera
    try:
        await c.operator_arm("robot-01")
        job = c.explore("robot-01")
        await asyncio.wait_for(c.tasks[job.id], timeout=4)
        assert job.state == "failed"
        assert "disarmed" in job.error
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
        assert head.commands[-1] == "halt"
    finally:
        await c.close()


async def test_exploration_camera_hang_expires_before_any_drive(settings):
    c, head = make(settings)

    async def hung_camera():
        await asyncio.sleep(30)

    head.snapshot = hung_camera
    try:
        await c.operator_arm("robot-01")
        job = c.explore("robot-01")
        await asyncio.wait_for(c.tasks[job.id], timeout=4)
        assert job.state == "failed"
        assert "timeout" in (job.error or "").lower()
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
        assert head.commands[-1] == "halt"
    finally:
        await c.close()


async def test_hardware_exploration_requires_real_swept_path_qualification(settings):
    c, head = make(settings)
    settings.mode = "hardware"
    try:
        with pytest.raises(OperationError, match="Operator permit missing or expired"):
            c.explore("robot-01")
        assert head.commands == []
    finally:
        await c.close()


async def test_pickup_cancels_before_grip_when_body_loses_arm_mid_alignment(settings):
    c, head = make(settings)
    original = head.status
    polls = 0
    async def fail_status():
        nonlocal polls
        polls += 1
        status = await original()
        if polls >= 3:
            status["armed"] = False
        return status
    head.status = fail_status
    try:
        await c.operator_arm("robot-01")
        job = c.pickup("robot-01", "key")
        await asyncio.wait_for(c.tasks[job.id], 5)
        assert job.state == "failed" and "disarmed" in job.error
        assert "grip 110" not in head.commands
        assert head.commands[-1] == "halt"
        assert head.commands.count("arm") == 1
    finally:
        await c.close()


async def test_shared_body_armed_health_checks_do_not_assume_front_camera_safety(settings):
    c, head = make(settings)
    settings.mode = "hardware"
    try:
        head.armed = True
        head.last_control = time.monotonic()
        async def status():
            return {
                "robot_id": "robot-01",
                "armed": True,
                "safety": {"required": True, "ready": True, "fault": "none"},
                "ranges": {"mm": [30, 30, 30, 30, 220],
                           "age_ms": [5, 5, 5, 5, 5],
                           "present_mask": 31, "valid_mask": 31},
                "imu": {"valid": True, "age_ms": 30},
                "touch": {"active": False},
            }
        head.status = status
        await c._assert_armed_health("robot-01")  # pickup may face target
        with pytest.raises(OperationError, match="sensor or corridor"):
            await c._assert_armed_health("robot-01", require_front_clearance=True)
        async def fault_status():
            body = await status()
            body["safety"]["fault"] = "front_obstacle"
            return body
        head.status = fault_status
        with pytest.raises(OperationError, match="sensor"):
            await c._assert_armed_health("robot-01")
    finally:
        await c.close()


async def test_pickup_never_drives_using_safety_from_before_slow_vision(settings):
    """Body disarmed during first camera read: no movement based on old status."""
    coordinator, head = make(settings)
    original_snapshot = head.snapshot

    async def loss_during_image():
        image = await original_snapshot()
        # A real WROOM could latch cliff/touch safety during YOLO inference.
        # The mock disarm happens after the previously healthy status check.
        head.armed = False
        return image

    head.snapshot = loss_during_image
    try:
        await coordinator.operator_arm("robot-01")
        job = coordinator.pickup("robot-01", "key")
        await coordinator.tasks[job.id]
        assert job.state == "failed"
        assert job.result is None
        assert all(not command.startswith("drive ") for command in head.commands)
        assert head.commands[-1] == "halt"
    finally:
        await coordinator.close()


async def test_pickup_never_drives_if_wroom_faults_during_object_detector(settings):
    """YOLO inference cannot reuse the safety response from its first frame."""
    c, head = make(settings)
    original_detect = c.vision.detect

    async def disarm_during_detector(image, label):
        result = await original_detect(image, label)
        head.armed = False
        return result

    c.vision.detect = disarm_during_detector
    try:
        await c.operator_arm("robot-01")
        job = c.pickup("robot-01", "candy")
        await c.tasks[job.id]
        assert job.state == "failed"
        assert job.result is None
        assert all(not line.startswith("drive ") for line in head.commands)
        assert head.commands[-1] == "halt"
    finally:
        await c.close()


@pytest.mark.parametrize("bad_frame", [
    None, b"", b"<html>camera unavailable</html>",
    b"\xff\xd8incomplete", b"incomplete\xff\xd9",
    b"\xff\xd8fake but properly delimited\xff\xd9",
    b"\xff\xd8" + b"x" * 512001 + b"\xff\xd9",
])
async def test_exploration_refuses_invalid_camera_before_any_drive(settings, bad_frame):
    c, head = make(settings)

    async def invalid_camera():
        return bad_frame

    head.snapshot = invalid_camera
    try:
        await c.operator_arm("robot-01")
        job = c.explore("robot-01")
        await asyncio.wait_for(c.tasks[job.id], timeout=4)
        assert job.state == "failed"
        assert "invalid JPEG" in (job.error or "")
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
        assert head.commands[-1] == "halt"
    finally:
        await c.close()


async def test_exploration_stops_after_corrupted_post_drive_camera(settings):
    c, head = make(settings)
    original = head.snapshot
    calls = 0

    async def camera_then_corruption():
        nonlocal calls
        calls += 1
        return await original() if calls == 1 else b"<html>camera fault</html>"

    head.snapshot = camera_then_corruption
    try:
        await c.operator_arm("robot-01")
        job = c.explore("robot-01")
        await asyncio.wait_for(c.tasks[job.id], timeout=4)
        assert job.state == "failed"
        assert "invalid JPEG" in (job.error or "")
        assert head.commands.count("drive 20 20 100") == 1
        assert head.commands[-1] == "halt"
    finally:
        await c.close()


@pytest.mark.parametrize("reported_id", [None, "", "robot-02", 1])
async def test_hardware_running_health_rechecks_body_identity(settings, reported_id):
    """A preflight on this robot never authorizes later foreign WROOM status."""
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        head.body_status["armed"] = True
        head.body_status["ranges"]["mm"][4] = 300
        head.body_status["robot_id"] = reported_id
        with pytest.raises(OperationError, match="body identity mismatch"):
            await coordinator._assert_armed_health(
                "robot-01", require_front_clearance=True
            )
        assert head.commands == []
    finally:
        await coordinator.close()


async def test_exploration_rejects_valid_jpeg_with_unusable_dimensions(settings):
    """Even a decodable one pixel image is not a meaningful live camera feed."""
    from io import BytesIO

    from PIL import Image

    image = BytesIO()
    Image.new("RGB", (1, 1), "white").save(image, format="JPEG")
    c, head = make(settings)

    async def tiny_camera():
        return image.getvalue()

    head.snapshot = tiny_camera
    try:
        await c.operator_arm("robot-01")
        job = c.explore("robot-01")
        await asyncio.wait_for(c.tasks[job.id], timeout=4)
        assert job.state == "failed"
        assert "invalid JPEG dimensions" in (job.error or "")
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
        assert head.commands[-1] == "halt"
    finally:
        await c.close()


async def test_motion_camera_validation_timeout_is_not_reported_as_corrupt_jpeg(monkeypatch):
    from desk_robot import controller

    async def timed_out(*args, **kwargs):
        raise TimeoutError("native validation deadline")

    monkeypatch.setattr(controller, "validated_camera_sizes", timed_out)
    with pytest.raises(OperationError, match="Camera JPEG validation timeout"):
        await controller._motion_image_size(b"frame", max_bytes=512000)


@pytest.mark.parametrize("operation", ["explore", "pickup"])
async def test_motion_camera_validation_runs_outside_event_loop(settings, monkeypatch, operation):
    import threading
    from io import BytesIO

    from desk_robot import vision
    from desk_robot.calibration import Calibration
    from PIL import Image

    owner = threading.get_ident()
    decoder_threads = []
    original = vision._open_camera_jpeg

    def record_decoder(*args, **kwargs):
        decoder_threads.append(threading.get_ident())
        return original(*args, **kwargs)

    monkeypatch.setattr(vision, "_open_camera_jpeg", record_decoder)
    output = BytesIO()
    Image.new("RGB", (1, 1), "white").save(output, format="JPEG")
    frame = output.getvalue()
    c, head = make(settings)

    async def tiny_camera():
        return frame

    head.snapshot = tiny_camera
    try:
        if operation == "explore":
            await c.operator_arm("robot-01")
            job = c.explore("robot-01")
            await asyncio.wait_for(c.tasks[job.id], timeout=4)
            assert job.state == "failed"
            assert "invalid JPEG dimensions" in (job.error or "")
        else:
            calibration = Calibration.load(settings.robots[0].calibration)
            with pytest.raises(OperationError, match="resolution differs"):
                await c._observe("robot-01", "key", calibration)
        assert decoder_threads
        assert all(thread != owner for thread in decoder_threads)
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
    finally:
        await c.close()


async def test_exploration_stalled_body_health_times_out_before_motion(settings):
    """Persistent exploration cannot wait indefinitely on a hung status adapter."""
    c, head = make(settings)
    try:
        await c.operator_arm("robot-01")

        async def stalled_status():
            await asyncio.sleep(30)

        head.status = stalled_status
        job = c.explore("robot-01")
        await asyncio.wait_for(c.tasks[job.id], timeout=4)
        assert job.state == "failed"
        assert "timeout" in (job.error or "").lower()
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
        assert head.commands[-1] == "halt"
    finally:
        await c.close()


async def test_unresponsive_body_stop_is_bounded(settings):
    """An operator STOP must not await a hung alternate head forever."""
    c, head = make(settings)
    async def hung_stop(command):
        if command == "halt":
            await asyncio.sleep(30)
        return await original(command)

    original = head.command
    head.command = hung_stop
    try:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(c.stop("robot-01"), timeout=2)
        assert c.permits.get("robot-01") is None
    finally:
        await c.close()


async def test_job_cleanup_stop_timeout_fails_without_false_ack(settings):
    """After command completion, never label an unacknowledged STOP as safe."""
    c, head = make(settings)
    original = head.command
    async def hung_stop(command):
        if command == "halt":
            await asyncio.sleep(30)
        return await original(command)

    head.command = hung_stop
    try:
        await c.operator_arm("robot-01")
        job = c.manual("robot-01", "drive 0 0 10")
        await asyncio.wait_for(c.tasks[job.id], timeout=2)
        assert job.state == "failed"
        assert "STOP failed" in (job.error or "")
        assert not any("stop acknowledged" in event for event in job.events)
        assert head.commands.count("drive 0 0 10") == 1
    finally:
        await c.close()


async def test_cancellation_resistant_stop_returns_before_transport_finishes(settings):
    """STOP timeout stays bounded even if a transport suppresses CancelledError."""
    c, head = make(settings)
    reached = asyncio.Event()
    release = asyncio.Event()
    original = head.command

    async def stubborn_stop(command):
        if command != "halt":
            return await original(command)
        reached.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()
            return {"ok": True, "reply": "OK halt", "robot_id": "robot-01"}

    head.command = stubborn_stop
    try:
        with pytest.raises(TimeoutError, match="STOP transport acknowledgement unconfirmed"):
            await asyncio.wait_for(c.stop("robot-01"), timeout=1.8)
        assert reached.is_set()
        assert not release.is_set()
    finally:
        release.set()
        await asyncio.sleep(0)
        await c.close()


async def test_cleanup_cannot_claim_late_uncertain_stop_ack(settings):
    """A late ACK after timed-out STOP is not successful job cleanup."""
    c, head = make(settings)
    reached = asyncio.Event()
    release = asyncio.Event()
    original = head.command

    async def stubborn_stop(command):
        if command != "halt":
            return await original(command)
        reached.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()
            return {"ok": True, "reply": "OK halt", "robot_id": "robot-01"}

    head.command = stubborn_stop
    try:
        await c.operator_arm("robot-01")
        job = c.manual("robot-01", "drive 0 0 10")
        await asyncio.wait_for(c.tasks[job.id], timeout=1.8)
        assert reached.is_set()
        assert job.state == "failed"
        assert "STOP failed" in (job.error or "")
        assert not any("stop acknowledged" in event for event in job.events)
        release.set()
        await asyncio.sleep(0)
        assert job.state == "failed"
    finally:
        release.set()
        await asyncio.sleep(0)
        await c.close()


async def test_exploration_inflight_stop_timeout_aborts_before_second_drive(settings):
    """An unconfirmed post-pulse STOP fails, even if final cleanup succeeds."""
    c, head = make(settings)
    original = head.command
    started = asyncio.Event()
    release = asyncio.Event()
    stop_calls = 0

    async def stubborn_first_stop(command):
        nonlocal stop_calls
        if command == "stop":
            stop_calls += 1
            if stop_calls == 1:
                started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    await release.wait()
                    return {"ok": True, "reply": "stop", "robot_id": "robot-01"}
        return await original(command)

    head.command = stubborn_first_stop
    try:
        await c.operator_arm("robot-01")
        job = c.explore("robot-01")
        await asyncio.wait_for(c.tasks[job.id], timeout=3)
        assert started.is_set()
        assert not release.is_set()
        assert job.state == "failed"
        assert "STOP transport acknowledgement unconfirmed" in (job.error or "")
        assert head.commands.count("drive 20 20 100") == 1
        assert head.commands[-1] == "halt"
        release.set()
        await asyncio.sleep(0)
        assert job.state == "failed"
    finally:
        release.set()
        await asyncio.sleep(0)
        await c.close()


async def test_slow_operator_arm_cannot_revive_permit_after_stop(settings):
    """A STOP supersedes an unfinished but previously healthy preflight."""
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    arrived = asyncio.Event()
    release = asyncio.Event()
    original = head.status

    async def delayed_status():
        arrived.set()
        await release.wait()
        return await original()

    head.status = delayed_status
    c = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        arm = asyncio.create_task(c.operator_arm("robot-01"))
        await asyncio.wait_for(arrived.wait(), timeout=1)
        assert not c.permits
        await c.stop("robot-01")
        release.set()
        with pytest.raises(OperationError, match="superseded"):
            await asyncio.wait_for(arm, timeout=1)
        assert c.permits.get("robot-01") is None
    finally:
        release.set()
        await c.close()


@pytest.mark.parametrize("old_fault", [False, True])
async def test_latest_operator_arm_wins_over_older_delayed_preflight(settings, old_fault):
    """A stale callback cannot overwrite a later operator permit."""
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    arrived = asyncio.Event()
    release = asyncio.Event()
    reads = 0
    original = head.status

    async def delayed_first_status():
        nonlocal reads
        reads += 1
        if reads == 1:
            arrived.set()
            await release.wait()
            if old_fault:
                body = await original()
                return {**body, "safety": {
                    "required": True, "ready": False, "fault": "floor_out_of_range",
                }}
        return await original()

    head.status = delayed_first_status
    c = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        first = asyncio.create_task(c.operator_arm("robot-01"))
        await asyncio.wait_for(arrived.wait(), timeout=1)
        latest = await c.operator_arm("robot-01")
        assert latest["operator_permit"] is True
        permit = c.permits["robot-01"]
        release.set()
        with pytest.raises(OperationError, match="superseded"):
            await asyncio.wait_for(first, timeout=1)
        assert c.permits["robot-01"] == permit
        assert head.commands == []
    finally:
        release.set()
        await c.close()


async def test_uncooperative_preflight_times_out_without_permit(settings):
    """An alternate status adapter can ignore cancellation but cannot arm."""
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    entered = asyncio.Event()
    release = asyncio.Event()
    original = head.status

    async def unresponsive_status():
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()
            return await original()

    head.status = unresponsive_status
    c = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        with pytest.raises(TimeoutError, match="preflight status timeout"):
            await asyncio.wait_for(c.operator_arm("robot-01"), timeout=3.5)
        assert entered.is_set()
        assert c.permits.get("robot-01") is None
        release.set()
        await asyncio.sleep(0)
        assert c.permits.get("robot-01") is None
    finally:
        release.set()
        await asyncio.sleep(0)
        await c.close()


async def test_exploration_uncooperative_status_timeout_stops_motion(settings):
    """A status adapter ignoring cancellation cannot hang persistent explore."""
    c, head = make(settings)
    entered = asyncio.Event()
    release = asyncio.Event()
    original = head.status

    async def unresponsive_status():
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()
            return await original()

    try:
        await c.operator_arm("robot-01")
        head.status = unresponsive_status
        job = c.explore("robot-01")
        await asyncio.wait_for(c.tasks[job.id], timeout=3.5)
        assert entered.is_set()
        assert job.state == "failed"
        assert "active health status timeout" in (job.error or "")
        assert not any(command.startswith("drive ") for command in head.commands)
        assert head.commands[-1] == "halt"
        release.set()
        await asyncio.sleep(0)
        assert job.state == "failed"
    finally:
        release.set()
        await asyncio.sleep(0)
        await c.close()


async def test_close_revokes_permits_and_stops_active_hardware_job(settings):
    """Shutdown attempts real STOP before awaiting stale job cleanup."""
    from desk_robot.controller import Job

    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    c = Coordinator(settings, {"robot-01": head}, SimulationVision())
    blocked = asyncio.Event()
    task = asyncio.create_task(blocked.wait())
    job = Job("shutdown-unit", "robot-01", "exploration", state="running")
    c.tasks[job.id] = task
    c.jobs[job.id] = job
    c.permits["robot-01"] = time.monotonic() + 30
    await c.close()
    assert c.closed is True
    assert c.permits == {}
    assert task.cancelled()
    assert head.commands == ["halt"]


async def test_close_reports_unconfirmed_stop_without_hanging(settings):
    """One failed hardware STOP must not freeze runtime shutdown."""
    from desk_robot.controller import Job

    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    original = head.command
    async def stuck_stop(command):
        if command == "halt":
            await asyncio.sleep(30)
        return await original(command)
    head.command = stuck_stop
    c = Coordinator(settings, {"robot-01": head}, SimulationVision())
    blocked = asyncio.Event()
    task = asyncio.create_task(blocked.wait())
    job = Job("shutdown-unconfirmed", "robot-01", "exploration", state="running")
    c.tasks[job.id] = task
    c.jobs[job.id] = job
    await asyncio.wait_for(c.close(), timeout=1.8)
    assert c.closed and task.cancelled()
    assert job.state == "failed"
    assert "Shutdown STOP unconfirmed" in (job.error or "")


async def test_hardware_close_stops_idle_registered_bodies_concurrently(settings):
    """A permit consumed earlier is no excuse to skip physical fleet STOP."""
    settings.mode = "hardware"
    first = HardwareStatusHead("robot-01")
    second = HardwareStatusHead("robot-02")
    c = Coordinator(
        settings, {"robot-01": first, "robot-02": second},
        SimulationVision(),
    )
    await asyncio.wait_for(c.close(), timeout=1)
    assert c.closed and not c.permits
    assert first.commands == ["halt"]
    assert second.commands == ["halt"]


async def test_hardware_close_stalled_peer_does_not_starve_other_body(settings):
    settings.mode = "hardware"
    first = HardwareStatusHead("robot-01")
    second = HardwareStatusHead("robot-02")
    sent = asyncio.Event()
    release = asyncio.Event()
    original = first.command

    async def uncooperative_first(command):
        if command == "halt":
            sent.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await release.wait()
                return {"ok": True, "reply": "OK halt", "robot_id": "robot-01"}
        return await original(command)

    first.command = uncooperative_first
    c = Coordinator(
        settings, {"robot-01": first, "robot-02": second},
        SimulationVision(),
    )
    try:
        await asyncio.wait_for(c.close(), timeout=1.8)
        assert sent.is_set()
        assert c.closed
        assert second.commands == ["halt"]
        assert c.shutdown_stop_failures["robot-01"] == "TimeoutError"
        assert not release.is_set()
    finally:
        release.set()
        await asyncio.sleep(0)


async def test_exploration_uncooperative_camera_cannot_hold_motion_job_open(settings):
    """A cancelled but stubborn capture must not pin the exploration job."""
    c, head = make(settings)
    entered = asyncio.Event()
    release = asyncio.Event()

    async def stale_camera():
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()
            return b"\\xff\\xd8late\\xff\\xd9"

    head.snapshot = stale_camera
    try:
        await c.operator_arm("robot-01")
        job = c.explore("robot-01")
        await asyncio.wait_for(c.tasks[job.id], timeout=3.2)
        assert entered.is_set()
        assert job.state == "failed"
        assert "Camera snapshot timeout" in (job.error or "")
        assert not any(command.startswith("drive ") for command in head.commands)
        assert head.commands[-1] == "halt"
    finally:
        release.set()
        await asyncio.sleep(0)
        await c.close()


async def test_bounded_head_reply_disregards_uncooperative_late_success():
    """The reusable deadline must never await a transport ignoring cancel."""
    from desk_robot.controller import _bounded_head_reply

    entered = asyncio.Event()
    release = asyncio.Event()
    async def fake_adapter():
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()
            return {"ok": True}

    try:
        with pytest.raises(TimeoutError, match="camera deadline"):
            await asyncio.wait_for(
                _bounded_head_reply(fake_adapter(), seconds=0.03,
                                    timeout_message="camera deadline"),
                timeout=0.2,
            )
        assert entered.is_set()
    finally:
        release.set()
        await asyncio.sleep(0)


async def test_hardware_pickup_refuses_snapshot_without_live_camera_before_jaw_motion(settings):
    from desk_robot.calibration import Calibration

    settings.mode = "hardware"
    c, head = make(settings)

    async def forbidden_snapshot():
        raise AssertionError("No hardware JPEG should be fetched while consent is off")

    head.snapshot = forbidden_snapshot
    try:
        with pytest.raises(OperationError, match="connected live XIAO camera"):
            await c._pickup(
                Job("missing-pickup-video", "robot-01", "pickup"),
                "key", Calibration.load(settings.robots[0].calibration),
            )
        assert head.commands == []
    finally:
        await c.close()


@pytest.fixture
async def connected_motion_camera(settings, monkeypatch, request):
    """Single MJPEG owner, paired test clock and explicit packet delivery."""
    from io import BytesIO
    from unittest.mock import AsyncMock

    import desk_robot.controller as control
    import desk_robot.multimodal as media
    from desk_robot.vision import Detection
    from PIL import Image

    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    c, head = make(settings)
    rid = head.id
    now = 100.0
    packets = asyncio.Queue()
    waiting = asyncio.Queue()
    size = getattr(request, "param", (64, 48))

    async def stream():
        seq = 0
        while True:
            jpeg, consumed, reboot = await packets.get()
            if jpeg is None:
                head._stream_connected = False
                consumed.set()
                return
            seq += 1
            head._last_camera = (1, seq, seq * 250000)
            yield jpeg, now
            if reboot:
                # A new head boot can invalidate the handoff before the
                # bounded waiter resumes, without any socket outage.
                head._last_camera = (2, 1, 250000)
                yield jpeg, now
            consumed.set()

    async def send(at, *, patch=False, corrupt=False, disconnect=False, reboot=False):
        nonlocal now
        now = at
        image = Image.new("L", size, 100)
        if patch:
            image.paste(250, (20, 12, 29, 15) if size == (64, 48) else (30, 24, 48, 36))
        buffer = BytesIO()
        image.save(buffer, "JPEG", quality=100)
        jpeg = b"broken" if corrupt else buffer.getvalue()
        consumed = asyncio.Event()
        await packets.put((None if disconnect else jpeg, consumed, reboot))
        await asyncio.wait_for(consumed.wait(), timeout=5)

    monkeypatch.setattr(control, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(control, "_clock_stamp", lambda: control.ClockStamp(now, now))
    monkeypatch.setattr(media, "time", SimpleNamespace(monotonic=lambda: now, time=lambda: now))
    monkeypatch.setattr(media, "continuous_monotonic", lambda: now)
    head._stream_connected = True
    head.stream_frames = stream
    head.snapshot = AsyncMock(side_effect=AssertionError("second camera request"))
    c.vision.detect = AsyncMock(return_value=[Detection("key", .95, (20, 12, 29, 15))])
    mm = media.MultimodalOrchestrator(settings, c.heads, c.vision, asyncio.Lock())
    c.multimodal = mm
    grant = settings.camera_consent_generation
    mm._stream_tasks[rid] = asyncio.create_task(mm._consume_stream(rid, head, camera_grant=grant))
    calibration = SimpleNamespace(image_width=size[0], image_height=size[1], min_confidence=.8)
    bounded = media._bounded_head_reply

    async def observe_request(coro, **kwargs):
        if isinstance(coro, asyncio.Future):
            waiting.put_nowait(coro)
        return await bounded(coro, **kwargs)

    monkeypatch.setattr(media, "_bounded_head_reply", observe_request)

    def observe():
        return asyncio.create_task(
            c._observe(rid, "key", calibration, after=100.5, camera_grant=grant)
        )

    try:
        for at in (100., 100.25, 100.5):
            await send(at)
        yield SimpleNamespace(c=c, head=head, rid=rid, mm=mm, send=send, observe=observe,
                              waiting=waiting, ring=mm.hub.frames[rid])
    finally:
        await mm.close()
        await c.close()


@pytest.mark.parametrize("case", ["static", "change", "speech", "ambiguous", "corrupt_first"])
async def test_pickup_stream_wakes_on_next_receipt_without_advancing_idle_gate(
    connected_motion_camera, case,
):
    rig = connected_motion_camera
    if case == "speech":
        rig.mm.hub.voice_until[rig.rid] = 110.
    if case == "ambiguous":
        from desk_robot.vision import Detection

        rig.c.vision.detect.return_value.append(Detection("key", 0.25, (4, 12, 13, 15)))
    pickup = rig.observe()
    try:
        request = await asyncio.wait_for(rig.waiting.get(), timeout=5)
        await rig.send(100.75, corrupt=case == "corrupt_first")
        if case == "corrupt_first":
            assert not request.done()
            await rig.send(101.)
        assert request.done(), "still waiting despite a fresh, post-action receipt"
        if case == "ambiguous":
            with pytest.raises(OperationError, match="ambiguous"):
                await pickup
        else:
            _, received = await pickup
            assert received == (101. if case == "corrupt_first" else 100.75)
        rig.c.vision.detect.assert_awaited_once()
        for i in range(5 if case == "corrupt_first" else 4, 11):
            await rig.send(100 + .25 * i, patch=case == "change" and i >= 6)
        assert rig.mm.status(rig.rid)["software_timings"]["stream_frames_received"] == 11
        expected = {
            "change": [100.5, 101.5, 102.0],
            "speech": [100.5, 101.5, 102.5],
        }.get(case, [100., 100.5])
        assert [f.received_at for f in rig.ring] == expected
        rig.head.snapshot.assert_not_awaited()
    finally:
        pickup.cancel()
        await asyncio.gather(pickup, return_exceptions=True)


@pytest.mark.parametrize("case", ["cut", "corrupt", "disconnect", "regrant", "stop", "reboot"])
async def test_pickup_stream_retires_pending_request(
    connected_motion_camera, settings, monkeypatch, case,
):
    rig = connected_motion_camera
    pickup = rig.observe()
    job = Job("pending", rig.rid, "pickup", state="running")
    rig.c.jobs[job.id] = job
    rig.c.tasks[job.id] = pickup
    request = await asyncio.wait_for(rig.waiting.get(), timeout=5)
    if case == "stop":
        await rig.c.stop(rig.rid)
        assert pickup.cancelled() and rig.head.commands == ["halt"]
    else:
        if case in ("cut", "corrupt"):
            if case == "corrupt":
                await rig.send(101., corrupt=True)
            expected = "no packets" if case == "cut" else "no eligible"
            loop = asyncio.get_running_loop()
            real_time = loop.time
            monkeypatch.setattr(loop, "time", lambda: real_time() + 3)
        elif case == "reboot":
            await rig.send(100.75, reboot=True)
            expected = "camera stalled"
        elif case == "regrant":
            settings.voice_vision_tools_enabled = False
            settings.voice_vision_tools_enabled = True
            expected = "consent revoked"
        else:
            await rig.send(101., disconnect=True)
            expected = "connected live XIAO"
        with pytest.raises(OperationError, match=expected):
            await pickup
    assert request.done()
    rig.c.vision.detect.assert_not_awaited()
    if case in ("stop", "cut", "corrupt"):
        await rig.send(101.25)
        await rig.send(101.5)
        assert [f.received_at for f in rig.ring] == [100., 100.5]


@pytest.mark.parametrize("stage", ["validation", "inference"])
@pytest.mark.parametrize("change", ["none", "reboot", "subscription", "owner"])
async def test_pickup_holds_original_camera_through_detector(
    connected_motion_camera, stage, change, monkeypatch,
):
    from copy import copy

    import desk_robot.controller as control

    rig = connected_motion_camera
    rig.head._stream_generation = 1
    entered, resume = asyncio.Event(), asyncio.Event()
    original_size = control._motion_image_size

    async def validate(*args, **kwargs):
        entered.set()
        await resume.wait()
        return await original_size(*args, **kwargs)

    async def detect(*args):
        entered.set()
        await resume.wait()
        return rig.c.vision.detect.return_value

    if stage == "validation":
        monkeypatch.setattr(control, "_motion_image_size", validate)
    else:
        rig.c.vision.detect.side_effect = detect
    pickup = rig.observe()
    try:
        async with asyncio.timeout(5):
            await rig.waiting.get()
            await rig.send(100.75)
            await entered.wait()
            if change == "reboot":
                await rig.send(101., reboot=True)
            elif change == "subscription":
                rig.head._stream_generation += 1
            elif change == "owner":
                rig.c.multimodal = copy(rig.mm)
            else:
                await rig.send(101.)
            resume.set()
            if change == "none":
                assert (await pickup)[1] == 100.75
            else:
                with pytest.raises(OperationError, match="camera stalled"):
                    await pickup
            assert rig.c.vision.detect.await_count == int(stage == "inference" or change == "none")
            assert not rig.head.commands
    finally:
        resume.set()
        pickup.cancel()
        await asyncio.gather(pickup, return_exceptions=True)


@pytest.mark.parametrize("connected_motion_camera", [(96, 96)], indirect=True)
@pytest.mark.parametrize("operation,stage", [
    ("pickup", "health"), ("pickup", "dispatch"), ("pickup", "direction"),
    ("exploration", "health"), ("exploration", "dispatch"),
])
async def test_rechecks_camera_and_clearance_before_drive(
    connected_motion_camera, stage, operation,
):
    rig = connected_motion_camera
    checks = 0
    send = rig.head.command
    await send("arm")

    async def health(*args, **kwargs):
        nonlocal checks
        checks += 1
        observed = checks == 2 if operation == "exploration" else rig.c.vision.detect.await_count
        if stage == "health" and observed:
            await rig.send(101., reboot=True)
        return {
            "armed": True, "setup": {"dir": stage != "direction" or not observed},
            "servo": {
                "attached": True, "position_source": "commanded", "settled": True,
                "grip": 70, "grip_target": 70, "lift": 80, "lift_target": 80,
            },
        }

    async def command(value, *, dispatch_check):
        if not value.startswith("drive "):
            dispatch_check()
            return await send(value)
        if stage == "dispatch":
            await rig.send(101., reboot=True)
        dispatch_check()
        raise AssertionError("drive dispatched with a retired camera")

    rig.c._assert_armed_health = health
    rig.head.supports_dispatch_check = True
    rig.head.command = command
    job = Job("live", rig.rid, operation)
    if operation == "exploration":
        with pytest.raises(OperationError, match="camera stalled"):
            await rig.c._explore(job)
        return
    calibration = SimpleNamespace(
        image_width=96, image_height=96, min_confidence=.8, turn_sign=1,
        has_pickup_floor_clearance=lambda: True, grip_open=70, lift_down=80,
        servo_settle_seconds=0., ground=lambda _: (2, 0), within=lambda _: True,
        grip_ground_mm=(0, 0), alignment_tolerance_mm=1,
    )
    pickup = asyncio.create_task(rig.c._pickup(
        job, "key", calibration, camera_grant=rig.c._camera_motion_grant(),
    ))
    try:
        async with asyncio.timeout(5):
            await rig.waiting.get()
            await rig.send(100.75)
            reason = "differential turn" if stage == "direction" else "camera stalled"
            with pytest.raises(OperationError, match=reason):
                await pickup
        assert rig.head.commands == ["arm", "grip 70", "lift 80"]
    finally:
        pickup.cancel()
        await asyncio.gather(pickup, return_exceptions=True)


@pytest.mark.parametrize("connected_motion_camera", [(96, 96)], indirect=True)
async def test_exploration_stream_waits_for_proactive_frame_after_stop(
    connected_motion_camera, monkeypatch,
):
    from unittest.mock import AsyncMock

    rig = connected_motion_camera
    await rig.head.command("arm")
    rig.c._assert_armed_health = AsyncMock(return_value={"armed": True})
    original_sleep = asyncio.sleep

    async def pulse_delay(seconds):
        if seconds == 0.12:
            # Eligible for normal publication, but received before STOP.
            await rig.send(101., patch=True)
        elif seconds == 0.35:
            raise OperationError("finished one pulse")
        else:
            await original_sleep(seconds)

    monkeypatch.setattr(asyncio, "sleep", pulse_delay)
    task = asyncio.create_task(rig.c._explore(Job("live", rig.rid, "exploration")))
    try:
        request = await asyncio.wait_for(rig.waiting.get(), timeout=5)
        assert rig.ring[-1].received_at == 101. and rig.head.commands[-1] == "stop"
        rig.mm.hub.voice_until[rig.rid] = 101.3
        await rig.send(101.25)
        assert not request.done()
        await rig.send(101.5)
        with pytest.raises(OperationError, match="finished one pulse"):
            await task
        assert rig.head.commands.count("drive 20 20 100") == 1
        rig.head.snapshot.assert_not_awaited()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_hardware_pickup_consumes_distinct_stream_frames_not_snapshot(settings):
    from desk_robot.calibration import Calibration

    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    c, head = make(settings)
    jpeg = await head.snapshot()

    async def forbidden_snapshot():
        raise AssertionError("Pickup duplicated live stream with a physical snapshot")

    async def no_fresh_frame(_robot_id, _after, *, sources, timeout_s):
        return None

    head.snapshot = forbidden_snapshot
    c.multimodal = SimpleNamespace(
        settings=settings,
        stream_owns_camera=lambda _id: True,
        motion_camera_scope=lambda _: lambda: True,
        status=lambda _id: {"camera_stream_connected": True},
        hub=SimpleNamespace(frames={"robot-01": [SimpleNamespace(
            source="proactive", jpeg=jpeg, received_at=time.monotonic()
        )]}),
        wait_for_motion_frame=no_fresh_frame,
    )
    cals = Calibration.load(settings.robots[0].calibration)
    try:
        detection, first_at = await c._observe("robot-01", "key", cals)
        assert detection.label == "key"
        with pytest.raises(OperationError, match="camera stalled"):
            await c._observe("robot-01", "key", cals, after=first_at)
    finally:
        await c.close()


async def test_hardware_pickup_cannot_use_camera_frame_after_consent_revoke(settings):
    from desk_robot.calibration import Calibration

    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    c, head = make(settings)
    jpeg = await head.snapshot()

    async def delayed_detect(image, target):
        settings.voice_vision_tools_enabled = False
        return await SimulationVision().detect(image, target)

    async def forbidden_snapshot():
        raise AssertionError("Pickup must not use legacy still camera")

    head.snapshot = forbidden_snapshot
    c.vision.detect = delayed_detect
    c.multimodal = SimpleNamespace(
        settings=settings,
        stream_owns_camera=lambda _id: True,
        motion_camera_scope=lambda _: lambda: True,
        status=lambda _id: {"camera_stream_connected": True},
        hub=SimpleNamespace(frames={"robot-01": [SimpleNamespace(
            source="proactive", jpeg=jpeg, received_at=time.monotonic()
        )]}),
    )
    try:
        with pytest.raises(OperationError, match="connected live XIAO camera"):
            await c._observe(
                "robot-01", "key", Calibration.load(settings.robots[0].calibration),
            )
    finally:
        await c.close()


async def test_hardware_exploration_needs_existing_continuous_camera_owner(settings):
    c, head = make(settings)
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    async def healthy(_robot_id, *, require_front_clearance=False):
        return {"armed": True}
    c._assert_armed_health = healthy
    try:
        with pytest.raises(OperationError, match="live XIAO camera stream"):
            await c._explore(Job("live-missing", "robot-01", "exploration"))
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
    finally:
        await c.close()


@pytest.mark.parametrize("grant_change", ["off", "regrant", "unchanged"])
async def test_hardware_exploration_camera_grant_checked_after_health_await(
    settings, grant_change,
):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    c, head = make(settings)
    jpeg = await head.snapshot()
    await head.command("arm")  # Same simulated motor permit as existing live-frame test.
    paused = asyncio.Event()
    release = asyncio.Event()
    health_reads = 0

    async def gated_health(_robot_id, *, require_front_clearance=False):
        nonlocal health_reads
        health_reads += 1
        if health_reads == 2:
            paused.set()
            await release.wait()
        return {"armed": True}

    async def no_new_frame(_robot_id, _after, *, sources, timeout_s):
        return None

    c._assert_armed_health = gated_health
    c.multimodal = SimpleNamespace(
        settings=settings,
        stream_owns_camera=lambda _robot_id: True,
        motion_camera_scope=lambda _: lambda: True,
        status=lambda _robot_id: {"camera_stream_connected": True},
        hub=SimpleNamespace(frames={"robot-01": [SimpleNamespace(
            source="proactive", jpeg=jpeg, received_at=time.monotonic()
        )]}),
        wait_for_motion_frame=no_new_frame,
    )
    task = asyncio.create_task(
        c._explore(Job("camera-grant-gated", "robot-01", "exploration"))
    )
    try:
        await asyncio.wait_for(paused.wait(), timeout=1)
        if grant_change != "unchanged":
            settings.voice_vision_tools_enabled = False
            if grant_change == "regrant":
                settings.voice_vision_tools_enabled = True
        release.set()
        if grant_change == "unchanged":
            with pytest.raises(OperationError, match="camera stalled"):
                await asyncio.wait_for(task, timeout=2)
            assert head.commands.count("drive 20 20 100") == 1
        else:
            with pytest.raises(OperationError, match="camera consent revoked"):
                await asyncio.wait_for(task, timeout=2)
            assert not any(cmd.startswith("drive ") for cmd in head.commands)
    finally:
        release.set()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await c.close()


async def test_hardware_exploration_uses_live_hub_frames_not_individual_snapshot(settings):
    c, head = make(settings)
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    jpeg = await head.snapshot()
    async def forbidden_snapshot():
        raise AssertionError("A second camera capture duplicated the active live feed")
    head.snapshot = forbidden_snapshot
    await head.command("arm")
    async def healthy(_robot_id, *, require_front_clearance=False):
        return {"armed": True}
    c._assert_armed_health = healthy
    frames = [SimpleNamespace(
        source="proactive", jpeg=jpeg, received_at=time.monotonic()
    )]
    async def no_new_frame(_robot_id, _after, *, sources, timeout_s):
        return None
    c.multimodal = SimpleNamespace(
        settings=settings,
        stream_owns_camera=lambda _robot_id: True,
        motion_camera_scope=lambda _: lambda: True,
        status=lambda _robot_id: {"camera_stream_connected": True},
        hub=SimpleNamespace(frames={"robot-01": frames}),
        wait_for_motion_frame=no_new_frame,
    )
    try:
        # A new frame permits one physically guarded pulse; the same
        # cached JPEG cannot be reused for a SECOND pulse afterward.
        with pytest.raises(OperationError, match="camera stalled"):
            await c._explore(Job("live-only", "robot-01", "exploration"))
        assert head.commands.count("drive 20 20 100") == 1
        assert head.commands.count("stop") == 1
    finally:
        await c.close()


async def test_hardware_exploration_rejects_stale_stream_receipt_before_drive(settings):
    c, head = make(settings)
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    jpeg = await head.snapshot()
    head.fail_snapshot = True
    async def healthy(_robot_id, *, require_front_clearance=False):
        return {"armed": True}
    c._assert_armed_health = healthy
    frames = [SimpleNamespace(
        source="proactive", jpeg=jpeg, received_at=time.monotonic() - 15.0
    )]
    async def stale_stream(_robot_id, _after, *, sources, timeout_s):
        return None
    c.multimodal = SimpleNamespace(
        settings=settings,
        stream_owns_camera=lambda _robot_id: True,
        motion_camera_scope=lambda _: lambda: True,
        status=lambda _robot_id: {"camera_stream_connected": True},
        hub=SimpleNamespace(frames={"robot-01": frames}),
        wait_for_motion_frame=stale_stream,
    )
    try:
        with pytest.raises(OperationError, match="camera stalled"):
            await c._explore(Job("stale-video", "robot-01", "exploration"))
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
    finally:
        await c.close()


async def test_hardware_exploration_rejects_reconnecting_camera_task(settings):
    # A long-lived MJPEG worker may be in its reconnect/backoff loop while
    # stream_owns_camera still returns True. No fresh physical socket means
    # a cached JPEG is not a navigation permission.
    c, head = make(settings)
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    jpeg = await head.snapshot()
    async def healthy(_robot_id, *, require_front_clearance=False):
        return {"armed": True}
    c._assert_armed_health = healthy
    c.multimodal = SimpleNamespace(
        settings=settings,
        stream_owns_camera=lambda _robot_id: True,
        motion_camera_scope=lambda _: lambda: True,
        status=lambda _robot_id: {"camera_stream_connected": False},
        hub=SimpleNamespace(frames={"robot-01": [SimpleNamespace(
            source="proactive", jpeg=jpeg, received_at=time.monotonic()
        )]}),
    )
    try:
        with pytest.raises(OperationError, match="connected live XIAO"):
            await c._explore(Job("reconnect-video", "robot-01", "exploration"))
        assert not any(command.startswith("drive ") for command in head.commands)
    finally:
        await c.close()


async def test_hardware_fleet_allows_only_one_moving_pet_until_acknowledged_stop(settings):
    """Two arm permits are fine, but a second body may not drive concurrently."""
    settings.mode = "hardware"
    c, _ = make(settings)
    head1 = HardwareStatusHead("robot-01")
    head2 = HardwareStatusHead("robot-02")
    c.heads["robot-01"] = head1
    c.heads["robot-02"] = head2

    await c.operator_arm("robot-01")
    await c.operator_arm("robot-02")
    assert "robot-01" in c.permits
    assert "robot-02" in c.permits

    try:
        first = c.manual("robot-01", "drive 10 10 100")
        assert c._fleet_motion_owner == first.id
        with pytest.raises(OperationError, match="one moving pet"):
            c.manual("robot-02", "drive 10 10 100")
        assert not any(command.startswith("drive ") for command in head2.commands)
        assert "robot-02" in c.permits  # refusal does not consume consent
        await c.tasks[first.id]
        assert first.state == "succeeded"
        assert c._fleet_motion_owner is None
        assert head1.commands[-1] == "halt"
        second = c.manual("robot-02", "drive 10 10 100")
        await c.tasks[second.id]
        assert second.state == "succeeded"
        assert c._fleet_motion_owner is None
    finally:
        await c.close()


async def test_fleet_motion_owner_latches_failed_stop_until_explicit_recovery(settings):
    """A failed final halt is not a license to start another moving pet."""
    c, head = make(settings)
    await c.operator_arm("robot-01")
    await c.operator_arm("robot-02")
    head.fail_command = "halt"
    try:
        first = c.manual("robot-01", "drive 10 10 100")
        await c.tasks[first.id]
        assert first.state == "failed"
        assert c._fleet_motion_owner == first.id
        with pytest.raises(OperationError, match="one moving pet"):
            c.manual("robot-02", "drive 10 10 100")
        assert "robot-02" in c.permits
        # An explicit independently acknowledged WROOM STOP unblocks later
        # operator-approved motion. Reconnect or task completion alone cannot.
        head.fail_command = None
        ack = await c.stop("robot-01")
        assert ack["ok"] is True
        assert c._fleet_motion_owner is None
        second = c.manual("robot-02", "drive 10 10 100")
        await c.tasks[second.id]
        assert second.state == "succeeded"
    finally:
        head.fail_command = None
        await c.close()


@pytest.mark.parametrize(
    ("selected", "reported", "allowed"),
    [
        ("stepper_28byj48", "stepper_28byj48", True),
        ("dc_pwm_guarded", "dc_pwm_guarded", True),
        (None, "stepper_28byj48", False),
        ("stepper_28byj48", "dc_pwm_guarded", False),
        ("dc_pwm_guarded", "stepper_28byj48", False),
        ("dc_pwm_guarded", "dc_pwm", False),
    ],
)
async def test_hardware_operator_arm_requires_selected_motor_profile(
    settings, selected, reported, allowed,
):
    settings.mode = "hardware"
    settings.robots[0].motor_backend = selected
    head = HardwareStatusHead("robot-01")
    head.body_status["backend"] = reported
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        if allowed:
            permit = await coordinator.operator_arm("robot-01")
            assert permit["operator_permit"] is True
        else:
            with pytest.raises(OperationError, match="motor backend"):
                await coordinator.operator_arm("robot-01")
            assert "robot-01" not in coordinator.permits
        assert not head.commands
    finally:
        await coordinator.close()


async def test_motor_backend_change_during_status_never_creates_permit(settings):
    settings.mode = "hardware"
    started, resume = asyncio.Event(), asyncio.Event()

    class DelayedStatus(HardwareStatusHead):
        async def status(self):
            started.set()
            await resume.wait()
            return await super().status()

    head = DelayedStatus("robot-01")
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        pending = asyncio.create_task(coordinator.operator_arm("robot-01"))
        await asyncio.wait_for(started.wait(), timeout=1)
        settings.robots[0].motor_backend = "dc_pwm_guarded"
        resume.set()
        with pytest.raises(OperationError, match="motor backend"):
            await asyncio.wait_for(pending, timeout=1)
        assert "robot-01" not in coordinator.permits
        assert not head.commands
    finally:
        resume.set()
        await coordinator.close()


async def test_idle_stop_fences_fresh_permit_and_peer_motion_until_ack(settings):
    c, head = make(settings)
    entered = asyncio.Event()
    release = asyncio.Event()
    original = head.command

    async def delayed_halt(command):
        if command == "halt":
            entered.set()
            await release.wait()
        return await original(command)

    head.command = delayed_halt
    await c.operator_arm("robot-02")
    stopping = asyncio.create_task(c.stop("robot-01"))
    try:
        await asyncio.wait_for(entered.wait(), timeout=0.5)
        with pytest.raises(OperationError, match="STOP pending"):
            await c.operator_arm("robot-01")
        with pytest.raises(OperationError, match="STOP pending"):
            c.manual("robot-02", "drive 10 10 100")
        assert "robot-01" not in c.permits
        assert "robot-02" in c.permits
        release.set()
        assert (await stopping)["ok"] is True
        await c.operator_arm("robot-01")
        job = c.manual("robot-01", "drive 10 10 100")
        await c.tasks[job.id]
        assert job.state == "succeeded"
    finally:
        release.set()
        await asyncio.gather(stopping, return_exceptions=True)
        await c.close()


async def test_failed_idle_stop_requires_explicit_acknowledged_recovery(settings):
    from desk_robot.transport import HeadError

    c, head = make(settings)
    await c.operator_arm("robot-02")
    head.fail_command = "halt"
    try:
        with pytest.raises(HeadError, match="Simulated uncertain ACK"):
            await c.stop("robot-01")
        with pytest.raises(OperationError, match="STOP pending or unconfirmed"):
            await c.operator_arm("robot-01")
        with pytest.raises(OperationError, match="STOP pending or unconfirmed"):
            c.manual("robot-02", "drive 10 10 100")
        assert "robot-02" in c.permits
        head.fail_command = None
        assert (await c.stop("robot-01"))["ok"] is True
        job = c.manual("robot-02", "drive 10 10 100")
        await c.tasks[job.id]
        assert job.state == "succeeded"
    finally:
        head.fail_command = None
        await c.close()


async def test_explicit_stop_cannot_release_fleet_with_live_cancelled_child(settings):
    c, head = make(settings)
    entered = asyncio.Event()
    cancelled = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()
    original = head.command

    async def stubborn_lift(command):
        if command != "lift 110":
            return await original(command)
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            await release.wait()
        finally:
            finished.set()
        return {"ok": True, "reply": "OK lift angle=110", "robot_id": "robot-01"}

    head.command = stubborn_lift
    await c.operator_arm("robot-01")
    await c.operator_arm("robot-02")
    job = c.manual("robot-01", "lift 110")
    try:
        await asyncio.wait_for(entered.wait(), timeout=0.5)
        await c.stop("robot-01")
        await asyncio.wait_for(cancelled.wait(), timeout=0.5)
        await asyncio.wait_for(c.tasks[job.id], timeout=1)
        assert not finished.is_set()
        # The parent is done, but its abandoned transport task still owns
        # potential motion. A new HALT receipt alone cannot retire that task.
        assert (await c.stop("robot-01"))["ok"] is True
        assert c._fleet_motion_owner == job.id
        with pytest.raises(OperationError, match="one moving pet"):
            c.manual("robot-02", "drive 10 10 100")
        release.set()
        await asyncio.wait_for(finished.wait(), timeout=0.5)
        # The manual work still has its existing servo-settling wait.
        await asyncio.wait_for(
            asyncio.gather(*c._motion_children[job.id], return_exceptions=True),
            timeout=3,
        )
        assert (await c.stop("robot-01"))["ok"] is True
        assert c._fleet_motion_owner is None
        next_job = c.manual("robot-02", "drive 10 10 100")
        await c.tasks[next_job.id]
        assert next_job.state == "succeeded"
    finally:
        release.set()
        await c.close()


async def test_stalled_keepalive_ack_aborts_manual_job_before_settling(settings):
    c, head = make(settings)
    entered = asyncio.Event()
    halted = asyncio.Event()
    original = head.command
    attempts = 0

    async def missing_heartbeat(command):
        nonlocal attempts
        if command == "keepalive":
            attempts += 1
            entered.set()
            await asyncio.Event().wait()
        result = await original(command)
        if command == "halt":
            halted.set()
        return result

    head.command = missing_heartbeat
    await c.operator_arm("robot-01")
    job = c.manual("robot-01", "lift 110")
    try:
        await asyncio.wait_for(entered.wait(), timeout=0.5)
        # Manual settling takes two seconds. A missing heartbeat must cancel
        # that job, not wait for completion or the overall operation deadline.
        await asyncio.wait_for(halted.wait(), timeout=1.0)
        await asyncio.wait_for(c.tasks[job.id], timeout=0.5)
        assert job.state == "failed"
        assert "keepalive acknowledgement timeout" in job.error
        assert job.result is None
        assert attempts == 1
        assert not head.armed
        assert c._fleet_motion_owner is None
    finally:
        await c.close()


async def test_older_idle_stop_success_cannot_clear_newer_failed_stop(settings):
    from desk_robot.transport import HeadError

    c, head = make(settings)
    entered = asyncio.Event()
    release = asyncio.Event()
    original = head.command
    attempts = 0

    async def overlapping_halt(command):
        nonlocal attempts
        if command == "halt":
            attempts += 1
            if attempts == 1:
                entered.set()
                await release.wait()
            elif attempts == 2:
                raise HeadError("Newer HALT acknowledgement failed")
        return await original(command)

    head.command = overlapping_halt
    await c.operator_arm("robot-02")
    older = asyncio.create_task(c.stop("robot-01"))
    try:
        await asyncio.wait_for(entered.wait(), timeout=0.5)
        with pytest.raises(HeadError, match="Newer HALT"):
            await c.stop("robot-01")
        release.set()
        assert (await older)["ok"] is True
        with pytest.raises(OperationError, match="STOP pending or unconfirmed"):
            await c.operator_arm("robot-01")
        with pytest.raises(OperationError, match="STOP pending or unconfirmed"):
            c.manual("robot-02", "drive 10 10 100")
        assert (await c.stop("robot-01"))["ok"] is True
        job = c.manual("robot-02", "drive 10 10 100")
        await c.tasks[job.id]
        assert job.state == "succeeded"
    finally:
        release.set()
        await asyncio.gather(older, return_exceptions=True)
        await c.close()


@pytest.mark.parametrize("halt_fails", [False, True])
async def test_job_result_not_published_before_terminal_halt_receipt(settings, halt_fails):
    """Hold the terminal receipt to verify publication order, rather than elapsed setup time."""
    from desk_robot.brain_context import active_job_timeline, host_stop_timeline
    from desk_robot.runtime import Runtime
    from desk_robot.transport import HeadError

    runtime = Runtime(settings)
    c = runtime.coordinator
    head = c.heads["robot-01"]
    entered = asyncio.Event()
    release = asyncio.Event()
    original = head.command

    async def delayed_terminal_halt(command):
        if command == "halt":
            entered.set()
            await release.wait()
            if halt_fails:
                raise HeadError("Terminal HALT acknowledgement lost")
        return await original(command)

    def check_readers(local, peer):
        for rid, expected in (("robot-01", local), ("robot-02", peer)):
            state = runtime.pet.status(rid)["host_stop_state"]
            assert state == runtime.conversation.host_stop_state(rid)
            assert state["state"] == expected
            assert not state["motor_authorized"] and not state["physical_stop_verified"]
            cues = host_stop_timeline(runtime.conversation, rid)
            expected_cues = [] if expected == "idle_or_confirmed" else [expected]
            assert [cue["state"] for cue in cues] == expected_cues

    head.command = delayed_terminal_halt
    await c.operator_arm("robot-01")
    job = c.manual("robot-01", "drive 0 0 10")
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        assert job.state == "running"
        assert job.result is None
        assert c._fleet_motion_owner == job.id
        check_readers("pending", "fleet_blocked")
        assert not active_job_timeline(c.jobs.values(), "robot-01")
        release.set()
        await asyncio.wait_for(c.tasks[job.id], timeout=2)
        if halt_fails:
            assert job.state == "failed"
            assert job.result is None
            assert "STOP failed" in job.error
            assert c._fleet_motion_owner == job.id
            check_readers("unconfirmed", "fleet_blocked")
        else:
            assert job.state == "succeeded"
            assert job.result["ok"] is True
            assert c._fleet_motion_owner is None
            check_readers("idle_or_confirmed", "idle_or_confirmed")
    finally:
        release.set()
        head.command = original
        await c.stop("robot-01")
        await runtime.close()


async def test_manual_command_rejection_precedes_permit_consumption_and_dispatch(settings):
    c, head = make(settings)
    try:
        await c.operator_arm("robot-01")
        expiry = c.permits["robot-01"]
        for command in (
            "drive 41 0 100", "drive 0 0 251", "drive 0 0 0",
            "drive 0 0 nan", "drive 0  0 100", "drive 0 0 100\narm",
            "lift 59", "grip 121", "rearm", "stop extra", "status",
        ):
            with pytest.raises(ValueError):
                c.manual("robot-01", command)
        for command in ("arm", "keepalive", "stop", "halt", "disarm", "ping"):
            with pytest.raises(OperationError, match="Manual movement requires"):
                c.manual("robot-01", command)
        assert head.commands == []
        assert not c.jobs and not c.tasks
        assert c._fleet_motion_owner is None
        assert c.permits["robot-01"] == expiry

        job = c.manual("robot-01", "drive -40 40 1")
        await asyncio.wait_for(c.tasks[job.id], timeout=2)
        assert job.state == "succeeded", job.error
        assert head.commands.count("drive -40 40 1") == 1
        assert head.commands[-1] == "halt"
        assert "robot-01" not in c.permits
    finally:
        await c.close()


async def test_voice_during_operator_preflight_never_grants_permit(settings):
    c, head = make(settings)
    started, resume = asyncio.Event(), asyncio.Event()
    original = c._hardware_preflight

    async def gated_preflight(robot_id):
        await original(robot_id)
        started.set()
        await resume.wait()

    c._hardware_preflight = gated_preflight
    task = asyncio.create_task(c.operator_arm("robot-01"))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        c.set_voice_state(active_robots={"robot-02"})
        resume.set()
        with pytest.raises(OperationError, match="Voice priority"):
            await asyncio.wait_for(task, timeout=2)
        assert "robot-01" not in c.permits
        assert head.commands == []
    finally:
        resume.set()
        await asyncio.gather(task, return_exceptions=True)
        await c.close()


@pytest.mark.parametrize("stage", ["queued", "preflight", "arm_receipt"])
async def test_voice_before_actuation_fences_new_motion_job(settings, stage):
    c, head = make(settings)
    started, resume = asyncio.Event(), asyncio.Event()
    original_preflight = c._hardware_preflight
    original_command = head.command

    async def gated_preflight(robot_id):
        await original_preflight(robot_id)
        started.set()
        await resume.wait()

    async def gated_command(command):
        result = await original_command(command)
        if command in {"arm", "armdrive"}:
            started.set()
            await resume.wait()
        return result

    try:
        await c.operator_arm("robot-01")
        if stage == "preflight":
            c._hardware_preflight = gated_preflight
        elif stage == "arm_receipt":
            head.command = gated_command
        job = c.manual("robot-01", "drive 10 10 100")
        if stage != "queued":
            await asyncio.wait_for(started.wait(), timeout=2)
        c.set_voice_state(active_robots={"robot-02"})
        resume.set()
        await asyncio.wait_for(c.tasks[job.id], timeout=2)
        assert job.state == "failed"
        assert "Voice priority" in job.error
        assert head.commands == (
            ["armdrive", "halt"] if stage == "arm_receipt" else ["halt"]
        )
        assert c._fleet_motion_owner is None
    finally:
        resume.set()
        await c.close()


@pytest.mark.parametrize("during_preflight", [False, True])
@pytest.mark.parametrize("awake,continuous,fresh", [
    (129.5, 529.5, True), (131, 531, False), (101, 561, False),
    (130, 501, False), (101, 530, False), (99, 501, False),
    (101, 499, False), (float("nan"), 501, False), (101, float("nan"), False),
])
async def test_deferred_motion_expiry_rechecked_after_preflight(
    settings, monkeypatch, during_preflight, awake, continuous, fresh,
):
    from desk_robot import controller

    c, head = make(settings)
    now = (100, 500)
    monkeypatch.setattr(controller, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(controller, "continuous_monotonic", lambda: now[1])
    started, resume = asyncio.Event(), asyncio.Event()
    original = c._hardware_preflight
    task = None

    async def gated_preflight(robot_id):
        await original(robot_id)
        started.set()
        await resume.wait()

    try:
        await c.operator_arm("robot-01")
        c.set_voice_state(active_robots={"robot-02"})
        request = c.defer_motion(
            "robot-01", "manual", submit_fn=lambda: SimpleNamespace(id="submitted"),
        )
        c.set_voice_state(active_robots=set())
        c._hardware_preflight = gated_preflight
        task = asyncio.create_task(c.dispatch_next_deferred())
        if during_preflight:
            await asyncio.wait_for(started.wait(), timeout=2)
        now = (awake, continuous)
        resume.set()
        result = await asyncio.wait_for(task, timeout=2)
        assert started.is_set() == (during_preflight or fresh)
        assert not c._deferred_voice_queue
        if fresh:
            assert result.id == request.job_id == "submitted"
            assert request.state == "dispatched"
            assert c.permits["robot-01"] == awake + 5
            assert c._permit_continuous_deadlines["robot-01"] == continuous + 5
        else:
            assert result is None and request.job_id is None
            assert request.state == "expired"
            assert not c.permits and not c._permit_continuous_deadlines
        assert not c.jobs
        assert head.commands == []
    finally:
        resume.set()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        await c.close()


@pytest.mark.parametrize("wait", [0, -1, True, float("nan"), float("inf")])
async def test_invalid_deferred_window_retires_permit(settings, wait):
    c, _ = make(settings)
    try:
        await c.operator_arm("robot-01")
        with pytest.raises(OperationError):
            c.defer_motion("robot-01", "manual", submit_fn=pytest.fail, max_wait_seconds=wait)
        assert not c._deferred_voice_queue and not c._deferred_requests
        assert not c.permits and not c._permit_continuous_deadlines
    finally:
        await c.close()


async def test_motion_disabled_during_operator_preflight_never_creates_permit(settings):
    settings.mode = "hardware"
    started, resume = asyncio.Event(), asyncio.Event()
    head = HardwareStatusHead("robot-01")
    original_status = head.status

    async def delayed_status():
        started.set()
        await resume.wait()
        return await original_status()

    head.status = delayed_status
    c = Coordinator(settings, {"robot-01": head}, SimulationVision())
    pending = asyncio.create_task(c.operator_arm("robot-01"))
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        settings.robots[0].motion_enabled = False
        resume.set()
        with pytest.raises(OperationError, match="motion_enabled=false"):
            await asyncio.wait_for(pending, timeout=1)
        assert "robot-01" not in c.permits
        assert head.commands == []
    finally:
        resume.set()
        await asyncio.gather(pending, return_exceptions=True)
        await c.close()


@pytest.mark.parametrize("stage", ["queued", "preflight", "arm_receipt"])
async def test_motion_disabled_before_manual_dispatch(settings, stage):
    settings.mode = "hardware"
    started, resume = asyncio.Event(), asyncio.Event()
    head = HardwareStatusHead("robot-01")
    original_status = head.status
    original_command = head.command
    c = Coordinator(settings, {"robot-01": head}, SimulationVision())

    async def gated_status():
        started.set()
        await resume.wait()
        return await original_status()

    async def gated_command(command):
        result = await original_command(command)
        if command in {"arm", "armdrive"}:
            started.set()
            await resume.wait()
        return result

    try:
        await c.operator_arm("robot-01")
        if stage == "preflight":
            head.status = gated_status
        elif stage == "arm_receipt":
            head.command = gated_command
        job = c.manual("robot-01", "drive 20 20 100")
        if stage != "queued":
            await asyncio.wait_for(started.wait(), timeout=1)
        settings.robots[0].motion_enabled = False
        resume.set()
        await asyncio.wait_for(c.tasks[job.id], timeout=2)
        assert job.state == "failed"
        assert "motion_enabled=false" in job.error
        assert job.result is None
        assert head.commands == (
            ["armdrive", "halt"] if stage == "arm_receipt" else ["halt"]
        )
        assert "robot-01" not in c.permits
        assert c._fleet_motion_owner is None
    finally:
        resume.set()
        await c.close()


@pytest.fixture
async def simulated_motion_clock(monkeypatch):
    """Keep the controller, tactile ADC and simulated WROOM on one replay clock."""
    from desk_robot import controller, grasp_feedback, operations, simulator
    from desk_robot.virtual_desk import VirtualDeskClock

    loop = asyncio.get_running_loop()
    clock = VirtualDeskClock()
    replay = SimpleNamespace(monotonic=lambda: clock.now_s)
    for module in (controller, grasp_feedback, simulator):
        monkeypatch.setattr(module, "time", replay)
    for module in (controller, grasp_feedback, operations):
        monkeypatch.setattr(module, "continuous_monotonic", replay.monotonic)
    monkeypatch.setattr(operations, "monotonic", replay.monotonic)
    monkeypatch.setattr(loop, "time", replay.monotonic)

    # Decode the synthetic JPEGs fully without racing an OS thread against virtual time.
    def run_inline(_executor, func, *args):
        async def run():
            return func(*args)

        return loop.create_task(run())

    monkeypatch.setattr(loop, "run_in_executor", run_inline)

    # Advance once per loop turn so the real keeper, watchdog and deadlines all run.
    def tick():
        nonlocal timer
        clock.advance_ms(1)
        timer = loop.call_soon(tick)

    timer = loop.call_soon(tick)
    try:
        yield clock
    finally:
        timer.cancel()


@pytest.mark.parametrize("release_frozen,dropped,lost_terminal", [
    pytest.param(False, False, False, id="False-False"),
    pytest.param(True, False, False, id="True-False"),
    pytest.param(False, True, False, id="False-True"),
    pytest.param(False, True, True, id="drop-with-overlapping-stop"),
])
async def test_tactile_pickup_fleet_owner_covers_contact_release_and_halt(
    settings, tmp_path, release_frozen, dropped, lost_terminal, simulated_motion_clock,
):
    """Replay real Mac grasp code with synthetic WROOM and live-frame receipts."""
    import json

    calibration = json.loads(settings.robots[0].calibration.read_text())
    calibration.update(
        simulation_only=False, hold_seconds=3, robot_id="robot-01",
        grip_force_delta_raw=100, grip_force_limit_raw=500,
        pickup_floor_clearance_mm=0.25,
        head_device_id="xiaozhi-01",
    )
    measured = tmp_path / "synthetic-grasp-calibration.json"
    measured.write_text(json.dumps(calibration))
    settings.robots[0].calibration = measured
    settings.robots[0].device_id = "xiaozhi-01"
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    c, _ = make(settings)
    head = HardwareStatusHead("robot-01")
    head.position = [100.0, 120.0]
    peer = HardwareStatusHead("robot-02")
    c.heads.update({"robot-01": head, "robot-02": peer})
    clock = simulated_motion_clock
    loop = asyncio.get_running_loop()
    contact_pending = loop.create_future()
    allow_contact = asyncio.Event()
    halt_pending = loop.create_future()
    allow_halt = asyncio.Event()
    seq = 0
    release_polls = 0
    open_angle = calibration.get("grip_open", 60)
    closed_angle = calibration.get("grip_closed", 110)
    commanded_grip = open_angle
    commanded_lift = calibration.get("lift_up", 110)
    open_command = f"grip {open_angle}"
    lift_command = f"lift {calibration.get('lift_up', 110)}"
    original_command = head.command
    original_status = head.status

    async def status():
        nonlocal release_polls
        body = await original_status()
        head._watchdog(clock.now_ms)
        result = {**body, "armed": head.armed, "imu": {**body["imu"], "boot_id": 1},
                  "servo": {"attached": True, "position_source": "commanded",
                            "lift": commanded_lift, "lift_target": commanded_lift,
                            "grip": commanded_grip, "grip_target": commanded_grip,
                            "settled": True}}
        if head.commands.count(open_command) == 2:
            release_polls += 1
            partial = open_angle + (4 if closed_angle > open_angle else -4)
            grip_pos = partial if release_frozen or release_polls == 1 else open_angle
            grip_tgt = partial if release_frozen else open_angle
            result["servo"] = {
                "attached": True, "position_source": "commanded",
                "lift": commanded_lift, "lift_target": commanded_lift,
                "grip": grip_pos,
                "grip_target": grip_tgt,
                "settled": grip_pos == grip_tgt,
            }
        return result

    async def aux_status():
        nonlocal seq
        seq += 1
        if head.gripped and not contact_pending.done():
            contact_pending.set_result(None)
            await allow_contact.wait()
        return {
            "robot_id": head.id,
            "force": {
                "jaw_valid": True, "calibrated": False,
                "adc": [0, 350 if head.gripped and not (
                    dropped and lift_command in head.commands
                ) else 100],
                "jaw_seq": seq, "jaw_age_ms": 0, "boot_id": 1,
            },
        }

    async def command(value):
        nonlocal commanded_grip, commanded_lift
        if value == lift_command and head.commands.count(open_command) == 2:
            assert not release_frozen
            assert release_polls >= 2, "Lift withdrawal preceded commanded jaw opening"
        receipt = await original_command(value)
        if value.startswith("grip "):
            commanded_grip = int(value.split()[1])
        elif value.startswith("lift "):
            commanded_lift = int(value.split()[1])
        if value == "halt":
            if not halt_pending.done():
                halt_pending.set_result(None)
                await allow_halt.wait()
                if lost_terminal:
                    raise RuntimeError("Lost pickup HALT receipt")
            elif lost_terminal:
                # The second HALT has reached the simulated body. Lose only the first reply.
                allow_halt.set()
        return receipt

    head.status = status
    head.aux_status = aux_status
    head.command = command
    frames = []
    lifted_frames_ms = []

    async def wait_for_frame(robot_id, after, *, sources, timeout_s):
        assert robot_id == head.id
        await asyncio.sleep(0)  # The next frame must follow the motion fence.
        jpeg = await head.snapshot()
        if head.lifted:
            lifted_frames_ms.append(clock.now_ms)
        frames[:] = [SimpleNamespace(
            source="proactive", jpeg=jpeg, received_at=clock.now_s,
        )]
        return frames[0]

    c.multimodal = SimpleNamespace(
        settings=settings,
        stream_owns_camera=lambda _id: True,
        motion_camera_scope=lambda _: lambda: True,
        status=lambda _id: {"camera_stream_connected": True},
        hub=SimpleNamespace(frames={head.id: frames}),
        wait_for_motion_frame=wait_for_frame,
    )
    try:
        await c.operator_arm(head.id)
        await c.operator_arm(peer.id)
        job = c.pickup(head.id, "key")

        async def expect_phase(expected, timeout):
            # A failed pickup can already be blocked on our HALT receipt.
            done, _ = await asyncio.wait(
                {expected, halt_pending, c.tasks[job.id]}, timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            assert done == {expected}, (
                f"{job.state=} {job.error=} {job.events=} {head.commands=} "
                f"contact={contact_pending.done()} halt={halt_pending.done()}"
            )

        # Admission is synchronous, even before the pickup task runs.
        assert c._fleet_motion_owner == job.id
        with pytest.raises(OperationError, match="one moving pet"):
            c.manual(peer.id, "drive 10 10 100")
        await expect_phase(contact_pending, timeout=12)
        assert head.gripped and c._fleet_motion_owner == job.id
        assert job.state == "running" and job.result is None
        with pytest.raises(OperationError, match="one moving pet"):
            c.manual(peer.id, "drive 10 10 100")
        with pytest.raises(OperationError, match="Robot busy"):
            await c.operator_arm(head.id)
        assert "robot-02" in c.permits and peer.commands == []
        contact_command_count = len(head.commands)
        allow_contact.set()

        await expect_phase(halt_pending, timeout=10)
        assert c.host_stop_state(head.id)["state"] == "pending"
        assert c.host_stop_state(peer.id)["state"] == "fleet_blocked"
        assert not c.tasks[job.id].done()
        # An operation failure does not settle the pending stop.
        if dropped:
            assert job.state == "failed" and "object_lost" in job.error
            assert head.commands.count(open_command) == 1
            assert any(event.startswith("object_lost:") for event in job.events)
        else:
            assert not head.gripped, (job.error, job.events, head.commands)
            assert len(lifted_frames_ms) == 2
            assert lifted_frames_ms[1] - lifted_frames_ms[0] >= 3000
        assert c._fleet_motion_owner == job.id and job.result is None
        assert not any(cmd.startswith("drive ") for cmd in head.commands[contact_command_count:])
        with pytest.raises(OperationError, match="one moving pet"):
            c.manual(peer.id, "drive 10 10 100")
        assert peer.commands == []
        if lost_terminal:
            urgent = await c._tracked_stop(head.id, explicit_recovery=False)
            assert urgent["ok"] and allow_halt.is_set()
        else:
            allow_halt.set()
        await c.tasks[job.id]
        if lost_terminal:
            assert "STOP failed" in job.error and not head.armed
            assert not any(event.startswith("stop acknowledged;") for event in job.events)
            assert c.host_stop_state(head.id)["state"] == "unconfirmed"
            assert c.host_stop_state(peer.id)["state"] == "fleet_blocked"
            assert c._fleet_motion_owner == job.id
            with pytest.raises(OperationError, match="one moving pet"):
                c.manual(peer.id, "drive 10 10 100")
            assert not peer.commands
            assert (await c.stop(head.id))["ok"]
            assert c.host_stop_state(head.id)["state"] == "idle_or_confirmed"
        if dropped:
            assert job.state == "failed"
            assert job.result is None
            assert "object_lost:" in job.error
            assert head.commands.count(open_command) == 1
            assert head.commands.count(lift_command) == 1
            lift_index = head.commands.index(lift_command)
            assert not any(cmd.startswith("grip ") for cmd in head.commands[lift_index:])
        elif release_frozen:
            assert job.state == "failed"
            assert job.result is None
            assert head.commands.count(lift_command) == 1
            assert "Gripper commanded target not confirmed" in job.error
        else:
            assert job.state == "succeeded", job.error
            assert job.result["placed_visually_verified"]
            assert job.result["physical_acceptance_pass"] is False
            assert head.commands.count(lift_command) == 2
        assert any(event.startswith("tactile contact delta=") for event in job.events)
        assert c._fleet_motion_owner is None

        next_job = c.manual(peer.id, "drive 10 10 100")
        await c.tasks[next_job.id]
        assert next_job.state == "succeeded", next_job.error
        assert peer.commands.count("drive 10 10 100") == 1
        assert peer.commands[-1] == "halt"
    finally:
        allow_contact.set()
        allow_halt.set()
        await c.close()


async def test_pickup_camera_receipts_follow_motion_and_hold_boundaries(settings):
    """A cached frame newer than the last observation may still predate actuation."""
    c, head = make(settings)
    original_command = head.command
    original_observe = c._observe
    latest_motion_at = float("-inf")
    first_held_at = None
    checked = []

    async def command(value):
        nonlocal latest_motion_at
        result = await original_command(value)
        if value.startswith(("grip ", "lift ", "drive ")) or value == "stop":
            latest_motion_at = time.monotonic()
        return result

    async def observe(robot_id, target, calibration, *, after, camera_grant):
        nonlocal first_held_at
        # This is the actual cutoff passed to the live MJPEG selector, even
        # though the simulator itself always takes a fresh synthetic image.
        assert after >= latest_motion_at
        result = await original_observe(
            robot_id, target, calibration, after=after, camera_grant=camera_grant,
        )
        checked.append(after)
        if (
            head.commands.count(f"lift {calibration.lift_up}") == 1
            and head.commands.count(f"grip {calibration.grip_open}") == 1
        ):
            if first_held_at is None:
                first_held_at = result[1]
            else:
                assert after >= first_held_at + calibration.hold_seconds
        return result

    head.command = command
    c._observe = observe
    try:
        await c.operator_arm("robot-01")
        job = c.pickup("robot-01", "key")
        await c.tasks[job.id]
        assert job.state == "succeeded", job.error
        assert len(checked) >= 6
        assert first_held_at is not None
        assert job.result["physical_acceptance_pass"] is False
    finally:
        await c.close()


@pytest.mark.parametrize("phase", ["grip", "lift", "drive", "stop"])
async def test_pickup_fails_when_command_ack_is_lost(settings, phase):
    c, head = make(settings)
    original = head.command

    async def dropped_ack(command):
        receipt = await original(command)
        if command.split()[0] == phase:
            return None
        return receipt

    head.command = dropped_ack
    try:
        await c.operator_arm("robot-01")
        job = c.pickup("robot-01", "key")
        await c.tasks[job.id]
        assert job.state == "failed"
        assert "Unmatched or failed command ACK" in job.error
        assert job.result is None
        assert head.commands[-1] == "halt"
    finally:
        await c.close()


async def test_pickup_final_inference_cannot_hide_body_disarm(settings):
    c, head = make(settings)
    original = c._observe
    placement_frames = 0

    async def observe(robot_id, target, calibration, *, after, camera_grant):
        nonlocal placement_frames
        result = await original(
            robot_id, target, calibration, after=after, camera_grant=camera_grant,
        )
        if head.commands.count(f"lift {calibration.lift_up}") == 2:
            placement_frames += 1
            if placement_frames == 2:
                head.armed = False
        return result

    c._observe = observe
    try:
        await c.operator_arm("robot-01")
        job = c.pickup("robot-01", "key")
        await c.tasks[job.id]
        assert placement_frames == 2
        assert job.state == "failed"
        assert job.result is None
        assert head.commands[-1] == "halt"
        assert "two frames support placement after jaw withdrawal" not in job.events
    finally:
        await c.close()


async def test_cancelled_arm_receipt_cannot_start_motion_workers(settings):
    c, head = make(settings)
    entered = asyncio.Event()
    original = head.command

    async def stubborn_arm(command):
        if command in {"arm", "armdrive"}:
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                pass
        return await original(command)

    head.command = stubborn_arm
    try:
        await c.operator_arm("robot-01")
        job = c.manual("robot-01", "drive 20 20 100")
        await asyncio.wait_for(entered.wait(), timeout=1)
        c.tasks[job.id].cancel()
        await asyncio.wait_for(c.tasks[job.id], timeout=2)
        assert job.state == "cancelled"
        assert job.result is None
        assert head.commands[-1] == "halt"
        assert "drive 20 20 100" not in head.commands
        assert "keepalive" not in head.commands
        assert not head.armed
    finally:
        await c.close()


async def test_dock_inhibition_retires_permit_until_explicit_operator_arm(settings):
    c, head = make(settings)
    try:
        await c.operator_arm("robot-01")
        epoch = c._permit_epoch["robot-01"]
        c.set_dock_charge_inhibition("robot-01", True)
        assert c._permit_epoch["robot-01"] > epoch
        with pytest.raises(OperationError, match="seated or powered"):
            await c.operator_arm("robot-01")
        c.set_dock_charge_inhibition("robot-01", False)
        with pytest.raises(OperationError, match="permit"):
            c.manual("robot-01", "drive 20 20 100")
        assert head.commands == []
        assert (await c.operator_arm("robot-01"))["operator_permit"] is True
    finally:
        await c.close()


async def test_dock_inhibition_supersedes_inflight_operator_preflight(settings):
    c, head = make(settings)
    started, resume = asyncio.Event(), asyncio.Event()

    async def delayed_preflight(_robot_id):
        started.set()
        await resume.wait()

    c._hardware_preflight = delayed_preflight
    pending = asyncio.create_task(c.operator_arm("robot-01"))
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        c.set_dock_charge_inhibition("robot-01", True)
        c.set_dock_charge_inhibition("robot-01", False)
        resume.set()
        with pytest.raises(OperationError, match="superseded"):
            await asyncio.wait_for(pending, timeout=1)
        assert "robot-01" not in c.permits
        assert head.commands == []
    finally:
        resume.set()
        await asyncio.gather(pending, return_exceptions=True)
        await c.close()


@pytest.mark.parametrize(
    "bad_receipt", ["negative", "foreign", "pulse", "missing", "integer", "non_object"],
)
async def test_five_contenders_hold_fleet_until_matched_terminal_halt(settings, bad_receipt):
    from desk_robot.transport import HeadError

    settings.robots.extend(
        settings.robots[0].model_copy(update={
            "id": f"robot-{index:02d}",
            "name": f"Pet {index}",
            "token_env": f"DESK_ROBOT_HEAD_{index:02d}_TOKEN",
        })
        for index in range(3, 6)
    )
    ids = [robot.id for robot in settings.robots]
    halt_entered = asyncio.Event()
    release_halt = asyncio.Event()

    class GatedHead(SimulatedHead):
        reject_halt = True

        async def command(self, command):
            if command != "halt" or not self.reject_halt:
                return await super().command(command)
            halt_entered.set()
            await release_halt.wait()
            receipt = {"ok": True, "robot_id": self.id, "reply": "OK halt"}
            if bad_receipt == "non_object":
                return None
            if bad_receipt == "missing":
                return {}
            receipt.update({
                "negative": {"ok": False},
                "foreign": {"robot_id": "robot-99"},
                "pulse": {"reply": "OK stop"},
                "integer": {"ok": 1},
            }[bad_receipt])
            return receipt

    heads = {robot_id: GatedHead(robot_id) for robot_id in ids}
    c = Coordinator(settings, heads, SimulationVision())
    launch = asyncio.Event()

    async def request(robot_id):
        await launch.wait()
        return c.manual(robot_id, "drive 10 10 100")

    try:
        await asyncio.gather(*(c.operator_arm(robot_id) for robot_id in ids))
        contenders = [asyncio.create_task(request(robot_id)) for robot_id in ids]
        launch.set()
        results = await asyncio.gather(*contenders, return_exceptions=True)
        winners = [result for result in results if isinstance(result, Job)]
        assert len(winners) == 1
        assert sum(isinstance(result, OperationError) for result in results) == 4
        owner = winners[0]
        peers = [robot_id for robot_id in ids if robot_id != owner.robot_id]
        for robot_id in peers:
            heads[robot_id].reject_halt = False
        await asyncio.wait_for(halt_entered.wait(), timeout=0.8)
        assert c._fleet_motion_owner == owner.id
        for robot_id in peers:
            with pytest.raises(OperationError, match="one moving pet"):
                c.manual(robot_id, "drive 10 10 100")
            assert heads[robot_id].commands == []
        release_halt.set()
        await c.tasks[owner.id]
        assert owner.state == "failed"
        assert c._fleet_motion_owner == owner.id
        with pytest.raises(HeadError, match="mismatched"):
            await c.stop(owner.robot_id)
        # Another robot's valid halt cannot release the uncertain owner.
        await c.stop(peers[0])
        for robot_id in peers[1:]:
            with pytest.raises(OperationError, match="one moving pet"):
                c.manual(robot_id, "drive 10 10 100")
            assert heads[robot_id].commands == []
        heads[owner.robot_id].reject_halt = False
        receipt = await c.stop(owner.robot_id)
        assert receipt["robot_id"] == owner.robot_id
        assert receipt["reply"] == "OK halt"
        assert c._fleet_motion_owner is None
        assert not heads[owner.robot_id].armed
        following = c.manual(peers[1], "drive 10 10 100")
        await c.tasks[following.id]
        assert following.state == "succeeded"
    finally:
        release_halt.set()
        for head in heads.values():
            head.reject_halt = False
        await c.close()


@pytest.mark.parametrize("armed", [True, False])
@pytest.mark.parametrize("fault", [
    "floor_out_of_range", "front_obstacle", "stale_sample",
    "missing_sample", "bus_failure",
])
async def test_running_health_preserves_reported_wroom_fault(settings, armed, fault):
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    head.body_status["armed"] = armed
    head.body_status["safety"] = {"required": True, "ready": False, "fault": fault}
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        with pytest.raises(OperationError, match=f"WROOM safety fault={fault}$"):
            await coordinator._assert_armed_health("robot-01")
        assert not head.commands
    finally:
        await coordinator.close()


@pytest.mark.parametrize(("reported_id", "fault"), [
    ("robot-02", "floor_out_of_range"),
    ("robot-01", "none"),
    ("robot-01", "bad\nvalue"),
    ("robot-01", True),
    ("robot-01", "a" * 41),
    ("robot-01", None),
])
async def test_running_health_does_not_attribute_foreign_or_invalid_fault(
    settings, reported_id, fault,
):
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    head.body_status["robot_id"] = reported_id
    head.body_status["armed"] = False
    head.body_status["safety"] = {"required": True, "ready": False, "fault": fault}
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    callbacks = []
    coordinator.on_robot_stop = callbacks.append
    try:
        with pytest.raises(OperationError) as exc:
            await coordinator._assert_armed_health("robot-01")
        assert str(exc.value) == "Operation stopped: body disarmed or unavailable"
        assert not head.commands
        assert callbacks == []
    finally:
        await coordinator.close()


async def test_optional_revocation_failure_keeps_fault_and_halt_owned(settings, caplog):
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    head.body_status["safety"] = {
        "required": True, "ready": False, "fault": "floor_out_of_range",
    }
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())

    def broken_callback(_robot):
        raise RuntimeError("optional consumer unavailable")

    coordinator.on_robot_stop = broken_callback
    try:
        with pytest.raises(OperationError, match="local safety not clear"):
            await coordinator.operator_arm("robot-01")
        assert "robot-01" not in coordinator.permits
        with pytest.raises(OperationError, match="local fault latched"):
            await coordinator.operator_arm("robot-01")
        assert (await coordinator.stop_for_local_fault("robot-01"))["ok"]
        assert head.commands[-1] == "halt"
        assert "Optional work revocation failed for robot-01" in caplog.text
    finally:
        await coordinator.close()


def test_expired_permit_removes_only_its_owner(monkeypatch):
    monkeypatch.setattr("desk_robot.controller.time", SimpleNamespace(monotonic=lambda: 100.0))
    owner = SimpleNamespace(permits={"robot-01": 99.0, "robot-02": 101.0})
    Coordinator._require_live_permit(owner, "robot-02")
    with pytest.raises(OperationError, match="expired"):
        Coordinator._require_live_permit(owner, "robot-01")
    assert owner.permits == {"robot-02": 101.0}
    with pytest.raises(OperationError, match="missing"):
        Coordinator._require_live_permit(owner, "robot-01")
    assert owner.permits == {"robot-02": 101.0}


@pytest.mark.parametrize("source", ["callback", "preflight", "active_health"])
async def test_local_fault_halt_survives_healthy_telemetry_until_explicit_recovery(
    settings, source,
):
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        await coordinator.operator_arm("robot-01")
        head.body_status["safety"] = {
            "required": True, "ready": False, "fault": "floor_out_of_range",
        }
        if source == "callback":
            assert (await coordinator.stop_for_local_fault("robot-01"))["ok"]
        elif source == "preflight":
            with pytest.raises(OperationError, match="local safety not clear"):
                await coordinator.operator_arm("robot-01")
        else:
            head.body_status["armed"] = True
            with pytest.raises(OperationError, match="floor_out_of_range"):
                await coordinator._assert_armed_health("robot-01")
        assert "robot-01" not in coordinator.permits
        # A recovered transport or a fresh body boot may report a healthy
        # disarmed body. That observation must not serve as a recovery request.
        head.body_status["armed"] = False
        head.body_status["safety"] = {"required": True, "ready": True, "fault": "none"}
        assert (await head.status())["safety"]["ready"]
        with pytest.raises(OperationError, match="local fault latched"):
            await coordinator.operator_arm("robot-01")
        assert (await coordinator.stop_for_local_fault("robot-01"))["ok"]
        with pytest.raises(OperationError, match="local fault latched"):
            await coordinator.operator_arm("robot-01")
        assert (await coordinator.stop("robot-01"))["ok"]
        assert (await coordinator.operator_arm("robot-01"))["operator_permit"]
        assert all(command == "halt" for command in head.commands)
    finally:
        await coordinator.close()


async def test_pickup_calibration_identity_and_whitespace_validation(settings, tmp_path):
    """Hardware pickup rejects wrong/missing robot/head identity before granting permits."""
    import json

    from desk_robot.calibration import Calibration
    from pydantic import ValidationError

    base = json.loads(settings.robots[0].calibration.read_text())
    for bad_field in ("robot_id", "head_device_id"):
        with pytest.raises(ValidationError):
            Calibration.model_validate({**base, bad_field: "   "})

    settings.robots[0].device_id = "xiaozhi-01"
    settings.voice_vision_tools_enabled = True
    settings.robots[0].motion_enabled = True

    def make_cal(path, **overrides):
        data = {
            **base,
            "simulation_only": False,
            "hold_seconds": 3,
            "grip_force_delta_raw": 100,
            "grip_force_limit_raw": 500,
            "pickup_floor_clearance_mm": 0.25,
        }
        data.update(overrides)
        path.write_text(json.dumps(data))
        return path

    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    c = Coordinator(settings, {"robot-01": head, "robot-02": HardwareStatusHead("robot-02")},
                    SimulationVision())
    c.multimodal = SimpleNamespace(
        settings=settings,
        stream_owns_camera=lambda _id: True,
        motion_camera_scope=lambda _: lambda: True,
        status=lambda _id: {"camera_stream_connected": True},
        hub=SimpleNamespace(frames={"robot-01": []}),
    )
    try:
        cases = [
            (None, "xiaozhi-01", ValueError, "Calibration has no robot_id"),
            ("robot-01", None, OperationError, "bound to this robot and head device"),
            ("robot-02", "xiaozhi-01", ValueError, "Calibration robot_id does not match"),
            ("robot-01", "xiaozhi-99", OperationError, "head device identity mismatched"),
        ]
        for idx, (cal_rid, cal_hid, exc_type, pattern) in enumerate(cases):
            cal_path = make_cal(
                tmp_path / f"cal-{idx}.json",
                robot_id=cal_rid,
                head_device_id=cal_hid,
            )
            settings.robots[0].calibration = cal_path
            with pytest.raises(exc_type, match=pattern):
                c.pickup("robot-01", "key")
            assert "robot-01" not in c.permits
            assert head.commands == []

        # Simulation mode keeps legacy compatibility when identity is omitted,
        # while still rejecting explicit identity mismatches.
        settings.mode = "simulation"
        sim_c, sim_head = make(settings)
        try:
            legacy_cal = make_cal(
                tmp_path / "sim-legacy.json", simulation_only=True,
                robot_id=None, head_device_id=None,
            )
            settings.robots[0].calibration = legacy_cal
            await sim_c.operator_arm("robot-01")
            job = sim_c.pickup("robot-01", "key")
            assert job.robot_id == "robot-01"
            await sim_c.stop("robot-01")

            wrong_cal = make_cal(
                tmp_path / "sim-wrong.json", simulation_only=True,
                robot_id="robot-02", head_device_id="xiaozhi-01",
            )
            settings.robots[0].calibration = wrong_cal
            with pytest.raises(ValueError, match="Calibration robot_id does not match"):
                sim_c.pickup("robot-01", "key")
        finally:
            await sim_c.close()
    finally:
        await c.close()


@pytest.mark.parametrize("motor_backend, target_pos", [
    ("stepper_28byj48", [130.0, 120.0]),
    ("stepper_28byj48", [100.0, 91.0]),
    ("dc_pwm_guarded", [130.0, 120.0]),
])
async def test_hardware_guarded_pickup_rejects_lateral_or_rear_target_before_grip_or_lift(
    settings, tmp_path, motor_backend, target_pos,
):
    """Guarded WROOM hardware profiles refuse lateral/rear pickup before grip/lift/drive."""
    import json
    import time

    calibration = json.loads(settings.robots[0].calibration.read_text())
    calibration.update(
        simulation_only=False, hold_seconds=3,
        grip_force_delta_raw=100, grip_force_limit_raw=500,
        pickup_floor_clearance_mm=0.25,
        robot_id="robot-01", head_device_id="xiaozhi-01",
    )
    measured = tmp_path / "guarded-pickup-cal.json"
    measured.write_text(json.dumps(calibration))
    settings.robots[0].calibration = measured
    settings.robots[0].device_id = "xiaozhi-01"
    settings.robots[0].motor_backend = motor_backend
    settings.robots[0].motion_enabled = True
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True

    c, _ = make(settings)
    head = HardwareStatusHead("robot-01")
    head.body_status["backend"] = motor_backend
    head.position = list(target_pos)
    orig_cmd = head.command

    async def cmd(value):
        if value in {"arm", "armdrive"}:
            head.body_status["armed"] = True
        elif value in {"halt", "disarm"}:
            head.body_status["armed"] = False
        return await orig_cmd(value)

    head.command = cmd
    c.heads.update({"robot-01": head, "robot-02": HardwareStatusHead("robot-02")})
    frames = []

    async def wait_for_frame(robot_id, after, *, sources, timeout_s):
        frames[:] = [SimpleNamespace(
            source="proactive", jpeg=await head.snapshot(), received_at=time.monotonic(),
        )]
        return frames[0]

    c.multimodal = SimpleNamespace(
        settings=settings,
        stream_owns_camera=lambda _id: True,
        motion_camera_scope=lambda _: lambda: True,
        status=lambda _id: {"camera_stream_connected": True},
        hub=SimpleNamespace(frames={"robot-01": frames}),
        wait_for_motion_frame=wait_for_frame,
    )
    try:
        await c.operator_arm("robot-01")
        job = c.pickup("robot-01", "key")
        await c.tasks[job.id]
        assert job.state == "failed"
        assert "differential turn or reverse" in job.error
        assert not any(
            cmd.startswith(("grip ", "lift ", "drive ")) for cmd in head.commands
        )
    finally:
        await c.close()


async def test_hardware_battery_preflight_and_active_soc_thresholds(settings):
    """Preflight enforces 3350 mV / 5% SoC; active health enforces 3300 mV / 3% SoC."""
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    c = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        for power in (
            {"fuel_valid": True, "cell_mv": 3349, "soc_centi": 500},
            {"fuel_valid": True, "cell_mv": 3350, "soc_centi": 499},
        ):
            head.body_status["power"] = power
            with pytest.raises(
                OperationError,
                match=r"Hardware preflight: battery critical \(<3350 mV or <5% SoC\)",
            ):
                await c._hardware_preflight("robot-01")

        head.body_status["power"] = {"fuel_valid": "bad", "cell_mv": 3900, "soc_centi": 8000}
        with pytest.raises(OperationError):
            await c._hardware_preflight("robot-01")

        # Explicit fuel_valid=False with clean WROOM status defers to WROOM cutoff,
        # while malformed/active depletion is still caught cleanly.
        head.body_status["power"] = {"fuel_valid": False, "cell_mv": 3900, "soc_centi": 8000}
        await c._hardware_preflight("robot-01")

        head.body_status["armed"] = True
        head.body_status["power"] = {"fuel_valid": True, "cell_mv": 3350, "soc_centi": 499}
        assert await c._assert_armed_health("robot-01")
        head.body_status["power"] = {"fuel_valid": True, "cell_mv": 3300, "soc_centi": 300}
        assert await c._assert_armed_health("robot-01")

        for power in (
            {"fuel_valid": True, "cell_mv": 3350, "soc_centi": 299},
            {"fuel_valid": True, "cell_mv": 3299, "soc_centi": 300},
            {"fuel_valid": "bad", "cell_mv": 3900, "soc_centi": 8000},
        ):
            head.body_status["power"] = power
            with pytest.raises(OperationError):
                await c._assert_armed_health("robot-01")
    finally:
        await c.close()


async def test_idle_failed_stop_exposes_host_stop_state_until_explicit_operator_recovery(
    settings, tokens, monkeypatch,
):
    """Unconfirmed idle STOP stays visible across API and context until ACK."""
    from pathlib import Path

    import httpx
    from desk_robot.api import create_app
    from desk_robot.multimodal import CameraFrameHub
    from desk_robot.transport import HeadError
    from desk_robot.vision import SceneChange

    overlay_dir = str(Path(__file__).resolve().parents[1] / "laptop/server/overlay")
    monkeypatch.syspath_prepend(overlay_dir)
    import desk_robot_voice_intents as intents

    app = create_app(settings)
    operator_headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool_headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}

    async with app.router.lifespan_context(app):
        runtime = app.state.runtime
        coord = runtime.coordinator
        async def _noop_close():
            return None

        visual = SimpleNamespace(
            hub=CameraFrameHub(["robot-01", "robot-02"]),
            stream_owns_camera=lambda _robot_id: False,
            prepare_human_turn=lambda *_a, **_kw: None,
            start_speech_frames=lambda *_a, **_kw: None,
            voice_started=lambda *_a, **_kw: None,
            voice_ended=lambda *_a, **_kw: None,
            voice_interrupted=lambda *_a, **_kw: None,
            close=_noop_close,
        )
        runtime.multimodal = visual
        runtime.pet.multimodal = visual
        head = coord.heads["robot-01"]
        orig_command = head.command
        orig_status = head.status
        fail_halt = {"active": True}
        fail_status = {"active": True}

        async def patched_command(cmd, **kwargs):
            if fail_halt["active"] and cmd == "halt":
                raise HeadError("WROOM STOP link lost")
            return await orig_command(cmd, **kwargs)

        async def patched_status():
            if fail_status["active"]:
                raise HeadError("WROOM status timeout")
            return await orig_status()

        monkeypatch.setattr(head, "command", patched_command)
        monkeypatch.setattr(head, "status", patched_status)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            # 1. Fail STOP while idle -> no running jobs, yet sticky STOP unconfirmed.
            with pytest.raises(HeadError, match="WROOM STOP link lost"):
                await coord.stop("robot-01")
            assert not any(not t.done() for t in coord.tasks.values())

            # Audio preempt succeeds, but voice interrupt & snapshot must still keep STOP latched.
            with pytest.raises(OperationError, match="WROOM STOP unconfirmed"):
                await runtime._on_voice_interrupt("robot-01", "speech_start")
            with pytest.raises(OperationError, match="WROOM STOP unconfirmed"):
                await runtime._on_voice_snapshot(frozenset({"robot-01"}), "test", False)
            assert runtime._voice_stop_unconfirmed is True

            # 2. 503 status while head unreachable still exposes host_stop_state & degraded health.
            st_503 = await client.get("/v1/robots/robot-01/status", headers=tool_headers)
            assert st_503.status_code == 503
            body_503 = st_503.json()
            assert body_503["health"]["state"] == "degraded"
            assert body_503["health"]["host_stop"] == "unconfirmed"
            assert body_503["host_stop_state"]["state"] == "unconfirmed"
            assert body_503["host_stop_state"]["blocked"] is True
            assert body_503["host_stop_state"]["explicit_recovery_required"] is True

            # 3. Head telemetry recovers, yet unconfirmed STOP keeps health.state degraded (200).
            fail_status["active"] = False
            st_200 = await client.get("/v1/robots/robot-01/status", headers=tool_headers)
            assert st_200.status_code == 200
            body_200 = st_200.json()
            assert body_200["health"]["state"] == "degraded"
            assert body_200["health"]["host_stop"] == "unconfirmed"
            assert body_200["host_stop_state"]["state"] == "unconfirmed"
            assert body_200["host_stop_state"]["source"] == "mac_coordinator_stop_tracker"

            grounded_status = intents.native_grounded_fact("status", body_200)
            assert grounded_status is not None
            assert grounded_status["host_stop_state"]["state"] == "unconfirmed"
            assert grounded_status["host_stop_state"]["blocked"] is True

            # 4. /v1/pet/robot-01, /interaction-context, and PetController context expose it.
            pet_resp = await client.get("/v1/pet/robot-01", headers=operator_headers)
            assert pet_resp.status_code == 200
            assert pet_resp.json()["host_stop_state"]["state"] == "unconfirmed"

            ctx_resp = await client.get(
                "/v1/pet/robot-01/interaction-context", headers=tool_headers,
            )
            assert ctx_resp.status_code == 200
            ctx_body = ctx_resp.json()
            assert ctx_body["host_stop_state"]["state"] == "unconfirmed"
            assert ctx_body["active_activity_source"] == "mac_coordinator_stop_tracker"
            assert "STOP unconfirmed" in ctx_body["active_activity"]
            assert any(
                item.get("kind") == "host_stop_state"
                for item in ctx_body["current_interaction_timeline"]
            )
            assert "STOP unconfirmed" in ctx_body["model_context"]

            grounded_ctx = intents.native_grounded_fact("interaction-context", ctx_body)
            assert grounded_ctx is not None
            assert grounded_ctx["host_stop_state"]["state"] == "unconfirmed"

            proactive = await runtime.pet._load_proactive_context(
                "robot-01", SceneChange("touch_tap", "Synthetic tap", 0.99),
            )
            assert proactive is not None
            assert "STOP unconfirmed" in proactive[1].interaction

            # 5. Non-operator STOP with working halt link does NOT clear explicit_recovery_required.
            fail_halt["active"] = False
            tool_stop = await client.post("/v1/robots/robot-01/stop", headers=tool_headers)
            assert tool_stop.status_code == 200
            assert coord.host_stop_state("robot-01")["state"] == "unconfirmed"

            # 6. Only explicit operator STOP ACK clears the sticky latch everywhere.
            op_stop = await client.post("/v1/robots/robot-01/stop", headers=operator_headers)
            assert op_stop.status_code == 200
            assert coord.host_stop_state("robot-01")["state"] == "idle_or_confirmed"
            await runtime._on_voice_snapshot(frozenset({"robot-01"}), "test", False)
            await runtime._on_voice_interrupt("robot-01", "speech_end")
            assert runtime._voice_stop_unconfirmed is False

            clean_status = await client.get("/v1/robots/robot-01/status", headers=tool_headers)
            assert clean_status.status_code == 200
            clean_body = clean_status.json()
            assert clean_body["health"]["state"] == "reported"
            assert clean_body["health"]["host_stop"] == "idle_or_confirmed"
            assert clean_body["host_stop_state"]["state"] == "idle_or_confirmed"
            assert "host_stop_state" not in intents.native_grounded_fact("status", clean_body)

            clean_ctx = await client.get(
                "/v1/pet/robot-01/interaction-context", headers=tool_headers,
            )
            assert clean_ctx.status_code == 200
            assert clean_ctx.json()["active_activity"] == ""
            assert clean_ctx.json()["active_activity_source"] is None
            assert clean_ctx.json()["host_stop_state"]["state"] == "idle_or_confirmed"
            assert "host_stop_state" not in intents.native_grounded_fact(
                "interaction-context", clean_ctx.json(),
            )


async def test_status_transport_delay_adds_to_ranging_freshness_at_both_gates(
    settings, monkeypatch,
):
    from types import SimpleNamespace

    from desk_robot import controller as ctrl_mod

    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    head.body_status["power"] = {
        "fuel_valid": True, "cell_mv": 3800, "soc_centi": 7000,
    }
    clock = 100.0
    monkeypatch.setattr(
        ctrl_mod, "time", SimpleNamespace(monotonic=lambda: clock, sleep=time.sleep),
    )

    async def delayed_status():
        nonlocal clock
        clock += 0.020
        return head.body_status

    head.status = delayed_status
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        # 190 ms WROOM age + 20 ms HTTP round-trip = 210 ms > 199 ms preflight cap.
        head.body_status["ranges"]["age_ms"] = [190, 10, 10, 10, 10]
        with pytest.raises(OperationError, match="stale or malformed ranging"):
            await coordinator.operator_arm("robot-01")
        assert "robot-01" not in coordinator.permits
        assert head.commands == []

        # 140 ms WROOM age + 20 ms HTTP round-trip = 160 ms > 150 ms active cap.
        head.body_status["armed"] = True
        head.body_status["ranges"]["age_ms"] = [140, 10, 10, 10, 10]
        with pytest.raises(OperationError, match="local sensor or corridor"):
            await coordinator._assert_armed_health("robot-01")
        assert "robot-01" not in coordinator.permits
    finally:
        await coordinator.close()


@pytest.mark.parametrize(
    "jaw", ["settles", "read_error", "unsettled"], ids=["False", "True", "unsettled"],
)
async def test_hardware_pickup_waits_for_settled_open_jaw_before_lift_down(
    settings, tmp_path, jaw, capsys, simulated_motion_clock,
):
    import json

    from desk_robot.grasp_feedback import _RELIEF_WAIT_S

    calibration = json.loads(settings.robots[0].calibration.read_text())
    calibration.update(
        simulation_only=False, hold_seconds=3, robot_id="robot-01",
        grip_force_delta_raw=100, grip_force_limit_raw=500,
        pickup_floor_clearance_mm=0.25, head_device_id="xiaozhi-01",
    )
    measured = tmp_path / "jaw-before-lift-cal.json"
    measured.write_text(json.dumps(calibration))
    settings.robots[0].calibration = measured
    settings.robots[0].device_id = "xiaozhi-01"
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings.robots = [settings.robots[0]]

    c, _ = make(settings)
    head = HardwareStatusHead("robot-01")
    head.position = [100.0, 120.0]
    c.heads["robot-01"] = head
    open_angle = calibration.get("grip_open", 60)
    down_angle = calibration.get("lift_down", 60)
    commanded_grip = 90
    commanded_lift = calibration.get("lift_up", 110)
    open_ack_at = halt_at = None
    open_polls = 0
    trace = []
    orig_cmd = head.command
    orig_status = head.status

    async def status():
        nonlocal open_polls
        body = await orig_status()
        head._watchdog(round(simulated_motion_clock.now_s * 1000))
        settled = True
        grip_now = commanded_grip
        if f"grip {open_angle}" in head.commands and f"lift {down_angle}" not in head.commands:
            open_polls += 1
            if jaw == "read_error":
                raise OperationError("Gripper commanded target not confirmed")
            if jaw == "unsettled":
                # Matching angles alone do not establish settlement.
                settled = False
            elif open_polls < 3:
                grip_now = min(120, open_angle + 4)
                settled = open_polls == 2
            if open_polls <= 3:
                trace.append(("sample", grip_now, commanded_grip, settled))
        body["armed"] = head.armed
        body["servo"] = {
            "attached": True, "position_source": "commanded",
            "lift": commanded_lift, "lift_target": commanded_lift,
            "grip": grip_now, "grip_target": commanded_grip, "settled": settled,
        }
        body["imu"] = {**body["imu"], "boot_id": 1}
        return body

    async def command(value):
        nonlocal commanded_grip, commanded_lift, open_ack_at, halt_at
        if value == "halt" and halt_at is None:
            halt_at = simulated_motion_clock.now_s
        servo = value.startswith(("grip ", "lift "))
        if servo:
            trace.append(("attempt", value, open_polls))
        if value == f"lift {down_angle}":
            assert jaw == "settles" and commanded_grip == open_angle
            assert open_polls >= 3, "lift down sent before settled open jaw status"
        receipt = await orig_cmd(value)
        if value == f"grip {open_angle}" and open_ack_at is None:
            open_ack_at = simulated_motion_clock.now_s
        if servo:
            trace.append(("returned", value, open_polls))
        if value.startswith("grip "):
            commanded_grip = int(value.split()[1])
        elif value.startswith("lift "):
            commanded_lift = int(value.split()[1])
        return receipt

    frames = []

    async def wait_for_frame(robot_id, after, *, sources, timeout_s):
        frames[:] = [SimpleNamespace(
            source="proactive", jpeg=await head.snapshot(),
            received_at=simulated_motion_clock.now_s,
        )]
        return frames[0]

    async def aux_status():
        return {"robot_id": "robot-01", "force": {
            "jaw_valid": True, "calibrated": False, "adc": [0, 350 if head.gripped else 100],
            "jaw_seq": 1, "jaw_age_ms": 0, "boot_id": 1,
        }}

    head.status = status
    head.command = command
    head.aux_status = aux_status
    c.multimodal = SimpleNamespace(
        settings=settings,
        stream_owns_camera=lambda _id: True,
        motion_camera_scope=lambda _: lambda: True,
        status=lambda _id: {"camera_stream_connected": True},
        hub=SimpleNamespace(frames={"robot-01": frames}),
        wait_for_motion_frame=wait_for_frame,
    )
    try:
        await c.operator_arm("robot-01")
        job = c.pickup("robot-01", "key")
        await asyncio.wait_for(c.tasks[job.id], timeout=12)  # Beyond the 6 s jaw wait.
        with capsys.disabled():
            print("Synthetic jaw:", jaw, trace, open_polls, job._terminal_stop)
        assert job.state == "failed"
        assert job._terminal_stop == "acknowledged"
        assert ("returned", f"grip {open_angle}", 0) in trace
        assert open_ack_at is not None
        if jaw != "settles":
            if jaw == "read_error":
                assert "commanded target not confirmed" in job.error
            else:
                assert job.error == "TimeoutError"
                # An early adapter timeout can produce the same error after three samples.
                assert halt_at is not None and halt_at - open_ack_at >= _RELIEF_WAIT_S
                assert trace[-3:] == [("sample", open_angle, open_angle, False)] * 3
            assert open_polls >= 1
            assert not any(row[:2] == ("attempt", f"lift {down_angle}") for row in trace)
            assert f"lift {down_angle}" not in head.commands
        else:
            assert open_polls >= 3, (job.error, job._terminal_stop, trace, head.commands)
            assert head.commands.index(f"grip {open_angle}") < head.commands.index(
                f"lift {down_angle}"
            )
    finally:
        await c.close()


@pytest.mark.parametrize(
    "slip_phase", ["lift_up", "sixth_read", "hold_interval", "steady", "steady_slow_lift"],
)
async def test_hardware_pickup_fails_promptly_on_slip_during_lift_and_hold(
    settings, tmp_path, slip_phase, simulated_motion_clock, monkeypatch, capsys,
):
    """Tactile loss during lift_up or hold_seconds aborts promptly without jaw re-close."""
    import json

    from desk_robot import controller

    clock = simulated_motion_clock
    calibration = json.loads(settings.robots[0].calibration.read_text())
    calibration.update(
        simulation_only=False, hold_seconds=3, robot_id="robot-01",
        grip_force_delta_raw=100, grip_force_limit_raw=500,
        pickup_floor_clearance_mm=0.25, head_device_id="xiaozhi-01",
    )
    measured = tmp_path / "slip-hold-cal.json"
    measured.write_text(json.dumps(calibration))
    settings.robots[0].calibration = measured
    settings.robots[0].device_id = "xiaozhi-01"
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings.robots = [settings.robots[0]]

    c, _ = make(settings)
    head = HardwareStatusHead("robot-01")
    head.position = [100.0, 120.0]
    c.heads["robot-01"] = head
    open_angle = calibration.get("grip_open", 60)
    down_angle = calibration.get("lift_down", 60)
    up_angle = calibration.get("lift_up", 110)
    commanded_grip = open_angle
    commanded_lift = up_angle
    lift_polls = 0
    aux_seq = 0
    hold_aux_reads = 0
    slip_triggered = False
    lift_cmd_at: float | None = None
    orig_cmd = head.command
    orig_status = head.status

    async def status():
        nonlocal lift_polls
        body = await orig_status()
        head._watchdog(clock.now_ms)
        settled = True
        lift_now = commanded_lift
        if f"lift {up_angle}" in head.commands and head.commands.count(f"lift {up_angle}") >= 1:
            if f"grip {commanded_grip}" != f"grip {open_angle}":
                lift_polls += 1
                if slip_phase in ("lift_up", "steady_slow_lift") and lift_polls < 4:
                    lift_now = down_angle + 5
                    settled = False
        body["armed"] = head.armed
        body["servo"] = {
            "attached": True, "position_source": "commanded",
            "lift": lift_now, "lift_target": commanded_lift,
            "grip": commanded_grip, "grip_target": commanded_grip, "settled": settled,
        }
        body["imu"] = {**body["imu"], "boot_id": 1}
        return body

    async def command(value):
        nonlocal commanded_grip, commanded_lift, lift_cmd_at
        receipt = await orig_cmd(value)
        if value.startswith("grip "):
            commanded_grip = int(value.split()[1])
        elif value.startswith("lift "):
            commanded_lift = int(value.split()[1])
            if commanded_lift == up_angle and commanded_grip != open_angle:
                lift_cmd_at = clock.now_s
        return receipt

    interval = controller.await_hold_interval
    hold_started = None
    hold_completed = False
    injections = []

    async def observe_interval(seconds, **kwargs):
        nonlocal hold_started, hold_completed
        if seconds != calibration["hold_seconds"]:
            return await interval(seconds, **kwargs)
        hold_started = clock.now_s
        try:
            result = await interval(seconds, **kwargs)
            hold_completed = True
            return result
        finally:
            hold_started = None

    monkeypatch.setattr(controller, "await_hold_interval", observe_interval)

    async def aux_status():
        nonlocal aux_seq, hold_aux_reads, slip_triggered
        aux_seq += 1
        adc = 350 if head.gripped else 100
        lifting_up = f"lift {up_angle}" in head.commands and head.gripped
        if lifting_up and head.commands[-1] != f"grip {open_angle}":
            hold_aux_reads += 1
            if slip_phase == "lift_up" and lift_polls >= 1:
                adc = 100
                slip_triggered = True
            elif slip_phase == "sixth_read" and lift_polls >= 1 and hold_aux_reads >= 6:
                adc = 100
                slip_triggered = True
            elif slip_phase == "hold_interval" and hold_started is not None:
                assert clock.now_s > hold_started
                adc = 100
                slip_triggered = True
            if slip_triggered and not injections:
                injections.append((hold_aux_reads, hold_started is not None))
        return {"robot_id": "robot-01", "force": {
            "jaw_valid": True, "calibrated": False, "adc": [0, adc],
            "jaw_seq": aux_seq, "jaw_age_ms": 0, "boot_id": 1,
        }}

    frames = []

    async def wait_for_frame(robot_id, after, *, sources, timeout_s):
        await asyncio.sleep(0)  # Capture on the next replay tick, after the observation fence.
        frames[:] = [SimpleNamespace(
            source="proactive", jpeg=await head.snapshot(), received_at=clock.now_s,
        )]
        return frames[0]

    head.status = status
    head.command = command
    head.aux_status = aux_status
    c.multimodal = SimpleNamespace(
        settings=settings,
        stream_owns_camera=lambda _id: True,
        motion_camera_scope=lambda _: lambda: True,
        status=lambda _id: {"camera_stream_connected": True},
        hub=SimpleNamespace(frames={"robot-01": frames}),
        wait_for_motion_frame=wait_for_frame,
    )
    try:
        await c.operator_arm("robot-01")
        job = c.pickup("robot-01", "key")
        steady = slip_phase in ("steady", "steady_slow_lift")
        await asyncio.wait_for(c.tasks[job.id], timeout=15 if steady else 5)
        assert lift_cmd_at is not None, (job.error, job.events, head.commands)
        since_lift = clock.now_s - lift_cmd_at
        assert job._terminal_stop == "acknowledged"
        assert not c.has_motion_authority(job.robot_id)
        if steady:
            assert hold_completed and not injections and not slip_triggered
            assert since_lift >= calibration["hold_seconds"]
            assert job.state == "succeeded" and job.result is not None, job.error
            return
        assert job.state == "failed"
        assert "object_lost" in job.error
        assert slip_triggered and not hold_completed
        assert job.result is None
        assert any(event.startswith("stop acknowledged;") for event in job.events), job.error
        stop = c.host_stop_state(job.robot_id)
        assert stop["state"] == "idle_or_confirmed"
        assert not stop["motor_authorized"] and not stop["physical_stop_verified"]
        with capsys.disabled():
            print("Synthetic slip: phase, sample, inside hold", slip_phase, injections)
        if slip_phase == "hold_interval":
            assert injections[0][1]
        assert hold_aux_reads >= (1 if slip_phase == "lift_up" else 6)
        if slip_phase != "lift_up":
            assert since_lift < calibration["hold_seconds"] - 1.0
        lift_idx = head.commands.index(f"lift {up_angle}")
        assert not any(cmd.startswith("grip ") for cmd in head.commands[lift_idx:])
    finally:
        await c.close()


async def test_retired_health_reader_cannot_record_fault_or_invalidate_navigation(settings):
    """A superseded _assert_armed_health call must not trip local fault or nav boot."""
    settings.mode = "hardware"
    c, head = make(settings)
    head = HardwareStatusHead("robot-01")
    head.body_status["armed"] = True
    head.body_status["imu"]["boot_id"] = 1
    c.heads["robot-01"] = head
    entered = asyncio.Event()
    release = asyncio.Event()

    async def blocked_status():
        entered.set()
        await release.wait()
        return {
            **head.body_status,
            "armed": False,
            "safety": {"required": True, "ready": False, "fault": "floor_out_of_range"},
            "imu": {**head.body_status["imu"], "boot_id": 99},
        }

    head.status = blocked_status
    recorded_faults = []
    invalidations = []
    c._record_local_fault = lambda rid, body: recorded_faults.append((rid, body))
    c.spatial = SimpleNamespace(
        state=lambda _rid: SimpleNamespace(body_boot=1),
        invalidate_robot=lambda rid, *, reason: invalidations.append((rid, reason)),
    )
    job = Job("nav-a", "robot-01", "navigate", state="running", _motion_epoch=1, _body_boot=1)
    c.jobs[job.id] = job
    c._permit_epoch["robot-01"] = 1
    c._fleet_motion_owner = job.id
    task = asyncio.create_task(c._assert_armed_health("robot-01", job=job))
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        c._retire_permit("robot-01")
        c._fleet_motion_owner = "nav-b"
        job.state = "cancelled"
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1)
        assert recorded_faults == []
        assert invalidations == []
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await c.close()


@pytest.mark.parametrize(
    "stage",
    ["pre_arm", "keepalive", "drive", "deferred_before_preflight", "deferred_after_preflight"],
)
async def test_motion_enabled_false_then_true_blocks_queued_and_deferred_motion(
    settings, monkeypatch, stage,
):
    """Toggling motion_enabled false->true invalidates queued jobs, loops, and deferrals."""
    robot = settings.robots[0]
    if stage in {"keepalive", "drive"}:
        # Keep the simulated 500 ms idle watchdog from firing during CI stalls
        # before motion_enabled toggles.
        monkeypatch.setattr("desk_robot.simulator.time", SimpleNamespace(monotonic=lambda: 10.0))
    c, head = make(settings)
    try:
        if stage in {"deferred_before_preflight", "deferred_after_preflight"}:
            await c.operator_arm("robot-01")
            submitted = []
            req = c.defer_motion("robot-01", "manual", submit_fn=lambda: submitted.append(1))
            if stage == "deferred_before_preflight":
                robot.motion_enabled = False
                robot.motion_enabled = True
                result = await c.dispatch_next_deferred()
            else:
                entered, release = asyncio.Event(), asyncio.Event()
                async def slow_preflight(_rid):
                    entered.set()
                    await release.wait()
                    return None
                c._hardware_preflight = slow_preflight
                task = asyncio.create_task(c.dispatch_next_deferred())
                await asyncio.wait_for(entered.wait(), timeout=1)
                robot.motion_enabled = False
                robot.motion_enabled = True
                release.set()
                result = await asyncio.wait_for(task, timeout=1)
            assert result is None
            assert req.state == "discarded"
            assert submitted == []
            return

        await c.operator_arm("robot-01")
        if stage == "pre_arm":
            entered, release = asyncio.Event(), asyncio.Event()
            async def slow_preflight(_rid):
                entered.set()
                await release.wait()
                return None
            c._hardware_preflight = slow_preflight
            job = c.manual("robot-01", "drive 20 20 100")
            await asyncio.wait_for(entered.wait(), timeout=1)
            robot.motion_enabled = False
            robot.motion_enabled = True
            release.set()
            await asyncio.wait_for(c.tasks[job.id], timeout=2)
            assert job.state == "failed"
            assert "motion_enabled toggled" in job.error
            assert not {"arm", "armdrive"}.intersection(head.commands)
        elif stage == "keepalive":
            entered, release = asyncio.Event(), asyncio.Event()
            orig_cmd = head.command
            async def gated_cmd(cmd):
                if cmd == "keepalive":
                    entered.set()
                    await release.wait()
                return await orig_cmd(cmd)
            head.command = gated_cmd
            async def hang(_job):
                await asyncio.sleep(5)
                return {"ok": True}
            job = c._submit("robot-01", "manual", hang)
            await asyncio.wait_for(entered.wait(), timeout=1)
            robot.motion_enabled = False
            robot.motion_enabled = True
            release.set()
            await asyncio.wait_for(c.tasks[job.id], timeout=2)
            assert job.state == "failed"
            assert "motion_enabled toggled" in job.error
        else:
            entered, release = asyncio.Event(), asyncio.Event()
            async def work(job):
                entered.set()
                await release.wait()
                await c._motion_command(job, "drive 20 20 100")
                return {"ok": True}
            job = c._submit("robot-01", "manual", work)
            await asyncio.wait_for(entered.wait(), timeout=1)
            robot.motion_enabled = False
            robot.motion_enabled = True
            release.set()
            await asyncio.wait_for(c.tasks[job.id], timeout=2)
            assert job.state == "failed"
            assert "motion_enabled toggled" in job.error
            assert not any(cmd.startswith("drive ") for cmd in head.commands)
    finally:
        await c.close()


async def test_wheel_scope_preserves_an_existing_servo_hold(settings):
    coordinator, head = make(settings)
    try:
        await coordinator.operator_arm("robot-01")
        grasp = coordinator.manual("robot-01", "grip 95")
        await coordinator.tasks[grasp.id]
        assert grasp.state == "succeeded", grasp.error
        assert head.commands[0] == "arm"
        assert head.servos_attached and head.gripped
        offset = len(head.commands)
        await coordinator.operator_arm("robot-01")
        drive = coordinator.manual("robot-01", "drive 10 10 50")
        await coordinator.tasks[drive.id]
        assert drive.state == "succeeded", drive.error
        assert head.commands[offset] == "arm"
        assert "disarm" not in head.commands[offset:]
        assert head.servos_attached and head.gripped
        assert head.commands.count("grip 95") == 1
    finally:
        await coordinator.close()


@pytest.mark.parametrize("attachment,expected", [
    (False, "armdrive"), (True, "arm"), ("missing", "arm"), ("malformed", "arm"),
])
@pytest.mark.parametrize("joint_job", [False, True])
async def test_hardware_job_selects_only_the_needed_actuator_scope(
    settings, monkeypatch, attachment, expected, joint_job,
):
    monkeypatch.setattr("desk_robot.simulator.time", SimpleNamespace(monotonic=lambda: 10.0))
    settings.mode = "hardware"
    head = HardwareStatusHead("robot-01")
    status_reader = head.status

    async def status():
        packet = await status_reader()
        if attachment == "missing":
            packet.pop("servo", None)
        else:
            packet["servo"] = {"attached": "false" if attachment == "malformed" else attachment}
        return packet

    head.status = status
    coordinator = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        await coordinator.operator_arm("robot-01")
        assert head.commands == []
        job = coordinator.manual("robot-01", "grip 90" if joint_job else "drive 0 0 1")
        await coordinator.tasks[job.id]
        assert job.state == "succeeded", job.error
        assert head.commands[0] == ("arm" if joint_job else expected)
        assert head.commands[-1] == "halt"
    finally:
        await coordinator.close()
