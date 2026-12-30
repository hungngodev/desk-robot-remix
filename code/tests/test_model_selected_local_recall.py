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
            assert not duplicate.tool_results
            if origin.action == "speak":
                assert [result["call_id"] for result in origin.tool_results] == [
                    "selected-" + name for name, _ in calls
                ]
                assert all(result["ok"] and "data" not in result for result in origin.tool_results)
            assert _NOTE not in repr(origin.tool_results)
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


@pytest.mark.parametrize(
    "change",
    [
        "current",
        "delete",
        "consent",
        "other-pet",
        "late-tool",
        "speaker",
        "speaker-error",
        "all",
        "no-recall",
        "idea-consent",
        "terminal-consent",
        "provider-error",
    ],
)
async def test_directed_local_recall_retirement_preserves_unrelated_effects(
    settings, tokens, monkeypatch, change
):
    from desk_robot import pet_brain
    from desk_robot.api import create_app

    revoking = change in {"consent", "idea-consent", "terminal-consent"}
    recalls = change not in {"no-recall", "idea-consent", "terminal-consent"}
    settings.voice_memory_tools_enabled = True
    settings.model_endpoint_url = "http://127.0.0.1:11434"
    settings.model_name = "inert-review"
    settings.model_api_format = "ollama"
    app = create_app(settings)
    ready, release = asyncio.Event(), asyncio.Event()
    prompts = []
    note = "The toy violin is behind the violet cabinet."
    current_reply = "I checked the current status."
    retained_idea = "Water the synthetic cactus."
    late_idea = "File the synthetic notebook."

    def model_tool(name, **arguments):
        tool = {"name": name, "arguments": arguments}
        if revoking and name == "inspect":
            tool["id"] = retained_idea
        return tool

    async def model(req):
        context = json.loads(json.loads(req.content)["messages"][-1]["content"])
        prompts.append(context)
        reads = context.get("tool_results", [])
        if not reads:
            calls = [
                model_tool("inspect", target="status"),
                model_tool("idea", op="save", summary=retained_idea),
            ]
            if recalls:
                calls.insert(
                    0,
                    model_tool(
                        "recall",
                        op="search",
                        scope="all" if change == "all" else "memory",
                        query="toy violin",
                    ),
                )
            decision = {
                "action": "tool",
                "text": "",
                "mood": "none",
                "active_target": (
                    context["ideas"][0]["summary"] if change == "idea-consent" else "toy violin"
                ),
                "tool_calls": calls,
            }
        else:
            assert any(row["name"] == "inspect" and row["ok"] for row in reads), reads
            assert any(row["name"] == "idea" and row["ok"] for row in reads), reads
            if recalls:
                recalled = next(row["data"] for row in reads if row["name"] == "recall")
                assert [row["summary"] for row in recalled["memory_recall"]["episodes"]] == [note]
            if change not in {"speaker-error", "terminal-consent"}:
                ready.set()
                if change != "speaker":
                    await release.wait()
            if change == "provider-error":
                return httpx.Response(503, text="Inert model unavailable")
            if change == "terminal-consent":
                assert context["ideas"][0]["summary"] == retained_idea
                decision = {"action": "silence", "active_target": retained_idea}
            elif change == "late-tool":
                decision = {
                    "action": "tool",
                    "text": "",
                    "mood": "none",
                    "active_target": None,
                    "tool_calls": [model_tool("idea", op="save", summary=late_idea)],
                }
            else:
                decision = {
                    "action": "speak",
                    "text": note if recalls else current_reply,
                    "mood": "none",
                    "active_target": "toy violin",
                    "tool_calls": [],
                }
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://test",
            trust_env=False,
            headers={"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"},
        ) as client,
    ):
        rt = app.state.runtime
        rt.conversation.chat = OllamaChat(settings, local)
        rt.pet.set_voice_monitor_ready(True)
        rid, peer = (r.id for r in settings.robots[:2])
        assert rt.memory.remember(
            rid, "stored-violin", note, kind="heard_human", source_robot=rid, witnessed=True
        )
        assert rt.memory.remember(
            peer,
            "stored-drum",
            "Toy drum on the mat.",
            kind="heard_human",
            source_robot=peer,
            witnessed=True,
        )
        speaker = rt.conversation.speaker
        if change == "idea-consent":
            rt.memory.save_idea(rid, late_idea)
        if change == "terminal-consent":
            record = pet_brain.record_brief_outcome

            async def delayed_outcome(*args, **kwargs):
                ready.set()
                await release.wait()
                await record(*args, **kwargs)

            monkeypatch.setattr(pet_brain, "record_brief_outcome", delayed_outcome)
        if change == "speaker":
            await rt.conversation.session_lock.acquire()
        if change == "speaker-error":
            original_say = speaker.say

            async def pending_say(*args, **kwargs):
                ready.set()
                await release.wait()
                return await original_say(*args, **kwargs)

            monkeypatch.setattr(speaker, "say", pending_say)

        path = f"/v1/pet/{rid}/turn"
        payload = {"event_id": "review-recall", "text": "Any idea where the toy violin was?"}
        first = asyncio.create_task(client.post(path, json=payload))
        waiting = None
        try:
            await asyncio.wait_for(ready.wait(), 2)
            assert not speaker.spoken
            waiting = asyncio.create_task(client.post(path, json=payload))
            await asyncio.sleep(0)
            assert not waiting.done()
            if change in (
                "delete",
                "late-tool",
                "speaker",
                "speaker-error",
                "all",
                "other-pet",
                "no-recall",
            ):
                target, eid = (
                    (peer, "stored-drum") if change == "other-pet" else (rid, "stored-violin")
                )
                previous = rt.conversation._private_memory_generation[target]
                removed = await client.delete(f"/v1/pet/{target}/memories/{eid}")
                assert removed.status_code == 200 and removed.json()["removed"] is True
                assert rt.memory.get_episode(target, eid) is None
                assert rt.conversation._private_memory_generation[target] > previous
            elif revoking:
                state = rt.pet.turn_states[rid]
                if change == "terminal-consent":
                    assert state.active_target == retained_idea
                if change == "idea-consent":
                    assert state.pending_target == late_idea
                settings.voice_memory_tools_enabled = False
                if change in {"terminal-consent", "idea-consent"}:
                    assert state.active_target is None and state.pending_target is None
            assert not speaker.spoken
            if change == "speaker":
                rt.conversation.session_lock.release()
            release.set()
            reply, duplicate = await asyncio.wait_for(asyncio.gather(first, waiting), 2)
            if change == "late-tool":
                assert [idea.summary for idea in rt.memory.list_active_ideas(rid)] == [
                    retained_idea
                ]
            if change in ("provider-error", "speaker-error"):
                assert reply.status_code == duplicate.status_code == 503
                assert not speaker.spoken and note not in reply.text and note not in duplicate.text
            else:
                assert reply.status_code == duplicate.status_code == 200, (
                    reply.text,
                    duplicate.text,
                )
                if revoking or change in ("delete", "late-tool", "speaker", "all"):
                    assert not speaker.spoken and note not in reply.text
                    assert not reply.json()["text"]
                    assert {row["name"] for row in reply.json()["tool_results"]} >= {
                        "inspect",
                        "idea",
                    }
                    for row in reply.json()["tool_results"]:
                        assert row["name"] != "recall"
                        assert set(row) == {"name", "ok", "status"}
                elif change == "no-recall":
                    assert speaker.spoken == [(rid, current_reply)]
                    assert reply.json()["text"] == current_reply
                else:
                    assert speaker.spoken == [(rid, note)] and reply.json()["text"] == note
                if change != "no-recall":
                    assert not duplicate.json()["text"] and note not in duplicate.text
            count = len(prompts)
            replay = await client.post(path, json=payload)
            assert (
                replay.status_code == 200 and not replay.json()["text"] and note not in replay.text
            )
            assert len(prompts) == count
            if revoking:
                assert retained_idea not in reply.text + duplicate.text + replay.text
                assert rt.pet.turn_states[rid].active_target != retained_idea
                if change in {"terminal-consent", "idea-consent"}:
                    settings.voice_memory_tools_enabled = True
                    assert state.active_target is None and state.pending_target is None
            expected = [retained_idea, late_idea] if change == "idea-consent" else [retained_idea]
            saved = [idea.summary for idea in rt.memory.list_active_ideas(rid)]
            assert sorted(saved) == sorted(expected)
        finally:
            if (
                change == "speaker"
                and rt.conversation.session_lock.locked()
                and not release.is_set()
            ):
                rt.conversation.session_lock.release()
            release.set()
            await asyncio.gather(
                *[task for task in (first, waiting) if task is not None], return_exceptions=True
            )
