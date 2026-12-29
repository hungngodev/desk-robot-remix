"""Actual signed native reminder Q10: current device/turn is not speaker identification.

Genuine bridge VAD events and HMAC producer, local ASGI/model parser/SQLite,
with inert head/transport only. No hardware or actual speaker identity claim.
"""

import asyncio
import json

import httpx
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, Settings
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedScene, SimulationVision
from desk_robot.speech_adapters import KokoroHeadSpeaker, OllamaChat
from desk_robot.transport import HttpHead
from test_server_bridge import bridge as bridge
from test_server_bridge import conn as bridge_conn

RID, DEV = "robot-01", "mac-01"
API = f"/v1/pet/{RID}"
TRIGGER = "blue cloth"
INITIAL = "Pack the blue cloth."
CORRECTED = "Pack the blue cloth with the blue bag."
LATER = "Pack the blue cloth with the green bag."
MAC = "Pack the blue cloth with the yellow bag."
ORIGINAL_WORDS = "Remind me when you see the blue cloth to pack it; actually include the blue bag."
LATER_UPDATE = "Change that blue cloth reminder to include the green bag instead."
LATER_CANCEL = "Cancel the blue cloth reminder."
MAC_UPDATE = "Confirm on the Mac: update the blue cloth reminder to include the yellow bag."


async def until(predicate, timeout=4):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


def tool(call_id, **arguments):
    return httpx.Response(
        200,
        json={
            "message": {
                "content": "",
                "tool_calls": [
                    {
                        "id": call_id,
                        "function": {"name": "remind", "arguments": arguments},
                    }
                ],
            }
        },
    )


def silence():
    return httpx.Response(200, json={"message": {"content": json.dumps({"action": "silence"})}})


@pytest.mark.parametrize(
    "case",
    ["later-update-omitted", "later-cancel-false", "later-explicit-true", "operator-confirmed"],
)
async def test_actual_signed_reminder_unverified_later_mutation(
    tmp_path, monkeypatch, bridge, case
):
    for env, letter in [
        ("DESK_ROBOT_API_TOKEN", "o"),
        ("DESK_ROBOT_TOOL_TOKEN", "t"),
        ("DESK_ROBOT_SPEECH_TOKEN", "s"),
        ("DESK_ROBOT_HEAD_01_TOKEN", "h"),
    ]:
        monkeypatch.setenv(env, letter * 40)
    hw = bridge_conn(DEV)
    hw.client_listen_mode = "auto"
    hw.client_is_speaking = False
    hw.session_id = "synthetic-current-transport"
    hw.clear_queues = lambda: None
    hw.clearSpeakStatus = lambda: setattr(hw, "client_is_speaking", False)
    stops, commands, polls, signed, model_calls = [], [], [], [], []

    class Socket:
        async def send(self, payload):
            stops.append(json.loads(payload))

    hw.websocket = Socket()
    bridge.register(hw)
    robot = RobotConfig(
        id=RID,
        name="Pip",
        device_id=DEV,
        head_url="http://127.0.0.1:8080",
        token_env="DESK_ROBOT_HEAD_01_TOKEN",
        motion_enabled=False,
    )
    settings = Settings(
        mode="hardware",
        pet_autostart_enabled=False,
        camera_enabled=False,
        mic_enabled=True,
        voice_vision_tools_enabled=False,
        voice_memory_tools_enabled=True,
        voice_transcript_memory_enabled=False,
        vision_model="inert-local-fixture",
        memory_dir=tmp_path / "memory",
        trials_file=tmp_path / "trials.csv",
        robots=[robot],
        pet_quiet_hours=None,
    )
    created_id = None

    async def planner(req):
        nonlocal created_id
        assert req.url.path == "/api/chat"
        ctx = json.loads(json.loads(req.content)["messages"][-1]["content"])
        assert ctx["role"] == "human"
        words = ctx["text"]
        rows = ctx.get("tool_results", [])
        model_calls.append((words, len(rows)))
        if words == ORIGINAL_WORDS:
            if not rows:
                # Clear ordinary creation is permitted even without verified speaker.
                return tool(
                    "create-unknown",
                    op="create",
                    trigger_kind="observation",
                    trigger_query=TRIGGER,
                    message=INITIAL,
                    identity_uncertain=True,
                )
            if len(rows) == 1:
                (row,) = rows
                assert row["call_id"] == "create-unknown" and row["ok"] and row["data"]["created"]
                created_id = row["data"]["intent_id"]
                return tool(
                    "correct-same-event", op="update", intent_id=created_id, message=CORRECTED
                )
            assert [row["call_id"] for row in rows] == ["create-unknown", "correct-same-event"]
            assert rows[1]["data"]["updated"]
            return silence()
        if not rows:
            (item,) = [r for r in ctx["standing_intents"] if r["trigger_query"] == TRIGGER]
            assert item["id"] == created_id and item["message"] == CORRECTED
            if words == MAC_UPDATE:
                assert case == "operator-confirmed"
                return tool("confirmed-update", op="update", intent_id=item["id"], message=MAC)
            if words == LATER_CANCEL:
                assert case == "later-cancel-false"
                return tool(
                    "unverified-later-cancel",
                    op="cancel",
                    intent_id=item["id"],
                    identity_uncertain=False,
                )
            assert words == LATER_UPDATE and case in {"later-update-omitted", "later-explicit-true"}
            extras = {"identity_uncertain": True} if case == "later-explicit-true" else {}
            return tool(
                "unverified-later-edit", op="update", intent_id=item["id"], message=LATER, **extras
            )
        assert len(rows) == 1
        return silence()

    async def head_http(req):
        assert req.headers.get("Authorization") == "Bearer " + "h" * 40
        if req.url.path == "/api/status":
            return httpx.Response(
                200,
                json={
                    "robot_id": RID,
                    "protocol": 2,
                    "armed": False,
                    "safety": {"required": True, "ready": True, "fault": "none"},
                },
            )
        if req.url.path == "/api/command":
            command = json.loads(req.content)["command"]
            commands.append(command)
            assert command == "halt"
            return httpx.Response(200, json={"ok": True, "robot_id": RID, "reply": "OK halt"})
        return httpx.Response(503, json={"error": "No actual head device in this fixture"})

    try:
        async with (
            TestServer(bridge.create_app(), host="127.0.0.1") as server,
            httpx.AsyncClient(trust_env=False) as actual_http,
        ):
            settings.speech_bridge_url = str(server.make_url("/")).rstrip("/")

            async def voice_http(req):
                assert req.headers.get("Authorization") == "Bearer " + "s" * 40
                if req.url.path == "/events":
                    result = await actual_http.get(
                        str(server.make_url(req.url.raw_path.decode())), headers=req.headers
                    )
                    polls.append((result.headers.get("X-Desk-Robot-Bridge-Session"), result.json()))
                    return result
                payload = json.loads(req.content)
                if req.url.path == "/interrupt":
                    assert payload["device_id"] == DEV
                    return httpx.Response(
                        200,
                        json={
                            "device_id": DEV,
                            "interrupted": True,
                            "head_flush_requested": True,
                            "head_flush_acknowledged": True,
                            "head_queue_drained": True,
                            "queued_pcm_samples": 0,
                            "flush_generation": 1,
                        },
                    )
                if req.url.path == "/session":
                    return httpx.Response(
                        200,
                        json={
                            "device_ids": sorted(payload["device_ids"]),
                            "enabled": payload["enabled"],
                            "expires_in_seconds": 50 if payload["enabled"] else 0,
                            "passive": payload.get("passive", False),
                            "lease_id": payload["lease_id"],
                        },
                    )
                pytest.fail(f"Unexpected speech transport {req.url}")

            async with (
                httpx.AsyncClient(
                    transport=httpx.MockTransport(head_http), trust_env=False
                ) as body,
                httpx.AsyncClient(transport=httpx.MockTransport(planner), trust_env=False) as model,
                httpx.AsyncClient(
                    transport=httpx.MockTransport(voice_http), trust_env=False
                ) as audio,
            ):
                head = HttpHead(robot, body, require_body_protocol=True)
                speaker = KokoroHeadSpeaker(
                    settings, audio, require_head_drain_receipt=True, heads={RID: head}
                )
                rt = await Runtime.create(
                    settings,
                    heads={RID: head},
                    chat=OllamaChat(settings, model),
                    speaker=speaker,
                    scene=SimulatedScene(),
                    vision=SimulationVision(),
                )
                await rt.client.aclose()
                rt.client = audio
                app = create_app(settings, runtime=rt)
                async with (
                    app.router.lifespan_context(app),
                    httpx.AsyncClient(
                        transport=httpx.ASGITransport(app),
                        base_url="http://127.0.0.1",
                        headers={"Authorization": "Bearer " + "o" * 40},
                        trust_env=False,
                    ) as mac,
                ):
                    listener = rt.voice_events
                    await until(
                        lambda: (
                            listener is not None and listener.monitor_ready and listener.cursor == 0
                        )
                    )
                    independent = (
                        (
                            await mac.post(
                                API + "/reminders",
                                json={
                                    "trigger_kind": "observation",
                                    "trigger_query": "yellow mug",
                                    "message": "Independent manual reminder",
                                    "source_event_id": "independent-manual-origin",
                                },
                            )
                        )
                        .raise_for_status()
                        .json()
                    )

                    async def rows():
                        return {
                            row["id"]: row
                            for row in (await mac.get(API + "/reminders"))
                            .raise_for_status()
                            .json()["reminders"]
                        }

                    async def relay(req):
                        raw = await req.read()
                        headers = dict(req.headers)
                        payload = json.loads(raw)
                        assert listener._bridge_session_id == bridge.BRIDGE_SESSION_ID
                        assert headers["Authorization"] == "Bearer " + "t" * 40
                        result = await mac.post(req.path_qs, content=raw, headers=headers)
                        signed.append((payload, dict(headers), result.status_code))
                        return web.json_response(result.json(), status=result.status_code)

                    relay_app = web.Application()
                    relay_app.router.add_post(API + "/voice-turn", relay)
                    async with TestServer(relay_app, host="127.0.0.1") as mac_server:
                        base = str(mac_server.make_url("/")).rstrip("/")

                        async def voice(words, generation):
                            # Genuine natural VAD start/end from registered current device.
                            assert not bridge.observe_idle_human_voice(hw, True)
                            assert bridge.observe_idle_human_voice(hw, True)
                            for _ in range(40):
                                bridge.observe_idle_human_voice(hw, False, b"\0" * 640)
                            await until(
                                lambda: listener.cursor == generation * 2 and listener.monitor_ready
                            )
                            assert (
                                bridge.current_voice_turn_generations()
                                == rt._voice_turn_generations
                                == {RID: generation}
                            )

                            def current():
                                return (
                                    bridge.connections.get(DEV) is hw
                                    and bridge.current_voice_turn_generations().get(RID)
                                    == generation
                                )

                            result = await bridge.forward_unified_turn(
                                RID,
                                words,
                                device_id=DEV,
                                voice_turn_generation=generation,
                                base_url=base,
                                current_check=current,
                            )
                            assert result is not None and signed[-1][2] == 200
                            assert len(signed[-1][1]["X-Desk-Robot-Tool-Receipt-Signature"]) == 64
                            assert (
                                not result["motor_authorized"] and not result["pickup_authorized"]
                            )
                            assert result["event_id"] == signed[-1][0]["event_id"]
                            return result

                        original = await voice(ORIGINAL_WORDS, 1)
                        first, correction = original["tool_results"]
                        assert first["data"]["created"] and correction["data"]["updated"]
                        assert (
                            first["data"]["intent_id"]
                            == correction["data"]["intent_id"]
                            == created_id
                        )
                        before = (await rows())[created_id]
                        assert before["source_event_id"] == original["event_id"]
                        assert (
                            before["message"] == CORRECTED
                            and before["revision"] == 2
                            and before["state"] == "armed"
                        )
                        assert (await rows())[independent["id"]] == independent
                        if case == "operator-confirmed":
                            reply = (
                                (
                                    await mac.post(
                                        API + "/turn",
                                        json={
                                            "event_id": "operator-verified-confirmation",
                                            "text": MAC_UPDATE,
                                        },
                                    )
                                )
                                .raise_for_status()
                                .json()
                            )
                            (row,) = reply["tool_results"]
                            assert row["data"]["updated"] and row["data"]["intent_id"] == created_id
                            updated = (await rows())[created_id]
                            assert updated["revision"] == 3 and updated["message"] == MAC
                            canceled = (
                                (await mac.delete(API + f"/reminders/{created_id}"))
                                .raise_for_status()
                                .json()
                            )
                            assert canceled["state"] == "canceled" and canceled["revision"] == 4
                        else:
                            later = await voice(
                                LATER_CANCEL if case == "later-cancel-false" else LATER_UPDATE, 2
                            )
                            assert later["event_id"] != original["event_id"]
                            (row,) = later["tool_results"]
                            after = (await rows())[created_id]
                            print(
                                "actual Q10",
                                case,
                                "events",
                                original["event_id"],
                                later["event_id"],
                                "receipt",
                                row["data"],
                                "row before",
                                before["revision"],
                                before["state"],
                                before["message"],
                                "after",
                                after["revision"],
                                after["state"],
                                after["message"],
                            )
                            assert (await rows())[independent["id"]] == independent
                            assert model_calls == [
                                (ORIGINAL_WORDS, 0),
                                (ORIGINAL_WORDS, 1),
                                (ORIGINAL_WORDS, 2),
                                (LATER_CANCEL if case == "later-cancel-false" else LATER_UPDATE, 0),
                                (LATER_CANCEL if case == "later-cancel-false" else LATER_UPDATE, 1),
                            ]
                            assert row["data"].get("requires_mac_confirmation") is True
                            assert not row["data"].get("updated") and not row["data"].get(
                                "canceled"
                            )
                            assert after == before
                        assert (await rows())[independent["id"]] == independent
                        assert not rt.coordinator.has_motion_authority(RID) and all(
                            c == "halt" for c in commands
                        )
    finally:
        if bridge.connections.get(DEV) is hw:
            bridge.unregister(hw)
