"""Compile actual station acquisition and reporting functions for each profile."""

import configparser
import platform
import shutil
import subprocess
from pathlib import Path

import pytest

STATION = Path(__file__).resolve().parents[1] / "firmware/room_station"


@pytest.mark.parametrize("profile,enabled", [
    ("bench", 0), ("full", 0), ("bench_thermal", 1), ("full_thermal", 1),
])
@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_thermal_profile_gates_actual_firmware(tmp_path, profile, enabled, standard):
    config = configparser.ConfigParser(interpolation=None)
    config.read(STATION / "platformio.ini")
    flags = config[f"env:feather_nrf52840_room_{profile}"]["build_flags"].split()
    assert f"-DROOM_AMG_FITTED={enabled}" in flags
    default = config["platformio"]["default_envs"]
    assert default == "xiao_nrf52840_room_bench"
    assert "-DROOM_AMG_FITTED=0" in config[f"env:{default}"]["build_flags"].split()
    firmware = (STATION / "src/main.cpp").read_text()
    assert "#ifndef ROOM_AMG_FITTED\n#define ROOM_AMG_FITTED 0\n#endif" in firmware
    recovery_cls = (
        "class AmgRecovery"
        + firmware.split("class AmgRecovery", 1)[1].split("AmgRecovery amg_recovery;", 1)[0]
    )
    functions = []
    for name in ("revoke_thermal_scan", "thermal_step", "thermal_observation", "recover_sensors"):
        start = firmware.index(f"void {name}(")
        end = firmware.index("\n}", start) + 2
        functions.append(firmware[start:end])
    harness = r"""
#include <cassert>
#include <cstdint>
#include <cstring>
#include <sstream>
#include <string>
#include "sensor_recovery.h"
#include "thermal_consent_gate.h"
#define F(value) value
constexpr uint32_t kReportMs = 1000, kThermalScanMaxMs = 250, kThermalStaleMs = 3000;
constexpr uint32_t kAmgStabilizeMs = 15000;
constexpr unsigned AMG88xx_PIXEL_ARRAY_SIZE = 64;
constexpr uint8_t kAmgAddress = 0x69, SCD41_I2C_ADDR_62 = 0x62;
constexpr uint8_t AMG88xx_PCTL = 0, AMG88xx_RST = 1, AMG88xx_FPSC = 2, AMG88xx_INTC = 3;
constexpr uint8_t AMG88xx_NORMAL_MODE = 0, AMG88xx_INITIAL_RESET = 0x3f;
constexpr uint8_t AMG88xx_FLAG_RESET = 0x30, AMG88xx_FPS_10 = 0;
uint32_t clock_ms = 1000;
uint32_t millis() { return clock_ms; }
struct Bus {
  bool nack = false;
  unsigned writes = 0;
  void beginTransmission(uint8_t) {}
  int write(uint8_t) { return 1; }
  int endTransmission() { ++writes; return nack ? 2 : 0; }
} Wire;
struct Scd {
  void begin(Bus&, uint8_t) {}
  int getAutomaticSelfCalibrationEnabled(uint16_t& enabled) { enabled = 1; return 0; }
  int startPeriodicMeasurement() { return 0; }
} scd;
bool scd_stop_pending, scd_valid, scd_started = true, bme_started = true;
bool scd_asc_known = false, scd_asc_enabled = false;
uint32_t scd_stop_ms, scd_started_ms, last_scd_ms;
struct Completed { void invalidate() {} } bme_completed;
unsigned bme_probes;
bool begin_bme() { ++bme_probes; return true; }
""" + recovery_cls + r"""
AmgRecovery amg_recovery;
desk_robot_room::SensorRecoverySchedule sensor_recovery;
desk_robot_room::ThermalConsentGate thermal_consent;
bool amg_started, amg_stabilized, thermal_scan_active, thermal_ever_requested, thermal_valid;
uint8_t thermal_next_chunk;
uint32_t amg_ready_ms, thermal_requested_ms, thermal_started_ms, thermal_sample_ms;
float thermal[64], thermal_staging[64];
unsigned reads;
namespace desk_robot_room {
bool read_thermal_chunk(Bus&, uint8_t address, uint8_t chunk, float* pixels,
                        unsigned count) {
  assert(address == kAmgAddress && count == 64U - 8U * chunk);
  ++reads;
  for (unsigned i = 0; i < 8; ++i) pixels[i] = 25;
  return true;
}
}
struct Telemetry {
  std::ostringstream output;
  template <typename T> void print(T value) { output << value; }
} telemetry;
void jsbool(bool value) { telemetry.print(value ? "true" : "false"); }
void number(float value, int) { telemetry.print(value); }
""" + "\n".join(functions) + r"""
int main() {
  bme_started = false;
  recover_sensors(clock_ms);
  assert(bme_started && bme_probes == 1);
  // Default-off thermal consent blocks AMG8833 recovery even when fitted.
  recover_sensors(clock_ms);
  assert(!amg_recovery.active() && Wire.writes == 0);
  // A runtime grant cannot override the compile-time hardware profile.
  for (const char ch : std::string("AMG_CONSENT ON\n")) {
    thermal_consent.consume(static_cast<uint8_t>(ch));
  }
  assert(thermal_consent.allowed());
  recover_sensors(clock_ms);
  assert(amg_recovery.active() == bool(ROOM_AMG_FITTED));
  if (ROOM_AMG_FITTED) {
    // Advance real AmgRecovery through all 7 register writes + 250ms settle.
    for (uint32_t wait : {0U, 50U, 2U, 50U, 2U, 0U, 0U}) {
      clock_ms += wait;
      recover_sensors(clock_ms);
    }
    assert(Wire.writes == 7 && !amg_started);
    clock_ms += 249U;
    recover_sensors(clock_ms);
    assert(!amg_started);
    clock_ms += 1U;
    recover_sensors(clock_ms);
    assert(amg_started && !amg_stabilized && amg_ready_ms == clock_ms);
    // Register readiness (250ms) does NOT permit thermal output before 15s stabilization.
    thermal_step(clock_ms);
    assert(reads == 0 && !thermal_valid);
    clock_ms += kAmgStabilizeMs - 1U;
    thermal_step(clock_ms);
    assert(reads == 0 && !thermal_valid);
    // At exact stabilization floor, 8-chunk scan completes and publishes.
    clock_ms += 1U;
    for (unsigned i = 0; i < 8; ++i) thermal_step(clock_ms);
    assert(amg_stabilized && reads == 8U && thermal_valid);
    thermal_observation(clock_ms);
    assert(telemetry.output.str().find("\"pixels_c\":[25") != std::string::npos);
    // Consent withdrawal clears stabilization so regrant requires fresh stabilization.
    for (const char ch : std::string("AMG_CONSENT OFF\n")) {
      thermal_consent.consume(static_cast<uint8_t>(ch));
    }
    revoke_thermal_scan();
    assert(!amg_started && !amg_stabilized && !thermal_valid);
    for (const char ch : std::string("AMG_CONSENT ON\n")) {
      thermal_consent.consume(static_cast<uint8_t>(ch));
    }
    // Check clock rollover across stabilization interval with real AmgRecovery.
    clock_ms = UINT32_MAX - 5000U;
    amg_recovery.begin();
    for (uint32_t wait : {0U, 50U, 2U, 50U, 2U, 0U, 0U, 250U}) {
      clock_ms += wait;
      recover_sensors(clock_ms);
    }
    assert(amg_started && !amg_stabilized);
    clock_ms += kAmgStabilizeMs - 1U;
    thermal_step(clock_ms);
    assert(reads == 8U);
    clock_ms += 1U;
    thermal_step(clock_ms);
    assert(amg_stabilized && reads == 9U);
  } else {
    // Even a responding connected device or stale valid flag must not make
    // the disabled profile touch its thermal bus or publish pixels.
    assert(Wire.writes == 0);
    amg_started = true;
    amg_stabilized = true;
    for (unsigned i = 0; i < 8; ++i) thermal_step(clock_ms);
    assert(reads == 0U && !thermal_valid);
    thermal_valid = true;
    thermal_sample_ms = clock_ms;
    thermal_observation(clock_ms);
    assert(!thermal_valid);
    assert(telemetry.output.str() == "\"amg8833\":{\"valid\":false}");
  }
}
"""
    compiler = shutil.which("c++")
    assert compiler is not None
    source = tmp_path / "thermal_profile.cpp"
    source.write_text(harness)
    binary = tmp_path / "thermal_profile"
    command = [
        compiler, f"-std={standard}", "-Wall", "-Wextra", "-Werror",
        "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined",
        "-fno-omit-frame-pointer", f"-I{STATION / 'src'}",
        f"-DROOM_AMG_FITTED={enabled}", str(source), "-o", str(binary),
    ]
    if platform.system() == "Linux":
        command.append("-no-pie")
    subprocess.run(command, check=True, capture_output=True, text=True, timeout=30)
    subprocess.run([str(binary)], check=True, capture_output=True, text=True, timeout=15)
