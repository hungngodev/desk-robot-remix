"""Check the buyer's one-unit view independently of any physical release."""

import json
from decimal import Decimal
from pathlib import Path

import pip_cart
import pytest

HARDWARE = Path(__file__).resolve().parents[2] / "docs/hardware"


@pytest.fixture
def plan():
    return json.loads((HARDWARE / "full-feature-plan.json").read_text())


def test_project_one_pet_and_dock_and_one_shared_station(plan):
    rows = pip_cart.project(plan)
    by_id = {line.role: line for line in rows}
    assert len(rows) == len(by_id)
    assert by_id["xiao_sense"].paid == Decimal("13.67")
    assert by_id["xiao_sense"].order == 0
    assert by_id["stepper"].need == by_id["uln2003"].need == 2
    assert by_id["stepper"].order == by_id["uln2003"].order == 0
    assert by_id["cliff_obstacle"].order == 8
    assert by_id["cliff_obstacle"].cost == Decimal("11.96")
    assert by_id["amp"].order == 3
    assert by_id["amp"].cost == Decimal("2.59")
    assert by_id["boost_5v_candidate"].order == 1
    assert by_id["dock_ir_transistor_channels"].need == 2
    assert by_id["scd40"].order == by_id["room_controller"].order == 1
    assert not {"amp_vin_shared_5v_rail", "shared_room_controller", "room_scd40"} & by_id.keys()
    assert by_id["amp_local_decoupling"].cost is None
    for key in (
        "soil_probe",
        "amg8833",
        "nfc_game_props",
        "n20_motor_candidate",
        "drv8833_driver_candidate",
    ):
        assert by_id[key].order == 0


def test_recount_unknowns_and_whole_seller_minima(plan):
    rows = {line.role: line for line in pip_cart.project(plan)}
    assert "1 documented" in rows["mg90s"].evidence
    assert "0 documented" in rows["max30102"].evidence
    assert rows["mg90s"].order == rows["max30102"].order == 0
    assert rows["mg90s"].cost is rows["max30102"].cost is None
    for role in ("logic_level", "dock_ir_transistor_channels", "dock_ir_emitter_channels"):
        assert rows[role].order == 5
    assert rows["logic_level"].cost == Decimal("0.64")
    assert rows["dock_ir_transistor_channels"].cost == Decimal("0.39")
    assert rows["dock_ir_emitter_channels"].cost == Decimal("0.88")
    assert rows["dock_ir_receivers"].cost == Decimal("1.68")
    assert rows["ina226"].cost is None
    assert rows["pack_shunt"].cost == Decimal("0.52")
    assert rows["imu"].cost == Decimal("1.94")
    assert rows["room_ext_3v3_regulator"].cost == Decimal("1.52")


def test_checkout_uses_seller_quantities_for_packages_and_loose_pieces(plan):
    stores = pip_cart.checkout_template(plan)["stores"]
    assert stores["superstitionhobbies.com"]["items"] == {
        "amp_vin_branch_leads_connector": {
            "sku": "SSH094", "order_quantity": 1, "units_per_order": 1,
            "line_total_usd": "1.99",
        },
    }
    assert stores["aliexpress.com"]["items"] == {
        "cliff_obstacle": {
            "sku": "CJVL53L0XV2", "order_quantity": 4, "units_per_order": 2,
            "line_total_usd": "11.96",
        },
        "amp": {
            "sku": "MAX98357A-BGA", "order_quantity": 1, "units_per_order": 3,
            "line_total_usd": "2.59",
        },
    }
    assert stores["lcsc.com"]["items"]["logic_level"] == {
        "sku": "SN74AHCT1G125DBVR", "order_quantity": 5, "units_per_order": 1,
        "line_total_usd": "0.64",
    }


def test_touch_materials_use_one_lead_per_zone_and_one_roll_each(plan):
    rows = {row.role: row for row in pip_cart.project(plan)}
    leads = rows["touch_electrodes"]
    assert (leads.need, leads.order) == (8, 10)
    assert rows["touch_foil"].order == rows["touch_insulation"].order == 1
    assert rows["assembly"].cost is None
    stores = pip_cart.checkout_template(plan)["stores"]
    assert stores["dfrobot.com"]["items"]["touch_electrodes"] == {
        "sku": "FIT0030", "order_quantity": 1, "units_per_order": 10,
        "line_total_usd": "1.80",
    }
    assert stores["lcsc.com"]["items"]["touch_insulation"] == {
        "sku": "C165257", "order_quantity": 1, "units_per_order": 1,
        "line_total_usd": "1.06",
    }


def test_reusing_electrode_leads_preserves_both_tapes_and_shell_assembly(plan):
    leads = next(p for p in plan["parts"] if p["id"] == "touch_electrodes")
    leads["reported_owned_total"] = 7
    assert next(row for row in pip_cart.project(plan) if row.role == leads["id"]).order == 10
    leads["reported_owned_total"] = 8
    rows = {row.role: row for row in pip_cart.project(plan)}
    assert rows["touch_electrodes"].order == 0
    assert rows["touch_foil"].order == rows["touch_insulation"].order == 1
    assert rows["assembly"].cost is None


@pytest.mark.parametrize(
    "field, value",
    [
        ("units_per_package", 0),
        ("units_per_package", True),
        ("package_price_usd", "-2.99"),
        ("package_price_usd", "NaN"),
        ("package_price_usd", 1.234),
        ("price_basis", "bulk"),
    ],
)
def test_bad_pack_offer_cannot_reduce_spend(plan, field, value):
    item = next(p for p in plan["parts"] if p["id"] == "cliff_obstacle")
    item["order_review"]["quote"][field] = value
    with pytest.raises(ValueError, match="cliff_obstacle"):
        pip_cart.project(plan)


def test_reject_changed_source_and_banned_rebuy(plan):
    item = next(p for p in plan["parts"] if p["id"] == "amp")
    item["order_review"]["sku"] = "other"
    with pytest.raises(ValueError, match="amp"):
        pip_cart.project(plan)
    item["order_review"]["sku"] = "MAX98357A-BGA"
    imu = next(p for p in plan["parts"] if p["id"] == "imu")
    imu["order_review"]["vendor"] = "Adafruit"
    with pytest.raises(ValueError, match="imu"):
        pip_cart.project(plan)


def test_reject_double_counting_and_orphaned_bindings(plan):
    plan["parts"].append(plan["parts"][0])
    with pytest.raises(ValueError):
        pip_cart.project(plan)
    plan["parts"].pop()
    item = next(p for p in plan["parts"] if p["id"] == "amp")
    feed = item["order_review"]["required_subcomponents"][0]
    feed["linked_decision_id"] = "absent"
    with pytest.raises(ValueError, match="amp_vin_shared_5v_rail"):
        pip_cart.project(plan)


def test_published_buyer_view_tracks_plan_and_never_grants_release(plan):
    sheet = pip_cart.render(plan)
    assert sheet == (HARDWARE / "pip-cart.md").read_text()
    assert "$257.22" in sheet and "$270.89" in sheet and "$29.11 below target" in sheet
    assert "$260.45" in sheet and "$10.44 saved" in sheet and "20 open rows" in sheet
    assert "Quote needed" not in sheet
    assert "delivery ZIP" not in sheet and "HOLD" in sheet
    # Show the selected basket difference separately from the incomplete alternatives.
    imu = next(p for p in plan["parts"] if p["id"] == "imu")
    imu["order_review"]["quote"]["unit_price_usd"] = "31.94"
    updated = pip_cart.render(plan)
    assert "$300.89" in updated and "$0.89 over" in updated and "$290.45" in updated
    assert "HOLD" in updated


def test_missing_payment_and_silent_scope_changes_are_invalid(plan):
    sense = next(p for p in plan["parts"] if p["id"] == "xiao_sense")
    del sense["prior_paid_usd"]
    with pytest.raises(ValueError, match="xiao_sense"):
        pip_cart.project(plan)
    sense["prior_paid_usd"] = "13.67"
    station = next(p for p in plan["linked_subassemblies"] if p["id"] == "room_scd40")
    station["order_review"]["cost_binding"] = "none"
    with pytest.raises(ValueError, match="room_scd40"):
        pip_cart.project(plan)


def test_reject_missing_scope_or_layering_a_second_gauge(plan):
    plan["order_review"]["fuel_gauge_count"] = True
    with pytest.raises(ValueError, match="fuel_gauge_count"):
        pip_cart.project(plan)
    plan["order_review"]["fuel_gauge_count"] = 2
    with pytest.raises(ValueError, match="scope"):
        pip_cart.project(plan)
    plan["order_review"]["fuel_gauge_count"] = 1
    plan["parts"].pop()
    with pytest.raises(ValueError, match="scope"):
        pip_cart.project(plan)


@pytest.mark.parametrize("role", ["max17048", "room_usb_c_data_cable"])
def test_reject_duplicate_or_unrecognized_support_role(plan, role):
    station = next(p for p in plan["linked_subassemblies"] if p["id"] == "shared_room_controller")
    children = station["order_review"]["required_subcomponents"]
    cable = next(c for c in children if c["id"] == "room_usb_c_data_cable")
    children.append(dict(cable, id=role))
    with pytest.raises(ValueError, match="Duplicate"):
        pip_cart.checkout_template(plan)
    children[-1]["id"] = "extra_unrecognized_charge"
    with pytest.raises(ValueError, match="extra_unrecognized_charge"):
        pip_cart.checkout_template(plan)


@pytest.mark.parametrize(("assembly", "component"), [
    ("dock_contacts", "dock_seat_switches"),
    ("fsr", "fsr_divider_jaw_ain1"),
    ("switch_power", "bias_10k"),
    ("shared_room_controller", "room_ext_3v3_regulator"),
    ("dock_ir_transistor_channels", "emitter_carrier"),
    ("touch_electrodes", "touch_foil"),
    ("touch_electrodes", "touch_insulation"),
    ("logic_level", "rgb_adapter"),
    ("switch_power", "servo_bulk"),
    ("switch_power", "head_block"),
    ("switch_power", "amp_vin_branch_leads_connector"),
    ("switch_power", "amp_10uf"),
    ("haptic_driver", "timer_ic"),
    ("haptic_driver", "timer_r"),
    ("haptic_driver", "timer_c"),
    ("haptic_driver", "gate_pd"),
    ("haptic_driver", "gate_r"),
    ("haptic_driver", "flyback"),
    ("dock_5v_adapter", "dock_c13_mains_cord"),
    ("dock_5v_adapter", "dc_jack"),
    ("shared_room_controller", "room_usb_c_data_cable"),
])
def test_missing_wiring_cannot_reduce_the_basket(plan, assembly, component):
    parents = plan["parts"] + plan["linked_subassemblies"]
    parent = next(p for p in parents if p["id"] == assembly)
    children = parent["order_review"]["required_subcomponents"]
    children.remove(next(p for p in children if p["id"] == component))
    with pytest.raises(ValueError, match=component):
        pip_cart.checkout_template(plan)


@pytest.mark.parametrize(("role", "quantity"), [
    ("i2c_mux", 1), ("cliff_obstacle", 7), ("bumper", 1), ("mg90s", 1),
    ("max17048", 2), ("as5600", 1), ("amp", 4), ("touch_electrodes", 7),
])
def test_reject_quantity_different_from_the_wired_requirement(plan, role, quantity):
    next(p for p in plan["parts"] if p["id"] == role)["per_robot"] = quantity
    with pytest.raises(ValueError, match=role):
        pip_cart.render(plan)


def test_renaming_the_paid_bundle_cannot_erase_the_receipt(plan):
    sense = next(p for p in plan["parts"] if p["id"] == "xiao_sense")
    sense.update(id="replacement", reported_owned_total=1, ordered_unreceived_total=0)
    del sense["prior_paid_usd"]
    with pytest.raises(ValueError, match="xiao_sense"):
        pip_cart.render(plan)


def test_partial_order_requires_its_paid_total_and_prices_only_the_balance(plan):
    sensors = next(p for p in plan["parts"] if p["id"] == "cliff_obstacle")
    sensors["ordered_unreceived_total"] = 2
    with pytest.raises(ValueError, match="cliff_obstacle"):
        pip_cart.project(plan)
    sensors["prior_paid_usd"] = "2.99"
    row = next(row for row in pip_cart.project(plan) if row.role == "cliff_obstacle")
    assert row.order == 6 and row.cost == Decimal("8.97")
    assert row.paid == Decimal("2.99")
    store = pip_cart.checkout_template(plan)["stores"]["aliexpress.com"]
    assert store["items"]["cliff_obstacle"]["order_quantity"] == 3
    assert "$270.89 accounted for" in pip_cart.render(plan)


def test_seller_minima_hold_when_stock_covers_part_of_a_pack(plan):
    sensors = next(p for p in plan["parts"] if p["id"] == "cliff_obstacle")
    sensors["reported_owned_total"] = 3
    item = next(row for row in pip_cart.project(plan) if row.role == "cliff_obstacle")
    assert item.order == 6 and item.cost == Decimal("8.97")
    for invalid in (True, 0, 2.5):
        required = next(p for p in plan["parts"] if p["id"] == "logic_level")
        required["order_review"]["quote"]["order_increment"] = invalid
        with pytest.raises(ValueError, match="logic_level"):
            pip_cart.project(plan)


def test_target_is_configurable_and_destination_stays_private(plan):
    plan["order_review"]["delivered_target_usd"] = "350.00"
    report = pip_cart.render(plan)
    assert "$350.00" in report and "$79.11 below target" in report
    assert "HOLD" in report
    plan["order_review"]["delivered_target_usd"] = "-1.00"
    with pytest.raises(ValueError, match="target"):
        pip_cart.render(plan)
    plan["order_review"]["delivered_target_usd"] = "300.00"
    plan["order_review"]["destination_zip"] = "00000"
    with pytest.raises(ValueError, match="ZIP"):
        pip_cart.render(plan)


def test_power_sweep_detects_combined_demand(plan):
    import pip_power

    points = pip_power.sweep(plan)
    assert len(points) == 144
    assert sum(p.pack_a > 4.5 for p in points) == 18
    assert sum(p.rail_v < 2.8 for p in points) == 4
    for p in points:
        assert p.rail_v + p.pack_a * p.path_ohm == pytest.approx(p.cell_v)
        assert p.rail_v * p.pack_a * p.efficiency == pytest.approx(p.load_a * 5)
    nominal, overload = [
        next(p for p in points if (p.cell_v, p.efficiency, p.path_ohm, p.grip_a)
             == (3.3, 0.90, 0.055, hold))
        for hold in (0.2, 0.5)
    ]
    assert nominal.pack_a == pytest.approx(3.545, abs=0.0005)
    assert overload.pack_a == pytest.approx(4.716, abs=0.0005)
    worst = max(points, key=lambda p: p.pack_a)
    assert worst.rail_v == pytest.approx(2.712, abs=0.0005)
    # Stop on changed speaker impedance instead of silently reusing 8-ohm assumptions.
    plan["audio_output_power_contract"]["speaker_nominal_impedance_ohm"] = 4
    with pytest.raises(ValueError, match="8"):
        pip_power.sweep(plan)


@pytest.mark.parametrize(
    "coils,speech,failures,pack_a,hold_limit,low_vin_hold",
    [
        (True, True, 18, 5.598, 0.291, 0.084),
        (True, False, 6, 5.019, 0.398, 0.192),
        (False, True, 1, 4.545, 0.491, 0.284),
        (False, False, 0, 4.018, 0.598, 0.392),
    ],
)
def test_capture_profiles_keep_both_holds(
    plan, coils, speech, failures, pack_a, hold_limit, low_vin_hold
):
    import pip_power

    points = pip_power.sweep(plan, coils=coils, speaker_w=float(speech))
    assert sum(p.pack_a > 4.5 or p.rail_v < 2.8 for p in points) == failures
    worst = max(points, key=lambda p: p.pack_a)
    assert worst.grip_a == 0.5
    assert worst.pack_a == pytest.approx(pack_a, abs=0.0005)
    assert worst.hold_limit_a() == pytest.approx(hold_limit, abs=0.0005)
    # A flat, illustrative 5 V output cap further constrains every schedule.
    assert worst.hold_limit_a(pip_power.LOW_VIN_OUTPUT_A) == pytest.approx(
        low_vin_hold, abs=0.0005
    )
    assert worst.load_a > pip_power.LOW_VIN_OUTPUT_A


def test_stationary_idle_audio_still_requires_a_converter_and_bq_drop_check(plan):
    import pip_power

    points = pip_power.sweep(plan, coils=False, speaker_w=0)
    peak = max(points, key=lambda p: p.pack_a)
    assert pip_power.BQ_SC_MIN_V / peak.pack_a == pytest.approx(0.04977, abs=1e-5)
    within_screen = {p.grip_a for p in points if p.load_a <= pip_power.LOW_VIN_OUTPUT_A}
    assert within_screen == {0.0, 0.1, 0.2, 0.3}


def test_path_redesign_can_be_current_or_voltage_limited(plan):
    from dataclasses import replace

    import pip_power

    points = pip_power.sweep(plan)
    worst = max(points, key=lambda p: p.pack_a)
    # Even zero resistance cannot fit the 4.5 A budget at 85% efficiency.
    assert worst.max_path_ohm(4.5) is None
    assert replace(worst, path_ohm=0).hold_limit_a() < 0.5
    # At 125 mΩ, the 2.8 V floor binds at 4 A before the 4.5 A ceiling.
    sag = replace(worst, path_ohm=0.125)
    assert sag.load_a + 2 * (sag.hold_limit_a() - sag.grip_a) == pytest.approx(4 * 2.8 * 0.85 / 5)
    nominal = max((p for p in points if p.efficiency == 0.90), key=lambda p: p.pack_a)
    assert nominal.max_path_ohm(4.5) == pytest.approx(0.02522, abs=1e-5)
    for rating, expected_v in [(5, worst.load_a / 0.85), (6, 2.8)]:
        limit = worst.max_path_ohm(rating)
        required_a = worst.load_a * 5 / (0.85 * expected_v)
        assert required_a <= rating
        assert 3.30 - limit * required_a == pytest.approx(expected_v)
        assert 3.30 - (limit + 0.001) * required_a < expected_v


def test_dock_limit_tolerance_and_dppm_sensitivity(plan):
    import pip_power

    def headroom(limit, capture, speech, **kwargs):
        return pip_power.dock_headroom(plan, limit, capture=capture, speech=speech, **kwargs)

    assert headroom(1.3, True, True) == pytest.approx(-0.096, abs=0.0005)
    assert headroom(1.5, False, False) == pytest.approx(0.603, abs=0.0005)
    low, high = pip_power.dock_limits(1180, 0.01)
    assert low == pytest.approx(1.259, abs=0.0005)
    assert high == pytest.approx(1.472, abs=0.0005)
    assert headroom(low, True, True) < 0 < headroom(low, True, False)
    corner = dict(out_v=4.3, efficiency=0.85)
    assert headroom(low, True, False, **corner) == pytest.approx(-0.063, abs=0.0005)
    assert headroom(low, False, False, **corner) == pytest.approx(0.220, abs=0.0005)
    with pytest.raises(ValueError, match="ILIM"):
        pip_power.dock_limits(1150, 0.01)  # K and resistor tolerances allow >1.5 A


@pytest.mark.parametrize("coils", [True, False])
@pytest.mark.parametrize("speech", [True, False])
def test_ngspice_reproduces_dc_sweep(plan, coils, speech):
    import shutil

    import pip_power

    if shutil.which("ngspice") is None:
        pytest.skip("optional independent ngspice check")
    points = pip_power.sweep(plan, coils=coils, speaker_w=float(speech))
    assert pip_power.verify_spice(points) == 144


def test_split_supply_loses_logic_margin_even_with_independent_actuators(plan):
    import shutil

    import pip_power

    if shutil.which("ngspice") is None:
        pytest.skip("optional independent ngspice check")
    points = {path: (bus, logic, actuator, pack)
              for path, bus, logic, actuator, pack in pip_power.split_rails(plan)}
    assert len(points) == 12
    assert points[60][1] > pip_power.CONVERTER_MIN_V > points[65][1]
    for bus, logic, actuator, pack in points.values():
        # The charger sees the logic current only. Check power balance on both rails.
        logic_a, actuator_a = (bus - logic) / 0.065, (bus - actuator) / 0.055
        assert logic_a < pip_power.BAT_MAX_A < pack
        assert logic * logic_a * 0.85 == pytest.approx(5 * 1.18106, abs=0.0002)
        assert actuator * actuator_a * 0.85 == pytest.approx(5 * 1.4, abs=0.0002)


def test_comparison_nets_out_shared_materials_without_adding_them_to_checkout(plan):
    report = pip_cart.render(plan)
    assert "$315.25 before delivery" in report and "$15.25 over" in report
    stores = pip_cart.checkout_template(plan)["stores"]
    assert "illumn.com" not in stores
    assert stores["digikey.com"]["items"]["bias_10k"]["order_quantity"] == 12
    assert "20 × $0.027 | $0.22" in report
    assert "MTR-06-003-M" in report and "3.201 V rail minimum" in report
    plan["order_review"]["design_materials"]["CF14JT10K0"]["orders"] = 10
    with pytest.raises(ValueError, match="replaced bias_10k"):
        pip_cart.render(plan)


def test_shared_resistor_lot_uses_the_same_listing_and_covers_all_biases(plan):
    report = pip_cart.render(plan)
    assert report.count("/CF14JT10K0/1741265)") == 2
    plan["order_review"]["design_materials"]["CF14JT10K0"]["orders"] = 19
    with pytest.raises(ValueError, match="replaced bias_10k"):
        pip_cart.render(plan)


@pytest.mark.parametrize("on_hand", [4, 12])
def test_recounting_resistors_keeps_basket_and_retires_stale_bulk_estimate(plan, on_hand):
    switch = next(item for item in plan["parts"] if item["id"] == "switch_power")
    parts = switch["order_review"]["required_subcomponents"]
    bias = next(item for item in parts if item["id"] == "bias_10k")
    bias["reported_owned_total"] = on_hand
    report = pip_cart.render(plan)
    assert "Reprice the shared" in report and "$315.25" not in report
    seller = pip_cart.checkout_template(plan)["stores"]["digikey.com"]["items"]
    if on_hand == 12:
        assert "bias_10k" not in seller
    else:
        assert seller["bias_10k"]["order_quantity"] == 10  # Preserve the quoted price break.


def test_receiving_paid_sense_preserves_prior_spend_and_blocks_duplicate(plan):
    sense = next(part for part in plan["parts"] if part["id"] == "xiao_sense")
    sense["reported_owned_total"] = 1
    with pytest.raises(ValueError, match="xiao_sense"):
        pip_cart.project(plan)
    sense["ordered_unreceived_total"] = 0
    received = next(row for row in pip_cart.project(plan) if row.role == sense["id"])
    assert received.paid == Decimal("13.67") and received.order == 0
    assert "delivery" not in received.evidence


def test_components_do_not_price_assemblies_or_duplicate_stock(plan):
    rows = {line.role: line for line in pip_cart.project(plan)}
    assert rows["dock_contacts"].cost is None
    assert rows["bumper"].need == rows["dock_seat_switches"].need == 2
    assert rows["dock_spring_contacts"].order == rows["dock_contact_targets"].order == 2
    assert rows["rgb_carrier"].cost is None
    assert rows["bypass_100nf"].need == 3
    assert rows["rgb_adapter"].cost == Decimal("1.25")
    assert rows["encoder_magnets"].cost == 0
    assert "SEN-23-011" in rows["encoder_magnets"].evidence
    encoders = next(part for part in plan["parts"] if part["id"] == "as5600")
    encoders["reported_owned_total"] = 1
    assert next(r for r in pip_cart.project(plan) if r.role == "encoder_magnets").cost is None


@pytest.fixture
def quoted(plan):
    # Synthetic closed basket with one seller and one paid receipt, no real availability.
    for item in plan["parts"] + plan["room_pod"]["modules"] + plan["linked_subassemblies"]:
        if item["id"] not in {"imu", "xiao_sense"}:
            item["reported_owned_total"] = 99
        for extra in item.get("order_review", {}).get("required_subcomponents", []):
            extra["reported_owned_total"] = 99
    checkout = pip_cart.checkout_template(plan)
    checkout.update(prior_reconciled=True, other_prior_usd="280.00")
    store = checkout["stores"]["electropeak.com"]
    store.update(
        in_stock=True, quoted_on="2000-01-01", valid_until="9999-12-31",
        shipping_usd="2.00", duty_usd="0.50", fees_usd="0.25", tax_usd="1.64",
    )
    return checkout


@pytest.mark.parametrize(
    "tax,amount,status",
    [("1.63", "299.99", "within target"), ("1.64", "300.00", "within target"),
     ("1.65", "300.01", "$0.01 over target")],
)
def test_delivered_budget_accounts_for_each_charge_once(plan, quoted, tax, amount, status):
    quoted["stores"]["electropeak.com"]["tax_usd"] = tax
    report = pip_cart.render(plan, checkout=quoted)
    assert f"Delivered quote ${amount} · {status}" in report
    assert "engineering review required" in report


def test_unpriced_missing_and_stale_delivered_costs_do_not_clear(plan):
    with pytest.raises(ValueError, match="open rows"):
        pip_cart.render(plan, checkout=pip_cart.checkout_template(plan))


@pytest.mark.parametrize(("key", "value"), [
    ("order_quantity", 3), ("units_per_order", 1), ("order_quantity", True),
    ("units_per_order", 3.0), ("sku", "wrong"), ("line_total_usd", "0.86"),
])
def test_delivered_quote_binds_pack_count_and_size(plan, quoted, key, value):
    amp = next(p for p in plan["parts"] if p["id"] == "amp")
    amp["reported_owned_total"] = 0
    items = pip_cart.checkout_template(plan)["stores"]["aliexpress.com"]["items"]
    quoted["stores"]["aliexpress.com"] = dict(quoted["stores"]["electropeak.com"], items=items)
    assert "Delivered quote $" in pip_cart.render(plan, checkout=quoted)
    items["amp"][key] = value
    with pytest.raises(ValueError, match="aliexpress.com"):
        pip_cart.render(plan, checkout=quoted)


@pytest.mark.parametrize(
    "field,bad",
    [("tax_usd", None), ("fees_usd", "-0.01"), ("valid_until", "2000-01-01"),
     ("quoted_on", "9999-12-31"), ("in_stock", 1), ("items", {}),
        ("items", {"imu": ["SEN-03-004", 1, "1.94"]})],
)
def test_reject_unusable_store_quotes(plan, quoted, field, bad):
    quoted["stores"]["electropeak.com"][field] = bad
    with pytest.raises(ValueError):
        pip_cart.render(plan, checkout=quoted)


def test_missing_seller_or_unreviewed_payment_fails_closed(plan, quoted):
    quoted["prior_reconciled"] = False
    with pytest.raises(ValueError, match="prior"):
        pip_cart.render(plan, checkout=quoted)
    quoted["prior_reconciled"] = True
    quoted["stores"].clear()
    with pytest.raises(ValueError, match="seller"):
        pip_cart.render(plan, checkout=quoted)


def test_changing_the_range_map_cannot_remove_a_required_sensor(plan):
    channels = plan["bus"]["mux_ranges"]["channels"]
    channels.pop()
    next(part for part in plan["parts"] if part["id"] == "cliff_obstacle")["per_robot"] = 7
    with pytest.raises(ValueError, match="cliff_obstacle"):
        pip_cart.project(plan)


def test_all_ten_actuator_bias_paths_are_required(plan):
    paths = plan["actuator_reset_bias_profiles"]["stepper"]["paths"]
    paths.pop()
    switch = next(part for part in plan["parts"] if part["id"] == "switch_power")
    parts = switch["order_review"]["required_subcomponents"]
    next(c for c in parts if c["id"] == "bias_10k").update(quantity_per_unit=11, fleet_quantity=55)
    with pytest.raises(ValueError, match="bias_10k"):
        pip_cart.project(plan)


def test_amplifier_links_cannot_disappear_while_owners_remain(plan):
    amp = next(part for part in plan["parts"] if part["id"] == "amp")
    amp["order_review"]["required_subcomponents"].clear()
    with pytest.raises(ValueError, match="amp"):
        pip_cart.project(plan)


def test_comparison_prices_only_the_shortfall_after_stock(plan):
    pad = next(part for part in plan["parts"] if part["id"] == "fsr")
    pad["reported_owned_total"] = 1
    pad["order_review"]["quote"]["minimum_order_units"] = 5
    assert next(row for row in pip_cart.project(plan) if row.role == "fsr").order == 5
    report = pip_cart.render(plan)
    assert "1 × $7.30" in report and "$39.45" in report


def test_comparison_preserves_independent_supplier_baskets(plan):
    sheet = pip_cart.render(plan)
    for sellers, amount in [(13, "270.89"), (14, "266.79"), (12, "264.55"), (13, "260.45")]:
        assert f"| {sellers} | ${amount} |" in sheet
    nano = ("dock_ir_beacon_controller",)
    before = pip_cart.checkout_template(plan)["stores"]
    after = pip_cart.checkout_template(plan, substitutes=nano)["stores"]
    assert set(before) - set(after) == {"qualityrcparts.com"}
    assert after["electropeak.com"]["items"][nano[0]]["sku"] == "ARD-01-052"
    assert before["digikey.com"] == after["digikey.com"]
    with pytest.raises(ValueError, match="substitution"):
        pip_cart.checkout_template(plan, substitutes=("unknown",))


def test_seller_change_can_erase_the_saving(plan, quoted):
    fsr = next(item for item in plan["parts"] if item["id"] == "fsr")
    fsr["reported_owned_total"] = 0

    def quote(selection, freight):
        stores = pip_cart.checkout_template(plan, substitutes=selection)["stores"]
        for seller, order in stores.items():
            fees = dict(quoted["stores"]["electropeak.com"])
            if seller != "electropeak.com":
                fees.update(shipping_usd=freight, tax_usd="0.00", duty_usd="0.00", fees_usd="0.00")
            order.update(fees, items=order["items"])
        return dict(quoted, stores=stores)

    original, changed = quote((), "0.00"), quote(("fsr",), "5.00")
    assert "Delivered quote $318.70" in pip_cart.render(plan, checkout=original)
    assert "Delivered quote $319.60" in pip_cart.render(
        plan, checkout=changed, substitutes=("fsr",),
    )
    with pytest.raises(ValueError, match="seller"):
        pip_cart.render(plan, checkout=original, substitutes=("fsr",))


@pytest.mark.parametrize(("owned", "expected"), [(0, "315.25"), (2, "315.25"), (5, "314.86")])
def test_split_design_prices_shared_mosfets_once(plan, owned, expected):
    dock = next(item for item in plan["linked_subassemblies"]
                if item["id"] == "dock_ir_transistor_channels")
    dock["reported_owned_total"] = owned
    assert f"${expected} before delivery" in pip_cart.render(plan)
    actual = pip_cart.checkout_template(plan)["stores"]["lcsc.com"]["items"]
    assert ("dock_ir_transistor_channels" in actual) == (owned == 0)


def test_higher_floor_still_overloads_with_asymmetric_holds(plan):
    import pip_power

    def at_corner(speaker, grip, lift):
        points = pip_power.sweep(plan, cells=(3.50,), speaker_w=speaker, fixed_lift_a=lift)
        return next(p for p in points
                    if (p.efficiency, p.path_ohm, p.grip_a) == (0.85, 0.105, grip))

    light = at_corner(0.25, 0.2, 0.05)
    assert light.load_a == pytest.approx(1.668, abs=0.0005)
    assert light.pack_a == pytest.approx(3.090, abs=0.0005)
    heavy = at_corner(0.25, 0.5, 0.4)
    assert heavy.pack_a == pytest.approx(4.50455, abs=0.00001)
    assert round(heavy.pack_a, 2) == 4.50 and heavy.outside_bounds
    assert not light.outside_bounds
    assert at_corner(0, 0.5, 0.5).outside_bounds
    assert not at_corner(0.25, 0.5, 0.3).outside_bounds
    assert heavy.hold_limit_a() == pytest.approx(light.hold_limit_a())


def test_ngspice_checks_higher_floor_and_split_voltage(plan):
    import shutil

    import pip_power

    if shutil.which("ngspice") is None:
        pytest.skip("optional independent ngspice check")
    for watts, lift in ((0.25, 0.05), (0.25, 0.4), (0.0, 0.5), (1.0, 0.5)):
        points = pip_power.sweep(plan, cells=(3.50,), speaker_w=watts, fixed_lift_a=lift)
        assert pip_power.verify_spice(points) == 36
    points = {p[0]: p[1:] for p in pip_power.split_rails(plan, cell_v=3.5)}
    bus, logic, actuator, pack = points[65]
    assert pack == pytest.approx(5.02058, abs=0.0001)
    assert logic * (bus - logic) / 0.065 * 0.85 == pytest.approx(5 * 1.18106, abs=0.0002)
    assert actuator * (bus - actuator) / 0.055 * 0.85 == pytest.approx(5 * 1.4, abs=0.0002)
    assert points[100][1] < pip_power.CONVERTER_MIN_V < points[95][1]


@pytest.mark.parametrize("kwargs", [
    {"speaker_w": -0.25}, {"fixed_lift_a": 0.6}, {"cells": (float("nan"),)}, {"cells": ()},
])
def test_power_model_rejects_unmodeled_loads(plan, kwargs):
    import pip_power

    with pytest.raises(ValueError, match="modeled"):
        pip_power.sweep(plan, **kwargs)


def test_regrouping_a_supply_keeps_cost_quantity_and_owner(plan):
    def by_role():
        return {line.role: line for line in pip_cart.project(plan)}

    before = by_role()
    checkout = pip_cart.checkout_template(plan)
    touch = next(p for p in plan["parts"] if p["id"] == "touch_electrodes")
    supplies = touch["order_review"]["required_subcomponents"]
    foil = next(x for x in supplies if x["id"] == "touch_foil")
    supplies.remove(foil)
    link = {**foil, "parent_role": touch["id"],
            "order_review": {**foil, "cost_binding": "additional_component"}}
    plan["linked_subassemblies"].append(link)
    assert by_role() == before
    assert pip_cart.checkout_template(plan) == checkout
    link["parent_role"] = "speaker"
    with pytest.raises(ValueError, match="touch_foil"):
        pip_cart.project(plan)


@pytest.mark.parametrize("role,other", [
    ("xiao_sense", "dock"), ("dock_ir_beacon_controller", "pet"),
])
def test_wrong_assembly_cannot_pass_by_keeping_the_same_counts(plan, role, other):
    next(item for item in plan["parts"] if item["id"] == role)["group"] = other
    with pytest.raises(ValueError, match=role):
        pip_cart.project(plan)
