#pragma once
#include <cstdint>
#include <functional>
#include <limits>
#include <mutex>
#include <utility>
#ifdef ESP_PLATFORM
#include <esp_timer.h>
#else
#include <chrono>
#endif

namespace desk_robot {
// Device-owned, short-lived capture authority. BOOT microphone mute is separate.
// A new grant changes generation; a renewal cannot revive an expired grant.
// Clock reads happen strictly while holding mutex_ so expiry/renewal never race.
class CameraPermission {
public:
    using Clock = std::function<std::int64_t()>;
    static constexpr std::int64_t kLeaseUs = 3000000;
    enum class Action { Grant, Renew, Revoke };
    struct Ticket { std::uint32_t generation; bool enabled; };

    explicit CameraPermission(Clock clock = DefaultClock)
        : clock_(std::move(clock)) {}

    Ticket Read() const {
        std::lock_guard<std::mutex> lock(mutex_);
        return {generation_, LiveLocked(SampleLocked())};
    }
    bool Allowed(std::uint32_t generation) const {
        std::lock_guard<std::mutex> lock(mutex_);
        return generation == generation_ && LiveLocked(SampleLocked());
    }
    bool Update(std::uint32_t expected, Action action) {
        std::lock_guard<std::mutex> lock(mutex_);
        const std::int64_t now = SampleLocked();
        if (expected != generation_) return false;
        if (action == Action::Renew) {
            if (!LiveLocked(now)) return false;
        } else {
            if (generation_ == std::numeric_limits<std::uint32_t>::max()) {
                enabled_ = false;
                deadline_us_ = 0;
                return false; // Never wrap an old grant into validity.
            }
            ++generation_;
            enabled_ = action == Action::Grant;
        }
        if (now < 0 || now > std::numeric_limits<std::int64_t>::max() - kLeaseUs) {
            enabled_ = false;
            deadline_us_ = 0;
            return false;
        }
        deadline_us_ = enabled_ ? now + kLeaseUs : 0;
        return true;
    }

private:
    static std::int64_t DefaultClock() {
#ifdef ESP_PLATFORM
        return esp_timer_get_time();
#else
        return std::chrono::duration_cast<std::chrono::microseconds>(
                   std::chrono::steady_clock::now().time_since_epoch())
            .count();
#endif
    }
    std::int64_t SampleLocked() const { return clock_ ? clock_() : -1; }
    bool LiveLocked(std::int64_t now) const {
        if (!enabled_ || now < 0 || now >= deadline_us_) {
            enabled_ = false;
            deadline_us_ = 0;
            return false;
        }
        return true;
    }
    Clock clock_;
    mutable std::mutex mutex_;
    std::uint32_t generation_ = 0;
    mutable bool enabled_ = false;
    mutable std::int64_t deadline_us_ = 0;
};
} // namespace desk_robot
