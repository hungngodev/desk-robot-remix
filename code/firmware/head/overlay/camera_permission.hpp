#pragma once
#include <cstdint>
#include <limits>
#include <mutex>

namespace desk_robot {
// Device-owned, short-lived capture authority. BOOT microphone mute is separate.
// A new grant changes generation; a renewal cannot revive an expired grant.
class CameraPermission {
public:
    static constexpr std::int64_t kLeaseUs = 3000000;
    enum class Action { Grant, Renew, Revoke };
    struct Ticket { std::uint32_t generation; bool enabled; };

    Ticket Read(std::int64_t now) const {
        std::lock_guard<std::mutex> lock(mutex_);
        return {generation_, Live(now)};
    }
    bool Allowed(std::uint32_t generation, std::int64_t now) const {
        std::lock_guard<std::mutex> lock(mutex_);
        return generation == generation_ && Live(now);
    }
    bool Update(std::uint32_t expected, Action action, std::int64_t now) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (expected != generation_) return false;
        if (action == Action::Renew) {
            if (!Live(now)) return false;
        } else {
            if (generation_ == std::numeric_limits<std::uint32_t>::max()) {
                enabled_ = false;
                return false; // Never wrap an old grant into validity.
            }
            ++generation_;
            enabled_ = action == Action::Grant;
        }
        if (now < 0 || now > std::numeric_limits<std::int64_t>::max() - kLeaseUs) {
            enabled_ = false;
            return false;
        }
        deadline_us_ = enabled_ ? now + kLeaseUs : 0;
        return true;
    }

private:
    bool Live(std::int64_t now) const {
        return enabled_ && now >= 0 && now < deadline_us_;
    }
    mutable std::mutex mutex_;
    std::uint32_t generation_ = 0;
    bool enabled_ = false;
    std::int64_t deadline_us_ = 0;
};
} // namespace desk_robot
