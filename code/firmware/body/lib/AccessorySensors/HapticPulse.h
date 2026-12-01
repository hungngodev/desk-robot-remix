#pragma once
#include <cstdint>

// Pure bounded pulse request scheduler for the MCP23017 GPB2 edge output.
// Caller must use an independently current-limited, hardware timed driver.
// The MCP23017 latch alone is NOT a fail-safe motor timer if I2C wedges.
namespace desk_robot {
class HapticPulse {
 public:
  static constexpr std::uint32_t kOneShotMotionWindowMs = 250U;
  static constexpr std::uint32_t kTurnOffRecoveryMs = 50U;
  enum class Action : std::uint8_t { None, TurnOn, TurnOff };
  void configure(bool verified_low) {
    ready_ = verified_low;
    queued_ = active_ = false;
    // No automatic replay of events across reconnect or initialization.
    ever_started_ = turn_off_pending_ = ever_stopped_ = false;
    motion_recovered_ = true;
  }
  bool request(std::uint32_t now_ms) {
    if (!ready_ || queued_ || active_ ||
        (ever_started_ && now_ms - last_started_ms_ < 1500U)) return false;
    queued_ = true;
    requested_ms_ = now_ms;
    return true;
  }
  Action next(std::uint32_t now_ms, bool verified_undocked) {
    if (!ready_) return Action::None;
    // A completed edge pulse always needs the next available GPIOB slot to
    // deassert, including when a charging/seat sensor becomes active.
    if (active_) return Action::TurnOff;
    if (!queued_) return Action::None;
    if (!verified_undocked || now_ms - requested_ms_ > 250U) {
      queued_ = false;
      return Action::None;
    }
    return Action::TurnOn;
  }
  void completed(Action action, bool acknowledged_low_or_high,
                 std::uint32_t now_ms) {
    // Only a recognized GPIO write can discharge an outstanding LOW.
    if (action != Action::TurnOn && action != Action::TurnOff) return;
    if (!acknowledged_low_or_high) {
      if (action == Action::TurnOn) {
        // HIGH may have reached GPIOB before readback failed. Start the
        // conservative tail at completion, which is no earlier than the edge.
        ever_started_ = turn_off_pending_ = true;
        motion_recovered_ = false;
        last_started_ms_ = now_ms;
      }
      // Output state is unknown on a failed Wire transaction. A hardware
      // monostable must limit the external coin motor independently.
      ready_ = queued_ = active_ = false;
      return;
    }
    if (action == Action::TurnOn) {
      active_ = ever_started_ = turn_off_pending_ = true;
      queued_ = motion_recovered_ = false;
      last_started_ms_ = now_ms;
    } else {
      // A late LOW acknowledgment still clears the edge, but a stalled
      // service loop must not silently restore pulse authority. This is
      // a software service deadline, NOT the physical one-shot width.
      if (active_ && now_ms - last_started_ms_ > 250U) ready_ = false;
      active_ = false;
      turn_off_pending_ = false;
      ever_stopped_ = true;
      last_stopped_ms_ = now_ms;
    }
  }
  // Suppression discards queued edges but preserves an owed LOW write.
  void cancel_pending() { queued_ = false; }
  void fault() { ready_ = queued_ = active_ = false; }
  bool ready() const { return ready_; }
  bool active() const { return active_; }
  // Conservative motion lockout covering active trigger, owed LOW retry, and
  // external HC123 monostable tail + post-TurnOff recovery window.
  bool motion_inhibited(std::uint32_t now_ms, bool needs_low = false) const {
    if (active_ || needs_low || turn_off_pending_) return true;
    if (motion_recovered_ || !ever_started_) return false;
    const bool past_oneshot =
        now_ms - last_started_ms_ >= kOneShotMotionWindowMs;
    const bool past_recovery =
        ever_stopped_ && (now_ms - last_stopped_ms_ >= kTurnOffRecoveryMs);
    return !(past_oneshot && past_recovery);
  }
  void settle_motion_window(std::uint32_t now_ms, bool needs_low = false) {
    if (!motion_recovered_ && !motion_inhibited(now_ms, needs_low))
      motion_recovered_ = true;
  }
 private:
  bool ready_ = false, queued_ = false, active_ = false;
  bool ever_started_ = false, turn_off_pending_ = false, ever_stopped_ = false;
  bool motion_recovered_ = true;
  std::uint32_t requested_ms_ = 0, last_started_ms_ = 0, last_stopped_ms_ = 0;
};
}  // namespace desk_robot
