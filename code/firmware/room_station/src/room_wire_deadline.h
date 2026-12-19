#pragma once
#include <stdint.h>

namespace desk_robot_room {
// One budget for the entire transaction, not a new budget at every event.
// The core invokes this only from the station's foreground sensor loop.
class WireDeadline {
 public:
  explicit WireDeadline(uint32_t started_us) : started_us_(started_us) {}
  template <typename Ready, typename Clock>
  bool wait(Ready ready, Clock clock) const {
    while (!ready()) {
      if (static_cast<uint32_t>(clock() - started_us_) >= 10000U) return false;
    }
    return true;
  }
 private:
  uint32_t started_us_;
};

template <typename Registers>
void abort_room_wire(Registers& regs) {
  // Do not wait for STOPPED on a held-low clock. Disable DMA and disconnect
  // TWIM pin select before returning (the caller's TX/RX storage may cease to
  // exist), and retire all sticky events and W1C ERRORSRC before recovery.
  regs.TASKS_STOP = 1U;
  regs.ENABLE = 0U;
  regs.PSEL.SCL = 0xFFFFFFFFUL;
  regs.PSEL.SDA = 0xFFFFFFFFUL;
  regs.EVENTS_RXSTARTED = regs.EVENTS_LASTRX = 0U;
  regs.EVENTS_TXSTARTED = regs.EVENTS_LASTTX = 0U;
  regs.EVENTS_STOPPED = regs.EVENTS_SUSPENDED = regs.EVENTS_ERROR = 0U;
  const uint32_t error = regs.ERRORSRC;
  regs.ERRORSRC = error;
}

enum class BusClearResult : uint8_t {
  kIdle,
  kRecovered,
  kSclHeld,
  kSdaStuck,
};

// Bounded NXP UM10204 §3.1.16 open-drain bus clear. Never drives SCL or SDA
// high and never spins waiting for a target holding SCL low.
template <typename Bus>
BusClearResult clear_room_i2c_bus(Bus& bus) {
  bus.release_sda();
  bus.release_scl();
  bus.half_cycle_delay();
  if (!bus.read_scl()) return BusClearResult::kSclHeld;
  if (bus.read_sda()) return BusClearResult::kIdle;
  for (unsigned pulse = 0; pulse < 9U; ++pulse) {
    bus.pull_scl_low();
    bus.half_cycle_delay();
    bus.release_scl();
    bus.half_cycle_delay();
    if (!bus.read_scl()) return BusClearResult::kSclHeld;
    if (bus.read_sda()) break;
  }
  if (!bus.read_sda()) return BusClearResult::kSdaStuck;
  // Emit a bounded STOP condition while keeping both lines open-drain.
  bus.pull_sda_low();
  bus.half_cycle_delay();
  bus.release_scl();
  bus.half_cycle_delay();
  if (!bus.read_scl()) {
    bus.release_sda();
    return BusClearResult::kSclHeld;
  }
  bus.release_sda();
  bus.half_cycle_delay();
  return (bus.read_scl() && bus.read_sda())
      ? BusClearResult::kRecovered
      : BusClearResult::kSdaStuck;
}

#if defined(NRF52) || defined(NRF52_SERIES)
inline BusClearResult clear_room_wire_pins(uint32_t sda_pin, uint32_t scl_pin) {
  struct NrfOpenDrainBus {
    uint32_t sda;
    uint32_t scl;
    static void set_line(uint32_t pin, bool drive_low) {
      NRF_GPIO_Type* port = nrf_gpio_pin_port_decode(&pin);
      port->OUTCLR = 1UL << pin;
      port->PIN_CNF[pin] =
          (static_cast<uint32_t>(drive_low ? GPIO_PIN_CNF_DIR_Output
                                           : GPIO_PIN_CNF_DIR_Input)
           << GPIO_PIN_CNF_DIR_Pos) |
          (static_cast<uint32_t>(GPIO_PIN_CNF_INPUT_Connect)
           << GPIO_PIN_CNF_INPUT_Pos) |
          (static_cast<uint32_t>(GPIO_PIN_CNF_PULL_Pullup)
           << GPIO_PIN_CNF_PULL_Pos) |
          (static_cast<uint32_t>(GPIO_PIN_CNF_DRIVE_S0D1)
           << GPIO_PIN_CNF_DRIVE_Pos) |
          (static_cast<uint32_t>(GPIO_PIN_CNF_SENSE_Disabled)
           << GPIO_PIN_CNF_SENSE_Pos);
    }
    static bool read_line(uint32_t pin) {
      NRF_GPIO_Type* port = nrf_gpio_pin_port_decode(&pin);
      return ((port->IN >> pin) & 1UL) != 0U;
    }
    void release_sda() { set_line(sda, false); }
    void pull_sda_low() { set_line(sda, true); }
    void release_scl() { set_line(scl, false); }
    void pull_scl_low() { set_line(scl, true); }
    bool read_sda() const { return read_line(sda); }
    bool read_scl() const { return read_line(scl); }
    void half_cycle_delay() const { delayMicroseconds(5U); }
  };
  NrfOpenDrainBus bus{sda_pin, scl_pin};
  return clear_room_i2c_bus(bus);
}
#elif !defined(ROOM_WIRE_CUSTOM_CLEAR_PINS)
inline BusClearResult clear_room_wire_pins(uint32_t, uint32_t) {
  return BusClearResult::kIdle;
}
#endif
}  // namespace desk_robot_room
