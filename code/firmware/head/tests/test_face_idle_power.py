"""Exercise the production OLED idle policy under host sanitizers."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

OVERLAY = Path(__file__).resolve().parents[1] / "overlay"


def test_idle_power_boundaries_and_failed_write_recovery(tmp_path):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if not compiler:
        pytest.skip("Native C++ compiler unavailable")
    source = tmp_path / "idle.cc"
    binary = tmp_path / "idle"
    source.write_text(r"""
#include "face_idle_power.hpp"
#include <cassert>
#include <vector>
using namespace desk_robot;
int main() {
    FaceIdlePower power;
    std::vector<FacePanelMode> writes;
    bool succeed = true;
    auto apply = [&](FacePanelMode mode) {
        writes.push_back(mode);
        return succeed;
    };
    auto step = [&](uint64_t t, bool idle, bool sleeping = false) {
        power.Update(t, idle, sleeping, apply);
    };
    const uint64_t start = 0xfffffff0ULL;
    step(start, true);
    step(start + 59999, true);
    assert(writes.size() == 1 && writes.back() == FacePanelMode::kAwake);
    step(start + 60000, true);
    assert(writes.size() == 2 && writes.back() == FacePanelMode::kSoftDim);
    step(start + 60999, true, true);
    assert(writes.size() == 2);
    step(start + 61000, true, true);
    assert(writes.size() == 3 && writes.back() == FacePanelMode::kDim);
    step(start + 61999, true, true);
    assert(writes.size() == 3);
    step(start + 62000, true, true);
    assert(writes.size() == 4 && writes.back() == FacePanelMode::kOff);
    step(start + 62001, true, true);
    assert(writes.size() == 4);
    // A priority status, transcript, popup or active voice resets idle time.
    succeed = false;
    step(start + 62200, false, true);
    assert(writes.size() == 5 && writes.back() == FacePanelMode::kAwake);
    step(start + 62300, false, true);
    assert(writes.size() == 5);
    succeed = true;
    step(start + 63200, false, true);
    assert(writes.size() == 6 && writes.back() == FacePanelMode::kAwake);
    // A delayed first idle tick cannot skip either visible contrast stage.
    step(start + 63300, true, true);
    step(start + 400000, true, true);
    assert(writes.size() == 7 && writes.back() == FacePanelMode::kSoftDim);
    step(start + 400999, true, true);
    assert(writes.size() == 7);
    succeed = false;
    step(start + 401000, true, true);
    assert(writes.size() == 8 && writes.back() == FacePanelMode::kDim);
    step(start + 402000, true, true);
    assert(writes.size() == 9 && writes.back() == FacePanelMode::kDim);
    succeed = true;
    step(start + 403000, true, true);
    assert(writes.size() == 10 && writes.back() == FacePanelMode::kDim);
    step(start + 403999, true, true);
    assert(writes.size() == 10);
    // A priority wake overrides even a partially applied dim transaction.
    step(start + 404000, false);
    assert(writes.size() == 11 && writes.back() == FacePanelMode::kAwake);
    step(0, true, true);
    assert(writes.size() == 11);
    // Cross the narrow animation clock rollover during a failed fade write.
    FaceIdlePower rollover;
    writes.clear();
    const uint64_t wrap = uint64_t{1} << 32;
    auto tick = [&](uint64_t t, bool idle, bool sleeping) {
        rollover.Update(t, idle, sleeping, apply);
    };
    tick(wrap - 60500, true, false);
    succeed = false;
    tick(wrap - 500, true, false);
    assert(writes.size() == 2 && writes.back() == FacePanelMode::kSoftDim);
    succeed = true;
    tick(wrap + 499, true, false);
    assert(writes.size() == 2);
    tick(wrap + 500, true, false);
    assert(writes.size() == 3 && writes.back() == FacePanelMode::kSoftDim);
    tick(wrap + 1499, true, false);
    assert(writes.size() == 3);
    tick(wrap + 1500, true, false);
    assert(writes.size() == 4 && writes.back() == FacePanelMode::kDim);
    tick(wrap + 3000, true, false);
    assert(writes.size() == 4);  // Ordinary idle must never turn the panel off.
    tick(wrap + 3001, true, true);
    assert(writes.size() == 5 && writes.back() == FacePanelMode::kOff);
    tick(wrap + 3002, true, false);
    assert(writes.size() == 6 && writes.back() == FacePanelMode::kDim);
    tick(wrap + 3003, false, false);
    assert(writes.size() == 7 && writes.back() == FacePanelMode::kAwake);
    tick(wrap + 3004, true, true);
    tick(wrap + 63003, true, true);
    assert(writes.size() == 7);  // Wake requires a new full idle interval.
    tick(wrap + 63004, true, true);
    assert(writes.size() == 8 && writes.back() == FacePanelMode::kSoftDim);
    tick(wrap + 64004, true, true);
    tick(wrap + 65004, true, true);
    assert(writes.size() == 10 && writes.back() == FacePanelMode::kOff);
    tick(wrap + 65005, false, true);
    assert(writes.size() == 11 && writes.back() == FacePanelMode::kAwake);
    // A clock reset restarts idle even from a dimmed panel.
    tick(wrap + 65006, true, true);
    tick(wrap + 125006, true, true);
    assert(writes.back() == FacePanelMode::kSoftDim);
    tick(0, true, true);
    assert(writes.size() == 13 && writes.back() == FacePanelMode::kAwake);

    // Cosmetic wake resets idle dwell cleanly while preserving !can_rest precedence.
    FaceIdlePower woken;
    writes.clear();
    succeed = true;
    woken.Update(1000, true, true, apply);
    woken.Update(61000, true, true, apply);
    assert(writes.size() == 2 && writes.back() == FacePanelMode::kSoftDim);
    woken.NoteWake(61500);
    woken.Update(61500, true, true, apply);
    assert(writes.size() == 3 && writes.back() == FacePanelMode::kAwake);
    // Dwell restarts at exact wake timestamp (61500 + 60000 = 121500).
    woken.Update(121499, true, true, apply);
    assert(writes.size() == 3);
    woken.Update(121500, true, true, apply);
    assert(writes.size() == 4 && writes.back() == FacePanelMode::kSoftDim);
    // !can_rest (fault/privacy/voice) still wins even right after NoteWake.
    woken.NoteWake(121600);
    woken.Update(121600, false, true, apply);
    assert(writes.size() == 5 && writes.back() == FacePanelMode::kAwake);
    woken.Update(181600, false, true, apply);
    assert(writes.size() == 5);

    // Bounded coalescing wake latch fences stale and suppressed wakes.
    FaceWakeLatch latch;
    latch.Post(FaceWakeKind::kVadOnset, 1000);
    latch.Post(FaceWakeKind::kTouchOrLift, 1050);
    // Out-of-order timestamp is dropped without displacing newer wake.
    latch.Post(FaceWakeKind::kLoudImpulse, 900);
    const uint8_t coalesced = latch.Consume(1100, true);
    assert(coalesced == (static_cast<uint8_t>(FaceWakeKind::kVadOnset) |
                         static_cast<uint8_t>(FaceWakeKind::kTouchOrLift)));
    // Cooldown suppresses immediate burst re-emit while still draining.
    latch.Post(FaceWakeKind::kLoudImpulse, 1200);
    assert(latch.Consume(1250, true) == 0);
    assert(latch.Consume(1500, true) == 0);  // already drained
    // Suppressed wake (fault/privacy/offline) is drained and never replays.
    latch.Post(FaceWakeKind::kLoudImpulse, 1600);
    assert(latch.Consume(1650, false) == 0);
    assert(latch.Consume(2000, true) == 0);
    // Stale wake older than kMaxAgeMs is discarded.
    latch.Post(FaceWakeKind::kTouchOrLift, 3000);
    assert(latch.Consume(3000 + FaceWakeLatch::kMaxAgeMs + 1, true) == 0);
    // Fresh wake after cooldown fires cleanly.
    latch.Post(FaceWakeKind::kLoudImpulse, 5000);
    assert(latch.Consume(5050, true) == static_cast<uint8_t>(FaceWakeKind::kLoudImpulse));
}
""")
    pie_flags = [] if sys.platform == "darwin" else ["-fno-pie", "-no-pie"]
    env = dict(os.environ, UBSAN_OPTIONS="halt_on_error=1", ASAN_OPTIONS="halt_on_error=1")
    subprocess.run(
        [
            compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
            "-fsanitize=address,undefined", *pie_flags,
            "-I", str(OVERLAY), str(source), "-o", str(binary),
        ],
        check=True, timeout=60, env=env,
    )
    subprocess.run([str(binary)], check=True, timeout=30, env=env)
