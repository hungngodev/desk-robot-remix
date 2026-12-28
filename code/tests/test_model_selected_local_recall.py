"""Model-selected private recall is a local reply, not ordinary cached speech."""

import asyncio
import json
from dataclasses import replace
from time import monotonic

import httpx
import pytest
from desk_robot.brain_arbiter import PRIORITY_HUMAN_SPEECH
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.multimodal import MultimodalOrchestrator
from desk_robot.pet import PetController
from desk_robot.proactive_brain import InteractionTurn
from desk_robot.simulator import SimulatedHead
from desk_robot.speech_adapters import KokoroHeadSpeaker, OllamaChat

_NOTE = "The violin is in the cedar cabinet."
_QUESTION = "Any idea where to look for the violin? Save the idea to practise scales."
_IDEA = "Practise scales."


@pytest.mark.parametrize(
    ("change", "failure", "effect"),
    [
        (None, None, True),
        ("session", None, True),
        ("memory-off", None, True),
        ("memory-off-on", None, True),
        ("sharing", None, True),
        ("correction", None, True),
        (None, "bad-wave", True),
        (None, "http", True),
        ("memory-off", "bad-wave", True),
        (None, "bad-wave", False),
        (None, "http", False),
        (None, "cancel-synthesis", True),
        (None, "cancel-submission", True),
        (None, "cancel-face", True),
        (None, "cancel-synthesis", False),
        (None, "cancel-face", False),
    ],
)
async def test_model_selected_local_recall_preserves_safe_sibling_results(
    settings, monkeypatch, change, failure, effect,
):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    settings.voice_vision_tools_enabled = True
    settings.vision_model = "inert-vision"
    settings.fleet_text_sharing_enabled = change == "sharing"
    settings.robots[0].device_id = "synthetic-head"
    settings.model_endpoint_url = "https://inert-planner.invalid"
    settings.model_name = "inert-planner"
    settings.model_api_format = "ollama"
    monkeypatch.setenv(settings.speech_bridge_token_env, "s" * 40)
    robot, peer = (r.id for r in settings.robots[:2])
    memory = MemoryStore(settings.memory_dir, [robot, peer])
    assert memory.remember(
        robot, "stored-violin", _NOTE, kind="user_fact",
        source_robot=peer if change == "sharing" else robot,
        witnessed=change != "sharing",
    )

    boundary_ready, release = asyncio.Event(), asyncio.Event()
    cancelled = failure is not None and failure.startswith("cancel-")
    requests, playback = [], []
    current = True
    calls = [
        ("recall", {"op": "search", "scope": "memory", "query": "violin"}),
        ("inspect", {"target": "status"}),
        ("look", {"question": "What is on the desk?"}),
        ("idea", {"op": "save", "summary": _IDEA}) if effect else ("remind", {"op": "list"}),
    ]

    async def handle(request):
        path = request.url.path
        body = json.loads(request.content)
        if request.url.host == "inert-planner.invalid":
            assert path == "/api/chat"
            assert _NOTE not in request.content.decode()
            requests.append(body)
            if _QUESTION in request.content.decode():
                # A repeated model call may paraphrase the idea, defeating text deduplication.
                selected = calls if len(requests) == 1 or not effect else [
                    *calls[:-1], ("idea", {"op": "save", "summary": "Work on scales."}),
                ]
                return httpx.Response(200, json={"message": {
                    "role": "assistant", "content": "", "tool_calls": [
                        {"id": "selected-" + name,
                         "function": {"name": name, "arguments": args}}
                        for name, args in selected
                    ],
                }})
            return httpx.Response(200, json={"message": {
                "role": "assistant",
                "content": json.dumps({
                    "action": "silence", "text": "", "mood": "none",
                    "active_target": None, "tool_calls": [],
                }),
            }})
        if path == "/session":
            enabled = body["enabled"]
            playback.append("lease" if enabled else "release")
            return httpx.Response(200, json={
                "device_ids": body["device_ids"], "enabled": enabled,
                "lease_id": body["lease_id"], "expires_in_seconds": 30 if enabled else 0,
            })
        if path == "/v1/audio/speech":
            assert _NOTE in body["input"]
            playback.append("synthesis")
            if failure != "cancel-submission":
                boundary_ready.set()
                await release.wait()
            if playback.count("synthesis") == 1:
                if failure == "http":
                    return httpx.Response(502, text="Synthetic renderer unavailable")
                if failure == "bad-wave":
                    return httpx.Response(200, content=b"invalid waveform")
            return httpx.Response(200, content=b"RIFF\x24\x00\x00\x00WAVEfmt ")
        if path == "/interrupt":
            playback.append("interrupt")
            return httpx.Response(200, json={
                "device_id": body["device_id"], "interrupted": True, "head_flush_requested": True,
            })
        assert path == "/speak" and _NOTE in body["text"]
        playback.append("submit")
        if failure == "cancel-submission":
            boundary_ready.set()
            await release.wait()
        return httpx.Response(200, json={
            "device_id": body["device_id"], "transmitted": True,
            "physical_playback_verified": False,
        })

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), trust_env=False,
    ) as client:
        conversation = Conversation(
            settings, OllamaChat(settings, client), KokoroHeadSpeaker(settings, client),
            memory=memory,
        )
        head = SimulatedHead(robot)
        original_face = head.face_event

        async def face_event(event):
            if failure == "cancel-face" and event == "mood:neutral":
                boundary_ready.set()
                await release.wait()
            return await original_face(event)

        monkeypatch.setattr(head, "face_event", face_event)

        class Scene:
            async def answer(self, question, images):
                assert question == "What is on the desk?" and len(images) == 1
                return "A synthetic blue key case."

        heads, scene = {robot: head}, Scene()
        camera = MultimodalOrchestrator(settings, heads, scene, asyncio.Lock())
        pet = PetController(settings, heads, conversation, memory, scene)
        pet.multimodal = camera
        camera.hub.offer(robot, await head.snapshot(), monotonic(), source="voice_question")
        turn = InteractionTurn(
            robot, 0, "human", _QUESTION, priority=PRIORITY_HUMAN_SPEECH, is_directed=True,
            source_event_id="model-selected-recall",
        )

        async def invoke(request=turn):
            return await pet.run_brain_turn(robot, request, session_valid=lambda: current)

        pending = [asyncio.create_task(invoke())]
        try:
            await asyncio.wait_for(boundary_ready.wait(), 2)
            assert len(requests) == 1
            pending.append(asyncio.create_task(invoke()))
            await asyncio.sleep(0)
            assert not pending[1].done()
            if change == "session":
                current = False
            elif change in {"memory-off", "memory-off-on"}:
                settings.voice_memory_tools_enabled = False
                if change == "memory-off-on":
                    settings.voice_memory_tools_enabled = True
            elif change == "sharing":
                settings.fleet_text_sharing_enabled = False
            elif change == "correction":
                assert memory.correct_episode(
                    robot, "stored-violin", "The violin is in the bedroom.",
                )
                conversation.invalidate_private_memory(robot)
            if cancelled:
                pending[0].cancel()
            release.set()
            origin, duplicate = await asyncio.wait_for(
                asyncio.gather(*pending, return_exceptions=True), 2,
            )
            stopped = ["lease", "synthesis", "interrupt", "release"]
            if failure == "cancel-submission":
                stopped.insert(2, "submit")
            elif failure == "cancel-face":
                stopped = []
            spoken = ["lease", "synthesis", "submit", "release"]
            if failure:
                if cancelled:
                    assert isinstance(origin, asyncio.CancelledError)
                    assert isinstance(duplicate, asyncio.CancelledError)
                    assert all(task.cancelled() for task in pending)
                else:
                    expected = httpx.HTTPStatusError if failure == "http" else RuntimeError
                    assert isinstance(origin, expected) and duplicate is origin
                assert _NOTE not in str(origin) and playback == stopped
                if effect:
                    origin = duplicate = await invoke()
                    assert origin.action == "silence" and not origin.text
                    assert playback == stopped
                else:
                    assert not pet._completed_turns
                    origin = await invoke()
                    duplicate = await invoke()
                    assert origin.action == "speak" and _NOTE in origin.text
                    assert playback == stopped + spoken
            elif change is None:
                assert origin.action == "speak" and _NOTE in origin.text
                assert playback == spoken
                assert memory.correct_episode(
                    robot, "stored-violin", "The violin is in the bedroom.",
                )
                conversation.invalidate_private_memory(robot)
            else:
                assert origin.action == "silence" and not origin.text
                assert playback == stopped
            assert duplicate.action == "silence" and not duplicate.text
            assert not conversation.histories.get(robot)
            assert _NOTE not in repr(pet._completed_turns)
            receipts = origin.tool_results
            assert receipts == duplicate.tool_results
            assert [item["call_id"] for item in receipts] == [
                "selected-" + name for name, _ in calls
            ]
            assert all(item["ok"] for item in receipts), receipts
            assert "data" not in receipts[0] and "data" not in receipts[3]
            assert receipts[1]["data"]["verified_charging"] is False
            assert receipts[2]["data"]["captured"] is True
            assert receipts[2]["data"]["description"] == "A synthetic blue key case."
            assert _NOTE not in repr(receipts)
            current = True
            assert duplicate == await invoke()
            assert [idea.summary for idea in memory.list_active_ideas(robot)] == (
                [_IDEA] if effect else []
            )
            attempts = 2 if failure and not effect else 1
            assert len(requests) == attempts
            next_turn = replace(turn, text="Tell me a joke.", source_event_id="next-turn")
            assert (await invoke(next_turn)).action == "silence"
            assert len(requests) == attempts + 1
        finally:
            release.set()
            await asyncio.gather(*pending, return_exceptions=True)
            await camera.close()
            await pet.close()
