"""End-to-end tests for the single-pet unified brain loop, barge-in, and privacy fence.

All tests are deterministic and avoid wall-clock sleeps (using asyncio events and
explicit timestamps).
"""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest
from desk_robot.brain_arbiter import (
    PRIORITY_HUMAN_SPEECH,
    PRIORITY_INITIATIVE,
    PRIORITY_STOP,
    PRIORITY_TOOL_REPLY,
)
from desk_robot.config import DEFAULT_MODEL_ENDPOINT_URL, load_settings
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.proactive_brain import (
    ACTIVE_TOOLS,
    PRIVATE_CONTEXT_KEYS,
    PRIVATE_HISTORY_MARKERS,
    ActiveToolRegistry,
    BrainDecision,
    InteractionTurn,
    TargetReference,
    ToolCall,
    ToolResult,
    TurnState,
    redact_context_for_endpoint,
)
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from standing_cue_fixture import match_stored_standing_cue, seed_witness


def _make_settings(tmp_path, *, endpoint_url: str | None = None, api_format: str = "ollama"):
    overrides: dict[str, object] = {
        "memory_dir": tmp_path / "memory",
        "trials_file": tmp_path / "physical-trials.csv",
        "model_api_format": api_format,
    }
    if endpoint_url is not None:
        overrides["model_endpoint_url"] = endpoint_url
    from pathlib import Path

    cfg = Path(__file__).resolve().parents[1] / "config" / "simulation.toml"
    return load_settings(cfg, overrides=overrides)


@pytest.mark.asyncio
async def test_red_keys_live_correction_barge_in_cancels_stale_tool_and_preserves_target(tmp_path):
    """Full 'red keys' scenario: recall -> barge-in -> cancel -> look + bounded approach."""
    store = MemoryStore(tmp_path / "memory", ["robot-01"])
    store.remember(
        "robot-01",
        "keys_old",
        "Observed keys near the mug on the desk",
        kind="vision_event",
        source_robot="robot-01",
        witnessed=True,
        confidence=0.8,
    )

    turn_state = TurnState()
    gen_q = turn_state.advance(
        priority=PRIORITY_HUMAN_SPEECH, active_target=TargetReference("keys", "fixture-target"),
    )
    assert gen_q.value == 1
    assert gen_q.active_target == "keys"

    started_slow = asyncio.Event()
    cancelled_slow = asyncio.Event()
    release_slow = asyncio.Event()
    audio_cut = asyncio.Event()

    async def slow_recall(call: ToolCall, turn: InteractionTurn):
        started_slow.set()
        try:
            await release_slow.wait()
        except asyncio.CancelledError:
            cancelled_slow.set()
            raise
        return {"memories": [m.summary for m in store.search("robot-01", "keys")]}

    async def fast_look(call: ToolCall, turn: InteractionTurn):
        return {"scene": "red keys beside the keyboard", "target": turn.active_target}

    async def bounded_approach(call: ToolCall, turn: InteractionTurn):
        return {
            "target": turn.active_target,
            "step_mm": 60,
            "bounded": True,
            "pickup_authorized": False,
        }

    registry = ActiveToolRegistry({
        "recall": slow_recall,
        "look": fast_look,
        "approach": bounded_approach,
    })

    stale_turn = InteractionTurn(
        robot_id="robot-01",
        turn_generation=gen_q.value,
        role="human",
        text="Where are my keys?",
        priority=PRIORITY_HUMAN_SPEECH,
        active_target="keys",
        is_directed=True,
    )
    slow_call = ToolCall(
        call_id="c-recall-1",
        name="recall",
        arguments={"query": "keys"},
        turn_generation=gen_q.value,
    )
    slow_task = asyncio.create_task(
        registry._run_one(
            slow_call,
            stale_turn,
            turn_state,
            endpoint_url=DEFAULT_MODEL_ENDPOINT_URL,
            motion_ready=False,
        )
    )
    turn_state.register_task(slow_call.call_id, slow_task)
    await started_slow.wait()

    # Human cuts in mid-answer: "No, the red ones. Can you get a closer look?"
    gen_cut = turn_state.on_human_speech_onset()
    audio_cut.set()
    assert audio_cut.is_set()
    assert gen_cut.value == gen_q.value + 1
    assert gen_cut.active_target == "keys"

    with pytest.raises(asyncio.CancelledError):
        await slow_task
    assert cancelled_slow.is_set()

    # Even if a late ToolResult from the superseded generation arrives, it is discarded.
    late_result = ToolResult(
        call_id=slow_call.call_id,
        name="recall",
        turn_generation=gen_q.value,
        ok=True,
        data={"memories": ["stale blue keys"]},
    )
    assert turn_state.accept_result(late_result) is False

    # Follow-up turn inspects and approaches boundedly with pickup strictly unauthorized.
    followup_turn = InteractionTurn(
        robot_id="robot-01",
        turn_generation=gen_cut.value,
        role="human",
        text="No, the red ones. Can you get a closer look?",
        priority=PRIORITY_HUMAN_SPEECH,
        active_target="keys",
        is_directed=True,
    )
    results = await registry.execute_batch(
        [
            ToolCall("c-look-2", "look", {"focus": "red keys"}, gen_cut.value),
            ToolCall("c-approach-2", "approach", {"target": "red keys"}, gen_cut.value),
        ],
        followup_turn,
        turn_state,
        endpoint_url=DEFAULT_MODEL_ENDPOINT_URL,
        motion_ready=True,
    )
    by_name = {r.name: r for r in results}
    assert by_name["look"].ok is True
    assert by_name["approach"].ok is True
    assert by_name["approach"].pickup_authorized is False
    assert by_name["approach"].data["pickup_authorized"] is False
    assert by_name["approach"].verified_motion is False
    assert turn_state.accept_result(by_name["look"]) is True
    assert turn_state.accept_result(by_name["approach"]) is True

    # Approach is refused when motion_ready=False.
    blocked = await registry.execute_batch(
        [ToolCall("c-approach-blocked", "approach", {"target": "red keys"}, gen_cut.value)],
        followup_turn,
        turn_state,
        endpoint_url=DEFAULT_MODEL_ENDPOINT_URL,
        motion_ready=False,
    )
    assert blocked[0].ok is False
    assert blocked[0].error == "approach_requires_active_motion_and_pose"
    assert blocked[0].pickup_authorized is False


@pytest.mark.asyncio
async def test_cage_free_remarks_voluntary_silence_and_timed_quiet(tmp_path):
    """Empty preferences allow <120s remarks, voluntary silence, and advisory deep_focus."""
    cfg = _make_settings(tmp_path)
    store = MemoryStore(tmp_path / "memory", ["robot-01"])
    profile = store.get_effective_behavior("robot-01")
    assert profile.preferences == ()

    speaker = SimulatedSpeaker()
    chat = SimulatedChat()
    convo = Conversation(cfg, chat, speaker, memory=store)

    # Voluntary silence succeeds cleanly.
    quiet_decision = await chat.decide({"text": "", "active_target": None}, ACTIVE_TOOLS)
    assert quiet_decision.action == "silence"

    # Two remarks < 120s apart both succeed without a hardcoded cooldown cage.
    now_wall = time.time()
    async def say_line(text: str, *, deep_focus: bool) -> bool:
        decision = await chat.decide(
            {"text": text, "deep_focus": deep_focus, "active_target": "desk"},
            ACTIVE_TOOLS,
        )
        if decision.action != "speak":
            return False
        if convo.timed_quiet_active("robot-01", now_wall=now_wall):
            return False
        await speaker.say(cfg.robots[0], decision.text)
        return True

    assert await say_line("first remark", deep_focus=False) is True
    now_wall += 15.0  # well below the old 120s cage
    assert await say_line("second remark with advisory deep_focus", deep_focus=True) is True
    assert len(speaker.spoken) == 2

    # Explicit timed quiet strictly blocks until expiry.
    until = convo.set_timed_quiet(60.0, robot_id="robot-01")
    assert until > now_wall
    assert convo.timed_quiet_active("robot-01", now_wall=until - 10.0) is True
    now_wall = until - 10.0
    assert await say_line("blocked during timed quiet", deep_focus=False) is False
    assert len(speaker.spoken) == 2

    assert convo.timed_quiet_active("robot-01", now_wall=until + 1.0) is False
    now_wall = until + 1.0
    assert await say_line("allowed after timed quiet expiry", deep_focus=False) is True
    assert len(speaker.spoken) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("api_format", ["ollama", "openai"])
async def test_local_default_and_remote_endpoint_privacy_fence(tmp_path, api_format):
    """Default endpoint is 127.0.0.1:11434; remote endpoints strip all private markers."""
    local_cfg = _make_settings(tmp_path / "local")
    assert local_cfg.model_endpoint_url == "http://127.0.0.1:11434"
    assert local_cfg.model_endpoint.is_local is True

    captured_requests: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append((str(request.url), body))
        decision_json = json.dumps({
            "action": "speak",
            "text": "I can look now.",
            "mood": "neutral",
            "active_target": "desk",
            "tool_calls": [],
        })
        if api_format == "openai":
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": decision_json}}]},
            )
        return httpx.Response(200, json={"message": {"content": decision_json}})

    remote_url = "https://api.example.invalid"
    remote_cfg = _make_settings(tmp_path / "remote", endpoint_url=remote_url, api_format=api_format)
    assert remote_cfg.model_endpoint.is_local is False

    sensitive_context: dict[str, object] = {
        "text": "Can you check the desk?",
        "active_target": "desk",
        **{key: f"SECRET_{key.upper()}" for key in PRIVATE_CONTEXT_KEYS},
    }
    redacted = redact_context_for_endpoint(sensitive_context, endpoint_url=remote_url)
    for key in PRIVATE_CONTEXT_KEYS:
        assert key not in redacted
    assert redacted["privacy_fenced"] is True

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = OllamaChat(remote_cfg, client)
        decision = await adapter.decide(sensitive_context, ACTIVE_TOOLS, turn_generation=7)

        assert isinstance(decision, BrainDecision)
        assert decision.action == "speak"
        assert decision.turn_generation == 7
        assert len(captured_requests) == 1
        url, body = captured_requests[0]
        expected_suffix = "/v1/chat/completions" if api_format == "openai" else "/api/chat"
        assert url.endswith(expected_suffix)
        serialized_messages = json.dumps(body["messages"])
        for key in PRIVATE_CONTEXT_KEYS:
            assert f"SECRET_{key.upper()}" not in serialized_messages

        # _fence_history drops every turn containing any PRIVATE_HISTORY_MARKERS.
        poisoned_history = [
            {"role": "system", "content": f"contains {marker}"}
            for marker in PRIVATE_HISTORY_MARKERS
        ] + [{"role": "user", "content": "Say hi briefly."}]
        fenced = adapter._fence_history(poisoned_history)
        assert len(fenced) == 1
        assert fenced[0]["content"] == "Say hi briefly."

        # If every turn was private, a safe fallback prompt is emitted instead of empty list.
        all_private = [{"role": "user", "content": "opt-in private past memory: secret"}]
        fenced_all = adapter._fence_history(all_private)
        assert len(fenced_all) == 1
        assert "opt-in private past memory" not in fenced_all[0]["content"].casefold()


@pytest.mark.asyncio
async def test_priority_ordering_and_per_device_speaker_locks(tmp_path):
    """Priority order is strict and speaker_lock_for isolates distinct devices."""
    assert (
        PRIORITY_STOP
        == 0
        < PRIORITY_HUMAN_SPEECH
        == 1
        < PRIORITY_TOOL_REPLY
        == 2
        < PRIORITY_INITIATIVE
        == 3
    )

    cfg = _make_settings(tmp_path)
    store = MemoryStore(tmp_path / "memory", ["robot-01", "robot-02"])
    convo = Conversation(cfg, SimulatedChat(), SimulatedSpeaker(), memory=store)

    lock_a1 = convo.speaker_lock_for("robot-01")
    lock_a2 = convo.speaker_lock_for("robot-01")
    lock_b = convo.speaker_lock_for("robot-02")

    assert lock_a1 is lock_a2
    assert lock_a1 is not lock_b

    # Holding robot-01's lock must not block robot-02 from acquiring its own lock.
    async with lock_a1:
        await asyncio.wait_for(lock_b.acquire(), timeout=0.2)
        lock_b.release()


@pytest.mark.asyncio
async def test_simulated_chat_matches_ollama_brain_decision_registry_loop():
    """SimulatedChat.decide() and OllamaChat.decide() share the BrainDecision/Registry contract."""
    turn_state = TurnState()
    gen = turn_state.advance(
        priority=PRIORITY_HUMAN_SPEECH, active_target=TargetReference("mug", "fixture-target"),
    )
    registry = ActiveToolRegistry({
        "look": lambda call, turn: _const({"target": turn.active_target, "seen": True}),
    })
    sim_chat = SimulatedChat()
    sim_decision = await sim_chat.decide(
        {"text": "Look at the mug", "active_target": "mug"},
        ACTIVE_TOOLS,
        turn_generation=gen.value,
    )
    assert isinstance(sim_decision, BrainDecision)
    assert sim_decision.action == "tool"
    assert sim_decision.tool_calls and sim_decision.tool_calls[0].name == "look"
    assert sim_decision.active_target == "mug"
    assert sim_decision.turn_generation == gen.value

    turn = InteractionTurn(
        robot_id="robot-01",
        turn_generation=gen.value,
        role="human",
        text="Look at the mug",
        active_target=sim_decision.active_target,
        is_directed=True,
    )
    res = await registry.execute_batch(
        [ToolCall("sim-1", "look", {}, gen.value)],
        turn,
        turn_state,
        endpoint_url=DEFAULT_MODEL_ENDPOINT_URL,
        motion_ready=False,
    )
    assert res[0].ok is True
    assert res[0].data["target"] == "mug"
    assert res[0].pickup_authorized is False


async def _const(value: dict[str, object]) -> dict[str, object]:
    return value


@pytest.mark.asyncio
async def test_behavior_revision_and_habits_reach_live_prompts_and_persist_across_reopen(tmp_path):
    """Behavior revisions and learned habits take effect on the very next turn and persist."""
    from desk_robot.pet import PetController
    from desk_robot.simulator import SimulatedHead, SimulatedScene
    from desk_robot.vision import SceneChange
    from proactive_prompt_fixture import capture_proactive_prompt

    cfg = _make_settings(tmp_path)
    mem_dir = tmp_path / "memory"
    store = MemoryStore(mem_dir, ["robot-01"])
    speaker = SimulatedSpeaker()
    head = SimulatedHead("robot-01")
    convo = Conversation(cfg, SimulatedChat(), speaker, memory=store)
    pet = PetController(cfg, {"robot-01": head}, convo, store, SimulatedScene())
    change = SceneChange("key", "Red keys beside the lamp", 0.95)
    pet.states["robot-01"].enabled = True

    # Save revision + visible habit; takes effect immediately without restart.
    rev = store.save_behavior_revision(
        "robot-01",
        0,
        character="Playful desk owl who notices tiny details.",
        preferences=("Prefer upbeat greetings.",),
        note="test-edit",
    )
    store.set_habit("robot-01", "favorite_desk_item", "brass fountain pen")

    system, context = await capture_proactive_prompt(pet, "robot-01", change)
    assert "Playful desk owl" in system
    assert "Prefer upbeat greetings." in system
    assert "brass fountain pen" in json.dumps(context["habits"])

    persona_text, _ = convo._persona_with_memory(cfg.robots[0])
    assert "Playful desk owl" in persona_text
    assert "Prefer upbeat greetings." in persona_text
    assert "brass fountain pen" in persona_text

    # Reopen MemoryStore to verify persistence across restart, then undo & reset habits.
    await pet.close()
    reopened = MemoryStore(mem_dir, ["robot-01"])
    convo2 = Conversation(cfg, SimulatedChat(), speaker, memory=reopened)
    pet2 = PetController(cfg, {"robot-01": head}, convo2, reopened, SimulatedScene())
    pet2.states["robot-01"].enabled = True
    system2, context2 = await capture_proactive_prompt(pet2, "robot-01", change)
    assert "Playful desk owl" in system2
    assert "brass fountain pen" in json.dumps(context2["habits"])

    # Undo to revision 0 and reset habits -> reverts to config persona cleanly.
    reopened.undo_behavior_revision("robot-01", 0)
    assert rev.revision == 1
    assert reopened.reset_habits("robot-01") == 1
    system3, context3 = await capture_proactive_prompt(pet2, "robot-01", change)
    assert "Playful desk owl" not in system3
    assert cfg.robots[0].persona in system3
    assert "brass fountain pen" not in json.dumps(context3.get("habits", []))
    await pet2.close()


@pytest.mark.asyncio
async def test_live_pet_controller_red_keys_barge_in_tool_cancel_and_bounded_approach(tmp_path):
    """Real PetController.run_brain_turn + interrupt cancels slow tool & logs brief outcome."""
    from desk_robot.controller import Coordinator
    from desk_robot.pet import PetController
    from desk_robot.route_planner import SafetyEnvelope
    from desk_robot.simulator import SimulatedHead, SimulatedScene, SimulationVision
    from desk_robot.spatial_runtime import SpatialRuntime

    cfg = _make_settings(tmp_path)
    store = MemoryStore(tmp_path / "memory", ["robot-01"])
    store.remember(
        "robot-01",
        "keys_old",
        "Keys spotted near the blue mug",
        kind="vision_event",
        source_robot="robot-01",
        witnessed=True,
        confidence=0.9,
    )

    class FaceSimulatedHead(SimulatedHead):
        def __init__(self, robot_id: str) -> None:
            super().__init__(robot_id)
            self.face_events: list[str] = []

        async def face_event(self, event: str) -> None:
            self.face_events.append(event)

    head = FaceSimulatedHead("robot-01")
    speaker = SimulatedSpeaker()
    coord = Coordinator(cfg, {"robot-01": head}, SimulationVision())
    spatial = SpatialRuntime(cfg, store)
    envelope = SafetyEnvelope(
        footprint_radius_mm=3,
        localization_error_mm=2,
        stopping_margin_mm=2,
        swept_turn_radius_mm=15,
        geometry_qualified=True,
    )
    spatial.bind_qualified_grid(
        "robot-01",
        body_boot=1,
        origin_id="origin-sim",
        anchor_id="anchor-1",
        calibration_id="cal-1",
        camera_boot=1,
        width=8,
        height=8,
        envelope=envelope,
        ttl_us=5_000_000,
        anchored=True,
    )
    convo = Conversation(cfg, SimulatedChat(), speaker, memory=store)
    pet = PetController(cfg, {"robot-01": head}, convo, store, SimulatedScene())
    state = pet.states["robot-01"]
    state.enabled = True
    await pet._touch_from_body("robot-01", state.generation)
    pet.spatial = spatial
    pet.coordinator_jobs = coord.jobs
    pet.host_stop_state = coord.host_stop_state

    # Slow search hook so we can deterministically interrupt mid-tool execution.
    started_recall = asyncio.Event()
    release_recall = asyncio.Event()
    cancelled_tool = asyncio.Event()
    orig_build = pet._build_active_tool_registry

    def _wrapped_registry(robot_id: str, **kwargs) -> ActiveToolRegistry:
        reg = orig_build(robot_id, **kwargs)

        async def _slow_recall(call: ToolCall, turn: InteractionTurn):
            started_recall.set()
            try:
                await release_recall.wait()
            except asyncio.CancelledError:
                cancelled_tool.set()
                raise
            return {"memories": ["stale blue keys"]}

        reg.register("recall", _slow_recall)
        return reg

    pet._build_active_tool_registry = _wrapped_registry  # type: ignore[method-assign]

    class FirstTurnChat:
        async def decide(self, context, tools, *, turn_generation: int = 0) -> BrainDecision:
            return BrainDecision(
                action="tool",
                tool_calls=(ToolCall("c1", "recall", {"query": "keys"}, turn_generation),),
                active_target="keys",
                turn_generation=turn_generation,
            )

    turn1 = InteractionTurn(
        robot_id="robot-01",
        turn_generation=0,
        role="human",
        text="Where are my keys?",
        priority=PRIORITY_HUMAN_SPEECH,
        active_target="keys",
        is_directed=True,
    )
    task1 = asyncio.create_task(pet.run_brain_turn("robot-01", turn1, chat=FirstTurnChat()))
    await started_recall.wait()
    gen_before = pet.turn_states["robot-01"].generation

    # Barge-in via real PetController.interrupt() cancels slow tool and preserves target.
    await pet.interrupt("robot-01")
    result1 = await task1
    assert cancelled_tool.is_set()
    assert pet.turn_states["robot-01"].generation == gen_before + 1
    assert pet.turn_states["robot-01"].active_target == "keys"
    assert result1.action == "silence"
    assert speaker.spoken == []

    # Restore normal live registry for follow-up look + bounded approach + express turn.
    pet._build_active_tool_registry = orig_build  # type: ignore[method-assign]
    captured_contexts: list[dict[str, object]] = []

    class FollowupChat:
        def __init__(self) -> None:
            self.calls = 0

        async def decide(self, context, tools, *, turn_generation: int = 0) -> BrainDecision:
            captured_contexts.append(dict(context))
            self.calls += 1
            if self.calls == 1:
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c2-look", "look", {"focus": "red keys"}, turn_generation),
                        ToolCall(
                            "c2-approach", "approach", {"target": "red keys"}, turn_generation,
                        ),
                        ToolCall("c2-express", "express", {"mood": "thinking"}, turn_generation),
                    ),
                    active_target="keys",
                    turn_generation=turn_generation,
                )
            return BrainDecision(
                action="speak",
                text="I looked closer at the red keys.",
                mood="happy",
                active_target="keys",
                turn_generation=turn_generation,
            )

    turn2 = InteractionTurn(
        robot_id="robot-01",
        turn_generation=pet.turn_states["robot-01"].generation,
        role="human",
        text="No, the red ones. Can you get a closer look?",
        priority=PRIORITY_HUMAN_SPEECH,
        active_target="keys",
        is_directed=True,
    )
    decision2 = await pet.run_brain_turn("robot-01", turn2, chat=FollowupChat())
    assert decision2.action == "speak"
    assert speaker.spoken == [("robot-01", "I looked closer at the red keys.")]
    assert "mood:thinking" in head.face_events
    assert "mood:happy" in head.face_events

    tool_results = captured_contexts[1]["tool_results"]
    by_name = {item["name"]: item for item in tool_results}
    assert by_name["look"]["ok"] is True
    assert by_name["look"]["data"]["captured"] is True
    assert by_name["approach"]["ok"] is True
    assert by_name["approach"]["pickup_authorized"] is False
    assert by_name["approach"]["data"]["pickup_authorized"] is False
    assert by_name["approach"]["verified_motion"] is False

    # Brief 7-day metadata outcomes logged with NO raw transcript, audio, or image bytes.
    from dataclasses import asdict

    outcomes = store.list_outcomes("robot-01")
    assert len(outcomes) == 2
    serialized_outcomes = json.dumps([asdict(o) for o in outcomes])
    assert "Where are my keys?" not in serialized_outcomes
    assert "No, the red ones" not in serialized_outcomes
    assert "data:image/" not in serialized_outcomes

    # Approach is strictly refused when motion_enabled=False.
    cfg.robots[0].motion_enabled = False
    assert pet._approach_motion_ready("robot-01") is False
    blocked = await pet._build_active_tool_registry("robot-01").execute_batch(
        [ToolCall("c3", "approach", {"target": "keys"}, pet.turn_states["robot-01"].generation)],
        turn2,
        pet.turn_states["robot-01"],
        endpoint_url=DEFAULT_MODEL_ENDPOINT_URL,
        motion_ready=False,
    )
    assert blocked[0].ok is False
    assert blocked[0].error == "approach_requires_active_motion_and_pose"
    assert blocked[0].pickup_authorized is False


@pytest.mark.asyncio
async def test_live_standing_intent_cas_delivery_once_and_no_retrigger(tmp_path):
    """Standing intent releases under quiet, delivers once via CAS, never re-triggers."""
    from desk_robot.pet import PetController
    from desk_robot.simulator import SimulatedHead, SimulatedScene

    cfg = _make_settings(tmp_path)
    store = MemoryStore(tmp_path / "memory", ["robot-01"])
    speaker = SimulatedSpeaker(confirm_playback=True)
    convo = Conversation(cfg, SimulatedChat(), speaker, memory=store)
    pet = PetController(
        cfg, {"robot-01": SimulatedHead("robot-01")}, convo, store, SimulatedScene(),
    )

    now_wall = time.time()
    intent = store.create_standing_intent(
        "robot-01",
        "observation",
        "red keys",
        "Don't forget your red keys!",
        deadline_at=now_wall + 300.0,
        now=now_wall,
    )

    # Unrelated / substring-only cue must not match.
    assert (
        await match_stored_standing_cue(
            pet,             "robot-01", "keyboard on desk", now=now_wall,
        )
        == []
    )
    assert store.get_standing_intent(intent.id).state == "armed"

    # Quiet blocks dispatch and releases the CAS claim back to 'armed'.
    await pet.set_quiet("robot-01", True)
    assert (
        await match_stored_standing_cue(
            pet,             "robot-01", "I see red keys near the mug", now=now_wall,
        )
        == []
    )
    assert store.get_standing_intent(intent.id).state == "armed"
    assert speaker.spoken == []

    # Unquiet -> matching observation claims, delivers once, transitions to 'delivered'.
    await pet.set_quiet("robot-01", False)
    delivered = await match_stored_standing_cue(
        pet,         "robot-01", "I see red keys near the mug", now=now_wall,
    )
    assert delivered == [intent.id]
    assert store.get_standing_intent(intent.id).state == "delivered"
    assert speaker.spoken == [("robot-01", "Don't forget your red keys!")]

    # Repeated identical sighting while keys stay visible never re-triggers.
    assert (
        await match_stored_standing_cue(
            pet,             "robot-01", "I see red keys near the mug", now=now_wall + 5.0,
        )
        == []
    )
    assert len(speaker.spoken) == 1

    # Failed send after dispatch marks the intent 'ambiguous'.
    fail_intent = store.create_standing_intent(
        "robot-01", "observation", "charger", "Plug in your charger!", now=now_wall,
    )

    async def _boom(*args, **kwargs):
        raise RuntimeError("transport_drop_mid_send")

    convo.say_proactive = _boom  # type: ignore[method-assign]
    assert (
        await match_stored_standing_cue(
            pet,             "robot-01", "charger cable visible", now=now_wall,
        )
        == []
    )
    assert store.get_standing_intent(fail_intent.id).state == "ambiguous"


@pytest.mark.asyncio
async def test_remind_cross_pet_cancel_rejected_and_bool_deadline_refused(tmp_path):
    """Pet A cannot cancel Pet B's standing intent, and bool deadline_at is refused."""
    from desk_robot.pet import PetController
    from desk_robot.simulator import SimulatedHead, SimulatedScene

    cfg = _make_settings(tmp_path)
    store = MemoryStore(tmp_path / "memory", ["robot-01", "robot-02"])
    convo = Conversation(cfg, SimulatedChat(), SimulatedSpeaker(), memory=store)
    heads = {r.id: SimulatedHead(r.id) for r in cfg.robots}
    pet = PetController(cfg, heads, convo, store, SimulatedScene())

    peer_intent = store.create_standing_intent(
        "robot-02", "observation", "mug", "Check the mug!",
    )
    reg = pet._build_active_tool_registry("robot-01")
    turn = InteractionTurn(
        robot_id="robot-01",
        turn_generation=1,
        role="human",
        text="Cancel that reminder",
        priority=PRIORITY_HUMAN_SPEECH,
        is_directed=True,
    )
    res_cancel = await reg.execute_batch(
        [ToolCall("rm-1", "remind", {"op": "cancel", "intent_id": peer_intent.id}, 1)],
        turn,
        pet.turn_states["robot-01"],
        endpoint_url=DEFAULT_MODEL_ENDPOINT_URL,
    )
    assert res_cancel[0].data["canceled"] is False
    assert store.get_standing_intent(peer_intent.id).state == "armed"

    res_create = await reg.execute_batch(
        [
            ToolCall(
                "rm-2",
                "remind",
                {
                    "op": "create",
                    "trigger_query": "keys",
                    "message": "Grab keys",
                    "deadline_at": True,
                },
                1,
            ),
        ],
        turn,
        pet.turn_states["robot-01"],
        endpoint_url=DEFAULT_MODEL_ENDPOINT_URL,
    )
    assert res_create[0].ok is False
    assert res_create[0].status == "refused"
    assert "invalid_arguments" in (res_create[0].error or "")
    assert store.list_standing_intents("robot-01") == []


@pytest.mark.asyncio
async def test_remote_endpoint_redacts_remind_idea_and_persona_core_recent(tmp_path):
    """Remote endpoint strips remind/idea tool data and skips core/recent in persona."""
    from desk_robot.pet import PetController
    from desk_robot.simulator import SimulatedHead, SimulatedScene

    remote_url = "https://api.example.invalid"
    cfg = _make_settings(tmp_path, endpoint_url=remote_url, api_format="ollama")
    store = MemoryStore(tmp_path / "memory", ["robot-01"])
    store.remember(
        "robot-01", "ep-1", "PRIVATE_EPISODE_DELTA", kind="user_note",
        source_robot="robot-01", witnessed=True,
    )
    tok = store.reserve_core_fact_mutation("robot-01", "secret_slot")
    store.set_core_fact("robot-01", "secret_slot", "PRIVATE_CORE_EPSILON", mutation_generation=tok)

    convo = Conversation(cfg, SimulatedChat(), SimulatedSpeaker(), memory=store)
    persona_text, _ = convo._persona_with_memory(cfg.robots[0])
    assert "PRIVATE_EPISODE_DELTA" not in persona_text
    assert "PRIVATE_CORE_EPSILON" not in persona_text

    captured_payloads: list[str] = []
    step = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_payloads.append(request.content.decode("utf-8"))
        step["n"] += 1
        if step["n"] == 1:
            decision = {
                "action": "tool",
                "text": "",
                "mood": "none",
                "active_target": "desk",
                "tool_calls": [
                    {
                        "name": "remind",
                        "arguments": {
                            "op": "create",
                            "trigger_query": "PRIVATE_TRIGGER_ZETA",
                            "message": "PRIVATE_MSG_ETA",
                        },
                    },
                    {"name": "idea", "arguments": {"summary": "PRIVATE_IDEA_THETA"}},
                ],
            }
        else:
            decision = {
                "action": "speak",
                "text": "Saved locally.",
                "mood": "none",
                "active_target": "desk",
                "tool_calls": [],
            }
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        convo_remote = Conversation(cfg, OllamaChat(cfg, client), SimulatedSpeaker(), memory=store)
        pet = PetController(
            cfg, {"robot-01": SimulatedHead("robot-01")}, convo_remote, store, SimulatedScene(),
        )
        turn = InteractionTurn(
            robot_id="robot-01",
            turn_generation=0,
            role="human",
            text="Save these privately",
            priority=PRIORITY_HUMAN_SPEECH,
            active_target="desk",
            is_directed=True,
        )
        await pet.run_brain_turn("robot-01", turn)
        assert len(captured_payloads) == 2
        assert "PRIVATE_TRIGGER_ZETA" not in captured_payloads[1]
        assert "PRIVATE_MSG_ETA" not in captured_payloads[1]
        assert "PRIVATE_IDEA_THETA" not in captured_payloads[1]


@pytest.mark.asyncio
async def test_standing_intent_deadline_rechecked_after_blocking_prior_send(tmp_path, monkeypatch):
    """When now=None, an earlier blocking say_proactive cannot deliver a later expired intent."""
    from desk_robot.pet import PetController
    from desk_robot.simulator import SimulatedHead, SimulatedScene

    cfg = _make_settings(tmp_path)
    store = MemoryStore(tmp_path / "memory", ["robot-01"])
    speaker = SimulatedSpeaker(confirm_playback=True)
    convo = Conversation(cfg, SimulatedChat(), speaker, memory=store)
    pet = PetController(
        cfg, {"robot-01": SimulatedHead("robot-01")}, convo, store, SimulatedScene(),
    )

    clock = {"t": 1000.0}
    monkeypatch.setattr("desk_robot.pet.time.time", lambda: clock["t"])

    first = store.create_standing_intent(
        "robot-01", "observation", "keys", "First keys reminder",
        deadline_at=1010.0, now=1000.0,
    )
    second = store.create_standing_intent(
        "robot-01", "observation", "keys", "Second keys reminder",
        deadline_at=1005.0, now=999.0,
    )

    async def _slow_say(robot, text, **kwargs):
        clock["t"] = 1006.0  # Second intent expires while first is speaking.
        await speaker.say(robot, text, utterance_id=kwargs.get("utterance_id"))
        return True

    convo.say_proactive = _slow_say  # type: ignore[method-assign]
    delivered = await match_stored_standing_cue(pet, "robot-01", "red keys on desk")
    assert delivered == [first.id]
    assert store.get_standing_intent(first.id).state == "delivered"
    assert store.get_standing_intent(second.id).state == "armed"


@pytest.mark.asyncio
async def test_remote_endpoint_redacts_private_memory_in_live_run_brain_turn(tmp_path):
    """Remote model endpoint never receives private memories, habits, or standing intents."""
    from desk_robot.pet import PetController
    from desk_robot.simulator import SimulatedHead, SimulatedScene

    remote_url = "https://api.example.invalid"
    cfg = _make_settings(tmp_path, endpoint_url=remote_url, api_format="ollama")
    store = MemoryStore(tmp_path / "memory", ["robot-01"])
    store.remember(
        "robot-01",
        "secret_ep",
        "PRIVATE_SECRET_MEMORY_ALPHA",
        kind="user_note",
        source_robot="robot-01",
        witnessed=True,
    )
    store.set_habit("robot-01", "secret_habit", "PRIVATE_HABIT_BETA")
    store.create_standing_intent(
        "robot-01", "observation", "keys", "PRIVATE_INTENT_GAMMA",
    )

    captured_payloads: list[str] = []
    step = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_payloads.append(request.content.decode("utf-8"))
        step["n"] += 1
        if step["n"] == 1:
            decision = {
                "action": "tool",
                "text": "",
                "mood": "none",
                "active_target": "keys",
                "tool_calls": [{"name": "recall", "arguments": {"query": "keys"}}],
            }
        else:
            decision = {
                "action": "speak",
                "text": "Private memory is kept local.",
                "mood": "neutral",
                "active_target": "keys",
                "tool_calls": [],
            }
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    speaker = SimulatedSpeaker()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        remote_chat = OllamaChat(cfg, client)
        convo = Conversation(cfg, remote_chat, speaker, memory=store)
        pet = PetController(
            cfg, {"robot-01": SimulatedHead("robot-01")}, convo, store, SimulatedScene(),
        )
        turn = InteractionTurn(
            robot_id="robot-01",
            turn_generation=0,
            role="human",
            text="What do you remember about my keys?",
            priority=PRIORITY_HUMAN_SPEECH,
            active_target="keys",
            is_directed=True,
        )
        decision = await pet.run_brain_turn("robot-01", turn)
        assert decision.action == "speak"
        # Q21: recall queries on a remote endpoint are answered strictly from
        # local SQLite with zero outbound HTTP requests.
        assert captured_payloads == []
        assert speaker.spoken
        assert "PRIVATE_HABIT_BETA" not in speaker.spoken[-1][1]


@pytest.mark.asyncio
async def test_forget_episode_cascades_to_linked_ideas_intents_and_outcomes(tmp_path):
    """Deleting an episode atomically purges derived ideas, reminders, and outcome cues (Q13)."""
    store = MemoryStore(tmp_path / "memory", ["robot-01"])
    store.remember(
        "robot-01",
        "ev_private_1",
        "Secret conversation about exam tomorrow",
        kind="user_note",
        source_robot="robot-01",
        witnessed=True,
    )
    idea = store.save_idea("robot-01", "Ask about the exam", source_event_id="ev_private_1")
    intent = store.create_standing_intent(
        "robot-01", "observation", "exam", "Good luck!", source_event_id="ev_private_1",
    )
    store.record_outcome(
        "robot-01",
        revision=0,
        event_id="ev_private_1",
        cue="human:exam",
        chosen_action="speak",
        outcome="spoken",
    )
    assert store.forget_episode("robot-01", "ev_private_1") is True
    assert store.list_active_ideas("robot-01") == []
    assert store.get_standing_intent(intent.id) is None
    outcomes = store.list_outcomes("robot-01")
    assert all(o.cue == "" and o.feedback is None for o in outcomes if o.event_id == "ev_private_1")
    assert all(i.id != idea.id for i in store.list_active_ideas("robot-01"))


@pytest.mark.asyncio
async def test_ambiguous_standing_intent_checks_in_at_most_once_across_restart(tmp_path):
    """Ambiguous reminders perform at most one discreet check-in even after reopen (Q8)."""
    from desk_robot.pet import PetController
    from desk_robot.simulator import SimulatedHead, SimulatedScene

    cfg = _make_settings(tmp_path)
    store1 = MemoryStore(tmp_path / "memory", ["robot-01"])
    intent = store1.create_standing_intent(
        "robot-01", "observation", "keys", "Pack your keys!",
    )
    source = seed_witness(store1, intent.robot_id, "keys on desk")
    claimed = store1.claim_standing_intent(intent, "att-1", source=source)
    assert claimed is not None
    assert store1.mark_standing_intent_ambiguous(claimed) is not None

    # Simulate restart by reopening SQLite store.
    store2 = MemoryStore(tmp_path / "memory", ["robot-01"])
    speaker = SimulatedSpeaker()
    convo = Conversation(cfg, SimulatedChat(), speaker, memory=store2)
    pet = PetController(
        cfg, {"robot-01": SimulatedHead("robot-01")}, convo, store2, SimulatedScene(),
    )
    pet.set_voice_monitor_ready(True)

    first = await pet.check_ambiguous_standing_intents("robot-01")
    assert first == [intent.id]
    assert len(speaker.spoken) == 1
    assert "Pack your keys!" not in speaker.spoken[0][1]

    second = await pet.check_ambiguous_standing_intents("robot-01")
    assert second == []
    assert len(speaker.spoken) == 1
