"""Independent #2328 admission/replay/STOP checks on the virtual desk."""
import asyncio

import httpx
import pytest
from desk_robot import controller
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _project_app
from test_virtual_spatial_startup import ROBOT, _advance_drive, _go_plan, virtual_settings
from test_virtual_spatial_startup import clock as clock

QUESTION = "Approach the red key."


async def grant(rt, post, clock):
    rt.pet.states[ROBOT].enabled = True
    clock.now += 0.1
    await post(f"/ui/api/pet/{ROBOT}/permissions", {
        "camera_enabled": True, "motion_enabled": True,
    })
    await rt.pet._touch_from_body(ROBOT, rt.pet.states[ROBOT].generation)
    assert rt.spatial.state(ROBOT).grid.anchored
    assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(ROBOT)


@pytest.mark.parametrize("cut", ["before-dispatch", "after-dispatch"])
@pytest.mark.parametrize(("interrupt", "redelivery"), [
    ("retry", None), ("stop", "old-event"), ("stop", "fresh-event"),
], ids=["retry", "stop-old", "stop-fresh"])
async def test_replay_or_stop_during_held_drive(
    tmp_path, monkeypatch, clock, cut, interrupt, redelivery,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    monkeypatch.setattr(controller, "asyncio", _advance_drive(clock))
    entered, release = asyncio.Event(), asyncio.Event()
    requests, actual_commands = [], []

    def model(request):
        requests.append(request.url.path)
        return _go_plan(request)

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(virtual_settings(tmp_path, "desk"), token, provider) as (rt, post, ask, _),
    ):
        await grant(rt, post, clock)
        head = rt.coordinator.heads[ROBOT]
        original_command = head.command
        state = rt.pet.turn_states[ROBOT]

        async def send(command):
            if command.startswith("drive ") and not entered.is_set():
                if cut == "after-dispatch":
                    result = await original_command(command)
                    actual_commands.append(command)
                    assert result["ok"]
                entered.set()
                await release.wait()
                if cut == "after-dispatch":
                    return result
            result = await original_command(command)
            actual_commands.append(command)
            return result

        monkeypatch.setattr(head, "command", send)
        start = head.world.x_mm
        first = await ask("event-a", QUESTION)
        job, = rt.coordinator.jobs.values()
        assert any(r["data"].get("job_id") == job.id for r in first["tool_results"])
        task = rt.coordinator.tasks[job.id]
        try:
            await asyncio.wait_for(entered.wait(), 3)
            assert job.state == "running"
            assert sum(c.startswith("drive ") for c in actual_commands) == (cut == "after-dispatch")
            generation, before, offset = state.generation, len(requests), len(actual_commands)
            if interrupt == "retry":
                await asyncio.wait_for(ask("event-a", QUESTION), 3)
                assert (state.generation, len(requests)) == (generation, before)
                assert list(rt.coordinator.jobs) == [job.id]
                assert job.state == "running"
            else:
                await asyncio.wait_for(post(f"/v1/robots/{ROBOT}/stop", {}), 5)
                assert state.generation > generation
        finally:
            release.set()
        await asyncio.wait_for(task, 5)
        assert job._terminal_stop == "acknowledged", job.error
        assert not any(head.world.motor) and not rt.coordinator.has_motion_authority(ROBOT)
        drives = [c for c in actual_commands[offset:] if c.startswith("drive ")]
        print(
            "drive boundary", cut, interrupt, job.state, job.error,
            len(drives), head.world.x_mm - start,
        )
        if interrupt == "stop":
            assert job.state == "cancelled" and not drives
        else:
            assert job.state == "succeeded" and drives, job.error
            assert 10 <= head.world.x_mm - start < 30

    if interrupt != "stop":
        return
    # A previously admitted command, explicitly stopped before terminal arrival,
    # must not acquire motion afresh after reopening the same persisted store.
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(virtual_settings(tmp_path, "desk"), token, provider) as (rt, post, ask, _),
    ):
        await grant(rt, post, clock)
        head = rt.coordinator.heads[ROBOT]
        start = head.world.x_mm
        await ask("event-a" if redelivery == "old-event" else "fresh-event", QUESTION)
        # Settle any erroneous job before the assertions, so a failure cannot
        # leave a simulation task or motion permit active.
        for task in list(rt.coordinator.tasks.values()):
            await asyncio.wait_for(task, 5)
        print(
            "stopped replay after reopen", cut, redelivery, len(rt.coordinator.jobs),
            head.world.x_mm - start,
        )
        assert not rt.coordinator.has_motion_authority(ROBOT) and not any(head.world.motor)
        if redelivery == "old-event":
            assert not rt.coordinator.jobs
            assert not any(c.startswith("drive ") for c in head.commands)
            assert head.world.x_mm == start
        else:
            new_job, = rt.coordinator.jobs.values()
            assert new_job.id != job.id and new_job.state == "succeeded"
            assert new_job._terminal_stop == "acknowledged"
            assert any(c.startswith("drive ") for c in head.commands)
            assert 10 <= head.world.x_mm - start < 30


async def test_duplicate_joins_pending_admission(tmp_path, monkeypatch, clock):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    monkeypatch.setattr(controller, "asyncio", _advance_drive(clock))
    model_started, duplicate_joined = asyncio.Event(), asyncio.Event()
    requests = []
    shield = asyncio.shield

    async def model(request):
        requests.append(request.url.path)
        if len(requests) == 1:
            pending = rt.pet._turn_replies[ROBOT].pending["event-a"].future

            def watch(task):
                if task is pending:
                    duplicate_joined.set()
                return shield(task)

            monkeypatch.setattr(asyncio, "shield", watch)
            model_started.set()
            await asyncio.wait_for(duplicate_joined.wait(), 2)
        return _go_plan(request)

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(virtual_settings(tmp_path, "desk"), token, provider) as (rt, post, ask, _),
    ):
        await grant(rt, post, clock)
        first = asyncio.create_task(ask("event-a", QUESTION))
        try:
            await asyncio.wait_for(model_started.wait(), 3)
            original, duplicate = await asyncio.wait_for(
                asyncio.gather(first, ask("event-a", QUESTION)), 4,
            )
            assert duplicate_joined.is_set()
            assert original["event_id"] == duplicate["event_id"] == "event-a"
            job, = rt.coordinator.jobs.values()
            assert any(row["data"].get("job_id") == job.id for row in original["tool_results"])
            await asyncio.wait_for(rt.coordinator.tasks[job.id], 5)
            assert job.state == "succeeded" and job._terminal_stop == "acknowledged"
            assert len(requests) == 2
        finally:
            if not first.done():
                first.cancel()
                await asyncio.gather(first, return_exceptions=True)
        assert not rt.coordinator.has_motion_authority(ROBOT)
