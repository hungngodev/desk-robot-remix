"""A committed first project and a missing follow-up are separate outcomes."""

import asyncio

import httpx
import pytest
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls
from test_project_week import _activity_prompt, _look_call, _opportunity, _say, _set_scene


@pytest.mark.parametrize(("reads", "ending"), [
    (0, "explicit_silence"), (0, "lost_reply"),
    (2, "explicit_silence"), (2, "lost_reply"), (2, "deadline"), (2, "resume"),
])
async def test_first_save_survives_final_reply_loss(tmp_path, monkeypatch, reads, ending):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    robot = "robot-01"
    receipts = []
    requests = 0

    cancelled = asyncio.Event()
    save = {"op": "promote_project", "title": "Mosaics"}

    async def model(request):
        nonlocal requests
        requests += 1
        rows = _activity_prompt(request).get("tool_results", [])
        if requests <= reads:
            call = _look_call()
            call["id"] = f"read{requests}"
            target = {"question": "What is here?"} if requests == 1 else {"focus": "blue key"}
            call["function"]["arguments"] = {"view": "virtual_desk", **target}
            return httpx.Response(200, json={"message": {"tool_calls": [call]}})
        if requests == reads + 1:
            if reads:
                assert rows[-1]["data"]["visible_matches"] == ["blue key"]
            return _native_project_calls([save])
        receipts.append((requests, rows[-1]))
        if ending in ("deadline", "resume"):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
        if ending == "lost_reply":
            raise httpx.ReadTimeout("Synthetic lost follow-up", request=request)
        return _say('{"action":"silence","text":"","tool_calls":[]}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, projects):
        if reads:
            await _set_scene(post, "red_tape_blue_keys")
        assert not await projects()
        state = rt.pet.states[robot]
        state.enabled = True
        rt.pet.set_voice_monitor_ready(True)
        await rt.pet._reconsider_activity()
        # The outer watchdog fails the test; only the scheduler should expire the call.
        async with asyncio.timeout(rt.pet.max_observation_age + 5) as watchdog:
            await rt.pet._speech_tasks[robot]
            if ending in ("deadline", "resume"):
                await cancelled.wait()
                assert not state.last_error
                assert state.last_initiative_suppression == "event_expired_during_reasoning"

        assert not watchdog.expired()
        snapshot = await projects()
        project, = snapshot
        assert project["title"] == "Mosaics" and project["revision"] == 1
        assert receipts and receipts[0][0] == reads + 2
        for _, receipt in receipts:
            assert receipt["ok"] and receipt["data"]["created"]
            assert receipt["data"]["project_id"] == project["id"]
        assert not rt.conversation.speaker.spoken
        assert state.activity_silences == 0
        chosen = state.last_initiative_suppression == "model_chose_silence"
        assert chosen == (ending == "explicit_silence")

    repeated = []

    def retry(request):
        context = _activity_prompt(request)
        rows = context.get("tool_results", [])
        repeated.append(rows)
        if not rows:
            if ending == "resume":
                current, = context["active_projects"]
                return _native_project_calls([{
                    "op": "update_project", "project_id": current["id"],
                    "expected_revision": current["revision"], "next_experiment": "Compare shapes.",
                }])
            return _native_project_calls([save])
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, retry) as (rt, _, _, projects):
        assert await projects() == snapshot
        assert not repeated
        if ending in ("deadline", "resume"):
            # A new opportunity, not a replay of a directed event ID.
            await _opportunity(rt)
            initial, final = repeated
            assert not initial
            receipt, = final
            assert receipt["ok"] and receipt["data"]["project_id"] == project["id"]
            if ending == "resume":
                assert receipt["data"]["updated"]
                revised, = await projects()
                assert revised["id"] == project["id"] and revised["revision"] == 2
                assert revised["next_experiment"] == "Compare shapes."
                assert revised["last_verified_step"] == project["last_verified_step"]
            else:
                assert receipt["data"]["created"] is False
                assert await projects() == snapshot
            assert not rt.conversation.speaker.spoken


@pytest.mark.parametrize("operation", ["create_project", "get_effective_behavior"])
@pytest.mark.parametrize("locked", [False, True])
async def test_first_save_leaves_the_voice_loop_responsive(
    tmp_path, monkeypatch, locked, operation,
):
    import sys
    import time

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    loop = asyncio.get_running_loop()
    heartbeat = loop.create_future()
    finished = []
    child = None
    decisions = []
    reading = operation == "get_effective_behavior"

    async def contend():
        nonlocal child
        transaction = "BEGIN IMMEDIATE" if locked else "BEGIN"
        if reading:
            transaction = "BEGIN EXCLUSIVE" if locked else "BEGIN IMMEDIATE"
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-c",
            "import sqlite3,sys,time; db=sqlite3.connect(sys.argv[1]); "
            "assert db.execute('pragma journal_mode').fetchone()[0] == 'delete'; "
            "db.execute(sys.argv[2]); print('ready',flush=True); "
            "time.sleep(.65); print(time.monotonic(),flush=True); db.rollback()",
            str(rt.settings.memory_dir / "robot-01.sqlite3"),
            transaction,
            stdout=asyncio.subprocess.PIPE,
        )
        assert (await asyncio.wait_for(child.stdout.readline(), 2)).strip() == b"ready"

    async def model(request):
        decisions.append(_activity_prompt(request))
        if reading or decisions[-1].get("tool_results"):
            return _say('{"action":"silence"}')
        await contend()
        return _native_project_calls([{"op": "promote_project", "title": "Kites"}])

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        original = getattr(rt.memory, operation)
        if reading:
            load = rt.pet._load_proactive_context

            async def prefetch(*args, **kwargs):
                context = await load(*args, **kwargs)
                await contend()
                return context

            monkeypatch.setattr(rt.pet, "_load_proactive_context", prefetch)

        def observed(*args, **kwargs):
            if child is None or finished:
                return original(*args, **kwargs)
            start = time.monotonic()
            loop.call_soon_threadsafe(lambda: heartbeat.set_result((start, time.monotonic())))
            result = original(*args, **kwargs)
            finished.append(time.monotonic())
            return result

        monkeypatch.setattr(rt.memory, operation, observed)
        try:
            await _opportunity(rt)
            start, tick = await asyncio.wait_for(heartbeat, 2)
            released = float(await asyncio.wait_for(child.stdout.readline(), 2))
            if reading:
                assert decisions and decisions[0]["role"] == "initiative"
                assert not await projects()
            else:
                project, = await projects()
                assert project["title"] == "Kites" and project["revision"] == 1
            assert not rt.conversation.speaker.spoken
            assert start < released, "Writer finished before the operation started"
            end, = finished
            if locked:
                assert released <= end, "Operation did not wait for the writer"
            assert tick < released, (tick - start, released - start, end - start)
        finally:
            if child is not None:
                await child.wait()


@pytest.mark.parametrize("corrected", [False, True])
async def test_first_save_uses_current_favorite_game(tmp_path, monkeypatch, corrected):
    from desk_robot.api import create_app
    from test_phase7_virtual_sessions import _make_settings, _open_app

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    auth = {"Authorization": f"Bearer {token}"}
    path = "/v1/pet/robot-01/core-memory/favorite_game"
    current = "checkers" if corrected else "chess"
    prompts = []
    started, release = asyncio.Event(), asyncio.Event()

    async def model(request):
        prompts.append(_activity_prompt(request))
        if len(prompts) > 1:
            return _say('{"action":"silence"}')
        started.set()
        await release.wait()
        return _native_project_calls([{
            "op": "promote_project", "title": "Game practice", "summary": "Practice chess",
            "on_success": {"action": "silence"},
        }])

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider:
        async with _open_app(create_app(settings)) as (rt, client):
            rt.conversation.chat.client = provider
            initial = await client.put(path, headers=auth, json={"value": "chess"})
            assert initial.raise_for_status().json()["changed"]
            task = asyncio.create_task(_opportunity(rt))
            try:
                await asyncio.wait_for(started.wait(), 3)
                assert prompts[0]["operator_curated_preferences"] == "favorite_game: chess"
                edit = await client.put(path, headers=auth, json={"value": current})
                assert edit.raise_for_status().json()["changed"] is corrected
            finally:
                release.set()
                await task
        reopen_index = len(prompts)
        async with _open_app(create_app(settings)) as (rt, client):
            rt.conversation.chat.client = provider
            saved = await client.get("/v1/pet/robot-01/projects", headers=auth)
            projects = saved.raise_for_status().json()["projects"]
            await _opportunity(rt)

    assert len(prompts) > reopen_index
    first = prompts[reopen_index]
    assert first["operator_curated_preferences"] == f"favorite_game: {current}"
    expected = [] if corrected else ["Practice chess"]
    assert [p["summary"] for p in projects] == expected
    assert [p["summary"] for p in first.get("active_projects", [])] == expected
