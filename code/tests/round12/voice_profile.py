"""Profile one native voice utterance with a controlled model-response wait.

Run explicitly with pytest from code/ (non-default filename). See PROFILE.md.
No native microphone, hardware, live service, or real ASR/audio model is used.
"""

import asyncio
import cProfile
import json
import pstats
import time
import wave
from io import BytesIO

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens

WAIT_S = 0.25
RID = "robot-01"
WORDS = "Tell me a short fact."
REPLY = "A triangle has three sides."


@pytest.mark.parametrize(
    ("rep", "wait_s"),
    [(i, wait) for i in range(3) for wait in ((0, WAIT_S) if i % 2 == 0 else (WAIT_S, 0))],
)
async def test_one_voice_profile(tmp_path, monkeypatch, rep, wait_s):
    setup_started = time.perf_counter()
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    settings.voice_vision_tools_enabled = False
    app = create_app(settings)
    data = BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(b"\x00\x10" * 320)
    played = asyncio.Queue()
    requests = []
    trace = []
    origin = 0.0
    provider_elapsed = None

    def mark(stage):
        trace.append((stage, round(1000 * (time.perf_counter() - origin), 3)))

    def send(command):
        if command["op"] == "play":
            mark("play_handoff")
            played.put_nowait(command["id"])

    async def service(request):
        nonlocal provider_elapsed
        payload = json.loads(request.content)
        if request.url.path == "/api/chat":
            ctx = json.loads(payload["messages"][-1]["content"])
            requests.append(("model", ctx["text"]))
            mark("provider_enter")
            begin = time.perf_counter()
            if wait_s:
                await asyncio.sleep(wait_s)
            provider_elapsed = time.perf_counter() - begin
            mark("provider_exit")
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps(
                            {
                                "action": "speak",
                                "text": REPLY,
                            }
                        )
                    }
                },
            )
        assert request.url.path == "/v1/audio/speech"
        requests.append(("synthesis", payload["input"]))
        mark("synthetic_synthesis_return")
        return httpx.Response(200, content=data.getvalue())

    profile = cProfile.Profile()
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(service), trust_env=False) as provider,
        _open_app(app) as (rt, _),
    ):
        rt.conversation.chat.client = rt.conversation.speaker.client = provider
        voice = MacVoice(rt, send)
        voice.attach()
        epoch = rt.virtual_media.status(RID)["mic_epoch"]
        await voice.event(dict(event="mic", epoch=epoch, status="listening"))
        setup_ms = (time.perf_counter() - setup_started) * 1000
        try:
            origin = time.perf_counter()
            proc_start = time.process_time()
            thread_start = time.thread_time()
            profile.enable()
            try:
                mark("onset")
                await voice.event(dict(event="onset", epoch=epoch, phrase=1, text="Tell"))
                mark("final_words")
                await voice.event(dict(event="words", epoch=epoch, phrase=1, text=WORDS))
                clip = await asyncio.wait_for(played.get(), 5)
                assert not rt.conversation.speaker.last_playback_confirmed_for(RID)
                mark("synthetic_playback_receipt")
                await voice.event(dict(event="ended", epoch=epoch, phrase=1, id=clip, played=True))
                await asyncio.wait_for(voice.turn, 5)
                mark("turn_settled")
            finally:
                profile.disable()
                elapsed_ms = (time.perf_counter() - origin) * 1000
                process_cpu_ms = (time.process_time() - proc_start) * 1000
                thread_cpu_ms = (time.thread_time() - thread_start) * 1000

            assert rt.conversation.speaker.last_playback_confirmed_for(RID)
            assert requests == [("model", WORDS), ("synthesis", REPLY)]
            assert len(rt.conversation.speaker.spoken) == 1 and played.empty()
            assert provider_elapsed is not None
            assert provider_elapsed >= max(0.0, wait_s - 0.002)
        finally:
            cleanup_start = time.perf_counter()
            await voice.close()
    cleanup_ms = (time.perf_counter() - cleanup_start) * 1000

    # Profiling frames are execution-environment details: keep locally, never commit.
    stats_file = tmp_path / "voice.prof"
    profile.dump_stats(str(stats_file))
    stats = pstats.Stats(profile)
    polls = [
        (func[2], values[0], round(values[2] * 1000, 3))
        for func, values in stats.stats.items()
        if "poll' of 'select." in func[2] or "kevent' of 'select." in func[2]
    ]
    poll_ms = round(sum(item[2] for item in polls), 3)
    total_self_ms = stats.total_tt * 1000
    print(
        "VOICE_PROFILE",
        json.dumps(
            {
                "rep": rep,
                "injected_ms": wait_s * 1000,
                "elapsed_ms": round(elapsed_ms, 3),
                "process_cpu_ms": round(process_cpu_ms, 3),
                "main_thread_cpu_ms": round(thread_cpu_ms, 3),
                "provider_wait_ms": round(provider_elapsed * 1000, 3),
                "event_loop_poll_ms": poll_ms,
                "polls": polls,
                "profile_self_ms": round(total_self_ms, 3),
                "setup_ms": round(setup_ms, 3),
                "cleanup_ms": round(cleanup_ms, 3),
                "trace": trace,
            }
        ),
    )
    # Self time preserves where the profiler was actively executing or blocked;
    # cumulative async frame time must not be added across callers.
    stats.strip_dirs().sort_stats("tottime").print_stats(12)
