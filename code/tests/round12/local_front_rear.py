"""Local virtual conversion guard contrasted with a public rear scene edit."""

import pytest
from desk_robot.virtual_desk import DeskObstacle, VirtualDeskHead, VirtualDeskWorld


@pytest.mark.parametrize("location", ["front", "rear", "clear"])
async def test_local_conversion_guard_is_direction_specific(location):
    world = VirtualDeskWorld()
    head = VirtualDeskHead("robot-01", world)
    assert world.retire_survey is None  # No Runtime/global scene veto.
    initial_x = world.x_mm
    start_ms = world.clock.now_ms
    critical0 = world._samples.critical.seq
    side0 = world._samples.side.seq
    await head.command("armdrive")
    assert (await head.command("drive 40 40 150"))["ok"]
    try:
        if location != "clear":
            offset = 30 if location == "front" else -90
            world.add_obstacle(DeskObstacle("post", world.x_mm + offset, world.y_mm - 5, 10, 10))
        assert world.armed and world.motor == (40, 40)
        world.step(32)
        assert world._samples.critical.seq == critical0
        assert world.armed and world.motor == (40, 40)
        world.step(1)
        assert world._samples.critical.seq == critical0 + 1
        if location == "front":
            # Before any status/host call, the first critical conversion disarms.
            assert not world.armed and world.motor == (0, 0)
            status = await head.status()
            assert status["safety"]["fault"] == "front_obstacle"
            assert status["ranges"]["mm"][4] == 30

        else:
            assert world.armed and world.motor == (40, 40)
            world.step(27)
            assert world._samples.side.seq == side0 + 1
            status = await head.status()
            rear = status["side_ranges"]["mm"][2]
            assert 75 <= rear <= 95 if location == "rear" else rear >= 300
            assert status["safety"]["ready"] and status["safety"]["fault"] == "none"
            assert world.armed and world.motor == (40, 40)
            world.step(89)
            assert world.armed and world.motor == (40, 40)
            world.step(1)
            assert world.clock.now_ms - start_ms == 150
            assert world.motor == (0, 0) and world.armed  # Normal pulse expiry.
            assert world.x_mm > initial_x
            status = await head.status()
            assert status["safety"]["ready"] and status["safety"]["fault"] == "none"

    finally:
        assert (await head.command("halt"))["ok"]
        assert not world.armed and world.motor == (0, 0)
