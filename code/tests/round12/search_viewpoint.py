"""S09: real rendered occlusion and qualified viewpoint search; no seeded map/labels."""
import asyncio
from hashlib import sha256

import pytest
import test_virtual_spatial_startup as fixtures
from desk_robot import controller
from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall
from desk_robot.virtual_desk import DeskObstacle

clock = fixtures.clock
ROBOT = fixtures.ROBOT


@pytest.mark.parametrize("known", [True, False], ids=["prior-seen", "never-seen"])
async def test_search_requires_fresh_pixels_from_changed_body_viewpoint(
    tmp_path, monkeypatch, clock, known,
):
    rt = await fixtures.launch(tmp_path, "desk")
    try:
        head = rt.coordinator.heads[ROBOT]
        world = head.world
        world.objects = {
            name: world.objects[name] for name in ("red keys", "blue keys", "red tape")
        }
        world.move_object("red keys", 520, 360)
        world.move_object("blue keys", 520, 410)
        world.add_obstacle(DeskObstacle("fixed-post", 430, 338.21 if known else 338.0, 10, 20))
        geometry = (tuple(world.obstacles.items()), tuple((name, obj.x_mm, obj.y_mm)
                    for name, obj in world.objects.items()))
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        state = rt.spatial.state(ROBOT)
        assert state.grid is not None and state.grid.anchored and state.map_to_odom is not None
        original_epoch, original_revision = state.epoch, world.survey_revision
        assert len(state.viewpoints) == 1 and state.viewpoints[0].viewpoint_id == "forward"
        start, heading = rt.spatial.localized_pose_cell_heading(ROBOT, state.last_navigation_pose)
        assert heading == 0
        goal = state.viewpoints[0].cell
        assert goal == (start[0] + 1, start[1])
        actual_sightings = [ob for ob in state.observations if ob.label == "red keys"]
        assert bool(actual_sightings) == known, [
            (ob.label, ob.floor_mm) for ob in state.observations
        ]
        if known:
            assert actual_sightings[-1].source == "camera_seen"
            assert actual_sightings[-1].projection_qualified and actual_sightings[-1].floor_mm

        class PulseClock:
            def __getattr__(self, name):
                return getattr(asyncio, name)

            async def sleep(self, delay):
                if delay in (0.05, 0.18):
                    clock.now += delay
                else:
                    await asyncio.sleep(delay)

        monkeypatch.setattr(controller, "asyncio", PulseClock())
        capture = head.snapshot
        pictures, receipts = [], []

        async def record():
            jpeg = await capture()
            pictures.append((world.x_mm, world.yaw_mrad, head.camera_identity, jpeg))
            return jpeg

        monkeypatch.setattr(head, "snapshot", record)

        class Planner:
            async def decide(self, context, tools, *, turn_generation):
                if context.get("tool_results"):
                    receipts.extend(context["tool_results"])
                    return BrainDecision(action="silence")
                return BrainDecision(action="tool", tool_calls=(
                    ToolCall("look", "look", {"focus": "red keys"}),
                ))

        rt.pet.conversation.chat = Planner()
        rt.pet.states[ROBOT].enabled = True

        async def look():
            decision = await rt.pet.run_brain_turn(ROBOT, InteractionTurn(
                ROBOT, 0, "human", "Look for the red keys.", is_directed=True,
            ))
            row, = decision.tool_results
            assert row == receipts[-1] and row["ok"]
            assert row["data"]["source"] == "virtual_desk" and row["data"]["captured"]
            assert not row["verified_motion"] and not row["data"]["verified_motion"]
            return row["data"]

        if known:
            print("prior sighting", [(ob.label, ob.floor_mm) for ob in state.observations])
            for _ in range(8):
                # Use real permitted body motion, never assign a pose or change geometry.
                await rt.coordinator.operator_arm(ROBOT)
                job = rt.coordinator.manual(ROBOT, "drive -40 -40 180")
                await asyncio.wait_for(rt.coordinator.tasks[job.id], 3)
                assert job.state == "succeeded", job.error
                assert not world.armed and not rt.coordinator.has_motion_authority(ROBOT)
                assert state.epoch == original_epoch
                if not await rt.coordinator.vision.detect(world.render_pet_camera(), "red keys"):
                    break
            assert world.x_mm < 300
            print("reverse view", world.x_mm)
        else:
            assert not head.commands

        hidden = await look()
        hidden_pic = pictures[-1]
        assert hidden["detected"] is False and not hidden["visible_matches"]
        assert not await rt.coordinator.vision.detect(hidden_pic[-1], "red keys")
        tape = await rt.coordinator.vision.detect(hidden_pic[-1], "red tape")
        assert tape, "red pixels should not be enough to recognize a key"
        assert not world.armed and not rt.coordinator.has_motion_authority(ROBOT)
        assert state.epoch == original_epoch and world.survey_revision == original_revision
        clock.now += 0.01
        measured_pose = await head.pose_status()
        fresh_pose = rt.spatial.observe_pose(ROBOT, measured_pose, source_fence=head.pose_fence)
        live_cell, live_heading = rt.spatial.localized_pose_cell_heading(ROBOT, fresh_pose)
        assert live_cell == start and live_heading == heading
        route, target, search = rt.spatial.plan_navigation(
            ROBOT, start=live_cell, heading=live_heading, label="red keys",
            horizon_us=20_000_000,
        )
        print("before search", known, route.status, route.reason, target, search)
        if known:
            assert target.status == "last_seen" and target.search_hint_mm is not None
            assert search.status == "viewpoint_proposal" and search.viewpoint_id == "forward"
            assert route.status == "planned" and route.cells == (start, goal)
            request = {"label": "red keys"}
        else:
            assert route.status == "rejected" and route.reason == "no_same_map_last_seen_hint"
            # An explicit owner waypoint is not an autonomously planned search.
            request = {"goal": goal}
        cutoff = len(head.commands)
        await rt.coordinator.operator_arm(ROBOT)
        job = rt.coordinator.navigate(ROBOT, max_steps=1, **request)
        await asyncio.wait_for(rt.coordinator.tasks[job.id], 5)
        print("nav", job.state, job.error, job.result, world.x_mm, state.epoch)
        assert job.state == "succeeded", job.error
        assert job.result["final_cell"] == goal and not job.result["physical_acceptance_pass"]
        if known:
            assert job.result["search_viewpoint_id"] == "forward"
            assert job.result["target_observed"] and not job.result["arrived"]
            assert job.result["status"] == "target_seen_unverified_location"
        else:
            assert job.result["status"] == "waypoint_reached" and job.result["arrived"]
        assert any(cmd.startswith("drive ") for cmd in head.commands[cutoff:])
        assert world.x_mm - hidden_pic[0] > 10
        found = await look()
        found_pic = pictures[-1]
        assert found["detected"] and found["visible_matches"] == ["red key"]
        assert hidden_pic[2] != found_pic[2] and hidden_pic[-1] != found_pic[-1]
        assert [det.observed_label for det in await rt.coordinator.vision.detect(
            found_pic[-1], "red keys",
        )] == ["red key"]
        assert geometry == (tuple(world.obstacles.items()), tuple((name, obj.x_mm, obj.y_mm)
                            for name, obj in world.objects.items()))
        assert not any(world.motor) and not world.armed
        assert not rt.coordinator.has_motion_authority(ROBOT)
        assert not any(cmd.startswith(("grip ", "lift ")) for cmd in head.commands)
        print("pixel proof", hidden_pic[:3], sha256(hidden_pic[-1]).hexdigest(),
              found_pic[:3], sha256(found_pic[-1]).hexdigest(), "result", job.result)
    finally:
        await rt.close()
