"""Phase 1 brain reconciliation regression tests (deterministic, zero paid infra)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.api_pet_routes import _run_memory
from desk_robot.brain_arbiter import PRIORITY_HUMAN_SPEECH, PRIORITY_INITIATIVE
from desk_robot.brain_context import memory_provenance_label
from desk_robot.config import RobotConfig, Settings
from desk_robot.conversation import Conversation
from desk_robot.memory import Memory, MemoryStore
from desk_robot.operations import OperationError
from desk_robot.pet import PetController
from desk_robot.pet_brain import (
    build_active_tool_registry,
)
from desk_robot.proactive_brain import (
    BrainDecision,
    InteractionTurn,
    TargetReference,
    ToolCall,
    TurnState,
)
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedHead, SimulatedScene, SimulatedSpeaker
from desk_robot.spatial_runtime import SpatialRuntime
from desk_robot.speech_adapters import KokoroHeadSpeaker, ModelDecisionError
from desk_robot.vision import SceneChange
from fastapi import HTTPException
from fastapi.testclient import TestClient
from standing_cue_fixture import match_stored_standing_cue, seed_witness
from test_spatial_runtime_integration import SpatialHead, _seed_safe_grid


def _make_settings(
    tmp_path: Path,
    *,
    endpoint_url: str = "http://127.0.0.1:11434",
) -> Settings:
    return Settings(
        mode="simulation",
        model_endpoint_url=endpoint_url,
        model_name="test-model",
        model_api_format="ollama",
        memory_dir=tmp_path / "memory",
        trials_file=tmp_path / "trials.jsonl",
        voice_vision_tools_enabled=True,
        voice_memory_tools_enabled=True,
        robots=[
            RobotConfig(
                id="robot-01",
                name="Mochi",
                persona="You are Mochi, a calm curious desk companion.",
                preferences=("Keep replies concise.",),
                token_env="DESK_ROBOT_HEAD_TOKEN_1",
                device_id="dev-01",
                head_url="http://127.0.0.1:8081",
                voice="af_heart",
            ),
            RobotConfig(
                id="robot-02",
                name="Yuzu",
                persona="You are Yuzu, a cheerful desk companion.",
                token_env="DESK_ROBOT_HEAD_TOKEN_2",
                device_id="dev-02",
                head_url="http://127.0.0.2:8081",
                voice="bf_emma",
            ),
        ],
    )


def _make_pet(
    tmp_path: Path,
    *,
    endpoint_url: str = "http://127.0.0.1:11434",
    confirm_playback: bool = True,
    chat=None,
):
    settings = _make_settings(tmp_path, endpoint_url=endpoint_url)
    memory = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
    heads = {r.id: SimulatedHead(r.id) for r in settings.robots}
    speaker = SimulatedSpeaker(confirm_playback=confirm_playback)
    active_chat = chat if chat is not None else SimulatedChat()
    conversation = Conversation(settings, active_chat, speaker, memory=memory)
    pet = PetController(
        settings,
        heads=heads,
        scene=SimulatedScene(),
        conversation=conversation,
        memory=memory,
    )
    pet.voice_monitor_ready = True
    return settings, memory, heads, speaker, conversation, pet


# --- 1. TurnState priority guard + post-finish recovery ---


async def test_turn_state_blocks_lower_priority_preemption_and_recovers(tmp_path):
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []

    class BlockingChat:
        async def decide(self, context, tools, *, turn_generation=0):
            role = context.get("role")
            calls.append(str(role))
            if role == "human":
                started.set()
                await release.wait()
                return BrainDecision(action="speak", text="Done.", turn_generation=turn_generation)
            return BrainDecision(action="speak", text="Hey!", turn_generation=turn_generation)

    _, _, _, _, _, pet = _make_pet(tmp_path, chat=BlockingChat())
    try:
        human_turn = InteractionTurn(
            robot_id="robot-01",
            turn_generation=0,
            role="human",
            text="Hold on",
            priority=PRIORITY_HUMAN_SPEECH,
            is_directed=True,
        )
        human_task = asyncio.create_task(pet.run_brain_turn("robot-01", human_turn))
        await started.wait()
        gen_during_human = pet.turn_states["robot-01"].generation

        # Lower-priority proactive turn must NOT preempt active human turn.
        proactive_turn = InteractionTurn(
            robot_id="robot-01",
            turn_generation=0,
            role="initiative",
            text="Check-in",
            priority=PRIORITY_INITIATIVE,
        )
        suppressed = await pet.run_brain_turn("robot-01", proactive_turn)
        assert suppressed.action == "silence"
        assert pet.turn_states["robot-01"].generation == gen_during_human
        assert calls == ["human"]

        # Finish human turn; subsequent lower-priority turn succeeds cleanly.
        release.set()
        human_res = await human_task
        assert human_res.action == "speak"
        after_res = await pet.run_brain_turn("robot-01", proactive_turn)
        assert after_res.action == "speak"
        assert after_res.text == "Hey!"
    finally:
        await pet.close()


async def test_turn_state_finishes_on_q21_local_recall_early_return(tmp_path):
    _, _, _, _, _, pet = _make_pet(tmp_path, endpoint_url="https://api.example.com/v1")
    try:
        human_turn = InteractionTurn(
            robot_id="robot-01",
            turn_generation=0,
            role="human",
            text="What did I say yesterday? Do you remember?",
            priority=PRIORITY_HUMAN_SPEECH,
            is_directed=True,
        )
        res = await pet.run_brain_turn("robot-01", human_turn)
        assert res.action == "speak"
        # TurnState priority guard must be released after early return.
        snap = pet.turn_states["robot-01"].try_advance(priority=PRIORITY_INITIATIVE)
        assert snap is not None
    finally:
        await pet.close()


async def test_turn_state_finishes_on_model_exception():
    ts = TurnState()
    snap = ts.try_advance(
        priority=PRIORITY_HUMAN_SPEECH, active_target=TargetReference("mug", "fixture-target"),
    )
    assert snap is not None
    assert ts.try_advance(priority=PRIORITY_INITIATIVE) is None
    ts.finish(snap.value)
    next_snap = ts.try_advance(priority=PRIORITY_INITIATIVE)
    assert next_snap is not None
    assert next_snap.value == snap.value + 1


# --- 2. Q8 per-robot playback confirmation isolation, timeout, and boot-change ---


async def test_kokoro_playback_confirmation_isolated_per_robot_and_boot_guarded(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", "s" * 40)
    settings = _make_settings(tmp_path)
    r1, r2 = settings.robot("robot-01"), settings.robot("robot-02")

    # robot-01 advances seq on same boot (confirmed); robot-02 changes boot (fail-closed).
    queues = {
        "robot-01": [(10, 100), (11, 100)],
        "robot-02": [(20, 200), (21, 201)],
    }

    class FakeHead:
        def __init__(self, rid: str):
            self.rid = rid

        async def status(self):
            seq, boot = queues[self.rid].pop(0)
            return {"robot_id": self.rid, "playback_completed_seq": seq, "head_boot": boot}

    def bridge_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v1/audio/speech"):
            return httpx.Response(200, content=b"RIFF\x24\x00\x00\x00WAVEfmt ")
        body = json.loads(request.content.decode("utf-8"))
        if request.url.path.endswith("/session"):
            return httpx.Response(200, json={
                "device_ids": sorted(body["device_ids"]),
                "enabled": body["enabled"],
                "expires_in_seconds": 30 if body["enabled"] else 0,
                "lease_id": body["lease_id"],
                "passive": False,
            })
        return httpx.Response(200, json={
            "device_id": body["device_id"],
            "transmitted": True,
            "physical_playback_verified": False,
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(bridge_handler)) as client:
        speaker = KokoroHeadSpeaker(
            settings,
            client,
            heads={"robot-01": FakeHead("robot-01"), "robot-02": FakeHead("robot-02")},
            playback_confirm_timeout_s=0.05,
            playback_poll_interval_s=0.01,
        )
        async with speaker.session([r1, r2]):
            await asyncio.gather(
                speaker.say(r1, "Hello Mochi"),
                speaker.say(r2, "Hello Yuzu"),
            )
        assert speaker.last_playback_confirmed_for("robot-01") is True
        assert speaker.last_playback_confirmed_for("robot-02") is False


async def test_kokoro_playback_confirm_bounds_hung_status_read(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", "s" * 40)
    settings = _make_settings(tmp_path)
    gate = asyncio.Event()

    class HungHead:
        def __init__(self):
            self.calls = 0

        async def status(self):
            self.calls += 1
            if self.calls == 1:
                return {"robot_id": "robot-01", "playback_completed_seq": 5, "head_boot": 1}
            await gate.wait()
            return {"robot_id": "robot-01", "playback_completed_seq": 6, "head_boot": 1}

    async with httpx.AsyncClient() as client:
        speaker = KokoroHeadSpeaker(
            settings,
            client,
            heads={"robot-01": HungHead()},
            playback_confirm_timeout_s=0.03,
            playback_poll_interval_s=0.01,
        )
        confirmed = await asyncio.wait_for(
            speaker._confirm_playback_seq("robot-01", 5, before_boot=1),
            timeout=1.0,
        )
        assert confirmed is False


# --- 3. Reminder scope persistence + migration + source_event_id cascade ---


async def test_reminder_scope_persists_migrates_and_cascades_on_forget(tmp_path):
    _, memory, _, _, _, pet = _make_pet(tmp_path)
    try:
        reg = build_active_tool_registry(pet, "robot-01")
        ts = pet.turn_states["robot-01"]
        ts.try_advance(priority=PRIORITY_HUMAN_SPEECH)
        gen = ts.generation
        turn = InteractionTurn(
            robot_id="robot-01",
            turn_generation=gen,
            role="human",
            text="Remind me about my badge",
            is_directed=True,
            source_event_id="evt_forget_me_1",
        )
        created = (await reg.execute_batch(
            [ToolCall("c1", "remind", {
                "op": "create",
                "trigger_query": "door badge",
                "message": "Take your badge",
                "scope": "shared",
            }, gen)],
            turn,
            ts,
            endpoint_url="http://127.0.0.1:11434",
            motion_ready=False,
        ))[0]
        assert created.ok and created.data["scope"] == "shared"
        intent_id = str(created.data["intent_id"])

        # Reopen SQLite store to confirm persistence & update preserving scope.
        reopened = MemoryStore(pet.settings.memory_dir, [r.id for r in pet.settings.robots])
        reopened_intent = reopened.get_standing_intent(intent_id)
        assert reopened_intent is not None
        assert reopened_intent.scope == "shared" and reopened_intent.revision == 1
        updated = (await reg.execute_batch(
            [ToolCall("c2", "remind", {
                "op": "update",
                "intent_id": intent_id,
                "message": "Grab your door badge",
            }, gen)],
            turn,
            ts,
            endpoint_url="http://127.0.0.1:11434",
            motion_ready=False,
        ))[0]
        assert updated.ok and updated.data["scope"] == "shared"
        updated_intent = reopened.get_standing_intent(intent_id)
        assert updated_intent is not None and updated_intent.revision == 2
        assert updated_intent.scope == "shared"

        # Invalid scope rejected strictly.
        bad = (await reg.execute_batch(
            [ToolCall("c3", "remind", {
                "op": "create",
                "trigger_query": "x",
                "message": "y",
                "scope": "public",
            }, gen)],
            turn,
            ts,
            endpoint_url="http://127.0.0.1:11434",
            motion_ready=False,
        ))[0]
        assert bad.ok is False

        # Idea created in same turn cascades on forget_linked_context.
        idea = (await reg.execute_batch(
            [ToolCall("c4", "idea", {"op": "save", "summary": "Print badge holder"}, gen)],
            turn,
            ts,
            endpoint_url="http://127.0.0.1:11434",
            motion_ready=False,
        ))[0]
        assert idea.ok
        counts = memory.forget_linked_context("robot-01", event_ids=("evt_forget_me_1",))
        assert counts["intents_removed"] == 1
        assert counts["ideas_deleted"] == 1
        assert memory.get_standing_intent(intent_id) is None
    finally:
        await pet.close()


@pytest.mark.parametrize("scope", ["private", "shared"])
def test_current_standing_scope_and_revision_survive_reopen(tmp_path, scope):
    mem_dir = tmp_path / "memory"
    store = MemoryStore(mem_dir, ["robot-01"])
    rid = "robot-01"
    if scope == "private":
        intent = store.create_standing_intent(
            rid, "observation", "keys", "Grab keys", now=100.0,
        )
        assert intent.scope == "private" and intent.state == "armed" and intent.revision == 1
    else:
        intent = store.create_standing_intent(
            rid, "observation", "keys", "Grab keys",
            now=100.0, max_deliveries=2, scope=scope,
        )
        first = store.claim_standing_intent(
            intent, "first-attempt", source=seed_witness(store, rid, "keys"), now=101.0,
        )
        assert first is not None
        delivered = store.mark_standing_intent_delivered(first, now=102.0)
        assert delivered is not None
        second = store.claim_standing_intent(
            delivered, "second-attempt", source=seed_witness(store, rid, "keys"), now=103.0,
        )
        assert second is not None
        ambiguous = store.mark_standing_intent_ambiguous(second, now=104.0)
        assert ambiguous is not None
        assert store.reserve_standing_intent_checkin(ambiguous, now=105.0) is not None
        intent = store.get_standing_intent(intent.id)
        assert intent is not None
        assert (
            intent.scope, intent.state, intent.attempt_id, intent.delivery_count,
            intent.max_deliveries, intent.checkin_count, intent.updated_at, intent.revision,
        ) == ("shared", "ambiguous", "second-attempt", 1, 2, 1, 105.0, 6)
    reopened = MemoryStore(mem_dir, [rid])
    assert reopened.get_standing_intent(intent.id) == intent


# --- 4. Outcome event_id + POST /feedback + mixed feedback classification ---


def test_turn_event_id_links_to_feedback_and_mixed_signals(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "o" * 40)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", "s" * 40)
    settings = _make_settings(tmp_path)
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {'o' * 40}"}
    with TestClient(app) as client:
        rt = app.state.runtime
        rt.conversation.chat = SimulatedChat()
        rt.conversation.speaker = SimulatedSpeaker(confirm_playback=True)
        turn_resp = client.post(
            "/v1/pet/robot-01/turn",
            headers=headers,
            json={"text": "Hello Mochi", "is_directed": True},
        )
        assert turn_resp.status_code == 200
        event_id = turn_resp.json()["event_id"]
        assert event_id

        fb_resp = client.post(
            "/v1/pet/robot-01/feedback",
            headers=headers,
            json={"event_id": event_id, "feedback": "thanks, but please stop"},
        )
        assert fb_resp.status_code == 200
        assert fb_resp.json()["updated"] >= 1

        habits = {h.key: h.value for h in rt.memory.list_habits("robot-01")}
        assert habits["feedback_signal"]["signal"] == "stop"

        # Mixed / negated / uncertain feedback signals never falsely record positive.
        for text, expected in [
            ("not helpful", "negative"),
            ("helpful, but badly timed", "timing_negative"),
            ("good catch, terrible timing", "timing_negative"),
            ("really helpful, thanks!", "positive"),
        ]:
            response = client.post(
                "/v1/pet/robot-01/feedback", headers=headers,
                json={"event_id": event_id, "feedback": text},
            )
            assert response.status_code == 200 and response.json()["updated"] == 1
            habits = {h.key: h.value for h in rt.memory.list_habits("robot-01")}
            assert habits["feedback_signal"]["signal"] == expected

        # Ambiguous/conflicting feedback must NOT overwrite prior habit.
        response = client.post(
            "/v1/pet/robot-01/feedback", headers=headers,
            json={"event_id": event_id, "feedback": "helpful but annoying"},
        )
        assert response.status_code == 200 and response.json()["updated"] == 1
        habits = {h.key: h.value for h in rt.memory.list_habits("robot-01")}
        assert habits["feedback_signal"]["signal"] == "positive"


# --- 5. Standing-intent negation & virtual-cue guard ---


async def test_standing_intent_rejects_negated_and_virtual_cues(tmp_path):
    _, memory, _, speaker, _, pet = _make_pet(tmp_path, confirm_playback=True)
    try:
        intent = memory.create_standing_intent(
            "robot-01", "observation", "red keys", "Grab your red keys.",
        )
        for negated in (
            "No red keys here",
            "The red keys are missing",
            "I can\u2019t see the red keys",
        ):
            assert await match_stored_standing_cue(pet, "robot-01", negated) == []
        assert memory.get_standing_intent(intent.id).state == "armed"

        # Virtual sighting must not trigger a real observation reminder.
        assert await match_stored_standing_cue(
            pet, "robot-01", "red keys on desk", cue_source="virtual",
        ) == []
        assert memory.get_standing_intent(intent.id).state == "armed"

        # Real positive sighting delivers normally.
        assert await match_stored_standing_cue(
            pet, "robot-01", "red keys on desk",
        ) == [intent.id]
        assert memory.get_standing_intent(intent.id).state == "delivered"
        assert len(speaker.spoken) == 1
    finally:
        await pet.close()


# --- 6. approach max_steps validation & Coordinator.navigate budget enforcement ---


async def test_approach_requires_current_healthy_body_poll(tmp_path, monkeypatch):
    cfg, memory, heads, _, _, pet = _make_pet(tmp_path)
    rid = "robot-01"
    cfg.robot(rid).motion_enabled = True
    state = pet.states[rid]
    state.enabled = True
    pet.spatial = SpatialRuntime(cfg, memory)
    _seed_safe_grid(pet.spatial, rid, SpatialHead(rid))
    try:
        assert not pet._approach_motion_ready(rid)
        await pet._touch_from_body(rid, state.generation)
        assert state.last_safety_fault == "none"
        assert pet._approach_motion_ready(rid)
        with monkeypatch.context() as clock:
            clock.setattr("desk_robot.pet.continuous_monotonic",
                          lambda: state.last_social_ready_continuous_at + 301)
            assert not pet._approach_motion_ready(rid)
        await pet._observe_body_safety(rid, state.generation, {"safety": {}})
        assert not pet._approach_motion_ready(rid)
        await pet._touch_from_body(rid, state.generation)
        assert pet._approach_motion_ready(rid)
        heads[rid].inject_cliff_sample(0, safe=False)
        await pet._touch_from_body(rid, state.generation)
        assert not pet._approach_motion_ready(rid)
        heads[rid].inject_cliff_sample(0, safe=True)
        heads[rid].local_rearm()
        await pet._touch_from_body(rid, state.generation)
        assert not pet._approach_motion_ready(rid)
        _seed_safe_grid(pet.spatial, rid, SpatialHead(rid))
        assert pet._approach_motion_ready(rid)
        pet.host_stop_state = lambda _: {"blocked": True}
        assert not pet._approach_motion_ready(rid)
        pet.host_stop_state = None
        state.enabled = False
        assert not pet._approach_motion_ready(rid)
    finally:
        await pet.close()


async def test_approach_validates_max_steps_strictly(tmp_path):
    nav_calls: list[int | None] = []

    class FakeSpatial:
        def __init__(self):
            self.states = {
                "robot-01": SimpleNamespace(grid=SimpleNamespace(anchored=True), envelope=object()),
            }

        def plan_navigation(self, robot_id, *, label, session_id, turn_id):
            return (SimpleNamespace(status="planned", reason=None), None, None)

    class FakeCoord:
        async def approach(
            self, robot_id, *, label, session_id, turn_id, turn_current, max_steps=None,
        ):
            assert turn_current()
            nav_calls.append(max_steps)
            return SimpleNamespace(id="job-1", state="queued")

    settings, _, _, _, _, pet = _make_pet(tmp_path)
    state = pet.states["robot-01"]
    state.enabled = True
    await pet._touch_from_body("robot-01", state.generation)
    pet.spatial = FakeSpatial()
    pet.coordinator = FakeCoord()
    settings.robot("robot-01").motion_enabled = True
    try:
        reg = build_active_tool_registry(pet, "robot-01")
        ts = pet.turn_states["robot-01"]
        ts.try_advance(priority=PRIORITY_HUMAN_SPEECH)
        gen = ts.generation
        turn = InteractionTurn("robot-01", gen, "human", "Go to mug", is_directed=True)
        for valid in (1, 12):
            res = (await reg.execute_batch(
                [ToolCall(f"ok-{valid}", "approach", {"target": "mug", "max_steps": valid}, gen)],
                turn,
                ts,
                endpoint_url="http://127.0.0.1:11434",
                motion_ready=True,
            ))[0]
            assert res.ok and res.data["max_steps"] == valid
        assert nav_calls == [1, 12]

        for invalid in (0, 13, True, False, 3.5, "2"):
            res = (await reg.execute_batch(
                [ToolCall(
                    f"bad-{invalid!r}",
                    "approach",
                    {"target": "mug", "max_steps": invalid},
                    gen,
                )],
                turn,
                ts,
                endpoint_url="http://127.0.0.1:11434",
                motion_ready=True,
            ))[0]
            assert res.ok is False
    finally:
        await pet.close()


async def test_coordinator_navigate_enforces_max_steps_budget(tmp_path):
    settings = _make_settings(tmp_path)
    settings.robots[0].motion_enabled = True
    rt = Runtime(settings)
    head = SpatialHead("robot-01")
    rt.coordinator.heads["robot-01"] = head
    rt.pet.heads["robot-01"] = head
    try:
        _seed_safe_grid(rt.spatial, "robot-01", head)
        await rt.coordinator.operator_arm("robot-01")
        job = rt.coordinator.navigate(
            "robot-01", goal=(6, 2), start=(2, 2), heading=0, max_steps=2,
        )
        await asyncio.wait_for(rt.coordinator.tasks[job.id], timeout=5)
        assert job.state == "succeeded", job
        assert job.result["status"] == "step_budget_reached"
        assert job.result["arrived"] is False
        assert job.result["steps_taken"] == 2
        assert job.result["max_steps"] == 2
        assert job.result["motor_authorized"] is False
    finally:
        await rt.pet.close()


# --- 7. Proactive reply length bound (400 default, respects explicit constraint) ---


async def test_proactive_reply_length_ceiling_and_constraint_override(tmp_path):
    _, _, _, _, _, pet = _make_pet(tmp_path)
    state = pet.states["robot-01"]
    state.enabled, state.generation = True, 1
    try:
        def check(text: str) -> str | None:
            return pet._validate_proactive_candidate_before_tts(
                "robot-01",
                state,
                text,
                change=SceneChange("touch_tap", "Tap", 1.0),
                generation=1,
                offered_at=time.monotonic(),
                recent_memory=(),
                grants=pet._capture_proactive_grants("robot-01", camera_consent_generation=None),
                private_memory_allowed=False,
                live_context_used=False,
                room_context_used=False,
                camera_derived=False,
                camera_generation=None,
                camera_context_generation=None,
                non_focus_exempt=False,
                newer_human_turn=lambda: False,
            )

        # 350 chars permitted by default (matches 400-char model schema); 401 rejected.
        assert check("A" * 350) == "A" * 350
        assert check("B" * 401) is None
        assert state.last_initiative_suppression == "model_reply_not_concise"

        # Explicit BehaviorConstraints.max_utterance_chars overrides default.
        from desk_robot.memory import BehaviorConstraints
        pet.memory.save_behavior_revision(
            "robot-01",
            0,
            character=pet.settings.robot("robot-01").persona,
            preferences=(),
            constraints=BehaviorConstraints(max_utterance_chars=120),
            note="short replies",
        )
        assert check("C" * 150) is None
        assert check("D" * 100) == "D" * 100
    finally:
        await pet.close()


# --- 8. HTTP typed errors, remote error redaction, and SQLITE_NOTADB ---


def test_http_turn_error_mapping_and_redaction(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "o" * 40)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", "s" * 40)
    settings = _make_settings(tmp_path)
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {'o' * 40}"}

    class BoomChat:
        def __init__(self, exc: Exception):
            self.exc = exc

        async def decide(self, context, tools, *, turn_generation=0):
            raise self.exc

    with TestClient(app) as client:
        rt = app.state.runtime
        rt.conversation.chat = BoomChat(ValueError("bad input field"))
        r422 = client.post("/v1/pet/robot-01/turn", headers=headers, json={"text": "hi"})
        assert r422.status_code == 422

        rt.conversation.chat = BoomChat(ModelDecisionError("secret stack trace"))
        r503 = client.post("/v1/pet/robot-01/turn", headers=headers, json={"text": "hi"})
        assert r503.status_code == 503
        assert r503.json()["detail"] == "Model backend unavailable"
        assert "secret stack trace" not in r503.text


async def test_remote_endpoint_redacts_local_tool_error(tmp_path):
    captured_contexts: list[dict] = []

    class ErrorThenSpeakChat:
        def __init__(self):
            self.step = 0

        async def decide(self, context, tools, *, turn_generation=0):
            captured_contexts.append(dict(context))
            self.step += 1
            if self.step == 1:
                return BrainDecision(
                    action="tool",
                    tool_calls=(ToolCall("c1", "remind", {
                        "op": "create", "scope": "invalid_scope",
                    }, turn_generation),),
                    turn_generation=turn_generation,
                )
            return BrainDecision(action="speak", text="Sorry.", turn_generation=turn_generation)

    _, _, _, _, _, pet = _make_pet(
        tmp_path,
        endpoint_url="https://api.example.com/v1",
        chat=ErrorThenSpeakChat(),
    )
    try:
        turn = InteractionTurn(
            robot_id="robot-01",
            turn_generation=0,
            role="human",
            text="Please set a reminder",
            is_directed=True,
        )
        await pet.run_brain_turn("robot-01", turn)
        summaries = captured_contexts[1]["tool_results"]
        assert summaries[0]["error"] == "local_tool_error"
    finally:
        await pet.close()


async def test_run_memory_maps_sqlite_notadb_to_503():
    def bad_db():
        exc = sqlite3.DatabaseError("file is not a database")
        exc.sqlite_errorcode = sqlite3.SQLITE_NOTADB
        raise exc

    with pytest.raises(HTTPException) as exc_info:
        await _run_memory(bad_db)
    assert exc_info.value.status_code == 503


# --- 9. Curly apostrophe folding on advice & temperature conversions ---


def test_curly_apostrophe_folding_in_voice_intents():
    import importlib.util
    path = (
        Path(__file__).resolve().parents[2]
        / "code" / "laptop" / "server" / "overlay" / "desk_robot_voice_intents.py"
    )
    spec = importlib.util.spec_from_file_location("dr_voice_intents_p1", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod._advice_only_request("What\u2019s the best way to dry a mug?") is True
    assert mod._advice_only_request("What's the best way to dry a mug?") is True


# --- 10. Strict boolean check on operator_edited in memory_provenance_label ---


def test_memory_provenance_label_uses_strict_bool_for_operator_edited():
    entry = Memory(
        robot_id="robot-01",
        event_id="evt_own_1",
        source_robot="robot-01",
        witnessed=True,
        kind="own_utterance",
        summary="Hello there",
        observed_at=100.0,
        confidence=1.0,
        operator_edited="yes",  # type: ignore[arg-type]
    )
    assert memory_provenance_label(entry) == "I sent for speech (playback unverified)"


@pytest.mark.parametrize("edge", ["correction", "stop", "initiative"])
async def test_brain_route_ownership_follows_directed_turn(tmp_path, edge, monkeypatch):
    cfg = _make_settings(tmp_path)
    rt = Runtime(cfg)
    rid = "robot-01"
    head = SpatialHead(rid)
    rt.coordinator.heads[rid] = rt.pet.heads[rid] = head
    _seed_safe_grid(rt.spatial, rid, head)
    jobs = []
    navigate = rt.coordinator.navigate

    def route(robot_id, *, label, session_id, turn_id, max_steps, **kwargs):
        assert label == "red keys"
        x = 2 + head.x_mm // 20
        job = navigate(robot_id, goal=(x + 2, 2), start=(x, 2), heading=0,
                       max_steps=max_steps, **kwargs)
        jobs.append(job)
        return job

    rt.coordinator.navigate = route
    ts = rt.pet.turn_states[rid]
    gen = ts.advance(priority=PRIORITY_HUMAN_SPEECH).value
    turn = InteractionTurn(rid, gen, "human", "Look closer", is_directed=True)
    original = head.command

    async def command(cmd):
        result = await original(cmd)
        if cmd.startswith("drive ") and head.x_mm == 20:
            if edge == "correction":
                ts.interrupt_for_human()
            elif edge == "stop":
                ts.on_stop()
            else:
                ts.advance(priority=PRIORITY_INITIATIVE)
        return result

    head.command = command
    try:
        now = time.monotonic()
        head.monotonic = lambda: now
        monkeypatch.setattr("desk_robot.controller.time", SimpleNamespace(monotonic=lambda: now))
        monkeypatch.setattr("desk_robot.controller.continuous_monotonic", lambda: now)
        await rt.apply_owner_permissions(rid, motion_enabled=True)
        now += 301.0
        rt.pet.states[rid].enabled = True
        await rt.pet._touch_from_body(rid, rt.pet.states[rid].generation)
        registry = build_active_tool_registry(rt.pet, rid)
        await registry.execute_batch(
            [ToolCall("go", "approach", {"target": "red keys", "max_steps": 2}, gen)],
            turn, ts, motion_ready=True,
        )
        job, = jobs
        assert rid not in rt.coordinator.permits
        await rt.coordinator.tasks[job.id]
        assert head.commands[-1] == "halt"
        assert not head.armed
        if edge == "initiative":
            assert job.state == "succeeded" and head.x_mm == 40
            now += 301.0
            gen = ts.advance(priority=PRIORITY_HUMAN_SPEECH).value
            await rt.pet._touch_from_body(rid, rt.pet.states[rid].generation)
            await registry.execute_batch(
                [ToolCall("again", "approach", {"target": "red keys", "max_steps": 1}, gen)],
                InteractionTurn(rid, gen, "human", "Closer", is_directed=True),
                ts, motion_ready=True,
            )
            assert len(jobs) == 2
            await rt.coordinator.tasks[jobs[1].id]
            assert jobs[1].state == "succeeded" and head.x_mm == 60, jobs[1].error
            assert rid not in rt.coordinator.permits
        else:
            assert head.x_mm == 20
            assert job.state == "cancelled" and job.result is None
            assert "turn" in job.error
        assert not any(k.startswith("_") for k in job.data())
    finally:
        await rt.close()


@pytest.mark.parametrize("retire", ["turn", "off_on", "fault", "planner"])
async def test_pet_approach_never_leaves_manual_authority(tmp_path, retire):
    rt = Runtime(_make_settings(tmp_path))
    rid = "robot-01"
    coord = rt.coordinator
    head = SpatialHead(rid)
    coord.heads[rid] = rt.pet.heads[rid] = head
    ts = rt.pet.turn_states[rid]
    gen = ts.advance(priority=PRIORITY_HUMAN_SPEECH).value

    async def preflight(robot_id):
        if retire == "turn":
            ts.on_stop()
        elif retire == "off_on":
            await rt.apply_owner_permissions(robot_id, motion_enabled=False)
            await rt.apply_owner_permissions(robot_id, motion_enabled=True)
        elif retire == "fault":
            head.safety_ready = False
            await rt.pet._touch_from_body(rid, rt.pet.states[rid].generation)

    try:
        await rt.apply_owner_permissions(rid, motion_enabled=True)
        _seed_safe_grid(rt.spatial, rid, head)
        rt.pet.states[rid].enabled = True
        await rt.pet._touch_from_body(rid, rt.pet.states[rid].generation)
        coord._hardware_preflight = preflight
        results = await build_active_tool_registry(rt.pet, rid).execute_batch(
            [ToolCall("go", "approach", {"target": "unseen"}, gen)],
            InteractionTurn(rid, gen, "human", "Go there", is_directed=True),
            ts, motion_ready=True,
        )
        if retire == "turn":
            assert not results
        else:
            assert not results[0].data.get("dispatched")
        assert not coord.jobs and rid not in coord.permits
        assert set(head.commands) <= {"halt"}
        with pytest.raises(OperationError, match="permit"):
            coord.navigate(rid, goal=(4, 2), start=(2, 2), heading=0)
    finally:
        await rt.close()
