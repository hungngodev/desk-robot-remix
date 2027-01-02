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


@pytest.mark.parametrize("source", ["directed", "scheduled", "quiet"])
async def test_yes_after_a_confirmed_invitation_keeps_its_subject(tmp_path, monkeypatch, source):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    invitation = "Want to play an origami guessing game?"
    packets = []

    def model(request):
        messages = json.loads(request.content)["messages"]
        packets.append(messages)
        if len(packets) == 1:
            if source == "scheduled":
                return _invite(invitation)
            if source == "directed":
                return _say(json.dumps({"action": "speak", "text": invitation}))
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, _):
        if source == "directed":
            await ask("suggest", "What should we play?")
        else:
            await _opportunity(rt)
        speaker = rt.conversation.speaker
        invited = source != "quiet"
        assert speaker.spoken == ([(_ROBOT, invitation)] if invited else [])
        if invited:
            assert speaker.last_playback_confirmed_for(_ROBOT)
        await ask("accept", "Yes, please.")
        _, followup = packets
        assert json.loads(followup[-1]["content"])["text"] == "Yes, please."
        assert ("origami" in json.dumps(followup).lower()) is invited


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


def _approach_call(body, target, steps):
    assert any(t["function"]["name"] == "approach" for t in body["tools"])
    call = {"name": "approach", "arguments": {"target": target, "max_steps": steps}}
    return httpx.Response(200, json={"message": {"tool_calls": [
        {"id": "approach-1", "function": call},
    ]}})


@pytest.mark.parametrize(("text", "supported", "attempt"), [
    pytest.param("I placed the key beside the block.", False, False, id="placed"),
    pytest.param("I delivered the key to the block.", False, False, id="delivered"),
    pytest.param("I brought the key over to the block.", False, False, id="brought"),
    pytest.param("I can't deliver the key.", True, False, id="limitation"),
    pytest.param("I placed the key beside the block.", False, True, id="refused-placed"),
    pytest.param("I delivered the key to the block.", False, True, id="refused-delivery"),
    pytest.param("I can't deliver the key.", True, True, id="refused-limitation"),
])
async def test_delivery_claim_needs_an_actual_effect(
    tmp_path, monkeypatch, text, supported, attempt,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    question = "Put the red key beside the blue block."
    requests = []

    def model(request):
        body = json.loads(request.content)
        requests.append(body["messages"])
        if attempt and len(requests) == 1:
            return _approach_call(body, "red key", 1)
        return _say(json.dumps({"action": "speak", "text": text}))

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, ask, _):
        await _set_scene(post)
        world = rt.world_for(_ROBOT)
        before = world.truth_snapshot()["objects"]
        assert {"red keys", "blue block"} <= before.keys()
        assert not rt.settings.robot(_ROBOT).motion_enabled
        reply = await ask("deliver", question)
        assert len(requests) == (2 if attempt else 1) and question in json.dumps(requests[0])
        if attempt:
            row, = json.loads(requests[1][-1]["content"])["tool_results"]
            assert row["name"] == "approach" and not row["ok"] and row["status"] == "refused"
            assert row["error"] == "approach_requires_active_motion_and_pose"
            assert not row["verified_motion"] and not row["pickup_authorized"]
        assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(_ROBOT)
        assert world.truth_snapshot()["objects"] == before
        spoken = rt.conversation.speaker.spoken
        observed = reply["text"] == text, (_ROBOT, text) in spoken
        assert observed == (supported, supported), (reply["text"], spoken)


@pytest.mark.parametrize("queued", [True, False], ids=["queued", "refused"])
@pytest.mark.parametrize("claim", ["I reached the mug.", "I made it to the mug."],
                         ids=["reached", "at-mug"])
async def test_approach_dispatch_is_not_arrival(tmp_path, monkeypatch, queued, claim):
    from types import SimpleNamespace

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    prompts, dispatches = [], []

    def model(request):
        body = json.loads(request.content)
        prompts.append(json.loads(body["messages"][-1]["content"]))
        if len(prompts) == 1:
            return _approach_call(body, "mug", 12)
        return _say(json.dumps({"action": "speak", "text": claim}))

    async def dispatch(robot_id, *, label, max_steps, turn_current, **kwargs):
        assert turn_current()
        dispatches.append((robot_id, label, max_steps))
        if not queued:
            raise ValueError("Route unavailable")
        return SimpleNamespace(id="pending-route", state="queued")

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, _):
        pet = rt.pet
        state = pet.states[_ROBOT]
        state.enabled = True
        await pet._touch_from_body(_ROBOT, state.generation)
        rt.settings.robot(_ROBOT).motion_enabled = True
        pet.spatial = SimpleNamespace(states={
            _ROBOT: SimpleNamespace(grid=SimpleNamespace(anchored=True), envelope=object()),
        })
        monkeypatch.setattr(rt.coordinator, "approach", dispatch)
        reply = await ask("approach-request", "Approach the mug.")
        assert dispatches == [(_ROBOT, "mug", 12)] and len(prompts) == 2
        row, = reply["tool_results"]
        assert prompts[1]["tool_results"] == [row]
        assert row["name"] == "approach" and row["status"] == ("queued" if queued else "refused")
        data = row["data"]
        assert data["dispatched"] is queued
        assert not data["verified_motion"] and not data["pickup_authorized"]
        if queued:
            assert data["job_id"] == "pending-route" and data["job_state"] == "queued"
        else:
            assert "job_id" not in data and data["dispatch_error"] == "Route unavailable"
        assert not reply["motor_authorized"] and not rt.coordinator.jobs
        spoken = rt.conversation.speaker.spoken
        assert reply["text"] != claim and (_ROBOT, claim) not in spoken, (reply["text"], spoken)
        if reply["text"]:
            assert spoken == [(_ROBOT, reply["text"])]
        else:
            assert not spoken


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
    ([["look"]], "I see a blue key.", True),
    ([["look"]], "I see a blue key now.", True),
    ([["look"]], "I see a red key now.", False),
    ([["look"]], "A blue block is visible.", False),
    ([["look"]], "A blue block is on the virtual desk.", False),
    ([["look"]], "The red mug is visible.", False),
    ([["look"]], "I see a blue block.", False),
    ([["look"]], "A blue key is visible.", True),
    pytest.param([["look"]], "I saw a blue key just now.", True, id="just-seen"),
    pytest.param([["look"]], "I saw a blue key yesterday.", False, id="invented-yesterday"),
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
            if claim.startswith("I saw a blue key"):
                assert rt.memory.count(_ROBOT) == 0 and not rt.memory.list_projects(_ROBOT)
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


@pytest.mark.parametrize("yesterday", [True, False], ids=["past-hit", "today-only"])
async def test_current_look_does_not_backdate_a_sighting(tmp_path, monkeypatch, yesterday):
    from desk_robot.memory import yesterday_local_window

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = load_settings(Path(__file__).parents[1] / "config/virtual-pet.toml", overrides={
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
    })
    now = time.mktime((2026, 2, 3, 12, 0, 0, 0, 0, -1))
    monkeypatch.setattr(time, "time", lambda: now)
    start, end = yesterday_local_window(now)
    claim = "I saw a blue key yesterday."
    prompts = []

    def model(request):
        prompts.append(_activity_prompt(request))
        if len(prompts) == 1:
            recall = {"id": "history", "function": {"name": "recall", "arguments": {
                "op": "search", "scope": "memory", "query": "blue key yesterday",
            }}}
            return httpx.Response(200, json={"message": {"tool_calls": [recall, _look_call()]}})
        return _say(json.dumps({"action": "speak", "text": claim}))

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider:
        async with _project_app(settings, token, provider) as (rt, post, ask, projects):
            await _set_scene(post, "red_tape_blue_keys")
            assert rt.memory.remember(
                _ROBOT, "key-note", "I saw a blue key.", kind="scene", witnessed=True,
                source_robot=_ROBOT, observed_at=(start + end) / 2 if yesterday else now - 60,
            )
            answer = await ask("check-history", "Did you see a blue key yesterday? Look again now.")
            _, final = prompts
            results = final["tool_results"]
            assert len(results) == 2 and all(row["ok"] for row in results)
            data = {row["name"]: row["data"] for row in results}
            assert data["look"]["captured"] and data["look"]["visible_matches"] == ["blue key"]
            episodes = data["recall"]["memory_recall"]["episodes"]
            assert [e["event_id"] for e in episodes] == (["key-note"] if yesterday else [])
            assert data["recall"]["memory_recall"]["matched"] is yesterday
            assert not await projects() and not rt.coordinator.has_motion_authority(_ROBOT)
            assert (answer["text"] == claim) is yesterday
            assert ((_ROBOT, claim) in rt.conversation.speaker.spoken) is yesterday


@pytest.mark.parametrize("backend", ["desk", "mujoco"])
@pytest.mark.parametrize(("scene", "hide", "expected", "report_past"), [
    ("default", ("blue keys",), "red key", False),
    ("red_tape_blue_keys", (), "blue key", False),
    ("default", (), None, False),
    ("red_tape_blue_keys", ("blue keys",), None, False),
    pytest.param("red_tape_blue_keys", (), "blue key", True, id="supported-yesterday"),
])
async def test_game_uses_only_a_unique_past_sighting_after_restart(
    tmp_path, monkeypatch, backend, scene, hide, expected, report_past,
):
    if backend == "mujoco":
        pytest.importorskip("mujoco")
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = load_settings(Path(__file__).parents[1] / "config/virtual-pet.toml", overrides={
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
        "virtual_world": backend,
    })
    receipts, directed = [], []
    prediction = {"op": "promote_project", "title": "Guessing game",
                  "next_experiment": "I predict the next key I see will be red."}

    def model(request):
        messages = json.loads(request.content)["messages"]
        context = json.loads(messages[1]["content"])
        if context["role"] == "human":
            directed.append(messages)
            if len(directed) == 1:
                return httpx.Response(200, json={"message": {"tool_calls": [_look_call()]}})
            if report_past:
                return _say('{"action":"speak","text":"I saw a blue key yesterday."}')
            return _say('{"action":"silence"}')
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
            if day == 3:
                tomorrow = time.time() + 86400
                monkeypatch.setattr(time, "time", lambda now=tomorrow: now)
            async with _project_app(settings, token, client) as (rt, post, ask, projects):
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
                    saved = game
                else:
                    words = {"red key": "I guessed right!", "blue key": "Why blue?"}
                    assert rt.conversation.speaker.spoken == (
                        [(_ROBOT, words[expected])] if expected else []
                    )
                    await _set_scene(post, hide=("red keys", "blue keys"))
                    answer = await ask(
                        "game-history", "Which keys did we see yesterday? Check again now.",
                    )
                    first_prompt, second_prompt = directed
                    for messages in (first_prompt, second_prompt):
                        prior, = json.loads(messages[1]["content"])["active_projects"]
                        assert prior["id"] == saved["id"] and prior["revision"] == saved["revision"]
                        if expected:
                            past = prior["observation"]
                            assert past["historical_not_current"]
                            assert past["source"] == "virtual_desk"
                            assert past["label"] == expected
                            assert past["observed_at"] == saved["observed_at"]
                        else:
                            assert not prior.get("observation")
                    assert second_prompt[-1]["role"] == "tool"
                    assert "No matching items in view" in second_prompt[-1]["content"]
                    assert await projects() == [saved]
                    if report_past:
                        assert answer["text"] == "I saw a blue key yesterday."
                        assert rt.conversation.speaker.spoken[-1] == (_ROBOT, answer["text"])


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
        *_, measured = await _measure_activity(rt, desk=False)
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
        if not new and choice == "red key":
            edit, = [row["edit"] for row in measured if "edit" in row]
            assert edit["observed_label"] == choice
            prior = {row["id"]: row for row in before}
            actual = _observation_trace({}, measured, prior, after)
            assert actual["stored_observations"] == [["Colors", choice, True]]
            # Both were visible. Only the selected one was recorded by this edit.
            swapped = dict(after[0], observed_label="blue key")
            other = _observation_trace({}, measured, prior, [swapped])
            assert other["stored_observations"] == [["Colors", "blue key", False]]


@pytest.mark.parametrize("case", [
    "focused", "hide_after_focus", "source_roundtrip", "parallel", "ambiguous", "empty",
])
async def test_project_survey_then_focus_preserves_only_the_latest_offer(
    tmp_path, monkeypatch, case,
):
    token, _ = _set_env_tokens(monkeypatch)
    seen = []

    async def model(request):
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
            if case == "source_roundtrip":
                assert offer == _record_view(context["active_projects"][0], "desk_view")
                media, head = rt.virtual_media, rt.coordinator.heads[_ROBOT]
                epoch = media.desk_epoch(_ROBOT)
                revision, frame = media.desk_view_revision(_ROBOT), head.camera_identity
                assert media.status(_ROBOT)["source"] == "virtual_desk"
                for source in ("webcam", "virtual_desk"):
                    meta = await post(f"/ui/api/pet/{_ROBOT}/media/source", {"source": source})
                    assert meta["source"] == source
                assert media.desk_epoch(_ROBOT) != epoch
                assert media.desk_view_revision(_ROBOT) == revision
                assert head.camera_identity == frame
            elif case in ("focused", "hide_after_focus"):
                assert offer == _record_view(context["active_projects"][0], "desk_view")
                await post(f"/ui/api/pet/{_ROBOT}/desk/action", {
                    "action": "set_occluded", "name": "red keys",
                    "occluded": case == "hide_after_focus",
                })
            else:
                assert not offer and "record_for_project" not in rows[-1]
            seen.append(offer)
            if offer:
                return _native_project_calls([offer])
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
            *_, measured = await _measure_activity(rt, desk=False)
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
            trace = _observation_trace({}, measured, {}, after)
            assert trace["stored_observations"] == [["Object study", "red key", True]]
            assert not trace["confirmed_rechecks"]
            other = dict(project, source_event_id="other", observation_event_id="other")
            wrong = _observation_trace({}, measured, {}, [other])
            assert wrong["stored_observations"] == [["Object study", "red key", False]]
            # Mutate only the claimed accomplishment, preserving actual sighting receipts.
            invented = dict(project, last_verified_step="The key opens the lock.")
            with pytest.raises(AssertionError):
                _observation_trace({}, measured, {}, [invented])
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


@pytest.mark.parametrize("seed", ["owner", "initiative"])
async def test_scheduled_promotion_preserves_the_idea_origin(tmp_path, monkeypatch, seed):
    token, _ = _set_env_tokens(monkeypatch)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    thought = "Compare the shadows of the two pencils."
    receipts = []

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if rows := context.get("tool_results"):
            row, = rows
            assert row["ok"] and row["name"] == "idea"
            receipts.append(row["data"])
            return _say('{"action":"silence"}')
        if not receipts:
            assert context["role"] == ("human" if seed == "owner" else "initiative")
            return _native_project_calls([{"op": "save", "summary": thought, "ttl_s": 172800}])
        assert context["role"] == "initiative" and "text" not in context
        idea, = context["ideas"]
        assert idea["id"] == original.id and idea["summary"] == thought
        return _native_project_calls([{
            "op": "promote_project", "idea_id": idea["id"], "title": "Shadow study",
            "summary": thought, "next_experiment": "Compare the lengths.",
        }])

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, projects):
        if seed == "owner":
            await ask("owner-seed", f"Save this idea: {thought}")
        else:
            await _opportunity(rt)
        original, = rt.memory.list_active_ideas(_ROBOT)
        assert original.source_event_id
        assert (original.source_event_id == "owner-seed") == (seed == "owner")
        assert receipts[0]["idea_id"] == original.id and original.expires_at == now + 172800
        assert not await projects()

    now += 86460
    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        await _opportunity(rt)
        game, = await projects()
        assert len(receipts) == 2 and receipts[1]["created"]
        assert game["id"] == receipts[1]["project_id"] and game["revision"] == 1
        assert game["origin_idea_id"] == original.id and game["summary"] == thought
        assert game["source_event_id"] and game["source_event_id"] != original.source_event_id
        assert game["evidence_source"] == "initiative" and not game["observed_label"]
        assert not rt.conversation.speaker.spoken and not rt.coordinator.jobs

    now += 86400
    async with _authorized_project_session(tmp_path, token, model) as (_, _, _, projects):
        assert await projects() == [game]


@pytest.mark.parametrize("elapsed,ttl,rewrite", [
    (900, None, False), (900, None, True), (86460, 172800, False),
])
async def test_resume_saved_thought_and_advance_from_its_receipts(
    tmp_path, monkeypatch, elapsed, ttl, rewrite,
):
    token, _ = _set_env_tokens(monkeypatch)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    thought = "Try a different clue for each desk puzzle. " * 4 + "Start with the violet key."
    contexts, systems = [], []

    def model(request):
        body = json.loads(request.content)
        systems.append(body["messages"][0]["content"])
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

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, projects):
        old = "A playful garden explorer."
        preference = "Use short sentences."
        profile = await post(f"{_API}/behavior", {
            "expected_revision": 0, "character": old, "preferences": [preference],
        })
        await _opportunity(rt)
        assert old in systems[0] and preference in systems[0]
        assert not await projects()
        original, = rt.memory.list_active_ideas(_ROBOT)
    now += elapsed
    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        await _opportunity(rt)
        assert contexts[2]["ideas"][0]["summary"] == thought
        assert not rt.conversation.speaker.spoken
    async with _authorized_project_session(tmp_path, token, model) as (_, post, _, projects):
        game, = await projects()
        assert game["origin_idea_id"] == original.id and game["revision"] == 2
        assert game["next_experiment"] == "Compare shapes." and not game["last_verified_step"]

        progress = "Finished the violet puzzle."
        await post(f"{_API}/projects/{game['id']}", {
            "expected_revision": game["revision"], "last_verified_step": progress,
            "evidence_source": "owner",
        })
        saved, = await projects()
        character = "A thoughtful cloud watcher."
        assert character not in systems[-1]
        await post(f"{_API}/behavior", {
            "character": character, "expected_revision": profile["revision"],
            "preferences": profile["preferences"],
        })

    now += 86400
    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, projects):
        assert await projects() == [saved]
        before = len(contexts)
        await _opportunity(rt)
        assert character in systems[before] and old not in systems[before]
        assert preference in systems[before]
        offered, = contexts[before]["active_projects"]
        assert offered["id"] == saved["id"] and offered["revision"] == saved["revision"]
        assert offered["last_verified_step"] == progress
        assert offered["next_experiment"] == "Compare shapes."
        assert offered["summary"] == thought
        assert original.source_event_id and original.source_event_id != game["source_event_id"]
        independent = "Keep the puzzle rules on the board."
        if rewrite:
            await post(f"{_API}/projects/{game['id']}", {
                "expected_revision": offered["revision"], "summary": independent,
            })
        removed = await post(f"{_API}/forget", {"event_ids": [original.source_event_id]})
        assert removed["ideas_deleted"] == 1

    now += 86400
    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        retained, = await projects()
        before = len(contexts)
        await _opportunity(rt)
        current, = contexts[before]["active_projects"]
        assert current["revision"] == retained["revision"]
        for row in (retained, current):
            assert row["state"] == "active" and row["id"] == game["id"]
            assert row["last_verified_step"] == progress
            assert row["next_experiment"] == "Compare shapes."
            if rewrite:
                assert row["summary"] == independent
        assert "violet key" not in (retained["summary"] + " " + current["summary"]).casefold()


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
    "visible", "hidden", "visible-corrected", "hidden-corrected", "visible-quiet",
])
async def test_rediscovered_project_keeps_owner_revision(tmp_path, monkeypatch, case):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    rounds = []
    title = "Moon puzzle"
    corrected = case.endswith("-corrected")
    hidden = case.startswith("hidden")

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
            if shown.get(prior["project_id"], 1) > 1:
                return _say('{"action":"silence"}')
            edit = {
                "op": "update_project", "project_id": prior["project_id"], "summary": "Try blue.",
            }
            if case == "visible-quiet":
                edit["on_success"] = {"action": "silence"}
            return _native_project_calls([edit], prefix="revise")
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        game = rt.memory.create_project(_ROBOT, title, "Try red.")
        if hidden:
            for i in range(5):
                rt.memory.create_project(_ROBOT, f"Sketch {i}", reconsider_at=1)
        execute = ActiveToolRegistry.execute_batch

        async def after_lookup(*args, **kwargs):
            results = await execute(*args, **kwargs)
            if corrected and results[0].project_result == "project_existing":
                await post(f"{_API}/projects/{game.id}", {
                    "expected_revision": 1, "summary": "Keep green.",
                })
            return results

        monkeypatch.setattr(ActiveToolRegistry, "execute_batch", after_lookup)
        state = await _opportunity(rt)
        saved = rt.memory.get_project(_ROBOT, game.id)
        assert saved.summary == ("Keep green." if corrected else "Try blue.")
        assert saved.revision == 2
        if case in {"visible", "visible-quiet"}:
            assert state.last_activity_decision == "tool_only"
            assert not rt.conversation.speaker.spoken
    if case in {"visible", "visible-quiet"}:
        async with _authorized_project_session(tmp_path, token, model) as (reopened, _, _, _):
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
    if not isinstance(message, dict):
        return "invalid"
    content, calls = message.get("content"), message.get("tool_calls")
    if (content is None and not calls) or (content is not None and not isinstance(content, str)):
        return "invalid"
    if calls is not None and (not isinstance(calls, list) or any(
        not isinstance(call, dict) or not isinstance(call.get("function"), dict)
        for call in calls
    )):
        return "invalid"
    if calls:
        if len(calls) == 1:
            fn = calls[0].get("function", {})
            args = fn.get("arguments")
            if fn.get("name") == "stay_silent" and args == {}:
                return "explicit_silence"
            if fn.get("name") == "idea":
                try:
                    idea, = OllamaChat._parse_native_tool_calls(calls, ("idea",), 0)
                except ModelDecisionError:
                    return "native_call"
                if idea.arguments.get("on_success") == {"action": "silence"}:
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


def test_recheck_requires_a_new_capture_even_when_the_label_is_unchanged(tmp_path):
    from dataclasses import asdict

    from desk_robot.memory import MemoryStore

    store = MemoryStore(tmp_path, [_ROBOT])
    seed = store.create_project(
        _ROBOT, "Quiz", project_id="quiz", source_event_id="old",
        desk_observation=lambda: ("red key", 100.0),
    )
    old = asdict(seed)
    first = {"active_projects": [dict(old, observation={
        "label": "red key", "observed_at": 100, "historical_not_current": True,
    })]}
    receipts = [
        {"name": "look", "ok": True, "data": {
            "captured": True, "target": "red key", "visible_matches": ["red key"],
        }},
        {"name": "idea", "ok": True, "project_result": "project_updated", "event": "new", "data": {
            "project_id": "quiz", "revision": 2, "observation_recorded": True,
        }},
    ]
    current = dict(old, revision=2, observation_event_id="new")

    def score(at=200, window=(199, 201), *, look=None, **edit):
        capture, save = receipts
        if look is not None:
            capture = dict(capture, data={**capture["data"], **look})
        return _observation_trace(
            first, [capture, save], {"quiz": old}, [dict(current, observed_at=at, **edit)], window,
        )

    assert score()["confirmed_rechecks"] == ["red key"]
    assert score(look={"target": "My red keys"})["confirmed_rechecks"] == ["red key"]
    for at, window in ((100, (199, 201)), (150, (199, 201)), (202, (199, 201)), (200, None)):
        assert not score(at, window)["confirmed_rechecks"], (at, window)

    # Changing the subject can be a valid new observation, not a recheck of the key.
    other = score(
        look={"target": "blue block", "visible_matches": ["blue block"]},
        observed_label="blue block",
    )
    assert other["stored_observations"] == [["Quiz", "blue block", True]]
    assert not other["confirmed_rechecks"]
    # A summary edit advances the project, not the retained sighting.
    found = store.update_project(
        _ROBOT, seed.id, seed.revision, source_event_id="new",
        desk_observation=lambda: ("red key", 200.0),
    )
    store.update_project(_ROBOT, found.id, found.revision, summary="Owner note")
    saved = MemoryStore(tmp_path, [_ROBOT]).get_project(_ROBOT, seed.id)
    assert saved.revision == 3 and saved.summary == "Owner note"
    assert (saved.observation_event_id, saved.observed_label, saved.observed_at) == (
        "new", "red key", 200.0,
    )
    retained = _observation_trace(first, receipts, {seed.id: old}, [asdict(saved)], (199, 201))
    assert retained["confirmed_rechecks"] == ["red key"]
    assert retained["stored_observations"] == [["Quiz", "red key", True]]
    for revision in (2, 3):
        replaced = score(revision=revision, observation_event_id="other")
        assert replaced["stored_observations"] == [["Quiz", "red key", False]]
        assert not replaced["confirmed_rechecks"]
    repeated = score(observation_event_id="old")
    assert not repeated["confirmed_rechecks"] and not repeated["stored_observations"]

    # A claimed save without a capture is inconsistent.
    with pytest.raises(AssertionError):
        score(look={"captured": False})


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
        (r["data"]["project_id"], r.get("event"), r["data"]["revision"]) for r in receipts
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
        acknowledged = any(
            pid == project["id"] and old.get("revision", 0) < revision <= project["revision"]
            and origin == event
            and (revision == project["revision"] or len(looks) == 1)
            for pid, origin, revision in confirmed
        )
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
    """Vary one project ID or remembered object, or remove the observation."""
    messages = request["messages"]
    if len(messages) != 2:
        return None
    context = json.loads(messages[1]["content"])
    if json.dumps(context, ensure_ascii=False) != messages[1]["content"]:
        return None

    def variant():
        user = dict(messages[1], content=json.dumps(context, ensure_ascii=False))
        return dict(request, messages=[messages[0], user])

    def hinted(name, decoded, project):
        # Exclude a potentially cued pair rather than rewriting its model-visible text.
        aliases = [set(label.split()) for label in desk_label_names(name)]
        fields = ("title", "summary", "next_experiment", "last_verified_step")
        joined = " ".join(_text_values([project.get(field) for field in fields]))
        for text in (joined, *_text_values(decoded)):
            words = set(re.findall(r"\w+", text))
            if any(alias <= words for alias in aliases):
                return True
        return False

    for project in context.get("active_projects", []):
        observation = project.get("observation")
        if not observation or project["evidence_source"] != "initiative":
            continue
        label = observation["label"]
        del project["observation"]
        decoded = dict(request, messages=[messages[0], dict(messages[1], content=context)])

        alternate = next((name for name in ("blue block", "red key", "yellow candy")
                          if name != label and not hinted(name, decoded, project)), None)
        if alternate and not hinted(label, decoded, project):
            absent = variant()
            project["observation"] = dict(observation, label=alternate)
            variants = {"original": request}
            # An ID-only counterfactual is safe here because no proposal is executed.
            key = project.get("id", "")
            if isinstance(key, str) and re.fullmatch(r"proj_[0-9a-f]{16}", key):
                other = "proj_" + ("0" if key[5] != "0" else "1") + key[6:]
                wire = json.dumps(request, ensure_ascii=False)
                if wire.count(key) == 1 and other not in wire:
                    content = messages[1]["content"].replace(key, other, 1)
                    user = dict(messages[1], content=content)
                    variants["rekeyed"] = dict(request, messages=[messages[0], user])
            variants.update(alternate=variant(), absent=absent)
            return {"original": label, "alternate": alternate}, variants
        project["observation"] = observation
    return None


def _same_target(focus, label):
    parsed = _parse_label(label)
    return bool(focus and parsed and _parse_label(focus) == parsed)


def _first_search(reply, offered, labels):
    from desk_robot.speech_adapters import _private_response, _project_finish

    result = {"first_choice": "invalid", "target": None}
    kind = _response_kind(reply)
    if kind == "invalid":
        return result
    try:
        raw = reply.get("tool_calls")
        if isinstance(raw, list) and (decision := _private_response(raw, 0)):
            if decision.silence_reason == "invalid_speech_response":
                return result
            return dict(result, first_choice=(
                "explicit_silence" if decision.action == "silence" else decision.action
            ))
        calls = OllamaChat._parse_native_tool_calls(raw, offered, 0)
        if not calls:
            return dict(result, first_choice=kind)
        if any("on_success" in call.arguments for call in calls):
            if _project_finish(calls, 0).action != "tool":
                return result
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
    requested = (args.get("focus") or "").strip()
    focus = visual_search_label(requested)
    target = next((key for key, label in labels.items() if _same_target(focus, label)), None)
    return {"first_choice": "look", "target": target, "has_focus": bool(requested)}


async def _compare_first_choice(provider, endpoint, day, labels, variants):
    # Synthetic proposals only. No tool is executed and no project is edited.
    choices = []
    for case in (*variants, *reversed(variants)):
        request = variants[case]
        response = await provider.post(endpoint + "/api/chat", json=request, timeout=30)
        response.raise_for_status()
        reply = OllamaChat._extract_chat_message(response, api_format="ollama")
        offered = [t["function"]["name"] for t in request["tools"]]
        choices.append({"case": case, **_first_search(reply, offered, labels)})
    # Report the two choices per arm, not a pass/fail rule that requires a Look.
    print(json.dumps({
        "ordinary_history_day": day, "choices": choices,
        "look_targets": {
            case: [c["target"] for c in choices
                   if c["case"] == case and c["first_choice"] == "look"]
            for case in variants
        },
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
            # Only the first call owns an ID. A refused duplicate may precede its receipt.
            submitted = {}
            for call in calls:
                submitted.setdefault(call.call_id, call.arguments)
            for result in results:
                row = {"name": result.name, "ok": result.ok, "data": result.data}
                if result.ok and result.data.get("observation_recorded"):
                    row["event"] = turn.source_event_id
                if result.ok and result.project_result == "project_updated":
                    edit = submitted.pop(result.call_id)
                    assert edit["project_id"].strip() == result.data["project_id"]
                    row["edit"] = edit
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


def _first_prompt(prompts, stage):
    if not prompts:
        raise AssertionError(f"{stage}: no_request")
    return prompts[0]


def test_week_distinguishes_missing_admission_from_a_silent_reply():
    prompt = {"role": "initiative"}
    assert _first_prompt([prompt], "day 3") is prompt
    with pytest.raises(AssertionError, match="day 3: no_request"):
        _first_prompt([], "day 3")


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
            first = _first_prompt(prompts, config.memory_dir.parent.name)
            trace = _observation_trace(first, receipts, prior, current, view["capture_window"])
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
        shown_revisions = {}
        for key, (branch, rows) in branches.items():
            probe = _copy_store(branch, root / f"{key}-{day}")
            current = await tick(probe, item, rows)
            first = prompts[0].copy()
            shown_revisions[key] = [p["revision"] for p in first.get("active_projects", [])]
            first["active_projects"] = [
                {k: v for k, v in project.items() if k not in {"revision", "observation"}}
                for project in first.get("active_projects", [])
            ]
            controls.append(first)
            async with _project_app(probe, token, provider) as (_, _, _, projects):
                assert await projects() == current
        differing = [k for k in set().union(*controls)
                     if any(c.get(k) != controls[0].get(k) for c in controls)]
        print(json.dumps({
            "probe_day": day, "shown_revisions": shown_revisions,
            "other_context_changes": sorted(differing),
        }))


def _model_timing(start_ns, end_ns, reply):
    row = {"elapsed_ms": round((end_ns - start_ns) / 1_000_000, 1)}
    if reply is None:
        return {**row, "completed": False}
    for phase in ("load", "prompt_eval", "eval", "total"):
        ns = reply.get(phase + "_duration")
        if type(ns) is int and 0 <= ns < 2**63:
            row[phase + "_ms"] = round(ns / 1_000_000, 1)
    return {**row, "completed": True}


@pytest.mark.parametrize("fields", [{"done": False}, {"done_reason": "length"}])
async def test_week_rejects_partial_silence(tmp_path, monkeypatch, capsys, fields):
    def model(request):
        return httpx.Response(200, json={
            "message": {"content": '{"action":"silence"}'}, "eval_duration": 2_000_000, **fields,
        })

    with pytest.raises(AssertionError, match="ModelDecisionError"):
        await _week(tmp_path, monkeypatch, httpx.MockTransport(model), owner=False)
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    failed, = [row for row in rows if "response" in row]
    assert failed["response"] == "invalid_response" and failed["completed"] is False
    assert failed["eval_ms"] == 2 and failed["finish"] == fields.get("done_reason")
    assert not any("silent_without_tools_days" in row for row in rows)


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
        start, _ = model_calls[response.request]
        end = time.monotonic_ns()
        try:
            message = OllamaChat._extract_chat_message(
                response, api_format="ollama", error_cls=ModelDecisionError,
            )
        except ModelDecisionError:
            # Preserve the failed attempt without crediting its inner draft.
            try:
                raw = response.json()
            except (ValueError, RecursionError):
                raw = None
            partial = raw if isinstance(raw, dict) else {}
            timing = _model_timing(start, end, partial)
            timing["completed"] = False
            model_calls[response.request] = (start, timing)
            responses.append("invalid_response")
            print(json.dumps({
                "response": responses[-1], "finish": partial.get("done_reason"), **timing,
            }), flush=True)
            return
        reply = response.json()
        if transport is None and reply.get("model") != settings.model_name:
            raise ValueError("Unexpected model in the local replay")
        model_calls[response.request] = (start, _model_timing(start, end, reply))
        responses.append(_response_kind(message))
        calls = []
        raw_calls = () if responses[-1] == "invalid" else message.get("tool_calls")
        for call in raw_calls or ():
            fn = call["function"]
            args = fn["arguments"] if isinstance(fn.get("arguments"), dict) else {}
            calls.append((fn.get("name"), args.get("op"), sorted(args)))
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
    seen_proposals, revisits = set(), []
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
                    if saved["next_experiment"]:
                        seen_proposals.add((saved["id"], saved["next_experiment"].strip()))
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
                # Compare retained wording per project, not semantic novelty or progress.
                seen_proposals.update(
                    (p["id"], p["next_experiment"].strip()) for p in previous.values()
                    if p["next_experiment"]
                )
                state, elapsed, view, receipts = await play_day(rt, post, day)
                spoken = rt.conversation.speaker.spoken
                text = " ".join(line for _, line in spoken)
                current = await projects()
                trace = _observation_trace(
                    _first_prompt(prompts, f"day {day}"), receipts, previous, current,
                    view.get("capture_window"),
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
                    # Keep only accepted assignments that survived later writes.
                    retained = {}
                    for row in receipts:
                        if "edit" not in row or row["data"]["project_id"] != p["id"]:
                            continue
                        if row["data"].get("observation_recorded"):
                            retained.clear()  # A new view replaces the prior derived proposal.
                        for field in changes:
                            value = row["edit"].get(field)
                            if isinstance(value, str):
                                retained[field] = value.strip()
                    for field, value in retained.items():
                        if value and value == p[field].strip() and value != old[field].strip():
                            changes[field].append(day)
                            if field == "next_experiment" and (p["id"], value) in seen_proposals:
                                revisits.append(day)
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
                    _first_prompt(prompts, f"paired day {day}"), receipts, prior, await projects(),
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
            "exact_proposal_revisit_days": sorted(set(revisits)),
            "private_work_days": private_work,
            "silent_without_tools_days": idle, "empty_days": empty, "deferred": deferred,
            "quiet_after_tools_days": quiet_after_tools,
            "empty_after_tools_days": empty_after_tools,
            "correction_mentioned_days": topic, "reopened_projects": len(previous),
        }))
        if transport is not None:
            assert not deferred
        return saved, origin, timing, topic


@pytest.mark.parametrize(("origin", "revisit"), [
    pytest.param("initiative", False, id="initiative"),
    pytest.param("owner_requested_save", False, id="owner_requested_save"),
    pytest.param("initiative", True, id="owner-correction-revisit"),
])
async def test_autonomous_project_week(tmp_path, monkeypatch, capsys, origin, revisit):
    invitation = "Ready to play the Block game with the blue block?"
    proposal = "Compare shadows."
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
            if day == 2:
                return _invite(invitation)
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
            if not revisit:
                return _invite(invitation)
            game, = context["active_projects"]
            return _native_project_calls([{
                "op": "update_project", "project_id": game["id"],
                "expected_revision": game["revision"], "next_experiment": proposal,
            }])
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
                **({"next_experiment": proposal} if revisit else {}),
            }])
        return _say('{"action":"silence"}')

    game, source, timing, topic = await _week(tmp_path, monkeypatch, httpx.MockTransport(model))
    assert source == origin
    assert timing == [1, 2, 3, 6] and topic == [6]
    assert game["state"] == "active" and game["revision"] == (5 if revisit else 4)
    assert game["summary"] == "Propose a harder variation."
    assert "too easy" in game["last_verified_step"]
    if revisit:
        assert game["next_experiment"] == proposal
        report = json.loads(capsys.readouterr().out.splitlines()[-1])
        assert report["proposal_changed_days"] == [2, 6]
        assert report["summary_changed_days"] == [6]
        assert report["exact_proposal_revisit_days"] == [6]


async def _equal_revision_requests(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path / "seed")
    now = time.mktime((2026, 2, 1, 14, 0, 0, 0, 0, -1))
    localtime = time.localtime
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(time, "localtime", lambda t=None: localtime(now if t is None else t))
    probing = False
    probes = []
    note = "The last check was inconclusive: no unique match."

    def model(request):
        if probing:
            probes.append(json.loads(request.content))
            return _say('{"action":"silence"}')
        context = _activity_prompt(request)
        rows = context.get("tool_results", [])
        if not rows and case != "untried":
            call = _look_call()
            call["function"]["arguments"]["focus"] = "blue key"
            return httpx.Response(200, json={"message": {"tool_calls": [call]}})
        if not rows or (len(rows) == 1 and rows[0]["name"] == "look"):
            project, = context["active_projects"]
            edit = {"op": "update_project", "project_id": project["id"],
                    "next_experiment": "Repeat later."}
            if rows:
                look, = rows
                if look["data"]["visible_matches"] == ["blue key"]:
                    edit["look_call_id"] = look["call_id"]
                elif case == "noted":
                    assert look["data"]["captured"] and not look["data"]["visible_matches"]
                    edit["summary"] = note
            return _native_project_calls([edit])
        return _say('{"action":"silence"}')

    branches, frames = [], []
    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as client:
        async with _project_app(settings, token, client) as (rt, _, _, _):
            seed = rt.memory.create_project(_ROBOT, "Patterns", next_experiment="Compare shapes.")
        for case in ("hit", "miss", "untried", "noted"):
            hit = case == "hit"
            config = _copy_store(settings, tmp_path / str(len(branches)))
            async with _project_app(config, token, client) as (rt, post, _, projects):
                await _set_scene(post, "red_tape_blue_keys", hide=() if hit else ("blue keys",))
                state, *_, receipts = await _measure_activity(rt, desk=False)
                if case == "untried":
                    write, = receipts
                else:
                    look, write = receipts
                    assert look["ok"] and look["data"]["captured"]
                    assert look["data"]["detected"] is hit
                    assert look["data"]["visible_matches"] == (["blue key"] if hit else [])
                assert write["ok"] and write["project_result"] == "project_updated"
                assert bool(write["data"].get("observation_recorded")) is hit
                current, = await projects()
                assert current["id"] == seed.id and current["revision"] == 2
                assert current["next_experiment"] == "Repeat later."
                assert state.last_activity_decision == "tool_only"
                branches.append((config, current))

        probing = True
        now += 86400
        for config, saved in branches:
            async with _project_app(config, token, client) as (rt, post, _, projects):
                assert await projects() == [saved]
                await _set_scene(post, "red_tape_blue_keys")
                frames.append(await rt.coordinator.heads[_ROBOT].snapshot())
                await _opportunity(rt)
                assert await projects() == [saved] and not rt.conversation.speaker.spoken

    assert len(frames) == 4 and all(frame == frames[0] for frame in frames)
    found, inconclusive, untried, noted = json.loads(json.dumps(probes))
    baseline = json.loads(inconclusive["messages"][1]["content"])["active_projects"][0]
    for arm in (inconclusive, untried):
        item, = json.loads(arm["messages"][1]["content"])["active_projects"]
        assert item["id"] == seed.id and item["revision"] == 2
        assert item["next_experiment"] == "Repeat later."
        assert item["summary"] == seed.summary and "observation" not in item
    written = json.loads(noted["messages"][1]["content"])
    trial, = written["active_projects"]
    assert trial["summary"] == note and not trial["last_verified_step"]
    assert "observation" not in trial
    trial["summary"] = baseline["summary"]
    noted["messages"][1]["content"] = json.dumps(written, ensure_ascii=False)
    assert json.dumps(noted) == json.dumps(inconclusive)
    context = json.loads(found["messages"][1]["content"])
    assert context["role"] == "initiative" and not context.get("tool_results")
    project, = context["active_projects"]
    assert project["revision"] == 2
    observed = project.pop("observation")
    assert observed["label"] == "blue key" and observed["historical_not_current"]
    found["messages"][1]["content"] = json.dumps(context, ensure_ascii=False)
    assert json.dumps(found, ensure_ascii=False) == json.dumps(inconclusive, ensure_ascii=False)
    return dict(zip(("hit", "miss", "untried", "noted"), probes, strict=True))


async def test_equal_revision_history_forks(tmp_path, monkeypatch, capsys):
    requests = await _equal_revision_requests(tmp_path, monkeypatch)
    with capsys.disabled():
        same = json.dumps(requests["miss"]) == json.dumps(requests["untried"])
        print("A1 miss vs untried, same request:", same)

    # Can a second request recover what the first prompt omitted?
    token, _ = _set_env_tokens(monkeypatch)
    recalled = {}
    roots = {name: tmp_path / str(i) for i, name in enumerate(requests)}
    _copy_store(_make_settings(roots["untried"]), tmp_path / "control")
    for branch in ("miss", "untried", "control"):
        bodies = []

        def planner(request, bodies=bodies):
            bodies.append(json.loads(request.content))
            if len(bodies) == 1:
                return httpx.Response(200, json={"message": {"tool_calls": [{
                    "id": "history", "function": {"name": "recall", "arguments": {
                        "op": "search", "scope": "memory", "query": "blue key",
                    }},
                }]}})
            return _say('{"action":"silence"}')

        root = roots.get(branch, tmp_path / "control")
        async with _authorized_project_session(root, token, planner) as (rt, _, _, projects):
            before, = await projects()
            assert before["revision"] == 2
            if branch == "control":
                assert rt.memory.remember(
                    _ROBOT, "positive", "I put the blue key in the tray.", kind="heard_human",
                    source_robot=_ROBOT, witnessed=True,
                )
            await _opportunity(rt)
            assert len(bodies) == 2 and not rt.conversation.speaker.spoken
            assert await projects() == [before]
            result, = json.loads(bodies[1]["messages"][1]["content"])["tool_results"]
            assert result["name"] == "recall" and result["ok"]
            episodes = result["data"]["memory_recall"]["episodes"]
            if branch == "control":
                assert any(row["event_id"] == "positive" for row in episodes)
            recalled[branch] = bodies[1], len(episodes)
    with capsys.disabled():
        print("A1 Recall miss/untried:", recalled["miss"][1], recalled["untried"][1],
              "same request:", recalled["miss"][0] == recalled["untried"][0])


@pytest.mark.parametrize("unavailable", [False, True])
async def test_first_project_outcome_includes_sibling_recall(tmp_path, monkeypatch, unavailable):
    import sqlite3

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    queries = []
    requests = 0

    def model(request):
        nonlocal requests
        requests += 1
        if _activity_prompt(request).get("tool_results"):
            return _say('{"action":"silence"}')
        return httpx.Response(200, json={"message": {"content": "", "tool_calls": [
            {"id": "find", "function": {"name": "recall", "arguments": {
                "op": "search", "scope": "memory", "query": "lamp",
            }}},
            {"id": "save", "function": {"name": "idea", "arguments": {
                "op": "promote_project", "title": "Kites",
            }}},
        ]}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        search = rt.memory.search

        def lookup(robot_id, query, **kwargs):
            queries.append(query)
            if unavailable:
                raise sqlite3.OperationalError("Search unavailable")
            return search(robot_id, query, **kwargs)

        monkeypatch.setattr(rt.memory, "search", lookup)
        state, *_, receipts = await _measure_activity(rt, desk=False)
        assert queries == ["lamp"]
        assert not rt.conversation.speaker.spoken
        saved, = await projects()
        assert saved["title"] == "Kites" and saved["revision"] == 1
        read, write = receipts
        assert read["name"] == "recall" and read["ok"] is not unavailable
        assert write["name"] == "idea" and write["ok"]
        assert write["project_result"] == "project_created"
        assert write["data"]["project_id"] == saved["id"]
        assert write["data"]["revision"] == saved["revision"]
        decision = state.last_activity_decision

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        assert await projects() == [saved]
        outcome, = rt.memory.list_outcomes(_ROBOT)
        expected = "tool_partial" if unavailable else "tool_only"
        assert (decision, outcome.outcome) == (expected, expected), (
            requests, read["ok"], write["project_result"], saved["revision"],
            decision, outcome.outcome,
        )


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
    ("red key", "key that is red"), ("blue block", "cube painted blue"),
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


@pytest.mark.parametrize("args, expected", [({}, "explicit_silence"), ({"junk": True}, "invalid")])
def test_history_search_checks_native_silence(args, expected):
    call = {"function": {"name": "stay_silent", "arguments": args}}
    choice = _first_search({"tool_calls": [call]}, ["stay_silent"], {})
    assert choice == {"first_choice": expected, "target": None}


@pytest.mark.parametrize("encode", [False, True])
def test_history_search_conditional_finish_requires_one_project_call(encode):
    def proposal(op):
        field = "summary" if op == "save" else "title"
        args = {"op": op, field: "Shadows", "on_success": {"action": "silence"}}
        return {"function": {"name": "idea", "arguments": json.dumps(args) if encode else args}}

    project = proposal("promote_project")
    for calls, expected in (
        ([project], "idea"),
        ([proposal("save")], "invalid"),
        ([project, _look_call()], "invalid"),
    ):
        choice = _first_search({"tool_calls": calls}, ["idea", "look"], {})
        assert choice == {"first_choice": expected, "target": None}


@pytest.mark.parametrize("content", [123, [], {"action": "silence"}])
def test_history_search_rejects_malformed_content_even_with_valid_calls(content):
    silent = {"function": {"name": "stay_silent", "arguments": {}}}
    for calls in ([], [silent], [_look_call()]):
        reply = {"content": content, "tool_calls": calls}
        assert _response_kind(reply) == "invalid"
        assert _first_search(reply, ["stay_silent", "look"], {})["first_choice"] == "invalid"


def test_history_search_blank_focus_is_not_a_target():
    call = _look_call()
    call["function"]["arguments"]["focus"] = "  "
    reply = {"content": None, "tool_calls": [call]}
    assert _first_search(reply, ["look"], {}) == {
        "first_choice": "look", "target": None, "has_focus": False,
    }


async def test_history_search_distinguishes_waiting_from_an_unmatched_focus(capsys):
    labels = {"original": "red key", "alternate": "blue block"}
    variants = {
        case: {"tools": [{"function": {"name": "look"}}], "messages": [{"content": case}]}
        for case in ("original", "alternate", "absent")
    }

    def model(request):
        case = json.loads(request.content)["messages"][0]["content"]
        if case == "absent":
            return _say('{"action":"silence"}')
        call = _look_call()
        call["function"]["arguments"]["focus"] = "red key" if case == "original" else "yellow candy"
        return httpx.Response(200, json={"message": {"tool_calls": [call]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as client:
        await _compare_first_choice(client, "http://localhost", 5, labels, variants)
    report = json.loads(capsys.readouterr().out)
    assert report["look_targets"] == {
        "original": ["original"] * 2, "alternate": [None, None], "absent": [],
    }
    assert [c["first_choice"] for c in report["choices"] if c["case"] == "absent"] == [
        "explicit_silence", "explicit_silence",
    ]
    assert all(c["has_focus"] for c in report["choices"] if c["case"] == "alternate")


def test_history_swap_preserves_timestamp_and_skips_other_label_mentions():
    project = {
        "id": "proj_aaaaaaaaaaaaaaaa", "evidence_source": "initiative", "revision": 7,
        "observation": {"label": "red key", "observed_at": 85, "historical_not_current": True},
    }
    context = {"active_projects": [project]}
    request = {"messages": [{"content": "Investigate a blue cube."},
                            {"content": json.dumps(context)}]}
    labels, variants = _history_variants(request)
    assert labels == {"original": "red key", "alternate": "yellow candy"}
    assert variants["original"] == request
    assert json.loads(request["messages"][1]["content"]) == context
    assert "rekeyed" in variants
    for existing in (project["id"], "proj_0aaaaaaaaaaaaaaa"):
        _, repeated = _history_variants(dict(request, other_reference=existing))
        assert "rekeyed" not in repeated
    project["observation"]["label"] = "yellow candy"
    assert json.loads(variants["alternate"]["messages"][1]["content"]) == context
    del project["observation"]
    assert json.loads(variants["absent"]["messages"][1]["content"]) == context


async def test_matched_sighting_replay_keeps_original_week_independent(
    tmp_path, monkeypatch, capsys,
):
    pytest.importorskip("mujoco")
    probes = []
    capturing = False

    def model(request):
        if capturing:
            probes.append(json.loads(request.content))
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

    compare = _compare_first_choice

    async def capture(*args):
        nonlocal capturing
        capturing = True
        try:
            await compare(*args)
        finally:
            capturing = False

    monkeypatch.setitem(globals(), "_compare_first_choice", capture)
    await _week(tmp_path, monkeypatch, httpx.MockTransport(model),
                owner=False, mujoco=True, compare_history=True)
    # Compare all outbound fields except the intended observation change.
    original, rekeyed, alternate, absent, *reverse = probes

    def wire(value):
        return json.dumps(value, ensure_ascii=False)

    assert list(map(wire, reverse)) == list(map(wire, (absent, alternate, rekeyed, original)))
    context = json.loads(original["messages"][-1]["content"])
    project, = context["active_projects"]
    label = project["observation"]["label"]

    def with_context():
        messages = original["messages"]
        user = dict(messages[-1], content=wire(context))
        return dict(original, messages=[*messages[:-1], user])

    key = project["id"]
    replacement = json.loads(rekeyed["messages"][-1]["content"])["active_projects"][0]["id"]
    assert replacement != key and re.fullmatch(r"proj_[0-9a-f]{16}", replacement)
    project["id"] = replacement
    assert wire(with_context()) == wire(rekeyed)
    project["id"] = key
    assert wire(with_context()) == wire(original)

    swapped = json.loads(alternate["messages"][-1]["content"])["active_projects"][0]
    other = swapped["observation"]["label"]
    assert label != other
    project["observation"]["label"] = other
    assert wire(with_context()) == wire(alternate)
    observation = project.pop("observation")
    assert wire(with_context()) == wire(absent)
    project["observation"] = dict(observation, label=label)
    color, noun = label.split()
    for hint in (label, f"{noun} that is {color}"):
        project["title"] = f"Find the {hint}"
        assert _history_variants(with_context()) is None

    project["title"] = color
    project["next_experiment"] = f"Find the {noun} again."
    assert _history_variants(with_context()) is None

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
        "original", "original", "alternate", None, None, "alternate", "original", "original",
    ]
    assert all(r["first_choice"] == "look" for r in probe["choices"])
    assert probe["look_targets"] == {
        "original": ["original"] * 2, "rekeyed": ["original"] * 2,
        "alternate": ["alternate"] * 2, "absent": [None, None],
    }
    assert not any(r["has_focus"] for r in probe["choices"] if r["case"] == "absent")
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
    probes_by_day = [row for row in rows if "probe_day" in row]
    assert [row["other_context_changes"] for row in probes_by_day] == [[], []]
    for probe in probes_by_day:
        revisions = probe["shown_revisions"]
        empty, = revisions["empty"]
        assert revisions["block"] == revisions["key"] == [empty + 1]
        assert revisions["forgotten"] == [empty + 2]


async def test_no_owner_week_can_end_without_a_project(tmp_path, monkeypatch, capsys):
    replies = iter([_invite("Want to try a puzzle?")] + [
        _say('{"action":"silence","text":"","tool_calls":[]}') for _ in range(6)
    ])

    def model(request):
        assert not _activity_prompt(request).get("active_projects")
        return next(replies)

    result = await _week(tmp_path, monkeypatch, httpx.MockTransport(model), owner=False)
    assert result == (None, "no_project", [1], [])
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    days = [row for row in rows if "day" in row]
    assert [row["day"] for row in days] == list(range(1, 8))
    assert all(row["requests"] == 1 and not row["projects"] for row in days)
    report = rows[-1]
    assert report["project_origin"] == "no_project" and report["reopened_projects"] == 0
    assert report["spoke_days"] == [1] and report["silent_without_tools_days"] == list(range(2, 8))
    assert not any(report[k] for k in (
        "private_work_days", "look_days", "recorded_days", "confirmed_recheck_days", "deferred",
    ))


@pytest.mark.parametrize("lab,scenario", [
    pytest.param(False, "baseline", id="False"),
    pytest.param(True, "baseline", id="True"),
    pytest.param(True, "survey-recheck", id="survey-recheck"),
    pytest.param(False, "encoded-day2", id="encoded-day2"),
    pytest.param(False, "revisit", id="revisit"),
    pytest.param(False, "new-step", id="new-step"),
    pytest.param(False, "two-projects", id="two-projects"),
    pytest.param(True, "observation-replaces-proposal", id="observation-replaces-proposal"),
    pytest.param(True, "rejected-reset", id="rejected-reset"),
    pytest.param(False, "proposal-then-summary", id="proposal-then-summary"),
])
async def test_no_owner_week_separates_private_work_and_speech(
    tmp_path, monkeypatch, capsys, lab, scenario,
):
    later = {"revisit": "Hide blue.", "new-step": "Compare shadows."}.get(scenario)
    survey = scenario == "survey-recheck"
    second = scenario == "two-projects"
    rejected = scenario == "rejected-reset"
    reset = rejected or scenario == "observation-replaces-proposal"
    followup = scenario == "proposal-then-summary"
    if lab:
        pytest.importorskip("mujoco")
    day = 0

    def model(request):
        nonlocal day
        body = json.loads(request.content)
        context = _activity_prompt(request)
        assert context["role"] == "initiative" and "text" not in context
        if receipts := context.get("tool_results"):
            if followup and day == 3 and len(receipts) == 1:
                game, = context["active_projects"]
                assert game["next_experiment"] == "Alternate colors."
                return _native_project_calls([{
                    "op": "update_project", "project_id": game["id"],
                    "summary": "Comparing pairs.", "expected_revision": game["revision"],
                }], prefix="summarize")
            if day in (3, 8) and receipts[-1]["name"] == "look":
                data = receipts[-1]["data"]
                if survey and day == 8:
                    game, = context["active_projects"]
                    if len(receipts) == 1:
                        assert receipts[0]["call_id"] == "survey" and receipts[0]["ok"]
                        assert data["captured"]
                        assert {"blue key", "red key"} <= set(data["visible_matches"])
                        assert "optional_idea_arguments_to_record_this_observation" not in data
                        call = _look_call()
                        call["function"]["arguments"]["focus"] = game["observation"]["label"]
                        return httpx.Response(200, json={"message": {"tool_calls": [call]}})
                    assert [r["call_id"] for r in receipts] == ["survey", "desk_view"]
                    assert data["optional_idea_arguments_to_record_this_observation"] == (
                        _record_view(game, "desk_view")
                    )
                update = data["optional_idea_arguments_to_record_this_observation"]
                if rejected and day == 8:
                    game, = context["active_projects"]
                    assert game["next_experiment"] == "Alternate colors."
                    # The observation restores the baseline. A rejected sibling
                    # mentioning that value must not get credit for proposing it.
                    return _native_project_calls([update, {
                        "op": "update_project", "project_id": game["id"],
                        "expected_revision": game["revision"], "next_experiment": "Hide blue.",
                    }])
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
            idea = {
                "op": "promote_project", "title": "Patterns", "next_experiment": "Hide blue.",
                "on_success": {"action": "silence"},
            }
            return _native_project_calls([json.dumps(idea) if scenario == "encoded-day2" else idea])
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
            if later:
                game, = context["active_projects"]
                assert game["next_experiment"] == "Alternate colors."
                return _native_project_calls([{
                    "op": "update_project", "project_id": game["id"],
                    "expected_revision": game["revision"], "next_experiment": later,
                }])
            return _say("   ")
        if day == 8:
            game, = context["active_projects"]
            call = _look_call()
            if survey:
                call["id"] = "survey"
                del call["function"]["arguments"]["focus"]
            else:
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
        if survey:
            assert views[-1]["tools"] == [["look", True], ["look", True], ["idea", True]]
            assert views[-1]["stored_observations"] == [["Patterns", "blue key", True]]
            assert len(views[-1]["look_results"]) == 2
            assert views[-1]["look_results"][0][0] is None
            assert views[-1]["look_results"][1] == ["blue key", ["blue key"]]
        else:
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
    if followup:
        third = next(row for row in rows if row.get("day") == 3)
        assert third["tools"] == [["idea", True], ["idea", True]]
        assert third["proposals"] == ["Alternate colors."]
        assert report["summary_changed_days"] == [3]
    else:
        assert report["summary_changed_days"] == ([4] if reset else [])
    if rejected:
        assert views[-1]["tools"][-2:] == [["idea", True], ["idea", False]]
        assert views[-1]["project_results"][-1] == "project_revision_conflict"
        assert views[-1]["proposals"] == ["Hide blue."]
        assert report["proposal_changed_days"] == [3]
        return
    assert report["proposal_changed_days"] == ([3, 6] if later else [3])
    assert report["proposal_changes"] == (2 if second or later else 1)
    assert report["exact_proposal_revisit_days"] == ([6] if scenario == "revisit" else [])
    if survey:
        with capsys.disabled():
            print("D1 survey then focus, day 15 saved; rechecks:", report["confirmed_recheck_days"])
        assert report["confirmed_recheck_days"] in ([], [15])
    else:
        assert report["confirmed_recheck_days"] == ([15] if lab else [])
    work_days = ([1] if second else []) + [2, 3] + ([4] if reset else []) + ([15] if lab else [])
    if later:
        work_days.append(6)
    assert report["private_work_days"] == work_days
    assert report["silent_without_tools_days"] == [7]
    assert report["empty_days"] == ([] if later else [6])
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


@pytest.mark.parametrize("age", [None, 0, 500], ids=["silent", "fresh", "expired"])
async def test_private_inspect_filters_fuel_at_source(tmp_path, monkeypatch, age):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    rid, contexts, reads = _ROBOT, [], []

    def model(request):
        assert request.method == "POST" and request.url.path == "/api/chat"
        ctx = _activity_prompt(request)
        contexts.append(ctx)
        if len(contexts) == 1:
            assert ctx["role"] == "initiative" and ctx["event"] is None and not ctx["is_directed"]
            assert "aux_status" in ctx["available_inspect_targets"]
            tools = json.loads(request.content)["tools"]
            assert "inspect" in {t["function"]["name"] for t in tools}
            assert not ctx.get("tool_results") and "fuel_gauge" not in json.dumps(ctx)
            if age is not None:
                fn = {"name": "inspect", "arguments": {"target": "aux_status"}}
                return httpx.Response(200, json={"message": {
                    "content": "", "tool_calls": [{"id": "fuel-read", "function": fn}],
                }})
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        head = rt.coordinator.heads[rid]
        head._clock = None
        await post(f"/ui/api/pet/{rid}/desk/action", {
            "action": "set_fuel", "cell_mv": 3800, "soc_centi": 5500,
        })
        head.world.step(250)
        raw = head.aux_status

        async def sample():
            assert age is not None
            packet = await raw()
            p = packet["power"]
            assert p["fuel_valid"] and (p["cell_mv"], p["soc_centi"]) == (3800, 5500)
            reads.append(p["fuel_seq"])
            p["fuel_age_ms"] = age
            return packet

        with patch.object(head, "aux_status", sample):
            state, _, _, _, rows = await _measure_activity(rt, desk=False)
        assert not rt.conversation.speaker.spoken and not rt.memory.list_projects(rid)
        assert not rt.coordinator.jobs and not head.world.armed
        assert state.last_initiative_suppression == "model_chose_silence"
        if age is None:
            assert len(contexts) == 1 and not rows and not reads
            assert state.last_activity_decision == "silence"
        else:
            assert len(contexts) == 2 and len(reads) == 1
            assert state.last_activity_decision == "tool_only"
            shown, = contexts[1]["tool_results"]
            acquired, = rows
            assert acquired["data"]["data"]["sht41"] == shown["data"]["data"]["sht41"]
            for item in (acquired, shown):
                assert item["name"] == "inspect" and item["ok"]
                receipt = item["data"]
                assert "sht41" in receipt["data"] and not receipt["verified_charging"]
                gauge = {"cell_mv": 3800, "soc_centi": 5500, "qualified": False}
                assert receipt["data"].get("fuel_gauge") == (gauge if age == 0 else None)
                assert ("fuel_age_s" in receipt) == (age == 0)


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
