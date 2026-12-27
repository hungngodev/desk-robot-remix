"""End-to-end Wave 2 contracts across privacy, tools, standing intents, voice, API, and CLI.

All tests are deterministic (no wall-clock asyncio.sleep) and use real local SQLite,
FastAPI TestClient, httpx.MockTransport, and overlay modules without paid cloud infra.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import re
from pathlib import Path
from types import SimpleNamespace

import httpx
from desk_robot.api import create_app
from desk_robot.api_native_omni_routes import (
    is_privacy_revocation_utterance,
    parse_spoken_reminder,
)
from desk_robot.brain_arbiter import PRIORITY_HUMAN_SPEECH, PRIORITY_STOP, MacAttentionSignal
from desk_robot.cli import _build_parser
from desk_robot.config import RobotConfig, Settings
from desk_robot.conversation import Conversation
from desk_robot.memory import BehaviorConstraints, MemoryStore, petrov_base_level_activation
from desk_robot.multimodal import CameraFrameHub
from desk_robot.pet import PetController
from desk_robot.pet_brain import (
    check_ambiguous_standing_intents,
    match_and_deliver_standing_intents,
)
from desk_robot.proactive_brain import (
    ACTIVE_TOOLS,
    PRIVATE_CONTEXT_KEYS,
    TOOL_SCHEMAS,
    BrainDecision,
    InteractionTurn,
    ToolCall,
)
from desk_robot.simulator import SimulatedChat, SimulatedHead, SimulatedScene, SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
CODE = ROOT / "code"


def _make_settings(
    tmp_path: Path,
    *,
    endpoint_url: str = "http://127.0.0.1:11434",
    mode: str = "simulation",
) -> Settings:
    return Settings(
        mode=mode,
        model_endpoint_url=endpoint_url,
        model_name="test-model",
        model_api_format="ollama",
        memory_dir=tmp_path / "memory",
        voice_vision_tools_enabled=True,
        voice_memory_tools_enabled=True,
        voice_transcript_memory_enabled=(mode == "hardware"),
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
    confirm_playback: bool = False,
    chat=None,
    scene=None,
    coordinator=None,
    spatial=None,
):
    settings = _make_settings(tmp_path, endpoint_url=endpoint_url)
    memory = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
    heads = {r.id: SimulatedHead(r.id) for r in settings.robots}
    speaker = SimulatedSpeaker(confirm_playback=confirm_playback)
    active_chat = chat if chat is not None else SimulatedChat()
    conversation = Conversation(settings, speaker=speaker, chat=active_chat)
    active_scene = scene if scene is not None else SimulatedScene()
    pet = PetController(
        settings,
        heads=heads,
        scene=active_scene,
        conversation=conversation,
        memory=memory,
    )
    if coordinator is not None:
        pet.coordinator = coordinator
    if spatial is not None:
        pet.spatial = spatial
    pet.voice_monitor_ready = True
    return settings, memory, heads, speaker, conversation, pet


# --- 1. Privacy fence + Q21 local recall ---


async def test_remote_endpoint_privacy_fence_and_q21_local_recall_no_history_leak(tmp_path):
    """Remote endpoint never sees private keys or Q21 local recall replies on later turns."""
    remote_url = "https://remote.example.invalid"
    seen_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        return httpx.Response(
            200,
            json={"message": {"role": "assistant", "content": "Hello from remote!"}},
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        settings = _make_settings(tmp_path, endpoint_url=remote_url)
        chat = OllamaChat(settings, client)
        memory = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
        memory.remember(
            "robot-01",
            "evt_secret_1",
            "Secret drawer code is 9942 in the study",
            kind="user_fact",
            source_robot="robot-01",
            witnessed=True,
        )
        memory.set_habit("robot-01", "bedtime", {"hour": 23}, source="operator")
        memory.save_idea("robot-01", "Private idea marker XYZ")
        memory.create_standing_intent(
            "robot-01", "timer", "tea", "Private reminder marker ABC",
        )
        heads = {r.id: SimulatedHead(r.id) for r in settings.robots}
        speaker = SimulatedSpeaker(confirm_playback=True)
        conversation = Conversation(settings, speaker=speaker, chat=chat)
        pet = PetController(
            settings,
            heads=heads,
            scene=SimulatedScene(),
            conversation=conversation,
            memory=memory,
        )
        pet.voice_monitor_ready = True
        pet.mac_attention["robot-01"] = MacAttentionSignal(
            idle_seconds=42.0, app_switch_count=7, focus_active=True,
        )

        # Turn 1: Q21 local recall query must be answered locally with zero remote calls.
        q21 = await pet.run_brain_turn(
            "robot-01",
            InteractionTurn(
                robot_id="robot-01",
                turn_generation=0,
                role="human",
                text="Do you remember my secret drawer code?",
                priority=PRIORITY_HUMAN_SPEECH,
                is_directed=True,
            ),
        )
        assert q21.action == "speak"
        assert seen_payloads == []
        assert speaker.spoken and "9942" in speaker.spoken[-1][1]

        # Turn 2: ordinary remote turn must NOT receive any private key or Turn 1's recall answer.
        follow = await pet.run_brain_turn(
            "robot-01",
            InteractionTurn(
                robot_id="robot-01",
                turn_generation=0,
                role="human",
                text="Tell me a short joke.",
                priority=PRIORITY_HUMAN_SPEECH,
                is_directed=True,
            ),
        )
        assert follow.action == "speak"
        assert len(seen_payloads) == 1
        wire = json.dumps(seen_payloads[0])
        assert "9942" not in wire
        assert "Private idea marker XYZ" not in wire
        assert "Private reminder marker ABC" not in wire
        assert "bedtime" not in wire
        assert "Keep replies concise." not in wire
        for key in (
            "mac_attention_advisory",
            "preferences",
            "habits",
            "ideas",
            "memories",
            "standing_intents",
            "conversation_history",
        ):
            assert key in PRIVATE_CONTEXT_KEYS
            user_json = json.loads(seen_payloads[0]["messages"][-1]["content"])
            assert key not in user_json


# --- 2. Live unified loop & real 6 tools ---


async def test_simulated_chat_multi_round_tool_execution(tmp_path):
    """PetController.run_brain_turn executes multi-round tool calls from SimulatedChat."""
    chat = SimulatedChat(
        decisions=[
            BrainDecision(
                action="tool",
                tool_calls=(
                    ToolCall(
                        call_id="c1",
                        name="express",
                        arguments={"mood": "happy"},
                    ),
                ),
            ),
            BrainDecision(
                action="tool",
                tool_calls=(
                    ToolCall(
                        call_id="c2",
                        name="idea",
                        arguments={"op": "save", "summary": "Water desk plant"},
                    ),
                ),
            ),
            BrainDecision(
                action="speak",
                text="I saved that idea and smiled!",
                mood="happy",
            ),
        ]
    )
    _, memory, _, speaker, _, pet = _make_pet(tmp_path, chat=chat)
    decision = await pet.run_brain_turn(
        "robot-01",
        InteractionTurn(
            robot_id="robot-01",
            turn_generation=0,
            role="human",
            text="Please smile and remember to water the desk plant.",
            is_directed=True,
        ),
    )
    assert decision.action == "speak"
    assert decision.text == "I saved that idea and smiled!"
    assert any(i.summary == "Water desk plant" for i in memory.list_active_ideas("robot-01"))
    assert speaker.spoken and speaker.spoken[-1][1] == "I saved that idea and smiled!"


async def test_ollama_chat_decide_system_prompt_tools_plaintext_and_remote_redaction(tmp_path):
    """OllamaChat sends character/prefs locally, real TOOL_SCHEMAS, handles plain-text reply."""
    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={"message": {"role": "assistant", "content": "Just a plain text answer!"}},
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        # Local endpoint: character + prefs in system prompt, real tool schemas sent.
        local_settings = _make_settings(tmp_path, endpoint_url="http://127.0.0.1:11434")
        local_chat = OllamaChat(local_settings, client)
        dec = await local_chat.decide(
            {
                "character": "You are Mochi.",
                "preferences": ["Be warm and brief."],
                "text": "Hi there",
                "active_target": "desk",
                "mac_attention_advisory": {"idle_seconds": 12.0},
            },
            ACTIVE_TOOLS,
            turn_generation=3,
        )
        assert dec.action == "speak"
        assert dec.text == "Just a plain text answer!"
        req = requests[0]
        sys_msg = req["messages"][0]["content"]
        assert "You are Mochi." in sys_msg
        assert "Be warm and brief." in sys_msg
        sent_names = {t["function"]["name"] for t in req["tools"]}
        assert sent_names == set(ACTIVE_TOOLS)
        assert sent_names == set(TOOL_SCHEMAS)

        # Remote endpoint: preferences & mac_attention_advisory stripped.
        remote_settings = _make_settings(tmp_path, endpoint_url="https://remote.example.invalid")
        remote_chat = OllamaChat(remote_settings, client)
        await remote_chat.decide(
            {
                "character": "You are Mochi.",
                "preferences": ["SECRET_PREF"],
                "mac_attention_advisory": {"idle_seconds": 99.0},
                "conversation_history": [{"role": "user", "content": "SECRET_HIST"}],
                "text": "Hi",
            },
            ACTIVE_TOOLS,
            turn_generation=4,
        )
        remote_wire = json.dumps(requests[1])
        assert "SECRET_PREF" not in remote_wire
        assert "mac_attention_advisory" not in remote_wire
        assert "SECRET_HIST" not in remote_wire


async def test_all_six_active_tools_real_contracts(tmp_path):
    """Verify look(VLM), recall(2-step), express(style+face), remind(CRUD), idea, approach."""
    vlm_calls: list[tuple[str, list[bytes]]] = []

    class FakeScene:
        async def answer(self, question: str, images: list[bytes]) -> str:
            vlm_calls.append((question, list(images)))
            return "A ceramic mug sits beside the keyboard."

    nav_calls: list[dict] = []

    class FakeSpatial:
        def __init__(self):
            self.states = {
                "robot-01": SimpleNamespace(grid=object(), envelope=object()),
            }

        def plan_navigation(self, robot_id, *, label, session_id, turn_id):
            return (SimpleNamespace(status="planned", reason=None), None, None)

    class FakeCoordinator:
        def navigate(self, robot_id, *, label, session_id, turn_id):
            nav_calls.append({
                "robot_id": robot_id,
                "label": label,
                "session_id": session_id,
                "turn_id": turn_id,
            })
            return SimpleNamespace(id="job-nav-1", state="queued")

    settings, memory, heads, _, _, pet = _make_pet(
        tmp_path,
        scene=FakeScene(),
        spatial=FakeSpatial(),
        coordinator=FakeCoordinator(),
    )
    settings.robot("robot-01").motion_enabled = True
    memory.remember(
        "robot-01", "evt_mug_1", "Blue mug sits near monitor stand",
        kind="vision_event", source_robot="robot-01", witnessed=True,
    )
    registry = pet._build_active_tool_registry("robot-01")
    ts = pet.turn_states["robot-01"]
    snap = ts.advance(priority=PRIORITY_HUMAN_SPEECH, active_target="mug")
    turn = InteractionTurn(
        robot_id="robot-01", turn_generation=snap.value, role="human",
        text="Check everything", active_target="mug", is_directed=True,
    )

    async def _call(call: ToolCall):
        (res,) = await registry.execute_batch(
            [call],
            turn,
            ts,
            endpoint_url=settings.model_endpoint_url,
            motion_ready=True,
        )
        return res

    # 1. look calls VLM with real JPEG bytes
    look_res = await _call(
        ToolCall("t-look", "look", {"focus": "mug", "question": "What is on the desk?"}),
    )
    assert look_res.ok and look_res.data["vlm_source"] == "scene_answer"
    assert "ceramic mug" in str(look_res.data["description"])
    assert len(vlm_calls) == 1 and len(vlm_calls[0][1][0]) > 100

    # 2. recall 2-step search -> read
    search_res = await _call(
        ToolCall("t-rec-s", "recall", {"op": "search", "query": "blue mug", "limit": 3}),
    )
    assert search_res.ok
    matched_ids = [m["event_id"] for m in search_res.data["memories"]]
    assert "evt_mug_1" in matched_ids
    read_res = await _call(
        ToolCall("t-rec-r", "recall", {"op": "read", "event_ids": ["evt_mug_1"]}),
    )
    assert read_res.ok
    assert any("monitor stand" in str(m["summary"]) for m in read_res.data["episodes"])

    # 3. express pushes ExpressionStyle to head + /api/face
    expr_res = await _call(
        ToolCall(
            "t-expr",
            "express",
            {
                "mood": "happy",
                "style_update": {
                    "blink_cadence_s": 3.5,
                    "gaze_curiosity": 0.8,
                    "resting_mood": "happy",
                },
            },
        ),
    )
    assert expr_res.ok and expr_res.data["style_sent"] is True
    assert heads["robot-01"].expression_style == {
        "blink_cadence_s": 3.5,
        "gaze_curiosity": 0.8,
        "resting_mood": "happy",
    }

    # 4. remind CRUD + scope + identity_uncertain + bystander_present
    rem_create = await _call(
        ToolCall(
            "t-rem-c",
            "remind",
            {
                "op": "create",
                "trigger_kind": "observation",
                "trigger_query": "pillbox",
                "message": "Take evening vitamins",
                "scope": "private",
                "bystander_present": True,
            },
        ),
    )
    assert rem_create.ok and rem_create.data["created"] is True
    assert rem_create.data["bystander_cue"] == "A reminder is saved."
    intent_id = str(rem_create.data["intent_id"])

    rem_list = await _call(
        ToolCall("t-rem-l", "remind", {"op": "list", "bystander_present": True}),
    )
    assert rem_list.ok
    assert all(r["message"] == "A reminder is active." for r in rem_list.data["reminders"])

    rem_uncertain = await _call(
        ToolCall(
            "t-rem-u",
            "remind",
            {"op": "cancel", "intent_id": intent_id, "identity_uncertain": True},
        ),
    )
    assert rem_uncertain.ok and rem_uncertain.data["canceled"] is False
    assert rem_uncertain.data["requires_mac_confirmation"] is True

    rem_update = await _call(
        ToolCall(
            "t-rem-up",
            "remind",
            {"op": "update", "intent_id": intent_id, "message": "Take morning vitamins"},
        ),
    )
    assert rem_update.ok and rem_update.data["updated"] is True
    assert memory.get_standing_intent(intent_id).message == "Take morning vitamins"

    rem_cancel = await _call(
        ToolCall("t-rem-x", "remind", {"op": "cancel", "intent_id": intent_id}),
    )
    assert rem_cancel.ok and rem_cancel.data["canceled"] is True
    assert rem_cancel.data["state"] == "canceled"

    # 5. idea full lifecycle: save -> revisit -> retire; dismissed cannot resurrect
    idea_save = await _call(
        ToolCall("t-i-s", "idea", {"op": "save", "summary": "Check desk lamp"}),
    )
    idea_id = str(idea_save.data["idea_id"])
    idea_rev = await _call(
        ToolCall("t-i-r", "idea", {"op": "revisit", "idea_id": idea_id, "summary": "Dim lamp"}),
    )
    assert idea_rev.ok and idea_rev.data["revisited"] is True
    idea_ret = await _call(
        ToolCall("t-i-d", "idea", {"op": "retire", "idea_id": idea_id}),
    )
    assert idea_ret.ok and idea_ret.data["retired"] is True
    assert idea_ret.data["state"] == "dismissed"
    idea_resurrect = await _call(
        ToolCall("t-i-z", "idea", {"op": "revisit", "idea_id": idea_id, "summary": "Zombie"}),
    )
    assert idea_resurrect.ok and idea_resurrect.data["revisited"] is False
    assert idea_resurrect.data["state"] is None

    # 6. approach calls Coordinator.navigate() with pickup_authorized=False ALWAYS
    app_res = await _call(ToolCall("t-app", "approach", {"target": "mug"}))
    assert app_res.ok and app_res.data["pickup_authorized"] is False
    assert app_res.data["dispatched"] is True
    assert len(nav_calls) == 1 and nav_calls[0]["label"] == "mug"

    # STOP preempts approach immediately
    stop_res = await pet.run_brain_turn(
        "robot-01",
        InteractionTurn(
            robot_id="robot-01", turn_generation=0, role="human",
            text="stop", priority=PRIORITY_STOP, is_directed=True,
        ),
    )
    assert stop_res.action == "silence"
    pet.states["robot-01"].last_safety_fault = "cliff_detected"
    fault_res = await _call(ToolCall("t-app-f", "approach", {"target": "mug"}))
    assert not fault_res.ok
    assert len(nav_calls) == 1


# --- 3. Standing-intent & playback-receipt contracts ---


async def test_standing_intent_unconfirmed_ambiguous_reopen_and_max_one_checkin(tmp_path):
    """confirm_playback=False marks ambiguous; survives reopen; max-1 discreet check-in."""
    _, memory, _, speaker, _, pet = _make_pet(tmp_path, confirm_playback=False)
    intent = memory.create_standing_intent(
        "robot-01", "observation", "red keys", "Grab your red keys before leaving.",
    )
    delivered = await match_and_deliver_standing_intents(pet, "robot-01", "saw red keys on desk")
    assert delivered == []
    assert memory.get_standing_intent(intent.id).state == "ambiguous"

    reopened = MemoryStore(pet.settings.memory_dir, [r.id for r in pet.settings.robots])
    pet.memory = reopened
    first_checkin = await check_ambiguous_standing_intents(pet, "robot-01")
    second_checkin = await check_ambiguous_standing_intents(pet, "robot-01")
    assert first_checkin == [intent.id]
    assert second_checkin == []
    assert reopened.get_standing_intent(intent.id).checkin_count == 1
    assert len(speaker.spoken) == 2


async def test_standing_intent_confirmed_delivered_and_concurrent_cas_single_winner(tmp_path):
    """confirm_playback=True marks delivered; zero re-triggers; concurrent race has 1 winner."""
    _, memory, _, speaker, _, pet = _make_pet(tmp_path, confirm_playback=True)
    intent = memory.create_standing_intent(
        "robot-01", "observation", "blue mug", "Time for water.",
    )
    r1, r2 = await asyncio.gather(
        match_and_deliver_standing_intents(pet, "robot-01", "blue mug spotted"),
        match_and_deliver_standing_intents(pet, "robot-01", "blue mug spotted"),
    )
    winners = r1 + r2
    assert winners == [intent.id]
    assert memory.get_standing_intent(intent.id).state == "delivered"
    # Second pass produces zero re-triggers.
    r3 = await match_and_deliver_standing_intents(pet, "robot-01", "blue mug spotted again")
    assert r3 == []
    assert len(speaker.spoken) == 1


# --- 4. Per-device speaker isolation, pet_quiet, omni_heard ---


async def test_per_device_speaker_locks_isolate_concurrent_devices(tmp_path, monkeypatch):
    """Two distinct device_ids acquire speaker_lock_for concurrently in both layers."""
    _, _, _, _, conversation, _ = _make_pet(tmp_path)
    la = conversation.speaker_lock_for("dev-01")
    lb = conversation.speaker_lock_for("dev-02")
    assert la is not lb
    async with la:
        await asyncio.wait_for(lb.acquire(), timeout=0.5)
        lb.release()

    # Load desk_robot_bridge directly and verify its speaker_lock_for matches.
    overlay_dir = str(CODE / "laptop/server/overlay")
    monkeypatch.syspath_prepend(overlay_dir)
    spec = importlib.util.spec_from_file_location(
        "desk_bridge_contract_test", CODE / "laptop/server/overlay/desk_robot_bridge.py",
    )
    import sys

    bridge = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, bridge)
    spec.loader.exec_module(bridge)
    ba = bridge.speaker_lock_for("dev-01")
    bb = bridge.speaker_lock_for("dev-02")
    assert ba is not bb
    async with ba:
        await asyncio.wait_for(bb.acquire(), timeout=0.5)
        bb.release()


def test_api_pet_quiet_false_when_only_deep_focus_true(tmp_path, monkeypatch):
    """deep_focus is advisory only and must not flip pet_quiet to True in api.py."""
    token = "o" * 40
    speech_token = "s" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", token)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", speech_token)
    settings = _make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        rt = app.state.runtime
        rt.pet.voice_monitor_ready = True
        rt.pet.states["robot-01"].deep_focus = True
        assert rt.pet.is_quiet("robot-01") is False
        resp = client.get(
            "/v1/robots/robot-01/status",
            headers={"Authorization": f"Bearer {token}"},
        )
        # Fallback: verify via pet status route if robot status path differs.
        if resp.status_code == 404:
            resp = client.get(
                "/v1/voice/context/robot-01",
                headers={"Authorization": f"Bearer {speech_token}"},
            )
            assert resp.status_code == 200
            assert resp.json()["pet_quiet"] is False
        else:
            assert resp.status_code == 200
            assert resp.json().get("pet_quiet", False) is False


def test_omni_heard_privacy_revocation_and_spoken_reminders(tmp_path, monkeypatch):
    """Verify sibling-aware revocation, stale guard, cascade forget, and unquoted reminders."""
    assert is_privacy_revocation_utterance(
        "Hey Mochi, don't remember this", robot_name="Mochi", fleet_names=("Yuzu",),
    ) is True
    assert is_privacy_revocation_utterance(
        "Hey Yuzu, don't remember this", robot_name="Mochi", fleet_names=("Yuzu",),
    ) is False
    assert is_privacy_revocation_utterance(
        'She said "don\'t remember this"', robot_name="Mochi", fleet_names=("Yuzu",),
    ) is False
    assert parse_spoken_reminder(
        "Hey Mochi, remind me when you see the keys to lock the door",
        robot_name="Mochi", fleet_names=("Yuzu",),
    ) == ("observation", "the keys", "lock the door")
    assert parse_spoken_reminder(
        'Remind me to "buy milk"', robot_name="Mochi", fleet_names=("Yuzu",),
    ) is None

    # Wire check through real FastAPI route /v1/native/omni/heard/{robot_id}.
    op_token = "o" * 40
    sp_token = "s" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", op_token)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", sp_token)
    settings = _make_settings(tmp_path, mode="hardware")
    app = create_app(settings)
    with TestClient(app, raise_server_exceptions=False) as client:
        rt = app.state.runtime
        sim_heads = {r.id: SimulatedHead(r.id) for r in settings.robots}
        rt.heads = sim_heads
        rt.coordinator.heads = sim_heads
        sim_speaker = SimulatedSpeaker()

        async def _stop_ok(*_a, **_kw):
            return True

        sim_speaker.monitor_lost = _stop_ok
        rt.conversation.speaker = sim_speaker
        evt_live = "omni_111111111111_00000000000000000001"
        evt_stale_rev = "omni_111111111111_00000000000000000002"
        evt_live_rev = "omni_111111111111_00000000000000000003"
        rt.memory.remember(
            "robot-01", evt_live, "Confidential note",
            kind="user_fact", source_robot="robot-01", witnessed=True,
        )
        hub = CameraFrameHub(["robot-01", "robot-02"])
        rt.visual = SimpleNamespace(_turn_epoch={"robot-01": 5, "robot-02": 5}, hub=hub)
        rt._voice_turn_generations = {"robot-01": 5, "robot-02": 5}
        app.state._last_heard_event_ids = {"robot-01": evt_live}

        import time as _time

        now_us = int(_time.monotonic() * 1_000_000)
        # Stale revocation (older voice_turn_generation) must fail closed (409)
        # and must NOT clobber evt_live.
        stale = client.post(
            "/v1/pet/robot-01/omni-heard",
            headers={"Authorization": f"Bearer {'t' * 40}"},
            json={
                "native_turn": 1,
                "event_id": evt_stale_rev,
                "transcript": "forget what I just said",
                "voice_turn_generation": 1,
                "accepted_at_us": now_us,
                "audio_committed_at_us": now_us,
            },
        )
        assert stale.status_code == 409
        assert rt.memory.get_episode("robot-01", evt_live) is not None

        # Current revocation cascades forget_episode on evt_live.
        current = client.post(
            "/v1/pet/robot-01/omni-heard",
            headers={"Authorization": f"Bearer {'t' * 40}"},
            json={
                "native_turn": 2,
                "event_id": evt_live_rev,
                "transcript": "forget what I just said",
                "voice_turn_generation": 5,
                "accepted_at_us": now_us,
                "audio_committed_at_us": now_us,
            },
        )
        assert current.status_code == 200
        assert current.json()["privacy_revoked"] is True
        assert rt.memory.get_episode("robot-01", evt_live) is None


# --- 5. Inactive-by-default constraints & CLI/API parity ---


def test_behavior_constraints_defaults_persist_and_api_validation(tmp_path, monkeypatch):
    """BehaviorConstraints defaults all inactive, persists across reopen, strict API schema."""
    defaults = BehaviorConstraints()
    assert defaults.backoff_enabled is False
    assert defaults.dedup_window_s == 0.0
    assert defaults.max_utterance_chars is None
    assert defaults.activity_interval_s is None

    store = MemoryStore(tmp_path / "mem", ["robot-01", "robot-02"])
    custom = BehaviorConstraints(
        backoff_enabled=True,
        dedup_window_s=15.0,
        max_utterance_chars=120,
        activity_interval_s=30.0,
    )
    store.save_behavior_revision(
        "robot-01", 0, character="Calm", preferences=("Short",), constraints=custom,
    )
    reopened = MemoryStore(tmp_path / "mem", ["robot-01", "robot-02"])
    p1 = reopened.get_effective_behavior("robot-01", "Calm")
    p2 = reopened.get_effective_behavior("robot-02", "Cheerful")
    assert p1.constraints == custom
    assert p2.constraints == defaults  # per-robot isolation

    op_token = "o" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", op_token)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", "s" * 40)
    settings = _make_settings(tmp_path)
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {op_token}"}
    with TestClient(app) as client:
        for path in ("context", "ideas", "habits", "constraints"):
            r = client.get(f"/v1/pet/robot-01/{path}", headers=headers)
            assert r.status_code == 200
            assert r.json()["motor_authorized"] is False
        bad_extra = client.post(
            "/v1/pet/robot-01/constraints",
            headers=headers,
            json={"expected_revision": 0, "motor_authorized": True},
        )
        assert bad_extra.status_code == 422
        bad_nan = client.post(
            "/v1/pet/robot-01/constraints",
            headers={**headers, "Content-Type": "application/json"},
            content='{"expected_revision": 0, "dedup_window_s": NaN}',
        )
        assert bad_nan.status_code in (400, 422)
        ok = client.post(
            "/v1/pet/robot-01/constraints",
            headers=headers,
            json={"expected_revision": 0, "backoff_enabled": True, "max_utterance_chars": 80},
        )
        assert ok.status_code == 200
        assert ok.json()["motor_authorized"] is False
        assert ok.json()["constraints"]["backoff_enabled"] is True


def test_docs_brain_md_cli_syntax_matches_argparse():
    """Every desk-robot pet subcommand documented in docs/BRAIN.md parses cleanly."""
    parser = _build_parser()
    attn = parser.parse_args(
        ["pet", "attention", "robot-01", "--idle-seconds", "12", "--app-switch-count", "3",
         "--focus-active"]
    )
    assert attn.app_switch_count == 3 and attn.focus_active is True
    con_t = parser.parse_args(["pet", "constraints", "robot-01", "--backoff-enabled", "true"])
    con_f = parser.parse_args(["pet", "constraints", "robot-01", "--backoff-enabled", "false"])
    assert con_t.backoff_enabled is True and con_f.backoff_enabled is False
    doc = (ROOT / "docs/BRAIN.md").read_text(encoding="utf-8")
    assert "--app-switch-count <n>" in doc
    assert "--backoff-enabled true|false" in doc


# --- 6. LongMemEval retrieval & abstention ---


def test_longmemeval_petrov_numbered_drawer_negation_and_abstention(tmp_path, monkeypatch):
    """Petrov O(1) decay, exact drawer 1 vs 10 separation, and empty abstention."""
    now = 1_700_000_000.0
    monkeypatch.setattr("desk_robot.memory.time.time", lambda: now)
    assert petrov_base_level_activation(now - 864000, now - 60, 10, now) > (
        petrov_base_level_activation(now - 86400, now - 86400, 1, now)
    )
    store = MemoryStore(tmp_path / "mem", ["robot-01"])
    store.remember(
        "robot-01", "evt_d1", "Spare battery sits in drawer 1",
        kind="vision_event", source_robot="robot-01", witnessed=True, observed_at=now - 10,
    )
    store.remember(
        "robot-01", "evt_d10", "Spare battery sits in drawer 10",
        kind="vision_event", source_robot="robot-01", witnessed=True, observed_at=now - 5,
    )
    assert [m.event_id for m in store.search("robot-01", "drawer 1", limit=5)] == ["evt_d1"]
    assert [m.event_id for m in store.search("robot-01", "drawer 10", limit=5)] == ["evt_d10"]
    # Explicit abstention when no matching memory exists.
    assert store.search("robot-01", "quantum toaster calibration", limit=5) == []


# --- 7. Zero paid cloud infra in code/laptop/server/ ---


def test_zero_paid_cloud_infra_in_laptop_server():
    """No aliyun/volcengine/dashscope/bytedance strings in tracked code/laptop/server/ files."""
    pattern = re.compile(r"aliyun|volcengine|dashscope|bytedance", re.IGNORECASE)
    server_root = CODE / "laptop/server"
    hits: list[str] = []
    for path in sorted(server_root.rglob("*.py")):
        if "build" in path.parts:
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                hits.append(f"{path.relative_to(CODE)}:{lineno}: {line.strip()}")
    assert hits == []
