"""A Mac timing question cannot supply the missing task on the bridge."""

import time

import pytest
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.pet import PetController
from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall, VoiceSequence
from desk_robot.simulator import SimulatedChat, SimulatedHead, SimulatedSpeaker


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
