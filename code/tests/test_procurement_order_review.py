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
    assert sum(line["line_price_cents"] for line in lines) == 23335
    assert result["listed_priced_partial_subtotal_usd"] == "233.35"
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



@pytest.mark.parametrize("ident", ["dock_ir_emitter_channels", "dock_ir_transistor_channels"])
def test_piece_priced_dock_parts_need_exact_order_quantity_and_price(ident):
    result = review()
    row = next(r for r in result["roles"] + result["linked_decisions"] if r["id"] == ident)
    assert row["order_review_status"] == "CURRENT_QUOTE_REQUIRED"
    assert row["listed_unit_price_usd"] is None
    projection = row["listed_purchase_projection"]
    assert projection["requested_quantity"] == 2
    assert all(projection[k] is None for k in (
        "units_per_package", "delivered_quantity", "surplus_quantity", "line_price_cents",
    ))
    assert not any(line["id"] == ident for line in result["priced_purchase_lines"])

    table = release.render_first_robot_order_review(result).split("## Required checkout work")[0]
    assert f"| {row['cost_role_key']} |" not in table
    assert any(row["cost_role_key"] in blocker for blocker in result["checkout_blockers"])
    assert not result["complete_robot_purchase_approved"]
    assert not result["landed_total_verified"]


def test_priced_lines_keep_listing_claims_and_sourcing_blockers():
    source = plan()
    amp = next(part for part in source["parts"] if part["id"] == "amp")["order_review"]
    prices = []
    for claim, blockers in (("Backordered", ["No confirmed ship date"]), ("Listed available", [])):
        amp["quote"]["availability"] = claim
        amp["sourcing_blockers"] = blockers
        result = review(source)
        line = next(row for row in result["priced_purchase_lines"] if row["id"] == "amp")
        assert line["availability"] == claim
        assert line["availability_is_listing_claim_only"] is True
        assert line["sourcing_blockers"] == blockers
        prices.append((line["line_price_cents"], result["listed_priced_partial_subtotal_usd"]))
    assert prices[0] == prices[1]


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
    assert parsed["listed_priced_partial_subtotal_usd"] == "233.35"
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
    assert "$233.35" in md_runs[0].stdout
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
    [
        "sku",
        "product_url",
        "vendor",
        "listing_identity_sku",
        "listing_identity_url",
        "listing_identity",
        "units_per_package",
        "package_price_usd",
        "price_basis",
        "falsy_price_basis",
        "falsy_units_zero",
        "falsy_units_bool",
        "falsy_package_price",
        "falsy_listing_identity",
    ],
)
def test_order_review_cli_keeps_unknown_pack_variant_unpriced(tmp_path, mutation):
    source = plan()
    selection = next(part for part in source["parts"] if part["id"] == "amp")["order_review"]
    if mutation in ("sku", "product_url", "vendor"):
        selection[mutation] += "-unverified-variant"
    elif mutation == "listing_identity_sku":
        selection["quote"]["listing_identity"]["sku"] += "-other-variant"
    elif mutation == "listing_identity_url":
        selection["quote"]["listing_identity"]["product_url"] += "?variant=other"
    elif mutation == "falsy_price_basis":
        selection["quote"]["price_basis"] = ""
    elif mutation == "falsy_units_zero":
        selection["quote"]["units_per_package"] = 0
    elif mutation == "falsy_units_bool":
        selection["quote"]["units_per_package"] = False
    elif mutation == "falsy_package_price":
        selection["quote"]["package_price_usd"] = ""
    elif mutation == "falsy_listing_identity":
        selection["quote"]["listing_identity"] = {}
    else:
        del selection["quote"][mutation]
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
    assert not any(row["id"] == "amp" for row in parsed["priced_purchase_lines"])
    amp = next(row for row in parsed["roles"] if row["id"] == "amp")
    assert amp["order_review_status"] == "PACKAGE_QUOTE_REQUIRED"
    assert amp["listed_purchase_projection"]["line_price_cents"] is None
    assert amp["new_purchase_quantity_if_reported_stock_works"] == 1
    assert amp["sourcing_blockers"]
    assert any("robot:amp" in blocker for blocker in parsed["checkout_blockers"])
    assert parsed["listed_priced_partial_subtotal_usd"] == "230.76"
    assert parsed["complete_robot_purchase_approved"] is False
    assert parsed["strict_physical_release_approved"] is False
    assert parsed["landed_total_verified"] is False
    markdown = outputs["markdown"]
    assert "| robot:amp | 1 |" not in markdown.split("## Required checkout work")[0]
    assert "robot:amp" in markdown.split("## Required checkout work")[1].split("## All 49")[0]
    assert "State: **PACKAGE_QUOTE_REQUIRED**" in markdown


@pytest.mark.parametrize(
    ("part_id", "expected_subtotal", "spoof_unit_basis"),
    [
        ("amp", "230.76", False),
        ("amp", "230.76", True),
        ("cliff_obstacle", "221.39", False),
        ("cliff_obstacle", "221.39", True),
    ],
)
def test_order_review_cli_rejects_legacy_multipack_when_all_pack_fields_absent(
    tmp_path, part_id, expected_subtotal, spoof_unit_basis,
):
    """A03/Q04: erasing all four pack keys on a known multipack cannot price fractions."""
    source = plan()
    selection = next(part for part in source["parts"] if part["id"] == part_id)["order_review"]
    for key in ("price_basis", "units_per_package", "package_price_usd", "listing_identity"):
        selection["quote"].pop(key, None)
    if spoof_unit_basis:
        selection["quote"]["price_basis"] = "unit"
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
    role_key = f"robot:{part_id}"
    assert not any(row["id"] == part_id for row in parsed["priced_purchase_lines"])
    row = next(item for item in parsed["roles"] if item["id"] == part_id)
    assert row["order_review_status"] == "PACKAGE_QUOTE_REQUIRED"
    assert row["listed_purchase_projection"]["units_per_package"] is None
    assert row["listed_purchase_projection"]["quantity_packages"] is None
    assert row["listed_purchase_projection"]["delivered_quantity"] is None
    assert row["listed_purchase_projection"]["line_price_cents"] is None
    assert row["sourcing_blockers"]
    assert any(role_key in blocker for blocker in parsed["checkout_blockers"])
    assert parsed["listed_priced_partial_subtotal_usd"] == expected_subtotal
    assert parsed["listed_priced_partial_subtotal_usd"] != "232.14"
    assert parsed["complete_robot_purchase_approved"] is False
    assert parsed["strict_physical_release_approved"] is False
    assert parsed["landed_total_verified"] is False
    markdown = outputs["markdown"]
    listed_table = markdown.split("## Listed order quantities")[1].split("## Required checkout")[0]
    checkout_section = markdown.split("## Required checkout work")[1].split("## All 49")[0]
    assert f"| {role_key} |" not in listed_table
    assert role_key in checkout_section
    assert f"### {role_key}" in markdown
    assert "State: **PACKAGE_QUOTE_REQUIRED**" in markdown


@pytest.mark.parametrize(("target", "field", "value"), [
    ("plan", "order_review", []),
    ("contract", "reviewed_on", []),
    ("contract", "post_delivery_checks", [1]),
    ("part", "order_review", None),
    ("selection", "sourcing_blockers", "pending"),
    ("station", "selected_linked_decision", {}),
    ("linked", "cost_binding", []),
    ("linked", "post_delivery_checks", ["inspect", None]),
    ("quote", "evidence_kind", []),
    ("quote", "evidence_kind", {}),
    ("quote", "observed_on", "2026-02-31"),
])
def test_order_review_cli_rejects_malformed_metadata(tmp_path, target, field, value):
    source = plan()
    part = next(row for row in source["parts"] if row["id"] == "cliff_obstacle")
    station = next(row for row in source["room_pod"]["modules"] if row["id"] == "scd40")
    linked = next(row for row in source["linked_subassemblies"]
                  if row["id"] == "n20_motor_candidate")
    rows = {
        "plan": source, "contract": source["order_review"], "part": part,
        "selection": part["order_review"], "quote": part["order_review"]["quote"],
        "station": station["order_review"], "linked": linked["order_review"],
    }
    rows[target][field] = value
    fixture = tmp_path / "plan.json"
    fixture.write_text(json.dumps(source), encoding="utf-8")
    for output in ("json", "markdown"):
        run = subprocess.run(
            [sys.executable, str(SCRIPT), "--plan", str(fixture),
             "--format", "order-review-" + output],
            capture_output=True, text=True, timeout=15, check=False,
        )
        assert run.returncode == 2 and not run.stdout
        assert ("observation date" if field == "observed_on" else field) in run.stderr
        assert "Traceback" not in run.stderr


@pytest.mark.parametrize(
    ("part_id", "quote_shape", "expected_subtotal"),
    [
        ("amp", {}, "230.76"),
        ("amp", {"unit_price_usd": "0.86", "observed_on": "2026-12-04",
                 "availability": "In stock", "evidence_kind": None}, "230.76"),
        ("amp", {"unit_price_usd": "0.86", "observed_on": "2026-12-04",
                 "availability": "In stock", "evidence_kind": "unknown"}, "230.76"),
        ("cliff_obstacle", {}, "221.39"),
        ("i2c_mux", {}, "219.45"),
        ("amp", {"unit_price_usd": "0.86", "observed_on": "2026-12-04"}, "230.76"),
        ("i2c_mux", {"unit_price_usd": "6.95", "observed_on": "2026-12-04"}, "219.45"),
        ("i2c_mux", {"unit_price_usd": "6.95", "observed_on": "2026-12-04",
                     "availability": "", "evidence_kind": "manufacturer_listing"}, "219.45"),
        ("i2c_mux", {"unit_price_usd": "", "observed_on": "2026-12-04",
                     "availability": "In stock", "evidence_kind": "manufacturer_listing"},
         "219.45"),
        ("i2c_mux", {"availability": "In stock", "evidence_kind": "manufacturer_listing"},
         "219.45"),
    ],
)
def test_order_review_cli_keeps_empty_and_incomplete_quotes_unpriced_and_blocked(
    tmp_path, part_id, quote_shape, expected_subtotal,
):
    """A03/Q04: empty {} and incomplete quotes never price and surface in checkout blockers."""
    source = plan()
    selection = next(part for part in source["parts"] if part["id"] == part_id)["order_review"]
    selection["quote"] = copy.deepcopy(quote_shape)
    direct = release._order_listing_package_projection(
        {**selection, "quote": {}}, 1,
    )
    assert direct["units_per_package"] is None
    assert direct["line_price_cents"] is None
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
    role_key = f"robot:{part_id}"
    assert not any(row["id"] == part_id for row in parsed["priced_purchase_lines"])
    row = next(item for item in parsed["roles"] if item["id"] == part_id)
    assert row["order_review_status"] == "CURRENT_QUOTE_REQUIRED"
    assert row["listed_unit_price_usd"] is None
    assert row["listed_purchase_projection"]["line_price_cents"] is None
    assert row["sourcing_blockers"]
    assert any(role_key in blocker for blocker in parsed["checkout_blockers"])
    assert parsed["listed_priced_partial_subtotal_usd"] == expected_subtotal
    assert parsed["complete_robot_purchase_approved"] is False
    assert parsed["strict_physical_release_approved"] is False
    assert parsed["landed_total_verified"] is False
    markdown = outputs["markdown"]
    listed_table = markdown.split("## Listed order quantities")[1].split("## Required checkout")[0]
    checkout_section = markdown.split("## Required checkout work")[1].split("## All 49")[0]
    assert f"| {role_key} |" not in listed_table
    assert role_key in checkout_section
    assert "State: **CURRENT_QUOTE_REQUIRED**" in markdown


def test_order_review_preserves_genuine_unit_listings_and_accepted_stock_before_pack_rounding():
    """P03/A03: unit listings stay unit-priced and stock reduces demand before pack rounding."""
    result = review()
    lines = {row["id"]: row for row in result["priced_purchase_lines"]}
    for ident, qty, unit_usd, line_cents in (
        ("i2c_mux", 2, "6.95", 1390),
        ("speaker", 1, "4.44", 444),
        ("fsr", 2, "9.35", 1870),
    ):
        row = lines[ident]
        assert row["requested_quantity"] == qty
        assert row["units_per_package"] == 1
        assert row["quantity_packages"] == qty
        assert row["delivered_quantity"] == qty
        assert row["surplus_quantity"] == 0
        assert row["package_price_usd"] == unit_usd
        assert row["line_price_cents"] == line_cents

    # A distinct single-unit listing with explicit unit basis remains supported.
    unit_plan = plan()
    amp_sel = next(part for part in unit_plan["parts"] if part["id"] == "amp")["order_review"]
    amp_sel["vendor"] = "Example Single-Unit Vendor"
    amp_sel["sku"] = "AMP-UNIT-1PC"
    amp_sel["product_url"] = "https://example.com/amp-unit-1pc"
    amp_sel["quote"] = {
        "unit_price_usd": "3.10",
        "price_basis": "unit",
        "observed_on": "2026-12-04",
        "availability": "In stock as single unit",
        "evidence_kind": "manufacturer_listing",
    }
    unit_result = review(unit_plan)
    unit_amp = next(row for row in unit_result["priced_purchase_lines"] if row["id"] == "amp")
    assert unit_amp["units_per_package"] == 1
    assert unit_amp["quantity_packages"] == 1
    assert unit_amp["delivered_quantity"] == 1
    assert unit_amp["surplus_quantity"] == 0
    assert unit_amp["line_price_cents"] == 310

    # Accepted stock reduces demand before whole-pack rounding (7 -> 4 packs, 6 -> 3 packs).
    for owned, expected_demand, expected_packs, expected_surplus, expected_cents in (
        (1, 7, 4, 1, 1196),
        (2, 6, 3, 0, 897),
    ):
        stocked = plan()
        next(part for part in stocked["parts"] if part["id"] == "cliff_obstacle")[
            "reported_owned_total"
        ] = owned
        stocked_review = review(stocked)
        tof = next(row for row in stocked_review["priced_purchase_lines"]
                   if row["id"] == "cliff_obstacle")
        assert tof["requested_quantity"] == expected_demand
        assert tof["units_per_package"] == 2
        assert tof["quantity_packages"] == expected_packs
        assert tof["surplus_quantity"] == expected_surplus
        assert tof["line_price_cents"] == expected_cents
        tof_role = next(row for row in stocked_review["roles"] if row["id"] == "cliff_obstacle")
        assert tof_role["reported_owned_total"] == owned
        assert tof_role["owned_stock_verified"] is False


def test_required_subcomponents_incomplete_without_double_charging():
    """#492/#500/#503/#530: structured child BOMs stay HOLD without changing $233.35."""
    result = review()
    assert result["listed_priced_partial_subtotal_usd"] == "233.35"
    by_id = {row["id"]: row for row in result["roles"] + result["linked_decisions"]}

    room = by_id["room_controller"]
    room_sub_ids = {item["id"] for item in room["required_subcomponents"]}
    assert {
        "room_ext_3v3_regulator", "room_power_branch_parts",
        "room_usb_c_data_cable", "room_ventilated_enclosure",
    } <= room_sub_ids
    assert room["subcomponents_complete"] is False
    assert "station:room_controller" in result["incomplete_required_subcomponents"]

    amp = by_id["amp"]
    amp_subs = {item["id"]: item for item in amp["required_subcomponents"]}
    assert amp_subs["amp_vin_shared_5v_rail"]["linked_decision_id"] == "boost_5v_candidate"
    assert amp_subs["amp_vin_shared_5v_rail"]["expected_sku"] == "4082"
    assert "amp_vin_branch_leads_connector" in amp_subs
    assert "amp_vin_branch_protection" in amp_subs
    assert "amp_local_decoupling" in amp_subs
    assert amp["subcomponents_complete"] is False

    fsr = by_id["fsr"]
    fsr_subs = {item["id"]: item for item in fsr["required_subcomponents"]}
    assert set(fsr_subs) == {"fsr_divider_belly_ain0", "fsr_divider_jaw_ain1"}
    assert fsr_subs["fsr_divider_belly_ain0"]["adc_channel"] == "AIN0"
    assert fsr_subs["fsr_divider_jaw_ain1"]["adc_channel"] == "AIN1"
    assert sum(item["quantity_per_unit"] for item in fsr_subs.values()) == 2
    assert sum(item["fleet_quantity"] for item in fsr_subs.values()) == 10
    assert all(item["calibration_qualified"] is False for item in fsr_subs.values())
    assert fsr["subcomponents_complete"] is False

    rendered = release.render_first_robot_order_review(result)
    assert "SCD40 ASC policy (#530)" in rendered


def test_encoder_magnet_kit_bundled_position_resolution():
    """#504: unknown holds, all-covered=0 (unverified), one rejected=1."""
    source = plan()
    report = release.generate(source)

    unknown = release.first_robot_order_review(source, report)
    m_unknown = next(r for r in unknown["roles"] if r["id"] == "encoder_magnets")
    assert m_unknown["encoder_magnet_allocation"]["unknown_count"] == 3
    assert m_unknown["encoder_magnet_allocation"]["separate_sku_required_quantity"] is None
    assert m_unknown["encoder_magnet_allocation"]["kit_candidate_verified_stock"] is False
    assert m_unknown["order_review_status"] == "EXACT_CARRIER_REQUIRED"

    covered = release.first_robot_order_review(
        source, report,
        magnet_position_fits={
            "nose": "kit_covered", "left_wheel": "kit_covered", "right_wheel": "kit_covered",
        },
    )
    m_cov = next(r for r in covered["roles"] if r["id"] == "encoder_magnets")
    assert m_cov["new_purchase_quantity_if_reported_stock_works"] == 0
    assert m_cov["encoder_magnet_allocation"]["separate_sku_required_quantity"] == 0
    assert m_cov["encoder_magnet_allocation"]["kit_candidate_verified_stock"] is False

    one_rej = release.first_robot_order_review(
        source, report,
        magnet_position_fits={
            "nose": "kit_covered", "left_wheel": "rejected", "right_wheel": "kit_covered",
        },
    )
    m_rej = next(r for r in one_rej["roles"] if r["id"] == "encoder_magnets")
    assert m_rej["new_purchase_quantity_if_reported_stock_works"] == 1
    assert m_rej["encoder_magnet_allocation"]["separate_sku_required_quantity"] == 1
    assert m_rej["order_review_status"] == "EXACT_CARRIER_REQUIRED"


def test_actuator_reset_bias_profile_separation_and_bumper_non_substitution():
    """#508: separate stepper/DC GPIO23 roles and keep bumper pull-up distinct."""
    source = plan()
    step_report = release.generate(source)
    step_review = release.first_robot_order_review(source, step_report)
    bias = step_review["actuator_reset_bias"]
    assert bias["active_actuator_profile"] == "stepper"
    assert bias["gpio23_role"] == "right_stepper_in4"
    assert bias["first_unit_bias_count"] == 10
    assert bias["fleet_bias_count"] == 50
    assert bias["bumper_pullup_separate_from_actuator_bias"] is True
    assert bias["all_carriers_verified"] is False

    dc_report = dict(step_report, physical_motor_variant_in_cart="dc")
    dc_review = release.first_robot_order_review(source, dc_report)
    dc_bias = dc_review["actuator_reset_bias"]
    assert dc_bias["active_actuator_profile"] == "dc"
    assert dc_bias["gpio23_role"] == "dc_hc123_heartbeat"
    assert dc_bias["first_unit_bias_count"] == 7
    assert dc_bias["fleet_bias_count"] == 35
    assert dc_bias["bumper_pullup_separate_from_actuator_bias"] is True


def test_order_review_excludes_paired_rgb_lines_when_rgb_disabled():
    """#505: reviewed disabled RGB removes robot:rgb ($1.50) and robot:logic_level ($0.12)."""
    source = plan()
    receipt_ok = {
        "result": "pass",
        "evidence_url": "https://example.org/rgb-disabled-review",
        "tested_on": "2026-12-04",
        "reviewer": "alice",
    }
    report = release.generate(source, {"system": {"rgb_feature_disposition": {
        "enabled": False, "reviewed": True, "receipt": receipt_ok,
        "excluded_roles": ["rgb", "logic_level"],
    }}})
    disabled_review = release.first_robot_order_review(source, report)
    assert disabled_review["rgb_enabled"] is False
    by_id = {row["id"]: row for row in disabled_review["roles"]}
    for ident in ("rgb", "logic_level"):
        assert by_id[ident]["required_first_unit_quantity"] == 0
        assert by_id[ident]["new_purchase_quantity_if_reported_stock_works"] == 0
        assert by_id[ident]["order_review_status"] == "DISABLED_PAIRED_RGB_NOT_ORDERED"
    line_ids = {line["id"] for line in disabled_review["priced_purchase_lines"]}
    assert "rgb" not in line_ids and "logic_level" not in line_ids
    assert disabled_review["listed_priced_partial_subtotal_usd"] == "231.73"
