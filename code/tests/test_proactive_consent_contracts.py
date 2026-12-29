"""Consolidated proactive consent contract tests."""

from __future__ import annotations

import asyncio
import inspect
import json
import shutil
import subprocess
import time
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from desk_robot import pet as pet_module
from desk_robot.api_readonly_planner import (
    _PlanContext,
    _revalidate_context,
    _revalidate_selected_grants,
)
from desk_robot.brain_context import repeated_spontaneous_line
from desk_robot.conversation_consent import GroupContextConsent
from desk_robot.operations import bounded_head_reply
from desk_robot.pet import PetController, PetState
from desk_robot.sensor_event_contract import PHYSICAL_INITIATIVE_KINDS
from desk_robot.vision import OllamaScene, SceneChange
from fastapi import HTTPException
from PIL import Image, ImageDraw, ImageFilter

# --- Merged from test_nfc_recovery_provenance.py ---

ROOT = Path(__file__).resolve().parents[2]
ACCESSORIES = ROOT / "code/firmware/body/lib/AccessorySensors"


def test_nfc_transport_failure_preserves_confirmed_presentation(tmp_path):
    """A failed ACK must not manufacture a second physical tag arrival."""
    compiler = shutil.which("c++")
    if compiler is None:
        pytest.skip("C++17 compiler unavailable for PN532 host regression")
    source = tmp_path / "nfc_recovery.cc"
    binary = tmp_path / "nfc_recovery"
    source.write_text(
        r'''#include <cstdint>
#include "AccessoryReadings.h"

int main() {
  desk_robot::NfcRaw sample{};
  constexpr std::uint32_t a = 0x12345678U;
  constexpr std::uint32_t b = 0xFEDCBA98U;
  sample.completed_scan(true, a, 4, 100);
  if (!sample.valid || !sample.tag_visible || sample.tag_token != a ||
      sample.tag_events != 1 || sample.scan_seq != 1) return 1;

  // PN532 rejects an ACK or transport read while A stays on the antenna.
  sample.transport_failed();
  if (sample.valid || sample.present || sample.tag_visible ||
      sample.tag_token != 0 || sample.uid_length != 0 || sample.tag_events != 1 ||
      sample.scan_seq != 1 || sample.at_ms != 100) return 2;
  sample.transport_failed();
  sample.completed_scan(true, a, 4, 200);
  if (!sample.valid || sample.tag_events != 1 ||
      sample.scan_seq != 2 || sample.at_ms != 200) return 3;

  // A different UID is genuinely new, even without an intervening absent scan.
  sample.transport_failed();
  sample.completed_scan(true, b, 7, 300);
  if (sample.tag_events != 2 || sample.tag_token != b ||
      sample.uid_length != 7 || sample.scan_seq != 3) return 4;

  // Only a complete valid Absent followed by Present(B) creates another edge.
  sample.completed_scan(false, 0, 0, 400);
  if (sample.tag_visible || sample.tag_token != 0 || sample.uid_length != 0 ||
      sample.tag_events != 2 || sample.scan_seq != 4) return 5;
  sample.completed_scan(true, b, 7, 500);
  if (sample.tag_events != 3 || sample.scan_seq != 5) return 6;

  // Wrap may not reuse zero, which is the unset sequence sentinel.
  sample.scan_seq = 0xffffffffU;
  sample.completed_scan(false, 0, 0, 600);
  if (sample.scan_seq != 1 || sample.tag_events != 3) return 7;
  return 0;
}
''',
        encoding="utf-8",
    )
    command = [
        compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
        "-I", str(ACCESSORIES), str(source), "-o", str(binary),
    ]
    built = subprocess.run(
        command, capture_output=True, text=True, check=False, timeout=30,
    )
    assert built.returncode == 0, (
        f"PN532 host fixture compile failed: {' '.join(command)}\n"
        f"{built.stdout}\n{built.stderr}"
    )
    ran = subprocess.run(
        [str(binary)], capture_output=True, text=True, check=False, timeout=5,
    )
    assert ran.returncode == 0, (
        f"PN532 edge invariant {ran.returncode} failed: {ran.stderr}"
    )


def test_nfc_runtime_uses_the_provenance_helper_after_bad_ack():
    """The poller must invalidate live evidence without inventing an arrival."""
    source = (ACCESSORIES / "AccessorySensors.cpp").read_text()
    poll = source.split("void AccessorySensors::nfc_poll(", 1)[1].split(
        "void AccessorySensors::", 1
    )[0]
    assert "tag.transport_failed();" in poll
    assert "ready != 1 || !pn532_ack(frame, 7)" in poll
    assert "if (ready != 1 ||" in poll
    assert "tag.completed_scan(result == Pn532TagResult::Present," in poll
    assert "tag.tag_visible = false;" not in poll
    assert "tag.tag_events =" not in poll


# --- Merged from test_operations.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("seconds", [float("nan"), float("inf"), -1, 0, True, 10**400, "1"])
async def test_invalid_timeout_rejects_completed_reply(seconds):
    receipt = asyncio.get_running_loop().create_future()
    receipt.set_result({"ok": True})
    with pytest.raises(TimeoutError, match="Receipt expired"):
        await bounded_head_reply(receipt, seconds=seconds, timeout_message="Receipt expired")


@pytest.mark.asyncio
async def test_invalid_timeout_closes_unscheduled_coroutine():
    async def reply():
        pytest.fail("Expired operation must not start")

    request = reply()
    try:
        with pytest.raises(TimeoutError, match="Receipt expired"):
            await bounded_head_reply(request, seconds=0, timeout_message="Receipt expired")
        assert inspect.getcoroutinestate(request) == inspect.CORO_CLOSED
    finally:
        request.close()


@pytest.mark.asyncio
async def test_invalid_timeout_cancels_existing_pending_future():
    receipt = asyncio.get_running_loop().create_future()
    with pytest.raises(TimeoutError, match="Receipt expired"):
        await bounded_head_reply(receipt, seconds=-1, timeout_message="Receipt expired")
    assert receipt.cancelled()


@pytest.mark.asyncio
async def test_positive_timeout_preserves_completed_reply():
    receipt = asyncio.get_running_loop().create_future()
    receipt.set_result({"ok": True})
    assert await bounded_head_reply(receipt, seconds=1, timeout_message="Receipt expired") == {
        "ok": True,
    }


# --- Merged from test_pet_putdown_provenance.py ---

@pytest.mark.parametrize(("fault", "lift_evidence", "putdown"), [
    ("front_obstacle", False, False),
    ("bus_failure", False, False),
    ("floor_out_of_range", False, False),
    ("floor_out_of_range", True, True),
])
def test_putdown_requires_prior_possible_lift(fault, lift_evidence, putdown):
    state = PetState(enabled=True, generation=4)
    state.handling_gate.upright_at = 11.0
    state.handling_gate.reference = (0.0, 0.0, 1.0)
    events, stops = [], []

    async def stop(robot_id):
        stops.append(robot_id)

    async def store(robot_id, change, **kwargs):
        pass

    pet = SimpleNamespace(
        states={"pet": state}, on_local_fault=stop, _store_observation=store,
        _persist_body_observation=store,
        _notify_sensor=lambda _, kind, **kwargs: events.append(kind),
    )

    async def observe(name, ready, at, **extra):
        body = {"safety": {"required": True, "ready": ready, "fault": name}, **extra}
        await PetController._observe_body_safety(pet, "pet", 4, body, received_at=at)

    async def scenario():
        await observe("none", True, 10.0)
        extra = {
            "ranges": {"mm": [200, 200, 35, 35, 100], "valid_mask": 31, "age_ms": [20] * 5},
            "imu": {"valid": True, "age_ms": 20, "acc": [0, 0, 16384]},
        } if lift_evidence else {}
        await observe(fault, False, 11.0, **extra)
        await observe("none", True, 10.5)
        assert events == ["safety_fault"]
        state.handling_gate.upright_at = 12.0
        await observe("none", True, 12.0,
                      imu={"valid": True, "age_ms": 0, "acc": [0, 0, 16384]},
                      ranges={"mm": [40] * 5, "valid_mask": 31, "age_ms": [0] * 5})
        await observe("none", True, 13.0)
        assert events == ["safety_fault"] + (["stable_putdown"] if putdown else [])
        assert stops == ["pet"]
        assert state.lift_reference is None

    asyncio.run(scenario())


# --- Merged from test_priority_consent_matrix.py ---

@pytest.mark.parametrize("quiet", [False, True])
@pytest.mark.parametrize("human_active", [False, True])
@pytest.mark.parametrize("camera_muted", [False, True])
@pytest.mark.parametrize("peer_enabled", [False, True])
@pytest.mark.parametrize("memory_revoked", [False, True])
def test_priority_consent_matrix(
    quiet, human_active, camera_muted, peer_enabled, memory_revoked,
):
    settings = SimpleNamespace(
        mode="hardware",
        fleet_text_sharing_enabled=peer_enabled,
        voice_memory_tools_enabled=not memory_revoked,
        voice_vision_tools_enabled=not camera_muted,
        room_station_context_enabled=False,
        fleet_sharing_consent_generation=3,
        voice_memory_consent_generation=5,
        camera_consent_generation=7,
        room_station_consent_generation=11,
    )
    fence = GroupContextConsent.capture(settings, has_multimodal=True)
    assert fence.sharing_generation == (3 if peer_enabled else None)
    assert fence.camera_generation == (7 if peer_enabled and not camera_muted else None)
    assert not fence.revoked(private_memory_current=True)

    # Direct user query revalidation fails closed (403) when admitted camera or
    # memory consent is revoked after snapshot capture.
    app = SimpleNamespace(state=SimpleNamespace(runtime=SimpleNamespace(multimodal=None)))
    snapshot = _PlanContext(
        visual=None,
        turn_at_request=None,
        camera_context_used=not camera_muted,
        camera_consent_generation=settings.camera_consent_generation,
        camera_granted_at_request=not camera_muted,
        room_current=None,
        room_consent_generation=settings.room_station_consent_generation,
        memory_granted_at_request=True,
        memory_consent_generation=settings.voice_memory_consent_generation,
        context="",
    )
    _revalidate_context(app, settings, "robot-01", snapshot)
    if memory_revoked:
        with pytest.raises(HTTPException) as exc:
            _revalidate_selected_grants(
                settings, snapshot, [{"route": "voice-context"}],
                {"voice-context": True, "look": False},
            )
        assert exc.value.status_code == 403
    else:
        _revalidate_selected_grants(
            settings, snapshot, [{"route": "voice-context"}],
            {"voice-context": True, "look": False},
        )
        settings.voice_memory_tools_enabled = False
        with pytest.raises(HTTPException) as exc:
            _revalidate_selected_grants(
                settings, snapshot, [{"route": "voice-context"}],
                {"voice-context": True, "look": False},
            )
        assert exc.value.status_code == 403
        settings.voice_memory_tools_enabled = True

    # Regranting a camera must not resurrect an admitted old camera generation.
    settings.voice_vision_tools_enabled = False
    with pytest.raises(HTTPException) as exc:
        _revalidate_selected_grants(
            settings,
            SimpleNamespace(**{**snapshot.__dict__, "camera_granted_at_request": True}),
            [{"route": "look"}],
            {"voice-context": False, "look": True},
        )
    assert exc.value.status_code == 403
    settings.camera_consent_generation += 1
    settings.voice_vision_tools_enabled = True
    assert fence.revoked(private_memory_current=True) is (peer_enabled and not camera_muted)
    # Revoked peer sharing is independent of camera grant and quiet state.
    settings.fleet_text_sharing_enabled = False
    settings.fleet_sharing_consent_generation += 1
    settings.fleet_text_sharing_enabled = True
    assert fence.revoked(private_memory_current=True) is peer_enabled
    assert fence.revoked(private_memory_current=False)


# --- Merged from test_proactive_pickup_contract.py ---

@pytest.mark.parametrize("kind", sorted(
    PHYSICAL_INITIATIVE_KINDS | set(pet_module._VISUAL_INITIATIVE_MIN_CONFIDENCE)
    | {"activity_reconsideration"}
))
async def test_pickup_context_never_substitutes_a_stock_line(fleet, tmp_path, kind):
    """Every trigger must consult the model and honor silence or its exact words."""
    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.pet_brain import ProactiveTurnContext
    from desk_robot.proactive_brain import BrainDecision, InteractionTurn
    from desk_robot.simulator import SimulatedScene, SimulatedSpeaker

    replies = [None, "Shall we finish that chess game?"]
    prompts = []

    class StructuredChat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            prompts.append(context)
            reply = replies.pop(0)
            if reply is None:
                return BrainDecision(action="silence", mood="none", turn_generation=turn_generation)
            return BrainDecision(
                action="speak", text=reply, mood="none", turn_generation=turn_generation,
            )

    rid = fleet.robots[0].id
    memory = MemoryStore(tmp_path, [r.id for r in fleet.robots])
    conv = Conversation(fleet, StructuredChat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(fleet, {}, conv, memory, SimulatedScene())
    context = SimpleNamespace(
        recent="The user and robot were playing chess.",
        core="",
        interaction="Possible upright lift; not confirmed pickup. Chess game unfinished.",
    )
    change = SceneChange(kind, "Fresh contextual evidence", 1.0)
    scheduled = kind == "activity_reconsideration"
    try:
        for expected in (None, "Shall we finish that chess game?"):
            turn = InteractionTurn(
                robot_id=rid,
                turn_generation=0,
                role="initiative" if scheduled else "observation",
                text=(
                    "Scheduled activity check."
                    if scheduled
                    else f"{kind}: Fresh contextual evidence"
                ),
                is_directed=False,
            )
            proactive = ProactiveTurnContext(
                change=change,
                context=context,
                generation=0,
                offered_at=time.monotonic(),
                offered_continuous_at=None,
                offered_quiet_revision=None,
                offered_deep_focus_revision=None,
                offered_job_revision=None,
                scheduled_activity=scheduled,
                non_focus_exempt=True,
                recent_memory=(),
                grants=pet._capture_proactive_grants(rid, camera_consent_generation=None),
                private_memory_allowed=False,
                live_context_used=False,
                room_context_used=False,
                camera_derived=False,
                camera_generation=None,
                camera_context_generation=None,
                permitted=lambda: True,
                newer_human_turn=lambda: False,
                evidence=pet_module.ProactiveEvidence(),
            )
            decision = await pet.run_brain_turn(
                rid, turn, proactive=proactive, evaluate_only=True,
            )
            actual = decision.text if decision.action == "speak" else None
            assert actual == expected
        assert len(prompts) == 2
        assert all("Possible upright lift" in ctx.get("interaction_cues", "") for ctx in prompts)
        assert not replies
    finally:
        await pet.close()


@pytest.mark.parametrize("candidate", [
    "You picked me up!",
    "YOU PICKED ME UP?",
    "  You   picked me up.  ",
])
def test_pickup_line_dedup_is_independent_of_trigger(candidate):
    """The previous transmission may be from any trigger, including native speech."""
    previous = ("You picked me up!",)
    assert repeated_spontaneous_line(
        candidate, (), now_wall=100.0, recent_transmitted=previous,
    )
    assert not repeated_spontaneous_line(
        "Shall we finish that chess game?", (), now_wall=100.0,
        recent_transmitted=previous,
    )


# --- Merged from test_proactive_visual_detail.py ---

def _jpeg(image):
    output = BytesIO()
    image.save(output, "JPEG", quality=25)
    return output.getvalue()


def _clear():
    image = Image.new("RGB", (128, 96), "gray")
    ImageDraw.Draw(image).rectangle((56, 42, 72, 54), fill=(150, 150, 150))
    return image


@pytest.mark.parametrize("condition", ["dark", "overexposed", "covered", "blurred"])
async def test_proactive_comparison_rejects_near_flat_latest_image(condition):
    images = {
        "dark": Image.new("RGB", (128, 96), "black"),
        "overexposed": Image.new("RGB", (128, 96), "white"),
        "covered": Image.new("RGB", (128, 96), (70, 40, 20)),
        "blurred": _clear().filter(ImageFilter.GaussianBlur(20)),
    }
    calls = []

    def handler(request):
        calls.append(request)
        # Deliberately untrustworthy, confident VLM: it must not even be asked.
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "notable": True, "kind": "person",
            "description": "A person appeared", "confidence": 0.99,
        })}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        scene = OllamaScene(client, url="http://local:11434", model="local-vlm")
        assert await scene.compare(_jpeg(_clear()), _jpeg(images[condition])) is None
        assert calls == []
        # Recovery from a flat earlier exposure must not disable useful new frames.
        recovered = await scene.compare(_jpeg(images[condition]), _jpeg(_clear()))
        assert recovered is not None
        assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["status", "aux_status"])
@pytest.mark.parametrize(("travel_s", "fresh"), [(1.4375, True), (1.5, False), (4.0, False)])
async def test_proactive_head_read_does_not_renew_timeout_after_sleep(
    fleet, tmp_path, monkeypatch, tool, travel_s, fresh,
):
    from desk_robot import pet_brain as pet_brain_module
    from desk_robot.brain_context import compose_brain_context
    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall
    from desk_robot.simulator import SimulatedScene, SimulatedSpeaker

    rid = fleet.robots[0].id
    awake, continuous = 100.0, 500.0
    reads, decisions, received = [], [], []
    raw = {"robot_id": rid, "armed": False}
    if tool == "aux_status":
        raw.update(
            force={"boot_id": 7}, proximity={"boot_id": 7},
            bmp280={
                "present": True, "valid": True, "chip_id": 0x58, "seq": 9,
                "age_ms": 10, "pressure_pa": 101200, "temp_centi": 2300,
            },
        )

    async def read():
        nonlocal awake, continuous
        reads.append(tool)
        awake += 0.125
        continuous += travel_s
        return raw

    async def decide(context, available_tools, *, turn_generation=0):
        decisions.append(tuple(available_tools))
        if len(decisions) == 1:
            assert "inspect" in available_tools
            assert tool in context.get("available_inspect_targets", ())
            return BrainDecision(
                action="tool",
                tool_calls=(
                    ToolCall(
                        call_id="i1",
                        name="inspect",
                        arguments={"target": tool},
                        turn_generation=turn_generation,
                    ),
                ),
                turn_generation=turn_generation,
            )
        tool_result = context["tool_results"][-1]
        assert tool_result["name"] == "inspect" and tool_result["ok"] is True
        received.append(tool_result["data"])
        return BrainDecision(action="silence", mood="none", turn_generation=turn_generation)

    memory = MemoryStore(tmp_path, [robot.id for robot in fleet.robots])
    speaker = SimulatedSpeaker()
    conv = Conversation(fleet, SimpleNamespace(decide=decide), speaker, memory=memory)
    pet = PetController(
        fleet, {rid: SimpleNamespace(**{tool: read})}, conv, memory, SimulatedScene(),
    )
    state = pet.states[rid]
    state.enabled = True
    pet.set_voice_monitor_ready(True)
    evidence = pet_module.ProactiveEvidence()
    clock_ns = SimpleNamespace(monotonic=lambda: awake, time=pet_module.time.time)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(pet_module, "time", clock_ns)
            patch.setattr(pet_module, "continuous_monotonic", lambda: continuous)
            patch.setattr(pet_brain_module, "time", clock_ns)
            patch.setattr(pet_brain_module, "continuous_monotonic", lambda: continuous)
            change = SceneChange("touch_tap", "A touch on the pad", 1.0)
            turn = InteractionTurn(
                robot_id=rid,
                turn_generation=0,
                role="observation",
                text="touch_tap: A touch on the pad",
                is_directed=False,
            )
            proactive = pet_brain_module.ProactiveTurnContext(
                change=change,
                context=compose_brain_context((), (), []),
                generation=0,
                offered_at=awake,
                offered_continuous_at=continuous,
                offered_quiet_revision=None,
                offered_deep_focus_revision=None,
                offered_job_revision=None,
                scheduled_activity=False,
                non_focus_exempt=False,
                recent_memory=(),
                grants=pet._capture_proactive_grants(rid, camera_consent_generation=None),
                private_memory_allowed=False,
                live_context_used=False,
                room_context_used=False,
                camera_derived=False,
                camera_generation=None,
                camera_context_generation=None,
                permitted=lambda: True,
                newer_human_turn=lambda: False,
                evidence=evidence,
            )
            res = await pet.run_brain_turn(rid, turn, proactive=proactive, evaluate_only=True)
            assert res.action == "silence"
        assert reads == [tool] and not speaker.spoken
        assert len(decisions) == (2 if fresh else 1)
        if not fresh:
            assert received == [] and evidence.receipt is None
            assert not pet._proactive_aux_cursors
            assert state.last_initiative_suppression == "read_only_tool_unavailable"
        else:
            receipt, = received
            assert receipt == evidence.receipt
            assert receipt["received_at"] == 100.125
            assert receipt["received_continuous_at"] == 501.4375
            assert receipt["verified_motion"] is receipt["verified_charging"] is False
            if tool == "status":
                assert receipt["data"] == {"armed": False}
            else:
                assert receipt["data"] == {"bmp280": {
                    "pressure_pa": 101200, "physically_verified": False,
                }}
                assert pet._proactive_aux_cursors[(rid, "bmp280")] == (7, 9)
    finally:
        try:
            await pet.close()
        finally:
            conv.memory_admission.close()
