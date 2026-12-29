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
    assert rows["dock_ir_receivers"].cost == Decimal("2.55")
    assert rows["ina226"].cost is None
    assert rows["pack_shunt"].cost == Decimal("0.52")
    assert rows["imu"].cost == Decimal("1.94")
    assert rows["room_ext_3v3_regulator"].cost == Decimal("1.52")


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
    assert "$263.89" in sheet and "$277.56" in sheet and "$22.44" in sheet
    assert "delivery ZIP" not in sheet and "HOLD" in sheet
    # A higher listed cost must show the minimum overage even while other costs are unknown.
    imu = next(p for p in plan["parts"] if p["id"] == "imu")
    imu["order_review"]["quote"]["unit_price_usd"] = "31.94"
    updated = pip_cart.render(plan)
    assert "$307.56" in updated and "at least $7.56 over" in updated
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
    plan["order_review"]["fuel_gauge_count"] = 2
    with pytest.raises(ValueError, match="scope"):
        pip_cart.project(plan)
    plan["order_review"]["fuel_gauge_count"] = 1
    plan["parts"].pop()
    with pytest.raises(ValueError, match="scope"):
        pip_cart.project(plan)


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


def test_cap_and_delivered_destination_cannot_drift(plan):
    plan["order_review"]["delivered_cap_usd"] = "350.00"
    with pytest.raises(ValueError, match="cap"):
        pip_cart.render(plan)
    plan["order_review"]["delivered_cap_usd"] = "300.00"
    plan["order_review"]["destination_zip"] = "00000"
    with pytest.raises(ValueError, match="ZIP"):
        pip_cart.render(plan)
