"""Private local recall replies belong to the current originating turn."""

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx
import pytest
from desk_robot.brain_arbiter import PRIORITY_HUMAN_SPEECH
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.pet import PetController
from desk_robot.proactive_brain import BrainDecision, InteractionTurn
from desk_robot.simulator import SimulatedHead, SimulatedScene, SimulatedSpeaker
from desk_robot.speech_adapters import KokoroHeadSpeaker

_REPORT = "The violin is in the cedar cabinet."
_QUESTION = "Do you remember my violin?"


def _prepare(settings, speaker, *, peer_report=False, report=_REPORT, kind="user_fact"):
    settings.model_endpoint_url = "https://inert-model.invalid"
    settings.robots[0].device_id = "synthetic-head"
    robot = settings.robots[0].id
    memory = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
    assert memory.remember(
        robot, "offline-violin", report, kind=kind,
        source_robot=settings.robots[1].id if peer_report else robot,
        witnessed=not peer_report,
    )
    contexts = []

    class Chat:
        async def decide(self, context, tools, *, turn_generation=0):
            contexts.append(context)
            return BrainDecision(
                action="speak", text="An ordinary reply.", turn_generation=turn_generation,
            )

    conversation = Conversation(settings, Chat(), speaker, memory=memory)
    pet = PetController(
        settings, {robot: SimulatedHead(robot)}, conversation, memory, SimulatedScene(),
    )
    turn = InteractionTurn(
        robot, 0, "human", _QUESTION, priority=PRIORITY_HUMAN_SPEECH, is_directed=True,
        source_event_id="local-recall",
    )
    return pet, turn, contexts


@pytest.mark.parametrize("explicit", [False, True], ids=["generic", "dream-request"])
async def test_local_narration_distinguishes_a_dream_from_a_report(
    settings, tmp_path, monkeypatch, explicit,
):
    from desk_robot import pet_brain

    render = pet_brain._synthesize_local_recall_reply
    selected = []

    def capture(data):
        selected.extend(data.get("memory_recall", {}).get("episodes", ()))
        return render(data)

    monkeypatch.setattr(pet_brain, "_synthesize_local_recall_reply", capture)
    replies = {}
    for kind in ("user_fact", "fictional_dream"):
        cfg = settings.model_copy(deep=True, update={"memory_dir": tmp_path / kind})
        speaker = SimulatedSpeaker(confirm_playback=True)
        pet, turn, contexts = _prepare(cfg, speaker, kind=kind)
        try:
            rid = turn.robot_id
            episode, = pet.memory.search(rid, "violin")
            assert episode.kind == kind and episode.summary == _REPORT
            requested = explicit and kind == "fictional_dream"
            if requested:
                turn = replace(turn, text="Do you remember the dream about my violin?")
            selected.clear()
            reply = await pet.run_brain_turn(rid, turn)
            if requested:
                card, = selected
                assert card["event_id"] == episode.event_id and card["summary"] == _REPORT
                assert card["fictional"] and not card["witnessed"]
                assert "recorded_at" in card and "observed_at" not in card
                assert "cedar cabinet" in reply.text.casefold(), reply.text
            assert not contexts and not pet.conversation.histories.get(rid)
            if reply.text:
                assert speaker.spoken == [(rid, reply.text)]
                assert speaker.last_playback_receipt_for(rid).confirmed
            else:
                assert not speaker.spoken
            replies[kind] = reply.text
        finally:
            await pet.close()
    assert _REPORT in replies["user_fact"]
    assert replies["fictional_dream"] != replies["user_fact"], replies


@pytest.mark.parametrize("retire", [False, True])
async def test_local_recall_settles_joined_and_sequential_retries(settings, monkeypatch, retire):
    speaker = SimulatedSpeaker(confirm_playback=True)
    pet, turn, contexts = _prepare(settings, speaker)
    started, joined, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    queries = []
    current = True
    original_read = pet.conversation._run_tracked_memory_read

    async def track_read(fn, *args, **kwargs):
        if fn.__name__ == "search":
            queries.append(fn.__name__)
            started.set()
            await release.wait()
        return await original_read(fn, *args, **kwargs)

    def joining():
        joined.set()
        return current

    monkeypatch.setattr(pet.conversation, "_run_tracked_memory_read", track_read)
    pending = [asyncio.create_task(
        pet.run_brain_turn(turn.robot_id, turn, session_valid=lambda: current),
    )]
    try:
        await asyncio.wait_for(started.wait(), 2)
        pending.append(asyncio.create_task(
            pet.run_brain_turn(turn.robot_id, turn, session_valid=joining),
        ))
        await asyncio.wait_for(joined.wait(), 2)
        current = not retire
        release.set()
        origin, duplicate = await asyncio.wait_for(asyncio.gather(*pending), 2)
        if retire:
            assert origin == duplicate
            assert not speaker.spoken
        else:
            assert origin.action == "speak" and _REPORT in origin.text
            assert speaker.spoken == [(turn.robot_id, origin.text)]
        assert duplicate.action == "silence" and not duplicate.text
        assert duplicate == await pet.run_brain_turn(turn.robot_id, turn)
        assert queries == ["search"]
        assert not contexts and not pet.conversation.histories.get(turn.robot_id)
        assert _REPORT not in repr(pet._turn_replies[turn.robot_id].completed)
        fresh = await pet.run_brain_turn(
            turn.robot_id, replace(turn, source_event_id="local-recall-fresh"),
        )
        assert fresh.action == "speak" and _REPORT in fresh.text
        assert len(speaker.spoken) == (1 if retire else 2)
        ordinary = replace(turn, text="Tell me a joke.", source_event_id="ordinary-turn")
        plain = await pet.run_brain_turn(turn.robot_id, ordinary)
        assert plain == await pet.run_brain_turn(turn.robot_id, ordinary)
        assert [ctx["text"] for ctx in contexts] == ["Tell me a joke."]
        assert _REPORT not in repr(contexts) and _QUESTION not in repr(contexts)
    finally:
        release.set()
        await asyncio.gather(*pending, return_exceptions=True)
        await pet.close()


@pytest.mark.parametrize(
    ("phase", "retirement"),
    [
        ("lease", None), ("lease", "session"),
        ("synthesis", None), ("synthesis", "session"),
        ("submission", None), ("submission", "session"),
        ("synthesis", "memory-off"), ("synthesis", "memory-off-on"),
        ("synthesis", "sharing"), ("synthesis", "correction"),
        ("synthesis", "pending-correction"),
    ],
)
async def test_local_recall_rechecks_owner_at_speaker_admission(
    settings, monkeypatch, phase, retirement,
):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    settings.fleet_text_sharing_enabled = retirement == "sharing"
    monkeypatch.setenv(settings.speech_bridge_token_env, "s" * 40)
    entered, release = asyncio.Event(), asyncio.Event()
    events = []
    current = True

    async def handle(request):
        path = request.url.path
        body = json.loads(request.content)
        if path == "/session":
            enabled = body["enabled"]
            events.append("lease" if enabled else "release")
            if enabled and phase == "lease":
                entered.set()
                await release.wait()
            return httpx.Response(200, json={
                "device_ids": body["device_ids"], "enabled": enabled, "lease_id": body["lease_id"],
                "expires_in_seconds": 30 if enabled else 0,
            })
        if path == "/v1/audio/speech":
            events.append("synthesis")
            assert _REPORT in body["input"]
            if phase == "synthesis":
                entered.set()
                await release.wait()
            return httpx.Response(200, content=b"RIFF\x24\x00\x00\x00WAVEfmt ")
        if path == "/interrupt":
            events.append("interrupt")
            return httpx.Response(200, json={
                "device_id": body["device_id"], "interrupted": True, "head_flush_requested": True,
            })
        assert path == "/speak" and _REPORT in body["text"]
        events.append("submit")
        if phase == "submission":
            entered.set()
            await release.wait()
        return httpx.Response(200, json={
            "device_id": body["device_id"], "transmitted": True,
            "physical_playback_verified": False,
        })

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), trust_env=False,
    ) as client:
        pet, turn, contexts = _prepare(
            settings, KokoroHeadSpeaker(settings, client), peer_report=retirement == "sharing",
        )
        task = asyncio.create_task(
            pet.run_brain_turn(turn.robot_id, turn, session_valid=lambda: current),
        )
        try:
            try:
                await asyncio.wait_for(entered.wait(), 2)
            except TimeoutError:
                if task.done():
                    await task
                raise
            if retirement == "session":
                current = False
            elif retirement in {"memory-off", "memory-off-on"}:
                settings.voice_memory_tools_enabled = False
                if retirement == "memory-off-on":
                    settings.voice_memory_tools_enabled = True
            elif retirement == "sharing":
                settings.fleet_text_sharing_enabled = False
            elif retirement == "correction":
                assert pet.memory.correct_episode(
                    turn.robot_id, "offline-violin", "The violin is in the bedroom.",
                )
                pet.conversation.invalidate_private_memory(turn.robot_id)
            elif retirement == "pending-correction":
                monkeypatch.setattr(
                    pet.conversation, "_has_pending_memory_mutations",
                    lambda rid: rid == turn.robot_id,
                )
            release.set()
            result = await asyncio.wait_for(task, 2)
            if retirement is None:
                assert result.action == "speak" and _REPORT in result.text
                assert events == ["lease", "synthesis", "submit", "release"]
            else:
                assert result.action == "silence" and not result.text
                before_abort = {
                    "lease": ["lease"],
                    "synthesis": ["lease", "synthesis", "interrupt"],
                    "submission": ["lease", "synthesis", "submit", "interrupt"],
                }
                assert events == [*before_abort[phase], "release"]
                assert not pet.conversation.speaker_stop_unconfirmed
            replay = await pet.run_brain_turn(turn.robot_id, turn)
            assert replay.action == "silence" and not replay.text
            assert not contexts and not pet.conversation.histories.get(turn.robot_id)
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
            await pet.close()


async def test_evaluate_only_recall_does_not_speak_or_reserve_event(settings):
    speaker = SimulatedSpeaker(confirm_playback=True)
    pet, turn, contexts = _prepare(settings, speaker)
    try:
        preview = await pet.run_brain_turn(turn.robot_id, turn, evaluate_only=True)
        assert preview.action == "speak" and _REPORT in preview.text
        assert not speaker.spoken and not contexts
        actual = await pet.run_brain_turn(turn.robot_id, turn)
        assert actual.action == "speak" and _REPORT in actual.text
        assert speaker.spoken == [(turn.robot_id, actual.text)]
        assert not contexts
    finally:
        await pet.close()


@pytest.mark.parametrize("detail", [
    "",
    "I checked the spare strings by the hallway window, put the folded cloth away, "
    "closed the cabinet, and went back to the music room for the case. ",
], ids=["short", "late-correction"])
async def test_local_recall_keeps_the_corrected_location(settings, detail):
    report = f"The violin was in the cedar cabinet. {detail}Correction: it is now in the study."
    speaker = SimulatedSpeaker(confirm_playback=True)
    pet, turn, contexts = _prepare(settings, speaker, report=report)
    try:
        reply = await pet.run_brain_turn(turn.robot_id, turn)
        assert not contexts
        assert speaker.spoken == [(turn.robot_id, reply.text)]
        assert "study" in reply.text.casefold()
    finally:
        await pet.close()


async def test_current_recall_does_not_hide_a_speaker_error(settings):
    class BrokenSpeaker(SimulatedSpeaker):
        async def say(self, robot, text, *, permission_check=None, utterance_id=None):
            assert utterance_id and permission_check()
            raise RuntimeError("synthetic renderer failed")

    pet, turn, contexts = _prepare(settings, BrokenSpeaker())
    try:
        with pytest.raises(RuntimeError, match="synthetic renderer failed"):
            await pet.run_brain_turn(turn.robot_id, turn, session_valid=lambda: True)
        replies = pet._turn_replies[turn.robot_id]
        assert not replies.completed and not replies.pending and not contexts
    finally:
        await pet.close()


async def test_local_recall_without_memory_grant_keeps_unavailable_reply(settings):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = False

    class Speaker(SimulatedSpeaker):
        supports_passive_speech_budget = True

        @asynccontextmanager
        async def session(self, robots, *, passive=False):
            assert len(robots) == 1 and not passive
            yield

    speaker = Speaker(confirm_playback=True)
    pet, turn, contexts = _prepare(settings, speaker)
    try:
        result = await pet.run_brain_turn(turn.robot_id, turn)
        assert result.action == "speak" and "Local memory is unavailable" in result.text
        assert _REPORT not in result.text and speaker.spoken == [(turn.robot_id, result.text)]
        assert not contexts and not pet.conversation.histories.get(turn.robot_id)
    finally:
        await pet.close()


@pytest.mark.parametrize("case", ["joined", "cancel-waiter", "close-pending", "close-completed"])
async def test_duplicate_turn_stays_with_its_live_owner(settings, monkeypatch, case):
    speaker = SimulatedSpeaker(confirm_playback=True)
    pet, request, contexts = _prepare(settings, speaker)
    turn = replace(request, text="Tell me a joke.", source_event_id="ordinary")
    started, joined, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    decide = pet.conversation.chat.decide

    async def delayed(*args, **kwargs):
        started.set()
        await release.wait()
        return await decide(*args, **kwargs)

    def current():
        joined.set()
        return True

    monkeypatch.setattr(pet.conversation.chat, "decide", delayed)
    owner = asyncio.create_task(pet.run_brain_turn(turn.robot_id, turn))
    tasks = [owner]
    try:
        await asyncio.wait_for(started.wait(), 3)
        retry = asyncio.create_task(pet.run_brain_turn(turn.robot_id, turn, session_valid=current))
        tasks.append(retry)
        await asyncio.wait_for(joined.wait(), 3)
        assert not retry.done()
        if case == "cancel-waiter":
            retry.cancel()
            with pytest.raises(asyncio.CancelledError):
                await retry
            assert not owner.done()
        if case == "close-pending":
            await pet.close()
            assert (await asyncio.wait_for(retry, 3)).action == "silence"
        release.set()
        result = await asyncio.wait_for(owner, 3)
        if case == "close-pending":
            assert result.action == "silence" and not speaker.spoken
        else:
            assert result.action == "speak" and speaker.spoken == [(turn.robot_id, result.text)]
            if case != "cancel-waiter":
                assert await retry == result
            if case == "close-completed":
                await pet.close()
        replay = await pet.run_brain_turn(turn.robot_id, turn)
        if case.startswith("close-"):
            assert replay.action == "silence" and not replay.text and not replay.tool_results
        else:
            assert replay == result
        assert len(contexts) == 1
    finally:
        release.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pet.close()
