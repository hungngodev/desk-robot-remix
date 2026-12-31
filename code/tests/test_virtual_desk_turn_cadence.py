"""Bounded virtual motion must not depend on UI/status polling cadence."""

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest
from desk_robot.desk_lab import LabDesk
from desk_robot.operations import dispatch_job_command
from desk_robot.spatial_pose import decode_pose
from desk_robot.transport import HeadError
from desk_robot.virtual_desk import (
    DeskObstacle,
    VirtualDeskClock,
    VirtualDeskHead,
    VirtualDeskWorld,
)

# Host StepperDrive trace, 1 ms output service, nominal wheel dimensions.
PHASE_MM = math.pi * 32.5 / 4075.7728


@pytest.fixture(params=[VirtualDeskWorld, LabDesk])
def world(request):
    if request.param is LabDesk:
        pytest.importorskip("mujoco")
    return request.param()


async def test_dispatched_pulse_starts_without_advancing_and_stop_resets_the_ramp(world):
    head = VirtualDeskHead("robot-01", world)

    async def send(command):
        await dispatch_job_command(head, command, lambda: None, robot_id=head.id)

    await send("armdrive")
    await send("drive 20 20 100")
    world.step(50)
    await send("stop")
    assert world.x_mm == 300
    await send("drive 20 20 100")
    for dt, phases in [(55, 0), (1, 1), (34, 1), (1, 2), (29, 2)]:
        world.step(dt)
        assert world.x_mm - 300 == pytest.approx(phases * PHASE_MM)
    assert not any(world.motor) and (await head.pose())["x_mm"] == 300
    await send("drive 20 20 56")
    world.step(56)  # Lease expiry wins over a phase due on the same tick.
    assert world.x_mm - 300 == pytest.approx(2 * PHASE_MM)


async def test_renewal_keeps_ramp_but_keepalive_only_refreshes_watchdog(world):
    head = VirtualDeskHead("robot-01", world)
    await head.command("armdrive")
    for dt in (140, 140, 140, 83):
        await head.command("drive 40 40 200")
        world.step(dt)
    assert world.x_mm - 300 == pytest.approx(40 * PHASE_MM)  # 503 ms
    assert (await head.pose())["x_mm"] == 301
    await head.command("keepalive")
    world.step(117)
    assert world.armed and not any(world.motor)
    stopped = world.x_mm
    await head.command("drive 40 40 200")
    world.step(200)
    assert world.x_mm - stopped == pytest.approx(7 * PHASE_MM)
    assert world.command_timeout_latched and not world.armed
    with pytest.raises(HeadError, match="safety interlock"):
        await head.command("drive 40 40 200")


async def test_renewed_reversal_decelerates_to_zero_before_ramping_back(world):
    head = VirtualDeskHead("robot-01", world)
    await head.command("armdrive")
    await head.command("drive 20 20 200")
    world.step(100)
    await head.command("drive -20 -20 200")
    world.step(155)
    assert world.x_mm - 300 == pytest.approx(2 * PHASE_MM)
    world.step(1)  # First reverse phase at 256 ms.
    assert world.x_mm - 300 == pytest.approx(PHASE_MM)
    world.step(35)
    assert world.x_mm == pytest.approx(300)


async def test_unequal_wheels_reach_independent_rates_and_zero_resets_only_one(world):
    head = VirtualDeskHead("robot-01", world)
    await head.command("armdrive")
    # StepperDrive counts through 999 ms of renewals at 140 ms intervals.
    for dt in (140,) * 7 + (19,):
        await head.command("drive 40 20 200")
        world.step(dt)
    assert world.yaw_mrad == pytest.approx((110 - 68) * PHASE_MM * 10)
    await head.command("drive 0 20 200")
    world.step(1)
    await head.command("drive 40 20 200")
    world.step(55)
    # Right phases at 1006, 1019, 1032, 1045 ms. Left starts again at 1056 ms.
    assert world.yaw_mrad == pytest.approx((110 - 72) * PHASE_MM * 10)
    world.step(1)
    assert world.yaw_mrad == pytest.approx((111 - 72) * PHASE_MM * 10)


@pytest.mark.parametrize(
    ("initial_yaw", "percent", "expected_yaw"),
    [(0, 20, 1), (0, 1, 0), (1234, -20, 1233), (3141, 20, -3141), (-3141, -20, 3141)],
)
@pytest.mark.parametrize("refresh_ms", [1, 10, 100])
async def test_interactive_pure_turn_is_independent_of_status_polling(
    initial_yaw, percent, expected_yaw, refresh_ms,
):
    elapsed_ms = 0
    world = VirtualDeskWorld(yaw_mrad=initial_yaw)
    head = VirtualDeskHead("robot-01", world, clock=lambda: elapsed_ms / 1000)
    await head.command("armdrive")
    await head.command(f"drive {percent} {-percent} 100")

    for sample_ms in range(refresh_ms, 101, refresh_ms):
        elapsed_ms = sample_ms
        await head.status()

    raw = await head.pose()
    pose = decode_pose(raw, "robot-01", world.clock.now_s)
    assert pose.yaw_mrad == expected_yaw
    assert world.truth_snapshot()["robot"]["yaw_mrad"] == expected_yaw
    assert (pose.x_mm, pose.y_mm) == (300, 300)
    assert not any(world.motor)


async def test_fractional_turn_preserves_stop_lift_and_cliff_guards():
    elapsed_ms = 0
    world = VirtualDeskWorld()
    head = VirtualDeskHead("robot-01", world, clock=lambda: elapsed_ms / 1000)
    await head.command("armdrive")
    await head.command("drive 20 -20 100")
    elapsed_ms = 60
    await head.command("stop")
    stopped = world.yaw_mrad
    assert stopped == pytest.approx(20 * PHASE_MM)
    elapsed_ms = 70
    await head.status()
    assert world.yaw_mrad == stopped

    await head.command("drive 20 -20 100")
    elapsed_ms = 130
    head.sync_world()
    world.set_lifted(True)
    lifted = world.yaw_mrad
    elapsed_ms = 150
    status = await head.status()
    assert not status["armed"] and not any(world.motor)
    assert not status["safety"]["ready"] and world.yaw_mrad == lifted
    assert (await head.pose())["quality"] == "unavailable"

    world.reset()
    # The floor is safe at arm time. The first fraction of a turn moves
    # one forward sensor across the boundary.
    world.x_mm = world.width_mm - 85
    await head.command("armdrive")
    await head.command("drive 20 -20 100")
    elapsed_ms = 210
    status = await head.status()
    assert not status["armed"] and status["safety"]["fault"] == "floor_out_of_range"
    assert not any(world.motor)
    with pytest.raises(HeadError, match="safety interlock"):
        await head.command("armdrive")


@pytest.mark.parametrize("arm", ["arm", "armdrive", "armlift"])
async def test_unsafe_floor_blocks_arm_without_requiring_a_poll(world, arm):
    head = VirtualDeskHead("robot-01", world)
    world.x_mm = world.width_mm - 55
    with pytest.raises(HeadError, match="safety interlock"):
        await head.command(arm)
    assert not world.armed and not head.servos_attached
    assert (await head.status())["safety"] == {
        "required": True, "ready": False, "fault": "floor_out_of_range", "sensor": 0,
    }
    await head.command("halt")
    world.reset()
    await head.command(arm)
    assert world.armed


async def test_coarse_and_fine_steps_stop_at_same_floor_sample(world):
    head = VirtualDeskHead("robot-01", world)
    for interval in (160, 10, 1):
        world.reset()
        world.x_mm = 814.92
        await head.command("armdrive")
        await head.command("drive 40 40 160")
        for _ in range(160 // interval):
            world.step(interval)
        assert not world.armed and not any(world.motor)
        assert world.cliff_fault_sensor == 0
        assert world.x_mm - 814.92 == pytest.approx(3 * PHASE_MM)


async def test_status_finds_unsafe_floor_and_controls_do_not_trust_a_previous_poll(world):
    head = VirtualDeskHead("robot-01", world)
    world.x_mm = 845
    status = await head.status()
    assert status["safety"]["fault"] == "floor_out_of_range"
    assert not status["safety"]["ready"]
    world.reset()
    world.x_mm = 815
    await head.command("armdrive")
    await head.command("drive 40 40 50")
    world.step(50)
    assert world.armed and world.x_mm == 815
    assert (await head.status())["safety"]["ready"]
    world.x_mm += 1
    with pytest.raises(HeadError, match="safety interlock"):
        await head.command("drive 40 40 50")
    assert not world.armed and not any(world.motor)


async def test_wheel_path_cannot_skip_a_thin_corner(world):
    head = VirtualDeskHead("robot-01", world)
    for interval in (160, 1):
        world.reset()
        world.yaw_mrad = math.pi * 250
        # The expanded corner spans x >= 300.040 and y <= 300.045.
        # Both ends of the third diagonal half-step miss the intersection.
        world.add_obstacle(DeskObstacle("corner", 355.04, 240, 2, 5.045))
        await head.command("armdrive")
        await head.command("drive 40 40 160")
        for _ in range(160 // interval):
            world.step(interval)
        assert world.x_mm - 300 == pytest.approx(2 * PHASE_MM / math.sqrt(2))
        assert not any(world.motor)
        world.remove_obstacle("corner")
        await head.command("armdrive")
        await head.command("drive 40 40 160")
        world.step(160)
        assert world.x_mm - 300 == pytest.approx(6 * PHASE_MM / math.sqrt(2))


@pytest.mark.parametrize("pin", ["left_seated", "right_seated", "contact"])
async def test_each_dock_contact_cancels_drive_and_preserves_servo_hold(world, pin):
    head = VirtualDeskHead("robot-01", world)
    await head.command("arm")
    await head.command("drive 40 40 160")
    world.step(60)
    assert world.x_mm > 300
    stopped = world.x_mm
    world.set_dock_state(**{pin: True})
    assert not world.armed and not any(world.motor)
    assert head.servos_attached
    assert (await head.status())["safety"]["fault"] == "dock_power_connected"
    with pytest.raises(HeadError, match="safety interlock"):
        await head.command("arm")
    await head.command("stop")
    await head.command("halt")
    world.set_dock_state(**{pin: False})
    world.step(100)
    assert world.x_mm == stopped and not world.armed
    await head.command("arm")
    await head.command("drive 40 40 100")
    world.step(100)
    assert world.x_mm > stopped


async def test_servo_commands_require_attached_channels_and_rejection_is_atomic(world):
    head = VirtualDeskHead("robot-01", world)
    await head.command("armdrive")
    before = world.last_control_ms
    world.step(30)
    for cmd in ("grip 100", "lift 100"):
        with pytest.raises(HeadError, match="Actuator disarmed"):
            await head.command(cmd)
    assert (world.grip_angle, world.lift_angle, world.last_control_ms) == (60, 60, before)
    await head.command("armlift")
    await head.command("lift 80")
    assert world.lift_angle == 80
    with pytest.raises(HeadError, match="Actuator disarmed"):
        await head.command("grip 100")
    await head.command("arm")
    await head.command("grip 100")
    assert world.grip_angle == 100
    world.force_excess = True
    world.step(20)
    before = world.last_control_ms
    with pytest.raises(HeadError, match="Excess jaw force"):
        await head.command("lift 100")
    assert (world.lift_angle, world.last_control_ms) == (80, before)
    await head.command("halt")
    for arm in ("armdrive", "armlift"):
        with pytest.raises(HeadError, match="retains actuator PWM"):
            await head.command(arm)
    assert not world.armed and world.grip_attached and world.lift_attached
    await head.command("disarm")
    await head.command("armdrive")
    assert world.armed and not head.servos_attached


@pytest.mark.parametrize(("x", "y", "clear"), [
    (370, 319, False),  # obstacle overlaps the left jaw, clear of the target ray
    (390, 299, False),  # wrapper extends beyond the target centre
    (370, 326, True),   # one millimetre outside both jaws and wrapper
])
async def test_closure_requires_clear_jaws_and_payload(world, x, y, clear):
    head = VirtualDeskHead("robot-01", world)
    world.move_object("wrapped candy", 380, 300)
    world.add_obstacle(DeskObstacle("flank", x, y, 4, 6))
    await head.command("arm")
    await head.command("grip 110")
    assert world.held_object == ("wrapped candy" if clear else None)
    assert (world.jaw_force_raw > 2000) is clear


@pytest.mark.parametrize("interval", [140, 1])
async def test_raised_payload_stops_before_a_thin_wall(world, interval):
    head = VirtualDeskHead("robot-01", world)
    world.move_object("wrapped candy", 380, 300)
    world.add_obstacle(DeskObstacle("wall", 395, 280, 2, 40))
    await head.command("arm")
    await head.command("grip 110")
    assert world.held_object == "wrapped candy"
    await head.command("lift 110")
    for _ in range(4):
        await head.command("drive 40 40 200")
        for _ in range(140 // interval):
            world.step(interval)
    # The wrapper starts 1 mm short of the wall. Phase 40 would cross it.
    assert world.objects["wrapped candy"].x_mm - 380 == pytest.approx(39 * PHASE_MM)
    assert world.x_mm - 300 == pytest.approx(39 * PHASE_MM)
    assert not any(world.motor)
    assert world.held_object == "wrapped candy" and world.jaw_force_raw > 2000
    assert (await head.status())["safety"]["ready"]


@pytest.mark.parametrize("interval", [100, 1])
async def test_turn_checks_the_outer_jaw_but_keeps_the_gap_clear(world, interval):
    head = VirtualDeskHead("robot-01", world)
    # Left jaw tip passes through y=325.065 on phase two. A second obstacle
    # sits between the jaws, beyond the chassis and outside both swept tips.
    world.add_obstacle(DeskObstacle("in_gap", 372, 299, 1, 2))
    world.add_obstacle(DeskObstacle("corner", 378, 325.065, 4, 1))
    await head.command("armdrive")
    await head.command("drive 40 -40 100")
    for _ in range(100 // interval):
        world.step(interval)
    assert world.yaw_mrad == pytest.approx(20 * PHASE_MM)
    assert not any(world.motor)
    world.remove_obstacle("corner")
    await head.command("drive 40 -40 100")
    world.step(100)
    assert world.yaw_mrad == pytest.approx(3 * 20 * PHASE_MM)


@pytest.fixture(scope="module")
def body_trace(tmp_path_factory):
    compiler = shutil.which("g++")
    if not compiler:
        pytest.skip("g++ required to compare the WROOM control loop")
    lib = Path(__file__).resolve().parents[1] / "firmware/body/lib"
    sources = ("BodyControl", "CliffGuard", "StepperDrive", "BerryImu")
    includes = (*sources, "PulsePad", "AccessorySensors", "TerminalIr")
    exe = tmp_path_factory.mktemp("wroom") / "trace"
    subprocess.run([
        compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
        *(f"-I{lib / name}" for name in includes),
        str(Path(__file__).with_name("body_motion_trace.cpp")),
        *(str(lib / name / f"{name}.cpp") for name in sources), "-o", str(exe),
    ], check=True, timeout=30)
    return exe


@pytest.mark.parametrize("ticks", [
    pytest.param(["1 0 drive 20 20 100", "56 0", "57 0", "91 0", "92 0",
                  "100 0", "101 0", "102 0"], id="ramp-and-pulse"),
    pytest.param(["1 0 drive 40 40 200", "141 31 drive 40 40 200",
                  "281 31 drive 40 40 200", "421 31 drive 40 40 200",
                  "504 0", "505 0 stop", "550 0"], id="renew-and-stop"),
    pytest.param(["150 29 drive 20 20 180", "199 0", "200 0", "201 0", "210 31"],
                 id="stale-floor-1"),
    pytest.param(["1 0 drive 20 20 250", "151 31", "200 0", "201 0", "202 0"],
                 id="moving-watchdog"),
    pytest.param(["150 31", "300 31", "450 31", "499 0", "500 0", "501 0"],
                 id="idle-watchdog"),
])
async def test_virtual_motion_matches_compiled_wroom(body_trace, world, ticks):
    ticks = ["0 31 armdrive", *ticks]
    trace = subprocess.run([body_trace], input="\n".join(ticks) + "\n",
                           text=True, capture_output=True, check=True, timeout=10)
    world.clock = VirtualDeskClock(start_us=1_000_000)
    head = VirtualDeskHead("robot-01", world)
    for tick, row in zip(ticks, trace.stdout.splitlines(), strict=True):
        timestamp, mask, *command = tick.split(maxsplit=2)
        now = 1000 + int(timestamp)
        world.step(now - world.clock.now_ms)
        for lane in range(5):
            if int(mask) & (1 << lane):
                world.replay_tof(lane, mm=35 if lane < 4 else 200)
        if command:
            await head.command(command[0])
        observed = await head.status()
        steps, status = row.split(" ", 1)
        expected = json.loads(status)
        assert world.clock.now_ms == now
        for field in ("armed", "motor", "drive_ms", "watchdog_ms", "safety", "ranges"):
            assert observed[field] == expected[field], (tick, field)
        assert world.x_mm - 300 == pytest.approx(int(steps) * PHASE_MM), tick
