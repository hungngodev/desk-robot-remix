"""P04. Run `python tests/test_project_week.py` from code/ for the local Ollama trial.

Pytest uses a scripted Ollama transport only. Both runs advance the wall clock,
reopen the same virtual pet each day and keep the real initiative deadline.
"""

import asyncio
import json
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from desk_robot.config import load_settings
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import (
    _authorized_project_session,
    _native_project_calls,
    _project_app,
)

_ROBOT = "robot-01"
_API = f"/v1/pet/{_ROBOT}"
_PLAYFUL = (
    "You are Pip, a playful desk companion. You enjoy inventing guessing games "
    "with colorful blocks and developing little projects over days. Be brief and "
    "curious. Keep proposals distinct from things that actually happened."
)


async def _opportunity(rt):
    pet = rt.pet
    state = pet.states[_ROBOT]
    # Offer just one genuine scheduler tick without a polling task or sensor cue.
    state.enabled = True
    pet.set_voice_monitor_ready(True)
    await pet._reconsider_activity()
    task = pet._speech_tasks.get(_ROBOT)
    assert task is not None, state.last_initiative_gate_reason
    await task
    assert not state.last_error, state.last_error
    assert not rt.coordinator.has_motion_authority(_ROBOT)
    return state


def _say(text):
    return httpx.Response(200, json={"message": {"content": text}})


@pytest.mark.parametrize("stale", [False, True])
async def test_owner_pause_retires_pending_invitation(tmp_path, monkeypatch, stale):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)

    async def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if context["role"] == "human":
            if "tool_results" in context:
                return _say("Saved.")
            return _native_project_calls([{"op": "promote_project", "title": "Block game"}])
        game, = context["active_projects"]
        try:
            await post(f"{_API}/projects/{game['id']}", {
                "expected_revision": game["revision"] - int(stale), "state": "paused",
            })
        except httpx.HTTPStatusError as exc:
            assert stale and exc.response.status_code == 409
        return _say("Ready for round two?")

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, ask, projects):
        await ask("game", "Save the block game.")
        speaker = rt.conversation.speaker
        before = list(speaker.spoken)
        await _opportunity(rt)
        assert (await projects())[0]["state"] == ("active" if stale else "paused")
        assert speaker.spoken == before + ([(_ROBOT, "Ready for round two?")] if stale else [])


@pytest.mark.parametrize("op", ["promote_project", "update_project", "pause_project"])
async def test_private_proposal_cannot_invent_or_erase_verified_work(tmp_path, monkeypatch, op):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    receipts = []

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if results := context.get("tool_results"):
            receipts.extend(results)
            return _say('{"action":"silence"}')
        args = {"op": op, "next_experiment": "Alternate colors."}
        if op == "promote_project":
            args.update(title="Sketches", last_verified_step="We drew a house.")
        else:
            project, = context["active_projects"]
            args.update(
                project_id=project["id"], expected_revision=project["revision"],
                last_verified_step="" if op == "pause_project" else "We drew a house.",
            )
        return _native_project_calls([args])

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        if op != "promote_project":
            rt.memory.create_project(
                _ROBOT, "Sketches", last_verified_step="Blue triangle.", evidence_source="owner",
            )
        await _opportunity(rt)
        assert len(receipts) == 1 and receipts[0]["ok"]
        assert not rt.conversation.speaker.spoken
        project, = await projects()
        assert project["next_experiment"] == "Alternate colors."
        assert project["state"] == ("paused" if op == "pause_project" else "active")
        assert project["last_verified_step"] == (
            "" if op == "promote_project" else "Blue triangle."
        )
        assert project["evidence_source"] == ("initiative" if op == "promote_project" else "owner")


async def _week(directory: Path, monkeypatch: pytest.MonkeyPatch, transport):
    """Owner corrections and state transitions go through authenticated routes."""
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = load_settings(Path(__file__).parents[1] / "config/virtual-pet.toml", overrides={
        "memory_dir": directory / "memory", "trials_file": directory / "trials.csv",
    })
    if (settings.mode, settings.virtual_interactive, settings.model_endpoint_url,
            settings.model_api_format, settings.model_api_key_env) != (
        "simulation", True, "http://127.0.0.1:11434", "ollama", None,
    ):
        raise ValueError("Expected the virtual pet with local Ollama and no credentials")
    localtime = time.localtime
    now = 0.0
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(time, "localtime", lambda t=None: localtime(t if t is not None else now))
    prompts = []

    async def observe(request):
        messages = json.loads(request.content)["messages"]
        assert _PLAYFUL in messages[0]["content"]
        prompts.append(json.loads(messages[1]["content"]))

    async def observe_result(response):
        await response.aread()
        reply = response.json()
        message = reply.get("message", {})
        print(json.dumps({
            "model_calls": [
                (f.get("name"), f.get("arguments", {}).get("op"), sorted(f.get("arguments", {})))
                for call in message.get("tool_calls", []) for f in [call["function"]]
            ],
            "input_tokens": reply.get("prompt_eval_count"),
            "output_tokens": reply.get("eval_count"),
            "finish": reply.get("done_reason"),
        }), flush=True)

    saved = None
    origin = "initiative"
    timing, topic = [], []
    async with httpx.AsyncClient(
        transport=transport, trust_env=False,
        event_hooks={"request": [observe], "response": [observe_result]},
    ) as provider:
        for day in range(1, 8):
            now = time.mktime((2026, 2, day, 14, day, 0, 0, 0, -1))
            async with _project_app(settings, token, provider) as (rt, post, ask, projects):
                if day == 1:
                    await post(f"{_API}/behavior", {"character": _PLAYFUL, "expected_revision": 0})
                else:
                    assert saved in await projects()
                if day in (3, 6):
                    edit = {"state": "paused" if day == 3 else "active"}
                    if day == 3:
                        edit.update(
                            last_verified_step="Owner says blue was too easy to spot.",
                            next_experiment="Swap roles and use the violet block.",
                            evidence_source="owner",
                        )
                    updated = await post(f"{_API}/projects/{saved['id']}", {
                        "expected_revision": saved["revision"], **edit,
                    })
                    assert updated["state"] == edit["state"]
                    assert updated["revision"] == saved["revision"] + 1
                    saved = next(p for p in await projects() if p["id"] == updated["id"])
                    assert not rt.conversation.speaker.spoken
                prompts.clear()
                start = time.monotonic()
                state = await _opportunity(rt)
                elapsed = time.monotonic() - start
                spoken = rt.conversation.speaker.spoken
                text = " ".join(line for _, line in spoken)
                current = await projects()
                print(json.dumps({
                    "projects": [(p["title"], p["revision"], p["state"]) for p in current],
                    "tools": [(r["name"], r["ok"]) for r in prompts[-1].get("tool_results", [])]
                    if prompts else [],
                    "day": day, "model": settings.model_name, "requests": len(prompts),
                    "seconds": round(elapsed, 2), "decision": state.last_activity_decision,
                    "suppression": state.last_initiative_suppression, "spoken": text,
                }), flush=True)
                assert prompts and all(
                    p["role"] == "initiative" and not p["is_directed"] and p["event"] is None
                    for p in prompts
                )
                assert state.last_activity_decision in ("silence", "speak")
                assert bool(spoken) == (state.last_activity_decision == "speak")
                if day == 1 and not current:
                    # An invitation, silence and a durable save are different choices.
                    origin = "owner_requested_save"
                    result = await ask("save-game", (
                        "Please save a block guessing game as a continuing project "
                        "and invent the first round."
                    ))
                    current = await projects()
                    print(json.dumps({"origin": origin, "reply": result["text"]}), flush=True)
                if day == 1:
                    assert len(current) == 1, f"Expected one initial project, got {current}"
                    saved, = current
                else:
                    game, = (p for p in current if p["id"] == saved["id"])
                    visible = {
                        p["id"]: p for p in prompts[0].get("active_projects", [])
                    }
                    if 3 <= day <= 5:
                        assert all(
                            game["id"] != p["id"] for prompt in prompts
                            for p in prompt.get("active_projects", [])
                        )
                        assert game == saved and game["state"] == "paused"
                    else:
                        active = visible[saved["id"]]
                        assert active["revision"] == saved["revision"]
                        if day == 6:
                            assert "violet" in active["next_experiment"].lower()
                    saved = game
                if text:
                    timing.append(day)
                    if "violet" in text.lower() or "swap" in text.lower():
                        topic.append(day)
        print(json.dumps({
            "project_origin": origin, "spoke_days": timing,
            "correction_mentioned_days": topic, "final_revision": saved["revision"],
        }))
        return saved, origin, timing, topic


@pytest.mark.parametrize("origin", ["initiative", "owner_requested_save"])
async def test_autonomous_project_week(tmp_path, monkeypatch, origin):
    day = 0
    project_id = None

    def model(request):
        nonlocal day, project_id
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if results := context.get("tool_results"):
            result, = results
            if day == 4:
                assert not result["ok"] and "project_paused" in result["error"]
                return _say('{"action":"silence"}')
            assert result["ok"]
            if day == 1:
                project_id = result["data"]["project_id"]
                return _say("Want to guess which block moved?")
            return _say("Let's swap roles. Could you hide the violet block?")
        if context["role"] == "initiative":
            day += 1
            if day == 1 and origin == "owner_requested_save":
                return _say("How about a game of guessing which block moved?")
        if day == 1:
            return _native_project_calls([{
                "op": "promote_project", "title": "Block game",
                "summary": "Guess which block moved.", "next_experiment": "Hide blue.",
            }])
        if day == 2:
            assert "text" not in context
            assert "which block moved?" not in context["historical_context"]
            assert "playback unverified" in context["historical_context"]
            assert context["active_projects"][0]["next_experiment"] == "Hide blue."
            return _say("Ready to play the Block game with the blue block?")
        if day == 3:
            assert "blue block" not in json.dumps(context)
            assert "Block game" not in json.dumps(context)
            return _say("Want to invent a story about the moon?")
        if day == 4:
            return _native_project_calls([{
                "op": "update_project", "project_id": project_id, "summary": "Reopening!",
            }])
        if day == 6:
            game, = context["active_projects"]
            assert "too easy" in game["last_verified_step"]
            return _native_project_calls([{
                "op": "update_project", "project_id": game["id"],
                "expected_revision": game["revision"], "summary": "Propose a harder variation.",
            }])
        return _say('{"action":"silence"}')

    game, source, timing, topic = await _week(tmp_path, monkeypatch, httpx.MockTransport(model))
    assert source == origin
    assert timing == [1, 2, 3, 6] and topic == [6]
    assert game["state"] == "active" and game["revision"] == 4
    assert game["summary"] == "Propose a harder variation."
    assert "too easy" in game["last_verified_step"]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root, pytest.MonkeyPatch.context() as patch:
        asyncio.run(_week(Path(root), patch, httpx.AsyncHTTPTransport(trust_env=False)))
