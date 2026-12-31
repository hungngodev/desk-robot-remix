"""Actual signed native AUX transport and independent APDS acquisition clocks.

Local inert raw firmware packets and model PCM only; no physical calibration,
distance, gesture qualification or audio playback evidence.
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
from desk_robot.aux import validate_aux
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

_APDS_QUESTION = "What are your current APDS9960 proximity sensor readings?"
_PRESSURE = "What is the current pressure?"
_RAW = "apds9960_proximity"
_GESTURE = "apds9960_gesture"


def _packet(stage):
    raw = sample()
    raw["force"]["boot_id"] = raw["proximity"]["boot_id"] = 123
    raw["climate"].update(valid=False, seq=0, age_ms=0)
    raw["power"].update(fuel_valid=False, fuel_age_ms=600)
    raw["proximity"].update(
        valid=True,
        saturated=False,
        raw=99,
        seq=200,
        age_ms=5,
        gesture=1,
        gesture_events=3,
        g_age_ms=50,
        physically_qualified=False,
    )
    prox = raw["proximity"]
    if stage in (
        "late_apds", "pressure_slow", "pressure_sensor_readings", "generic_compound",
        "named_apds", "named_apds_comma", "named_pressure", "named_mixed",
    ):
        raw["bmp280"] = _bmp(seq=124, age_ms=100)
    if stage in ("humidity_slow", "named_pressure", "named_mixed"):
        raw["climate"] = _climate(seq=123, age_ms=100)
    if stage in ("stale_raw", "held_gesture"):
        prox["age_ms"] = 250
    if stage == "stale_gesture":
        prox["g_age_ms"] = 2500
    if stage == "held_gesture":
        prox["g_age_ms"] = 1600
    if stage == "invalid_raw":
        prox.update(valid=False, age_ms=350)
    if stage == "missing_raw_age":
        del prox["age_ms"]
    if stage == "zero_raw_seq":
        # The producer uses next_nonzero_sensor_sequence; zero is not a
        # current conversion even if a malformed receipt presents valid=True.
        prox.update(seq=0, age_ms=0)
    if stage == "missing_gesture_age":
        del prox["g_age_ms"]
    if stage == "zero_gesture_count":
        # The wire serializes age=0 for a zero event counter, including wrap.
        prox.update(gesture_events=0, g_age_ms=0)
    return raw


@pytest.mark.parametrize(
    "stage",
    [
        "early",
        "stale_raw",
        "stale_gesture",
        "held_raw",
        "held_gesture",
        "before_prompt",
        "invalid_raw",
        "missing_raw_age",
        "zero_raw_seq",
        "missing_gesture_age",
        "zero_gesture_count",
        "late_apds",
        "pressure_slow",
        "pressure_sensor_readings",
        "humidity_slow",
        "generic",
        "generic_compound",
        "named_apds",
        "named_apds_comma",
        "named_pressure",
        "named_mixed",
        "named_peer",
        "retire",
    ],
)
async def test_actual_signed_native_apds_freshness(tmp_path, monkeypatch, native, stage):
    module, original_bridge = native
    plugin, bridge = _load_tools(monkeypatch)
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
    rid, device = "robot-01", "mac-01"
    raw = _packet(stage)
    cfg = RobotConfig(
        id=rid,
        name="Nori" if stage.startswith("named_") else "Pip",
        device_id=device,
        head_url="http://127.0.0.1:8080",
        token_env="DESK_ROBOT_HEAD_01_TOKEN",
        motion_enabled=False,
    )
    peer = None
    if stage == "named_peer":
        monkeypatch.setenv("DESK_ROBOT_HEAD_02_TOKEN", "j" * 40)
        peer = RobotConfig(
            id="robot-02", name="Mochi", device_id="mac-02", voice="am_adam",
            head_url="http://127.0.0.2:8080", token_env="DESK_ROBOT_HEAD_02_TOKEN",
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
        robots=[cfg, peer] if peer else [cfg],
        pet_quiet_hours=None,
    )
    reads, signed, polls, prompts, source_clocks, projections, deadline_checks = (
        [],
        [],
        [],
        [],
        [],
        [],
        [],
    )
    head_entered, head_release, model_started = asyncio.Event(), asyncio.Event(), asyncio.Event()
    voice_generation = 7

    def generations():
        return {rid: voice_generation, **({peer.id: 11} if peer else {})}

    async def head_http(req):
        assert req.url.path == "/api/aux"
        reads.append(time.monotonic())
        if stage == "retire":
            if len(reads) == 1:
                head_entered.set()
                await asyncio.wait_for(head_release.wait(), 2)
            else:
                raw["proximity"].update(raw=71, seq=201, age_ms=250, gesture=2, gesture_events=4)
        return httpx.Response(200, json=raw)

    async def bridge_http(req):
        assert req.headers.get("Authorization") == "Bearer " + "s" * 40
        if req.url.path == "/events":
            polls.append(req.url)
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
                    "voice_turn_generations": generations(),
                },
            )
        if req.url.path == "/interrupt":
            target = json.loads(req.content)["device_id"]
            assert target == device or peer is not None and target == peer.device_id
            return httpx.Response(
                200,
                json={
                    "device_id": target,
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
        if peer is not None:
            heads[peer.id] = SimulatedHead(peer.id)
        voice_client = httpx.AsyncClient(
            transport=httpx.MockTransport(bridge_http), trust_env=False
        )
        speaker = KokoroHeadSpeaker(
            settings, voice_client, require_head_drain_receipt=True, heads=heads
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
        rt.client = voice_client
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
                polls and rt.voice_events.monitor_ready
                and rt._voice_turn_generations == generations()
            )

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
            session = module.NativeOmniSession.__mro__[1](
                conn,
                url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
                model="openbmb/MiniCPM-o-4_5",
                token="t" * 40,
            )
            session.connected = True
            # Observe real admission clocks without substituting a clock or receipt.
            build = module.build_grounded_readonly_fact

            def capture_build(route, result, question, started_mono, started_cont):
                source_clocks.append((started_mono, started_cont, dict(result["proximity"])))
                return build(route, result, question, started_mono, started_cont)

            monkeypatch.setattr(module, "build_grounded_readonly_fact", capture_build)
            project = module.filter_fresh_facts_for_speech

            def capture_projection(facts, sample_times, **kwargs):
                assert kwargs["robot_name"] == session._robot_name
                assert kwargs["fleet_names"] == session._fleet_pet_names
                projected, deadlines = project(facts, sample_times, **kwargs)
                projections.append((kwargs["now_mono"], kwargs["now_cont"], tuple(deadlines)))
                return projected, deadlines

            monkeypatch.setattr(module, "filter_fresh_facts_for_speech", capture_projection)
            expired = session._sample_deadlines_expired

            def capture_expiry(deadlines):
                result = expired(deadlines)
                deadline_checks.append(result)
                return result

            monkeypatch.setattr(session, "_sample_deadlines_expired", capture_expiry)

            audio = io.BytesIO()
            with wave.open(audio, "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(24000)
                output.writeframes(b"\0" * 4800)
            encoded = base64.b64encode(audio.getvalue()).decode()
            question = {
                "late_apds": _PRESSURE,
                "pressure_slow": _PRESSURE,
                "pressure_sensor_readings": "What are your current pressure sensor readings?",
                "humidity_slow": "What is the current humidity?",
                "generic": "Show your sensor readings",
                "generic_compound": "Check the pressure and show all sensor readings.",
                "named_apds": "Hey Nori check your proximity and pressure",
                "named_apds_comma": "Hey Nori, check your proximity and pressure.",
                "named_pressure": "Hey Nori read your BMP280 pressure",
                "named_mixed": "Hey Nori read your BMP280 pressure and humidity",
                "named_peer": "Hey Mochi check your proximity and pressure",
            }.get(stage, _APDS_QUESTION)
            first_context = True

            class ModelResponse(_JsonResponseBody):
                status = 200

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    return None

                async def json(self):
                    delay = {
                        "held_raw": 0.20,
                        "held_gesture": 0.20,
                        "pressure_slow": 1.05,
                        "named_pressure": 1.05,
                        "pressure_sensor_readings": 0.25,
                        "humidity_slow": 0.25,
                    }.get(stage, 0)
                    if delay:
                        await asyncio.sleep(delay)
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
                    if first_context and path.endswith("/interaction-context"):
                        first_context = False
                        if stage == "before_prompt":
                            await asyncio.sleep(0.15)
                    yield SimpleNamespace(
                        status=response.status_code, json=AsyncMock(return_value=response.json())
                    )

                def post(self, url, **kwargs):
                    nonlocal reply
                    content = kwargs["json"]["messages"][1]["content"]
                    fact = json.loads(
                        content.split("Completed Mac tool facts: ")[1].splitlines()[0]
                    )[0]
                    accepted = json.loads(content.split("Human question: ")[1].splitlines()[0])
                    prompts.append((fact, accepted))
                    parts = []
                    if "raw" in fact.get(_RAW, {}):
                        parts.append(
                            f"The uncalibrated proximity raw count is {fact[_RAW]['raw']}."
                        )
                    if "direction" in fact.get(_GESTURE, {}):
                        parts.append("The sensor reports a decoded gesture candidate.")
                    if "pressure_pa" in fact.get("bmp280", {}) and stage in (
                        "late_apds",
                        "pressure_slow",
                        "pressure_sensor_readings",
                        "generic_compound",
                        "named_apds", "named_apds_comma", "named_pressure", "named_mixed",
                    ):
                        parts.append("Pressure is 101325 Pa.")
                    if "humidity_centi" in fact.get("sht41", {}) and stage in (
                        "humidity_slow", "named_mixed",
                    ):
                        parts.append("Humidity is 44.2%.")
                    reply = " ".join(parts) if parts else "No current reading is available."
                    model_started.set()
                    return ModelResponse()

            reply = ""
            http = Http()
            await session._load_private_persona(http)
            assert session._live_transcript_enabled and session._mac_context_verified
            assert session._robot_name == cfg.name
            assert set(session._fleet_pet_names) == {
                robot.name for robot in settings.robots
            }

            @asynccontextmanager
            async def client(*, trace_configs):
                assert len(trace_configs) == 1 and trace_configs[0].on_request_redirect
                yield http

            monkeypatch.setattr(module.aiohttp, "ClientSession", client)
            session._socket = MagicMock()
            session._socket.send_json = AsyncMock()

            async def feed(item, sequence, text):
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
                            "transcript": text,
                        },
                    ]
                ]
                await session._receive_model()

            await feed("first", 0, question)
            worker = asyncio.create_task(session._readonly_tool_worker())
            try:
                if stage == "named_peer":
                    assert session._tool_speech_turn is None and session._readonly_queue.empty()
                    await asyncio.sleep(0.3)
                    assert not reads and not signed and not prompts
                    assert session.outgoing.empty() and not session.native_tool_audio_queued
                    return
                if stage == "late_apds":
                    # The original signed read and fact are already retained;
                    # the accepted second clause cannot cause a second acquisition.
                    async with asyncio.timeout(2):
                        while (
                            session.native_readonly_tools_completed != 1
                            or session._readonly_inflight is not None
                        ):
                            await asyncio.sleep(0.002)
                    assert session._tool_answer_started_turn != (
                        session._generation,
                        session._readonly_turn,
                    )
                    await feed("second", 1, _APDS_QUESTION)
                    assert session._tool_question == question + " " + _APDS_QUESTION
                elif stage == "retire":
                    await asyncio.wait_for(head_entered.wait(), 2)
                    await asyncio.wait_for(session.barge(), 2)
                    voice_generation = 8
                    bridge.voice_turn_generation[device] = 8
                    head_release.set()
                    async with asyncio.timeout(3):
                        while rt._voice_turn_generations != {rid: 8}:
                            await asyncio.sleep(0.025)
                    assert not prompts and session.outgoing.empty()
                    await feed("fresh", 1, _APDS_QUESTION)
                await asyncio.wait_for(model_started.wait(), 5)
                async with asyncio.timeout(5):
                    while not (
                        session.native_tool_audio_queued
                        or session.native_tool_speech_errors
                        or session.closed
                    ):
                        await asyncio.sleep(0.02)
                assert len(reads) == (2 if stage == "retire" else 1)
                assert len(signed) == len(prompts) == len(source_clocks) == len(projections) == 1
                path, status, sig, generation = signed[0]
                assert path == f"/v1/robots/{rid}/aux" and status == 200 and len(sig) == 64
                assert generation == ("8" if stage == "retire" else "7")
                assert (
                    not session.closed
                    and not rt.coordinator.jobs
                    and not rt.coordinator.has_motion_authority(rid)
                )
                fact, final_question = prompts[0]
                assert not fact["physical_acceptance_verified"]
                assert final_question == (
                    question + " " + _APDS_QUESTION if stage == "late_apds" else question
                )
                start_mono, start_cont, prox = source_clocks[0]
                now_mono, now_cont, deadlines = projections[0]
                elapsed = max(now_mono - start_mono, now_cont - start_cont)
                if stage in (
                    "pressure_slow", "pressure_sensor_readings", "humidity_slow", "named_pressure",
                    "named_mixed",
                ):
                    assert _RAW not in fact and _GESTURE not in fact
                    assert session.native_tool_audio_queued == 1
                    if stage in ("humidity_slow", "named_mixed"):
                        assert fact["sht41"]["humidity_centi"] == 4420
                    if stage != "humidity_slow":
                        assert fact["bmp280"]["pressure_pa"] == 101325
                    if stage == "named_pressure":
                        assert "sht41" not in fact
                    return

                # A real scheduler may spend more than 100ms beyond the normal
                # grace. Assert the actual source-age boundary, not an invented
                # assumption that every short PDATA sample is still current.
                has_raw = (
                    prox["valid"]
                    and bool(prox["seq"])
                    and "age_ms" in prox
                    and prox["age_ms"] / 1000 + elapsed < 0.350
                )
                has_gesture = (
                    prox["valid"]
                    and bool(prox["gesture_events"])
                    and "g_age_ms" in prox
                    and prox["g_age_ms"] / 1000 + elapsed < 2.0
                )
                if has_raw:
                    assert fact[_RAW] == {
                        "raw": prox["raw"],
                        "boot_id": 123,
                        "seq": prox["seq"],
                        "source_age_ms": prox["age_ms"],
                        "physically_qualified": False,
                    }
                else:
                    assert fact[_RAW] == {"available": False}
                if has_gesture:
                    assert fact[_GESTURE] == {
                        "direction": prox["gesture"],
                        "boot_id": 123,
                        "gesture_events": prox["gesture_events"],
                        "source_age_ms": prox["g_age_ms"],
                        "physically_qualified": False,
                    }
                else:
                    assert fact[_GESTURE] == {"available": False}
                expected = {
                    (max_age, prox[age] / 1000)
                    for present, max_age, age in (
                        (has_raw, 0.350, "age_ms"),
                        (has_gesture, 2.0, "g_age_ms"),
                    )
                    if present
                }
                assert {(d.max_age_s, d.source_age_s) for d in deadlines} == expected
                assert all(
                    (d.started_mono, d.started_cont) == (start_mono, start_cont) for d in deadlines
                )
                if stage == "held_raw" and has_raw or stage == "held_gesture" and has_gesture:
                    assert (
                        any(deadline_checks)
                        and session.outgoing.empty()
                        and not session.native_tool_audio_queued
                    )
                elif not any(deadline_checks):
                    assert session.native_tool_audio_queued == 1
                else:
                    assert session.outgoing.empty() and not session.native_tool_audio_queued
                if stage in ("late_apds", "generic_compound", "named_apds", "named_apds_comma"):
                    assert fact["bmp280"]["pressure_pa"] == 101325
                if stage == "retire":
                    assert prox["seq"] == 201 and prox["raw"] == 71 and prox["gesture"] == 2
                    assert not has_raw and has_gesture and session.native_tool_audio_queued == 1
                if stage == "invalid_raw":
                    assert fact["available"] is False
                print(
                    "APDS original elapsed",
                    stage,
                    elapsed,
                    has_raw,
                    has_gesture,
                    "PCM",
                    session.native_tool_audio_queued,
                )
            finally:
                head_release.set()
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)


@pytest.mark.parametrize(
    "question, requested",
    [
        (_APDS_QUESTION, True),
        ("Hey Nori check your proximity and pressure", True),
        ("Hey Nori, check your proximity and pressure", True),
        ("Hey Mochi check your proximity and pressure", False),
        ("Read your APDS9960", True),
        ("Show your sensor readings", True),
        ("Could you show me all current sensor readings?", True),
        (_PRESSURE + " Show your sensor readings.", True),
        ("Check the pressure and show all sensor readings.", True),
        ("Check the pressure and read all sensor readings.", True),
        ("Recall what I said about proximity. Check pressure.", False),
        (_PRESSURE + " " + _APDS_QUESTION, True),
        (_PRESSURE, False),
        ("What are your pressure sensor readings?", False),
        ("What is the current humidity?", False),
        ("What are your humidity sensor readings?", False),
        ("What is the pressure and how warm is it?", False),
    ],
)
def test_final_apds_request_scope(native, question, requested):
    from desk_robot_voice_intents import aux_apds_requested

    assert aux_apds_requested(
        question, robot_name="Nori", fleet_names=("Nori", "Mochi"),
    ) is requested


def test_independent_apds_sample_deadlines_on_paired_original_clocks(native):
    from desk_robot_omni_readonly import build_grounded_readonly_fact, filter_fresh_facts_for_speech

    def project(raw_age, gesture_age, transit_ms):
        raw = _packet("early")
        raw["proximity"].update(age_ms=raw_age, g_age_ms=gesture_age)
        fact, entries = build_grounded_readonly_fact(
            "aux-status",
            validate_aux(raw, "robot-01"),
            _PRESSURE,
            64.0,
            100.0,
        )
        facts, deadlines = filter_fresh_facts_for_speech(
            [fact],
            {id(value): (value, spec) for value, spec in entries},
            now_mono=64.01,
            now_cont=100 + transit_ms / 1000,
            question=_PRESSURE + " " + _APDS_QUESTION,
            robot_name="Nori", fleet_names=("Nori", "Mochi"),
        )
        return facts[0], deadlines

    # Suspend-inclusive time controls both fields, but their acquisition and
    # expiry do not overwrite each other merely because they share a packet.
    for raw_age, gesture_age, transit, raw_current, gesture_current in (
        (5, 50, 344, True, True),
        (5, 50, 345, False, True),
        (5, 1950, 49, True, True),
        (5, 1950, 50, True, False),
        (5, 50, 1949, False, True),
        (5, 50, 1950, False, False),
    ):
        fact, deadlines = project(raw_age, gesture_age, transit)
        assert ("raw" in fact[_RAW]) is raw_current
        assert ("direction" in fact[_GESTURE]) is gesture_current
        assert {spec.max_age_s for spec in deadlines} == {
            age for current, age in ((raw_current, 0.350), (gesture_current, 2.0)) if current
        }


@pytest.mark.parametrize("patch", [
    {"saturated": True}, {"raw": 255}, {"valid": False}, {"boot_id": 124},
])
def test_apds_does_not_upgrade_invalid_current_source(native, patch):
    module, _ = native
    raw = _packet("early")
    raw["proximity"].update(patch)
    fact = module.native_grounded_fact("aux-status", raw)
    assert _RAW not in fact and _GESTURE not in fact
    assert fact["available"] is False
