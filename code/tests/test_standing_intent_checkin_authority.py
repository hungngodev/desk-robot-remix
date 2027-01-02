"""Actual natural check-in reservation, target retirement and local handoff."""
from __future__ import annotations

import asyncio
import json
import threading
import time
import wave
from io import BytesIO

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from test_phase7_virtual_sessions import _make_settings, _set_env_tokens

RID = "robot-01"
API = f"/v1/pet/{RID}"
REMINDER = "Pack the notebook."
CHECKIN = "Did you catch my earlier reminder?"
CUE = "Operator reports a nearby whistle by the notebook."
REQUEST = "test-original-reminder-request"


async def until(predicate, timeout=10):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(.015)


@pytest.mark.parametrize("disposition", [
    "target-delete", "linked-forget", "unrelated-delete", "target-delete-after-take",
    "close-before-original-ack", "disconnect-before-checkin",
    "timer-outage-lost", "timer-outage-confirmed",
    "one-shot-lost", "one-shot-confirmed", "late-checkin-ack",
    "close-before-return", "close-after-take", "quiet-before-wav", "tts-failure",
])
async def test_natural_checkin_authority(tmp_path, monkeypatch, disposition):
    timer = disposition.startswith("timer-outage-")
    one_shot = timer or disposition.startswith("one-shot-")
    confirmed = disposition in ("one-shot-confirmed", "timer-outage-confirmed")
    catalog_ready = not timer
    catalog = []
    offline = asyncio.Event()
    probes = []
    token, _ = _set_env_tokens(monkeypatch)
    cfg = _make_settings(tmp_path)
    cfg = type(cfg).model_validate({
        **cfg.model_dump(), "pet_autostart_enabled": False, "camera_enabled": False,
        "pet_quiet_hours": None, "pet_activity_min_interval_seconds": 5.0,
        "pet_activity_max_interval_seconds": 5.0,
    })
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    app = create_app(cfg)
    wav = BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(640))

    syntheses, native = [], []
    committed, release, returned = threading.Event(), threading.Event(), threading.Event()
    synth_entered, synth_release = asyncio.Event(), asyncio.Event()
    hold_result = disposition in {
        "target-delete", "linked-forget", "unrelated-delete", "close-before-return",
        "quiet-before-wav", "tts-failure", "disconnect-before-checkin",
    }

    async def provider(request):
        assert request.url.host == "127.0.0.1"
        if timer and request.url.path == "/api/tags":
            assert request.method == "GET" and not request.content
            catalog.append(catalog_ready)
            if not catalog_ready:
                probes.append(asyncio.current_task())
                offline.set()
                return httpx.Response(503)
            return httpx.Response(200, json={"models": [{"name": cfg.model_name}]})
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})
        assert request.url.path == "/v1/audio/speech"
        text = json.loads(request.content)["input"]
        assert text in (REMINDER, CHECKIN)
        syntheses.append(text)
        if text == CHECKIN:
            if disposition == "tts-failure":
                return httpx.Response(404)
            if disposition == "quiet-before-wav" and syntheses.count(CHECKIN) == 1:
                synth_entered.set()
                await synth_release.wait()
        return httpx.Response(200, content=wav.getvalue())

    def plays(commands):
        return [cmd for cmd in commands if cmd.get("op") == "play"]

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as backend,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app, raise_app_exceptions=False),
            base_url="http://127.0.0.1", trust_env=False,
            headers={"Authorization": "Bearer " + token},
        ) as user,
    ):
        async def post(route, body=None):
            return (await user.post(API + route, json=body)).raise_for_status().json()

        async def start_voice(rt, commands):
            rt.conversation.chat.client = rt.conversation.speaker.client = backend
            voice = MacVoice(rt, commands.append)
            voice.attach()
            await voice.event({
                "event": "mic", "status": "listening",
                "epoch": rt.virtual_media.status(RID)["mic_epoch"],
            })
            assert (await post("/start"))["enabled"]
            await until(lambda: rt.pet.states[RID].last_safety_ready is True)
            assert rt.pet.voice_monitor_ready
            return voice

        async def add(query, message, source, limit=2):
            return await post("/reminders", {
                "trigger_kind": "observation", "trigger_query": query,
                "message": message, "max_deliveries": limit, "source_event_id": source,
            })

        async def rows():
            response = (await user.get(API + "/reminders")).raise_for_status().json()
            return {row["id"]: row for row in response["reminders"]}

        async def witness(description=CUE):
            response = (await user.get(API + "/memories?limit=50")).raise_for_status().json()
            return next(
                record for record in response["records"] if record["summary"] == description
            )

        async def ack(voice, clip, played):
            await voice.event({"event": "ended", "id": clip["id"], "played": played})

        async def reopen_checkin(initial_count, prior, source):
            # True same-db reopen: known-unsent can offer once on a fresh genuine
            # tick, whereas a possible native handoff remains spent after shutdown.
            before_reopen = len(syntheses)
            fresh_native = []
            async with app.router.lifespan_context(app):
                fresh = app.state.runtime
                assert fresh is not rt and fresh.memory is not rt.memory
                restored = (await rows())[target["id"]]
                if confirmed:
                    assert restored == prior
                else:
                    assert restored["state"] == "ambiguous" and restored["delivery_count"] == 0
                assert restored["checkin_count"] == initial_count
                assert restored["attempt_id"] == prior["attempt_id"]
                assert (await rows())[unrelated["id"]] == unrelated
                if timer:
                    for key in ("due_at", "source_event_id", "message", "max_deliveries"):
                        assert restored[key] == target[key]
                else:
                    assert await witness() == source
                observed = []
                if initial_count or timer:
                    # Housekeeping starts before eligibility. Observe the spent row at selection.
                    list_intents = fresh.memory.list_standing_intents
                    owner_thread = threading.get_ident()

                    def observe(robot_id, states=None):
                        items = list_intents(robot_id, states=states)
                        if (robot_id == RID and states == ("ambiguous",)
                                and threading.get_ident() == owner_thread and not observed):
                            if not timer or confirmed or any(
                                row.id == target["id"] and row.checkin_count == 1 for row in items
                            ):
                                observed.append((fresh.pet.states[RID].activity_silences, items))
                        return items

                    monkeypatch.setattr(fresh.memory, "list_standing_intents", observe)
                fresh_voice = await start_voice(fresh, fresh_native)
                try:
                    await until(lambda: RID in fresh.pet._last_housekeeping_at)
                    if confirmed:
                        if timer:
                            await until(lambda: bool(observed))
                            assert all(row.id != target["id"] for row in observed[0][1])
                        else:
                            await until(lambda: fresh.pet.states[RID].activity_silences > 0)
                        assert not any(
                            tag == (RID, "standing_intent_checkin") and not task.done()
                            for task, tag in fresh.pet._owned_task_meta.items()
                        )
                        assert not plays(fresh_native) and syntheses == [REMINDER]
                        assert (await rows())[target["id"]] == restored
                        assert not fresh.coordinator.has_motion_authority(RID)
                        return
                    if initial_count == 0:
                        await until(lambda: len(plays(fresh_native)) == 1)
                        check = next(
                            t for t, tag in fresh.pet._owned_task_meta.items()
                            if tag == (RID, "standing_intent_checkin") and not t.done()
                        )
                        clip = plays(fresh_native)[0]
                        if disposition == "close-before-original-ack" or one_shot:
                            await ack(fresh_voice, plays(native)[0], True)
                            assert fresh.conversation.speaker.playback_key(RID) == clip["id"]
                        await ack(fresh_voice, clip, True)
                        assert await asyncio.wait_for(check, 5) == [target["id"]]
                    if initial_count or timer:
                        if timer:
                            await until(lambda: bool(observed))
                        else:
                            await until(lambda: (
                                observed
                                and fresh.pet.states[RID].activity_silences > observed[0][0]
                                and RID not in fresh.pet._speech_tasks
                            ))
                        item, = [row for row in observed[0][1] if row.id == target["id"]]
                        assert item.checkin_count == 1 and item.attempt_id == prior["attempt_id"]
                        await until(lambda: all(
                            task.done() or owner[1] != "standing_intent_checkin"
                            for task, owner in fresh.pet._owned_task_meta.items()
                        ))
                        assert len(plays(fresh_native)) == int(timer)
                    if disposition == "disconnect-before-checkin":
                        assert syntheses[before_reopen:] == [CHECKIN]
                    else:
                        assert syntheses == [REMINDER, CHECKIN]
                    final = (await rows())[target["id"]]
                    if initial_count:
                        assert final == restored
                    assert final["state"] == "ambiguous" and final["checkin_count"] == 1
                    assert final["attempt_id"] == prior["attempt_id"]
                    assert final["delivery_count"] == 0
                    assert not fresh.coordinator.has_motion_authority(RID)
                finally:
                    await fresh_voice.close()

        life = app.router.lifespan_context(app)
        await life.__aenter__()
        rt = app.state.runtime
        voice = close_task = checkin_owner = None
        exit_started = False
        try:
            if timer:
                target = await post("/reminders", {
                    "trigger_kind": "timer", "trigger_query": "notebook", "due_at": time.time() - 1,
                    "message": REMINDER, "max_deliveries": 1, "source_event_id": REQUEST,
                })
            else:
                target = await add("nearby whistle", REMINDER, REQUEST, 1 if one_shot else 2)
            unrelated = await add("blue triangle", "Independent reminder.", "other-request")
            original_reserve = rt.memory.reserve_standing_intent_checkin
            actual = {}

            def hold_native_result(item, *args, **kwargs):
                reservation = original_reserve(item, *args, **kwargs)
                if item.id == target["id"] and reservation is not None:
                    actual["attempt"] = item.attempt_id
                    actual["commit"] = time.monotonic()
                    committed.set()
                    try:
                        if hold_result:
                            assert release.wait(15)
                    finally:
                        returned.set()
                return reservation

            monkeypatch.setattr(rt.memory, "reserve_standing_intent_checkin", hold_native_result)
            started = time.monotonic()
            voice = await start_voice(rt, native)
            if timer:
                await asyncio.wait_for(offline.wait(), 10)
                assert await asyncio.wait_for(asyncio.shield(probes[0]), 3) == []
                assert not any(catalog) and not syntheses and not plays(native)
                assert (await rows())[target["id"]] == target
                assert (await rows())[unrelated["id"]] == unrelated
                catalog_ready = True
            else:
                await post("/sound-event", {"kind": "whistle", "description": CUE})
            await until(lambda: len(plays(native)) == 1)
            if timer:
                assert catalog[-1]
            assert syntheses == [REMINDER] and plays(native)[0]["pcm"]
            if one_shot or disposition == "close-before-original-ack":
                claimed = (await rows())[target["id"]]
                assert claimed["state"] == "claimed" and claimed["attempt_id"]
                receipt = rt.conversation.speaker.last_playback_receipt_for(RID)
                assert receipt.status == "transmitted"
                assert receipt.utterance_id == claimed["attempt_id"]
                source = None if timer else await witness()
                delivery = next(
                    t for t, tag in rt.pet._owned_task_meta.items()
                    if tag == (RID, "standing_intent") and not t.done()
                )
                prior = claimed
                if confirmed:
                    await ack(voice, plays(native)[0], True)
                    assert await asyncio.wait_for(delivery, 5) == [target["id"]]
                    assert rt.conversation.speaker.last_playback_confirmed_for(
                        RID, utterance_id=claimed["attempt_id"],
                    )
                    prior = (await rows())[target["id"]]
                    assert prior["state"] == "delivered" and prior["attempt_id"] is None
                    assert prior["delivery_count"] == 1 and prior["checkin_count"] == 0
                exit_started = True
                await asyncio.wait_for(life.__aexit__(None, None, None), 8)
                assert rt.process_shutdown_confirmed and delivery.done()
                if not confirmed:
                    if not delivery.cancelled():
                        assert delivery.result() == []
                    saved = rt.memory.get_standing_intent(target["id"])
                    assert saved.state == "ambiguous" and saved.attempt_id == claimed["attempt_id"]
                    assert saved.delivery_count == saved.checkin_count == 0
                await voice.close()
                voice = None
                await reopen_checkin(0, prior, source)
                return
            await ack(voice, plays(native)[0], False)
            await until(lambda: rt.memory.get_standing_intent(target["id"]).state == "ambiguous")
            prior = (await rows())[target["id"]]
            source = await witness()
            assert prior["checkin_count"] == 0 and prior["attempt_id"]
            assert source["event_id"] != REQUEST

            # The actual scheduler owns this legal five-second wake, not a
            # direct extra check-in call or fabricated registration.
            await until(committed.is_set)
            assert actual["commit"] - started >= 4.0
            checkin_owner = next(
                task for task, owner in rt.pet._owned_task_meta.items()
                if owner == (RID, "standing_intent_checkin") and not task.done()
            )
            reserved = (await rows())[target["id"]]
            assert reserved["checkin_count"] == 1
            assert reserved["attempt_id"] == actual["attempt"] == prior["attempt_id"]
            if hold_result:
                assert not returned.is_set()
                assert rt.memory_admission.has_pending()
                assert syntheses == [REMINDER] and len(plays(native)) == 1

            if disposition == "disconnect-before-checkin":
                # The reservation committed, but no check-in audio could reach this helper.
                await voice.close()
                voice = None
                assert rt.conversation.speaker.output is None
                assert not returned.is_set()
                release.set()
                assert await asyncio.wait_for(checkin_owner, 5) == []
                assert returned.is_set() and len(plays(native)) == 1
                pending = (await rows())[target["id"]]
                assert pending["state"] == "ambiguous" and pending["delivery_count"] == 0
                assert pending["attempt_id"] == prior["attempt_id"]
                assert pending["checkin_count"] == 0, "No player could take the reserved check-in"
                assert (await rows())[unrelated["id"]] == unrelated
                exit_started = True
                await asyncio.wait_for(life.__aexit__(None, None, None), 8)
                assert rt.process_shutdown_confirmed
                # Synthesis without a player is not handoff. Count only new output below.
                assert syntheses.count(REMINDER) == 1
                await reopen_checkin(0, prior, source)
                return

            if disposition in ("target-delete", "linked-forget", "unrelated-delete"):
                if disposition == "linked-forget":
                    await post("/forget", {"event_ids": [REQUEST]})
                    assert target["id"] not in await rows()
                else:
                    selected = unrelated if disposition == "unrelated-delete" else target
                    (await user.delete(API + "/reminders/" + selected["id"])).raise_for_status()
                    assert (await rows())[selected["id"]]["state"] == "canceled"
                assert await witness() == source
                assert not returned.is_set() and not checkin_owner.done()
                release.set()
                if disposition == "unrelated-delete":
                    await until(lambda: len(plays(native)) == 2)
                    assert plays(native)[1]["pcm"]
                    await ack(voice, plays(native)[1], True)
                    assert await asyncio.wait_for(checkin_owner, 5) == [target["id"]]
                    assert (await rows())[target["id"]] == reserved
                    assert syntheses == [REMINDER, CHECKIN]
                else:
                    assert await asyncio.wait_for(checkin_owner, 5) == []
                    assert syntheses == [REMINDER] and len(plays(native)) == 1
                    assert (await rows())[unrelated["id"]] == unrelated
                    if disposition == "linked-forget":
                        assert target["id"] not in await rows()
                    else:
                        assert (await rows())[target["id"]]["state"] == "canceled"

            elif disposition == "late-checkin-ack":
                await until(lambda: len(plays(native)) == 2)
                old = plays(native)[1]
                await ack(voice, old, False)
                assert await asyncio.wait_for(checkin_owner, 5) == [target["id"]]
                speaker = rt.conversation.speaker
                assert speaker.last_playback_receipt_for(RID).status == "uncertain"
                assert await add("nearby whistle", REMINDER, REQUEST) == reserved
                new = await add("nearby whistle", REMINDER, "second-request")
                assert new["id"] != target["id"] and new["state"] == "armed"
                await until(lambda: RID not in rt.pet._speech_tasks
                            and not rt.conversation.session_lock.locked())
                second = "Another nearby whistle by the window."
                await post("/sound-event", {"kind": "whistle", "description": second})
                assert (await witness(second))["event_id"] != source["event_id"]
                await until(lambda: len(plays(native)) == 3)
                current = plays(native)[2]
                assert current["id"] not in {plays(native)[0]["id"], old["id"]}
                delivery = next(
                    t for t, tag in rt.pet._owned_task_meta.items()
                    if tag == (RID, "standing_intent") and not t.done()
                )
                claimed = (await rows())[new["id"]]
                assert claimed["state"] == "claimed"
                assert claimed["attempt_id"] != prior["attempt_id"]
                receipt = speaker.last_playback_receipt_for(RID)
                assert receipt.status == "transmitted"
                assert receipt.utterance_id == claimed["attempt_id"]
                for stale in (old, plays(native)[0]):
                    await ack(voice, stale, True)
                    assert speaker.playback_key(RID) == current["id"]
                    assert speaker.last_playback_receipt_for(RID) == receipt
                    assert (await rows())[new["id"]] == claimed
                await ack(voice, current, True)
                assert await asyncio.wait_for(delivery, 5) == [new["id"]]
                assert speaker.last_playback_confirmed_for(RID, utterance_id=claimed["attempt_id"])
                after = await rows()
                assert after[target["id"]] == reserved and after[unrelated["id"]] == unrelated
                settled = after[new["id"]]
                assert settled["state"] == "armed" and settled["attempt_id"] is None
                assert settled["delivery_count"] == 1 and settled["checkin_count"] == 0
                assert syntheses == [REMINDER, CHECKIN, REMINDER]

            elif disposition == "target-delete-after-take":
                await until(lambda: len(plays(native)) == 2)
                handed = plays(native)[1]
                assert handed["pcm"] and syntheses == [REMINDER, CHECKIN]
                (await user.delete(API + "/reminders/" + target["id"])).raise_for_status()
                await ack(voice, handed, True)
                assert await asyncio.wait_for(checkin_owner, 5) == []
                canceled = (await rows())[target["id"]]
                assert canceled["state"] == "canceled" and canceled["checkin_count"] == 1
                assert canceled["delivery_count"] == 0
                assert (await rows())[unrelated["id"]] == unrelated

            elif disposition in ("close-before-return", "close-after-take"):
                if disposition == "close-after-take":
                    await until(lambda: len(plays(native)) == 2)
                    assert plays(native)[1]["pcm"] and syntheses == [REMINDER, CHECKIN]
                exit_started = True
                close_task = asyncio.create_task(life.__aexit__(None, None, None))
                if hold_result:
                    await until(lambda: checkin_owner.cancelling() > 0)
                    assert not close_task.done() and not returned.is_set()
                    assert syntheses == [REMINDER] and len(plays(native)) == 1
                    release.set()
                await asyncio.wait_for(close_task, 8)
                assert rt.process_shutdown_confirmed and not rt.memory_admission.has_pending()
                assert returned.is_set() and checkin_owner.done()
                saved = rt.memory.get_standing_intent(target["id"])
                initial_count = saved.checkin_count
                assert saved.state == "ambiguous" and saved.attempt_id == prior["attempt_id"]
                assert initial_count == int(disposition == "close-after-take")
                assert rt.memory.get_standing_intent(unrelated["id"]).state == "armed"

            else:
                release.set()
                if disposition == "quiet-before-wav":
                    await asyncio.wait_for(synth_entered.wait(), 5)
                    assert len(plays(native)) == 1
                    assert (await post("/quiet", {"quiet": True}))["quiet"]
                    assert not (await post("/quiet", {"quiet": False}))["quiet"]
                    synth_release.set()
                assert await asyncio.wait_for(checkin_owner, 5) == []
                assert syntheses == [REMINDER, CHECKIN] and len(plays(native)) == 1
                assert (await rows())[target["id"]]["checkin_count"] == int(
                    disposition == "tts-failure",
                )
                previous_wake = rt.pet._last_housekeeping_at[RID]
                await until(lambda: rt.pet._last_housekeeping_at.get(RID, 0) > previous_wake)
                if disposition == "quiet-before-wav":
                    await until(lambda: len(plays(native)) == 2)
                    await ack(voice, plays(native)[1], True)
                    assert syntheses == [REMINDER, CHECKIN, CHECKIN]
                else:
                    await until(lambda: all(
                        task.done() or owner[1] != "standing_intent_checkin"
                        for task, owner in rt.pet._owned_task_meta.items()
                    ))
                    assert syntheses == [REMINDER, CHECKIN] and len(plays(native)) == 1
                assert (await rows())[target["id"]]["checkin_count"] == 1

            if not exit_started:
                assert returned.is_set()
                assert await witness() == source
        finally:
            release.set()
            synth_release.set()
            if close_task is not None and not close_task.done():
                await asyncio.gather(close_task, return_exceptions=True)
            if not exit_started:
                if checkin_owner is not None and not checkin_owner.done():
                    checkin_owner.cancel()
                    await asyncio.gather(checkin_owner, return_exceptions=True)
                await life.__aexit__(None, None, None)
            if voice is not None:
                await voice.close()

        if disposition not in ("close-before-return", "close-after-take"):
            return

        await reopen_checkin(initial_count, prior, source)
