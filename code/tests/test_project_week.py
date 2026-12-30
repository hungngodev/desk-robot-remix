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
from desk_robot.speech_adapters import runtime_http_client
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


def _invite(text):
    return httpx.Response(200, json={"message": {"tool_calls": [
        {"function": {"name": "speak", "arguments": {"text": text}}},
    ]}})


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
        return _invite("Ready for round two?")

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


def test_initiative_respects_paused_title_without_merging_distinct_requests(tmp_path):
    from desk_robot.memory import MemoryStore

    store = MemoryStore(tmp_path, [_ROBOT])
    first = store.create_project(_ROBOT, "Block game")
    store.update_project(_ROBOT, first.id, first.revision, state="paused")
    with pytest.raises(RuntimeError, match="project_paused"):
        store.create_project(_ROBOT, "BLOCK game with hints", evidence_source="initiative")
    other = store.create_project(_ROBOT, "Memory game", evidence_source="initiative")
    assert other.id != first.id
    assert store.create_project(_ROBOT, "Block game").id != first.id


def _response_kind(message):
    if message.get("tool_calls"):
        return "native_call"
    text = (message.get("content") or "").strip()
    if not text:
        return "empty"
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return "text"
    if parsed == {"action": "silence"}:
        return "explicit_silence"
    return "structured"


async def _week(
    directory: Path, monkeypatch: pytest.MonkeyPatch, transport, *, owner=True, character=_PLAYFUL,
):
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
    prompts, responses = [], []

    async def observe(request):
        if request.method != "POST":
            return
        messages = json.loads(request.content)["messages"]
        assert character in messages[0]["content"]
        prompts.append(json.loads(messages[1]["content"]))

    async def observe_result(response):
        if response.request.method != "POST":
            return
        if not response.is_success:
            print(json.dumps({"provider_error": response.status_code}), flush=True)
            return
        await response.aread()
        reply = response.json()
        message = reply.get("message", {})
        responses.append(_response_kind(message))
        print(json.dumps({
            "response": responses[-1],
            "model_calls": [
                (f.get("name"), f.get("arguments", {}).get("op"), sorted(f.get("arguments", {})))
                for call in message.get("tool_calls", []) for f in [call["function"]]
            ],
            "input_tokens": reply.get("prompt_eval_count"),
            "output_tokens": reply.get("eval_count"),
            "finish": reply.get("done_reason"),
        }), flush=True)

    previous = {}
    saved = None
    origin = "no_project"
    timing, topic = [], []
    progress, private_work, idle, deferred, empty = [], [], [], [], []
    client = runtime_http_client() if transport is None else httpx.AsyncClient(
        transport=transport, trust_env=False,
    )
    async with client as provider:
        provider.event_hooks["request"].append(observe)
        provider.event_hooks["response"].append(observe_result)
        for day in range(1, 8):
            now = time.mktime((2026, 2, day, 14, day, 0, 0, 0, -1))
            async with _project_app(settings, token, provider) as (rt, post, ask, projects):
                if day == 1:
                    await post(f"{_API}/behavior", {"character": character, "expected_revision": 0})
                else:
                    assert {p["id"]: p for p in await projects()} == previous
                if owner and day in (3, 6):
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
                    previous[saved["id"]] = saved
                    assert not rt.conversation.speaker.spoken
                prompts.clear()
                responses.clear()
                start = time.monotonic()
                state = await _opportunity(rt)
                elapsed = time.monotonic() - start
                spoken = rt.conversation.speaker.spoken
                text = " ".join(line for _, line in spoken)
                current = await projects()
                receipts = prompts[-1].get("tool_results", []) if prompts else []
                writes = {
                    r["data"]["project_id"] for r in receipts
                    if r["name"] == "idea" and r["ok"]
                    and (r["data"].get("updated") or r["data"].get("created"))
                }
                for p in current:
                    if saved is not None and p["id"] != saved["id"]:
                        continue
                    old = previous.get(p["id"])
                    if p["id"] not in writes:
                        continue
                    if old is None:
                        assert p["evidence_source"] == "initiative"
                        origin = "initiative"
                    elif p["revision"] > old["revision"] and any(
                        p[field].strip() and p[field].strip() != old[field].strip()
                        for field in ("summary", "next_experiment")
                    ):
                        progress.append(day)
                if not text and writes and state.last_activity_decision == "silence":
                    private_work.append(day)
                if state.last_activity_decision == "silence" and not receipts:
                    kind = responses[-1]
                    expected = {
                        "explicit_silence": "model_chose_silence",
                        "empty": "empty_model_response",
                    }.get(kind, "private_draft")
                    assert state.last_initiative_suppression == expected
                    if kind == "empty":
                        empty.append(day)
                    elif kind == "explicit_silence":
                        idle.append(day)
                print(json.dumps({
                    "projects": [(p["title"], p["revision"], p["state"]) for p in current],
                    "tools": [(r["name"], r["ok"]) for r in receipts],
                    "project_results": [r["project_result"] for r in receipts
                                        if "project_result" in r],
                    "proposals": [p["next_experiment"] for p in current if p["id"] in writes],
                    "day": day, "model": settings.model_name, "requests": len(prompts),
                    "seconds": round(elapsed, 2), "decision": state.last_activity_decision,
                    "suppression": state.last_initiative_suppression,
                }), flush=True)
                assert prompts and all(
                    p["role"] == "initiative" and not p["is_directed"] and p["event"] is None
                    for p in prompts
                )
                if state.last_activity_decision == "defer":
                    deferred.append((day, state.last_initiative_suppression))
                else:
                    assert state.last_activity_decision in ("silence", "speak")
                assert bool(spoken) == (state.last_activity_decision == "speak")
                if text:
                    timing.append(day)
                    if "violet" in text.lower() or "swap" in text.lower():
                        topic.append(day)
                previous = {p["id"]: p for p in current}
                if not owner:
                    continue
                if day == 1 and not current:
                    # An invitation, silence and a durable save are different choices.
                    origin = "owner_requested_save"
                    result = await ask("save-game", (
                        "Please save a block guessing game as a continuing project "
                        "and invent the first round."
                    ))
                    current = await projects()
                    assert result["text"]
                    previous = {p["id"]: p for p in current}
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
                    assert game["last_verified_step"] == saved["last_verified_step"]
                    saved = game
        async with _project_app(settings, token, provider) as (_, _, _, projects):
            assert {p["id"]: p for p in await projects()} == previous
        print(json.dumps({
            "project_origin": origin, "spoke_days": timing,
            "proposal_changed_days": progress, "private_work_days": private_work,
            "silent_without_tools_days": idle, "empty_days": empty, "deferred": deferred,
            "correction_mentioned_days": topic, "reopened_projects": len(previous),
        }))
        if transport is not None:
            assert not deferred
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
            if day in (4, 5):
                assert not result["ok"] and "project_paused" in result["error"]
                return _say('{"action":"silence"}')
            assert result["ok"]
            if day == 1:
                project_id = result["data"]["project_id"]
                respond = _invite if context["role"] == "initiative" else _say
                return respond("Want to guess which block moved?")
            return _invite("Let's swap roles. Could you hide the violet block?")
        if context["role"] == "initiative":
            day += 1
            if day == 1 and origin == "owner_requested_save":
                return _invite("How about a game of guessing which block moved?")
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
            return _invite("Ready to play the Block game with the blue block?")
        if day == 3:
            assert "blue block" not in json.dumps(context)
            assert "Block game" not in json.dumps(context)
            return _invite("Want to invent a story about the moon?")
        if day == 4:
            return _native_project_calls([{
                "op": "update_project", "project_id": project_id, "summary": "Reopening!",
            }])
        if day == 5:
            return _native_project_calls([{
                "op": "promote_project", "title": "Colorful BLOCK  game",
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


@pytest.mark.parametrize("case", ["paused", "invalid", "existing", "corrected"])
async def test_private_save_needs_its_own_receipt(tmp_path, monkeypatch, case):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    title = "Block game"
    outcomes = []

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][1]["content"])
        receipts = context.get("tool_results", [])
        if not receipts:
            op = "save" if case in ("invalid", "corrected") else "promote_project"
            return _native_project_calls([{"op": op, "title": title, "summary": "Try red."}])
        outcomes.append(receipts[-1]["project_result"])
        if case == "corrected" and len(receipts) == 1:
            return httpx.Response(200, json={"message": {"tool_calls": [{
                "id": "retry", "function": {
                    "name": "idea", "arguments": {"op": "promote_project", "title": title},
                },
            }]}})
        return _invite("Saved. Let's play!")

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        if case in ("paused", "existing"):
            game = rt.memory.create_project(_ROBOT, title, "Try blue.")
            if case == "paused":
                rt.memory.update_project(_ROBOT, game.id, game.revision, state="paused")
        before = await projects()
        state = await _opportunity(rt)
        if case == "corrected":
            assert outcomes == ["project_invalid_arguments", "project_created"]
            assert len(await projects()) == 1
            assert state.last_activity_decision == "speak"
        else:
            expected = {
                "paused": "project_paused", "invalid": "project_invalid_arguments",
                "existing": "project_existing",
            }[case]
            assert outcomes == [expected]
            assert state.last_initiative_suppression == expected
            assert await projects() == before
            assert not rt.conversation.speaker.spoken


async def test_no_owner_week_separates_private_work_and_speech(tmp_path, monkeypatch, capsys):
    day = 0

    def model(request):
        nonlocal day
        body = json.loads(request.content)
        context = json.loads(body["messages"][1]["content"])
        assert context["role"] == "initiative" and "text" not in context
        if receipts := context.get("tool_results"):
            if day == 5:
                assert receipts[0]["ok"] and not receipts[0]["data"]["created"]
            return _say('{"action":"silence"}')
        day += 1
        if day == 1:
            return _say("Considering a new game privately.")
        if day == 2:
            return _native_project_calls([{
                "op": "promote_project", "title": "Patterns", "next_experiment": "Hide blue.",
            }])
        if day == 3:
            game, = context["active_projects"]
            return _native_project_calls([{
                "op": "update_project", "project_id": game["id"],
                "expected_revision": game["revision"], "next_experiment": "Alternate colors.",
            }])
        if day == 4:
            assert "speak" in {f["function"]["name"] for f in body["tools"]}
            return _invite("Want to try a pattern puzzle?")
        if day == 5:
            return _native_project_calls([{"op": "promote_project", "title": "PATTERNS"}])
        if day == 6:
            return _say("   ")
        return _say('{"action":"silence"}')

    _, origin, timing, _ = await _week(
        tmp_path, monkeypatch, httpx.MockTransport(model), owner=False,
    )
    assert origin == "initiative" and timing == [4]
    report = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert report["reopened_projects"] == 1
    assert report["proposal_changed_days"] == [3]
    assert report["private_work_days"] == [2, 3]
    assert report["silent_without_tools_days"] == [7]
    assert report["empty_days"] == [6]


@pytest.mark.parametrize("ending", ["speech", "json_speech", "draft", "incomplete"])
async def test_private_work_stays_private_after_two_tool_rounds(tmp_path, monkeypatch, ending):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    rounds = []

    def model(request):
        payload = json.loads(request.content)
        rounds.append({t["function"]["name"] for t in payload.get("tools", [])})
        if len(rounds) == 1:
            return httpx.Response(200, json={"message": {"tool_calls": [
                {"function": {"name": "recall", "arguments": {"op": "search", "query": "puzzle"}}},
            ]}})
        if len(rounds) == 2:
            return _native_project_calls([{"op": "promote_project", "title": "Puzzle"}])
        if ending == "speech":
            return _invite("Try a puzzle?")
        if ending == "draft":
            return _say("Private notes.")
        action = "tool" if ending == "incomplete" else "speak"
        return _say(json.dumps({"action": action, "text": "Private notes."}))

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        state = await _opportunity(rt)
        if ending != "speech":
            assert state.last_initiative_suppression == "private_draft"
            assert state.activity_silences == 0
            assert "Private notes" not in str(rt.memory.list_outcomes(_ROBOT))
        expected = [(_ROBOT, "Try a puzzle?")] if ending == "speech" else []
        assert rt.conversation.speaker.spoken == expected
        assert len(await projects()) == 1
        assert len(rounds) == 3 and rounds[-1] == {"speak"}


if __name__ == "__main__":
    for owner in (False, True):
        with tempfile.TemporaryDirectory() as root, pytest.MonkeyPatch.context() as patch:
            asyncio.run(_week(Path(root), patch, None, owner=owner))
