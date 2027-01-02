"""Phase 2 single virtual pet end-to-end and boundary tests (deterministic, local-only)."""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import sqlite3
import stat
import subprocess
import sys
import wave
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from aiohttp.test_utils import TestServer
from desk_robot import cli, vision
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, Settings, load_settings
from desk_robot.memory import MemoryStore
from desk_robot.pet import PetController
from desk_robot.pet_brain import build_active_tool_registry
from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall, TurnState
from desk_robot.runtime import Runtime
from desk_robot.simulator import (
    LocalVirtualSpeaker,
    SimulatedChat,
    SimulatedHead,
    SimulatedSpeaker,
)
from desk_robot.speech_adapters import OllamaChat
from desk_robot.virtual_media import VirtualMediaHub
from fastapi.testclient import TestClient
from PIL import Image
from test_server_bridge import bridge as bridge
from test_server_bridge import conn as bridge_conn

ROOT = Path(__file__).resolve().parents[2]
VIRTUAL_CONFIG = ROOT / "code" / "config" / "virtual-pet.toml"


def _make_jpeg(width: int = 32, height: int = 24, color=(200, 30, 30)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="JPEG")
    return buf.getvalue()


def _make_wav(sample_rate: int = 16000, amplitude: int = 2000, frames: int = 160) -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        sample = int(amplitude).to_bytes(2, "little", signed=True)
        wf.writeframes(sample * frames)
    return buf.getvalue()


def _virtual_settings(tmp_path: Path, *, vision_model: str = "") -> Settings:
    return Settings(
        mode="simulation",
        virtual_interactive=True,
        memory_dir=tmp_path / "virtual-memory",
        trials_file=tmp_path / "trials.csv",
        model_endpoint_url="http://127.0.0.1:11434",
        model_name="qwen3:8b",
        model_api_format="ollama",
        kokoro_url="http://127.0.0.1:8880",
        vision_model=vision_model,
        robots=[
            RobotConfig(
                id="robot-01",
                name="Pip",
                persona="You are Pip, a curious desk companion.",
                token_env="DESK_ROBOT_HEAD_01_TOKEN",
                motion_enabled=False,
                voice="af_heart",
            ),
        ],
    )


def _set_tokens(monkeypatch) -> dict[str, str]:
    op = "o" * 40
    tool = "t" * 40
    speech = "s" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", op)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", tool)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", speech)
    return {"Authorization": f"Bearer {op}"}


# --- Step 2.1: Isolated one-pet profile ---


def test_virtual_pet_preset_is_isolated_and_boots_motion_off(tmp_path):
    loaded = load_settings(VIRTUAL_CONFIG)
    assert loaded.mode == "simulation"
    assert loaded.virtual_interactive is True
    assert len(loaded.robots) == 1
    assert loaded.robots[0].id == "robot-01"
    assert loaded.robots[0].name == "Pip"
    assert loaded.robots[0].motion_enabled is False
    assert "virtual-pet-memory" in str(loaded.memory_dir)

    # Implicit simulation default differs from virtual interactive default.
    sim_default = Settings(
        mode="simulation",
        robots=[RobotConfig(id="robot-01", name="Pip", token_env="DESK_ROBOT_HEAD_01_TOKEN")],
    )
    virt_default = Settings(
        mode="simulation",
        virtual_interactive=True,
        robots=[RobotConfig(id="robot-01", name="Pip", token_env="DESK_ROBOT_HEAD_01_TOKEN")],
    )
    assert sim_default.memory_dir != virt_default.memory_dir

    # Temporary explicit memory_dir never touches default profile path.
    custom = load_settings(VIRTUAL_CONFIG, overrides={"memory_dir": tmp_path / "replay"})
    assert custom.memory_dir == tmp_path / "replay"

    # Hardware mode rejects simulated/virtual interactive overrides.
    with pytest.raises(ValueError, match="Hardware mode"):
        Settings(
            mode="hardware",
            virtual_interactive=True,
            robots=[RobotConfig(id="robot-01", name="Pip", token_env="DESK_ROBOT_HEAD_01_TOKEN")],
        )
    with pytest.raises(ValueError, match="Hardware mode"):
        Settings(
            mode="hardware",
            chat_backend="simulated",
            robots=[RobotConfig(id="robot-01", name="Pip", token_env="DESK_ROBOT_HEAD_01_TOKEN")],
        )


# --- Step 2.2: Decoupled Runtime & outbound isolation ---


async def test_runtime_decouples_virtual_adapters_and_never_touches_hardware(tmp_path):
    # Offline simulation preset stays on SimulatedChat / SimulatedSpeaker.
    offline = Settings(
        mode="simulation",
        memory_dir=tmp_path / "offline-mem",
        trials_file=tmp_path / "offline-trials.csv",
        robots=[RobotConfig(id="robot-01", name="Pip", token_env="DESK_ROBOT_HEAD_01_TOKEN")],
    )
    rt_off = Runtime(offline)
    assert isinstance(rt_off.coordinator.heads["robot-01"], SimulatedHead)
    assert isinstance(rt_off.conversation.chat, SimulatedChat)
    assert isinstance(rt_off.conversation.speaker, SimulatedSpeaker)
    await rt_off.close()

    # Interactive simulation must use the desk the owner can change.
    virt = _virtual_settings(tmp_path)
    virt.robots[0].head_url = "http://192.0.2.99:9999"  # Must NEVER be contacted!
    rt_v = Runtime(virt)
    assert rt_v.coordinator.heads["robot-01"].world is rt_v.world_for("robot-01")
    assert isinstance(rt_v.conversation.chat, OllamaChat)
    assert isinstance(rt_v.conversation.speaker, LocalVirtualSpeaker)
    contacted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        contacted.append(str(request.url))
        if request.url.path.endswith("/v1/audio/speech"):
            return httpx.Response(503, text="kokoro down")
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "action": "speak", "text": "Hi!", "mood": "happy",
            "active_target": None, "tool_calls": [],
        })}})

    rt_v.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    rt_v.conversation.chat.client = rt_v.client
    rt_v.conversation.speaker.client = rt_v.client
    try:
        head = rt_v.coordinator.heads["robot-01"]
        await head.status()
        face = await head.face_event("face_happy")
        assert face["face"] == "happy"
        assert head.current_face == "happy"

        # A failed synthesis never counts as audible playback.
        async with rt_v.conversation.speaker.session([virt.robots[0]]):
            await rt_v.conversation.speaker.say(virt.robots[0], "Still speaking text")
        assert rt_v.conversation.speaker.audio_available is False
        assert not rt_v.conversation.speaker.last_playback_confirmed_for("robot-01")
        assert all("192.0.2.99" not in url for url in contacted)
    finally:
        await rt_v.close()


# --- Step 2.3: Virtual lifecycle idempotency, pause/restart & clean shutdown ---


async def test_virtual_runtime_start_stop_idempotent_and_restartable(tmp_path):
    settings = _virtual_settings(tmp_path)
    rt = Runtime(settings, chat=SimulatedChat(), speaker=SimulatedSpeaker(confirm_playback=True))
    await rt.start()
    first_task = rt.pet.states["robot-01"].task
    assert first_task is not None
    assert rt.pet.voice_monitor_ready is True

    # Calling start() twice must NOT spawn a second pet loop.
    await rt.start()
    assert rt.pet.states["robot-01"].task is first_task

    # Pause + restart works cleanly with zero leaked tasks.
    await rt.pet.pause("robot-01")
    rt.pet.start("robot-01")
    assert rt.pet.states["robot-01"].enabled is True

    await rt.close()
    assert rt.process_shutdown_confirmed is True
    assert rt._virtual_started is False


@pytest.mark.parametrize(
    "scenario", ["bootstrap", "live_edge", "disconnect", "unmapped", "unauthorized"],
)
async def test_virtual_runtime_reconciles_authenticated_voice_without_hardware_vision(
    bridge, tmp_path, monkeypatch, scenario,
):
    """The configured virtual listener consumes the actual authenticated VAD producer."""
    _set_tokens(monkeypatch)
    settings = _virtual_settings(tmp_path)
    settings.pet_autostart_enabled = False
    rid = settings.robots[0].id
    head = bridge_conn("mac-01")
    head.client_listen_mode = "auto"
    bridge.register(head)

    def start_voice():
        assert not bridge.observe_idle_human_voice(head, True)
        assert bridge.observe_idle_human_voice(head, True)

    async def wait_until(predicate):
        async with asyncio.timeout(5):
            while not predicate():
                await asyncio.sleep(0)

    # The bridge fixture uses an in-memory registered head, never a board.
    if scenario in {"bootstrap", "unmapped", "unauthorized"}:
        start_voice()
    producer = bridge.create_app()
    responses = []

    async def observe_response(request, response):
        if request.path == "/events":
            responses.append(response.status)

    producer.on_response_prepare.append(observe_response)
    server = TestServer(producer)
    await server.start_server()
    try:
        settings.speech_bridge_url = str(server.make_url("/")).rstrip("/")
        if scenario != "unmapped":
            settings.robots[0].device_id = head.device_id
        if scenario == "unauthorized":
            monkeypatch.setenv(settings.speech_bridge_token_env, "w" * 40)
        app = create_app(settings)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app),
                base_url="http://127.0.0.1", trust_env=False,
            ) as user,
        ):
            rt = app.state.runtime

            async def face():
                response = await user.get(f"/ui/api/pet/{rid}/state")
                assert response.status_code == 200
                return response.json()["face"]

            assert (await user.get("/ui")).status_code == 200
            listener = rt.voice_events
            if scenario == "unmapped":
                assert listener is None
                assert not responses
                assert await face() == "neutral"
                assert rt.pet.voice_monitor_ready
                return
            if scenario == "unauthorized":
                await wait_until(
                    lambda: listener.last_error is not None and not rt.pet.voice_monitor_ready
                )
                assert listener.cursor is None
                assert not listener.monitor_ready
                assert rt._voice_turn_generations is None
                assert 401 in responses
                return
            if scenario != "bootstrap":
                await wait_until(lambda: listener.monitor_ready and listener.cursor == 0)
                assert await face() == "neutral"
                start_voice()
            await wait_until(lambda: listener.monitor_ready and listener.cursor == 1)
            assert rt._voice_turn_generations == {rid: 1}
            assert rt.multimodal is None
            observed = (await face(), rt.coordinator.voice_blocks_motion())
            assert observed == ("listening", "Voice priority: human speech active")

            # An unchanged authoritative snapshot can be polled repeatedly
            # without restarting the face/STOP owner for the same open turn.
            virtual_head = rt.coordinator.heads[rid]
            next_responses = len(responses) + 2
            await wait_until(lambda: len(responses) >= next_responses)
            assert [event for event, _ in virtual_head.face_events].count("face_listening") == 1

            if scenario == "disconnect":
                bridge.unregister(head)  # No speech_end edge; snapshot alone retires it.
                await wait_until(lambda: rt._voice_turn_generations == {})
                next_responses = len(responses) + 1
                await wait_until(lambda: len(responses) >= next_responses)
                assert listener.cursor == 1
                assert listener.monitor_ready
            else:
                for _ in range(40):  # 800 ms of synthetic negative VAD PCM.
                    bridge.observe_idle_human_voice(head, False, b"\0" * 640)
                await wait_until(lambda: listener.cursor == 2)
            assert rt.coordinator.voice_blocks_motion() is None
    finally:
        await server.close()
        if bridge.connections.get(head.device_id) is head:
            bridge.unregister(head)


@pytest.mark.parametrize(
    "mode", ["live_pending", "live_active", "browser_only", "monitor_outage"],
)
async def test_virtual_floor_priority_preserves_observations_and_directed_turns(
    tmp_path, monkeypatch, bridge, mode,
):
    auth = _set_tokens(monkeypatch)
    settings = _virtual_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    rid = settings.robots[0].id
    head = bridge_conn("mac-01")
    head.client_listen_mode = "auto"
    bridge.register(head)
    if mode != "browser_only":
        settings.robots[0].device_id = head.device_id
    server = TestServer(bridge.create_app())
    await server.start_server()
    settings.speech_bridge_url = str(server.make_url("/")).rstrip("/")
    if mode == "monitor_outage":
        monkeypatch.setenv(settings.speech_bridge_token_env, "w" * 40)

    class Planner:
        def __init__(self):
            self.events = []

        async def decide(self, context, tools, *, turn_generation=0):
            kind = context.get("event", {}).get("kind")
            self.events.append(kind)
            text = {
                "sound_clap": "Was that a clap?",
                "whistle": "Was that a whistle?",
            }.get(kind, "I got your typed request.")
            return BrainDecision(action="speak", text=text, turn_generation=turn_generation)

    planner, speaker = Planner(), SimulatedSpeaker(confirm_playback=True)
    entered, release = asyncio.Event(), asyncio.Event()

    async def wait_until(predicate):
        async with asyncio.timeout(5):
            while not predicate():
                await asyncio.sleep(0)

    try:
        rt = await Runtime.create(settings, chat=planner, speaker=speaker)
        app = create_app(settings, runtime=rt)
        original_preempt = rt._preempt_audio_floor

        async def pending_live_stop():
            if not entered.is_set():
                entered.set()
                await release.wait()
            return await original_preempt()

        if mode == "live_pending":
            monkeypatch.setattr(rt, "_preempt_audio_floor", pending_live_stop)

        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app),
                base_url="http://127.0.0.1", headers=auth, trust_env=False,
            ) as user,
        ):
            assert (await user.post(f"/v1/pet/{rid}/start")).raise_for_status().json()["enabled"]
            listener = rt.voice_events

            async def offer(kind, desc):
                response = await user.post(f"/v1/pet/{rid}/sound-event", json={
                    "kind": kind, "description": desc,
                })
                assert response.status_code == 200, response.text
                return response.json()["admitted"]

            async def settled():
                await wait_until(lambda: rt.pet._speech_task is None or rt.pet._speech_task.done())

            try:
                if mode == "browser_only":
                    assert listener is None and rt.pet.voice_monitor_ready
                elif mode == "monitor_outage":
                    await wait_until(
                        lambda: listener.last_error is not None and not rt.pet.voice_monitor_ready
                    )
                    assert listener.cursor is None
                else:
                    await wait_until(lambda: listener.monitor_ready and listener.cursor == 0)
                    assert not bridge.observe_idle_human_voice(head, True)
                    assert bridge.observe_idle_human_voice(head, True)
                    if mode == "live_pending":
                        await wait_until(entered.is_set)
                        assert listener.cursor == 0 and rt.pet.voice_monitor_ready
                        assert rt.coordinator.voice_blocks_motion() == (
                            "Voice priority: speaker STOP unconfirmed"
                        )
                    else:
                        await wait_until(lambda: listener.monitor_ready and listener.cursor == 1)
                        assert rt.coordinator.voice_blocks_motion() == (
                            "Voice priority: human speech active"
                        )

                # Exercise the ordinary API before allowing a pending real STOP to finish.
                admitted = await offer("sound_clap", "A clap near the desk.")
                await settled()
                if mode == "live_pending":
                    assert listener.cursor == 0 and rt.pet.voice_monitor_ready
                observed = (admitted, planner.events.count("sound_clap"), tuple(speaker.spoken))
            finally:
                release.set()

            if mode == "live_pending":
                await wait_until(lambda: listener.monitor_ready and listener.cursor == 1)
            stored = await user.get(f"/v1/pet/{rid}/memories")
            records = stored.raise_for_status().json()["records"]
            assert any(row["kind"] == "sound_clap" for row in records)
            assert rt.coordinator.has_motion_authority(rid) is False
            if mode == "browser_only":
                assert observed == (True, 1, ((rid, "Was that a clap?"),))
                return

            # Directed text is not an unsolicited remark and remains usable.
            directed = await user.post(
                f"/v1/pet/{rid}/turn", json={"text": "Pip, can you respond?"},
            )
            assert directed.status_code == 200, directed.text
            assert directed.json()["text"] == "I got your typed request.", directed.text
            assert not directed.json()["motor_authorized"]

            if mode != "monitor_outage":
                for _ in range(40):
                    bridge.observe_idle_human_voice(head, False, b"\0" * 640)
                await wait_until(lambda: listener.monitor_ready and listener.cursor == 2)
                assert rt.coordinator.voice_blocks_motion() is None
                assert await offer("whistle", "A new whistle nearby.")
                await settled()
                assert planner.events.count("whistle") == 1
                assert (rid, "Was that a whistle?") in speaker.spoken
            assert observed == (False, 0, ())
            assert planner.events.count("sound_clap") == 0
            assert (rid, "Was that a clap?") not in speaker.spoken
            assert rt.coordinator.has_motion_authority(rid) is False
    finally:
        release.set()
        await server.close()
        if bridge.connections.get(head.device_id) is head:
            bridge.unregister(head)


# --- Step 2.4: Real end-to-end text turn, idempotency & pronoun scoping ---


@pytest.mark.parametrize(("question", "target"), [
    ("What time is it?", None),
    ("How many days are in a week?", None),
    ("How many days are there in a week?", None),
    ("How long does it take to boil an egg?", None),
    ("Are they still there?", "red keys"),
])
def test_http_turn_end_to_end_idempotency_and_pronoun_scoping(
    tmp_path, monkeypatch, question, target,
):
    headers = _set_tokens(monkeypatch)
    settings = _virtual_settings(tmp_path)
    app = create_app(settings)
    seen_targets: list[str | None] = []
    call_count = 0

    class TargetAwareChat:
        async def decide(self, context, tools, *, turn_generation=0):
            nonlocal call_count
            call_count += 1
            text = str(context.get("text", "")).lower()
            inherited = context.get("active_target")
            seen_targets.append(inherited)
            if context.get("tool_results"):
                return BrainDecision(
                    action="speak",
                    text="Noted red keys.",
                    active_target="red keys",
                    turn_generation=turn_generation,
                )
            if "keys" in text:
                return BrainDecision(
                    action="speak",
                    text="Looking for keys.",
                    active_target="keys",
                    turn_generation=turn_generation,
                )
            if "red ones" in text:
                return BrainDecision(
                    action="tool",
                    tool_calls=(ToolCall("c1", "idea", {"op": "save", "summary": "red keys"}, 0),),
                    active_target="red keys",
                    turn_generation=turn_generation,
                )
            return BrainDecision(
                action="speak",
                text="It is sunny.",
                active_target=None,
                turn_generation=turn_generation,
            )

    with TestClient(app) as client:
        app.state.runtime.conversation.chat = TargetAwareChat()
        r1 = client.post(
            "/v1/pet/robot-01/turn",
            headers=headers,
            json={"text": "Where are my keys?", "event_id": "evt_turn_1"},
        )
        assert r1.status_code == 200
        assert r1.json()["active_target"] == "keys"
        assert r1.json()["event_id"] == "evt_turn_1"
        assert call_count == 1

        # Retry exact same event_id: cached result, zero extra model call/outcome.
        r1_retry = client.post(
            "/v1/pet/robot-01/turn",
            headers=headers,
            json={"text": "Where are my keys?", "event_id": "evt_turn_1"},
        )
        assert r1_retry.status_code == 200
        assert r1_retry.json()["text"] == "Looking for keys."
        assert call_count == 1

        # Pronoun/elliptical follow-up inherits "keys" without caller supplying active_target.
        r2 = client.post(
            "/v1/pet/robot-01/turn",
            headers=headers,
            json={"text": "The red ones", "event_id": "evt_turn_2"},
        )
        assert r2.status_code == 200
        assert r2.json()["active_target"] == "red keys"
        assert r2.json()["tool_results"][0]["ok"] is True

        # Only a genuine follow-up should inherit the corrected subject.
        r3 = client.post(
            "/v1/pet/robot-01/turn",
            headers=headers,
            json={"text": question, "event_id": "evt_turn_3"},
        )
        assert r3.status_code == 200
        assert (seen_targets, r3.json()["active_target"]) == (
            [None, "keys", "red keys", target], target,
        )

        # Outcomes table recorded one row per distinct event_id.
        outcomes = client.get("/v1/pet/robot-01/outcomes", headers=headers).json()["outcomes"]
        event_ids = [o["event_id"] for o in outcomes]
        assert event_ids.count("evt_turn_1") == 1


# --- Step 2.5: Local UI, CSRF/Origin/expiry security, permissions & Motion reset ---


def test_local_ui_security_single_pet_permissions_and_motion_reset(tmp_path, monkeypatch):
    headers = _set_tokens(monkeypatch)
    settings = _virtual_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.runtime.conversation.chat = SimulatedChat()
        # Opening /ui twice reuses the same pet and never leaks operator token or CDNs.
        page1 = client.get("/ui")
        assert page1.status_code == 200
        assert "o" * 40 not in page1.text
        assert "cdn" not in page1.text.lower()
        assert "https://" not in page1.text.lower()
        csrf = page1.text.split('name="desk-robot-csrf" content="')[1].split('"')[0]

        page2 = client.get("/ui")
        assert page2.status_code == 200
        assert list(app.state.runtime.pet.states) == ["robot-01"]

        # Missing CSRF rejected with 403 and zero side effects.
        no_csrf = client.post("/ui/api/pet/robot-01/permissions", json={"motion_enabled": True})
        assert no_csrf.status_code == 403
        assert settings.robots[0].motion_enabled is False

        # Cross-origin rejected with 403 and zero side effects.
        cross = client.post(
            "/ui/api/pet/robot-01/permissions",
            headers={"Origin": "https://evil.example", "X-Desk-Robot-UI-CSRF": csrf},
            json={"motion_enabled": True},
        )
        assert cross.status_code == 403
        assert settings.robots[0].motion_enabled is False

        # Independent Camera / Mic toggles work without affecting each other.
        perm_cam = client.post(
            "/ui/api/pet/robot-01/permissions",
            headers={"X-Desk-Robot-UI-CSRF": csrf},
            json={"camera_enabled": False},
        )
        assert perm_cam.status_code == 200
        assert perm_cam.json()["camera_enabled"] is False
        assert perm_cam.json()["mic_enabled"] is True

        # Motion toggles on in RAM only, and resets to False on app restart.
        perm_mot = client.post(
            "/ui/api/pet/robot-01/permissions",
            headers={"X-Desk-Robot-UI-CSRF": csrf},
            json={"motion_enabled": True},
        )
        assert perm_mot.status_code == 200
        assert settings.robots[0].motion_enabled is True

        # Expired session rejected cleanly.
        app.state.ui_session_ttl_s = 0.05
        store = app.state.ui_session_store
        for sess in store._sessions.values():
            sess.expires_at = 0.0
        expired = client.post(
            "/ui/api/pet/robot-01/stop",
            headers={"X-Desk-Robot-UI-CSRF": csrf},
        )
        assert expired.status_code == 403

        # Operator route still works independently.
        assert client.get("/v1/pet/robot-01/permissions", headers=headers).status_code == 200

    # Restarted app starts with Motion OFF again.
    fresh = _virtual_settings(tmp_path)
    assert fresh.robots[0].motion_enabled is False


@asynccontextmanager
async def _open_input_permissions(tmp_path, monkeypatch, camera, mic):
    operator = _set_tokens(monkeypatch)
    settings = load_settings(VIRTUAL_CONFIG, overrides={
        "memory_dir": tmp_path / "virtual-memory",
        "trials_file": tmp_path / "trials.csv",
        "pet_autostart_enabled": False,
        "camera_enabled": camera,
        "voice_vision_tools_enabled": camera,
        "mic_enabled": mic,
    })
    runtime = await Runtime.create(settings, chat=SimulatedChat(), speaker=SimulatedSpeaker())
    app = create_app(settings, runtime=runtime)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1", trust_env=False,
    ) as client:
        yield runtime, client, operator


async def _permission_ui_headers(client):
    page = await client.get("/ui")
    assert page.status_code == 200
    csrf = page.text.split('name="desk-robot-csrf" content="')[1].split('"')[0]
    return {"X-Desk-Robot-UI-CSRF": csrf}


_PERMISSION_UI = "/ui/api/pet/robot-01"
_PERMISSION_API = "/v1/pet/robot-01/permissions"


async def _current_input_state(client, operator):
    response = await client.get(_PERMISSION_UI + "/state")
    assert response.status_code == 200
    state = response.json()
    perm = (await client.get(_PERMISSION_API, headers=operator)).json()
    assert perm["camera_enabled"] is state["media"]["camera_enabled"]
    assert perm["mic_enabled"] is state["media"]["mic_enabled"]
    assert perm["motion_enabled"] is state["motion_enabled"]
    return state


async def _assert_synthetic_input_admission(client, headers, state):
    media = (await client.post(
        _PERMISSION_UI + "/media/source", headers=headers, json={"source": "webcam"},
    )).json()
    frame = await client.post(
        _PERMISSION_UI + "/media/frame", headers=headers, json={
            "source": "webcam", "expected_epoch": media["source_epoch"],
            "jpeg_base64": base64.b64encode(_make_jpeg()).decode(),
        },
    )
    audio = await client.post(
        _PERMISSION_UI + "/media/audio", headers=headers, json={
            "format": "pcm16", "sample_rate": 16000, "channels": 1,
            "data_base64": base64.b64encode(bytes(320)).decode(),
        },
    )
    listen = await client.post(
        _PERMISSION_UI + "/listen", headers=headers, json={"mic_epoch": media["mic_epoch"]},
    )
    assert media["camera_available"] is media["camera_enabled"]
    assert media["mic_available"] is media["mic_enabled"]
    assert "camera_capture_active" not in media
    assert frame.status_code == (200 if media["camera_enabled"] else 403)
    assert listen.status_code == 404
    assert audio.status_code == (200 if media["mic_enabled"] else 403)


@pytest.mark.parametrize(("defaults", "change", "via_ui"), [
    ((True, True), {"camera_enabled": False}, True),
    ((True, True), {"mic_enabled": False}, False),
    ((False, False), {"camera_enabled": True}, False),
    ((False, False), {"mic_enabled": True}, True),
    ((False, True), {}, True),
])
async def test_input_permissions_persist_across_real_virtual_restart(
    tmp_path, monkeypatch, defaults, change, via_ui,
):
    async with _open_input_permissions(tmp_path, monkeypatch, *defaults) as (_, client, op):
        headers = await _permission_ui_headers(client)
        old_cookie = client.cookies.get("desk_robot_ui_session")
        initial = await _current_input_state(client, op)
        assert (initial["media"]["camera_enabled"], initial["media"]["mic_enabled"]) == defaults
        route, auth = (
            (_PERMISSION_UI + "/permissions", headers) if via_ui else (_PERMISSION_API, op)
        )
        if change:
            response = await client.post(route, headers=auth, json=change)
            assert response.status_code == 200
        motion = await client.post(
            _PERMISSION_UI + "/permissions", headers=headers, json={"motion_enabled": True},
        )
        assert motion.status_code == 200
        actual = await _current_input_state(client, op)
        expected = (
            change.get("camera_enabled", defaults[0]), change.get("mic_enabled", defaults[1]),
        )
        assert (actual["media"]["camera_enabled"], actual["media"]["mic_enabled"]) == expected
        assert actual["motion_enabled"] is True
        await _assert_synthetic_input_admission(client, headers, actual)

    async with _open_input_permissions(tmp_path, monkeypatch, *defaults) as (_, client, op):
        retired = await client.post(
            _PERMISSION_UI + "/permissions",
            headers={**headers, "Cookie": f"desk_robot_ui_session={old_cookie}"},
            json={"camera_enabled": not expected[0], "mic_enabled": not expected[1]},
        )
        assert retired.status_code == 403
        headers = await _permission_ui_headers(client)
        reopened = await _current_input_state(client, op)
        assert reopened["motion_enabled"] is False
        await _assert_synthetic_input_admission(client, headers, reopened)
        assert (reopened["media"]["camera_enabled"], reopened["media"]["mic_enabled"]) == expected
        fresh_motion = await client.post(
            _PERMISSION_UI + "/permissions", headers=headers, json={"motion_enabled": True},
        )
        assert fresh_motion.status_code == 200


@asynccontextmanager
async def _hold_permission_writer(runtime):
    conn = await asyncio.to_thread(
        sqlite3.connect, runtime.memory.root / "robot-01.sqlite3", check_same_thread=False,
    )
    try:
        await asyncio.to_thread(conn.execute, "BEGIN IMMEDIATE")
        yield
    finally:
        await asyncio.to_thread(conn.rollback)
        await asyncio.to_thread(conn.close)


async def _wait_for_permission_writes(runtime, count):
    async with asyncio.timeout(2):
        while runtime.memory_admission.metrics()["pending_count"] < count:
            await asyncio.sleep(0.005)


async def test_input_permissions_competing_writer_stop_and_independent_grants(
    tmp_path, monkeypatch,
):
    async with _open_input_permissions(tmp_path, monkeypatch, False, True) as (rt, client, op):
        headers = await _permission_ui_headers(client)
        ui_permissions = _PERMISSION_UI + "/permissions"
        enabled = await client.post(ui_permissions, headers=headers, json={"motion_enabled": True})
        assert enabled.status_code == 200

        tasks = []
        try:
            async with _hold_permission_writer(rt):
                tasks.append(asyncio.create_task(client.post(
                    ui_permissions, headers=headers, json={"camera_enabled": True},
                )))
                await _wait_for_permission_writes(rt, 1)
                tasks.append(asyncio.create_task(client.post(
                    _PERMISSION_API, headers=op,
                    json={"camera_enabled": False, "mic_enabled": False},
                )))
                await _wait_for_permission_writes(rt, 2)
                pending = await _current_input_state(client, op)
                assert pending["media"]["camera_enabled"] is False
                assert pending["media"]["mic_enabled"] is False
                await _assert_synthetic_input_admission(client, headers, pending)
                head = rt.coordinator.heads["robot-01"]
                before_halt = len(head.commands)
                stopped = await asyncio.wait_for(
                    client.post(_PERMISSION_UI + "/stop", headers=headers), 1,
                )
                assert stopped.status_code == 200 and stopped.json()["ok"] is True
                assert "halt" in head.commands[before_halt:] and head.world.armed is False
                # STOP retires current jobs; the separate Motion control owns its grant.
                motion_off = await asyncio.wait_for(client.post(
                    ui_permissions, headers=headers, json={"motion_enabled": False},
                ), 1)
                assert motion_off.status_code == 200
                assert (await _current_input_state(client, op))["motion_enabled"] is False
        finally:
            results = await asyncio.gather(*tasks)
        assert [response.status_code for response in results] == [409, 200]

        tasks = []
        try:
            async with _hold_permission_writer(rt):
                tasks.append(asyncio.create_task(client.post(
                    _PERMISSION_API, headers=op, json={"camera_enabled": True},
                )))
                await _wait_for_permission_writes(rt, 1)
                tasks.append(asyncio.create_task(client.post(
                    ui_permissions, headers=headers, json={"mic_enabled": True},
                )))
                await _wait_for_permission_writes(rt, 2)
                pending = await _current_input_state(client, op)
                assert pending["media"]["camera_enabled"] is False
                assert pending["media"]["mic_enabled"] is False
        finally:
            results = await asyncio.gather(*tasks)
        assert [response.status_code for response in results] == [200, 200]
        current = await _current_input_state(client, op)
        assert current["media"]["camera_enabled"] is current["media"]["mic_enabled"] is True
        assert current["motion_enabled"] is False

        denied = await client.post(ui_permissions, headers=headers, json={"camera_enabled": False})
        assert denied.status_code == 200
        tasks = []
        try:
            async with _hold_permission_writer(rt):
                tasks.append(asyncio.create_task(client.post(
                    _PERMISSION_API, headers=op, json={"camera_enabled": False},
                )))
                await _wait_for_permission_writes(rt, 1)
                tasks.append(asyncio.create_task(client.post(
                    ui_permissions, headers=headers, json={"mic_enabled": False},
                )))
                await _wait_for_permission_writes(rt, 2)
                busy = await client.post(
                    ui_permissions, headers=headers, json={"camera_enabled": True},
                )
                assert busy.status_code == 503
                assert busy.json() == {"detail": "Input permissions could not be saved"}
                pending = await _current_input_state(client, op)
                assert pending["media"]["camera_enabled"] is False
        finally:
            results = await asyncio.gather(*tasks)
        assert [response.status_code for response in results] == [409, 200]

    async with _open_input_permissions(tmp_path, monkeypatch, False, True) as (_, client, op):
        await _permission_ui_headers(client)
        reopened = await _current_input_state(client, op)
        assert reopened["media"]["camera_enabled"] is reopened["media"]["mic_enabled"] is False
        assert reopened["motion_enabled"] is False


async def test_input_permission_commit_failure_is_redacted_and_preserves_quiet(
    tmp_path, monkeypatch,
):
    memory = await asyncio.to_thread(MemoryStore, tmp_path / "virtual-memory", ["robot-01"])

    await asyncio.to_thread(
        memory.save_manual_quiet, "robot-01", True, can_commit=lambda: True,
    )

    def fail_saves():
        with memory._connect("robot-01") as db:
            db.execute(
                "CREATE TRIGGER reject_input_save BEFORE INSERT ON pet_settings "
                "WHEN NEW.camera_enabled IS NOT NULL OR NEW.mic_enabled IS NOT NULL "
                "BEGIN SELECT RAISE(ABORT,'private fixture diagnostic'); END"
            )

    def allow_saves():
        with memory._connect("robot-01") as db:
            db.execute("DROP TRIGGER reject_input_save")

    async with _open_input_permissions(tmp_path, monkeypatch, True, True) as (_, client, op):
        headers = await _permission_ui_headers(client)
        initial = await _current_input_state(client, op)
        assert initial["quiet"] is True
        assert initial["media"]["camera_enabled"] is initial["media"]["mic_enabled"] is True
        await asyncio.to_thread(fail_saves)
        for enable in (False, True):
            refused = await client.post(
                _PERMISSION_UI + "/permissions", headers=headers, json={"camera_enabled": enable},
            )
            assert refused.status_code == 503
            assert refused.json() == {"detail": "Input permissions could not be saved"}
            current = await _current_input_state(client, op)
            assert current["media"]["camera_enabled"] is False
            assert current["media"]["mic_enabled"] is True and current["quiet"] is True
            await _assert_synthetic_input_admission(client, headers, current)
        await asyncio.to_thread(allow_saves)
        saved = await client.post(
            _PERMISSION_API, headers=op, json={"camera_enabled": False, "mic_enabled": False},
        )
        assert saved.status_code == 200
        assert (await _current_input_state(client, op))["quiet"] is True

    async with _open_input_permissions(tmp_path, monkeypatch, True, True) as (_, client, op):
        headers = await _permission_ui_headers(client)
        quiet = await _current_input_state(client, op)
        assert quiet["quiet"] is True
        assert quiet["media"]["camera_enabled"] is quiet["media"]["mic_enabled"] is False
        unquiet = await client.post(
            _PERMISSION_UI + "/quiet", headers=headers, json={"quiet": False},
        )
        assert unquiet.status_code == 200

    async with _open_input_permissions(tmp_path, monkeypatch, True, True) as (_, client, op):
        await _permission_ui_headers(client)
        reopened = await _current_input_state(client, op)
        assert reopened["quiet"] is reopened["motion_enabled"] is False
        assert reopened["media"]["camera_enabled"] is reopened["media"]["mic_enabled"] is False


async def test_invalid_saved_input_permission_aborts_virtual_startup(tmp_path, monkeypatch):
    memory = await asyncio.to_thread(MemoryStore, tmp_path / "virtual-memory", ["robot-01"])

    def invalid_row():
        with memory._connect("robot-01") as db:
            db.execute("PRAGMA ignore_check_constraints=ON")
            db.execute(
                "INSERT INTO pet_settings(singleton,manual_quiet,camera_enabled) VALUES (1,0,2)"
            )

    await asyncio.to_thread(invalid_row)
    with pytest.raises(ValueError, match="Invalid stored input permission"):
        async with _open_input_permissions(tmp_path, monkeypatch, True, True):
            pytest.fail("An invalid saved permission must not start a capture owner")


# --- Step 2.6: Virtual media hub validation, isolation & webcam fencing ---


def test_virtual_media_hub_validation_fault_isolation_and_source_fencing():
    hub = VirtualMediaHub(["robot-01"], camera_enabled=True, mic_enabled=True)
    # Blank vision_model disables ONLY vision.
    st = hub.status("robot-01", vision_model="")
    assert st["vision_available"] is False
    assert st["camera_available"] is True
    assert st["mic_available"] is True
    assert st["typed_chat_available"] is True

    # Mic disabled disables ONLY mic.
    hub.set_mic_enabled("robot-01", False)
    with pytest.raises(PermissionError):
        hub.ingest_audio_chunk("robot-01", _make_wav(), sample_rate=16000, fmt="wav")
    assert hub.status("robot-01")["camera_available"] is True

    # Valid WAV accepted when mic re-enabled; bad sample rate rejected.
    hub.set_mic_enabled("robot-01", True)
    rec = hub.ingest_audio_chunk("robot-01", _make_wav(16000, 2000), sample_rate=16000, fmt="wav")
    assert rec.speech_detected is True
    with pytest.raises(ValueError, match="sample rate"):
        hub.ingest_audio_chunk("robot-01", _make_wav(16000), sample_rate=12345, fmt="wav")

    # Malformed JPEG rejected; valid webcam frame NEVER locates on virtual desk.
    hub.set_source("robot-01", "webcam")
    epoch_cam = hub.status("robot-01")["source_epoch"]
    with pytest.raises(ValueError, match="JPEG"):
        hub.ingest_frame("robot-01", b"not-a-jpeg-file", source="webcam")
    wframe = hub.ingest_frame("robot-01", _make_jpeg(), source="webcam", expected_epoch=epoch_cam)
    assert hub.can_locate_on_virtual_desk("robot-01", wframe) is False

    # Switching source bumps epoch and rejects delayed frame from old webcam epoch.
    hub.set_source("robot-01", "virtual_desk")
    with pytest.raises(ValueError, match="Stale"):
        hub.ingest_frame("robot-01", _make_jpeg(), source="webcam", expected_epoch=epoch_cam)
    dframe = hub.ingest_frame("robot-01", _make_jpeg(), source="virtual_desk")
    assert hub.can_locate_on_virtual_desk("robot-01", dframe) is True

    # Camera fault retires the cached frame while keeping other abilities healthy.
    hub.report_fault("robot-01", "camera", "unplugged")
    fst = hub.status("robot-01")
    assert not fst["camera_available"] and fst["latest_frame_source"] is None
    assert fst["mic_available"] is True
    assert fst["typed_chat_available"] is True
    assert fst["face_available"] is True


@pytest.mark.parametrize(
    ("source", "invalidate_at", "change"),
    [
        ("virtual_desk", None, None),
        ("webcam", None, None),
        ("webcam", "decode", "source"),
        ("webcam", "decode", "consent"),
        ("virtual_desk", "response", "source"),
        ("virtual_desk", "response", "consent"),
        ("webcam", None, "vision_fault"),
        ("webcam", None, "remote_endpoint"),
        ("webcam", None, "not_selected"),
    ],
)
async def test_virtual_look_uses_only_permitted_selected_jpeg(
    source, invalidate_at, change, monkeypatch, tmp_path,
):
    robot_id = "robot-01"
    hub = VirtualMediaHub([robot_id])
    hub.set_source(robot_id, source)
    image = Image.new("RGB", (160, 120))
    for i in range(0, 160, 20):
        for j in range(0, 120, 20):
            image.paste("black" if (i + j) % 40 else "white", (i, j, i + 20, j + 20))
    buf = BytesIO()
    image.save(buf, format="JPEG")
    frame = hub.ingest_frame(robot_id, buf.getvalue(), source=source)

    if change == "not_selected":
        hub.set_source(robot_id, "none")

    def invalidate() -> None:
        if change == "source":
            hub.set_source(robot_id, "none")
            hub.set_source(robot_id, source)
        elif change == "consent":
            hub.set_camera_enabled(robot_id, False)
            hub.set_camera_enabled(robot_id, True)
        hub.ingest_frame(robot_id, _make_jpeg(), source=source)

    validate = vision.validated_camera_sizes

    async def validate_then_invalidate(*args, **kwargs):
        sizes = await validate(*args, **kwargs)
        if invalidate_at == "decode":
            invalidate()
        return sizes

    monkeypatch.setattr(vision, "validated_camera_sizes", validate_then_invalidate)
    submitted = []
    description = "The blue keys are beside the red tape."
    question = "Where are the blue keys?"

    def respond(request):
        payload = json.loads(request.content)
        submitted.append(payload["messages"][0])
        if invalidate_at == "response":
            invalidate()
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "answer": description, "visually_supported": True, "confidence": 0.9,
        })}})

    endpoint = "http://127.0.0.1:11434"
    if change == "vision_fault":
        hub.report_fault(robot_id, "vision_model", "unavailable")
    if change == "remote_endpoint":
        endpoint = "https://example.invalid"

    turn_state = TurnState()
    turn_state.on_human_speech_onset()
    turn = InteractionTurn(robot_id, turn_state.generation, "human", question, is_directed=True)
    call = ToolCall("look-1", "look", {"question": question}, turn_state.generation)

    async def unexpected_fallback(*args):
        raise AssertionError("look switched away from the selected virtual camera")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
        settings = _virtual_settings(tmp_path, vision_model="mock-vlm")
        settings.model_endpoint_url = endpoint
        host = SimpleNamespace(
            settings=settings,
            max_observation_age=5.0, _observation_age_s=PetController._observation_age_s,
            states={robot_id: object()},
            turn_states={robot_id: turn_state},
            virtual_media=hub,
            multimodal=SimpleNamespace(look=unexpected_fallback),
            heads={robot_id: SimpleNamespace(snapshot=unexpected_fallback)},
            scene=vision.OllamaScene(client, url=endpoint, model="mock-vlm"),
        )
        registry = build_active_tool_registry(host, robot_id)
        result, = await registry.execute_batch([call], turn, turn_state, endpoint_url=endpoint)

    should_submit = change is None or invalidate_at == "response"
    assert len(submitted) == int(should_submit)
    if submitted:
        assert question in submitted[0]["content"]
        assert submitted[0]["images"] == [base64.b64encode(frame.jpeg_bytes).decode("ascii")]
    if change == "not_selected":
        assert not result.data["captured"]
    elif invalidate_at:
        assert not result.ok
        assert result.data == {}
    else:
        assert result.ok
        assert result.data["source"] == source
        assert result.data["source_epoch"] == frame.source_epoch
        assert result.data["captured"] is True
        assert result.data["can_locate_on_virtual_desk"] is (source == "virtual_desk")
        assert result.data["vision_model_configured"] is True
        assert result.data["vlm_available"] is (change is None)
        assert result.data.get("description") == (description if change is None else None)


@pytest.mark.parametrize(
    "stage", ["planner", "speech", "retry", "synthesis", "synthesis_error", "synthesis_cancel"],
)
async def test_virtual_look_retires_result_when_owner_revokes_before_delivery(tmp_path, stage):
    robot_id = "robot-01"
    question = "Where are the blue keys?"
    description = "The blue keys are beside the red tape."
    entered = asyncio.Event()
    proceed = asyncio.Event()
    settings = _virtual_settings(tmp_path, vision_model="mock-vlm")
    speech_http = None
    jpeg = _make_jpeg()

    class PausedAudio(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"RI"
            entered.set()
            await proceed.wait()
            if stage == "synthesis_error":
                raise RuntimeError("unrelated audio provider failure")
            yield b"FF"

    def synthesize(request):
        assert request.url.path == "/v1/audio/speech"
        assert json.loads(request.content)["input"] == description
        return httpx.Response(200, stream=PausedAudio())

    if stage.startswith("synthesis"):
        speech_http = httpx.AsyncClient(transport=httpx.MockTransport(synthesize), trust_env=False)
        speaker = LocalVirtualSpeaker(settings, speech_http)
    else:
        speaker = SimulatedSpeaker(confirm_playback=True)

    class Chat:
        async def decide(self, context, tools, *, turn_generation):
            results = context.get("tool_results") or []
            if not results:
                return BrainDecision(
                    action="tool", tool_calls=(
                        ToolCall("look", "look", {"question": question}, turn_generation),
                    ),
                )
            seen = results[0]["data"].get("description")
            if stage == "planner":
                entered.set()
                await proceed.wait()
            return BrainDecision(action="speak", text=seen or "I couldn't tell from that image.")

    async def answer(prompt, frames):
        assert prompt == question
        assert frames == [jpeg]
        return description

    rt = Runtime(settings, chat=Chat(), speaker=speaker, scene=SimpleNamespace(answer=answer))
    media = rt.virtual_media
    media.set_source(robot_id, "webcam")
    media.ingest_frame(robot_id, jpeg, source="webcam")
    turn = InteractionTurn(
        robot_id, 0, "human", question, is_directed=True, source_event_id="look-virtual",
    )
    lock = rt.conversation.session_lock
    running = []
    try:
        if stage == "retry":
            first = await rt.pet.run_brain_turn(robot_id, turn)
            assert first.text == description
            assert first.tool_results[0]["data"]["description"] == description
            assert (await rt.pet.run_brain_turn(robot_id, turn)).action == "silence"
            media.set_source(robot_id, "none")
            decisions = [await rt.pet.run_brain_turn(robot_id, turn)]
            assert speaker.spoken == [(robot_id, description)]
        else:
            say = rt.conversation.say_proactive

            async def queued_speech(*args, **kwargs):
                if stage == "speech":
                    entered.set()
                return await say(*args, **kwargs)

            rt.conversation.say_proactive = queued_speech
            if stage == "speech":
                await lock.acquire()
            running.append(asyncio.create_task(rt.pet.run_brain_turn(robot_id, turn)))
            await asyncio.wait_for(entered.wait(), timeout=5.0)
            joined = asyncio.Event()

            async def join_turn():
                joined.set()
                return await rt.pet.run_brain_turn(robot_id, turn)

            running.append(asyncio.create_task(join_turn()))
            await joined.wait()
            media.set_camera_enabled(robot_id, False)
            media.set_camera_enabled(robot_id, True)
            if stage == "synthesis_cancel":
                running[0].cancel()
            proceed.set()
            if stage == "speech":
                lock.release()
            decisions = await asyncio.gather(*running, return_exceptions=True)
            assert speaker.spoken == []
            if stage == "synthesis":
                receipt = speaker.last_playback_receipt_for(robot_id)
                assert receipt.status == "aborted"
                assert receipt.confirmed is False
            if stage == "synthesis_error":
                assert all(
                    type(decision) is RuntimeError
                    and str(decision) == "unrelated audio provider failure"
                    for decision in decisions
                ), decisions
                return
            if stage == "synthesis_cancel":
                assert all(
                    isinstance(decision, asyncio.CancelledError) for decision in decisions
                ), decisions
                return
        for decision in decisions:
            assert isinstance(decision, BrainDecision), decision
            assert decision.action == "silence"
            assert not decision.text
            assert not decision.tool_results
    finally:
        proceed.set()
        if stage == "speech" and lock.locked():
            lock.release()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        await rt.close()
        if speech_http is not None:
            await speech_http.aclose()


def test_http_media_endpoints_validate_and_isolate_webcam_frame(tmp_path, monkeypatch):
    headers = _set_tokens(monkeypatch)
    settings = _virtual_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.post(
            "/v1/pet/robot-01/media/source", headers=headers, json={"source": "webcam"},
        ).status_code == 200
        bad = client.post(
            "/v1/pet/robot-01/media/frame",
            headers=headers,
            json={
                "source": "webcam",
                "jpeg_base64": base64.b64encode(b"bad-jpeg-bytes").decode("ascii"),
            },
        )
        assert bad.status_code == 422
        ok = client.post(
            "/v1/pet/robot-01/media/frame",
            headers=headers,
            json={
                "source": "webcam",
                "jpeg_base64": base64.b64encode(_make_jpeg()).decode("ascii"),
            },
        )
        assert ok.status_code == 200
        assert ok.json()["can_locate_on_virtual_desk"] is False
        forged = client.post(
            "/v1/pet/robot-01/media/frame", headers=headers,
            json={"source": "virtual_desk", "jpeg_base64": base64.b64encode(_make_jpeg()).decode()},
        )
        assert forged.status_code == 422


@pytest.mark.parametrize(
    ("stage", "disruption"),
    [
        ("detector", "none"), ("detector", "reset"),
        ("planner", "none"), ("planner", "reset"), ("planner", "same_reset"),
        ("planner", "body_swap"), ("planner", "stop"), ("planner", "webcam_reset"),
    ],
)
async def test_virtual_desk_reset_retires_only_pre_reset_desk_look(
    tmp_path, monkeypatch, stage, disruption,
):
    _set_tokens(monkeypatch)
    webcam = disruption == "webcam_reset"
    settings = _virtual_settings(tmp_path, vision_model="fixture-vision" if webcam else "")
    settings.pet_autostart_enabled = False
    ready, release = asyncio.Event(), asyncio.Event()
    rounds, detector_hits, vlm_calls = [], [], []

    async def model(request):
        assert request.url.path == "/api/chat"
        message = json.loads(request.content)["messages"][-1]
        if "images" in message:
            assert webcam
            vlm_calls.append(len(message["images"]))
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "answer": "A red object is visible in the webcam frame.",
                "visually_supported": True, "confidence": 0.95,
            })}})
        if not rounds:
            rounds.append([])
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "id": "reset-look", "function": {"name": "look", "arguments": {
                    "focus": "red keys", "question": "What can you see?",
                }},
            }]}})
        if message["role"] == "tool":
            assert message["tool_name"] == "look" and not webcam
            hit = "red key" in message["content"]
            results = []
        else:
            results = json.loads(message["content"]).get("tool_results", [])
            hit = False
        rounds.append(message if message["role"] == "tool" else results)
        if stage == "planner" and len(rounds) == 2:
            ready.set()
            await release.wait()
        sentence = (
            "The webcam shows a red object." if webcam and results and results[0]["ok"]
            else "The red keys are visible." if hit else "I cannot confirm the red keys."
        )
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "action": "speak", "text": sentence, "active_target": "red keys",
        })}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider:
        rt = Runtime(
            settings, chat=OllamaChat(settings, provider), speaker=SimulatedSpeaker(),
            scene=vision.OllamaScene(
                provider, url=settings.model_endpoint_url, model=settings.vision_model,
            ) if webcam else None,
        )
        app = create_app(settings, runtime=rt)
        rid = "robot-01"
        api = f"/ui/api/pet/{rid}"
        detect = rt.coordinator.vision.detect

        async def detect_with_delay(jpeg, focus):
            hits = await detect(jpeg, focus)
            detector_hits.append(bool(hits))
            if stage == "detector" and len(detector_hits) == 1:
                ready.set()
                await release.wait()
            return hits

        monkeypatch.setattr(rt.coordinator.vision, "detect", detect_with_delay)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://127.0.0.1", trust_env=False,
            ) as client,
        ):
            page = await client.get("/ui")
            assert page.status_code == 200
            csrf = page.text.split('name="desk-robot-csrf" content="')[1].split('"')[0]
            headers = {"X-Desk-Robot-UI-CSRF": csrf}

            async def post(path, payload):
                response = await client.post(api + path, headers=headers, json=payload)
                assert response.status_code == 200, response.text
                return response.json()

            async def media_state():
                response = await client.get(api + "/state")
                assert response.status_code == 200, response.text
                return response.json()["media"]

            if webcam:
                media = await post("/media/source", {"source": "webcam"})
                # Use rendered pixels as a synthetic webcam fixture, never a real webcam.
                jpeg = rt.world_for(rid).render_pet_camera()
                await post("/media/frame", {
                    "source": "webcam", "jpeg_base64": base64.b64encode(jpeg).decode("ascii"),
                    "expected_epoch": media["source_epoch"],
                })

            pending = asyncio.create_task(post("/turn", {
                "text": "Where are the red keys?", "event_id": "before-desk-reset",
            }))
            try:
                try:
                    await asyncio.wait_for(ready.wait(), 2)
                    before = await media_state()
                    before_frame = rt.virtual_media.latest_frame(rid)
                    if not webcam:
                        assert detector_hits == [True]
                    if disruption in {"reset", "same_reset", "webcam_reset"}:
                        same_scene = disruption == "same_reset"
                        result = await post("/desk/action", {
                            "action": "reset",
                            "scene": "default" if same_scene else "red_tape_blue_keys",
                        })
                        assert ("red keys" in result["desk"]["objects"]) is same_scene
                    elif disruption == "body_swap":
                        await post("/desk/action", {"action": "swap_body"})
                    elif disruption == "stop":
                        await post("/stop", {})
                    after = await media_state()
                finally:
                    release.set()
                reply = await asyncio.wait_for(pending, 2)
            finally:
                if not pending.done():
                    pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)

            resets_desk = disruption in {"reset", "same_reset"}
            if webcam:
                assert vlm_calls == [1] and rt.virtual_media.latest_frame(rid) is before_frame
                look, = reply["tool_results"]
                assert look["ok"] and look["data"]["source"] == "webcam"
                assert look["data"]["can_locate_on_virtual_desk"] is False
                assert reply["text"] == "The webcam shows a red object."
            elif disruption == "none":
                assert reply["text"] == "The red keys are visible."
                assert reply["tool_results"][0]["data"]["detected"] is True
            elif stage == "detector":
                look, = rounds[1]
                assert look["status"] == "canceled" and not look["data"]
                assert reply["text"] == "I cannot confirm the red keys."
            else:
                # The old frame was already admitted before reset/STOP. The
                # later answer must retire, not claim that the model never saw it.
                assert rounds[1]["role"] == "tool"
                assert "red key" in rounds[1]["content"]
                assert reply["action"] == "silence"
                assert not reply["text"] and not reply["tool_results"]

            expected_epoch = before["source_epoch"] + int(resets_desk or disruption == "body_swap")
            assert after["source_epoch"] == expected_epoch
            assert after["mic_epoch"] == before["mic_epoch"] + int(disruption == "body_swap")
            assert after["camera_enabled"] == before["camera_enabled"]
            assert after["mic_enabled"] == before["mic_enabled"]

            if resets_desk:
                assert rt.virtual_media.latest_frame(rid) is not before_frame
                rounds.clear()
                fresh = await post("/turn", {
                    "text": "Look at the red keys now.", "event_id": "after-desk-reset",
                })
                assert fresh["tool_results"][0]["data"]["detected"] is (disruption == "same_reset")


async def test_virtual_desk_reset_preserves_disabled_camera(tmp_path, monkeypatch):
    _set_tokens(monkeypatch)
    settings = _virtual_settings(tmp_path)
    settings.pet_autostart_enabled = False
    rt = Runtime(settings, chat=SimulatedChat(), speaker=SimulatedSpeaker())
    app = create_app(settings, runtime=rt)
    rid = "robot-01"
    api = f"/ui/api/pet/{rid}"
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1", trust_env=False,
        ) as client,
    ):
        page = await client.get("/ui")
        assert page.status_code == 200
        csrf = page.text.split('name="desk-robot-csrf" content="')[1].split('"')[0]
        headers = {"X-Desk-Robot-UI-CSRF": csrf}
        disabled = await client.post(
            api + "/permissions", headers=headers, json={"camera_enabled": False},
        )
        assert disabled.status_code == 200
        before = disabled.json()["media"]
        reset = await client.post(api + "/desk/action", headers=headers, json={"action": "reset"})
        assert reset.status_code == 200
        after = (await client.get(api + "/state")).json()["media"]
        assert after["source_epoch"] == before["source_epoch"] + 1
        assert not after["camera_enabled"] and after["latest_frame_source"] is None
        assert rt.virtual_media.latest_frame(rid) is None
        assert after["mic_epoch"] == before["mic_epoch"]
        assert after["mic_enabled"] == before["mic_enabled"]


@pytest.mark.parametrize(
    ("stage", "change"),
    [
        ("planner", "steady"), ("planner", "nonvisual"), ("planner", "no_op"),
        ("planner", "hide"), ("planner", "move"), ("planner", "hide_reveal"),
        ("planner", "historical"), ("planner", "webcam"), ("planner", "unverified"),
        ("synthesis", "hide"), ("after_take", "hide"),
    ],
)
async def test_virtual_desk_edit_retires_only_current_view_before_handoff(
    tmp_path, monkeypatch, stage, change,
):
    from desk_robot.mac_voice import MacVoice

    _set_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    webcam = change == "webcam"
    settings = _virtual_settings(tmp_path, vision_model="fixture-vision" if webcam else "")
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    ready, release = asyncio.Event(), asyncio.Event()
    visible = "The red keys are visible."
    sentence = visible if webcam else visible + " I cannot locate them relative to the laptop."
    if change == "unverified":
        sentence = "I can see a red key. I can't verify its location relative to the landmark."
    absent = "I cannot see the red keys now."
    historical = "You reported seeing the keys earlier."
    first = (
        "Repeat my report of seeing the keys earlier."
        if change == "historical" else "Are the red keys visible right now?"
    )
    fresh = "Look at the red keys again."
    commands, admitted_results, synthesized, acknowledgements = [], [], [], []
    wav = _make_wav()

    async def provider_reply(request):
        payload = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            synthesized.append(payload["input"])
            if stage == "synthesis" and len(synthesized) == 1:
                ready.set()
                await release.wait()
            return httpx.Response(200, content=wav)
        assert request.url.path == "/api/chat"
        msg = payload["messages"][-1]
        if "images" in msg:
            assert webcam
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "answer": visible, "visually_supported": True, "confidence": .95,
            })}})
        if msg["role"] == "tool":
            # The current local native Look transcript reports actual observed labels,
            # not the user's location hint or simulator truth.
            assert not webcam and msg["tool_name"] == "look"
            assert msg["content"].endswith("Positions relative to landmarks cannot be determined.")
            hit = msg["content"].startswith("red key.")
            if not hit:
                assert msg["content"].startswith("No matching items in view.")
            context = json.loads(payload["messages"][-3]["content"])
            assert "tool_results" not in context
            admitted_results.append(hit)
            reply = sentence if hit else absent
            if change == "unverified":
                reply = "I see a red key by the laptop. Let me check if there's another one."
        else:
            context = json.loads(msg["content"])
            if context["text"] == first and change == "historical":
                assert not context.get("tool_results")
                reply = historical
            elif not context.get("tool_results"):
                focus = "red keys" if webcam else "red keys by the laptop"
                return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                    "id": "red-keys", "function": {"name": "look", "arguments": {"focus": focus}},
                }]}})
            else:
                # Webcam uses the existing structured result instead of local desk exchange.
                row, = context["tool_results"]
                assert webcam and row["ok"] and row["data"]["source"] == "webcam"
                hit = bool(row["data"].get("description"))
                admitted_results.append(hit)
                reply = sentence if hit else absent
        if context["text"] == first and stage == "planner":
            ready.set()
            await release.wait()
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "action": "speak", "text": reply, "active_target": "red keys",
        })}})

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(provider_reply), trust_env=False) as model,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1", trust_env=False,
        ) as client,
    ):
        rt = app.state.runtime
        rid = "robot-01"
        speaker = rt.conversation.speaker
        rt.conversation.chat.client = speaker.client = model
        if webcam:
            rt.pet.scene.client = model

        def send(command):
            commands.append(command)
            if command["op"] != "play":
                return
            if stage == "after_take" and not ready.is_set():
                ready.set()
                return
            acknowledgements.append(asyncio.create_task(voice.event({
                "event": "ended", "id": command["id"], "played": True,
            })))

        voice = MacVoice(rt, send)
        voice.attach()
        path = f"/ui/api/pet/{rid}"
        page = (await client.get("/ui")).raise_for_status()
        csrf_token = page.text.split('name="desk-robot-csrf" content="')[1].split('"')[0]
        csrf = {"X-Desk-Robot-UI-CSRF": csrf_token}

        async def post(suffix, data):
            response = await client.post(path + suffix, headers=csrf, json=data)
            return response.raise_for_status().json()

        async def media_state():
            return (await client.get(path + "/state")).raise_for_status().json()["media"]

        await post("/desk/action", {"action": "reset", "scene": "default"})
        if webcam:
            selected = await post("/media/source", {"source": "webcam"})
            jpeg = rt.world_for(rid).render_pet_camera()
            await post("/media/frame", {
                "source": "webcam", "jpeg_base64": base64.b64encode(jpeg).decode("ascii"),
                "expected_epoch": selected["source_epoch"],
            })
        request = {"text": first, "event_id": "old-view"}
        pending = asyncio.create_task(post("/turn", request))
        try:
            await asyncio.wait_for(ready.wait(), 2)
            before = rt.virtual_media.latest_frame(rid)
            before_state = await media_state()
            assert before is not None and (admitted_results == [True] or change == "historical")
            if change in {"hide", "hide_reveal", "historical", "webcam"}:
                await post("/desk/action", {
                    "action": "set_occluded", "name": "red keys", "occluded": True,
                })
            if change in {"hide_reveal", "no_op"}:
                await post("/desk/action", {
                    "action": "set_occluded", "name": "red keys", "occluded": False,
                })
            if change == "move":
                await post("/desk/action", {
                    "action": "move_object", "name": "red keys", "x_mm": 150, "y_mm": 300,
                })
            if change == "nonvisual":
                await post("/desk/action", {"action": "set_wheel_stall", "stalled": True})
            after = rt.virtual_media.latest_frame(rid)
            after_state = await media_state()
            assert after_state["source_epoch"] == before_state["source_epoch"]
            assert after_state["mic_epoch"] == before_state["mic_epoch"]
            assert after_state["camera_available"] and after is not None
            changed = change in {"hide", "move", "historical"}
            if webcam:
                assert after is before
            elif change not in {"steady", "unverified"}:
                assert after is not before
                assert (after.jpeg_bytes != before.jpeg_bytes) is changed
                hits = await rt.coordinator.vision.detect(after.jpeg_bytes, "red keys")
                assert bool(hits) is not changed
            if stage == "after_take":
                clip, = [cmd for cmd in commands if cmd["op"] == "play"]
                assert speaker.last_playback_receipt_for(rid).status == "transmitted"
                await voice.event({"event": "ended", "id": clip["id"], "played": True})
            release.set()
            reply = await asyncio.wait_for(pending, 2)
            old_receipt = speaker.last_playback_receipt_for(rid)
            old_play = [cmd for cmd in commands if cmd["op"] == "play"]
            retired = change in {"hide", "move", "hide_reveal"}
            if retired:
                assert reply["action"] == "silence"
                assert not reply["text"] and not reply["tool_results"]
                assert len(old_play) == int(stage == "after_take")
                assert len(synthesized) == int(stage in {"synthesis", "after_take"})
                if stage == "after_take":
                    assert old_receipt.status == "completed" and old_receipt.confirmed
                    assert not any(cmd["op"] == "stop" for cmd in commands)
                elif stage == "synthesis":
                    assert old_receipt.status == "aborted" and not old_receipt.confirmed
                duplicate = await post("/turn", request)
                assert duplicate["action"] == "silence"
                assert not duplicate["text"] and not duplicate["tool_results"]
            else:
                assert reply["text"] == (historical if change == "historical" else sentence)
                assert len(old_play) == 1 and old_receipt.confirmed
            current = await post("/turn", {"text": fresh, "event_id": "fresh-view"})
            assert current["text"] == (absent if changed else sentence)
            assert admitted_results[-1] is not changed
            if change == "unverified":
                assert synthesized == [sentence, sentence]
            if not webcam:
                row, = current["tool_results"]
                assert row["data"]["target"] == "red keys"
                assert row["data"]["visible_matches"] == ([] if changed else ["red key"])
        finally:
            release.set()
            if not pending.done():
                pending.cancel()
            await asyncio.gather(pending, *acknowledgements, return_exceptions=True)
            await voice.close()


# --- Step 2.7: One-command desk-robot launch & scoped teardown ---


def test_launch_check_only_creates_private_secrets_and_degrades_cleanly(tmp_path, monkeypatch):
    settings = _virtual_settings(tmp_path)
    secrets_path = tmp_path / "local.env"
    args = cli._build_parser().parse_args([
        "--config", str(VIRTUAL_CONFIG),
        "launch",
        "--port", "0",  # Placeholder replaced below.
        "--memory-dir", str(tmp_path / "mem"),
        "--check-only",
        "--no-browser",
    ])
    # Pick a guaranteed free ephemeral port.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        args.port = sock.getsockname()[1]

    monkeypatch.setattr(cli, "_probe_local_http", lambda url, timeout_s=1.5: False)
    report = cli._launch_virtual_pet(args, settings, secrets_path)
    assert secrets_path.is_file()
    assert stat.S_IMODE(secrets_path.stat().st_mode) == 0o600
    assert report["model_status"] == "unavailable"
    assert report["speech_status"] == "unavailable"
    assert report["cloud_fallback"] is False
    assert report["motion_enabled"] is False


def test_launch_reports_occupied_port_without_traceback(tmp_path, monkeypatch):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        busy_port = blocker.getsockname()[1]
        proc = subprocess.run(
            [
                sys.executable, "-m", "desk_robot.cli",
                "--config", str(VIRTUAL_CONFIG),
                "--secrets", str(tmp_path / "local.env"),
                "launch",
                "--port", str(busy_port),
                "--memory-dir", str(tmp_path / "mem"),
                "--check-only",
                "--no-browser",
            ],
            capture_output=True,
            text=True,
            cwd=str(ROOT / "code"),
        )
        assert proc.returncode == 1
        assert "already in use" in proc.stderr
        assert "Traceback" not in proc.stderr


def test_launch_terminates_only_session_started_processes(tmp_path, monkeypatch):
    class FakeProc:
        def __init__(self):
            self.terminated = False

        def poll(self):
            return 0 if self.terminated else None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self.terminated = True

    already = FakeProc()
    started = FakeProc()
    cli._terminate_managed_procs([started])
    assert started.terminated is True
    assert already.terminated is False


@pytest.mark.parametrize(("enabled", "revoke"), [
    (False, None), (True, None), (True, False), (True, True),
])
async def test_desk_look_does_not_consume_or_replace_webcam(tmp_path, enabled, revoke):
    rid = "robot-01"
    settings = _virtual_settings(tmp_path, vision_model="mock-vlm" if revoke is not None else "")
    settings.camera_enabled = enabled
    settings.pet_autostart_enabled = False
    jpeg = _make_jpeg()
    question = "Describe the synthetic webcam frame."
    seen = []

    async def answer(prompt, frames):
        seen.append(prompt)
        if prompt == question:
            assert frames == [jpeg]
            if revoke:
                hub.set_camera_enabled(rid, False)
            return "Synthetic webcam description."
        assert len(frames) == 1 and frames[0] != jpeg
        return "Fresh rendered desk description."

    rt = Runtime(
        settings, chat=SimulatedChat(), speaker=SimulatedSpeaker(),
        scene=SimpleNamespace(answer=answer) if revoke is not None else None,
    )
    try:
        hub = rt.virtual_media
        webcam = None
        if enabled:
            hub.set_source(rid, "webcam")
            webcam = hub.ingest_frame(rid, jpeg, source="webcam")
        turn_state = rt.pet.turn_states[rid]
        if revoke is not None:
            turn_state.on_human_speech_onset()
            gen = turn_state.generation
            before = InteractionTurn(rid, gen, "human", question, is_directed=True)
            probe = ToolCall("webcam", "look", {"question": question}, gen)
            observed, = await build_active_tool_registry(rt.pet, rid).execute_batch(
                [probe], before, turn_state, endpoint_url=settings.model_endpoint_url,
            )
            assert seen == [question]
            if revoke:
                assert not observed.ok and observed.data == {}
                assert observed.status == "canceled"
                assert observed.error == "camera_consent_revoked_or_superseded"
                assert not hub.status(rid)["camera_enabled"]
                assert hub.latest_frame(rid) is None
                webcam = None
            else:
                assert observed.ok and observed.status == "observed"
                assert observed.data["source"] == "webcam"
                assert observed.data["description"] == "Synthetic webcam description."
                assert observed.data["source_epoch"] == webcam.source_epoch
                assert not observed.data["can_locate_on_virtual_desk"]
                assert hub.latest_frame(rid) is webcam
        turn_state.on_human_speech_onset()
        turn = InteractionTurn(
            rid, turn_state.generation, "human", "Check the game", is_directed=True,
        )
        registry = build_active_tool_registry(rt.pet, rid)
        call = ToolCall("game", "look", {"view": "virtual_desk", "focus": "red keys"},
                        turn_state.generation)
        result, = await registry.execute_batch(
            [call], turn, turn_state, endpoint_url=settings.model_endpoint_url,
        )
        assert result.ok and result.data["captured"] and result.data["detected"]
        assert result.data["source"] == "virtual_desk"
        assert result.data["can_locate_on_virtual_desk"]
        assert hub.latest_frame(rid) is webcam
        assert hub.status(rid)["latest_frame_source"] == ("webcam" if webcam is not None else None)
        if revoke is not None:
            assert len(seen) == 2
            assert result.data["description"] == "Fresh rendered desk description."
        if webcam is not None:
            assert not hub.can_locate_on_virtual_desk(rid, webcam)
        hub.set_camera_enabled(rid, False)
        with pytest.raises(PermissionError):
            hub.ingest_frame(rid, _make_jpeg(), source="webcam")
    finally:
        await rt.close()


@pytest.mark.parametrize("switch", ["camera_enabled", "mic_enabled"])
async def test_desk_during_pending_webcam_look(tmp_path, monkeypatch, switch):
    entered, release = asyncio.Event(), asyncio.Event()
    jpeg = _make_jpeg()
    rid = "robot-01"

    async def answer(prompt, frames):
        if frames == [jpeg]:
            entered.set()
            await release.wait()
            return "Webcam demonstration."
        return "Virtual scene."

    async with _open_input_permissions(tmp_path, monkeypatch, True, True) as (rt, client, op):
        headers = await _permission_ui_headers(client)
        monkeypatch.setattr(rt.pet.settings, "vision_model", "mock-vlm")
        monkeypatch.setattr(rt.pet, "scene", SimpleNamespace(answer=answer))
        hub = rt.virtual_media
        hub.set_source(rid, "webcam")
        frame = hub.ingest_frame(rid, jpeg, source="webcam")
        state = rt.pet.turn_states[rid]
        state.on_human_speech_onset()
        gen = state.generation
        turn = InteractionTurn(rid, gen, "human", "Compare both views.", is_directed=True)

        async def look(view):
            call = ToolCall(view, "look", {"view": view, "focus": "red keys"}, gen)
            result, = await build_active_tool_registry(rt.pet, rid).execute_batch(
                [call], turn, state, endpoint_url=rt.pet.settings.model_endpoint_url,
            )
            return result

        pending = asyncio.create_task(look("selected"))
        try:
            async with asyncio.timeout(5):
                await entered.wait()
                response = await client.post(
                    _PERMISSION_UI + "/permissions", headers=headers, json={switch: False},
                )
                assert response.status_code == 200
                media = (await _current_input_state(client, op))["media"]
                assert media[switch] is False
                desk = await look("virtual_desk")
                assert desk.ok and desk.data["source"] == "virtual_desk"
                assert desk.data["captured"] and desk.data["can_locate_on_virtual_desk"]
                assert media["source_epoch"] == frame.source_epoch + int(switch == "camera_enabled")
                assert desk.data["source_epoch"] == media["source_epoch"]
                assert not pending.done() and state.generation == gen
                release.set()
                result = await pending
        finally:
            release.set()
            if not pending.done():
                pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        if switch == "camera_enabled":
            assert media["mic_enabled"] and hub.latest_frame(rid) is None
            assert result.status == "canceled" and result.data == {}
            assert result.error == "camera_consent_revoked_or_superseded"
        else:
            assert media["camera_enabled"] and hub.latest_frame(rid) is frame
            assert result.ok and result.data["source"] == "webcam"
            assert result.data["description"] == "Webcam demonstration."


@pytest.mark.parametrize("same_tile", [False, True], ids=["moved", "same"])
async def test_new_visual_reminder_after_region_repeats(tmp_path, same_tile):
    import time

    from desk_robot.multimodal import CameraFrameHub
    from test_phase1_brain_reconciliation import _make_pet

    def frame(box=None):
        image = Image.new("RGB", (128, 96), "white")
        if box:
            image.paste((100, 0, 0), box)
        out = BytesIO()
        image.save(out, "JPEG", quality=94)
        return out.getvalue()

    blank = frame()
    left, right = frame((6, 6, 26, 26)), frame((102, 70, 122, 90))
    rid = "robot-01"
    ready, resume = asyncio.Event(), asyncio.Event()
    compared = []

    async def wait_frame(robot, after, *, timeout_s):
        ready.set()
        await resume.wait()
        resume.clear()

    async def compare(before, after):
        # Only the third transition has an eligible synthetic discovery.
        compared.append(after)
        if len(compared) == 3:
            return vision.SceneChange(
                "key", "The red keys are on the desk.", .97,
                sighting="discovery", subject="red keys",
            )
        return None

    async def silent(context, available_tools, *, turn_generation=0):
        return BrainDecision(action="silence", turn_generation=turn_generation)

    _, memory, heads, speaker, _, pet = _make_pet(tmp_path, chat=SimpleNamespace(decide=silent))
    hub = CameraFrameHub(list(heads))
    pet.scene = SimpleNamespace(compare=compare)
    pet.multimodal = SimpleNamespace(
        hub=hub, stream_owns_camera=lambda robot: True, wait_for_proactive_frame=wait_frame,
    )
    state = pet.states[rid]

    async def batch(*frames):
        ready.clear()
        for jpeg in frames:
            stamp = time.monotonic()
            frame_sent = hub.offer(rid, jpeg, stamp, source="proactive")
        resume.set()
        await asyncio.wait_for(ready.wait(), 3)
        assert state.last_error is None and state.last_scene_frame_at == stamp
        return frame_sent.jpeg

    state.enabled = True
    hub.begin_pet_observation(rid, time.monotonic())
    observer = asyncio.create_task(pet._observe(rid, state.generation))
    try:
        await asyncio.wait_for(ready.wait(), 3)
        first = await batch(blank, left, left)
        empty = await batch(blank, blank)
        assert compared == [first, empty] and not speaker.spoken
        item = memory.create_standing_intent(rid, "virtual", "red keys", "Pack the spare fob.")
        returned = left if same_tile else right
        latest = await batch(returned, returned)
        assert (latest == first) is same_tile
        tasks = list(pet._owned_task_meta)
        if pet._speech_task is not None:
            tasks.append(pet._speech_task)
        if tasks:
            await asyncio.wait_for(asyncio.gather(*tasks), 3)
        end = memory.get_standing_intent(item.id)
        assert len(compared) == 3, (
            len(compared), state.gate.last_is_recurring_nuisance, state.events, end.state,
        )
        assert compared[-1] == latest and state.events == 1
        assert end.state == "delivered" and end.delivery_count == 1
        assert speaker.spoken == [(rid, item.message)]
    finally:
        observer.cancel()
        await asyncio.gather(observer, return_exceptions=True)
        await pet.close()
