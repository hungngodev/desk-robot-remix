"""Consolidated handling sensor contract tests."""

import argparse
import ast
import asyncio
import json
import re
import runpy
import shlex
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from desk_robot import grasp_feedback as feedback
from desk_robot.calibration import Calibration
from desk_robot.handling import HandlingGate
from desk_robot.operations import OperationError
from desk_robot.side_ranging import SideRangeEvents
from desk_robot.tof_optics import validate_optics
from pydantic import ValidationError

# --- Merged from test_calibration.py ---

@pytest.fixture
def payload_1():
    return {
        "measured": True,
        "image_width": 200,
        "image_height": 200,
        "pixel_points": [[0, 0], [199, 0], [199, 199], [0, 199]],
        "ground_points_mm": [[0, 0], [199, 0], [199, 199], [0, 199]],
        "work_area_mm": [20, 90, 180, 180],
        "grip_ground_mm": [100, 100],
        "lifted_roi_px": [75, 40, 125, 80],
    }


@pytest.mark.parametrize("field", ["turn_sign", "forward_sign"])
@pytest.mark.parametrize("value", [True, "1", "-1", 1.0, -1.0])
def test_motor_polarity_requires_integer(payload_1, field, value):
    with pytest.raises(ValueError, match=field):
        Calibration.model_validate({**payload_1, field: value})


@pytest.mark.parametrize("sign", [-1, 1])
def test_integer_motor_polarity_preserved(payload_1, sign):
    calibration = Calibration.model_validate({**payload_1, "turn_sign": sign, "forward_sign": sign})
    assert calibration.turn_sign == calibration.forward_sign == sign
    assert calibration.ground((100, 100)) == pytest.approx((100, 100))


def test_overflowing_homography_rejected_before_linear_algebra(payload_1):
    payload_1["ground_points_mm"] = [[0, 0], [1e308, 0], [1e308, 1e308], [0, 1e308]]
    with np.errstate(over="raise", invalid="raise"):
        with pytest.raises(ValueError, match="Nonfinite calibration design"):
            Calibration.model_validate(payload_1)


# --- Merged from test_grasp_contact_dwell.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [None, "unsettled", "expired", "bump", "overforce"])
async def test_contact_dwell_requires_settled_target_and_two_fresh_samples(monkeypatch, fault):
    clock = 100.0
    first_contact_at = None
    reads = []
    commands = []
    health_checks = []
    values = iter([100, 100, 240, {"bump": 100, "overforce": 600}.get(fault, 245)])

    async def advance(seconds):
        nonlocal clock
        clock += seconds

    monkeypatch.setattr(feedback.asyncio, "sleep", advance)
    monkeypatch.setattr(feedback, "time", SimpleNamespace(monotonic=lambda: clock))

    class Head:
        async def aux_status(self):
            nonlocal first_contact_at
            reads.append(clock)
            if len(reads) == 3:
                first_contact_at = clock
            return {
                "robot_id": "robot-01",
                "force": {
                    "jaw_valid": True, "calibrated": False, "adc": [0, next(values)],
                    "jaw_seq": len(reads), "jaw_age_ms": 0, "boot_id": 5103,
                },
            }

        async def command(self, command):
            commands.append(command)
            return {"ok": True, "robot_id": "robot-01",
                    "reply": f"OK grip angle={command.split()[1]}"}

    async def health():
        nonlocal clock
        target = int(commands[-1].split()[1]) if commands else 60
        angle = target
        health_checks.append((len(reads), target, clock))
        if len(reads) == 3 and target == 64:
            if fault == "unsettled":
                angle = 63
            elif fault == "expired":
                clock += 0.5
        return {
            "armed": True, "robot_id": "robot-01", "imu": {"boot_id": 5103},
            "servo": {"grip": angle, "grip_target": target, "attached": True,
                      "position_source": "commanded"},
        }

    calibration = SimpleNamespace(
        grip_open=60, grip_closed=64, grip_step_deg=4,
        grip_force_delta_raw=120, grip_force_limit_raw=500, grip_force_sign=1,
    )
    if fault is None:
        receipt = await feedback.guarded_grasp(
            Head(), calibration, robot_id="robot-01", health=health,
        )
        assert receipt["contact_delta_raw"] == 145
        assert receipt["commanded_angle"] == 64
        assert receipt["position_measured"] is False
        assert receipt["physical_acceptance_pass"] is False
        assert commands == ["grip 64"]
    else:
        reason = {
            "unsettled": "commanded closing target not confirmed",
            "expired": "expired before contact dwell",
            "bump": "no confirmed tactile contact",
            "overforce": "force ceiling exceeded",
        }[fault]
        with pytest.raises(OperationError, match=reason):
            await feedback.guarded_grasp(
                Head(), calibration, robot_id="robot-01", health=health,
            )
        assert commands == ["grip 64", "grip 60"]
    assert (3, 64, first_contact_at) in health_checks
    if fault in ("unsettled", "expired"):
        assert len(reads) == 3
    else:
        assert len(reads) == 4
        assert reads[3] - reads[2] >= 0.149999


# --- Merged from test_handling_guide_cli.py ---

ROOT_1 = Path(__file__).resolve().parents[2]
GUIDE = ROOT_1 / "docs/guides/imu-handling.md"


def _parser(script: str) -> argparse.ArgumentParser:
    """Execute only parser declarations, never the physical capture workflow."""
    path = ROOT_1 / "code/scripts" / script
    module = ast.parse(path.read_text(encoding="utf-8"))
    main = next(
        node for node in module.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "main"
    )
    statements = []
    for statement in main.body:
        if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Call):
            call = statement.value
            if isinstance(call.func, ast.Attribute) and call.func.attr == "parse_args":
                break
        statements.append(statement)
    else:
        pytest.fail(f"Missing CLI parse_args in {script}")
    from _cli_common import DEFAULT_API_TOKEN_ENV, DEFAULT_API_URL

    namespace = {
        "argparse": argparse,
        "Path": Path,
        "__doc__": ast.get_docstring(module),
        "DEFAULT_API_URL": DEFAULT_API_URL,
        "DEFAULT_API_TOKEN_ENV": DEFAULT_API_TOKEN_ENV,
    }
    exec(compile(ast.Module(body=statements, type_ignores=[]), str(path), "exec"), namespace)
    parser = namespace["parser"]
    parser.allow_abbrev = False
    return parser


def test_handling_guide_commands_parse_and_share_trial_path():
    guide = GUIDE.read_text(encoding="utf-8")
    parsed = []
    for block in re.findall(r"```bash\n(.*?)\n```", guide, re.DOTALL):
        for command in block.replace("\\\n", " ").splitlines():
            args = shlex.split(command)
            if not args:
                continue
            script_index = args.index("python") + 1
            script = Path(args[script_index]).name
            assert script in {"capture_handling_trials.py", "calibrate_handling.py"}
            options = args[script_index + 1:]
            parsed.append((script, _parser(script).parse_args(options)))
    assert [script for script, _ in parsed] == [
        "capture_handling_trials.py", "calibrate_handling.py", "calibrate_handling.py",
    ]
    capture, paired, independent = (args for _, args in parsed)
    assert capture.url == "http://127.0.0.1:8765"
    assert capture.output == paired.jsonl
    assert independent.jsonl.suffix == ".jsonl"


# --- Merged from test_handling_stage_transitions.py ---

def frame_1(stamp, *, boot=1, motors=0, seq=0, irq=False, acc=(0, 0, 16384)):
    return {
        "motor": {"m0": motors, "m1": 0},
        "drive_ms": 250 if motors else 0,
        "imu": {
            "family": 4, "gyro_id": 0x68, "valid": True, "age_ms": 20,
            "boot_id": boot, "sample_ms": stamp, "acc": list(acc),
            "gyro": [0, 0, 0], "low_g_valid": True, "low_g_irq": irq,
            "low_g_seq": seq,
        },
    }


def observe(gate, sample, now):
    return gate.observe(sample, now, hardware=True)


def calibrate(gate, *, start=1000, now=100.0, seq=0):
    for offset in range(8):
        assert observe(gate, frame_1(start + offset, seq=seq), now + offset * .1) == ()
    assert gate.reference == (0.0, 0.0, 1.0)
    assert gate.gyro_bias_dps == (0.0, 0.0, 0.0)


def test_conflicting_duplicate_revokes_before_backdated_replay_filter():
    gate = HandlingGate()
    calibrate(gate)
    previous_time = gate.last_at
    previous_native = gate.last_native_low_g
    assert observe(gate, frame_1(1007, seq=1, irq=True), 100.1) == ()
    assert gate.reference is None and gate.gyro_bias_dps is None
    assert (gate.last_boot_id, gate.last_sample_ms) == (1, 1007)
    assert gate.last_at == previous_time
    assert gate.last_low_g_seq == 1
    assert gate.last_native_low_g == previous_native
    assert gate.native_low_g_seen is True
    assert gate.startup_samples == []


def test_motor_active_acquisition_consumes_native_counter_without_seeding_pose():
    gate = HandlingGate()
    calibrate(gate)
    # Host time is older, but this is a fresh acquisition with a new IRQ count.
    assert observe(gate, frame_1(1008, motors=20, seq=1), 100.2) == ()
    assert gate.reference is None and gate.gyro_bias_dps is None
    assert (gate.last_boot_id, gate.last_sample_ms, gate.last_low_g_seq) == (1, 1008, 1)
    assert gate.last_native_low_g == (True, True, False, 1)
    # The exact conversion cannot be reused after the motors become stationary.
    assert observe(gate, frame_1(1008, seq=1), 100.8) == ()
    assert gate.startup_samples == []
    calibrate(gate, start=1009, now=100.9, seq=1)


def test_raw_axis_rejection_clears_snapshot_but_not_native_capability_or_identity():
    gate = HandlingGate()
    calibrate(gate)
    assert observe(gate, frame_1(1008, acc=(0, 0, 0)), 100.8) == ()
    assert gate.reference is None and gate.gyro_bias_dps is None
    assert (gate.last_boot_id, gate.last_sample_ms, gate.last_low_g_seq) == (1, 1008, 0)
    assert gate.last_native_low_g is None
    assert gate.native_low_g_seen is True
    legacy = frame_1(1009)
    for key in ("low_g_valid", "low_g_irq", "low_g_seq"):
        del legacy["imu"][key]
    assert observe(gate, legacy, 100.9) == ()
    assert gate.startup_samples == []
    assert gate.last_sample_ms == 1009
    calibrate(gate, start=1010, now=101.0)


# --- Merged from test_jaw_calibration_schema.py ---

EXAMPLE = Path(__file__).resolve().parents[1] / "config/calibration.example.json"


@pytest.mark.parametrize("field,value", [
    ("grip_open", "60"),
    ("grip_closed", 110.0),
    ("grip_force_delta_raw", "275"),
    ("grip_force_limit_raw", 960.0),
    ("grip_force_sign", True),
    ("grip_force_sign", "-1"),
    ("grip_step_deg", True),
    ("grip_step_deg", 4.0),
])
def test_jaw_schema_rejects_coerced_integer_fields(tmp_path, field, value):
    payload = json.loads(EXAMPLE.read_text())
    payload.update(grip_force_delta_raw=275, grip_force_limit_raw=960)
    payload[field] = value
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(payload))
    with pytest.raises(ValidationError, match=field):
        Calibration.model_validate(payload)
    with pytest.raises(ValidationError, match=field):
        Calibration.load(path)


@pytest.mark.parametrize("sign", [-1, 1])
def test_jaw_candidate_raw_counts_round_trip_without_approval(tmp_path, sign):
    payload = json.loads(EXAMPLE.read_text())
    payload.update(grip_force_delta_raw=275, grip_force_limit_raw=960,
                   grip_force_sign=sign, grip_step_deg=3)
    model = Calibration.model_validate(payload)
    path = tmp_path / "candidate.json"
    model.save(path)
    loaded = Calibration.load(path)
    assert loaded == model
    assert loaded.measured is False
    with pytest.raises(ValueError, match="unmeasured"):
        loaded.verify_ready()


# --- Merged from test_logic_level_register.py ---

REGISTER = (Path(__file__).resolve().parents[2] / "docs/hardware/"
            "2026-11-16-five-pet-purchase-register.md")


def test_logic_level_candidate_has_exact_orderable_sku_and_hold():
    text = REGISTER.read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if line.startswith("| `logic_level` |")]
    assert len(rows) == 1
    cells = [cell.strip() for cell in rows[0].strip("|").split("|")]
    assert len(cells) == 11
    assert "SN74AHCT1G125DBVR" in cells[1]
    assert "SOT-23-5 (DBV)" in cells[1]
    assert "296-4708-1-ND" in cells[1]
    assert "digikey.com/" in cells[1]
    assert cells[2:9] == ["1", "5", "0", "0", "0", "5", "1"]
    assert re.search(r"\$\d+\.\d{2}", cells[9])
    assert "bare IC" in cells[9] and "before shipping" in cells[9]
    assert "HOLD" in cells[10] and "NO PURCHASE" in cells[10]
    assert "optional" in cells[10].lower()
    notes = [line for line in text.splitlines() if line.startswith("* **`logic_level`")]
    assert len(notes) == 1
    assert re.search(r"\d{4}-\d{2}-\d{2}", notes[0])
    assert "in stock" in notes[0].lower()
    assert "cached" in notes[0].lower()
    assert "recheck" in notes[0].lower()
    assert "physical HOLD" in notes[0]


# --- Merged from test_manipulation_wiring_contract.py ---

ROOT_2 = Path(__file__).resolve().parents[2]
FW = ROOT_2 / "code/firmware/body"
WIRING = ROOT_2 / "docs/hardware/wiring.md"


def test_servo_pwm_owners_match_operator_harness():
    pins = (FW / "include/BodyPins.h").read_text()
    pulse = (FW / "include/ServoPulse.h").read_text()
    main = (FW / "src/main.cpp").read_text()
    for declaration in (
        "kLiftServo = 18;", "kGripServo = 19;", "kServoChannels[] = {4, 5};",
        "kServoFrequency = 50;", "kServoResolution = 16;",
    ):
        assert declaration in pins
    assert "65535UL / 20000UL" in pulse
    for index, name, state in ((0, "Lift", "lift"), (1, "Grip", "grip")):
        channel = f"body_pins::kServoChannels[{index}]"
        assert f"ledcAttachPin(body_pins::k{name}Servo, {channel});" in main
        assert main.count(f"ledcWrite({channel}, servo_duty(state.{state}));") == 2
    assert "GPIO18 / LEDC4 lift, GPIO19 / LEDC5 jaw; both 50 Hz, 16 bit" in WIRING.read_text()


def test_force_adc_channel_owners_match_operator_harness():
    source = (FW / "lib/AccessorySensors/AccessorySensors.cpp").read_text()
    grasp = (ROOT_2 / "code/laptop/src/desk_robot/grasp_feedback.py").read_text()
    calibration = (ROOT_2 / "code/scripts/calibrate_jaw_fsr.py").read_text()
    assert "verified_mux(0x71, static_cast<std::uint8_t>(1U << lane))" in source
    assert "case 2: force(now_ms); break;" in source
    assert "ads_channel_ == 0 ? 0xC383U : 0xD383U" in source
    assert "read16(0x48, 0x00, value)" in source
    assert "return group[\"adc\"][1], group[\"jaw_seq\"]" in grasp
    assert "AIN1/GND (ADS1115 config 0xD383)" in calibration
    assert "CH2 ADS1115 force 0x48 (AIN0 belly FSR, AIN1 jaw FSR; single-ended to GND)" in (
        WIRING.read_text()
    )


def test_haptic_trigger_does_not_claim_a_servo_pin_or_adc_channel():
    source = (FW / "lib/AccessorySensors/AccessorySensors.cpp").read_text()
    docs = WIRING.read_text()
    assert "Action::TurnOn ? 0x04U : 0x00U" in source
    assert "write8(0x20, 0x15, expected)" in source
    assert "CH5 MCP23017 0x20 (GPIOA mandatory dock, GPB0/GPB1 slow reed/PIR," in docs
    assert "GPB2 lab-only haptic edge, GPB3 DC-only nFAULT)" in docs
    assert "CD74HC123/AO3400" in docs
    assert "DRV2605L is not allocated" in docs


# --- Merged from test_mg90s_servo_pulse.py ---

ROOT_3 = Path(__file__).resolve().parents[2]
BODY = ROOT_3 / "code/firmware/body"


def _compile_and_run(source, include, executable, standard):
    compiler = shutil.which("clang++") or shutil.which("g++")
    if compiler is None:
        pytest.skip("C++ compiler unavailable")
    subprocess.run(
        [
            compiler, f"-std={standard}", "-Wall", "-Wextra", "-Wpedantic", "-Werror",
            "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
            "-fno-omit-frame-pointer", "-I", str(include), str(source), "-o", str(executable),
        ],
        check=True, capture_output=True, text=True, timeout=30,
    )
    subprocess.run([str(executable)], check=True, timeout=10)


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_nominal_servo_pulse_matches_center_and_command_boundaries(tmp_path, standard):
    source = tmp_path / "servo_pulse.cpp"
    source.write_text(
        '''#include "ServoPulse.h"
#include <climits>
using namespace body_pins;
static_assert(servo_duty_for_degrees(60, 1000, 2000) == 4367, "60 degrees");
static_assert(servo_duty_for_degrees(90, 1000, 2000) == 4915, "center");
static_assert(servo_duty_for_degrees(120, 1000, 2000) == 5459, "120 degrees");
static_assert(servo_duty_for_degrees(INT_MAX, INT_MIN, INT_MAX) == 0, "invalid span");
static_assert(servo_duty_for_degrees(INT_MIN, 1, 19999) == 3, "clamped low");
static_assert(servo_duty_for_degrees(INT_MAX, 1, 19999) == 65531, "clamped high");
int main() {
  for (int angle = 61; angle <= 120; ++angle) {
    if (servo_duty_for_degrees(angle, 1000, 2000) <=
        servo_duty_for_degrees(angle - 1, 1000, 2000)) return 1;
  }
  const int endpoints[] = {INT_MIN, -1, 0, 1, 2, 1000, 19999, 20000, INT_MAX};
  const int requests[] = {INT_MIN, -1, 0, 1, 90, 180, 19999, INT_MAX};
  for (int low : endpoints) {
    for (int high : endpoints) {
      const bool valid = low > 0 && low < high && high < 20000;
      for (int request : requests) {
        if (!valid) {
          if (servo_duty_for_degrees(request, low, high) != 0U ||
              servo_duty_for_microseconds(request, low, high) != 0U) return 2;
          continue;
        }
        const long long angle = request < 0 ? 0 : request > 180 ? 180 : request;
        const long long pulse = request < low ? low : request > high ? high : request;
        const auto degree_us = low + angle * (static_cast<long long>(high) - low) / 180;
        if (servo_duty_for_degrees(request, low, high) != degree_us * 65535 / 20000 ||
            servo_duty_for_microseconds(request, low, high) != pulse * 65535 / 20000) return 3;
      }
    }
  }
  return 0;
}
'''
    )
    _compile_and_run(source, BODY / "include", tmp_path / "servo_pulse", standard)


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_haptic_pulse_host_contract(tmp_path, standard):
    _compile_and_run(
        BODY / "tests/haptic_pulse_tests.cpp",
        BODY / "lib/AccessorySensors",
        tmp_path / "haptic_pulse",
        standard,
    )


# --- Merged from test_pickup_clearance.py ---

@pytest.fixture
def payload_2():
    return {
        "measured": True,
        "image_width": 320, "image_height": 240,
        "pixel_points": [[20, 120], [300, 120], [300, 220], [20, 220]],
        "ground_points_mm": [[-100, 50], [100, 50], [100, 150], [-100, 150]],
        "work_area_mm": [-100, 50, 100, 150],
        "grip_ground_mm": [0, 75],
        "lifted_roi_px": [120, 30, 200, 90],
    }


@pytest.mark.parametrize("value", [0, -0.1, True, "0.25", float("nan"), float("inf")])
def test_invalid_pickup_clearance(payload_2, value):
    with pytest.raises(ValidationError, match="pickup_floor_clearance_mm"):
        Calibration.model_validate(dict(payload_2, pickup_floor_clearance_mm=value))


@pytest.mark.parametrize("value,measured,expected", [
    (None, True, False),
    (0.25, False, False),
    (0.25, True, True),
])
def test_measured_pickup_clearance(payload_2, value, measured, expected):
    calibration = Calibration.model_validate(dict(
        payload_2, pickup_floor_clearance_mm=value, measured=measured,
    ))
    assert calibration.has_pickup_floor_clearance() is expected


def test_pickup_clearance_legacy_calibration(payload_2):
    calibration = Calibration.model_validate(payload_2)
    calibration.verify_ready()
    assert not calibration.has_pickup_floor_clearance()


# --- Merged from test_side_range_capture_boundaries.py ---

CAPTURE = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                             "scripts/capture_side_ranges.py"))


def frame_2():
    return {
        "robot_id": "robot-01", "armed": False,
        "motor": {"m0": 0, "m1": 0}, "drive_ms": 0,
        "side_ranges": {
            "mm": [80, 500, 500], "age_ms": [10, 10, 10],
            "sample_ms": [100, 200, 300], "boot_id": 73,
            "valid_mask": 7, "present_mask": 7, "motion_certified": False,
        },
    }


def capture(handler, **overrides):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            options = dict(
                base_url="http://127.0.0.1:8008", robot="robot-01",
                token="operator-private-demo-token", side="left", label="near",
                count=1, interval=.05, firmware_commit="flash-sha", mount_id="mount-a",
                sample_id_start=1,
            )
            options.update(overrides)
            return await CAPTURE["capture_phase"](client, **options)

    return asyncio.run(run())


@pytest.mark.parametrize("overrides", [
    {"count": 0}, {"side": []}, {"label": {}}, {"interval": float("nan")},
    {"previous_ms": -1}, {"previous_ms": True}, {"previous_ms": 2**32},
    {"previous_boot": 0}, {"previous_boot": True}, {"previous_boot": 2**32},
])
def test_invalid_capture_arguments_do_not_poll(overrides):
    def handler(_request):
        pytest.fail("Invalid capture argument triggered a status request")

    with pytest.raises(ValueError, match="Authenticated, labeled"):
        capture(handler, **overrides)


def test_corrupt_status_json_aborts_without_retry():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, content=b'{"side_ranges":')

    with pytest.raises(RuntimeError, match="Malformed WROOM status JSON"):
        capture(handler)
    assert len(calls) == 1


def test_duplicate_selected_conversion_exhausts_exact_retry_budget():
    calls = []

    def handler(request):
        calls.append(request)
        payload = frame_2()
        payload["side_ranges"]["sample_ms"][1] += len(calls)
        return httpx.Response(200, json=payload)

    with pytest.raises(RuntimeError, match="Not enough distinct"):
        capture(handler, count=2, previous_ms=100, previous_boot=73)
    assert len(calls) == 20


# --- Merged from test_side_range_rejected_acquisition.py ---

@pytest.mark.parametrize("rejection", ["age", "transport", "invalid", "range"])
@pytest.mark.parametrize("start", [100, 0xffffff00])
def test_rejected_present_conversion_advances_only_its_acquisition_fence(rejection, start):
    tracker = SideRangeEvents()
    calls = 0

    def observe(distance, offset, *, age=30, valid=7, elapsed=0):
        nonlocal calls
        calls += 1
        stamp = (start + offset) & 0xffffffff
        data = {
            "side_ranges": {
                "mm": [distance, 600, 600],
                "age_ms": [age, 30, 30],
                "sample_ms": [stamp] * 3,
                "boot_id": 901,
                "present_mask": 7,
                "valid_mask": valid,
                "motion_certified": False,
            },
            "imu": {"boot_id": 901},
        }
        return tracker.observe(data, now=10 + calls / 10, near_mm=170,
                               require_hardware_identity=True, request_elapsed_ms=elapsed)

    assert observe(600, 0) == []
    if rejection == "age":
        assert observe(90, 400, age=351) == []
    elif rejection == "transport":
        assert observe(90, 400, elapsed=351) == []
    elif rejection == "invalid":
        assert observe(90, 400, valid=6) == []
    else:
        assert observe(8190, 400) == []
    # Earlier or identical conversions cannot form a new baseline or vote.
    assert observe(600, 100) == []
    assert observe(95, 200) == []
    assert observe(90, 300) == []
    assert observe(85, 400) == []
    # New conversions still recover after a real far baseline.
    assert observe(600, 500) == []
    assert observe(95, 600) == []
    assert observe(90, 700) == [("left", 90)]


# --- Merged from test_side_ranging_boundary.py ---

def _body(distance=600, **identity):
    return {"side_ranges": {
        "mm": [distance, 600, 600],
        "age_ms": [30] * 3,
        "present_mask": 7,
        "valid_mask": 7,
        "motion_certified": False,
        **identity,
    }}


@pytest.mark.parametrize("identity", [
    {"sample_ms": None},
    {"boot_id": None},
    {"sample_ms": None, "boot_id": None},
])
def test_explicit_null_identity_cannot_count_as_legacy_sample(identity):
    tracker = SideRangeEvents()

    def observe(distance, now, **fields):
        return tracker.observe(_body(distance, **fields), now=now, near_mm=170)

    assert observe(600, 1.0) == []
    assert observe(100, 1.1) == []
    assert observe(95, 1.2, **identity) == []
    # Malformed metadata breaks confirmation rather than preserving a near vote.
    assert observe(95, 1.3) == []
    assert observe(95, 1.4) == []
    assert observe(600, 1.5) == []
    assert observe(600, 1.6) == []
    assert observe(100, 1.7) == []
    assert observe(95, 1.8) == [("left", 95)]


def test_trackers_do_not_share_votes_or_boot_history():
    first, second = SideRangeEvents(), SideRangeEvents()
    first.observe(_body(sample_ms=[100] * 3, boot_id=1), now=1.0, near_mm=170)
    first.observe(_body(sample_ms=[200] * 3, boot_id=2), now=1.1, near_mm=170)
    first.observe(_body(100, sample_ms=[300] * 3, boot_id=2), now=1.2, near_mm=170)
    assert first.retired_boot_ids == {1}
    assert first.directions[0].consecutive_near == 1
    assert second.retired_boot_ids == set()
    assert second.active_boot_id is None
    assert not second.directions[0].initialized
    assert second.directions[0].consecutive_near == 0


# --- Merged from test_tof_optics_identity.py ---

def sample():
    return {
        'robot_id': 'robot-01',
        'optics': {
            'ambient_97': [0] * 8, 'signal_97': [32] + [0] * 7, 'age_ms': [0] * 8,
            'present_mask': 1, 'valid_mask': 1,
            'physical_qualified': False, 'motor_authorized': False,
        },
    }


@pytest.mark.parametrize(
    ('reported', 'expected'),
    [(None, None), (True, 1), (1, True), ([], []), ('', ''), (' ', ' ')],
)
def test_noncanonical_robot_identity_rejected(reported, expected):
    data = sample()
    data['robot_id'] = reported
    with pytest.raises(ValueError, match='robot identity mismatch'):
        validate_optics(data, expected)


def test_missing_robot_identity_rejected():
    data = sample()
    del data['robot_id']
    with pytest.raises(ValueError, match='robot identity mismatch'):
        validate_optics(data, None)


def test_optics_receipt_detaches_from_input_and_other_receipts():
    data = sample()
    first = validate_optics(data, 'robot-01')
    data['optics']['signal_97'][0] = 33
    second = validate_optics(data, 'robot-01')
    assert first['optics']['signal_97'][0] == 32
    assert second['optics']['signal_97'][0] == 33
    first['optics']['valid_mask'] = 0
    assert second['optics']['valid_mask'] == 1


def test_imu_guide_synthetic_row_shape_and_replay_policy():
    text = GUIDE.read_text(encoding="utf-8")
    raw_row = re.search(r"```json\n(.*?)\n```", text, re.DOTALL)
    assert raw_row is not None
    row = json.loads(raw_row.group(1))
    assert row["request_elapsed_ms"] > 0
    assert row["body"]["robot_id"] == "robot-01"
    assert row["body"]["imu"]["valid"] is True
    assert "discards isolated duplicate or backward/delayed conversions" in " ".join(text.split())
    assert "synthetic illustrative format only" in " ".join(text.split())
