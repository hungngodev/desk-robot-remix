#include <cstdint>
#include <iostream>
#include <stdexcept>
#include "Wire.h"
#include "AccessorySensors.h"
#include "McpPortDirectionLock.h"
TwoWire Wire;
#define CHECK(x) do { if (!(x)) throw std::runtime_error(#x); } while (false)

static void scan(desk_robot::AccessorySensors& bus, unsigned lo, unsigned hi) {
  for (unsigned ms = lo; ms <= hi; ms += 12) bus.poll(ms);
}

// All four dock inputs are independent; unrelated GPA bits must not
// change the decision. A rejected request must not replay on recovery.
static void check_dock_masks() {
  for (unsigned bits = 0; bits < 16; ++bits) {
    TwoWire wire;
    wire.dock_gpioA = static_cast<std::uint8_t>(0xF0U | bits);
    desk_robot::AccessorySensors bus;
    CHECK(bus.begin(wire));
    CHECK(bus.haptic_ready());
    CHECK(bus.request_haptic(1));
    scan(bus, 0, 48);
    const auto& dock = bus.readings().dock;
    CHECK(dock.valid && dock.sample_seq != 0);
    CHECK(dock.left_seated == ((bits & 1U) != 0));
    CHECK(dock.right_seated == ((bits & 2U) != 0));
    CHECK(dock.input_good == ((bits & 4U) == 0));
    CHECK(dock.charge_indicated == ((bits & 8U) == 0));
    CHECK(wire.mcp_olatb == (bits == 0x0CU ? 0x04U : 0U));
    CHECK(wire.haptic_rising_edges == (bits == 0x0CU ? 1U : 0U));
    wire.dock_gpioA = 0x0C;
    scan(bus, 60, 132);
    CHECK(wire.mcp_olatb == 0);
    CHECK(wire.haptic_rising_edges == (bits == 0x0CU ? 1U : 0U));
    CHECK(wire.mcp_iodirb == 0xFB);
    CHECK(!wire.unsafe_parallel_mux);
  }
}

// GPB0 reed, GPB1 PIR and GPB3 nFAULT remain independent of GPB2.
// The fake injects pin levels, not electrical pullup or output behavior.
static void check_shared_port_inputs() {
  for (unsigned bits = 0; bits < 16; ++bits) {
    TwoWire wire;
    wire.dock_gpioA = 0x0C;
    wire.optional_gpioB = static_cast<std::uint8_t>(0xF0U | bits);
    desk_robot::AccessorySensors bus;
    CHECK(bus.begin(wire));
    CHECK(bus.request_haptic(1));
    scan(bus, 0, 48);
    const auto& input = bus.readings().optional_inputs;
    CHECK(input.valid && input.sample_seq != 0);
    CHECK(input.reed_closed == ((bits & 1U) == 0));
    CHECK(input.pir_active == ((bits & 2U) != 0));
    CHECK(input.driver_fault_active == ((bits & 8U) == 0));
    CHECK(wire.mcp_iodirb == 0xFB && wire.mcp_olatb == 0x04);
    const auto seq = input.sample_seq;
    const unsigned changed = bits ^ 0x0FU;
    wire.optional_gpioB = static_cast<std::uint8_t>(changed);
    scan(bus, 60, 132);
    CHECK(input.valid && input.sample_seq != seq);
    CHECK(input.reed_closed == ((changed & 1U) == 0));
    CHECK(input.pir_active == ((changed & 2U) != 0));
    CHECK(input.driver_fault_active == ((changed & 8U) == 0));
    CHECK(wire.mcp_iodirb == 0xFB && wire.mcp_olatb == 0);
    CHECK(wire.haptic_rising_edges == 1);
    CHECK(wire.ranges == 0 && wire.extras == 0 && !wire.unsafe_parallel_mux);
  }
}

static void check_dock_read_dropout() {
  TwoWire wire;
  wire.dock_gpioA = 0x0C;
  desk_robot::AccessorySensors bus;
  CHECK(bus.begin(wire));
  CHECK(bus.request_haptic(1));
  wire.fail_dock_gpio = true;
  scan(bus, 0, 48);
  CHECK(!bus.readings().dock.valid);
  CHECK(!bus.readings().optional_inputs.valid);
  CHECK(wire.optional_gpio_reads == 0);
  CHECK(wire.haptic_rising_edges == 0 && wire.mcp_olatb == 0);
  wire.fail_dock_gpio = false;
  scan(bus, 60, 132);
  CHECK(bus.readings().dock.valid);
  CHECK(wire.haptic_rising_edges == 0);
  CHECK(bus.request_haptic(133));
  scan(bus, 144, 216);
  CHECK(wire.haptic_rising_edges == 1 && wire.mcp_olatb == 0x04);
  const auto seq = bus.readings().dock.sample_seq;
  const auto optional_reads = wire.optional_gpio_reads;
  wire.fail_dock_gpio = true;
  scan(bus, 228, 300);
  CHECK(!bus.readings().dock.valid && bus.readings().dock.sample_seq == seq);
  CHECK(!bus.readings().optional_inputs.valid);
  CHECK(wire.optional_gpio_reads == optional_reads);
  CHECK(wire.mcp_olatb == 0 && wire.haptic_rising_edges == 1);
  CHECK(wire.mcp_iodirb == 0xFB && !wire.unsafe_parallel_mux);
}

// A previously HIGH latch must be cleared at boot; a readback failure
// must not grant haptic authority even after communication recovers.
static void check_boot_configuration() {
  TwoWire wire;
  wire.mcp_olatb = 0x04;
  wire.dock_gpioA = 0x0C;
  desk_robot::AccessorySensors bus;
  CHECK(bus.begin(wire));
  CHECK(bus.haptic_ready());
  CHECK(wire.mcp_iodirb == 0xFB && wire.mcp_olatb == 0);
  CHECK(wire.haptic_rising_edges == 0);
  scan(bus, 0, 48);
  CHECK(wire.haptic_rising_edges == 0);

  TwoWire failed;
  failed.dock_gpioA = 0x0C;
  failed.fail_mcp_latch_readback = true;
  desk_robot::AccessorySensors unverified;
  CHECK(unverified.begin(failed));
  CHECK(!unverified.haptic_ready() && !unverified.request_haptic(1));
  failed.fail_mcp_latch_readback = false;
  scan(unverified, 0, 48);
  CHECK(failed.mcp_olatb == 0 && failed.haptic_rising_edges == 0);
  CHECK(!unverified.haptic_ready() && !unverified.request_haptic(49));

  TwoWire rejected;
  rejected.fail_mcp_register_write = true;
  desk_robot::AccessorySensors absent;
  CHECK(absent.begin(rejected)); // mux exists; mandatory dock config failed
  CHECK(!absent.readings().dock.present);
  CHECK(!absent.haptic_ready() && !absent.request_haptic(1));
  CHECK(rejected.failed_mcp_writes > 0);
  CHECK(rejected.mcp_iodirb == 0xFF && rejected.mcp_olatb == 0);
  rejected.fail_mcp_register_write = false;
  scan(absent, 0, 48);
  CHECK(!absent.readings().dock.valid);
  CHECK(!absent.haptic_ready() && rejected.haptic_rising_edges == 0);
}

// A failed deassert transaction leaves physical latch state unknown.
// Software must refuse further pulses and retry LOW without automatic rearm.
static void check_failed_deassert_write() {
  TwoWire wire;
  wire.dock_gpioA = 0x0C;
  desk_robot::AccessorySensors bus;
  CHECK(bus.begin(wire));
  CHECK(bus.request_haptic(1));
  scan(bus, 0, 48);
  CHECK(wire.mcp_olatb == 0x04 && wire.haptic_rising_edges == 1);
  const auto ends = wire.mcp_terminated_transmissions;
  wire.fail_mcp_register_write = true;
  scan(bus, 60, 132);
  // The failed direction pointer prevents any subsequent latch write.
  CHECK(wire.failed_mcp_writes >= 1);
  CHECK(wire.mcp_terminated_transmissions >= ends + 1);
  CHECK(!bus.haptic_ready() && !bus.readings().dock.valid);
  CHECK(!bus.request_haptic(133));
  CHECK(wire.mcp_olatb == 0x04); // fake rejected the write; not a motor timer
  wire.fail_mcp_register_write = false;
  scan(bus, 144, 216);
  CHECK(wire.mcp_olatb == 0 && wire.haptic_rising_edges == 1);
  CHECK(!bus.haptic_ready() && !bus.request_haptic(1800));
  CHECK(wire.mcp_iodirb == 0xFB && !wire.unsafe_parallel_mux);
}

// External shared-bus invalidation must cancel queued work and clear an
// already asserted latch on the next verified lane 5 pass, never replay it.
static void check_external_bus_invalidation() {
  for (bool active : {false, true}) {
    TwoWire wire;
    wire.dock_gpioA = 0x0C;
    wire.optional_gpioB = 0xFB; // unrelated input bits must not enter OLATB
    desk_robot::AccessorySensors bus;
    CHECK(bus.begin(wire));
    CHECK(bus.request_haptic(1));
    if (active) scan(bus, 0, 48);
    CHECK(wire.mcp_olatb == (active ? 0x04U : 0U));
    const auto edges = wire.haptic_rising_edges;
    bus.invalidate_bus();
    CHECK(!bus.haptic_ready());
    CHECK(!bus.readings().dock.valid);
    CHECK(!bus.readings().optional_inputs.valid);
    CHECK(!bus.request_haptic(49));
    // Invalidation itself must not issue unisolated bus transactions.
    CHECK(wire.ranges == 0 && wire.extras == 0);
    CHECK(wire.mcp_olatb == (active ? 0x04U : 0U));
    scan(bus, active ? 60U : 0U, 132);
    CHECK(bus.readings().dock.valid);
    CHECK(wire.mcp_olatb == 0);
    CHECK(wire.haptic_rising_edges == edges);
    CHECK(wire.mcp_iodirb == 0xFB && !wire.unsafe_parallel_mux);
    CHECK(!bus.haptic_ready() && !bus.request_haptic(1800));
    scan(bus, 144, 216);
    CHECK(wire.mcp_olatb == 0 && wire.haptic_rising_edges == edges);
  }
}

static void check_runtime_port_configuration_fault() {
  for (unsigned fault = 0; fault < 6; ++fault) {
    TwoWire wire;
    wire.dock_gpioA = 0x0C;
    desk_robot::AccessorySensors bus;
    CHECK(bus.begin(wire));
    CHECK(wire.mcp_iodira == 0xFF && wire.mcp_iodirb == 0xFB);
    CHECK(bus.request_haptic(1));
    scan(bus, 0, 48);
    CHECK(wire.mcp_olatb == 0x04 && bus.readings().dock.valid);
    const auto seq = bus.readings().dock.sample_seq;
    const auto reads = wire.optional_gpio_reads;
    if (fault == 0) wire.mcp_iodira = 0xFE;
    if (fault == 1) wire.mcp_iodirb = 0xF9;
    if (fault == 2) wire.mcp_gppua = 0;
    if (fault == 3) wire.mcp_gppub = 0;
    if (fault == 4) wire.mcp_ipola = 0x05;
    if (fault == 5) wire.mcp_ipolb = 0x02;
    scan(bus, 60, 132);
    CHECK(!bus.readings().dock.valid && bus.readings().dock.sample_seq == seq);
    CHECK(!bus.readings().optional_inputs.valid);
    CHECK(wire.optional_gpio_reads == reads);
    CHECK(!bus.haptic_ready() && !bus.request_haptic(133));
    CHECK(wire.mcp_iodira == 0xFF && wire.mcp_iodirb == 0xFF);
    CHECK(wire.mcp_olatb == 0 && wire.haptic_rising_edges == 1);
    // Even restored registers cannot rearm a latched configuration fault.
    wire.mcp_gppua = 0x0F;
    wire.mcp_gppub = 0x01;
    wire.mcp_ipola = 0;
    wire.mcp_ipolb = 0;
    scan(bus, 144, 216);
    CHECK(!bus.readings().dock.valid && !bus.haptic_ready());
    CHECK(wire.haptic_rising_edges == 1 && !wire.unsafe_parallel_mux);
  }
}

static void check_unverified_direction_blocks_latch() {
  TwoWire wire;
  wire.dock_gpioA = 0x0C;
  desk_robot::AccessorySensors bus;
  CHECK(bus.begin(wire));
  CHECK(bus.request_haptic(1));
  scan(bus, 0, 48);
  CHECK(wire.mcp_olatb == 0x04 && wire.haptic_rising_edges == 1);
  wire.fail_mcp_direction_readback = true;
  scan(bus, 60, 132);
  CHECK(!bus.readings().dock.valid && !bus.haptic_ready());
  // The external one-shot owns the physical deadline. Software cannot
  // write even LOW until it verifies the port configuration again.
  CHECK(wire.mcp_olatb == 0x04 && !bus.request_haptic(133));
  wire.fail_mcp_direction_readback = false;
  scan(bus, 144, 216);
  CHECK(bus.readings().dock.valid && wire.mcp_olatb == 0);
  CHECK(wire.haptic_rising_edges == 1 && !bus.haptic_ready());
  CHECK(!wire.unsafe_parallel_mux);
}

// DRX-1426: every single-bit direction/pullup mutation must latch a fault.
// Normal verification is read-only; recovery may only make pins inputs.
static void check_direction_lock_bit_mutations() {
  const std::uint8_t addresses[] = {0x00, 0x01, 0x02, 0x03, 0x0C, 0x0D};
  for (bool haptic : {false, true}) {
    for (auto address : addresses) {
      for (unsigned bit = 0; bit < 8; ++bit) {
        std::uint8_t regs[0x16]{};
        regs[0x00] = 0xFF;
        regs[0x01] = haptic ? 0xFB : 0xFF;
        regs[0x02] = 0x00;
        regs[0x03] = 0x00;
        regs[0x0C] = 0x0F;
        regs[0x0D] = 0x01;
        regs[0x15] = haptic ? 0x04 : 0x00;
        desk_robot::McpPortDirectionLock lock;
        if (haptic) lock.expect_haptic_output();
        unsigned writes = 0;
        auto read = [&](std::uint8_t reg, std::uint8_t& value) {
          CHECK(reg < sizeof(regs));
          value = regs[reg];
          return true;
        };
        auto write = [&](std::uint8_t reg, std::uint8_t value) {
          CHECK((reg == 0x00 || reg == 0x01) ? value == 0xFF :
                reg == 0x15 && value == 0 && regs[0x01] == 0xFF);
          ++writes;
          regs[reg] = value;
          return true;
        };
        CHECK(lock.verify(read, write, true));
        CHECK(lock.verified() && !lock.faulted() && writes == 0);
        regs[address] ^= static_cast<std::uint8_t>(1U << bit);
        CHECK(!lock.verify(read, write, true));
        CHECK(lock.faulted() && !lock.verified() && writes == 3);
        CHECK(regs[0x00] == 0xFF && regs[0x01] == 0xFF && regs[0x15] == 0);
        regs[0x02] = 0x00;
        regs[0x03] = 0x00;
        regs[0x0C] = 0x0F;
        regs[0x0D] = 0x01;
        CHECK(!lock.verify(read, write, true));
        CHECK(lock.faulted() && !lock.verified() && writes == 3);
      }
    }
  }
}

int main() {
  try {
    check_direction_lock_bit_mutations();
    check_unverified_direction_blocks_latch();
    check_runtime_port_configuration_fault();
    check_external_bus_invalidation();
    check_boot_configuration();
    check_failed_deassert_write();
    check_dock_masks();
    check_shared_port_inputs();
    check_dock_read_dropout();

    // Full range bus stays disconnected, real dock GPIOA must be fresh.
    TwoWire wire;
    wire.dock_gpioA = 0x0C;  // two switches unseated, no PGOOD/CHG
    desk_robot::AccessorySensors bus;
    CHECK(bus.begin(wire));
    CHECK(bus.haptic_ready());
    CHECK(wire.mcp_iodirb == 0xFB); // GPB2 output, GPB0/1 remain inputs
    CHECK(wire.mcp_olatb == 0);
    CHECK(bus.request_haptic(1));
    scan(bus, 0, 48); // one actual fresh GPIOA read before latch HIGH
    CHECK(wire.dock_gpio_reads > 0);
    CHECK(wire.haptic_rising_edges == 1);
    CHECK(wire.mcp_olatb == 0x04);
    CHECK(wire.ranges == 0 && wire.extras == 0 && !wire.unsafe_parallel_mux);
    scan(bus, 60, 132); // next channel 5 must deassert
    CHECK(wire.mcp_olatb == 0 && wire.haptic_rising_edges == 1);
    CHECK(bus.haptic_ready());

    // An actual contact disables new vibration even if touch arrived.
    wire.dock_gpioA = 0x0F;
    CHECK(bus.request_haptic(1680));
    scan(bus, 1680, 1752);
    CHECK(wire.mcp_olatb == 0 && wire.haptic_rising_edges == 1);
    // Resume a later independent touch only after undocked fresh GPIOA.
    wire.dock_gpioA = 0x0C;
    CHECK(bus.request_haptic(1764));
    scan(bus, 1764, 1836);
    CHECK(wire.haptic_rising_edges == 2 && wire.mcp_olatb == 0x04);
    // The stop must run even if a contact becomes seated during pulse.
    wire.dock_gpioA = 0x0F;
    scan(bus, 1848, 1920);
    CHECK(wire.mcp_olatb == 0 && bus.haptic_ready());

    // A write with rejected readback cannot make active state authoritative.
    TwoWire failed_readback;
    failed_readback.dock_gpioA = 0x0C;
    desk_robot::AccessorySensors guarded;
    CHECK(guarded.begin(failed_readback));
    CHECK(guarded.request_haptic(1));
    failed_readback.fail_mcp_latch_readback = true;
    scan(guarded, 0, 48);
    CHECK(failed_readback.haptic_rising_edges == 1);
    CHECK(!guarded.haptic_ready());
    CHECK(!guarded.readings().dock.valid);
    CHECK(!guarded.request_haptic(100));
    failed_readback.fail_mcp_latch_readback = false;
    scan(guarded, 60, 132);
    CHECK(failed_readback.mcp_olatb == 0);
    CHECK(!guarded.haptic_ready()); // never silently re-arm after bus fault
    CHECK(!failed_readback.unsafe_parallel_mux);

    // A stuck critical mux cannot be bypassed to turn on the haptic output.
    TwoWire stuck;
    stuck.dock_gpioA = 0x0C;
    desk_robot::AccessorySensors separated;
    CHECK(separated.begin(stuck));
    CHECK(separated.request_haptic(1));
    stuck.ranges = 1;
    stuck.range_mux_stuck = true;
    scan(separated, 0, 48);
    CHECK(stuck.haptic_rising_edges == 0);
    CHECK(stuck.mcp_olatb == 0);
    CHECK(!separated.haptic_ready());

    // 868la5q: Lane 5 acquires GPIOA + GPIOB and invokes on_lane5_safety BEFORE
    // haptic_step or NFC transactions run, including on dock contact, GPB3
    // nFAULT LOW, GPIOA NACK, and timeout while preserving haptic LOW recovery.
    struct Lane5Trace {
      unsigned callbacks = 0;
      bool saw_haptic_already_fired = false;
      bool saw_dock_valid = false;
      bool saw_dock_seated = false;
      bool saw_driver_fault = false;
      desk_robot::AccessorySensors* owner = nullptr;
      TwoWire* wire = nullptr;
      unsigned haptic_edges_at_callback = 0;
      std::uint8_t olatb_at_callback = 0;
    };
    const auto trace_cb = [](const desk_robot::AccessoryReadings& readings,
                             std::uint32_t, void* ctx) {
      auto* trace = static_cast<Lane5Trace*>(ctx);
      ++trace->callbacks;
      trace->saw_dock_valid = readings.dock.valid;
      trace->saw_dock_seated = readings.dock.left_seated;
      trace->saw_driver_fault = readings.optional_inputs.valid &&
          readings.optional_inputs.driver_fault_active;
      trace->haptic_edges_at_callback = trace->wire->haptic_rising_edges;
      trace->olatb_at_callback = trace->wire->mcp_olatb;
      if (trace->saw_dock_seated || trace->saw_driver_fault || !readings.dock.valid) {
        trace->owner->cancel_pending_haptic();
      }
    };
    {
      TwoWire l5;
      l5.dock_gpioA = 0x0C;
      l5.optional_gpioB = 0x09;
      desk_robot::AccessorySensors s;
      CHECK(s.begin(l5));
      CHECK(s.request_haptic(1));
      Lane5Trace trace{};
      trace.owner = &s;
      trace.wire = &l5;
      for (std::uint32_t ms = 0; ms < 60; ms += 12) {
        s.poll(ms, trace_cb, &trace);
      }
      CHECK(trace.callbacks == 1U);
      CHECK(trace.haptic_edges_at_callback == 0U);
      CHECK(trace.olatb_at_callback == 0x00U);
      CHECK(l5.haptic_rising_edges == 1U);
      CHECK(l5.mcp_olatb == 0x04U);

      // GPB3 LOW assert during next lane-5 pass cancels before any TurnOn.
      for (std::uint32_t ms = 60; ms < 1500; ms += 12) {
        s.poll(ms, trace_cb, &trace);
      }
      CHECK(l5.mcp_olatb == 0x00U);
      l5.optional_gpioB = 0x01; // GPB3 LOW -> driver_fault_active
      CHECK(s.request_haptic(1550));
      const unsigned edges_before = l5.haptic_rising_edges;
      trace.callbacks = 0;
      for (std::uint32_t ms = 1560; ms < 1660; ms += 12) {
        s.poll(ms, trace_cb, &trace);
      }
      CHECK(trace.callbacks == 1U && trace.saw_driver_fault);
      CHECK(l5.haptic_rising_edges == edges_before);
      CHECK(l5.mcp_olatb == 0x00U);

      // Pending haptic LOW recovery: GPIOA NACK fires callback before recovery,
      // and recovery still deasserts OLATB once the bus recovers.
      l5.optional_gpioB = 0x09;
      CHECK(s.request_haptic(3200));
      for (std::uint32_t ms = 3200; ms < 3260; ms += 12) {
        s.poll(ms, trace_cb, &trace);
      }
      CHECK(l5.mcp_olatb == 0x04U);
      l5.fail_mcp_register_write = true;
      for (std::uint32_t ms = 3260; ms < 3360; ms += 12) {
        s.poll(ms, trace_cb, &trace);
      }
      CHECK(l5.mcp_olatb == 0x04U); // pending LOW retry active
      l5.fail_mcp_register_write = false;
      l5.next_read_timeout_address = 0x20;
      trace.callbacks = 0;
      for (std::uint32_t ms = 3364; ms < 3450; ms += 12) {
        s.poll(ms, trace_cb, &trace);
        if (trace.callbacks == 1U) {
          CHECK(trace.olatb_at_callback == 0x04U); // LOW recovery happens AFTER safety cb
          CHECK(!trace.saw_dock_valid);
        }
      }
      CHECK(trace.callbacks == 1U);
      std::uint32_t recovery_ms = 0;
      for (std::uint32_t ms = 3460; ms < 3550; ms += 12) {
        s.poll(ms, trace_cb, &trace);
        if (l5.mcp_olatb == 0x00U && recovery_ms == 0) {
          recovery_ms = ms;
          break;
        }
      }
      CHECK(recovery_ms != 0 && l5.mcp_olatb == 0x00U); // LOW retry still completed
      // Wait for both 250 ms monostable (from <=3248) and 50 ms post-TurnOff (>=3460).
      CHECK(s.haptic_busy(recovery_ms));
      CHECK(s.haptic_busy(recovery_ms + 49U));
      CHECK(!s.haptic_busy(recovery_ms + 50U));
      s.poll(recovery_ms + 50U);
      CHECK(!s.readings().haptic_busy);
    }

    {
      // Immediate busy state on TurnOn, through TurnOff + monostable tail recovery,
      // plus 50 ms post-TurnOff hold when LOW recovery completes after 250 ms.
      TwoWire w;
      w.dock_gpioA = 0x0C;
      w.optional_gpioB = 0x09;
      desk_robot::AccessorySensors s;
      CHECK(s.begin(w));
      CHECK(!s.haptic_busy(0) && !s.readings().haptic_busy);
      CHECK(s.request_haptic(1));
      scan(s, 0, 48); // TurnOn fires at 48 ms
      CHECK(w.mcp_olatb == 0x04U);
      CHECK(s.haptic_busy(48) && s.readings().haptic_busy);
      scan(s, 60, 132); // TurnOff clears OLATB at 132 ms (7 slots later)
      CHECK(w.mcp_olatb == 0x00U);
      CHECK(s.haptic_busy(132) && s.haptic_busy(297)); // inside 250ms tail from 48ms
      CHECK(!s.haptic_busy(298)); // 48 + 250 = 298ms and 132 + 50 = 182ms
      s.poll(300);
      CHECK(!s.readings().haptic_busy);

      // Late TurnOff recovery after 250 ms enforces the 50 ms post-TurnOff tail.
      TwoWire w2;
      w2.dock_gpioA = 0x0C;
      w2.optional_gpioB = 0x09;
      desk_robot::AccessorySensors s2;
      CHECK(s2.begin(w2));
      CHECK(s2.request_haptic(1));
      scan(s2, 0, 48); // TurnOn at 48 ms
      CHECK(w2.mcp_olatb == 0x04U);
      w2.fail_mcp_register_write = true;
      scan(s2, 60, 324); // TurnOff fails; owed LOW stays pending past 250 ms
      CHECK(w2.mcp_olatb == 0x04U && s2.haptic_busy(324));
      w2.fail_mcp_register_write = false;
      std::uint32_t late_off_ms = 0;
      for (std::uint32_t ms = 336; ms <= 408; ms += 12) {
        s2.poll(ms);
        if (w2.mcp_olatb == 0x00U && late_off_ms == 0) {
          late_off_ms = ms;
          break;
        }
      }
      CHECK(late_off_ms >= 336U && w2.mcp_olatb == 0x00U);
      CHECK(s2.haptic_busy(late_off_ms) && s2.haptic_busy(late_off_ms + 49U));
      CHECK(!s2.haptic_busy(late_off_ms + 50U));
      s2.poll(late_off_ms + 50U);
      CHECK(!s2.readings().haptic_busy);
    }

    {
      // #369: Post-I2C millis() across OLATB write/readback (including rollover)
      // anchors completion, 250 ms pulse window, and 50 ms post-TurnOff tail.
      TwoWire w3;
      w3.dock_gpioA = 0x0C;
      w3.optional_gpioB = 0x09;
      w3.mcp_olatb_delay_ms = 20; // +20 ms write, +20 ms readback = +40 ms per action
      fake_arduino_millis() = 0xffffffd0U;
      desk_robot::AccessorySensors s3;
      CHECK(s3.begin(w3));
      CHECK(s3.request_haptic(fake_arduino_millis()));
      std::uint32_t on_entry = 0;
      for (int step = 0; step < 6 && w3.mcp_olatb == 0U; ++step) {
        on_entry = fake_arduino_millis();
        s3.poll(on_entry);
        if (w3.mcp_olatb == 0U) fake_arduino_millis() += 12U;
      }
      // Poll entry was 0..48 after start; +40 ms I2C shifts completion forward.
      const auto on_done = fake_arduino_millis();
      CHECK(w3.mcp_olatb == 0x04U && on_done == on_entry + 40U);
      CHECK(s3.haptic_busy(on_done) && s3.readings().haptic_busy);
      // 16 ms after entry is only 16 - 40? TurnOff only after pulse window elapsed.
      std::uint32_t off_entry = 0;
      for (int step = 0; step < 10 && w3.mcp_olatb != 0U; ++step) {
        fake_arduino_millis() += 12U;
        off_entry = fake_arduino_millis();
        s3.poll(off_entry);
      }
      const auto off_done = fake_arduino_millis();
      CHECK(w3.mcp_olatb == 0x00U && off_done == off_entry + 40U);
      CHECK(s3.haptic_busy(off_done + 49U));
      // Busy clears only after both 250 ms from on_done and 50 ms from off_done.
      const auto release_ms = (off_done - on_done >= 200U)
          ? (off_done + 50U) : (on_done + 250U);
      CHECK(s3.haptic_busy(release_ms - 1U));
      CHECK(!s3.haptic_busy(release_ms));
      fake_arduino_millis() = release_ms;
      s3.poll(release_ms);
      CHECK(!s3.readings().haptic_busy);
      fake_arduino_millis() = 0;
    }

    std::cout << "PASS guarded haptic register IO, dock-first, fault and mux\n";
  } catch (const std::exception& error) {
    std::cerr << "FAIL " << error.what() << '\n';
    return 1;
  }
}
