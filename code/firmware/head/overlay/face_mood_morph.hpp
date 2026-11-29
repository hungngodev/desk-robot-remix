#pragma once

#include <cstdint>
#include <cstring>

namespace desk_robot {
// A short cosmetic aperture bridge between the existing discrete OLED glyphs.
// Zero means no overlay: the stock Xiaozhi expression remains authoritative.
class FaceMoodMorph {
public:
    static constexpr uint32_t kDurationMs = 300;

    // A disabled expression ignores mood entirely. When enabled, mood must be
    // null or a valid NUL-terminated string.
    uint8_t Step(uint32_t now, const char* mood, bool allowed,
                 bool gesture_visible = false) noexcept {
        const uint8_t next = allowed ? Aperture(mood) : 0;
        if (next == 0) {
            known_ = false;
            active_ = false;
            return 0;
        }
        if (!known_) {
            known_ = true;
            target_ = next;
            return gesture_visible ? target_ : 0;
        }
        if (next != target_) {
            from_ = active_ ? Sample(now) : target_;
            target_ = next;
            started_ = now;
            active_ = from_ != target_;
        }
        // A steady mood normally belongs to the stock glyph. If a gaze or
        // blink already owns the slot, keep its eyes at the mood aperture.
        if (!active_) return gesture_visible ? target_ : 0;
        if (now - started_ >= kDurationMs) {
            active_ = false;
            return gesture_visible ? target_ : 0;
        }
        return Sample(now);
    }

private:
    static uint8_t Aperture(const char* mood) noexcept {
        if (!mood) return 0;
        if (std::strcmp(mood, "happy") == 0) return 8;
        if (std::strcmp(mood, "surprised") == 0) return 14;
        if (std::strcmp(mood, "sleepy") == 0) return 2;
        if (std::strcmp(mood, "neutral") == 0) return 10;
        if (std::strcmp(mood, "thinking") == 0) return 9;
        if (std::strcmp(mood, "sad") == 0) return 6;
        if (std::strcmp(mood, "angry") == 0) return 5;
        return 0;
    }

    uint8_t Sample(uint32_t now) const noexcept {
        const uint32_t age = now - started_;
        if (age >= kDurationMs) return target_;
        // Integer smoothstep, bounded to 300 ms before multiplication.
        const uint32_t t = age * 256U / kDurationMs;
        const uint32_t w = (t * t * (768U - 2U * t) + 32768U) / 65536U;
        return static_cast<uint8_t>((from_ * (256U - w) + target_ * w + 128U) / 256U);
    }

    bool known_ = false;
    bool active_ = false;
    uint8_t from_ = 0;
    uint8_t target_ = 0;
    uint32_t started_ = 0;
};
}  // namespace desk_robot
