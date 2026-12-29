"""No physical capture, network services or active browser required."""

import asyncio
import base64
import json
import subprocess
import sys
import wave
from io import BytesIO
from unittest.mock import AsyncMock

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice, _device_session, build_helper
from test_phase7_virtual_sessions import _make_settings, _set_env_tokens


@pytest.mark.skipif(sys.platform != "darwin", reason="requires Apple audio frameworks")
def test_native_pcm_and_muted_session():
    binary = build_helper()
    subprocess.run([binary, "--self-check"], check=True, timeout=15)
    result = subprocess.run(
        [binary], input=b'{"op":"listen","epoch":7,"enabled":false}\n',
        check=True, capture_output=True, timeout=15,
    )
    assert json.loads(result.stdout) == {"event": "mic", "epoch": 7, "status": "muted"}


@pytest.mark.parametrize("tabs", [0, 2])
async def test_single_audio_owner_survives_tab_and_turn_changes(tmp_path, monkeypatch, tabs):
    _set_env_tokens(monkeypatch)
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
            requests.append(context["text"])
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "action": "speak", "text": "Hello there.", "active_target": "keys",
            })}})
        assert request.url.path == "/v1/audio/speech"
        assert payload["input"] == "Hello there."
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
            await event("words", 2, text="Actually the red ones.")
            second = await asyncio.wait_for(played.get(), 2)
            assert second["id"] != first["id"]
            await event("ended", 1, id=first["id"], played=True)
            assert not speaker.last_playback_confirmed_for(rid)
            await event("ended", 2, id=second["id"], played=True)
            await asyncio.wait_for(voice.turn, 2)
            assert speaker.last_playback_confirmed_for(rid)
            assert len(speaker.spoken) == 1
            assert requests == ["Where are my keys?", "Actually the red ones."]
            assert not settings.robots[0].motion_enabled
        finally:
            await voice.close()
        assert speaker.output is None and rt.coordinator.voice_blocks_motion() is None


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

async def test_reader_failure_closes_input_and_keeps_typed_pet_available(tmp_path, monkeypatch):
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
    async with app.router.lifespan_context(app):
        rt = app.state.runtime

        async def failed(_):
            raise TimeoutError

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
            assert rt.pet.turn_states["robot-01"].try_advance(priority=3) is not None


async def test_mac_stop_and_timed_quiet_work_while_model_is_down(tmp_path, monkeypatch):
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
            for phrase, words in enumerate(["Pip, stop!", "Be quiet for five minutes."], 1):
                await voice.event(dict(event="onset", epoch=epoch, phrase=phrase))
                await voice.event(dict(event="words", epoch=epoch, phrase=phrase, text=words))
            await asyncio.wait_for(voice.turn, 2)
            stop.assert_awaited_once_with(rid, quiet=False, explicit_recovery=False)
            assert rt.conversation.timed_quiet_active(rid)
            decide.assert_not_awaited()
        finally:
            await voice.close()
