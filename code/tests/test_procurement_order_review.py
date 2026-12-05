"""Ordering review is useful before delivery, without becoming a safety release."""

import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/procurement_release.py"
sys.path.insert(0, str(SCRIPT.parent))
spec = importlib.util.spec_from_file_location("order_review", SCRIPT)
assert spec and spec.loader
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def plan():
    return json.loads(release.PLAN.read_text(encoding="utf-8"))


def review(source=None):
    source = plan() if source is None else source
    return release.first_robot_order_review(source, release.generate(source))


def test_review_enumerates_every_role_and_linked_decision_once():
    result = review()
    assert len(result["roles"]) == 49
    assert len(result["linked_decisions"]) == 14
    assert len({row["role_key"] for row in result["roles"]}) == 49
    assert {row["id"] for row in result["linked_decisions"]} == set(
        release.SUPPLEMENTAL_DECISIONS
    )
    assert all(row["order_review_status"] for row in result["roles"])
    assert all(row["order_review_status"] for row in result["linked_decisions"])


def test_approved_owned_stepper_choice_does_not_order_second_drivetrain():
    result = review()
    roles = {row["id"]: row for row in result["roles"]}
    for ident in ("stepper", "uln2003"):
        assert roles[ident]["required_first_unit_quantity"] == 2
        assert roles[ident]["new_purchase_quantity_if_reported_stock_works"] == 0
        assert roles[ident]["order_review_status"] == "REPORTED_STOCK_INSPECTION_PENDING"
    linked = {row["id"]: row for row in result["linked_decisions"]}
    for ident in ("n20_motor_candidate", "drv8833_driver_candidate"):
        assert linked[ident]["order_review_status"] == "REJECTED_ALTERNATIVE"
        assert linked[ident]["additional_purchase_quantity"] == 0
    assert result["selected_motor_variant_for_order_review"] == "stepper"
    assert result["strict_physical_release_approved"] is False


def test_all_ordering_roles_reuse_canonical_source_and_verification_owners():
    source = plan()
    report = release.generate(source)
    projection = release.first_robot_projection(report)
    owners = {row["id"]: row for row in
              projection["roles"] + projection["linked_decisions"]}
    result = release.first_robot_order_review(source, report)
    for row in result["roles"] + result["linked_decisions"]:
        owner = owners[row["id"]]
        for field in ("implementation_source", "implementation_test", "implementation_state"):
            assert row[field] == owner[field]
        assert row["tests_executed_by_order_generator"] is False
    passive = next(row for row in result["roles"] if row["id"] == "haptic_driver")
    assert passive["implementation_source_is_code"] is False
    rendered = release.render_first_robot_order_review(result)
    for row in result["roles"] + result["linked_decisions"]:
        assert f"(../../{row['implementation_source']})" in rendered
        assert f"(../../{row['implementation_test']})" in rendered
    assert result["complete_robot_purchase_approved"] is False


@pytest.mark.parametrize("bad", [None, "", "../outside.md", "/tmp/outside.md",
                                  "code/nonexistent-order-driver.py"])
@pytest.mark.parametrize("field", ["implementation_source", "implementation_test"])
def test_order_review_rejects_missing_or_unsafe_source_owner(monkeypatch, bad, field):
    source = plan()
    report = release.generate(source)
    projection = release.first_robot_projection(report)
    projection["roles"][0][field] = bad
    monkeypatch.setattr(release, "first_robot_projection", lambda _report: projection)
    with pytest.raises(ValueError, match="ordering source reference"):
        release.first_robot_order_review(source, report)


def test_order_review_requires_classification_for_linked_assembly(monkeypatch):
    source = plan()
    report = release.generate(source)
    projection = release.first_robot_projection(report)
    projection["linked_decisions"][0]["implementation_state"] = ""
    monkeypatch.setattr(release, "first_robot_projection", lambda _report: projection)
    with pytest.raises(ValueError, match="implementation classification"):
        release.first_robot_order_review(source, report)


def test_published_spec_and_listing_quote_can_be_reviewed_before_calibration():
    result = review()
    roles = {row["id"]: row for row in result["roles"]}
    scd = roles["scd40"]
    assert scd["sku"] == "ES-12129-v1"
    assert scd["order_review_status"] == "SOURCE_REVIEWED_CONFIRM_CHECKOUT"
    assert scd["listed_unit_price_usd"] == "33.00"
    assert scd["availability_is_listing_claim_only"] is True
    assert scd["owned_stock_verified"] is False
    assert scd["post_delivery_checks"]
    assert result["complete_robot_purchase_approved"] is False
    assert result["landed_total_verified"] is False


def test_linked_station_prices_and_power_children_are_not_double_counted():
    result = review()
    lines = result["priced_purchase_lines"]
    assert len({line["cost_role_key"] for line in lines}) == len(lines)
    assert sum(line["line_price_cents"] for line in lines) == 23387
    assert result["listed_priced_partial_subtotal_usd"] == "233.87"
    assert result["quoted_subset_excess_over_cap_usd"] == "0.00"
    assert result["exact_overage_for_user_approval_usd"] is None
    assert result["prototype_cap_usd"] == "300.00"
    assert result["budget_change_approved"] is True
    assert sum(line["sku"] == "ES-12129-v1" for line in lines) == 1
    assert sum(line["sku"] == "4082" for line in lines) == 1
    assert sum(line["sku"] == "BOB-16784" for line in lines) == 1
    assert sum(line["sku"] == "CJVL53L0XV2" for line in lines) == 1
    assert sum(line["sku"] == "BO-10143" for line in lines) == 1
    assert sum(line["sku"] == "ES-13522" for line in lines) == 1
    assert sum(line["sku"] == "GST18A05-P1J" for line in lines) == 1
    assert sum(line["sku"] == "HLK-LD2410C" for line in lines) == 1
    assert sum(line["sku"] == "102010448" for line in lines) == 1
    assert sum(line["sku"] == "CS20-02P110-04-1X" for line in lines) == 1
    assert not any(line["id"] in ("soil_probe", "amg8833", "nfc_game_props")
                   for line in lines)


def test_unknown_pack_charger_and_shunt_carrier_are_genuine_sourcing_blockers():
    result = review()
    by_id = {row["id"]: row for row in
             result["roles"] + result["linked_decisions"]}
    for ident in ("protected_ntc_pack", "bq24075_charger_candidate",
                  "ina226", "encoder_magnets"):
        assert by_id[ident]["order_review_status"] == "EXACT_CARRIER_REQUIRED"
        assert by_id[ident]["listed_unit_price_usd"] is None
        assert by_id[ident]["sourcing_blockers"]
    assert by_id["max17048"]["sku"] == "BO-10143"
    assert by_id["max17048"]["listed_unit_price_usd"] == "4.70"
    assert by_id["max17048"]["order_review_status"] == "SOURCE_REVIEWED_CONFIRM_CHECKOUT"
    assert by_id["max17048"]["sourcing_blockers"]
    assert by_id["max17048"]["post_delivery_checks"]
    assert by_id["sht41"]["sku"] == "ES-13522"
    assert by_id["sht41"]["listed_unit_price_usd"] == "3.20"
    assert by_id["sht41"]["order_review_status"] == "SOURCE_REVIEWED_CONFIRM_CHECKOUT"
    assert by_id["sht41"]["sourcing_blockers"]
    assert by_id["sht41"]["post_delivery_checks"]
    assert by_id["bme688"]["sku"] == "24244"
    assert by_id["bme688"]["listed_unit_price_usd"] == "21.99"
    assert by_id["bme688"]["order_review_status"] == "SOURCE_REVIEWED_CONFIRM_CHECKOUT"
    assert by_id["room_controller"]["new_purchase_quantity_if_reported_stock_works"] == 1
    assert "XIAO nRF52840" in by_id["room_controller"]["selection_summary"]
    assert by_id["soil_probe"]["required_first_unit_quantity"] == 0
    assert by_id["room_soil_probe"]["additional_purchase_quantity"] == 0
    assert by_id["amg8833"]["required_first_unit_quantity"] == 0
    assert by_id["room_amg8833"]["additional_purchase_quantity"] == 0


def test_removing_published_evidence_downgrades_review_instead_of_inventing_proof():
    source = plan()
    selected = next(row for row in source["linked_subassemblies"]
                    if row["id"] == "room_scd40")["order_review"]
    selected["spec_sources"] = []
    result = review(source)
    row = next(row for row in result["roles"] if row["id"] == "scd40")
    assert row["order_review_status"] == "PUBLISHED_COMPATIBILITY_REVIEW_REQUIRED"
    assert row["sourcing_blockers"]


def test_review_never_mutates_existing_strict_report_or_source_maps():
    source = plan()
    report = release.generate(source)
    original = copy.deepcopy(report)
    references = copy.deepcopy(release.SOURCE_REFERENCES)
    release.first_robot_order_review(source, report)
    assert report == original
    assert release.SOURCE_REFERENCES == references
    assert release.first_robot_projection(report)["purchase_approved"] is False


@pytest.mark.parametrize("flag", ["--require-first-robot", "--require-release"])
def test_order_review_cannot_be_used_as_strict_release_format(flag):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--format", "order-review-json", flag],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 2
    assert "only print" in result.stderr
    assert not result.stdout


def test_generated_order_review_document_is_current():
    expected = release.render_first_robot_order_review(review())
    saved = release.PLAN.parent / "first-robot-order-review.md"
    assert saved.read_text(encoding="utf-8") == expected


def test_order_review_cli_outputs_are_deterministic_and_fail_closed(tmp_path):
    plan_fixture = tmp_path / "full-feature-plan.json"
    plan_fixture.write_bytes(release.PLAN.read_bytes())

    json_runs = [
        subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--plan",
                str(plan_fixture),
                "--format",
                "order-review-json",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        for _ in range(2)
    ]
    for run in json_runs:
        assert run.returncode == 0
        assert run.stderr == ""
    assert json_runs[0].stdout == json_runs[1].stdout

    parsed = json.loads(json_runs[0].stdout)
    assert parsed["prototype_cap_usd"] == "300.00"
    assert parsed["listed_priced_partial_subtotal_usd"] == "233.87"
    assert parsed["known_prior_paid_usd"] == "13.67"
    assert parsed["quoted_subset_excess_over_cap_usd"] == "0.00"
    assert parsed["exact_overage_for_user_approval_usd"] is None
    assert parsed["budget_change_approved"] is True
    assert parsed["selected_motor_variant_for_order_review"] == "stepper"
    assert parsed["complete_robot_purchase_approved"] is False
    assert parsed["strict_physical_release_approved"] is False
    assert parsed["landed_total_verified"] is False
    assert len(parsed["roles"]) == 49
    assert len(parsed["linked_decisions"]) == 14

    md_runs = [
        subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--plan",
                str(plan_fixture),
                "--format",
                "order-review-markdown",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        for _ in range(2)
    ]
    for run in md_runs:
        assert run.returncode == 0
        assert run.stderr == ""
    assert md_runs[0].stdout == md_runs[1].stdout
    assert md_runs[0].stdout.startswith("# First robot, dock and shared station: ordering review")
    assert "$300.00" in md_runs[0].stdout
    assert "$233.87" in md_runs[0].stdout
    assert md_runs[0].stdout == release.render_first_robot_order_review(parsed)


@pytest.mark.parametrize(
    ("amp_demand", "packs", "delivered", "surplus", "line_cents"),
    [(1, 1, 3, 2, 259), (5, 2, 6, 1, 518)],
)
def test_order_review_cli_prices_whole_packs_without_inventory_credit(
    tmp_path, amp_demand, packs, delivered, surplus, line_cents,
):
    source = plan()
    # The five-part fixture exercises the listing arithmetic, not a different
    # accepted robot installation or physical release.
    next(part for part in source["parts"] if part["id"] == "amp")["per_robot"] = amp_demand
    fixture = tmp_path / "full-feature-plan.json"
    fixture.write_text(json.dumps(source), encoding="utf-8")
    outputs = {}
    for output in ("json", "markdown"):
        run = subprocess.run(
            [sys.executable, str(SCRIPT), "--plan", str(fixture),
             "--format", "order-review-" + output],
            capture_output=True, text=True, timeout=15, check=False,
        )
        assert run.returncode == 0, run.stderr
        assert run.stderr == ""
        outputs[output] = run.stdout
    parsed = json.loads(outputs["json"])
    lines = {row["id"]: row for row in parsed["priced_purchase_lines"]}
    amp = lines["amp"]
    assert amp["quantity"] == amp["requested_quantity"] == amp_demand
    assert amp["units_per_package"] == 3
    assert amp["quantity_packages"] == packs
    assert amp["delivered_quantity"] == delivered
    assert amp["surplus_quantity"] == surplus
    assert amp["package_price_usd"] == "2.59"
    assert amp["line_price_cents"] == line_cents
    tof = lines["cliff_obstacle"]
    assert tof["quantity"] == 8
    assert tof["units_per_package"] == 2
    assert tof["quantity_packages"] == 4
    assert tof["delivered_quantity"] == 8
    assert tof["surplus_quantity"] == 0
    assert tof["line_price_cents"] == 1196
    assert lines["i2c_mux"]["quantity"] == 2
    assert lines["i2c_mux"]["line_price_cents"] == 1390
    roles = {row["id"]: row for row in parsed["roles"]}
    assert roles["amp"]["reported_owned_total"] == 0
    assert roles["amp"]["new_purchase_quantity_if_reported_stock_works"] == amp_demand
    assert parsed["complete_robot_purchase_approved"] is False
    assert parsed["strict_physical_release_approved"] is False
    assert parsed["landed_total_verified"] is False
    markdown = outputs["markdown"]
    assert (f"| robot:amp | {amp_demand} | 3 | {packs} | {delivered} | {surplus} | $2.59 |"
            in markdown)
    assert "| robot:cliff_obstacle | 8 | 2 | 4 | 8 | 0 | $2.99 | $11.96 |" in markdown
    assert "Projected surplus is not received or inspected stock" in markdown


@pytest.mark.parametrize(
    "mutation",
    ["sku", "product_url", "listing_identity", "units_per_package",
     "package_price_usd", "price_basis"],
)
def test_order_review_cli_keeps_unknown_pack_variant_unpriced(tmp_path, mutation):
    source = plan()
    selection = next(part for part in source["parts"] if part["id"] == "amp")["order_review"]
    if mutation in ("sku", "product_url"):
        selection[mutation] += "-unverified-variant"
    else:
        del selection["quote"][mutation]
    fixture = tmp_path / "full-feature-plan.json"
    fixture.write_text(json.dumps(source), encoding="utf-8")
    run = subprocess.run(
        [sys.executable, str(SCRIPT), "--plan", str(fixture), "--format", "order-review-json"],
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert run.returncode == 0, run.stderr
    parsed = json.loads(run.stdout)
    assert not any(row["id"] == "amp" for row in parsed["priced_purchase_lines"])
    amp = next(row for row in parsed["roles"] if row["id"] == "amp")
    assert amp["order_review_status"] == "PACKAGE_QUOTE_REQUIRED"
    assert amp["listed_purchase_projection"]["line_price_cents"] is None
    assert amp["new_purchase_quantity_if_reported_stock_works"] == 1
    assert amp["sourcing_blockers"]
    assert parsed["listed_priced_partial_subtotal_usd"] == "231.28"
    assert parsed["complete_robot_purchase_approved"] is False
    assert parsed["strict_physical_release_approved"] is False
    assert parsed["landed_total_verified"] is False
