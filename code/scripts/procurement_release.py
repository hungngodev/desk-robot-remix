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
import io
import json
import sys
from collections.abc import Iterable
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
    inventory_installation_allocation,
    sum_line_cost_cents,
)
from procurement_policy import adafruit_new_hardware as _ad_fruit_new_hardware
from procurement_policy import selected_sensor_identity_matches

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


def _count(v: object, name: str) -> int:
    if type(v) is not int or v < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    if v > MAX_ACCOUNTING_UNITS:
        raise ValueError(f"{name} exceeds {MAX_ACCOUNTING_UNITS} unit bound")
    return v



_evidence_https_url = evidence_https_url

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


def _historical_usd_cents(value: int | float | Decimal, label: str) -> int:
    """Convert legacy numeric constants at the boundary, never round money."""
    if type(value) not in (int, float, Decimal):
        raise ValueError(f"{label}: expected numeric USD")
    amount = cents(str(value) if type(value) is float else value, label)
    if amount > 10_000_000:
        raise ValueError(f"{label}: exceeds historical USD bound")
    return amount


def _read_prior_paid_ledger() -> dict:
    """Read the canonical reviewed payment ledger independently of archived bom.json."""
    data = json.loads(
        (PLAN.parent / "prior-paid-ledger.json").read_text(encoding="utf-8"),
        parse_float=Decimal,
        parse_constant=_reject_json_constant,
        object_pairs_hook=_unique_json_object,
    )
    if not isinstance(data, dict):
        raise ValueError("Prior paid ledger must be an object")
    return data


def _documented_prior_spend_baseline(reference: dict | None = None) -> dict:
    """Known paid receipt is a floor, never a completed historical register."""
    if reference is None:
        reference = _read_prior_paid_ledger()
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


def _order_listing_package_projection(source: dict, requested: int) -> dict:
    """Use exact selected listing packs; retain unit quotes for comparison."""
    quote = source.get("quote")
    if not isinstance(quote, dict):
        quote = {}
    listing_identity = (source.get("vendor"), source.get("sku"), source.get("product_url"))
    known_multipack = (
        listing_identity in _KNOWN_MULTIPACK_LISTING_IDENTITIES
        or source.get("product_url") in _KNOWN_MULTIPACK_LISTING_URLS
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
    if set(linked_plan) != set(SUPPLEMENTAL_DECISIONS) or len(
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
            optional = (scope == "station" and ident in CONDITIONAL_ROOM_PER_STATION
                        and part.get("purchase_status") == "conditional_optional")
            if optional:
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
            candidate = PILOT_SAMPLE_PRODUCTS.get(ident)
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
    for ident, (parent, fleet_units) in SUPPLEMENTAL_DECISIONS.items():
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
        quantity = (fleet_units // (5 if parent in ALL_PET_PER_ROBOT else 1)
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
    projection = first_robot_projection(report)
    owners = {row["id"]: row for row in
              [*projection["roles"], *projection["linked_decisions"]]}
    for row in [*roles, *decisions]:
        owner = owners.get(row["id"], {})
        for field in ("implementation_source", "implementation_test"):
            path = owner.get(field)
            if (not isinstance(path, str) or not path
                    or Path(path).is_absolute() or ".." in Path(path).parts
                    or not (ROOT / path).is_file()
                    or ROOT.resolve() not in (ROOT / path).resolve().parents):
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
            package = _order_listing_package_projection(row, quantity)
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
                {**row, "quote": {}}, quantity
            )
            incomplete_quote_roles.append(row["cost_role_key"])
    subtotal = sum(line["line_price_cents"] for line in lines)
    prior = _documented_prior_spend_baseline()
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

# Package metadata is valid only for the exact listing identity it documents.
_PILOT_PACKAGE_SOURCE_IDENTITIES = {
    ident: source[1:4] for ident, source in PILOT_SAMPLE_PRODUCTS.items()
}
_KNOWN_MULTIPACK_LISTING_IDENTITIES = frozenset(
    source[1:4]
    for source in PILOT_SAMPLE_PRODUCTS.values()
    if len(source) > 6 and isinstance(source[6], dict)
    and type(source[6].get("units_per_package")) is int
    and source[6]["units_per_package"] > 1
)
_KNOWN_MULTIPACK_LISTING_URLS = frozenset(
    ident[2] for ident in _KNOWN_MULTIPACK_LISTING_IDENTITIES
)


def _historical_pilot_budget(sample_subtotal_usd: float) -> dict:
    """Display earlier reported spending without inventing a landed checkout.

    The reviewed prior-paid ledger supplies the historical budget baseline.
    It is NOT proof of a delivered quote, qualified part, or permission to order.
    """
    try:
        reference = _read_prior_paid_ledger()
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


def _pilot_package_projection(ident: str, source: tuple | None, requested: int) -> dict:
    """Project historical pack contents without recording an order or receipt."""
    package = source[6] if (
        source and len(source) > 6
        and source[1:4] == _PILOT_PACKAGE_SOURCE_IDENTITIES.get(ident)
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


def first_robot_pilot_samples(report: dict) -> dict:
    """Separate purchasing low-voltage bench samples from production release.

    An exact named module can be a test sample even before final acceptance.
    It must NOT be called fit, movement or charging qualified. Source-lock
    both ID and name so a substituted chip cannot inherit permission.
    """
    one = first_robot_projection(report)
    decisions = []
    for part in one["roles"]:
        ident, remaining = part["id"], part["conditional_remaining"]
        source = PILOT_SAMPLE_PRODUCTS.get(ident)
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
            **_pilot_package_projection(ident, source, qty),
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
        "historical_first_unit_budget": _historical_pilot_budget(subtotal),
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


def pilot_supplier_cart(report: dict) -> dict:
    """Exact-source first-robot evaluation cart; never a whole robot release."""
    pilot = first_robot_pilot_samples(report)
    # Expose a real repository owner and test for each proposed sample. This
    # is traceability, not proof the test ran or the exact PCB works.
    ownership = json.loads(
        (ROOT / "docs/hardware/full-63-role-source-ownership.json").read_text(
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
            full = (ROOT / relative).resolve()
            if (not full.is_relative_to(ROOT.resolve()) or not full.is_file()):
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



def pilot_landed_cost(report: dict, evidence: dict) -> dict:
    """Price ALL exact pilot samples, not the separate ToF evaluation scope.

    This quote worksheet never grants permission to buy, move or charge a
    complete robot. Its current stock/price evidence and seller charges are
    required before displaying a payable total. Sample ownership remains
    controlled by the canonical plan and cannot be inferred from a receipt.
    """
    cart = pilot_supplier_cart(report)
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
            def _canonical_url(raw: object) -> tuple[str, str, int, str] | None:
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
            stock_key = _canonical_url(stock_url)
            expected_key = _canonical_url(selected["product_url"])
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
                            and parsed_date <= date.today()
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
        baseline = _documented_prior_spend_baseline()
        cost["documented_prior_paid_minimum_cents"] = baseline["known_paid_cents"]
        if _confirmed_first_unit_prior_payment_missing(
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


def render_pilot_supplier_cart(report: dict) -> str:
    """A single copyable purchase worksheet for bench samples."""
    cart = pilot_supplier_cart(report)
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


def render_first_robot_pilot_samples(report: dict) -> str:
    """Two visible lists, with source-locked bench samples and all holds."""
    p = first_robot_pilot_samples(report)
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


def render_first_robot_markdown(report: dict) -> str:
    """Exactly two source-derived lists for the first complete robot."""
    projection = first_robot_projection(report)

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

def _purchase_rows(report: dict):
    for row in report["robots"]:
        yield "pet or dock", row
    for row in report["room_pod"]:
        yield "shared station", row


def render_csv(report: dict) -> str:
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
    linked_roles = selected_linked_cost_roles(report)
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


def render_markdown(report: dict) -> str:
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
        linked_roles = selected_linked_cost_roles(report)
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


# The dock is included in one-unit parent roles; linked subassemblies are
# selected pieces of those roles, never additional automatic order quantities.
DOCK_COST_ROLES = frozenset({
    "dock_ir_receivers", "dock_ir_beacon_controller",
    "dock_ir_emitter_channels", "dock_contacts", "dock_fixture",
})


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


DC_COST_ROLES = {
    "robot:" + ident: SUPPLEMENTAL_DECISIONS[ident][1]
    for ident in ("n20_motor_candidate", "drv8833_driver_candidate")
}


DOCK_LINKED_COST_ROLES = {
    "dock:" + ident: SUPPLEMENTAL_DECISIONS[ident][1]
    for ident in ("dock_5v_adapter", "dock_ir_transistor_channels")
}


def selected_linked_cost_roles(report: dict) -> dict:
    """Charge replacements or separately sourced dock pieces, not station aliases."""
    selected = dict(DC_COST_ROLES) if report.get("physical_motor_variant_in_cart") == "dc" else {}
    for detail in report.get("supplemental_decisions", []):
        role = "dock:" + detail["id"]
        if (role in DOCK_LINKED_COST_ROLES and detail.get("reviewed") is True
                and detail.get("disposition") in ("selected", "reuse_existing")):
            selected[role] = DOCK_LINKED_COST_ROLES[role]
    return selected


def cost_requirements(report: dict, scope: str) -> tuple[dict, dict]:
    """Derive payable part counts from the same canonical quantity owner."""
    if scope == "evaluation":
        keys = ("robot:cliff_obstacle", "robot:i2c_mux")
        return dict.fromkeys(keys, 1), dict.fromkeys(keys, "robot")
    if scope == "first_robot":
        entries = (
            (row["id"], row["prototype_target"], row["scope"])
            for row in first_robot_projection(report)["roles"]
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
    for role, fleet_quantity in selected_linked_cost_roles(report).items():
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



def stock_carrier_failures(evidence: dict) -> list[str]:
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
            elif role in DC_COST_ROLES or role in DOCK_LINKED_COST_ROLES:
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


def linked_parent_checkout_failures(report: dict, evidence: dict) -> list[str]:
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
        if parent in REQUIRED_ROOM_PER_STATION or parent in CONDITIONAL_ROOM_PER_STATION:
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
        elif "dock:" + ident in DOCK_LINKED_COST_ROLES:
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
                for acc_id in DOCK_POWER_CORD_ACCESSORIES:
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


def _evaluation_identity_assessment(values: dict, required: dict) -> dict:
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
        selected_source = PILOT_SAMPLE_PRODUCTS.get(short) if role_key in required else None
        expected_storefront = (
            _pilot_checkout_seller_candidate(selected_source[3])
            if selected_source is not None else None
        )
        stock_ok = False
        if selected_source is not None and isinstance(stock_url, str):
            try:
                stock_parts = urlsplit(stock_url.strip())
                expected_parts = urlsplit(selected_source[3])
                stock_ok = (
                    stock_parts.scheme.lower() == expected_parts.scheme.lower()
                    and (stock_parts.hostname or "").lower()
                    == (expected_parts.hostname or "").lower()
                    and (stock_parts.path.rstrip("/") or "/")
                    == (expected_parts.path.rstrip("/") or "/")
                )
            except ValueError:
                stock_ok = False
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


def cost_quote(report: dict, evidence: dict, scope: str) -> dict:
    required, categories = cost_requirements(report, scope)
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
            baseline = _documented_prior_spend_baseline()
            cost["documented_prior_paid_minimum_cents"] = baseline["known_paid_cents"]
            missing_payment = _confirmed_first_unit_prior_payment_missing(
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
        cost.update(_evaluation_identity_assessment(values, required))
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
    report: dict, cost: dict, cost_evidence: dict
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
    linked_roles = selected_linked_cost_roles(output)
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
        required, categories = cost_requirements(output, scope)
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


def cost_quote_markdown(cost: dict) -> str:
    """Show accurate totals only when all needed quote inputs are present."""
    def amount(value: int | None) -> str:
        if value is None:
            return "unknown"
        sign = "-" if value < 0 else ""
        absolute = abs(value)
        return f"{sign}\u0024{absolute // 100}.{absolute % 100:02d}"
    complete = cost["calculation_complete_not_physical_approval"]
    prior_paid = amount(cost["prior_paid_orders_cents"])
    if cost["scope"] != "fleet" and cost["prior_paid_orders_cents"] is None:
        minimum = cost.get("documented_prior_paid_minimum_cents")
        if type(minimum) is int:
            prior_paid = "unknown (confirmed minimum " + amount(minimum) + ")"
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
        "Payable now: " + amount(payable),
        "Previously paid: " + prior_paid,
        ("Cumulative fleet spending: " if fleet_scope
         else "Cumulative prototype spending: ") + amount(cumulative),
        (f"First-unit {cap_label} cap does not apply to a five-robot fleet quote."
         if fleet_scope else
         f"Remaining under prototype {cap_label} cap: " + amount(remaining)),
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
        shown = (amount(subtotal)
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
                + amount(allocated.get(category))
            )
    if (not fleet_scope and cumulative is not None
            and not cost["within_prototype_cap"]):
        lines.append("HOLD: cumulative prototype spending exceeds the "
                     + amount(cost["prototype_cap_cents"]) + " cap")
    if complete:
        lines.extend(_reviewed_pack_surplus_summary(cost))
    for supplier, total in cost["seller_payable_cents"].items():
        # Seller strings are evidence inputs, not trusted Markdown.
        safe_name = str(supplier).replace("\n", " ").replace("\r", " ").strip()
        prefix = "Supplier " if complete else "Partial supplier quote "
        lines.append(prefix + safe_name + ": " + amount(total))
    for problem in cost["errors"]:
        lines.append("HOLD: " + problem)
    return "\n".join(lines) + "\n"


_unique_json_object = make_unique_pairs_hook("duplicate object key: ")
_finite_json_float = make_finite_float_parser("JSON number overflows finite range: ")
_reject_json_constant = make_nonfinite_rejector("nonstandard JSON numeric constant: ")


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
