"""Executable parity for WROOM range limits and Mac optical wire evidence.

Distances are not transmitted in the optics object. A rejected raw distance
(including 8190) must instead clear its valid bit; raw quality remains diagnostic.
The 200 ms critical optical ceiling is not a measured corner revisit latency.
"""

import shutil
import subprocess
from pathlib import Path

import pytest
from desk_robot.tof_optics import validate_optics
from desk_robot.virtual_desk import VirtualDeskHead, VirtualDeskWorld

BODY = Path(__file__).resolve().parents[1] / "firmware/body"

PROBE = r'''
#include "lib/TofBus/TofResult.h"
#include "lib/TofBus/RangeScanOrder.h"
#include "lib/BodyControl/RangeSampleClock.h"
#include "lib/CliffGuard/CliffGuard.h"
#include <iostream>

// Admission is a scheduler heuristic; it is not a physical latency bound.
static bool check_scan_admission() {
  using desk_robot::RangeScanOrder;
  for (std::uint32_t start : {0U, 0xfffffff0U}) {
    for (unsigned elapsed : {99U, 100U}) {
      RangeScanOrder scan(true);
      for (unsigned lane = 0; lane < 5; ++lane) {
        if (scan.next(start + lane) != lane) return false;
      }
      if (scan.next(start + elapsed) != (elapsed < 100U ? 5U : 0U)) return false;
    }
    for (unsigned expiry = 30; expiry <= 200; ++expiry) {
      for (unsigned elapsed : {expiry / 2U - 1U, expiry / 2U}) {
        RangeScanOrder scan(true);
        for (unsigned lane = 0; lane < 5; ++lane) {
          if (scan.next(start + lane, expiry) != lane) return false;
        }
        if (scan.next(start + elapsed, expiry) != (elapsed < expiry / 2U ? 5U : 0U))
          return false;
      }
    }
  }
  return true;
}

// After a failed critical selection, prioritize two full critical recovery
// sweeps without optional lanes, then preserve the paused side rotation.
static bool check_fault_rotation() {
  desk_robot::RangeScanOrder scan(true);
  for (unsigned lane = 0; lane < 5; ++lane) {
    if (scan.next(lane * 10U) != lane) return false;
  }
  if (scan.next(60) != 5 || scan.next(61) != 0) return false;
  scan.transport_fault();
  for (unsigned now = 70; now < 80; ++now) {
    const auto lane = scan.next(now);
    if (lane >= 5) return false;
    scan.transport_succeeded(lane);
  }
  if (scan.degraded() || scan.next(80) != 6) return false;
  for (unsigned now = 81; now < 86; ++now) {
    if (scan.next(now) != now - 81U) return false;
  }
  if (scan.next(86) != 7) return false;
  for (unsigned now = 87; now < 92; ++now) {
    if (scan.next(now) != now - 87U) return false;
  }
  return scan.next(92) == 5;
}

int main() {
  using namespace desk_robot;
  if (!check_scan_admission()) return 4;
  if (!check_fault_rotation()) return 5;
  for (unsigned mm : {0U, 29U, 30U, 31U, 35U, 39U, 40U, 1299U, 1300U, 1301U, 8190U, 65535U}) {
    CliffConfig config{};
    config.calibrated = true;
    config.freshness_ms = 200;
    for (auto& floor : config.floor) floor = {static_cast<std::uint16_t>(mm),
                                            static_cast<std::uint16_t>(mm)};
    config.front_obstacle_mm = 30;
    config.front_max_mm = 1300;
    if (CliffGuard::valid_config(config) != (mm >= 30 && mm <= 1300)) return 1;
    // Virtual fixture only. A valid optical return can still violate its clearance limits.
    for (auto& floor : config.floor) floor = {31, 39};
    for (unsigned signal : {31U, 32U, 33U}) {
      std::uint8_t raw[12]{};
      raw[7] = static_cast<std::uint8_t>(signal);
      raw[10] = static_cast<std::uint8_t>(mm >> 8);
      raw[11] = static_cast<std::uint8_t>(mm);
      for (unsigned status : {10U, 11U}) {
        raw[0] = status << 3;
        const auto decoded = decode_tof_result(raw);
        if (decoded.distance_mm != mm || decoded.signal_97 != signal ||
            decoded.accepted != (mm >= 30 && mm <= 1300 && signal >= 32 && status == 11)) return 2;
        for (unsigned lane = 0; lane < 8; ++lane) {
          CliffGuard guard;
          if (!guard.configure(config)) return 6;
          if (lane < 5) guard.sample(lane, decoded.distance_mm, decoded.accepted, 0);
          for (unsigned age : {0U, 199U, 200U, 350U, 351U}) {
            const bool fresh = !range_sample_expired(true, lane < 5, age, 0);
            if (fresh != (lane < 5 ? age < 200 : age <= 350)) return 3;
            const bool optical = decoded.accepted && fresh;
            const bool range = lane < 5 ? guard.diagnostic(lane, age).valid : optical;
            std::cout << mm << ' ' << signal << ' ' << lane << ' ' << age << ' '
                      << status << ' ' << optical << ' ' << range << '\n';
          }
        }
      }
    }
  }
}
'''


async def test_wroom_optical_wire_boundaries(tmp_path):
    compiler = shutil.which("g++")
    if compiler is None:
        pytest.skip("g++ required for executable WROOM wire parity")
    source = tmp_path / "tof_wire_probe.cpp"
    source.write_text(PROBE, encoding="utf-8")
    executable = tmp_path / "tof_wire_probe"
    subprocess.run(
        [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", str(BODY),
         str(source), str(BODY / "lib/CliffGuard/CliffGuard.cpp"), "-o", str(executable)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    result = subprocess.run(
        [str(executable)], check=True, capture_output=True, text=True, timeout=30,
    )
    rows = result.stdout.splitlines()
    assert len(rows) == 12 * 3 * 2 * 8 * 5
    for row in rows:
        mm, signal, lane, age, status, accepted, range_valid = map(int, row.split())
        mask = 1 << lane
        world = VirtualDeskWorld()
        head = VirtualDeskHead("robot-01", world)
        world.replay_tof(lane, mm=mm, signal_97=signal, range_status=status)
        world.step(age)
        observed = (await head.optics_status())["optics"]
        assert observed["signal_97"][lane] == signal
        assert observed["age_ms"][lane] == age
        assert bool(observed["valid_mask"] & mask) == accepted, row
        assert bool(observed["host_valid_mask"] & mask) == accepted, row
        group = (await head.status())["ranges" if lane < 5 else "side_ranges"]
        offset = lane if lane < 5 else lane - 5
        assert group["age_ms"][offset] == age and group["mm"][offset] == mm
        assert bool(group["valid_mask"] & (1 << offset)) == range_valid, row
        if status != 11:
            continue  # The diagnostic payload cannot reconstruct chip range status.
        optics = {
            "ambient_97": [0] * 8, "signal_97": [0] * 8, "age_ms": [0] * 8,
            "present_mask": mask, "valid_mask": mask if accepted else 0,
            "physical_qualified": False, "motor_authorized": False,
        }
        optics["signal_97"][lane] = signal
        optics["age_ms"][lane] = age
        data = {"robot_id": "robot-01", "optics": optics}
        decoded = validate_optics(data, "robot-01")["optics"]
        assert decoded["valid_mask"] == optics["valid_mask"]
        assert decoded["motor_authorized"] is False
        assert decoded["signal_97"][lane] == signal
        # Distance cannot be reconstructed from optical quality. Compare a
        # claimed-valid bit only for an otherwise in-range firmware result.
        if 30 <= mm <= 1300:
            optics["valid_mask"] = mask
            if accepted:
                assert validate_optics(data, "robot-01")["optics"]["valid_mask"] == mask
            else:
                with pytest.raises(ValueError):
                    validate_optics(data, "robot-01")


def test_tof_wire_budget_nonwrapping_compile_contract(tmp_path):
    """TofWireLimits.h computes budgets in uint64_t and rejects zero counts."""
    compiler = shutil.which("g++")
    if compiler is None:
        pytest.skip("g++ required for ToF budget compile contract")
    limits_path = BODY / "include/TofWireLimits.h"
    limits_text = limits_path.read_text(encoding="utf-8")
    assert "static_cast<std::uint64_t>(kTofMaxPollWireCalls)" in limits_text
    assert "static_assert(kTofMaxPollWireCalls > 0U && kTofMaxRecoveryWireCalls > 0U" in limits_text
    probe = tmp_path / "limits_probe.cpp"
    probe.write_text(
        '#include "include/TofWireLimits.h"\n'
        "int main() { return desk_robot::kTofPollAndRecoveryBudgetWideMs == 153ULL ? 0 : 1; }\n",
        encoding="utf-8",
    )
    for std in ("c++11", "c++17"):
        out = tmp_path / f"limits_{std}"
        subprocess.run(
            [compiler, f"-std={std}", "-Wall", "-Wextra", "-Wpedantic", "-Werror",
             "-I", str(BODY), str(probe), "-o", str(out)],
            check=True, capture_output=True, text=True, timeout=30,
        )
        subprocess.run([str(out)], check=True, timeout=15)
    for bad_define in ("2147483657ULL", "0ULL"):
        mutated = limits_text.replace(
            "kTofMaxPollWireCalls = 11U;", f"kTofMaxPollWireCalls = {bad_define};"
        )
        inc = tmp_path / f"bad_{bad_define}"
        inc.mkdir(exist_ok=True)
        (inc / "TofWireLimits.h").write_text(mutated, encoding="utf-8")
        bad_probe = inc / "probe.cpp"
        bad_probe.write_text(
            '#include "TofWireLimits.h"\nint main() { return 0; }\n',
            encoding="utf-8",
        )
        res = subprocess.run(
            [compiler, "-std=c++17", "-I", str(inc), str(bad_probe), "-o", str(inc / "out")],
            capture_output=True, text=True, timeout=30,
        )
        assert res.returncode != 0
