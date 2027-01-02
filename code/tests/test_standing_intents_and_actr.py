"""Deterministic tests for SQLite standing intents, short-lived ideas, and ACT-R ranking."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx
import pytest
from desk_robot.conversation import Conversation
from desk_robot.memory import CameraProvenance, MemoryStore, petrov_base_level_activation
from desk_robot.pet import PetController
from desk_robot.pet_brain import build_working_context
from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall
from desk_robot.sensor_event_contract import EXTERNAL_SOUND_REPORT
from desk_robot.simulator import SimulatedChat, SimulatedHead, SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from desk_robot.spoken_requests import (
    SpokenTimer,
    UnclearReminderTime,
    is_privacy_revocation_utterance,
    parse_spoken_reminder,
    parse_timed_quiet_duration_s,
)
from standing_cue_fixture import seed_witness


def test_timer_wake_and_claim_check_the_stored_deadlines_and_revision(tmp_path):
    rid = "robot-01"
    store = MemoryStore(tmp_path, [rid])
    args = (rid, "timer", "tea", "Drain the tea.")
    for options in ({}, {"due_at": True}, {"due_at": 4, "deadline_at": 4},
                    {"due_at": 3, "max_deliveries": 2}):
        with pytest.raises(ValueError):
            store.create_standing_intent(*args, **options)
    with pytest.raises(ValueError):
        store.create_standing_intent(rid, "visual", "tea", "Drink.", due_at=105)
    timer = store.create_standing_intent(
        *args, source_event_id="voice", now=100, delay_s=5, deadline_at=120,
    )
    assert store.create_standing_intent(
        *args, source_event_id="voice", now=104, delay_s=5, deadline_at=120,
    ) == timer
    with pytest.raises(ValueError, match="different reminder"):
        store.create_standing_intent(
            *args, source_event_id="voice", now=104, delay_s=6, deadline_at=120,
        )
    source = seed_witness(store, rid, "tea by the mug")
    assert store.claim_standing_intent(timer, "seen", source=source, now=105) is None
    assert store.claim_standing_intent(
        replace(timer, due_at=100), "early", source=None, now=104,
    ) is None
    assert store.due_timer(rid, now=104) is None
    assert store.due_timer(rid, now=105) == timer
    with pytest.raises(ValueError):
        store.update_standing_intent(rid, timer.id, deadline_at=104)
    assert store.get_standing_intent(timer.id) == timer
    edited = store.update_standing_intent(rid, timer.id, due_at=110, message="Drain it.")
    assert store.due_timer(rid, now=109) is None
    assert store.claim_standing_intent(timer, "old", source=None, now=110) is None
    assert store.due_timer(rid, now=120) is None
    assert store.claim_standing_intent(edited, "expired", source=None, now=120) is None
    assert store.cancel_standing_intent(rid, timer.id)
    assert store.claim_standing_intent(edited, "canceled", source=None, now=110) is None


def test_legacy_timer_expiry_never_becomes_a_due_time(tmp_path):
    rid = "robot-01"
    store = MemoryStore(tmp_path, [rid])
    intent = store.create_standing_intent(
        rid, "timer", "tea", "Tea", due_at=100, deadline_at=200,
    )
    with store._connect(rid) as db:
        db.execute("DROP INDEX standing_timer_wake")
        db.execute("ALTER TABLE standing_intents DROP COLUMN due_at")
    store = MemoryStore(tmp_path, [rid])
    assert store.get_standing_intent(intent.id).due_at is None
    assert store.due_timer(rid, now=199) is None
    assert store.claim_standing_intent(intent, "old", source=None, now=199) is None
    edited = store.update_standing_intent(rid, intent.id, due_at=150)
    assert store.due_timer(rid, now=199) == edited


@pytest.mark.parametrize("prefix", ["Pip, ", "Pip ", "Hey Pip, ", "Hey, Pip! "])
def test_addressed_requests_follow_the_named_pet(prefix):
    owner = {"robot_name": "Pip", "fleet_names": ("Pip Two",)}
    other = {"robot_name": "Pip Two", "fleet_names": ("Pip",)}
    request = prefix + "remind me in 2 seconds to check the tea"
    assert parse_spoken_reminder(request, **owner).delay_s == 2
    assert parse_spoken_reminder(request, **other) is None
    assert parse_spoken_reminder("Pip Two, remind me to stretch", **owner) is None
    assert parse_spoken_reminder("Pippin, remind me to stretch", **owner) is None
    assert parse_timed_quiet_duration_s(prefix + "be quiet for a minute", **owner) == 60
    assert parse_timed_quiet_duration_s(prefix + "be quiet for a minute", **other) is None
    assert is_privacy_revocation_utterance(prefix + "don't remember this", **owner)
    assert not is_privacy_revocation_utterance(prefix + "don't remember this", **other)


def test_spoken_timer_preserves_visual_requests_and_asks_for_ambiguous_delays():
    parse = parse_spoken_reminder
    assert parse("Remind me in five minutes to stretch") == SpokenTimer(
        300, "five minutes", "Remind you to stretch",
    )
    assert parse("Remind me to pour tea in 2 minutes") == SpokenTimer(
        120, "2 minutes", "Remind you to pour tea",
    )
    assert parse("Remind me when you see my keys to leave in 5 minutes") == (
        "visual", "my keys", "leave in 5 minutes",
    )
    for request in ("in a bit to leave", "to leave in two or three minutes",
                    "to leave tomorrow", "in five minutes to leave in two minutes"):
        with pytest.raises(UnclearReminderTime, match="How long"):
            parse("Remind me " + request)


@pytest.mark.parametrize("api_format", ["ollama", "openai"])
async def test_due_timer_waits_for_selected_local_model(settings, monkeypatch, api_format):
    rid = settings.robots[0].id
    ids = [r.id for r in settings.robots]
    now = 1_800_000_000.0
    monkeypatch.setattr(time, "time", lambda: now)
    settings.model_api_format = api_format
    settings.model_name = "local-model"
    url = settings.model_endpoint_url
    store = MemoryStore(settings.memory_dir, ids)
    timer = store.create_standing_intent(
        rid, "timer", "tea", "Private reminder.", due_at=now - 1, now=now - 10,
    )
    speaker = SimulatedSpeaker(confirm_playback=True)
    requests = []

    async def serve(request):
        requests.append(request)
        if failure == "offline":
            raise httpx.ConnectError("offline")
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://example.invalid"})
        if failure == "unavailable":
            return httpx.Response(503)
        if failure == "invalid":
            return httpx.Response(200, text="not JSON")
        if failure == "interrupted":
            pet.turn_states[rid].on_human_speech_onset()
        if failure == "changed":
            settings.model_name = "replacement"
        name = "another-model" if failure == "missing" else "local-model"
        if api_format == "ollama":
            return httpx.Response(200, json={"models": [{"name": name + ":latest"}]})
        return httpx.Response(200, json={"data": [{"id": name}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve), follow_redirects=True) as c:
        conversation = Conversation(settings, OllamaChat(settings, c), speaker, memory=store)
        pet = PetController(
            settings, heads={r: SimulatedHead(r) for r in ids}, scene=None,
            conversation=conversation, memory=store,
        )
        pet.voice_monitor_ready = True
        pet.states[rid].enabled = True

        async def wake():
            await pet._offer_due_timers()
            await asyncio.gather(*[
                task for task, (robot, kind) in pet._owned_task_meta.items()
                if robot == rid and kind in ("standing_floor", "standing_intent")
            ])

        try:
            for failure in (
                "remote", "offline", "redirect", "unavailable", "invalid", "missing",
                "interrupted", "changed",
            ):
                settings.model_endpoint_url = (
                    "https://example.invalid" if failure == "remote" else url
                )
                requests.clear()
                await wake()
                assert not speaker.spoken and store.get_standing_intent(timer.id) == timer
                assert len(requests) == (0 if failure == "remote" else 1)
                if failure not in ("changed", "interrupted"):
                    assert pet.states[rid].last_initiative_gate_reason == "provider_unavailable"

            failure = None
            settings.model_name = "local-model"
            requests.clear()
            await wake()
            await wake()
            request, = requests
            path = "/api/tags" if api_format == "ollama" else "/v1/models"
            assert request.method == "GET" and str(request.url) == url + path
            assert not request.content
            assert speaker.spoken == [(rid, "Private reminder.")]
            assert store.get_standing_intent(timer.id).state == "delivered"
        finally:
            await pet.close()


@pytest.mark.parametrize("change", [
    "none", "unconfirmed", "new_turn", "quiet_cycle", "canceled", "expired", "clock_rollback",
    "stop", "forgotten", "turn_during_read", "quiet_during_read", "stop_during_read",
])
async def test_timer_on_late_wake_rechecks_authority_before_speech(settings, monkeypatch, change):
    rid = settings.robots[0].id
    ids = [r.id for r in settings.robots]
    wall = [1_800_000_000.0]
    monkeypatch.setattr(time, "time", lambda: wall[0])
    store = MemoryStore(settings.memory_dir, ids)
    timer = store.create_standing_intent(
        rid, "timer", "tea", "Time for tea.", due_at=wall[0] + 20, deadline_at=wall[0] + 60,
        source_event_id="request",
    )
    entered, release = asyncio.Event(), asyncio.Event()

    class Speaker(SimulatedSpeaker):
        @asynccontextmanager
        async def session(self, robots):
            entered.set()
            await release.wait()
            yield

    # Restart without a camera, microphone observation or model call.
    store = MemoryStore(settings.memory_dir, ids)
    speaker = Speaker(confirm_playback=change != "unconfirmed")
    conversation = Conversation(settings, SimulatedChat(), speaker, memory=store)
    pet = PetController(
        settings, heads={r: SimulatedHead(r) for r in ids}, scene=None,
        conversation=conversation, memory=store,
    )
    pet.voice_monitor_ready = True
    state = pet.states[rid]
    try:
        state.enabled = True
        await pet._offer_due_timers()
        assert store.get_standing_intent(timer.id) == timer and not entered.is_set()
        wall[0] += 35
        state.enabled = False
        await pet._offer_due_timers()
        assert store.get_standing_intent(timer.id) == timer and not entered.is_set()
        state.enabled = True
        if change.endswith("_during_read"):
            read = conversation._run_tracked_memory_read

            async def interrupted_read(operation, *args, **kwargs):
                result = await read(operation, *args, **kwargs)
                assert result == timer
                if change == "turn_during_read":
                    pet.turn_states[rid].on_human_speech_onset()
                elif change == "quiet_during_read":
                    state.quiet_revision += 2
                else:
                    await conversation.stop()
                return result

            monkeypatch.setattr(conversation, "_run_tracked_memory_read", interrupted_read)
            release.set()
            await pet._offer_due_timers()
            await asyncio.gather(*pet._owned_task_meta)
            assert not speaker.spoken
            assert store.get_standing_intent(timer.id) == timer
            return
        await pet._offer_due_timers()
        async with asyncio.timeout(5):
            await entered.wait()
        assert store.get_standing_intent(timer.id).state == "claimed"
        if change == "new_turn":
            pet.turn_states[rid].on_human_speech_onset()
        elif change == "quiet_cycle":
            state.quiet_revision += 2
        elif change == "canceled":
            assert store.cancel_standing_intent(rid, timer.id)
        elif change == "stop":
            await conversation.stop()
        elif change == "forgotten":
            assert store.forget_linked_context(rid, event_ids=("request",))["intents_removed"] == 1
        elif change == "expired":
            wall[0] += 25
        elif change == "clock_rollback":
            wall[0] -= 20
        release.set()
        await asyncio.gather(*[
            task for task, owner in pet._owned_task_meta.items()
            if owner == (rid, "standing_intent")
        ])
        reopened = MemoryStore(settings.memory_dir, ids)
        current = reopened.get_standing_intent(timer.id)
        if change in ("none", "unconfirmed"):
            assert speaker.spoken == [(rid, "Time for tea.")]
            assert current.state == ("delivered" if change == "none" else "ambiguous")
            assert reopened.due_timer(rid) is None
        else:
            assert not speaker.spoken
            if change == "forgotten":
                assert current is None
            else:
                assert current.state == ("canceled" if change == "canceled" else "armed")
    finally:
        release.set()
        await pet.close()


@pytest.mark.parametrize("case", [
    "spoken", "typed", "no-playback", "other-pet", "other-session", "other-address",
    "stop", "quiet", "cancel", "unrelated", "forgotten", "outage", "late-quiet",
    "expired", "remote", "two-delays", "uncertain", "not-directed", "not-asked",
    "forgotten-during-answer", "spoken-without-initial-tool", "bystander", "question",
    "cancelled-answer", "privacy", "conflicting", "no-task", "calendar", "no-voice-to-text",
    "receipt-fault", "single-receipt",
])
async def test_only_the_next_direct_timer_answer_completes_the_request(settings, monkeypatch, case):
    ids = [r.id for r in settings.robots]
    rid, other = ids
    store = MemoryStore(settings.memory_dir, ids)
    class Speaker(SimulatedSpeaker):
        checked = set()

        def last_playback_confirmed_for(self, robot_id, *, utterance_id=None):
            if case == "receipt-fault" or (
                case == "single-receipt" and utterance_id in self.checked
            ):
                raise RuntimeError("receipt unavailable")
            self.checked.add(utterance_id)
            return super().last_playback_confirmed_for(robot_id, utterance_id=utterance_id)

    speaker = Speaker(confirm_playback=case != "no-playback")
    chat = SimulatedChat()
    conversation = Conversation(settings, chat, speaker, memory=store)
    pet = PetController(
        settings, heads={r: SimulatedHead(r) for r in ids}, scene=None,
        conversation=conversation, memory=store,
    )
    current = True

    async def submit(text, event, *, robot=rid, model=chat, directed=True):
        voice = case != "typed" and (event == "request" or case != "no-voice-to-text")
        gen = pet.turn_states[robot].on_human_speech_onset().value if voice else 0
        return await pet.run_brain_turn(
            robot, InteractionTurn(
                robot, gen, "human", text, is_directed=directed, source_event_id=event,
            ), chat=model, session_valid=(lambda: current) if voice else None,
        )

    class Proposal:
        async def decide(self, context, tools, *, turn_generation):
            if case == "late-quiet":
                pet.states[rid].quiet_revision += 2
            if case == "forgotten-during-answer":
                pet.retire_forgotten_turns(rid, ["request"])
            if context.get("tool_results"):
                return BrainDecision(action="speak", text="Done.")
            return BrainDecision(action="tool", tool_calls=(ToolCall("r", "remind", {
                "trigger_query": "model guess", "message": "Wrong.", "scope": "shared",
                "due_at": 1, "identity_uncertain": case == "uncertain",
                "bystander_present": case == "bystander",
            }, turn_generation),))

    try:
        initial = chat
        if case in ("spoken-without-initial-tool", "not-asked"):
            initial = SimulatedChat(decisions=[BrainDecision(
                action="silence" if case == "not-asked" else "speak", text="How long?",
            )])
        request = {
            "privacy": "in a bit to stir the tea, don't remember this.",
            "conflicting": "in five minutes to stir the tea in two minutes.",
            "no-task": "in a bit.",
            "calendar": "to stir the tea tomorrow.",
        }.get(case, "in a bit to stir the tea.")
        question = await submit(f"Hey Pip, remind me {request}", "request", model=initial)
        if case != "not-asked":
            assert "How long" in question.text
        assert not store.list_standing_intents(rid)
        answer = "Pip, in five minutes."
        if case == "stop":
            await conversation.stop()
        elif case == "quiet":
            await pet.set_quiet(rid, True)
            await pet.set_quiet(rid, False)
        elif case in ("cancel", "unrelated"):
            await submit("Never mind." if case == "cancel" else "Hello.", "intervening")
        elif case == "forgotten":
            pet.retire_forgotten_turns(rid, ["request"])
        elif case in ("outage", "cancelled-answer"):
            failure = asyncio.CancelledError if case == "cancelled-answer" else RuntimeError

            class Offline:
                async def decide(self, *_args, **_kwargs):
                    raise failure("provider unavailable")

            with pytest.raises(failure, match="provider unavailable"):
                await submit(answer, "failed", model=Offline())
        elif case == "other-session":
            current = False
            await submit(answer, "invalid")
            current = True
        elif case == "expired":
            monkeypatch.setattr(pet, "_observation_age_s", lambda *args, **kwargs: 3600)
        elif case == "remote":
            settings.model_endpoint_url = "https://example.invalid"
        elif case == "other-address":
            answer = "Dot, in five minutes."
        elif case == "question":
            answer = "In five minutes?"
        elif case == "two-delays":
            answer = "In five or ten minutes."
        robot = other if case == "other-pet" else rid
        start = len(speaker.spoken)
        result = await submit(
            answer, "answer", robot=robot, directed=case != "not-directed",
            model=chat if case == "spoken" else Proposal(),
        )
        if case in (
            "spoken", "typed", "spoken-without-initial-tool", "calendar", "single-receipt",
        ):
            assert result.tool_results[0]["data"]["created"]
            if case == "single-receipt":
                assert result.text == "Done." and speaker.spoken[start:] == [(rid, "Done.")]
            await submit(answer, "answer", model=Proposal())
            await submit(answer, "duplicate", model=Proposal())
            saved, = store.list_standing_intents(rid)
            assert saved.source_event_id == "request" and saved.scope == "private"
            assert saved.trigger_kind == "timer" and saved.due_at - saved.created_at == 300
            assert saved.message == "Remind you to stir the tea"
        else:
            assert not store.list_standing_intents(rid)
            assert not store.list_standing_intents(other)
            if case == "outage":
                row, = result.tool_results
                assert row["name"] == "remind" and row["ok"] and row["data"]["created"] is False
                # The same acknowledgment must not confirm an unsaved timer.
                observed = result.text == "Done.", (rid, "Done.") in speaker.spoken[start:]
                assert observed == (False, False), (result.text, speaker.spoken[start:])
    finally:
        await pet.close()


@pytest.mark.parametrize(("arguments", "saved"), [
    ({"op": "create", "trigger_kind": "timer", "message": "Stir the tea."}, True),
    ({"trigger_query": " ", "message": None}, True),
    ({"trigger_query": None}, True),
    ({"trigger_query": 77, "message": "Wrong type."}, False),
    ({"trigger_query": "x" * 241}, False),
    ({"unexpected": True}, False),
    ({"op": "update"}, False),
    ({"op": "cancel", "intent_id": "other"}, False),
    ({"op": "invented"}, False),
    ({"op": "create", "identity_uncertain": True}, False),
    ({"op": "create", "bystander_present": True}, False),
])
async def test_timer_reply_fills_only_missing_create_details(settings, arguments, saved):
    rid = settings.robots[0].id
    store = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
    speaker = SimulatedSpeaker(confirm_playback=True)
    claim = "Okay, I'll remind you in five minutes."
    model = SimulatedChat(decisions=[
        BrainDecision(action="speak", text="How long?"),
        BrainDecision(action="tool", tool_calls=(ToolCall("r", "remind", arguments),)),
        BrainDecision(action="speak", text=claim),
    ])
    pet = PetController(
        settings, heads={r.id: SimulatedHead(r.id) for r in settings.robots}, scene=None,
        conversation=Conversation(settings, model, speaker, memory=store), memory=store,
    )
    try:
        for event, text in (
            ("request", "Hey Pip, remind me in a bit to stir the tea."),
            ("answer", "In five minutes."),
        ):
            generation = pet.turn_states[rid].on_human_speech_onset().value
            result = await pet.run_brain_turn(
                rid, InteractionTurn(rid, generation, "human", text, is_directed=True,
                                     source_event_id=event), session_valid=lambda: True,
            )
        receipt, = result.tool_results
        assert bool(receipt.get("data", {}).get("created")) is saved
        assert (result.text == claim) is saved
        assert speaker.spoken[-1] == (rid, result.text)
        if saved:
            timer, = store.list_standing_intents(rid)
            assert timer.due_at - timer.created_at == 300 and timer.scope == "private"
            assert timer.message == "Remind you to stir the tea"
            assert timer.source_event_id == "request"
        else:
            assert not store.list_standing_intents(rid)
    finally:
        await pet.close()


@pytest.mark.parametrize("case", [
    "unconfirmed", "unrelated", "no-call", "unrelated-speech", "implicit", "refused",
    "complete-no-call", "complete-idea", "complete-timer",
])
async def test_duration_alone_cannot_promise_a_reminder(settings, case):
    rid = settings.robots[0].id
    store = MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
    speaker = SimulatedSpeaker(confirm_playback=case != "unconfirmed")
    claim = "Okay, I'll remind you in five minutes."
    if case in ("implicit", "refused"):
        claim = "I’ll let you know in five minutes."
    other = "Five minutes sounds like a good break."
    complete = case.startswith("complete-")
    sequence = [] if complete else [BrainDecision(action="speak", text="How long?")]
    words = (["Remind me in five minutes to stretch."] if complete
             else ["Hey Pip, remind me in a bit to stir the tea."])
    if case in ("unrelated", "unrelated-speech"):
        sequence.append(BrainDecision(action="speak", text="The sky is usually blue."))
        words.append("What color is the sky on a clear day?")
    if case in ("unconfirmed", "unrelated"):
        sequence.append(BrainDecision(action="tool", tool_calls=(
            ToolCall("bad", "remind", {"op": "create", "message": "Tea."}),
            ToolCall("guess", "remind", {"trigger_query": "tea", "message": "Tea."}),
        )))
    if case == "refused":
        sequence.append(BrainDecision(action="tool", tool_calls=(
            ToolCall("private", "remind", {"op": "create", "bystander_present": True}),
        )))
    if case == "complete-idea":
        sequence.append(BrainDecision(action="tool", tool_calls=(
            ToolCall("thought", "idea", {"op": "save", "summary": "Stretch break."}),
        )))
    if case == "complete-timer":
        sequence.append(BrainDecision(action="tool", tool_calls=(
            ToolCall("timer", "remind", {"trigger_query": "stretch", "message": "Stretch."}),
        )))
    if not complete:
        words.append("In five minutes.")
    sequence.append(BrainDecision(
        action="speak", text=other if case == "unrelated-speech" else claim,
    ))
    pet = PetController(
        settings, heads={r.id: SimulatedHead(r.id) for r in settings.robots}, scene=None,
        conversation=Conversation(
            settings, SimulatedChat(decisions=sequence), speaker, memory=store,
        ), memory=store,
    )
    try:
        for i, text in enumerate(words):
            gen = pet.turn_states[rid].on_human_speech_onset().value
            result = await pet.run_brain_turn(
                rid, InteractionTurn(rid, gen, "human", text, is_directed=True,
                                     source_event_id=f"turn{i}"), session_valid=lambda: True,
            )
        if case == "complete-timer":
            timer, = store.list_standing_intents(rid)
            assert timer.due_at - timer.created_at == 300
            assert result.text == claim and speaker.spoken == [(rid, claim)]
            return
        assert not store.list_standing_intents(rid)
        if case in ("unconfirmed", "unrelated"):
            invalid, denied = result.tool_results
            assert not invalid["ok"] and "trigger_query" in invalid["error"]
            assert denied["data"]["created"] is False
        if complete:
            if case == "complete-idea":
                receipt, = result.tool_results
                assert receipt["ok"] and receipt["data"]["kind"] == "temporary_idea"
            assert result.text != claim
        elif case == "unrelated-speech":
            assert result.text == other
        else:
            assert result.text != claim and "five minutes" in result.text.casefold()
            assert "tea" not in result.text.casefold()
        assert (rid, claim) not in speaker.spoken
    finally:
        await pet.close()


async def test_directed_timer_tool_uses_spoken_delay_and_supports_an_explicit_edit(settings):
    rid = settings.robots[0].id
    ids = [r.id for r in settings.robots]
    store = MemoryStore(settings.memory_dir, ids)
    pet = PetController(
        settings, heads={r: SimulatedHead(r) for r in ids}, scene=None, memory=store,
        conversation=Conversation(settings, SimulatedChat(), SimulatedSpeaker(), memory=store),
    )

    async def invoke(words, args):
        turns = pet.turn_states[rid]
        turns.on_human_speech_onset()
        gen = turns.generation
        turn = InteractionTurn(rid, gen, "human", words, is_directed=True)
        result, = await pet._build_active_tool_registry(rid).execute_batch(
            [ToolCall("rem", "remind", args, gen)], turn, turns,
            endpoint_url=settings.model_endpoint_url, motion_ready=False,
        )
        assert result.ok
        return result.data

    try:
        args = {"trigger_kind": "timer", "trigger_query": "tea", "message": "Tea.", "due_at": 1}
        refused = await invoke("Remind me in a bit to pour tea", args)
        assert not refused["created"] and "How long" in refused["clarification"]
        assert not store.list_standing_intents(rid)
        saved = await invoke("Remind me in 5 minutes to pour tea", args)
        timer = store.get_standing_intent(saved["intent_id"])
        assert timer.due_at == timer.created_at + 300
        assert timer.message == "Remind you to pour tea"
        for role in ("initiative", "observation"):
            assert not build_working_context(pet, rid, role=role).get("standing_intents")
        listing = await invoke("List reminders", {"op": "list"})
        assert listing["reminders"][0]["due_at"] == timer.due_at
        edited = await invoke("Change the tea reminder", {
            "op": "update", "intent_id": timer.id, "due_at": timer.due_at + 60,
        })
        assert edited["updated"]
        assert store.get_standing_intent(timer.id).due_at == timer.created_at + 360
    finally:
        await pet.close()


@pytest.mark.parametrize(
    "kind,source,camera,allowed",
    [
        ("scene", "virtual", True, {"virtual"}),
        ("touch_tap", "virtual", False, {"virtual"}),
        ("scene", None, True, {"observation", "visual", "camera", "object_seen"}),
        ("key", None, True, {"observation", "visual", "camera", "object_seen", "key"}),
        ("touch_tap", None, False, {"observation", "touch_tap"}),
        ("whistle", EXTERNAL_SOUND_REPORT, False, {"observation", "sound", "whistle"}),
        ("whistle", None, False, set()),
        ("whistle", EXTERNAL_SOUND_REPORT, True, set()),
        ("scene", EXTERNAL_SOUND_REPORT, False, set()),
        ("scene", "unknown", True, set()),
        ("virtual", None, True, set()),
        ("scene", ..., True, set()),
        ("scene", None, False, set()),
    ],
)
def test_automatic_source_at_insert_and_claim(tmp_path, kind, source, camera, allowed):
    rid, summary = "robot-01", "Red keys"
    store = MemoryStore(tmp_path, [rid])
    intents = [
        store.create_standing_intent(rid, trigger, "keys", "Pack them.")
        for trigger in (
            "observation", "virtual", "visual", "camera", "object_seen",
            "touch_tap", "sound", "whistle", "sound_clap", "key",
        )
    ]
    intents.append(store.create_standing_intent(rid, "timer", "keys", "Pack them.", due_at=1))
    receipt = store.remember_observation(
        rid, "cue", summary, kind=kind, cue_source=source, observed_at=123,
        camera_provenance=CameraProvenance(123, 124) if camera else None,
        discovery_subject=summary if camera else None,
    )
    assert receipt is not None
    # Try every claim, even those the automatic matcher should never schedule.
    # The database owns the actual trigger, not a caller's copy.
    reopened = MemoryStore(tmp_path, [rid])
    for intent in intents:
        candidate = intent if intent.trigger_kind in allowed else replace(
            intent, trigger_kind="observation",
        )
        claim = reopened.claim_standing_intent(candidate, "attempt", source=("cue", summary))
        assert (claim is not None) == (intent.trigger_kind in allowed), intent.trigger_kind
    assert {intent.trigger_kind for intent in receipt.matched_intents} == allowed


@pytest.mark.parametrize("missing_column", ["reminder_source", "discovery_subject"])
def test_preexisting_camera_memory_has_no_automatic_reminder_authority(tmp_path, missing_column):
    rid, summary = "robot-01", "Red keys"
    store = MemoryStore(tmp_path, [rid])
    intent = store.create_standing_intent(rid, "visual", "keys", "Pack them.")
    assert store.remember_observation(
        rid, "old", summary, kind="scene", observed_at=123,
        camera_provenance=CameraProvenance(123, 124), cue_source=None, discovery_subject=summary,
    )
    with store._connect(rid) as db:
        db.execute(f"ALTER TABLE memories DROP COLUMN {missing_column}")
    reopened = MemoryStore(tmp_path, [rid])
    assert reopened.get_episode(rid, "old").summary == summary
    assert reopened.get_camera_provenance(rid, "old") == CameraProvenance(123, 124)
    assert reopened.claim_standing_intent(intent, "missing", source=None) is None
    assert reopened.claim_standing_intent(intent, "old-claim", source=("old", summary)) is None
    receipt = reopened.remember_observation(
        rid, "new", summary, kind="scene", observed_at=125,
        camera_provenance=CameraProvenance(125, 126), cue_source=None,
        discovery_subject=summary,
    )
    assert receipt.matched_intents == (intent,)
    assert reopened.claim_standing_intent(intent, "fresh-claim", source=("new", summary))


def test_standing_intent_cas_lifecycle_and_ambiguous_reopen(tmp_path):
    root = tmp_path / "memory"
    t0 = 1_700_000_000.0
    store = MemoryStore(root, ["robot-01"])

    # armed -> claimed -> delivered (second claim while claimed or after delivered returns None)
    intent = store.create_standing_intent(
        "robot-01",
        "object_seen",
        "red keys",
        "Remind me where I left the red keys",
        deadline_at=t0 + 600.0,
        source_event_id="evt_keys_1",
        now=t0,
    )
    source = seed_witness(store, intent.robot_id, "red keys on desk")
    assert intent.state == "armed" and intent.revision == 1
    assert store.update_standing_intent(intent.robot_id, intent.id) == intent
    # Re-authorizing the same text at the same wall time still retires the older snapshot.
    edited = store.update_standing_intent(
        intent.robot_id, intent.id, message=intent.message, now=t0,
    )
    assert edited is not None and edited.revision == 2 and edited.updated_at == t0
    assert store.claim_standing_intent(intent, "stale-edit", source=source, now=t0) is None

    claimed = store.claim_standing_intent(edited, "att-1", source=source, now=t0 + 5.0)
    assert claimed is not None and claimed.state == "claimed" and claimed.revision == 3
    assert store.claim_standing_intent(edited, "att-2", source=source, now=t0 + 6.0) is None

    # Pre-floor rollback: claimed -> armed (wrong attempt_id fails).
    assert store.release_standing_intent_claim(
        replace(claimed, attempt_id="att-wrong"), now=t0 + 7.0,
    ) is None
    rolled_back = store.release_standing_intent_claim(claimed, now=t0 + 8.0)
    assert rolled_back is not None and rolled_back.state == "armed" and rolled_back.revision == 4
    assert store.claim_standing_intent(
        edited, "stale-released", source=source, now=t0 + 8.0,
    ) is None
    reclaimed = store.claim_standing_intent(rolled_back, "att-3", source=source, now=t0 + 9.0)
    assert reclaimed is not None and reclaimed.state == "claimed" and reclaimed.revision == 5
    assert store.mark_standing_intent_delivered(claimed, now=t0 + 9.0) is None
    delivered = store.mark_standing_intent_delivered(reclaimed, now=t0 + 10.0)
    assert delivered is not None and delivered.state == "delivered" and delivered.revision == 6
    assert store.claim_standing_intent(rolled_back, "att-4", source=source, now=t0 + 11.0) is None
    # Cannot cancel delivered intent.
    assert store.cancel_standing_intent(intent.robot_id, intent.id, now=t0 + 12.0) is None
    assert store.get_standing_intent(intent.id) == delivered

    # Ambiguous delivery survives SQLite reopen; check-in succeeds at most once.
    amb = store.create_standing_intent(
        "robot-01", "observation", "tea", "Did you grab the tea?", now=t0,
    )
    tea_source = seed_witness(store, amb.robot_id, "tea by the mug")
    claim = store.claim_standing_intent(amb, "att-amb", source=tea_source, now=t0 + 1.0)
    assert claim is not None
    marked = store.mark_standing_intent_ambiguous(claim, now=t0 + 2.0)
    assert marked is not None and marked.state == "ambiguous" and marked.revision == 3

    reopened = MemoryStore(root, ["robot-01"])
    persisted = reopened.get_standing_intent(amb.id)
    assert persisted == marked
    assert reopened.reserve_standing_intent_checkin(persisted, now=t0 + 20.0) is not None
    reserved = reopened.get_standing_intent(amb.id)
    assert reserved is not None and reserved.revision == 4 and reserved.checkin_count == 1
    assert reopened.reserve_standing_intent_checkin(persisted, now=t0 + 21.0) is None
    assert reopened.get_standing_intent(amb.id) == reserved

    # cancel_standing_intent is terminal.
    canc = reopened.create_standing_intent(
        "robot-01", "timer", "water", "Drink water", due_at=t0 + 2.0, now=t0,
    )
    canceled = reopened.cancel_standing_intent(canc.robot_id, canc.id, now=t0 + 1.0)
    assert canceled is not None and canceled.state == "canceled" and canceled.revision == 2
    canceled_source = seed_witness(reopened, canc.robot_id, "water on desk")
    assert reopened.claim_standing_intent(
        canc, "att-c", source=canceled_source, now=t0 + 2.0,
    ) is None

    # expire_due_intents marks overdue armed -> expired.
    due = reopened.create_standing_intent(
        "robot-01", "timer", "stretches", "Stretch break",
        due_at=t0 + 20, deadline_at=t0 + 30.0, now=t0,
    )
    assert reopened.expire_due_intents("robot-01", now=t0 + 29.0) == 0
    assert reopened.get_standing_intent(due.id) == due
    assert reopened.expire_due_intents("robot-01", now=t0 + 30.0) == 1
    expired = reopened.get_standing_intent(due.id)
    assert expired is not None and expired.state == "expired" and expired.revision == 2
    assert reopened.expire_due_intents("robot-01", now=t0 + 31.0) == 0
    assert reopened.get_standing_intent(due.id) == expired


def test_exact_claim_and_settlement_stay_with_same_pet_and_attempt(tmp_path):
    store = MemoryStore(tmp_path / "memory", ["robot-01", "robot-02"])
    stamp = 123.0
    # Even an explicit internal ID collision must not move another robot's row.
    first = store.create_standing_intent(
        "robot-01", "observation", "keys", "First pet", intent_id="same", now=stamp,
    )
    second = store.create_standing_intent(
        "robot-02", "observation", "keys", "Second pet", intent_id="same",
        max_deliveries=2, now=stamp,
    )
    source = seed_witness(store, second.robot_id, "keys on desk")
    claim = store.claim_standing_intent(second, "first-attempt", source=source, now=stamp)
    assert claim is not None and claim.robot_id == second.robot_id and claim.revision == 2
    rolled_back = store.release_standing_intent_claim(claim, now=stamp)
    assert rolled_back is not None and rolled_back.revision == 3
    assert store.claim_standing_intent(second, "stale-match", source=source, now=stamp) is None
    assert store.list_standing_intents(first.robot_id) == [first]

    new_claim = store.claim_standing_intent(rolled_back, "next-attempt", source=source, now=stamp)
    assert new_claim is not None and new_claim.revision == 4
    assert store.mark_standing_intent_ambiguous(claim, now=stamp) is None
    rearmed = store.mark_standing_intent_delivered(new_claim, now=stamp)
    assert rearmed is not None and rearmed.state == "armed"
    assert rearmed.revision == 5 and rearmed.delivery_count == 1
    assert store.mark_standing_intent_delivered(new_claim, now=stamp) is None
    final_claim = store.claim_standing_intent(rearmed, "final-attempt", source=source, now=stamp)
    assert final_claim is not None
    finished = store.mark_standing_intent_delivered(final_claim, now=stamp)
    assert finished is not None and finished.state == "delivered"
    assert finished.revision == 7 and finished.delivery_count == 2
    assert store.list_standing_intents(second.robot_id) == [finished]
    assert store.list_standing_intents(first.robot_id) == [first]


def test_short_lived_ideas_persist_expire_dismiss_without_hardware_permission(tmp_path):
    root = tmp_path / "memory"
    t0 = 1_700_000_000.0
    store = MemoryStore(root, ["robot-01"])

    idea_keep = store.save_idea(
        "robot-01",
        "Check if mug moved near monitor",
        context_tags=("desk", "mug"),
        expires_at=t0 + 600.0,
        source_event_id="evt_mug_1",
        now=t0,
    )
    idea_dismiss = store.save_idea(
        "robot-01",
        "Mention battery once idle",
        context_tags=("battery",),
        expires_at=t0 + 600.0,
        now=t0,
    )
    assert not hasattr(idea_keep, "motor_authorized")
    assert not hasattr(idea_keep, "pickup_authorized")

    # Persists across SQLite reopen.
    reopened = MemoryStore(root, ["robot-01"])
    active = reopened.list_active_ideas("robot-01", now=t0 + 10.0)
    assert {item.id for item in active} == {idea_keep.id, idea_dismiss.id}

    dismissed = reopened.dismiss_idea(idea_dismiss.id, now=t0 + 20.0)
    assert dismissed is not None and dismissed.state == "dismissed"
    assert reopened.dismiss_idea(idea_dismiss.id, now=t0 + 21.0) is None
    assert [i.id for i in reopened.list_active_ideas("robot-01", now=t0 + 22.0)] == [idea_keep.id]

    assert reopened.expire_ideas("robot-01", now=t0 + 600.0) == 1
    assert reopened.list_active_ideas("robot-01", now=t0 + 601.0) == []


def test_actr_petrov_ranking_numbered_locations_tombstone_and_linked_forgetting(
    tmp_path, monkeypatch,
):
    root = tmp_path / "memory"
    now = 1_700_000_000.0
    day = 86_400.0
    monkeypatch.setattr("desk_robot.memory.time.time", lambda: now)

    # Pure math check: recurring 20-day habit outscores equal-age or 6-day 1-off sighting.
    habit_score = petrov_base_level_activation(
        created_at=now - 20 * day,
        last_access_at=now - 1 * day,
        access_count=20,
        now=now,
    )
    oneoff_score = petrov_base_level_activation(
        created_at=now - 6 * day,
        last_access_at=now - 6 * day,
        access_count=1,
        now=now,
    )
    assert habit_score > oneoff_score

    # End-to-end SQLite search ranking check with equal BM25 summary relevance.
    store = MemoryStore(root, ["robot-01"])
    assert store.remember(
        "robot-01", "evt_habit", "Keys sit beside the brass coaster on the desk",
        kind="vision_event", source_robot="robot-01", witnessed=True,
        observed_at=now - 20 * day, confidence=0.8,
    )
    assert store.remember(
        "robot-01", "evt_oneoff", "Keys sit beside the brass coaster on the desk",
        kind="vision_event", source_robot="robot-01", witnessed=True,
        observed_at=now - 6 * day, confidence=0.8,
    )
    with store._connect("robot-01") as db:
        db.execute(
            "UPDATE memories SET last_access_at=?, access_count=? WHERE event_id='evt_habit'",
            (now - 1 * day, 20),
        )
        db.execute(
            "UPDATE memories SET last_access_at=?, access_count=1 WHERE event_id='evt_oneoff'",
            (now - 6 * day,),
        )
    ranked = store.search("robot-01", "keys brass coaster desk", limit=2)
    assert [m.event_id for m in ranked] == ["evt_habit", "evt_oneoff"]

    # Numbered locations remain exact: drawer 1 must never match drawer 10.
    assert store.remember(
        "robot-01", "evt_d1", "Spare cable stored inside drawer 1",
        kind="vision_event", source_robot="robot-01", witnessed=True,
        observed_at=now - 60,
    )
    assert store.remember(
        "robot-01", "evt_d10", "Spare cable stored inside drawer 10",
        kind="vision_event", source_robot="robot-01", witnessed=True,
        observed_at=now - 30,
    )
    d1 = store.search("robot-01", "drawer 1", limit=5)
    d10 = store.search("robot-01", "drawer 10", limit=5)
    assert [m.event_id for m in d1] == ["evt_d1"]
    assert [m.event_id for m in d10] == ["evt_d10"]

    # Tombstone blocks late replay and linked writes for a forgotten event_id.
    assert store.forget_episode("robot-01", "evt_d1") is True
    assert store.remember(
        "robot-01", "evt_d1", "Late replayed drawer 1 cable",
        kind="vision_event", source_robot="robot-01", witnessed=True,
        observed_at=now,
    ) is False
    assert store.get_episode("robot-01", "evt_d1") is None
    with pytest.raises(ValueError, match="forgotten"):
        store.save_idea("robot-01", "Late idea", source_event_id="evt_d1", now=now)
    with pytest.raises(ValueError, match="forgotten"):
        store.create_standing_intent(
            "robot-01", "reminder", "cable", "Late reminder",
            source_event_id="evt_d1", now=now,
        )
    with pytest.raises(ValueError, match="forgotten"):
        store.record_outcome(
            "robot-01", event_id="evt_d1", chosen_action="recall", outcome="answered",
            cue="late cue", now=now,
        )

    # Linked forgetting purges ideas, standing intents, projects, and outcome cues/feedback.
    store.save_idea(
        "robot-01", "Follow up on drawer 1", source_event_id="evt_linked_1", now=now,
    )
    store.create_standing_intent(
        "robot-01", "reminder", "cable", "Check drawer 1 cable",
        source_event_id="evt_linked_1", now=now,
    )
    store.create_project(
        "robot-01", "Cable game", "Track drawer cables",
        source_event_id="evt_linked_1", now=now,
    )
    store.record_outcome(
        "robot-01",
        event_id="evt_linked_1",
        chosen_action="recall",
        outcome="answered",
        cue="drawer 1 cable",
        now=now,
    )
    store.attach_outcome_feedback("robot-01", "evt_linked_1", "wrong drawer")
    purged = store.forget_linked_context("robot-01", event_ids=("evt_linked_1",))
    assert purged == {
        "ideas_deleted": 1,
        "intents_removed": 1,
        "projects_deleted": 1,
        "outcomes_cleared": 1,
    }
    assert store.list_active_ideas("robot-01", now=now) == []
    assert store.list_standing_intents("robot-01") == []
    assert store.list_projects("robot-01") == []
    outcomes = store.list_outcomes("robot-01", since_days=7.0, now=now)
    assert len(outcomes) == 1
    assert outcomes[0].cue == ""
    assert outcomes[0].feedback is None


@pytest.mark.parametrize("op", ["cancel", "update"])
def test_delayed_reminder_mutation_cannot_replace_a_newer_owner_edit(tmp_path, op):
    rid = "robot-01"
    reader = MemoryStore(tmp_path, [rid])
    owner = MemoryStore(tmp_path, [rid])
    saved = reader.create_standing_intent(rid, "visual", "keys", "Take keys.", now=100)
    newer = owner.update_standing_intent(rid, saved.id, message="Take green keys.", now=101)
    assert newer.revision == saved.revision + 1
    action = reader.cancel_standing_intent if op == "cancel" else reader.update_standing_intent
    fields = {} if op == "cancel" else {"message": "Take red keys."}
    assert action(rid, saved.id, now=102, expected_revision=saved.revision, **fields) is None
    assert owner.get_standing_intent(saved.id) == newer
    result = action(rid, saved.id, now=103, expected_revision=newer.revision, **fields)
    assert result.revision == newer.revision + 1
    assert result.state == ("canceled" if op == "cancel" else "armed")


@pytest.mark.parametrize("source,kind", [("virtual", "virtual"), (None, "visual")])
def test_discovery_vocabulary_stays_with_its_camera_on_reopen(tmp_path, source, kind):
    rid = "robot-01"
    caption = "Visible shapes changed by the blue mug. Newly visible red key."
    store = MemoryStore(tmp_path, [rid])
    items = {
        query: store.create_standing_intent(rid, kind, query, "Pack it.")
        for query in ("red key", "red keys", "red shapes", "shapes changed", "blue key", "mug")
    }
    event = store.remember_observation(
        rid, "sighting", caption, kind="object", observed_at=123, cue_source=source,
        camera_provenance=CameraProvenance(123, 124), discovery_subject="red key",
    )
    expected = {"red key"}
    if source == "virtual":
        expected.update({"red keys", "red shapes", "shapes changed"})
    assert {item.trigger_query for item in event.matched_intents} == expected
    reopened = MemoryStore(tmp_path, [rid])
    for query, item in items.items():
        claim = reopened.claim_standing_intent(item, "attempt", source=("sighting", caption))
        assert (claim is not None) == (query in expected), query


@pytest.mark.parametrize("forget", [False, True], ids=["evict-only", "owner-forget"])
async def test_evicted_request_timer_delivery_after_reopen(settings, monkeypatch, forget):
    from test_memory_retention_status import record

    ids = [r.id for r in settings.robots]
    rid = ids[0]
    wall = [1_800_000_000.0]
    monkeypatch.setattr(time, "time", lambda: wall[0])
    db = MemoryStore(settings.memory_dir, ids)
    assert db.remember(
        rid, "tea-request", "Remind me to drain tea.", kind="heard_human",
        source_robot=rid, witnessed=True, observed_at=wall[0] - 1000,
    )
    tea = db.create_standing_intent(
        rid, "timer", "tea", "Drain tea.", due_at=wall[0] + 20, source_event_id="tea-request",
    )
    other = db.create_standing_intent(
        rid, "timer", "plant", "Water the plant.", due_at=wall[0] + 40, source_event_id="plant",
    )
    for i in range(249):
        assert record(db, rid, f"later_{i}", wall[0] - 500 + i)
    assert db.count(rid) == 250 and db.get_episode(rid, "tea-request") is not None
    assert record(db, rid, "later_249", wall[0] - 251)
    assert db.count(rid) == 250 and db.get_episode(rid, "tea-request") is None
    assert db.get_standing_intent(tea.id) == tea
    if forget:
        # The episode row is already absent; Forget still retires linked context.
        assert db.forget_episode(rid, "tea-request") is False

    db = MemoryStore(settings.memory_dir, ids)
    assert db.event_replay_fenced(rid, "tea-request") is forget
    assert db.get_standing_intent(tea.id) == (None if forget else tea)
    speaker = SimulatedSpeaker(confirm_playback=True)
    pet = PetController(
        settings, heads={r: SimulatedHead(r) for r in ids}, scene=None,
        conversation=Conversation(settings, SimulatedChat(), speaker, memory=db), memory=db,
    )
    pet.voice_monitor_ready = True
    pet.states[rid].enabled = True
    try:
        for elapsed in (0, 20, 0, 20, 0):
            wall[0] += elapsed
            await pet._offer_due_timers()
            await asyncio.gather(*[
                task for task, (robot, kind) in pet._owned_task_meta.items()
                if robot == rid and kind in ("standing_floor", "standing_intent")
            ])
            expected = [] if forget or wall[0] < tea.due_at else [(rid, tea.message)]
            if wall[0] >= other.due_at:
                expected.append((rid, other.message))
            assert speaker.spoken == expected
    finally:
        await pet.close()
    db = MemoryStore(settings.memory_dir, ids)
    saved = db.get_standing_intent(tea.id)
    if forget:
        assert saved is None
    else:
        assert (saved.state, saved.delivery_count) == ("delivered", 1)
    independent = db.get_standing_intent(other.id)
    assert (independent.state, independent.delivery_count) == ("delivered", 1)
    assert db.due_timer(rid) is None
