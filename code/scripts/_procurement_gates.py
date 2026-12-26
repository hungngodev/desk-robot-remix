"""Quote, carrier, power-kit, and checkout gate checks for procurement_release."""
from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path

from _procurement_pricing import (
    DOCK_COST_ROLES,
    HISTORICAL_EVALUATION_COMPARISON_SKUS,
    _canonical_listing_url,
    _count,
    _documented_prior_spend_baseline,
    _pilot_checkout_seller_candidate,
)
from landed_cost import (
    account_landed_cost,
    inventory_installation_allocation,
)


def _purchase_rows(report: dict):
    for row in report["robots"]:
        yield "pet or dock", row
    for row in report["room_pod"]:
        yield "shared station", row


# Each cap_power parent represents one complete installed power path, NOT a
# charger chip by itself. Keep the canonical 49 parent roles and 14 linked
# decision identities unchanged. These four cost-only children exist ONLY
# when an operator explicitly selects individually purchased power pieces.
POWER_PARENT_ROLE = "robot:cap_power"
POWER_CHILDREN = (
    "bq24075_charger_candidate",
    "boost_5v_candidate",
    "protected_ntc_pack",
    "polarized_battery_connector",
)
POWER_KIT_MODES = frozenset({"complete_kit", "separate_components"})


def power_cost_requirements(
    required: dict, categories: dict, mode: object,
) -> tuple[dict, dict]:
    """Expand the one parent quote ONLY for separately purchased subparts."""
    required, categories = dict(required), dict(categories)
    if mode == "separate_components":
        units = required.pop(POWER_PARENT_ROLE, 0)
        categories.pop(POWER_PARENT_ROLE, None)
        if units:
            for ident in POWER_CHILDREN:
                key = POWER_PARENT_ROLE + ":" + ident
                required[key] = units
                categories[key] = "robot"
    return required, categories


def complete_power_kit_contents(contents: object) -> bool:
    """Require exact carrier identities for every component in one sealed kit.

    This is a purchasing structure check, not proof of NTC wiring, battery
    protection, charger polarity or any physical release gate.
    """
    if type(contents) is not list or len(contents) != len(POWER_CHILDREN):
        return False
    found = set()
    for part in contents:
        if (type(part) is not dict
                or type(part.get("id")) is not str
                or part["id"] not in POWER_CHILDREN
                or part["id"] in found
                or type(part.get("quantity_per_kit")) is not int
                or part["quantity_per_kit"] != 1
                or any(type(part.get(k)) is not str or not part[k].strip()
                       for k in ("vendor", "sku", "pcb_revision"))):
            return False
        found.add(part["id"])
    return found == set(POWER_CHILDREN)


def invalidate_incomplete_quote(cost: dict, message: str) -> dict:
    """No monetary total or apparent headroom from an incomplete checkout."""
    cost["errors"].append(message)
    cost["calculation_complete_not_physical_approval"] = False
    for field in (
        "payable_now_cents", "prototype_cumulative_cents",
        "remaining_under_cap_cents", "allocated_landed_subtotals_cents",
    ):
        cost[field] = None
    cost["within_prototype_cap"] = (None if cost["scope"] == "fleet"
                                      else False)
    return cost


# Retain the existing helper name for callers of the power-specific validation.
invalidate_incomplete_power_quote = invalidate_incomplete_quote


def invalidate_incomplete_full_scope(cost: dict, report: dict) -> dict:
    """A priced subset must never be labelled a complete robot or fleet."""
    if report.get("physical_motor_variant_in_cart") not in {"stepper", "dc"}:
        invalidate_incomplete_quote(cost, "Full checkout has unresolved drivetrain selection")
    for gate in report.get("missing_system_evidence", []):
        if gate.startswith((
            "missing_or_reduced_full_feature_roles:",
            "missing_or_reduced_conditional_room_roles:",
            "unexpected_or_excess_full_feature_roles:",
            "missing_or_reduced_linked_subassembly:",
        )):
            invalidate_incomplete_quote(cost, "Incomplete full checkout scope: " + gate)
    return cost


def selected_linked_cost_roles(
    report: dict,
    *,
    dc_cost_roles: dict,
    dock_linked_cost_roles: dict,
) -> dict:
    """Charge replacements or separately sourced dock pieces, not station aliases."""
    selected = dict(dc_cost_roles) if report.get("physical_motor_variant_in_cart") == "dc" else {}
    for detail in report.get("supplemental_decisions", []):
        role = "dock:" + detail["id"]
        if (role in dock_linked_cost_roles and detail.get("reviewed") is True
                and detail.get("disposition") in ("selected", "reuse_existing")):
            selected[role] = dock_linked_cost_roles[role]
    return selected


def cost_requirements(
    report: dict,
    scope: str,
    *,
    dc_cost_roles: dict,
    dock_linked_cost_roles: dict,
    first_robot_projection_fn: Callable[[dict], dict],
) -> tuple[dict, dict]:
    """Derive payable part counts from the same canonical quantity owner."""
    if scope == "evaluation":
        keys = ("robot:cliff_obstacle", "robot:i2c_mux")
        return dict.fromkeys(keys, 1), dict.fromkeys(keys, "robot")
    if scope == "first_robot":
        entries = (
            (row["id"], row["prototype_target"], row["scope"])
            for row in first_robot_projection_fn(report)["roles"]
        )
    elif scope == "fleet":
        entries = (
            (row["id"], row.get("effective_selected_fleet_total",
                               row.get("fleet_total", row.get("shared_total", 0))),
             origin)
            for origin, row in _purchase_rows(report)
        )
    else:
        raise ValueError("Unsupported quote scope")
    needed, categories = {}, {}
    for ident, quantity, origin in entries:
        category = ("station" if origin == "shared station"
                    else "dock" if ident in DOCK_COST_ROLES else "robot")
        key = category + ":" + ident
        needed[key] = _count(quantity, key)
        categories[key] = category
    # DC replaces STEP; separately selected dock components complete their
    # parent assemblies. Station aliases never create new checkout roles.
    for role, fleet_quantity in selected_linked_cost_roles(
        report,
        dc_cost_roles=dc_cost_roles,
        dock_linked_cost_roles=dock_linked_cost_roles,
    ).items():
        needed[role] = fleet_quantity // 5 if scope == "first_robot" else fleet_quantity
        categories[role] = role.split(":", 1)[0]
    return needed, categories



def quoted_carrier_matches_signed_role(line: dict, selected: dict) -> bool:
    """Strict release binds the quoted revision and any signed model.

    Bench sample price projections may have unknown board revisions, but
    irreversible orders must carry the exact revision from the inspected
    and signed part record. Distributors may differ from manufacturers.
    """
    if not isinstance(line, dict) or not isinstance(selected, dict):
        return False
    keys = ("sku", "pcb_revision")
    if selected.get("model") is not None:
        keys += ("model",)
    for key in keys:
        quoted = line.get(key)
        if (not isinstance(quoted, str) or not quoted.strip()
                or quoted != selected.get(key)):
            return False
    retailer = selected.get("seller")
    return retailer is None or line.get("seller") == retailer



def stock_carrier_failures(
    evidence: dict,
    *,
    dc_cost_roles: dict,
    dock_linked_cost_roles: dict,
) -> list[str]:
    """Reject counting inventory or paid stock from a different signed carrier.

    This identity check complements landed_cost's inspection receipts and
    paid-allocation checks. It proves neither arrival nor physical fitness.
    """
    if type(evidence) is not dict or type(evidence.get("costs")) is not dict:
        return ["missing stock carrier evidence"]
    costs = evidence["costs"]
    parts = evidence.get("parts", {})
    station = evidence.get("room_pod", {})
    supplemental = evidence.get("supplemental_decisions", {})
    if any(type(group) is not dict for group in (parts, station, supplemental)):
        return ["invalid signed carrier register"]
    errors = []
    for group_name in ("inventory", "paid_in_flight"):
        entries = costs.get(group_name, [])
        if type(entries) is not list:
            errors.append(f"{group_name}: expected an evidence list")
            continue
        for index, row in enumerate(entries):
            label = f"{group_name} {index}"
            if type(row) is not dict:
                errors.append(f"{label}: invalid stock record")
                continue
            role = row.get("role_key")
            if type(role) is not str or ":" not in role:
                errors.append(f"{label}: invalid role identity")
                continue
            prefix, ident = role.split(":", 1)
            if prefix not in ("robot", "dock", "station") or not ident:
                errors.append(f"{label}: invalid role identity")
                continue
            if group_name == "inventory" and (
                role == "robot:cliff_obstacle" or "installation_disposition" in row
            ):
                try:
                    _, usable, _ = inventory_installation_allocation(row)
                except ValueError as exc:
                    errors.append(f"{label}: {exc}")
                    continue
                if not usable:
                    continue
            if role.startswith("robot:cap_power:"):
                component = ident.split(":", 1)[1]
                if (costs.get("power_package_mode") != "separate_components"
                        or component not in POWER_CHILDREN):
                    errors.append(f"{label}: unselected power component")
                    continue
                if component == "polarized_battery_connector":
                    parent = parts.get("cap_power", {})
                    selected = (parent.get("connector_selected_carrier", {})
                                if type(parent) is dict else {})
                else:
                    selected = supplemental.get(component, {})
                    if (type(selected) is not dict
                            or selected.get("disposition") != "selected"):
                        errors.append(f"{label}: unselected power component")
                        continue
            elif role in dc_cost_roles or role in dock_linked_cost_roles:
                selected = supplemental.get(ident, {})
                permitted = ("selected", "reuse_existing") if group_name == "inventory" else (
                    "selected",
                )
                if (not isinstance(selected, dict)
                        or selected.get("disposition") not in permitted):
                    errors.append(f"{label}: unselected linked checkout component")
                    continue
            else:
                selected = (station if prefix == "station" else parts).get(ident, {})
            if type(selected) is not dict:
                errors.append(f"{label}: no signed physical carrier for {role}")
                continue
            # Manufacturer/vendor is not the checkout retailer. Exact SKU
            # identifies the model; PCB revision prevents substitutions.
            keys = ("vendor", "sku", "pcb_revision")
            if selected.get("model") is not None:
                keys += ("model",)
            if any(type(selected.get(key)) is not str
                   or not selected[key].strip()
                   or type(row.get(key)) is not str
                   or row[key] != selected[key]
                   for key in keys):
                errors.append(
                    f"{label}: stock vendor, model/SKU or PCB revision "
                    f"differs from signed carrier: {role}"
                )
    return errors



def complete_power_kit_binding_failures(
    row: dict, parent: dict, decisions: dict,
) -> list[str]:
    """Bind every credited power kit to signed component decisions."""
    if not complete_power_kit_contents(row.get("kit_components")):
        return ["complete power kit lacks exact component identities"]
    errors = []
    for component in POWER_CHILDREN[:3]:
        decision = decisions.get(component, {})
        if (not isinstance(decision, dict)
                or decision.get("disposition") != "included_in_parent"
                or decision.get("replacement_sku") != row.get("sku")):
            errors.append("power kit lacks signed linked inclusion: " + component)
    connector = parent.get("connector_selected_carrier", {})
    claimed = next(piece for piece in row["kit_components"]
                   if piece["id"] == "polarized_battery_connector")
    if not isinstance(connector, dict) or not all(
        claimed.get(k) == connector.get(k)
        and isinstance(claimed.get(k), str) and claimed[k].strip()
        for k in ("sku", "pcb_revision", "vendor")
    ):
        errors.append("power kit connector not independently selected")
    return errors


def linked_parent_checkout_failures(
    report: dict,
    evidence: dict,
    *,
    dc_cost_roles: dict,
    dock_linked_cost_roles: dict,
    required_room_per_station: dict,
    conditional_room_per_station: dict,
    dock_power_cord_accessories: tuple,
) -> list[str]:
    """Bind station aliases and included/separate dock parts to actual checkout items."""
    errors = []
    room = evidence.get("room_pod", {})
    parts = evidence.get("parts", {})
    decisions = evidence.get("supplemental_decisions", {})
    costs = evidence.get("costs", {})
    if any(not isinstance(group, dict) for group in (room, parts, decisions, costs)):
        return ["malformed linked parent evidence"]
    lines = costs.get("lines", [])
    inventory = costs.get("inventory", [])
    if not isinstance(lines, list) or not isinstance(inventory, list):
        return ["malformed linked parent checkout rows"]
    if costs.get("power_package_mode") == "complete_kit":
        power_parent = parts.get("cap_power", {})
        if not isinstance(power_parent, dict):
            return ["malformed signed power parent"]
        for row in [*lines, *inventory]:
            if isinstance(row, dict) and row.get("role_key") == POWER_PARENT_ROLE:
                errors.extend(complete_power_kit_binding_failures(
                    row, power_parent, decisions,
                ))
    for detail in report.get("supplemental_decisions", []):
        ident, parent = detail["id"], detail["parent_role"]
        disposition = detail.get("disposition")
        if disposition == "deferred_optional":
            continue
        decision = decisions.get(ident, {})
        if not isinstance(decision, dict):
            errors.append(ident + ": malformed linked decision")
            continue
        if parent in required_room_per_station or parent in conditional_room_per_station:
            signed = room.get(parent, {})
            keys = ("vendor", "sku", "pcb_revision")
            if disposition in ("selected", "reuse_existing"):
                valid = isinstance(signed, dict) and all(
                    isinstance(decision.get(key), str) and decision[key].strip()
                    and signed.get(key) == decision[key] for key in keys
                )
            else:
                valid = (isinstance(signed, dict)
                         and isinstance(decision.get("replacement_sku"), str)
                         and bool(decision["replacement_sku"].strip())
                         and signed.get("sku") == decision["replacement_sku"])
            if not valid:
                errors.append(ident + ": station alias differs from signed parent")
        elif "dock:" + ident in dock_linked_cost_roles:
            signed = parts.get(parent, {})
            separate = disposition in ("selected", "reuse_existing")
            parent_rows = [
                row for row in [*lines, *inventory]
                if isinstance(row, dict) and row.get("role_key") == "dock:" + parent
            ]
            if not parent_rows or not isinstance(signed, dict):
                errors.append(ident + ": missing dock parent checkout")
                continue
            for row in parent_rows:
                contents = row.get("kit_components")
                if not isinstance(contents, list) or any(
                    not isinstance(piece, dict) for piece in contents
                ):
                    errors.append(ident + ": missing explicit dock kit contents")
                    continue
                matching = [piece for piece in contents if piece.get("id") == ident]
                if separate:
                    if matching:
                        errors.append(ident + ": duplicate dock kit and separate component")
                elif (len(matching) != 1
                      or type(matching[0].get("quantity_per_kit")) is not int
                      or matching[0]["quantity_per_kit"] != 1
                      or not all(isinstance(matching[0].get(key), str)
                                 and matching[0][key].strip()
                                 for key in ("vendor", "sku", "pcb_revision"))
                      or not isinstance(decision.get("replacement_sku"), str)
                      or not decision["replacement_sku"].strip()
                      or signed.get("sku") != decision["replacement_sku"]):
                    errors.append(ident + ": unverified included dock component")
            if ident == "dock_5v_adapter":
                carrier_rows = (
                    [
                        row for row in [*lines, *inventory]
                        if isinstance(row, dict)
                        and row.get("role_key") == "dock:dock_5v_adapter"
                    ]
                    if separate
                    else parent_rows
                )
                for acc_id in dock_power_cord_accessories:
                    separate_rows = [
                        row for row in [*lines, *inventory]
                        if isinstance(row, dict)
                        and row.get("role_key") == "dock:" + acc_id
                    ]
                    included_matches = []
                    for row in carrier_rows:
                        contents = row.get("kit_components")
                        if isinstance(contents, list):
                            included_matches.extend(
                                piece for piece in contents
                                if isinstance(piece, dict) and piece.get("id") == acc_id
                            )
                    if separate_rows and included_matches:
                        errors.append(
                            acc_id + ": duplicate included and separate dock power accessory"
                        )
                    elif separate_rows:
                        for row in separate_rows:
                            if not all(
                                isinstance(row.get(key), str) and row[key].strip()
                                for key in ("vendor", "sku", "pcb_revision")
                            ):
                                errors.append(
                                    acc_id + ": incomplete separate dock power accessory identity"
                                )
                    elif not carrier_rows or not included_matches:
                        errors.append(
                            acc_id + ": missing required dock power accessory"
                        )
                    else:
                        for row in carrier_rows:
                            contents = row.get("kit_components")
                            matches = (
                                [
                                    piece for piece in contents
                                    if isinstance(piece, dict) and piece.get("id") == acc_id
                                ]
                                if isinstance(contents, list) else []
                            )
                            if (len(matches) != 1
                                    or type(matches[0].get("quantity_per_kit")) is not int
                                    or matches[0]["quantity_per_kit"] != 1
                                    or not all(
                                        isinstance(matches[0].get(key), str)
                                        and matches[0][key].strip()
                                        for key in ("vendor", "sku", "pcb_revision")
                                    )):
                                errors.append(
                                    acc_id + ": unverified included dock power accessory"
                                )
    return errors


def _evaluation_identity_assessment(
    values: dict, required: dict, *, pilot_sample_products: dict,
) -> dict:
    """Classify single-lane evaluation lines as selected, historical, or mismatched."""
    lines = values.get("lines")
    if not isinstance(lines, list) or not lines:
        return {
            "evaluation_identity_disposition": "INCOMPLETE_EVALUATION",
            "selected_for_active_evaluation": False,
            "evaluation_line_dispositions": [],
        }
    dispositions = []
    seen_roles = set()
    for line in lines:
        if not isinstance(line, dict):
            dispositions.append({
                "role_key": None, "sku": None, "seller": None,
                "disposition": "MISMATCHED_OR_UNQUALIFIED_EVALUATION_IDENTITY",
                "reason": "evaluation line must be an object",
            })
            continue
        role_key = line.get("role_key")
        seller = line.get("seller")
        sku = line.get("sku")
        stock_url = line.get("stock_evidence_url")
        if isinstance(role_key, str):
            seen_roles.add(role_key)
        short = role_key.split(":", 1)[1] if isinstance(role_key, str) and ":" in role_key else ""
        selected_source = pilot_sample_products.get(short) if role_key in required else None
        expected_storefront = (
            _pilot_checkout_seller_candidate(selected_source[3])
            if selected_source is not None else None
        )
        stock_ok = False
        if selected_source is not None:
            stock_key = _canonical_listing_url(stock_url)
            expected_key = _canonical_listing_url(selected_source[3])
            stock_ok = stock_key is not None and stock_key == expected_key
        if (
            selected_source is not None
            and sku == selected_source[2]
            and seller in (selected_source[1], expected_storefront)
            and stock_ok
        ):
            line_disp = "SELECTED_SINGLE_LANE_EVALUATION"
            reason = f"matches selected {selected_source[2]} listing"
        elif (role_key, seller, sku) in HISTORICAL_EVALUATION_COMPARISON_SKUS:
            line_disp = "HISTORICAL_COMPARISON_FIXTURE_NOT_SELECTED"
            reason = (
                f"historical comparison SKU {sku} from {seller}; "
                "not selected for active evaluation"
            )
        else:
            line_disp = "MISMATCHED_OR_UNQUALIFIED_EVALUATION_IDENTITY"
            reason = f"SKU/seller/stock source does not match selected {role_key} listing"
        dispositions.append({
            "role_key": role_key, "sku": sku, "seller": seller,
            "disposition": line_disp, "reason": reason,
        })
    kinds = {item["disposition"] for item in dispositions}
    if seen_roles != set(required) or len(lines) != len(required):
        overall = "INCOMPLETE_EVALUATION"
    elif "MISMATCHED_OR_UNQUALIFIED_EVALUATION_IDENTITY" in kinds:
        overall = "MISMATCHED_OR_UNQUALIFIED_EVALUATION_IDENTITY"
    elif kinds == {"SELECTED_SINGLE_LANE_EVALUATION"}:
        overall = "SELECTED_SINGLE_LANE_EVALUATION"
    elif kinds == {"HISTORICAL_COMPARISON_FIXTURE_NOT_SELECTED"}:
        overall = "HISTORICAL_COMPARISON_FIXTURE_NOT_SELECTED"
    else:
        overall = "MIXED_SELECTED_AND_HISTORICAL_COMPARISON"
    return {
        "evaluation_identity_disposition": overall,
        "selected_for_active_evaluation": overall == "SELECTED_SINGLE_LANE_EVALUATION",
        "evaluation_line_dispositions": dispositions,
    }


def cost_quote(
    report: dict,
    evidence: dict,
    scope: str,
    *,
    plan_path: Path,
    pilot_sample_products: dict,
    dc_cost_roles: dict,
    dock_linked_cost_roles: dict,
    first_robot_projection_fn: Callable[[dict], dict],
    prior_payment_missing_fn: Callable[[dict, dict], bool],
    cost_requirements_fn: Callable[[dict, str], tuple[dict, dict]] | None = None,
) -> dict:
    req_fn = cost_requirements if cost_requirements_fn is None else cost_requirements_fn
    if cost_requirements_fn is None:
        required, categories = req_fn(
            report,
            scope,
            dc_cost_roles=dc_cost_roles,
            dock_linked_cost_roles=dock_linked_cost_roles,
            first_robot_projection_fn=first_robot_projection_fn,
        )
    else:
        required, categories = req_fn(report, scope)
    values = evidence.get("costs", {}) if isinstance(evidence, dict) else {}
    values = values if isinstance(values, dict) else {}
    mode = values.get("power_package_mode")
    if scope != "evaluation":
        required, categories = power_cost_requirements(
            required, categories, mode,
        )
    cost = account_landed_cost(
        values, required, categories, expected_scope=scope,
    )
    # Both the two-sample evaluation and the full first-unit preview spend
    # from the same prototype budget as the larger pilot cart. An unsigned
    # preview must not erase the documented Sense payment either.
    if scope != "fleet":
        try:
            baseline = _documented_prior_spend_baseline(plan_path=plan_path)
            cost["documented_prior_paid_minimum_cents"] = baseline["known_paid_cents"]
            missing_payment = prior_payment_missing_fn(
                cost, {"costs": values},
            )
        except (OSError, ValueError, TypeError):
            missing_payment = True
        if missing_payment:
            cost["errors"].append(
                "Cannot reconcile confirmed Sense payment and paid role allocation"
            )
            cost["prior_paid_orders_cents"] = None
            cost["calculation_complete_not_physical_approval"] = False
            for field in (
                "payable_now_cents", "prototype_cumulative_cents",
                "remaining_under_cap_cents", "allocated_landed_subtotals_cents",
            ):
                cost[field] = None
            cost["seller_payable_cents"] = {}
            cost["within_prototype_cap"] = False
    if scope == "evaluation":
        cost.update(_evaluation_identity_assessment(
            values, required, pilot_sample_products=pilot_sample_products,
        ))
        return cost
    invalidate_incomplete_full_scope(cost, report)
    if type(mode) is not str or mode not in POWER_KIT_MODES:
        return invalidate_incomplete_quote(
            cost, "one complete power kit or all separately purchased "
                  "charger, boost, protected pack and connector must be selected",
        )
    if mode == "complete_kit":
        lines = values.get("lines", [])
        inventory = values.get("inventory", [])
        incoming = values.get("paid_in_flight", [])
        if any(type(group) is not list for group in (lines, inventory, incoming)):
            return invalidate_incomplete_quote(
                cost, "invalid complete power kit evidence",
            )
        # Paid allocations count toward quote coverage, so validate incoming
        # kits too. The strict release still requires arrival and inspection.
        included = [item for item in [*lines, *inventory, *incoming]
                    if type(item) is dict
                    and item.get("role_key") == POWER_PARENT_ROLE]
        if not included or any(
            not complete_power_kit_contents(item.get("kit_components"))
            for item in included
        ):
            return invalidate_incomplete_quote(
                cost, "complete power kit lacks exact charger, boost, "
                      "protected NTC pack and polarized connector identities",
            )
    return cost


def attach_verified_checkout_evidence(
    report: dict,
    cost: dict,
    cost_evidence: dict,
    *,
    dc_cost_roles: dict,
    dock_linked_cost_roles: dict,
    first_robot_projection_fn: Callable[[dict], dict],
) -> dict:
    """Attach already audited checkout facts to the existing two shopping lists."""
    if (not isinstance(report, dict) or not isinstance(cost, dict)
            or not isinstance(cost_evidence, dict)
            or cost.get("calculation_complete_not_physical_approval") is not True):
        raise ValueError("Verified complete checkout evidence required")
    quote_lines = cost_evidence.get("lines")
    charges = cost_evidence.get("seller_charges")
    if not isinstance(quote_lines, list) or not isinstance(charges, list):
        raise ValueError("Verified quote lines and seller charges required")
    output = copy.deepcopy(report)
    output["verified_checkout_cost"] = {
        "scope": cost.get("scope"),
        "payable_now_cents": cost.get("payable_now_cents"),
        "prior_paid_orders_cents": cost.get("prior_paid_orders_cents"),
        "prototype_cumulative_cents": cost.get("prototype_cumulative_cents"),
        "remaining_under_cap_cents": cost.get("remaining_under_cap_cents"),
        "seller_charges": copy.deepcopy(charges),
        "reviewed_pack_surplus_units": copy.deepcopy(
            cost.get("reviewed_pack_surplus_units", {})
        ),
    }
    rows = {}
    for part in output["robots"]:
        prefix = "dock" if part["id"] in DOCK_COST_ROLES else "robot"
        rows[prefix + ":" + part["id"]] = part
    for part in output["room_pod"]:
        rows["station:" + part["id"]] = part
    linked_roles = selected_linked_cost_roles(
        output,
        dc_cost_roles=dc_cost_roles,
        dock_linked_cost_roles=dock_linked_cost_roles,
    )
    for detail in output["supplemental_decisions"]:
        for prefix in ("robot:", "dock:"):
            role = prefix + detail["id"]
            if role in linked_roles:
                rows[role] = detail
    # Only the landed-cost accountant knows how verified inventory, paid
    # allocations and minimum packs cover each role. Never subtract signed
    # stock a second time from the old unverified inventory projection.
    audited_units = cost.get("quoted_units_applied_to_roles")
    if audited_units is not None:
        scope = cost.get("scope")
        if scope not in ("first_robot", "fleet"):
            raise ValueError("Audited net order units require a release scope")
        required, categories = cost_requirements(
            output,
            scope,
            dc_cost_roles=dc_cost_roles,
            dock_linked_cost_roles=dock_linked_cost_roles,
            first_robot_projection_fn=first_robot_projection_fn,
        )
        required, _ = power_cost_requirements(
            required, categories, cost_evidence.get("power_package_mode")
        )
        if (not isinstance(audited_units, dict)
                or set(audited_units) != set(required)
                or any(type(audited_units[key]) is not int
                       or not 0 <= audited_units[key] <= required[key]
                       for key in required)):
            raise ValueError("Audited net order units differ from release scope roles")
        # Fleet quantities must never masquerade as a first-unit allocation.
        if scope == "first_robot":
            for role, part in rows.items():
                if (role == POWER_PARENT_ROLE
                        and cost_evidence.get("power_package_mode") == "separate_components"):
                    part["verified_power_component_order_units"] = {
                        child: audited_units[POWER_PARENT_ROLE + ":" + child]
                        for child in POWER_CHILDREN
                    }
                else:
                    part["verified_checkout_order_units"] = audited_units[role]
    # Show inspected first-unit stock only after this strict audited checkout
    # attachment. A charger, converter, pack and connector remain separate
    # linked units; none represents another complete power assembly.
    linked_power = {}
    for stock in cost_evidence.get("inventory", []):
        if not isinstance(stock, dict):
            raise ValueError("Inspected first-unit stock must be an object")
        role = stock.get("role_key")
        try:
            _, quantity, _ = inventory_installation_allocation(stock)
        except ValueError as exc:
            raise ValueError("Inspected first-unit quantity must be positive and accepted") from exc
        if not quantity:
            continue
        if role in rows:
            rows[role]["verified_inspected_first_unit"] = (
                rows[role].get("verified_inspected_first_unit", 0) + quantity
            )
        elif (isinstance(role, str)
              and role.startswith(POWER_PARENT_ROLE + ":")
              and cost_evidence.get("power_package_mode") == "separate_components"):
            child = role[len(POWER_PARENT_ROLE) + 1:]
            if child not in POWER_CHILDREN:
                raise ValueError("Unknown inspected linked power component")
            linked_power[child] = linked_power.get(child, 0) + quantity
        else:
            raise ValueError("Inspected stock references unknown shopping role")
    linked_names = {
        item["id"]: item["name"]
        for item in output.get("supplemental_decisions", [])
    }
    output["verified_linked_power_stock"] = [
        {
            "role_key": POWER_PARENT_ROLE + ":" + child,
            "name": linked_names.get(child, child),
            "usable_allocated": quantity,
        }
        for child, quantity in sorted(linked_power.items())
    ]
    for line in quote_lines:
        if not isinstance(line, dict):
            raise ValueError("Verified quote line must be an object")
        role = line.get("role_key")
        # Four separately purchased power parts share one canonical assembly
        # row, but each keeps its own quoted SKU and charge identity.
        display_role = role
        if isinstance(role, str) and role.startswith(POWER_PARENT_ROLE + ":"):
            child = role[len(POWER_PARENT_ROLE) + 1:]
            if (cost_evidence.get("power_package_mode") == "separate_components"
                    and child in POWER_CHILDREN):
                display_role = POWER_PARENT_ROLE
        if not isinstance(role, str) or display_role not in rows:
            raise ValueError("Verified quote references unknown shopping role")
        normalized = {}
        for key in (
            "role_key", "seller", "sku", "pcb_revision", "quantity_packages",
            "units_per_package", "package_price_usd", "quoted_at",
            "stock_evidence_url", "quote_reference",
        ):
            value = line.get(key)
            if value is None:
                raise ValueError("Verified quote line missing " + key)
            normalized[key] = value
        rows[display_role].setdefault("verified_checkout_quotes", []).append(normalized)
    return output
