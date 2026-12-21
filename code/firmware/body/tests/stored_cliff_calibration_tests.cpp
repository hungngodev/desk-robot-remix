#include "StoredCliffCalibration.h"

#include <cstdlib>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace {
using namespace desk_robot;

#define CHECK(expression) do { \
  if (!(expression)) throw std::runtime_error(#expression); \
} while (false)

void check_byte_helper_boundaries() {
  std::array<std::uint8_t, 5> bytes{{0x11, 0x22, 0x33, 0x44, 0x55}};
  const auto original = bytes;
  for (const auto width : {5U, std::numeric_limits<unsigned>::max()}) {
    CHECK(read_calibration_le(bytes, 0, width) == 0U);
    write_calibration_le(bytes, 0, width, 0xffffffffU);
    CHECK(bytes == original);
  }
  for (const auto offset : {std::size_t{2}, std::size_t{5},
                            std::numeric_limits<std::size_t>::max()}) {
    CHECK(read_calibration_le(bytes, offset, 4) == 0U);
    write_calibration_le(bytes, offset, 4, 0xffffffffU);
    CHECK(bytes == original);
  }
  CHECK(read_calibration_le(bytes, 5, 0) == 0U);
  write_calibration_le(bytes, 5, 0, 0xffffffffU);
  CHECK(bytes == original);
  write_calibration_le(bytes, 1, 4, 0x89abcdefU);
  const std::array<std::uint8_t, 5> expected{{0x11, 0xef, 0xcd, 0xab, 0x89}};
  CHECK(bytes == expected);
  CHECK(read_calibration_le(bytes, 1, 4) == 0x89abcdefU);
  std::array<std::uint8_t, 0> empty{};
  CHECK(read_calibration_le(empty, 0, 1) == 0U);
  write_calibration_le(empty, 0, 1, 0xffU);
}


void check_all_byte_helper_spans() {
  const std::array<std::uint8_t, 5> original{{0x11, 0x22, 0x33, 0x44, 0x55}};
  constexpr std::uint32_t value = 0xfedcba98U;
  for (std::size_t offset = 0; offset <= original.size() + 1; ++offset) {
    for (unsigned width = 0; width <= 5; ++width) {
      auto bytes = original;
      write_calibration_le(bytes, offset, width, value);
      const bool valid = width <= 4U && offset <= original.size() &&
                         width <= original.size() - offset;
      std::uint32_t expected = 0;
      for (std::size_t i = 0; i < bytes.size(); ++i) {
        if (valid && i >= offset && i - offset < width) {
          const auto byte = static_cast<std::uint8_t>(value >> (8U * (i - offset)));
          CHECK(bytes[i] == byte);
          expected |= static_cast<std::uint32_t>(byte) << (8U * (i - offset));
        } else {
          CHECK(bytes[i] == original[i]);
        }
      }
      CHECK(read_calibration_le(bytes, offset, width) == expected);
    }
  }
}
CliffConfig measured_config() {
  CliffConfig config{};
  config.calibrated = true;
  for (std::size_t lane = 0; lane < kFloorSensorCount; ++lane) {
    config.floor[lane].min_mm = static_cast<std::uint16_t>(30U + lane);
    config.floor[lane].max_mm = static_cast<std::uint16_t>(60U + lane);
  }
  config.front_obstacle_mm = 100U;
  config.front_max_mm = 800U;
  config.freshness_ms = 80U;
  return config;
}

void check_hold(const StoredCliffCalibration& bytes) {
  CliffConfig decoded{};
  CliffGuard guard;
  const bool loaded = decode_stored_calibration(bytes, decoded);
  CHECK(!loaded);
  CHECK(!decoded.calibrated);
  CHECK(!guard.configured());
  for (std::uint8_t lane = 0; lane < kCliffSensorCount; ++lane)
    guard.sample(lane, lane == 4 ? 300 : 45, true, 10U);
  CHECK(!guard.evaluate(10U));
  CHECK(!guard.try_rearm(10U));
  CHECK(guard.fault() == CliffFault::Unconfigured);
}

void check_resealed_field(std::size_t offset, unsigned width, std::uint32_t value) {
  auto bytes = encode_stored_calibration(measured_config());
  write_calibration_le(bytes, offset, width, value);
  write_calibration_le(bytes, 36, 4, stored_calibration_checksum(bytes));
  check_hold(bytes);
}

void corrupt_header_and_checksum() {
  const auto good = encode_stored_calibration(measured_config());
  check_hold(StoredCliffCalibration{});
  for (std::size_t offset = 0; offset < good.size(); ++offset) {
    // v1 padding was never covered by the checksum.
    if (offset == 9 || offset == 30 || offset == 31) continue;
    for (unsigned bit = 0; bit < 8; ++bit) {
      auto corrupt = good;
      corrupt[offset] ^= static_cast<std::uint8_t>(1U << bit);
      check_hold(corrupt);
    }
  }
  for (unsigned flag = 0; flag < 256; ++flag)
    if (flag != 1) check_resealed_field(8, 1, flag);
  check_resealed_field(4, 4, 0U);
  check_resealed_field(4, 4, 2U);
  check_resealed_field(4, 4, 0xffffffffU);
}

void corrupt_thresholds_with_valid_checksum() {
  for (std::size_t offset = 10; offset <= 28; offset += 2) {
    for (const auto bad : {0U, 29U, 1301U, 65535U})
      check_resealed_field(offset, 2, bad);
  }
  for (std::size_t lane = 0; lane < kFloorSensorCount; ++lane) {
    auto bytes = encode_stored_calibration(measured_config());
    write_calibration_le(bytes, 10 + 4 * lane, 2, static_cast<std::uint32_t>(60U + lane));
    write_calibration_le(bytes, 12 + 4 * lane, 2, static_cast<std::uint32_t>(30U + lane));
    write_calibration_le(bytes, 36, 4, stored_calibration_checksum(bytes));
    check_hold(bytes);
  }
  check_resealed_field(26, 2, 800U);  // Equal front limits.
  check_resealed_field(26, 2, 801U);  // Inverted front limits.
  for (const auto bad : {0U, 29U, 201U, 65535U, 0xffffffffU})
    check_resealed_field(32, 4, bad);
}

void valid_legacy_record_still_requires_rearm() {
  auto config = measured_config();
  for (const auto freshness : {30U, 200U}) {
    config.freshness_ms = freshness;
    config.floor[0].max_mm = 30U;  // Equal floor limits are admissible.
    config.floor[3].max_mm = 1300U;
    config.front_max_mm = 1300U;
    const auto good = encode_stored_calibration(config);
    auto nonzero_pad = good;
    nonzero_pad[9] = nonzero_pad[30] = nonzero_pad[31] = 0xff;
    CliffConfig decoded{};
    CHECK(!decode_stored_calibration(nonzero_pad, decoded));
    CHECK(decode_stored_calibration(good, decoded));
    CHECK(encode_stored_calibration(decoded) == good);
    CliffGuard guard;
    CHECK(guard.configure(decoded));
    CHECK(!guard.try_rearm(10U));
    for (std::uint8_t lane = 0; lane < kCliffSensorCount; ++lane)
      guard.sample(lane, lane == 4 ? 300 : (lane == 0 ? 30 : 45), true, 11U);
    CHECK(!guard.evaluate(11U));
    CHECK(guard.try_rearm(11U));
    CHECK(guard.evaluate(11U));
  }
}
void bound_record_refuses_other_wroom_and_corruption() {
  constexpr CliffCalibrationOwner unit_a{0x24, 1, 2, 3, 4, 5};
  constexpr CliffCalibrationOwner unit_b{0x24, 1, 2, 3, 4, 6};
  constexpr CliffCalibrationOwner no_owner{};
  const auto good = encode_bound_calibration(measured_config(), unit_a);
  const auto check_bound_hold = [](const BoundStoredCliffCalibration& bytes,
                                   const CliffCalibrationOwner& owner) {
    CliffConfig decoded{};
    CliffGuard guard;
    CHECK(!decode_bound_calibration(bytes, owner, decoded));
    CHECK(!decoded.calibrated);
    CHECK(!guard.configured());
    for (std::uint8_t lane = 0; lane < kCliffSensorCount; ++lane)
      guard.sample(lane, lane == 4 ? 300 : 45, true, 10U);
    CHECK(!guard.evaluate(10U));
    CHECK(!guard.try_rearm(10U));
    CHECK(guard.fault() == CliffFault::Unconfigured);
  };
  check_bound_hold(good, unit_b);
  check_bound_hold(good, no_owner);
  check_bound_hold(encode_bound_calibration(measured_config(), no_owner), no_owner);
  for (std::size_t offset = 0; offset < good.size(); ++offset) {
    for (unsigned bit = 0; bit < 8; ++bit) {
      auto corrupt = good;
      corrupt[offset] ^= static_cast<std::uint8_t>(1U << bit);
      check_bound_hold(corrupt, unit_a);
    }
  }
  BoundStoredCliffCalibration unbound{};
  const auto legacy = encode_stored_calibration(measured_config());
  std::copy(legacy.begin(), legacy.end(), unbound.begin());
  check_bound_hold(unbound, unit_a);
  CliffConfig decoded{};
  CHECK(decode_bound_calibration(good, unit_a, decoded));
  CHECK(encode_bound_calibration(decoded, unit_a) == good);
  CliffGuard guard;
  CHECK(guard.configure(decoded));
  CHECK(!guard.try_rearm(10U));
  for (std::uint8_t lane = 0; lane < kCliffSensorCount; ++lane)
    guard.sample(lane, lane == 4 ? 300 : 45, true, 11U);
  CHECK(!guard.evaluate(11U));
  CHECK(guard.try_rearm(11U));
}

void bound_record_checks_both_checksums_and_semantic_bounds() {
  constexpr CliffCalibrationOwner owner{0x24, 1, 2, 3, 4, 5};
  const auto config = measured_config();
  const auto good = encode_bound_calibration(config, owner);
  // Independent fixed FNV-1a vectors pin the on-flash format, not just round trips.
  CHECK(read_calibration_le(good, 36, 4) == 0xfa674611U);
  CHECK(read_calibration_le(good, kCliffOwnerChecksumOffset, 4) == 0xd84ede0bU);
  const auto rejects_without_overwriting = [&](const BoundStoredCliffCalibration& bytes) {
    auto decoded = config;
    CHECK(!decode_bound_calibration(bytes, owner, decoded));
    CHECK(encode_bound_calibration(decoded, owner) == good);
  };
  auto corrupt = good;
  corrupt[36] ^= 1U;
  write_calibration_le(corrupt, kCliffOwnerChecksumOffset, 4,
                       bound_calibration_checksum(corrupt));
  rejects_without_overwriting(corrupt);
  for (const auto freshness : {0U, 29U, 201U, 0xffffffffU}) {
    auto invalid = config;
    invalid.freshness_ms = freshness;
    rejects_without_overwriting(encode_bound_calibration(invalid, owner));
  }
  for (std::size_t lane = 0; lane < kFloorSensorCount; ++lane) {
    auto invalid = config;
    invalid.floor[lane].min_mm = 1301U;
    rejects_without_overwriting(encode_bound_calibration(invalid, owner));
    invalid = config;
    invalid.floor[lane].max_mm = 29U;
    rejects_without_overwriting(encode_bound_calibration(invalid, owner));
  }
  auto invalid = config;
  invalid.front_obstacle_mm = invalid.front_max_mm;
  rejects_without_overwriting(encode_bound_calibration(invalid, owner));
  invalid = config;
  invalid.calibrated = false;
  rejects_without_overwriting(encode_bound_calibration(invalid, owner));
}

void restored_freshness_expires_across_uint32_rollover() {
  constexpr CliffCalibrationOwner owner{0x24, 1, 2, 3, 4, 5};
  constexpr std::uint32_t start = 0xfffffff0U;
  for (const auto freshness : {30U, 80U, 200U}) {
    auto config = measured_config();
    config.freshness_ms = freshness;
    CliffConfig decoded{};
    CHECK(decode_bound_calibration(encode_bound_calibration(config, owner), owner, decoded));
    CliffGuard guard;
    CHECK(guard.configure(decoded));
    CHECK(!guard.try_rearm(start));
    for (std::uint8_t lane = 0; lane < kCliffSensorCount; ++lane)
      guard.sample(lane, lane == 4 ? 300 : 45, true, start);
    CHECK(!guard.evaluate(start));
    CHECK(guard.try_rearm(start));
    CHECK(guard.evaluate(start + freshness - 1U));
    CHECK(!guard.evaluate(start + freshness));
    CHECK(guard.fault() == CliffFault::StaleSample);
    CHECK(!guard.try_rearm(start + freshness));
    // Observed expiry must survive even when modulo age looks fresh again.
    CHECK(!guard.try_rearm(start));
    const auto next = start + freshness + 1U;
    for (std::uint8_t lane = 0; lane < kCliffSensorCount; ++lane)
      guard.sample(lane, lane == 4 ? 300 : 45, true, next);
    CHECK(!guard.evaluate(next));
    CHECK(guard.try_rearm(next));
    CHECK(guard.evaluate(next));
  }
}
void nvs_upgrade_rejects_legacy_40_byte_blob_and_recalibrates() {
  constexpr CliffCalibrationOwner unit_a{0x24, 1, 2, 3, 4, 5};
  constexpr CliffCalibrationOwner unit_b{0x24, 1, 2, 3, 4, 6};
  const auto legacy_v1 = encode_stored_calibration(measured_config());
  static_assert(legacy_v1.size() == 40U, "v1 NVS record must stay 40 bytes");
  static_assert(BoundStoredCliffCalibration{}.size() == 50U,
                "owner-bound NVS record must be 50 bytes");

  CliffConfig decoded{};
  CHECK(!decode_nvs_bound_calibration(legacy_v1.data(), legacy_v1.size(), unit_a, decoded));
  CHECK(!decoded.calibrated);
  const auto bound = encode_bound_calibration(measured_config(), unit_a);
  CHECK(!decode_nvs_bound_calibration(nullptr, bound.size(), unit_a, decoded));
  CHECK(!decode_nvs_bound_calibration(bound.data(), bound.size() - 1U, unit_a, decoded));
  CHECK(!decode_nvs_bound_calibration(bound.data(), bound.size(), unit_b, decoded));

  // Simulated upgrade: 40-byte v1 NVS boots Unconfigured until fresh calibration writes 50B.
  CliffGuard upgraded_guard;
  CHECK(!decode_nvs_bound_calibration(legacy_v1.data(), legacy_v1.size(), unit_a, decoded));
  for (std::uint8_t lane = 0; lane < kCliffSensorCount; ++lane)
    upgraded_guard.sample(lane, lane == 4 ? 300 : 45, true, 10U);
  CHECK(!upgraded_guard.evaluate(10U));
  CHECK(upgraded_guard.fault() == CliffFault::Unconfigured);

  CHECK(decode_nvs_bound_calibration(bound.data(), bound.size(), unit_a, decoded));
  CHECK(upgraded_guard.configure(decoded));
  CHECK(!upgraded_guard.try_rearm(11U));
  for (std::uint8_t lane = 0; lane < kCliffSensorCount; ++lane)
    upgraded_guard.sample(lane, lane == 4 ? 300 : 45, true, 12U);
  CHECK(upgraded_guard.try_rearm(12U));
  CHECK(upgraded_guard.evaluate(12U));
}
}  // namespace

int main() {
  try {
    check_byte_helper_boundaries();
    check_all_byte_helper_spans();
    corrupt_header_and_checksum();
    corrupt_thresholds_with_valid_checksum();
    valid_legacy_record_still_requires_rearm();
    bound_record_refuses_other_wroom_and_corruption();
    nvs_upgrade_rejects_legacy_40_byte_blob_and_recalibrates();
    bound_record_checks_both_checksums_and_semantic_bounds();
    restored_freshness_expires_across_uint32_rollover();
  } catch (const std::exception& error) {
    std::cerr << "FAIL " << error.what() << '\n';
    return EXIT_FAILURE;
  }
  std::cout << "PASS stored calibration corruption and boot HOLD\n";
  return EXIT_SUCCESS;
}
