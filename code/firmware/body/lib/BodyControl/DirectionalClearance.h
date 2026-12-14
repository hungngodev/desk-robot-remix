#pragma once

#include "StoredCalibrationCodec.h"

#include <array>
#include <cstdint>

namespace desk_robot {

enum class MotionDirection : std::uint8_t {
  Stop,
  Forward,
  Reverse,
  TurnLeft,
  TurnRight,
};

enum class DirectionalVerdict : std::uint8_t {
  Allow,
  Unqualified,
  SensorStale,
  ClearanceBlocked,
};

// Measured side/rear ToF clearance floor (mm) and freshness window (ms).
// Lane indices match BodyControl::State::side_mm[]: 0=left, 1=right, 2=rear.
struct DirectionalClearanceLimits {
  std::uint16_t side_min_mm[3]{};
  std::uint16_t freshness_ms = 0;
};

constexpr std::uint16_t kMinDirectionalClearanceMm = 40;
constexpr std::uint16_t kMaxDirectionalClearanceMm = 600;
constexpr std::uint16_t kMinDirectionalFreshnessMs = 30;
constexpr std::uint16_t kMaxDirectionalFreshnessMs = 250;
constexpr std::uint32_t kDirectionalCalibrationMagic = 0x44495231U;  // "DIR1"

// Fixed 24-byte NVS record ("DIR1", 6B MAC, left/right/rear mm, freshness_ms, FNV-1a).
using StoredDirectionalCalibration = std::array<std::uint8_t, 24>;

inline MotionDirection classify_motion_direction(int left, int right) noexcept {
  if (left == 0 && right == 0) return MotionDirection::Stop;
  if (left > 0 && right > 0 && left == right) return MotionDirection::Forward;
  if (left < 0 && right < 0 && left == right) return MotionDirection::Reverse;
  return left < right ? MotionDirection::TurnLeft : MotionDirection::TurnRight;
}

inline bool valid_directional_clearance_limits(
    const DirectionalClearanceLimits& limits) noexcept {
  for (std::uint8_t lane = 0; lane < 3U; ++lane) {
    if (limits.side_min_mm[lane] < kMinDirectionalClearanceMm ||
        limits.side_min_mm[lane] > kMaxDirectionalClearanceMm) {
      return false;
    }
  }
  return limits.freshness_ms >= kMinDirectionalFreshnessMs &&
         limits.freshness_ms <= kMaxDirectionalFreshnessMs;
}

inline std::uint8_t required_directional_lanes(MotionDirection direction) noexcept {
  switch (direction) {
    case MotionDirection::Reverse:
      return 0x04U;  // rear
    case MotionDirection::TurnLeft:
      return 0x05U;  // left + rear
    case MotionDirection::TurnRight:
      return 0x06U;  // right + rear
    default:
      return 0x00U;
  }
}

inline DirectionalVerdict evaluate_directional_clearance(
    int left, int right, bool configured,
    const DirectionalClearanceLimits& limits, const std::uint16_t side_mm[3],
    const std::uint32_t side_at_ms[3], const bool side_present[3],
    const bool side_valid[3], std::uint32_t now_ms) noexcept {
  const MotionDirection direction = classify_motion_direction(left, right);
  if (direction == MotionDirection::Stop ||
      direction == MotionDirection::Forward) {
    return DirectionalVerdict::Allow;
  }
  if (!configured || !valid_directional_clearance_limits(limits)) {
    return DirectionalVerdict::Unqualified;
  }
  const std::uint8_t mask = required_directional_lanes(direction);
  for (std::uint8_t lane = 0; lane < 3U; ++lane) {
    if ((mask & (1U << lane)) == 0U) continue;
    const std::uint32_t age_ms = now_ms - side_at_ms[lane];
    if (!side_present[lane] || !side_valid[lane] ||
        age_ms > static_cast<std::uint32_t>(limits.freshness_ms)) {
      return DirectionalVerdict::SensorStale;
    }
  }
  for (std::uint8_t lane = 0; lane < 3U; ++lane) {
    if ((mask & (1U << lane)) == 0U) continue;
    if (side_mm[lane] < limits.side_min_mm[lane]) {
      return DirectionalVerdict::ClearanceBlocked;
    }
  }
  return DirectionalVerdict::Allow;
}

inline StoredDirectionalCalibration encode_stored_directional_calibration(
    const DirectionalClearanceLimits& limits,
    const CliffCalibrationOwner& owner) noexcept {
  StoredDirectionalCalibration bytes{};
  write_calibration_le(bytes, 12, 2, limits.side_min_mm[0]);
  write_calibration_le(bytes, 14, 2, limits.side_min_mm[1]);
  write_calibration_le(bytes, 16, 2, limits.side_min_mm[2]);
  write_calibration_le(bytes, 18, 2, limits.freshness_ms);
  finalize_bound_calibration(bytes, kDirectionalCalibrationMagic, 1U, 1U, owner);
  return bytes;
}

inline bool decode_stored_directional_calibration(
    const StoredDirectionalCalibration& bytes,
    const CliffCalibrationOwner& owner,
    DirectionalClearanceLimits& limits) noexcept {
  if (!valid_bound_calibration_header(
          bytes, kDirectionalCalibrationMagic, 1U, 1U, owner)) {
    return false;
  }
  DirectionalClearanceLimits decoded{};
  decoded.side_min_mm[0] = static_cast<std::uint16_t>(read_calibration_le(bytes, 12, 2));
  decoded.side_min_mm[1] = static_cast<std::uint16_t>(read_calibration_le(bytes, 14, 2));
  decoded.side_min_mm[2] = static_cast<std::uint16_t>(read_calibration_le(bytes, 16, 2));
  decoded.freshness_ms = static_cast<std::uint16_t>(read_calibration_le(bytes, 18, 2));
  if (!valid_directional_clearance_limits(decoded)) return false;
  limits = decoded;
  return true;
}

template <typename Storage>
bool read_stored_directional_calibration(
    Storage& storage, const CliffCalibrationOwner& owner,
    DirectionalClearanceLimits& limits) {
  return read_bound_calibration<24U>(
      storage, "calibration", owner, limits,
      decode_stored_directional_calibration);
}

template <typename Storage>
bool write_stored_directional_calibration(
    Storage& storage, const CliffCalibrationOwner& owner,
    const DirectionalClearanceLimits& limits) {
  if (!valid_cliff_calibration_owner(owner) ||
      !valid_directional_clearance_limits(limits)) {
    return false;
  }
  return write_bound_calibration<24U>(
      storage, "calibration", owner, limits,
      encode_stored_directional_calibration,
      decode_stored_directional_calibration);
}

}  // namespace desk_robot
