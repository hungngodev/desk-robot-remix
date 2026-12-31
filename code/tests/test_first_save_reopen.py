"""A committed first project and a missing follow-up are separate outcomes."""

import httpx
import pytest
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls
from test_project_week import _activity_prompt, _look_call, _say, _set_scene


@pytest.mark.parametrize("reads", [0, 2], ids=["direct", "after_two_looks"])
@pytest.mark.parametrize("ending", ["explicit_silence", "lost_reply"])
async def test_first_save_survives_final_reply_loss(tmp_path, monkeypatch, reads, ending):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    robot = "robot-01"
    receipts = []
    requests = 0

    def model(request):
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
            return _native_project_calls([{"op": "promote_project", "title": "Mosaics"}])
        receipts.append((requests, rows[-1]))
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
        await rt.pet._speech_tasks[robot]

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

    before_reopen = requests
    async with _authorized_project_session(tmp_path, token, model) as (_, _, _, projects):
        assert await projects() == snapshot
        assert requests == before_reopen
