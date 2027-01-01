"""Compare access to a private write, not the model's willingness to write."""

import json

import httpx
import pytest
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls
from test_project_week import (
    _ROBOT,
    _activity_prompt,
    _look_call,
    _offers_project_update,
    _opportunity,
    _say,
)


@pytest.mark.parametrize("steps", [
    ("look",),
    ("express", "look"),
    ("look", "express"),
], ids=["look", "express-first", "express-last"])
async def test_expression_position_preserves_private_edit_opportunity(tmp_path, monkeypatch, steps):
    token, _ = _set_env_tokens(monkeypatch)
    offers = []

    def model(request):
        body = json.loads(request.content)
        index = len(offers)
        choices = {tool["function"]["name"] for tool in body["tools"]}
        offers.append(choices)
        if index < len(steps):
            assert steps[index] in choices
            if steps[index] == "look":
                call = _look_call()
                call["function"]["arguments"]["focus"] = "red key"
            else:
                call = {"function": {"name": "express", "arguments": {"mood": "thinking"}}}
            return httpx.Response(200, json={"message": {"tool_calls": [call]}})
        if index == len(steps):
            context = _activity_prompt(request)
            results = context["tool_results"]
            assert all(row["ok"] for row in results)
            look, = [row for row in results if row["name"] == "look"]
            assert look["data"]["visible_matches"] == ["red key"]
            if _offers_project_update(body):
                project, = context["active_projects"]
                return _native_project_calls([{
                    "op": "update_project", "project_id": project["id"],
                    "look_call_id": look["call_id"], "next_experiment": "Compare with yesterday",
                }])
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        rt.memory.create_project(_ROBOT, "Find changes")
        await _opportunity(rt)
        game, = await projects()
        assert not rt.conversation.speaker.spoken
        assert "idea" in offers[len(steps)], (offers, game["revision"])
        assert game["revision"] == 2
        assert game["observed_label"] == "red key"
        assert game["next_experiment"] == "Compare with yesterday"
