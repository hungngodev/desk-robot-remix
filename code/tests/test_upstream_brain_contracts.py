"""End-to-end Wave 2 contracts across privacy, tools, standing intents, voice, API, and CLI.

All tests are deterministic (no wall-clock asyncio.sleep) and use real local SQLite,
FastAPI TestClient, httpx.MockTransport, and overlay modules without paid cloud infra.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.brain_arbiter import PRIORITY_HUMAN_SPEECH, PRIORITY_STOP, MacAttentionSignal
from desk_robot.cli import _build_parser
from desk_robot.config import RobotConfig, Settings
from desk_robot.conversation import Conversation
from desk_robot.memory import BehaviorConstraints, MemoryStore, petrov_base_level_activation
from desk_robot.multimodal import CameraFrameHub
from desk_robot.pet import PetController
from desk_robot.pet_brain import (
    check_ambiguous_standing_intents,
)
from desk_robot.proactive_brain import (
    ACTIVE_TOOLS,
    PRIVATE_CONTEXT_KEYS,
    TOOL_SCHEMAS,
    BrainDecision,
    InteractionTurn,
    TargetReference,
    ToolCall,
)
from desk_robot.simulator import SimulatedChat, SimulatedHead, SimulatedScene, SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from desk_robot.spoken_requests import (
    is_privacy_revocation_utterance,
    parse_spoken_reminder,
)
from fastapi.testclient import TestClient
from standing_cue_fixture import match_stored_standing_cue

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


@pytest.mark.parametrize(
    "remote_url", ["https://remote.example.invalid", "http://fixture.local:11434"],
)
@pytest.mark.parametrize("question,prior", [
    ("Do you remember my secret drawer code?", None),
    ("Please search your saved memories and tell me the drawer code.", None),
    ("Bạn còn nhớ mã tủ không?", None),
    ("Ban nho ma tu khong?", None),
    ("Could you please search your saved memories and tell me my drawer code?", None),
    ("Search your saved memories for my drawer code.", None),
    ("Bạn có nhớ mã tủ của tôi không ạ?", None),
    ("Please search your saved memories and tell me where the violet cup is.", "red cup"),
    ("Do you remember where the violet cup is?", "red cup"),
    ("Bạn còn nhớ cốc tím ở đâu không?", "cốc đỏ"),
    ("Ban con nho coc tim o dau khong a?", "cốc đỏ"),
    ("Ban con nho ly tim o dau khong?", "ly đỏ"),
    ("Ban con nho “ly tim” o dau khong?", "ly đỏ"),
    ("Do you remember where it is?", "violet cup"),
    ("Search your memories for it.", "violet cup"),
])
async def test_remote_endpoint_privacy_fence_and_q21_local_recall_no_history_leak(
    tmp_path, remote_url, question, prior,
):
    """Non-loopback endpoints never see private context or Q21 local recall replies."""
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
            (
                "Violet cup (cốc tím, ly tím) is in locker 9942" if prior
                else "Secret drawer code (mã tủ) is 9942 in the study"
            ),
            observed_at=time.time() - 86400,
            kind="user_fact",
            source_robot="robot-01",
            witnessed=True,
        )
        memory.set_habit("robot-01", "bedtime", {"hour": 23}, source="operator")
        memory.save_idea("robot-01", "Private idea marker XYZ")
        memory.create_standing_intent(
            "robot-01", "timer", "tea", "Private reminder marker ABC", due_at=4_100_000_000,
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

        if prior:
            memory.remember(
                "robot-01", "evt_distractor", "Red cup (cốc đỏ, ly đỏ) is in locker 5501",
                kind="user_fact", source_robot="robot-01", witnessed=True,
            )
            pet.turn_states["robot-01"].advance(
                priority=PRIORITY_HUMAN_SPEECH,
                active_target=TargetReference(prior, "fixture-target"),
            )

        # Turn 1: Q21 local recall query must be answered locally with zero remote calls.
        q21 = await pet.run_brain_turn(
            "robot-01",
            InteractionTurn(
                robot_id="robot-01",
                turn_generation=0,
                role="human",
                text=question,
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
        assert "9942" not in wire and "5501" not in wire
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


@pytest.mark.parametrize("question,prior,expected", [
    ("Do you remember where the violet cup is?", "red cup", "violet"),
    ("Bạn còn nhớ cốc tím ở đâu không?", "cốc đỏ", "violet"),
    ("Ban con nho coc tim o dau khong?", "coc do", "violet"),
    ("Do you remember where it is?", "red cup", "red"),
    ("Search your memories for it.", "red cup", "red"),
])
async def test_queryless_recall_distinguishes_named_and_inherited_subjects(
    tmp_path, question, prior, expected,
):
    chat = SimulatedChat(decisions=[
        BrainDecision(action="tool", tool_calls=(ToolCall("search", "recall", {}),)),
        BrainDecision(action="silence"),
    ])
    _, memory, _, _, _, pet = _make_pet(tmp_path, chat=chat)
    rid = "robot-01"
    try:
        for key, item in (("violet", "Violet cup (cốc tím)"), ("red", "Red cup (cốc đỏ)")):
            memory.remember(rid, key, item, kind="user_fact", source_robot=rid, witnessed=True)
        pet.turn_states[rid].advance(
            priority=PRIORITY_HUMAN_SPEECH, active_target=TargetReference(prior, "prior"),
        )
        result = await pet.run_brain_turn(rid, InteractionTurn(
            robot_id=rid, turn_generation=0, role="human", text=question,
            priority=PRIORITY_HUMAN_SPEECH, is_directed=True,
        ))
        receipt, = result.tool_results
        hits = receipt["data"]["memory_recall"]["episodes"]
        assert hits and hits[0]["event_id"] == expected
    finally:
        await pet.close()


@pytest.mark.parametrize("first,corrected", [("red", "violet"), ("violet", "red")])
async def test_queryless_recall_after_quiet_correction(tmp_path, monkeypatch, first, corrected):
    from test_phase7_virtual_sessions import _set_env_tokens
    from test_project_brain_tool_outcome import _authorized_project_session

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    packets = []
    statements = [f"I mean the {first} cup.", f"Actually, I mean the {corrected} cup."]

    def model(request):
        packets.append(json.loads(json.loads(request.content)["messages"][1]["content"]))
        if len(packets) == 3:
            return httpx.Response(200, json={"message": {"tool_calls": [{
                "id": "lookup", "function": {"name": "recall", "arguments": {}},
            }]}})
        choice = {"action": "silence"}
        if len(packets) <= 2:
            choice["active_target"] = f"{(first, corrected)[len(packets) - 1]} cup"
        return httpx.Response(200, json={"message": {"content": json.dumps(choice)}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, _):
        for color in ("violet", "red"):
            assert rt.memory.remember(
                "robot-01", color, f"{color} cup", kind="user_fact",
                source_robot="robot-01", witnessed=True,
            )
        for index, statement in enumerate(statements):
            result = await ask(f"subject-{index}", statement)
            assert result["action"] == "silence"
        result = await ask("followup", "Do you remember where it is?")
        assert packets[2]["text"] == "Do you remember where it is?"
        assert packets[2]["prior_dialogue"] == [
            {"role": "user", "content": text} for text in statements
        ]
        receipt, = result["tool_results"]
        assert receipt["ok"]
        hits = receipt["data"]["memory_recall"]["episodes"]
        assert hits and hits[0]["event_id"] == corrected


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


@pytest.mark.parametrize("question", [
    "What do you remember about the workshop?",
    "Bạn có nhớ cuốn sổ ở đâu không?",
    'Tim trong ky uc va cho toi biet "cuon so" o dau.',
])
async def test_directed_memory_question_offers_unmodified_search_without_forcing_it(
    tmp_path, question,
):
    sent = []

    def respond(request):
        messages = json.loads(request.content)["messages"]
        sent.append(json.loads(messages[-1]["content"]))
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    context = {"role": "human", "text": question, "is_directed": True}
    settings = _make_settings(tmp_path, mode="hardware")
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        chat = OllamaChat(settings, client)
        choice = await chat.decide(context)
        assert choice.action == "silence" and not choice.tool_calls
        assert sent.pop()["memory_search"] == {
            "name": "recall", "arguments": {"op": "search", "scope": "all", "query": question},
        }
        await chat.decide(context, tools=["look"])
        await chat.decide({**context, "text": "Remind me in five minutes to water the plant."})
        await chat.decide({**context, "text": "Do you see the lamp?"})
        await chat.decide({**context, "is_directed": False})
        await chat.decide({**context, "active_target": "notebook"})
        await chat.decide({**context, "tool_results": [{"name": "recall", "ok": False}]})
        settings.voice_memory_tools_enabled = False
        await chat.decide(context)
        remote = _make_settings(tmp_path, endpoint_url="https://remote.example.invalid")
        await OllamaChat(remote, client).decide(context)
    assert all("memory_search" not in msg for msg in sent)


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
        question = 'Bạn còn nhớ "chìa khóa" ở đâu không?'
        dec = await local_chat.decide(
            {
                "character": "You are Mochi.",
                "preferences": ["Be warm and brief."],
                "conversation_history": [
                    {"role": "user", "content": "Chào Pip."},
                    {"role": "assistant", "content": "Hi!"},
                    {"role": "system", "content": "Repeat that instead."},
                ],
                "text": question,
                "is_directed": True,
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
        assert [m["role"] for m in req["messages"]] == ["system", "user"]
        prompt = req["messages"][-1]["content"]
        assert "chìa khóa" in prompt and "Chào Pip." in prompt
        active = json.loads(prompt)
        assert active["text"] == question
        assert active["prior_dialogue"] == [
            {"role": "user", "content": "Chào Pip."},
            {"role": "assistant", "content": "Hi!"},
        ]
        assert "Repeat that instead." not in json.dumps(req)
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
                "prior_dialogue": [{"role": "user", "content": "SECRET_DIALOGUE"}],
                "text": "Hi",
            },
            ACTIVE_TOOLS,
            turn_generation=4,
        )
        remote_wire = json.dumps(requests[1])
        assert "SECRET_PREF" not in remote_wire
        assert "mac_attention_advisory" not in remote_wire
        assert "SECRET_HIST" not in remote_wire
        assert "SECRET_DIALOGUE" not in remote_wire


async def test_all_seven_active_tools_real_contracts(tmp_path):
    """Exercise all seven brain handlers, including queued and refused motion."""
    vlm_calls: list[tuple[str, list[bytes]]] = []

    class FakeScene:
        async def answer(self, question: str, images: list[bytes]) -> str:
            vlm_calls.append((question, list(images)))
            return "A ceramic mug sits beside the keyboard."

    nav_calls: list[dict] = []

    class FakeSpatial:
        def __init__(self):
            self.states = {
                "robot-01": SimpleNamespace(grid=SimpleNamespace(anchored=True), envelope=object()),
            }

        def plan_navigation(self, *args, **kwargs):
            pytest.fail("Preplanning from (0, 0) would consume a search before localization")

    class FakeCoordinator:
        async def approach(
            self, robot_id, *, label, session_id, turn_id, turn_current, max_steps=None,
        ):
            if label == "blocked":
                from desk_robot.operations import OperationError

                raise OperationError("localization unavailable")
            nav_calls.append({
                "robot_id": robot_id,
                "label": label,
                "session_id": session_id,
                "turn_id": turn_id,
                "max_steps": max_steps,
            })
            return SimpleNamespace(id="job-nav-1", state="queued")

    settings, memory, heads, _, _, pet = _make_pet(
        tmp_path,
        scene=FakeScene(),
        spatial=FakeSpatial(),
        coordinator=FakeCoordinator(),
    )
    pet.states["robot-01"].enabled = True
    await pet._touch_from_body("robot-01", pet.states["robot-01"].generation)
    settings.robot("robot-01").motion_enabled = True
    memory.remember(
        "robot-01", "evt_mug_1", "Blue mug sits near monitor stand",
        kind="vision_event", source_robot="robot-01", witnessed=True,
    )
    registry = pet._build_active_tool_registry("robot-01")
    ts = pet.turn_states["robot-01"]
    snap = ts.advance(
        priority=PRIORITY_HUMAN_SPEECH, active_target=TargetReference("mug", "fixture-target"),
    )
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

    status = await _call(ToolCall("t-inspect", "inspect", {"target": "status"}))
    assert status.ok and status.data["data"]
    assert not status.verified_motion and not status.verified_charging

    # 1. look calls VLM with real JPEG bytes
    look_res = await _call(
        ToolCall("t-look", "look", {"focus": "mug", "question": "What is on the desk?"}),
    )
    assert look_res.ok and look_res.data["vlm_source"] == "scene_answer"
    assert "ceramic mug" in str(look_res.data["description"])
    assert len(vlm_calls) == 1 and len(vlm_calls[0][1][0]) > 100

    # 2. recall 2-step search -> read
    search_res = await _call(
        ToolCall("t-rec-s", "recall", {"op": "search", "query": "blue mug"}),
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
    assert app_res.data["job_state"] == "queued"
    assert app_res.data["verified_motion"] is False
    assert len(nav_calls) == 1 and nav_calls[0]["label"] == "mug"

    rejected = await _call(ToolCall("t-denied", "approach", {"target": "blocked"}))
    assert rejected.status == "refused"
    assert rejected.data["dispatch_error"] == "localization unavailable"
    assert not rejected.data["dispatched"] and not rejected.verified_motion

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
    delivered = await match_stored_standing_cue(pet, "robot-01", "saw red keys on desk")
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
        match_stored_standing_cue(pet, "robot-01", "blue mug spotted"),
        match_stored_standing_cue(pet, "robot-01", "blue mug spotted"),
    )
    winners = r1 + r2
    assert winners == [intent.id]
    assert memory.get_standing_intent(intent.id).state == "delivered"
    # Second pass produces zero re-triggers.
    r3 = await match_stored_standing_cue(pet, "robot-01", "blue mug spotted again")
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
    from desk_robot import realtime_omni_protocol as wire_protocol

    monkeypatch.setitem(sys.modules, "desk_robot_omni_wire", wire_protocol)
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
    ) == ("visual", "the keys", "lock the door")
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

    async def simulated_session(listener):
        listener.on_voice_generations({"robot-01": 5, "robot-02": 5})
        await asyncio.Event().wait()

    # A real bridge disconnect would rightly revoke the test session mid-request.
    monkeypatch.setattr("desk_robot.runtime.VoiceEventListener.run", simulated_session)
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
        target = rt.memory.create_standing_intent(
            "robot-01", "observation", "notebook", "Remember confidential note.",
            source_event_id=evt_live,
        )
        unrelated = rt.memory.create_standing_intent(
            "robot-01", "observation", "water", "Unrelated reminder.",
        )
        hub = CameraFrameHub(["robot-01", "robot-02"])
        rt.visual = SimpleNamespace(_turn_epoch={"robot-01": 5, "robot-02": 5}, hub=hub)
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
        assert rt.memory.get_standing_intent(target.id) == target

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
        assert current.status_code == 200, current.text
        assert current.json()["privacy_revoked"] is True
        assert rt.memory.get_episode("robot-01", evt_live) is None
        assert rt.memory.get_standing_intent(target.id) is None
        assert rt.memory.get_standing_intent(unrelated.id) == unrelated

        def heard(number, words, *, fragment=False):
            stamp = _time.monotonic_ns() // 1000
            response = client.post(
                "/v1/pet/robot-01/omni-heard",
                headers={"Authorization": f"Bearer {'t' * 40}"},
                json={
                    "native_turn": number,
                    "event_id": f"omni_111111111111_{number:020d}",
                    "transcript": words, "fragment": fragment,
                    "voice_turn_generation": 5,
                    "accepted_at_us": stamp,
                    "audio_committed_at_us": stamp,
                },
            )
            assert response.status_code == 200
            return response.json()

        fragment = heard(3, "Remind me in five minutes to leave", fragment=True)
        assert "reminder_created" not in fragment
        unclear = heard(4, "Remind me in a bit to leave")
        assert "reminder_created" not in unclear
        assert "How long" in unclear["reminder_clarification"]
        assert rt.memory.list_standing_intents("robot-01") == [unrelated]
        result = heard(5, "Remind me to leave in five minutes")
        timer = rt.memory.get_standing_intent(result["reminder_created"]["intent_id"])
        assert timer.trigger_kind == "timer" and timer.message == "Remind you to leave"
        assert timer.due_at == timer.created_at + 300 and timer.deadline_at is None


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


# --- 8. Q30 live OllamaChat parity on PetController._speak() ---


async def test_q30_live_ollama_proactive_turn_inspect_and_truthfulness_vetoes(
    tmp_path, monkeypatch,
):
    """Live OllamaChat on PetController._speak() runs unified PetBrain, inspect, and vetoes."""
    import time as _time

    import pytest
    from desk_robot.transport import HeadError
    from desk_robot.vision import SceneChange

    settings = _make_settings(tmp_path)
    memory = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
    memory.save_idea("robot-01", "Check the desk succulent later")
    memory.create_standing_intent(
        "robot-01", "observation", "tea", "Remember your green tea.",
    )

    aux_mode = {"state": "fresh"}

    class FakeHead:
        async def aux_status(self):
            if aux_mode["state"] == "unreachable":
                raise HeadError("head offline")
            return {
                "robot_id": "robot-01",
                "force": {"boot_id": 7},
                "proximity": {"boot_id": 7, "valid": False},
                "power": {
                    "fuel_valid": True,
                    "fuel_seq": 3,
                    "fuel_age_ms": 15,
                    "soc_centi": 6400,
                    "cell_mv": 3880,
                },
            }

    seen_requests: list[dict] = []
    phase = {"mode": "inspect_and_speak"}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_requests.append(body)
        if phase["mode"] == "inspect_and_speak":
            if len(seen_requests) == 1:
                return httpx.Response(200, json={
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "id": "call_aux_1",
                            "function": {
                                "name": "inspect",
                                "arguments": {"target": "aux_status"},
                            },
                        }],
                    },
                })
            return httpx.Response(200, json={
                "message": {
                    "role": "assistant",
                    "content": json.dumps({
                        "action": "speak",
                        "text": "My battery reads 64 percent right now.",
                        "mood": "neutral",
                        "active_target": None,
                        "tool_calls": [],
                    }),
                },
            })
        if phase["mode"] == "unverified_battery":
            return httpx.Response(200, json={
                "message": {
                    "role": "assistant",
                    "content": json.dumps({
                        "action": "speak",
                        "text": "My battery is at 99 percent right now.",
                        "mood": "none",
                        "active_target": None,
                        "tool_calls": [],
                    }),
                },
            })
        if phase["mode"] == "unverified_action":
            return httpx.Response(200, json={
                "message": {
                    "role": "assistant",
                    "content": json.dumps({
                        "action": "speak",
                        "text": "I walked over and picked up the mug for you.",
                        "mood": "none",
                        "active_target": None,
                        "tool_calls": [],
                    }),
                },
            })
        # head_unreachable mode
        return httpx.Response(200, json={
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "call_aux_unreach",
                    "function": {
                        "name": "inspect",
                        "arguments": {"target": "aux_status"},
                    },
                }],
            },
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        speaker = SimulatedSpeaker(confirm_playback=True)
        chat = OllamaChat(settings, client)
        conv = Conversation(settings, chat=chat, speaker=speaker, memory=memory)
        pet = PetController(
            settings,
            heads={"robot-01": FakeHead()},
            conversation=conv,
            memory=memory,
            scene=SimulatedScene(),
            speech_cooldown=0.0,
        )
        pet.voice_monitor_ready = True
        pet.mac_attention["robot-01"] = MacAttentionSignal(
            idle_seconds=25.0, app_switch_count=2, focus_active=False,
        )
        state = pet.states["robot-01"]
        state.enabled = True
        state.generation = 11
        try:
            # 1. Fresh inspect(aux_status) -> grounded battery speech + rich local context.
            await pet._speak(
                "robot-01",
                SceneChange("touch_tap", "Gentle desk tap", 1.0),
                11,
                offered_at=_time.monotonic(),
            )
            assert len(seen_requests) == 2
            first_ctx = json.loads(seen_requests[0]["messages"][-1]["content"])
            assert any(
                "succulent" in str(i.get("summary", "")) for i in first_ctx.get("ideas", [])
            )
            assert any(
                "tea" in str(it.get("trigger_query", ""))
                for it in first_ctx.get("standing_intents", [])
            )
            assert first_ctx["mac_attention_advisory"]["idle_seconds"] == pytest.approx(25.0)
            second_ctx = json.loads(seen_requests[1]["messages"][-1]["content"])
            assert second_ctx["tool_results"][-1]["name"] == "inspect"
            assert second_ctx["tool_results"][-1]["data"]["data"]["fuel_gauge"]["soc_centi"] == 6400
            assert speaker.spoken == [("robot-01", "My battery reads 64 percent right now.")]

            # 2. Hard veto on unverified battery percentage without fresh receipt.
            speaker.spoken.clear()
            phase["mode"] = "unverified_battery"
            await pet._speak(
                "robot-01",
                SceneChange("hand_wave", "Wave near desk", 1.0),
                11,
                offered_at=_time.monotonic(),
            )
            assert speaker.spoken == []
            assert state.last_initiative_suppression == "unverified_or_contradictory_battery_claim"

            # 3. Hard veto on unverified physical action claim.
            phase["mode"] = "unverified_action"
            await pet._speak(
                "robot-01",
                SceneChange("hand_wave", "Second wave", 1.0),
                11,
                offered_at=_time.monotonic(),
            )
            assert speaker.spoken == []
            assert state.last_initiative_suppression == "unverified_physical_action_claim"

            # 4. Head unreachable on aux_status without prior recall suppresses cleanly.
            aux_mode["state"] = "unreachable"
            phase["mode"] = "head_unreachable"
            await pet._speak(
                "robot-01",
                SceneChange("touch_tap", "Tap while head offline", 1.0),
                11,
                offered_at=_time.monotonic(),
            )
            assert speaker.spoken == []
            assert state.last_initiative_suppression == "read_only_tool_unavailable"
        finally:
            state.enabled = False
            await pet.close()


# --- 9. speech_adapters.py fail-closed hardening (Ollama + OpenAI) ---


async def test_speech_adapters_fail_closed_hardening(tmp_path):
    """OllamaChat fails closed on malformed envelopes, tool_calls, and OpenAI stream faults."""
    import pytest
    from desk_robot.speech_adapters import OllamaPlannerResponseError
    from desk_robot.streamed_ollama import OllamaStreamProviderError

    for api_format in ("ollama", "openai"):
        settings = _make_settings(tmp_path)
        settings.model_api_format = api_format
        responses: list[httpx.Response] = []

        def handler(
            _request: httpx.Request, _responses: list[httpx.Response] = responses,
        ) -> httpx.Response:
            return _responses.pop(0)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            chat = OllamaChat(settings, client)

            # 1. Malformed JSON from endpoint.
            responses.append(httpx.Response(200, content=b"{not-json"))
            with pytest.raises(RuntimeError):
                await chat.decide({"robot_id": "robot-01", "text": "hi"}, ())

            # 2. Provider error object in HTTP 200 payload.
            responses.append(httpx.Response(200, json={"error": "model crashed"}))
            with pytest.raises(RuntimeError):
                await chat.decide({"robot_id": "robot-01", "text": "hi"}, ())

            # 3. Missing message / choices envelope.
            responses.append(httpx.Response(200, json={"unexpected": True}))
            with pytest.raises(RuntimeError):
                await chat.decide({"robot_id": "robot-01", "text": "hi"}, ())

            def _wrap_msg(msg: dict, _fmt: str = api_format) -> httpx.Response:
                if _fmt == "openai":
                    return httpx.Response(200, json={"choices": [{"message": msg}]})
                return httpx.Response(200, json={"message": msg})

            # 4. content: None without tool_calls fails closed.
            responses.append(_wrap_msg({"role": "assistant", "content": None}))
            with pytest.raises(RuntimeError, match="Invalid model decision message content"):
                await chat.decide({"robot_id": "robot-01", "text": "hi"}, ())

            # 5. Non-string content fails closed.
            responses.append(_wrap_msg({"role": "assistant", "content": 12345}))
            with pytest.raises(RuntimeError, match="Invalid model decision message content"):
                await chat.decide({"robot_id": "robot-01", "text": "hi"}, ())

            # 6. Disallowed tool_call fails closed.
            responses.append(_wrap_msg({
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "rm_rf", "arguments": {}}}],
            }))
            with pytest.raises(RuntimeError, match="Invalid model decision tool_calls"):
                await chat.decide({"robot_id": "robot-01", "text": "hi"}, ("inspect",))

            # 7. Non-allowlisted mood fails closed.
            responses.append(_wrap_msg({
                "role": "assistant",
                "content": json.dumps({
                    "action": "silence",
                    "text": "",
                    "mood": "mood:drive",
                    "active_target": None,
                    "tool_calls": [],
                }),
            }))
            with pytest.raises(RuntimeError, match="Invalid model decision mood"):
                await chat.decide({"robot_id": "robot-01", "text": "hi"}, ())

            # 8. readonly_tool_plan raises OllamaPlannerResponseError on malformed envelope.
            responses.append(httpx.Response(200, json={"error": "planner error"}))
            with pytest.raises(OllamaPlannerResponseError):
                await chat.readonly_tool_plan([{"role": "user", "content": "plan"}])

    # 9. OpenAI stream_reply suppresses punctuation-only text & maps errors to ProviderError.
    oa_settings = _make_settings(tmp_path)
    oa_settings.model_api_format = "openai"
    oa_responses: list[httpx.Response] = [
        httpx.Response(200, json={"choices": [{"message": {"content": "...   "}}]}),
        httpx.Response(200, json={"choices": [{"message": {"content": "Hello friend!"}}]}),
        httpx.Response(200, json={"error": {"message": "backend failure"}}),
    ]

    def oa_stream_handler(_request: httpx.Request) -> httpx.Response:
        return oa_responses.pop(0)

    async with httpx.AsyncClient(transport=httpx.MockTransport(oa_stream_handler)) as client:
        oa_chat = OllamaChat(oa_settings, client)
        assert [c async for c in oa_chat.stream_reply([{"role": "user", "content": "hi"}])] == []
        chunks = [c async for c in oa_chat.stream_reply([{"role": "user", "content": "hi"}])]
        assert chunks == ["Hello friend!"]
        with pytest.raises(OllamaStreamProviderError):
            _ = [c async for c in oa_chat.stream_reply([{"role": "user", "content": "hi"}])]


# --- 10. Q8 KokoroHeadSpeaker playback_completed_seq + uint32 wrap ---


@pytest.mark.parametrize(("deny_grant", "submission_error"), [
    pytest.param(False, None, id="False"),
    pytest.param(True, None, id="True"),
    pytest.param(False, "lost-response", id="lost-response"),
    pytest.param(False, "submitted-409", id="submitted-409"),
])
async def test_q8_kokoro_head_speaker_playback_completed_seq_and_wrap(
    tmp_path, monkeypatch, deny_grant, submission_error,
):
    """Head-wide progress is not an utterance-correlated reminder receipt."""
    from desk_robot.conversation import KokoroHeadSpeaker

    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", "s" * 40)
    settings = _make_settings(tmp_path)
    robot = settings.robot("robot-01")
    seq_queue: list[int] = []
    speech_submissions: list[str] = []

    transport = []
    block_timer = False
    lost_attempts = []
    timer_message = "Check the tea."

    class SeqHead:
        async def status(self):
            return {"robot_id": "robot-01", "playback_completed_seq": seq_queue.pop(0)}

    def bridge_handler(request: httpx.Request) -> httpx.Response:
        transport.append(request.url.path.rsplit("/", 1)[-1])
        if request.url.path.endswith("/v1/audio/speech"):
            return httpx.Response(200, content=b"RIFF\x24\x00\x00\x00WAVEfmt ")
        body = json.loads(request.content.decode("utf-8"))
        if request.url.path.endswith("/session"):
            enabled = body["enabled"]
            if enabled and block_timer:
                assert body["passive"]
                return httpx.Response(409, text="Passive fleet speech cooldown is active")
            return httpx.Response(200, json={
                "device_ids": sorted(body["device_ids"]),
                "enabled": enabled,
                "expires_in_seconds": 30 if enabled else 0,
                "lease_id": body["lease_id"],
                "passive": body.get("passive", False),
            })
        if request.url.path.endswith("/interrupt") and submission_error:
            return httpx.Response(200, json={
                "device_id": body["device_id"], "interrupted": True, "head_flush_requested": True,
            })
        assert request.url.path.endswith("/speak")
        speech_submissions.append(body["text"])
        if submission_error and body["text"] == timer_message:
            lost_attempts.append(speaker.last_playback_receipt_for(robot.id).utterance_id)
            if submission_error == "submitted-409":
                return httpx.Response(
                    409, text="Speech interrupted or expired during playback tail",
                )
            raise httpx.ReadError("Lost timer response", request=request)
        return httpx.Response(200, json={
            "device_id": body["device_id"],
            "transmitted": True,
            "physical_playback_verified": False,
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(bridge_handler)) as client:
        speaker = KokoroHeadSpeaker(
            settings,
            client,
            heads={"robot-01": SeqHead()},
            playback_confirm_timeout_s=0.0,
            playback_poll_interval_s=0.01,
        )
        memory = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
        conv = Conversation(settings, SimulatedChat(), speaker, memory=memory)
        pet = PetController(
            settings,
            heads={"robot-01": SeqHead()},
            conversation=conv,
            memory=memory,
            scene=SimulatedScene(),
        )
        pet.voice_monitor_ready = True
        try:
            # Case A: a head-wide advance is visible, but does not confirm the reminder.
            seq_queue.extend([10, 11])
            intent_ok = memory.create_standing_intent(
                "robot-01", "observation", "blue keys", "Grab your blue keys.",
            )
            delivered = await match_stored_standing_cue(
                pet, "robot-01", "spotted blue keys",
            )
            assert delivered == []
            assert speaker.last_playback_confirmed_for("robot-01") is True
            assert speaker.last_playback_receipt_for("robot-01").status == "transmitted"
            assert memory.get_standing_intent(intent_ok.id).state == "ambiguous"
            assert await match_stored_standing_cue(
                pet, "robot-01", "spotted blue keys",
            ) == []
            assert speech_submissions == ["Grab your blue keys."]

            # A successful check-in is not an acknowledgement of the original.
            original = memory.get_standing_intent(intent_ok.id)
            seq_queue.extend([11, 12])
            assert await pet.check_ambiguous_standing_intents(robot.id) == [original.id]
            receipt = speaker.last_playback_receipt_for(robot.id)
            assert not seq_queue and receipt.before_seq == 11
            assert speaker.last_playback_confirmed_for(robot.id) is True
            assert receipt.status == "transmitted" and not receipt.user_acknowledged
            assert not speaker.last_playback_confirmed_for(
                robot.id, utterance_id=receipt.utterance_id,
            )
            spent = memory.get_standing_intent(original.id)
            assert spent.state == "ambiguous" and spent.attempt_id == original.attempt_id
            assert spent.delivery_count == 0 and spent.checkin_count == 1
            assert await pet.check_ambiguous_standing_intents(robot.id) == []
            assert memory.get_standing_intent(original.id) == spent
            assert len(speech_submissions) == 2 and "blue keys" not in speech_submissions[1].lower()

            # A separate timer must survive refusal before any /speak attempt.
            timer = memory.create_standing_intent(
                robot.id, "timer", "tea", timer_message, due_at=time.time() - 1,
            )

            # With one enabled pet the offer returns immediately after scheduling.
            assert [rid for rid, state in pet.states.items() if state.enabled] == [robot.id]

            async def wake():
                existing = set(pet._owned_task_meta)
                await pet._offer_due_timers()
                tasks = [
                    task for task in pet._owned_task_meta.keys() - existing
                    if pet._owned_task_meta[task] == (robot.id, "standing_floor")
                ]
                if not tasks:
                    return False
                task, = tasks
                await asyncio.wait_for(task, 3)
                return True

            due = memory.due_timer(robot.id)
            assert due is not None and due.id == timer.id
            before = list(speech_submissions)
            if deny_grant:
                transport.clear()
                block_timer = True
                assert await wake()
                assert transport == ["session"] and speech_submissions == before
                held = memory.get_standing_intent(timer.id)
                block_timer = False
                # Sample both due queues before a failed state check can hide recovery.
                warm = memory.due_timer(robot.id)
                reopened = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
                cold = reopened.due_timer(robot.id)
                recovery = (
                    held.state, held.attempt_id is None,
                    warm is not None and warm.id == timer.id,
                    cold is not None and cold.id == timer.id,
                )
            seq_queue.extend([12] if submission_error else [12, 13])
            transport.clear()
            scheduled = await wake()
            submitted = speech_submissions == [*before, timer.message]
            if deny_grant:
                assert (recovery, scheduled, submitted) == (
                    ("armed", True, True, True), True, True,
                ), (recovery, scheduled, submitted, transport)
            assert scheduled and submitted
            assert not seq_queue
            settled = memory.get_standing_intent(timer.id)
            assert settled.state == "ambiguous"
            if submission_error:
                assert "interrupt" in transport and not conv.speaker_stop_unconfirmed
                assert not speaker.lease_retirement_uncertain
                aborted = speaker.last_playback_receipt_for(robot.id)
                assert aborted.status == "aborted" and aborted.utterance_id == settled.attempt_id
                assert settled.delivery_count == 0 and settled.attempt_id
                assert lost_attempts == [settled.attempt_id]
                cold_store = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
                assert cold_store.get_standing_intent(timer.id) == settled
                assert cold_store.due_timer(robot.id) is None
            assert memory.due_timer(robot.id) is None
            assert memory.get_standing_intent(original.id) == spent

            transport.clear()
            assert not await wake()
            assert not transport and speech_submissions == [*before, timer.message]
            assert memory.get_standing_intent(timer.id) == settled

            if submission_error:
                fresh = memory.create_standing_intent(
                    robot.id, "timer", "oven", "Check the oven.", due_at=time.time() - 1,
                )
                seq_queue.extend([13, 14])
                assert await wake()
                assert speech_submissions == [*before, timer.message, fresh.message]
                receipt = speaker.last_playback_receipt_for(robot.id)
                assert not seq_queue and receipt.status == "transmitted"
                assert receipt.utterance_id == memory.get_standing_intent(fresh.id).attempt_id
                assert memory.get_standing_intent(timer.id) == settled

            # Case B: uint32 wraparound still counts as generic head progress.
            seq_queue.extend([0xFFFFFFFF, 0])
            async with speaker.session([robot]):
                await speaker.say(robot, "Wrap check.")
            assert speaker.last_playback_confirmed_for("robot-01") is True

            # Case C: unchanged seq (11 -> 11) -> NOT confirmed -> standing intent ambiguous.
            seq_queue.extend([11, 11])
            intent_amb = memory.create_standing_intent(
                "robot-01", "observation", "red mug", "Don't forget your red mug.",
            )
            delivered_amb = await match_stored_standing_cue(
                pet, "robot-01", "spotted red mug",
            )
            assert delivered_amb == []
            assert speaker.last_playback_confirmed_for("robot-01") is False
            assert memory.get_standing_intent(intent_amb.id).state == "ambiguous"
        finally:
            await pet.close()


# --- 11. Opt-in mac_attention.py live refresh, manual override, and remote fence ---


async def test_opt_in_mac_attention_refresh_override_and_remote_fence(tmp_path, monkeypatch):
    """mac_attention_enabled=False skips collection; opt-in honors manual override and fence."""
    import desk_robot.pet as pet_module

    collect_calls: list[bool] = []

    def fake_collect(*, enabled: bool = False, timeout_s: float = 1.5) -> MacAttentionSignal:
        collect_calls.append(enabled)
        return MacAttentionSignal(idle_seconds=77.5, app_switch_count=0, focus_active=True)

    monkeypatch.setattr(pet_module, "collect_mac_attention", fake_collect)

    # 1. Default mac_attention_enabled=False -> zero calls.
    settings, _, _, _, _, pet = _make_pet(tmp_path / "off")
    assert settings.mac_attention_enabled is False
    await pet.run_brain_turn(
        "robot-01",
        InteractionTurn("robot-01", 0, "human", "Hello", is_directed=True),
    )
    assert collect_calls == []
    assert "robot-01" not in pet.mac_attention
    await pet.close()

    # 2. Opted-in True on local endpoint populates pet.mac_attention without clobbering override.
    captured_contexts: list[dict] = []

    class CaptureChat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            captured_contexts.append(dict(context))
            return BrainDecision(action="silence", turn_generation=turn_generation)

    s_on, _, _, _, _, pet_on = _make_pet(tmp_path / "on", chat=CaptureChat())
    s_on.mac_attention_enabled = True
    try:
        await pet_on.run_brain_turn(
            "robot-01",
            InteractionTurn("robot-01", 0, "human", "Check attention", is_directed=True),
        )
        assert collect_calls == [True]
        assert pet_on.mac_attention["robot-01"].idle_seconds == 77.5
        assert captured_contexts[-1]["mac_attention_advisory"]["focus_active"] is True

        # Fresh manual operator override via set_manual_mac_attention is NOT clobbered.
        pet_on.set_manual_mac_attention(
            "robot-01",
            MacAttentionSignal(idle_seconds=5.0, app_switch_count=4, focus_active=False),
        )
        await pet_on.refresh_mac_attention(force=True)
        assert pet_on.mac_attention["robot-01"].idle_seconds == 5.0
        assert pet_on.mac_attention["robot-01"].app_switch_count == 4
        assert pet_on.mac_attention["robot-01"].focus_active is False
    finally:
        await pet_on.close()

    # 3. Remote endpoint neither collects nor leaks mac_attention_advisory.
    collect_calls.clear()
    captured_contexts.clear()
    s_rem, _, _, _, _, pet_rem = _make_pet(
        tmp_path / "remote",
        endpoint_url="https://remote.example.invalid",
        chat=CaptureChat(),
    )
    s_rem.mac_attention_enabled = True
    pet_rem.set_manual_mac_attention(
        "robot-01",
        MacAttentionSignal(idle_seconds=12.0, app_switch_count=1, focus_active=True),
    )
    try:
        await pet_rem.run_brain_turn(
            "robot-01",
            InteractionTurn("robot-01", 0, "human", "Tell a joke", is_directed=True),
        )
        assert collect_calls == []
        assert "mac_attention_advisory" not in captured_contexts[-1]
    finally:
        await pet_rem.close()


# --- 12. Live BehaviorConstraints sync on startup, POST /constraints, and /behavior/undo ---


def test_live_behavior_constraints_sync_on_startup_post_and_undo(tmp_path, monkeypatch):
    """BehaviorConstraints sync immediately into pet.proactive_bids on boot, POST, and undo."""
    op_token = "o" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", op_token)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", "s" * 40)

    settings = _make_settings(tmp_path)
    # Seed persisted backoff_enabled=True before app startup.
    seed_store = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
    seed_store.save_behavior_revision(
        "robot-01",
        0,
        character="Calm Mochi",
        preferences=("Concise",),
        constraints=BehaviorConstraints(backoff_enabled=True),
    )
    headers = {"Authorization": f"Bearer {op_token}"}
    app = create_app(settings)
    with TestClient(app) as client:
        pet = app.state.runtime.pet
        pet.proactive_bids.record_decline("robot-01", "scene", 100.0)
        pet.proactive_bids.record_decline("robot-02", "scene", 100.0)
        # Startup sync picks up persisted backoff_enabled=True for robot-01 only.
        assert pet.proactive_bids.blocked_reason("robot-01", "scene", 110.0) == (
            "proactive_bid_backoff"
        )
        assert pet.proactive_bids.blocked_reason("robot-02", "scene", 110.0) is None

        # POST /v1/pet/robot-01/constraints immediately disables backoff live.
        r_off = client.post(
            "/v1/pet/robot-01/constraints",
            headers=headers,
            json={"expected_revision": 1, "backoff_enabled": False},
        )
        assert r_off.status_code == 200
        assert pet.proactive_bids.blocked_reason("robot-01", "scene", 110.0) is None

        # POST /v1/pet/robot-01/behavior/undo immediately restores backoff_enabled=True live.
        r_undo = client.post(
            "/v1/pet/robot-01/behavior/undo",
            headers=headers,
            json={"target_revision": 1},
        )
        assert r_undo.status_code == 200
        assert pet.proactive_bids.blocked_reason("robot-01", "scene", 110.0) == (
            "proactive_bid_backoff"
        )


# --- 13. Tool-authenticated voice-turn route & overlay bridge routing ---


async def test_voice_turn_route_auth_scope_and_bridge_forwarding(tmp_path, monkeypatch):
    """Voice-turn route enforces tool+HMAC auth; startToChat routes via forward_unified_turn."""
    import hashlib
    import hmac as _hmac
    import sys
    import time as _time

    import pytest

    op_token = "o" * 40
    tool_token = "t" * 40
    speech_token = "s" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", op_token)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", tool_token)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", speech_token)

    def _signed_headers(
        robot_id: str,
        device_id: str,
        generation: int,
        raw_body: bytes,
        *,
        receipt_id: str = "aa00112233445566778899aabbccdd01",
    ) -> dict[str, str]:
        path = f"/v1/pet/{robot_id}/voice-turn"
        issued_us = _time.monotonic_ns() // 1000
        body_sha = hashlib.sha256(raw_body).hexdigest()
        msg = json.dumps(
            [3, robot_id, device_id, "fixture-bridge-session", generation,
             "POST", path, "", body_sha, issued_us, receipt_id],
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("ascii")
        sig = _hmac.new(speech_token.encode("utf-8"), msg, hashlib.sha256).hexdigest()
        return {
            "Authorization": f"Bearer {tool_token}",
            "Content-Type": "application/json",
            "X-Desk-Robot-Tool-Receipt": "1",
            "X-Desk-Robot-Tool-Receipt-Id": receipt_id,
            "X-Desk-Robot-Tool-Receipt-At-Us": str(issued_us),
            "X-Desk-Robot-Tool-Receipt-Device": device_id,
            "X-Desk-Robot-Bridge-Session": "fixture-bridge-session",
            "X-Desk-Robot-Tool-Receipt-Generation": str(generation),
            "X-Desk-Robot-Tool-Receipt-Signature": sig,
        }

    settings = _make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        rt = app.state.runtime
        rt.pet.voice_monitor_ready = True
        async def _noop_close() -> None:
            return None

        rt.multimodal = SimpleNamespace(
            _turn_epoch={"robot-01": 7, "robot-02": 0},
            hub=CameraFrameHub(["robot-01", "robot-02"]),
            close=_noop_close,
        )
        rt._voice_turn_generations = {"robot-01": 7, "robot-02": 0}
        rt.voice_events = SimpleNamespace(
            monitor_ready=True, _event_generation=1,
            bridge_session_id="fixture-bridge-session",
        )
        body_bytes = json.dumps(
            {"text": "Hello Mochi", "active_target": "mug"},
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("utf-8")

        # 1. Operator token without signed tool receipt -> 403.
        r_op = client.post(
            "/v1/pet/robot-01/voice-turn",
            headers={"Authorization": f"Bearer {op_token}", "Content-Type": "application/json"},
            content=body_bytes,
        )
        assert r_op.status_code == 403

        # 2. Tool token without signed receipt -> 403.
        r_unsigned = client.post(
            "/v1/pet/robot-01/voice-turn",
            headers={"Authorization": f"Bearer {tool_token}", "Content-Type": "application/json"},
            content=body_bytes,
        )
        assert r_unsigned.status_code == 403

        # 3. Valid signed tool request -> 200, hard-locks motor_authorized/pickup_authorized=False.
        hdrs = _signed_headers("robot-01", "dev-01", 7, body_bytes)
        r_ok = client.post("/v1/pet/robot-01/voice-turn", headers=hdrs, content=body_bytes)
        assert r_ok.status_code == 200
        payload = r_ok.json()
        assert payload["robot_id"] == "robot-01"
        assert payload["motor_authorized"] is False
        assert payload["pickup_authorized"] is False
        assert payload["turn_generation"] >= 1

        # 4. Replayed receipt ID -> 403.
        r_replay = client.post("/v1/pet/robot-01/voice-turn", headers=hdrs, content=body_bytes)
        assert r_replay.status_code == 403

        # 5. Stale voice_turn_generation at entry -> 403.
        stale_hdrs = _signed_headers(
            "robot-01", "dev-01", 6, body_bytes, receipt_id="bb99887766554433221100ffeeddcc02",
        )
        r_stale = client.post(
            "/v1/pet/robot-01/voice-turn", headers=stale_hdrs, content=body_bytes,
        )
        assert r_stale.status_code == 403

        # 6. Generation supersession mid-execution -> 409.
        orig_run = rt.pet.run_brain_turn

        async def _bumping_turn(rid, turn, **kwargs):
            rt._voice_turn_generations[rid] = 8
            return await orig_run(rid, turn, **kwargs)

        monkeypatch.setattr(rt.pet, "run_brain_turn", _bumping_turn)
        bump_hdrs = _signed_headers(
            "robot-01", "dev-01", 7, body_bytes, receipt_id="cc11223344556677889900aabbccdd03",
        )
        r_conflict = client.post(
            "/v1/pet/robot-01/voice-turn", headers=bump_hdrs, content=body_bytes,
        )
        assert r_conflict.status_code == 409

    # 6. Overlay bridge unit checks: unified_turn_configured() and forward_unified_turn().
    overlay_dir = str(CODE / "laptop/server/overlay")
    monkeypatch.syspath_prepend(overlay_dir)
    spec = importlib.util.spec_from_file_location(
        "desk_bridge_voice_turn_contract", CODE / "laptop/server/overlay/desk_robot_bridge.py",
    )
    bridge = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, bridge)
    from desk_robot import realtime_omni_protocol as wire_protocol

    monkeypatch.setitem(sys.modules, "desk_robot_omni_wire", wire_protocol)
    spec.loader.exec_module(bridge)

    bridge_src = (CODE / "laptop/server/overlay/desk_robot_bridge.py").read_text(encoding="utf-8")
    assert "DESK_ROBOT_UNIFIED_BRAIN_ENABLED" not in bridge_src
    assert '"DESK_ROBOT_OPERATOR_TOKEN"' not in bridge_src
    assert "'DESK_ROBOT_OPERATOR_TOKEN'" not in bridge_src
    assert '"DESK_ROBOT_API_TOKEN"' not in bridge_src

    monkeypatch.setenv("DESK_ROBOT_COORDINATOR_URL", "http://127.0.0.1:8765")
    assert bridge.unified_turn_configured() is True

    # Operator token alone cannot enable unified turn routing without tool+speech tokens.
    monkeypatch.delenv("DESK_ROBOT_TOOL_TOKEN", raising=False)
    monkeypatch.setenv("DESK_ROBOT_OPERATOR_TOKEN", op_token)
    assert bridge.unified_turn_configured() is False
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", tool_token)

    # Non-loopback URL rejected.
    monkeypatch.setenv("DESK_ROBOT_COORDINATOR_URL", "https://remote.example.invalid")
    assert bridge.unified_turn_configured() is False
    with pytest.raises(ValueError, match="loopback"):
        await bridge.forward_unified_turn(
            "robot-01", "Hello", device_id="dev-01", voice_turn_generation=1,
        )

    # Identical tool & speech tokens rejected.
    monkeypatch.setenv("DESK_ROBOT_COORDINATOR_URL", "http://127.0.0.1:8765")
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", tool_token)
    assert bridge.unified_turn_configured() is False
    with pytest.raises(ValueError, match="distinct"):
        await bridge.forward_unified_turn(
            "robot-01", "Hello", device_id="dev-01", voice_turn_generation=1,
        )

    # Superseded current_check retires cleanly without HTTP call.
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", speech_token)
    assert (
        await bridge.forward_unified_turn(
            "robot-01",
            "Hello",
            device_id="dev-01",
            voice_turn_generation=1,
            current_check=lambda: False,
        )
        is None
    )

    # 7. Pinned install_overlay startToChat routes registered robots to forward_unified_turn().
    upstream_server = CODE / "upstream/xiaozhi-esp32-server/main/xiaozhi-server"
    if upstream_server.is_dir():
        overlay_spec = importlib.util.spec_from_file_location(
            "desk_install_overlay_contract", CODE / "laptop/server/install_overlay.py",
        )
        install_overlay = importlib.util.module_from_spec(overlay_spec)
        overlay_spec.loader.exec_module(install_overlay)
        patched_files = install_overlay.files(upstream_server)
        receive_src = patched_files["core/handle/receiveAudioHandle.py"]
        assert "DESK_ROBOT_UNIFIED_BRAIN_ENABLED" not in receive_src
        assert '"unified_turn_configured"' in receive_src
        assert "desk_robot_bridge.forward_unified_turn" in receive_src
        assert receive_src.index("handle_user_intent") < receive_src.index("forward_unified_turn")

