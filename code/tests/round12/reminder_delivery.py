"""S06: actual virtual sighting, native audio handoff loss, and one discreet follow-up."""

import asyncio
import base64
import json
import time
import wave
from contextlib import asynccontextmanager
from io import BytesIO

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from desk_robot.memory import MemoryStore
from desk_robot.runtime import Runtime
from desk_robot.simulator import LocalVirtualSpeaker
from desk_robot.speech_adapters import OllamaChat
from test_phase7_virtual_sessions import _csrf_from_ui, _make_settings, _open_app, _set_env_tokens


def _wav(pcm):
    data = BytesIO()
    with wave.open(data, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(pcm)
    return data.getvalue()


RID = "robot-01"
API = f"/v1/pet/{RID}"
UI = f"/ui/api/pet/{RID}"
REMINDER = "Pack the red keys."
CHECKIN = "Did you catch my earlier reminder?"


@pytest.mark.parametrize("lost", [False, True], ids=["confirmed", "after-take-disconnect"])
async def test_sighting_transport_disconnect_and_discreet_followup(tmp_path, monkeypatch, lost):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {token}"}
    clip_bytes = _wav(bytes(640))
    syntheses = []

    def backend(request):
        assert request.url.host == "127.0.0.1"
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})
        assert request.url.path == "/v1/audio/speech"
        text = json.loads(request.content)["input"]
        assert text in (REMINDER, CHECKIN)
        syntheses.append(text)
        return httpx.Response(200, content=clip_bytes)

    async def until(predicate):
        async with asyncio.timeout(8):
            while not predicate():
                await asyncio.sleep(0.01)

    @asynccontextmanager
    async def session(local):
        cfg = _make_settings(tmp_path)
        cfg = type(cfg).model_validate(
            {
                **cfg.model_dump(),
                "pet_autostart_enabled": False,
                "pet_quiet_hours": None,
                "pet_activity_min_interval_seconds": 120,
                "pet_activity_max_interval_seconds": 120,
            }
        )
        app = create_app(cfg)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1", trust_env=False
            ) as client,
        ):
            rt = app.state.runtime
            speaker = rt.conversation.speaker
            rt.conversation.chat.client = speaker.client = local
            plays = asyncio.Queue()

            def send(command):
                if command.get("op") == "play":
                    plays.put_nowait(command)

            voice = MacVoice(rt, send)
            voice.attach()
            await voice.event(
                {
                    "event": "mic",
                    "status": "listening",
                    "epoch": rt.virtual_media.status(RID)["mic_epoch"],
                }
            )
            csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}

            async def post(path, data=None):
                headers = csrf if path.startswith("/ui/") else auth
                return (
                    (await client.post(path, headers=headers, json=data)).raise_for_status().json()
                )

            try:
                yield rt, speaker, voice, plays, post
            finally:
                await voice.close()

    async with httpx.AsyncClient(transport=httpx.MockTransport(backend), trust_env=False) as local:
        async with session(local) as (rt, speaker, voice, plays, post):
            await post(f"{UI}/permissions", {"camera_enabled": True})
            await post(f"{UI}/media/source", {"source": "virtual_desk"})
            await post(
                f"{UI}/desk/action",
                {"action": "set_occluded", "name": "red keys", "occluded": True},
            )
            await post(
                f"{UI}/desk/action",
                {"action": "move_object", "name": "red keys", "x_mm": 410, "y_mm": 300},
            )
            saved = await post(
                API + "/reminders",
                {
                    "trigger_kind": "virtual",
                    "trigger_query": "red shapes",
                    "message": REMINDER,
                    "scope": "private",
                    "source_event_id": "owner-request",
                },
            )
            intent_id = saved["id"]
            head = rt.coordinator.heads[RID]
            assert not await rt.coordinator.vision.detect(await head.snapshot(), "red keys")
            assert (await post(API + "/start"))["enabled"]
            state = rt.pet.states[RID]
            await until(
                lambda: state.last_safety_ready is True and state.gate._baseline is not None
            )
            assert not syntheses and plays.empty()
            await post(
                f"{UI}/desk/action",
                {"action": "set_occluded", "name": "red keys", "occluded": False},
            )
            assert await rt.coordinator.vision.detect(await head.snapshot(), "red keys")
            clip = await asyncio.wait_for(plays.get(), 6)
            original_clip = clip["id"]
            prior = rt.memory.get_standing_intent(intent_id)
            receipt = speaker.last_playback_receipt_for(RID)
            assert clip["pcm"] and prior.state == "claimed" and prior.delivery_count == 0
            assert receipt.status == "transmitted" and receipt.utterance_id == prior.attempt_id
            assert not receipt.confirmed and syntheses == [REMINDER]
            if lost:
                # Bytes were taken by the actual MacVoice owner before its disconnect.
                # No played=false/ended callback is fabricated.
                await voice.close()
                assert not voice.connected and speaker.output is None
            else:
                await voice.event({"event": "ended", "id": clip["id"], "played": True})
            await until(lambda: rt.memory.get_standing_intent(intent_id).state != "claimed")
            await until(
                lambda: all(
                    task.done() or kind not in {"standing_floor", "standing_intent"}
                    for task, (_, kind) in rt.pet._owned_task_meta.items()
                )
            )
            final = rt.memory.get_standing_intent(intent_id)
            assert final.state == ("ambiguous" if lost else "delivered")
            assert final.delivery_count == int(not lost) and final.checkin_count == 0
            assert final.attempt_id == (prior.attempt_id if lost else None)
            assert not rt.coordinator.has_motion_authority(RID) and plays.empty()
            assert [row["text"] for row in speaker.spoken] == ([] if lost else [REMINDER])
            print("first", lost, final, speaker.last_playback_receipt_for(RID))

        # Reopen actual app/runtime and SQLite; offer the real check-in worker,
        # not a direct counter reservation or a replay of the original reminder.
        async with session(local) as (rt2, speaker, voice, plays, post):
            assert rt2 is not rt and rt2.memory is not rt.memory
            assert rt2.memory.get_standing_intent(intent_id) == final
            assert (await post(API + "/start"))["enabled"]
            await until(lambda: rt2.pet.states[RID].last_safety_ready is True)
            worker = asyncio.create_task(rt2.pet.check_ambiguous_standing_intents(RID))
            if lost:
                clip = await asyncio.wait_for(plays.get(), 5)
                reserved = rt2.memory.get_standing_intent(intent_id)
                receipt = speaker.last_playback_receipt_for(RID)
                assert reserved.checkin_count == 1 and reserved.attempt_id == prior.attempt_id
                assert receipt.status == "transmitted" and receipt.utterance_id != prior.attempt_id
                assert syntheses == [REMINDER, CHECKIN] and clip["pcm"]
                assert original_clip != clip["id"]
                await voice.event({"event": "ended", "id": original_clip, "played": True})
                await asyncio.sleep(0)
                assert not worker.done() and not speaker.spoken
                assert speaker.last_playback_receipt_for(RID) == receipt
                assert speaker.playback_key(RID) == clip["id"]
                assert rt2.memory.get_standing_intent(intent_id) == reserved
                await voice.event({"event": "ended", "id": clip["id"], "played": True})
            assert await asyncio.wait_for(worker, 5) == ([intent_id] if lost else [])
            assert await rt2.pet.check_ambiguous_standing_intents(RID) == []
            after = rt2.memory.get_standing_intent(intent_id)
            assert after.state == final.state and after.delivery_count == final.delivery_count
            assert after.attempt_id == final.attempt_id and after.checkin_count == int(lost)
            assert syntheses == ([REMINDER, CHECKIN] if lost else [REMINDER])
            assert [r["text"] for r in speaker.spoken] == ([CHECKIN] if lost else [])
            assert plays.empty() and not rt2.coordinator.has_motion_authority(RID)
            print("after-reopen", lost, after, syntheses)

        # A third independent open cannot spend another allowance.
        async with session(local) as (rt3, _, _, plays, post):
            assert rt3.memory.get_standing_intent(intent_id) == after
            assert (await post(API + "/start"))["enabled"]
            await until(lambda: rt3.pet.states[RID].last_safety_ready is True)
            assert await rt3.pet.check_ambiguous_standing_intents(RID) == []
            assert plays.empty() and syntheses == ([REMINDER, CHECKIN] if lost else [REMINDER])


@pytest.mark.parametrize("case", ["control", "same-owner-late", "reconnect-late", "identical"])
async def test_retired_mac_audio_callback_cannot_settle_fresh_reminder_attempt(
    tmp_path, monkeypatch, case,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = cfg.camera_enabled = False
    wall = [1_800_000_000.0]
    monkeypatch.setattr(time, "time", lambda: wall[0])
    rid = "robot-01"
    auth = {"Authorization": f"Bearer {token}"}
    path = f"/v1/pet/{rid}/reminders"
    text_a, text_b = "Remember the cobalt notebook.", "Remember the jade umbrella."
    pcm = {text_a: b"\x01\x00" * 320, text_b: b"\x02\x00" * 320}
    if case == "identical":
        text_b = text_a
    requests, commands, voices = [], [], []
    plays = asyncio.Queue()

    async def service(request):
        if request.method == "GET":
            assert str(request.url) == cfg.model_endpoint_url + "/api/tags"
            assert not request.content
            requests.append("tags")
            return httpx.Response(200, json={"models": [{"name": cfg.model_name}]})
        assert request.method == "POST" and str(request.url) == cfg.kokoro_url + "/v1/audio/speech"
        body = json.loads(request.content)
        text = body["input"]
        assert text in pcm and not body["stream"]
        requests.append(text)
        return httpx.Response(200, content=_wav(pcm[text]))

    def attach(rt):
        def send(command):
            commands.append(command)
            if command["op"] == "play":
                plays.put_nowait(command)

        voice = MacVoice(rt, send)
        voice.attach()
        voices.append(voice)
        return voice

    async with httpx.AsyncClient(transport=httpx.MockTransport(service), trust_env=False) as local:
        speaker = LocalVirtualSpeaker(cfg, local)
        runtime = Runtime(cfg, chat=OllamaChat(cfg, local), speaker=speaker)
        async with _open_app(create_app(cfg, runtime=runtime)) as (rt, client):
            rt.pet.states[rid].enabled = True
            rt.pet.set_voice_monitor_ready(True)
            voice = attach(rt)

            async def add(event, text):
                return (await client.post(path, headers=auth, json={
                    "trigger_kind": "timer", "trigger_query": text, "message": text,
                    "due_at": wall[0] + 5, "deadline_at": wall[0] + 1000,
                    "source_event_id": event, "scope": "private",
                })).raise_for_status().json()

            async def rows():
                out = (await client.get(path, headers=auth)).raise_for_status().json()
                return {row["id"]: row for row in out["reminders"]}

            async def offer():
                await rt.pet._offer_due_timers()
                return [task for task, (robot, kind) in rt.pet._owned_task_meta.items()
                        if robot == rid and kind in ("standing_floor", "standing_intent")]

            async def awaiting(added, text):
                tasks = await offer()
                clip = await asyncio.wait_for(plays.get(), 3)
                assert tasks and not any(task.done() for task in tasks)
                assert clip["rate"] == 16000 and base64.b64decode(clip["pcm"]) == pcm[text]
                claim = (await rows())[added["id"]]
                receipt = speaker.last_playback_receipt_for(rid)
                assert claim["state"] == "claimed" and claim["delivery_count"] == 0
                assert claim["attempt_id"] and claim["revision"] == added["revision"] + 1
                assert receipt.utterance_id == claim["attempt_id"]
                assert receipt.status == "transmitted" and not receipt.confirmed
                assert speaker.playback_key(rid) == clip["id"]
                return tasks, clip, claim, receipt

            try:
                old = await add("older-reminder", text_a)
                wall[0] += 10
                tasks_a, clip_a, claim_a, _ = await awaiting(old, text_a)
                if case in ("reconnect-late", "identical"):
                    retired = voice
                    # Actual local device session detaches while clip A has been taken.
                    await retired.close()
                    voice = attach(rt)
                    assert retired.owner != voice.owner and not retired.connected
                else:
                    retired = voice
                    await voice.event({"event": "ended", "id": clip_a["id"], "played": False})
                await asyncio.wait_for(asyncio.gather(*tasks_a), 3)
                settled_a = (await rows())[old["id"]]
                assert settled_a["state"] == "ambiguous" and settled_a["delivery_count"] == 0
                assert settled_a["attempt_id"] == claim_a["attempt_id"]
                assert settled_a["revision"] == claim_a["revision"] + 1
                assert not speaker.spoken and speaker.playback_key(rid) is None

                new = await add("fresh-reminder", text_b)
                wall[0] += 10
                tasks_b, clip_b, claim_b, receipt_b = await awaiting(new, text_b)
                assert clip_b["id"] != clip_a["id"]
                assert (clip_b["pcm"] == clip_a["pcm"]) is (case == "identical")
                assert claim_b["attempt_id"] != claim_a["attempt_id"]
                before = await rows()
                assert before[old["id"]] == settled_a and before[new["id"]] == claim_b
                if case != "control":
                    late = {"event": "ended", "id": clip_a["id"], "played": True}
                    await retired.event(late)
                    if retired is not voice:
                        # Even an old clip callback delivered to the current transport
                        # (rather than retired owner) cannot settle the fresh attempt.
                        await voice.event(late)
                await asyncio.sleep(0)
                assert not any(task.done() for task in tasks_b)
                assert speaker.playback_key(rid) == clip_b["id"]
                assert speaker.last_playback_receipt_for(rid) == receipt_b
                assert (await rows()) == before and not speaker.spoken

                await voice.event({"event": "ended", "id": clip_b["id"], "played": True})
                await asyncio.wait_for(asyncio.gather(*tasks_b), 3)
                final = await rows()
                assert final[old["id"]] == settled_a
                assert final[new["id"]]["state"] == "delivered"
                assert final[new["id"]]["delivery_count"] == 1
                assert final[new["id"]]["attempt_id"] is None
                assert final[new["id"]]["revision"] == claim_b["revision"] + 1
                assert speaker.last_playback_confirmed_for(rid, utterance_id=claim_b["attempt_id"])
                assert not speaker.last_playback_confirmed_for(
                    rid, utterance_id=claim_a["attempt_id"],
                )
                assert [(r["utterance_id"], r["text"]) for r in speaker.spoken] == [
                    (claim_b["attempt_id"], text_b),
                ]
                assert not await offer() and plays.empty()
                if case != "control":
                    await retired.event({"event": "ended", "id": clip_a["id"], "played": True})
                    await voice.event({"event": "ended", "id": clip_b["id"], "played": True})
                    assert (await rows()) == final and len(speaker.spoken) == 1
                assert requests == ["tags", text_a, "tags", text_b]
                assert sum(command["op"] == "play" for command in commands) == 2
                assert not rt.coordinator.has_motion_authority(rid)
                print(case, "old", clip_a["id"], claim_a["attempt_id"], settled_a["state"],
                      "new", clip_b["id"], claim_b["attempt_id"], final[new["id"]]["state"],
                      "confirmed-only", speaker.spoken, "requests", requests)
            finally:
                for item in reversed(voices):
                    await item.close()

    reopened = MemoryStore(cfg.memory_dir, [rid])
    old_row, new_row = (reopened.get_standing_intent(item["id"]) for item in (old, new))
    assert (old_row.state, old_row.delivery_count, old_row.attempt_id) == (
        "ambiguous", 0, claim_a["attempt_id"],
    )
    assert (new_row.state, new_row.delivery_count, new_row.attempt_id) == ("delivered", 1, None)
    assert reopened.due_timer(rid) is None
