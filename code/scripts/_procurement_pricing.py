"""Pricing, order-review, and pilot-sample helpers for procurement_release."""
from __future__ import annotations

import copy
import json
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from desk_robot.json_strict import (
    make_finite_float_parser,
    make_nonfinite_rejector,
    make_unique_pairs_hook,
)
from landed_cost import (
    MAX_ACCOUNTING_UNITS,
    PROTOTYPE_CAP_CENTS,
    account_landed_cost,
    cents,
    evidence_https_url,
    sum_line_cost_cents,
)
from procurement_policy import adafruit_new_hardware as _ad_fruit_new_hardware
from procurement_policy import selected_sensor_identity_matches

_evidence_https_url = evidence_https_url
_unique_json_object = make_unique_pairs_hook("duplicate object key: ")
_finite_json_float = make_finite_float_parser("JSON number overflows finite range: ")
_reject_json_constant = make_nonfinite_rejector("nonstandard JSON numeric constant: ")

def _count(v: object, name: str) -> int:
    if type(v) is not int or v < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    if v > MAX_ACCOUNTING_UNITS:
        raise ValueError(f"{name} exceeds {MAX_ACCOUNTING_UNITS} unit bound")
    return v



# The dock is included in one-unit parent roles; linked subassemblies are
# selected pieces of those roles, never additional automatic order quantities.
DOCK_COST_ROLES = frozenset({
    "dock_ir_receivers", "dock_ir_beacon_controller",
    "dock_ir_emitter_channels", "dock_contacts", "dock_fixture",
})


def _historical_usd_cents(value: int | float | Decimal, label: str) -> int:
    """Convert legacy numeric constants at the boundary, never round money."""
    if type(value) not in (int, float, Decimal):
        raise ValueError(f"{label}: expected numeric USD")
    amount = cents(str(value) if type(value) is float else value, label)
    if amount > 10_000_000:
        raise ValueError(f"{label}: exceeds historical USD bound")
    return amount


def _read_prior_paid_ledger(plan_path: Path) -> dict:
    """Read the canonical reviewed payment ledger independently of archived bom.json."""
    data = json.loads(
        (plan_path.parent / "prior-paid-ledger.json").read_text(encoding="utf-8"),
        parse_float=Decimal,
        parse_constant=_reject_json_constant,
        object_pairs_hook=_unique_json_object,
    )
    if not isinstance(data, dict):
        raise ValueError("Prior paid ledger must be an object")
    return data


def _documented_prior_spend_baseline(
    reference: dict | None = None, *, plan_path: Path | None = None,
) -> dict:
    """Known paid receipt is a floor, never a completed historical register."""
    if reference is None:
        if plan_path is None:
            raise ValueError("plan_path is required when reference is omitted")
        reference = _read_prior_paid_ledger(plan_path)
    if not isinstance(reference, dict) or reference.get("currency") != "USD":
        raise ValueError("Confirmed prior payment reference is missing or invalid")
    payment = reference.get("paid_reconciliation")
    if not isinstance(payment, dict):
        raise ValueError("Confirmed Sense payment reconciliation is missing")
    sense_cents = cents(payment.get("payment_total_usd"), "Sense payment")
    baseline_cents = cents(
        reference.get("reported_already_purchased_usd"), "prior paid floor",
    )
    if sense_cents < 1 or baseline_cents < sense_cents:
        raise ValueError("Documented prior spend cannot omit paid Sense purchase")
    return {
        "known_paid_cents": baseline_cents,
        "sense_paid_cents": sense_cents,
        "all_prior_spending_reconciled": (
            payment.get("all_project_prior_spend_reconciled") is True
        ),
    }


def _order_review_metadata(row: dict) -> dict:
    metadata = row.get("order_review", {})
    role = row.get("id", "plan")
    if not isinstance(metadata, dict):
        raise ValueError(f"{role}: order_review must be an object")
    for field in ("selected_linked_decision", "cost_binding"):
        if field in metadata and not isinstance(metadata[field], str):
            raise ValueError(f"{role}: {field} must be a string")
    for field in ("sourcing_blockers", "post_delivery_checks"):
        items = metadata.get(field, [])
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            raise ValueError(f"{role}: {field} must be a list of strings")
    return metadata


def _order_review_source(selection: dict) -> dict:
    """Normalize published ordering evidence without manufacturing receipts."""
    source = copy.deepcopy(selection)
    source.setdefault("sourcing_blockers", [])
    source.setdefault("post_delivery_checks", [])
    source["listed_unit_price_usd"] = None
    exact = all(isinstance(source.get(key), str) and source[key].strip()
                for key in ("vendor", "sku")) and _evidence_https_url(
                    source.get("product_url"))
    sources = source.get("spec_sources")
    reviewed = (isinstance(sources, list) and bool(sources)
                and all(_evidence_https_url(url) for url in sources)
                and isinstance(source.get("published_compatibility"), str)
                and bool(source["published_compatibility"].strip()))
    quote = source.get("quote")
    quoted = False
    if quote is not None:
        if not isinstance(quote, dict):
            raise ValueError("Ordering quote must be an object")
        if quote:
            kind = quote.get("evidence_kind")
            if kind is not None and not isinstance(kind, str):
                raise ValueError("Ordering quote evidence_kind must be a string")
            raw_price = quote.get("unit_price_usd")
            value = (cents(raw_price, "ordering listing quote")
                     if raw_price is not None and raw_price != "" else None)
            raw_observed = quote.get("observed_on")
            observed_valid = False
            if raw_observed is not None and raw_observed != "":
                try:
                    observed = date.fromisoformat(raw_observed)
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        "Ordering quote requires an ISO observation date"
                    ) from exc
                if observed > date.today():
                    raise ValueError(
                        "Ordering quote observation cannot be in the future"
                    )
                observed_valid = True
            quoted = (
                value is not None
                and observed_valid
                and isinstance(quote.get("availability"), str)
                and bool(quote["availability"].strip())
                and kind in {
                    "manufacturer_listing",
                    "indexed_manufacturer_listing",
                    "seller_listing",
                }
            )
            if quoted:
                source["listed_unit_price_usd"] = f"{value / 100:.2f}"
    disposition = source.get("disposition")
    if disposition == "deferred_optional":
        status = "DEFERRED_OPTIONAL"
    elif disposition == "rejected_alternative":
        status = "REJECTED_ALTERNATIVE"
    elif disposition == "subassembly":
        status = "SUBASSEMBLY_COMPONENTS_REQUIRED"
    elif disposition == "exact_carrier_required" or not exact:
        status = "EXACT_CARRIER_REQUIRED"
        source["sourcing_blockers"].append(
            "Exact purchasable vendor/SKU/carrier and its current quote required.")
    elif not reviewed:
        status = "PUBLISHED_COMPATIBILITY_REVIEW_REQUIRED"
        source["sourcing_blockers"].append(
            "Published exact-carrier compatibility evidence required.")
    elif not quoted:
        status = "CURRENT_QUOTE_REQUIRED"
        source["sourcing_blockers"].append(
            "Current seller price, availability and delivered quote required.")
    elif quote["evidence_kind"] == "indexed_manufacturer_listing":
        status = "INDEXED_QUOTE_RECONFIRM"
    else:
        status = "SOURCE_REVIEWED_CONFIRM_CHECKOUT"
    source.update(order_review_status=status,
                  availability_is_listing_claim_only=True,
                  owned_stock_verified=False, checkout_verified=False)
    return source


def _package_quantities(requested: int, units: int | None) -> dict:
    """Project orderable pack contents, never received installation stock."""
    packages = delivered = surplus = None
    if units is not None:
        units = _count(units, "units per package")
        if not units:
            raise ValueError("Units per package must be positive")
        packages = (requested + units - 1) // units
        delivered = packages * units
        surplus = delivered - requested
    return {
        "requested_quantity": requested,
        "units_per_package": units,
        "quantity_packages": packages,
        "delivered_quantity": delivered,
        "surplus_quantity": surplus,
    }


def _optional_cents(value: object, label: str) -> int | None:
    if value is None or value == "":
        return None
    try:
        return cents(value, label)
    except ValueError:
        return None


def _order_listing_package_projection(
    source: dict,
    requested: int,
    *,
    multipack_ids: frozenset = frozenset(),
    multipack_urls: frozenset = frozenset(),
) -> dict:
    """Use exact selected listing packs; retain unit quotes for comparison."""
    quote = source.get("quote")
    if not isinstance(quote, dict):
        quote = {}
    listing_identity = (source.get("vendor"), source.get("sku"), source.get("product_url"))
    known_multipack = (
        listing_identity in multipack_ids
        or source.get("product_url") in multipack_urls
    )
    has_pack_marker = (
        quote.get("price_basis", "unit") != "unit"
        or any(key in quote for key in (
            "units_per_package", "package_price_usd", "listing_identity"))
    )
    unit_price_cents = _optional_cents(quote.get("unit_price_usd"), "order listing")
    if known_multipack or has_pack_marker or unit_price_cents is None:
        identity = quote.get("listing_identity")
        exact_source = all(
            isinstance(source.get(key), str) and source[key].strip()
            for key in ("vendor", "sku", "product_url")
        )
        matched = (
            exact_source
            and quote.get("price_basis") == "package"
            and isinstance(identity, dict)
            and all(identity.get(key) == source.get(key)
                    for key in ("vendor", "sku", "product_url"))
        )
        units = quote.get("units_per_package") if matched else None
        price_cents = (
            _optional_cents(quote.get("package_price_usd"), "order package listing")
            if matched else None
        )
        try:
            quantities = _package_quantities(requested, units)
        except ValueError:
            quantities = _package_quantities(requested, None)
    else:
        quantities = _package_quantities(requested, 1)
        price_cents = unit_price_cents
    packages = quantities["quantity_packages"]
    return {
        **quantities,
        "package_price_usd": f"{price_cents / 100:.2f}" if price_cents is not None else None,
        "package_price_cents": price_cents,
        "line_price_cents": (packages * price_cents
                             if packages is not None and price_cents is not None else None),
    }


def _subcomponent_complete(item: dict) -> bool:
    if item.get("qualification_status") != "QUALIFIED":
        return False
    binding = item.get("cost_binding")
    if binding in {"linked_existing_decision", "linked_existing_role", "parent_included"}:
        return True
    return (
        isinstance(item.get("vendor"), str)
        and bool(item["vendor"].strip())
        and isinstance(item.get("sku"), str)
        and bool(item["sku"].strip())
        and item.get("unit_price_usd") is not None
    )


def _summarize_required_subcomponents(subcomponents: object) -> dict | None:
    if subcomponents is None:
        return None
    if not isinstance(subcomponents, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("id"), str)
        for item in subcomponents
    ):
        raise ValueError("required_subcomponents must be a list of objects with id")
    copied = copy.deepcopy(subcomponents)
    unresolved = [item["id"] for item in copied if not _subcomponent_complete(item)]
    return {
        "required_subcomponents": copied,
        "subcomponents_complete": bool(copied) and not unresolved,
        "unresolved_subcomponent_ids": unresolved,
    }


def resolve_encoder_magnet_positions(
    part: dict,
    position_fits: dict[str, str] | None = None,
) -> dict:
    """Track kit-bundled SEN-23-011 magnet candidates without faking verified stock."""
    raw = part.get("kit_bundled_candidates")
    if not isinstance(raw, list) or not raw:
        return {
            "positions": [],
            "unknown_count": part.get("per_robot", 3),
            "kit_covered_count": 0,
            "rejected_count": 0,
            "separate_sku_required_quantity": None,
            "kit_candidate_verified_stock": False,
        }
    allowed = {"unknown", "kit_covered", "rejected"}
    valid_positions = {item.get("position") for item in raw if isinstance(item, dict)}
    if position_fits is not None:
        if not isinstance(position_fits, dict):
            raise ValueError("magnet_position_fits must be a mapping")
        unknown_keys = set(position_fits) - valid_positions
        if unknown_keys:
            raise ValueError(f"Unknown magnet position: {sorted(unknown_keys)}")
    positions = []
    for item in raw:
        pos = item["position"]
        fit = (
            position_fits.get(pos, item.get("fit_status", "unknown"))
            if position_fits is not None
            else item.get("fit_status", "unknown")
        )
        if fit not in allowed:
            raise ValueError(f"Invalid magnet fit status for {pos}: {fit}")
        positions.append({
            "position": pos,
            "source_role": item.get("source_role"),
            "source_sku": item.get("source_sku"),
            "fit_status": fit,
            "verified_stock": False,
        })
    unknown_count = sum(1 for item in positions if item["fit_status"] == "unknown")
    kit_covered_count = sum(1 for item in positions if item["fit_status"] == "kit_covered")
    rejected_count = sum(1 for item in positions if item["fit_status"] == "rejected")
    separate_qty = None if unknown_count else rejected_count
    return {
        "positions": positions,
        "unknown_count": unknown_count,
        "kit_covered_count": kit_covered_count,
        "rejected_count": rejected_count,
        "separate_sku_required_quantity": separate_qty,
        "kit_candidate_verified_stock": False,
    }


def _active_actuator_reset_bias(plan: dict, report: dict, contract: dict) -> dict | None:
    profiles = plan.get("actuator_reset_bias_profiles")
    if not isinstance(profiles, dict):
        return None
    motor = report.get("physical_motor_variant_in_cart")
    profile_key = motor if motor in profiles else contract.get("selected_motor_variant")
    profile = profiles.get(profile_key)
    if not isinstance(profile, dict):
        return None
    paths = copy.deepcopy(profile.get("paths", []))
    return {
        "active_actuator_profile": profile_key,
        "gpio23_role": profile.get("gpio23_role"),
        "bumper_pullup_separate_from_actuator_bias": (
            profile.get("bumper_pullup_separate_from_actuator_bias") is True
        ),
        "bumper_net_note": profile.get("bumper_net_note"),
        "first_unit_bias_count": sum(item.get("per_robot_qty", 0) for item in paths),
        "fleet_bias_count": sum(item.get("fleet_qty", 0) for item in paths),
        "all_carriers_verified": bool(paths) and all(
            item.get("carrier_verified") is True for item in paths
        ),
        "paths": paths,
    }


def first_robot_order_review(
    plan: dict,
    report: dict,
    *,
    root: Path,
    plan_path: Path,
    pilot_sample_products: dict,
    multipack_ids: frozenset,
    multipack_urls: frozenset,
    all_pet_per_robot: dict,
    rgb_paired_roles: frozenset,
    conditional_room_per_station: dict,
    supplemental_decisions: dict,
    first_robot_projection_fn: Callable[[dict], dict],
    magnet_position_fits: dict[str, str] | None = None,
) -> dict:
    """Review orders before delivery, independently of strict physical release.

    The existing plan owns selections. Linked station decisions describe their
    parent purchase; power/adapter/transistor children add only their component.
    Listing prices never enter the signed cost ledger.
    """
    contract = _order_review_metadata(plan)
    if (contract.get("scope") != "one_robot_one_dock_one_shared_station"
            or contract.get("selected_motor_variant") != "stepper"
            or contract.get("fuel_gauge_count") != 1
            or type(contract.get("budget_change_approved")) is not bool):
        raise ValueError("Missing approved first-unit ordering design")
    if not isinstance(contract.get("reviewed_on"), str):
        raise ValueError("Ordering plan requires a reviewed_on string")
    if "post_delivery_checks" not in contract:
        raise ValueError("Ordering plan requires post_delivery_checks")
    if report.get("fleet_robots") != 5 or report.get("room_stations") != 1:
        raise ValueError("Ordering review requires the canonical five-pet plan")
    linked_plan = {row["id"]: row for row in plan["linked_subassemblies"]}
    if set(linked_plan) != set(supplemental_decisions) or len(
            plan["linked_subassemblies"]) != 14:
        raise ValueError("Ordering review must retain all 14 linked decisions")
    reset_bias = _active_actuator_reset_bias(plan, report, contract)
    roles = []
    for scope, entries in (("robot", plan["parts"]),
                           ("station", plan["room_pod"]["modules"])):
        for part in entries:
            ident = part["id"]
            target = _count(part["per_robot"] if scope == "robot"
                            else part["quantity_per_room"], ident)
            optional = (scope == "station" and ident in conditional_room_per_station
                        and part.get("purchase_status") == "conditional_optional")
            rgb_disabled = (
                scope == "robot"
                and ident in rgb_paired_roles
                and report.get("rgb_enabled") is False
            )
            if optional or rgb_disabled:
                target = 0
            metadata = _order_review_metadata(part)
            binding = metadata.get("selected_linked_decision")
            if binding is not None:
                linked = linked_plan.get(binding, {})
                metadata = _order_review_metadata(linked)
                if (linked.get("parent_role") != ident
                        or metadata.get("cost_binding") != "parent"):
                    if not (optional and metadata.get("cost_binding") == "none"):
                        raise ValueError("Invalid linked parent order binding: " + ident)
            source = _order_review_source(metadata)
            sub_summary = _summarize_required_subcomponents(
                source.pop("required_subcomponents", None)
            )
            if sub_summary is not None:
                source.update(sub_summary)
            available = target
            allocations = {}
            for field in ("reported_owned_total", "estimated_owned_total",
                          "ordered_unreceived_total"):
                allocations[field] = min(available, _count(part.get(field, 0), field))
                available -= allocations[field]
            if target and not available:
                if allocations["estimated_owned_total"]:
                    source["order_review_status"] = "ESTIMATED_STOCK_RECOUNT_PENDING"
                elif allocations["ordered_unreceived_total"]:
                    source["order_review_status"] = "PAID_OR_ORDERED_RECONCILIATION_PENDING"
                else:
                    source["order_review_status"] = "REPORTED_STOCK_INSPECTION_PENDING"
                source["sourcing_blockers"] = []
            if optional:
                source["order_review_status"] = "DEFERRED_OPTIONAL"
            elif rgb_disabled:
                source["order_review_status"] = "DISABLED_PAIRED_RGB_NOT_ORDERED"
                source["sourcing_blockers"] = []
                available = 0
            if ident == "encoder_magnets":
                magnet_alloc = resolve_encoder_magnet_positions(
                    part, position_fits=magnet_position_fits,
                )
                source["encoder_magnet_allocation"] = magnet_alloc
                if magnet_alloc["separate_sku_required_quantity"] is not None:
                    available = magnet_alloc["separate_sku_required_quantity"]
                    if available == 0:
                        source["order_review_status"] = "KIT_CANDIDATE_COVERED_PENDING_RECEIPT"
            if reset_bias is not None and ident in ("switch_power", "assembly"):
                source["actuator_reset_bias"] = copy.deepcopy(reset_bias)
            if not source.get("selection_summary"):
                source["selection_summary"] = part.get("notes", part.get("location", ""))
            candidate = pilot_sample_products.get(ident)
            if candidate and not source.get("sku"):
                source["historical_pilot_reference_only"] = {
                    "vendor": candidate[1], "sku": candidate[2],
                    "product_url": candidate[3], "unit_quote_usd": candidate[5],
                    "current_price_or_selected_carrier_verified": False}
            roles.append({**source, **allocations,
                          "role_key": scope + ":" + ident, "id": ident,
                          "name": part["name"], "required_first_unit_quantity": target,
                          "new_purchase_quantity_if_reported_stock_works": available,
                          "cost_role_key": scope + ":" + ident})
    if len(roles) != 49 or len({row["role_key"] for row in roles}) != 49:
        raise ValueError("Ordering review must retain all 49 parent roles")
    by_id = {row["id"]: row for row in roles}
    decisions = []
    for ident, (parent, fleet_units) in supplemental_decisions.items():
        detail = linked_plan[ident]
        source = _order_review_source(_order_review_metadata(detail))
        sub_summary = _summarize_required_subcomponents(
            source.pop("required_subcomponents", None)
        )
        if sub_summary is not None:
            source.update(sub_summary)
        binding = source.get("cost_binding")
        if binding not in {"parent", "additional_component", "none"}:
            raise ValueError("Unresolved linked ordering cost binding: " + ident)
        quantity = (fleet_units // (5 if parent in all_pet_per_robot else 1)
                    if binding == "additional_component" else 0)
        if binding == "parent":
            source["order_review_status"] = "INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE"
        decisions.append({**source, "id": ident, "name": detail["name"],
                          "parent_role": parent,
                          "parent_cost_role_key": by_id[parent]["cost_role_key"],
                          "additional_purchase_quantity": quantity,
                          "cost_role_key": by_id[parent]["cost_role_key"] + ":" + ident})
    # Reuse the existing source-ownership projection; never maintain a second
    # hand-written mapping of purchases to drivers, wiring or mechanical work.
    projection = first_robot_projection_fn(report)
    owners = {row["id"]: row for row in
              [*projection["roles"], *projection["linked_decisions"]]}
    for row in [*roles, *decisions]:
        owner = owners.get(row["id"], {})
        for field in ("implementation_source", "implementation_test"):
            path = owner.get(field)
            if (not isinstance(path, str) or not path
                    or Path(path).is_absolute() or ".." in Path(path).parts
                    or not (root / path).is_file()
                    or root.resolve() not in (root / path).resolve().parents):
                raise ValueError("Missing or unsafe ordering source reference: " + row["id"])
            row[field] = path
        state = owner.get("implementation_state")
        if not isinstance(state, str) or not state.strip():
            raise ValueError("Missing ordering implementation classification: " + row["id"])
        row["implementation_state"] = state
        row["implementation_source_is_code"] = row["implementation_source"].startswith("code/")
        row["tests_executed_by_order_generator"] = False
    lines = []
    incomplete_quote_roles = []
    for row in [*roles, *decisions]:
        quantity = row.get("additional_purchase_quantity", row.get(
            "new_purchase_quantity_if_reported_stock_works", 0))
        if not quantity:
            continue
        if row.get("listed_unit_price_usd") is not None:
            package = _order_listing_package_projection(
                row, quantity, multipack_ids=multipack_ids, multipack_urls=multipack_urls,
            )
            row["listed_purchase_projection"] = package
            if package["line_price_cents"] is None:
                row["order_review_status"] = "PACKAGE_QUOTE_REQUIRED"
                row["sourcing_blockers"].append(
                    "Exact listing identity, units per package and package price required.")
                incomplete_quote_roles.append(row["cost_role_key"])
                continue
            lines.append({
                "id": row["id"], "cost_role_key": row["cost_role_key"],
                "vendor": row.get("vendor"), "sku": row.get("sku"),
                "quantity": quantity, "unit_price_usd": row["listed_unit_price_usd"],
                **package,
                "product_url": row.get("product_url"),
                "evidence_kind": row["quote"]["evidence_kind"],
                "availability": row["quote"]["availability"],
                "availability_is_listing_claim_only": row["availability_is_listing_claim_only"],
                "sourcing_blockers": list(row["sourcing_blockers"]),
                "observed_on": row["quote"]["observed_on"]})
        elif row["order_review_status"] == "CURRENT_QUOTE_REQUIRED":
            row["listed_purchase_projection"] = _order_listing_package_projection(
                {**row, "quote": {}},
                quantity,
                multipack_ids=multipack_ids,
                multipack_urls=multipack_urls,
            )
            incomplete_quote_roles.append(row["cost_role_key"])
    subtotal = sum(line["line_price_cents"] for line in lines)
    prior = _documented_prior_spend_baseline(plan_path=plan_path)
    checkout_blockers = [
        "Unpriced required carriers, harnesses, protection and assembly items remain.",
        "Listing stock is not reserved stock; confirm variants, quantities and ship dates.",
        "Shipping, tax, duties and discounts require seller/destination checkout quotes.",
        "Reconcile all prior spending; known Sense payment is not the entire history.",
        (
            f"Keep the approved ${PROTOTYPE_CAP_CENTS / 100:.2f} cap until "
            "a complete exact landed total and overage are verified."
        ),
    ]
    if incomplete_quote_roles:
        checkout_blockers.append(
            "Incomplete or unverified listing/package quotes excluded from "
            "priced subtotal: " + ", ".join(incomplete_quote_roles) + "."
        )
    incomplete_subcomponents = {
        row["cost_role_key"]: row["unresolved_subcomponent_ids"]
        for row in [*roles, *decisions]
        if row.get("subcomponents_complete") is False
    }
    return {
        "source": "full-feature-plan.json order_review metadata; existing pilot references only",
        "reviewed_on": contract["reviewed_on"],
        "selected_motor_variant_for_order_review": "stepper", "fuel_gauge_count": 1,
        "rgb_enabled": report.get("rgb_enabled", True),
        "prototype_cap_usd": f"{PROTOTYPE_CAP_CENTS / 100:.2f}",
        "budget_change_approved": contract["budget_change_approved"],
        "complete_robot_purchase_approved": False,
        "strict_physical_release_approved": False, "landed_total_verified": False,
        "exact_overage_for_user_approval_usd": None,
        "listed_priced_partial_subtotal_usd": f"{subtotal / 100:.2f}",
        "quoted_subset_excess_over_cap_usd":
            f"{max(0, subtotal - PROTOTYPE_CAP_CENTS) / 100:.2f}",
        "known_prior_paid_usd": f"{prior['known_paid_cents'] / 100:.2f}",
        "all_prior_spending_reconciled": prior["all_prior_spending_reconciled"],
        "incomplete_required_subcomponents": incomplete_subcomponents,
        "actuator_reset_bias": reset_bias,
        "checkout_blockers": checkout_blockers,
        "post_delivery_checks": copy.deepcopy(contract["post_delivery_checks"]),
        "priced_purchase_lines": lines, "roles": roles, "linked_decisions": decisions}



# Keep historical pilot quote rows visible, but do not present uncertain
# seller stock or carrier identity as an actionable evaluation order.
# COM-05-067 is advertised as TCA9548A while its seller photograph shows
# PCA9548A / PD548A. BOB-13282 product-page stock can change; a
# checkout-level stock and delivered-cost receipt is still required.
# A storefront name is not proof of the physical module's maker. Only
# explicitly identified part brands appear in the pilot's manufacturer column.
# Generic ElectroPeak carriers and Newark's switch listing have no established
# manufacturer here; leave that fact unknown until a board/package is verified.
PILOT_IDENTIFIED_BRANDS = {
    "cliff_obstacle": "TENSTAR ROBOT",
    "i2c_mux": "SparkFun",
    "amp": "TENSTAR ROBOT",
    "speaker": "Challenge Electronics",
    "sensor_3v3": "Pololu",
    "rgb": "SparkFun",
    "dock_ir_receivers": "Vishay",
    "dock_ir_emitter_channels": "Vishay",
}

PILOT_SUPPLIER_QUOTE_HOLDS = {
    "rgb": (
        "HOLD: BOB-13282 product-page status is not a verified checkout; "
        "confirm stock, missing headers, 5V level shifting, fit and landed charges"
    ),
}

# Retained solely as historical/experimental comparison outside selected pilot
# lines and totals. ElectroPeak COM-05-067 stays HOLD because its listing photo
# indicates PCA9548A/PD548A instead of the selected TCA9548A.
PILOT_HISTORICAL_CANDIDATE_COMPARISONS = {
    "i2c_mux": {
        "id": "i2c_mux",
        "status": "HISTORICAL_EXPERIMENTAL_COMPARISON_ONLY",
        "included_in_selected_pilot_lines": False,
        "included_in_pilot_totals": False,
        "vendor": "ElectroPeak",
        "sku": "COM-05-067",
        "product_url": (
            "https://electropeak.com/"
            "tca9548a-1-to-8-i2c-8-way-multi-channel-expansion-board"
        ),
        "historical_unit_quote_usd": 0.47,
        "supplier_quote_only_reason": (
            "HOLD: COM-05-067 seller image indicates PCA9548A/PD548A; "
            "historical/experimental comparison only, excluded from selected "
            "BOB-16784 pilot lines and totals"
        ),
    },
}

PILOT_BENCH_SCOPE_REQUIREMENTS = {
    "i2c_mux": {
        "single_lane_evaluation_quantity": 1,
        "paired_mux_evaluation_quantity": 2,
        "paired_address_setup": (
            "Leave optical mux at 0x70 and close ADR0 jumper on second BOB-16784 "
            "for accessory mux 0x71"
        ),
        "required_accessories": [
            "upstream Qwiic-to-header pigtails",
            "downstream channel cables/headers",
        ],
        "accessory_cost_and_stock_status": [
            {
                "item": "upstream Qwiic-to-header pigtails",
                "owned_stock_status": "unverified",
                "unit_price_usd": None,
                "included_in_quote": False,
            },
            {
                "item": "downstream channel cables/headers",
                "owned_stock_status": "unverified",
                "unit_price_usd": None,
                "included_in_quote": False,
            },
        ],
        "jumper_and_pullup_inventory": {
            "board_revision_verified": False,
            "address_jumpers": {
                "ADR0": "open for 0x70, closed for 0x71",
                "ADR1": "open",
                "ADR2": "open",
            },
            "pullup_jumpers_present_on_board": "unverified_pending_received_pcb_revision",
            "upstream_pullup_ohms": None,
            "downstream_pullup_ohms_per_channel": None,
            "status": "HOLD_VERIFY_RECEIVED_PCB_REVISION",
        },
        "related_physical_trial_gate": (
            "sixteen_mux_channel_400khz_pullups_rise_and_sink_trials"
        ),
        "related_physical_trial_measured": False,
        "pre_purchase_and_bench_checks": [
            "confirm delivered PCB revision and TCA9548A silicon",
            "confirm pull-up configuration and live SparkFun stock/delivered price",
            "verify 0x70/0x71 addressing and single-lane isolation before full assembly",
        ],
    },
}

HISTORICAL_EVALUATION_COMPARISON_SKUS = frozenset({
    ("robot:cliff_obstacle", "ElectroPeak", "SEN-19-006"),
    ("robot:i2c_mux", "ElectroPeak", "COM-05-067"),
})

# Frozen canonical identities binding pilot brand and bench-scope metadata.
_PILOT_CANONICAL_IDENTITIES = {
    "cliff_obstacle": (
        "TENSTAR ROBOT", "CJVL53L0XV2",
        "https://www.aliexpress.com/item/1005008660297436.html",
    ),
    "i2c_mux": (
        "SparkFun", "BOB-16784",
        "https://www.sparkfun.com/sparkfun-qwiic-mux-breakout-8-channel-tca9548a.html",
    ),
    "amp": (
        "TENSTAR ROBOT", "MAX98357A-BGA",
        "https://www.aliexpress.com/item/1005008660121858.html",
    ),
    "speaker": (
        "Challenge Electronics", "CS20-02P110-04-1X",
        "https://www.digikey.com/en/products/detail/"
        "challenge-electronics/CS20-02P110-04-1X/30407069",
    ),
    "sensor_3v3": ("Pololu", "2873", "https://www.pololu.com/product/2873"),
    "rgb": (
        "SparkFun", "BOB-13282",
        "https://www.sparkfun.com/sparkfun-rgb-led-breakout-ws2812b.html",
    ),
    "dock_ir_receivers": (
        "Vishay", "TSOP38438",
        "https://www.digikey.com/en/products/detail/"
        "vishay-semiconductor-opto-division/TSOP38438/4073478",
    ),
    "dock_ir_emitter_channels": (
        "Vishay", "TSAL6200",
        "https://www.digikey.com/en/products/detail/"
        "vishay-semiconductor-opto-division/TSAL6200/1681339",
    ),
}


def _pilot_canonical_identity_matches(ident: str, source: tuple | None) -> bool:
    expected = _PILOT_CANONICAL_IDENTITIES.get(ident)
    return expected is not None and source is not None and tuple(source[1:4]) == expected


PILOT_PHYSICAL_SELECTION_HOLDS = frozenset({
    "stepper", "uln2003", "cap_power", "switch_power", "ina226",
    "max17048", "dock_contacts", "dock_fixture", "assembly",
    "as5600", "encoder_magnets", "haptic_driver", "dock_ir_beacon_controller",
})


def _pilot_package_index(pilot_sample_products: dict) -> tuple[dict, frozenset, frozenset]:
    """Package metadata is valid only for the exact listing identity it documents."""
    source_ids = {ident: source[1:4] for ident, source in pilot_sample_products.items()}
    multipack_ids = frozenset(
        source[1:4]
        for source in pilot_sample_products.values()
        if len(source) > 6 and isinstance(source[6], dict)
        and type(source[6].get("units_per_package")) is int
        and source[6]["units_per_package"] > 1
    )
    multipack_urls = frozenset(ident[2] for ident in multipack_ids)
    return source_ids, multipack_ids, multipack_urls


def _historical_pilot_budget(sample_subtotal_usd: float, *, plan_path: Path) -> dict:
    """Display earlier reported spending without inventing a landed checkout.

    The reviewed prior-paid ledger supplies the historical budget baseline.
    It is NOT proof of a delivered quote, qualified part, or permission to order.
    """
    try:
        reference = _read_prior_paid_ledger(plan_path)
        cap = _historical_usd_cents(reference.get("cap_usd"), "cap")
        paid = _documented_prior_spend_baseline(reference)["known_paid_cents"]
        subtotal = _historical_usd_cents(sample_subtotal_usd, "sample subtotal")
        if cap != PROTOTYPE_CAP_CENTS:
            raise ValueError("expected the canonical first-unit USD cap")
        if paid > 10_000_000:
            raise ValueError("paid: exceeds historical USD bound")
    except (OSError, ValueError) as exc:
        raise ValueError("Invalid historical first-unit pilot budget reference") from exc
    combined = paid + subtotal
    return {
        "first_unit_cap_usd": cap / 100,
        "reported_prior_spend_usd": paid / 100,
        "historical_combined_before_tax_shipping_usd": combined / 100,
        "historical_over_cap_before_tax_shipping_usd": max(0, combined - cap) / 100,
        "current_landed_total_verified": False,
        "historical_over_cap_is_hypothetical": True,
        "all_previous_project_spend_reconciled": False,
        "lowest_complete_compatible_cart_verified": False,
    }


def _pilot_budget_summary(budget: dict) -> str:
    return (
        "Historical first-unit cap USD "
        f"{budget['first_unit_cap_usd']:.2f}; documented Sense payment USD "
        f"{budget['reported_prior_spend_usd']:.2f}; that payment plus "
        "historically quoted, NOT PURCHASED sample merchandise USD "
        f"{budget['historical_combined_before_tax_shipping_usd']:.2f}; "
        "hypothetical excess for this incomplete sample selection USD "
        f"{budget['historical_over_cap_before_tax_shipping_usd']:.2f}. "
        "This is NOT an incurred sample expense or a verified minimum "
        "shortfall. Other prior spending, shipping, tax and required "
        "unpriced parts remain unknown. Historical references are "
        "NOT a current landed quote or purchase approval."
    )


def _pilot_package_projection(
    ident: str,
    source: tuple | None,
    requested: int,
    *,
    package_source_identities: dict,
) -> dict:
    """Project historical pack contents without recording an order or receipt."""
    package = source[6] if (
        source and len(source) > 6
        and source[1:4] == package_source_identities.get(ident)
        and isinstance(source[6], dict)
    ) else {}
    units = package.get("units_per_package")
    price = package.get("package_price_usd")
    subtotal = None
    if price is not None:
        price_cents = _historical_usd_cents(price, "sample package quote")
    quantities = _package_quantities(requested, units)
    if quantities["quantity_packages"] is not None and price is not None:
        subtotal = quantities["quantity_packages"] * price_cents / 100
    return {
        **quantities,
        "package_price_usd": price,
        "historical_line_quote_usd": subtotal,
    }


def first_robot_pilot_samples(
    report: dict,
    *,
    plan_path: Path,
    pilot_sample_products: dict,
    package_source_identities: dict,
    first_robot_projection_fn: Callable[[dict], dict],
) -> dict:
    """Separate purchasing low-voltage bench samples from production release.

    An exact named module can be a test sample even before final acceptance.
    It must NOT be called fit, movement or charging qualified. Source-lock
    both ID and name so a substituted chip cannot inherit permission.
    """
    one = first_robot_projection_fn(report)
    source_ids = package_source_identities
    decisions = []
    for part in one["roles"]:
        ident, remaining = part["id"], part["conditional_remaining"]
        source = pilot_sample_products.get(ident)
        source_identity = {
            "name": source[0], "vendor": source[1], "sku": source[2],
            "product_url": source[3], "brand": PILOT_IDENTIFIED_BRANDS.get(ident),
        } if source is not None else {}
        if not remaining:
            if part["decision"] == "OPTIONAL NOT SELECTED, DO NOT BUY":
                action = "OPTIONAL_NOT_SELECTED_DO_NOT_BUY"
            elif part["decision"] == "HOLD MOTOR CHOICE":
                action = "HOLD_MOTOR_CHOICE"
            else:
                action = ("VERIFY_OWNED_OR_INCOMING_STOCK" if part["prototype_target"]
                          else "EXCLUDED_MOTOR_ALTERNATIVE")
        elif ident in PILOT_PHYSICAL_SELECTION_HOLDS:
            action = "HOLD_POWER_MOTION_OR_FIT_SELECTION"
        elif "no_new_adafruit_hardware" in part["missing_part_evidence"] or (
            _ad_fruit_new_hardware(source_identity, remaining)
        ):
            action = "HOLD_UNAPPROVED_NEW_HARDWARE"
        elif "unapproved_selected_sensor_identity" in part["missing_part_evidence"] or (
            not selected_sensor_identity_matches(ident, part["name"], source_identity)
        ):
            action = "HOLD_CHANGED_PART_IDENTITY"
        elif source is not None:
            if part["name"] != source[0]:
                action = "HOLD_CHANGED_PART_IDENTITY"
            elif ident in PILOT_SUPPLIER_QUOTE_HOLDS:
                action = "QUOTE_ONLY_SUPPLIER_HOLD"
            else:
                action = "SAMPLE_ONLY_FOR_BENCH_VERIFICATION"
        else:
            action = "HOLD_EXACT_CARRIER_AND_VENDOR_SELECTION"
        source = (source if action in (
            "SAMPLE_ONLY_FOR_BENCH_VERIFICATION",
            "QUOTE_ONLY_SUPPLIER_HOLD",
        ) else None)
        qty = min(remaining, source[4]) if source else 0
        decisions.append({
            "id": ident, "name": part["name"], "scope": part["scope"],
            "first_robot_target": part["prototype_target"],
            "fleet_reported_owned_not_verified": part[
                "fleet_reported_owned_not_verified"
            ],
            "possible_stock_not_verified": part["prototype_target"] - remaining,
            "conditional_remaining": remaining, "pilot_action": action,
            "pilot_sample_quantity": qty,
            **_pilot_package_projection(ident, source, qty, package_source_identities=source_ids),
            "source_vendor": source[1] if source else None,
            "source_sku": source[2] if source else None,
            "source_url": source[3] if source else None,
            "historical_unit_quote_usd": source[5] if source else None,
            "supplier_quote_only_reason": (
                PILOT_SUPPLIER_QUOTE_HOLDS[ident]
                if source and action == "QUOTE_ONLY_SUPPLIER_HOLD" else None
            ),
            # TSAL6200 is a bare LED, not a driven 38 kHz dock channel.
            # Preserve this distinction in machine-readable pilot JSON too.
            "sample_is_complete_functional_channel": (
                False if ident == "dock_ir_emitter_channels" else None
            ),
            "missing_for_functional_channel": (
                ["rated_transistor_driver", "current_limiting",
                 "38khz_modulation_and_wiring_validation"]
                if ident == "dock_ir_emitter_channels" else []
            ),
            "pilot_scope_requirements": (
                copy.deepcopy(PILOT_BENCH_SCOPE_REQUIREMENTS[ident])
                if ident in PILOT_BENCH_SCOPE_REQUIREMENTS
                and _pilot_canonical_identity_matches(ident, source)
                else None
            ),
            "manufacturer_or_brand": (
                PILOT_IDENTIFIED_BRANDS.get(ident)
                if _pilot_canonical_identity_matches(ident, source)
                else None
            ),
        })
    subtotal_cents = sum_line_cost_cents(
        (1, _historical_usd_cents(
            x["historical_line_quote_usd"], "sample line quote"
        ))
        for x in decisions if x["pilot_sample_quantity"]
        and x["historical_line_quote_usd"] is not None
    )
    subtotal = subtotal_cents / 100
    return {
        "purpose": "First robot bench samples, not five robot release",
        "pilot_sample_count": sum(x["pilot_sample_quantity"] for x in decisions),
        "pilot_historical_quoted_subtotal_usd": subtotal,
        "historical_first_unit_budget": _historical_pilot_budget(subtotal, plan_path=plan_path),
        "actual_current_landed_cost_verified": False,
        "whole_first_robot_purchase_approved": one["purchase_approved"],
        "lithium_charging_or_motor_motion_authorized": False,
        "unresolved_linked_decisions": [
            item["id"] for item in one["linked_decisions"] if not item["reviewed"]
        ],
        "historical_candidate_comparisons": copy.deepcopy(
            list(PILOT_HISTORICAL_CANDIDATE_COMPARISONS.values())
        ),
        "roles": decisions,
    }



# These are storefronts of the source-locked sample URLs, not inferred
# shipping group discounts. Listing host and manufacturer can differ.
_PILOT_STOREFRONT_BY_HOST = {
    "www.aliexpress.com": "AliExpress",
    "electropeak.com": "ElectroPeak",
    "www.dfrobot.com": "DFRobot",
    "www.newark.com": "Newark",
    "www.digikey.com": "DigiKey",
    "www.pololu.com": "Pololu",
    "www.sparkfun.com": "SparkFun",
}


def _pilot_checkout_seller_candidate(url: str) -> str:
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.username is not None
            or parts.password is not None or parts.port is not None
            or parts.hostname not in _PILOT_STOREFRONT_BY_HOST):
        raise ValueError("Unrecognized pilot supplier storefront URL")
    return _PILOT_STOREFRONT_BY_HOST[parts.hostname]


def pilot_supplier_cart(
    report: dict,
    *,
    root: Path,
    plan_path: Path,
    pilot_sample_products: dict,
    package_source_identities: dict,
    first_robot_projection_fn: Callable[[dict], dict],
) -> dict:
    """Exact-source first-robot evaluation cart; never a whole robot release."""
    pilot = first_robot_pilot_samples(
        report,
        plan_path=plan_path,
        pilot_sample_products=pilot_sample_products,
        package_source_identities=package_source_identities,
        first_robot_projection_fn=first_robot_projection_fn,
    )
    # Expose a real repository owner and test for each proposed sample. This
    # is traceability, not proof the test ran or the exact PCB works.
    ownership = json.loads(
        (root / "docs/hardware/full-63-role-source-ownership.json").read_text(
            encoding="utf-8",
        )
    )
    pet_owners = ownership.get("pet_roles")
    if not isinstance(pet_owners, dict):
        raise ValueError("Missing first-robot implementation ownership")
    items = []
    seen = set()
    for role in pilot["roles"]:
        qty = role["pilot_sample_quantity"]
        if not qty:
            continue
        if role["pilot_action"] not in (
            "SAMPLE_ONLY_FOR_BENCH_VERIFICATION",
            "QUOTE_ONLY_SUPPLIER_HOLD",
        ):
            raise ValueError("Unreviewed role in supplier cart")
        seller, sku, url = role["source_vendor"], role["source_sku"], role["source_url"]
        if not all(isinstance(x, str) and x.strip()
                   for x in (seller, sku, url)) or not _evidence_https_url(url):
            raise ValueError("Missing exact supplier and linked product")
        if (seller, sku) in seen:
            raise ValueError("Duplicate source SKU")
        seen.add((seller, sku))
        quote = role["historical_unit_quote_usd"]
        owner = pet_owners.get(role["id"])
        if not isinstance(owner, dict):
            raise ValueError("Sample has no implementation owner: " + role["id"])
        source_path = owner.get("source")
        test_path = owner.get("host_test")
        state = owner.get("source_state")
        if not (isinstance(source_path, str)
                and isinstance(test_path, str)
                and isinstance(state, str) and state.strip()):
            raise ValueError("Incomplete sample code trace: " + role["id"])
        for relative in (source_path, test_path):
            full = (root / relative).resolve()
            if (not full.is_relative_to(root.resolve()) or not full.is_file()):
                raise ValueError("Missing sample implementation file: " + relative)
        if not test_path.startswith("code/") or "/tests/" not in test_path:
            raise ValueError("Invalid sample test owner: " + role["id"])
        checkout_seller = _pilot_checkout_seller_candidate(url)
        items.append({
            "implementation_source": source_path,
            "implementation_test": test_path,
            "implementation_state": state,
            "implementation_source_is_code": source_path.startswith("code/"),
            "tests_executed_on_this_checkout": False,
            "id": role["id"], "name": role["name"], "vendor": seller,
            "manufacturer_or_brand": role["manufacturer_or_brand"],
            "checkout_seller_candidate": checkout_seller,
            "sku": sku, "product_url": url, "quantity": qty,
            "supplier_quote_only_reason": role["supplier_quote_only_reason"],
            "purchase_actionable_from_pilot_listing": False,
            "historical_unit_quote_usd": quote,
            **{key: role[key] for key in (
                "requested_quantity", "units_per_package", "quantity_packages",
                "delivered_quantity", "surplus_quantity", "package_price_usd",
                "historical_line_quote_usd",
            )},
            "sample_is_complete_functional_channel":
                role["sample_is_complete_functional_channel"],
            "missing_for_functional_channel":
                role["missing_for_functional_channel"],
            "pilot_scope_requirements": role["pilot_scope_requirements"],
        })
    items.sort(key=lambda x: (
        x["checkout_seller_candidate"].casefold(), x["sku"]
    ))
    qty_sum = sum(x["quantity"] for x in items)
    known_subtotal_cents = sum_line_cost_cents(
        (1, _historical_usd_cents(
            x["historical_line_quote_usd"], "sample line quote"
        ))
        for x in items if x["historical_line_quote_usd"] is not None
    )
    known_subtotal = known_subtotal_cents / 100
    if qty_sum != pilot["pilot_sample_count"] or (
            known_subtotal_cents != _historical_usd_cents(
                pilot["pilot_historical_quoted_subtotal_usd"], "pilot subtotal"
            )):
        raise ValueError("Supplier cart differs from single authoritative plan")
    return {
        "source": "first_robot_pilot_samples",
        "exact_sku_count": len(items),
        "component_quantity": qty_sum,
        "delivered_component_quantity": (
            sum(x["delivered_quantity"] for x in items)
            if all(x["delivered_quantity"] is not None for x in items) else None
        ),
        # Group source listings by seller host, never by manufacturer brand.
        # Checkout, carrier and combined shipping are still unverified.
        "checkout_storefront_groups": [
            {
                "checkout_seller_candidate": storefront,
                "skus": sorted(x["sku"] for x in items
                               if x["checkout_seller_candidate"] == storefront),
                "shipping_consolidation_verified": False,
            }
            for storefront in sorted({
                x["checkout_seller_candidate"] for x in items
            })
        ],
        "historical_priced_partial_subtotal_usd": known_subtotal,
        "historical_first_unit_budget": pilot["historical_first_unit_budget"],
        "unpriced_skus": [x["sku"] for x in items
                          if x["historical_line_quote_usd"] is None],
        "supplier_quote_hold_skus": [
            x["sku"] for x in items if x["supplier_quote_only_reason"]
        ],
        "landed_total_verified": False,
        "complete_robot_purchase_approved": pilot[
            "whole_first_robot_purchase_approved"],
        "lithium_charging_or_motor_motion_authorized": False,
        "unresolved_roles": [
            x["id"] for x in pilot["roles"]
            if x["conditional_remaining"] > x["pilot_sample_quantity"]
        ],
        "historical_candidate_comparisons": copy.deepcopy(
            pilot["historical_candidate_comparisons"]
        ),
        "items": items,
    }



def _canonical_listing_url(raw: object) -> tuple[str, str, int, str] | None:
    """Normalize a strict http(s) listing URL without userinfo, query, fragment or backslash."""
    if not isinstance(raw, str) or "\\" in raw:
        return None
    try:
        parts = urlsplit(raw.strip())
    except ValueError:
        return None
    if (parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment):
        return None
    default_port = 443 if parts.scheme.lower() == "https" else 80
    try:
        port = parts.port
    except ValueError:
        return None
    effective_port = default_port if port is None else port
    path = parts.path.rstrip("/") or "/"
    return (parts.scheme.lower(), parts.hostname.lower(), effective_port, path)


def pilot_landed_cost(
    report: dict,
    evidence: dict,
    *,
    root: Path,
    plan_path: Path,
    pilot_sample_products: dict,
    package_source_identities: dict,
    first_robot_projection_fn: Callable[[dict], dict],
    prior_payment_missing_fn: Callable[[dict, dict], bool],
) -> dict:
    """Price ALL exact pilot samples, not the separate ToF evaluation scope.

    This quote worksheet never grants permission to buy, move or charge a
    complete robot. Its current stock/price evidence and seller charges are
    required before displaying a payable total. Sample ownership remains
    controlled by the canonical plan and cannot be inferred from a receipt.
    """
    cart = pilot_supplier_cart(
        report,
        root=root,
        plan_path=plan_path,
        pilot_sample_products=pilot_sample_products,
        package_source_identities=package_source_identities,
        first_robot_projection_fn=first_robot_projection_fn,
    )
    items = {"pilot:" + item["id"]: item for item in cart["items"]}
    required = {key: item["quantity"] for key, item in items.items()}
    categories = {
        key: ("dock" if item["id"] in DOCK_COST_ROLES else "robot")
        for key, item in items.items()
    }
    claimed = evidence.get("pilot_costs", {}) if isinstance(evidence, dict) else {}
    claimed = claimed if isinstance(claimed, dict) else {}
    # Use the accountant's CURRENT first-unit quote freshness and PROTOTYPE_CAP_CENTS ($300)
    # policy, but report this as a distinct subset of sample roles.
    inputs = {**claimed, "scope": "first_robot"}
    cost = account_landed_cost(
        inputs, required, categories, expected_scope="first_robot",
    )
    cost["scope"] = "pilot_samples"
    cost["exact_sample_skus"] = len(items)
    cost["sample_component_quantity"] = cart["component_quantity"]
    cost["unquoted_pilot_bench_requirements"] = [
        {
            "sku": item["sku"],
            "sample_quantity": item["quantity"],
            **item["pilot_scope_requirements"],
        }
        for item in items.values()
        if item["pilot_scope_requirements"]
    ]
    cost["full_first_robot_purchase_approved"] = False
    cost["motor_or_lithium_charge_authorized"] = False
    problems = []
    today = date.today()
    if claimed.get("scope") != "pilot_samples":
        problems.append("Missing distinct pilot_samples quote scope")
    lines = claimed.get("lines")
    if not isinstance(lines, list) or len(lines) != len(items):
        problems.append("Every exact pilot sample SKU requires its own quote line")
    else:
        seen = set()
        for item in lines:
            if not isinstance(item, dict):
                problems.append("Pilot sample quote must be an object")
                continue
            role = item.get("role_key")
            selected = items.get(role) if isinstance(role, str) else None
            if selected is None or role in seen:
                problems.append("Unselected or duplicate pilot sample role")
                continue
            seen.add(role)
            stock_url = item.get("stock_evidence_url")
            stock_key = _canonical_listing_url(stock_url)
            expected_key = _canonical_listing_url(selected["product_url"])
            if (item.get("sku") != selected["sku"]
                    or item.get("seller") != selected["checkout_seller_candidate"]
                    or stock_key is None
                    or stock_key != expected_key):
                problems.append("Pilot quoted SKU, seller or stock source differs "
                                "from the selected sample: " + role)
            claimed_units = item.get("units_per_package")
            expected_units = selected["units_per_package"]
            if type(claimed_units) is not int or claimed_units < 1:
                problems.append(
                    "Pilot quoted units_per_package must be a positive integer: " + role
                )
            elif expected_units is not None and claimed_units != expected_units:
                variant_review = item.get("pack_variant_review")
                reviewed_on = (
                    variant_review.get("reviewed_on")
                    if isinstance(variant_review, dict) else None
                )
                valid_date = False
                if isinstance(reviewed_on, str):
                    try:
                        parsed_date = date.fromisoformat(reviewed_on)
                        valid_date = (
                            parsed_date.isoformat() == reviewed_on
                            and parsed_date <= today
                        )
                    except ValueError:
                        valid_date = False
                if not (
                    isinstance(variant_review, dict)
                    and variant_review.get("reviewed") is True
                    and isinstance(variant_review.get("reviewer"), str)
                    and bool(variant_review["reviewer"].strip())
                    and valid_date
                    and variant_review.get("units_per_package") == claimed_units
                    and _evidence_https_url(variant_review.get("evidence_url"))
                ):
                    problems.append(
                        "Pilot quoted units_per_package differs from selected listing "
                        "without reviewed pack variant evidence: " + role
                    )
        if seen != set(items):
            problems.append("Not every exact pilot sample has a matching quote")
    # Remaining quantities already account for user-reported stock at the
    # generator boundary. Do not deduct it again without a signed inspection.
    if claimed.get("inventory") or claimed.get("paid_in_flight"):
        problems.append("Pilot quote cannot deduct unverified inventory or incoming units")
    # Pilot samples belong to the same $300 first-unit budget. Reuse the
    # known-payment check instead of erasing the confirmed Sense purchase
    # when a pilot quote falsely declares an empty paid-order register.
    try:
        baseline = _documented_prior_spend_baseline(plan_path=plan_path)
        cost["documented_prior_paid_minimum_cents"] = baseline["known_paid_cents"]
        if prior_payment_missing_fn(
            cost, {"costs": claimed}
        ):
            problems.append(
                "Pilot quote omits the confirmed Sense payment or "
                "robot:xiao_sense paid allocation"
            )
            # An invalid prior-order register cannot override the paid floor.
            cost["prior_paid_orders_cents"] = None
    except (OSError, ValueError, TypeError):
        problems.append("Pilot quote cannot reconcile confirmed Sense payment")
        cost["prior_paid_orders_cents"] = None
    if problems:
        cost["errors"].extend(problems)
        cost["calculation_complete_not_physical_approval"] = False
        for field in (
            "payable_now_cents", "prototype_cumulative_cents",
            "remaining_under_cap_cents", "allocated_landed_subtotals_cents",
        ):
            cost[field] = None
        cost["seller_payable_cents"] = {}
        cost["within_prototype_cap"] = False
    return cost
