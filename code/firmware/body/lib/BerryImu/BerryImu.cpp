#include "BerryImu.h"
#include <cstddef>

namespace desk_robot {

// Convert the sensor's two's-complement word without relying on C++17
// implementation-defined unsigned-to-signed narrowing at the negative rail.
static std::int16_t signed_word(std::uint16_t raw) {
  const auto value = static_cast<std::int32_t>(raw);
  return static_cast<std::int16_t>(value < 32768 ? value : value - 65536);
}

BerryModel BerryImu::identify(std::uint8_t gyro, std::uint8_t other) {
  if (gyro == 0xd4 && other == 0x49) return BerryModel::V1Lsm9ds0;
  if (gyro == 0x68 && other == 0x3d) return BerryModel::V2Lsm9ds1;
  if (gyro == 0x6a && other == 0x3d) return BerryModel::V3Lsm6dsl;
  if (gyro == 0x73 && other == 0x3d) return BerryModel::Unsupported320G;
  if (gyro == 0x68 && other == 0x00) return BerryModel::Mpu6050;
  return BerryModel::Unknown;
}

void BerryImu::decode_mpu6050(const std::uint8_t (&bytes)[14], BerryReading& sample) {
  // TEMP_OUT is already present in the same atomic 14-byte MPU sample.
  // Preserve the signed register for per-device drift characterization;
  // this does not apply an unmeasured temperature compensation curve.
  const auto temperature = static_cast<std::uint16_t>(
      (static_cast<unsigned>(bytes[6]) << 8) | bytes[7]);
  sample.temperature_raw = signed_word(temperature);
  for (int i = 0; i < 3; ++i) {
    const auto accel = static_cast<std::uint16_t>((static_cast<unsigned>(bytes[2*i]) << 8) | bytes[2*i + 1]);
    const auto gyro = static_cast<std::uint16_t>((static_cast<unsigned>(bytes[8 + 2*i]) << 8) | bytes[9 + 2*i]);
    sample.accel[i] = signed_word(accel);
    sample.gyro[i] = signed_word(gyro);
  }
}

#if defined(ARDUINO)
// The WROOM ToF adapter owns Wire initialization and its 15 ms timeout.
// Repeated-start reads share that bus; these calls never initialize another bus,
// select any TCA9548A downstream channel, or block waiting for data-ready.
bool BerryImu::read_bytes(std::uint8_t address, std::uint8_t reg,
                         std::uint8_t* data, std::uint8_t length) {
  if (wire_ == nullptr || data == nullptr || length == 0 || length > 14) return false;
  wire_->beginTransmission(address);
  const bool wrote = wire_->write(reg) == 1;
  const bool acknowledged = wire_->endTransmission(!wrote) == 0;
  if (!wrote || !acknowledged) return false;
  if (wire_->requestFrom(address, static_cast<size_t>(length), true) != length)
    return false;
  for (std::uint8_t i = 0; i < length; ++i) {
    const int n = wire_->read();
    if (n < 0) return false;
    data[i] = static_cast<std::uint8_t>(n);
  }
  return true;
}

bool BerryImu::write_byte(std::uint8_t address, std::uint8_t reg,
                         std::uint8_t value) {
  if (wire_ == nullptr) return false;
  wire_->beginTransmission(address);
  const bool wrote = wire_->write(reg) == 1 && wire_->write(value) == 1;
  const bool acknowledged = wire_->endTransmission(true) == 0;
  return wrote && acknowledged;
}

bool BerryImu::begin(TwoWire& wire, BerryModel model,
                    std::uint8_t gyro_address, std::uint8_t extra_address) {
  wire_ = &wire;
  configured_ = false;
  reading_ = BerryReading{};
  ever_polled_ = false;
  if (model == BerryModel::Unknown || model == BerryModel::Unsupported320G) return false;
  if (model == BerryModel::Mpu6050) {
    if ((gyro_address != 0x68 && gyro_address != 0x69) || extra_address != 0x00) return false;
  } else if ((gyro_address != 0x6a && gyro_address != 0x6b) ||
             (extra_address != 0x1c && extra_address != 0x1d && extra_address != 0x1e)) {
    return false;
  }
  // Revalidate both selected Berry identities before any configuration write.
  // The earlier ToF probe is discovery, not a guarantee the devices remain
  // present. Reuse its classifier and do not scan or select mux channels.
  if (model != BerryModel::Mpu6050) {
    std::uint8_t gyro_who = 0, extra_who = 0;
    if (!read_bytes(gyro_address, 0x0f, &gyro_who, 1) ||
        !read_bytes(extra_address, 0x0f, &extra_who, 1) ||
        identify(gyro_who, extra_who) != model) return false;
  }
  reading_.model = model;
  gyro_address_ = gyro_address;
  extra_address_ = extra_address;

  // Limited data rates, raw telemetry only, and no magnetometer/pressure
  // configuration. Register meanings follow OzzMaker's original Arduino
  // BerryIMU variant definitions. Physical axes are NOT yet calibrated.
  const auto matches = [this](std::uint8_t address, std::uint8_t reg,
                              std::uint8_t expected) {
    std::uint8_t actual = 0;
    return read_bytes(address, reg, &actual, 1) && actual == expected;
  };
  const auto write_verified = [this, &matches](std::uint8_t address,
                                                std::uint8_t reg,
                                                std::uint8_t value) {
    return write_byte(address, reg, value) && matches(address, reg, value);
  };
  bool ok = false;
  if (reading_.model == BerryModel::Mpu6050) {
    // Official InvenSense RM-MPU-6000A register map, not BerryIMU registers.
    // Wake from default sleep; all six axes; 1 kHz internal sample with
    // DLPF=3, +/-2 g and +/-250 degrees/s. No DMP or extra task.
    // Confirm the selected device before writing to it; no second bus scan.
    ok = matches(gyro_address_, 0x75, 0x68) &&
         write_byte(gyro_address_, 0x6b, 0x01) &&
         write_byte(gyro_address_, 0x6c, 0x00) &&
         write_byte(gyro_address_, 0x1a, 0x03) &&
         write_byte(gyro_address_, 0x19, 0x09) &&  // output rate 100Hz
         write_byte(gyro_address_, 0x1b, 0x00) &&
         write_byte(gyro_address_, 0x1c, 0x00) &&
         // Manufacturer MPU-6000/6050 FF_THR 0x1D: 2 mg/LSB;
         // FF_DUR 0x1E: 1 ms/LSB. These 300 mg / 40 ms values are
         // diagnostic candidates, NOT device-calibrated fall detection.
         // Reuse the silicon's 1 kHz FF counter instead of inventing a
         // second Mac-side gyro/accel filter at 20 Hz.
         write_byte(gyro_address_, 0x1d, 150) &&
         write_byte(gyro_address_, 0x1e, 40) &&
         // Read INT_STATUS (not other registers) to clear the latched FF
         // event. This board uses no MPU auxiliary I2C bypass or INT wire.
         write_byte(gyro_address_, 0x37, 0x00) &&
         write_byte(gyro_address_, 0x38, 0x80);
    // ACK alone cannot establish the scale, cadence or native low-g setup.
    // Verify every setting before publishing samples under MPU6050 units.
    ok = ok && matches(gyro_address_, 0x6b, 0x01) &&
         matches(gyro_address_, 0x6c, 0x00) &&
         matches(gyro_address_, 0x1a, 0x03) &&
         matches(gyro_address_, 0x19, 0x09) &&
         matches(gyro_address_, 0x1b, 0x00) &&
         matches(gyro_address_, 0x1c, 0x00) &&
         matches(gyro_address_, 0x1d, 150) &&
         matches(gyro_address_, 0x1e, 40) &&
         matches(gyro_address_, 0x37, 0x00) &&
         matches(gyro_address_, 0x38, 0x80);
  } else if (reading_.model == BerryModel::V1Lsm9ds0) {
    // LSM9DS0 CTRL_REG1_XM bit 3 (DocID024763 table 70)
    // and CTRL_REG4_G bit 7 enable
    // block-data-update on both six-byte reads. Without gyro BDU,
    // the sensor may update an MSB between the LSB/MSB I2C transfers.
    // The 245 dps full-scale setting remains unchanged (FS=00).
    ok = write_verified(extra_address_, 0x20, 0x6f) &&  // 100Hz XYZ + XM BDU
         write_verified(extra_address_, 0x21, 0x00) &&  // +/-2g
         write_verified(gyro_address_, 0x20, 0x0f) &&   // 95Hz XYZ gyro
         write_verified(gyro_address_, 0x23, 0x80);    // gyro BDU + 245dps
  } else if (reading_.model == BerryModel::V2Lsm9ds1) {
    ok = write_verified(gyro_address_, 0x22, 0x44) &&  // BDU + auto increment
         write_verified(gyro_address_, 0x1e, 0x38) &&  // XYZ gyro
         write_verified(gyro_address_, 0x1f, 0x38) &&  // XYZ accelerometer
         write_verified(gyro_address_, 0x10, 0x60) &&  // 119Hz gyro, 245dps
         write_verified(gyro_address_, 0x20, 0x60);    // 119Hz accel, +/-2g
  } else if (reading_.model == BerryModel::V3Lsm6dsl) {
    ok = write_verified(gyro_address_, 0x12, 0x44) &&  // BDU + auto increment
         write_verified(gyro_address_, 0x10, 0x40) &&  // 104Hz accel, +/-2g
         write_verified(gyro_address_, 0x11, 0x40);    // 104Hz gyro, 250dps
  }
  configured_ = ok;
  return ok;
}

// A successful I2C transaction may still contain only stuck-bus fill bytes.
// Reject the entire degenerate frame, not legitimate zero-valued axes.
template <std::size_t N>
static bool ghost_frame(const std::uint8_t (&frame)[N]) {
  if (frame[0] != 0x00 && frame[0] != 0xff) return false;
  for (const auto byte : frame) {
    if (byte != frame[0]) return false;
  }
  return true;
}

void BerryImu::poll(std::uint32_t now_ms) {
  if (!configured_ || (ever_polled_ && now_ms - last_poll_ms_ < 50U)) return;
  last_poll_ms_ = now_ms;
  ever_polled_ = true;
  if (reading_.model == BerryModel::Mpu6050) {
    std::uint8_t frame[14]{};
    if (!read_bytes(gyro_address_, 0x3b, frame, 14) || ghost_frame(frame)) {
      // An unreadable conversion cannot carry a previous IRQ/status forward
      // as evidence for this failed sample. Keep the historical event count
      // and edge state, so an interrupted read cannot duplicate an old IRQ.
      invalidate_bus();
      return;
    }
    decode_mpu6050(frame, reading_);
    // Read the MPU's native FF status AFTER the atomic six-axis sample.
    // The register is latched until read under INT_PIN_CFG=0. Polling an
    // event bit is independent of whether the current 20 Hz snapshot is
    // still near zero g. A failed optional status read never invents one.
    std::uint8_t status = 0;
    reading_.low_g_status_valid =
        read_bytes(gyro_address_, 0x3a, &status, 1) && status != 0xff;
    reading_.low_g_irq = reading_.low_g_status_valid &&
                          (status & 0x80U) != 0U;
    // INT_STATUS is read-to-clear: a second asserted poll after a prior
    // successful clear represents a newly latched observation.
    if (reading_.low_g_status_valid && reading_.low_g_irq) {
      reading_.low_g_event_seq =
          saturating_increment_u32(reading_.low_g_event_seq);
    }
    reading_.at_ms = now_ms;
    reading_.valid = true;
    return;
  }
  const std::uint8_t gyro_reg =
      reading_.model == BerryModel::V2Lsm9ds1 ? 0x18 :
      reading_.model == BerryModel::V3Lsm6dsl ? 0x22 : 0x28;
  const std::uint8_t accel_reg = 0x28;
  const std::uint8_t reg_flag =
      reading_.model == BerryModel::V3Lsm6dsl ? 0x00 : 0x80;
  std::uint8_t gyro[6]{}, accel[6]{};
  if (!read_bytes(gyro_address_, gyro_reg | reg_flag, gyro, 6) ||
      !read_bytes(reading_.model == BerryModel::V1Lsm9ds0 ?
                      extra_address_ : gyro_address_,
                  accel_reg | reg_flag, accel, 6) ||
      // Only reject identical fill across both blocks, not a stationary gyro.
      (ghost_frame(gyro) && ghost_frame(accel) && gyro[0] == accel[0])) {
    invalidate_bus();
    return;
  }
  for (int i = 0; i < 3; ++i) {
    const auto g = static_cast<std::uint16_t>(gyro[i * 2]) |
                   (static_cast<std::uint16_t>(gyro[i * 2 + 1]) << 8);
    const auto a = static_cast<std::uint16_t>(accel[i * 2]) |
                   (static_cast<std::uint16_t>(accel[i * 2 + 1]) << 8);
    reading_.gyro[i] = signed_word(static_cast<std::uint16_t>(g));
    reading_.accel[i] = signed_word(static_cast<std::uint16_t>(a));
  }
  reading_.at_ms = now_ms;
  reading_.valid = true;
}
#endif  // ARDUINO
}  // namespace desk_robot
