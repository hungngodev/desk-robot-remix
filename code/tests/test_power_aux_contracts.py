"""Consolidated power aux contract tests."""

from __future__ import annotations

import importlib.util
import math
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from desk_robot import api_readonly_context, sleep_clock
from desk_robot import controller as controller_mod
from desk_robot import operations as operations_mod
from desk_robot.api_robot_status import register_robot_status_routes
from desk_robot.aux import NoseDialGate, fresh_aux_acquisition, validate_aux
from desk_robot.config import RobotConfig, Settings
from desk_robot.controller import Coordinator, OperationError, _require_safe_fuel_sample
from desk_robot.initiative_policy import (
    battery_warning_pending,
    cooldown_pending,
    event_window_has_capacity,
    quiet_voice_reason,
    receipt_veto,
)
from desk_robot.operations import dispatch_job_command
from desk_robot.sensor_event_contract import (
    FUEL_SAMPLE_MAX_AGE_MS,
    fuel_sample_is_fresh,
    is_valid_fuel_measurement,
)
from desk_robot.simulator import SimulatedHead, SimulationVision
from desk_robot.transport import HttpHead
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

# --- Merged from test_aux.py ---

def _angles(seq, raw=100, age=0):
    return {
        "boot_id": 1, "raw": [raw, 0, 0], "valid_mask": 1,
        "present_mask": 1, "magnet": [32, 0, 0],
        "seq": [seq, 0, 0], "age_ms": [age, 0, 0],
    }


@pytest.mark.parametrize("threshold", [None, True, -1, 79, 1801, float("nan"),
                                       float("inf"), "80"])
def test_invalid_nose_threshold_does_not_consume_sequence(threshold):
    gate = NoseDialGate()
    assert not gate.observe(_angles(1), boot_id=1, threshold=80, request_elapsed_ms=0)
    assert not gate.observe(_angles(2, 500), boot_id=1, threshold=threshold,
                            request_elapsed_ms=0)
    assert gate.last_angle is None
    assert gate.last_seq == 1
    assert not gate.observe(_angles(2, 500), boot_id=1, threshold=80, request_elapsed_ms=0)
    assert gate.observe(_angles(3, 581), boot_id=1, threshold=80, request_elapsed_ms=0)


@pytest.mark.parametrize("previous_seq", [True, 0, -1, 2**32, 1.5, float("nan"), "1"])
def test_invalid_previous_acquisition_sequence_is_rejected(previous_seq):
    reading = {"valid": True, "seq": 2, "age_ms": 0}
    assert not fresh_aux_acquisition(reading, previous_seq=previous_seq, max_age_ms=350)


@pytest.mark.parametrize("max_age_ms", [True, 0, -1, 2**32, 1.5, float("nan"),
                                       float("inf"), "350"])
def test_invalid_acquisition_lifetime_is_rejected(max_age_ms):
    reading = {"valid": True, "seq": 2, "age_ms": 0}
    assert not fresh_aux_acquisition(reading, previous_seq=1, max_age_ms=max_age_ms)


def test_valid_nose_rollover_and_exact_deadband():
    gate = NoseDialGate()
    assert not gate.observe(_angles(0xffffffff, 4090), boot_id=1, threshold=80,
                            request_elapsed_ms=0)
    assert not gate.observe(_angles(1, 74), boot_id=1, threshold=80, request_elapsed_ms=0)
    assert gate.observe(_angles(2, 155), boot_id=1, threshold=80, request_elapsed_ms=0)
    assert not gate.observe(_angles(1, 1000), boot_id=1, threshold=80, request_elapsed_ms=0)
    assert gate.last_seq == 2
    assert gate.last_angle == 155


# --- Merged from test_aux_validation_phases.py ---

@pytest.fixture
def frame():
    return {
        "robot_id": "robot-01",
        "pulse": {"present": True, "valid": True, "part_id": 21,
                  "red": 200, "ir": 30000, "age_ms": 45, "bpm": None,
                  "medical": False},
        "angles": {"raw": [2000, 4095, 0], "present_mask": 3,
                   "valid_mask": 1, "magnet": [32, 0, 0],
                   "seq": [1, 0, 0], "age_ms": [0, 0, 0]},
        "force": {"adc": [1024, -55], "jaw_seq": 100, "valid": True,
                  "calibrated": False},
        "climate": {"temp_centi": 2150, "rh_centi": 4555, "valid": True},
        "power": {"cell_mv": 3900, "soc_centi": 7500, "bus_mv": 5000,
                  "shunt_uv": -100, "fuel_valid": True, "fuel_seq": 10,
                  "monitor_valid": True, "current_calibrated": False},
        "proximity": {"raw": 99, "valid": True, "gesture": 1,
                      "gesture_events": 3, "physically_qualified": False},
    }


@pytest.mark.parametrize("field", [
    "jaw_age_ms", "jaw_valid", "belly_seq", "belly_age_ms", "belly_valid",
])
def test_force_explicit_null_is_not_an_omitted_legacy_field(frame, field):
    assert validate_aux(frame, "robot-01") is frame
    frame["force"][field] = None
    with pytest.raises(ValueError) as error:
        validate_aux(frame, "robot-01")
    assert str(error.value) == "Invalid uncalibrated FSR sample"


@pytest.mark.parametrize("group,field", [
    ("pulse", "seq"), ("climate", "seq"), ("climate", "age_ms"),
    ("bmp280", "seq"), ("bmp280", "age_ms"), ("power", "fuel_seq"),
])
def test_legacy_optional_null_clock_remains_raw_compatible(frame, group, field):
    frame["bmp280"] = {"present": True, "valid": True, "chip_id": 0x58,
                       "temp_centi": 2000, "pressure_pa": 100000,
                       "physically_verified": False}
    frame[group][field] = None
    assert validate_aux(frame, "robot-01") is frame


@pytest.mark.parametrize("first,second,message", [
    (("pulse", "medical", True), ("angles", "valid_mask", 7),
     "Invalid raw MAX30102 paw source"),
    (("angles", "boot_id", 0), ("force", "calibrated", True),
     "Invalid AS5600 acquisition provenance"),
    (("power", "shunt_uv", 81920), ("power", "fuel_seq", 0),
     "Invalid INA226 saturated shunt source"),
    (("power", "fuel_age_ms", None), ("power", "pack_age_ms", None),
     "Invalid MAX17048 fuel acquisition age"),
    (("force", "boot_id", 0), ("proximity", "raw", 256),
     "Invalid APDS9960 source"),
])
def test_first_error_is_stable_when_multiple_groups_fail(frame, first, second, message):
    for group, key, value in (first, second):
        frame[group][key] = value
    original = deepcopy(frame)
    with pytest.raises(ValueError) as error:
        validate_aux(frame, "robot-01")
    assert str(error.value) == message
    assert frame == original


def test_optional_groups_are_checked_before_diagnostic_normalization(frame):
    frame["pulse"]["age_ms"] = 251
    frame["proximity"]["raw"] = 255
    frame["bmp280"] = []
    frame["dock"] = []
    frame["nfc"] = []
    for group, message in (
        ("bmp280", "Invalid optional BMP280 ambient sample"),
        ("dock", "Invalid optional read only dock pin status"),
        ("nfc", "Invalid read only PN532 toy tag evidence"),
    ):
        original = deepcopy(frame)
        with pytest.raises(ValueError) as error:
            validate_aux(frame, "robot-01")
        assert str(error.value) == message
        assert frame == original
        del frame[group]
    original = deepcopy(frame)
    result = validate_aux(frame, "robot-01")
    assert result == {
        **original,
        "pulse": {**original["pulse"], "valid": False},
        "proximity": {**original["proximity"], "valid": False, "saturated": True},
    }
    assert frame == original
    for group in ("angles", "force", "climate", "power"):
        assert result[group] is frame[group]


@pytest.mark.parametrize("field", ["seq", "age_ms", "g_age_ms"])
@pytest.mark.parametrize("bad_value", [True, None, -1, 2**32, "10", 1.5])
def test_proximity_clocks_reject_bad_types_and_bounds(frame, field, bad_value):
    frame["proximity"][field] = bad_value
    with pytest.raises(ValueError, match="Invalid APDS9960 source"):
        validate_aux(frame, "robot-01")


# --- Merged from test_battery_warning.py ---

@pytest.mark.parametrize(("now", "last", "expected"), [
    (100.0, -math.inf, False),
    (100.0, 100.0, True),
    (219.999, 100.0, True),
    (220.0, 100.0, False),
    (99.0, 100.0, False),
])
def test_battery_warning_minimum_interval(now, last, expected):
    assert battery_warning_pending(now=now, last=last) is expected


@pytest.mark.parametrize(("elapsed", "expected"), [
    (math.nextafter(0.0, -math.inf), True),
    (0.0, True),
    (math.nextafter(0.0, math.inf), True),
    (math.nextafter(120.0, -math.inf), True),
    (120.0, False),
    (math.nextafter(120.0, math.inf), False),
])
def test_battery_warning_adjacent_float_edges(elapsed, expected):
    assert battery_warning_pending(now=elapsed, last=0.0) is expected


@pytest.mark.parametrize(("cell_mv", "soc_centi", "expected"), [
    (2499, 5000, False),
    (2500, 5000, True),
    (2501, 5000, True),
    (4499, 5000, True),
    (4500, 5000, True),
    (4501, 5000, False),
    (3700, -1, False),
    (3700, 0, True),
    (3700, 1, True),
    (3700, 9999, True),
    (3700, 10000, True),
    (3700, 10001, False),
])
def test_battery_warning_fuel_measurement_edges(cell_mv, soc_centi, expected):
    assert is_valid_fuel_measurement(cell_mv, soc_centi) is expected


@pytest.mark.parametrize("cell_mv", range(3260, 3341))
def test_brownout_noise_is_valid_evidence_but_not_new_motion_admission(cell_mv):
    power = {"fuel_valid": True, "cell_mv": cell_mv, "soc_centi": 5000}
    assert is_valid_fuel_measurement(cell_mv, 5000)
    with pytest.raises(OperationError, match="preflight depleted"):
        _require_safe_fuel_sample(
            power, min_cell_mv=3350, min_soc_centi=500,
            context="preflight", depleted_message="preflight depleted",
        )
    # A live operation uses the lower cutoff, but only WROOM can clear its latch.
    if cell_mv < 3300:
        with pytest.raises(OperationError, match="operation depleted"):
            _require_safe_fuel_sample(
                power, min_cell_mv=3300, min_soc_centi=300,
                context="operation", depleted_message="operation depleted",
            )
    else:
        _require_safe_fuel_sample(
            power, min_cell_mv=3300, min_soc_centi=300,
            context="operation", depleted_message="operation depleted",
        )


# --- Merged from test_cooldown_clock_epoch.py ---

@pytest.mark.parametrize("interval", [12.0, 30.0, 90.0, 120.0, 140.0])
def test_future_speech_receipt_does_not_lock_optional_budget(interval):
    assert not cooldown_pending(now=10.0, last=10_000.0, interval=interval)
    assert cooldown_pending(now=10.0, last=10.0, interval=interval)
    assert cooldown_pending(now=10.0 + interval - 0.01, last=10.0, interval=interval)
    assert not cooldown_pending(now=10.0 + interval, last=10.0, interval=interval)


def test_full_event_window_recovers_without_evicting_current_epoch_fences():
    entries = {(None, "scene", str(index)): 1000.0 for index in range(63)}
    recent = (None, "scene", "recent")
    entries[recent] = 9.0
    incoming = (None, "scene", "incoming")
    assert event_window_has_capacity(entries, incoming, now=10.0, window=12.0)
    assert entries == {recent: 9.0}


def test_epoch_recovery_does_not_relax_voice_or_evidence_vetoes():
    assert quiet_voice_reason(
        local_quiet=False, scheduled_quiet=False, human_active=lambda: True,
    ) == "human_floor_busy"
    assert quiet_voice_reason(
        local_quiet=True, scheduled_quiet=False, human_active=lambda: False,
    ) is not None
    assert receipt_veto(
        now=10.0, offered_at=1000.0, max_age=12.0,
        quiet_changed_at=0.0, latest_human_turn=None,
    ) == "event_expired_before_admission"


# --- Merged from test_fuel_sample_freshness.py ---

@pytest.mark.parametrize(
    ("age", "elapsed", "expected"),
    [
        (0, 0, True),
        (499, 0, True),
        (499, 0.5, True),
        (499, 1, False),
        (250, 250, False),
        (0, 499.9, True),
        (0, 500, False),
        (500, 0, False),
        (-1, 0, False),
        (0, -1, False),
        (True, 0, False),
        (0, False, False),
        (1.0, 0, False),
        (None, 0, False),
        (0, None, False),
        ("1", 0, False),
        (0, "1", False),
        (0, float("nan"), False),
        (0, float("inf"), False),
        (0, -float("inf"), False),
        (10**400, 0, False),
        (0, 10**400, False),
    ],
)
def test_fuel_freshness_boundaries(age, elapsed, expected):
    assert fuel_sample_is_fresh(age, elapsed) is expected


def test_default_is_wire_age_only():
    assert FUEL_SAMPLE_MAX_AGE_MS == 500
    assert fuel_sample_is_fresh(499)
    assert not fuel_sample_is_fresh(500)


# --- Merged from test_power_tool_turn_fence.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scenario", "awake", "continuous", "expected_status", "age_ms"),
    [
        ("current", 0.125, 0.125, 200, 150),
        ("short_sleep", 0.125, 0.25, 200, 275),
        ("awake_expired", 0.5, 0.5, 200, None),
        ("sleep_expired", 0.125, 0.5, 200, None),
        ("regressed_clock", 0.125, -0.125, 200, None),
        ("interrupted", 0.125, 0.125, 409, None),
        ("sleep_interrupted", 0.125, 0.5, 409, None),
        ("reconnected", 0.125, 0.125, 409, None),
        ("missing_owner", 0.125, 0.125, 409, None),
        ("dashboard", 0.125, 0.125, 200, 150),
    ],
)
async def test_power_tool_requires_same_live_human_turn_after_wroom_read(
    settings, frame, monkeypatch, scenario, awake, continuous, expected_status, age_ms,
):
    settings.mode = "hardware"
    original = SimpleNamespace(_turn_epoch={"robot-01": 7})
    runtime = SimpleNamespace(
        multimodal=None if scenario == "missing_owner" else original,
    )
    receipts = []
    reads = []
    clocks = SimpleNamespace(
        monotonic=lambda: awake if reads else 0.0,
        clock_gettime=lambda _: continuous if reads else 0.0,
        CLOCK_MONOTONIC=1,
        CLOCK_BOOTTIME=2,
    )
    monkeypatch.setattr(sleep_clock, "time", clocks)
    monkeypatch.setattr(api_readonly_context, "time", clocks)

    head_config = RobotConfig(
        id="robot-01", name="Test Pet", head_url="http://inert-head",
        token_env="DESK_ROBOT_HEAD_01_TOKEN",
    )
    monkeypatch.setenv(head_config.token_env, "c" * 40)
    frame["power"]["fuel_age_ms"] = 25

    def head_response(request):
        assert request.method == "GET" and request.url.path == "/api/aux"
        assert request.headers["Authorization"] == "Bearer " + "c" * 40
        reads.append(request.url.path)
        if scenario in ("interrupted", "sleep_interrupted"):
            original._turn_epoch["robot-01"] += 1
        elif scenario == "reconnected":
            # Same numeric turn on a different owner is NOT the same turn.
            runtime.multimodal = SimpleNamespace(_turn_epoch={"robot-01": 7})
        return httpx.Response(200, json=frame)

    def requested(request, robot_id):
        if request.headers.get("x-desk-robot-tool-receipt") != "1":
            return None
        visual = runtime.multimodal
        return (visual, visual._turn_epoch[robot_id]) if visual is not None else None

    def remember(owner, robot_id, kind, summary):
        if owner is None:
            return False
        current(owner, robot_id, "Voice power tool turn superseded during read")
        receipts.append((robot_id, kind, summary))
        return True

    def current(owner, robot_id, detail):
        visual, generation = owner
        if (runtime.multimodal is not visual
                or visual._turn_epoch.get(robot_id) != generation):
            raise HTTPException(409, detail)

    app = FastAPI()
    app.state.runtime = runtime
    async with httpx.AsyncClient(transport=httpx.MockTransport(head_response)) as device:
        fleet = SimpleNamespace(
            robot=lambda robot_id: robot_id,
            heads={"robot-01": HttpHead(head_config, device)},
        )
        api_readonly_context.register_readonly_context_routes(
            app, settings, authorize=lambda: None,
            coordinator=lambda: fleet,
            requested_tool_context=requested,
            remember_tool_context=remember,
            current_tool_context=current,
            native_pet_speech_policy=lambda robot_id: {},
        )
        headers = {} if scenario == "dashboard" else {"x-desk-robot-tool-receipt": "1"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://in-process",
        ) as client:
            response = await client.get("/v1/pet/robot-01/power-status", headers=headers)

    assert response.status_code == expected_status
    assert reads == ([] if scenario == "missing_owner" else ["/api/aux"])
    if expected_status == 409:
        assert "3900" not in response.text
        assert "7500" not in response.text
        assert receipts == []
    else:
        data = response.json()
        assert data["gauge_available"] is (age_ms is not None)
        assert data["raw_fuel_age_ms"] == age_ms
        assert data["reported_cell_mv"] == (3900 if age_ms is not None else None)
        assert data["reported_soc_centi"] == (7500 if age_ms is not None else None)
        assert data["raw_fuel_acquisition_seq"] == (10 if age_ms is not None else None)
        for field in (
            "sample_freshness_verified", "charging_verified", "battery_capacity_verified",
            "motor_authorized", "charging_authorized",
        ):
            assert data[field] is False
        if scenario == "dashboard":
            assert receipts == []
        else:
            (robot_id, kind, summary), = receipts
            assert (robot_id, kind) == ("robot-01", "robot_status")
            if age_ms is None:
                assert "unavailable" in summary and "75.0%" not in summary and "3900" not in summary
            else:
                assert f"75.0% estimate and 3900mV (age {age_ms}ms)" in summary


# --- Merged from test_robot_status_turn_fence.py ---

@pytest.mark.parametrize("endpoint", ("status", "aux"))
@pytest.mark.parametrize(
    ("scenario", "expected"),
    (
        ("current", 200),
        ("interrupted", 409),
        ("reconnected", 409),
        ("missing_owner", 409),
        ("dashboard", 200),
    ),
)
def test_delayed_head_telemetry_rejects_superseded_voice_turn(
    settings, endpoint, scenario, expected,
):
    settings.mode = "hardware"
    current = SimpleNamespace(_turn_epoch={"robot-01": 12})
    runtime = SimpleNamespace(
        multimodal=None if scenario == "missing_owner" else current,
    )
    calls = []
    receipts = []

    def maybe_supersede():
        if scenario == "interrupted":
            current._turn_epoch["robot-01"] += 1
        elif scenario == "reconnected":
            # An old head and a new one may share the same numeric epoch.
            runtime.multimodal = SimpleNamespace(_turn_epoch={"robot-01": 12})

    class Head:
        async def status(self):
            calls.append("status")
            maybe_supersede()
            return {
                "robot_id": "robot-01", "backend": "live",
                "armed": False, "safety": {"fault": "old_fault"},
            }

        async def aux_status(self):
            calls.append("aux")
            maybe_supersede()
            return {
                "robot_id": "robot-01",
                "force": {"boot_id": 5},
                "proximity": {"boot_id": 5},
                "climate": {
                    "valid": True, "seq": 15, "age_ms": 20,
                    "temp_centi": 2077, "rh_centi": 4200,
                },
            }

    def requested(request, robot_id):
        if request.headers.get("x-desk-robot-tool-receipt") != "1":
            return None
        visual = runtime.multimodal
        return (visual, visual._turn_epoch[robot_id]) if visual else None

    def remember(owner, robot_id, kind, summary):
        if owner is None:
            return False
        visual, generation = owner
        if visual._turn_epoch.get(robot_id) != generation:
            return False
        receipts.append((robot_id, kind, summary))
        return True

    def current_tool_context(owner, robot_id, message):
        # The standalone fake must enforce the same owner and turn fence
        # as the current authenticated app registration contract.
        if (owner is None or owner[0] is not runtime.multimodal
                or owner[0]._turn_epoch.get(robot_id) != owner[1]):
            raise HTTPException(409, message)

    fleet = SimpleNamespace(
        robot=lambda robot_id: robot_id,
        heads={"robot-01": Head()},
    )
    app = FastAPI()
    app.state.runtime = runtime
    register_robot_status_routes(
        app, settings, authorize=lambda: None,
        coordinator=lambda: fleet,
        requested_tool_context=requested,
        remember_tool_context=remember,
        current_tool_context=current_tool_context,
    )
    headers = (
        {} if scenario == "dashboard"
        else {"x-desk-robot-tool-receipt": "1"}
    )
    with TestClient(app) as client:
        response = client.get(f"/v1/robots/robot-01/{endpoint}", headers=headers)

    assert response.status_code == expected
    assert len(calls) == (0 if scenario == "missing_owner" else 1)
    if expected == 409:
        assert "old_fault" not in response.text
        assert "2077" not in response.text
        assert not receipts
    else:
        assert response.json()["robot_id"] == "robot-01"
        assert len(receipts) == (1 if scenario == "current" else 0)


# --- Merged from test_shunt_adc_saturation_contract.py ---

ROOT_1 = Path(__file__).resolve().parents[2]


def test_ina226_saturation_guard_controls_actual_monitor_validity():
    header = (ROOT_1 / "code/firmware/body/lib/AccessorySensors/AccessoryReadings.h").read_text()
    producer = (ROOT_1 / "code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp").read_text()
    assert "raw == 0x7fffU || raw == 0x8000U" in header
    assert "g.monitor_valid = ina226_shunt_uv_from_raw(shunt, g.shunt_uv);" in producer
    assert "g.shunt_uv = ina226_shunt_uv(" not in producer
    assert producer.index("g.monitor_valid = ina226_shunt_uv_from_raw") < producer.index(
        "g.monitor_sample_seq = next_nonzero_sensor_sequence"
    )
    assert "g.pack_current_valid = false;" in producer


# --- Merged from test_sleep_aware_clock.py ---


def test_continuous_monotonic_selects_platform_sleep_clock(monkeypatch):
    seen: list[int] = []

    def fake_clock_gettime(clk_id: int) -> float:
        seen.append(clk_id)
        return 42.5

    monkeypatch.setattr(sleep_clock.sys, "platform", "darwin")
    monkeypatch.setattr(sleep_clock.time, "CLOCK_MONOTONIC", 99, raising=False)
    monkeypatch.setattr(sleep_clock.time, "clock_gettime", fake_clock_gettime)
    assert sleep_clock.continuous_monotonic() == 42.5
    assert seen == [99]

    seen.clear()
    monkeypatch.setattr(sleep_clock.sys, "platform", "linux")
    monkeypatch.setattr(sleep_clock.time, "CLOCK_BOOTTIME", 77, raising=False)
    assert sleep_clock.continuous_monotonic() == 42.5
    assert seen == [77]


@pytest.mark.parametrize(("fault", "expected", "calls"), [
    (None, (4.0, None), ["awake", "suspend"]),
    ("awake", (None, "invalid_monotonic_clock"), ["awake"]),
    ("suspend", (None, "suspend_clock_unavailable"), ["awake", "suspend"]),
])
def test_implicit_clock_os_failure_does_not_admit_fresh_evidence(
    monkeypatch, fault, expected, calls,
):
    read = []

    def sample(which, value):
        read.append(which)
        if which == fault:
            raise OSError("OS clock temporarily unavailable")
        return value

    monkeypatch.setattr(sleep_clock, "time", SimpleNamespace(
        monotonic=lambda: sample("awake", 12.0),
        CLOCK_BOOTTIME=8,
        clock_gettime=lambda _: sample("suspend", 44.0),
    ))
    assert sleep_clock.validate_elapsed_with_sleep(
        10.0, 40.0, now_monotonic=12.0, now_continuous=44.0, require_continuous=True,
    ) == (4.0, None)
    assert not read
    assert sleep_clock.validate_elapsed_with_sleep(
        10.0, 40.0, require_continuous=True,
    ) == expected
    assert read == calls
    elapsed = sleep_clock.elapsed_with_sleep(10.0, 40.0)
    assert elapsed == (4.0 if fault is None else math.inf)
    assert read == calls * 2


def test_implicit_clock_does_not_hide_unexpected_errors(monkeypatch):
    def fail():
        raise RuntimeError("unexpected clock implementation failure")

    monkeypatch.setattr(sleep_clock, "continuous_monotonic", fail)
    with pytest.raises(RuntimeError, match="unexpected clock implementation failure"):
        sleep_clock.validate_elapsed_with_sleep(10.0, 40.0, now_monotonic=12.0)


@pytest.mark.asyncio
async def test_operator_permit_and_drive_deadline_expire_after_sleep(monkeypatch):
    mono_now = 100.0
    cont_now = 100.0
    monkeypatch.setattr(controller_mod.time, "monotonic", lambda: mono_now)
    monkeypatch.setattr(controller_mod, "continuous_monotonic", lambda: cont_now)
    monkeypatch.setattr(operations_mod, "monotonic", lambda: mono_now)
    monkeypatch.setattr(operations_mod, "continuous_monotonic", lambda: cont_now)

    settings = Settings(
        mode="simulation",
        robots=[RobotConfig(
            id="robot-01", name="Pet",
            token_env="DESK_ROBOT_HEAD_1_TOKEN", motion_enabled=True,
        )],
    )
    robot_id = settings.robots[0].id
    coord = Coordinator(
        settings,
        {r.id: SimulatedHead(r.id) for r in settings.robots},
        SimulationVision(),
    )
    await coord.operator_arm(robot_id)
    coord._require_live_permit(robot_id)

    # Simulate host sleep where time.monotonic() freezes while continuous clock advances 35s.
    cont_now = 135.0
    with pytest.raises(OperationError, match="Operator permit missing or expired"):
        coord._require_live_permit(robot_id)

    head = SimpleNamespace(command=None)

    async def slow_head_command(_cmd):
        nonlocal cont_now
        cont_now += 2.0
        return {"robot_id": robot_id, "reply": "ACK drive 20 20 100"}

    head.command = slow_head_command
    cont_now = 200.0

    # When continuous clock advances past drive budget during dispatch check, reject before send.
    class PreExpiredHead:
        supports_dispatch_check = True

        async def command(self, cmd, *, dispatch_check=None):
            nonlocal cont_now
            cont_now += 5.0
            if dispatch_check is not None:
                dispatch_check()
            return {"robot_id": robot_id, "reply": "ACK " + cmd}

    with pytest.raises(OperationError, match="Drive dispatch expired"):
        await dispatch_job_command(
            PreExpiredHead(), "drive 20 20 100", lambda: None, robot_id=robot_id,
        )
    await coord.close()


def test_elapsed_with_sleep_prefers_larger_elapsed():
    assert sleep_clock.elapsed_with_sleep(
        10.0, 20.0, now_monotonic=10.5, now_continuous=28.0,
    ) == 8.0
    assert sleep_clock.elapsed_with_sleep(
        10.0, 20.0, now_monotonic=15.0, now_continuous=21.0,
    ) == 5.0


# --- Merged from test_sparky_power_reference.py ---

ROOT_2 = Path(__file__).resolve().parents[2]


def test_sparky_readme_preserves_historical_power_boundary():
    readme = (ROOT_2 / "docs/cad/originals/sparky-head/README.md").read_text(encoding="utf-8")
    text = " ".join(readme.split())
    assert "our power-bank architecture" not in text
    assert "The old USB power-bank design is historical" in text
    assert "not the selected protected 1S power system" in text
    assert "not permission to reuse the source battery envelope" in text
    for link in (
        "../../../hardware/2026-11-17-one-pet-protected-power-circuit.md",
        "../../FUSION_MEASUREMENT_SHEET.md",
    ):
        assert f"]({link})" in readme


# --- Merged from test_vendor_battery_inspection_gate.py ---

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/screen_vendor_battery_harness.py"
DEMAND = {"minimum_rated_cell_and_boost_input_a": 1.0,
          "minimum_continuous_cell_input_a": 0.5}
MODEL = "NX-MGL00850-1S2P"
ROLES = {"pin_1": "negative", "pin_2": "ntc", "pin_3": "positive"}


@pytest.fixture
def screen():
    spec = importlib.util.spec_from_file_location("vendor_screen", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("ntc", [None, "optional", "100k", True, "missing"])
def test_missing_or_unqualified_ntc_stays_on_hold(screen, monkeypatch, ntc):
    pack = dict(screen.catalog()[MODEL])
    if ntc == "missing":
        pack.pop("ntc")
    else:
        pack["ntc"] = ntc
    monkeypatch.setitem(screen._PACKS, MODEL, pack)
    result = screen.evaluate(MODEL, DEMAND, tray_mm=(100, 60, 30))
    assert "pack_ntc_10k_not_fitted_in_exact_variant" in result["blocking_reasons"]
    assert result["complete_power_path_safe_to_buy"] is False


@pytest.mark.parametrize("pcm", [False, None, 1, "missing", True])
def test_paper_fit_and_matching_pinout_never_qualify_pack(screen, monkeypatch, pcm):
    pack = {**screen.catalog()[MODEL], "connector": "JST-PH-3",
            "terminal_roles": tuple(ROLES.items()), "connector_continuous_a": 2.0,
            "lead_continuous_a": 2.0}
    if pcm == "missing":
        pack.pop("pcm")
    else:
        pack["pcm"] = pcm
    monkeypatch.setitem(screen._PACKS, MODEL, pack)
    result = screen.evaluate(
        MODEL, DEMAND, tray_mm=(100, 60, 30), expected_connector="JST-PH-3",
        expected_terminal_roles=ROLES,
    )
    assert result["pack_fits_current_tray_on_paper"] is True
    assert result["harness_ampacity_enough_on_paper"] is True
    assert result["connector_matches_selected_harness_on_paper"] is True
    assert result["pack_current_enough_on_paper"] is (pcm is True)
    assert result["physical_harness_wiring_verified"] is False
    assert result["complete_power_path_safe_to_buy"] is False
    assert {"physical_pack_protection_not_verified", "physical_pack_ntc_not_verified",
            "fuel_gauge_not_qualified"} <= set(result["blocking_reasons"])


def test_all_catalog_candidates_hold_even_with_large_tray(screen):
    for model in screen.catalog():
        result = screen.evaluate(model, DEMAND, tray_mm=(120, 80, 40))
        assert result["complete_power_path_safe_to_buy"] is False
        assert result["physical_harness_wiring_verified"] is False
        assert {"physical_pack_protection_not_verified", "physical_pack_ntc_not_verified",
                "fuel_gauge_not_qualified"} <= set(result["blocking_reasons"])
