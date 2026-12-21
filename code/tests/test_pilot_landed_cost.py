"""Current delivered quote must cover every exact first-unit pilot sample.

Synthetic fixtures exercise accounting, not real supplier or hardware release.
"""
import importlib.util
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "code/scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location(
    "pilot_landed_quote", SCRIPTS / "procurement_release.py"
)
procurement = importlib.util.module_from_spec(spec)
spec.loader.exec_module(procurement)


@pytest.fixture
def pilot():
    plan = json.loads(procurement.PLAN.read_text(encoding="utf-8"))
    report = procurement.generate(plan, {})
    cart = procurement.pilot_supplier_cart(report)
    return report, cart


def quoted_evidence(cart):
    now = date.today().isoformat()
    lines = []
    for item in cart["items"]:
        line = {
            "role_key": "pilot:" + item["id"],
            "seller": item["checkout_seller_candidate"],
            "sku": item["sku"],
            "quantity_packages": item["quantity_packages"],
            "units_per_package": item["units_per_package"],
            "package_price_usd": format(item["package_price_usd"], ".2f"),
            "quote_reference": "synthetic quoted SKU " + item["sku"],
            "quoted_at": now,
            "stock_checked_at": now,
            "stock_availability": "in_stock",
            "stock_evidence_url": item["product_url"],
        }
        if item["surplus_quantity"]:
            line["minimum_pack_review"] = {
                "extra_units": item["surplus_quantity"],
                "seller_minimum_pack_url": item["product_url"],
                "reviewed": True,
            }
        lines.append(line)
    sellers = sorted({item["checkout_seller_candidate"] for item in cart["items"]})
    charges = [{
        "seller": seller,
        "shipping_usd": "1.00" if index == 0 else "0.00",
        "tax_usd": "0.50" if index == 0 else "0.00",
        "duties_usd": "0.00",
        "discount_usd": "0.00",
    } for index, seller in enumerate(sellers)]
    return {"pilot_costs": {
        "scope": "pilot_samples", "currency": "USD",
        "paid_orders_complete": True,
        "paid_orders": [{
            "order_reference": "previous_spending",
            "total_paid_usd": "13.67",
            "allocations": [{"role_key": "robot:xiao_sense", "quantity": 1}],
        }],
        "lines": lines,
        "seller_charges": charges,
        "inventory": [],
        "paid_in_flight": [],
    }}


def test_full_pilot_sample_landed_cost_accounts_for_sellers_and_prior_spend(pilot):
    report, cart = pilot
    assert cart["exact_sku_count"] == 13
    assert cart["component_quantity"] == 17
    result = procurement.pilot_landed_cost(report, quoted_evidence(cart))
    assert result["scope"] == "pilot_samples"
    assert result["exact_sample_skus"] == 13
    assert result["sample_component_quantity"] == 17
    assert result["calculation_complete_not_physical_approval"] is True
    assert result["payable_now_cents"] == 5411
    assert result["prior_paid_orders_cents"] == 1367
    assert result["documented_prior_paid_minimum_cents"] == 1367
    assert "Previously paid: $13.67" in procurement.cost_quote_markdown(result)
    assert result["prototype_cumulative_cents"] == 6778
    assert result["within_prototype_cap"] is True
    assert result["full_first_robot_purchase_approved"] is False
    assert result["motor_or_lithium_charge_authorized"] is False



@pytest.mark.parametrize("complete", [False, True])
@pytest.mark.parametrize("format_name", ["pilot-landed-cost-json", "pilot-landed-cost-markdown"])
def test_pilot_cli_distinguishes_quote_from_unquoted_bench_needs(
    pilot, complete, format_name, monkeypatch, capsys,
):
    _, cart = pilot
    selected = next(item for item in cart["items"] if item["id"] == "i2c_mux")
    requirements = selected["pilot_scope_requirements"]
    evidence = quoted_evidence(cart) if complete else {}
    load = procurement._load_cli_json

    def load_offline(path, label):
        return evidence if label == "evidence" else load(path, label)

    monkeypatch.setattr(procurement, "_load_cli_json", load_offline)
    monkeypatch.setattr(sys, "argv", [
        "procurement_release.py", "--format", format_name, "--evidence", "synthetic.json",
    ])
    assert procurement.main() == 0
    text = capsys.readouterr().out
    if format_name.endswith("json"):
        result = json.loads(text)
        assert result["calculation_complete_not_physical_approval"] is complete
        assert not result["full_first_robot_purchase_approved"]
        assert not result["motor_or_lithium_charge_authorized"]
        assert result["unquoted_pilot_bench_requirements"] == [{
            "sku": selected["sku"], "sample_quantity": selected["quantity"], **requirements,
        }]
        mux_req = result["unquoted_pilot_bench_requirements"][0]
        assert mux_req["jumper_and_pullup_inventory"]["board_revision_verified"] is False
        assert mux_req["related_physical_trial_gate"] == (
            "sixteen_mux_channel_400khz_pullups_rise_and_sink_trials"
        )
        assert mux_req["related_physical_trial_measured"] is False
        assert len(mux_req["accessory_cost_and_stock_status"]) == 2
        assert all(
            not acc["included_in_quote"] and acc["unit_price_usd"] is None
            for acc in mux_req["accessory_cost_and_stock_status"]
        )
    else:
        assert selected["sku"] in text
        assert "1 for a single lane, 2 for paired evaluation" in text
        assert "outside this quote (stock and cost not verified)" in text
        assert all(accessory in text for accessory in requirements["required_accessories"])
        assert "sixteen_mux_channel_400khz_pullups_rise_and_sink_trials" in text
        assert "measured=NO (unmeasured)" in text
        assert "Jumper/pull-up inventory" in text
        assert "Accessory cost/stock status:" in text
        assert "pull-up configuration" in text
        assert "COM-05-067" not in text


@pytest.mark.parametrize("mutation", [
    "empty", "missing_seller_charge", "mismatched_sku",
    "wrong_storefront", "untrusted_stock_url",
    "stale_quote", "unknown_prior_spend", "unverified_inventory",
    "zero_prior_spend", "underpaid_sense", "unrelated_paid_allocation",
    "nonstring_role", "broken_url",
])
def test_pilot_quote_fails_closed_for_missing_or_wrong_evidence(pilot, mutation):
    report, cart = pilot
    evidence = quoted_evidence(cart)
    cost = evidence["pilot_costs"]
    if mutation == "empty":
        evidence = {}
    elif mutation == "missing_seller_charge":
        cost["seller_charges"].pop()
    elif mutation == "mismatched_sku":
        cost["lines"][0]["sku"] = "similar_other_revision"
    elif mutation == "wrong_storefront":
        cost["lines"][0]["seller"] = "another seller"
    elif mutation == "untrusted_stock_url":
        cost["lines"][0]["stock_evidence_url"] = "https://example.com/stock"
    elif mutation == "stale_quote":
        cost["lines"][0]["quoted_at"] = "2020-01-01"
        cost["lines"][0]["stock_checked_at"] = "2020-01-01"
    elif mutation == "unknown_prior_spend":
        del cost["paid_orders"]
    elif mutation == "zero_prior_spend":
        cost["paid_orders"] = []
    elif mutation == "underpaid_sense":
        cost["paid_orders"][0]["total_paid_usd"] = "13.66"
    elif mutation == "unrelated_paid_allocation":
        cost["paid_orders"][0]["allocations"][0]["role_key"] = "robot:oled"
    elif mutation == "nonstring_role":
        cost["lines"][0]["role_key"] = ["pilot:not-a-hashable-key"]
    elif mutation == "broken_url":
        cost["lines"][0]["stock_evidence_url"] = "https://[broken"
    elif mutation == "unverified_inventory":
        cost["inventory"] = [{
            "role_key": cost["lines"][0]["role_key"],
            "usable_allocated": 1,
            "inspection_receipt_url": "https://example.com/not-verified",
            "acquisition_kind": "already_owned",
        }]
    result = procurement.pilot_landed_cost(report, evidence)
    assert not result["calculation_complete_not_physical_approval"]
    assert result["payable_now_cents"] is None
    assert result["prototype_cumulative_cents"] is None
    assert result["full_first_robot_purchase_approved"] is False
    assert result["errors"]


def test_pilot_samples_do_not_relabel_or_release_original_evaluation(pilot):
    report, cart = pilot
    evidence = quoted_evidence(cart)
    result = procurement.pilot_landed_cost(report, evidence)
    assert result["scope"] == "pilot_samples"
    unrelated = procurement.cost_quote(report, {}, "evaluation")
    assert unrelated["scope"] == "evaluation"
    assert not unrelated["calculation_complete_not_physical_approval"]
    assert not report["order_released"]


def test_pilot_cli_does_not_claim_budget_with_zero_prior_spend(tmp_path, pilot):
    """The real pilot JSON entry point cannot erase the confirmed Sense cost."""
    _, cart = pilot
    evidence = quoted_evidence(cart)
    evidence["pilot_costs"]["paid_orders"] = []
    path = tmp_path / "pilot-quote.json"
    path.write_text(json.dumps(evidence), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "procurement_release.py"),
         "--format", "pilot-landed-cost-json", "--evidence", str(path)],
        cwd=ROOT / "code", capture_output=True, text=True, check=False,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert not output["calculation_complete_not_physical_approval"]
    assert output["payable_now_cents"] is None
    assert output["prototype_cumulative_cents"] is None
    assert output["within_prototype_cap"] is False
    assert any("Sense" in error for error in output["errors"])


def test_pilot_cli_invalid_zero_payment_reports_known_floor_not_zero(tmp_path, pilot):
    """Both normal CLI views preserve the known receipt and withhold release."""
    _, cart = pilot
    evidence = quoted_evidence(cart)
    evidence["pilot_costs"]["paid_orders"] = []
    path = tmp_path / "no-sense-order.json"
    path.write_text(json.dumps(evidence), encoding="utf-8")
    for output_format in ("pilot-landed-cost-json", "pilot-landed-cost-markdown"):
        completed = subprocess.run(
            [sys.executable, str(SCRIPTS / "procurement_release.py"),
             "--format", output_format, "--evidence", str(path)],
            cwd=ROOT / "code", capture_output=True, text=True, check=False,
            timeout=20,
        )
        assert completed.returncode == 0, completed.stderr
        if output_format.endswith("json"):
            report = json.loads(completed.stdout)
            assert not report["calculation_complete_not_physical_approval"]
            assert report["prior_paid_orders_cents"] is None
            assert report["documented_prior_paid_minimum_cents"] == 1367
            assert report["prototype_cumulative_cents"] is None
            assert not report["within_prototype_cap"]
        else:
            assert (
                "Previously paid: unknown (confirmed minimum $13.67)"
                in completed.stdout
            )
            assert "Previously paid: $0.00" not in completed.stdout
            assert "Payable now: unknown" in completed.stdout


@pytest.mark.parametrize(
    ("url_mutator", "should_pass"),
    [
        (lambda u: u, True),
        (lambda u: u.rstrip("/") + "/", True),
        (lambda u: "https://" + u.split("/")[2] + "/", False),
        (lambda u: "https://" + u.split("/")[2] + "/products/BOB-13282", False),
        (lambda u: u + "?variant=other", False),
        (lambda u: u + "#section", False),
        (lambda u: u.replace("https://", "https://user:pass@", 1), False),
        (
            lambda u: u.replace(
                u.split("/")[2], u.split("/")[2] + ":8443", 1,
            ),
            False,
        ),
        (lambda u: u + "\\bypass", False),
        (lambda u: "https://evil.example/products/BOB-16784", False),
        (lambda u: "https://[broken", False),
    ],
)
def test_pilot_stock_evidence_url_binds_to_canonical_product_url(pilot, url_mutator, should_pass):
    report, cart = pilot
    evidence = quoted_evidence(cart)
    original = evidence["pilot_costs"]["lines"][0]["stock_evidence_url"]
    evidence["pilot_costs"]["lines"][0]["stock_evidence_url"] = url_mutator(original)
    result = procurement.pilot_landed_cost(report, evidence)
    assert result["calculation_complete_not_physical_approval"] is should_pass


def test_pilot_rejects_one_piece_quote_for_two_piece_tof_pack_unless_reviewed(pilot):
    report, cart = pilot
    evidence = quoted_evidence(cart)
    tof_line = next(
        line for line in evidence["pilot_costs"]["lines"]
        if line["role_key"] == "pilot:cliff_obstacle"
    )
    tof_line["units_per_package"] = 1
    tof_line["package_price_usd"] = "1.50"
    tof_line.pop("minimum_pack_review", None)
    rejected = procurement.pilot_landed_cost(report, evidence)
    assert rejected["calculation_complete_not_physical_approval"] is False
    assert any("units_per_package" in err for err in rejected["errors"])

    tof_line["pack_variant_review"] = {
        "reviewed": True,
        "reviewer": "bench-reviewer",
        "reviewed_on": date.today().isoformat(),
        "units_per_package": 1,
        "evidence_url": tof_line["stock_evidence_url"],
    }
    accepted = procurement.pilot_landed_cost(report, evidence)
    assert accepted["calculation_complete_not_physical_approval"] is True
