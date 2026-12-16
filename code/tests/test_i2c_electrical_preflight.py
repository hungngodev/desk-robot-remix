"""Electrical lane and pullup laws, source matched to actual WROOM topology."""
import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "scripts/i2c_electrical_preflight.py"
spec = importlib.util.spec_from_file_location("i2c_electrical_preflight", SRC)
assert spec and spec.loader
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def segment(upstream_pullups=(4700, 4700), downstream_pullups=(4700,),
            cap_up_pf=40, cap_down_pf=80, pullup_v=3.3):
    return ({
        k: {"pullup_v": 3.3, "pullup_ohms": list(upstream_pullups),
            "cap_pf": cap_up_pf}
        for k in ("sda", "scl")
    }, {
        k: {"pullup_v": pullup_v,
            "pullup_ohms": list(downstream_pullups), "cap_pf": cap_down_pf}
        for k in ("sda", "scl")
    })


def test_all_sixteen_visited_and_no_unverified_lane_is_a_purchase_pass():
    report = tool.audit()
    assert report["device_source_lanes"] == 16
    assert report["all_16_lanes_evaluated"]
    assert not report["all_16_lanes_paper_pass"]
    assert not report["all_16_lanes_physically_qualified"]
    assert not report["entire_five_robot_order_electrically_approved"]
    assert [x["branch"] for x in report["lanes"]] == [
        f"0x{mux:02X}:{channel}" for mux in (0x70, 0x71)
        for channel in range(8)]
    assert all(x["status"] == "HOLD_MISSING_ELECTRICAL_VALUES"
               for x in report["lanes"])


def test_each_source_lane_proves_no_i2c_address_conflict_within_one_channel():
    lanes = tool.topology()
    assert all(len({d["address"] for d in lane["devices"]})
               == len(lane["devices"]) for lane in lanes)
    assert [d["address"] for d in lanes[0]["devices"]] == [0x29]
    # Duplicate AS5600 0x36 devices across isolated branches ARE allowed.
    assert [lanes[9]["devices"][1]["address"],
            lanes[12]["devices"][1]["address"],
            lanes[14]["devices"][0]["address"],
            lanes[15]["devices"][0]["address"]] == [0x36] * 4
    assert {0x36} <= {d["address"] for lane in lanes
                      for d in lane["devices"]}


def test_three_4k7_pullups_across_live_bus_have_valid_fast_mode_window():
    upstream, downstream = segment()
    report = tool.screen_selected_segment(upstream, downstream)
    assert report["selected_branch_paper_pass"]
    assert report["lines"]["sda"]["combined_ohms"] == pytest.approx(1566.667, abs=.001)
    assert report["lines"]["sda"]["estimated_rise_ns"] == pytest.approx(159.2924, abs=.01)
    assert report["lines"]["sda"]["estimated_sink_ma"] == pytest.approx(1.851, abs=.01)
    assert not report["qualified_hardware"]


def test_parallel_banked_breakout_pullups_cause_excess_sink_current():
    upstream, downstream = segment(upstream_pullups=(4700, 4700, 4700, 4700),
                                   downstream_pullups=(4700,))
    report = tool.screen_selected_segment(upstream, downstream)
    assert report["lines"]["sda"]["combined_ohms"] == pytest.approx(940)
    assert report["lines"]["sda"]["estimated_sink_ma"] > 3
    assert not report["selected_branch_paper_pass"]


@pytest.mark.parametrize("line", ["sda", "scl"])
@pytest.mark.parametrize("voltage, expected_ma, passes", [
    (3.26, 2.989690722, True),
    (3.3, 2.989690722, True),
    (3.34, 3.010309278, False),
])
def test_pullup_voltage_tolerance_does_not_hide_excess_sink_current(
        line, voltage, expected_ma, passes):
    upstream, downstream = segment(
        upstream_pullups=(1940,), downstream_pullups=(1940,))
    downstream[line]["pullup_v"] = voltage
    report = tool.screen_selected_segment(upstream, downstream)
    assert report["lines"][line]["estimated_sink_ma"] == pytest.approx(
        expected_ma, abs=.001)
    assert report["selected_branch_paper_pass"] is passes
    assert not report["qualified_hardware"]


def test_four_k_seven_single_pullup_can_be_too_weak_for_400khz_rise():
    upstream, downstream = segment(upstream_pullups=(4700,),
                                   downstream_pullups=(), cap_down_pf=80)
    assert not tool.screen_selected_segment(upstream, downstream)[
        "selected_branch_paper_pass"]


def test_high_capacitance_fails_fast_mode_even_with_reasonable_resistors():
    upstream, downstream = segment(cap_up_pf=70, cap_down_pf=230)
    report = tool.screen_selected_segment(upstream, downstream)
    assert report["lines"]["sda"]["estimated_rise_ns"] > 300
    assert not report["selected_branch_paper_pass"]


def test_one_carrier_pulled_up_to_5v_fails_not_translated_by_assumption():
    upstream, downstream = segment(pullup_v=5.0)
    with pytest.raises(ValueError, match="not 3.3V"):
        tool.screen_selected_segment(upstream, downstream)


@pytest.mark.parametrize("line", ["sda", "scl"])
@pytest.mark.parametrize("owner", [0, 1])
@pytest.mark.parametrize("bad_rail", [tool.PULLUP_MIN_V, None, True])
def test_parallel_rail_must_agree_with_resistor_record(line, owner, bad_rail):
    segments = segment()
    expected = tool.screen_selected_segment(*segments)
    part = segments[owner][line]
    resistors = part["pullup_ohms"]
    resistors[-1] = {"ohms": resistors[-1], "pullup_v": part["pullup_v"]}
    part["pullup_rails_v"] = [part["pullup_v"]] * len(resistors)
    assert tool.screen_selected_segment(*segments) == expected

    part["pullup_rails_v"][-1] = bad_rail
    with pytest.raises(ValueError, match="pullup_rails_v"):
        tool.screen_selected_segment(*segments)


def test_measured_unsafe_rise_and_voltage_low_override_paper_rc_pass():
    upstream, downstream = segment()
    downstream["sda"]["measured_rise_ns"] = 540
    assert not tool.screen_selected_segment(upstream, downstream)[
        "selected_branch_paper_pass"]
    downstream["sda"]["measured_rise_ns"] = 180
    downstream["sda"]["measured_low_v"] = 0.45
    assert not tool.screen_selected_segment(upstream, downstream)[
        "selected_branch_paper_pass"]


@pytest.mark.parametrize("value", [True, "4700", 0, -1, float("nan"),
                                   float("inf"), 10**1000])
def test_invalid_pullup_and_capacitance_inputs_rejected(value):
    upstream, downstream = segment()
    downstream["sda"]["pullup_ohms"] = [value]
    with pytest.raises(ValueError):
        tool.screen_selected_segment(upstream, downstream)
    upstream, downstream = segment()
    downstream["sda"]["cap_pf"] = value
    with pytest.raises(ValueError):
        tool.screen_selected_segment(upstream, downstream)


@pytest.mark.parametrize("ohms", [1e-320, 1e308])
def test_pathological_parallel_resistors_fail_closed_without_division_crashes(ohms):
    upstream, downstream = segment()
    downstream["sda"]["pullup_ohms"] = [ohms]
    if ohms < 1:
        with pytest.raises(ValueError, match="pullup network"):
            tool.screen_selected_segment(upstream, downstream)
    else:
        report = tool.screen_selected_segment(upstream, downstream)
        assert report["selected_branch_paper_pass"]
        assert report["lines"]["sda"]["installed_pullups"] == 3


@pytest.mark.parametrize("reading", [True, "0.3", -0.1, float("nan"),
                                     float("inf"), 10**1000])
def test_malformed_measured_low_level_cannot_crash_safety_review(reading):
    upstream, downstream = segment()
    downstream["scl"]["measured_low_v"] = reading
    with pytest.raises(ValueError, match="measured_low_v invalid"):
        tool.screen_selected_segment(upstream, downstream)


def test_lane_mutations_fail_before_part_selection():
    import json
    plan = json.loads(tool.PLAN.read_text())
    bad = copy.deepcopy(plan)
    bad["bus"]["mux_extras"]["channels"][1]["devices"][1]["address"] = 0x39
    with pytest.raises(ValueError, match="Address conflict"):
        tool.topology(bad)
    bad = copy.deepcopy(plan)
    bad["bus"]["mux_extras"]["address"] = 0x70
    with pytest.raises(ValueError, match="Incorrect mux address"):
        tool.topology(bad)
    bad = copy.deepcopy(plan)
    bad["bus"]["mux_extras"]["channels"].pop()
    with pytest.raises(ValueError, match="All eight lanes"):
        tool.topology(bad)
    bad = copy.deepcopy(plan)
    bad["range_breakout_power_contract"]["module_vin_v"] = 5.0
    with pytest.raises(ValueError, match="3.3V sensor bus"):
        tool.topology(bad)


def test_both_muxes_need_every_lane_qualified_even_if_15_pass():
    up, down = segment()
    upstream = {"sda": up["sda"], "scl": up["scl"]}
    branches = {
        f"0x{mux:02X}:{n}": down for mux in (0x70, 0x71)
        for n in range(8)
    }
    completed = tool.audit({"upstream": upstream, "branches": branches})
    assert completed["all_16_lanes_paper_pass"]
    assert not completed["entire_five_robot_order_electrically_approved"]
    del branches["0x71:7"]
    incomplete = tool.audit({"upstream": upstream, "branches": branches})
    assert not incomplete["all_16_lanes_paper_pass"]
    assert incomplete["lanes"][-1]["status"] == "HOLD_MISSING_ELECTRICAL_VALUES"


@pytest.mark.parametrize("body", [
    '{"upstream":{"sda":{"pullup_v":5.0,"pullup_v":3.3}},"branches":{}}',
    '{"upstream":{},"branches":{"0x70:0":{},"0x70:0":{}}}',
    '{"upstream":{},"branches":{},"upstream":{}}',
])
def test_cli_rejects_ambiguous_electrical_measurement(tmp_path, body):
    evidence = tmp_path / "contradictory-i2c.json"
    evidence.write_text(body, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SRC), "--evidence", str(evidence)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert "Duplicate I2C electrical evidence key" in result.stderr
    assert '"all_16_lanes_paper_pass": true' not in result.stdout


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_cli_rejects_nonfinite_electrical_json_constants(tmp_path, constant):
    evidence = tmp_path / "nonfinite-i2c.json"
    evidence.write_text(
        '{"upstream":{},"branches":{},"spurious":' + constant + '}',
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, str(SRC), "--evidence", str(evidence)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert "Nonfinite I2C electrical evidence constant" in result.stderr


def test_cli_valid_unqualified_electrical_json_remains_on_hold(tmp_path):
    evidence = tmp_path / "unqualified-i2c.json"
    evidence.write_text('{"upstream":{},"branches":{}}', encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SRC), "--evidence", str(evidence)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["all_16_lanes_evaluated"]
    assert not report["all_16_lanes_paper_pass"]
    assert not report["all_16_lanes_physically_qualified"]


@pytest.mark.parametrize("line", ["sda", "scl"])
@pytest.mark.parametrize("upstream_pullups", [[], [10000]])
def test_selected_pullups_cannot_mask_invalid_unselected_upstream(line, upstream_pullups):
    upstream, downstream = segment(downstream_pullups=(2200,))
    upstream[line]["pullup_ohms"] = upstream_pullups
    report = tool.screen_selected_segment(upstream, downstream)
    assert report["lines"][line]["estimated_rise_ns"] < 300
    assert report["lines"][line]["estimated_sink_ma"] <= 3
    assert not report["selected_branch_paper_pass"]


@pytest.mark.parametrize("line", ["sda", "scl"])
def test_selected_lane_requires_its_own_pullups(line):
    upstream, downstream = segment()
    downstream[line]["pullup_ohms"] = []
    report = tool.screen_selected_segment(upstream, downstream)
    assert report["lines"][line]["estimated_rise_ns"] < 300
    assert not report["selected_branch_paper_pass"]


def test_valid_selected_and_unselected_bus():
    upstream, downstream = segment()
    assert tool.screen_selected_segment(upstream, downstream)["selected_branch_paper_pass"]


def test_strapped_mpu_address_and_selected_branch_conflict():
    plan = json.loads(tool.PLAN.read_text())
    plan["bus"]["upstream"][0]["address"] = 0x69
    assert len(tool.topology(plan)) == 16
    plan["bus"]["mux_extras"]["channels"][2]["devices"][0]["address"] = 0x69
    with pytest.raises(ValueError, match="conflicts with upstream"):
        tool.topology(plan)


@pytest.mark.parametrize("address", [0x01, 0x07, 0x78, 0x7F])
def test_reserved_downstream_addresses_rejected(address):
    plan = json.loads(tool.PLAN.read_text())
    plan["bus"]["mux_extras"]["channels"][2]["devices"][0]["address"] = address
    with pytest.raises(ValueError, match="Invalid downstream I2C address"):
        tool.topology(plan)


def test_topology_rejects_swapped_identity_and_noninteger_mux_address():
    plan = json.loads(tool.PLAN.read_text())
    bad = copy.deepcopy(plan)
    bad["bus"]["upstream"][0]["device"] = "TCA9548A ranges"
    with pytest.raises(ValueError, match="upstream"):
        tool.topology(bad)
    bad = copy.deepcopy(plan)
    bad["bus"]["mux_extras"]["address"] = 113.0
    with pytest.raises(ValueError, match="Incorrect mux address"):
        tool.topology(bad)
    bad = copy.deepcopy(plan)
    bad["bus"]["mux_ranges"]["channels"][0]["devices"][0]["name"] = "VL53L4CD"
    with pytest.raises(ValueError, match="Range lane must contain"):
        tool.topology(bad)


@pytest.mark.parametrize("evidence", [False, [], "", 0])
def test_falsy_nonmapping_evidence_is_not_silently_absent(evidence):
    with pytest.raises(ValueError, match="Evidence must map"):
        tool.audit(evidence)


def test_explicit_null_evidence_file_is_invalid(tmp_path):
    evidence = tmp_path / "null-evidence.json"
    evidence.write_text("null", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SRC), "--evidence", str(evidence)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert "Evidence must map physical circuits" in result.stderr


@pytest.mark.parametrize("line", ["sda", "scl"])
@pytest.mark.parametrize("owner", [0, 1])
@pytest.mark.parametrize("rise_ns, passes", [(19.999, False), (20, True),
                                             (300, True), (300.001, False)])
def test_measured_rise_requires_fast_mode_window(line, owner, rise_ns, passes):
    segments = segment()
    segments[owner][line]["measured_rise_ns"] = rise_ns
    report = tool.screen_selected_segment(*segments)
    assert report["lines"][line]["paper_electrical_pass"] is passes
    assert report["selected_branch_paper_pass"] is passes
    assert not report["qualified_hardware"]


@pytest.mark.parametrize("line", ["sda", "scl"])
def test_upstream_only_too_fast_not_masked_by_selected_capacitance(line):
    upstream, downstream = segment()
    upstream[line]["cap_pf"] = 5
    report = tool.screen_selected_segment(upstream, downstream)
    assert report["lines"][line]["upstream_only_estimated_rise_ns"] < 20
    assert 20 <= report["lines"][line]["estimated_rise_ns"] <= 300
    assert not report["lines"][line]["upstream_only_paper_pass"]
    assert not report["selected_branch_paper_pass"]


@pytest.mark.parametrize("line", ["sda", "scl"])
def test_selected_estimated_rise_below_minimum(line):
    upstream, downstream = segment()
    upstream[line]["cap_pf"] = 12
    downstream[line]["cap_pf"] = 1
    report = tool.screen_selected_segment(upstream, downstream)
    assert report["lines"][line]["upstream_only_paper_pass"]
    assert report["lines"][line]["estimated_rise_ns"] < 20
    assert report["lines"][line]["estimated_sink_ma"] <= 3
    assert not report["selected_branch_paper_pass"]

@pytest.mark.parametrize("line", ["sda", "scl"])
@pytest.mark.parametrize("owner", [0, 1])
@pytest.mark.parametrize("voltage, accepted", [
    (3.2499999999999996, False), (3.25, True), (3.3, True),
    (3.35, True), (3.3500000000000005, False), (5.0, False),
])
def test_inclusive_pullup_voltage_bounds(line, owner, voltage, accepted):
    segments = segment()
    segments[owner][line]["pullup_v"] = voltage
    if not accepted:
        with pytest.raises(ValueError, match="pullup not 3.3V"):
            tool.screen_selected_segment(*segments)
        return
    report = tool.screen_selected_segment(*segments)
    assert report["selected_branch_paper_pass"]
    assert not report["qualified_hardware"]


@pytest.mark.parametrize("line", ["sda", "scl"])
@pytest.mark.parametrize("resistance, passes", [
    (2899.9999999999995, False),
    (2899.9, False),
    (2900.0, True),
    (2900.0000000000005, True),
])
def test_sink_budget_exact_boundary(line, resistance, passes):
    upstream, downstream = segment(
        upstream_pullups=(2900, 2900), downstream_pullups=(2900,))
    downstream[line]["pullup_ohms"] = [resistance]
    report = tool.screen_selected_segment(upstream, downstream)
    assert report["lines"][line]["paper_electrical_pass"] is passes
    assert report["selected_branch_paper_pass"] is passes
    assert report["lines"][line]["estimated_sink_ma"] == 3.0
    assert report["lines"][line]["sink_budget_pass"] is passes
    assert not report["qualified_hardware"]


@pytest.mark.parametrize("line", ["sda", "scl"])
@pytest.mark.parametrize("upstream_resistor, passes", [
    (2899.9, False), (2900, True), (2900.1, True),
])
def test_upstream_only_sink_budget(line, upstream_resistor, passes):
    upstream, downstream = segment(
        upstream_pullups=(2900, 2900, 2900), downstream_pullups=(4700,))
    upstream[line]["pullup_ohms"][-1] = upstream_resistor
    report = tool.screen_selected_segment(upstream, downstream)
    assert report["lines"][line]["upstream_only_paper_pass"] is passes
    assert report["lines"][line]["upstream_only_sink_budget_pass"] is passes
    assert report["lines"][line]["upstream_only_estimated_sink_ma"] == 3.0
    assert not report["selected_branch_paper_pass"]
    assert not report["qualified_hardware"]


_CLOCK_BODY = 'wire_.begin(sda, scl, 400000);'
_CLOCK_HEAD = 'io_config.scl_speed_hz = 400000;'


def test_fixed_clock_contract():
    tool.validate_clock_sources(
        _CLOCK_BODY, _CLOCK_HEAD, {'accessory': '// Wire.setClock(100000);'})


@pytest.mark.parametrize('body, head, clients, match', [
    ('// ' + _CLOCK_BODY, _CLOCK_HEAD, {}, 'firmware clock'),
    (_CLOCK_BODY.replace('400000', '100000'), _CLOCK_HEAD, {}, 'firmware clock'),
    (_CLOCK_BODY, _CLOCK_HEAD.replace('400000', '100000'), {}, 'OLED clock'),
    (_CLOCK_BODY, '// ' + _CLOCK_HEAD, {}, 'OLED clock'),
    (_CLOCK_BODY, _CLOCK_HEAD, {'accessory': 'wire_->setClock(100000);'}, 'dynamic I2C'),
    (_CLOCK_BODY + '\nwire_.setClock(100000);', _CLOCK_HEAD, {}, 'dynamic I2C'),
    (
        _CLOCK_BODY,
        _CLOCK_HEAD,
        {'lib/BerryImu/BerryImu.cpp': 'wire_->setClock(100000);'},
        'BerryImu',
    ),
])
def test_clock_drift_rejected(body, head, clients, match):
    with pytest.raises(ValueError, match=match):
        tool.validate_clock_sources(body, head, clients)


def test_topology_scans_berry_imu_and_body_sources(monkeypatch):
    seen = {}
    orig_validate = tool.validate_clock_sources

    def spy_validate(body, head, clients):
        seen["clients"] = set(clients)
        orig_validate(body, head, clients)

    monkeypatch.setattr(tool, "validate_clock_sources", spy_validate)
    results = tool.topology()
    assert results
    assert "lib/BerryImu/BerryImu.cpp" in seen["clients"]
    assert "lib/AccessorySensors/AccessorySensors.cpp" in seen["clients"]
    assert "src/main.cpp" in seen["clients"]


@pytest.mark.parametrize("line", ["sda", "scl"])
@pytest.mark.parametrize("high_owner", [0, 1])
@pytest.mark.parametrize("offset, passes", [(-0.0000000000005, False),
                                            (0, True), (0.0000000000005, True)])
def test_mixed_rail_sink_budget_before_rounding(line, high_owner, offset, passes):
    segments = segment(upstream_pullups=(2900, 2900), downstream_pullups=(2900,))
    # At the tolerance endpoints, each low-rail resistor still contributes
    # 1 mA at the nominal floor; each high-rail 2950 ohm resistor does too.
    low = segments[1 - high_owner][line]
    high = segments[high_owner][line]
    low["pullup_v"] = 3.25
    high["pullup_v"] = 3.35
    high["pullup_ohms"] = [2950] * len(high["pullup_ohms"])
    high["pullup_ohms"][-1] += offset
    report = tool.screen_selected_segment(*segments)
    result = report["lines"][line]
    assert result["estimated_sink_ma"] == 3.0
    assert result["upstream_only_estimated_sink_ma"] == 2.0
    assert result["upstream_only_paper_pass"]
    assert result["sink_budget_pass"] is passes
    assert result["paper_electrical_pass"] is passes
    other = "scl" if line == "sda" else "sda"
    assert report["lines"][other]["paper_electrical_pass"]
    assert report["selected_branch_paper_pass"] is passes
    assert not report["qualified_hardware"]


@pytest.mark.parametrize("voltage, passes", [(3.25, True), (3.3, True), (3.35, False)])
def test_uniform_rail_changes_minimum_equivalent_pullup(voltage, passes):
    segments = segment(upstream_pullups=(1940,), downstream_pullups=(1940,))
    for part in segments:
        for line in ("sda", "scl"):
            part[line]["pullup_v"] = voltage
    report = tool.screen_selected_segment(*segments)
    for line in ("sda", "scl"):
        values = report["lines"][line]
        assert values["combined_ohms"] == 970
        assert values["upstream_only_paper_pass"]
        assert values["estimated_rise_ns"] == pytest.approx(98.626, abs=.001)
        assert values["sink_budget_pass"] is passes
    assert report["selected_branch_paper_pass"] is passes
    assert not report["qualified_hardware"]


@pytest.mark.parametrize("line", ["sda", "scl"])
@pytest.mark.parametrize("cap_pf, boundary, passes", [
    (4.066632180819675, 20.0, False),
    (4.066632180819676, 20.0, True),
    (214.9994827122951, 300.0, True),
    (214.99948271229513, 300.0, False),
])
def test_selected_rc_boundary_before_rounding(line, cap_pf, boundary, passes):
    upstream, downstream = segment(cap_up_pf=11, cap_down_pf=80)
    downstream[line]["cap_pf"] = cap_pf
    report = tool.screen_selected_segment(upstream, downstream)
    values = report["lines"][line]
    assert values["estimated_rise_ns"] == boundary
    assert values["upstream_only_paper_pass"]
    assert values["sink_budget_pass"]
    assert values["paper_electrical_pass"] is passes
    assert report["selected_branch_paper_pass"] is passes
    assert not report["qualified_hardware"]


@pytest.mark.parametrize("line", ["sda", "scl"])
@pytest.mark.parametrize("cap_pf, boundary, passes", [
    (10.044421453879782, 20.0, False),
    (10.044421453879785, 20.0, True),
    (150.66632180819673, 300.0, True),
    (150.66632180819676, 300.0, False),
])
def test_upstream_rc_boundary_before_rounding(line, cap_pf, boundary, passes):
    upstream, downstream = segment(cap_down_pf=40)
    upstream[line]["cap_pf"] = cap_pf
    report = tool.screen_selected_segment(upstream, downstream)
    values = report["lines"][line]
    assert values["upstream_only_estimated_rise_ns"] == boundary
    assert 20 < values["estimated_rise_ns"] < 300
    assert values["upstream_only_sink_budget_pass"]
    assert values["upstream_only_paper_pass"] is passes
    assert report["selected_branch_paper_pass"] is passes
    assert not report["qualified_hardware"]
