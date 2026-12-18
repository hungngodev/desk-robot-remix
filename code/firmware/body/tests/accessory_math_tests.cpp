#include "AccessoryReadings.h"
#include "ApdsOpticalQualityTests.h"
#include "Bmp280Math.h"
#include "GestureDecoder.h"
#include <cfenv>
#include <iostream>
#include <stdexcept>
#if defined(__clang__)
#pragma STDC FENV_ACCESS ON
#endif
#define CHECK(x) do { if (!(x)) throw std::runtime_error(#x); } while (false)
#include "Bmp280RailTests.h"
// Verify quantization against exact rational intervals, not a second copy
// of the production division. All intermediate arithmetic is signed 64-bit.
static void check_floor(std::int64_t actual, std::int64_t numerator,
                        std::int64_t denominator) {
  CHECK(actual * denominator <= numerator);
  CHECK(numerator < (actual + 1) * denominator);
}
static void check_accessory_default_sentinels() {
  const auto check_empty = [](const desk_robot::AccessoryReadings& a) {
    for (const auto& angle : a.angle) {
      CHECK(!angle.present && !angle.valid && angle.sample_seq == 0);
      CHECK(angle.at_ms == 0 && angle.magnet_status == 0);
    }
    CHECK(!a.climate.present && !a.climate.valid && a.climate.sample_seq == 0);
    CHECK(!a.barometer.present && !a.barometer.valid && a.barometer.sample_seq == 0);
    CHECK(a.barometer.address == 0 && a.barometer.chip_id == 0);
    CHECK(!a.force.present && !a.force.valid && a.force.valid_mask == 0);
    CHECK(a.force.belly_sample_seq == 0 && a.force.jaw_sample_seq == 0);
    CHECK(!a.gauge.fuel_present && !a.gauge.fuel_valid && a.gauge.fuel_sample_seq == 0);
    CHECK(!a.gauge.monitor_present && !a.gauge.monitor_valid && a.gauge.monitor_sample_seq == 0);
    CHECK(!a.gauge.pack_current_valid && a.gauge.pack_current_ma == 0);
    CHECK(a.gauge.monitor_fault == desk_robot::Ina226Fault::None);
    CHECK(!a.dock.present && !a.dock.valid && a.dock.sample_seq == 0);
    CHECK(!a.dock.left_seated && !a.dock.right_seated);
    CHECK(!a.dock.input_good && !a.dock.charge_indicated);
    CHECK(!a.optional_inputs.present && !a.optional_inputs.valid);
    CHECK(a.optional_inputs.sample_seq == 0);
    CHECK(!a.nfc.present && !a.nfc.valid && !a.nfc.tag_visible);
    CHECK(a.nfc.scan_seq == 0 && a.nfc.tag_events == 0 && a.nfc.tag_token == 0);
    CHECK(a.nfc.uid_length == 0);
    CHECK(!a.proximity.present && !a.proximity.valid && !a.proximity.saturated());
    CHECK(!a.proximity.gesture_decoder_available && a.proximity.gesture_events == 0);
    CHECK(a.proximity.gesture_direction == 0);
  };
  desk_robot::AccessoryReadings default_initialized;
  check_empty(default_initialized);
  desk_robot::AccessoryReadings value_initialized{};
  check_empty(value_initialized);
  // Model the aggregate reset in AccessorySensors::begin after prior evidence.
  value_initialized.nfc.completed_scan(true, 123U, 4U, 42U);
  value_initialized.force.valid = true;
  value_initialized.force.valid_mask = 3;
  value_initialized.force.jaw_sample_seq = 1;
  value_initialized = desk_robot::AccessoryReadings{};
  check_empty(value_initialized);
  value_initialized.nfc.completed_scan(true, 123U, 4U, 0U);
  CHECK(value_initialized.nfc.valid && value_initialized.nfc.tag_events == 1);
}
static void check_accessory_frame_integrity() {
  // Independent known CRC vectors: BE EF -> 92, 00 00 -> 81.
  std::uint8_t frame[6] = {0xbe, 0xef, 0x92, 0, 0, 0x81};
  CHECK(desk_robot::sht41_frame_crc_valid(frame));
  desk_robot::ClimateRaw sample{};
  sample.present = true;
  sample.sample_seq = 0xffffffffU;
  desk_robot::sht41_accept_frame(sample, frame, 100, true);
  CHECK(sample.valid && sample.present && sample.sample_seq == 1U);
  CHECK(sample.at_ms == 100U && sample.temp_centi == 8552);
  CHECK(sample.humidity_centi == 0);
  const auto check_invalid = [&sample]() {
    CHECK(!sample.valid && sample.present);
    CHECK(sample.sample_seq == 1U && sample.at_ms == 100U);
    CHECK(sample.temp_centi == 8552 && sample.humidity_centi == 0);
  };
  desk_robot::sht41_accept_frame(sample, frame, 200, false);
  check_invalid();
  for (unsigned byte = 0; byte < 6; ++byte) {
    for (unsigned bit = 0; bit < 8; ++bit) {
      const auto mask = static_cast<std::uint8_t>(1U << bit);
      frame[byte] ^= mask;
      CHECK(!desk_robot::sht41_frame_crc_valid(frame));
      sample.valid = true; // emulate a successful transport
      desk_robot::sht41_accept_frame(sample, frame, 200, true);
      check_invalid();
      frame[byte] ^= mask;
      CHECK(desk_robot::sht41_frame_crc_valid(frame));
    }
  }
  desk_robot::sht41_accept_frame(sample, frame, 300, true);
  CHECK(sample.valid && sample.sample_seq == 2U && sample.at_ms == 300U);
  // Exhaustive AS5600 raw-register integrity check (DS000365 v1-06 p18):
  // STATUS must be exact 0x20 (MD=1, ML=0, MH=0, reserved bits 0) and RAW ANGLE
  // upper nibble (bits 15:12) must be 0 before normalizing or renewing identity.
  unsigned accepted_angles = 0;
  unsigned rejected_high_nibble = 0;
  for (std::uint32_t raw = 0; raw <= 0xffffU; ++raw) {
    const auto word = static_cast<std::uint16_t>(raw);
    desk_robot::AngleRaw angle{};
    angle.present = true;
    angle.valid = true;
    angle.angle = 1234U;
    angle.magnet_status = 0x20U;
    angle.at_ms = 50U;
    angle.sample_seq = 0xffffffffU;
    desk_robot::as5600_accept_frame(angle, 0x20U, word, 100U, true);
    if (raw <= 0x0fffU) {
      ++accepted_angles;
      CHECK(angle.valid && angle.angle == word && angle.magnet_status == 0x20U);
      CHECK(angle.at_ms == 100U && angle.sample_seq == 1U);
    } else {
      ++rejected_high_nibble;
      CHECK(!angle.valid);
      CHECK(angle.angle == 1234U && angle.magnet_status == 0x20U);
      CHECK(angle.at_ms == 50U && angle.sample_seq == 0xffffffffU);
    }
  }
  CHECK(accepted_angles == 4096U && rejected_high_nibble == 61440U);
  unsigned accepted_statuses = 0;
  unsigned rejected_statuses = 0;
  for (std::uint32_t st = 0; st <= 0xffU; ++st) {
    const auto status_byte = static_cast<std::uint8_t>(st);
    desk_robot::AngleRaw angle{};
    angle.present = true;
    angle.valid = true;
    angle.angle = 2000U;
    angle.magnet_status = 0x20U;
    angle.at_ms = 75U;
    angle.sample_seq = 9U;
    desk_robot::as5600_accept_frame(angle, status_byte, 0x0555U, 150U, true);
    if (status_byte == 0x20U) {
      ++accepted_statuses;
      CHECK(angle.valid && angle.angle == 0x0555U && angle.magnet_status == 0x20U);
      CHECK(angle.at_ms == 150U && angle.sample_seq == 10U);
    } else {
      ++rejected_statuses;
      CHECK(!angle.valid);
      CHECK(angle.angle == 2000U && angle.magnet_status == 0x20U);
      CHECK(angle.at_ms == 75U && angle.sample_seq == 9U);
    }
  }
  CHECK(accepted_statuses == 1U && rejected_statuses == 255U);
  // Transport failure never renews identity or overwrites prior angle/status.
  {
    desk_robot::AngleRaw angle{};
    angle.present = true;
    angle.valid = true;
    angle.angle = 3333U;
    angle.magnet_status = 0x20U;
    angle.at_ms = 200U;
    angle.sample_seq = 12U;
    desk_robot::as5600_accept_frame(angle, 0x20U, 0x0111U, 250U, false);
    CHECK(!angle.valid);
    CHECK(angle.angle == 3333U && angle.magnet_status == 0x20U);
    CHECK(angle.at_ms == 200U && angle.sample_seq == 12U);
  }
  for (unsigned raw = 0; raw <= 0xffffU; ++raw) {
    const auto word = static_cast<std::uint16_t>(raw);
    CHECK(desk_robot::ads1115_force_raw_valid(word) ==
          (raw != 32767U && raw != 32768U));
    CHECK(desk_robot::ads1115_completed_for_channel(word, 0) == (raw == 0xc383U));
    CHECK(desk_robot::ads1115_completed_for_channel(word, 1) == (raw == 0xd383U));
    CHECK(!desk_robot::ads1115_completed_for_channel(word, 2));
    CHECK(!desk_robot::ads1115_completed_for_channel(word, 255));
  }
}
static void check_ads1115_force_conversion() {
  for (std::int32_t expected = -32768; expected <= 32767; ++expected) {
    const auto word = static_cast<std::uint16_t>(expected);
    std::int16_t adc = 123;
    const bool valid = desk_robot::ads1115_force_from_raw(word, adc);
    if (expected == -32768 || expected == 32767) {
      CHECK(!valid && adc == 123);
    } else {
      CHECK(valid && adc == expected);
    }
  }
}
static void check_simultaneous_gesture_clipping() {
  // Every nonempty subset of clipped quadrants invalidates the entire swipe,
  // including a saturated orthogonal pair and clipping between FIFO batches.
  for (unsigned mask = 0; mask < 16; ++mask) {
    desk_robot::GestureDecoder g;
    using Action = desk_robot::GestureDecoder::PollAction;
    std::uint8_t direction = 99;
    CHECK(g.poll_status(1, 100, direction) == Action::Read);
    g.begin_batch(100);
    g.push(180, 30, 85, 85);
    g.push(90, 90, 85, 85);
    std::uint8_t q[] = {90, 90, 85, 85};
    for (unsigned i = 0; i < 4; ++i)
      if (mask & (1U << i)) q[i] = 255;
    g.push(q[0], q[1], q[2], q[3]);
    g.begin_batch(200);
    g.push(90, 90, 85, 85);
    g.push(30, 180, 85, 85);
    CHECK(g.poll_status(0, 201, direction) == Action::None);
    CHECK(direction == (mask == 0 ? 1 : 0));
    CHECK(g.poll_status(0, 202, direction) == Action::None && direction == 0);
  }
  // Entirely dark axes must return before ratio division.
  desk_robot::GestureDecoder g;
  g.push(0, 0, 100, 100);
  g.push(100, 100, 0, 0);
  g.push(0, 0, 0, 0);
  CHECK(g.finish() == 0);
}
static void check_register_precision() {
  for (std::uint32_t code = 0; code <= 0xffffU; ++code) {
    const auto raw = static_cast<std::uint16_t>(code);
    const std::int64_t n = code;
    check_floor(desk_robot::sht_temp_centi(raw),
                17500LL * n - 4500LL * 65535, 65535);
    const std::int64_t humidity = 12500LL * n - 600LL * 65535;
    const auto rh = desk_robot::sht_humidity_centi(raw);
    if (humidity <= 0) CHECK(rh == 0);
    else if (humidity >= 10000LL * 65535) CHECK(rh == 10000);
    else check_floor(rh, humidity, 65535);
    // MAX17048 VCELL: 78.125 uV/LSB; SOC: 1/256 percent/LSB.
    check_floor(desk_robot::max17048_cell_mv(raw), 78125LL * n, 1000000);
    check_floor(desk_robot::max17048_soc_centi(raw), 100LL * n, 256);
    // INA226 bus voltage has a 15-bit unsigned data field.
    if (code <= 0x7fffU)
      check_floor(desk_robot::ina226_bus_mv(raw), 1250LL * n, 1000);
    int uv = 123456;
    if (code == 0x7fffU || code == 0x8000U) {
      CHECK(!desk_robot::ina226_shunt_uv_from_raw(raw, uv));
      CHECK(uv == 123456);
      continue;
    }
    // Explicit two's-complement oracle; avoid an implementation-defined
    // narrowing cast in the expected value. Quantization is toward zero.
    const std::int64_t signed_code = code < 0x8000U ? n : n - 65536;
    CHECK(desk_robot::ina226_shunt_uv_from_raw(raw, uv));
    if (signed_code < 0)
      check_floor(-static_cast<std::int64_t>(uv), -5 * signed_code, 2);
    else check_floor(uv, 5 * signed_code, 2);
  }
}
static void check_gesture_boundaries() {
  desk_robot::GestureDecoder g;
  const auto classify = [&g](std::uint8_t u, std::uint8_t d,
                              std::uint8_t l, std::uint8_t r) {
    g.push(100, 100, 100, 100);
    g.push(100, 100, 100, 100);
    g.push(u, d, l, r);
    return g.finish();
  };
  // Each pair sums to 200, so ratio differences are exact integers.
  CHECK(classify(71, 129, 100, 100) == 0); // 29: below threshold
  CHECK(classify(70, 130, 100, 100) == 1); // 30: inclusive
  CHECK(classify(130, 70, 100, 100) == 2);
  CHECK(classify(100, 100, 70, 130) == 3);
  CHECK(classify(100, 100, 130, 70) == 4);
  CHECK(classify(70, 130, 115, 85) == 0); // exact 2:1 rejected
  CHECK(classify(70, 130, 114, 86) == 1); // strictly dominant
  CHECK(classify(114, 86, 130, 70) == 4);
  CHECK(classify(60, 140, 60, 140) == 0); // equal axes: diagonal
  // A dark sample must not create a third qualified FIFO observation.
  g.push(100, 100, 100, 100);
  g.push(0, 39, 100, 100);
  g.push(70, 130, 100, 100);
  CHECK(g.finish() == 0);
  g.push(100, 100, 100, 100);
  g.push(100, 100, 39, 0);
  g.push(100, 100, 130, 70);
  CHECK(g.finish() == 0);
  // The exact optical threshold of 40 is accepted.
  g.push(20, 20, 20, 20);
  g.push(20, 20, 20, 20);
  g.push(14, 26, 20, 20);
  CHECK(g.finish() == 1);
  // Counter saturation must not wrap to zero and erase a long gesture.
  for (unsigned i = 0; i < 256; ++i) g.push(100, 100, 100, 100);
  g.push(70, 130, 100, 100);
  CHECK(g.finish() == 1);
  CHECK(g.finish() == 0);
}
static void check_gesture_optical_faults() {
  using desk_robot::GestureDecoder;
  using Action = GestureDecoder::PollAction;
  for (unsigned channel = 0; channel < 5; ++channel) {
    GestureDecoder g;
    std::uint8_t direction = 99;
    CHECK(g.poll_status(1, 100, direction) == Action::Read);
    g.begin_batch(100);
    g.push(180, 30, 85, 85);
    g.push(90, 90, 85, 85);
    std::uint8_t glare[] = {90, 90, 85, 85};
    for (unsigned i = 0; i < 4; ++i)
      if (channel == i || channel == 4) glare[i] = 255;
    g.push(glare[0], glare[1], glare[2], glare[3]);
    g.begin_batch(200);
    g.push(90, 90, 85, 85);
    g.push(30, 180, 85, 85);
    CHECK(g.poll_status(0, 201, direction) == Action::None && direction == 0);
    CHECK(g.poll_status(1, 202, direction) == Action::Read);
    g.begin_batch(202);
    g.push(180, 30, 85, 85);
    g.push(90, 90, 85, 85);
    g.push(30, 180, 85, 85);
    CHECK(g.poll_status(0, 203, direction) == Action::None && direction == 1);
  }
  // Overflow may be reported even after GVALID falls. It must win over
  // finalization and require clean idle before the next usable session.
  {
    GestureDecoder g;
    std::uint8_t direction = 99;
    CHECK(g.poll_status(1, 100, direction) == Action::Read);
    g.begin_batch(100);
    g.push(180, 30, 85, 85);
    g.push(90, 90, 85, 85);
    g.push(30, 180, 85, 85);
    CHECK(g.poll_status(2, 101, direction) == Action::Clear && direction == 0);
    CHECK(g.poll_status(1, 102, direction) == Action::Clear && direction == 0);
    CHECK(g.poll_status(0, 103, direction) == Action::None && direction == 0);
  }
  // Rail-only input must never be mistaken for a directional observation.
  GestureDecoder g;
  for (unsigned i = 0; i < 32; ++i) g.push(255, 255, 255, 255);
  CHECK(g.finish() == 0);
  // Each active-axis diode stuck while its partner changes enough to
  // cross the ratio threshold, in both directions and on both axes.
  for (unsigned axis = 0; axis < 2; ++axis) {
    for (unsigned stuck = 0; stuck < 2; ++stuck) {
      for (unsigned reverse = 0; reverse < 2; ++reverse) {
        for (unsigned i = 0; i < 3; ++i) {
          std::uint8_t q[] = {100, 100, 100, 100};
          q[2 * axis + (1 - stuck)] = reverse ? 180 - 75 * i : 30 + 75 * i;
          g.push(q[0], q[1], q[2], q[3]);
        }
        CHECK(g.finish() == 0);
      }
    }
  }
  // Asymmetric brightness change with both diodes moving the same way.
  g.push(20, 20, 85, 85);
  g.push(40, 80, 85, 85);
  g.push(60, 180, 85, 85);
  CHECK(g.finish() == 0);
}

static void check_gesture_session_recovery() {
  using desk_robot::GestureDecoder;
  using Action = GestureDecoder::PollAction;
  const auto batch = [](GestureDecoder& g, std::uint32_t now) {
    g.begin_batch(now);
    g.push(180, 30, 85, 85);
    g.push(90, 90, 85, 85);
    g.push(30, 180, 85, 85);
  };
  for (const auto start : {100U, 0xffffff80U}) {
    for (unsigned fault = 0; fault < 3; ++fault) {
      GestureDecoder g;
      std::uint8_t direction = 99;
      CHECK(g.poll_status(1, start, direction) == Action::Read && direction == 0);
      batch(g, start);
      if (fault == 0) g.invalidate(); // bus or FIFO read failure
      if (fault == 1)
        CHECK(g.poll_status(3, start + 100U, direction) == Action::Clear);
      if (fault == 2)
        CHECK(g.poll_status(1, start + 701U, direction) == Action::Clear);
      // Even direct batch/sample calls cannot bypass FIFO quarantine.
      batch(g, start + 701U);
      CHECK(g.finish() == 0);
      CHECK(g.poll_status(1, start + 702U, direction) == Action::Clear && direction == 0);
      batch(g, start + 702U);
      CHECK(g.poll_status(0, start + 703U, direction) == Action::None && direction == 0);
      CHECK(g.poll_status(1, start + 704U, direction) == Action::Read && direction == 0);
      batch(g, start + 704U);
      CHECK(g.poll_status(0, start + 1404U, direction) == Action::None && direction == 1);
      CHECK(g.poll_status(0, start + 1405U, direction) == Action::None && direction == 0);
    }
    // GVALID clearing AFTER the deadline must not publish a stale swipe.
    GestureDecoder g;
    std::uint8_t direction = 99;
    CHECK(g.poll_status(1, start, direction) == Action::Read);
    batch(g, start);
    CHECK(g.poll_status(0, start + 701U, direction) == Action::None && direction == 0);
  }
}

static void check_gesture_late_batch() {
  using desk_robot::GestureDecoder;
  using Action = GestureDecoder::PollAction;
  for (const std::uint32_t start : {0U, 100U, 0xffffff80U}) {
    for (const std::uint32_t elapsed : {700U, 701U, 0xffffffffU}) {
      GestureDecoder g;
      std::uint8_t direction = 99;
      CHECK(g.poll_status(1, start, direction) == Action::Read && direction == 0);
      g.push(180, 30, 85, 85);
      g.push(90, 90, 85, 85);
      g.begin_batch(start + elapsed);
      g.push(30, 180, 85, 85);
      CHECK(g.finish() == (elapsed == 700U ? 1 : 0));
      if (elapsed != 700U) {
        CHECK(g.poll_status(1, start + elapsed, direction) == Action::Clear && direction == 0);
        CHECK(g.poll_status(0, start + elapsed + 1U, direction) == Action::None && direction == 0);
        CHECK(g.poll_status(1, start + elapsed + 2U, direction) == Action::Read);
        g.push(180, 30, 85, 85);
        g.push(90, 90, 85, 85);
        g.push(30, 180, 85, 85);
        CHECK(g.poll_status(0, start + elapsed + 3U, direction) == Action::None && direction == 1);
      }
    }
  }
}

static void check_gesture_stalled_fifo() {
  using desk_robot::GestureDecoder;
  using Action = GestureDecoder::PollAction;
  for (const auto start : {0U, 100U, 0xffffff80U}) {
    for (const bool partial : {false, true}) {
      GestureDecoder g;
      std::uint8_t direction = 99;
      CHECK(g.poll_status(1, start, direction) == Action::Read && direction == 0);
      // Empty FIFO polls must not postpone the deadline. A late batch
      // must not start a new session or refresh the original clock.
      CHECK(g.poll_status(1, start + 500U, direction) == Action::Read);
      if (partial) {
        g.begin_batch(start + 500U);
        g.push(180, 30, 85, 85);
        g.push(90, 90, 85, 85);
      }
      CHECK(g.poll_status(1, start + 700U, direction) == Action::Read);
      CHECK(g.poll_status(1, start + 701U, direction) == Action::Clear && direction == 0);
      CHECK(g.poll_status(1, start + 702U, direction) == Action::Clear && direction == 0);
      CHECK(g.poll_status(0, start + 703U, direction) == Action::None && direction == 0);
      CHECK(g.poll_status(1, start + 704U, direction) == Action::Read);
      g.begin_batch(start + 704U);
      g.push(30, 180, 85, 85);
      // One fresh sample cannot complete the previous partial swipe.
      CHECK(g.poll_status(0, start + 705U, direction) == Action::None && direction == 0);
      CHECK(g.poll_status(1, start + 706U, direction) == Action::Read);
      g.begin_batch(start + 706U);
      g.push(180, 30, 85, 85);
      g.push(90, 90, 85, 85);
      g.begin_batch(start + 707U);
      g.push(30, 180, 85, 85);
      CHECK(g.poll_status(0, start + 708U, direction) == Action::None && direction == 1);
    }
    // A completed-looking late batch must not publish on an idle status.
    GestureDecoder g;
    std::uint8_t direction = 99;
    CHECK(g.poll_status(1, start, direction) == Action::Read);
    CHECK(g.poll_status(1, start + 600U, direction) == Action::Read);
    g.begin_batch(start + 600U);
    g.push(180, 30, 85, 85);
    g.push(90, 90, 85, 85);
    g.push(30, 180, 85, 85);
    CHECK(g.poll_status(0, start + 701U, direction) == Action::None && direction == 0);
  }
}

static void check_gesture_chunked_diagonals() {
  using desk_robot::GestureDecoder;
  using Action = GestureDecoder::PollAction;
  for (const int vertical : {-1, 1}) {
    for (const int horizontal : {-1, 1}) {
      for (const int minor : {15, 30}) {
        GestureDecoder g;
        std::uint8_t direction = 99;
        CHECK(g.poll_status(1, 100, direction) == Action::Read);
        g.begin_batch(100);
        g.push(100, 100, 100, 100);
        g.push(100, 100, 100, 100);
        CHECK(g.poll_status(1, 200, direction) == Action::Read && direction == 0);
        g.begin_batch(200);
        g.push(100 + vertical * 30, 100 - vertical * 30,
               100 + horizontal * minor, 100 - horizontal * minor);
        CHECK(g.poll_status(0, 201, direction) == Action::None && direction == 0);
      }
    }
  }
}

static void check_bmp280_boundaries() {
  desk_robot::Bmp280Trim d{};
  d.t1 = 16384;
  d.t2 = 16384;
  d.p1 = 6250;
  int t = 0;
  unsigned p = 0;
  // With all other coefficients zero, T=(raw_t-262144)/5120,
  // and P=1048576-raw_p. These exact fixtures isolate each output gate.
  CHECK(desk_robot::bmp280_compensate(d, 57344, 1018576, t, p));
  CHECK(t == -4000 && p == 30000);
  CHECK(desk_robot::bmp280_compensate(d, 697344, 928576, t, p));
  CHECK(t == 8500 && p == 120000);
  const auto reject = [&t, &p](const desk_robot::Bmp280Trim& trim,
                              std::uint32_t rt, std::uint32_t rp) {
    t = 1234; p = 56789;
    CHECK(!desk_robot::bmp280_compensate(trim, rt, rp, t, p));
    CHECK(t == 1234 && p == 56789);
  };
  reject(d, 57343, 1018576);
  reject(d, 697345, 928576);
  reject(d, 262144, 1018577);
  reject(d, 262144, 928575);
  d.t2 = 0;
  d.p1 = 32768;
  // Each invalid raw code would otherwise yield an in-range result.
  reject(d, 0x80000U, 500000);
  reject(d, 0x100000U, 500000);
  reject(d, 0xffffffffU, 500000);
  reject(d, 262144, 0x80000U);
  d.p1 = 6250;
  d.p4 = -2500;
  reject(d, 262144, 0x100000U);
  // Extreme representable coefficients exercise all arithmetic before
  // conversion; either reject atomically or publish only bounded values.
  for (const auto signed_rail : {-32768, 32767}) {
    for (const auto unsigned_rail : {1U, 65535U}) {
      d.t1 = d.p1 = static_cast<std::uint16_t>(unsigned_rail);
      d.t2 = d.t3 = d.p2 = d.p3 = d.p4 = d.p5 = d.p6 =
          d.p7 = d.p8 = d.p9 = static_cast<std::int16_t>(signed_rail);
      for (const auto rt : {0U, 0x7ffffU, 0x80001U, 0xfffffU}) {
        for (const auto rp : {0U, 0x7ffffU, 0x80001U, 0xfffffU}) {
          t = 1234; p = 56789;
          if (desk_robot::bmp280_compensate(d, rt, rp, t, p)) {
            CHECK(t >= -4000 && t <= 8500 && p >= 30000 && p <= 120000);
          } else {
            CHECK(t == 1234 && p == 56789);
          }
        }
      }
    }
  }
  // #691: Unrounded full-accuracy check rejects sub-quantization out-of-range
  // values that round to an in-range centidegree/Pascal integer boundary.
  d = desk_robot::Bmp280Trim{};
  d.t1 = 16384;
  d.t2 = 16384;
  d.p1 = 6250;
  bool full_acc = true;
  CHECK(desk_robot::bmp280_compensate(d, 262143, 938576, t, p, full_acc));
  CHECK(t == 0 && p == 110000 && !full_acc);
  full_acc = true;
  CHECK(desk_robot::bmp280_compensate(d, 594945, 938576, t, p, full_acc));
  CHECK(t == 6500 && p == 110000 && !full_acc);
  full_acc = false;
  CHECK(desk_robot::bmp280_compensate(d, 262144, 938576, t, p, full_acc));
  CHECK(t == 0 && p == 110000 && full_acc);
}

static void check_bmp280_zero_divisor() {
  desk_robot::Bmp280Trim d{};
  d.t1 = 1;
  d.p1 = 65535;
  int t = 0;
  unsigned p = 0;
  // ADC endpoints are not the disabled-conversion sentinel (0x80000).
  CHECK(desk_robot::bmp280_compensate(d, 0, 0, t, p));
  CHECK(t == 0 && p == 100002);
  d.p1 = 6250;
  d.p4 = -6250;
  CHECK(desk_robot::bmp280_compensate(d, 0xfffffU, 0xfffffU, t, p));
  CHECK(t == 0 && p == 100001);
  const auto reject = [&t, &p](const desk_robot::Bmp280Trim& trim,
                              std::uint32_t rt, std::uint32_t rp) {
    t = 1234; p = 56789;
    std::feclearexcept(FE_ALL_EXCEPT);
    CHECK(!desk_robot::bmp280_compensate(trim, rt, rp, t, p));
    CHECK(std::fetestexcept(FE_DIVBYZERO | FE_INVALID | FE_OVERFLOW) == 0);
    CHECK(t == 1234 && p == 56789);
  };
  d.t1 = 0; // otherwise produces a plausible temperature and pressure
  reject(d, 0xfffffU, 0xfffffU);
  d.t1 = 1; d.p1 = 0;
  reject(d, 0xfffffU, 0xfffffU);
  std::uint8_t words[24]{};
  desk_robot::Bmp280Trim decoded{};
  words[6] = 1;
  CHECK(!desk_robot::bmp280_trim(words, sizeof(words), decoded));
  words[0] = 1; words[6] = 0;
  CHECK(!desk_robot::bmp280_trim(words, sizeof(words), decoded));
  words[6] = 1;
  CHECK(desk_robot::bmp280_trim(words, sizeof(words), decoded));
  CHECK(decoded.t1 == 1 && decoded.p1 == 1 && decoded.t2 == 0);
  // Nonzero P1 is insufficient: these coefficients produce fine=-920576,
  // a=-524288, then a pressure divisor of exactly zero.
  d = {};
  d.t1 = 32768; d.t2 = 28768; d.p1 = 1;
  d.p2 = 32767; d.p3 = -1;
  reject(d, 0, 415148);
}

static void check_bmp280_trim_registers() {
  // Bosch example: negative coefficients and individual zero bytes are legal.
  const std::uint16_t values[] = {27504, 26435, 64536, 36477, 54851, 3024,
                                  2855, 140, 65529, 15500, 50936, 6000};
  std::uint8_t words[24]{};
  for (unsigned i = 0; i < 12; ++i) {
    words[2 * i] = static_cast<std::uint8_t>(values[i]);
    words[2 * i + 1] = static_cast<std::uint8_t>(values[i] >> 8);
  }
  desk_robot::Bmp280Trim decoded{};
  CHECK(desk_robot::bmp280_trim(words, sizeof(words), decoded));
  const auto check_preserved = [&decoded]() {
    CHECK(decoded.t1 == 27504 && decoded.t2 == 26435 && decoded.t3 == -1000);
    CHECK(decoded.p1 == 36477 && decoded.p2 == -10685 && decoded.p3 == 3024);
    CHECK(decoded.p4 == 2855 && decoded.p5 == 140 && decoded.p6 == -7);
    CHECK(decoded.p7 == 15500 && decoded.p8 == -14600 && decoded.p9 == 6000);
    int t = 0;
    unsigned p = 0;
    CHECK(desk_robot::bmp280_compensate(decoded, 519888, 415148, t, p));
    CHECK(t == 2508 && p >= 100652 && p <= 100654);
  };
  check_preserved();
  CHECK(!desk_robot::bmp280_trim(nullptr, 24, decoded));
  check_preserved();
  for (const auto i : {0U, 3U}) {
    words[2 * i] = words[2 * i + 1] = 0;
    CHECK(!desk_robot::bmp280_trim(words, sizeof(words), decoded));
    check_preserved();
    words[2 * i] = static_cast<std::uint8_t>(values[i]);
    words[2 * i + 1] = static_cast<std::uint8_t>(values[i] >> 8);
  }
  CHECK(desk_robot::bmp280_trim(words, sizeof(words), decoded));
  check_preserved();
}

int main() {
  try {
    check_accessory_default_sentinels();
    check_accessory_frame_integrity();
    check_ads1115_force_conversion();
    check_simultaneous_gesture_clipping();
    check_register_precision();
    check_bmp280_register_rails();
    check_bmp280_mixed_coefficient_rails();
    check_bmp280_signed_trim_words();
    check_bmp280_invalid_blocks();
    check_bmp280_boundaries();
    check_bmp280_zero_divisor();
    check_bmp280_trim_registers();
    check_gesture_boundaries();
    check_gesture_session_recovery();
    check_gesture_chunked_diagonals();
    check_gesture_stalled_fifo();
    check_gesture_late_batch();
    check_gesture_optical_faults();
    const std::uint8_t known[2] = {0xBE, 0xEF};
    CHECK(desk_robot::sensirion_crc(known, 2) == 0x92);
    CHECK(desk_robot::sht_temp_centi(0) == -4500);
    CHECK(desk_robot::sht_temp_centi(65535) == 13000);
    CHECK(desk_robot::sht_humidity_centi(0) == 0);
    CHECK(desk_robot::sht_humidity_centi(65535) == 10000);
    CHECK(desk_robot::max17048_cell_mv(46080) == 3600);
    CHECK(desk_robot::max17048_soc_centi(12800) == 5000);
    CHECK(desk_robot::ina226_bus_mv(9584) == 11980);
    CHECK(desk_robot::ina226_shunt_uv(8000) == 20000);
    CHECK(desk_robot::ina226_shunt_uv(-8000) == -20000);
    // INA226 16-bit register rails must be rejected BEFORE scaling.
    // Positive 0x7fff truncates below the converted 81920uV ceiling.
    int shunt_uv = 123;
    CHECK(!desk_robot::ina226_shunt_uv_from_raw(0x7fffU, shunt_uv));
    CHECK(shunt_uv == 123); // failed sample must not overwrite prior value
    CHECK(!desk_robot::ina226_shunt_uv_from_raw(0x8000U, shunt_uv));
    CHECK(shunt_uv == 123);
    CHECK(desk_robot::ina226_shunt_uv_from_raw(0x7ffeU, shunt_uv));
    CHECK(shunt_uv == 81915);
    CHECK(desk_robot::ina226_shunt_uv_from_raw(0x8001U, shunt_uv));
    CHECK(shunt_uv == -81917);
    CHECK(desk_robot::ina226_shunt_uv_from_raw(0U, shunt_uv));
    CHECK(shunt_uv == 0);
    // Four physically distinct BQ2407x PGOOD/CHG combinations.
    // PGOOD high while CHG low is a diagnostic contradiction, not
    // permission to erase CHG before the WROOM receives it.
    CHECK(desk_robot::dock_pgood_asserted(0x08U));
    CHECK(!desk_robot::dock_chg_asserted(0x08U));
    CHECK(!desk_robot::dock_pgood_asserted(0x04U));
    CHECK(desk_robot::dock_chg_asserted(0x04U));
    CHECK(desk_robot::dock_pgood_asserted(0x00U));
    CHECK(desk_robot::dock_chg_asserted(0x00U));
    CHECK(!desk_robot::dock_pgood_asserted(0x0CU));
    CHECK(!desk_robot::dock_chg_asserted(0x0CU));
    // Bosch BMP280 datasheet example: T=25.08C, P=100653Pa.
    desk_robot::Bmp280Trim trim{};
    trim.t1 = 27504; trim.t2 = 26435; trim.t3 = -1000;
    trim.p1 = 36477; trim.p2 = -10685; trim.p3 = 3024;
    trim.p4 = 2855; trim.p5 = 140; trim.p6 = -7;
    trim.p7 = 15500; trim.p8 = -14600; trim.p9 = 6000;
    int bmp_t = 0;
    unsigned bmp_p = 0;
    CHECK(desk_robot::bmp280_compensate(trim, 519888, 415148, bmp_t, bmp_p));
    CHECK(bmp_t == 2508);
    CHECK(bmp_p >= 100652 && bmp_p <= 100654);
    CHECK(!desk_robot::bmp280_compensate(trim, 0x80000, 415148, bmp_t, bmp_p));
    CHECK(!desk_robot::bmp280_compensate(trim, 519888, 0x80000, bmp_t, bmp_p));
    desk_robot::Bmp280Trim invalid{};
    CHECK(!desk_robot::bmp280_compensate(invalid, 519888, 415148, bmp_t, bmp_p));
    desk_robot::GestureDecoder gesture;
    // Strong vertical swipe: first UP, finally DOWN, output UP.
    gesture.push(180, 30, 85, 85);
    gesture.push(90, 90, 85, 85);
    gesture.push(30, 180, 85, 85);
    CHECK(gesture.finish() == 1);
    CHECK(gesture.finish() == 0); // no replay without fresh FIFO
    gesture.push(30, 180, 85, 85);
    gesture.push(90, 90, 85, 85);
    gesture.push(180, 30, 85, 85);
    CHECK(gesture.finish() == 2);
    gesture.push(85, 85, 180, 30);
    gesture.push(85, 85, 90, 90);
    gesture.push(85, 85, 30, 180);
    CHECK(gesture.finish() == 3);
    gesture.push(85, 85, 30, 180);
    gesture.push(85, 85, 90, 90);
    gesture.push(85, 85, 180, 30);
    CHECK(gesture.finish() == 4);
    gesture.push(85, 85, 90, 85);
    gesture.push(86, 84, 90, 84);
    gesture.push(85, 85, 86, 90);
    CHECK(gesture.finish() == 0);
    desk_robot::AccessoryReadings uninitialized{};
    for (const auto& a : uninitialized.angle) CHECK(!a.present && !a.valid);
    CHECK(!uninitialized.gauge.fuel_valid);
    CHECK(!uninitialized.climate.valid);

    // A transient timeout, malformed ACK, or reinitialization must never
    // turn one uninterrupted NFC presentation into a second arrival.
    desk_robot::NfcRaw tag{};
    constexpr std::uint32_t kTagA = 0x12345678U;
    constexpr std::uint32_t kTagB = 0x87654321U;
    tag.completed_scan(true, kTagA, 4, 100);
    CHECK(tag.valid && tag.tag_visible && tag.tag_events == 1U);
    CHECK(tag.scan_seq == 1U && tag.tag_token == kTagA);
    tag.transport_failed();
    CHECK(!tag.present && !tag.valid);
    CHECK(!tag.tag_visible && tag.tag_token == 0U && tag.uid_length == 0U);
    CHECK(tag.tag_events == 1U && tag.scan_seq == 1U);
    tag.completed_scan(true, kTagA, 4, 200);
    CHECK(tag.tag_events == 1U && tag.scan_seq == 2U);
    // A DIFFERENT confirmed tag after recovery remains a real new event.
    tag.transport_failed();
    tag.completed_scan(true, kTagB, 7, 300);
    CHECK(tag.tag_events == 2U && tag.tag_token == kTagB);
    // Valid absence, unlike transport failure, ends a presentation.
    tag.completed_scan(false, 0U, 0, 400);
    CHECK(!tag.tag_visible && tag.tag_token == 0U);
    CHECK(tag.tag_events == 2U);
    tag.completed_scan(true, kTagB, 7, 500);
    CHECK(tag.tag_events == 3U && tag.scan_seq == 5U);
    // Preserve zero as the no-event sentinel after uint32 wrap.
    tag.tag_events = 0xffffffffU;
    tag.completed_scan(false, 0U, 0, 600);
    tag.completed_scan(true, kTagA, 4, 700);
    CHECK(tag.tag_events == 1U && tag.scan_seq == 7U);
    std::cout << "PASS manufacturer register conversions and no fake sensors\n";
  } catch(const std::exception& e) {
    std::cerr << "FAIL " << e.what() << "\n";
    return 1;
  }
}
