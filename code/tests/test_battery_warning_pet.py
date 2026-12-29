"""Integration regression for battery-only optional speech admission."""
import asyncio
import math
from pathlib import Path

import httpx
import pytest
from desk_robot.aux import validate_aux
from desk_robot.config import load_settings
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.pet import PetController
from desk_robot.proactive_brain import BrainDecision
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
from desk_robot.vision import SceneChange


def battery_observer(tmp_path, monkeypatch=None):
    fleet = load_settings(Path(__file__).resolve().parents[1] / "config/fleet.example.toml")
    fleet.memory_dir = tmp_path
    robot = fleet.robot("robot-01")
    robot.battery_low_percent = 20
    robot.autonomous_low_battery_dock_enabled = True
    memory = MemoryStore(tmp_path, [r.id for r in fleet.robots])
    chat = Conversation(fleet, SimulatedChat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(fleet, {}, chat, memory, object())
    state = pet.states[robot.id]
    state.enabled, state.generation = True, 7
    calls = []
    pet.on_low_battery_dock = lambda robot_id, initial: calls.append((robot_id, initial))
    # This matrix owns acquisition/recovery, memory and dock episode admission;
    # speech grounding and physical motor dispatch have separate regressions.
    if monkeypatch is not None:
        import time
        from types import SimpleNamespace

        import desk_robot.pet as pet_module

        frozen_mono = time.monotonic()
        frozen_cont = pet_module.continuous_monotonic()
        monkeypatch.setattr(
            pet_module, "time",
            SimpleNamespace(monotonic=lambda: frozen_mono, time=time.time),
        )
        monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: frozen_cont)
        monkeypatch.setattr(pet, "_consider_speech", lambda *_args, **_kwargs: None)

    async def observe(soc, seq, *, valid=True, age_ms=10, elapsed_ms=0):
        data = validate_aux({
            "robot_id": robot.id,
            "pulse": {"present": False, "valid": False, "part_id": 0,
                      "red": 0, "ir": 0, "age_ms": 0, "bpm": None, "medical": False},
            "angles": {"raw": [0, 0, 0], "present_mask": 0, "valid_mask": 0,
                       "magnet": [0, 0, 0], "seq": [0, 0, 0], "age_ms": [0, 0, 0],
                       "boot_id": 3},
            "force": {"adc": [0, 0], "jaw_seq": 0, "valid": False,
                      "calibrated": False, "boot_id": 3},
            "climate": {"temp_centi": 0, "rh_centi": 0, "valid": False},
            "power": {"cell_mv": 3700, "soc_centi": soc, "bus_mv": 5000,
                      "shunt_uv": 0, "fuel_valid": valid, "fuel_seq": seq,
                      "fuel_age_ms": age_ms, "monitor_valid": False,
                      "current_calibrated": False},
            "proximity": {"raw": 0, "valid": False, "gesture": 0,
                          "gesture_events": 0, "physically_qualified": False, "boot_id": 3},
        }, robot.id)
        await pet._observe_aux(
            robot.id, state.generation, data, request_elapsed_ms=elapsed_ms,
        )

    return pet, state, memory, calls, observe


@pytest.mark.parametrize("soc", [1999, 2000, 2001])
async def test_aux_low_charge_requires_three_fresh_acquisitions_at_exact_boundary(
    tmp_path, monkeypatch, soc,
):
    pet, state, memory, calls, observe = battery_observer(tmp_path, monkeypatch)
    try:
        await observe(5000, 1)  # accepted healthy baseline, not a low sample
        for seq in (2, 3):
            await observe(soc, seq)
            assert state.last_battery_low is False and calls == []
            assert not state.low_battery_dock_episode_attempted
        await observe(soc, 4)
        expected = soc <= 2000
        assert state.last_battery_low is expected
        assert state.low_battery_dock_episode_attempted is expected
        assert calls == ([("robot-01", False)] if expected else [])
        assert sum(row.kind == "battery_low" for row in memory.recent("robot-01")) == int(expected)
        assert memory.count("robot-02") == 0
    finally:
        await pet.close()


@pytest.mark.parametrize("soc", [2199, 2200, 2201])
@pytest.mark.parametrize("interruption", ["none", "invalid", "stale", "replay", "backward"])
async def test_aux_recovery_requires_two_fresh_samples_before_resetting_dock_episode(
    tmp_path, monkeypatch, soc, interruption,
):
    pet, state, memory, calls, observe = battery_observer(tmp_path, monkeypatch)
    try:
        await observe(5000, 1)
        for seq in (2, 3, 4):
            await observe(2000, seq)
        assert state.last_battery_low is True
        assert state.low_battery_dock_episode_attempted and len(calls) == 1
        await observe(soc, 5)
        assert state.last_battery_low is True and state.low_battery_dock_episode_attempted
        if interruption != "none":
            await observe(
                soc, {"invalid": 6, "stale": 6, "replay": 5, "backward": 4}[interruption],
                valid=interruption != "invalid", age_ms=499 if interruption == "stale" else 10,
                elapsed_ms=1 if interruption == "stale" else 0,
            )
            assert state.recovered_fuel_streak == 0
            assert state.last_battery_low is True and state.low_battery_dock_episode_attempted
            await observe(soc, 7)
            assert state.last_battery_low is True and state.low_battery_dock_episode_attempted
            final_seq = 8
        else:
            final_seq = 6
        await observe(soc, final_seq)
        recovered = soc >= 2200
        assert state.last_battery_low is (not recovered)
        assert state.low_battery_dock_episode_attempted is (not recovered)
        assert len(calls) == 1
        # Only a confirmed recovery permits a new three-acquisition low episode.
        for seq in range(final_seq + 1, final_seq + 4):
            await observe(2000, seq)
        assert len(calls) == (2 if recovered else 1)
        expected_events = 2 if recovered else 1
        events = sum(row.kind == "battery_low" for row in memory.recent("robot-01"))
        assert events == expected_events
    finally:
        await pet.close()


@pytest.mark.parametrize("stage", [
    "memory", "floor", "model", "synthesis", "submitted", "new_low", "still_low", "one_sample",
])
async def test_low_warning_belongs_to_its_confirmed_episode(tmp_path, monkeypatch, stage):
    from desk_robot.speech_adapters import KokoroHeadSpeaker

    pet, state, memory, _, observe = battery_observer(tmp_path)
    robot = pet.settings.robot("robot-01")
    robot.device_id = "test-head"
    robot.autonomous_low_battery_dock_enabled = False
    pet.on_low_battery_dock = None
    pet.set_voice_monitor_ready(True)
    conversation = pet.conversation
    decisions, sent = [], []

    async def next_low():
        for seq in (7, 8, 9):
            await observe(1990, seq)

    async def advance():
        await observe(1990 if stage == "still_low" else 2220, 5)
        if stage != "one_sample":
            await observe(1990 if stage == "still_low" else 2220, 6)
        assert state.last_battery_low is (stage in {"still_low", "one_sample"})
        if stage == "new_low":
            await next_low()  # Same wording, new evidence before the old decision returns.

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            decisions.append(state.last_fuel_seq)
            if len(decisions) == 1 and stage in {"model", "new_low", "still_low", "one_sample"}:
                await advance()
            return BrainDecision(
                action="speak", text="My battery is low.", turn_generation=turn_generation,
            )

    class Client:
        async def post(self, url, **kwargs):
            assert url.endswith("/v1/audio/speech")
            if state.last_fuel_seq == 4 and stage == "synthesis":
                await advance()
            return httpx.Response(200, request=httpx.Request("POST", url), content=b"RIFFtest")

    async def bridge(route, payload):
        if route == "/session":
            return {**payload, "expires_in_seconds": 60 if payload["enabled"] else 0}
        assert route == "/speak"
        sent.append(state.last_fuel_seq)
        if stage == "submitted":
            await advance()
        return {
            "device_id": robot.device_id, "transmitted": True, "physical_playback_verified": False,
        }

    async def settle():
        async with asyncio.timeout(3):
            while task := state.deferred_speech_task or pet._speech_task:
                await task

    conversation.chat = Chat()
    conversation.speaker = KokoroHeadSpeaker(pet.settings, Client())
    monkeypatch.setattr(conversation.speaker, "_bridge", bridge)
    if stage == "memory":
        store = pet._store_observation

        async def delayed_store(*args, **kwargs):
            if state.last_fuel_seq == 4:
                await advance()
            await store(*args, **kwargs)

        monkeypatch.setattr(pet, "_store_observation", delayed_store)
    try:
        if stage == "floor":
            conversation.active = asyncio.current_task()
        await observe(5000, 1)
        for seq in (2, 3, 4):
            await observe(1990, seq)
        if stage == "floor":
            assert state.deferred_speech_candidate is not None
            await advance()
            conversation.active = None
        await settle()
        assert state.last_error is None
        if stage in {"still_low", "one_sample"}:
            assert sent == [state.last_fuel_seq] and state.spoken == 1
            return
        if stage == "new_low":
            assert decisions == [4, 9]
        else:
            if stage == "submitted":
                assert sent == [4]
            else:
                assert sent == [] and state.spoken == 0
                assert conversation._speaker_drain_generation[robot.id] == 0
                assert state.last_battery_warning_at == pet._group_last_spoken == -math.inf
                if stage in {"memory", "floor"}:
                    assert not decisions
            await next_low()
            await settle()
        assert sent == ([4] if stage == "submitted" else [9])
        assert conversation._speaker_drain_generation[robot.id] == 1
        assert state.spoken == 1 and math.isfinite(state.last_battery_warning_at)
        assert math.isfinite(pet._group_last_spoken)
        assert sum(row.kind == "battery_low" for row in memory.recent(robot.id)) == 2
    finally:
        conversation.active = None
        await pet.close()


async def test_battery_warning_cooldown_survives_description_and_generation_changes(
    fleet, tmp_path,
):
    class BatteryChat:
        async def decide(self, _context, _available_tools, *, turn_generation=0):
            return BrainDecision(
                action="speak", text="My charge is getting low.", turn_generation=turn_generation,
            )

    class NoScene:
        async def compare(self, before, after):
            raise AssertionError("Battery speech does not require a camera")

    memory = MemoryStore(tmp_path, [r.id for r in fleet.robots])
    speaker = SimulatedSpeaker()
    pet = PetController(
        fleet, {}, Conversation(fleet, BatteryChat(), speaker, memory=memory),
        memory, NoScene(), speech_cooldown=0,
    )
    state = pet.states["robot-01"]
    state.enabled, state.generation = True, 95
    try:
        pet._consider_speech(
            "robot-01", SceneChange("battery_low", "Fuel gauge started low", 1.0), 95,
        )
        async with asyncio.timeout(2):
            while pet._speech_task is not None:
                await asyncio.sleep(0.01)
        assert speaker.spoken == [("robot-01", "My charge is getting low.")]
        assert math.isfinite(state.last_battery_warning_at)
        assert pet.states["robot-02"].last_battery_warning_at == -math.inf

        # A new episode or observer restart can change the description.
        # Neither the wording nor a zero general cooldown may refund this budget.
        state.generation += 1
        pet._consider_speech(
            "robot-01", SceneChange("battery_low", "Fuel gauge remains low", 1.0), 96,
        )
        assert pet._speech_task is None
        assert state.last_initiative_gate_reason == "battery_warning_cooldown"
        assert len(speaker.spoken) == 1
    finally:
        state.enabled = False
        await pet.close()


async def test_deferred_low_battery_dock_rechecks_voltage_after_voice(monkeypatch, tmp_path):
    """A valid low-charge request cannot spend a permit after voltage falls during speech."""
    from types import MethodType, SimpleNamespace
    from unittest.mock import AsyncMock, Mock, sentinel

    from desk_robot import controller

    robot_id = "robot-01"
    robot = SimpleNamespace(
        autonomous_low_battery_dock_enabled=True,
        motion_enabled=True,
        dock_turn_sign=1,
        dock_forward_sign=1,
        dock_beacon_id=1,
        dock_calibration=tmp_path / "calibration.json",
        motor_backend="dc_pwm_guarded",
        battery_low_percent=20,
    )
    monkeypatch.setattr(controller, "load_real_dock_calibration", Mock())
    for cell_mv in (3349, 3350):
        power = {
            "fuel_valid": True, "cell_mv": 3650, "soc_centi": 1800,
            "fuel_seq": 1, "fuel_age_ms": 10,
        }
        head = SimpleNamespace(status=AsyncMock(return_value={
            "robot_id": robot_id, "backend": robot.motor_backend, "armed": False,
            "touch": {"active": False},
            "safety": {"required": True, "ready": True, "fault": "none"},
            "imu": {"family": 4, "valid": True, "age_ms": 10,
                    "acc": [0, 0, 16384], "gyro": [0, 0, 0]},
            "ranges": {"present_mask": 31, "valid_mask": 31,
                       "mm": [50, 50, 50, 50, 600], "age_ms": [5] * 5},
            "power": power,
        }), command=AsyncMock())
        coord = SimpleNamespace(
            robot=Mock(return_value=robot),
            settings=SimpleNamespace(
                camera_consent_generation=1, mode="hardware", voice_vision_tools_enabled=True,
            ),
            heads={robot_id: head},
            dock_inhibited=Mock(return_value=False),
            tasks={},
            voice_blocks_motion=Mock(return_value="human voice active"),
            permits={},
            closed=False,
            _permit_epoch={robot_id: 0},
            _robot_busy=Mock(return_value=False),
            _stop_confirmations=SimpleNamespace(blocked=Mock(return_value=False)),
            dock=Mock(return_value=sentinel.dock_job),
        )
        for name in ("_record_local_fault", "_hardware_preflight", "_retire_permit",
                     "operator_arm", "request_autonomous_low_battery_dock"):
            setattr(coord, name, MethodType(getattr(controller.Coordinator, name), coord))
        assert await coord.request_autonomous_low_battery_dock(robot_id) is None
        head.status.assert_not_awaited()
        coord.dock.assert_not_called()
        assert not coord.permits
        initial, expires_at, grant = coord._deferred_autonomous_dock.pop(robot_id)

        # Re-enter the same request with the original expiry and consent, as the
        # deferred dispatcher does. Only the new head receipt may grant motion.
        power.update(cell_mv=cell_mv, fuel_seq=2)
        coord.voice_blocks_motion.return_value = None
        result = await coord.request_autonomous_low_battery_dock(
            robot_id, initial_low=initial, _expires_at=expires_at, _camera_grant=grant,
        )
        head.status.assert_awaited_once()
        head.command.assert_not_awaited()
        if cell_mv < 3350:
            assert result is None
            coord.dock.assert_not_called()
            assert not coord.permits
        else:
            assert result is sentinel.dock_job
            coord.dock.assert_called_once_with(robot_id)
            assert robot_id in coord.permits


@pytest.mark.parametrize("cell_mv, expect_dispatch", [(3349, False), (3350, True)])
async def test_schedule_deferred_dispatch_wakes_autonomous_dock_without_manual_queue(
    monkeypatch, tmp_path, cell_mv, expect_dispatch,
):
    """#367: autonomous-only deferred dock runs through the real scheduler after voice release."""
    from types import MethodType, SimpleNamespace
    from unittest.mock import AsyncMock, Mock, sentinel

    from desk_robot import controller

    robot_id = "robot-01"
    robot = SimpleNamespace(
        autonomous_low_battery_dock_enabled=True,
        motion_enabled=True,
        dock_turn_sign=1,
        dock_forward_sign=1,
        dock_beacon_id=1,
        dock_calibration=tmp_path / "calibration.json",
        motor_backend="dc_pwm_guarded",
        battery_low_percent=20,
    )
    monkeypatch.setattr(controller, "load_real_dock_calibration", Mock())
    power = {
        "fuel_valid": True, "cell_mv": 3650, "soc_centi": 1800,
        "fuel_seq": 1, "fuel_age_ms": 10,
    }
    head = SimpleNamespace(status=AsyncMock(return_value={
        "robot_id": robot_id, "backend": robot.motor_backend, "armed": False,
        "touch": {"active": False},
        "safety": {"required": True, "ready": True, "fault": "none"},
        "imu": {"family": 4, "valid": True, "age_ms": 10,
                "acc": [0, 0, 16384], "gyro": [0, 0, 0]},
        "ranges": {"present_mask": 31, "valid_mask": 31,
                   "mm": [50, 50, 50, 50, 600], "age_ms": [5] * 5},
        "power": power,
    }), command=AsyncMock())
    coord = SimpleNamespace(
        robot=Mock(return_value=robot),
        settings=SimpleNamespace(
            camera_consent_generation=1, mode="hardware", voice_vision_tools_enabled=True,
        ),
        heads={robot_id: head},
        dock_inhibited=Mock(return_value=False),
        tasks={},
        voice_blocks_motion=Mock(return_value="human voice active"),
        permits={},
        closed=False,
        _fleet_motion_owner=None,
        _permit_epoch={robot_id: 0},
        _robot_busy=Mock(return_value=False),
        _stop_confirmations=SimpleNamespace(blocked=Mock(return_value=False)),
        dock=Mock(return_value=sentinel.dock_job),
    )
    for name in (
        "_ensure_voice_gate", "schedule_deferred_dispatch", "dispatch_next_deferred",
        "_record_local_fault", "_hardware_preflight", "_retire_permit",
        "operator_arm", "request_autonomous_low_battery_dock",
    ):
        setattr(coord, name, MethodType(getattr(controller.Coordinator, name), coord))
    coord._ensure_voice_gate()
    assert await coord.request_autonomous_low_battery_dock(robot_id) is None
    assert not coord._deferred_voice_queue
    assert robot_id in coord._deferred_autonomous_dock
    assert coord.schedule_deferred_dispatch() is None

    power.update(cell_mv=cell_mv, fuel_seq=2)
    coord.voice_blocks_motion.return_value = None
    task = coord.schedule_deferred_dispatch()
    assert task is not None
    result = await asyncio.wait_for(task, timeout=2.0)
    assert not coord._deferred_autonomous_dock
    head.status.assert_awaited_once()
    head.command.assert_not_awaited()
    if expect_dispatch:
        assert result is sentinel.dock_job
        coord.dock.assert_called_once_with(robot_id)
        assert robot_id in coord.permits
    else:
        assert result is None
        coord.dock.assert_not_called()
        assert not coord.permits
