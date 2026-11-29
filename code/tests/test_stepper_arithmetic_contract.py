"""Keep slow step deadlines representable if scheduler tuning changes."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

DRIVE = Path(__file__).resolve().parents[1] / "firmware/body/lib/StepperDrive"


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_stepper_slow_period_cannot_wrap_to_early_step(tmp_path, standard):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        pytest.skip("C++ compiler required")
    # Exercise a slower hypothetical ramp without changing production tuning.
    # A reversal can leave a one-microstep/s residual after a delayed poll.
    header = (DRIVE / "StepperDrive.h").read_text(encoding="utf-8")
    anchor = "kStepperAccelerationHalfStepsPerSecondSquared = 320;"
    assert header.count(anchor) == 1
    (tmp_path / "StepperDrive.h").write_text(
        header.replace(anchor, "kStepperAccelerationHalfStepsPerSecondSquared = 1;"),
        encoding="utf-8",
    )
    source = tmp_path / "StepperDrive.cpp"
    shutil.copyfile(DRIVE / source.name, source)
    probe = tmp_path / "probe.cpp"
    probe.write_text(
        r'''
#include "StepperDrive.h"
#include <cassert>
#include <cstdint>
int main() {
    for (int direction = -1; direction <= 1; direction += 2) {
        desk_robot::StepperDrive drive;
        assert(drive.update(0, direction, true) == 1);
        assert(drive.update(1, direction, true) == 1);
        assert(drive.update(20001, direction, true) == 1);
        // The new rate is one microstep/s, so the rounded period is 10^12 us.
        // A 32-bit cast truncates it to 3567587328 us and permits an early step.
        assert(drive.update(3600000000U, -direction, true) == 1);
        assert(drive.update(3600000000U, 0, true) == 0);
    }
}
''',
        encoding="utf-8",
    )
    binary = tmp_path / "probe"
    # Avoid ASan shadow mapping collisions with PIE on Linux hosts.
    platform_flags = ["-fno-pie", "-no-pie"] if sys.platform == "linux" else []
    subprocess.run(
        [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Wconversion",
         "-Werror", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
         *platform_flags, str(source), str(probe), "-o", str(binary)],
        check=True, timeout=30,
    )
    subprocess.run([str(binary)], check=True, timeout=10)


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
@pytest.mark.parametrize("acceleration", [200000, 214749])
def test_stepper_fast_ramp_saturates_before_narrowing(tmp_path, standard, acceleration):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        pytest.skip("C++ compiler required")
    header = (DRIVE / "StepperDrive.h").read_text(encoding="utf-8")
    anchor = "kStepperAccelerationHalfStepsPerSecondSquared = 320;"
    assert header.count(anchor) == 1
    (tmp_path / "StepperDrive.h").write_text(
        header.replace(anchor, f"kStepperAccelerationHalfStepsPerSecondSquared = {acceleration};"),
        encoding="utf-8",
    )
    source = tmp_path / "StepperDrive.cpp"
    shutil.copyfile(DRIVE / source.name, source)
    probe = tmp_path / "probe.cpp"
    probe.write_text(
        r'''
#include "StepperDrive.h"
#include <cassert>
#include <cstdint>
int main() {
    for (int direction = -1; direction <= 1; direction += 2) {
        desk_robot::StepperDrive drive;
        const std::uint32_t start = UINT32_MAX - 10000U;
        assert(drive.update(start, direction * 40, true) == 1);
        const auto first = drive.update(start + 20000U, direction * 40, true);
        assert(first == (direction > 0 ? 3 : 9));
        assert(drive.rate_milli_steps_per_second() == direction * 160000);
        assert(drive.update(start + 40000U, -direction * 40, true) == first);
        assert(drive.rate_milli_steps_per_second() == 0);
        assert(drive.update(start + 60000U, -direction * 40, true) == 1);
        assert(drive.rate_milli_steps_per_second() == -direction * 160000);
        assert(drive.update(start + 60000U, direction * 40, false) == 0);
    }
}
''',
        encoding="utf-8",
    )
    binary = tmp_path / "probe"
    platform_flags = ["-fno-pie", "-no-pie"] if sys.platform == "linux" else []
    subprocess.run(
        [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Wconversion",
         "-Werror", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
         *platform_flags, str(source), str(probe), "-o", str(binary)],
        check=True, timeout=30,
    )
    subprocess.run([str(binary)], check=True, timeout=10)
