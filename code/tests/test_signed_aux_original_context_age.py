"""Actual signed native read-only AUX producer, original BMP280 cache age.

No real native audio/device/provider. The production signed plugin invokes
actual Mac ingress and HttpHead validates a synthetic firmware-format response.
"""

import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, Settings
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedScene, SimulationVision
from desk_robot.speech_adapters import KokoroHeadSpeaker
from desk_robot.transport import HttpHead
from test_aux_context_freshness import _bmp, _climate
from test_aux_telemetry import sample
from test_tool_receipt_bridge_signature import _load_tools


@pytest.mark.parametrize("sources", ["bmp-only", "sht-only", "mixed"])
async def test_signed_aux_original_bmp_cache_cutoff_and_new_source(tmp_path, monkeypatch, sources):
    has_pressure = sources != "sht-only"
    has_climate = sources != "bmp-only"
    plugin, bridge = _load_tools(monkeypatch)
    for key, val in [
        ("DESK_ROBOT_API_TOKEN", "o"),
        ("DESK_ROBOT_TOOL_TOKEN", "t"),
        ("DESK_ROBOT_SPEECH_TOKEN", "s"),
        ("DESK_ROBOT_HEAD_01_TOKEN", "h"),
    ]:
        monkeypatch.setenv(key, val * 40)
    monkeypatch.setenv("DESK_ROBOT_COORDINATOR_URL", "http://127.0.0.1:8765")
    rid, device = "robot-01", "mac-01"
    raw = sample(rid)
    raw["force"].update(boot_id=123, valid=False)
    raw["proximity"].update(boot_id=123, valid=False, gesture=0)
    raw["climate"] = _climate(seq=123, age_ms=100)
    raw["climate"]["valid"] = has_climate
    raw["bmp280"] = _bmp(seq=124, age_ms=100)
    raw["bmp280"]["valid"] = has_pressure
    if not has_pressure:
        raw["bmp280"].update(pressure_pa=0, temp_centi=0)
    robot = RobotConfig(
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
        robots=[robot],
        pet_quiet_hours=None,
    )
    reads = []
    signed = []
    polls = []

    async def head_http(request):
        assert request.headers.get("Authorization") == "Bearer " + "h" * 40
        if request.url.path == "/api/aux":
            assert request.method == "GET"
            reads.append(time.monotonic())
            await asyncio.sleep(0.03)
            return httpx.Response(200, json=raw)
        if request.url.path == "/api/status":
            return httpx.Response(
                200,
                json={
                    "robot_id": rid,
                    "protocol": 2,
                    "armed": False,
                    "safety": {"required": True, "ready": True, "fault": "none"},
                },
            )
        if request.url.path == "/api/command":
            assert json.loads(request.content)["command"] == "halt"
            return httpx.Response(200, json={"ok": True, "robot_id": rid, "reply": "OK halt"})
        return httpx.Response(503, json={"error": "inert test, no real camera"})

    async def bridge_http(request):
        assert request.headers.get("Authorization") == "Bearer " + "s" * 40
        if request.url.path == "/events":
            polls.append(request.url.path)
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
                    "voice_turn_generations": {rid: 7},
                },
            )
        if request.url.path == "/interrupt":
            assert json.loads(request.content)["device_id"] == device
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
        pytest.fail(f"unexpected hardware/voice transport {request.url.path}")

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(head_http), trust_env=False) as head_client,
        httpx.AsyncClient(
            transport=httpx.MockTransport(bridge_http), trust_env=False
        ) as voice_client,
    ):
        head = HttpHead(robot, head_client, require_body_protocol=True)
        speaker = KokoroHeadSpeaker(
            settings, voice_client, require_head_drain_receipt=True, heads={rid: head}
        )
        rt = await Runtime.create(
            settings,
            heads={rid: head},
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
                polls and rt.voice_events.monitor_ready and rt._voice_turn_generations == {rid: 7}
            )

            class ActualHttpx:
                def __getattr__(self, key):
                    return getattr(httpx, key)

                def AsyncClient(self, **kwargs):
                    async def on_response(response):
                        r = response.request
                        signed.append(
                            (
                                r.url.path,
                                response.status_code,
                                r.headers.get("X-Desk-Robot-Tool-Receipt-Signature"),
                                r.headers.get("X-Desk-Robot-Tool-Receipt-Generation"),
                            )
                        )

                    return httpx.AsyncClient(
                        transport=httpx.ASGITransport(app),
                        event_hooks={"response": [on_response]},
                        **kwargs,
                    )

            monkeypatch.setattr(plugin, "httpx", ActualHttpx())
            conn = SimpleNamespace(device_id=device)
            bridge.connections[device] = conn
            receipt = await plugin.call(conn, "aux-status")
            assert receipt["robot_id"] == rid and receipt["bmp280"]["valid"] is has_pressure
            assert receipt["bmp280"]["pressure_pa"] == (101325 if has_pressure else 0)
            assert receipt["bmp280"]["seq"] == 124
            assert len(reads) == len(signed) == 1

            async def context(omit=None):
                headers = {"Authorization": "Bearer " + "t" * 40}
                if omit:
                    headers["X-Desk-Robot-Omit-Ambient"] = omit
                body = (
                    (await mac.get(f"/v1/pet/{rid}/interaction-context", headers=headers))
                    .raise_for_status()
                    .json()
                )
                rows = [
                    r
                    for r in body["current_interaction_timeline"]
                    if r.get("kind") == "sensor_telemetry"
                ]
                assert not body["raw_media_included"] and not body["motor_authorized"]
                return rows, body["model_context"], 0.1 + time.monotonic() - reads[0]

            early = await context()
            assert len(early[0]) == 1 and early[2] < 1.0
            assert ('"pressure_pa":101325' in early[1]) is has_pressure
            assert ('"rh_centi":4420' in early[1]) is has_climate
            assert abs(early[0][0]["age_ms"] - early[2] * 1000) < 30
            assert early[0][0]["source_at"] >= reads[0] + 0.03
            if has_climate:
                # Request-specific omission never changes the full original timeline.
                omit = await context("sht41")
                assert '"rh_centi":4420' not in omit[1]
                assert '"rh_centi":4420' in omit[0][0]["content"]
                assert ('"pressure_pa":101325' in omit[1]) is has_pressure
                assert omit[0][0]["source_at"] == early[0][0]["source_at"]
            await asyncio.sleep(max(0, 1.10 - (time.monotonic() - reads[0])))
            mid = await context()
            assert 1.0 <= mid[2] < 2.0
            assert '"rh_centi":4420' not in mid[1]
            if has_pressure:
                assert len(mid[0]) == 1 and '"pressure_pa":101325' in mid[1]
                assert mid[0][0]["source_at"] == early[0][0]["source_at"]
                assert abs(mid[0][0]["age_ms"] - mid[2] * 1000) < 30
                omit = await context("bmp280")
                assert '"pressure_pa":101325' not in omit[1]
                assert '"pressure_pa":101325' in omit[0][0]["content"]
            else:
                assert not mid[0]
            await asyncio.sleep(max(0, 2.03 - (time.monotonic() - reads[0])))
            expired = await context()
            assert expired[2] > 2.0 and len(reads) == len(signed) == 1
            assert (
                not expired[0]
                and '"pressure_pa":101325' not in expired[1]
                and '"rh_centi":4420' not in expired[1]
            )
            # Genuine newly signed acquisition is independently eligible; no
            # replayed old source or contextual getter pretends to refresh it.
            raw["bmp280"].update(seq=125, pressure_pa=100500 if has_pressure else 0, age_ms=100)
            raw["climate"].update(seq=124, rh_centi=4510, age_ms=100)
            next_receipt = await plugin.call(conn, "aux-status")
            assert next_receipt["bmp280"]["pressure_pa"] == (100500 if has_pressure else 0)
            replacement = await context()
            assert len(reads) == len(signed) == 2 and len(replacement[0]) == 1
            assert ('"pressure_pa":100500' in replacement[1]) is has_pressure
            assert ('"rh_centi":4510' in replacement[1]) is has_climate
            assert (
                '"pressure_pa":101325' not in replacement[1]
                and '"rh_centi":4420' not in replacement[1]
            )
            assert replacement[0][0]["source_at"] > early[0][0]["source_at"]
            # A second new signed acquisition replaces still-fresh B. Existing
            # P3 admitted-source callback must never read C under B's identity.
            hub = rt.multimodal.hub
            b_row = replacement[0][0]
            original_b = hub.aux_cue(rid, b_row["source_at"], b_row["content"])
            assert original_b is not None and original_b() == b_row["content"]
            raw["bmp280"].update(seq=126, pressure_pa=100800 if has_pressure else 0)
            raw["climate"].update(seq=125, rh_centi=4600)
            await plugin.call(conn, "aux-status")
            latest = await context()
            assert len(reads) == len(signed) == 3 and len(latest[0]) == 1
            assert latest[0][0]["source_at"] > b_row["source_at"]
            assert ('"pressure_pa":100800' in latest[1]) is has_pressure
            assert ('"rh_centi":4600' in latest[1]) is has_climate
            assert original_b() is None
            assert (
                hub.aux_context_projection(
                    rid,
                    b_row["source_at"],
                    time.monotonic(),
                    omit={"sht41"},
                )
                is None
            )
            assert all(
                path == f"/v1/robots/{rid}/aux" and status == 200 and len(sig) == 64 and gen == "7"
                for path, status, sig, gen in signed
            )
            assert not rt.coordinator.has_motion_authority(rid)
