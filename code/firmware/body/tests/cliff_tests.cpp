#include "CliffGuard.h"

#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

using desk_robot::CliffConfig;
using desk_robot::CliffFault;
using desk_robot::CliffGuard;

static_assert(noexcept(desk_robot::valid_stored_calibrated_flag(
                  std::declval<const CliffConfig&>())), "stored flag inspection must not throw");
static_assert(noexcept(std::declval<CliffGuard&>().configure(
                  std::declval<const CliffConfig&>())), "cliff configuration must not throw");
static_assert(noexcept(std::declval<CliffGuard&>().sample(0U, 0U, false, 0U)),
              "cliff sampling must not throw");
static_assert(noexcept(std::declval<CliffGuard&>().bus_fault()), "bus fault must not throw");
static_assert(noexcept(std::declval<CliffGuard&>().evaluate(0U)), "evaluation must not throw");
static_assert(noexcept(std::declval<CliffGuard&>().try_rearm(0U)), "rearm must not throw");
static_assert(noexcept(std::declval<const CliffGuard&>().configured()),
              "configuration query must not throw");
static_assert(noexcept(std::declval<const CliffGuard&>().configuration()),
              "calibration query must not throw");
static_assert(noexcept(std::declval<const CliffGuard&>().fault()), "fault query must not throw");
static_assert(noexcept(std::declval<const CliffGuard&>().fault_sensor()),
              "fault sensor query must not throw");
static_assert(noexcept(std::declval<const CliffGuard&>().diagnostic(0U, 0U)),
              "range diagnostic must not throw");
static_assert(noexcept(CliffGuard::fault_name(CliffFault::None)), "fault name must not throw");

namespace {
#define CHECK(expression)                                                        \
  do {                                                                          \
    if (!(expression))                                                          \
      throw std::runtime_error(std::string(__FILE__) + ":" +                      \
                               std::to_string(__LINE__) + ": " #expression);    \
  } while (false)

CliffConfig config() {
  CliffConfig value;
  value.calibrated = true;
  for (auto& floor : value.floor) {
    floor.min_mm = 30;
    floor.max_mm = 60;
  }
  value.front_obstacle_mm = 100;
  value.front_max_mm = 800;
  value.freshness_ms = 80;
  return value;
}

void stored_calibration_flag_rejects_noncanonical_bytes() {
  static_assert(sizeof(bool) == 1, "v1 WROOM calibration flag is one byte");
  auto value = config();
  CHECK(desk_robot::valid_stored_calibrated_flag(value));
  for (unsigned raw = 0; raw < 256; ++raw) {
    CliffGuard guard;
    CHECK(guard.configure(config()));
    for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane)
      guard.sample(lane, lane == 4 ? 300 : 45, true, 10);
    CHECK(guard.try_rearm(10));
    const auto byte = static_cast<unsigned char>(raw);
    std::memcpy(&value.calibrated, &byte, sizeof(byte));
    CHECK(desk_robot::valid_stored_calibrated_flag(value) == (raw == 1));
    CHECK(guard.configure(value) == (raw == 1));
    CHECK(guard.configured() == (raw == 1));
    CHECK(guard.configuration().calibrated == (raw == 1));
    CHECK(!guard.evaluate(10));
    CHECK(!guard.try_rearm(10));
    CHECK(!guard.diagnostic(0, 10).present);
    if (raw != 1) CHECK(guard.fault() == CliffFault::Unconfigured);
  }
}

void healthy_samples(CliffGuard& guard, std::uint32_t now_ms) {
  for (std::uint8_t sensor = 0; sensor < desk_robot::kFloorSensorCount; ++sensor)
    guard.sample(sensor, 45, true, now_ms);
  guard.sample(4, 300, true, now_ms);
}

void ready(CliffGuard& guard, std::uint32_t now_ms) {
  CHECK(guard.configure(config()));
  healthy_samples(guard, now_ms);
  CHECK(guard.try_rearm(now_ms));
  CHECK(guard.evaluate(now_ms));
}

void boot_and_configuration() {
  CliffGuard guard;
  CHECK(!guard.configured());
  CHECK(!guard.evaluate(0));
  CHECK(guard.fault() == CliffFault::Unconfigured);
  CHECK(guard.fault_sensor() == desk_robot::kNoFaultSensor);
  CHECK(!guard.try_rearm(0));
  CHECK(!guard.configure(CliffConfig{}));
  CHECK(guard.configure(config()));
  CHECK(guard.configured());
  CHECK(!guard.try_rearm(0));
  healthy_samples(guard, 10);
  CHECK(!guard.evaluate(10));  // samples alone never arm/clear the latch
  CHECK(guard.try_rearm(10));
  CHECK(guard.fault() == CliffFault::None);
  CHECK(guard.fault_sensor() == desk_robot::kNoFaultSensor);
  CHECK(guard.evaluate(10));
}

void invalid_configuration() {
  CliffGuard guard;
  auto value = config();
  value.calibrated = false;
  CHECK(!guard.configure(value));
  value = config(); value.floor[2].max_mm = 29;
  CHECK(!guard.configure(value));
  value = config(); value.floor[0].min_mm = 0;
  CHECK(!guard.configure(value));
  value = config(); value.floor[0].min_mm = 29;
  CHECK(!guard.configure(value)); // active VL53L0X never accepts <30mm
  value = config(); value.floor[0].max_mm = 1301;
  CHECK(!guard.configure(value)); // active VL53L0X rejects >1300mm
  value = config(); value.front_obstacle_mm = 29;
  CHECK(!guard.configure(value));
  value = config(); value.front_max_mm = 1301;
  CHECK(!guard.configure(value));
  value = config(); value.front_max_mm = value.front_obstacle_mm;
  CHECK(!guard.configure(value));
  value = config(); value.front_obstacle_mm = 0;
  CHECK(!guard.configure(value));
  value = config(); value.freshness_ms = 0;
  CHECK(!guard.configure(value));
  value = config(); value.freshness_ms = 29;
  CHECK(!guard.configure(value)); // Reject NVS below local cal command minimum
  value = config(); value.freshness_ms = 30;
  CHECK(guard.configure(value));
  value = config(); value.freshness_ms = 200;
  CHECK(guard.configure(value));
  value = config(); value.freshness_ms = 201;
  CHECK(!guard.configure(value)); // Reject NVS with overly permissive stale window
  value = config(); value.freshness_ms = 1000;
  CHECK(!guard.configure(value)); // Old guard wrongly accepted this on restore
  value = config(); value.freshness_ms = 1001;
  CHECK(!guard.configure(value));
  value = config(); value.freshness_ms = 0x80000000U;
  CHECK(!guard.configure(value));
  healthy_samples(guard, 10);
  CHECK(!guard.try_rearm(10));
}

void calibration_accepts_exact_wire_limits() {
  auto value = config();
  for (auto& floor : value.floor) {
    floor.min_mm = 30U;
    floor.max_mm = 1300U;
  }
  value.front_obstacle_mm = 30U;
  value.front_max_mm = 1300U;
  CliffGuard guard;
  CHECK(guard.configure(value));
  for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane)
    guard.sample(lane, 1300U, true, 100U);
  CHECK(guard.try_rearm(100U));
  CHECK(guard.evaluate(100U));
  for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
    const auto now = 101U + 2U * lane;
    guard.sample(lane, 1301U, true, now);
    const auto expected = lane < desk_robot::kFloorSensorCount
        ? CliffFault::FloorOutOfRange : CliffFault::FrontOutOfRange;
    CHECK(guard.fault() == expected && guard.fault_sensor() == lane);
    CHECK(!guard.diagnostic(lane, now).valid);
    guard.sample(lane, 1300U, true, now + 1U);
    CHECK(!guard.evaluate(now + 1U));
    CHECK(guard.try_rearm(now + 1U));
  }
}

void each_floor_sensor_latches() {
  for (std::uint8_t sensor = 0; sensor < desk_robot::kFloorSensorCount; ++sensor) {
    for (std::uint16_t distance : {29, 61}) {
      CliffGuard guard;
      ready(guard, 0);
      guard.sample(sensor, distance, true, 10);
      CHECK(guard.fault() == CliffFault::FloorOutOfRange);
      CHECK(guard.fault_sensor() == sensor);
      CHECK(!guard.evaluate(10));
      CHECK(!guard.try_rearm(10));
      healthy_samples(guard, 11);
      CHECK(!guard.evaluate(11));
      CHECK(guard.try_rearm(11));
    }
  }
  CliffGuard guard;
  ready(guard, 0);
  guard.sample(0, 30, true, 10);
  guard.sample(1, 60, true, 10);
  CHECK(guard.evaluate(10));
}

void asymmetric_corner_transient_fault_is_immediately_sticky() {
  auto calibration = config();
  for (std::uint8_t lane = 0; lane < desk_robot::kFloorSensorCount; ++lane) {
    calibration.floor[lane].min_mm = 40 + 10 * lane;
    calibration.floor[lane].max_mm = 50 + 10 * lane;
  }
  const auto refresh = [](CliffGuard& guard, std::uint32_t now) {
    for (std::uint8_t lane = 0; lane < desk_robot::kFloorSensorCount; ++lane)
      guard.sample(lane, 45 + 10 * lane, true, now);
    guard.sample(4, 300, true, now);
  };
  for (std::uint8_t target = 0; target < desk_robot::kFloorSensorCount; ++target) {
    for (unsigned kind = 0; kind < 3; ++kind) {
      CliffGuard guard;
      CHECK(guard.configure(calibration));
      refresh(guard, 100);
      CHECK(guard.try_rearm(100));
      for (std::uint32_t now = 101; now <= 110; ++now) {
        refresh(guard, now);
        CHECK(guard.evaluate(now));
      }
      const bool valid = kind != 2;
      const auto& interval = calibration.floor[target];
      const std::uint16_t raw = kind == 0 ? interval.min_mm - 1
          : kind == 1 ? interval.max_mm + 1 : interval.min_mm + 5;
      const auto expected = valid ? CliffFault::FloorOutOfRange
                                  : CliffFault::InvalidSample;
      guard.sample(target, raw, valid, 111);
      // No evaluate(), second conversion or other lane is needed to latch.
      CHECK(guard.fault() == expected);
      CHECK(guard.fault_sensor() == target);
      CHECK(!guard.diagnostic(target, 111).valid);
      // Even a complete healthy sweep BEFORE the next safety checkpoint
      // cannot erase the original bad conversion or restore permission.
      refresh(guard, 112);
      CHECK(!guard.evaluate(112));
      CHECK(guard.fault() == expected);
      CHECK(guard.fault_sensor() == target);
      CHECK(guard.try_rearm(112));
      CHECK(guard.evaluate(112));
    }
  }
}

void invalid_then_good_is_sticky() {
  CliffGuard guard;
  ready(guard, 0);
  guard.sample(2, 45, false, 10);
  CHECK(guard.fault() == CliffFault::InvalidSample);
  guard.sample(2, 45, true, 11); // distinct conversion, not a replay
  CHECK(!guard.evaluate(11));
  CHECK(guard.fault_sensor() == 2);
  CHECK(guard.try_rearm(11));
  guard.sample(1, 0, true, 11);
  CHECK(guard.fault() == CliffFault::InvalidSample);
  CHECK(!guard.evaluate(11));
}

void front_sensor_rules() {
  CliffGuard guard;
  ready(guard, 0);
  guard.sample(4, 101, true, 1);
  CHECK(guard.evaluate(1));
  guard.sample(4, 100, true, 2);
  CHECK(!guard.evaluate(2));
  CHECK(guard.fault() == CliffFault::FrontObstacle);
  CHECK(guard.fault_sensor() == 4);
  guard.sample(4, 800, true, 3);
  CHECK(guard.try_rearm(3));
  guard.sample(4, 801, true, 4);
  CHECK(guard.fault() == CliffFault::FrontOutOfRange);
  CHECK(!guard.evaluate(4));
  guard.sample(4, 300, true, 5);
  CHECK(guard.try_rearm(5));
  // An empty/open scene yielding no valid return is not verified clear space.
  guard.sample(4, 8190, false, 6);
  CHECK(guard.fault() == CliffFault::InvalidSample);
  CHECK(!guard.evaluate(6));
  CHECK(!guard.try_rearm(6));
}

void stale_and_missing_samples() {
  CliffGuard guard;
  CHECK(guard.configure(config()));
  for (std::uint8_t sensor = 0; sensor < 4; ++sensor)
    guard.sample(sensor, 45, true, 0);
  CHECK(!guard.try_rearm(0));
  guard.sample(4, 300, true, 0);
  CHECK(guard.try_rearm(0));
  CHECK(guard.evaluate(79));
  CHECK(!guard.evaluate(80));
  CHECK(guard.fault() == CliffFault::StaleSample);
  CHECK(guard.fault_sensor() == 0);
  healthy_samples(guard, 80);
  CHECK(!guard.evaluate(80));
  CHECK(guard.try_rearm(80));
  guard.sample(0, 45, true, 159);
  CHECK(!guard.evaluate(160));
  CHECK(guard.fault() == CliffFault::StaleSample);
  CHECK(guard.fault_sensor() == 1);
}

void bus_fault_requires_new_samples() {
  CliffGuard guard;
  ready(guard, 0);
  guard.bus_fault();
  CHECK(guard.fault() == CliffFault::BusFailure);
  CHECK(guard.fault_sensor() == desk_robot::kNoFaultSensor);
  CHECK(!guard.try_rearm(1));
  for (std::uint8_t sensor = 0; sensor < 4; ++sensor)
    guard.sample(sensor, 45, true, 1);
  CHECK(!guard.try_rearm(1));
  guard.sample(4, 300, true, 1);
  CHECK(!guard.evaluate(1));
  CHECK(guard.try_rearm(1));
  CHECK(guard.evaluate(1));
}

void boot_bus_fault_reports_real_failure_before_full_sweep() {
  CliffGuard guard;
  CHECK(guard.configure(config()));
  CHECK(guard.fault() == CliffFault::MissingSample);
  guard.sample(0, 45, true, 10);
  guard.sample(1, 45, true, 11);
  guard.bus_fault();  // hardware I2C failure before other channels finish
  CHECK(guard.fault() == CliffFault::BusFailure);
  CHECK(guard.fault_sensor() == desk_robot::kNoFaultSensor);
  for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane)
    CHECK(!guard.diagnostic(lane, 12).present);
  CHECK(!guard.evaluate(12));
  CHECK(!guard.try_rearm(12));
  healthy_samples(guard, 20);
  CHECK(!guard.evaluate(20)); // recovered samples never auto-rearm
  CHECK(guard.try_rearm(20));  // explicit safe local recovery
  CHECK(guard.evaluate(20));

  // An invalid configuration is a separate, earlier fault and must not
  // be disguised as a bus failure.
  CliffGuard unconfigured;
  CHECK(!unconfigured.configure(CliffConfig{}));
  unconfigured.bus_fault();
  CHECK(unconfigured.fault() == CliffFault::Unconfigured);
}

void configuration_replacement_invalidates_samples() {
  CliffGuard guard;
  ready(guard, 0);
  CHECK(guard.configure(config()));
  CHECK(!guard.evaluate(0));
  CHECK(!guard.try_rearm(0));
  healthy_samples(guard, 1);
  CHECK(!guard.evaluate(1));
  CHECK(guard.try_rearm(1));
  auto value = config();
  value.floor[0].min_mm = 55;
  CHECK(guard.configure(value));
  healthy_samples(guard, 2);
  CHECK(!guard.try_rearm(2));
}

void first_fault_and_invalid_channel() {
  CliffGuard guard;
  ready(guard, 0);
  guard.sample(3, 90, true, 1);
  guard.sample(1, 0, false, 1);
  guard.bus_fault();
  CHECK(guard.fault() == CliffFault::FloorOutOfRange);
  CHECK(guard.fault_sensor() == 3);
  healthy_samples(guard, 2);
  CHECK(guard.try_rearm(2));
  guard.sample(5, 45, true, 2);
  CHECK(guard.fault() == CliffFault::InvalidChannel);
  CHECK(!guard.evaluate(2));
}

void duplicate_conversion_timestamp_requires_new_sensor_evidence() {
  CliffGuard guard;
  ready(guard, 100);
  guard.sample(2, 46, true, 110);
  CHECK(guard.evaluate(110));
  guard.sample(2, 44, true, 110); // replayed same conversion timestamp
  CHECK(guard.fault() == CliffFault::InvalidSample);
  CHECK(guard.fault_sensor() == 2);
  const auto preserved = guard.diagnostic(2, 111);
  CHECK(preserved.distance_mm == 46); // stale replay did not overwrite raw
  CHECK(preserved.present && !preserved.valid);
  CHECK(!guard.try_rearm(111));
  guard.sample(2, 45, true, 112); // genuine later conversion restores freshness
  CHECK(guard.try_rearm(112));
  CHECK(guard.evaluate(112));
}

void invalid_channel_requires_five_new_measurements() {
  // Optional lanes 5..7 must stay in TofBus diagnostics. Directly routing
  // any noncritical channel into CliffGuard is an error, not a side reading.
  for (unsigned raw = 5; raw <= 255; ++raw) {
    const auto channel = static_cast<std::uint8_t>(raw);
    for (const bool valid : {false, true}) {
      CliffGuard guard;
      ready(guard, 100);
      const auto absent = guard.diagnostic(channel, 101);
      CHECK(!absent.present && !absent.valid);
      CHECK(guard.fault() == CliffFault::None);
      guard.sample(channel, 45, valid, 101);
      CHECK(guard.fault() == CliffFault::InvalidChannel);
      CHECK(guard.fault_sensor() == desk_robot::kNoFaultSensor);
      CHECK(!guard.evaluate(101));
      for (std::uint8_t sensor = 0; sensor < 5; ++sensor) {
        const auto old = guard.diagnostic(sensor, 101);
        CHECK(old.present && !old.valid);
        CHECK(old.distance_mm == (sensor == 4 ? 300 : 45));
        CHECK(old.age_ms == 1);
      }
      for (std::uint8_t sensor = 0; sensor < 5; ++sensor) {
        CHECK(!guard.try_rearm(102));
        guard.sample(sensor, sensor == 4 ? 300 : 45, true, 102);
        CHECK(guard.fault() == CliffFault::InvalidChannel);
      }
      CHECK(!guard.evaluate(102));
      CHECK(guard.try_rearm(102));
      CHECK(guard.evaluate(102));
    }
  }
}

void wide_invalid_channel_never_aliases_critical_lane() {
  const std::size_t invalid[] = {256U, 257U, 260U, 65536U,
                                 std::numeric_limits<std::size_t>::max()};
  for (const auto channel : invalid) {
    CliffGuard guard;
    ready(guard, 100U);
    const auto missing = guard.diagnostic(channel, 101U);
    CHECK(!missing.present && !missing.valid);
    CHECK(guard.evaluate(101U));
    guard.sample(channel, 45U, true, 102U);
    CHECK(guard.fault() == CliffFault::InvalidChannel);
    CHECK(guard.fault_sensor() == desk_robot::kNoFaultSensor);
    CHECK(!guard.evaluate(102U));
    for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
      const auto old = guard.diagnostic(lane, 102U);
      CHECK(old.present && !old.valid);
      CHECK(old.distance_mm == (lane == 4 ? 300U : 45U));
      CHECK(!guard.try_rearm(103U));
      guard.sample(lane, lane == 4 ? 300U : 45U, true, 103U);
    }
    CHECK(!guard.evaluate(103U));
    CHECK(guard.try_rearm(103U));
  }
}

void boot_invalid_channel_is_sticky() {
  const auto start = std::numeric_limits<std::uint32_t>::max() - 1U;
  for (unsigned raw = desk_robot::kCliffSensorCount; raw <= 255U; ++raw) {
    for (unsigned count = 0; count <= desk_robot::kCliffSensorCount; ++count) {
      CliffGuard guard;
      CHECK(guard.configure(config()));
      for (std::uint8_t lane = 0; lane < count; ++lane)
        guard.sample(lane, lane == 4 ? 300U : 45U, true, start);
      guard.sample(static_cast<std::uint8_t>(raw), 45U, true, start + 1U);
      CHECK(guard.fault() == CliffFault::InvalidChannel);
      CHECK(guard.fault_sensor() == desk_robot::kNoFaultSensor);
      CHECK(!guard.try_rearm(start + 1U));
      for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
        CHECK(!guard.diagnostic(lane, start + 1U).valid);
        CHECK(!guard.try_rearm(start + 2U));
        guard.sample(lane, lane == 4 ? 300U : 45U, true, start + 2U);
      }
      CHECK(!guard.evaluate(start + 2U));
      CHECK(guard.fault() == CliffFault::InvalidChannel);
      CHECK(guard.try_rearm(start + 2U));
      CHECK(guard.evaluate(start + 2U));
    }
  }
  CliffGuard guard;
  guard.sample(255U, 45U, true, 1U);
  CHECK(guard.fault() == CliffFault::Unconfigured);
  CHECK(guard.configure(config()));
  guard.bus_fault();
  guard.sample(255U, 45U, true, 1U);
  CHECK(guard.fault() == CliffFault::BusFailure);
}

void unsigned_clock_rollover() {
  CliffGuard guard;
  const std::uint32_t start = std::numeric_limits<std::uint32_t>::max() - 30U;
  ready(guard, start);
  CHECK(guard.evaluate(start + 79U));
  CHECK(!guard.evaluate(start + 80U));
  CHECK(guard.fault() == CliffFault::StaleSample);
  healthy_samples(guard, start + 81U);
  CHECK(guard.try_rearm(start + 81U));
  CHECK(guard.evaluate(start + 82U));
}

void observed_stale_conversion_cannot_revive_after_full_clock_cycle() {
  CliffGuard guard;
  ready(guard, 10U);
  // Lane 2 never reports ready again. The other four lanes keep producing
  // distinct conversions, and the guard continues to observe elapsed time.
  for (const std::uint32_t now : {90U, 0x7fff0000U, 0xfffe0000U, 10U}) {
    for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
      if (lane == 2) continue;
      guard.sample(lane, lane == 4 ? 300 : 45, true, now);
    }
    CHECK(!guard.evaluate(now));
  }
  const auto old = guard.diagnostic(2, 10U);
  CHECK(old.present && old.distance_mm == 45 && old.age_ms == 0U);
  CHECK(!old.valid);  // modulo age is fresh, but this conversion expired
  CHECK(!guard.try_rearm(10U));
  CHECK(guard.fault() == CliffFault::StaleSample);
  guard.sample(2, 45, true, 11U);
  CHECK(guard.try_rearm(11U));
  CHECK(guard.evaluate(11U));
}

void diagnostics_read_only_and_bounded() {
  CliffGuard guard;
  auto missing = guard.diagnostic(0, 0);
  CHECK(!missing.present && !missing.valid && missing.distance_mm == 0);
  CHECK(guard.configure(config()));
  healthy_samples(guard, 10);
  CHECK(guard.fault() == CliffFault::MissingSample);
  auto observed = guard.diagnostic(2, 25);
  CHECK(observed.present && observed.valid);
  CHECK(observed.distance_mm == 45 && observed.age_ms == 15);
  CHECK(!guard.diagnostic(255, 25).present);
  // Reading does not automatically rearm or clear the sticky fault.
  CHECK(guard.fault() == CliffFault::MissingSample);
  CHECK(guard.try_rearm(25));
  guard.sample(3, 800, false, 30);
  const auto bad = guard.diagnostic(3, 31);
  CHECK(bad.present && !bad.valid);
  CHECK(bad.distance_mm == 800 && bad.age_ms == 1);
  CHECK(guard.fault() == CliffFault::InvalidSample);
  guard.bus_fault();
  CHECK(!guard.diagnostic(3, 32).present);
  CHECK(guard.fault() == CliffFault::InvalidSample);
  // Millis wrap measures elapsed age using unsigned arithmetic.
  CliffGuard another;
  CHECK(another.configure(config()));
  another.sample(0, 50, true, 0xfffffff0U);
  CHECK(another.diagnostic(0, 0x10U).age_ms == 32U);
}

void diagnostics_reject_fresh_unsafe_distances_without_erasing_raw() {
  // A functioning ToF chip is not proof that its measured desk clearance
  // satisfies the local calibrated envelope. Status must agree with it.
  for (const std::uint16_t distance : {std::uint16_t(29), std::uint16_t(61)}) {
    CliffGuard guard;
    ready(guard, 100);
    guard.sample(0, distance, true, 101);
    const auto unsafe = guard.diagnostic(0, 102);
    CHECK(unsafe.present && !unsafe.valid);
    CHECK(unsafe.distance_mm == distance && unsafe.age_ms == 1);
    CHECK(guard.fault() == CliffFault::FloorOutOfRange);
    guard.sample(0, 45, true, 103);
    CHECK(guard.diagnostic(0, 104).valid);
    CHECK(!guard.evaluate(104)); // a healthy sample cannot clear the latch
    CHECK(guard.try_rearm(104));  // local authorized recovery is separate
  }

  for (const std::uint16_t distance : {std::uint16_t(100), std::uint16_t(801)}) {
    CliffGuard guard;
    ready(guard, 100);
    guard.sample(4, distance, true, 101);
    const auto unsafe = guard.diagnostic(4, 102);
    CHECK(unsafe.present && !unsafe.valid);
    CHECK(unsafe.distance_mm == distance && unsafe.age_ms == 1);
    CHECK(guard.fault() ==
          (distance == 100 ? CliffFault::FrontObstacle
                           : CliffFault::FrontOutOfRange));
    guard.sample(4, 300, true, 103);
    CHECK(guard.diagnostic(4, 104).valid);
    CHECK(!guard.evaluate(104));
    CHECK(guard.try_rearm(104));
  }
}

void diagnostics_expire_validity_without_clearing_raw_or_latched_fault() {
  CliffGuard guard;
  CHECK(guard.configure(config()));
  healthy_samples(guard, 10);
  CHECK(guard.try_rearm(10));
  auto fresh = guard.diagnostic(2, 89);  // 79 ms, valid under 80 ms TTL
  CHECK(fresh.present && fresh.valid && fresh.distance_mm == 45);
  CHECK(fresh.age_ms == 79);
  const auto expired = guard.diagnostic(2, 90);  // exact TTL is stale
  CHECK(expired.present && !expired.valid && expired.distance_mm == 45);
  CHECK(expired.age_ms == 80);
  CHECK(guard.fault() == CliffFault::None);  // read-only; no auto-stop/rearm
  CHECK(!guard.evaluate(90));
  CHECK(guard.fault() == CliffFault::StaleSample);
  CHECK(!guard.diagnostic(2, 90).valid);
  // 32-bit monotonic rollover must still expire at the same TTL.
  CliffGuard wrapped;
  CHECK(wrapped.configure(config()));
  wrapped.sample(0, 45, true, 0xfffffff0U);
  CHECK(wrapped.diagnostic(0, 0x3fU).valid);  // 79 ms elapsed
  CHECK(!wrapped.diagnostic(0, 0x40U).valid); // 80 ms elapsed
}

void delayed_range_sample_never_replaces_newer_evidence() {
  CliffGuard guard;
  ready(guard, 100);
  guard.sample(0, 46, true, 110);
  CHECK(guard.diagnostic(0, 111).distance_mm == 46);
  // A late completion from the previous scan must not replace the 110 ms
  // sample or make an old obstacle result appear newly measured.
  guard.sample(0, 45, true, 105);
  CHECK(!guard.evaluate(111));
  CHECK(guard.fault() == CliffFault::InvalidSample);
  CHECK(guard.fault_sensor() == 0);
  // The stale packet must not make a prior good result reusable as motor
  // clearance, even when the operator explicitly attempts local rearm.
  CHECK(!guard.try_rearm(111));
  const auto preserved = guard.diagnostic(0, 111);
  CHECK(preserved.present && !preserved.valid);
  CHECK(preserved.distance_mm == 46);
  CHECK(preserved.age_ms == 1);
  guard.sample(0, 46, true, 112);  // new actual conversion required
  CHECK(guard.try_rearm(112));
  CHECK(guard.evaluate(112));

  // New timestamps across uint32 wrap are forward, whereas an older
  // pre-wrap completion must never overwrite the post-wrap sample.
  CliffGuard wrapped;
  const auto start = std::numeric_limits<std::uint32_t>::max() - 10U;
  ready(wrapped, start);
  wrapped.sample(0, 47, true, 5U);
  CHECK(wrapped.evaluate(5U));
  wrapped.sample(0, 48, true,
                 std::numeric_limits<std::uint32_t>::max() - 5U);
  CHECK(!wrapped.evaluate(6U));
  CHECK(wrapped.fault() == CliffFault::InvalidSample);
  CHECK(wrapped.fault_sensor() == 0);
  CHECK(wrapped.diagnostic(0, 6U).distance_mm == 47);
  CHECK(!wrapped.diagnostic(0, 6U).valid);
  CHECK(!wrapped.try_rearm(6U));  // never reuse pre-wrap evidence
  wrapped.sample(0, 47, true, 7U);
  CHECK(wrapped.try_rearm(7U));
  CHECK(wrapped.evaluate(7U));
}

void silent_critical_lane_expires_despite_fresh_peers() {
  for (std::uint8_t lost = 0; lost < desk_robot::kCliffSensorCount; ++lost) {
    CliffGuard guard;
    ready(guard, 100);
    // A disconnected/not-ready lane stops producing conversions, while
    // every other critical lane remains healthy and continues scanning.
    for (const std::uint32_t now : {139U, 179U, 180U}) {
      for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
        if (lane != lost) guard.sample(lane, lane == 4 ? 300 : 45, true, now);
      }
      CHECK(guard.evaluate(now) == (now < 180U));
    }
    CHECK(guard.fault() == CliffFault::StaleSample);
    CHECK(guard.fault_sensor() == lost);
    for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane)
      CHECK(guard.diagnostic(lane, 180).valid == (lane != lost));
    CHECK(!guard.try_rearm(180));
    guard.sample(lost, lost == 4 ? 300 : 45, true, 181);
    CHECK(guard.diagnostic(lost, 181).valid);
    CHECK(!guard.evaluate(181));
    CHECK(guard.try_rearm(181));
    CHECK(guard.evaluate(181));
  }
}

void invalid_return_never_grants_clearance() {
  for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
    const std::uint16_t plausible = lane == 4 ? 300 : 45;
    for (const std::uint16_t raw : {plausible, std::uint16_t(0),
                                    std::uint16_t(8190), std::uint16_t(65535)}) {
      CliffGuard guard;
      ready(guard, 100);
      // CliffGuard receives the decoded validity bit, not chip status codes.
      guard.sample(lane, raw, false, 101);
      CHECK(guard.fault() == CliffFault::InvalidSample);
      CHECK(guard.fault_sensor() == lane);
      const auto bad = guard.diagnostic(lane, 101);
      CHECK(bad.present && !bad.valid && bad.distance_mm == raw);
      CHECK(!guard.evaluate(101));
      CHECK(!guard.try_rearm(101));
      guard.sample(lane, plausible, true, 102);
      CHECK(!guard.evaluate(102));
      CHECK(guard.try_rearm(102));
      CHECK(guard.evaluate(102));
    }
  }
}

void no_return_transient_latches_before_next_sweep() {
  for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
    for (const bool valid : {false, true}) {
      CliffGuard guard;
      ready(guard, 100);
      healthy_samples(guard, 101);
      CHECK(guard.evaluate(101));
      // An impossible range must veto clearance even if the upstream validity
      // bit is wrong. A later healthy sweep must not erase the first fault.
      guard.sample(lane, 8190, valid, 102);
      const auto expected = !valid ? CliffFault::InvalidSample
          : (lane < desk_robot::kFloorSensorCount ? CliffFault::FloorOutOfRange
                                                 : CliffFault::FrontOutOfRange);
      CHECK(guard.fault() == expected);
      CHECK(guard.fault_sensor() == lane);
      const auto bad = guard.diagnostic(lane, 102);
      CHECK(bad.present && !bad.valid && bad.distance_mm == 8190);
      // Do not evaluate the unsafe sample before overwriting it: sample()
      // itself must latch, independently of the next control checkpoint.
      healthy_samples(guard, 103);
      CHECK(!guard.evaluate(103));
      CHECK(guard.fault() == expected);
      CHECK(guard.fault_sensor() == lane);
      CHECK(guard.try_rearm(103));
      CHECK(guard.evaluate(103));
    }
  }
}

void exact_threshold_jitter_never_clears_latch() {
  for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
    for (const bool upper : {false, true}) {
      CliffGuard guard;
      ready(guard, 100);
      const auto cfg = config();
      const std::uint16_t boundary = lane < desk_robot::kFloorSensorCount
          ? (upper ? cfg.floor[lane].max_mm : cfg.floor[lane].min_mm)
          : (upper ? cfg.front_max_mm : cfg.front_obstacle_mm);
      // Floor bounds and front maximum are inclusive; front obstacle
      // equality is unsafe. Repeated jitter cannot auto-clear the latch.
      const bool front_near = lane == 4 && !upper;
      const std::uint16_t safe = front_near ? boundary + 1 : boundary;
      const std::uint16_t unsafe = front_near ? boundary
          : (upper ? boundary + 1 : boundary - 1);
      const CliffFault expected = lane < desk_robot::kFloorSensorCount
          ? CliffFault::FloorOutOfRange
          : (upper ? CliffFault::FrontOutOfRange : CliffFault::FrontObstacle);
      guard.sample(lane, safe, true, 101);
      CHECK(guard.evaluate(101));
      for (std::uint32_t now = 102; now <= 106; now += 2) {
        guard.sample(lane, unsafe, true, now);
        CHECK(guard.fault() == expected);
        CHECK(guard.fault_sensor() == lane);
        CHECK(!guard.evaluate(now));
        CHECK(!guard.try_rearm(now));
        guard.sample(lane, safe, true, now + 1);
        CHECK(guard.diagnostic(lane, now + 1).valid);
        CHECK(!guard.evaluate(now + 1));
      }
      CHECK(guard.try_rearm(107));
      CHECK(guard.evaluate(107));
      guard.sample(lane, unsafe, true, 108);
      CHECK(!guard.evaluate(108)); // a new crossing must trip again
      CHECK(guard.fault() == expected);
    }
  }
}

void single_value_clearance_window_boundaries() {
  for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
    auto cfg = config();
    const bool front = lane == desk_robot::kFloorSensorCount;
    const std::uint16_t safe = front ? 101U : 45U + lane;
    // An inclusive floor interval may contain exactly one value. A front
    // interval needs a one-mm gap because its obstacle bound is exclusive.
    if (front) {
      cfg.front_obstacle_mm = safe - 1;
      cfg.front_max_mm = safe;
    } else {
      cfg.floor[lane].min_mm = safe;
      cfg.floor[lane].max_mm = safe;
    }
    for (const int offset : {-2, -1, 0, 1, 2}) {
      CliffGuard guard;
      CHECK(guard.configure(cfg));
      for (std::uint8_t peer = 0; peer < desk_robot::kCliffSensorCount; ++peer)
        guard.sample(peer, peer == lane ? safe : (peer == 4 ? 300 : 45), true, 100);
      CHECK(guard.try_rearm(100));
      const auto raw = static_cast<std::uint16_t>(safe + offset);
      const auto expected = offset == 0 ? CliffFault::None
          : (!front ? CliffFault::FloorOutOfRange
                    : (offset < 0 ? CliffFault::FrontObstacle : CliffFault::FrontOutOfRange));
      guard.sample(lane, raw, true, 101);
      CHECK(guard.fault() == expected);
      CHECK(guard.fault_sensor() == (offset == 0 ? desk_robot::kNoFaultSensor : lane));
      const auto diagnostic = guard.diagnostic(lane, 101);
      CHECK(diagnostic.present && diagnostic.distance_mm == raw && diagnostic.age_ms == 0);
      CHECK(diagnostic.valid == (offset == 0));
      CHECK(guard.evaluate(101) == (offset == 0));
      CHECK(guard.try_rearm(101) == (offset == 0));
      guard.sample(lane, safe, true, 102);
      CHECK(guard.diagnostic(lane, 102).valid);
      CHECK(guard.evaluate(102) == (offset == 0));
      CHECK(guard.try_rearm(102));
      CHECK(guard.evaluate(102));
    }
  }
}

void recovery_requires_every_critical_lane_safe() {
  CliffGuard guard;
  ready(guard, 100);
  guard.sample(0, 61, true, 101);
  guard.sample(4, 100, true, 102);
  guard.sample(2, 45, false, 103);
  CHECK(guard.fault() == CliffFault::FloorOutOfRange);
  CHECK(guard.fault_sensor() == 0);
  guard.sample(0, 45, true, 104);
  CHECK(!guard.try_rearm(104)); // front obstacle and invalid floor remain
  guard.sample(4, 300, true, 105);
  CHECK(!guard.try_rearm(105)); // invalid floor remains
  guard.sample(2, 45, true, 106);
  CHECK(!guard.evaluate(106));
  CHECK(guard.fault_sensor() == 0);
  CHECK(guard.try_rearm(106));
  CHECK(guard.fault() == CliffFault::None);
  CHECK(guard.fault_sensor() == desk_robot::kNoFaultSensor);
  CHECK(guard.evaluate(106));
}

void missing_lane_blocks_startup_and_bus_recovery() {
  for (std::uint8_t missing = 0; missing < desk_robot::kCliffSensorCount; ++missing) {
    CliffGuard guard;
    CHECK(guard.configure(config()));
    for (const bool recovering : {false, true}) {
      if (recovering) guard.bus_fault();
      const auto expected = recovering ? CliffFault::BusFailure : CliffFault::MissingSample;
      const std::uint32_t now = recovering ? 110 : 100;
      for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
        CHECK(!guard.diagnostic(lane, now).present);
        if (lane != missing) guard.sample(lane, lane == 4 ? 300 : 45, true, now);
      }
      CHECK(guard.fault() == expected);
      CHECK(!guard.evaluate(now));
      CHECK(!guard.try_rearm(now));
      guard.sample(missing, missing == 4 ? 300 : 45, true, now + 1);
      CHECK(!guard.evaluate(now + 1));
      CHECK(guard.try_rearm(now + 1));
      CHECK(guard.evaluate(now + 1));
    }
  }
}

void zero_return_vetoes_even_when_marked_valid() {
  for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
    CliffGuard guard;
    CHECK(guard.configure(config()));
    for (std::uint8_t peer = 0; peer < desk_robot::kCliffSensorCount; ++peer)
      guard.sample(peer, peer == 4 ? 300 : 45, true, 100);
    CHECK(guard.try_rearm(100));
    guard.sample(lane, 0, true, 101);
    CHECK(guard.fault() == CliffFault::InvalidSample);
    CHECK(guard.fault_sensor() == lane);
    CHECK(!guard.evaluate(101));
    CHECK(!guard.try_rearm(101));
    guard.sample(lane, lane == 4 ? 300 : 45, true, 102);
    CHECK(!guard.evaluate(102));
    CHECK(guard.try_rearm(102));
  }
}

void fault_names() {
  CHECK(std::strcmp(CliffGuard::fault_name(CliffFault::None), "none") == 0);
  CHECK(std::strcmp(CliffGuard::fault_name(CliffFault::Unconfigured), "unconfigured") == 0);
  CHECK(std::strcmp(CliffGuard::fault_name(CliffFault::MissingSample), "missing_sample") == 0);
  CHECK(std::strcmp(CliffGuard::fault_name(CliffFault::InvalidSample), "invalid_sample") == 0);
  CHECK(std::strcmp(CliffGuard::fault_name(CliffFault::StaleSample), "stale_sample") == 0);
  CHECK(std::strcmp(CliffGuard::fault_name(CliffFault::FloorOutOfRange), "floor_out_of_range") == 0);
  CHECK(std::strcmp(CliffGuard::fault_name(CliffFault::FrontObstacle), "front_obstacle") == 0);
  CHECK(std::strcmp(CliffGuard::fault_name(CliffFault::FrontOutOfRange), "front_out_of_range") == 0);
  CHECK(std::strcmp(CliffGuard::fault_name(CliffFault::BusFailure), "bus_failure") == 0);
  CHECK(std::strcmp(CliffGuard::fault_name(CliffFault::InvalidChannel), "invalid_channel") == 0);
  CHECK(std::strcmp(CliffGuard::fault_name(static_cast<CliffFault>(255)), "unknown") == 0);
}

void silent_critical_lane_recovers_after_half_range_outage() {
  CliffGuard guard;
  ready(guard, 100U);
  CHECK(guard.evaluate(100U));
  const std::uint32_t t = 100U + 0x80000000U;
  for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
    if (lane != 2U) guard.sample(lane, lane == 4U ? 300U : 45U, true, 100U + 0x40000000U);
  }
  CHECK(!guard.evaluate(100U + 0x40000000U));
  for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
    if (lane != 2U) guard.sample(lane, lane == 4U ? 300U : 45U, true, t - 1U);
  }
  CHECK(!guard.evaluate(t - 1U));
  CHECK(!guard.diagnostic(2U, t).valid);
  // Resumed conversions on the silent lane at exact 0x80000000 and +1 recover
  // cleanly once peer lanes kept advancing the monotonic guard clock.
  for (std::uint32_t offset = 0U; offset < 3U; ++offset) {
    for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
      guard.sample(lane, lane == 4U ? 300U : 45U, true, t + offset);
    }
    CHECK(!guard.evaluate(t + offset));
    for (std::uint8_t lane = 0; lane < desk_robot::kCliffSensorCount; ++lane) {
      CHECK(guard.diagnostic(lane, t + offset).valid);
    }
  }
  CHECK(guard.try_rearm(t + 2U));
  CHECK(guard.evaluate(t + 2U));

  // Un-stepped single half-range jump still fails closed as InvalidSample.
  CliffGuard jump;
  ready(jump, 100U);
  jump.sample(2U, 45U, true, 100U + 0x80000000U);
  CHECK(!jump.evaluate(100U + 0x80000000U));
  CHECK(jump.fault() == CliffFault::InvalidSample);
  CHECK(jump.fault_sensor() == 2U);
  CHECK(!jump.try_rearm(100U + 0x80000000U));
}
}  // namespace

int main(int argc, char** argv) {
  using Test = std::pair<const char*, void (*)()>;
  const std::vector<Test> tests = {
      {"boot_and_configuration", boot_and_configuration},
      {"invalid_configuration", invalid_configuration},
      {"calibration_accepts_exact_wire_limits", calibration_accepts_exact_wire_limits},
      {"each_floor_sensor_latches", each_floor_sensor_latches},
      {"asymmetric_corner_transient_fault_is_immediately_sticky",
       asymmetric_corner_transient_fault_is_immediately_sticky},
      {"stored_calibration_flag_rejects_noncanonical_bytes",
       stored_calibration_flag_rejects_noncanonical_bytes},
      {"invalid_then_good_is_sticky", invalid_then_good_is_sticky},
      {"front_sensor_rules", front_sensor_rules},
      {"stale_and_missing_samples", stale_and_missing_samples},
      {"bus_fault_requires_new_samples", bus_fault_requires_new_samples},
      {"boot_bus_fault_reports_real_failure_before_full_sweep",
       boot_bus_fault_reports_real_failure_before_full_sweep},
      {"configuration_replacement_invalidates_samples", configuration_replacement_invalidates_samples},
      {"first_fault_and_invalid_channel", first_fault_and_invalid_channel},
      {"duplicate_conversion_timestamp_requires_new_sensor_evidence",
       duplicate_conversion_timestamp_requires_new_sensor_evidence},
      {"invalid_channel_requires_five_new_measurements",
       invalid_channel_requires_five_new_measurements},
      {"wide_invalid_channel_never_aliases_critical_lane",
       wide_invalid_channel_never_aliases_critical_lane},
      {"boot_invalid_channel_is_sticky", boot_invalid_channel_is_sticky},
      {"unsigned_clock_rollover", unsigned_clock_rollover},
      {"observed_stale_conversion_cannot_revive_after_full_clock_cycle",
       observed_stale_conversion_cannot_revive_after_full_clock_cycle},
      {"delayed_range_sample_never_replaces_newer_evidence",
       delayed_range_sample_never_replaces_newer_evidence},
      {"silent_critical_lane_expires_despite_fresh_peers",
       silent_critical_lane_expires_despite_fresh_peers},
      {"invalid_return_never_grants_clearance",
       invalid_return_never_grants_clearance},
      {"no_return_transient_latches_before_next_sweep",
       no_return_transient_latches_before_next_sweep},
      {"exact_threshold_jitter_never_clears_latch",
       exact_threshold_jitter_never_clears_latch},
      {"single_value_clearance_window_boundaries",
       single_value_clearance_window_boundaries},
      {"recovery_requires_every_critical_lane_safe",
       recovery_requires_every_critical_lane_safe},
      {"missing_lane_blocks_startup_and_bus_recovery",
       missing_lane_blocks_startup_and_bus_recovery},
      {"zero_return_vetoes_even_when_marked_valid",
       zero_return_vetoes_even_when_marked_valid},
      {"fault_names", fault_names},
      {"diagnostics_read_only_and_bounded", diagnostics_read_only_and_bounded},
      {"diagnostics_expire_validity_without_clearing_raw_or_latched_fault",
       diagnostics_expire_validity_without_clearing_raw_or_latched_fault},
      {"diagnostics_reject_fresh_unsafe_distances_without_erasing_raw",
       diagnostics_reject_fresh_unsafe_distances_without_erasing_raw},
      {"silent_critical_lane_recovers_after_half_range_outage",
       silent_critical_lane_recovers_after_half_range_outage}};
  int ran = 0;
  for (const auto& test : tests) {
    if (argc > 1 && std::strcmp(argv[1], test.first) != 0) continue;
    try {
      test.second();
      ++ran;
      std::cout << "PASS " << test.first << '\n';
    } catch (const std::exception& error) {
      std::cerr << "FAIL " << test.first << ": " << error.what() << '\n';
      return EXIT_FAILURE;
    }
  }
  if (ran == 0) return EXIT_FAILURE;
  return EXIT_SUCCESS;
}
