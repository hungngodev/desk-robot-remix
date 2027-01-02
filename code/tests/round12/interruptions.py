"""S04: test the distinct retirement boundaries of Quiet, Mic Mute, Motion Off and STOP."""

import asyncio
import base64
import json
import threading
import time
import wave
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from desk_robot import conversation
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from desk_robot.runtime import Runtime
from desk_robot.simulator import LocalVirtualSpeaker, SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from test_forgotten_turn_replay import _call, _decision, _tools
from test_phase7_virtual_sessions import _csrf_from_ui, _make_settings, _open_app, _set_env_tokens

RID = "robot-01"
UI = f"/ui/api/pet/{RID}"
API = f"/v1/pet/{RID}"
NOTE_ID = "amber-note"
NOTE = "An amber notebook beside the silver key."
OLD_NOTE = "The stored note describes an amber notebook."
NEW_NOTE = "I can read the saved amber notebook note now."


@pytest.mark.parametrize("stage", ["lookup", "taken-audio"])
async def test_timed_quiet_retires_real_read_and_audio(tmp_path, monkeypatch, stage):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    start = time.time()
    clock = SimpleNamespace(wall=start)
    monkeypatch.setattr(
        conversation,
        "time",
        SimpleNamespace(
            time=lambda: clock.wall,
            monotonic=time.monotonic,
        ),
    )
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    wav = BytesIO()
    with wave.open(wav, "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", ""))
        output.writeframes(bytes(320))
    recovery = False
    payloads, syntheses, commands = [], [], []
    entered = asyncio.Event()
    release, finished = threading.Event(), threading.Event()
    plays = asyncio.Queue()

    def provider(request):
        if request.url.path == "/v1/audio/speech":
            syntheses.append(json.loads(request.content)["input"])
            return httpx.Response(200, content=wav.getvalue())
        assert request.url.path == "/api/chat"
        messages = json.loads(request.content)["messages"]
        payloads.append(messages)
        context = json.loads(messages[1]["content"])
        if messages[-1]["role"] == "tool" or context.get("tool_results"):
            assert NOTE in json.dumps(messages)
            decision = {"action": "speak", "text": NEW_NOTE if recovery else OLD_NOTE}
        else:
            decision = {
                "action": "tool",
                "tool_calls": [
                    {
                        "name": "recall",
                        "arguments": {
                            "op": "read",
                            "event_ids": [NOTE_ID],
                        },
                    }
                ],
            }
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    def send(cmd):
        commands.append(cmd)
        if cmd.get("op") == "play":
            plays.put_nowait(cmd)

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as local,
        _open_app(app) as (rt, client),
    ):
        rt.conversation.chat.client = rt.conversation.speaker.client = local
        speaker = rt.conversation.speaker
        voice = MacVoice(rt, send)
        voice.attach()
        await voice.event(
            {
                "event": "mic",
                "status": "listening",
                "epoch": rt.virtual_media.status(RID)["mic_epoch"],
            }
        )
        assert rt.memory.remember(
            RID, NOTE_ID, NOTE, kind="object", source_robot=RID, witnessed=True
        )
        actual_read = rt.memory.get_episode
        loop = asyncio.get_running_loop()
        reads = []

        def held_read(robot, event):
            row = actual_read(robot, event)
            if event == NOTE_ID:
                assert row.summary == NOTE
                reads.append(event)
                if stage == "lookup" and not recovery:
                    loop.call_soon_threadsafe(entered.set)
                    assert release.wait(8)
                    finished.set()
            return row

        monkeypatch.setattr(rt.memory, "get_episode", held_read)
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}

        async def ask(event, text):
            return await client.post(
                UI + "/turn", headers=csrf, json={"event_id": event, "text": text}
            )

        old = asyncio.create_task(ask("old", "Read my stored note."))
        new = None
        try:
            if stage == "lookup":
                await asyncio.wait_for(entered.wait(), 2)
                assert rt.conversation.has_pending_memory_reads() and not finished.is_set()
                assert len(payloads) == 1 and not syntheses and plays.empty()
                old_clip = None
            else:
                old_clip = await asyncio.wait_for(plays.get(), 3)
                assert old_clip["pcm"] and syntheses == [OLD_NOTE] and len(payloads) == 2
                receipt = speaker.last_playback_receipt_for(RID)
                assert receipt.status == "transmitted" and not receipt.confirmed
            quiet = await asyncio.wait_for(ask("quiet", "Please be quiet for five minutes"), 3)
            assert quiet.status_code == 200 and quiet.json()["action"] == "silence"
            deadline = start + 300
            saved = json.loads((settings.memory_dir / "timed_quiet.json").read_text())
            assert saved["by_robot"][RID]["until_wall"] == deadline
            assert (
                rt.conversation.timed_quiet_active(RID) and not rt.pet.status(RID)["manual_quiet"]
            )
            if stage == "lookup":
                assert rt.conversation.has_pending_memory_reads() and not finished.is_set()
                release.set()
                await rt.conversation.drain_memory_reads()
                assert finished.is_set() and not rt.conversation.has_pending_memory_reads()
                assert len(payloads) == 1 and not syntheses
            else:
                assert speaker.playback_key(RID) is None
                receipt = speaker.last_playback_receipt_for(RID)
                assert receipt.status == "aborted" and not receipt.confirmed
                assert any(c.get("op") == "stop" and c["id"] == old_clip["id"] for c in commands)
            retired = await asyncio.wait_for(old, 3)
            assert retired.status_code == 200 and retired.json()["action"] == "silence"
            assert not retired.json()["text"] and not speaker.spoken and plays.empty()
            assert NOTE not in retired.text

            calls = len(payloads)
            clock.wall = deadline - 1
            assert rt.conversation.timed_quiet_active(RID)
            observation = await client.post(
                API + "/turn",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "event_id": "before-deadline",
                    "text": "I noticed a new desk observation.",
                    "role": "observation",
                    "is_directed": False,
                    "priority": 3,
                },
            )
            assert observation.status_code == 200 and observation.json()["action"] == "silence"
            assert len(payloads) == calls and plays.empty() and not speaker.spoken
            clock.wall = deadline
            assert not rt.conversation.timed_quiet_active(RID)
            recovery = True
            new = asyncio.create_task(ask("fresh", "Read my stored note again."))
            clip = await asyncio.wait_for(plays.get(), 3)
            assert clip["pcm"] and (old_clip is None or clip["id"] != old_clip["id"])
            assert len(payloads) == calls + 2 and len(reads) == 2
            await voice.event({"event": "ended", "id": clip["id"], "played": True})
            reply = await asyncio.wait_for(new, 3)
            assert reply.status_code == 200 and reply.json()["text"] == NEW_NOTE
            assert [row["text"] for row in speaker.spoken] == [NEW_NOTE]
            assert syntheses == ([NEW_NOTE] if stage == "lookup" else [OLD_NOTE, NEW_NOTE])
            assert not rt.coordinator.has_motion_authority(RID)
            print(
                stage,
                "retired",
                retired.json(),
                "active at +299",
                True,
                "expired +300",
                True,
                "reads",
                len(reads),
                "syntheses",
                syntheses,
                "new",
                reply.json(),
            )
        finally:
            release.set()
            for pending in (old, new):
                if pending and not pending.done():
                    pending.cancel()
            await asyncio.gather(*(p for p in (old, new) if p), return_exceptions=True)
            await voice.close()


@pytest.mark.parametrize("phase", ["voice-tool", "voice-playback", "typed-playback"])
async def test_mute_during_actual_tool_or_clip_retires_only_mic_owner(tmp_path, monkeypatch, phase):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    rid = "robot-01"
    path = f"/v1/pet/{rid}"
    auth = {"Authorization": f"Bearer {token}"}
    old_text = "Can you see the red keys now?"
    fresh_text = "Can you see the blue keys now?"
    typed_text = "Give me the typed control response."
    answers = {
        old_text: "I can see a red key.",
        fresh_text: "I can see a blue key.",
        typed_text: "Typed conversation is available.",
    }
    pcm = {reply: bytes((number, 0)) * 320
           for number, reply in enumerate(answers.values(), start=1)}
    prompts, tts, commands, look_calls = [], [], [], []
    plays = asyncio.Queue()
    entered, released, returned = (asyncio.Event() for _ in range(3))

    async def model(request):
        assert request.method == "POST"
        body = json.loads(request.content)
        if str(request.url) == cfg.model_endpoint_url + "/api/chat":
            messages = body["messages"]
            context = json.loads(next(m["content"] for m in reversed(messages)
                                      if m["role"] == "user"))
            text = context["text"]
            assert text in answers, text
            rows = context.get("tool_results") or []
            # Directed desk Look exchanges are model-facing native tool messages.
            if messages[-1]["role"] == "tool":
                assert messages[-1]["tool_name"] == "look"
                rows = [messages[-1]["content"]]
            prompts.append((text, rows))
            if text != typed_text and not rows:
                target = "red keys" if text == old_text else "blue keys"
                return _tools(_call("see", "look", focus=target))
            if text != typed_text:
                row, = rows
                expected_label = "red key" if text == old_text else "blue key"
                if isinstance(row, str):
                    assert row.startswith(expected_label + "."), row
                else:
                    assert row["ok"] and row["data"]["detected"]
                    assert row["data"]["visible_matches"] == [expected_label]
            return _decision("speak", answers[text])
        assert str(request.url) == cfg.kokoro_url + "/v1/audio/speech"
        text = body["input"]
        assert text in pcm and not body["stream"]
        tts.append(text)
        wav = BytesIO()
        with wave.open(wav, "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", ""))
            stream.writeframes(pcm[text])
        return httpx.Response(200, content=wav.getvalue())

    def send(command):
        commands.append(command)
        if command["op"] == "play":
            plays.put_nowait(command)

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider:
        speaker = LocalVirtualSpeaker(cfg, provider)
        runtime = Runtime(cfg, chat=OllamaChat(cfg, provider), speaker=speaker)
        async with _open_app(create_app(cfg, runtime=runtime)) as (rt, client):
            vision = rt.coordinator.vision
            detect = vision.detect

            async def observe(jpeg, label):
                hits = await detect(jpeg, label)
                look_calls.append((label.removesuffix("s"), [hit.observed_label for hit in hits]))
                if phase == "voice-tool" and len(look_calls) == 1:
                    assert look_calls[-1][1] == ["red key"]
                    entered.set()
                    # A dispatched detector result may arrive after its caller is retired.
                    while not released.is_set():
                        try:
                            await released.wait()
                        except asyncio.CancelledError:
                            pass
                    returned.set()
                return hits

            monkeypatch.setattr(vision, "detect", observe)
            voice = MacVoice(rt, send)
            voice.attach()
            media = rt.virtual_media
            old_epoch = media.status(rid)["mic_epoch"]
            assert media.status(rid)["mic_available"]
            await voice.event({"event": "mic", "epoch": old_epoch, "status": "listening"})

            async def phrase(epoch, number, text):
                body = {"epoch": epoch, "phrase": number, "text": text}
                await voice.event({"event": "onset", **body})
                await voice.event({"event": "words", **body})

            async def clip_for(text):
                try:
                    clip = await asyncio.wait_for(plays.get(), 3)
                except TimeoutError:
                    if voice.turn is not None and voice.turn.done() and not voice.turn.cancelled():
                        voice.turn.result()
                    raise AssertionError((phase, text, prompts, tts, commands)) from None
                assert clip["rate"] == 16000 and base64.b64decode(clip["pcm"]) == pcm[answers[text]]
                assert speaker.playback_key(rid) == clip["id"]
                assert not speaker.last_playback_confirmed_for(rid)
                return clip

            async def typed():
                return (await client.post(path + "/turn", headers=auth, json={
                    "text": typed_text, "event_id": "independent-typed-turn",
                })).raise_for_status().json()

            async def change_mic(enabled):
                before = media.status(rid)
                result = (await client.post(
                    path + "/permissions", headers=auth, json={"mic_enabled": enabled},
                )).raise_for_status().json()
                after = media.status(rid)
                assert result["mic_enabled"] == enabled and after["mic_available"] == enabled
                assert result["camera_enabled"] and after["source_epoch"] == before["source_epoch"]
                assert not result["motion_enabled"] and not result["quiet"]
                assert after["mic_epoch"] != before["mic_epoch"]
                await voice.event({"event": "mic", "epoch": after["mic_epoch"],
                                   "status": "listening" if enabled else "muted"})
                return after["mic_epoch"]

            old_task = typed_task = None
            old_clip = None
            try:
                if phase == "typed-playback":
                    typed_task = asyncio.create_task(typed())
                    current = await clip_for(typed_text)
                    # An unrelated, non-interrupting backchannel precedes the mute.
                    await voice.event({"event": "onset", "epoch": old_epoch,
                                       "phrase": 1, "text": "Mm-hmm"})
                    assert voice.turn is None and speaker.playback_key(rid) == current["id"]
                else:
                    await phrase(old_epoch, 1, old_text)
                    old_task = voice.turn
                    assert old_task is not None
                    if phase == "voice-tool":
                        await asyncio.wait_for(entered.wait(), 3)
                        assert not returned.is_set() and not plays.qsize()
                    else:
                        old_clip = await clip_for(old_text)
                cutoff = len(commands)
                muted_epoch = await change_mic(False)
                generation = rt.pet.turn_states[rid].generation
                last_phrase = voice.last_phrase
                prior_prompts = list(prompts)
                await phrase(old_epoch, 90, "RETIRED INPUT MUST NOT REACH MODEL")
                await phrase(muted_epoch, 91, "MUTED INPUT MUST NOT REACH MODEL")
                assert voice.last_phrase == last_phrase
                assert rt.pet.turn_states[rid].generation == generation
                assert prompts == prior_prompts and voice.pending is None
                assert rt.coordinator.voice_blocks_motion() is None
                if old_task is not None:
                    if phase == "voice-tool":
                        released.set()
                        await asyncio.wait_for(returned.wait(), 3)
                    await asyncio.wait_for(asyncio.gather(old_task, return_exceptions=True), 3)
                    assert not speaker.spoken and plays.empty()
                    if old_clip:
                        assert {"op": "stop", "id": old_clip["id"]} in commands[cutoff:]
                        await voice.event({"event": "ended", "id": old_clip["id"], "played": True})
                    else:
                        assert not tts, tts
                    assert not speaker.last_playback_confirmed_for(rid)
                    typed_task = asyncio.create_task(typed())
                    current = await clip_for(typed_text)
                else:
                    # Muting capture while an independent typed reply is in the
                    # sink must not cancel that reply or revoke its completion.
                    assert not typed_task.done() and speaker.playback_key(rid) == current["id"]
                    assert not any(cmd["op"] == "stop" for cmd in commands[cutoff:])
                assert speaker.playback_key(rid) == current["id"]
                await voice.event({"event": "ended", "id": current["id"], "played": True})
                response = await asyncio.wait_for(typed_task, 3)
                assert response["text"] == answers[typed_text]
                assert [row["text"] for row in speaker.spoken] == [answers[typed_text]]
                assert not media.status(rid)["mic_available"]

                new_epoch = await change_mic(True)
                assert len({old_epoch, muted_epoch, new_epoch}) == 3
                before = list(prompts)
                await phrase(old_epoch, 92, "LATE OLD INPUT")
                await phrase(muted_epoch, 93, "LATE MUTED INPUT")
                assert prompts == before and voice.last_phrase == last_phrase
                # Use a real fresh capture epoch, not a fabricated new turn generation.
                await phrase(new_epoch, 2, fresh_text)
                fresh_clip = await clip_for(fresh_text)
                assert fresh_clip["id"] != current["id"]
                await voice.event({"event": "ended", "id": fresh_clip["id"], "played": True})
                await asyncio.wait_for(voice.turn, 3)
                assert [row["text"] for row in speaker.spoken] == [
                    answers[typed_text], answers[fresh_text],
                ]
                expected = [old_text] if phase != "typed-playback" else []
                expected += [typed_text, fresh_text]
                assert [text for text, rows in prompts if not rows] == expected
                assert [text for text, rows in prompts if rows] == (
                    [old_text, fresh_text] if phase == "voice-playback" else [fresh_text]
                )
                expected_looks = [("red key", ["red key"])] if phase != "typed-playback" else []
                expected_looks.append(("blue key", ["blue key"]))
                assert look_calls == expected_looks
                assert speaker.last_playback_confirmed_for(rid)
                assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(rid)
                assert plays.empty()
                print(phase, "epochs", old_epoch, muted_epoch, new_epoch,
                      "model", [text for text, _ in prompts], "tts", tts,
                      "confirmed", [row["text"] for row in speaker.spoken])
            finally:
                released.set()
                await voice.close()
                if typed_task is not None and not typed_task.done():
                    typed_task.cancel()
                    await asyncio.gather(typed_task, return_exceptions=True)


BODY = f"/v1/robots/{RID}"
OLD = "Read body status and tell me a fact about tea."
FRESH = "Tell me a fact about cups."
OLD_REPLY = "Tea leaves come from a plant."
FRESH_REPLY = "A cup can hold tea."


@pytest.mark.parametrize("control", ["motion-off", "stop"])
async def test_control_during_drive_and_held_typed_model(tmp_path, monkeypatch, control):
    operator, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    speaker = SimulatedSpeaker(confirm_playback=True)
    entered, release = asyncio.Event(), asyncio.Event()
    cancelled, returned = asyncio.Event(), asyncio.Event()
    driving, release_drive = asyncio.Event(), asyncio.Event()
    calls, receipts, commands = [], [], []

    async def model(request):
        assert request.url.path == "/api/chat"
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        text = context["text"]
        results = context.get("tool_results", [])
        calls.append((text, bool(results)))
        if text == OLD and not results:
            decision = {"action": "tool", "tool_calls": [
                {"name": "inspect", "arguments": {"target": "status"}},
            ]}
        elif text == OLD:
            receipt, = results
            assert receipt["name"] == "inspect" and receipt["ok"]
            assert receipt["data"]["source"] == "virtual_read_only_status"
            assert receipt["data"]["data"]["armed"] is False
            assert receipt["data"]["verified_motion"] is False
            receipts.append(receipt)
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                # Unresponsive worker may return despite cancellation; the
                # actual turn owner, not a fake provider, must fence publication.
                cancelled.set()
                await release.wait()
            returned.set()
            decision = {"action": "speak", "text": OLD_REPLY}
        else:
            assert text == FRESH
            decision = {"action": "speak", "text": FRESH_REPLY}
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local:
        runtime = await Runtime.create(settings, chat=OllamaChat(settings, local), speaker=speaker)
        async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
            csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}
            op = {"Authorization": f"Bearer {operator}"}
            head = rt.coordinator.heads[RID]
            command = head.command

            async def traced(cmd):
                result = await command(cmd)
                commands.append((cmd, result["ok"], head.world.motor, head.world.armed))
                if cmd.startswith("drive ") and result["ok"]:
                    assert head.world.motor != (0, 0) and head.world.armed
                    driving.set()
                    # Hold only this simulated transport response, after the
                    # real bounded drive starts. HALT uses the original command.
                    await release_drive.wait()
                return result

            monkeypatch.setattr(head, "command", traced)

            async def ask(event, text):
                response = await client.post(UI + "/turn", headers=csrf, json={
                    "event_id": event, "text": text,
                })
                return response.raise_for_status().json()

            async def set_motion(enabled):
                response = await client.post(UI + "/permissions", headers=csrf, json={
                    "motion_enabled": enabled,
                })
                assert response.raise_for_status().json()["motion_enabled"] is enabled

            await set_motion(True)
            old = asyncio.create_task(ask("old-status", OLD))
            fresh = None
            try:
                await asyncio.wait_for(entered.wait(), 2)
                assert len(receipts) == 1 and not speaker.spoken and not old.done()
                generation = rt.pet.turn_states[RID].generation
                (await client.post(BODY + "/enable", headers=op)).raise_for_status()
                assert rt.coordinator.has_motion_authority(RID)
                submitted = (await client.post(BODY + "/move", headers=op, json={
                    "command": "drive 15 15 100",
                })).raise_for_status().json()
                job = rt.coordinator.jobs[submitted["id"]]
                await asyncio.wait_for(driving.wait(), 2)
                assert job.state == "running" and head.world.armed and any(head.world.motor)
                assert not old.done() and not returned.is_set()
                before = len(commands)
                async with asyncio.timeout(1):
                    if control == "stop":
                        (await client.post(UI + "/stop", headers=csrf)).raise_for_status()
                    else:
                        await set_motion(False)
                # The model remains held at this point. Both controls terminate
                # the actual drive, never wait for the provider's permission.
                assert not returned.is_set() and not speaker.spoken
                assert not any(head.world.motor) and not head.world.armed
                assert not rt.coordinator.has_motion_authority(RID)
                assert any(cmd == "halt" and ok for cmd, ok, _, _ in commands[before:])
                assert job.state == "cancelled" and job.result is None
                release_drive.set()

                if control == "stop":
                    assert rt.pet.turn_states[RID].generation > generation
                    fresh = asyncio.create_task(ask("fresh-question", FRESH))
                    answer = await asyncio.wait_for(asyncio.shield(fresh), 2)
                    assert answer["text"] == FRESH_REPLY and speaker.spoken == [(RID, FRESH_REPLY)]
                    assert not returned.is_set()
                else:
                    assert rt.pet.turn_states[RID].generation == generation
                    assert not cancelled.is_set() and not old.done()

                release.set()
                old_result = await asyncio.wait_for(asyncio.shield(old), 2)
                assert returned.is_set()
                if control == "stop":
                    assert old_result["action"] == "silence" and not old_result["text"]
                    assert speaker.spoken == [(RID, FRESH_REPLY)]
                else:
                    assert old_result["action"] == "speak" and old_result["text"] == OLD_REPLY
                    assert speaker.spoken == [(RID, OLD_REPLY)]
                    answer = await ask("fresh-question", FRESH)
                    assert answer["text"] == FRESH_REPLY
                    assert speaker.spoken == [(RID, OLD_REPLY), (RID, FRESH_REPLY)]
                assert speaker.last_playback_confirmed_for(RID)
                assert calls == [(OLD, False), (OLD, True), (FRESH, False)]
                assert not any(cmd.startswith("drive ") for cmd, _, _, _ in commands[before:])
                assert set(rt.coordinator.jobs) == {job.id}
                assert not rt.coordinator.has_motion_authority(RID)
                print("S04", control, "provider cancelled", cancelled.is_set(), "calls", calls,
                      "body", commands, "spoken", speaker.spoken)
            finally:
                release.set()
                release_drive.set()
                await asyncio.gather(old, *([fresh] if fresh else []), return_exceptions=True)
