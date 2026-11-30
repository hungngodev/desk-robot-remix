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
  // Do not wait for STOPPED on a held-low clock. Disable DMA before
  // returning (the caller's TX/RX storage may cease to exist), and retire
  // all sticky events before the core's bounded begin() re-enables TWIM.
  regs.TASKS_STOP = 1U;
  regs.ENABLE = 0U;
  regs.EVENTS_RXSTARTED = regs.EVENTS_LASTRX = 0U;
  regs.EVENTS_TXSTARTED = regs.EVENTS_LASTTX = 0U;
  regs.EVENTS_STOPPED = regs.EVENTS_SUSPENDED = regs.EVENTS_ERROR = 0U;
  regs.ERRORSRC = regs.ERRORSRC;
}
}  // namespace desk_robot_room
