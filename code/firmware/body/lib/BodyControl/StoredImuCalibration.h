#pragma once

#include "BodyControl.h"
#include "StoredCalibrationCodec.h"

namespace desk_robot {

// Explicit bytes: magic, version, MPU6050 +/-2g format, factory owner,
// installed upright vector, policy limits and checksum. Never persist a struct.
using StoredImuCalibration = std::array<std::uint8_t, 28>;
constexpr std::uint32_t kImuCalibrationMagic = 0x494d5531U;  // "IMU1"

inline std::uint32_t stored_imu_checksum(const StoredImuCalibration& bytes) {
  return fnv1a_calibration_checksum(bytes.data(), bytes.size() - 4U);
}

inline StoredImuCalibration encode_stored_imu_calibration(
    const ImuAttitudeLimits& limits, const CliffCalibrationOwner& owner) {
  StoredImuCalibration bytes{};
  for (unsigned i = 0; i < 3; ++i)
    write_calibration_le(bytes, 12U + 2U * i, 2,
                         static_cast<std::uint16_t>(limits.upright_accel[i]));
  write_calibration_le(bytes, 18, 2, limits.min_projection_permille);
  write_calibration_le(bytes, 20, 2, limits.min_accel_norm_raw);
  write_calibration_le(bytes, 22, 2, limits.max_accel_norm_raw);
  finalize_bound_calibration(bytes, kImuCalibrationMagic, 1U, 1U, owner);
  return bytes;
}

inline bool decode_stored_imu_calibration(
    const StoredImuCalibration& bytes, const CliffCalibrationOwner& owner,
    ImuAttitudeLimits& limits) {
  if (!valid_bound_calibration_header(
          bytes, kImuCalibrationMagic, 1U, 1U, owner))
    return false;
  ImuAttitudeLimits decoded{};
  for (unsigned i = 0; i < 3; ++i)
    decoded.upright_accel[i] =
        decode_signed_le16(read_calibration_le(bytes, 12U + 2U * i, 2));
  decoded.min_projection_permille =
      static_cast<std::uint16_t>(read_calibration_le(bytes, 18, 2));
  decoded.min_accel_norm_raw =
      static_cast<std::uint16_t>(read_calibration_le(bytes, 20, 2));
  decoded.max_accel_norm_raw =
      static_cast<std::uint16_t>(read_calibration_le(bytes, 22, 2));
  if (!valid_imu_attitude_limits(decoded)) return false;
  limits = decoded;
  return true;
}

template <typename Storage>
bool read_stored_imu_calibration(Storage& storage,
    const CliffCalibrationOwner& owner, ImuAttitudeLimits& limits) {
  return read_bound_calibration<28U>(
      storage, "calibration", owner, limits, decode_stored_imu_calibration);
}

template <typename Storage>
bool write_stored_imu_calibration(Storage& storage,
    const CliffCalibrationOwner& owner, const ImuAttitudeLimits& limits) {
  if (!valid_cliff_calibration_owner(owner) || !valid_imu_attitude_limits(limits))
    return false;
  return write_bound_calibration<28U>(
      storage, "calibration", owner, limits,
      encode_stored_imu_calibration, decode_stored_imu_calibration);
}

}  // namespace desk_robot
