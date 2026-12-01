"""Exhaustively exercise the cosmetic mouth range and timestamp boundaries."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SENSE = Path(__file__).resolve().parents[1] / "sense"


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_speech_envelope_boundaries(tmp_path, standard):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if not compiler:
        pytest.skip("Native C++ compiler unavailable")
    source = tmp_path / "envelope_boundaries.cc"
    binary = tmp_path / "envelope_boundaries"
    source.write_text(r'''
#include "face_speech_envelope.hpp"
#include <cassert>
#include <limits>
using namespace desk_robot;

int main() {
    SpeechLevelWindow window;
    const int max_samples = std::numeric_limits<int>::max();
    const uint64_t samples = static_cast<uint64_t>(max_samples);
    // The ESP timer is 64-bit microseconds, not a 32-bit millis counter.
    const int64_t rollover = (int64_t{1} << 32) * 1000;
    window.Publish(32767ULL * samples, max_samples, rollover - 100000);
    assert(window.Read(rollover).fresh);
    assert(window.Read(rollover).mean_abs == 32767);
    assert(window.Read(rollover + 100000).fresh);
    assert(!window.Read(rollover + 100001).fresh);
    window.Publish(32768ULL * samples, max_samples, rollover);
    assert(window.Read(rollover).mean_abs == 32768);
    window.Publish(std::numeric_limits<uint64_t>::max(), max_samples, rollover + 1);
    assert(window.Read(rollover + 1).mean_abs == 32768);
    window.Publish(1, std::numeric_limits<int>::min(), rollover + 2);
    assert(window.Read(rollover + 2).mean_abs == 32768);
    window.Publish(samples - 1, max_samples, rollover + 3);
    assert(window.Read(rollover + 3).fresh);
    assert(window.Read(rollover + 3).mean_abs == 0);
    window.Reset();
    assert(!window.Read(rollover + 3).fresh);

    // Approach every representable amplitude from both extreme heights.
    // Check direction, slew, convergence and monotonic steady-state height.
    int last_target = 1;
    for (uint32_t amplitude = 0; amplitude <= UINT16_MAX; ++amplitude) {
        const SpeechLevel level{static_cast<uint16_t>(amplitude), true};
        FaceMouthAnimator rising, falling;
        for (int tick = 0; tick < 3; ++tick) falling.Step({8192, true}, true);
        int low = 1;
        int high = 7;
        for (int tick = 0; tick < 3; ++tick) {
            const int next_low = rising.Step(level, true);
            const int next_high = falling.Step(level, true);
            assert(next_low >= low && next_low <= low + 2);
            assert(next_high <= high && next_high >= high - 2);
            assert(next_low >= 1 && next_high <= 7 && next_low <= next_high);
            low = next_low;
            high = next_high;
        }
        assert(low == high && low >= last_target);
        assert(rising.Step(level, true) == low);
        assert(falling.Step(level, true) == high);
        if (amplitude <= 256) assert(low == 1);
        if (amplitude >= 8192) assert(low == 7);
        last_target = low;
        assert(rising.Step(level, false) == 0);
        assert(rising.Step({8192, true}, true) == 3);
        assert(falling.Step({}, true) == 1);
        assert(falling.Step({8192, true}, true) == 3);
    }
}
''')
    flags = [] if sys.platform == "darwin" else ["-fno-pie", "-no-pie"]
    env = dict(os.environ, ASAN_OPTIONS="halt_on_error=1", UBSAN_OPTIONS="halt_on_error=1")
    subprocess.run(
        [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Wconversion", "-Werror",
         "-fsanitize=address,undefined", *flags, "-I", str(SENSE), str(source),
         "-o", str(binary)], check=True, timeout=60, env=env,
    )
    subprocess.run([str(binary)], check=True, timeout=30, env=env)
