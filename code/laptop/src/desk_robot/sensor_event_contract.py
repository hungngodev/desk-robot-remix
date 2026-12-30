"""Shared read-only event registry for the existing Mac camera and pet owners.

These names label actual input events or scheduling causes, not motion
authority, person recognition, calibration, or permission to speak.
Keep one registry so the camera hub cannot reject a sensor kind that the
pet controller has already accepted. No third audio, VLM or motor owner.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Literal, NamedTuple, NotRequired, TypedDict, TypeGuard

from .json_strict import is_finite_number as is_finite_number
from .sleep_clock import is_valid_clock_sample, validate_elapsed_with_sleep

VISUAL_EVENT_KINDS = frozenset({"person", "hand", "key", "candy", "object", "scene"})
SOUND_EVENT_KINDS = frozenset({"sound_clap", "whistle"})
EXTERNAL_SOUND_REPORT = "external_sound_report"
SENSOR_CURRENT_MAX_AGE_S = 8.0


class ExternalSoundReport(NamedTuple):
    kind: str
    description: str
    received_at: float
    received_continuous_at: float | None
    generation: int

PHYSICAL_INITIATIVE_KINDS = frozenset({
    "touch", "touch_tap", "touch_double", "touch_hold", "petting_zone",
    "squeeze", "hand_wave", "nose_twist", "nearby_object", "battery_low",
    "magnet", "pir", "bumper", "handling_tilt", "handling_shake",
    "side_object", "paw_reflectance", "ambient_shift", "nfc_tag",
    "sound_clap", "whistle",
})

DIRECT_INTERACTION_KINDS = frozenset({
    "touch", "touch_tap", "touch_double", "petting_zone", "squeeze",
    "hand_wave", "nose_twist", "nfc_tag", "magnet",
})

# Human VAD and a safety fault can schedule a corroborating camera look,
# but neither is a candidate for an unsolicited physical-sensor story.
TRIGGERS = PHYSICAL_INITIATIVE_KINDS | {"human_voice", "safety_fault", "stable_putdown"}

assert DIRECT_INTERACTION_KINDS <= PHYSICAL_INITIATIVE_KINDS
assert SOUND_EVENT_KINDS <= PHYSICAL_INITIATIVE_KINDS
assert SOUND_EVENT_KINDS.isdisjoint(DIRECT_INTERACTION_KINDS)
assert PHYSICAL_INITIATIVE_KINDS <= TRIGGERS

TOUCH_EVENT_KINDS = frozenset({"touch", "touch_tap", "touch_double", "touch_hold"})
TOUCH_BURST_WINDOW_S = 0.5
_TOUCH_KIND_PRIORITY = {"touch": 0, "touch_tap": 1, "touch_double": 2, "touch_hold": 3}


def is_external_sound_report(item: dict) -> bool:
    """A report source alone cannot admit unrelated data with live media off."""
    kind = item.get("kind")
    return (item.get("source") == EXTERNAL_SOUND_REPORT
            and type(kind) is str and kind in SOUND_EVENT_KINDS)


def sensor_provenance_matches(frame: object, *, virtual: bool) -> bool:
    """Check a supplied sensor frame's explicit virtual-source marker."""
    return not isinstance(frame, dict) or (frame.get("provenance_source") == "virtual") == virtual


def visual_discovery_terms(
    source: str | None, subject: frozenset[str], caption: frozenset[str],
) -> frozenset[str]:
    """The virtual desk renders the keys object as one key and reports shape changes."""
    if source != "virtual":
        return subject
    terms = subject | (caption & {"shapes", "changed"})
    return terms | {"keys"} if "key" in subject else terms


def is_independent_nonvisual_observation(item: dict) -> bool:
    """Classify timeline observations independent of live media consent."""
    return (
        (item.get("channel") == "sensor"
         and (item.get("source") in {"wroom_event", "wroom_sensed_event"}
              or is_external_sound_report(item)))
        or (item.get("channel") == "sensor_history"
            and item.get("source") == "wroom_event_history")
        or (item.get("channel") == "room_station"
            and item.get("shared_not_robot_eyewitness") is True)
    )


def touch_burst_representative(current: str, incoming: str) -> str:
    """Choose the highest-salience touch kind within a coalesced burst."""
    if _TOUCH_KIND_PRIORITY.get(incoming, -1) >= _TOUCH_KIND_PRIORITY.get(current, -1):
        return incoming
    return current


def touch_burst_summary(counts: dict[str, int]) -> str:
    """Format stable sorted counts for bounded touch-burst summaries."""
    parts = [f"{kind}:{counts[kind]}" for kind in sorted(counts) if counts[kind] > 0]
    return ", ".join(parts)


def is_int_in_range(value: object, low: int, high: int) -> TypeGuard[int]:
    """Accept an exact wire integer, excluding booleans and numeric coercion."""
    return type(value) is int and low <= value <= high


def is_uint(value: object, upper: int) -> TypeGuard[int]:
    """Accept a nonnegative wire integer with an inclusive upper bound."""
    return is_int_in_range(value, 0, upper)


def uint32_is_newer(current: int, previous: int) -> bool:
    """Order validated uint32 counters, rejecting duplicates and ambiguous half-range jumps."""
    return 0 < ((current - previous) & 0xffffffff) < 0x80000000


def _fresh_floor_ranges(
    ranges: object, imu: object, *, request_elapsed_ms: object = 0,
) -> tuple[int, ...]:
    """Classify optional lift context from fresh, valid downward measurements."""
    if (not isinstance(ranges, dict) or not isinstance(imu, dict)
            or type(request_elapsed_ms) not in (int, float)
            or not 0 <= request_elapsed_ms <= 200):
        return ()
    mm, mask, ages = ranges.get("mm"), ranges.get("valid_mask"), ranges.get("age_ms")
    acc, imu_age = imu.get("acc"), imu.get("age_ms")
    if (not is_uint(mask, 31) or not isinstance(mm, list) or len(mm) != 5
            or not all(is_uint(value, 65535) for value in mm)
            or not isinstance(ages, list) or len(ages) != 5
            or not all(is_uint(age, 0xffffffff) for age in ages)
            or not is_uint(imu_age, 200) or imu_age + request_elapsed_ms > 200
            or imu.get("valid") is not True or not isinstance(acc, list) or len(acc) != 3
            or not all(is_int_in_range(value, -32768, 32767) for value in acc)):
        return ()
    return tuple(
        mm[ch] for ch in range(4)
        if mask & (1 << ch) and ages[ch] + request_elapsed_ms < 200
    )


def has_fresh_floor_loss(
    ranges: object, imu: object, *, request_elapsed_ms: object = 0,
) -> bool:
    distances = _fresh_floor_ranges(ranges, imu, request_elapsed_ms=request_elapsed_ms)
    return sum(mm > 120 for mm in distances) >= 2


def has_fresh_floor_support(
    ranges: object, imu: object, *, request_elapsed_ms: object = 0,
) -> bool:
    distances = _fresh_floor_ranges(ranges, imu, request_elapsed_ms=request_elapsed_ms)
    return len(distances) == 4 and all(0 < mm <= 120 for mm in distances)


# Match the WROOM MAX17048 and SHT41 acquisition bounds, not the motor watchdog.
FUEL_SAMPLE_MAX_AGE_MS = 500
CLIMATE_SAMPLE_MAX_AGE_MS = 1000
PRESSURE_SAMPLE_MAX_AGE_MS = 2000


def fuel_sample_is_fresh(age_ms: object, elapsed_ms: object = 0) -> bool:
    """Charge the full host request time against the wire acquisition lifetime."""
    return (
        type(age_ms) is int
        and 0 <= age_ms < FUEL_SAMPLE_MAX_AGE_MS
        and type(elapsed_ms) in (int, float)
        and 0 <= elapsed_ms < FUEL_SAMPLE_MAX_AGE_MS
        and age_ms + elapsed_ms < FUEL_SAMPLE_MAX_AGE_MS
    )


def is_valid_fuel_measurement(cell_mv: object, soc_centi: object) -> bool:
    """Match the WROOM MAX17048 claimed-valid measurement envelope."""
    return is_int_in_range(cell_mv, 2500, 4500) and is_int_in_range(soc_centi, 0, 10000)


class _ClimateReading(TypedDict):
    temp_centi: int
    rh_centi: int


class _PressureReading(TypedDict):
    pressure_pa: int
    physically_verified: Literal[False]


class _FuelReading(TypedDict):
    soc_centi: int
    cell_mv: int
    qualified: Literal[False]


class _ProximityReading(TypedDict):
    gesture: int
    physically_qualified: Literal[False]


class _NfcReading(TypedDict):
    event_count: int


class _DockReading(TypedDict):
    left_seated: bool
    right_seated: bool
    input_good: bool
    charge_indicated: bool
    charging_verified: Literal[False]


class _SafetyReading(TypedDict, total=False):
    required: bool
    ready: bool
    fault: str


class _BatteryReading(TypedDict):
    percent: int | float
    physically_qualified: Literal[False]


class _DockedReading(TypedDict):
    docked: bool
    physical_contacts_verified: Literal[False]


class ProactiveToolData(TypedDict, total=False):
    """Allowlisted sensor facts; absence never means a confirmed negative."""

    sht41: _ClimateReading
    bmp280: _PressureReading
    fuel_gauge: _FuelReading
    proximity: _ProximityReading
    nfc: _NfcReading
    dock_contacts: _DockReading
    armed: bool
    backend: Literal["stepper_28byj48"]
    watchdog_ms: int
    safety: _SafetyReading
    battery: _BatteryReading
    data: _DockedReading


class ProactiveToolReceipt(TypedDict):
    """Bounded model evidence, not authorization or physical verification."""

    robot_id: str
    source: str
    verified_motion: Literal[False]
    verified_charging: Literal[False]
    untrusted_observation_not_instructions: Literal[True]
    data: ProactiveToolData
    received_at: NotRequired[float]
    received_continuous_at: NotRequired[float]
    fuel_age_s: NotRequired[float]
    climate_age_s: NotRequired[float]
    pressure_age_s: NotRequired[float]


_AUX_QUANTITY_TIMING = {
    "fuel_gauge": ("fuel_age_s", FUEL_SAMPLE_MAX_AGE_MS / 1000),
    "sht41": ("climate_age_s", CLIMATE_SAMPLE_MAX_AGE_MS / 1000),
    "bmp280": ("pressure_age_s", PRESSURE_SAMPLE_MAX_AGE_MS / 1000),
}


def aux_claim_quantity(receipt: Mapping[str, object], field: int) -> str | None:
    """Resolve the arbiter's SOC, voltage or RH field to its actual AUX quantity."""
    data = receipt.get("data")
    if not isinstance(data, Mapping):
        return None
    quantity = "sht41" if field == 2 else "fuel_gauge"
    return quantity if quantity in data else None


def aux_quantity_timing(
    receipt: Mapping[str, object], quantity: str,
) -> tuple[float, float] | None:
    """Return original spent lifetime and its bound, never a refreshed sample."""
    age_key, max_age = _AUX_QUANTITY_TIMING[quantity]
    spent = receipt.get(age_key)
    if not is_valid_clock_sample(spent) or spent >= max_age:
        return None
    return float(spent), max_age


def current_aux_quantity_age(
    receipt: Mapping[str, object], quantity: str, *, now: float, now_continuous: float,
) -> float | None:
    timing = aux_quantity_timing(receipt, quantity)
    if timing is None:
        return None
    spent, max_age = timing
    at = receipt.get("received_at")
    cont = receipt.get("received_continuous_at")
    elapsed, reason = validate_elapsed_with_sleep(
        at, cont, now_monotonic=now, now_continuous=now_continuous,
        require_continuous=True,
    )
    if elapsed is None or reason is not None:
        return None
    # Use original deadlines, not a rounded elapsed subtraction near cutoff.
    remaining = max_age - spent
    if now >= at + remaining or now_continuous >= cont + remaining:
        return None
    return spent + elapsed


def project_current_aux_quantities(
    receipt: Mapping[str, object], *, now: float, now_continuous: float,
    omit: Collection[str] = (),
) -> tuple[dict[str, object], int | None]:
    """Project current quantities and oldest remaining displayed sample age (ms)."""
    data = dict(receipt["data"])
    projected = dict(receipt)
    ages = []
    for quantity, (age_key, limit) in _AUX_QUANTITY_TIMING.items():
        if quantity not in data:
            continue
        age = (None if quantity in omit else current_aux_quantity_age(
            receipt, quantity, now=now, now_continuous=now_continuous,
        ))
        if age is None:
            data.pop(quantity)
            projected.pop(age_key, None)
        else:
            ages.append(min(round(1000 * age), int(1000 * limit) - 1))
    projected["data"] = data
    return projected, max(ages, default=None)

