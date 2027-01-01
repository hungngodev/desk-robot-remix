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


@pytest.mark.parametrize(("steps", "rounds", "attach"), [
    pytest.param(("look",), None, True, id="look"),
    pytest.param(("express", "look"), None, True, id="express-first"),
    pytest.param(("look", "express"), None, True, id="express-last"),
    pytest.param(("inspect", "look"), None, True, id="inspect-first"),
    pytest.param(("look", "inspect"), None, True, id="inspect-last"),
    pytest.param(("express", "look"), 3, True, id="matched-first"),
    pytest.param(("look", "express"), 3, True, id="matched-last"),
    pytest.param(("look", "express"), 3, False, id="proposal-only"),
])
async def test_private_edit_after_look(tmp_path, monkeypatch, steps, rounds, attach):
    token, _ = _set_env_tokens(monkeypatch)
    offers = []
    outcomes = []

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
            elif steps[index] == "inspect":
                call = {"id": "status", "function": {
                    "name": "inspect", "arguments": {"target": "status"},
                }}
            else:
                call = {"function": {"name": "express", "arguments": {"mood": "thinking"}}}
            return httpx.Response(200, json={"message": {"tool_calls": [call]}})
        if index == len(steps):
            context = _activity_prompt(request)
            results = context["tool_results"]
            assert sorted(row["name"] for row in results) == sorted(steps)
            assert all(row["ok"] for row in results)
            look, = [row for row in results if row["name"] == "look"]
            assert look["data"]["visible_matches"] == ["red key"]
            if _offers_project_update(body):
                project, = context["active_projects"]
                return _native_project_calls([{
                    "op": "update_project", "project_id": project["id"],
                    "next_experiment": "Compare with yesterday",
                    **({"look_call_id": look["call_id"]} if attach else {}),
                }])
        else:
            for row in _activity_prompt(request).get("tool_results", []):
                if row["name"] == "idea":
                    outcomes.append((row["ok"], row.get("project_result")))
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        rt.memory.create_project(_ROBOT, "Find changes")
        if rounds is not None:
            # Diagnostic control only: offer equal rounds, never extend the deadline.
            run = rt.pet.run_brain_turn

            async def matched(*args, **kwargs):
                return await run(*args, **kwargs, max_tool_rounds=rounds)

            monkeypatch.setattr(rt.pet, "run_brain_turn", matched)
        await _opportunity(rt)
        game, = await projects()
        assert not rt.conversation.speaker.spoken
        assert "idea" in offers[len(steps)], (offers, game["revision"])
        assert len(outcomes) == 1 and outcomes[0][0], (steps, outcomes, game["revision"])
        assert game["revision"] == 2
        assert game["observed_label"] == ("red key" if attach else None)
        assert game["next_experiment"] == "Compare with yesterday"


@pytest.mark.parametrize("revision", [
    pytest.param({}, id="omitted"),
    pytest.param({"expected_revision": None}, id="null"),
    pytest.param({"expected_revision": 2}, id="shown"),
    pytest.param({"expected_revision": 1}, id="stale"),
])
async def test_scheduled_openai_sighting_uses_shown_revision(tmp_path, monkeypatch, revision):
    from test_phase7_virtual_sessions import _make_settings
    from test_project_brain_tool_outcome import _project_app

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.model_api_format = "openai"
    shown = 2 if revision.get("expected_revision") else 1
    outcomes = []

    def model(request):
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        context = json.loads(body["messages"][-1]["content"])
        results = context.get("tool_results") or []
        if not results:
            name, arguments = "look", {"view": "virtual_desk", "focus": "red key"}
        elif len(results) == 1:
            look, = results
            assert look["ok"] and look["data"]["visible_matches"] == ["red key"]
            project, = context["active_projects"]
            assert project["revision"] == shown
            name = "idea"
            arguments = {
                "op": "update_project", "project_id": project["id"],
                "look_call_id": look["call_id"], **revision,
            }
        else:
            outcomes.append(results[-1])
            return httpx.Response(200, json={"choices": [{"message": {
                "content": '{"action":"silence"}',
            }}]})
        spec, = [t["function"] for t in body["tools"] if t["function"]["name"] == name]
        if name == "idea":
            fields = spec["parameters"]["properties"]
            assert "null" in fields["expected_revision"]["type"]
        call = {"id": name, "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments),
        }}
        return httpx.Response(200, json={"choices": [{"message": {
            "content": "", "tool_calls": [call],
        }}]})

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(settings, token, provider) as (rt, _, _, projects),
    ):
        seed = rt.memory.create_project(_ROBOT, "Find changes")
        if shown == 2:
            rt.memory.update_project(_ROBOT, seed.id, seed.revision, summary="Watch both keys.")
        await _opportunity(rt)
        game, = await projects()
        receipt, = outcomes
        assert receipt["name"] == "idea"
        if revision.get("expected_revision") == 1:
            assert not receipt["ok"] and receipt["project_result"] == "project_revision_conflict"
            assert game["summary"] == "Watch both keys."
            assert (game["revision"], game["observed_label"]) == (2, None)
            return
        assert receipt["ok"], (receipt.get("error"), game["revision"])
        assert receipt["data"]["observation_recorded"]
        assert (game["revision"], game["observed_label"]) == (shown + 1, "red key")
