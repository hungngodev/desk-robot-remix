#pragma once
#include <cstdint>

namespace desk_robot {
// Raw reads may occur outside the periodic gesture poll. Any observed
// chronological transition invalidates the old candidate, but only gesture
// polls can publish a stable edge. Reads must be less than half a uint32_t
// clock cycle apart; stale/ambiguous timestamps are not gesture evidence.
class TouchDebounce {
 public:
  void observe(bool active, std::uint32_t now_ms) noexcept {
    accept_observation(active, now_ms);
  }

  bool poll(bool active, std::uint32_t now_ms) noexcept {
    if (!accept_observation(active, now_ms)) return false;
    if (now_ms - last_ms_ < 25U) return false;
    last_ms_ = now_ms;
    if (samples_ < 3U) ++samples_;
    if (samples_ < 3U) return false;
    // A high input at boot is raw STOP evidence, not a witnessed press.
    // Require a debounced inactive baseline; never time out into a gesture.
    if (!released_) {
      if (!candidate_) released_ = true;
      return false;
    }
    if (candidate_ == stable_) return false;
    stable_ = candidate_;
    return true;
  }

  bool stable() const noexcept { return stable_; }
  bool baseline_ready() const noexcept { return released_; }

 private:
  bool accept_observation(bool active, std::uint32_t now_ms) noexcept {
    // Fence against every raw read, not just the last counted sample.
    // Equal timestamps are valid: raw STOP sampling precedes gesture polling.
    if (observed_ && now_ms - last_observed_ms_ >= 0x80000000U) return false;
    last_observed_ms_ = now_ms;
    if (observed_ && active == candidate_) return true;
    observed_ = true;
    candidate_ = active;
    samples_ = 1;
    last_ms_ = now_ms;
    return true;
  }

  bool observed_ = false;
  bool released_ = false;
  bool stable_ = false;
  bool candidate_ = false;
  std::uint8_t samples_ = 0;
  std::uint32_t last_ms_ = 0;
  std::uint32_t last_observed_ms_ = 0;
};
} // namespace desk_robot
