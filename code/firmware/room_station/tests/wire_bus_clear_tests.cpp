#include "room_wire_deadline.h"

#include <cassert>
#include <cstdint>
#include <iostream>

namespace {
struct Psel {
  uint32_t SCL = 5;
  uint32_t SDA = 4;
};

struct W1cReg {
  uint32_t value = 0;
  operator uint32_t() const { return value; }
  W1cReg& operator=(uint32_t clear_mask) {
    value &= ~clear_mask;
    return *this;
  }
  void latch(uint32_t bits) { value |= bits; }
};

struct FakeRegs {
  uint32_t TASKS_STOP = 0;
  uint32_t ENABLE = 1;
  Psel PSEL;
  uint32_t EVENTS_RXSTARTED = 1;
  uint32_t EVENTS_LASTRX = 1;
  uint32_t EVENTS_TXSTARTED = 1;
  uint32_t EVENTS_LASTTX = 1;
  uint32_t EVENTS_STOPPED = 1;
  uint32_t EVENTS_SUSPENDED = 1;
  uint32_t EVENTS_ERROR = 1;
  W1cReg ERRORSRC;
};

struct FakeOpenDrainBus {
  bool sda_stuck = false;
  bool scl_stuck = false;
  unsigned scl_clamp_on_pulse = 0;
  unsigned release_after = 0;
  unsigned pulses = 0;
  unsigned stops = 0;
  bool sda_low = false;
  bool scl_low = false;
  bool saw_sda_low_before_stop = false;

  void release_sda() {
    if (sda_low && !scl_low) {
      saw_sda_low_before_stop = true;
      ++stops;
    }
    sda_low = false;
  }
  void pull_sda_low() { sda_low = true; }
  void release_scl() { scl_low = false; }
  void pull_scl_low() {
    scl_low = true;
    ++pulses;
  }
  bool read_sda() const {
    if (sda_low || sda_stuck) return false;
    return pulses >= release_after;
  }
  bool read_scl() const {
    if (scl_low || scl_stuck) return false;
    if (scl_clamp_on_pulse != 0U && pulses >= scl_clamp_on_pulse) return false;
    return true;
  }
  void half_cycle_delay() const {}
};
}  // namespace

int main() {
  using desk_robot_room::BusClearResult;
  using desk_robot_room::abort_room_wire;
  using desk_robot_room::clear_room_i2c_bus;

  // Idle bus needs zero clock pulses.
  {
    FakeOpenDrainBus bus;
    assert(clear_room_i2c_bus(bus) == BusClearResult::kIdle);
    assert(bus.pulses == 0 && bus.stops == 0);
  }

  // SDA released on each pulse 1..9 stops early and emits a STOP.
  for (unsigned target = 1; target <= 9; ++target) {
    FakeOpenDrainBus bus;
    bus.release_after = target;
    assert(clear_room_i2c_bus(bus) == BusClearResult::kRecovered);
    assert(bus.pulses == target && bus.stops == 1 && bus.saw_sda_low_before_stop);
    assert(!bus.sda_low && !bus.scl_low);
  }

  // SDA permanently held low stops after exactly 9 pulses.
  {
    FakeOpenDrainBus bus;
    bus.sda_stuck = true;
    assert(clear_room_i2c_bus(bus) == BusClearResult::kSdaStuck);
    assert(bus.pulses == 9 && bus.stops == 0);
  }

  // SCL held low initially aborts immediately with 0 clocks.
  {
    FakeOpenDrainBus bus;
    bus.scl_stuck = true;
    assert(clear_room_i2c_bus(bus) == BusClearResult::kSclHeld);
    assert(bus.pulses == 0 && bus.stops == 0);
  }

  // SCL clamped mid-recovery aborts immediately without spinning.
  {
    FakeOpenDrainBus bus;
    bus.release_after = 9;
    bus.scl_clamp_on_pulse = 4;
    assert(clear_room_i2c_bus(bus) == BusClearResult::kSclHeld);
    assert(bus.pulses == 4 && bus.stops == 0);
  }

  // abort_room_wire disconnects PSEL, clears sticky events, and W1C-clears ERRORSRC.
  {
    FakeRegs regs;
    regs.ERRORSRC.latch(0x7U);
    abort_room_wire(regs);
    assert(regs.TASKS_STOP == 1U && regs.ENABLE == 0U);
    assert(regs.PSEL.SCL == 0xFFFFFFFFUL && regs.PSEL.SDA == 0xFFFFFFFFUL);
    assert(regs.EVENTS_RXSTARTED == 0U && regs.EVENTS_LASTRX == 0U);
    assert(regs.EVENTS_TXSTARTED == 0U && regs.EVENTS_LASTTX == 0U);
    assert(regs.EVENTS_STOPPED == 0U && regs.EVENTS_SUSPENDED == 0U);
    assert(regs.EVENTS_ERROR == 0U);
    assert(regs.ERRORSRC == 0U);
  }

  std::cout << "PASS room I2C open-drain bus clear and W1C abort\n";
  return 0;
}
