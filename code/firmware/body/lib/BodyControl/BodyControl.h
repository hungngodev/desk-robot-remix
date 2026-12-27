#pragma once

#include <cstddef>
#include <cstdint>

#include "CliffGuard.h"
#include "ServoStepClock.h"
#include "BerryImu.h"
#include "OpticalRaw.h"
#include "AccessoryReadings.h"
#include "WheelAngleCapture.h"
#include "WheelPairCapture.h"
#include "ImuYawCapture.h"
#include "WheelPoseIntegrator.h"
#include "NecBurst.h"
#include "UartFrameIntegrity.h"
#include "DirectionalClearance.h"

namespace desk_robot {

// Protocol and direction/PWM conventions adapted from VerdureBuddyRover (MIT).
// See ../../THIRD_PARTY_NOTICES.md. This controller adds a control lease and
// deliberately omits upstream commands that could bypass speed/time limits.
constexpr std::size_t kMaxLineLength = 95;
constexpr std::size_t kReplyCapacity = 1904;  // Includes setup fields; below Sense's 1920-byte line limit.
constexpr std::uint32_t kWatchdogMs = 500;
constexpr std::uint32_t kMaxDriveMs = 250;
constexpr int kSpeedLimitPercent = 40;
constexpr int kServoMinDegrees = 60;
constexpr int kServoMaxDegrees = 120;

// Raw 9.7 fixed-point VL53L0X Mcps words, read-only. This does not
// extend cliff safety permission or imply optical calibration.
struct RangeOpticalRaw {
  bool present = false;
  bool valid = false;
  std::uint16_t ambient_97 = 0;
  std::uint16_t signal_97 = 0;
  std::uint32_t at_ms = 0;
};

// Calibrated from the installed, upright MPU6050 rather than assumed axes.
struct ImuAttitudeLimits {
  std::int16_t upright_accel[3]{};
  std::uint16_t min_projection_permille = 0;
  std::uint16_t min_accel_norm_raw = 0;
  std::uint16_t max_accel_norm_raw = 0;
};

bool valid_imu_attitude_limits(const ImuAttitudeLimits& limits);

// The mounted jaw's force polarity and mechanical travel come only from
// measured physical calibration. No arbitrary remote threshold is trusted.
// Measured mechanical safe travel of the installed MG90S lifting link.
// The commanded 90-degree startup duty must lie inside this envelope.
struct LiftTravelLimits {
  int min_deg = 0;
  int max_deg = 0;
};

struct JawForceLimits {
  int open_deg = 0;
  int closed_deg = 0;
  int baseline_adc = 0;
  int force_sign = 0;
  int max_delta_adc = 0;
};

bool valid_lift_travel_limits(const LiftTravelLimits& limits);
bool valid_jaw_force_limits(const JawForceLimits& limits);

// External ground-contact / traction attestation from an independent qualifying
// detector. Never synthesized from commanded drive steps or wheel-gyro yaw
// agreement, and never accepted from UART or AI commands.
struct GroundTractionAttestation {
  std::uint32_t boot_epoch = 0;
  std::uint32_t origin = 0;
  std::uint32_t attested_at_ms = 0;
  std::uint32_t valid_for_ms = 0;
  bool ground_contact_qualified = false;
};

struct State {
  bool armed = false;
  bool servos_attached = false;
  bool lift_attached = false;
  bool grip_attached = false;
  bool touch_active = false;       // gesture-debounced input
  bool touch_raw_active = false;   // immediate electrical interlock
  bool touch_baseline_pending = false; // startup release not yet confirmed
  bool touch_blocked() const noexcept {
    return touch_active || touch_raw_active || touch_baseline_pending;
  }
  std::uint32_t touch_count = 0;  // debounced rising edges
  std::uint32_t touch_taps = 0;
  std::uint32_t touch_double_taps = 0;
  std::uint32_t touch_holds = 0;
  bool cap_valid = false; // read-only CAP1188 zones, never a motor permit
  std::uint8_t cap_mask = 0;
  std::uint32_t cap_events = 0;
  std::uint16_t accessory_discovery_mask = 0; // runtime boot probe bitmask (read-only)
  RangeOpticalRaw optical[8]{};
  std::uint16_t side_mm[3]{};
  std::uint32_t side_at_ms[3]{};
  bool side_present[3]{};
  bool side_valid[3]{};
  OpticalRaw paw_pulse{};
  AccessoryReadings accessories{};
  IrPairEvidence terminal_ir{}; // direct two RMT sources, never motion permission
  std::uint8_t extra_mask = 0; // bumper bit0, reed bit1, PIR bit2
  bool bumper_raw = false;
  bool bumper_active = false;
  bool reed_active = false;
  bool pir_active = false;
  std::uint32_t bumper_events = 0;
  std::uint32_t reed_events = 0;
  std::uint32_t pir_events = 0;
  std::uint8_t imu_family = 0;   // 0 unverified, 1..3 BerryIMU, 4 MPU6050
  std::uint8_t imu_gyro_id = 0;
  std::uint8_t imu_aux_id = 0;
  int left = 0;
  int right = 0;
  int lift = 90;       // commanded angle, NOT a position measurement
  int grip = 90;
  int lift_target = 90;
  int grip_target = 90;
};

enum class BodyProfile { DcPwm, StepperGuarded, DcGuarded };

// Rewrite only accepted actuator/recovery replies vetoed during output application.
enum class MotionAckVeto { BumperActive, MotorWatchdogLatched, TouchActive, SafetyInterlock };
void veto_motion_ack(char* reply, std::size_t capacity, MotionAckVeto fault);

class BodyControl {
 public:
  explicit BodyControl(BodyProfile profile = BodyProfile::DcPwm,
                       CliffGuard* guard = nullptr) : profile_(profile), guard_(guard) {}
  const State& state() const { return state_; }
  // Optional haptic edges are disallowed for an armed drive or a latched
  // safety fault. This is not motor permission or electrical qualification.
  bool haptic_feedback_allowed() const {
    return !state_.armed && state_.left == 0 && state_.right == 0 &&
           !state_.touch_blocked() && !state_.bumper_raw &&
           !state_.bumper_active && guard_ != nullptr &&
           guard_->fault() == CliffFault::None && !dock_power_lockout_ &&
           !dock_monitor_fault_latched_ && !dc_fault_latched_ &&
           !bumper_fault_latched_ && !battery_fault_latched_ &&
           !fuel_monitor_fault_latched_ && !motor_watchdog_latched_ &&
           !command_timeout_latched_ && !imu_low_g_latched_ &&
           !imu_attitude_latched_ && !imu_sensor_fault_latched_ &&
           !haptic_pulse_busy_ && !haptic_quiet_inhibited_;
  }
  bool haptic_pulse_busy() const { return haptic_pulse_busy_; }
  void set_haptic_pulse_busy(bool busy) {
    haptic_pulse_busy_ = busy;
    if (state_.armed && haptic_pulse_busy_) {
      stop_motion();
      state_.armed = false;
    }
  }
  void set_haptic_quiet_inhibited(bool inhibited) {
    haptic_quiet_inhibited_ = inhibited;
  }
  bool haptic_quiet_inhibited() const { return haptic_quiet_inhibited_; }
  void set_paw_raw_consent(bool granted) {
    paw_raw_consent_ = granted;
    if (!granted) state_.paw_pulse = OpticalRaw{};
  }
  bool paw_raw_consent() const { return paw_raw_consent_; }
  void tick(std::uint32_t now_ms);
  void tick_without_servo_advance(std::uint32_t now_ms);
  // Called after output application, before publishing an accepted reply.
  void veto_unapplied_motion_ack(char* reply, std::size_t capacity) const;
  // Recheck live jaw feedback right before transitioning GPIO19 from unpowered to PWM.
  bool verify_jaw_attach(std::uint32_t now_ms);
  // Only the local USB receiver grants recovery authority. Network/head jobs
  // may arm an already-clear guard, but cannot clear a latched safety fault.
  void execute(const char* line, std::size_t length, std::uint32_t now_ms,
               char* reply, std::size_t capacity, bool local_safety_rearm = false,
               std::uint64_t sample_us = 0);
  // Hardware adapter may force disarm on a fault without renewing the lease.
  void force_disarm();
  // A missed CPU heartbeat latches wheels off without dropping jaw PWM.
  // Only an authorized local USB recovery may clear this body fault.
  void motor_watchdog_trip();
  // Hardware GPIO input only; never grants or clears a motion permit.
  void set_touch(bool active, std::uint32_t now_ms = 0);
  // Un-debounced local reflex: even one sensed high stops wheels and ramp,
  // without fabricating a recognized gesture or releasing servo holding PWM.
  void touch_trip();
  // GPIO adapter supplies explicit baseline readiness (no implicit legacy default).
  void sample_touch_input(bool active, std::uint32_t now_ms, bool baseline_ready);
  // Optional multi-zone petting. No movement authority and no fabricated reads.
  void set_cap(bool valid, std::uint8_t zones);
  void set_accessory_discovery_mask(std::uint16_t mask) {
    state_.accessory_discovery_mask = mask;
  }
  // Raw optical paw telemetry; never infer BPM or heartbeat from one FIFO read.
  void set_paw_pulse(const OpticalRaw& sample) {
    if (!paw_raw_consent_) {
      state_.paw_pulse = OpticalRaw{};
      return;
    }
    state_.paw_pulse = sample;
  }
  // Fresh physical dock switch + charger PGOOD is an independent local
  // DISARM interlock. It never enables charging, nor grants movement.
  void set_accessories(const AccessoryReadings& readings, std::uint32_t now_ms);
  void set_terminal_ir(const IrPairEvidence& evidence, std::uint32_t assessed_at_ms) {
    state_.terminal_ir = evidence; // entirely read-only; no arm or charge
    terminal_ir_assessed_at_ms_ = assessed_at_ms;
  }
  // Full-feature build requires the dock input even if it failed at boot.
  // Cannot be activated or relaxed by UART, AI, or a peer message.
  void require_dock_monitor(bool required) { dock_monitor_required_ = required; }
  // Only the full guarded DRV8833 DC build enables this input at startup.
  // A missing, stale or LOW nFAULT sample latches wheel shutdown, requiring
  // fresh HIGH hardware evidence and local USB rearm, never an AI command.
  void require_dc_driver_fault_monitor(bool required) {
    dc_fault_required_ = required;
    // Even if an early arm request arrives before the first GPIOB poll,
    // startup is a latched unqualified condition. Fresh HIGH nFAULT and a
    // deliberate LOCAL USB rearm are required to enter motion for the first
    // time. Never treat a late healthy read as automatic recovery.
    if (required) dc_fault_latched_ = true;
  }
  // Raw data from the SAME verified VL53L0X conversion as cliff ranges.
  // A stale/broken shared mux immediately revokes valid flags but preserves
  // last raw words for the read-only optical diagnostic endpoint.
  void sample_range_optics(std::uint8_t channel, std::uint16_t ambient_97,
                           std::uint16_t signal_97, bool valid,
                           std::uint32_t now_ms);
  void invalidate_range_optics();
  // Revoke one lane without fabricating a conversion or refreshing its age.
  void invalidate_range_lane(std::uint8_t channel);

  // Left/right/rear read-only ToF samples never grant motor permission.
  void sample_side_range(std::uint8_t index, std::uint16_t mm,
                         bool valid, std::uint32_t now_ms);
  // Shared I2C mux/bus fault invalidates all cached side/rear validity.
  // Preserve raw values and presence for diagnosis; no motion permission.
  void invalidate_side_ranges();
  // Optional active 3.3V digital inputs; no software can authorize motion.
  // Raw normally closed bumper line is sampled every WROOM loop, before
  // the slower debounce/event classifier. Open circuit stops tracks.
  void sample_bumper_input(bool active);
  // MCP GPIOB supplies already-debounced reed/PIR levels from three distinct
  // verified conversions. Raw test/compatibility inputs still need the local
  // three-call classifier; the direct bumper always keeps its own interlock.
  void sample_optional_inputs(std::uint8_t enabled_mask, bool bumper,
                              bool reed, bool pir,
                              bool qualified_optional = false);
  // Boot-time read-only identity; does not confer tilt safety or arm privilege.
  void set_imu_identity(std::uint8_t family, std::uint8_t gyro, std::uint8_t aux);
  // Raw, read-only diagnostics. No tilt or motor permission follows from it.
  void set_imu(const BerryReading& reading);
  // Calibrated local MPU yaw is diagnostic until a trusted paired wheel
  // displacement, pose origin and external physical qualification exist.
  bool configure_imu_yaw_capture(const ImuYawCapture::Calibration& calibration);
  const ImuYawCapture& imu_yaw_capture() const { return imu_yaw_; }
  // Accept only explicitly measured installed-shaft AS5600 speed bounds.
  // Never called by UART; never grants movement or turns angle into wheel mm.
  // Until physical qualification, production calls neither this nor odometry.
  bool configure_wheel_angle_capture(std::uint32_t left_max_counts_per_s,
                                     std::uint32_t right_max_counts_per_s,
                                     std::uint32_t max_gap_ms,
                                     std::uint32_t max_age_ms);
  const WheelAngleCapture& wheel_angle_capture(bool right) const {
    return wheel_angles_[right ? 1 : 0];
  }
  bool advance_wheel_acquisition_epoch(std::uint32_t new_epoch);
  // Boot-only measured skew; no UART command can qualify pairing. Wheel
  // travel and pose remain unavailable pending gear, yaw and geometry trials.
  bool configure_wheel_pair_skew(std::uint32_t measured_max_skew_ms);
  const WheelPairCapture::Receipt& wheel_pair_receipt() const {
    return wheel_pairs_.receipt();
  }
  // No firmware profile invokes these automatically: installed geometry,
  // gyro alignment and external motor cutoff require measured commissioning.
  // No UART or model command can configure or reanchor physical odometry.
  bool configure_wheel_pose(const WheelPoseIntegrator::Calibration& calibration);
  bool start_local_pose_origin(std::uint32_t now_ms);
  static constexpr std::uint32_t kMaxGroundTractionWindowMs = 1000;
  static constexpr std::uint32_t kMaxTractionCoverageHistoryMs = 60000;
  bool attest_ground_traction(const GroundTractionAttestation& attestation,
                              std::uint32_t now_ms);
  void revoke_ground_traction() {
    ground_traction_active_ = false;
    traction_coverage_active_ = false;
    traction_boot_epoch_ = 0;
    traction_origin_ = 0;
    traction_valid_for_ms_ = 0;
    traction_coverage_start_ms_ = 0;
    traction_coverage_span_ms_ = 0;
  }
  bool ground_traction_fresh(std::uint32_t now_ms) const;
  const WheelPoseIntegrator::State& wheel_pose_state() const {
    return wheel_pose_.state();
  }
  // Per-boot provenance for read-only IMU observations; never grants motion.
  void set_boot_epoch(std::uint32_t epoch) {
    if (epoch != boot_epoch_) {
      boot_epoch_ = epoch;
      wheel_acq_epoch_ = 1U;
      pose_seq_ = 0;
      pose_last_sample_us_ = 0;
      wheel_angles_[0].reset_for_boot();
      wheel_angles_[1].reset_for_boot();
      wheel_pairs_.reset_for_boot();
      imu_yaw_.reset_for_boot();
      wheel_pose_.reset_for_boot();
      wheel_pose_configured_ = false;
      imu_yaw_configured_ = false;
      wheel_pair_configured_ = false;
      wheel_capture_configured_ = false;
      haptic_pulse_busy_ = false;
      revoke_ground_traction();
      ground_traction_seen_ = false;
      traction_attested_at_ms_ = 0;
    }
  }
  // Physical WROOM assembly requires a fresh identified 6-axis sample, even
  // though actual tilt thresholds are NOT yet calibrated. DC test profile
  // and host policy tests opt in explicitly rather than changing their ABI.
  void require_imu_for_motion(bool required) { imu_motion_required_ = required; }
  // Full WROOM builds fail closed until an installed-board measurement exists.
  void require_imu_attitude_guard(bool required) { imu_attitude_required_ = required; }
  bool configure_imu_attitude_limits(const ImuAttitudeLimits& limits);
  bool imu_attitude_configured() const { return imu_attitude_configured_; }
  const ImuAttitudeLimits& imu_attitude_limits() const { return imu_attitude_limits_; }
  void invalidate_imu_attitude_calibration();
  // Both MG90S PWM channels are attached by ARM. The full robot therefore
  // requires the installed lift geometry to contain the 90-degree startup
  // command; this is measured at assembly, never guessed from servo specs.
  void require_lift_travel_limits(bool required) { lift_limits_required_ = required; }
  bool configure_lift_travel_limits(const LiftTravelLimits& limits);
  bool lift_limits_configured() const { return lift_limits_configured_; }
  const LiftTravelLimits& lift_limits() const { return lift_limits_; }
  void invalidate_lift_travel_limits();
  // Physical full build must never advance an MG90S jaw toward a command
  // target without a recent, unclipped, independently acquired ADS1115
  // channel 1 value. The historical disconnected DC fixture opts out.
  void require_grip_feedback(bool required) { grip_feedback_required_ = required; }
  // Boot-only physical calibration, not a remote command. If omitted the
  // full-profile gripper cannot move; opening relief remains possible after
  // a calibrated high-force reading while ADC evidence is still fresh.
  bool configure_jaw_force_limits(const JawForceLimits& limits);
  bool jaw_force_limits_configured() const { return jaw_limits_configured_; }
  const JawForceLimits& jaw_force_limits() const { return jaw_limits_; }
  void invalidate_jaw_force_limits();
  bool configure_directional_clearance(const DirectionalClearanceLimits& limits);
  bool directional_clearance_configured() const {
    return dir_clearance_configured_;
  }
  const DirectionalClearanceLimits& directional_clearance_limits() const {
    return dir_limits_;
  }
  void invalidate_directional_clearance();
  // Boot-only, irreversible while running: the stock stepper board lacks
  // a qualified independent rail cutoff, so sensors alone cannot enable it.
  void inhibit_unqualified_motor_cutoff();
  // Only the full battery-powered build opts into this mandatory safety input.
  void require_fuel_monitor(bool required) { fuel_monitor_required_ = required; }
  bool fuel_monitor_fresh(std::uint32_t now_ms) const {
    const auto& f = state_.accessories.gauge;
    // Age alone cannot promote a previously unaccepted cached acquisition.
    return !fuel_provenance_bad_ && f.fuel_present && f.fuel_valid &&
           fuel_sample_seen_ && f.fuel_sample_seq == fuel_last_seq_ &&
           f.fuel_at_ms == fuel_last_at_ms_ && f.cell_mv == fuel_last_cell_mv_ &&
           f.soc_centi == fuel_last_soc_centi_ &&
           f.fuel_sample_seq != 0U && now_ms - f.fuel_at_ms < 500U;
  }
  bool grip_feedback_fresh(std::uint32_t now_ms) const {
    const auto& f = state_.accessories.force;
    // Composite validity cannot substitute for an acquired jaw channel.
    const bool jaw_valid = (f.valid_mask & 2U) != 0U;
    return !jaw_provenance_bad_ && f.present && jaw_valid &&
           jaw_sample_seen_ && f.jaw_sample_seq == jaw_last_seq_ &&
           f.jaw_at_ms == jaw_last_at_ms_ && f.adc[1] == jaw_last_adc_ &&
           f.jaw_sample_seq != 0U && now_ms - f.jaw_at_ms < 500U &&
           f.adc[1] != -32768 && f.adc[1] != 32767;
  }
  bool imu_fresh(std::uint32_t now_ms) const {
    // A fresh sample alone cannot authenticate the board. A previously
    // probed WROOM sensor family must agree with the live driver reading.
    // Unknown, absent or swapped identity fails closed for motor readiness.
    // A successful 14-byte I2C transaction can still return an all-zero
    // MPU6050 acceleration frame. That is not evidence of a healthy upright
    // robot: it may be a stuck sensor or a genuine low-g event. Either way
    // fail closed, without guessing a calibrated tilt or pickup threshold.
    const bool mpu_accel_plausible =
        imu_.model != BerryModel::Mpu6050 ||
        imu_.accel[0] != 0 || imu_.accel[1] != 0 || imu_.accel[2] != 0;
    // The MPU silicon already reports its native low-g interrupt. A
    // flagged event is a local wheel veto, never proof of a measured fall.
    // Do not require a Mac callback to notice it, or assume the unqualified
    // 300mg/40ms silicon settings are calibrated pickup thresholds.
    // A failed INT_STATUS read cannot prove that the MPU native free-fall
    // monitor was clear. Keep the wheels disabled until that status is
    // acquired successfully, not merely until the 14-byte axis read succeeds.
    const bool low_g_clear = imu_.model != BerryModel::Mpu6050 ||
        (imu_.low_g_status_valid && !imu_.low_g_irq);
    return state_.imu_family >= 1 && state_.imu_family <= 4 &&
           imu_.model == static_cast<BerryModel>(state_.imu_family) &&
           BerryImu::identify(state_.imu_gyro_id, state_.imu_aux_id) == imu_.model &&
           imu_.valid && !imu_provenance_bad_ && !imu_expired_ &&
           mpu_accel_plausible && low_g_clear &&
           now_ms - imu_.at_ms <= 200U;
  }
  std::uint32_t watchdog_remaining(std::uint32_t now_ms) const;
  std::uint32_t drive_remaining(std::uint32_t now_ms) const;

 private:
  // The full sensor interlock is independent of the selected motor backend.
  // DcPwm is preserved ONLY for the isolated historical DC bench fixture.
  bool guarded_motion_profile() const { return profile_ != BodyProfile::DcPwm; }
  BodyProfile profile_;
  CliffGuard* guard_;
  State state_{};
  std::uint32_t terminal_ir_assessed_at_ms_ = 0;
  BerryReading imu_{};
  std::uint32_t boot_epoch_ = 0;
  std::uint32_t wheel_acq_epoch_ = 1U;
  // Read-only unavailable pose replies carry a source clock, not odometry.
  // Never synthesize wheel travel from motor commands or emitted steps.
  std::uint32_t pose_seq_ = 0;
  std::uint64_t pose_last_sample_us_ = 0;
  // Two independent raw magnet shaft angle histories: left=1, right=2.
  // Default unconfigured so no unmeasured encoder rate is trusted.
  WheelAngleCapture wheel_angles_[2]{};
  WheelPairCapture wheel_pairs_{};
  ImuYawCapture imu_yaw_{};
  WheelPoseIntegrator wheel_pose_{};
  bool wheel_pose_configured_ = false;
  void invalidate_pose_continuity();
  bool ground_traction_active_ = false;
  bool ground_traction_seen_ = false;
  bool traction_coverage_active_ = false;
  std::uint32_t traction_boot_epoch_ = 0;
  std::uint32_t traction_origin_ = 0;
  std::uint32_t traction_attested_at_ms_ = 0;
  std::uint32_t traction_valid_for_ms_ = 0;
  std::uint32_t traction_coverage_start_ms_ = 0;
  std::uint32_t traction_coverage_span_ms_ = 0;
  bool traction_safety_clear() const;
  void refresh_ground_traction(std::uint32_t now_ms);
  bool ground_traction_covers_interval(std::uint32_t start_ms,
                                       std::uint32_t end_ms) const;
  bool ground_traction_covers_wheel_step(
      std::uint32_t now_ms, const WheelPairCapture::Receipt& wheel) const;
  bool imu_yaw_configured_ = false;
  bool wheel_capture_configured_ = false;
  bool wheel_pair_configured_ = false;
  bool imu_motion_required_ = false;
  bool imu_attitude_required_ = false;
  bool imu_attitude_configured_ = false;
  bool imu_attitude_latched_ = false;
  ImuAttitudeLimits imu_attitude_limits_{};
  std::uint8_t imu_attitude_bad_streak_ = 0;
  std::uint8_t imu_attitude_good_streak_ = 0;
  bool attitude_sample_unsafe(const BerryReading& reading) const;
  bool attitude_recovery_ready(std::uint32_t now_ms) const;
  bool lift_limits_required_ = false;
  bool lift_limits_configured_ = false;
  LiftTravelLimits lift_limits_{};
  bool grip_feedback_required_ = false;
  bool jaw_limits_configured_ = false;
  JawForceLimits jaw_limits_{};
  bool jaw_target_within_limits(int target) const;
  bool jaw_target_closes(int target) const;
  bool jaw_force_allows_closing() const;
  bool jaw_attach_permitted(std::uint32_t now_ms) const;
  // Maximum four commanded degrees of jaw travel per distinct ADS1115
  // channel-1 conversion. Belly conversions never renew this movement grant.
  std::uint32_t jaw_servo_sample_seq_ = 0;
  std::uint8_t jaw_sample_motion_budget_ = 0;
  // The ADS1115 producer advances channel-1 sequence AND acquisition
  // time only after a completed, channel-selected conversion. An altered
  // cached ADC word must never authorize a stronger squeeze.
  // Independent read-only belly squeeze acquisitions must resist replay.
  bool belly_sample_seen_ = false;
  bool belly_provenance_bad_ = false;
  std::uint32_t belly_last_seq_ = 0, belly_last_at_ms_ = 0;
  std::int16_t belly_last_adc_ = 0;
  bool jaw_sample_seen_ = false;
  bool jaw_provenance_bad_ = false;
  std::uint32_t jaw_last_seq_ = 0, jaw_last_at_ms_ = 0;
  std::int16_t jaw_last_adc_ = 0;
  bool fuel_monitor_required_ = false;
  // A changed or regressed MAX17048 frame cannot claim a fresh
  // acquisition merely by reusing an already accepted sample identity.
  bool fuel_sample_seen_ = false;
  bool fuel_provenance_bad_ = false;
  std::uint32_t fuel_last_seq_ = 0, fuel_last_at_ms_ = 0;
  unsigned fuel_last_cell_mv_ = 0, fuel_last_soc_centi_ = 0;
  bool motor_cutoff_unqualified_ = false;
  std::uint32_t last_control_ms_ = 0;
  std::uint32_t drive_started_ms_ = 0;
  std::uint32_t drive_duration_ms_ = 0;
  std::uint32_t last_servo_step_ms_ = 0;
  std::uint32_t touch_started_ms_ = 0;
  std::uint32_t touch_released_ms_ = 0;
  bool touch_pending_tap_ = false;
  bool touch_hold_emitted_ = false;
  bool cap_initialized_ = false;
  bool extras_initialized_ = false;
  bool dock_power_lockout_ = false;  // stays latched across missing I2C samples
  bool dock_sample_seen_ = false;
  std::uint32_t dock_last_seq_ = 0, dock_last_at_ms_ = 0;
  std::uint8_t dock_last_pins_ = 0;
  bool dock_provenance_fault_ = false;  // requires a new GPIOA acquisition
  bool dock_monitor_required_ = false; // full robot build, set at boot only
  bool dock_monitor_fault_latched_ = false; // loss during guarded ARM: USB only
  std::uint32_t dock_monitor_fault_seq_ = 0;
  std::uint32_t dock_monitor_fault_at_ms_ = 0;
  void latch_dock_monitor_fault();
  bool dc_fault_required_ = false;  // fail closed for DRV8833 full DC profile
  bool dc_fault_latched_ = false;   // only local USB may clear
  // A replayed or contradictory GPIOB sample cannot clear nFAULT shutdown.
  bool dc_fault_sample_seen_ = false;
  bool dc_fault_provenance_bad_ = false;
  std::uint32_t dc_fault_last_seq_ = 0, dc_fault_last_at_ms_ = 0;
  bool dc_fault_last_active_ = false;
  bool bumper_fault_latched_ = false; // collision requires local USB recovery
  bool battery_fault_latched_ = false; // guarded motion needs USB recovery
  bool fuel_monitor_fault_latched_ = false; // required physical gauge missing/stale
  bool haptic_pulse_busy_ = false;
  bool haptic_quiet_inhibited_ = false;
  bool paw_raw_consent_ = false;
  std::uint32_t fuel_monitor_fault_seq_ = 0, fuel_monitor_fault_at_ms_ = 0;
  std::uint32_t battery_fault_seq_ = 0, battery_fault_at_ms_ = 0;
  bool motor_watchdog_latched_ = false;  // physical CPU stall, USB only
  bool command_timeout_latched_ = false; // silent head link, USB only
  bool imu_low_g_latched_ = false;  // native MPU event needs local USB rearm
  bool imu_sensor_fault_latched_ = false; // lost live IMU during motion: USB only
  // BerryImu is polled at a slower sensor cadence than the motor loop.
  // Permit identical cached readings, never reordered or contradictory ones.
  bool imu_sample_seen_ = false;
  bool imu_provenance_bad_ = false;
  bool imu_expired_ = false;
  std::uint32_t imu_last_at_ms_ = 0;
  void tick_internal(std::uint32_t now_ms, bool advance_servos);
  bool dc_driver_fault_bad(std::uint32_t now_ms) const;
  bool dock_telemetry_bad(std::uint32_t now_ms) const;
  bool extra_candidates_[3]{};
  std::uint8_t extra_streaks_[3]{};
  void latch_expired_control_lease(std::uint32_t now_ms);
  void stop_motion();
  // Local USB only: stage all five measured safety limits atomically.
  // No network or AI path can set or persist them.
  ImuAttitudeLimits imu_calibration_stage_{};
  std::uint8_t imu_calibration_stage_mask_ = 0;
  LiftTravelLimits lift_calibration_stage_{};
  std::uint8_t lift_calibration_stage_mask_ = 0;
  JawForceLimits jaw_calibration_stage_{};
  std::uint8_t jaw_calibration_stage_mask_ = 0;
  bool dir_clearance_configured_ = false;
  DirectionalClearanceLimits dir_limits_{};
  DirectionalClearanceLimits dir_calibration_stage_{};
  bool dir_calibration_staged_ = false;
  DirectionalVerdict current_directional_verdict(
      int left, int right, std::uint32_t now_ms) const noexcept;
  void handle_directional_calibration(const char* command, char* const* tokens,
                                      char* reply, std::size_t capacity);
  void handle_joint_calibration(const char* command, char* const* tokens,
                                char* reply, std::size_t capacity);
  CliffConfig calibration_stage_{};
  std::uint8_t calibration_stage_mask_ = 0;
};

// Each transport has its own bounded receiver. It discards an entire malformed
// or overlong frame, including suffixes that happen to be valid commands.
class LineReceiver {
 public:
  explicit LineReceiver(bool local_safety_rearm = false,
                        bool require_frame_integrity = false)
      : local_safety_rearm_(local_safety_rearm),
        require_frame_integrity_(require_frame_integrity) {}
  // True only when a newline completes a response; reply has no newline.
  bool feed(char byte, std::uint32_t now_ms, BodyControl& control,
            char* reply, std::size_t capacity, std::uint64_t sample_us = 0);
  std::uint32_t last_tx_id() const { return last_tx_id_; }
  bool wrap_reply(char* reply, std::size_t capacity) const {
    if (!require_frame_integrity_ || last_tx_id_ == 0U) return false;
    return wrap_uart_integrity_reply(reply, capacity, last_tx_id_);
  }
  bool finalize_reply(char* reply, std::size_t capacity) const;

 private:
  const bool local_safety_rearm_;
  const bool require_frame_integrity_;
  std::uint32_t last_tx_id_ = 0;
  char line_[kMaxLineLength + 1]{};
  std::size_t length_ = 0;
  bool saw_cr_ = false;
  bool invalid_ = false;
  bool overlong_ = false;
  // An unfinished serial line cannot span independent operator actions.
  // Quarantine its suffix until LF if either the idle gap or total frame
  // lifetime reaches the body watchdog.
  bool frame_started_ = false;
  bool frame_timed_out_ = false;
  std::uint32_t last_byte_ms_ = 0;
  std::uint32_t frame_started_ms_ = 0;
  bool frame_age_expired_ = false;
  bool recovered_prefix_ = false;
};

}  // namespace desk_robot
