#pragma once
#include <cstddef>
#include <cstdint>
#ifndef DESK_ROBOT_MAX30102_FIFO_IR_FIRST
#define DESK_ROBOT_MAX30102_FIFO_IR_FIRST 0
#endif
#if DESK_ROBOT_MAX30102_FIFO_IR_FIRST != 0 && DESK_ROBOT_MAX30102_FIFO_IR_FIRST != 1
#error MAX30102 FIFO channel order must be zero or one
#endif
namespace desk_robot {
// SparkFun MAX30105 driver / MAX30102 datasheet: FIFO red then IR, each 18 bits.
// Portable parsing used by the bounded WROOM bridge, not a heart-rate diagnosis.
// https://github.com/sparkfun/SparkFun_MAX3010x_Sensor_Library
inline std::uint32_t optical18(std::uint8_t high, std::uint8_t middle,
                               std::uint8_t low) {
  return ((static_cast<std::uint32_t>(high) & 0x03U) << 16) |
         (static_cast<std::uint32_t>(middle) << 8) | low;
}
inline std::uint32_t optical18(const std::uint8_t (&bytes)[3]) {
  return optical18(bytes[0], bytes[1], bytes[2]);
}
// Generic GY-MAX30102 PCB replacements can have reversed optical channel
// identity despite the same part ID. Do not assume a genuine IC changes FIFO
// order. Isolate each LED on the exact fitted PCB; requalify after every swap.
// Only the reversed FIFO lab profile may be selected on measured evidence.
// A compile flag or plausible raw value does not qualify paw interaction.
static_assert(DESK_ROBOT_MAX30102_FIFO_IR_FIRST == 0 ||
              DESK_ROBOT_MAX30102_FIFO_IR_FIRST == 1,
              "MAX30102 FIFO channel order must be zero or one");
constexpr bool kOpticalFifoIrFirst = DESK_ROBOT_MAX30102_FIFO_IR_FIRST == 1;
struct OpticalChannels {
  std::uint32_t red = 0;
  std::uint32_t ir = 0;
  constexpr OpticalChannels() = default;
  constexpr OpticalChannels(std::uint32_t red_raw, std::uint32_t ir_raw = 0)
      : red(red_raw), ir(ir_raw) {}
};
// Check the extent before subtracting or indexing, including SIZE_MAX offsets.
template <std::size_t N>
inline bool decode_optical_channels(const std::uint8_t (&bytes)[N],
                                    std::size_t offset, bool ir_first,
                                    OpticalChannels& out) {
  if (offset > N || N - offset < 6U) {
    out = OpticalChannels{};
    return false;
  }
  const auto first = optical18(bytes[offset], bytes[offset + 1], bytes[offset + 2]);
  const auto second = optical18(bytes[offset + 3], bytes[offset + 4], bytes[offset + 5]);
  out = ir_first ? OpticalChannels{second, first}
                 : OpticalChannels{first, second};
  return true;
}
inline OpticalChannels decode_optical_channels(const std::uint8_t (&bytes)[6],
                                               bool ir_first) {
  OpticalChannels out;
  (void)decode_optical_channels(bytes, 0, ir_first, out);
  return out;
}
// Uniform transport fill is ambiguous even if the I2C read ACKed.
// Check raw bytes before decoding away the upper six bits of each channel.
// An incomplete record is also a fault, never a usable optical sample.
template <std::size_t N>
inline bool optical_fifo_uniform_fault(const std::uint8_t (&bytes)[N],
                                       std::size_t offset = 0) {
  if (offset > N || N - offset < 6U) return true;
  const auto fill = bytes[offset];
  if (fill != 0U && fill != 0xffU) return false;
  for (std::size_t i = 1; i < 6; ++i)
    if (bytes[offset + i] != fill) return false;
  return true;
}
// Reject the 18-bit ADC rail; a single zero channel remains legitimate.
// Preserve the portable decoder's raw units and channel ordering.
inline bool optical_channels_saturated(const OpticalChannels& channels) {
  return channels.red >= 0x3ffffU || channels.ir >= 0x3ffffU;
}
struct OpticalRaw {
  bool present = false;
  bool valid = false;
  std::uint8_t part_id = 0;
  std::uint32_t red = 0;
  std::uint32_t ir = 0;
  std::uint32_t at_ms = 0;
  std::uint32_t fifo_dwell_ms = 0;
  // Increment only when a genuinely new, bounded FIFO read succeeds.
  std::uint32_t sample_seq = 0;
};
} // namespace desk_robot
