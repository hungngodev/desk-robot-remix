"""Wave 1B regressions for voice recall scoping, speech retraction, and disabled memory."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import time
import types
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.memory import (
    MemoryStore,
    voice_recall_local_window,
    voice_recall_scope,
    yesterday_local_window,
)
from desk_robot.multimodal import CameraFrameHub
from desk_robot.pet import SceneChange

CODE_ROOT = Path(__file__).resolve().parents[1]
OVERLAY_DIR = CODE_ROOT / "laptop" / "server" / "overlay"


@pytest.fixture
def load_overlay(monkeypatch):
    monkeypatch.syspath_prepend(str(OVERLAY_DIR))

    def _load(name: str, bridge_connections=None):
        if "desk_robot_bridge" not in sys.modules:
            stub = types.ModuleType("desk_robot_bridge")
            stub.connections = {}
            stub.voice_turn_generation = {"mac-01": 0}
            stub.robot_for_device = lambda dev: "robot-01" if dev == "mac-01" else None
            stub._connection_ready = True
            monkeypatch.setitem(sys.modules, "desk_robot_bridge", stub)
        if "plugins_func.functions.desk_robot_tools" not in sys.modules:
            pkg = types.ModuleType("plugins_func")
            pkg.__path__ = []
            funcs = types.ModuleType("plugins_func.functions")
            funcs.__path__ = []
            tools = types.ModuleType("plugins_func.functions.desk_robot_tools")

            async def _unexpected_call(*args, **kwargs):
                return {"error": "unexpected_tool_call"}

            tools.call = _unexpected_call
            for mod_name, mod in (
                ("plugins_func", pkg),
                ("plugins_func.functions", funcs),
                ("plugins_func.functions.desk_robot_tools", tools),
            ):
                monkeypatch.setitem(sys.modules, mod_name, mod)
        if bridge_connections:
            sys.modules["desk_robot_bridge"].connections.update(bridge_connections)
        spec = importlib.util.spec_from_file_location(name, OVERLAY_DIR / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        return module

    return _load


def test_1233_yesterday_window_dst_and_voice_context_filter(
    tmp_path, settings, tokens, load_overlay, monkeypatch,
):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from fastapi.testclient import TestClient

    intents = load_overlay("desk_robot_voice_intents")
    route, payload = intents.native_readonly_request("Do you remember yesterday?")
    assert route == "voice-context" and payload == {"question": "Do you remember yesterday?"}

    # Spring-forward 23h day and fall-back 25h day still stay inside the prior calendar date.
    tz = ZoneInfo("America/New_York")
    spring_day = datetime(2026, 3, 9, 12, 0, tzinfo=tz).timestamp()
    fall_day = datetime(2026, 11, 2, 12, 0, tzinfo=tz).timestamp()
    s_lo, s_hi = yesterday_local_window(spring_day, tz=tz)
    f_lo, f_hi = yesterday_local_window(fall_day, tz=tz)
    assert round(s_hi - s_lo) == 23 * 3600
    assert round(f_hi - f_lo) == 25 * 3600

    for day, month, elapsed in ((8, 3, 11), (1, 11, 13)):
        noon = datetime(2026, month, day, 12, tzinfo=tz).timestamp()
        midnight = datetime(2026, month, day, tzinfo=tz).timestamp()
        assert voice_recall_local_window(noon, "earlier_today", tz=tz) == (midnight, noon)
        assert noon - midnight == elapsed * 3600

    assert voice_recall_scope("Do you remember yesterday?") == (None, "yesterday", None)
    assert voice_recall_scope("What did I say about the orchestra yesterday?") == (
        "human", "yesterday", "What did I say about the orchestra",
    )
    assert voice_recall_scope("What did we discuss?") == ("conversation", None, None)

    store = MemoryStore(tmp_path / "mem", [r.id for r in settings.robots])
    y_lo, y_hi = yesterday_local_window(time.time())
    now = y_hi + 3600
    monkeypatch.setattr(time, "time", lambda: now)
    assert store.set_core_fact("robot-01", "activity", "Tennis")
    assert store.set_core_fact("robot-01", "orchestra", "String section")
    store.remember(
        "robot-01", "ev_y_orch", "Went to the orchestra concert",
        kind="heard_human", source_robot="robot-01", witnessed=True, observed_at=y_lo + 3600,
    )
    for event_id, summary, observed_at in (
        ("ev_t_orch", "Today I rehearsed with the orchestra", now),
        ("ev_t_please", "The song title was Please", now),
        ("ev_t_yword", "Today I quoted the word yesterday", now),
        ("ev_prior_yword", "I wrote the word yesterday", y_lo - 3600),
    ):
        assert store.remember(
            "robot-01", event_id, summary,
            kind="heard_human", source_robot="robot-01", witnessed=True, observed_at=observed_at,
        )
    for i in range(6):
        store.remember(
            "robot-01", f"ev_t_{i}", f"Today activity number {i}",
            kind="observed_object", source_robot="robot-01", witnessed=True, observed_at=now - i,
        )

    settings.voice_memory_tools_enabled = True
    conv = types.SimpleNamespace(_private_memory_generation={"robot-01": 0})
    runtime = types.SimpleNamespace(
        memory=store, conversation=conv, multimodal=None, close=lambda: asyncio.sleep(0),
    )
    headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
    path = "/v1/pet/robot-01/voice-context"
    with TestClient(create_app(settings, runtime=runtime)) as client:
        resp = client.get(
            path,
            headers=headers, params={"query": "Do you remember yesterday?"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["matched"] is True
        assert [m["event_id"] for m in body["memories"]] == ["ev_y_orch"]

        resp_topic = client.get(
            "/v1/pet/robot-01/voice-context",
            headers=headers, params={"query": "Do you remember activity yesterday?"},
        )
        assert resp_topic.status_code == 200
        miss = resp_topic.json()
        assert miss["matched"] is False and miss["memories"] == []
        assert miss["selected_core_fact"] is None
        assert {f["slot"] for f in miss["core_facts"]} == {"activity", "orchestra"}
        assert intents.native_grounded_fact(route, miss)["available"] is False

        dated = client.get(
            "/v1/pet/robot-01/voice-context", headers=headers,
            params={"query": "Do you remember the orchestra from yesterday?"},
        ).json()
        assert dated["selected_core_fact"] is None
        fact = intents.native_grounded_fact(route, dated)
        assert [m["event_id"] for m in fact["recollections"]] == ["ev_y_orch"]
        assert "operator_curated_preference" not in fact

        general = client.get(
            "/v1/pet/robot-01/voice-context", headers=headers,
            params={"query": "Do you remember the orchestra?"},
        ).json()
        assert general["selected_core_fact"] == {"slot": "orchestra", "value": "String section"}

        for question in ("What did I say yesterday?", "What did I say yesterday…?"):
            response = client.get(path, headers=headers, params={"query": question})
            assert response.status_code == 200
            result = response.json()
            assert [record["event_id"] for record in result["memories"]] == ["ev_y_orch"]
            assert result["speech_scope"] == "human"

        today = client.get(
            path, headers=headers, params={"query": "What did I say today…?"},
        ).json()
        assert today["retrieval"] == "topic"
        assert {record["event_id"] for record in today["memories"]} == {"ev_t_orch", "ev_t_yword"}

        for question in (
            "Do you remember yesterday, please?",
            "What did I say about the orchestra yesterday, please?",
        ):
            route, payload = intents.native_readonly_request(question)
            assert route == "voice-context" and payload == {"question": question}
            result = client.get(path, headers=headers, params={"query": question}).json()
            recollections = intents.native_grounded_fact(route, result)["recollections"]
            assert [row["event_id"] for row in recollections] == ["ev_y_orch"]
            assert recollections[0]["kind"] == "heard_human"
            assert recollections[0]["source_robot"] == "robot-01"
            assert result["selected_core_fact"] is None

        for scope, question in (
            (None, "Do you remember the song title Please, please?"),
            ("human", "What did I say about the orchestra yesterday please?"),
            ("human", "What did I say about the orchestra yesterday, please repeat it?"),
        ):
            assert voice_recall_scope(question) == (scope, None, question)
        for question in (
            "Do you remember the song title Please, please?",
            "Do you remember the song title Please, please…?",
        ):
            generic = client.get(path, headers=headers, params={"query": question}).json()
            assert [record["event_id"] for record in generic["memories"]] == ["ev_t_please"]


@pytest.mark.parametrize("query", [
    "What did I say today?",
    "What did I say about Task-Earlier Today?",
    "What did I say about the metronome not earlier today?",
    "What did I say about the metronome, not from earlier today?",
])
def test_earlier_today_does_not_add_a_day_filter_when_unqualified_or_negated(query):
    assert voice_recall_scope(query) == ("human", None, query)


async def test_explicit_earlier_today_does_not_recall_yesterday_or_future(
    settings, tokens, load_overlay, monkeypatch,
):
    from desk_robot.proactive_brain import proactive_memory_recall_receipt

    intents = load_overlay("desk_robot_voice_intents")
    _, midnight = yesterday_local_window(time.time())
    now = midnight + 7200
    monkeypatch.setattr(time, "time", lambda: now)
    settings.voice_memory_tools_enabled = True
    robot = settings.robots[0].id
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
    cases = [
        ("What did I say about not muting the metronome earlier today?", {"metronome_today"}),
        ("What did I say about the violin earlier today?", set()),
        ("What did I say about the violin yesterday?", {"violin_yesterday"}),
        ("What did I say about the violin?", {"violin_yesterday"}),
        ("What did I say earlier today?", {"metronome_today"}),
        ("What did I say, earlier today?", {"metronome_today"}),
        ("Do you remember anything from earlier today?", {"metronome_today"}),
    ]
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        runtime = app.state.runtime
        for event_id, summary, stamp in [
            ("metronome_old", "I muted the metronome.", midnight - 1),
            ("metronome_today", "Do not mute the metronome.", midnight),
            ("metronome_at_query", "I muted the metronome now.", now),
            ("metronome_future", "I muted the metronome again.", now + 1),
            ("violin_yesterday", "I repaired the violin.", midnight - 2),
        ]:
            assert runtime.memory.remember(
                robot, event_id, summary, observed_at=stamp, kind="heard_human",
                source_robot=robot, witnessed=True,
            )
        actual = {}
        for question, _ in cases:
            route, payload = intents.native_readonly_request(question)
            assert route == "voice-context" and payload == {"question": question}
            api = await client.get(
                f"/v1/pet/{robot}/voice-context", headers=headers, params={"query": question},
            )
            assert api.status_code == 200
            records = api.json()
            receipt = await proactive_memory_recall_receipt(
                runtime.pet, robot, query_hint=question,
            )
            recalled = receipt["data"]["memory_recall"]
            actual[question] = (records, recalled)

        for question, expected in cases:
            records, recalled = actual[question]
            expected_scope = None if question.startswith("Do you remember") else "human"
            assert records.get("speech_scope") == expected_scope
            api_ids = {row["event_id"] for row in records["memories"]}
            pet_ids = {row["event_id"] for row in recalled["episodes"]}
            assert (api_ids, pet_ids) == (expected, expected), question
            assert records["matched"] is recalled["matched"] is bool(expected)
            if expected == {"metronome_today"}:
                assert records["memories"][0]["summary"] == "Do not mute the metronome."
                assert recalled["episodes"][0]["summary"] == "Do not mute the metronome."


@pytest.mark.asyncio
async def test_1249_delete_own_utterance_clears_matching_spoken_history(tmp_path, fleet, tokens):
    fleet.mode = "sim"
    fleet.voice_memory_tools_enabled = True
    app = create_app(fleet)
    op_headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    tool_headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        rt = app.state.runtime
        rt.multimodal = types.SimpleNamespace(
            hub=CameraFrameHub([r.id for r in fleet.robots]),
            close=lambda: asyncio.sleep(0),
        )
        rt.pet.multimodal = rt.conversation.multimodal = rt.multimodal
        rt.pet.set_voice_monitor_ready(True)
        state = rt.pet.states["robot-01"]
        state.enabled = True
        await rt.pet._record_transmitted_proactive_speech(
            "robot-01", state, "Keep unrelated remark",
            change=SceneChange("touch_tap", "tap", 1.0),
            generation=state.generation,
            scheduled_activity=False,
            room_context_used=False,
            permitted=lambda: True,
            transmission_permitted=lambda: True,
        )
        await rt.pet._record_transmitted_proactive_speech(
            "robot-01", state, "The indigo notebook is under the lamp.",
            change=SceneChange("touch_tap", "tap", 1.0),
            generation=state.generation,
            scheduled_activity=False,
            room_context_used=False,
            permitted=lambda: True,
            transmission_permitted=lambda: True,
        )
        await rt.conversation.memory_admission.drain()
        utts = [e for e in rt.memory.recent("robot-01", limit=10) if e.kind == "own_utterance"]
        target = next(e for e in utts if "indigo notebook" in e.summary)

        deleted = await client.delete(
            f"/v1/pet/robot-01/memories/{target.event_id}", headers=op_headers,
        )
        assert deleted.status_code == 200 and deleted.json()["removed"] is True

        inter = (await client.get(
            "/v1/pet/robot-01/interaction-context", headers=tool_headers,
        )).json()
        voice = (await client.get("/v1/pet/robot-01/voice-context", headers=tool_headers)).json()
        assert "indigo notebook" not in inter["model_context"]
        assert "Keep unrelated remark" in inter["model_context"]
        assert any(
            "Keep unrelated remark" in item.get("content", "")
            for item in inter["current_interaction_timeline"]
        )
        assert all(
            "indigo notebook" not in item.get("content", "")
            for item in voice["current_interaction_timeline"]
        )


def test_1263_and_1298_fts_strips_trailing_time_qualifiers_and_asr_prefix(tmp_path, settings):
    store = MemoryStore(tmp_path / "mem", [r.id for r in settings.robots])
    now = time.time()
    store.remember(
        "robot-01", "ev_train", "Someone spoke (uncertain ASR): I took an earlier train to Boston.",
        kind="heard_human", source_robot="robot-01", witnessed=True, observed_at=now - 30,
    )
    store.remember(
        "robot-01", "ev_party",
        "Someone spoke (uncertain ASR): The party starts at an earlier time.",
        kind="heard_human", source_robot="robot-01", witnessed=True, observed_at=now - 20,
    )
    store.remember(
        "robot-01", "ev_umb", "Someone spoke (uncertain ASR): I left my umbrella on the porch.",
        kind="heard_human", source_robot="robot-01", witnessed=True, observed_at=now - 10,
    )
    # #1263: trailing "earlier" / "last time" must not turn unrelated events into matches.
    assert store.search("robot-01", "What did I say about the cello earlier?", own_only=True) == []
    assert store.search(
        "robot-01", "What did I say about the cello last time?", own_only=True,
    ) == []
    # Genuine topic hit excludes unrelated distractor; explicit "earlier train" still works.
    train_hits = store.search("robot-01", "What did I say about the train earlier?", own_only=True)
    assert [m.event_id for m in train_hits] == ["ev_train"]
    phrase_hits = store.search("robot-01", "What did I say about the earlier train?", own_only=True)
    assert any(m.event_id == "ev_train" for m in phrase_hits)

    # #1298: generated `heard_human` / `Someone spoke (uncertain ASR): ` prefix must not match.
    assert store.search("robot-01", "human resources interview", own_only=True) == []
    assert store.search("robot-01", "ASR project", own_only=True) == []
    store.remember(
        "robot-01", "ev_hr",
        "Someone spoke (uncertain ASR): My human resources interview is Friday.",
        kind="heard_human", source_robot="robot-01", witnessed=True, observed_at=now - 5,
    )
    hr_hits = store.search("robot-01", "human resources interview", own_only=True)
    assert [m.event_id for m in hr_hits] == ["ev_hr"]


@pytest.mark.asyncio
async def test_1271_native_disabled_voice_memory_explains_without_mac_403(
    tokens, load_overlay, monkeypatch,
):
    conn = types.SimpleNamespace(
        device_id="mac-01",
        session_id="sess-1",
        client_listen_mode="realtime",
        client_is_speaking=False,
    )
    load_overlay("desk_robot_voice_intents")
    omni = load_overlay("desk_robot_native_omni", bridge_connections={"mac-01": conn})
    session = omni.NativeOmniSession(
        conn, url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
        model="openbmb/MiniCPM-o-4_5", token=tokens["DESK_ROBOT_TOOL_TOKEN"],
    )
    session.connected = True
    session._head_session_id = "sess-1"
    session._mac_context_verified = True
    session._live_transcript_enabled = True
    session._memory_tools_enabled = False
    session.native_send_raw = lambda _: asyncio.sleep(0)
    calls = []

    async def fake_call(c, route, payload):
        calls.append((route, payload))
        return {"robot_id": "robot-01", "error": "unexpected"}

    monkeypatch.setattr(sys.modules["plugins_func.functions.desk_robot_tools"], "call", fake_call)
    epoch, turn = session._generation, session._readonly_turn
    facts = await session._run_readonly_batch(
        [("voice-context", {"question": "Do you remember my violin?"}, epoch, turn)],
    )
    assert calls == []
    assert facts == [{
        "source": "private_opt_in_memory_disabled",
        "available": False,
        "reason": "voice_memory_disabled",
        "memory_searched": False,
        "physical_action_verified": False,
    }]
    packed = json.loads(omni.pack_grounded_facts(facts, limit=1800))
    assert packed[0]["reason"] == "voice_memory_disabled"
