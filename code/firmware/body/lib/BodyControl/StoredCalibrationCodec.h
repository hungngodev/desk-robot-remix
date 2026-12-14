#pragma once

#include "StoredCliffCalibration.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>

namespace desk_robot {

inline std::uint32_t fnv1a_calibration_checksum(const std::uint8_t* bytes,
                                                std::size_t length) noexcept {
  std::uint32_t hash = 2166136261U;
  for (std::size_t i = 0; i < length; ++i)
    hash = (hash ^ bytes[i]) * 16777619U;
  return hash;
}

template <std::size_t N>
inline void finalize_bound_calibration(
    std::array<std::uint8_t, N>& bytes, std::uint32_t magic,
    std::uint8_t version, std::uint8_t format,
    const CliffCalibrationOwner& owner) noexcept {
  static_assert(N >= 16U, "Bound NVS record requires header, owner, and checksum");
  write_calibration_le(bytes, 0, 4, magic);
  bytes[4] = version;
  bytes[5] = format;
  std::copy(owner.begin(), owner.end(), bytes.begin() + 6);
  write_calibration_le(bytes, N - 4U, 4,
                       fnv1a_calibration_checksum(bytes.data(), N - 4U));
}

template <std::size_t N>
inline bool valid_bound_calibration_header(
    const std::array<std::uint8_t, N>& bytes, std::uint32_t magic,
    std::uint8_t version, std::uint8_t format,
    const CliffCalibrationOwner& owner) noexcept {
  static_assert(N >= 16U, "Bound NVS record requires header, owner, and checksum");
  return valid_cliff_calibration_owner(owner) &&
         read_calibration_le(bytes, 0, 4) == magic &&
         bytes[4] == version && bytes[5] == format &&
         std::equal(owner.begin(), owner.end(), bytes.begin() + 6) &&
         read_calibration_le(bytes, N - 4U, 4) ==
             fnv1a_calibration_checksum(bytes.data(), N - 4U);
}

inline std::int16_t decode_signed_le16(std::uint32_t raw) noexcept {
  return static_cast<std::int16_t>(
      raw <= 32767U ? static_cast<std::int32_t>(raw) :
                      static_cast<std::int32_t>(raw) - 65536);
}

template <std::size_t N, typename Storage, typename Limits, typename DecodeFn>
bool read_bound_calibration(Storage& storage, const char* key,
                            const CliffCalibrationOwner& owner, Limits& limits,
                            DecodeFn decode) {
  std::array<std::uint8_t, N> bytes{};
  return storage.getBytesLength(key) == bytes.size() &&
         storage.getBytes(key, bytes.data(), bytes.size()) == bytes.size() &&
         decode(bytes, owner, limits);
}

template <std::size_t N, typename Storage, typename Limits, typename EncodeFn,
          typename DecodeFn>
bool write_bound_calibration(Storage& storage, const char* key,
                             const CliffCalibrationOwner& owner,
                             const Limits& limits, EncodeFn encode,
                             DecodeFn decode) {
  const auto bytes = encode(limits, owner);
  if (storage.putBytes(key, bytes.data(), bytes.size()) != bytes.size())
    return false;
  std::array<std::uint8_t, N> readback{};
  Limits decoded{};
  return storage.getBytesLength(key) == bytes.size() &&
         storage.getBytes(key, readback.data(), readback.size()) == bytes.size() &&
         readback == bytes && decode(readback, owner, decoded);
}

}  // namespace desk_robot
