"""No physical capture, network services or active browser required."""

import asyncio
import base64
import json
import subprocess
import sys
import wave
from io import BytesIO

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice, build_helper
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
        assert speaker.output is None and not rt.pet.mac_listening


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
        assert voice.turn is None and not rt.pet.mac_listening
        await voice.close()
