#include "BerryImu.h"
#include "Wire.h"
#include <iostream>
#include <stdexcept>

#define CHECK(x) do { if (!(x)) throw std::runtime_error(#x); } while (false)

static TwoWire mpu_fixture(std::uint8_t address = 0x68) {
  TwoWire wire;
  wire.set_connected(address, true);
  wire.registers[0x75] = 0x68;
  wire.registers[0x3f] = 0x40; // accel Z = 1g; zero gyro is legitimate
  return wire;
}
static TwoWire berry_fixture(desk_robot::BerryModel model,
                             std::uint8_t gyro = 0x6b, std::uint8_t extra = 0x1d) {
  using desk_robot::BerryModel;
  TwoWire wire;
  wire.set_connected(gyro, true);
  wire.set_connected(extra, true);
  wire.registers[0x0f] = model == BerryModel::V1Lsm9ds0 ? 0xd4 :
                        model == BerryModel::V2Lsm9ds1 ? 0x68 : 0x6a;
  wire.extra_registers[0x0f] = model == BerryModel::V1Lsm9ds0 ? 0x49 : 0x3d;
  // A stationary sensor has a nonzero gravity axis; leave gyro at zero.
  auto& accel = model == BerryModel::V1Lsm9ds0 ? wire.extra_registers : wire.registers;
  accel[model == BerryModel::V3Lsm6dsl ? 0x2d : 0xad] = 0x40;
  return wire;
}

static void check_identity_reinitialization() {
  using desk_robot::BerryImu;
  using desk_robot::BerryModel;
  for (const auto model : {BerryModel::Mpu6050, BerryModel::V1Lsm9ds0,
                           BerryModel::V2Lsm9ds1, BerryModel::V3Lsm6dsl}) {
    const bool mpu = model == BerryModel::Mpu6050;
    const int reg = mpu ? 0x75 : 0x0f;
    for (const std::uint8_t address : {mpu ? 0x68 : 0x6a, mpu ? 0x69 : 0x6b}) {
      const std::uint8_t extra = mpu ? 0 : 0x1d;
      for (const bool auxiliary : {false, true}) {
        if (mpu && auxiliary) continue;
        for (const int fault : {0, 1, 2, 3, 4}) {
          auto wire = mpu ? mpu_fixture(address) : berry_fixture(model, address, extra);
          if (mpu) {
            wire.registers[0x75] = 0x68;
            wire.registers[0x3f] = 0x40;
          }
          BerryImu imu;
          CHECK(imu.begin(wire, model, address, extra));
          imu.poll(100);
          CHECK(imu.fresh(100));
          wire.writes.clear();
          auto& bank = auxiliary ? wire.extra_registers : wire.registers;
          const auto identity = bank[reg];
          if (fault == 0) bank[reg] = 0;
          else if (fault == 1) bank[reg] = 0xff;
          else if (fault == 2) bank[reg] = 0x73;
          else if (fault == 3) wire.partial_read_reg = reg;
          else wire.set_connected(auxiliary ? extra : address, false);
          CHECK(!imu.begin(wire, model, address, extra));
          CHECK(wire.writes.empty() && !imu.configured());
          CHECK(!imu.reading().valid && imu.reading().at_ms == 0);
          imu.poll(150);
          CHECK(!imu.fresh(150) && wire.writes.empty());
          bank[reg] = identity;
          wire.partial_read_reg = -1;
          wire.set_connected(auxiliary ? extra : address, true);
          CHECK(imu.begin(wire, model, address, extra));
          CHECK(!imu.fresh(150));
          imu.poll(200);
          CHECK(imu.fresh(200) && imu.reading().at_ms == 200);
        }
      }
    }
  }
}

static void check_mpu_ghost_reads() {
  using desk_robot::BerryImu;
  using desk_robot::BerryModel;
  for (const auto address : {0x68, 0x69}) {
    for (const auto id : {0x00, 0xff, 0x69, 0x70}) {
      auto wire = mpu_fixture(address);
      wire.registers[0x75] = static_cast<std::uint8_t>(id);
      BerryImu imu;
      CHECK(!imu.begin(wire, BerryModel::Mpu6050, address, 0));
      CHECK(!imu.configured() && wire.writes.empty());
    }
    auto missing_id = mpu_fixture(address);
    missing_id.reject_read_reg = 0x75;
    BerryImu missing;
    CHECK(!missing.begin(missing_id, BerryModel::Mpu6050, address, 0));
    CHECK(missing_id.writes.empty());

    auto wire = mpu_fixture(address);
    BerryImu imu;
    CHECK(imu.begin(wire, BerryModel::Mpu6050, address, 0));
    wire.registers[0x3a] = 0x80;
    imu.poll(100);
    CHECK(imu.fresh(100) && imu.reading().low_g_event_seq == 1);
    for (const auto fill : {0x00, 0xff}) {
      for (int i = 0; i < 14; ++i)
        wire.registers[0x3b + i] = static_cast<std::uint8_t>(fill);
      imu.poll(fill == 0 ? 150 : 200);
      CHECK(!imu.reading().valid && !imu.reading().low_g_status_valid);
      CHECK(!imu.reading().low_g_irq && imu.reading().low_g_event_seq == 1);
      CHECK(imu.reading().at_ms == 100 && imu.reading().accel[2] == 16384);
    }
    for (int i = 0; i < 14; ++i) wire.registers[0x3b + i] = 0;
    wire.registers[0x3f] = 0x40;
    wire.registers[0x3a] = 0xff;
    imu.poll(250);
    CHECK(imu.fresh(250) && !imu.reading().low_g_status_valid);
    CHECK(!imu.reading().low_g_irq && imu.reading().low_g_event_seq == 1);
    wire.registers[0x3a] = 0x80;
    imu.poll(300);
    CHECK(imu.fresh(300) && imu.reading().low_g_status_valid);
    CHECK(imu.reading().low_g_irq && imu.reading().low_g_event_seq == 2);
    imu.poll(350);
    CHECK(imu.fresh(350) && !imu.reading().low_g_irq);
    CHECK(imu.reading().gyro[0] == 0 && imu.reading().accel[2] == 16384);
  }
}

static void check_st_ghost_reads() {
  using desk_robot::BerryImu;
  using desk_robot::BerryModel;
  for (const auto model : {BerryModel::V1Lsm9ds0, BerryModel::V2Lsm9ds1,
                           BerryModel::V3Lsm6dsl}) {
    const bool v1 = model == BerryModel::V1Lsm9ds0;
    const bool v3 = model == BerryModel::V3Lsm6dsl;
    const unsigned gyro_reg = v1 ? 0xa8U : (v3 ? 0x22U : 0x98U);
    const unsigned accel_reg = v3 ? 0x28U : 0xa8U;
    auto wire = berry_fixture(model);
    auto& accel = v1 ? wire.extra_registers : wire.registers;
    BerryImu imu;
    CHECK(imu.begin(wire, model, 0x6b, 0x1d));
    imu.poll(0xffffffd0U);
    CHECK(imu.fresh(0xffffffd0U));
    CHECK(imu.reading().accel[2] == 16384 && imu.reading().gyro[0] == 0);
    CHECK(imu.fresh(152U) && !imu.fresh(153U));
    for (unsigned i = 0; i < 6; ++i) {
      wire.registers[gyro_reg + i] = 0;
      accel[accel_reg + i] = 0;
    }
    imu.poll(1U); // 49 ms: no acquisition yet
    CHECK(imu.fresh(1U) && imu.reading().at_ms == 0xffffffd0U);
    imu.poll(2U); // 50 ms: reject uniform zero across both blocks
    CHECK(!imu.fresh(2U) && !imu.reading().valid);
    CHECK(imu.reading().at_ms == 0xffffffd0U && imu.reading().accel[2] == 16384);
    for (unsigned i = 0; i < 6; ++i) {
      wire.registers[gyro_reg + i] = 0xff;
      accel[accel_reg + i] = 0xff;
    }
    imu.poll(52U);
    CHECK(!imu.fresh(52U) && imu.reading().at_ms == 0xffffffd0U);
    // A uniform gyro block alone is not a bad six-axis sample.
    accel[accel_reg + 5] = 0x7f;
    imu.poll(102U);
    CHECK(imu.fresh(102U) && imu.reading().at_ms == 102U);
    CHECK(imu.reading().gyro[0] == -1 && imu.reading().accel[2] == 32767);
    CHECK(!imu.reading().low_g_status_valid && !imu.reading().low_g_irq);
    CHECK(imu.reading().low_g_event_seq == 0U);
  }
}

static void check_lsm9ds0_bdu_reinitialization() {
  using desk_robot::BerryImu;
  using desk_robot::BerryModel;
  // Both independent BDU registers must be proven again after reinit.
  // An ACK or a previous good sample is not evidence of current setup.
  for (const int reg : {0x20, 0x23}) {
    for (const int fault : {0, 1, 2}) {
      auto wire = berry_fixture(BerryModel::V1Lsm9ds0);
      BerryImu imu;
      CHECK(imu.begin(wire, BerryModel::V1Lsm9ds0, 0x6b, 0x1d));
      wire.extra_registers[0xa8] = 0x12;
      wire.registers[0xa8] = 0x34;
      imu.poll(100);
      CHECK(imu.fresh(100));
      CHECK(imu.reading().accel[0] == 0x12 && imu.reading().gyro[0] == 0x34);
      if (fault == 0) {
        // Preserve all other bits; only the required BDU bit is missing.
        if (reg == 0x20) wire.extra_registers[reg] = 0x67;
        else wire.registers[reg] = 0x00;
        wire.ignore_write_reg = reg;
      } else if (fault == 1) {
        wire.reject_read_reg = reg;
      } else {
        wire.partial_read_reg = reg;
      }
      CHECK(!imu.begin(wire, BerryModel::V1Lsm9ds0, 0x6b, 0x1d));
      CHECK(!imu.configured() && !imu.reading().valid);
      imu.poll(150);
      CHECK(!imu.fresh(150) && imu.reading().at_ms == 0U);
      wire.ignore_write_reg = wire.reject_read_reg = wire.partial_read_reg = -1;
      CHECK(imu.begin(wire, BerryModel::V1Lsm9ds0, 0x6b, 0x1d));
      CHECK(!imu.fresh(150));
      imu.poll(200);
      CHECK(imu.fresh(200) && imu.reading().at_ms == 200U);
    }
  }
}

static void check_wire_disconnect() {
  for (const std::uint8_t address : {0x68, 0x69, 0x6b, 0x1d}) {
    TwoWire wire;
    wire.set_connected(address, true);
    auto& bank = address < 0x20 ? wire.extra_registers : wire.registers;
    const auto select = [&wire, address](std::uint8_t reg) {
      wire.beginTransmission(address);
      CHECK(wire.write(reg) == 1);
      CHECK(wire.endTransmission(false) == 0);
    };
    const auto write = [&wire, address](std::uint8_t value) {
      wire.beginTransmission(address);
      CHECK(wire.write(0x20) == 1 && wire.write(value) == 1);
      return wire.endTransmission(true);
    };
    bank[0x3b] = 0x40;
    bank[0x3a] = 0x80;
    CHECK(write(0x12) == 0);
    select(0x3b);
    CHECK(wire.requestFrom(address, 14) == 14);
    CHECK(wire.read() == 0x40 && wire.available() == 13);
    select(0x3a);
    wire.set_connected(address, false);
    CHECK(wire.requestFrom(address, 1) == 0);
    CHECK(wire.available() == 0 && wire.read() == -1);
    CHECK(bank[0x3a] == 0x80);
    CHECK(write(0x34) == 2);
    CHECK(bank[0x20] == 0x12 && wire.writes.size() == 1);
    select(0x3b);
    CHECK(wire.requestFrom(address, 14) == 0);
    // Disconnecting one address must not disable the entire bus.
    const std::uint8_t other = address == 0x1d ? 0x6b : 0x1d;
    wire.set_connected(other, true);
    wire.beginTransmission(other);
    CHECK(wire.write(0x21) == 1 && wire.write(0x56) == 1);
    CHECK(wire.endTransmission(true) == 0);
    wire.set_connected(address, true);
    CHECK(wire.requestFrom(address, 14) == 0); // no pending transfer
    select(0x3b);
    CHECK(wire.requestFrom(address, 14) == 14 && wire.read() == 0x40);
    CHECK(write(0x34) == 0 && bank[0x20] == 0x34);
  }
}

static void check_unconfigured_wire() {
  TwoWire wire;
  wire.registers[0x75] = 0x68;
  wire.registers[0x3f] = 0x40;
  desk_robot::BerryImu imu;
  CHECK(!imu.begin(wire, desk_robot::BerryModel::Mpu6050, 0x68, 0));
  CHECK(!imu.configured() && wire.writes.empty());
  imu.poll(50);
  CHECK(!imu.fresh(50));
  wire.registers[0x3a] = 0x80;
  const auto select = [&wire](std::uint8_t address, std::uint8_t reg) {
    wire.beginTransmission(address);
    CHECK(wire.write(reg) == 1);
    CHECK(wire.endTransmission(false) == 0);
  };
  select(0x68, 0x3a);
  CHECK(wire.requestFrom(0x68, 1) == 0);
  CHECK(wire.available() == 0 && wire.read() == -1);
  CHECK(wire.registers[0x3a] == 0x80);
  wire.beginTransmission(0x68);
  CHECK(wire.write(0x3a) == 1 && wire.write(0) == 1);
  CHECK(wire.endTransmission(true) == 2);
  CHECK(wire.writes.empty() && wire.registers[0x3a] == 0x80);
  wire.set_connected(0x68, true);
  select(0x68, 0x3a);
  CHECK(wire.requestFrom(0x68, 1) == 1 && wire.read() == 0x80);
  select(0x68, 0x3a);
  CHECK(wire.requestFrom(0x68, 1) == 1 && wire.read() == 0);
  select(0x69, 0x3a);
  CHECK(wire.requestFrom(0x69, 1) == 0);
  select(0x68, 0xff);
  CHECK(wire.requestFrom(0x68, 2) == 0);
  CHECK(wire.available() == 0 && wire.read() == -1);
  CHECK(imu.begin(wire, desk_robot::BerryModel::Mpu6050, 0x68, 0));
  imu.poll(100);
  CHECK(imu.fresh(100) && imu.reading().accel[2] == 16384);
}

static void check_header_freshness_boundaries() {
  using desk_robot::BerryImu;
  using desk_robot::BerryModel;
  for (const std::uint32_t start : {0U, 1000U, 0xffffff9bU, 0xffffffffU}) {
    TwoWire wire;
    wire.set_connected(0x68, true);
    wire.registers[0x75] = 0x68;
    wire.registers[0x3f] = 0x40;
    BerryImu imu;
    const auto& initial = imu.reading();
    CHECK(initial.model == BerryModel::Unknown && !initial.valid);
    CHECK(initial.at_ms == 0U && initial.temperature_raw == 0);
    CHECK(!initial.low_g_status_valid && !initial.low_g_irq);
    CHECK(initial.low_g_event_seq == 0U);
    for (unsigned i = 0; i < 3; ++i) {
      CHECK(initial.accel[i] == 0 && initial.gyro[i] == 0);
    }
    CHECK(!imu.configured() && !imu.fresh(start));
    CHECK(imu.begin(wire, BerryModel::Mpu6050, 0x68, 0));
    CHECK(imu.configured() && !imu.fresh(start));
    imu.poll(start);
    CHECK(imu.reading().at_ms == start && imu.fresh(start));
    CHECK(!imu.fresh(start - 1U));
    CHECK(imu.fresh(start + 199U));
    CHECK(imu.fresh(start + 200U));
    CHECK(!imu.fresh(start + 201U));
    CHECK(!imu.fresh(start + 0x80000000U));
    imu.invalidate_bus();
    CHECK(!imu.fresh(start + 200U));
    CHECK(imu.reading().at_ms == start);
    CHECK(imu.begin(wire, BerryModel::Mpu6050, 0x68, 0));
    CHECK(!imu.fresh(start + 201U));
    imu.poll(start + 201U);
    CHECK(imu.fresh(start + 201U));
  }
}

static void check_wire_address_isolation() {
  for (const auto first : {0x68, 0x69, 0x1c, 0x1d}) {
    const std::uint8_t a = static_cast<std::uint8_t>(first);
    const std::uint8_t b = a == 0x68 ? 0x69 : a == 0x69 ? 0x68 :
                           a == 0x1c ? 0x1d : 0x1c;
    TwoWire wire;
    wire.set_connected(a, true);
    wire.set_connected(b, true);
    auto& legacy = a < 0x20 ? wire.extra_registers : wire.registers;
    legacy[0x20] = 0x12;
    const auto read = [](TwoWire& bus, std::uint8_t address, std::uint8_t reg) {
      bus.beginTransmission(address);
      CHECK(bus.write(reg) == 1 && bus.endTransmission(false) == 0);
      CHECK(bus.requestFrom(address, 1) == 1);
      return bus.read();
    };
    CHECK(read(wire, b, 0x20) == 0);
    wire.beginTransmission(b);
    CHECK(wire.write(0x20) == 1 && wire.write(0x34) == 1);
    CHECK(wire.endTransmission() == 0);
    CHECK(read(wire, a, 0x20) == 0x12);
    CHECK(read(wire, b, 0x20) == 0x34);
    wire.set_connected(a, false);
    CHECK(read(wire, b, 0x20) == 0x34);
    wire.set_connected(a, true);
    CHECK(read(wire, a, 0x20) == 0x12);
    if (a >= 0x68) {
      wire.registers_for(a)[0x3a] = 0x80;
      wire.registers_for(b)[0x3a] = 0x10;
      CHECK(read(wire, b, 0x3a) == 0x10);
      CHECK(read(wire, a, 0x3a) == 0x80);
      CHECK(read(wire, b, 0x3a) == 0);
      CHECK(read(wire, a, 0x3a) == 0);
    }
  }
}

int main() {
  try {
    check_wire_address_isolation();
    check_header_freshness_boundaries();
    check_unconfigured_wire();
    check_identity_reinitialization();
    check_wire_disconnect();
    check_mpu_ghost_reads();
    check_st_ghost_reads();
    check_lsm9ds0_bdu_reinitialization();
    using desk_robot::BerryImu;
    using desk_robot::BerryModel;
    // External bus loss must invalidate current IRQ evidence, but preserve
    // the historical counter and edge fence across uint32_t rollover.
    {
      auto wire = mpu_fixture(0x69);
      BerryImu imu;
      CHECK(imu.begin(wire, BerryModel::Mpu6050, 0x69, 0));
      wire.registers[0x3a] = 0x80;
      imu.poll(0xffffffd0U);
      CHECK(imu.fresh(0xffffffd0U));
      CHECK(imu.reading().low_g_irq && imu.reading().low_g_event_seq == 1U);
      imu.invalidate_bus();
      CHECK(!imu.fresh(0xffffffd1U));
      CHECK(!imu.reading().low_g_status_valid && !imu.reading().low_g_irq);
      CHECK(imu.reading().low_g_event_seq == 1U);
      CHECK(imu.reading().at_ms == 0xffffffd0U);
      wire.registers[0x3a] = 0x80;
      imu.poll(2U); // 50 ms across rollover
      CHECK(imu.fresh(2U) && imu.reading().low_g_irq);
      CHECK(imu.reading().low_g_event_seq == 2U);
      imu.poll(52U);
      CHECK(!imu.reading().low_g_irq);
      wire.registers[0x3a] = 0x80;
      imu.poll(102U);
      CHECK(imu.reading().low_g_event_seq == 3U);
    }

    // An ACK without verified scale, rate or power configuration must
    // not permit calibrated MPU6050 data or any fresh sample.
    for (int reg : {0x6b, 0x6c, 0x19, 0x1a, 0x1b, 0x1c}) {
      auto unreadable = mpu_fixture();
      unreadable.reject_read_reg = reg;
      BerryImu candidate;
      CHECK(!candidate.begin(unreadable, BerryModel::Mpu6050, 0x68, 0));
      CHECK(!candidate.configured());
      candidate.poll(100);
      CHECK(!candidate.fresh(100));

      auto ignored = mpu_fixture();
      ignored.ignore_write_reg = reg;
      ignored.registers[reg] = 0xff;
      CHECK(!candidate.begin(ignored, BerryModel::Mpu6050, 0x68, 0));
      CHECK(!candidate.configured());
      candidate.poll(150);
      CHECK(!candidate.fresh(150));
    }

    // All retained ST variants must verify configuration before publishing
    // raw diagnostic axes. Their counts must not acquire MPU low-g metadata.
    for (const auto model : {BerryModel::V1Lsm9ds0, BerryModel::V2Lsm9ds1,
                             BerryModel::V3Lsm6dsl}) {
      const bool v1 = model == BerryModel::V1Lsm9ds0;
      const bool v3 = model == BerryModel::V3Lsm6dsl;
      const std::uint8_t gyro_reg = v1 ? 0xa8 : (v3 ? 0x22 : 0x98);
      const std::uint8_t accel_reg = v3 ? 0x28 : 0xa8;
      const int config_reg = v1 ? 0x23 : (v3 ? 0x12 : 0x22);
      auto ignored = berry_fixture(model);
      ignored.ignore_write_reg = config_reg;
      BerryImu candidate;
      CHECK(!candidate.begin(ignored, model, 0x6b, 0x1d));
      CHECK(!candidate.configured());
      candidate.poll(100);
      CHECK(!candidate.fresh(100));
      auto unreadable = berry_fixture(model);
      unreadable.reject_read_reg = config_reg;
      CHECK(!candidate.begin(unreadable, model, 0x6b, 0x1d));
      CHECK(!candidate.configured());

      auto sample_wire = berry_fixture(model);
      CHECK(candidate.begin(sample_wire, model, 0x6b, 0x1d));
      auto& accel_bank = v1 ? sample_wire.extra_registers : sample_wire.registers;
      // Distinct signed rails and asymmetric words expose swaps and sign errors.
      const std::uint8_t gyro_bytes[6] = {0x00, 0x80, 0xff, 0x7f, 0x34, 0x12};
      const std::uint8_t accel_bytes[6] = {0xff, 0xff, 0x01, 0x00, 0x00, 0xc0};
      for (unsigned i = 0; i < 6; ++i) {
        sample_wire.registers[gyro_reg + i] = gyro_bytes[i];
        accel_bank[accel_reg + i] = accel_bytes[i];
      }
      candidate.poll(100);
      CHECK(candidate.fresh(100));
      const auto& r = candidate.reading();
      CHECK(r.model == model);
      CHECK(r.gyro[0] == -32768 && r.gyro[1] == 32767 && r.gyro[2] == 4660);
      CHECK(r.accel[0] == -1 && r.accel[1] == 1 && r.accel[2] == -16384);
      CHECK(!r.low_g_status_valid && !r.low_g_irq && r.low_g_event_seq == 0U);
      CHECK(r.temperature_raw == 0);
      sample_wire.partial_read_reg = accel_reg;
      candidate.poll(150);
      CHECK(!candidate.fresh(150) && r.at_ms == 100U);
      CHECK(r.gyro[0] == -32768 && r.accel[2] == -16384);
      sample_wire.partial_read_reg = -1;
      candidate.poll(200);
      CHECK(candidate.fresh(200) && r.at_ms == 200U);
    }

    auto wire = berry_fixture(BerryModel::V1Lsm9ds0);
    BerryImu imu;
    CHECK(imu.begin(wire, BerryModel::V1Lsm9ds0, 0x6b, 0x1d));
    CHECK(imu.configured());
    CHECK(wire.writes.size() == 4);
    CHECK(wire.wrote(0x1d, 0x20, 0x6f)); // 100 Hz + XYZ + XM BDU bit 3
    CHECK(!wire.wrote(0x1d, 0x20, 0x67)); // bit 2 is AZEN, not BDU
    CHECK(wire.wrote(0x1d, 0x21, 0x00)); // +/-2 g unchanged
    CHECK(wire.wrote(0x6b, 0x20, 0x0f)); // gyro XYZ enabled
    CHECK(wire.wrote(0x6b, 0x23, 0x80)); // gyro BDU bit 7 set
    CHECK(!wire.wrote(0x6b, 0x23, 0x00)); // reject torn sample config

    // A failed configuration transaction must not enable telemetry.
    auto failed_wire = berry_fixture(BerryModel::V1Lsm9ds0);
    failed_wire.reject_writes = true;
    BerryImu failed;
    CHECK(!failed.begin(failed_wire, BerryModel::V1Lsm9ds0,
                        0x6b, 0x1d));
    CHECK(!failed.configured());
    CHECK(failed_wire.writes.empty());

    // Wrong chip/addresses must not talk on the bus.
    TwoWire invalid_wire;
    BerryImu invalid;
    CHECK(!invalid.begin(invalid_wire, BerryModel::V1Lsm9ds0,
                         0x68, 0x1d));
    CHECK(invalid_wire.writes.empty());
    // Real MPU register sequencing, adapted from InvenSense and i2cdevlib.
    auto mpu_wire = mpu_fixture();
    BerryImu mpu;
    CHECK(mpu.begin(mpu_wire, BerryModel::Mpu6050, 0x68, 0x00));
    CHECK(mpu.configured());
    CHECK(mpu_wire.wrote(0x68, 0x1d, 150)); // 300 mg candidate
    CHECK(mpu_wire.wrote(0x68, 0x1e, 40));  // 40 ms candidate
    CHECK(mpu_wire.wrote(0x68, 0x37, 0x00)); // status-only clear
    CHECK(mpu_wire.wrote(0x68, 0x38, 0x80)); // native FF enable
    mpu.poll(100);
    CHECK(mpu.reading().valid && mpu.reading().low_g_status_valid);
    CHECK(!mpu.reading().low_g_irq);
    CHECK(mpu.reading().low_g_event_seq == 0U);
    mpu_wire.registers[0x3a] = 0x80;
    mpu.poll(150);
    CHECK(mpu.reading().low_g_irq && mpu.reading().low_g_event_seq == 1U);
    mpu_wire.registers[0x3a] = 0x80;
    mpu.poll(200);
    CHECK(mpu.reading().low_g_event_seq == 2U); // consecutive read-to-clear assertion
    mpu.poll(250); // INT_STATUS was cleared on read
    CHECK(!mpu.reading().low_g_irq);
    CHECK(mpu.reading().low_g_event_seq == 2U);
    mpu_wire.registers[0x3a] = 0x80;
    mpu.poll(300);
    CHECK(mpu.reading().low_g_event_seq == 3U);
    mpu_wire.reject_read_reg = 0x3a;
    mpu.poll(350);
    CHECK(mpu.reading().valid && !mpu.reading().low_g_status_valid);
    CHECK(!mpu.reading().low_g_irq);
    CHECK(mpu.reading().low_g_event_seq == 3U);
    mpu_wire.reject_read_reg = -1;
    mpu.poll(400);
    CHECK(mpu.reading().low_g_status_valid && !mpu.reading().low_g_irq);
    mpu_wire.registers[0x3a] = 0x80;
    mpu.poll(450);
    CHECK(mpu.reading().low_g_event_seq == 4U);

    // An unreadable 14-byte conversion must invalidate the current low-g
    // status as well as the sample. A recovery with a newly read latched IRQ
    // increments the saturating read-to-clear sequence without replaying on clear.
    mpu_wire.reject_read_reg = 0x3b;
    mpu.poll(500);
    CHECK(!mpu.reading().valid);
    CHECK(!mpu.reading().low_g_status_valid);
    CHECK(!mpu.reading().low_g_irq);
    CHECK(mpu.reading().low_g_event_seq == 4U);
    mpu_wire.reject_read_reg = -1;
    mpu_wire.registers[0x3a] = 0x80;
    mpu.poll(550);
    CHECK(mpu.reading().valid && mpu.reading().low_g_status_valid);
    CHECK(mpu.reading().low_g_irq);
    CHECK(mpu.reading().low_g_event_seq == 5U);
    mpu.poll(600); // successful clear of the retained IRQ
    CHECK(mpu.reading().valid && !mpu.reading().low_g_irq);
    CHECK(mpu.reading().low_g_event_seq == 5U);
    mpu_wire.registers[0x3a] = 0x80;
    mpu.poll(649); // 49ms cadence guard still skips poll
    CHECK(mpu.reading().low_g_event_seq == 5U);
    mpu.poll(650);
    CHECK(mpu.reading().low_g_event_seq == 6U);
    CHECK(desk_robot::saturating_increment_u32(0xfffffffeU) == 0xffffffffU);
    CHECK(desk_robot::saturating_increment_u32(0xffffffffU) == 0xffffffffU);

    // This driver polls direct output registers, not a FIFO. MPU6050
    // INT_STATUS bit 4 (FIFO_OFLOW_INT) must not be mistaken for bit 7
    // (FF_INT), nor invalidate or replace a successful direct conversion.
    // Synthetic status bits exercise decoding, not actual FIFO draining.
    auto direct_wire = mpu_fixture();
    BerryImu direct;
    CHECK(direct.begin(direct_wire, BerryModel::Mpu6050, 0x68, 0x00));
    for (const auto& write : direct_wire.writes) {
      CHECK(write.reg != 0x23); // FIFO_EN not configured
      CHECK(write.reg != 0x6a); // USER_CTRL FIFO_EN/reset not configured
    }
    direct_wire.registers[0x3b] = 0x40; // accel X = 16384
    direct_wire.registers[0x45] = 0xff; // gyro Y = -128
    direct_wire.registers[0x46] = 0x80;
    direct.poll(100);
    CHECK(direct.fresh(100));
    CHECK(direct.reading().accel[0] == 16384);
    CHECK(direct.reading().gyro[1] == -128);
    direct_wire.registers[0x3a] = 0x10;
    direct_wire.registers[0x3b] = 0x20; // new direct sample
    direct.poll(150);
    CHECK(direct.fresh(150) && direct.reading().at_ms == 150U);
    CHECK(direct.reading().accel[0] == 8192);
    CHECK(direct.reading().gyro[1] == -128);
    CHECK(direct.reading().low_g_status_valid && !direct.reading().low_g_irq);
    CHECK(direct.reading().low_g_event_seq == 0U);
    CHECK(direct_wire.registers[0x3a] == 0U); // clear on status read
    direct_wire.registers[0x3a] = 0x90; // simultaneous FF and overflow
    direct.poll(200);
    CHECK(direct.fresh(200) && direct.reading().at_ms == 200U);
    CHECK(direct.reading().low_g_irq && direct.reading().low_g_event_seq == 1U);
    direct_wire.registers[0x3a] = 0x10;
    direct_wire.reject_read_reg = 0x3b;
    direct.poll(250);
    CHECK(!direct.fresh(250));
    CHECK(direct.reading().at_ms == 200U); // no invented fresh sample
    CHECK(direct.reading().accel[0] == 8192);
    CHECK(direct.reading().gyro[1] == -128);
    CHECK(!direct.reading().low_g_status_valid && !direct.reading().low_g_irq);
    CHECK(direct.reading().low_g_event_seq == 1U);
    direct_wire.reject_read_reg = -1;
    direct_wire.registers[0x3b] = 0x10;
    direct.poll(300);
    CHECK(direct.fresh(300) && direct.reading().at_ms == 300U);
    CHECK(direct.reading().accel[0] == 4096);
    CHECK(direct.reading().gyro[1] == -128);
    CHECK(direct.reading().low_g_status_valid && !direct.reading().low_g_irq);
    CHECK(direct.reading().low_g_event_seq == 1U);

    // Wire fills RX at transfer time, not when the CPU later drains it.
    // A wrong repeated START address leaves the pending transfer and old
    // RX intact; a subsequent matching failed read must clear that RX.
    {
      TwoWire transfer;
      transfer.set_connected(0x68, true);
      const auto select = [&transfer](std::uint8_t reg) {
        transfer.beginTransmission(0x68);
        CHECK(transfer.write(reg) == 1);
        CHECK(transfer.endTransmission(false) == 0);
      };
      transfer.registers[0x3a] = 0x80;
      select(0x3a);
      CHECK(transfer.requestFrom(0x68, 0) == 0);
      CHECK(transfer.registers[0x3a] == 0x80);
      select(0x3a);
      CHECK(transfer.requestFrom(0x68, 1) == 1);
      CHECK(transfer.registers[0x3a] == 0);
      transfer.registers[0x3a] = 0x10;
      CHECK(transfer.read() == 0x80);
      CHECK(transfer.registers[0x3a] == 0x10);
      select(0x3a);
      CHECK(transfer.requestFrom(0x69, 1) == 0);
      CHECK(transfer.requestFrom(0x68, 1) == 1);
      CHECK(transfer.read() == 0x10);
      transfer.registers[0x3b] = 0x40;
      select(0x3b);
      CHECK(transfer.requestFrom(0x68, 14) == 14);
      transfer.registers[0x3b] = 0x20;
      CHECK(transfer.read() == 0x40);
      CHECK(transfer.available() == 13);
      select(0x3b);
      CHECK(transfer.requestFrom(0x69, 14) == 0);
      CHECK(transfer.available() == 13);
      transfer.reject_read_reg = 0x3b;
      CHECK(transfer.requestFrom(0x68, 14) == 0);
      CHECK(transfer.available() == 0 && transfer.read() == -1);
    }

    // Both host Wire fakes defer malformed repeated START validation until
    // requestFrom. Wrong-address reads preserve RX; a matching failure clears it.
    for (unsigned length : {0U, 2U, 3U}) {
      TwoWire transfer;
      transfer.set_connected(0x68, true);
      transfer.registers[0x3a] = 0x80;
      transfer.beginTransmission(0x68);
      CHECK(transfer.write(0x3b) == 1);
      CHECK(transfer.endTransmission(false) == 0);
      CHECK(transfer.requestFrom(0x68, 1) == 1);
      transfer.beginTransmission(0x68);
      for (unsigned i = 0; i < length; ++i)
        CHECK(transfer.write(0x3a) == 1);
      CHECK(transfer.endTransmission(false) == 0);
      CHECK(transfer.requestFrom(0x69, 1) == 0);
      CHECK(transfer.available() == 1);
      CHECK(transfer.requestFrom(0x68, 1) == 0);
      CHECK(transfer.available() == 0 && transfer.read() == -1);
      CHECK(transfer.registers[0x3a] == 0x80 && transfer.writes.empty());
      transfer.beginTransmission(0x68);
      CHECK(transfer.write(0x3a) == 1);
      CHECK(transfer.endTransmission(false) == 0);
      CHECK(transfer.requestFrom(0x68, 1) == 1);
      CHECK(transfer.read() == 0x80 && transfer.registers[0x3a] == 0);
    }

    // The fake must not leak stale RX bytes after a failed acquisition.
    TwoWire fault_wire;
    fault_wire.set_connected(0x68, true);
    fault_wire.registers[0x3b] = 0x40;
    fault_wire.beginTransmission(0x68);
    CHECK(fault_wire.write(0x3b) == 1);
    CHECK(fault_wire.endTransmission(false) == 0);
    CHECK(fault_wire.requestFrom(0x68, 14) == 14);
    CHECK(fault_wire.available() == 14);
    fault_wire.reject_read_reg = 0x3b;
    fault_wire.beginTransmission(0x68);
    CHECK(fault_wire.write(0x3b) == 1);
    CHECK(fault_wire.endTransmission(false) == 0);
    CHECK(fault_wire.requestFrom(0x68, 14) == 0);
    CHECK(fault_wire.available() == 0 && fault_wire.read() == -1);
    fault_wire.reject_read_reg = -1;
    fault_wire.partial_read_reg = 0x3b;
    fault_wire.beginTransmission(0x68);
    CHECK(fault_wire.write(0x3b) == 1);
    CHECK(fault_wire.endTransmission(false) == 0);
    CHECK(fault_wire.requestFrom(0x68, 14) == 13);
    for (int i = 0; i < 13; ++i) CHECK(fault_wire.read() >= 0);
    CHECK(fault_wire.read() == -1);
    CHECK(fault_wire.requestFrom(0x68, 14) == 0);
    fault_wire.next_stop_status = 5;
    fault_wire.beginTransmission(0x68);
    CHECK(fault_wire.write(0x1d) == 1 && fault_wire.write(150) == 1);
    CHECK(fault_wire.endTransmission(true) == 5);
    CHECK(fault_wire.writes.empty() && fault_wire.registers[0x1d] == 0);

    auto timeout_wire = mpu_fixture();
    timeout_wire.next_stop_status = 5;
    BerryImu timeout_imu;
    CHECK(!timeout_imu.begin(timeout_wire, BerryModel::Mpu6050, 0x68, 0));
    CHECK(!timeout_imu.configured());
    CHECK(timeout_wire.writes.empty());
    CHECK(timeout_imu.begin(timeout_wire, BerryModel::Mpu6050, 0x68, 0));
    timeout_imu.poll(100);
    CHECK(timeout_imu.fresh(100));
    timeout_wire.partial_read_reg = 0x3b;
    timeout_wire.registers[0x3b] = 0x40;
    timeout_imu.poll(150);
    CHECK(!timeout_imu.fresh(150));
    CHECK(timeout_imu.reading().at_ms == 100);
    CHECK(timeout_imu.reading().accel[0] == 0);
    timeout_wire.partial_read_reg = -1;
    timeout_imu.poll(200);
    CHECK(timeout_imu.fresh(200));
    CHECK(timeout_imu.reading().accel[0] == 16384);

    auto bad_readback = mpu_fixture();
    bad_readback.reject_read_reg = 0x1d;
    BerryImu unverified_ff;
    CHECK(!unverified_ff.begin(bad_readback, BerryModel::Mpu6050, 0x68, 0x00));
    CHECK(!unverified_ff.configured());

    auto wrong_clear_mode = mpu_fixture();
    wrong_clear_mode.reject_read_reg = 0x37;
    BerryImu cannot_prove_latched_status;
    CHECK(!cannot_prove_latched_status.begin(
        wrong_clear_mode, BerryModel::Mpu6050, 0x68, 0x00));
    CHECK(!cannot_prove_latched_status.configured());
    std::cout << "PASS IMU register BDU, native low-g IRQ and fail-closed setup\\n";
    return 0;
  } catch (const std::exception& e) {
    std::cerr << "FAIL LSM9DS0 register test: " << e.what() << '\n';
    return 1;
  }
}
