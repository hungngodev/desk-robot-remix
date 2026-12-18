#include "../src/vl53l0x_bench.cpp"
#include <cstdlib>

#define CHECK(expr) do { if (!(expr)) std::abort(); } while (0)

// One shared fake hardware state, without C++17 inline variables.
bool stuck_bus = false;
uint32_t clock_ms = 0;
unsigned outputs_low = 0;
std::array<unsigned, 40> low_writes{}, output_modes{}, input_reads{};
FakeSerial Serial;
FakeWire Wire;

static void reset() {
  ready = optional_mux_present = false;
  last_report_ms = 0;
  stuck_bus = false;
  clock_ms = 120;
  outputs_low = 0;
  low_writes.fill(0);
  output_modes.fill(0);
  input_reads.fill(0);
  Wire = FakeWire{};
  sensor = VL53L0X{};
  Serial = FakeSerial{};
}

static void assert_safe_harness() {
  // Independent fixed harness oracle; do not derive the expectation from
  // the production array, which could contain the same erroneous pin.
  const int expected[] = {13, 14, 18, 19, 23, 25, 26, 27, 32, 33};
  for (int pin = 0; pin < 40; ++pin) {
    unsigned writes = 0;
    for (int safe : expected) if (pin == safe) ++writes;
    CHECK(low_writes[pin] == writes && output_modes[pin] == writes);
  }
}

static void next_poll() {
  clock_ms += 120;
  loop();
}

static void test_startup() {
  reset();
  Wire.fail_begin = true;
  setup();
  CHECK(!ready && Wire.starts == 0 && outputs_low == 10);
  assert_safe_harness();
  reset();
  Wire.short_write = true;
  setup();
  CHECK(!ready && Wire.starts == Wire.stops && Wire.reads == 0);
  reset();
  Wire.hold_after_stop = true;
  Wire.optional_installed = true;
  setup();
  CHECK(!ready && Wire.stops == 1 && Wire.reads == 0);
  reset();
  Wire.mux_readback = 3;
  setup();
  CHECK(!ready && sensor.starts == 0);
  reset();
  sensor.fail_start = true;
  setup();
  CHECK(!ready && sensor.starts == 1 && Wire.ranges == 0);
  reset();
  sensor.timed_out = true;
  setup();
  CHECK(!ready && Wire.ranges == 0);
  reset();
  Wire.optional_installed = true;
  Wire.extras = 1;
  Wire.optional_stuck = true;
  setup();
  CHECK(!ready && sensor.starts == 0 && Wire.ranges == 0);
  reset();
  Wire.optional_probe_error = 5;
  setup();
  CHECK(!ready && Serial.last == "FAIL optional_mux_probe_or_bus");
  reset();
  Wire.optional_probe_error = 4;
  setup();
  CHECK(!ready && Serial.last == "FAIL optional_mux_probe_or_bus");
  reset();
  Wire.optional_installed = true;
  Wire.extras = 1;
  setup();
  CHECK(ready && Wire.ranges == 0 && Wire.extras == 0 && Wire.timeout_ms == 10);
  assert_safe_harness();
  CHECK(input_reads[21] > 0 && input_reads[22] > 0);
}

static void test_optical_rejection() {
  reset();
  setup();
  CHECK(ready);
  loop();
  CHECK(Serial.samples == 1 && Serial.valid == 1 && Wire.clears == 1);
  // A successful clear must consume the ready indication. Polling again
  // without a new conversion must not publish another sample.
  CHECK(Wire.interrupt_status == 0);
  next_poll();
  CHECK(Serial.samples == 1 && Wire.results == 1 && Wire.clears == 1);
  Wire.interrupt_status = 0x18;
  next_poll();
  CHECK(Serial.samples == 2 && Serial.valid == 0 && Serial.range_status == 255U &&
        Wire.results == 1 && Wire.clears == 2);
  Wire.interrupt_status = 7;
  Wire.raw_status = 4;
  next_poll();
  CHECK(Serial.samples == 3 && Serial.valid == 0 && Serial.range_status == 4U && ready);
  Wire.interrupt_status = 7;
  Wire.raw_status = 11;
  Wire.signal = 31;
  next_poll();
  CHECK(Serial.samples == 4 && Serial.valid == 0 && Serial.range_status == 11U &&
        Serial.signal_97 == 31U && ready);
  Wire.interrupt_status = 7;
  Wire.signal = 32;
  Wire.mm = 8190;
  next_poll();
  CHECK(Serial.samples == 5 && Serial.valid == 0 && ready);
  Wire.interrupt_status = 7;
  Wire.mm = 45;
  next_poll();
  CHECK(Serial.samples == 6 && Serial.valid == 1 && ready);
}

static void test_transport_faults() {
  for (unsigned fault_case = 0; fault_case < 4; ++fault_case) {
    reset();
    setup();
    CHECK(ready);
    if (fault_case == 0) Wire.short_result = true;
    if (fault_case == 1) Wire.fail_clear = true;
    if (fault_case == 2) Wire.hold_after_result = true;
    if (fault_case == 3) Wire.mux_readback = 3;
    loop();
    CHECK(!ready && Serial.samples == 0);
    if (fault_case == 2) CHECK(Wire.clears == 0);
    else CHECK(Wire.ranges == 0);
    if (fault_case == 1) {
      CHECK(Wire.clears == 1 && Wire.interrupt_status == 7);
    }
    // Even a recovered bus and a new ready conversion cannot rearm the
    // latched bench or touch the neutralized actuator harness.
    Wire.short_result = Wire.fail_clear = Wire.hold_after_result = false;
    Wire.mux_readback = -1;
    Wire.interrupt_status = 7;
    stuck_bus = false;
    const unsigned transactions = Wire.starts;
    next_poll();
    CHECK(!ready && Wire.starts == transactions && Serial.samples == 0);
    assert_safe_harness();
  }
}

static void test_wire_read_requires_begin() {
  FakeWire wire;
  wire.optional_installed = true;
  const uint8_t addresses[] = {0x70, 0x71};
  for (uint8_t address : addresses) {
    CHECK(wire.requestFrom(address, std::size_t{1}, true) == 0);
    CHECK(wire.available() == 0 && wire.read() == -1);
  }
  wire.fail_begin = true;
  CHECK(!wire.begin(21, 22, 400000));
  for (uint8_t address : addresses) {
    CHECK(wire.requestFrom(address, std::size_t{1}, true) == 0);
    CHECK(wire.available() == 0 && wire.read() == -1);
  }
  wire.fail_begin = false;
  CHECK(wire.begin(21, 22, 400000));
  for (uint8_t address : addresses) {
    CHECK(wire.requestFrom(address, std::size_t{1}, true) == 1);
    CHECK(wire.available() == 1 && wire.read() == 0);
    CHECK(wire.available() == 0 && wire.read() == -1);
  }
}

int main() {
  test_wire_read_requires_begin();
  test_startup();
  test_optical_rejection();
  test_transport_faults();
  return 0;
}
