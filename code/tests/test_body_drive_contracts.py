"""Consolidated body drive contract tests."""

import configparser
import json
import math
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from desk_robot.command_framing import drive_arguments, drive_duration_ms, expected_ack
from desk_robot.controller import (
    OperationError,
    _require_fresh_auto_dock_fuel,
    _require_safe_fuel_sample,
)
from desk_robot.handling import raw_mpu6050
from desk_robot.sensor_event_contract import is_valid_fuel_measurement
from desk_robot.simulator import SimulatedHead
from desk_robot.spatial_bracket import BracketError, validate_stationary_bracket
from desk_robot.spatial_pose import PoseFence, decode_pose
from desk_robot.transport import HeadError, HttpHead

# --- Merged from test_body_bench_isolation.py ---

CONFIG = Path(__file__).resolve().parents[1] / "firmware/body/platformio.ini"
BODY_FILTER = "-<*> +<main.cpp>"
BENCH_FILTERS = {
    "env:esp32_vl53l0x_bench": "-<*> +<vl53l0x_bench.cpp>",
    "env:esp32_servo_center_bench": "-<*> +<servo_center_bench.cpp>",
}


def load_config():
    config = configparser.ConfigParser(interpolation=None)
    assert config.read(CONFIG, encoding="utf-8")
    return config


def source_filter(config, section, seen=()):
    """Resolve the current single-parent PlatformIO profile convention."""
    assert section not in seen, f"cyclic profile inheritance: {section}"
    profile = config[section]
    if "build_src_filter" in profile:
        return " ".join(profile["build_src_filter"].split())
    parent = profile.get("extends", "env")
    assert parent in config, f"unsupported source filter inheritance: {parent}"
    return source_filter(config, parent, (*seen, section))


def check_isolation(config):
    assert config["platformio"]["default_envs"].strip() == "esp32_full"
    assert set(BENCH_FILTERS) <= set(config.sections())
    assert source_filter(config, "env") == BODY_FILTER
    for section in config.sections():
        if section.startswith("env:"):
            expected = BENCH_FILTERS.get(section, BODY_FILTER)
            assert source_filter(config, section) == expected, section


def test_every_body_profile_has_one_explicit_entry_point():
    check_isolation(load_config())


@pytest.mark.parametrize(
    "section,option,value",
    [
        ("env", "build_src_filter", "+<*> -<vl53l0x_bench.cpp> -<servo_center_bench.cpp>"),
        ("env:esp32_full", "build_src_filter", "+<*>"),
        ("env:esp32_full_interaction_lab", "extends", "env:esp32_vl53l0x_bench"),
        ("env:esp32_dc_full", "build_src_filter", "-<*> +<main.cpp> +<vl53l0x_bench.cpp>"),
        ("env:esp32_vl53l0x_bench", "build_src_filter", "-<*> +<main.cpp>"),
        ("env:esp32_servo_center_bench", "build_src_filter", "-<*> +<vl53l0x_bench.cpp>"),
        ("platformio", "default_envs", "esp32_vl53l0x_bench"),
    ],
)
def test_entry_point_leak_mutations_are_rejected(section, option, value):
    config = load_config()
    config[section][option] = value
    with pytest.raises(AssertionError):
        check_isolation(config)


def test_future_body_profile_cannot_inherit_a_bench_entry_point():
    config = load_config()
    config["env:future_body"] = {"extends": "env:esp32_vl53l0x_bench"}
    with pytest.raises(AssertionError, match="env:future_body"):
        check_isolation(config)


# --- Merged from test_body_host_registration.py ---

@pytest.mark.parametrize(
    "orphan, register_variant",
    [
        (None, True),
        (None, False),
        ("tests/ordinary_tests.cpp", True),
        ("tests/singular_test.cpp", True),
        ("tests/nested/probe.cpp", True),
    ],
)
def test_body_host_registration_rejects_uncompiled_sources(tmp_path, orphan, register_variant):
    cmake = shutil.which("cmake")
    if cmake is None:
        pytest.skip("CMake is required to exercise the host registration guard")
    guard = Path(__file__).resolve().parents[1] / "firmware/body/cmake/VerifyHostTests.cmake"
    (tmp_path / "tests/nested").mkdir(parents=True)
    (tmp_path / "tests/main_tests.cpp").write_text("int main() { return 0; }\n")
    (tmp_path / "tests/nested/helper.cpp").write_text("void helper() {}\n")
    if orphan is not None:
        (tmp_path / orphan).write_text("int main() { return 0; }\n")
    variant_registration = (
        "add_test(NAME probe_variant COMMAND probe_variant)\n"
        "set_property(DIRECTORY APPEND PROPERTY BODY_CTEST_TARGETS probe_variant)\n"
        if register_variant else ""
    )
    (tmp_path / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\n"
        "project(registration_probe LANGUAGES CXX)\n"
        "enable_testing()\n"
        "add_executable(probe tests/main_tests.cpp tests/nested/helper.cpp)\n"
        # The same source can be compiled into multiple executable variants.
        "add_executable(probe_variant tests/main_tests.cpp tests/nested/helper.cpp)\n"
        "get_property(body_targets DIRECTORY PROPERTY BUILDSYSTEM_TARGETS)\n"
        "add_test(NAME probe COMMAND probe)\n"
        "set_property(DIRECTORY APPEND PROPERTY BODY_CTEST_TARGETS probe)\n"
        f'{variant_registration}include("{guard.as_posix()}")\n'
    )
    result = subprocess.run(
        [cmake, "-S", str(tmp_path), "-B", str(tmp_path / "build")],
        capture_output=True, text=True, timeout=30,
    )
    output = result.stdout + result.stderr
    if not register_variant:
        assert result.returncode != 0, output
        assert "Host executable probe_variant has no CTest registration" in output, output
    elif orphan is None:
        assert result.returncode == 0, output
    else:
        assert result.returncode != 0, output
        assert orphan in output and "has no CTest executable" in output, output


# --- Merged from test_body_jaw_force_policy.py ---

ROOT_1 = Path(__file__).resolve().parents[2]


def test_full_profile_joint_limits_use_nvs_and_fail_closed():
    firmware = (ROOT_1 / "code/firmware/body/src/main.cpp").read_text()
    assert "control.require_lift_travel_limits(true);" in firmware
    assert "control.require_grip_feedback(true);" in firmware
    assert '"liftsafety"' in firmware
    assert '"jawsafety"' in firmware
    assert "DESK_ROBOT_LIFT_LIMITS_QUALIFIED" not in firmware
    assert "DESK_ROBOT_JAW_FORCE_LIMITS_QUALIFIED" not in firmware
    assert "control.configure_lift_travel_limits" in firmware
    assert "control.configure_jaw_force_limits" in firmware
    assert "jaw_force_limits_unqualified jaw_locked" in firmware

    controller = (ROOT_1 / "code/firmware/body/lib/BodyControl/BodyControl.cpp").read_text()
    assert "ERR lift travel_unqualified" in controller
    assert "ERR grip local_force_limits_missing" in controller
    assert "ERR grip local_force_limit_or_reversal" in controller
    assert "jaw_force_allows_closing()" in controller


# --- Merged from test_body_pin_compile_guards.py ---

HEADER = Path(__file__).resolve().parents[1] / "firmware/body/include/BodyPins.h"
PROFILES = {
    "esp32dev": ("DESK_ROBOT_STEPPER=0", "DESK_ROBOT_FULL_SENSORS=0"),
    "esp32_stepper": ("DESK_ROBOT_STEPPER=1",),
    "esp32_full": ("DESK_ROBOT_STEPPER=1", "DESK_ROBOT_EXTRA_RANGERS=1"),
    "esp32_dc_full": (
        "DESK_ROBOT_STEPPER=0", "DESK_ROBOT_FULL_SENSORS=1",
        "DESK_ROBOT_ENABLE_DC_WATCHDOG=1",
    ),
}


@pytest.fixture(scope="module")
def compiler():
    executable = shutil.which("g++") or shutil.which("clang++")
    if executable is None:
        pytest.skip("C++ compiler required for actual static_assert verification")
    return executable


def compile_header(compiler, tmp_path, source, profile=None, standard="c++11", extra_flags=()):
    (tmp_path / "BodyPins.h").write_text(source, encoding="utf-8")
    unit = tmp_path / "probe.cpp"
    unit.write_text('#include "BodyPins.h"\nint main() {}\n', encoding="utf-8")
    flags = PROFILES[profile] if profile is not None else ()
    return subprocess.run(
        [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Werror", "-pedantic-errors",
         "-fsyntax-only", *(f"-D{flag}" for flag in flags), *extra_flags, str(unit)],
        capture_output=True, text=True, timeout=30, check=False,
    )


@pytest.mark.parametrize("profile", PROFILES)
def test_valid_pin_profile_compiles(compiler, tmp_path, profile):
    result = compile_header(compiler, tmp_path, HEADER.read_text(encoding="utf-8"), profile)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(("profile", "before", "after", "diagnostic"), [
    ("esp32dev", "{kLiftServo, kGripServo}", "{kLiftServo, kGripServo, 0}", "Servo GPIO"),
    ("esp32_full", "{kLiftServo, kGripServo}", "{kLiftServo, 34}", "Servo GPIO"),
    ("esp32_dc_full", "{4, 5}", "{4, 5, 0}", "Servo GPIO"),
    ("esp32_dc_full", "{kLeftIn1, kLeftIn2, kRightIn1, kRightIn2}",
     "{kLeftIn1, kLeftIn2, kRightIn1, kRightIn2, 0}", "DC GPIO"),
    ("esp32_dc_full", "{0, 1, 2, 3}", "{0, 1, 2, 3, 4}", "DC GPIO"),
    ("esp32_full", "kRightStepperPins[2], kRightStepperPins[3]};",
     "kRightStepperPins[2], kRightStepperPins[3], 0};", "Stepper GPIO"),
    ("esp32_stepper", "{13, 14, 25, 26}", "{13, 14, 25, 26, 0}", "Stepper GPIO"),
])
def test_runtime_array_drift_fails_compilation(compiler, tmp_path, profile, before, after,
                                               diagnostic):
    source = HEADER.read_text(encoding="utf-8")
    assert source.count(before) == 1, "mutation anchor drifted"
    result = compile_header(compiler, tmp_path, source.replace(before, after), profile)
    assert result.returncode != 0, "unsafe array mutation unexpectedly compiled"
    assert diagnostic in result.stderr, result.stderr


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_omitted_stepper_profile_fails_compilation(compiler, tmp_path, standard):
    result = compile_header(
        compiler, tmp_path, HEADER.read_text(encoding="utf-8"), standard=standard,
    )
    assert result.returncode != 0
    assert "DESK_ROBOT_STEPPER must be defined explicitly" in result.stderr


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
@pytest.mark.parametrize("value", ["0", "1", "-1", "2"])
def test_stepper_profile_flag_is_binary(compiler, tmp_path, standard, value):
    result = compile_header(
        compiler, tmp_path, HEADER.read_text(encoding="utf-8"),
        standard=standard, extra_flags=(f"-DDESK_ROBOT_STEPPER={value}",),
    )
    if value in ("0", "1"):
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0
        assert "DESK_ROBOT_STEPPER must be 0 or 1" in result.stderr


# --- Merged from test_body_protocol_negotiation.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", [None, 1, 3, True, 2.0, "2"])
async def test_hardware_status_rejects_unsupported_wire_protocol(monkeypatch, protocol):
    monkeypatch.setattr("desk_robot.transport.secret", lambda _: "fixture-token")
    config = SimpleNamespace(
        id="robot-01", head_url="http://robot.invalid", token_env="HEAD_TOKEN",
    )
    sent = []
    body = {
        "robot_id": "robot-01", "armed": False,
        "ranges": {"present_mask": 31, "valid_mask": 31, "mm": [50] * 4 + [500]},
        "safety": {"required": True, "ready": True, "fault": "none"},
    }
    if protocol is not None:
        body["protocol"] = protocol

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=body)
        command = json.loads(request.content)["command"]
        sent.append(command)
        return httpx.Response(200, json={
            "ok": True, "robot_id": "robot-01", "reply": f"OK {command}",
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        head = HttpHead(config, client, require_body_protocol=True)
        with pytest.raises(HeadError, match="protocol not verified"):
            await head.command("arm")
        with pytest.raises(HeadError, match="Unsupported WROOM status protocol"):
            await head.status()
        with pytest.raises(HeadError, match="require acknowledged HALT"):
            await head.command("arm")
        assert sent == []
        await head.command("halt")
        assert sent == ["halt"]
        with pytest.raises(HeadError, match="protocol not verified"):
            await head.command("arm")
        body["protocol"] = 2
        assert await head.status() == body
        await head.command("arm")
        assert sent == ["halt", "arm"]
        del body["protocol"]
        with pytest.raises(HeadError, match="Unsupported WROOM status protocol"):
            await head.status()
        with pytest.raises(HeadError, match="require acknowledged HALT"):
            await head.command("keepalive")
        await head.command("halt")
        assert sent == ["halt", "arm", "halt"]


@pytest.mark.asyncio
async def test_legacy_diagnostic_adapter_can_read_unversioned_status(monkeypatch):
    monkeypatch.setattr("desk_robot.transport.secret", lambda _: "fixture-token")
    config = SimpleNamespace(
        id="robot-01", head_url="http://robot.invalid", token_env="HEAD_TOKEN",
    )
    body = {"robot_id": "robot-01", "armed": False}
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=body))
    async with httpx.AsyncClient(transport=transport) as client:
        head = HttpHead(config, client)
        assert await head.status() == body


# --- Merged from test_body_rt_allocation_contract.py ---

BODY_1 = Path(__file__).resolve().parents[1] / "firmware" / "body"
RT_FILES = (
    "lib/BodyControl/BodyControl.cpp",
    "lib/BodyControl/BodyControl.h",
    "lib/BodyControl/MotorHeartbeat.h",
    "lib/CliffGuard/CliffGuard.cpp",
    "lib/CliffGuard/CliffGuard.h",
    "lib/TofBus/TofBus.cpp",
    "lib/TofBus/TofBus.h",
    "lib/StepperDrive/StepperDrive.cpp",
    "lib/StepperDrive/StepperDrive.h",
    "src/main.cpp",
)

# Comments can occur between namespace tokens without changing C++ semantics.
TRIVIA = r"(?:\s|/\*[\s\S]*?\*/|//[^\n]*\n)*"

# Match comments and ordinary literals first, so prose and protocol payloads
# cannot create false positives. This is a narrow source guard, not a C++ parser.
TOKENS = re.compile(
    r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\''
    r"|(?P<heap>\b(?:new|String|malloc|calloc|realloc|strdup|strndup|"
    r"pvPortMalloc|heap_caps_\w*alloc|asprintf|vasprintf)\b"
    rf"|\bstd{TRIVIA}::{TRIVIA}(?:pmr{TRIVIA}::{TRIVIA})?"
    r"(?:vector|basic_string|string|deque|list|map|"
    r"unordered_map|make_unique|make_shared)\b)"
)


def explicit_heap_tokens(source: str) -> list[tuple[int, str]]:
    return [
        (source.count("\n", 0, match.start()) + 1, match.group("heap"))
        for match in TOKENS.finditer(source)
        if match.group("heap") is not None
    ]


@pytest.mark.parametrize("relative_path", RT_FILES)
def test_body_rt_source_avoids_explicit_heap(relative_path: str) -> None:
    source = (BODY_1 / relative_path).read_text(encoding="utf-8")
    violations = explicit_heap_tokens(source)
    assert not violations, f"{relative_path}: {violations}"


@pytest.mark.parametrize(
    ("allocation", "token"),
    [
        ("new int", "new"),
        ("String message", "String"),
        ("std :: vector<int> buffer", "std :: vector"),
        ("std/**/::/**/vector<int> buffer", "std/**/::/**/vector"),
        ("std::pmr::vector<int> buffer", "std::pmr::vector"),
        ("malloc(8)", "malloc"),
        ("heap_caps_malloc(8, 0)", "heap_caps_malloc"),
        ("std::make_unique<int>()", "std::make_unique"),
    ],
)
def test_heap_guard_detects_mutations(allocation: str, token: str) -> None:
    source = f'// {allocation}\nconst char* label = "{allocation}";\n{allocation};'
    assert explicit_heap_tokens(source) == [(3, token)]


def test_heap_guard_detects_namespace_split_across_lines() -> None:
    source = "std // namespace\n:: vector<int> buffer;"
    assert explicit_heap_tokens(source) == [(1, "std // namespace\n:: vector")]


# --- Merged from test_dc_duty_ramp.py ---

BODY_2 = Path(__file__).resolve().parents[1] / "firmware/body"


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_dc_duty_ramp(tmp_path, standard):
    compiler = shutil.which("c++")
    if compiler is None:
        pytest.skip("C++ compiler unavailable")
    source = r'''
#include "DcDutyRamp.h"
#include <cstdint>
#include <cstdlib>
#include <limits>
#include <initializer_list>
#define CHECK(x) do { if (!(x)) return __LINE__; } while (false)
int main() {
    for (int sign : {-1, 1}) {
        desk_robot::DcDutyRamp ramp;
        const auto start = std::numeric_limits<std::uint32_t>::max() - 10000U;
        const int request = sign > 0 ? std::numeric_limits<int>::max()
                                     : std::numeric_limits<int>::min();
        CHECK(ramp.update(start, request, true) == 0);
        for (std::uint32_t elapsed = 1000; elapsed <= 600000; elapsed += 1000) {
            const auto now = start + elapsed;
            const int expected = static_cast<int>(elapsed * 80U / 1000000U);
            const int duty = sign * (expected < 40 ? expected : 40);
            CHECK(ramp.update(now, request, true) == duty);
            CHECK(ramp.update(now, request, true) == duty);
        }
        // A smaller same-direction command must also slew, not jump.
        CHECK(ramp.update(start + 601000U, sign * 10, true) == sign * 39);
        for (std::uint32_t elapsed = 602000; elapsed <= 1100000; elapsed += 1000) {
            const int expected = 40 - static_cast<int>(((elapsed - 600000U) * 80U +
                                                       999999U) / 1000000U);
            const int duty = sign * (expected > 10 ? expected : 10);
            CHECK(ramp.update(start + elapsed, sign * 10, true) == duty);
        }
        const auto reverse = start + 1101000U;
        CHECK(ramp.update(reverse, -sign * 40, true) == 0);
        CHECK(ramp.update(reverse + 12499U, -sign * 40, true) == 0);
        CHECK(ramp.update(reverse + 12500U, -sign * 40, true) == -sign);
        CHECK(ramp.update(reverse + 12600U, 0, true) == 0);
        CHECK(ramp.update(reverse + 12700U, request, true) == 0);
        CHECK(ramp.update(reverse + 1000000U, request, true) == sign);
        CHECK(ramp.update(reverse + 1000001U, request, false) == 0);
        CHECK(ramp.update(reverse + 2000000U, request, true) == 0);

        // Reverse before any duty accumulated, including across clock rollover.
        ramp.reset();
        CHECK(ramp.update(start, request, true) == 0);
        const auto early_reverse = start + 20000U;
        CHECK(ramp.update(early_reverse, -sign * 40, true) == 0);
        CHECK(ramp.update(early_reverse, request, true) == 0);
        CHECK(ramp.update(early_reverse + 12499U, request, true) == 0);
        CHECK(ramp.update(early_reverse + 12500U, request, true) == sign);

        // A backward timestamp or ambiguous half-range gap must not add duty.
        CHECK(ramp.update(early_reverse + 12499U, request, true) == 0);
        CHECK(ramp.update(early_reverse + 24999U, request, true) == sign);
        const auto ambiguous = early_reverse + 24999U + 0x80000000U;
        CHECK(ramp.update(ambiguous, request, true) == 0);
        CHECK(ramp.update(ambiguous + 12500U, request, true) == sign);
    }
    return EXIT_SUCCESS;
}
'''
    binary = tmp_path / "dc_duty_ramp"
    subprocess.run(
        [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Wconversion", "-Werror",
         "-I", str(BODY_2 / "lib/BodyControl"), "-x", "c++", "-", "-o", str(binary)],
        input=source, text=True, capture_output=True, check=True, timeout=15,
    )
    result = subprocess.run([str(binary)], capture_output=True, timeout=5, check=False)
    assert result.returncode == 0, result.returncode


# --- Merged from test_drive_shared_parser.py ---

@pytest.mark.parametrize(
    ("command", "arguments"),
    [("drive -40 40", (-40, 40, 250)), ("drive 40 -40 1", (40, -40, 1)),
     ("drive -00 040 025", (0, 40, 25)), ("drive 0 0 250", (0, 0, 250))],
)
async def test_shared_drive_arguments_match_simulator(command, arguments):
    left, right, duration = arguments
    assert drive_arguments(command) == arguments
    assert drive_duration_ms(command) == duration
    head = SimulatedHead("robot-01")
    with patch("desk_robot.simulator.time.monotonic", return_value=1.0):
        await head.command("arm")
        receipt = await head.command(command)
        status = await head.status()
    assert receipt["reply"] == expected_ack(command) == (
        f"OK drive left={left} right={right} ms={duration}"
    )
    assert status["motor"] == {"m0": left, "m1": right}
    assert status["drive_ms"] == duration


@pytest.mark.parametrize(
    "command",
    ["drive -41 0", "drive 0 41", "drive 0 0 0", "drive 0 0 251",
     "drive 0 0 -1", "drive 0  0", "drive 0 nan", "drive +1 0"],
)
async def test_invalid_drive_does_not_refresh_simulator_authority(command):
    with pytest.raises(ValueError):
        drive_arguments(command)
    head = SimulatedHead("robot-01")
    with patch("desk_robot.simulator.time.monotonic", return_value=1.0) as clock:
        await head.command("arm")
        await head.command("drive 20 20 250")
        clock.return_value = 1.199
        before = await head.status()
        with pytest.raises(ValueError):
            await head.command(command)
        assert await head.status() == before
        assert head.commands == ["arm", "drive 20 20 250"]
        clock.return_value = 1.2
        status = await head.status()
        assert not status["armed"]
        assert status["motor"] == {"m0": 0, "m1": 0}


# --- Merged from test_drx1063_yaw_parity.py ---

ROOT_2 = Path(__file__).resolve().parents[1]

PROBE = r'''
#include "ImuYawCapture.h"
#include <iostream>
using namespace desk_robot;
int main() {
  for (unsigned axis = 0; axis < 3; ++axis) {
    for (int sign : {-1, 1}) {
      for (int direction : {-1, 1}) {
        ImuYawCapture cap;
        ImuYawCapture::Calibration c{};
        c.axis = axis;
        c.sign = sign;
        c.bias_raw = 262;
        c.max_rate_raw = 20000;
        c.bias_uncertainty_raw = 1;
        c.scale_error_ppm = 1000;
        c.accel_norm_min_raw = 12000;
        c.accel_norm_max_raw = 20000;
        c.temp_min_raw = -1000;
        c.temp_max_raw = 1000;
        c.max_gap_ms = 200;
        c.max_age_ms = 150;
        c.max_yaw_error_urad = 500000;
        if (!cap.configure(c)) return 1;
        BerryReading r{};
        r.model = BerryModel::Mpu6050;
        r.valid = r.low_g_status_valid = true;
        r.accel[axis] = sign * 16384;
        r.gyro[axis] = c.bias_raw + sign * direction * 11790;
        r.at_ms = 100;
        if (cap.observe(r, 100) != ImuYawCapture::Result::Baseline) return 2;
        r.at_ms = 200;
        if (cap.observe(r, 200) != ImuYawCapture::Result::Delta) return 3;
        std::cout << axis << ' ' << sign << ' ' << direction << ' '
                  << r.gyro[axis] << ' ' << cap.yaw_urad() << '\n';
      }
    }
  }
}
'''


def test_signed_yaw_and_unsigned_handling_rate(tmp_path):
    compiler = shutil.which("c++")
    if compiler is None:
        pytest.skip("C++ host compiler required for firmware parity")
    source = tmp_path / "yaw.cpp"
    binary = tmp_path / "yaw"
    source.write_text(PROBE, encoding="utf-8")
    lib = ROOT_2 / "firmware/body/lib"
    subprocess.run(
        [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
         "-I", str(lib / "BodyControl"), "-I", str(lib / "BerryImu"),
         str(source), "-o", str(binary)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    result = subprocess.run(
        [str(binary)], check=True, capture_output=True, text=True, timeout=10,
    )
    rows = [tuple(map(int, line.split())) for line in result.stdout.splitlines()]
    assert len(rows) == 12
    assert {(a, s, d) for a, s, d, _, _ in rows} == {
        (a, s, d) for a in range(3) for s in (-1, 1) for d in (-1, 1)
    }
    for axis, sign, direction, raw, yaw_urad in rows:
        # +Z body yaw is CCW viewed from above (X forward, Y left).
        # The mounting sign maps sensor axes to that convention exactly once.
        assert yaw_urad == pytest.approx(direction * math.radians(9) * 1e6, abs=1)
        acc, gyro = [0, 0, 0], [0, 0, 0]
        acc[axis], gyro[axis] = sign * 16384, raw
        handling = raw_mpu6050({
            "drive_ms": 0, "motor": {"m0": 0, "m1": 0},
            "imu": {"family": 4, "gyro_id": 104, "valid": True, "age_ms": 0,
                    "boot_id": 1, "sample_ms": 200, "acc": acc, "gyro": gyro},
        })
        assert handling is not None
        gravity, rate = handling
        assert gravity[axis] == sign
        assert rate == pytest.approx(abs(raw) / 131)
        # Match the wire unit/truncation in WheelPoseIntegrator; this test
        # does not claim to execute wheel fusion or real UART serialization.
        pose = decode_pose({
            "robot_id": "robot-01", "v": 2, "body_boot": 1, "origin": 1,
            "seq": 1, "sample_us": 200000, "x_mm": 0, "y_mm": 0,
            "yaw_mrad": math.trunc(yaw_urad / 1000), "quality": "valid",
            "heading_quality": "valid", "xy_quality": "valid",
            "head_boot": 1,
        }, "robot-01", 1.0)
        assert pose.yaw_rad == pytest.approx(direction * 0.157)


# --- Merged from test_drx710_stationary_pose_camera_lag.py ---

@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("none", None),
        ("stale_before", "source freshness"),
        ("stale_middle", "source freshness"),
        ("moving", "changed odometry"),
        ("motion_epoch", "Motion or pickup epoch"),
        ("armed", "Motion or pickup epoch"),
        ("early_jpeg", "possible image time"),
        ("late_jpeg", "possible image time"),
    ],
)
def test_stationary_bracket_rejects_unqualified_pair(fault, reason):
    fence = PoseFence("robot-01")
    packet = {
        "robot_id": "robot-01", "v": 2,
        "heading_quality": "valid", "xy_quality": "valid", "head_boot": 77,
        "body_boot": 8, "origin": 3, "x_mm": 25, "y_mm": -30,
        "yaw_mrad": 1000, "quality": "valid",
    }

    def observe(seq, at, sample_us, **overrides):
        return fence.observe(
            dict(packet, seq=seq, sample_us=sample_us, **overrides),
            at, request_started_at=at - 0.01,
        )

    observe(1, 100.0, 1_000_000)
    before = observe(2, 100.1, 1_020_000 if fault == "stale_before" else 1_100_000)
    observe(3, 100.2, 1_120_000 if fault == "stale_middle" else 1_200_000,
            x_mm=26 if fault == "moving" else 25)
    after = observe(4, 100.3, 1_300_000)
    assert fence.current(100.3) is after
    kwargs = dict(
        fence=fence, before=before, after=after,
        previous_camera=(77, 1, 10_000), camera=(77, 2, 20_000),
        camera_received_at={"early_jpeg": 100.12, "late_jpeg": 100.29}.get(fault, 100.2),
        stream_generation_before=1, stream_generation_after=1,
        motion_epoch_before=4, motion_epoch_after=5 if fault == "motion_epoch" else 4,
        disarmed_before=fault != "armed", disarmed_after=True,
        now=100.3, max_optical_lag_s=0.05, max_body_lag_s=0.05,
    )
    if reason is None:
        assert validate_stationary_bracket(**kwargs).camera_identity == (77, 2, 20_000)
    else:
        with pytest.raises(BracketError, match=reason):
            validate_stationary_bracket(**kwargs)
    assert fence.needs_reanchor


# --- Merged from test_motor_battery_cutoff.py ---

@pytest.mark.parametrize(
    ("cell_mv", "soc_centi", "minimum_mv", "minimum_soc", "allowed"),
    [
        (3299, 5000, 3300, 300, False),
        (3800, 299, 3300, 300, False),
        (3300, 300, 3300, 300, True),
        (3349, 500, 3350, 500, False),
        (3350, 499, 3350, 500, False),
        (3350, 500, 3350, 500, True),
    ],
)
def test_mac_battery_floors(cell_mv, soc_centi, minimum_mv, minimum_soc, allowed):
    power = {"fuel_valid": True, "cell_mv": cell_mv, "soc_centi": soc_centi}
    limits = {
        "min_cell_mv": minimum_mv,
        "min_soc_centi": minimum_soc,
        "context": "test",
        "depleted_message": "depleted",
    }
    if allowed:
        _require_safe_fuel_sample(power, **limits)
    else:
        with pytest.raises(OperationError, match="depleted"):
            _require_safe_fuel_sample(power, **limits)


@pytest.mark.parametrize("field,value", [
    ("cell_mv", -1), ("cell_mv", 0), ("cell_mv", 2499), ("cell_mv", 4501),
    ("cell_mv", 6001), ("cell_mv", True), ("cell_mv", False),
    ("cell_mv", float("nan")), ("cell_mv", float("inf")), ("cell_mv", 3800.0),
    ("cell_mv", "3800"), ("cell_mv", None),
    ("soc_centi", -1), ("soc_centi", 10001), ("soc_centi", True),
    ("soc_centi", float("nan")), ("soc_centi", None),
])
def test_claimed_valid_fuel_rejects_malformed_measurements(field, value):
    power = {"fuel_valid": True, "cell_mv": 3800, "soc_centi": 1800,
             "fuel_seq": 7, "fuel_age_ms": 10}
    power[field] = value
    with pytest.raises(OperationError, match="malformed battery telemetry"):
        _require_safe_fuel_sample(
            power, min_cell_mv=3350, min_soc_centi=500,
            context="test", depleted_message="depleted",
        )
    with pytest.raises(OperationError, match="fresh low battery"):
        _require_fresh_auto_dock_fuel(power, max_soc_centi=2000, elapsed_ms=0)


@pytest.mark.parametrize("cell_mv,soc_centi", [(2500, 0), (4500, 10000), (3800, 1800)])
def test_fuel_measurement_inclusive_bounds(cell_mv, soc_centi):
    assert is_valid_fuel_measurement(cell_mv, soc_centi)



async def test_hardware_battery_preflight_and_running_boundary_cases(settings):
    """Verify Mac battery preflight (<3350 mV or <5% SoC) and active-health cutoffs."""
    from desk_robot.controller import Coordinator, OperationError
    from desk_robot.simulator import SimulationVision
    from test_control import HardwareStatusHead

    settings.mode = "hardware"
    settings.robots[0].motor_backend = "stepper_28byj48"
    head = HardwareStatusHead("robot-01")
    c = Coordinator(settings, {"robot-01": head}, SimulationVision())
    try:
        head.body_status["power"] = {"fuel_valid": True, "cell_mv": 3350, "soc_centi": 499}
        with pytest.raises(OperationError, match=r"<3350 mV or <5% SoC"):
            await c._hardware_preflight("robot-01")
        head.body_status["armed"] = True
        assert await c._assert_armed_health("robot-01")
        head.body_status["power"] = {"fuel_valid": True, "cell_mv": 3350, "soc_centi": 299}
        with pytest.raises(OperationError, match="battery depleted"):
            await c._assert_armed_health("robot-01")
        head.body_status["power"] = {"fuel_valid": "bad", "cell_mv": 3900, "soc_centi": 9000}
        with pytest.raises(OperationError):
            await c._assert_armed_health("robot-01")
    finally:
        await c.close()
