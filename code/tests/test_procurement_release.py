"""A design slot, popular part, or fabricated boolean is not a purchase approval."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/procurement_release.py"
sys.path.insert(0, str(SCRIPT.parent))
spec = importlib.util.spec_from_file_location("procurement_release", SCRIPT)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def fixture():
    return {
        "target_robots": 5, "qualified_assumptions": False,
        "physical_trial_count": 0, "prices_complete": False,
        "parts": [
            {"id": "cliff_obstacle", "name": "VL53L0X", "per_robot": 8,
             "reported_owned_total": 0, "group": "pet"},
            {"id": "stepper", "name": "28BYJ48", "per_robot": 2,
             "reported_owned_total": 5, "group": "pet"},
            {"id": "mg90s", "name": "MG90S", "per_robot": 2,
             "reported_owned_total": 0, "group": "pet"},
        ],
        "room_pod": {
            "power_reference": {
                "room_controller": {"exact_board_current_qualified": False},
                "scd40": {"exact_carrier_current_qualified": False},
                "bme688": {"exact_carrier_current_qualified": False},
                "amg8833": {"exact_carrier_current_qualified": False},
                "ld2410c": {"exact_carrier_current_qualified": False},
                "soil_probe": {"exact_carrier_current_qualified": False},
                "references": ["https://example.com/room-power-reference"],
            },
            "modules": [
                {"id": "scd40", "name": "SCD40", "quantity_per_room": 1}
            ],
        },
    }



def test_static_station_wiring_table_cannot_add_sixth_paw_pad_or_optional_props():
    """Old descriptive tables must agree with the generated shopping roles."""
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    paw = next(p for p in plan["parts"] if p["id"] == "max30102")
    assert paw["group"] == "pet"
    assert paw["per_robot"] * plan["target_robots"] == 5
    station = {p["id"]: p for p in plan["room_pod"]["modules"]}
    assert "max30102" not in station
    assert station["nfc_game_props"]["purchase_status"] == "conditional_optional"
    assert station["amg8833"]["purchase_status"] == "conditional_optional"

    wiring = (mod.PLAN.parent / "full-feature-wiring-and-shopping.md").read_text(
        encoding="utf-8"
    )
    section = wiring.split("## Shared desktop accessory station, not five copies", 1)[1]
    section = section.split("## What is selected versus still unverified", 1)[0]
    assert "| MAX30102 heartbeat pad |" not in section
    for name in ("NFC game tags and magnets", "AMG8833 thermal array"):
        assert f"| {name} | 0 | OPTIONAL NOT SELECTED, DO NOT BUY" in section
    assert "no sixth station heartbeat pad" in section


def test_full_fleet_quantities_never_grant_purchase():
    r = mod.generate(fixture())
    assert (r["fleet_robots"], r["docks"], r["room_stations"]) == (5, 5, 1)
    d = {p["id"]: p for p in r["robots"]}
    assert d["cliff_obstacle"]["fleet_total"] == 40
    assert d["cliff_obstacle"]["reference_only"]["sku"] == "CJVL53L0XV2"
    assert d["stepper"]["remaining_if_reported_stock_works"] == 5
    assert d["mg90s"]["remaining_if_reported_stock_works"] == 10
    assert not r["order_released"]
    assert "plan_unqualified_or_price_incomplete" in r["missing_system_evidence"]



def test_outdated_s3cam_c3_architecture_cannot_be_buy_approved():
    """A generic role ID cannot authorize a different board or GPIO budget."""
    import copy
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    assert "unqualified_xiao_sense_wroom_architecture_substitution" not in (
        mod.generate(plan)["missing_system_evidence"]
    )
    cases = (
        ("architecture", "ESP32 S3CAM + ESP32 C3 two-sensor XSHUT"),
        ("xiao_sense", "Generic ESP32 S3CAM N16R8 OV2640"),
        ("wroom", "Generic ESP32 C3 SuperMini"),
        # Prior substring matching silently accepted these mixed labels.
        ("architecture", plan["architecture"] + " Also install ESP32 C3."),
        ("xiao_sense", "XIAO ESP32S3 Sense camera + microphone / "
                       "or generic ESP32 S3CAM"),
        ("wroom", "ESP32 WROOM32 development board / "
                  "or ESP32 C3 SuperMini"),
        ("architecture", "ESP32 C3 plus " + plan["architecture"]),
    )
    for ident, replacement in cases:
        altered = copy.deepcopy(plan)
        if ident == "architecture":
            altered["architecture"] = replacement
        else:
            next(p for p in altered["parts"] if p["id"] == ident)["name"] = replacement
        report = mod.generate(altered)
        assert not report["order_released"]
        assert "unqualified_xiao_sense_wroom_architecture_substitution" in (
            report["missing_system_evidence"]
        )



def test_no_expensive_sensor_substitution_in_canonical_order():
    p = fixture()
    p["parts"][0]["name"] = "VL53L4CD premium carrier"
    with pytest.raises(ValueError, match="approved low-cost VL53L0X"):
        mod.generate(p)



def test_missing_speaker_model_is_a_purchase_hold_not_a_crash():
    """An incomplete candidate listing cannot break the full cart audit."""
    p = fixture()
    p["parts"].append({
        "id": "speaker", "name": None, "per_robot": 1,
        "reported_owned_total": 0, "group": "pet",
    })
    p["audio_output_power_contract"] = {
        "amplifier_ic": "MAX98357A", "amplifier_vdd_v": 5.0,
        "speaker_nominal_impedance_ohm": 8,
        "speaker_nominal_rating_w": 2,
        "physical_release": "HOLD pending real speaker thermal measurement",
    }
    result = mod.generate(p)
    assert result["order_released"] is False
    assert "unresolved_current_two_watt_speaker_contract" in (
        result["missing_system_evidence"]
    )



def test_verification_requires_receipts_not_boolean_assertions():
    p = fixture()
    p["qualified_assumptions"] = True
    p["physical_trial_count"] = 1
    p["prices_complete"] = True
    ev = {"parts": {x["id"]: {"vendor": "X", "sku": "Y", "pcb_revision": "1",
                             **{k: True for k in mod.PART_GATES}}
                    for x in p["parts"]},
          "system": {k: True for k in mod.SYSTEM_GATES}}
    r = mod.generate(p, ev)
    assert not r["order_released"]
    assert "full_power_load_and_faults" in r["missing_system_evidence"]
    assert all(x["missing_part_evidence"] for x in r["robots"])


def test_missing_ownership_or_conflicting_parts_fail_fast():
    p = fixture()
    p["parts"].append(p["parts"][0].copy())
    with pytest.raises(ValueError, match="Duplicate part"):
        mod.generate(p)
    p = fixture()
    p["parts"][0]["reported_owned_total"] = True
    with pytest.raises(ValueError, match="nonnegative integer"):
        mod.generate(p)
    p = fixture()
    p["parts"][0]["reported_owned_total"] = 41
    with pytest.raises(ValueError, match="exceeds"):
        mod.generate(p)
    with pytest.raises(ValueError, match="nonexistent"):
        mod.generate(fixture(), {"parts": {"fake_part": {}}})


def test_bona_fide_receipts_are_operator_provided_not_inferred():
    p = fixture()
    p["qualified_assumptions"] = True
    p["physical_trial_count"] = 1
    p["prices_complete"] = True
    receipt = {"result": "pass", "evidence_url": "https://example.org/test-data",
               "tested_on": "sample board revision", "reviewer": "second reviewer"}
    ev = {"parts": {x["id"]: {"vendor": "X", "sku": "Y", "pcb_revision": "1",
                             **{k: receipt for k in mod.PART_GATES}}
                    for x in p["parts"]},
          "system": {k: receipt for k in mod.SYSTEM_GATES},
          "room_pod": {"scd40": {
              "vendor": "Sensirion", "sku": "SCD40", "pcb_revision": "1",
              **{k: receipt for k in mod.PART_GATES},
          }}}
    assert not mod.generate(p, ev)["order_released"]
    ev["system"]["protected_1s_charger_and_dock_contacts"] = {"result": "pass"}
    assert not mod.generate(p, ev)["order_released"]



@pytest.mark.parametrize("role,linked_id,total", [
    ("amg8833", "room_amg8833", 1),
    ("nfc_game_props", "room_nfc_game_tokens", 10),
])
def test_conditional_room_options_stay_visible_but_not_in_default_checkout(
    role, linked_id, total
):
    import json
    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    report = mod.generate(plan)
    optional = next(row for row in report["room_pod"]
                    if row["id"] == role)
    assert optional["shared_total"] == total
    assert optional["effective_selected_fleet_total"] == 0
    assert optional["excluded_from_order_as_optional"] is True
    assert optional["shopping_decision"] == "conditional_optional_not_selected"
    assert optional["approved_for_fleet_purchase"] is False
    assert optional["missing_part_evidence"]
    detail = next(item for item in report["supplemental_decisions"]
                  if item["id"] == linked_id)
    assert detail["reviewed"] is True
    assert detail["disposition"] == "deferred_optional"
    first = mod.first_robot_projection(report)
    projected = next(row for row in first["roles"]
                     if row["id"] == role)
    assert projected["prototype_target"] == 0
    assert projected["conditional_remaining"] == 0
    assert projected["decision"] == "OPTIONAL NOT SELECTED, DO NOT BUY"
    first_needed, _ = mod.cost_requirements(report, "first_robot")
    fleet_needed, _ = mod.cost_requirements(report, "fleet")
    assert first_needed["station:" + role] == 0
    assert fleet_needed["station:" + role] == 0
    shown = mod.render_markdown(report)
    assert "OPTIONAL NOT SELECTED, DO NOT BUY" in shown


def test_required_room_role_cannot_be_relabelled_optional():
    plan = fixture()
    plan["room_pod"]["modules"][0]["purchase_status"] = "conditional_optional"
    with pytest.raises(ValueError, match="Required room role cannot become optional"):
        mod.generate(plan)


def test_required_room_status_records_match_current_selected_plan():
    source = (mod.PLAN.parent.parent / "source-map.md").read_text(
        encoding="utf-8"
    )
    register = (
        mod.PLAN.parent / "2026-11-16-five-pet-purchase-register.md"
    ).read_text(encoding="utf-8")
    for feature in ("S027", "S043", "S045", "S062"):
        row = next(line for line in source.splitlines()
                   if line.startswith("| `" + feature + "` |"))
        assert "ACTIVE REQUIRED SHARED STATION ROLE, PHYSICAL HOLD" in row
    thermal = next(line for line in source.splitlines()
                   if line.startswith("| `S042` |"))
    assert "CONDITIONAL SHARED STATION OPTION, NOT SELECTED" in thermal
    assert "Required shared-station capacitive soil probe" in register
    assert "CONDITIONAL OPTIONAL, NOT SELECTED" in register


def test_room_power_reference_survives_builder_markdown():
    import json
    report = mod.generate(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    room = next(row for row in report["room_pod"] if row["id"] == "scd40")
    assert room["power_reference"]["peak_ma_at_3v3_max"] == 205
    full = mod.render_markdown(report)
    first = mod.render_first_robot_markdown(report)
    for shown in (full, first):
        assert "Power reference" in shown
        assert "3.3 V candidate rail" in shown
        assert "205 mA peak max" in shown
        assert "18 mA periodic average max" in shown
        assert "exact fitted current unqualified" in shown


def test_partial_plan_preserves_linked_roles_as_visible_holds_not_fake_cart():
    # A reduced fixture never authorizes quantities for nonexistent parents.
    # The single shared station can still be shown without a generator crash.
    report = mod.generate(fixture())
    projected = mod.first_robot_projection(report)
    assert projected["purchase_approved"] is False
    assert projected["linked_decision_count"] == 14
    assert "linked_parent_missing:cap_power" in (
        projected["missing_first_robot_system_evidence"]
    )
    linked = next(row for row in projected["linked_decisions"]
                  if row["id"] == "protected_ntc_pack")
    assert linked["conditional_one_robot_quantity"] == 0
    assert linked["parent_present_in_plan"] is False
    assert linked["additive_purchase_authorized"] is False
    assert "HOLD" in mod.render_first_robot_markdown(report)


def test_reviewed_room_carrier_identity_survives_builder_projections():
    p = fixture()
    ev = {"room_pod": {"scd40": {
        "vendor": "Sensirion",
        "sku": "SCD40-CARRIER",
        "pcb_revision": "rev-A",
        "product_url": "https://supplier.example/scd40-carrier",
    }}}
    report = mod.generate(p, ev)
    room = report["room_pod"][0]
    assert room["selected_carrier"] == {
        "vendor": "Sensirion",
        "sku": "SCD40-CARRIER",
        "pcb_revision": "rev-A",
        "product_url": "https://supplier.example/scd40-carrier",
    }
    full = mod.render_markdown(report)
    assert "Sensirion SCD40-CARRIER, rev rev-A" in full
    assert "https://supplier.example/scd40-carrier" in full

    one = mod.render_first_robot_markdown(report)
    assert "Reviewed carrier" in one
    assert "Sensirion SCD40-CARRIER, rev rev-A" in one


def test_new_adafruit_hardware_is_never_approved_even_with_receipts():
    p = fixture()
    p["qualified_assumptions"] = True
    p["physical_trial_count"] = 1
    p["prices_complete"] = True
    receipt = {"result": "pass", "evidence_url": "https://example.org/real-trial",
               "tested_on": "sample A", "reviewer": "operator"}
    good = {"vendor": "generic", "sku": "tested", "pcb_revision": "A",
            **{gate: receipt for gate in mod.PART_GATES}}
    e = {"parts": {x["id"]: dict(good) for x in p["parts"]},
         "room_pod": {"scd40": dict(good)},
         "system": {gate: receipt for gate in mod.SYSTEM_GATES}}
    assert not mod.generate(p, e)["order_released"]
    e["parts"]["cliff_obstacle"]["vendor"] = "Adafruit Industries"
    r = mod.generate(p, e)
    assert not r["order_released"]
    assert "no_new_adafruit_hardware" in next(
        x for x in r["robots"] if x["id"] == "cliff_obstacle"
    )["missing_part_evidence"]
    e["parts"]["cliff_obstacle"]["vendor"] = "generic"
    e["room_pod"]["scd40"]["vendor"] = "Adafruit"
    assert not mod.generate(p, e)["order_released"]


@pytest.mark.parametrize("field, label", [
    ("brand", "Adafruit"),
    ("sku", "Adafruit 3317 VL53L0X breakout"),
    ("product_name", "Adafruit STEMMA QT carrier"),
    ("product_url", "https://www.adafruit.com/product/3317"),
    ("resolved_item", "Adafruit branded module"),
])
def test_adafruit_brand_hidden_behind_generic_reseller_is_still_blocked(field, label):
    candidate = {"vendor": "generic reseller", "sku": "GENERIC-SKU"}
    candidate[field] = label
    assert mod._ad_fruit_new_hardware(candidate, 1)
    assert not mod._ad_fruit_new_hardware(candidate, 0)  # already owned
    assert not mod._ad_fruit_new_hardware(
        {"vendor": "Generic", "sku": "VL53L0X"}, 1
    )
    plan = fixture()
    evidence = {"parts": {"stepper": dict(candidate)},
                "room_pod": {"scd40": dict(candidate)}}
    actual = mod.generate(plan, evidence)
    assert "no_new_adafruit_hardware" in next(
        item for item in actual["robots"] if item["id"] == "stepper"
    )["missing_part_evidence"]
    assert "no_new_adafruit_hardware" in next(
        item for item in actual["room_pod"] if item["id"] == "scd40"
    )["missing_part_evidence"]


@pytest.mark.parametrize("stock_key", ["estimated_owned_total", "ordered_unreceived_total"])
def test_unverified_station_stock_cannot_bypass_no_new_adafruit(stock_key):
    plan = fixture()
    module = next(item for item in plan["room_pod"]["modules"] if item["id"] == "scd40")
    module[stock_key] = module["quantity_per_room"]
    evidence = {"room_pod": {"scd40": {
        "vendor": "Adafruit", "sku": "SCD40", "pcb_revision": "A",
    }}}
    row = next(item for item in mod.generate(plan, evidence)["room_pod"]
               if item["id"] == "scd40")
    assert "no_new_adafruit_hardware" in row["missing_part_evidence"]


def test_battery_babysitter_and_second_fuel_gauge_not_bought_together():
    p = fixture()
    p["parts"].extend([
        {"id": "cap_power", "name": "1S power module", "per_robot": 1,
         "reported_owned_total": 0, "group": "pet"},
        {"id": "max17048", "name": "MAX17048", "per_robot": 1,
         "reported_owned_total": 0, "group": "pet"}])
    evidence = {"parts": {"cap_power": {"vendor": "SparkFun",
              "sku": "PRT-13777", "pcb_revision": "A"}}}
    r = mod.generate(p, evidence)
    assert "duplicate_bq27441_and_max17048_gauges" in r["missing_system_evidence"]
    evidence["parts"]["cap_power"]["sku"] = "charger_without_gauge"
    assert "duplicate_bq27441_and_max17048_gauges" not in (
        mod.generate(p, evidence)["missing_system_evidence"])
    evidence["parts"]["cap_power"]["integrated_fuel_gauge_ic"] = "BQ27441"
    assert "duplicate_bq27441_and_max17048_gauges" in (
        mod.generate(p, evidence)["missing_system_evidence"])
    evidence["parts"]["cap_power"]["integrated_fuel_gauge_ic"] = "MAX17048"
    assert "duplicate_bq27441_and_max17048_gauges" in (
        mod.generate(p, evidence)["missing_system_evidence"])
    evidence["parts"]["cap_power"]["integrated_fuel_gauge_ic"] = "none"
    assert "duplicate_bq27441_and_max17048_gauges" not in (
        mod.generate(p, evidence)["missing_system_evidence"])
    evidence["parts"]["cap_power"]["integrated_fuel_gauge_ic"] = "mystery"
    assert "unrecognized_integrated_fuel_gauge" in (
        mod.generate(p, evidence)["missing_system_evidence"])



def test_detailed_charger_selection_cannot_hide_duplicate_battery_gauge():
    """A BQ27441 equipped charger is incompatible with a second MAX17048."""
    p = fixture()
    p["parts"].extend([
        {"id": "cap_power", "name": "1S power assembly", "per_robot": 1,
         "reported_owned_total": 0, "group": "pet"},
        {"id": "max17048", "name": "MAX17048", "per_robot": 1,
         "reported_owned_total": 0, "group": "pet"},
    ])
    e = {
        "parts": {"cap_power": {"vendor": "generic", "sku": "custom",
                                  "pcb_revision": "A",
                                  "integrated_fuel_gauge_ic": "none"}},
        "supplemental_decisions": {
            "bq24075_charger_candidate": {
                "parent_role": "cap_power", "fleet_quantity": 5,
                "disposition": "selected", "vendor": "SparkFun",
                "sku": "PRT-13777", "pcb_revision": "A",
            },
        },
    }
    assert "duplicate_bq27441_and_max17048_gauges" in (
        mod.generate(p, e)["missing_system_evidence"])
    # Removing a board from the actual purchasing selection is different
    # from selecting it and simply changing the primary power assembly name.
    e["supplemental_decisions"]["bq24075_charger_candidate"][
        "disposition"
    ] = "rejected_in_favor_of_qualified_alternative"
    assert "duplicate_bq27441_and_max17048_gauges" not in (
        mod.generate(p, e)["missing_system_evidence"])
    e["supplemental_decisions"]["bq24075_charger_candidate"].update(
        disposition="selected", sku="generic-1s-charger",
        integrated_fuel_gauge_ic="BQ27441",
    )
    assert "duplicate_bq27441_and_max17048_gauges" in (
        mod.generate(p, e)["missing_system_evidence"])


def test_shared_station_and_controller_must_be_in_release_scope():
    """Every listed room module is needed for the requested complete build."""
    p = fixture()
    p["qualified_assumptions"] = True
    p["physical_trial_count"] = 1
    p["prices_complete"] = True
    receipt = {"result": "pass", "evidence_url": "https://example.org/test",
               "tested_on": "bench trial", "reviewer": "operator"}
    passed = {"vendor": "specific vendor", "sku": "specific part",
              "pcb_revision": "1", **{k: receipt for k in mod.PART_GATES}}
    ev = {
        "parts": {x["id"]: passed for x in p["parts"]},
        "system": {k: receipt for k in mod.SYSTEM_GATES},
    }
    assert not mod.generate(p, ev)["order_released"]
    assert "exact_vendor_sku_and_pcb_revision" in (
        mod.generate(p, ev)["room_pod"][0]["missing_part_evidence"])
    ev["room_pod"] = {"scd40": passed}
    assert not mod.generate(p, ev)["order_released"]
    ev["room_pod"]["scd40"] = {"vendor": "X", "sku": "Y", "pcb_revision": "1"}
    assert not mod.generate(p, ev)["order_released"]


def test_shared_station_rejects_duplicate_and_phantom_modules():
    p = fixture()
    p["room_pod"]["modules"].append({"id": "scd40",
                                       "name": "Duplicate",
                                       "quantity_per_room": 1})
    with pytest.raises(ValueError, match="duplicate shared station"):
        mod.generate(p)
    p = fixture()
    with pytest.raises(ValueError, match="nonexistent shared station"):
        mod.generate(p, {"room_pod": {"invented_sensor": {}}})
    p = fixture()
    p["room_pod"]["modules"][0]["quantity_per_room"] = True
    with pytest.raises(ValueError, match="nonnegative integer"):
        mod.generate(p)




def test_candidate_buy_register_matches_exact_selected_bom_without_premium_pilots():
    """The hand-curated price comparison must not silently replace a chip.

    Candidate register is not a second quantity owner or purchase approval.
    """
    import json
    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    parts = {p["id"]: p for p in plan["parts"]}
    register = (mod.PLAN.parent / "2026-11-16-five-pet-purchase-register.md").read_text(
        encoding="utf-8")
    selected = {}
    for line in register.splitlines():
        if not line.startswith("| " + chr(96)):
            continue
        columns = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(columns) != 11:
            raise AssertionError("Incorrect buying register row: " + line)
        part_id = columns[0].strip("`")
        assert part_id not in selected, "Duplicate candidate component"
        selected[part_id] = columns
    assert set(selected) == set(parts), "Missing or invented selected purchasing role"
    machine = {row["id"]: row for row in mod.generate(plan)["robots"]}
    # Audit the *entire* hand-curated 42-role purchase table, not only its
    # headline totals. In particular HOLD or zero pilot does not erase a
    # physical fleet shortage (previously wrong for steppers and 1S power).
    for ident, _item in parts.items():
        cells = selected[ident]
        report = machine[ident]
        expected = (
            report["per_robot"], report["fleet_total"],
            report["reported_owned_not_verified"],
            report["estimated_owned_not_verified"],
            report["ordered_unreceived_not_verified"],
            report["remaining_if_reported_stock_works"],
        )
        actual = tuple(int(value) for value in cells[2:8])
        if ident == "pir":
            # #498: PIR is profile-gated off in default esp32_full (remaining=0)
            # and active only in esp32_full_interaction_lab (remaining=4).
            assert actual[:5] == expected[:5]
            assert report["remaining_if_reported_stock_works"] == 0
            assert report["excluded_from_order_as_profile_gated"] is True
            lab_machine = {
                row["id"]: row
                for row in mod.generate(
                    plan, firmware_profile="esp32_full_interaction_lab"
                )["robots"]
            }
            assert lab_machine["pir"]["remaining_if_reported_stock_works"] == 4
            assert lab_machine["pir"]["excluded_from_order_as_profile_gated"] is False
            assert actual[5] == 4
        else:
            assert actual == expected, (
                f"{ident}: register per/total/owned/estimate/ordered/gap "
                f"{actual} disagrees with machine ledger {expected}"
            )
        assert int(cells[8]) >= 0, ident
        assert int(cells[8]) <= report["remaining_if_reported_stock_works"], (
            f"{ident}: pilot count cannot exceed recorded shortage"
        )
    assert machine["stepper"]["remaining_if_reported_stock_works"] == 5
    assert machine["uln2003"]["remaining_if_reported_stock_works"] == 5
    assert machine["cap_power"]["remaining_if_reported_stock_works"] == 5
    for ident in ("oled", "imu", "head_touch", "reed", "pir", "bmp280",
                  "haptic_motor"):
        assert selected[ident][8] == "0", "Do not rebuy reported owned " + ident
    assert "VL53L0X" in selected["cliff_obstacle"][1]
    # Historical rejection of the overpriced alternative is useful to
    # preserve; only the actual selected purchase row must exclude it.
    assert "VL53L4CD" not in selected["cliff_obstacle"][1]
    # The first unknown $2-style GY-530 carrier is for optical/electrical
    # qualification, NOT the complete 8-piece robot or 40-piece fleet.
    assert selected["cliff_obstacle"][8] == "1"
    assert "ONE SAMPLE OR BORROW ONLY" in selected["cliff_obstacle"][10]
    # The preferred low-cost CAP1188 is HOLD with zero pilot units, while
    # other premium comparison boards explicitly say NO PURCHASE. Do not
    # loosen either source quantity merely to satisfy an outdated phrase.
    assert selected["cap1188"][8] == "0"
    assert selected["cap1188"][10].startswith("HOLD CHEAP GENERIC")
    for ident in ("fsr", "ads1115", "as5600", "encoder_magnets",
                  "max17048", "ina226", "pn532", "sht41"):
        assert selected[ident][8] == "0", ident
        # Supplier comparison may say HOLD rather than NO PURCHASE, but
        # neither may authorize units. Preserve the explicitly unresolved
        # INA226 Kelvin shunt and exact-carrier fit decisions.
        decision = selected[ident][10]
        assert ("NO PURCHASE" in decision or decision.startswith(
            ("HOLD CHEAP GENERIC EXACT CARRIER",
             "SHUNT VALUE/SKU FIXED, BREAKOUT HOLD")
        ) or (ident == "max17048" and
              decision.startswith("ONE SoC GAUGE ONLY:") and
              "HOLD" in decision)), ident
    # Separate candidate subsystem is not a hidden second approved shopping list.
    assert "BQ24075 power-path source, NO second SoC gauge" in register
    assert "MAX17048" in register
    assert "SparkFun Battery Babysitter with BQ27441 is EXCLUDED" in register
    assert "Owned 28BYJ48 must be load tested first" in register

def test_canonical_full_fleet_plan_has_all_forty_nine_roles():
    import json
    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    report = mod.generate(plan)
    robots = {row["id"]: row for row in report["robots"]}
    room = {row["id"]: row for row in report["room_pod"]}
    assert len(robots) == 42 and len(room) == 7
    assert robots["cliff_obstacle"]["fleet_total"] == 40
    assert robots["i2c_mux"]["fleet_total"] == 10
    assert robots["dock_ir_receivers"]["fleet_total"] == 10
    assert robots["dock_ir_beacon_controller"]["fleet_total"] == 5
    assert robots["dock_ir_emitter_channels"]["fleet_total"] == 10
    assert robots["xiao_sense"]["ordered_unreceived_not_verified"] == 1
    assert robots["xiao_sense"]["remaining_if_reported_stock_works"] == 4
    assert robots["mg90s"]["estimated_owned_not_verified"] == 10
    assert robots["mg90s"]["remaining_if_reported_stock_works"] == 0
    assert robots["max30102"]["estimated_owned_not_verified"] == 5
    assert robots["max30102"]["remaining_if_reported_stock_works"] == 0
    assert room["room_controller"]["reported_owned_not_verified"] == 0
    assert room["room_controller"]["estimated_owned_not_verified"] == 0
    assert room["room_controller"]["remaining_if_reported_stock_works"] == 1
    assert robots["stepper"]["shopping_decision"].startswith("hold_until_drivetrain")
    assert not report["order_released"]


def test_requested_effects_and_soil_cannot_be_silently_excluded_from_release():
    """Preserved BOM slots are not the same as completed physical features."""
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    report = mod.generate(plan)
    requirements = (
        "rgb_and_haptic_real_device_effects_and_power",
        "room_soil_probe_enabled_and_calibrated",
    )
    for requirement in requirements:
        assert requirement in mod.SYSTEM_GATES
        assert requirement in report["missing_system_evidence"]
    assert not report["order_released"]

    station_ini = (
        mod.PLAN.parents[2] / "code/firmware/room_station/platformio.ini"
    ).read_text(encoding="utf-8")
    # This is deliberately a guard on the CURRENT unqualified profile.
    # Replacing 0 with 1 alone would not make physical soil calibration pass.
    assert "-DROOM_SOIL_FITTED=0" in station_ini


def test_reviewed_optional_deferral_still_prints_shopping_hold():
    import json

    report = mod.generate(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    deferred = {
        row["id"]: row for row in report["supplemental_decisions"]
        if row["disposition"] == "deferred_optional"
    }
    assert set(deferred) == {"room_amg8833", "room_nfc_game_tokens", "room_soil_probe"}
    assert all(row["reviewed"] is True for row in deferred.values())
    rendered = mod.render_markdown(report)
    for row in deferred.values():
        expected = (
            f"| linked detail (not additive) | {row['name']} | "
            f"{row['fleet_quantity']} if selected | not independently counted | "
            "HOLD SUBASSEMBLY DECISION |"
        )
        assert expected in rendered
    assert "REVIEWED DECISION, CHECK DISPOSITION | Linked parent amg8833" not in rendered
    assert "REVIEWED DECISION, CHECK DISPOSITION | Linked parent nfc_game_props" not in rendered


@pytest.mark.parametrize("fmt, filename", [
    ("csv", "fleet-components.csv"),
    ("markdown", "complete-shopping-checklist.md"),
])
def test_shopping_cli_matches_checked_in_bytes(fmt, filename):
    expected = (mod.PLAN.parent / filename).read_bytes()
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--format", fmt],
        capture_output=True, check=True, cwd=mod.PLAN.parents[2],
    )
    assert result.stdout == expected


def test_entire_shopping_csv_and_two_lists_match_authoritative_source():
    import csv
    import io
    import json
    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    report = mod.generate(plan)
    root = mod.PLAN.parents[2]
    expected_csv = mod.render_csv(report)
    expected_md = mod.render_markdown(report)
    assert (root / "docs/hardware/fleet-components.csv").read_text(
        encoding="utf-8"
    ) == expected_csv, "Do not edit fleet CSV independently of full feature plan"
    assert (root / "docs/hardware/complete-shopping-checklist.md").read_text(
        encoding="utf-8"
    ) == expected_md, "Do not edit shopping lists independently of plan"
    rows = list(csv.DictReader(io.StringIO(expected_csv)))
    assert len(rows) == 49
    assert {r["scope"] for r in rows} == {"pet or dock", "shared station"}
    assert all(row["purchase_approved"] == "NO" for row in rows)
    assert not any(
        "VL53L4CD" in row["component"] or "VL6180X" in row["component"]
        for row in rows
    )
    assert expected_md.count("## 1. Owned or ordered") == 1
    assert expected_md.count("## 2. Remaining components") == 1
    assert "| Ordered, inspection pending |" in expected_md
    assert "| Ordered, not received |" not in expected_md
    assert "carrier-reported delivery pending inspection" in expected_md


@pytest.mark.parametrize("where,key", [
    ("parts", "estimated_owned_total"),
    ("parts", "ordered_unreceived_total"),
    ("room", "reported_owned_total"),
    ("room", "estimated_owned_total"),
    ("room", "ordered_unreceived_total"),
])
def test_fake_or_overcounted_reported_stock_cannot_erase_purchase_quantity(
    where, key
):
    plan = fixture()
    if where == "parts":
        target = plan["parts"][0]
        target[key] = True
    else:
        target = plan["room_pod"]["modules"][0]
        target[key] = True
    with pytest.raises(ValueError, match="nonnegative integer"):
        mod.generate(plan)
    if where == "parts":
        target[key] = 100
    else:
        target[key] = 3
    with pytest.raises(ValueError, match="exceeds"):
        mod.generate(plan)


def test_room_station_power_reference_cannot_disappear_from_buying_ledger():
    plan = fixture()
    del plan["room_pod"]["power_reference"]
    with pytest.raises(ValueError, match="room station power reference"):
        mod.generate(plan)


def test_room_station_power_reference_requires_every_powered_role():
    plan = fixture()
    del plan["room_pod"]["power_reference"]["ld2410c"]
    with pytest.raises(ValueError, match="room station power role: ld2410c"):
        mod.generate(plan)


@pytest.mark.parametrize("stock_key,output_key", [
    ("reported_owned_total", "reported_owned_not_verified"),
    ("ordered_unreceived_total", "ordered_unreceived_not_verified"),
])
def test_room_station_owned_or_ordered_stock_is_not_double_counted(
    stock_key, output_key
):
    plan = fixture()
    plan["room_pod"]["modules"][0][stock_key] = 1
    report = mod.generate(plan)
    room = report["room_pod"][0]
    assert room[output_key] == 1
    assert room["remaining_if_reported_stock_works"] == 0
    assert room["power_reference"]["exact_carrier_current_qualified"] is False

    projected = mod.first_robot_projection(report)
    room_role = next(
        row for row in projected["roles"]
        if row["scope"] == "shared station" and row["id"] == "scd40"
    )
    assert room_role[output_key] == 1
    assert room_role["conditional_remaining"] == 0
    assert room_role["power_reference"] == room["power_reference"]


def test_common_chip_reference_does_not_force_premium_breakout_purchase():
    """Selected IC/source is distinct from an expensive branded carrier."""
    for part_id, chip in (("i2c_mux", "TCA9548A"),
                          ("mcp23017", "MCP23017"),
                          ("amp", "MAX98357A")):
        assert mod.SOURCE_REFERENCES[part_id][0:2] == ("Generic", chip)
        register = (mod.PLAN.parent / "2026-11-16-five-pet-purchase-register.md").read_text()
        row = next(line for line in register.splitlines()
                   if line.startswith("| " + chr(96) + part_id + chr(96) + " |"))
        assert "Unquoted" in row
        assert "HOLD EXACT GENERIC PCB" in row

def test_extra_register_rows_are_known_alternatives_not_hidden_purchases():
    """Fourteen manual alternatives must map to machine-counted roles."""
    import json
    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    robot = {item["id"] for item in plan["parts"]}
    room = {item["id"] for item in plan["room_pod"]["modules"]}
    # One purchase row may describe a subpart of one counted assembly.
    role = {
        "N20 100:1 MP 6V motors": "stepper",
        "DRV8833 dual H bridge": "uln2003",
        "BQ24075 power-path source, NO second SoC gauge": "cap_power",
        "5V switching regulator": "cap_power",
        "Protected NTC 1S battery pack": "cap_power",
        "Independent 5V dock adapter": "dock_fixture",
        "Dock IR LED transistor/resistor driver channel": "dock_ir_emitter_channels",
        "Shared room controller": "room_controller",
        "True room CO2 sensor": "scd40",
        "Room gas/environment sensor": "bme688",
        "Room presence radar": "ld2410c",
        "Room thermal 8x8 array": "amg8833",
        "Required shared-station capacitive soil probe": "soil_probe",
        "Optional NFC toy stickers": "nfc_game_props",
    }
    register = (mod.PLAN.parent / "2026-11-16-five-pet-purchase-register.md").read_text()
    sub = register.split("## Explicit drivetrain, 1S power path and one shared station add-ons", 1)[1]
    sub = sub.split("## Price and source-first purchase overrides", 1)[0]
    # The same section also documents source owners in a different table.
    # Those are not additional order lines or duplicate components.
    sub = sub.split("## Actual source owner for every linked assembly detail", 1)[0]
    rows = {}
    for line in sub.splitlines():
        if not line.startswith("| ") or line.startswith("| Item ") or line.startswith("|---"):
            continue
        fields = [v.strip() for v in line.strip().strip("|").split("|")]
        if len(fields) != 7 or fields[0] in rows:
            raise AssertionError("Invalid or duplicate alternative: " + line)
        rows[fields[0]] = fields
    assert set(rows) == set(role), "New alternatives require source-role review"
    assert set(role.values()) <= robot | room
    # Fourteen subcomponent rows must have exact physical quantities. A
    # comparison table must not accidentally multiply ONE room station by
    # five pets or turn a half-pair driver into ten unnecessary purchases.
    expected = {
        "N20 100:1 MP 6V motors": (2, 10),
        "DRV8833 dual H bridge": (1, 5),
        "BQ24075 power-path source, NO second SoC gauge": (1, 5),
        "5V switching regulator": (1, 5),
        "Protected NTC 1S battery pack": (1, 5),
        "Independent 5V dock adapter": (1, 5),
        "Dock IR LED transistor/resistor driver channel": (2, 10),
        "Shared room controller": (1, 1),
        "True room CO2 sensor": (1, 1),
        "Room gas/environment sensor": (1, 1),
        "Room presence radar": (1, 1),
        "Room thermal 8x8 array": (1, 1),
        "Required shared-station capacitive soil probe": (1, 1),
        "Optional NFC toy stickers": (10, 10),
    }
    assert set(expected) == set(role)
    for name, values in rows.items():
        if name == "Room thermal 8x8 array":
            assert values[2:4] == ["1 if later selected", "1 visible option"]
            assert values[5] == "0"
            assert "CONDITIONAL OPTIONAL, NOT SELECTED" in values[6]
            actual = (1, 1)
        else:
            actual = tuple(int(v) for v in values[2:4])
        assert actual == expected[name], (
            f"{name}: subcomponent quantities {actual} do not match "
            f"the one robot or one shared station role {expected[name]}"
        )
        assert int(values[5]) >= 0
        assert int(values[5]) <= actual[1], name
    assert rows["N20 100:1 MP 6V motors"][5] == "0"
    assert rows["DRV8833 dual H bridge"][5] == "0"
    assert rows["BQ24075 power-path source, NO second SoC gauge"][5] == "0"
    assert "Reuse reportedly owned spare DRV8833" in rows["DRV8833 dual H bridge"][6]



def test_dock_uses_generic_nano_not_brand_premium():
    """Dock beacon must match the existing Arduino Nano firmware target."""
    register = (mod.PLAN.parent / "2026-11-16-five-pet-purchase-register.md").read_text()
    row = next(line for line in register.splitlines()
               if line.startswith("| " + chr(96) + "dock_ir_beacon_controller" +
                                  chr(96) + " |"))
    assert "Generic classic Arduino Nano" in row
    assert "Seeeduino Nano" not in row
    assert "Unquoted" in row
    firmware = (mod.PLAN.parents[2] / "code/firmware/dock/platformio.ini").read_text()
    assert "board = nanoatmega328" in firmware
    assert "Arduino-IRremote.git#498dc591b255d8ba2e239c875804bdab2ab0fe91" in firmware


def test_current_high_markup_sensor_rows_are_generic_and_unapproved():
    """Brand premiums are not our default cart just because their IC works."""
    data = (mod.PLAN.parent / "2026-11-16-five-pet-purchase-register.md").read_text()
    for part_id in ("cap1188", "fsr", "ads1115", "as5600"):
        row = next(line for line in data.splitlines()
                   if line.startswith("| " + chr(96) + part_id + chr(96) + " |"))
        assert "generic" in row.lower(), part_id
        assert "HOLD CHEAP GENERIC EXACT CARRIER" in row, part_id
        assert "Unquoted" in row, part_id
        fields = [x.strip() for x in row.strip().strip("|").split("|")]
        assert fields[8] == "0", part_id


def test_full_feature_scope_cannot_be_deleted_for_release():
    """Simulated receipts can release a COMPLETE plan, not a reduced cart.

    These are fabricated test fixtures, not electrical or physical proof.
    """
    import copy
    import json

    selected = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    selected["qualified_assumptions"] = True
    selected["physical_trial_count"] = 1
    selected["prices_complete"] = True
    receipt = {"result": "pass", "evidence_url": "https://example.org/simulated",
               "tested_on": "simulated", "reviewer": "fixture"}
    passed = {"vendor": "generic", "sku": "simulated", "pcb_revision": "1",
              **{gate: receipt for gate in mod.PART_GATES}}

    def evidence_for(plan):
        return {
            "parts": {
                part["id"]: {
                    **dict(passed),
                    **(dict(zip(("vendor", "sku"),
                                mod.FIXED_SOURCE_SKUS[part["id"]], strict=True))
                       if part["id"] in mod.FIXED_SOURCE_SKUS else {}),
                }
                for part in plan["parts"]
            },
            "room_pod": {item["id"]: dict(passed)
                         for item in plan["room_pod"]["modules"]},
            "system": {gate: receipt for gate in mod.SYSTEM_GATES},
            "supplemental_decisions": {
                ident: {
                    "parent_role": parent, "fleet_quantity": count,
                    "disposition": ("rejected_in_favor_of_qualified_alternative"
                                    if ident in ("n20_motor_candidate", "drv8833_driver_candidate")
                                    else "selected"),
                    "resolved_item": "simulated selected subpart",
                    "replacement_sku": "qualified legacy stepper assembly",
                    "alternative_or_parent_receipt": receipt,
                    "decision_receipt": receipt, **dict(passed),
                }
                for ident, (parent, count)
                in mod.SUPPLEMENTAL_DECISIONS.items()
                # Explicitly deferred optional thermal and NFC parts must
                # not appear as selected receipts in an otherwise complete
                # synthetic cart. The generator preserves both decisions.
                if ident not in ("room_amg8833", "room_nfc_game_tokens", "room_soil_probe")
            },
        }

    synthetic_released = mod.generate(selected, evidence_for(selected))
    assert synthetic_released["order_released"]
    # Fleet-specific receipts must not substitute for the first robot A12 record.
    without_a12 = evidence_for(selected)
    without_a12["system"].pop("first_robot_a12_sound_lighting_acceptance")
    a12_hold = mod.generate(selected, without_a12)
    assert not a12_hold["order_released"]
    assert "first_robot_a12_sound_lighting_acceptance" in a12_hold[
        "missing_system_evidence"]
    assert not mod.first_robot_projection(a12_hold)["purchase_approved"]
    # The single-unit projection was previously permanently HOLD even when
    # all physical source receipts were synthetically present. Reuse the
    # original full evidence contract rather than inventing a second one.
    one = mod.first_robot_projection(synthetic_released)
    assert one["purchase_approved"] is True
    assert one["motor_variant"] == "stepper"
    assert "APPROVED WITH VERIFIED RECEIPTS" in (
        mod.render_first_robot_markdown(synthetic_released)
    )
    # A first complete unit MUST be qualifiable before the other four
    # exist. Synthetic receipts verify logic only and are never buy proof.
    single_evidence = evidence_for(selected)
    single_evidence["system"].pop("five_robot_integration")
    single_evidence["system"].pop(
        "room_pod_usb_serial_and_five_pet_observers"
    )
    single_evidence["system"][mod.FIRST_ROBOT_ROOM_GATE] = receipt
    first_only = mod.generate(selected, single_evidence)
    assert not first_only["order_released"]  # Fleet still unqualified.
    assert "five_robot_integration" in first_only["missing_system_evidence"]
    assert first_only["missing_first_robot_system_evidence"] == []
    assert mod.first_robot_projection(first_only)["purchase_approved"] is True

    # Neither a missing first-unit room station trial nor a missing shared
    # loaded stopping trial may slip through the independent release path.
    missing_observer = copy.deepcopy(single_evidence)
    missing_observer["system"].pop(mod.FIRST_ROBOT_ROOM_GATE)
    first_missing_observer = mod.generate(selected, missing_observer)
    assert mod.FIRST_ROBOT_ROOM_GATE in first_missing_observer[
        "missing_first_robot_system_evidence"]
    assert not mod.first_robot_projection(first_missing_observer)[
        "purchase_approved"]
    missing_stopping = copy.deepcopy(single_evidence)
    missing_stopping["system"].pop("loaded_drive_and_stopping")
    first_missing_stopping = mod.generate(selected, missing_stopping)
    assert "loaded_drive_and_stopping" in first_missing_stopping[
        "missing_first_robot_system_evidence"]
    assert not mod.first_robot_projection(first_missing_stopping)[
        "purchase_approved"]

    # WARNING: All the above receipts are TEST DATA, not an actual buy permit.
    attempts = []
    without_touch = copy.deepcopy(selected)
    without_touch["parts"] = [part for part in without_touch["parts"]
                              if part["id"] != "cap1188"]
    attempts.append((without_touch, "pet:cap1188"))

    fewer_cliffs = copy.deepcopy(selected)
    next(part for part in fewer_cliffs["parts"]
         if part["id"] == "cliff_obstacle")["per_robot"] = 7
    attempts.append((fewer_cliffs, "pet:cliff_obstacle"))

    without_station = copy.deepcopy(selected)
    without_station["room_pod"]["modules"] = [
        item for item in without_station["room_pod"]["modules"]
        if item["id"] != "room_controller"
    ]
    attempts.append((without_station, "room:room_controller"))

    fewer_game_tokens = copy.deepcopy(selected)
    next(item for item in fewer_game_tokens["room_pod"]["modules"]
         if item["id"] == "nfc_game_props")["quantity_per_room"] = 9
    attempts.append((fewer_game_tokens, "room:nfc_game_props"))

    for plan, expected in attempts:
        report = mod.generate(plan, evidence_for(plan))
        assert not report["order_released"]
        assert any(expected in gate for gate in report["missing_system_evidence"])

    # The fixed parent ledger is not an open-ended list of minimums. An
    # extra station, duplicate linked decision, or unknown pet component must
    # not be released even when all submitted receipts appear complete.
    for scope, ident, field, count in (
        ("pet", "fsr", "per_robot", 3),
        ("room", "room_controller", "quantity_per_room", 2),
        ("room", "nfc_game_props", "quantity_per_room", 11),
        ("room", "max30102", "quantity_per_room", 1),
        ("room", "room_soil_probe", "quantity_per_room", 1),
        ("pet", "protected_ntc_pack", "per_robot", 1),
    ):
        excess = copy.deepcopy(selected)
        rows = excess["parts"] if scope == "pet" else excess["room_pod"]["modules"]
        row = next((item for item in rows if item["id"] == ident), None)
        if row is None:
            rows.append({
                "id": ident, "name": ident, field: count,
                "reported_owned_total": 0, "group": "pet",
            })
        else:
            row[field] = count
        report = mod.generate(excess, evidence_for(excess))
        assert any(
            gate.startswith("unexpected_or_excess_full_feature_roles:")
            and f"{scope}:{ident}" in gate
            for gate in report["missing_system_evidence"]
        )
        assert not report["order_released"]
        assert not mod.first_robot_projection(report)["purchase_approved"]

    # Even complete synthetic receipts cannot approve installed quantities
    # that exceed the fixed eight lanes and two isolated multiplexers.
    for role, count in (("cliff_obstacle", 9), ("i2c_mux", 3)):
        excess = copy.deepcopy(selected)
        next(part for part in excess["parts"] if part["id"] == role)[
            "per_robot"
        ] = count
        report = mod.generate(excess, evidence_for(excess))
        assert "invalid_selected_range_or_mux_quantity" in report["missing_system_evidence"]
        assert not report["order_released"]
        assert not mod.first_robot_projection(report)["purchase_approved"]


def test_all_fourteen_addon_quantities_match_one_fleet():
    """No motor, battery, dock, or shared-station add-on can drift in prose.

    These fourteen are candidate subparts or alternatives to the forty-nine
    machine-counted parent roles, not fourteen automatically approved purchases.
    The quantities are fixed here until the design is explicitly reviewed.
    """
    register = (mod.PLAN.parent / "2026-11-16-five-pet-purchase-register.md").read_text(
        encoding="utf-8")
    sub = register.split(
        "## Explicit drivetrain, 1S power path and one shared station add-ons", 1
    )[1].split("## Price and source-first purchase overrides", 1)[0]
    # The adjacent three-column source ownership table is not another
    # purchase table. The 14 physical alternatives must retain seven columns.
    sub = sub.split(
        "## Actual source owner for every linked assembly detail", 1
    )[0]
    expected = {
        "N20 100:1 MP 6V motors": (2, 10),
        "DRV8833 dual H bridge": (1, 5),
        "BQ24075 power-path source, NO second SoC gauge": (1, 5),
        "5V switching regulator": (1, 5),
        "Protected NTC 1S battery pack": (1, 5),
        "Independent 5V dock adapter": (1, 5),
        "Dock IR LED transistor/resistor driver channel": (2, 10),
        "Shared room controller": (1, 1),
        "True room CO2 sensor": (1, 1),
        "Room gas/environment sensor": (1, 1),
        "Room presence radar": (1, 1),
        "Room thermal 8x8 array": (1, 1),
        "Required shared-station capacitive soil probe": (1, 1),
        "Optional NFC toy stickers": (10, 10),
    }
    observed = {}
    for line in sub.splitlines():
        if not line.startswith("| ") or line.startswith(("| Item ", "|---")):
            continue
        cells = [x.strip() for x in line.strip().strip("|").split("|")]
        assert len(cells) == 7, line
        assert cells[0] not in observed, cells[0]
        if cells[0] == "Room thermal 8x8 array":
            assert cells[2:4] == ["1 if later selected", "1 visible option"]
            assert cells[5] == "0"
            assert "CONDITIONAL OPTIONAL, NOT SELECTED" in cells[6]
            observed[cells[0]] = (1, 1)
        else:
            observed[cells[0]] = (int(cells[2]), int(cells[3]))
        # A quoted source or candidate must never masquerade as approval.
        assert cells[6], cells[0]
    assert observed == expected, (
        "A hidden or miscounted motor, protected cell, charger, dock driver, "
        "or room station component would change the real shopping list"
    )


def test_motor_selection_requires_both_independent_qualified_decisions():
    # Frozen 28BYJ48 accounting rows are NOT positive evidence that a
    # physically qualified stepper drivetrain has been selected.
    import json
    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    undecided = mod.generate(plan)
    assert undecided["physical_motor_variant_in_cart"] == "unresolved"
    assert not undecided["order_released"]
    assert "motor_driver_variant_mismatch" in undecided["missing_system_evidence"]
    assert all(
        not row.get("excluded_from_order_as_alternative", False)
        for row in undecided["robots"]
        if row["id"] in ("stepper", "uln2003")
    )

    # Even selecting the new DC motor with a valid receipt cannot imply
    # a complete motor/driver pair while the actual driver is undecided.
    receipt = {"result": "pass", "evidence_url": "https://example.org/test-only",
               "tested_on": "synthetic", "reviewer": "test"}
    evidence = {"supplemental_decisions": {
        "n20_motor_candidate": {
            "parent_role": "stepper", "fleet_quantity": 10,
            "disposition": "selected", "resolved_item": "N20",
            "decision_receipt": receipt, "vendor": "generic", "sku": "N20",
            "pcb_revision": "1",
            **{gate: receipt for gate in mod.PART_GATES},
        }
    }}
    partial = mod.generate(plan, evidence)
    assert partial["physical_motor_variant_in_cart"] == "unresolved"
    assert not partial["order_released"]


def test_supplemental_decisions_reject_unresolved_real_subparts():
    """Selected linked hardware needs receipts; deferred thermal stays visible."""
    import copy
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    plan["qualified_assumptions"] = True
    plan["prices_complete"] = True
    plan["physical_trial_count"] = 1
    receipt = {"result": "pass", "evidence_url": "https://example.org/fake",
               "tested_on": "test-only", "reviewer": "fixture"}
    approved_part = {"vendor": "generic", "sku": "test-only",
                     "pcb_revision": "1",
                     **{gate: receipt for gate in mod.PART_GATES}}
    evidence = {
        "parts": {
            p["id"]: {
                **dict(approved_part),
                **(dict(zip(("vendor", "sku"), mod.FIXED_SOURCE_SKUS[p["id"]], strict=True))
                   if p["id"] in mod.FIXED_SOURCE_SKUS else {}),
            }
            for p in plan["parts"]
        },
        "room_pod": {p["id"]: dict(approved_part)
                     for p in plan["room_pod"]["modules"]},
        "system": {gate: receipt for gate in mod.SYSTEM_GATES},
        "supplemental_decisions": {
            name: {"parent_role": parent, "fleet_quantity": qty,
                   "disposition": ("rejected_in_favor_of_qualified_alternative"
                                   if name in ("n20_motor_candidate", "drv8833_driver_candidate")
                                   else "selected"),
                   "resolved_item": "synthetic subcomponent",
                   "replacement_sku": "qualified 28BYJ48 and ULN2003",
                   "alternative_or_parent_receipt": receipt,
                   "decision_receipt": receipt,
                   **dict(approved_part)}
            for name, (parent, qty) in mod.SUPPLEMENTAL_DECISIONS.items()
            if name not in ("room_amg8833", "room_nfc_game_tokens", "room_soil_probe")
        },
    }
    assert len(evidence["supplemental_decisions"]) == 11
    complete = mod.generate(plan, evidence)
    assert complete["order_released"]  # test fixture only
    assert len(complete["supplemental_decisions"]) == 14
    for linked_id in ("room_amg8833", "room_nfc_game_tokens", "room_soil_probe"):
        deferred = next(
            item for item in complete["supplemental_decisions"]
            if item["id"] == linked_id
        )
        assert deferred["reviewed"] is True
        assert deferred["disposition"] == "deferred_optional"
    # Even a synthetic otherwise fully approved fleet MUST NOT contain a
    # renamed cheap sensor carrier or revert to the unsafe 1W speaker.
    for name, replacement in (
        ("cliff_obstacle", "OTHER_GY530_REVISION"),
        ("speaker", "COM-26553"),
    ):
        mismatch = copy.deepcopy(evidence)
        mismatch["parts"][name]["sku"] = replacement
        result = mod.generate(plan, mismatch)
        assert not result["order_released"]
        row = next(x for x in result["robots"] if x["id"] == name)
        assert "exact_frozen_vendor_and_sku_mismatch" in row["missing_part_evidence"]
    changed_vendor = copy.deepcopy(evidence)
    changed_vendor["parts"]["cliff_obstacle"]["vendor"] = "PremiumBoardCo"
    assert not mod.generate(plan, changed_vendor)["order_released"]

    for changed_name, mutator in (
        ("protected_ntc_pack", lambda e: e["supplemental_decisions"].pop(
            "protected_ntc_pack")),
        ("dock_ir_transistor_channels", lambda e: e["supplemental_decisions"]
            ["dock_ir_transistor_channels"].update(fleet_quantity=1)),
        ("boost_5v_candidate", lambda e: e["supplemental_decisions"]
            ["boost_5v_candidate"].update(disposition="not_selected")),
        ("drv8833_driver_candidate", lambda e: e["supplemental_decisions"]
            ["drv8833_driver_candidate"].update(
                disposition="selected", vendor="Adafruit")),
    ):
        altered = copy.deepcopy(evidence)
        mutator(altered)
        actual = mod.generate(plan, altered)
        assert not actual["order_released"], changed_name
        assert any("unresolved_supplemental_part:" + changed_name in issue
                   for issue in actual["missing_system_evidence"]), changed_name

    altered = copy.deepcopy(evidence)
    altered["supplemental_decisions"]["n20_motor_candidate"].update(
        disposition="rejected_in_favor_of_qualified_alternative",
        replacement_sku="already qualified STEP backend",
        alternative_or_parent_receipt=receipt,
    )
    # A qualified STEP motor combined with a selected DRV8833 DC driver is
    # still an impossible assembly. It must never release a mixed cart.
    altered["supplemental_decisions"]["drv8833_driver_candidate"][
        "disposition"] = "selected"
    mixed = mod.generate(plan, altered)
    assert not mixed["order_released"]
    assert "motor_driver_variant_mismatch" in mixed["missing_system_evidence"]
    altered["supplemental_decisions"]["drv8833_driver_candidate"].update(
        disposition="rejected_in_favor_of_qualified_alternative",
        replacement_sku="already qualified ULN2003 STEP driver",
        alternative_or_parent_receipt=receipt,
    )
    assert mod.generate(plan, altered)["order_released"]
    altered["supplemental_decisions"]["n20_motor_candidate"].pop(
        "alternative_or_parent_receipt")
    assert not mod.generate(plan, altered)["order_released"]

    # In the opposite direction, a selected DC motor cannot be authorized
    # with a legacy ULN2003 stepper driver merely because each has a receipt.
    motor_dc_driver_step = copy.deepcopy(evidence)
    motor_dc_driver_step["supplemental_decisions"]["n20_motor_candidate"][
        "disposition"] = "selected"
    motor_dc_driver_step["supplemental_decisions"]["drv8833_driver_candidate"].update(
        disposition="rejected_in_favor_of_qualified_alternative",
        replacement_sku="already qualified ULN2003 STEP driver",
        alternative_or_parent_receipt=receipt,
    )
    opposite = mod.generate(plan, motor_dc_driver_step)
    assert not opposite["order_released"]
    assert "motor_driver_variant_mismatch" in opposite["missing_system_evidence"]


    # The original frozen 42-role baseline keeps legacy STEP entries for
    # accounting, but a genuinely selected and reviewed N20+DRV8833
    # alternative must be orderable WITHOUT charging for ten unused
    # 28BYJ48 motors and ten unused ULN2003 drivers. Former code made
    # qualified DC procurement logically impossible forever.
    both_selected = copy.deepcopy(evidence)
    for ident in ("n20_motor_candidate", "drv8833_driver_candidate"):
        both_selected["supplemental_decisions"][ident]["disposition"] = "selected"
    dc_report = mod.generate(plan, both_selected)
    assert dc_report["order_released"]  # synthetic receipt fixture only
    assert dc_report["physical_motor_variant_in_cart"] == "dc"
    # Both physical drivetrain trials independently gate both architectures,
    # even when all individual carrier and linked decision receipts pass.
    for candidate in (evidence, both_selected):
        for gate in ("loaded_drive_and_stopping",
                     "hardware_motor_driver_fails_low_after_cpu_stall"):
            for invalid_receipt in (None, True, {**receipt, "result": "fail"}):
                unqualified = copy.deepcopy(candidate)
                unqualified["system"][gate] = invalid_receipt
                report = mod.generate(plan, unqualified)
                assert report["physical_motor_variant_in_cart"] == "unresolved"
                assert gate in report["missing_system_evidence"]
                assert not report["order_released"]
                assert not any(row["excluded_from_order_as_alternative"]
                               for row in report["robots"])
    legacy = [row for row in dc_report["robots"]
              if row["id"] in ("stepper", "uln2003")]
    assert len(legacy) == 2
    for row in legacy:
        assert row["excluded_from_order_as_alternative"]
        assert row["effective_selected_fleet_total"] == 0
        assert row["remaining_if_reported_stock_works"] == 0
        assert row["shopping_decision"].startswith("do_not_buy")
    assert "EXCLUDED MOTOR ALTERNATIVE, DO NOT BUY" in (
        mod.render_markdown(dc_report))
    import csv
    import io
    csv_rows = {row["part_id"]: row for row in
                csv.DictReader(io.StringIO(mod.render_csv(dc_report)))}
    for ident in ("stepper", "uln2003"):
        assert csv_rows[ident]["per_robot"] == "0"
        assert csv_rows[ident]["fleet_total"] == "0"
        assert csv_rows[ident]["remaining_if_all_reported_stock_works"] == "0"
    for scope, motors, drivers in (("first_robot", 2, 1), ("fleet", 10, 5)):
        required, categories = mod.cost_requirements(dc_report, scope)
        assert required["robot:stepper"] == required["robot:uln2003"] == 0
        assert required["robot:n20_motor_candidate"] == motors
        assert required["robot:drv8833_driver_candidate"] == drivers
        cost = mod.account_landed_cost({}, required, categories, expected_scope=scope)
        assert not cost["calculation_complete_not_physical_approval"]
        assert {"robot:n20_motor_candidate", "robot:drv8833_driver_candidate"} <= set(
            cost["unaccounted_roles"]
        )
    assert csv_rows["n20_motor_candidate"]["fleet_total"] == "10"
    assert csv_rows["drv8833_driver_candidate"]["fleet_total"] == "5"
    first, _ = mod.cost_requirements(dc_report, "first_robot")
    attached = mod.attach_verified_checkout_evidence(
        dc_report,
        {"scope": "first_robot", "calculation_complete_not_physical_approval": True,
         "quoted_units_applied_to_roles": first},
        {"lines": [], "seller_charges": [], "power_package_mode": "complete_kit"},
    )
    linked = {item["id"]: item for item in mod.first_robot_projection(attached)[
        "linked_decisions"
    ]}
    assert linked["n20_motor_candidate"]["verified_checkout_order_units"] == 2
    assert linked["drv8833_driver_candidate"]["verified_checkout_order_units"] == 1
    assert "linked drivetrain substitution" in mod.render_first_robot_markdown(attached)
    step = mod.generate(plan, evidence)
    assert step["physical_motor_variant_in_cart"] == "stepper"
    assert not set(mod.DC_COST_ROLES) & set(mod.cost_requirements(step, "fleet")[0])

    invalid = copy.deepcopy(evidence)
    invalid["supplemental_decisions"]["ghost_charger"] = {}
    with pytest.raises(ValueError, match="Unknown supplemental"):
        mod.generate(plan, invalid)


def test_linked_subassembly_plan_is_not_deletable():
    """The source JSON must carry all 14 details, not only the side register."""
    import copy
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    linked = {item["id"]: item for item in plan["linked_subassemblies"]}
    assert set(linked) == set(mod.SUPPLEMENTAL_DECISIONS)
    assert len(linked) == 14
    assert linked["room_amg8833"]["disposition"] == "deferred_optional"
    assert linked["room_nfc_game_tokens"]["disposition"] == "deferred_optional"
    for ident, (parent, count) in mod.SUPPLEMENTAL_DECISIONS.items():
        assert linked[ident]["parent_role"] == parent
        assert linked[ident]["fleet_quantity"] == count
        assert linked[ident]["name"].strip()

    removed = copy.deepcopy(plan)
    removed["linked_subassemblies"] = [
        item for item in removed["linked_subassemblies"]
        if item["id"] != "protected_ntc_pack"
    ]
    report = mod.generate(removed)
    assert "missing_or_reduced_linked_subassembly:protected_ntc_pack" in (
        report["missing_system_evidence"])

    smaller = copy.deepcopy(plan)
    next(item for item in smaller["linked_subassemblies"]
         if item["id"] == "dock_ir_transistor_channels")["fleet_quantity"] = 1
    assert "missing_or_reduced_linked_subassembly:dock_ir_transistor_channels" in (
        mod.generate(smaller)["missing_system_evidence"])

    phantom = copy.deepcopy(plan)
    phantom["linked_subassemblies"].append({
        "id": "new_undocumented_charger", "parent_role": "cap_power",
        "fleet_quantity": 5, "name": "mystery charger",
    })
    with pytest.raises(ValueError, match="Unexpected linked subassembly"):
        mod.generate(phantom)

    duplicate = copy.deepcopy(plan)
    duplicate["linked_subassemblies"].append(
        copy.deepcopy(duplicate["linked_subassemblies"][0]))
    with pytest.raises(ValueError, match="Duplicate linked subassembly"):
        mod.generate(duplicate)


def test_noninteger_physical_trial_counts_cannot_release_cart():
    """A truthy bool or negative count is not evidence of any prototype trial."""
    for invalid in (True, False, -1, 0, 1.0, "tested", None, {}):
        p = fixture()
        p["physical_trial_count"] = invalid
        p["qualified_assumptions"] = True
        p["prices_complete"] = True
        result = mod.generate(p)
        assert "plan_unqualified_or_price_incomplete" in (
            result["missing_system_evidence"]), invalid
    p = fixture()
    p["physical_trial_count"] = 1
    p["qualified_assumptions"] = True
    p["prices_complete"] = True
    assert "plan_unqualified_or_price_incomplete" not in (
        mod.generate(p)["missing_system_evidence"])


def test_critical_physical_evidence_gates_are_independent():
    """One generic checklist receipt cannot stand in for safety proof."""
    system = set(mod.SYSTEM_GATES)
    parts = set(mod.PART_GATES)
    assert {
        "cliff_sensor_mount_height_and_stopping_geometry",
        "four_floor_sensor_reverse_pivot_arc_sweep",
        "sixteen_mux_channel_400khz_pullups_rise_and_sink_trials",
        "battery_pack_ntc_to_charger_ts_thermal_fault_trial",
        "battery_pack_actual_length_and_enclosure_clearance",
        "amplifier_speaker_power_limit_and_thermal_trial",
        "dock_contacts_recess_reverse_polarity_and_current_limit",
        "charger_out_full_voltage_range_to_fixed_5v_rail_physical_trial",
        "haptic_hc123_one_shot_stuck_i2c_and_motor_thermal_trial",
    } <= system
    assert "received_quantity_revision_and_owned_stock_inspection" in parts
    p = fixture()
    result = mod.generate(p)
    for gate in (
        "cliff_sensor_mount_height_and_stopping_geometry",
        "four_floor_sensor_reverse_pivot_arc_sweep",
        "sixteen_mux_channel_400khz_pullups_rise_and_sink_trials",
        "battery_pack_ntc_to_charger_ts_thermal_fault_trial",
        "battery_pack_actual_length_and_enclosure_clearance",
        "amplifier_speaker_power_limit_and_thermal_trial",
        "dock_contacts_recess_reverse_polarity_and_current_limit",
    ):
        assert gate in result["missing_system_evidence"]


def test_premium_or_malformed_eight_range_mux_cannot_be_approved():
    """No expensive or wrong-address chip can be hidden behind a cheap cart row."""
    import copy
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    assert "invalid_selected_cheap_range_mux_layout" not in (
        mod.generate(plan)["missing_system_evidence"])
    mutants = []
    wrong_chip = copy.deepcopy(plan)
    wrong_chip["bus"]["mux_ranges"]["channels"][0]["devices"][0]["name"] = "VL53L4CD"
    mutants.append(wrong_chip)
    wrong_addr = copy.deepcopy(plan)
    wrong_addr["bus"]["mux_ranges"]["channels"][7]["devices"][0]["address"] = 0x52
    mutants.append(wrong_addr)
    dropped_lane = copy.deepcopy(plan)
    dropped_lane["bus"]["mux_ranges"]["channels"].pop()
    mutants.append(dropped_lane)
    duplicate_lane = copy.deepcopy(plan)
    duplicate_lane["bus"]["mux_ranges"]["channels"][1]["channel"] = 0
    mutants.append(duplicate_lane)
    swapped_position = copy.deepcopy(plan)
    channels = swapped_position["bus"]["mux_ranges"]["channels"]
    channels[0]["position"], channels[5]["position"] = (
        channels[5]["position"], channels[0]["position"]
    )
    mutants.append(swapped_position)
    missing_position = copy.deepcopy(plan)
    missing_position["bus"]["mux_ranges"]["channels"][4].pop("position")
    mutants.append(missing_position)
    wrong_mux = copy.deepcopy(plan)
    wrong_mux["bus"]["mux_ranges"]["address"] = 0x71
    mutants.append(wrong_mux)
    floating_address = copy.deepcopy(plan)
    floating_address["bus"]["mux_ranges"]["address"] = 112.0
    mutants.append(floating_address)
    for mutant in mutants:
        actual = mod.generate(mutant)
        assert "invalid_selected_cheap_range_mux_layout" in (
            actual["missing_system_evidence"])
        assert not actual["order_released"]


def test_inexpensive_gy530_power_and_mux_levels_are_fleet_purchase_invariant():
    """Never authorize 5V I2C/cheap sensor VIN on an ESP32 3.3V bus."""
    import copy
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    good = mod.generate(plan)
    assert "unsafe_gy530_voltage_or_pin_contract" not in (
        good["missing_system_evidence"])
    mutations = (
        ("module_vin_v", 5),
        ("module_vin_v", True),
        ("upstream_pullup_target_v", 5),
        ("downstream_pullup_target_v", 5),
        ("tca9548a_vcc_v", 5),
        ("modules_per_robot", 7),
        ("selected_chip", "VL53L4CD"),
    )
    for field, value in mutations:
        candidate = copy.deepcopy(plan)
        candidate["range_breakout_power_contract"][field] = value
        report = mod.generate(candidate)
        assert "unsafe_gy530_voltage_or_pin_contract" in (
            report["missing_system_evidence"]), field
        assert not report["order_released"]


def test_current_speaker_sku_and_five_volt_amplifier_cannot_drift():
    """Old round 1W speaker and contradictory VDD must never pass the cart."""
    import copy
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    assert "unresolved_current_two_watt_speaker_contract" not in (
        mod.generate(plan)["missing_system_evidence"])
    mutations = []
    old_round = copy.deepcopy(plan)
    next(x for x in old_round["parts"] if x["id"] == "speaker")[
        "name"] = "8 ohm 1 watt 20 mm round speaker"
    mutations.append(old_round)
    for field, value in (
        ("amplifier_vdd_v", 3.3),
        ("amplifier_vdd_v", True),
        ("speaker_nominal_rating_w", 1),
        ("speaker_nominal_impedance_ohm", 4),
        ("amplifier_ic", "unreviewed"),
        ("physical_release", ""),
    ):
        altered = copy.deepcopy(plan)
        altered["audio_output_power_contract"][field] = value
        mutations.append(altered)
    for altered in mutations:
        report = mod.generate(altered)
        assert "unresolved_current_two_watt_speaker_contract" in (
            report["missing_system_evidence"])
        assert not report["order_released"]


def test_one_robot_cart_projects_all_linked_quantities_without_order_approval():
    import json
    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    fleet = mod.generate(plan)
    one = mod.first_robot_projection(fleet)
    assert (one["robot_count"], one["dock_count"],
            one["shared_station_count"]) == (1, 1, 1)
    assert one["parent_role_count"] == 49
    assert one["linked_decision_count"] == 14
    assert one["motor_variant"] == "unresolved"
    assert one["purchase_approved"] is False
    assert mod.FIRST_ROBOT_ROOM_GATE in one["missing_first_robot_system_evidence"]
    assert "five_robot_integration" not in one[
        "missing_first_robot_system_evidence"]
    pet = {r["id"]: r for r in one["roles"] if r["scope"] == "pet or dock"}
    room = {r["id"]: r for r in one["roles"] if r["scope"] == "shared station"}
    assert pet["cliff_obstacle"]["prototype_target"] == 8
    assert pet["cliff_obstacle"]["conditional_remaining"] == 8
    assert pet["i2c_mux"]["prototype_target"] == 2
    assert pet["xiao_sense"]["prototype_target"] == 1
    # One ordered head is NOT delivered stock and must not be reordered
    # for the first unit while its actual arrival is checked.
    assert pet["xiao_sense"]["ordered_unreceived_not_verified"] == 1
    assert pet["xiao_sense"]["conditional_remaining"] == 0
    # Crucial motor decision: old available steppers are NOT automatically
    # selected and no new missing stepper motors appear as purchases.
    assert pet["stepper"]["prototype_target"] == 0
    assert pet["uln2003"]["prototype_target"] == 0
    # A motor decision cannot erase actual reported stock from owned list.
    assert pet["stepper"]["fleet_reported_owned_not_verified"] == 5
    assert pet["uln2003"]["fleet_reported_owned_not_verified"] == 5
    assert pet["stepper"]["reported_owned_not_verified"] == 0
    assert pet["stepper"]["decision"] == "HOLD MOTOR CHOICE"
    assert room["nfc_game_props"]["prototype_target"] == 0
    assert room["nfc_game_props"]["conditional_remaining"] == 0
    assert room["nfc_game_props"]["decision"] == "OPTIONAL NOT SELECTED, DO NOT BUY"
    linked = {item["id"]: item for item in one["linked_decisions"]}
    assert linked["n20_motor_candidate"]["conditional_one_robot_quantity"] == 2
    assert linked["drv8833_driver_candidate"]["conditional_one_robot_quantity"] == 1
    assert linked["protected_ntc_pack"]["conditional_one_robot_quantity"] == 1
    assert linked["dock_ir_transistor_channels"]["conditional_one_robot_quantity"] == 2
    assert linked["room_nfc_game_tokens"]["conditional_one_robot_quantity"] == 10
    assert not any(d["additive_purchase_authorized"] for d in one["linked_decisions"])
    text = mod.render_first_robot_markdown(fleet)
    assert text.count("## 1.") == 1
    assert text.count("## 2.") == 1
    assert "PROTOTYPE BUYING STATUS: HOLD" in text
    assert "VL53L0X" in text
    assert "First-unit physical and source evidence still required" in text
    assert mod.FIRST_ROBOT_ROOM_GATE in text
    assert "five_robot_integration" not in text


def test_first_robot_projection_rejects_wrong_scope_and_variant():
    import copy
    import json
    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    report = mod.generate(plan)
    different_fleet = copy.deepcopy(report)
    different_fleet["fleet_robots"] = 4
    with pytest.raises(ValueError):
        mod.first_robot_projection(different_fleet)
    unknown = copy.deepcopy(report)
    unknown["physical_motor_variant_in_cart"] = "fantasy"
    with pytest.raises(ValueError):
        mod.first_robot_projection(unknown)




def test_redacted_sense_receipt_corrects_price_without_claiming_complete_project_spend():
    import json

    receipt = json.loads((mod.PLAN.parent / "bom.json").read_text(encoding="utf-8"))
    sense = receipt["items"][0]
    assert "XIAO ESP32S3 Sense" in sense["item"]
    assert sense["quantity"] == 1
    assert sense["unit_usd"] == 13.67
    assert receipt["reported_already_purchased_usd"] == 13.67
    review = receipt["paid_reconciliation"]
    assert review["payment_total_usd"] == 13.67
    assert review["inspected_usable_hardware"] is False
    assert review["all_project_prior_spend_reconciled"] is False
    assert review["redacted_receipts_not_public"] is True
    assert receipt["procurement_authority"] is False


def test_first_robot_bench_samples_do_not_require_completed_robot_first():
    """A sample procurement gate breaks the prototype acceptance deadlock."""
    import json
    report = mod.generate(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    pilot = mod.first_robot_pilot_samples(report)
    rows = {item["id"]: item for item in pilot["roles"]}
    assert len(rows) == 49
    assert pilot["pilot_sample_count"] == 17
    assert pilot["pilot_historical_quoted_subtotal_usd"] == 52.61
    assert pilot["historical_first_unit_budget"] == {
        "first_unit_cap_usd": 300.0,
        "reported_prior_spend_usd": 13.67,
        "historical_combined_before_tax_shipping_usd": 66.28,
        "historical_over_cap_before_tax_shipping_usd": 0.0,
        "current_landed_total_verified": False,
        "historical_over_cap_is_hypothetical": True,
        "all_previous_project_spend_reconciled": False,
        "lowest_complete_compatible_cart_verified": False,
    }
    assert not pilot["whole_first_robot_purchase_approved"]
    assert not pilot["lithium_charging_or_motor_motion_authorized"]
    assert not pilot["actual_current_landed_cost_verified"]
    assert rows["cliff_obstacle"]["pilot_sample_quantity"] == 1
    assert rows["cliff_obstacle"]["source_sku"] == "CJVL53L0XV2"
    assert rows["cliff_obstacle"]["historical_unit_quote_usd"] == 1.50
    assert rows["speaker"]["source_sku"] == "CS20-02P110-04-1X"
    # A bare TSAL6200 LED is not a safe functional dock emitter channel.
    ir = rows["dock_ir_emitter_channels"]
    assert ir["pilot_sample_quantity"] == 2
    assert ir["source_sku"] == "TSAL6200"
    assert ir["sample_is_complete_functional_channel"] is False
    assert ir["missing_for_functional_channel"] == [
        "rated_transistor_driver", "current_limiting",
        "38khz_modulation_and_wiring_validation",
    ]
    assert rows["cliff_obstacle"]["missing_for_functional_channel"] == []
    assert rows["i2c_mux"]["pilot_sample_quantity"] == 2
    assert rows["i2c_mux"]["source_sku"] == "BOB-16784"
    assert rows["i2c_mux"]["historical_unit_quote_usd"] == 6.95
    assert rows["i2c_mux"]["pilot_scope_requirements"]["single_lane_evaluation_quantity"] == 1
    assert rows["i2c_mux"]["pilot_scope_requirements"]["paired_mux_evaluation_quantity"] == 2
    assert rows["cap1188"]["source_sku"] == "SEN-25-020"
    assert rows["apds9960"]["source_sku"] == "SEN-24-027"
    assert rows["ads1115"]["historical_unit_quote_usd"] == 1.50
    assert rows["mcp23017"]["source_sku"] == "COM-05-093"
    assert rows["amp"]["pilot_sample_quantity"] == 1
    assert rows["amp"]["source_sku"] == "MAX98357A-BGA"
    assert rows["amp"]["historical_unit_quote_usd"] == 0.86
    assert rows["bumper"]["pilot_sample_quantity"] == 2
    assert rows["bumper"]["source_sku"] == "D2F-01L3"
    assert rows["bumper"]["historical_unit_quote_usd"] == 2.48


    assert rows["xiao_sense"]["pilot_sample_quantity"] == 0
    assert rows["xiao_sense"]["pilot_action"] == "VERIFY_OWNED_OR_INCOMING_STOCK"
    for ident in ("amg8833", "nfc_game_props"):
        assert rows[ident]["pilot_action"] == "OPTIONAL_NOT_SELECTED_DO_NOT_BUY"
        assert rows[ident]["first_robot_target"] == 0
        assert rows[ident]["conditional_remaining"] == 0
        assert rows[ident]["pilot_sample_quantity"] == 0
        assert rows[ident]["source_sku"] is None
    for ident in ("stepper", "uln2003"):
        assert rows[ident]["pilot_action"] == "HOLD_MOTOR_CHOICE"
        assert rows[ident]["pilot_sample_quantity"] == 0
        assert rows[ident]["possible_stock_not_verified"] == 0
        assert rows[ident]["fleet_reported_owned_not_verified"] == 5
    for ident in (
        "cap_power", "ina226", "max17048", "switch_power",
        "dock_contacts", "assembly", "as5600",
    ):
        assert rows[ident]["pilot_sample_quantity"] == 0
        assert rows[ident]["pilot_action"] == "HOLD_POWER_MOTION_OR_FIT_SELECTION"
    assert "protected_ntc_pack" in pilot["unresolved_linked_decisions"]
    text = mod.render_first_robot_pilot_samples(report)
    assert text.count("## 1.") == 1
    assert text.count("## 2.") == 1
    for ident in ("stepper", "uln2003"):
        assert f"| {rows[ident]['name']} | 0 | 0 | HOLD_MOTOR_CHOICE |" in text
        assert "5 reported owned in fleet ledger (not allocated or inspected)" in text
    for ident in ("amg8833", "nfc_game_props"):
        assert (f"| {rows[ident]['name']} | 0 | 0 | "
                "OPTIONAL_NOT_SELECTED_DO_NOT_BUY | "
                "Deferred optional station role; no purchase required |") in text
    assert "CJVL53L0XV2" in text
    assert "BOB-16784" in text
    assert "52.61" in text
    assert "13.67" in text and "66.28" in text and "0.00" in text
    assert "NOT a current landed quote or purchase approval" in text
    assert "not a physically qualified robot" in text

    # Confirmed DC selection excludes stepper/ULN2003 without altering cart SKUs/subtotal.
    import copy as _copy
    dc_report = _copy.deepcopy(report)
    dc_report["physical_motor_variant_in_cart"] = "dc"
    for row in dc_report["robots"]:
        if row["id"] in ("stepper", "uln2003"):
            row["excluded_from_order_as_alternative"] = True
    dc_pilot = mod.first_robot_pilot_samples(dc_report)
    dc_rows = {x["id"]: x for x in dc_pilot["roles"]}
    for ident in ("stepper", "uln2003"):
        assert dc_rows[ident]["pilot_action"] == "EXCLUDED_MOTOR_ALTERNATIVE"
        assert dc_rows[ident]["fleet_reported_owned_not_verified"] == 5
    base_cart = mod.pilot_supplier_cart(report)
    dc_cart = mod.pilot_supplier_cart(dc_report)
    assert [x["sku"] for x in base_cart["items"]] == [x["sku"] for x in dc_cart["items"]]
    assert base_cart["historical_priced_partial_subtotal_usd"] == dc_cart["historical_priced_partial_subtotal_usd"]



@pytest.mark.parametrize("currency, cap, paid", [
    ("USD", True, 18.87), ("USD", -50, 18.87),
    ("USD", 50, -18.87), ("EUR", 50, 18.87),
    ("USD", 50, float("nan")), ("USD", float("inf"), 18.87),
    ("USD", 50, 18.871),
])
def test_pilot_budget_rejects_untrusted_or_invalid_historical_reference(
    tmp_path, monkeypatch, currency, cap, paid,
):
    import json

    monkeypatch.setattr(mod, "PLAN", tmp_path / "full-feature-plan.json")
    (tmp_path / "prior-paid-ledger.json").write_text(json.dumps({
        "currency": currency, "cap_usd": cap,
        "reported_already_purchased_usd": paid,
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid historical first-unit"):
        mod._historical_pilot_budget(40.41)


def test_pilot_sample_cannot_inherit_approved_sku_from_replaced_sensor():
    """A source-locked sample is never an automatic chip substitution permit."""
    import copy
    import json
    bad = copy.deepcopy(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    next(x for x in bad["parts"] if x["id"] == "cliff_obstacle")[
        "name"
    ] = "VL53L0X unreviewed replacement PCB"
    pilot = mod.first_robot_pilot_samples(mod.generate(bad))
    range_row = next(x for x in pilot["roles"] if x["id"] == "cliff_obstacle")
    assert range_row["pilot_action"] == "HOLD_CHANGED_PART_IDENTITY"
    assert range_row["pilot_sample_quantity"] == 0
    assert range_row["source_url"] is None
    assert not pilot["whole_first_robot_purchase_approved"]



def test_pilot_supplier_rows_never_mutate_canonical_fleet_source_references():
    """Keep unit test samples distinct from production source references.

    A mistaken insertion of a 6-field candidate into SOURCE_REFERENCES
    rewrites every generated five-robot CSV source field. The first robot
    pilot cart must not invalidate the original full fleet register.
    """
    # A same-length tuple can still leak a pilot SKU or supplier URL into
    # the canonical fleet report. Pin the reviewed reference identities.
    assert mod.SOURCE_REFERENCES == {
        "cliff_obstacle": (
            "TENSTAR ROBOT", "CJVL53L0XV2",
            "https://www.aliexpress.com/item/1005008660297436.html",
        ),
        "i2c_mux": ("Generic", "TCA9548A", "https://www.ti.com/product/TCA9548A"),
        "mcp23017": (
            "Generic", "MCP23017", "https://www.microchip.com/en-us/product/MCP23017",
        ),
        "amp": (
            "Generic", "MAX98357A", "https://www.analog.com/en/products/max98357a.html",
        ),
        "speaker": (
            "Challenge Electronics", "CS20-02P110-04-1X",
            "https://www.digikey.com/en/products/detail/challenge-electronics/"
            "CS20-02P110-04-1X/30407069",
        ),
    }
    assert all(len(candidate) == 7
               for candidate in mod.PILOT_SAMPLE_PRODUCTS.values())
    assert all(isinstance(candidate[4], int) and candidate[4] > 0
               for candidate in mod.PILOT_SAMPLE_PRODUCTS.values())
    assert all(candidate[5] is None or isinstance(candidate[5], float)
               for candidate in mod.PILOT_SAMPLE_PRODUCTS.values())
    assert mod.SOURCE_REFERENCES["i2c_mux"][0] == "Generic"
    assert mod.SOURCE_REFERENCES["mcp23017"][0] == "Generic"
    assert mod.PILOT_SAMPLE_PRODUCTS["i2c_mux"][2] == "BOB-16784"


def test_first_robot_reference_is_detached_from_fleet_report():
    """A first-unit consumer cannot rewrite the canonical fleet source."""
    import copy
    import json

    report = mod.generate(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    baseline = copy.deepcopy(report)
    fleet_csv = mod.render_csv(report)
    first = mod.first_robot_projection(report)
    row = next(item for item in first["roles"] if item["id"] == "i2c_mux")
    row["reference_only"].update(
        sku="COM-05-067", url="https://electropeak.com/pilot-only"
    )
    assert report == baseline
    assert mod.render_csv(report) == fleet_csv


@pytest.mark.parametrize("package", [
    None,
    {"units_per_package": None, "package_price_usd": 2.59},
    {"units_per_package": 3, "package_price_usd": None},
])
def test_pilot_cli_keeps_unknown_pack_variants_unpriced(package, monkeypatch, capsys):
    import json

    source = mod.PILOT_SAMPLE_PRODUCTS["amp"]
    variant = source[:6]
    if package is not None:
        variant += (package,)
    monkeypatch.setitem(mod.PILOT_SAMPLE_PRODUCTS, "amp", variant)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--format", "pilot-cart-json"])
    assert mod.main() == 0
    cart = json.loads(capsys.readouterr().out)
    row = next(item for item in cart["items"] if item["id"] == "amp")
    assert row["quantity"] == row["requested_quantity"] == 1
    assert row["historical_line_quote_usd"] is None
    assert cart["historical_priced_partial_subtotal_usd"] == 50.02
    assert "MAX98357A-BGA" in cart["unpriced_skus"]
    if package is None or package["units_per_package"] is None:
        assert row["units_per_package"] is None
        assert row["quantity_packages"] is None
        assert row["delivered_quantity"] is None
        assert row["surplus_quantity"] is None
        assert cart["delivered_component_quantity"] is None
    else:
        assert row["quantity_packages"] == 1
        assert row["delivered_quantity"] == 3
        assert row["surplus_quantity"] == 2
    assert not cart["landed_total_verified"]
    assert not cart["complete_robot_purchase_approved"]


@pytest.mark.parametrize("index,replacement", [
    (2, "UNKNOWN-PACK-VARIANT"),
    (3, "https://www.aliexpress.com/item/unreviewed-pack.html"),
])
def test_pilot_cli_changed_listing_cannot_inherit_pack_quote(
        index, replacement, monkeypatch, capsys):
    import json

    variant = list(mod.PILOT_SAMPLE_PRODUCTS["amp"])
    variant[index] = replacement
    monkeypatch.setitem(mod.PILOT_SAMPLE_PRODUCTS, "amp", tuple(variant))
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--format", "pilot-cart-json"])
    assert mod.main() == 0
    cart = json.loads(capsys.readouterr().out)
    row = next(item for item in cart["items"] if item["id"] == "amp")
    assert row["units_per_package"] is None
    assert row["package_price_usd"] is None
    assert row["historical_line_quote_usd"] is None
    assert row["delivered_quantity"] is None
    assert row["sku"] in cart["unpriced_skus"]


def test_pilot_cli_rounds_requested_parts_up_to_whole_packages(monkeypatch, capsys):
    import json

    source = mod.PILOT_SAMPLE_PRODUCTS["cliff_obstacle"]
    monkeypatch.setitem(mod.PILOT_SAMPLE_PRODUCTS, "cliff_obstacle",
                        (*source[:4], 3, *source[5:]))
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--format", "pilot-cart-json"])
    assert mod.main() == 0
    cart = json.loads(capsys.readouterr().out)
    row = next(item for item in cart["items"] if item["id"] == "cliff_obstacle")
    assert row["requested_quantity"] == 3
    assert row["quantity_packages"] == 2
    assert row["delivered_quantity"] == 4
    assert row["surplus_quantity"] == 1
    assert row["historical_line_quote_usd"] == 5.98
    assert cart["historical_priced_partial_subtotal_usd"] == 55.60


def test_pilot_catalog_changes_leave_canonical_release_views_unchanged(monkeypatch):
    """Exercise actual release rendering rather than only dictionary shapes."""
    import copy
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    report = mod.generate(plan)
    baseline = copy.deepcopy(report)
    canonical_sources = dict(mod.SOURCE_REFERENCES)
    pilot_before = mod.first_robot_pilot_samples(report)
    expected_views = (
        mod.render_csv(report),
        mod.render_markdown(report),
        mod.render_first_robot_markdown(report),
        mod.first_robot_projection(report),
    )
    for ident, source in mod.PILOT_SAMPLE_PRODUCTS.items():
        monkeypatch.setitem(
            mod.PILOT_SAMPLE_PRODUCTS, ident,
            (source[0], source[1], f"DRX693-{ident}",
             f"{source[3]}/drx693-probe", source[4], source[5]),
        )
    pilot_after = mod.first_robot_pilot_samples(report)
    active = {row["id"] for row in pilot_before["roles"] if row["pilot_sample_quantity"]}
    assert active
    for row in pilot_after["roles"]:
        if row["id"] in active:
            assert row["source_sku"] == f"DRX693-{row['id']}"
            assert row["source_url"].endswith("/drx693-probe")
    assert report == baseline
    assert mod.SOURCE_REFERENCES == canonical_sources
    regenerated = mod.generate(plan)
    assert regenerated == baseline
    assert (
        mod.render_csv(regenerated),
        mod.render_markdown(regenerated),
        mod.render_first_robot_markdown(regenerated),
        mod.first_robot_projection(regenerated),
    ) == expected_views


def test_known_supplier_conflicts_are_quote_only_in_both_pilot_views():
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    canonical_mux = next(part for part in plan["parts"] if part["id"] == "i2c_mux")["order_review"]
    report = mod.generate(plan)
    pilot = mod.first_robot_pilot_samples(report)
    rows = {row["id"]: row for row in pilot["roles"]}
    # #506: selected SparkFun BOB-16784 shares canonical identity; COM-05-067 is excluded.
    assert rows["i2c_mux"]["pilot_action"] == "SAMPLE_ONLY_FOR_BENCH_VERIFICATION"
    assert rows["i2c_mux"]["supplier_quote_only_reason"] is None
    assert (
        rows["i2c_mux"]["source_vendor"],
        rows["i2c_mux"]["source_sku"],
        rows["i2c_mux"]["source_url"],
    ) == (canonical_mux["vendor"], canonical_mux["sku"], canonical_mux["product_url"])
    assert rows["i2c_mux"]["pilot_sample_quantity"] == 2
    assert rows["i2c_mux"]["historical_line_quote_usd"] == 13.90
    scope_req = rows["i2c_mux"]["pilot_scope_requirements"]
    assert scope_req["single_lane_evaluation_quantity"] == 1
    assert scope_req["paired_mux_evaluation_quantity"] == 2
    assert "0x70" in scope_req["paired_address_setup"] and "0x71" in scope_req["paired_address_setup"]
    assert any("Qwiic" in item for item in scope_req["required_accessories"])
    assert any("revision" in item for item in scope_req["pre_purchase_and_bench_checks"])
    assert rows["rgb"]["pilot_action"] == "QUOTE_ONLY_SUPPLIER_HOLD"
    assert "product-page status is not a verified checkout" in rows["rgb"]["supplier_quote_only_reason"]
    assert "backorder" not in rows["rgb"]["supplier_quote_only_reason"].lower()
    assert rows["cliff_obstacle"]["pilot_action"] == "SAMPLE_ONLY_FOR_BENCH_VERIFICATION"
    assert rows["cliff_obstacle"]["supplier_quote_only_reason"] is None

    # Historical COM-05-067 stays documented with its PCA9548A/PD548A hold outside totals.
    comparisons = {row["sku"]: row for row in pilot["historical_candidate_comparisons"]}
    assert "COM-05-067" in comparisons
    assert comparisons["COM-05-067"]["status"] == "HISTORICAL_EXPERIMENTAL_COMPARISON_ONLY"
    assert comparisons["COM-05-067"]["included_in_selected_pilot_lines"] is False
    assert comparisons["COM-05-067"]["included_in_pilot_totals"] is False
    assert "PCA9548A/PD548A" in comparisons["COM-05-067"]["supplier_quote_only_reason"]

    # Keep historical comparison quantity and math without authorizing an order.
    cart = mod.pilot_supplier_cart(report)
    assert cart["exact_sku_count"] == 13
    assert cart["component_quantity"] == 17
    assert cart["historical_priced_partial_subtotal_usd"] == 52.61
    assert sorted(cart["supplier_quote_hold_skus"]) == ["BOB-13282"]
    by_sku = {item["sku"]: item for item in cart["items"]}
    assert "BOB-16784" in by_sku
    assert "COM-05-067" not in by_sku
    assert all(not item["purchase_actionable_from_pilot_listing"]
               for item in cart["items"])
    assert by_sku["BOB-16784"]["supplier_quote_only_reason"] is None
    assert "product-page status is not a verified checkout" in by_sku["BOB-13282"]["supplier_quote_only_reason"]
    assert "missing headers" in by_sku["BOB-13282"]["supplier_quote_only_reason"]
    assert by_sku["CJVL53L0XV2"]["supplier_quote_only_reason"] is None
    assert cart["historical_candidate_comparisons"] == pilot["historical_candidate_comparisons"]
    for view in (mod.render_first_robot_pilot_samples(report),
                 mod.render_pilot_supplier_cart(report)):
        assert "BOB-16784" in view
        assert "qty 1 for single-lane evaluation, qty 2 only for paired 0x70/0x71" in view
        assert "Qwiic-to-header pigtails" in view
        assert "Historical/experimental comparison excluded from selected pilot lines and totals" in view
        assert "COM-05-067" in view and "PCA9548A/PD548A" in view
        assert "BOB-13282" in view
        assert "product-page status is not a verified checkout" in view
        assert "backorder" not in view.lower()


def test_pilot_cart_keeps_unverified_manufacturers_distinct_from_stores():
    import json

    cart = mod.pilot_supplier_cart(
        mod.generate(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    )
    by_sku = {row["sku"]: row for row in cart["items"]}
    # Supplier-only listings cannot become maker-verified identities.
    assert by_sku["D2F-01L3"]["checkout_seller_candidate"] == "Newark"
    assert by_sku["D2F-01L3"]["manufacturer_or_brand"] is None
    assert by_sku["CJVL53L0XV2"]["checkout_seller_candidate"] == "AliExpress"
    assert by_sku["CJVL53L0XV2"]["manufacturer_or_brand"] == "TENSTAR ROBOT"
    assert by_sku["COM-05-045"]["manufacturer_or_brand"] is None
    # An explicit exact brand remains independent of the checkout storefront.
    assert by_sku["BOB-16784"]["manufacturer_or_brand"] == "SparkFun"
    assert by_sku["BOB-16784"]["checkout_seller_candidate"] == "SparkFun"
    assert by_sku["CS20-02P110-04-1X"]["manufacturer_or_brand"] == "Challenge Electronics"
    assert by_sku["CS20-02P110-04-1X"]["checkout_seller_candidate"] == "DigiKey"
    assert by_sku["TSOP38438"]["manufacturer_or_brand"] == "Vishay"
    assert by_sku["MAX98357A-BGA"]["manufacturer_or_brand"] == "TENSTAR ROBOT"
    rendered = mod.render_pilot_supplier_cart(
        mod.generate(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    )
    assert "| Newark | unverified | D2F-01L3 |" in rendered
    assert "| AliExpress | TENSTAR ROBOT | CJVL53L0XV2 |" in rendered
    assert "| SparkFun | SparkFun | BOB-16784 |" in rendered
    assert "| DigiKey | Challenge Electronics | CS20-02P110-04-1X |" in rendered


def test_pilot_supplier_cart_exact_skus_prices_and_incomplete_channels():
    import json
    from collections import Counter

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    cart = mod.pilot_supplier_cart(mod.generate(plan))
    assert cart["exact_sku_count"] == 13
    assert cart["component_quantity"] == 17
    assert cart["historical_priced_partial_subtotal_usd"] == 52.61
    assert cart["historical_first_unit_budget"]["reported_prior_spend_usd"] == 13.67
    assert cart["historical_first_unit_budget"]["historical_combined_before_tax_shipping_usd"] == 66.28
    assert cart["historical_first_unit_budget"]["historical_over_cap_before_tax_shipping_usd"] == 0.0
    assert cart["historical_first_unit_budget"]["historical_over_cap_is_hypothetical"]
    assert not cart["historical_first_unit_budget"]["all_previous_project_spend_reconciled"]
    assert not cart["historical_first_unit_budget"]["lowest_complete_compatible_cart_verified"]
    assert not cart["historical_first_unit_budget"]["current_landed_total_verified"]
    assert not cart["landed_total_verified"]
    assert not cart["complete_robot_purchase_approved"]
    assert not cart["lithium_charging_or_motor_motion_authorized"]
    assert cart["unpriced_skus"] == []
    assert "BOB-16784" not in cart["unpriced_skus"]
    assert "COM-05-045" not in cart["unpriced_skus"]
    assert len(set((x["vendor"], x["sku"]) for x in cart["items"])) == 13
    assert Counter(x["vendor"] for x in cart["items"])["ElectroPeak"] == 4
    assert Counter(x["vendor"] for x in cart["items"])["SparkFun"] == 2
    assert Counter(x["vendor"] for x in cart["items"])["TENSTAR ROBOT"] == 2
    assert Counter(x["checkout_seller_candidate"] for x in cart["items"])["DigiKey"] == 3
    groups = {g["checkout_seller_candidate"]: g
              for g in cart["checkout_storefront_groups"]}
    assert len(groups) == 6
    assert groups["AliExpress"]["skus"] == ["CJVL53L0XV2", "MAX98357A-BGA"]
    assert groups["DigiKey"]["skus"] == [
        "CS20-02P110-04-1X", "TSAL6200", "TSOP38438",
    ]
    assert groups["SparkFun"]["skus"] == ["BOB-13282", "BOB-16784"]
    assert groups["ElectroPeak"]["skus"] == sorted(
        x["sku"] for x in cart["items"]
        if x["checkout_seller_candidate"] == "ElectroPeak"
    )
    assert groups["Newark"]["skus"] == ["D2F-01L3"]
    assert all(not x["shipping_consolidation_verified"] for x in groups.values())
    rows = {x["id"]: x for x in cart["items"]}
    assert rows["speaker"]["manufacturer_or_brand"] == "Challenge Electronics"
    assert rows["speaker"]["checkout_seller_candidate"] == "DigiKey"
    assert rows["dock_ir_receivers"]["manufacturer_or_brand"] == "Vishay"
    assert rows["dock_ir_receivers"]["checkout_seller_candidate"] == "DigiKey"
    assert rows["dock_ir_emitter_channels"]["checkout_seller_candidate"] == "DigiKey"
    assert rows["cliff_obstacle"]["quantity"] == 1
    assert rows["i2c_mux"]["quantity"] == 2
    assert rows["i2c_mux"]["sku"] == "BOB-16784"
    assert rows["dock_ir_emitter_channels"]["quantity"] == 2
    assert rows["dock_ir_emitter_channels"][
        "sample_is_complete_functional_channel"] is False
    assert "rated_transistor_driver" in rows[
        "dock_ir_emitter_channels"]["missing_for_functional_channel"]
    assert "cliff_obstacle" in cart["unresolved_roles"]
    assert "i2c_mux" not in cart["unresolved_roles"]
    assert "cap_power" in cart["unresolved_roles"]
    assert "dock_contacts" in cart["unresolved_roles"]
    rendered = mod.render_pilot_supplier_cart(mod.generate(plan))
    assert "13 SKUs; 17 requested parts; 20 parts in quoted packs." in rendered
    assert "Priced-only historical subtotal" in rendered
    assert "6 listing storefronts" in rendered
    assert "| DigiKey | Challenge Electronics | CS20-02P110-04-1X |" in rendered
    assert "| DigiKey | Vishay | TSOP38438 |" in rendered
    assert "shared DigiKey listings do NOT verify a single shipment" in rendered
    assert "13.67" in rendered and "66.28" in rendered and "0.00" in rendered
    assert "hypothetical excess for this incomplete sample selection" in rendered
    assert "NOT PURCHASED sample merchandise" in rendered
    assert "amount already above cap" not in rendered
    assert "Other prior spending, shipping, tax" in rendered
    assert "NOT a current landed quote or purchase approval" in rendered
    assert "0 SKUs have unknown comparable USD price" in rendered
    assert "There is no verified landed total" in rendered
    assert "NOT complete driven dock channels" in rendered





@pytest.mark.parametrize("url", [
    "https://digikey.com.evil.example/item",
    "https://www.digikey.com.evil.example/item",
    "http://www.digikey.com/en/products",
    "https://foo@www.digikey.com/en/products",
    "https://www.digikey.com:443/en/products",
    "https://www.unknown-seller.example/product",
])
def test_pilot_checkout_seller_requires_exact_source_host(url):
    with pytest.raises(ValueError, match="Unrecognized pilot supplier"):
        mod._pilot_checkout_seller_candidate(url)


def test_pilot_cart_exposes_actual_source_and_test_not_hardware_approval():
    import json

    report = mod.generate(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    cart = mod.pilot_supplier_cart(report)
    assert cart["exact_sku_count"] == 13
    for item in cart["items"]:
        assert (mod.ROOT / item["implementation_source"]).is_file()
        assert (mod.ROOT / item["implementation_test"]).is_file()
        assert item["implementation_test"].startswith("code/")
        assert "/tests/" in item["implementation_test"]
        assert item["implementation_state"]
        assert item["tests_executed_on_this_checkout"] is False
    rows = {item["id"]: item for item in cart["items"]}
    assert rows["cliff_obstacle"]["implementation_source"].endswith(
        "TofBus/TofBus.cpp")
    assert rows["amp"]["implementation_source"].endswith(
        "sense_reference_codec.cc")
    # The speaker has a CAD coupon, not a compiled speaker driver. Do not
    # mislabel a physical fit reference as verified firmware.
    assert rows["speaker"]["implementation_source_is_code"] is False
    assert rows["speaker"]["implementation_state"] == "speaker_fit_reference_only"
    assert rows["dock_ir_emitter_channels"][
        "sample_is_complete_functional_channel"] is False
    rendered = mod.render_pilot_supplier_cart(report)
    assert "Engineering source" in rendered
    assert "NOT executed tests" in rendered


def test_pilot_cart_fails_closed_on_invented_implementation_owner(
        tmp_path, monkeypatch):
    import json

    report = mod.generate(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    owners = json.loads((mod.ROOT / "docs/hardware/full-63-role-source-ownership.json")
                        .read_text(encoding="utf-8"))
    owners["pet_roles"]["cliff_obstacle"]["source"] = \
        "../../nonexistent/tof.cpp"
    target = tmp_path / "docs/hardware/full-63-role-source-ownership.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(owners), encoding="utf-8")
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="Missing sample implementation file"):
        mod.pilot_supplier_cart(report)


def test_receipt_url_requires_real_https_host():
    """A URL scheme alone is not a real receipt address."""
    receipt = {"result": "pass", "tested_on": "bench sample",
               "reviewer": "operator", "evidence_url": ""}
    for bad in ("https://", "https:///no-host",
                "https://user@attacker.example/receipt",
                "https://@example.org/receipt",
                "https://:@example.org/receipt",
                "\x00https://example.org/receipt",
                "https://example.org/\x00receipt",
                "https://example.org/\x7freceipt",
                "https://example.org:0/receipt",
                "https://example.org:invalid/receipt",
                "https://example.org/space here"):
        receipt["evidence_url"] = bad
        assert not mod._receipt(receipt), bad
    receipt["evidence_url"] = "https://lab.example.org/receipt/42"
    assert mod._receipt(receipt)


def test_one_robot_power_register_excludes_duplicate_soc_board():
    """Keep a single SoC gauge choice distinct from raw INA226 current."""
    path = (Path(__file__).resolve().parents[2] /
            "docs/hardware/2026-11-16-five-pet-purchase-register.md")
    register = path.read_text(encoding="utf-8")
    bq_rows = [
        row for row in register.splitlines()
        if row.startswith("| BQ24075 power-path source, NO second SoC gauge |")
    ]
    assert len(bq_rows) == 1
    assert "SparkFun Battery Babysitter with BQ27441 is EXCLUDED" in bq_rows[0]
    gauge_rows = [
        row for row in register.splitlines()
        if row.startswith("| `max17048` |")
    ]
    assert len(gauge_rows) == 1
    assert "ONE SoC GAUGE ONLY" in gauge_rows[0]
    assert "separate INA226 is a signed current monitor" in gauge_rows[0]


def test_pilot_supplier_cart_rejects_malformed_source_url(monkeypatch):
    """An HTTPS prefix alone must not authorize a supplier cart link."""
    import json
    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    report = mod.generate(plan)
    original = mod.PILOT_SAMPLE_PRODUCTS["cliff_obstacle"]
    for invalid in ("https://", "https:///missing-host",
                    "https://user@vendor.example/part",
                    "https://vendor.example:invalid/part"):
        monkeypatch.setitem(mod.PILOT_SAMPLE_PRODUCTS, "cliff_obstacle",
                            (*original[:3], invalid, *original[4:]))
        with pytest.raises(ValueError, match="Missing exact supplier"):
            mod.pilot_supplier_cart(report)
    monkeypatch.setitem(mod.PILOT_SAMPLE_PRODUCTS, "cliff_obstacle", original)
    assert mod.pilot_supplier_cart(report)["exact_sku_count"] == 13

def test_public_view_hides_pure_synthetic_receipts():
    """Synthetic unit-test approvals cannot be printed as actual buying permits."""
    eligible = {
        "order_released": True,
        "missing_first_robot_system_evidence": [],
        "robots": [{"approved_for_fleet_purchase": True}],
        "room_pod": [{"approved_for_fleet_purchase": True}],
        "supplemental_decisions": [
            {"id": "linked_power", "reviewed": True, "disposition": "selected"}
        ],
    }
    visible = mod.public_purchase_view(eligible)
    assert visible["order_released"] is False
    assert all(not row["approved_for_fleet_purchase"]
               for row in (*visible["robots"], *visible["room_pod"]))
    assert "live_scoped_purchase_receipts_not_verified" in (
        visible["missing_first_robot_system_evidence"]
    )
    assert visible["supplemental_decisions"][0]["reviewed"] is False
    assert eligible["supplemental_decisions"][0]["reviewed"] is True
    assert eligible["order_released"] is True
    assert mod.public_purchase_view(
        eligible, live_receipts_verified=True
    ) is eligible


def test_regular_cli_json_never_claims_untested_receipts(monkeypatch, capsys):
    """Even supplied evidence cannot print approval without strict live audit."""
    import json
    import sys

    fake = {
        "order_released": True,
        "missing_first_robot_system_evidence": [],
        "robots": [{"approved_for_fleet_purchase": True}],
        "room_pod": [{"approved_for_fleet_purchase": True}],
    }
    monkeypatch.setattr(mod, "generate", lambda plan, evidence: fake)
    monkeypatch.setattr(mod, "cost_quote",
                        lambda report, evidence, scope: {})
    monkeypatch.setattr(sys, "argv", ["procurement_release.py", "--format", "json"])
    assert mod.main() == 0
    visible = json.loads(capsys.readouterr().out)
    assert visible["order_released"] is False
    assert visible["robots"][0]["approved_for_fleet_purchase"] is False


def test_verified_checkout_evidence_is_embedded_in_existing_shopping_lists():
    import json
    report = mod.generate(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    quote = {
        "role_key": "robot:i2c_mux",
        "seller": "Example Seller",
        "sku": "MUX-REV-A",
        "pcb_revision": "A",
        "quantity_packages": 1,
        "units_per_package": 5,
        "package_price_usd": "3.25",
        "quote_reference": "checkout-2026-11-20",
        "quoted_at": "2026-11-20",
        "stock_evidence_url": "https://supplier.example/mux",
    }
    cost = {
        "scope": "first_robot",
        "calculation_complete_not_physical_approval": True,
        "payable_now_cents": 725,
        "prior_paid_orders_cents": 1250,
        "prototype_cumulative_cents": 1975,
        "remaining_under_cap_cents": 28025,
        "reviewed_pack_surplus_units": {"robot:i2c_mux": 3},
    }
    evidence = {
        "lines": [quote],
        "seller_charges": [{
            "seller": "Example Seller",
            "shipping_usd": "0.50",
            "tax_usd": "0.25",
            "duties_usd": "0.00",
            "discount_usd": "0.00",
        }],
    }
    shown_report = mod.attach_verified_checkout_evidence(report, cost, evidence)
    projected = mod.first_robot_projection(shown_report)
    assert projected["verified_checkout_cost"]["payable_now_cents"] == 725
    assert projected["verified_checkout_cost"]["reviewed_pack_surplus_units"] == {
        "robot:i2c_mux": 3
    }
    projected_mux = next(
        row for row in projected["roles"] if row["id"] == "i2c_mux"
    )
    assert projected_mux["verified_checkout_quotes"] == [quote]
    one = mod.render_first_robot_markdown(shown_report)
    full = mod.render_markdown(shown_report)
    for shown in (one, full):
        assert "VERIFIED CHECKOUT EVIDENCE FOR THIS RELEASE" in shown
        assert "Payable now: $7.25" in shown
        assert "Previously paid: $12.50" in shown
        assert "shipping 0.50 USD, tax 0.25 USD" in shown
        assert "Example Seller MUX-REV-A rev A" in shown
        assert "1 package(s) x 5 unit(s) at USD 3.25/package" in shown
        assert ("Reviewed minimum-pack surplus (not allocated stock): "
                "robot:i2c_mux = 3 unit(s).") in shown
        assert "quoted 2026-11-20" in shown
        assert "https://supplier.example/mux" in shown
    assert "Remaining under prototype $300 cap: $280.25" in one
    # The stored quote must preserve its validated role identity. It must
    # never let a different component inherit an unrelated seller receipt.
    bad = {**quote, "role_key": "station:unknown_sensor"}
    with pytest.raises(ValueError, match="unknown shopping role"):
        mod.attach_verified_checkout_evidence(
            report, cost, {**evidence, "lines": [bad]}
        )


def test_landed_cost_markdown_allocations_are_visible_and_not_checkout_prices():
    values = {
        "scope": "evaluation", "calculation_complete_not_physical_approval": True,
        "payable_now_cents": 755, "prior_paid_orders_cents": 1250,
        "prototype_cumulative_cents": 2005, "remaining_under_cap_cents": 27995,
        "material_subtotals_cents": {"robot": 223, "dock": 100, "station": 0},
        "allocated_landed_subtotals_cents": {
            "robot": 521, "dock": 234, "station": 0,
        },
        "within_prototype_cap": True, "prototype_cap_cents": 30000,
        "seller_payable_cents": {"Example": 755}, "errors": [],
        "reviewed_pack_surplus_units": {"robot:i2c_mux": 4},
    }
    shown = mod.cost_quote_markdown(values)
    assert "Robot materials: $2.23" in shown
    assert "Robot allocated landed cost: $5.21" in shown
    assert "Dock allocated landed cost: $2.34" in shown
    assert "Station allocated landed cost: $0.00" in shown
    assert "They are not individual supplier checkout prices." in shown
    assert ("Reviewed minimum-pack surplus (not allocated stock): "
            "robot:i2c_mux = 4 unit(s).") in shown
    values["calculation_complete_not_physical_approval"] = False
    values["allocated_landed_subtotals_cents"] = None
    shown = mod.cost_quote_markdown(values)
    assert "Allocated landed category costs: unknown (incomplete quote)" in shown
    assert "Robot allocated landed cost: $5.21" not in shown
    assert "Robot materials: unknown (incomplete quote)" in shown
    # Even synthetic inconsistent caller data must not make incomplete
    # evidence look like a confirmed supplier checkout or budget balance.
    assert "Payable now: unknown" in shown
    assert "Cumulative prototype spending: unknown" in shown
    assert "Remaining under prototype $300 cap: unknown" in shown
    assert "Partial supplier quote Example: $7.55" in shown
    assert "Reviewed minimum-pack surplus" not in shown


def test_strict_signed_quote_requires_exact_carrier_revision():
    signed = {
        "sku": "SEN-19-006", "pcb_revision": "rev-B",
        "seller": "ElectroPeak",
    }
    quote = {
        "sku": "SEN-19-006", "pcb_revision": "rev-B",
        "seller": "ElectroPeak",
    }
    assert mod.quoted_carrier_matches_signed_role(quote, signed)
    for changed in (
        {"pcb_revision": None},
        {"pcb_revision": ""},
        {"pcb_revision": "rev-A"},
        {"sku": "VL53L4CD-premium"},
        {"seller": "unknown"},
    ):
        altered = {**quote, **changed}
        assert not mod.quoted_carrier_matches_signed_role(altered, signed)

    # A distributor may sell the exact frozen carrier if the signed
    # selection did not separately freeze the retailer.
    manufacturer_signed = {
        "sku": "SEN-19-006", "pcb_revision": "rev-B",
    }
    assert mod.quoted_carrier_matches_signed_role(
        {**quote, "seller": "Distributor"}, manufacturer_signed,
    )
    assert not mod.quoted_carrier_matches_signed_role(
        {**quote, "pcb_revision": "unknown"}, manufacturer_signed,
    )
    assert not mod.quoted_carrier_matches_signed_role(None, signed)
    assert not mod.quoted_carrier_matches_signed_role(quote, None)


def test_fleet_landed_quote_does_not_inherit_first_unit_budget_hold():
    values = {
        "scope": "fleet", "calculation_complete_not_physical_approval": True,
        "payable_now_cents": 6500, "prior_paid_orders_cents": 100,
        "prototype_cumulative_cents": 6600, "remaining_under_cap_cents": None,
        "material_subtotals_cents": {"robot": 6500, "dock": 0, "station": 0},
        "allocated_landed_subtotals_cents": {
            "robot": 6500, "dock": 0, "station": 0,
        },
        "within_prototype_cap": None, "prototype_cap_cents": None,
        "seller_payable_cents": {"Example": 6500}, "errors": [],
    }
    displayed = mod.cost_quote_markdown(values)
    assert "Cumulative fleet spending: $66.00" in displayed
    assert "First-unit $300 cap does not apply" in displayed
    assert "Remaining under prototype $300 cap" not in displayed
    assert "HOLD: cumulative prototype spending" not in displayed
    values["scope"] = "first_robot"
    values["payable_now_cents"] = 31500
    values["prototype_cumulative_cents"] = 31600
    values["within_prototype_cap"] = False
    values["prototype_cap_cents"] = 30000
    values["remaining_under_cap_cents"] = -1600
    first = mod.cost_quote_markdown(values)
    assert "Remaining under prototype $300 cap: -$16.00" in first
    assert "HOLD: cumulative prototype spending exceeds the $300.00 cap" in first
    values["scope"] = "fleet"
    values["calculation_complete_not_physical_approval"] = False
    incomplete = mod.cost_quote_markdown(values)
    assert "Payable now: unknown" in incomplete
    assert "Cumulative fleet spending: unknown" in incomplete

def test_default_deferred_shared_station_options_are_reviewed_without_purchase_receipts():
    """A deferred AMG8833/NFC option must not become a mandatory cart line."""
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    projected = mod.generate(plan)
    decisions = {item["id"]: item for item in projected["supplemental_decisions"]}
    room = {item["id"]: item for item in projected["room_pod"]}
    for option, part in (
        ("room_amg8833", "amg8833"),
        ("room_nfc_game_tokens", "nfc_game_props"),
    ):
        assert room[part]["excluded_from_order_as_optional"] is True
        assert decisions[option]["reviewed"] is True
        assert decisions[option]["disposition"] == "deferred_optional"
        assert decisions[option]["parent_role"] == part
        assert room[part]["effective_selected_fleet_total"] == 0


def test_strict_purchase_cli_requires_five_successful_exact_ci_jobs():
    """Do not allow a future refactor to bypass the independently checked run."""
    import inspect

    source = inspect.getsource(mod.main)
    assert "verified_required_ci_jobs" in source
    assert 'evidence.get("source_ci_run_url"), checked_sha' in source
    assert "if not verified_required_ci_jobs(" in source


def test_first_unit_builder_list_keeps_role_note_and_explicit_unverified_source_cost():
    """Unselected carrier and unquoted checkout stay explicit in the builder list."""
    plan = fixture()
    plan["parts"][0]["notes"] = "Confirm actual 3.3V PCB | pullup revision"
    report = mod.generate(plan)
    projection = mod.first_robot_projection(report)
    cliff = next(x for x in projection["roles"] if x["id"] == "cliff_obstacle")
    assert cliff["notes"] == "Confirm actual 3.3V PCB | pullup revision"
    assert cliff["selected_carrier"] is None
    assert cliff["verified_checkout_quotes"] == []
    shown = mod.render_first_robot_markdown(report)
    assert "| Role note or selection gap |" in shown
    assert r"Confirm actual 3.3V PCB \| pullup revision" in shown
    assert "UNVERIFIED reference only: TENSTAR ROBOT CJVL53L0XV2;" in shown
    assert "UNRESOLVED: exact seller SKU or owned revision not reviewed" in shown
    assert "UNQUOTED: actual delivered seller total unknown" in shown
    assert projection["purchase_approved"] is False


def test_first_unit_49_parent_roles_and_14_child_details_remain_nonadditive():
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    report = mod.generate(plan)
    first = mod.first_robot_projection(report)
    assert first["parent_role_count"] == 49
    assert len(first["linked_decisions"]) == 14
    assert all(x["additive_purchase_authorized"] is False
               for x in first["linked_decisions"])
    shown = mod.render_first_robot_markdown(report)
    assert shown.count("Included in parent; do not duplicate checkout") == 14
    assert shown.count("UNQUOTED separately; parent owns delivered cost") == 14

    # Every linked row must have the same columns as the builder header,
    # including an explicit nonadditive net-order cell.
    import re

    def columns(line):
        return [cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]]

    header = next(line for line in shown.splitlines()
                  if line.startswith("| Scope | Role |"))
    linked_rows = [line for line in shown.splitlines()
                   if line.startswith("| linked detail, never additive |")]
    assert len(linked_rows) == 14
    for line, item in zip(linked_rows, first["linked_decisions"], strict=True):
        fields = columns(line)
        assert len(fields) == len(columns(header)) == 11
        assert fields[4] == "accounted under parent"
        assert fields[5] == ("REVIEWED" if item["reviewed"] else "HOLD DECISION")
        assert fields[6] == "parent " + item["parent_role"]
        assert fields[7] == "Included in parent; do not duplicate checkout"
        assert fields[8] == item["implementation_source"]
        assert fields[9] == ""
        assert fields[10] == "UNQUOTED separately; parent owns delivered cost"
    assert first["purchase_approved"] is False


def test_first_unit_source_owner_paths_cover_all_parent_and_linked_rows():
    """Source ownership labels are auditable but not purchasing receipts."""
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    owners = json.loads((mod.PLAN.parent / "full-63-role-source-ownership.json").read_text(
        encoding="utf-8"
    ))
    result = mod.generate(plan)
    first = mod.first_robot_projection(result)
    assert len(first["roles"]) == 49
    assert len(first["linked_decisions"]) == 14
    for row in first["roles"]:
        group = "pet_roles" if row["scope"] == "pet or dock" else "room_roles"
        owner = owners[group][row["id"]]
        assert row["implementation_source"] == owner["source"]
        assert row["implementation_test"] == owner["host_test"]
        assert row["implementation_state"] == owner["source_state"]
        assert row["remaining_qualification"] == owner["remaining_qualification"]
        assert row["decision"] != "QUALIFIED FIRST ROBOT BOM"
    for row in first["linked_decisions"]:
        owner = owners["linked_roles"][row["id"]]
        assert row["implementation_source"] == owner["source"]
        assert row["implementation_test"] == owner["host_test"]
        assert row["additive_purchase_authorized"] is False
    markdown = mod.render_first_robot_markdown(result)
    assert "| Source entry point, not proof of physical operation |" in markdown
    assert "code/firmware/body/lib/TofBus/TofBus.cpp" in markdown
    assert "SOURCE OWNER NOT RECORDED" not in markdown
    assert first["purchase_approved"] is False


def test_fleet_supplier_reference_header_cannot_charge_linked_parts_twice():
    """Historical shopping research must not invite duplicate parent checkout."""
    report = mod.generate(fixture())
    shown = mod.render_markdown(report)
    assert "42 pet/dock parent roles, 7 shared-station parent roles" in shown
    assert "14 linked decisions ALREADY COVERED BY THEIR PARENTS" in shown
    assert "Do not add the 14 to the parent quantities" in shown
    assert "plus 14 separately orderable" not in shown
    assert "2026-11-16-five-pet-purchase-register.md" in shown
    assert "HOLD" in shown


def test_all_63_role_source_and_host_test_paths_exist():
    """Buying traceability must never point to removed source or host tests."""
    import json

    ownership = json.loads((mod.ROOT / "docs/hardware/full-63-role-source-ownership.json").read_text(
        encoding="utf-8"
    ))
    groups = ("pet_roles", "room_roles", "linked_roles")
    assert [len(ownership[group]) for group in groups] == [42, 7, 14]
    for group in groups:
        for role, evidence in ownership[group].items():
            for key in ("source", "host_test"):
                relative = evidence.get(key)
                assert isinstance(relative, str) and relative, (group, role, key)
                assert (mod.ROOT / relative).is_file(), (group, role, key, relative)
    # File existence is NOT an energized hardware or shopping receipt.


def _synthetic_first_unit_net_order(report, *, inspected_role, inspected,
                                     power_mode="complete_kit"):
    """Presentation fixture only: never represents a signed purchase release."""
    needed, categories = mod.cost_requirements(report, "first_robot")
    needed, _ = mod.power_cost_requirements(needed, categories, power_mode)
    applied = dict(needed)
    applied[inspected_role] -= inspected
    assert applied[inspected_role] >= 0
    synthetic_cost = {
        "calculation_complete_not_physical_approval": True,
        "scope": "first_robot", "payable_now_cents": 0,
        "prior_paid_orders_cents": 0, "prototype_cumulative_cents": 0,
        "remaining_under_cap_cents": 5000, "seller_charges": [],
        "quoted_units_applied_to_roles": applied,
    }
    synthetic_evidence = {
        "power_package_mode": power_mode,
        "inventory": [{"role_key": inspected_role,
                       "installation_disposition": "accepted_for_installation",
                       "usable_allocated": inspected}],
        "lines": [], "seller_charges": [],
    }
    return mod.attach_verified_checkout_evidence(
        report, synthetic_cost, synthetic_evidence
    )


@pytest.mark.parametrize("reported,unverified_gap", [(0, 8), (1, 7)])
def test_first_unit_audited_net_order_avoids_inspected_stock_duplicate(
    reported, unverified_gap
):
    """New inspected stock and previously reported stock both credit once."""
    p = fixture()
    p["parts"][0]["reported_owned_total"] = reported
    original = mod.generate(p)
    attached = _synthetic_first_unit_net_order(
        original, inspected_role="robot:cliff_obstacle", inspected=1
    )
    one = mod.first_robot_projection(attached)
    sensor = next(row for row in one["roles"] if row["id"] == "cliff_obstacle")
    assert sensor["verified_inspected_first_unit"] == 1
    assert sensor["conditional_remaining"] == unverified_gap
    # The actual landed-cost accountant, unlike reported stock, has credited
    # the one inspected unit; do not deduct overlapping reports a second time.
    assert sensor["verified_checkout_order_units"] == 7
    shown = mod.render_first_robot_markdown(attached)
    assert "Preinspection gap if unverified stock works" in shown
    assert "Audited net units to order" in shown
    assert f"| 8 | {unverified_gap} | 7 |" in shown
    assert one["purchase_approved"] is False


def test_first_unit_split_power_reports_children_not_another_parent_kit():
    import json

    report = mod.generate(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    inspected_child = "bq24075_charger_candidate"
    attached = _synthetic_first_unit_net_order(
        report, inspected_role="robot:cap_power:" + inspected_child,
        inspected=1, power_mode="separate_components"
    )
    power = next(
        row for row in mod.first_robot_projection(attached)["roles"]
        if row["id"] == "cap_power"
    )
    assert power["verified_checkout_order_units"] is None
    assert power["verified_power_component_order_units"] == {
        key: (0 if key == inspected_child else 1) for key in mod.POWER_CHILDREN
    }
    shown = mod.render_first_robot_markdown(attached)
    assert "Separate power components:" in shown
    assert "bq24075_charger_candidate=0" in shown
    assert "polarized_battery_connector=1" in shown
    assert "NOT A POWERED OR MOVING" not in shown
    assert "PROTOTYPE BUYING STATUS: HOLD" in shown


def test_first_unit_no_receipts_never_invents_a_net_purchase_quantity():
    report = mod.generate(fixture())
    projected = mod.first_robot_projection(report)
    sensor = next(
        row for row in projected["roles"] if row["id"] == "cliff_obstacle"
    )
    assert sensor["conditional_remaining"] == 8
    assert sensor["verified_checkout_order_units"] is None
    shown = mod.render_first_robot_markdown(report)
    assert "NOT AUDITED" in shown
    assert "PROTOTYPE BUYING STATUS: HOLD" in shown


def test_first_unit_rejects_mismatched_audited_net_map():
    report = mod.generate(fixture())
    required, categories = mod.cost_requirements(report, "first_robot")
    required, _ = mod.power_cost_requirements(
        required, categories, "complete_kit"
    )
    bad_cost = {
        "calculation_complete_not_physical_approval": True,
        "scope": "first_robot",
        "quoted_units_applied_to_roles": {
            **required, "robot:unselected": 1
        },
    }
    with pytest.raises(ValueError, match="Audited net order units"):
        mod.attach_verified_checkout_evidence(
            report, bad_cost,
            {"power_package_mode": "complete_kit",
             "inventory": [], "lines": [], "seller_charges": []}
        )


@pytest.mark.parametrize("power_mode", ["complete_kit", "separate_components"])
def test_fleet_checkout_attachment_preserves_scope(power_mode):
    """A fleet checkout is not constrained by the first-unit count."""
    import json

    report = mod.generate(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    required, categories = mod.cost_requirements(report, "fleet")
    required, _ = mod.power_cost_requirements(required, categories, power_mode)
    assert required["robot:cliff_obstacle"] == 40
    cost = {
        "calculation_complete_not_physical_approval": True,
        "scope": "fleet",
        "quoted_units_applied_to_roles": required,
    }
    evidence = {
        "power_package_mode": power_mode,
        "inventory": [], "lines": [], "seller_charges": [],
    }
    attached = mod.attach_verified_checkout_evidence(report, cost, evidence)
    assert attached["verified_checkout_cost"]["scope"] == "fleet"
    assert all("verified_checkout_order_units" not in part
               for part in attached["robots"])
    assert all("verified_power_component_order_units" not in part
               for part in attached["robots"])
    assert report.get("verified_checkout_cost") is None
    bad = {**cost, "quoted_units_applied_to_roles": {
        **required, "robot:cliff_obstacle": 41,
    }}
    with pytest.raises(ValueError, match="Audited net order units"):
        mod.attach_verified_checkout_evidence(report, bad, evidence)
    # A fleet-sized quantity is still invalid in the first-unit scope.
    with pytest.raises(ValueError, match="Audited net order units"):
        mod.attach_verified_checkout_evidence(
            report, {**cost, "scope": "first_robot"}, evidence
        )


def test_separate_dock_pieces_are_costed_once_and_station_aliases_are_not():
    report = mod.generate(fixture())
    for item in report["supplemental_decisions"]:
        if item["id"] in ("dock_5v_adapter", "dock_ir_transistor_channels", "room_scd40"):
            item.update(reviewed=True, disposition="selected")
    for scope, count in (("first_robot", 1), ("fleet", 5)):
        required, categories = mod.cost_requirements(report, scope)
        assert required["dock:dock_5v_adapter"] == count
        assert required["dock:dock_ir_transistor_channels"] == count * 2
        assert categories["dock:dock_5v_adapter"] == "dock"
        assert "station:room_scd40" not in required
    for item in report["supplemental_decisions"]:
        item["disposition"] = "included_in_parent"
    assert not set(mod.DOCK_LINKED_COST_ROLES) & set(mod.cost_requirements(report, "fleet")[0])


def test_dock_kit_and_station_aliases_require_exact_parent_binding():
    carrier = {"vendor": "generic", "sku": "parent", "pcb_revision": "A"}
    child = {"id": "dock_5v_adapter", "quantity_per_kit": 1, **carrier}
    c13 = {"id": "dock_c13_mains_cord", "quantity_per_kit": 1, **carrier}
    p1j = {"id": "dock_p1j_dc_harness", "quantity_per_kit": 1, **carrier}
    dock = {"id": child["id"], "parent_role": "dock_fixture", "disposition": "selected"}
    station = {"id": "room_scd40", "parent_role": "scd40", "disposition": "selected"}
    report = {"supplemental_decisions": [dock, station]}
    line = {"role_key": "dock:dock_fixture", "kit_components": []}
    adapter_line = {
        "role_key": "dock:dock_5v_adapter",
        "kit_components": [c13, p1j],
    }
    evidence = {
        "parts": {"dock_fixture": dict(carrier)},
        "room_pod": {"scd40": dict(carrier)},
        "supplemental_decisions": {
            dock["id"]: {"replacement_sku": "parent"},
            station["id"]: dict(carrier),
        },
        "costs": {"lines": [line, adapter_line]},
    }
    assert mod.linked_parent_checkout_failures(report, evidence) == []
    line["kit_components"] = [child]
    assert any("duplicate dock" in e for e in mod.linked_parent_checkout_failures(
        report, evidence
    ))
    dock["disposition"] = "included_in_parent"
    line["kit_components"] = [child, c13, p1j]
    evidence["costs"]["lines"] = [line]
    assert mod.linked_parent_checkout_failures(report, evidence) == []
    line["kit_components"] = [child, child, c13, p1j]
    assert mod.linked_parent_checkout_failures(report, evidence)
    line["kit_components"] = [{**child, "quantity_per_kit": 2}, c13, p1j]
    assert any("unverified included dock component" in e
               for e in mod.linked_parent_checkout_failures(report, evidence))

    # A received inventory kit duplicating a separate component must fail
    # even when the checkout lines row itself contains no duplicate entry.
    dock["disposition"] = "selected"
    line["kit_components"] = []
    evidence["costs"]["lines"] = [line, adapter_line]
    evidence["costs"]["inventory"] = [
        {"role_key": "dock:dock_fixture", "kit_components": [child]},
    ]
    assert any("duplicate dock" in e
               for e in mod.linked_parent_checkout_failures(report, evidence))

    dock["disposition"] = "included_in_parent"
    evidence["costs"]["inventory"] = []
    evidence["costs"]["lines"] = [line]
    line["kit_components"] = [child, c13, p1j]
    evidence["supplemental_decisions"]["room_scd40"]["pcb_revision"] = "B"
    assert any("station alias" in e for e in mod.linked_parent_checkout_failures(
        report, evidence
    ))


def test_dock_power_cord_and_p1j_harness_missing_included_and_separate():
    """#509: each powered dock tracks grounded C13 cord and P1J DC harness."""
    carrier = {"vendor": "MEAN WELL", "sku": "GST18A05-P1J", "pcb_revision": "A"}
    c13 = {"id": "dock_c13_mains_cord", "quantity_per_kit": 1, **carrier}
    p1j = {"id": "dock_p1j_dc_harness", "quantity_per_kit": 1, **carrier}
    dock = {"id": "dock_5v_adapter", "parent_role": "dock_fixture", "disposition": "selected"}
    report = {"supplemental_decisions": [dock]}
    base = {
        "parts": {"dock_fixture": dict(carrier)},
        "room_pod": {},
        "supplemental_decisions": {"dock_5v_adapter": {"replacement_sku": "GST18A05-P1J"}},
    }
    missing = {**base, "costs": {"lines": [
        {"role_key": "dock:dock_fixture", "kit_components": []},
        {"role_key": "dock:dock_5v_adapter", "kit_components": []},
    ]}}
    errs = mod.linked_parent_checkout_failures(report, missing)
    assert any("dock_c13_mains_cord: missing" in e for e in errs)
    assert any("dock_p1j_dc_harness: missing" in e for e in errs)

    separate = {**base, "costs": {"lines": [
        {"role_key": "dock:dock_fixture", "kit_components": []},
        {"role_key": "dock:dock_5v_adapter", "kit_components": []},
        {"role_key": "dock:dock_c13_mains_cord", **carrier},
        {"role_key": "dock:dock_p1j_dc_harness", **carrier},
    ]}}
    assert mod.linked_parent_checkout_failures(report, separate) == []

    dup = {**base, "costs": {"lines": [
        {"role_key": "dock:dock_fixture", "kit_components": []},
        {"role_key": "dock:dock_5v_adapter", "kit_components": [c13, p1j]},
        {"role_key": "dock:dock_c13_mains_cord", **carrier},
    ]}}
    assert any(
        "dock_c13_mains_cord: duplicate included and separate" in e
        for e in mod.linked_parent_checkout_failures(report, dup)
    )


@pytest.mark.parametrize("stage", [
    "allocate_md", "allocate_csv", "generate_md", "generate_csv",
    "move_md", "move_csv", "validate", "success",
])
def test_documented_regeneration_failure_boundaries(tmp_path, monkeypatch, stage):
    """Execute the documented command with real files and injected shell failures."""
    import re

    root = mod.PLAN.parents[2]
    readme = (root / "code/README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```sh\n(.*?)```", readme, re.S)
    regen = next(b for b in blocks if "--format markdown" in b and "mv " in b)

    hw_dir = tmp_path / "docs/hardware"
    hw_dir.mkdir(parents=True)
    md_path = hw_dir / "complete-shopping-checklist.md"
    csv_path = hw_dir / "fleet-components.csv"
    sentinel_md = b"# existing HOLD checklist\n"
    sentinel_csv = b"role,hold\npack,HOLD\n"
    md_path.write_bytes(sentinel_md)
    csv_path.write_bytes(sentinel_csv)

    code_dir = tmp_path / "code"
    code_dir.mkdir()
    marker = tmp_path / "pytest_ran"
    monkeypatch.setenv("FAILURE_STAGE", stage)
    monkeypatch.setenv("VALIDATION_MARKER", str(marker))
    shell = r'''
python3() {
    case "$*" in
        *"-m pytest"*)
            touch "$VALIDATION_MARKER"
            [ "$FAILURE_STAGE" != validate ] || return 19 ;;
        *"--format markdown"*)
            [ "$FAILURE_STAGE" != generate_md ] || return 19
            printf '# generated checklist\n' ;;
        *"--format csv"*)
            [ "$FAILURE_STAGE" != generate_csv ] || return 19
            printf 'role,quantity\nrobot,1\n' ;;
        *) return 90 ;;
    esac
}
uv() { shift 3; python3 "$@"; }
mktemp() {
    case "$FAILURE_STAGE:$1" in
        allocate_md:*complete-shopping*|allocate_csv:*fleet-components*) return 17 ;;
    esac
    command mktemp "$@"
}
mv() {
    case "$FAILURE_STAGE:$2" in
        move_md:*complete-shopping*|move_csv:*fleet-components*) return 18 ;;
    esac
    command mv "$@"
}
'''
    result = subprocess.run(
        ["bash", "-c", shell + regen],
        cwd=tmp_path if "python3 code/scripts/" in regen else code_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode == 0) is (stage == "success"), result.stderr
    assert md_path.read_bytes() == (
        b"# generated checklist\n" if stage in {"move_csv", "validate", "success"}
        else sentinel_md
    )
    assert csv_path.read_bytes() == (
        b"role,quantity\nrobot,1\n" if stage in {"validate", "success"} else sentinel_csv
    )
    assert marker.exists() is (stage in {"validate", "success"})
    if stage in {"move_md", "move_csv", "validate"}:
        assert "Review both generated files" in result.stderr
    leftover_temps = [p.name for p in hw_dir.iterdir() if p.name.startswith(".")]
    assert leftover_temps == []


@pytest.mark.parametrize("invalid_first", [None, False, {}, {"result": "fail"}])
def test_explicit_invalid_first_observer_cannot_fall_back_to_fleet(invalid_first):
    plan = fixture()
    passed = {"result": "pass", "evidence_url": "https://example.org/trial",
              "tested_on": "test-only", "reviewer": "fixture"}
    system = {"room_pod_usb_serial_and_five_pet_observers": passed}
    fallback = mod.generate(plan, {"system": system})
    assert mod.FIRST_ROBOT_ROOM_GATE not in fallback["missing_first_robot_system_evidence"]
    system[mod.FIRST_ROBOT_ROOM_GATE] = invalid_first
    blocked = mod.generate(plan, {"system": system})
    assert mod.FIRST_ROBOT_ROOM_GATE in blocked["missing_first_robot_system_evidence"]


@pytest.mark.parametrize("parent,linked", [
    ("amg8833", "room_amg8833"),
    ("nfc_game_props", "room_nfc_game_tokens"),
])
def test_deferred_station_with_explicit_incomplete_room_receipts_is_held(parent, linked):
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    default = mod.generate(plan)
    blocker = "invalid_deferred_room_receipts:" + parent
    assert blocker not in default["missing_system_evidence"]
    report = mod.generate(plan, {"room_pod": {parent: {}}})
    assert blocker in report["missing_system_evidence"]
    assert blocker in report["missing_first_robot_system_evidence"]
    decisions = {row["id"]: row for row in report["supplemental_decisions"]}
    assert decisions[linked]["disposition"] == "deferred_optional"
    assert mod.conditional_station_decision_ids({parent, "room_controller"}) == {linked}


@pytest.mark.parametrize("paid_token", [
    "13.6700000000000001", "0.000000000000000000000000000000001",
    "49.999999999999999999",
])
def test_historical_pilot_rejects_binary_float_hidden_subcent(
    tmp_path, monkeypatch, paid_token,
):
    monkeypatch.setattr(mod, "PLAN", tmp_path / "full-feature-plan.json")
    payload = (
        '{"currency":"USD","cap_usd":300,"reported_already_purchased_usd":'
        + paid_token + ',"paid_reconciliation":{"payment_total_usd":13.67}}'
    )
    (tmp_path / "bom.json").write_text(payload, encoding="utf-8")
    (tmp_path / "prior-paid-ledger.json").write_text(payload, encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid historical first-unit"):
        mod._historical_pilot_budget(40.41)
    with pytest.raises(ValueError):
        mod._documented_prior_spend_baseline()


@pytest.mark.parametrize("cap, paid", [("300.01", "13.67"), ("300.00", "13.66")])
def test_historical_pilot_rejects_cap_and_paid_floor_drift(tmp_path, monkeypatch, cap, paid):
    monkeypatch.setattr(mod, "PLAN", tmp_path / "full-feature-plan.json")
    payload = (
        '{"currency":"USD","cap_usd":' + cap
        + ',"reported_already_purchased_usd":' + paid
        + ',"paid_reconciliation":{"payment_total_usd":13.67}}'
    )
    (tmp_path / "prior-paid-ledger.json").write_text(payload, encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid historical first-unit"):
        mod._historical_pilot_budget(286.33)


def test_historical_pilot_exact_cents_preserve_budget_output(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "PLAN", tmp_path / "full-feature-plan.json")
    payload = (
        '{"currency":"USD","cap_usd":300.00,"reported_already_purchased_usd":'
        '13.6700,"paid_reconciliation":{"payment_total_usd":13.6700}}'
    )
    (tmp_path / "bom.json").write_text(payload, encoding="utf-8")
    (tmp_path / "prior-paid-ledger.json").write_text(payload, encoding="utf-8")
    for sample, expected in ((286.32, 299.99), (286.33, 300.00)):
        boundary = mod._historical_pilot_budget(sample)
        assert boundary["historical_combined_before_tax_shipping_usd"] == expected
        assert boundary["historical_over_cap_before_tax_shipping_usd"] == 0
        assert not boundary["current_landed_total_verified"]
    out = mod._historical_pilot_budget(286.34)
    assert out["historical_combined_before_tax_shipping_usd"] == 300.01
    assert out["historical_over_cap_before_tax_shipping_usd"] == 0.01
    assert mod._documented_prior_spend_baseline()["known_paid_cents"] == 1367


@pytest.mark.parametrize("bom_mode", ["absent", "poisoned_penny"])
def test_drx131_canonical_prior_ledger_ignores_archived_bom(
    tmp_path, monkeypatch, capsys, bom_mode,
):
    import json
    import shutil
    import sys

    src_hw = Path(__file__).resolve().parents[2] / "docs/hardware"
    for fname in ("full-feature-plan.json", "full-63-role-source-ownership.json", "prior-paid-ledger.json"):
        shutil.copy(src_hw / fname, tmp_path / fname)
    if bom_mode == "poisoned_penny":
        (tmp_path / "bom.json").write_text(
            json.dumps({
                "currency": "USD",
                "cap_usd": 50,
                "reported_already_purchased_usd": "0.01",
                "paid_reconciliation": {"payment_total_usd": "0.01", "all_project_prior_spend_reconciled": True},
            }),
            encoding="utf-8",
        )
    monkeypatch.setattr(mod, "PLAN", tmp_path / "full-feature-plan.json")
    report = mod.generate(json.loads((tmp_path / "full-feature-plan.json").read_text(encoding="utf-8")))
    one_cent_costs = {
        "power_package_mode": "complete_kit",
        "paid_orders_complete": True,
        "lines": [],
        "seller_charges": [],
        "paid_orders": [{
            "order_reference": "fake-penny",
            "total_paid_usd": "0.01",
            "allocations": [{"role_key": "robot:xiao_sense", "quantity": 1}],
        }],
    }
    quoted = mod.cost_quote(report, {"costs": one_cent_costs}, "evaluation")
    assert quoted["documented_prior_paid_minimum_cents"] == 1367
    assert quoted["prior_paid_orders_cents"] is None
    assert any("Cannot reconcile confirmed Sense payment" in e for e in quoted["errors"])

    pilot_q = mod.pilot_landed_cost(report, {"pilot_costs": {**one_cent_costs, "scope": "pilot_samples", "lines": []}})
    assert pilot_q["documented_prior_paid_minimum_cents"] == 1367
    assert pilot_q["prior_paid_orders_cents"] is None
    assert any("omits the confirmed Sense payment" in e for e in pilot_q["errors"])

    baseline = mod._documented_prior_spend_baseline()
    assert baseline["known_paid_cents"] == 1367
    assert baseline["all_prior_spending_reconciled"] is False

    from types import SimpleNamespace
    ev_path = tmp_path / "ev.json"
    ev_path.write_text(json.dumps({"costs": one_cent_costs}), encoding="utf-8")
    monkeypatch.setitem(
        sys.modules,
        "verify_procurement_receipts",
        SimpleNamespace(
            audit_release=lambda *_a, **_kw: [],
            checkout_sha=lambda: "0" * 40,
            verified_required_ci_jobs=lambda *_a, **_kw: True,
        ),
    )
    monkeypatch.setattr(mod, "stock_carrier_failures", lambda *_a, **_kw: [])
    monkeypatch.setattr(
        mod, "first_robot_projection",
        lambda _r: {"purchase_approved": True, "documented_prior_paid_cents": 1367, "all_prior_spending_reconciled": False, "roles": [], "linked_decisions": []},
    )
    monkeypatch.setattr(
        sys, "argv",
        ["procurement_release.py", "--evidence", str(ev_path),
         "--require-first-robot", "--format", "first-robot-json"],
    )
    assert mod.main() == 2
    assert "confirmed Sense payment is absent" in capsys.readouterr().err


@pytest.mark.parametrize("group", ["lines", "inventory"])
@pytest.mark.parametrize("mutation", ["valid", "selected", "wrong_parent", "connector_revision"])
def test_complete_power_kit_binding_includes_inspected_inventory(group, mutation):
    carrier = {"vendor": "generic", "sku": "plug", "pcb_revision": "A"}
    parent = {"connector_selected_carrier": dict(carrier)}
    decisions = {
        ident: {"disposition": "included_in_parent", "replacement_sku": "kit"}
        for ident in mod.POWER_CHILDREN[:3]
    }
    row = {
        "role_key": mod.POWER_PARENT_ROLE, "sku": "kit",
        "kit_components": [
            {"id": ident, "quantity_per_kit": 1, **carrier}
            for ident in mod.POWER_CHILDREN
        ],
    }
    if mutation == "selected":
        decisions[mod.POWER_CHILDREN[0]]["disposition"] = "selected"
    elif mutation == "wrong_parent":
        decisions[mod.POWER_CHILDREN[0]]["replacement_sku"] = "other-kit"
    elif mutation == "connector_revision":
        parent["connector_selected_carrier"]["pcb_revision"] = "B"
    evidence = {
        "parts": {"cap_power": parent},
        "supplemental_decisions": decisions,
        "costs": {"power_package_mode": "complete_kit", group: [row]},
    }
    errors = mod.linked_parent_checkout_failures({}, evidence)
    if mutation == "valid":
        assert errors == []
    elif mutation == "connector_revision":
        assert "power kit connector not independently selected" in errors
    else:
        assert any("power kit lacks signed linked inclusion" in error for error in errors)

@pytest.mark.parametrize("quantity", [10_001, 10**1000])
def test_procurement_rejects_oversized_design_and_stock_counts(quantity):
    plan = fixture()
    plan["parts"][0]["per_robot"] = quantity
    with pytest.raises(ValueError, match="unit bound"):
        mod.generate(plan)

    plan = fixture()
    plan["room_pod"]["modules"][0]["quantity_per_room"] = quantity
    with pytest.raises(ValueError, match="unit bound"):
        mod.generate(plan)

    plan = fixture()
    plan["parts"][0]["reported_owned_total"] = quantity
    with pytest.raises(ValueError, match="unit bound"):
        mod.generate(plan)


def test_procurement_bounds_derived_fleet_quantity():
    plan = fixture()
    plan["parts"][0]["per_robot"] = 2_001
    with pytest.raises(ValueError, match="fleet_total.*unit bound"):
        mod.generate(plan)

    plan["parts"][0]["per_robot"] = 8
    report = mod.generate(plan)
    assert report["robots"][0]["fleet_total"] == 40


@pytest.mark.parametrize("scope", ["first_robot", "fleet"])
@pytest.mark.parametrize("mutation", [
    "valid", "unresolved_motor", "remove_assembly", "remove_dock_contacts",
    "remove_scd40", "remove_conditional_amg8833", "reduce_tof",
])
def test_full_checkout_cannot_price_away_required_scope(scope, mutation):
    """A complete synthetic price ledger for a shortened BOM is still incomplete."""
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    if mutation in {"remove_assembly", "remove_dock_contacts"}:
        ident = mutation.removeprefix("remove_")
        plan["parts"] = [row for row in plan["parts"] if row["id"] != ident]
    elif mutation in {"remove_scd40", "remove_conditional_amg8833"}:
        ident = "scd40" if mutation == "remove_scd40" else "amg8833"
        room = plan["room_pod"]
        room["modules"] = [row for row in room["modules"] if row["id"] != ident]
    elif mutation == "reduce_tof":
        next(row for row in plan["parts"]
             if row["id"] == "cliff_obstacle")["per_robot"] = 7

    report = mod.generate(plan)
    if mutation != "unresolved_motor":
        # Select a hypothetical costing variant only. No physical receipts
        # are supplied and no purchase approval is asserted.
        report["physical_motor_variant_in_cart"] = "stepper"
    else:
        assert report["physical_motor_variant_in_cart"] == "unresolved"
    required, categories = mod.cost_requirements(report, scope)
    required, _ = mod.power_cost_requirements(
        required, categories, "separate_components",
    )
    # Supply exactly all roles the cost projection asks for. These synthetic
    # stock records isolate scope coverage from price or seller failures.
    inventory = [
        {
            "role_key": role, "usable_allocated": qty,
            "installation_disposition": "accepted_for_installation",
            "acquisition_kind": "already_owned",
            "inspection_receipt_url": "https://example.org/fixture/" + role,
        }
        for role, qty in required.items() if qty
    ]
    sense = next(row for row in inventory if row["role_key"] == "robot:xiao_sense")
    sense["usable_allocated"] -= 1
    if not sense["usable_allocated"]:
        inventory.remove(sense)
    inventory.append({
        "role_key": "robot:xiao_sense", "usable_allocated": 1,
        "acquisition_kind": "paid_order", "order_reference": "sense-fixture",
        "inspection_receipt_url": "https://example.org/fixture/paid-sense",
    })
    evidence = {"costs": {
        "scope": scope, "currency": "USD",
        "power_package_mode": "separate_components",
        "paid_orders_complete": True,
        "paid_orders": [{
            "order_reference": "sense-fixture", "total_paid_usd": "13.67",
            "allocations": [{"role_key": "robot:xiao_sense", "quantity": 1}],
        }],
        "inventory": inventory, "lines": [], "seller_charges": [],
    }}
    cost = mod.cost_quote(report, evidence, scope)
    assert cost["prior_paid_orders_cents"] == 1367
    assert cost["unaccounted_roles"] == []
    assert not report["order_released"]
    if mutation == "valid":
        assert cost["calculation_complete_not_physical_approval"] is True, cost["errors"]
        assert cost["payable_now_cents"] == 0
        assert cost["prototype_cumulative_cents"] == 1367
        return
    assert cost["calculation_complete_not_physical_approval"] is False
    assert cost["payable_now_cents"] is None
    assert cost["prototype_cumulative_cents"] is None
    assert cost["remaining_under_cap_cents"] is None
    assert cost["allocated_landed_subtotals_cents"] is None
    assert cost["within_prototype_cap"] is (False if scope == "first_robot" else None)
    message = ("unresolved drivetrain selection" if mutation == "unresolved_motor"
               else "Incomplete full checkout scope")
    assert any(message in error for error in cost["errors"])
    assert "Payable now: unknown" in mod.cost_quote_markdown(cost)


@pytest.mark.parametrize("role, replacement", [
    ("cliff_obstacle", "VL53L0X or VL53L4CD"),
    ("cliff_obstacle", "VL53L0X or VL6180X"),
    ("imu", "MPU6050 or BerryIMU"),
])
def test_drx723_changed_selected_sensor_is_held_in_release(role, replacement):
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    next(row for row in plan["parts"] if row["id"] == role)["name"] = replacement
    report = mod.generate(plan)
    row = next(item for item in report["robots"] if item["id"] == role)
    assert "unapproved_selected_sensor_identity" in row["missing_part_evidence"]
    assert not report["order_released"]
    assert not mod.first_robot_projection(report)["purchase_approved"]


@pytest.mark.parametrize("role, field, value", [
    ("cliff_obstacle", "model", "VL53L4CD"),
    ("imu", "model", "BerryIMU"),
    ("imu", "seller", "Adafruit Industries"),
])
def test_drx723_reviewed_identity_is_held(role, field, value):
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    report = mod.generate(plan, {"parts": {role: {field: value}}})
    row = next(item for item in report["robots"] if item["id"] == role)
    reason = ("no_new_adafruit_hardware" if field == "seller"
              else "unapproved_selected_sensor_identity")
    assert reason in row["missing_part_evidence"]
    assert not row["approved_for_fleet_purchase"]


def test_drx723_plan_brand_and_pilot_receipt_cannot_bypass_purchase_policy():
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    next(row for row in plan["parts"] if row["id"] == "amp")["name"] += " Adafruit"
    report = mod.generate(plan, {"parts": {"cliff_obstacle": {"seller": "Adafruit"}}})
    amp = next(row for row in report["robots"] if row["id"] == "amp")
    assert "no_new_adafruit_hardware" in amp["missing_part_evidence"]
    pilot = mod.first_robot_pilot_samples(report)
    tof = next(row for row in pilot["roles"] if row["id"] == "cliff_obstacle")
    assert tof["pilot_action"] == "HOLD_UNAPPROVED_NEW_HARDWARE"
    assert tof["pilot_sample_quantity"] == 0


@pytest.mark.parametrize(("flag", "fmt"), [
    ("--require-first-robot", "first-robot-json"),
    ("--require-first-robot", "first-robot-markdown"),
    ("--require-release", "json"),
    ("--require-release", "csv"),
    ("--require-release", "markdown"),
])
def test_strict_cli_cannot_use_custom_plan_to_invent_trials(
    tmp_path, monkeypatch, capsys, flag, fmt,
):
    import csv
    import json

    from check_trials import summarize
    from physical_trial_ledger import COLUMNS

    records = tmp_path / "docs/records"
    (records / "reports").mkdir(parents=True)
    with (records / "physical-trials.csv").open("w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerow(COLUMNS)
    summary = {**summarize([], "robot-01"), "physical_trial_count": 0}
    (records / "reports/physical-summary.json").write_text(json.dumps(summary), encoding="utf-8")
    plan = tmp_path / "custom.json"
    plan.write_text('{"physical_trial_count": 1}', encoding="utf-8")
    evidence = tmp_path / "evidence.json"
    evidence.write_text('{"system": {"mock": {"result": "pass"}}}', encoding="utf-8")
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "generate", lambda *_: {"order_released": True})
    monkeypatch.setattr(mod, "first_robot_projection", lambda _: {"purchase_approved": True})
    monkeypatch.setattr(mod, "cost_quote", lambda *_: {})
    monkeypatch.setattr(mod, "_confirmed_first_unit_prior_payment_missing", lambda *_: False)
    monkeypatch.setattr(mod, "_first_unit_paid_history_review_missing", lambda *_: False)
    # An online receipt or CI check must not override the local count prerequisite.
    monkeypatch.setitem(sys.modules, "verify_procurement_receipts", None)
    monkeypatch.setattr(sys, "argv", [
        "procurement_release.py", "--plan", str(plan), "--evidence", str(evidence),
        flag, "--format", fmt,
    ])
    assert mod.main() == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "HOLD: canonical physical trial prerequisite" in captured.err
    assert "positive canonical ledger count" in captured.err


@pytest.mark.parametrize("scope", ["first_robot", "fleet"])
@pytest.mark.parametrize("valid", [True, False])
def test_paid_in_flight_power_kit_requires_all_component_identities(scope, valid):
    """Pending paid kits affect cost coverage, not physical qualification."""
    import json

    report = mod.generate(json.loads(mod.PLAN.read_text(encoding="utf-8")))
    # Match the hypothetical costing variant used by the scope regression.
    report["physical_motor_variant_in_cart"] = "stepper"
    required, _ = mod.cost_requirements(report, scope)
    power = mod.POWER_PARENT_ROLE
    sense = "robot:xiao_sense"
    components = [
        {"id": ident, "quantity_per_kit": 1, "vendor": "Fixture",
         "sku": ident, "pcb_revision": "A"}
        for ident in mod.POWER_CHILDREN
    ]
    inventory = []
    for role, qty in required.items():
        remaining = qty - int(role in (power, sense))
        if remaining > 0:
            row = {
                "role_key": role, "usable_allocated": remaining,
                "installation_disposition": "accepted_for_installation",
                "acquisition_kind": "already_owned",
                "inspection_receipt_url": "https://example.org/fixture/" + role,
            }
            if role == power:
                row["kit_components"] = components
            inventory.append(row)
    inventory.append({
        "role_key": sense, "usable_allocated": 1,
        "acquisition_kind": "paid_order", "order_reference": "sense-fixture",
        "inspection_receipt_url": "https://example.org/fixture/paid-sense",
    })
    evidence = {"costs": {
        "scope": scope, "currency": "USD", "power_package_mode": "complete_kit",
        "paid_orders_complete": True,
        "paid_orders": [
            {"order_reference": "sense-fixture", "total_paid_usd": "13.67",
             "allocations": [{"role_key": sense, "quantity": 1}]},
            {"order_reference": "power-fixture", "total_paid_usd": "5.00",
             "allocations": [{"role_key": power, "quantity": 1}]},
        ],
        "inventory": inventory, "lines": [], "seller_charges": [],
        "paid_in_flight": [{
            "role_key": power, "quantity": 1, "order_reference": "power-fixture",
            "kit_components": components if valid else components[:-1],
        }],
    }}
    cost = mod.cost_quote(report, evidence, scope)
    assert cost["unaccounted_roles"] == []
    assert cost["awaiting_arrival_roles"] == [power]
    assert cost["prior_paid_orders_cents"] == 1867
    assert not report["order_released"]
    assert cost["calculation_complete_not_physical_approval"] is valid
    if valid:
        assert cost["payable_now_cents"] == 0
        assert cost["prototype_cumulative_cents"] == 1867
        assert cost["within_prototype_cap"] is (
            True if scope == "first_robot" else None
        )
    else:
        assert cost["payable_now_cents"] is None
        assert cost["prototype_cumulative_cents"] is None
        assert cost["remaining_under_cap_cents"] is None
        assert cost["allocated_landed_subtotals_cents"] is None
        assert cost["within_prototype_cap"] is (
            False if scope == "first_robot" else None
        )
        assert any("complete power kit lacks exact" in error for error in cost["errors"])


def test_rgb_paired_addon_enabled_disabled_and_unreviewed_dispositions():
    """#505: reviewed disabled RGB excludes rgb+logic_level and preserves haptic/A12 gates."""
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    default = mod.generate(plan)
    assert default["rgb_enabled"] is True
    assert mod.RGB_HAPTIC_COMBINED_GATE in default["missing_system_evidence"]
    by_id = {row["id"]: row for row in default["robots"]}
    assert by_id["rgb"]["remaining_if_reported_stock_works"] == 5
    assert by_id["logic_level"]["remaining_if_reported_stock_works"] == 5

    receipt_ok = {
        "result": "pass",
        "evidence_url": "https://example.org/rgb-disabled-review",
        "tested_on": "2026-12-04",
        "reviewer": "alice",
    }
    disabled = mod.generate(plan, {"system": {"rgb_feature_disposition": {
        "enabled": False, "reviewed": True, "receipt": receipt_ok,
        "excluded_roles": ["rgb", "logic_level"],
    }}})
    assert disabled["rgb_enabled"] is False
    assert mod.RGB_HAPTIC_COMBINED_GATE not in disabled["missing_system_evidence"]
    assert mod.HAPTIC_ONLY_GATE in disabled["missing_system_evidence"]
    assert "haptic_hc123_one_shot_stuck_i2c_and_motor_thermal_trial" in disabled[
        "missing_system_evidence"
    ]
    assert "first_robot_a12_sound_lighting_acceptance" in disabled["missing_system_evidence"]
    d_by_id = {row["id"]: row for row in disabled["robots"]}
    assert d_by_id["rgb"]["remaining_if_reported_stock_works"] == 0
    assert d_by_id["logic_level"]["remaining_if_reported_stock_works"] == 0
    assert d_by_id["rgb"]["excluded_from_order_as_disabled_rgb"] is True
    assert d_by_id["logic_level"]["excluded_from_order_as_disabled_rgb"] is True

    bad_single = mod.generate(plan, {"system": {"rgb_feature_disposition": {
        "enabled": False, "reviewed": True, "receipt": receipt_ok,
        "excluded_roles": ["rgb"],
    }}})
    assert bad_single["rgb_enabled"] is True
    assert "invalid_rgb_feature_disposition" in bad_single["missing_system_evidence"]


@pytest.mark.parametrize("field,replacement", [
    (1, "OtherVendor"),
    (2, "OTHER-SKU"),
    (3, "https://www.sparkfun.com/other-mux.html"),
])
def test_pilot_mux_identity_mutation_clears_brand_and_bench_scope(
    monkeypatch, field, replacement,
):
    """#912: bind brand & bench scope metadata to exact canonical vendor/SKU/URL."""
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    report = mod.generate(plan)
    orig = list(mod.PILOT_SAMPLE_PRODUCTS["i2c_mux"])
    orig[field] = replacement
    monkeypatch.setitem(mod.PILOT_SAMPLE_PRODUCTS, "i2c_mux", tuple(orig))
    pilot = mod.first_robot_pilot_samples(report)
    mux = next(row for row in pilot["roles"] if row["id"] == "i2c_mux")
    assert mux["manufacturer_or_brand"] is None
    assert mux["pilot_scope_requirements"] is None
    cart_md = mod.render_pilot_supplier_cart(report)
    samples_md = mod.render_first_robot_pilot_samples(report)
    assert "Selected mux BOB-16784" not in cart_md
    assert "Selected mux BOB-16784" not in samples_md
    assert "bench-scope metadata held" in cart_md
    assert "bench-scope metadata held" in samples_md


@pytest.mark.parametrize("owned,expected_qty", [(2, 0), (1, 1), (0, 2)])
def test_pilot_mux_remaining_quantities_zero_one_two(owned, expected_qty):
    """#912: pilot sample quantity respects 0/1/2 remaining mux slots."""
    import json

    plan = json.loads(mod.PLAN.read_text(encoding="utf-8"))
    next(p for p in plan["parts"] if p["id"] == "i2c_mux")["reported_owned_total"] = owned
    report = mod.generate(plan)
    pilot = mod.first_robot_pilot_samples(report)
    mux = next(r for r in pilot["roles"] if r["id"] == "i2c_mux")
    assert mux["pilot_sample_quantity"] == expected_qty
