"""Compile the consent-gated PCM window at integer and clock boundaries."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SENSE = Path(__file__).resolve().parents[1] / "sense"


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_sense_pcm_window_boundaries(tmp_path: Path, standard: str) -> None:
    compiler = shutil.which("c++")
    assert compiler is not None, "A native C++ compiler is required"
    source = tmp_path / "pcm_window_boundaries.cc"
    binary = tmp_path / "pcm_window_boundaries"
    source.write_text(r'''
#include "sense_pcm_window.h"
#include <array>
#include <cassert>
#include <limits>

using desk_robot::FreshBenchPcmConsent;
using desk_robot::SensePcmWindow;

int main() {
    constexpr auto max = std::numeric_limits<std::int64_t>::max();
    constexpr auto min = std::numeric_limits<std::int64_t>::min();
    constexpr std::int64_t rollover = (std::int64_t{1} << 32) * 1000;
    constexpr auto lifetime = FreshBenchPcmConsent::kLifetimeUs;
    FreshBenchPcmConsent consent;
    assert(!consent.Take(rollover));
    consent.Grant(min);
    assert(!consent.Take(rollover));
    consent.Grant(rollover - 1);
    assert(consent.Take(rollover));
    assert(!consent.Take(rollover));
    consent.Grant(max - lifetime);
    assert(consent.Take(max));
    consent.Grant(max - lifetime - 1);
    assert(!consent.Take(max));
    consent.Grant(max);
    assert(!consent.Take(min));
    assert(!consent.Take(max));
    consent.Grant(1);
    assert(!consent.Take(max));
    consent.Grant(1);
    consent.Revoke();
    assert(!consent.Take(1));

    constexpr std::int16_t guard = 12345;
    static std::array<std::int16_t, SensePcmWindow::kFrames * 2 + 2> storage;
    std::array<std::int16_t, 320> mic{}, ref{};
    mic.fill(INT16_MIN);
    ref.fill(INT16_MAX);
    auto* data = storage.data() + 1;
    SensePcmWindow window;
    const auto empty = window.take();
    assert(!empty.interleaved && empty.frames == 0);
    assert(empty.first_sample_us == 0 && empty.last_sample_us == 0);
    assert(!window.begin(data, min));
    assert(!window.begin(nullptr, 1));
    for (auto start : {rollover - 2000000, max - 4000000}) {
        storage.fill(guard);
        assert(window.begin(data, start));
        for (std::int64_t i = 1; i <= 200; ++i)
            window.offer(mic.data(), ref.data(), 320, start + i * 20000, true);
        assert(window.ready() && !window.failed());
        const auto result = window.take();
        assert(result.interleaved == data && result.frames == 64000);
        assert(result.first_sample_us == start);
        assert(result.last_sample_us == start + 4000000);
        assert(!window.occupied() && window.frames_received() == 0);
        assert(storage.front() == guard && storage.back() == guard);
        for (std::size_t i = 0; i < result.frames; ++i) {
            assert(data[2 * i] == INT16_MIN);
            assert(data[2 * i + 1] == INT16_MAX);
        }
    }
    for (auto count : {0U, 2049U, std::numeric_limits<std::uint32_t>::max()}) {
        storage.fill(guard);
        assert(window.begin(data, 1));
        window.offer(mic.data(), ref.data(), count, max, true);
        assert(window.failed() && !window.ready());
        assert(window.frames_received() == 0);
        assert(window.discard() == data);
        assert(std::all_of(storage.begin(), storage.end(),
                           [](std::int16_t s) { return s == guard; }));
    }
}
''')
    args = [compiler, f"-std={standard}", "-pedantic-errors", "-Wall", "-Wextra",
            "-Wconversion", "-Werror"]
    if sys.platform.startswith("linux"):
        args += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                 "-fno-omit-frame-pointer", "-no-pie"]
    args += ["-I", str(SENSE), str(source), "-o", str(binary)]
    subprocess.run(args, check=True, timeout=30)
    subprocess.run([str(binary)], check=True, timeout=10)
