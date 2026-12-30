"""Project one Pip, its dock and one room station. Never authorize a purchase."""

import argparse
import json
import re
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from itertools import combinations
from pathlib import Path
from urllib.parse import urlsplit

PLAN = Path(__file__).resolve().parents[2] / "docs/hardware/full-feature-plan.json"


@dataclass(frozen=True, slots=True)
class Line:
    role: str
    name: str
    scope: str
    need: int
    order: int  # Physical pieces, including any surplus from a pack or seller minimum.
    cost: Decimal | None
    paid: Decimal = Decimal(0)
    evidence: str = ""
    seller: str = ""
    sku: str = ""
    product_url: str = ""
    units_per_order: int = 1
    shortfall: int = 0  # Pieces needed before applying a seller’s packs or minimum.


def _count(role, value, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{role}: invalid quantity {value!r}")
    return value


def _usd(role, value):
    if not isinstance(value, str) or not re.fullmatch(r"\d+\.\d{2,4}", value) or not Decimal(value):
        raise ValueError(f"{role}: invalid USD price {value!r}")
    return Decimal(value)


def _listing(line, offer, missing):
    role = line.role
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
        label = f"{lots} × {size}-pack @ ${price}"
    elif basis == "piece" and "package_price_usd" not in quote:
        minimum = _count(role, quote.get("minimum_order_units", 1))
        step = _count(role, quote.get("order_increment", 1))
        size = 1
        priced_from = _count(role, quote.get("minimum_priced_units", 1))
        lots = ((max(missing, minimum, priced_from) + step - 1) // step) * step
        price = _usd(role, quote["unit_price_usd"])
        label = f"{lots} × ${price}"
    else:
        raise ValueError(f"{role}: unsupported price basis")
    cost = (lots * price).quantize(Decimal("0.01"), ROUND_HALF_UP)
    link = f"[{offer['vendor']} {offer['sku']}]({offer['product_url']})"
    if "price_url" in quote:
        label = f"[{label}]({quote['price_url']})"
    seller = url.hostname.removeprefix("www.")
    return replace(
        line, order=lots * size, units_per_order=size, cost=cost, shortfall=missing,
        evidence=f"{link} · {label} · {observed}", seller=seller,
        sku=offer["sku"], product_url=offer["product_url"],
    )


def _line(item, scope, need, offer):
    role, name = item["id"], item["name"]
    stock = _count(role, item.get("reported_owned_total", 0), 0)
    ordered = _count(role, item.get("ordered_unreceived_total", 0), 0)
    paid = _usd(role, item["prior_paid_usd"]) if "prior_paid_usd" in item else Decimal(0)
    if ordered and not paid:
        raise ValueError(f"{role}: reconcile the prior payment for undelivered units")
    if role == "xiao_sense" and (paid != Decimal("13.67") or stock + ordered != 1):
        raise ValueError("xiao_sense: reconcile prior payment before changing this order")
    missing = _count(role, need) - stock - ordered
    if missing <= 0:
        source = "Paid, inspect delivery" if ordered else f"Reuse {need}, inspect"
        return Line(role, name, scope, need, 0, Decimal(0), paid, source)
    if "estimated_owned_total" in item:
        action = f"Recount, {stock} documented. " + offer.get("quote_gap", "")
        return Line(role, name, scope, need, 0, None, paid, action.strip())
    if "quote" not in offer:
        action = offer.get("quote_gap", "Quote needed")
        return Line(role, name, scope, need, 0, None, paid, action)
    return _listing(Line(role, name, scope, need, 0, None, paid), offer, missing)


def _check_wiring(plan, by_role, owners):
    """Check installed quantities before crediting stock, packs or bundled parts."""
    remaining = set(by_role)

    def require(quantity, *roles, scope="Pip", parent=None):
        for role in roles:
            if role not in by_role or by_role[role].need != quantity:
                raise ValueError(f"{role}: selected scope requires {quantity} per unit")
            if by_role[role].scope != scope or owners.get(role) != parent:
                raise ValueError(f"{role}: expected {scope} assembly, owner {parent or role}")
            remaining.remove(role)

    bus = plan["bus"]
    require(1, "xiao_sense", "wroom", "oled", "imu", "head_touch", "max30102", "amp", "speaker",
            "cap1188", "ads1115", "rgb", "logic_level", "apds9960", "reed", "pir", "bmp280",
            "sht41", "pn532", "mcp23017", "haptic_motor", "haptic_driver", "assembly")
    require(1, "touch_foil", "touch_insulation", parent="touch_electrodes")
    require(1, "fsr_divider_belly_ain0", "fsr_divider_jaw_ain1", parent="fsr")
    require(1, "rgb_adapter", "rgb_carrier", parent="logic_level")
    require(1, "timer_ic", "timer_r", "timer_c", "gate_pd", "gate_r", "flyback",
            parent="haptic_driver")
    require(2, "i2c_mux", "stepper", "uln2003", "mg90s", "fsr")
    require(3, "as5600", "encoder_magnets")
    require(8, "touch_electrodes")  # One lead per CAP1188 input, CS1 through CS8.
    lanes = bus["mux_ranges"]["channels"]
    if (len(lanes) != 8 or {lane["channel"] for lane in lanes} != set(range(8))
            or plan["range_breakout_power_contract"]["modules_per_robot"] != 8):
        raise ValueError("cliff_obstacle: require all eight range lanes")
    require(8, "cliff_obstacle")
    # The NC bumper loop and independent dock seat inputs use the same switch
    # SKU, but each requires its own pair. Both emitter branches need drivers.
    require(2, "bumper", "dock_ir_receivers")
    require(2, "dock_seat_switches", "dock_spring_contacts", "dock_contact_targets",
            scope="Dock", parent="dock_contacts")
    require(2, "dock_ir_emitter_channels", scope="Dock")
    require(2, "dock_ir_transistor_channels", scope="Dock", parent="dock_ir_emitter_channels")
    require(2, "emitter_carrier", scope="Dock", parent="dock_ir_transistor_channels")
    require(1, "dock_ir_beacon_controller", "dock_contacts", "dock_fixture", scope="Dock")
    require(1, "dock_5v_adapter", scope="Dock", parent="dock_fixture")
    require(1, "dock_c13_mains_cord", "dock_p1j_dc_harness", "dc_jack",
            scope="Dock", parent="dock_5v_adapter")
    require(1, "scd40", "bme688", "ld2410c", "room_controller", scope="Station")
    require(1, "room_ext_3v3_regulator", "room_power_branch_parts", "room_usb_c_data_cable",
            "room_ventilated_enclosure", scope="Station", parent="room_controller")
    require(1, "ina226", "max17048", "cap_power", "sensor_3v3", "switch_power")
    require(1, "pack_shunt", parent="ina226")
    require(1, "bq24075_charger_candidate", "protected_ntc_pack", "boost_5v_candidate",
            parent="cap_power")
    require(1, "servo_bulk", "head_block", "amp_10uf", "amp_vin_branch_leads_connector",
            "amp_vin_branch_protection", "amp_local_decoupling", parent="switch_power")
    paths = plan["actuator_reset_bias_profiles"]["stepper"]["paths"]
    # Separate GPIO35 pull-up and haptic trigger pulldown in addition to the actuators.
    if (len(paths) != 10 or len({path["net"] for path in paths}) != 10
            or any(_count("bias_10k", path["per_robot_qty"]) != 1 for path in paths)):
        raise ValueError("bias_10k: require eight distinct stepper and two servo inputs")
    require(12, "bias_10k", parent="switch_power")
    require(3, "bypass_100nf", parent="switch_power")  # amplifier, one-shot and RGB buffer
    require(0, "soil_probe", "nfc_game_props", "amg8833", scope="Deferred")
    require(0, "n20_motor_candidate", scope="Alternate", parent="stepper")
    require(0, "drv8833_driver_candidate", scope="Alternate", parent="uln2003")
    if remaining:
        raise ValueError(f"Unexpected cart roles: {sorted(remaining)}")


def project(plan) -> list[Line]:
    """Resolve links to their owners before extending any listing price."""
    rows = []
    parts = plan["parts"]
    modules = plan["room_pod"]["modules"]
    links = {d["id"]: d for d in plan["linked_subassemblies"]}
    policy = plan["order_review"]
    if (
        policy["scope"] != "one_robot_one_dock_one_shared_station"
        or policy["selected_motor_variant"] != "stepper"
        or _count("fuel_gauge_count", policy["fuel_gauge_count"]) != 1
    ):
        raise ValueError("Reconcile the selected one-unit scope")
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
                units = _count(key, extra["quantity_per_unit"])
                multiplier = 1 if scope == "Station" else plan["target_robots"]
                if extra["fleet_quantity"] != units * multiplier:
                    raise ValueError(f"{key}: inconsistent quantities")
                owners[key] = item["id"]
                rows.append(_line(extra, scope, units, extra))
            elif extra["cost_binding"] in ("linked_existing_role", "linked_existing_decision"):
                if item["id"] != "amp" or _count(key, extra["quantity_per_unit"]) != 1:
                    raise ValueError(f"{key}: expected one amplifier link")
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
        owners[key] = decision["parent_role"]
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
    by_role = {row.role: row for row in rows}
    _check_wiring(plan, by_role, owners)
    # A kit price includes the advertised magnet only for a newly ordered kit.
    # Reused boards provide no assurance that the magnet was retained.
    kits = next(p for p in parts if p["id"] == "encoder_magnets")["kit_bundled_candidates"]
    magnets = by_role["encoder_magnets"]
    encoders = by_role["as5600"]
    if (magnets.cost is None and encoders.order >= magnets.need
            and {k["position"] for k in kits} == {"nose", "left_wheel", "right_wheel"}
            and len(kits) == magnets.need
            and all(k["source_role"] == encoders.role
                    and k["source_sku"] == encoders.sku for k in kits)):
        rows[rows.index(magnets)] = replace(
            magnets, cost=Decimal(0),
            evidence=f"Included in {encoders.sku} pricing. Check diametric field, gap and fit.",
        )
    amp_links = {
        "amp_vin_shared_5v_rail", "amp_vin_branch_leads_connector",
        "amp_vin_branch_protection", "amp_local_decoupling",
    }
    if len(references) != len(amp_links) or {ref["id"] for ref in references} != amp_links:
        raise ValueError("amp: require one link to each shared supply and branch component")
    for ref in references:
        if ref["cost_binding"] == "linked_existing_role":
            valid = owners.get(ref["id"]) == ref["linked_role_id"]
        else:
            linked = links.get(ref["linked_decision_id"], {}).get("order_review", {})
            valid = linked.get("sku") == ref["expected_sku"] == ref["sku"]
        if not valid:
            raise ValueError(f"{ref['id']}: missing charge owner")
    return rows


def _substitute(rows, offers, roles):
    available = {line.role for line in rows if line.order and line.role in offers}
    if set(roles) - available:
        raise ValueError("Unknown or unnecessary substitution")
    return [
        _listing(line, offers[line.role], line.shortfall) if line.role in roles else line
        for line in rows
    ]


def _comparison(rows, offers, paid):
    out = [
        "## Lower-cost listings pending review", "",
        "These are price comparisons. Check the exact variant before switching. "
        "Compare shipping and tax for the whole order, including a separate range sample "
        "shipment if needed.", "",
        "| Replacement role | Listing | USD | Check before substitution |",
        "| --- | --- | ---: | --- |",
    ]
    roles = []
    for line in rows:
        if line.order and line.role in offers:
            roles.append(line.role)
            offer = offers[line.role]
            alternate = _listing(line, offer, line.shortfall)
            out.append(f"| `{line.role}` | {alternate.evidence} | "
                       f"${alternate.cost:.2f} | {offer['checks']} |")
    out.extend([
        "", "| Substitutions | Sellers | Items and prior spend | Change before delivery |",
        "| --- | ---: | ---: | ---: |",
    ])
    subtotal = paid + sum(line.cost for line in rows if line.order)
    for n in range(len(roles) + 1):
        for selected in combinations(roles, n):
            basket = _substitute(rows, offers, selected)
            sellers = {line.seller for line in basket if line.order}
            total = paid + sum(line.cost for line in basket if line.order)
            diff = subtotal - total
            change = f"${diff:.2f} saved" if diff >= 0 else f"${-diff:.2f} more"
            label = " + ".join(selected) or "Original"
            out.append(f"| {label} | {len(sellers)} | ${total:.2f} | {change if n else '—'} |")
    out.extend(["", "Any saving disappears if extra delivered charges reach that amount.", ""])
    return out


def _design_estimate(rows, plan, subtotal, target):
    """Price an incomplete alternative separately. A replacement absorbs its original line."""
    policy = plan["order_review"]
    materials = policy["design_materials"]
    originals = {line.role: line for line in rows}
    total = subtotal
    dock = next(item for item in plan["linked_subassemblies"]
                if item["id"] == "dock_ir_transistor_channels")
    original = originals[dock["id"]]
    shared = _line(dock, "Dock", original.need + 3, dock["order_review"])
    if shared.cost is None or (shared.order and shared.sku != "AO3400A"):
        return ["Reprice the shared AO3400A lot after the listing change.", ""]
    extra = shared.cost - original.cost
    total += extra
    out = [
        "## What a split power supply and the remaining electronics could cost", "",
        "Design comparison only. These **do not enter checkout**. The cylinder requires "
        "a different enclosure. [Power calculations and limits](wiring.md#split-supply-study) "
        "explain why neither power layout is ready. The shared lots replace entire listed "
        "lines where indicated. Allow five AO3400A devices for two IR switches, "
        "one haptic switch, one candidate RGB enable and a spare.", "",
        "| Part | Order × USD | Added USD | Allocation |",
        "| --- | ---: | ---: | --- |",
    ]
    out.append(f"| AO3400A | {shared.evidence} | ${extra:.2f} | "
               "Shared lot after crediting the dock order |")
    for sku, part in materials.items():
        count = _count(sku, part["orders"])
        price = _usd(sku, part["usd"])
        delta = (price * count).quantize(Decimal("0.01"), ROUND_HALF_UP)
        allocation = part["use"]
        if role := part.get("replaces"):
            original = originals.pop(role, None)
            if original is None:
                raise ValueError(f"{sku}: unknown or repeated role {role}")
            if original.shortfall != original.need:
                return [out[0], "", f"Reprice the shared {sku} lot after the stock change."]
            if original.sku != sku or count < original.need + _count(sku, part["additional_units"]):
                raise ValueError(f"{sku}: review the replaced {role} order")
            url = part.get("url", original.product_url)
            delta -= original.cost
            allocation += f" (replaces ${original.cost:.2f})"
        else:
            url = part["url"]
        total += delta
        out.append(
            f"| [{sku}]({url}) | {count} × ${price} | ${delta:.2f} | {allocation} |"
        )
    out.extend([
        "",
        f"**${total:.2f} before delivery** including ${total - subtotal:.2f} of changes "
        f"and the recorded prior payment. This design is ${abs(total - target):.2f} "
        f"{'over' if total > target else 'under'} the target at this stage.",
        "",
        "This comparison assumes the servo and paw inventory suffices. Still missing are "
        "carrier fabrication, pack assembly and holder, protection and cutoff circuits, "
        "fasteners, prints, the dock interlock, remaining harness work and delivered charges. "
        "The total is a partial estimate.", "",
    ])
    return out



def _items(rows, store):
    return {
        line.role: {
            "sku": line.sku,
            "order_quantity": line.order // line.units_per_order,
            "units_per_order": line.units_per_order,
            "line_total_usd": str(line.cost),
        }
        for line in rows if line.seller == store
    }


def checkout_template(plan, *, substitutes=()):
    """Emit no address or receipt data. Blank costs must be explicitly reconciled."""
    rows = _substitute(project(plan), plan["order_review"]["comparison_offers"], substitutes)
    return {
        "prior_reconciled": False,
        "other_prior_usd": None,
        "stores": {
            store: {
                "quoted_on": None, "valid_until": None, "in_stock": False,
                "shipping_usd": None, "tax_usd": None, "duty_usd": None, "fees_usd": None,
                "items": _items(rows, store),
            }
            for store in sorted({line.seller for line in rows if line.order})
        },
    }


def _delivered_total(rows, checkout, today):
    """Bind local delivery fees to the exact current seller baskets and quote dates."""
    if any(line.need and line.cost is None for line in rows):
        raise ValueError("Resolve all open rows before applying a delivered quote")
    if checkout.get("prior_reconciled") is not True:
        raise ValueError("Reconcile all prior payments")
    stores = checkout.get("stores")
    if not isinstance(stores, dict) or set(stores) != {line.seller for line in rows if line.order}:
        raise ValueError("Missing or extra seller in delivered quote")

    def charge(value):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]+\.[0-9]{2}", value):
            raise ValueError("Missing or invalid USD charge")
        return Decimal(value)

    total = sum(line.paid for line in rows) + charge(checkout.get("other_prior_usd"))
    for seller, quote in stores.items():
        quoted = date.fromisoformat(quote.get("quoted_on") or "")
        expires = date.fromisoformat(quote.get("valid_until") or "")
        if not quoted <= today <= expires:
            raise ValueError(f"{seller}: stale or future quote")
        expected = _items(rows, seller)
        items = quote.get("items")
        if (items != expected or quote.get("in_stock") is not True
                or any(type(item[key]) is not int for item in items.values()
                       for key in ("order_quantity", "units_per_order"))):
            raise ValueError(f"{seller}: check stock, part, quantity and line price")
        total += sum(line.cost for line in rows if line.seller == seller)
        for name in ("shipping_usd", "tax_usd", "duty_usd", "fees_usd"):
            total += charge(quote.get(name))
    return total


def render(plan, *, checkout=None, substitutes=()) -> str:
    policy = plan["order_review"]
    rows = _substitute(project(plan), policy["comparison_offers"], substitutes)
    target = _usd("target", policy["delivered_target_usd"])
    if "destination_zip" in policy:
        raise ValueError("Keep the delivery ZIP local to checkout")
    paid = sum(line.paid for line in rows)
    priced = [line for line in rows if line.order]
    known = sum(line.cost for line in priced)
    delta = target - known - paid
    balance = (
        f"This is **${delta:.2f} below target**"
        if delta >= 0
        else f"This basket is **${-delta:.2f} over target**"
    )
    missing = [line for line in rows if line.need and line.cost is None]
    status = "Purchasing HOLD"
    if checkout is not None:
        total = _delivered_total(rows, checkout, date.today())
        decision = "within target" if total <= target else f"${total - target:.2f} over target"
        status = f"Delivered quote ${total:.2f} · {decision} · engineering review required"
    out = [
        "# Pip · first-unit shopping review",
        "",
        f"**{status}** · One robot, one dock and one shared station. "
        f"Flexible delivered target **${target:.2f}** (USD).",
        "",
        f"**${known + paid:.2f} accounted for** = ${known:.2f} in {len(priced)} listing lines "
        f"+ ${paid:.2f} prior spend including Sense. "
        + (f"{balance} before {len(missing)} open rows, shipping, sales tax, duties, fees "
           "and any other prior receipts." if checkout is None else
           "The delivered quote above includes additional prior spend and seller charges."),
        "",
        "Listings are dated price observations. Recheck stock, exact options, seller minima "
        "and checkout totals. Unpriced rows can overlap quoted components. Quote only the "
        "missing material or work. No order, fit or power approval follows from this sheet.",
        "",
        "[Feature and code map](wiring.md#how-the-cart-reaches-pip) · "
        "[Source plan](full-feature-plan.json) · "
        f"[Stock and payment evidence]({policy['inventory_source']}) · "
        "[Assembly holds and cheaper alternatives](../HARDWARE.md#first-unit-shopping)",
        "",
        "From `code/`, run `uv run --no-sync python scripts/pip_cart.py` to regenerate. "
        "Use `--checkout-template` to regenerate the private JSON worksheet. "
        "For an alternative basket, use the same `--substitute ROLE` arguments when generating "
        "and checking the worksheet. Repeat the argument for each substitution. "
        "For pack listings, `order_quantity` counts packs. Multiply by `units_per_order` "
        "to check the number of pieces. Once the open rows are resolved, match each seller’s "
        "SKU, pack size, order quantity and line total to the plan, "
        "then enter ISO dates and all charges as USD strings (including `0.00`). "
        "Exclude already listed receipts from `other_prior_usd`. "
        "Use `--checkout /private/path.json` locally. Keep addresses and receipts out of Git.",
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
    if substitutes:
        out.extend(["**Comparison only.** Check replacement compatibility before ordering.", ""])
        for role in sorted(set(substitutes)):
            out.append(f"- `{role}` · {policy['comparison_offers'][role]['checks']}")
        out.append("")
    elif checkout is None:
        out.extend(_comparison(rows, policy["comparison_offers"], paid))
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
            "## Reported, paid or bundled",
            "",
            "| Item | Need | Action |",
            "| --- | ---: | --- |",
        ]
    )
    for line in rows:
        if line.cost == 0:
            out.append(f"| {line.name} | {line.need} | {line.evidence} |")
    if checkout is None and missing:
        out.append("")
        out.extend(_design_estimate(rows, plan, known + paid, target))
    out.extend(["", "## Excluded from this order", ""])
    out.extend(f"- {line.scope} · {line.name}" for line in rows if not line.need)
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    args = parser.add_mutually_exclusive_group()
    args.add_argument("--checkout-template", action="store_true", help="Print blank delivery JSON")
    args.add_argument("--checkout", type=Path, help="Check a private delivery JSON file")
    parser.add_argument("--substitute", action="append", default=[], metavar="ROLE",
                        help="Compare an alternative listing, repeat for more roles")
    options = parser.parse_args()
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    try:
        if options.checkout_template:
            template = checkout_template(plan, substitutes=options.substitute)
            print(json.dumps(template, indent=2))
        else:
            quote = json.loads(options.checkout.read_text()) if options.checkout else None
            print(render(plan, checkout=quote, substitutes=options.substitute), end="")
    except (OSError, ValueError) as error:
        parser.error(str(error))
