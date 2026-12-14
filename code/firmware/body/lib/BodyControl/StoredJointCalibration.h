#pragma once

#include "BodyControl.h"
#include "StoredCalibrationCodec.h"

namespace desk_robot {

// Fixed-byte NVS records for lift travel ("LFT1", 20 B) and jaw force ("JAW1", 26 B).
using StoredLiftCalibration = std::array<std::uint8_t, 20>;
using StoredJawCalibration = std::array<std::uint8_t, 26>;
constexpr std::uint32_t kLiftCalibrationMagic = 0x4c465431U;  // "LFT1"
constexpr std::uint32_t kJawCalibrationMagic = 0x4a415731U;   // "JAW1"

inline StoredLiftCalibration encode_stored_lift_calibration(
    const LiftTravelLimits& limits, const CliffCalibrationOwner& owner) {
  StoredLiftCalibration bytes{};
  write_calibration_le(bytes, 12, 2, static_cast<std::uint16_t>(limits.min_deg));
  write_calibration_le(bytes, 14, 2, static_cast<std::uint16_t>(limits.max_deg));
  finalize_bound_calibration(bytes, kLiftCalibrationMagic, 1U, 1U, owner);
  return bytes;
}

inline bool decode_stored_lift_calibration(
    const StoredLiftCalibration& bytes, const CliffCalibrationOwner& owner,
    LiftTravelLimits& limits) {
  if (!valid_bound_calibration_header(
          bytes, kLiftCalibrationMagic, 1U, 1U, owner))
    return false;
  LiftTravelLimits decoded{};
  decoded.min_deg = static_cast<int>(read_calibration_le(bytes, 12, 2));
  decoded.max_deg = static_cast<int>(read_calibration_le(bytes, 14, 2));
  if (!valid_lift_travel_limits(decoded)) return false;
  limits = decoded;
  return true;
}

inline StoredJawCalibration encode_stored_jaw_calibration(
    const JawForceLimits& limits, const CliffCalibrationOwner& owner) {
  StoredJawCalibration bytes{};
  write_calibration_le(bytes, 12, 2, static_cast<std::uint16_t>(limits.open_deg));
  write_calibration_le(bytes, 14, 2, static_cast<std::uint16_t>(limits.closed_deg));
  write_calibration_le(bytes, 16, 2, static_cast<std::uint16_t>(
      static_cast<std::int16_t>(limits.baseline_adc)));
  bytes[18] = limits.force_sign > 0 ? 1U : 0xffU;
  bytes[19] = 0U;
  write_calibration_le(bytes, 20, 2, static_cast<std::uint16_t>(limits.max_delta_adc));
  finalize_bound_calibration(bytes, kJawCalibrationMagic, 1U, 1U, owner);
  return bytes;
}

inline bool decode_stored_jaw_calibration(
    const StoredJawCalibration& bytes, const CliffCalibrationOwner& owner,
    JawForceLimits& limits) {
  if (!valid_bound_calibration_header(
          bytes, kJawCalibrationMagic, 1U, 1U, owner) ||
      bytes[19] != 0U || (bytes[18] != 1U && bytes[18] != 0xffU))
    return false;
  JawForceLimits decoded{};
  decoded.open_deg = static_cast<int>(read_calibration_le(bytes, 12, 2));
  decoded.closed_deg = static_cast<int>(read_calibration_le(bytes, 14, 2));
  decoded.baseline_adc = static_cast<int>(decode_signed_le16(read_calibration_le(bytes, 16, 2)));
  decoded.force_sign = bytes[18] == 1U ? 1 : -1;
  decoded.max_delta_adc = static_cast<int>(read_calibration_le(bytes, 20, 2));
  if (!valid_jaw_force_limits(decoded)) return false;
  limits = decoded;
  return true;
}

template <typename Storage>
bool read_stored_lift_calibration(Storage& storage,
    const CliffCalibrationOwner& owner, LiftTravelLimits& limits) {
  return read_bound_calibration<20U>(
      storage, "calibration", owner, limits, decode_stored_lift_calibration);
}

template <typename Storage>
bool write_stored_lift_calibration(Storage& storage,
    const CliffCalibrationOwner& owner, const LiftTravelLimits& limits) {
  if (!valid_cliff_calibration_owner(owner) || !valid_lift_travel_limits(limits))
    return false;
  return write_bound_calibration<20U>(
      storage, "calibration", owner, limits,
      encode_stored_lift_calibration, decode_stored_lift_calibration);
}

template <typename Storage>
bool read_stored_jaw_calibration(Storage& storage,
    const CliffCalibrationOwner& owner, JawForceLimits& limits) {
  return read_bound_calibration<26U>(
      storage, "calibration", owner, limits, decode_stored_jaw_calibration);
}

template <typename Storage>
bool write_stored_jaw_calibration(Storage& storage,
    const CliffCalibrationOwner& owner, const JawForceLimits& limits) {
  if (!valid_cliff_calibration_owner(owner) || !valid_jaw_force_limits(limits))
    return false;
  return write_bound_calibration<26U>(
      storage, "calibration", owner, limits,
      encode_stored_jaw_calibration, decode_stored_jaw_calibration);
}

}  // namespace desk_robot
