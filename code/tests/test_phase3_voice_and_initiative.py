"""Phase 3 voice turn correlation, playback receipts, face sync, and initiative tests."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import importlib.util
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from aiohttp import web
from desk_robot.api import create_app
from desk_robot.brain_arbiter import PRIORITY_HUMAN_SPEECH
from desk_robot.config import RobotConfig, Settings
from desk_robot.conversation import Conversation
from desk_robot.duplex_turn_arbiter import MicPreRollBuffer, OverlapDecisionArbiter, OverlapKey
from desk_robot.expression_policy import resolve_face_state, speech_envelope_level
from desk_robot.memory import MemoryStore
from desk_robot.multimodal import CameraFrameHub
from desk_robot.pet import PetController
from desk_robot.pet_brain import build_working_context
from desk_robot.proactive_brain import (
    PRIVATE_CONTEXT_KEYS,
    BrainDecision,
    InteractionTurn,
    redact_context_for_endpoint,
)
from desk_robot.simulator import (
    LocalVirtualSpeaker,
    SimulatedChat,
    SimulatedHead,
    SimulatedScene,
    SimulatedSpeaker,
)
from desk_robot.speech_adapters import KokoroHeadSpeaker
from desk_robot.streamed_ollama import join_spoken_segments, ollama_speech_segments
from desk_robot.vision import SceneChange
from standing_cue_fixture import match_stored_standing_cue

ROOT = Path(__file__).resolve().parents[2]
OVERLAY_DIR = ROOT / "code" / "laptop" / "server" / "overlay"


def _make_settings(tmp_path: Path, *, mode: str = "simulation") -> Settings:
    return Settings(
        mode=mode,
        virtual_interactive=(mode == "simulation"),
        memory_dir=tmp_path / "memory",
        trials_file=tmp_path / "trials.csv",
        model_endpoint_url="http://127.0.0.1:11434",
        model_name="qwen3:8b",
        model_api_format="ollama",
        kokoro_url="http://127.0.0.1:8880",
        voice_vision_tools_enabled=True,
        voice_memory_tools_enabled=True,
        robots=[
            RobotConfig(
                id="robot-01",
                name="Pip",
                persona="You are Pip, a curious desk companion.",
                token_env="DESK_ROBOT_HEAD_01_TOKEN",
                device_id="dev-01",
                motion_enabled=False,
                voice="af_heart",
            ),
        ],
    )


def _signed_voice_headers(
    robot_id: str,
    device_id: str,
    generation: int,
    raw_body: bytes,
    *,
    tool_token: str,
    speech_token: str,
    receipt_id: str,
) -> dict[str, str]:
    path = f"/v1/pet/{robot_id}/voice-turn"
    issued_us = time.monotonic_ns() // 1000
    body_sha = hashlib.sha256(raw_body).hexdigest()
    msg = json.dumps(
        [3, robot_id, device_id, "fixture-bridge-session", generation,
         "POST", path, "", body_sha, issued_us, receipt_id],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")
    sig = hmac.new(speech_token.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return {
        "Authorization": f"Bearer {tool_token}",
        "Content-Type": "application/json",
        "X-Desk-Robot-Tool-Receipt": "1",
        "X-Desk-Robot-Tool-Receipt-Id": receipt_id,
        "X-Desk-Robot-Tool-Receipt-At-Us": str(issued_us),
        "X-Desk-Robot-Tool-Receipt-Device": device_id,
        "X-Desk-Robot-Bridge-Session": "fixture-bridge-session",
        "X-Desk-Robot-Tool-Receipt-Generation": str(generation),
        "X-Desk-Robot-Tool-Receipt-Signature": sig,
    }


def _load_bridge():
    from desk_robot import realtime_omni_protocol as wire_protocol

    sys.modules.setdefault("desk_robot_omni_wire", wire_protocol)
    if str(OVERLAY_DIR) not in sys.path:
        sys.path.insert(0, str(OVERLAY_DIR))
    path = OVERLAY_DIR / "desk_robot_bridge.py"
    spec = importlib.util.spec_from_file_location("dr_bridge_p3", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_pet(tmp_path: Path, *, chat=None, speaker=None):
    settings = _make_settings(tmp_path)
    memory = MemoryStore(settings.memory_dir, ["robot-01"])
    heads = {"robot-01": SimulatedHead("robot-01")}
    spk = speaker if speaker is not None else SimulatedSpeaker(confirm_playback=True)
    conv = Conversation(settings, chat or SimulatedChat(), spk, memory=memory)
    pet = PetController(
        settings, heads=heads, scene=SimulatedScene(), conversation=conv, memory=memory,
    )
    pet.voice_monitor_ready = True
    return settings, memory, heads, spk, conv, pet


# --- Step 3.1: Stable event_id & retired session fence ---


async def test_turn_event_id_distinguishes_retry_from_repeated_phrase_and_fences_session(tmp_path):
    calls: list[str] = []

    class CountingChat:
        async def decide(self, context, tools, *, turn_generation=0):
            calls.append(str(context.get("text")))
            return BrainDecision(action="speak", text="Sure.", turn_generation=turn_generation)

    _, memory, _, _, _, pet = _make_pet(tmp_path, chat=CountingChat())
    try:
        t1 = InteractionTurn(
            "robot-01", 0, "human", "Check my desk",
            priority=PRIORITY_HUMAN_SPEECH, is_directed=True, source_event_id="evt_same_1",
        )
        t1_retry = InteractionTurn(
            "robot-01", 0, "human", "Check my desk",
            priority=PRIORITY_HUMAN_SPEECH, is_directed=True, source_event_id="evt_same_1",
        )
        t2_new = InteractionTurn(
            "robot-01", 0, "human", "Check my desk",
            priority=PRIORITY_HUMAN_SPEECH, is_directed=True, source_event_id="evt_diff_2",
        )
        await pet.run_brain_turn("robot-01", t1)
        await pet.run_brain_turn("robot-01", t1_retry)
        await pet.run_brain_turn("robot-01", t2_new)
        assert len(calls) == 2

        # Retired session_valid rejects before any model call or outcome write.
        t3_retired = InteractionTurn(
            "robot-01", 0, "human", "Stale session",
            priority=PRIORITY_HUMAN_SPEECH, is_directed=True,
            source_event_id="evt_stale_3", device_session_id="dev-01:1",
        )
        res = await pet.run_brain_turn("robot-01", t3_retired, session_valid=lambda: False)
        assert res.action == "silence"
        assert len(calls) == 2
        assert all(o.event_id != "evt_stale_3" for o in memory.list_outcomes("robot-01"))
    finally:
        await pet.close()


# --- Step 3.2: Bridge deterministic event_id forwarding ---


async def test_bridge_forward_unified_turn_sends_deterministic_event_id(monkeypatch):
    bridge = _load_bridge()
    seen: list[dict] = []

    async def handle_voice(request: web.Request):
        seen.append(await request.json())
        return web.json_response({"action": "speak", "text": "ok"})

    app = web.Application()
    app.router.add_post("/v1/pet/robot-01/voice-turn", handle_voice)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        for gen in (5, 5, 6):
            out = await bridge.forward_unified_turn(
                "robot-01",
                "Where are my keys?",
                device_id="dev-01",
                voice_turn_generation=gen,
                base_url=f"http://127.0.0.1:{port}",
                tool_token="t" * 40,
                signing_token="s" * 40,
            )
            assert out["action"] == "speak"
        assert len(seen) == 3
        assert seen[0]["event_id"] == seen[1]["event_id"]
        assert seen[1]["event_id"] != seen[2]["event_id"]
        assert seen[0]["event_id"].startswith("vx_")
    finally:
        await runner.cleanup()


# --- Step 3.3: Concurrent retry recovers in-flight turn without cancelling it ---


async def test_concurrent_retry_recovers_inflight_turn_without_duplicate_effect(tmp_path):
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    class SlowChat:
        async def decide(self, context, tools, *, turn_generation=0):
            nonlocal calls
            calls += 1
            started.set()
            await release.wait()
            return BrainDecision(
                action="speak", text="Recovered once.", turn_generation=turn_generation,
            )

    _, memory, _, _, _, pet = _make_pet(tmp_path, chat=SlowChat())
    try:
        turn = InteractionTurn(
            "robot-01", 0, "human", "Hello",
            priority=PRIORITY_HUMAN_SPEECH, is_directed=True,
            source_event_id="evt_inflight_1",
        )
        t1 = asyncio.create_task(pet.run_brain_turn("robot-01", turn))
        await started.wait()
        t2 = asyncio.create_task(pet.run_brain_turn("robot-01", turn))
        await asyncio.sleep(0)
        release.set()
        r1, r2 = await asyncio.gather(t1, t2)
        assert r1.text == "Recovered once."
        assert r2.text == "Recovered once."
        assert calls == 1
        ids = [o.event_id for o in memory.list_outcomes("robot-01")]
        assert ids.count("evt_inflight_1") == 1
    finally:
        await pet.close()


# --- Step 3.4: Overlap backchannel vs interrupt, pre-roll, listening face ---


async def test_overlap_arbiter_preroll_and_virtual_listening_face(tmp_path):
    arb = OverlapDecisionArbiter()
    k1 = OverlapKey("conn-1", "robot-01", 1, 1)
    assert arb.begin_overlap(k1, now=1.0) == "pending_overlap"
    state, committed = arb.resolve(k1, now=1.1, transcript="mm-hmm", robot_speaking=True)
    assert state == "backchannel" and committed is False

    k2 = OverlapKey("conn-1", "robot-01", 1, 2)
    arb.begin_overlap(k2, now=1.2)
    state2, committed2 = arb.resolve(
        k2, now=1.3, transcript="no, the red ones", robot_speaking=True,
    )
    assert state2 == "interrupt" and committed2 is True

    preroll = MicPreRollBuffer()
    preroll.stage_frame(
        b"\x01\x00" * 160,
        have_voice=False,
        captured_at=1.0,
        captured_continuous_at=1.0,
        seq=1,
        connection_id="conn-1",
        robot_id="robot-01",
        consent_epoch=0,
        now=1.0,
    )
    preroll.stage_frame(
        b"\x02\x00" * 160,
        have_voice=True,
        captured_at=1.02,
        captured_continuous_at=1.02,
        seq=2,
        connection_id="conn-1",
        robot_id="robot-01",
        consent_epoch=0,
        now=1.02,
    )
    assert preroll.commit_onset(
        1.02,
        now_continuous=1.02,
        connection_id="conn-1",
        robot_id="robot-01",
        consent_epoch=0,
    ) is True
    assert preroll.onset_committed is True

    _, _, heads, _, _, pet = _make_pet(tmp_path)
    try:
        await pet.interrupt("robot-01")
        assert heads["robot-01"].current_face == "listening"
    finally:
        await pet.close()


# --- Step 3.5: Streamed Ollama handles empty, literal, multiline, and truncation ---


async def test_ollama_stream_segments_safe_boundaries_and_truncation():
    async def good_lines():
        yield json.dumps({"message": {"role": "assistant", "content": ""}})
        yield json.dumps({"message": {"role": "assistant", "content": "Hello Mr. Pip! "}})
        yield json.dumps({"message": {"role": "assistant", "content": "Line one.\nLine two."}})
        yield json.dumps({
            "message": {"role": "assistant", "content": ""},
            "done": True,
            "done_reason": "stop",
        })

    segs = [s async for s in ollama_speech_segments(good_lines())]
    joined = join_spoken_segments(segs)
    assert "Hello Mr. Pip!" in joined
    assert "Line two." in joined

    async def truncated_lines():
        yield json.dumps({"message": {"role": "assistant", "content": "Half sentence"}})

    with pytest.raises(RuntimeError, match="without done marker"):
        _ = [s async for s in ollama_speech_segments(truncated_lines())]


# --- Step 3.6: Utterance-correlated PlaybackReceipt ---


async def test_local_virtual_speaker_utterance_correlation_and_muted_decline(tmp_path, caplog):
    settings = _make_settings(tmp_path)
    robot = settings.robots[0]
    spk = LocalVirtualSpeaker(settings, client=None)
    async with spk.session([robot]):
        assert not await spk.say(robot, "First", utterance_id="utt_A")
        assert not spk.last_playback_confirmed_for("robot-01", utterance_id="utt_A")
        assert not spk.finish_playback("robot-01", "utt_A", "session", True)
        spk.muted = True
        assert not await spk.say(robot, "Muted", utterance_id="utt_C")
        receipt = spk.last_playback_receipt_for("robot-01")
        assert receipt and receipt.status == "aborted" and not receipt.confirmed
        assert "Local voice synthesis unavailable" not in caplog.text


async def test_kokoro_interrupt_marks_active_utterance_aborted(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", "s" * 40)
    settings = _make_settings(tmp_path)
    robot = settings.robots[0]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v1/audio/speech"):
            return httpx.Response(200, content=b"RIFF\x24\x00\x00\x00WAVEfmt ")
        body = json.loads(request.content.decode("utf-8"))
        if request.url.path.endswith("/session"):
            return httpx.Response(200, json={
                "device_ids": [body["device_ids"][0]],
                "enabled": body["enabled"],
                "expires_in_seconds": 30 if body["enabled"] else 0,
                "lease_id": body["lease_id"],
                "passive": False,
            })
        if request.url.path.endswith("/interrupt"):
            return httpx.Response(200, json={
                "device_id": body["device_id"],
                "interrupted": True,
                "head_flush_requested": True,
            })
        return httpx.Response(200, json={
            "device_id": body["device_id"],
            "transmitted": True,
            "physical_playback_verified": False,
            "playback_confirmed": True,
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        spk = KokoroHeadSpeaker(settings, client)
        async with spk.session([robot]):
            await spk.say(robot, "Hi", utterance_id="utt_k1")
            # The bridge boolean has no utterance identity.
            assert spk.last_playback_confirmed_for("robot-01") is True
            assert spk.last_playback_confirmed_for("robot-01", utterance_id="utt_k1") is False
            assert spk.last_playback_receipt_for("robot-01").status == "transmitted"
            await spk.interrupt(robot)
            assert spk.last_playback_confirmed_for("robot-01") is False
            assert spk.last_playback_confirmed_for("robot-01", utterance_id="utt_k1") is False
            assert spk.last_playback_receipt_for("robot-01").status == "aborted"


async def test_standing_intent_requires_matching_utterance_confirmation(tmp_path):
    _, memory, _, spk, conv, pet = _make_pet(tmp_path)
    try:
        intent = memory.create_standing_intent(
            "robot-01", "observation", "red keys", "Grab your red keys.",
        )

        # Fake speaker confirms a DIFFERENT utterance ID -> must mark ambiguous, not delivered!
        async def wrong_utt(robot, text, **kwargs):
            await spk.say(robot, text, utterance_id="utt_wrong_prior")
            return True

        conv.say_proactive = wrong_utt  # type: ignore[method-assign]
        assert await match_stored_standing_cue(pet, "robot-01", "red keys on desk") == []
        assert memory.get_standing_intent(intent.id).state == "ambiguous"
    finally:
        await pet.close()


# --- Step 3.7: Face priority & speech envelope ---


def test_face_state_priority_and_speech_envelope_bounds():
    assert resolve_face_state("happy", speaking=True, listening=True, stopped=True) == "stopped"
    assert resolve_face_state("happy", speaking=True, listening=True, fault=True) == "stopped"
    assert resolve_face_state("happy", speaking=True, listening=True) == "listening"
    assert resolve_face_state("happy", speaking=True, quiet=True) == "speaking"
    assert resolve_face_state("happy", quiet=True) == "quiet"
    assert resolve_face_state("happy") == "happy"

    assert speech_envelope_level(b"") == 0.0
    loud = (16384).to_bytes(2, "little", signed=True) * 10
    assert speech_envelope_level(loud) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        speech_envelope_level(b"\x00")

    head = SimulatedHead("robot-01")
    assert head.set_speech_envelope(1.5) == 1.0
    assert head.set_speech_envelope(-0.2) == 0.0
    with pytest.raises(ValueError):
        head.set_speech_envelope(True)  # type: ignore[arg-type]


# --- Step 3.8: Distinct user taps preserved independently of speech cooldown ---


async def test_distinct_taps_reach_context_and_stay_private(tmp_path):
    _, _, _, _, _, pet = _make_pet(tmp_path)
    state = pet.states["robot-01"]
    state.enabled, state.generation = True, 1
    try:
        tap1 = SceneChange("touch_tap", "First deliberate tap", 1.0)
        tap2 = SceneChange("touch_tap", "Second deliberate tap", 1.0)
        pet._consider_speech("robot-01", tap1, 1)
        pet._consider_speech("robot-01", tap2, 1)
        assert len(state.recent_user_actions) == 2

        ctx = build_working_context(
            pet, "robot-01", role="human", text="What happened?", is_directed=True,
        )
        assert len(ctx["recent_user_actions"]) == 2
        assert "recent_user_actions" in PRIVATE_CONTEXT_KEYS
        fenced = redact_context_for_endpoint(ctx, endpoint_url="https://api.example.com/v1")
        assert "recent_user_actions" not in fenced
    finally:
        await pet.close()


# --- Step 3.9: Timed quiet persists across restart ---


def test_timed_quiet_persists_across_memory_reopen(tmp_path):
    settings = _make_settings(tmp_path)
    mem = MemoryStore(settings.memory_dir, ["robot-01"])
    spk = SimulatedSpeaker(confirm_playback=True)
    conv1 = Conversation(settings, SimulatedChat(), spk, memory=mem)
    now = time.time()
    conv1.set_timed_quiet(300.0, robot_id="robot-01")
    assert conv1.timed_quiet_active("robot-01", now_wall=now + 60.0) is True

    conv2 = Conversation(settings, SimulatedChat(), spk, memory=mem)
    assert conv2.timed_quiet_active("robot-01", now_wall=now + 60.0) is True
    assert conv2.timed_quiet_active("robot-01", now_wall=now + 305.0) is False


# --- Step 3.10: Complete unseeded voice correction replay ---


async def test_unseeded_voice_correction_discards_stale_lookup(tmp_path, monkeypatch):
    op, tool, speech = "o" * 40, "t" * 40, "s" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", op)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", tool)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", speech)
    settings = _make_settings(tmp_path)
    app = create_app(settings)
    first_started = asyncio.Event()
    release_first = asyncio.Event()

    class CorrectionChat:
        async def decide(self, context, tools, *, turn_generation=0):
            text = str(context.get("text", "")).lower()
            if "keys" in text:
                first_started.set()
                await release_first.wait()
                return BrainDecision(
                    action="speak",
                    text="Stale blue keys answer",
                    active_target="keys",
                    turn_generation=turn_generation,
                )
            return BrainDecision(
                action="speak",
                text="Checking the red keys now.",
                active_target="red keys",
                turn_generation=turn_generation,
            )

    seen_sessions: list[str | None] = []

    async with app.router.lifespan_context(app):
        rt = app.state.runtime
        voice_task = getattr(rt, "_voice_task", None)
        if voice_task is not None and not voice_task.done():
            voice_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await voice_task
        rt.conversation.chat = CorrectionChat()
        rt.pet.voice_monitor_ready = True

        orig_run = rt.pet.run_brain_turn

        async def _capture_session(rid, turn, **kwargs):
            seen_sessions.append(turn.device_session_id)
            return await orig_run(rid, turn, **kwargs)

        monkeypatch.setattr(rt.pet, "run_brain_turn", _capture_session)

        async def _noop_close() -> None:
            return None

        rt.multimodal = SimpleNamespace(
            _turn_epoch={"robot-01": 1},
            hub=CameraFrameHub(["robot-01"]),
            close=_noop_close,
        )
        rt._voice_turn_generations = {"robot-01": 1}
        rt.voice_events = SimpleNamespace(
            monitor_ready=True, _event_generation=1, bridge_session_id="fixture-bridge-session",
        )

        body1 = json.dumps(
            {"text": "Where are my keys?", "event_id": "vx_1"},
            separators=(",", ":"),
        ).encode("utf-8")
        h1 = _signed_voice_headers(
            "robot-01", "dev-01", 1, body1,
            tool_token=tool, speech_token=speech, receipt_id="11" * 16,
        )
        body2 = json.dumps(
            {"text": "The red ones", "event_id": "vx_2"},
            separators=(",", ":"),
        ).encode("utf-8")
        h2 = _signed_voice_headers(
            "robot-01", "dev-01", 2, body2,
            tool_token=tool, speech_token=speech, receipt_id="22" * 16,
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            t1 = asyncio.create_task(
                client.post("/v1/pet/robot-01/voice-turn", headers=h1, content=body1)
            )
            await first_started.wait()

            rt._voice_turn_generations["robot-01"] = 2
            r2 = await client.post("/v1/pet/robot-01/voice-turn", headers=h2, content=body2)
            assert r2.status_code == 200
            assert r2.json()["text"] == "Checking the red keys now."
            assert r2.json()["active_target"] == "red keys"

            release_first.set()
            r1 = await t1
            assert r1.status_code == 409
            assert rt.pet.turn_states["robot-01"].active_target == "red keys"
            assert seen_sessions == ["dev-01:1:1", "dev-01:1:2"]


@pytest.mark.parametrize("explicit", [False, True])
async def test_signed_omitted_target_keeps_original_source_through_forget(
    tmp_path, monkeypatch, explicit,
):
    operator, tool, speech = "o" * 40, "t" * 40, "s" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", operator)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", tool)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", speech)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    marker = "Source-linked cerulean motif 901"
    seen = []

    async def provider(request):
        assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
        messages = json.loads(request.content)["messages"]
        ctx = json.loads(next(m["content"] for m in reversed(messages) if m["role"] == "user"))
        seen.append(ctx)
        decision = {"action": "silence"}
        if ctx["text"] == "Create the project now.":
            decision["active_target"] = marker
            if not ctx.get("tool_results"):
                decision.update(action="tool", tool_calls=[{"name": "idea", "arguments": {
                    "op": "promote_project", "title": "Private study", "summary": marker,
                }}])
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as model,
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
                          trust_env=False) as client,
    ):
        rt = app.state.runtime
        voice_task = getattr(rt, "_voice_task", None)
        if voice_task is not None and not voice_task.done():
            voice_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await voice_task
        rt.conversation.chat.client = model
        rt.pet.voice_monitor_ready = True

        async def _noop_close():
            return None

        rt.multimodal = SimpleNamespace(
            _turn_epoch={"robot-01": 1}, hub=CameraFrameHub(["robot-01"]), close=_noop_close,
        )
        rt._voice_turn_generations = {"robot-01": 1}
        rt.voice_events = SimpleNamespace(monitor_ready=True, _event_generation=1)
        auth = {"Authorization": f"Bearer {operator}"}
        url = "/v1/pet/robot-01"
        a = await client.post(url + "/turn", headers=auth, json={
            "event_id": "typed-target-a", "text": "Create the project now.",
        })
        assert a.status_code == 200, a.text
        assert a.json()["active_target"] == marker
        assert rt.memory.list_projects("robot-01")[0].summary == marker
        payload = {"text": "Please continue silently.", "event_id": "signed-target-b"}
        if explicit:
            payload["active_target"] = marker
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        signed = _signed_voice_headers(
            "robot-01", "dev-01", 1, body,
            tool_token=tool, speech_token=speech, receipt_id="33" * 16,
        )
        b = await client.post(url + "/voice-turn", headers=signed, content=body)
        assert b.status_code == 200, b.text
        assert seen[-1]["active_target"] == b.json()["active_target"] == marker
        forgotten = await client.post(url + "/forget", headers=auth, json={
            "event_ids": ["typed-target-a"],
        })
        assert forgotten.status_code == 200 and forgotten.json()["projects_deleted"] == 1
        assert not rt.memory.list_projects("robot-01")
        follow = await client.post(url + "/turn", headers=auth, json={
            "event_id": "typed-fresh-followup", "text": "Where is it?",
        })
        assert follow.status_code == 200, follow.text
        expected = marker if explicit else None
        assert seen[-1]["active_target"] == follow.json()["active_target"] == expected


@pytest.mark.parametrize("typed_turn_active", [False, True])
async def test_late_sound_initiative_cannot_retire_a_directed_reminder_edit(
    tmp_path, monkeypatch, typed_turn_active,
):
    from desk_robot.config import load_settings
    from desk_robot.proactive_brain import ToolCall
    from desk_robot.runtime import Runtime

    token = "o" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", token)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = load_settings(
        ROOT / "code/config/virtual-pet.toml",
        overrides={"memory_dir": tmp_path / "memory"},
    )
    settings.pet_autostart_enabled = False
    observation_ready = asyncio.Event()
    release_observation = asyncio.Event()
    calls = []
    robot_id = "robot-01"
    updated_message = "Bring the green notebook."
    intent_id = None
    optional_task = None

    class Planner:
        async def decide(self, context, tools, *, turn_generation=0):
            calls.append(context["role"])
            if context["role"] == "observation" or context.get("tool_results"):
                return BrainDecision(action="silence", turn_generation=turn_generation)
            if typed_turn_active:
                release_observation.set()
                await asyncio.wait_for(asyncio.shield(optional_task), 4)
            return BrainDecision(
                action="tool",
                tool_calls=(ToolCall("edit", "remind", {
                    "op": "update", "intent_id": intent_id, "message": updated_message,
                }, turn_generation),),
                turn_generation=turn_generation,
            )

    runtime = await Runtime.create(settings, chat=Planner(), speaker=SimulatedSpeaker())
    original_load = runtime.pet._load_proactive_context

    async def hold_context(robot, change, **kwargs):
        gathered = await original_load(robot, change, **kwargs)
        if change.kind == "whistle":
            observation_ready.set()
            await asyncio.wait_for(release_observation.wait(), 5)
        return gathered

    monkeypatch.setattr(runtime.pet, "_load_proactive_context", hold_context)
    app = create_app(settings, runtime=runtime)
    path = "/v1/pet/robot-01"
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://127.0.0.1",
        headers={"Authorization": f"Bearer {token}"},
        trust_env=False,
    ) as client:
        assert (await client.post(path + "/start")).raise_for_status().json()["enabled"]
        state = runtime.pet.states[robot_id]
        async with asyncio.timeout(4):
            while state.last_safety_fault != "none" or state.last_safety_ready is not True:
                await asyncio.sleep(0)
        intent_id = (await client.post(path + "/reminders", json={
            "trigger_kind": "observation", "trigger_query": "closed umbrella",
            "message": "Bring the blue notebook.",
        })).raise_for_status().json()["id"]
        (await client.post(path + "/sound-event", json={
            "kind": "whistle", "description": "Operator reports a nearby whistle.",
        })).raise_for_status()
        try:
            await asyncio.wait_for(observation_ready.wait(), 4)
            optional_task = runtime.pet._speech_tasks[robot_id]
            if not typed_turn_active:
                release_observation.set()
                await asyncio.wait_for(asyncio.shield(optional_task), 4)
                assert calls == ["observation"]
            response = (await client.post(path + "/turn", json={
                "text": "Change the reminder to the green notebook.",
                "event_id": "notebook-edit",
            })).raise_for_status().json()
            assert any(
                receipt["name"] == "remind" and receipt["ok"] and receipt["data"]["updated"]
                for receipt in response["tool_results"]
            )
            assert runtime.memory.get_standing_intent(intent_id).message == updated_message
            assert calls.count("observation") == (0 if typed_turn_active else 1)
            assert not runtime.coordinator.has_motion_authority(robot_id)
            records = (await client.get(path + "/memories")).raise_for_status().json()["records"]
            assert any(row["kind"] == "whistle" for row in records)
        finally:
            release_observation.set()


@pytest.mark.parametrize("case", [
    "changed_planner", "changed_synth", "aba", "steady", "behind", "historical",
    "aftertake", "age", "camera", "mic", "quiet", "stop",
])
async def test_autonomous_sound_look_current_claim_retires_after_a_real_view_edit(
    tmp_path, monkeypatch, case,
):
    import base64
    import wave
    from io import BytesIO

    from desk_robot import pet as pet_module
    from desk_robot import pet_brain
    from desk_robot.config import load_settings
    from desk_robot.mac_voice import MacVoice

    rid = "robot-01"
    api = f"/v1/pet/{rid}"
    ui = f"/ui/api/pet/{rid}"
    cue = "Operator reports one nearby whistle by the red keys."
    look_reply = "A red key is visible."
    report_reply = "You reported a nearby whistle."
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "o" * 40)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = load_settings(
        ROOT / "code/config/virtual-pet.toml",
        overrides={"memory_dir": tmp_path / "memory"},
    )
    cfg.pet_autostart_enabled = False
    app = create_app(cfg)
    offset = 0.0
    original_clock = pet_module.continuous_monotonic

    def camera_clock():
        return original_clock() + offset

    monkeypatch.setattr(pet_module, "continuous_monotonic", camera_clock)
    monkeypatch.setattr(pet_brain, "continuous_monotonic", camera_clock)
    transferred_cases = {"aftertake", "age", "camera", "mic", "quiet", "stop"}
    revoked_cases = {"age", "camera", "quiet", "stop"}
    view_edits = {"changed_planner", "changed_synth", "aba", "behind", "historical", "aftertake"}
    held = asyncio.Event()
    release = asyncio.Event()
    played = asyncio.Queue()
    commands, seen, synths = [], [], []
    cue_rounds = []
    pcm = b"\x00\x10" * 320
    wav = BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(pcm)

    def planner(response):
        return httpx.Response(200, json={"message": {"content": json.dumps(response)}})

    async def service(request):
        payload = json.loads(request.content)
        if request.url.path == "/api/chat":
            messages = payload["messages"]
            context = json.loads(next(msg["content"] for msg in reversed(messages)
                                      if msg["role"] == "user"))
            tool_messages = [msg for msg in messages if msg["role"] == "tool"]
            if context["role"] != "observation" or cue not in context["text"]:
                return planner({"action": "silence"})
            cue_rounds.append(context["text"])
            if case == "historical":
                held.set()
                await asyncio.wait_for(release.wait(), 4)
                return planner({"action": "speak", "text": report_reply})
            if not tool_messages and not context.get("tool_results"):
                return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                    "id": "cue-look", "function": {
                        "name": "look", "arguments": {"focus": "red keys"},
                    },
                }]}})
            # Current actual local Ollama adapter transmits the real pixel
            # match as a separate native tool result, not JSON in the user hint.
            result, = tool_messages
            assert result["tool_name"] == "look"
            assert result["content"].startswith("red key.")
            assert "Positions relative to landmarks cannot be determined." in result["content"]
            seen.append(True)
            if case != "changed_synth":
                held.set()
                await asyncio.wait_for(release.wait(), 4)
            # Present claim derived from the real admitted current Look result;
            # no guessed source of whistle and no claim of physical action.
            return planner({"action": "speak", "text": look_reply})
        assert request.url.path == "/v1/audio/speech"
        synths.append(payload["input"])
        if case == "changed_synth":
            held.set()
            await asyncio.wait_for(release.wait(), 4)
        return httpx.Response(200, content=wav.getvalue())

    def sink(cmd):
        commands.append(cmd)
        if cmd["op"] == "play":
            played.put_nowait(cmd)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(service), trust_env=False) as provider,
        httpx.AsyncClient(transport=httpx.ASGITransport(app),
                          base_url="http://127.0.0.1",
                          headers={"Authorization": "Bearer " + "o" * 40},
                          trust_env=False) as operator,
    ):
        rt = app.state.runtime
        speaker = rt.conversation.speaker
        rt.conversation.chat.client = speaker.client = provider
        voice = MacVoice(rt, sink)
        voice.attach()
        page = (await operator.get("/ui")).raise_for_status().text
        csrf = page.split('name="desk-robot-csrf" content="')[1].split('"')[0]
        hdr = {"X-Desk-Robot-UI-CSRF": csrf}

        async def action(payload):
            return (await operator.post(ui + "/desk/action", headers=hdr,
                                        json=payload)).raise_for_status().json()

        origin = None
        waiter = None
        try:
            await action({"action": "set_wheel_stall", "stalled": False})
            await voice.event({"event": "mic", "status": "listening",
                               "epoch": rt.virtual_media.status(rid)["mic_epoch"]})
            (await operator.post(api + "/start")).raise_for_status()
            state = rt.pet.states[rid]
            async with asyncio.timeout(4):
                while state.last_safety_fault != "none" or state.last_safety_ready is not True:
                    await asyncio.sleep(0)
            sound = (await operator.post(api + "/sound-event", json={
                "kind": "whistle", "description": cue,
            })).raise_for_status().json()
            await asyncio.wait_for(held.wait(), 3)
            origin = rt.pet._speech_tasks[rid]
            before = rt.virtual_media.status(rid)
            old = rt.virtual_media.latest_frame(rid)
            assert old and bool(await rt.coordinator.vision.detect(old.jpeg_bytes, "red keys"))
            assert seen == ([] if case == "historical" else [True])
            clip = None
            if case in transferred_cases:
                release.set()
                clip = await asyncio.wait_for(played.get(), 2)
                assert speaker.last_playback_receipt_for(rid).status == "transmitted"
            if case in view_edits:
                await action({"action": "add_obstacle", "name": "obstacle",
                              "x_mm": 120 if case == "behind" else 420,
                              "y_mm": 260, "width_mm": 20, "height_mm": 80})
                if case == "aba":
                    obscured = rt.virtual_media.latest_frame(rid)
                    assert obscured and not await rt.coordinator.vision.detect(
                        obscured.jpeg_bytes, "red keys",
                    )
                    await action({"action": "remove_obstacle", "name": "obstacle"})
            elif case == "age":
                offset = rt.pet.max_observation_age + 0.25
            elif case in {"camera", "mic"}:
                (await operator.post(ui + "/permissions", headers=hdr,
                                     json={case + "_enabled": False})).raise_for_status()
            elif case in {"quiet", "stop"}:
                payload = {"quiet": True} if case == "quiet" else {}
                (await operator.post(ui + "/" + case, headers=hdr, json=payload)).raise_for_status()
            current = rt.virtual_media.latest_frame(rid)
            after = rt.virtual_media.status(rid)
            changed = case in {"changed_planner", "changed_synth", "historical", "aftertake"}
            if case == "camera":
                assert current is None and not after["camera_available"]
                assert after["source_epoch"] > before["source_epoch"]
            else:
                assert current and (current.jpeg_bytes != old.jpeg_bytes) is changed
                detection = await rt.coordinator.vision.detect(current.jpeg_bytes, "red keys")
                assert bool(detection) is not changed
                assert after["source_epoch"] == before["source_epoch"]
            if case == "mic":
                assert not after["mic_enabled"] and after["mic_epoch"] > before["mic_epoch"]
            else:
                assert after["mic_epoch"] == before["mic_epoch"]
            release.set()
            if case in transferred_cases:
                assert clip
                assert speaker.playback_key(rid) == (None if case in revoked_cases else clip["id"])
            else:
                waiter = asyncio.create_task(played.get())
                done, _ = await asyncio.wait({origin, waiter}, return_when=asyncio.FIRST_COMPLETED,
                                             timeout=4)
                assert done
                clip = waiter.result() if waiter in done else None
            if clip:
                assert base64.b64decode(clip["pcm"]) == pcm
                await voice.event({"event": "ended", "id": clip["id"], "played": True})
            settled = await asyncio.wait_for(asyncio.gather(origin, return_exceptions=True), 3)
            if case not in revoked_cases:
                assert not isinstance(settled[0], BaseException)
            records = (await operator.get(api + "/memories")).raise_for_status().json()["records"]
            assert any(row["kind"] == "whistle" and "nearby whistle" in row["summary"]
                       for row in records)
            assert not rt.coordinator.has_motion_authority(rid)
            assert len(cue_rounds) == (1 if case == "historical" else 2)
            if case in ("changed_planner", "changed_synth", "aba"):
                assert clip is None, (
                    case, synths, speaker.spoken, state.last_initiative_suppression,
                )
                assert not speaker.spoken
                assert synths == ([look_reply] if case == "changed_synth" else [])
                assert not any(row["kind"] == "own_utterance" and look_reply in row["summary"]
                               for row in records)
            elif case in revoked_cases:
                assert clip and not speaker.spoken
                assert not speaker.last_playback_confirmed_for(rid)
                assert any(c["op"] == "stop" and c["id"] == clip["id"] for c in commands)
            else:
                assert clip, (case, synths, state.last_initiative_suppression, sound)
                expected = report_reply if case == "historical" else look_reply
                assert synths == [expected]
                assert speaker.spoken[-1]["text"] == expected
                assert speaker.last_playback_confirmed_for(rid)
                if case in transferred_cases:
                    assert not any(c["op"] == "stop" and c["id"] == clip["id"] for c in commands)
                    assert speaker.last_playback_receipt_for(rid).status == "completed"
        finally:
            release.set()
            if waiter is not None and not waiter.done():
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
            if origin is not None and not origin.done():
                origin.cancel()
                await asyncio.gather(origin, return_exceptions=True)
            await voice.close()
