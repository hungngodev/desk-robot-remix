"""Execute adapted *pinned source* methods with deterministic fault injection.

Run after locked station dependencies are installed. This is digital protocol
evidence, not a measured Feather bus-stall or disconnected-probe trial.
"""
import argparse
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

from driver_adaptations import adapt_bme, adapt_wire


def method(source, signature):
    start = source.find(signature)
    if start < 0:
        raise RuntimeError(f"Missing verifier method: {signature}")
    after_signature = start + len(signature)
    brace = source.find("{", after_signature)
    if brace < 0 or source[after_signature:brace].strip():
        raise RuntimeError(f"Missing verifier method body: {signature}")
    depth = 1
    for end in range(brace + 1, len(source)):
        depth += (source[end] == "{") - (source[end] == "}")
        if depth == 0:
            return source[start:end + 1] + "\n"
    raise RuntimeError(f"Unclosed verifier method body: {signature}")


def compile_run(source, includes, folder, name):
    path = folder / (name + ".cpp")
    path.write_text(source)
    compiler = shutil.which("c++")
    if compiler is None:
        raise RuntimeError("C++ compiler is required")
    command = [compiler, "-std=c++11", "-Wall", "-Wextra", "-Werror",
               "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined",
               "-fno-omit-frame-pointer", "-I" + str(includes)]
    if platform.system() == "Darwin":
        sdk = Path("/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk/usr/include/c++/v1")
        if sdk.exists():
            command += ["-stdlib=libc++", "-I" + str(sdk)]
    else:
        command += ["-no-pie"]
    executable = folder / name
    subprocess.run(command + [str(path), "-o", str(executable)], check=True, timeout=30)
    subprocess.run([str(executable)], check=True, timeout=15)
    print("PASS adapted pinned source: " + name, flush=True)


WIRE_FAKE = r'''
#include <cassert>
#include <cstdint>
#define ROOM_WIRE_CUSTOM_CLEAR_PINS 1
#include "room_wire_deadline.h"
struct Dma { uint32_t PTR = 0, MAXCNT = 0, AMOUNT = 7; };
struct Psel { uint32_t SCL = 0, SDA = 0; };
struct W1cReg {
  uint32_t value = 0;
  operator uint32_t() const { return value; }
  W1cReg& operator=(uint32_t clear_mask) {
    value &= ~clear_mask;
    return *this;
  }
  void latch(uint32_t bits) { value |= bits; }
};
struct Registers {
  uint32_t ADDRESS = 0, TASKS_RESUME = 0, TASKS_STARTRX = 0, TASKS_STARTTX = 0;
  uint32_t TASKS_STOP = 0, TASKS_SUSPEND = 0, ENABLE = 1;
  W1cReg ERRORSRC;
  Psel PSEL;
  uint32_t EVENTS_RXSTARTED = 0, EVENTS_LASTRX = 0, EVENTS_TXSTARTED = 0;
  uint32_t EVENTS_LASTTX = 0, EVENTS_STOPPED = 0, EVENTS_SUSPENDED = 0, EVENTS_ERROR = 0;
  Dma RXD, TXD;
} regs;
constexpr uint32_t TWIM_ERRORSRC_OVERRUN_Msk = 0x1U;
constexpr uint32_t TWIM_ERRORSRC_ANACK_Msk = 0x2U;
constexpr uint32_t TWIM_ERRORSRC_DNACK_Msk = 0x4U;
struct FakeClearBus {
  bool sda_stuck = false;
  bool scl_stuck = false;
  unsigned release_after = 0;
  unsigned pulses = 0;
  unsigned clear_calls = 0;
  bool sda_low = false;
  bool scl_low = false;
  bool ever_drove_high = false;
  void release_sda() { sda_low = false; }
  void pull_sda_low() { sda_low = true; }
  void release_scl() { scl_low = false; }
  void pull_scl_low() { scl_low = true; ++pulses; }
  bool read_sda() const {
    if (sda_low) return false;
    if (sda_stuck) return false;
    return pulses >= release_after;
  }
  bool read_scl() const { return !scl_low && !scl_stuck; }
  void half_cycle_delay() const {}
} fake_clear_bus;
namespace desk_robot_room {
inline BusClearResult clear_room_wire_pins(uint32_t, uint32_t) {
  ++fake_clear_bus.clear_calls;
  return clear_room_i2c_bus(fake_clear_bus);
}
}
uint32_t clock_us = 0, blocked = 0;
uint32_t inject_error_at = 0, inject_error_bits = 0;
uint32_t micros() {
  clock_us += 100;
  uint32_t* events[] = {&regs.EVENTS_RXSTARTED, &regs.EVENTS_LASTRX,
    &regs.EVENTS_TXSTARTED, &regs.EVENTS_LASTTX, &regs.EVENTS_STOPPED,
    &regs.EVENTS_SUSPENDED};
  for (unsigned i = 0; i < 6; ++i) {
    if (inject_error_at == i + 1) {
      regs.EVENTS_ERROR = 1;
      regs.ERRORSRC.latch(inject_error_bits);
      inject_error_at = 0;
    }
    *events[i] = blocked == i + 1 ? 0 : 1;
  }
  return clock_us;
}
struct Buffer {
  uint8_t _aucBuffer[64] = {};
  unsigned _iHead = 4;
  void clear() { _iHead = 0; }
  unsigned available() const { return _iHead; }
};
class TwoWire {
 public:
  Registers* _p_twim = &regs;
  Buffer rxBuffer, txBuffer;
  uint32_t _uc_pinSDA = 4, _uc_pinSCL = 5;
  uint8_t txAddress = 0x62;
  bool transmissionBegun = true;
  unsigned begins = 0;
  void begin() {
    ++begins;
    regs.ENABLE = 1;
    regs.PSEL.SDA = _uc_pinSDA;
    regs.PSEL.SCL = _uc_pinSCL;
  }
  uint8_t requestFrom(uint8_t address, size_t quantity, bool stopBit);
  uint8_t endTransmission(bool stopBit);
};
'''

WIRE_TEST = r'''
int main() {
  for (const bool rx : {false, true}) {
  for (unsigned fail = 1; fail <= 6; ++fail) {
    if ((rx && (fail == 3 || fail == 4)) ||
        (!rx && (fail == 1 || fail == 2))) continue;
    const bool stop = fail != 6;
    regs = Registers{}; clock_us = 0; blocked = fail;
    inject_error_at = 0; inject_error_bits = 0;
    fake_clear_bus = FakeClearBus{};
    fake_clear_bus.release_after = 3;
    TwoWire wire;
    const auto status = rx ? wire.requestFrom(0x62, 7, stop) : wire.endTransmission(stop);
    assert(status == (rx ? 0 : 4));
    assert(clock_us >= 10000 && clock_us <= 10200);
    assert(wire.begins == 1 && wire.rxBuffer.available() == 0);
    assert(regs.TASKS_STOP == 1 && regs.ENABLE == 1);
    assert(regs.PSEL.SDA == wire._uc_pinSDA && regs.PSEL.SCL == wire._uc_pinSCL);
    assert(regs.ERRORSRC == 0 && fake_clear_bus.clear_calls == 1);
    assert(fake_clear_bus.pulses == 3 && !fake_clear_bus.ever_drove_high);
    // A persistent stall remains bounded on every later attempt. Foreground
    // USB/heartbeat service can run between attempts instead of rebooting.
    unsigned usb_passes = 0;
    for (unsigned attempt = 0; attempt < 100; ++attempt) {
      const uint32_t before = clock_us;
      assert((rx ? wire.requestFrom(0x62, 7, stop) : wire.endTransmission(stop)) == (rx ? 0 : 4));
      assert(clock_us - before <= 10200);
      ++usb_passes;
    }
    assert(usb_passes == 100);
    blocked = 0;
    assert(wire.requestFrom(0x62, 7, true) == 7);
    assert(wire.endTransmission(false) == 0);
  }
  }
  // Held-low SCL aborts bus clear with zero clocks without spinning.
  regs = Registers{}; clock_us = 0; blocked = 1;
  fake_clear_bus = FakeClearBus{}; fake_clear_bus.scl_stuck = true;
  {
    TwoWire wire;
    assert(wire.requestFrom(0x62, 7, true) == 0);
    assert(fake_clear_bus.clear_calls == 1 && fake_clear_bus.pulses == 0);
  }
  // Unsigned deadlines remain bounded across micros() rollover.
  regs = Registers{}; blocked = 1; clock_us = UINT32_MAX - 5000U;
  fake_clear_bus = FakeClearBus{};
  {
    TwoWire wire;
    assert(wire.requestFrom(0x62, 7, true) == 0);
  }
  // #1088: W1C ERRORSRC retirement on requestFrom ANACK with partial RX AMOUNT
  // must prevent poisoning a subsequent TX DNACK classification.
  regs = Registers{}; blocked = 0; clock_us = 0;
  regs.RXD.AMOUNT = 3;
  {
    TwoWire wire;
    wire.txBuffer._iHead = 2;
    regs.EVENTS_ERROR = 1;
    regs.ERRORSRC.latch(TWIM_ERRORSRC_ANACK_Msk);
    assert(wire.requestFrom(0x62, 7, true) == 0);
    assert(wire.rxBuffer.available() == 0);
    assert(regs.ERRORSRC == 0 && regs.EVENTS_ERROR == 0);
    // Subsequent TX DNACK must classify as 3 (not 4 from stale ANACK bit).
    regs.EVENTS_ERROR = 1;
    regs.ERRORSRC.latch(TWIM_ERRORSRC_DNACK_Msk);
    assert(wire.endTransmission(true) == 3);
    assert(regs.ERRORSRC == 0 && regs.EVENTS_ERROR == 0);
    // TX ANACK classifies as 2.
    regs.EVENTS_ERROR = 1;
    regs.ERRORSRC.latch(TWIM_ERRORSRC_ANACK_Msk);
    assert(wire.endTransmission(true) == 2);
    assert(regs.ERRORSRC == 0);
    // Mixed ANACK|DNACK and OVERRUN classify as 4.
    regs.EVENTS_ERROR = 1;
    regs.ERRORSRC.latch(TWIM_ERRORSRC_ANACK_Msk | TWIM_ERRORSRC_DNACK_Msk);
    assert(wire.endTransmission(true) == 4);
    assert(regs.ERRORSRC == 0);
    regs.EVENTS_ERROR = 1;
    regs.ERRORSRC.latch(TWIM_ERRORSRC_OVERRUN_Msk);
    assert(wire.endTransmission(true) == 4);
    assert(regs.ERRORSRC == 0);
    // Clean recovery and repeated-start SUSPEND path.
    regs.RXD.AMOUNT = 7;
    assert(wire.requestFrom(0x62, 7, true) == 7);
    assert(wire.rxBuffer.available() == 7);
    assert(wire.endTransmission(false) == 0);
    // Zero AMOUNT clean read.
    regs.RXD.AMOUNT = 0;
    assert(wire.requestFrom(0x62, 7, true) == 0);
  }
  // Injected error at each task/event phase via micros() stays bounded and clean.
  for (unsigned phase = 1; phase <= 4; ++phase) {
    regs = Registers{}; blocked = 0; clock_us = 0;
    inject_error_at = phase;
    inject_error_bits = (phase <= 2) ? TWIM_ERRORSRC_ANACK_Msk : TWIM_ERRORSRC_DNACK_Msk;
    TwoWire wire;
    wire.txBuffer._iHead = 1;
    if (phase <= 2) {
      regs.RXD.AMOUNT = 3;
      assert(wire.requestFrom(0x62, 7, false) == 0);
      assert(wire.rxBuffer.available() == 0);
    } else {
      assert(wire.endTransmission(false) == 3);
    }
    assert(regs.ERRORSRC == 0 && regs.EVENTS_ERROR == 0);
  }
}
'''

BME_FAKE = r'''
#include <cassert>
#include <cstdint>
constexpr int BME68X_FORCED_MODE = 1, BME68X_OK = 0;
constexpr uint8_t BME68X_NEW_DATA_MSK = 0x80, BME68X_GASM_VALID_MSK = 0x20,
  BME68X_HEAT_STAB_MSK = 0x10;
struct bme68x_data { float temperature, humidity; uint32_t pressure, gas_resistance; uint8_t status; };
struct Sensor {};
uint8_t next_status = 0, next_fields = 1;
int next_result = 0;
int8_t bme68x_get_data(int, bme68x_data* data, uint8_t* fields, Sensor*) {
  *data = {-5.0f, 55.0f, 101000, 12345, next_status};
  *fields = next_fields;
  return static_cast<int8_t>(next_result);
}
void delay(unsigned) { assert(false); }
class Adafruit_BME680 {
 public:
  uint32_t _meas_start = 100, _meas_period = 200;
  float temperature = -999, humidity = -999;
  uint32_t pressure = 0, gas_resistance = 0;
  Sensor gas_sensor;
  uint32_t beginReading() { return _meas_start + _meas_period; }
  int remainingReadingMillis() { return 0; }
  bool endReading();
};
'''

BME_TEST = r'''
int main() {
  for (unsigned status = 0; status < 256; ++status) {
    for (uint8_t fields : {uint8_t(0), uint8_t(1), uint8_t(2)}) {
      next_status = static_cast<uint8_t>(status); next_fields = fields;
      Adafruit_BME680 bme;
      const bool expected = fields == 1 && (status & 0xB0U) == 0xB0U;
      assert(bme.endReading() == expected);
      assert((bme.gas_resistance == 12345) == expected);
      assert((bme.temperature == -5.0f) == expected);
    }
  }
  next_status = 0xB0; next_fields = 1; next_result = -1;
  Adafruit_BME680 failed;
  assert(!failed.endReading() && failed.gas_resistance == 0);
}
'''

SCD_FAKE = r'''
#include <cassert>
#include <cmath>
#include <cstdint>
#include "scd_sample_freshness.h"
#include "sensor_recovery.h"
using std::isfinite;
uint32_t clock_ms = 1000;
uint32_t millis() { return clock_ms; }
bool finite_temperature(float t) { return isfinite(t) && t >= -40 && t <= 125; }
struct Scd {
  uint16_t next_ppm = 1;
  int getDataReadyStatus(bool& ready) { ready = true; return 0; }
  int readMeasurement(uint16_t& ppm, float& t, float& rh) {
    ppm = next_ppm; t = 20; rh = 50; return 0;
  }
} scd;
bool scd_started = true, scd_valid = false;
bool scd_asc_known = false, scd_asc_enabled = false;
uint32_t scd_started_ms = 0, last_scd_ms = 0;
constexpr uint32_t kScdNoSampleMs = 15000;
uint16_t co2_ppm = 0;
float scd_temp = 0, scd_humidity = 0;
desk_robot_room::SensorRecoverySchedule sensor_recovery;
'''

SCD_TEST = r'''
int main() {
  for (uint16_t ppm : {uint16_t(0), uint16_t(1), uint16_t(40000), uint16_t(40001), uint16_t(50000)}) {
    scd_started = true; scd_valid = true; scd_started_ms = 0;
    last_scd_ms = 500; co2_ppm = 1234; scd.next_ppm = ppm;
    scd_step(1000);
    const bool accepted = ppm >= 1 && ppm <= 40000;
    assert(scd_valid == accepted && scd_started == accepted);
    assert(last_scd_ms == (accepted ? 1000U : 500U));
    assert(co2_ppm == (accepted ? ppm : 1234));
  }
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--framework", type=Path, default=Path.home() / ".platformio/packages/framework-arduinoadafruitnrf52")
    parser.add_argument("--environment", default="feather_nrf52840_room_bench")
    args = parser.parse_args()
    station = Path(__file__).resolve().parent
    wire = adapt_wire((args.framework / "libraries/Wire/Wire_nRF52.cpp").read_text())
    bme = adapt_bme((station / ".pio/libdeps" / args.environment /
                     "Adafruit BME680 Library/Adafruit_BME680.cpp").read_text())
    wire_methods = method(wire, "uint8_t TwoWire::requestFrom(uint8_t address, size_t quantity, bool stopBit)")
    wire_methods += method(wire, "uint8_t TwoWire::endTransmission(bool stopBit)")
    for buffer in ("rxBuffer", "txBuffer"):
        wire_methods = wire_methods.replace("(uint32_t)" + buffer + "._aucBuffer",
            "static_cast<uint32_t>(reinterpret_cast<uintptr_t>(" + buffer + "._aucBuffer))")
    common = "#include <initializer_list>\n#include <cstddef>\n"
    with tempfile.TemporaryDirectory(prefix="room-adapted-drivers-") as directory:
        folder = Path(directory)
        compile_run(common + WIRE_FAKE + wire_methods + WIRE_TEST, station / "src", folder, "wire_events")
        compile_run(common + BME_FAKE + method(bme, "bool Adafruit_BME680::endReading(void)") + BME_TEST,
                    station / "src", folder, "bme_status")
        firmware = (station / "src/main.cpp").read_text()
        compile_run(common + SCD_FAKE + method(firmware, "void scd_step(uint32_t now)") + SCD_TEST,
                    station / "src", folder, "scd40_range")


if __name__ == "__main__":
    main()
