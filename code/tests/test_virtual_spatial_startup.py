"""Real virtual pet profile, no injected pose, map, envelope or safe cells."""

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest
from desk_robot import (
    controller,
    operations,
    runtime,
    spatial_runtime,
    virtual_desk,
    virtual_spatial,
)
from desk_robot.config import load_settings
from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall
from desk_robot.runtime import Runtime
from desk_robot.virtual_desk import DeskObstacle

ROBOT = "robot-01"


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    class Clock:
        now = time.monotonic()

        def monotonic(self):
            return self.now

        def __getattr__(self, name):
            return getattr(time, name)

    clock = Clock()

    class Timing:
        def __getattr__(self, name):
            return getattr(asyncio, name)

        async def sleep(self, delay):
            clock.now += delay
            await asyncio.sleep(0)

    for module in (runtime, virtual_desk, virtual_spatial, spatial_runtime, controller):
        monkeypatch.setattr(module, "time", clock)
    monkeypatch.setattr(virtual_desk, "asyncio", Timing())
    monkeypatch.setattr(virtual_spatial, "asyncio", Timing())
    for module in (spatial_runtime, controller, operations):
        monkeypatch.setattr(module, "continuous_monotonic", clock.monotonic)
    monkeypatch.setattr(operations, "monotonic", clock.monotonic)
    return clock


def virtual_settings(tmp_path, backend):
    if backend == "mujoco":
        pytest.importorskip("mujoco")
    return load_settings(
        Path(__file__).resolve().parents[1] / "config" / "virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
            "virtual_world": backend, "pet_autostart_enabled": False,
        },
    )


async def launch(tmp_path, backend):
    return await Runtime.create(virtual_settings(tmp_path, backend))


async def test_virtual_drive_expires_during_final_validation(tmp_path, clock):
    rt = await launch(tmp_path, "desk")
    try:
        head = rt.coordinator.heads[ROBOT]

        def delayed_check():
            clock.now += 0.250

        with pytest.raises(operations.OperationError, match="Drive dispatch expired"):
            await operations.dispatch_job_command(
                head, "drive 20 20 100", lambda: None, robot_id=ROBOT, dispatch_check=delayed_check,
            )
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
    finally:
        await rt.close()


@pytest.mark.parametrize("backend", ["desk", "mujoco"])
@pytest.mark.parametrize("target", ["goal", "red keys", "stalled", "brain", "wrapped candy"])
async def test_virtual_profile_starts_unmapped_then_measures_a_step(
    tmp_path, backend, monkeypatch, target, clock,
):
    rt = await launch(tmp_path, backend)
    try:
        head = rt.coordinator.heads[ROBOT]
        state = rt.spatial.state(ROBOT)
        assert not rt.settings.robot(ROBOT).motion_enabled and state.grid is None
        if target == "wrapped candy":
            head.world.objects = {target: head.world.objects[target]}
            head.world.move_object(target, 520, 300)
        status = await head.status()
        assert status["ranges"]["valid_mask"] == 31
        assert status["ranges"]["mm"][:4] == [35] * 4
        assert virtual_spatial._healthy(status, ROBOT)
        status["ranges"]["mm"][2] = 22
        assert not virtual_spatial._healthy(status, ROBOT)
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        assert state.grid is not None and state.grid.anchored, state.invalidated_reason
        assert state.map_to_odom and state.viewpoints and state.floor_projection
        start, heading = rt.spatial.localized_pose_cell_heading(ROBOT, state.last_navigation_pose)
        assert heading == 0
        goal = start[0] + 1, start[1]
        counts = rt.spatial.grid_summary(ROBOT)["cell_counts"]
        assert counts["unknown"] > counts["safe"] > 0
        assert state.grid.state(*goal, now_us=rt.spatial.now_us()) == "safe"
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
        head.world.set_wheel_stall(target == "stalled")
        clock.now += 0.01
        initial_x = head.world.x_mm

        class Clock:
            def __getattr__(self, name):
                return getattr(asyncio, name)

            async def sleep(self, delay):
                if delay == 0.05:
                    clock.now += delay
                else:
                    await asyncio.Event().wait()

        monkeypatch.setattr(controller, "asyncio", Clock())
        if target == "brain":
            rounds = []

            class Planner:
                async def decide(self, context, tools, *, turn_generation):
                    receipts = context.get("tool_results") or ()
                    rounds.append((turn_generation, [(r["name"], r["ok"]) for r in receipts]))
                    if receipts:
                        return BrainDecision(action="silence")
                    return BrainDecision(action="tool", tool_calls=(
                        ToolCall("see", "look", {"focus": "red keys"}),
                        ToolCall("go", "approach", {"target": "red key", "max_steps": 1}),
                    ))

            pet = rt.pet
            pet.conversation.chat = Planner()
            pet.states[ROBOT].enabled = True
            old_anchor = state.anchor_id
            clock.now += 301
            await pet._touch_from_body(ROBOT, pet.states[ROBOT].generation)
            assert state.anchor_id != old_anchor and state.grid.anchored
            anchor = state.anchor_id
            result = await pet.run_brain_turn(ROBOT, InteractionTurn(
                ROBOT, 0, "human", "Look for and approach the red keys.", is_directed=True,
            ))
            assert len(result.tool_results) == 2, {
                "rounds": rounds, "action": result.action,
                "same_anchor": state.anchor_id == anchor,
                "returned": [r["name"] for r in result.tool_results],
                "turn": (result.turn_generation, pet.turn_states[ROBOT].generation),
                "jobs": [(j.state, j._terminal_stop) for j in rt.coordinator.jobs.values()],
                "delta_x_mm": head.world.x_mm - initial_x,
                "motor_active": any(head.world.motor),
            }
            look, approach = result.tool_results
            assert look["data"]["detected"], look
            assert look["data"]["visible_matches"] == ["red key"]
            assert approach["data"]["dispatched"] and not approach["verified_motion"], approach
            job = rt.coordinator.jobs[approach["data"]["job_id"]]
            assert ROBOT not in rt.coordinator.permits
        else:
            await rt.coordinator.operator_arm(ROBOT)
            request = (
                {"label": target} if target in {"red keys", "wrapped candy"} else {"goal": goal}
            )
            job = rt.coordinator.navigate(ROBOT, **request, max_steps=1)
        await rt.coordinator.tasks[job.id]
        if target == "stalled":
            assert job.state == "failed" and "progress" in job.error, job.error
            assert not any(head.world.motor) and head.world.x_mm == initial_x
            assert state.map_to_odom is None
            return
        assert job.state == "succeeded", job.error
        assert job.result["final_cell"] == goal
        if target in {"red keys", "brain", "wrapped candy"}:
            assert job.result["target_observed"] and not job.result["arrived"], job.result
        else:
            assert job.result["arrived"]
        assert 10 <= head.world.x_mm - initial_x < 30
        assert not any(head.world.motor)
    finally:
        await rt.close()


@pytest.mark.parametrize("backend", ["desk", "mujoco"])
async def test_lost_evidence_never_yields_free_floor(tmp_path, backend):
    rt = await launch(tmp_path, backend)
    try:
        head = rt.coordinator.heads[ROBOT]
        world = head.world
        state = rt.spatial.state(ROBOT)
        await rt.apply_owner_permissions(ROBOT, camera_enabled=False, motion_enabled=True)
        assert state.grid is None
        world.range_fault_lanes.add(0)
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True)
        assert state.map_to_odom is None
        world.range_fault_lanes.clear()
        world.add_obstacle(DeskObstacle("wall", 393, 290, 20, 20))
        await rt.spatial.observe_virtual_desk(ROBOT, head)
        assert state.map_to_odom is not None
        start, heading = rt.spatial.localized_pose_cell_heading(ROBOT, state.last_navigation_pose)
        goal = start[0] + 1, start[1]

        def route():
            return rt.spatial.plan_navigation(ROBOT, start=start, heading=heading, goal=goal)[0]

        assert route().status == "rejected"
        world.remove_obstacle("wall")
        await rt.spatial.observe_virtual_desk(ROBOT, head)
        assert route().status == "planned"
        world.move_object("red keys", 393, 300)
        assert route().status == "rejected"
        await rt.spatial.observe_virtual_desk(ROBOT, head)
        assert route().status == "rejected"
        world.set_lifted(True)
        assert state.map_to_odom is None
        assert not state.viewpoints
        assert not head.commands
    finally:
        await rt.close()


@pytest.mark.parametrize("backend", ["desk", "mujoco"])
async def test_supported_floor_cannot_be_inferred_from_clear_rays(tmp_path, backend, clock):
    rt = await launch(tmp_path, backend)
    try:
        head = rt.coordinator.heads[ROBOT]
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        before = await head.status()
        summary = rt.spatial.grid_summary(ROBOT)
        assert summary["viewpoints"] == 1
        assert summary["forward_step_coverage"] == {
            "required_cells": 86, "downward_ray_cells": 4, "synthetic_floor_cells": 86,
        }

        # Seven squares at the new leading edge now lack whole-cell support.
        head.world.width_mm = 430
        clock.now += 1.6
        await rt.spatial.observe_virtual_desk(ROBOT, head)
        after = await head.status()
        assert before["ranges"]["mm"][:4] == after["ranges"]["mm"][:4] == [35] * 4
        if backend == "mujoco":
            # Even all eight point channels cannot distinguish these desks.
            for group in ("ranges", "side_ranges"):
                assert before[group]["mm"] == after[group]["mm"]
        summary = rt.spatial.grid_summary(ROBOT)
        assert summary["forward_step_coverage"] == {
            "required_cells": 86, "downward_ray_cells": 4, "synthetic_floor_cells": 79,
        }
        assert summary["source"] == "virtual_local_depth" and not summary["dock_localized"]
        assert summary["blocked_reason"] == "no_supported_forward_step"
        assert not summary["physical_acceptance_pass"] and not summary["motor_authorized"]
        state = rt.spatial.state(ROBOT)
        start, heading = rt.spatial.localized_pose_cell_heading(ROBOT, state.last_navigation_pose)
        route, _, _ = rt.spatial.plan_navigation(
            ROBOT, start=start, heading=heading, goal=(start[0] + 1, start[1]),
        )
        assert route.status == "rejected"
    finally:
        await rt.close()


@pytest.mark.parametrize("backend", ["desk", "mujoco"])
async def test_point_sensors_alone_never_supply_whole_cells(tmp_path, backend, monkeypatch):
    rt = await launch(tmp_path, backend)
    try:
        head = rt.coordinator.heads[ROBOT]
        # Keep the real survey and its pose/camera bracket. Withhold only the
        # synthetic instrument's floor and clearance batches from the map.
        monkeypatch.setattr(virtual_spatial.VirtualDepthGrid, "_extra_channels", frozenset())
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        assert virtual_spatial._healthy(await head.status(), ROBOT)
        state = rt.spatial.state(ROBOT)
        start, heading = rt.spatial.localized_pose_cell_heading(ROBOT, state.last_navigation_pose)
        route, _, _ = rt.spatial.plan_navigation(
            ROBOT, start=start, heading=heading, goal=(start[0] + 1, start[1]),
        )
        summary = rt.spatial.grid_summary(ROBOT)
        assert summary["forward_step_coverage"]["synthetic_floor_cells"] == 0
        assert summary["cell_counts"].get("safe", 0) == 0
        assert route.reason == "unsafe_start" and not state.viewpoints and not head.commands
    finally:
        await rt.close()


async def test_survey_retires_with_source_origin_boot_and_stop(tmp_path, clock):
    rt = await launch(tmp_path, "desk")
    try:
        head = rt.coordinator.heads[ROBOT]
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        state = rt.spatial.state(ROBOT)
        first_epoch = state.epoch
        await rt.spatial.observe_virtual_desk(ROBOT, head)
        assert first_epoch == state.epoch
        clock.now += 5.1
        expired = rt.spatial.grid_summary(ROBOT)
        assert expired["cell_counts"].get("safe", 0) == 0
        assert "forward_step_coverage" not in expired
        await rt.spatial.observe_virtual_desk(ROBOT, head)
        assert state.epoch > first_epoch and state.viewpoints
        rt.virtual_media.set_source(ROBOT, "none")
        assert rt.spatial.state(ROBOT).map_to_odom is None
        rt.virtual_media.set_source(ROBOT, "virtual_desk")
        await rt.spatial.observe_virtual_desk(ROBOT, head)
        assert state.map_to_odom and state.viewpoints
        head.world.set_lifted(True)
        head.world.set_lifted(False)
        # First receipt of a different origin retires the old fence.
        await rt.spatial.observe_virtual_desk(ROBOT, head)
        assert state.map_to_odom is None
        await rt.spatial.observe_virtual_desk(ROBOT, head)
        assert state.origin_id == str(head.world.origin) and state.viewpoints
        await rt.coordinator.stop(ROBOT)
        assert state.map_to_odom is None and not state.viewpoints
        new_world = rt.replace_virtual_body(ROBOT)
        assert not rt.settings.robot(ROBOT).motion_enabled
        await rt.spatial.observe_virtual_desk(ROBOT, head)
        assert state.map_to_odom is None
        await rt.apply_owner_permissions(ROBOT, motion_enabled=True)
        assert state.body_boot == new_world.body_boot and state.camera_boot == new_world.head_boot
        assert state.viewpoints
        assert not rt.spatial.plan_navigation(
            ROBOT, start=state.viewpoints[0].cell, heading=0, label="red keys",
        )[0].cells
    finally:
        await rt.close()


@pytest.mark.parametrize("fault", ["camera", "boot", "missing_pixel", "old_depth", "shape"])
async def test_survey_rejects_changes_and_missing_measurements(tmp_path, clock, monkeypatch, fault):
    rt = await launch(tmp_path, "desk")
    try:
        head = rt.coordinator.heads[ROBOT]
        original = head.depth_frame

        def depth():
            sample = original()
            if fault == "camera":
                rt.virtual_media.report_fault(ROBOT, "camera", "interrupted")
            elif fault == "boot":
                head.world.head_boot += 1
            elif fault == "missing_pixel":
                pixels = list(sample.depth_mm)
                pixels[virtual_desk.DEPTH_PIXELS.index((0, 0))] = None
                return virtual_desk.VirtualDepthFrame(
                    sample.sample_us, sample.received_us, tuple(pixels),
                )
            elif fault == "old_depth":
                clock.now += 1
            elif fault == "shape":
                return virtual_desk.VirtualDepthFrame(
                    sample.sample_us, sample.received_us, sample.depth_mm[:-1],
                )
            return sample

        monkeypatch.setattr(head, "depth_frame", depth)
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        state = rt.spatial.state(ROBOT)
        assert not state.viewpoints and not head.commands
        if fault == "missing_pixel":
            start, _ = rt.spatial.localized_pose_cell_heading(ROBOT, state.last_navigation_pose)
            assert state.grid.state(*start, now_us=rt.spatial.now_us()) == "unknown"
        else:
            assert state.map_to_odom is None
    finally:
        await rt.close()


@pytest.mark.parametrize("change", ["off", "regrant", "stable"])
async def test_survey_context_cannot_outlive_camera_grant(tmp_path, change, clock):
    rt = await launch(tmp_path, "desk")
    submitted, spoken = [], []

    class Planner:
        async def decide(self, context, tools, *, turn_generation):
            submitted.append(context["observations"])
            if change != "stable":
                await rt.apply_owner_permissions(ROBOT, camera_enabled=False)
                if change == "regrant":
                    await rt.apply_owner_permissions(ROBOT, camera_enabled=True)
            return BrainDecision(action="speak", text="Red keys.", turn_generation=turn_generation)

    async def say(robot, text, **kwargs):
        spoken.append(text)
        return True

    clock.now = time.monotonic() + 0.1
    try:
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        pet = rt.pet
        pet.states[ROBOT].enabled = True
        pet.conversation.chat = Planner()
        pet.conversation.say_proactive = say
        turn = InteractionTurn(
            ROBOT, 0, "human", "What's nearby?", is_directed=True, source_event_id="desk-qa",
        )
        result = await pet.run_brain_turn(ROBOT, turn)
        assert len(submitted) == 1 and submitted[0].get("recent_sightings")
        assert "latest_change" not in submitted[0]
        assert spoken == (["Red keys."] if change == "stable" else [])
        assert result.action == ("speak" if change == "stable" else "silence")
        await rt.apply_owner_permissions(ROBOT, camera_enabled=False)
        assert (await pet.run_brain_turn(ROBOT, turn)).action == "silence"
        assert len(submitted) == 1
    finally:
        await rt.close()


def test_survey_alias_never_guesses_among_labels_or_discards_qualifiers():
    seen = {"red keys", "blue keys", "yellow candy"}
    for target in ("keys", "red blue keys", "green key", "key near laptop", "red"):
        assert virtual_desk.survey_label(target, seen) == target


@pytest.mark.parametrize("grant", ["none", "motion_only", "survey"])
async def test_reopened_history_cannot_grant_motion(tmp_path, monkeypatch, clock, grant):
    from test_phase7_virtual_sessions import _set_env_tokens
    from test_project_brain_tool_outcome import _project_app

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    seed = await launch(tmp_path, "desk")
    try:
        chart = seed.memory.create_project(ROBOT, "Desk journal")
        saved = seed.memory.update_project(
            ROBOT, chart.id, chart.revision, source_event_id="prior-view",
            desk_observation=lambda: ("red key", time.time() - 20),
        )
    finally:
        await seed.close()
    seen, requests = [], []

    def planner(request):
        body = json.loads(request.content)
        ctx = json.loads(body["messages"][-1]["content"])
        requests.append(ctx)
        if len(requests) == 1:
            assert not ctx.get("tool_results")
            project, = ctx["active_projects"]
            assert project["id"] == chart.id and project["revision"] == 2
            past = project["observation"]
            assert past["historical_not_current"] and past["label"] == "red key"
            assert "approach" in {t["function"]["name"] for t in body["tools"]}
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "id": "check", "function": {"name": "approach", "arguments": {
                    "target": past["label"], "max_steps": 1,
                }},
            }]}})
        assert len(requests) == 2 and ctx.get("tool_results")
        seen.extend(ctx["tool_results"])
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    cfg = virtual_settings(tmp_path, "desk")
    async with httpx.AsyncClient(transport=httpx.MockTransport(planner), trust_env=False) as local:
        async with _project_app(cfg, token, local) as (rt, post, ask, _):
            rt.pet.states[ROBOT].enabled = True
            assert rt.memory is not seed.memory and rt.memory.get_project(ROBOT, chart.id) == saved
            assert not cfg.robot(ROBOT).motion_enabled
            clock.now = time.monotonic() + 0.1
            if grant != "none":
                await post(f"/ui/api/pet/{ROBOT}/permissions", {
                    "camera_enabled": grant == "survey", "motion_enabled": True,
                })
            assert cfg.robot(ROBOT).motion_enabled == (grant != "none")
            await rt.pet._touch_from_body(ROBOT, rt.pet.states[ROBOT].generation)
            state = rt.spatial.state(ROBOT)
            if grant == "survey":
                assert state.map_to_odom is not None and state.grid.anchored
                assert state.virtual_survey and state.viewpoints
                assert any(
                    e.label == "red keys" and e.floor_mm and e.projection_qualified
                    and e.host_boot_id == rt.spatial.host_boot_id
                    for e in state.observations
                )
            else:
                assert state.map_to_odom is None and not state.observations
            request = ("revisit", "Approach the red key from your journal.")
            reply = await ask(*request)
            row, = reply["tool_results"]
            assert seen == [row] and row["name"] == "approach"
            assert not row["verified_motion"] and not row["pickup_authorized"]
            if grant == "survey":
                assert row["ok"] and row["data"]["dispatched"]
                assert row["status"] == "queued"
                assert set(rt.coordinator.jobs) == {row["data"]["job_id"]}
            else:
                assert not row["ok"] and row["status"] == "refused"
                assert row["error"] == "approach_requires_active_motion_and_pose"
                assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(ROBOT)
            ids = set(rt.coordinator.jobs)
            retry = await ask(*request)
            assert retry["action"] == "silence" and not retry["tool_results"]
            assert len(requests) == 2 and set(rt.coordinator.jobs) == ids


@pytest.mark.parametrize("mixed", [False, True])
async def test_quiet_approach_refusal_is_not_completed_work(tmp_path, mixed):
    from test_project_week import _opportunity

    rt = await launch(tmp_path, "desk")
    receipts = []

    class Planner:
        async def decide(self, context, tools, *, turn_generation):
            if context.get("tool_results"):
                receipts.extend(context["tool_results"])
                return BrainDecision(action="silence", silence_reason="model_chose_silence")
            calls = (ToolCall("go", "approach", {"target": "red key", "max_steps": 1}),)
            if mixed:
                calls = (ToolCall("see", "look", {"focus": "red keys"}), *calls)
            return BrainDecision(action="tool", tool_calls=calls)

    try:
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        rt.pet.conversation.chat = Planner()
        rt.pet.states[ROBOT].enabled = True
        await rt.pet._touch_from_body(ROBOT, rt.pet.states[ROBOT].generation)
        async with rt.coordinator.locks[ROBOT]:
            state = await _opportunity(rt)
        row = receipts[-1]
        assert row["ok"] and row["status"] == "refused" and not row["data"]["dispatched"]
        expected = "tool_partial" if mixed else "tool_failed"
        assert state.last_activity_decision == expected and state.activity_silences == 0
        outcome, = rt.memory.list_outcomes(ROBOT)
        assert outcome.outcome == expected
        assert not rt.coordinator.jobs and not rt.coordinator.heads[ROBOT].commands
    finally:
        await rt.close()


@pytest.mark.parametrize(("busy", "action", "draft", "expected"), [
    (True, "speak", "I have picked up the key.", "couldn’t start"),
    (False, "speak", "I’ve just placed the key.", "sent an approach request"),
    (True, "silence", "I have picked up the key.", ""),
    (True, "speak", "Which mug did you mean?", "Which mug did you mean?"),
])
async def test_directed_approach_reply_matches_dispatch(
    tmp_path, monkeypatch, busy, action, draft, expected,
):
    from test_phase7_virtual_sessions import _set_env_tokens
    from test_project_brain_tool_outcome import _project_app

    decisions = iter([
        {"action": "tool", "text": "", "tool_calls": [{
            "name": "approach", "arguments": {"target": "red key", "max_steps": 1},
        }]},
        {"action": action, "text": draft, "tool_calls": []},
    ])

    def planner(request):
        return httpx.Response(200, json={"message": {"content": json.dumps(next(decisions))}})

    token, _ = _set_env_tokens(monkeypatch)
    settings = virtual_settings(tmp_path, "desk")
    turn = ("place", "Put the red key beside the mug.")
    async with httpx.AsyncClient(transport=httpx.MockTransport(planner)) as client:
        async with _project_app(settings, token, client) as (rt, post, ask, _):
            rt.pet.states[ROBOT].enabled = True
            await post(f"/ui/api/pet/{ROBOT}/permissions", {
                "camera_enabled": True, "motion_enabled": True,
            })
            await rt.pet._touch_from_body(ROBOT, rt.pet.states[ROBOT].generation)
            if busy:
                async with rt.coordinator.locks[ROBOT]:
                    reply = await ask(*turn)
            else:
                reply = await ask(*turn)
            row, = reply["tool_results"]
            assert row["ok"] and row["status"] == ("refused" if busy else "queued")
            assert row["data"]["dispatched"] is not busy
            assert not row["verified_motion"] and not row["pickup_authorized"]
            assert reply["action"] == action
            if action == "silence":
                assert not reply["text"]
            else:
                assert expected in reply["text"]
            retry = await ask(*turn)
            spoken = rt.conversation.speaker.spoken
            assert spoken == ([(ROBOT, reply["text"])] if action == "speak" else [])
            assert len(rt.coordinator.jobs) == (0 if busy else 1)
            if draft != expected:
                assert draft not in reply["text"] and draft not in retry["text"]
                history = rt.conversation.histories.get(ROBOT, ())
                assert all(draft not in entry["content"] for entry in history)
