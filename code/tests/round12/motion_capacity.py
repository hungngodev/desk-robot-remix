"""Same-session replay before ARM. Run pytest -qs tests/round12/motion_capacity.py.

A, then 126 or 127 silent turns, then B straddle the current 128-turn cache.
Only admission and ownership are tested, not B reaching its destination.
"""
import asyncio

import httpx
import pytest
from desk_robot import controller
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _project_app
from test_r12_motion_replay import QUESTION, grant
from test_virtual_spatial_startup import ROBOT, _advance_drive, _go_plan, virtual_settings
from test_virtual_spatial_startup import clock as clock


@pytest.mark.parametrize(("fill", "event"), [
    (126, "old"), (127, None), (127, "old"), (127, "fresh"),
])
async def test_capacity_motion(tmp_path, monkeypatch, clock, fill, event):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    monkeypatch.setattr(controller, "asyncio", _advance_drive(clock))
    entered, release = asyncio.Event(), asyncio.Event()
    moving = True
    calls = []

    def model(request):
        if moving:
            return _go_plan(request)
        calls.append(request.url.path)
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(virtual_settings(tmp_path, "desk"), token, provider) as (rt, post, ask, _),
    ):
        await grant(rt, post, clock)
        head = rt.coordinator.heads[ROBOT]
        state = rt.pet.turn_states[ROBOT]
        await ask("old", QUESTION)
        first, = rt.coordinator.jobs.values()
        await asyncio.wait_for(rt.coordinator.tasks[first.id], 5)
        assert first.state == "succeeded" and first._terminal_stop == "acknowledged"
        moving = False
        for i in range(fill):
            await ask(f"filler-{i}", "No reply needed.")
        assert len(calls) == fill
        # Refresh the actual virtual safety sample after the long UI sequence.
        await rt.pet._touch_from_body(ROBOT, rt.pet.states[ROBOT].generation)
        send = head.command

        async def hold(command):
            if command in ("arm", "armdrive") and not entered.is_set():
                entered.set()
                await release.wait()
            return await send(command)

        monkeypatch.setattr(head, "command", hold)
        moving = True
        try:
            reply = await ask("newer", QUESTION)
            results = reply["tool_results"]
            assert len(results) == 1 and results[0]["data"].get("job_id"), results
            job = rt.coordinator.jobs[results[0]["data"]["job_id"]]
            assert job.id != first.id
            task = rt.coordinator.tasks[job.id]
            await asyncio.wait_for(entered.wait(), 3)
            assert job.state == "running"
            moving = False
            calls.clear()
            before = state.generation
            retained = "old" in rt.pet._turn_replies[ROBOT].completed  # Diagnostic only.
            if event is not None:
                await asyncio.wait_for(ask(event, QUESTION), 3)
            after = state.generation
            held_state = job.state
        finally:
            release.set()
        await asyncio.wait_for(task, 5)
        print(fill, event, retained, before, after, calls, job.state, job.error)
        assert set(rt.coordinator.jobs) == {first.id, job.id}
        assert job._terminal_stop == "acknowledged"
        assert not any(head.world.motor) and not rt.coordinator.has_motion_authority(ROBOT)
        if event == "fresh":
            assert after > before and calls and job.state == "cancelled"
        else:
            assert after == before and not calls and held_state == "running"
            assert job.state != "cancelled"
