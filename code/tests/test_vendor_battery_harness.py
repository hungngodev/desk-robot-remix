"""Regression: cell datasheet is not connector, NTC, dock, or full robot approval."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "scripts"


def module(name):
    path = ROOT / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def complete_paper_pack(monkeypatch):
    """Synthetic complete specification, never an assertion about a vendor pack."""
    screen = module("screen_vendor_battery_harness")
    model = "SYNTHETIC-PAPER-PACK"
    pack = {
        "source": "https://example.invalid/synthetic-pack",
        "size_mm": (60.0, 30.0, 8.0),
        "continuous_a": 3.0, "max_discharge_a": 4.0,
        "pcm": True, "ntc": "10k", "connector": "TEST-3P",
        "ntc_curve": {
            "part_id": "SEMITEC-103AT-2",
            "r25_ohm": 10000,
            "b25_85_k": 3435,
            "tolerance_pct": 1.0,
        },
        "connector_continuous_a": 4.0, "lead_continuous_a": 4.0,
        "terminal_roles": (("1", "positive"), ("2", "negative_ntc_return"), ("3", "ntc")),
    }
    monkeypatch.setitem(screen._PACKS, model, pack)
    demand = {"minimum_rated_cell_and_boost_input_a": 2.55,
              "minimum_continuous_cell_input_a": 1.5}
    selected = {"expected_connector": "TEST-3P",
                "expected_terminal_roles": dict(pack["terminal_roles"])}
    return screen, model, pack, demand, selected


def test_complete_published_pack_can_be_order_eligible_without_physical_qualification(
    complete_paper_pack,
):
    screen, model, _pack, demand, selected = complete_paper_pack
    result = screen.evaluate(model, demand, tray_mm=(90, 46, 25), **selected)
    assert result["pack_purchase_eligible_from_published_specs"] is True
    assert result["pack_purchase_spec_blockers"] == []
    assert result["physical_qualification_blockers"]
    assert not set(result["physical_qualification_blockers"]) & set(
        result["pack_purchase_spec_blockers"]
    )
    assert result["physical_pack_and_power_path_qualified"] is False
    assert result["complete_power_path_safe_to_buy"] is False
    assert result["checkout_and_budget_approved"] is False
    assert result["power_demand_independently_verified"] is False


@pytest.mark.parametrize(("field", "value"), [
    ("continuous_a", None), ("max_discharge_a", None),
    ("connector_continuous_a", None), ("lead_continuous_a", None),
    ("continuous_a", 1.49), ("max_discharge_a", 2.54),
    ("connector_continuous_a", 2.54), ("lead_continuous_a", 2.54),
    ("connector_continuous_a", True), ("pcm", False), ("ntc", "unknown"),
    ("terminal_roles", None), ("terminal_roles", (("1", "positive"),)),
    ("size_mm", (90.0, 30.0, 8.0)), ("size_mm", (True, 30.0, 8.0)),
])
def test_missing_or_inadequate_published_spec_blocks_pack_order(
    complete_paper_pack, field, value,
):
    screen, model, pack, demand, selected = complete_paper_pack
    pack[field] = value
    result = screen.evaluate(model, demand, tray_mm=(90, 46, 25), **selected)
    assert result["pack_purchase_eligible_from_published_specs"] is False
    assert result["pack_purchase_spec_blockers"]


def test_pack_order_requires_selected_harness_and_matching_pinout(complete_paper_pack):
    screen, model, _pack, demand, selected = complete_paper_pack
    missing = screen.evaluate(model, demand, tray_mm=(90, 46, 25))
    assert missing["pack_purchase_eligible_from_published_specs"] is False
    assert "selected_harness_not_specified_or_pinout_unconfirmed" in missing[
        "pack_purchase_spec_blockers"
    ]
    selected["expected_terminal_roles"] = {"1": "negative_ntc_return", "2": "positive", "3": "ntc"}
    mismatch = screen.evaluate(model, demand, tray_mm=(90, 46, 25), **selected)
    assert mismatch["pack_purchase_eligible_from_published_specs"] is False
    assert "selected_connector_terminal_roles_mismatch" in mismatch["pack_purchase_spec_blockers"]


def test_pack_cli_reports_paper_eligibility_without_energizing_permission(
    complete_paper_pack, monkeypatch, capsys,
):
    screen, model, pack, _demand, selected = complete_paper_pack
    monkeypatch.setattr(screen, "_PACKS", {model: pack})
    monkeypatch.setattr("sys.argv", [
        "screen_vendor_battery_harness.py", "--peak-5v-a", "1.0", "--continuous-5v-a", "0.6",
        "--tray-length-mm", "90", "--tray-width-mm", "46", "--tray-height-mm", "25",
        "--expected-connector", selected["expected_connector"],
        "--expected-terminal-roles", json.dumps(selected["expected_terminal_roles"]),
    ])
    screen.main()
    result = json.loads(capsys.readouterr().out)["candidates"][0]
    assert result["model"] == model
    assert result["pack_purchase_eligible_from_published_specs"] is True
    assert result["physical_pack_and_power_path_qualified"] is False
    assert result["checkout_and_budget_approved"] is False
    assert result["complete_power_path_safe_to_buy"] is False


@pytest.mark.parametrize(("selection", "diagnostic"), [
    (["--expected-terminal-roles", "null"], "nonempty JSON object"),
    (["--expected-terminal-roles", "[]"], "nonempty JSON object"),
    (["--expected-terminal-roles", "{}"], "nonempty JSON object"),
    (["--expected-terminal-roles", "{"], "valid JSON"),
    (["--expected-terminal-roles", '{"1": "positive", "1": "positive"}'], "repeated field"),
    (["--expected-terminal-roles", '{"1": "  "}'], "nonblank strings"),
    (["--expected-terminal-roles", '{"  ": "positive"}'], "nonblank strings"),
    (["--expected-terminal-roles", '{"1": false}'], "nonblank strings"),
    (["--expected-terminal-roles", '{"1": "positive"}'], "together"),
    (["--expected-connector", "TEST-3P"], "together"),
    (["--expected-connector", " ", "--expected-terminal-roles", '{"1": "positive"}'], "together"),
])
def test_cli_rejects_invalid_harness_selection_before_sizing(monkeypatch, capsys, selection, diagnostic):
    screen = module("screen_vendor_battery_harness")
    monkeypatch.setattr(screen.runpy, "run_path", lambda _: pytest.fail("selection was not validated"))
    monkeypatch.setattr("sys.argv", [
        "screen_vendor_battery_harness.py", "--peak-5v-a", "1", "--continuous-5v-a", "0.6",
        *selection,
    ])

    with pytest.raises(SystemExit) as error:
        screen.main()

    assert error.value.code == 2
    stdout, stderr = capsys.readouterr()
    assert stdout == ""
    assert diagnostic in stderr


def test_cli_omitted_harness_selection_remains_unconfirmed(complete_paper_pack, monkeypatch, capsys):
    screen, model, pack, _demand, _selected = complete_paper_pack
    monkeypatch.setattr(screen, "_PACKS", {model: pack})
    monkeypatch.setattr("sys.argv", [
        "screen_vendor_battery_harness.py", "--peak-5v-a", "1", "--continuous-5v-a", "0.6",
        "--tray-length-mm", "90", "--tray-width-mm", "46", "--tray-height-mm", "25",
    ])

    screen.main()

    result = json.loads(capsys.readouterr().out)["candidates"][0]
    assert result["connector_matches_selected_harness_on_paper"] is None
    assert result["pack_purchase_eligible_from_published_specs"] is False
    assert result["physical_pack_and_power_path_qualified"] is False
    assert result["checkout_and_budget_approved"] is False
    assert result["complete_power_path_safe_to_buy"] is False


def test_exact_ten_vendor_variants_and_unchanged_power_sizing_source():
    screen = module("screen_vendor_battery_harness")
    sizing = module("power_preflight")
    demand = sizing.size_5v_supply(1.0, 0.6)
    assert len(screen.catalog()) == 10
    assert demand["minimum_rated_cell_and_boost_input_a"] == 2.55
    for model in screen.catalog():
        report = screen.evaluate(model, demand)
        assert report["vendor_source"].startswith("https://")
        assert report["protected"] is True
        if model != "THOR-18650-1S2P-5200":
            assert report["ntc"] == "10k"
        else:
            assert report["ntc"] == "optional"
            assert "pcm_current_limit_and_connector_configuration_unselected" in report["blocking_reasons"]
        assert report["complete_power_path_safe_to_buy"] is False
        assert "charger_ntc_circuit_not_qualified" in report["blocking_reasons"]
        assert "physical_power_and_fit_trials_not_executed" in report["blocking_reasons"]


def test_overlong_five_amp_pack_and_compact_underrated_pack_rejected():
    screen = module("screen_vendor_battery_harness")
    demand = module("power_preflight").size_5v_supply(1.0, 0.6)
    long_pack = screen.evaluate("LPHD7430085", demand)
    assert long_pack["pack_peak_within_published_max_on_paper"] is True
    assert long_pack["pack_current_enough_on_paper"] is None
    assert "manufacturer_continuous_discharge_rating_missing" in long_pack["blocking_reasons"]
    assert long_pack["pack_fits_current_tray_on_paper"] is False
    assert "exact_connector_or_lead_ampacity_missing" in long_pack["blocking_reasons"]
    compact = screen.evaluate("LP103650", demand)
    assert compact["pack_peak_within_published_max_on_paper"] is False
    assert compact["pack_current_enough_on_paper"] is False
    assert "manufacturer_continuous_discharge_rating_missing" in compact["blocking_reasons"]
    assert "pack_current_rating_below_load_budget" in compact["blocking_reasons"]
    assert compact["pack_fits_current_tray_on_paper"] is False
    assert "pack_max_discharge_below_peak_budget" in compact["blocking_reasons"]


def test_same_4a_cell_but_different_pack_connector_current_limit():
    screen = module("screen_vendor_battery_harness")
    demand = module("power_preflight").size_5v_supply(1.0, 0.6)
    bare = screen.evaluate("PR-CU-R512-22AWG", demand)
    jst30 = screen.evaluate("PR-CU-R512-JST-SHR", demand)
    molex26 = screen.evaluate("PR-CU-R512-Molex-26AWG", demand)
    assert all(r["pack_peak_within_published_max_on_paper"]
               for r in (bare, jst30, molex26))
    assert all(r["pack_current_enough_on_paper"] is None
               for r in (bare, jst30, molex26))
    assert "exact_connector_or_lead_ampacity_missing" in bare["blocking_reasons"]
    assert "exact_connector_or_lead_ampacity_insufficient" in jst30["blocking_reasons"]
    assert "exact_connector_or_lead_ampacity_insufficient" in molex26["blocking_reasons"]
    assert jst30["harness_ampacity_enough_on_paper"] is False
    assert molex26["harness_ampacity_enough_on_paper"] is False
    # Changing a cell's 4A rating cannot erase 0.86A connector derating.
    assert screen.catalog()["PR-CU-R512-JST-SHR"]["connector_continuous_a"] == 0.86


def test_tray_redesign_does_not_fake_electrical_and_thermal_acceptance():
    screen = module("screen_vendor_battery_harness")
    demand = module("power_preflight").size_5v_supply(1.0, 0.6)
    revised = screen.evaluate("LPHD7430085", demand, tray_mm=(100, 38, 15))
    assert revised["pack_fits_current_tray_on_paper"] is True
    assert revised["harness_ampacity_enough_on_paper"] is False
    assert revised["complete_power_path_safe_to_buy"] is False


@pytest.mark.parametrize("invalid", [
    None, {}, {"minimum_rated_cell_and_boost_input_a": True,
               "minimum_continuous_cell_input_a": 1},
    {"minimum_rated_cell_and_boost_input_a": float("nan"),
     "minimum_continuous_cell_input_a": 1},
])
def test_bad_or_fake_load_receipts_are_rejected(invalid):
    with pytest.raises(ValueError, match="valid measured-load"):
        module("screen_vendor_battery_harness").evaluate("LP103650", invalid)



def test_forged_continuous_demand_above_peak_cannot_show_pack_as_adequate():
    screen = module("screen_vendor_battery_harness")
    # A profile assembled from inconsistent measurements must not say that
    # a sourced 3.4 A pack is electrically adequate even on paper.
    contradictory = {
        "minimum_rated_cell_and_boost_input_a": 1.0,
        "minimum_continuous_cell_input_a": 2.5,
    }
    with pytest.raises(ValueError, match="Continuous battery demand exceeds peak"):
        screen.evaluate("NX-MGL00850-1S2P", contradictory,
                        tray_mm=(90, 46, 25))
    equal_peak = {**contradictory,
                  "minimum_rated_cell_and_boost_input_a": 2.5}
    result = screen.evaluate("NX-MGL00850-1S2P", equal_peak,
                             tray_mm=(90, 46, 25))
    assert result["pack_current_enough_on_paper"] is True
    assert result["complete_power_path_safe_to_buy"] is False


def test_unknown_pack_and_invalid_tray_dimensions_rejected():
    screen = module("screen_vendor_battery_harness")
    demand = module("power_preflight").size_5v_supply(1.0, .6)
    with pytest.raises(ValueError, match="Unknown"):
        screen.evaluate("anonymous-2000mah", demand)
    for dims in ((True, 35, 14), (0, 35, 14), (68, -35, 14), (68, 35, float("inf"))):
        with pytest.raises(ValueError):
            screen.evaluate("LPHD7430085", demand, tray_mm=dims)


def test_new_verified_large_pack_continuous_ratings_reject_false_10a_claims():
    """Two parallel cells can still ship with a 2A or 2.5A PCM.

    A bare cell's advertised 10.4A theoretical maximum is NOT the actual
    protection circuit, connector or whole assembled pack continuous rate.
    """
    screen = module("screen_vendor_battery_harness")
    supply = module("power_preflight").size_5v_supply(2.0, 1.2)
    assert supply["minimum_rated_cell_and_boost_input_a"] > 5
    varta = screen.evaluate("VARTA-VAR56653502013", supply,
                            tray_mm=(115, 55, 30))
    litech = screen.evaluate("LITECH-LP1S2P2A2AL005", supply,
                             tray_mm=(115, 55, 30))
    for report, _sustained in ((varta, 2.5), (litech, 2.0)):
        assert report["pack_fits_current_tray_on_paper"]
        assert report["pack_peak_within_published_max_on_paper"] is False
        assert report["pack_current_enough_on_paper"] is False
        assert "pack_max_discharge_below_peak_budget" in report["blocking_reasons"]
        assert "pack_current_rating_below_load_budget" in report["blocking_reasons"]
        assert report["complete_power_path_safe_to_buy"] is False
    thor = screen.evaluate("THOR-18650-1S2P-5200", supply,
                           tray_mm=(115, 55, 30))
    assert thor["pack_peak_within_published_max_on_paper"] is None
    assert thor["cell_level_max_discharge_a"] == 10.4
    assert thor["assembled_pack_mm"] is None
    assert thor["bare_pack_mm"] == (65.0, 37.0, 18.4)
    assert "manufacturer_assembled_pack_peak_discharge_rating_missing" in thor["blocking_reasons"]
    assert thor["pack_current_enough_on_paper"] is None
    assert thor["ntc"] == "optional"
    assert "pack_ntc_10k_not_fitted_in_exact_variant" in thor["blocking_reasons"]
    assert "bare_cell_envelope_not_complete_protected_pack" in thor["blocking_reasons"]
    assert thor["pack_fits_current_tray_on_paper"] is None
    assert "full_protected_pack_dimensions_unknown" in thor["blocking_reasons"]
    assert "protected_pack_does_not_fit_existing_cavity" not in thor["blocking_reasons"]


def test_wider_batteryspace_3000mah_does_not_fit_old_tray_or_claim_5a_continuous():
    screen = module("screen_vendor_battery_harness")
    supply = module("power_preflight").size_5v_supply(1, .6)
    report = screen.evaluate("BATTERYSPACE-CU-JAS427", supply)
    assert report["pack_fits_current_tray_on_paper"] is False
    assert report["pack_current_enough_on_paper"] is None
    assert report["pack_peak_within_published_max_on_paper"]
    assert report["harness_ampacity_enough_on_paper"] is False
    assert report["complete_power_path_safe_to_buy"] is False


def test_nx_one_s_two_p_real_pcm_rating_is_not_bare_cell_and_not_harness():
    screen = module("screen_vendor_battery_harness")
    demand = module("power_preflight").size_5v_supply(1, 0.6)
    result = screen.evaluate("NX-MGL00850-1S2P", demand)
    assert result["pack_peak_within_published_max_on_paper"] is True
    assert result["pack_current_enough_on_paper"] is True
    assert result["pack_fits_current_tray_on_paper"] is False
    assert result["harness_ampacity_enough_on_paper"] is False
    assert "exact_connector_or_lead_ampacity_missing" in result["blocking_reasons"]
    assert result["complete_power_path_safe_to_buy"] is False
    demand = module("power_preflight").size_5v_supply(2, 1.2)
    high = screen.evaluate("NX-MGL00850-1S2P", demand, tray_mm=(90, 46, 25))
    assert high["pack_peak_within_published_max_on_paper"] is False
    assert high["pack_current_enough_on_paper"] is False


def test_default_battery_fit_screen_reads_current_cad_tray_not_stale_constants(
    tmp_path, monkeypatch,
):
    screen = module("screen_vendor_battery_harness")
    demand = module("power_preflight").size_5v_supply(1.0, 0.6)
    # CAD now excludes a cavity shorter than the 86mm candidate pack body.
    # Even this cavity is NOT enough for the pack and lead bend relief.
    assert screen.cad_tray_mm() == (86.0, 35.0, 14.0)
    original = screen._TRAY_CAD.read_text(encoding="utf-8")
    revised_cad = tmp_path / "remaining_fit_gauges.scad"
    revised_cad.write_text(
        original.replace("power_l = 86;", "power_l = 100;")
                .replace("power_w = 35;", "power_w = 38;")
                .replace("power_h = 14;", "power_h = 15;"),
        encoding="utf-8",
    )
    read_cad = screen.cad_tray_mm
    assert read_cad(revised_cad) == (100.0, 38.0, 15.0)
    monkeypatch.setattr(screen, "cad_tray_mm", lambda: read_cad(revised_cad))
    result = screen.evaluate("LPHD7430085", demand)
    assert result["pack_fits_current_tray_on_paper"] is True
    assert result["complete_power_path_safe_to_buy"] is False
    revised_cad.write_text("power_l = 100; power_l = 120;")
    with pytest.raises(ValueError, match="Missing or ambiguous"):
        read_cad(revised_cad)


@pytest.mark.parametrize(("peak", "expected"), [(0.5, None), (10.4, None), (10.401, False)])
def test_thor_cell_ceiling_never_proves_assembled_pack_peak(peak, expected):
    screen = module("screen_vendor_battery_harness")
    report = screen.evaluate(
        "THOR-18650-1S2P-5200",
        {"minimum_rated_cell_and_boost_input_a": peak,
         "minimum_continuous_cell_input_a": 0.5},
        tray_mm=(115, 55, 30),
    )
    assert report["pack_peak_within_published_max_on_paper"] is expected
    assert report["pack_current_enough_on_paper"] is expected
    assert "manufacturer_assembled_pack_peak_discharge_rating_missing" in report["blocking_reasons"]
    assert ("cell_level_discharge_below_peak_budget" in report["blocking_reasons"]) == (expected is False)
    assert report["complete_power_path_safe_to_buy"] is False


def test_batteryspace_harness_pinout_is_variant_specific_and_not_physical_evidence():
    screen = module("screen_vendor_battery_harness")
    demand = module("power_preflight").size_5v_supply(1, 0.6)
    bare = screen.evaluate("PR-CU-R512-22AWG", demand)
    jst = screen.evaluate("PR-CU-R512-JST-SHR", demand)
    molex = screen.evaluate("PR-CU-R512-Molex-26AWG", demand)
    assert bare["published_terminal_roles"] == {
        "red": "positive", "black": "negative_ntc_return", "white": "ntc",
    }
    assert jst["published_terminal_roles"] == {
        "pin_1": "negative", "pin_2": "ntc", "pin_3": "positive",
    }
    assert molex["published_terminal_roles"] == {
        "pin_1": "positive", "pin_2": "ntc", "pin_3": "negative_ntc_return",
    }
    unknown = screen.evaluate("LP103650", demand)
    assert unknown["published_terminal_roles"] is None
    assert "manufacturer_terminal_pinout_missing" in unknown["blocking_reasons"]
    for report in (bare, jst, molex, unknown):
        assert report["physical_harness_wiring_verified"] is False
        assert "physical_harness_wiring_not_verified" in report["blocking_reasons"]
        assert report["complete_power_path_safe_to_buy"] is False


def test_unknown_connector_does_not_hide_known_undersized_lead():
    screen = module("screen_vendor_battery_harness")
    demand = module("power_preflight").size_5v_supply(2, 1.2)
    report = screen.evaluate("PR-CU-R512-22AWG", demand)
    assert report["harness_ampacity_enough_on_paper"] is False
    assert "exact_connector_or_lead_ampacity_missing" in report["blocking_reasons"]
    assert "exact_connector_or_lead_ampacity_insufficient" in report["blocking_reasons"]


@pytest.mark.parametrize(("tray", "expected"), [
    ((86, 35, 14), False),
    ((66, 39, 21), False),
    ((67, 39, 21), None),
    ((39, 67, 21), None),
    ((115, 55, 30), None),
])
def test_thor_bare_envelope_can_disprove_but_never_prove_complete_fit(tray, expected):
    screen = module("screen_vendor_battery_harness")
    demand = module("power_preflight").size_5v_supply(1.0, 0.6)
    report = screen.evaluate("THOR-18650-1S2P-5200", demand, tray_mm=tray)
    assert report["pack_fits_current_tray_on_paper"] is expected
    assert report["assembled_pack_mm"] is None
    assert report["bare_pack_mm"] == (65.0, 37.0, 18.4)
    assert "full_protected_pack_dimensions_unknown" in report["blocking_reasons"]
    assert (
        "protected_pack_does_not_fit_existing_cavity" in report["blocking_reasons"]
    ) == (expected is False)
    assert report["complete_power_path_safe_to_buy"] is False


@pytest.mark.parametrize("pcm", [False, None, 1, "missing"])
def test_pack_without_confirmed_protection_cannot_pass_current_screen(pcm, monkeypatch):
    screen = module("screen_vendor_battery_harness")
    model = "NX-MGL00850-1S2P"
    pack = dict(screen._PACKS[model])
    demand = {"minimum_rated_cell_and_boost_input_a": 2.55,
              "minimum_continuous_cell_input_a": 1.5}
    assert screen.evaluate(model, demand, tray_mm=(90, 46, 25))[
        "pack_current_enough_on_paper"
    ] is True
    if pcm == "missing":
        pack.pop("pcm")
    else:
        pack["pcm"] = pcm
    monkeypatch.setitem(screen._PACKS, model, pack)
    report = screen.evaluate(model, demand, tray_mm=(90, 46, 25))
    assert report["pack_peak_within_published_max_on_paper"] is True
    assert report["pack_current_enough_on_paper"] is False
    assert report["protected"] is False
    assert "pack_protection_missing_or_unconfirmed" in report["blocking_reasons"]
    assert "pack_current_rating_below_load_budget" not in report["blocking_reasons"]
    assert report["complete_power_path_safe_to_buy"] is False


@pytest.mark.parametrize(("peak", "continuous", "expected"), [
    (2.55, 1.5, True),
    (2.549, 1.5, False),
    (2.55, 1.499, False),
])
def test_pack_discharge_boundaries_use_amperes_not_nominal_capacity(
    peak, continuous, expected, monkeypatch,
):
    screen = module("screen_vendor_battery_harness")
    model = "NX-MGL00850-1S2P"
    pack = {**screen._PACKS[model], "max_discharge_a": peak, "continuous_a": continuous}
    monkeypatch.setitem(screen._PACKS, model, pack)
    report = screen.evaluate(
        model, {"minimum_rated_cell_and_boost_input_a": 2.55,
                "minimum_continuous_cell_input_a": 1.5}, tray_mm=(90, 46, 25),
    )
    assert report["pack_current_enough_on_paper"] is expected
    assert ("pack_current_rating_below_load_budget" in report["blocking_reasons"]) is not expected
    assert report["complete_power_path_safe_to_buy"] is False


@pytest.mark.parametrize(("connector", "roles", "expected", "reason"), [
    ("JST-PH-3", {"pin_1": "negative", "pin_2": "ntc", "pin_3": "positive"},
     True, None),
    ("JST-SHR-3", {"pin_1": "negative", "pin_2": "ntc", "pin_3": "positive"},
     False, "selected_connector_variant_mismatch"),
    ("JST-PH-3", {"pin_1": "positive", "pin_2": "ntc", "pin_3": "negative"},
     False, "selected_connector_terminal_roles_mismatch"),
    ("JST-PH-3", None, None, "manufacturer_terminal_pinout_missing"),
    ("JST-SHR-3", None, False, "selected_connector_variant_mismatch"),
])
def test_selected_harness_requires_exact_connector_and_published_polarity(
    connector, roles, expected, reason, monkeypatch,
):
    screen = module("screen_vendor_battery_harness")
    model = "NX-MGL00850-1S2P"
    pack = {**screen._PACKS[model], "connector": connector,
            "terminal_roles": tuple(roles.items()) if roles else None}
    monkeypatch.setitem(screen._PACKS, model, pack)
    demand = {"minimum_rated_cell_and_boost_input_a": 2.55,
              "minimum_continuous_cell_input_a": 1.5}
    report = screen.evaluate(
        model, demand, tray_mm=(90, 46, 25), expected_connector="JST-PH-3",
        expected_terminal_roles={"pin_1": "negative", "pin_2": "ntc", "pin_3": "positive"},
    )
    assert report["connector_matches_selected_harness_on_paper"] is expected
    if reason:
        assert reason in report["blocking_reasons"]
    assert report["physical_harness_wiring_verified"] is False
    assert report["complete_power_path_safe_to_buy"] is False
    assert screen.evaluate(model, demand, tray_mm=(90, 46, 25))[
        "connector_matches_selected_harness_on_paper"
    ] is None


def test_selected_harness_partial_specification_is_rejected():
    screen = module("screen_vendor_battery_harness")
    with pytest.raises(ValueError, match="exact selected connector"):
        screen.evaluate(
            "NX-MGL00850-1S2P",
            {"minimum_rated_cell_and_boost_input_a": 2.55,
             "minimum_continuous_cell_input_a": 1.5},
            tray_mm=(90, 46, 25), expected_connector="JST-PH-3",
        )


def test_cli_propagates_exact_selected_harness(monkeypatch, capsys):
    import json
    import sys

    screen = module("screen_vendor_battery_harness")
    demand = {"minimum_rated_cell_and_boost_input_a": 2.55,
              "minimum_continuous_cell_input_a": 1.5}
    monkeypatch.setattr(screen, "cad_tray_mm", lambda: (90, 46, 25), raising=False)
    monkeypatch.setattr(screen.runpy, "run_path", lambda _: {
        "size_5v_supply": lambda *_: demand,
    })
    monkeypatch.setattr(sys, "argv", [
        "screen_vendor_battery_harness.py", "--peak-5v-a", "1",
        "--continuous-5v-a", "0.6", "--expected-connector", "JST-PH-3",
        "--expected-terminal-roles",
        '{"pin_1":"negative","pin_2":"ntc","pin_3":"positive"}',
    ])
    screen.main()
    reports = json.loads(capsys.readouterr().out)["candidates"]
    assert reports
    assert all(r["connector_matches_selected_harness_on_paper"] is False for r in reports)
    assert all("selected_connector_variant_mismatch" in r["blocking_reasons"] for r in reports)
    assert not any(r["complete_power_path_safe_to_buy"] for r in reports)


def test_nominal_10k_ntc_without_curve_is_blocked_on_paper(complete_paper_pack):
    # #642: nominal '10k' alone does not identify R-T curve or tolerance.
    screen, model, pack, demand, selected = complete_paper_pack
    pack.pop("ntc_curve")
    result = screen.evaluate(model, demand, tray_mm=(90, 46, 25), **selected)
    assert result["pack_purchase_eligible_from_published_specs"] is False
    assert "pack_ntc_curve_or_tolerance_unknown" in result["pack_purchase_spec_blockers"]
