#pragma once

#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <limits>
#include <string>

#include "display/oled_display.h"
#include "face_eye_animator.hpp"
#include "face_idle_power.hpp"
#include "face_presence.hpp"

// Short eye gestures cover only Xiaozhi's 32-pixel emotion slot.
// All display mutations share Xiaozhi's LVGL lock. Local safety/privacy status
// owns the status label until cleared; upstream still owns audio and subtitles.
// No actuator API is reachable.
namespace desk_robot {

class LocalEyeDisplay final : public OledDisplay {
public:
    using OledDisplay::OledDisplay;

    void SetupUI() override {
        using namespace face_eye_geometry;
        OledDisplay::SetupUI();
        DisplayLockGuard lock(this);
        if (!lock) return;
        if (local_status_ != FaceStatus::kNormal) {
            RememberNormalStatusLocked();
            ApplyPriorityLocked();
        } else {
            ReconcileStartupLocked();
        }
        if (eye_layer_ || width() != kPanelWidth || height() != kPanelHeight) return;
        eye_layer_ = lv_obj_create(lv_screen_active());
        lv_obj_set_size(eye_layer_, kSlotWidth, kSlotHeight);
        // Xiaozhi's 128x64 idle emotion cell is 32px wide, centered in
        // the content row. Cover that cell without obscuring its top 16px
        // network/voice status bar or allocating another display surface.
        lv_obj_align(eye_layer_, LV_ALIGN_TOP_MID, 0, kStatusHeight);
        lv_obj_set_style_radius(eye_layer_, 0, 0);
        lv_obj_set_style_pad_all(eye_layer_, 0, 0);
        lv_obj_set_style_border_width(eye_layer_, 0, 0);
        lv_obj_set_style_bg_color(eye_layer_, lv_color_white(), 0);
        lv_obj_set_style_bg_opa(eye_layer_, LV_OPA_COVER, 0);
        lv_obj_set_scrollbar_mode(eye_layer_, LV_SCROLLBAR_MODE_OFF);
        for (int i = 0; i < kEyeCount; ++i) {
            eye_[i] = lv_obj_create(eye_layer_);
            lv_obj_set_size(eye_[i], kEyeWidth, kOpenHeight);
            lv_obj_set_pos(eye_[i], EyeX(i), EyeY(kOpenHeight));
            lv_obj_set_style_radius(eye_[i], LV_RADIUS_CIRCLE, 0);
            lv_obj_set_style_pad_all(eye_[i], 0, 0);
            lv_obj_set_style_border_width(eye_[i], 0, 0);
            lv_obj_set_style_bg_color(eye_[i], lv_color_black(), 0);
            lv_obj_set_style_bg_opa(eye_[i], LV_OPA_COVER, 0);
            pupil_[i] = lv_obj_create(eye_[i]);
            lv_obj_set_size(pupil_[i], kPupilWidth, kPupilHeight);
            lv_obj_set_pos(pupil_[i], PupilX(0), PupilY(kOpenHeight, 0));
            lv_obj_set_style_radius(pupil_[i], LV_RADIUS_CIRCLE, 0);
            lv_obj_set_style_pad_all(pupil_[i], 0, 0);
            lv_obj_set_style_border_width(pupil_[i], 0, 0);
            lv_obj_set_style_bg_color(pupil_[i], lv_color_white(), 0);
            lv_obj_set_style_bg_opa(pupil_[i], LV_OPA_COVER, 0);
        }
        mouth_ = lv_obj_create(eye_layer_);
        lv_obj_set_style_radius(mouth_, LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_pad_all(mouth_, 0, 0);
        lv_obj_set_style_border_width(mouth_, 0, 0);
        lv_obj_set_style_bg_color(mouth_, lv_color_black(), 0);
        lv_obj_set_style_bg_opa(mouth_, LV_OPA_COVER, 0);
        lv_obj_add_flag(mouth_, LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(eye_layer_, LV_OBJ_FLAG_HIDDEN);
        // Keep Xiaozhi's independent low-battery warning above cosmetic eyes.
        if (low_battery_popup_) lv_obj_move_foreground(low_battery_popup_);
    }

    // Retire only an unsent failure before a new FaceTask can start. The
    // task's first real status replaces any indication already on screen.
    void BeginFaceTaskStart() { pending_unavailable_ = false; }

    // The pinned esp_lvgl_port 2.9.x lock is recursive. The priority change
    // and every upstream write are serialized by that same lock, not repaired
    // by a periodic status refresh. Keep the latest real upstream status for
    // recovery (including clock, connection and localized voice states).
    void SetLocalStatus(FaceStatus status) {
        DisplayLockGuard lock(this);
        if (!lock) {
            // Unlike ordinary frames, failed task creation has no next tick.
            if (status == FaceStatus::kFaceUnavailable) pending_unavailable_ = true;
            return;
        }
        pending_unavailable_ = false;
        SetLocalStatusLocked(status);
    }

    void SetStatus(const char* status) override {
        if (!status) return;
        DisplayLockGuard lock(this);
        if (!lock) return;
        ReconcileStartupLocked();
        if (local_status_ != FaceStatus::kNormal) {
            SaveNormalStatusLocked(status);
            return;
        }
        OledDisplay::SetStatus(status);
    }

    void ShowNotification(const char* notification, int duration_ms = 3000) override {
        // Pinned Xiaozhi multiplies the signed int duration by 1000 before
        // passing it to esp_timer_start_once. Reject invalid intervals before
        // it can hide the status label or overflow the microsecond conversion.
        if (!notification || duration_ms <= 0 ||
            duration_ms > std::numeric_limits<int>::max() / 1000) return;
        DisplayLockGuard lock(this);
        if (lock) ReconcileStartupLocked();
        if (!lock || local_status_ != FaceStatus::kNormal) return;
        const bool has_text = *notification != '\0';
        OledDisplay::ShowNotification(notification, duration_ms);
        if (has_text && status_label_ && lv_obj_has_flag(status_label_, LV_OBJ_FLAG_HIDDEN))
            idle_power_.NoteActivity();
    }

    void ShowNotification(const std::string& notification, int duration_ms = 3000) override {
        ShowNotification(notification.c_str(), duration_ms);
    }

    bool SetEmotion(const char* emotion) override {
        if (!emotion) return false;
        DisplayLockGuard lock(this);
        if (lock) ReconcileStartupLocked();
        if (!lock || (FaceStatusBlocksExpression(local_status_) &&
                      std::strcmp(emotion, "neutral") != 0)) return false;
        return OledDisplay::SetEmotion(emotion);
    }

    // The pinned OLED puts the emotion cell on the left when subtitles are
    // shown. A centered temporary overlay would cover the transcript instead.
    // Hide it before publishing text; only a matching removal releases it.
    void SetChatMessage(const char* role, const char* content) override {
        DisplayLockGuard lock(this);
        if (!lock) return;
        ReconcileStartupLocked();
        const char* text = content ? content : "";
        if (*text) RenderEyesLocked({});
        OledDisplay::SetChatMessage(role, text);
        if (HasChatMessageLocked()) idle_power_.NoteActivity();
    }

    void RemoveChatMessage(const char* role, const char* content) override {
        if (!content) return;
        DisplayLockGuard lock(this);
        if (!lock) return;
        ReconcileStartupLocked();
        OledDisplay::RemoveChatMessage(role, content);
    }

    // Cosmetic wake starts a fresh idle dwell at the wake time when allowed.
    // Callers with !can_rest still take precedence on the next Update().
    void NoteWake(uint64_t now) {
        DisplayLockGuard lock(this);
        if (!lock || local_status_ != FaceStatus::kNormal) return;
        idle_power_.NoteWake(now);
    }

    // Keep actual panel I/O under the existing LVGL lock. A subtitle,
    // notification or battery popup is never eligible for idle blanking.
    template <typename Apply>
    void UpdateIdlePower(uint64_t now, bool can_rest, bool sleeping, Apply apply) {
        DisplayLockGuard lock(this);
        if (!lock) return;
        const bool clear = local_status_ == FaceStatus::kNormal && !HasChatMessageLocked() &&
            status_label_ && !lv_obj_has_flag(status_label_, LV_OBJ_FLAG_HIDDEN) &&
            (!low_battery_popup_ || lv_obj_has_flag(low_battery_popup_, LV_OBJ_FLAG_HIDDEN));
        idle_power_.Update(now, can_rest && clear, sleeping, apply);
    }

    // FaceTask holds the display lock. Drop hidden starts, not the current
    // gaze or its return-to-center command.
    stackchan::behavior::Motion IdleMotionLocked(stackchan::behavior::Motion motion) const {
        using stackchan::behavior::Motion;
        if (motion == Motion::kNone || motion == Motion::kLookFront) return motion;
        return HasChatMessageLocked() ? Motion::kNone : motion;
    }

    void ShowEyes(const EyeFrame& frame) {
        DisplayLockGuard lock(this);
        if (!lock) return;
        RenderEyesLocked(FaceStatusBlocksExpression(local_status_) || HasChatMessageLocked()
                             ? EyeFrame{} : frame);
    }

    ~LocalEyeDisplay() override {
        DisplayLockGuard lock(this);
        if (lock && eye_layer_) lv_obj_del(eye_layer_);
    }

private:
    void ReconcileStartupLocked() {
        if (pending_unavailable_.exchange(false) && local_status_ == FaceStatus::kNormal)
            SetLocalStatusLocked(FaceStatus::kFaceUnavailable);
    }

    void SetLocalStatusLocked(FaceStatus status) {
        if (status == local_status_) return;
        if (local_status_ == FaceStatus::kNormal) RememberNormalStatusLocked();
        local_status_ = status;
        if (status == FaceStatus::kNormal) {
            if (normal_status_known_ && status_label_)
                OledDisplay::SetStatus(normal_status_);
            normal_status_known_ = false;
        } else {
            ApplyPriorityLocked();
        }
    }

    void RememberNormalStatusLocked() {
        if (!normal_status_known_ && status_label_)
            SaveNormalStatusLocked(lv_label_get_text(status_label_));
    }

    void SaveNormalStatusLocked(const char* status) {
        // Status is a short upstream UI label, not a transcript. Never display
        // a partial (possibly broken UTF-8) status when the bound is exceeded.
        const int written = std::snprintf(normal_status_, sizeof(normal_status_), "%s", status);
        if (written < 0 || static_cast<std::size_t>(written) >= sizeof(normal_status_)) {
            constexpr char fallback[] = "Status unavailable";
            std::memcpy(normal_status_, fallback, sizeof(fallback));
        }
        normal_status_known_ = true;
    }

    void ApplyPriorityLocked() {
        if (FaceStatusBlocksExpression(local_status_)) RenderEyesLocked({});
        // The base emotion label is initialized together with the status UI.
        if (!status_label_) return;
        if (FaceStatusBlocksExpression(local_status_)) OledDisplay::SetEmotion("neutral");
        const char* status = "";
        switch (local_status_) {
            case FaceStatus::kBodyFault: status = "Body safety stop"; break;
            case FaceStatus::kDockLock: status = "Dock lock: motors off"; break;
            case FaceStatus::kMicPrivacy: status = "Mic privacy ON"; break;
            case FaceStatus::kFaceUnavailable: status = "Face task unavailable"; break;
            case FaceStatus::kVoiceLinkLost: status = "Voice offline"; break;
            case FaceStatus::kNormal: return;
        }
        OledDisplay::SetStatus(status);
    }

    void RenderEyesLocked(EyeFrame frame) {
        using namespace face_eye_geometry;
        if (!eye_layer_) return;
        if (!frame.visible) frame = {};
        frame.x = std::clamp<int>(frame.x, -kGazeExtent, kGazeExtent);
        frame.y = std::clamp<int>(frame.y, -kGazeExtent, kGazeExtent);
        frame.lid_height = std::clamp<int>(frame.lid_height, kClosedHeight, kOpenHeight);
        constexpr int mouth_top = kSlotHeight * 3 / 4;
        frame.mouth_height = std::min<int>(frame.mouth_height, kSlotHeight - mouth_top);
        if (frame_known_ && frame.visible == last_.visible &&
            frame.closed == last_.closed && frame.x == last_.x &&
            frame.y == last_.y && frame.lid_height == last_.lid_height &&
            frame.mouth_height == last_.mouth_height) return;
        if (!frame.visible) {
            lv_obj_add_flag(eye_layer_, LV_OBJ_FLAG_HIDDEN);
        } else {
            for (int i = 0; i < kEyeCount; ++i) {
                const int height = frame.closed ? kClosedHeight : frame.lid_height;
                lv_obj_set_size(eye_[i], kEyeWidth, height);
                lv_obj_set_pos(eye_[i], EyeX(i), EyeY(height));
                if (height < kPupilMinEyeHeight) {
                    lv_obj_add_flag(pupil_[i], LV_OBJ_FLAG_HIDDEN);
                } else {
                    lv_obj_set_pos(pupil_[i], PupilX(frame.x), PupilY(height, frame.y));
                    lv_obj_remove_flag(pupil_[i], LV_OBJ_FLAG_HIDDEN);
                }
            }
            if (frame.mouth_height != 0) {
                constexpr int mouth_width = 10;
                lv_obj_set_size(mouth_, mouth_width, frame.mouth_height);
                lv_obj_set_pos(mouth_, (kSlotWidth - mouth_width) / 2, mouth_top);
                lv_obj_remove_flag(mouth_, LV_OBJ_FLAG_HIDDEN);
            } else {
                lv_obj_add_flag(mouth_, LV_OBJ_FLAG_HIDDEN);
            }
            lv_obj_remove_flag(eye_layer_, LV_OBJ_FLAG_HIDDEN);
        }
        last_ = frame;
        frame_known_ = true;
    }

    lv_obj_t* eye_layer_ = nullptr;
    lv_obj_t* mouth_ = nullptr;
    lv_obj_t* eye_[face_eye_geometry::kEyeCount] = {};
    lv_obj_t* pupil_[face_eye_geometry::kEyeCount] = {};
    FaceIdlePower idle_power_;
    EyeFrame last_{};
    bool frame_known_ = false;
    FaceStatus local_status_ = FaceStatus::kNormal;
    std::atomic<bool> pending_unavailable_{false};
    // A bounded status shadow; Xiaozhi's actual label owns unbounded subtitles.
    char normal_status_[256] = {};
    bool normal_status_known_ = false;
};
}  // namespace desk_robot
