"""Native boundary checks for the nonactuating OLED gaze animator."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

OVERLAY = Path(__file__).resolve().parents[1] / "overlay"


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_face_eye_animator_boundaries(tmp_path, standard):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if not compiler:
        pytest.skip("Native C++ compiler unavailable")
    source = tmp_path / "eye.cc"
    binary = tmp_path / "eye"
    source.write_text(r"""
#include "face_eye_animator.hpp"
#include <cassert>
#include <initializer_list>
#include <limits>
using desk_robot::FaceEyeAnimator;
using desk_robot::face_eye_detail::EaseAxis;
using stackchan::behavior::Motion;

int main() {
    const uint32_t max = std::numeric_limits<uint32_t>::max();
    for (int from = -128; from <= 127; ++from) {
        for (int to = -128; to <= 127; ++to) {
            const auto a = static_cast<int8_t>(from);
            const auto b = static_cast<int8_t>(to);
            assert(EaseAxis(a, b, 0, 0) == b);
            assert(EaseAxis(a, b, max, max) == b);
            int previous = a;
            for (uint32_t i = 0; i <= 256; ++i) {
                const uint32_t age = static_cast<uint32_t>(
                    static_cast<uint64_t>(max) * i / 256U);
                const int value = EaseAxis(a, b, age, max);
                assert(from <= to ? (value >= previous && value <= to)
                                  : (value <= previous && value >= to));
                previous = value;
            }
            assert(previous == to);
        }
    }
    for (uint32_t start : {0U, max - 150U}) {
        FaceEyeAnimator eyes;
        eyes.Seed(0);
        const auto initial = eyes.Step(start, Motion::kNone, true);
        assert(!initial.visible && !initial.closed && initial.x == 0 && initial.y == 0);
        assert(initial.lid_height == 14 && initial.mouth_height == 0);
        assert(eyes.Step(start, Motion::kLookRight, true).x == 3);
        assert(eyes.Step(start + 100U, Motion::kLookLeft, true).x == 3);
        assert(eyes.Step(start + 200U, Motion::kLookLeft, true).x == 0);
        // A duplicate at the exact retarget boundary must not restart it.
        assert(eyes.Step(start + 300U, Motion::kLookLeft, true).x == -3);
        assert(eyes.Step(start + 900U, Motion::kLookLeft, true).x == -3);
        assert(eyes.Step(start + 1000U, Motion::kLookLeft, true).x == -2);
        assert(eyes.Step(start + 1100U, Motion::kNone, true).x == -1);
        assert(!eyes.Step(start + 1200U, Motion::kNone, true).visible);
        // A new command after expiration is still a fresh gesture.
        assert(eyes.Step(start + 1200U, Motion::kLookLeft, true).x == -3);
        assert(!eyes.Step(start + 1201U, Motion::kLookRight, true, true).visible);
        assert(!eyes.Step(start + 1202U, Motion::kNone, true).visible);
        assert(eyes.Step(start + 1203U, Motion::kNod, true).y == 3);
        assert(!eyes.Step(start + 1204U, Motion::kNone, false).visible);
        assert(!eyes.Step(start + 1205U, static_cast<Motion>(127), true).visible);
    }

    // ExpressionStyle bounds, clamping, blink cadence, gaze curiosity, and resting mood names.
    {
        using desk_robot::ClampExpressionStyle;
        using desk_robot::ExpressionRestingMoodName;
        using desk_robot::ExpressionStyle;
        using desk_robot::TryParseExpressionRestingMood;

        const ExpressionStyle low = ClampExpressionStyle({100U, 0U, 0U});
        assert(low.blink_cadence_ms == 1500U && low.gaze_curiosity_pct == 0U && low.resting_mood == 0U);
        const ExpressionStyle high = ClampExpressionStyle({60000U, 250U, 99U});
        assert(high.blink_cadence_ms == 12000U && high.gaze_curiosity_pct == 100U && high.resting_mood == 3U);

        assert(std::strcmp(ExpressionRestingMoodName(0U), "neutral") == 0);
        assert(std::strcmp(ExpressionRestingMoodName(1U), "happy") == 0);
        assert(std::strcmp(ExpressionRestingMoodName(2U), "thinking") == 0);
        assert(std::strcmp(ExpressionRestingMoodName(3U), "surprised") == 0);
        assert(std::strcmp(ExpressionRestingMoodName(9U), "neutral") == 0);

        uint8_t parsed = 99U;
        assert(TryParseExpressionRestingMood("thinking", parsed) && parsed == 2U);
        assert(!TryParseExpressionRestingMood("angry", parsed));
        assert(!TryParseExpressionRestingMood(nullptr, parsed));

        FaceEyeAnimator fast_eyes;
        fast_eyes.Seed(7U);
        fast_eyes.SetExpressionStyle({1500U, 0U, 1U});
        assert(fast_eyes.GetExpressionStyle().blink_cadence_ms == 1500U);
        // gaze_curiosity_pct == 0 suppresses spontaneous gaze shifts.
        assert(!fast_eyes.Step(0U, Motion::kLookLeft, true).visible);
        bool saw_fast_blink = false;
        for (uint32_t t = 100U; t <= 2200U; t += 100U) {
            if (fast_eyes.Step(t, Motion::kNone, true).closed) {
                saw_fast_blink = true;
                break;
            }
        }
        assert(saw_fast_blink);
    }
}
""")
    pie_flags = [] if sys.platform == "darwin" else ["-fno-pie", "-no-pie"]
    env = dict(os.environ, UBSAN_OPTIONS="halt_on_error=1", ASAN_OPTIONS="halt_on_error=1")
    subprocess.run(
        [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Werror",
         "-fsanitize=address,undefined", *pie_flags,
         "-I", str(OVERLAY), str(source), "-o", str(binary)],
        check=True, timeout=60, env=env,
    )
    subprocess.run([str(binary)], check=True, timeout=30, env=env)
