#pragma once

// Sense-only microphone and speaker reference bridge for Xiaozhi's existing
// ESP-SR AFE. Adapt RIO's playback-reference and stream-resampling pattern
// rather than creating a second independent speech frontend.
// Reused source ideas: https://github.com/mk14ray/RIO-XIAO-ESP32-S3-Gemini-Live-Voice-Assistant
// Pinned baseline: b911305e48ce6a1b75fe6c07fc02f86ad7bfeb0a (MIT).
//
// This is a real PCM reference path, NOT an assertion that the physical
// loudspeaker/microphone acoustic delay has been calibrated or A2 passed.
#include "codecs/no_audio_codec.h"
#include "config.h"  // Selected Sense board AUDIO_*_SAMPLE_RATE contract.
#include "reference_timeline.h"
#include "reference_decimator.h"
#include "sense_speaker_activity.hpp"
#include "face_speech_envelope.hpp"
#include "sdkconfig.h"
#ifdef CONFIG_DESK_ROBOT_AEC_PCM_CAPTURE_ENABLED
#include "sense_pcm_window.h"
#include "esp_timer.h"
#endif

#include <array>
#include <atomic>
#include <cstdint>
#include <mutex>

class SenseReferenceCodec final : public NoAudioCodecSimplexPdm {
public:
    SenseReferenceCodec(int microphone_rate, int speaker_rate,
                        gpio_num_t speaker_bclk, gpio_num_t speaker_lrck,
                        gpio_num_t speaker_data, gpio_num_t microphone_clock,
                        gpio_num_t microphone_data);

    // Urgent output reset is driven by the application playback flush event.
    // i2s_channel_disable()/enable() remains owned by the inherited codec.
    void ClearReference();
    void EnableInput(bool enable) override;
    void EnableOutput(bool enable) override;

    // Physical BOOT consent wins before queued Xiaozhi audio tasks unwind.
    // This gates the actual PDM samples on the canonical codec only.
    void SetMicrophonePrivacyMuted(bool muted) {
        const bool previous = microphone_privacy_muted_.exchange(
            muted, std::memory_order_acq_rel);
        if (previous != muted) {
            microphone_privacy_epoch_.fetch_add(1, std::memory_order_acq_rel);
        }
        if (muted) {
            cosmetic_audio_wake_bits_.store(0, std::memory_order_release);
        }
#ifdef CONFIG_DESK_ROBOT_AEC_PCM_CAPTURE_ENABLED
        // A physical mute also destroys any private raw-PDM bench recording.
        // The atomic flag is set BEFORE waiting for its bounded RAM owner.
        if (muted) AbortBenchPcmCapture();
#endif
    }

    // Consume pending cosmetic audio wake bits (FaceWakeKind bitmask).
    uint8_t TakeCosmeticAudioWake() noexcept {
        return cosmetic_audio_wake_bits_.exchange(0, std::memory_order_acq_rel);
    }

    // Ordered connection-scoped input loss notification (#1129).
    // Discontinuities coalesce within one unconsumed capture generation.
    struct InputDiscontinuity {
        uint64_t sequence = 0;
        uint64_t capture_generation = 0;
        bool rx_queue_overflow = false;
        bool short_input_read = false;
        uint32_t rx_queue_overflows = 0;
        uint32_t rx_queue_overflow_bytes = 0;
        uint32_t short_input_reads = 0;
        const char* ReasonString() const noexcept {
            if (rx_queue_overflow && short_input_read)
                return "rx_queue_overflow+short_input_read";
            if (rx_queue_overflow) return "rx_queue_overflow";
            if (short_input_read) return "short_input_read";
            return "none";
        }
    };
    bool HasSenseInputDiscontinuity() const noexcept override {
        return input_discontinuity_pending_atomic_.load(std::memory_order_acquire);
    }
    bool TakeInputDiscontinuity(InputDiscontinuity& out) noexcept;
    bool TakeSenseInputDiscontinuity(
        uint64_t& sequence, uint64_t& capture_generation, const char*& reason,
        uint32_t& rx_queue_overflows, uint32_t& rx_queue_overflow_bytes,
        uint32_t& short_input_reads) noexcept override;

    // Read-only integrity counters for A2 diagnostics, not an acoustic pass.
    // Counters persist across speech cancellation. A physical qualification
    // requires an independently measured echo/double-talk trial.
    // Exact JSON integer ceiling (2^53 - 1) for 64-bit progress counters.
    static constexpr uint64_t kMaxExactJsonCount = (1ULL << 53) - 1ULL;

    struct ReferenceDiagnostics {
        uint32_t underflow_reads;
        uint32_t overwrite_reads;
        uint32_t discarded_stale_writes;
        uint32_t short_output_writes;
        uint32_t short_input_reads;
        uint64_t microphone_frames_read;
        uint64_t speaker_frames_accepted;
        // BOOT privacy is measured at the real PDM owner, not a GUI guess.
        bool microphone_privacy_muted;
        uint32_t microphone_privacy_epoch;
        bool integrity_failed;
        uint32_t rx_queue_overflows;
        uint32_t rx_queue_overflow_bytes;
        int64_t sample_time_us = 0;
    };
    ReferenceDiagnostics GetReferenceDiagnostics();

    // ISR-safe saturating I2S RX DMA queue overflow recorder (defined in .cc with IRAM_ATTR).
    void RecordRxQueueOverflowFromIsr(size_t dropped_bytes) noexcept;

    // Optional cosmetic sampling never waits for the realtime reference owner.
    desk_robot::SpeechLevel ReadSpeechLevel(int64_t now_us) {
        std::unique_lock<std::mutex> lock(reference_mutex_, std::try_to_lock);
        return lock.owns_lock() ? speech_level_.Read(now_us) : desk_robot::SpeechLevel{};
    }
#ifdef CONFIG_DESK_ROBOT_AEC_PCM_CAPTURE_ENABLED
    // A private opt-in build and one authenticated operator request are
    // required. This reuses the Xiaozhi 16 kHz mic/reference Read callback.
    struct BenchCaptureProgress {
        bool active;
        bool ready;
        bool failed;
        uint32_t frames;
        uint64_t generation;
        // Activity was observed before the final captured microphone frame,
        // not on a later HTTP diagnostics poll. Never acoustic playback ACK.
        bool speaker_activity_in_window;
    };
    // Only the physical BOOT calibration gesture may issue this one-use grant.
    void GrantBenchPcmConsent();
    bool BeginBenchPcmCapture(uint32_t expected_privacy_epoch);
    // A physical BOOT mute or playback cancellation invalidates any
    // asynchronous raw PCM transfer, even after its buffer was taken.
    uint64_t BenchPcmGeneration() const noexcept {
        return bench_capture_generation_.load(std::memory_order_acquire);
    }
    void EndBenchPcmTransfer();
    BenchCaptureProgress GetBenchPcmProgress();
    desk_robot::SensePcmWindow::Complete TakeBenchPcmCapture(uint64_t expected_generation);
    void AbortBenchPcmCapture(bool revoke_consent = true);
    static void ReleaseBenchPcmCapture(int16_t* data);
#endif

protected:
    int Read(int16_t* dest, int samples) override;
    int Write(const int16_t* data, int samples) override;

private:
    static constexpr uint32_t kRingSize = 16384;   // 1024 ms at 16 kHz
    static constexpr uint32_t kMicRate = 16000;
    static constexpr uint32_t kSpeakerRate = 32000;  // MAX98357A supported clock
    // Fail the actual Sense firmware build if a board pin/audio change drifts
    // away from the reference path. Otherwise Write() silently returns zero.
    static_assert(AUDIO_INPUT_SAMPLE_RATE == kMicRate,
                  "Sense AEC microphone rate differs from the active board");
    static_assert(AUDIO_OUTPUT_SAMPLE_RATE == kSpeakerRate,
                  "Sense AEC speaker rate differs from the active board");
    static_assert(kSpeakerRate == kSenseTxScratchSamples,
                  "Sense TX scratch must preserve the wrapper's bounded write size");
    static_assert(kSpeakerRate == 2 * kMicRate, "AEC decimation ratio must be 2:1");
    static_assert(kMicRate == desk_robot::PlaybackReferenceClock::kReferenceRate,
                  "AEC ring clock must match microphone rate");
    static_assert(kSpeakerRate == desk_robot::PlaybackReferenceClock::kOutputRate,
                  "AEC output clock must match speaker rate");
    // Per-unit ESP-IDF private build setting, default 90 ms only as a bench
    // starting point. It is not a physical acoustic calibration.
    // Mirror the generated Kconfig range before converting to unsigned samples.
    static_assert(CONFIG_DESK_ROBOT_AEC_DELAY_MS >= 0 &&
                  CONFIG_DESK_ROBOT_AEC_DELAY_MS <= 250,
                  "Sense AEC delay must be within 0..250 ms");
    static constexpr uint32_t kDelaySamples =
        static_cast<uint32_t>(CONFIG_DESK_ROBOT_AEC_DELAY_MS) * (kMicRate / 1000);
#ifdef CONFIG_DESK_ROBOT_AEC_PCM_CAPTURE_ENABLED
    // The captured digital reference already includes this delay. Require
    // zero for measuring absolute acoustic lag rather than residual lag.
    static_assert(kDelaySamples == 0,
                  "Raw acoustic calibration capture needs AEC delay 0 ms");
#endif
    static constexpr uint32_t kMaxGapSamples = kRingSize;
    static_assert(kRingSize != 0 && (kRingSize & (kRingSize - 1)) == 0,
                  "Sense AEC ring must have a nonzero power-of-two size");
    // Reuse fixed bounded mic/reference frame scratch buffers instead of
    // allocating twice on every realtime 16 kHz microphone callback.
    // One capture reader owns the scratch buffers at a time.
    static constexpr int kMaxReadFrames = 2048;
    static_assert(kMaxReadFrames > 0 &&
                  static_cast<uint32_t>(kMaxReadFrames) <= kRingSize &&
                  kDelaySamples <= kRingSize - static_cast<uint32_t>(kMaxReadFrames),
                  "Sense AEC ring must fit the delay and maximum read window");
    std::atomic<bool> microphone_privacy_muted_{false};
    std::atomic<uint32_t> microphone_privacy_epoch_{0};
    std::atomic<uint8_t> cosmetic_audio_wake_bits_{0};
    uint32_t rx_dma_synced_epoch_ = 0;  // guarded by input_read_mutex_
    bool vad_active_ = false;           // guarded by input_read_mutex_
    uint8_t vad_hits_ = 0;              // guarded by input_read_mutex_
    std::mutex input_read_mutex_;
    // Retain exclusive ownership of submitted PCM through reference publication.
    // Cancellation never waits on this mutex; it fences the generation instead.
    std::mutex output_write_mutex_;
    std::array<int16_t, kMaxReadFrames> microphone_frame_{};
    std::array<int16_t, kMaxReadFrames> reference_frame_{};
    std::mutex reference_mutex_;
#ifdef CONFIG_DESK_ROBOT_AEC_PCM_CAPTURE_ENABLED
    std::mutex bench_mutex_;
    desk_robot::FreshBenchPcmConsent bench_consent_{};
    std::atomic<uint64_t> bench_capture_generation_{0};
    std::atomic<bool> bench_contention_fault_{false};
    bool bench_start_pending_ = false;  // reserved across unlocked allocation/wipe
    bool bench_transfer_active_ = false;  // one RAM transfer at a time
    desk_robot::SensePcmWindow bench_window_{};
    desk_robot::SenseSpeakerActivity::Snapshot bench_speaker_at_start_{};
    bool bench_speaker_activity_in_window_ = false;
    esp_timer_handle_t bench_expiry_timer_ = nullptr;
    int64_t bench_started_us_ = 0;
    void ApplyPendingBenchContentionFaultLocked(int64_t now_us);
    static void BenchPcmExpiry(void* context);
#endif
    std::array<int16_t, kRingSize> reference_{};
    uint64_t write_index_ = 0;
    // Bump when playback is cancelled/reset. A blocked I2S writer must not
    // publish its old accepted frames after ClearReference() reset the ring.
    // Guarded by reference_mutex_, not a competing audio task/driver.
    desk_robot::SenseSpeakerActivity speaker_activity_{};
    desk_robot::SpeechLevelWindow speech_level_{};
    uint32_t stale_publish_discards_ = 0;
    // I2S timeout/short output cannot be counted as fully delivered speech.
    uint32_t short_output_writes_ = 0;
    // Actual PDM driver errors/short reads, distinct from reference overwrites.
    uint32_t short_input_reads_ = 0;
    std::atomic<uint32_t> rx_queue_overflows_{0};
    std::atomic<uint32_t> rx_queue_overflow_bytes_{0};
    std::atomic<bool> rx_overflow_pending_{false};
    std::atomic<bool> input_discontinuity_pending_atomic_{false};
    uint32_t observed_rx_queue_overflows_ = 0;
    uint64_t input_capture_generation_ = 1;
    uint64_t input_discontinuity_seq_ = 0;
    uint64_t pending_discontinuity_generation_ = 0;
    bool input_discontinuity_pending_ = false;
    bool pending_rx_overflow_ = false;
    bool pending_short_read_ = false;
    // Driver read/write progress, not proof of microphone acoustic quality
    // or speaker playback. Persist across cancellation for a live bench.
    uint64_t microphone_frames_read_ = 0;
    uint64_t speaker_frames_accepted_ = 0;
    // Silence-only reference on startup/reset is expected briefly. Count
    // missing windows and latch prolonged underflow for diagnostic polling.
    uint32_t missing_reference_reads_ = 0;
    uint32_t consecutive_missing_reference_reads_ = 0;
    uint32_t reference_overwrite_reads_ = 0;
    bool reference_integrity_failed_ = false;
    bool reference_read_seen_ = false;
    uint64_t last_reference_read_write_index_ = 0;
    desk_robot::PlaybackReferenceClock reference_clock_{};
    desk_robot::ReferenceDecimator reference_decimator_{};

    void FillSilenceLocked(int64_t now_us);
    void PushLocked(int16_t sample);
    void PublishAcceptedLocked(const int32_t* source, int samples, int64_t now_us);
    bool ReadReferenceLocked(int16_t* dest, int frames, int64_t now_us);
    bool SyncRxDmaForConsentLocked(uint32_t privacy_epoch);
    void LatchInputDiscontinuityLocked(bool rx_overflow, bool short_read) noexcept;
    void RecordCosmeticAudioWake(const int16_t* mic, int frames) noexcept;
    static bool OnRxQueueOverflowIsr(
        i2s_chan_handle_t handle, i2s_event_data_t* event, void* user_ctx);
};
