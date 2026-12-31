"""A committed first project and a missing follow-up are separate outcomes."""

import httpx
import pytest
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls
from test_project_week import _activity_prompt, _say


@pytest.mark.parametrize("ending", ["explicit_silence", "lost_reply"])
async def test_first_save_survives_final_reply_loss(tmp_path, monkeypatch, ending):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    robot = "robot-01"
    receipts = []
    creates = 0

    def model(request):
        nonlocal creates
        context = _activity_prompt(request)
        if not context.get("tool_results"):
            creates += 1
            return _native_project_calls([{"op": "promote_project", "title": "Mosaics"}])
        receipts.append(context["tool_results"][-1])
        if ending == "lost_reply":
            raise httpx.ReadTimeout("Synthetic lost follow-up", request=request)
        return _say('{"action":"silence","text":"","tool_calls":[]}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        assert not await projects()
        state = rt.pet.states[robot]
        state.enabled = True
        rt.pet.set_voice_monitor_ready(True)
        await rt.pet._reconsider_activity()
        await rt.pet._speech_tasks[robot]

        snapshot = await projects()
        project, = snapshot
        assert project["title"] == "Mosaics" and project["revision"] == 1
        assert creates == 1
        assert receipts and all(
            r["ok"] and r["data"]["created"] and r["data"]["project_id"] == project["id"]
            for r in receipts
        )
        assert not rt.conversation.speaker.spoken
        assert state.activity_silences == 0
        chosen = state.last_initiative_suppression == "model_chose_silence"
        assert chosen == (ending == "explicit_silence")

    async with _authorized_project_session(tmp_path, token, model) as (_, _, _, projects):
        assert await projects() == snapshot
