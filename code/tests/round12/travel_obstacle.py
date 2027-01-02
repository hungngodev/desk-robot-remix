"""S10: real virtual Runtime/Coordinator, one public scene edit during a live pulse."""

import asyncio

import pytest
import test_virtual_spatial_startup as fixtures
from desk_robot import controller
from desk_robot.virtual_desk import DeskObstacle

clock = fixtures.clock
ROBOT = fixtures.ROBOT


@pytest.mark.parametrize("obstacle", [None, "ahead", "off-route"])
async def test_obstacle_introduced_during_actual_drive(tmp_path, monkeypatch, clock, obstacle):
    rt = await fixtures.launch(tmp_path, "desk")
    try:
        head = rt.coordinator.heads[ROBOT]
        world = head.world
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        state = rt.spatial.state(ROBOT)
        assert state.map_to_odom is not None and state.grid.anchored
        start, heading = rt.spatial.localized_pose_cell_heading(ROBOT, state.last_navigation_pose)
        goal = (start[0] + 1, start[1])
        initial_x = world.x_mm
        initial_epoch = state.epoch
        assert heading == 0 and not head.commands

        class PulseClock:
            def __getattr__(self, name):
                return getattr(asyncio, name)

            async def sleep(self, delay):
                if delay == 0.05:
                    clock.now += delay
                else:
                    await asyncio.sleep(delay)

        monkeypatch.setattr(controller, "asyncio", PulseClock())
        clock.now += 0.01
        original = head.command
        acknowledged = []
        at_boundary = None

        def geometry():
            return (
                world.measure_ranges_mm(),
                world.measure_floor_safe(),
                world.measure_local_depth(),
            )

        async def observe(command):
            nonlocal at_boundary
            ack = await original(command)  # Never short-circuit the actual virtual head.
            assert ack["ok"]
            acknowledged.append((command, world.clock.now_us, world.x_mm, world.motor))
            if at_boundary is None and command.startswith("drive ") and world.x_mm - initial_x >= 1:
                assert world.armed and world.motor == (40, 40)
                assert state.epoch == initial_epoch and state.map_to_odom is not None
                at_boundary = (len(acknowledged), world.x_mm, world.clock.now_us)
                if obstacle:
                    # Counterfactual: a scene edit can invalidate the map even
                    # when the obstruction is entirely outside the sensed path.
                    before = geometry()
                    dx, dy = (90, -8) if obstacle == "ahead" else (-120, 130)
                    world.add_obstacle(
                        DeskObstacle("post", world.x_mm + dx, world.y_mm + dy, 10, 16)
                    )
                    assert (before == geometry()) == (obstacle == "off-route")
                    assert state.epoch > initial_epoch and state.map_to_odom is None
                    assert world.motor == (40, 40)  # Host must actually HALT the admitted pulse.
            return ack

        monkeypatch.setattr(head, "command", observe)
        await rt.coordinator.operator_arm(ROBOT)
        job = rt.coordinator.navigate(ROBOT, label="red keys", max_steps=1)
        await asyncio.wait_for(rt.coordinator.tasks[job.id], 5)
        assert at_boundary is not None
        cutoff, boundary_x, boundary_us = at_boundary
        assert boundary_x > initial_x and boundary_us > 0
        assert job._terminal_stop == "acknowledged"
        assert acknowledged[-1][0] == "halt" and acknowledged[-1][3] == (0, 0)
        assert not world.armed and not any(world.motor)
        assert not rt.coordinator.has_motion_authority(ROBOT)
        subsequent = [entry for entry in acknowledged[cutoff:] if entry[0].startswith("drive ")]
        print(
            "OBSTACLE",
            obstacle,
            "boundary",
            at_boundary,
            "final",
            world.x_mm,
            "post_pulses",
            len(subsequent),
            "job",
            job.state,
            job.error,
            "epoch",
            initial_epoch,
            state.epoch,
            "terminal",
            job._terminal_stop,
        )
        if obstacle:
            assert job.state == "failed" and "spatial map invalidated" in job.error
            assert not subsequent and world.x_mm - initial_x < 10
            assert state.map_to_odom is None
            if obstacle == "off-route":
                safety = (await head.status())["safety"]
                assert safety["ready"] and safety["fault"] == "none"
            old_count = len(acknowledged)
            world.remove_obstacle("post")
            clock.now += 0.25
            await head.status()
            assert len(acknowledged) == old_count and not world.armed
            assert not rt.coordinator.has_motion_authority(ROBOT)
        else:
            assert job.state == "succeeded", job.error
            assert job.result["final_cell"] == goal and job.result["target_observed"]
            assert not job.result["arrived"] and subsequent
            assert 10 <= world.x_mm - initial_x < 30
    finally:
        await rt.close()
