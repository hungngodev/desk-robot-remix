"""Ordinary P3 prompt keeps one admitted cached AUX row across both expiry edges."""

import asyncio
import json
import time

import httpx
import pytest
from desk_robot import multimodal
from desk_robot.api import create_app
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedScene, SimulationVision
from desk_robot.speech_adapters import KokoroHeadSpeaker, OllamaChat
from desk_robot.transport import HttpHead
from test_aux_telemetry import sample
from test_pet import PassiveBudgetSimulatedSpeaker
from test_phase7_virtual_sessions import _make_settings, _open_app

RID = "robot-01"
API = f"/v1/pet/{RID}"


def _hardware_fixture(tmp_path, tokens, *, fuel, live_vision):
    cfg = _make_settings(tmp_path)
    cfg.mode = "hardware"
    cfg.virtual_interactive = False
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = False
    cfg.voice_vision_tools_enabled = live_vision
    cfg.room_station_enabled = False
    packet = sample(RID)
    packet["force"].update(boot_id=81, valid=False)
    packet["proximity"].update(boot_id=81, valid=False, gesture=0)
    packet["climate"].update(rh_centi=4555, seq=17, age_ms=50, valid=True)
    packet["power"].update(fuel_age_ms=50)
    if not fuel:
        packet["power"].update(
            fuel_valid=False,
            cell_mv=0,
            soc_centi=0,
            fuel_seq=0,
            monitor_valid=False,
        )
    read_times = []

    def head_service(request):
        if request.url.path == "/api/aux":
            assert request.method == "GET"
            assert (
                request.headers.get("Authorization")
                == "Bearer " + tokens["DESK_ROBOT_HEAD_01_TOKEN"]
            )
            read_times.append(time.monotonic())
            return httpx.Response(200, json=packet)
        if request.url.path == "/api/status":
            return httpx.Response(
                200,
                json={
                    "robot_id": RID,
                    "protocol": 2,
                    "armed": False,
                    "safety": {"required": True, "ready": True, "fault": "none"},
                },
            )
        if request.url.path == "/api/command":
            # The inert transport must never authorize a move, only teardown HALT.
            assert json.loads(request.content)["command"] == "halt"
            return httpx.Response(200, json={"ok": True, "robot_id": RID, "reply": "OK halt"})
        return httpx.Response(503, json={"error": "fixture only offers read-only AUX/status"})

    return cfg, packet, head_service, read_times


def _inspect_response(call_id, target):
    return httpx.Response(
        200,
        json={
            "message": {
                "content": "",
                "tool_calls": [
                    {
                        "id": call_id,
                        "function": {"name": "inspect", "arguments": {"target": target}},
                    },
                ],
            }
        },
    )


def _answer(action, text=""):
    return httpx.Response(
        200,
        json={
            "message": {
                "content": json.dumps(
                    {
                        "action": action,
                        "text": text,
                    }
                )
            }
        },
    )


@pytest.mark.parametrize("fuel", [True, False], ids=["mixed", "climate-only"])
async def test_same_admitted_aux_hub_row_reprojects_at_each_real_proactive_round(
    tmp_path, tokens, monkeypatch, fuel
):
    cfg, _, head_service, _ = _hardware_fixture(tmp_path, tokens, fuel=fuel, live_vision=True)
    cfg.vision_model = "fixture-local-vision"  # configured inert fixture, no real camera/VLM
    monkeypatch.setenv(cfg.speech_bridge_token_env, "s" * 40)
    cached = []
    cues = []
    voice_polls = []
    elapsed = 0.0
    project = multimodal.project_current_aux_quantities

    def project_at_round(receipt, *, now, now_continuous, omit):
        # Advance only the cached sample's clocks. Leave voice, HTTP and asyncio live.
        if cached:
            (rec,) = cached
            assert receipt["received_at"] == rec["received_at"]
            assert receipt["received_continuous_at"] == rec["received_continuous_at"]
            now = rec["received_at"] + elapsed
            now_continuous = rec["received_continuous_at"] + elapsed
        return project(receipt, now=now, now_continuous=now_continuous, omit=omit)

    monkeypatch.setattr(multimodal, "project_current_aux_quantities", project_at_round)

    def voice_service(request):
        assert request.headers.get("Authorization") == "Bearer " + "s" * 40
        if request.url.path == "/interrupt":
            assert json.loads(request.content)["device_id"] == cfg.robots[0].device_id
            return httpx.Response(
                200,
                json={
                    "device_id": cfg.robots[0].device_id,
                    "interrupted": True,
                    "head_flush_requested": True,
                    "head_flush_acknowledged": True,
                    "head_queue_drained": True,
                    "queued_pcm_samples": 0,
                    "flush_generation": 1,
                },
            )
        assert request.url.path == "/events"
        voice_polls.append(request.url.path)
        return httpx.Response(
            200,
            headers={"X-Desk-Robot-Bridge-Session": "synthetic-climate-test"},
            json={
                "cursor": 1,
                "events": [],
                "reset": False,
                "lost": False,
                "active_human_robots": [],
                "voice_turn_generations": {RID: 0},
            },
        )

    async def model(request):
        nonlocal elapsed
        assert request.url.path == "/api/chat"
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        rows = ctx.get("tool_results", [])
        if ctx["role"] == "human":
            if not rows:
                return _inspect_response("cache-aux", "aux_status")
            (row,) = rows
            assert row["ok"]
            cached.append(row["data"])
            return _answer("silence")
        assert ctx["role"] == "observation" and "whistle" in ctx["text"]
        (rec,) = cached
        age = rec["climate_age_s"] + elapsed
        native = (
            (
                await user.get(
                    API + "/interaction-context",
                    headers={
                        "Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"],
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        assert native["robot_id"] == RID and not native["raw_media_included"]
        assert not native["motor_authorized"]
        current_rows = [
            row
            for row in native["current_interaction_timeline"]
            if row.get("channel") == "tool" and row.get("kind") == "sensor_telemetry"
        ]
        assert len(current_rows) == (1 if age < 1.0 else 0)
        for row in current_rows:
            assert row["source_at"] == rec["received_at"]
        cues.append((age, ctx.get("interaction_cues", ""), native["model_context"]))
        if len(cues) < 3:
            assert len(rows) == len(cues) - 1 and all(row["ok"] for row in rows)
            elapsed += 0.55
            return _inspect_response(f"later-status-{len(cues)}", "status")
        assert len(rows) == 2 and all(row["ok"] for row in rows)
        return _answer("silence")

    async with (
        httpx.AsyncClient(
            transport=httpx.MockTransport(head_service), trust_env=False
        ) as head_client,
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as model_client,
        httpx.AsyncClient(
            transport=httpx.MockTransport(voice_service), trust_env=False
        ) as voice_client,
    ):
        speaker = KokoroHeadSpeaker(cfg, voice_client, require_head_drain_receipt=True)
        head = HttpHead(cfg.robots[0], head_client, require_body_protocol=True)
        rt = await Runtime.create(
            cfg,
            heads={RID: head},
            chat=OllamaChat(cfg, model_client),
            speaker=speaker,
            scene=SimulatedScene(),
            vision=SimulationVision(),
        )
        await rt.client.aclose()
        rt.client = voice_client
        app = create_app(cfg, runtime=rt)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False
            ) as user,
        ):
            op = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
            async with asyncio.timeout(4):
                while not rt.pet.voice_monitor_ready:
                    await asyncio.sleep(0.01)
            start = await user.post(API + "/start", headers=op)
            assert start.status_code == 200, start.text
            async with asyncio.timeout(4):
                while not (
                    rt.pet.voice_monitor_ready
                    and rt.pet.states[RID].last_safety_ready is True
                    and rt.pet.states[RID].last_safety_fault == "none"
                ):
                    await asyncio.sleep(0.01)
            assert voice_polls
            (
                await user.post(
                    API + "/turn",
                    headers=op,
                    json={
                        "event_id": "cache-actual-aux",
                        "text": "Inspect the ambient readings, without speaking.",
                    },
                )
            ).raise_for_status()
            (rec,) = cached
            saved = tuple(rt.multimodal.hub.tool_history[RID])
            (source_row,) = [r for r in saved if r[0] == "sensor_telemetry"]
            assert source_row[2] == rec["received_at"]
            cue = (
                (
                    await user.post(
                        API + "/sound-event",
                        headers=op,
                        json={"kind": "whistle", "description": "The operator reports a whistle."},
                    )
                )
                .raise_for_status()
                .json()
            )
            assert cue["admitted"], rt.pet.states[RID].last_initiative_suppression
            owner = rt.pet._speech_tasks[RID]
            await asyncio.wait_for(asyncio.gather(owner, return_exceptions=True), 4)
            assert len(cached) == 1 and len(cues) == 3
            early, mid, late = cues
            assert early[0] < 0.5 and 0.5 <= mid[0] < 1.0 <= late[0]
            for i in (1, 2):
                assert ("7500" in early[i]) is fuel and "4555" in early[i]
                assert "7500" not in mid[i] and "4555" in mid[i]
                assert "7500" not in late[i] and "4555" not in late[i]
            assert source_row in rt.multimodal.hub.tool_history[RID]
            assert not rt.coordinator.has_motion_authority(
                RID
            ) and not speaker.last_playback_confirmed_for(RID)


@pytest.mark.parametrize(
    "delay,expected", [(0.03, True), (1.06, False)], ids=["current", "expired"]
)
async def test_actual_climate_only_aux_needs_its_own_original_age(
    tmp_path, tokens, delay, expected
):
    cfg, packet, head_service, read_times = _hardware_fixture(
        tmp_path,
        tokens,
        fuel=False,
        live_vision=False,
    )
    cfg.robots[0].device_id = ""
    assert not cfg.robots[0].motion_enabled
    receipts, ages = [], []

    spoken = "Humidity is 45.55 percent."

    async def model(request):
        assert request.url.path == "/api/chat"
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if not ctx.get("tool_results"):
            return _inspect_response("climate", "aux_status")
        (row,) = ctx["tool_results"]
        assert row["ok"]
        rec = row["data"]
        receipts.append(rec)
        assert rec["source"] == "authenticated_wroom_read_only_aux_status"
        assert rec["data"] == {"sht41": {"temp_centi": 2150, "rh_centi": 4555}}, rec
        assert "fuel_age_s" not in rec and rec["verified_motion"] is False
        await asyncio.sleep(delay)
        spent = packet["climate"]["age_ms"] / 1000 + time.monotonic() - read_times[0]
        ages.append(spent)
        assert (spent < 1.0) is expected
        return _answer("speak", spoken)

    async with (
        httpx.AsyncClient(
            transport=httpx.MockTransport(head_service), trust_env=False
        ) as head_transport,
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as model_transport,
    ):
        speaker = PassiveBudgetSimulatedSpeaker()
        head = HttpHead(cfg.robots[0], head_transport, require_body_protocol=True)
        rt = await Runtime.create(
            cfg,
            heads={RID: head},
            chat=OllamaChat(cfg, model_transport),
            speaker=speaker,
            scene=SimulatedScene(),
            vision=SimulationVision(),
        )
        async with _open_app(create_app(cfg, runtime=rt)) as (_, user):
            reply = await user.post(
                API + "/turn",
                headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
                json={
                    "event_id": "climate-only-original-source",
                    "text": "What is the current measured relative humidity?",
                },
            )
            response = reply.raise_for_status().json()
            assert len(receipts) == len(read_times) == len(ages) == 1
            assert response[
                "motor_authorized"
            ] is False and not rt.coordinator.has_motion_authority(RID)
            observed = (
                response["action"] == "speak"
                and response["text"] == spoken
                and speaker.spoken == [(RID, spoken)]
            )
            assert observed is expected
