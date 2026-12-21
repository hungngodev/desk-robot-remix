"""Strict read-only VL53L0X optical quality provenance for eight mux lanes.

Uses raw 9.7 fixed point MCPS words from an existing WROOM range conversion.
Never treats an optical sample as motion clearance, charging proof, distance
calibration or a source of instructions.
"""
from __future__ import annotations

import math

from .sensor_event_contract import is_uint

# Wire diagnostic limits, checked against the compiled WROOM helpers.
# Critical lanes can have stricter per-robot local clearance calibration.
_CRITICAL_EXPIRY_MS = 200
_SIDE_EXPIRY_MS = 351
_MIN_SIGNAL_97 = 32


def validate_optics(data: object, robot_id: str, *, elapsed_ms: float | None = None) -> dict:
    if (type(robot_id) is not str or not robot_id.strip()
            or robot_id.strip() != robot_id or not isinstance(data, dict)
            or type(data.get("robot_id")) is not str
            or data["robot_id"] != robot_id):
        raise ValueError("Optical diagnostics robot identity mismatch")
    optics = data.get("optics")
    if not isinstance(optics, dict):
        raise ValueError("Missing WROOM optical diagnostics")
    # The existing WROOM wire format carries only VL53L0X Q9.7 words.
    # Never silently strip a replacement model or self-claimed qualification.
    if optics.keys() - {
        "ambient_97", "signal_97", "age_ms", "present_mask", "valid_mask",
        "physical_qualified", "motor_authorized",
    }:
        raise ValueError("Unexpected optical diagnostic fields")
    if (optics.get("motor_authorized") is not False
            or optics.get("physical_qualified") is not False):
        raise ValueError("Optical diagnostics cannot authorize motors or qualification")
    present = optics.get("present_mask")
    valid = optics.get("valid_mask")
    if (not is_uint(present, 255) or not is_uint(valid, 255)
            or valid & ~present):
        raise ValueError("Invalid optical mask provenance")
    raw = {}
    for field, max_value in (
        ("ambient_97", 65535), ("signal_97", 65535),
        ("age_ms", 4294967295),
    ):
        values = optics.get(field)
        if type(values) is not list or len(values) != 8:
            raise ValueError(f"Missing or invalid eight channel {field}")
        # Validate the immutable snapshot we return, not the mutable input.
        snapshot = tuple(values)
        if len(snapshot) != 8 or any(not is_uint(value, max_value) for value in snapshot):
            raise ValueError(f"Missing or invalid eight channel {field}")
        raw[field] = snapshot
    for channel, age in enumerate(raw["age_ms"]):
        if not (present & (1 << channel)) and any(
                raw[field][channel] for field in raw):
            raise ValueError("Absent optical lane contains sample data")
        expiry_ms = _CRITICAL_EXPIRY_MS if channel < 5 else _SIDE_EXPIRY_MS
        if valid & (1 << channel) and age >= expiry_ms:
            raise ValueError("Stale optical sample marked valid")
        # Match the pinned WROOM driver minimum: 0.25 Mcps in Q9.7.
        if valid & (1 << channel) and raw["signal_97"][channel] < _MIN_SIGNAL_97:
            raise ValueError("Weak optical sample marked valid")
    extra: dict[str, object] = {}
    if elapsed_ms is not None:
        clock_valid = (
            type(elapsed_ms) in (int, float)
            and math.isfinite(elapsed_ms)
            and elapsed_ms >= 0
        )
        host_valid = 0
        host_ages: list[int] = []
        for channel, age in enumerate(raw["age_ms"]):
            expiry_ms = _CRITICAL_EXPIRY_MS if channel < 5 else _SIDE_EXPIRY_MS
            if clock_valid:
                bounded = min(4294967295, age + math.ceil(elapsed_ms))
                host_ages.append(bounded)
                if (valid & (1 << channel)) and age + elapsed_ms < expiry_ms:
                    host_valid |= 1 << channel
            else:
                host_ages.append(4294967295)
        extra["host_valid_mask"] = host_valid
        extra["host_age_ms"] = tuple(host_ages)
    return {
        "robot_id": robot_id,
        "optics": {
            **raw,
            "present_mask": present,
            "valid_mask": valid,
            **extra,
            "physical_qualified": False,
            "motor_authorized": False,
            "raw_97_mcps_not_calibrated": True,
        },
    }
