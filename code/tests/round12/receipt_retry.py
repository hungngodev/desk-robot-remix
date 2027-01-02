"""A restarted promotion may replay its original receipt, not a different payload."""
import json
import time

import httpx
import pytest
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls


@pytest.mark.parametrize("event", ["original", "fresh"])
@pytest.mark.parametrize("field", [
    "exact", "summary", "next_experiment", "last_verified_step", "reconsider_at",
])
async def test_receipt_after_reopen(tmp_path, monkeypatch, field, event):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    args = {
        "reconsider_at": int(time.time()) + 7200,
        "op": "promote_project", "title": "Paper puzzle", "summary": "Two patterns.",
        "next_experiment": "Compare colors.", "last_verified_step": "Counted two patterns.",
    }
    prefix = "first"
    marker = "Compare shapes instead."
    claim = "I saved the project with those details."

    def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if ctx.get("tool_results"):
            return httpx.Response(200, json={"message": {"content": claim}})
        return _native_project_calls([dict(args)], prefix=prefix)

    async with _authorized_project_session(tmp_path, token, model) as (_, post, ask, projects):
        idea = await post("/v1/pet/robot-01/ideas", {"summary": "Paper puzzle"})
        args["idea_id"] = idea["id"]
        first = await ask("original", "Save this puzzle.")
        row, = await projects()
        assert first["tool_results"][0]["data"]["created"] is True
        assert row["revision"] == 1
        for key in ("summary", "next_experiment", "last_verified_step", "reconsider_at"):
            assert row[key] == args[key]

    prefix = "second"
    if field != "exact":
        args[field] = args[field] + 3600 if field == "reconsider_at" else marker
    async with _authorized_project_session(tmp_path, token, model) as (_, _, ask, projects):
        reply = await ask(event, "Save this puzzle.")
        assert await projects() == [row]
        result, = reply["tool_results"]
        assert result["data"]["project_id"] == row["id"]
        assert result["data"]["revision"] == 1
        print(field, event, result["data"]["created"], repr(reply["text"]))
        replay = field == "exact" and event == "original"
        assert result["data"]["created"] is replay
        if not replay:
            assert claim not in reply["text"]
