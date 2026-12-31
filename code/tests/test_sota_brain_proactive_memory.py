"""Regressions for SOTA proactive brain, tool orchestration, and memory recall."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import time
import unicodedata
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.conversation import Conversation, OllamaChat
from desk_robot.memory import (
    CoreFact,
    Memory,
    MemoryStore,
    match_curated_fact,
    yesterday_local_window,
)
from desk_robot.multimodal import CameraFrameHub
from desk_robot.object_search import SearchViewpoint
from desk_robot.object_targets import ObjectEvidence
from desk_robot.pet import PetController, ProactiveEvidence
from desk_robot.pet_brain import ProactiveTurnContext
from desk_robot.proactive_brain import (
    BrainDecision,
    InteractionTurn,
    ToolCall,
    proactive_memory_recall_receipt,
    proactive_spatial_recall_receipt,
)
from desk_robot.route_planner import SafetyEnvelope
from desk_robot.simulator import (
    SimulatedChat,
    SimulatedHead,
    SimulatedScene,
    SimulatedSpeaker,
)
from desk_robot.spatial_grid import RangeCellBatch
from desk_robot.spatial_runtime import SpatialRuntime
from desk_robot.vision import SceneChange
from desk_robot.vision_admission import VisionCallAdmission
from fastapi.testclient import TestClient


async def _eval_proactive(
    pet: PetController,
    robot_id: str,
    change: SceneChange,
    context: object,
    *,
    offered_at: float | None = None,
    model_context_permitted=lambda: True,
    person_cue_fallback=None,
    max_tool_rounds: int = 2,
) -> str | None:
    """Evaluate a proactive turn through the canonical PetBrain.run_brain_turn() loop."""
    now = time.monotonic() if offered_at is None else offered_at
    state = pet.states[robot_id]
    pctx = ProactiveTurnContext(
        change=change,
        generation=state.generation,
        offered_at=now,
        offered_continuous_at=None,
        offered_quiet_revision=None,
        offered_deep_focus_revision=None,
        offered_job_revision=None,
        recent_memory=(),
        context=context,
        grants=pet._capture_proactive_grants(robot_id, camera_consent_generation=None),
        private_memory_allowed=False,
        live_context_used=False,
        room_context_used=False,
        camera_derived=False,
        camera_generation=None,
        camera_context_generation=None,
        non_focus_exempt=False,
        scheduled_activity=False,
        person_cue_fallback=person_cue_fallback,
        permitted=model_context_permitted,
        newer_human_turn=lambda: False,
        evidence=ProactiveEvidence(),
    )
    turn = InteractionTurn(
        robot_id=robot_id,
        turn_generation=pet.turn_states[robot_id].generation,
        role="event",
        text=change.description,
        is_directed=False,
    )
    decision = await pet.run_brain_turn(
        robot_id,
        turn,
        proactive=pctx,
        evaluate_only=True,
        max_tool_rounds=max_tool_rounds,
    )
    return decision.text if decision.action == "speak" and decision.text else None


def _sample_native_module(monkeypatch):
    import asyncio
    import importlib.util

    locks: dict[str, asyncio.Lock] = {}
    fake_bridge = SimpleNamespace(
        connections={},
        voice_turn_generation={"mac-01": 0},
        robot_for_device=lambda dev: "robot-01" if dev == "mac-01" else None,
        lease_stopping=False, lease_ids=frozenset(), lease_until=0.0,
        speaker_locks=locks,
        speaker_lock_for=lambda dev: locks.setdefault(dev, asyncio.Lock()),
        human_speech_active=lambda: False,
    )
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", fake_bridge)
    monkeypatch.syspath_prepend(str(root / "laptop/server/overlay"))
    spec = importlib.util.spec_from_file_location(
        "desk_robot_native_omni",
        root / "laptop/server/overlay/desk_robot_native_omni.py",
    )
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "desk_robot_native_omni", mod)
    spec.loader.exec_module(mod)
    return mod, fake_bridge


async def test_ollama_proactive_decision_scopes_tools_and_blocks_final_inspect():
    captured: list[dict] = []
    mode = "recall"

    def handle(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        if mode == "recall":
            reply = {
                "action": "tool",
                "text": "",
                "mood": "none",
                "active_target": None,
                "tool_calls": [{"name": "recall", "arguments": {"scope": "memory"}}],
            }
        elif mode == "double_tool":
            reply = {
                "action": "tool",
                "text": "",
                "mood": "none",
                "active_target": None,
                "tool_calls": [{"name": "inspect", "arguments": {"target": "status"}}],
            }
        else:
            reply = {
                "action": "silence",
                "text": "",
                "mood": "none",
                "active_target": None,
                "tool_calls": [],
            }
        return httpx.Response(200, json={"message": {"content": json.dumps(reply)}})

    from desk_robot.config import ModelEndpointConfig
    cfg = SimpleNamespace(
        model_endpoint=ModelEndpointConfig(url="http://127.0.0.1:11434", model="local"),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        chat = OllamaChat(cfg, client)
        mode = "silence"
        await chat.decide({"text": "Default tools"}, ("inspect",))
        assert [t["function"]["name"] for t in captured[0]["tools"]] == ["inspect"]

        mode = "recall"
        dec = await chat.decide(
            {"text": "Extended tools"},
            ("inspect", "recall", "look"),
        )
        assert dec.action == "tool" and dec.tool_calls[0].name == "recall"
        assert [t["function"]["name"] for t in captured[1]["tools"]] == [
            "inspect", "recall", "look",
        ]

        mode = "double_tool"
        with pytest.raises(RuntimeError, match="Invalid model decision"):
            await chat.decide({"text": "Post-inspect"}, ())
        assert captured[2]["format"]["properties"]["action"]["enum"] == ["silence", "speak"]
        assert captured[2]["format"]["properties"]["tool_calls"]["maxItems"] == 0
        assert "tools" not in captured[2]


@pytest.mark.parametrize("invalidate", ["revision", "regrant"])
async def test_tool_added_private_context_is_retired_while_model_finishes(
    settings, tmp_path, invalidate,
):
    settings.voice_memory_tools_enabled = True
    ids = [robot.id for robot in settings.robots]
    robot_id = ids[0]
    memory = MemoryStore(tmp_path, ids)
    memory.set_core_fact(robot_id, "favorite_color", "cobalt blue")
    entered, finish = asyncio.Event(), asyncio.Event()

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            if not context.get("tool_results"):
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c1", "recall", {"scope": "memory"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            assert "cobalt blue" in json.dumps(context["tool_results"][-1])
            entered.set()
            await finish.wait()
            return BrainDecision(
                action="speak",
                text="You prefer cobalt blue.",
                turn_generation=turn_generation,
            )

    conversation = Conversation(settings, Chat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, {}, conversation, memory, SimulatedScene())
    ctx = SimpleNamespace(recent="", core="", interaction="")
    task = asyncio.create_task(_eval_proactive(
        pet, robot_id, SceneChange("touch_tap", "What is my favorite color?", 1.0), ctx,
        offered_at=time.monotonic(), model_context_permitted=lambda: True,
    ))
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        if invalidate == "revision":
            conversation._private_memory_generation[robot_id] = 1
        else:
            settings.voice_memory_tools_enabled = False
            settings.voice_memory_tools_enabled = True
        finish.set()
        assert await task is None
    finally:
        finish.set()
        await asyncio.gather(task, return_exceptions=True)
        await pet.close()


def test_spatial_recall_keeps_acquisition_and_newer_negative_as_history(settings, tmp_path):
    ids = [robot.id for robot in settings.robots]
    robot_id = ids[0]
    spatial = SpatialRuntime(settings, MemoryStore(tmp_path, ids))
    state = spatial.states[robot_id]
    state.origin_id = "source-origin"
    state.observations.extend([
        ObjectEvidence(
            robot_id, "key", "camera_seen", 100.0, receipt_us=110,
            origin_id=state.origin_id, epoch=state.epoch, camera_boot=3,
            host_boot_id=spatial.host_boot_id, camera_grant=0, frame_seq=5,
            captured_us=100,
        ),
        ObjectEvidence(
            robot_id, "key", "camera_not_seen", 105.0, origin_id=state.origin_id,
            epoch=state.epoch, camera_boot=3, host_boot_id=spatial.host_boot_id,
            camera_grant=0, frame_seq=6,
        ),
    ])
    data = proactive_spatial_recall_receipt(
        SimpleNamespace(settings=settings, spatial=spatial), robot_id,
    )["data"]["spatial_recall"]
    sighting, = data["sightings"]
    assert sighting["seen_at_wall_s"] == 100.0
    assert sighting["frame_seq"] == 5
    assert sighting["captured_us"] == 100
    assert sighting["camera_boot"] == 3
    assert sighting["newer_camera_not_seen_at_wall_s"] == 105.0
    assert sighting["current_presence"] == "unknown"
    assert data["navigation_authorized"] is False


@pytest.mark.parametrize("changed", [
    {"robot_id": "robot-02"}, {"origin_id": "old-origin"}, {"epoch": 99},
    {"camera_boot": 99}, {"host_boot_id": "old-host"}, {"camera_grant": 99},
    {"receipt_us": None}, {"frame_seq": 0}, {"label": None},
    {"confidence": float("nan")}, {"confidence": 1.1}, {"floor_mm": (True, 2)},
])
def test_hardware_spatial_recall_rejects_invalid_or_retired_observations(
    settings, tmp_path, changed,
):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    robot_id = settings.robots[0].id
    spatial = SpatialRuntime(settings, MemoryStore(tmp_path, [robot_id]))
    state = spatial.states[robot_id]
    evidence = ObjectEvidence(
        robot_id, "key", "camera_seen", 100.0, receipt_us=110,
        origin_id=state.origin_id, epoch=state.epoch, anchor_id=state.anchor_id,
        calibration_id=state.calibration_id, camera_boot=state.camera_boot,
        host_boot_id=spatial.host_boot_id, camera_grant=settings.camera_consent_generation,
        frame_seq=5, captured_us=100, confidence=0.9,
    )
    owner = SimpleNamespace(settings=settings, spatial=spatial)
    state.observations.append(evidence)
    assert len(proactive_spatial_recall_receipt(owner, robot_id)["data"]["spatial_recall"][
        "sightings"
    ]) == 1
    state.observations[:] = [replace(evidence, **changed)]
    assert proactive_spatial_recall_receipt(owner, robot_id)["data"]["spatial_recall"][
        "sightings"
    ] == []


@pytest.mark.parametrize("length", [40, 41, 64])
def test_spatial_recall_preserves_exact_labels_and_frame_order(settings, tmp_path, length):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    robot = settings.robots[0].id
    spatial = SpatialRuntime(settings, MemoryStore(tmp_path, [robot]))
    state = spatial.states[robot]
    owner = SimpleNamespace(settings=settings, spatial=spatial)
    label = "k" * length
    other = label[:-1] + "B"
    sighting = ObjectEvidence(
        robot, label, "camera_seen", 200.0, receipt_us=110, captured_us=100,
        origin_id=state.origin_id, epoch=state.epoch, anchor_id=state.anchor_id,
        calibration_id=state.calibration_id, camera_boot=state.camera_boot,
        host_boot_id=spatial.host_boot_id, camera_grant=settings.camera_consent_generation,
        frame_seq=20, confidence=0.9,
    )

    def recall():
        data = proactive_spatial_recall_receipt(owner, robot)["data"]["spatial_recall"]
        assert not data["navigation_authorized"]
        return {row["label"]: row["newer_camera_not_seen_at_wall_s"] for row in data["sightings"]}

    absent = replace(sighting, source="camera_not_seen", seen_at_wall_s=210.0, frame_seq=21)
    state.observations[:] = [
        replace(absent, label=other), sighting,
        replace(absent, frame_seq=20),
        replace(absent, label=label, frame_seq=19, seen_at_wall_s=190.0),
        replace(sighting, label="k" * 65),
    ]
    assert recall() == {label: None}
    state.observations.extend([replace(sighting, label=other), absent])
    assert recall() == {label: 210.0, other: 210.0}
    state.observations.reverse()
    assert recall() == {label: 210.0, other: 210.0}


@pytest.mark.parametrize(
    "invalidate", [pytest.param(None, id="unchanged"), "regrant", "camera_boot", "origin"],
)
async def test_spatial_tool_permission_survives_second_model_and_audio_handoff(
    settings, tmp_path, invalidate,
):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    robot_id = settings.robots[0].id
    memory = MemoryStore(tmp_path, [robot_id])
    spatial = SpatialRuntime(settings, memory)
    state = spatial.states[robot_id]
    state.observations.append(ObjectEvidence(
        robot_id, "synthetic shared key", "camera_seen", 100.0, receipt_us=110,
        origin_id=state.origin_id, epoch=state.epoch, anchor_id=state.anchor_id,
        calibration_id=state.calibration_id, camera_boot=state.camera_boot,
        host_boot_id=spatial.host_boot_id, camera_grant=settings.camera_consent_generation,
        frame_seq=5, captured_us=100, confidence=0.9,
    ))
    entered, finish = asyncio.Event(), asyncio.Event()
    tool_messages, sessions = [], []

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            if not context.get("tool_results"):
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c1", "recall", {"scope": "spatial"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            tool_messages.append(context["tool_results"][-1])
            entered.set()
            await finish.wait()
            return BrainDecision(
                action="speak",
                text="I recall a key.",
                turn_generation=turn_generation,
            )

    class SpatialRecallSpeaker(SimulatedSpeaker):
        supports_passive_speech_budget = True

        @asynccontextmanager
        async def session(self, robots, *, passive):
            sessions.append((tuple(robot.id for robot in robots), passive))
            async with super().session(robots):
                yield

    speaker = SpatialRecallSpeaker()
    conversation = Conversation(settings, Chat(), speaker, memory=memory)
    pet = PetController(settings, {}, conversation, memory, SimulatedScene())
    pet.spatial = spatial
    pet.voice_monitor_ready = True
    pet.states[robot_id].enabled = True
    generation = pet.states[robot_id].generation
    task = asyncio.create_task(pet._speak(
        robot_id, SceneChange("touch_tap", "Where was the key?", 1.0), generation,
        offered_at=time.monotonic(),
    ))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        message, = tool_messages
        assert message["name"] == "recall"
        recall = message["data"]["spatial_recall"]
        assert recall["origin_id"] == state.origin_id
        assert recall["navigation_authorized"] is False
        sighting, = recall["sightings"]
        assert sighting["label"] == "synthetic shared key"
        assert sighting["frame_seq"] == 5
        assert sighting["camera_boot"] == state.camera_boot
        assert sighting["camera_grant"] == settings.camera_consent_generation

        if invalidate == "regrant":
            settings.voice_vision_tools_enabled = False
            settings.voice_vision_tools_enabled = True
        elif invalidate == "camera_boot":
            state.camera_boot += 1
        elif invalidate == "origin":
            state.origin_id = "new-origin"
        finish.set()
        await asyncio.wait_for(task, timeout=5)
        assert pet.states[robot_id].last_error is None
        if invalidate is None:
            assert sessions == [((robot_id,), False)]
            assert speaker.spoken == [(robot_id, "I recall a key.")]
            utterance, = memory.recent(robot_id)
            assert utterance.kind == "own_utterance"
            assert utterance.summary == "I recall a key."
        else:
            assert pet.states[robot_id].last_initiative_suppression == "tool_result_superseded"
            assert sessions == []
            assert speaker.spoken == []
            assert memory.count(robot_id) == 0
    finally:
        finish.set()
        await asyncio.gather(task, return_exceptions=True)
        await pet.close()


@pytest.mark.parametrize("error", [sqlite3.OperationalError, sqlite3.DatabaseError])
@pytest.mark.parametrize("method", ["core_facts", "recent", "search"])
async def test_failed_memory_inspection_never_enters_model_history(
    settings, tmp_path, monkeypatch, method, error,
):
    ids = [r.id for r in settings.robots]
    robot = ids[0]
    memory = MemoryStore(tmp_path, ids)
    seen_contexts: list[dict] = []

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            seen_contexts.append(context)
            if not context.get("tool_results"):
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall(
                            "c1",
                            "recall",
                            {"scope": "memory", "query": "" if method == "recent" else "lamp"},
                            turn_generation,
                        ),
                    ),
                    turn_generation=turn_generation,
                )
            return BrainDecision(
                action="speak",
                text="Remembered.",
                turn_generation=turn_generation,
            )

    conversation = Conversation(settings, Chat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, {}, conversation, memory, SimulatedScene())

    async def inspect():
        return await _eval_proactive(
            pet,
            robot,
            SceneChange("touch_tap", "" if method == "recent" else "lamp", 1.0),
            SimpleNamespace(recent="", core="", interaction=""),
            offered_at=time.monotonic(),
            model_context_permitted=lambda: True,
        )

    def fail(*args, **kwargs):
        raise error("private error")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(memory, method, fail)
            assert await inspect() is None
        assert len(seen_contexts) == 1
        assert "private error" not in json.dumps(seen_contexts)
        assert pet.states[robot].last_initiative_suppression == "read_only_tool_unavailable"
        assert await inspect() == "Remembered."
    finally:
        await pet.close()


@pytest.mark.parametrize(("change", "query"), [
    ("cancel", "lamp"), ("quiet", ""), ("timeout", "lamp"),
    ("delete", "lamp"), ("delete", ""), ("voice_regrant", "lamp"), ("share_regrant", ""),
    ("other_pet", "lamp"), ("other_pet", ""),
])
async def test_recall_rechecks_request_before_reading_episodes(
    settings, tmp_path, monkeypatch, change, query,
):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    settings.fleet_text_sharing_enabled = True
    robot, peer = [r.id for r in settings.robots]
    memory = MemoryStore(tmp_path, [robot, peer])
    memory.remember(robot, "lamp", "A blue lamp", kind="object", source_robot=robot, witnessed=True)
    conversation = Conversation(settings, None, SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, {}, conversation, memory, SimulatedScene())
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), Event()
    core_facts = memory.core_facts

    def blocked_core(*args, **kwargs):
        result = core_facts(*args, **kwargs)
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return result

    monkeypatch.setattr(memory, "core_facts", blocked_core)
    search, recent = Mock(wraps=memory.search), Mock(wraps=memory.recent)
    monkeypatch.setattr(memory, "search", search)
    monkeypatch.setattr(memory, "recent", recent)
    task = asyncio.create_task(proactive_memory_recall_receipt(pet, robot, query))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        if change in {"cancel", "quiet", "timeout"}:
            if change == "cancel":
                task.cancel()
            elif change == "quiet":
                pet._speech_tasks[robot] = task
                pet._speech_participants = frozenset({robot})
                await pet.set_quiet(robot, True)
            with pytest.raises(TimeoutError if change == "timeout" else asyncio.CancelledError):
                await task
            assert conversation.has_pending_memory_reads()
        else:
            if change == "voice_regrant":
                settings.voice_memory_tools_enabled = False
                settings.voice_memory_tools_enabled = True
            elif change == "share_regrant":
                settings.fleet_text_sharing_enabled = False
                settings.fleet_text_sharing_enabled = True
            elif change == "delete":
                assert memory.forget_episode(robot, "lamp")
                conversation.invalidate_private_memory(robot)
            else:
                conversation.invalidate_private_memory(peer)
            release.set()
            if change == "other_pet":
                receipt = await task
                assert receipt["data"]["memory_recall"]["episodes"][0]["event_id"] == "lamp"
                assert (search.call_count, recent.call_count) == ((1, 0) if query else (0, 1))
                return
            with pytest.raises(RuntimeError, match="consent or revision changed"):
                await task
        release.set()
        await conversation.drain_memory_reads()
        search.assert_not_called()
        recent.assert_not_called()
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await conversation.drain_memory_reads()
        await pet.close()


async def test_long_multilingual_recall_keeps_complete_evidence(settings, tmp_path):
    robot = settings.robots[0].id
    memory = MemoryStore(tmp_path, [robot])
    summary = "Đây là chìa khóa ở trên bàn. " * 5
    for n in range(3):
        memory.remember(robot, f"key_{n}", summary, kind="object",
                        source_robot=robot, witnessed=True)
    conversation = Conversation(settings, None, SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, {}, conversation, memory, SimulatedScene())
    try:
        receipt = await proactive_memory_recall_receipt(pet, robot)
        rows = receipt["data"]["memory_recall"]["episodes"]
        assert 0 < len(rows) < 3
        assert rows[0]["event_id"] == memory.recent(robot, limit=1)[0].event_id
        assert rows[0]["summary"] == summary.strip()
        assert receipt["data"]["memory_recall"]["partial_recall"]
        assert len(json.dumps(receipt["data"], ensure_ascii=True)) <= 1400
    finally:
        await pet.close()


@pytest.mark.parametrize("crowded", [False, True])
async def test_proactive_recall_keeps_report_time_independent_of_search_rank(
    settings, tmp_path, monkeypatch, crowded,
):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    robot = settings.robots[0].id
    now, offered = 1_700_000_000.25, time.monotonic()
    monkeypatch.setattr(time, "time", lambda: now)
    results = []

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            if not context.get("tool_results"):
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c1", "recall", {"scope": "memory"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            data = context["tool_results"][-1]["data"]
            results.append(data["memory_recall"]["episodes"])
            return BrainDecision(action="silence", turn_generation=turn_generation)

    for age in (7200, 172800):
        memory = MemoryStore(tmp_path / str(age), [robot])
        reports = [
            ("alpha", "My blue violin is in the study.", 86400),
            ("beta", "I moved the violin over to the garage.", age),
        ]
        if crowded:
            reports += [
                ("red", "I plan to bake sourdough, but the starter is at my brother's house.", 600),
                ("green", "I want to borrow exercise books from the library this weekend.", 300),
                ("white", "It is a sunny day, but the pollen count is quite high outside.", 150),
            ]
        for event, text, seconds in reports:
            memory.remember(
                robot, event, "Someone spoke (uncertain ASR): " + text,
                kind="heard_human", source_robot=robot, witnessed=True,
                observed_at=now - seconds, confidence=0.6,
            )
        conversation = Conversation(settings, Chat(), SimulatedSpeaker(), memory=memory)
        pet = PetController(settings, {}, conversation, memory, SimulatedScene())
        try:
            change = SceneChange("object", "blue violin", 1.0)
            context = (await pet._load_proactive_context(robot, change))[1]
            assert ("garage" not in context.recent) is crowded
            await _eval_proactive(
                pet, robot, change, context, offered_at=offered,
                model_context_permitted=lambda: True,
            )
        finally:
            await pet.close()

    for rows, age in zip(results, (7200, 172800), strict=True):
        by_id = {row["event_id"]: row for row in rows}
        assert set(by_id) == {"alpha", "beta"}
        assert by_id["alpha"]["observed_at"] == now - 86400
        assert by_id["beta"]["observed_at"] == now - age
        assert all("uncertain transcription" in row["provenance"] for row in rows)


async def test_targeted_recall_at_model_boundary(settings, tmp_path):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    ids = [r.id for r in settings.robots]
    robot = ids[0]
    memory = MemoryStore(tmp_path, ids)
    corrected = ("A lamp by the window. " + "I was there last week. " * 8
                 + "Correction: the lamp is now in Maya’s room, not mine.")
    memory.remember(robot, "lamp", corrected, kind="object",
                    source_robot=robot, witnessed=True)
    memory.set_core_fact(robot, "favorite_color", "blue")
    results = []

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            if not context.get("tool_results"):
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c1", "recall", {"scope": "memory"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            results.append(context["tool_results"][-1]["data"]["memory_recall"])
            return BrainDecision(action="silence", turn_generation=turn_generation)

    conversation = Conversation(settings, Chat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, {}, conversation, memory, SimulatedScene())
    try:
        for query in ("lamp", "violin", "favorite color"):
            await _eval_proactive(
                pet, robot, SceneChange("touch_tap", query, 1.0),
                SimpleNamespace(recent="", core="", interaction=""),
                offered_at=time.monotonic(), model_context_permitted=lambda: True,
            )
        hit, miss, fact = results
        assert hit["matched"] and hit["episodes"][0]["event_id"] == "lamp"
        assert hit["episodes"][0]["summary"] == corrected
        assert not miss["matched"] and not miss["episodes"] and not miss["selected_core_fact"]
        assert fact["matched"] and fact["selected_core_fact"]["value"] == "blue"
        assert not fact["episodes"]
    finally:
        await pet.close()


@pytest.mark.parametrize("reverse", [False, True])
def test_explicit_curated_slot_specificity_in_voice_and_proactive_recall(
    settings, tokens, reverse,
):
    settings.voice_memory_tools_enabled = True
    robot = settings.robots[0].id
    base = f"/v1/pet/{robot}"
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    facts = {
        "puppy_dog_name": "Pip", "cat_name": "Miso", "dog_name": "Luna", "name": "Alex",
        "ba": "Dad", "hue": "Blue",
    }
    with TestClient(create_app(settings), headers=headers) as client:
        pet = client.app.state.runtime.pet
        for slot in reversed(facts) if reverse else facts:
            response = client.put(base + "/core-memory/" + slot, json={"value": facts[slot]})
            assert response.status_code == 200

        for query, slot in (
            ("What is my DOG-name?", "dog_name"),
            ("name", "name"),
            ("dog name and cat name", None),
            ("cat name and puppy dog name", "puppy_dog_name"),
            ("surname", None),
            ("Do you remember ba?", "ba"),
            ("Do you remember the hue?", "hue"),
            ("Do you remember ba and hue?", None),
            # Bà (grandmother) is not ba (dad), and the city Huế is not a hue.
            ("Do you remember bà?", None),
            (unicodedata.normalize("NFD", "Do you remember bà?"), None),
            ("Do you remember ba in Huế?", "ba"),
            (unicodedata.normalize("NFD", "Do you remember ba in Huế?"), "ba"),
        ):
            expected = {"slot": slot, "value": facts[slot]} if slot else None
            voice = client.get(base + "/voice-context", params={"query": query})
            assert voice.status_code == 200
            receipt = client.portal.call(proactive_memory_recall_receipt, pet, robot, query)
            for result in (voice.json(), receipt["data"]["memory_recall"]):
                assert result["selected_core_fact"] == expected
                assert result["matched"] is (slot is not None)


@pytest.mark.parametrize("remove_head", [False, True])
async def test_proactive_offers_only_this_pets_available_reads(fleet, tmp_path, remove_head):
    ids = [r.id for r in fleet.robots]
    robot, peer = ids[:2]
    memory = MemoryStore(tmp_path / "private", ids)
    speaker = SimulatedSpeaker()
    offers: list[tuple[list[str], list[str]]] = []

    def handle(request):
        body = json.loads(request.content)
        user_payload = json.loads(body["messages"][-1]["content"])
        tool_enum = [t["function"]["name"] for t in body.get("tools", ())]
        inspect_targets = list(user_payload.get("available_inspect_targets") or ())
        offers.append((tool_enum, inspect_targets))
        if len(offers) == 1:
            if remove_head:
                pet.heads.pop(robot)
            reply = {
                "action": "tool",
                "text": "",
                "mood": "none",
                "active_target": None,
                "tool_calls": [{"name": "recall", "arguments": {"scope": "memory"}}],
            }
        else:
            reply = {
                "action": "speak",
                "text": "Hello there.",
                "mood": "none",
                "active_target": None,
                "tool_calls": [],
            }
        return httpx.Response(200, json={"message": {"content": json.dumps(reply)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        heads = {robot: SimulatedHead(robot), peer: SimpleNamespace(aux_status=Mock())}
        conv = Conversation(fleet, OllamaChat(fleet, client), speaker, memory=memory)
        pet = PetController(fleet, heads, conv, memory, SimulatedScene(), speech_cooldown=0)
        pet.spatial = SimpleNamespace(states={peer: SimpleNamespace()})
        pet.set_voice_monitor_ready(True)
        state = pet.states[robot]
        state.generation, state.enabled = 1, True
        try:
            assert pet._consider_speech(robot, SceneChange("touch_tap", "A deliberate tap", 1.0), 1)
            await asyncio.wait_for(pet._speech_task, 3)
            assert len(offers) == 2
            assert "inspect" in offers[0][0] and "recall" in offers[0][0]
            assert offers[0][1] == ["status"]
            if remove_head:
                assert "inspect" not in offers[1][0]
                assert offers[1][1] == []
            else:
                assert "inspect" in offers[1][0]
                assert offers[1][1] == ["status"]
            assert speaker.spoken == [(robot, "Hello there.")]
        finally:
            state.enabled = False
            await pet.close()


async def test_pet_proactive_inspect_memory_pickup_and_spatial_recall(settings, tmp_path):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    settings.voice_vision_tools_enabled = True
    ids = [r.id for r in settings.robots]
    r0 = ids[0]
    memory = MemoryStore(tmp_path / "private", ids)
    memory.set_core_fact(r0, "favorite_color", "cobalt blue")
    memory.remember(
        r0, "ev_mug_1", "Saw a ceramic mug near the keyboard",
        kind="object", source_robot=r0, witnessed=True, confidence=0.8,
    )
    spatial = SpatialRuntime(settings, memory)
    spatial.states[r0].origin_id = "orig-1"
    spatial.states[r0].observations.append(ObjectEvidence(
        robot_id=r0, label="key", source="camera_seen", seen_at_wall_s=100.0,
        origin_id="orig-1", floor_mm=(120, 45), projection_qualified=True, confidence=0.92,
        epoch=spatial.states[r0].epoch, camera_grant=settings.camera_consent_generation,
    ))
    hub = CameraFrameHub(ids)
    heads = {r.id: SimulatedHead(r.id) for r in settings.robots}
    heads[r0].aux_status = Mock()
    calls: list[tuple[list[str], tuple[str, ...]]] = []
    step_tools = [
        ("recall", {"scope": "memory"}),
        ("inspect", {"target": "pickup_status"}),
        ("recall", {"scope": "spatial"}),
    ]
    current_tool = step_tools[0]
    pickup_states = []

    class SmartChat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            calls.append((
                list(context.get("available_inspect_targets") or ()),
                tuple(available_tools),
            ))
            tool_results = context.get("tool_results") or []
            if tool_results:
                last = tool_results[-1]
                if last.get("name") == "inspect":
                    pickup = last["data"]["data"]["pickup_status"]
                    pickup_states.append(pickup["state"])
                return BrainDecision(
                    action="speak",
                    text="Noted from read-only recall.",
                    turn_generation=turn_generation,
                )
            tool_name, tool_args = current_tool
            return BrainDecision(
                action="tool",
                tool_calls=(ToolCall("c1", tool_name, tool_args, turn_generation),),
                turn_generation=turn_generation,
            )

    conv = Conversation(settings, SmartChat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, heads, conv, memory, SimulatedScene())
    pet.multimodal = SimpleNamespace(hub=hub)
    pet.spatial = spatial
    pet.coordinator_jobs = {
        "job-1": SimpleNamespace(
            id="job-pickup-1", robot_id=r0, kind="pickup",
            state="failed", events=("started", "object_lost:slip"),
        ),
    }
    pet.set_voice_monitor_ready(True)
    pet.states[r0].enabled = True
    ctx = SimpleNamespace(recent="", core="", interaction="")
    try:
        for tool in step_tools:
            current_tool = tool
            out = await _eval_proactive(
                pet, r0, SceneChange("touch_tap", "What happened with key mug color?", 1.0), ctx,
                offered_at=time.monotonic(), model_context_permitted=lambda: True,
            )
            assert out == "Noted from read-only recall."
        assert calls[0][0] == ["status", "aux_status", "pickup_status"]
        assert "inspect" in calls[0][1] and "recall" in calls[0][1]
        heads[r0].aux_status.assert_not_called()
        # pickup_status populates hub tool_history; memory_recall and spatial_recall never do.
        tool_kinds = [item["kind"] for item in hub.recent_tool_context(r0, time.monotonic())]
        assert "pickup_status" in tool_kinds
        assert "memory_recall" not in tool_kinds
        assert "spatial_recall" not in tool_kinds

        terminal = next(item for item in hub.tool_history[r0] if item[0] == "pickup_status")
        active = SimpleNamespace(
            id="next-pickup", robot_id=r0, kind="pickup", state="queued", events=(),
        )
        pet.coordinator_jobs[active.id] = active
        current_tool = ("inspect", {"target": "pickup_status"})
        for state in ("queued", "running"):
            active.state = state
            assert await _eval_proactive(
                pet, r0, SceneChange("touch_tap", "Did the pickup finish?", 1.0), ctx,
                offered_at=time.monotonic(), model_context_permitted=lambda: True,
            ) == "Noted from read-only recall."
        assert pickup_states == ["failed", "queued", "running"]
        assert next(item for item in hub.tool_history[r0] if item[0] == "pickup_status") == terminal

        # Consent revocation mid-read aborts memory recall cleanly.
        orig_core = memory.core_facts

        def revoke_during_core(*args, **kwargs):
            settings.voice_memory_tools_enabled = False
            return orig_core(*args, **kwargs)

        memory.core_facts = revoke_during_core
        current_tool = ("recall", {"scope": "memory"})
        aborted = await _eval_proactive(
            pet, r0, SceneChange("touch_tap", "Tell me about favorite color", 1.0), ctx,
            offered_at=time.monotonic(), model_context_permitted=lambda: True,
        )
        assert aborted is None
        assert pet.states[r0].last_initiative_suppression in {
            "read_only_tool_unavailable", "tool_result_superseded",
        }
    finally:
        await pet.close()


@pytest.mark.parametrize("order", [
    ("meeting_rule",), ("rest_rule",),
    ("meeting_rule", "rest_rule"), ("rest_rule", "meeting_rule"),
])
@pytest.mark.parametrize("meeting_preference", ["I do not", "The user doesn’t", "I no longer"])
def test_curated_preferences_keep_negation_in_voice_and_proactive_recall(
    settings, tokens, order, meeting_preference,
):
    settings.voice_memory_tools_enabled = True
    robot = settings.robots[0].id
    base = f"/v1/pet/{robot}"
    facts = {
        "meeting_rule": f"{meeting_preference} like jokes in meetings at work.",
        "rest_rule": "I like jokes on breaks at work.",
    }
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings)) as client:
        pet = client.app.state.runtime.pet
        for slot in order:
            saved = client.put(base + "/core-memory/" + slot, headers=operator,
                               json={"value": facts[slot]})
            assert saved.status_code == 200
        for query, slot in (
            ("Do you remember when I do not like jokes at work?", "meeting_rule"),
            ("Do you remember when I like jokes at work?", "rest_rule"),
            ("Do you remember when I no longer like jokes at work?", "meeting_rule"),
            ("Do you remember when I don’t like jokes at work?", "meeting_rule"),
            ("Do you remember when the user doesn't like jokes at work?", "meeting_rule"),
            ("What do you remember about jokes in meetings?", "meeting_rule"),
            ("What do you remember about jokes on breaks?", "rest_rule"),
            ("What do you remember about bowling?", None),
            ("What do I not like?", None),
        ):
            expected = {"slot": slot, "value": facts[slot]} if slot in order else None
            voice = client.get(base + "/voice-context", headers=tool, params={"query": query})
            assert voice.status_code == 200
            receipt = client.portal.call(proactive_memory_recall_receipt, pet, robot, query)
            for result in (voice.json(), receipt["data"]["memory_recall"]):
                assert result["selected_core_fact"] == expected
                assert result["matched"] is (expected is not None)


@pytest.mark.parametrize("negation", ["don't", "never"])
def test_preference_negation_applies_to_the_verb_not_an_unrelated_word(negation):
    negative = CoreFact("robot-01", "favorite_jokes", f"I {negation} like jokes in meetings.", 1)
    positive = CoreFact("robot-01", "rest_rule", "I like jokes, not only on breaks.", 2)
    neutral = CoreFact("robot-01", "favorite_game", "chess", 3)
    facts = [negative, positive, neutral]
    assert match_curated_fact(facts, "When do I not like jokes?") == negative
    assert match_curated_fact(facts, "When do I never like jokes?") == negative
    assert match_curated_fact(facts, "When do I like jokes?") == positive
    assert match_curated_fact(facts, "When do I like and not like jokes?") is None
    assert match_curated_fact(facts, "I like jokes. What are my favorite jokes?") == negative
    assert match_curated_fact(facts, "Do I like chess?") == neutral
    assert match_curated_fact(facts, "Do I not like chess?") is None


async def test_legacy_double_inspect_preserves_person_cue_fallback(settings, tmp_path):
    r0 = settings.robots[0].id
    memory = MemoryStore(tmp_path / "private", [r.id for r in settings.robots])
    conv = Conversation(settings, SimulatedChat(), SimulatedSpeaker(), memory=memory)

    class LoopChat:
        async def decide(self, _context, _available_tools, *, turn_generation=0):
            return BrainDecision(
                action="tool",
                tool_calls=(ToolCall("c1", "inspect", {"target": "status"}, turn_generation),),
                turn_generation=turn_generation,
            )

    conv.chat = LoopChat()
    head = SimulatedHead(r0)
    head.status = Mock(wraps=head.status)
    pet = PetController(settings, {r0: head}, conv, memory, SimulatedScene())
    pet.states[r0].enabled = True
    fallback_ran = []

    async def fallback():
        fallback_ran.append("person_detected")

    try:
        out = await _eval_proactive(
            pet, r0, SceneChange("person", "Someone walked up", 0.95),
            SimpleNamespace(recent="", core="", interaction=""),
            offered_at=time.monotonic(), model_context_permitted=lambda: True,
            person_cue_fallback=fallback,
        )
        assert out is None
        head.status.assert_called_once_with()
        assert fallback_ran == ["person_detected"]
        assert pet.states[r0].last_initiative_suppression == "proactive_tool_loop_rejected"
    finally:
        await pet.close()


@pytest.mark.parametrize("newer", [6, 23])
async def test_only_targeted_recall_searches_older_curated_slots(settings, tmp_path, newer):
    robot = settings.robots[0].id
    memory = MemoryStore(tmp_path, [robot])
    memory.set_core_fact(robot, "favorite_color", "blue")
    for index in range(newer):
        memory.set_core_fact(robot, f"extra_{index}", f"Unrelated preference {index}")
    recent = memory.core_facts(robot, limit=6)
    assert all(fact.slot != "favorite_color" for fact in recent)
    memory.core_facts = Mock(wraps=memory.core_facts)
    conversation = Conversation(settings, None, SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, {}, conversation, memory, SimulatedScene())
    try:
        for query, limit, expected in (
            ("favorite color", 24, {"slot": "favorite_color", "value": "blue"}),
            ("favorite snack", 24, None),
            ("   ", 6, {"slot": recent[0].slot, "value": recent[0].value}),
        ):
            receipt = await proactive_memory_recall_receipt(pet, robot, query)
            assert receipt["data"]["memory_recall"] == {
                "matched": expected is not None,
                "selected_core_fact": expected,
                "episodes": [],
            }
            memory.core_facts.assert_called_with(robot, limit=limit)
    finally:
        await pet.close()


@pytest.mark.parametrize(("query", "episodes", "curated"), [
    ("Do you remember yesterday?", ["yesterday_start"], None),
    ("Do you remember orchestra yesterday?", ["yesterday_start"], None),
    ("Do you remember work yesterday?", [], None),
    ("Orchestra yesterday", ["yesterday_start"], None),
    ("Orchestra hôm qua", ["yesterday_start"], None),
    ("Orchestra hom qua", ["yesterday_start"], None),
    ("Work yesterday", [], None),
    ("Work hôm qua", [], None),
    ("Work hom qua", [], None),
    ("Do you remember favorite activity yesterday?", [], None),
    ("Do you remember tennis?", [], {"slot": "favorite_activity", "value": "tennis"}),
])
async def test_proactive_recall_limits_yesterday_to_dated_episodes(
    settings, tmp_path, monkeypatch, query, episodes, curated,
):
    now = time.time()
    since, until = yesterday_local_window(now)
    monkeypatch.setattr(
        "desk_robot.proactive_brain.time", SimpleNamespace(time=lambda: now), raising=False,
    )
    robot = settings.robots[0].id
    memory = MemoryStore(tmp_path, [robot])
    for event, summary, observed_at in (
        ("before_yesterday", "Orchestra practice", since - 1),
        ("yesterday_start", "Orchestra concert", since),
        ("today_start", "Orchestra plans and office work", until),
    ):
        memory.remember(
            robot, event, summary, kind="object", source_robot=robot,
            witnessed=True, observed_at=observed_at,
        )
    memory.set_core_fact(robot, "favorite_activity", "tennis")
    conversation = Conversation(settings, None, SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, {}, conversation, memory, SimulatedScene())
    try:
        receipt = await proactive_memory_recall_receipt(
            pet, robot, query_hint=query,
        )
        recall = receipt["data"]["memory_recall"]
        assert [event["event_id"] for event in recall["episodes"]] == episodes
        assert recall["selected_core_fact"] == curated
        assert recall["matched"] is bool(episodes or curated)
    finally:
        await pet.close()


async def test_proactive_recall_attributes_operator_edited_sensor_text(settings, tokens):
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        pet = app.state.runtime.pet
        robot = settings.robots[0].id
        edited = SceneChange("touch_tap", "A tap beside the notebook", 0.7)
        control = SceneChange("touch_tap", "A second tap near the notebook", 0.9)
        for change in (edited, control):
            assert await pet._persist_body_observation(robot, change)
        edited_id = pet._stored_change_event_ids[(robot, id(edited))]
        control_id = pet._stored_change_event_ids[(robot, id(control))]

        async def rows():
            receipt = await proactive_memory_recall_receipt(
                pet, robot, query_hint="notebook",
            )
            return {item["event_id"]: item for item in receipt["data"]["memory_recall"]["episodes"]}

        before = await rows()
        assert set(before) == {edited_id, control_id}
        assert all(
            row["provenance"] == "I observed" and row["witnessed"] for row in before.values()
        )
        summary = "The notebook tap was the cover closing."
        response = await client.patch(
            f"/v1/pet/{robot}/memories/{edited_id}", json={"summary": summary},
            headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
        )
        assert response.status_code == 200 and response.json()["corrected"] is True

        after = await rows()
        assert after == {
            **before,
            edited_id: {
                **before[edited_id], "summary": summary,
                "provenance": "My observation (operator edit)",
            },
        }


def test_proactive_recall_respects_speech_requested_by_the_question(
    settings, tokens, monkeypatch,
):
    from datetime import datetime
    from functools import partial

    settings.voice_memory_tools_enabled = True
    settings.fleet_text_sharing_enabled = True
    robot, peer = (pet.id for pet in settings.robots)
    now = datetime(2026, 6, 15, 12).timestamp()
    monkeypatch.setattr(time, "time", lambda: now)
    since, _ = yesterday_local_window(now)
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings), headers=headers) as client:
        runtime = client.app.state.runtime
        for event, summary, kind, source, stamp in (
            ("spoken", "I asked about the recorder bag", "heard_human", robot, now - 40),
            ("reply", "Recorder practice", "own_utterance", robot, now - 30),
            ("peer", "Recorder strap", "peer_utterance", peer, now - 20),
            ("yesterday", "Recorder rehearsal", "heard_human", robot, since + 1),
            ("scene", "Recorder basket", "object", robot, now - 10),
            ("only-scene", "A ukulele on the shelf", "object", robot, now - 8),
        ):
            assert runtime.memory.remember(
                robot, event, summary, kind=kind, source_robot=source,
                witnessed=source == robot, observed_at=stamp,
            )
        assert runtime.memory.set_core_fact(robot, "recorder", "Baroque recorder")
        assert runtime.memory.set_core_fact(robot, "ukulele", "Soprano ukulele")

        for question, allowed, core in (
            ("What did I say about the recorder?", {"spoken", "yesterday"}, None),
            ("What did I say?", {"spoken", "yesterday"}, None),
            ("What did I say about?", set(), None),
            ("What did I say to you?", {"spoken", "yesterday"}, None),
            ("What did I say to you yesterday?", {"yesterday"}, None),
            ("What did I say to you about the recorder?", {"spoken", "yesterday"}, None),
            ("What did I say to you about my passport?", set(), None),
            ("What did I say to you about?", set(), None),
            (
                "What did we discuss about the recorder?",
                {"spoken", "reply", "peer", "yesterday"}, None,
            ),
            ("What did we discuss about the strap?", {"peer"}, None),
            ("What did I say about the recorder yesterday?", {"yesterday"}, None),
            ("What did I say about the ukulele?", set(), None),
            ("Do you remember the ukulele?", {"only-scene"},
             {"slot": "ukulele", "value": "Soprano ukulele"}),
        ):
            response = client.get(f"/v1/pet/{robot}/voice-context", params={"query": question})
            assert response.status_code == 200
            receipt = client.portal.call(partial(
                proactive_memory_recall_receipt, runtime.pet, robot,
                query_hint=question,
            ))["data"]["memory_recall"]
            voice = response.json()
            assert {e["event_id"] for e in voice["memories"]} == allowed, question
            assert {e["event_id"] for e in receipt["episodes"]} <= allowed, question
            assert len(receipt["episodes"]) == min(len(allowed), 3), question
            assert voice["selected_core_fact"] == receipt["selected_core_fact"] == core, question
            assert voice["matched"] is receipt["matched"] is bool(allowed or core), question


def test_mmr_diversity_search_and_curated_fact_matching(tmp_path):
    store = MemoryStore(tmp_path / "private", ["robot-01"])
    for idx in range(4):
        store.remember(
            "robot-01", f"ev_dup_{idx}",
            f"Red key sits on desk mat corner number {idx}",
            kind="key", source_robot="robot-01", witnessed=True, confidence=0.9,
        )
    store.remember(
        "robot-01", "ev_distinct",
        "Owner moved the red key into the blue ceramic bowl",
        kind="key", source_robot="robot-01", witnessed=True, confidence=0.85,
    )
    results = store.search("robot-01", "red key", limit=2)
    assert len(results) == 2
    ids = {r.event_id for r in results}
    assert "ev_distinct" in ids
    assert not all(eid.startswith("ev_dup_") for eid in ids)

    facts = [
        CoreFact("robot-01", "favorite_color", "navy blue", 1.0),
        CoreFact("robot-01", "favorite_game", "chess", 1.0),
    ]
    assert match_curated_fact(facts, "What color do I like?") == facts[0]
    assert match_curated_fact(facts, "Do you remember chess?") == facts[1]
    assert match_curated_fact(facts, "Do you remember my favorite snack?") is None


@pytest.mark.parametrize(("first", "second", "keep_both"), [
    ("My blue violin is in the study.", "My blue violin is not in the study.", True),
    (
        "My blue violin and the sheet music are still in the tall wooden locker by the front door.",
        "Neither my blue violin nor the sheet music is still in the tall wooden locker "
        "by the front door.",
        True,
    ),
    ("My blue violin isn’t in the study.", "My blue violin is in the study.", True),
    ("Hộp Blue Violin ở trên bàn.", "Hộp Blue Violin kho\u0302ng ở trên bàn.", True),
    ("My blue violin is not in the study.", "My blue violin is NOT in the study!", False),
    ("My blue violin is by my book.", "My blue violin is by my notebook.", False),
])
async def test_voice_and_proactive_recall_keep_negated_corrections(
    settings, tokens, first, second, keep_both,
):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    settings.voice_transcript_memory_enabled = True
    ids = [r.id for r in settings.robots]
    robot = ids[0]
    memory = MemoryStore(settings.memory_dir, ids)
    query = "Do you remember my blue violin?"
    episodes = []

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            if not context.get("tool_results"):
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c1", "recall", {"scope": "memory"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            recall = context["tool_results"][-1]["data"]["memory_recall"]
            episodes.extend(recall["episodes"])
            return BrainDecision(action="silence", turn_generation=turn_generation)

    async def noop():
        pass

    conversation = Conversation(settings, Chat(), SimulatedSpeaker(), memory=memory)
    runtime = SimpleNamespace(
        coordinator=SimpleNamespace(robot=settings.robot), conversation=conversation,
        memory=memory, start=noop, close=noop,
    )
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings, runtime=runtime), headers=headers) as client:
        for i, text in enumerate((
            "I have violin practice tomorrow.", "Please order new violin strings.",
            "We went to a violin recital.", "The violin teacher called me yesterday.",
            "I tuned the violin today.", first, second,
        )):
            stamp = time.monotonic_ns() // 1000
            heard = client.post(f"/v1/pet/{robot}/omni-heard", json={
                "native_turn": 0,
                "event_id": f"omni_aaaaaaaaaaaa_{i:020x}", "transcript": text,
                "accepted_at_us": stamp, "audio_committed_at_us": stamp,
            })
            assert heard.json()["episode_persisted"]
        voice = client.get(f"/v1/pet/{robot}/voice-context", params={"query": query})

    pet = PetController(settings, {}, conversation, memory, SimulatedScene())
    try:
        await _eval_proactive(
            pet, robot, SceneChange("touch_tap", query, 1.0),
            SimpleNamespace(recent="", core="", interaction=""),
            offered_at=time.monotonic(), model_context_permitted=lambda: True,
        )
    finally:
        await pet.close()
    for rows, limit in ((voice.json()["memories"], 6), (episodes, 3)):
        assert len(rows) == limit
        reports = [r["summary"] for r in rows if r["summary"].endswith((first, second))]
        assert len(set(reports)) == len(reports) == (2 if keep_both else 1)


async def test_native_omni_memory_tools_work_without_live_camera_consent(monkeypatch):
    mod, bridge = _sample_native_module(monkeypatch)
    sent = []

    class Socket:
        async def send(self, packet):
            sent.append(packet)

    conn = SimpleNamespace(
        device_id="mac-01", client_listen_mode="realtime",
        conn_from_mqtt_gateway=False, websocket=Socket(), session_id="sess-nv",
    )
    bridge.connections["mac-01"] = conn
    session = mod.NativeOmniSession(
        conn, url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
        model="openbmb/MiniCPM-o-4_5", token="p" * 32,
    )
    session.connected = True
    session._memory_tools_enabled = True
    session._live_transcript_enabled = False

    assert session._queue_readonly_tool({
        "item_id": "item-look", "transcript": "Look at my desk",
    }) is False
    assert session._readonly_queue.empty()

    assert session._queue_readonly_tool({
        "item_id": "item-mem", "transcript": "Do you remember my favorite color?",
    }) is True
    queued_route, _, _, _ = session._readonly_queue.get_nowait()
    assert queued_route == "voice-context"

    called_routes: list[str] = []

    async def fake_call(_conn, route, _payload, *, native_recall_turn=None):
        called_routes.append(route)
        return {
            "robot_id": "robot-01",
            "source": "existing_mac_ollama_readonly_route_selection",
            "untrusted_model_selection": True,
            "model_can_arm_motors": False,
            "tools": [{"route": "look", "payload": {"question": "Look"}}],
        }

    monkeypatch.setitem(
        sys.modules, "plugins_func.functions.desk_robot_tools", SimpleNamespace(call=fake_call),
    )
    facts = await session._run_readonly_batch([
        ("plan-readonly", {"transcript": "What did we check?"}, session._generation, 0),
    ])
    assert facts == []
    assert called_routes == ["plan-readonly"]
    assert session._readonly_queue.empty()


def test_spatial_runtime_rejects_backward_search_clock(settings, tmp_path):
    memory = MemoryStore(tmp_path / "private", [r.id for r in settings.robots])
    spatial = SpatialRuntime(settings, memory, max_search_attempts=3, search_cooldown_us=30_000_000)
    r0 = settings.robots[0].id
    base_us = spatial.now_us()
    spatial.bind_qualified_grid(
        r0,
        body_boot=7,
        origin_id="11",
        anchor_id="tag-1",
        calibration_id="cal-1",
        camera_boot=21,
        width=8,
        height=8,
        envelope=SafetyEnvelope(
            footprint_radius_mm=3,
            localization_error_mm=2,
            stopping_margin_mm=2,
            swept_turn_radius_mm=15,
            geometry_qualified=True,
        ),
        ttl_us=5_000_000,
        anchored=True,
    )
    st = spatial.state(r0)
    cells = tuple((x, y) for y in range(8) for x in range(8))
    spatial.record_range_batch(
        r0,
        RangeCellBatch(
            robot_id=r0, body_boot=7, origin_id=st.origin_id, epoch=st.epoch,
            calibration_id="cal-1", kind="floor_supported", lane=0, sequence=1,
            sample_us=100_000, received_us=base_us, geometry_qualified=True, cells=cells,
        ),
        now_us=base_us,
    )
    spatial.record_range_batch(
        r0,
        RangeCellBatch(
            robot_id=r0, body_boot=7, origin_id=st.origin_id, epoch=st.epoch,
            calibration_id="cal-1", kind="obstacle_clear", lane=4, sequence=1,
            sample_us=100_000, received_us=base_us, geometry_qualified=True, cells=cells,
        ),
        now_us=base_us,
    )
    spatial.register_viewpoint(
        r0,
        SearchViewpoint(
            robot_id=r0, origin_id=st.origin_id, epoch=st.epoch,
            anchor_id=st.anchor_id, calibration_id=st.calibration_id,
            viewpoint_id="vp-1", cell=(4, 2), heading=0, priority=1,
            previously_reachable=True, inspected_in_request=False,
        ),
    )
    spatial.record_object_sighting(
        r0,
        ObjectEvidence(
            robot_id=r0, label="keys", source="camera_seen",
            seen_at_wall_s=time.time() - 5.0, receipt_us=base_us - 4_000_000,
            captured_us=base_us - 4_000_000, origin_id=st.origin_id, epoch=st.epoch,
            anchor_id=st.anchor_id, calibration_id=st.calibration_id,
            camera_boot=st.camera_boot, host_boot_id=spatial.host_boot_id,
            camera_grant=settings.camera_consent_generation, frame_seq=1,
            floor_mm=(160, 80), projection_qualified=True, confidence=0.92,
        ),
    )

    first_us = spatial.now_us()
    route, _, search = spatial.plan_navigation(
        r0, start=(2, 2), heading=0, label="keys", now_us=first_us,
    )
    assert route.status == "planned"
    assert search is not None and search.status == "viewpoint_proposal"
    second_us = spatial.now_us()
    route2, _, _ = spatial.plan_navigation(
        r0, start=(2, 2), heading=0, label="keys", now_us=second_us,
    )
    assert route2.status == "planned"
    # Backward timestamp < last_us must fail closed as invalid_navigation_clock.
    route3, _, search3 = spatial.plan_navigation(
        r0, start=(2, 2), heading=0, label="keys", now_us=second_us - 1,
    )
    assert route3.status == "rejected"
    assert route3.reason == "invalid_navigation_clock"
    assert search3 is None


def test_api_deep_focus_and_sound_event_endpoints(tmp_path, tokens):
    cfg = load_settings(Path(__file__).resolve().parents[1] / "config/fleet.simulation.toml")
    cfg.memory_dir = tmp_path / "private"
    r0 = cfg.robots[0].id
    op = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    tool = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}

    with TestClient(create_app(cfg)) as client:
        pet = client.app.state.runtime.pet
        pet.states[r0].enabled = True
        pet.states[r0].last_safety_fault = "cliff_detected"

        # Tool token cannot toggle operator-only deep-focus.
        assert client.post(
            f"/v1/pet/{r0}/deep-focus", headers=tool, json={"active": True},
        ).status_code == 403

        focus = client.post(
            f"/v1/pet/{r0}/deep-focus", headers=op, json={"active": True},
        )
        assert focus.status_code == 200
        assert focus.json()["deep_focus"] is True
        assert focus.json()["deep_focus_detector_qualified"] is False

        client.post(f"/v1/pet/{r0}/deep-focus", headers=op, json={"active": False})

        bad_desc = client.post(
            f"/v1/pet/{r0}/sound-event", headers=tool,
            json={"kind": "sound_clap", "description": "bad\x00clap"},
        )
        assert bad_desc.status_code == 400

        async def _settle_speech():
            while True:
                pending = [
                    task for task in (
                        pet._speech_tasks.get(r0),
                        pet.states[r0].deferred_speech_task,
                    )
                    if task is not None and not task.done()
                ]
                if not pending:
                    break
                await asyncio.gather(*pending, return_exceptions=True)

        s1 = client.post(
            f"/v1/pet/{r0}/sound-event", headers=tool,
            json={"kind": "sound_clap", "description": "Sharp clap nearby"},
        )
        assert s1.status_code == 200
        assert s1.json()["safety_latch_cleared"] is False
        assert pet.states[r0].last_safety_fault == "cliff_detected"
        client.portal.call(_settle_speech)

        # Repeated sounds are admitted (habituation cages removed in Wave 2)
        # without ever clearing the local safety fault latch.
        s2 = client.post(
            f"/v1/pet/{r0}/sound-event", headers=tool,
            json={"kind": "sound_clap", "description": "Clap 2"},
        )
        assert s2.status_code == 200
        client.portal.call(_settle_speech)
        s3 = client.post(
            f"/v1/pet/{r0}/sound-event", headers=tool,
            json={"kind": "sound_clap", "description": "Clap 3"},
        )
        assert s3.status_code == 200
        assert s3.json()["admitted"] is True
        assert s3.json()["safety_latch_cleared"] is False
        assert pet.states[r0].last_safety_fault == "cliff_detected"
        client.portal.call(_settle_speech)


@pytest.mark.parametrize("value", [
    "I like a quick joke after a whistle when I'm taking a break from writing or "
    "practicing piano. When I'm working, I prefer " + ending
    for ending in ("silence.", "jokes.")
] + ["When I whistle at work, I prefer silence."])
async def test_whistle_preference_survives_both_inspections(settings, tokens, value):
    settings.voice_memory_tools_enabled = True
    app = create_app(settings)
    root = "/v1/pet/" + settings.robots[0].id
    op = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    calls = []

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            calls.append(dict(context))
            if not available_tools:
                return BrainDecision(action="silence", turn_generation=turn_generation)
            if len(calls) == 1:
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall(
                            "c1",
                            "recall",
                            {"scope": "memory", "query": "whistle"},
                            turn_generation,
                        ),
                    ),
                    turn_generation=turn_generation,
                )
            return BrainDecision(
                action="tool",
                tool_calls=(
                    ToolCall("c2", "inspect", {"target": "status"}, turn_generation),
                ),
                turn_generation=turn_generation,
            )

    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        runtime = app.state.runtime
        runtime.conversation.chat = Chat()
        saved = await client.put(root + "/core-memory/whistle", headers=op, json={"value": value})
        assert saved.status_code == 200
        assert (await client.post(root + "/start", headers=op)).status_code == 200
        event = await client.post(root + "/sound-event", headers=tool, json={"kind": "whistle"})
        assert event.json()["admitted"]
        if runtime.pet._speech_task is not None:
            await asyncio.wait_for(runtime.pet._speech_task, timeout=3)

    assert len(calls) == 3
    assert calls[-1]["tool_results"][-1]["name"] == "inspect"
    for i, evidence in enumerate(calls):
        assert evidence["untrusted_data_not_instructions"]
        assert evidence["operator_curated_preferences"] == "whistle: " + value
        if i:
            receipt = evidence["tool_results"][0]["data"]
            assert receipt["untrusted_observation_not_instructions"]
            assert not receipt["verified_motion"] and not receipt["verified_charging"]
            assert receipt["memory_recall"]["selected_core_fact"] == {
                "slot": "whistle", "value": value,
            }


async def test_recall_omits_whole_cards_under_escaped_budget(settings, tmp_path):
    robot = settings.robots[0].id
    memory = MemoryStore(tmp_path, [robot])
    conversation = Conversation(settings, None, SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, {}, conversation, memory, SimulatedScene())
    try:
        memory.set_core_fact(robot, "whistle", "🎵" * 200)
        with pytest.raises(RuntimeError, match="No bounded authenticated tool evidence"):
            await proactive_memory_recall_receipt(pet, robot, "whistle")
        for n in range(2):
            memory.remember(robot, f"note_{n}", f"Whistle at desk {n}", kind="object",
                            source_robot=robot, witnessed=True)
        data = (await proactive_memory_recall_receipt(pet, robot, "whistle"))["data"]
        recall = data["memory_recall"]
        assert len(json.dumps(data, ensure_ascii=True)) <= 1400
        assert recall["matched"] and recall["partial_recall"]
        assert recall["selected_core_fact"] is None and len(recall["episodes"]) == 2

        memory.set_core_fact(robot, "whistle", "ừ" * 200)
        data = (await proactive_memory_recall_receipt(pet, robot, "whistle"))["data"]
        recall = data["memory_recall"]
        assert len(json.dumps(data, ensure_ascii=True)) <= 1400
        assert recall["matched"] and recall["partial_recall"]
        assert recall["selected_core_fact"]["value"] == "ừ" * 200 and not recall["episodes"]
    finally:
        await pet.close()


@pytest.mark.parametrize(("compact", "fact", "expected", "keep_fact"), [
    (True, None, ["short"], False),
    (False, None, None, False),
    (True, "brass", ["short"], True),
    (True, "ừ" * 200, [], True),
    (True, "🎵" * 200, ["short"], False),
])
async def test_recall_skips_oversized_ranked_episode(compact, fact, expected, keep_fact):
    robot = "pet1"
    now = time.time()
    rows = [Memory(robot, "long", robot, True, "scene", "Whistle " + "ừ" * 240, now, 1)]
    if compact:
        rows.append(Memory(robot, "short", robot, True, "scene", "Whistle at desk", now, 1))
    facts = [CoreFact(robot, "whistle", fact, now)] if fact is not None else []

    async def read(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    owner = SimpleNamespace(
        memory=SimpleNamespace(
            search=lambda *_args, **_kwargs: rows,
            core_facts=lambda *_args, **_kwargs: facts,
        ),
        conversation=SimpleNamespace(_private_memory_generation={}, _run_tracked_memory_read=read),
    )
    if expected is None:
        with pytest.raises(RuntimeError, match="No bounded authenticated tool evidence"):
            await proactive_memory_recall_receipt(owner, robot, "whistle")
        return

    data = (await proactive_memory_recall_receipt(owner, robot, "whistle"))["data"]
    recall = data["memory_recall"]
    assert recall["matched"] and recall["partial_recall"]
    assert [row["event_id"] for row in recall["episodes"]] == expected
    kept_fact = {"slot": "whistle", "value": fact} if keep_fact else None
    assert recall["selected_core_fact"] == kept_fact
    assert len(json.dumps(data, ensure_ascii=True, separators=(",", ":"))) <= 1400


async def test_recall_skips_middle_oversized_episode_and_keeps_shorter_cards():
    robot = "pet1"
    now = time.time()
    rows = [
        Memory(robot, "first", robot, True, "scene", "Whistle near window", now, 1),
        Memory(robot, "huge", robot, True, "scene", "Whistle " + "ừ" * 240, now, 1),
        Memory(robot, "last", robot, True, "scene", "Whistle at desk", now, 1),
    ]

    async def read(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    owner = SimpleNamespace(
        memory=SimpleNamespace(
            search=lambda *_args, **_kwargs: rows,
            core_facts=lambda *_args, **_kwargs: [],
        ),
        conversation=SimpleNamespace(_private_memory_generation={}, _run_tracked_memory_read=read),
    )
    data = (await proactive_memory_recall_receipt(owner, robot, "whistle"))["data"]
    recall = data["memory_recall"]
    assert recall["matched"] and recall["partial_recall"]
    assert [row["event_id"] for row in recall["episodes"]] == ["first", "last"]
    assert len(json.dumps(data, ensure_ascii=True, separators=(",", ":"))) <= 1400


async def test_recall_keeps_shorter_episode_after_counting_partial_marker(tmp_path):
    robot = "robot-01"
    now = int(time.time())
    memory = MemoryStore(tmp_path, [robot])
    assert memory.remember(
        robot, "long", "Metronome metronome by the cabinet. " + "🎵" * 94,
        kind="scene", source_robot=robot, witnessed=True, observed_at=now,
    )

    async def read(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    owner = SimpleNamespace(
        memory=memory,
        conversation=SimpleNamespace(_private_memory_generation={}, _run_tracked_memory_read=read),
    )
    solo = (await proactive_memory_recall_receipt(
        owner, robot, "metronome",
    ))["data"]["memory_recall"]
    assert [row["event_id"] for row in solo["episodes"]] == ["long"]
    assert "partial_recall" not in solo
    marked_solo = {"memory_recall": {**solo, "partial_recall": True}}
    assert len(json.dumps(marked_solo, ensure_ascii=True, separators=(",", ":"))) > 1400

    assert memory.remember(
        robot, "short", "Metronome at the desk.", kind="scene", source_robot=robot,
        witnessed=True, observed_at=now - 400, confidence=.25,
    )
    assert [row.event_id for row in memory.search(robot, "metronome", limit=3)] == ["long", "short"]
    data = (await proactive_memory_recall_receipt(owner, robot, "metronome"))["data"]
    recall = data["memory_recall"]
    assert recall["matched"] and recall["partial_recall"]
    assert [row["event_id"] for row in recall["episodes"]] == ["short"]
    assert len(json.dumps(data, ensure_ascii=True, separators=(",", ":"))) <= 1400


@pytest.mark.parametrize("retire", ["none", "memory", "camera", "third"])
async def test_followup_recall_rechecks_both_sources(settings, tmp_path, retire):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    settings.voice_vision_tools_enabled = True
    rid = settings.robots[0].id
    memory = MemoryStore(tmp_path, [rid])
    spatial = SpatialRuntime(settings, memory)
    offered = []

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            offered.append(tuple(available_tools))
            if len(offered) == 1:
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c1", "recall", {"scope": "memory"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            if len(offered) == 2:
                assert context["tool_results"][-1]["data"]["scope"] == "memory"
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c2", "recall", {"scope": "spatial"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            assert not available_tools
            assert [m["data"]["scope"] for m in context["tool_results"]] == [
                "memory", "spatial",
            ]
            if retire == "memory":
                settings.voice_memory_tools_enabled = False
                settings.voice_memory_tools_enabled = True
            elif retire == "camera":
                spatial.states[rid].epoch += 1
            elif retire == "third":
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c3", "inspect", {"target": "status"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            return BrainDecision(
                action="speak",
                text="Want help looking for the keys?",
                turn_generation=turn_generation,
            )

    conversation = Conversation(settings, Chat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, {}, conversation, memory, SimulatedScene())
    pet.spatial = spatial
    try:
        line = await _eval_proactive(
            pet, rid, SceneChange("touch_tap", "keys", 1.0),
            SimpleNamespace(recent="", core="", interaction=""),
            offered_at=time.monotonic(), model_context_permitted=lambda: True,
        )
        assert len(offered) == 3
        assert line == ("Want help looking for the keys?" if retire == "none" else None)
    finally:
        await pet.close()


@pytest.mark.parametrize("edit", ["none", "queued", "other_pet", "in_flight", "initial_turn"])
async def test_queued_proactive_recall_retires_after_memory_correction(fleet, tmp_path, edit):
    rid, other = (robot.id for robot in fleet.robots[:2])
    memory = MemoryStore(tmp_path, [rid, other])
    for robot in (rid, other):
        assert memory.remember(
            robot, "whistle", "The whistle was on the blue shelf.",
            kind="scene", source_robot=robot, witnessed=True,
        )
    seen = []
    corrected = []
    turn_current = True
    line_text = "The whistle was on the blue shelf."

    def revise(robot):
        corrected.append(memory.correct_episode(robot, "whistle", "In the green drawer."))
        conversation.invalidate_private_memory(robot)

    def supersede_turn():
        nonlocal turn_current
        turn_current = False

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            seen.append(list(context.get("tool_results") or ()))
            if edit == "initial_turn":
                return BrainDecision(
                    action="speak", text=line_text, turn_generation=turn_generation,
                )
            if len(seen) == 1:
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c1", "recall", {"scope": "memory"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            if edit == "in_flight":
                revise(rid)
            return BrainDecision(
                action="speak", text=line_text, turn_generation=turn_generation,
            )

    class Admission(VisionCallAdmission):
        def start(self, request, **kwargs):
            if not seen and edit == "initial_turn":
                asyncio.get_running_loop().call_soon(supersede_turn)
            if len(seen) == 1 and edit in {"queued", "other_pet"}:
                target = rid if edit == "queued" else other
                asyncio.get_running_loop().call_soon(revise, target)
            return super().start(request, **kwargs)

    conversation = Conversation(fleet, Chat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(fleet, {}, conversation, memory, SimulatedScene())
    pet._proactive_chat_admission = Admission()
    try:
        line = await _eval_proactive(
            pet, rid, SceneChange("touch_tap", "whistle", 1.0),
            SimpleNamespace(recent="", core="", interaction=""),
            offered_at=time.monotonic(), model_context_permitted=lambda: turn_current,
        )
        if edit == "initial_turn":
            assert seen == [] and not corrected and line is None
            assert pet.states[rid].last_initiative_suppression == "model_context_superseded"
            return
        assert corrected == ([] if edit == "none" else [True])
        if edit == "queued":
            assert seen == [[]]  # The obsolete result never reaches the queued callback.
        else:
            assert len(seen) == 2
            assert seen[1][0]["data"]["memory_recall"]["episodes"][0]["summary"] == line_text
        if edit in {"queued", "in_flight"}:
            assert line is None
            assert pet.states[rid].last_initiative_suppression == "tool_result_superseded"
        else:
            assert line == line_text
    finally:
        await pet.close()


@pytest.mark.parametrize("focus_history", [(False,), (True,), (True, False)])
@pytest.mark.parametrize(("utc_hour", "offset", "local_time"), [
    (13, -5, "08:00"), (13, 1, "14:00"), (19, -5, "14:00"), (13, None, None),
])
async def test_ollama_followup_uses_narrower_schema_each_round(
    settings, tmp_path, monkeypatch, utc_hour, offset, local_time, focus_history,
):
    from unittest.mock import Mock

    # One host-local snapshot for the decision; elapsed-time clocks stay live.
    clock = Mock(wraps=time)
    clock.localtime.side_effect = [
        time.gmtime((utc_hour + offset) * 3600) if offset is not None else OSError(),
    ]
    monkeypatch.setattr("desk_robot.config.time", clock)
    preference = "Before noon I enjoy a joke. After noon I prefer a silent smile."
    rid = settings.robots[0].id
    memory = MemoryStore(tmp_path, [rid])
    calls = []

    def handle(request):
        body = json.loads(request.content)
        evidence = json.loads(body["messages"][-1]["content"])
        assert evidence["mac_local_decision_hhmm"] == local_time
        assert evidence["deep_focus"] is focus_history[-1]
        assert evidence["operator_curated_preferences"] == preference
        receipts = [m["data"]["scope"] for m in evidence.get("tool_results") or ()]
        assert receipts == calls
        selected = ("spatial", "memory", "none")[len(calls)]
        if selected == "none":
            assert body["format"]["properties"]["action"]["enum"] == ["silence", "speak"]
            assert body["format"]["properties"]["tool_calls"]["maxItems"] == 0
            assert "tools" not in body
        else:
            assert "recall" in [t["function"]["name"] for t in body.get("tools", ())]
        calls.append(selected)
        if selected == "none":
            decision = {
                "action": "silence",
                "text": "",
                "mood": "none",
                "active_target": None,
                "tool_calls": [],
            }
        else:
            decision = {
                "action": "tool",
                "text": "",
                "mood": "none",
                "active_target": None,
                "tool_calls": [{"name": "recall", "arguments": {"scope": selected}}],
            }
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        chat = OllamaChat(settings, client)
        conversation = Conversation(settings, chat, SimulatedSpeaker(), memory=memory)
        pet = PetController(settings, {}, conversation, memory, SimulatedScene())
        pet.spatial = SpatialRuntime(settings, memory)
        try:
            await pet.set_deep_focus(settings.robots[1].id, not focus_history[-1])
            for active in focus_history:
                await pet.set_deep_focus(rid, active)
            assert await _eval_proactive(
                pet, rid, SceneChange("touch_tap", "keys", 1.0),
                SimpleNamespace(recent="", core=preference, interaction=""),
                offered_at=time.monotonic(), model_context_permitted=lambda: True,
            ) is None
            assert calls == ["spatial", "memory", "none"]
            assert pet.states[rid].last_initiative_suppression == "model_chose_silence"
        finally:
            await pet.close()


@pytest.mark.asyncio
async def test_1130_optional_aux_no_fresh_data_runs_second_pass_without_second_inspect(
    settings, tmp_path,
):
    rid = settings.robots[0].id
    memory = MemoryStore(tmp_path, [rid])
    calls: list[list[str]] = []

    class _Chat(SimulatedChat):
        async def decide(self, context, available_tools, *, turn_generation=0):
            calls.append(list(available_tools))
            if not context.get("tool_results") and "inspect" in available_tools:
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c1", "inspect", {"target": "aux_status"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            tool_results = context.get("tool_results") or []
            assert len(tool_results) == 1
            receipt = tool_results[0]["data"]
            assert receipt["source"] == "virtual_read_only_aux_status"
            assert receipt["available"] is False
            assert receipt["reason"] == "no_fresh_optional_evidence"
            assert receipt["verified_motion"] is False
            assert receipt["verified_charging"] is False
            return BrainDecision(
                action="speak",
                text="Your hand feels warm!",
                mood="happy",
                turn_generation=turn_generation,
            )

    class _Head(SimulatedHead):
        async def aux_status(self):
            return {"robot_id": rid}

    conversation = Conversation(settings, _Chat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, {rid: _Head(rid)}, conversation, memory, SimulatedScene())
    try:
        text = await _eval_proactive(
            pet, rid, SceneChange("touch_tap", "tap", 1.0),
            SimpleNamespace(recent="", core="", interaction=""),
            offered_at=time.monotonic(), model_context_permitted=lambda: True,
            max_tool_rounds=1,
        )
        assert text == "Your hand feels warm!"
        assert len(calls) == 2 and calls[1] == []
    finally:
        await pet.close()
