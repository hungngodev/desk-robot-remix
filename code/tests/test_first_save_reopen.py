"""A committed first project and a missing follow-up are separate outcomes."""

import asyncio

import httpx
import pytest
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls
from test_project_week import _activity_prompt, _look_call, _opportunity, _say, _set_scene


@pytest.mark.parametrize(("reads", "ending"), [
    (0, "explicit_silence"), (0, "lost_reply"),
    (2, "explicit_silence"), (2, "lost_reply"), (2, "deadline"),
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
        if ending == "deadline":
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
        async with asyncio.timeout(rt.pet.max_observation_age + 5):
            await rt.pet._speech_tasks[robot]
            if ending == "deadline":
                await cancelled.wait()
                assert not state.last_error
                assert state.last_initiative_suppression == "event_expired_during_reasoning"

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
        rows = _activity_prompt(request).get("tool_results", [])
        repeated.append(rows)
        if not rows:
            return _native_project_calls([save])
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, retry) as (rt, _, _, projects):
        assert await projects() == snapshot
        assert not repeated
        if ending == "deadline":
            # A new opportunity, not a replay of a directed event ID.
            await _opportunity(rt)
            initial, final = repeated
            assert not initial
            receipt, = final
            assert receipt["ok"] and receipt["data"]["created"] is False
            assert receipt["data"]["project_id"] == project["id"]
            assert await projects() == snapshot
            assert not rt.conversation.speaker.spoken
