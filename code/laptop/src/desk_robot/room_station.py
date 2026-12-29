"""One shared, opt-in USB room sensor feed, not a motor/speaker authority.

Station firmware is the only source of physical data. This decoder checks
framing, source identity, monotonic sample ages, counters and sensor units.
Every connection owns a fresh decoder epoch. USB serial is not cryptographic
device authentication and no observation can establish person identity.
"""
from __future__ import annotations

import asyncio
import json
import math
import secrets
import threading
import time
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Callable

from .json_strict import is_finite_number, make_nonfinite_rejector, make_unique_pairs_hook
from .sensor_event_contract import is_uint, uint32_is_newer
from .serial_device import is_local_serial_path, require_local_serial_device
from .sleep_clock import ClockStamp, continuous_monotonic, is_valid_clock_sample
from .soil_calibration import SoilCalibration

STATION = "room-pod-01"
ROOM_OBSERVATION_SOURCE = "local_usb_shared_station_observation_not_identity"
MAX_FRAME_BYTES = 4096
# Per-port unpredictable causal marker. A delayed USB JSON frame written
# before this challenge must never inherit a fresh Mac receive timestamp.
USB_SYNC_TIMEOUT_S = 3.0
# The source of each report must postdate an ACK within this bounded window.
USB_POST_SYNC_FRAME_TIMEOUT_S = 2.5
UINT32 = 0xffffffff
# Mac receive time limits impossible station uptime advances on one USB epoch.
# 0.1% clock drift plus 3s scheduling slack; not a physical timing claim.
MAX_STATION_CLOCK_LEAD_S = 3.0
STATION_CLOCK_DRIFT_RATIO = 0.001
MAX_AGES_MS = {"scd40": 8500, "bme688": 3000, "ld2410c": 3000,
               "soil": 3000, "amg8833": 3000}
SENSORS = tuple(MAX_AGES_MS)


@dataclass(slots=True)
class _ConversionDeadline:
    stamp: ClockStamp


_ReadBounds = Callable[[], dict[str, ClockStamp | None]]


@dataclass(frozen=True)
class RoomObservation:
    seq: int
    at_ms: int
    received_at: float
    readings: dict
    summary: str
    # Explicitly separate from the per-pet camera or sensed-human memory.
    source: str = ROOM_OBSERVATION_SOURCE
    motion_authorized: bool = False
    charging_authorized: bool = False
    person_identified: bool = False
    # The USB frame station field is validated above; this is protocol
    # provenance, not cryptographic authentication of the attached station.
    station_id: str = STATION
    sensor_ages_ms: dict[str, int] | None = field(default=None, repr=False, compare=False)
    soil_calibration: SoilCalibration | None = field(default=None, repr=False, compare=False)
    sensor_deadlines: dict[str, float] = field(default_factory=dict, repr=False, compare=False)
    received_continuous_at: float | None = field(default=None, repr=False, compare=False)
    sensor_continuous_deadlines: dict[str, float] = field(
        default_factory=dict, repr=False, compare=False,
    )
    acquisition_consent_generation: int | None = field(default=None, repr=False, compare=False)
    acquisition_connection_epoch: int | None = field(default=None, repr=False, compare=False)
    scd40_asc_enabled: bool | None = field(default=None, repr=False, compare=False)
    scd40_asc_verified: bool = field(default=False, repr=False, compare=False)
    sensor_revoked_acquisitions_ms: dict[str, int] = field(
        default_factory=dict, repr=False, compare=False,
    )
    # Private validity read, not part of the detached measurement snapshot.
    # A copied observation retains this read-only view of its conversions.
    _read_sensor_bounds: _ReadBounds | None = field(default=None, repr=False, compare=False)
    _admit_bounds: Callable[[], tuple[dict[str, int], _ReadBounds]] | None = field(
        default=None, repr=False, compare=False,
    )

    def admit(self) -> RoomObservation:
        """Publish revocations only after the runtime accepts the acquisition scope."""
        if self._admit_bounds is None:
            return self
        markers, read = self._admit_bounds()
        return replace(
            self, sensor_revoked_acquisitions_ms=markers, _read_sensor_bounds=read,
            _admit_bounds=None,
        )


_pairs = make_unique_pairs_hook("Duplicate room station JSON property: ")
_reject_constant = make_nonfinite_rejector("Nonfinite room JSON token ")


def _uint(value: object) -> int:
    if not is_uint(value, UINT32):
        raise ValueError("Room counter or sample timestamp is not a uint32")
    return value


def _number(value: object, low: float, high: float) -> float:
    if not is_finite_number(value):
        raise ValueError("Invalid room sensor number")
    if not low <= value <= high:
        raise ValueError("Room sensor reading out of range")
    return float(value)


def _value(data: dict, field: str, low: float, high: float) -> float:
    if field not in data:
        raise ValueError(f"Missing room sensor field {field}")
    return _number(data[field], low, high)


def _boolean(data: dict, field: str) -> None:
    if type(data.get(field)) is not bool:
        raise ValueError(f"Invalid room sensor boolean {field}")


def _valid_reading(sensor: str, data: dict, clock: int) -> bool:
    if not isinstance(data, dict):
        raise ValueError("Invalid room sensor object")
    _boolean(data, "valid")
    if sensor == "soil" and "moisture_valid" in data:
        _boolean(data, "moisture_valid")
    if data["valid"] is False:
        allowed = {"valid"}
        if sensor == "soil" and data.get("moisture_valid") is False:
            allowed.add("moisture_valid")
        if set(data) != allowed:
            raise ValueError("Invalid sensor cannot claim measurements")
        return False
    timestamp = _uint(data.get("sample_ms"))
    age = (clock - timestamp) & UINT32
    if age > MAX_AGES_MS[sensor]:
        raise ValueError(f"Stale {sensor} physical sample")
    fields = {
        "scd40": {"co2_ppm", "temp_c", "humidity_pct"},
        "bme688": {"temp_c", "humidity_pct", "pressure_pa", "gas_ohms"},
        "ld2410c": {"presence", "stationary", "moving",
                    "stationary_cm", "moving_cm"},
        "soil": {"raw_adc"},
        "amg8833": {"pixels_c"},
    }[sensor]
    if sensor == "soil" and "moisture_valid" in data:
        fields = fields | {"moisture_valid"}
    if sensor == "bme688":
        extra_bme = set(data) - ({"valid", "sample_ms"} | fields)
        if not extra_bme <= {"address", "variant_id"}:
            raise ValueError("Unknown or missing bme688 measurement field")
        if not ({"valid", "sample_ms"} | fields) <= set(data):
            raise ValueError("Unknown or missing bme688 measurement field")
        if "address" in data and (
            type(data["address"]) is not int or data["address"] not in (0x76, 0x77)
        ):
            raise ValueError("BME688 address must be 0x76 or 0x77")
        if "variant_id" in data and (
            type(data["variant_id"]) is not int or data["variant_id"] != 0x01
        ):
            raise ValueError("BME688 variant_id must be 0x01")
    elif sensor == "scd40":
        extra_scd = set(data) - ({"valid", "sample_ms"} | fields)
        if not extra_scd <= {"asc_enabled", "asc_exposure_verified"}:
            raise ValueError("Unknown or missing scd40 measurement field")
        if not ({"valid", "sample_ms"} | fields) <= set(data):
            raise ValueError("Unknown or missing scd40 measurement field")
        if "asc_enabled" in data and type(data["asc_enabled"]) is not bool:
            raise ValueError("SCD40 asc_enabled must be boolean")
        if (
            "asc_exposure_verified" in data
            and data["asc_exposure_verified"] is not False
        ):
            raise ValueError("SCD40 firmware cannot self-verify physical fresh-air exposure")
    elif set(data) != {"valid", "sample_ms"} | fields:
        raise ValueError(f"Unknown or missing {sensor} measurement field")
    if sensor == "scd40":
        _value(data, "co2_ppm", 1, 40000)
        if type(data["co2_ppm"]) is not int:
            raise ValueError("CO2 ppm must be an integer")
        _value(data, "temp_c", -40, 125)
        _value(data, "humidity_pct", 0, 100)
    elif sensor == "bme688":
        _value(data, "temp_c", -40, 85)
        _value(data, "humidity_pct", 0, 100)
        _value(data, "pressure_pa", 30000, 110000)
        # Pinned BME680 2.0.5 uses zero as the unstable heater sentinel.
        _value(data, "gas_ohms", 1, 1e9)
        if type(data["gas_ohms"]) is not int:
            raise ValueError("Gas resistance must be an integer")
    elif sensor == "ld2410c":
        for key in ("presence", "stationary", "moving"):
            _boolean(data, key)
        for key in ("stationary_cm", "moving_cm"):
            _value(data, key, 0, 65535)
            if type(data[key]) is not int:
                raise ValueError("Radar distance must be an integer")
        if (data["stationary"] or data["moving"]) and not data["presence"]:
            raise ValueError("Radar target contradicts absent presence")
        if ((data["stationary"] and data["stationary_cm"] == 0)
                or (data["moving"] and data["moving_cm"] == 0)):
            raise ValueError("Active radar target requires a positive distance")
    elif sensor == "soil":
        # Firmware publishes only a bounded 12-bit integer from three ADC
        # samples. Reject a saturated rail, bool or floating JSON number even
        # if no optional wet/dry calibration has been provided by the owner.
        raw = data.get("raw_adc")
        if type(raw) is not int or not 1 <= raw <= 4094:
            raise ValueError("Invalid or saturated raw soil ADC sample")
    else:
        pixels = data.get("pixels_c")
        if not isinstance(pixels, list) or len(pixels) != 64:
            raise ValueError("AMG8833 needs exactly 64 thermal values")
        # Match the AMG8833 high-gain 0..80 C object range confirmed by
        # Panasonic. Do not accept another sensor variant's thermal range.
        for pixel in pixels:
            _number(pixel, 0, 80)
    return True


def _summary(readings: dict, calibration: SoilCalibration | None = None) -> str:
    # No inference of humans, health, camera objects, VOC concentration,
    # physical permission or room-wide mapping from these raw samples.
    bits: list[str] = []
    scd = readings["scd40"]
    if scd["valid"]:
        asc_note = ""
        if "asc_enabled" in scd:
            asc_note = (
                " (ASC on, exposure unverified)" if scd["asc_enabled"]
                else " (ASC off, exposure unverified)"
            )
        bits.append(f"SCD40 CO2 {scd['co2_ppm']} ppm, "
                    f"{scd['temp_c']:.1f} C, {scd['humidity_pct']:.0f}% RH{asc_note}")
    bme = readings["bme688"]
    if bme["valid"]:
        bits.append(f"BME688 {bme['temp_c']:.1f} C, {bme['humidity_pct']:.0f}% RH, "
                    f"{bme['pressure_pa']:.0f} Pa, "
                    f"raw gas resistance {bme['gas_ohms']:.0f} ohms")
    radar = readings["ld2410c"]
    if radar["valid"]:
        if radar["presence"]:
            # This is anonymous echo distance, never person detection.
            targets = []
            if radar["moving"]:
                targets.append(f"moving {radar['moving_cm']:.0f} cm")
            if radar["stationary"]:
                targets.append(f"stationary {radar['stationary_cm']:.0f} cm")
            detail = (", " + ", ".join(targets)) if targets else ""
            bits.append("Radar echo" + detail)
        else:
            bits.append("Radar no echo")
    soil = readings["soil"]
    if soil["valid"]:
        raw_adc = soil["raw_adc"]
        bits.append(f"Station soil probe raw ADC {raw_adc}")
        # ADC acquisition and wet/dry calibration cannot prove the analog
        # probe remains connected. Legacy producers carry no such evidence.
        if calibration is not None and soil.get("moisture_valid") is True:
            relative = calibration.percentage(raw_adc)
            outside = (
                "above dry calibration reference" if raw_adc > calibration.dry_adc
                else "below wet calibration reference" if raw_adc < calibration.wet_adc
                else ""
            )
            if outside:
                # Keep the range qualification even in a raw-only brain excerpt.
                bits[-1] += f" ({outside})"
            bits.append(
                f"Station relative soil moisture {relative}% from measured calibration"
                + (" (clipped)" if outside else "")
            )
    thermal = readings["amg8833"]
    if thermal["valid"]:
        # Summarize only the observed range, not a person, bearing or heat
        # source identity. Sensor orientation and emissivity are unqualified.
        pixels = thermal["pixels_c"]
        bits.append(f"Station thermal raw {min(pixels):.1f}..{max(pixels):.1f} C "
                    "(64 unclassified pixels)")
    if not bits:
        return "No fresh room station measurements"
    fresh_count = sum(readings[sensor]["valid"] for sensor in SENSORS)
    prefix = (f"Fresh room data ({fresh_count}/{len(SENSORS)} protocol slots): "
              if fresh_count < len(SENSORS) else "")
    return (prefix + "; ".join(bits))[:400]


def fresh_room_evidence(
    observation: RoomObservation,
    *,
    now: float,
    continuous_now: float | None = None,
) -> tuple[str, tuple[str, ...]] | None:
    """Return the fresh station summary and its contributing sensors.

    Returns None once every validated sensor has exceeded its physical age bound
    (never letting a stale sensor piggyback on a newer packet's receive clock).
    Legacy synthetic RoomObservation fixtures without sensor_ages_ms retain
    their precomputed summary within the aggregate caller window.
    """
    try:
        if not (math.isfinite(now) and math.isfinite(observation.received_at)):
            return None
    except (TypeError, OverflowError):
        return None
    if now < observation.received_at:
        return None
    if continuous_now is not None:
        if not is_valid_clock_sample(continuous_now):
            return None
        if observation.received_continuous_at is not None and (
            not is_valid_clock_sample(observation.received_continuous_at)
            or float(continuous_now) < observation.received_continuous_at
        ):
            return None
    if observation.sensor_ages_ms is None:
        return observation.summary, ()
    bounds = observation._read_sensor_bounds() if observation._read_sensor_bounds else {}
    filtered: dict[str, dict] = {}
    contributors = []
    for sensor in SENSORS:
        raw = observation.readings.get(sensor)
        if not isinstance(raw, dict) or not raw.get("valid"):
            filtered[sensor] = {"valid": False}
            continue
        age_at_receipt = observation.sensor_ages_ms.get(sensor)
        if age_at_receipt is None:
            filtered[sensor] = {"valid": False}
            continue
        bound = bounds.get(sensor)
        if bound is None:
            if sensor in bounds:
                # A retained conversion was explicitly revoked, not absent.
                filtered[sensor] = {"valid": False}
                continue
            # Standalone age-only observations have only their own receipt.
            remaining_s = (MAX_AGES_MS[sensor] - age_at_receipt) / 1000
            observed_continuous = observation.received_continuous_at
            bound = ClockStamp(
                observation.sensor_deadlines.get(sensor, observation.received_at + remaining_s),
                observation.sensor_continuous_deadlines.get(
                    sensor,
                    observed_continuous + remaining_s if observed_continuous is not None else None,
                ),
            )
        if now > bound.awake_s or (
            continuous_now is not None and bound.continuous_s is not None
            and continuous_now > bound.continuous_s
        ):
            filtered[sensor] = {"valid": False}
        else:
            filtered[sensor] = raw
            contributors.append(sensor)
    if not contributors:
        return None
    return _summary(filtered, observation.soil_calibration), tuple(contributors)


def fresh_room_summary(
    observation: RoomObservation,
    *,
    now: float,
    continuous_now: float | None = None,
) -> str | None:
    evidence = fresh_room_evidence(observation, now=now, continuous_now=continuous_now)
    return evidence[0] if evidence is not None else None


class RoomStationDecoder:
    def __init__(self, soil_calibration: SoilCalibration | None = None) -> None:
        if soil_calibration is not None and not isinstance(soil_calibration, SoilCalibration):
            raise ValueError("Soil calibration must use validated measured endpoints")
        self._soil_calibration = soil_calibration
        self._last_seq: int | None = None
        self._last_ms: int | None = None
        self._station_elapsed_ms = 0
        self._last_sensor_elapsed_ms: dict[str, int] = {}
        self._last_sensor_readings: dict[str, dict] = {}
        # Only this serial decoder writes bounds. Readers of previously
        # admitted evidence keep that conversion, not the decoder or a history.
        self._sensor_bounds: dict[str, _ConversionDeadline] = {}
        self._bounds_lock = threading.Lock()
        # Keep the last explicitly revoked conversion even after recovery;
        # intermediate invalid reports can be coalesced on the Mac.
        self._sensor_revoked_acquisitions_ms: dict[str, int] = {}
        self._admitted_revocations: dict[str, int] = {}
        self._first_received_at: float | None = None
        self._last_received_at: float | None = None
        self._first_received_continuous_at: float | None = None
        self._last_received_continuous_at: float | None = None

    def accept(
        self,
        line: bytes | str,
        *,
        now: float,
        continuous_now: float | None = None,
        transport_delay_ms: int = 0,
    ) -> RoomObservation:
        if type(transport_delay_ms) is not int or transport_delay_ms < 0:
            raise ValueError("Invalid room station transport delay")
        if not is_finite_number(now):
            raise ValueError("Finite Mac receive clock is required")
        if continuous_now is not None and not is_valid_clock_sample(continuous_now):
            raise ValueError("Finite non-negative Mac continuous receive clock is required")
        if self._first_received_continuous_at is not None and continuous_now is None:
            raise ValueError("Mac continuous receive clock missing after continuous epoch started")
        if isinstance(line, bytes):
            if len(line) > MAX_FRAME_BYTES:
                raise ValueError("Oversized room station USB frame")
            line = line.decode("utf-8", errors="strict")
        # Text callers (including offline diagnostics) must not allocate an
        # unbounded UTF-8 copy merely to check the frame's byte limit.
        if (not isinstance(line, str) or not 1 <= len(line) <= MAX_FRAME_BYTES
                or len(line.encode("utf-8")) > MAX_FRAME_BYTES):
            raise ValueError("Invalid station USB line")
        # Only a single optional LF or CRLF terminator is part of the wire format.
        # json.loads otherwise accepts embedded tabs, carriage returns and LF
        # as whitespace, which hides corrupted framing from the caller.
        line = line.removesuffix("\r\n") if line.endswith("\r\n") else line.removesuffix("\n")
        if any(ord(char) < 32 or ord(char) == 127 for char in line):
            raise ValueError("Embedded room station USB control character")
        try:
            payload = json.loads(line, object_pairs_hook=_pairs,
                                 parse_constant=_reject_constant)
        except (json.JSONDecodeError, UnicodeError, RecursionError) as exc:
            raise ValueError("Malformed room station JSON") from exc
        if not isinstance(payload, dict) or set(payload) != {
            "v", "station", "seq", "at_ms", "readings"
        }:
            raise ValueError("Unknown room frame or forbidden control fields")
        if type(payload["v"]) is not int or payload["v"] != 1:
            raise ValueError("Unknown room station protocol version")
        if payload["station"] != STATION:
            raise ValueError("Foreign room station source")
        seq = _uint(payload["seq"])
        clock = _uint(payload["at_ms"])
        if (self._last_seq is not None
                and not uint32_is_newer(seq, self._last_seq)):
            raise ValueError("Replayed or backwards room station sequence")
        if (self._last_ms is not None
                and not uint32_is_newer(clock, self._last_ms)):
            raise ValueError("Replayed or backwards room station acquisition clock")
        # Accumulate validated forward intervals, including every uint32 wrap.
        # Subtracting the first raw millis value would reset the drift fence
        # after 49.7 days and admit impossible source time from a live USB epoch.
        step_ms = ((clock - self._last_ms) & UINT32
                   if self._last_ms is not None else 0)
        elapsed_ms = self._station_elapsed_ms + step_ms
        if self._first_received_at is not None:
            if float(now) < self._last_received_at:
                raise ValueError("Backwards Mac room station receipt time")
            mac_elapsed_s = float(now) - self._first_received_at
            if self._first_received_continuous_at is not None:
                if float(continuous_now) < self._last_received_continuous_at:
                    raise ValueError("Backwards Mac continuous room station receipt time")
                mac_cont_elapsed_s = (
                    float(continuous_now) - self._first_received_continuous_at
                )
                mac_elapsed_s = max(mac_elapsed_s, mac_cont_elapsed_s)
            station_elapsed_s = elapsed_ms / 1000.0
            if station_elapsed_s > (mac_elapsed_s *
                                    (1.0 + STATION_CLOCK_DRIFT_RATIO)
                                    + MAX_STATION_CLOCK_LEAD_S):
                raise ValueError("Room station acquisition clock jumped ahead of Mac")
        readings = payload["readings"]
        if not isinstance(readings, dict) or set(readings) != set(SENSORS):
            raise ValueError("Missing or forbidden room station sensors")
        # Map each bounded sample age onto the cumulative station timeline.
        # A fresh report may repeat a slow sensor's sample, but must never
        # replace a newer acquisition with an older one, even across wrap
        # or an intervening invalid reading. Stage all updates atomically.
        sensor_elapsed_ms = self._last_sensor_elapsed_ms.copy()
        sensor_readings = self._last_sensor_readings.copy()
        bounds: dict[str, tuple[_ConversionDeadline, ClockStamp]] = {}
        live_revocations = self._sensor_revoked_acquisitions_ms
        revoked = live_revocations.copy()
        invalidated: dict[str, int] = {}
        sensor_ages_ms: dict[str, int] = {}
        for sensor in SENSORS:
            reading = readings[sensor]
            if _valid_reading(sensor, reading, clock):
                age = (clock - reading["sample_ms"]) & UINT32
                effective_age = age + transport_delay_ms
                acquired = elapsed_ms - age
                remaining_budget_s = (MAX_AGES_MS[sensor] - effective_age) / 1000
                deadline = float(now) + remaining_budget_s
                cont_deadline = (
                    float(continuous_now) + remaining_budget_s
                    if continuous_now is not None else None
                )
                previous = sensor_elapsed_ms.get(sensor)
                cell = None
                if previous is not None and acquired < previous:
                    raise ValueError(f"Backwards {sensor} acquisition clock")
                if previous is not None and acquired == previous:
                    if reading != sensor_readings[sensor]:
                        raise ValueError(f"Contradictory {sensor} acquisition values")
                    # Explicit producer invalidation retires this conversion.
                    # Keep sibling observations but never resurrect the old one.
                    if revoked.get(sensor) == acquired:
                        readings[sensor] = {"valid": False}
                        continue
                    # Variable transport delay can tighten a conversion's
                    # deadline on any receipt, but never extend it.
                    cell = self._sensor_bounds[sensor]
                    bound = cell.stamp
                    deadline = min(deadline, bound.awake_s)
                    if cont_deadline is not None and bound.continuous_s is not None:
                        cont_deadline = min(cont_deadline, bound.continuous_s)
                else:
                    # Returned observations contain mutable dictionaries/lists.
                    # Keep a detached witness even if a consumer edits them.
                    sensor_readings[sensor] = deepcopy(reading)
                stamp = ClockStamp(deadline, cont_deadline)
                bounds[sensor] = (cell if cell is not None else _ConversionDeadline(stamp), stamp)
                sensor_elapsed_ms[sensor] = acquired
                if now > deadline or (
                    cont_deadline is not None and float(continuous_now) > cont_deadline
                ):
                    readings[sensor] = {"valid": False}
                else:
                    remaining_s = deadline - float(now)
                    if cont_deadline is not None:
                        remaining_s = min(remaining_s, cont_deadline - float(continuous_now))
                    remaining_ms = round(remaining_s * 1000)
                    sensor_ages_ms[sensor] = max(age, MAX_AGES_MS[sensor] - remaining_ms)
            elif sensor in sensor_elapsed_ms:
                invalidated[sensor] = sensor_elapsed_ms[sensor]
        revoked.update(invalidated)
        lock = self._bounds_lock
        admitted = self._admitted_revocations
        cells = tuple((sensor, bounds[sensor][0]) for sensor in sensor_ages_ms)

        def reader(live: dict[str, int], snapshot: dict[str, int]) -> _ReadBounds:
            markers = tuple((name, cell, snapshot.get(name)) for name, cell in cells)

            def current() -> dict[str, ClockStamp | None]:
                with lock:
                    return {
                        name: cell.stamp if live.get(name) == marker else None
                        for name, cell, marker in markers
                    }

            return current

        def admit_bounds() -> tuple[dict[str, int], _ReadBounds]:
            # Publish only this frame's invalidations. Replaying cumulative
            # decoder history would import a previously rejected grant.
            with lock:
                admitted.update(invalidated)
                snapshot = admitted.copy()
            return snapshot, reader(admitted, snapshot)

        scd = readings["scd40"]
        asc_enabled = scd.get("asc_enabled") if scd.get("valid") else None
        receipt_bounds = {sensor: bounds[sensor][1] for sensor in sensor_ages_ms}
        observation = RoomObservation(
            seq, clock, float(now), readings,
            _summary(readings, self._soil_calibration),
            station_id=payload["station"],
            sensor_ages_ms=sensor_ages_ms,
            sensor_deadlines={sensor: pair.awake_s for sensor, pair in receipt_bounds.items()},
            received_continuous_at=float(continuous_now) if continuous_now is not None else None,
            sensor_continuous_deadlines={
                sensor: pair.continuous_s for sensor, pair in receipt_bounds.items()
                if pair.continuous_s is not None
            },
            soil_calibration=self._soil_calibration,
            scd40_asc_enabled=asc_enabled if type(asc_enabled) is bool else None,
            scd40_asc_verified=False,
            sensor_revoked_acquisitions_ms=revoked.copy(),
            _read_sensor_bounds=reader(live_revocations, revoked),
            _admit_bounds=admit_bounds,
        )
        # Publish only after the entire frame validates. An expired repeat can
        # still tighten its old conversion even if omitted from this receipt.
        with lock:
            for sensor, (cell, stamp) in bounds.items():
                cell.stamp = stamp
                self._sensor_bounds[sensor] = cell
            live_revocations.update(revoked)
        if self._first_received_at is None:
            self._first_received_at = float(now)
        if continuous_now is not None and self._first_received_continuous_at is None:
            self._first_received_continuous_at = float(continuous_now)
        self._last_seq = seq
        self._last_ms = clock
        self._station_elapsed_ms = elapsed_ms
        self._last_sensor_elapsed_ms = sensor_elapsed_ms
        self._last_sensor_readings = sensor_readings
        self._last_received_at = float(now)
        if continuous_now is not None:
            self._last_received_continuous_at = float(continuous_now)
        return observation


class RoomSerialFeed:
    """One opt-in serial consumer, never an additional Mac brain or speaker.

    Port opens/reconnects are the only decoder epoch reset. Failed or stale
    frames are omitted; no old sample can reappear as a new room observation.

    Callback contract: on_observation MUST return promptly, perform no slow
    I/O, and must not block on model inference, locks, UI or async futures.
    It runs synchronously in the owned serial reader thread. An arbitrary
    permanently blocked third-party callback cannot be cancelled safely by
    Python and prevents confirmation of worker shutdown. Production Runtime
    satisfies this contract through a short call_soon_threadsafe handoff and
    one coalesced latest-only event loop callback, not work in this thread.
    Alternate consumers must supply their own similarly bounded handoff.
    """
    def __init__(self, port: str, on_observation: Callable[[RoomObservation], None],
                 soil_calibration: SoilCalibration | None = None,
                 on_disconnect: Callable[[], None] | None = None,
                 scope_provider: Callable[[], tuple[int, int] | None] | None = None):
        if not is_local_serial_path(port):
            raise ValueError("Room station requires an explicit local serial device")
        self.port = port
        self.on_observation = on_observation
        self.soil_calibration = soil_calibration
        self.on_disconnect = on_disconnect
        self.scope_provider = scope_provider
        self.last_error: str | None = None
        self.received = 0
        self.rejected = 0  # Invalid USB frames only, not application failures
        self.callback_failures = 0

    def _read_port(self, running: Callable[[], bool]) -> None:
        import serial  # optional hardware-only pyserial package, no simulation
        # pySerial 3.5 POSIX advisory lock: avoid two cooperating readers
        # interleaving bytes on this sole local USB station transport.
        # Device access and user consent remain separately enforced.
        require_local_serial_device(self.port)
        with serial.Serial(self.port, baudrate=115200, timeout=.25,
                           write_timeout=.25, exclusive=True) as port:
            # Reset at real connection opening, not after a callback failure.
            self.last_error = None
            if not running():
                return
            last_clock: ClockStamp | None = None

            def checked_now() -> ClockStamp:
                nonlocal last_clock
                now = ClockStamp(time.monotonic(), continuous_monotonic())
                if (
                    not is_valid_clock_sample(now.awake_s)
                    or not is_valid_clock_sample(now.continuous_s)
                    or (
                        last_clock is not None
                        and (
                            now.awake_s < last_clock.awake_s
                            or now.continuous_s < last_clock.continuous_s
                        )
                    )
                ):
                    raise RuntimeError("Invalid or backwards Mac USB clock")
                last_clock = now
                return now

            # The station accepts repeated SYNC challenges. Re-issue one
            # after each report to exclude stale USB frames after a stall.
            retrying_report = False
            sync_started_at: ClockStamp | None = None
            sync_scope: tuple[int, int] | None = None

            def read_scope() -> tuple[int, int] | None:
                if self.scope_provider is None:
                    return None
                scope = self.scope_provider()
                if (not isinstance(scope, tuple) or len(scope) != 2
                        or type(scope[0]) is not int or type(scope[1]) is not int):
                    return None
                return scope

            def request_sync(*, retry: bool = False) -> tuple[bytes, ClockStamp]:
                nonlocal retrying_report, sync_started_at, sync_scope
                # A matching ACK alone is not progress. If re-sync still
                # yields no accepted report, reopen with a new decoder epoch.
                if retry and retrying_report:
                    raise RuntimeError("Room station report missing after resync")
                retrying_report = retry
                nonce = secrets.token_hex(8).encode("ascii")
                # Retire any partial command left in the powered station
                # parser by an interrupted USB write. A stale ACK produced
                # by that delimiter still cannot match the fresh nonce.
                request = b"\nSYNC " + nonce + b"\n"
                # Capture scope and clock before SYNC write so queued replies
                # cannot outlive revocation or hide USB buffering delay.
                sync_scope = read_scope()
                started = checked_now()
                sync_started_at = started
                if port.write(request) != len(request):
                    raise RuntimeError("Room station SYNC write incomplete")
                checked_now()
                return b"SYNC_ACK " + nonce + b"\n", ClockStamp(
                    started.awake_s + USB_SYNC_TIMEOUT_S,
                    started.continuous_s + USB_SYNC_TIMEOUT_S,
                )

            expected, deadline = request_sync()
            synchronized = False

            def expired(stamp: ClockStamp) -> bool:
                return (
                    stamp.awake_s >= deadline.awake_s
                    or stamp.continuous_s >= deadline.continuous_s
                )

            decoder = RoomStationDecoder(soil_calibration=self.soil_calibration)
            discard_until_newline = False
            while running():
                now = checked_now()
                if not synchronized and expired(now):
                    raise RuntimeError("Room station post-connect SYNC unacknowledged")
                if synchronized and expired(now):
                    expected, deadline = request_sync(retry=True)
                    synchronized = False
                # pySerial readline() inherits RawIOBase's per-read timeout.
                # A steady byte trickle can hide the outer SYNC/stop deadline
                # until the size limit. read_until() adds a whole-line timeout.
                line = port.read_until(b"\n", size=MAX_FRAME_BYTES + 1)
                if not line:
                    checked_now()
                    continue
                if not running():
                    break
                now = checked_now()
                if not synchronized and expired(now):
                    # A read may return an exact nonce ACK after the timeout.
                    # Never turn that overdue response into fresh USB evidence.
                    raise RuntimeError("Room station post-connect SYNC unacknowledged")
                # Framing belongs to the connection, not the SYNC state.
                # A truncated line's suffix cannot acknowledge a new epoch.
                complete_line = line.endswith(b"\n")
                discard_frame = discard_until_newline or not complete_line
                if synchronized and not discard_until_newline and not complete_line:
                    self.rejected += 1
                discard_until_newline = not complete_line
                if synchronized and expired(now):
                    # An old line may finish arriving after a USB stall.
                    # Discard it rather than assigning a new host timestamp.
                    expected, deadline = request_sync(retry=True)
                    synchronized = False
                    continue
                if discard_frame:
                    continue
                if not synchronized:
                    # No valid JSON may pass until the current challenge is
                    # acknowledged. Stale ACKs and older buffered frames drop.
                    # Arduino Serial.println emits CRLF. Match either exact
                    # terminator while retaining the full unpredictable nonce.
                    if line == expected or line == expected[:-1] + b"\r\n":
                        synchronized = True
                        deadline = ClockStamp(
                            now.awake_s + USB_POST_SYNC_FRAME_TIMEOUT_S,
                            now.continuous_s + USB_POST_SYNC_FRAME_TIMEOUT_S,
                        )
                    continue
                delay_ms = 0
                if sync_started_at is not None:
                    delay_s = max(
                        now.awake_s - sync_started_at.awake_s,
                        now.continuous_s - sync_started_at.continuous_s,
                    )
                    if delay_s > 0:
                        delay_ms = math.ceil(delay_s * 1000.0)
                if self.scope_provider is not None and (
                    sync_scope is None or read_scope() != sync_scope
                ):
                    expected, deadline = request_sync()
                    synchronized = False
                    continue
                try:
                    evidence = decoder.accept(
                        line,
                        now=now.awake_s,
                        continuous_now=now.continuous_s,
                        transport_delay_ms=delay_ms,
                    )
                except ValueError:
                    self.rejected += 1
                    continue
                # Charge SYNC challenge-send latency to the first accepted
                # receipt only; subsequent frames must not pay session uptime.
                sync_started_at = None
                if self.scope_provider is not None:
                    if sync_scope is None or read_scope() != sync_scope:
                        expected, deadline = request_sync()
                        synchronized = False
                        continue
                    from dataclasses import replace as dc_replace

                    evidence = dc_replace(
                        evidence,
                        acquisition_consent_generation=sync_scope[0],
                        acquisition_connection_epoch=sync_scope[1],
                    )
                # A cancellation may arrive while the read is blocked. Never
                # deliver that completed read into a retired connection epoch.
                if not running():
                    break
                try:
                    self.on_observation(evidence)
                except Exception as exc:
                    # Application callback failure is not a USB disconnect.
                    # Keep the decoder replay fence and serial epoch intact.
                    self.last_error = (
                        f"Room observation callback failed: {type(exc).__name__}: {exc}"
                    )
                    self.callback_failures += 1
                else:
                    self.received += 1
                if running():
                    # Even a callback failure must not authorize the next
                    # sensor report without a fresh host/station causal ACK.
                    expected, deadline = request_sync()
                    synchronized = False

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            reader_stop = threading.Event()
            worker = asyncio.create_task(asyncio.to_thread(
                self._read_port,
                lambda reader_stop=reader_stop: not stop.is_set() and not reader_stop.is_set(),
            ))
            cancelled = False
            try:
                # Cancelling asyncio.to_thread does not stop its OS thread.
                # Keep ownership until the serial port is actually closed.
                while not worker.done():
                    try:
                        await asyncio.shield(worker)
                    except asyncio.CancelledError:
                        cancelled = True
                        reader_stop.set()
                if cancelled:
                    # Consume any simultaneous serial error before propagating
                    # cancellation; no old reader may survive into a restart.
                    try:
                        worker.result()
                    except Exception:
                        pass
                    raise asyncio.CancelledError
                worker.result()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # shield() can propagate a serial error during the join.
                # Once cancellation was observed, never restart the reader.
                if cancelled:
                    raise asyncio.CancelledError from exc
                self.last_error = type(exc).__name__
            finally:
                reader_stop.set()
                if callable(self.on_disconnect):
                    try:
                        self.on_disconnect()
                    except Exception:
                        pass
            if not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=1.0)
                except TimeoutError:
                    pass
