"""Check virtual wire pose against the body contract (+X forward, +Y left, CCW yaw)."""

import math

import pytest
from desk_robot.virtual_desk import VirtualDeskHead, VirtualDeskWorld


@pytest.mark.parametrize("left,right,turn,x,y,yaw", [
    (40, 40, 0, 300, 300, 0),
    (-40, -40, 0, 300, 300, 0),
    (-40, 40, 1, 300, 300, 0),
    (40, -40, -1, 300, 300, 0),
    (-40, 40, 1, 320, 240, 1571),
    (40, -40, -1, 320, 360, -1571),
])
async def test_virtual_pose_uses_body_turn_direction(left, right, turn, x, y, yaw):
    world = VirtualDeskWorld(x_mm=x, y_mm=y, yaw_mrad=yaw)
    head = VirtualDeskHead("robot-01", world)

    async def burst(a, b):
        for _ in range(18):
            assert (await head.command(f"drive {a} {b} 180"))["ok"]
            world.step(150)
        await head.command("stop")
        pose = await head.pose()
        assert pose["quality"] == "valid"
        return pose

    def displacement(pose):
        # Only the known starting heading defines the scoring axes.
        c, s = math.cos(yaw / 1000), math.sin(yaw / 1000)
        dx, dy = pose["x_mm"] - x, pose["y_mm"] - y
        return c * dx + s * dy, -s * dx + c * dy

    await head.command("armdrive")
    try:
        first = await burst(left, right)
        delta = first["yaw_mrad"] - yaw
        forward, lateral = displacement(first)
        if not turn:
            assert abs(delta) <= 1 and abs(lateral) <= 1
            assert forward * (1 if left > 0 else -1) > 2
            return

        assert (forward, lateral) == pytest.approx((0, 0), abs=1)
        after = await burst(40, 40)
        forward, lateral = displacement(after)
        assert forward > 2
        assert turn * delta > 0 and turn * lateral > 0.5, (first, after, lateral)
    finally:
        await head.command("halt")
