"""Phase 7 whole-session virtual acceptance replay suite (S01-S15).

Exercises real production application entry points, routes, SQLite memory,
standing-intent CAS, TurnState/PetBrain cancellation, VirtualDeskWorld,
HonestDeskVision, VirtualDeskHead, DeviceSessionManager, and VirtualMcpHead
with deterministic clocks/seeds, zero hardware, zero network, zero credentials,
and zero paid APIs. Hardware qualification flags remain False throughout.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import re
import time
import wave
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import desk_robot.memory as memory_module
import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.aux import validate_aux
from desk_robot.brain_arbiter import PRIORITY_HUMAN_SPEECH
from desk_robot.config import RobotConfig, Settings
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.pet import PetController
from desk_robot.pet_brain import (
    build_working_context,
)
from desk_robot.proactive_brain import (
    BrainDecision,
    InteractionTurn,
    ToolCall,
)
from desk_robot.runtime import Runtime
from desk_robot.simulator import (
    LocalVirtualSpeaker,
    SimulatedChat,
    SimulatedHead,
    SimulatedScene,
    SimulatedSpeaker,
)
from desk_robot.spatial_pose import decode_pose
from desk_robot.speech_adapters import OllamaChat
from desk_robot.transport import HeadError
from desk_robot.virtual_desk import (
    DeskObstacle,
    DeviceSessionManager,
    HonestDeskVision,
    VirtualDeskClock,
    VirtualDeskHead,
    VirtualDeskWorld,
)
from desk_robot.virtual_mcp_head import VirtualMcpHead
from desk_robot.vision import SceneChange
from standing_cue_fixture import match_stored_standing_cue, seed_witness
from test_memory_tombstone_budget import read_fence

ROOT = Path(__file__).resolve().parents[2]
_VERIFY_SPEC = importlib.util.spec_from_file_location(
    "desk_robot_verify_p7", ROOT / "code/scripts/verify_system.py",
)
assert _VERIFY_SPEC and _VERIFY_SPEC.loader
verify_system = importlib.util.module_from_spec(_VERIFY_SPEC)
_VERIFY_SPEC.loader.exec_module(verify_system)


def _make_settings(
    tmp_path: Path,
    *,
    two_pets: bool = False,
    endpoint_url: str = "http://127.0.0.1:11434",
) -> Settings:
    robots = [
        RobotConfig(
            id="robot-01",
            name="Pip",
            persona="You are Pip, a curious and warm desk companion.",
            token_env="DESK_ROBOT_HEAD_01_TOKEN",
            device_id="dev-01",
            head_url="http://127.0.0.1:8081",
            motion_enabled=False,
            voice="af_heart",
        ),
    ]
    if two_pets:
        robots.append(
            RobotConfig(
                id="robot-02",
                name="Mochi",
                persona="You are Mochi, a calm and concise companion.",
                token_env="DESK_ROBOT_HEAD_02_TOKEN",
                device_id="dev-02",
                head_url="http://127.0.0.2:8082",
                motion_enabled=False,
                voice="am_adam",
            )
        )
    return Settings(
        mode="simulation",
        virtual_interactive=True,
        memory_dir=tmp_path / "memory",
        trials_file=tmp_path / "trials.csv",
        model_endpoint_url=endpoint_url,
        model_name="qwen3:8b",
        model_api_format="ollama",
        kokoro_url="http://127.0.0.1:8880",
        voice_vision_tools_enabled=True,
        voice_memory_tools_enabled=True,
        robots=robots,
    )


def _make_pet(
    tmp_path: Path,
    *,
    two_pets: bool = False,
    chat=None,
    speaker=None,
):
    settings = _make_settings(tmp_path, two_pets=two_pets)
    robot_ids = [r.id for r in settings.robots]
    memory = MemoryStore(settings.memory_dir, robot_ids)
    heads = {r.id: SimulatedHead(r.id) for r in settings.robots}
    spk = speaker if speaker is not None else SimulatedSpeaker(confirm_playback=True)
    conv = Conversation(settings, chat or SimulatedChat(), spk, memory=memory)
    pet = PetController(
        settings, heads=heads, scene=SimulatedScene(), conversation=conv, memory=memory,
    )
    pet.voice_monitor_ready = True
    return settings, memory, heads, spk, conv, pet


@asynccontextmanager
async def _open_app(app) -> AsyncIterator[tuple[object, httpx.AsyncClient]]:
    async with app.router.lifespan_context(app):
        rt = app.state.runtime
        voice_task = getattr(rt, "_voice_task", None)
        if voice_task is not None and not voice_task.done():
            voice_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await voice_task
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            yield rt, client


def _csrf_from_ui(html: str) -> str:
    match = re.search(r'name="desk-robot-csrf" content="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def _set_env_tokens(monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    op, tool = "o" * 40, "t" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", op)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", tool)
    return op, tool


@pytest.mark.parametrize("target", [0, 1])
async def test_profile_undo_cannot_reclaim_a_reused_name(tmp_path, monkeypatch, target):
    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path, two_pets=True)
    settings.pet_autostart_enabled = False
    async with _open_app(create_app(settings)) as (_, client):
        client.headers["Authorization"] = f"Bearer {token}"
        first, second = "/v1/pet/robot-01", "/v1/pet/robot-02"

        async def edit(pet, revision, name):
            return await client.post(pet + "/behavior", json={
                "expected_revision": revision, "name": name, "character": "Likes riddles.",
            })

        async def profiles():
            return [(await client.get(pet + "/profile")).json() for pet in (first, second)]

        if target:
            (await edit(first, 0, "Mèo")).raise_for_status()
        alias = "ME\u0300O" if target else "pIP"
        assert (await edit(second, 0, alias)).status_code == 422
        (await edit(first, target, "Bean")).raise_for_status()
        (await edit(second, 0, alias)).raise_for_status()
        before = await profiles()
        undo = first + "/behavior/undo"
        assert (await client.post(undo, json={"target_revision": target})).status_code == 422
        assert await profiles() == before
        (await edit(second, 1, "Dot")).raise_for_status()
        (await client.post(undo, json={"target_revision": target})).raise_for_status()
        assert [p["name"] for p in await profiles()] == ["Mèo" if target else "Pip", "Dot"]


async def test_profile_names_after_changed_defaults(tmp_path):
    settings = _make_settings(tmp_path, two_pets=True)
    memory = MemoryStore(settings.memory_dir, [robot.id for robot in settings.robots])
    memory.save_behavior_revision(
        "robot-01", 0, name="Bean", character="Likes tea.", preferences=(),
    )
    settings.robots[1].name = "bean"

    def restart():
        return PetController(
            settings, heads={}, scene=SimulatedScene(),
            conversation=Conversation(settings, SimulatedChat(), SimulatedSpeaker(), memory=memory),
            memory=memory,
        )

    with pytest.raises(ValueError, match="unique pet names"):
        await restart().close()
    settings.robots[1].name = "Dot"
    restarted = restart()
    assert [robot.name for robot in settings.robots] == ["Bean", "Dot"]
    await restarted.close()


async def test_profile_names_are_unique_across_concurrent_edits(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path, two_pets=True)
    settings.pet_autostart_enabled = False
    async with _open_app(create_app(settings)) as (_, client):
        client.headers["Authorization"] = f"Bearer {token}"
        replies = await asyncio.gather(*(
            client.post(f"/v1/pet/{robot.id}/behavior", json={
                "expected_revision": 0, "name": "Bean", "character": "Likes riddles.",
            }) for robot in settings.robots
        ))
        assert sorted(r.status_code for r in replies) == [200, 422]
        assert sum(r.name == "Bean" for r in settings.robots) == 1


# --- S01: Bootstrap, reopen, restart, single pet, Motion off ---


async def test_s01_bootstrap_restart_single_pet_and_motion_off(tmp_path, monkeypatch):
    op, _ = _set_env_tokens(monkeypatch)
    op_hdr = {"Authorization": f"Bearer {op}"}
    settings1 = _make_settings(tmp_path)
    app1 = create_app(settings1)

    async with _open_app(app1) as (rt1, client):
        pets = await client.get("/v1/pets", headers=op_hdr)
        assert pets.status_code == 200
        assert [p["robot_id"] for p in pets.json()["pets"]] == ["robot-01"]

        # Reopening /ui twice returns one pet with Motion off and no leaked operator token.
        p1 = await client.get("/ui")
        p2 = await client.get("/ui")
        assert p1.status_code == 200 and p2.status_code == 200
        assert op not in p1.text

        st = await client.get("/ui/api/pet/robot-01/state")
        assert st.status_code == 200
        body = st.json()
        assert body["motion_enabled"] is False
        assert body["motion_resets_on_restart"] is True
        assert "camera_enabled" in body["media"]
        assert "mic_enabled" in body["media"]

        # Save a character change and pretend Motion was turned on during the session.
        upd = await client.post(
            "/v1/pet/robot-01/behavior",
            headers=op_hdr,
            json={
                "expected_revision": 0,
                "character": "Playful explorer Pip",
                "preferences": ["concise answers"],
                "note": "s01-char",
            },
        )
        assert upd.status_code == 200
        settings1.robot("robot-01").motion_enabled = True
        assert rt1.memory.get_effective_behavior("robot-01", "fallback").character == (
            "Playful explorer Pip"
        )

    # Restart against the exact same memory_dir: character persists, Motion resets OFF.
    settings2 = _make_settings(tmp_path)
    app2 = create_app(settings2)
    async with _open_app(app2) as (rt2, client):
        await client.get("/ui")
        st2 = await client.get("/ui/api/pet/robot-01/state")
        assert st2.status_code == 200
        assert st2.json()["motion_enabled"] is False
        profile = await client.get("/v1/pet/robot-01/profile", headers=op_hdr)
        assert profile.status_code == 200
        assert profile.json()["character"] == "Playful explorer Pip"
        assert list(rt2.coordinator.heads.keys()) == ["robot-01"]


async def test_s01_motion_resets_when_missing_services_recover(
    tmp_path, monkeypatch, mock_http_network,
):
    from desk_robot.config import load_settings

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {token}"}
    rid = "robot-01"
    api, ui = f"/v1/pet/{rid}", f"/ui/api/pet/{rid}"
    character = "Curious about paper puzzles."

    async def boot(event):
        online = event == "recovered"
        settings = load_settings(
            ROOT / "code/config/virtual-pet.toml",
            overrides={
                "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
                "pet_autostart_enabled": False,
            },
        )
        speaker = SimulatedSpeaker(confirm_playback=True)
        calls = []

        def model(request):
            assert request.url.host == "127.0.0.1" and request.url.port == 11434
            calls.append((request.method, request.url.path))
            if request.url.path == "/api/status":
                assert request.method == "GET" and not request.content
                return httpx.Response(200, json={"cloud": {"disabled": True}})
            if request.url.path == "/api/tags":
                name = settings.model_name if online else "other-model"
                return httpx.Response(200, json={"models": [{"name": name}]})
            body = json.loads(request.content)
            assert body["model"] == settings.model_name == "qwen3:8b"
            prompt, = (m["content"] for m in body["messages"] if m["role"] == "system")
            if event == "initial":
                assert "Mèo" not in prompt and "concise answers" not in prompt
            else:
                assert "Mèo" in prompt and character in prompt and "concise answers" in prompt
                assert json.loads(body["messages"][1]["content"])["robot_id"] == rid
            if not online:
                return httpx.Response(404, json={"error": "Selected model missing"})
            reply = {"action": "speak", "text": "Back online."}
            return httpx.Response(200, json={"message": {"content": json.dumps(reply)}})

        async with mock_http_network(model):
            rt = await Runtime.create(settings, speaker=speaker)
            assert isinstance(rt.conversation.chat, OllamaChat)
            assert rt.conversation.chat.client is rt.client
            async with _open_app(create_app(settings, runtime=rt)) as (_, client):
                page = (await client.get("/ui")).raise_for_status()
                csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui(page.text)}
                state = (await client.get(ui + "/state")).raise_for_status().json()
                assert not state["motion_enabled"] and not settings.robot(rid).motion_enabled
                route = f"/v1/robots/{rid}/aux"
                if online:
                    healthy = (await client.get(route, headers=auth)).raise_for_status().json()
                    assert healthy["climate"]["valid"] is True
                monkeypatch.setattr(rt.coordinator.heads[rid], "aux_status", None)
                missing = (await client.get(route, headers=auth)).raise_for_status().json()
                assert missing["available"] is False
                assert await rt.conversation.chat.local_model_available() is online
                turn = await client.post(api + "/turn", headers=auth, json={
                    "event_id": event, "text": "Hello!",
                })
                assert calls == [
                    ("GET", "/api/tags"), ("GET", "/api/status"), ("POST", "/api/chat"),
                ]
                if online:
                    assert turn.raise_for_status().json()["text"] == "Back online."
                    assert speaker.spoken == [(rid, "Back online.")]
                    receipt = speaker.last_playback_receipt_for(rid)
                    assert receipt.status == "completed" and receipt.confirmed
                else:
                    assert turn.status_code == 503 and not speaker.spoken
                    assert speaker.last_playback_receipt_for(rid) is None
                    assert turn.json() == {"detail": "Model backend unavailable"}
                if event == "initial":
                    saved = await client.post(api + "/behavior", headers=auth, json={
                        "expected_revision": 0, "name": "Mèo", "character": character,
                        "preferences": ["concise answers"],
                    })
                    saved.raise_for_status()
                    grant = await client.post(ui + "/permissions", headers=csrf,
                                              json={"motion_enabled": True})
                    assert grant.raise_for_status().json()["motion_enabled"]
                    assert settings.robot(rid).motion_enabled
                profile = (await client.get(api + "/profile", headers=auth)).raise_for_status()
                stored = profile.json()
                assert stored["robot_id"] == rid and stored["character"] == character
                assert stored["preferences"] == ["concise answers"]
                pets = (await client.get("/v1/pets", headers=auth)).raise_for_status()
                pet, = pets.json()["pets"]
                assert (pet["name"], pet["revision"], pet["preferences_count"]) == ("Mèo", 1, 1)
                assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(rid)
                world = rt.coordinator.heads[rid].world
                assert not world.armed and not any(world.motor)
            assert rt.client.is_closed

    await boot("initial")
    await boot("still-offline")
    await boot("recovered")


# --- S02: Conversation barge-in correction & stale lookup discard ---


@pytest.mark.parametrize("occluded", [True, False])
@pytest.mark.parametrize("spoken", [True, False])
async def test_s02_conversation_barge_in_correction_and_stale_lookup_discard(
    tmp_path, occluded, spoken,
):
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    look_calls: list[str] = []

    class _BargeInChat:
        def __init__(self) -> None:
            self.n = 0

        async def decide(
            self, context, tools=(), *, turn_generation=0, images=None,
        ):
            self.n += 1
            text = str(context.get("text") or "")
            if "red ones" in text:
                if not context.get("tool_results"):
                    assert context["active_target"] == "keys"
                    return BrainDecision(
                        action="tool", active_target="red keys",
                        tool_calls=(ToolCall("corrected", "look", {}, turn_generation),),
                    )
                seen, = context["tool_results"]
                assert seen["ok"] and seen["data"]["target"] == "red keys"
                assert seen["data"]["source"] == "virtual_desk"
                return BrainDecision(
                    action="speak", active_target="red keys",
                    text=("Red keys visible." if seen["data"]["detected"]
                          else "No red keys in view."),
                )
            if not context.get("tool_results"):
                return BrainDecision(
                    action="tool",
                    text="",
                    mood="thinking",
                    active_target="keys",
                    tool_calls=(ToolCall("lk_old", "look", {"focus": "keys"}, turn_generation),),
                )
            return BrainDecision(
                action="speak",
                text="STALE_KEYS_REPLY",
                mood="neutral",
                active_target="keys",
            )

    settings = _make_settings(tmp_path)
    spk = SimulatedSpeaker(confirm_playback=True)
    def native(request):
        messages = json.loads(request.content)["messages"]
        reply = messages[-1]
        if reply["role"] == "user":
            context = json.loads(reply["content"])
            corrected = "red ones" in context["text"]
            if corrected:
                assert context["active_target"] == "keys"
            focus = "red keys" if corrected else "keys"
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "function": {"name": "look", "arguments": {"focus": focus}},
            }]}})
        assert reply["role"] == "tool" and reply["tool_name"] == "look"
        assert "laptop" not in reply["content"] and "blue key" not in reply["content"]
        assert ("red key" in reply["content"]) is not occluded
        assert ("No matching items" in reply["content"]) is occluded
        text = "No red keys in view." if occluded else "Red keys visible."
        return httpx.Response(200, json={"message": {"content": text}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(native))
    chat = OllamaChat(settings, client) if spoken else _BargeInChat()
    rt = Runtime(settings, chat=chat, speaker=spk)
    pet = rt.pet
    rt.world_for("robot-01").set_occluded("red keys", occluded)
    try:
        orig_build = pet._build_active_tool_registry

        def _gated_build(robot_id: str, *, proactive=None, state_bag=None):
            reg = orig_build(robot_id, proactive=proactive, state_bag=state_bag)
            orig_look = reg._handlers["look"]

            async def _slow_look(call, turn):
                look_calls.append(str(call.arguments.get("focus")))
                if len(look_calls) == 1:
                    first_started.set()
                    await release_first.wait()
                return await orig_look(call, turn)

            reg._handlers["look"] = _slow_look
            return reg

        pet._build_active_tool_registry = _gated_build

        t1 = InteractionTurn(
            "robot-01", 0, "human", "Where are my keys?",
            priority=PRIORITY_HUMAN_SPEECH, is_directed=True, source_event_id="ev_s02_1",
        )
        task1 = asyncio.create_task(pet.run_brain_turn("robot-01", t1))
        await asyncio.wait_for(first_started.wait(), timeout=2.0)
        first_generation = pet.turn_states["robot-01"].generation

        # Human interrupts with the correction before the first lookup finishes.
        if spoken:
            await pet.interrupt("robot-01")
        gen = pet.turn_states["robot-01"].generation if spoken else 0
        t2 = InteractionTurn(
            "robot-01", gen, "human", "I mean the red ones by the laptop.",
            priority=PRIORITY_HUMAN_SPEECH, is_directed=True, source_event_id="ev_s02_2",
        )
        d2 = await pet.run_brain_turn("robot-01", t2)
        assert d2.active_target == "red keys"
        assert d2.text == ("No red keys in view." if occluded else "Red keys visible.")

        # Release the stale lookup last: it must NOT overwrite target or emit stale speech.
        release_first.set()
        d1 = await asyncio.wait_for(task1, timeout=2.0)
        assert d1.action == "silence" and not d1.text and not d1.tool_results
        assert d1.turn_generation == first_generation < d2.turn_generation
        assert d1.active_target is None
        replay = await pet.run_brain_turn("robot-01", t1)
        assert replay == d1
        assert pet.turn_states["robot-01"].active_target == "red keys"
        assert all("STALE_KEYS_REPLY" not in line for _, line in spk.spoken)
        assert look_calls == ["keys", "red keys"]
    finally:
        release_first.set()
        await client.aclose()
        await rt.close()


# --- S03: Agency, contrasting characters, day-15 project return, error != silence ---


async def test_s03_agency_day15_project_survival_and_error_vs_silence(tmp_path):
    base_now = 1_700_000_000.0
    settings, memory, _, _, _, pet = _make_pet(tmp_path)
    try:
        # Unfinished idea + week-long block game project.
        idea = memory.save_idea(
            "robot-01", "Try hiding the blue block under the coaster",
            context_tags=("game", "block"), ttl_s=48 * 3600.0,
            reconsider_at=base_now + 3600.0, source_event_id="ev_s03_idea", now=base_now,
        )
        proj = memory.create_project(
            "robot-01", "Block guessing game", "Take turns moving one block",
            last_verified_step="Round 1 complete", next_experiment="Try red coaster",
            source_event_id="ev_s03_proj", now=base_now,
        )
        memory.record_outcome(
            "robot-01", revision=0, event_id="ev_s03_old_out",
            cue="old round cue", chosen_action="speak", outcome="spoken", now=base_now,
        )

        # Advance 15 days and expire 7-day outcomes: project MUST survive in working context.
        day15 = base_now + 15 * 86_400.0
        memory.prune_old_outcomes("robot-01", now=day15)
        assert memory.list_outcomes("robot-01", since_days=7.0, now=day15) == []
        assert memory.get_project("robot-01", proj.id) is not None
        assert idea.id

        ctx = build_working_context(
            pet, "robot-01", role="human", text="want to play?", is_directed=True,
        )
        assert any(p["id"] == proj.id for p in ctx["active_projects"])

        # Advisory deep_focus never hard-vetoes context generation.
        pet.states["robot-01"].deep_focus = True
        ctx_focus = build_working_context(
            pet, "robot-01", role="human", text="hi", is_directed=True,
        )
        assert ctx_focus["deep_focus"] is True
        assert ctx_focus["active_projects"]

        # Voluntary wait is legitimate; a bridge/model failure is NOT disguised as wait.
        class _WaitChat:
            async def decide(self, context, tools=(), *, turn_generation=0, images=None):
                return BrainDecision(action="wait", text="", mood="neutral")

        pet.conversation.chat = _WaitChat()
        wait_dec = await pet.run_brain_turn(
            "robot-01",
            InteractionTurn("robot-01", 0, "initiative", "quiet desk", is_directed=False),
        )
        assert wait_dec.action == "wait"

        class _BrokenChat:
            async def decide(self, context, tools=(), *, turn_generation=0, images=None):
                raise RuntimeError("local ollama connection refused")

        pet.conversation.chat = _BrokenChat()
        with pytest.raises(RuntimeError, match="refused"):
            await pet.run_brain_turn(
                "robot-01",
                InteractionTurn("robot-01", 0, "initiative", "quiet desk", is_directed=False),
            )
    finally:
        await pet.close()


# --- S04: Hard interruptions (Quiet persistence, Mic Mute, Motion Off, STOP) ---


async def test_s04_hard_interruptions_quiet_mute_motion_off_and_stop(tmp_path, monkeypatch):
    _set_env_tokens(monkeypatch)
    app = create_app(_make_settings(tmp_path))

    async with _open_app(app) as (rt, client):
        page = await client.get("/ui")
        csrf = _csrf_from_ui(page.text)
        hdr = {"X-Desk-Robot-UI-CSRF": csrf}

        # Timed Quiet persists across restart.
        expiry = rt.conversation.set_timed_quiet(300.0, robot_id="robot-01", event_id="ev_q_1")
        assert expiry > time.time()
        assert rt.pet.is_quiet("robot-01") is True

        # Mic Mute blocks new audio contribution.
        perm = await client.post(
            "/ui/api/pet/robot-01/permissions",
            headers=hdr,
            json={"mic_enabled": False, "motion_enabled": False},
        )
        assert perm.status_code == 200
        assert rt.settings.mic_enabled is False
        assert rt.settings.robot("robot-01").motion_enabled is False

        # STOP cancels promptly even if the chat model hangs indefinitely.
        hang_started = asyncio.Event()

        class _HangingChat:
            async def decide(self, context, tools=(), *, turn_generation=0, images=None):
                hang_started.set()
                await asyncio.Event().wait()

        rt.conversation.chat = _HangingChat()
        hanging = asyncio.create_task(
            rt.pet.run_brain_turn(
                "robot-01",
                InteractionTurn("robot-01", 0, "human", "tell a long story", is_directed=True),
            )
        )
        # Register as the pet's active owned speech task so STOP cancels it immediately.
        rt.pet._speech_tasks["robot-01"] = hanging
        await asyncio.wait_for(hang_started.wait(), timeout=2.0)

        t0 = time.monotonic()
        stop_resp = await client.post("/ui/api/pet/robot-01/stop", headers=hdr)
        assert stop_resp.status_code == 200
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(hanging, timeout=1.0)
        assert hanging.cancelled()
        assert rt.pet.states["robot-01"].enabled is False
        assert time.monotonic() - t0 < 1.0

    # Fresh app against same memory_dir preserves timed Quiet deadline.
    app2 = create_app(_make_settings(tmp_path))
    async with _open_app(app2) as (rt2, _):
        assert rt2.conversation.timed_quiet_active("robot-01") is True
        assert rt2.pet.is_quiet("robot-01") is True


@pytest.mark.parametrize("entry", ["browser", "operator", "explicit"])
async def test_typed_explicit_quiet_survives_restart_without_model_or_peer_effect(
    tmp_path, monkeypatch, entry,
):
    import desk_robot.conversation as conversation_module
    from desk_robot.spoken_requests import parse_timed_quiet_duration_s

    op, _ = _set_env_tokens(monkeypatch)
    rid, peer = "robot-01", "robot-02"
    request = "Please be quiet for five minutes"
    assert parse_timed_quiet_duration_s(request, robot_name="Pip") == 300.0
    started = time.time()
    clock = SimpleNamespace(wall=started)
    monkeypatch.setattr(
        conversation_module, "time",
        SimpleNamespace(time=lambda: clock.wall, monotonic=time.monotonic),
    )
    calls = []
    answer = "I can respond to the current cue."
    auth = {"Authorization": f"Bearer {op}"}
    base = f"/v1/pet/{rid}"
    controls = (
        ('"Please be quiet for five minutes"', "human", True),
        ("Hey Pip, be quiet for five minutes?", "human", True),
        ("Hey Pip, be quiet for five minutes.", "human", True),
        ("Please be quiet for five minutes", "observation", False),
    )

    async def model(http_request):
        context = json.loads(json.loads(http_request.content)["messages"][-1]["content"])
        text = context["text"]
        calls.append(text)
        decision = (
            {"action": "silence", "text": ""} if text in {item[0] for item in controls}
            else {"action": "speak", "text": answer}
        )
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    def make_settings():
        settings = _make_settings(tmp_path, two_pets=True)
        settings.pet_autostart_enabled = False
        return settings

    async def typed(client, event_id, text):
        if entry == "browser":
            csrf = _csrf_from_ui((await client.get("/ui")).text)
            return await client.post(
                f"/ui/api/pet/{rid}/turn", headers={"X-Desk-Robot-UI-CSRF": csrf},
                json={"event_id": event_id, "text": text},
            )
        return await client.post(
            f"{base}/turn", headers=auth, json={"event_id": event_id, "text": text},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local:
        settings = make_settings()
        speaker = SimulatedSpeaker()
        runtime = await Runtime.create(settings, chat=OllamaChat(settings, local), speaker=speaker)
        async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
            if entry == "explicit":
                response = await client.post(
                    f"{base}/timed-quiet", headers=auth, json={"duration_s": 300},
                )
                assert response.status_code == 200
                assert response.json()["timed_quiet_until"] == started + 300
            else:
                response = await typed(client, "quiet-request", request)
                assert response.status_code == 200, response.text
                assert response.json()["action"] == "silence" and not response.json()["text"]
            assert not calls and not speaker.spoken
            assert rt.conversation.timed_quiet_active(rid)
            assert not rt.conversation.timed_quiet_active(peer)
            quiet_file = settings.memory_dir / "timed_quiet.json"
            saved = json.loads(quiet_file.read_text())["by_robot"]
            assert set(saved) == {rid} and saved[rid]["until_wall"] == started + 300

            # Quotes, questions, other-pet addresses and observations are
            # normal reasoning inputs, not permission/state changes.
            for index, (text, role, directed) in enumerate(controls):
                control = await client.post(f"/v1/pet/{peer}/turn", headers=auth, json={
                    "event_id": f"quiet-control-{index}", "text": text,
                    "role": role, "is_directed": directed,
                })
                assert control.status_code == 200, control.text
                assert not rt.conversation.timed_quiet_active(peer)
            assert calls == [item[0] for item in controls]
            assert json.loads(quiet_file.read_text())["by_robot"] == saved

        clock.wall = started + 60
        settings = make_settings()
        new_speaker = SimulatedSpeaker()
        runtime = await Runtime.create(
            settings, chat=OllamaChat(settings, local), speaker=new_speaker,
        )
        async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
            assert rt.conversation.timed_quiet_active(rid)
            assert not rt.conversation.timed_quiet_active(peer)
            assert rt.pet.status(rid)["manual_quiet"] is False
            expiry = started + 300
            call_count = len(calls)
            if entry != "explicit":
                duplicate = await typed(client, "quiet-request", request)
                assert duplicate.status_code == 200 and duplicate.json()["action"] == "silence"
                assert json.loads(quiet_file.read_text())["by_robot"][rid]["until_wall"] == expiry
                shorter = await typed(client, "shorter", "Please be quiet for thirty seconds")
                assert shorter.status_code == 200
                assert json.loads(quiet_file.read_text())["by_robot"][rid]["until_wall"] == expiry
                longer = await typed(client, "longer", "Please be quiet for six minutes")
                assert longer.status_code == 200
                expiry = started + 420
                assert json.loads(quiet_file.read_text())["by_robot"][rid]["until_wall"] == expiry
            assert len(calls) == call_count and not new_speaker.spoken

            async def observation(event_id):
                return await client.post(f"{base}/turn", headers=auth, json={
                    "event_id": event_id, "text": "A current desk observation.",
                    "role": "observation", "is_directed": False, "priority": 3,
                })

            during = await observation("during-quiet")
            assert during.status_code == 200 and during.json()["action"] == "silence"
            assert len(calls) == call_count and not new_speaker.spoken
            resume = await client.post(f"{base}/quiet", headers=auth, json={"quiet": False})
            assert resume.status_code == 200 and rt.conversation.timed_quiet_active(rid)
            direct = await typed(client, "direct-during-quiet", "Please answer me now.")
            assert direct.status_code == 200 and not new_speaker.spoken
            before_expiry = len(calls)
            clock.wall = expiry + 1
            expired = await observation("after-expiry")
            assert expired.status_code == 200 and expired.json()["action"] == "speak"
            assert len(calls) == before_expiry + 1
            assert new_speaker.spoken == [(rid, answer)]
            assert not rt.conversation.timed_quiet_active(rid)


async def test_typed_quiet_retires_committed_timer_after_caller_cancellation(tmp_path, monkeypatch):
    import desk_robot.conversation as conversation_module

    op, _ = _set_env_tokens(monkeypatch)
    auth = {"Authorization": f"Bearer {op}"}
    rid = "robot-01"
    base = f"/v1/pet/{rid}"
    clock = SimpleNamespace(wall=time.time())
    started = clock.wall
    monkeypatch.setattr(
        conversation_module, "time",
        SimpleNamespace(time=lambda: clock.wall, monotonic=time.monotonic),
    )
    old_entered = asyncio.Event()
    old_cancelled = asyncio.Event()
    release_old = asyncio.Event()
    baseline_touch = asyncio.Event()
    planner_calls = []

    class TouchHead(SimulatedHead):
        count = 0

        async def status(self):
            status = await super().status()
            status["touch"] = {"active": False, "count": self.count}
            baseline_touch.set()
            return status

    class TouchPlanner(SimulatedChat):
        async def decide(self, context, tools=(), *, turn_generation=0, images=None):
            planner_calls.append(context["text"])
            if context["role"] == "observation":
                return BrainDecision(
                    action="speak", text="Hello, I noticed a touch.",
                    turn_generation=turn_generation,
                )
            return BrainDecision(action="silence", turn_generation=turn_generation)

    class HeldSpeaker(SimulatedSpeaker):
        async def say(self, robot, text, *, permission_check=None, utterance_id=None):
            assert permission_check is not None and permission_check()
            old_entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                old_cancelled.set()
                await release_old.wait()
                raise

    settings = _make_settings(tmp_path)
    settings.virtual_interactive = False
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    head = TouchHead(rid)
    speaker = HeldSpeaker()
    runtime = await Runtime.create(
        settings, heads={rid: head}, chat=TouchPlanner(), speaker=speaker,
    )
    async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
        rt.pet.touch_interval = .01
        rt.pet.voice_monitor_ready = True
        assert (await client.post(f"{base}/start", headers=auth)).status_code == 200
        await asyncio.wait_for(baseline_touch.wait(), 2)
        # Let the actual body reader consume the baseline before the new edge.
        async def consumed_touch_baseline():
            while rt.pet.states[rid].last_touch_count != 0:
                await asyncio.sleep(.01)

        await asyncio.wait_for(consumed_touch_baseline(), 2)
        head.count = 1
        await asyncio.wait_for(old_entered.wait(), 5)
        old_owner = rt.pet._speech_tasks[rid]
        assert old_owner is not None

        async def ask(event_id):
            return await client.post(
                f"{base}/turn", headers=auth,
                json={"event_id": event_id, "text": "Please be quiet for five minutes"},
            )

        owner = asyncio.create_task(ask("quiet-effect"))
        try:
            await asyncio.wait_for(old_cancelled.wait(), 2)
            quiet_file = settings.memory_dir / "timed_quiet.json"
            deadline = json.loads(quiet_file.read_text())["by_robot"][rid]["until_wall"]
            assert deadline == started + 300
            assert not owner.done() and rt.conversation.timed_quiet_active(rid)
            owner.cancel()
            with pytest.raises(asyncio.CancelledError):
                await owner
            release_old.set()
            await asyncio.gather(old_owner, return_exceptions=True)
            assert not speaker.spoken

            # Natural expiry, same process and no completed-cache eviction.
            clock.wall = started + 301
            assert not rt.conversation.timed_quiet_active(rid)
            before = len(planner_calls)
            retry = await ask("quiet-effect")
            assert (retry.status_code, rt.conversation.timed_quiet_active(rid)) == (503, False)
            assert retry.json() == {
                "detail": "Pet brain turn unavailable",
            }
            fresh = await ask("fresh-quiet-effect")
            assert fresh.status_code == 200 and fresh.json()["action"] == "silence"
            new_deadline = json.loads(quiet_file.read_text())["by_robot"][rid]["until_wall"]
            assert new_deadline == clock.wall + 300
            assert len(planner_calls) == before
            assert not speaker.spoken
        finally:
            release_old.set()
            if not owner.done():
                owner.cancel()
                await asyncio.gather(owner, return_exceptions=True)



# --- S05: Memory lifetimes, single-outcome feedback, habit reset, scoped review ---


async def test_s05_memory_lifetimes_feedback_habit_reset_and_scoped_review(tmp_path, monkeypatch):
    op, tool = _set_env_tokens(monkeypatch)
    op_hdr = {"Authorization": f"Bearer {op}"}
    tool_hdr = {"Authorization": f"Bearer {tool}"}
    now = time.time()
    app = create_app(_make_settings(tmp_path))

    async with _open_app(app) as (rt, client):
        mem: MemoryStore = rt.memory
        rev1 = mem.save_behavior_revision(
            "robot-01", 0, character="Cheerful Pip", preferences=("warm tone",), note="s05",
        )
        exam = mem.save_idea(
            "robot-01", "Ask how the math exam went", ttl_s=48 * 3600.0,
            reconsider_at=now + 3600.0, source_event_id="ev_s05_exam", now=now,
        )
        rem = mem.create_standing_intent(
            "robot-01", "observation", "keys", "Grab keys before leaving",
            source_event_id="ev_s05_rem", scope="private", now=now,
        )
        mem.remember(
            "robot-01", "ev_s05_fact", "Keys belong in tray 2",
            kind="user_fact", source_robot="robot-01", witnessed=True,
        )
        out1 = mem.record_outcome(
            "robot-01", revision=rev1.revision, event_id="ev_s05_o",
            cue="outcome_one_cue", chosen_action="speak", outcome="spoken_confirmed", now=now,
        )
        out2 = mem.record_outcome(
            "robot-01", revision=rev1.revision, event_id="ev_s05_o",
            cue="outcome_two_cue", chosen_action="express", outcome="displayed", now=now,
        )
        for i in range(6):
            mem.remember(
                "robot-01", f"ev_s05_noise_{i}", f"Desk note number {i}",
                kind="observation", source_robot="robot-01", witnessed=True,
            )

        # Single-outcome feedback leaves out2 untouched.
        fb = await client.post(
            "/v1/pet/robot-01/feedback",
            headers=op_hdr,
            json={"event_id": "ev_s05_o", "outcome_id": out1.id, "feedback": "helpful"},
        )
        assert fb.status_code == 200 and fb.json()["updated"] == 1
        assert mem.get_outcome("robot-01", out1.id).feedback == "helpful"
        assert mem.get_outcome("robot-01", out2.id).feedback is None

        # Habit reset leaves character profile intact.
        mem.reset_habits("robot-01")
        assert mem.get_effective_behavior("robot-01", "fallback").character == "Cheerful Pip"
        assert mem.get_standing_intent(rem.id).state == "armed"
        assert exam.id

        # Record a newer private interaction and ensure scoped review exposes ONLY out1.
        mem.remember(
            "robot-01", "ev_s05_private_later", "ULTRA_PRIVATE_LATER_NOTE",
            kind="user_fact", source_robot="robot-01", witnessed=True,
        )
        sel = await client.post(
            "/v1/pet/robot-01/review-selection",
            headers=op_hdr,
            json={"outcome_id": out1.id, "remote_inference": False},
        )
        assert sel.status_code == 200
        sel_id = sel.json()["selection_id"]

        rev = await client.get(f"/v1/review/{sel_id}", headers=tool_hdr)
        assert rev.status_code == 200
        assert rev.json()["read_only"] is True
        assert rev.json()["outcome"]["id"] == out1.id
        assert "ULTRA_PRIVATE_LATER_NOTE" not in rev.text
        assert "outcome_two_cue" not in rev.text

        # Scoped review is strictly read-only.
        bad_mut = await client.post(f"/v1/review/{sel_id}", headers=tool_hdr, json={})
        assert bad_mut.status_code == 405


# --- S06: Delivery evidence gating, ambiguous check-in, retired receipt ---


async def test_s06_delivery_evidence_gating_ambiguous_and_retired_receipt(tmp_path):
    _, memory, _, spk, _, pet = _make_pet(tmp_path)
    try:
        rem = memory.create_standing_intent(
            "robot-01", "observation", "red keys", "Grab your red keys",
            source_event_id="ev_s06_rem", scope="private",
        )

        # Virtual sighting and negated sighting never advance a real reminder.
        assert await match_stored_standing_cue(
            pet, "robot-01", "red keys", cue_source="virtual",
        ) == []
        assert await match_stored_standing_cue(
            pet, "robot-01", "no red keys on the desk",
        ) == []
        assert memory.get_standing_intent(rem.id).state == "armed"

        # Unconfirmed playback -> NOT delivered, marked ambiguous with at most 1 check-in allowed.
        spk._confirm_playback = False
        first_try = await match_stored_standing_cue(
            pet, "robot-01", "I see the red keys by the monitor",
        )
        assert first_try == []
        after_unconf = memory.get_standing_intent(rem.id)
        assert after_unconf.state == "ambiguous"
        assert memory.reserve_standing_intent_checkin(after_unconf) is not None
        assert memory.reserve_standing_intent_checkin(after_unconf) is None

        # Confirmed playback completes a fresh reminder cleanly to delivered.
        rem2 = memory.create_standing_intent(
            "robot-01", "observation", "blue mug", "Drink water from blue mug",
            source_event_id="ev_s06_rem2", scope="private",
        )
        spk._confirm_playback = True
        done = await match_stored_standing_cue(
            pet, "robot-01", "I see the blue mug on the shelf",
        )
        assert done == [rem2.id]
        assert memory.get_standing_intent(rem2.id).state == "delivered"
    finally:
        await pet.close()


@pytest.mark.parametrize("operation", ["deliver", "checkin"])
@pytest.mark.parametrize("safety", ["ready", "lifted", "watchdog"])
async def test_s06_reminder_eligibility_uses_virtual_autostart_safety_status(
    tmp_path, monkeypatch, operation, safety,
):
    from desk_robot.config import load_settings
    from desk_robot.runtime import Runtime
    from desk_robot.virtual_desk import BODY_IDLE_WATCHDOG_MS

    _set_env_tokens(monkeypatch)
    settings = load_settings(
        ROOT / "code/config/virtual-pet.toml",
        overrides={"memory_dir": tmp_path / "memory"},
    )
    speaker = SimulatedSpeaker(confirm_playback=True)
    owner = Runtime(settings, chat=SimulatedChat(), speaker=speaker)
    async with _open_app(create_app(settings, runtime=owner)) as (rt, _):
        rid = settings.robots[0].id
        head = rt.coordinator.heads[rid]
        assert isinstance(head, VirtualDeskHead)
        state = rt.pet.states[rid]
        assert state.enabled

        async def wait_for_safety(fault, ready):
            async with asyncio.timeout(3):
                while (state.last_safety_fault, state.last_safety_ready) != (fault, ready):
                    await asyncio.sleep(0.01)
            report = (await head.status())["safety"]
            assert (report["fault"], report["ready"]) == (fault, ready)

        await wait_for_safety("none", True)
        if safety == "lifted":
            head.world.set_lifted(True)
            await wait_for_safety("none", False)
        elif safety == "watchdog":
            await head.command("armdrive")
            head.world.step(BODY_IDLE_WATCHDOG_MS + 1)
            await wait_for_safety("command_timeout_latched", False)

        intent = rt.memory.create_standing_intent(rid, "virtual", "blue keys", "Pack the keys.")
        if operation == "checkin":
            source = seed_witness(rt.memory, rid, "blue keys on the mat", cue_source="virtual")
            claimed = rt.memory.claim_standing_intent(intent, "first_attempt", source=source)
            assert claimed is not None
            assert rt.memory.mark_standing_intent_ambiguous(claimed)
            reported = await rt.pet.check_ambiguous_standing_intents(rid)
        else:
            reported = await match_stored_standing_cue(
                rt.pet, rid, "blue keys on the mat", cue_source="virtual",
            )

        saved = rt.memory.get_standing_intent(intent.id)
        assert saved is not None
        eligible = safety == "ready"
        assert reported == ([intent.id] if eligible else [])
        assert len(speaker.spoken) == int(eligible)
        if operation == "checkin":
            assert saved.state == "ambiguous"
            assert saved.delivery_count == 0
            assert saved.checkin_count == int(eligible)
        else:
            assert saved.state == ("delivered" if eligible else "armed")
            assert saved.delivery_count == int(eligible)
            assert saved.checkin_count == 0


# --- S07: Forget cascade, mid-read revocation, tombstones, unrelated survivor ---


async def test_s07_forget_mid_read_revocation_tombstone_and_survivor(tmp_path, monkeypatch):
    op, tool = _set_env_tokens(monkeypatch)
    op_hdr = {"Authorization": f"Bearer {op}"}
    tool_hdr = {"Authorization": f"Bearer {tool}"}
    app = create_app(_make_settings(tmp_path))

    async with _open_app(app) as (rt, client):
        mem: MemoryStore = rt.memory
        mem.remember(
            "robot-01", "evt_secret_s07", "SECRET_PASSWORD_HINT",
            kind="user_fact", source_robot="robot-01", witnessed=True,
        )
        mem.remember(
            "robot-01", "evt_keep_s07", "UNRELATED_SURVIVOR_FACT",
            kind="user_fact", source_robot="robot-01", witnessed=True,
        )
        idea = mem.save_idea(
            "robot-01", "SECRET_IDEA", source_event_id="evt_secret_s07", ttl_s=3600.0,
        )
        rem = mem.create_standing_intent(
            "robot-01", "observation", "secret", "SECRET_REMINDER",
            source_event_id="evt_secret_s07",
        )
        proj = mem.create_project(
            "robot-01", "SECRET_PROJECT", "hidden", source_event_id="evt_secret_s07",
        )
        out = mem.record_outcome(
            "robot-01", revision=0, event_id="evt_secret_s07",
            cue="SECRET_CUE", chosen_action="speak", outcome="spoken",
        )
        sel = await client.post(
            "/v1/pet/robot-01/review-selection",
            headers=op_hdr,
            json={"outcome_id": out.id, "remote_inference": False},
        )
        sel_id = sel.json()["selection_id"]

        fg = await client.post(
            "/v1/pet/robot-01/forget",
            headers=op_hdr,
            json={"event_ids": ["evt_secret_s07"]},
        )
        assert fg.status_code == 200
        assert mem.forget_episode("robot-01", "evt_secret_s07") is True
        assert (await client.get(f"/v1/review/{sel_id}", headers=tool_hdr)).status_code == 410
        assert mem.get_episode("robot-01", "evt_secret_s07") is None
        assert all(i.id != idea.id for i in mem.list_active_ideas("robot-01"))
        assert mem.get_standing_intent(rem.id) is None
        assert mem.get_project("robot-01", proj.id) is None
        assert mem.get_outcome("robot-01", out.id) is None

        # Late write replay of the forgotten event ID is blocked by tombstone.
        mem.remember(
            "robot-01", "evt_secret_s07", "RESURRECTED_SECRET",
            kind="user_fact", source_robot="robot-01", witnessed=True,
        )
        assert mem.get_episode("robot-01", "evt_secret_s07") is None
        assert mem.search("robot-01", "SECRET") == []

        # Unrelated entry survives across restart.
        assert mem.get_episode("robot-01", "evt_keep_s07") is not None

    reopened = MemoryStore(tmp_path / "memory", ["robot-01"])
    assert reopened.get_episode("robot-01", "evt_secret_s07") is None
    assert reopened.get_episode("robot-01", "evt_keep_s07") is not None


_S07_RID = "robot-01"
_S07_PEER = "robot-02"
_S07_EVENT = "selected-synthetic-event"
_S07_CUE = "Synthetic desk review cue"
_S07_ANNOTATION = "Synthetic operator annotation."


async def _seed_s07_review(rt, client, existing=True):
    mem = rt.memory
    if existing:
        assert mem.remember(
            _S07_RID,
            _S07_EVENT,
            "Synthetic original episode",
            kind="heard_human",
            source_robot=_S07_RID,
            witnessed=True,
        )
    assert mem.remember(
        _S07_PEER,
        _S07_EVENT,
        "Unrelated peer episode",
        kind="heard_human",
        source_robot=_S07_PEER,
        witnessed=True,
    )
    chosen = mem.record_outcome(
        _S07_RID, event_id=_S07_EVENT, cue=_S07_CUE, chosen_action="speak", outcome="spoken"
    )
    peer = mem.record_outcome(
        _S07_PEER, event_id=_S07_EVENT, cue="Peer cue", chosen_action="speak", outcome="spoken"
    )
    manual = mem.record_outcome(
        _S07_RID, cue="Manual diagnostic", chosen_action="tool", outcome="observed"
    )
    feedback = await client.post(
        f"/v1/pet/{_S07_RID}/feedback",
        json={"event_id": _S07_EVENT, "outcome_id": chosen.id, "feedback": _S07_ANNOTATION},
    )
    assert feedback.status_code == 200 and feedback.json()["updated"] == 1, feedback.text
    return chosen, peer, manual


async def _seal_s07_review(rt, client, settings):
    for event in ("unrelated-deletion-1", "unrelated-deletion-2"):
        deleted = await client.delete(f"/v1/pet/{_S07_RID}/memories/{event}")
        assert deleted.status_code == 200, deleted.text
    assert read_fence(settings.memory_dir, _S07_RID) == (2, 1)
    assert read_fence(settings.memory_dir, _S07_PEER) == (0, 0)


@pytest.mark.parametrize(
    "route,sealed,existing",
    [
        ("memories", False, True),
        ("memories", True, True),
        ("memories", True, False),
        ("forget", False, True),
        ("forget", True, True),
        ("patch", False, True),
        ("patch", True, True),
    ],
)
async def test_selected_review_after_forgetting_event(
    settings, tokens, monkeypatch, sealed, route, existing
):
    monkeypatch.setattr(memory_module, "_MAX_DELETED_EPISODE_IDS", 2)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"},
            trust_env=False,
        ) as client,
    ):
        rt = app.state.runtime
        chosen, peer, manual = await _seed_s07_review(rt, client, existing)

        async def selection(robot, outcome):
            r = await client.post(
                f"/v1/pet/{robot}/review-selection",
                json={"outcome_id": outcome.id},
            )
            assert r.status_code == 200, r.text
            return f"/v1/review/{r.json()['selection_id']}"

        local = await selection(_S07_RID, chosen)
        second_local = await selection(_S07_RID, chosen)
        other = await selection(_S07_PEER, peer)
        diagnostic = await selection(_S07_RID, manual)
        assert (await client.get(local)).status_code == 200
        assert (await client.get(second_local)).status_code == 200
        if sealed:
            await _seal_s07_review(rt, client, settings)
        if route == "patch":
            corrected = await client.patch(
                f"/v1/pet/{_S07_RID}/memories/{_S07_EVENT}",
                json={"summary": "Corrected synthetic episode"},
            )
            assert corrected.status_code == 200 and corrected.json()["corrected"] is True, (
                corrected.text
            )
            assert (
                rt.memory.get_episode(_S07_RID, _S07_EVENT).summary == "Corrected synthetic episode"
            )
            assert (await client.get(local)).status_code == (200 if sealed else 410)
            assert (await client.get(other)).status_code == 200
            return
        if route == "forget":
            deleted = await client.post(
                f"/v1/pet/{_S07_RID}/forget", json={"event_ids": [_S07_EVENT]}
            )
            assert deleted.status_code == 200 and deleted.json()["outcomes_cleared"] == 1, (
                deleted.text
            )
            assert rt.memory.get_episode(_S07_RID, _S07_EVENT) is not None, (
                "linked forget must retain episode"
            )
        else:
            deleted = await client.delete(f"/v1/pet/{_S07_RID}/memories/{_S07_EVENT}")
            assert deleted.status_code == 200 and deleted.json()["removed"] is existing, (
                deleted.text
            )
            assert rt.memory.get_episode(_S07_RID, _S07_EVENT) is None
        retained = rt.memory.get_outcome(_S07_RID, chosen.id)
        if sealed:
            assert retained is not None and not retained.cue and retained.feedback is None, retained
        else:
            assert retained is None
        peer_resp = await client.get(other)
        manual_resp = await client.get(diagnostic)
        assert peer_resp.status_code == manual_resp.status_code == 200, (
            peer_resp.text,
            manual_resp.text,
        )
        assert peer_resp.json()["outcome"]["cue"] == "Peer cue"
        assert manual_resp.json()["outcome"]["cue"] == "Manual diagnostic"
        local_result = await client.get(local)
        second_result = await client.get(second_local)
        # Fresh, explicitly chosen retained diagnostics are different from the old access.
        renewed = await client.post(
            f"/v1/pet/{_S07_RID}/review-selection", json={"outcome_id": chosen.id}
        )
        if sealed:
            assert renewed.status_code == 200, renewed.text
            latest = await client.get(f"/v1/review/{renewed.json()['selection_id']}")
            assert (
                latest.status_code == 200
                and _S07_CUE not in latest.text
                and _S07_ANNOTATION not in latest.text
            ), latest.text
            assert (
                latest.json()["outcome"]["cue"] == ""
                and latest.json()["outcome"]["feedback"] is None
            )
        else:
            assert renewed.status_code == 404, renewed.text
        assert local_result.status_code == second_result.status_code == 410, (
            local_result.text,
            second_result.text,
        )


@pytest.mark.parametrize("mutation", ["delete", "sealed-delete", "peer", "current"])
async def test_outcome_detail_does_not_publish_row_retired_while_waiting(
    settings, tokens, monkeypatch, mutation
):
    monkeypatch.setattr(memory_module, "_MAX_DELETED_EPISODE_IDS", 2)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    entered, release = Event(), Event()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"},
            trust_env=False,
        ) as client,
    ):
        rt = app.state.runtime
        chosen, peer, manual = await _seed_s07_review(rt, client)
        if mutation == "sealed-delete":
            await _seal_s07_review(rt, client, settings)
        mem = rt.memory
        original = mem.get_outcome

        def held(robot, outcome, *args, **kw):
            row = original(robot, outcome, *args, **kw)
            if robot == _S07_RID and outcome == chosen.id and not entered.is_set():
                assert row is not None and row.cue == _S07_CUE and row.feedback == _S07_ANNOTATION
                entered.set()
                assert release.wait(5)
            return row

        monkeypatch.setattr(mem, "get_outcome", held)
        read = asyncio.create_task(client.get(f"/v1/pet/{_S07_RID}/outcomes/{chosen.id}"))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            if mutation in ("delete", "sealed-delete", "peer"):
                robot = _S07_PEER if mutation == "peer" else _S07_RID
                result = await client.delete(f"/v1/pet/{robot}/memories/{_S07_EVENT}")
                assert result.status_code == 200 and result.json()["removed"] is True, result.text
                assert mem.get_episode(robot, _S07_EVENT) is None
            release.set()
            result = await asyncio.wait_for(read, 3)
            if mutation in ("delete", "sealed-delete"):
                assert _S07_CUE not in result.text and _S07_ANNOTATION not in result.text, (
                    result.text
                )
                assert result.status_code in (200, 404, 409, 410)
            else:
                assert result.status_code == 200 and result.json()["outcome"]["cue"] == _S07_CUE, (
                    result.text
                )
                assert result.json()["outcome"]["feedback"] == _S07_ANNOTATION
            assert (await client.get(f"/v1/pet/{_S07_RID}/outcomes/{manual.id}")).status_code == 200
        finally:
            release.set()
            await asyncio.gather(read, return_exceptions=True)


@pytest.mark.parametrize("sealed", [False, True])
async def test_selected_review_does_not_resume_old_snapshot_after_episode_delete(
    settings, tokens, monkeypatch, sealed
):
    monkeypatch.setattr(memory_module, "_MAX_DELETED_EPISODE_IDS", 2)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    entered, release = Event(), Event()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"},
            trust_env=False,
        ) as client,
    ):
        rt = app.state.runtime
        chosen, _, _ = await _seed_s07_review(rt, client)
        sel = await client.post(
            f"/v1/pet/{_S07_RID}/review-selection",
            json={"outcome_id": chosen.id},
        )
        assert sel.status_code == 200
        path = f"/v1/review/{sel.json()['selection_id']}"
        if sealed:
            await _seal_s07_review(rt, client, settings)
        mem = rt.memory
        original = mem.get_outcome

        def held(robot, outcome, *args, **kw):
            row = original(robot, outcome, *args, **kw)
            if robot == _S07_RID and outcome == chosen.id and not entered.is_set():
                assert row is not None and row.feedback == _S07_ANNOTATION
                entered.set()
                assert release.wait(5)
            return row

        monkeypatch.setattr(mem, "get_outcome", held)
        read = asyncio.create_task(client.get(path))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            deleted = await client.delete(f"/v1/pet/{_S07_RID}/memories/{_S07_EVENT}")
            assert deleted.status_code == 200 and deleted.json()["removed"] is True
            release.set()
            result = await asyncio.wait_for(read, 3)
            assert result.status_code == 410, result.text
        finally:
            release.set()
            await asyncio.gather(read, return_exceptions=True)


@pytest.mark.parametrize("disconnect", [False, True])
async def test_linked_forget_retires_review_after_http_waiter_leaves(
    settings, tokens, monkeypatch, disconnect
):
    monkeypatch.setattr(memory_module, "_MAX_DELETED_EPISODE_IDS", 2)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    committed, release = Event(), Event()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"},
            trust_env=False,
        ) as client,
    ):
        rt = app.state.runtime
        _, peer, manual = await _seed_s07_review(rt, client)
        mem = rt.memory
        blank = mem.record_outcome(
            _S07_RID, event_id=_S07_EVENT, cue="", chosen_action="silence", outcome="suppressed"
        )
        linked = mem.create_standing_intent(
            _S07_RID, "virtual", "keys", "Pack keys", source_event_id=_S07_EVENT
        )
        await _seal_s07_review(rt, client, settings)

        async def select(robot, outcome):
            response = await client.post(
                f"/v1/pet/{robot}/review-selection",
                json={"outcome_id": outcome.id},
            )
            assert response.status_code == 200, response.text
            return f"/v1/review/{response.json()['selection_id']}"

        local = await select(_S07_RID, blank)
        second_local = await select(_S07_RID, blank)
        other = await select(_S07_PEER, peer)
        diagnostic = await select(_S07_RID, manual)
        generation = dict(rt.conversation._private_memory_generation)
        before_count = rt.memory_admission.committed_required_count
        original = mem.forget_linked_context

        def held(robot_id, **kwargs):
            counts = original(robot_id, **kwargs)
            committed.set()
            assert release.wait(5)
            return counts

        monkeypatch.setattr(mem, "forget_linked_context", held)
        body = {"event_ids": [_S07_EVENT]}
        path = f"/v1/pet/{_S07_RID}/forget"
        mutation = asyncio.create_task(client.post(path, json=body))
        pending = app.state._has_pending_memory_mutations
        try:
            assert await asyncio.to_thread(committed.wait, 3)
            assert mem.get_standing_intent(linked.id) is None
            owned = pending(_S07_RID) and not pending(_S07_PEER)
            if disconnect:
                mutation.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await mutation
            release.set()
            if not disconnect:
                response = await asyncio.wait_for(mutation, 3)
                assert response.status_code == 200, response.text
                assert response.json() == {
                    "robot_id": _S07_RID, "ideas_deleted": 0, "intents_removed": 1,
                    "projects_deleted": 0, "outcomes_cleared": 1, "local_only": True,
                    "motor_authorized": False,
                }
        finally:
            release.set()
            await asyncio.gather(mutation, return_exceptions=True)
            await asyncio.wait_for(app.state._drain_operator_memory_mutations(), 5)

        assert (await client.get(local)).status_code == 410
        assert (await client.get(second_local)).status_code == 410
        assert owned and not pending()
        assert rt.memory_admission.committed_required_count == before_count + 1
        assert rt.conversation._private_memory_generation == {
            **generation, _S07_RID: generation[_S07_RID] + 1,
        }
        assert mem.get_episode(_S07_RID, _S07_EVENT) is not None
        assert (await client.get(other)).json()["outcome"]["cue"] == "Peer cue"
        assert (await client.get(diagnostic)).json()["outcome"]["cue"] == "Manual diagnostic"

        fresh = await select(_S07_RID, blank)
        assert (await client.get(fresh)).status_code == 200
        # Even no remaining linked rows does not preserve the now-retired access.
        response = await client.post(path, json=body)
        assert response.status_code == 200, response.text
        assert response.json()["intents_removed"] == response.json()["outcomes_cleared"] == 0
        assert (await client.get(fresh)).status_code == 410
        assert rt.conversation._private_memory_generation[_S07_RID] == generation[_S07_RID] + 2


# --- S08: Protocol idempotency, malformed MCP JSON-RPC, recovery ---


async def test_s08_protocol_idempotent_retry_malformed_mcp_and_recovery(tmp_path):
    world = VirtualDeskWorld()
    head = VirtualDeskHead("robot-01", world)
    mcp = VirtualMcpHead(head, token="v" * 32, boot_id=1)

    # Malformed JSON returns structured parse error.
    bad_json = json.loads(await mcp.handle_jsonrpc("{bad", token="v" * 32, boot_id=1))
    assert bad_json["error"]["code"] == -32700

    # Bad arguments preserve exact request id.
    bad_args = json.loads(
        await mcp.handle_jsonrpc(
            json.dumps({
                "jsonrpc": "2.0",
                "id": "req-42",
                "method": "tools/call",
                "params": {"name": "self.robot.status", "arguments": {"unexpected": 1}},
            }),
            token="v" * 32,
            boot_id=1,
        )
    )
    assert bad_args["id"] == "req-42"
    assert "error" in bad_args

    # Recovery: valid read-only status succeeds and never arms motion.
    ok_status = json.loads(
        await mcp.handle_jsonrpc(
            json.dumps({
                "jsonrpc": "2.0",
                "id": "req-43",
                "method": "tools/call",
                "params": {"name": "self.robot.status", "arguments": {}},
            }),
            token="v" * 32,
            boot_id=1,
        )
    )
    assert ok_status["id"] == "req-43"
    assert "result" in ok_status
    assert world.armed is False

    # Duplicate event ID in standing intent creation produces exactly one record.
    mem = MemoryStore(tmp_path / "memory", ["robot-01"])
    r1 = mem.create_standing_intent(
        "robot-01", "observation", "keys", "Grab keys", source_event_id="ev_dup_s08",
    )
    r2 = mem.create_standing_intent(
        "robot-01", "observation", "keys", "Grab keys", source_event_id="ev_dup_s08",
    )
    assert r1.id == r2.id
    assert len(mem.list_standing_intents("robot-01")) == 1


# --- S09: Honest pixel vision rejects red tape & occluded keys ---


async def test_s09_search_honest_pixel_vision_occlusion_and_viewpoint():
    world = VirtualDeskWorld()
    world.reset("red_tape_blue_keys")
    head = VirtualDeskHead("robot-01", world)
    vis = HonestDeskVision()

    assert await vis.detect(await head.snapshot(), "red keys") == []
    assert len(await vis.detect(await head.snapshot(), "blue keys")) == 1

    world.reset("default")
    world.move_object("red keys", 520.0, 300.0)
    world.add_obstacle(DeskObstacle("box", 420.0, 260.0, 20.0, 80.0))
    assert await vis.detect(await head.snapshot(), "red keys") == []

    world.remove_obstacle("box")
    assert len(await vis.detect(await head.snapshot(), "red keys")) == 1


# --- S10: Travel, wheel stall, obstacle halt, lifted invalidation ---


async def test_s10_travel_bounded_drive_stall_obstacle_and_lifted_invalidation():
    world = VirtualDeskWorld(clock=VirtualDeskClock(start_us=1_000_000))
    head = VirtualDeskHead("robot-01", world)
    x0 = world.x_mm
    await head.command("arm")
    await head.command("drive 40 40 120")
    world.step(120)
    assert world.x_mm > x0

    # Wheel stall yields zero displacement.
    x1 = world.x_mm
    world.set_wheel_stall(True)
    await head.command("drive 40 40 100")
    world.step(100)
    assert world.x_mm == x1

    # Lifted head disarms motion and invalidates pose.
    world.set_wheel_stall(False)
    world.set_lifted(True)
    assert world.armed is False
    pose = decode_pose(await head.pose(), "robot-01", world.clock.now_s)
    assert pose.quality == "unavailable"
    with pytest.raises(HeadError, match="safety interlock"):
        await head.command("arm")


# --- S11: Handling: no unsolicited grasp, contact vs empty closure & slip ---


async def test_s11_handling_contact_empty_closure_and_slip(tmp_path):
    _, _, _, _, _, pet = _make_pet(tmp_path)
    try:
        pet.settings.robot("robot-01").motion_enabled = True
        state = pet.states["robot-01"]
        state.enabled = True
        await pet._touch_from_body("robot-01", state.generation)
        pet.spatial = SimpleNamespace(
            states={"robot-01": SimpleNamespace(
                grid=SimpleNamespace(anchored=True), envelope=object(),
            )},
            plan_navigation=lambda rid, **kw: (
                SimpleNamespace(status="planned", reason=None), None, None,
            ),
        )

        async def approach(rid, **kw):
            return SimpleNamespace(id="job-s11", state="queued")

        pet.coordinator = SimpleNamespace(approach=approach)
        pet.turn_states["robot-01"].on_human_speech_onset()
        reg = pet._build_active_tool_registry("robot-01")
        turn = InteractionTurn("robot-01", 1, "human", "approach the keys", is_directed=True)
        res = await reg.execute_batch(
            [ToolCall("ap1", "approach", {"target": "keys", "max_steps": 4}, 1)],
            turn, pet.turn_states["robot-01"], motion_ready=True,
        )
        assert res[0].ok and res[0].data["dispatched"] is True
        assert res[0].data["pickup_authorized"] is False
    finally:
        await pet.close()

    world = VirtualDeskWorld()
    head = VirtualDeskHead("robot-01", world)
    await head.command("arm")
    for obj_name in ("red keys", "wrapped candy"):
        world.move_object(obj_name, 355.0, 300.0)
        await head.command("grip 110")
        assert world.held_object == obj_name
        assert world.jaw_force_raw > 2000
        world.release_object()
        assert world.held_object is None
        assert world.jaw_force_raw < 500
        world.move_object(obj_name, 750.0, 300.0)

    await head.command("grip 110")
    assert world.held_object is None
    assert world.jaw_force_raw < 500


# --- S12: Dock verification and unknown pins when stopped ---


async def test_s12_dock_verification_and_stopped_observation(tmp_path, monkeypatch):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    seen = []

    def model(request):
        assert request.url.path == "/api/chat"
        payload = json.loads(request.content)
        context = json.loads(payload["messages"][-1]["content"])
        if "tool_results" not in context:
            target = "status" if context["text"] == "Read body status." else "aux_status"
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "id": "inspect-dock",
                "function": {"name": "inspect", "arguments": {"target": target}},
            }]}})
        receipt, = context["tool_results"]
        assert receipt["name"] == "inspect" and receipt["ok"]
        seen.append(receipt["data"])
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "action": "speak", "text": "I checked the current readings.",
        })}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local:
        runtime = await Runtime.create(
            settings, chat=OllamaChat(settings, local), speaker=SimulatedSpeaker(),
        )
        async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
            hdr = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}
            path = "/ui/api/pet/robot-01"

            async def post(route, payload):
                response = await client.post(path + route, headers=hdr, json=payload)
                assert response.status_code == 200, response.text
                return response.json()

            async def inspect(event_id, text):
                response = await post("/turn", {"event_id": event_id, "text": text})
                assert response["motor_authorized"] is False
                receipt, = response["tool_results"]
                assert receipt["data"] == seen[-1]
                result = receipt["data"]
                assert result["verified_motion"] is result["verified_charging"] is False
                return result

            cases = [
                (True, False, 0, True, False),     # Seat alone
                (True, True, -80, True, False),    # Reverse current
                (True, True, 400, True, True),     # Simulated positive charging
                (False, True, 400, True, False),   # IR lost
                (True, True, 400, False, False),   # Observation stopped
            ]
            for index, (ir, contact, current, observing, indicated) in enumerate(cases):
                desk = await post("/desk/action", {
                    "action": "set_dock_state", "ir_active": ir, "contact": contact, "seated": True,
                    "charging_current_ma": current, "observing": observing,
                })
                assert desk["desk"]["dock"]["verified_charging"] is indicated

                result = await inspect(f"dock-{index}", "Is your dock charging?")
                assert result["source"] == "virtual_read_only_aux_status"
                data = result["data"]
                assert data["sht41"]["temp_centi"] == 2350
                if observing:
                    assert data["dock_contacts"] == {
                        "left_seated": True, "right_seated": True, "input_good": contact,
                        "charge_indicated": indicated, "charging_verified": False,
                    }
                else:
                    assert "dock_contacts" not in data

            status = await inspect("dock-status", "Read body status.")
            assert status["source"] == "virtual_read_only_status"
            assert status["data"]["armed"] is False
            aux_stop = validate_aux(await rt.coordinator.heads["robot-01"].aux_status(), "robot-01")
            assert aux_stop["dock"]["valid"] is False
            assert aux_stop["dock"]["charge_indicated"] is False
            assert len(seen) == 6

# --- S13: Optional sensor fault isolation & reconnect recovery ---


async def test_optional_climate_zero_is_not_an_unavailable_reading(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    receipts = []

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if not context.get("tool_results"):
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "id": "climate",
                "function": {"name": "inspect", "arguments": {"target": "aux_status"}},
            }]}})
        receipt, = context["tool_results"]
        receipts.append(receipt)
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local:
        runtime = await Runtime.create(
            settings, chat=OllamaChat(settings, local), speaker=SimulatedSpeaker(),
        )
        async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
            await client.get("/ui")
            head = rt.coordinator.heads["robot-01"]
            read = head.aux_status
            headers = {"Authorization": f"Bearer {token}"}

            async def sample():
                packet = await read()
                climate = packet["climate"]
                climate["temp_centi"] = 0
                if case == "no-clock":
                    del climate["age_ms"]
                if case == "stale":
                    climate.update(valid=False, age_ms=1000)
                return packet

            for case in ("zero", "no-clock", "stale", "absent", "recovered"):
                monkeypatch.setattr(head, "aux_status", None if case == "absent" else sample)
                raw = await client.get("/v1/robots/robot-01/aux", headers=headers)
                assert raw.status_code == 200
                state = await client.get("/ui/api/pet/robot-01/state")
                assert state.status_code == 200 and not state.json()["motion_enabled"]
                response = await client.post("/v1/pet/robot-01/turn", headers=headers, json={
                    "event_id": case, "text": "What is the temperature?",
                })
                assert response.status_code == 200
                receipt, = response.json()["tool_results"]
                seen = receipts.pop()
                assert not receipts and seen["name"] == receipt["name"] == "inspect"
                assert seen["ok"] == receipt["ok"] and seen["data"] == receipt["data"]
                if case == "absent":
                    assert raw.json()["available"] is False
                    assert not receipt["ok"] and not receipt["data"]
                    continue
                assert raw.json()["climate"]["temp_centi"] == 0
                assert receipt["ok"]
                values = receipt["data"]["data"]
                assert "proximity" in values
                if case in ("zero", "recovered"):
                    assert values["sht41"] == {"temp_centi": 0, "rh_centi": 4400}
                else:
                    assert "sht41" not in values


async def test_s13_optional_input_fault_isolation_and_reconnect():
    world = VirtualDeskWorld()
    head = VirtualDeskHead("robot-01", world)

    world.range_fault_lanes.add(0)
    world.set_dock_state(observing=False)
    st = await head.status()
    assert st["ranges"]["valid_mask"] & 16 == 0
    # Unrelated face cues remain completely responsive during peripheral faults.
    face = await head.face_event("face_happy")
    assert face["ok"] is True and head.current_face == "happy"

    world.range_fault_lanes.clear()
    world.set_dock_state(observing=True)
    st2 = await head.status()
    assert st2["ranges"]["valid_mask"] & 16 == 16
    aux2 = validate_aux(await head.aux_status(), "robot-01")
    assert aux2["dock"]["valid"] is True


# --- S14: Body swap preserves identity & blocks foreign pet ---


async def test_s14_body_swap_preserves_memory_fences_stale_and_foreign_pet(tmp_path):
    settings, memory, _, _, _, pet = _make_pet(tmp_path, two_pets=True)
    try:
        memory.remember(
            "robot-01", "ev_mayor", "We call the blue block the mayor",
            kind="fictional_dream", source_robot="robot-01", witnessed=True,
        )
        proj = memory.create_project(
            "robot-01", "Block game", "Unfinished game", source_event_id="ev_game_s14",
        )
        rem = memory.create_standing_intent(
            "robot-01", "observation", "red keys", "Grab red keys",
            source_event_id="ev_rem_s14", scope="private",
        )
        mgr = DeviceSessionManager({"robot-01": ("desk-a", "virtual", SimulatedHead("robot-01"))})
        orig = mgr.current("robot-01")
        assert orig is not None
        fake_rt = SimpleNamespace(settings=settings, heads={}, pet=pet, spatial=None)
        settings.robot("robot-01").motion_enabled = True

        s_empty = mgr.swap_device(
            "robot-01", new_head=VirtualDeskHead("robot-01", VirtualDeskWorld()),
            new_device_id="desk-empty", runtime=fake_rt,
        )
        assert settings.robot("robot-01").motion_enabled is False
        assert mgr.is_session_current("robot-01", orig.device_id, orig.session_epoch) is False

        settings.robot("robot-01").motion_enabled = True
        s_back = mgr.swap_device(
            "robot-01", new_head=VirtualDeskHead("robot-01", VirtualDeskWorld()),
            new_device_id="desk-c", runtime=fake_rt,
        )
        assert settings.robot("robot-01").motion_enabled is False
        assert mgr.is_session_current("robot-01", "desk-empty", s_empty.session_epoch) is False
        assert mgr.is_session_current("robot-01", "desk-c", s_back.session_epoch) is True

        # Identity & single reminder survive; foreign robot-02 has ZERO access.
        assert memory.get_episode("robot-01", "ev_mayor") is not None
        assert memory.get_project("robot-01", proj.id) is not None
        assert len(memory.list_standing_intents("robot-01")) == 1
        assert memory.get_standing_intent(rem.id) is not None
        assert memory.get_episode("robot-02", "ev_mayor") is None
        assert memory.list_projects("robot-02") == []
        assert mgr.current("robot-02") is None
    finally:
        await pet.close()


# --- S15: Recovery, clean shutdown, repeatability & verify_system contract ---


async def test_s15_recovery_repeatability_and_verify_system_contract(tmp_path):
    async def _run_trace(seed: int) -> list[tuple[str, str]]:
        world = VirtualDeskWorld(clock=VirtualDeskClock(start_us=seed))
        head = VirtualDeskHead("robot-01", world)
        trace: list[tuple[str, str]] = []
        await head.command("arm")
        trace.append(("arm", str(world.armed)))
        await head.command("drive 40 40 100")
        world.step(100)
        trace.append(("pos", f"{world.x_mm:.2f},{world.y_mm:.2f}"))
        await head.command("disarm")
        trace.append(("disarm", str(world.armed)))
        return trace

    t_a = await _run_trace(1_000_000)
    t_b = await _run_trace(1_000_000)
    assert t_a == t_b

    # Deliberate expected-result mismatch pinpoints the exact offending event.
    corrupted = list(t_a)
    corrupted[1] = ("pos", "0.00,0.00")
    diffs = [ev for ev, got in zip(t_a, corrupted, strict=True) if ev != got]
    assert diffs and diffs[0][0] == "pos"

    # Model unavailable leaves due reminder armed; restoring local model delivers.
    _, memory, _, spk, _, pet = _make_pet(tmp_path)
    try:
        rem = memory.create_standing_intent(
            "robot-01", "observation", "notebook", "Bring notebook",
            source_event_id="ev_s15_rem",
        )

        class _DownChat:
            async def decide(self, context, tools=(), *, turn_generation=0, images=None):
                raise ConnectionError("local model offline")

        pet.conversation.chat = _DownChat()
        with pytest.raises(ConnectionError, match="offline"):
            await pet.run_brain_turn(
                "robot-01", InteractionTurn("robot-01", 0, "human", "hi", is_directed=True),
            )
        assert memory.get_standing_intent(rem.id).state == "armed"

        pet.conversation.chat = SimulatedChat()
        spk._confirm_playback = True
        assert await match_stored_standing_cue(
            pet, "robot-01", "I see the notebook on the desk",
        ) == [rem.id]
        assert memory.get_standing_intent(rem.id).state == "delivered"
    finally:
        await pet.close()

    # verify_system --suite virtual is standalone and leaves all 20 canonical stages untouched.
    assert [name for name, *_ in verify_system.steps("virtual", tmp_path)] == [
        "virtual-sessions",
        "virtual-lint",
    ]
    for _, command, *_ in verify_system.steps("virtual", tmp_path):
        assert all(f"tests/{file.name}" in command for file in Path(__file__).parent.glob(
            "test_phase[1-7]_*.py"
        ))
    assert len(verify_system.steps("all", tmp_path)) == 20


async def test_s15_visual_reminder_survives_selected_model_outage(tmp_path):
    settings, store, _, speaker, conversation, pet = _make_pet(tmp_path)
    rid = "robot-01"
    reminder = store.create_standing_intent(rid, "virtual", "red keys", "Pack the keys.")
    online = False

    def catalog(request):
        if not online:
            return httpx.Response(503)
        return httpx.Response(200, json={"models": [{"name": settings.model_name}]})

    async def sighting():
        return await match_stored_standing_cue(pet, rid, "red keys", cue_source="virtual")

    async with httpx.AsyncClient(transport=httpx.MockTransport(catalog)) as client:
        conversation.chat = OllamaChat(settings, client)
        try:
            assert not await conversation.chat.local_model_available()
            first = await sighting()
            pending = store.get_standing_intent(reminder.id)
            offline_speech = list(speaker.spoken)
            online = True
            assert await conversation.chat.local_model_available()
            second = await sighting()
            assert (first, pending.state, offline_speech) == ([], "armed", [])
            assert second == [reminder.id] and speaker.spoken == [(rid, reminder.message)]
            assert store.get_standing_intent(reminder.id).delivery_count == 1
        finally:
            await pet.close()


@pytest.mark.parametrize("failure", ["transport", "http", "malformed"])
async def test_s15_ui_reports_model_unavailable_and_recovers(tmp_path, monkeypatch, failure):
    op, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    speaker = SimulatedSpeaker()
    calls = []
    mode = failure

    async def model(request):
        payload = json.loads(request.content)
        calls.append((request.url, payload["model"]))
        assert str(request.url) == settings.model_endpoint_url + "/api/chat"
        assert payload["model"] == settings.model_name
        if mode == "transport":
            raise httpx.ConnectError("synthetic private backend diagnostic", request=request)
        if mode == "http":
            return httpx.Response(503, text="synthetic private backend diagnostic")
        if mode == "malformed":
            return httpx.Response(200, json={
                "message": {"content": {"unexpected": "synthetic private backend diagnostic"}},
            })
        decision = {"action": "silence"} if mode == "silence" else {
            "action": "speak", "text": "The same model is back.",
        }
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local:
        runtime = await Runtime.create(
            settings, chat=OllamaChat(settings, local), speaker=speaker,
        )
        app = create_app(settings, runtime=runtime)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://127.0.0.1", trust_env=False,
        ) as client:
            page = await client.get("/ui")
            headers = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui(page.text)}
            api = "/ui/api/pet/robot-01"
            before = (await client.get(api + "/state")).json()

            async def ask(event_id):
                return await client.post(api + "/turn", headers=headers, json={
                    "event_id": event_id, "text": "Hello Pip",
                })

            refused = await client.post(api + "/turn", json={"text": "Hello"})
            assert refused.status_code == 403
            assert calls == []
            failed = await ask("ui_down")
            direct = await client.post(
                "/v1/pet/robot-01/turn", headers={"Authorization": f"Bearer {op}"},
                json={"event_id": "operator_down", "text": "Hello Pip"},
            )
            assert direct.status_code == 503
            assert direct.json() == {"detail": "Model backend unavailable"}
            assert speaker.spoken == []
            after_failure = (await client.get(api + "/state")).json()
            assert after_failure["motion_enabled"] is before["motion_enabled"] is False
            for key in ("camera_enabled", "source_epoch", "mic_enabled", "mic_epoch"):
                assert after_failure["media"][key] == before["media"][key]

            mode = "silence"
            silence = await ask("valid_silence")
            assert silence.status_code == 200
            assert silence.json()["action"] == "silence"
            assert speaker.spoken == []

            mode = "healthy"
            recovered = await ask("ui_recovered")
            assert recovered.status_code == 200
            assert recovered.json()["text"] == "The same model is back."
            assert speaker.spoken == [("robot-01", "The same model is back.")]
            assert len(calls) == 4
            assert failed.status_code == 503, failed.text
            assert failed.json() == direct.json()


async def test_failed_virtual_synthesis_preserves_pending_reminder(tmp_path):
    def down(request):
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(down)) as client:
        speaker = LocalVirtualSpeaker(_make_settings(tmp_path), client)
        _, memory, _, _, _, pet = _make_pet(tmp_path, speaker=speaker)
        try:
            reminder = memory.create_standing_intent(
                "robot-01", "observation", "notebook", "Grab notebook",
                source_event_id="ev_unavailable",
            )
            assert await match_stored_standing_cue(
                pet, "robot-01", "I see the notebook",
            ) == []
            assert memory.get_standing_intent(reminder.id).state == "armed"
            assert not speaker.last_playback_confirmed_for("robot-01")
        finally:
            await pet.close()


async def test_ui_real_speaker_only_confirms_current_playback(tmp_path, monkeypatch):
    _set_env_tokens(monkeypatch)
    app = create_app(_make_settings(tmp_path))
    wav_bytes = BytesIO()
    with wave.open(wav_bytes, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(bytes(320))

    async with _open_app(app) as (rt, client):
        page = await client.get("/ui")
        hdr = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui(page.text)}
        api = "/ui/api/pet/robot-01"
        speaker = rt.conversation.speaker
        speaker.output = Mock()
        ready = asyncio.Event()

        async def synth(request):
            ready.set()
            return httpx.Response(200, content=wav_bytes.getvalue())

        async with httpx.AsyncClient(transport=httpx.MockTransport(synth)) as server:
            speaker.client = server
            robot = rt.settings.robot("robot-01")
            for path in ("listen", "quiet", "stop", None):
                interrupt = path is not None
                ready.clear()
                utterance = f"reminder-{path}"
                say = asyncio.create_task(speaker.say(robot, "Test", utterance_id=utterance))
                await ready.wait()
                key = speaker.playback_key(robot.id)
                assert key and not speaker.last_playback_confirmed_for(robot.id)
                assert not speaker.finish_playback(robot.id, key, "mac", True)
                assert speaker.take_audio(robot.id, key, "mac") == wav_bytes.getvalue()
                assert not speaker.finish_playback(robot.id, key, "other", True)
                assert not speaker.last_playback_confirmed_for(robot.id)
                if path == "listen":
                    await rt.pet.interrupt(robot.id)
                elif path:
                    payload = {"quiet": True} if path == "quiet" else {}
                    stop = await client.post(api + "/" + path, headers=hdr, json=payload)
                    assert stop.status_code == 200
                    if path == "quiet":
                        await client.post(api + "/quiet", headers=hdr, json={"quiet": False})
                assert speaker.finish_playback(robot.id, key, "mac", True) is not interrupt
                await say
                assert speaker.last_playback_confirmed_for(robot.id) is not interrupt
                assert speaker.last_playback_confirmed_for(
                    robot.id, utterance_id=utterance,
                ) is not interrupt
                assert not speaker.last_playback_confirmed_for(robot.id, utterance_id="other")
                assert not speaker.finish_playback(robot.id, key, "mac", True)


@pytest.mark.parametrize("take_before_interrupt", [False, True], ids=["unclaimed", "taken"])
@pytest.mark.parametrize("interrupt", ["stop", "typed_quiet"])
async def test_ui_stop_or_timed_quiet_retires_a_directed_reply(
    tmp_path, monkeypatch, take_before_interrupt, interrupt,
):
    import desk_robot.conversation as conversation_module

    clock = SimpleNamespace(wall=time.time())
    monkeypatch.setattr(
        conversation_module, "time",
        SimpleNamespace(time=lambda: clock.wall, monotonic=time.monotonic),
    )
    _set_env_tokens(monkeypatch)
    app = create_app(_make_settings(tmp_path))
    wav_bytes = BytesIO()
    with wave.open(wav_bytes, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(bytes(320))
    ready = asyncio.Event()
    choices = []
    synthesized = []

    class Planner:
        async def decide(self, context, tools, *, turn_generation=0):
            text = context["text"]
            choices.append(text)
            return BrainDecision(action="speak", text=text, turn_generation=turn_generation)

    async def synth(request):
        synthesized.append(json.loads(request.content)["input"])
        ready.set()
        return httpx.Response(200, content=wav_bytes.getvalue())

    async with _open_app(app) as (rt, client), httpx.AsyncClient(
        transport=httpx.MockTransport(synth), trust_env=False,
    ) as server:
        headers = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}
        robot = "robot-01"
        api = f"/ui/api/pet/{robot}"
        speaker = rt.conversation.speaker
        speaker.output = Mock()
        speaker.client = server
        rt.conversation.chat = Planner()

        async def ask(event_id, text):
            return await client.post(
                api + "/turn", headers=headers, json={"text": text, "event_id": event_id},
            )

        pending = [asyncio.create_task(ask("old-browser-turn", "Old reply."))]
        try:
            await asyncio.wait_for(ready.wait(), 2)
            key = speaker.playback_key(robot)
            assert key and speaker.last_playback_receipt_for(robot).status == "admitted"
            if take_before_interrupt:
                assert speaker.take_audio(robot, key, "mac") == wav_bytes.getvalue()
                assert speaker.last_playback_receipt_for(robot).status == "transmitted"
            if interrupt == "stop":
                assert (await client.post(api + "/stop", headers=headers)).status_code == 200
            else:
                quiet = await asyncio.wait_for(
                    ask("typed-quiet", "Please be quiet for five minutes"), 2,
                )
                assert quiet.status_code == 200 and quiet.json()["action"] == "silence"
                assert not quiet.json()["text"]
                assert rt.conversation.timed_quiet_active(robot)
                assert not rt.pet.status(robot)["manual_quiet"]
            assert speaker.playback_key(robot) is None
            assert speaker.take_audio(robot, key, "mac") is None
            assert not speaker.finish_playback(robot, key, "mac", True)
            receipt = speaker.last_playback_receipt_for(robot)
            assert receipt.status == "aborted" and not receipt.confirmed
            origin = await asyncio.wait_for(pending[0], 2)
            replay = await ask("old-browser-turn", "Old reply.")
            assert origin.status_code == replay.status_code == 200
            assert origin.json() == replay.json()
            assert origin.json()["action"] == "silence" and not origin.json()["text"]

            if interrupt == "typed_quiet":
                clock.wall += 301
                assert not rt.conversation.timed_quiet_active(robot)
            ready.clear()
            pending.append(asyncio.create_task(ask("new-browser-turn", "New reply.")))
            await asyncio.wait_for(ready.wait(), 2)
            fresh_key = speaker.playback_key(robot)
            assert fresh_key and fresh_key != key
            assert speaker.take_audio(robot, fresh_key, "mac") == wav_bytes.getvalue()
            assert not speaker.finish_playback(robot, key, "mac", True)
            assert speaker.finish_playback(robot, fresh_key, "mac", True)
            fresh = await asyncio.wait_for(pending[-1], 2)
            assert fresh.status_code == 200 and fresh.json()["text"] == "New reply."
            assert speaker.last_playback_confirmed_for(robot)
            assert choices == synthesized == ["Old reply.", "New reply."]
        finally:
            for task in pending:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)



@pytest.mark.parametrize(
    "stage", ["fresh", "before_take", "after_take", "camera_off", "source_epoch", "regrant"],
)
async def test_ui_direct_look_expires_only_before_clip_handoff(tmp_path, monkeypatch, stage):
    from desk_robot import pet as pet_module
    from desk_robot import pet_brain

    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    wav = BytesIO()
    with wave.open(wav, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(bytes(320))

    offset = 0.0
    now = pet_module.continuous_monotonic

    def camera_clock():
        return now() + offset

    monkeypatch.setattr(pet_module, "continuous_monotonic", camera_clock)
    monkeypatch.setattr(pet_brain, "continuous_monotonic", camera_clock)
    synth_ready = asyncio.Event()
    trace = []
    sentence = "Blue keys are visible."

    answered = asyncio.Event()
    release = asyncio.Event()

    async def model(request):
        payload = json.loads(request.content)
        if request.url.path == "/api/chat":
            messages = payload["messages"]
            if messages[-1]["role"] == "user":
                trace.append("look")
                return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                    "id": "keys", "function": {"name": "look", "arguments": {"focus": "blue keys"}},
                }]}})
            trace.append("answer")
            assert messages[-1]["role"] == "tool" and messages[-1]["tool_name"] == "look"
            assert "blue key" in messages[-1]["content"]
            assert messages[-2]["tool_calls"][0]["function"]["arguments"]["focus"] == "blue keys"
            if stage == "regrant":
                answered.set()
                await release.wait()
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "action": "speak", "text": sentence, "active_target": "blue keys",
            })}})
        assert request.url.path == "/v1/audio/speech" and payload["input"] == sentence
        trace.append("synthesis")
        synth_ready.set()
        return httpx.Response(200, content=wav.getvalue())

    async with _open_app(app) as (rt, client), httpx.AsyncClient(
        transport=httpx.MockTransport(model), trust_env=False,
    ) as provider:
        csrf = _csrf_from_ui((await client.get("/ui")).text)
        headers = {"X-Desk-Robot-UI-CSRF": csrf}
        rid = "robot-01"
        api = f"/ui/api/pet/{rid}"

        async def post(path, payload):
            return await client.post(api + path, headers=headers, json=payload)

        async def state():
            response = await client.get(api + "/state")
            assert response.status_code == 200, response.text
            return response.json()

        rt.conversation.chat.client = provider
        speaker = rt.conversation.speaker
        speaker.output = Mock()
        speaker.client = provider
        desk = await post("/desk/action", {"action": "reset", "scene": "red_tape_blue_keys"})
        assert desk.status_code == 200
        request = {"text": "What do you see near the blue keys?", "event_id": "keys-in-view"}
        origin = asyncio.create_task(post("/turn", request))
        try:
            if stage == "regrant":
                await asyncio.wait_for(answered.wait(), 2)
                epoch = (await state())["media"]["source_epoch"]
                for enabled in (False, True):
                    response = await post("/permissions", {"camera_enabled": enabled})
                    assert response.status_code == 200
                    media = (await state())["media"]
                    assert media["camera_available"] is enabled
                assert media["source_epoch"] > epoch
                release.set()
                reply = await asyncio.wait_for(origin, 2)
                retry = await asyncio.wait_for(post("/turn", request), 2)
                for response in (reply, retry):
                    assert response.status_code == 200
                    body = response.json()
                    assert body["action"] == "silence" and not body["text"]
                    assert not body["tool_results"]
                assert trace == ["look", "answer"]
                assert speaker.playback_key(rid) is None
                assert not any(
                    m["role"] == "assistant" and m["content"] == sentence
                    for m in rt.conversation.histories.get(rid, ())
                )
                return
            await asyncio.wait_for(synth_ready.wait(), 2)
            prior = await state()
            key = speaker.playback_key(rid)
            assert key
            if stage != "before_take":
                assert speaker.take_audio(rid, key, "mac") == wav.getvalue()
                assert speaker.last_playback_receipt_for(rid).status == "transmitted"

            if stage in {"before_take", "after_take"}:
                offset = rt.pet.max_observation_age + 0.25
            elif stage == "camera_off":
                assert (await post("/permissions", {"camera_enabled": False})).status_code == 200
            elif stage == "source_epoch":
                for source in ("none", "virtual_desk"):
                    response = await post("/media/source", {"source": source})
                    assert response.status_code == 200

            current = await state()
            if stage in {"before_take", "after_take"}:
                assert current["media"]["camera_available"]
                assert current["media"]["source_epoch"] == prior["media"]["source_epoch"]
            elif stage == "source_epoch":
                assert current["media"]["camera_available"]
                assert current["media"]["source_epoch"] > prior["media"]["source_epoch"]
            else:
                assert current["media"]["camera_available"] is (stage == "fresh")
            accepted = stage in {"fresh", "after_take"}
            assert speaker.playback_key(rid) == (key if accepted else None)
            if stage == "before_take":
                assert speaker.take_audio(rid, key, "mac") is None
            assert speaker.finish_playback(rid, key, "mac", True) is accepted
            reply = await asyncio.wait_for(origin, 2)
            assert reply.status_code == 200, reply.text
            body = reply.json()
            if stage == "fresh":
                assert body["action"] == "speak" and body["text"] == sentence
                assert body["active_target"] == "blue keys"
                assert body["tool_results"][0]["data"]["detected"] is True
            else:
                assert body["action"] == "silence" and body["text"] == ""
                assert body["active_target"] is None and not body["tool_results"]
            assert speaker.last_playback_confirmed_for(rid) is accepted
            history = rt.conversation.histories.get(rid, ())
            assert any(
                item["role"] == "assistant" and item["content"] == sentence for item in history
            ) is accepted
            assert speaker.last_playback_receipt_for(rid).status == (
                "completed" if accepted else "aborted"
            )
            assert not speaker.finish_playback(rid, key, "mac", True)
            assert speaker.playback_key(rid) is None
            if stage == "camera_off":
                assert (await post("/permissions", {"camera_enabled": True})).status_code == 200
            retry = await asyncio.wait_for(post("/turn", request), 2)
            assert retry.status_code == 200
            assert retry.json()["action"] == "silence"
            assert not retry.json()["text"] and not retry.json()["tool_results"]
            assert trace == ["look", "answer", "synthesis"]
        finally:
            release.set()
            if not origin.done():
                origin.cancel()
            await asyncio.gather(origin, return_exceptions=True)


async def test_browser_cannot_claim_the_microphone_or_playback(tmp_path, monkeypatch):
    _set_env_tokens(monkeypatch)
    async with _open_app(create_app(_make_settings(tmp_path))) as (_, client):
        hdr = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}
        api = "/ui/api/pet/robot-01"
        assert "playback_key" not in (await client.get(api + "/state")).json()
        for route in ("/listen", "/playback"):
            assert (await client.post(api + route, headers=hdr, json={})).status_code == 404
        payload = {"text": "Hello", "mic_epoch": 1, "voice_generation": 1}
        assert (await client.post(api + "/turn", headers=hdr, json=payload)).status_code == 422


async def test_revoke_while_settings_loading(tmp_path, monkeypatch):
    from desk_robot import api_pet_routes as routes

    op, tool = _set_env_tokens(monkeypatch)
    hdr = {"Authorization": f"Bearer {op}"}
    app = create_app(_make_settings(tmp_path))
    async with _open_app(app) as (rt, client):
        record = rt.memory.record_outcome(
            "robot-01", revision=0, cue="private", chosen_action="speak", outcome="spoken",
        )
        url = "/v1/pet/robot-01/review-selection"
        selected = await client.post(url, headers=hdr, json={"outcome_id": record.id})
        token = selected.json()["selection_id"]
        original = routes._run_memory

        async def revoke_on_read(fn, *args, **kwargs):
            result = await original(fn, *args, **kwargs)
            if fn == rt.memory.get_effective_behavior:
                revoked = await client.delete(f"{url}/{token}", headers=hdr)
                assert revoked.status_code == 200
            return result

        monkeypatch.setattr(routes, "_run_memory", revoke_on_read)
        res = await client.get(f"/v1/review/{token}", headers={"Authorization": f"Bearer {tool}"})
        assert res.status_code == 410 and "private" not in res.text


async def test_visible_objects_come_from_the_interactive_desks_camera(tmp_path, monkeypatch):
    _set_env_tokens(monkeypatch)
    app = create_app(_make_settings(tmp_path))
    async with _open_app(app) as (rt, client):
        hdr = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}
        path = "/ui/api/pet/robot-01/desk/action"
        robot = "robot-01"
        head = rt.coordinator.heads[robot]
        vision = rt.coordinator.vision
        response = await client.post(
            path, headers=hdr, json={"action": "reset", "scene": "red_tape_blue_keys"},
        )
        assert response.status_code == 200
        pixels = await head.snapshot()
        assert await vision.detect(pixels, "red keys") == []
        assert await vision.detect(pixels, "purple keys") == []
        assert await vision.detect(pixels, "mug") == []
        assert len(await vision.detect(pixels, "blue keys")) == 1

        async def look(focus="blue keys"):
            state = rt.pet.turn_states[robot]
            gen = state.on_human_speech_onset().value
            turn = InteractionTurn(robot, gen, "human", f"Find {focus}", is_directed=True)
            calls = [ToolCall(f"look_{gen}", "look", {"focus": focus}, gen)]
            result, = await rt.pet._build_active_tool_registry(robot).execute_batch(
                calls, turn, state,
            )
            assert result.ok
            return result.data

        for label in ("blocks", "blue cubes", "wrapped candies"):
            assert (await look(label))["detected"] is False
        assert (await look("purple blocks"))["reason"] == "unsupported_label"
        assert (await look())["detected"] is True
        near = await look("blue keys near the laptop")
        assert near["target"] == "blue keys"
        assert near["visible_matches"] == ["blue key"]
        miss = await look("red keys")
        assert miss["detected"] is False and not miss["visible_matches"] and not miss["boxes"]
        assert sorted(miss["scene_labels"]) == ["blue key", "red tape"]
        unsupported = await look("purple keys near blue keys")
        assert unsupported["reason"] == "unsupported_label"
        assert not unsupported["visible_matches"] and "detected" not in unsupported
        assert sorted((await look(None))["visible_matches"]) == ["blue key", "red tape"]
        response = await client.post(path, headers=hdr, json={
            "action": "set_occluded", "name": "blue keys", "occluded": True,
        })
        assert response.status_code == 200
        miss = await look()
        assert miss["detected"] is False and miss["scene_labels"] == ["red tape"]
        hidden = await head.snapshot()
        assert await vision.detect(hidden, "blue keys") == []
        assert await rt.pet.scene.compare(pixels, pixels) is None
        change = await rt.pet.scene.compare(pixels, hidden)
        assert change and "blue" in change.description and "red" not in change.description
        await client.post(path, headers=hdr, json={"action": "reset", "scene": "default"})
        assert (await look("blue cubes"))["visible_matches"] == ["blue block"]
        assert (await look("blocks"))["visible_matches"] == ["blue block"]
        await client.post("/ui/api/pet/robot-01/media/source", headers=hdr,
                          json={"source": "none"})
        assert (await look())["captured"] is False


@pytest.mark.parametrize("case", [
    "implicit", "comparative", "explicit_question", "corrected_question", "ambiguous_question",
    "singular_question", "reverse", "reverse_explicit",
])
async def test_ui_look_uses_corrected_target_in_same_turn(tmp_path, monkeypatch, case):
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.vision_model = "test-local-vision"
    speaker = SimulatedSpeaker(confirm_playback=True)
    explicit_question = "Do you see the red keys by the keyboard?"
    corrected_question = (
        "Do you see the blue key?" if case == "singular_question" else "Do you see the blue keys?"
    )
    ambiguous_question = "Can you see both the blue keys and the red keys?"
    previous, corrected = "red keys", "blue keys"
    explicit_focus = case == "reverse_explicit"
    if case in {"reverse", "reverse_explicit"}:
        previous, corrected = "red keys beside blue keys", "blue keys beside red keys"
        corrected_question = "Do you see the blue keys beside the red keys?"
        case = "corrected_question"
    if case == "singular_question":
        case = "corrected_question"
    prompt = {
        "implicit": "Not the red keys, the blue ones. Do you see them?",
        "comparative": "Check the red keys first, then the blue ones instead.",
        "explicit_question": "I'm interested in the blue keys, but first check the red keys.",
        "corrected_question": f"I meant the {corrected} instead of the {previous}.",
        "ambiguous_question": "I want the blue keys. Can you see both sets of keys?",
    }[case]
    contexts: list[dict] = []
    questions: list[str] = []

    class Scene(SimulatedScene):
        async def answer(self, question, frames):
            questions.append(question)
            return {
                explicit_question: "I don't see the red keys by the keyboard.",
                corrected_question: "I see the blue keys.",
                ambiguous_question: "I can only confirm one set.",
                "Briefly describe what you see near red keys.": "I don't see the red keys.",
                "Briefly describe what you see near blue keys.": "I see the blue keys.",
            }[question]

    def model(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        context = json.loads(body["messages"][-1]["content"])
        if context["text"] == f"Let's talk about the {previous}.":
            decision = {
                "action": "speak", "text": "Red keys, got it.",
                "active_target": previous, "tool_calls": [],
            }
        else:
            assert context["text"] == prompt
            contexts.append(context)
            reads = context.get("tool_results", [])
            if not reads:
                args = {
                    "implicit": {},
                    "comparative": {"focus": "red keys"},
                    "explicit_question": {"question": explicit_question},
                    "corrected_question": {"question": corrected_question},
                    "ambiguous_question": {"question": ambiguous_question},
                }[case]
                if explicit_focus:
                    args["focus"] = corrected
                calls = [{"name": "look", "arguments": args}]
                if case == "explicit_question":
                    calls.append({"name": "approach", "arguments": {"target": "desk lamp"}})
                decision = {
                    "action": "tool", "text": "", "active_target": corrected,
                    "tool_calls": calls,
                }
            elif case == "comparative" and len(reads) == 1:
                return httpx.Response(200, json={"message": {
                    "content": "",
                    "tool_calls": [{"function": {
                        "name": "look", "arguments": {"focus": None, "question": " \t "},
                    }}],
                }})
            else:
                evidence = [row["data"] for row in reads if row["name"] == "look"][-1]
                decision = {
                    "action": "speak", "text": evidence["description"],
                    "active_target": None, "tool_calls": [],
                }
        decision["mood"] = "none"
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local:
        runtime = await Runtime.create(
            settings, chat=OllamaChat(settings, local), speaker=speaker, scene=Scene(),
        )
        app = create_app(settings, runtime=runtime)
        async with _open_app(app) as (_, client):
            headers = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}
            path = "/ui/api/pet/robot-01"
            reset = await client.post(
                path + "/desk/action", headers=headers,
                json={"action": "reset", "scene": "red_tape_blue_keys"},
            )
            assert reset.status_code == 200
            prior = await client.post(
                path + "/turn", headers=headers,
                json={"event_id": "discuss_keys", "text": f"Let's talk about the {previous}."},
            )
            assert prior.status_code == 200 and prior.json()["active_target"] == previous
            response = await client.post(
                path + "/turn", headers=headers, json={"event_id": "correct_keys", "text": prompt},
            )
            assert response.status_code == 200, response.text
            result = response.json()
            reads = [item["data"] for item in result["tool_results"] if item["name"] == "look"]
            expected = [("blue keys", True)]
            if case == "comparative":
                expected.insert(0, ("red keys", False))
            elif case == "corrected_question":
                assert questions == [corrected_question]
                assert reads[0]["captured"] and reads[0].get("visible_matches") == ["blue key"]
            elif case == "ambiguous_question":
                assert questions == [ambiguous_question]
                expected = [(None, None)]
                assert "detected" not in reads[0] and "boxes" not in reads[0]
            elif case == "explicit_question":
                expected = [("red keys", False)]
                assert questions == [explicit_question]
                (approach,) = [row for row in result["tool_results"] if row["name"] == "approach"]
                assert not approach["ok"] and "active_motion_and_pose" in approach["error"]
                assert result["motor_authorized"] is False
            observed = [(read["target"], read.get("detected")) for read in reads]
            assert observed == expected, observed
            assert all(read["source"] == "virtual_desk" for read in reads)
            targets = [c["active_target"] for c in contexts]
            assert targets == [previous] + [corrected] * len(reads)
            assert result["turn_generation"] == prior.json()["turn_generation"] + 1
            assert result["text"] == speaker.spoken[-1][1] == reads[-1]["description"]
            assert result["active_target"] == corrected
            state = (await client.get(path + "/state")).json()
            assert state["active_target"] == corrected and state["motion_enabled"] is False


@pytest.mark.parametrize("stage", [
    "current", "first_plan", "detector", "pending_look", "second_plan",
])
async def test_desk_edit_retires_camera_derived_writes(tmp_path, monkeypatch, stage):
    rid = "robot-01"
    settings = _make_settings(tmp_path)
    speaker = SimulatedSpeaker(confirm_playback=True)
    requests = []

    def model(request):
        message = json.loads(request.content)["messages"][-1]
        requests.append(message)
        if len(requests) == 1:
            writes = [{"name": "idea", "arguments": {"summary": "Red keys are here."}}]
            if stage == "first_plan":
                context = json.loads(message["content"])
                assert context["observations"]["latest_change"]["source"] == "virtual_desk"
                media.retire_desk_view(rid)
                calls = writes
            else:
                calls = [{"name": "look", "arguments": {"focus": "red keys"}}]
                if stage != "second_plan":
                    calls += [{"name": "express", "arguments": {"mood": "happy"}}, *writes]
        elif stage == "second_plan" and len(requests) == 2:
            assert message["role"] == "tool" and "red key" in message["content"]
            media.retire_desk_view(rid)
            calls = [{"name": "idea", "arguments": {"summary": "Red keys are here."}}]
        elif stage == "detector":
            (receipt,) = json.loads(message["content"])["tool_results"]
            assert receipt["status"] == "canceled" and not receipt["data"]
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "action": "speak", "text": "I cannot confirm where they are.",
            })}})
        else:
            calls = []
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "action": "tool" if calls else "speak", "text": "" if calls else "Saved.",
            "mood": "none", "active_target": "red keys", "tool_calls": calls,
        })}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local:
        rt = Runtime(settings, chat=OllamaChat(settings, local), speaker=speaker)
        pet, media = rt.pet, rt.virtual_media
        head = pet.heads[rid]
        cue = head.face_event
        events = []
        detect = rt.coordinator.vision.detect

        async def detect_then_edit(image, label):
            hits = await detect(image, label)
            media.retire_desk_view(rid)
            return hits

        async def face(event):
            result = await cue(event)
            if event == "mood:happy":
                events.append(event)
                if stage == "pending_look":
                    media.retire_desk_view(rid)
            return result

        monkeypatch.setattr(head, "face_event", face)
        if stage == "detector":
            monkeypatch.setattr(rt.coordinator.vision, "detect", detect_then_edit)
        try:
            if stage == "first_plan":
                state = pet.states[rid]
                state.enabled = True
                pet.voice_monitor_ready = False
                pet._consider_speech(
                    rid, SceneChange("object", "red keys", 0.97), state.generation,
                    camera_derived=True, camera_generation=media.desk_epoch(rid),
                )
            reply = await pet.run_brain_turn(rid, InteractionTurn(
                rid, 0, "human", "Save where the keys are.", is_directed=True,
                source_event_id="red-keys",
            ))
            assert bool(events) == (stage in {"pending_look", "current"})
            assert len(requests) == (2 if stage in {"current", "detector", "second_plan"} else 1)
            ideas = [idea.summary for idea in rt.memory.list_active_ideas(rid)]
            if stage == "current":
                assert reply.tool_results[0]["data"]["detected"] and reply.text == "Saved."
                assert ideas == ["Red keys are here."]
            elif stage == "detector":
                assert not ideas and reply.text == "I cannot confirm where they are."
            else:
                assert not ideas and not speaker.spoken and reply.action == "silence"
                assert not reply.text and not reply.tool_results and not reply.active_target
        finally:
            await rt.close()


@pytest.mark.parametrize("change", ["desk_edit", "regrant"])
async def test_queued_approach_keeps_look_authority_across_own_motion(tmp_path, change):
    rid = "robot-01"
    settings = _make_settings(tmp_path)
    jobs = []

    class Chat:
        async def decide(self, context, tools, *, turn_generation):
            if not context.get("tool_results"):
                return BrainDecision(action="tool", tool_calls=(
                    ToolCall("see", "look", {"focus": "red keys"}),
                    ToolCall("move", "approach", {"target": "red keys"}),
                ))
            return BrainDecision(action="silence")

    async def approach(robot_id, *, turn_current, **kwargs):
        assert turn_current()
        jobs.append(turn_current)
        return SimpleNamespace(id="route", state="queued")

    rt = Runtime(settings, chat=Chat(), speaker=SimulatedSpeaker())
    try:
        pet = rt.pet
        state = pet.states[rid]
        state.enabled = True
        await pet._touch_from_body(rid, state.generation)
        settings.robot(rid).motion_enabled = True
        pet.spatial = SimpleNamespace(states={
            rid: SimpleNamespace(grid=SimpleNamespace(anchored=True), envelope=object()),
        })
        rt.coordinator.approach = approach
        result = await pet.run_brain_turn(rid, InteractionTurn(
            rid, 0, "human", "Look for and approach the red keys.", is_directed=True,
        ))
        assert result.tool_results[0]["data"]["detected"]
        assert result.tool_results[1]["data"]["dispatched"]
        (current,) = jobs
        head = pet.heads[rid]
        world = rt.world_for(rid)
        start = world.x_mm
        await head.command("arm")
        await head.command("drive 40 40 120")
        world.step(120)
        assert world.x_mm > start and current()
        if change == "desk_edit":
            rt.virtual_media.retire_desk_view(rid)
        else:
            rt.virtual_media.set_camera_enabled(rid, False)
            rt.virtual_media.set_camera_enabled(rid, True)
        assert not current()
    finally:
        await rt.close()


@pytest.mark.parametrize("source", ["virtual_desk", "webcam"])
@pytest.mark.parametrize("stage", ["inflight", "installed", "ordinary-hide"])
async def test_reset_retires_decoded_onboard_frame(tmp_path, monkeypatch, source, stage):
    from desk_robot import pet_camera

    _set_env_tokens(monkeypatch)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    async with _open_app(create_app(cfg)) as (rt, client):
        rid = cfg.robots[0].id
        media, head, state = rt.virtual_media, rt.coordinator.heads[rid], rt.pet.states[rid]
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}
        media.set_camera_enabled(rid, True)
        media.set_source(rid, source)
        head._clock = None
        if source == "webcam":
            webcam = media.ingest_frame(rid, await head.snapshot(), source="webcam")
        revision = media.desk_view_revision(rid)
        generation = state.generation
        entered, release = Event(), Event()
        reduce_frame = state.gate._reduced
        decoded = []

        def hold(jpeg):
            gray = reduce_frame(jpeg)
            decoded.append(gray)
            entered.set()
            assert release.wait(5)
            return gray

        async def end_cycle(_):
            state.enabled = False

        monkeypatch.setattr(pet_camera, "asyncio", SimpleNamespace(
            sleep=end_cycle, to_thread=asyncio.to_thread, CancelledError=asyncio.CancelledError,
        ))
        observe = state.gate.observe_reduced
        baselines = []

        def accept(jpeg, gray):
            baselines.append(state.gate._pixel_baseline)
            return observe(jpeg, gray)

        accepted = Mock(side_effect=accept)
        monkeypatch.setattr(state.gate, "observe_reduced", accepted)
        monkeypatch.setattr(state.gate, "_reduced", hold)
        if stage != "inflight":
            release.set()
        state.enabled = True
        task = asyncio.create_task(rt.pet._observe(rid, generation))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            if stage != "inflight":
                await asyncio.wait_for(task, 3)
                assert state.last_error is None and baselines == [None]
                assert state.gate._pixel_baseline == decoded[0]
            action = {"action": "reset", "scene": "red_tape_blue_keys"}
            if stage == "ordinary-hide":
                action = {"action": "set_occluded", "name": "red keys", "occluded": True}
            response = await client.post(
                f"/ui/api/pet/{rid}/desk/action", headers=csrf, json=action,
            )
            assert response.raise_for_status().json()["pet_generation"] == generation
            assert media.desk_view_revision(rid) > revision and rt.pet.heads[rid] is head
            if source == "webcam":
                assert media.latest_frame(rid) is webcam and media.current_frame(rid, webcam)
        finally:
            release.set()
            await asyncio.wait_for(task, 3)
        assert state.last_error is None and len(decoded) == 1
        fresh = await head.snapshot()
        assert decoded[0] != reduce_frame(fresh)
        assert accepted.call_count == int(stage != "inflight"), (source, state.stale_camera_events)
        accepted.reset_mock()
        state.enabled = True
        await asyncio.wait_for(rt.pet._observe(rid, generation), 3)
        assert state.last_error is None and accepted.call_count == 1
        assert accepted.call_args.args[1] == reduce_frame(fresh)
        expected = decoded[0] if stage == "ordinary-hide" else None
        assert (baselines[-1] is None) == (expected is None), (stage, source)
        assert baselines[-1] == expected


async def test_camera_switch_retires_old_observations_but_keeps_simulated_vision(
    tmp_path, monkeypatch,
):
    from desk_robot import pet_camera

    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    async with _open_app(create_app(settings)) as (rt, _):
        rid = "robot-01"
        pet, media = rt.pet, rt.virtual_media
        head = rt.coordinator.heads[rid]
        jpeg = await head.snapshot()
        old = pet._sync_visual_generation(rid)
        media.set_source(rid, "none")
        with pytest.raises(ValueError, match="source"):
            media.ingest_frame(rid, jpeg, source="webcam")
        observed = []

        async def capture():
            observed.append(media.status(rid)["source"])
            return jpeg

        state = pet.states[rid]

        async def finish_cycle(_):
            state.enabled = False

        admitted = Mock(wraps=state.gate.observe_reduced)
        monkeypatch.setattr(state.gate, "observe_reduced", admitted)
        monkeypatch.setattr(head, "snapshot", capture)
        monkeypatch.setattr(pet_camera, "asyncio", SimpleNamespace(
            sleep=finish_cycle, to_thread=asyncio.to_thread, CancelledError=asyncio.CancelledError,
        ))
        for source in ("none", "webcam", "virtual_desk"):
            media.set_source(rid, source)
            state.enabled = True
            await pet._observe(rid, state.generation)
            assert state.last_error is None
            assert admitted.call_count == len(observed)
        assert observed == ["webcam", "virtual_desk"]
        assert not pet._camera_generation_current(rid, old)
        prior = pet._sync_visual_generation(rid)
        media.set_camera_enabled(rid, False)
        state.enabled = True
        await pet._observe(rid, state.generation)
        assert state.last_error is None
        assert admitted.call_count == 3
        assert observed == ["webcam", "virtual_desk", "virtual_desk"]
        assert not pet._camera_generation_current(rid, prior)
        assert media.latest_frame(rid) is None


async def test_change_virtual_body_retires_pose_turn_audio_and_motion(tmp_path, monkeypatch):
    _set_env_tokens(monkeypatch)
    app = create_app(_make_settings(tmp_path))
    rid = "robot-01"
    api = "/ui/api/pet/" + rid
    async with _open_app(app) as (rt, client):
        headers = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}
        old = rt.device_sessions.current(rid)
        robot = rt.settings.robot(rid)
        robot.motion_enabled = True
        await old.head.command("arm")
        await old.head.command("drive 40 40 100")
        turn = rt.pet.turn_states[rid]
        old_gen = turn.generation
        old_mic = rt.virtual_media.status(rid)["mic_epoch"]
        old_epoch = rt.virtual_media.desk_epoch(rid)
        project = rt.memory.create_project(rid, "Play", "One step", source_event_id="game")
        res = await client.post(api + "/desk/action", headers=headers, json={"action": "swap_body"})
        assert res.status_code == 200, res.text
        new = rt.device_sessions.current(rid)
        assert new.session_epoch > old.session_epoch and new.device_id != old.device_id
        assert new.head is rt.pet.heads[rid] is rt.coordinator.heads[rid]
        assert rt.world_for(rid) is new.head.world
        assert not robot.motion_enabled and not new.head.world.armed
        assert not old.head.world.armed and old.head.world.motor == (0, 0)
        assert turn.generation > old_gen
        assert rt.virtual_media.status(rid)["mic_epoch"] > old_mic
        assert not rt.pet._camera_generation_current(rid, old_epoch)
        assert rt.memory.get_project(rid, project.id) is not None


@pytest.mark.parametrize("change", ["reset", "swap_body"])
async def test_fresh_fuel_after_desk_change(tmp_path, monkeypatch, change):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    rt = Runtime(cfg, chat=SimulatedChat(), speaker=SimulatedSpeaker())
    rid = cfg.robots[0].id
    async with _open_app(create_app(cfg, runtime=rt)) as (_, client):
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}

        async def sample(elapsed_ms):
            head = rt.coordinator.heads[rid]
            head._clock = None
            head.world.step(elapsed_ms)
            response = await client.get(
                f"/v1/robots/{rid}/aux", headers={"Authorization": f"Bearer {token}"},
            )
            raw = response.raise_for_status().json()
            power = raw["power"]
            assert power["fuel_valid"] and power["fuel_age_ms"] < 500
            return raw["force"]["boot_id"], power["fuel_seq"]

        before = await sample(1000)
        assert before[1] >= 5
        initial = await rt.pet._proactive_tool_receipt(rid, "aux_status")
        assert "fuel_gauge" in initial["data"]
        response = await client.post(
            f"/ui/api/pet/{rid}/desk/action", headers=csrf, json={"action": change},
        )
        response.raise_for_status()
        # Allow a new conversion even if a scene-only reset keeps the clock.
        after = await sample(250)
        assert (before[0] == after[0]) == (change == "reset")
        fresh = await rt.pet._proactive_tool_receipt(rid, "aux_status")
        assert "fuel_gauge" in fresh["data"], (before, after, sorted(fresh["data"]))


@pytest.mark.parametrize("change", ["undock", "reset"])
async def test_three_new_clear_samples_after_desk_change(tmp_path, monkeypatch, change):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    rid = cfg.robots[0].id
    auth = {"Authorization": f"Bearer {token}"}
    async with _open_app(create_app(cfg)) as (rt, client):
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}
        head = rt.coordinator.heads[rid]
        head._clock = None
        state = rt.pet.states[rid]
        generation = state.generation

        async def action(**payload):
            response = await client.post(
                f"/ui/api/pet/{rid}/desk/action", headers=csrf, json=payload,
            )
            response.raise_for_status()

        async def observe(ms):
            assert state.enabled and state.generation == generation and rt.pet.heads[rid] is head
            head.world.step(ms)
            sample = await head.aux_status()
            assert sample["dock"]["valid"] and sample["dock"]["age_ms"] < 500
            await rt.pet._observe_aux(rid, generation, sample, source_head=head)
            status = (await client.get(f"/v1/pet/{rid}", headers=auth)).raise_for_status().json()
            assert not status["charging_verified"] and not cfg.robot(rid).motion_enabled
            return sample, status

        # Drive the production observer directly, without a concurrent polling loop.
        state.enabled = True
        try:
            await action(
                action="set_dock_state", seated=True, contact=True, charging_current_ma=450,
            )
            seated, initial = await observe(10_000)
            assert seated["dock"]["seq"] > 31
            assert initial["dock_seated"] and initial["dock_motion_inhibited"]
            assert rt.coordinator.dock_inhibited(rid)
            if change == "reset":
                await action(action="reset")
            else:
                await action(
                    action="set_dock_state", seated=False, contact=False, charging_current_ma=0,
                )

            readings = []
            for _ in range(3):
                packet, view = await observe(1000)
                assert packet["force"]["boot_id"] == seated["force"]["boot_id"]
                pins = ("left_seated", "right_seated", "input_good", "charge_indicated")
                assert not any(packet["dock"][p] for p in pins)
                readings.append((
                    packet["dock"]["seq"], view["dock_seated"], view["dock_motion_inhibited"],
                ))
            trace = seated["dock"]["seq"], readings
            assert [r[2] for r in readings] == [True, True, False], trace
            assert all(r[1] is False for r in readings) and not rt.coordinator.dock_inhibited(rid)
        finally:
            state.enabled = False


@pytest.mark.parametrize("red_visible", [True, False], ids=["red-present", "blue-instead"])
async def test_same_query_tracks_selected_pixels(tmp_path, monkeypatch, red_visible):
    from PIL import Image

    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings.vision_model = ""
    speaker = SimulatedSpeaker(confirm_playback=True)
    question, focus = "Can you see the red keys?", "red keys"
    yes, no = "I see a red key.", "I do not see a matching red key."
    roles, selected = [], []

    def model(request):
        messages = json.loads(request.content)["messages"]
        tail = messages[-1]
        roles.append(tail["role"])
        if tail["role"] == "user":
            assert json.loads(tail["content"])["text"] == question
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "id": "same-look", "function": {"name": "look", "arguments": {"focus": focus}},
            }]}})
        assert tail["role"] == "tool" and tail["tool_name"] == "look"
        assert messages[-2]["tool_calls"][0]["function"]["arguments"]["focus"] == focus
        # Respond from the projected receipt, not the fixture's target identity.
        if tail["content"].startswith("red key."):
            text = yes
        else:
            assert tail["content"].startswith("No matching items in view.")
            text = no
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "action": "speak", "text": text,
        })}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local:
        runtime = await Runtime.create(settings, chat=OllamaChat(settings, local), speaker=speaker)
        async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
            rid = "robot-01"
            hdr = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}
            path = f"/ui/api/pet/{rid}"
            reset = await client.post(
                path + "/desk/action", headers=hdr, json={"action": "reset", "scene": "default"},
            )
            reset.raise_for_status()
            world = rt.coordinator.heads[rid].world
            world.move_object("blue keys", 520, 300)
            world.set_occluded("blue keys" if red_visible else "red keys", True)
            jpeg = world.render_pet_camera()
            with Image.open(BytesIO(jpeg)) as im:
                r, g, b = im.convert("RGB").getpixel((160, 119))
            assert (r - max(g, b) if red_visible else b - max(r, g)) > 100
            detect = rt.coordinator.vision.detect

            async def observe(pixels, label):
                selected.append((pixels, label))
                return await detect(pixels, label)

            monkeypatch.setattr(rt.coordinator.vision, "detect", observe)
            response = (await client.post(path + "/turn", headers=hdr, json={
                "event_id": "same-query", "text": question,
            })).raise_for_status().json()
            assert roles == ["user", "tool"]
            assert len(selected) == 1 and selected[0][1] == focus
            assert selected[0][0] == jpeg
            row, = [item for item in response["tool_results"] if item["name"] == "look"]
            data = row["data"]
            assert row["ok"] and data["source"] == "virtual_desk" and data["captured"]
            assert data["detected"] is red_visible
            assert data["visible_matches"] == (["red key"] if red_visible else [])
            if not red_visible:
                assert "blue key" in data["scene_labels"]
                assert "reason" not in data and not data["boxes"]
            assert response["text"] == speaker.spoken[-1][1] == (yes if red_visible else no)


@pytest.mark.parametrize("case", ["desk", "webcam", "proposal"])
async def test_identical_pixels_do_not_transfer_project_authority(tmp_path, monkeypatch, case):
    import base64

    from test_project_brain_tool_outcome import _native_project_calls, _project_app
    from test_project_week import _activity_prompt, _look_call, _measure_activity, _say, _set_scene

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.vision_model = "fixture-vision"
    rid = "robot-01"
    api = f"/ui/api/pet/{rid}"
    desk = case == "desk"
    caption = "A blue key is visible."
    images = []

    def model(request):
        body = json.loads(request.content)
        if body["model"] == settings.vision_model:
            encoded, = body["messages"][0]["images"]
            images.append(base64.b64decode(encoded, validate=True))
            return _say(json.dumps({
                "answer": caption, "visually_supported": True, "confidence": 0.9,
            }))
        context = _activity_prompt(request)
        rows = context.get("tool_results", [])
        if not rows:
            call = _look_call()
            call["function"]["arguments"] = {
                "view": "virtual_desk" if desk else "selected", "focus": "blue key",
            }
            return httpx.Response(200, json={"message": {"tool_calls": [call]}})
        if rows[-1]["name"] == "look":
            project, = context["active_projects"]
            edit = {"op": "update_project", "project_id": project["id"]}
            if case == "proposal":
                edit["summary"] = rows[-1]["data"]["description"]
            else:
                edit["look_call_id"] = rows[-1]["call_id"]
            return _native_project_calls([edit])
        return _say('{"action":"silence"}')

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(settings, token, provider) as (rt, post, _, _),
    ):
        rt.pet.scene.client = provider
        await _set_scene(post, "red_tape_blue_keys")
        await post(api + "/permissions", {"camera_enabled": True})
        meta = await post(api + "/media/source", {"source": "webcam"})
        pixels = rt.coordinator.heads[rid].world.render_pet_camera()
        uploaded = await post(api + "/media/frame", {
            "source": "webcam", "expected_epoch": meta["source_epoch"],
            "jpeg_base64": base64.b64encode(pixels).decode("ascii"),
        })
        assert uploaded["accepted"] and not uploaded["can_locate_on_virtual_desk"]
        before = rt.memory.create_project(rid, "Desk journal")
        *_, receipts = await _measure_activity(rt, desk=False)
        look, write = receipts
        assert look["ok"] and images == [pixels]
        assert look["data"]["source"] == ("virtual_desk" if desk else "webcam")
        assert look["data"]["description"] == caption
        assert look["data"]["can_locate_on_virtual_desk"] is desk
        assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(rid)

    saved = MemoryStore(settings.memory_dir, [rid]).get_project(rid, before.id)
    if case == "webcam":
        assert not write["ok"] and write["project_result"] == "project_observation_unavailable"
        assert saved == before
    else:
        assert write["ok"] and saved.revision == before.revision + 1
        assert bool(write["data"].get("observation_recorded")) is desk
        if desk:
            assert saved.observed_label == "blue key" and saved.observation_source == "virtual_desk"
        else:
            assert saved.summary == caption and saved.observation_event_id is None
            assert saved.observed_label is None and saved.observed_at is None
