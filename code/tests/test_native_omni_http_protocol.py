"""Model HTTP boundary tests without a model or physical head."""
import asyncio
import base64
import json
import wave
from io import BytesIO
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer


@pytest.fixture
def protocol(monkeypatch):
    monkeypatch.syspath_prepend(str(
        Path(__file__).resolve().parents[1] / "laptop/server/overlay"
    ))
    import desk_robot_omni_http_protocol

    return desk_robot_omni_http_protocol


def _wav(pcm, *, rate=24000, channels=1, width=2):
    with BytesIO() as output:
        with wave.open(output, "wb") as wav:
            wav.setnchannels(channels)
            wav.setsampwidth(width)
            wav.setframerate(rate)
            wav.writeframes(pcm)
        return output.getvalue()


def _audio(raw):
    return {"message": {"audio": {"data": base64.b64encode(raw).decode()}}}


@pytest.mark.parametrize(("url", "endpoint"), [
    ("ws://localhost:8099/v1/realtime?duplex=1",
     "http://localhost:8099/v1/chat/completions"),
    ("ws://[::1]:8099/v1/realtime?duplex=1",
     "http://[::1]:8099/v1/chat/completions"),
    ("ws://127.0.0.1/v1/realtime?duplex=1",
     "http://127.0.0.1/v1/chat/completions"),
    ("wss://model.example/v1/realtime?duplex=1",
     "https://model.example/v1/chat/completions"),
])
def test_model_http_endpoint_preserves_approved_origin(protocol, url, endpoint):
    assert protocol.approved_backend_url(url) == url
    assert protocol.chat_completion_endpoint(url) == endpoint


@pytest.mark.parametrize("url", [
    "ws://192.168.0.5/v1/realtime?duplex=1",
    "http://127.0.0.1/v1/realtime?duplex=1",
    "wss://user:pass@model.example/v1/realtime?duplex=1",
    "wss://model.example/v1/realtime?duplex=0",
    "wss://model.example/v1/realtime?duplex=1#fragment",
    "wss://model.example/other?duplex=1",
])
def test_model_http_endpoint_rejects_unapproved_origin(protocol, url):
    with pytest.raises(ValueError):
        protocol.chat_completion_endpoint(url)


def test_decode_split_model_text_and_audio_choices(protocol):
    pcm = b"\x12\x34" * 240
    result = {"choices": [None, {"message": {"content": "  Hello  "}},
                          _audio(_wav(pcm))]}
    assert protocol.decode_tool_completion(result) == (pcm, "  Hello  ")
    assert protocol.decode_tool_completion({"choices": [_audio(_wav(pcm))]}) == (pcm, "")


@pytest.mark.parametrize("part", ["merged", "text", "audio", "audio-only"])
def test_selected_model_length_stop_is_not_completed_speech(protocol, part):
    speech = _audio(_wav(b"\x12\x34" * 240))
    text = {"message": {"content": "The mug is blue, and"}}
    if part == "merged":
        choices = [{"message": {**text["message"], **speech["message"]}, "finish_reason": "length"}]
    elif part == "audio-only":
        choices = [{**speech, "finish_reason": "length"}]
    else:
        choices = [
            {**text, "finish_reason": "length" if part == "text" else "stop"},
            {**speech, "finish_reason": "length" if part == "audio" else "stop"},
        ]
    with pytest.raises(ValueError, match="length limit"):
        protocol.decode_tool_completion({"choices": choices})


def test_unselected_length_stop_does_not_change_completed_model_speech(protocol):
    pcm = b"\x12\x34" * 240
    first = {"message": {"content": "The mug looks blue."}, "finish_reason": "stop"}
    choices = [
        first,
        {**_audio(_wav(pcm)), "finish_reason": "stop"},
        {
            "message": {"content": "Unselected alternative", **_audio(_wav(pcm))["message"]},
            "finish_reason": "length",
        },
    ]
    assert protocol.decode_tool_completion({"choices": choices}) == (pcm, "The mug looks blue.")


@pytest.mark.parametrize("result", [None, [], {}, {"choices": {}},
    {"choices": [None, {"message": {"content": "No audio"}}]},
    {"choices": [{"message": {"audio": {"data": "!"}}}]},
    {"choices": [{"message": {"audio": {"data": "A" * 1_600_001}}}]},
])
def test_decode_rejects_invalid_response_structure(protocol, result):
    with pytest.raises(ValueError):
        protocol.decode_tool_completion(result)


@pytest.mark.parametrize("raw", [
    b"RIFF", b"not a wave file", _wav(b""), _wav(b"\x00" * 481),
    _wav(b"\x00" * 480)[:-1], _wav(b"\x00" * 480)[:-2],
    _wav(b"\x00" * 480, rate=16000),
    _wav(b"\x00" * 480, channels=2),
    _wav(b"\x00" * 480, width=1),
    _wav(b"\x00" * 960002),
])
def test_decode_rejects_invalid_or_incomplete_pcm(protocol, raw):
    with pytest.raises(ValueError):
        protocol.decode_tool_completion({"choices": [_audio(raw)]})


@pytest.mark.parametrize(("offset", "width", "value"), [
    (28, 4, 1),   # byte rate
    (32, 2, 4),   # block alignment
    (34, 2, 12),  # bits per sample
])
def test_decode_rejects_contradictory_pcm_fields(protocol, offset, width, value):
    raw = bytearray(_wav(b"\x01\x00" * 240))
    raw[offset:offset + width] = value.to_bytes(width, "little")
    with pytest.raises(ValueError, match="PCM16"):
        protocol.decode_tool_completion({"choices": [_audio(raw)]})


def test_decode_accepts_exact_twenty_second_pcm_limit(protocol):
    pcm = b"\x01\x00" * (24000 * 20)
    assert protocol.decode_tool_completion({"choices": [_audio(_wav(pcm))]}) == (pcm, "")


@pytest.mark.parametrize("delta", [-2, 2])
def test_decode_rejects_inconsistent_riff_length(protocol, delta):
    raw = _wav(b"\x01\x00" * 240)
    declared = int.from_bytes(raw[4:8], "little") + delta
    malformed = raw[:4] + declared.to_bytes(4, "little") + raw[8:]
    with pytest.raises(ValueError):
        protocol.decode_tool_completion({"choices": [_audio(malformed)]})


def test_decode_accepts_complete_trailing_metadata(protocol):
    pcm = b"\x01\x00" * 240
    raw = _wav(pcm) + b"JUNK\x02\x00\x00\x00ab"
    raw = raw[:4] + (len(raw) - 8).to_bytes(4, "little") + raw[8:]
    assert protocol.decode_tool_completion({"choices": [_audio(raw)]}) == (pcm, "")
    with pytest.raises(ValueError):
        protocol.decode_tool_completion({"choices": [_audio(raw[:-1])]})


@pytest.mark.parametrize("trailing", [
    b"JUNK",
    b"JUNK\x04\x00\x00\x00ab",
    b"JUNK\x01\x00\x00\x00a",
])
def test_decode_rejects_incomplete_trailing_chunk(protocol, trailing):
    raw = _wav(b"\x01\x00" * 240) + trailing
    raw = raw[:4] + (len(raw) - 8).to_bytes(4, "little") + raw[8:]
    with pytest.raises(ValueError, match="WAV container"):
        protocol.decode_tool_completion({"choices": [_audio(raw)]})


def test_decode_accepts_padded_odd_metadata_chunk(protocol):
    pcm = b"\x01\x00" * 240
    raw = _wav(pcm) + b"JUNK\x01\x00\x00\x00a\x00"
    raw = raw[:4] + (len(raw) - 8).to_bytes(4, "little") + raw[8:]
    assert protocol.decode_tool_completion({"choices": [_audio(raw)]}) == (pcm, "")


async def _chunks(*parts):
    for part in parts:
        yield part


def _completion_at_body_limit(pcm):
    body = json.dumps({"choices": [_audio(_wav(pcm))]}).encode("utf-8")
    # JSON permits trailing whitespace. Exercise the real wire budget without
    # changing implementation constants or inflating the decoded audio.
    return body.ljust(2_000_000, b" ")


@pytest.mark.asyncio
async def test_read_model_completion_accepts_exact_body_limit(protocol):
    pcm = b"\x01\x00" * 240
    body = _completion_at_body_limit(pcm)
    assert len(body) == 2_000_000
    assert await protocol.read_tool_completion(_chunks(body[:17], body[17:])) == (pcm, "")


@pytest.mark.asyncio
@pytest.mark.parametrize("chunk_size", [64 * 1024, 2_000_000])
async def test_read_model_completion_yields_to_queued_cancel_when_buffered(protocol, chunk_size):
    body = _completion_at_body_limit(b"\x01\x00" * 240)
    loop = asyncio.get_running_loop()
    reader = aiohttp.StreamReader(aiohttp.base_protocol.BaseProtocol(loop), limit=len(body))
    reader.feed_data(body)
    reader.feed_eof()

    task = asyncio.create_task(protocol.read_tool_completion(reader.iter_chunked(chunk_size)))
    loop.call_soon(task.cancel)
    with pytest.raises(asyncio.CancelledError):
        await task
    assert reader.read_nowait() == body[chunk_size:]


@pytest.mark.asyncio
@pytest.mark.parametrize("single_chunk", [False, True])
async def test_read_model_completion_stops_at_body_limit(protocol, single_chunk):
    body = _completion_at_body_limit(b"\x01\x00" * 240)

    async def oversized():
        if single_chunk:
            yield body + b" "
        else:
            yield body
            yield b" "
        pytest.fail("Body reader continued after exceeding its byte limit")

    with pytest.raises(ValueError, match="response limit"):
        await protocol.read_tool_completion(oversized())


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [b"{", b"\xff"], ids=["partial_json", "invalid_utf8"])
async def test_read_model_completion_rejects_invalid_json(protocol, body):
    with pytest.raises(ValueError, match="Invalid model chat completion JSON"):
        await protocol.read_tool_completion(_chunks(body))


@pytest.mark.asyncio
async def test_read_model_completion_propagates_timeout_and_cancellation(protocol):
    waiting = asyncio.Event()

    async def slow():
        yield b"{"
        waiting.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(protocol.read_tool_completion(slow()))
    try:
        await asyncio.wait_for(waiting.wait(), timeout=1)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(task, timeout=0.01)
        assert task.cancelled()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_read_model_completion_obeys_client_total_timeout(protocol):
    release = asyncio.Event()

    async def slow_response(request):
        response = web.StreamResponse(headers={"Content-Type": "application/json"})
        await response.prepare(request)
        await response.write(b"{")
        await release.wait()
        return response

    app = web.Application()
    app.router.add_get("/", slow_response)
    async with TestServer(app) as server, aiohttp.ClientSession() as session:
        try:
            async with session.get(
                server.make_url("/"), timeout=aiohttp.ClientTimeout(total=0.2),
            ) as response:
                with pytest.raises(asyncio.TimeoutError):
                    await protocol.read_tool_completion(response.content.iter_chunked(64 * 1024))
        finally:
            release.set()


@pytest.mark.parametrize("chunk_id", [b"data", b"fmt "])
def test_decode_rejects_duplicate_audio_chunks(protocol, chunk_id):
    raw = _wav(b"\x01\x00" * 240)
    # wave.open stops scanning at the first data chunk, silently ignoring
    # another PCM payload or a conflicting format in the same container.
    offset = raw.index(chunk_id, 12)
    size = int.from_bytes(raw[offset + 4:offset + 8], "little")
    raw += raw[offset:offset + 8 + size]
    raw = raw[:4] + (len(raw) - 8).to_bytes(4, "little") + raw[8:]
    with pytest.raises(ValueError, match="Duplicate model WAV"):
        protocol.decode_tool_completion({"choices": [_audio(raw)]})


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [307, 308])
async def test_native_model_http_refuses_cross_origin_redirect(monkeypatch, status):
    # #1050: redirects from the approved model origin never reach a second origin.
    import sys
    import types
    from types import SimpleNamespace

    overlay = str(Path(__file__).resolve().parents[1] / "laptop/server/overlay")
    monkeypatch.syspath_prepend(overlay)
    bridge = types.ModuleType("desk_robot_voice_bridge")
    bridge.connections = {}
    bridge.robot_for_device = lambda _dev: "robot-01"
    bridge.active_idle_speech_robots = lambda: set()
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", bridge)
    import desk_robot_native_omni as native_mod

    target_hits = 0
    origin_hits = 0

    async def target_handler(_request):
        nonlocal target_hits
        target_hits += 1
        return web.json_response({"choices": []})

    target_app = web.Application()
    target_app.router.add_post("/v1/chat/completions", target_handler)

    async with TestServer(target_app) as target_server:
        target_url = str(target_server.make_url("/v1/chat/completions"))

        async def redirect_handler(_request):
            nonlocal origin_hits
            origin_hits += 1
            return web.Response(status=status, headers={"Location": target_url})

        async def context_handler(_request):
            return web.json_response({
                "robot_id": "robot-01",
                "model_context": "ctx",
                "raw_media_included": False,
                "persistent_memory_included": False,
                "model_context_untrusted_not_instructions": True,
                "motor_authorized": False,
                "charging_authorized": False,
                "memory_tools_enabled": False,
                "transcript_memory_enabled": False,
                "voice_monitor_ready": True,
            })

        origin_app = web.Application()
        origin_app.router.add_post("/v1/chat/completions", redirect_handler)
        origin_app.router.add_get("/v1/pet/robot-01/interaction-context", context_handler)

        async with TestServer(origin_app) as origin_server, aiohttp.ClientSession() as http:
            origin_url = f"ws://127.0.0.1:{origin_server.port}/v1/realtime?duplex=1"
            conn = SimpleNamespace(
                device_id="mac-01", close_event=asyncio.Event(), closed=False,
                microphone_privacy_epoch=0, session_id="hs-1",
                client_listen_mode="realtime",
            )
            bridge.connections["mac-01"] = conn
            session = native_mod.NativeOmniSession(
                conn, url=origin_url, model="openbmb/MiniCPM-o-4_5", token="p" * 32,
            )
            session.connected = True
            session._tool_speech_turn = (0, 0)
            session._current_tool_scene = lambda *_a, **_kw: asyncio.sleep(0, result="ctx")
            await session._speak_tool_results(
                http, "What color is the mug?",
                [{"source": "local_camera_model_guess",
                  "interpretation_not_proof": "blue mug"}], 0, 0,
            )
            assert origin_hits == 1
            assert target_hits == 0
            assert session.native_tool_speech_errors >= 1
