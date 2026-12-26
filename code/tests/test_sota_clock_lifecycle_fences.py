"""Regression checks for sleep-aware clocks, task ownership, interrupts, and policy fences."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import math
import os
import sys
import threading
import time
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from desk_robot import controller as controller_mod
from desk_robot import conversation as conversation_mod
from desk_robot import multimodal as multimodal_mod
from desk_robot import operations as operations_mod
from desk_robot import pet as pet_mod
from desk_robot import sleep_clock
from desk_robot.attention import AttentionLedger
from desk_robot.config import RobotConfig, Settings, load_settings
from desk_robot.controller import Coordinator
from desk_robot.conversation import _GROUP_ACTIVITY_TIMEOUT_S, Conversation
from desk_robot.initiative_policy import receipt_veto
from desk_robot.memory import MemoryStore
from desk_robot.multimodal import MultimodalOrchestrator
from desk_robot.observation_policy import prepare_camera_receipt, receipt_age_is_current
from desk_robot.operations import OperationError
from desk_robot.pet import PetController
from desk_robot.pet_aux import belly_pressure_transition as _belly_pressure_transition
from desk_robot.simulator import (
    SimulatedChat,
    SimulatedHead,
    SimulatedScene,
    SimulatedSpeaker,
    SimulationVision,
)
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def _make_jpeg(color: str = "white") -> bytes:
    out = BytesIO()
    Image.new("RGB", (64, 48), color).save(out, "JPEG")
    return out.getvalue()


def _hardware_body_status(robot_id: str, *, armed: bool = False) -> dict:
    return {
        "robot_id": robot_id,
        "backend": "stepper_28byj48",
        "armed": armed,
        "servo": {
            "lift": 90,
            "grip": 90,
            "lift_target": 90,
            "grip_target": 90,
            "settled": True,
            "attached": False,
            "position_source": "commanded",
        },
        "imu": {
            "family": 1,
            "gyro_id": 212,
            "aux_id": 73,
            "valid": True,
            "acc": [0, 0, 16384],
            "gyro": [0, 0, 0],
            "age_ms": 10,
        },
        "touch": {"active": False, "count": 0},
        "safety": {"required": True, "ready": True, "fault": "none"},
        "ranges": {
            "mm": [200, 200, 200, 200, 400],
            "age_ms": [10, 10, 10, 10, 10],
            "present_mask": 31,
            "valid_mask": 31,
        },
        "power": {"fuel_valid": True, "cell_mv": 3800, "soc_centi": 7000},
    }


def _aux_payload(
    robot_id: str,
    *,
    pressure: int,
    boot_id: int | None,
    belly_seq: int | None,
    belly_age_ms: int | None = 10,
) -> dict:
    force: dict[str, object] = {
        "adc": [pressure, 0],
        "jaw_seq": 10,
        "valid": True,
        "belly_valid": True,
        "calibrated": False,
    }
    if boot_id is not None:
        force["boot_id"] = boot_id
    if belly_seq is not None:
        force["belly_seq"] = belly_seq
    if belly_age_ms is not None:
        force["belly_age_ms"] = belly_age_ms
    return {
        "robot_id": robot_id,
        "pulse": {
            "present": False,
            "valid": False,
            "part_id": 0,
            "red": 0,
            "ir": 0,
            "age_ms": 0,
            "bpm": None,
            "medical": False,
        },
        "angles": {
            "raw": [100, 0, 0],
            "present_mask": 1,
            "valid_mask": 1,
            "magnet": [32, 0, 0],
            "seq": [1, 0, 0],
            "age_ms": [10, 0, 0],
            **({"boot_id": boot_id} if boot_id is not None else {}),
        },
        "force": force,
        "climate": {"temp_centi": 2150, "rh_centi": 5000, "valid": True},
        "power": {
            "cell_mv": 3700,
            "soc_centi": 7000,
            "bus_mv": 5100,
            "shunt_uv": 5,
            "fuel_valid": True,
            "fuel_seq": 1,
            "fuel_age_ms": 10,
            "monitor_valid": True,
            "current_calibrated": False,
            **({"boot_id": boot_id} if boot_id is not None else {}),
        },
        "proximity": {
            "raw": 40,
            "valid": True,
            "gesture": 0,
            "gesture_events": 0,
            "physically_qualified": False,
            **({"boot_id": boot_id} if boot_id is not None else {}),
        },
    }


@pytest.mark.parametrize(
    ("start_m", "start_c", "now_m", "now_c", "expected_reason"),
    [
        (float("nan"), 10.0, 20.0, 20.0, "invalid_monotonic_clock"),
        (10.0, float("nan"), 20.0, 20.0, "invalid_continuous_clock"),
        (float("inf"), 10.0, 20.0, 20.0, "invalid_monotonic_clock"),
        (-1.0, 10.0, 20.0, 20.0, "invalid_monotonic_clock"),
        (True, 10.0, 20.0, 20.0, "invalid_monotonic_clock"),
        (10.0, True, 20.0, 20.0, "invalid_continuous_clock"),
        (25.0, 10.0, 20.0, 20.0, "regressed_monotonic_clock"),
        (10.0, 25.0, 20.0, 20.0, "regressed_continuous_clock"),
    ],
)
def test_sleep_clock_fails_closed_on_invalid_or_regressed_samples(
    start_m, start_c, now_m, now_c, expected_reason,
):
    elapsed, reason = sleep_clock.validate_elapsed_with_sleep(
        start_m,
        start_c,
        now_monotonic=now_m,
        now_continuous=now_c,
    )
    assert elapsed is None
    assert reason == expected_reason
    assert sleep_clock.elapsed_with_sleep(
        start_m,
        start_c,
        now_monotonic=now_m,
        now_continuous=now_c,
    ) == math.inf


def test_sleep_clock_require_continuous_fails_when_suspend_clock_missing(monkeypatch):
    elapsed, reason = sleep_clock.validate_elapsed_with_sleep(
        10.0,
        None,
        now_monotonic=12.0,
        now_continuous=12.0,
        require_continuous=True,
    )
    assert elapsed is None
    assert reason == "suspend_clock_unavailable"

    monkeypatch.setattr(sleep_clock, "continuous_clock_supported", lambda: False)
    elapsed2, reason2 = sleep_clock.validate_elapsed_with_sleep(
        10.0,
        10.0,
        now_monotonic=12.0,
        now_continuous=None,
        require_continuous=True,
    )
    assert elapsed2 is None
    assert reason2 == "suspend_clock_unavailable"


def test_clock_stamp_elapsed_since():
    start = sleep_clock.ClockStamp(awake_s=10.0, continuous_s=100.0)
    with pytest.raises(AttributeError):
        start.awake_s = 11.0  # type: ignore[misc]

    assert sleep_clock.ClockStamp(12.0, 118.0).elapsed_since(start) == (18.0, None)
    assert sleep_clock.ClockStamp(12.0, None).elapsed_since(
        sleep_clock.ClockStamp(10.0, None),
    ) == (2.0, None)
    assert sleep_clock.ClockStamp(9.0, 118.0).elapsed_since(start) == (
        None, "regressed_monotonic_clock",
    )
    assert sleep_clock.ClockStamp(12.0, 99.0).elapsed_since(start) == (
        None, "regressed_continuous_clock",
    )


def test_attention_ledger_expires_windows_across_suspend(monkeypatch):
    mono_now = 100.0
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: mono_now)
    ledger = AttentionLedger(["robot-01"])
    topic_gen = ledger.begin_topic(
        "robot-01", "Check charger", 100.0, origin="operator", continuous_at=100.0,
    )
    mono_now = 101.0
    assert ledger.finish_topic(
        "robot-01", topic_gen, 101.0, interrupted=False, continuous_at=101.0,
    )
    mono_now = 103.0
    ledger.begin_topic(
        "robot-01", "Idle banter", 103.0, origin="autonomous_social", continuous_at=103.0,
    )
    mono_now = 104.0
    assert ledger.heard(
        "robot-01",
        "omni_aaaaaaaaaaaa_11111111111111111111",
        "what time is it",
        104.0,
        continuous_at=104.0,
    )

    mono_now = 105.0
    awake = ledger.timeline("robot-01", 105.0, now_continuous=105.0)
    joined_awake = " | ".join(str(item) for item in awake)
    assert "Check charger" in joined_awake
    assert "what time is it" in joined_awake

    # Monotonic clock barely moves (110.0), while suspend clock advances 125s.
    mono_now = 110.0
    woke = ledger.timeline("robot-01", 110.0, now_continuous=230.0)
    joined_woke = " | ".join(str(item) for item in woke)
    assert "Check charger" not in joined_woke
    assert "what time is it" not in joined_woke


@pytest.mark.asyncio
async def test_conversation_run_deadline_expires_across_host_sleep(monkeypatch):
    fleet = load_settings(ROOT / "config/fleet.simulation.toml")
    mono_now = 100.0
    cont_now = 100.0
    monkeypatch.setattr(conversation_mod.time, "monotonic", lambda: mono_now)
    monkeypatch.setattr(conversation_mod, "continuous_monotonic", lambda: cont_now)

    class SleepingChat(SimulatedChat):
        async def reply(self, history, **kwargs):
            nonlocal cont_now
            cont_now += _GROUP_ACTIVITY_TIMEOUT_S + 5.0
            return "First line."

    conv = Conversation(fleet, SleepingChat(), SimulatedSpeaker())
    with pytest.raises(TimeoutError, match="Group activity deadline exceeded"):
        await conv.run(["robot-01", "robot-02"], "morning check-in", utterances=4)


def test_receipt_veto_and_camera_receipt_reject_sleep_and_equal_ts_human_turn():
    assert not receipt_age_is_current(
        received_at=100.0,
        now=100.5,
        max_age=10.0,
        received_continuous_at=100.0,
        now_continuous=115.0,
    )
    assert (
        prepare_camera_receipt(
            robot_id="robot-01",
            event_id="evt-1",
            wall_now=1700.0,
            monotonic_now=100.5,
            received_at=100.0,
            max_age=10.0,
            source_identity=None,
            receipt_wall_at=1685.0,
            received_continuous_at=100.0,
            now_continuous=115.0,
        )
        is None
    )
    assert (
        receipt_veto(
            now=100.5,
            offered_at=100.0,
            max_age=10.0,
            quiet_changed_at=-math.inf,
            latest_human_turn=lambda: 90.0,
            received_continuous_at=100.0,
            now_continuous=115.0,
        )
        == "event_expired_before_admission"
    )
    assert (
        receipt_veto(
            now=100.5,
            offered_at=100.0,
            max_age=10.0,
            quiet_changed_at=-math.inf,
            latest_human_turn=lambda: 100.0,
            received_continuous_at=100.0,
            now_continuous=100.5,
            offered_turn_epoch=2,
            current_turn_epoch=lambda: 3,
        )
        == "human_turn_superseded_event"
    )


@pytest.mark.asyncio
async def test_controller_preflight_arm_and_active_health_expire_on_sleep(monkeypatch):
    mono_now = 100.0
    cont_now = 100.0
    monkeypatch.setattr(controller_mod.time, "monotonic", lambda: mono_now)
    monkeypatch.setattr(controller_mod, "continuous_monotonic", lambda: cont_now)

    settings = Settings(
        mode="hardware",
        robots=[
            RobotConfig(
                id="robot-01",
                name="Pet",
                token_env="DESK_ROBOT_HEAD_1_TOKEN",
                motion_enabled=True,
                motor_backend="stepper_28byj48",
            ),
        ],
    )
    sleep_in_status = 0.0
    status_body = _hardware_body_status("robot-01", armed=False)

    class SleepHead(SimulatedHead):
        async def status(self):
            nonlocal cont_now
            cont_now += sleep_in_status
            return status_body

    head = SleepHead("robot-01")
    coord = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        # 1. Preflight fails when suspend gap exceeds IMU/ranging budget even if mono freezes.
        sleep_in_status = 1.0
        with pytest.raises(OperationError, match="six-axis IMU missing or stale"):
            await coord.operator_arm("robot-01")

        # 2. Permit grant fails if suspend gap elapses right after preflight.
        sleep_in_status = 0.0
        orig_preflight = coord._hardware_preflight

        async def preflight_then_sleep(robot_id: str):
            nonlocal cont_now
            res = await orig_preflight(robot_id)
            cont_now += 31.0
            return res

        monkeypatch.setattr(coord, "_hardware_preflight", preflight_then_sleep)
        with pytest.raises(OperationError, match="Hardware preflight expired before permit grant"):
            await coord.operator_arm("robot-01")
        monkeypatch.setattr(coord, "_hardware_preflight", orig_preflight)

        # 3. Active armed health check fails if host sleeps during status round-trip.
        status_body = _hardware_body_status("robot-01", armed=True)
        sleep_in_status = 1.0
        with pytest.raises(OperationError, match="local sensor or corridor"):
            await coord._assert_armed_health("robot-01")
    finally:
        await coord.close()


@pytest.mark.asyncio
async def test_multimodal_hub_and_look_budget_expire_after_sleep(monkeypatch):
    mono_now = 100.0
    cont_now = 100.0
    monkeypatch.setattr(multimodal_mod.time, "monotonic", lambda: mono_now)
    monkeypatch.setattr(multimodal_mod, "continuous_monotonic", lambda: cont_now)

    settings = load_settings(ROOT / "config/fleet.simulation.toml")
    settings.voice_vision_tools_enabled = True
    service = MultimodalOrchestrator(
        settings,
        {"robot-01": SimulatedHead("robot-01"), "robot-02": SimulatedHead("robot-02")},
        SimulationVision(),
        asyncio.Lock(),
    )
    try:
        ev = service.hub.offer("robot-01", _make_jpeg(), 100.0, source="proactive")
        assert len(service.hub.selected("robot-01", "What is on the desk?", 100.5)) == 1
        assert service._look_frames_fresh([ev], 100.5)

        cont_now = 120.0
        assert service.hub.selected("robot-01", "What is on the desk?", 100.5) == []
        assert not service._look_frames_fresh([ev], 100.5)
        with pytest.raises(RuntimeError, match="Camera observation expired while queued"):
            service._queued_look_budget(
                "robot-01",
                [ev],
                lambda: True,
                service.settings.camera_consent_generation,
                service.hub._generation["robot-01"],
            )
    finally:
        await service.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("elapsed", "wake_in_room_check"), [
    (-0.001, False), (9.999, False), (10.0, False), (10.001, False), (math.nan, False),
    (10.0, True),
])
async def test_pet_proactive_model_and_tts_gate_expire_after_sleep(
    fleet, tmp_path, monkeypatch, elapsed, wake_in_room_check,
):
    mono_now = 100.0
    cont_now = 100.0
    monkeypatch.setattr(pet_mod.time, "monotonic", lambda: mono_now)
    monkeypatch.setattr(pet_mod, "continuous_monotonic", lambda: cont_now)
    monkeypatch.setattr(operations_mod, "continuous_monotonic", lambda: cont_now)

    heads = {r.id: SimulatedHead(r.id) for r in fleet.robots}
    memory = MemoryStore(tmp_path, list(heads))
    conv = Conversation(fleet, SimulatedChat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(fleet, heads, conv, memory, SimulatedScene(), max_observation_age=10.0)
    robot_id = "robot-01"
    state = pet.states[robot_id]
    state.enabled = True
    state.generation = 1
    try:
        grants = pet_mod._ProactiveGrants(0, False, 0, 0, 0, 0, None)
        gate = pet._make_speech_context_permitted(
            robot_id,
            state,
            generation=1,
            offered_at=100.0,
            offered_continuous_at=100.0,
            scheduled_activity=False,
            non_focus_exempt=True,
            grants=grants,
            private_memory_allowed=False,
            live_context_used=False,
            room_context_used=False,
            camera_derived=False,
            camera_generation=None,
            camera_context_generation=None,
            newer_human_turn=lambda: False,
            change_kind="scene",
        )
        assert gate() is True

        starts = []

        async def ok_call():
            starts.append(cont_now)
            return "noted"

        assert (
            await pet._timely_proactive_model(
                ok_call, offered_at=100.0, offered_continuous_at=100.0,
            )
            == "noted"
        )

        resumed_at = 100.0 + elapsed

        def wake():
            nonlocal cont_now
            cont_now = resumed_at

        def room_current():
            # Recomputing an otherwise current room cue can exhaust the event budget.
            wake()
            return True

        if not wake_in_room_check:
            # The real bounded call yields to the loop before its provider child starts.
            asyncio.get_running_loop().call_soon(wake)
        result = await pet._timely_proactive_model(
            ok_call, offered_at=100.0, offered_continuous_at=100.0,
            sources_current=room_current if wake_in_room_check else None,
        )
        fresh = 0 <= elapsed < pet.max_observation_age
        assert starts == ([100.0, resumed_at] if fresh else [100.0])
        assert result == ("noted" if fresh else None)

        # Simulate suspend beyond max_observation_age while time.monotonic stays at 100.5.
        mono_now = 100.5
        cont_now = 100.0 + pet.max_observation_age + 5.0
        assert (
            await pet._timely_proactive_model(
                ok_call, offered_at=100.0, offered_continuous_at=100.0,
            )
            is None
        )
        assert gate() is False
    finally:
        await pet.close()


@pytest.mark.asyncio
async def test_pet_owned_task_ownership_pause_reopen_block_and_close(tmp_path, monkeypatch):
    monkeypatch.setattr(pet_mod, "_PET_OBSERVER_CANCEL_TIMEOUT_S", 0.05)
    fleet = load_settings(ROOT / "config/fleet.simulation.toml")
    heads = {r.id: SimulatedHead(r.id) for r in fleet.robots}
    memory = MemoryStore(tmp_path, list(heads))
    conv = Conversation(fleet, SimulatedChat(), SimulatedSpeaker(), memory=memory)

    inhibit_started = asyncio.Event()
    release_inhibit = asyncio.Event()

    async def stubborn_inhibit(_robot_id: str, _inhibited: bool) -> None:
        inhibit_started.set()
        while not release_inhibit.is_set():
            try:
                await release_inhibit.wait()
            except asyncio.CancelledError:
                if release_inhibit.is_set():
                    raise

    pet = PetController(
        fleet, heads, conv, memory, SimulatedScene(), on_dock_inhibit_changed=stubborn_inhibit,
    )
    pet._owned_task_shutdown_timeout_s = 0.05
    state = pet.states["robot-01"]
    state.enabled = True
    state.generation = 1

    cue_started = asyncio.Event()
    release_cue = asyncio.Event()

    async def stubborn_cue() -> None:
        cue_started.set()
        while not release_cue.is_set():
            try:
                await release_cue.wait()
            except asyncio.CancelledError:
                if release_cue.is_set():
                    raise

    pet._schedule_face_cue("robot-01", stubborn_cue)
    pet._notify_dock_inhibit("robot-01", True)
    await asyncio.wait_for(cue_started.wait(), timeout=1.0)
    await asyncio.wait_for(inhibit_started.wait(), timeout=1.0)
    assert len(pet._owned_tasks) == 2

    with pytest.raises(TimeoutError, match="Pet observer cancellation unconfirmed"):
        await pet.pause("robot-01")
    with pytest.raises(RuntimeError, match="Previous pet task still shutting down"):
        pet.start("robot-01")

    with pytest.raises(RuntimeError, match="One or more pet observers did not stop"):
        await pet.close()

    release_cue.set()
    release_inhibit.set()
    # Now unblocked owned tasks finish cleanly on second close.
    await pet.close()
    assert not pet._owned_tasks


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked", [False, True])
async def test_pet_close_drains_latest_admitted_cooldown(tmp_path, monkeypatch, blocked):
    fleet = load_settings(ROOT / "config/fleet.simulation.toml")
    fleet.mode = "hardware"
    fleet.memory_dir = tmp_path
    memory = MemoryStore(tmp_path, [r.id for r in fleet.robots])
    conv = Conversation(fleet, SimulatedChat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(fleet, {}, conv, memory, SimulatedScene())
    now = 100.0
    monkeypatch.setattr(
        pet_mod, "time", SimpleNamespace(monotonic=lambda: now, time=lambda: now + 9000),
    )
    entered, release = threading.Event(), threading.Event()
    writes = []
    publish = pet._write_fleet_cooldowns_sync

    def write(path, payload):
        entered.set()
        assert release.wait(5)
        publish(path, payload)
        writes.append(payload["group_last_spoken_wall"])

    monkeypatch.setattr(pet, "_write_fleet_cooldowns_sync", write)
    try:
        await pet.interrupt("robot-01")
        if blocked:
            assert await asyncio.to_thread(entered.wait, 2)
        now = 101.0
        await pet.interrupt("robot-02")
        now = 102.0
        await pet.interrupt("robot-03")
        if blocked:
            pet._owned_task_shutdown_timeout_s = 0
            writer = pet._cooldown_persist_task
            with pytest.raises(RuntimeError, match="pet observers did not stop"):
                await pet.close()
            assert writer in pet._owned_tasks and not writer.cancelling()
            now = 103.0
            await pet.interrupt("robot-04")  # Shutdown has sealed new snapshots.
    finally:
        release.set()
        pet._owned_task_shutdown_timeout_s = 2
        await pet.close()

    assert not pet._owned_tasks
    assert writes == ([9100.0, 9102.0] if blocked else [9102.0])
    restarted = PetController(fleet, {}, conv, memory, SimulatedScene())
    assert restarted._group_last_spoken == 102.0
    await restarted.close()


@pytest.mark.asyncio
async def test_pet_interrupt_cancels_speech_before_blocked_cooldown_persist(tmp_path, monkeypatch):
    fleet = load_settings(ROOT / "config/fleet.simulation.toml")
    fleet.mode = "hardware"
    fleet.vision_model = "test-vlm"
    fleet.memory_dir = tmp_path
    heads = {r.id: SimulatedHead(r.id) for r in fleet.robots}
    memory = MemoryStore(tmp_path, list(heads))
    conv = Conversation(fleet, SimulatedChat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(fleet, heads, conv, memory, SimulatedScene())

    order: list[str] = []
    persist_entered = threading.Event()
    persist_release = threading.Event()
    speech_started = asyncio.Event()

    async def slow_speech() -> None:
        speech_started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            order.append("speech_cancelled")
            raise

    def blocking_write(path, payload) -> None:
        order.append("persist_started")
        persist_entered.set()
        persist_release.wait(timeout=2.0)

    monkeypatch.setattr(PetController, "_write_fleet_cooldowns_sync", staticmethod(blocking_write))
    pet._speech_participants = frozenset({"robot-01"})
    pet._speech_task = asyncio.create_task(slow_speech())
    await asyncio.wait_for(speech_started.wait(), timeout=1.0)

    try:
        # Must cancel speech promptly without blocking on slow disk I/O.
        await asyncio.wait_for(pet.interrupt("robot-01"), timeout=1.0)
        assert await asyncio.to_thread(persist_entered.wait, 1.0)
        assert order[0] == "speech_cancelled"
        assert order[1] == "persist_started"
    finally:
        persist_release.set()
        await pet.close()


def test_cooldown_writer_skips_empty_payload_and_invalid_parents(tmp_path, caplog):
    path = tmp_path / "cooldowns.json"
    prior = b'{"group_last_spoken_wall":42}'
    path.write_bytes(prior)
    linked = tmp_path / "linked"
    linked.symlink_to(tmp_path, target_is_directory=True)
    missing = tmp_path / "missing"
    PetController._write_fleet_cooldowns_sync(path, {})
    for parent in (missing, path, linked):
        PetController._write_fleet_cooldowns_sync(
            parent / path.name, {"group_last_spoken_wall": 100.0},
        )
    assert not missing.exists()
    assert path.read_bytes() == prior
    assert "cooldown" not in caplog.text


@pytest.mark.parametrize("fault", [None, "zero", "write", "replace"])
def test_cooldown_writer_only_publishes_complete_snapshots(tmp_path, monkeypatch, caplog, fault):
    path = tmp_path / "cooldowns.json"
    prior = b'{"group_last_spoken_wall":100}'
    path.write_bytes(prior)
    neighbor = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    neighbor.write_bytes(b"unrelated")
    payload = {"group_last_spoken_wall": 200.0}
    calls = 0

    def fail(*args):
        raise OSError(f"synthetic failure at {path}")

    def write(fd, data):
        nonlocal calls
        calls += 1
        if calls > 1 and fault == "zero":
            assert calls == 2  # Stop on zero progress, not an unbounded retry.
            return 0
        if calls > 1 and fault == "write":
            fail()
        return os.write(fd, data[:5])

    with monkeypatch.context() as m:
        disk = SimpleNamespace(**vars(os))
        disk.write = write
        if fault == "replace":
            disk.replace = fail
        m.setattr(pet_mod, "os", disk)
        PetController._write_fleet_cooldowns_sync(path, payload)

    if fault:
        assert path.read_bytes() == prior
        assert "cooldown" in caplog.text and str(path) not in caplog.text
    else:
        assert json.loads(path.read_bytes()) == payload
    assert calls > 1
    assert set(tmp_path.iterdir()) == {path, neighbor}
    assert neighbor.read_bytes() == b"unrelated"
    PetController._write_fleet_cooldowns_sync(path, payload)
    assert json.loads(path.read_bytes()) == payload
    assert path.stat().st_mode & 0o077 == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("age", [None, 0])
async def test_belly_pressure_transition_edges_and_aux_paths(tmp_path, age):
    from desk_robot.config import BellySqueezeCommissioning

    assert _belly_pressure_transition(500, 500, None) == (True, None)
    squeezed, ev = _belly_pressure_transition(500, 500, False)
    assert squeezed is True
    assert ev is not None and ev.kind == "squeeze"
    assert _belly_pressure_transition(499, 500, True) == (False, None)
    assert _belly_pressure_transition(600, 500, True) == (True, None)
    inv_squeezed, inv_ev = _belly_pressure_transition(500, 500, False, polarity=-1)
    assert inv_squeezed is True and inv_ev is not None and inv_ev.kind == "squeeze"
    assert _belly_pressure_transition(501, 500, True, polarity=-1) == (False, None)

    fleet = load_settings(ROOT / "config/fleet.simulation.toml")
    fleet.mode = "hardware"
    comm = BellySqueezeCommissioning(
        unloaded_min_raw=100, unloaded_max_raw=250,
        squeezed_min_raw=500, squeezed_max_raw=650,
        polarity=1, max_noise_spread_raw=200,
        fitted_span_min_raw=0, fitted_span_max_raw=1000,
    )
    fleet.robots[0].squeeze_raw_commissioning = comm
    fleet.robots[0].squeeze_raw_threshold = 500
    fleet.robots[1].squeeze_raw_commissioning = comm
    fleet.robots[1].squeeze_raw_threshold = 500
    heads = {r.id: SimulatedHead(r.id) for r in fleet.robots}
    memory = MemoryStore(tmp_path, list(heads))
    conv = Conversation(fleet, SimulatedChat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(fleet, heads, conv, memory, SimulatedScene())
    state = pet.states["robot-01"]
    state.enabled = True
    state.generation = 1
    state2 = pet.states["robot-02"]
    state2.enabled = True
    state2.generation = 1
    try:
        # 1. Sequence-qualified path: initial reading baselines, advancing seq emits edge.
        await pet._observe_aux(
            "robot-01", 1, _aux_payload("robot-01", pressure=200, boot_id=7, belly_seq=1),
        )
        assert state.last_force_squeeze is False
        await pet._observe_aux(
            "robot-01", 1, _aux_payload("robot-01", pressure=500, boot_id=7, belly_seq=1),
        )
        # Replayed belly_seq is ignored.
        assert state.last_force_squeeze is False
        await pet._observe_aux(
            "robot-01", 1, _aux_payload("robot-01", pressure=500, boot_id=7, belly_seq=2),
        )
        assert state.last_force_squeeze is True
        assert any(m.kind == "squeeze" for m in memory.recent("robot-01"))

        # Legacy/epochless packets lacking explicit boot_id, belly_seq, or belly_age_ms
        # must NOT emit squeeze events or update last_force_squeeze (#1056).
        def legacy(pressure):
            return _aux_payload(
                "robot-02", pressure=pressure, boot_id=None, belly_seq=None, belly_age_ms=age,
            )

        for elapsed in (500, 499, 0):
            await pet._observe_aux("robot-02", 1, legacy(499))
            assert state2.last_force_squeeze is None
            await pet._observe_aux("robot-02", 1, legacy(500), request_elapsed_ms=elapsed)
            assert state2.last_force_squeeze is None
            assert not any(m.kind == "squeeze" for m in memory.recent("robot-02"))
    finally:
        await pet.close()


@pytest.mark.asyncio
async def test_native_omni_stale_live_context_cannot_restore_revoked_policy(monkeypatch):
    fake_bridge = SimpleNamespace(
        connections={},
        robot_for_device=lambda dev: "robot-01" if dev == "mac-01" else None,
        lease_stopping=False,
        lease_ids=frozenset(),
        lease_until=0.0,
        speaker_lock=asyncio.Lock(),
        human_speech_active=lambda: False,
    )
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", fake_bridge)
    monkeypatch.syspath_prepend(str(ROOT / "laptop/server/overlay"))
    spec = importlib.util.spec_from_file_location(
        "sota_test_native_omni",
        ROOT / "laptop/server/overlay/desk_robot_native_omni.py",
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "sota_test_native_omni", module)
    spec.loader.exec_module(module)

    sent_payloads: list[dict] = []

    class FakeConn:
        device_id = "mac-01"
        client_listen_mode = "realtime"
        conn_from_mqtt_gateway = False
        session_id = "sess-1"
        websocket = SimpleNamespace(send=lambda *_a, **_kw: None)

        async def send_text(self, text: str) -> None:
            sent_payloads.append({"text": text})

    conn = FakeConn()
    fake_bridge.connections["mac-01"] = conn
    session = module.NativeOmniSession(
        conn,
        url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
        model="openbmb/MiniCPM-o-4_5",
        token="p" * 32,
    )
    module._sessions["mac-01"] = session
    session.connected = True
    session._live_transcript_enabled = True
    session._last_authenticated_mac_at = time.monotonic()
    session._pet_quiet = False
    session._pet_autonomy_enabled = True
    session._monitor_lost = False
    session._context_last_sync_at = time.monotonic() - 10.0

    responses_payloads: list[dict] = []
    in_flight = asyncio.Event()
    release_reply = asyncio.Event()

    class _FakeResp:
        def __init__(self, data: dict):
            self.status = 200
            self._data = data

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def json(self):
            return self._data

    class _FakeHttp:
        def get(self, *_args, **_kwargs):
            in_flight.set()
            payload = responses_payloads.pop(0)

            class _Ctx:
                async def __aenter__(self_inner):
                    await release_reply.wait()
                    return _FakeResp(payload)

                async def __aexit__(self_inner, *_args):
                    return False

            return _Ctx()

    async def fake_barge():
        return None

    async def fake_send(_msg):
        return None

    monkeypatch.setattr(session, "barge", fake_barge)
    monkeypatch.setattr(session, "_send", fake_send)

    # 1. Stale permissive reply captured before suspend_proactive_for_operator cannot re-enable.
    responses_payloads.append({
        "robot_id": "robot-01",
        "persistent_memory_included": False,
        "raw_media_included": False,
        "model_context_untrusted_not_instructions": True,
        "model_context": "stalePermissiveContext",
        "active_activity": "",
        "memory_tools_enabled": False,
        "transcript_memory_enabled": False,
        "pet_quiet": False,
        "pet_autonomy_enabled": True,
        "voice_monitor_ready": True,
    })
    session._context_wakeup.set()
    task = asyncio.create_task(session._refresh_live_context(_FakeHttp()))
    try:
        await asyncio.wait_for(in_flight.wait(), timeout=1.0)
        assert await module.suspend_proactive_for_operator(conn) is True
        release_reply.set()
        for _ in range(20):
            await asyncio.sleep(0)
        assert session._pet_quiet is True
        assert session._pet_autonomy_enabled is False
        assert session.native_context_updates == 0

        # 2. Stale restrictive reply still fails closed immediately even if superseded.
        in_flight.clear()
        release_reply.clear()
        session._pet_quiet = False
        session._pet_autonomy_enabled = True
        session._monitor_lost = False
        responses_payloads.append({
            "robot_id": "robot-01",
            "persistent_memory_included": False,
            "raw_media_included": False,
            "model_context_untrusted_not_instructions": True,
            "model_context": "staleRestrictiveContext",
            "active_activity": "",
            "memory_tools_enabled": False,
            "transcript_memory_enabled": False,
            "pet_quiet": True,
            "pet_autonomy_enabled": False,
            "voice_monitor_ready": False,
        })
        session._context_last_sync_at = time.monotonic() - 10.0
        session._context_wakeup.set()
        await asyncio.wait_for(in_flight.wait(), timeout=1.0)
        session._generation += 1
        release_reply.set()
        for _ in range(20):
            await asyncio.sleep(0)
        assert session._monitor_lost is True
        assert session._pet_quiet is True
        assert session._pet_autonomy_enabled is False
    finally:
        release_reply.set()
        session.closed = True
        session._context_wakeup.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        module._sessions.pop("mac-01", None)


@pytest.mark.asyncio
async def test_599_engagement_clears_metadata_only_cooldowns_across_restart(tmp_path):
    fleet = load_settings(ROOT / "config/fleet.simulation.toml")
    fleet.mode = "hardware"
    fleet.vision_model = "test-vlm"
    fleet.memory_dir = tmp_path
    rid = fleet.robots[0].id
    heads = {r.id: SimulatedHead(r.id) for r in fleet.robots}
    memory = MemoryStore(tmp_path / "memory.sqlite3", [r.id for r in fleet.robots])
    conv = Conversation(fleet, SimulatedChat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(fleet, heads, conv, memory, SimulatedScene())
    pet.states[rid].enabled = True
    pet.voice_monitor_ready = True
    try:
        bid = pet.proactive_bids.record_bid(
            bid_id=f"{rid}:599-1", robot_id=rid, category="scene",
            generation=pet.states[rid].generation,
            response_seeking=True, delivery_confirmed=True,
            voice_monitored=True, user_present=True, issued_at=100.0,
        )
        pet._bid_fences[bid.bid_id] = (False, 0, conv.stop_generation)
        assert pet.observe_human_response(rid, "not now", now=101.0) == "decline"
        assert pet._cooldown_persist_task is not None
        await pet._cooldown_persist_task

        bid2 = pet.proactive_bids.record_bid(
            bid_id=f"{rid}:599-2", robot_id=rid, category="scene",
            generation=pet.states[rid].generation,
            response_seeking=True, delivery_confirmed=True,
            voice_monitored=True, user_present=True, issued_at=300.0,
        )
        pet._bid_fences[bid2.bid_id] = (False, 0, conv.stop_generation)
        reply = pet.observe_human_response(rid, "Thanks Pip, tell me more", now=301.0)
        assert reply == "engagement"
        if pet._cooldown_persist_task is not None:
            await pet._cooldown_persist_task
    finally:
        await pet.close()

    # Restart against the same directory: cleared streak must not revive from stale file.
    pet2 = PetController(fleet, heads, conv, memory, SimulatedScene())
    try:
        assert pet2.proactive_bids.streak(rid, "scene") == 0
        assert not pet2.proactive_bids.has_persisted_state()
    finally:
        await pet2.close()

    # Corrupt bid metadata on restore must remain bounded without discarding valid group stamps.
    (tmp_path / ".fleet_speech_cooldowns.json").write_text(
        json.dumps({"group_last_spoken_wall": time.time() - 5.0, "proactive_bids": "bad"}),
        encoding="utf-8",
    )
    pet3 = PetController(fleet, heads, conv, memory, SimulatedScene())
    try:
        assert math.isfinite(pet3._group_last_spoken)
        assert not pet3.proactive_bids.has_persisted_state()
    finally:
        await pet3.close()


def test_continuous_provenance_false_fails_closed_under_require_continuous():
    from desk_robot.sleep_clock import validate_elapsed_with_sleep

    elapsed, err = validate_elapsed_with_sleep(
        10.0, 10.0,
        now_monotonic=10.5, now_continuous=10.5,
        require_continuous=True, continuous_provenance=False,
    )
    assert elapsed is None and err == "suspend_clock_unavailable"


def test_continuous_sample_fallback_and_oserror_fail_closed(monkeypatch):
    from types import SimpleNamespace

    from desk_robot import sleep_clock as sc

    with monkeypatch.context() as mp:
        mp.setattr(sc.sys, "platform", "win32")
        mp.setattr(sc, "time", SimpleNamespace(monotonic=lambda: 10.5))
        assert sc.continuous_monotonic_sample() == (10.5, False)
        elapsed, err = sc.validate_elapsed_with_sleep(
            10.0, 10.0, now_monotonic=10.5, require_continuous=True,
        )
        assert elapsed is None and err == "suspend_clock_unavailable"

    def boom():
        raise OSError("clock unavailable")

    monkeypatch.setattr(sc, "continuous_monotonic", boom)
    elapsed, err = sc.validate_elapsed_with_sleep(10.0, 10.0, now_monotonic=10.5)
    assert elapsed is None and err == "suspend_clock_unavailable"
    assert math.isinf(sc.elapsed_with_sleep(10.0, 10.0, now_monotonic=10.5))


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["waiting", "interrupted"])
async def test_group_activity_clock_failure_does_not_strand_owner(monkeypatch, tmp_path, phase):
    fleet = load_settings(ROOT / "config/fleet.simulation.toml")
    fleet.memory_dir = tmp_path
    ids = ["robot-01", "robot-02"]
    entered, release = asyncio.Event(), asyncio.Event()

    class PendingChat(SimulatedChat):
        async def reply(self, history):
            if "Pending social exchange" in history[1]["content"]:
                entered.set()
                await release.wait()
            return await super().reply(history)

    speaker = SimulatedSpeaker()
    conv = Conversation(fleet, PendingChat(), speaker)
    fault_robot, other_robot = ids if phase == "interrupted" else ids[::-1]
    original_clock = conversation_mod.continuous_monotonic
    injected = False

    def clock():
        nonlocal injected
        row = conv._group_activity.get(fault_robot, {})
        if (not injected and row.get("status") == phase
                and (phase == "interrupted" or "updated_continuous_at" not in row)):
            injected = True
            raise OSError("group activity stamp unavailable")
        return original_clock()

    monkeypatch.setattr(conversation_mod, "continuous_monotonic", clock)
    pending = asyncio.create_task(conv.run(
        ids, "Pending social exchange", utterances=2, origin="autonomous_social",
        permission_check=lambda: True,
    ))
    ready = asyncio.create_task(entered.wait())
    try:
        done, _ = await asyncio.wait(
            {pending, ready}, timeout=1, return_when=asyncio.FIRST_COMPLETED,
        )
        assert ready in done and not pending.done()
        assert conv.active is pending and conv.pending_social_owner is pending
        assert not speaker.spoken
        if phase == "waiting":
            assert injected and conv.group_activity_timeline(fault_robot) == []
            assert conv.group_activity_timeline(other_robot)[0]["status"] == "speaking"
        await conv.stop()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert injected and conv.active is None and conv.pending_social_owner is None
        assert not conv.session_lock.locked() and not conv.speaker_lock.locked()
        assert conv.group_activity_timeline(other_robot)[0]["status"] == "interrupted"
        if phase == "interrupted":
            assert conv.group_activity_timeline(fault_robot) == []
        transcript = await conv.run(ids, "Operator follow-up", utterances=2)
        assert [turn["robot_id"] for turn in transcript] == ids
        assert [rid for rid, _ in speaker.spoken] == ids
    finally:
        release.set()
        for task in (pending, ready):
            if not task.done():
                task.cancel()
        await asyncio.gather(pending, ready, return_exceptions=True)
