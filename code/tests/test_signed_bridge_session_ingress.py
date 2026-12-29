"""Actual bridge-to-Mac session-authenticated tool ingress across real source reset.

Loopback bridge producer and inert transport receipts; no hardware/acoustics.
"""

import asyncio
import hashlib
import json
import time
import wave
from io import BytesIO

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
from test_phase3_voice_and_initiative import _load_bridge
from test_server_bridge import bridge as bridge
from test_server_bridge import conn as bridge_conn

RID, DEV = "robot-01", "mac-01"
API = f"/v1/pet/{RID}"
QUESTION = "Tell me something about the old window."
DIRECT = "The old window is a lovely place to pause."
NEW_QUESTION = "Tell me something about the new plant."
NEW_DIRECT = "The new plant is a lovely sight."


async def _until(predicate, timeout=3):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("case", ["direct-replay", "reset-delayed", "same-socket"])
async def test_actual_signed_preingress_across_bridge_restart(tmp_path, monkeypatch, bridge, case):
    for name, letter in (
        ("DESK_ROBOT_API_TOKEN", "o"),
        ("DESK_ROBOT_TOOL_TOKEN", "t"),
        ("DESK_ROBOT_SPEECH_TOKEN", "s"),
        ("DESK_ROBOT_HEAD_01_TOKEN", "h"),
    ):
        monkeypatch.setenv(name, letter * 40)
    hw = bridge_conn(DEV)
    hw.client_listen_mode = "auto"
    hw.client_is_speaking = False
    hw.session_id = "synthetic-current-transport"
    hw.clear_queues = lambda: None
    hw.clearSpeakStatus = lambda: setattr(hw, "client_is_speaking", False)
    wire_stops = []
    replacement = _load_bridge()
    assert replacement.BRIDGE_SESSION_ID != bridge.BRIDGE_SESSION_ID
    hw2 = bridge_conn(DEV)
    hw2.client_listen_mode = "auto"
    hw2.client_is_speaking = False

    class Socket:
        async def send(self, payload):
            wire_stops.append(json.loads(payload))

    hw.websocket = Socket()
    bridge.register(hw)
    wav = BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(b"\x01\x00" * 320)
    posts, synth, polls, commands, flushes, model_words = [], [], [], [], [], []
    cfg = RobotConfig(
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
        vision_model="inert-fixture",
        memory_dir=tmp_path / "memory",
        trials_file=tmp_path / "trials.csv",
        robots=[cfg],
        pet_quiet_hours=None,
    )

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
        return httpx.Response(503, json={"error": "No actual device in this fixture"})

    async def planner(req):
        assert req.url.path == "/api/chat"
        ctx = json.loads(json.loads(req.content)["messages"][-1]["content"])
        words = ctx.get("text")
        model_words.append(words)
        assert words in (QUESTION, NEW_QUESTION)
        answer = {"action": "speak", "text": DIRECT if words == QUESTION else NEW_DIRECT}
        return httpx.Response(200, json={"message": {"content": json.dumps(answer)}})

    try:
        async with (
            TestServer(bridge.create_app(), host="127.0.0.1") as server,
            TestServer(replacement.create_app(), host="127.0.0.1") as server2,
            httpx.AsyncClient(trust_env=False) as actual_http,
        ):
            settings.speech_bridge_url = str(server.make_url("/")).rstrip("/")
            active_events = server

            async def voice_http(req):
                if req.url.path == "/v1/audio/speech":
                    synth.append((time.monotonic(), json.loads(req.content)["input"]))
                    return httpx.Response(200, content=wav.getvalue())
                assert req.headers.get("Authorization") == "Bearer " + "s" * 40
                if req.url.path == "/events":
                    # Real registered-connection producer, real authentication,
                    # ordered replay and actual periodic Runtime listener.
                    answer = await actual_http.get(
                        str(active_events.make_url(req.url.raw_path.decode())), headers=req.headers
                    )
                    polls.append((answer.headers.get("X-Desk-Robot-Bridge-Session"), answer.json()))
                    return answer
                body = json.loads(req.content)
                if req.url.path == "/session":
                    return httpx.Response(
                        200,
                        json={
                            "device_ids": sorted(body["device_ids"]),
                            "enabled": body["enabled"],
                            "passive": body.get("passive", False),
                            "expires_in_seconds": 50 if body["enabled"] else 0,
                            "lease_id": body["lease_id"],
                        },
                    )
                if req.url.path == "/interrupt":
                    assert body["device_id"] == DEV
                    flushes.append(body)
                    return httpx.Response(
                        200,
                        json={
                            "device_id": DEV,
                            "interrupted": True,
                            "head_flush_requested": True,
                            "head_flush_acknowledged": True,
                            "head_queue_drained": True,
                            "queued_pcm_samples": 0,
                            "flush_generation": len(flushes),
                        },
                    )
                if req.url.path == "/speak":
                    assert body["device_id"] == DEV and body["text"] in (DIRECT, NEW_DIRECT)
                    posts.append((time.monotonic(), body["text"]))
                    return httpx.Response(
                        200,
                        json={
                            "device_id": DEV,
                            "transmitted": True,
                            "physical_playback_verified": False,
                        },
                    )
                pytest.fail(f"unexpected speech request {req.url.path}")

            async with (
                httpx.AsyncClient(
                    transport=httpx.MockTransport(head_http), trust_env=False
                ) as head_client,
                httpx.AsyncClient(transport=httpx.MockTransport(planner), trust_env=False) as model,
                httpx.AsyncClient(
                    transport=httpx.MockTransport(voice_http), trust_env=False
                ) as voice_client,
            ):
                head = HttpHead(cfg, head_client, require_body_protocol=True)
                speaker = KokoroHeadSpeaker(
                    settings, voice_client, require_head_drain_receipt=True, heads={RID: head}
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
                rt.client = voice_client
                app = create_app(settings, runtime=rt)
                async with (
                    app.router.lifespan_context(app),
                    httpx.AsyncClient(
                        transport=httpx.ASGITransport(app),
                        base_url="http://127.0.0.1",
                        headers={"Authorization": "Bearer " + "o" * 40},
                        trust_env=False,
                    ) as user,
                ):
                    listener = rt.voice_events
                    await _until(
                        lambda: (
                            listener is not None and listener.monitor_ready and listener.cursor == 0
                        )
                    )
                    assert not bridge.observe_idle_human_voice(hw, True)
                    assert bridge.observe_idle_human_voice(hw, True)
                    await _until(lambda: listener.cursor == 1 and listener.monitor_ready)
                    source_generation = bridge.current_voice_turn_generations()[RID]
                    assert source_generation == 1 and rt._voice_turn_generations == {RID: 1}
                    # Let the old genuine native VAD reach natural END before
                    # its actual production-signed text request.
                    for _ in range(40):
                        bridge.observe_idle_human_voice(hw, False, b"\0" * 640)
                    await _until(lambda: listener.cursor == 2 and listener.monitor_ready)
                    old_listener_epoch = listener._event_generation
                    old_identity = bridge.BRIDGE_SESSION_ID
                    dev_hash = hashlib.sha256(DEV.encode()).hexdigest()[:8]
                    old_id = f"vx_{old_identity}_{dev_hash}_{source_generation}"
                    requests, replies = [], []
                    arrived, release = asyncio.Event(), asyncio.Event()

                    async def relay_mac(req):
                        # Real old bridge has already signed and sent an
                        # actual loopback HTTP request. Delay only its ingress
                        # to actual Mac ASGI endpoint (never alter headers/body).
                        body = await req.read()
                        headers = dict(req.headers)
                        data = json.loads(body)
                        requests.append((data, headers, body))
                        if (
                            case != "direct-replay"
                            and data["event_id"] == old_id
                            and len(requests) == 1
                        ):
                            arrived.set()
                            await release.wait()
                        if case == "direct-replay" and len(requests) == 1:
                            # Use the genuine current signed packet. Missing or
                            # substituted session must reject before consuming
                            # that exact receipt. Then unchanged bytes succeed.
                            assert headers["X-Desk-Robot-Bridge-Session"] == old_identity
                            for wrong in (None, replacement.BRIDGE_SESSION_ID):
                                tampered = httpx.Headers(headers)
                                if wrong is None:
                                    del tampered["X-Desk-Robot-Bridge-Session"]
                                else:
                                    tampered["X-Desk-Robot-Bridge-Session"] = wrong
                                denied = await user.post(
                                    req.path_qs, content=body, headers=tampered
                                )
                                assert denied.status_code == 403 and not model_words and not posts
                        answer = await user.post(req.path_qs, content=body, headers=headers)
                        replies.append((data["event_id"], answer.status_code, answer.json()))
                        return web.json_response(answer.json(), status=answer.status_code)

                    mac_app = web.Application()
                    mac_app.router.add_post(API + "/voice-turn", relay_mac)
                    async with TestServer(mac_app, host="127.0.0.1") as mac_server:
                        base = str(mac_server.make_url("/")).rstrip("/")

                        def old_current():
                            return (
                                bridge.connections.get(DEV) is hw
                                and bridge.current_voice_turn_generations().get(RID)
                                == source_generation
                            )

                        async def old_voice():
                            return await bridge.forward_unified_turn(
                                RID,
                                QUESTION,
                                device_id=DEV,
                                voice_turn_generation=source_generation,
                                base_url=base,
                                current_check=old_current,
                            )

                        if case == "direct-replay":
                            first = await old_voice()
                            assert first["event_id"] == old_id and first["text"] == DIRECT
                            repeat = await old_voice()
                            assert (
                                repeat == first
                                and len(posts) == len(synth) == len(model_words) == 1
                            )
                            assert (
                                requests[0][1]["X-Desk-Robot-Tool-Receipt-Id"]
                                != requests[1][1]["X-Desk-Robot-Tool-Receipt-Id"]
                            )
                            # Exact previously consumed signed bytes still
                            # rejected without a second effect.
                            replay = await user.post(
                                API + "/voice-turn", content=requests[0][2], headers=requests[0][1]
                            )
                            assert replay.status_code == 403 and len(posts) == 1
                        else:
                            started = time.monotonic()
                            pending = asyncio.create_task(old_voice())
                            try:
                                await asyncio.wait_for(arrived.wait(), 2)
                                assert not pending.done() and not posts and not model_words
                                # Real separately instantiated producer represents
                                # replacement process at same configured monitor address.
                                # Both source generations arise from actual VAD.
                                if case == "reset-delayed":
                                    bridge.unregister(hw)
                                    replacement.register(hw2)
                                    current_bridge, current_head = replacement, hw2
                                    active_events = server2
                                else:
                                    current_bridge, current_head = bridge, hw
                                assert not current_bridge.observe_idle_human_voice(
                                    current_head, True
                                )
                                assert current_bridge.observe_idle_human_voice(current_head, True)
                                for _ in range(40):
                                    current_bridge.observe_idle_human_voice(
                                        current_head, False, b"\0" * 640
                                    )
                                current_generation = (
                                    current_bridge.current_voice_turn_generations()[RID]
                                )
                                if case == "reset-delayed":
                                    assert current_generation == source_generation
                                    await _until(
                                        lambda: (
                                            listener.monitor_ready
                                            and listener._event_generation > old_listener_epoch
                                            and listener.bridge_session_id
                                            == current_bridge.BRIDGE_SESSION_ID
                                        )
                                    )
                                    assert listener.cursor == 2
                                else:
                                    assert current_generation > source_generation
                                    await _until(
                                        lambda: listener.cursor == 4 and listener.monitor_ready
                                    )
                                    assert listener._event_generation == old_listener_epoch
                                assert rt._voice_turn_generations == {RID: current_generation}
                                assert not old_current()
                                assert time.monotonic() - started < 4
                                release.set()
                                # Old bridge current_check protects old local
                                # caller return, not any Mac effect already run.
                                assert await asyncio.wait_for(pending, 3) is None
                                assert len(replies) == 1 and replies[0][0] == old_id
                                rejected_status = replies[0][1]
                                old_posts = [txt for _, txt in posts]
                                old_model = list(model_words)

                                def new_current():
                                    return (
                                        current_bridge.connections.get(DEV) is current_head
                                        and current_bridge.current_voice_turn_generations().get(RID)
                                        == current_generation
                                    )

                                fresh = await current_bridge.forward_unified_turn(
                                    RID,
                                    NEW_QUESTION,
                                    device_id=DEV,
                                    voice_turn_generation=current_generation,
                                    base_url=base,
                                    current_check=new_current,
                                )
                                dev_hash = hashlib.sha256(DEV.encode()).hexdigest()[:8]
                                new_session = current_bridge.BRIDGE_SESSION_ID
                                new_id = f"vx_{new_session}_{dev_hash}_{current_generation}"
                                assert (
                                    fresh["event_id"] == new_id != old_id
                                    and fresh["text"] == NEW_DIRECT
                                )
                                dup = await current_bridge.forward_unified_turn(
                                    RID,
                                    NEW_QUESTION,
                                    device_id=DEV,
                                    voice_turn_generation=current_generation,
                                    base_url=base,
                                    current_check=new_current,
                                )
                                assert dup == fresh
                                print(
                                    "OLD_SIGNED_RESTART",
                                    "monitor",
                                    old_listener_epoch,
                                    listener._event_generation,
                                    "old_status",
                                    rejected_status,
                                    "old_posts",
                                    old_posts,
                                    "old_model",
                                    old_model,
                                    "new_posts",
                                    [txt for _, txt in posts],
                                    "age",
                                    time.monotonic() - started,
                                )
                                assert rejected_status in (403, 409), replies[0]
                                assert not old_posts and not old_model
                                assert [txt for _, txt in posts] == [NEW_DIRECT]
                                assert model_words == [NEW_QUESTION]
                            finally:
                                release.set()
                                await asyncio.gather(pending, return_exceptions=True)
                    assert not rt.coordinator.has_motion_authority(RID) and all(
                        c == "halt" for c in commands
                    )
    finally:
        if bridge.connections.get(DEV) is hw:
            bridge.unregister(hw)
        if replacement.connections.get(DEV) is hw2:
            replacement.unregister(hw2)
