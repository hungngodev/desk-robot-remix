#pragma once
// BMP280 factory compensation from Bosch Sensortec datasheet BST-BMP280-DS001.
// Original independently written adapter around the documented register math.
// This is an ambient read-only sensor, never a cliff, battery or motion gate.
#include <cmath>
#include <cstddef>
#include <cstdint>
namespace desk_robot {
struct Bmp280Trim {
  std::uint16_t t1 = 0, p1 = 0;
  std::int16_t t2 = 0, t3 = 0;
  std::int16_t p2 = 0, p3 = 0, p4 = 0, p5 = 0;
  std::int16_t p6 = 0, p7 = 0, p8 = 0, p9 = 0;
};
inline std::uint16_t bmp_u16(std::uint8_t lo, std::uint8_t hi) {
  return static_cast<std::uint16_t>(lo | (static_cast<unsigned>(hi) << 8));
}
inline std::int16_t bmp_s16(std::uint8_t lo, std::uint8_t hi) {
  // Decode the two's-complement register without out-of-range signed
  // narrowing (implementation-defined in C++17).
  const std::int32_t word = bmp_u16(lo, hi);
  return static_cast<std::int16_t>(word >= 32768 ? word - 65536 : word);
}
inline bool bmp280_trim(const std::uint8_t* b, std::size_t size, Bmp280Trim& out) {
  if (!b || size < 24U) return false;
  // DS001 rev 1.26 table 17: zero and -1 are legal signed encodings.
  // Reject zero unsigned anchors (existing compensation policy) and an
  // entirely erased block, not individual 0xffff words.
  if (!bmp_u16(b[0], b[1]) || !bmp_u16(b[6], b[7])) return false;
  bool erased = true;
  for (unsigned i = 0; i < 24; ++i) {
    if (b[i] != 0xffU) erased = false;
  }
  if (erased) return false;
  out.t1 = bmp_u16(b[0], b[1]);
  out.t2 = bmp_s16(b[2], b[3]);
  out.t3 = bmp_s16(b[4], b[5]);
  out.p1 = bmp_u16(b[6], b[7]);
  out.p2 = bmp_s16(b[8], b[9]);
  out.p3 = bmp_s16(b[10], b[11]);
  out.p4 = bmp_s16(b[12], b[13]);
  out.p5 = bmp_s16(b[14], b[15]);
  out.p6 = bmp_s16(b[16], b[17]);
  out.p7 = bmp_s16(b[18], b[19]);
  out.p8 = bmp_s16(b[20], b[21]);
  out.p9 = bmp_s16(b[22], b[23]);
  return true;
}
// Bosch DS001 rev 1.26 section 1 / table 1 full-accuracy range (0..65 C and
// 300..1100 hPa), distinct from diagnostic plausibility (-40..85 C, <=1200 hPa).
constexpr bool bmp280_full_accuracy(int temp_centi, unsigned pressure_pa) {
  return temp_centi >= 0 && temp_centi <= 6500 &&
         pressure_pa >= 30000U && pressure_pa <= 110000U;
}
inline bool bmp280_compensate(const Bmp280Trim& d, std::uint32_t raw_t,
                             std::uint32_t raw_p, int& temp_centi,
                             unsigned& pressure_pa, bool& full_accuracy) {
  if (!d.t1 || !d.p1 || raw_t == 0x80000U || raw_p == 0x80000U ||
      raw_t > 0xfffffU || raw_p > 0xfffffU) return false;
  // Bosch DS001 rev 1.26 section 8.1, not the fixed-point formula.
  // Keep fine in double to avoid integer overflow for arbitrary trim words.
  const double v1 = (static_cast<double>(raw_t) / 16384.0 -
                     d.t1 / 1024.0) * d.t2;
  const double term = static_cast<double>(raw_t) / 131072.0 - d.t1 / 8192.0;
  const double v2 = term * term * d.t3;
  const double fine = v1 + v2;
  const double celsius = fine / 5120.0;
  double a = fine / 2.0 - 64000.0;
  double b = a * a * d.p6 / 32768.0;
  b = b + a * d.p5 * 2.0;
  b = b / 4.0 + d.p4 * 65536.0;
  a = (d.p3 * a * a / 524288.0 + d.p2 * a) / 524288.0;
  a = (1.0 + a / 32768.0) * d.p1;
  if (!std::isfinite(a) || std::fabs(a) < 1e-6) return false;
  double p = 1048576.0 - raw_p;
  p = (p - b / 4096.0) * 6250.0 / a;
  a = d.p9 * p * p / 2147483648.0;
  b = p * d.p8 / 32768.0;
  p += (a + b + d.p7) / 16.0;
  // Atmospheric range is intentionally broad. Do not report corrupt trim as
  // a sensor event or infer weather, altitude or a health measurement.
  if (!std::isfinite(p) || !std::isfinite(celsius) ||
      p < 30000 || p > 120000 || celsius < -40 || celsius > 85)
    return false;
  full_accuracy = celsius >= 0.0 && celsius <= 65.0 &&
                  p >= 30000.0 && p <= 110000.0;
  temp_centi = static_cast<int>(std::round(celsius * 100));
  pressure_pa = static_cast<unsigned>(std::round(p));
  return true;
}
inline bool bmp280_compensate(const Bmp280Trim& d, std::uint32_t raw_t,
                             std::uint32_t raw_p, int& temp_centi,
                             unsigned& pressure_pa) {
  bool ignored = false;
  return bmp280_compensate(d, raw_t, raw_p, temp_centi, pressure_pa, ignored);
}
inline std::uint32_t bmp280_raw20(const std::uint8_t* b, std::size_t size) {
  // Use the existing disabled-conversion sentinel for an incomplete word.
  if (!b || size < 3U) return 0x80000U;
  return (static_cast<std::uint32_t>(b[0]) << 12) |
         (static_cast<std::uint32_t>(b[1]) << 4) | (b[2] >> 4);
}
}  // namespace desk_robot
