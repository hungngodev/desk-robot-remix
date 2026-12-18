#include "BodyControl.h"
#include "MotorHeartbeat.h"
#include "BodyReplyFormat.h"
#include "BodyCommandParser.h"
#include "AttitudeNorm.h"
#include "CliffGuard.h"
#include "StoredCliffCalibration.h"
#include "RangeSampleClock.h"

#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

using desk_robot::BodyControl;
using desk_robot::LineReceiver;

namespace {

#define CHECK(expression)                                                        \
  do {                                                                          \
    if (!(expression))                                                          \
      throw std::runtime_error(std::string(__FILE__) + ":" +                      \
                               std::to_string(__LINE__) + ": " #expression);    \
  } while (false)

std::string send(BodyControl& body, const std::string& line, std::uint32_t now) {
  char reply[desk_robot::kReplyCapacity]{};
  body.execute(line.data(), line.size(), now, reply, sizeof(reply));
  return reply;
}

std::vector<std::string> frame(BodyControl& body, LineReceiver& receiver,
                               const std::string& bytes, std::uint32_t now) {
  std::vector<std::string> replies;
  char reply[desk_robot::kReplyCapacity]{};
  for (char byte : bytes)
    if (receiver.feed(byte, now, body, reply, sizeof(reply))) replies.emplace_back(reply);
  return replies;
}

// The production Arduino toolchain uses C++11 constexpr rules.
static_assert(desk_robot::range_sample_accepts(true, 0U, 0xffffffffU),
              "wrap advances by one");
static_assert(!desk_robot::range_sample_accepts(true, 0x80000000U, 0U),
              "half range is ambiguous");
static_assert(desk_robot::range_sample_expired(true, true, 200U, 0U),
              "critical expiry at 200 ms");
static_assert(!desk_robot::range_sample_expired(true, false, 350U, 0U),
              "side freshness includes 350 ms");

void stored_cliff_calibration_v1() {
  using namespace desk_robot;
  CliffConfig config{};
  config.calibrated = true;
  for (unsigned i = 0; i < kFloorSensorCount; ++i) {
    config.floor[i].min_mm = 35 + i;
    config.floor[i].max_mm = 50 + i;
  }
  config.front_obstacle_mm = 90;
  config.front_max_mm = 1200;
  config.freshness_ms = 100;
  const auto bytes = encode_stored_calibration(config);
  // Independently reproduce the previous native v1 record and checksum.
  struct Legacy {
    std::uint32_t magic, version;
    CliffConfig config;
    std::uint32_t checksum;
  };
  Legacy old{};
  old.magic = 0x434C4635U;
  old.version = 1;
  old.config = config;
  std::uint32_t hash = 2166136261U;
  auto add = [&hash](std::uint8_t b) { hash = (hash ^ b) * 16777619U; };
  auto half = [&add](std::uint16_t v) { add(v); add(v >> 8); };
  add(1);
  for (auto f : config.floor) { half(f.min_mm); half(f.max_mm); }
  half(config.front_obstacle_mm);
  half(config.front_max_mm);
  for (unsigned i = 0; i < 32; i += 8) add(config.freshness_ms >> i);
  old.checksum = hash;
  static_assert(sizeof(old) == 40, "legacy layout");
  StoredCliffCalibration legacy{};
  std::memcpy(legacy.data(), &old, legacy.size());
  for (unsigned i : {9U, 30U, 31U}) legacy[i] = 0xff;
  CliffConfig decoded{};
  CHECK(decode_stored_calibration(legacy, decoded));
  CHECK(encode_stored_calibration(decoded) == bytes);
  for (unsigned i = 0; i < bytes.size(); ++i) {
    if (i == 9 || i == 30 || i == 31) continue;
    auto corrupted = bytes;
    corrupted[i] ^= 1;
    CHECK(!decode_stored_calibration(corrupted, decoded));
    CHECK(encode_stored_calibration(decoded) == bytes);
  }
  for (unsigned i = 0; i < 256; ++i) {
    if (i == 1) continue;
    auto corrupted = bytes;
    corrupted[8] = static_cast<std::uint8_t>(i);
    write_calibration_le(corrupted, 36, 4, stored_calibration_checksum(corrupted));
    CHECK(!decode_stored_calibration(corrupted, decoded));
  }
  CliffGuard guard;
  CHECK(guard.configure(decoded));
  CHECK(!guard.try_rearm(0));
  for (auto age : {0U, 29U, 201U, 0xffffffffU}) {
    auto invalid = bytes;
    write_calibration_le(invalid, 32, 4, age);
    write_calibration_le(invalid, 36, 4, stored_calibration_checksum(invalid));
    CHECK(!decode_stored_calibration(invalid, decoded));
    CHECK(encode_stored_calibration(decoded) == bytes);
    auto bad_config = config;
    bad_config.freshness_ms = age;
    CHECK(!guard.configure(bad_config));
    CHECK(!guard.try_rearm(0));
  }
  for (auto age : {30U, 200U}) {
    config.freshness_ms = age;
    CHECK(decode_stored_calibration(encode_stored_calibration(config), decoded));
    CHECK(decoded.freshness_ms == age);
  }
}

void range_sample_clock_boundaries() {
  using desk_robot::range_sample_accepts;
  using desk_robot::range_sample_expired;
  // Generate the timestamp with widened addition, independently of the
  // production unsigned subtraction. Check both sides of every boundary.
  const std::uint32_t previous_values[] = {
      0U, 1U, 1000U, 0x7fffffffU, 0x80000000U,
      0xffffffffU - 100U, 0xfffffffeU, 0xffffffffU};
  const std::uint32_t elapsed_values[] = {
      0U, 1U, 198U, 199U, 200U, 201U, 349U, 350U, 351U, 352U,
      0x7ffffffeU, 0x7fffffffU, 0x80000000U, 0x80000001U,
      0xfffffffeU, 0xffffffffU};
  for (const auto previous : previous_values) {
    for (const auto elapsed : elapsed_values) {
      const auto now = static_cast<std::uint32_t>(
          static_cast<std::uint64_t>(previous) + elapsed);
      CHECK(range_sample_accepts(false, now, previous));
      CHECK(range_sample_accepts(true, now, previous) ==
            (elapsed != 0U && elapsed < 0x80000000U));
      CHECK(!range_sample_expired(false, true, now, previous));
      CHECK(!range_sample_expired(false, false, now, previous));
      CHECK(range_sample_expired(true, true, now, previous) == (elapsed >= 200U));
      CHECK(range_sample_expired(true, false, now, previous) == (elapsed >= 351U));
    }
  }
}

void attitude_norm_root_boundaries() {
  using desk_robot::attitude_norm_root;
  CHECK(attitude_norm_root(0) == 0);
  CHECK(attitude_norm_root(1) == 1);
  for (const std::uint64_t n : {2ULL, 16384ULL, 32768ULL, 56755ULL, 0xffffffffULL}) {
    const auto square = n * n;
    CHECK(attitude_norm_root(square - 1) == n - 1);
    CHECK(attitude_norm_root(square) == n);
    CHECK(attitude_norm_root(square + 1) == n);
  }
  CHECK(attitude_norm_root(std::numeric_limits<std::uint64_t>::max()) == 0xffffffffU);
  // Exercise every base-four digit transition, including adjacent root bins.
  for (unsigned bit = 1; bit < 32; ++bit) {
    const auto boundary = std::uint64_t{1} << bit;
    for (std::uint64_t n = boundary - 1; n <= boundary + 1; ++n) {
      const auto square = n * n;
      const auto next_square = (n + 1) * (n + 1);
      CHECK(attitude_norm_root(square - 1) == n - 1);
      CHECK(attitude_norm_root(square) == n);
      CHECK(attitude_norm_root(next_square - 1) == n);
    }
  }
  // The uppermost root bin has no representable next square in uint64_t.
  const auto max_value = std::numeric_limits<std::uint64_t>::max();
  const std::uint64_t max_root = std::numeric_limits<std::uint32_t>::max();
  for (std::uint64_t n = max_root - 255; n <= max_root; ++n) {
    const auto square = n * n;
    CHECK(attitude_norm_root(square - 1) == n - 1);
    CHECK(attitude_norm_root(square) == n);
    const auto upper = n == max_root ? max_value : (n + 1) * (n + 1) - 1;
    CHECK(attitude_norm_root(upper) == n);
  }
  std::uint64_t sample = 0x123456789abcdef0ULL;
  for (unsigned i = 0; i < 10000; ++i) {
    sample = sample * 6364136223846793005ULL + 1;
    const std::uint64_t root = attitude_norm_root(sample);
    CHECK(root * root <= sample);
    CHECK(root == 0xffffffffULL || (root + 1) * (root + 1) > sample);
  }
}

void optional_inputs_preserve_raw_stop_and_event_history() {
  BodyControl body;
  body.sample_optional_inputs(7, false, true, false);
  CHECK(body.state().reed_active && body.state().reed_events == 0);
  body.sample_optional_inputs(5, false, false, false, true);
  CHECK(!body.state().reed_active && body.state().reed_events == 0);
  body.sample_optional_inputs(7, false, true, false, true);
  CHECK(body.state().reed_active && body.state().reed_events == 0);
  body.sample_optional_inputs(7, false, false, false, true);
  CHECK(!body.state().reed_active);
  body.sample_optional_inputs(7, false, true, false, true);
  body.sample_optional_inputs(7, false, true, false, true);
  CHECK(body.state().reed_events == 1);
  body.sample_optional_inputs(7, false, true, true);
  body.sample_optional_inputs(7, false, true, true);
  CHECK(!body.state().pir_active && body.state().pir_events == 0);
  body.sample_optional_inputs(7, false, true, true);
  CHECK(body.state().pir_active && body.state().pir_events == 1);
  CHECK(send(body, "arm", 10) == "OK arm");
  CHECK(send(body, "drive 20 20", 10).find("OK drive") == 0);
  body.sample_optional_inputs(7, true, true, true, true);
  CHECK(body.state().bumper_raw && !body.state().armed);
  CHECK(body.state().left == 0 && body.state().right == 0);
  CHECK(!body.state().bumper_active && body.state().bumper_events == 0);
  CHECK(body.state().reed_events == 1 && body.state().pir_events == 1);

  BodyControl transitions;
  transitions.sample_optional_inputs(7, false, false, false, true);
  transitions.sample_optional_inputs(7, true, false, false, true);
  transitions.sample_optional_inputs(7, true, false, false, true);
  // Disable reed on the exact sample that qualifies bumper and PIR edges.
  transitions.sample_optional_inputs(5, true, true, true, true);
  CHECK(transitions.state().bumper_events == 1);
  CHECK(transitions.state().pir_events == 1);
  CHECK(transitions.state().reed_events == 0);
  // An already-held reed on recovery is a baseline, not an arrival.
  transitions.sample_optional_inputs(7, false, true, false, true);
  CHECK(transitions.state().reed_active);
  CHECK(transitions.state().reed_events == 0);
  // An independently enabled reed still counts while PIR is unavailable.
  transitions.sample_optional_inputs(3, false, false, true, true);
  transitions.sample_optional_inputs(3, false, true, true, true);
  CHECK(transitions.state().reed_events == 1);
  CHECK(transitions.state().pir_events == 1);
  transitions.sample_optional_inputs(7, false, true, true, true);
  CHECK(transitions.state().pir_active);
  CHECK(transitions.state().pir_events == 1);
  // A full outage preserves nonzero historical counters for the host.
  transitions.sample_optional_inputs(0, true, true, true, true);
  CHECK(transitions.state().extra_mask == 0);
  transitions.sample_optional_inputs(7, true, true, true, true);
  CHECK(transitions.state().bumper_events == 1);
  CHECK(transitions.state().reed_events == 1);
  CHECK(transitions.state().pir_events == 1);
}

void disarmed_boot() {
  BodyControl body;
  CHECK(!body.state().armed);
  CHECK(!body.state().servos_attached);
  CHECK(body.state().left == 0 && body.state().right == 0);
  for (const char* command : {"drive 10 10", "lift 120", "grip 60", "keepalive"})
    CHECK(send(body, command, 100).find("disarmed") != std::string::npos);
  CHECK(!body.state().servos_attached);
  CHECK(send(body, "stop", 100) == "OK stop");
  CHECK(!body.state().armed);
}

void arm_clears_old_motion() {
  BodyControl body;
  CHECK(send(body, "arm", 10) == "OK arm");
  CHECK(body.state().servos_attached);
  send(body, "drive 20 -20", 10);
  send(body, "lift 120", 10);
  body.tick(110);
  const int position = body.state().lift;
  CHECK(position == 95);
  send(body, "arm", 110);
  CHECK(body.state().left == 0 && body.state().right == 0);
  CHECK(body.state().lift_target == position);
  body.tick(310);
  CHECK(body.state().lift == position);
}

void drive_limits() {
  BodyControl body;
  send(body, "arm", 0);
  CHECK(send(body, "drive 100 -100 250", 0) == "OK drive left=40 right=-40 ms=250");
  CHECK(body.state().left == 40 && body.state().right == -40);
  CHECK(send(body, "drive -12 8 1", 0) == "OK drive left=-12 right=8 ms=1");
  CHECK(body.state().left == -12 && body.state().right == 8);
  send(body, "drive 0 0", 0);
  CHECK(body.state().left == 0 && body.state().right == 0);
}

void drive_duration() {
  BodyControl body;
  send(body, "arm", 0);
  send(body, "drive 20 20", 10);
  body.tick(259);
  CHECK(body.state().left == 20);
  CHECK(body.drive_remaining(259) == 1);
  body.tick(260);
  CHECK(body.state().left == 0 && body.state().right == 0);
  CHECK(body.state().armed);
  send(body, "drive 20 20 1", 260);
  body.tick(261);
  CHECK(body.state().left == 0);
}

void overlapping_drive_replaces_pending_pulse() {
  for (const std::uint32_t start : {0U, std::numeric_limits<std::uint32_t>::max() - 49U}) {
    BodyControl body;
    CHECK(send(body, "arm", start) == "OK arm");
    for (const std::uint32_t offset : {0U, 25U, 50U, 75U}) {
      CHECK(send(body, "drive 20 20 250", start + offset) ==
            "OK drive left=20 right=20 ms=250");
      CHECK(body.drive_remaining(start + offset) == 250);
    }
    CHECK(send(body, "keepalive", start + 175U) == "OK keepalive");
    body.tick(start + 324U);
    CHECK(body.state().left == 20 && body.state().right == 20);
    CHECK(body.drive_remaining(start + 324U) == 1);
    body.tick(start + 325U);
    CHECK(body.state().armed);
    CHECK(body.state().left == 0 && body.state().right == 0);
    CHECK(body.drive_remaining(start + 325U) == 0);

    CHECK(send(body, "drive 20 20 250", start + 330U) ==
          "OK drive left=20 right=20 ms=250");
    CHECK(send(body, "drive 10 10 1", start + 380U) ==
          "OK drive left=10 right=10 ms=1");
    CHECK(body.drive_remaining(start + 380U) == 1);
    body.tick(start + 381U);
    CHECK(body.state().left == 0 && body.state().right == 0);
    CHECK(body.drive_remaining(start + 381U) == 0);
  }
}

void keepalive_does_not_extend_drive() {
  BodyControl body;
  send(body, "arm", 0);
  send(body, "drive 20 20 150", 0);
  CHECK(send(body, "keepalive", 149) == "OK keepalive");
  body.tick(150);
  CHECK(body.state().left == 0);
  CHECK(body.watchdog_remaining(150) == 499);
  body.tick(649);
  CHECK(!body.state().armed);
}

void invalid_does_not_renew() {
  BodyControl body;
  send(body, "arm", 0);
  CHECK(send(body, "keepalive extra", 400).find("ERR") == 0);
  for (const char* command : {"drive 20 20 251", "drive 20 20 5000",
                             "drive 20 20 -1", "drive nan 20 250",
                             "drive 20 nan 250"}) {
    CHECK(send(body, command, 499).find("ERR") == 0);
    CHECK(body.watchdog_remaining(499) == 1);
    CHECK(body.drive_remaining(499) == 0);
    CHECK(body.state().left == 0 && body.state().right == 0);
  }
  body.tick(500);
  CHECK(!body.state().armed);
  CHECK(send(body, "drive 20 20", 500) == "ERR drive disarmed");
}

void rejected_grip_does_not_renew_watchdog() {
  BodyControl body;
  body.require_grip_feedback(true);
  CHECK(send(body, "arm", 0) == "OK arm");
  // Parsed but rejected by the actual jaw feedback gate, not the parser.
  CHECK(send(body, "grip 60", 499) == "ERR grip force_missing_or_stale");
  CHECK(body.watchdog_remaining(499) == 1);
  body.tick(500);
  CHECK(!body.state().armed);
  CHECK(send(body, "grip 60", 500) == "ERR grip disarmed");

  BodyControl accepted;
  accepted.require_grip_feedback(true);
  CHECK(send(accepted, "arm", 0) == "OK arm");
  CHECK(send(accepted, "keepalive", 499) == "OK keepalive");
  CHECK(accepted.watchdog_remaining(499) == 500);
  accepted.tick(500);
  CHECK(accepted.state().armed);
  accepted.tick(999);
  CHECK(!accepted.state().armed);
}

void queries_do_not_renew() {
  BodyControl body;
  send(body, "arm", 0);
  CHECK(send(body, "ping", 300) == "OK ping");
  CHECK(send(body, "status", 499).find("\"watchdog_ms\":1") != std::string::npos);
  CHECK(send(body, "status", 500).find("\"armed\":false") != std::string::npos);
  CHECK(!body.state().armed);
}

void smooth_servos() {
  BodyControl body;
  send(body, "arm", 0);
  CHECK(send(body, "lift 120", 0) == "OK lift angle=120");
  CHECK(send(body, "grip 60", 0) == "OK grip angle=60");
  CHECK(body.state().lift == 90 && body.state().grip == 90);
  body.tick(19);
  CHECK(body.state().lift == 90);
  body.tick(20);
  CHECK(body.state().lift == 91 && body.state().grip == 89);
  body.tick(200);
  CHECK(body.state().lift == 100 && body.state().grip == 80);
  CHECK(body.state().lift >= 60 && body.state().lift <= 120);
}

void keepalive_extends_servo_lease() {
  BodyControl body;
  send(body, "arm", 0);
  send(body, "lift 120", 0);
  send(body, "grip 60", 0);
  send(body, "keepalive", 400);
  body.tick(600);
  CHECK(body.state().lift == 120 && body.state().grip == 60);
  CHECK(body.state().armed);
  body.tick(899);
  CHECK(body.state().armed);
  body.tick(900);
  CHECK(!body.state().armed);
}

void stop_freezes_servos() {
  BodyControl body;
  send(body, "arm", 0);
  send(body, "lift 120", 0);
  send(body, "drive 20 20", 0);
  CHECK(send(body, "stop", 100) == "OK stop");
  CHECK(body.state().left == 0 && body.state().right == 0);
  CHECK(body.state().lift == 95 && body.state().lift_target == 95);
  body.tick(400);
  CHECK(body.state().lift == 95);
  CHECK(body.state().armed && body.state().servos_attached);
  CHECK(send(body, "stop", 400) == "OK stop");
}

void explicit_disarm_detaches() {
  BodyControl body;
  send(body, "arm", 0);
  send(body, "grip 60", 0);
  CHECK(send(body, "disarm", 100) == "OK disarm");
  CHECK(!body.state().armed && !body.state().servos_attached);
  CHECK(body.state().grip == 85 && body.state().grip_target == 85);
  body.tick(1000);
  CHECK(body.state().grip == 85);
  send(body, "arm", 1000);
  body.tick(1100);
  CHECK(body.state().grip == 85);
}

void watchdog_holds_servos() {
  BodyControl body;
  send(body, "arm", 0);
  send(body, "lift 120", 0);
  send(body, "grip 60", 0);
  body.tick(499);
  const int lift = body.state().lift;
  const int grip = body.state().grip;
  body.tick(500);
  CHECK(!body.state().armed);
  CHECK(body.state().servos_attached);
  CHECK(body.state().lift == lift && body.state().grip == grip);
  CHECK(body.state().lift_target == lift && body.state().grip_target == grip);
  body.tick(800);
  CHECK(body.state().lift == lift && body.state().grip == grip);
  CHECK(send(body, "keepalive", 800) == "ERR keepalive disarmed");
  send(body, "arm", 800);
  body.tick(900);
  CHECK(body.state().lift == lift && body.state().grip == grip);
  send(body, "disarm", 900);
  CHECK(!body.state().servos_attached);
}

void rollover_timers() {
  BodyControl body;
  const std::uint32_t start = std::numeric_limits<std::uint32_t>::max() - 99;
  send(body, "arm", start);
  send(body, "drive 30 30 250", start);
  send(body, "lift 120", start);
  body.tick(start + 100U);
  CHECK(body.state().left == 30 && body.state().lift == 95);
  body.tick(start + 249U);
  CHECK(body.state().left == 30 && body.drive_remaining(start + 249U) == 1);
  body.tick(start + 250U);
  CHECK(body.state().left == 0 && body.state().armed);
  body.tick(start + 499U);
  CHECK(body.state().armed && body.watchdog_remaining(start + 499U) == 1);
  body.tick(start + 500U);
  CHECK(!body.state().armed && body.state().servos_attached);
}

void tokenizer_failure_contract() {
  using desk_robot::body_command::tokenize;
  char buffer[96]{};
  char* tokens[5]{};
  std::size_t count = 99;
  auto expect_error = [&](const char* line, std::size_t size, const char* expected) {
    count = 99;
    const auto* error = tokenize(line, size, buffer, tokens, count);
    CHECK(error && std::strcmp(error, expected) == 0);
    CHECK(count == 0);
  };
  expect_error(nullptr, 0, "ERR input empty");
  expect_error(nullptr, 1, "ERR input invalid_buffer");
  expect_error(nullptr, 96, "ERR input line_too_long");
  expect_error("a b c d e f", 11, "ERR input trailing_tokens");
  expect_error("stop\0extra", 10, "ERR input invalid_ascii");
  expect_error(" \t", 2, "ERR input invalid_ascii");
  std::string too_long(96, ' ');
  expect_error(too_long.data(), too_long.size(), "ERR input line_too_long");
  std::string max_line = "ping" + std::string(91, ' ');
  CHECK(!tokenize(max_line.data(), max_line.size(), buffer, tokens, count));
  CHECK(count == 1 && std::strcmp(tokens[0], "ping") == 0);
  CHECK(!tokenize("a b c d e", 9, buffer, tokens, count));
  CHECK(count == 5 && std::strcmp(tokens[4], "e") == 0);
}

void strict_integer_parser() {
  BodyControl body;
  send(body, "arm", 0);
  for (const char* value : {"NaN", "nan", "inf", "-inf", "1.0", "1e2", "--1",
                            "-", "+1", "99999999999999999999999999", "0x10", "12x"}) {
    CHECK(send(body, std::string("drive ") + value + " 10", 0).find("ERR") == 0);
    CHECK(send(body, std::string("lift ") + value, 0).find("ERR") == 0);
    CHECK(body.state().left == 0 && body.state().lift_target == 90);
  }
}

void tokenizer_storage_boundaries() {
  using desk_robot::body_command::tokenize;
  char buffer[96]{};
  char* tokens[5]{};
  std::size_t count = 0;
  const auto expect_error = [&](const char* line, std::size_t size,
                                const char* expected) {
    count = 5;
    const auto* error = tokenize(line, size, buffer, tokens, count);
    CHECK(error != nullptr && std::strcmp(error, expected) == 0);
    CHECK(count == 0);
  };
  // The declared byte span, not a C-string terminator, owns the frame.
  const char raw[] = {'p', 'i', 'n', 'g', '\0'};
  for (unsigned cycle = 0; cycle < 32; ++cycle) {
    expect_error(nullptr, 0, "ERR input empty");
    expect_error(nullptr, 1, "ERR input invalid_buffer");
    expect_error(nullptr, std::numeric_limits<std::size_t>::max(),
                 "ERR input line_too_long");
    expect_error(raw, 0, "ERR input empty");
    expect_error(raw, sizeof(raw), "ERR input invalid_ascii");
    CHECK(!tokenize(raw, sizeof(raw) - 1, buffer, tokens, count));
    CHECK(count == 1 && std::strcmp(tokens[0], "ping") == 0);
    const char printable[] = {'!', '~'};
    CHECK(!tokenize(printable, sizeof(printable), buffer, tokens, count));
    CHECK(count == 1 && std::strcmp(tokens[0], "!~") == 0);
    const char del[] = {127};
    expect_error(del, sizeof(del), "ERR input invalid_ascii");
    const std::string max_token(95, '~');
    CHECK(!tokenize(max_token.data(), max_token.size(), buffer, tokens, count));
    CHECK(count == 1 && tokens[0] == buffer && buffer[95] == '\0');
    CHECK(std::memcmp(buffer, max_token.data(), max_token.size()) == 0);
    const std::string oversized(96, '~');
    expect_error(oversized.data(), oversized.size(), "ERR input line_too_long");
    CHECK(!tokenize("a b c d e  ", 11, buffer, tokens, count));
    CHECK(count == 5 && std::strcmp(tokens[4], "e") == 0);
    expect_error("a b c d e f", 11, "ERR input trailing_tokens");
  }
}

void malformed_atomicity() {
  BodyControl body;
  send(body, "arm", 0);
  CHECK(send(body, "  drive 12 -8 250  ", 0) == "OK drive left=12 right=-8 ms=250");
  CHECK(send(body, "ping" + std::string(91, ' '), 0) == "OK ping");
  const std::pair<std::string, const char*> wire_errors[] = {
      {std::string(96, ' '), "ERR input line_too_long"},
      {std::string(96, '\0'), "ERR input line_too_long"},
      {std::string("stop\0", 5), "ERR input invalid_ascii"},
      {"stop\t", "ERR input invalid_ascii"},
      {"drive 1 2 3 4", "ERR drive bad_arguments"},
      {"drive 1 2 3 4 5", "ERR input trailing_tokens"},
      {"   ", "ERR input empty"},
  };
  for (const auto& item : wire_errors) {
    CHECK(send(body, item.first, 0) == item.second);
    CHECK(body.state().left == 12 && body.state().right == -8);
    CHECK(body.state().armed);
  }
  for (const char* command : {"drive 10 20 251", "drive 101 20", "drive 0 -101",
                             "drive 0 0 0", "drive 0 0 -1", "drive 0 0 1 extra",
                             "drive 0", "drive", "drive 10 10 20 30 40",
                             "lift 59", "grip 121", "grip 60 extra", "arm extra",
                             "disarm extra", "stop extra", "motor 0 fwd 255",
                             "forward 100", "DRIVE 10 10", "", "   "}) {
    CHECK(send(body, command, 0).find("ERR") == 0);
    CHECK(body.state().left == 12 && body.state().right == -8);
    CHECK(body.state().lift_target == 90 && body.state().grip_target == 90);
  }
}

// Exercise every forbidden byte at every position in an otherwise valid
// command. The parser and the actual serial receiver must both reject it,
// without extending an existing control lease or changing actuator targets.
void exhaustive_malformed_drive() {
  BodyControl body;
  LineReceiver receiver;
  CHECK(send(body, "arm", 0) == "OK arm");
  CHECK(send(body, "drive 12 -8 250", 0) == "OK drive left=12 right=-8 ms=250");
  auto unchanged = [&]() {
    CHECK(body.state().armed);
    CHECK(body.state().left == 12 && body.state().right == -8);
    CHECK(body.state().lift_target == 90 && body.state().grip_target == 90);
    CHECK(body.drive_remaining(1) == 249);
    CHECK(body.watchdog_remaining(1) == 499);
  };
  const std::string valid = "drive 12 -8 250";
  for (unsigned byte = 0; byte < 256; ++byte) {
    if (byte >= 32 && byte <= 126) continue;
    for (std::size_t pos = 0; pos <= valid.size(); ++pos) {
      auto malformed = valid;
      malformed.insert(pos, 1, static_cast<char>(byte));
      CHECK(send(body, malformed, 1) == "ERR input invalid_ascii");
      unchanged();
      // LF is a frame delimiter; CR immediately before LF is legal.
      if (byte == 10 || (byte == 13 && pos == valid.size())) continue;
      const auto replies = frame(body, receiver, malformed + "\n", 1);
      CHECK(replies.size() == 1 && replies[0] == "ERR input invalid_ascii");
      unchanged();
    }
  }
  for (const char* value : {"NaN", "nan", "Inf", "-inf", "1e2", "1.0",
                            "+1", "2147483648", "-2147483649"}) {
    const std::string invalid(value);
    for (const auto& command : {"drive " + invalid + " 8 250",
                                "drive 12 " + invalid + " 250",
                                "drive 12 8 " + invalid,
                                "lift " + invalid, "grip " + invalid}) {
      CHECK(send(body, command, 1).find("ERR") == 0);
      const auto replies = frame(body, receiver, command + "\n", 1);
      CHECK(replies.size() == 1 && replies[0].find("ERR") == 0);
      unchanged();
    }
  }
  // Small output buffers must return an explicit error, not partial JSON
  // that could be mistaken for a complete sensor observation.
  for (const char* command : {"status", "aux", "ir", "optics"}) {
    char storage[66];
    std::memset(storage, 'X', sizeof(storage));
    body.execute(command, std::strlen(command), 1, storage + 1, 64);
    CHECK(storage[0] == 'X' && storage[65] == 'X');
    CHECK(std::memchr(storage + 1, '\0', 64) != nullptr);
    CHECK(std::string(storage + 1) == std::string("ERR ") + command +
          " response_too_long");
    std::memset(storage, 'X', sizeof(storage));
    body.execute(command, std::strlen(command), 1, storage + 1, 1);
    CHECK(storage[0] == 'X' && storage[1] == '\0' && storage[2] == 'X');
    unchanged();
  }
  char short_reply[9];
  std::memset(short_reply, 'X', sizeof(short_reply));
  body.execute("ping", 4, 1, short_reply, 8);
  CHECK(std::string(short_reply) == "OK ping" && short_reply[8] == 'X');
  body.execute("ping", 4, 1, short_reply, 7);
  CHECK(short_reply[0] == '\0' && short_reply[8] == 'X');
  CHECK(frame(body, receiver, "ping\n", 1).at(0) == "OK ping");
  unchanged();
  body.tick(250);
  CHECK(body.state().left == 0 && body.state().right == 0);
  body.tick(500);
  CHECK(!body.state().armed);
}

void overlong_frame_recovery() {
  BodyControl body;
  LineReceiver receiver;
  auto replies = frame(body, receiver, std::string(100, 'x') + "arm\r\n", 0);
  CHECK(replies.size() == 1 && replies[0] == "ERR input line_too_long");
  CHECK(!body.state().armed);
  replies = frame(body, receiver, "arm\r\n", 0);
  CHECK(replies.size() == 1 && replies[0] == "OK arm");
  send(body, "disarm", 0);
  CHECK(frame(body, receiver, "ping" + std::string(91, ' ') + "\n", 0)[0] == "OK ping");
  CHECK(frame(body, receiver, "arm" + std::string(93, ' ') + "\n", 0)[0] ==
        "ERR input line_too_long");
  CHECK(!body.state().armed);
}

void serial_fragmented_boundaries() {
  BodyControl body;
  LineReceiver receiver;
  std::uint32_t now = 0;
  const auto expect_frame = [&](const std::string& bytes, const char* expected) {
    char reply[desk_robot::kReplyCapacity] = "pending";
    for (std::size_t i = 0; i < bytes.size(); ++i) {
      const bool completed = receiver.feed(bytes[i], now++, body, reply, sizeof(reply));
      CHECK(completed == (i + 1 == bytes.size()));
      if (!completed) CHECK(std::strcmp(reply, "pending") == 0);
    }
    CHECK(std::strcmp(reply, expected) == 0);
    CHECK(!body.state().armed);
  };
  const auto max_line = "ping" + std::string(desk_robot::kMaxLineLength - 4, ' ');
  // Reuse the same receiver throughout: every LF must clear all framing state.
  expect_frame(max_line + "\r\n", "OK ping");
  expect_frame(max_line + " \r\n", "ERR input line_too_long");
  expect_frame("ping\n", "OK ping");
  expect_frame(max_line + "\n", "OK ping");
  expect_frame(std::string(2 * desk_robot::kMaxLineLength, ' ') + "ping\n",
               "ERR input line_too_long");
  expect_frame("\r\n", "ERR input empty");
  expect_frame("ping\r\n", "OK ping");
  expect_frame(std::string("pi\0ng\n", 6), "ERR input invalid_ascii");
  expect_frame(std::string("ping\0\r\n", 7), "ERR input invalid_ascii");
  expect_frame("ping\n", "OK ping");
  expect_frame("ping\r\r\n", "ERR input invalid_ascii");
  expect_frame("\n", "ERR input empty");
  expect_frame("ping\r\n", "OK ping");
}

void framing() {
  BodyControl body;
  LineReceiver receiver;
  CHECK(frame(body, receiver, "arm\r", 0).empty());
  CHECK(!body.state().armed);
  CHECK(frame(body, receiver, "\n", 0)[0] == "OK arm");
  CHECK(frame(body, receiver, "disarm\n", 0)[0] == "OK disarm");
  for (const std::string& bytes : {std::string("ar\rm\n"), std::string("arm\r\r\n"),
                                  std::string("arm\0\n", 5), std::string("arm\x80\n", 5),
                                  std::string("arm\t\n")}) {
    auto replies = frame(body, receiver, bytes, 0);
    CHECK(replies.size() == 1 && replies[0] == "ERR input invalid_ascii");
    CHECK(!body.state().armed);
  }
  CHECK(frame(body, receiver, "arm\nstop\nstatus\n", 0).size() == 3);
  serial_fragmented_boundaries();
}

void serial_idle_frame_timeout() {
  BodyControl body;
  LineReceiver local_usb(true);
  // A prior operator's incomplete prefix must never turn the next
  // independent "arm" into a privileged local USB "rearm" command.
  CHECK(frame(body, local_usb, "re", 100).empty());
  const auto stale = frame(body, local_usb, "arm\n", 100 + desk_robot::kWatchdogMs);
  CHECK(stale.size() == 1 && stale[0] == "ERR input interbyte_timeout");
  CHECK(!body.state().armed);
  CHECK(frame(body, local_usb, "arm\n", 601)[0] == "OK arm");
  CHECK(frame(body, local_usb, "disarm\n", 601)[0] == "OK disarm");

  // Both a continued command within the budget and an ordinary new line
  // remain valid, preserving normal UART fragmentation behavior.
  LineReceiver remote;
  CHECK(frame(body, remote, "ar", 1000).empty());
  CHECK(frame(body, remote, "m\n", 1000 + desk_robot::kWatchdogMs - 1)[0] ==
        "OK arm");
  CHECK(frame(body, remote, "disarm\n", 1500)[0] == "OK disarm");

  // CR before LF is still part of the unfinished frame; the timeout
  // cannot authorize a command merely because LF arrives much later.
  CHECK(frame(body, remote, "arm\r", 1600).empty());
  CHECK(frame(body, remote, "\n", 1600 + desk_robot::kWatchdogMs)[0] ==
        "ERR input interbyte_timeout");
  CHECK(!body.state().armed);

  // The serial acquisition clock is uint32 and legitimately wraps.
  const std::uint32_t before_wrap = UINT32_MAX - 15U;
  CHECK(frame(body, remote, "ar", before_wrap).empty());
  CHECK(frame(body, remote, "m\n", before_wrap + desk_robot::kWatchdogMs)[0] ==
        "ERR input interbyte_timeout");
  CHECK(frame(body, remote, "arm\n", before_wrap + desk_robot::kWatchdogMs)[0] ==
        "OK arm");
}

void serial_total_frame_timeout() {
  for (const std::uint32_t start : {100U, UINT32_MAX - 250U}) {
    BodyControl body;
    LineReceiver remote;
    LineReceiver local_usb(true);
    // Every adjacent gap is below the idle limit, but the whole command
    // crosses it. No stale ARM or privileged local REARM may execute.
    CHECK(frame(body, remote, "a", start).empty());
    CHECK(frame(body, remote, "r", start + 300U).empty());
    CHECK(frame(body, remote, "m\n", start + 500U)[0] ==
          "ERR input frame_timeout");
    CHECK(!body.state().armed && !body.state().servos_attached);
    CHECK(frame(body, local_usb, "re", start + 501U).empty());
    CHECK(frame(body, local_usb, "ar", start + 801U).empty());
    CHECK(frame(body, local_usb, "m\r", start + 1000U).empty());
    CHECK(frame(body, local_usb, "\n", start + 1001U)[0] ==
          "ERR input frame_timeout");
    CHECK(!body.state().armed && !body.state().servos_attached);
    // Discard through the newline, not the next independent valid command.
    CHECK(frame(body, remote, "ar", start + 1002U).empty());
    CHECK(frame(body, remote, "m\n", start + 1501U)[0] == "OK arm");
    CHECK(frame(body, remote, "disarm\n", start + 1501U)[0] == "OK disarm");
  }
}

void serial_rejection_recovery_boundaries() {
  for (const std::uint32_t start : {100U, UINT32_MAX - 250U}) {
    for (const bool local : {false, true}) {
      BodyControl body;
      LineReceiver receiver(local);
      const auto expect = [&](const std::string& bytes, std::uint32_t now,
                              const char* reply) {
        const auto replies = frame(body, receiver, bytes, now);
        CHECK(replies.size() == 1 && replies[0] == reply);
      };
      for (const std::uint32_t age : {499U, 500U, 501U}) {
        const auto now = start + (age - 499U) * 1000U;
        // LF is itself subject to the idle deadline, even after invalid data.
        CHECK(frame(body, receiver, std::string("p\0", 2), now).empty());
        expect("\n", now + age, age < 500U ? "ERR input invalid_ascii" :
                                             "ERR input interbyte_timeout");
        expect("\n", now + age, "ERR input empty");
        expect("ping\n", now + age, "OK ping");
      }
      for (const std::uint32_t age : {499U, 500U, 501U}) {
        const auto now = start + 3000U + (age - 499U) * 1000U;
        // A recent final fragment cannot extend the total frame lifetime.
        CHECK(frame(body, receiver, "p", now).empty());
        CHECK(frame(body, receiver, "ing", now + 250U).empty());
        expect("\n", now + age, age < 500U ? "OK ping" :
                                             "ERR input frame_timeout");
        expect("\r\n", now + age, "ERR input empty");
        expect("ping\n", now + age, "OK ping");
      }
    }
  }
}

void independent_receivers() {
  BodyControl body;
  LineReceiver usb;
  LineReceiver head;
  frame(body, usb, "ar", 0);
  CHECK(frame(body, head, "m\n", 0)[0] == "ERR input unknown_command");
  CHECK(!body.state().armed);
  CHECK(frame(body, usb, "m\n", 0)[0] == "OK arm");
}

void status_honesty() {
  BodyControl body;
  send(body, "arm", 0);
  send(body, "lift 120", 0);
  const auto status = send(body, "status", 100);
  CHECK(status.front() == '{' && status.back() == '}');
  CHECK(status.find("\"lift\":95") != std::string::npos);
  CHECK(status.find("\"lift_target\":120") != std::string::npos);
  CHECK(status.find("\"position_source\":\"commanded\"") != std::string::npos);
  CHECK(status.find("\"watchdog_ms\":400") != std::string::npos);
  const auto after = send(body, "status", 500);
  CHECK(after.find("\"armed\":false") != std::string::npos);
  CHECK(after.find("\"attached\":true") != std::string::npos);
}

void guarded_head_timeout_cannot_rearm_from_reconnected_uart() {
  desk_robot::CliffConfig calibration{};
  calibration.calibrated = true;
  calibration.freshness_ms = 100;
  calibration.front_obstacle_mm = 30;
  calibration.front_max_mm = 1000;
  for (auto& floor : calibration.floor) {
    floor.min_mm = 40;
    floor.max_mm = 60;
  }
  for (const auto profile : {
           desk_robot::BodyProfile::StepperGuarded,
           desk_robot::BodyProfile::DcGuarded,
       }) {
    desk_robot::CliffGuard guard;
    CHECK(guard.configure(calibration));
    auto refresh = [&](std::uint32_t now) {
      for (std::uint8_t i = 0; i < 5; ++i)
        guard.sample(i, i < 4 ? 50 : 200, true, now);
    };
    refresh(0);
    BodyControl body(profile, &guard);
    auto usb = [&](const std::string& line, std::uint32_t now) {
      char reply[desk_robot::kReplyCapacity]{};
      body.execute(line.data(), line.size(), now, reply, sizeof(reply), true);
      return std::string(reply);
    };
    CHECK(usb("rearm", 0) == "OK rearm");
    CHECK(send(body, "arm", 0) == "OK arm");
    CHECK(send(body, "drive 20 20 250", 0) ==
          "OK drive left=20 right=20 ms=250");
    CHECK(body.watchdog_remaining(0) == 200);
    for (const std::uint32_t now : {50U, 100U, 150U, 199U}) {
      refresh(now); // The cliff guard does not expire first.
      body.tick(now);
      CHECK(body.state().armed && body.state().left == 20);
    }
    CHECK(body.watchdog_remaining(199) == 1);
    CHECK(send(body, "status", 199).find("\"watchdog_ms\":1") !=
          std::string::npos);
    refresh(200);
    // A late keepalive cannot restore expired motion or avoid the latch.
    CHECK(send(body, "keepalive", 200) == "ERR keepalive disarmed");
    CHECK(!body.state().armed && body.state().servos_attached);
    CHECK(body.state().left == 0 && body.state().right == 0);
    for (std::uint32_t now = 250; now <= 500; now += 50) {
      refresh(now);
      body.tick(now);
      CHECK(!body.state().armed);
    }
    const auto status = send(body, "status", 500);
    CHECK(status.find("\"fault\":\"command_timeout_latched\"") !=
          std::string::npos);
    CHECK(status.find("\"ready\":false") != std::string::npos);

    // Head bytes are real framed commands; they cannot borrow local USB
    // rearm authority merely because the bus and floor are now healthy.
    LineReceiver remote;
    refresh(501);
    const auto replies = frame(
        body, remote, "arm\ndrive 20 20 100\n", 501);
    CHECK(replies.size() == 2);
    CHECK(replies[0] == "ERR arm command_timeout_latched");
    CHECK(replies[1] == "ERR drive disarmed");
    CHECK(send(body, "arm", 501) == "ERR arm command_timeout_latched");
    CHECK(send(body, "rearm", 501) == "ERR rearm local_only");

    refresh(502);
    CHECK(usb("rearm", 502) == "OK rearm");
    CHECK(!body.state().armed);
    CHECK(body.state().left == 0 && body.state().right == 0);
    CHECK(send(body, "arm", 502) == "OK arm");
    CHECK(body.state().left == 0);
    CHECK(send(body, "drive 20 20 250", 502) ==
          "OK drive left=20 right=20 ms=250");
    for (const std::uint32_t now : {552U, 602U, 652U, 702U, 751U}) {
      refresh(now);
      if (now == 602U)
        CHECK(send(body, "keepalive", now) == "OK keepalive");
      body.tick(now);
      CHECK(body.state().armed && body.state().left == 20);
    }
    refresh(752);
    body.tick(752); // original drive duration expires, not extended by keepalive
    CHECK(body.state().armed && body.state().left == 0 &&
          body.state().right == 0);
    CHECK(body.watchdog_remaining(752) == 350);
  }
}

// Exercise the actual guarded controller, not an invented linear docking
// enum. Dock GPIO is only a motion veto; CHG is not proof of charging.
// Enumerate all three-event suffixes from boot, idle, moving, docked and
// CPU-fault prefixes, independently checking authority and actuator state.
void guarded_transition_sequences() {
  enum Event {
    Arm, Drive, Stop, Halt, Disarm, LeftSeat, RightSeat, InputGood,
    ChargeIndicated, Undock, CpuFault, LocalRearm, RemoteRearm,
    UnknownCommand, EventCount
  };
  desk_robot::CliffConfig calibration{};
  calibration.calibrated = true;
  calibration.freshness_ms = 100;
  calibration.front_obstacle_mm = 30;
  calibration.front_max_mm = 1000;
  for (auto& floor : calibration.floor) {
    floor.min_mm = 40;
    floor.max_mm = 60;
  }
  for (const auto profile : {desk_robot::BodyProfile::StepperGuarded,
                             desk_robot::BodyProfile::DcGuarded}) {
    for (int prefix = 0; prefix < 5; ++prefix) {
      for (int a = 0; a < EventCount; ++a) {
        for (int b = 0; b < EventCount; ++b) {
          for (int c = 0; c < EventCount; ++c) {
            desk_robot::CliffGuard guard;
            CHECK(guard.configure(calibration));
            BodyControl body(profile, &guard);
            body.require_dock_monitor(true);
            LineReceiver local(true), remote(false);
            std::uint32_t now = 0;
            bool armed = false, attached = false, moving = false;
            bool latched = true;  // initial cliff sweep requires local rearm
            unsigned dock_pins = 0;
            auto apply = [&](Event event) {
              ++now;
              if (event == LeftSeat) dock_pins = 1U;
              if (event == RightSeat) dock_pins = 2U;
              if (event == InputGood) dock_pins = 4U;
              if (event == ChargeIndicated) dock_pins = 8U;
              if (event == Undock) dock_pins = 0U;
              for (std::uint8_t i = 0; i < 5; ++i)
                guard.sample(i, i < 4 ? 50 : 200, true, now);
              desk_robot::AccessoryReadings readings{};
              readings.dock.present = readings.dock.valid = true;
              readings.dock.sample_seq = readings.dock.at_ms = now;
              readings.dock.left_seated = (dock_pins & 1U) != 0;
              readings.dock.right_seated = (dock_pins & 2U) != 0;
              readings.dock.input_good = (dock_pins & 4U) != 0;
              readings.dock.charge_indicated = (dock_pins & 8U) != 0;
              body.set_accessories(readings, now);
              if (dock_pins != 0) armed = moving = false;
              switch (event) {
                case Arm: {
                  const bool allowed = !latched && dock_pins == 0;
                  CHECK((send(body, "arm", now) == "OK arm") == allowed);
                  if (allowed) {
                    armed = attached = true;
                    moving = false;
                  }
                  break;
                }
                case Drive:
                  CHECK((send(body, "drive 20 20 250", now) ==
                         "OK drive left=20 right=20 ms=250") == armed);
                  moving = armed;
                  break;
                case Stop:
                  CHECK(send(body, "stop", now) == "OK stop");
                  moving = false;
                  break;
                case Halt:
                  CHECK(send(body, "halt", now) == "OK halt");
                  armed = moving = false;
                  break;
                case Disarm:
                  CHECK(send(body, "disarm", now) == "OK disarm");
                  armed = attached = moving = false;
                  break;
                case CpuFault:
                  body.motor_watchdog_trip();
                  armed = moving = false;
                  latched = true;
                  break;
                case LocalRearm: {
                  const auto replies = frame(body, local, "rearm\n", now);
                  CHECK(replies.size() == 1);
                  CHECK((replies[0] == "OK rearm") == (dock_pins == 0));
                  armed = moving = false;
                  if (dock_pins == 0) latched = false;
                  break;
                }
                case RemoteRearm: {
                  const auto replies = frame(body, remote, "rearm\n", now);
                  CHECK(replies.size() == 1);
                  CHECK(replies[0] == "ERR rearm local_only");
                  break;
                }
                case UnknownCommand:
                  CHECK(send(body, "charging", now) ==
                        "ERR input unknown_command");
                  break;
                case LeftSeat:
                case RightSeat:
                case InputGood:
                case ChargeIndicated:
                case Undock:
                  break;
                case EventCount:
                  CHECK(false);
                  break;
              }
              body.tick(now);
              const auto& state = body.state();
              CHECK(state.armed == armed);
              CHECK(state.servos_attached == attached);
              CHECK(state.left == (moving ? 20 : 0));
              CHECK(state.right == (moving ? 20 : 0));
              if (!armed) {
                CHECK(body.watchdog_remaining(now) == 0);
                CHECK(body.drive_remaining(now) == 0);
                CHECK(state.lift_target == state.lift);
                CHECK(state.grip_target == state.grip);
              }
              if (dock_pins != 0 || latched) CHECK(!armed && !moving);
            };
            try {
              if (prefix != 0) { apply(LocalRearm); apply(Arm); }
              if (prefix >= 2) apply(Drive);
              if (prefix == 3) apply(LeftSeat);
              if (prefix == 4) apply(CpuFault);
              apply(static_cast<Event>(a));
              apply(static_cast<Event>(b));
              apply(static_cast<Event>(c));
            } catch (const std::exception& error) {
              throw std::runtime_error(
                  std::string(error.what()) + " profile=" +
                  std::to_string(static_cast<int>(profile)) +
                  " prefix=" + std::to_string(prefix) +
                  " events=" + std::to_string(a) + "," +
                  std::to_string(b) + "," + std::to_string(c));
            }
          }
        }
      }
    }
  }
}

// Independent watchdog, optical and bumper trips must compose. A reset
// reconstructs both owners and UART parsers; persisted calibration is not
// a persisted permit. The fixture deliberately does not simulate hardware.
void guarded_reboot_fault_matrix() {
  using desk_robot::BodyProfile;
  desk_robot::CliffConfig calibration{};
  calibration.calibrated = true;
  calibration.freshness_ms = 100;
  calibration.front_obstacle_mm = 30;
  calibration.front_max_mm = 1000;
  for (auto& floor : calibration.floor) {
    floor.min_mm = 40;
    floor.max_mm = 60;
  }
  auto refresh = [](desk_robot::CliffGuard& guard, std::uint32_t now,
                    std::uint8_t count) {
    for (std::uint8_t lane = 0; lane < count; ++lane)
      guard.sample(lane, lane < 4 ? 50 : 200, true, now);
  };
  auto stopped = [](const BodyControl& body, std::uint32_t now) {
    const auto& state = body.state();
    CHECK(!state.armed && state.left == 0 && state.right == 0);
    CHECK(body.drive_remaining(now) == 0 && body.watchdog_remaining(now) == 0);
    CHECK(state.lift_target == state.lift && state.grip_target == state.grip);
  };
  auto reject_replay = [&](BodyControl& body, LineReceiver& remote,
                           std::uint32_t now) {
    auto replies = frame(body, remote, "arm\ndrive 20 20 250\nkeepalive\nrearm\n", now);
    CHECK(replies.size() == 4);
    CHECK(replies[0].find("ERR arm ") == 0);
    CHECK(replies[1] == "ERR drive disarmed");
    CHECK(replies[2] == "ERR keepalive disarmed");
    CHECK(replies[3] == "ERR rearm local_only");
    stopped(body, now);
  };
  for (const auto profile : {BodyProfile::StepperGuarded, BodyProfile::DcGuarded}) {
    auto check_reboot = [&]() {
      desk_robot::CliffGuard reset_guard;
      CHECK(reset_guard.configure(calibration));
      BodyControl reset(profile, &reset_guard);
      LineReceiver remote, local(true);
      stopped(reset, 0);
      CHECK(!reset.state().servos_attached);
      reject_replay(reset, remote, 0);
      CHECK(frame(reset, local, "rearm\n", 0).at(0) == "ERR rearm safety_interlock");
      refresh(reset_guard, 1, 4); // missing forward lane
      CHECK(frame(reset, local, "rearm\n", 1).at(0) == "ERR rearm safety_interlock");
      refresh(reset_guard, 2, 5);
      reject_replay(reset, remote, 2);
      CHECK(frame(reset, local, "rearm\n", 2).at(0) == "OK rearm");
      stopped(reset, 2);
      CHECK(!reset.state().servos_attached);
      CHECK(send(reset, "drive 20 20 250", 2) == "ERR drive disarmed");
      CHECK(send(reset, "arm", 2) == "OK arm");
      CHECK(reset.state().left == 0 && reset.state().right == 0);
    };
    for (const std::uint32_t start : {10U, std::numeric_limits<std::uint32_t>::max() - 100U}) {
      for (bool moving : {false, true}) {
        // Bits: head-link deadline, cliff, bumper, independent CPU cutoff.
        for (unsigned mask = 1; mask < 16; ++mask) {
          for (bool reverse_order : {false, true}) {
            desk_robot::CliffGuard guard;
            CHECK(guard.configure(calibration));
            refresh(guard, start, 5);
            BodyControl body(profile, &guard);
            LineReceiver remote, local(true);
            CHECK(frame(body, local, "rearm\n", start).at(0) == "OK rearm");
            CHECK(send(body, "arm", start) == "OK arm");
            if (moving) {
              CHECK(send(body, "drive 20 20 250", start).find("OK drive") == 0);
            } else {
              CHECK(send(body, "lift 120", start) == "OK lift angle=120");
            }
            auto now = start;
            if (mask & 1U) {
              const auto limit = moving ? 200U : 500U;
              for (unsigned elapsed = 50; elapsed < limit; elapsed += 50) {
                refresh(guard, start + elapsed, 5);
                body.tick(start + elapsed);
                CHECK(body.state().armed);
              }
              now = start + limit;
              refresh(guard, now, 5);
              // A valid frame at the exact deadline cannot renew the old lease.
              CHECK(frame(body, remote, "keepalive\n", now).at(0) ==
                    "ERR keepalive disarmed");
              stopped(body, now);
            }
            ++now;
            const auto lane = static_cast<std::uint8_t>(mask % 5);
            auto cliff = [&]() {
              if (mask & 2U) guard.sample(lane, lane < 4 ? 80 : 30, true, now);
            };
            auto bumper = [&]() {
              if (mask & 4U) {
                body.sample_bumper_input(true);
                body.sample_bumper_input(false);
                body.sample_bumper_input(true);
              }
            };
            auto cpu = [&]() { if (mask & 8U) body.motor_watchdog_trip(); };
            if (reverse_order) { cpu(); bumper(); cliff(); }
            else { cliff(); bumper(); cpu(); }
            body.tick(now);
            stopped(body, now);
            CHECK(body.state().servos_attached);
            reject_replay(body, remote, now);
            check_reboot(); // reset while the previous session was latched
            if (mask & 6U)
              CHECK(frame(body, local, "rearm\n", now).at(0).find("ERR rearm ") == 0);
            if (mask & 4U) {
              body.sample_bumper_input(false);
              body.sample_bumper_input(true); // contact bounce, no event debounce
              CHECK(frame(body, local, "rearm\n", now).at(0) == "ERR rearm bumper_active");
              body.sample_bumper_input(false);
            }
            if (mask & 2U) {
              // A putdown may replace the bad range but cannot replace a
              // complete, fresh safety sweep or the local operator decision.
              now += 100U;
              refresh(guard, now, 4);
              CHECK(frame(body, local, "rearm\n", now).at(0) ==
                    "ERR rearm safety_interlock");
            }
            refresh(guard, ++now, 5);
            reject_replay(body, remote, now);
            CHECK(send(body, "stop", now) == "OK stop");
            CHECK(send(body, "halt", now) == "OK halt");
            if (reverse_order) {
              CHECK(send(body, "disarm", now) == "OK disarm");
              CHECK(!body.state().servos_attached);
            }
            reject_replay(body, remote, now);
            CHECK(frame(body, local, "rearm\n", now).at(0) == "OK rearm");
            stopped(body, now);
            CHECK(send(body, "drive 20 20 250", now) == "ERR drive disarmed");
            CHECK(send(body, "arm", now) == "OK arm");
            CHECK(body.state().left == 0 && body.state().right == 0);
            CHECK(send(body, "drive 20 20 250", now).find("OK drive") == 0);
            check_reboot(); // reset during a newly authorized drive
          }
        }
      }
    }
  }
}

// Exercise the successful command and status paths as well as a silent UART.
// Use caller-owned buffers throughout so the test does not need std::string
// allocations in the steady-state loop. This is not a target heap measurement.
void deterministic_control_soak() {
  BodyControl body;
  char reply[desk_robot::kReplyCapacity]{};
  for (std::uint32_t elapsed = 0; elapsed < 100000; ++elapsed) {
    const std::uint32_t now = 0xffffff00U + elapsed;
    const auto phase = elapsed % 1000U;
    const auto command = [&](const char* line) {
      // Poison the prior reply so a missing write or terminator cannot pass
      // by accidentally reusing bytes from the previous status response.
      std::memset(reply, 0xa5, sizeof(reply));
      body.execute(line, std::strlen(line), now, reply, sizeof(reply));
      CHECK(std::memchr(reply, '\0', sizeof(reply)) != nullptr);
    };
    if (phase == 0) {
      command("arm");
      CHECK(std::strcmp(reply, "OK arm") == 0);
      command("drive 20 -20 250");
      CHECK(std::strcmp(reply, "OK drive left=20 right=-20 ms=250") == 0);
    }
    body.tick(now);
    CHECK(body.state().armed == (phase < 500U));
    CHECK(body.state().left == (phase < 250U ? 20 : 0));
    CHECK(body.state().right == (phase < 250U ? -20 : 0));
    if (phase % 10U == 0) {
      command("status");
      CHECK(reply[0] == '{');
      CHECK(reply[std::strlen(reply) - 1] == '}');
      CHECK(std::strstr(reply, phase < 500U ? "\"armed\":true" :
                                             "\"armed\":false") != nullptr);
      // A too-small reply cannot be published as a partial successful frame.
      CHECK(!desk_robot::format_reply(reply, 8, "OK drive left=%d right=%d ms=%u",
                                     20, -20, 250U));
      CHECK(reply[0] == '\0');
    }
  }
}

void deterministic_stream_stress() {
  deterministic_control_soak();
  exhaustive_malformed_drive();
  guarded_transition_sequences();
  BodyControl body;
  LineReceiver receiver;
  std::uint32_t random = 0xCAFE1234;
  char reply[desk_robot::kReplyCapacity]{};
  for (std::uint32_t now = 0; now < 100000; ++now) {
    if (now % 1000 == 0) send(body, "arm", now);
    random = random * 1664525U + 1013904223U;
    receiver.feed(static_cast<char>(random >> 24), now, body, reply, sizeof(reply));
    const auto& state = body.state();
    CHECK(state.left >= -40 && state.left <= 40);
    CHECK(state.right >= -40 && state.right <= 40);
    CHECK(state.lift >= 60 && state.lift <= 120);
    CHECK(state.grip >= 60 && state.grip <= 120);
    if (!state.armed) CHECK(state.left == 0 && state.right == 0);
  }
}

void uart_frame_integrity_mutation_check() {
  BodyControl body;
  LineReceiver head(false, true);
  auto send_framed = [&](std::uint32_t tx_id, const std::string& payload,
                         std::uint32_t now_ms) -> std::string {
    const std::string body_str =
        "@" + std::to_string(tx_id) + ":" + payload;
    const std::uint8_t crc =
        desk_robot::uart_crc8(body_str.data(), body_str.size());
    char tail[8]{};
    std::snprintf(tail, sizeof(tail), "*%02X\n", static_cast<unsigned>(crc));
    auto replies = frame(body, head, body_str + tail, now_ms);
    CHECK(replies.size() == 1U);
    head.wrap_reply(&replies[0][0], replies[0].size()); // ensure non-mutated checkable
    return replies[0];
  };
  CHECK(send_framed(1U, "arm", 10) == "OK arm");
  CHECK(head.last_tx_id() == 1U);
  char wrapped[128] = "OK arm";
  CHECK(head.wrap_reply(wrapped, sizeof(wrapped)));
  std::uint32_t rx_id = 0;
  std::size_t off = 0, len = 0;
  CHECK(desk_robot::parse_uart_integrity_frame(
            wrapped, std::strlen(wrapped), rx_id, off, len) ==
        desk_robot::UartFrameStatus::Ok);
  CHECK(rx_id == 1U && std::string(wrapped + off, len) == "OK arm");

  CHECK(send_framed(2U, "drive 40 40 250", 20) == "OK drive left=40 right=40 ms=250");
  CHECK(body.state().armed && body.state().left == 40 && body.state().right == 40);
  // Single printable-byte mutation anywhere inside a valid in-range drive frame
  // cannot execute another command or renew the drive lease.
  const std::string valid = "@2:drive 40 40 250*";
  const std::uint8_t crc = desk_robot::uart_crc8(valid.data(), valid.size() - 1U);
  char hex[4]{};
  std::snprintf(hex, sizeof(hex), "%02X", static_cast<unsigned>(crc));
  const std::string full_frame = valid + hex;
  for (std::size_t idx = 0; idx < full_frame.size(); ++idx) {
    for (const char replacement : {'3', '9', 'A', 'z'}) {
      if (full_frame[idx] == replacement) continue;
      std::string mutated = full_frame;
      mutated[idx] = replacement;
      auto r = frame(body, head, mutated + "\n", 100);
      CHECK(r.size() == 1U);
      CHECK(r[0] == "ERR input bad_checksum" || r[0] == "ERR input unframed");
      CHECK(head.last_tx_id() == 0U);
      CHECK(body.drive_remaining(100) == 170U); // original 250ms lease from t=20 not renewed
    }
  }
  auto unframed = frame(body, head, "drive 20 20 250\n", 110);
  CHECK(unframed.size() == 1U && unframed[0] == "ERR input unframed");
  CHECK(body.state().left == 40 && body.drive_remaining(110) == 160U);

  // Reserve kUartIntegrityMaxOverhead on framed commands and never leak an
  // unwrapped reply for a known transaction if wrapping still cannot fit.
  auto sign_str = [](std::uint32_t tx_id, const std::string& payload) {
    const std::string body_str = "@" + std::to_string(tx_id) + ":" + payload;
    const std::uint8_t crc_val =
        desk_robot::uart_crc8(body_str.data(), body_str.size());
    char tail[8]{};
    std::snprintf(tail, sizeof(tail), "*%02X\n", static_cast<unsigned>(crc_val));
    return body_str + tail;
  };
  for (const char* query : {"status", "aux"}) {
    const std::string framed_q =
        sign_str(std::numeric_limits<std::uint32_t>::max(), query);
    char reply[desk_robot::kReplyCapacity]{};
    bool done = false;
    for (std::size_t idx = 0; idx < framed_q.size(); ++idx) {
      done = head.feed(framed_q[idx], 120U, body, reply, sizeof(reply));
    }
    CHECK(done);
    CHECK(head.finalize_reply(reply, sizeof(reply)));
    std::uint32_t rx_id2 = 0U;
    std::size_t off2 = 0U, len2 = 0U;
    CHECK(desk_robot::parse_uart_integrity_frame(
              reply, std::strlen(reply), rx_id2, off2, len2) ==
          desk_robot::UartFrameStatus::Ok);
    CHECK(rx_id2 == std::numeric_limits<std::uint32_t>::max());
  }
  // If direct wrap fails, finalize_reply emits framed ERR reply wrap_failed or drops cleanly.
  CHECK(send_framed(std::numeric_limits<std::uint32_t>::max(), "arm", 130) == "OK arm");
  char oversized[128]{};
  std::memset(oversized, 'z', sizeof(oversized) - 1U);
  CHECK(head.finalize_reply(oversized, sizeof(oversized)));
  CHECK(desk_robot::parse_uart_integrity_frame(
            oversized, std::strlen(oversized), rx_id, off, len) ==
        desk_robot::UartFrameStatus::Ok);
  CHECK(std::string(oversized + off, len) == "ERR reply wrap_failed");
  char tiny[16] = "OK arm";
  CHECK(!head.finalize_reply(tiny, sizeof(tiny)));
  CHECK(tiny[0] == '\0');
  CHECK(send_framed(4U, "stop", 140) == "OK stop");
}

void body_control_heartbeat_lease_boundary() {
  for (const std::uint32_t start :
       {100U, std::numeric_limits<std::uint32_t>::max() - 99U}) {
    BodyControl body;
    desk_robot::MotorHeartbeat heartbeat;
    heartbeat.reset();
    CHECK(send(body, "arm", start) == "OK arm");
    CHECK(send(body, "drive 30 -30 250", start) ==
          "OK drive left=30 right=-30 ms=250");
    for (std::uint32_t offset = 0; offset <= 240U; offset += 15U) {
      const std::uint32_t now = start + offset;
      body.tick(now);
      if (offset > 0U && (offset % 150U == 0U)) {
        CHECK(send(body, "keepalive", now) == "OK keepalive");
      }
      CHECK(body.drive_remaining(now) == 250U - offset);
      CHECK(body.state().left == 30 && body.state().right == -30);
      heartbeat.update(now, body.drive_remaining(now) > 0U);
      CHECK(!heartbeat.missed_deadline());
    }
    body.tick(start + 249U);
    CHECK(body.drive_remaining(start + 249U) == 1U);
    CHECK(body.state().left == 30 && body.state().right == -30);
    heartbeat.update(start + 249U, body.drive_remaining(start + 249U) > 0U);
    CHECK(!heartbeat.missed_deadline());

    body.tick(start + 250U);
    CHECK(body.drive_remaining(start + 250U) == 0U);
    CHECK(body.state().left == 0 && body.state().right == 0);
    CHECK(!heartbeat.update(start + 250U, body.drive_remaining(start + 250U) > 0U));
    CHECK(!heartbeat.missed_deadline());
  }
}

void uart_resync_urgent_only_after_truncated_frame() {
  auto sign_str = [](std::uint32_t tx_id, const std::string& payload) {
    const std::string body_str = "@" + std::to_string(tx_id) + ":" + payload;
    const std::uint8_t crc_val =
        desk_robot::uart_crc8(body_str.data(), body_str.size());
    char tail[8]{};
    std::snprintf(tail, sizeof(tail), "*%02X\n", static_cast<unsigned>(crc_val));
    return body_str + tail;
  };
  const std::string status_full = sign_str(1U, "status");
  const std::string drive_full = sign_str(2U, "drive 20 20 100");
  // Drop LF (and earlier bytes) including trailing CR, across normal & wrap starts.
  for (const std::uint32_t base :
       {100U, std::numeric_limits<std::uint32_t>::max() - 5U}) {
    for (const std::string& truncated_src : {status_full, drive_full}) {
      for (std::size_t cut = 1U; cut < truncated_src.size(); ++cut) {
        for (const char* urgent : {"stop", "halt"}) {
          BodyControl body;
          LineReceiver head(false, true);
          const std::string prefix = truncated_src.substr(0, cut);
          const std::string full =
              prefix + sign_str(9U, urgent);
          auto replies = frame(body, head, full, base);
          CHECK(replies.size() == 1U);
          CHECK(replies[0] == (std::string("OK ") + urgent));
          CHECK(head.last_tx_id() == 9U);
          // Non-urgent framed command appended to a cut prefix MUST NOT dispatch.
          const std::string bad_follow = prefix + sign_str(10U, "arm");
          auto bad_replies = frame(body, head, bad_follow, base + 1U);
          CHECK(bad_replies.size() == 1U);
          CHECK(bad_replies[0] == "ERR input resync_urgent_only");
          CHECK(!body.state().armed);
        }
      }
    }
    // Truncated prefix ending with CR immediately followed by framed STOP recovers.
    {
      BodyControl body;
      LineReceiver head(false, true);
      std::string prefix = status_full.substr(0, status_full.size() - 1U) + '\r';
      auto replies = frame(body, head, prefix + sign_str(11U, "stop"), base);
      CHECK(replies.size() == 1U && replies[0] == "OK stop");
      CHECK(head.last_tx_id() == 11U);
    }
    // Timeout at 499/500/501 ms and overlong prefix still recover for STOP/HALT.
    for (const std::uint32_t gap : {499U, 500U, 501U}) {
      BodyControl body;
      LineReceiver head(false, true);
      char reply[desk_robot::kReplyCapacity]{};
      CHECK(!head.feed('@', base, body, reply, sizeof(reply)));
      CHECK(!head.feed('1', base, body, reply, sizeof(reply)));
      const std::string urgent = sign_str(12U, "halt");
      std::size_t done_count = 0U;
      for (char ch : urgent) {
        if (head.feed(ch, base + gap, body, reply, sizeof(reply))) ++done_count;
      }
      CHECK(done_count == 1U && std::string(reply) == "OK halt");
      CHECK(head.last_tx_id() == 12U);
    }
    {
      BodyControl body;
      LineReceiver head(false, true);
      std::string overlong = "@1:" + std::string(desk_robot::kMaxLineLength + 10U, 'x');
      auto replies = frame(body, head, overlong + sign_str(13U, "stop"), base);
      CHECK(replies.size() == 1U && replies[0] == "OK stop");
    }
  }
}

}  // namespace

int main(int argc, char** argv) {
  using Test = std::pair<const char*, void (*)()>;
  const std::vector<Test> tests = {
      {"stored_cliff_calibration_v1", stored_cliff_calibration_v1},
      {"range_sample_clock_boundaries", range_sample_clock_boundaries},
      {"attitude_norm_root_boundaries", attitude_norm_root_boundaries},
      {"optional_inputs_preserve_raw_stop_and_event_history",
       optional_inputs_preserve_raw_stop_and_event_history},
      {"disarmed_boot", disarmed_boot}, {"arm_clears_old_motion", arm_clears_old_motion},
      {"drive_limits", drive_limits}, {"drive_duration", drive_duration},
      {"overlapping_drive_replaces_pending_pulse", overlapping_drive_replaces_pending_pulse},
      {"keepalive_does_not_extend_drive", keepalive_does_not_extend_drive},
      {"invalid_does_not_renew", invalid_does_not_renew},
      {"rejected_grip_does_not_renew_watchdog", rejected_grip_does_not_renew_watchdog},
      {"queries_do_not_renew", queries_do_not_renew}, {"smooth_servos", smooth_servos},
      {"keepalive_extends_servo_lease", keepalive_extends_servo_lease},
      {"stop_freezes_servos", stop_freezes_servos},
      {"explicit_disarm_detaches", explicit_disarm_detaches},
      {"watchdog_holds_servos", watchdog_holds_servos},
      {"rollover_timers", rollover_timers}, {"strict_integer_parser", strict_integer_parser},
      {"tokenizer_failure_contract", tokenizer_failure_contract},
      {"tokenizer_storage_boundaries", tokenizer_storage_boundaries},
      {"malformed_atomicity", malformed_atomicity},
      {"overlong_frame_recovery", overlong_frame_recovery}, {"framing", framing},
      {"serial_idle_frame_timeout", serial_idle_frame_timeout},
      {"serial_total_frame_timeout", serial_total_frame_timeout},
      {"serial_rejection_recovery_boundaries", serial_rejection_recovery_boundaries},
      {"independent_receivers", independent_receivers}, {"status_honesty", status_honesty},
      {"guarded_head_timeout_cannot_rearm_from_reconnected_uart",
       guarded_head_timeout_cannot_rearm_from_reconnected_uart},
      {"guarded_transition_sequences", guarded_transition_sequences},
      {"guarded_reboot_fault_matrix", guarded_reboot_fault_matrix},
      {"deterministic_stream_stress", deterministic_stream_stress},
      {"uart_frame_integrity_mutation_check", uart_frame_integrity_mutation_check},
      {"body_control_heartbeat_lease_boundary",
       body_control_heartbeat_lease_boundary},
      {"uart_resync_urgent_only_after_truncated_frame",
       uart_resync_urgent_only_after_truncated_frame}};
  int ran = 0;
  for (const auto& test : tests) {
    if (argc > 1 && std::strcmp(argv[1], test.first) != 0) continue;
    try {
      test.second();
      ++ran;
      std::cout << "PASS " << test.first << '\n';
    } catch (const std::exception& error) {
      std::cerr << "FAIL " << test.first << ": " << error.what() << '\n';
      return EXIT_FAILURE;
    }
  }
  if (ran == 0) {
    std::cerr << "Unknown test name\n";
    return EXIT_FAILURE;
  }
  return EXIT_SUCCESS;
}
