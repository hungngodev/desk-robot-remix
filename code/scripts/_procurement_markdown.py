"""Markdown and CSV renderers for procurement_release views."""
from __future__ import annotations

import csv
import io
from collections.abc import Callable

from _procurement_gates import _purchase_rows, selected_linked_cost_roles
from _procurement_pricing import _pilot_budget_summary
from landed_cost import PROTOTYPE_CAP_CENTS


def render_first_robot_order_review(review: dict) -> str:
    """Render every canonical role, preserving unknown prices and fit gates."""
    def cell(value: object) -> str:
        return str(value).replace("|", "\\|").replace("\n", " ")

    lines = [
        "# First robot, dock and shared station: ordering review", "",
        "Generated from `full-feature-plan.json` with "
        "`python code/scripts/procurement_release.py --format order-review-markdown`.", "",
        f"Source review date: {review['reviewed_on']}. Selected drivetrain: guarded stepper. "
        "One fuel gauge. Optional thermal, soil probe (D351) and NFC extras stay deferred.", "",
        "This is the complete role inventory for choosing orders before delivery. "
        "Listing prices and reported stock do not prove received stock, delivered cost, "
        "physical qualification, or purchase approval.", "",
        f"**Priced subset only: ${review['listed_priced_partial_subtotal_usd']}.** "
        f"Known prior paid floor: ${review['known_prior_paid_usd']}; prior spend remains "
        "unreconciled. Shipping, tax and the unpriced roles are excluded. "
        + (f"The approved cap is ${review['prototype_cap_usd']}. "
           if review["budget_change_approved"]
           else f"The unchanged cap is ${review['prototype_cap_usd']}. ")
        + "The exact full-cart total and overage are still unknown.", "",
        "## Listed order quantities", "",
        "Demand is separate from whole packages and their projected contents. "
        "Projected surplus is not received or inspected stock. "
        "Listed subtotals exclude shipping and tax.", "",
        "| Role | New demand | Units per pack | Packs | Transacted units | Surplus "
        "| Listed pack USD | Listed line USD |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        *["| " + " | ".join(str(value) for value in (
            line["cost_role_key"], line["requested_quantity"],
            line["units_per_package"], line["quantity_packages"],
            line["delivered_quantity"], line["surplus_quantity"],
            "$" + line["package_price_usd"], f"${line['line_price_cents'] / 100:.2f}",
        )) + " |" for line in review["priced_purchase_lines"]], "",
        "## Required checkout work", "",
        *["- " + text for text in review["checkout_blockers"]], "",
        "## All 49 parent roles", "",
        "| Role | First unit qty | New qty if reported stock works | Selection | State |",
        "| --- | ---: | ---: | --- | --- |",
    ]
    for row in review["roles"]:
        lines.append("| " + " | ".join(cell(value) for value in (
            row["role_key"], row["required_first_unit_quantity"],
            row["new_purchase_quantity_if_reported_stock_works"],
            row.get("selection_summary", row["name"]), row["order_review_status"],
        )) + " |")
    lines += ["", "## Fourteen linked component decisions", ""]
    for row in review["linked_decisions"]:
        lines += [f"- **{row['id']}**: {row.get('selection_summary', row['name'])}. "
                  f"Additional quantity {row['additional_purchase_quantity']}; "
                  f"{row['order_review_status']}. Parent: `{row['parent_cost_role_key']}`."]
    lines += ["", "## Source, compatibility and remaining checks by role", ""]
    for row in [*review["roles"], *review["linked_decisions"]]:
        lines += [f"### {row.get('role_key', row['id'])}", "",
                  row.get("selection_summary", row["name"]), "",
                  f"State: **{row['order_review_status']}**. "
                  f"Vendor/SKU: {row.get('vendor') or 'unselected'} / "
                  f"{row.get('sku') or 'unselected'}.", ""]
        if row.get("product_url"):
            lines += [f"[Selected product]({row['product_url']})", ""]
        if row.get("listed_unit_price_usd") is not None:
            quote = row["quote"]
            lines += [f"Listed unit price ${row['listed_unit_price_usd']} observed "
                      f"{quote['observed_on']}: {quote['availability']}. "
                      "Reconfirm the actual variant, quantity and checkout total.", ""]
        if row.get("published_compatibility"):
            lines += [row["published_compatibility"], ""]
        for field, label in (("implementation_source", "Source owner"),
                             ("implementation_test", "Verification source")):
            path = row[field]
            lines += [f"- {label}: [{path}](../../{path})"]
        lines += [f"- Source classification: `{row['implementation_state']}`. "
                  "These are source references; this generator does not run tests "
                  "or qualify the received part."]
        lines += [f"- [Compatibility source {index}]({url})"
                  for index, url in enumerate(row.get("spec_sources", []), 1)]
        lines += ["- Sourcing: " + text for text in row["sourcing_blockers"]]
        if row.get("required_subcomponents"):
            state_label = "complete" if row["subcomponents_complete"] else "INCOMPLETE (HOLD)"
            lines += [f"- Required subcomponents ({state_label}):"]
            for sub in row["required_subcomponents"]:
                price_note = (
                    f"${sub['unit_price_usd']}" if sub.get("unit_price_usd") is not None
                    else "price unknown"
                )
                extra = ""
                if sub.get("adc_channel"):
                    extra = (
                        f", {sub['rail_v']} V {sub['adc_channel']} "
                        f"{sub['polarity']}, resistor {sub['measuring_resistor_status']}"
                    )
                lines += [
                    f"  - `{sub['id']}`: {sub['name']} "
                    f"(first-unit {sub['quantity_per_unit']}, fleet {sub['fleet_quantity']}, "
                    f"binding `{sub['cost_binding']}`, {price_note}, "
                    f"{sub['qualification_status']}{extra})"
                ]
        if row.get("encoder_magnet_allocation"):
            alloc = row["encoder_magnet_allocation"]
            lines += [
                "- Kit-bundled magnet candidates (not verified stock): "
                f"unknown={alloc['unknown_count']}, "
                f"kit_covered={alloc['kit_covered_count']}, "
                f"rejected={alloc['rejected_count']}, "
                f"separate_sku_required={alloc['separate_sku_required_quantity']}."
            ]
        if row.get("actuator_reset_bias"):
            bias = row["actuator_reset_bias"]
            lines += [
                f"- Active actuator reset-bias profile (`{bias['active_actuator_profile']}`, "
                f"GPIO23=`{bias['gpio23_role']}`, "
                f"first-unit={bias['first_unit_bias_count']}, "
                f"fleet={bias['fleet_bias_count']}, "
                f"carriers_verified={bias['all_carriers_verified']}): "
                f"{bias['bumper_net_note']}"
            ]
        lines += ["- After delivery: " + text for text in row["post_delivery_checks"]]
        lines.append("")
    lines += ["## Assembly qualification after delivery", "",
              *["- " + text for text in review["post_delivery_checks"]], ""]
    return "\n".join(lines)


def _render_mux_pilot_summary(entries: list[dict], comparisons: list[dict]) -> list[str]:
    """Render selected mux and historical comparison lines from one structured record."""
    lines: list[str] = []
    mux = next((row for row in entries if row.get("id") == "i2c_mux"), None)
    if mux is not None:
        scope = mux.get("pilot_scope_requirements")
        sku = mux.get("sku") or mux.get("source_sku")
        if scope and sku:
            accessories = ", ".join(scope["required_accessories"])
            lines.append(
                f"Selected mux {sku}: qty {scope['single_lane_evaluation_quantity']} for "
                f"single-lane evaluation, qty {scope['paired_mux_evaluation_quantity']} "
                f"only for paired 0x70/0x71 mux evaluation ({scope['paired_address_setup']}); "
                f"include {accessories} and confirm delivered PCB revision, pull-ups, "
                "live stock and landed price."
            )
        else:
            lines.append(
                "Selected mux bench-scope metadata held: exact canonical vendor/SKU/URL "
                "identity not verified."
            )
    for comparison in comparisons:
        lines.append(
            "Historical/experimental comparison excluded from selected pilot lines and "
            f"totals: {comparison['vendor']} {comparison['sku']} "
            f"({comparison['supplier_quote_only_reason']})."
        )
    return lines


def render_pilot_supplier_cart(
    report: dict, *, pilot_supplier_cart_fn: Callable[[dict], dict],
) -> str:
    """A single copyable purchase worksheet for bench samples."""
    cart = pilot_supplier_cart_fn(report)
    delivered = cart["delivered_component_quantity"]
    delivered_label = str(delivered) if delivered is not None else "unknown"
    lines = [
        "# Source-locked first robot evaluation cart",
        "",
        "Not a ready-to-assemble robot or a fleet order. Historical prices are "
        "not live checkout quotes and exclude tax, shipping, conversion and "
        "stock checks. Delivered and surplus counts project quoted pack contents, "
        "not received or inspected stock. Source and test paths are real files, NOT executed tests "
        "or proof that optional firmware is enabled. No lithium charging or "
        "motor motion is authorized.",
        "",
        (
            "| Candidate checkout seller | Brand or manufacturer | SKU | Part "
            "| Requested | Units per pack | Packs | Delivered | Surplus "
            "| Historical USD per pack | Quoted line USD "
            "| Link | Engineering source | Supplier status |"
        ),
        "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: "
        "| ---: | ---: | --- | --- | --- |",
    ]
    for x in cart["items"]:
        quote = ("$" + format(x["package_price_usd"], ".2f")
                 if x["package_price_usd"] is not None
                 else "not verified")
        line_quote = ("$" + format(x["historical_line_quote_usd"], ".2f")
                      if x["historical_line_quote_usd"] is not None
                      else "not verified")
        pack_quantities = " | ".join(
            str(x[key]) if x[key] is not None else "unknown"
            for key in ("units_per_package", "quantity_packages",
                        "delivered_quantity", "surplus_quantity")
        )
        lines.append(
            f"| {x['checkout_seller_candidate']} | "
            f"{x['manufacturer_or_brand'] or 'unverified'} | {x['sku']} | "
            f"{str(x['name']).replace('|', '/')} | "
            f"{x['quantity']} | {pack_quantities} | {quote} | {line_quote} | "
            f"{x['product_url']} | "
            f"{x['implementation_source']} ({x['implementation_state']}) | "
            f"{x['supplier_quote_only_reason'] or 'Unqualified bench candidate'} |"
        )
    lines += [
        "",
        f"{cart['exact_sku_count']} SKUs; {cart['component_quantity']} requested parts; "
        f"{delivered_label} parts in quoted packs.",
        f"{len(cart['checkout_storefront_groups'])} listing storefronts; "
        "shared DigiKey listings do NOT verify a single shipment, "
        "shipping charge, live stock or combined checkout.",
        "Priced-only historical subtotal USD "
        + format(cart["historical_priced_partial_subtotal_usd"], ".2f"),
        _pilot_budget_summary(cart["historical_first_unit_budget"]),
        f"{len(cart['unpriced_skus'])} SKUs have unknown comparable USD price. "
        "There is no verified landed total.",
        "Supplier quote HOLD on: "
        + ", ".join(cart["supplier_quote_hold_skus"])
        + ". These are historical comparison lines, not immediately orderable "
          "bench samples; confirm real SKU identity and current checkout stock.",
        *_render_mux_pilot_summary(
            cart["items"], cart.get("historical_candidate_comparisons", []),
        ),
        "Bare TSAL6200 IR emitters are NOT complete driven dock channels. "
        "They need separate rated transistors and current limiting.",
        "Unlisted parts remain required in the canonical full-feature plan. "
        "Do not omit safety, power or fit requirements.",
        "",
    ]
    return "\n".join(lines)


def render_first_robot_pilot_samples(
    report: dict, *, first_robot_pilot_samples_fn: Callable[[dict], dict],
) -> str:
    """Two visible lists, with source-locked bench samples and all holds."""
    p = first_robot_pilot_samples_fn(report)
    lines = [
        "# First robot: bench component purchase versus final release",
        "",
        "These exact samples are for low-energy bench experiments, not a "
        "physically qualified robot, motor drive, Li-ion battery or live dock. "
        "Every quote is historical and excludes shipping and tax. "
        "Bare dock IR emitters are NOT complete transistor drivers or "
        "current-limited channels.",
        "",
        "## 1. Reported owned or incoming, not yet inspected",
        "",
        "| Component | Possible first-unit stock |",
        "| --- | ---: |",
    ]
    for x in p["roles"]:
        if x["possible_stock_not_verified"]:
            lines.append(
                f"| {x['name']} | {x['possible_stock_not_verified']} |"
            )
    lines.extend([
        "",
        "## 2. Remaining: experimental samples versus unresolved physical choices",
        "",
        (
            "| Component | Needed | Pilot sample quantity | Decision "
            "| Verified historical source candidate |"
        ),
        "| --- | ---: | ---: | --- | --- |",
    ])
    for x in p["roles"]:
        deferred = x["pilot_action"] == "OPTIONAL_NOT_SELECTED_DO_NOT_BUY"
        hold_motor = x["pilot_action"] == "HOLD_MOTOR_CHOICE"
        if not x["conditional_remaining"] and not deferred and not hold_motor:
            continue
        if deferred:
            source = "Deferred optional station role; no purchase required"
        elif hold_motor:
            owned = x.get("fleet_reported_owned_not_verified", 0)
            source = (
                f"Unresolved drivetrain selection; {owned} reported owned in "
                "fleet ledger (not allocated or inspected)"
            )
        else:
            source = "Exact PCB, harness or mechanical selection still required"
        if x["pilot_sample_quantity"]:
            quote = (f"USD {x['package_price_usd']:.2f} per pack, old quote"
                     if x["package_price_usd"] is not None
                     else "pack price not verified")
            if x["quantity_packages"] is not None:
                quote += (
                    f"; {x['quantity_packages']} packs of {x['units_per_package']}, "
                    f"{x['delivered_quantity']} delivered, {x['surplus_quantity']} surplus"
                )
            else:
                quote += "; pack quantity unknown"
            if x["historical_line_quote_usd"] is not None:
                quote += f"; quoted line USD {x['historical_line_quote_usd']:.2f}"
            source = (f"{x['source_vendor']} {x['source_sku']}: "
                      f"{x['source_url']} ({quote})")
            if x["supplier_quote_only_reason"]:
                source += " (" + x["supplier_quote_only_reason"] + ")"
        lines.append(
            f"| {x['name']} | {x['conditional_remaining']} | "
            f"{x['pilot_sample_quantity']} | {x['pilot_action']} | {source} |"
        )
    lines.extend([
        "",
        "Pilot historical sample subtotal USD "
        + str(p["pilot_historical_quoted_subtotal_usd"])
        + " before tax and shipping.",
        _pilot_budget_summary(p["historical_first_unit_budget"]),
        *_render_mux_pilot_summary(
            p["roles"], p.get("historical_candidate_comparisons", []),
        ),
        "Do not add the 14 linked subassemblies as duplicate line items. "
        "Full one-robot or five-robot purchasing still requires receipt "
        "evidence and exact assembled electrical and mechanical decisions.",
        "",
    ])
    return "\n".join(lines)


def _checkout_money(value: object) -> str:
    if type(value) is not int:
        return "unknown"
    sign = "-" if value < 0 else ""
    absolute = abs(value)
    return f"{sign}$" + str(absolute // 100) + f".{absolute % 100:02d}"


def _reviewed_pack_surplus_summary(cost: dict) -> list[str]:
    """Keep charged minimum-pack leftovers distinct from allocated stock."""
    return [
        f"Reviewed minimum-pack surplus (not allocated stock): {role} = {units} unit(s)."
        for role, units in sorted(cost.get("reviewed_pack_surplus_units", {}).items())
    ]


def _verified_checkout_summary(report: dict) -> list[str]:
    checkout = report.get("verified_checkout_cost")
    if not isinstance(checkout, dict):
        return []
    lines = [
        "**VERIFIED CHECKOUT EVIDENCE FOR THIS RELEASE:**",
        "Payable now: " + _checkout_money(checkout.get("payable_now_cents")),
        "Previously paid: " + _checkout_money(
            checkout.get("prior_paid_orders_cents")
        ),
        "Cumulative recorded spend: " + _checkout_money(
            checkout.get("prototype_cumulative_cents")
        ),
    ]
    if checkout.get("scope") == "first_robot":
        cap_label = (f"${PROTOTYPE_CAP_CENTS // 100}"
                     if PROTOTYPE_CAP_CENTS % 100 == 0
                     else f"${PROTOTYPE_CAP_CENTS / 100:.2f}")
        lines.append(
            f"Remaining under prototype {cap_label} cap: "
            + _checkout_money(checkout.get("remaining_under_cap_cents"))
        )
    lines.extend(_reviewed_pack_surplus_summary(checkout))
    for charge in checkout.get("seller_charges", []):
        if not isinstance(charge, dict):
            continue
        seller = str(charge.get("seller", "")).replace("\n", " ").strip()
        if not seller:
            continue
        lines.append(
            "Supplier charges "
            + seller
            + ": shipping "
            + str(charge.get("shipping_usd", "unknown"))
            + " USD, tax "
            + str(charge.get("tax_usd", "unknown"))
            + " USD, duties "
            + str(charge.get("duties_usd", "unknown"))
            + " USD, discount "
            + str(charge.get("discount_usd", "unknown"))
            + " USD."
        )
    lines.append("")
    return lines


def _power_reference_summary(row: dict) -> str:
    ref = row.get("power_reference")
    if not isinstance(ref, dict):
        return ""
    items = []
    rail = ref.get("rail_candidate_v")
    if isinstance(rail, (int, float)):
        items.append(f"{rail:g} V candidate rail")
    if isinstance(ref.get("regulator_3v3_peak_ma"), (int, float)):
        items.append(f"3.3 V regulator {ref['regulator_3v3_peak_ma']:g} mA peak")
    for key, label in (
        ("peak_ma_at_3v3_max", "peak max"),
        ("periodic_average_ma_at_3v3_max", "periodic average max"),
        ("custom_mode_current_ma_max", "custom mode max"),
        ("reference_current_ma_typ", "reference typical"),
        ("reference_average_current_ma", "reference average"),
    ):
        value = ref.get(key)
        if isinstance(value, (int, float)):
            items.append(f"{value:g} mA {label}")
    capacity = ref.get("supply_capacity_ma_must_exceed")
    if isinstance(capacity, (int, float)):
        items.append(f"supply capacity > {capacity:g} mA")
    if any(key.endswith("_qualified") and value is False
           for key, value in ref.items()):
        items.append("exact fitted current unqualified")
    return "; ".join(items)


def _verified_checkout_quote(row: dict) -> str:
    quotes = row.get("verified_checkout_quotes", [])
    if not isinstance(quotes, list):
        return ""
    rendered = []
    for quote in quotes:
        if not isinstance(quote, dict):
            continue
        rendered.append(
            f"{quote['role_key']} {quote['seller']} {quote['sku']} "
            f"rev {quote['pcb_revision']}; "
            f"{quote['quantity_packages']} package(s) x "
            f"{quote['units_per_package']} unit(s) at "
            f"USD {quote['package_price_usd']}/package; quoted "
            f"{quote['quoted_at']}; stock {quote['stock_evidence_url']}"
        )
    return "; ".join(rendered)


def render_first_robot_markdown(
    report: dict, *, first_robot_projection_fn: Callable[[dict], dict],
) -> str:
    """Exactly two source-derived lists for the first complete robot."""
    projection = first_robot_projection_fn(report)

    def cell(value: object) -> str:
        return str(value).replace("|", r"\|").replace("\n", " ").strip()

    lines = [
        "# First complete desk robot, one dock and one room station",
        "",
        ("**PROTOTYPE BUYING STATUS: APPROVED WITH VERIFIED RECEIPTS.**"
         if projection["purchase_approved"] else
         "**PROTOTYPE BUYING STATUS: HOLD.**")
        + " This is the exact quantity projection from the canonical "
        "five-pet source. Only actual physical system receipts can approve "
        "one complete unit. No new Adafruit hardware.",
        "",
    ]
    lines.extend(_verified_checkout_summary(report))
    if not isinstance(report.get("verified_checkout_cost"), dict):
        lines.extend([
            "Documented prior payments, minimum: "
            + _checkout_money(projection["documented_prior_paid_cents"])
            + " (one confirmed XIAO ESP32S3 Sense purchase).",
            "Complete prior spending register: "
            + ("reconciled" if projection["all_prior_spending_reconciled"]
               else "NOT RECONCILED")
            + ". Payable now, cumulative delivered total, exact remaining "
            "budget and real shortfall: UNKNOWN until all seller checkout "
            "charges and physical receipts qualify.",
            "",
        ])
    lines += [
        "## 1. Reported owned or ordered, plus inspected usable stock",
        "",
        (
            "| Role | Inspected usable for first unit | All reported on hand "
            "| All estimated on hand | All ordered, inspection pending "
            "| Conditionally allocated to first unit |"
        ),
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in projection["roles"]:
        if any(row[k] for k in (
                "fleet_reported_owned_not_verified",
                "fleet_estimated_owned_not_verified",
                "fleet_ordered_unreceived_not_verified",
                "verified_inspected_first_unit")):
            first_allocated = sum(row[k] for k in (
                "reported_owned_not_verified", "estimated_owned_not_verified",
                "ordered_unreceived_not_verified"))
            lines.append(
                f"| {cell(row['name'])} | "
                f"{row['verified_inspected_first_unit']} | "
                f"{row['fleet_reported_owned_not_verified']} | "
                f"{row['fleet_estimated_owned_not_verified']} | "
                f"{row['fleet_ordered_unreceived_not_verified']} | "
                f"{first_allocated} |"
            )
    for item in projection["linked_decisions"]:
        if ((item["selected_drivetrain_substitute"] or item["separately_costed_dock_component"])
                and item["verified_inspected_first_unit"]):
            lines.append(
                f"| {cell(item['name'])} | {item['verified_inspected_first_unit']} | "
                "0 | 0 | 0 | 0 |"
            )
    for item in projection["verified_linked_power_stock"]:
        lines.append(
            f"| {cell(item['name'])} | {item['usable_allocated']} | "
            "0 | 0 | 0 | 0 |"
        )
    lines += [
        "",
        "## 2. First-unit remaining slots and conditional alternatives",
        "",
        (
            "| Scope | Role | One-unit target | Preinspection gap if unverified stock works "
            "| Audited net units to order | Decision | Reviewed carrier / reference "
            "| Role note or selection gap | Source entry point, not proof of physical operation "
            "| Power reference | Verified checkout quote |"
        ),
        "| --- | --- | ---: | ---: | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in projection["roles"]:
        selected = row.get("selected_carrier") or {}
        reviewed = ""
        if selected:
            reviewed = (
                f"{selected['vendor']} {selected['sku']}, "
                f"rev {selected['pcb_revision']}"
            )
            if selected.get("product_url"):
                reviewed += f": {selected['product_url']}"
        if not reviewed:
            ref = row.get("reference_only") or {}
            if ref:
                reviewed = (
                    "UNVERIFIED reference only: "
                    + str(ref.get("vendor", "unknown vendor")) + " "
                    + str(ref.get("sku", "unknown SKU")) + "; "
                    + str(ref.get("url", "source not recorded"))
                )
            else:
                reviewed = "UNRESOLVED: exact seller SKU or owned revision not reviewed"
        role_note = row.get("notes") or (
            "Exact physical selection, compatibility and fit evidence pending"
        )
        quote = _verified_checkout_quote(row) or (
            "UNQUOTED: actual delivered seller total unknown"
        )
        source_owner = row.get("implementation_source") or "SOURCE OWNER NOT RECORDED"
        if row.get("implementation_state"):
            source_owner += " (source state: " + row["implementation_state"] + ")"
        component_units = row.get("verified_power_component_order_units")
        net_units = row.get("verified_checkout_order_units")
        if component_units is not None:
            audited_order = "Separate power components: " + ", ".join(
                f"{name}={quantity}" for name, quantity in component_units.items()
            )
        elif type(net_units) is int:
            audited_order = str(net_units)
        else:
            audited_order = "NOT AUDITED"
        lines.append(
            f"| {cell(row['scope'])} | {cell(row['name'])} | "
            f"{row['prototype_target']} | {row['conditional_remaining']} | "
            f"{cell(audited_order)} | {row['decision']} | {cell(reviewed)} | "
            f"{cell(role_note)} | {cell(source_owner)} | "
            f"{cell(_power_reference_summary(row))} | {cell(quote)} |"
        )
    for item in projection["linked_decisions"]:
        if item["selected_drivetrain_substitute"] or item["separately_costed_dock_component"]:
            dc = item["selected_drivetrain_substitute"]
            label = "linked drivetrain substitution" if dc else "linked dock component"
            note = "Do not buy excluded STEP hardware" if dc else "Separate from parent kit"
            units = item["verified_checkout_order_units"]
            net = str(units) if type(units) is int else "NOT AUDITED"
            quote = _verified_checkout_quote(item) or "UNQUOTED: delivered total unknown"
            lines.append(
                f"| {label} | {cell(item['name'])} | "
                f"{item['conditional_one_robot_quantity']} | "
                f"not independently counted | {net} | {item['disposition']} | "
                f"parent {cell(item['parent_role'])} | {note} | "
                f"{cell(item.get('implementation_source'))} | | {cell(quote)} |"
            )
            continue
        lines.append(
            f"| linked detail, never additive | {cell(item['name'])} | "
            f"{item['conditional_one_robot_quantity']} if selected | "
            "not independently counted | accounted under parent | "
            f"{'REVIEWED' if item['reviewed'] else 'HOLD DECISION'} | "
            f"parent {cell(item['parent_role'])} | "
            "Included in parent; do not duplicate checkout | "
            f"{cell(item.get('implementation_source') or 'SOURCE OWNER NOT RECORDED')} | | "
            "UNQUOTED separately; parent owns delivered cost |"
        )
    lines += [
        "",
        "One unit is built and qualified before another four are ordered. "
        "Inspected usable quantities appear only after the strict supplier "
        "and physical receipt audit, and must not be added to reported stock. "
        "A reported or estimated owned quantity is not physical stock proof. "
        "Linked parts are already owned by parent roles and must not be "
        "summed into a cart; unresolved motors and charger parts are not "
        "authorized purchases.",
        "",
        "First-unit physical and source evidence still required (not extra "
        "shopping lines): " + (
            ", ".join(projection["missing_first_robot_system_evidence"])
            if projection["missing_first_robot_system_evidence"] else "none"
        ),
        "",
    ]
    return "\n".join(lines)


def render_csv(
    report: dict,
    *,
    dc_cost_roles: dict,
    dock_linked_cost_roles: dict,
) -> str:
    """Canonical parent roles, plus selected DC replacements and separate dock pieces."""
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow((
        "scope", "part_id", "component", "per_robot", "fleet_total",
        "reported_owned_unverified", "estimated_owned_unverified",
        "ordered_unreceived", "remaining_if_all_reported_stock_works",
        "purchase_approved", "reference_vendor", "reference_sku",
        "reference_url", "shopping_decision", "notes",
    ))
    for scope, part in _purchase_rows(report):
        ref = part.get("reference_only") or {}
        writer.writerow((
            scope, part["id"], part["name"],
            0 if part.get("excluded_from_order_as_alternative") else part["per_robot"],
            part.get("effective_selected_fleet_total",
                     part.get("fleet_total", part.get("shared_total", 0))),
            part["reported_owned_not_verified"],
            part["estimated_owned_not_verified"],
            part["ordered_unreceived_not_verified"],
            part["remaining_if_reported_stock_works"],
            "yes" if part["approved_for_fleet_purchase"] else "NO",
            ref.get("vendor", ""), ref.get("sku", ""), ref.get("url", ""),
            part["shopping_decision"], part["notes"],
        ))
    linked_roles = selected_linked_cost_roles(
        report,
        dc_cost_roles=dc_cost_roles,
        dock_linked_cost_roles=dock_linked_cost_roles,
    )
    for detail in report["supplemental_decisions"]:
        for prefix in ("robot:", "dock:"):
            role = prefix + detail["id"]
            if role not in linked_roles:
                continue
            dc = prefix == "robot:"
            count = linked_roles[role]
            writer.writerow((
                "linked drivetrain substitution" if dc else "linked dock component",
                detail["id"], detail["name"], count // 5, count, 0, 0, 0, count,
                "yes" if report["order_released"] and detail["reviewed"] else "NO",
                "", "", "",
                "replaces_excluded_legacy_drivetrain" if dc else "separate_from_parent_kit",
                "Linked parent " + detail["parent_role"] + "; do not double count",
            ))
    return output.getvalue()


def render_markdown(
    report: dict,
    *,
    dc_cost_roles: dict,
    dock_linked_cost_roles: dict,
) -> str:
    """Only two shopping lists, with explicit counts and no implied purchase."""
    def cell(value: object) -> str:
        return str(value).replace("|", r"\|").replace("\n", " ").strip()

    output = [
        (
            "> **HISTORICAL SUPPLIER RESEARCH (2026-11-16):** "
            "[Earlier fleet supplier candidates](2026-11-16-five-pet-purchase-register.md) "
            "are reference research, NOT a second checkout cart. The authoritative "
            "projection below has 42 pet/dock parent roles, 7 shared-station parent "
            "roles and 14 linked decisions ALREADY COVERED BY THEIR PARENTS. Do not "
            "add the 14 to the parent quantities. One paid XIAO with carrier-reported "
            "delivery pending inspection remains the only confirmed historical payment "
            "in this register. Historical seller links are not current delivered "
            "quotes or physical qualification; drivetrain, chargers, wiring, printing "
            "and loaded operation remain HOLD."
        ),
        "",
        "# Five desk pets, five docks, and the shared room station",
        "",
        "Generated from docs/hardware/full-feature-plan.json by "
        "code/scripts/procurement_release.py. This file is a projection "
        "of the plan, never a second editable bill of materials.",
        "",
        "**FULL FLEET PURCHASE: " +
        ("APPROVED BY RECORDED EVIDENCE" if report["order_released"]
         else "HOLD. No complete electrical, mechanical or physical acceptance.") +
        "** Quantities are design slots, not certified supplier checkouts. "
        "Estimated owned counts and ordered units have not been inspected.",
        "",
        "For the first-unit landed-cost cap and prior payment reconciliation, use "
        "[the first-robot procurement entry point](one-robot-inventory-and-shopping.md). "
        "Fleet quantities are not a first-unit checkout.",
        "",
    ]
    output.extend(_verified_checkout_summary(report))
    output += [
        "## 1. Owned or ordered, as reported",
        "",
        (
            "| Component | Reported on hand, unverified | Estimated on hand, unverified "
            "| Ordered, inspection pending |"
        ),
        "| --- | ---: | ---: | ---: |",
    ]
    for _, part in _purchase_rows(report):
        owned = part["reported_owned_not_verified"]
        estimate = part["estimated_owned_not_verified"]
        ordered = part["ordered_unreceived_not_verified"]
        if owned or estimate or ordered:
            output.append(
                f"| {cell(part['name'])} | {owned} | {estimate} | {ordered} |"
            )
    output.extend((
        "",
        "Other reported spares are not interchangeable with chosen modules: "
        "BerryIMU, MAX9814, an extra camera, GY61, PAM8403, spare DRV8833 "
        "and assorted IR sensors. The selected Seeed XIAO nRF52840 room controller "
        "requires an external >=500 mA 3.3 V regulator, carrier inspection, firmware, "
        "power and USB qualification before it becomes the approved station controller.",
        "",
        "## 2. Remaining components or unqualified roles",
        "",
        (
            "| Scope | Component | Fleet required | Conditional remaining | Status "
            "| Vendor reference or design blocker | Power reference | Verified checkout quote |"
        ),
        "| --- | --- | ---: | ---: | --- | --- | --- | --- |",
    ))
    for scope, part in _purchase_rows(report):
        total = part.get("effective_selected_fleet_total",
                         part.get("fleet_total", part.get("shared_total", 0)))
        remaining = part["remaining_if_reported_stock_works"]
        status = "APPROVED" if part["approved_for_fleet_purchase"] else "HOLD"
        if part.get("excluded_from_order_as_optional"):
            status = "OPTIONAL NOT SELECTED, DO NOT BUY"
        elif part.get("excluded_from_order_as_alternative"):
            status = "EXCLUDED MOTOR ALTERNATIVE, DO NOT BUY"
        elif part["shopping_decision"].startswith("hold_until_drivetrain"):
            status = "HOLD MOTOR CHOICE"
        selected = part.get("selected_carrier") or {}
        reference = part.get("reference_only") or {}
        if selected:
            note = (
                f"{selected['vendor']} {selected['sku']}, "
                f"rev {selected['pcb_revision']}"
            )
            if selected.get("product_url"):
                note += f": {selected['product_url']}"
        else:
            note = (f"{reference['vendor']} {reference['sku']}: {reference['url']}"
                    if reference else part["notes"])
        output.append(
            f"| {cell(scope)} | {cell(part['name'])} | {total} | "
            f"{remaining} | {status} | {cell(note)} | "
            f"{cell(_power_reference_summary(part))} | "
            f"{cell(_verified_checkout_quote(part))} |"
        )
    # These fourteen are alternatives or parts already covered by a parent
    # role. Expose all of them in the SAME remaining-components list without
    # double counting either physical quantities or automatic purchases.
    for detail in report["supplemental_decisions"]:
        name = detail["name"]
        # A reviewed choice to defer an optional module is not a reviewed
        # purchase. Keep its row on HOLD even if deferral was correctly recorded.
        status = (
            "REVIEWED DECISION, CHECK DISPOSITION"
            if detail["reviewed"] and detail["disposition"] != "deferred_optional"
            else "HOLD SUBASSEMBLY DECISION"
        )
        linked_roles = selected_linked_cost_roles(
        report,
        dc_cost_roles=dc_cost_roles,
        dock_linked_cost_roles=dock_linked_cost_roles,
    )
        if ("robot:" + detail["id"] in linked_roles
                or "dock:" + detail["id"] in linked_roles):
            dc = "robot:" + detail["id"] in linked_roles
            label = "linked drivetrain substitution" if dc else "linked dock component"
            note = "Replaces excluded STEP" if dc else "Separate from parent kit"
            output.append(
                f"| {label} | {cell(name)} | "
                f"{detail['fleet_quantity']} | see audited quote | {status} | "
                f"{note}; parent {detail['parent_role']} | | "
                f"{cell(_verified_checkout_quote(detail))} |"
            )
            continue
        output.append(
            f"| linked detail (not additive) | {cell(name)} | "
            f"{detail['fleet_quantity']} if selected | not independently counted | "
            f"{status} | Linked parent {detail['parent_role']}; "
            f"disposition {detail['disposition'] or 'unresolved'}; "
            "see the canonical 14-row source register before buying | | |"
        )
    output.extend((
        "",
        "A zero remaining quantity can mean a component is estimated owned "
        "or ordered, NOT physically counted, delivered or qualified. "
        "Recount the estimated ten MG90S and five MAX30102 and verify "
        "arrival of the one ordered XIAO Sense before buying duplicates.",
        "",
        "Existing 28BYJ48 and ULN2003 totals belong to the STEP motor "
        "variant. The new guarded DC firmware does not mean that N20 "
        "motors have been selected, fitted or load tested. Do not buy "
        "the missing steppers or new N20 motors before that decision.",
        "",
        "Protected single-cell charging, contact isolation, IR baffles, "
        "station USB readings, and commercially reusable fitted CAD "
        "remain unqualified. Do not energize any lithium charging circuit "
        "based on this design ledger.",
        "",
    ))
    return "\n".join(output)


def cost_quote_markdown(cost: dict) -> str:
    """Show accurate totals only when all needed quote inputs are present."""
    complete = cost["calculation_complete_not_physical_approval"]
    prior_paid = _checkout_money(cost["prior_paid_orders_cents"])
    if cost["scope"] != "fleet" and cost["prior_paid_orders_cents"] is None:
        minimum = cost.get("documented_prior_paid_minimum_cents")
        if type(minimum) is int:
            prior_paid = "unknown (confirmed minimum " + _checkout_money(minimum) + ")"
    # Never let a partial or externally constructed report publish a payable
    # total or apparent remaining budget. The accountant returns None for
    # incomplete evidence; the presentation must independently fail closed.
    payable = cost["payable_now_cents"] if complete else None
    cumulative = cost["prototype_cumulative_cents"] if complete else None
    fleet_scope = cost["scope"] == "fleet"
    remaining = cost["remaining_under_cap_cents"] if complete else None
    cap_label = (f"${PROTOTYPE_CAP_CENTS // 100}"
                 if PROTOTYPE_CAP_CENTS % 100 == 0
                 else f"${PROTOTYPE_CAP_CENTS / 100:.2f}")
    lines = [
        "# Landed purchasing cost",
        "",
        "Scope: " + cost["scope"],
        "Quote calculation complete: " +
        ("yes, not purchase approval" if complete else "NO"),
        "Payable now: " + _checkout_money(payable),
        "Previously paid: " + prior_paid,
        ("Cumulative fleet spending: " if fleet_scope
         else "Cumulative prototype spending: ") + _checkout_money(cumulative),
        (f"First-unit {cap_label} cap does not apply to a five-robot fleet quote."
         if fleet_scope else
         f"Remaining under prototype {cap_label} cap: " + _checkout_money(remaining)),
        "These amounts are input calculations, not independently checked "
        "supplier stock, receipt, device fit or permission to buy.",
    ]
    if cost["scope"] == "evaluation" and "evaluation_identity_disposition" in cost:
        lines.append(
            "Evaluation identity disposition: "
            + str(cost["evaluation_identity_disposition"])
            + " (selected_for_active_evaluation="
            + ("yes" if cost.get("selected_for_active_evaluation") else "NO")
            + ")"
        )
        for item in cost.get("evaluation_line_dispositions", ()):
            lines.append(
                f"Evaluation line {item.get('role_key')} ({item.get('seller')} "
                f"{item.get('sku')}): {item.get('disposition')} — {item.get('reason')}"
            )
    if cost["scope"] == "pilot_samples":
        for requirements in cost.get("unquoted_pilot_bench_requirements", ()):
            lines.append(
                f"{requirements['sku']}: {requirements['sample_quantity']} in the sample scope; "
                f"{requirements['single_lane_evaluation_quantity']} for a single lane, "
                f"{requirements['paired_mux_evaluation_quantity']} for paired evaluation."
            )
            lines.append(
                "Required bench accessories outside this quote (stock and cost not verified): "
                + ", ".join(requirements["required_accessories"]) + "."
            )
            if requirements.get("jumper_and_pullup_inventory"):
                inv = requirements["jumper_and_pullup_inventory"]
                lines.append(
                    f"Jumper/pull-up inventory ({inv['status']}): "
                    f"board_revision_verified={inv['board_revision_verified']}, "
                    f"pullups={inv['pullup_jumpers_present_on_board']}."
                )
            if requirements.get("related_physical_trial_gate"):
                measured = (
                    "yes" if requirements.get("related_physical_trial_measured")
                    else "NO (unmeasured)"
                )
                lines.append(
                    f"Linked physical trial: {requirements['related_physical_trial_gate']} "
                    f"(measured={measured})."
                )
            if requirements.get("accessory_cost_and_stock_status"):
                acc_parts = []
                for acc in requirements["accessory_cost_and_stock_status"]:
                    price = "unknown" if acc["unit_price_usd"] is None else acc["unit_price_usd"]
                    included = "yes" if acc["included_in_quote"] else "NO"
                    acc_parts.append(
                        f"{acc['item']} (stock={acc['owned_stock_status']}, "
                        f"price={price}, included={included})"
                    )
                lines.append("Accessory cost/stock status: " + "; ".join(acc_parts) + ".")
            lines.append(
                "Bench checks not verified by this quote: "
                + "; ".join(requirements["pre_purchase_and_bench_checks"]) + "."
            )
    tof_role = "robot:cliff_obstacle"
    demands = cost.get("remaining_installation_demand_by_role", {})
    if cost["scope"] in ("first_robot", "fleet") and tof_role in demands:
        counts = cost.get("installation_stock_by_role", {}).get(tof_role, {})
        lines.append(
            "ToF installed-lane demand remaining after accepted stock: "
            + str(demands[tof_role]) + ". Retail pack quantities and surplus are separate."
        )
        lines.append(
            "Recorded ToF stock: "
            + ", ".join(
                f"{key}={counts.get(key, 0)}" for key in (
                    "accepted_for_installation", "reserved_test_only", "rejected", "uninspected",
                )
            )
            + "."
        )
    for category, subtotal in cost["material_subtotals_cents"].items():
        # A missing quote can yield a numeric zero from an empty line list.
        # Never present that partial accounting as a fully priced category.
        shown = (_checkout_money(subtotal)
                 if complete
                 else "unknown (incomplete quote)")
        lines.append(category.capitalize() + " materials: " + shown)
    # A single category view, with exact seller charges included once.
    # Partial quotations cannot show a plausible complete delivered total.
    allocated = cost.get("allocated_landed_subtotals_cents")
    if allocated is None or not complete:
        lines.append("Allocated landed category costs: unknown (incomplete quote)")
    else:
        lines.append(
            "Allocated landed category costs apportion seller charges by "
            "material value, or unit count for free goods. They are not "
            "individual supplier checkout prices."
        )
        for category in ("robot", "dock", "station"):
            lines.append(
                category.capitalize() + " allocated landed cost: "
                + _checkout_money(allocated.get(category))
            )
    if (not fleet_scope and cumulative is not None
            and not cost["within_prototype_cap"]):
        lines.append("HOLD: cumulative prototype spending exceeds the "
                     + _checkout_money(cost["prototype_cap_cents"]) + " cap")
    if complete:
        lines.extend(_reviewed_pack_surplus_summary(cost))
    for supplier, total in cost["seller_payable_cents"].items():
        # Seller strings are evidence inputs, not trusted Markdown.
        safe_name = str(supplier).replace("\n", " ").replace("\r", " ").strip()
        prefix = "Supplier " if complete else "Partial supplier quote "
        lines.append(prefix + safe_name + ": " + _checkout_money(total))
    for problem in cost["errors"]:
        lines.append("HOLD: " + problem)
    return "\n".join(lines) + "\n"
