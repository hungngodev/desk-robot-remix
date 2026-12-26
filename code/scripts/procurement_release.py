"""Generate the five-robot order quantities and FAIL CLOSED on purchase readiness.

This checks documented evidence, not real electrical safety. A supplier URL, test
stub or green unit test is not a physical assembly receipt. The release signer
must independently inspect the original measurements before ordering.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import sys
from collections.abc import Iterable
from datetime import date
from pathlib import Path

from _procurement_gates import (
    POWER_CHILDREN,
    POWER_KIT_MODES,
    POWER_PARENT_ROLE,
    _purchase_rows,
    complete_power_kit_binding_failures,
    complete_power_kit_contents,
    invalidate_incomplete_full_scope,
    invalidate_incomplete_power_quote,
    invalidate_incomplete_quote,
    power_cost_requirements,
    quoted_carrier_matches_signed_role,
)
from _procurement_gates import (
    _evaluation_identity_assessment as _eval_identity_assessment,
)
from _procurement_gates import (
    attach_verified_checkout_evidence as _attach_verified_checkout_evidence,
)
from _procurement_gates import (
    cost_quote as _cost_quote,
)
from _procurement_gates import (
    cost_requirements as _cost_requirements,
)
from _procurement_gates import (
    linked_parent_checkout_failures as _linked_parent_checkout_failures,
)
from _procurement_gates import (
    selected_linked_cost_roles as _selected_linked_cost_roles,
)
from _procurement_gates import (
    stock_carrier_failures as _stock_carrier_failures,
)
from _procurement_markdown import (
    _checkout_money,
    _power_reference_summary,
    _render_mux_pilot_summary,
    _reviewed_pack_surplus_summary,
    _verified_checkout_quote,
    _verified_checkout_summary,
    cost_quote_markdown,
    render_first_robot_order_review,
)
from _procurement_markdown import (
    render_csv as _render_csv,
)
from _procurement_markdown import (
    render_first_robot_markdown as _render_first_robot_markdown,
)
from _procurement_markdown import (
    render_first_robot_pilot_samples as _render_first_robot_pilot_samples,
)
from _procurement_markdown import (
    render_markdown as _render_markdown,
)
from _procurement_markdown import (
    render_pilot_supplier_cart as _render_pilot_supplier_cart,
)
from _procurement_pricing import (
    _PILOT_CANONICAL_IDENTITIES,
    _PILOT_STOREFRONT_BY_HOST,
    DOCK_COST_ROLES,
    HISTORICAL_EVALUATION_COMPARISON_SKUS,
    PILOT_BENCH_SCOPE_REQUIREMENTS,
    PILOT_HISTORICAL_CANDIDATE_COMPARISONS,
    PILOT_IDENTIFIED_BRANDS,
    PILOT_PHYSICAL_SELECTION_HOLDS,
    PILOT_SUPPLIER_QUOTE_HOLDS,
    _active_actuator_reset_bias,
    _canonical_listing_url,
    _count,
    _evidence_https_url,
    _finite_json_float,
    _historical_usd_cents,
    _optional_cents,
    _order_listing_package_projection,
    _order_review_metadata,
    _order_review_source,
    _package_quantities,
    _pilot_budget_summary,
    _pilot_canonical_identity_matches,
    _pilot_checkout_seller_candidate,
    _pilot_package_index,
    _reject_json_constant,
    _subcomponent_complete,
    _summarize_required_subcomponents,
    _unique_json_object,
    resolve_encoder_magnet_positions,
)
from _procurement_pricing import (
    _documented_prior_spend_baseline as _documented_prior_spend_baseline_impl,
)
from _procurement_pricing import (
    _historical_pilot_budget as _historical_pilot_budget_impl,
)
from _procurement_pricing import (
    _pilot_package_projection as _pilot_package_projection_impl,
)
from _procurement_pricing import (
    _read_prior_paid_ledger as _read_prior_paid_ledger_impl,
)
from _procurement_pricing import (
    first_robot_order_review as _first_robot_order_review,
)
from _procurement_pricing import (
    first_robot_pilot_samples as _first_robot_pilot_samples,
)
from _procurement_pricing import (
    pilot_landed_cost as _pilot_landed_cost,
)
from _procurement_pricing import (
    pilot_supplier_cart as _pilot_supplier_cart,
)
from landed_cost import PROTOTYPE_CAP_CENTS, account_landed_cost, cents
from procurement_policy import adafruit_new_hardware as _ad_fruit_new_hardware
from procurement_policy import selected_sensor_identity_matches

__all__ = [
    "ALL_PET_PER_ROBOT",
    "CONDITIONAL_ROOM_PER_STATION",
    "DC_COST_ROLES",
    "DOCK_COST_ROLES",
    "DOCK_LINKED_COST_ROLES",
    "DOCK_POWER_CORD_ACCESSORIES",
    "FIRST_ROBOT_ROOM_GATE",
    "FIXED_SOURCE_SKUS",
    "FLEET_ONLY_SYSTEM_GATES",
    "FLEET_ROOM_GATE",
    "HISTORICAL_EVALUATION_COMPARISON_SKUS",
    "PART_GATES",
    "PILOT_BENCH_SCOPE_REQUIREMENTS",
    "PILOT_HISTORICAL_CANDIDATE_COMPARISONS",
    "PILOT_IDENTIFIED_BRANDS",
    "PILOT_PHYSICAL_SELECTION_HOLDS",
    "PILOT_SAMPLE_PRODUCTS",
    "PILOT_SUPPLIER_QUOTE_HOLDS",
    "PLAN",
    "POWER_CHILDREN",
    "POWER_KIT_MODES",
    "POWER_PARENT_ROLE",
    "PRIOR_SPEND_REVIEW_SCOPE",
    "PROFILE_GATED_PET_PER_ROBOT",
    "PROTOTYPE_CAP_CENTS",
    "REQUIRED_PET_PER_ROBOT",
    "REQUIRED_ROOM_PER_STATION",
    "RGB_HAPTIC_COMBINED_GATE",
    "RGB_PAIRED_ROLES",
    "ROOT",
    "SOURCE_REFERENCES",
    "SUPPLEMENTAL_DECISIONS",
    "SYSTEM_GATES",
    "account_landed_cost",
    "_KNOWN_MULTIPACK_LISTING_IDENTITIES",
    "_KNOWN_MULTIPACK_LISTING_URLS",
    "_PILOT_CANONICAL_IDENTITIES",
    "_PILOT_PACKAGE_SOURCE_IDENTITIES",
    "_PILOT_STOREFRONT_BY_HOST",
    "_active_actuator_reset_bias",
    "_canonical_listing_url",
    "_checkout_money",
    "_confirmed_first_unit_prior_payment_missing",
    "_count",
    "_documented_prior_spend_baseline",
    "_evaluation_identity_assessment",
    "_evidence_https_url",
    "_finite_json_float",
    "_first_unit_paid_history_review_missing",
    "_historical_pilot_budget",
    "_historical_usd_cents",
    "_load_cli_json",
    "_optional_cents",
    "_order_listing_package_projection",
    "_order_review_metadata",
    "_order_review_source",
    "_package_quantities",
    "_pilot_budget_summary",
    "_pilot_canonical_identity_matches",
    "_pilot_checkout_seller_candidate",
    "_pilot_package_projection",
    "_power_reference_summary",
    "_purchase_rows",
    "_read_prior_paid_ledger",
    "_reject_json_constant",
    "_render_mux_pilot_summary",
    "_reviewed_pack_surplus_summary",
    "_subcomponent_complete",
    "_summarize_required_subcomponents",
    "_unique_json_object",
    "_verified_checkout_quote",
    "_verified_checkout_summary",
    "attach_verified_checkout_evidence",
    "complete_power_kit_binding_failures",
    "complete_power_kit_contents",
    "conditional_station_decision_ids",
    "cost_quote",
    "cost_quote_markdown",
    "cost_requirements",
    "first_robot_order_review",
    "first_robot_pilot_samples",
    "first_robot_projection",
    "first_robot_room_receipt_gate",
    "generate",
    "invalidate_incomplete_full_scope",
    "invalidate_incomplete_power_quote",
    "invalidate_incomplete_quote",
    "linked_parent_checkout_failures",
    "main",
    "pilot_landed_cost",
    "pilot_supplier_cart",
    "power_cost_requirements",
    "public_purchase_view",
    "quoted_carrier_matches_signed_role",
    "render_csv",
    "render_first_robot_markdown",
    "render_first_robot_order_review",
    "render_first_robot_pilot_samples",
    "render_markdown",
    "render_pilot_supplier_cart",
    "resolve_encoder_magnet_positions",
    "selected_linked_cost_roles",
    "stock_carrier_failures",
]

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / "docs/hardware/full-feature-plan.json"

# A vendor-specific reference is not necessarily a final production carrier.
SOURCE_REFERENCES = {
    "cliff_obstacle": ("TENSTAR ROBOT", "CJVL53L0XV2", "https://www.aliexpress.com/item/1005008660297436.html"),
    "i2c_mux": ("Generic", "TCA9548A", "https://www.ti.com/product/TCA9548A"),
    "mcp23017": ("Generic", "MCP23017", "https://www.microchip.com/en-us/product/MCP23017"),
    "amp": ("Generic", "MAX98357A", "https://www.analog.com/en/products/max98357a.html"),
    "speaker": ("Challenge Electronics", "CS20-02P110-04-1X", "https://www.digikey.com/en/products/detail/challenge-electronics/CS20-02P110-04-1X/30407069"),
}

# Never accept merely chip-compatible replacements for these exact carrier
# choices in a fully signed cart. A substitution needs a reviewed BOM edit.
FIXED_SOURCE_SKUS = {
    "cliff_obstacle": ("TENSTAR ROBOT", "CJVL53L0XV2"),
    "speaker": ("Challenge Electronics", "CS20-02P110-04-1X"),
}

# Each gate must carry a real, operator-reviewed evidence receipt, not a bool.
SYSTEM_GATES = (
    "commercial_mechanical_license", "fitted_assembly_and_print",
    "loaded_drive_and_stopping",
    "hardware_motor_driver_fails_low_after_cpu_stall",
    "four_cliff_sensor_surface_trials",
    "cliff_sensor_mount_height_and_stopping_geometry",
    # Forward-only geometry cannot protect the side sweep on a pivot.
    "four_floor_sensor_reverse_pivot_arc_sweep",
    # TI TCA9548A fast-mode RC is a COMBINED upstream+selected branch
    # electrical problem, not something each breakout can approve alone.
    "sixteen_mux_channel_400khz_pullups_rise_and_sink_trials",
    "full_power_load_and_faults",
    "xiao_usb_backfeed_diode_and_servo_brownout_trial",
    "protected_1s_charger_and_dock_contacts",
    "signed_pack_current_three_new_samples_and_chg_mismatch_trial",
    "charger_out_full_voltage_range_to_fixed_5v_rail_physical_trial",
    "real_dual_ir_terminal_docking", "lift_and_grip_calibration",
    "sense_speaker_mic_double_talk", "five_robot_integration",
    "room_pod_usb_serial_and_five_pet_observers",
    # Both are requested physical features, not merely reserved BOM slots.
    # Existing optional RGB/haptic source and disabled room soil firmware
    # must not quietly count as a finished five-pet purchase.
    "rgb_and_haptic_real_device_effects_and_power",
    # A12 is a first-unit acceptance decision, not a fleet-only trial.
    "first_robot_a12_sound_lighting_acceptance",
    # The MCP23017 can hold GPIOB2 high across an I2C stall. A documented
    # one-shot circuit is NOT proof until the real motor is seen to shut off.
    "haptic_hc123_one_shot_stuck_i2c_and_motor_thermal_trial",
    "room_soil_probe_enabled_and_calibrated",
    "source_builds_and_tests",
    "battery_pack_ntc_to_charger_ts_thermal_fault_trial",
    "battery_pack_actual_length_and_enclosure_clearance",
    "amplifier_speaker_power_limit_and_thermal_trial",
    "dock_contacts_recess_reverse_polarity_and_current_limit",
    "fuel_gauge_single_owner_and_telemetry_contract",
    "user_approved_costed_exact_carrier_bill_of_materials",
    "source_first_upstream_reuse_and_license_audit",
)
# Qualify one complete first robot BEFORE the other four exist. Only these
# two gates specifically need the later five-robot acoustic/observer fleet.
# Every electrical, physical, source, cost and part gate still applies to
# the first robot, and the full fleet retains the unchanged SYSTEM_GATES.
FLEET_ONLY_SYSTEM_GATES = frozenset({
    "five_robot_integration",
    "room_pod_usb_serial_and_five_pet_observers",
})
FIRST_ROBOT_ROOM_GATE = "room_pod_usb_serial_and_first_pet_observer"
FLEET_ROOM_GATE = "room_pod_usb_serial_and_five_pet_observers"


def first_robot_room_receipt_gate(system: dict) -> str:
    """Prefer an explicit first-unit claim; otherwise use stronger fleet evidence."""
    if FIRST_ROBOT_ROOM_GATE not in system and FLEET_ROOM_GATE in system:
        return FLEET_ROOM_GATE
    return FIRST_ROBOT_ROOM_GATE


PART_GATES = (
    "exact_carrier_schematic", "measured_3v3_bus_and_pullups",
    "power_load_record", "firmware_and_source_reference",
    "mechanical_fit_receipt", "functional_or_fault_trial",
    "alternative_comparison",
    "verified_landed_unit_price",
    "received_quantity_revision_and_owned_stock_inspection",
)


# Frozen minimum scope for the user-selected full feature build. A plan edit
# cannot silently remove a robot feature or reduce its quantity and then
# release an otherwise fully signed purchasing ledger. Revising these minima
# is a separate reviewed architecture decision, not a cart optimization.
REQUIRED_PET_PER_ROBOT = {
    "xiao_sense": 1,
    "wroom": 1,
    "oled": 1,
    "stepper": 2,
    "uln2003": 2,
    "mg90s": 2,
    "imu": 1,
    "head_touch": 1,
    "max30102": 1,
    "cliff_obstacle": 8,
    "i2c_mux": 2,
    "amp": 1,
    "speaker": 1,
    "cap1188": 1,
    "touch_electrodes": 1,
    "apds9960": 1,
    "fsr": 2,
    "ads1115": 1,
    "rgb": 1,
    "logic_level": 1,
    "as5600": 3,
    "encoder_magnets": 3,
    "ina226": 1,
    "max17048": 1,
    "cap_power": 1,
    "sensor_3v3": 1,
    "switch_power": 1,
    "bumper": 2,
    "reed": 1,
    "bmp280": 1,
    "sht41": 1,
    "pn532": 1,
    "mcp23017": 1,
    "haptic_motor": 1,
    "haptic_driver": 1,
    "dock_ir_receivers": 2,
    "dock_ir_beacon_controller": 1,
    "dock_ir_emitter_channels": 2,
    "dock_contacts": 1,
    "dock_fixture": 1,
    "assembly": 1,
}
PROFILE_GATED_PET_PER_ROBOT = {
    "pir": ("esp32_full_interaction_lab", "DESK_ROBOT_ENABLE_PIR=1"),
}
ALL_PET_PER_ROBOT = REQUIRED_PET_PER_ROBOT | {
    ident: 1 for ident in PROFILE_GATED_PET_PER_ROBOT
}
RGB_PAIRED_ROLES = frozenset({"rgb", "logic_level"})
HAPTIC_ONLY_GATE = "haptic_real_device_effects_and_power"
RGB_HAPTIC_COMBINED_GATE = "rgb_and_haptic_real_device_effects_and_power"
DOCK_POWER_CORD_ACCESSORIES = ("dock_c13_mains_cord", "dock_p1j_dc_harness")
REQUIRED_ROOM_PER_STATION = {
    "scd40": 1,
    "bme688": 1,
    "ld2410c": 1,
    "room_controller": 1,
}
CONDITIONAL_ROOM_PER_STATION = {
    # Visible current options, not default first-unit or fleet purchases.
    "amg8833": 1,
    "soil_probe": 1,
    "nfc_game_props": 10,
}

# Fourteen linked assembly parts or alternatives from the detailed purchasing
# register. The main 49 roles do not authorize an unreviewed charger, motor,
# dock contact driver, pack or station subpart. These are NOT 14 more automatic
# purchases; each needs a human reviewed selection, reuse or rejection receipt.
SUPPLEMENTAL_DECISIONS = {
    "n20_motor_candidate": ("stepper", 10),
    "drv8833_driver_candidate": ("uln2003", 5),
    "bq24075_charger_candidate": ("cap_power", 5),
    "boost_5v_candidate": ("cap_power", 5),
    "protected_ntc_pack": ("cap_power", 5),
    "dock_5v_adapter": ("dock_fixture", 5),
    "dock_ir_transistor_channels": ("dock_ir_emitter_channels", 10),
    "shared_room_controller": ("room_controller", 1),
    "room_scd40": ("scd40", 1),
    "room_bme688": ("bme688", 1),
    "room_ld2410c": ("ld2410c", 1),
    "room_amg8833": ("amg8833", 1),
    "room_soil_probe": ("soil_probe", 1),
    "room_nfc_game_tokens": ("nfc_game_props", 10),
}



def conditional_station_decision_ids(parent_ids: Iterable[str]) -> frozenset[str]:
    """Resolve only canonical conditional station parents to linked decision IDs."""
    parents = set(parent_ids).intersection(CONDITIONAL_ROOM_PER_STATION)
    return frozenset(
        ident for ident, (parent, _) in SUPPLEMENTAL_DECISIONS.items()
        if parent in parents
    )




def _receipt(obj: object) -> bool:
    # Explicitly reject True, fake booleans, empty strings and unqualified labels.
    return (isinstance(obj, dict)
            and obj.get("result") == "pass"
            and isinstance(obj.get("evidence_url"), str)
            and _evidence_https_url(obj["evidence_url"])
            and isinstance(obj.get("tested_on"), str)
            and bool(obj["tested_on"].strip())
            and isinstance(obj.get("reviewer"), str)
            and bool(obj["reviewer"].strip()))


def _selected_carrier(part_evidence: object) -> dict | None:
    """Preserve the exact reviewed carrier identity in builder projections."""
    if not isinstance(part_evidence, dict):
        return None
    fields = {}
    for key in ("vendor", "sku", "pcb_revision"):
        value = part_evidence.get(key)
        if not isinstance(value, str) or not value.strip():
            return None
        fields[key] = value.strip()
    product_url = part_evidence.get("product_url")
    if isinstance(product_url, str) and _evidence_https_url(product_url):
        fields["product_url"] = product_url
    return fields


def _unexpected_or_excess_roles(selected: dict, expected: dict, scope: str) -> list[str]:
    """Identify phantom roles and extra installed units, not spare inventory."""
    return [
        f"{scope}:{ident}"
        for ident, quantity in selected.items()
        if ident not in expected or quantity > expected[ident]
    ]


def _resolve_rgb_disposition(system_evidence: dict) -> tuple[bool, bool]:
    """Return (rgb_enabled, valid) for canonical paired rgb + logic_level scope."""
    raw = system_evidence.get("rgb_feature_disposition")
    if raw is None:
        return True, True
    if not isinstance(raw, dict):
        return True, False
    enabled = raw.get("enabled")
    if type(enabled) is not bool:
        return True, False
    if enabled:
        return True, True
    excluded = raw.get("excluded_roles")
    if excluded is not None and (
        not isinstance(excluded, list)
        or set(excluded) != RGB_PAIRED_ROLES
        or len(excluded) != len(RGB_PAIRED_ROLES)
    ):
        return True, False
    if raw.get("reviewed") is not True or not _receipt(raw.get("receipt")):
        return True, False
    return False, True


def generate(
    plan: dict,
    evidence: dict | None = None,
    *,
    firmware_profile: str | None = None,
) -> dict:
    """Produce all design quantities, distinguish reported stock from proof."""
    if not isinstance(plan, dict):
        raise ValueError("Missing hardware plan")
    fleet = _count(plan.get("target_robots"), "target_robots")
    if fleet != 5:
        raise ValueError("This procurement is defined for exactly five robots")
    items = plan.get("parts")
    if not isinstance(items, list) or not items:
        raise ValueError("Missing part ledger")
    evidence = evidence if isinstance(evidence, dict) else {}
    approvals = evidence.get("parts", {})
    if not isinstance(approvals, dict):
        raise ValueError("Invalid parts evidence")
    system_evidence = evidence.get("system", {})
    if not isinstance(system_evidence, dict):
        raise ValueError("Invalid system evidence")
    evidence_profile = system_evidence.get("firmware_profile")
    if evidence_profile is not None and (
        not isinstance(evidence_profile, str) or not evidence_profile.strip()
    ):
        raise ValueError("Invalid firmware_profile in system evidence")
    if firmware_profile is not None and (
        not isinstance(firmware_profile, str) or not firmware_profile.strip()
    ):
        raise ValueError("Invalid firmware_profile")
    if (
        firmware_profile is not None
        and evidence_profile is not None
        and firmware_profile != evidence_profile
    ):
        raise ValueError("Conflicting firmware_profile values")
    active_profile = firmware_profile or evidence_profile or "esp32_full"
    pir_profile_enabled = active_profile == "esp32_full_interaction_lab"
    rgb_enabled, rgb_disposition_valid = _resolve_rgb_disposition(system_evidence)
    rows = []
    seen = set()
    for part in items:
        if not isinstance(part, dict) or not isinstance(part.get("id"), str):
            raise ValueError("Part without stable ID")
        ident = part["id"]
        # The user explicitly selected inexpensive VL53L0X for desk ranging.
        # Reject premium substitutions before an agent can generate a cart.
        if ident == "cliff_obstacle" and (
            not isinstance(part.get("name"), str) or "VL53L0X" not in part["name"]
        ):
            raise ValueError("Cliff sensor must be the approved low-cost VL53L0X")
        if ident in seen:
            raise ValueError(f"Duplicate part ID: {ident}")
        seen.add(ident)
        if part.get("group") != "pet":
            raise ValueError(f"Unexpected scope for {ident}")
        per = _count(part.get("per_robot"), f"{ident}.per_robot")
        owned = _count(part.get("reported_owned_total"), f"{ident}.reported_owned_total")
        estimated = _count(part.get("estimated_owned_total", 0), f"{ident}.estimated_owned_total")
        ordered = _count(
            part.get("ordered_unreceived_total", 0),
            f"{ident}.ordered_unreceived_total",
        )
        needed = _count(fleet * per, f"{ident}.fleet_total")
        # Reported ownership is not physical stock verification. An ordered
        # head is explicitly NOT counted as a delivered/accepted board.
        if owned + estimated + ordered > needed:
            raise ValueError(f"Reported stock exceeds total design slots: {ident}")
        ev = approvals.get(ident, {})
        if not isinstance(ev, dict):
            raise ValueError(f"Invalid part evidence: {ident}")
        missing = [name for name in PART_GATES if not _receipt(ev.get(name))]
        selected_carrier = _selected_carrier(ev)
        if selected_carrier is None:
            missing.insert(0, "exact_vendor_sku_and_pcb_revision")
        if (_ad_fruit_new_hardware(ev, needed - owned)
                or _ad_fruit_new_hardware(part, needed - owned)):
            missing.append("no_new_adafruit_hardware")
        if not selected_sensor_identity_matches(ident, part.get("name"), ev):
            missing.append("unapproved_selected_sensor_identity")
        chosen = FIXED_SOURCE_SKUS.get(ident)
        if chosen is not None and (
                ev.get("vendor"), ev.get("sku")) != chosen:
            missing.append("exact_frozen_vendor_and_sku_mismatch")
        vendor = SOURCE_REFERENCES.get(ident)
        profile_gated_off = (
            ident in PROFILE_GATED_PET_PER_ROBOT and not pir_profile_enabled
        )
        rgb_disabled_off = ident in RGB_PAIRED_ROLES and not rgb_enabled
        if profile_gated_off:
            decision = "profile_gated_requires_esp32_full_interaction_lab"
        elif rgb_disabled_off:
            decision = "disabled_paired_rgb_not_ordered"
        else:
            decision = part.get("shopping_decision", "hold_until_qualified")
        rows.append({
            "id": ident, "name": part.get("name"), "per_robot": per,
            "fleet_total": needed, "reported_owned_not_verified": owned,
            "estimated_owned_not_verified": estimated,
            "ordered_unreceived_not_verified": ordered,
            "remaining_if_reported_stock_works": (
                0 if (profile_gated_off or rgb_disabled_off)
                else max(needed - owned - estimated - ordered, 0)
            ),
            "shopping_decision": decision,
            "notes": part.get("notes", ""),
            "selected_carrier": selected_carrier,
            "reference_only": ({"vendor": vendor[0], "sku": vendor[1],
                                "url": vendor[2]} if vendor else None),
            "feature_profile_gate": (
                copy.deepcopy(part["feature_profile_gate"])
                if isinstance(part.get("feature_profile_gate"), dict) else None
            ),
            "excluded_from_order_as_profile_gated": profile_gated_off,
            "excluded_from_order_as_disabled_rgb": rgb_disabled_off,
            "approved_for_fleet_purchase": (
                False if (profile_gated_off or rgb_disabled_off) else not missing
            ),
            "missing_part_evidence": missing,
        })
    required = set(seen)
    if set(approvals) - required:
        raise ValueError("Evidence refers to nonexistent part IDs")
    missing_system = [g for g in SYSTEM_GATES if not _receipt(system_evidence.get(g))]
    if not rgb_disposition_valid:
        missing_system.append("invalid_rgb_feature_disposition")
    if not rgb_enabled:
        missing_system = [
            g for g in missing_system if g != RGB_HAPTIC_COMBINED_GATE
        ]
        if not _receipt(system_evidence.get(HAPTIC_ONLY_GATE)):
            missing_system.append(HAPTIC_ONLY_GATE)
    # Reject fake boolean, negative, float or text trial counts. A truthy
    # value is not evidence that a physical prototype was actually tested.
    trials = plan.get("physical_trial_count", 0)
    if (type(trials) is not int or trials < 1
            or plan.get("qualified_assumptions") is not True
            or plan.get("prices_complete") is not True):
        missing_system.append("plan_unqualified_or_price_incomplete")
    pod = plan.get("room_pod", {})
    if not isinstance(pod, dict) or not isinstance(pod.get("modules"), list):
        raise ValueError("Missing shared room station inventory")
    power = pod.get("power_reference")
    if not isinstance(power, dict):
        raise ValueError("Missing shared room station power reference")
    powered_roles = {
        "room_controller", "scd40", "bme688", "amg8833",
        "ld2410c", "soil_probe",
    }
    for role in powered_roles:
        entry = power.get(role)
        if not isinstance(entry, dict):
            raise ValueError("Missing room station power role: " + role)
        qualified_fields = [
            value for key, value in entry.items()
            if key.endswith("_qualified")
        ]
        if not qualified_fields or any(type(value) is not bool
                                       for value in qualified_fields):
            raise ValueError(
                "Room station power qualification flag missing: " + role
            )
    references = power.get("references")
    if (not isinstance(references, list) or not references
            or any(not isinstance(url, str) or not _evidence_https_url(url)
                   for url in references)):
        raise ValueError("Room station power references must be HTTPS sources")
    # The shared station is part of the FULL product. Previously it was
    # always printed as "not_proven" yet was ignored by order_released.
    # That bug could approve a five-robot order with no qualified room pod.
    room_evidence = evidence.get("room_pod", {})
    if not isinstance(room_evidence, dict):
        raise ValueError("Invalid shared station evidence")
    room, room_ids = [], set()
    for module in pod["modules"]:
        ident = module.get("id") if isinstance(module, dict) else None
        if not isinstance(ident, str) or not ident or ident in room_ids:
            raise ValueError("Missing or duplicate shared station part ID")
        room_ids.add(ident)
        qty = _count(module.get("quantity_per_room"), ident + ".quantity_per_room")
        owned = _count(module.get("reported_owned_total", 0),
                       ident + ".reported_owned_total")
        estimated = _count(module.get("estimated_owned_total", 0),
                           ident + ".estimated_owned_total")
        ordered = _count(module.get("ordered_unreceived_total", 0),
                         ident + ".ordered_unreceived_total")
        if owned + estimated + ordered > qty:
            raise ValueError("Room station stock exceeds design slots")
        ev = room_evidence.get(ident, {})
        if not isinstance(ev, dict):
            raise ValueError(f"Invalid shared station evidence: {ident}")
        status = module.get("purchase_status", "required")
        if ident in CONDITIONAL_ROOM_PER_STATION:
            if status not in ("conditional_optional", "selected_optional"):
                raise ValueError(
                    "Conditional room role must declare current status: " + ident
                )
        elif status != "required":
            raise ValueError("Required room role cannot become optional: " + ident)
        optional_not_selected = (
            ident in CONDITIONAL_ROOM_PER_STATION
            and status == "conditional_optional"
        )
        missing = [name for name in PART_GATES if not _receipt(ev.get(name))]
        # Deferral requires no new receipts, but an explicitly supplied
        # historical claim still enters the immutable receipt verifier.
        if optional_not_selected and ident in room_evidence and missing:
            missing_system.append("invalid_deferred_room_receipts:" + ident)
        selected_carrier = _selected_carrier(ev)
        if selected_carrier is None:
            missing.insert(0, "exact_vendor_sku_and_pcb_revision")
        remaining = qty - owned - estimated - ordered
        # Unreceived and estimated boards are not already-owned exceptions.
        if (_ad_fruit_new_hardware(ev, qty - owned)
                or _ad_fruit_new_hardware(module, qty - owned)):
            missing.append("no_new_adafruit_hardware")
        room.append({"id": ident, "name": module.get("name"),
                     "shared_total": qty, "per_robot": 0,
                     "reported_owned_not_verified": owned,
                     "estimated_owned_not_verified": estimated,
                     "ordered_unreceived_not_verified": ordered,
                     "remaining_if_reported_stock_works":
                         0 if optional_not_selected else remaining,
                     "notes": module.get("location", ""),
                     "shopping_decision": (
                         "conditional_optional_not_selected"
                         if optional_not_selected else "hold_until_qualified"
                     ),
                     "selected_carrier": selected_carrier,
                     "power_reference": copy.deepcopy(power.get(ident)),
                     "reference_only": None,
                     "excluded_from_order_as_optional": optional_not_selected,
                     "effective_selected_fleet_total":
                         0 if optional_not_selected else qty,
                     "approved_for_fleet_purchase":
                         False if optional_not_selected else not missing,
                     "missing_part_evidence": missing})
    if set(room_evidence) - room_ids:
        raise ValueError("Evidence refers to nonexistent shared station part IDs")
    # A role ID and quantity are not proof that its actual controller remains
    # the already integrated hardware. Older research proposals swap the
    # XIAO Sense and WROOM for generic S3CAM/C3 boards, which have different
    # camera buses, GPIO budgets, safety ownership and wiring. That would
    # invalidate firmware/print acceptance even when all abstract role IDs
    # and inventory totals still appear unchanged. An architecture change
    # requires a separately reviewed plan and code revision, never a silent
    # purchase approval from this frozen five-pet source.
    named = {row["id"]: row.get("name") for row in rows}
    architecture = plan.get("architecture")
    # Require the exact frozen identities, not a substring an incompatible
    # candidate can append to pass. Free-form "XIAO ... + generic C3" labels
    # and unreviewed hybrid pinout proposals do not qualify a sourced board.
    canonical_owners = (
        architecture == (
            "Mac owner for fleet/memory/AI; XIAO ESP32S3 Sense for camera, "
            "microphone, display, speaker and facial response; WROOM32 local "
            "actuator/safety controller; two isolated I2C multiplexers and "
            "reusable plug-in sensor harness."
        )
        and named.get("xiao_sense") == "XIAO ESP32S3 Sense camera + microphone"
        and named.get("wroom") == "ESP32 WROOM32 development board"
    )
    if not canonical_owners:
        missing_system.append("unqualified_xiao_sense_wroom_architecture_substitution")
    selected_pet = {row["id"]: row["per_robot"] for row in rows}
    selected_room = {row["id"]: row["shared_total"] for row in room}
    required_pet_active = dict(REQUIRED_PET_PER_ROBOT)
    if pir_profile_enabled:
        required_pet_active["pir"] = 1
    if not rgb_enabled:
        for ident in RGB_PAIRED_ROLES:
            required_pet_active.pop(ident, None)
    reduced = [
        "pet:" + ident for ident, minimum in required_pet_active.items()
        if selected_pet.get(ident, -1) < minimum
    ] + [
        "room:" + ident for ident, minimum in REQUIRED_ROOM_PER_STATION.items()
        if selected_room.get(ident, -1) < minimum
    ]
    if reduced:
        missing_system.append("missing_or_reduced_full_feature_roles: " +
                              ", ".join(reduced))
    conditional_drift = [
        "room:" + ident
        for ident, minimum in CONDITIONAL_ROOM_PER_STATION.items()
        if selected_room.get(ident, -1) < minimum
    ]
    if conditional_drift:
        missing_system.append(
            "missing_or_reduced_conditional_room_roles: "
            + ", ".join(conditional_drift)
        )
    # The BOM is a fixed installation, not a minimum-size shopping cart.
    # Spare stock and linked decisions must not become additional parent roles.
    excess = _unexpected_or_excess_roles(selected_pet, ALL_PET_PER_ROBOT, "pet")
    excess += _unexpected_or_excess_roles(
        selected_room, REQUIRED_ROOM_PER_STATION | CONDITIONAL_ROOM_PER_STATION, "room"
    )
    if excess:
        missing_system.append("unexpected_or_excess_full_feature_roles: " +
                              ", ".join(excess))
    # Checking only the shopping row's model name is insufficient: a parallel
    # agent could silently put premium VL53L4CD lanes into the wiring plan.
    # Every actual 0x70 lane must remain the chosen inexpensive VL53L0X at
    # 7-bit 0x29 before a five-pet purchasing release is possible.
    ranges = plan.get("bus", {}).get("mux_ranges", {}) if isinstance(
        plan.get("bus", {}), dict) else {}
    lanes = ranges.get("channels", []) if isinstance(ranges, dict) else []
    # The firmware treats channels 0..4 as safety-critical and 5..7 as
    # read-only. Keep physical positions bound to the same lane numbers.
    range_positions = (
        "floor_front_left", "floor_front_right", "floor_rear_left",
        "floor_rear_right", "front_obstacle", "left_obstacle",
        "right_obstacle", "rear_obstacle",
    )
    cheap_range_layout = (
        isinstance(ranges, dict)
        and type(ranges.get("address")) is int
        and ranges["address"] == 0x70
        and isinstance(lanes, list)
        and len(lanes) == 8
        and all(isinstance(lane, dict)
                and type(lane.get("channel")) is int
                and lane["channel"] == index
                and lane.get("position") == range_positions[index]
                and isinstance(lane.get("devices"), list)
                and len(lane["devices"]) == 1
                and isinstance(lane["devices"][0], dict)
                and lane["devices"][0].get("name") == "VL53L0X"
                and type(lane["devices"][0].get("address")) is int
                and lane["devices"][0]["address"] == 0x29
                for index, lane in enumerate(lanes)))
    if not cheap_range_layout:
        missing_system.append("invalid_selected_cheap_range_mux_layout")
    # These two role counts must match the fixed physical topology, not
    # just exceed the general minimum feature quantities. A spare module
    # is not an additional installed sensor or multiplexer.
    if (selected_pet.get("cliff_obstacle") != 8
            or selected_pet.get("i2c_mux") != 2):
        missing_system.append("invalid_selected_range_or_mux_quantity")
    # The chip's SDA/SCL absolute maximum is 3.6V. Common GY-530 modules
    # level-shift to VIN, so using a nominal 5V VIN can kill the ESP32 pin.
    # This is a selected wiring topology only, never actual PCB acceptance.
    tof_voltage = plan.get("range_breakout_power_contract")
    voltage_suitable = (
        isinstance(tof_voltage, dict)
        and all(
            type(tof_voltage.get(key)) in (int, float)
            and tof_voltage[key] == 3.3
            for key in ("module_vin_v", "tca9548a_vcc_v",
                        "upstream_pullup_target_v",
                        "downstream_pullup_target_v")
        )
        and tof_voltage.get("selected_chip") == "VL53L0X"
        and tof_voltage.get("generic_module_family") == "GY-530"
        and type(tof_voltage.get("mux_address_7bit")) is int
        and tof_voltage["mux_address_7bit"] == 0x70
        and type(tof_voltage.get("modules_per_robot")) is int
        and tof_voltage["modules_per_robot"] == 8
    )
    if not voltage_suitable:
        missing_system.append("unsafe_gy530_voltage_or_pin_contract")
    # The old round 1W speaker was replaced by a SINGLE currently fixed
    # rectangular 2W candidate, not an alternative additive purchase. Keep
    # the selected source model and the 5V MAX98357A rail in agreement with
    # the generated harness and printable fit plate. Even a passing source
    # contract must still be accompanied by independent physical receipts.
    speaker_selected = next((row for row in rows if row["id"] == "speaker"), None)
    audio = plan.get("audio_output_power_contract")
    audio_suitable = (
        isinstance(speaker_selected, dict)
        and isinstance(speaker_selected.get("name"), str)
        and "CS20-02P110-04-1X" in speaker_selected["name"]
        and "2 watt" in speaker_selected["name"]
        and isinstance(audio, dict)
        and audio.get("amplifier_ic") == "MAX98357A"
        and type(audio.get("amplifier_vdd_v")) in (int, float)
        and audio["amplifier_vdd_v"] == 5.0
        and type(audio.get("speaker_nominal_impedance_ohm")) is int
        and audio["speaker_nominal_impedance_ohm"] == 8
        and type(audio.get("speaker_nominal_rating_w")) in (int, float)
        and audio["speaker_nominal_rating_w"] == 2
        and isinstance(audio.get("physical_release"), str)
        and bool(audio["physical_release"].strip())
    )
    if not audio_suitable:
        missing_system.append("unresolved_current_two_watt_speaker_contract")




    # The same fourteen details have their labels, parent identities and
    # quantities in the canonical hardware JSON. The code's independent
    # minimum contract protects against accidental deletion or reduction.
    linked = plan.get("linked_subassemblies", [])
    if not isinstance(linked, list):
        raise ValueError("Invalid linked subassembly plan")
    linked_plan = {}
    for detail in linked:
        if not isinstance(detail, dict) or not isinstance(detail.get("id"), str):
            raise ValueError("Malformed linked subassembly")
        ident = detail["id"]
        if ident in linked_plan:
            raise ValueError("Duplicate linked subassembly: " + ident)
        linked_plan[ident] = detail
    if set(linked_plan) - set(SUPPLEMENTAL_DECISIONS):
        raise ValueError("Unexpected linked subassembly ID")
    for ident, (parent, units) in SUPPLEMENTAL_DECISIONS.items():
        detail = linked_plan.get(ident, {})
        if (detail.get("parent_role") != parent
                or type(detail.get("fleet_quantity")) is not int
                or detail["fleet_quantity"] != units
                or not isinstance(detail.get("name"), str)
                or not detail["name"].strip()):
            missing_system.append("missing_or_reduced_linked_subassembly:" + ident)

    # The human-priced register also has fourteen linked physical subparts.
    # A fully approved 49-role abstract plan must not skip exact motor, cell,
    # boost, charge, dock and station sourcing decisions. An alternative may
    # be rejected, but its replacement and evidence must be recorded explicitly.
    decisions = evidence.get("supplemental_decisions", {})
    if not isinstance(decisions, dict):
        raise ValueError("Invalid supplemental purchasing decisions")
    unknown_decisions = set(decisions) - set(SUPPLEMENTAL_DECISIONS)
    if unknown_decisions:
        raise ValueError("Unknown supplemental purchasing decisions: " +
                         ", ".join(sorted(unknown_decisions)))
    approved_decisions = []
    optional_deferred_ids = conditional_station_decision_ids(
        row["id"] for row in room if row.get("excluded_from_order_as_optional")
    )
    for ident, (parent, units) in SUPPLEMENTAL_DECISIONS.items():
        plan_detail = linked_plan.get(ident, {})
        if ident in optional_deferred_ids:
            current = plan_detail.get("disposition")
            conflict = ident in decisions
            valid = current == "deferred_optional" and not conflict
            approved_decisions.append({
                "id": ident,
                "name": plan_detail.get("name", ident),
                "parent_role": parent,
                "fleet_quantity": units,
                "reviewed": valid,
                "disposition": current,
            })
            if not valid:
                missing_system.append(
                    "conditional_optional_decision_conflict:" + ident
                )
            continue
        declared = decisions.get(ident, {})
        valid = isinstance(declared, dict) and (
            declared.get("parent_role") == parent
            and type(declared.get("fleet_quantity")) is int
            and declared["fleet_quantity"] == units
            and declared.get("disposition") in (
                "selected", "reuse_existing", "included_in_parent",
                "rejected_in_favor_of_qualified_alternative")
            and isinstance(declared.get("resolved_item"), str)
            and bool(declared["resolved_item"].strip())
            and _receipt(declared.get("decision_receipt")))
        if valid and declared.get("disposition") in ("selected", "reuse_existing"):
            valid = (all(_receipt(declared.get(g)) for g in PART_GATES)
                     and all(isinstance(declared.get(k), str)
                             and declared[k].strip()
                             for k in ("vendor", "sku", "pcb_revision"))
                     and not _ad_fruit_new_hardware(
                         declared,
                         units if declared.get("disposition") == "selected" else 0))
        if valid and declared.get("disposition") in (
                "included_in_parent", "rejected_in_favor_of_qualified_alternative"):
            # No automatic approval from simply writing 'not selected'.
            # The disposition receipt must link an independently reviewed
            # qualified parent/alternate and name the physical replacement.
            valid = (_receipt(declared.get("alternative_or_parent_receipt"))
                     and isinstance(declared.get("replacement_sku"), str)
                     and bool(declared["replacement_sku"].strip()))
        approved_decisions.append({
            "id": ident,
            "name": linked_plan.get(ident, {}).get("name", ident),
                                   "parent_role": parent, "fleet_quantity": units,
                                   "reviewed": valid,
                                   "disposition": declared.get("disposition")
                                   if isinstance(declared, dict) else None})
        if not valid:
            missing_system.append("unresolved_supplemental_part:" + ident)

    # The guarded DC backend needs N20-class motors AND a compatible
    # DRV8833 controller; the legacy stepper backend needs 28BYJ48 AND
    # ULN2003. Two individually reviewed candidate rows are not permission
    # to mix motor types and drivers, or to buy both architectures by default.
    dc_selected = {"selected", "reuse_existing"}
    motor_choice = decisions.get("n20_motor_candidate", {})
    driver_choice = decisions.get("drv8833_driver_candidate", {})
    motor_is_dc = (isinstance(motor_choice, dict)
                   and motor_choice.get("disposition") in dc_selected)
    driver_is_dc = (isinstance(driver_choice, dict)
                    and driver_choice.get("disposition") in dc_selected)
    reviewed = {item["id"]: item["reviewed"] for item in approved_decisions}
    motor_pair_reviewed = (reviewed["n20_motor_candidate"]
                           and reviewed["drv8833_driver_candidate"])
    if motor_is_dc != driver_is_dc:
        missing_system.append("motor_driver_variant_mismatch")
    # An absence of DC evidence is NOT affirmative selection of a STEP motor.
    # Before both linked decisions have qualified receipts there is no
    # chosen physical drivetrain, even when the old 28BYJ48 rows remain in
    # the fixed 42-role accounting baseline. This is critical for the first
    # robot cart: do not recommend a second set of stepper motors by default.
    # Individual carrier receipts do not prove the assembled drivetrain can
    # stop under load or lose motor power independently of a stalled CPU.
    motor_physical_pass = all(gate not in missing_system for gate in (
        "loaded_drive_and_stopping",
        "hardware_motor_driver_fails_low_after_cpu_stall",
    ))
    if not motor_pair_reviewed or motor_is_dc != driver_is_dc or not motor_physical_pass:
        physical_motor_variant = "unresolved"
    else:
        physical_motor_variant = "dc" if motor_is_dc else "stepper"
    # Keep the 42 frozen conceptual feature IDs so agents cannot delete
    # mobility to bypass requirements. They are NOT 42 additive purchase
    # lines: the two legacy stepper rows are mutually exclusive alternatives
    # to selected N20+DRV8833. Never require a purchased DC drivetrain AND
    # a purchased stepper drivetrain in the same robot.
    if physical_motor_variant == "dc":
        for row in rows:
            if row["id"] in ("stepper", "uln2003"):
                row["excluded_from_order_as_alternative"] = True
                row["effective_selected_fleet_total"] = 0
                row["remaining_if_reported_stock_works"] = 0
                row["shopping_decision"] = "do_not_buy_legacy_stepper_when_dc_selected"
                row["approved_for_fleet_purchase"] = True
                row["missing_part_evidence"] = []
            else:
                gated_off = (
                    row.get("excluded_from_order_as_profile_gated")
                    or row.get("excluded_from_order_as_disabled_rgb")
                )
                row["effective_selected_fleet_total"] = 0 if gated_off else row["fleet_total"]
                row["excluded_from_order_as_alternative"] = False
    else:
        for row in rows:
            gated_off = (
                row.get("excluded_from_order_as_profile_gated")
                or row.get("excluded_from_order_as_disabled_rgb")
            )
            row["effective_selected_fleet_total"] = 0 if gated_off else row["fleet_total"]
            row["excluded_from_order_as_alternative"] = False
    if physical_motor_variant == "unresolved":
        missing_system.append("motor_driver_variant_mismatch")
    if physical_motor_variant == "dc" and any(
            row["id"] in ("stepper", "uln2003") and
            row["remaining_if_reported_stock_works"] != 0
            for row in rows):
        missing_system.append("double_purchase_dc_and_stepper_drivetrains")

    # The SparkFun PRT-13777 Battery Babysitter integrates BQ27441.
    # A separate MAX17048 would duplicate the gauge. Inspect BOTH the
    # primary power assembly and the selected charger subpart: the fourteen
    # detailed purchasing rows must not bypass the core duplicate check.
    power = approvals.get("cap_power", {})
    charger_detail = decisions.get("bq24075_charger_candidate", {})
    gauge_candidates = [power]
    if (isinstance(charger_detail, dict)
            and charger_detail.get("disposition") in ("selected", "reuse_existing")):
        gauge_candidates.append(charger_detail)
    duplicate_gauge = False
    unknown_gauge = False
    for carrier in gauge_candidates:
        if not isinstance(carrier, dict):
            continue
        sku = "".join(c for c in str(carrier.get("sku", "")).upper()
                      if c.isalnum())
        gauge = str(carrier.get("integrated_fuel_gauge_ic", "")).strip().upper()
        if gauge and gauge not in ("NONE", "BQ27441", "MAX17048"):
            unknown_gauge = True
        if sku == "PRT13777" or gauge in ("BQ27441", "MAX17048"):
            duplicate_gauge = True
    if unknown_gauge:
        missing_system.append("unrecognized_integrated_fuel_gauge")
    if duplicate_gauge and any(x["id"] == "max17048" and x["per_robot"]
                               for x in rows):
        missing_system.append("duplicate_bq27441_and_max17048_gauges")
    # One fully assembled first unit must not require proof that five robots
    # already operate together. Do not skip ANY of the shared safety or
    # purchasing evidence: only explicitly fleet-scale trials are deferred.
    first_robot_missing_system = [
        gate for gate in missing_system
        if gate not in FLEET_ONLY_SYSTEM_GATES
    ]
    # A qualified five-robot observer trial is stronger evidence for the
    # single observer, but an independently tested first observer suffices
    # before the remaining four robots have been built.
    observer_gate = first_robot_room_receipt_gate(system_evidence)
    if not _receipt(system_evidence.get(observer_gate)):
        first_robot_missing_system.append(FIRST_ROBOT_ROOM_GATE)
    approved = (
        not missing_system
        and all(
            row["approved_for_fleet_purchase"]
            for row in rows
            if not row.get("excluded_from_order_as_profile_gated")
            and not row.get("excluded_from_order_as_disabled_rgb")
        )
        and all(
            row["approved_for_fleet_purchase"]
            for row in room
            if not row.get("excluded_from_order_as_optional")
        )
    )
    return {"fleet_robots": fleet, "docks": fleet, "room_stations": 1,
            "firmware_profile": active_profile,
            "pir_profile_enabled": pir_profile_enabled,
            "rgb_enabled": rgb_enabled,
            "physical_motor_variant_in_cart": physical_motor_variant,
            "order_released": approved, "order_release_is_not_an_electrical_guarantee": True,
            "supplemental_decisions": approved_decisions,
            "known_one_head_ordered_unreceived": 1,
            "reported_mg90s_approximately_ten_not_counted_as_verified": True,
            "missing_system_evidence": missing_system,
            "missing_first_robot_system_evidence": first_robot_missing_system,
            "robots": rows, "room_pod": room}




def public_purchase_view(report: dict, *, live_receipts_verified: bool = False) -> dict:
    """Never expose synthetic gate eligibility as a real checkout approval.

    The pure generator intentionally accepts test receipts. Only the strict
    source-pinned receipt audit permits an APPROVED public CLI view.
    """
    if live_receipts_verified:
        return report
    visible = copy.deepcopy(report)
    visible["order_released"] = False
    visible["missing_first_robot_system_evidence"] = [
        *visible["missing_first_robot_system_evidence"],
        "live_scoped_purchase_receipts_not_verified",
    ]
    for row in (*visible["robots"], *visible["room_pod"]):
        row["approved_for_fleet_purchase"] = False
    # A synthetic decision receipt may pass the pure generator without the
    # source-pinned live audit. Do not print it as a reviewed linked purchase
    # decision in Markdown, JSON, or the first-unit/pilot projections.
    for detail in visible.get("supplemental_decisions", []):
        detail["reviewed"] = False
    return visible




def first_robot_projection(report: dict) -> dict:
    """One COMPLETE robot, its dock and shared station, with independent gates.

    The five-pet ledger remains authoritative. All 49 parent roles plus the
    fourteen linked decisions remain visible, but five-pet spare stock must
    never be mistaken for proof that a prototype part is physically in hand.
    A blank motor decision cannot silently order legacy stepper hardware.
    """
    if report.get("fleet_robots") != 5 or report.get("room_stations") != 1:
        raise ValueError("First robot must project from the canonical five-pet plan")
    motor = report.get("physical_motor_variant_in_cart")
    if motor not in {"stepper", "dc", "unresolved"}:
        raise ValueError("Unknown physical drivetrain selection")
    pet_rows = report["robots"]
    station_rows = report["room_pod"]
    # Ownership metadata proves only the location of source and host tests,
    # NEVER that this exact physical component is installed or qualified.
    owners = json.loads(
        (PLAN.parent / "full-63-role-source-ownership.json").read_text(encoding="utf-8")
    )
    if not isinstance(owners, dict):
        raise ValueError("Missing first-unit source ownership")
    # First-unit source and physical qualification must be possible before
    # the other four units exist. The fleet still has additional cross-robot
    # trials, while all shared electrical, power, print, supplier and system
    # gates remain mandatory here. No real receipts means HOLD as before.
    station_ids = {row["id"] for row in station_rows}
    pet_ids = {row["id"] for row in pet_rows}
    missing_linked_parents = sorted({
        item["parent_role"] for item in report.get("supplemental_decisions", [])
        if item["parent_role"] not in pet_ids | station_ids
    })
    qualified_one = (
        not missing_linked_parents
        and motor in {"stepper", "dc"}
        and not report.get("missing_first_robot_system_evidence", ["missing"])
        and all(
            not item.get("missing_part_evidence", ["missing"])
            for item in [*pet_rows, *station_rows]
            if not item.get("excluded_from_order_as_optional")
        )
        and all(item.get("reviewed") is True
                for item in report.get("supplemental_decisions", []))
        and len(report.get("supplemental_decisions", [])) == 14
    )
    rows = []
    for scope, entries in (("pet or dock", pet_rows),
                           ("shared station", station_rows)):
        for part in entries:
            ident = part["id"]
            owner_group = ("pet_roles" if scope == "pet or dock" else "room_roles")
            source_owner = owners.get(owner_group, {}).get(ident, {})
            if not isinstance(source_owner, dict):
                source_owner = {}
            if scope == "pet or dock":
                target = _count(part["per_robot"], ident + ".per_robot")
                if part.get("excluded_from_order_as_alternative") or (
                        motor == "unresolved"
                        and ident in ("stepper", "uln2003")):
                    target = 0
            else:
                target = _count(part["shared_total"], ident + ".shared_total")
                if part.get("excluded_from_order_as_optional"):
                    target = 0
            # A five-robot ownership claim is only a MAXIMUM candidate stock
            # allocation to the first unit, not verified possession.
            available = target
            allocations = {}
            for key in ("reported_owned_not_verified",
                        "estimated_owned_not_verified",
                        "ordered_unreceived_not_verified"):
                value = min(available, _count(part[key], ident + "." + key))
                allocations[key] = value
                available -= value
            rows.append({
                "id": ident, "name": part["name"], "scope": scope,
                "prototype_target": target,
                # Carry canonical selection and assembly reasons into the first-unit view.
                "notes": part.get("notes", ""),
                "implementation_source": source_owner.get("source"),
                "implementation_test": source_owner.get("host_test"),
                "implementation_state": source_owner.get("source_state"),
                "remaining_qualification": source_owner.get("remaining_qualification"),
                # Full reported inventory remains visible even if no first
                # robot slot currently uses this variant. Do not erase the
                # user's five owned steppers just because DC is undecided.
                "fleet_reported_owned_not_verified": part[
                    "reported_owned_not_verified"],
                "fleet_estimated_owned_not_verified": part[
                    "estimated_owned_not_verified"],
                "fleet_ordered_unreceived_not_verified": part[
                    "ordered_unreceived_not_verified"],
                **allocations,
                "conditional_remaining": available,
                "verified_inspected_first_unit": _count(
                    part.get("verified_inspected_first_unit", 0),
                    ident + ".verified_inspected_first_unit",
                ),
                "verified_checkout_order_units": part.get(
                    "verified_checkout_order_units"
                ),
                "verified_power_component_order_units": copy.deepcopy(
                    part.get("verified_power_component_order_units")
                ),
                "reference_only": copy.deepcopy(part.get("reference_only")),
                "selected_carrier": part.get("selected_carrier"),
                "power_reference": copy.deepcopy(part.get("power_reference")),
                "verified_checkout_quotes": copy.deepcopy(
                    part.get("verified_checkout_quotes", [])
                ),
                "missing_part_evidence": part["missing_part_evidence"],
                "decision": (
                    "OPTIONAL NOT SELECTED, DO NOT BUY"
                    if part.get("excluded_from_order_as_optional")
                    else "HOLD MOTOR CHOICE" if motor == "unresolved"
                    and ident in ("stepper", "uln2003")
                    else "EXCLUDED MOTOR ALTERNATIVE" if target == 0
                    and ident in ("stepper", "uln2003")
                    else "QUALIFIED FIRST ROBOT BOM" if qualified_one
                    else "HOLD FIRST ROBOT QUALIFICATION"
                ),
            })
    linked = []
    for item in report["supplemental_decisions"]:
        parent = item["parent_role"]
        fleet_quantity = _count(item["fleet_quantity"], item["id"] + ".fleet_quantity")
        if parent in pet_ids:
            if fleet_quantity % 5:
                raise ValueError("Pet linked subassembly must scale to one robot")
            target = fleet_quantity // 5
        elif parent in station_ids:
            target = fleet_quantity
        else:
            # A shortened or invalid plan cannot invent a missing parent
            # assembly's checkout quantity. Keep its linked decision visible
            # with zero orderable units and a machine-readable HOLD reason.
            target = 0
        child_owner = owners.get("linked_roles", {}).get(item["id"], {})
        if not isinstance(child_owner, dict):
            child_owner = {}
        linked.append({
            "id": item["id"], "name": item["name"], "parent_role": parent,
            "implementation_source": child_owner.get("source"),
            "implementation_test": child_owner.get("host_test"),
            "implementation_state": child_owner.get("source_state"),
            "conditional_one_robot_quantity": target,
            "parent_present_in_plan": parent in pet_ids | station_ids,
            "reviewed": item["reviewed"], "disposition": item["disposition"],
            "additive_purchase_authorized": False,
            "selected_drivetrain_substitute": (
                motor == "dc" and "robot:" + item["id"] in DC_COST_ROLES
            ),
            "separately_costed_dock_component": (
                "dock:" + item["id"] in selected_linked_cost_roles(report)
            ),
            "verified_checkout_order_units": item.get("verified_checkout_order_units"),
            "verified_inspected_first_unit": item.get("verified_inspected_first_unit", 0),
            "verified_checkout_quotes": copy.deepcopy(item.get("verified_checkout_quotes", [])),
        })
    documented = _documented_prior_spend_baseline()
    return {
        "robot_count": 1, "dock_count": 1, "shared_station_count": 1,
        "motor_variant": motor, "parent_role_count": len(rows),
        "linked_decision_count": len(linked),
        "documented_prior_paid_cents": documented["known_paid_cents"],
        "all_prior_spending_reconciled": documented[
            "all_prior_spending_reconciled"
        ],
        # Never authorize on source links or prices alone. Approval is
        # possible only after the unchanged complete physical system gates
        # have ALREADY passed through generate(), including installed parts.
        "purchase_approved": qualified_one,
        # Machine-readable first-unit blockers remain visible to shopping
        # clients without pretending five-robot integration is a prerequisite.
        "missing_first_robot_system_evidence": [
            *report.get("missing_first_robot_system_evidence", ["missing"]),
            *(f"linked_parent_missing:{parent}" for parent in missing_linked_parents),
        ],
        "reason": (
            "First complete unit has qualified shared and first-unit system "
            "receipts, supplier evidence and physical trials; the remaining "
            "four units require separate fleet integration evidence."
            if qualified_one else
            "Quantity projection, not a validated first-unit bill of "
            "materials. Verify exact sellers, safety, fit and actual "
            "owned stock before irreversible purchases."
        ),
        "roles": rows, "linked_decisions": linked,
        "verified_linked_power_stock": copy.deepcopy(
            report.get("verified_linked_power_stock", []),
        ),
        "verified_checkout_cost": copy.deepcopy(
            report.get("verified_checkout_cost")
        ),
    }




# An exact low-energy sample can be ordered for bench characterization before
# a complete robot exists. This does NOT lift lithium/motion/charging gates.
# Original choices derive from the November 16 register. Added inexpensive
# ElectroPeak carrier samples are independently linked product candidates.
# None of these listings verifies PCB revision, shipping, or US landed price.
# The first six tuple fields retain the requested sample cap and comparative
# per-part quote. Package quotes use the landed-cost accountant's representation;
# the rounded per-part reference must never price a fraction of a seller pack.
PILOT_SAMPLE_PRODUCTS = {
    "cliff_obstacle": ("VL53L0X GY-530 double-hole carrier candidate TENSTAR CJVL53L0XV2",
                       "TENSTAR ROBOT", "CJVL53L0XV2",
                       "https://www.aliexpress.com/item/1005008660297436.html", 1, 1.50,
        {"units_per_package": 2, "package_price_usd": 2.99}),
    # Source checked 2026-12-04: $2.99 / 2pcs ($1.50/pc) purple CJVL53L0XV2
    # double-hole pack; qualify a sample first, then remaining units.
    "i2c_mux": (
        "TCA9548A 8 channel 3.3V compatible I2C multiplexer",
        "SparkFun", "BOB-16784",
        "https://www.sparkfun.com/sparkfun-qwiic-mux-breakout-8-channel-tca9548a.html",
        2, 6.95,
        # Canonical paired 0x70/0x71 selection (observed 2026-11-30; not landed).
        # Use qty 1 for single-lane evaluation; qty 2 only for paired 0x70/0x71 evaluation.
        {"units_per_package": 1, "package_price_usd": 6.95}),
    "cap1188": (
        "CAP1188 8 zone capacitive touch breakout",
        "ElectroPeak", "SEN-25-020",
        "https://electropeak.com/cap1188-capacitive-touch-module", 1, 6.95,
        {"units_per_package": 1, "package_price_usd": 6.95}),
    "apds9960": (
        "APDS9960 gesture proximity color light module",
        "ElectroPeak", "SEN-24-027",
        "https://electropeak.com/apds-9960-infrared-gesture-sensor-module",
        1, 2.25,
        {"units_per_package": 1, "package_price_usd": 2.25}),
    "ads1115": (
        "ADS1115 4 channel ADC breakout",
        "ElectroPeak", "COM-05-045",
        "https://electropeak.com/ads1115-16-bit-adc-4-channel-programmable-gain-amplifier-b00soy52cu",
        1, 1.50,
        # USD product quote checked 2026-11-18; not landed.
        {"units_per_package": 1, "package_price_usd": 1.50}),
    "mcp23017": (
        "MCP23017 16 channel I2C GPIO expander",
        "ElectroPeak", "COM-05-093",
        "https://electropeak.com/mcp23017-e-ss-16-channel-i-o-expansion-module-i2c-interface",
        1, 4.50,
        {"units_per_package": 1, "package_price_usd": 4.50}),

    "amp": (
        "MAX98357A I2S mono amplifier", "TENSTAR ROBOT", "MAX98357A-BGA",
        "https://www.aliexpress.com/item/1005008660121858.html",
        1, 0.86,
        # Observed 2026-12-04; verify SD/GAIN and decoupling.
        {"units_per_package": 3, "package_price_usd": 2.59}),
    "bumper": (
        "Normally closed micro bumper switch",
        "Newark", "D2F-01L3",
        "https://www.newark.com/aratas/d2f-01l3/microswitch-d2f-01l3/dp/45Y5018",
        2, 2.48,
        # USD exact-SKU quote 2026-11-18; NC/COM and fit untested.
        {"units_per_package": 1, "package_price_usd": 2.48}),
    "speaker": ("Challenge Electronics CS20-02P110-04-1X 8 ohm 2 watt 20 x 16 mm speaker",
                "Challenge Electronics", "CS20-02P110-04-1X",
                "https://www.digikey.com/en/products/detail/"
                "challenge-electronics/CS20-02P110-04-1X/30407069", 1, 3.24,
        {"units_per_package": 1, "package_price_usd": 3.24}),
    "sensor_3v3": ("Dedicated regulated 3.3V expansion sensor supply",
                   "Pololu", "2873", "https://www.pololu.com/product/2873",
                   1, 5.95,
        {"units_per_package": 1, "package_price_usd": 5.95}),  # Single unit; $5.47 at >= 5.
    "rgb": ("Single diffused WS2812B RGB pixel", "SparkFun", "BOB-13282",
            "https://www.sparkfun.com/sparkfun-rgb-led-breakout-ws2812b.html", 1, 1.50,
        {"units_per_package": 1, "package_price_usd": 1.50}),
    "dock_ir_receivers": (
        "Two 38 kHz demodulated IR receivers, Vishay TSOP38438 reference, "
        "mounted behind separate directional baffles",
        "Vishay", "TSOP38438",
        "https://www.digikey.com/en/products/detail/"
        "vishay-semiconductor-opto-division/TSOP38438/4073478", 2, 0.79,
        {"units_per_package": 1, "package_price_usd": 0.79}),
    "dock_ir_emitter_channels": (
        "Two independently aimed 940 nm 38 kHz infrared LED emitter channels "
        "with rated transistor driver and current limiting per dock",
        "Vishay", "TSAL6200",
        "https://www.digikey.com/en/products/detail/"
        "vishay-semiconductor-opto-division/TSAL6200/1681339", 2, 0.35,
        {"units_per_package": 1, "package_price_usd": 0.35}),
}



(
    _PILOT_PACKAGE_SOURCE_IDENTITIES,
    _KNOWN_MULTIPACK_LISTING_IDENTITIES,
    _KNOWN_MULTIPACK_LISTING_URLS,
) = _pilot_package_index(PILOT_SAMPLE_PRODUCTS)


DC_COST_ROLES = {
    "robot:" + ident: SUPPLEMENTAL_DECISIONS[ident][1]
    for ident in ("n20_motor_candidate", "drv8833_driver_candidate")
}
DOCK_LINKED_COST_ROLES = {
    "dock:" + ident: SUPPLEMENTAL_DECISIONS[ident][1]
    for ident in ("dock_5v_adapter", "dock_ir_transistor_channels")
}


def _read_prior_paid_ledger() -> dict:
    return _read_prior_paid_ledger_impl(PLAN)


def _documented_prior_spend_baseline(reference: dict | None = None) -> dict:
    return _documented_prior_spend_baseline_impl(reference, plan_path=PLAN)


def _historical_pilot_budget(sample_subtotal_usd: float) -> dict:
    return _historical_pilot_budget_impl(sample_subtotal_usd, plan_path=PLAN)


def _pilot_package_projection(ident: str, source: tuple | None, requested: int) -> dict:
    return _pilot_package_projection_impl(
        ident,
        source,
        requested,
        package_source_identities=_PILOT_PACKAGE_SOURCE_IDENTITIES,
    )


def first_robot_order_review(
    plan: dict,
    report: dict,
    *,
    magnet_position_fits: dict[str, str] | None = None,
) -> dict:
    return _first_robot_order_review(
        plan,
        report,
        root=ROOT,
        plan_path=PLAN,
        pilot_sample_products=PILOT_SAMPLE_PRODUCTS,
        multipack_ids=_KNOWN_MULTIPACK_LISTING_IDENTITIES,
        multipack_urls=_KNOWN_MULTIPACK_LISTING_URLS,
        all_pet_per_robot=ALL_PET_PER_ROBOT,
        rgb_paired_roles=RGB_PAIRED_ROLES,
        conditional_room_per_station=CONDITIONAL_ROOM_PER_STATION,
        supplemental_decisions=SUPPLEMENTAL_DECISIONS,
        first_robot_projection_fn=first_robot_projection,
        magnet_position_fits=magnet_position_fits,
    )


def first_robot_pilot_samples(report: dict) -> dict:
    return _first_robot_pilot_samples(
        report,
        plan_path=PLAN,
        pilot_sample_products=PILOT_SAMPLE_PRODUCTS,
        package_source_identities=_PILOT_PACKAGE_SOURCE_IDENTITIES,
        first_robot_projection_fn=first_robot_projection,
    )


def pilot_supplier_cart(report: dict) -> dict:
    return _pilot_supplier_cart(
        report,
        root=ROOT,
        plan_path=PLAN,
        pilot_sample_products=PILOT_SAMPLE_PRODUCTS,
        package_source_identities=_PILOT_PACKAGE_SOURCE_IDENTITIES,
        first_robot_projection_fn=first_robot_projection,
    )


def pilot_landed_cost(report: dict, evidence: dict) -> dict:
    return _pilot_landed_cost(
        report,
        evidence,
        root=ROOT,
        plan_path=PLAN,
        pilot_sample_products=PILOT_SAMPLE_PRODUCTS,
        package_source_identities=_PILOT_PACKAGE_SOURCE_IDENTITIES,
        first_robot_projection_fn=first_robot_projection,
        prior_payment_missing_fn=_confirmed_first_unit_prior_payment_missing,
    )


def selected_linked_cost_roles(report: dict) -> dict:
    return _selected_linked_cost_roles(
        report,
        dc_cost_roles=DC_COST_ROLES,
        dock_linked_cost_roles=DOCK_LINKED_COST_ROLES,
    )


def cost_requirements(report: dict, scope: str) -> tuple[dict, dict]:
    return _cost_requirements(
        report,
        scope,
        dc_cost_roles=DC_COST_ROLES,
        dock_linked_cost_roles=DOCK_LINKED_COST_ROLES,
        first_robot_projection_fn=first_robot_projection,
    )


def linked_parent_checkout_failures(report: dict, evidence: dict) -> list[str]:
    return _linked_parent_checkout_failures(
        report,
        evidence,
        dc_cost_roles=DC_COST_ROLES,
        dock_linked_cost_roles=DOCK_LINKED_COST_ROLES,
        required_room_per_station=REQUIRED_ROOM_PER_STATION,
        conditional_room_per_station=CONDITIONAL_ROOM_PER_STATION,
        dock_power_cord_accessories=DOCK_POWER_CORD_ACCESSORIES,
    )


def _evaluation_identity_assessment(values: dict, required: dict) -> dict:
    return _eval_identity_assessment(
        values, required, pilot_sample_products=PILOT_SAMPLE_PRODUCTS,
    )


def cost_quote(report: dict, evidence: dict, scope: str) -> dict:
    return _cost_quote(
        report,
        evidence,
        scope,
        plan_path=PLAN,
        pilot_sample_products=PILOT_SAMPLE_PRODUCTS,
        dc_cost_roles=DC_COST_ROLES,
        dock_linked_cost_roles=DOCK_LINKED_COST_ROLES,
        first_robot_projection_fn=first_robot_projection,
        prior_payment_missing_fn=_confirmed_first_unit_prior_payment_missing,
        cost_requirements_fn=cost_requirements,
    )


def attach_verified_checkout_evidence(
    report: dict, cost: dict, cost_evidence: dict
) -> dict:
    return _attach_verified_checkout_evidence(
        report,
        cost,
        cost_evidence,
        dc_cost_roles=DC_COST_ROLES,
        dock_linked_cost_roles=DOCK_LINKED_COST_ROLES,
        first_robot_projection_fn=first_robot_projection,
    )


def stock_carrier_failures(evidence: dict) -> list[str]:
    return _stock_carrier_failures(
        evidence,
        dc_cost_roles=DC_COST_ROLES,
        dock_linked_cost_roles=DOCK_LINKED_COST_ROLES,
    )


def render_pilot_supplier_cart(report: dict) -> str:
    return _render_pilot_supplier_cart(
        report, pilot_supplier_cart_fn=pilot_supplier_cart,
    )


def render_first_robot_pilot_samples(report: dict) -> str:
    return _render_first_robot_pilot_samples(
        report, first_robot_pilot_samples_fn=first_robot_pilot_samples,
    )


def render_first_robot_markdown(report: dict) -> str:
    return _render_first_robot_markdown(
        report, first_robot_projection_fn=first_robot_projection,
    )


def render_csv(report: dict) -> str:
    return _render_csv(
        report,
        dc_cost_roles=DC_COST_ROLES,
        dock_linked_cost_roles=DOCK_LINKED_COST_ROLES,
    )


def render_markdown(report: dict) -> str:
    return _render_markdown(
        report,
        dc_cost_roles=DC_COST_ROLES,
        dock_linked_cost_roles=DOCK_LINKED_COST_ROLES,
    )


def _load_cli_json(path: Path, label: str) -> object:
    """Parse operator evidence without duplicate keys or nonfinite numbers."""
    try:
        return json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_json_object,
            parse_float=_finite_json_float,
            parse_constant=_reject_json_constant,
        )
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError(
            f"{label} JSON is invalid or ambiguous: {exc}"
        ) from exc



def _confirmed_first_unit_prior_payment_missing(cost: dict, evidence: dict) -> bool:
    """A confirmed Sense purchase cannot vanish from PROTOTYPE_CAP_CENTS ($300) spend."""
    baseline = _documented_prior_spend_baseline()
    paid_cents = baseline["sense_paid_cents"]
    counted = cost.get("prior_paid_orders_cents")
    if type(counted) is not int or counted < baseline["known_paid_cents"]:
        return True
    costs = evidence.get("costs")
    orders = costs.get("paid_orders", []) if isinstance(costs, dict) else []
    if not isinstance(orders, list):
        return True
    for order in orders:
        if not isinstance(order, dict):
            continue
        allocations = order.get("allocations")
        if not isinstance(allocations, list) or not any(
            isinstance(item, dict)
            and item.get("role_key") == "robot:xiao_sense"
            and type(item.get("quantity")) is int
            and item["quantity"] >= 1
            for item in allocations
        ):
            continue
        if cents(order.get("total_paid_usd"), "Sense paid order") >= paid_cents:
            return False
    return True



PRIOR_SPEND_REVIEW_SCOPE = "all_desk_robot_remix_prior_paid_orders"


def _first_unit_paid_history_review_missing(cost: dict, evidence: dict) -> bool:
    """Require accountable reconciliation of prior spending in strict checkout.

    The reviewer retains the actual invoices and payment statements privately.
    Digests bind the reviewed register and private receipt manifest, but cannot
    prove a reviewer's assertion true; release relies on that human attestation.
    """
    if not isinstance(cost, dict) or not isinstance(evidence, dict):
        return True
    costs = evidence.get("costs")
    if not isinstance(costs, dict) or costs.get("paid_orders_complete") is not True:
        return True
    orders, review = costs.get("paid_orders"), costs.get("prior_spend_review")
    if not isinstance(orders, list) or not isinstance(review, dict):
        return True
    if (review.get("scope") != PRIOR_SPEND_REVIEW_SCOPE
            or review.get("all_project_prior_spend_reconciled") is not True
            or review.get("review_basis") != "private_invoices_and_payment_statements"):
        return True
    reviewer, record_id = review.get("reviewer"), review.get("review_record_id")
    if (not isinstance(reviewer, str)
            or reviewer.strip().casefold() in {
                "", "unknown", "tbd", "operator", "tester", "fixture",
            }
            or not isinstance(record_id, str) or not record_id.strip()):
        return True
    try:
        reviewed_on = review["reviewed_on"]
        reviewed_date = date.fromisoformat(reviewed_on)
        if reviewed_date.isoformat() != reviewed_on or reviewed_date > date.today():
            return True
        total_cents = cents(review.get("reconciled_total_usd"), "review total")
        register_digest = hashlib.sha256(
            json.dumps(orders, sort_keys=True, separators=(",", ":"),
                       ensure_ascii=False, allow_nan=False).encode("utf-8")
        ).hexdigest()
    except (KeyError, TypeError, ValueError, OverflowError):
        return True
    private_digest = review.get("private_receipts_manifest_sha256")
    return not (
        type(cost.get("prior_paid_orders_cents")) is int
        and cost["prior_paid_orders_cents"] == total_cents
        and review.get("paid_orders_sha256") == register_digest
        and isinstance(private_digest, str) and len(private_digest) == 64
        and all(ch in "0123456789abcdef" for ch in private_digest)
    )



def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, default=PLAN)
    parser.add_argument("--evidence", type=Path,
                        help="Operator-recorded measured qualification JSON, if any")
    releases = parser.add_mutually_exclusive_group()
    releases.add_argument("--require-release", action="store_true",
                          help="Verify fleet release; requires json, csv, or markdown")
    releases.add_argument("--require-first-robot", action="store_true",
                          help="Verify first robot release; requires a first-robot format")
    parser.add_argument("--format", choices=(
        "json", "csv", "markdown", "first-robot-json", "first-robot-markdown",
        "order-review-json", "order-review-markdown",
        "pilot-samples-json", "pilot-samples-markdown",
        "pilot-cart-json", "pilot-cart-markdown",
        "pilot-landed-cost-json", "pilot-landed-cost-markdown",
        "landed-cost-json", "landed-cost-markdown"
    ), default="json", help="Project the canonical ledger without buying permits")
    args = parser.parse_args()
    if args.require_first_robot and args.format not in (
        "first-robot-json", "first-robot-markdown"
    ):
        parser.error("First robot release may only print a first robot view")
    if args.require_release and args.format not in (
        "json", "csv", "markdown"
    ):
        parser.error("Fleet release may only print a full fleet view")
    try:
        plan = _load_cli_json(args.plan, "plan")
        evidence = (_load_cli_json(args.evidence, "evidence")
                    if args.evidence else {})
    except ValueError as exc:
        parser.error(str(exc))
    if not isinstance(evidence, dict):
        parser.error("Evidence must be a JSON object")
    try:
        report = generate(plan, evidence)
    except ValueError as exc:
        parser.error(str(exc))
    provided_costs = evidence.get("costs")
    requested_scope = (provided_costs.get("scope", "first_robot")
                       if isinstance(provided_costs, dict) else "first_robot")
    if args.require_release:
        pricing_scope = "fleet"
    elif args.require_first_robot:
        pricing_scope = "first_robot"
    else:
        pricing_scope = requested_scope
    if (type(pricing_scope) is not str
            or pricing_scope not in {"first_robot", "fleet", "evaluation"}):
        parser.error("Unknown cost quote scope")
    cost = cost_quote(report, evidence, pricing_scope)
    if args.require_release or args.require_first_robot:
        # The pure projection intentionally accepts synthetic unit-test
        # receipts. A REAL purchase command must verify immutable, scoped
        # physical evidence against this exact clean source revision before
        # printing a potentially misleading APPROVED shopping view.
        purchase_ready = (first_robot_projection(report)["purchase_approved"]
                          if args.require_first_robot else report["order_released"])
        if not purchase_ready:
            print("HOLD: prerequisite component and system gates not qualified",
                  file=sys.stderr)
            return 2
        if args.require_first_robot:
            try:
                known_payment_missing = _confirmed_first_unit_prior_payment_missing(
                    cost, evidence,
                )
            except (OSError, ValueError, TypeError) as exc:
                print("HOLD: cannot reconcile confirmed Sense payment: " + str(exc),
                      file=sys.stderr)
                return 2
            if known_payment_missing:
                print("HOLD: confirmed Sense payment is absent from prior paid "
                      "order allocations or cumulative cost", file=sys.stderr)
                return 2
            if _first_unit_paid_history_review_missing(cost, evidence):
                print("HOLD: all prior spending needs a dated, scoped reviewer "
                      "attestation tied to the paid orders and private "
                      "receipt manifest", file=sys.stderr)
                return 2
        try:
            from check_trials import summarize
            from physical_trial_ledger import require_recorded_physical_trials

            require_recorded_physical_trials(ROOT, summarize, plan.get("physical_trial_count"))
        except (OSError, ValueError, TypeError, KeyError, csv.Error) as exc:
            print("HOLD: canonical physical trial prerequisite: " + str(exc), file=sys.stderr)
            return 2
        try:
            from verify_procurement_receipts import (
                audit_release,
                checkout_sha,
                verified_required_ci_jobs,
            )
            checked_sha = checkout_sha()
            # The same generator decision map owns optional station inclusion.
            # Deferred, reviewed shared-room options require no fabricated
            # purchase receipts; selected options still require every gate.
            deferred_optional_ids = conditional_station_decision_ids(
                row["id"] for row in report["room_pod"]
                if row.get("excluded_from_order_as_optional")
            ) & frozenset(
                decision["id"] for decision in report["supplemental_decisions"]
                if decision["reviewed"]
                and decision["disposition"] == "deferred_optional"
            )
            failures = audit_release(
                evidence, checked_sha, first_robot=args.require_first_robot,
                deferred_optional_ids=deferred_optional_ids,
            )
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print("HOLD: cannot verify real purchasing evidence: " + str(exc),
                  file=sys.stderr)
            return 2
        if failures:
            for problem in failures[:20]:
                print("HOLD: " + problem, file=sys.stderr)
            if len(failures) > 20:
                print(f"HOLD: {len(failures) - 20} further evidence failures",
                      file=sys.stderr)
            return 2
        # A purchase receipt is not executable-source qualification. The
        # declared CI run must show all five required exact-revision jobs
        # completed successfully, not merely a successful workflow headline.
        if not verified_required_ci_jobs(
            evidence.get("source_ci_run_url"), checked_sha
        ):
            print("HOLD: exact-source Mac, Python, sanitizer, WROOM and Sense "
                  "CI jobs not all verified successful", file=sys.stderr)
            return 2
        # Count only physically identified stock against the signed BOM.
        # Receipt URLs and paid quantities alone do not prove board identity.
        for mismatch in stock_carrier_failures(evidence):
            print("HOLD: " + mismatch, file=sys.stderr)
            return 2
        if (not cost["calculation_complete_not_physical_approval"]
                or args.require_first_robot and not cost["within_prototype_cap"]
                or cost["awaiting_arrival_roles"]):
            print("HOLD: actual landed quotation, budget or received stock "
                  "has not cleared the purchase gates", file=sys.stderr)
            return 2
        linked_errors = linked_parent_checkout_failures(report, evidence)
        if linked_errors:
            print("HOLD: " + "; ".join(linked_errors), file=sys.stderr)
            return 2
        # The signed carrier identity must cover the ACTUAL purchased items.
        # A logical cap_power parent is not four physically purchased parts.
        by_role = (evidence.get("room_pod", {}), evidence.get("parts", {}))
        power_mode = evidence["costs"].get("power_package_mode")
        supplemental = evidence.get("supplemental_decisions", {})
        parent_power = evidence.get("parts", {}).get("cap_power", {})
        for line in evidence["costs"]["lines"]:
            role = line["role_key"]
            kind, ident = role.split(":", 1)
            if ident.startswith("cap_power:"):
                component = ident.split(":", 1)[1]
                if power_mode != "separate_components":
                    print("HOLD: mixed power kit and component purchase",
                          file=sys.stderr)
                    return 2
                if component == "polarized_battery_connector":
                    selected = parent_power.get("connector_selected_carrier", {})
                else:
                    decision = supplemental.get(component, {})
                    if decision.get("disposition") != "selected":
                        print("HOLD: power component is not selected: " + component,
                              file=sys.stderr)
                        return 2
                    selected = decision
            elif role in DC_COST_ROLES or role in DOCK_LINKED_COST_ROLES:
                selected = supplemental.get(ident, {})
                if selected.get("disposition") != "selected":
                    print("HOLD: linked part not selected for purchase: " + ident,
                          file=sys.stderr)
                    return 2
            else:
                selected = by_role[0 if kind == "station" else 1].get(ident, {})
            # A supplier can be a distributor (for example DigiKey) rather
            # than the carrier manufacturer; exact PCB revision still binds.
            if _ad_fruit_new_hardware(selected, 1) or _ad_fruit_new_hardware(line, 1):
                print("HOLD: new Adafruit purchase: " + role, file=sys.stderr)
                return 2
            if not quoted_carrier_matches_signed_role(line, selected):
                print("HOLD: quoted model/SKU, PCB revision or chosen retailer "
                      "differs from signed carrier: " + role, file=sys.stderr)
                return 2
            if role == POWER_PARENT_ROLE:
                if power_mode != "complete_kit":
                    print("HOLD: parent-plus-child power charges", file=sys.stderr)
                    return 2
        report = attach_verified_checkout_evidence(
            report, cost, evidence["costs"]
        )
        # Receipts, checkout and carrier matching can take time. The first
        # live PR read is not a lease: reject an approved cart if another
        # worker changed the canonical hardware or purchasing requirements.
        try:
            if checkout_sha() != checked_sha:
                print("HOLD: canonical purchasing branch advanced during purchasing verification",
                      file=sys.stderr)
                return 2
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print("HOLD: cannot recheck live purchasing revision: " + str(exc),
                  file=sys.stderr)
            return 2
    report = public_purchase_view(
        report, live_receipts_verified=(args.require_release or args.require_first_robot)
    )
    if args.format == "landed-cost-json":
        print(json.dumps(cost, indent=2))
    elif args.format == "landed-cost-markdown":
        print(cost_quote_markdown(cost), end="")
    elif args.format == "csv":
        print(render_csv(report), end="")
    elif args.format == "markdown":
        print(render_markdown(report), end="")
    elif args.format in ("order-review-json", "order-review-markdown"):
        try:
            review = first_robot_order_review(plan, report)
        except ValueError as exc:
            parser.error(str(exc))
        if args.format == "order-review-json":
            print(json.dumps(review, indent=2))
        else:
            print(render_first_robot_order_review(review), end="")
    elif args.format == "first-robot-json":
        print(json.dumps(first_robot_projection(report), indent=2))
    elif args.format == "first-robot-markdown":
        print(render_first_robot_markdown(report), end="")
    elif args.format == "pilot-samples-json":
        print(json.dumps(first_robot_pilot_samples(report), indent=2))
    elif args.format == "pilot-samples-markdown":
        print(render_first_robot_pilot_samples(report), end="")
    elif args.format == "pilot-cart-json":
        print(json.dumps(pilot_supplier_cart(report), indent=2))
    elif args.format == "pilot-cart-markdown":
        print(render_pilot_supplier_cart(report), end="")
    elif args.format == "pilot-landed-cost-json":
        print(json.dumps(pilot_landed_cost(report, evidence), indent=2))
    elif args.format == "pilot-landed-cost-markdown":
        print("# First-unit samples only: current delivered quote")
        print(cost_quote_markdown(pilot_landed_cost(report, evidence)), end="")
    else:
        print(json.dumps(report, indent=2))
    return 2 if args.require_release and not report["order_released"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
