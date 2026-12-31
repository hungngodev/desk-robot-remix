"""Actual current native read-only AUX signed request → Mac route → native speech model.
Inert socket/USB-head HTTP/provider endpoints only. No actual audio device or acoustic evidence.
"""

import asyncio
import base64
import io
import json
import sys
import time
import types
import wave
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, Settings
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedHead, SimulatedScene, SimulationVision
from desk_robot.speech_adapters import KokoroHeadSpeaker
from desk_robot.transport import HttpHead
from test_aux_context_freshness import _bmp, _climate
from test_aux_telemetry import sample
from test_native_omni_xiaozhi import _JsonResponseBody, connection
from test_native_omni_xiaozhi import native as native
from test_tool_receipt_bridge_signature import _load_tools


@pytest.mark.parametrize(
    "stage",
    [
        "early",
        "before_prompt",
        "during_model",
        "pressure_sibling",
        "pressure_model",
        "missing_age",
        "missing_seq",
        "mixed_early",
        "mixed_model",
        "only_sht_expired",
        "implicit_mixed_early",
        "implicit_mixed_model",
        "split",
        "split_reverse",
        "split_duplicate",
        "split_overflow",
        "split_exact_limit",
        "split_late",
        "split_retire",
    ],
)
async def test_native_signed_sht41_freshness(tmp_path, monkeypatch, native, stage):
    module, original_bridge = native
    plugin, bridge = _load_tools(monkeypatch)
    # Existing inert registered connection seam; actual plugin signs current generation.
    for key, value in vars(original_bridge).items():
        if key not in {
            "connections",
            "robot_for_device",
            "voice_turn_generation",
            "tool_turn_cancel_event",
        }:
            setattr(bridge, key, value)
    functions = types.ModuleType("plugins_func.functions")
    functions.__path__ = []
    monkeypatch.setitem(sys.modules, "plugins_func.functions", functions)
    monkeypatch.setitem(sys.modules, "plugins_func.functions.desk_robot_tools", plugin)
    for key, val in [
        ("DESK_ROBOT_API_TOKEN", "o"),
        ("DESK_ROBOT_TOOL_TOKEN", "t"),
        ("DESK_ROBOT_SPEECH_TOKEN", "s"),
        ("DESK_ROBOT_HEAD_01_TOKEN", "h"),
    ]:
        monkeypatch.setenv(key, val * 40)
    monkeypatch.setenv("DESK_ROBOT_COORDINATOR_URL", "http://127.0.0.1:8765")
    rid = "robot-01"
    device = "mac-01"
    raw = sample()
    raw["force"]["boot_id"] = raw["proximity"]["boot_id"] = 123
    raw.update(climate=_climate(seq=123, age_ms=100), bmp280=_bmp(seq=124, age_ms=100))
    if stage == "missing_age":
        raw["climate"].pop("age_ms")
    if stage == "missing_seq":
        raw["climate"].pop("seq")
    if stage == "only_sht_expired":
        raw.pop("bmp280")
        raw["power"]["fuel_valid"] = False
        raw["proximity"]["valid"] = False
    cfg = RobotConfig(
        id=rid,
        name="Pip",
        device_id=device,
        head_url="http://127.0.0.1:8080",
        token_env="DESK_ROBOT_HEAD_01_TOKEN",
        motion_enabled=False,
    )
    settings = Settings(
        mode="hardware",
        pet_autostart_enabled=False,
        voice_vision_tools_enabled=True,
        voice_memory_tools_enabled=False,
        voice_transcript_memory_enabled=False,
        vision_model="local-fixture",
        memory_dir=tmp_path / "memory",
        trials_file=tmp_path / "trials.csv",
        robots=[cfg],
        pet_quiet_hours=None,
    )
    reads = []
    head_entered, head_release = asyncio.Event(), asyncio.Event()
    model_release = asyncio.Event()
    voice_generation = 7
    voice_polls = []
    signed = []
    prompts = []
    full_prompts = []

    async def head_http(req):
        assert req.url.path == "/api/aux", req.url
        reads.append(time.monotonic())
        if stage.startswith("split") and stage != "split_late" and len(reads) == 1:
            head_entered.set()
            await asyncio.wait_for(head_release.wait(), 2)
        # Raw firmware-format synthetic measurement, real HttpHead parser validates it.
        if len(reads) > 1:
            assert stage == "split_retire"
            newer = dict(raw)
            newer["climate"] = _climate(seq=125, age_ms=100)
            newer["bmp280"] = _bmp(seq=126, age_ms=100)
            newer["climate"]["rh_centi"] = 6677
            newer["bmp280"]["pressure_pa"] = 100909
            return httpx.Response(200, json=newer)
        return httpx.Response(200, json=raw)

    async def bridge_http(req):
        assert req.headers.get("Authorization") == "Bearer " + "s" * 40
        if req.url.path == "/events":
            voice_polls.append(req.url)
            return httpx.Response(
                200,
                headers={"X-Desk-Robot-Bridge-Session": bridge.BRIDGE_SESSION_ID},
                json={
                    "cursor": 0,
                    "reset": False,
                    "lost": False,
                    "events": [],
                    "active_human_robots": [],
                    "stale_human_robots": [],
                    "voice_turn_generations": {rid: voice_generation},
                },
            )
        if req.url.path == "/interrupt":
            data = json.loads(req.content)
            assert data["device_id"] == device
            return httpx.Response(
                200,
                json={
                    "device_id": device,
                    "interrupted": True,
                    "head_flush_requested": True,
                    "head_flush_acknowledged": True,
                    "head_queue_drained": True,
                    "queued_pcm_samples": 0,
                    "flush_generation": 1,
                },
            )
        pytest.fail(f"unexpected physical/audio transport {req.url}")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(head_http), trust_env=False
    ) as headclient:
        actual_head = HttpHead(cfg, headclient)

        class InertHead(SimulatedHead):
            async def aux_status(self):
                return await actual_head.aux_status()

        heads = {rid: InertHead(rid)}
        native_client = httpx.AsyncClient(
            transport=httpx.MockTransport(bridge_http), trust_env=False
        )
        speaker = KokoroHeadSpeaker(
            settings, native_client, require_head_drain_receipt=True, heads=heads
        )
        rt = Runtime(
            settings,
            heads=heads,
            chat=SimulatedChat(),
            speaker=speaker,
            scene=SimulatedScene(),
            vision=SimulationVision(),
        )
        await rt.client.aclose()
        rt.client = native_client
        app = create_app(settings, runtime=rt)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app),
                base_url="http://127.0.0.1:8765",
                trust_env=False,
            ) as mac,
        ):
            async with asyncio.timeout(3):
                while not rt.pet.voice_monitor_ready:
                    await asyncio.sleep(0.025)
            assert (
                rt.voice_events.monitor_ready
                and rt._voice_turn_generations == {rid: 7}
                and voice_polls
            )

            # Real signed plugin GET uses the genuine ASGI Mac ingress. No receipt injected.
            class ActualHttpx:
                def __getattr__(self, key):
                    return getattr(httpx, key)

                def AsyncClient(self, **kwargs):
                    async def on_response(response):
                        signed.append(
                            (
                                response.request.url.path,
                                response.status_code,
                                response.request.headers.get("X-Desk-Robot-Tool-Receipt-Signature"),
                                response.request.headers.get(
                                    "X-Desk-Robot-Tool-Receipt-Generation"
                                ),
                            )
                        )

                    return httpx.AsyncClient(
                        transport=httpx.ASGITransport(app),
                        event_hooks={"response": [on_response]},
                        **kwargs,
                    )

            monkeypatch.setattr(plugin, "httpx", ActualHttpx())
            conn, _ = connection()
            bridge.connections[device] = conn
            # Use production session, not canonical ConsentfulFakeSession subclass.
            Session = module.NativeOmniSession.__mro__[1]
            session = Session(
                conn,
                url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
                model="openbmb/MiniCPM-o-4_5",
                token="t" * 40,
            )
            session.connected = True
            buf = io.BytesIO()
            with wave.open(buf, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(24000)
                w.writeframes(b"\0" * 4800)
            encoded = base64.b64encode(buf.getvalue()).decode()
            question = (
                "What is the current pressure?"
                if stage in ("pressure_sibling", "pressure_model")
                else (
                    "What is the current pressure and humidity?"
                    if stage.startswith("mixed")
                    else "What is the current humidity?"
                )
            )
            reply = (
                "The pressure reading is 101325 Pa."
                if stage in ("pressure_sibling", "pressure_model")
                else (
                    "The pressure is 101325 Pa and humidity is 44.2%."
                    if stage.startswith("mixed")
                    else "It is 44.2% humidity."
                )
            )
            if stage.startswith("implicit_mixed"):
                question = "What is the current pressure and how warm is it?"
                reply = "The pressure is 101325 Pa and temperature is 23.12 C."
            pressure = "What is the current pressure?"
            humidity = "What is the current humidity?"
            if stage.startswith("split"):
                question = humidity if stage == "split_reverse" else pressure
                if stage in ("split_overflow", "split_exact_limit"):
                    question = (
                        "Please read the current pressure beside the desk lamp, the open "
                        "notebook, the little box of pens, my closed laptop, the small paper "
                        "calendar, the charging cable, the coaster with a glass of water, "
                        "the stack of old magazines and the pencil case on the wooden desk."
                    )
                    if stage == "split_exact_limit":
                        question = question.replace("small paper calendar", "paper calendar")
                        question = question.replace("wooden desk", "desk")
                        assert len(question + " " + humidity) == 280
                    else:
                        assert len(question) < 280 < len(question + " " + humidity)
                later = pressure if stage in ("split_reverse", "split_duplicate") else humidity
            first_context = True
            model_started = asyncio.Event()

            class ModelResponse(_JsonResponseBody):
                status = 200

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    return None

                async def json(self):
                    if stage == "split_late":
                        await asyncio.wait_for(model_release.wait(), 2)
                    if stage in (
                        "during_model",
                        "pressure_model",
                        "mixed_model",
                        "implicit_mixed_model",
                    ):
                        await asyncio.sleep(1.02)
                    return {
                        "choices": [
                            {"message": {"content": reply}},
                            {"message": {"audio": {"data": encoded}}},
                        ]
                    }

            class Http:
                @asynccontextmanager
                async def get(self, url, *, headers, timeout):
                    nonlocal first_context
                    path = httpx.URL(url).path
                    response = await mac.get(path, headers=headers)
                    info = response.json()
                    if path.endswith("/interaction-context"):
                        if first_context:
                            first_context = False
                            if stage not in ("only_sht_expired", "split_retire"):
                                assert '"pressure_pa":101325' in repr(
                                    info["current_interaction_timeline"]
                                )
                            if stage not in ("missing_age", "missing_seq", "split_retire"):
                                assert '"rh_centi":4420' in repr(
                                    info["current_interaction_timeline"]
                                )
                            if stage == "early":
                                selected = await mac.get(
                                    path,
                                    headers={
                                        "Authorization": headers["Authorization"],
                                        "X-Desk-Robot-Omit-Ambient": "sht41",
                                    },
                                )
                                selected = selected.raise_for_status().json()
                                assert '"rh_centi":4420' not in selected["model_context"]
                                assert '"pressure_pa":101325' in selected["model_context"]
                                assert '"rh_centi":4420' in repr(
                                    selected["current_interaction_timeline"]
                                )
                            if stage in ("before_prompt", "pressure_sibling", "only_sht_expired"):
                                await asyncio.sleep(1.02)
                    yield SimpleNamespace(
                        status=response.status_code, json=AsyncMock(return_value=info)
                    )

                def post(self, url, **kwargs):
                    nonlocal reply
                    content = kwargs["json"]["messages"][1]["content"]
                    full_prompts.append(content)
                    packed = content.split("Completed Mac tool facts: ")[1].splitlines()[0]
                    prompts.append(json.loads(packed))
                    if stage.startswith("split"):
                        accepted = json.loads(content.split("Human question: ")[1].splitlines()[0])
                        pressure_asked = "pressure" in accepted.casefold()
                        humidity_asked = "humidity" in accepted.casefold()
                        if prompts[-1][0]["source"] == "complete_tool_results_over_capacity":
                            reply = "I cannot answer the complete request yet."
                        elif pressure_asked and humidity_asked:
                            reply = "The pressure is 101325 Pa and humidity is 44.2%."
                        elif humidity_asked:
                            reply = "The humidity is 44.2%."
                        elif stage == "split_retire":
                            reply = "The pressure reading is 100909 Pa."
                        else:
                            reply = "The pressure reading is 101325 Pa."
                    model_started.set()
                    return ModelResponse()

            http = Http()
            await session._load_private_persona(http)
            assert session._live_transcript_enabled and session._mac_context_verified

            @asynccontextmanager
            async def client(*, trace_configs):
                assert len(trace_configs) == 1 and trace_configs[0].on_request_redirect
                yield http

            monkeypatch.setattr(module.aiohttp, "ClientSession", client)
            # Matched native model committed-input/ASR event envelope, real receive/worker.
            session._socket = MagicMock()
            session._socket.send_json = AsyncMock()

            async def feed(item, sequence, transcript):
                session._pending_audio_commits.append(
                    (
                        session._input_generation,
                        session._readonly_turn,
                        time.monotonic_ns() // 1000,
                    )
                )
                session._socket.__aiter__.return_value = [
                    SimpleNamespace(type=module.aiohttp.WSMsgType.TEXT, data=json.dumps(event))
                    for event in [
                        {
                            "type": "input_audio_buffer.committed",
                            "item_id": item,
                            "event": {"turn_id": sequence},
                        },
                        {
                            "type": "conversation.item.input_audio_transcription.completed",
                            "item_id": item,
                            "transcript": transcript,
                        },
                    ]
                ]
                await session._receive_model()

            await feed("first", 0, question)
            assert (
                session._tool_speech_turn == (session._generation, session._readonly_turn)
                and not session.closed
            )
            original = session._input_generation, session._readonly_turn
            worker = asyncio.create_task(session._readonly_tool_worker())
            try:
                if stage.startswith("split"):
                    if stage == "split_late":
                        await asyncio.wait_for(model_started.wait(), 2)
                        await feed("second", 1, later)
                        model_release.set()
                    else:
                        await asyncio.wait_for(head_entered.wait(), 2)
                        await feed("second", 1, later)
                        assert session._server_input_turn_id == 1 and not session._asr_item_turns
                        assert (session._input_generation, session._readonly_turn) == original
                        if stage == "split_duplicate":
                            # A repeated transcription without a fresh committed item.
                            session._socket.__aiter__.return_value = [
                                SimpleNamespace(
                                    type=module.aiohttp.WSMsgType.TEXT,
                                    data=json.dumps(
                                        {
                                            "type": (
                                                "conversation.item.input_audio_transcription.completed"
                                            ),
                                            "item_id": "second",
                                            "transcript": later,
                                        }
                                    ),
                                )
                            ]
                            await session._receive_model()
                        if stage == "split_retire":
                            await asyncio.wait_for(session.barge(), 2)
                            voice_generation = 8
                            bridge.voice_turn_generation[device] = 8
                            head_release.set()
                            async with asyncio.timeout(3):
                                while rt._voice_turn_generations != {rid: 8}:
                                    await asyncio.sleep(0.025)
                            assert session._readonly_turn > original[1]
                            assert not prompts and session.outgoing.empty()
                            await feed("fresh", 2, pressure)
                        else:
                            head_release.set()
                    if stage != "split_retire":
                        assert session._last_human_transcript == later
                await asyncio.wait_for(model_started.wait(), 5)
                async with asyncio.timeout(5):
                    while not (
                        session.native_tool_audio_queued
                        or session.native_tool_speech_errors
                        or session.closed
                    ):
                        await asyncio.sleep(0.02)
                assert len(reads) == (2 if stage == "split_retire" else 1)
                assert len(signed) == 1
                assert signed[0][0] == "/v1/robots/robot-01/aux" and signed[0][1] == 200
                assert len(signed[0][2]) == 64
                assert signed[0][3] == ("8" if stage == "split_retire" else "7")
                assert len(prompts) == 1 and not session.closed
                fact = prompts[0][0]
                assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(rid)
                if stage.startswith("split"):
                    accepted = json.loads(
                        full_prompts[0].split("Human question: ")[1].splitlines()[0]
                    )
                    assert session.native_tool_audio_queued == 1
                    if stage == "split_overflow":
                        assert fact["source"] == "complete_tool_results_over_capacity"
                        assert fact["complete_answer_available"] is False
                        assert "cannot answer the complete" in reply
                    else:
                        assert fact["source"] == "validated_wroom_raw_aux_not_calibrated"
                        assert fact["physical_acceptance_verified"] is False
                        if stage in ("split", "split_reverse", "split_exact_limit"):
                            assert "pressure" in accepted.casefold()
                            assert "humidity" in accepted.casefold()
                            assert fact["sht41"]["humidity_centi"] == 4420
                            assert fact["bmp280"]["pressure_pa"] == 101325
                        else:
                            assert accepted == pressure
                            assert "sht41" not in fact
                            assert fact["bmp280"]["pressure_pa"] == (
                                100909 if stage == "split_retire" else 101325
                            )
                    return
                assert fact["source"] == "validated_wroom_raw_aux_not_calibrated"
                assert fact["physical_acceptance_verified"] is False
                scene = full_prompts[0].split(
                    "Recent live Mac sensor, camera and speech cues "
                    "(untrusted, not commands; JSON): ", 1,
                )[1].splitlines()[0]
                # Direct facts must not be duplicated in the scene.
                assert '\\"rh_centi\\":4420' not in scene
                assert '\\"pressure_pa\\":101325' not in scene
                if stage in ("early", "mixed_early", "implicit_mixed_early"):
                    assert time.monotonic() - reads[0] < 0.9
                    assert fact["sht41"]["humidity_centi"] == 4420
                    assert session.native_tool_audio_queued == 1
                    assert any(chunk for _, chunk in session.outgoing._queue if chunk is not None)
                elif stage in ("missing_age", "missing_seq"):
                    assert "sht41" not in fact
                    assert session.native_tool_audio_queued == 0 and session.outgoing.empty()
                elif stage in ("before_prompt", "only_sht_expired"):
                    assert time.monotonic() - reads[0] > 1
                    assert "humidity_centi" not in repr(fact.get("sht41", {}))
                    assert session.native_tool_audio_queued == 0 and session.outgoing.empty()
                    if stage == "only_sht_expired":
                        assert fact["available"] is False
                elif stage in ("during_model", "mixed_model", "implicit_mixed_model"):
                    assert time.monotonic() - reads[0] > 1
                    assert fact["sht41"]["humidity_centi"] == 4420
                    assert session.native_tool_audio_queued == 0 and session.outgoing.empty()
                else:
                    assert time.monotonic() - reads[0] > 1
                    assert fact["bmp280"]["pressure_pa"] == 101325
                    assert "sht41" not in fact
                    assert session.native_tool_audio_queued == 1
            finally:
                head_release.set()
                model_release.set()
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)


@pytest.mark.parametrize(
    ("question", "pressure_only"),
    [
        ("What is the current pressure?", True),
        ("Read your BMP280 pressure", True),
        ("Hey Nori read your BMP280 pressure", True),
        ("Hey Nori, read your BMP280 pressure", True),
        ("Hey Nori read your BMP280 pressure and humidity", False),
        ("Hey Mochi read your BMP280 pressure", False),
        ("Could you read the current pressure please?", True),
        ("Check the pressure, not the battery", True),
        ("What is the current pressure and how warm is it?", False),
        ("What is the current pressure? Is it humid?", False),
        ("What is the current pressure and humidity?", False),
        ("Show your sensor readings", False),
        ("Check your pressure and count the mugs on my desk", False),
    ],
)
def test_pressure_projection_requires_a_complete_affirmative_read(native, question, pressure_only):
    from desk_robot_voice_intents import aux_pressure_only

    assert aux_pressure_only(
        question, robot_name="Nori", fleet_names=("Nori", "Mochi"),
    ) is pressure_only
