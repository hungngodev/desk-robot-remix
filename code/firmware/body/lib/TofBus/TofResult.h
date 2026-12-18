#pragma once

#include <cstdint>
#include "../../include/TofWireLimits.h"

namespace desk_robot {

struct TofResult {
  std::uint16_t signal_97 = 0;
  std::uint16_t ambient_97 = 0;
  std::uint16_t distance_mm = 0;
  bool accepted = false;
  std::uint8_t range_status = 0;
  constexpr TofResult() = default;
  constexpr TofResult(std::uint16_t signal, std::uint16_t ambient = 0,
                      std::uint16_t distance = 0, bool is_accepted = false,
                      std::uint8_t status_code = 0)
      : signal_97(signal), ambient_97(ambient), distance_mm(distance),
        accepted(is_accepted), range_status(status_code) {}
};

namespace detail {
// Single-return constexpr helpers also compile with the WROOM C++11 toolchain.
inline constexpr std::uint16_t tof_result_word(
    std::uint8_t high, std::uint8_t low) noexcept {
  return static_cast<std::uint16_t>((static_cast<std::uint16_t>(high) << 8) | low);
}

inline constexpr TofResult make_tof_result(std::uint8_t status, std::uint16_t signal,
                                           std::uint16_t ambient,
                                           std::uint16_t distance) noexcept {
  return {signal, ambient, distance,
          ((status & 0x78U) >> 3) == 11U && signal >= kTofMinSignal97 &&
              tof_range_in_bounds(distance),
          static_cast<std::uint8_t>((status & 0x78U) >> 3)};
}
}  // namespace detail

// ST VL53L0X_GetRangingMeasurementData: signal at 6..7, ambient at
// 8..9, range at 10..11. Pololu 1.3.1 init sets 0.25 Mcps (32 in Q9.7).
// Mirror that minimum, not a guessed SNR or physical qualification.
inline constexpr TofResult decode_tof_result(const std::uint8_t (&raw)[12]) noexcept {
  return detail::make_tof_result(raw[0], detail::tof_result_word(raw[6], raw[7]),
                                 detail::tof_result_word(raw[8], raw[9]),
                                 detail::tof_result_word(raw[10], raw[11]));
}

}  // namespace desk_robot
