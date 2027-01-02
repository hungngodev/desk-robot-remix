"""Phase 4 comprehensive deterministic tests covering Steps 4.1–4.13."""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.api_memory_mutations import create_memory_mutation_owner
from desk_robot.brain_arbiter import PRIORITY_HUMAN_SPEECH
from desk_robot.config import RobotConfig, Settings
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore, ProjectRevisionConflict
from desk_robot.multimodal import CameraFrameHub, MultimodalOrchestrator
from desk_robot.pet import PetController
from desk_robot.pet_brain import (
    _load_local_active_ideas,
    build_working_context,
)
from desk_robot.proactive_brain import (
    ACTIVE_TOOLS,
    PRIVATE_CONTEXT_KEYS,
    BrainDecision,
    InteractionTurn,
    ToolCall,
    active_tool_inventory,
    redact_context_for_endpoint,
    validate_tool_arguments,
)
from desk_robot.simulator import (
    SimulatedChat,
    SimulatedHead,
    SimulatedScene,
    SimulatedSpeaker,
)
from desk_robot.virtual_mcp_head import VirtualMcpHead
from standing_cue_fixture import match_stored_standing_cue


def _make_settings(
    tmp_path: Path,
    *,
    mode: str = "simulation",
    endpoint_url: str = "http://127.0.0.1:11434",
) -> Settings:
    return Settings(
        mode=mode,
        virtual_interactive=(mode == "simulation"),
        memory_dir=tmp_path / "memory",
        trials_file=tmp_path / "trials.csv",
        model_endpoint_url=endpoint_url,
        model_name="qwen3:8b",
        model_api_format="ollama",
        kokoro_url="http://127.0.0.1:8880",
        voice_vision_tools_enabled=True,
        voice_memory_tools_enabled=True,
        robots=[
            RobotConfig(
                id="robot-01",
                name="Pip",
                persona="You are Pip, a curious desk companion.",
                token_env="DESK_ROBOT_HEAD_01_TOKEN",
                device_id="dev-01",
                head_url="http://127.0.0.1:8081",
                motion_enabled=False,
                voice="af_heart",
            ),
            RobotConfig(
                id="robot-02",
                name="Mochi",
                persona="You are Mochi, a calm companion.",
                token_env="DESK_ROBOT_HEAD_02_TOKEN",
                device_id="dev-02",
                head_url="http://127.0.0.2:8082",
                motion_enabled=False,
                voice="am_adam",
            ),
        ],
    )


def _make_pet(
    tmp_path: Path,
    *,
    mode: str = "simulation",
    endpoint_url: str = "http://127.0.0.1:11434",
    chat=None,
    speaker=None,
):
    settings = _make_settings(tmp_path, mode=mode, endpoint_url=endpoint_url)
    memory = MemoryStore(settings.memory_dir, ["robot-01", "robot-02"])
    heads = {r.id: SimulatedHead(r.id) for r in settings.robots}
    spk = speaker if speaker is not None else SimulatedSpeaker(confirm_playback=True)
    conv = Conversation(settings, chat or SimulatedChat(), spk, memory=memory)
    pet = PetController(
        settings, heads=heads, scene=SimulatedScene(), conversation=conv, memory=memory,
    )
    pet.voice_monitor_ready = True
    return settings, memory, heads, spk, conv, pet


# --- Step 4.1: Complete 7-tool inventory & valid round-trip ---


def test_active_tool_inventory_matches_registry_and_validates_examples():
    inv = active_tool_inventory()
    assert [entry["name"] for entry in inv] == list(ACTIVE_TOOLS)
    assert len(inv) == 7
    read_only = {e["name"] for e in inv if e["read_only"]}
    assert read_only == {"look", "inspect", "recall"}

    examples: dict[str, dict[str, object]] = {
        "look": {"focus": "red keys"},
        "inspect": {"target": "status"},
        "recall": {"op": "search", "query": "keys"},
        "express": {"mood": "happy"},
        "remind": {
            "op": "create", "trigger_query": "keys", "message": "Grab keys", "scope": "private",
        },
        "idea": {"op": "save", "summary": "Play the block game tomorrow"},
        "approach": {"target": "mug", "max_steps": 4},
    }
    for name, args in examples.items():
        cleaned = validate_tool_arguments(name, args)  # type: ignore[arg-type]
        assert isinstance(cleaned, dict)


@pytest.mark.parametrize("count", [8, 9])
async def test_local_recall_counts_all_active_reminders(tmp_path, count):
    rid = "robot-01"
    _, memory, _, speaker, _, pet = _make_pet(tmp_path, endpoint_url="https://api.example.invalid")
    try:
        for i in range(count):
            memory.create_standing_intent(rid, "observation", f"folder {i}", f"File note {i}.")
        context = pet.build_working_context(rid, include_private=True)
        assert len(context["standing_intents"]) == 8
        if count > 8:
            assert context["standing_intent_count"] == count
        remote = redact_context_for_endpoint(context, endpoint_url="https://api.example.invalid")
        assert not {"standing_intents", "standing_intent_count"} & remote.keys()
        reply = await pet.run_brain_turn(rid, InteractionTurn(
            rid, 0, "human", "How many of my reminders are active?", is_directed=True,
            source_event_id="count-reminders",
        ))
        assert speaker.spoken == [(rid, reply.text)]
        assert str(count) in reply.text
    finally:
        await pet.close()


async def test_recall_search_uses_current_bounded_schema(tmp_path):
    from desk_robot.api_pet_routes import register_pet_routes
    from desk_robot.speech_adapters import OllamaChat
    from fastapi import FastAPI

    settings, memory, _, _, conversation, pet = _make_pet(tmp_path)
    rid = "robot-01"
    contexts = []
    schemas = []

    def model(request):
        body = json.loads(request.content)
        context = json.loads(body["messages"][-1]["content"])
        contexts.append(context)
        if len(contexts) < 3:
            arguments = {"op": "search", "scope": "memory", "query": "ceramic mug"}
            if len(contexts) == 1:
                schema = next(item["function"] for item in body["tools"]
                              if item["function"]["name"] == "recall")
                schemas.append(schema["parameters"]["properties"])
                arguments["limit"] = 1
            call = {
                "id": f"recall-{len(contexts)}",
                "function": {"name": "recall", "arguments": arguments},
            }
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [call]}})
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "action": "silence", "text": "", "mood": "none", "tool_calls": [],
        })}})

    try:
        for label in ("red", "blue", "green"):
            assert memory.remember(
                rid, label, f"A {label} ceramic mug.", kind="heard_human",
                source_robot=rid, witnessed=True,
            )
        assert memory.remember(
            rid, "peer-mug", "Another ceramic mug.", kind="peer_utterance",
            source_robot="robot-02", witnessed=False,
        )
        app = FastAPI()
        token = "o" * 40
        app.state.operator_token = token
        register_pet_routes(
            app, SimpleNamespace(settings=settings, memory=memory, pet=pet),
            None, settings=settings, apply_mutation=create_memory_mutation_owner(app, settings),
        )
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
                headers={"Authorization": f"Bearer {token}"},
            ) as client,
        ):
            conversation.chat = OllamaChat(settings, local)
            response = await client.post(
                f"/v1/pet/{rid}/turn",
                json={"event_id": "mugs", "text": "Recall our ceramic mugs."},
            )
            assert response.status_code == 200, response.text
            refused, current = response.json()["tool_results"]
            assert not refused["ok"] and refused["data"] == {}
            assert refused["error"] == "invalid_arguments:Unexpected properties: ['limit']"
            assert "limit" not in schemas[0]
            assert current["ok"] and current["call_id"] != refused["call_id"]
            rows = current["data"]["memory_recall"]["episodes"]
            assert {row["event_id"] for row in rows} == {"red", "blue", "green"}
            assert contexts[-1]["tool_results"] == [refused, current]
    finally:
        await pet.close()


async def test_default_simulated_recall_uses_current_schema(settings, tokens):
    for robot in settings.robots:
        robot.motion_enabled = False
    rid = settings.robots[0].id
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
            headers={"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"},
        ) as client,
    ):
        runtime = app.state.runtime
        assert isinstance(runtime.conversation.chat, SimulatedChat)
        for label in ("red", "green", "blue"):
            assert runtime.memory.remember(
                rid, label, f"A {label} ceramic mug.", kind="heard_human",
                source_robot=rid, witnessed=True,
            )
        response = await client.post(
            f"/v1/pet/{rid}/turn", json={"event_id": "sim-recall", "text": "Recall ceramic mug."},
        )
        assert response.status_code == 200, response.text
        receipt, = response.json()["tool_results"]
        assert receipt["ok"], receipt
        rows = receipt["data"]["memory_recall"]["episodes"]
        assert {row["event_id"] for row in rows} == {"red", "green", "blue"}


async def test_episode_read_distinguishes_an_operator_edit_from_an_uncertain_transcript(tmp_path):
    settings, memory, _, _, _, pet = _make_pet(tmp_path)
    rid = "robot-01"
    try:
        for eid, text in (("edited", "Keys in the pouch"), ("uncorrected", "Keys by the lamp")):
            memory.remember(rid, eid, text, kind="heard_human", source_robot=rid, witnessed=True)
        assert memory.correct_episode(rid, "edited", "Keys by the lamp")
        ts = pet.turn_states[rid]
        gen = ts.advance(priority=PRIORITY_HUMAN_SPEECH).value
        turn = InteractionTurn(rid, gen, "human", "Read both entries", is_directed=True)
        ids = ["edited", "uncorrected", "missing"]
        (result,) = await pet._build_active_tool_registry(rid).execute_batch(
            [ToolCall("read", "recall", {"op": "read", "event_ids": ids}, gen)], turn, ts,
            endpoint_url=settings.model_endpoint_url, motion_ready=False,
        )
        assert result.ok
        rows = result.data["episodes"]
        assert [row["event_id"] for row in rows] == ids[:2]
        assert all(row["summary"] == "Keys by the lamp" for row in rows)
        assert [row["provenance"] for row in rows] == [
            "Operator-edited human speech summary (not verbatim)",
            "I may have heard (uncertain transcription)",
        ]
    finally:
        await pet.close()


# --- Step 4.2: Strict per-op schema validation & zero side effects ---


async def test_invalid_arguments_and_duplicate_call_ids_cause_zero_effects(tmp_path):
    _, memory, _, _, _, pet = _make_pet(tmp_path)
    try:
        reg = pet._build_active_tool_registry("robot-01")
        turn = InteractionTurn(
            "robot-01", 1, "human", "Remember my desk notes",
            priority=PRIORITY_HUMAN_SPEECH, active_target="keys",
            is_directed=True, source_event_id="ev_val_1",
        )
        pet.turn_states["robot-01"].on_human_speech_onset()
        bad_calls = [
            ToolCall("c1", "idea", {}, 1),  # missing summary, must NOT copy turn.text
            ToolCall("c2", "idea", {"op": "save", "summary": "   "}, 1),
            ToolCall("c3", "idea", {"op": "save", "summary": "ok", "extra": 1}, 1),
            ToolCall("c4", "idea", {"op": "unknown_op", "summary": "ok"}, 1),
            ToolCall("c5", "remind", {"op": "create"}, 1),  # must NOT copy turn.active_target
            ToolCall("c6", "remind", {"op": "create", "trigger_query": "k", "message": "m",
                                      "deadline_at": True}, 1),  # bool as number
            ToolCall("c7", "remind", {"op": "create", "trigger_query": "k", "message": "m",
                                      "deadline_at": math.nan}, 1),
            ToolCall("c8", "recall", {"op": "read", "event_ids": []}, 1),
            ToolCall("c9", "inspect", {"target": None}, 1),
            ToolCall("c10", "approach", {"target": "mug", "max_steps": False}, 1),
            # Valid + duplicate call_id in same batch:
            ToolCall("dup", "idea", {"op": "save", "summary": "Only once"}, 1),
            ToolCall("dup", "idea", {"op": "save", "summary": "Must skip"}, 1),
        ]
        results = await reg.execute_batch(
            bad_calls, turn, pet.turn_states["robot-01"], motion_ready=True,
        )
        by_id: dict[str, list] = {}
        for r in results:
            by_id.setdefault(r.call_id, []).append(r)

        for cid in ("c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8", "c9", "c10"):
            assert by_id[cid][0].ok is False
            assert by_id[cid][0].status == "refused"
        assert memory.list_standing_intents("robot-01") == []
        ideas = memory.list_active_ideas("robot-01")
        assert [i.summary for i in ideas] == ["Only once"]
        assert len(by_id["dup"]) == 2
        assert {r.status for r in by_id["dup"]} == {"observed", "refused"}
    finally:
        await pet.close()


# --- Step 4.3: Typed status, out-of-order concurrent reads, max_tool_rounds ---


async def test_concurrent_reads_out_of_order_and_tool_status_types(tmp_path):
    first_done = asyncio.Event()
    order: list[str] = []

    class OutOfOrderRegChat:
        pass

    _, _, _, _, _, pet = _make_pet(tmp_path, chat=OutOfOrderRegChat())
    try:
        reg = pet._build_active_tool_registry("robot-01")

        async def slow_inspect(call, turn):
            await first_done.wait()
            order.append("inspect")
            return {"source": "head", "data": {"ok": True}}

        async def fast_recall(call, turn):
            order.append("recall")
            first_done.set()
            return {"memories": [], "standing_intents": [], "sightings": []}

        reg.register("inspect", slow_inspect)
        reg.register("recall", fast_recall)
        pet.turn_states["robot-01"].on_human_speech_onset()
        turn = InteractionTurn("robot-01", 1, "human", "status?", is_directed=True)
        res = await reg.execute_batch(
            [
                ToolCall("r1", "inspect", {"target": "status"}, 1),
                ToolCall("r2", "recall", {"op": "search", "query": "keys"}, 1),
                ToolCall("w1", "approach", {"target": "mug", "max_steps": 2}, 1),
            ],
            turn,
            pet.turn_states["robot-01"],
            motion_ready=False,
        )
        assert order == ["recall", "inspect"]
        status_map = {r.call_id: r.status for r in res}
        assert status_map["r1"] == "observed"
        assert status_map["r2"] == "observed"
        assert status_map["w1"] == "refused"
    finally:
        await pet.close()


# --- Step 4.4: Authenticated virtual head JSON-RPC MCP wire exchange ---


async def test_virtual_mcp_head_wire_exchange_auth_boot_and_readonly():
    head = SimulatedHead("robot-01")
    mcp = VirtualMcpHead(head, token="head-secret-token", boot_id=3)

    # 1. Initialize & tools/list expose ONLY the two read-only tools.
    init_raw = await mcp.handle_jsonrpc(
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
        token="head-secret-token",
        boot_id=3,
    )
    assert json.loads(init_raw)["result"]["protocolVersion"] == "2024-11-05"

    list_raw = await mcp.handle_jsonrpc(
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        token="head-secret-token",
        boot_id=3,
    )
    tool_names = [t["name"] for t in json.loads(list_raw)["result"]["tools"]]
    assert tool_names == ["self.pet.get_sensory_state", "self.robot.status"]

    # 2. Both status calls succeed without motion authority.
    for idx, tname in enumerate(tool_names, start=10):
        resp = json.loads(
            await mcp.handle_jsonrpc(
                json.dumps({
                    "jsonrpc": "2.0",
                    "id": idx,
                    "method": "tools/call",
                    "params": {"name": tname, "arguments": {}},
                }),
                token="head-secret-token",
                boot_id=3,
            )
        )
        assert resp["id"] == idx
        assert resp["result"]["isError"] is False
        inner = json.loads(resp["result"]["content"][0]["text"])
        assert inner["boot_id"] == 3
        assert inner["motor_authorized"] is False
        assert inner["pickup_authorized"] is False

    # 3. Bad auth, stale boot, malformed/duplicate JSON, non-read-only tool all fail closed.
    bad_auth = json.loads(
        await mcp.handle_jsonrpc(
            json.dumps({"jsonrpc": "2.0", "id": 20, "method": "tools/list"}),
            token="wrong",
            boot_id=3,
        )
    )
    assert bad_auth["error"]["code"] == -32001

    mcp.rotate_boot()
    stale = json.loads(
        await mcp.handle_jsonrpc(
            json.dumps({"jsonrpc": "2.0", "id": 21, "method": "tools/list"}),
            token="head-secret-token",
            boot_id=3,
        )
    )
    assert stale["error"]["code"] == -32002

    dup = json.loads(
        await mcp.handle_jsonrpc(
            '{"jsonrpc":"2.0","id":1,"id":2,"method":"tools/list"}',
            token="head-secret-token",
            boot_id=4,
        )
    )
    assert dup["error"]["code"] == -32700

    drive = json.loads(
        await mcp.handle_jsonrpc(
            json.dumps({
                "jsonrpc": "2.0",
                "id": 22,
                "method": "tools/call",
                "params": {"name": "self.robot.drive", "arguments": {}},
            }),
            token="head-secret-token",
            boot_id=4,
        )
    )
    assert drive["error"]["code"] == -32601


# --- Step 4.5: Camera permission revoked mid-look & rejected vs displayed express ---


async def test_look_revoked_mid_inference_and_express_display_status(tmp_path):
    settings, _, heads, _, _, pet = _make_pet(tmp_path, mode="hardware")
    try:
        started = asyncio.Event()
        release = asyncio.Event()

        async def look(robot_id, question, *, turn_is_current, on_validated):
            assert turn_is_current()
            started.set()
            await release.wait()
            return {"answer": "A blue book."}

        pet.multimodal = SimpleNamespace(look=look, hub=CameraFrameHub(list(pet.states)))
        pet.turn_states["robot-01"].on_human_speech_onset()
        reg = pet._build_active_tool_registry("robot-01")
        turn = InteractionTurn("robot-01", 1, "human", "look now", is_directed=True)

        task = asyncio.create_task(
            reg.execute_batch([ToolCall("lk1", "look", {}, 1)], turn, pet.turn_states["robot-01"])
        )
        await asyncio.wait_for(started.wait(), timeout=5)
        settings.voice_vision_tools_enabled = False
        release.set()
        res = await task
        assert res[0].ok is False
        assert res[0].status == "canceled"

        # Superseded express reports rejected/not displayed.
        pet.turn_states["robot-01"].on_human_speech_onset()
        stale_turn = InteractionTurn("robot-01", 1, "human", "smile", is_directed=True)
        exp_res = await reg.execute_batch(
            [ToolCall("ex1", "express", {"mood": "happy"}, 1)],
            stale_turn,
            pet.turn_states["robot-01"],
        )
        assert exp_res[0].status == "refused"
        assert exp_res[0].data["displayed"] is False
    finally:
        await pet.close()


# --- Step 4.6: Local recall separates story from live facts & UK spelling ---


async def test_recall_distinguishes_fictional_story_and_wrong_robot(tmp_path):
    _, memory, _, _, _, pet = _make_pet(tmp_path)
    try:
        memory.remember(
            "robot-01", "ev_story_1", "We named the blue block the mayor in our game",
            kind="fictional_dream", source_robot="robot-01", witnessed=True,
        )
        memory.remember(
            "robot-01", "ev_colour_1", "My favourite colour is teal",
            kind="user_note", source_robot="robot-01", witnessed=True,
        )
        memory.remember(
            "robot-02", "ev_other_1", "Mochi secret token ZZZ",
            kind="user_note", source_robot="robot-02", witnessed=True,
        )
        pet.turn_states["robot-01"].on_human_speech_onset()
        reg = pet._build_active_tool_registry("robot-01")
        turn = InteractionTurn("robot-01", 1, "human", "Who was the mayor?", is_directed=True)
        res = await reg.execute_batch(
            [
                ToolCall("rc1", "recall", {"op": "search", "query": "mayor block"}, 1),
                ToolCall("rc2", "recall", {"op": "search", "query": "favourite colour"}, 1),
                ToolCall("rc3", "recall", {"op": "search", "query": "secret token"}, 1),
            ],
            turn,
            pet.turn_states["robot-01"],
        )
        mayor_hits = res[0].data.get("memories", [])
        assert any(
            "mayor" in str(m.get("snippet", "")) and m.get("kind") == "fictional_dream"
            for m in mayor_hits
        )
        colour_hits = res[1].data.get("memories", [])
        assert any("teal" in str(m.get("snippet", "")) for m in colour_hits)
        other_hits = res[2].data.get("memories", [])
        assert other_hits == []
    finally:
        await pet.close()


@pytest.mark.parametrize("case", [
    "implicit", "null", "comparison", "explicit", "exact", "invalid_query", "invalid_op",
    "invalid_scope", "revoke_during_read",
])
async def test_directed_recall_search_inherits_corrected_target(tmp_path, case):
    from desk_robot.api_pet_routes import register_pet_routes
    from desk_robot.speech_adapters import OllamaChat
    from fastapi import FastAPI

    class Speaker(SimulatedSpeaker):
        supports_passive_speech_budget = True

        def session(self, robots, *, passive=False):
            return super().session(robots)

    settings, memory, _, speaker, conversation, pet = _make_pet(
        tmp_path, mode="hardware", speaker=Speaker(confirm_playback=True),
    )
    rid = "robot-01"
    red = "The red pouch is in the drawer."
    blue = "The blue bowl is behind the lamp."
    contexts = []
    search = {"op": "search", "scope": "memory"}
    red_query = {**search, "query": "red pouch"}
    calls = {
        "implicit": [{}],
        "null": [{"query": None}],
        "comparison": [red_query, search],
        "explicit": [red_query],
        "exact": [{"op": "read", "event_ids": ["blue_location"]}],
        "invalid_query": [{**search, "query": False}],
        "invalid_op": [{**search, "op": "SEARCH"}],
        "invalid_scope": [{**search, "scope": "unknown"}],
        "revoke_during_read": [search],
    }[case]

    def episodes(receipt):
        data = receipt["data"]
        return data.get("episodes", data.get("memory_recall", {}).get("episodes", []))

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        decision = {"action": "speak", "mood": "none", "active_target": None, "tool_calls": []}
        if context["text"] == "Let's talk about the red pouch.":
            decision.update(text="Red pouch, got it.", active_target="red pouch")
        else:
            contexts.append(context)
            reads = context.get("tool_results", [])
            if len(reads) < len(calls):
                call = {"name": "recall", "arguments": calls[len(reads)]}
                if reads:
                    return httpx.Response(200, json={"message": {
                        "content": "", "tool_calls": [{"function": call}],
                    }})
                decision.update(
                    action="tool", text="", active_target="blue bowl", tool_calls=[call],
                )
            else:
                recalled = episodes(reads[-1])
                decision["text"] = recalled[-1]["summary"] if recalled else "Memory unavailable."
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    if case == "revoke_during_read":
        real_read = conversation._run_tracked_memory_read

        async def revoke_after_search(reader, *args, **kwargs):
            result = await real_read(reader, *args, **kwargs)
            if reader == memory.search:
                settings.voice_memory_tools_enabled = False
            return result

        conversation._run_tracked_memory_read = revoke_after_search

    try:
        for eid, summary, source in (
            ("red_location", red, rid),
            ("blue_location", blue, rid),
            ("peer_location", "The blue bowl is near the keyboard.", "robot-02"),
        ):
            memory.remember(rid, eid, summary, kind="heard_human",
                            source_robot=source, witnessed=source == rid)
        app = FastAPI()
        app.state.operator_token = token = "o" * 40
        runtime = SimpleNamespace(settings=settings, memory=memory, pet=pet)
        register_pet_routes(
            app, runtime, None, settings=settings,
            apply_mutation=create_memory_mutation_owner(app, settings),
        )
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
                headers={"Authorization": f"Bearer {token}"},
            ) as client,
        ):
            conversation.chat = OllamaChat(settings, local)
            path = f"/v1/pet/{rid}/turn"
            prior = await client.post(
                path, json={"event_id": "prior", "text": "Let's talk about the red pouch."},
            )
            assert prior.status_code == 200 and prior.json()["active_target"] == "red pouch"
            prompt = {
                "comparison": "Check the red pouch first, then the blue bowl. Where were they?",
                "explicit": "Keep the blue bowl in mind, but tell me about the red pouch first.",
            }.get(case, "Not the red pouch, the blue bowl. What do you remember about it?")
            response = await client.post(path, json={"event_id": "correction", "text": prompt})
            assert response.status_code == 200, response.text
        result = response.json()
        reads = result["tool_results"]
        assert result["active_target"] == "blue bowl"
        assert contexts[-1]["tool_results"] == reads
        error = {
            "invalid_query": "invalid_arguments:query has invalid type",
            "invalid_op": "invalid_arguments:op not in allowed enum values",
            "invalid_scope": "invalid_arguments:scope not in allowed enum values",
            "revoke_during_read": "Private memory consent or revision changed during read",
        }.get(case)
        if error:
            (receipt,) = reads
            assert not receipt["ok"] and not receipt["data"] and receipt["error"] == error
            expected_text = "Memory unavailable."
        else:
            expected_ids = {
                "comparison": [("red_location",), ("blue_location",)],
                "explicit": [("red_location",)],
            }.get(case, [("blue_location",)])
            actual = [tuple(item["event_id"] for item in episodes(row)) for row in reads]
            assert actual == expected_ids, actual
            expected_text = red if case == "explicit" else blue
        assert result["text"] == speaker.spoken[-1][1] == expected_text
    finally:
        await pet.close()


# --- Step 4.7 & 4.8: Idempotent reminder across restart & uncertain playback ---


async def test_reminder_idempotent_across_restart_and_cancel_never_resurrects(tmp_path):
    mem_dir = tmp_path / "memory"
    store1 = MemoryStore(mem_dir, ["robot-01"])
    r1 = store1.create_standing_intent(
        "robot-01", "observation", "red keys", "Grab your red keys.",
        source_event_id="ev_rem_once_1", scope="private",
    )
    r1_dup = store1.create_standing_intent(
        "robot-01", "observation", "red keys", "Grab your red keys.",
        source_event_id="ev_rem_once_1", scope="private",
    )
    assert r1_dup == r1 and r1.revision == 1
    assert len(store1.list_standing_intents("robot-01")) == 1

    store1.cancel_standing_intent(r1.robot_id, r1.id)
    store2 = MemoryStore(mem_dir, ["robot-01"])
    r1_after_cancel = store2.create_standing_intent(
        "robot-01", "observation", "red keys", "Grab your red keys.",
        source_event_id="ev_rem_once_1", scope="private",
    )
    assert r1_after_cancel.id == r1.id
    assert r1_after_cancel.state == "canceled" and r1_after_cancel.revision == 2

    # Negation cue cannot fulfill a real reminder.
    r2 = store2.create_standing_intent(
        "robot-01", "observation", "red keys", "Grab red keys",
        source_event_id="ev_rem_neg_2",
    )
    _, _, _, _, _, pet = _make_pet(tmp_path)
    try:
        pet.memory = store2
        assert await match_stored_standing_cue(pet, "robot-01", "No red keys here") == []
        assert store2.get_standing_intent(r2.id).state == "armed"
    finally:
        await pet.close()


# --- Step 4.9: Due-idea ranking & long-term pet_projects lifecycle ---


async def test_due_exam_idea_survives_competing_ideas_and_project_outlives_expiry(tmp_path):
    now = time.time()
    settings, memory, _, _, _, pet = _make_pet(tmp_path)
    try:
        exam = memory.save_idea(
            "robot-01", "Ask how tomorrow's math exam went",
            context_tags=("exam",),
            ttl_s=48 * 3600.0,
            reconsider_at=now + 12 * 3600.0,
            source_event_id="ev_exam_1",
            now=now,
        )
        for i in range(6):
            memory.save_idea(
                "robot-01", f"Passing desk thought {i}",
                ttl_s=48 * 3600.0,
                now=now + i + 1,
            )
        ranked = _load_local_active_ideas(
            pet, "robot-01", query_text="math exam", now=now + 13 * 3600.0,
        )
        assert ranked[0]["id"] == exam.id

        # Revisit rejects expired ideas and never shortens a later expiry.
        longer = memory.revisit_idea(
            exam.id, robot_id="robot-01", extend_ttl_s=60.0, now=now + 10.0,
        )
        assert longer is not None and longer.expires_at >= exam.expires_at
        assert memory.revisit_idea(exam.id, robot_id="robot-02", now=now + 10.0) is None
        expired = memory.save_idea(
            "robot-01", "Old thought", ttl_s=10.0, now=now,
        )
        assert memory.revisit_idea(expired.id, robot_id="robot-01", now=now + 20.0) is None

        # Promote project via handle_idea -> double wake yields ONE project, survives >7 days.
        pet.turn_states["robot-01"].on_human_speech_onset()
        reg = pet._build_active_tool_registry("robot-01")
        turn = InteractionTurn(
            "robot-01", 1, "human", "Let's develop the block game",
            is_directed=True, source_event_id="ev_proj_1",
        )
        p1 = await reg.execute_batch(
            [ToolCall("pr1", "idea", {
                "op": "promote_project",
                "idea_id": exam.id,
                "title": "Block guessing game",
                "summary": "Guess which block moved",
                "last_verified_step": "played round 1",
                "next_experiment": "hide blue block",
            }, 1)],
            turn,
            pet.turn_states["robot-01"],
        )
        p2 = await reg.execute_batch(
            [ToolCall("pr2", "idea", {
                "op": "promote_project",
                "idea_id": exam.id,
                "title": "Block guessing game",
                "summary": "Duplicate wake",
            }, 1)],
            turn,
            pet.turn_states["robot-01"],
        )
        assert p1[0].data["project_id"] == p2[0].data["project_id"]
        pid = str(p1[0].data["project_id"])
        assert len(memory.list_projects("robot-01")) == 1

        game = memory.get_project("robot-01", pid)
        assert game.last_verified_step == "played round 1"
        assert game.next_experiment == "hide blue block"
        for i in range(6):
            memory.create_project("robot-01", f"Plant {i}", now=game.updated_at + i + 1)
        memory.prune_old_outcomes("robot-01", now=game.updated_at + 15 * 86400)
        await pet.close()
        _, memory, _, _, _, pet = _make_pet(tmp_path)
        rid = "robot-01"

        def context_ids():
            ctx = build_working_context(pet, rid, role="human", text="Try that block game?")
            return [p["id"] for p in ctx.get("active_projects", ())]

        assert len(context_ids()) == 5 and context_ids()[0] == game.id
        paused = memory.update_project(rid, pid, game.revision, state="paused")
        assert pid not in context_ids()
        assert paused in memory.list_projects(rid)
        registry = pet._build_active_tool_registry(rid)
        for op in ("update_project", "retire_project"):
            await registry.execute_batch(
                [ToolCall(op, "idea", {
                    "op": op, "project_id": pid, "next_experiment": "Move it",
                }, 0)], InteractionTurn(rid, 0, "initiative", "desk"), pet.turn_states[rid],
            )
            assert memory.get_project(rid, pid) == paused
        resumed = memory.update_project(rid, pid, paused.revision, state="active")
        assert context_ids()[0] == pid

        # Optimistic CAS conflict rejected; retire prevents resurrection.
        with pytest.raises(ProjectRevisionConflict):
            memory.update_project("robot-01", pid, expected_revision=99, summary="stale")
        retired = memory.update_project(rid, pid, resumed.revision, state="retired")
        with pytest.raises(ProjectRevisionConflict):
            memory.update_project(rid, pid, retired.revision, summary="revive")

        # Surviving project appears in local working context, redacted for remote endpoints.
        active_p = memory.create_project(
            "robot-01", "ACTIVE_PROJECT_MARKER", "survives 7-day purge",
            source_event_id="ev_proj_2", now=now,
        )
        memory.prune_old_outcomes("robot-01", now=now + 8 * 86_400.0)
        assert memory.get_project("robot-01", active_p.id) is not None
        ctx = build_working_context(pet, "robot-01", role="human", text="hi", is_directed=True)
        assert "active_projects" in ctx
        assert "active_projects" in PRIVATE_CONTEXT_KEYS
        fenced = redact_context_for_endpoint(ctx, endpoint_url="https://api.example.com/v1")
        assert "active_projects" not in fenced
    finally:
        await pet.close()


# --- Step 4.10, 4.11 & 4.12: Single-outcome feedback, scoped review & privacy fence ---


async def test_single_outcome_feedback_scoped_review_and_forget_revocation(tmp_path, monkeypatch):
    op, tool = "o" * 40, "t" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", op)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", tool)
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        rt = app.state.runtime
        voice_task = getattr(rt, "_voice_task", None)
        if voice_task is not None and not voice_task.done():
            voice_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await voice_task
        mem = rt.memory
        rev1 = mem.save_behavior_revision(
            "robot-01", 0, character="Playful Pip", preferences=("concise",), note="init",
        )
        now = time.time()
        out_a = mem.record_outcome(
            "robot-01", revision=rev1.revision, event_id="ev_rev_1",
            cue="PRIVATE_CUE_ALPHA", chosen_action="speak", outcome="spoken", now=now - 117,
        )
        out_b = mem.record_outcome(
            "robot-01", revision=rev1.revision, event_id="ev_rev_1",
            cue="PRIVATE_CUE_BETA", chosen_action="express", outcome="suppressed", now=now - 449,
        )
        mem.save_behavior_revision(
            "robot-01", rev1.revision, character="Calm Pip", preferences=("calm",), note="v2",
        )

        op_hdr = {"Authorization": f"Bearer {op}"}
        tool_hdr = {"Authorization": f"Bearer {tool}"}
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Rate ONLY out_a; out_b remains untouched.
            fb = await client.post(
                "/v1/pet/robot-01/feedback",
                headers=op_hdr,
                json={"event_id": "ev_rev_1", "outcome_id": out_a.id, "feedback": "good catch"},
            )
            assert fb.status_code == 200 and fb.json()["updated"] == 1
            assert mem.get_outcome("robot-01", out_a.id).feedback == "good catch"
            assert mem.get_outcome("robot-01", out_b.id).feedback is None

            # Owner detail separates settings_at_turn (rev 1) from current (rev 2).
            det = await client.get(f"/v1/pet/robot-01/outcomes/{out_a.id}", headers=op_hdr)
            assert det.status_code == 200
            assert det.json()["settings_at_turn"]["revision"] == 1
            assert det.json()["current_settings_revision"] == 2

            # A local review remains selected to the exact outcome, not its sibling.
            path = "/v1/pet/robot-01/review-selection"
            local_ids = []
            for row, feedback in ((out_a, "good catch"), (out_b, None)):
                selection = await client.post(
                    path, headers=op_hdr, json={"outcome_id": row.id},
                )
                assert selection.status_code == 200, selection.text
                local_ids.append(selection.json()["selection_id"])
                review = await client.get(
                    f"/v1/review/{local_ids[-1]}", headers=tool_hdr,
                )
                assert review.status_code == 200, review.text
                actual = review.json()["outcome"]
                assert (actual["id"], actual["cue"], actual["chosen_action"], actual["outcome"],
                        actual["feedback"], actual["created_at"]) == (
                    row.id, row.cue, row.chosen_action, row.outcome, feedback, row.created_at,
                )

            # Different real actions, ages and feedback must yield the same invented
            # example for the operator; no tool-readable token or stored selection.
            existing = {key: value.copy() for key, value in app.state.review_selections.items()}
            previews = []
            for row in (out_a, out_b):
                preview = await client.post(
                    path, headers=op_hdr, json={"outcome_id": row.id, "remote_inference": True},
                )
                assert preview.status_code == 200, preview.text
                body = preview.json()
                assert body["fictional_only"] and body["read_only"]
                assert set(body) == {"fictional_only", "read_only", "replay", "owner_guidance"}
                assert "relative_age_s" not in preview.text
                assert all(marker not in preview.text for marker in (
                    out_a.id, out_b.id, "ev_rev_1", "robot-01", "PRIVATE_CUE_ALPHA",
                    "PRIVATE_CUE_BETA", "good catch", "Playful Pip", "Calm Pip",
                ))
                assert "review" in body["owner_guidance"].lower()
                assert "edit" in body["owner_guidance"].lower()
                assert "share" in body["owner_guidance"].lower()
                events = body["replay"]["events"]
                assert [event["kind"] for event in events] == [
                    "observation", "tool", "decision", "playback",
                ]
                assert [event["relative_time_s"] for event in events] == sorted(
                    event["relative_time_s"] for event in events
                )
                assert events[1]["outcome"] and events[3]["outcome"]
                previews.append(body)
            assert previews[0] == previews[1]
            assert app.state.review_selections == existing
            assert (await client.post(
                path, headers=tool_hdr, json={"outcome_id": out_a.id, "remote_inference": True},
            )).status_code == 403
            assert (await client.post(
                path, headers=op_hdr, json={"outcome_id": "unknown", "remote_inference": True},
            )).status_code == 404

            # Reject query param override attempts on the existing local capability.
            bad_q = await client.get(f"/v1/review/{local_ids[0]}?list=1", headers=tool_hdr)
            assert bad_q.status_code == 403

            # Forget revokes each actual local selection and blocks late writes.
            fg = await client.post(
                "/v1/pet/robot-01/forget",
                headers=op_hdr,
                json={"event_ids": ["ev_rev_1"]},
            )
            assert fg.status_code == 200
            for selection_id in local_ids:
                revoked = await client.get(f"/v1/review/{selection_id}", headers=tool_hdr)
                assert revoked.status_code == 410


# --- Step 4.13: approach enforces max_steps 1..12 and never authorizes pickup ---


async def test_approach_max_steps_bounds_and_unavailable_planner(tmp_path):
    _, _, _, _, _, pet = _make_pet(tmp_path)
    try:
        nav_calls: list[dict] = []
        pet.settings.robot("robot-01").motion_enabled = True
        state = pet.states["robot-01"]
        state.enabled = True
        await pet._touch_from_body("robot-01", state.generation)
        pet.spatial = SimpleNamespace(
            states={
                "robot-01": SimpleNamespace(grid=SimpleNamespace(anchored=True), envelope=object()),
            },
            plan_navigation=lambda rid, **kw: (
                SimpleNamespace(status="planned", reason=None), None, None,
            ),
        )

        async def approach(rid, **kw):
            nav_calls.append(kw)
            return SimpleNamespace(id="job-1", state="queued")

        pet.coordinator = SimpleNamespace(approach=approach)
        pet.turn_states["robot-01"].on_human_speech_onset()
        robot = pet.settings.robot("robot-01")
        reg = pet._build_active_tool_registry(
            "robot-01", state_bag={"motion_toggle_generation": robot.motion_toggle_generation},
        )
        turn = InteractionTurn("robot-01", 1, "human", "go to mug", is_directed=True)

        bad_zero = await reg.execute_batch(
            [ToolCall("a0", "approach", {"target": "mug", "max_steps": 0}, 1)],
            turn, pet.turn_states["robot-01"], motion_ready=True,
        )
        bad_13 = await reg.execute_batch(
            [ToolCall("a13", "approach", {"target": "mug", "max_steps": 13}, 1)],
            turn, pet.turn_states["robot-01"], motion_ready=True,
        )
        bad_bool = await reg.execute_batch(
            [ToolCall("ab", "approach", {"target": "mug", "max_steps": True}, 1)],
            turn, pet.turn_states["robot-01"], motion_ready=True,
        )
        assert all(r[0].status == "refused" for r in (bad_zero, bad_13, bad_bool))
        assert nav_calls == []

        ok_12 = await reg.execute_batch(
            [ToolCall("a12", "approach", {"target": "mug", "max_steps": 12}, 1)],
            turn, pet.turn_states["robot-01"], motion_ready=True,
        )
        assert ok_12[0].ok is True
        assert ok_12[0].status == "queued"
        assert ok_12[0].data["pickup_authorized"] is False
        assert nav_calls[-1]["max_steps"] == 12

        # This existing synthetic router fixture tests the admission check,
        # not map or physical qualification. A later ON cannot authorize a
        # motion decision from before OFF, even with a ready current router.
        robot.motion_enabled = False
        robot.motion_enabled = True
        stale = await reg.execute_batch(
            [ToolCall("stale-motion", "approach", {"target": "mug"}, 1)],
            turn, pet.turn_states["robot-01"], motion_ready=True,
        )
        assert not stale[0].ok and stale[0].error == "approach_requires_active_motion_and_pose"
        assert len(nav_calls) == 1

        fresh_gen = pet.turn_states["robot-01"].on_human_speech_onset().value
        fresh = pet._build_active_tool_registry(
            "robot-01", state_bag={"motion_toggle_generation": robot.motion_toggle_generation},
        )
        current = await fresh.execute_batch(
            [ToolCall("fresh-motion", "approach", {"target": "mug"}, fresh_gen)],
            InteractionTurn("robot-01", fresh_gen, "human", "go to mug", is_directed=True),
            pet.turn_states["robot-01"], motion_ready=True,
        )
        assert current[0].ok and current[0].status == "queued"
        assert not current[0].pickup_authorized and len(nav_calls) == 2
    finally:
        await pet.close()


@pytest.mark.parametrize(
    "retire",
    ["none", "regrant", "disconnect", "interrupt", "reboot", "mute", "expiry", "retry", "session"],
)
async def test_physical_look_bridges_trigger_and_camera_owner_across_tool_rounds(
    tmp_path, retire, monkeypatch,
):
    class Speaker(SimulatedSpeaker):
        supports_passive_speech_budget = True

        def session(self, robots, *, passive=False):
            return super().session(robots)

    settings, _, heads, spk, _, pet = _make_pet(
        tmp_path, mode="hardware", speaker=Speaker(confirm_playback=True),
    )
    settings.vision_model = "local-vision"
    settings.mic_enabled = retire != "mute"
    rid = "robot-01"
    calls, seen = [], []

    class Vision:
        async def answer(self, question, images):
            seen.append(images)
            return "The red shape moved"

    class Brain:
        async def decide(self, context, tools, *, turn_generation):
            calls.append(context)
            if len(calls) == 1:
                return BrainDecision(
                    action="tool", turn_generation=turn_generation,
                    tool_calls=(
                        ToolCall("v1", "look", {"question": "What changed?"}, turn_generation),
                        ToolCall("b1", "inspect", {"target": "status"}, turn_generation),
                    ),
                )
            if retire == "regrant":
                settings.voice_vision_tools_enabled = False
                settings.voice_vision_tools_enabled = True
            elif retire == "disconnect":
                mm.hub.discard_video(rid)
            elif retire == "reboot":
                heads[rid]._last_camera = ("new-boot", 1)
            elif retire == "expiry":
                monkeypatch.setattr("desk_robot.multimodal.continuous_monotonic",
                                    lambda: after.received_continuous_at + 7.0)
            elif retire == "interrupt":
                pet.turn_states[rid].on_human_speech_onset()
            return BrainDecision(action="speak", text="The red shape moved",
                                 turn_generation=turn_generation)

    pet.scene = Vision()
    mm = MultimodalOrchestrator(settings, heads, pet.scene, asyncio.Lock())
    pet.multimodal = mm
    try:
        first = await heads[rid].snapshot()
        heads[rid].lifted = True
        second = await heads[rid].snapshot()
        assert first != second
        now = time.monotonic()
        before = mm.hub.offer(rid, first, now - 0.2, source="sensor")
        after = mm.hub.offer(rid, second, now, source="sensor")
        mm.hub.notify(rid, "touch_tap", now)
        mm.hub.notify(rid, "sound_clap", now)
        mm.hub.notify("robot-02", "whistle", now)
        turn = InteractionTurn(
            rid, 0, "human", "What changed?", is_directed=True, source_event_id="desk_scene_1",
        )
        reply = await pet.run_brain_turn(
            rid, turn, chat=Brain(), session_valid=lambda: retire != "session" or not seen,
        )
        if retire == "session":
            assert reply.action == "silence" and not spk.spoken
            assert seen == [[before.jpeg, after.jpeg]] and len(calls) == 1
            assert not mm._metrics[rid]["visual_answers"]
            return
        if retire == "retry":
            assert reply.text == "The red shape moved"
            settings.voice_vision_tools_enabled = False
            retried = await pet.run_brain_turn(rid, turn, chat=Brain())
            assert retried.action == "silence"
            assert not retried.text and not retried.tool_results
        assert [len(images) for images in seen] == [2]
        assert seen == [[before.jpeg, after.jpeg]]
        assert len(calls) == 2
        results = {item["call_id"]: item for item in calls[-1]["tool_results"]}
        assert results["b1"]["ok"], results["b1"]
        assert results["b1"]["name"] == "inspect"
        result = results["v1"]["data"]
        assert result["description"] == "The red shape moved"
        assert result["frames_used"] == 2
        assert result["verified_motion"] is False
        for ctx in calls:
            expected = {"touch_tap"} if retire == "mute" else {"touch_tap", "sound_clap"}
            assert {cue["kind"] for cue in ctx["recent_sensor_events"]} == expected
            assert "jpeg" not in json.dumps(ctx).lower()
        if retire in ("none", "mute", "retry"):
            assert spk.spoken == [(rid, "The red shape moved")]
            assert reply.text == "The red shape moved"
        else:
            assert reply.action == "silence" and not spk.spoken
    finally:
        await mm.close()
        await pet.close()



@pytest.mark.parametrize(
    "expiry", [
        "fresh", "context_assembly", "planner", "synthesis", "bridge_ack",
        "clock_error", "source_loss",
    ],
)
async def test_live_look_ages_out_without_aborting_the_speaker(
    settings, tokens, monkeypatch, expiry, mock_http_network,
):
    from io import BytesIO
    from wave import open as open_wave

    from desk_robot import multimodal, runtime
    from desk_robot import pet as pet_module
    from PIL import Image, ImageDraw

    settings.mode = "hardware"
    settings.robots = settings.robots[:1]
    settings.camera_enabled = settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = True
    settings.model_name = "fixture-planner"
    settings.vision_model = "fixture-scene"
    rid = settings.robots[0].id
    settings.robots[0].device_id = "fixture-head"
    monkeypatch.setenv(settings.speech_bridge_token_env, "s" * 40)

    jpeg, wav = BytesIO(), BytesIO()
    fixture = Image.new("RGB", (160, 120), "white")
    ImageDraw.Draw(fixture).rectangle((34, 24, 70, 61), fill="black")
    fixture.save(jpeg, "JPEG")
    with open_wave(wav, "wb") as wave:
        wave.setparams((1, 2, 32000, 0, "NONE", "not compressed"))
        wave.writeframes(bytes(640))

    head = SimulatedHead(rid)

    async def snapshot():
        return jpeg.getvalue()

    async def aux_status():
        return {
            "robot_id": rid, "force": {"boot_id": 7},
            "proximity": {"boot_id": 7, "valid": False},
            "power": {"fuel_valid": True, "fuel_seq": 3, "fuel_age_ms": 15,
                      "soc_centi": 6400, "cell_mv": 3880},
        }

    monkeypatch.setattr(head, "snapshot", snapshot)
    monkeypatch.setattr(head, "aux_status", aux_status, raising=False)
    offset, clock_error = 0.0, False
    original_continuous_clock = multimodal.continuous_monotonic

    def scene_clock():
        nonlocal clock_error
        if clock_error:
            clock_error = False
            raise OSError("fixture's scene clock sample failed")
        return original_continuous_clock() + offset

    monkeypatch.setattr(multimodal, "continuous_monotonic", scene_clock)
    monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: (
        original_continuous_clock() + offset
    ))
    model_contexts, audio_paths = [], []
    sentence = "A dark square is visible."
    private_note = "The brass compass is in the crescent drawer."
    grant = settings.camera_consent_generation

    def model(request):
        nonlocal offset, clock_error
        path = request.url.path
        if path == "/api/status":
            assert request.method == "GET" and not request.content
            return httpx.Response(200, json={"cloud": {"disabled": True}})
        payload = json.loads(request.content)
        if path == "/api/chat":
            if payload["model"] == settings.vision_model:
                assert len(payload["messages"][0]["images"]) == 1
                response = {"answer": sentence, "confidence": .91, "visually_supported": True}
            else:
                assert payload["model"] == settings.model_name
                assert not any(message.get("images") for message in payload["messages"])
                context = next(m["content"] for m in reversed(payload["messages"])
                               if m["role"] == "user")
                model_contexts.append(json.loads(context))
                if len(model_contexts) == 1:
                    return httpx.Response(200, json={"message": {"content": "", "tool_calls": [
                        {"id": "camera", "function": {"name": "look",
                         "arguments": {"question": "What square do you see?"}}},
                        {"id": "body", "function": {"name": "inspect",
                         "arguments": {"target": "pickup_status"}}},
                        {"id": "fuel", "function": {"name": "inspect",
                         "arguments": {"target": "aux_status"}}},
                        {"id": "memory", "function": {"name": "recall",
                         "arguments": {"op": "search", "scope": "memory",
                                       "query": "brass compass"}}},
                    ]}})
                assert private_note in context
                received = {row["call_id"]: row for row in model_contexts[-1]["tool_results"]}
                assert received.get("fuel", {}).get("data", {}).get("data", {}).get(
                    "fuel_gauge", {}
                ), received
                if expiry == "planner":
                    offset = 6.25
                response = {"action": "speak", "text": sentence, "active_target": "square"}
            return httpx.Response(200, json={"message": {"content": json.dumps(response)}})

        audio_paths.append(path)
        if path == "/session":
            return httpx.Response(200, json={
                **payload, "expires_in_seconds": 60 if payload["enabled"] else 0,
            })
        if path == "/v1/audio/speech":
            if expiry == "synthesis":
                offset = 6.25
            if expiry == "clock_error":
                clock_error = True
            if expiry == "source_loss":
                owner.multimodal.hub.discard_video(rid)
            return httpx.Response(200, content=wav.getvalue())
        if path == "/speak":
            if expiry == "bridge_ack":
                offset = 6.25
            return httpx.Response(200, json={
                "device_id": payload["device_id"], "transmitted": True,
                "physical_playback_verified": False, "playback_confirmed": True,
            })
        if path == "/interrupt":
            return httpx.Response(200, json={
                "device_id": payload["device_id"], "interrupted": True,
                "head_flush_requested": True, "head_flush_acknowledged": True,
                "head_queue_drained": True, "queued_pcm_samples": 0, "flush_generation": 1,
            })
        pytest.fail(f"Unexpected mocked request: {path}")

    async with mock_http_network(model):
        owner = runtime.Runtime(settings, heads={rid: head}, vision=object())
        assert owner.memory.remember(
            rid, "fixture-note", private_note, kind="user_fact", source_robot=rid, witnessed=True,
        )
        context_expired = False
        if expiry == "context_assembly":
            list_projects = owner.memory.list_projects

            def expire_after_projects(*args, **kwargs):
                nonlocal context_expired, offset
                projects = list_projects(*args, **kwargs)
                if len(model_contexts) == 1:
                    offset = 6.25
                    context_expired = True
                return projects

            monkeypatch.setattr(owner.memory, "list_projects", expire_after_projects)
        app = create_app(settings, runtime=owner)
        app.state.runtime = owner
        app.state.operator_token = tokens["DESK_ROBOT_API_TOKEN"]
        app.state.tool_token = tokens["DESK_ROBOT_TOOL_TOKEN"]
        headers = {"Authorization": "Bearer " + app.state.operator_token}
        request = {"event_id": "look-age", "text": "What square do you see?"}
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://mac.invalid",
                headers=headers,
            ) as mac:
                path = f"/v1/pet/{rid}/turn"
                result = await mac.post(path, json=request)
                assert settings.camera_consent_generation == grant
                assert context_expired is (expiry == "context_assembly")
                if expiry == "source_loss":
                    assert result.status_code == 503, result.text
                    assert audio_paths == ["/session", "/v1/audio/speech", "/interrupt", "/session"]
                    return

                assert result.status_code == 200, result.text
                body = result.json()
                tool_results = {row["call_id"]: row for row in body["tool_results"]}
                assert tool_results["body"]["ok"] and tool_results["body"]["status"] == "observed"
                if expiry == "fresh":
                    assert not tool_results["body"]["data"]["verified_charging"]
                    assert body["action"] == "speak" and body["text"] == sentence
                    assert body["active_target"] == "square"
                    assert tool_results["camera"]["data"]["description"] == sentence
                else:
                    assert body["action"] == "silence" and body["text"] == ""
                    assert body["active_target"] != "square"
                    assert "camera" not in tool_results
                    assert all(tool_results[key]["ok"] and "data" not in tool_results[key]
                               for key in ("body", "fuel", "memory"))
                    assert private_note not in json.dumps(body)
                submitted = expiry in {"fresh", "bridge_ack"}
                expected_audio = {
                    "fresh": ["/session", "/v1/audio/speech", "/speak", "/session"],
                    "context_assembly": [],
                    "planner": [],
                    "synthesis": ["/session", "/v1/audio/speech", "/session"],
                    "clock_error": ["/session", "/v1/audio/speech", "/session"],
                    "bridge_ack": ["/session", "/v1/audio/speech", "/speak", "/session"],
                }[expiry]
                assert audio_paths == expected_audio
                assert owner.conversation.speaker.last_playback_confirmed_for(rid) is submitted
                history = owner.conversation.histories.get(rid, [])
                assert any(m["role"] == "assistant" and m["content"] == sentence
                           for m in history) is submitted
                replay = await mac.post(path, json=request)
                assert replay.status_code == 200
                assert replay.json()["text"] == "" and replay.json()["tool_results"] == []
                assert audio_paths == expected_audio
                assert len(model_contexts) == (1 if expiry == "context_assembly" else 2)
        finally:
            await owner.close()


@pytest.mark.parametrize("delay", [0.0, 0.5])
async def test_direct_inspect_rechecks_battery_after_reasoning(tmp_path, delay, monkeypatch):
    _, _, heads, _, _, pet = _make_pet(tmp_path, mode="hardware")
    rid = "robot-01"

    async def aux_status():
        return {
            "robot_id": rid, "force": {"boot_id": 7},
            "proximity": {"boot_id": 7, "valid": False},
            "power": {"fuel_valid": True, "fuel_seq": 3, "fuel_age_ms": 15,
                      "soc_centi": 6400, "cell_mv": 3880},
        }

    class Brain:
        async def decide(self, context, tools, *, turn_generation):
            if "tool_results" not in context:
                call = ToolCall("battery", "inspect", {"target": "aux_status"}, turn_generation)
                return BrainDecision(action="tool", tool_calls=(call,),
                                     turn_generation=turn_generation)
            receipt = context["tool_results"][0]["data"]
            assert receipt["data"]["fuel_gauge"]["soc_centi"] == 6400
            # The final answer checks the claimed quantity at the brain's clock.
            monkeypatch.setattr("desk_robot.pet_brain.continuous_monotonic",
                                lambda: receipt["received_continuous_at"] + delay)
            return BrainDecision(action="speak", text="My battery reads 64 percent right now.",
                                 turn_generation=turn_generation)

    monkeypatch.setattr(heads[rid], "aux_status", aux_status, raising=False)
    try:
        turn = InteractionTurn(rid, 0, "human", "How is your battery?", is_directed=True)
        reply = await pet.run_brain_turn(rid, turn, chat=Brain(), evaluate_only=True)
        assert reply.action == ("silence" if delay else "speak")
    finally:
        await pet.close()


@pytest.mark.parametrize('boundary', ['read', 'peer_read'])
async def test_preseal_motion_generation_survives_only_original_grant(
    tmp_path, monkeypatch, boundary,
):
    from desk_robot.speech_adapters import OllamaChat
    RID, PEER, QUERY = 'robot-01', 'robot-02', 'blue mug'
    settings, memory, heads, speaker, conv, pet = _make_pet(tmp_path)
    entered, release = asyncio.Event(), asyncio.Event()
    nav, plan, received = [], [], []
    old_event, new_event = 'held-approach-batch', 'fresh-approach-batch'
    old_text = 'Recall the blue mug and approach if permitted.'
    new_text = 'Check the blue mug and approach in this new turn.'
    robot, peer = settings.robot(RID), settings.robot(PEER)
    pet.states[RID].enabled = True
    await pet._touch_from_body(RID, pet.states[RID].generation)
    robot.motion_enabled = peer.motion_enabled = True
    old_motion_generation = robot.motion_toggle_generation
    peer_motion_generation = peer.motion_toggle_generation
    assert memory.remember(RID, 'mug-source', 'Blue mug on my desk near the lamp.',
                           kind='heard_human', source_robot=RID, witnessed=True)

    def planned(rid, **kw):
        plan.append((rid, kw))
        return SimpleNamespace(status='planned', reason=None), None, None

    async def approach(rid, **kw):
        nav.append((rid, kw))
        return SimpleNamespace(id=f'fixture-job-{len(nav)}', state='queued')

    pet.spatial = SimpleNamespace(
        states={RID: SimpleNamespace(grid=SimpleNamespace(anchored=True), envelope=object())},
        plan_navigation=planned,
    )
    pet.coordinator = SimpleNamespace(approach=approach)
    actual_read = conv._run_tracked_memory_read

    async def tracked_read(fn, *args, **kwargs):
        result = await actual_read(fn, *args, **kwargs)
        if not entered.is_set() and fn == memory.event_replay_fenced and args == (RID, old_event):
            assert result is False
            entered.set()
            await release.wait()
        return result

    monkeypatch.setattr(conv, '_run_tracked_memory_read', tracked_read)

    async def backend(request):
        assert request.url.path == '/api/chat'
        messages = json.loads(request.content)['messages']
        context = json.loads(next(m['content'] for m in reversed(messages) if m['role'] == 'user'))
        rows = context.get('tool_results') or []
        assert context['text'] in (old_text, new_text)
        if rows:
            received.append((context['text'], rows))
            return httpx.Response(
                200, json={'message': {'content': json.dumps({'action': 'silence'})}},
            )
        return httpx.Response(200, json={'message': {'content': '', 'tool_calls': [
            {'id': 'owned-recall', 'function': {'name': 'recall', 'arguments': {
                'op': 'search', 'scope': 'memory', 'query': QUERY,
            }}},
            {'id': 'motion-request', 'function': {'name': 'approach', 'arguments': {
                'target': QUERY, 'max_steps': 1,
            }}},
        ]}})

    task = None
    try:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(backend), trust_env=False,
        ) as provider:
            chat = OllamaChat(settings, provider)
            conv.chat = chat
            task = asyncio.create_task(pet.run_brain_turn(RID, InteractionTurn(
                RID, 0, 'human', old_text, priority=PRIORITY_HUMAN_SPEECH,
                is_directed=True, source_event_id=old_event,
            )))
            await asyncio.wait_for(entered.wait(), 2)
            assert not nav and not plan
            generation = pet.turn_states[RID].generation
            assert generation == 0
            # Use real per-pet RobotConfig property generation as existing Phase4
            # fixture does. This is NOT a physical HALT or map calibration test.
            selected = peer if boundary == 'peer_read' else robot
            selected.motion_enabled = False
            selected.motion_enabled = True
            assert (robot.motion_toggle_generation, peer.motion_toggle_generation) == (
                (old_motion_generation, peer_motion_generation + 2)
                if boundary == 'peer_read' else (old_motion_generation + 2, peer_motion_generation)
            )
            assert pet.turn_states[RID].generation == generation
            release.set()
            result = await asyncio.wait_for(task, 3)
            first = tuple(result.tool_results)
            assert list(first) == received[0][1]
            assert [r['name'] for r in first] == ['recall', 'approach']
            assert first[0]['ok'] and any(
                m['event_id'] == 'mug-source' for m in first[0]['data']['memories']
            )
            old_receipt = first[1]
            old_nav = tuple(nav)
            old_plans = tuple(plan)
            # Distinct genuine new accepted turn captures current grant and can
            # queue only the inert route fixture, preserving source-read receipt.
            fresh = await pet.run_brain_turn(RID, InteractionTurn(
                RID, 0, 'human', new_text, priority=PRIORITY_HUMAN_SPEECH,
                is_directed=True, source_event_id=new_event,
            ))
            assert list(fresh.tool_results) == received[1][1]
            assert fresh.tool_results[0]['ok'] and fresh.tool_results[1]['status'] == 'queued'
            assert fresh.tool_results[1]['data']['job_id'] == f'fixture-job-{len(nav)}'
            assert not fresh.tool_results[1]['verified_motion']
            assert not fresh.tool_results[1]['pickup_authorized']
            assert all(rid == RID and kw['max_steps'] == 1 for rid, kw in nav)
            if boundary == 'peer_read':
                assert old_receipt['ok'] and old_receipt['status'] == 'queued'
                assert len(old_nav) == 1 and len(nav) == 2
                assert not old_plans and not plan
            else:
                assert not old_receipt['ok']
                assert (
                    old_receipt['error'] == 'approach_requires_active_motion_and_pose'
                ), old_receipt
                assert not old_receipt['verified_motion'] and not old_receipt['pickup_authorized']
                assert old_nav == old_plans == () and len(nav) == 1
    finally:
        release.set()
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await pet.close()
