"""Real same bridge-session generation and producer across Mac Runtime reopen."""

import asyncio
import json
import wave
from contextlib import asynccontextmanager
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, Settings
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedHead, SimulatedScene, SimulationVision
from desk_robot.speech_adapters import KokoroHeadSpeaker, OllamaChat
from test_forgotten_turn_replay import _ROBOT, _assert_blank, _call, _decision, _tools
from test_phase3_voice_and_initiative import _load_bridge


@pytest.mark.parametrize("case", ["forgotten-replay", "new-inherits", "new-explicit"])
async def test_signed_same_bridge_source_after_mac_reopen(tmp_path, monkeypatch, case):
    forgotten = case == "forgotten-replay"
    explicit_target = "basil plant" if case == "new-explicit" else None
    for key, val in [
        ("DESK_ROBOT_API_TOKEN", "o"),
        ("DESK_ROBOT_TOOL_TOKEN", "t"),
        ("DESK_ROBOT_SPEECH_TOKEN", "s"),
        ("DESK_ROBOT_HEAD_01_TOKEN", "h"),
    ]:
        monkeypatch.setenv(key, val * 40)
    bridge = _load_bridge()
    real_aiohttp = bridge.aiohttp
    auth = {"Authorization": "Bearer " + "o" * 40}
    rid, dev = _ROBOT, "dev-01"
    generation = 7
    old_text = "Organize desk layout experiments."
    other_text = "Create a basil project."
    current_text = "Tell me about the window."
    current_reply = "The window lets in lovely light."
    fresh_text = "Tell me about it and update my basil experiment."
    old_event = None
    project = None
    reopened = False
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []
    admitted_targets = []
    spoken = []
    signed = []
    wav = BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(320))

    async def provider(req):
        assert req.url.path == "/api/chat", req.url
        context = json.loads(json.loads(req.content)["messages"][-1]["content"])
        words = context["text"]
        calls.append(words)
        if words == current_text:
            if not context.get("tool_results"):
                # The real first model round creates a pending correction.
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "content": json.dumps(
                                {
                                    "action": "tool",
                                    "active_target": "window",
                                    "tool_calls": [
                                        {"name": "inspect", "arguments": {"target": "status"}},
                                    ],
                                }
                            )
                        }
                    },
                )
            entered.set()
            await release.wait()
            return _decision("speak", current_reply)
        if not context.get("tool_results"):
            if reopened:
                admitted_targets.append(context["active_target"])
            if not reopened:
                return _tools(
                    _call(
                        "create",
                        "idea",
                        op="promote_project",
                        title="Basil" if words == other_text else "Desk layout",
                        summary="Independent project",
                    )
                )
            return _tools(
                _call(
                    "update",
                    "idea",
                    op="update_project",
                    project_id=project["id"],
                    expected_revision=project["revision"],
                    next_experiment="Measure sunset light.",
                )
            )
        return _decision("silence")

    @asynccontextmanager
    async def session():
        polls = []

        async def bridge_http(req):
            if req.url.path == "/v1/audio/speech":
                return httpx.Response(200, content=wav.getvalue())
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
                        "voice_turn_generations": {rid: generation},
                    },
                )
            if req.url.path == "/session":
                body = json.loads(req.content)
                return httpx.Response(
                    200,
                    json={
                        "device_ids": body["device_ids"],
                        "enabled": body["enabled"],
                        "expires_in_seconds": 50 if body["enabled"] else 0,
                        "passive": body.get("passive", False),
                        "lease_id": body["lease_id"],
                    },
                )
            if req.url.path == "/speak":
                body = json.loads(req.content)
                spoken.append((rid, body["text"]))
                return httpx.Response(
                    200,
                    json={
                        "device_id": dev,
                        "transmitted": True,
                        "physical_playback_verified": False,
                    },
                )
            if req.url.path == "/interrupt":
                assert json.loads(req.content)["device_id"] == dev
                return httpx.Response(
                    200,
                    json={
                        "device_id": dev,
                        "interrupted": True,
                        "head_flush_requested": True,
                        "head_flush_acknowledged": True,
                        "head_queue_drained": True,
                        "queued_pcm_samples": 0,
                        "flush_generation": 1,
                    },
                )
            pytest.fail(f"unexpected transport {req.url}")

        settings = Settings(
            mode="hardware",
            pet_autostart_enabled=False,
            voice_vision_tools_enabled=True,
            voice_memory_tools_enabled=True,
            voice_transcript_memory_enabled=False,
            vision_model="local-fixture",
            model_endpoint_url="http://127.0.0.1:11434",
            memory_dir=tmp_path / "memory",
            trials_file=tmp_path / "trials.csv",
            robots=[
                RobotConfig(
                    id=rid,
                    name="Pip",
                    device_id=dev,
                    head_url="http://127.0.0.1:8080",
                    token_env="DESK_ROBOT_HEAD_01_TOKEN",
                    motion_enabled=False,
                )
            ],
            pet_quiet_hours=None,
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(provider), trust_env=False
        ) as model:
            voice_client = httpx.AsyncClient(
                transport=httpx.MockTransport(bridge_http), trust_env=False
            )
            heads = {rid: SimulatedHead(rid)}
            speaker = KokoroHeadSpeaker(
                settings, voice_client, require_head_drain_receipt=True, heads=heads
            )
            rt = Runtime(
                settings,
                heads=heads,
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
                    base_url="http://127.0.0.1:8765",
                    trust_env=False,
                ) as mac,
            ):
                async with asyncio.timeout(3):
                    while not rt.pet.voice_monitor_ready:
                        await asyncio.sleep(0.025)
                assert (
                    polls
                    and rt.voice_events.monitor_ready
                    and rt._voice_turn_generations == {rid: generation}
                )

                class Response:
                    def __init__(self, url, data, headers):
                        self.url, self.data, self.headers = url, data, headers

                    async def __aenter__(self):
                        self.response = await mac.post(
                            self.url, content=self.data, headers=self.headers
                        )
                        signed.append(
                            (
                                self.response.status_code,
                                json.loads(self.data),
                                self.headers["X-Desk-Robot-Tool-Receipt-Signature"],
                            )
                        )
                        return self

                    async def __aexit__(self, *args):
                        pass

                    def raise_for_status(self):
                        self.response.raise_for_status()

                    async def json(self, loads):
                        return loads(self.response.text)

                class Session:
                    def __init__(self, **kw):
                        pass

                    async def __aenter__(self):
                        return self

                    async def __aexit__(self, *args):
                        pass

                    def post(self, url, *, data, headers):
                        return Response(url, data, headers)

                monkeypatch.setattr(
                    bridge,
                    "aiohttp",
                    SimpleNamespace(
                        ClientTimeout=real_aiohttp.ClientTimeout, ClientSession=Session
                    ),
                )

                async def voice(words, active_target=None):
                    return await bridge.forward_unified_turn(
                        rid,
                        words,
                        device_id=dev,
                        voice_turn_generation=generation,
                        active_target=active_target,
                        base_url="http://127.0.0.1:8765",
                    )

                async def typed(event, words):
                    return (
                        (
                            await mac.post(
                                f"/v1/pet/{rid}/turn",
                                headers=auth,
                                json={"event_id": event, "text": words},
                            )
                        )
                        .raise_for_status()
                        .json()
                    )

                async def get_projects():
                    return {
                        p["id"]: p
                        for p in (await mac.get(f"/v1/pet/{rid}/projects", headers=auth))
                        .raise_for_status()
                        .json()["projects"]
                    }

                yield rt, mac, voice, typed, get_projects, speaker

    async with session() as (rt, mac, voice, typed, projects, speaker):
        other = await typed("independent-basil", other_text)
        old = await voice(old_text)
        project = (await projects())[other["tool_results"][0]["data"]["project_id"]]
        old_event = old["event_id"]
        old_id = old["tool_results"][0]["data"]["project_id"]
        assert signed[-1][0] == 200 and signed[-1][1]["event_id"] == old_event
        removed = (
            (await mac.post(f"/v1/pet/{rid}/forget", headers=auth, json={"event_ids": [old_event]}))
            .raise_for_status()
            .json()
        )
        assert removed["projects_deleted"] == 1 and await projects() == {project["id"]: project}
    if not forgotten:
        generation = 8
    reopened = True
    calls.clear()
    async with session() as (rt, mac, voice, typed, projects, speaker):
        state = rt.pet.turn_states[rid]
        live = asyncio.create_task(typed("independent-human", current_text))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            before = state.generation
            assert state.active_target is None and state.pending_target == "window"
            result = await voice(
                old_text if forgotten else fresh_text,
                active_target=explicit_target,
            )
            assert signed[-1][0] == 200 and signed[-1][2] != signed[0][2]
            if forgotten:
                assert signed[-1][1]["event_id"] == old_event
                assert await projects() == {project["id"]: project}
                assert state.generation == before and calls == [current_text, current_text]
                assert state.pending_target == "window" and not admitted_targets
                _assert_blank(result, old_id)
            else:
                assert signed[-1][1]["event_id"] != old_event
                assert state.generation > before and result["tool_results"][0]["data"]["updated"]
                assert admitted_targets == [explicit_target or "window"]
        finally:
            release.set()
            decision = await asyncio.wait_for(live, 3)
        if forgotten:
            assert decision["text"] == current_reply and spoken == [(rid, current_reply)]
        else:
            _assert_blank(decision)
            assert spoken == []
