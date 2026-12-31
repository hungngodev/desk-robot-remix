"""Ambiguous check-in allowance is refundable only before the existing speaker handoff."""

from __future__ import annotations

import asyncio
import json
import time
import wave
from dataclasses import replace
from io import BytesIO
from threading import Event
from unittest.mock import Mock

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.memory import MemoryStore
from desk_robot.memory_worker import MemoryWriteBackpressure
from desk_robot.pet_brain import host_stopped
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
from standing_cue_fixture import match_stored_standing_cue, seed_witness
from test_phase7_virtual_sessions import (
    _csrf_from_ui,
    _make_settings,
    _open_app,
    _set_env_tokens,
)


async def until(probe):
    async with asyncio.timeout(5):
        while not (result := await probe()):
            await asyncio.sleep(0)
        return result


@pytest.mark.parametrize("disposition", [
    "quiet_before_floor", "delivered", "quiet_before_take", "quiet_after_take",
])
async def test_authorized_checkin_disposition(tmp_path, monkeypatch, disposition):
    op, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = True
    rid = settings.robots[0].id
    wav = BytesIO()
    with wave.open(wav, "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", ""))
        output.writeframes(bytes(320))
    synthesized = []
    reminder = "Pack the wrench."
    reply = "The desk is ready."
    checkin = "Did you catch my earlier reminder?"

    def provider(request):
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={
                "message": {"content": json.dumps({"action": "speak", "text": reply})},
            })
        assert request.url.path == "/v1/audio/speech"
        synthesized.append(json.loads(request.content)["input"])
        return httpx.Response(200, content=wav.getvalue())

    async with (
        _open_app(create_app(settings)) as (rt, client),
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as mock,
    ):
        rt.conversation.chat.client = mock
        rt.conversation.speaker.client = mock
        speaker = rt.conversation.speaker
        speaker.output = Mock()
        rt.pet._last_housekeeping_at[rid] = time.monotonic()
        csrf = _csrf_from_ui((await client.get("/ui")).text)
        api = f"/ui/api/pet/{rid}"
        headers = {"X-Desk-Robot-UI-CSRF": csrf}
        auth = {"Authorization": f"Bearer {op}"}
        tasks = set()

        def start(coro):
            task = asyncio.create_task(coro)
            tasks.add(task)
            return task

        async def post(route, body):
            response = await client.post(api + route, headers=headers, json=body)
            assert response.status_code == 200, response.text
            return response

        async def key(excluding=None):
            current = speaker.playback_key(rid)
            return current if current != excluding else None

        async def healthy():
            state = rt.pet.states[rid]
            return (state.last_safety_fault, state.last_safety_ready) == ("none", True)

        async def acknowledge(clip, played):
            assert speaker.take_audio(rid, clip, "mac")
            assert speaker.finish_playback(rid, clip, "mac", played)

        await until(healthy)
        created = await client.post(f"/v1/pet/{rid}/reminders", headers=auth, json={
            "trigger_kind": "virtual", "trigger_query": "silver wrench",
            "message": reminder, "max_deliveries": 2,
        })
        assert created.status_code == 200, created.text
        intent_id = created.json()["id"]

        def saved():
            return rt.memory.get_standing_intent(intent_id)

        async def count_reserved():
            return saved().checkin_count == 1

        async def set_quiet(quiet):
            response = await post("/quiet", {"quiet": quiet})
            assert response.json()["quiet"] is quiet

        initial = start(match_stored_standing_cue(
            rt.pet, rid, "silver wrench", cue_source="virtual",
        ))
        try:
            await acknowledge(await until(key), False)
            assert await asyncio.wait_for(initial, 5) == []
            original = saved()
            assert original.state == "ambiguous" and original.checkin_count == 0
            if disposition in ("quiet_before_floor", "delivered"):
                blocker = start(post("/turn", {
                    "text": "Tell me about the desk.", "event_id": "checkin_wait_turn",
                }))
                second = await until(key)
                assert rt.conversation.session_lock.locked()
            else:
                blocker = None
            asking = start(rt.pet.check_ambiguous_standing_intents(rid))
            await until(count_reserved)
            if disposition == "quiet_before_floor":
                assert synthesized == [reminder, reply]
                await set_quiet(True)
                assert await asyncio.wait_for(asking, 5) == []
                assert synthesized == [reminder, reply]
                if blocker is not None:
                    await asyncio.wait_for(blocker, 5)
                assert saved().checkin_count == 0
                assert saved().attempt_id == original.attempt_id
                await set_quiet(False)
                assert not host_stopped(rt.pet, rid)
                await until(healthy)
                # The original reminder remains ambiguous, not rearmed.
                assert await match_stored_standing_cue(
                    rt.pet, rid, "silver wrench", cue_source="virtual",
                ) == []
                later = start(rt.pet.check_ambiguous_standing_intents(rid))
                await acknowledge(await until(key), True)
                assert await asyncio.wait_for(later, 5) == [intent_id]
                assert synthesized == [reminder, reply, checkin]
            elif disposition == "delivered":
                await acknowledge(second, True)
                await acknowledge(await until(lambda: key(second)), True)
                assert await asyncio.wait_for(asking, 5) == [intent_id]
                assert synthesized == [reminder, reply, checkin]
                if blocker is not None:
                    await asyncio.wait_for(blocker, 5)
            else:
                # Key publication is not a transfer; the actual client's
                # ownership of the bytes is the first possible handoff.
                clip = await until(key)
                assert synthesized == [reminder, checkin]
                if disposition == "quiet_after_take":
                    assert speaker.take_audio(rid, clip, "mac")
                await set_quiet(True)
                assert await asyncio.wait_for(asking, 5) == []
                assert not speaker.finish_playback(rid, clip, "mac", True)
                assert saved().checkin_count == (disposition == "quiet_after_take")
                await set_quiet(False)
                await until(healthy)
                if disposition == "quiet_before_take":
                    later = start(rt.pet.check_ambiguous_standing_intents(rid))
                    await acknowledge(await until(key), True)
                    assert await asyncio.wait_for(later, 5) == [intent_id]
                    assert synthesized == [reminder, checkin, checkin]
            assert saved().state == "ambiguous"
            assert saved().attempt_id == original.attempt_id
            assert saved().checkin_count == 1
            assert await rt.pet.check_ambiguous_standing_intents(rid) == []
            assert await key() is None
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


def ambiguous(store, robot_id, *, intent_id=None, attempt_id="attempt-a", stamp=123.0,
              source_event_id=None):
    intent = store.create_standing_intent(
        robot_id, "observation", "keys", "Pack the keys", intent_id=intent_id, now=stamp,
        source_event_id=source_event_id,
    )
    source = seed_witness(store, robot_id, "keys on desk")
    claimed = store.claim_standing_intent(intent, attempt_id, source=source, now=stamp)
    assert claimed is not None
    return store.mark_standing_intent_ambiguous(claimed, now=stamp)


def test_refund_capabilities_are_consumed_even_with_identical_wall_stamps(tmp_path):
    memory = MemoryStore(tmp_path / "memory", ["robot-01", "robot-02"])
    rid = "robot-01"
    intent = ambiguous(memory, rid)
    reservation = memory.reserve_standing_intent_checkin(intent, now=123.0)
    assert reservation
    assert reservation.intent == memory.get_standing_intent(intent.id)
    take = reservation.take_refund
    write = take(123.0)
    assert write and write()
    restored = memory.get_standing_intent(intent.id)
    assert restored is not None and restored.checkin_count == 0
    assert restored.revision == intent.revision + 2
    # Both old capability and already-run write are forever consumed, even
    # if the next exact reservation has the same wall stamp and attempt id.
    assert memory.reserve_standing_intent_checkin(intent, now=123.0) is None
    again = memory.reserve_standing_intent_checkin(restored, now=123.0)
    assert again
    assert take(123.0) is None
    assert write() is False
    assert memory.get_standing_intent(intent.id).checkin_count == 1
    latest = again.take_refund(123.0)
    assert latest and latest()
    assert memory.get_standing_intent(intent.id).checkin_count == 0


@pytest.mark.parametrize(
    "retirement", ["edit", "same_clock_edit", "cancel", "forget", "new_attempt"],
)
def test_refund_miss_cannot_mutate_another_owner(tmp_path, retirement):
    memory = MemoryStore(tmp_path / "memory", ["robot-01", "robot-02"])
    rid = "robot-01"
    intent = ambiguous(memory, rid, source_event_id="cue-a")
    peer = ambiguous(memory, "robot-02", attempt_id="peer-attempt")
    assert memory.reserve_standing_intent_checkin(peer, now=123.0)
    reservation = memory.reserve_standing_intent_checkin(intent, now=123.0)
    assert reservation
    assert reservation.intent == memory.get_standing_intent(intent.id)
    take = reservation.take_refund
    write = take(123.0)
    assert write
    if retirement in ("edit", "same_clock_edit"):
        at = 123.0 if retirement == "same_clock_edit" else 124.0
        assert memory.update_standing_intent(rid, intent.id, message="New text", now=at)
    if retirement == "cancel":
        assert memory.cancel_standing_intent(rid, intent.id, now=123.0)
    if retirement in ("forget", "new_attempt"):
        memory.forget_linked_context(rid, event_ids=("cue-a",))
        assert memory.get_standing_intent(intent.id) is None
        if retirement == "new_attempt":
            newer = ambiguous(memory, rid, intent_id=intent.id, attempt_id="attempt-b")
            assert memory.reserve_standing_intent_checkin(newer, now=123.0)
    before = memory.get_standing_intent(intent.id)
    assert write() is False and take(123.0) is None
    assert write() is False
    assert memory.get_standing_intent(intent.id) == before
    assert memory.get_standing_intent(peer.id).checkin_count == 1


@pytest.mark.parametrize("stage", ["reserve", "refund"])
async def test_stop_while_checkin_sqlite_writer_is_held(tmp_path, monkeypatch, stage):
    op, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    rid = settings.robots[0].id
    speaker = SimulatedSpeaker(confirm_playback=True)
    owner = Runtime(settings, chat=SimulatedChat(), speaker=speaker)
    async with _open_app(create_app(settings, runtime=owner)) as (rt, client):
        rt.pet.voice_monitor_ready = True
        intent = ambiguous(rt.memory, rid)
        original = rt.memory.reserve_standing_intent_checkin
        entered, held, release = Event(), Event(), Event()

        def track_reservation(*args, **kwargs):
            if stage == "reserve":
                entered.set()
            reservation = original(*args, **kwargs)
            if not reservation or stage == "reserve":
                return reservation

            def track_refund(*a):
                refund = reservation.take_refund(*a)
                if refund is None:
                    return None

                def tracked():
                    entered.set()
                    return refund()

                return tracked

            return replace(reservation, take_refund=track_refund)

        def hold_writer():
            with rt.memory._connect(rid) as db:
                db.execute("BEGIN IMMEDIATE")
                held.set()
                assert release.wait(10)

        async def reserved():
            return rt.memory.get_standing_intent(intent.id).checkin_count == 1

        async def stop():
            response = await client.post(
                f"/v1/robots/{rid}/stop", headers={"Authorization": f"Bearer {op}"},
            )
            assert response.status_code == 200, response.text

        monkeypatch.setattr(rt.memory, "reserve_standing_intent_checkin", track_reservation)
        task = worker = None
        owns_floor = False
        try:
            if stage == "refund":
                await rt.conversation.session_lock.acquire()
                owns_floor = True
                task = asyncio.create_task(rt.pet.check_ambiguous_standing_intents(rid))
                await until(reserved)
            worker = asyncio.create_task(asyncio.to_thread(hold_writer))
            assert await asyncio.to_thread(held.wait, 5)
            if stage == "reserve":
                task = asyncio.create_task(rt.pet.check_ambiguous_standing_intents(rid))
            else:
                await asyncio.wait_for(stop(), 3)
                rt.conversation.session_lock.release()
                owns_floor = False
            assert await asyncio.to_thread(entered.wait, 5)
            assert not worker.done()
            # Urgent authenticated software STOP completes while SQLite's
            # actual transaction is still held by another thread.
            await asyncio.wait_for(stop(), 3)
            assert not worker.done()
            assert speaker.spoken == []
        finally:
            if owns_floor:
                rt.conversation.session_lock.release()
            release.set()
            if worker is not None:
                await worker
            if task is not None:
                assert await asyncio.wait_for(task, 5) == []
        assert rt.memory.get_standing_intent(intent.id).checkin_count == 0
        assert speaker.spoken == []


@pytest.mark.parametrize("cancel_after_commit", [False, True])
async def test_cancelled_checkin_joins_actual_reservation_before_refund(
    tmp_path, monkeypatch, cancel_after_commit,
):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    rid = settings.robots[0].id
    speaker = SimulatedSpeaker()
    owner = Runtime(settings, chat=SimulatedChat(), speaker=speaker)
    async with _open_app(create_app(settings, runtime=owner)) as (rt, _):
        rt.pet.voice_monitor_ready = True
        intent = ambiguous(rt.memory, rid)
        entered, release = Event(), Event()
        original = rt.memory.reserve_standing_intent_checkin
        capabilities = []

        def reserve(*args, **kwargs):
            if not cancel_after_commit:
                entered.set()
                assert release.wait(5)
            reservation = original(*args, **kwargs)
            capabilities.append(reservation)
            if cancel_after_commit:
                entered.set()
                assert release.wait(5)
            return reservation

        monkeypatch.setattr(rt.memory, "reserve_standing_intent_checkin", reserve)
        task = asyncio.create_task(rt.pet.check_ambiguous_standing_intents(rid))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            saved = rt.memory.get_standing_intent(intent.id)
            assert saved.checkin_count == int(cancel_after_commit)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert rt.conversation.memory_admission.has_pending()
        finally:
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
        assert capabilities[0].take_refund(time.time()) is None
        assert rt.memory.get_standing_intent(intent.id).checkin_count == 0
        assert speaker.spoken == []
        assert await rt.pet.check_ambiguous_standing_intents(rid) == [intent.id]
        assert rt.memory.get_standing_intent(intent.id).checkin_count == 1
        assert len(speaker.spoken) == 1
        assert await rt.pet.check_ambiguous_standing_intents(rid) == []


async def test_admitted_checkin_refund_survives_full_optional_lane(tmp_path, monkeypatch):
    op, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    rid = settings.robots[0].id
    speaker = SimulatedSpeaker()
    owner = Runtime(settings, chat=SimulatedChat(), speaker=speaker)
    async with _open_app(create_app(settings, runtime=owner)) as (rt, client):
        rt.pet.voice_monitor_ready = True
        intent = ambiguous(rt.memory, rid)
        admission = rt.conversation.memory_admission
        release = Event()
        workers = []

        async def reserved():
            return (
                rt.memory.get_standing_intent(intent.id).checkin_count == 1
                and not admission.has_pending()
            )

        def independent_outcome(index):
            assert release.wait(8)
            rt.memory.record_outcome(
                rid, revision=0, cue=f"independent {index}",
                chosen_action="silence", outcome="suppressed",
            )

        try:
            async with rt.conversation.session_lock:
                task = asyncio.create_task(rt.pet.check_ambiguous_standing_intents(rid))
                await until(reserved)
                for index in range(4):
                    workers.append(asyncio.create_task(admission.submit_optional(
                        request_id=f"independent-optional-{index}", robot_id=rid,
                        source="standing_intent", kind="independent_outcome",
                        consent_epoch=0, observed_at=time.monotonic(),
                        write=lambda index=index: independent_outcome(index), coalescable=False,
                    )))

                async def capacity_full():
                    return admission.metrics()["pending_count"] == 4

                await until(capacity_full)
                with pytest.raises(MemoryWriteBackpressure):
                    await admission.submit_optional(
                        request_id="full", robot_id=rid, source="standing_intent",
                        kind="independent_outcome", consent_epoch=0, observed_at=time.monotonic(),
                        write=lambda: pytest.fail("Refused work must not execute"),
                        coalescable=False,
                    )
                response = await client.post(
                    f"/v1/robots/{rid}/stop", headers={"Authorization": f"Bearer {op}"},
                )
                assert response.status_code == 200, response.text
            assert await asyncio.wait_for(task, 5) == []
            assert admission.metrics()["pending_count"] == 4
            assert rt.memory.get_standing_intent(intent.id).checkin_count == 0
            assert speaker.spoken == []
        finally:
            release.set()
            receipts = await asyncio.gather(*workers)
        assert len(receipts) == 4 and all(receipt.committed for receipt in receipts)
        assert not admission.has_pending()


async def test_quiet_and_resume_retire_pending_reservation_before_speech(tmp_path, monkeypatch):
    op, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    rid = settings.robots[0].id
    speaker = SimulatedSpeaker(confirm_playback=True)
    owner = Runtime(settings, chat=SimulatedChat(), speaker=speaker)
    async with _open_app(create_app(settings, runtime=owner)) as (rt, client):
        rt.pet.voice_monitor_ready = True
        intent = ambiguous(rt.memory, rid)
        entered, release = Event(), Event()
        original = rt.memory.reserve_standing_intent_checkin

        def delay_receipt(*args, **kwargs):
            take = original(*args, **kwargs)
            if take and not entered.is_set():
                entered.set()
                assert release.wait(5)
            return take

        monkeypatch.setattr(rt.memory, "reserve_standing_intent_checkin", delay_receipt)
        pending = asyncio.create_task(rt.pet.check_ambiguous_standing_intents(rid))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            assert rt.memory.get_standing_intent(intent.id).checkin_count == 1
            for quiet in (True, False):
                response = await client.post(
                    f"/v1/pet/{rid}/quiet", headers={"Authorization": f"Bearer {op}"},
                    json={"quiet": quiet},
                )
                assert response.status_code == 200, response.text
                assert response.json()["quiet"] is quiet
        finally:
            release.set()
        assert await asyncio.wait_for(pending, 5) == []
        assert speaker.spoken == []
        assert rt.memory.get_standing_intent(intent.id).checkin_count == 0
        # A fresh independent reminder remains eligible; neither can borrow
        # the interrupted admission. New current-owner check-ins may speak once each.
        newer = ambiguous(rt.memory, rid, attempt_id="fresh-attempt")
        done = await rt.pet.check_ambiguous_standing_intents(rid)
        assert set(done) == {intent.id, newer.id}
        assert len(speaker.spoken) == 2
        assert await rt.pet.check_ambiguous_standing_intents(rid) == []

def test_stale_unspent_snapshot_cannot_reserve_after_operator_edit(tmp_path):
    memory = MemoryStore(tmp_path / "memory", ["robot-01"])
    intent = ambiguous(memory, "robot-01")
    updated = memory.update_standing_intent(
        intent.robot_id, intent.id, message="Different reminder", now=124.0,
    )
    assert updated
    assert memory.reserve_standing_intent_checkin(intent, now=125.0) is None
    assert memory.get_standing_intent(intent.id).checkin_count == 0
    assert memory.reserve_standing_intent_checkin(updated, now=125.0)


def test_refund_worker_failure_consumes_both_capabilities(tmp_path, monkeypatch):
    memory = MemoryStore(tmp_path / "memory", ["robot-01"])
    intent = ambiguous(memory, "robot-01")
    reservation = memory.reserve_standing_intent_checkin(intent, now=123.0)
    assert reservation
    assert reservation.intent == memory.get_standing_intent(intent.id)
    take = reservation.take_refund
    write = take(123.0)
    assert write

    def unavailable(*args, **kwargs):
        raise OSError("test disk failure")

    with monkeypatch.context() as patch:
        patch.setattr(memory, "_connect", unavailable)
        with pytest.raises(OSError, match="test disk failure"):
            write()
    assert write() is False
    assert take(123.0) is None
    assert memory.get_standing_intent(intent.id).checkin_count == 1
