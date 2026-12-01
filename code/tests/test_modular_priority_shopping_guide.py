"""Validate the concise modular priority shopping table against canonical data."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs/hardware/modular-priority-shopping-guide.md"
PLAN = ROOT / "docs/hardware/full-feature-plan.json"
ORDER_REVIEW = ROOT / "docs/hardware/first-robot-order-review.md"


def _priced_skus(plan: dict) -> set[str]:
    skus: set[str] = set()
    containers = [
        *plan["parts"],
        *plan["room_pod"]["modules"],
        *plan["linked_subassemblies"],
    ]
    for entry in containers:
        review = entry.get("order_review") or {}
        if review.get("quote", {}).get("unit_price_usd") is not None and review.get("sku"):
            skus.add(review["sku"])
    return skus


def test_modular_priority_table_is_concise_and_single_table():
    text = GUIDE.read_text(encoding="utf-8")
    non_empty = [line for line in text.splitlines() if line.strip()]
    assert len(non_empty) <= 65
    assert text.count("| Priority / Module |") == 1
    assert "full-feature-plan.json" in text
    assert "first-robot-order-review.md" in text
    for token in ("$300.00", "$226.21", "$13.67", "HOLD"):
        assert token in text

    no_code = re.sub(r"`[^`\n]+`", "", text)
    assert "$" not in no_code
    assert "`\\$" not in text


def test_modular_priority_table_matches_canonical_skus_and_totals():
    text = GUIDE.read_text(encoding="utf-8")
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    order_review = ORDER_REVIEW.read_text(encoding="utf-8")
    assert "$226.21" in order_review and "$300.00" in order_review

    for sku in sorted(_priced_skus(plan)):
        assert sku in text, f"missing priced SKU {sku}"

    # Verify all row prices in column 7 sum to $226.21 without buying new Adafruit parts.
    total = Decimal("0.00")
    for line in text.splitlines():
        if not line.startswith("|") or line.startswith(("| Priority / Module |", "| :---")):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells[0] == "**Total**":
            assert "$226.21" in cells[6]
            continue
        assert "adafruit.com" not in line.lower()
        if "adafruit" in line.lower():
            assert "$0.00" in cells[6]
        match = re.search(r"\$([0-9]+\.[0-9]{2})", cells[6])
        if match:
            total += Decimal(match.group(1))
    assert total == Decimal("226.21")
