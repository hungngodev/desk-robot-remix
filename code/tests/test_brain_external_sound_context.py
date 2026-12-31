"""A reported clap or whistle is neither live microphone audio nor dialogue."""

import time
from unittest.mock import patch

import pytest
from desk_robot.brain_arbiter import PRIORITY_HUMAN_SPEECH
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.pet import PetController
from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall
from desk_robot.simulator import SimulatedHead, SimulatedScene, SimulatedSpeaker
from desk_robot.vision import SceneChange


async def test_directed_turn_keeps_sound_report_source_and_original_age(settings, tmp_path):
    robot = settings.robots[0].id
    memory = MemoryStore(tmp_path, [robot])
    contexts = []

    class Chat:
        async def decide(self, context, tools, *, turn_generation=0):
            contexts.append(context)
            return BrainDecision(action="silence", turn_generation=turn_generation)

    conversation = Conversation(settings, Chat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(
        settings, {robot: SimulatedHead(robot)}, conversation, memory, SimulatedScene(),
    )
    state = pet.states[robot]
    state.enabled = True
    pet.voice_monitor_ready = False  # Reports don't require live microphone access.

    async def ask():
        await pet.run_brain_turn(robot, InteractionTurn(
            robot, 0, "human", "What sound is happening now?",
            priority=PRIORITY_HUMAN_SPEECH, is_directed=True,
            source_event_id=f"sound-query-{len(contexts)}",
        ))
        return contexts[-1]["observations"]

    try:
        at = time.monotonic()
        with (
            patch("desk_robot.pet.time", wraps=time) as clock,
            patch("desk_robot.sleep_clock.time", clock),
            patch("desk_robot.pet.continuous_monotonic", return_value=at) as continuous,
            patch("desk_robot.sleep_clock.continuous_monotonic", continuous),
        ):
            clock.monotonic.return_value = at
            await pet.observe_sound_event(robot, "whistle", description="A short whistle.")
            clock.monotonic.return_value = continuous.return_value = at + 1
            fresh = await ask()
            assert fresh["external_sound_report"] == {
                "kind": "whistle", "description": "A short whistle.", "receipt_age_s": 1.0,
            }
            assert "last_event" not in fresh and "latest_change" not in fresh
            assert pet.state_snapshot(robot).last_event == "A short whistle."
            assert pet.status(robot)["last_event"] == "A short whistle."

            # Laptop sleep expires the report even though its awake clock advances little.
            continuous.return_value += pet.max_observation_age + 1
            expired = await ask()
            assert not {"external_sound_report", "latest_change", "last_event"} & expired.keys()
            assert all("whistle" not in msg["content"] for msg in conversation.histories[robot])

            # One current clock cannot establish whether the laptop slept since admission.
            await pet.observe_sound_event(robot, "sound_clap", received_at=clock.monotonic())
            assert "external_sound_report" not in await ask()

            # An unrelated event survives even if the previous report finishes storage later.
            state.last_event = "Touch on shell."
            state.last_change = SceneChange("whistle", "A short whistle.", 1.0)
            other = await ask()
            assert other["last_event"] == "Touch on shell."
            assert "latest_change" not in other and "external_sound_report" not in other
    finally:
        await pet.close()


async def test_camera_checkpoint_preserves_scope_and_receipt_order(settings, tmp_path):
    rid = settings.robots[0].id
    memory = MemoryStore(tmp_path, [rid])
    chat = Conversation(settings, object(), SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, {rid: SimulatedHead(rid)}, chat, memory, SimulatedScene())
    state = pet.states[rid]
    state.enabled = True
    pet.voice_monitor_ready = False
    now = time.monotonic()

    def offer(name, age):
        pet._consider_speech(
            rid, SceneChange("object", name, 0.97), state.generation, camera_derived=True,
            received_at=now - age, received_continuous_at=now - age,
        )

    def facts(local=True):
        return pet.build_working_context(rid, include_private=local)["observations"]

    try:
        with (
            patch("desk_robot.pet.time", wraps=time) as clock,
            patch("desk_robot.sleep_clock.time", clock),
            patch("desk_robot.pet.continuous_monotonic", return_value=now) as awake,
            patch("desk_robot.sleep_clock.continuous_monotonic", awake),
        ):
            clock.monotonic.return_value = now
            offer("red keys", 0.1)
            assert state.scene_checkpoint is not None, state.last_initiative_suppression
            offer("old keys", 0.4)
            state.last_event = SceneChange("object", "old keys", 0.97)
            assert facts()["latest_change"]["description"] == "red keys"
            assert facts()["latest_change"]["source"] == "simulation"
            assert facts()["latest_change"]["age_ms"] == 100
            assert "last_event" not in facts()
            assert "latest_change" not in facts(False)
            awake.return_value += pet.max_observation_age + 1
            assert "latest_change" not in facts()
            offer("very late", 2 * pet.max_observation_age)
            assert "latest_change" not in facts()
    finally:
        await pet.close()


@pytest.mark.parametrize("stage", ["current", "planner", "after_face"])
async def test_camera_checkpoint_cannot_authorize_writes_after_regrant(settings, tmp_path, stage):
    rid = settings.robots[0].id
    settings.voice_vision_tools_enabled = True
    memory = MemoryStore(tmp_path, [rid])
    speaker = SimulatedSpeaker()
    calls = []

    def regrant():
        settings.voice_vision_tools_enabled = False
        settings.voice_vision_tools_enabled = True

    class Head(SimulatedHead):
        async def face_event(self, event):
            result = await super().face_event(event)
            if stage == "after_face" and event == "mood:happy":
                regrant()
            return result

    class Chat:
        async def decide(self, context, tools, *, turn_generation):
            calls.append(context)
            if len(calls) > 1:
                return BrainDecision(action="speak", text="I saved the red keys.")
            assert context["observations"]["latest_change"]["description"] == "red keys"
            if stage == "planner":
                regrant()
            return BrainDecision(action="tool", active_target="red keys", tool_calls=(
                ToolCall("face", "express", {"mood": "happy", "style_update": {
                    "resting_mood": "happy",
                }}),
                ToolCall("write", "idea", {"summary": "red keys"}),
            ))

    head = Head(rid)
    chat = Conversation(settings, Chat(), speaker, memory=memory)
    pet = PetController(settings, {rid: head}, chat, memory, SimulatedScene())
    state = pet.states[rid]
    state.enabled = True
    pet.voice_monitor_ready = False
    turn = InteractionTurn(
        rid, 0, "human", "Save what you saw.", is_directed=True, source_event_id="snapshot",
    )
    try:
        pet._consider_speech(
            rid, SceneChange("object", "red keys", 0.97), state.generation, camera_derived=True,
        )
        old_style = head.expression_style
        result = await pet.run_brain_turn(rid, turn)
        saved = [idea.summary for idea in memory.list_active_ideas(rid)]
        assert saved == (["red keys"] if stage == "current" else [])
        assert (("mood:happy" in [e for e, _ in head.face_events]) == (stage != "planner"))
        assert (head.expression_style != old_style) == (stage == "current")
        if stage == "current":
            assert result.text == "I saved the red keys."
            regrant()
        else:
            assert len(calls) == 1 and not speaker.spoken
            assert result.action == "silence" and not result.tool_results
            assert pet.turn_states[rid].active_target is None
        replay = await pet.run_brain_turn(rid, turn)
        assert replay.action == "silence" and not replay.text and not replay.tool_results
    finally:
        await pet.close()
