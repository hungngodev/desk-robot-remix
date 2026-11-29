"""Exercise the real cosmetic mood bridge, including priority preemption."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HEAD = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_face_mood_morph_native(tmp_path, standard):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if not compiler:
        pytest.skip("Native C++ compiler unavailable")
    source = tmp_path / "morph.cc"
    binary = tmp_path / "morph"
    source.write_text(r"""
#include "face_mood_morph.hpp"
#include "face_presence.hpp"
#include <algorithm>
#include <cassert>
#include <initializer_list>
using desk_robot::FaceMoodMorph;
// These are model-selected cosmetic targets, not a sensor-to-mood mapping.
static void CheckRecovery(uint32_t start, uint32_t hold_ms) {
    FaceMoodMorph face;
    assert(face.Step(start, "neutral", true, true) == 10);
    assert(face.Step(start + 1, "surprised", true, true) == 10);
    const uint32_t recovery = start + 1 + hold_ms;
    const auto peak = face.Step(recovery, "surprised", true, true);
    if (hold_ms < FaceMoodMorph::kDurationMs) {
        assert(peak > 10 && peak < 14);
    } else {
        assert(peak == 14);
    }
    // A fresh target must begin at the current aperture, even mid-morph.
    assert(face.Step(recovery, "neutral", true, true) == peak);
    auto previous = peak;
    for (uint32_t elapsed = 20; elapsed <= FaceMoodMorph::kDurationMs; elapsed += 20) {
        const auto aperture = face.Step(recovery + elapsed, "neutral", true, true);
        assert(aperture >= 10 && aperture <= previous);
        assert(previous - aperture <= 1);
        previous = aperture;
    }
    // Repeated observations of the same target must not renew the easing timer.
    assert(previous == 10);
    assert(face.Step(recovery + 301, "neutral", true) == 0);
}

// A suppressed expression must not inspect an unused mood buffer.
static void CheckSuppression(uint32_t start) {
    FaceMoodMorph face;
    assert(face.Step(start, "neutral", true, true) == 10);
    assert(face.Step(start + 1U, "surprised", true, true) == 10);
    const char unused[] = {'h'};
    assert(face.Step(start + 150U, unused, false, true) == 0);
    assert(face.Step(start + 151U, "sad", true, true) == 6);
    assert(face.Step(start + 152U, "sad", true, false) == 0);
}

static void CheckGesturePriority(uint32_t start) {
    FaceMoodMorph face;
    assert(face.Step(start, "neutral", true, true) == 10);
    assert(face.Step(start + 1, "surprised", true, true) == 10);
    assert(face.Step(start + 151, "surprised", true, true) == 12);
    // Even a visible gesture cannot keep a preempted aperture alive.
    assert(face.Step(start + 152, "surprised", false, true) == 0);
    assert(face.Step(start + 153, "surprised", false, true) == 0);
    // Readmission starts from the new mood, not the interrupted aperture.
    assert(face.Step(start + 154, "sad", true, true) == 6);
    assert(face.Step(start + 155, "sad", true, false) == 0);
    assert(face.Step(start + 156, "thinking", true, true) == 6);
    assert(face.Step(start + 306, "thinking", true, true) == 8);
    // Unsupported input must clear active interpolation even during a gesture.
    assert(face.Step(start + 307, "unsupported", true, true) == 0);
    assert(face.Step(start + 308, "angry", true, true) == 5);
    assert(face.Step(start + 309, "happy", true, false) == 5);
    assert(face.Step(start + 608, "happy", true, false) == 8);
    assert(face.Step(start + 609, "happy", true, false) == 0);
    assert(face.Step(start + 610, "happy", true, true) == 8);
    assert(face.Step(start + 611, "happy", true, false) == 0);
    assert(face.Step(start + 612, nullptr, true, true) == 0);
    assert(face.Step(start + 613, "sad", true, true) == 6);
}

// Compose the real status classifier and morph gate, as FaceTask does.
static void CheckStatusPriority(uint32_t start) {
    using namespace desk_robot;
    for (unsigned mask = 0; mask < 32; ++mask) {
        const bool fault = (mask & 1U) != 0;
        const bool dock = (mask & 2U) != 0;
        const bool privacy = (mask & 4U) != 0;
        const bool link_lost = (mask & 8U) != 0;
        const bool available = (mask & 16U) != 0;
        FaceMoodMorph face;
        assert(face.Step(start, "neutral", true, true) == 10);
        assert(face.Step(start + 1, "surprised", true, true) == 10);
        const auto status = SelectFaceStatus(fault, dock, privacy, link_lost);
        const bool priority_active = FaceStatusBlocksExpression(status);
        assert(priority_active == (fault || privacy));
        if (fault) {
            assert(status == (dock ? FaceStatus::kDockLock : FaceStatus::kBodyFault));
        }
        const auto aperture = face.Step(start + 151, "surprised",
                                        available && !priority_active, true);
        if (fault || privacy || !available) {
            assert(aperture == 0);
            assert(face.Step(start + 152, "happy", false, true) == 0);
            assert(face.Step(start + 153, "sad", true, true) == 6);
        } else {
            assert(aperture == 12);
        }
    }
}

// Exhaust every integer millisecond and supported directed mood pair.
static void CheckAllTransitions(uint32_t start) {
    const struct { const char* mood; uint8_t aperture; } moods[] = {
        {"happy", 8}, {"surprised", 14}, {"sleepy", 2}, {"neutral", 10},
        {"thinking", 9}, {"sad", 6}, {"angry", 5},
    };
    for (const auto& from : moods) {
        for (const auto& to : moods) {
            FaceMoodMorph face;
            assert(face.Step(start, from.mood, true, true) == from.aperture);
            assert(face.Step(start + 1, to.mood, true, true) == from.aperture);
            auto previous = from.aperture;
            for (uint32_t age = 0; age <= FaceMoodMorph::kDurationMs; ++age) {
                const auto value = face.Step(start + 1 + age, to.mood, true, true);
                assert(value >= std::min(from.aperture, to.aperture));
                assert(value <= std::max(from.aperture, to.aperture));
                assert(from.aperture <= to.aperture ? value >= previous : value <= previous);
                previous = value;
            }
            assert(previous == to.aperture);
            assert(face.Step(start + 301, to.mood, true, false) == 0);
        }
    }
}

int main() {
    CheckAllTransitions(0U);
    CheckAllTransitions(0xffffff00U);
    CheckAllTransitions(0xffffffffU);
    for (uint32_t start : {0U, 0xffffff00U, 0xffffffffU}) {
        CheckSuppression(start);
    }
    for (uint32_t start : {0U, 0xffffff00U}) {
        CheckStatusPriority(start);
        CheckGesturePriority(start);
        CheckRecovery(start, 150);   // brief cosmetic cue, recovery mid-morph
        CheckRecovery(start, 1600);  // held cosmetic cue, full recovery
    }
    for (uint32_t start : {0U, 0xffffff00U}) {
        FaceMoodMorph face;
        assert(face.Step(start, "happy", true) == 0);
        assert(face.Step(start + 100, "surprised", true) == 8);
        const auto intermediate = face.Step(start + 200, "surprised", true);
        assert(intermediate > 8 && intermediate < 14);
        const auto before = face.Step(start + 250, "surprised", true);
        assert(before == 11);
        assert(face.Step(start + 250, "sleepy", true) == before);
        const auto closing = face.Step(start + 350, "sleepy", true);
        assert(closing < before && closing > 2);
        assert(face.Step(start + 450, "sleepy", true) < closing);
        assert(face.Step(start + 550, "sleepy", true) == 0);
        assert(face.Step(start + 650, "sleepy", true) == 0);
        assert(face.Step(start + 700, "happy", true) == 2);
        // Fault/privacy/voice owner must cancel without waiting for easing.
        assert(face.Step(start + 701, "happy", false) == 0);
        assert(face.Step(start + 702, "happy", true) == 0);
        assert(face.Step(start + 703, "surprised", true) == 8);
        assert(face.Step(start + 704, "unsupported", true) == 0);
        assert(face.Step(start + 705, "sleepy", true) == 0);
    }
}
""")
    pie = [] if sys.platform == "darwin" else ["-fno-pie", "-no-pie"]
    env = dict(os.environ, UBSAN_OPTIONS="halt_on_error=1", ASAN_OPTIONS="halt_on_error=1")
    subprocess.run(
        [
            compiler, f"-std={standard}", "-Wall", "-Wextra", "-Wconversion", "-Werror",
            "-fsanitize=address,undefined", *pie, "-I", str(HEAD / "overlay"),
            str(source), "-o", str(binary),
        ],
        check=True, timeout=60, env=env,
    )
    subprocess.run([str(binary)], check=True, timeout=30, env=env)
