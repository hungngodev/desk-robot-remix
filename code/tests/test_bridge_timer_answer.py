"""A Mac timing question cannot supply the missing task on the bridge."""

import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.multimodal import CameraFrameHub
from desk_robot.pet import PetController
from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall, VoiceSequence
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedHead, SimulatedSpeaker
from test_phase3_voice_and_initiative import _make_settings, _signed_voice_headers
from test_phase7_virtual_sessions import _open_app, _set_env_tokens


@pytest.mark.parametrize("case", ["mac-answer", "bridge-full", "bridge-answer"])
async def test_timer_question_channel(settings, case):
    ids = [r.id for r in settings.robots]
    rid = ids[0]
    store = MemoryStore(settings.memory_dir, ids)
    chat = SimulatedChat(decisions=[
        BrainDecision(action="speak", text="How long?"),
        BrainDecision(action="tool", tool_calls=(ToolCall("save", "remind", {
            "op": "create", "trigger_kind": "timer", "trigger_query": "stir the tea",
            "message": "Stir the tea.", "due_at": time.time() + 300,
        }),)),
        BrainDecision(action="silence"),
    ])
    speaker = SimulatedSpeaker(confirm_playback=True)
    pet = PetController(
        settings, heads={r: SimulatedHead(r) for r in ids}, scene=None,
        conversation=Conversation(settings, chat, speaker, memory=store), memory=store,
    )
    try:
        question = await pet.run_brain_turn(rid, InteractionTurn(
            rid, 0, "human", "Remind me in a bit to stir the tea.",
            is_directed=True, source_event_id="question",
        ))
        assert "How long" in question.text
        assert not store.list_standing_intents(rid)
        bridge = case != "mac-answer"
        words = "In five minutes."
        if case == "bridge-full":
            words = "Remind me in five minutes to stir the tea."
        turn = InteractionTurn(
            rid, 0, "human", words, is_directed=True, source_event_id="answer",
            device_session_id="head:1:1" if bridge else None,
            voice=VoiceSequence("bridge:head:synthetic:1", 1) if bridge else None,
        )
        await pet.run_brain_turn(rid, turn, session_valid=(lambda: True) if bridge else None)
        rows = store.list_standing_intents(rid)
        if case == "bridge-answer":
            assert not rows
        else:
            timer, = rows
            assert timer.source_event_id == ("answer" if bridge else "question")
            assert timer.trigger_kind == "timer" and timer.due_at - timer.created_at == 300
    finally:
        await pet.close()


@pytest.mark.parametrize("case", [
    "mac-answer", "bridge-full", "bridge-answer", "bridge-promise", "bridge-comment",
])
async def test_timer_question_through_routes(tmp_path, monkeypatch, case):
    operator, tool = _set_env_tokens(monkeypatch)
    speech = "s" * 40
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", speech)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    rid = "robot-01"
    url = f"/v1/pet/{rid}"
    auth = {"Authorization": f"Bearer {operator}"}
    question = "Remind me in a bit to stir the tea."
    words = "In five minutes."
    if case == "bridge-full":
        words = "Remind me in five minutes to stir the tea."
    proposed = []
    promise = "Okay, I'll remind you in five minutes."
    comment = "Five minutes sounds like a good break."

    def provider(request):
        assert request.url.path == "/api/chat"
        messages = json.loads(request.content)["messages"]
        ctx = json.loads(next(m["content"] for m in reversed(messages) if m["role"] == "user"))
        if ctx["text"] == question:
            decision = {"action": "speak", "text": "How long?"}
        elif case in {"bridge-promise", "bridge-comment"}:
            proposed.append(ctx["text"])
            decision = {"action": "speak", "text": promise if case == "bridge-promise" else comment}
        elif not ctx.get("tool_results"):
            proposed.append(ctx["text"])
            decision = {"action": "tool", "tool_calls": [{"name": "remind", "arguments": {
                "op": "create", "trigger_kind": "timer", "trigger_query": "stir the tea",
                "message": "Stir the tea.", "due_at": time.time() + 300,
            }}]}
        else:
            decision = {"action": "silence"}
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    speaker = SimulatedSpeaker(confirm_playback=True)
    runtime = Runtime(settings, speaker=speaker)
    async with (
        _open_app(create_app(settings, runtime=runtime)) as (rt, client),
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as model,
    ):
        rt.conversation.chat.client = model
        rt.pet.voice_monitor_ready = True
        rt.multimodal = SimpleNamespace(
            _turn_epoch={rid: 1}, hub=CameraFrameHub([rid]), close=AsyncMock(),
        )
        rt._voice_turn_generations = {rid: 1}
        rt.voice_events = SimpleNamespace(
            monitor_ready=True, _event_generation=1, bridge_session_id="timer-session",
        )
        first = await client.post(url + "/turn", headers=auth, json={
            "text": question, "event_id": "question",
        })
        assert "How long" in first.raise_for_status().json()["text"]
        assert rt.pet.turn_states[rid].timer_question.task.source_event_id == "question"
        assert not rt.memory.list_standing_intents(rid)
        payload = {"event_id": "answer", "text": words}
        if case == "mac-answer":
            reply = await client.post(url + "/turn", headers=auth, json=payload)
        else:
            body = json.dumps(payload, separators=(",", ":")).encode()
            headers = _signed_voice_headers(
                rid, "dev-01", 1, body, bridge_session_id=rt.voice_events.bridge_session_id,
                tool_token=tool, speech_token=speech, receipt_id="33" * 16,
            )
            reply = await client.post(url + "/voice-turn", headers=headers, content=body)
        assert reply.status_code == 200, reply.text
        assert reply.json()["event_id"] == "answer"
        assert len(proposed) == 1
        if case != "mac-answer":
            assert proposed == [words]
        rows = rt.memory.list_standing_intents(rid)
        if case in {"bridge-promise", "bridge-comment"}:
            assert not rows
            answer = reply.json()["text"]
            if case == "bridge-comment":
                assert answer == comment and (rid, comment) in speaker.spoken
            else:
                assert (promise in answer, (rid, promise) in speaker.spoken) == (False, False)
        elif case == "bridge-answer":
            assert not rows, [(r.source_event_id, r.trigger_kind, r.state) for r in rows]
        else:
            timer, = rows
            assert timer.source_event_id == ("question" if case == "mac-answer" else "answer")
            assert timer.trigger_kind == "timer" and timer.due_at - timer.created_at == 300
