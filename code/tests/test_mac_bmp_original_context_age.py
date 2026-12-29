"""Actual normal Mac typed Inspect AUX producer: original BMP sample clock.
Synthetic firmware-format HttpHead and inert Ollama HTTP, no real device/audio.
"""

import asyncio
import json
import time

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedScene, SimulationVision
from desk_robot.speech_adapters import OllamaChat
from desk_robot.transport import HttpHead
from test_aux_context_freshness import _bmp, _climate
from test_aux_telemetry import sample
from test_pet import PassiveBudgetSimulatedSpeaker
from test_phase7_virtual_sessions import _make_settings, _open_app

RID = "robot-01"
API = f"/v1/pet/{RID}"


@pytest.mark.parametrize("mixed", [False, True], ids=["bmp-only", "mixed"])
async def test_actual_mac_inspect_bmp_expires_in_model_and_cached_native_context(
    tmp_path, tokens, mixed
):
    cfg = _make_settings(tmp_path)
    cfg.mode = "hardware"
    cfg.virtual_interactive = False
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = False
    cfg.voice_vision_tools_enabled = True
    cfg.room_station_enabled = False
    cfg.robots[0].device_id = ""
    packet = sample(RID)
    packet["force"].update(boot_id=81, valid=False)
    packet["proximity"].update(boot_id=81, valid=False, gesture=0)
    packet["climate"] = _climate(seq=17, age_ms=100)
    packet["climate"]["valid"] = mixed
    packet["bmp280"] = _bmp(seq=18, age_ms=100)
    packet["power"].update(fuel_age_ms=100)
    if not mixed:
        packet["power"].update(
            fuel_valid=False, cell_mv=0, soc_centi=0, fuel_seq=0, monitor_valid=False
        )
    reads = []
    accepted = []
    final = []
    live = []

    def head_service(request):
        if request.url.path == "/api/aux":
            assert (
                request.method == "GET"
                and request.headers.get("Authorization")
                == "Bearer " + tokens["DESK_ROBOT_HEAD_01_TOKEN"]
            )
            reads.append(time.monotonic())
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
            assert json.loads(request.content)["command"] == "halt"
            return httpx.Response(200, json={"ok": True, "robot_id": RID, "reply": "OK halt"})
        return httpx.Response(503, json={"error": "no real camera in this fixture"})

    def call(cid, target):
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": cid,
                            "function": {"name": "inspect", "arguments": {"target": target}},
                        }
                    ],
                }
            },
        )

    async def view():
        body = (
            (
                await user.get(
                    API + "/interaction-context",
                    headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]},
                )
            )
            .raise_for_status()
            .json()
        )
        assert not body["raw_media_included"] and not body["motor_authorized"]
        rows = [
            row
            for row in body["current_interaction_timeline"]
            if row.get("kind") == "sensor_telemetry"
        ]
        return rows, body["model_context"], 0.1 + time.monotonic() - reads[0]

    async def provider(request):
        assert request.url.path == "/api/chat"
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        rows = ctx.get("tool_results", [])
        if not rows:
            return call("original-aux", "aux_status")
        if len(rows) == 1:
            (row,) = rows
            assert row["ok"]
            rec = row["data"]
            accepted.append(rec)
            assert rec["source"] == "authenticated_wroom_read_only_aux_status"
            assert rec["data"]["bmp280"]["pressure_pa"] == 101325
            assert ("sht41" in rec["data"]) is mixed and ("fuel_gauge" in rec["data"]) is mixed
            live.append(await view())
            await asyncio.sleep(0.55)
            live.append(await view())
            await asyncio.sleep(0.55)
            live.append(await view())
            await asyncio.sleep(1.0)
            live.append(await view())
            return call("independent-status", "status")
        assert [row["call_id"] for row in rows] == ["original-aux", "independent-status"]
        assert rows[1]["ok"]
        final.append(rows[0]["data"])
        return httpx.Response(200, json={"message": {"content": json.dumps({"action": "silence"})}})

    async with (
        httpx.AsyncClient(
            transport=httpx.MockTransport(head_service), trust_env=False
        ) as head_transport,
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as model,
    ):
        head = HttpHead(cfg.robots[0], head_transport, require_body_protocol=True)
        speaker = PassiveBudgetSimulatedSpeaker()
        rt = await Runtime.create(
            cfg,
            heads={RID: head},
            chat=OllamaChat(cfg, model),
            speaker=speaker,
            scene=SimulatedScene(),
            vision=SimulationVision(),
        )
        async with _open_app(create_app(cfg, runtime=rt)) as (_, user):
            response = (
                (
                    await user.post(
                        API + "/turn",
                        headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
                        json={
                            "event_id": "mac-original-bmp",
                            "text": "Inspect current environmental sensors without speaking.",
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
            assert len(reads) == len(accepted) == len(final) == 1 and len(live) == 4
            (rec,) = accepted
            (projected,) = final
            assert response["tool_results"][0]["data"] == rec and not response["motor_authorized"]
            assert not speaker.spoken and not rt.coordinator.has_motion_authority(RID)
            early, fuel_expired, climate_expired, expired = live
            assert (
                early[2] < 0.5
                and 0.5 <= fuel_expired[2] < 1
                and 1 <= climate_expired[2] < 2 <= expired[2]
            )
            assert len(early[0]) == len(fuel_expired[0]) == len(climate_expired[0]) == 1
            assert all(row[0][0]["source_at"] == early[0][0]["source_at"] for row in live[:3])
            if mixed:
                assert "7500" in early[0][0]["content"] and "4420" in early[0][0]["content"]
                assert (
                    "7500" not in fuel_expired[0][0]["content"]
                    and "4420" in fuel_expired[0][0]["content"]
                )
                assert (
                    "7500" not in climate_expired[0][0]["content"]
                    and "4420" not in climate_expired[0][0]["content"]
                )
            assert "101325" in climate_expired[0][0]["content"] and "101325" in climate_expired[1]
            assert (
                all("101325" not in row["content"] for row in expired[0])
                and "101325" not in expired[1]
            )
            assert "bmp280" not in projected.get("data", {})
            assert early[0][0]["source_at"] == rec["received_at"]
