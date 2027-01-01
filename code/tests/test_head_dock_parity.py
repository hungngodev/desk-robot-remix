"""Exercise the head's actual AUX predicate on the Mac dock diagnostic fixture."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from desk_robot.aux import validate_aux
from test_dock_evidence import payload


@pytest.fixture(scope="module")
def head_aux(tmp_path_factory):
    # Same host-only extraction and sanitizers as test_aux_shunt_validation.py.
    root = Path(__file__).resolve().parents[1]
    bridge = (root / "firmware/head/overlay/robot_bridge.cc").read_text()
    start = bridge.index("bool AuxValid(cJSON* json)")
    predicate = bridge[start:bridge.index("\n}", start) + 2]
    directory = tmp_path_factory.mktemp("dock_aux")
    source = directory / "dock_aux.cc"
    source.write_text(
        "#include <cmath>\n#include <cstdio>\n#include <cJSON.h>\n" + predicate + """
int main(int argc, char** argv) {
    if (argc != 2) return 2;
    auto frame = cJSON_Parse(argv[1]);
    if (!frame) return 3;
    std::puts(AuxValid(frame) ? "accepted" : "rejected");
    cJSON_Delete(frame);
}
"""
    )
    flags = shlex.split(subprocess.check_output(
        ["pkg-config", "--cflags", "--libs", "libcjson"], text=True,
    ))
    binary = directory / "dock_aux"
    non_pie = ["-no-pie"] if sys.platform.startswith("linux") else []
    subprocess.run([
        "c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
        "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
        *non_pie, str(source), *flags, "-o", str(binary),
    ], check=True, timeout=60)
    return binary


@pytest.mark.parametrize(("power_good", "charging", "verified", "humidity"), [
    pytest.param(False, False, False, 4555, id="unpowered"),
    pytest.param(True, True, False, 4555, id="normal-signal"),
    pytest.param(False, True, False, 4555, id="contradictory-pins"),
    pytest.param(True, True, True, 4555, id="invalid-verification"),
    pytest.param(False, True, False, 10001, id="contradictory-invalid-humidity"),
    pytest.param(True, True, False, 10001, id="normal-invalid-humidity"),
])
def test_head_preserves_raw_dock_fault_for_diagnosis(
    head_aux, power_good, charging, verified, humidity,
):
    frame = payload()
    frame["climate"].update(valid=True, temp_centi=2150, rh_centi=humidity, seq=8, age_ms=40)
    frame["dock"].update(
        input_good=power_good, charge_indicated=charging, charging_verified=verified,
    )
    wire = dict(frame)
    del wire["robot_id"]  # Added by the head after AUX admission.
    admission = subprocess.check_output([str(head_aux), json.dumps(wire)], text=True, timeout=10)
    if verified or humidity > 10000:
        with pytest.raises(ValueError):
            validate_aux(frame, "robot-01")
        assert admission.strip() == "rejected"
    else:
        accepted = validate_aux(frame, "robot-01")
        assert accepted["dock"] == frame["dock"]
        assert accepted["climate"] == frame["climate"]
        assert admission.strip() == "accepted"
