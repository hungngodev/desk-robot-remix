"""Spoken reminder edits through signed bridge and Mac voice sessions."""

import asyncio
import json
import sqlite3
import time
import wave
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from desk_robot import pet, pet_brain
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, Settings
from desk_robot.mac_voice import MacVoice
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedScene, SimulationVision
from desk_robot.speech_adapters import KokoroHeadSpeaker, OllamaChat
from desk_robot.transport import HttpHead
from test_phase7_virtual_sessions import _make_settings, _set_env_tokens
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


def _advance_clocks(monkeypatch):
    for mod in (pet, pet_brain):
        continuous = mod.continuous_monotonic
        monkeypatch.setattr(mod, "continuous_monotonic", lambda f=continuous: f() + 600)
        monkeypatch.setattr(mod, "time", SimpleNamespace(
            time=lambda: time.time() + 600, monotonic=lambda: time.monotonic() + 600,
        ))


def synthetic_clip():
    pcm = BytesIO()
    with wave.open(pcm, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(320))
    return httpx.Response(200, content=pcm.getvalue())


def silence():
    return httpx.Response(200, json={"message": {"content": json.dumps({"action": "silence"})}})


@pytest.mark.parametrize(
    "case",
    ["later-update-omitted", "later-cancel-false", "later-explicit-true", "operator-confirmed",
     "adjacent", "adjacent-cancel", "warm-retry", "evicted-retry", "forget-retry"],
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
    sent = []
    adjacent = case in ("adjacent", "adjacent-cancel", "warm-retry", "evicted-retry",
                        "forget-retry")
    first_words = ORIGINAL_WORDS
    if adjacent:
        first_words = "Remind me when you see the blue cloth to pack it."

    async def planner(req):
        nonlocal created_id
        assert req.url.path == "/api/chat"
        ctx = json.loads(json.loads(req.content)["messages"][-1]["content"])
        assert ctx["role"] == "human"
        words = ctx["text"]
        rows = ctx.get("tool_results", [])
        model_calls.append((words, len(rows)))
        if words == first_words:
            if not rows:
                # Clear ordinary creation is permitted even without verified speaker.
                return tool(
                    "create-unknown",
                    op="create",
                    trigger_kind="observation",
                    trigger_query=TRIGGER,
                    message=INITIAL,
                    identity_uncertain=not adjacent,
                )
            if len(rows) == 1:
                (row,) = rows
                assert row["call_id"] == "create-unknown" and row["ok"] and row["data"]["created"]
                created_id = row["data"]["intent_id"]
                if adjacent:
                    return silence()
                return tool(
                    "correct-same-event", op="update", intent_id=created_id, message=CORRECTED
                )
            assert [row["call_id"] for row in rows] == ["create-unknown", "correct-same-event"]
            assert rows[1]["data"]["updated"]
            return silence()
        if not rows:
            (item,) = [r for r in ctx["standing_intents"] if r["trigger_query"] == TRIGGER]
            if adjacent:
                assert item["id"] == created_id and item["message"] == INITIAL
                if words == LATER_CANCEL:
                    return tool("correction", op="cancel", intent_id=item["id"])
                return tool("correction", op="update", intent_id=item["id"], message=CORRECTED)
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
        if case == "forget-retry":
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "action": "speak", "text": CORRECTED,
            })}})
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
                if req.url.path == "/v1/audio/speech":
                    return synthetic_clip()
                if req.url.path == "/speak":
                    sent.append(json.loads(req.content)["text"])
                    return httpx.Response(200, json={
                        "device_id": DEV, "transmitted": True, "physical_playback_verified": False,
                    })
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

                            return await forward(words, generation)

                        async def forward(words, generation):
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

                        if case == "evicted-retry":
                            monkeypatch.setattr(pet_brain, "_MAX_COMPLETED_TURNS_PER_ROBOT", 0)
                        original = await voice(first_words, 1)
                        if case in ("warm-retry", "evicted-retry"):
                            before = await rows()
                            _advance_clocks(monkeypatch)
                            retry = await forward(first_words, 1)
                            assert retry["event_id"] == original["event_id"]
                            assert await rows() == before
                            response = await voice(LATER_CANCEL, 2)
                            result, = response["tool_results"]
                            assert not result["data"]["canceled"]
                            assert result["data"]["requires_mac_confirmation"]
                            assert await rows() == before
                            return
                        if adjacent:
                            assert (await rows())[created_id]["message"] == INITIAL
                            cancel = case == "adjacent-cancel"
                            words = LATER_CANCEL if cancel else "Actually include the blue bag."
                            response = await voice(words, 2)
                            result, = response["tool_results"]
                            assert result["data"]["canceled" if cancel else "updated"]
                            assert response["event_id"] != original["event_id"]
                            item = (await rows())[created_id]
                            assert item["revision"] == 2
                            assert item["state"] == ("canceled" if cancel else "armed")
                            assert item["message"] == (INITIAL if cancel else CORRECTED)
                            if case == "forget-retry":
                                (await mac.post(API + "/forget", json={
                                    "event_ids": [original["event_id"]],
                                })).raise_for_status()
                                calls = len(model_calls)
                                replay = await forward(words, 2)
                                assert replay["event_id"] == response["event_id"]
                                assert sent == [CORRECTED] and response["text"] == CORRECTED
                                assert not replay["text"] and not replay["tool_results"]
                                assert len(model_calls) == calls and created_id not in await rows()
                            assert (await rows())[independent["id"]] == independent
                            assert not rt.coordinator.has_motion_authority(RID)
                            return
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


FIRST = "Remind me to pack my keys when you see them."
FOLLOW = "Actually, make that the red ones."


@pytest.mark.parametrize("case", [
    "immediate", "retry", "delayed", "competing", "late_result", "uncertain", "reconnected",
    "scope", "bystander", "skipped", "interrupt",
    "forget_before", "forget_after", "cancel_after", "edit_after", "other_after", "edit_tts",
    "readback_error",
])
async def test_mac_reminder_correction(tmp_path, monkeypatch, case):
    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings = settings.model_copy(update={"pet_quiet_hours": None})
    rid = settings.robots[0].id
    app = create_app(settings)
    histories, results, spoken = [], [], []
    lookup, resume, playing = asyncio.Event(), asyncio.Event(), asyncio.Event()
    played = []

    async def model(req):
        data = json.loads(req.content)
        if req.url.path == "/v1/audio/speech":
            spoken.append(data["input"])
            if case == "edit_tts" and len(spoken) == 2:
                lookup.set()
                await resume.wait()
            return synthetic_clip()
        assert req.url.path == "/api/chat"
        ctx = json.loads(data["messages"][-1]["content"])
        rows = ctx.get("tool_results")
        if not rows:
            histories.append(ctx["text"])
            if ctx["text"] == FIRST:
                return tool("new", op="create", trigger_kind="visual",
                            trigger_query="keys", message="Pack the keys.")
            assert ctx["text"] == FOLLOW
            item, = ctx["standing_intents"]
            assert item["id"] == results[0]["intent_id"]
            if case in ("late_result", "forget_before"):
                lookup.set()
                await resume.wait()
            return tool("edit", op="update", intent_id=item["id"], trigger_query="red keys",
                        message="Pack the red keys.", identity_uncertain=case == "uncertain",
                        bystander_present=case == "bystander",
                        scope="shared" if case == "scope" else "private")
        row, = rows
        assert row["ok"]
        receipt = row["data"]
        results.append(receipt)
        if receipt.get("updated") and case.endswith("_after"):
            lookup.set()
            await resume.wait()
        words = ("Saved." if receipt.get("created") else
                 "Updated." if receipt.get("updated") else "Please confirm on the Mac.")
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "action": "speak", "text": words,
        })}})

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(model)) as provider,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = provider

        async def say(phrase, text):
            epoch = rt.virtual_media.status(rid)["mic_epoch"]
            await voice.event(dict(event="mic", epoch=epoch, status="listening"))
            await voice.event(dict(event="onset", epoch=epoch, phrase=phrase, text=text[:8]))
            await voice.event(dict(event="words", epoch=epoch, phrase=phrase, text=text))
            await asyncio.wait_for(voice.turn, 6)

        def send(command):
            if command["op"] == "play":
                played.append(spoken[-1])
                if case == "interrupt" and not playing.is_set():
                    playing.set()
                    return
                asyncio.create_task(voice.event(dict(event="ended", id=command["id"], played=True)))

        voice = MacVoice(rt, send)
        voice.attach()
        try:
            if case == "interrupt":
                creation = asyncio.create_task(say(1, FIRST))
                await asyncio.wait_for(playing.wait(), 6)
            else:
                await say(1, FIRST)
            before, = rt.memory.list_standing_intents(rid)
            assert results[0]["created"] and before.revision == 1
            if case != "interrupt":
                assert rt.conversation.speaker.last_playback_confirmed_for(rid)
            if case == "retry":
                await say(1, FIRST)
                replay, = rt.memory.list_standing_intents(rid)
                assert replay == before and histories == [FIRST]
                assert spoken == ["Saved."]
                return
            if case == "readback_error":
                read = rt.memory.get_standing_intent

                def unavailable(key):
                    item = read(key)
                    if item.revision == 2:
                        raise sqlite3.OperationalError("read unavailable after commit")
                    return item

                with monkeypatch.context() as patch:
                    patch.setattr(rt.memory, "get_standing_intent", unavailable)
                    await say(2, FOLLOW)
                    await say(2, FOLLOW)
                assert read(before.id).revision == 2
                assert histories == [FIRST, FOLLOW] and played == spoken == ["Saved."]
                return
            if case == "delayed":
                _advance_clocks(monkeypatch)
            pending = None
            if case in ("late_result", "forget_before", "edit_tts") or case.endswith("_after"):
                pending = asyncio.create_task(say(2, FOLLOW))
                await asyncio.wait_for(lookup.wait(), 6)
            if case.startswith("forget_"):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
                    headers={"Authorization": "Bearer " + token},
                ) as api:
                    (await api.post(f"/v1/pet/{rid}/forget", json={
                        "event_ids": [before.source_event_id],
                    })).raise_for_status()
            if case == "cancel_after":
                rt.memory.cancel_standing_intent(rid, before.id)
            if case == "other_after":
                rt.memory.create_standing_intent(rid, "visual", "pen", "Pack the pen.")
            if case in ("edit_after", "edit_tts"):
                rt.memory.update_standing_intent(rid, before.id, message="Owner change.")
            if case in ("competing", "late_result"):
                before = rt.memory.update_standing_intent(
                    rid, before.id, message="Pack the green keys.", source_event_id="other-edit",
                )
                assert before.revision == 2
            if case == "reconnected":
                await voice.close()
                voice = MacVoice(rt, send)
                voice.attach()
            if pending is None:
                await say(3 if case == "skipped" else 2, FOLLOW)
            else:
                resume.set()
                await pending
            after = rt.memory.get_standing_intent(before.id)
            if case.startswith("forget_") or case in ("edit_after", "cancel_after", "edit_tts"):
                assert played == ["Saved."]
                assert spoken == (["Saved.", "Updated."] if case == "edit_tts" else ["Saved."])
                if case.startswith("forget_"):
                    assert after is None
                else:
                    assert after.revision == 3
                    if case == "cancel_after":
                        assert after.state == "canceled"
                    else:
                        assert after.message == "Owner change."
                return
            assert histories == [FIRST, FOLLOW] and len(results) == 2
            assert after.id == before.id == results[1]["intent_id"]
            assert after.scope == before.scope == "private"
            if case == "interrupt":
                await asyncio.gather(creation, return_exceptions=True)
            if case in ("immediate", "interrupt", "other_after"):
                assert results[1]["updated"] and after.revision == 2
                assert after.message == "Pack the red keys." and after.trigger_query == "red keys"
                assert spoken == ["Saved.", "Updated."]
            else:
                assert not results[1]["updated"] and results[1]["requires_mac_confirmation"]
                assert after == before and spoken == ["Saved.", "Please confirm on the Mac."]
        finally:
            resume.set()
            await voice.close()
