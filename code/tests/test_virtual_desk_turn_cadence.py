"""Bounded virtual motion must not depend on UI/status polling cadence."""

import math

import pytest
from desk_robot.desk_lab import LabDesk
from desk_robot.spatial_pose import decode_pose
from desk_robot.transport import HeadError
from desk_robot.virtual_desk import DeskObstacle, VirtualDeskHead, VirtualDeskWorld


@pytest.fixture(params=[VirtualDeskWorld, LabDesk])
def world(request):
    if request.param is LabDesk:
        pytest.importorskip("mujoco")
    return request.param()


@pytest.mark.parametrize(
    ("initial_yaw", "pwm", "expected_yaw"),
    [(0, 20, 50), (0, 1, 2), (1234, -20, 1184), (3140, 20, -3093), (-3140, -20, 3093)],
)
@pytest.mark.parametrize("refresh_ms", [1, 10, 100])
async def test_interactive_pure_turn_is_independent_of_status_polling(
    initial_yaw, pwm, expected_yaw, refresh_ms,
):
    elapsed_ms = 0
    world = VirtualDeskWorld(yaw_mrad=initial_yaw)
    head = VirtualDeskHead("robot-01", world, clock=lambda: elapsed_ms / 1000)
    await head.command("armdrive")
    await head.command(f"drive {pwm} {-pwm} 100")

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
    elapsed_ms = 3
    await head.command("stop")
    stopped = world.yaw_mrad
    assert stopped == 1.5
    elapsed_ms = 10
    await head.status()
    assert world.yaw_mrad == stopped

    await head.command("drive 20 -20 100")
    elapsed_ms = 11
    head.sync_world()
    world.set_lifted(True)
    lifted = world.yaw_mrad
    elapsed_ms = 50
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
    elapsed_ms = 51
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
        world.x_mm = 810
        await head.command("armdrive")
        await head.command("drive 40 40 160")
        for _ in range(160 // interval):
            world.step(interval)
        assert not world.armed and not any(world.motor)
        assert world.cliff_fault_sensor == 0
        assert world.x_mm == 815


async def test_status_finds_unsafe_floor_and_controls_do_not_trust_a_previous_poll(world):
    head = VirtualDeskHead("robot-01", world)
    world.x_mm = 845
    status = await head.status()
    assert status["safety"]["fault"] == "floor_out_of_range"
    assert not status["safety"]["ready"]
    world.reset()
    world.x_mm = 810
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
        # The expanded corner spans x >= 310 and y <= 310.02. Both ends
        # of a single 1 ms drive increment miss that intersection.
        world.add_obstacle(DeskObstacle("corner", 365, 250, 2, 5.02))
        await head.command("armdrive")
        await head.command("drive 40 40 160")
        for _ in range(160 // interval):
            world.step(interval)
        assert 309.8 < world.x_mm < 310
        assert not any(world.motor)
        world.remove_obstacle("corner")
        await head.command("armdrive")
        await head.command("drive 40 40 160")
        world.step(160)
        assert world.x_mm > 320


@pytest.mark.parametrize("pin", ["left_seated", "right_seated", "contact"])
async def test_each_dock_contact_cancels_drive_and_preserves_servo_hold(world, pin):
    head = VirtualDeskHead("robot-01", world)
    await head.command("arm")
    await head.command("drive 40 40 160")
    world.step(20)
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


@pytest.mark.parametrize("interval", [180, 1])
async def test_raised_payload_stops_before_a_thin_wall(world, interval):
    head = VirtualDeskHead("robot-01", world)
    world.move_object("wrapped candy", 380, 300)
    world.add_obstacle(DeskObstacle("wall", 395, 280, 2, 40))
    await head.command("arm")
    await head.command("grip 110")
    assert world.held_object == "wrapped candy"
    await head.command("lift 110")
    await head.command("drive 40 40 200")
    for _ in range(180 // interval):
        world.step(interval)
    # The wrapper starts 1 mm short of the wall and moves 0.1 mm per tick.
    assert world.objects["wrapped candy"].x_mm == pytest.approx(380.9)
    assert world.x_mm == pytest.approx(300.9)
    assert not any(world.motor)
    assert world.held_object == "wrapped candy" and world.jaw_force_raw > 2000
    assert (await head.status())["safety"]["ready"]


@pytest.mark.parametrize("interval", [100, 1])
async def test_turn_checks_the_outer_jaw_but_keeps_the_gap_clear(world, interval):
    head = VirtualDeskHead("robot-01", world)
    # Left jaw tip passes through y=330 during this turn. A second obstacle
    # sits between the jaws, beyond the chassis and outside both swept tips.
    world.add_obstacle(DeskObstacle("in_gap", 372, 299, 1, 2))
    world.add_obstacle(DeskObstacle("corner", 378, 330, 4, 1))
    await head.command("armdrive")
    await head.command("drive 40 -40 100")
    for _ in range(100 // interval):
        world.step(interval)
    assert 60 <= world.yaw_mrad <= 62
    assert not any(world.motor)
    world.remove_obstacle("corner")
    await head.command("drive 40 -40 30")
    world.step(30)
    assert 90 <= world.yaw_mrad <= 92
