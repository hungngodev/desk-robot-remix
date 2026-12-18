#include "WheelAngleCapture.h"
#include "WheelPairCapture.h"

#include <cstdint>
#include <initializer_list>
#include <limits>
#include <stdexcept>

using desk_robot::AngleRaw;
using desk_robot::WheelAngleCapture;
using Result = WheelAngleCapture::Result;

static void check(bool ok) {
  if (!ok) throw std::runtime_error("wheel angle capture contract failed");
}

static AngleRaw angle(std::uint16_t value, std::uint32_t sequence,
                      std::uint32_t acquisition_ms) {
  AngleRaw a{};
  a.present = a.valid = true;
  a.magnet_status = 0x20;
  a.angle = value;
  a.sample_seq = sequence;
  a.at_ms = acquisition_ms;
  return a;
}

static void replay_and_reverse() {
  WheelAngleCapture left, right;
  auto first = angle(4000, 1, 100);
  check(left.observe(first, 100) == Result::Unqualified);
  check(!left.continuous());
  // An unmeasured high-speed wheel is NOT made credible by a guess.
  check(!left.configure(15000, 150, 50));
  check(left.configure(4000, 150, 50));
  check(right.configure(4000, 150, 50));
  check(left.observe(first, 101) == Result::Baseline);
  check(right.observe(angle(20, 1, 100), 101) == Result::Baseline);
  check(left.observe(angle(12, 2, 150), 150) == Result::Delta);
  check(left.last_delta() == 108 && left.angular_counts() == 108);
  check(right.observe(angle(4080, 2, 150), 150) == Result::Delta);
  check(right.last_delta() == -36 && right.angular_counts() == -36);
  check(left.observe(angle(12, 2, 150), 151) == Result::Duplicate);
  check(left.angular_counts() == 108);
  check(left.observe(angle(9, 3, 200), 201) == Result::Delta);
  check(left.last_delta() == -3 && left.angular_counts() == 105);
  // Fresh sequence and later timestamp at identical angle is valid zero motion.
  check(left.observe(angle(9, 4, 225), 226) == Result::Delta);
  check(left.continuous() && left.last_delta() == 0 && left.angular_counts() == 105);
  // A changed register without a new acquisition identity is a fault.
  check(left.observe(angle(500, 4, 225), 226) == Result::Invalid);
  check(!left.continuous() && left.angular_counts() == 0);
  check(left.observe(angle(9, 4, 225), 227) == Result::Invalid);
  check(left.observe(angle(30, 5, 250), 251) == Result::Baseline);
  check(left.angular_counts() == 0 && left.segment() == 2);
}

static void gaps_and_magnets() {
  WheelAngleCapture wheel;
  check(wheel.configure(2000, 200, 80));
  check(wheel.observe(angle(0, 41, 100), 100) == Result::Baseline);
  check(wheel.observe(angle(2048, 42, 200), 200) == Result::Invalid);
  check(wheel.observe(angle(2000, 43, 210), 210) == Result::Baseline);
  // New measured acquisition with an implausible speed cannot be unwrapped.
  check(wheel.observe(angle(0, 44, 220), 220) == Result::Invalid);
  check(wheel.observe(angle(1, 45, 230), 230) == Result::Baseline);
  auto absent = angle(2, 46, 240);
  absent.magnet_status = 0x00;
  check(wheel.observe(absent, 240) == Result::Invalid);
  check(wheel.observe(angle(2, 46, 240), 240) == Result::Invalid);
  check(wheel.observe(angle(2, 47, 250), 250) == Result::Baseline);
  // Failure invalidates continuity; the following sample cannot recover
  // prior distance, even though its acquisition is newer.
  check(wheel.angular_counts() == 0);
  check(wheel.observe(angle(100, 48, 600), 600) == Result::Invalid);
  check(wheel.observe(angle(101, 49, 620), 620) == Result::Baseline);
  check(wheel.observe(angle(105, 50, 630), 800) == Result::Invalid);
  check(wheel.observe(angle(106, 51, 700), 700) == Result::Baseline);
  check(wheel.segment() >= 3);
}

static void source_rollover_and_reset() {
  WheelAngleCapture wheel;
  check(wheel.configure(3000, 100, 60));
  check(wheel.observe(angle(4090, 0xfffffffeU, 0xfffffff0U), 0xfffffff1U) == Result::Baseline);
  check(wheel.observe(angle(10, 0xffffffffU, 0x20), 0x21) == Result::Delta);
  check(wheel.angular_counts() == 16);
  check(wheel.observe(angle(13, 1, 0x40), 0x41) == Result::Delta);
  check(wheel.angular_counts() == 19);
  // Exactly zero is a real millis() timestamp at rollover. It must not
  // invalidate a completed AS5600 conversion with a fresh sequence.
  WheelAngleCapture exact_wrap;
  check(exact_wrap.configure(3000, 100, 60));
  check(exact_wrap.observe(angle(4090, 99, 0xfffffff0U), 0xfffffff0U) ==
        Result::Baseline);
  check(exact_wrap.observe(angle(2, 100, 0U), 0U) == Result::Delta);
  check(exact_wrap.angular_counts() == 8);
  check(exact_wrap.observe(angle(8, 101, 0x20U), 0x20U) == Result::Delta);
  check(exact_wrap.angular_counts() == 14);
  // The default uninitialized reading must still be rejected.
  check(exact_wrap.observe(AngleRaw{}, 0x21U) == Result::Invalid);
  // A replay from before wrap cannot be a new wheel sample.
  check(wheel.observe(angle(1, 0xffffffffU, 0x20), 0x42) == Result::Invalid);
  wheel.reset_for_boot();
  check(!wheel.continuous());
  check(wheel.observe(angle(1, 1, 1), 1) == Result::Unqualified);
}

static void rejected_conversion_replay_and_register_width() {
  WheelAngleCapture wheel;
  check(wheel.configure(4000, 150, 100));
  check(wheel.observe(angle(4095, 0xfffffffeU, 0xfffffff0U), 0xfffffff0U) ==
        Result::Baseline);
  auto bad = angle(65535, 0xffffffffU, 0U);
  check(wheel.observe(bad, 0U) == Result::Invalid);
  check(wheel.observe(angle(0, 0xffffffffU, 0U), 1U) == Result::Invalid);
  check(wheel.observe(angle(4095, 1, 10), 10) == Result::Baseline);
  check(wheel.observe(angle(0, 2, 20), 20) == Result::Delta);
  check(wheel.last_delta() == 1);
  check(wheel.observe(angle(4095, 3, 30), 30) == Result::Delta);
  check(wheel.last_delta() == -1 && wheel.angular_counts() == 0);
  // A future-dated invalid record cannot poison the real sequence fence.
  check(wheel.observe(angle(65535, 100, 1000), 31) == Result::Invalid);
  check(wheel.observe(angle(0, 4, 40), 40) == Result::Baseline);
  // Every out-of-range 16-bit register word is invalid, not masked or wrapped.
  for (std::uint32_t raw = 4096; raw <= 65535; ++raw) {
    WheelAngleCapture capture;
    check(capture.configure(4000, 150, 100));
    check(capture.observe(angle(static_cast<std::uint16_t>(raw), 1, 100), 100) ==
          Result::Invalid);
    check(capture.observe(angle(0, 1, 100), 100) == Result::Invalid);
    check(capture.observe(angle(0, 2, 101), 101) == Result::Baseline);
  }
}

// Combine the 49.7-day millis wrap, sequence wrap, reverse rotation,
// fresh stationary readings and cached observations in one trajectory.
static void stress_rollover_reverse_and_stall() {
  WheelAngleCapture wheel;
  check(wheel.configure(4000, 100, 60));
  std::uint32_t at = 0xfffffff0U, seq = 0xfffffffeU;
  int raw = 2;
  std::int64_t expected = 0;
  check(wheel.observe(angle(raw, seq, at), at) == Result::Baseline);
  for (unsigned i = 0; i < 100000; ++i) {
    at += 16U;
    seq = seq == 0xffffffffU ? 1U : seq + 1U;
    const int step = i % 3 == 0 ? -17 : i % 3 == 1 ? 0 : 11;
    raw = (raw + step + 4096) % 4096;
    expected += step;
    const auto sample = angle(raw, seq, at);
    check(wheel.observe(sample, at) == Result::Delta);
    check(wheel.last_delta() == step && wheel.angular_counts() == expected);
    check(wheel.segment() == 1);
    check(wheel.observe(sample, at + 1) == Result::Duplicate);
    check(wheel.last_delta() == 0 && wheel.angular_counts() == expected);
  }
  const auto cached = angle(raw, seq, at);
  check(wheel.observe(cached, at + 60) == Result::Duplicate);
  check(wheel.observe(cached, at + 61) == Result::Invalid);
  check(!wheel.continuous() && wheel.angular_counts() == 0);
  check(wheel.observe(cached, at + 61) == Result::Invalid);
  check(wheel.observe(angle(raw, seq + 1, at + 62), at + 62) == Result::Baseline);
  check(wheel.segment() == 2 && wheel.angular_counts() == 0);
}

static void exact_wrap_and_half_turn_boundaries() {
  for (int direction : {-1, 1}) {
    WheelAngleCapture wheel;
    // A 500ms interval can admit 2047 counts, never an ambiguous half turn.
    check(!wheel.configure(4096, 500, 500));
    check(wheel.configure(4094, 500, 500));
    const int start = direction > 0 ? 4090 : 5;
    const int end = direction > 0 ? 5 : 4090;
    check(wheel.observe(angle(start, 1, 100), 100) == Result::Baseline);
    check(wheel.observe(angle(end, 2, 110), 110) == Result::Delta);
    check(wheel.last_delta() == direction * 11);
    check(wheel.angular_counts() == direction * 11);
    const int near_half = (end + direction * 2047 + 4096) % 4096;
    check(wheel.observe(angle(near_half, 3, 610), 610) == Result::Delta);
    check(wheel.last_delta() == direction * 2047);
    check(wheel.angular_counts() == direction * 2058);
    const int ambiguous = (near_half + 2048) % 4096;
    const auto rejected = angle(ambiguous, 4, 1110);
    check(wheel.observe(rejected, 1110) == Result::Invalid);
    check(!wheel.continuous() && wheel.last_delta() == 0);
    check(wheel.angular_counts() == 0);
    check(wheel.observe(rejected, 1111) == Result::Invalid);
    check(wheel.observe(angle(ambiguous, 5, 1120), 1120) == Result::Baseline);
    check(wheel.segment() == 2 && wheel.angular_counts() == 0);
  }
}

static void paired_wrap_and_invalid_half_turn() {
  using desk_robot::WheelPairCapture;
  using PairResult = WheelPairCapture::Result;
  for (bool fault_left : {false, true}) {
    WheelAngleCapture left, right;
    WheelPairCapture pair;
    check(left.configure(4094, 500, 500));
    check(right.configure(4094, 500, 500));
    check(pair.configure(10));
    const auto observe = [&](AngleRaw l, AngleRaw r) {
      const auto lr = left.observe(l, l.at_ms);
      const auto rr = right.observe(r, r.at_ms);
      return pair.observe(lr, rr, l, r, left.last_delta(), right.last_delta(),
                          l.at_ms);
    };
    check(observe(angle(4090, 1, 100), angle(5, 1, 100)) == PairResult::Waiting);
    check(observe(angle(5, 2, 110), angle(4090, 2, 110)) == PairResult::Paired);
    check(pair.receipt().valid && pair.ready_for_origin());
    check(pair.receipt().left_delta == 11 && pair.receipt().right_delta == -11);
    check(observe(angle(fault_left ? 2053 : 5, 3, 610),
                  angle(fault_left ? 4090 : 2042, 3, 610)) == PairResult::Invalid);
    check(!pair.receipt().valid && !pair.ready_for_origin());
    // Match BodyControl's invalidation of both captures after a pair fault.
    left.discard_continuity();
    right.discard_continuity();
    check(observe(angle(10, 4, 620), angle(10, 4, 620)) == PairResult::Waiting);
    check(!pair.ready_for_origin());
    check(observe(angle(11, 5, 630), angle(9, 5, 630)) == PairResult::Paired);
    check(pair.receipt().segment == 2 && pair.receipt().pair_seq == 2);
    check(pair.receipt().left_delta == 1 && pair.receipt().right_delta == -1);
  }
}

static void reject_zero_elapsed_new_sequence() {
  for (std::uint32_t start : {100U, 0xfffffff0U}) {
    for (bool changed_angle : {false, true}) {
      WheelAngleCapture wheel;
      check(wheel.configure(4000, 100, 60));
      const auto at = start + 16U;
      check(wheel.observe(angle(100, 1, start), start) == Result::Baseline);
      check(wheel.observe(angle(110, 2, at), at) == Result::Delta);
      check(wheel.angular_counts() == 10);
      // A fresh sequence without a newer acquisition time is not even
      // stationary evidence. A later request cannot repair that timestamp.
      const auto invalid = angle(changed_angle ? 111 : 110, 3, at);
      check(wheel.observe(invalid, at + 1U) == Result::Invalid);
      check(!wheel.continuous() && wheel.angular_counts() == 0);
      check(wheel.last_delta() == 0 && wheel.segment() == 1);
      check(wheel.observe(invalid, at + 2U) == Result::Invalid);
      check(wheel.observe(angle(120, 4, at + 3U), at + 3U) == Result::Baseline);
      check(wheel.segment() == 2 && wheel.angular_counts() == 0);
      check(wheel.observe(angle(120, 5, at + 4U), at + 4U) == Result::Delta);
      check(wheel.continuous() && wheel.last_delta() == 0);
    }
  }
}

static void paired_delta_bounds_and_asymmetric_timeout() {
  using desk_robot::WheelPairCapture;
  using PairResult = WheelPairCapture::Result;
  for (bool fault_left : {false, true}) {
    for (int bad : {std::numeric_limits<int>::min(), -2048, 2048,
                    std::numeric_limits<int>::max()}) {
      WheelPairCapture pair;
      check(pair.configure(10));
      auto base = angle(4095, 0xfffffffeU, 0xfffffff0U);
      check(pair.observe(Result::Baseline, Result::Baseline, base, base, 0, 0,
                         base.at_ms) == PairResult::Waiting);
      auto next = angle(0, 0xffffffffU, 0U);
      check(pair.observe(Result::Delta, Result::Delta, next, next,
                         fault_left ? bad : 1, fault_left ? 1 : bad,
                         next.at_ms) == PairResult::Invalid);
      check(!pair.receipt().valid && !pair.ready_for_origin());
    }
    WheelPairCapture pair;
    check(pair.configure(10));
    auto base = angle(4095, 0xfffffffeU, 0xffffffe0U);
    check(pair.observe(Result::Baseline, Result::Baseline, base, base, 0, 0,
                       base.at_ms) == PairResult::Waiting);
    auto next = angle(0, 0xffffffffU, 0xfffffff0U);
    // A fresh zero delta is evidence of no shaft rotation, not a missing sample.
    check(pair.observe(Result::Delta, Result::Delta, next, next,
                       fault_left ? 0 : 1, fault_left ? 1 : 0,
                       next.at_ms) == PairResult::Paired);
    check(pair.ready_for_origin());
    auto fresh = angle(1, 1, 0xfffffffaU);
    check(pair.observe(fault_left ? Result::Duplicate : Result::Delta,
                       fault_left ? Result::Delta : Result::Duplicate,
                       fault_left ? next : fresh, fault_left ? fresh : next,
                       fault_left ? 0 : 1, fault_left ? 1 : 0,
                       fresh.at_ms) == PairResult::Waiting);
    check(!pair.ready_for_origin());
    check(pair.observe(Result::Duplicate, Result::Duplicate, fresh, fresh, 0, 0,
                       4U) == PairResult::Waiting);
    check(pair.observe(Result::Duplicate, Result::Duplicate, fresh, fresh, 0, 0,
                       5U) == PairResult::Invalid);
    check(!pair.receipt().valid && !pair.ready_for_origin());
  }
}

// A detected magnet alone is insufficient: reject weak/strong flags and
// every other status byte that does not match the qualified 0x20 reading.
static void exhaustive_magnet_status_and_replay() {
  for (unsigned status = 0; status <= 255; ++status) {
    WheelAngleCapture wheel;
    check(wheel.configure(4000, 100, 60));
    check(wheel.observe(angle(10, 1, 100), 100) == Result::Baseline);
    check(wheel.observe(angle(11, 2, 110), 110) == Result::Delta);
    auto sample = angle(12, 3, 120);
    sample.magnet_status = static_cast<std::uint8_t>(status);
    if (status == 0x20U) {
      check(wheel.observe(sample, 120) == Result::Delta);
      check(wheel.angular_counts() == 2);
    } else {
      check(wheel.observe(sample, 120) == Result::Invalid);
      check(!wheel.continuous() && wheel.angular_counts() == 0);
      check(wheel.last_delta() == 0);
      // Correcting the status on the same acquisition is not fresh evidence.
      sample.magnet_status = 0x20;
      check(wheel.observe(sample, 121) == Result::Invalid);
      check(wheel.observe(angle(12, 4, 130), 130) == Result::Baseline);
      check(wheel.segment() == 2 && wheel.angular_counts() == 0);
    }
  }
}

// Exercise repeated full revolutions at a qualified synthetic rate, with
// exact one-sample speed boundaries across the 12-bit register rollover.
static void fast_wrap_trajectories() {
  for (int direction : {-1, 1}) {
    for (int step : {257, 511, 600}) {
      WheelAngleCapture wheel;
      check(wheel.configure(12000, 100, 60));
      const int start = direction > 0 ? 4095 : 0;
      check(wheel.observe(angle(static_cast<std::uint16_t>(start), 1, 100), 100) ==
            Result::Baseline);
      for (std::uint32_t i = 1; i <= 64; ++i) {
        const int expected = direction * step * static_cast<int>(i);
        const auto raw = static_cast<std::uint16_t>((start + expected + 4096 * 64) % 4096);
        const auto at = 100U + i * 50U;
        const auto sample = angle(raw, i + 1U, at);
        check(wheel.observe(sample, at) == Result::Delta);
        check(wheel.last_delta() == direction * step);
        check(wheel.angular_counts() == expected);
        check(wheel.continuous() && wheel.segment() == 1);
        check(wheel.observe(sample, at + 1U) == Result::Duplicate);
        check(wheel.last_delta() == 0 && wheel.angular_counts() == expected);
      }
    }
    WheelAngleCapture wheel;
    check(wheel.configure(12000, 100, 60));
    const auto start = static_cast<std::uint16_t>(direction > 0 ? 4095 : 0);
    const auto beyond = static_cast<std::uint16_t>(direction > 0 ? 600 : 3495);
    check(wheel.observe(angle(start, 1, 100), 100) == Result::Baseline);
    // 601 counts in 50ms exceeds the 600-count bound, in either direction.
    const auto rejected = angle(beyond, 2, 150);
    check(wheel.observe(rejected, 150) == Result::Invalid);
    check(!wheel.continuous() && wheel.angular_counts() == 0 && wheel.last_delta() == 0);
    check(wheel.observe(rejected, 151) == Result::Invalid);
    check(wheel.observe(angle(beyond, 3, 200), 200) == Result::Baseline);
    check(wheel.segment() == 2 && wheel.angular_counts() == 0);
  }
}

static void paired_baseline_freshness_and_recovery() {
  using desk_robot::WheelPairCapture;
  using PairResult = WheelPairCapture::Result;
  for (std::uint32_t start : {100U, 0xfffffff8U}) {
    for (bool left_first : {false, true}) {
      WheelAngleCapture left, right;
      WheelPairCapture pair;
      check(left.configure(4000, 100, 60));
      check(right.configure(4000, 100, 60));
      check(pair.configure(10));
      const auto observe = [&](AngleRaw first, AngleRaw second,
                               std::uint32_t now) {
        const auto l = left_first ? first : second;
        const auto r = left_first ? second : first;
        const auto lr = left.observe(l, now);
        const auto rr = right.observe(r, now);
        const auto result = pair.observe(lr, rr, l, r, left.last_delta(),
                                         right.last_delta(), now);
        if (result == PairResult::Invalid) {
          left.discard_continuity();
          right.discard_continuity();
        }
        return result;
      };
      // Both conversions pass individual freshness, but the older baseline
      // is outside the measured pairing window when it reaches this caller.
      check(observe(angle(100, 1, start), angle(100, 1, start + 10U),
                    start + 11U) == PairResult::Invalid);
      check(!pair.receipt().valid && !pair.ready_for_origin());
      auto a = angle(200, 2, start + 20U);
      auto b = angle(200, 2, start + 30U);
      check(observe(a, b, start + 30U) == PairResult::Waiting);
      check(!pair.receipt().valid);
      a = angle(210, 3, start + 40U);
      check(observe(a, b, start + 40U) == PairResult::Waiting);
      b = angle(210, 3, start + 50U);
      check(observe(a, b, start + 50U) == PairResult::Paired);
      check(pair.receipt().skew_ms == 10U && pair.receipt().segment == 1U);
      check(pair.receipt().left_delta == 10 && pair.receipt().right_delta == 10);
      check(pair.ready_for_origin());
      a = angle(220, 4, start + 60U);
      check(observe(a, b, start + 60U) == PairResult::Waiting);
      check(!pair.ready_for_origin());
      // A second fresh conversion on one side cannot replace a pending one.
      a = angle(225, 5, start + 65U);
      check(observe(a, b, start + 65U) == PairResult::Invalid);
      check(!pair.receipt().valid && !pair.ready_for_origin());
      a = angle(300, 6, start + 80U);
      b = angle(300, 4, start + 80U);
      check(observe(a, b, start + 80U) == PairResult::Waiting);
      check(observe(angle(301, 7, start + 90U),
                    angle(301, 5, start + 90U), start + 90U) == PairResult::Paired);
      check(pair.receipt().pair_seq == 2U && pair.receipt().segment == 2U);
      check(pair.receipt().left_delta == 1 && pair.receipt().right_delta == 1);
    }
  }
}

static void rejected_same_timestamp_identity() {
  for (std::uint32_t at : {100U, 0U}) {
    for (bool invalid_payload : {false, true}) {
      WheelAngleCapture wheel;
      check(wheel.configure(4000, 100, 60));
      check(wheel.observe(angle(100, 0xffffffffU, at), at) == Result::Baseline);
      auto rejected = angle(101, 1U, at);
      if (invalid_payload) rejected.magnet_status = 0;
      check(wheel.observe(rejected, at) == Result::Invalid);
      check(!wheel.continuous() && wheel.angular_counts() == 0);
      check(wheel.observe(angle(101, 1U, at + 1U), at + 1U) == Result::Invalid);
      check(wheel.observe(angle(102, 2U, at + 2U), at + 2U) == Result::Baseline);
      check(wheel.segment() == 2U && wheel.angular_counts() == 0);
      check(wheel.observe(angle(103, 3U, at + 3U), at + 3U) == Result::Delta);
      check(wheel.last_delta() == 1);
    }
  }
}

static void paired_counter_exhaustion() {
  // Unlike sensor clocks, published boot-scoped identities cannot recycle.
  std::uint32_t counter = 0;
  check(desk_robot::detail::advance_wheel_pair_counter(counter));
  check(counter == 1U);
  counter = std::numeric_limits<std::uint32_t>::max() - 1U;
  check(desk_robot::detail::advance_wheel_pair_counter(counter));
  check(counter == std::numeric_limits<std::uint32_t>::max());
  for (unsigned attempt = 0; attempt < 3; ++attempt) {
    check(!desk_robot::detail::advance_wheel_pair_counter(counter));
    check(counter == std::numeric_limits<std::uint32_t>::max());
  }
}

static void acq_uncertainty_rejected_over_bound() {
  WheelAngleCapture wheel;
  check(wheel.configure(4000, 100, 60));
  auto ok = angle(100, 1U, 100U);
  ok.acq_uncertainty_ms = 25U;
  check(wheel.observe(ok, 100U) == Result::Baseline);
  auto too_uncertain = angle(101, 2U, 110U);
  too_uncertain.acq_uncertainty_ms = 26U;
  check(wheel.observe(too_uncertain, 110U) == Result::Invalid);
  check(!wheel.continuous());
}

int main() {
  paired_counter_exhaustion();
  acq_uncertainty_rejected_over_bound();
  rejected_same_timestamp_identity();
  paired_baseline_freshness_and_recovery();
  fast_wrap_trajectories();
  exhaustive_magnet_status_and_replay();
  paired_delta_bounds_and_asymmetric_timeout();
  reject_zero_elapsed_new_sequence();
  exact_wrap_and_half_turn_boundaries();
  paired_wrap_and_invalid_half_turn();
  stress_rollover_reverse_and_stall();
  rejected_conversion_replay_and_register_width();
  replay_and_reverse();
  gaps_and_magnets();
  source_rollover_and_reset();
  // #788: Half-range acquisition outage fails closed until authoritative epoch advance.
  for (std::uint32_t start : {100U, 0xfffffff0U}) {
    for (std::uint32_t gap : {0x7fffffffU, 0x80000000U, 0x80000001U}) {
      WheelAngleCapture wheel;
      check(wheel.configure(4000, 100, 60));
      check(wheel.observe(angle(100, 1U, start), start) == Result::Baseline);
      check(!wheel.advance_acquisition_epoch(0U));
      check(!wheel.advance_acquisition_epoch(1U));
      const auto invalid = [&] {
        auto bad = angle(100, 1U, start + 61U);
        bad.valid = false;
        return bad;
      }();
      check(wheel.observe(invalid, start + 61U) == Result::Invalid);
      check(!wheel.continuous() && wheel.angular_counts() == 0);
      const std::uint32_t after = start + gap;
      const auto post = wheel.observe(angle(110, 2U, after), after);
      if (gap == 0x7fffffffU) {
        check(post == Result::Baseline && wheel.segment() == 2U);
      } else {
        check(post == Result::Invalid && !wheel.continuous());
        check(wheel.advance_acquisition_epoch(2U));
        check(!wheel.advance_acquisition_epoch(2U));
        // A clock rebase cannot give an old conversion a new identity.
        for (std::uint32_t seq : {1U, 0xffffffffU, 0x80000001U}) {
          check(wheel.observe(angle(100, seq, after), after) == Result::Invalid);
          check(!wheel.continuous() && wheel.segment() == 1U);
        }
        check(wheel.observe(angle(110, 2U, after), after) == Result::Baseline);
        check(wheel.segment() == 2U && wheel.continuous());
        check(wheel.observe(angle(115, 3U, after + 10U), after + 10U) == Result::Delta);
        check(wheel.last_delta() == 5);
      }
    }
  }
}
