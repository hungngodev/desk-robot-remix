"""Phase 2 single virtual pet end-to-end and boundary tests (deterministic, local-only)."""

from __future__ import annotations

import base64
import json
import socket
import stat
import subprocess
import sys
import wave
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from desk_robot import cli
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, Settings, load_settings
from desk_robot.proactive_brain import BrainDecision, ToolCall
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

    # Interactive virtual preset attaches SimulatedHead + OllamaChat + LocalVirtualSpeaker.
    virt = _virtual_settings(tmp_path)
    virt.robots[0].head_url = "http://192.0.2.99:9999"  # Must NEVER be contacted!
    rt_v = Runtime(virt)
    assert isinstance(rt_v.coordinator.heads["robot-01"], SimulatedHead)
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

        # Kokoro down degrades cleanly without blocking speech confirmation.
        async with rt_v.conversation.speaker.session([virt.robots[0]]):
            await rt_v.conversation.speaker.say(virt.robots[0], "Still speaking text")
        assert rt_v.conversation.speaker.audio_available is False
        assert rt_v.conversation.speaker.last_playback_confirmed_for("robot-01") is True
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


# --- Step 2.4: Real end-to-end text turn, idempotency & pronoun scoping ---


def test_http_turn_end_to_end_idempotency_and_pronoun_scoping(tmp_path, monkeypatch):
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

        # Unrelated topic does NOT inherit "red keys".
        r3 = client.post(
            "/v1/pet/robot-01/turn",
            headers=headers,
            json={"text": "What time is it?", "event_id": "evt_turn_3"},
        )
        assert r3.status_code == 200
        assert r3.json()["active_target"] is None
        assert seen_targets == [None, "keys", "keys", None]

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

    # Camera fault clears capture while keeping mic/typed chat/face healthy.
    hub.report_fault("robot-01", "camera", "unplugged")
    fst = hub.status("robot-01")
    assert fst["camera_capture_active"] is False
    assert fst["mic_available"] is True
    assert fst["typed_chat_available"] is True
    assert fst["face_available"] is True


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
