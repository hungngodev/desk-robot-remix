#pragma once
#include <atomic>
#include <cstdint>
#include <mutex>
#include <string>
#include "esp_http_server.h"
#include "sdkconfig.h"  // Bench PCM handler is compile gated per private Sense build.
#include "camera.h"
#include "robot_protocol.h"
#include "real_touch_edges.h"
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
#include "face_eye_animator.hpp"
#endif

class AudioCodec;

namespace desk_robot {
struct Reply {
    int status;
    bool ok;
    std::string text;
};

struct BodyInteraction {
    int touch_events = 0;
    int cap_touch_events = 0; // actual optional eight-zone CAP1188 rise counters
    bool fault = false;
    bool dock_lockout = false; // source-latched WROOM contact, never charging proof
    bool valid = false;
    bool lifted = false; // conservative IMU delta edge, cosmetic wake only
};

class Bridge {
public:
    explicit Bridge(Camera* camera, AudioCodec* audio_codec = nullptr);
    void Start();
    // One bounded local status transaction, no motor authority or second UART.
    BodyInteraction PollInteraction();
    // One cosmetic face cue, consumed ONLY by the local face task.
    // No motor, tool, speech or Xiaozhi conversation authority.
    // Publish only after a local face task was actually created.
    void SetFaceConsumerAvailable(bool available) {
        face_consumer_available_.store(available, std::memory_order_release);
    }
    bool FaceConsumerAvailable() const {
        return face_consumer_available_.load(std::memory_order_acquire);
    }
    bool TakePersonCue();
    CosmeticMood TakeCosmeticMoodCue();
    // Monotonic count of completed speaker playback transitions (read-only on /api/status).
    void NotePlaybackCompleted() noexcept {
        playback_completed_seq_.fetch_add(1U, std::memory_order_release);
    }
    std::uint32_t PlaybackCompletedSeq() const noexcept {
        return playback_completed_seq_.load(std::memory_order_acquire);
    }
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    ExpressionStyle GetExpressionStyle() const;
    bool SetExpressionStyle(ExpressionStyle style, bool persist_nvs);
#endif

private:
    Camera* camera_;
    AudioCodec* audio_codec_ = nullptr;  // Sense codec only, no second audio owner
    httpd_handle_t server_ = nullptr;
    std::mutex uart_mutex_;
    UrgentStopGate urgent_stop_gate_{};
    std::uint32_t next_tx_id_ = 1U;
    std::atomic<bool> body_read_busy_{false};
    std::atomic<int> command_workers_{0};
    std::atomic<bool> stop_worker_busy_{false};
    static constexpr int kMaxCommandWorkers = 4;
    bool uart_ready_ = false;
    bool enabled_ = false;
    std::atomic<bool> camera_busy_{false};
    std::atomic<bool> face_consumer_available_{false};
    TimedPersonCue person_cue_{};
    CosmeticMoodCue cosmetic_mood_{};
    std::atomic<std::uint32_t> playback_completed_seq_{0U};
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    mutable std::mutex expression_style_mutex_;
    ExpressionStyle expression_style_{};
    std::atomic<bool> expression_style_busy_{false};
#endif
    std::uint32_t camera_sequence_ = 0; // camera_busy ensures one producer
    std::int64_t camera_completed_us_ = 0; // last successfully written JPEG
    std::uint32_t boot_nonce_ = 0; // changes across physical Sense reboots
    // Owned by the one Sense face task, not shared with HTTP handlers.
    RealTouchEdges head_touch_edges_{};
    RealTouchEdges body_cap_edges_{};
    std::uint32_t imu_wake_boot_id_ = 0;
    bool has_imu_wake_baseline_ = false;
    int imu_wake_base_acc_[3] = {};
    static void BodyReadTask(void* context);
    static void CommandTask(void* context);
    static void StopTask(void* context);
    static void CameraTask(void* context);
    static void CameraStreamTask(void* context);
#if defined(CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3) && defined(CONFIG_DESK_ROBOT_AEC_PCM_CAPTURE_ENABLED)
    static void BenchPcmTask(void* context);
#endif
    Reply Transact(const std::string& command, bool operator_control);
    // Caller retains the UART mutex and urgency request through the reply.
    static Reply ReadBodyReply(const Command& command, std::uint32_t expected_tx_id,
                               const UrgentStopGate::Request& urgency);
    bool Authorize(httpd_req_t* req);
    esp_err_t Handle(httpd_req_t* req);
    esp_err_t HandleCommandBody(httpd_req_t* req);
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    esp_err_t HandleCameraPermission(httpd_req_t* req);
    esp_err_t HandleExpressionStyleBody(httpd_req_t* req);
    static void ExpressionStyleTask(void* context);
    void LoadExpressionStyleFromNvs();
    bool SaveExpressionStyleToNvs(ExpressionStyle style);
#endif
    esp_err_t Json(httpd_req_t* req, int status, const std::string& body);
    static esp_err_t Dispatch(httpd_req_t* req);
    void AddTools();
};
}  // namespace desk_robot
