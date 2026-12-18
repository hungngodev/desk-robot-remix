#pragma once

#include <cstdint>

namespace desk_robot {

// Raw VL53L0X driver acceptance, not a calibrated clearance envelope.
constexpr std::uint16_t kTofMinRangeMm = 30U;
constexpr std::uint16_t kTofMaxRangeMm = 1300U;
constexpr std::uint16_t kTofMinSignal97 = 32U;
constexpr std::uint32_t kTofCriticalExpiryMs = 200U;
constexpr std::uint32_t kTofSideExpiryMs = 351U;

// Shared Wire timeout in TofBus::begin. Count every endTransmission and
// requestFrom conservatively, including deferred non-STOP writes. The pinned
// Arduino ESP32 2.0.17 actually combines each register read into one HAL call.
// One ready poll: two checked mux masks (4), status/result reads (4),
// interrupt clear (1), and post-clear interrupt retirement readback (2).
// Recovery is a separate poll: at most two checked mux masks (4). There is no
// inline retry; the 100 ms recovery backoff is elapsed time, not a blocking wait.
constexpr std::uint16_t kTofWireTimeoutMs = 10U;
constexpr std::uint32_t kTofMaxPollWireCalls = 11U;
constexpr std::uint32_t kTofMaxRecoveryWireCalls = 4U;
// Nominal GPIO recovery delays (<1 ms clock clear plus optional 2 ms reset).
constexpr std::uint32_t kTofRecoveryDelayAllowanceMs = 3U;
static_assert(kTofMaxPollWireCalls > 0U && kTofMaxRecoveryWireCalls > 0U,
              "ToF poll and recovery wire call budgets must be positive");
constexpr std::uint64_t kTofPollWireBudgetWideMs =
    static_cast<std::uint64_t>(kTofMaxPollWireCalls) * kTofWireTimeoutMs;
constexpr std::uint64_t kTofRecoveryWireBudgetWideMs =
    static_cast<std::uint64_t>(kTofMaxRecoveryWireCalls) * kTofWireTimeoutMs +
    kTofRecoveryDelayAllowanceMs;
constexpr std::uint64_t kTofPollAndRecoveryBudgetWideMs =
    kTofPollWireBudgetWideMs + kTofRecoveryWireBudgetWideMs;

// Configured wait budget only: excludes mutex contention, scheduler latency,
// driver overhead, other bus clients and startup calibration. It is NOT a
// wall-clock guarantee or proof of the 45 ms MotorHeartbeat deadline.
static_assert(kTofWireTimeoutMs > 0U && kTofPollAndRecoveryBudgetWideMs < 250ULL,
              "ToF configured wait budget must fit the 250 ms drive permit");
static_assert(kTofPollAndRecoveryBudgetWideMs < 500ULL,
              "ToF configured wait budget must fit the 500 ms body watchdog");

constexpr std::uint32_t kTofPollWireBudgetMs =
    static_cast<std::uint32_t>(kTofPollWireBudgetWideMs);
constexpr std::uint32_t kTofRecoveryWireBudgetMs =
    static_cast<std::uint32_t>(kTofRecoveryWireBudgetWideMs);
constexpr std::uint32_t kTofPollAndRecoveryBudgetMs =
    static_cast<std::uint32_t>(kTofPollAndRecoveryBudgetWideMs);

// Includes rejection of the device's 8190 mm invalid range word.
constexpr bool tof_range_in_bounds(std::uint16_t mm) noexcept {
  return mm >= kTofMinRangeMm && mm <= kTofMaxRangeMm;
}

}  // namespace desk_robot
