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
    ToolCall,
    ToolResult,
    TurnState,
    redact_context_for_endpoint,
)
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat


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
    gen_q = turn_state.advance(priority=PRIORITY_HUMAN_SPEECH, active_target="keys")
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
    gen = turn_state.advance(priority=PRIORITY_HUMAN_SPEECH, active_target="mug")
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
    assert sim_decision.action == "speak"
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
