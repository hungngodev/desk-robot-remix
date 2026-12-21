#pragma once

#include <atomic>
#include <cstdint>
#include <optional>

namespace desk_robot {
enum class FacePanelMode { kAwake, kSoftDim, kDim, kOff };

// Bounded cosmetic wake reasons coalesced into a single latch without heap use.
// Wake events never grant microphone consent or override safety/privacy status.
enum class FaceWakeKind : uint8_t {
    kNone = 0,
    kVadOnset = 1u << 0,
    kLoudImpulse = 1u << 1,
    kTouchOrLift = 1u << 2,
};

// Producer/consumer latch for cosmetic wake events. Pending bits coalesce in
// O(1); stale or suppressed wakes are always drained so they cannot replay
// once a fault, privacy mute, or link outage clears.
class FaceWakeLatch {
public:
    static constexpr uint64_t kCoalesceMs = 250;
    static constexpr uint64_t kMaxAgeMs = 1500;

    void Post(FaceWakeKind kind, uint64_t now_ms) noexcept {
        const uint8_t bit = static_cast<uint8_t>(kind);
        if (bit == 0) return;
        const uint64_t seen = newest_ms_.load(std::memory_order_acquire);
        if (seen != 0 && now_ms < seen) return;
        newest_ms_.store(now_ms, std::memory_order_release);
        pending_.fetch_or(bit, std::memory_order_acq_rel);
    }

    uint8_t Consume(uint64_t now_ms, bool allowed) noexcept {
        const uint8_t mask = pending_.exchange(0, std::memory_order_acq_rel);
        const uint64_t at_ms = newest_ms_.load(std::memory_order_acquire);
        if (mask == 0 || !allowed) return 0;
        if (at_ms != 0 && (now_ms < at_ms || now_ms - at_ms > kMaxAgeMs)) return 0;
        if (emitted_ && now_ms >= last_emit_ms_ && now_ms - last_emit_ms_ < kCoalesceMs) {
            return 0;
        }
        emitted_ = true;
        last_emit_ms_ = now_ms;
        return mask;
    }

private:
    std::atomic<uint8_t> pending_{0};
    std::atomic<uint64_t> newest_ms_{0};
    uint64_t last_emit_ms_ = 0;
    bool emitted_ = false;
};

// Display-only policy. Never infer that HSM sleep means microphone consent
// or that continuous listening can safely be treated as ordinary idle.
class FaceIdlePower {
public:
    static constexpr uint64_t kDimAfterMs = 60000;
    static constexpr uint64_t kRetryMs = 1000;
    static constexpr uint64_t kFadeStepMs = 1000;

    // A subtitle or notice may disappear between power polls.
    void NoteActivity() { idle_since_.reset(); }

    // Cosmetic wake starts a fresh idle dwell at the wake time when allowed.
    // Callers with !can_rest still take precedence on the next Update().
    void NoteWake(uint64_t now) { idle_since_ = now; }

    template <typename Apply>
    void Update(uint64_t now, bool can_rest, bool sleeping, Apply apply) {
        if (!can_rest || (idle_since_ && now < *idle_since_)) NoteActivity();
        if (can_rest && !idle_since_) idle_since_ = now;
        auto mode = FacePanelMode::kAwake;
        if (idle_since_ && now - *idle_since_ >= kDimAfterMs) {
            // Advance only after a successfully displayed step has had time
            // to be seen. A stalled loop must not jump straight to darkness.
            mode = attempted_.value_or(FacePanelMode::kAwake);
            const bool settled = applied_ && now >= attempted_at_ &&
                now - attempted_at_ >= kFadeStepMs;
            if (mode == FacePanelMode::kAwake) mode = FacePanelMode::kSoftDim;
            else if (mode == FacePanelMode::kSoftDim && settled) mode = FacePanelMode::kDim;
            else if (mode == FacePanelMode::kDim && sleeping && settled) mode = FacePanelMode::kOff;
            else if (mode == FacePanelMode::kOff && !sleeping) mode = FacePanelMode::kDim;
        }
        if (applied_ && *applied_ == mode) return;
        if (attempted_ && *attempted_ == mode && now >= attempted_at_ &&
            now - attempted_at_ < kRetryMs) return;
        attempted_ = mode;
        attempted_at_ = now;
        // A failed multi-command write can leave the panel partially changed.
        // Invalidate even the previous successful mode and retry at a bounded rate.
        applied_.reset();
        if (apply(mode)) applied_ = mode;
    }

private:
    std::optional<uint64_t> idle_since_;
    std::optional<FacePanelMode> applied_;
    std::optional<FacePanelMode> attempted_;
    uint64_t attempted_at_ = 0;
};
}  // namespace desk_robot
