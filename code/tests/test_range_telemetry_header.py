"""Compile and exercise the range telemetry publication boundary."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HEADER = (
    Path(__file__).resolve().parents[1]
    / "firmware/body/lib/TofBus/RangeTelemetry.h"
)


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
@pytest.mark.parametrize(
    "defines",
    [[], ["-DDESK_ROBOT_STEPPER=0", "-DDESK_ROBOT_FULL_SENSORS=0"]],
    ids=["undefined", "explicit-zero"],
)
def test_range_telemetry_header_without_sensors(defines, standard):
    compiler = shutil.which("g++")
    if compiler is None:
        pytest.skip("g++ is required for the header compilation check")
    # No body or Arduino include paths: inactive telemetry must not require
    # dependencies that are unavailable in the actuator-inert profile.
    source = f'#include "{HEADER}"\n#include "{HEADER}"\n'
    result = subprocess.run(
        [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Werror", *defines,
         "-x", "c++", "-fsyntax-only", "-"],
        input=source,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
@pytest.mark.parametrize("profile", ["DESK_ROBOT_STEPPER", "DESK_ROBOT_FULL_SENSORS"])
def test_active_publication_requires_current_conversion(tmp_path, standard, profile):
    compiler = shutil.which("g++")
    if compiler is None:
        pytest.skip("g++ is required for the publication check")
    # Isolate the real inline publisher from Arduino and the larger body cache.
    shutil.copyfile(HEADER, tmp_path / HEADER.name)
    (tmp_path / "BodyControl.h").write_text(r'''
#pragma once
#include <cstdint>
namespace desk_robot {
struct BodyControl {
  unsigned optics = 0, sides = 0, revoked = 0, faults = 0;
  void invalidate_side_ranges() { ++faults; }
  void invalidate_range_optics() { ++faults; }
  void invalidate_range_lane(std::uint8_t lane) { revoked |= 1U << lane; }
  void sample_range_optics(std::uint8_t, std::uint16_t, std::uint16_t,
                           bool, std::uint32_t) { ++optics; }
  void sample_side_range(std::uint8_t, std::uint16_t, bool, std::uint32_t) { ++sides; }
};
}
''')
    (tmp_path / "TofBus.h").write_text(r'''
#pragma once
#include <cstdint>
namespace desk_robot {
struct Diagnostic {
  bool present = true, valid = true;
  std::uint16_t ambient_97 = 65535, signal_97 = 65535, distance_mm = 65535;
  std::uint32_t age_ms = 0;
};
struct TofBus {
  std::uint8_t rejected = 255, optical = 7, extra = 2;
  std::uint32_t at = 0xffffffffU;
  bool present = true, valid = true;
  std::uint8_t rejected_channel() const { return rejected; }
  std::uint8_t new_optical_channel() const { return optical; }
  std::uint8_t new_extra_channel() const { return extra; }
  Diagnostic optical_diagnostic(std::uint8_t, std::uint32_t now) const {
    Diagnostic d;
    d.present = present;
    d.valid = valid;
    d.age_ms = now - at;
    return d;
  }
  Diagnostic extra_diagnostic(std::uint8_t lane, std::uint32_t now) const {
    return optical_diagnostic(lane, now);
  }
};
}
''')
    source = tmp_path / "test.cpp"
    source.write_text(r'''
#include "RangeTelemetry.h"
#include "RangeTelemetry.h"
#include <cassert>
using namespace desk_robot;
int main() {
  TofBus bus;
  BodyControl control;
  publish_range_telemetry(bus, control, bus.at, false);
  assert(control.optics == 1 && control.sides == 1);
  // One millisecond after rollover is NOT the acquisition timestamp.
  publish_range_telemetry(bus, control, 0U, false);
  assert(control.optics == 1 && control.sides == 1 && control.revoked == 128U);
  publish_range_telemetry(bus, control, 0xfffffffeU, false);
  assert(control.optics == 1 && control.sides == 1);
  // A real invalid conversion is still a measurement; absent is not.
  bus.at = 0U;
  bus.valid = false;
  publish_range_telemetry(bus, control, 0U, false);
  assert(control.optics == 2 && control.sides == 2);
  bus.present = false;
  publish_range_telemetry(bus, control, 0U, false);
  assert(control.optics == 2 && control.sides == 2);
  // Fault precedence, sentinel bounds, and explicit lane revocation.
  bus.present = true;
  publish_range_telemetry(bus, control, 0U, true);
  assert(control.faults == 2 && control.optics == 2 && control.sides == 2);
  bus.optical = 8; bus.extra = 3; bus.rejected = 255;
  publish_range_telemetry(bus, control, 0U, false);
  assert(control.optics == 2 && control.sides == 2 && control.revoked == 128U);
  bus.rejected = 0;
  publish_range_telemetry(bus, control, 0U, false);
  assert(control.revoked == 129U);
}
''')
    binary = tmp_path / "test"
    flags = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
    if sys.platform == "linux":
        flags.append("-no-pie")  # avoid ASan shadow collisions with randomized PIE
    result = subprocess.run(
        [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Wconversion", "-Werror",
         *flags, f"-D{profile}=1", str(source), "-o", str(binary)],
        text=True, capture_output=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr
    result = subprocess.run(
        [str(binary)], text=True, capture_output=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr
