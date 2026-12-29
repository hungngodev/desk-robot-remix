"""Project one Pip, its dock and one room station. Never authorize a purchase."""

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from urllib.parse import urlsplit

PLAN = Path(__file__).resolve().parents[2] / "docs/hardware/full-feature-plan.json"


@dataclass(frozen=True, slots=True)
class Line:
    role: str
    name: str
    scope: str
    need: int
    order: int
    cost: Decimal | None
    paid: Decimal = Decimal(0)
    evidence: str = ""
    seller: str = ""


def _count(role, value, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{role}: invalid quantity {value!r}")
    return value


def _usd(role, value):
    if not isinstance(value, str) or not re.fullmatch(r"\d+\.\d{2,4}", value) or not Decimal(value):
        raise ValueError(f"{role}: invalid USD price {value!r}")
    return Decimal(value)


def _listing(role, offer, missing):
    quote = offer["quote"]
    identity = {k: offer[k] for k in ("vendor", "sku", "product_url")}
    if any(not v or "adafruit" in v.lower() for v in identity.values()):
        raise ValueError(f"{role}: prohibited or missing source")
    url = urlsplit(offer["product_url"])
    if url.scheme != "https" or not url.hostname or url.username is not None:
        raise ValueError(f"{role}: missing listing URL")
    observed = date.fromisoformat(quote["observed_on"])
    basis = quote.get("price_basis", "piece")
    if basis == "package":
        if quote.get("listing_identity") != identity:
            raise ValueError(f"{role}: pack belongs to another listing")
        size = _count(role, quote["units_per_package"])
        price = _usd(role, quote["package_price_usd"])
        lots = (missing + size - 1) // size
        units = lots * size
        label = f"{lots} × {size}-pack @ ${price}"
    elif basis == "piece" and "package_price_usd" not in quote:
        minimum = _count(role, quote.get("minimum_order_units", 1))
        step = _count(role, quote.get("order_increment", 1))
        units = ((max(missing, minimum) + step - 1) // step) * step
        lots = units
        price = _usd(role, quote["unit_price_usd"])
        label = f"{units} × ${price}"
    else:
        raise ValueError(f"{role}: unsupported price basis")
    cost = (lots * price).quantize(Decimal("0.01"), ROUND_HALF_UP)
    link = f"[{offer['vendor']} {offer['sku']}]({offer['product_url']})"
    if "price_url" in quote:
        label = f"[{label}]({quote['price_url']})"
    seller = url.hostname.removeprefix("www.")
    return units, cost, f"{link} · {label} · {observed}", seller


def _line(item, scope, need, offer):
    role, name = item["id"], item["name"]
    stock = min(need, _count(role, item.get("reported_owned_total", 0), 0))
    ordered = _count(role, item.get("ordered_unreceived_total", 0), 0)
    paid = _usd(role, item["prior_paid_usd"]) if "prior_paid_usd" in item else Decimal(0)
    if role == "xiao_sense" and (paid != Decimal("13.67") or ordered != 1):
        raise ValueError("xiao_sense: reconcile prior payment before changing this order")
    missing = _count(role, need) - stock - ordered
    if missing <= 0:
        source = "Paid, inspect delivery" if ordered else f"Reuse {stock}, inspect"
        return Line(role, name, scope, need, 0, Decimal(0), paid, source)
    if "estimated_owned_total" in item:
        return Line(role, name, scope, need, 0, None, paid, f"Recount, {stock} documented")
    if "quote" not in offer:
        action = offer.get("quote_gap", "Quote needed")
        return Line(role, name, scope, need, 0, None, paid, action)
    order, cost, source, seller = _listing(role, offer, missing)
    return Line(role, name, scope, need, order, cost, paid, source, seller)


def project(plan) -> list[Line]:
    """Resolve links to their owners before extending any listing price."""
    rows = []
    parts = plan["parts"]
    modules = plan["room_pod"]["modules"]
    links = {d["id"]: d for d in plan["linked_subassemblies"]}
    policy = plan["order_review"]
    if (
        (len(parts), len(modules), len(links)) != (42, 7, 14)
        or policy["scope"] != "one_robot_one_dock_one_shared_station"
        or policy["selected_motor_variant"] != "stepper"
        or policy["fuel_gauge_count"] != 1
    ):
        raise ValueError("Reconcile the one-unit scope before changing the component count")
    all_items = parts + modules + plan["linked_subassemblies"]
    if len({item["id"] for item in all_items}) != len(all_items):
        raise ValueError("Duplicate role or linked decision")
    owners = {}
    references = []

    def add(item, scope, need, offer):
        rows.append(_line(item, scope, need, offer))
        for extra in offer.get("required_subcomponents", ()):
            key = extra["id"]
            if extra["cost_binding"] in ("separate_unresolved", "separate_candidate"):
                owners[key] = item["id"]
                rows.append(_line(extra, scope, extra["quantity_per_unit"], extra))
            elif extra["cost_binding"] in ("linked_existing_role", "linked_existing_decision"):
                references.append(extra)
            else:
                raise ValueError(f"{key}: unsupported cost binding")

    scopes = {item["id"]: {"pet": "Pip", "dock": "Dock"}[item["group"]] for item in parts}
    for item in parts:
        add(item, scopes[item["id"]], item["per_robot"], item.get("order_review", {}))

    for item in modules:
        key = item["order_review"]["selected_linked_decision"]
        decision = links.pop(key, {})
        if decision.get("parent_role") != item["id"]:
            raise ValueError(f"{key}: missing or incorrect station role")
        offer = decision["order_review"]
        if item.get("purchase_status") == "conditional_optional":
            if offer["cost_binding"] != "none":
                raise ValueError(f"{key}: cannot charge deferred option")
            rows.append(Line(item["id"], item["name"], "Deferred", 0, 0, None))
        elif offer["cost_binding"] == "parent":
            add(item, "Station", item["quantity_per_room"], offer)
        else:
            raise ValueError(f"{key}: missing station price binding")

    for decision in links.values():
        key = decision["id"]
        offer = decision["order_review"]
        if decision["parent_role"] not in scopes:
            raise ValueError(f"{key}: missing parent")
        if offer["cost_binding"] == "none" and offer["disposition"] == "rejected_alternative":
            rows.append(Line(key, decision["name"], "Alternate", 0, 0, None))
        elif offer["cost_binding"] == "additional_component":
            need = _count(key, decision["quantity_per_unit"])
            if need * plan["target_robots"] != decision["fleet_quantity"]:
                raise ValueError(f"{key}: inconsistent quantities")
            add(decision, scopes[decision["parent_role"]], need, offer)
        else:
            raise ValueError(f"{key}: unsupported cost binding")

    if len({row.role for row in rows}) != len(rows):
        raise ValueError("Duplicate subcomponent charge")
    for ref in references:
        if ref["cost_binding"] == "linked_existing_role":
            valid = owners.get(ref["id"]) == ref["linked_role_id"]
        else:
            linked = links.get(ref["linked_decision_id"], {}).get("order_review", {})
            valid = linked.get("sku") == ref["expected_sku"] == ref["sku"]
        if not valid:
            raise ValueError(f"{ref['id']}: missing charge owner")
    return rows


def render(plan) -> str:
    rows = project(plan)
    policy = plan["order_review"]
    cap = _usd("cap", policy["delivered_cap_usd"])
    if cap != 300:
        raise ValueError("Reconcile the approved first-unit cap")
    if "destination_zip" in policy:
        raise ValueError("Keep the delivery ZIP local to checkout")
    paid = sum(line.paid for line in rows)
    priced = [line for line in rows if line.order]
    known = sum(line.cost for line in priced)
    delta = cap - known - paid
    balance = (
        f"That leaves **at most ${delta:.2f}**"
        if delta >= 0
        else f"That is **at least ${-delta:.2f} over the cap**"
    )
    missing = [line for line in rows if line.need and line.cost is None]
    out = [
        "# Pip · first-unit shopping review",
        "",
        f"**Purchasing HOLD** · One robot, one dock and one shared station. "
        f"Delivered cap **${cap}** (USD).",
        "",
        f"**${known + paid:.2f} accounted for** = ${known:.2f} in {len(priced)} listing lines "
        f"+ ${paid:.2f} paid for Sense. {balance} before {len(missing)} open "
        "rows, shipping, sales tax, duties, fees and any other prior receipts.",
        "",
        "Listings are dated price observations. Recheck stock, exact options, seller minima "
        "and checkout totals. Unpriced rows can overlap quoted components. Quote only the "
        "missing material or work. No order, fit or power approval follows from this sheet.",
        "",
        "[Source plan](full-feature-plan.json) · "
        f"[Stock and payment evidence]({policy['inventory_source']}) · "
        "[Assembly holds and cheaper alternatives](../HARDWARE.md#first-unit-shopping)",
        "",
        "Regenerate from `code/` with "
        "`uv run --no-sync python scripts/pip_cart.py > ../docs/hardware/pip-cart.md`.",
        "",
    ]
    out.extend(
        [
            "## Compare checkout totals",
            "",
            "The same lines grouped by store, before shipping and tax. Count each line once.",
            "",
            "| Store | Lines | USD |",
            "| --- | ---: | ---: |",
        ]
    )
    for store in sorted({line.seller for line in priced}):
        lines = [line for line in priced if line.seller == store]
        subtotal = sum(line.cost for line in lines)
        out.append(f"| {store} | {len(lines)} | ${subtotal:.2f} |")
    out.append("")
    for scope in ("Pip", "Dock", "Station"):
        lines = [line for line in priced if line.scope == scope]
        subtotal = sum(line.cost for line in lines)
        out.extend(
            [
                f"## {scope} · ${subtotal:.2f} listed",
                "",
                "| Part | Need | Listing, order size and observation date | USD |",
                "| --- | ---: | --- | ---: |",
            ]
        )
        for line in lines:
            out.append(f"| {line.name} | {line.need} | {line.evidence} | ${line.cost:.2f} |")
        out.append("")
    out.extend(
        [
            "## Missing prices and recounts",
            "",
            "| Scope | Item | Need | Action |",
            "| --- | --- | ---: | --- |",
        ]
    )
    for line in missing:
        out.append(f"| {line.scope} | {line.name} | {line.need} | {line.evidence} |")
    out.extend(
        [
            "",
            "## Already reported or paid",
            "",
            "| Item | Need | Action |",
            "| --- | ---: | --- |",
        ]
    )
    for line in rows:
        if line.cost == 0:
            out.append(f"| {line.name} | {line.need} | {line.evidence} |")
    out.extend(["", "## Excluded from this order", ""])
    out.extend(f"- {line.scope} · {line.name}" for line in rows if not line.need)
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    print(render(json.loads(PLAN.read_text(encoding="utf-8"))), end="")
