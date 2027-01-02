"""P04. Run `python tests/test_project_week.py` from code/ for the local Ollama trial.
Add --mujoco for two independent characters returning on day 15 and an owner control.

Pytest uses a scripted Ollama transport only. Both runs advance the wall clock,
reopen the same virtual pet each day and keep the real initiative deadline.
"""

import argparse
import asyncio
import hashlib
import json
import re
import shutil
import tempfile
import time
import wave
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest
from desk_robot.brain_arbiter import visual_search_label
from desk_robot.config import load_settings
from desk_robot.json_strict import unique_json_pairs
from desk_robot.object_detector import select_unique_detection
from desk_robot.proactive_brain import ActiveToolRegistry, validate_tool_arguments
from desk_robot.simulator import LocalVirtualSpeaker
from desk_robot.speech_adapters import (
    ModelDecisionError,
    OllamaChat,
    explicit_silence,
    runtime_http_client,
)
from desk_robot.virtual_desk import _parse_label, desk_label_names
from PIL import Image
from test_phase7_virtual_sessions import _make_settings, _set_env_tokens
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


@pytest.mark.parametrize("args", [
    {}, {"text": ""}, {"text": "  "}, None, {"text": "a" * 401},
    {"text": "Private draft", "extra": True},
])
async def test_bad_invitation_defers_without_poisoning_next_turn(tmp_path, monkeypatch, args):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    offers = []

    def model(request):
        tools = json.loads(request.content)["tools"]
        speak, = (t["function"] for t in tools if t["function"]["name"] == "speak")
        offers.append(speak["parameters"]["properties"]["text"])
        if len(offers) == 2:
            return _invite("Try a puzzle?")
        return httpx.Response(200, json={"message": {
            "content": "Private draft", "tool_calls": [
                {"function": {"name": "speak", "arguments": args}},
            ],
        }})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, _):
        state = await _opportunity(rt)
        assert state.last_activity_decision == "defer"
        assert state.last_initiative_suppression == "invalid_speech_response"
        assert state.activity_silences == 0
        assert not rt.conversation.speaker.spoken
        assert offers[0]["minLength"] == 1 and offers[0]["maxLength"] == 400
        assert offers[0]["pattern"] == r"\S"
        assert "Private draft" not in str(rt.memory.list_outcomes(_ROBOT))
        state = await _opportunity(rt)
        assert len(offers) == 2
        assert state.last_activity_decision == "speak"
        assert state.last_initiative_suppression is None
        assert rt.conversation.speaker.spoken == [(_ROBOT, "Try a puzzle?")]


@pytest.mark.parametrize("content,reason", [
    ("", "empty_model_response"),
    ("   ", "empty_model_response"),
    ("{}", "invalid_speech_response"),
    ('{"action":"tool","tool_calls":[]}', "invalid_speech_response"),
    ('{"action":"speak","text":""}', "invalid_speech_response"),
    ('{"action":"silence","text":"Draft"}', "invalid_speech_response"),
    ('{"action":"silence","tool_calls":[{"name":"look"}]}', "invalid_speech_response"),
    ('{"action":"tool","text":"Draft","tool_calls":[]}', "invalid_speech_response"),
    ('{"action":"silence"}', "model_chose_silence"),
    ('{"action":"silence","text":"","tool_calls":[]}', "model_chose_silence"),
])
async def test_local_openai_idle_silence_requires_a_choice(tmp_path, monkeypatch, content, reason):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.model_api_format = "openai"

    def model(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as client,
        _project_app(settings, token, client) as (rt, _, _, projects),
    ):
        state = await _opportunity(rt)
        assert state.last_initiative_suppression == reason
        assert state.activity_silences == int(reason == "model_chose_silence")
        assert not rt.conversation.speaker.spoken and not await projects()


@pytest.mark.parametrize("content", [
    '{"action":"silence","text":"Unfinished"}',
    '{"action":"silence","tool_calls":[{"name":"look"}]}',
    '{"action":"silence","text":"","extra":true}',
    '{"action":"speak","action":"silence"}',
])
async def test_ollama_drafts_do_not_count_as_voluntary_silence(tmp_path, monkeypatch, content):
    token, _ = _set_env_tokens(monkeypatch)
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(lambda _: _say(content))) as client,
        _project_app(_make_settings(tmp_path), token, client) as (rt, _, _, projects),
    ):
        state = await _opportunity(rt)
        assert state.last_initiative_suppression == "private_draft"
        assert _response_kind({"content": content}) != "explicit_silence"
        assert not rt.conversation.speaker.spoken and not await projects()


async def test_busy_model_defers_without_expiring_a_fresh_activity(tmp_path, monkeypatch):
    from desk_robot.vision_admission import VisionCallAdmission

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    calls = []

    def model(request):
        calls.append(request.url.path)
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, _):
        admission = rt.pet._vision_admission = VisionCallAdmission()
        release = asyncio.Event()
        pending = admission.start(release.wait)
        try:
            await _opportunity(rt)
            status = rt.pet.status(_ROBOT)
            assert status["last_activity_decision"] == "defer"
            assert status["last_initiative_suppression"] == "model_busy"
            assert status["activity_silences"] == 0 and not calls
        finally:
            release.set()
            await pending
        state = await _opportunity(rt)
        assert state.activity_silences == 1 and len(calls) == 1


@pytest.mark.parametrize("choice", ["invite", "silent", "refocus"])
async def test_focus_allows_a_fresh_choice_and_retires_a_stale_one(tmp_path, monkeypatch, choice):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    offers = []

    async def model(request):
        offers.append(_activity_prompt(request)["deep_focus"])
        if choice == "silent":
            return _say('{"action":"silence"}')
        if choice == "refocus":
            await post(f"{_API}/deep-focus", {"active": False})
            await post(f"{_API}/deep-focus", {"active": True})
        return _invite("Try a puzzle?")

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        await post(f"{_API}/deep-focus", {"active": True})
        state = await _opportunity(rt)
        assert offers == [True]
        assert state.activity_silences == int(choice == "silent")
        assert rt.conversation.speaker.spoken == (
            [(_ROBOT, "Try a puzzle?")] if choice == "invite" else []
        )
        if choice == "refocus":
            assert state.last_initiative_suppression == "model_context_superseded"


@pytest.mark.parametrize("work", [False, True])
@pytest.mark.parametrize("response", ["quiet", "extra", "missing", "mixed", "speak"])
async def test_private_finish_preserves_prior_work_and_only_counts_idle_silence(
    tmp_path, monkeypatch, work, response,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    save = _native_project_calls([{"op": "promote_project", "title": "Puzzle"}])
    calls = 0

    def model(request):
        nonlocal calls
        calls += 1
        tools = json.loads(request.content)["tools"]
        names = {t["function"]["name"] for t in tools}
        assert {"speak", "stay_silent"} <= names
        if work and calls == 1:
            return save
        quiet = {"name": "stay_silent", "arguments": {}}
        replies = [{"function": quiet}]
        if response == "extra":
            quiet["arguments"] = {"text": "Private thought"}
        elif response == "missing":
            del quiet["arguments"]
        elif response == "mixed":
            replies = save.json()["message"]["tool_calls"] + replies
        elif response == "speak":
            replies += _invite("Play?").json()["message"]["tool_calls"]
        return httpx.Response(200, json={"message": {"tool_calls": replies}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        state = await _opportunity(rt)
        valid = response == "quiet"
        assert calls == 1 + int(work)
        silent = "tool_only" if work else "silence"
        assert state.last_activity_decision == (silent if valid else "defer")
        assert state.last_initiative_suppression == (
            "model_chose_silence" if valid else "invalid_speech_response"
        )
        assert state.activity_silences == int(valid and not work)
        assert not rt.conversation.speaker.spoken
        assert len(await projects()) == int(work)


@pytest.mark.parametrize(("finish", "reason"), [
    ({"action": "silence"}, "model_chose_silence"),
    ({"action": "speak", "text": "Fancy a puzzle?"}, None),
    ({"action": "speak", "text": "I can see the red key."}, "unverified_visual_claim"),
])
async def test_private_project_finish_uses_the_write_receipt(tmp_path, monkeypatch, finish, reason):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    requests = []

    def model(request):
        requests.append(json.loads(request.content)["tools"])
        return _native_project_calls([{
            "op": "promote_project", "title": "Puzzle", "on_success": finish,
        }])

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        state = await _opportunity(rt)
        assert len(requests) == 1
        idea, = [t["function"] for t in requests[0] if t["function"]["name"] == "idea"]
        assert "on_success" in idea["parameters"]["properties"]
        assert [p["title"] for p in await projects()] == ["Puzzle"]
        assert state.last_initiative_suppression == reason
        assert not state.activity_silences
        assert rt.conversation.speaker.spoken == ([] if reason else [(_ROBOT, "Fancy a puzzle?")])


@pytest.mark.parametrize("case", ["temporary", "updated", "stale", "existing", "mixed"])
async def test_private_finish_belongs_only_to_one_fresh_save(tmp_path, monkeypatch, case):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    requests = []

    def model(request):
        context = _activity_prompt(request)
        requests.append(context)
        if context.get("tool_results"):
            return _say('{"action":"silence"}')
        game, = context["active_projects"]
        change = {"op": "update_project", "project_id": game["id"],
                  "expected_revision": game["revision"] - int(case == "stale"),
                  "next_experiment": "Sort shapes."}
        if case == "temporary":
            change = {"op": "save", "summary": "A possible puzzle"}
        if case == "existing":
            change = {"op": "promote_project", "title": game["title"]}
        change["on_success"] = {"action": "speak", "text": "Puzzle time?"}
        calls = [change]
        if case == "mixed":
            calls.append({"op": "promote_project", "title": "Another"})
        return _native_project_calls(calls)

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        rt.memory.create_project(_ROBOT, "Puzzle")
        await _opportunity(rt)
        game, = await projects()
        assert game["revision"] == 1 + int(case == "updated")
        saved = case == "updated"
        assert rt.conversation.speaker.spoken == ([(_ROBOT, "Puzzle time?")] if saved else [])
        assert len(requests) == (2 if case in ("stale", "existing") else 1)


@pytest.mark.parametrize("expired", [False, True])
async def test_timed_silence_allows_private_reflection(tmp_path, monkeypatch, expired):
    from types import SimpleNamespace

    import desk_robot.conversation as conversation

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    now = time.time()
    monkeypatch.setattr(conversation, "time", SimpleNamespace(
        time=lambda: now, monotonic=time.monotonic,
    ))
    roles = []

    def model(request):
        roles.append(_activity_prompt(request)["role"])
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, _):
        state = rt.pet.states[_ROBOT]
        state.enabled = True
        rt.pet.set_voice_monitor_ready(True)
        reply = await ask("quiet-request", "Please be quiet for five minutes")
        assert reply["action"] == "silence" and not roles
        assert rt.conversation.timed_quiet_active(_ROBOT) and not state.quiet
        if expired:
            now += 301
        assert rt.conversation.timed_quiet_active(_ROBOT) is not expired
        await rt.pet._reconsider_activity()
        if task := rt.pet._speech_tasks.get(_ROBOT):
            await task
        assert not rt.conversation.speaker.spoken
        assert not rt.coordinator.has_motion_authority(_ROBOT)
        assert roles == ["initiative"], (
            state.last_activity_decision, state.last_initiative_gate_reason,
        )


@pytest.mark.parametrize("stale", [False, True])
async def test_owner_pause_during_new_project_synthesis(tmp_path, monkeypatch, stale):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    invitation = "Fancy a puzzle?"
    handoffs = []
    started, release = asyncio.Event(), asyncio.Event()
    wav = BytesIO()
    with wave.open(wav, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(bytes(320))

    def model(request):
        return _native_project_calls([{
            "op": "promote_project", "title": "Puzzle",
            "on_success": {"action": "speak", "text": invitation},
        }])

    async def synth(request):
        assert json.loads(request.content)["input"] == invitation
        started.set()
        await release.wait()
        return httpx.Response(200, content=wav.getvalue())

    def submit(rid, key):
        clip = speaker.take_audio(rid, key, "mac")
        if clip is not None:
            handoffs.append(clip)
            assert speaker.finish_playback(rid, key, "mac", True)

    async with (
        _authorized_project_session(tmp_path, token, model) as (rt, post, _, projects),
        httpx.AsyncClient(transport=httpx.MockTransport(synth), trust_env=False) as client,
    ):
        speaker = LocalVirtualSpeaker(rt.settings, client)
        speaker.output = Mock(submit=submit)
        rt.conversation.speaker = speaker
        task = asyncio.create_task(_opportunity(rt))
        try:
            await asyncio.wait_for(started.wait(), 3)
            game, = await projects()
            assert game["state"] == "active" and game["revision"] == 1
            try:
                await post(f"{_API}/projects/{game['id']}", {
                    "expected_revision": game["revision"] + int(stale), "state": "paused",
                })
            except httpx.HTTPStatusError as exc:
                assert stale and exc.response.status_code == 409
            else:
                assert not stale
        finally:
            release.set()
            await task
        game, = await projects()
        assert (game["state"], game["revision"]) == (("active", 1) if stale else ("paused", 2))
        assert handoffs == ([wav.getvalue()] if stale else [])
        assert speaker.last_playback_confirmed_for(_ROBOT) is stale


@pytest.mark.parametrize("cause", ["human", "expired", "missing_receipt"])
async def test_saved_work_never_licenses_a_retired_reply(tmp_path, monkeypatch, cause):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)

    def model(request):
        if _activity_prompt(request).get("tool_results"):
            return _say('{"action":"silence"}')
        return _native_project_calls([{
            "op": "promote_project", "title": "Puzzle",
            "on_success": {"action": "speak", "text": "Fancy a puzzle?"},
        }])

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        execute = ActiveToolRegistry.execute_batch

        async def retire_after_write(*args, **kwargs):
            results = await execute(*args, **kwargs)
            assert results[0].project_result == "project_created"
            if cause == "human":
                rt.pet.turn_states[_ROBOT].on_human_speech_onset()
            elif cause == "expired":
                monkeypatch.setattr(
                    type(rt.pet), "_observation_age_s", staticmethod(lambda *a, **kw: 1000),
                )
            else:
                return ()
            return results

        monkeypatch.setattr(ActiveToolRegistry, "execute_batch", retire_after_write)
        await _opportunity(rt)
        assert [p["title"] for p in await projects()] == ["Puzzle"]
        assert not rt.conversation.speaker.spoken


@pytest.mark.parametrize("finish", [
    {"action": "silence", "text": "Leak"}, {"action": "speak", "text": " "},
    {"action": "speak", "text": "a" * 401}, {"action": "tool"}, None,
])
async def test_malformed_private_project_finish_has_no_effect(tmp_path, monkeypatch, finish):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)

    def model(request):
        return _native_project_calls([{
            "op": "promote_project", "title": "Bad save", "on_success": finish,
        }])

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        state = await _opportunity(rt)
        assert state.last_initiative_suppression == "invalid_speech_response"
        assert not rt.conversation.speaker.spoken and not await projects()


async def test_invitation_cannot_be_combined_with_project_writes(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)

    def model(request):
        calls = _native_project_calls([
            {"op": "promote_project", "title": f"Guess {i}"} for i in range(4)
        ]).json()["message"]["tool_calls"]
        calls.extend(_invite("Try a puzzle?").json()["message"]["tool_calls"])
        return httpx.Response(200, json={"message": {"tool_calls": calls}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        state = rt.pet.states[_ROBOT]
        state.last_error = "Optional sensor offline"
        state.enabled = True
        rt.pet.set_voice_monitor_ready(True)
        await rt.pet._reconsider_activity()
        await rt.pet._speech_tasks[_ROBOT]
        assert state.last_initiative_suppression == "invalid_speech_response"
        assert state.last_error == "Optional sensor offline"
        assert not rt.conversation.speaker.spoken and not await projects()


@pytest.mark.parametrize(("invitation", "reason"), [
    ("I can see the red key.", "unverified_visual_claim"),
    ("The key is 18 cm away.", "unverified_distance_claim"),
    ("My battery is low.", "unverified_or_contradictory_battery_claim"),
    ("I grabbed the key.", "unverified_physical_action_claim"),
    ("I see what you mean. Want to play again?", None),
])
async def test_idle_status_identifies_the_unsupported_claim(
    tmp_path, monkeypatch, invitation, reason,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)

    def model(request):
        return _invite(invitation)

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, _):
        await _opportunity(rt)
        status = rt.pet.status(_ROBOT)
        assert status["last_initiative_suppression"] == reason
        assert status["last_activity_decision"] == ("defer" if reason else "speak")
        assert status["activity_silences"] == 0
        assert rt.conversation.speaker.spoken == ([] if reason else [(_ROBOT, invitation)])


@pytest.mark.parametrize("same_game", [True, False])
async def test_sound_respects_owner_project_pause(tmp_path, monkeypatch, same_game):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    roles = []

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][1]["content"])
        roles.append(context["role"])
        if len(roles) > 1:
            return _say('{"action":"silence"}')
        return _native_project_calls([{
            "op": "promote_project",
            "title": "BLOCK  game" if same_game else "Paper folding",
            "summary": "Continue the block game." if same_game else "Fold paper.",
        }])

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        game = rt.memory.create_project(_ROBOT, "Block game", evidence_source="initiative")
        await post(f"{_API}/projects/{game.id}", {
            "state": "paused", "expected_revision": game.revision,
        })
        rt.pet.states[_ROBOT].enabled = True
        rt.pet.set_voice_monitor_ready(True)
        event = await post(f"{_API}/sound-event", {
            "kind": "whistle", "description": "A nearby whistle.",
        })
        assert event["admitted"]
        await rt.pet._speech_tasks[_ROBOT]
        assert roles and set(roles) == {"observation"}

    async with _authorized_project_session(tmp_path, token, model) as (_, _, _, projects):
        rows = await projects()
        original, = [p for p in rows if p["id"] == game.id]
        assert (original["state"], original["revision"]) == ("paused", game.revision + 1)
        others = [(p["title"], p["state"]) for p in rows if p["id"] != game.id]
        assert others == ([] if same_game else [("Paper folding", "active")])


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


@pytest.mark.parametrize("api", ["ollama", "openai"])
async def test_only_directed_human_can_offer_verified_step(tmp_path, api):
    settings = _make_settings(tmp_path)
    settings.model_api_format = api
    offers = []

    def model(request):
        tools = json.loads(request.content)["tools"]
        idea = next(t["function"] for t in tools if t["function"]["name"] == "idea")
        offers.append("last_verified_step" in idea["parameters"]["properties"])
        silence = '{"action":"silence"}'
        if api == "ollama":
            return _say(silence)
        return httpx.Response(200, json={"choices": [{"message": {"content": silence}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
        chat = OllamaChat(settings, client)
        for role, directed in (("initiative", False), ("human", False), ("human", True)):
            await chat.decide({"role": role, "is_directed": directed}, tools=["idea"])
    assert offers == [False, False, True]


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


async def _set_scene(post, scene="default", hide=()):
    path = f"/ui/api/pet/{_ROBOT}/desk/action"
    await post(path, {"action": "reset", "scene": scene})
    for name in hide:
        await post(path, {"action": "set_occluded", "name": name, "occluded": True})


def _look_call():
    return {"id": "desk_view", "function": {
        "name": "look", "arguments": {"view": "virtual_desk", "focus": "keys"},
    }}


def _offers_project_update(request):
    for tool in request.get("tools", []):
        spec = tool["function"]
        if spec["name"] == "idea":
            props = spec["parameters"]["properties"]
            return "update_project" in props["op"]["enum"] and "project_id" in props
    return False


def _activity_prompt(request):
    messages = json.loads(request.content)["messages"]
    context = json.loads(messages[1]["content"])
    for request_msg, response in zip(messages[2::2], messages[3::2], strict=True):
        call, = request_msg["tool_calls"]
        assert (request_msg["role"], response["role"]) == ("assistant", "tool")
        assert call["function"]["name"] == response["tool_name"] == "look"
        result = json.loads(response["content"])
        assert call["id"] == response["tool_call_id"] == result["call_id"]
        result["target"] = call["function"]["arguments"].get("focus")
        earlier = context.setdefault("tool_results", [])
        assert not any(r["call_id"] == result["call_id"] for r in earlier)
        earlier.append({
            "name": "look", "ok": True, "call_id": result["call_id"], "data": result,
        })
    return context


@pytest.mark.parametrize("change", [
    {"received_at": 1}, {"source_epoch": 2}, {"target": "blue key"}, {"scene_labels": []},
])
async def test_only_fresh_comparable_looks_accumulate_misses(tmp_path, change):
    data = {
        "source": "virtual_desk", "captured": True, "received_at": 1, "source_epoch": 1,
        "target": "red key", "detected": False, "visible_matches": [], "scene_labels": ["tape"],
    }
    rows = [
        {"name": "look", "ok": True, "call_id": key, "data": view}
        for key, view in (("a", data), ("b", {**data, "received_at": 2, **change}))
    ]

    def model(request):
        first, second = _activity_prompt(request)["tool_results"]
        assert (first["call_id"], second["call_id"]) == ("a", "b")
        assert "consecutive_misses" not in second["data"]
        return _say('{"action":"silence"}')

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
        chat = OllamaChat(_make_settings(tmp_path), client)
        await chat.decide(
            {"role": "initiative", "is_directed": False, "event": None, "tool_results": rows},
            tools=["look", "idea"],
        )


def _record_view(game, call_id):
    return {
        "op": "update_project", "project_id": game["id"],
        "look_call_id": call_id,
    }


@pytest.mark.parametrize(("scene", "hide", "focus", "claim", "outcome"), [
    ("red_tape_blue_keys", (), "keys", "I can see the blue key.", "speak"),
    ("red_tape_blue_keys", (), "keys", "I see the blue key. Want to play?", "speak"),
    ("red_tape_blue_keys", (), "keys", "Want to play? I see the blue key!", "speak"),
    ("red_tape_blue_keys", (), "keys", "I see the blue key. I see a red key?", "reject"),
    ("red_tape_blue_keys", (), "keys", "I see the blue key. A red key is visible?", "reject"),
    ("red_tape_blue_keys", (), "keys", "I see the blue key. The key is by a mug.", "reject"),
    ("red_tape_blue_keys", (), "keys", "I see the blue key. Want to play?", "retired"),
    ("default", ("blue keys",), "keys", "I see a red key on the virtual desk!", "speak"),
    ("red_tape_blue_keys", (), "keys", "I can see the red key.", "reject"),
    ("red_tape_blue_keys", (), "keys", "I see the blue key and a mug.", "reject"),
    ("red_tape_blue_keys", (), "keys", "I see the blue key on your desk.", "reject"),
    ("red_tape_blue_keys", ("blue keys",), "keys", "I can see the blue key.", "reject"),
    ("default", (), "keys", "I see a red key.", "reject"),
    ("default", (), "blue cubes", "The yellow candies are behind a book.", "reject"),
    ("default", (), "blue cubes", "I see a blue cube.", "speak"),
    ("default", (), "blue cubes", "The blue cube is visible.", "speak"),
    ("default", (), "blue cubes", "I see a red cube.", "reject"),
    ("default", (), "blue cubes", "I see blue cubes.", "reject"),
    ("default", (), "blue cubes", "I see my blue cube.", "reject"),
    ("default", (), "blue cubes", "I see the blue cube behind a book.", "reject"),
    ("red_tape_blue_keys", (), "keys", "I can see the blue key.", "retired"),
    ("red_tape_blue_keys", (), "keys", "I can see the blue key.", "consent_changed"),
    ("red_tape_blue_keys", (), "keys", "I can see a blue key by the lamp.", "reject"),
])
async def test_idle_look_supports_only_its_observed_object(
    tmp_path, monkeypatch, scene, hide, focus, claim, outcome,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = load_settings(Path(__file__).parents[1] / "config/virtual-pet.toml", overrides={
        "voice_vision_tools_enabled": outcome == "consent_changed",
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
    })

    def model(request):
        context = _activity_prompt(request)
        if results := context.get("tool_results"):
            assert results[-1]["ok"] and results[-1]["data"]["captured"]
            if outcome == "retired":
                rt.virtual_media.retire_desk_view(_ROBOT)
            if outcome == "consent_changed":
                before = settings.camera_consent_generation
                settings.voice_vision_tools_enabled = False
                assert settings.camera_consent_generation > before
            return _invite(claim)
        call = _look_call()
        call["function"]["arguments"]["focus"] = focus
        return httpx.Response(200, json={"message": {"tool_calls": [call]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider:
        async with _project_app(settings, token, provider) as (rt, post, _, _):
            await _set_scene(post, scene, hide)
            state = await _opportunity(rt)
            if outcome == "reject":
                assert state.last_initiative_suppression == "unverified_visual_claim"
            expected = [(_ROBOT, claim)] if outcome == "speak" else []
            assert rt.conversation.speaker.spoken == expected


@pytest.mark.parametrize("owner", [False, True])
@pytest.mark.parametrize(("batches", "claim", "supported"), [
    ([["look", "idea"]], "I see a blue key.", True),
    ([["idea", "look"]], "I found a blue key on the virtual desk.", True),
    ([["look"], ["idea"]], "I see a blue key.", True),
    ([["idea"], ["look"]], "I see a blue key.", True),
    ([["look", "look"]], "I see a blue key.", False),
    ([["look"], ["look"]], "I see a blue key.", False),
    ([["survey"], ["look"]], "I see a blue key.", True),
    ([["survey"], ["look"]], "I see a red key.", False),
    ([["survey", "look"]], "I see a blue key.", False),
    ([["look"], ["survey"]], "I see a blue key.", False),
    ([["idea", "look"]], "I see a red key.", False),
    ([["look", "idea"]], "The blue key is by the laptop.", False),
    ([["look"], ["idea"]], "I found a red key on the virtual desk.", False),
    ([["idea"], ["look"]], "I found the blue key by the lamp.", False),
    ([["look", "idea"]], "The game is on hold.", True),
    ([["look", "idea"]], "The blue key is on the virtual desk.", True),
    ([["look"]], "I see a blue key, but I can't tell where it is.", True),
    ([["look"]], "A blue block is visible.", False),
    ([["look"]], "A blue block is on the virtual desk.", False),
    ([["look"]], "The red mug is visible.", False),
    ([["look"]], "I see a blue block.", False),
    ([["look"]], "A blue key is visible.", True),
    ([["look"]], "Is a blue block visible?", True),
    ([["look"]], "My next idea is on hold.", True),
    ([["look"]], "The game is on the calendar.", True),
    ([["look"]], "The weather is on my mind.", True),
    ([["look"]], "The cube is under the lamp.", False),
    ([["look"]], "The block is beside the mug.", False),
    ([["look"]], "The red tape is visible.", False),
    ([["look"]], "I wonder if a blue block is visible.", True),
])
async def test_desk_claims_are_independent_of_tool_batching(
    tmp_path, monkeypatch, owner, batches, claim, supported,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    pending = iter(batches)
    expected = ["look" if name == "survey" else name for batch in batches for name in batch]
    settings = load_settings(Path(__file__).parents[1] / "config/virtual-pet.toml", overrides={
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
    })

    def model(request):
        message = json.loads(request.content)["messages"][-1]
        if message["role"] == "tool":
            assert message["tool_name"] == "look"
            prior = ["look"]
            if not owner:
                rows = _activity_prompt(request)["tool_results"]
                assert "blue key" in rows[0]["data"]["visible_matches"]
                prior = [r["name"] for r in rows]
            elif batches[0] == ["survey"]:
                assert "blue key" in message["content"] and "red tape" in message["content"]
            else:
                assert message["content"].startswith("blue key.")
        else:
            rows = json.loads(message["content"]).get("tool_results", [])
            prior = [r["name"] for r in rows if r["ok"]]
        if batch := next(pending, None):
            calls = []
            for name in batch:
                if name == "idea":
                    fn = {"name": "idea", "arguments": {"op": "save", "summary": "Try a game."}}
                else:
                    fn = _look_call()["function"]
                    if name == "survey":
                        del fn["arguments"]["focus"]
                        if owner:
                            fn["arguments"]["question"] = "What is in view?"
                calls.append({"id": f"call_{len(prior) + len(calls)}", "function": fn})
            return httpx.Response(200, json={"message": {"tool_calls": calls}})
        # The executor groups reads before writes within a batch.
        assert sorted(prior) == sorted(expected)
        return _say(json.dumps({"action": "speak", "text": claim})) if owner else _invite(claim)

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider:
        async with _project_app(settings, token, provider) as (rt, post, ask, _):
            await _set_scene(post, "red_tape_blue_keys")
            head = rt.coordinator.heads[_ROBOT]
            snapshot = head.snapshot

            async def delayed_capture():
                await asyncio.sleep(0)
                return await snapshot()

            capture = AsyncMock(wraps=delayed_capture)
            monkeypatch.setattr(head, "snapshot", capture)
            if owner:
                reply = await ask("check-view", "What do you see on the virtual desk?")
                assert (reply["text"] == claim) is supported
                assert rt.conversation.speaker.spoken == [(_ROBOT, reply["text"])]
            else:
                await _opportunity(rt)
                assert rt.conversation.speaker.spoken == ([(_ROBOT, claim)] if supported else [])
            assert capture.await_count == sum(bool({"look", "survey"} & set(b)) for b in batches)


@pytest.mark.parametrize("backend", ["desk", "mujoco"])
@pytest.mark.parametrize(("scene", "hide", "expected"), [
    ("default", ("blue keys",), "red key"),
    ("red_tape_blue_keys", (), "blue key"),
    ("default", (), None),
    ("red_tape_blue_keys", ("blue keys",), None),
])
async def test_game_uses_only_a_unique_past_sighting_after_restart(
    tmp_path, monkeypatch, backend, scene, hide, expected,
):
    if backend == "mujoco":
        pytest.importorskip("mujoco")
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = load_settings(Path(__file__).parents[1] / "config/virtual-pet.toml", overrides={
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
        "virtual_world": backend,
    })
    receipts = []
    prediction = {"op": "promote_project", "title": "Guessing game",
                  "next_experiment": "I predict the next key I see will be red."}

    def model(request):
        context = _activity_prompt(request)
        if results := context.get("tool_results"):
            result = results[-1]
            receipts.append(result)
            if result["name"] == "look":
                game, = context["active_projects"]
                update = _record_view(game, result["call_id"])
                offered = result["data"].get("optional_idea_arguments_to_record_this_observation")
                assert offered == (update if expected else None)
                if result["data"].get("visible_matches") == ["blue key"]:
                    update["next_experiment"] = "Compare blue with the earlier guess."
                return _native_project_calls([update])
            return _say('{"action":"silence"}')
        if day == 1:
            return _native_project_calls([prediction])
        if day == 2:
            assert scene == "default" or scene not in str(context)
            return httpx.Response(200, json={"message": {"tool_calls": [_look_call()]}})
        game, = context["active_projects"]
        past = game.get("observation")
        assert game["next_experiment"] == (
            "Compare blue with the earlier guess." if past and past["label"] == "blue key"
            else prediction["next_experiment"]
        )
        if not past:
            return _say('{"action":"silence"}')
        assert past["source"] == "virtual_desk" and past["historical_not_current"]
        return _invite("I guessed right!" if past["label"] == "red key" else "Why blue?")

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as client:
        for day in (1, 2, 3):
            async with _project_app(settings, token, client) as (rt, post, _, projects):
                if day == 2:
                    await _set_scene(post, scene, hide)
                await _opportunity(rt)
                game, = await projects()
                assert not rt.coordinator.has_motion_authority(_ROBOT)
                if day == 1:
                    first = game
                elif day == 2:
                    assert [r["name"] for r in receipts] == ["idea", "look", "idea"]
                    assert receipts[-1]["ok"] == bool(expected)
                    assert game["id"] == first["id"]
                    assert game["source_event_id"] == first["source_event_id"]
                    assert game["last_verified_step"] == ""
                    assert game["revision"] == first["revision"] + bool(expected)
                    assert game["observed_label"] == expected
                else:
                    words = {"red key": "I guessed right!", "blue key": "Why blue?"}
                    assert rt.conversation.speaker.spoken == (
                        [(_ROBOT, words[expected])] if expected else []
                    )


@pytest.mark.parametrize("question", [None, "What can you see right now?"])
@pytest.mark.parametrize("visible", [(), ("blue keys",), ("blue keys", "red keys")])
async def test_unspecified_look_surveys_pixels_before_choosing_a_subject(
    tmp_path, monkeypatch, visible, question,
):
    token, _ = _set_env_tokens(monkeypatch)
    seen = []

    def model(request):
        context = _activity_prompt(request)
        if results := context.get("tool_results"):
            data = results[-1]["data"]
            seen.append(sorted(data["visible_matches"]))
            assert not data.get("target")
            offer = data.get("optional_idea_arguments_to_record_this_observation")
            assert bool(offer) == (len(visible) == 1)
            return _say('{"action":"silence"}')
        call = _look_call()
        del call["function"]["arguments"]["focus"]
        if question:
            call["function"]["arguments"]["question"] = question
        return httpx.Response(200, json={"message": {"tool_calls": [call]}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        rt.memory.create_project(_ROBOT, "Desk discoveries")
        names = ("red keys", "blue keys", "red tape", "wrapped candy", "blue block")
        await _set_scene(post, hide=[name for name in names if name not in visible])
        await _opportunity(rt)
        assert seen == [[name.removesuffix("s") for name in visible]]
        assert not rt.conversation.speaker.spoken


@pytest.mark.parametrize("stale", [False, True])
async def test_expression_then_look_can_inform_one_project_edit(tmp_path, monkeypatch, stale):
    token, _ = _set_env_tokens(monkeypatch)
    offers = []

    def model(request):
        tools = {t["function"]["name"] for t in json.loads(request.content)["tools"]}
        offers.append(tools)
        if len(offers) == 1:
            call = {"function": {"name": "express", "arguments": {"mood": "thinking"}}}
        elif len(offers) == 2:
            call = _look_call()
            call["function"]["arguments"]["focus"] = "red key"
        elif len(offers) == 3:
            if "idea" not in tools:
                return _say('{"action":"silence"}')
            context = _activity_prompt(request)
            project, = context["active_projects"]
            assert json.loads(request.content)["messages"][-1]["role"] == "tool"
            expression, look = context["tool_results"]
            assert expression["data"]["mood"] == "thinking"
            assert "style" not in expression["data"]
            assert look["data"]["visible_matches"] == ["red key"]
            assert not {"received_at", "boxes", "bytes", "width"} & look["data"].keys()
            if stale:
                rt.memory.update_project(_ROBOT, project["id"], project["revision"],
                                         next_experiment="Owner correction")
            return _native_project_calls([{
                "op": "update_project", "project_id": project["id"],
                "look_call_id": look["call_id"], "next_experiment": "Compare with yesterday",
            }])
        else:
            return _say('{"action":"silence"}')
        return httpx.Response(200, json={"message": {"tool_calls": [call]}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        rt.memory.create_project(_ROBOT, "Find changes")
        await _opportunity(rt)
        game, = await projects()
        assert "idea" in offers[2] and len(offers) == 4
        assert offers[-1] == {"speak", "stay_silent"}
        assert game["revision"] == 2
        expected = "Owner correction" if stale else "Compare with yesterday"
        assert game["next_experiment"] == expected
        assert game["observed_label"] == (None if stale else "red key")
        assert not rt.conversation.speaker.spoken


@pytest.mark.parametrize("visible", [True, False])
async def test_final_private_decision_keeps_evidence_and_effects(tmp_path, monkeypatch, visible):
    token, _ = _set_env_tokens(monkeypatch)
    decisions = []

    def model(request):
        payload = json.loads(request.content)
        choices = {t["function"]["name"] for t in payload["tools"]}
        if not decisions:
            call = _look_call()
            call["function"]["arguments"]["focus"] = "red key"
        elif len(decisions) == 1:
            call = {"function": {"name": "express", "arguments": {"mood": "happy"}}}
        else:
            assert choices == {"speak", "stay_silent"}
            decisions.append(_activity_prompt(request))
            return _say('{"action":"silence"}')
        decisions.append(_activity_prompt(request))
        return httpx.Response(200, json={"message": {"tool_calls": [call]}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        await _set_scene(post, hide=[] if visible else ["red keys"])
        state = await _opportunity(rt)
        assert state.last_initiative_suppression == "model_chose_silence"
        assert not rt.conversation.speaker.spoken
    final = decisions[-1]
    look, expression = final["tool_results"]
    assert look["ok"] and look["data"]["target"] == "red key"
    assert look["data"]["source"] == "virtual_desk"
    assert look["data"]["visible_matches"] == (["red key"] if visible else [])
    if not visible:
        assert "blue key" in look["data"]["scene_labels"]
    assert expression["ok"] and expression["data"]["mood"] == "happy"
    assert "available_inspect_targets" not in final
    assert not {"boxes", "bytes", "received_at", "height", "width"} & look["data"].keys()


@pytest.mark.parametrize("initial_motion_ready", [False, True])
async def test_private_turn_offers_only_usable_tools_each_round(
    tmp_path, monkeypatch, initial_motion_ready,
):
    token, _ = _set_env_tokens(monkeypatch)
    offers = []

    def model(request):
        offers.append({tool["function"]["name"] for tool in json.loads(request.content)["tools"]})
        if len(offers) == 1:
            return httpx.Response(200, json={"message": {"tool_calls": [_look_call()]}})
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, _):
        with patch("desk_robot.pet_brain.approach_motion_ready",
                   side_effect=lambda *a, **kw: initial_motion_ready and not offers):
            await _opportunity(rt)
        before, after = offers
        assert "remind" not in before | after
        assert ("approach" in before) == initial_motion_ready
        assert "approach" not in after
        assert {"look", "recall", "idea", "express", "stay_silent", "speak"} <= before & after
        await ask("directed", "Which reminders are active?")
        assert "remind" in offers[2]


@pytest.mark.parametrize("alternate_camera", [False, True])
async def test_empty_survey_uses_one_exposure_and_keeps_other_evidence_available(
    tmp_path, monkeypatch, alternate_camera,
):
    token, _ = _set_env_tokens(monkeypatch)
    replies = []
    prefixes = []

    def model(request):
        body = json.loads(request.content)
        prefixes.append((body["messages"][0], body["tools"]))
        tools = {t["function"]["name"] for t in body["tools"]}
        rows = _activity_prompt(request).get("tool_results", [])
        if not rows:
            assert "look" in tools
            call = _look_call()
            call["function"]["arguments"].pop("focus")
            return httpx.Response(200, json={"message": {"tool_calls": [call]}})
        view = rows[-1]["data"]
        replies.append((tools, view))
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        if alternate_camera:
            rt.virtual_media.set_camera_enabled(_ROBOT, True)
            rt.virtual_media.set_source(_ROBOT, "webcam")
        await _set_scene(post, hide=list(rt.world_for(_ROBOT).objects))
        head = rt.coordinator.heads[_ROBOT]
        with patch.object(head, "snapshot", wraps=head.snapshot) as capture:
            await _opportunity(rt)
            assert capture.await_count == 1
        tools, view = replies.pop()
        policy, tools_before = prefixes[0]
        assert prefixes[1] == (policy, tools_before[:len(tools)])
        assert view["visible_matches"] == []
        assert "block" in view["surveyed_shapes"]
        assert ("look" in tools) == alternate_camera
        assert {"recall", "idea", "speak", "stay_silent"} <= tools
        await _set_scene(post, "red_tape_blue_keys")
        await _opportunity(rt)
        tools, view = replies.pop()
        assert "look" in tools and "blue key" in view["visible_matches"]


@pytest.mark.parametrize("choice", ["red key", "blue key", "keys", "missing", None, "duplicate"])
@pytest.mark.parametrize("new", [True, False])
async def test_project_selects_one_observed_subject_from_a_survey(
    tmp_path, monkeypatch, choice, new,
):
    token, _ = _set_env_tokens(monkeypatch)
    received = []

    def model(request):
        context = _activity_prompt(request)
        rows = context.get("tool_results", [])
        if not rows:
            call = _look_call()
            del call["function"]["arguments"]["focus"]
            return httpx.Response(200, json={"message": {"tool_calls": [call]}})
        if rows[-1]["name"] == "idea":
            received.append(rows[-1]["ok"])
            return _say('{"action":"silence"}')
        survey, = rows
        assert set(survey["data"]["visible_matches"]) == {"red key", "blue key"}
        selectable = set(survey["data"]["selectable_labels"])
        assert selectable == ({"blue key"} if choice == "duplicate" else {"red key", "blue key"})
        if new:
            args = {"op": "promote_project", "title": "Colors", "look_call_id": survey["call_id"]}
        else:
            args = _record_view(context["active_projects"][0], survey["call_id"])
        if choice:
            args["observed_label"] = "red key" if choice == "duplicate" else choice
        return _native_project_calls([args])

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, projects):
        if not new:
            rt.memory.create_project(_ROBOT, "Colors")
        await _set_scene(post, hide=("red tape", "wrapped candy", "blue block"))
        if choice == "duplicate":
            vision = rt.coordinator.vision
            hits = await vision.survey(await rt.coordinator.heads[_ROBOT].snapshot())
            red = next(hit for hit in hits if hit.observed_label == "red key")
            monkeypatch.setattr(vision, "survey", AsyncMock(return_value=[*hits, red]))
        before = await projects()
        await _opportunity(rt)
        after = await projects()
        if choice in {"red key", "blue key"}:
            project, = after
            assert received == [True] and project["observed_label"] == choice
            assert project["revision"] == (1 if new else 2)
            assert project["last_verified_step"] == ""
        else:
            assert after == before
            assert received == [False]
        assert not rt.conversation.speaker.spoken


@pytest.mark.parametrize("case", ["focused", "parallel", "ambiguous", "empty"])
async def test_project_survey_then_focus_preserves_only_the_latest_offer(
    tmp_path, monkeypatch, case,
):
    token, _ = _set_env_tokens(monkeypatch)
    seen = []

    def model(request):
        context = _activity_prompt(request)
        rows = context.get("tool_results", [])
        if not rows:
            survey = _look_call()
            survey["id"] = "survey"
            del survey["function"]["arguments"]["focus"]
            calls = [survey, _look_call()] if case == "parallel" else [survey]
            return httpx.Response(200, json={"message": {"tool_calls": calls}})
        if len(rows) == 1:
            return httpx.Response(200, json={"message": {"tool_calls": [_look_call()]}})
        if len(rows) == 2:
            assert [r["call_id"] for r in rows] == ["survey", "desk_view"]
            if case != "parallel":
                assert len(json.loads(request.content)["messages"]) == 6
            assert "optional_idea_arguments_to_record_this_observation" not in rows[0]["data"]
            offer = rows[-1]["data"].get("optional_idea_arguments_to_record_this_observation")
            seen.append(offer)
            if case == "focused":
                assert offer == _record_view(context["active_projects"][0], "desk_view")
                return _native_project_calls([offer])
            assert not offer and "record_for_project" not in rows[-1]
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, projects):
        rt.memory.create_project(_ROBOT, "Desk discoveries")
        hidden = {"ambiguous": (), "empty": ("red keys", "blue keys")}.get(case, ("blue keys",))
        await _set_scene(post, hide=hidden)
        before, = await projects()
        await _opportunity(rt)
        after, = await projects()
        assert len(seen) == 1
        if case == "focused":
            assert after["observed_label"] == "red key"
            assert after["revision"] == before["revision"] + 1
        else:
            assert after == before


@pytest.mark.parametrize("first", ["question", "unsupported", "repeat", "miss", "miss_twice"])
async def test_idle_investigation_can_start_a_project_after_two_reads(
    tmp_path, monkeypatch, first,
):
    token, _ = _set_env_tokens(monkeypatch)
    tools = []

    def model(request):
        tools.append({t["function"]["name"] for t in json.loads(request.content)["tools"]})
        rows = _activity_prompt(request).get("tool_results", [])
        if len(tools) == 1:
            args = {"question": "What is here?"} if first == "question" else {"focus": "desk"}
            if first in {"miss", "miss_twice"}:
                args = {"focus": "red key"}
        elif len(tools) == 2:
            messages = json.loads(request.content)["messages"]
            assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool"]
            assert messages[-2]["tool_calls"][0]["id"] == messages[-1]["tool_call_id"] == "read1"
            view = rows[-1]["data"]
            assert "boxes" not in view and "received_at" not in view
            if first == "question":
                assert sorted(view["visible_matches"]) == ["blue key", "red tape"]
            else:
                if first in {"miss", "miss_twice"}:
                    assert view["detected"] is False and "reason" not in view
                else:
                    assert view["reason"] == "unsupported_label" and "detected" not in view
                assert not view["visible_matches"]
                assert sorted(view["scene_labels"]) == ["blue key", "red tape"]
            target = {"repeat": "desk", "miss_twice": "red key"}.get(first, "blue key")
            args = {"focus": target}
        elif len(tools) == 3:
            assert "idea" in tools[-1] and "stay_silent" in tools[-1]
            if first == "repeat":
                assert rows[-1]["advisory"] and "look" not in tools[-1]
            elif first == "miss_twice":
                assert rows[-1]["data"]["consecutive_misses"] == 2
                assert rows[-1]["data"]["scene_labels"] == rows[0]["data"]["scene_labels"]
                assert "look" in tools[-1]
            else:
                assert "consecutive_misses" not in rows[-1]["data"]
                assert rows[-1]["data"]["visible_matches"] == ["blue key"]
            return _native_project_calls([{"op": "promote_project", "title": "Desk puzzle"}])
        else:
            assert rows[-1]["data"]["created"] is True
            return _say('{"action":"silence"}')
        call = _look_call()
        call["id"] = f"read{len(tools)}"
        call["function"]["arguments"] = {"view": "virtual_desk", **args}
        return httpx.Response(200, json={"message": {"tool_calls": [call]}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, projects):
        await _set_scene(post, "red_tape_blue_keys")
        await _opportunity(rt)
        project, = await projects()
        assert project["evidence_source"] == "initiative" and not project["observed_label"]
        assert len(tools) == 4 and tools[-1] == {"speak", "stay_silent"}
        assert not rt.conversation.speaker.spoken


@pytest.mark.parametrize("case", [
    "fresh", "mismatch", "retired", "ambiguous", "existing", "same_batch",
])
async def test_new_project_can_keep_only_its_verified_origin(tmp_path, monkeypatch, case):
    token, _ = _set_env_tokens(monkeypatch)
    receipts = []
    settings = load_settings(Path("config/virtual-pet.toml"), overrides={
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
    })

    def create(ref):
        return _native_project_calls([{
            "op": "promote_project", "title": "Object study", "look_call_id": ref,
            "next_experiment": "See what changes.",
        }])

    def model(request):
        rows = _activity_prompt(request).get("tool_results", [])
        if not rows:
            calls = [_look_call()]
            if case == "same_batch":
                calls.extend(create("desk_view").json()["message"]["tool_calls"])
            return httpx.Response(200, json={"message": {"tool_calls": calls}})
        if rows[-1]["name"] == "look":
            return create("another-view" if case == "mismatch" else rows[-1]["call_id"])
        receipts.extend(rows)
        return _say('{"action":"silence"}')

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as client:
        async with _project_app(settings, token, client) as (rt, post, _, projects):
            if case == "existing":
                rt.memory.create_project(_ROBOT, "Object study", source_event_id="original")
            if case == "retired":
                save = rt.memory.create_project

                def revoke(*args, **kwargs):
                    rt.virtual_media.retire_desk_view(_ROBOT)
                    return save(*args, **kwargs)

                monkeypatch.setattr(rt.memory, "create_project", revoke)
            await _set_scene(post, hide=() if case == "ambiguous" else ("blue keys",))
            before = await projects()
            await _opportunity(rt)
            after = await projects()
            if case != "fresh":
                assert after == before
                assert not any(r.get("data", {}).get("observation_recorded") for r in receipts)
                return
            project, = after
            assert project["observed_label"] == "red key"
            assert project["revision"] == 1 and project["evidence_source"] == "initiative"
            assert project["observation_event_id"] == project["source_event_id"]
            assert project["observation_source"] == "virtual_desk"
            event = project["source_event_id"]
            assert event and receipts[-1]["project_result"] == "project_created"
            assert receipts[-1]["data"]["observation_recorded"] is True
            trace = _observation_trace({}, receipts, {}, after)
            assert trace["stored_observations"] == [["Object study", "red key", True]]
            assert not trace["confirmed_rechecks"]
        async with _project_app(settings, token, client) as (rt, post, _, projects):
            assert await projects() == after
            await post(f"{_API}/forget", {"event_ids": [event]})
            assert await projects() == []


@pytest.mark.parametrize("project_count, rounds", [(2, 2), (1, 1)])
async def test_project_offer_requires_one_project_and_an_available_write(
    tmp_path, monkeypatch, project_count, rounds,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = load_settings(Path(__file__).parents[1] / "config/virtual-pet.toml", overrides={
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
    })
    seen = []

    def model(request):
        context = _activity_prompt(request)
        if rows := context.get("tool_results"):
            assert "record_for_project" not in rows[0]
            assert "optional_idea_arguments_to_record_this_observation" not in rows[0]["data"]
            seen.append(rows[0]["data"]["visible_matches"])
            return _say('{"action":"silence"}')
        assert len(context["active_projects"]) == project_count
        return httpx.Response(200, json={"message": {"tool_calls": [_look_call()]}})

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(settings, token, provider) as (rt, post, _, projects),
    ):
        for title in ("Guessing game", "Treasure hunt")[:project_count]:
            rt.memory.create_project(_ROBOT, title)
        before = await projects()
        await _set_scene(post, hide=("blue keys",))
        run = rt.pet.run_brain_turn

        async def bounded(*args, **kwargs):
            return await run(*args, **kwargs, max_tool_rounds=rounds)

        monkeypatch.setattr(rt.pet, "run_brain_turn", bounded)
        await _opportunity(rt)
        assert seen == [["red key"]] and await projects() == before


@pytest.mark.parametrize("change", [
    "wrong_id", "same_batch", "correction", "pause", "forget", "view", "before_commit",
])
async def test_observation_never_crosses_a_changed_project_or_view(tmp_path, monkeypatch, change):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = load_settings(Path(__file__).parents[1] / "config/virtual-pet.toml", overrides={
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
    })
    attempts = []

    async def model(request):
        ctx = _activity_prompt(request)
        if not (results := ctx.get("tool_results")):
            game, = ctx["active_projects"]
            batch = [_look_call()]
            if change == "same_batch":
                batch.append({"id": "write", "function": {
                    "name": "idea", "arguments": _record_view(game, "desk_view"),
                }})
            return httpx.Response(200, json={"message": {"tool_calls": batch}})
        if results[-1]["name"] == "idea":
            attempts.append(results[-1]["project_result"])
            return _say('{"action":"silence"}')
        game, = ctx["active_projects"]
        assert results[-1]["data"]["visible_matches"] == ["red key"]
        if change == "view":
            rt.virtual_media.retire_desk_view(_ROBOT)
        elif change == "forget":
            await post(f"{_API}/forget", {"event_ids": ["game-source"]})
        elif change in ("pause", "correction"):
            edit = {"state": "paused"} if change == "pause" else {"last_verified_step": "Green"}
            await post(f"{_API}/projects/{game['id']}", {
                "expected_revision": game["revision"], **edit,
            })
        call_id = "unrelated" if change == "wrong_id" else results[-1]["call_id"]
        return _native_project_calls([{
            **_record_view(game, call_id), "next_experiment": "A rejected idea",
        }])

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as client,
        _project_app(settings, token, client) as (rt, post, _, projects),
    ):
        rt.memory.create_project(_ROBOT, "Guessing game", source_event_id="game-source")
        await _set_scene(post, hide=("blue keys",))
        if change == "before_commit":
            update = rt.memory.update_project

            def revoke(*args, **kwargs):
                attempts.append("retired_at_write")
                rt.virtual_media.retire_desk_view(_ROBOT)
                return update(*args, **kwargs)

            monkeypatch.setattr(rt.memory, "update_project", revoke)
        await _opportunity(rt)
        assert not rt.conversation.speaker.spoken
        if change == "forget":
            assert not await projects()
            return
        game, = await projects()
        assert game["observed_label"] is None
        assert game["next_experiment"] == ""
        assert game["revision"] == (2 if change in ("pause", "correction") else 1)
        assert game["state"] == ("paused" if change == "pause" else "active")
        assert game["last_verified_step"] == ("Green" if change == "correction" else "")
        if change in ("wrong_id", "same_batch"):
            assert attempts == ["project_observation_unavailable"]
        if change == "before_commit":
            assert attempts[0] == "retired_at_write"


@pytest.mark.parametrize(("directed", "op", "revision"), [
    (False, "update_project", None),
    (True, "update_project", None),
    (False, "update_project", 3),
    (True, "pause_project", None),
    (True, "retire_project", 3),
    (True, "reply", None),
    (False, "reply", None),
])
async def test_pending_project_edit_cannot_restore_forgotten_view(
    tmp_path, monkeypatch, directed, op, revision,
):
    token, _ = _set_env_tokens(monkeypatch)
    receipts = []

    async def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if results := ctx.get("tool_results"):
            receipts.extend(results)
            return _say('{"action":"silence"}')
        game, = ctx["active_projects"]
        assert game["revision"] == 2 and game["observation"]["label"] == "blue key"
        await post(f"{_API}/forget", {"event_ids": ["old-view"]})
        if op == "reply":
            return (_say if directed else _invite)("Try the blue key again?")
        edit = {"op": op, "project_id": game["id"], "summary": "Try the blue key"}
        if revision is not None:
            edit["expected_revision"] = revision
        return _native_project_calls([edit])

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, ask, _):
        game = rt.memory.create_project(_ROBOT, "Key game", "Original", source_event_id="game")
        rt.memory.update_project(
            _ROBOT, game.id, game.revision, source_event_id="old-view",
            desk_observation=lambda: ("blue key", 100.0),
        )
        if directed:
            reply = await ask("revise", "Change our key game.")
            assert not reply["text"]
        else:
            await _opportunity(rt)
        assert not rt.conversation.speaker.spoken

    async with _authorized_project_session(tmp_path, token, model) as (_, _, _, projects):
        kept, = await projects()
        assert kept["revision"] == 3 and kept["state"] == "active"
        assert kept["summary"] == "Original" and kept["observed_label"] is None
        assert not receipts


@pytest.mark.parametrize("elapsed,ttl", [(900, None), (86460, 172800)])
async def test_resume_saved_thought_and_advance_from_its_receipts(
    tmp_path, monkeypatch, elapsed, ttl,
):
    token, _ = _set_env_tokens(monkeypatch)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    thought = "Try a different clue for each desk puzzle. " * 4 + "Start with the violet key."
    contexts = []

    def model(request):
        body = json.loads(request.content)
        ctx = json.loads(body["messages"][-1]["content"])
        tools = {t["function"]["name"]: t["function"] for t in body["tools"]}
        if idea_tool := tools.get("idea"):
            props = idea_tool["parameters"]["properties"]
            operations = set(props["op"]["enum"])
            assert {"save", "promote_project"} <= operations and "idea_id" in props
            edits = {"update_project", "pause_project", "retire_project"}
            assert "last_verified_step" not in props
            assert {"look_call_id", "next_experiment"} <= props.keys()
            if ctx.get("active_projects"):
                assert _offers_project_update(body)
                assert edits <= operations
                assert "project_id" in props and "expected_revision" not in props
            elif ctx.get("ideas"):
                assert not _offers_project_update(body)
                assert not edits & operations
                assert not {"project_id", "expected_revision"} & props.keys()
                assert "update_project" not in body["messages"][0]["content"]
                assert "update_project" not in idea_tool["description"]
            else:
                assert edits <= operations
        contexts.append(ctx)
        if len(contexts) == 1:
            offer = {"op": "save", "summary": thought}
            if ttl:
                offer["ttl_s"] = ttl
            return _native_project_calls([offer])
        if len(contexts) == 3:
            idea, = ctx["ideas"]
            return _native_project_calls([{
                "op": "promote_project", "idea_id": idea["id"], "title": "Desk puzzle",
                "summary": idea["summary"], "next_experiment": "Compare colors.",
            }])
        if len(contexts) == 4:
            game, = ctx["active_projects"]
            return _native_project_calls([{
                "op": "update_project", "project_id": game["id"],
                "expected_revision": game["revision"], "next_experiment": "Compare shapes.",
            }], prefix="advance")
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        await _opportunity(rt)
        assert not await projects()
        original, = rt.memory.list_active_ideas(_ROBOT)
    now += elapsed
    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        await _opportunity(rt)
        assert contexts[2]["ideas"][0]["summary"] == thought
        assert not rt.conversation.speaker.spoken
    async with _authorized_project_session(tmp_path, token, model) as (_, _, _, projects):
        game, = await projects()
        assert game["origin_idea_id"] == original.id and game["revision"] == 2
        assert game["next_experiment"] == "Compare shapes." and not game["last_verified_step"]


@pytest.mark.parametrize("forget", ["thought", "unrelated"])
async def test_forget_during_idea_turn_retires_only_the_relevant_reply(
    tmp_path, monkeypatch, forget,
):
    token, _ = _set_env_tokens(monkeypatch)

    async def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        thought, = ctx["ideas"]
        assert thought["summary"] == "Scarlet puzzle"
        await post(f"{_API}/forget", {"event_ids": [forget]})
        return _invite("Another round of the scarlet puzzle?")

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        rt.memory.save_idea(_ROBOT, "Scarlet puzzle", source_event_id="thought")
        await _opportunity(rt)
        assert bool(rt.conversation.speaker.spoken) == (forget == "unrelated")
        assert bool(rt.memory.list_active_ideas(_ROBOT)) == (forget == "unrelated")


@pytest.mark.parametrize("directed", [False, True])
@pytest.mark.parametrize("effect", ["speak", "promote"])
async def test_forget_plain_project_while_considering_it(tmp_path, monkeypatch, directed, effect):
    token, _ = _set_env_tokens(monkeypatch)

    async def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        game, = ctx["active_projects"]
        assert game["summary"] == "Scarlet episode" and "observation" not in game
        await post(f"{_API}/forget", {"event_ids": ["game"]})
        if effect == "promote":
            return _native_project_calls([{"op": "promote_project", "title": game["summary"]}])
        return (_say if directed else _invite)("Another round of Scarlet episode?")

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, ask, _):
        rt.memory.create_project(_ROBOT, "Quiz", "Scarlet episode", source_event_id="game")
        if directed:
            assert not (await ask("revisit", "Another round?"))["text"]
        else:
            await _opportunity(rt)
        assert not rt.conversation.speaker.spoken

    async with _authorized_project_session(tmp_path, token, model) as (_, _, _, projects):
        assert not await projects()


@pytest.mark.parametrize("kind", ["ideas", "active_projects"])
@pytest.mark.parametrize("change", ["game", "unrelated", "revoke", "regrant"])
async def test_retry_retires_only_the_project_context_used(tmp_path, monkeypatch, kind, change):
    token, _ = _set_env_tokens(monkeypatch)
    calls = []

    def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        item, = ctx[kind]
        calls.append(item["id"])
        return _say(item["summary"])

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, ask, _):
        rt.pet.settings.voice_memory_tools_enabled = True
        if kind == "ideas":
            item = rt.memory.save_idea(_ROBOT, "Scarlet episode", source_event_id="game")
        else:
            item = rt.memory.create_project(
                _ROBOT, "Quiz", "Scarlet episode", source_event_id="game",
            )
        first = await ask("revisit", "Another round?")
        assert first["text"] == "Scarlet episode"
        if change in ("game", "unrelated"):
            await post(f"{_API}/forget", {"event_ids": [change]})
        else:
            rt.pet.settings.voice_memory_tools_enabled = False
            if change == "regrant":
                rt.pet.settings.voice_memory_tools_enabled = True
        replay = await ask("revisit", "Another round?")
        assert replay["text"] == (first["text"] if change == "unrelated" else "")
        assert calls == [item.id]
        assert len(rt.conversation.speaker.spoken) == 1


async def test_joined_idea_reply_rechecks_consent_on_resumption(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    joined = asyncio.Event()
    model_started = asyncio.Event()
    shield = asyncio.shield

    async def model(request):
        future = rt.pet._turn_replies[_ROBOT].pending["again"].future

        def join(task):
            if task is future:
                joined.set()
            return shield(task)

        def revoke(_):
            rt.pet.settings.voice_memory_tools_enabled = False

        future.add_done_callback(revoke)
        monkeypatch.setattr(asyncio, "shield", join)
        model_started.set()
        await asyncio.wait_for(joined.wait(), 2)
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        return _say(ctx["ideas"][0]["summary"])

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, _):
        rt.pet.settings.voice_memory_tools_enabled = True
        rt.memory.save_idea(_ROBOT, "Scarlet episode", source_event_id="game")
        owner = asyncio.create_task(ask("again", "Another round?"))
        await asyncio.wait_for(model_started.wait(), 2)
        original, retry = await asyncio.gather(owner, ask("again", "Another round?"))
        assert original["text"] == "Scarlet episode"
        assert not retry["text"] and len(rt.conversation.speaker.spoken) == 1


@pytest.mark.parametrize("directed", [False, True])
@pytest.mark.parametrize("observed", [False, True])
async def test_unrelated_forget_keeps_current_project_turn(
    tmp_path, monkeypatch, directed, observed,
):
    token, _ = _set_env_tokens(monkeypatch)
    invitation = "Fancy another round?"

    async def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        assert ctx["active_projects"][0]["id"] == game.id
        await post(f"{_API}/forget", {"event_ids": ["unrelated"]})
        return (_say if directed else _invite)(invitation)

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, ask, _):
        game = rt.memory.create_project(_ROBOT, "Quiz", "Original", source_event_id="game")
        if observed:
            rt.memory.update_project(
                _ROBOT, game.id, game.revision, source_event_id="look",
                desk_observation=lambda: ("blue key", 100.0),
            )
        if directed:
            assert (await ask("round", "Another round?"))["text"] == invitation
        else:
            await _opportunity(rt)
        assert rt.conversation.speaker.spoken == [(_ROBOT, invitation)]


async def test_owner_correction_does_not_replay_observation_reply(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)

    def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        return _say(ctx["active_projects"][0]["summary"])

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, ask, _):
        game = rt.memory.create_project(_ROBOT, "Quiz", "Original", source_event_id="game")
        seen = rt.memory.update_project(
            _ROBOT, game.id, game.revision, source_event_id="look", summary="Blue again",
            desk_observation=lambda: ("blue key", 100.0),
        )
        first = await ask("round", "Another round?")
        assert first["text"] == "Blue again"
        await post(f"{_API}/projects/{game.id}", {
            "expected_revision": seen.revision, "last_verified_step": "Red",
        })
        assert not (await ask("round", "Another round?"))["text"]
        assert (await ask("new", "Another round?"))["text"] == "Original"


@pytest.mark.parametrize("case", [
    "visible-late-corrected", "hidden-late-corrected",
    "hidden-reshown-corrected",
    "hidden-explicit", "hidden-explicit-corrected", "hidden-guessed-corrected",
    "visible", "hidden", "visible-corrected", "hidden-corrected", "visible-quiet",
])
async def test_rediscovered_project_keeps_owner_revision(tmp_path, monkeypatch, capsys, case):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    rounds = []
    attempts = []
    edits = []
    previews = []
    late = case.endswith("-late-corrected")
    reshow = case == "hidden-reshown-corrected"
    title = "Moon puzzle"
    corrected = case.endswith("-corrected")
    hidden = case.startswith("hidden")
    emitted = []
    supplied = {"hidden-explicit": 1, "hidden-explicit-corrected": 1,
                "hidden-guessed-corrected": 2}.get(case)

    def model(request):
        ctx = _activity_prompt(request)
        rows = ctx.get("tool_results", [])
        rounds.append([r.get("project_result") for r in rows])
        if not rows:
            shown = {p["id"] for p in ctx["active_projects"]}
            assert (game.id in shown) == (not hidden)
            return _native_project_calls([{"op": "promote_project", "title": title}])
        if len(rows) == 1:
            prior = rows[0]["data"]
            assert prior["revision"] == 1 and not prior["created"]
            shown = {p["id"]: p["revision"] for p in ctx["active_projects"]}
            assert prior["project_id"] == game.id
            if supplied is not None:
                assert game.id not in shown and "Keep green." not in request.content.decode()
            previews.append(shown.get(game.id))
            if reshow:
                current = next(p for p in ctx["active_projects"] if p["id"] == game.id)
                assert (current["revision"], current["summary"]) == (2, "Keep green.")
                return _native_project_calls([{
                    "op": "update_project", "project_id": game.id,
                    "next_experiment": "Compare green shapes.",
                }], prefix="revise")
            if shown.get(prior["project_id"], 1) > 1:
                return _say('{"action":"silence"}')
            edit = {
                "op": "update_project", "project_id": prior["project_id"], "summary": "Try blue.",
            }
            if supplied is not None:
                # Only the r1 receipt is visible. Guessing r2 is not seeing r2.
                edit["expected_revision"] = supplied
                emitted.append((edit["project_id"], edit["expected_revision"]))
            if case == "visible-quiet":
                edit["on_success"] = {"action": "silence"}
            return _native_project_calls([edit], prefix="revise")
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        game = rt.memory.create_project(_ROBOT, title, "Try red.")
        if hidden:
            for i in range(5):
                rt.memory.create_project(_ROBOT, f"Sketch {i}", reconsider_at=1, now=1)
        execute = ActiveToolRegistry.execute_batch

        async def correct():
            await post(f"{_API}/projects/{game.id}", {
                "expected_revision": 1, "summary": "Keep green.",
                **({"reconsider_at": 1} if reshow else {}),
            })

        async def after_lookup(registry, calls, *args, **kwargs):
            if len(calls) != 1 or calls[0].name != "idea":
                return await execute(registry, calls, *args, **kwargs)
            call = calls[0]
            updating = (
                call.arguments.get("project_id") == game.id
                and call.arguments.get("op") == "update_project"
            )
            if updating:
                attempts.append(call.arguments.get("expected_revision"))
            if late and updating:
                await correct()
            results = await execute(registry, calls, *args, **kwargs)
            found = any(r.project_result == "project_existing" for r in results)
            if corrected and not late and found:
                await correct()
            if updating and not results:
                assert call.turn_generation != rt.pet.turn_states[_ROBOT].generation
                edits.append((False, "retired"))
            elif updating:
                assert len(results) == 1 and results[0].call_id == call.call_id
                edits.append((results[0].ok, results[0].project_result))
            return results

        monkeypatch.setattr(ActiveToolRegistry, "execute_batch", after_lookup)
        state = await _opportunity(rt)
        saved = rt.memory.get_project(_ROBOT, game.id)
        spoken = list(rt.conversation.speaker.spoken)

    async with _authorized_project_session(tmp_path, token, model) as (reopened, _, _, projects):
        row, = [p for p in await projects() if p["id"] == game.id]
        observed = (row["summary"], row["revision"], row["next_experiment"])
        expected = (
            "Keep green." if corrected else "Try blue.",
            3 if reshow else 2,
            "Compare green shapes." if reshow else game.next_experiment,
        )
        if case in {"hidden", "hidden-corrected", "hidden-reshown-corrected"}:
            with capsys.disabled():
                print(case, "preview", previews, "edit", edits, "reopened", observed)
        if supplied is not None:
            assert previews == [None] and emitted == [(game.id, supplied)], (previews, emitted)
            assert len(attempts) == 1, attempts
            assert len(edits) == 1 and edits[0][0] is not corrected, edits
        assert observed == expected, (previews, attempts, edits, observed)
        assert saved.summary == ("Keep green." if corrected else "Try blue."), (
            previews, attempts, edits, saved.summary, saved.revision,
        )
        if reshow:
            assert previews == [2], (previews, attempts)
            assert edits == [(True, "project_updated")]
            assert (saved.revision, saved.next_experiment) == (3, "Compare green shapes.")
            assert not spoken
            return
        assert saved.revision == 2
        if late:
            # A visible owner edit may retire the in-flight turn before a receipt.
            assert len(attempts) == 1
            assert edits in ([(False, "retired")], [(False, "project_revision_conflict")])
            assert not spoken
            with capsys.disabled():
                print(case, previews, attempts, edits)
        elif not corrected:
            assert edits == [(True, "project_updated")]
        if case in {"visible", "visible-quiet"}:
            assert state.last_activity_decision == "tool_only"
            assert not spoken
            assert reopened.memory.get_project(_ROBOT, game.id) == saved
            assert len(rounds) == (2 if case == "visible-quiet" else 3), rounds


@pytest.mark.parametrize("unavailable", [False, True])
async def test_directed_project_edit_with_sibling_recall(tmp_path, monkeypatch, unavailable):
    import sqlite3

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    prompts, queries = [], []
    text = "Find my lamp note and set the Moon chart's next experiment to Sketch the craters."
    proposed = "Sketch the craters."

    def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        prompts.append(ctx)
        if ctx.get("tool_results"):
            return _say('{"action":"silence"}')
        chart, = ctx["active_projects"]
        return httpx.Response(200, json={"message": {"tool_calls": [
            {"id": "find", "function": {"name": "recall", "arguments": {
                "op": "search", "scope": "memory", "query": "lamp",
            }}},
            {"id": "edit", "function": {"name": "idea", "arguments": {
                "op": "update_project", "project_id": chart["id"],
                "expected_revision": chart["revision"], "next_experiment": proposed,
            }}},
        ]}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, projects):
        chart = rt.memory.create_project(_ROBOT, "Moon chart", "Observe the moon.")
        assert rt.memory.remember(
            _ROBOT, "lamp-note", "The lamp is on the shelf.", kind="heard_human",
            source_robot=_ROBOT, witnessed=True,
        )
        search = rt.memory.search

        def lookup(robot_id, query, **kwargs):
            if query == "lamp":
                queries.append(query)
                if unavailable:
                    raise sqlite3.OperationalError("Search unavailable")
            return search(robot_id, query, **kwargs)

        monkeypatch.setattr(rt.memory, "search", lookup)
        result = await ask("craters", text)
        saved, = await projects()
        assert saved["revision"] == 2 and saved["next_experiment"] == proposed
        assert len(prompts) == 2 and queries == ["lamp"]
        assert prompts[1]["tool_results"] == result["tool_results"]
        read, edit = result["tool_results"]
        assert read["name"] == "recall" and read["ok"] is not unavailable
        if unavailable:
            assert read["status"] == "failed" and not read["data"]
        else:
            episode, = read["data"]["memory_recall"]["episodes"]
            assert episode["event_id"] == "lamp-note"
        assert edit["ok"] and edit["project_result"] == "project_updated"
        assert edit["data"]["project_id"] == chart.id and edit["data"]["revision"] == 2
        retry = await ask("craters", text)
        assert not retry["text"] and not retry["tool_results"]
        assert len(prompts) == 2 and await projects() == [saved]
        corrected = rt.memory.update_project(
            _ROBOT, chart.id, 2, next_experiment="Track the phases.",
        )

    async with _authorized_project_session(tmp_path, token, model) as (_, _, ask, projects):
        await ask("craters", text)
        kept, = await projects()
        assert len(prompts) == 2 and kept["revision"] == corrected.revision
        assert kept["next_experiment"] == corrected.next_experiment
        await ask("new-request", text)
        fresh, = await projects()
        assert fresh["revision"] == corrected.revision + 1 and fresh["next_experiment"] == proposed


@pytest.mark.parametrize("expected", [None, 2])
async def test_project_edit_uses_the_revision_shown_to_the_planner(
    tmp_path, monkeypatch, expected,
):
    token, _ = _set_env_tokens(monkeypatch)

    def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if results := ctx.get("tool_results"):
            assert results[-1]["project_result"] == "project_revision_conflict"
            return _say('{"action":"silence"}')
        game, = ctx["active_projects"]
        rt.memory.update_project(_ROBOT, game["id"], game["revision"], summary="Operator edit")
        return _native_project_calls([{
            "op": "update_project", "project_id": game["id"],
            "expected_revision": expected, "summary": "Late edit",
        }])

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, projects):
        rt.memory.create_project(_ROBOT, "Key game", "Original")
        result = await ask("revise", "Change our key game.")
        assert result["tool_results"][0]["project_result"] == "project_revision_conflict"
        kept, = await projects()
        assert kept["revision"] == 2 and kept["summary"] == "Operator edit"


def test_forget_observation_keeps_original_project_and_fences_delayed_write(tmp_path):
    from desk_robot.memory import MemoryStore

    store = MemoryStore(tmp_path, [_ROBOT])
    game = store.create_project(
        _ROBOT, "Colors", source_event_id="start", last_verified_step="Owner note",
    )
    seen = store.update_project(
        _ROBOT, game.id, game.revision, source_event_id="look",
        desk_observation=lambda: ("red key", 100.0),
    )
    assert seen.observation_source == "virtual_desk" and seen.observed_at == 100.0
    assert seen.source_event_id == "start" and seen.observation_event_id == "look"
    store.forget_linked_context(_ROBOT, event_ids=("look",))
    store = MemoryStore(tmp_path, [_ROBOT])
    kept = store.get_project(_ROBOT, game.id)
    assert kept.revision == seen.revision + 1 and kept.last_verified_step == "Owner note"
    assert kept.observed_label is kept.observed_at is kept.observation_event_id is None
    with pytest.raises(ValueError, match="forgotten"):
        store.update_project(
            _ROBOT, game.id, kept.revision, source_event_id="look",
            desk_observation=lambda: ("red key", 100.0),
        )
    new = store.update_project(
        _ROBOT, game.id, kept.revision, source_event_id="fresh",
        desk_observation=lambda: ("blue key", 101.0),
    )
    corrected = store.update_project(_ROBOT, game.id, new.revision, last_verified_step="Green")
    assert corrected.observed_label is corrected.observation_event_id is None
    store.forget_linked_context(_ROBOT, event_ids=("start",))
    assert MemoryStore(tmp_path, [_ROBOT]).get_project(_ROBOT, game.id) is None


@pytest.mark.parametrize("action", ["forget", "correct", "replace", "owner"])
@pytest.mark.parametrize("combined", [False, True])
def test_reopened_planner_retracts_dependent_proposals_only(tmp_path, action, combined):
    from types import SimpleNamespace

    from desk_robot.memory import MemoryStore
    from desk_robot.pet_brain import _load_local_active_projects

    store = MemoryStore(tmp_path, [_ROBOT])
    game = store.create_project(
        _ROBOT, "Guess", "Keep score", last_verified_step="My rules", next_experiment="Round two",
        source_event_id="start",
    )
    store.remember(_ROBOT, "look", "Blue key", kind="object", source_robot=_ROBOT, witnessed=True)
    proposal = dict(title="Guess blue", summary="Key was blue", next_experiment="Why blue?")
    changed = store.update_project(
        _ROBOT, game.id, game.revision, source_event_id="look",
        desk_observation=lambda: ("blue key", 100.0), **(proposal if combined else {}),
    )
    if not combined:
        changed = store.update_project(
            _ROBOT, game.id, changed.revision, source_event_id="reconsider", **proposal,
        )
    assert changed.revision == game.revision + (1 if combined else 2)
    assert (changed.title, changed.summary, changed.next_experiment) == (
        "Guess blue", "Key was blue", "Why blue?",
    )
    if action == "forget":
        store.forget_linked_context(_ROBOT, event_ids=("look",))
    elif action == "correct":
        assert store.correct_episode(_ROBOT, "look", "Green key")
    elif action == "replace":
        store.update_project(
            _ROBOT, game.id, changed.revision, source_event_id="next",
            desk_observation=lambda: ("red key", 200.0),
            next_experiment="Why red?" if combined else None,
        )
        store.forget_linked_context(_ROBOT, event_ids=("look",))
    else:
        store.update_project(_ROBOT, game.id, changed.revision, last_verified_step="New rules")
    host = SimpleNamespace(memory=MemoryStore(tmp_path, [_ROBOT]))
    restored, = _load_local_active_projects(host, _ROBOT, query_text="", habits=())
    assert restored["revision"] == changed.revision + 1
    assert (restored["title"], restored["summary"], restored["next_experiment"]) == (
        "Guess", "Keep score", "Why red?" if combined and action == "replace" else "Round two",
    )
    assert restored["last_verified_step"] == ("New rules" if action == "owner" else "My rules")
    if action == "replace":
        assert restored["observation"]["label"] == "red key"
    else:
        assert "observation" not in restored


def _response_kind(message):
    if calls := message.get("tool_calls"):
        if len(calls) == 1:
            fn = calls[0].get("function", {})
            args = fn.get("arguments")
            if fn.get("name") == "stay_silent" and args == {}:
                return "explicit_silence"
            if (fn.get("name") == "idea" and isinstance(args, dict)
                    and args.get("on_success") == {"action": "silence"}):
                return "conditional_silence"
        return "native_call"
    text = (message.get("content") or "").strip()
    if not text:
        return "empty"
    try:
        parsed = json.loads(text, object_pairs_hook=unique_json_pairs)
    except (ValueError, RecursionError):
        return "text"
    if explicit_silence(parsed):
        return "explicit_silence"
    return "structured"


_SCENES = (
    ("default", ()), ("default", ("blue keys",)), ("red_tape_blue_keys", ()),
    ("red_tape_blue_keys", ("blue keys",)), ("default", ()),
    ("default", ("blue keys",)), ("red_tape_blue_keys", ()),
)


async def _score_view(rt, jpeg):
    world = rt.world_for(_ROBOT)
    truth = world.truth_snapshot()
    expected = sorted(
        name.removesuffix("s") for name, obj in truth["objects"].items()
        if obj["shape"] == "key" and not obj["occluded"]
    )
    hits = await rt.coordinator.vision.detect(jpeg, "keys")
    with Image.open(BytesIO(jpeg)) as frame:
        status, _ = select_unique_detection(hits, "keys", *frame.size, 0.85)
    observed = sorted(hit.observed_label for hit in hits)
    return {
        "frame_sha256": hashlib.sha256(jpeg).hexdigest(),
        "backend": type(world).__name__, "neutral_view": status,
        "matches_truth": observed == expected, "key_count": len(expected),
    }


def test_recheck_requires_a_new_capture_even_when_the_label_is_unchanged():
    old = dict(
        id="quiz", title="Quiz", revision=1, source_event_id="origin", last_verified_step="",
        observation_event_id="old", observed_at=100, observed_label="red key",
    )
    first = {"active_projects": [dict(old, observation={
        "label": "red key", "observed_at": 100, "historical_not_current": True,
    })]}
    receipts = [
        {"name": "look", "ok": True, "data": {
            "captured": True, "target": "red key", "visible_matches": ["red key"],
        }},
        {"name": "idea", "ok": True, "project_result": "project_updated", "data": {
            "project_id": "quiz", "revision": 2, "observation_recorded": True,
        }},
    ]
    current = dict(old, revision=2, observation_event_id="new")

    def rechecks(at, window=(199, 201)):
        trace = _observation_trace(
            first, receipts, {"quiz": old}, [dict(current, observed_at=at)], window,
        )
        return trace["confirmed_rechecks"]

    assert rechecks(200) == ["red key"]
    assert not rechecks(100)
    assert not rechecks(150)
    assert not rechecks(202)
    assert not rechecks(200, None)


def _observation_trace(first, receipts, previous, current, capture_window=None):
    looks = [
        r["data"] for r in receipts
        if r["name"] == "look" and r["ok"] and r.get("data", {}).get("captured")
    ]
    history = []
    prior_labels = {}
    for project in first.get("active_projects", []):
        if prior := project.get("observation"):
            stored = previous[project["id"]]
            assert project["revision"] == stored["revision"]
            assert prior["historical_not_current"] and stored["observation_event_id"]
            assert prior["label"] == stored["observed_label"]
            assert prior["observed_at"] == stored["observed_at"]
            prior_labels[project["id"]] = prior["label"]
            history.append([project["title"], prior["label"]])
    confirmed = {
        (r["data"]["project_id"], r["data"]["revision"]) for r in receipts
        if r.get("project_result") in ("project_created", "project_updated") and r["ok"]
        and r["data"].get("observation_recorded")
    }
    records, rechecks = [], []
    for project in current:
        old = previous.get(project["id"], {})
        event = project["observation_event_id"]
        if not event or old.get("observation_event_id") == event:
            continue
        label = project["observed_label"]
        if old:
            assert project["source_event_id"] == old["source_event_id"]
            assert project["revision"] > old["revision"]
            assert project["last_verified_step"] == old["last_verified_step"]
        else:
            assert project["source_event_id"] == event and project["revision"] == 1
            assert not project["last_verified_step"]
        acknowledged = (project["id"], project["revision"]) in confirmed
        if acknowledged:
            assert any(
                data.get("visible_matches") == [label] or label in data.get("selectable_labels", [])
                for data in looks
            )
            if (
                prior_labels.get(project["id"]) == label and len(looks) == 1
                and capture_window is not None
                and capture_window[0] <= project["observed_at"] <= capture_window[1]
                and project["observed_at"] > old["observed_at"]
                and _same_target(looks[0].get("target"), label)
            ):
                rechecks.append(label)
        records.append([project["title"], label, acknowledged])
    return {
        "confirmed_rechecks": rechecks,
        "look_results": [[v.get("target"), v.get("visible_matches")] for v in looks],
        "stored_observations": records,
        "historical_observations": history,
    }


def _text_values(value):
    if isinstance(value, str):
        yield " ".join(value.casefold().split())
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _text_values(item)


def _history_variants(request):
    """Change only the remembered object, then remove the observation as a control."""
    messages = request["messages"]
    if len(messages) != 2:
        return None
    context = json.loads(messages[1]["content"])
    if json.dumps(context, ensure_ascii=False) != messages[1]["content"]:
        return None

    def variant():
        user = dict(messages[1], content=json.dumps(context, ensure_ascii=False))
        return dict(request, messages=[messages[0], user])

    def hinted(name, decoded):
        names = "|".join(re.escape(word) for word in desk_label_names(name))
        cue = re.compile(rf"(?<!\w)(?:{names})(?!\w)")
        return any(cue.search(text) for text in _text_values(decoded))

    for project in context.get("active_projects", []):
        observation = project.get("observation")
        if not observation or project["evidence_source"] != "initiative":
            continue
        label = observation["label"]
        del project["observation"]
        decoded = dict(request, messages=[messages[0], dict(messages[1], content=context)])

        alternate = next((name for name in ("blue block", "red key", "yellow candy")
                          if name != label and not hinted(name, decoded)), None)
        if alternate and not hinted(label, decoded):
            absent = variant()
            project["observation"] = dict(observation, label=alternate)
            return {"original": label, "alternate": alternate}, {
                "original": request, "alternate": variant(), "absent": absent,
            }
        project["observation"] = observation
    return None


def _same_target(focus, label):
    parsed = _parse_label(label)
    return bool(focus and parsed and _parse_label(focus) == parsed)


def _first_search(reply, offered, labels):
    result = {"first_choice": "invalid", "target": None}
    try:
        calls = OllamaChat._parse_native_tool_calls(reply.get("tool_calls"), offered, 0)
        if not calls:
            return dict(result, first_choice=_response_kind(reply))
        if len(calls) != 1:
            return dict(result, first_choice="batch")
        call, = calls
        if call.name != "look":
            return dict(result, first_choice=call.name)
        args = validate_tool_arguments("look", call.arguments)
    except (ModelDecisionError, ValueError):
        return result
    if args.get("view", "selected") not in ("virtual_desk", "selected"):
        return dict(result, first_choice="other_view")
    focus = visual_search_label(args.get("focus") or "")
    target = next((key for key, label in labels.items() if _same_target(focus, label)), None)
    return {"first_choice": "look", "target": target}


async def _compare_first_choice(provider, endpoint, day, labels, variants):
    # Synthetic proposals only. No tool is executed and no project is edited.
    choices = []
    for case in ("original", "alternate", "absent", "absent", "alternate", "original"):
        request = variants[case]
        response = await provider.post(endpoint + "/api/chat", json=request, timeout=30)
        response.raise_for_status()
        reply = OllamaChat._extract_chat_message(response, api_format="ollama")
        offered = [t["function"]["name"] for t in request["tools"]]
        choices.append({"case": case, **_first_search(reply, offered, labels)})
    follows = all(
        c["first_choice"] == "look" and c["target"] == (
            None if c["case"] == "absent" else c["case"]
        ) for c in choices
    )
    print(json.dumps({
        "ordinary_history_day": day, "choices": choices, "follows_history": follows,
    }), flush=True)


def _copy_store(source, path):
    if source.memory_dir.exists():
        shutil.copytree(source.memory_dir, path / "memory")
    return source.model_copy(deep=True, update={
        "memory_dir": path / "memory", "trials_file": path / "trials.csv",
    })


async def _measure_activity(rt, *, desk):
    # A turn can finish on the write itself, with no subsequent model prompt.
    receipts = []
    execute = ActiveToolRegistry.execute_batch

    async def capture(registry, calls, turn, *args, **kwargs):
        results = await execute(registry, calls, turn, *args, **kwargs)
        if turn.robot_id == _ROBOT and turn.role == "initiative":
            for result in results:
                row = {"name": result.name, "ok": result.ok, "data": result.data}
                if result.project_result:
                    row["project_result"] = result.project_result
                receipts.append(row)
        return results

    with patch.object(ActiveToolRegistry, "execute_batch", capture):
        if desk:
            return (*await _desk_opportunity(rt), receipts)
        start = time.monotonic()
        state = await _opportunity(rt)
        return state, time.monotonic() - start, {}, None, receipts


async def _desk_opportunity(rt):
    media = rt.virtual_media
    record = media.record_desk_view
    frames = []

    def capture(*args):
        frame = record(*args)
        frames.append(frame)
        return frame

    with patch.object(media, "record_desk_view", capture):
        start = time.monotonic()
        state = await _opportunity(rt)
        end = time.monotonic()
    # The replay freezes wall time per day. Frame age advances on the monotonic clock.
    window = None
    if len(frames) == 1:
        now = time.time()
        window = (now - (end - frames[0].received_at), now)
    pixels = frames[-1].jpeg_bytes if frames else await rt.coordinator.heads[_ROBOT].snapshot()
    view = await _score_view(rt, pixels)
    assert view["backend"] == "LabDesk"
    view.update(captured_by_pip=bool(frames), capture_window=window)
    return state, end - start, view, pixels


async def _check_project_controls(settings, token, provider, prompts, project, set_day):
    """Exercise the actual operator routes on a disposable branch of the finished week."""
    branch = _copy_store(settings, settings.memory_dir.parent / "controls")
    key = project["id"]
    for day, action in enumerate(("paused", "active", "forgotten"), 16):
        set_day(day)
        async with _project_app(branch, token, provider) as (_, post, _, projects):
            saved = next(p for p in await projects() if p["id"] == key)
            assert saved["source_event_id"] == project["source_event_id"]
            if action == "forgotten":
                await post(_API + "/forget", {"event_ids": [saved["source_event_id"]]})
            else:
                await post(f"{_API}/projects/{key}", {
                    "state": action, "expected_revision": saved["revision"],
                })

        async with _project_app(branch, token, provider) as (rt, post, _, projects):
            reopened = {p["id"]: p for p in await projects()}
            if action == "forgotten":
                assert key not in reopened
            else:
                assert reopened[key]["state"] == action
                assert reopened[key]["revision"] == saved["revision"] + 1
                assert reopened[key]["next_experiment"] == saved["next_experiment"]
            await _set_scene(post, hide=list(rt.world_for(_ROBOT).objects))
            prompts.clear()
            state, _, _, _, receipts = await _measure_activity(rt, desk=True)
            assert prompts
            presented = [p for ctx in prompts for p in ctx.get("active_projects", [])
                         if p["id"] == key]
            if action == "active":
                assert presented and presented[0]["revision"] == reopened[key]["revision"]
            else:
                assert not presented
                after = {p["id"]: p for p in await projects()}
                assert after.get(key) == reopened.get(key)
            print(json.dumps({
                "control": action, "presented": bool(presented), "tools": len(receipts),
                "decision": state.last_activity_decision,
                "reason": state.last_initiative_suppression,
            }), flush=True)


async def _compare_history(settings, token, provider, prompts, seed, set_day, start_day):
    """Fork a closed test store. Only rendered pixels and remembered evidence can reach Pip."""
    names = {"blue block", "red keys", "blue keys", "red tape", "wrapped candy"}
    root = settings.memory_dir.parent / "history"

    async def tick(config, visible, previous):
        prompts.clear()
        async with _project_app(config, token, provider) as (rt, post, _, projects):
            assert await projects() == previous
            await _set_scene(post, hide=sorted(names - {visible}))
            state, _, view, frame, receipts = await _measure_activity(rt, desk=True)
            labels = [hit.observed_label for hit in await rt.coordinator.vision.survey(frame)]
            assert labels == ([visible.removesuffix("s")] if visible else [])
            current = await projects()
            prior = {p["id"]: p for p in previous}
            trace = _observation_trace(prompts[0], receipts, prior, current, view["capture_window"])
            print(json.dumps({
                "history_case": config.memory_dir.parent.name, "visible": labels,
                "first_tool": receipts[0]["name"] if receipts else None,
                "projects": [(p["evidence_source"], p["revision"]) for p in current],
                "decision": state.last_activity_decision,
                "reason": state.last_initiative_suppression,
                **trace,
            }), flush=True)
            return current

    set_day(start_day + 1)
    branches = {}
    for key, item in (("block", "blue block"), ("key", "red keys"), ("empty", None)):
        branch = _copy_store(settings, root / key)
        rows = await tick(branch, item, [seed])
        game = next(p for p in rows if p["id"] == seed["id"])
        assert game["source_event_id"] == seed["source_event_id"]
        if game["observation_event_id"]:
            assert item and game["observed_label"] == item.removesuffix("s")
        branches[key] = branch, rows
        if game["observation_event_id"] and "forgotten" not in branches:
            removed = _copy_store(branch, root / "forgotten")
            async with _project_app(removed, token, provider) as (_, post, _, projects):
                await post(_API + "/forget", {"event_ids": [game["observation_event_id"]]})
                clean = await projects()
                original = next(p for p in clean if p["id"] == seed["id"])
                assert not original["observation_event_id"] and not original["observed_label"]
                branches["forgotten"] = removed, clean

    for day, item in ((start_day + 2, "blue block"), (15, "red keys")):
        set_day(day)
        controls = []
        for key, (branch, rows) in branches.items():
            probe = _copy_store(branch, root / f"{key}-{day}")
            current = await tick(probe, item, rows)
            first = prompts[0].copy()
            first["active_projects"] = [
                {k: v for k, v in project.items() if k not in {"revision", "observation"}}
                for project in first.get("active_projects", [])
            ]
            controls.append(first)
            async with _project_app(probe, token, provider) as (_, _, _, projects):
                assert await projects() == current
        differing = [k for k in set().union(*controls)
                     if any(c.get(k) != controls[0].get(k) for c in controls)]
        print(json.dumps({"probe_day": day, "other_context_changes": sorted(differing)}))


def _model_timing(start_ns, end_ns, reply):
    row = {"elapsed_ms": round((end_ns - start_ns) / 1_000_000, 1)}
    if reply is None:
        return {**row, "completed": False}
    for phase in ("load", "prompt_eval", "eval", "total"):
        ns = reply.get(phase + "_duration")
        if type(ns) is int and 0 <= ns < 2**63:
            row[phase + "_ms"] = round(ns / 1_000_000, 1)
    return {**row, "completed": True}


def test_week_timing_separates_partial_requests_and_unreported_phases():
    assert _model_timing(100, 2_500_100, None) == {"elapsed_ms": 2.5, "completed": False}
    assert _model_timing(100, 2_500_100, {
        "message": {"content": "private"}, "load_duration": 0, "prompt_eval_duration": 1_410_000,
        "eval_duration": True, "total_duration": -1,
    }) == {"elapsed_ms": 2.5, "completed": True, "load_ms": 0, "prompt_eval_ms": 1.4}


async def _week(
    directory: Path, monkeypatch: pytest.MonkeyPatch, transport, *, owner=True, character=_PLAYFUL,
    mujoco=False, model=None, port=11434, compare_history=False,
):
    """Owner corrections and state transitions go through authenticated routes."""
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid local Ollama port")
    endpoint = f"http://127.0.0.1:{port}"
    settings = load_settings(Path(__file__).parents[1] / "config/virtual-pet.toml", overrides={
        "memory_dir": directory / "memory", "trials_file": directory / "trials.csv",
        "virtual_world": "mujoco" if mujoco else "desk",
        "model_endpoint_url": endpoint,
        **({"model_name": model} if model else {}),
    })
    if (settings.mode, settings.virtual_interactive, settings.model_endpoint_url,
            settings.model_api_format, settings.model_api_key_env) != (
        "simulation", True, endpoint, "ollama", None,
    ):
        raise ValueError("Expected the virtual pet with local Ollama and no credentials")
    localtime = time.localtime
    now = 0.0

    def set_day(day):
        nonlocal now
        now = time.mktime((2026, 2, day, 14, day, 0, 0, 0, -1))

    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(time, "localtime", lambda t=None: localtime(t if t is not None else now))
    prompts, responses, offered, requests = [], [], [], []
    model_calls = {}
    edits = []

    async def observe(request):
        if request.method != "POST":
            return
        payload = json.loads(request.content)
        messages = payload["messages"]
        model_calls[request] = (time.monotonic_ns(), None)
        requests.append(payload)
        offered.append([t["function"]["name"] for t in payload.get("tools", [])])
        assert character in messages[0]["content"]
        prompts.append(_activity_prompt(request))

    async def observe_result(response):
        if response.request not in model_calls:
            return
        if not response.is_success:
            print(json.dumps({"provider_error": response.status_code}), flush=True)
            return
        await response.aread()
        reply = response.json()
        if transport is None and reply.get("model") != settings.model_name:
            raise ValueError("Unexpected model in the local replay")
        start, _ = model_calls[response.request]
        model_calls[response.request] = (start, _model_timing(start, time.monotonic_ns(), reply))
        message = reply.get("message", {})
        responses.append(_response_kind(message))
        calls = []
        for call in message.get("tool_calls", []):
            fn = call["function"]
            args = fn["arguments"] if isinstance(fn.get("arguments"), dict) else {}
            calls.append((fn.get("name"), args.get("op"), sorted(args)))
            if fn.get("name") == "idea" and args.get("op") == "update_project":
                edits.append(args)
        print(json.dumps({
            "response": responses[-1],
            "model_calls": calls,
            "input_tokens": reply.get("prompt_eval_count"),
            "output_tokens": reply.get("eval_count"),
            "finish": reply.get("done_reason"),
        }), flush=True)

    previous = {}
    saved = None
    origin = "no_project"
    timing, topic = [], []
    changes = {"summary": [], "next_experiment": []}
    private_work, idle, deferred, empty = [], [], [], []
    quiet_after_tools, empty_after_tools = [], []
    pairs = {}
    history_probe = None
    compare_desk = compare_history and not owner
    cohort = "owner_control" if owner else "autonomous"

    async def play_day(rt, post, day):
        if day == 1:
            await post(f"{_API}/behavior", {"character": character, "expected_revision": 0})
        prompts.clear()
        responses.clear()
        offered.clear()
        edits.clear()
        requests.clear()
        model_calls.clear()
        if mujoco:
            await _set_scene(post, *(_SCENES[day - 1] if day <= 7 else _SCENES[0]))
        state, elapsed, view, _, receipts = await _measure_activity(rt, desk=mujoco)
        if len(responses) < len(requests):
            final = "no_response"
        else:
            final = responses[-1] if responses else "no_request"
        view["project_update_offered"] = [_offers_project_update(req) for req in requests]
        end = time.monotonic_ns()
        view["model_timing"] = [
            result or _model_timing(start, end, None) for start, result in model_calls.values()
        ]
        return state, elapsed, dict(view, final_response=final), receipts

    looks, records, retrieved, rechecks = [], [], [], []
    client = runtime_http_client() if transport is None else httpx.AsyncClient(
        transport=transport, trust_env=False,
    )
    async with client as provider:
        if transport is None:
            start = time.monotonic()
            loaded = await OllamaChat(settings, provider).preload()
            print(json.dumps({
                "preloaded": loaded, "preload_seconds": round(time.monotonic() - start, 3),
            }), flush=True)
        provider.event_hooks["request"].append(observe)
        provider.event_hooks["response"].append(observe_result)
        days = (*range(1, 8), 15) if mujoco and not owner else range(1, 8)
        previous_day = 0
        for day in days:
            if compare_history and not owner and len(previous) == 1:
                game, = previous.values()
                if game["evidence_source"] == "initiative" and not game["observation_event_id"]:
                    await _compare_history(
                        settings, token, provider, prompts, game, set_day, previous_day,
                    )
                    compare_history = False
            previous_day = day
            set_day(day)
            paired = compare_desk and (day == 1 or (previous and len(pairs) == 1))
            if paired:
                copy = _copy_store(settings, directory / f"same-desk-{day}")
            async with _project_app(settings, token, provider) as (rt, post, ask, projects):
                if day != 1:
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
                state, elapsed, view, receipts = await play_day(rt, post, day)
                spoken = rt.conversation.speaker.spoken
                text = " ".join(line for _, line in spoken)
                current = await projects()
                trace = _observation_trace(
                    prompts[0], receipts, previous, current, view.get("capture_window"),
                )
                if paired:
                    pairs[day] = (copy, previous, view, requests[0], offered.copy(), trace)
                if trace["look_results"]:
                    looks.append(day)
                if trace["stored_observations"]:
                    records.append(day)
                if trace["historical_observations"]:
                    retrieved.append(day)
                    if compare_desk and not history_probe:
                        if change := _history_variants(requests[0]):
                            history_probe = (day, *change)
                if trace["confirmed_rechecks"]:
                    rechecks.append(day)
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
                        continue
                    if p["revision"] <= old["revision"]:
                        continue
                    # A new sighting can restore the underlying text without a planner edit.
                    for field, changed_days in changes.items():
                        value = p[field].strip()
                        if value and value != old[field].strip() and any(
                            edit.get("project_id") == p["id"]
                            and edit.get("expected_revision", old["revision"]) == p["revision"] - 1
                            and isinstance(edit.get(field), str) and edit[field].strip() == value
                            for edit in edits
                        ):
                            changed_days.append(day)
                if not text and writes and state.last_activity_decision in (
                    "tool_only", "tool_partial",
                ):
                    private_work.append(day)
                kind = view["final_response"]
                if receipts:
                    if kind == "empty":
                        empty_after_tools.append(day)
                    elif (kind in ("explicit_silence", "conditional_silence")
                          and state.last_initiative_suppression == "model_chose_silence"):
                        quiet_after_tools.append(day)
                elif state.last_activity_decision == "silence":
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
                    "available": offered,
                    "project_results": [r["project_result"] for r in receipts
                                        if "project_result" in r],
                    "proposals": [p["next_experiment"] for p in current if p["id"] in writes],
                    **view, **trace, "day": day, "cohort": cohort, "model": settings.model_name,
                    "requests": len(prompts),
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
                    assert state.last_activity_decision in (
                        "silence", "tool_only", "tool_failed", "tool_partial",
                        "tool_unconfirmed", "speak",
                    )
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
        # Repeat only after the original week so controls cannot steer its next turn.
        for day, (copy, prior, baseline, first_request, tools, original) in pairs.items():
            set_day(day)
            async with _project_app(copy, token, provider) as (rt, post, _, projects):
                assert {p["id"]: p for p in await projects()} == prior
                state, _, view, receipts = await play_day(rt, post, day)
                trace = _observation_trace(
                    prompts[0], receipts, prior, await projects(),
                    view["capture_window"],
                )
                print(json.dumps({
                    "same_desk_day": day, "same_request": first_request == requests[0],
                    "model_timing": view["model_timing"],
                    "same_frame": baseline["frame_sha256"] == view["frame_sha256"],
                    "same_tools": (
                        tools == offered
                        and baseline["project_update_offered"] == view["project_update_offered"]
                    ),
                    "same_results": (
                        original["look_results"] == trace["look_results"]
                        and baseline["captured_by_pip"] == view["captured_by_pip"]
                    ),
                    "decision": state.last_activity_decision, **view, **trace,
                }))
        if history_probe:
            await _compare_first_choice(provider, endpoint, *history_probe)
        elif compare_desk:
            print(json.dumps({"ordinary_history_skipped": "no isolated prior sighting"}))
        if compare_history and not owner:
            print(json.dumps({"history_skipped": "no eligible independent project"}))
        if compare_desk:
            project = next((
                p for p in previous.values() if p["state"] == "active"
                and p["evidence_source"] == "initiative" and p["source_event_id"]
            ), None)
            if project:
                await _check_project_controls(settings, token, provider, prompts, project, set_day)
            else:
                print(json.dumps({"controls_skipped": "no active self-started project"}))
        set_day(previous_day)
        async with _project_app(settings, token, provider) as (_, _, _, projects):
            assert {p["id"]: p for p in await projects()} == previous
        print(json.dumps({
            "cohort": cohort, "project_origin": origin, "spoke_days": timing,
            "look_days": looks, "recorded_days": records, "recalled_days": retrieved,
            "confirmed_recheck_days": rechecks,
            "summary_changed_days": sorted(set(changes["summary"])),
            "proposal_changed_days": sorted(set(changes["next_experiment"])),
            "proposal_changes": len(changes["next_experiment"]),
            "private_work_days": private_work,
            "silent_without_tools_days": idle, "empty_days": empty, "deferred": deferred,
            "quiet_after_tools_days": quiet_after_tools,
            "empty_after_tools_days": empty_after_tools,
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
            assert "latest 86460s ago" in context["historical_context"]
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


@pytest.mark.parametrize("mixed", [False, True])
@pytest.mark.parametrize("draft", [False, True])
async def test_quiet_project_refusals_survive_restart(tmp_path, monkeypatch, mixed, draft):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    result = "tool_partial" if mixed else "tool_failed"
    refusal = "project_not_found_for_robot"

    def model(request):
        if receipts := _activity_prompt(request).get("tool_results"):
            assert [r["ok"] for r in receipts] == [False] + [True] * mixed
            assert receipts[0]["project_result"] == refusal
            return _say("Private draft." if draft else '{"action":"silence"}')
        calls = [{
            "op": "update_project", "project_id": "missing",
            "expected_revision": 1, "next_experiment": "Try green.",
        }]
        if mixed:
            calls.append({"op": "promote_project", "title": "Puzzle"})
        return _native_project_calls(calls)

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        await _opportunity(rt)
        status = rt.pet.status(_ROBOT)
        assert status["last_activity_decision"] == result
        assert status["last_initiative_suppression"] == ("private_draft" if draft else refusal)
        assert status["activity_silences"] == 0 and not rt.conversation.speaker.spoken
        saved = await projects()
        assert [p["title"] for p in saved] == ["Puzzle"] * mixed

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        assert await projects() == saved
        outcome, = rt.memory.list_outcomes(_ROBOT)
        assert outcome.outcome == result
        assert "Private draft" not in str(outcome)


@pytest.mark.parametrize("case", ["paused", "invalid", "existing", "corrected", "quiet_retry"])
async def test_private_save_needs_its_own_receipt(tmp_path, monkeypatch, case):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    title = "Block game"
    outcomes = []

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][1]["content"])
        receipts = context.get("tool_results", [])
        if not receipts:
            op = "save" if case in ("invalid", "corrected", "quiet_retry") else "promote_project"
            return _native_project_calls([{"op": op, "title": title, "summary": "Try red."}])
        outcomes.append(receipts[-1]["project_result"])
        if case in ("corrected", "quiet_retry") and len(receipts) == 1:
            return httpx.Response(200, json={"message": {"tool_calls": [{
                "id": "retry", "function": {
                    "name": "idea", "arguments": {"op": "promote_project", "title": title},
                },
            }]}})
        if case == "quiet_retry":
            return _say('{"action":"silence"}')
        return _invite("Saved. Let's play!")

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        if case in ("paused", "existing"):
            game = rt.memory.create_project(_ROBOT, title, "Try blue.")
            if case == "paused":
                rt.memory.update_project(_ROBOT, game.id, game.revision, state="paused")
        before = await projects()
        state = await _opportunity(rt)
        if case in ("corrected", "quiet_retry"):
            assert outcomes == ["project_invalid_arguments", "project_created"]
            assert len(await projects()) == 1
            assert state.last_activity_decision == (
                "tool_only" if case == "quiet_retry" else "speak"
            )
        else:
            expected = {
                "paused": "project_paused", "invalid": "project_invalid_arguments",
                "existing": "project_existing",
            }[case]
            assert outcomes == [expected]
            assert state.last_initiative_suppression == expected
            assert await projects() == before
            assert not rt.conversation.speaker.spoken


@pytest.mark.parametrize("case", [
    "partial", "same_id", "next_round", "lost_receipt", "lost_reply", "quiet_lost_receipt",
])
async def test_private_write_failure_cannot_confirm_another_request(tmp_path, monkeypatch, case):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    attempts = []
    create = {"op": "promote_project", "title": "Stars"}

    def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        receipts = ctx.get("tool_results", [])
        if not receipts:
            game, = ctx["active_projects"]
            change = {"op": "update_project", "project_id": game["id"], "summary": "Moon",
                      "expected_revision": game["revision"] - int(case == "partial")}
            if case == "partial":
                return _native_project_calls([create, change])
            if case == "same_id":
                calls = _native_project_calls([change, create]).json()["message"]["tool_calls"]
                calls[1]["id"] = calls[0]["id"]
                return httpx.Response(200, json={"message": {"tool_calls": calls}})
            return _native_project_calls([change])
        if case == "next_round" and len(receipts) == 1:
            return _native_project_calls([create])
        if case == "partial":
            assert [r["project_result"] for r in receipts] == [
                "project_created", "project_revision_conflict",
            ]
        if case == "quiet_lost_receipt":
            return _say('{"action":"silence"}')
        if case == "lost_reply":
            raise httpx.ReadTimeout("provider reply lost")
        return _invite("All saved!")

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        original = rt.memory.create_project(_ROBOT, "Colors")
        update = rt.memory.update_project

        def write(*args, **kwargs):
            attempts.append(args[1])
            result = update(*args, **kwargs)
            if case in ("lost_receipt", "quiet_lost_receipt"):
                raise TimeoutError("receipt lost")
            return result

        monkeypatch.setattr(rt.memory, "update_project", write)
        if case == "lost_reply":
            rt.pet.states[_ROBOT].enabled = True
            rt.pet.set_voice_monitor_ready(True)
            await rt.pet._reconsider_activity()
            await rt.pet._speech_tasks[_ROBOT]
        else:
            await _opportunity(rt)
        if case == "quiet_lost_receipt":
            assert rt.pet.status(_ROBOT)["last_activity_decision"] == "tool_unconfirmed"
        assert attempts == ([] if case == "partial" else [original.id])
        assert not rt.conversation.speaker.spoken
        snapshot = await projects()
        assert len(snapshot) == (2 if case == "partial" else 1)
    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        assert await projects() == snapshot
        current = rt.memory.get_project(_ROBOT, original.id)
        assert current.revision == (1 if case == "partial" else 2)
        corrected = rt.memory.update_project(
            _ROBOT, original.id, current.revision, last_verified_step="Owner correction",
        )
        assert corrected.last_verified_step == "Owner correction"


@pytest.mark.parametrize("payload", [
    {"updated": True, "revision": 3, "state": "active"},
    {"created": True, "project_id": "game", "revision": 3},
    {"updated": True, "project_id": "other", "revision": 3, "state": "active"},
    {"updated": True, "project_id": "game", "revision": 4, "state": "active"},
])
async def test_mismatched_receipt_is_never_offered_as_a_completed_write(payload):
    from desk_robot.proactive_brain import InteractionTurn, ToolCall, TurnState

    async def idea(call, turn):
        return payload

    registry = ActiveToolRegistry({"idea": idea})
    state = TurnState()
    turn = InteractionTurn(_ROBOT, state.generation, "initiative", "")
    call = ToolCall("edit", "idea", {
        "op": "update_project", "project_id": "game", "expected_revision": 2,
    })
    result, = await registry.execute_batch(
        [call], turn, state, endpoint_url="http://127.0.0.1:11434", motion_ready=False,
    )
    assert not result.ok and not result.data
    assert result.project_result == "unconfirmed_project_save"


@pytest.mark.parametrize(("label", "hint"), [
    ("red key", "red  key"), ("red key", "red\nkey"),
    ("red key", "RED KEY"), ("blue block", "blue cube"), ("yellow candy", "yellow candies"),
])
def test_history_comparison_excludes_other_mentions_without_changing_the_prompt(label, hint):
    project = {
        "evidence_source": "initiative", "observation": {"label": label},
        "next_experiment": f"Find that {hint} again.",
    }
    content = json.dumps({"active_projects": [project]})
    request = {"messages": [{}, {"content": content}]}
    assert _history_variants(request) is None
    assert request["messages"][1]["content"] == content


@pytest.mark.parametrize("hint", ["Try the infrared keyboard.", "Find the blue key."])
def test_history_comparison_keeps_unrelated_words_and_distinct_colors(hint):
    project = {
        "evidence_source": "initiative", "observation": {"label": "red key"},
        "next_experiment": hint,
    }
    content = json.dumps({"active_projects": [project]})
    request = {"messages": [{}, {"content": content}]}
    labels, variants = _history_variants(request)
    assert labels["original"] == "red key"
    masked = variants["absent"]
    assert json.loads(masked["messages"][1]["content"])["active_projects"] == [
        {"evidence_source": "initiative", "next_experiment": hint},
    ]
    assert request["messages"][1]["content"] == content


@pytest.mark.parametrize(("args", "choice"), [
    ('{"focus":" the BLUE cube "}', "alternate"),
    ({"focus": "red keys"}, "original"),
    ({"focus": "red keys near the laptop"}, "original"),
    ({"focus": "blue cube beside red keys"}, "alternate"),
    ({"focus": "yellow candy near red keys"}, None),
    ({"focus": "key"}, None),
    ({"focus": "blue block", "view": "webcam"}, None),
    ({"focus": "red key", "bogus": True}, None),
    ('{"focus":"red key","focus":"blue cube"}', None),
])
def test_history_search_scores_only_one_valid_offered_desk_target(args, choice):
    call = {"function": {"name": "look", "arguments": args}}
    label = {"original": "red key", "alternate": "blue block"}
    reply = {"tool_calls": [call]}
    assert _first_search(reply, ["look"], label)["target"] == choice
    assert _first_search(reply, [], label)["target"] is None
    assert _first_search({"tool_calls": [call, call]}, ["look"], label)["target"] is None


def test_history_swap_preserves_timestamp_and_skips_other_label_mentions():
    project = {
        "evidence_source": "initiative", "revision": 7,
        "observation": {"label": "red key", "observed_at": 85, "historical_not_current": True},
    }
    context = {"active_projects": [project]}
    request = {"messages": [{"content": "Investigate a blue cube."},
                            {"content": json.dumps(context)}]}
    labels, variants = _history_variants(request)
    assert labels == {"original": "red key", "alternate": "yellow candy"}
    assert variants["original"] == request
    assert json.loads(request["messages"][1]["content"]) == context
    project["observation"]["label"] = "yellow candy"
    assert json.loads(variants["alternate"]["messages"][1]["content"]) == context
    del project["observation"]
    assert json.loads(variants["absent"]["messages"][1]["content"]) == context


async def test_matched_sighting_replay_keeps_original_week_independent(
    tmp_path, monkeypatch, capsys,
):
    pytest.importorskip("mujoco")
    def model(request):
        context = _activity_prompt(request)
        if receipts := context.get("tool_results"):
            data = receipts[-1].get("data", {})
            if offer := data.get("optional_idea_arguments_to_record_this_observation"):
                return _native_project_calls([offer])
            return _say('{"action":"silence"}')
        if not context.get("active_projects"):
            return _native_project_calls([{"op": "promote_project", "title": "Patterns"}])
        game, = context["active_projects"]
        call = _look_call()
        call["function"]["arguments"] = {"view": "virtual_desk"}
        if prior := game.get("observation"):
            call["function"]["arguments"]["focus"] = prior["label"].replace("block", "cube")
        return httpx.Response(200, json={"message": {"tool_calls": [call]}})

    await _week(tmp_path, monkeypatch, httpx.MockTransport(model),
                owner=False, mujoco=True, compare_history=True)
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    revisit = next(row for row in rows if row.get("day") == 5)
    assert len(revisit["model_timing"]) == revisit["requests"]
    assert all(r["completed"] and r["elapsed_ms"] >= 0 for r in revisit["model_timing"])
    assert len(revisit["project_update_offered"]) == revisit["requests"]
    assert revisit["project_update_offered"][:2] == [True, True]
    cases = {row["history_case"]: row for row in rows if "history_case" in row}
    pairs = [row for row in rows if "same_desk_day" in row]
    assert [row["same_desk_day"] for row in pairs] == [1, 2]
    for pair in pairs:
        assert pair["same_frame"] and pair["same_request"]
        assert pair["same_results"] and pair["same_tools"]
    (target, labels), = pairs[1]["look_results"]
    assert target is None and set(labels) == {"red tape", "red key", "blue block", "yellow candy"}
    assert rows[-1]["quiet_after_tools_days"] == [1, 2, 3, 4, 5, 6, 7, 15]
    probe, = [r for r in rows if "ordinary_history_day" in r]
    assert probe["ordinary_history_day"] == 5
    assert [r["target"] for r in probe["choices"]] == [
        "original", "alternate", None, None, "alternate", "original",
    ]
    assert probe["follows_history"]
    assert [(r["control"], r["presented"]) for r in rows if "control" in r] == [
        ("paused", False), ("active", True), ("forgotten", False),
    ]
    assert rows[-1]["cohort"] == "autonomous"
    assert cases["block-3"]["confirmed_rechecks"] == ["blue block"]
    assert cases["key-15"]["confirmed_rechecks"] == ["red key"]
    for day in (3, 15):
        assert cases[f"block-{day}"]["look_results"][0][0] == "blue cube"
        assert cases[f"key-{day}"]["look_results"][0][0] == "red key"
        for name in ("empty", "forgotten"):
            assert not cases[f"{name}-{day}"]["historical_observations"]
            assert cases[f"{name}-{day}"]["look_results"][0][0] is None
    assert rows[-1]["recorded_days"] == [4, 5, 6, 7, 15]
    assert rows[-1]["confirmed_recheck_days"] == [5, 6, 7, 15]
    assert [row["other_context_changes"] for row in rows if "probe_day" in row] == [[], []]


@pytest.mark.parametrize("lab,second,reset", [
    pytest.param(False, False, False, id="False"),
    pytest.param(True, False, False, id="True"),
    pytest.param(False, True, False, id="two-projects"),
    pytest.param(True, False, True, id="observation-replaces-proposal"),
])
async def test_no_owner_week_separates_private_work_and_speech(
    tmp_path, monkeypatch, capsys, lab, second, reset,
):
    if lab:
        pytest.importorskip("mujoco")
    day = 0

    def model(request):
        nonlocal day
        body = json.loads(request.content)
        context = _activity_prompt(request)
        assert context["role"] == "initiative" and "text" not in context
        if receipts := context.get("tool_results"):
            if day in (3, 8) and receipts[-1]["name"] == "look":
                data = receipts[-1]["data"]
                update = data["optional_idea_arguments_to_record_this_observation"]
                if reset and day == 8:
                    return _native_project_calls([update])
                return _native_project_calls([{**update, "next_experiment": "Alternate colors."}])
            if day == 5:
                assert receipts[0]["ok"] and not receipts[0]["data"]["created"]
                return _say("  ")
            return _say('{"action":"silence","text":"","tool_calls":[]}')
        day += 1
        if day == 1:
            if second:
                return _native_project_calls([{
                    "op": "promote_project", "title": "Geometry", "summary": "Spot shapes.",
                }])
            return _say("Considering a new game privately.")
        if day == 2:
            return _native_project_calls([{
                "op": "promote_project", "title": "Patterns", "next_experiment": "Hide blue.",
                "on_success": {"action": "silence"},
            }])
        if day == 3:
            if lab:
                return httpx.Response(200, json={"message": {"tool_calls": [_look_call()]}})
            return _native_project_calls([{
                "op": "update_project", "project_id": game["id"],
                "expected_revision": game["revision"], "next_experiment": "Alternate colors.",
            } for game in context["active_projects"]])
        if day == 4 and reset:
            game, = context["active_projects"]
            return _native_project_calls([{
                "op": "update_project", "project_id": game["id"],
                "expected_revision": game["revision"], "summary": "Spotted a new pattern.",
            }])
        if day == 4:
            assert "speak" in {f["function"]["name"] for f in body["tools"]}
            return _invite("Want to try a pattern puzzle?")
        if day == 5:
            return _native_project_calls([{"op": "promote_project", "title": "PATTERNS"}])
        if day == 6:
            return _say("   ")
        if day == 8:
            game, = context["active_projects"]
            call = _look_call()
            call["function"]["arguments"]["focus"] = game["observation"]["label"]
            return httpx.Response(200, json={"message": {"tool_calls": [call]}})
        return _say('{"action":"silence","text":"","tool_calls":[]}')

    _, origin, timing, _ = await _week(
        tmp_path, monkeypatch, httpx.MockTransport(model), owner=False, mujoco=lab,
    )
    assert origin == "initiative" and timing == ([] if reset else [4])
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    if lab:
        views = [row for row in rows if "day" in row]
        assert [row["key_count"] for row in views] == [2, 1, 1, 0, 2, 1, 1, 2]
        assert views[2]["stored_observations"] == [["Patterns", "blue key", True]]
        assert views[3]["historical_observations"] == [["Patterns", "blue key"]]
        assert views[-1]["day"] == 15
        assert views[-1]["look_results"] == [["blue key", ["blue key"]]]
        assert rows[-1]["recorded_days"] == [3, 15]
        assert rows[-1]["recalled_days"] == [4, 5, 6, 7, 15]
        assert all(row["matches_truth"] and row["backend"] == "LabDesk" for row in views)
    second_day, = [row for row in rows if row.get("day") == 2]
    assert second_day["requests"] == 1
    assert second_day["project_results"] == ["project_created"]
    report = rows[-1]
    assert report["cohort"] == "autonomous"
    assert report["reopened_projects"] == (2 if second else 1)
    assert report["proposal_changed_days"] == [3]
    assert report["summary_changed_days"] == ([4] if reset else [])
    assert report["proposal_changes"] == (2 if second else 1)
    assert report["confirmed_recheck_days"] == ([15] if lab else [])
    work_days = ([1] if second else []) + [2, 3] + ([4] if reset else []) + ([15] if lab else [])
    assert report["private_work_days"] == work_days
    assert report["silent_without_tools_days"] == [7]
    assert report["empty_days"] == [6]
    assert report["quiet_after_tools_days"] == work_days
    assert report["empty_after_tools_days"] == [5]


@pytest.mark.parametrize("change", ["none", "timing", "reset", "pause", "manual", "forget"])
async def test_reopened_initiative_links_feedback_to_the_original_project_turn(
    tmp_path, monkeypatch, change,
):
    token, _ = _set_env_tokens(monkeypatch)
    prompts = []

    def model(request):
        prompts.append(_activity_prompt(request))
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        memory = rt.memory
        event = "a" * 64 + "rated"
        rated = memory.create_project(_ROBOT, "Riddles", source_event_id=event)
        other = memory.create_project(_ROBOT, "Patterns", source_event_id=event[:64])
        memory.record_outcome(
            _ROBOT, event_id=event, cue="game", chosen_action="speak", outcome="spoken_confirmed",
        )
        text = "Bad time" if change == "timing" else "I don't like that game."
        await post(f"{_API}/feedback", {"event_id": event, "feedback": text})
        if change == "reset":
            await post(f"{_API}/habits/reset", {})
        elif change == "pause":
            memory.update_project(_ROBOT, rated.id, rated.revision, state="paused")
        elif change == "manual":
            memory.set_habit(
                _ROBOT, "feedback_signal", {"signal": "negative", "event_id": event},
                source="operator_feedback",
            )
        elif change == "forget":
            await post(f"{_API}/forget", {"event_ids": [event]})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, _):
        await _opportunity(rt)
        projects = {p["id"]: p for p in prompts[0]["active_projects"]}
        assert "origin_turn_feedback" not in projects[other.id]
        if change in ("pause", "forget"):
            assert rated.id not in projects
        elif change == "none":
            assert projects[rated.id]["origin_turn_feedback"] == "negative"
        elif change == "timing":
            assert projects[rated.id]["origin_turn_feedback"] == "timing_negative"
        else:
            assert "origin_turn_feedback" not in projects[rated.id]


@pytest.mark.parametrize("ending", [
    "speech", "json_speech", "draft", "incomplete", "blank", "silent",
])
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
        if ending == "silent":
            return httpx.Response(200, json={"message": {"tool_calls": [
                {"function": {"name": "stay_silent", "arguments": {}}},
            ]}})
        if ending == "blank":
            return _invite(" ")
        if ending == "draft":
            return _say("Private notes.")
        action = "tool" if ending == "incomplete" else "speak"
        return _say(json.dumps({"action": action, "text": "Private notes."}))

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        state = await _opportunity(rt)
        if ending != "speech":
            assert state.last_initiative_suppression == {
                "blank": "invalid_speech_response", "silent": "model_chose_silence",
            }.get(ending, "private_draft")
            assert state.last_activity_decision == ("defer" if ending == "blank" else "tool_only")
            assert state.activity_silences == 0
            assert "Private notes" not in str(rt.memory.list_outcomes(_ROBOT))
        expected = [(_ROBOT, "Try a puzzle?")] if ending == "speech" else []
        assert rt.conversation.speaker.spoken == expected
        assert len(await projects()) == 1
        assert len(rounds) == 3 and rounds[-1] == {"speak", "stay_silent"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mujoco", action="store_true")
    parser.add_argument("--compare-history", action="store_true",
                        help="Compare changed and forgotten sightings from a spontaneous project")
    parser.add_argument("--model", help="Installed local Ollama model to compare")
    parser.add_argument("--port", type=int, default=11434, help="Local Ollama port")
    options = parser.parse_args()
    use_lab = options.mujoco or options.compare_history
    trials = [(False, _PLAYFUL), (True, _PLAYFUL)]
    if use_lab:
        trials.insert(1, (False, (
            "You are Pip, a reflective desk companion. You enjoy noticing how ordinary objects "
            "change and inventing puzzles over days. You enjoy quiet and short remarks."
        )))
    for owner, style in trials:
        with tempfile.TemporaryDirectory() as root, pytest.MonkeyPatch.context() as env:
            asyncio.run(_week(
                Path(root), env, None, owner=owner, character=style, mujoco=use_lab,
                model=options.model, port=options.port, compare_history=options.compare_history,
            ))
