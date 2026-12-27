#include <Arduino.h>
#include <esp_system.h>
#include <esp_timer.h>

#include "BodyControl.h"
#include "BodyReplyFormat.h"
#include "ReplyTxQueue.h"
#include "BodyPins.h"
#include "ServoPulse.h"
#ifndef DESK_ROBOT_FULL_SENSORS
#define DESK_ROBOT_FULL_SENSORS DESK_ROBOT_STEPPER
#endif
// Reject malformed profile selectors rather than treating any nonzero value as enabled.
#if (DESK_ROBOT_STEPPER != 0 && DESK_ROBOT_STEPPER != 1) || \
    (DESK_ROBOT_FULL_SENSORS != 0 && DESK_ROBOT_FULL_SENSORS != 1)
#error Drivetrain profile flags must be 0 or 1
#endif
// Raw optical paw acquisition is a separate boot-time opt-in, not a
// consequence of compiling the safety sensors or qualifying Mac interactions.
#ifndef DESK_ROBOT_ENABLE_PAW_RAW
#define DESK_ROBOT_ENABLE_PAW_RAW 0
#endif
#if DESK_ROBOT_ENABLE_PAW_RAW != 0 && DESK_ROBOT_ENABLE_PAW_RAW != 1
#error Raw paw collection flag must be 0 or 1
#endif
#if DESK_ROBOT_ENABLE_PAW_RAW && !DESK_ROBOT_FULL_SENSORS
#error Raw paw collection requires full sensor infrastructure
#endif
#if DESK_ROBOT_STEPPER && !DESK_ROBOT_FULL_SENSORS
#error Stepper backend requires the full sensor guard
#endif
// Existing 28BYJ48/ULN2003 has NO hardware nSLEEP. Its unqualified
// stepper motor rail must remain OFF even if USB issues a local arm.
// Only a reviewed, physically measured independent power-cutoff circuit may
// enable stepper motion in an explicit qualified firmware build.
#ifndef DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED
#define DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED 0
#endif
// The external DC CD74HC123 to DRV8833 nSLEEP wiring is not qualified by
// compiling a heartbeat. Do not drive wheels without measured fail-low cutoff.
#ifndef DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED
#define DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED 0
#endif
#if (DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED != 0 && \
     DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED != 1) || \
    (DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED != 0 && \
     DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED != 1)
#error Motor cutoff qualification flags must be 0 or 1
#endif
// Cutoff qualification belongs to exactly the selected guarded drivetrain.
// Reject stale or copied qualification flags rather than silently ignoring them.
#if DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED && !DESK_ROBOT_STEPPER
#error Stepper cutoff qualification requires the stepper profile
#endif
// The historical five-ranger stepper bench must not acquire motor authority
// merely by defining the cutoff qualification flag. Retain the full robot's
// local dock, fuel and normally closed bumper interlocks in qualified builds.
#if DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED && \
    (DESK_ROBOT_REQUIRE_DOCK_MONITOR != 1 || DESK_ROBOT_REQUIRE_FUEL_MONITOR != 1 || \
     DESK_ROBOT_ENABLE_BUMPER != 1)
#error Qualified stepper motion requires dock, fuel and bumper interlocks
#endif
#if DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED && \
    (DESK_ROBOT_STEPPER || !DESK_ROBOT_FULL_SENSORS)
#error DC cutoff qualification requires the guarded DC profile
#endif
// A guarded DC image must not silently omit its CPU-stall motor cutoff.
// The historical unguarded DC bench remains separate from full-sensor motion.
#if !DESK_ROBOT_STEPPER && DESK_ROBOT_FULL_SENSORS && \
    (!defined(DESK_ROBOT_ENABLE_DC_WATCHDOG) || DESK_ROBOT_ENABLE_DC_WATCHDOG != 1)
#error Full-sensor DC motion requires the independent motor watchdog heartbeat
#endif
// nFAULT is a separate local interlock, not a substitute for the one-shot.
// A custom full DC build must not silently compile it out.
#if !DESK_ROBOT_STEPPER && DESK_ROBOT_FULL_SENSORS && \
    (!defined(DESK_ROBOT_REQUIRE_DC_NFAULT) || DESK_ROBOT_REQUIRE_DC_NFAULT != 1)
#error Full-sensor DC motion requires the driver nFAULT monitor
#endif
// Guarded full DC builds share the same dock, fuel and bumper interlocks
// as guarded stepper builds; a custom build must not strip them silently.
#if !DESK_ROBOT_STEPPER && DESK_ROBOT_FULL_SENSORS && \
    (DESK_ROBOT_REQUIRE_DOCK_MONITOR != 1 || DESK_ROBOT_REQUIRE_FUEL_MONITOR != 1 || \
     DESK_ROBOT_ENABLE_BUMPER != 1)
#error Full-sensor DC motion requires dock, fuel and bumper interlocks
#endif
#if defined(DESK_ROBOT_ENABLE_DC_WATCHDOG) && DESK_ROBOT_ENABLE_DC_WATCHDOG
#if DESK_ROBOT_STEPPER || !DESK_ROBOT_FULL_SENSORS
#error Motor watchdog lab requires full sensors with DC drive pins
#endif
#include "MotorHeartbeat.h"
#endif
#if DESK_ROBOT_FULL_SENSORS
#include "CliffGuard.h"
#include "StoredCliffCalibration.h"
#include "StoredImuCalibration.h"
#include "StoredJointCalibration.h"
#include "DirectionalClearance.h"
#include "BerryImu.h"
#include "StepperDrive.h"
#include "DcDutyRamp.h"
#include "TofBus.h"
#include "RangeTelemetry.h"
#include "ExpansionTouch.h"
#include "TouchDebounce.h"
#if DESK_ROBOT_ENABLE_PAW_RAW
#include "PulsePad.h"
#endif
#include "AccessorySensors.h"
#include "McpContactEvidence.h"
#include "TerminalIr.h"
#include <Preferences.h>
#include <esp_mac.h>
void invalidate_shared_bus_if_faulted();
#endif

namespace {
#if DESK_ROBOT_FULL_SENSORS
// A common full motion safety guard survives motor backend substitution.
desk_robot::CliffGuard cliff_guard;
desk_robot::BodyControl control(
    DESK_ROBOT_STEPPER ? desk_robot::BodyProfile::StepperGuarded :
                         desk_robot::BodyProfile::DcGuarded, &cliff_guard);
#if defined(DESK_ROBOT_ENABLE_DC_WATCHDOG) && DESK_ROBOT_ENABLE_DC_WATCHDOG
desk_robot::MotorHeartbeat motor_heartbeat;
#endif
#if DESK_ROBOT_STEPPER && DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED
desk_robot::StepperDrive left_stepper;
desk_robot::StepperDrive right_stepper;
#endif
desk_robot::TofBus tof;
desk_robot::ExpansionTouch cap1188;
#if DESK_ROBOT_ENABLE_PAW_RAW
desk_robot::PulsePad paw_pulse;
#endif
desk_robot::AccessorySensors accessories;
desk_robot::TerminalIr terminal_ir; // 2 independent direct RMT inputs, read-only
desk_robot::BerryImu berry_imu;  // One six-axis adapter, MPU6050 or BerryIMU; shares Wire
// Runtime read-only I2C/mux accessory discovery bitmask. Exposes presence in
// telemetry without mandatory per-accessory compile-time rebuilds; sensitive
// optical/NFC sensors (MAX30102, PN532) stay strictly opt-in / fail-closed.
constexpr std::uint16_t kAccDiscMux0x71     = 1U << 0;  // 0x0001 TCA9548A 0x71
constexpr std::uint16_t kAccDiscCap1188     = 1U << 1;  // 0x0002 CAP1188 lane 0 (0x29/0x28)
constexpr std::uint16_t kAccDiscApds9960    = 1U << 2;  // 0x0004 APDS9960 lane 1 (0x39)
constexpr std::uint16_t kAccDiscAds1115     = 1U << 3;  // 0x0008 ADS1115 lane 2 (0x48)
constexpr std::uint16_t kAccDiscSht41       = 1U << 4;  // 0x0010 SHT41 lane 3 (0x44)
constexpr std::uint16_t kAccDiscBmp280      = 1U << 5;  // 0x0020 BMP280 lane 3 (0x76/0x77, id=0x58)
constexpr std::uint16_t kAccDiscIna226      = 1U << 6;  // 0x0040 INA226 lane 4 (0x40, mfg=0x5449)
constexpr std::uint16_t kAccDiscMax17048    = 1U << 7;  // 0x0080 MAX17048 lane 4 (0x36, ver=0x001x)
constexpr std::uint16_t kAccDiscMcp23017    = 1U << 8;  // 0x0100 MCP23017 lane 5 (0x20)
constexpr std::uint16_t kAccDiscAs5600Nose  = 1U << 9;  // 0x0200 AS5600 lane 1 (0x36)
constexpr std::uint16_t kAccDiscAs5600Left  = 1U << 10; // 0x0400 AS5600 lane 6 (0x36)
constexpr std::uint16_t kAccDiscAs5600Right = 1U << 11; // 0x0800 AS5600 lane 7 (0x36)

std::uint16_t compute_accessory_discovery_mask() {
  const auto& r = accessories.readings();
  std::uint16_t mask = 0;
  if (accessories.mux_present()) mask |= kAccDiscMux0x71;
  if (cap1188.present()) mask |= kAccDiscCap1188;
  if (r.proximity.present) mask |= kAccDiscApds9960;
  if (r.force.present) mask |= kAccDiscAds1115;
  if (r.climate.present) mask |= kAccDiscSht41;
  if (r.barometer.present) mask |= kAccDiscBmp280;
  if (r.gauge.monitor_present) mask |= kAccDiscIna226;
  if (r.gauge.fuel_present) mask |= kAccDiscMax17048;
  if (r.dock.present) mask |= kAccDiscMcp23017;
  if (r.angle[0].present) mask |= kAccDiscAs5600Nose;
  if (r.angle[1].present) mask |= kAccDiscAs5600Left;
  if (r.angle[2].present) mask |= kAccDiscAs5600Right;
  return mask;
}
// AT42QT1010 owns the input threshold. Sample without internal pullups
// (GPIO34 is input-only), debounce three equal 25ms samples, and retain
// an edge counter so the Mac can detect short taps between status polls.
desk_robot::TouchDebounce touch_debounce;

std::uint32_t last_extra_sample_ms = 0;
desk_robot::McpContactEvidence contact_evidence;
bool sample_raw_bumper() {
#if defined(DESK_ROBOT_ENABLE_BUMPER) && DESK_ROBOT_ENABLE_BUMPER
  // NC series to GND; open or unplugged -> HIGH trip. Direct GPIO
  // acquisition does not wait for I2C, UART or the event debounce.
  control.sample_bumper_input(digitalRead(body_pins::kBumperInput) == HIGH);
  return control.state().bumper_raw;
#else
  return false;
#endif
}

void poll_optional(std::uint32_t now_ms) {
  sample_raw_bumper();
  if (now_ms - last_extra_sample_ms < 25) return;
  last_extra_sample_ms = now_ms;
  std::uint8_t mask = 0;
  bool bumper = false, reed = false, pir = false;
#if defined(DESK_ROBOT_ENABLE_BUMPER) && DESK_ROBOT_ENABLE_BUMPER
  mask |= 1U;
  bumper = control.state().bumper_raw; // same direct acquisition as the safety trip
#endif
  // Slow magnetic/PIR inputs arrive from MCP23017 GPIOB on the existing
  // accessory mux. The required dock seat/PGOOD remains independent GPIOA.
  // Never interpret an old optional bus value as a new local event.
#if (defined(DESK_ROBOT_ENABLE_REED) && DESK_ROBOT_ENABLE_REED) || \
    (defined(DESK_ROBOT_ENABLE_PIR) && DESK_ROBOT_ENABLE_PIR)
  const auto& extension = accessories.readings().optional_inputs;
  const bool extension_fresh = contact_evidence.observe(extension, now_ms);
#endif
#if defined(DESK_ROBOT_ENABLE_REED) && DESK_ROBOT_ENABLE_REED
  if (extension_fresh) {
    mask |= 2U;
    reed = contact_evidence.reed_closed();
  }
#endif
#if defined(DESK_ROBOT_ENABLE_PIR) && DESK_ROBOT_ENABLE_PIR
  if (extension_fresh) {
    mask |= 4U;
    pir = contact_evidence.pir_active();
  }
#endif
  // McpContactEvidence already debounces distinct GPIOB acquisitions.
  // Do not re-count cached 25ms reads as new physical reed/PIR samples.
  control.sample_optional_inputs(mask, bumper, reed, pir, true);
}

void apply_outputs();

bool sample_raw_touch(std::uint32_t now_ms) {
  const bool active = digitalRead(body_pins::kTouchOutput) == HIGH;
  control.sample_touch_input(active, now_ms, touch_debounce.baseline_ready());
  touch_debounce.observe(active, now_ms);
  return active;
}

void poll_touch(std::uint32_t now_ms) {
  // Independent wheel inhibition must not wait for the 25 ms gesture timer.
  const bool was_armed = control.state().armed;
  const bool active = sample_raw_touch(now_ms);
  if (was_armed && !control.state().armed) {
    apply_outputs();
    // apply_outputs resamples GPIO; do not feed its predecessor back into
    // the gesture classifier with an older timestamp.
    return;
  }
  if (touch_debounce.poll(active, now_ms)) {
    control.set_touch(touch_debounce.stable(), now_ms);
  }
}

// Nonvolatile calibration is written only by a completed local USB commit.
// The hardware never resumes movement after reboot, even with valid stored
// thresholds: CliffGuard starts MissingSample and requires local USB rearm.
bool load_calibration() {
  desk_robot::CliffCalibrationOwner owner{};
  if (esp_efuse_mac_get_default(owner.data()) != ESP_OK ||
      !desk_robot::valid_cliff_calibration_owner(owner)) return false;
  Preferences preferences;
  if (!preferences.begin("cliffsafety", true)) return false;
  desk_robot::BoundStoredCliffCalibration saved{};
  const bool right_length =
      preferences.getBytesLength("calibration") == saved.size();
  const size_t read = right_length
      ? preferences.getBytes("calibration", saved.data(), saved.size()) : 0;
  preferences.end();
  desk_robot::CliffConfig decoded{};
  return desk_robot::decode_nvs_bound_calibration(
             saved.data(), read, owner, decoded) &&
         cliff_guard.configure(decoded);
}

bool save_calibration() {
  if (!cliff_guard.configured()) return false;
  desk_robot::CliffCalibrationOwner owner{};
  if (esp_efuse_mac_get_default(owner.data()) != ESP_OK ||
      !desk_robot::valid_cliff_calibration_owner(owner)) return false;
  const auto saved = desk_robot::encode_bound_calibration(cliff_guard.configuration(), owner);
  Preferences preferences;
  if (!preferences.begin("cliffsafety", false)) return false;
  const size_t written =
      preferences.putBytes("calibration", saved.data(), saved.size());
  preferences.end();
  return written == saved.size();
}

template <typename Limits, typename ReadFn, typename ConfigureFn>
bool load_nvs_limits(const char* ns, ReadFn reader, ConfigureFn configure) {
  desk_robot::CliffCalibrationOwner owner{};
  if (esp_efuse_mac_get_default(owner.data()) != ESP_OK) return false;
  Preferences preferences;
  if (!preferences.begin(ns, true)) return false;
  Limits limits{};
  const bool loaded = reader(preferences, owner, limits);
  preferences.end();
  return loaded && configure(limits);
}

template <typename Limits, typename WriteFn>
bool save_nvs_limits(const char* ns, bool ready, const Limits& limits,
                     WriteFn writer) {
  desk_robot::CliffCalibrationOwner owner{};
  if (!ready || esp_efuse_mac_get_default(owner.data()) != ESP_OK) return false;
  Preferences preferences;
  if (!preferences.begin(ns, false)) return false;
  const bool saved = writer(preferences, owner, limits);
  preferences.end();
  return saved;
}

bool erase_nvs_namespace(const char* ns) {
  Preferences preferences;
  if (!preferences.begin(ns, false)) return false;
  const bool cleared = preferences.clear();
  preferences.end();
  return cleared;
}

bool load_imu_calibration() {
  return load_nvs_limits<desk_robot::ImuAttitudeLimits>(
      "imusafety",
      desk_robot::read_stored_imu_calibration<Preferences>,
      [](const desk_robot::ImuAttitudeLimits& limits) {
        return control.configure_imu_attitude_limits(limits);
      });
}

bool save_imu_calibration() {
  return save_nvs_limits(
      "imusafety", control.imu_attitude_configured(),
      control.imu_attitude_limits(),
      desk_robot::write_stored_imu_calibration<Preferences>);
}

bool load_lift_calibration() {
  return load_nvs_limits<desk_robot::LiftTravelLimits>(
      "liftsafety",
      desk_robot::read_stored_lift_calibration<Preferences>,
      [](const desk_robot::LiftTravelLimits& limits) {
        return control.configure_lift_travel_limits(limits);
      });
}

bool save_lift_calibration() {
  return save_nvs_limits(
      "liftsafety", control.lift_limits_configured(), control.lift_limits(),
      desk_robot::write_stored_lift_calibration<Preferences>);
}

bool load_jaw_calibration() {
  return load_nvs_limits<desk_robot::JawForceLimits>(
      "jawsafety",
      desk_robot::read_stored_jaw_calibration<Preferences>,
      [](const desk_robot::JawForceLimits& limits) {
        return control.configure_jaw_force_limits(limits);
      });
}

bool save_jaw_calibration() {
  return save_nvs_limits(
      "jawsafety", control.jaw_force_limits_configured(),
      control.jaw_force_limits(),
      desk_robot::write_stored_jaw_calibration<Preferences>);
}

bool load_directional_calibration() {
  return load_nvs_limits<desk_robot::DirectionalClearanceLimits>(
      "dirsafety",
      desk_robot::read_stored_directional_calibration<Preferences>,
      [](const desk_robot::DirectionalClearanceLimits& limits) {
        return control.configure_directional_clearance(limits);
      });
}

bool save_directional_calibration() {
  return save_nvs_limits(
      "dirsafety", control.directional_clearance_configured(),
      control.directional_clearance_limits(),
      desk_robot::write_stored_directional_calibration<Preferences>);
}

#else
desk_robot::BodyControl control;
#endif
// Recovery is deliberately unavailable on the head UART or network bridge.
desk_robot::LineReceiver usb_receiver(true);
desk_robot::LineReceiver head_receiver(false, true);
HardwareSerial head_uart(2);
// UART output is never sent synchronously inside the sensor/heartbeat loop.
// Two full worst-case replies fit per port; saturation drops an ACK rather
// than holding the local STOP and watchdog behind UART backpressure.
using ReplyQueue = desk_robot::ReplyTxQueue<2 * (desk_robot::kReplyCapacity + 2)>;
ReplyQueue head_replies;
ReplyQueue usb_replies;
bool pwm_ready = false;
#if DESK_ROBOT_FULL_SENSORS
bool lift_pwm_attached = false;
bool grip_pwm_attached = false;
int applied_lift = -1;
int applied_grip = -1;
#endif
#if !DESK_ROBOT_STEPPER && DESK_ROBOT_FULL_SENSORS && DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED
desk_robot::DcDutyRamp left_duty_ramp;
desk_robot::DcDutyRamp right_duty_ramp;
int applied_left = 0;
int applied_right = 0;
#endif

void all_motor_inputs_low() {
  for (int pin : body_pins::kMotorPins) {
    // Preload the GPIO latch before enabling the output (Arduino ESP32 2.0.17).
    digitalWrite(pin, LOW);
    pinMode(pin, OUTPUT);
  }
}

void zero_motor_pwm() {
#if DESK_ROBOT_STEPPER
  // Clear all phase inputs; coast is an unqualified conservative power default.
  for (int pin : body_pins::kMotorPins) digitalWrite(pin, LOW);
#else
  for (int channel : body_pins::kMotorChannels) ledcWrite(channel, 0);
#endif
}

#if !DESK_ROBOT_STEPPER && DESK_ROBOT_FULL_SENSORS && DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED
void write_motor_pair(int forward_channel, int reverse_channel, int percent) {
  // Zero inactive side first; neither direction is driven during a reversal.
  const unsigned duty = static_cast<unsigned>(abs(percent) * 255 / 100);
  if (percent > 0) {
    ledcWrite(reverse_channel, 0);
    ledcWrite(forward_channel, duty);
  } else {
    ledcWrite(forward_channel, 0);
    ledcWrite(reverse_channel, percent < 0 ? duty : 0);
  }
}
#elif DESK_ROBOT_STEPPER
void write_stepper(const int (&pins)[4], std::uint8_t mask) {
  // Reject every pattern outside the eight half-steps and explicit coast.
  switch (mask) {
    case 0: case 1: case 3: case 2: case 6: case 4: case 12: case 8: case 9:
      break;
    default:
      mask = 0;
  }
  // Remove inactive coils before enabling the next phase. No blocking step call.
  for (int phase = 0; phase < 4; ++phase)
    if ((mask & (1U << phase)) == 0) digitalWrite(pins[phase], LOW);
  for (int phase = 0; phase < 4; ++phase)
    if ((mask & (1U << phase)) != 0) digitalWrite(pins[phase], HIGH);
}
#endif

#if DESK_ROBOT_FULL_SENSORS
unsigned servo_duty(int degrees) {
  return body_pins::servo_duty_for_degrees(
      degrees, body_pins::kServoMinUs, body_pins::kServoMaxUs);
}
#endif

#if defined(DESK_ROBOT_ENABLE_DC_WATCHDOG) && DESK_ROBOT_ENABLE_DC_WATCHDOG
void enforce_motor_heartbeat(bool advance) {
  const auto& drive = control.state();
  const bool allow_heartbeat = DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED &&
      pwm_ready && drive.armed &&
      (drive.left != 0 || drive.right != 0);
  if (advance) {
    // Only the full sensor loop can generate CPU heartbeat edges.
    bool pulse = motor_heartbeat.update(millis(), allow_heartbeat);
    if (pulse && !motor_heartbeat.check_authority(millis(), allow_heartbeat))
      pulse = false;
    digitalWrite(body_pins::kDcHeartbeatPin, pulse ? HIGH : LOW);
  } else if (!motor_heartbeat.check_authority(millis(), allow_heartbeat)) {
    // UART/outputs must enforce a missed deadline or STOP without extending
    // the independent one-shot or clearing the existing fault latch.
    digitalWrite(body_pins::kDcHeartbeatPin, LOW);
  }
  if (motor_heartbeat.missed_deadline()) {
    // Stop both wheels before writing PWM; preserve a held payload.
    control.motor_watchdog_trip();
  }
}
#endif

void apply_outputs() {
  // All output paths, including commands received on either UART, recheck the
  // local interlock/timers immediately before writing the physical pins.
#if DESK_ROBOT_FULL_SENSORS
  sample_raw_bumper();
  sample_raw_touch(millis());
#endif
  control.tick(millis());
#if defined(DESK_ROBOT_ENABLE_DC_WATCHDOG) && DESK_ROBOT_ENABLE_DC_WATCHDOG
  enforce_motor_heartbeat(false);
#endif
#if !DESK_ROBOT_FULL_SENSORS
  // Historical unguarded DC profiles are diagnostic-only. Even a valid
  // remote/local ARM must never drive the H-bridge or attach a servo here.
  // A physical actuator can be enabled only through a qualified full guard.
  control.force_disarm();
  zero_motor_pwm();
#else
  if (!pwm_ready) {
    control.force_disarm();
    zero_motor_pwm();
    if (lift_pwm_attached || grip_pwm_attached) {
      for (int pin : body_pins::kServoPins) {
        digitalWrite(pin, LOW);
        ledcDetachPin(pin);
        pinMode(pin, OUTPUT);
      }
      lift_pwm_attached = false;
      grip_pwm_attached = false;
      applied_lift = -1;
      applied_grip = -1;
    }
#if !DESK_ROBOT_STEPPER && DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED
    left_duty_ramp.reset();
    right_duty_ramp.reset();
    applied_left = 0;
    applied_right = 0;
#endif
    return;
  }
  const auto& state = control.state();
#if DESK_ROBOT_STEPPER
#if !DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED
  // This is the default release-safe state: no coil may be energized when
  // there is no independently timed and physically qualified motor cutoff.
  // A software watchdog is not a substitute if the WROOM CPU stalls.
  control.force_disarm();
  write_stepper(body_pins::kLeftStepperPins, 0);
  write_stepper(body_pins::kRightStepperPins, 0);
#else
  write_stepper(body_pins::kLeftStepperPins,
                left_stepper.update(micros(), state.left, state.armed));
  left_stepper.record_commit(micros());
  write_stepper(body_pins::kRightStepperPins,
                right_stepper.update(micros(), state.right, state.armed));
  right_stepper.record_commit(micros());
#endif
#else
#if DESK_ROBOT_FULL_SENSORS && !DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED
  // A CPU heartbeat alone does NOT certify its external one-shot and nSLEEP.
  // Keep every DRV8833 bridge input LOW until the physical cutoff is proven.
  zero_motor_pwm();
#else
  if ((applied_left > 0 && state.left < 0) ||
      (applied_left < 0 && state.left > 0) ||
      (applied_right > 0 && state.right < 0) ||
      (applied_right < 0 && state.right > 0)) {
    zero_motor_pwm();
    // Both wheels coast before a polarity change. Restart the duty ramp
    // rather than applying the opposite PWM after a blocking delay.
    left_duty_ramp.reset();
    right_duty_ramp.reset();
  }
  const auto now_us = micros();
  applied_left = left_duty_ramp.update(now_us, state.left, state.armed);
  applied_right = right_duty_ramp.update(now_us, state.right, state.armed);
  write_motor_pair(body_pins::kMotorChannels[0], body_pins::kMotorChannels[1], applied_left);
  write_motor_pair(body_pins::kMotorChannels[2], body_pins::kMotorChannels[3], applied_right);
#endif
#endif
  if ((!state.servos_attached || !state.lift_attached) && lift_pwm_attached) {
    digitalWrite(body_pins::kLiftServo, LOW);  // preload before switching away from LEDC
    ledcDetachPin(body_pins::kLiftServo);
    pinMode(body_pins::kLiftServo, OUTPUT);
    lift_pwm_attached = false;
    applied_lift = -1;
  }
  if ((!state.servos_attached || !state.grip_attached) && grip_pwm_attached) {
    digitalWrite(body_pins::kGripServo, LOW);  // preload before switching away from LEDC
    ledcDetachPin(body_pins::kGripServo);
    pinMode(body_pins::kGripServo, OUTPUT);
    grip_pwm_attached = false;
    applied_grip = -1;
  }
  if (state.servos_attached) {
    if (state.lift_attached && !lift_pwm_attached && servo_duty(state.lift) > 0U) {
      ledcWrite(body_pins::kServoChannels[0], servo_duty(state.lift));
      ledcAttachPin(body_pins::kLiftServo, body_pins::kServoChannels[0]);
      lift_pwm_attached = true;
      applied_lift = state.lift;
    } else if (lift_pwm_attached && state.lift != applied_lift &&
               servo_duty(state.lift) > 0U) {
      ledcWrite(body_pins::kServoChannels[0], servo_duty(state.lift));
      applied_lift = state.lift;
    }
    if (state.grip_attached && !grip_pwm_attached &&
        control.verify_jaw_attach(millis()) && servo_duty(state.grip) > 0U) {
      ledcWrite(body_pins::kServoChannels[1], servo_duty(state.grip));
      ledcAttachPin(body_pins::kGripServo, body_pins::kServoChannels[1]);
      grip_pwm_attached = true;
      applied_grip = state.grip;
    } else if (grip_pwm_attached && state.grip != applied_grip &&
               servo_duty(state.grip) > 0U) {
      ledcWrite(body_pins::kServoChannels[1], servo_duty(state.grip));
      applied_grip = state.grip;
    }
  }
#endif  // DESK_ROBOT_FULL_SENSORS
}

const char* arm_command_verb(const char* reply) {
  if (strcmp(reply, "OK arm") == 0) return "arm";
  if (strcmp(reply, "OK armdrive") == 0) return "armdrive";
  if (strcmp(reply, "OK armlift") == 0) return "armlift";
  return nullptr;
}

void process_input(HardwareSerial& stream, desk_robot::LineReceiver& receiver,
                   ReplyQueue& replies, bool local_usb) {
  char reply[desk_robot::kReplyCapacity]{};
  // Bounded read prevents sustained input from starving the other port/timers.
  for (int bytes = 0; bytes < 64 && stream.available() > 0; ++bytes) {
    const char received = static_cast<char>(stream.read());
    // A completed pose reply uses the WROOM's 64-bit monotonic microsecond
    // clock. Non-pose commands ignore the timestamp; UART reads stay bounded.
    const std::uint64_t sample_us = received == '\n' ?
        static_cast<std::uint64_t>(esp_timer_get_time()) : 0ULL;
#if DESK_ROBOT_FULL_SENSORS
    // A pending UART command must see both current local interlocks.
    if (sample_raw_bumper()) apply_outputs();
    if (sample_raw_touch(millis())) apply_outputs();
#endif
#if defined(DESK_ROBOT_ENABLE_DC_WATCHDOG) && DESK_ROBOT_ENABLE_DC_WATCHDOG
    // Latch a CPU pause before a pending command can reuse an old drive.
    enforce_motor_heartbeat(false);
#endif
    const bool completed = receiver.feed(received, millis(), control, reply,
                                          sizeof(reply), sample_us);
    const char* arm_verb = completed ? arm_command_verb(reply) : nullptr;
    if (arm_verb != nullptr && !pwm_ready) {
      control.force_disarm();
      desk_robot::format_reply(reply, sizeof(reply), "ERR %s pwm_unavailable", arm_verb);
    }
#if DESK_ROBOT_STEPPER && !DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED
    if (arm_verb != nullptr) {
      control.force_disarm();
      desk_robot::format_reply(reply, sizeof(reply), "ERR %s stepper_cutoff_unqualified", arm_verb);
    }
#endif
#if defined(DESK_ROBOT_ENABLE_DC_WATCHDOG) && DESK_ROBOT_ENABLE_DC_WATCHDOG
    // Successful local USB rearm alone clears the missed CPU heartbeat.
    if (completed && local_usb && strcmp(reply, "OK rearm") == 0)
      motor_heartbeat.reset();
#endif
#if DESK_ROBOT_FULL_SENSORS
    if (completed && local_usb && strcmp(reply, "OK calcommit") == 0 &&
        !save_calibration()) {
      // A partially written or unavailable NVS record cannot silently allow
      // operation on a calibration that would disappear next boot.
      cliff_guard.configure(desk_robot::CliffConfig{});
      control.force_disarm();
      desk_robot::format_reply(reply, sizeof(reply), "ERR calcommit nvs_write_failed");
    }
    if (completed && local_usb && strcmp(reply, "OK calimucommit") == 0 &&
        !save_imu_calibration()) {
      control.invalidate_imu_attitude_calibration();
      erase_nvs_namespace("imusafety");
      desk_robot::format_reply(reply, sizeof(reply), "ERR calimucommit nvs_write_failed");
    }
    if (completed && local_usb && strcmp(reply, "OK calimureset") == 0 &&
        !erase_nvs_namespace("imusafety")) {
      desk_robot::format_reply(reply, sizeof(reply), "ERR calimureset nvs_erase_failed");
    }
    if (completed && local_usb && strcmp(reply, "OK calliftcommit") == 0 &&
        !save_lift_calibration()) {
      control.invalidate_lift_travel_limits();
      erase_nvs_namespace("liftsafety");
      desk_robot::format_reply(reply, sizeof(reply), "ERR calliftcommit nvs_write_failed");
    }
    if (completed && local_usb && strcmp(reply, "OK calliftreset") == 0 &&
        !erase_nvs_namespace("liftsafety")) {
      desk_robot::format_reply(reply, sizeof(reply), "ERR calliftreset nvs_erase_failed");
    }
    if (completed && local_usb && strcmp(reply, "OK caljawcommit") == 0 &&
        !save_jaw_calibration()) {
      control.invalidate_jaw_force_limits();
      erase_nvs_namespace("jawsafety");
      desk_robot::format_reply(reply, sizeof(reply), "ERR caljawcommit nvs_write_failed");
    }
    if (completed && local_usb && strcmp(reply, "OK caljawreset") == 0 &&
        !erase_nvs_namespace("jawsafety")) {
      desk_robot::format_reply(reply, sizeof(reply), "ERR caljawreset nvs_erase_failed");
    }
    if (completed && local_usb && strcmp(reply, "OK caldircommit") == 0 &&
        !save_directional_calibration()) {
      control.invalidate_directional_clearance();
      erase_nvs_namespace("dirsafety");
      desk_robot::format_reply(reply, sizeof(reply), "ERR caldircommit nvs_write_failed");
    }
    if (completed && local_usb && strcmp(reply, "OK caldirreset") == 0 &&
        !erase_nvs_namespace("dirsafety")) {
      desk_robot::format_reply(reply, sizeof(reply), "ERR caldirreset nvs_erase_failed");
    }
#else
    (void)local_usb;
#endif
    apply_outputs();  // apply accepted command/expired timer before acknowledging
#if DESK_ROBOT_FULL_SENSORS
    // The contact can open between command validation and output application.
    // Do not acknowledge a motion/recovery decision that this new sample vetoed.
    if (completed && control.state().bumper_raw)
      desk_robot::veto_motion_ack(reply, sizeof(reply), desk_robot::MotionAckVeto::BumperActive);
    if (completed && control.state().touch_blocked())
      desk_robot::veto_motion_ack(reply, sizeof(reply), desk_robot::MotionAckVeto::TouchActive);
#endif
#if defined(DESK_ROBOT_ENABLE_DC_WATCHDOG) && DESK_ROBOT_ENABLE_DC_WATCHDOG
    // A deadline can also expire while processing the command itself.
    if (completed && motor_heartbeat.missed_deadline())
      desk_robot::veto_motion_ack(reply, sizeof(reply),
                                 desk_robot::MotionAckVeto::MotorWatchdogLatched);
#endif
    if (completed) {
      control.veto_unapplied_motion_ack(reply, sizeof(reply));
      // STOP/HALT already took effect before acknowledgement. Keep the
      // small final reply out of the normal status backlog without splicing
      // it into any JSON line that has begun transmitting.
      const auto urgent_kind = desk_robot::urgent_reply_kind(reply);
      if (receiver.finalize_reply(reply, sizeof(reply))) {
        if (urgent_kind != desk_robot::UrgentReplyKind::None)
          replies.enqueue_priority_line(reply, urgent_kind);
        else
          replies.enqueue_line(reply);
      }
    }
  }
}
}  // namespace

void setup() {
  // The first hardware action disables every motor/phase input, before UART.
  all_motor_inputs_low();
#if defined(DESK_ROBOT_ENABLE_DC_WATCHDOG) && DESK_ROBOT_ENABLE_DC_WATCHDOG
  // Pin must stay LOW until the first complete local safety and dock pass.
  // The external CD74HC123 Q, not this GPIO, may drive DRV8833 nSLEEP.
  digitalWrite(body_pins::kDcHeartbeatPin, LOW);
  pinMode(body_pins::kDcHeartbeatPin, OUTPUT);
  motor_heartbeat.reset();
#endif
  // This is observation identity only, not cryptographic authentication.
  // New WROOM boots must not reuse the last IMU observation session.
  control.set_boot_epoch(esp_random() | 1U);
#if !DESK_ROBOT_FULL_SENSORS || \
    (DESK_ROBOT_STEPPER && !DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED) || \
    (!DESK_ROBOT_STEPPER && DESK_ROBOT_FULL_SENSORS && \
     !DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED)
  // Neither a legacy DC bench, a software heartbeat nor simulated guard
  // readings qualify motor power. Unguarded images are actuator-inert;
  // guarded images require an independently measured external cutoff.
  control.inhibit_unqualified_motor_cutoff();
#endif
#if DESK_ROBOT_FULL_SENSORS
  // The touch breakout OUT is actively driven and powered at 3.3V.
  // GPIO34 has no internal pullup; do not leave it floating when fitted.
  pinMode(body_pins::kTouchOutput, INPUT);
#if defined(DESK_ROBOT_ENABLE_BUMPER) && DESK_ROBOT_ENABLE_BUMPER
  pinMode(body_pins::kBumperInput, INPUT); // external pullup mandatory
#endif
// GPIO36/39 are reserved for independent read-only dock NEC RMT inputs.
// Reed and PIR use optional MCP23017 GPIOB, not MCU pinMode.
// The existing decoder is compiled only with DESK_ROBOT_ENABLE_TERMINAL_IR;
// no IR evidence authorizes motor movement or charger contacts.
#endif
  for (int pin : body_pins::kServoPins) {
    digitalWrite(pin, LOW);
    pinMode(pin, OUTPUT);
  }
  pwm_ready = true;
#if !DESK_ROBOT_STEPPER
  for (int i = 0; i < 4; ++i) {
    if (ledcSetup(body_pins::kMotorChannels[i], body_pins::kMotorFrequency,
                  body_pins::kMotorResolution) == 0) pwm_ready = false;
    ledcWrite(body_pins::kMotorChannels[i], 0);
  }
#endif
  for (int channel : body_pins::kServoChannels) {
    if (ledcSetup(channel, body_pins::kServoFrequency,
                  body_pins::kServoResolution) == 0) pwm_ready = false;
    ledcWrite(channel, 0);
  }
#if !DESK_ROBOT_STEPPER
  // Keep GPIO LOW ownership until every PWM timer has initialized safely.
  if (pwm_ready) {
    for (int i = 0; i < 4; ++i)
      ledcAttachPin(body_pins::kMotorPins[i], body_pins::kMotorChannels[i]);
  }
#endif
  zero_motor_pwm();
  Serial.begin(115200);
  head_uart.begin(115200, SERIAL_8N1, body_pins::kUartRx, body_pins::kUartTx);
#if DESK_ROBOT_FULL_SENSORS
  // Keep motors and servos de-energized through all five device inits.
  // No accepted calibration is embedded in this image. A local calibration
  // commit and a fresh manual USB rearm are required before any arm can pass.
#if DESK_ROBOT_EXTRA_RANGERS
  // The complete eight-ranger product includes the 0x71 accessory mux.
  // A startup NACK is not proof of isolation on this required topology.
  tof.note_optional_mux_present();
#endif
  if (!tof.begin(body_pins::kSensorSda, body_pins::kSensorScl)) {
    cliff_guard.bus_fault();
    Serial.printf("ERR sensor_init check_mux_0x70_and_five_critical_vl53l0x_channels "
                  "boot_mask=0x%02x critical_mask=0x1f\n",
                  static_cast<unsigned>(tof.boot_health_mask()));
  } else {
    Serial.printf("OK sensor_init five_critical_vl53l0x_channels_three_diagnostic "
                  "boot_mask=0x%02x critical_mask=0x1f diagnostic_mask=0x%02x\n",
                  static_cast<unsigned>(tof.boot_health_mask()),
                  static_cast<unsigned>(tof.boot_health_mask() >> 5U));
  }
  // This is a required sensor for the selected physical robot core. No
  // optional board or stale sample is allowed to bypass the local arm gate.
  // A fresh IMU is not sufficient to declare upright/held safety.
  control.require_imu_for_motion(true);
  control.require_imu_attitude_guard(true);
  if (load_imu_calibration()) {
    Serial.println("OK imu_calibration_loaded fresh_samples_and_local_rearm_required");
  } else {
    Serial.println("WARN imu_setup_required use_local_usb_calimu_calimubounds_calimucommit");
  }

  // Default firmware leaves lift and jaw unpowered until local USB NVS setup.
  control.require_lift_travel_limits(true);
  if (load_lift_calibration()) {
    Serial.println("OK lift_calibration_loaded");
  } else {
    Serial.println("WARN lift_travel_unqualified servos_locked");
  }
  control.require_grip_feedback(true);
  if (load_jaw_calibration()) {
    Serial.println("OK jaw_force_limits_loaded");
  } else {
    Serial.println("WARN jaw_force_limits_unqualified jaw_locked");
  }
  if (load_directional_calibration()) {
    Serial.println("OK directional_clearance_loaded");
  } else {
    Serial.println("WARN directional_clearance_unqualified forward_only");
  }
  // The same upstream Wire bus can read WHO_AM_I from the owned BerryIMU
  // before motion is ever enabled. No IMU driver, sensor fusion, second
  // controller or unqualified safety thresholds are silently installed.
  // MPU6050 uses WHO_AM_I at 0x75 on 0x68/0x69; BerryIMU has paired
  // WHO_AM_I at 0x0f. No second bus, no speculative pin swap.
  // Sensor bringup is independently diagnosable on USB. Even if one ToF
  // channel fails to initialize, Wire was opened with a bounded timeout by
  // TofBus.begin. We can identify the owned upstream IMU without granting
  // movement: the ToF guard remains fault-latched.
  const auto imu = tof.probe_imu();
  control.set_imu_identity(imu.family, imu.gyro_id, imu.aux_id);
  if (imu.family != 0 &&
      !berry_imu.begin(Wire, desk_robot::BerryImu::identify(imu.gyro_id, imu.aux_id),
                      imu.gyro_address, imu.aux_address)) {
    Serial.println("WARN six_axis_sample_init_failed");
  }
  Serial.printf(
      "INFO imu_probe family=%u gyro_id=0x%02x gyro_addr=0x%02x aux_id=0x%02x aux_addr=0x%02x unqualified",
      static_cast<unsigned>(imu.family),
      static_cast<unsigned>(imu.gyro_id),
      static_cast<unsigned>(imu.gyro_address),
      static_cast<unsigned>(imu.aux_id),
      static_cast<unsigned>(imu.aux_address));
  Serial.println();
  // Optional CAP1188 on mux 0x71 channel 0: prefer 0x29, accept 0x28
  // only after manufacturer and product ID checks on the isolated bus.
  // The dedicated AT42QT1010 GPIO34 remains the actual touch stop.
  const bool petting_present = tof.clients_accessible() && cap1188.begin(Wire);
  if (cap1188.consume_mux_fault()) {
    tof.note_shared_mux_fault(cliff_guard);
    invalidate_shared_bus_if_faulted();
  }
  Serial.println(petting_present ? "INFO cap1188_read_only_available" :
                   "INFO cap1188_missing_or_wrong_id");
#if DESK_ROBOT_ENABLE_PAW_RAW
  paw_pulse.bind_wire(Wire);
  const bool paw_present = tof.clients_accessible() && paw_pulse.begin(Wire);
  if (paw_pulse.consume_mux_fault()) {
    tof.note_shared_mux_fault(cliff_guard);
    invalidate_shared_bus_if_faulted();
  }
  if (paw_present && !control.paw_raw_consent() && tof.clients_accessible()) {
    paw_pulse.set_acquisition_enabled(false);
    if (paw_pulse.consume_mux_fault()) {
      tof.note_shared_mux_fault(cliff_guard);
      invalidate_shared_bus_if_faulted();
    }
  }
  Serial.println(paw_present ? "INFO max30102_raw_optical_available" :
                               "INFO max30102_optional_unavailable");
#if defined(DESK_ROBOT_MAX30102_FIFO_IR_FIRST) && DESK_ROBOT_MAX30102_FIFO_IR_FIRST
  Serial.println("INFO max30102_fifo_ir_first_compiled_unqualified");
#else
  Serial.println("INFO max30102_fifo_red_first_compiled_unqualified");
#endif
#else
  Serial.println("INFO max30102_raw_collection_disabled");
#endif
  const bool accessory_mux = tof.clients_accessible() && accessories.begin(
      Wire, [] { return tof.bus_accessible(); });
#if defined(DESK_ROBOT_REQUIRE_FUEL_MONITOR) && DESK_ROBOT_REQUIRE_FUEL_MONITOR
  // Full battery robot cannot move when its fuel gauge is missing/stale.
  // A valid digital voltage read does not certify the pack or charger.
  control.require_fuel_monitor(true);
  Serial.println(accessories.readings().gauge.fuel_present ?
      "INFO required_max17048_found_unqualified_until_first_read" :
      "ERR required_max17048_missing_motor_locked");
#endif
  // A mux ACK proves presence even if downstream configuration/readback
  // fails. Do not use sensor begin() success as the isolation contract.
  // This also protects the five-ranger bench if a later 0x71 probe succeeds.
  if (cap1188.present() ||
#if DESK_ROBOT_ENABLE_PAW_RAW
      paw_pulse.mux_present() ||
#endif
      accessories.mux_present())
    tof.note_optional_mux_present();
  Serial.println(accessory_mux ? "INFO optional_accessory_bus_probed" :
                                 "INFO optional_accessory_bus_unavailable");
  // Publish safe runtime discovery bitmask regardless of DESK_ROBOT_ENABLE_* flags.
  // Clear mask if the shared bus faulted during startup probing (fail-closed).
  const std::uint16_t discovered_mask =
      tof.clients_accessible() ? compute_accessory_discovery_mask() : 0U;
  control.set_accessory_discovery_mask(discovered_mask);
  Serial.printf("INFO accessory_discovery mask=0x%03x bmp280=%u apds9960=%u mcp23017=%u ina226=%u\n",
                static_cast<unsigned>(discovered_mask),
                (discovered_mask & kAccDiscBmp280) ? 1U : 0U,
                (discovered_mask & kAccDiscApds9960) ? 1U : 0U,
                (discovered_mask & kAccDiscMcp23017) ? 1U : 0U,
                (discovered_mask & kAccDiscIna226) ? 1U : 0U);
#if DESK_ROBOT_ENABLE_HAPTIC
  Serial.println(accessories.haptic_ready() ?
      "INFO haptic_edge_source_ready_external_one_shot_required" :
      "WARN haptic_edge_source_disabled_or_unverified");
#endif
  // Both demodulated IR receiver inputs are optional observed evidence.
  // The main WROOM motor guard never consumes this signal to arm itself.
#if defined(DESK_ROBOT_ENABLE_TERMINAL_IR) && DESK_ROBOT_ENABLE_TERMINAL_IR
  const bool ir_ready = terminal_ir.begin(
      body_pins::kTerminalIrLeftInput, body_pins::kTerminalIrRightInput);
  Serial.println(ir_ready ? "INFO dual_nec_rmt_rx_ready_read_only" :
                            "WARN dual_nec_rmt_rx_unavailable_motion_unchanged");
#endif
#if defined(DESK_ROBOT_REQUIRE_DC_NFAULT) && DESK_ROBOT_REQUIRE_DC_NFAULT
  // Full guarded DC build demands fresh LOW-active DRV8833 nFAULT evidence
  // on MCP23017 GPB3, not merely a toggling CPU heartbeat. Absence holds
  // motor outputs off until real GPIOB evidence and local USB rearm.
  control.require_dc_driver_fault_monitor(true);
  Serial.println("INFO dc_driver_nfault_gpb3_required_unqualified_hardware");
#endif
#if defined(DESK_ROBOT_REQUIRE_DOCK_MONITOR) && DESK_ROBOT_REQUIRE_DOCK_MONITOR
  control.require_dock_monitor(true);
  Serial.println(accessories.readings().dock.present ?
      "INFO required_dock_gpio_found_unverified_until_first_read" :
      "ERR required_dock_gpio_missing_motor_locked");
#endif
  if (load_calibration()) {
    Serial.println("OK calibration_loaded samples_and_local_rearm_required");
  } else {
    Serial.println("ERR calibration_missing_or_invalid use_local_usb_calfloor_calfront_calfresh_calcommit");
  }
#endif
  Serial.println(pwm_ready ?
#if DESK_ROBOT_STEPPER
#if !DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED
      "READY desk-robot-body stepper motor_disabled_cutoff_unqualified" :
#else
      "READY desk-robot-body stepper disarmed local_rearm_required" :
#endif
#elif DESK_ROBOT_FULL_SENSORS
#if !DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED
      "READY desk-robot-body dc_guarded motor_disabled_cutoff_unqualified" :
#else
      "READY desk-robot-body dc_guarded disarmed local_rearm_required" :
#endif
#else
      "READY desk-robot-body dc_bench_only disarmed" :
#endif
      "ERR boot pwm_unavailable");
}

#if DESK_ROBOT_FULL_SENSORS
void invalidate_shared_bus_if_faulted() {
  if (tof.clients_accessible()) return;
  // A client after the range scan can hold SDA/SCL. No more I2C work,
  // no cached evidence and no wait for the next scan before stopping.
  tof.observe_shared_bus_fault(cliff_guard);
  control.invalidate_side_ranges();
  control.invalidate_range_optics();
  berry_imu.invalidate_bus();
  control.set_imu(berry_imu.reading());
  cap1188.invalidate_bus();
  control.set_cap(false, 0);
#if DESK_ROBOT_ENABLE_PAW_RAW
  paw_pulse.invalidate_bus();
  control.set_paw_pulse(paw_pulse.sample());
#endif
  accessories.invalidate_bus();
  control.set_accessories(accessories.readings(), millis());
  control.set_accessory_discovery_mask(0U);
}

void service_safety_checkpoint() {
  // No new motor permission or heartbeat edge: enforce existing authority
  // and deadlines before the next synchronous client gets the shared bus.
  invalidate_shared_bus_if_faulted();
  poll_touch(millis());
  apply_outputs();
#if DESK_ROBOT_ENABLE_HAPTIC
  if (!control.haptic_feedback_allowed()) accessories.cancel_pending_haptic();
#endif
}

void publish_lane5_safety(const desk_robot::AccessoryReadings& readings,
                          std::uint32_t assessed_at_ms, void*) {
  // Publish mandatory dock/GPIOA/GPB3 safety evidence and coast motors
  // before lane 5 proceeds with optional haptic or NFC I2C transactions.
  invalidate_shared_bus_if_faulted();
  control.set_accessories(readings, assessed_at_ms);
  service_safety_checkpoint();
}
#endif

void loop() {
#if DESK_ROBOT_FULL_SENSORS
  // Apply an open NC contact before the first potentially blocking bus read.
  if (sample_raw_bumper()) apply_outputs();
  // Sample raw touch before any potentially blocking shared bus transfer.
  // Poll again after IMU work below; the gesture clock is independent.
  poll_touch(millis());
  // Expire an old drive before starting another synchronous sensor call.
  // New UART commands still wait for the complete critical sensor pass.
  service_safety_checkpoint();
  if (tof.ready()) {
    const auto scan_ms = millis();
    const auto errors_before = tof.errors();
    tof.poll(cliff_guard, scan_ms);
    desk_robot::publish_range_telemetry(
        tof, control, scan_ms, tof.errors() != errors_before);
  }
  // A fault must reach the physical outputs before another shared I2C
  // transaction can block. Preserve holding PWM through apply_outputs().
  if (!cliff_guard.evaluate(millis())) apply_outputs();
  service_safety_checkpoint();
  if (tof.clients_accessible()) berry_imu.poll(millis());
  if (!tof.clients_accessible()) {
    berry_imu.invalidate_bus();
    accessories.invalidate_bus();
  }
  const bool was_armed_before_imu = control.state().armed;
  control.set_imu(berry_imu.reading());
  // Apply a newly detected IMU veto before optional I2C can delay STOP.
  // A stale/invalid frame is handled by tick inside apply_outputs().
  if (was_armed_before_imu &&
      (!control.state().armed || !control.imu_fresh(millis()))) {
    apply_outputs();
  }
  poll_touch(millis());
  poll_optional(millis());
  if (control.state().bumper_raw) apply_outputs();
  service_safety_checkpoint();
  accessories.set_lane5_safety_callback(publish_lane5_safety, nullptr);
  if (tof.clients_accessible() && !accessories.poll(millis()))
    tof.note_shared_mux_fault(cliff_guard);
  invalidate_shared_bus_if_faulted();
  control.set_accessories(accessories.readings(), millis());
  service_safety_checkpoint();
#if defined(DESK_ROBOT_ENABLE_TERMINAL_IR) && DESK_ROBOT_ENABLE_TERMINAL_IR
  terminal_ir.poll(millis());  // bounded, nonblocking, after cliff/dock reads
  const auto ir_assessed_at_ms = millis();
  control.set_terminal_ir(terminal_ir.evidence(ir_assessed_at_ms), ir_assessed_at_ms);
#endif
  service_safety_checkpoint();
#endif
#if DESK_ROBOT_ENABLE_HAPTIC
  control.set_haptic_pulse_busy(accessories.haptic_busy(millis()));
#endif
  apply_outputs();
  process_input(head_uart, head_receiver, head_replies, false);
  process_input(Serial, usb_receiver, usb_replies, true);
  // Never wait for the complete JSON/status wire time. Each port transfers
  // at most 32 already-bufferable bytes after safety and input handling.
  head_replies.drain(head_uart);
  usb_replies.drain(Serial);
#if DESK_ROBOT_FULL_SENSORS
  // One non-authoritative context client per loop, after both UART RX slices.
  // This bounds the optional work ahead of the next safety/STOP service.
  static bool cap_next = true;
  if (cap_next) {
    std::uint8_t cap_zones = 0;
    if (tof.clients_accessible() && cap1188.present()) {
      if (cap1188.poll(millis(), cap_zones)) control.set_cap(true, cap_zones);
      else if (!cap1188.verified()) control.set_cap(false, 0);
      if (cap1188.consume_mux_fault()) {
        control.set_cap(false, 0);
        tof.note_shared_mux_fault(cliff_guard);
      }
    } else {
      cap1188.invalidate_bus();
      control.set_cap(false, 0);
    }
  }
#if DESK_ROBOT_ENABLE_PAW_RAW
  else {
    if (control.paw_raw_consent()) {
      if (paw_pulse.is_shutdown()) paw_pulse.set_acquisition_enabled(true);
      if (tof.clients_accessible()) {
        paw_pulse.poll(millis());
        if (paw_pulse.consume_mux_fault()) {
          paw_pulse.invalidate_bus();
          tof.note_shared_mux_fault(cliff_guard);
        }
      }
      if (!tof.clients_accessible()) paw_pulse.invalidate_bus();
      control.set_paw_pulse(paw_pulse.sample());
    } else {
      if (tof.clients_accessible() && !paw_pulse.is_shutdown()) {
        paw_pulse.set_acquisition_enabled(false);
        if (paw_pulse.consume_mux_fault()) tof.note_shared_mux_fault(cliff_guard);
      }
      paw_pulse.invalidate_bus();
      control.set_paw_pulse(desk_robot::OpticalRaw{});
    }
  }
#endif
  // Keep the existing CAP1188 cadence even without an optical client.
  cap_next = !cap_next;
  service_safety_checkpoint();
#if DESK_ROBOT_ENABLE_HAPTIC
  // React only to a genuine fresh CAP1188 rising touch zone, not a boot
  // baseline, microphone/LLM request, or arbitrary remote motor command.
  // Quiet-mode policy (lab builds only; DESK_ROBOT_ENABLE_HAPTIC=0 in prod):
  // Mac quiet hours silence autonomous/network speech and motion, while
  // deliberate physical CAP1188 touch haptics stay locally responsive whenever
  // BodyControl::haptic_feedback_allowed() passes. WROOM safety checks and the
  // external hardware HC123 one-shot cutoff remain strictly independent.
  static std::uint32_t last_haptic_cap_events = 0;
  const std::uint32_t cap_events = control.state().cap_events;
  if (cap_events != last_haptic_cap_events) {
    last_haptic_cap_events = cap_events;
    if (control.state().cap_valid && control.state().cap_mask != 0U &&
        control.haptic_feedback_allowed())
      accessories.request_haptic(millis());
  }
#endif
  // Never advance a CPU heartbeat using pre-I2C contact observations.
  sample_raw_bumper();
  sample_raw_touch(millis());
#endif
  control.tick(millis());
#if defined(DESK_ROBOT_ENABLE_DC_WATCHDOG) && DESK_ROBOT_ENABLE_DC_WATCHDOG
  enforce_motor_heartbeat(true);
#endif
  apply_outputs();
  delay(1);
}
