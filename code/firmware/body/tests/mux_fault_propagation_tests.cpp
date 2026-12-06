#include <cstdint>
#include <iostream>
#include <stdexcept>
#include "Wire.h"
#include "CliffGuard.h"
#include "TofBus.h"
#include "ExpansionTouch.h"
#include "PulsePad.h"

TwoWire Wire; // host fake matching body firmware globals
#define CHECK(expr) do { if (!(expr)) throw std::runtime_error(#expr); } while (false)

namespace {

desk_robot::CliffConfig calibration() {
  desk_robot::CliffConfig c{};
  c.calibrated = true;
  for (auto& floor : c.floor) {
    floor.min_mm = 30;
    floor.max_mm = 80;
  }
  c.front_obstacle_mm = 100;
  c.front_max_mm = 800;
  c.freshness_ms = 200;
  return c;
}

struct Rig {
  desk_robot::TofBus tof;
  desk_robot::CliffGuard guard;
  desk_robot::ExpansionTouch cap;
  desk_robot::PulsePad pulse;
  std::uint32_t now_ms = 100U;

  void init(std::uint32_t start_ms = 100U) {
    Wire = TwoWire{};
    fake_i2c_lines() = FakeI2cLines{};
    fake_arduino_millis() = start_ms;
    now_ms = start_ms;
    CHECK(guard.configure(calibration()));
    CHECK(cap.begin(Wire) && cap.present() && cap.verified());
    CHECK(pulse.begin(Wire) && pulse.mux_present() && pulse.sample().present);
    tof.note_optional_mux_present();
    CHECK(tof.begin(21, 22, -1) && tof.ready());
    tick_tof(6);
    now_ms += 10U;
    fake_arduino_millis() = now_ms;
    CHECK(guard.try_rearm(now_ms));
    CHECK(guard.evaluate(now_ms));
    CHECK(tof.clients_accessible() && !tof.degraded());
    // Clear initial PulsePad FIFO burst cleanly while keeping ToF scans < 200ms fresh.
    tick_tof(7);
    Wire.pulse_fifo_write_pointer = 2U;
    Wire.pulse_fifo_read_pointer = 0U;
    CHECK(pulse.poll(now_ms) && pulse.sample().valid);
    CHECK(!pulse.consume_mux_fault());
    tick_tof(2);
    std::uint8_t zones = 0;
    CHECK(cap.poll(now_ms, zones) && zones == Wire.cap_touch_bits);
    CHECK(!cap.consume_mux_fault());
    tick_tof(2);
    CHECK(guard.evaluate(now_ms));
  }

  void tick_tof(unsigned count) {
    for (unsigned i = 0; i < count; ++i) {
      now_ms += 10U;
      fake_arduino_millis() = now_ms;
      tof.poll(guard, now_ms);
    }
  }

  void refresh_tof() {
    tick_tof(6);
    CHECK(guard.evaluate(now_ms));
  }

  void run_cap_step(bool propagate = true) {
    std::uint8_t zones = 0x5AU;
    now_ms += 90U;
    fake_arduino_millis() = now_ms;
    if (tof.clients_accessible() && cap.present()) {
      cap.poll(now_ms, zones);
      if (propagate && cap.consume_mux_fault()) {
        tof.note_shared_mux_fault(guard);
      }
    }
  }

  void run_pulse_step(bool propagate = true) {
    now_ms += 70U;
    fake_arduino_millis() = now_ms;
    if (tof.clients_accessible()) {
      pulse.poll(now_ms);
      if (propagate && pulse.consume_mux_fault()) {
        pulse.invalidate_bus();
        tof.note_shared_mux_fault(guard);
      }
    }
  }

  void recover_bus() {
    Wire.optional_mux_write_nack = false;
    Wire.optional_mux_read_nack = false;
    Wire.optional_mux_stuck = false;
    Wire.fail_optional_mux_write = false;
    Wire.range_mux_write_nack = false;
    Wire.range_mux_read_nack = false;
    Wire.range_mux_bad_readback = false;
    Wire.range_mux_stuck = false;
    Wire.fail_cap_register_write = false;
    Wire.fail_cap_clear_write = false;
    Wire.fail_pulse_register_write = false;
    Wire.fail_pulse_status_read = false;
    Wire.next_transfer_nack_address = -1;
    Wire.next_read_nack_address = -1;
    Wire.next_short_write_address = -1;
    Wire.extras = 0;
    Wire.ranges = 0;
    for (int i = 0; i < 16 && !tof.clients_accessible(); ++i) {
      now_ms += 12U;
      fake_arduino_millis() = now_ms;
      tof.poll(guard, now_ms);
    }
    CHECK(tof.clients_accessible() && !tof.degraded());
    CHECK(!cap.consume_mux_fault());
    CHECK(!pulse.consume_mux_fault());
    CHECK(guard.try_rearm(now_ms));
    CHECK(guard.evaluate(now_ms));
  }
};

void assert_fault_latched_once_and_propagated(Rig& rig) {
  CHECK(!rig.tof.clients_accessible());
  CHECK(rig.tof.degraded());
  CHECK(rig.guard.fault() == desk_robot::CliffFault::BusFailure);
  CHECK(!rig.guard.evaluate(rig.now_ms));
  CHECK(!rig.guard.try_rearm(rig.now_ms));
  CHECK(!rig.cap.consume_mux_fault());
  CHECK(!rig.pulse.consume_mux_fault());
}

void check_cap_select_mux_fault_propagation() {
  for (int mode = 0; mode < 5; ++mode) {
    Rig rig;
    rig.init();
    const auto before_errors = rig.tof.errors();
    if (mode == 0) Wire.optional_mux_write_nack = true;
    else if (mode == 1) Wire.optional_mux_read_nack = true;
    else if (mode == 2) Wire.fail_optional_mux_write = true;
    else if (mode == 3) Wire.optional_mux_stuck = true;
    else Wire.range_mux_bad_readback = true;

    std::uint8_t zones = 0x5AU;
    rig.now_ms += 90U;
    fake_arduino_millis() = rig.now_ms;
    CHECK(!rig.cap.poll(rig.now_ms, zones));
    CHECK(zones == 0x5AU);
    CHECK(!rig.cap.verified());
    CHECK(rig.cap.consume_mux_fault());
    CHECK(!rig.cap.consume_mux_fault()); // read-and-clear semantics
    rig.tof.note_shared_mux_fault(rig.guard);
    CHECK(rig.tof.errors() == before_errors + 1U);
    assert_fault_latched_once_and_propagated(rig);

    rig.recover_bus();
    // CAP1188 takes 7 recovery steps (250ms cadence) to become verified again.
    for (int step = 0; step < 8 && !rig.cap.verified(); ++step) {
      rig.now_ms += 260U;
      fake_arduino_millis() = rig.now_ms;
      CHECK(!rig.cap.poll(rig.now_ms, zones));
      CHECK(!rig.cap.consume_mux_fault());
    }
    CHECK(rig.cap.verified());
    rig.now_ms += 90U;
    fake_arduino_millis() = rig.now_ms;
    CHECK(rig.cap.poll(rig.now_ms, zones) && zones == Wire.cap_touch_bits);
    CHECK(!rig.cap.consume_mux_fault());
  }
}

void check_cap_close_mux_fault_paths() {
  // 1. Normal poll succeeds downstream read/clear but fails 0x71 close().
  {
    Rig rig;
    rig.init();
    Wire.extras = 1U;
    Wire.optional_mux_stuck = true; // select(1) reads back 1 == 1, close(0) reads back 1 != 0
    std::uint8_t zones = 0x33U;
    rig.now_ms += 90U;
    fake_arduino_millis() = rig.now_ms;
    CHECK(!rig.cap.poll(rig.now_ms, zones));
    CHECK(zones == 0x33U);
    CHECK(!rig.cap.verified());
    CHECK(rig.cap.consume_mux_fault());
    rig.tof.note_shared_mux_fault(rig.guard);
    assert_fault_latched_once_and_propagated(rig);
  }
  // 2. Normal poll with downstream fail + close() failure still propagates mux fault.
  {
    Rig rig;
    rig.init();
    Wire.extras = 1U;
    Wire.optional_mux_stuck = true;
    Wire.fail_cap_register_write = true;
    std::uint8_t zones = 0x33U;
    rig.now_ms += 90U;
    fake_arduino_millis() = rig.now_ms;
    CHECK(!rig.cap.poll(rig.now_ms, zones));
    CHECK(rig.cap.consume_mux_fault());
    rig.tof.note_shared_mux_fault(rig.guard);
    assert_fault_latched_once_and_propagated(rig);
  }
  // 3. Recovery step fails close() -> must propagate mux fault and reset recovery progress.
  {
    Rig rig;
    rig.init();
    rig.cap.invalidate_bus();
    CHECK(!rig.cap.verified());
    Wire.extras = 1U;
    Wire.optional_mux_stuck = true;
    std::uint8_t zones = 0x33U;
    rig.now_ms += 260U;
    fake_arduino_millis() = rig.now_ms;
    CHECK(!rig.cap.poll(rig.now_ms, zones));
    CHECK(!rig.cap.verified());
    CHECK(rig.cap.consume_mux_fault());
    rig.tof.note_shared_mux_fault(rig.guard);
    assert_fault_latched_once_and_propagated(rig);
  }
}

void check_pulse_select_and_all_close_mux_fault_paths() {
  // 1. select() failure on 0x71 NACK/stuck.
  {
    Rig rig;
    rig.init();
    Wire.optional_mux_write_nack = true;
    rig.run_pulse_step();
    CHECK(!rig.pulse.sample().valid);
    assert_fault_latched_once_and_propagated(rig);
    rig.recover_bus();
    // PulsePad recovers step-by-step after invalidate_bus(), then flushes once, then reads.
    for (int step = 0; step < 12 && !rig.pulse.sample().valid; ++step) {
      Wire.pulse_fifo_write_pointer = 2U;
      Wire.pulse_fifo_read_pointer = 0U;
      rig.now_ms += 70U;
      fake_arduino_millis() = rig.now_ms;
      rig.pulse.poll(rig.now_ms);
      CHECK(!rig.pulse.consume_mux_fault());
    }
    CHECK(rig.pulse.sample().valid);
  }
  // 2. recover_configuration() fails close().
  {
    Rig rig;
    rig.init();
    rig.pulse.invalidate_bus();
    Wire.extras = 1U;
    Wire.optional_mux_stuck = true;
    rig.run_pulse_step();
    assert_fault_latched_once_and_propagated(rig);
  }
  // 3. Pointer read fails + close() fails.
  {
    Rig rig;
    rig.init();
    Wire.extras = 1U;
    Wire.optional_mux_stuck = true;
    Wire.next_read_nack_address = 0x57;
    rig.run_pulse_step();
    CHECK(!rig.pulse.sample().valid);
    assert_fault_latched_once_and_propagated(rig);
  }
  // 4. Status read fails + close() fails.
  {
    Rig rig;
    rig.init();
    Wire.extras = 1U;
    Wire.optional_mux_stuck = true;
    Wire.fail_pulse_status_read = true;
    rig.run_pulse_step();
    CHECK(!rig.pulse.sample().valid);
    assert_fault_latched_once_and_propagated(rig);
  }
  // 5. Unexpected mode register (0x09) during unsynced recheck + close() fails.
  {
    Rig rig;
    rig.init();
    // First create FIFO unsynced quarantine via missed window (> 250ms), leaving valid=false,
    // without touching 0x71 yet; wait — set pulse_config[0x09] = 0 so next poll enters mode mismatch.
    // Force fifo_unsynced_ via a benign pointer failure with healthy mux:
    Wire.next_read_nack_address = 0x57;
    rig.now_ms += 70U;
    fake_arduino_millis() = rig.now_ms;
    CHECK(!rig.pulse.poll(rig.now_ms));
    CHECK(!rig.pulse.consume_mux_fault());
    // Now fifo_unsynced_ is true; trigger mode mismatch + close() failure.
    Wire.pulse_config[0x09] = 0x00U;
    Wire.extras = 1U;
    Wire.optional_mux_stuck = true;
    rig.run_pulse_step();
    assert_fault_latched_once_and_propagated(rig);
  }
  // 6. FIFO backlog flush + close() fails -> keeps quarantine and notifies ToF.
  {
    Rig rig;
    rig.init();
    Wire.pulse_fifo_write_pointer = 7U;
    Wire.pulse_fifo_read_pointer = 0U; // available == 7 > 4
    Wire.extras = 1U;
    Wire.optional_mux_stuck = true;
    rig.run_pulse_step();
    CHECK(!rig.pulse.sample().valid);
    assert_fault_latched_once_and_propagated(rig);
  }
  // 7. Normal FIFO burst read + close() fails -> quarantine and notifies ToF.
  {
    Rig rig;
    rig.init();
    Wire.pulse_fifo_write_pointer = 2U;
    Wire.pulse_fifo_read_pointer = 0U;
    Wire.extras = 1U;
    Wire.optional_mux_stuck = true;
    rig.run_pulse_step();
    CHECK(!rig.pulse.sample().valid);
    assert_fault_latched_once_and_propagated(rig);
  }
}

void check_downstream_fault_and_rollover() {
  // Healthy 0x71 mux with downstream CAP1188/MAX30102 failure must NOT blame the shared mux.
  Rig rig;
  rig.init(0xffffff40U);
  Wire.fail_cap_register_write = true;
  rig.refresh_tof();
  rig.run_cap_step();
  CHECK(!rig.cap.verified());
  CHECK(rig.tof.clients_accessible() && !rig.tof.degraded());
  CHECK(rig.guard.evaluate(rig.now_ms));

  Wire.fail_cap_register_write = false;
  Wire.next_read_nack_address = 0x57;
  rig.refresh_tof();
  rig.run_pulse_step();
  CHECK(!rig.pulse.sample().valid);
  CHECK(rig.tof.clients_accessible() && !rig.tof.degraded());
  CHECK(rig.guard.evaluate(rig.now_ms));

  // Verify rollover across UINT32_MAX still polls and propagates an actual 0x71 mux fault.
  Wire.next_read_nack_address = -1;
  rig.refresh_tof();
  Wire.next_short_write_address = 0x71;
  Wire.next_short_write_after = 0U;
  rig.run_pulse_step(); // now_ms wrapped past 0!
  assert_fault_latched_once_and_propagated(rig);
}

}  // namespace

int main() {
  try {
    check_cap_select_mux_fault_propagation();
    check_cap_close_mux_fault_paths();
    check_pulse_select_and_all_close_mux_fault_paths();
    check_downstream_fault_and_rollover();
    std::cout << "PASS optional cap/pulse 0x71 mux fault propagation\n";
    return 0;
  } catch (const std::exception& e) {
    std::cerr << "FAIL " << e.what() << '\n';
    return 1;
  }
}
