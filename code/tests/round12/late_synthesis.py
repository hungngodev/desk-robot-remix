"""S02: retire an actual outstanding Mac voice synthesis before any playback.

Run explicitly with pytest from code/. Native ASR callbacks, provider replies, WAV
and playback receipts are synthetic; real routing, virtual pixels, speech adapter,
ownership, and persistent turn handling run unchanged.
Loopback arms retain the runtime HTTP client with a synthetic local WAV server.
The resistant mock arm characterizes current serialization, not desired latency.
If fresh playback becomes possible before release, replace the lock probe
with fresh-clip-before-release checks and retain the obsolete audio oracles.
"""

import asyncio
import base64
import json
import time
import wave
from contextlib import asynccontextmanager
from io import BytesIO

import httpx
import pytest
from aiohttp import web
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from test_phase7_virtual_sessions import _make_settings, _set_env_tokens

OLD_WORDS = "Where are my keys?"
NEW_WORDS = "Actually, the red ones by the laptop."
OLD_REPLY = "Let's check the keys."
NEW_REPLY = "Red key in view."


def wav(pcm):
    out = BytesIO()
    with wave.open(out, "wb") as data:
        data.setparams((1, 2, 16000, 0, "NONE", ""))
        data.writeframes(pcm)
    return out.getvalue()


@pytest.mark.parametrize("order", [
    "normal", "cooperative", "late_resistant", "http_before_ack", "http_after_ack",
    "http_partial_after_ack", "http_serial",
])
async def test_correction_during_held_synthesis(tmp_path, monkeypatch, order):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    loopback = order.startswith("http_")
    app = create_app(settings)
    started, cancelled, release, returned = (asyncio.Event() for _ in range(4))
    new_at_server = asyncio.Event()
    clips = asyncio.Queue()
    new_plan_done, waiting_on_session = asyncio.Event(), asyncio.Event()
    commands, turns, receipts, synthesis = [], [], [], []
    origin = time.perf_counter()
    trace = []
    old_pcm, new_pcm = b"\x00\x10" * 320, b"\x00\x20" * 320

    def note(stage):
        trace.append((stage, round(1000 * (time.perf_counter() - origin), 3)))

    async def service(request):
        body = json.loads(request.content)
        if request.url.path == "/api/chat":
            last = body["messages"][-1]
            if last["role"] == "user":
                ctx = json.loads(last["content"])
                turns.append((ctx["text"], ctx.get("active_target")))
                assert ctx["text"] in (OLD_WORDS, NEW_WORDS)
                focus = "keys" if ctx["text"] == OLD_WORDS else "red keys"
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "function": {"name": "look", "arguments": {"focus": focus}},
                                }
                            ],
                        }
                    },
                )
            assert last["role"] == "tool" and last["tool_name"] == "look"
            receipts.append(last["content"])
            if len(receipts) == 1:
                response = OLD_REPLY
            else:
                assert "red key." in last["content"] and "blue key" not in last["content"]
                response = NEW_REPLY
                note("new_model_answer_ready")
                new_plan_done.set()
            return httpx.Response(200, json={"message": {"content": response}})
        assert request.url.path == "/v1/audio/speech"
        text = body["input"]
        synthesis.append(text)
        if text == OLD_REPLY:
            note("old_synthesis_enter")
            started.set()
            # A provider that ignores cancellation can still return valid old bytes.
            while not release.is_set():
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    note("old_synthesis_cancel_observed")
                    cancelled.set()
                    if order == "cooperative":
                        raise
            note("old_synthesis_return")
            returned.set()
            return httpx.Response(200, content=wav(old_pcm))
        assert text == NEW_REPLY
        note("new_synthesis_return")
        return httpx.Response(200, content=wav(new_pcm))

    def send(command):
        commands.append(command)
        if command["op"] == "play":
            note("play_" + ("old" if base64.b64decode(command["pcm"]) == old_pcm else "new"))
            clips.put_nowait(command)

    @asynccontextmanager
    async def speech_endpoint():
        if not loopback:
            yield
            return

        async def synth(request):
            text = (await request.json())["input"]
            synthesis.append(text)
            if text == OLD_REPLY:
                if order == "http_partial_after_ack":
                    stream = web.StreamResponse()
                    await stream.prepare(request)
                    await stream.write(wav(old_pcm)[:44])
                    note("old_wav_header_sent")
                started.set()
                await release.wait()
                note("old_http_handler_finished")
                returned.set()
                if order == "http_partial_after_ack":
                    return stream
                return web.Response(body=wav(old_pcm))
            assert text == NEW_REPLY
            note("new_http_request")
            new_at_server.set()
            if order == "http_serial":
                # The client may cancel while a single-worker service is still busy.
                await returned.wait()
            return web.Response(body=wav(new_pcm))

        server = web.Application()
        server.router.add_post("/v1/audio/speech", synth)
        runner = web.AppRunner(server, handler_cancellation=False)
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            settings.kokoro_url = f"http://127.0.0.1:{runner.addresses[0][1]}"
            yield
        finally:
            release.set()
            await runner.cleanup()

    async with (
        speech_endpoint(),
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(service), trust_env=False) as provider,
    ):
        rt = app.state.runtime
        speaker = rt.conversation.speaker
        rt.conversation.chat.client = provider
        if loopback:
            assert speaker.client is rt.client
        else:
            speaker.client = provider
        voice = MacVoice(rt, send)
        voice.attach()
        rid = voice.rid
        epoch = commands[0]["epoch"]
        old = None
        session = rt.conversation.session_lock
        orig_acquire = session.acquire

        async def trace_acquire():
            current = asyncio.current_task()
            if current is voice.turn and current is not old and session.locked():
                note("new_waiting_on_session_lock")
                waiting_on_session.set()
            return await orig_acquire()

        monkeypatch.setattr(session, "acquire", trace_acquire)

        async def event(kind, phrase, **fields):
            note(f"{kind}_{phrase}")
            await voice.event(dict(event=kind, epoch=epoch, phrase=phrase, **fields))

        try:
            await event("mic", 0, status="listening")
            await event("onset", 1, text="Where")
            await event("words", 1, text=OLD_WORDS)
            old = voice.turn
            await asyncio.wait_for(started.wait(), 3)
            # The old adapter is actively synthesizing but has never made a clip.
            old_receipt = speaker.last_playback_receipt_for(rid)
            assert old_receipt.status == "admitted" and not old_receipt.confirmed
            assert speaker.playback_key(rid) is None and clips.empty() and not speaker.spoken
            generation = rt.pet.turn_states[rid].generation

            if order == "normal":
                release.set()
                first = await asyncio.wait_for(clips.get(), 3)
                assert base64.b64decode(first["pcm"]) == old_pcm
                await event("ended", 1, id=first["id"], played=True)
                await asyncio.wait_for(old, 3)
                assert speaker.last_playback_confirmed_for(rid)
                assert [row["text"] for row in speaker.spoken] == [OLD_REPLY]
                assert not cancelled.is_set()

            await event("onset", 2, text="Actually")
            await event("words", 2, text=NEW_WORDS)
            if order != "normal" and not loopback:
                await asyncio.wait_for(cancelled.wait(), 3)
                assert not returned.is_set()
            if order == "late_resistant":
                # Diagnostic at the actual serialization boundary, not a sleep.
                await asyncio.wait_for(new_plan_done.wait(), 3)
                await asyncio.wait_for(waiting_on_session.wait(), 3)
                assert session.locked() and not returned.is_set() and clips.empty()
                assert synthesis == [OLD_REPLY] and not speaker.spoken
                retired = speaker.last_playback_receipt_for(rid)
                assert retired.utterance_id == old_receipt.utterance_id
                assert retired.status == "aborted" and not retired.confirmed
                note("verified_fresh_plan_waiting_for_old_synthesis")
                release.set()
                await asyncio.wait_for(returned.wait(), 3)
            if order == "http_serial":
                await asyncio.wait_for(new_at_server.wait(), 3)
                assert not returned.is_set() and clips.empty()
                note("new_request_at_busy_service")
                release.set()
                await asyncio.wait_for(returned.wait(), 3)
            second = await asyncio.wait_for(clips.get(), 3)
            if loopback and order != "http_serial":
                assert not returned.is_set() and not release.is_set()
                if order == "http_before_ack":
                    release.set()
                    await asyncio.wait_for(returned.wait(), 3)
            assert base64.b64decode(second["pcm"]) == new_pcm
            assert speaker.playback_key(rid) == second["id"]
            new_receipt = speaker.last_playback_receipt_for(rid)
            assert new_receipt.status == "transmitted" and not new_receipt.confirmed
            assert new_receipt.utterance_id != old_receipt.utterance_id
            assert rt.pet.turn_states[rid].generation > generation
            assert turns == [(OLD_WORDS, None), (NEW_WORDS, "keys")]
            assert len(receipts) == 2 and synthesis == [OLD_REPLY, NEW_REPLY]

            if order != "normal":
                done, _ = await asyncio.wait({old}, timeout=3)
                assert old in done and (old.cancelled() or old.result() is None)
                assert speaker.playback_key(rid) == second["id"]
                assert speaker.last_playback_receipt_for(rid) == new_receipt
                assert not speaker.last_playback_confirmed_for(rid)
                assert not speaker.spoken and clips.empty()

            await event("ended", 2, id=second["id"], played=True)
            await asyncio.wait_for(voice.turn, 3)
            confirmed = speaker.last_playback_receipt_for(rid)
            assert confirmed.confirmed and confirmed.utterance_id == new_receipt.utterance_id
            if order in ("http_after_ack", "http_partial_after_ack"):
                assert not returned.is_set()
                release.set()
                await asyncio.wait_for(returned.wait(), 3)
                assert speaker.last_playback_receipt_for(rid) == confirmed
            assert returned.is_set() is (order != "cooperative")

            expected = [OLD_REPLY, NEW_REPLY] if order == "normal" else [NEW_REPLY]
            assert [row["text"] for row in speaker.spoken] == expected
            assert speaker.playback_key(rid) is None and clips.empty()
            history = rt.conversation.histories[rid]
            correction = [
                {"role": "user", "content": NEW_WORDS},
                {"role": "assistant", "content": NEW_REPLY},
            ]
            assert (
                history[-2:] == correction and rt.pet.turn_states[rid].active_target == "red keys"
            )
            if order != "normal":
                assert history == correction
                assert sum(c["op"] == "play" for c in commands) == 1
            else:
                assert sum(c["op"] == "play" for c in commands) == 2
            assert not rt.coordinator.has_motion_authority(rid) and not rt.coordinator.jobs
            print("S02_HELD_TTS", order, trace, "spoken", expected, "history", history)
        finally:
            print("S02_TRACE", order, trace, "synthesis", synthesis, "turns", turns)
            release.set()
            if old is not None and not old.done():
                await asyncio.gather(old, return_exceptions=True)
            await voice.close()
