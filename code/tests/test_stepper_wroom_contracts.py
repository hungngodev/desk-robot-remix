"""Consolidated stepper wroom contract tests."""

import configparser
import copy
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from desk_robot.spatial_pose import PoseError, PoseFence

# --- Merged from test_firmware_disabled_blocks.py ---

FIRMWARE = Path(__file__).resolve().parents[1] / "firmware"
SOURCE_DIRS = {"src", "include", "lib", "tests", "overlay", "sense", "modular", "waveshare"}
SOURCE_SUFFIXES = {".c", ".cc", ".cpp", ".h", ".hpp", ".ino"}
DISABLED = re.compile(
    r"^[ \t]*#[ \t]*(?:if|elif)[ \t]+(?:0|\([ \t]*0[ \t]*\))[ \t]*"
    r"(?://.*|/\*.*\*/[ \t]*)?$"
)


@pytest.mark.parametrize(
    ("line", "disabled"),
    [
        ("#if 0", True),
        ("  # if ( 0 ) // old scratch", True),
        ("#elif 0 /* obsolete */", True),
        ("#ifdef DESK_ROBOT_STEPPER", False),
        ("#if !DESK_ROBOT_STEPPER", False),
        ("#if 0 || FEATURE", False),
        ("#if FEATURE == 0", False),
        ("// #if 0", False),
        ('const char* text = "#if 0";', False),
    ],
)
def test_literal_disabled_directive_pattern(line, disabled):
    assert bool(DISABLED.fullmatch(line)) is disabled


def test_firmware_has_no_literal_disabled_branches():
    # Restrict the scan to maintained source trees, not downloaded SDKs or build output.
    paths = sorted(
        path
        for directory in FIRMWARE.glob("*/*")
        if directory.is_dir() and directory.name in SOURCE_DIRS
        for path in directory.rglob("*")
        if path.is_file() and path.suffix in SOURCE_SUFFIXES
    )
    assert paths, "firmware source files are missing"
    disabled = [
        f"{path.relative_to(FIRMWARE)}:{number}"
        for path in paths
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if DISABLED.fullmatch(line)
    ]
    assert not disabled, "Remove literal disabled branches:\n" + "\n".join(disabled)


# --- Merged from test_firmware_toolchain_lock.py ---

_STACKS = {
    "body": ("espressif32", {
        "platformio/framework-arduinoespressif32", "espressif/toolchain-xtensa-esp32",
    }),
    "dock": ("atmelavr", {
        "platformio/framework-arduino-avr", "platformio/toolchain-atmelavr",
    }),
    "room_station": ("nordicnrf52", {
        "platformio/framework-arduinoadafruitnrf52", "platformio/framework-cmsis",
        "platformio/toolchain-gccarmnoneeabi",
    }),
}
_EXACT = re.compile(r"\d+\.\d+\.\d+(?:\+[A-Za-z0-9.-]+)?")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_XIAO_TEMPLATE = "xiao_nrf52840"
_XIAO_PROFILE_PREFIX = "env:xiao_nrf52840_"
_PROFILE_LOCKED_KEYS = {"platform", "framework", "platform_packages", "board"}


def _assert_xiao_template_locked(config, xiao_lock, required):
    assert _XIAO_TEMPLATE in config
    template = config[_XIAO_TEMPLATE]
    assert not {"extends", "framework"} & template.keys(), _XIAO_TEMPLATE
    assert {"platform", "board", "platform_packages"} <= template.keys(), _XIAO_TEMPLATE
    assert isinstance(xiao_lock["board"], str) and xiao_lock["board"]
    assert template["board"] == xiao_lock["board"]

    xiao_platform = xiao_lock["platform"]
    assert xiao_platform["url"].startswith("https://") and "#" not in xiao_platform["url"]
    assert _COMMIT.fullmatch(xiao_platform["commit"])
    assert template["platform"] == f"{xiao_platform['url']}#{xiao_platform['commit']}"

    xiao_core = xiao_lock["core"]
    assert xiao_core["url"].startswith("https://") and "#" not in xiao_core["url"]
    assert _COMMIT.fullmatch(xiao_core["commit"])
    expected_core = f"{xiao_core['url']}#{xiao_core['commit']}"

    xiao_packages = xiao_lock["platform_packages"]
    assert required <= xiao_packages.keys()
    assert sum(spec == expected_core for spec in xiao_packages.values()) == 1
    assert all(
        spec == expected_core or _EXACT.fullmatch(spec)
        for spec in xiao_packages.values()
    )
    actual = [line.strip() for line in template["platform_packages"].splitlines() if line.strip()]
    expected = [f"{name} @ {spec}" for name, spec in xiao_packages.items()]
    assert sorted(actual) == sorted(expected)


def _ancestors(section, direct_parents):
    seen = set()
    stack = list(direct_parents[section])
    while stack:
        parent = stack.pop()
        assert parent != section, f"Inheritance cycle in {section}"
        if parent in seen:
            continue
        seen.add(parent)
        stack.extend(direct_parents.get(parent, ()))
    return seen


def _assert_locked(source, lock, platform, required):
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(source)
    assert not config.defaults()
    assert not config.has_option("platformio", "extra_configs")
    assert _EXACT.fullmatch(lock[platform])
    assert "env" in config
    common = config["env"]
    assert "extends" not in common
    assert {"platform", "framework", "platform_packages"} <= common.keys()
    assert common["platform"] == f"{platform}@{lock[platform]}"
    assert common["framework"] == "arduino"
    packages = lock["platform_packages"]
    assert required <= packages.keys()
    assert all(_EXACT.fullmatch(version) for version in packages.values())
    actual = [line.strip() for line in common["platform_packages"].splitlines() if line.strip()]
    assert sorted(actual) == sorted(f"{name} @ {version}" for name, version in packages.items())

    allowed_templates = set()
    if _XIAO_TEMPLATE in lock:
        _assert_xiao_template_locked(config, lock[_XIAO_TEMPLATE], required)
        allowed_templates.add(_XIAO_TEMPLATE)

    profiles = {section for section in config.sections() if section.startswith("env:")}
    assert profiles
    assert set(config.sections()) <= {"platformio", "env"} | profiles | allowed_templates

    direct_parents = {}
    for section in profiles:
        options = config[section]
        assert not _PROFILE_LOCKED_KEYS & options.keys(), section
        parents = options.get("extends", "").replace(",", " ").split()
        assert set(parents) <= profiles | allowed_templates, section
        direct_parents[section] = parents

    for section in profiles:
        ancestors = _ancestors(section, direct_parents)
        if section.startswith(_XIAO_PROFILE_PREFIX):
            assert _XIAO_TEMPLATE in allowed_templates, section
            assert _XIAO_TEMPLATE in ancestors, section
            assert all(
                parent == _XIAO_TEMPLATE or parent.startswith(_XIAO_PROFILE_PREFIX)
                for parent in direct_parents[section]
            ), section
        else:
            assert _XIAO_TEMPLATE not in ancestors, section

    if _XIAO_TEMPLATE in allowed_templates:
        assert any(section.startswith(_XIAO_PROFILE_PREFIX) for section in profiles)


@pytest.mark.parametrize("stack", _STACKS)
def test_firmware_profiles_inherit_exact_toolchain_lock(stack):
    code = Path(__file__).resolve().parents[1]
    lock = json.loads((code / "toolchain-lock.json").read_text())
    platform, required = _STACKS[stack]
    source = (code / "firmware" / stack / "platformio.ini").read_text()
    _assert_locked(source, lock[stack], platform, required)


def test_room_station_declares_both_xiao_and_all_four_feather_profiles():
    code = Path(__file__).resolve().parents[1]
    source = (code / "firmware/room_station/platformio.ini").read_text()
    lock = json.loads((code / "toolchain-lock.json").read_text())["room_station"]
    platform, required = _STACKS["room_station"]
    _assert_locked(source, lock, platform, required)
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(source)
    profiles = {section for section in config.sections() if section.startswith("env:")}
    assert profiles == {
        "env:feather_nrf52840_room_bench",
        "env:feather_nrf52840_room_full",
        "env:feather_nrf52840_room_bench_thermal",
        "env:feather_nrf52840_room_full_thermal",
        "env:xiao_nrf52840_room_bench",
        "env:xiao_nrf52840_room_full",
    }
    for name in ("env:xiao_nrf52840_room_bench", "env:xiao_nrf52840_room_full"):
        assert config[name]["extends"] == _XIAO_TEMPLATE
    for name in (
        "env:feather_nrf52840_room_bench",
        "env:feather_nrf52840_room_full",
        "env:feather_nrf52840_room_bench_thermal",
        "env:feather_nrf52840_room_full_thermal",
    ):
        assert "extends" not in config[name]


@pytest.mark.parametrize("fault", ["range", "missing", "override", "external", "mismatch"])
def test_toolchain_lock_rejects_drift(fault):
    platform = "espressif32"
    package = "platformio/framework-arduinoespressif32"
    lock = {platform: "6.9.0", "platform_packages": {package: "3.20017.241212+sha.dcc1105b"}}
    version = lock["platform_packages"][package]
    source = (
        f"[platformio]\n[env]\nplatform = {platform}@6.9.0\nframework = arduino\n"
        f"platform_packages =\n  {package} @ {version}\n[env:base]\n[env:lab]\n"
        "extends = env:base\n"
    )
    _assert_locked(source, lock, platform, {package})
    if fault == "range":
        lock["platform_packages"][package] = "~3.20017.0"
        source = source.replace(version, "~3.20017.0")
    elif fault == "missing":
        del lock["platform_packages"][package]
        source = source.replace(f"  {package} @ {version}\n", "")
    elif fault == "override":
        source += f"platform_packages = {package} @ 3.20017.0\n"
    elif fault == "external":
        source = source.replace("[platformio]\n", "[platformio]\nextra_configs = extra.ini\n")
    elif fault == "mismatch":
        source = source.replace(version, "3.20017.0")
    with pytest.raises(AssertionError):
        _assert_locked(source, lock, platform, {package})


@pytest.mark.parametrize(
    "fault",
    [
        "missing_template",
        "xiao_missing_extends",
        "unexpected_parent",
        "unexpected_template_section",
        "extra_section",
        "feather_extends_xiao",
        "feather_extends_xiao_profile",
        "xiao_extends_feather",
        "inheritance_cycle",
        "template_extends",
        "template_framework",
        "wrong_board",
        "changed_platform_sha",
        "non_hex_platform_sha",
        "short_platform_sha",
        "changed_core_sha",
        "non_hex_core_sha",
        "floating_package",
        "missing_required_package",
        "child_override_platform",
        "child_override_framework",
        "child_override_packages",
        "child_override_board",
        "feather_override_board",
        "extra_configs",
    ],
)
def test_xiao_toolchain_lock_rejects_drift(fault):
    code = Path(__file__).resolve().parents[1]
    platform, required = _STACKS["room_station"]
    lock = copy.deepcopy(json.loads((code / "toolchain-lock.json").read_text())["room_station"])
    original_source = (code / "firmware/room_station/platformio.ini").read_text()
    source = original_source
    _assert_locked(source, lock, platform, required)

    xiao = lock[_XIAO_TEMPLATE]
    platform_sha = xiao["platform"]["commit"]
    core_sha = xiao["core"]["commit"]
    toolchain_pkg = "platformio/toolchain-gccarmnoneeabi"
    toolchain_ver = xiao["platform_packages"][toolchain_pkg]

    if fault == "missing_template":
        prefix, rest = source.split("[xiao_nrf52840]\n", 1)
        marker = "[env:xiao_nrf52840_room_bench]\n"
        source = prefix + marker + rest.split(marker, 1)[1]
    elif fault == "xiao_missing_extends":
        source = source.replace("extends = xiao_nrf52840\n", "", 1)
    elif fault == "unexpected_parent":
        source = source.replace("extends = xiao_nrf52840\n", "extends = custom_template\n", 1)
    elif fault == "unexpected_template_section":
        source += "\n[custom_template]\nboard = seeed-xiao-afruitnrf52-nrf52840\n"
        source = source.replace("extends = xiao_nrf52840\n", "extends = custom_template\n", 1)
    elif fault == "extra_section":
        source += "\n[unpinned_helper]\nbuild_flags = -DEXTRA=1\n"
    elif fault == "feather_extends_xiao":
        source = source.replace(
            "[env:feather_nrf52840_room_bench]\n",
            "[env:feather_nrf52840_room_bench]\nextends = xiao_nrf52840\n",
            1,
        )
    elif fault == "feather_extends_xiao_profile":
        source = source.replace(
            "[env:feather_nrf52840_room_bench]\n",
            "[env:feather_nrf52840_room_bench]\nextends = env:xiao_nrf52840_room_bench\n",
            1,
        )
    elif fault == "xiao_extends_feather":
        source = source.replace(
            "extends = xiao_nrf52840\n",
            "extends = xiao_nrf52840, env:feather_nrf52840_room_bench\n",
            1,
        )
    elif fault == "inheritance_cycle":
        source = source.replace(
            "extends = xiao_nrf52840\n",
            "extends = env:xiao_nrf52840_room_full\n",
            1,
        ).replace(
            "extends = xiao_nrf52840\n",
            "extends = env:xiao_nrf52840_room_bench\n",
            1,
        )
    elif fault == "template_extends":
        source = source.replace(
            "[xiao_nrf52840]\n",
            "[xiao_nrf52840]\nextends = env:feather_nrf52840_room_bench\n",
            1,
        )
    elif fault == "template_framework":
        source = source.replace(
            "[xiao_nrf52840]\n",
            "[xiao_nrf52840]\nframework = mbed\n",
            1,
        )
    elif fault == "wrong_board":
        source = source.replace(
            f"board = {xiao['board']}\n",
            "board = adafruit_feather_nrf52840\n",
            1,
        )
    elif fault == "changed_platform_sha":
        source = source.replace(platform_sha, "0" * 40, 1)
    elif fault == "non_hex_platform_sha":
        xiao["platform"]["commit"] = "main"
        source = source.replace(platform_sha, "main", 1)
    elif fault == "short_platform_sha":
        short_sha = platform_sha[:12]
        xiao["platform"]["commit"] = short_sha
        source = source.replace(platform_sha, short_sha, 1)
    elif fault == "changed_core_sha":
        source = source.replace(core_sha, "f" * 40, 1)
    elif fault == "non_hex_core_sha":
        xiao["core"]["commit"] = "main"
        xiao["platform_packages"]["platformio/framework-arduinoadafruitnrf52"] = (
            f"{xiao['core']['url']}#main"
        )
        source = source.replace(core_sha, "main", 1)
    elif fault == "floating_package":
        floating = f"~{toolchain_ver}"
        xiao["platform_packages"][toolchain_pkg] = floating
        marker = "[xiao_nrf52840]\n"
        head, tail = source.split(marker, 1)
        source = head + marker + tail.replace(
            f"  {toolchain_pkg} @ {toolchain_ver}\n",
            f"  {toolchain_pkg} @ {floating}\n",
            1,
        )
    elif fault == "missing_required_package":
        del xiao["platform_packages"][toolchain_pkg]
        marker = "[xiao_nrf52840]\n"
        head, tail = source.split(marker, 1)
        source = head + marker + tail.replace(f"  {toolchain_pkg} @ {toolchain_ver}\n", "", 1)
    elif fault == "child_override_platform":
        source += "platform = nordicnrf52@10.6.0\n"
    elif fault == "child_override_framework":
        source += "framework = arduino\n"
    elif fault == "child_override_packages":
        source += f"platform_packages = {toolchain_pkg} @ {toolchain_ver}\n"
    elif fault == "child_override_board":
        source += f"board = {xiao['board']}\n"
    elif fault == "feather_override_board":
        source = source.replace(
            "[env:feather_nrf52840_room_bench]\n",
            "[env:feather_nrf52840_room_bench]\nboard = adafruit_feather_nrf52840\n",
            1,
        )
    elif fault == "extra_configs":
        source = source.replace("[platformio]\n", "[platformio]\nextra_configs = override.ini\n", 1)

    assert source != original_source
    with pytest.raises(AssertionError):
        _assert_locked(source, lock, platform, required)


# --- Merged from test_stepper_arithmetic_contract.py ---

DRIVE = Path(__file__).resolve().parents[1] / "firmware/body/lib/StepperDrive"


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_stepper_slow_period_cannot_wrap_to_early_step(tmp_path, standard):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        pytest.skip("C++ compiler required")
    # Exercise a slower hypothetical ramp without changing production tuning.
    # A reversal can leave a one-microstep/s residual after a delayed poll.
    header = (DRIVE / "StepperDrive.h").read_text(encoding="utf-8")
    anchor = "kStepperAccelerationHalfStepsPerSecondSquared = 320;"
    assert header.count(anchor) == 1
    (tmp_path / "StepperDrive.h").write_text(
        header.replace(anchor, "kStepperAccelerationHalfStepsPerSecondSquared = 1;"),
        encoding="utf-8",
    )
    source = tmp_path / "StepperDrive.cpp"
    shutil.copyfile(DRIVE / source.name, source)
    probe = tmp_path / "probe.cpp"
    probe.write_text(
        r'''
#include "StepperDrive.h"
#include <cassert>
#include <cstdint>
int main() {
    for (int direction = -1; direction <= 1; direction += 2) {
        desk_robot::StepperDrive drive;
        assert(drive.update(0, direction, true) == 1);
        assert(drive.update(1, direction, true) == 1);
        assert(drive.update(20001, direction, true) == 1);
        // The new rate is one microstep/s, so the rounded period is 10^12 us.
        // A 32-bit cast truncates it to 3567587328 us and permits an early step.
        assert(drive.update(3600000000U, -direction, true) == 1);
        assert(drive.update(3600000000U, 0, true) == 0);
    }
}
''',
        encoding="utf-8",
    )
    binary = tmp_path / "probe"
    # Avoid ASan shadow mapping collisions with PIE on Linux hosts.
    platform_flags = ["-fno-pie", "-no-pie"] if sys.platform == "linux" else []
    subprocess.run(
        [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Wconversion",
         "-Werror", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
         *platform_flags, str(source), str(probe), "-o", str(binary)],
        check=True, timeout=30,
    )
    subprocess.run([str(binary)], check=True, timeout=10)


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
@pytest.mark.parametrize("acceleration", [200000, 214749])
def test_stepper_fast_ramp_saturates_before_narrowing(tmp_path, standard, acceleration):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        pytest.skip("C++ compiler required")
    header = (DRIVE / "StepperDrive.h").read_text(encoding="utf-8")
    anchor = "kStepperAccelerationHalfStepsPerSecondSquared = 320;"
    assert header.count(anchor) == 1
    (tmp_path / "StepperDrive.h").write_text(
        header.replace(anchor, f"kStepperAccelerationHalfStepsPerSecondSquared = {acceleration};"),
        encoding="utf-8",
    )
    source = tmp_path / "StepperDrive.cpp"
    shutil.copyfile(DRIVE / source.name, source)
    probe = tmp_path / "probe.cpp"
    probe.write_text(
        r'''
#include "StepperDrive.h"
#include <cassert>
#include <cstdint>
int main() {
    for (int direction = -1; direction <= 1; direction += 2) {
        desk_robot::StepperDrive drive;
        const std::uint32_t start = UINT32_MAX - 10000U;
        assert(drive.update(start, direction * 40, true) == 1);
        const auto first = drive.update(start + 20000U, direction * 40, true);
        assert(first == (direction > 0 ? 3 : 9));
        assert(drive.rate_milli_steps_per_second() == direction * 160000);
        assert(drive.update(start + 40000U, -direction * 40, true) == first);
        assert(drive.rate_milli_steps_per_second() == 0);
        assert(drive.update(start + 60000U, -direction * 40, true) == 1);
        assert(drive.rate_milli_steps_per_second() == -direction * 160000);
        assert(drive.update(start + 60000U, direction * 40, false) == 0);
    }
}
''',
        encoding="utf-8",
    )
    binary = tmp_path / "probe"
    platform_flags = ["-fno-pie", "-no-pie"] if sys.platform == "linux" else []
    subprocess.run(
        [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Wconversion",
         "-Werror", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
         *platform_flags, str(source), str(probe), "-o", str(binary)],
        check=True, timeout=30,
    )
    subprocess.run([str(binary)], check=True, timeout=10)


# --- Merged from test_stepper_gpio_contract.py ---

BODY_1 = Path(__file__).resolve().parents[1] / "firmware/body"


def test_stepper_gpio_coast_and_invalid_masks(tmp_path):
    compiler = shutil.which("g++")
    if compiler is None:
        pytest.skip("g++ unavailable")
    main = (BODY_1 / "src/main.cpp").read_text(encoding="utf-8")
    signature = "void write_stepper(const int (&pins)[4], std::uint8_t mask) {"
    writer = signature + main.split(signature, 1)[1].split("\n}", 1)[0] + "\n}\n"
    harness = r'''
#include "StepperDrive.h"
#include <array>
#include <cassert>
#include <cstdint>
constexpr int LOW = 0, HIGH = 1;
constexpr int pins[] = {0, 1, 2, 3};
constexpr std::array<unsigned, 8> phases{1, 3, 2, 6, 4, 12, 8, 9};
unsigned levels = 0;
unsigned writes = 0;
bool saw_high = false;
void digitalWrite(int pin, int level) {
    assert(pin >= 0 && pin < 4);
    if (level == HIGH) {
        saw_high = true;
        levels |= 1U << pin;
    } else {
        assert(level == LOW && !saw_high);
        levels &= ~(1U << pin);
    }
    ++writes;
}
WRITER
void check_write(unsigned mask, unsigned expected) {
    writes = 0;
    saw_high = false;
    write_stepper(pins, static_cast<std::uint8_t>(mask));
    assert(levels == expected && writes == 4);
    assert(saw_high == (expected != 0));
}
int main() {
    for (unsigned mask = 0; mask < 256; ++mask) {
        bool valid = false;
        for (auto phase : phases) valid |= mask == phase;
        levels = 15;
        check_write(mask, valid ? mask : 0);
    }
    for (int direction : {-40, 40}) {
        for (auto phase : phases) {
            for (bool disabled : {false, true}) {
                desk_robot::StepperDrive drive;
                std::uint32_t now = UINT32_MAX - 50000U;
                auto mask = drive.update(now, direction, true);
                for (int i = 0; i < 1000 && mask != phase; ++i) {
                    now += 1000;
                    mask = drive.update(now, direction, true);
                }
                assert(mask == phase);
                check_write(mask, phase);
                // No need to wait for the next electrical step deadline.
                check_write(drive.update(now, disabled ? direction : 0, !disabled), 0);
                assert(drive.mask() == 0 && drive.rate_milli_steps_per_second() == 0);
                check_write(drive.update(now + 250000U, direction, false), 0);
                check_write(drive.update(now + 250001U, direction, true), phase);
            }
        }
    }
}
'''.replace("WRITER", writer)
    source = tmp_path / "stepper_gpio.cpp"
    source.write_text(harness, encoding="utf-8")
    binary = tmp_path / "stepper_gpio"
    drive = BODY_1 / "lib/StepperDrive"
    subprocess.run(
        [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined",
         "-fno-sanitize-recover=all", "-I", str(drive), str(source),
         str(drive / "StepperDrive.cpp"), "-o", str(binary)],
        check=True, timeout=30,
    )
    subprocess.run([str(binary)], check=True, timeout=10)


# --- Merged from test_wheel_geometry_authority.py ---

def receipt(seq):
    return {
        "robot_id": "robot-01",
        "v": 2, "heading_quality": "valid", "xy_quality": "valid",
        "body_boot": 9,
        "head_boot": 12,
        "origin": 3,
        "seq": seq,
        "sample_us": 1_000_000 + seq * 100_000,
        "x_mm": 96,
        "y_mm": -25,
        "yaw_mrad": 500,
        "quality": "valid",
    }


@pytest.mark.parametrize(
    "geometry",
    [
        {"wheel_radius_mm": 20},
        {"track_width_mm": 96},
        {"left_nm_per_count": 100_000},
        {"right_nm_per_count": 100_000},
        {"wheelbase_mm": 96},
    ],
)
def test_nominal_geometry_cannot_override_metric_pose(geometry):
    fence = PoseFence("robot-01")
    fence.observe(receipt(1), 100.1)
    prior = fence.observe(receipt(2), 100.2)
    assert fence.current(100.2) is prior
    assert (prior.x_mm, prior.y_mm, prior.yaw_mrad) == (96, -25, 500)
    assert prior.yaw_rad == 0.5

    # Geometry belongs to the body calibration, not the pose wire schema.
    with pytest.raises(PoseError, match="Unexpected pose field"):
        fence.observe({**receipt(3), **geometry}, 100.3)
    assert fence.current(100.3) is None
    assert not fence.owns_continuous_receipt(prior)
    assert fence.needs_reanchor


# --- Merged from test_wroom_pwm_startup.py ---

BODY_2 = Path(__file__).resolve().parents[1] / "firmware/body"


def test_motor_pwm_attachment_requires_all_timers_ready(tmp_path):
    compiler = shutil.which("g++")
    if compiler is None:
        pytest.skip("g++ unavailable")
    main = (BODY_2 / "src/main.cpp").read_text(encoding="utf-8")
    setup = main.split("void setup() {", 1)[1]
    startup = "pwm_ready = true;" + setup.split("pwm_ready = true;", 1)[1].split(
        "  Serial.begin(", 1
    )[0]
    harness = r'''
#include <array>
#include <cassert>
#define DESK_ROBOT_STEPPER 0
namespace body_pins {
constexpr int kMotorChannels[] = {0, 1, 2, 3};
constexpr int kMotorPins[] = {25, 26, 27, 32};
constexpr int kMotorFrequency = 20000, kMotorResolution = 8;
constexpr int kServoChannels[] = {4, 5};
constexpr int kServoFrequency = 50, kServoResolution = 16;
}
bool pwm_ready;
int failed_channel, configured, attached;
std::array<int, 6> duty;
int ledcSetup(int channel, int frequency, int) {
    ++configured;
    return channel == failed_channel ? 0 : frequency;
}
void ledcWrite(int channel, int value) { duty.at(channel) = value; }
void ledcAttachPin(int pin, int channel) {
    assert(failed_channel == -1);
    assert(configured == 6);
    assert(pin == body_pins::kMotorPins[channel]);
    for (int value : duty) assert(value == 0);
    ++attached;
}
void zero_motor_pwm() {
    for (int channel : body_pins::kMotorChannels) ledcWrite(channel, 0);
}
void initialize() {
''' + startup + r'''
}
int main() {
    for (failed_channel = -1; failed_channel < 6; ++failed_channel) {
        configured = attached = 0;
        duty.fill(255);
        initialize();
        assert(pwm_ready == (failed_channel == -1));
        assert(attached == (failed_channel == -1 ? 4 : 0));
        for (int value : duty) assert(value == 0);
    }
}
'''
    binary = tmp_path / "pwm_startup"
    subprocess.run(
        [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-x", "c++", "-",
         "-o", str(binary)],
        input=harness, text=True, check=True, timeout=30,
    )
    subprocess.run([str(binary)], check=True, timeout=10)


# --- Merged from test_wroom_secondary_gpio_contract.py ---

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "emit_wiring_manifest", ROOT / "code/scripts/emit_wiring_manifest.py"
)
assert SPEC is not None and SPEC.loader is not None
manifest = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(manifest)

CONTROL_PINS = (
    ("CAP1188 ALERT (0x71 CH0)", "kCap1188AlertPin"),
    ("MAX30102 INT (0x71 CH0)", "kMax30102IntPin"),
    ("APDS9960 INT (0x71 CH1)", "kApds9960IntPin"),
    ("PN532 IRQ (0x71 CH5)", "kPn532IrqPin"),
    ("PN532 RESET (0x71 CH5)", "kPn532ResetPin"),
    ("MCP23017 INTA (0x71 CH5)", "kMcp23017IntAPin"),
    ("MCP23017 INTB (0x71 CH5)", "kMcp23017IntBPin"),
)


def test_polled_control_pins_are_explicit_in_rendered_harness():
    body = (ROOT / manifest.BODY_PINS).read_text()
    head = (ROOT / manifest.HEAD_PINS).read_text()
    plan = manifest.read_wiring_plan(ROOT / manifest.PLAN)
    rendered = manifest.render(plan, body, head)
    checked_in = (ROOT / "docs/hardware/one-robot-signal-harness.generated.md").read_text()
    for label, _ in CONTROL_PINS:
        prefix = f"| {label} | No WROOM GPIO |"
        assert rendered.count(prefix) == 1
        assert checked_in.count(prefix) == 1


@pytest.mark.parametrize("label,symbol", CONTROL_PINS)
@pytest.mark.parametrize("gpio", [13, 34, 36, 39])
def test_polled_control_pin_cannot_claim_a_gpio(label, symbol, gpio):
    body = (ROOT / manifest.BODY_PINS).read_text()
    plan = manifest.read_wiring_plan(ROOT / manifest.PLAN)
    declaration = f"constexpr int {symbol} = -1;"
    assert body.count(declaration) == 1
    changed = body.replace(declaration, f"constexpr int {symbol} = {gpio};")
    with pytest.raises(ValueError, match="Accessory control pin must remain unallocated"):
        manifest._verify_body_profiles(plan["bus"]["body_gpio"], changed)
