"""S10: isolate virtual travel stops, one-wheel step loss and authority after lift."""

import asyncio
from dataclasses import replace

import pytest
import test_virtual_spatial_startup as fixtures
from desk_robot import controller
from desk_robot.api import create_app
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
from desk_robot.virtual_desk import DeskObstacle
from test_phase7_virtual_sessions import _csrf_from_ui, _open_app, _set_env_tokens
from test_virtual_spatial_startup import virtual_settings

clock = fixtures.clock
ROBOT = fixtures.ROBOT


def _pulse_clock(monkeypatch, clock):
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


@pytest.mark.parametrize("obstacle", [None, "ahead", "off-route", "lift-held", "lift-reseat"])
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

        _pulse_clock(monkeypatch, clock)
        original = head.command
        attempted = []
        acknowledged = []
        at_boundary = None
        lift_case = obstacle in {"lift-held", "lift-reseat"}
        original_origin, original_world_epoch = world.origin, world.world_epoch
        relocated = None
        polled = []
        if lift_case:
            original_status, original_pose = head.status, head.pose

            async def observed_status():
                polled.append(("status", world.lifted_off_desk, world.origin))
                return await original_status()

            async def observed_pose():
                polled.append(("pose", world.lifted_off_desk, world.origin))
                return await original_pose()

            monkeypatch.setattr(head, "status", observed_status)
            monkeypatch.setattr(head, "pose", observed_pose)

        def geometry():
            return (
                world.measure_ranges_mm(),
                world.measure_floor_safe(),
                world.measure_local_depth(),
            )

        async def observe(command):
            nonlocal at_boundary, relocated
            attempted.append(command)
            ack = await original(command)  # Never short-circuit the actual virtual head.
            assert ack["ok"]
            acknowledged.append((command, world.clock.now_us, world.x_mm, world.motor))
            if at_boundary is None and command.startswith("drive ") and world.x_mm - initial_x >= 1:
                assert world.armed and world.motor == (40, 40)
                assert state.epoch == initial_epoch and state.map_to_odom is not None
                at_boundary = (len(acknowledged), world.x_mm, world.clock.now_us)
                if lift_case:
                    # External simulated relocation, using real lift/pose epoch
                    # transition. No await or sensor sample can split this edit.
                    poll_count = len(polled)
                    world.set_lifted(True)
                    assert not world.armed and not any(world.motor)
                    assert world.drive_deadline_ms == 0
                    assert world.origin == original_origin + 1
                    assert world.world_epoch == original_world_epoch + 1
                    assert state.epoch > initial_epoch and state.map_to_odom is None
                    world.x_mm += 30
                    world.y_mm += 20
                    relocated = world.x_mm, world.y_mm
                    if obstacle == "lift-reseat":
                        world.set_lifted(False)
                    assert len(polled) == poll_count
                    assert world.clock.now_us == at_boundary[2]
                elif obstacle:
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
        assert attempted == [row[0] for row in acknowledged]
        assert at_boundary is not None
        cutoff, boundary_x, boundary_us = at_boundary
        assert boundary_x > initial_x and boundary_us > 0
        assert job._terminal_stop == "acknowledged"
        assert acknowledged[-1][0] == "halt" and acknowledged[-1][3] == (0, 0)
        assert not world.armed and not any(world.motor)
        assert not rt.coordinator.has_motion_authority(ROBOT)
        subsequent = [entry for entry in acknowledged[cutoff:] if entry[0].startswith("drive ")]
        print(obstacle, at_boundary, world.x_mm, len(subsequent), job.state, job.error)
        if lift_case:
            assert job.state == "failed" and job.result is None, job.error
            assert "spatial map invalidated" in job.error, job.error
            assert not subsequent and relocated == (world.x_mm, world.y_mm)
            assert state.map_to_odom is None and not state.viewpoints
            if obstacle == "lift-held":
                # The lifted condition is still independently observable.
                assert world.lifted_off_desk
                assert not (await head.status())["safety"]["ready"]
                raised = await head.pose()
                assert raised["quality"] == "unavailable" and raised["origin"] == 0
                assert any(lifted for _, lifted, _ in polled)
                world.set_lifted(False)
            else:
                assert not world.lifted_off_desk
                assert not any(lifted for _, lifted, _ in polled)
            # Healthy sensors after reseating do not revive the old route or permit.
            old_count = len(acknowledged)
            old_terminal = job.data()
            clock.now += 0.25
            safety = (await head.status())["safety"]
            pose = await head.pose()
            assert safety["ready"] and safety["fault"] == "none"
            assert pose["quality"] == "valid" and pose["origin"] == original_origin + 1
            assert (pose["x_mm"], pose["y_mm"]) == tuple(map(round, relocated))
            assert (world.x_mm, world.y_mm) == relocated
            assert not world.armed and not rt.coordinator.has_motion_authority(ROBOT)
            with pytest.raises(
                controller.OperationError, match="map-to-odom localization unqualified",
            ):
                rt.coordinator.navigate(ROBOT, label="red keys", max_steps=1)
            assert set(rt.coordinator.jobs) == {job.id}
            assert rt.coordinator.tasks[job.id].done() and job.data() == old_terminal
            assert len(acknowledged) == old_count
            print("LIFT", obstacle, "relocated", relocated, "origin", original_origin, world.origin,
                  "raised polls", sum(lifted for _, lifted, _ in polled), "authority", False)
        elif obstacle:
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


@pytest.mark.parametrize("onset", [1, 7], ids=["early", "late"])
@pytest.mark.parametrize("side", ["left", "right", "half-speed"])
async def test_one_wheel_loss_vs_matched_progress(tmp_path, monkeypatch, clock, onset, side):
    """Compare a frozen wheel with the same total lost steps distributed over both."""
    rt = await fixtures.launch(tmp_path, "desk")
    try:
        head = rt.coordinator.heads[ROBOT]
        world = head.world
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        state = rt.spatial.state(ROBOT)
        assert state.map_to_odom is not None and state.grid.anchored
        _pulse_clock(monkeypatch, clock)
        original = head.command
        tick = type(world._left).tick
        initial = world.x_mm
        attempted = [0, 0]
        effective = [0, 0]
        cutoff = None
        drives = []

        def limited(wheel, percent):
            step = tick(wheel, percent)
            if not step or (wheel is not world._left and wheel is not world._right):
                return step
            index = int(wheel is world._right)
            attempted[index] += step
            # One of each pair of step outputs is lost, without changing the
            # issued command, sensed pose, clock or survey expiration.
            if side == "half-speed":
                blocked = (attempted[index] + index) % 2
            else:
                blocked = index == int(side == "right")
            if blocked:
                return 0
            effective[index] += step
            return step

        async def observe(command):
            nonlocal cutoff
            reply = await original(command)
            if command.startswith("drive "):
                assert reply["ok"] and world.motor == (40, 40)
                drives.append(world.clock.now_us)
                if cutoff is None and world.x_mm - initial >= onset:
                    cutoff = len(drives)
                    monkeypatch.setattr(type(world._left), "tick", limited)
            return reply

        monkeypatch.setattr(head, "command", observe)
        await rt.coordinator.operator_arm(ROBOT)
        job = rt.coordinator.navigate(ROBOT, label="red keys", max_steps=1)
        await asyncio.wait_for(rt.coordinator.tasks[job.id], 5)
        assert cutoff and attempted[0] == attempted[1] > 0
        assert sum(effective) == attempted[0]
        if side == "half-speed":
            assert abs(effective[0] - effective[1]) <= 1 and abs(world.yaw_mrad) < 1
        else:
            assert effective[int(side == "right")] == 0
            assert world.yaw_mrad * (-1 if side == "left" else 1) > 0
        print(side, onset, attempted, effective, len(drives) - cutoff,
              world.x_mm, world.yaw_mrad, job.state, job.error, state.invalidated_reason)
        assert job._terminal_stop == "acknowledged" and head.commands[-1] == "halt"
        assert not world.armed and not any(world.motor)
        assert not rt.coordinator.has_motion_authority(ROBOT)
        if job.state == "succeeded":
            assert job.result["target_observed"] and not job.result["arrived"]
        else:
            assert job.state == "failed" and job.result is None
        # An expired survey also stops straight half-speed travel. Do not
        # count that common timeout as positive proof of stall detection.
        if side != "half-speed":
            assert job.state == "failed", job.result
            assert state.invalidated_reason != "virtual_survey_expired", job.error
        elif onset == 1:
            assert job.state == "failed" and state.invalidated_reason == "virtual_survey_expired"
        else:
            assert job.state == "succeeded"
    finally:
        await rt.close()


@pytest.mark.parametrize("side", ["front", "rear"])
@pytest.mark.parametrize("stimulus", ["external_geometry", "tof_conversion"])
async def test_real_travel_external_geometry_or_tof(tmp_path, monkeypatch, clock, side, stimulus):
    rt = await fixtures.launch(tmp_path, "desk")
    try:
        head = rt.coordinator.heads[ROBOT]
        world = head.world
        obstacle = DeskObstacle("external-post", 500, 470, 10, 52)
        world.add_obstacle(obstacle)
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        state = rt.spatial.state(ROBOT)
        assert state.grid.anchored and state.map_to_odom is not None
        start, heading = rt.spatial.localized_pose_cell_heading(ROBOT, state.last_navigation_pose)
        assert heading == 0 and not head.commands
        start_x = world.x_mm
        epoch, revision = state.epoch, world.survey_revision
        retire = world.retire_survey
        assert retire is not None
        goal = start[0] + 1, start[1]

        _pulse_clock(monkeypatch, clock)
        send, read = head.command, head.status
        accepted, after_status = [], []
        at_boundary = []

        async def observe_command(command):
            ack = await send(command)
            assert ack["ok"]
            accepted.append((command, world.clock.now_us, world.x_mm, world.motor))
            if not at_boundary and command.startswith("drive "):
                assert world.armed and world.motor == (40, 40)
                assert state.epoch == epoch and state.map_to_odom is not None
                at_boundary.append((len(accepted), world.x_mm, world.clock.now_us))
                if stimulus == "external_geometry":
                    # The synthetic external environment changes independently
                    # of the UI, outside the initial chassis/forward jaw envelope.
                    # Existing test-side raw geometry fixture: test_desk_lab.py.
                    before = world.measure_ranges_mm()
                    dx = 84 if side == "front" else -94
                    world.obstacles[obstacle.id] = replace(
                        obstacle, x_mm=world.x_mm + dx, y_mm=world.y_mm - 26,
                    )
                    after = world.measure_ranges_mm()
                    assert (after[0] < before[0]) == (side == "front")
                    assert (after[1][2] < before[1][2]) == (side == "rear")
                else:
                    # Supported sensor fixture supplies a fresh near-distance
                    # conversion without announcing a scene edit to the map.
                    world.replay_tof(4 if side == "front" else 7, mm=30)
                assert world.retire_survey is retire and world.survey_revision == revision
                assert state.epoch == epoch and state.map_to_odom is not None
            return ack

        async def observe_status():
            raw = await read()
            if at_boundary:
                after_status.append((world.clock.now_us, world.x_mm, world.motor, raw["armed"],
                                     raw["ranges"]["mm"][4], raw["side_ranges"]["mm"][2],
                                     raw["safety"]["fault"], state.epoch))
            return raw

        monkeypatch.setattr(head, "command", observe_command)
        monkeypatch.setattr(head, "status", observe_status)
        await rt.coordinator.operator_arm(ROBOT)
        job = rt.coordinator.navigate(ROBOT, label="red keys", max_steps=1)
        await asyncio.wait_for(rt.coordinator.tasks[job.id], 5)
        assert len(at_boundary) == 1 and after_status
        assert job._terminal_stop == "acknowledged"
        assert accepted[-1][0] == "halt" and accepted[-1][3] == (0, 0)
        assert not world.armed and not any(world.motor)
        assert not rt.coordinator.has_motion_authority(ROBOT)
        drives = [s for s in accepted if s[0].startswith("drive ")]
        print(stimulus, side, "drives", len(drives), "boundary", at_boundary,
              "first status", after_status[:3], "last status", after_status[-1],
              "result", job.state, job.error, "x progress", world.x_mm - start_x,
              "epoch", epoch, state.epoch)
        if side == "rear":
            assert job.state == "succeeded", job.error
            assert job.result["final_cell"] == goal and job.result["target_observed"]
            assert state.epoch == epoch and 10 <= world.x_mm - start_x < 30
        elif stimulus == "external_geometry":
            assert job.state == "failed" and "no verified progress" in job.error
            assert world.x_mm - start_x < 3
            # Geometry stops wheel movement while the near-field range is still
            # above the body's 30 mm fault threshold. This is not a sensor fault.
            assert any(s[2] == (0, 0) and s[3] and s[6] == "none" and s[7] == epoch
                       for s in after_status)
        else:
            assert job.state == "failed" and len(drives) == 1
            assert world.x_mm == start_x
            assert after_status[0][2:4] == ((0, 0), False)
            assert after_status[0][6] == "front_obstacle"
    finally:
        await rt.close()


BODY = f"/v1/robots/{ROBOT}"
UI = f"/ui/api/pet/{ROBOT}"


@pytest.mark.parametrize("grant", ["never", "stale", "regranted"])
async def test_lift_putdown_relocation(tmp_path, monkeypatch, clock, grant):
    fresh_permit = grant == "regranted"
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    op = {"Authorization": f"Bearer {token}"}
    settings = virtual_settings(tmp_path, "desk")
    speaker = SimulatedSpeaker(confirm_playback=True)
    runtime = Runtime(settings, chat=SimulatedChat(), speaker=speaker)
    async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}

        async def ui(path, payload):
            response = await client.post(UI + path, headers=csrf, json=payload)
            assert response.status_code == 200, response.text
            return response.json()

        async def nav(goal):
            return await client.post(BODY + "/navigate", headers=op, json={"goal": goal})

        async def enable():
            response = await client.post(BODY + "/enable", headers=op)
            assert response.status_code == 200, response.text
            assert response.json()["operator_permit"] and not response.json()["physical_armed"]

        head = rt.coordinator.heads[ROBOT]
        world = head.world
        state = rt.spatial.state(ROBOT)
        coord = rt.coordinator
        assert not settings.robot(ROBOT).motion_enabled and state.grid is None
        await ui("/media/source", {"source": "virtual_desk"})
        await ui("/permissions", {"camera_enabled": True, "motion_enabled": True})
        assert state.map_to_odom is not None and state.grid.anchored and state.viewpoints
        old_anchor, old_origin, old_epoch = state.anchor_id, state.origin_id, state.epoch
        start0, heading = rt.spatial.localized_pose_cell_heading(ROBOT, state.last_navigation_pose)
        assert heading == 0
        goal = (start0[0] + 1, start0[1])

        def permit_stamp():
            return (
                coord.permits.get(ROBOT), coord._permit_continuous_deadlines.get(ROBOT),
                coord._permit_motion_generation.get(ROBOT), coord._permit_epoch[ROBOT],
            )

        if grant != "never":
            await enable()
        old_permit = permit_stamp()
        assert (old_permit[0] is not None) is (grant != "never")
        old_toggle = settings.robot(ROBOT).motion_toggle_generation
        initial_x = world.x_mm
        assert not world.armed and not world.motor[0] and not world.motor[1]
        before = set(coord.jobs)
        start_commands = len(head.commands)

        lifted = await ui("/desk/action", {"action": "set_lifted", "lifted": True})
        assert lifted["ok"] and world.lifted_off_desk and not world.armed
        assert state.epoch > old_epoch and state.map_to_odom is None and not state.viewpoints
        assert not any(world.motor)
        assert (await nav(goal)).status_code == 409 and set(coord.jobs) == before
        await ui("/desk/action", {"action": "set_lifted", "lifted": False})
        assert not world.lifted_off_desk and not world.armed and world.x_mm == initial_x
        assert state.map_to_odom is None
        assert (await nav(goal)).status_code == 409 and set(coord.jobs) == before

        # Real survey-on-camera-grant; no new Motion tap or operator permit.
        # First changed-origin bracket retires previous pose reference, second binds new one.
        surveys = 0
        for _ in range(2):
            await ui("/permissions", {"camera_enabled": True})
            surveys += 1
            if state.map_to_odom is not None:
                break
        assert state.map_to_odom is not None and state.grid.anchored and state.viewpoints
        assert state.anchor_id != old_anchor and state.origin_id != old_origin
        assert state.origin_id == str(world.origin) and state.epoch > old_epoch
        assert settings.robot(ROBOT).motion_toggle_generation == old_toggle
        start1, heading = rt.spatial.localized_pose_cell_heading(ROBOT, state.last_navigation_pose)
        assert heading == 0
        new_goal = (start1[0] + 1, start1[1])
        assert state.grid.state(*new_goal, now_us=rt.spatial.now_us()) == "safe"
        assert set(coord.jobs) == before and world.x_mm == initial_x and not world.armed
        assert not any(cmd.startswith("drive ") for cmd in head.commands[start_commands:])
        if ROBOT in coord.permits:
            assert permit_stamp() == old_permit
        print("surveys", surveys, "origin", old_origin, "->", state.origin_id,
              "permit before/after", old_permit, permit_stamp())

        _pulse_clock(monkeypatch, clock)
        if fresh_permit:
            await enable()
            fresh_stamp = permit_stamp()
            assert fresh_stamp[0] > old_permit[0] and fresh_stamp[1] > old_permit[1]
            assert fresh_stamp[2] == old_permit[2] and fresh_stamp[3] > old_permit[3]
        response = await nav(new_goal)
        accepted = response.status_code == 202
        if accepted:
            job_id = response.json()["id"]
            await asyncio.wait_for(coord.tasks[job_id], timeout=5)
            job = coord.jobs[job_id]
            drive_commands = [cmd for cmd in head.commands[start_commands:]
                              if cmd.startswith("drive ")]
            moved = world.x_mm - initial_x
            print("navigation", grant, job.state, job.error,
                  "dx", moved, "drive count", len(drive_commands), "result", job.result)
            assert not world.armed and not any(world.motor)
            assert ROBOT not in coord.permits and not coord.has_motion_authority(ROBOT)
            # Reobserve a stationary desk if the executed route retired its map;
            # an identical request cannot consume the same permit twice.
            for _ in range(2):
                if state.map_to_odom is not None:
                    break
                await ui("/permissions", {"camera_enabled": True})
            assert rt.spatial.state(ROBOT).map_to_odom is not None
            retry_commands = len(head.commands)
            retry_jobs = set(coord.jobs)
            retry = await nav(new_goal)
            assert retry.status_code == 409 and "Operator permit missing" in retry.text
            assert len(head.commands) == retry_commands and set(coord.jobs) == retry_jobs
            assert world.x_mm == initial_x + moved and not coord.has_motion_authority(ROBOT)
            if fresh_permit:
                assert job.state == "succeeded" and job.result["arrived"]
                assert job.result["final_cell"] == new_goal and 10 <= moved < 30
                assert drive_commands
            else:
                assert not drive_commands and moved == 0, "Old permit traveled after relocation"
        else:
            print("navigation", grant, response.status_code, response.text)
            assert set(coord.jobs) == before and world.x_mm == initial_x
            assert response.status_code == 409 and "Operator permit missing" in response.text
            assert not any(cmd.startswith("drive ") for cmd in head.commands[start_commands:])
        assert accepted is fresh_permit
