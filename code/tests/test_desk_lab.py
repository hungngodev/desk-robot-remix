"""A sensor should observe the same geometry as Pip's on-board camera."""

import math

import pytest
from desk_robot.config import Settings
from desk_robot.runtime import Runtime
from desk_robot.virtual_desk import DeskObstacle, HonestDeskVision


@pytest.mark.asyncio
async def test_onboard_sensor_fusion_and_body_handoff(tmp_path):
    pytest.importorskip("mujoco")
    settings = Settings(
        mode="simulation",
        virtual_interactive=True,
        virtual_world="mujoco",
        robots=[{"id": "pip", "name": "Pip", "token_env": "PIP_HEAD_TOKEN"}],
        memory_dir=tmp_path,
    )
    runtime = await Runtime.create(settings)
    try:
        head = runtime.coordinator.heads["pip"]
        world = runtime.world_for("pip")
        world.objects = {"red keys": world.objects["red keys"]}
        vision = HonestDeskVision()
        assert await vision.detect(await head.snapshot(), "red keys")
        assert all(world.measure_floor_safe())
        world.obstacles["book"] = DeskObstacle("book", 415, 230, 35, 140)
        assert not await vision.detect(await head.snapshot(), "red keys")
        assert (await head.status())["range_front"]["mm"] == 115
        world.range_fault_lanes.add(0)
        assert not (await head.status())["range_front"]["valid"]
        world.yaw_mrad = math.pi * 1000
        world.step(60)
        assert (await head.status())["side_ranges"]["mm"][2] == 115
        world.x_mm = 40
        assert world.measure_floor_safe() == [False, False, True, True]
        fresh = runtime.replace_virtual_body("pip")
        assert type(fresh) is type(world)
        assert not fresh.armed
    finally:
        await runtime.close()


@pytest.mark.parametrize("swap", [False, True])
async def test_restart_keeps_game_without_previous_authority_or_live_evidence(tmp_path, swap):
    settings = Settings(
        mode="simulation",
        virtual_interactive=True,
        memory_dir=tmp_path,
        robots=[{"id": "pip", "name": "Pip", "token_env": "PIP_HEAD_TOKEN"}],
    )
    runtime = await Runtime.create(settings)
    try:
        desk = runtime.world_for("pip")
        desk.move_object("red keys", 622, 211)
        desk.set_occluded("blue block", True)
        desk.obstacles["cup"] = DeskObstacle("cup", 451, 146, 65, 65)
        desk.armed = True
        desk.motor = (55, 55)
        desk.set_dock_state(seated=True)
        if swap:
            runtime.replace_virtual_body("pip")
    finally:
        await runtime.close()
    reopened = await Runtime.create(settings)
    try:
        world = reopened.world_for("pip")
        assert world.objects["red keys"].x_mm == 622
        assert world.objects["blue block"].occluded
        assert world.obstacles["cup"].height_mm == 65
        assert not world.dock.seated and not world.armed and world.motor == (0, 0)
        assert world.body_boot != desk.body_boot
        assert not reopened.settings.robot("pip").motion_enabled
    finally:
        await reopened.close()
