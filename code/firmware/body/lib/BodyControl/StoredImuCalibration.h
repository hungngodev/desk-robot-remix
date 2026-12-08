#pragma once

#include "BodyControl.h"
#include "StoredCliffCalibration.h"

namespace desk_robot {

// Explicit bytes: magic, version, MPU6050 +/-2g format, factory owner,
// installed upright vector, policy limits and checksum. Never persist a struct.
using StoredImuCalibration = std::array<std::uint8_t, 28>;

inline std::uint32_t stored_imu_checksum(const StoredImuCalibration& bytes) {
  std::uint32_t hash = 2166136261U;
  for (std::size_t i = 0; i < 24; ++i) hash = (hash ^ bytes[i]) * 16777619U;
  return hash;
}

inline StoredImuCalibration encode_stored_imu_calibration(
    const ImuAttitudeLimits& limits, const CliffCalibrationOwner& owner) {
  StoredImuCalibration bytes{};
  write_calibration_le(bytes, 0, 4, 0x494d5531U);
  bytes[4] = 1;
  bytes[5] = 1;
  std::copy(owner.begin(), owner.end(), bytes.begin() + 6);
  for (unsigned i = 0; i < 3; ++i)
    write_calibration_le(bytes, 12 + 2 * i, 2,
        static_cast<std::uint16_t>(limits.upright_accel[i]));
  write_calibration_le(bytes, 18, 2, limits.min_projection_permille);
  write_calibration_le(bytes, 20, 2, limits.min_accel_norm_raw);
  write_calibration_le(bytes, 22, 2, limits.max_accel_norm_raw);
  write_calibration_le(bytes, 24, 4, stored_imu_checksum(bytes));
  return bytes;
}

inline bool decode_stored_imu_calibration(
    const StoredImuCalibration& bytes, const CliffCalibrationOwner& owner,
    ImuAttitudeLimits& limits) {
  if (!valid_cliff_calibration_owner(owner) ||
      read_calibration_le(bytes, 0, 4) != 0x494d5531U ||
      bytes[4] != 1 || bytes[5] != 1 ||
      !std::equal(owner.begin(), owner.end(), bytes.begin() + 6) ||
      read_calibration_le(bytes, 24, 4) != stored_imu_checksum(bytes)) return false;
  ImuAttitudeLimits decoded{};
  for (unsigned i = 0; i < 3; ++i) {
    const auto raw = read_calibration_le(bytes, 12 + 2 * i, 2);
    decoded.upright_accel[i] = static_cast<std::int16_t>(
        raw <= 32767U ? static_cast<std::int32_t>(raw) :
                        static_cast<std::int32_t>(raw) - 65536);
  }
  decoded.min_projection_permille = read_calibration_le(bytes, 18, 2);
  decoded.min_accel_norm_raw = read_calibration_le(bytes, 20, 2);
  decoded.max_accel_norm_raw = read_calibration_le(bytes, 22, 2);
  if (!valid_imu_attitude_limits(decoded)) return false;
  limits = decoded;
  return true;
}

template <typename Storage>
bool read_stored_imu_calibration(Storage& storage,
    const CliffCalibrationOwner& owner, ImuAttitudeLimits& limits) {
  StoredImuCalibration bytes{};
  return storage.getBytesLength("calibration") == bytes.size() &&
      storage.getBytes("calibration", bytes.data(), bytes.size()) == bytes.size() &&
      decode_stored_imu_calibration(bytes, owner, limits);
}

template <typename Storage>
bool write_stored_imu_calibration(Storage& storage,
    const CliffCalibrationOwner& owner, const ImuAttitudeLimits& limits) {
  if (!valid_cliff_calibration_owner(owner) || !valid_imu_attitude_limits(limits))
    return false;
  const auto bytes = encode_stored_imu_calibration(limits, owner);
  if (storage.putBytes("calibration", bytes.data(), bytes.size()) != bytes.size())
    return false;
  StoredImuCalibration readback{};
  ImuAttitudeLimits decoded{};
  return storage.getBytesLength("calibration") == bytes.size() &&
      storage.getBytes("calibration", readback.data(), readback.size()) == bytes.size() &&
      readback == bytes && decode_stored_imu_calibration(readback, owner, decoded);
}

}  // namespace desk_robot
