"""Pure-turn simulation must not depend on UI/status polling cadence."""

import pytest
from desk_robot.spatial_pose import decode_pose
from desk_robot.transport import HeadError
from desk_robot.virtual_desk import VirtualDeskHead, VirtualDeskWorld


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
    world.x_mm = world.width_mm - 55
    await head.command("armdrive")
    await head.command("drive 20 -20 100")
    elapsed_ms = 51
    status = await head.status()
    assert not status["armed"] and status["safety"]["fault"] == "floor_out_of_range"
    assert not any(world.motor)
    with pytest.raises(HeadError, match="safety interlock"):
        await head.command("armdrive")
