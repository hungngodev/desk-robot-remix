"""No physical capture, network services or active browser required."""

import asyncio
import base64
import json
import subprocess
import sys
import wave
from contextlib import asynccontextmanager
from io import BytesIO
from unittest.mock import AsyncMock

import desk_robot.memory as memory_module
import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.brain_arbiter import PRIORITY_INITIATIVE
from desk_robot.mac_voice import MacVoice, _device_session, build_helper
from test_memory_tombstone_budget import read_fence
from test_phase2_virtual_pet import _hold_permission_writer, _wait_for_permission_writes
from test_phase7_virtual_sessions import _csrf_from_ui, _make_settings, _open_app, _set_env_tokens


@pytest.mark.skipif(sys.platform != "darwin", reason="requires Apple audio frameworks")
def test_native_pcm_and_muted_session():
    binary = build_helper()
    subprocess.run([binary, "--self-check"], check=True, timeout=15)
    result = subprocess.run(
        [binary], input=b'{"op":"listen","epoch":7,"enabled":false}\n',
        check=True, capture_output=True, timeout=15,
    )
    assert json.loads(result.stdout) == {"event": "mic", "epoch": 7, "status": "muted"}


@pytest.mark.parametrize("tabs, retire", [(0, None), (2, None), (0, "forget"), (0, "stop")])
async def test_single_audio_owner_survives_tab_and_turn_changes(
    tmp_path, monkeypatch, tabs, retire,
):
    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    requests = []
    played = asyncio.Queue()
    out = []
    gate = asyncio.Event()
    generating = asyncio.Event()
    pcm = b"\x00\x10" * 320
    data = BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(pcm)

    def send(cmd):
        out.append(cmd)
        if cmd["op"] == "play":
            played.put_nowait(cmd)

    async def service(request):
        payload = json.loads(request.content)
        if request.url.path == "/api/chat":
            context = json.loads(payload["messages"][-1]["content"])
            requests.append((context["text"], context.get("active_target")))
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "action": "speak", "text": "Hello there.", "active_target": "keys",
            })}})
        assert request.url.path == "/v1/audio/speech"
        assert payload["input"] == "Hello there."
        assert payload["stream"] is False
        # A full sentence took 3.5 s on a cold Mac CPU even though "Hello" passed.
        read_budget = request.extensions["timeout"]["read"]
        if read_budget is not None and read_budget < 3.5:
            raise httpx.ReadTimeout("CPU voice still rendering", request=request)
        generating.set()
        await gate.wait()
        return httpx.Response(200, content=data.getvalue())

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(service)) as provider,
    ):
        rt = app.state.runtime
        rid = settings.robots[0].id
        speaker = rt.conversation.speaker
        rt.conversation.chat.client = speaker.client = provider
        voice = MacVoice(rt, send)
        voice.attach()
        grant, = out
        epoch = grant["epoch"]
        assert grant["enabled"]

        async def event(kind, phrase, **data):
            await voice.event(dict(event=kind, epoch=epoch, phrase=phrase, **data))

        try:
            await event("mic", 0, status="listening")
            await event("onset", 1)
            assert rt.pet._human_active_in_fleet(0)
            await event("words", 1, text="Where are my keys?")
            await event("words", 1, text="Duplicate")
            await asyncio.wait_for(generating.wait(), 2)
            clients = [
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1")
                for _ in range(tabs)
            ]
            for client in clients:
                for _ in range(2):
                    assert (await client.get("/ui")).status_code == 200
            gate.set()
            first = await asyncio.wait_for(played.get(), 2)
            for client in clients:
                await client.aclose()
            assert base64.b64decode(first["pcm"]) == pcm and first["rate"] == 16000
            assert not speaker.last_playback_confirmed_for(rid)
            await event("onset", 2)
            assert out[-1] == {"op": "stop", "id": first["id"]}
            assert not speaker.last_playback_confirmed_for(rid)
            if retire:
                state = rt.pet.turn_states[rid]
                subject = state.pending_target_reference
                assert subject is not None and subject.text == "keys"
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
                    headers={"Authorization": f"Bearer {token}"},
                ) as operator:
                    if retire == "forget":
                        response = await operator.post(
                            f"/v1/pet/{rid}/forget", json={"event_ids": [subject.source_event_id]},
                        )
                    else:
                        response = await operator.post(f"/v1/robots/{rid}/stop")
                    response.raise_for_status()
                assert state.pending_target is None
                if retire == "stop":
                    assert state.active_target is None
                    return
            await event("words", 2, text="Actually the red ones.")
            second = await asyncio.wait_for(played.get(), 2)
            assert second["id"] != first["id"]
            await event("ended", 1, id=first["id"], played=True)
            assert not speaker.last_playback_confirmed_for(rid)
            await event("ended", 2, id=second["id"], played=True)
            await asyncio.wait_for(voice.turn, 2)
            assert speaker.last_playback_confirmed_for(rid)
            assert len(speaker.spoken) == 1
            assert requests == [
                ("Where are my keys?", None),
                ("Actually the red ones.", None if retire else "keys"),
            ]
            assert not settings.robots[0].motion_enabled
        finally:
            await voice.close()
        assert speaker.output is None and rt.coordinator.voice_blocks_motion() is None


async def test_current_mac_voice_synthesis_failure_vs_voluntary_silence(
    tmp_path, monkeypatch, caplog,
):
    import logging

    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    settings.voice_vision_tools_enabled = False
    app = create_app(settings)
    commands, requests = [], []
    played = asyncio.Queue()
    voice_ready = False
    pcm = b"\0\0" * 160
    data = BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(pcm)

    def send(cmd):
        commands.append(cmd)
        if cmd["op"] == "play":
            played.put_nowait(cmd)

    async def service(request):
        payload = json.loads(request.content)
        if request.url.path == "/api/chat":
            text = json.loads(payload["messages"][-1]["content"])["text"]
            requests.append(("model", text))
            if text == "Question while model service is unavailable.":
                return httpx.Response(503, json={"error": "private fake model diagnostic"})
            decision = (
                {"action": "silence", "text": ""} if text == "No response needed."
                else {"action": "speak", "text": "One local answer."}
            )
            return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})
        assert request.url.path == "/v1/audio/speech"
        requests.append(("synthesis", payload["voice"]))
        return httpx.Response(
            200 if voice_ready else 404,
            content=(
                data.getvalue() if voice_ready else b'{"error":"private fake voice diagnostic"}'
            ),
        )

    def relevant_warnings():
        return [record.getMessage() for record in caplog.records if (
            record.levelno >= logging.WARNING and record.name in {
                "desk_robot.mac_voice", "desk_robot.simulator",
                "desk_robot.pet_brain", "desk_robot.conversation",
            }
        )]

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(service), trust_env=False) as provider,
    ):
        rt = app.state.runtime
        speaker = rt.conversation.speaker
        rt.conversation.chat.client = speaker.client = provider
        voice = MacVoice(rt, send)
        voice.attach()
        rid = voice.rid
        epoch = commands[-1]["epoch"]
        await voice.event(dict(event="mic", status="listening", epoch=epoch))
        async def phrase(number, text):
            await voice.event(dict(event="onset", phrase=number, epoch=epoch))
            await voice.event(dict(event="words", phrase=number, epoch=epoch, text=text))

        try:
            caplog.clear()
            await phrase(1, "No response needed.")
            await asyncio.wait_for(voice.turn, 2)
            assert relevant_warnings() == [] and played.empty()
            assert speaker.last_playback_receipt_for(rid) is None

            caplog.clear()
            await phrase(2, "Question while model service is unavailable.")
            await asyncio.wait_for(voice.turn, 2)
            assert relevant_warnings() == [
                "Pip could not finish the local voice turn. Check the model service."
            ]
            assert played.empty() and speaker.last_playback_receipt_for(rid) is None

            caplog.clear()
            await phrase(3, "Now answer when voice synthesis is unavailable.")
            await asyncio.wait_for(voice.turn, 2)
            assert requests[-1] == ("synthesis", settings.robots[0].voice)
            receipt = speaker.last_playback_receipt_for(rid)
            assert receipt.status == "aborted" and not receipt.confirmed
            assert not speaker.audio_available and not speaker.spoken and played.empty()
            assert rt.mac_mic == "listening"  # mic state, not provider readiness
            outcomes = {r.event_id:r for r in rt.memory.list_outcomes(rid)}
            assert outcomes[f"mac_{voice.owner}_1"].outcome == "silence"
            assert outcomes[f"mac_{voice.owner}_3"].outcome == "suppressed"
            failed_warnings = relevant_warnings()
            assert failed_warnings == [
                "Local voice synthesis unavailable. Check Kokoro and the selected voice. "
                "Typed chat is still available."
            ]

            voice_ready = True
            caplog.clear()
            await phrase(4, "Try a fresh genuine request with the same voice.")
            clip = await asyncio.wait_for(played.get(), 2)
            assert base64.b64decode(clip["pcm"]) == pcm
            assert speaker.audio_available and not speaker.last_playback_confirmed_for(rid)
            await voice.event(dict(event="ended", id=clip["id"], played=True))
            await asyncio.wait_for(voice.turn, 2)
            assert speaker.last_playback_confirmed_for(rid)
            assert len(speaker.spoken) == 1 and relevant_warnings() == []
            outcomes = {r.event_id:r for r in rt.memory.list_outcomes(rid)}
            assert outcomes[f"mac_{voice.owner}_4"].outcome == "spoken_confirmed"
            assert len([c for c in commands if c["op"] == "play"]) == 1
            assert len(requests) == 6 and requests[-1] == (
                "synthesis", settings.robots[0].voice,
            )
        finally:
            await voice.close()

@pytest.mark.parametrize("interrupt", ["mute", "timed_quiet", "correction"])
async def test_retired_mac_synthesis_failure_is_not_a_current_warning(
    tmp_path, monkeypatch, caplog, interrupt,
):
    op, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    commands = []
    played = asyncio.Queue()
    fresh_pcm = b"\x01\x00" * 160

    def send(command):
        commands.append(command)
        if command["op"] == "play":
            played.put_nowait(command)

    synth_started, synth_cancelled, release = (asyncio.Event() for _ in range(3))

    async def service(request):
        if request.url.path == "/api/chat":
            question = json.loads(json.loads(request.content)["messages"][-1]["content"])["text"]
            answer = ("The red ones." if question == "Actually, the red ones."
                      else "A reply from the older turn.")
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "action": "speak", "text": answer,
            })}})
        assert request.url.path == "/v1/audio/speech"
        synth_started.set()
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                # An adapter can finish an attempted HTTP request after its owner retired.
                synth_cancelled.set()
        if interrupt == "correction":
            fresh = json.loads(request.content)["input"] == "The red ones."
            return httpx.Response(200, content=_wav_for_replay(fresh_pcm if fresh else bytes(320)))
        return httpx.Response(404, json={"error": "late voice failure"})

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(service), trust_env=False) as local,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1",
            trust_env=False,
        ) as operator,
    ):
        rt = app.state.runtime
        speaker = rt.conversation.speaker
        rt.conversation.chat.client = speaker.client = local
        voice = MacVoice(rt, send)
        voice.attach()
        rid = voice.rid
        epoch = commands[-1]["epoch"]
        await voice.event(dict(event="mic", status="listening", epoch=epoch))
        old = None
        try:
            await voice.event(dict(event="onset", phrase=1, epoch=epoch))
            await voice.event(dict(event="words", phrase=1, epoch=epoch, text="Older reply."))
            old = voice.turn
            await asyncio.wait_for(synth_started.wait(), 2)
            caplog.clear()
            if interrupt == "mute":
                muted = await operator.post(
                    f"/v1/pet/{rid}/permissions", headers={"Authorization": f"Bearer {op}"},
                    json={"mic_enabled": False},
                )
                assert muted.status_code == 200
                assert not rt.virtual_media.status(rid)["mic_available"]
            else:
                await voice.event(dict(event="onset", phrase=2, epoch=epoch))
                words = ("Actually, the red ones." if interrupt == "correction"
                         else "Please be quiet for five minutes.")
                await voice.event(dict(event="words", phrase=2, epoch=epoch, text=words))
                if interrupt == "timed_quiet":
                    await asyncio.wait_for(voice.turn, 2)
                    assert rt.conversation.timed_quiet_active(rid)
            await asyncio.wait_for(synth_cancelled.wait(), 2)
            release.set()
            await asyncio.gather(old, return_exceptions=True)
            if interrupt == "correction":
                clip = await asyncio.wait_for(played.get(), 2)
                assert base64.b64decode(clip["pcm"]) == fresh_pcm
                await voice.event(dict(event="ended", id=clip["id"], played=True))
                await asyncio.wait_for(voice.turn, 2)
                assert played.empty() and speaker.last_playback_confirmed_for(rid)
                return
            assert not any(c["op"] == "play" for c in commands)
            assert not speaker.last_playback_confirmed_for(rid)
            assert "Local voice synthesis unavailable" not in caplog.text
        finally:
            release.set()
            if old is not None and not old.done():
                await asyncio.gather(old, return_exceptions=True)
            await voice.close()


@pytest.mark.parametrize("case", [
    "positive_then_negative", "positive_then_positive", "manual_then_negative",
    "sealed_speak", "sealed_silence", "reset",
])
async def test_native_outcome_style_requires_exact_confirmed_event(tmp_path, monkeypatch, case):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    monkeypatch.setattr(memory_module, "_MAX_DELETED_EPISODE_IDS", 2)
    settings = _make_settings(tmp_path, two_pets=True)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    app = create_app(settings)
    rid, peer = "robot-01", "robot-02"
    path = f"/v1/pet/{rid}"
    plays = asyncio.Queue()
    pcm = b"\x10\x00" * 320
    audio = BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(pcm)
    action = "silence" if case == "sealed_silence" else "speak"
    reply_text = "The synthetic note is here." if action == "speak" else ""
    request_paths = []

    async def service(request):
        request_paths.append(request.url.path)
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "action": action, "text": reply_text,
            })}})
        assert request.url.path == "/v1/audio/speech"
        assert json.loads(request.content)["input"] == reply_text
        return httpx.Response(200, content=audio.getvalue())

    def send(command):
        if command["op"] == "play":
            plays.put_nowait(command)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(service), trust_env=False) as provider,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
            headers={"Authorization": f"Bearer {token}"}, trust_env=False,
        ) as user,
    ):
        rt = app.state.runtime
        memory = rt.memory
        speaker = rt.conversation.speaker
        rt.conversation.chat.client = speaker.client = provider
        voice = MacVoice(rt, send)
        voice.attach()
        pending = None
        prefix = "exact-style-" + "x" * 70
        first, second = prefix + "-a", prefix + "-b"
        assert first[:64] == second[:64]
        value = {"role": "human", "outcome": "spoken"}

        def style(robot=rid):
            return next(
                (h for h in memory.list_habits(robot) if h.key == "last_response_style"), None,
            )

        async def post(route, data=None):
            return (await user.post(route, json=data)).raise_for_status().json()

        async def manual(robot=rid):
            await post(f"/v1/pet/{robot}/habits", {
                "key": "last_response_style", "value": value, "source": "manual",
            })
            return style(robot)

        async def begin(event):
            nonlocal pending
            pending = asyncio.create_task(post(path + "/turn", {
                "event_id": event, "text": "Please answer about the note.",
            }))
            if action == "silence":
                return None
            clip = await asyncio.wait_for(plays.get(), 3)
            assert base64.b64decode(clip["pcm"]) == pcm
            return clip

        async def finish(clip, confirmed=True):
            if clip is not None:
                await voice.event({"event": "ended", "id": clip["id"], "played": confirmed})
            answer = await asyncio.wait_for(pending, 4)
            assert answer["action"] == action and answer["text"] == reply_text
            assert speaker.last_playback_confirmed_for(rid) is (clip is not None and confirmed)
            return answer

        def outcomes(event):
            return [row for row in memory.list_outcomes(rid) if row.event_id == event]

        try:
            await post(path + "/start")
            await voice.event({"event": "mic", "status": "listening",
                               "epoch": rt.virtual_media.status(rid)["mic_epoch"]})
            peer_before = await manual(peer)
            unrelated = memory.set_habit(rid, "unrelated_style_control", "kept", source="manual")
            for event in (first, second):
                assert memory.remember(rid, event, "Synthetic retained note.", kind="heard_human",
                                       source_robot=rid, witnessed=True)

            if case.startswith("sealed_"):
                before = await manual()
                for event in (first, second):
                    old = memory.record_outcome(rid, event_id=event, cue="Private prior cue",
                                                chosen_action="silence", outcome="silence")
                    await post(path + "/forget", {"event_ids": [event]})
                    assert memory.get_outcome(rid, old.id) is None
                    assert len(outcomes(event)) == 1 and not outcomes(event)[0].cue
                assert read_fence(memory.root, rid) == (2, 1)
                fresh = "fresh-reply-after-seal"
                await finish(await begin(fresh))
                assert request_paths == ["/api/chat"] + (
                    ["/v1/audio/speech"] if action == "speak" else []
                )
                assert not outcomes(fresh) and style() == before
                checkin = memory.record_outcome(rid, cue="reminder:ambiguous_checkin",
                                                chosen_action="checkin", outcome="spoken")
                assert memory.get_outcome(rid, checkin.id) == checkin
            elif case == "manual_then_negative":
                before = await manual()
                await finish(await begin(second), confirmed=False)
                assert len(outcomes(second)) == 1 and outcomes(second)[0].outcome == "spoken"
                assert style() == before
                await post(path + "/forget", {"event_ids": [second]})
                assert style() == before
            else:
                clip_a = await begin(first)
                await finish(clip_a)
                before = style()
                assert before is not None and before.source == "confirmed_outcome"
                assert len(outcomes(first)) == 1
                assert outcomes(first)[0].outcome == "spoken_confirmed"
                clip_b = await begin(second)
                assert clip_a["id"] != clip_b["id"]
                if case == "reset":
                    profile = (await user.get(path + "/profile")).raise_for_status().json()
                    reset = await post(path + "/habits/reset")
                    assert reset["removed"] == 2 and reset["character_preserved"]
                    current = (await user.get(path + "/profile")).raise_for_status().json()
                    assert not current["learned_habits"]
                    assert all(current[key] == profile[key] for key in (
                        "character", "preferences", "revision",
                    ))
                    await manual()
                await finish(clip_b, confirmed=case != "positive_then_negative")
                assert len(outcomes(second)) == 1
                assert outcomes(second)[0].outcome == (
                    "spoken" if case == "positive_then_negative" else "spoken_confirmed"
                )
                if case == "positive_then_negative":
                    assert style() == before
                    learned = {"signal": "positive", "event_id": first[:64]}
                    for event, feedback in ((first, "Helpful"), (second, "Not helpful")):
                        row, = outcomes(event)
                        result = await post(path + "/feedback", {
                            "event_id": event, "outcome_id": row.id, "feedback": feedback,
                        })
                        assert (result["updated"], result["outcome_id"]) == (1, row.id)
                        assert memory.get_outcome(rid, row.id).feedback == feedback
                        assert memory.feedback_source_event(rid, learned) == first
                    await voice.event({"event": "ended", "id": clip_b["id"], "played": True})
                    assert not speaker.last_playback_confirmed_for(rid)
                    assert outcomes(second)[0].outcome == "spoken"
                    assert memory.feedback_source_event(rid, learned) == first
                    await post(path + "/forget", {"event_ids": [second]})
                    assert style() == before
                    assert memory.feedback_source_event(rid, learned) == first
                    (await user.delete(path + "/memories/" + first)).raise_for_status()
                    assert style() is None
                    assert all(h.key != "feedback_signal" for h in memory.list_habits(rid))
                elif case == "positive_then_positive":
                    after = style()
                    assert after is not None and after.source == "confirmed_outcome"
                    await post(path + "/forget", {"event_ids": [first]})
                    assert style() == after
                    (await user.delete(path + "/memories/" + second)).raise_for_status()
                    assert style() is None
                else:
                    assert style() is not None and style().source == "confirmed_outcome"
                    manual_after = await manual()
                    await post(path + "/forget", {"event_ids": [second]})
                    assert style() == manual_after
            assert style(peer) == peer_before
            if case != "reset":
                assert unrelated in memory.list_habits(rid)
            assert not rt.coordinator.has_motion_authority(rid)
        finally:
            if pending is not None and not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            await voice.close()


@pytest.mark.parametrize("loss", ["mute", "fault", "swap", "sleep", "quit", "stop"])
async def test_mac_late_words_cannot_start_a_turn(tmp_path, monkeypatch, loss):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        rt = app.state.runtime
        voice = MacVoice(rt, lambda _: None)
        voice.attach()
        rid = voice.rid
        media = rt.virtual_media
        epoch = media.status(rid)["mic_epoch"]
        phrase = dict(epoch=epoch, phrase=1)
        await voice.event(dict(event="mic", status="listening", **phrase))
        await voice.event(dict(event="onset", **phrase))
        if loss == "mute":
            await voice.event(dict(event="toggle", **phrase))
            assert not media.status(rid)["mic_available"]
            media.set_mic_enabled(rid, True)
        elif loss == "fault":
            media.report_fault(rid, "mic", "disconnected")
            media.clear_fault(rid, "mic")
        elif loss == "swap":
            media.retire_device(rid)
        elif loss == "sleep":
            await voice.event(dict(event="mic", status="sleeping", **phrase))
            await voice.event(dict(event="mic", status="listening", **phrase))
        elif loss == "stop":
            rt._preempt_robot_turn(rid)
        else:
            await voice.close()
        await voice.event(dict(event="words", text="late input", **phrase))
        assert voice.turn is None and rt.coordinator.voice_blocks_motion() is None
        await voice.close()


@pytest.mark.parametrize("interrupt", ["mute", "stop"])
async def test_voice_ownership_is_fixed_before_speaker_cleanup(tmp_path, monkeypatch, interrupt):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        rt = app.state.runtime
        voice = MacVoice(rt, lambda _: None)
        voice.attach()
        rid = voice.rid
        epoch = rt.virtual_media.status(rid)["mic_epoch"]
        phrase = dict(epoch=epoch, phrase=1)
        started, release = asyncio.Event(), asyncio.Event()

        async def hold(_):
            started.set()
            await release.wait()

        monkeypatch.setattr(rt.pet, "_cancel_speech", hold)
        await voice.event(dict(event="mic", status="listening", **phrase))
        start = asyncio.create_task(voice.event(dict(event="onset", **phrase)))
        try:
            await asyncio.wait_for(started.wait(), 2)
            if interrupt == "stop":
                rt._preempt_robot_turn(rid)
            else:
                rt.virtual_media.set_mic_enabled(rid, False)
            release.set()
            await start
            await voice.event(dict(event="words", text="stale command", **phrase))
            assert voice.turn is None
            assert rt.pet.turn_states[rid].try_advance(priority=3) is not None
        finally:
            release.set()
            await voice.close()


@pytest.mark.parametrize("resists_cancellation", [False, True])
async def test_mac_operator_stop_owns_the_obsolete_model_turn(
    tmp_path, monkeypatch, resists_cancellation,
):
    op, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    monkeypatch.delenv(settings.speech_bridge_token_env, raising=False)
    app = create_app(settings)
    entered, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    requests, synthesized, commands = [], [], []
    played = asyncio.Queue()
    old_text, fresh_text = "Where is my notebook?", "Tell me about a cup."
    old_reply, fresh_reply = "The old answer.", "A cup can hold tea."
    pcm = b"\x00\x10" * 320
    data = BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(pcm)

    async def service(request):
        payload = json.loads(request.content)
        if request.url.path == "/api/chat":
            context = json.loads(payload["messages"][-1]["content"])
            text = context["text"]
            requests.append(text)
            if text == old_text:
                entered.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    if not resists_cancellation:
                        raise
                    await release.wait()
                answer = old_reply
            else:
                assert text == fresh_text
                answer = fresh_reply
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "action": "speak", "text": answer,
            })}})
        assert request.url.path == "/v1/audio/speech"
        synthesized.append(payload["input"])
        return httpx.Response(200, content=data.getvalue())

    def send(command):
        commands.append(command)
        if command["op"] == "play":
            played.put_nowait(command)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(service), trust_env=False) as provider,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1",
            headers={"Authorization": f"Bearer {op}"}, trust_env=False,
        ) as user,
    ):
        rt = app.state.runtime
        speaker = rt.conversation.speaker
        rt.conversation.chat.client = speaker.client = provider
        voice = MacVoice(rt, send)
        voice.attach()
        rid = voice.rid
        grant, = commands
        epoch = grant["epoch"]
        assert grant["enabled"]
        closing = None

        async def event(kind, phrase, **body):
            await voice.event(dict(event=kind, epoch=epoch, phrase=phrase, **body))

        try:
            assert (await user.post(f"/v1/pet/{rid}/start")).raise_for_status().json()["enabled"]
            await event("mic", 0, status="listening")
            await event("onset", 1)
            await event("words", 1, text=old_text)
            await asyncio.wait_for(entered.wait(), 2)
            old = voice.turn
            generation = rt.pet.turn_states[rid].generation
            assert old is not None and not old.done()

            (await user.post(f"/v1/robots/{rid}/stop")).raise_for_status()
            assert not rt.pet.states[rid].enabled
            assert rt.pet.turn_states[rid].generation > generation
            await asyncio.wait_for(cancelled.wait(), 1)
            assert synthesized == [] and played.empty()
            assert rt.virtual_media.status(rid)["mic_epoch"] == epoch
            assert len([cmd for cmd in commands if cmd["op"] == "listen"]) == 1

            if resists_cancellation:
                # Urgent STOP does not wait on a cancellation-resistant model,
                # but its obsolete owner must not disappear from shutdown.
                assert not old.done()
                assert rt.pet._owned_task_meta[old] == (rid, "mac_voice_turn")
                assert (await user.post(f"/v1/pet/{rid}/start")).status_code == 409
                closing = asyncio.create_task(voice.close())
                await asyncio.sleep(0.02)
                assert not closing.done() and not old.done()
                release.set()
                await asyncio.wait_for(closing, 2)
                assert old.done() and old not in rt.pet._owned_tasks
                assert synthesized == [] and played.empty()
            else:
                await asyncio.wait_for(asyncio.gather(old, return_exceptions=True), 2)
                assert old.cancelled() and old not in rt.pet._owned_tasks
                restarted = (await user.post(f"/v1/pet/{rid}/start")).raise_for_status().json()
                assert restarted["enabled"]
                # Same healthy mic session can admit a distinct new phrase.
                await event("onset", 2)
                await event("words", 2, text=fresh_text)
                result = await asyncio.wait_for(played.get(), 2)
                assert base64.b64decode(result["pcm"]) == pcm
                await event("ended", 2, id=result["id"], played=True)
                await asyncio.wait_for(voice.turn, 2)
                assert synthesized == [fresh_reply] and requests == [old_text, fresh_text]
                assert speaker.last_playback_confirmed_for(rid)

            assert not rt.coordinator.has_motion_authority(rid)
        finally:
            release.set()
            if closing is not None:
                await asyncio.gather(closing, return_exceptions=True)
            else:
                await voice.close()


@pytest.mark.parametrize("cancel_close", [False, True])
async def test_device_teardown_reaps_stalled_helper(tmp_path, monkeypatch, cancel_close):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    # Same protocol in both arms. Simulate stalled EOF cleanup, with a hard exit of its own.
    helper = """
import json, sys, threading
grant = json.loads(input())
print(json.dumps(dict(event="mic", epoch=grant["epoch"], status="listening")), flush=True)
sys.stdin.read()
threading.Event().wait(12)
"""
    async with _open_app(create_app(settings)) as (rt, _):
        ready = asyncio.get_running_loop().create_future()
        leave, waiting = asyncio.Event(), asyncio.Event()
        event = MacVoice.event

        async def observe(voice, message):
            await event(voice, message)
            if message.get("event") == "mic" and not ready.done():
                ready.set_result((voice, asyncio.current_task()))

        monkeypatch.setattr(MacVoice, "event", observe)
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", helper,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )
        wait = proc.wait

        async def observe_wait():
            waiting.set()
            return await wait()

        async def session():
            async with _device_session(rt, proc):
                await leave.wait()

        monkeypatch.setattr(proc, "wait", observe_wait)
        closing = asyncio.create_task(session())
        reader = None
        try:
            voice, reader = await asyncio.wait_for(asyncio.shield(ready), 3)
            assert rt.mac_mic == "listening" and rt.conversation.speaker.output is voice
            leave.set()
            await asyncio.wait_for(waiting.wait(), 2)
            assert proc.stdin.is_closing() and proc.returncode is None
            if cancel_close:
                closing.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(asyncio.shield(closing), 5)
            else:
                await asyncio.wait_for(asyncio.shield(closing), 5)
            # Allow independently owned cleanup to use the real two-second fallback.
            done, _ = await asyncio.wait({reader}, timeout=3)
            assert done and proc.returncode is not None, (proc.returncode, voice.connected)
            assert not voice.connected and rt.conversation.speaker.output is None
            assert rt.virtual_media.mic_changed is None and rt.mic_permission_choice is None
            assert rt.mac_mic == "unavailable"
        finally:
            leave.set()
            proc.stdin.close()
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await asyncio.wait_for(wait(), 3)
            await asyncio.gather(closing, return_exceptions=True)
            if reader is not None:
                await asyncio.gather(reader, return_exceptions=True)


@pytest.mark.parametrize("followup_channel", [
    "typed", "voice", "during_synthesis", "replace_during_synthesis",
])
async def test_reader_failure_closes_input_and_keeps_typed_pet_available(
    tmp_path, monkeypatch, followup_channel,
):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    helper = """
import sys, json
grant = json.loads(input())
print(json.dumps(dict(event='mic', epoch=grant['epoch'], status='listening')), flush=True)
print(json.dumps(dict(event='onset', epoch=grant['epoch'], phrase=1)), flush=True)
sys.stdin.read()
"""
    prompts = []
    answer = "How about Moon Garden?"
    reason = "It sounds peaceful."

    async def planner(request):
        messages = json.loads(request.content)["messages"]
        prompts.append(json.loads(messages[-1]["content"]))
        reply = reason if followup_channel != "typed" and len(prompts) == 2 else answer
        return httpx.Response(200, json={"message": {"content": reply}})

    async with (
        _open_app(app) as (rt, client),
        httpx.AsyncClient(transport=httpx.MockTransport(planner), trust_env=False) as provider,
    ):
        rt.conversation.chat.client = provider
        _silent_clip(rt.conversation.speaker, monkeypatch)

        async def failed(_):
            raise TimeoutError

        finish_interruption = rt.pet.finish_interruption
        monkeypatch.setattr(rt.pet, "finish_interruption", failed)
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", helper,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )
        async with _device_session(rt, proc):
            assert await asyncio.wait_for(proc.wait(), timeout=3) == 0
            assert rt.mac_mic == "unavailable"
            assert rt.virtual_media.mic_changed is None
            assert rt.coordinator.voice_blocks_motion() is None
            assert rt.conversation.speaker.output is None

        monkeypatch.setattr(rt.pet, "finish_interruption", finish_interruption)
        page = await client.get("/ui")
        headers = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui(page.text)}
        question = "Suggest a name for my puzzle."
        speaker = rt.conversation.speaker
        clips = asyncio.Queue()

        def send(command):
            if command["op"] == "play":
                clips.put_nowait(command["id"])

        async def typed(text):
            response = await client.post(
                "/ui/api/pet/robot-01/turn", headers=headers, json={"text": text},
            )
            assert response.status_code == 200 and response.json()["text"] == answer

        async def complete(voice, task):
            key = await asyncio.wait_for(clips.get(), 3)
            receipt = speaker.last_playback_receipt_for(voice.rid)
            assert receipt.status == "transmitted" and not receipt.confirmed
            await voice.event(dict(event="ended", id=key, played=True))
            await asyncio.wait_for(task, 3)
            assert speaker.last_playback_confirmed_for(
                voice.rid, utterance_id=receipt.utterance_id,
            )
            return receipt.utterance_id

        pending = None
        release = asyncio.Event()
        previous = MacVoice(rt, send) if followup_channel == "replace_during_synthesis" else None
        if followup_channel.endswith("during_synthesis"):
            entered = asyncio.Event()
            synthesize = speaker.synthesize

            async def hold(robot, text):
                if text == answer:
                    assert speaker.output is previous
                    entered.set()
                    await release.wait()
                return await synthesize(robot, text)

            monkeypatch.setattr(speaker, "synthesize", hold)
        else:
            await typed(question)
        if followup_channel == "typed":
            await typed("Why that name?")
            assert not speaker.spoken
        else:
            fresh = MacVoice(rt, send)
            try:
                if previous is not None:
                    previous.attach()
                    await _menu_ack(previous, True)
                if followup_channel.endswith("during_synthesis"):
                    pending = asyncio.create_task(typed(question))
                    await asyncio.wait_for(entered.wait(), 3)
                    started = speaker.last_playback_receipt_for(fresh.rid)
                    assert started.status == "admitted" and not pending.done()
                if previous is not None:
                    await previous.close()
                    retired = speaker.last_playback_receipt_for(fresh.rid)
                    assert retired.status == "aborted" and not retired.confirmed
                    assert retired.utterance_id == started.utterance_id
                assert not speaker.spoken and clips.empty()
                fresh.attach()
                await _menu_ack(fresh, True)
                if pending is not None:
                    release.set()
                    if previous is None:
                        assert await complete(fresh, pending) == started.utterance_id
                    else:
                        await asyncio.wait_for(pending, 3)
                        assert clips.empty() and not speaker.spoken
                        assert speaker.last_playback_receipt_for(fresh.rid) == retired
                        assert speaker.playback_key(fresh.rid) is None
                epoch = fresh.media.status(fresh.rid)["mic_epoch"]
                await fresh.event(dict(event="onset", epoch=epoch, phrase=1))
                await fresh.event(dict(event="words", epoch=epoch, phrase=1, text="Why that name?"))
                await complete(fresh, fresh.turn)
                expected = [answer, reason] if followup_channel == "during_synthesis" else [reason]
                assert [row["text"] for row in speaker.spoken] == expected and clips.empty()
            finally:
                release.set()
                await fresh.close()
                if previous is not None and previous.connected:
                    await previous.close()
                if pending is not None:
                    if not pending.done():
                        pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
        first, followup = prompts
        assert first["text"] == question and followup["text"] == "Why that name?"
        assert followup["prior_dialogue"] == [
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer},
        ]


@pytest.mark.parametrize(("command", "partial"), [
    ("Pip, stop!", False), ("Please stop.", True), ("Dừng lại.", False),
    ("Pip dừng lại!", True), ("Pip, DU\u031b\u0300NG LA\u0323I!", True),
])
async def test_mac_stop_and_timed_quiet_work_while_model_is_down(
    tmp_path, monkeypatch, command, partial,
):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        rt = app.state.runtime
        stop = AsyncMock()
        voice = MacVoice(rt, lambda _: None, stop)
        voice.attach()
        rid = voice.rid
        epoch = rt.virtual_media.status(rid)["mic_epoch"]
        decide = AsyncMock(side_effect=AssertionError("model cannot be required for controls"))
        monkeypatch.setattr(rt.conversation.chat, "decide", decide)
        try:
            await voice.event(dict(event="mic", status="listening", epoch=epoch))
            await voice.event(dict(event="onset", epoch=epoch, phrase=1))
            for other in ("dùng lại", "Pip, đừng lại", "can you say stop"):
                await voice.event(dict(event="partial", epoch=epoch, phrase=1, text=other))
            stop.assert_not_awaited()
            if partial:
                await voice.event(dict(event="partial", epoch=epoch, phrase=1, text=command))
                stop.assert_awaited_once_with(rid, quiet=False, explicit_recovery=False)
            await voice.event(dict(event="words", epoch=epoch, phrase=1, text=command))
            await voice.event(dict(event="onset", epoch=epoch, phrase=2))
            await voice.event(dict(
                event="words", epoch=epoch, phrase=2, text="Be quiet for five minutes.",
            ))
            await asyncio.wait_for(voice.turn, 2)
            stop.assert_awaited_once_with(rid, quiet=False, explicit_recovery=False)
            assert rt.conversation.timed_quiet_active(rid)
            decide.assert_not_awaited()
        finally:
            await voice.close()


@asynccontextmanager
async def _mac_menu(tmp_path, monkeypatch, initial=None):
    op, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    async with _open_app(create_app(settings)) as (rt, client):
        client.headers.update({"Authorization": "Bearer " + op})
        (await client.get("/ui")).raise_for_status()
        if initial is not None:
            (await client.post("/v1/pet/robot-01/permissions", json={
                "mic_enabled": initial,
            })).raise_for_status()
        sent = []
        voice = MacVoice(rt, sent.append)
        voice.attach()
        try:
            yield rt, client, voice, sent
        finally:
            await voice.close()


async def _saved_mic(rt):
    def read():
        with rt.memory._connect("robot-01") as db:
            return db.execute(
                "SELECT mic_enabled FROM pet_settings WHERE singleton=1",
            ).fetchone()[0]
    return await asyncio.to_thread(read)


async def _fail_mic_save(rt, *, enabled):
    def install():
        with rt.memory._connect("robot-01") as db:
            db.execute(
                f"CREATE TRIGGER menu_save_failure BEFORE INSERT ON pet_settings "
                f"WHEN NEW.mic_enabled = {int(enabled)} "
                "BEGIN SELECT RAISE(ABORT,'synthetic menu write refused'); END",
            )
    await asyncio.to_thread(install)


async def _restore_mic_save(rt):
    def remove():
        with rt.memory._connect("robot-01") as db:
            db.execute("DROP TRIGGER menu_save_failure")
    await asyncio.to_thread(remove)


async def _menu_ack(voice, enabled):
    status = voice.media.status(voice.rid)
    assert status["mic_enabled"] is enabled
    await voice.event({"event": "mic", "epoch": status["mic_epoch"],
                       "status": "listening" if enabled else "muted"})


async def _menu_toggle(voice, *, retry=None):
    status = voice.media.status(voice.rid)
    epoch = status["mic_epoch"]
    if retry is None and status["mic_enabled"]:
        # Swift retires acquisition before an ordinary mute toggle.
        await voice.event({"event": "mic", "epoch": epoch, "status": "muted"})
    event = {"event": "toggle", "epoch": epoch}
    if retry is not None:
        event["retry"] = retry
    await voice.event(event)


@pytest.mark.parametrize("initial", [True, False])
async def test_mac_menu_retries_exact_failed_choice_without_erasing_notice(
    tmp_path, monkeypatch, initial,
):
    desired = not initial
    choice = "ON" if desired else "OFF"
    state_path = "/ui/api/pet/robot-01/state"
    async with _mac_menu(tmp_path, monkeypatch, initial) as (rt, client, voice, sent):
        assert (await _saved_mic(rt)) == int(initial)
        await _menu_ack(voice, initial)
        old_epoch = voice.media.status(voice.rid)["mic_epoch"]
        await _fail_mic_save(rt, enabled=desired)
        start = len(sent)
        await _menu_toggle(voice)
        await _menu_ack(voice, False)
        live = (await client.get(state_path)).raise_for_status().json()
        epoch = live["media"]["mic_epoch"]
        assert live["media"]["mic_enabled"] is False
        assert f"{choice} not saved" in live["mac_mic"]
        assert (await _saved_mic(rt)) == int(initial)
        assert sent[-1] == {"op": "mic_save", "epoch": epoch, "retry": desired}
        assert not any(m["op"] == "listen" and m["enabled"] for m in sent[start:])
        await voice.event({"event": "mic", "epoch": min(old_epoch, epoch - 1),
                           "status": "listening"})
        assert f"{choice} not saved" in rt.mac_mic
        await voice.event({"event": "onset", "epoch": epoch, "phrase": 42})
        assert voice.pending is None and voice.turn is None

        await _restore_mic_save(rt)
        await _menu_toggle(voice, retry=desired)  # The displayed unsaved choice, not a toggle.
        assert (await _saved_mic(rt)) == int(desired)
        await _menu_ack(voice, desired)
        current_epoch = voice.media.status(voice.rid)["mic_epoch"]
        assert sent[-1] == {"op": "mic_save", "epoch": current_epoch, "retry": None}
        assert rt.mac_mic == ("listening" if desired else "muted")
        assert not rt.settings.robots[0].motion_enabled

    # Actual later startup restores the successfully retried choice, not default.
    async with _mac_menu(tmp_path, monkeypatch) as (rt, client, voice, sent):
        assert sent[0]["op"] == "listen" and sent[0]["enabled"] is desired
        await _menu_ack(voice, desired)
        await _menu_toggle(voice)  # A deliberate subsequent opposite change.
        assert (await _saved_mic(rt)) == int(initial)
        await _menu_ack(voice, initial)


@pytest.mark.parametrize("external_choice", [False, True])
async def test_mac_menu_retry_is_retired_only_by_current_successful_external_save(
    tmp_path, monkeypatch, external_choice,
):
    path = "/v1/pet/robot-01/permissions"
    async with _mac_menu(tmp_path, monkeypatch, True) as (rt, client, voice, sent):
        await _menu_ack(voice, True)
        await _fail_mic_save(rt, enabled=False)
        await _menu_toggle(voice)
        await _menu_ack(voice, False)
        pending = sent[-1]
        assert pending["op"] == "mic_save" and pending["retry"] is False

        # Neither a sibling permission nor another uncommitted Mic choice clears it.
        assert (await client.post(path, json={"camera_enabled": False})).status_code == 200
        assert "OFF not saved" in rt.mac_mic and sent[-1] == pending
        rejected = await client.post(path, json={"mic_enabled": False})
        assert rejected.status_code == 503
        assert "OFF not saved" in rt.mac_mic and sent[-1] == pending
        assert await _saved_mic(rt) == 1

        await _restore_mic_save(rt)
        saved = await client.post(path, json={"mic_enabled": external_choice})
        assert saved.status_code == 200
        await _menu_ack(voice, external_choice)
        assert await _saved_mic(rt) == int(external_choice)
        epoch = voice.media.status(voice.rid)["mic_epoch"]
        cleared = {"op": "mic_save", "epoch": pending["epoch"], "retry": None}
        assert cleared in sent
        if external_choice:
            # The contrary request clears the obsolete Retry at admission.
            # Its committed grant later advances the actual capture epoch.
            assert sent[-1] == {"op": "listen", "epoch": epoch, "enabled": True}
            assert sent.index(cleared) < len(sent) - 1
        else:
            assert sent[-1] == cleared
        assert rt.mac_mic == ("listening" if external_choice else "muted")
        # The helper may still display the old Retry label before processing the
        # clear marker, even when the external save didn't change its epoch.
        await _menu_toggle(voice, retry=False)
        assert await _saved_mic(rt) == int(external_choice)
        assert voice.media.status(voice.rid)["mic_enabled"] is external_choice
        assert sent[-1] == {"op": "mic_save", "epoch": epoch, "retry": None}
        # Only a new normal menu action may choose the opposite value.
        await _menu_toggle(voice)
        assert await _saved_mic(rt) == int(not external_choice)


async def test_mac_menu_superseded_write_does_not_recreate_obsolete_retry(tmp_path, monkeypatch):
    path = "/v1/pet/robot-01/permissions"
    async with _mac_menu(tmp_path, monkeypatch, True) as (rt, client, voice, sent):
        await _menu_ack(voice, True)
        tasks = []
        try:
            async with _hold_permission_writer(rt):
                tasks.append(asyncio.create_task(_menu_toggle(voice)))
                await _wait_for_permission_writes(rt, 1)
                assert voice.media.status(voice.rid)["mic_enabled"] is False
                tasks.append(asyncio.create_task(client.post(path, json={"mic_enabled": True})))
                await _wait_for_permission_writes(rt, 2)
                assert voice.media.status(voice.rid)["mic_enabled"] is False
        finally:
            results = await asyncio.gather(*tasks)
        assert results[1].status_code == 200
        assert await _saved_mic(rt) == 1
        await _menu_ack(voice, True)
        assert rt.mac_mic == "listening"
        assert not any(m["op"] == "mic_save" and m["retry"] is not None for m in sent)


@pytest.mark.parametrize("initial", [False, True])
async def test_mac_menu_newer_opposite_choice_retires_retry_even_if_save_fails(
    tmp_path, monkeypatch, initial,
):
    path = "/v1/pet/robot-01/permissions"
    old_choice = not initial
    async with _mac_menu(tmp_path, monkeypatch, initial) as (rt, client, voice, sent):
        await _menu_ack(voice, initial)
        await _fail_mic_save(rt, enabled=old_choice)
        await _menu_toggle(voice)
        await _menu_ack(voice, False)
        epoch = voice.media.status(voice.rid)["mic_epoch"]
        assert sent[-1] == {"op": "mic_save", "epoch": epoch, "retry": old_choice}
        assert await _saved_mic(rt) == int(initial)

        await _restore_mic_save(rt)
        await _fail_mic_save(rt, enabled=initial)
        newer = await client.post(path, json={"mic_enabled": initial})
        assert newer.status_code == 503  # A real later contrary choice, not a commit.
        assert voice.media.status(voice.rid)["mic_epoch"] == epoch
        assert voice.media.status(voice.rid)["mic_enabled"] is False

        # Native menu still displays the old Retry label until it consumes the
        # status-only clear. Even with the same epoch, that intent is obsolete.
        await _menu_toggle(voice, retry=old_choice)
        assert await _saved_mic(rt) == int(initial)
        assert voice.media.status(voice.rid)["mic_enabled"] is False
        assert sent[-1] == {"op": "mic_save", "epoch": epoch, "retry": None}
        assert rt.mac_mic == "muted"

        await _restore_mic_save(rt)
        await _menu_toggle(voice)  # A fresh deliberate ON may now grant after saving.
        assert await _saved_mic(rt) == 1
        await _menu_ack(voice, True)


async def test_mac_menu_same_choice_supersession_keeps_truthful_unsaved_retry(
    tmp_path, monkeypatch,
):
    path = "/v1/pet/robot-01/permissions"
    async with _mac_menu(tmp_path, monkeypatch, True) as (rt, client, voice, sent):
        await _menu_ack(voice, True)
        await _fail_mic_save(rt, enabled=False)
        await _menu_toggle(voice)
        await _menu_ack(voice, False)
        pending = sent[-1]
        assert pending["op"] == "mic_save" and pending["retry"] is False
        tasks = []
        try:
            async with _hold_permission_writer(rt):
                tasks.append(asyncio.create_task(_menu_toggle(voice, retry=False)))
                await _wait_for_permission_writes(rt, 1)
                tasks.append(asyncio.create_task(client.post(path, json={"mic_enabled": False})))
                await _wait_for_permission_writes(rt, 2)
        finally:
            results = await asyncio.gather(*tasks)
        assert results[1].status_code == 503
        assert await _saved_mic(rt) == 1
        assert not voice.media.status(voice.rid)["mic_enabled"]
        assert "OFF not saved" in rt.mac_mic and sent[-1] == pending

        await _restore_mic_save(rt)
        await _menu_toggle(voice, retry=False)
        assert await _saved_mic(rt) == 0
        assert sent[-1]["op"] == "mic_save" and sent[-1]["retry"] is None
        assert rt.mac_mic == "muted"


@pytest.mark.parametrize(
    "action",
    [
        "none",
        "already_off",
        "on_to_off",
        "stop",
        "stop_during_motion_off_cap",
        "approach_after_off",
    ],
)
async def test_motion_off_does_not_retire_nonmotion_native_look(tmp_path, monkeypatch, action):
    from desk_robot.motion_authority import MAX_PENDING_GENERATIONS_PER_ROBOT
    from desk_robot.virtual_desk import VirtualDeskHead

    op, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    rid = settings.robots[0].id
    text = "Please just look at the red keys."
    new_text = "Tell me a fact about tea."
    old_reply = "The red key shape is currently visible."
    new_reply = "Tea leaves come from a plant."
    entered, release, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()
    commands, body_commands, synth, acks, cancels = [], [], [], [], []
    halt_release, halt_entered = asyncio.Event(), asyncio.Event()
    halt_hold = False
    pending_controls = []
    motion_results = []
    off_reply = "Motion is off; I can still look."
    wavbytes = BytesIO()
    pcm = bytes(320)
    with wave.open(wavbytes, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(pcm)

    async def model(request):
        payload = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            synth.append(payload["input"])
            return httpx.Response(200, content=wavbytes.getvalue())
        assert request.url.path == "/api/chat"
        messages = payload["messages"]
        context = json.loads(next(m["content"] for m in reversed(messages) if m["role"] == "user"))
        words = context["text"]
        if words == text:
            rows = context.get("tool_results") or []
            if any(row["name"] == "approach" for row in rows):
                motion_results.extend(row for row in rows if row["name"] == "approach")
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "content": json.dumps(
                                {
                                    "action": "speak",
                                    "text": off_reply,
                                }
                            )
                        }
                    },
                )
            exchange = messages[-1] if messages[-1]["role"] == "tool" else None
            if exchange is None and not context.get("tool_results"):
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "read-red-keys",
                                    "function": {
                                        "name": "look",
                                        "arguments": {"focus": "red keys"},
                                    },
                                }
                            ],
                        }
                    },
                )
            if exchange is not None:
                assert exchange["tool_name"] == "look" and "red key" in exchange["content"]
            else:
                (look,) = [r for r in context["tool_results"] if r["name"] == "look"]
                assert (
                    look["data"]["detected"]
                    and not look["pickup_authorized"]
                    and not look["verified_motion"]
                )
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancels.append(words)
                cancelled.set()
                raise
            if action == "approach_after_off":
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "old-approach",
                                    "function": {
                                        "name": "approach",
                                        "arguments": {"target": "red keys", "max_steps": 1},
                                    },
                                }
                            ],
                        }
                    },
                )
            result = {"action": "speak", "text": old_reply, "active_target": "red keys"}
        elif words == new_text:
            result = {"action": "speak", "text": new_reply}
        else:
            result = {"action": "silence", "text": ""}
        return httpx.Response(200, json={"message": {"content": json.dumps(result)}})

    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.MockTransport(model),
            trust_env=False,
        ) as provider,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            trust_env=False,
            headers={"Authorization": f"Bearer {op}"},
        ) as user,
    ):
        rt = app.state.runtime
        speaker = rt.conversation.speaker
        assert isinstance(rt.coordinator.heads[rid], VirtualDeskHead)
        rt.conversation.chat.client = speaker.client = provider
        head = rt.coordinator.heads[rid]
        original_command = head.command

        async def trace(command):
            if halt_hold and command == "halt":
                halt_entered.set()
                await halt_release.wait()
            result = await original_command(command)
            body_commands.append((command, result["ok"]))
            return result

        monkeypatch.setattr(head, "command", trace)

        async def ack(cmd):
            assert base64.b64decode(cmd["pcm"]) == pcm
            await voice.event({"event": "ended", "id": cmd["id"], "played": True})

        def send(cmd):
            commands.append(cmd)
            if cmd["op"] == "play":
                acks.append(asyncio.create_task(ack(cmd)))

        voice = MacVoice(rt, send)
        voice.attach()
        epoch = commands[0]["epoch"]
        await voice.event({"event": "mic", "status": "listening", "epoch": epoch})

        async def event(kind, phrase, **data):
            await voice.event(dict(event=kind, epoch=epoch, phrase=phrase, **data))

        try:
            csrf = (
                (await user.get("/ui"))
                .raise_for_status()
                .text.split('name="desk-robot-csrf" content="')[1]
                .split('"')[0]
            )
            path = f"/ui/api/pet/{rid}"
            headers = {"X-Desk-Robot-UI-CSRF": csrf}

            async def post(suffix, data):
                response = await user.post(path + suffix, headers=headers, json=data)
                assert response.is_success, (response.status_code, response.text)
                return response.json()

            await post("/desk/action", {"action": "reset", "scene": "default"})
            if action in ("on_to_off", "approach_after_off"):
                assert (await post("/permissions", {"motion_enabled": True}))["motion_enabled"]
            assert not rt.coordinator.has_motion_authority(rid) and not rt.coordinator.jobs
            await event("onset", 1)
            await event("words", 1, text=text)
            await asyncio.wait_for(entered.wait(), 2)
            owned = voice.turn
            assert owned is not None and not owned.done()
            assert any(
                t is owned and meta == (rid, "mac_voice_turn")
                for t, meta in rt.pet._owned_task_meta.items()
            )
            state = rt.virtual_media.status(rid)
            generation = rt.pet.turn_states[rid].generation
            before_body = len(body_commands)
            if action in ("already_off", "on_to_off", "approach_after_off"):
                response = await post("/permissions", {"motion_enabled": False})
                assert not response["motion_enabled"]
            elif action == "stop":
                (await user.post(f"/v1/robots/{rid}/stop")).raise_for_status()
            elif action == "stop_during_motion_off_cap":
                halt_hold = True
                pending_controls.extend(
                    asyncio.create_task(post("/permissions", {"motion_enabled": False}))
                    for _ in range(MAX_PENDING_GENERATIONS_PER_ROBOT)
                )
                async with asyncio.timeout(2):
                    await halt_entered.wait()
                    while not rt.coordinator._stop_confirmations.pending_limit_reached(rid):
                        await asyncio.sleep(0.005)
                # Every motion-only request is a real tracked HALT. A true
                # STOP at the cap must retire the turn even before any ACK.
                assert not cancelled.is_set()
                emergency = asyncio.create_task(user.post(f"/v1/robots/{rid}/stop"))
                pending_controls.append(emergency)
                await asyncio.wait_for(cancelled.wait(), 1)
                assert not emergency.done()
                after_emergency = rt.pet.turn_states[rid].generation
                repeat = asyncio.create_task(user.post(f"/v1/robots/{rid}/stop"))
                pending_controls.append(repeat)
                async with asyncio.timeout(1):
                    while rt.coordinator._stop_waiters.get(rid, 0) == 0:
                        await asyncio.sleep(0.005)
                assert not repeat.done() and rt.pet.turn_states[rid].generation == after_emergency
                halt_release.set()
                all_results = await asyncio.gather(*pending_controls)
                assert all(not item["motion_enabled"] for item in all_results[:-2])
                for stopped in all_results[-2:]:
                    stopped.raise_for_status()
                assert rt.coordinator._active_stop_by_robot == {}
            if action != "none":
                await asyncio.sleep(0.03)
            after_generation = rt.pet.turn_states[rid].generation
            after = rt.virtual_media.status(rid)
            assert (
                after["mic_epoch"] == state["mic_epoch"]
                and after["source_epoch"] == state["source_epoch"]
            )
            assert after["mic_available"] and after["camera_available"]
            body_during = body_commands[before_body:]
            if action != "none":
                assert any(cmd in ("stop", "halt", "disarm") and ok for cmd, ok in body_during), (
                    body_during
                )
            release.set()
            try:
                await asyncio.wait_for(asyncio.shield(owned), 2)
            except asyncio.CancelledError:
                pass
            await asyncio.gather(*acks)
            old_synth = synth.copy()
            old_sent = [cmd for cmd in commands if cmd["op"] == "play"]
            assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(rid)
            assert not rt.world_for(rid).armed
            # A genuinely fresh native phrase still works Motion OFF; it must
            # not depend on stale canceled read-only authorization.
            await event("onset", 2)
            await event("words", 2, text=new_text)
            assert voice.turn is not None
            await asyncio.wait_for(asyncio.shield(voice.turn), 2)
            await asyncio.gather(*acks)
            assert synth[-1] == new_reply and speaker.last_playback_receipt_for(rid).confirmed
            if action in ("stop", "stop_during_motion_off_cap"):
                assert cancels == [text] and old_synth == [] and old_sent == []
                assert after_generation > generation
            else:
                expected = off_reply if action == "approach_after_off" else old_reply
                assert not cancels and old_synth == [expected] and len(old_sent) == 1
                assert after_generation == generation
            if action == "approach_after_off":
                (refusal,) = motion_results
                assert not refusal["ok"] and not refusal["verified_motion"]
                assert refusal["error"] == "approach_requires_active_motion_and_pose"
        finally:
            release.set()
            halt_release.set()
            if pending_controls:
                await asyncio.gather(*pending_controls, return_exceptions=True)
            await asyncio.gather(*acks, return_exceptions=True)
            await voice.close()


async def test_motion_off_stops_existing_virtual_job_and_expires_permit(tmp_path, monkeypatch):
    """The separate speech scope never changes actual virtual HALT authority."""
    from desk_robot.virtual_desk import VirtualDeskHead

    op, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    drive_entered, release = asyncio.Event(), asyncio.Event()
    body_commands = []
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
        headers={"Authorization": f"Bearer {op}"},
    ) as user:
        rt = app.state.runtime
        rid = settings.robots[0].id
        head = rt.coordinator.heads[rid]
        assert isinstance(head, VirtualDeskHead)
        actual = head.command

        async def traced(command):
            result = await actual(command)
            body_commands.append((command, result["ok"]))
            if command.startswith("drive "):
                drive_entered.set()
                await release.wait()
            return result

        monkeypatch.setattr(head, "command", traced)
        page = (await user.get("/ui")).raise_for_status().text
        csrf = page.split('name="desk-robot-csrf" content="')[1].split('"')[0]
        path = f"/ui/api/pet/{rid}/permissions"
        ui_headers = {"X-Desk-Robot-UI-CSRF": csrf}
        body = f"/v1/robots/{rid}"
        try:
            assert (await user.post(
                path, headers=ui_headers, json={"motion_enabled": True},
            )).raise_for_status().json()["motion_enabled"]
            permit = (await user.post(body + "/enable")).raise_for_status().json()
            assert permit["operator_permit"] and not permit["physical_armed"]
            result = (await user.post(
                body + "/move", json={"command": "drive 15 15 100"},
            )).raise_for_status().json()
            await asyncio.wait_for(drive_entered.wait(), 2)
            world = rt.world_for(rid)
            assert world.motor != (0, 0) and world.armed
            assert (await user.get(f"/v1/jobs/{result['id']}")).raise_for_status().json()[
                "state"
            ] == "running"
            stopped = (await user.post(
                path, headers=ui_headers, json={"motion_enabled": False},
            )).raise_for_status().json()
            assert not stopped["motion_enabled"]
            job = (await user.get(f"/v1/jobs/{result['id']}")).raise_for_status().json()
            assert job["state"] == "cancelled" and job["result"] is None
            assert world.motor == (0, 0) and not world.armed
            assert any(cmd == "halt" and acknowledged for cmd, acknowledged in body_commands)
            assert not rt.coordinator.has_motion_authority(rid)
            denied = await user.post(body + "/move", json={"command": "drive 15 15 100"})
            assert denied.status_code == 409
            assert len(rt.coordinator.jobs) == 1
        finally:
            release.set()


def _wav_for_replay(pcm):
    data = BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(pcm)
    return data.getvalue()


def _silent_clip(speaker, monkeypatch):
    monkeypatch.setattr(speaker, "synthesize", AsyncMock(return_value=_wav_for_replay(bytes(1600))))


@asynccontextmanager
async def _voice_replay(tmp_path, monkeypatch, model, release):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    outputs, clips = [], asyncio.Queue()

    def send(command):
        outputs.append(command)
        if command["op"] == "play":
            clips.put_nowait(command["id"])

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(model)) as provider,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = provider
        _silent_clip(rt.conversation.speaker, monkeypatch)
        voice = MacVoice(rt, send)
        voice.attach()

        async def emit(kind, phrase, **data):
            await voice.event(dict(event=kind, epoch=outputs[0]["epoch"], phrase=phrase, **data))

        try:
            await emit("mic", 0, status="listening")
            yield rt, voice, emit, clips, outputs
        finally:
            release.set()
            await voice.close()


@pytest.mark.parametrize("hidden", [False, True])
async def test_mac_interruption_retires_a_pending_survey_save(tmp_path, monkeypatch, hidden):
    ready, release, returned = asyncio.Event(), asyncio.Event(), asyncio.Event()
    evidence = []

    async def model(request):
        messages = json.loads(request.content)["messages"]
        context = json.loads(messages[1]["content"])
        private = context["role"] == "initiative"
        if messages[-1]["role"] == "user":
            args = {"view": "virtual_desk"} if private else {"focus": "red keys"}
            return httpx.Response(200, json={"message": {"tool_calls": [
                {"id": "desk", "function": {"name": "look", "arguments": args}},
            ]}})
        sighting = messages[-1]["content"]
        if not private:
            evidence.append(sighting)
            text = "Red key in view." if "red key." in sighting else "No red key in view."
            return httpx.Response(200, json={"message": {"content": text}})
        assert "red key" in json.loads(sighting)["selectable_labels"]
        ready.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            await release.wait()
        returned.set()
        return httpx.Response(200, json={"message": {"tool_calls": [
            {"function": {"name": "idea", "arguments": {
                "op": "promote_project", "title": "Key game",
                "look_call_id": "desk", "observed_label": "red key",
            }}},
        ]}})

    async with _voice_replay(tmp_path, monkeypatch, model, release) as (rt, voice, emit, clips, _):
        rid = voice.rid
        rt.pet.states[rid].enabled = True
        rt.pet.set_voice_monitor_ready(True)
        await rt.pet._reconsider_activity()
        pending = rt.pet._speech_tasks[rid]
        await asyncio.wait_for(ready.wait(), 5)
        await emit("onset", 1, text="Pip")
        if hidden:
            rt.world_for(rid).set_occluded("red keys", True)
        await emit("words", 1, text="Pip, can you see the red keys?")
        current = await asyncio.wait_for(clips.get(), 5)
        assert not returned.is_set()
        release.set()
        await asyncio.gather(pending, return_exceptions=True)
        assert pending.cancelled() or pending.exception() is None
        await emit("ended", 1, id=current, played=True)
        await asyncio.wait_for(voice.turn, 5)
        assert returned.is_set() and len(evidence) == 1
        assert ("No matching items" in evidence[0]) == hidden
        assert ("red key." in evidence[0]) != hidden
        assert rt.conversation.speaker.last_playback_confirmed_for(rid) and clips.empty()
        assert not rt.memory.list_projects(rid)
        assert not rt.coordinator.has_motion_authority(rid)


@pytest.mark.parametrize("order", ["settled", "adjacent", "late", "reconnect"])
async def test_mac_reply_at_clip_boundary(tmp_path, monkeypatch, order):
    invitation = "Want to play a maze game?"
    fresh_reply = "A fresh puzzle."
    prompts = []

    def planner(request):
        prompts.append(json.loads(json.loads(request.content)["messages"][-1]["content"]))
        text = invitation if len(prompts) == 1 else (
            fresh_reply if order == "reconnect" else '{"action":"silence"}'
        )
        return httpx.Response(200, json={"message": {"content": text}})

    async with _voice_replay(tmp_path, monkeypatch, planner, asyncio.Event()) as replay:
        rt, voice, emit, clips, outputs = replay
        speaker, rid = rt.conversation.speaker, voice.rid
        finish = speaker.finish_playback
        accepted = []

        def record(*args):
            accepted.append(finish(*args))
            return accepted[-1]

        monkeypatch.setattr(speaker, "finish_playback", record)
        await emit("onset", 1, text="Suggest")
        await emit("words", 1, text="Suggest a game.")
        clip = await asyncio.wait_for(clips.get(), 3)
        first = voice.turn
        utterance = speaker.last_playback_receipt_for(rid).utterance_id
        assert speaker.playback_key(rid) == clip
        if order == "reconnect":
            assert speaker.last_playback_receipt_for(rid).status == "transmitted"
            before = voice.media.status(rid)
            assert before["camera_enabled"]
            await asyncio.wait_for(voice.close(), 3)
            assert first.done() and speaker.output is None
            assert speaker.playback_key(rid) is None
            assert not speaker.last_playback_confirmed_for(rid, utterance_id=utterance)
            await rt.apply_owner_permissions(rid, mic_enabled=False)
            muted = voice.media.status(rid)
            assert muted["camera_enabled"] and not muted["mic_enabled"]
            assert muted["mic_epoch"] > before["mic_epoch"]
            assert await _saved_mic(rt) == 0
            fresh = MacVoice(rt, voice.send)
            fresh.attach()
            try:
                assert fresh.owner != voice.owner
                assert outputs[-1] == {
                    "op": "listen", "epoch": muted["mic_epoch"], "enabled": False,
                }
                old_epoch = before["mic_epoch"]
                await fresh.event(dict(event="mic", epoch=old_epoch, status="listening"))
                await fresh.event(dict(event="onset", epoch=old_epoch, phrase=1))
                await fresh.event(dict(
                    event="words", epoch=old_epoch, phrase=1, text="Stale words.",
                ))
                assert rt.mac_mic == "muted" and fresh.pending is None and fresh.turn is None
                await _menu_ack(fresh, False)
                await _menu_toggle(fresh)
                assert await _saved_mic(rt) == 1
                await _menu_ack(fresh, True)
                assert rt.mac_mic == "listening" and fresh.media.status(rid)["camera_enabled"]
                epoch = fresh.media.status(rid)["mic_epoch"]
                await fresh.event(dict(event="onset", epoch=epoch, phrase=1))
                await fresh.event(dict(event="words", epoch=epoch, phrase=1,
                                       text="Suggest another game."))
                key = await asyncio.wait_for(clips.get(), 3)
                current = speaker.last_playback_receipt_for(rid)
                assert key != clip and current.utterance_id != utterance
                assert current.status == "transmitted" and not current.confirmed
                # The retired channel cannot confirm even the current clip.
                await emit("ended", 1, id=clip, played=True)
                await emit("ended", 1, id=key, played=True)
                assert not accepted
                await fresh.event(dict(event="ended", id=clip, played=True))
                assert accepted == [False] and speaker.playback_key(rid) == key
                await fresh.event(dict(event="ended", id=key, played=True))
                assert accepted == [False, True]
                await asyncio.wait_for(fresh.turn, 3)
                assert speaker.last_playback_confirmed_for(rid, utterance_id=current.utterance_id)
                assert [row["text"] for row in speaker.spoken] == [fresh_reply]
                assert [p["text"] for p in prompts] == ["Suggest a game.", "Suggest another game."]
            finally:
                await fresh.close()
            return
        if order != "late":
            await emit("ended", 1, id=clip, played=True)
            assert accepted == [True]
        if order == "settled":
            await asyncio.wait_for(voice.turn, 3)
        # Buffered native events need not yield to the playback waiter between lines.
        await emit("onset", 2, text="Let's play")
        if order == "late":
            await emit("ended", 1, id=clip, played=True)
        await emit("words", 2, text="Let's play.")
        await asyncio.wait_for(voice.turn, 3)
        await asyncio.gather(first, return_exceptions=True)
        assert accepted == [order != "late"]
        _, reply = prompts
        assert reply["text"] == "Let's play."
        confirmed = speaker.last_playback_confirmed_for(rid, utterance_id=utterance)
        retained = {"role": "assistant", "content": invitation} in reply.get("prior_dialogue", [])
        await asyncio.wait_for(rt.memory_admission.drain(), 3)
        rows = rt.memory.list_outcomes(rid)
        first_rows = [r.outcome for r in rows if r.event_id == f"mac_{voice.owner}_1"]
        next_rows = [r.outcome for r in rows if r.event_id == f"mac_{voice.owner}_2"]
        expected = order != "late"
        observed = confirmed, retained, first_rows.count("spoken_confirmed"), next_rows
        assert observed == (expected, expected, int(expected), ["silence"]), (order, first_rows)


@pytest.mark.parametrize("hidden", [True, False])
async def test_mac_correction_outlives_earlier_audio_and_visual_results(
    tmp_path, monkeypatch, hidden,
):
    captured, release, returned = asyncio.Event(), asyncio.Event(), asyncio.Event()
    turns, answers, views = [], [], []
    followup = "Can you see them now?"
    histories = []

    def planner(request):
        messages = json.loads(request.content)["messages"]
        last = messages[-1]
        if last["role"] == "user":
            turn = json.loads(last["content"])
            turns.append((turn["text"], turn.get("active_target")))
            if turn["text"] != "Hello Pip":
                if turn["text"] == followup:
                    histories.append(turn["prior_dialogue"])
                    args = {}
                else:
                    focus = "keys" if turn["text"] == "Where are my keys?" else "red keys"
                    args = {"focus": focus}
                return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                    "function": {"name": "look", "arguments": args},
                }]}})
            text = "Hello, how are you?"
        else:
            assert last["role"] == "tool" and last["tool_name"] == "look"
            answers.append(last["content"])
            text = "Red key in view." if "red key." in last["content"] else "No red key in view."
        return httpx.Response(200, json={"message": {"content": text}})

    async with _voice_replay(tmp_path, monkeypatch, planner, release) as replay:
        rt, voice, emit, clips, outputs = replay
        rid, speaker = voice.rid, rt.conversation.speaker
        vision = rt.coordinator.vision
        detect = vision.detect

        async def slow_first_frame(jpeg, label):
            matches = await detect(jpeg, label)
            views.append((label, [m.observed_label for m in matches]))
            if len(views) == 1:
                captured.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    # A dispatched inference can finish even after its consumer cancels.
                    await release.wait()
                returned.set()
            return matches

        monkeypatch.setattr(vision, "detect", slow_first_frame)
        await emit("onset", 1)
        await emit("words", 1, text="Hello Pip")
        old = await asyncio.wait_for(clips.get(), 3)
        await emit("onset", 2, text="Where")
        assert outputs[-1] == {"op": "stop", "id": old}
        await emit("words", 2, text="Where are my keys?")
        lookup = voice.turn
        await asyncio.wait_for(captured.wait(), 3)
        assert "red key" in views[0][1]

        correction = "The red ones by the laptop."
        await emit("onset", 3, text="The red ones")
        rt.world_for(rid).set_occluded("red keys", hidden)
        await emit("words", 3, text=correction)
        current = await asyncio.wait_for(clips.get(), 3)
        assert current != old
        await emit("ended", 1, id=old, played=True)
        release.set()
        await asyncio.wait_for(returned.wait(), 3)
        done, _ = await asyncio.wait({lookup}, timeout=3)
        assert lookup in done and (lookup.cancelled() or lookup.result() is None)
        assert speaker.playback_key(rid) == current
        assert not speaker.last_playback_confirmed_for(rid)
        await emit("ended", 3, id=current, played=True)
        await asyncio.wait_for(voice.turn, 3)
        assert speaker.last_playback_confirmed_for(rid)
        assert [text for text, _ in turns] == ["Hello Pip", "Where are my keys?", correction]
        assert turns[-1][1] == "keys"
        assert len(views) == 2 and views[1][0] == "red keys"
        assert len(answers) == 1
        assert ("No matching items" in answers[0]) == hidden
        assert ("red key." in answers[0]) != hidden
        expected = "No red key in view." if hidden else "Red key in view."
        assert [s["text"] for s in speaker.spoken] == [expected] and clips.empty()
        assert not rt.memory.list_standing_intents(rid)
        assert not rt.memory.core_facts(rid)
        assert not rt.coordinator.jobs
        corrected = [
            {"role": "user", "content": correction},
            {"role": "assistant", "content": expected},
        ]
        assert rt.conversation.histories[rid] == corrected
        assert rt.pet.turn_states[rid].active_target == "red keys"

        rt.world_for(rid).set_occluded("red keys", not hidden)
        await emit("onset", 4, text="Can you")
        await emit("words", 4, text=followup)
        fresh = await asyncio.wait_for(clips.get(), 3)
        await emit("ended", 4, id=fresh, played=True)
        await asyncio.wait_for(voice.turn, 3)
        assert histories == [corrected]
        assert turns[-1] == (followup, "red keys")
        assert len(views) == 3 and views[-1][0] == "red keys"
        updated = "Red key in view." if hidden else "No red key in view."
        assert [row["text"] for row in speaker.spoken] == [expected, updated]


@pytest.mark.parametrize("case", [
    "correction", "project_pause", "retired_turn", "operator_stop", "muted",
])
async def test_mac_overlap_preserves_ack_until_correction(tmp_path, monkeypatch, case):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        rt = app.state.runtime
        commands = []
        ready = asyncio.Event()

        def send(cmd):
            commands.append(cmd)
            if cmd["op"] == "play":
                ready.set()

        stop = AsyncMock()
        voice = MacVoice(rt, send, stop)
        voice.attach()
        epoch = commands[0]["epoch"]
        robot = settings.robots[0]
        speaker = rt.conversation.speaker
        words = AsyncMock()
        monkeypatch.setattr(rt.pet, "run_brain_turn", words)
        _silent_clip(speaker, monkeypatch)
        await voice.event(dict(event="mic", epoch=epoch, status="listening"))
        playback = asyncio.create_task(speaker.say(robot, "I see two keys."))
        try:
            await asyncio.wait_for(ready.wait(), 2)
            clip = commands[-1]["id"]
            state = rt.pet.turn_states[robot.id]
            start = state.advance(priority=PRIORITY_INITIATIVE).value
            state.bind_initiative_projects(start, ["game"])

            async def emit(kind, phrase, text):
                await voice.event(dict(event=kind, epoch=epoch, phrase=phrase, text=text))

            await emit("onset", 1, "Mm-hmm")
            await emit("words", 1, "Mm-hmm.")
            await emit("onset", 2, "Yeah")
            assert speaker.playback_key(robot.id) == clip and state.generation == start
            assert voice.turn is None
            if case != "correction":
                if case == "retired_turn":
                    await emit("partial", 2, "Pip")
                    state.interrupt_for_human()
                else:
                    state.retire_project_context("game")
                if case == "operator_stop":
                    rt._preempt_robot_turn(robot.id)
                if case == "muted":
                    await voice.event(dict(event="mic", epoch=epoch, status="muted"))
                await emit("partial", 2, "Pip, stop!")
                expected = int(case in ("project_pause", "retired_turn"))
                assert stop.await_count == expected
                await emit("words", 2, "Pip, stop!")
                assert stop.await_count == expected
                assert voice.turn is None
                return
            await emit("partial", 2, "Yeah, actually")
            assert commands[-1] == {"op": "stop", "id": clip}
            assert state.generation == start + 1
            await emit("words", 2, "Yeah, actually the red key.")
            await voice.turn
            words.assert_awaited_once()
            assert words.await_args.args[1].text == "Yeah, actually the red key."
            assert not speaker.last_playback_confirmed_for(robot.id)
            assert state.generation == start + 1
        finally:
            await voice.close()
            await playback


async def test_partial_stop_survives_recognizer_loss_and_slow_cleanup(tmp_path, monkeypatch):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        rt = app.state.runtime
        commands, stop = [], AsyncMock()
        voice = MacVoice(rt, commands.append, stop)
        voice.attach()
        epoch = commands[0]["epoch"]
        release = asyncio.Event()
        monkeypatch.setattr(rt.pet, "finish_interruption", lambda rid: release.wait())
        phrases = AsyncMock()
        monkeypatch.setattr(rt.pet, "run_brain_turn", phrases)

        async def emit(kind, phrase=1, **body):
            await voice.event(dict(event=kind, epoch=epoch, phrase=phrase, **body))

        try:
            await emit("mic", status="listening")
            await asyncio.wait_for(emit("onset", text="Pip"), 2)
            await emit("partial", text="Pip, stop!")
            stop.assert_awaited_once_with(voice.rid, quiet=False, explicit_recovery=False)
            await emit("words", text="Pip, stop!")
            await emit("mic", status="reconnecting")
            release.set()
            await emit("mic", status="listening")
            await emit("words", text="Pip, stop!")
            stop.assert_awaited_once()
            phrases.assert_not_awaited()
            await emit("onset", 2, text="Okay")
            await emit("words", 2, text="Okay")
            await voice.turn
            phrases.assert_awaited_once()
        finally:
            release.set()
            await voice.close()


async def test_mac_broken_pipe_never_marks_clip_transmitted(tmp_path, monkeypatch):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        def send(command):
            if command["op"] == "play":
                raise BrokenPipeError

        rt = app.state.runtime
        voice = MacVoice(rt, send)
        voice.attach()
        speaker = rt.conversation.speaker
        _silent_clip(speaker, monkeypatch)
        handed = []
        try:
            assert not await speaker.say(
                settings.robots[0], "I found a key.", on_handoff=handed.append,
            )
            assert handed == [False]
            assert not speaker.playback_key(voice.rid)
            assert speaker.last_playback_receipt_for(voice.rid).status == "aborted"
        finally:
            await voice.close()


@pytest.mark.parametrize("question", [
    "Where did you last see the blue bike?",
    "Do you remember where you last saw the blue bike?",
])
async def test_mac_last_sighting_reaches_recall(tmp_path, monkeypatch, capsys, question):
    prompts = []
    summary = "The blue bike was beside the cedar shelf."

    async def model(request):
        body = json.loads(request.content)
        prompts.append(body)
        if len(prompts) == 1:
            return httpx.Response(200, json={"message": {"tool_calls": [{"function": {
                "name": "recall", "arguments": {
                    "op": "search", "scope": "memory", "query": "blue bike",
                },
            }}]}})
        return httpx.Response(200, json={"message": {"content": "I last saw it by the shelf."}})

    release = asyncio.Event()
    async with _voice_replay(tmp_path, monkeypatch, model, release) as (rt, voice, emit, clips, _):
        rid = voice.rid
        assert rt.memory.remember(
            rid, "past-bike", summary, kind="scene", source_robot=rid, witnessed=True,
        )
        await emit("onset", 1, text=question.split()[0])
        await emit("words", 1, text=question)
        key = await asyncio.wait_for(clips.get(), 5)
        await emit("ended", 1, id=key, played=True)
        await asyncio.wait_for(voice.turn, 5)
        first, final = prompts
        context = json.loads(first["messages"][-1]["content"])
        assert context["text"] == question
        assert "recall" in {tool["function"]["name"] for tool in first["tools"]}
        with capsys.disabled():
            print("Mac Recall hint:", question, "memory_search" in context)
        receipt, = json.loads(final["messages"][-1]["content"])["tool_results"]
        assert receipt["ok"] and receipt["name"] == "recall"
        episodes = receipt["data"]["memory_recall"]["episodes"]
        assert any(r["event_id"] == "past-bike" and r["summary"] == summary for r in episodes)
        assert rt.conversation.speaker.last_playback_confirmed_for(rid) and clips.empty()
        assert not rt.coordinator.has_motion_authority(rid)



@pytest.mark.parametrize("case", ["idle", "roaming", "explicit-stop"])
async def test_spoken_quiet_survives_its_own_roaming_stop(tmp_path, monkeypatch, case):
    async with _mac_menu(tmp_path, monkeypatch, initial=True) as (rt, client, voice, sent):
        roaming = case != "idle"
        rid = voice.rid
        coord = rt.coordinator
        world = coord.heads[rid].world
        await rt.apply_owner_permissions(rid, camera_enabled=True, motion_enabled=True)
        await _menu_ack(voice, True)
        epoch = voice.media.status(rid)["mic_epoch"]
        decide = AsyncMock(side_effect=AssertionError("Quiet requires no inference"))
        monkeypatch.setattr(rt.conversation.chat, "decide", decide)
        entered, release = asyncio.Event(), asyncio.Event()
        health = coord._health_for_job

        async def hold(job, *, require_front_clearance=False):
            result = await health(job, require_front_clearance=require_front_clearance)
            if require_front_clearance:
                entered.set()
                await release.wait()
            return result

        monkeypatch.setattr(coord, "_health_for_job", hold)
        try:
            if roaming:
                await coord.operator_arm(rid)
                job = coord.explore(rid)
                await asyncio.wait_for(entered.wait(), 3)
                assert job.state == "running" and world.armed and not any(world.motor)
            assert not rt.conversation.timed_quiet_active(rid)
            await voice.event(dict(event="onset", epoch=epoch, phrase=1, text="Be quiet"))
            phrase, reserved = voice.pending
            _, stopped = await asyncio.wait_for(asyncio.shield(voice.preemption), 4)
            assert stopped == ((rid,) if roaming else ())
            if roaming:
                assert job._terminal_stop == "acknowledged"
                assert coord.tasks[job.id].done() and not coord.has_motion_authority(rid)
                assert not world.armed and not any(world.motor)
            assert voice.pending and voice.pending[0] == 1
            if case == "explicit-stop":
                prior = rt.pet.turn_states[rid].generation
                (await client.post(f"/v1/robots/{rid}/stop")).raise_for_status()
                assert rt.pet.turn_states[rid].generation > prior
                assert voice.media.status(rid)["mic_epoch"] == epoch
            await voice.event(dict(
                event="words", epoch=epoch, phrase=phrase, text="Be quiet for five minutes.",
            ))
            if voice.turn is not None:
                await asyncio.wait_for(voice.turn, 3)
            decide.assert_not_awaited()
            assert not any(cmd["op"] == "play" for cmd in sent)
            path = rt.settings.memory_dir / "timed_quiet.json"
            if case == "explicit-stop":
                assert not rt.conversation.timed_quiet_active(rid)
                assert not path.exists() or rid not in json.loads(path.read_text())["by_robot"]
                return
            assert rt.conversation.timed_quiet_active(rid), (
                reserved, rt.pet.turn_states[rid].generation, voice.turn,
            )
            saved = json.loads(path.read_text())
            assert saved["by_robot"][rid]["event_ids"] == [f"mac_{voice.owner}_1"]
        finally:
            release.set()


@pytest.mark.parametrize("case", ["confirmed", "uncertain", "offline"])
async def test_visual_reminder_after_helper_restart(tmp_path, monkeypatch, case):
    from desk_robot.pet_brain import check_ambiguous_standing_intents
    from standing_cue_fixture import match_stored_standing_cue

    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    rid = "robot-01"
    online, played = case != "offline", case != "uncertain"

    def catalog(request):
        assert request.method == "GET" and request.url.path == "/api/tags"
        if not online:
            return httpx.Response(503)
        return httpx.Response(200, json={"models": [{"name": rt.settings.model_name}]})

    async def settle(coro):
        task = asyncio.create_task(coro)
        clip = asyncio.create_task(clips.get())
        try:
            done, _ = await asyncio.wait({task, clip}, timeout=4,
                                         return_when=asyncio.FIRST_COMPLETED)
            assert done
            if clip in done:
                speaker = rt.conversation.speaker
                assert speaker.playback_key(rid) == clip.result()
                assert speaker.last_playback_receipt_for(rid).status == "transmitted"
                await emit("ended", 0, id=clip.result(), played=played)
            ids = await asyncio.wait_for(task, 4)
            return ids, clip in done
        finally:
            for pending in (clip, task):
                if not pending.done():
                    pending.cancel()
            await asyncio.gather(clip, task, return_exceptions=True)

    def sight():
        return match_stored_standing_cue(rt.pet, rid, "red keys", cue_source="virtual")

    async with _voice_replay(tmp_path, monkeypatch, catalog, asyncio.Event()) as replay:
        rt, _, emit, clips, _ = replay
        rt.pet.set_voice_monitor_ready(True)
        item = rt.memory.create_standing_intent(rid, "virtual", "red keys", "Pack the keys.")
        assert await rt.conversation.chat.local_model_available() is online
        ids, sent = await settle(sight())
        saved = rt.memory.get_standing_intent(item.id)
        if online:
            assert sent and ids == ([item.id] if played else [])
            assert saved.state == ("delivered" if played else "ambiguous")
            assert saved.delivery_count == int(played)
        sent_first = sent
        offline_ok = not sent and ids == [] and saved == item

    was_online = online
    online = True
    played = True
    async with _voice_replay(tmp_path, monkeypatch, catalog, asyncio.Event()) as replay:
        rt, _, emit, clips, _ = replay
        rt.pet.set_voice_monitor_ready(True)
        assert await rt.conversation.chat.local_model_available()
        assert rt.memory.get_standing_intent(item.id) == saved and clips.empty()
        ids, sent = await settle(sight())
        check, asked = await settle(check_ambiguous_standing_intents(rt.pet, rid))
        assert await settle(check_ambiguous_standing_intents(rt.pet, rid)) == ([], False)
        end = rt.memory.get_standing_intent(item.id)
        words = [row["text"] for row in rt.conversation.speaker.spoken]
        if saved.state == "ambiguous":
            assert not sent and not ids and check == [item.id] and asked
            assert len(words) == 1 and "keys" not in words[0].casefold()
            assert end.attempt_id == saved.attempt_id
            assert end.state == "ambiguous" and end.delivery_count == 0 and end.checkin_count == 1
        elif saved.state == "delivered":
            assert not sent and not ids and not words and not check and not asked
            assert end.delivery_count == 1
        else:
            assert ids == [item.id] and sent and words == [item.message]
            assert end.delivery_count == 1 and not check and not asked
        assert was_online or offline_ok, (sent_first, saved.state, saved.delivery_count)


async def test_mac_long_history_after_helper_replacement(tmp_path, monkeypatch):
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    prompts, history = [], []

    def model(request):
        prompts.append(json.loads(json.loads(request.content)["messages"][-1]["content"]))
        msg = {"content": f"Puzzle suggestion {len(prompts)}."}
        return httpx.Response(200, json={"message": msg})

    async with _voice_replay(tmp_path, monkeypatch, model, asyncio.Event()) as replay:
        rt, old, _, clips, _ = replay
        speaker, rid = rt.conversation.speaker, old.rid

        async def submit(owner, n, text):
            epoch = owner.media.status(rid)["mic_epoch"]
            await owner.event(dict(event="onset", epoch=epoch, phrase=n))
            await owner.event(dict(event="words", epoch=epoch, phrase=n, text=text))

        async def turn(owner, n, text, confirm=True, retired=None):
            count = len(prompts)
            await submit(owner, n, text)
            key = await asyncio.wait_for(clips.get(), 5)
            assert len(prompts) == count + 1 and prompts[-1]["text"] == text
            assert prompts[-1].get("prior_dialogue", []) == history[-12:]
            receipt = speaker.last_playback_receipt_for(rid)
            assert receipt.status == "transmitted" and not receipt.confirmed
            if retired is not None:
                assert retired != key
                await old.event(dict(event="ended", id=key, played=True))
                await owner.event(dict(event="ended", id=retired, played=True))
                assert speaker.playback_key(rid) == key
                assert speaker.last_playback_receipt_for(rid) == receipt
            if confirm:
                await owner.event(dict(event="ended", id=key, played=True))
                await asyncio.wait_for(owner.turn, 5)
                assert speaker.spoken[-1]["text"] == f"Puzzle suggestion {count + 1}."
                history.extend([
                    {"role": "user", "content": text},
                    {"role": "assistant", "content": speaker.spoken[-1]["text"]},
                ])
            else:
                await asyncio.wait_for(owner.close(), 5)
                assert owner.turn.done()
                assert speaker.output is None and speaker.playback_key(rid) is None
            assert speaker.last_playback_confirmed_for(
                rid, utterance_id=receipt.utterance_id) is confirm
            assert rt.conversation.histories[rid] == history[-20:]
            assert clips.empty()
            return key

        for n in range(1, 12):
            await turn(old, n, f"Suggest a puzzle for card {n}.")
        retired = await turn(old, 12, "Suggest one more puzzle.", False)
        fresh = MacVoice(rt, old.send)
        fresh.attach()
        try:
            assert fresh.owner != old.owner and rt.mac_mic == "starting"
            await submit(fresh, 1, "Unready phrase.")
            assert fresh.turn is None and len(prompts) == 12 and clips.empty()
            assert fresh.last_phrase == 0 and fresh.pending is None
            await _menu_ack(fresh, True)
            await turn(fresh, 1, "Suggest a fresh puzzle.", retired=retired)
            await turn(fresh, 2, "Describe another puzzle.")
            assert len(speaker.spoken) == 13 and len(prompts) == 14
        finally:
            await fresh.close()


@pytest.mark.parametrize("confirmed", [False, True])
async def test_project_feedback_after_mac_completion(tmp_path, monkeypatch, confirmed):
    import test_project_week as w

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    rid, text = w._ROBOT, "Fancy a puzzle?"
    prompts = []

    def model(request):
        prompts.append(w._activity_prompt(request))
        if len(prompts) == 1:
            return w._native_project_calls([{
                "op": "promote_project", "title": "Puzzle",
                "on_success": {"action": "speak", "text": text},
            }])
        return w._say('{"action":"silence"}')

    async with _voice_replay(tmp_path, monkeypatch, model, asyncio.Event()) as replay:
        rt, voice, emit, clips, _ = replay
        speaker = rt.conversation.speaker
        task = asyncio.create_task(w._measure_activity(rt, desk=False))
        try:
            clip = await asyncio.wait_for(clips.get(), 5)
            prior = speaker.last_playback_receipt_for(rid)
            assert prior.status == "transmitted" and speaker.playback_key(rid) == clip
            await emit("ended", 0, id=clip, played=confirmed)
            state, _, _, _, rows = await asyncio.wait_for(task, 5)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        assert len(prompts) == 1 and state.last_activity_decision == "speak"
        assert prompts[0]["role"] == "initiative" and prompts[0]["event"] is None
        assert not prompts[0]["is_directed"]
        assert state.activity_silences == 0 and state.spoken == 1
        assert len(speaker.spoken) == int(confirmed)
        receipt = speaker.last_playback_receipt_for(rid)
        assert receipt.utterance_id == prior.utterance_id
        assert receipt.status == ("completed" if confirmed else "uncertain")
        assert receipt.confirmed is confirmed and not receipt.user_acknowledged
        assert speaker.last_playback_confirmed_for(
            rid, utterance_id=prior.utterance_id) is confirmed
        await asyncio.wait_for(rt.memory_admission.drain(), 3)
        saved, = rt.memory.list_projects(rid)
        write, = rows
        assert write["ok"] and write["project_result"] == "project_created"
        assert saved.id == write["data"]["project_id"] and saved.revision == 1
        assert saved.title == "Puzzle" and saved.evidence_source == "initiative"
        assert not saved.last_verified_step and not saved.observation_event_id

    async with w._authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        assert list(rt.memory.list_projects(rid)) == [saved]
        outcome, = rt.memory.list_outcomes(rid)
        assert outcome.chosen_action == "speak" and outcome.event_id == saved.source_event_id
        assert outcome.outcome == ("spoken_confirmed" if confirmed else "spoken")
        own, = rt.memory.recent_own_utterances(rid)
        assert own.summary == text
        habits = {h.key: h.value for h in rt.memory.list_habits(rid)}
        assert "feedback_signal" not in habits
        style = {"role": "initiative", "outcome": "spoken"}
        assert habits.get("last_response_style") == (style if confirmed else None)
        result = await post(f"{w._API}/feedback", {
            "event_id": outcome.event_id, "outcome_id": outcome.id, "feedback": "Helpful",
        })
        assert result["updated"] == 1 and result["rules_mutated"] is False
        rated = rt.memory.get_outcome(rid, outcome.id)
        assert rated.feedback == "Helpful" and rated.outcome == outcome.outcome
        learned = {h.key: h.value for h in rt.memory.list_habits(rid)}
        signal = {"signal": "positive", "event_id": outcome.event_id[:64]}
        assert learned.get("feedback_signal") == (signal if confirmed else None)
        await w._opportunity(rt)
        assert len(prompts) == 2
        past = prompts[-1]["historical_context"]
        assert "playback unverified" in past and text not in past
        assert list(rt.memory.list_projects(rid)) == [saved] and not rt.conversation.speaker.spoken
        assert "Sends=1, distinct=1, questions=1." in past
        project, = prompts[-1]["active_projects"]
        assert project["id"] == saved.id
        assert project.get("origin_turn_feedback") == ("positive" if confirmed else None)
