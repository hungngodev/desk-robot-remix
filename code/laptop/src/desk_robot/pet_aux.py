"""Pure auxiliary-sensor, battery, belly-squeeze, and boot-epoch transitions for PetController.

No asyncio, network, SQLite, or motor authority lives here. All sensors remain
read-only observations; dock pins and CHG indicators never verify charging, and
ADS1115 counts never represent Newtons.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Protocol

from .aux import NoseDialGate, aux_boot_epoch, fresh_aux_acquisition
from .config import RobotConfig
from .dock_evidence import DockContactInhibit
from .sensor_event_contract import fuel_sample_is_fresh
from .vision import SceneChange

MAX_RETIRED_BOOT_IDS = 128
# ADS1115 +/-4.096 V PGA (125 uV/count) across the fitted 3.3 V FSR divider rail.
ADS1115_3V3_RAIL_COUNTS = 26400
_GESTURE_DIRECTIONS = {1: "up", 2: "down", 3: "left", 4: "right"}


class AuxSensorState(Protocol):
    aux_reads: int
    last_battery_low: bool | None
    last_battery_recovery_at: float
    last_fuel_seq: int | None
    low_fuel_streak: int
    recovered_fuel_streak: int
    nose_dial: NoseDialGate
    last_force_squeeze: bool | None
    last_belly_seq: int | None
    last_near_hand: bool | None
    last_proximity_seq: int | None
    last_gesture_events: int | None
    last_aux_boot_id: int | None
    retired_aux_boot_ids: set[int]
    last_paw_seq: int | None
    last_paw_contact: bool | None
    paw_contact_streak: int
    paw_release_streak: int
    last_ambient_seq: int | None
    ambient_baseline: tuple[int, int] | None
    ambient_pending: tuple[bool, bool]
    last_bmp_seq: int | None
    bmp_baseline_pa: int | None
    bmp_streak: int
    last_nfc_events: int | None
    last_nfc_scan_seq: int | None
    low_battery_memory_recorded: bool
    low_battery_dock_episode_attempted: bool
    dock_guard: DockContactInhibit
    dock_seated: bool | None
    dock_contact_present: bool | None
    dock_input_good: bool | None
    dock_charge_indicated: bool | None


@dataclass(frozen=True, slots=True)
class PowerObservation:
    fuel_boot: int | None = None
    fuel_seq: int | None = None
    previous_fuel_seq: int | None = None
    fuel_age_ms: object = None
    fresh_fuel: bool = False
    dock_request_initial_low: bool | None = None
    dock_recovered: bool = False


@dataclass(frozen=True, slots=True)
class AuxObservationResult:
    admitted: bool
    changes: list[SceneChange] = field(default_factory=list)
    power: PowerObservation = field(default_factory=PowerObservation)


def sensor_counter_advance(current: int, previous: int | None) -> int | None:
    """32-bit forward-only sample steps; zero means replay or backward frame."""
    if previous is None:
        return None
    delta = (current - previous) & 0xffffffff
    return delta if delta < 0x80000000 else 0


def admit_boot_epoch(
    boot_id: int,
    current_boot_id: int | None,
    retired_boot_ids: set[int],
    *,
    limit: int = MAX_RETIRED_BOOT_IDS,
) -> tuple[bool, bool]:
    """Fail closed against replayed or over-capacity retired WROOM boot IDs."""
    if boot_id in retired_boot_ids:
        return False, False
    if current_boot_id == boot_id:
        return True, False
    if current_boot_id is not None:
        if len(retired_boot_ids) >= limit:
            return False, False
        retired_boot_ids.add(current_boot_id)
    return True, True


def belly_pressure_transition(
    adc_value: int,
    threshold: int,
    previous_squeeze: bool | None,
    *,
    polarity: Literal[1, -1] = 1,
) -> tuple[bool, SceneChange | None]:
    """Compute pure belly-pressure edge transition using commissioned divider polarity."""
    squeezed = adc_value >= threshold if polarity == 1 else adc_value <= threshold
    event = (
        SceneChange(
            "squeeze", "Someone pressed my calibrated pressure pad", 1.0,
        )
        if previous_squeeze is False and squeezed else None
    )
    return squeezed, event


def dock_charging_inhibited(state: AuxSensorState) -> bool:
    """True while read-only dock contact or charger flags inhibit roaming."""
    return bool(
        state.dock_guard.inhibited
        or state.dock_seated
        or state.dock_contact_present
        or state.dock_input_good
        or state.dock_charge_indicated
    )


def reset_aux_state_on_read_error(state: AuxSensorState) -> None:
    """Break confirmation streaks on failed optional reads without erasing boot fences."""
    state.low_fuel_streak = 0
    state.recovered_fuel_streak = 0
    # A failed optional read cannot prove that the contacts opened.
    state.dock_guard.invalidate()
    state.dock_seated = None
    state.dock_contact_present = None
    state.dock_input_good = None
    state.dock_charge_indicated = None
    state.nose_dial.invalidate()
    state.last_force_squeeze = None
    state.last_near_hand = None
    if state.last_aux_boot_id is None:
        state.last_proximity_seq = None
    state.last_gesture_events = None
    if state.last_aux_boot_id is None:
        state.last_paw_seq = None
    state.last_paw_contact = None
    state.paw_contact_streak = state.paw_release_streak = 0
    if state.last_aux_boot_id is None:
        state.last_ambient_seq = None
    state.ambient_baseline = None
    state.ambient_pending = (False, False)
    if state.last_aux_boot_id is None:
        state.last_bmp_seq = None
    state.bmp_baseline_pa = None
    state.bmp_streak = 0
    if state.last_aux_boot_id is None:
        state.last_nfc_events = None
        state.last_nfc_scan_seq = None


def reset_aux_state_on_boot_change(state: AuxSensorState, boot_id: int) -> None:
    """Reset all WROOM accessory baselines when a new authenticated boot epoch arrives."""
    state.last_aux_boot_id = boot_id
    state.last_gesture_events = None
    state.last_paw_seq = None
    state.last_paw_contact = None
    state.paw_contact_streak = state.paw_release_streak = 0
    state.last_ambient_seq = None
    state.ambient_baseline = None
    state.ambient_pending = (False, False)
    state.last_bmp_seq = None
    state.bmp_baseline_pa = None
    state.bmp_streak = 0
    state.last_nfc_events = None
    state.last_nfc_scan_seq = None
    state.last_fuel_seq = None
    state.low_fuel_streak = state.recovered_fuel_streak = 0
    state.last_force_squeeze = None
    state.last_belly_seq = None
    state.last_near_hand = None
    state.last_proximity_seq = None
    state.nose_dial.reset()


def _observe_paw(
    state: AuxSensorState,
    robot: RobotConfig,
    paw: dict[str, Any],
    request_elapsed_ms: float,
    changes: list[SceneChange],
) -> None:
    # The MAX30102 is an optical *paw contact* source only. Never
    # manufacture a BPM, identity or health claim from raw LED values.
    # A new hardware FIFO acquisition counter is compulsory; HTTP
    # replay of an old response cannot supply a second confirmation.
    threshold = robot.paw_contact_ir_raw_threshold
    seq = paw.get("seq")
    if (threshold is not None
            and paw["present"] and paw["valid"]
            and paw["part_id"] == 0x15
            and type(request_elapsed_ms) in (int, float)
            and 0 <= request_elapsed_ms <= 250 - paw["age_ms"]
            and type(seq) is int and seq > 0):
        advance = sensor_counter_advance(seq, state.last_paw_seq)
        if advance == 0:
            pass  # Replayed or backwards sample cannot reset a live baseline.
        elif advance is None or advance > 1000 or state.last_paw_contact is None:
            # Only a newer sample can rebuild contact state after a gap.
            state.last_paw_contact = paw["ir"] >= threshold
            state.paw_contact_streak = state.paw_release_streak = 0
        elif not state.last_paw_contact:
            state.paw_contact_streak = (
                state.paw_contact_streak + 1 if paw["ir"] >= threshold else 0
            )
            if state.paw_contact_streak >= 2:
                state.last_paw_contact = True
                state.paw_contact_streak = 0
                changes.append(SceneChange(
                    "paw_contact", "Someone placed a finger on my optical paw pad", 1.0
                ))
        else:
            # 25 percent release hysteresis avoids LED contact chatter.
            state.paw_release_streak = (
                state.paw_release_streak + 1
                if paw["ir"] < threshold * 3 // 4 else 0
            )
            if state.paw_release_streak >= 2:
                state.last_paw_contact = False
                state.paw_release_streak = 0
        if advance != 0:
            state.last_paw_seq = seq
    else:
        if state.last_aux_boot_id is None:
            state.last_paw_seq = None
        state.last_paw_contact = None
        state.paw_contact_streak = state.paw_release_streak = 0


def _observe_ambient(
    state: AuxSensorState,
    robot: RobotConfig,
    ambient: dict[str, Any],
    request_elapsed_ms: float,
    changes: list[SceneChange],
) -> None:
    # SHT41 is a local ambient probe, not evidence of whole-room climate.
    # Two genuinely NEW CRC-valid conversions must agree before reporting
    # a calibrated temperature or humidity change.
    ambient_seq = ambient.get("seq")
    measured_change = (
        robot.ambient_temp_change_centi is not None
        or robot.ambient_humidity_change_centi is not None
    )
    if (measured_change
            and fresh_aux_acquisition(
                ambient, previous_seq=None, max_age_ms=1000,
                elapsed_ms=request_elapsed_ms,
            )):
        current_ambient = (ambient["temp_centi"], ambient["rh_centi"])
        advance = sensor_counter_advance(ambient_seq, state.last_ambient_seq)
        if advance == 0:
            pass  # Replayed or backwards frame cannot erase a pending change.
        elif (advance is None or advance > 1000
              or state.ambient_baseline is None):
            state.ambient_baseline = current_ambient
            state.ambient_pending = (False, False)
        else:
            baseline_temp, baseline_rh = state.ambient_baseline
            delta_t = abs(current_ambient[0] - baseline_temp)
            delta_rh = abs(current_ambient[1] - baseline_rh)
            changed_temp = (robot.ambient_temp_change_centi is not None
                            and delta_t >= robot.ambient_temp_change_centi)
            changed_rh = (robot.ambient_humidity_change_centi is not None
                          and delta_rh >= robot.ambient_humidity_change_centi)
            pending_temp, pending_rh = state.ambient_pending
            confirmed_temp = pending_temp and changed_temp
            if confirmed_temp or (pending_rh and changed_rh):
                description = (
                    "My SHT41 sensor detected a local temperature change"
                    if confirmed_temp else
                    "My SHT41 sensor detected a local humidity change"
                )
                changes.append(SceneChange("ambient_shift", description, 1.0))
                state.ambient_baseline = current_ambient
                state.ambient_pending = (False, False)
            else:
                state.ambient_pending = changed_temp, changed_rh
        if advance != 0:
            state.last_ambient_seq = ambient_seq
    else:
        if state.last_aux_boot_id is None:
            state.last_ambient_seq = None
        state.ambient_baseline = None
        state.ambient_pending = (False, False)


def _observe_bmp280(
    state: AuxSensorState,
    robot: RobotConfig,
    bmp: object,
    request_elapsed_ms: float,
    changes: list[SceneChange],
) -> None:
    # BMP280 changes describe this robot's immediate pressure probe,
    # not real weather prediction or an externally calibrated altitude.
    bmp_seq = bmp.get("seq") if isinstance(bmp, dict) else None
    if (robot.bmp280_pressure_change_pa is not None
            and isinstance(bmp, dict) and bmp.get("present")
            and bmp.get("valid") and bmp.get("chip_id") == 0x58
            and fresh_aux_acquisition(
                bmp, previous_seq=None, max_age_ms=2000,
                elapsed_ms=request_elapsed_ms,
            )):
        pressure = bmp["pressure_pa"]
        advance = sensor_counter_advance(bmp_seq, state.last_bmp_seq)
        if advance == 0:
            pass  # old or identical acquisition cannot reset baseline
        elif (advance is None or advance > 1000
              or state.bmp_baseline_pa is None):
            state.bmp_baseline_pa = pressure
            state.bmp_streak = 0
        else:
            changed = abs(pressure - state.bmp_baseline_pa) >= (
                robot.bmp280_pressure_change_pa
            )
            state.bmp_streak = state.bmp_streak + 1 if changed else 0
            if state.bmp_streak >= 2:
                changes.append(SceneChange(
                    "ambient_shift",
                    "My BMP280 probe detected a local air pressure change",
                    1.0,
                ))
                state.bmp_baseline_pa = pressure
                state.bmp_streak = 0
        if advance != 0:
            state.last_bmp_seq = bmp_seq
    else:
        if state.last_aux_boot_id is None:
            state.last_bmp_seq = None
        state.bmp_baseline_pa = None
        state.bmp_streak = 0


def _observe_nfc(
    state: AuxSensorState,
    nfc: object,
    changes: list[SceneChange],
) -> None:
    # PN532 toy UID tokens are nonsecret, cloneable labels. Never use
    # them for device identity, unlock, pairing trust or motor authority.
    if isinstance(nfc, dict) and nfc["v"] and nfc["s"] > 0:
        prior_events = state.last_nfc_events
        prior_scan = state.last_nfc_scan_seq
        current_events = nfc["e"]
        current_scan = nfc["s"]
        scan_advance = sensor_counter_advance(current_scan, prior_scan)
        event_advance = sensor_counter_advance(current_events, prior_events)
        # Same-boot event count can stay equal or advance (mod uint32), never
        # move backwards or outpace completed scan_seq advances.
        event_rollback = (
            prior_events is not None
            and current_events != prior_events
            and ((current_events - prior_events) & 0xffffffff) >= 0x80000000
        )
        impossible_event_jump = (
            prior_events is not None
            and scan_advance is not None
            and event_advance is not None
            and event_advance > scan_advance
        )
        if scan_advance == 0 or event_rollback or impossible_event_jump:
            pass  # replay or contradictory counter update leaves fences intact
        else:
            if (scan_advance is not None and prior_events is not None
                    and event_advance is not None
                    and 0 < event_advance <= min(3, scan_advance)
                    and nfc["t"] != 0):
                changes.append(SceneChange(
                    "nfc_tag",
                    # Keep only the presentation edge, never its linkable token.
                    "An NFC tag was presented to my reader",
                    1.0,
                ))
            state.last_nfc_events = current_events
            state.last_nfc_scan_seq = current_scan
    elif state.last_aux_boot_id is None:
        # A verified boot keeps its last completed scan through an invalid
        # RF/transport sample. Only a new boot resets the fence.
        state.last_nfc_events = None
        state.last_nfc_scan_seq = None


def _observe_dock(
    state: AuxSensorState,
    dock: object,
    boot_id: int | None,
    request_elapsed_ms: float,
    on_dock_inhibit_changed: Callable[[bool], None] | None,
) -> None:
    was_inhibited = dock_charging_inhibited(state)
    if state.dock_guard.observe(dock, boot_id, request_elapsed_ms):
        assert isinstance(dock, dict)
        state.dock_seated = dock["left_seated"] and dock["right_seated"]
        state.dock_contact_present = dock["left_seated"] or dock["right_seated"]
        state.dock_input_good = dock["input_good"]
        state.dock_charge_indicated = dock["charge_indicated"]
    else:
        # Clear the displayed observation, not the last unsafe interlock.
        state.dock_seated = None
        state.dock_contact_present = None
        state.dock_input_good = None
        state.dock_charge_indicated = None
    now_inhibited = dock_charging_inhibited(state)
    if now_inhibited != was_inhibited and on_dock_inhibit_changed is not None:
        on_dock_inhibit_changed(now_inhibited)


def _observe_power(
    state: AuxSensorState,
    robot: RobotConfig,
    power: dict[str, Any],
    fuel_boot: int | None,
    request_elapsed_ms: float,
    received_at: float,
    changes: list[SceneChange],
) -> PowerObservation:
    fuel_seq = power.get("fuel_seq")
    previous_fuel_seq = state.last_fuel_seq
    fuel_age = power.get("fuel_age_ms")
    auto_dock = robot.autonomous_low_battery_dock_enabled
    fresh_fuel = (
        fuel_boot is not None and fuel_sample_is_fresh(fuel_age, request_elapsed_ms)
    )
    dock_request_initial_low: bool | None = None
    dock_recovered = False
    if (power["fuel_valid"] and 2500 <= power["cell_mv"] <= 4500
            and type(fuel_seq) is int and 0 < fuel_seq <= 0xffffffff
            and fresh_fuel):
        advance = sensor_counter_advance(fuel_seq, state.last_fuel_seq)
        if advance == 0:
            # Replay cannot complete a battery confirmation for speech or docking.
            state.low_fuel_streak = state.recovered_fuel_streak = 0
        elif advance is None or advance > 1000:
            state.last_fuel_seq = fuel_seq
            state.low_fuel_streak = 0
            state.recovered_fuel_streak = 0
            if (state.last_battery_low is None
                    and power["soc_centi"] >= min(
                        10000, robot.battery_low_percent * 100 + 200
                    )):
                state.last_battery_low = False
        else:
            state.last_fuel_seq = fuel_seq
            low = power["soc_centi"] <= robot.battery_low_percent * 100
            recovered = power["soc_centi"] >= min(
                10000, robot.battery_low_percent * 100 + 200
            )
            if low:
                state.recovered_fuel_streak = 0
                if state.last_battery_low is not True:
                    state.low_fuel_streak += 1
                    if state.low_fuel_streak >= 3:
                        was_low = state.last_battery_low
                        if was_low is False or (
                            was_low is None
                            and not state.low_battery_memory_recorded
                        ):
                            description = (
                                "My fuel gauge reports a sustained low charge"
                                if was_low is False
                                else (
                                    "My fuel gauge started and remains at a "
                                    "sustained low charge"
                                )
                            )
                            changes.append(SceneChange("battery_low", description, 1.0))
                            state.low_battery_memory_recorded = True
                        state.last_battery_low = True
                        state.low_fuel_streak = 0
                        dock_request_initial_low = (was_low is None)
            elif recovered:
                state.low_fuel_streak = 0
                state.recovered_fuel_streak += 1
                if state.recovered_fuel_streak >= 2:
                    if state.last_battery_low:
                        state.last_battery_recovery_at = received_at
                    state.last_battery_low = False
                    state.recovered_fuel_streak = 0
                    state.low_battery_dock_episode_attempted = False
                    dock_recovered = auto_dock and fresh_fuel
            else:
                state.low_fuel_streak = 0
                state.recovered_fuel_streak = 0
    else:
        # Invalid or stale evidence breaks confirmation without rewinding
        # the last accepted acquisition within this WROOM boot.
        state.low_fuel_streak = 0
        state.recovered_fuel_streak = 0
    return PowerObservation(
        fuel_boot=fuel_boot,
        fuel_seq=fuel_seq if type(fuel_seq) is int else None,
        previous_fuel_seq=previous_fuel_seq,
        fuel_age_ms=fuel_age,
        fresh_fuel=fresh_fuel,
        dock_request_initial_low=dock_request_initial_low,
        dock_recovered=dock_recovered,
    )


def _observe_belly(
    state: AuxSensorState,
    robot: RobotConfig,
    force: dict[str, Any],
    aux_boot: int | None,
    request_elapsed_ms: float,
    changes: list[SceneChange],
) -> None:
    belly_seq = force.get("belly_seq")
    belly_age = force.get("belly_age_ms")
    belly_reading = {
        "valid": force.get("belly_valid") is True,
        "seq": belly_seq,
        "age_ms": belly_age,
    }
    belly_threshold = robot.squeeze_raw_threshold
    commissioning = robot.squeeze_raw_commissioning
    if (belly_threshold is not None
            and commissioning is not None
            and 100 <= belly_threshold < ADS1115_3V3_RAIL_COUNTS
            and commissioning.threshold_allowed(belly_threshold)
            and aux_boot is not None
            and fresh_aux_acquisition(
                belly_reading, previous_seq=None, max_age_ms=500,
                elapsed_ms=request_elapsed_ms,
            )):
        # ADS1115 channel 0 is the belly FSR; channel 1 is the jaw contact.
        # An invalid or clipped jaw channel must not suppress belly squeeze.
        # Both remain nonlinear raw ADC values, never Newtons.
        if fresh_aux_acquisition(
            belly_reading, previous_seq=state.last_belly_seq, max_age_ms=500,
            elapsed_ms=request_elapsed_ms,
        ):
            state.last_belly_seq = belly_seq
            squeezed, squeeze_event = belly_pressure_transition(
                force["adc"][0],
                belly_threshold,
                state.last_force_squeeze,
                polarity=commissioning.polarity,
            )
            if squeeze_event is not None:
                changes.append(squeeze_event)
            state.last_force_squeeze = squeezed
    else:
        state.last_force_squeeze = None
        if aux_boot is None:
            state.last_belly_seq = None


def _observe_proximity_and_gesture(
    state: AuxSensorState,
    robot: RobotConfig,
    proximity: dict[str, Any],
    request_elapsed_ms: float,
    changes: list[SceneChange],
) -> None:
    prox_seq = proximity.get("seq")
    prox_age = proximity.get("age_ms")
    prox_fresh = (
        proximity["valid"]
        and type(prox_seq) is int and 1 <= prox_seq <= 0xffffffff
        and type(prox_age) is int and 0 <= prox_age < 350
        and type(request_elapsed_ms) in (int, float)
        and 0 <= request_elapsed_ms < 350
        and prox_age + request_elapsed_ms < 350
    )
    if robot.proximity_near_raw_threshold is not None and prox_fresh:
        prox_adv = sensor_counter_advance(prox_seq, state.last_proximity_seq)
        if prox_adv != 0:
            state.last_proximity_seq = prox_seq
            near = proximity["raw"] >= robot.proximity_near_raw_threshold
            if state.last_near_hand is False and near:
                changes.append(SceneChange(
                    "nearby_object",
                    "My calibrated proximity sensor noticed a nearby object",
                    1.0,
                ))
            state.last_near_hand = near
    else:
        state.last_near_hand = None

    gesture = proximity["gesture"]
    count = proximity["gesture_events"]
    g_age = proximity.get("g_age_ms")
    gesture_fresh = (
        type(g_age) is int and 0 <= g_age < 2000
        and type(request_elapsed_ms) in (int, float)
        and 0 <= request_elapsed_ms < 2000
        and g_age + request_elapsed_ms < 2000
    )
    advance = (
        sensor_counter_advance(count, state.last_gesture_events)
        if proximity["valid"] else None
    )
    if not proximity["valid"]:
        state.last_gesture_events = None
    elif advance != 0:
        # Stale backwards responses cannot rewind a valid baseline;
        # uint32 wrap is a legitimate one-step gesture transition.
        state.last_gesture_events = count
    if (
        proximity["valid"]
        and gesture_fresh
        and advance is not None and 0 < advance <= 3
        and gesture in _GESTURE_DIRECTIONS
    ):
        direction = _GESTURE_DIRECTIONS[gesture]
        changes.append(SceneChange(
            "hand_wave", f"My hand gesture sensor observed a {direction} wave", 1.0
        ))


def evaluate_aux_sample(
    state: AuxSensorState,
    robot: RobotConfig,
    data: dict[str, Any],
    *,
    request_elapsed_ms: float,
    received_at: float,
    on_dock_inhibit_changed: Callable[[bool], None] | None = None,
) -> AuxObservationResult:
    """Validate boot epoch and apply one aux telemetry snapshot into typed state."""
    # The selected WROOM /api/aux serializer carries its per-boot epoch as
    # force.boot_id / proximity.boot_id even when the FSR is unqualified.
    boot_id = data["force"].get("boot_id") or data["proximity"].get("boot_id")
    if boot_id is not None:
        admitted, boot_changed = admit_boot_epoch(
            boot_id, state.last_aux_boot_id, state.retired_aux_boot_ids,
        )
        if not admitted:
            state.dock_guard.invalidate()
            state.low_fuel_streak = state.recovered_fuel_streak = 0
            return AuxObservationResult(admitted=False)
        if boot_changed:
            reset_aux_state_on_boot_change(state, boot_id)
    elif state.last_aux_boot_id is not None:
        # Once authenticated epoch evidence exists, never downgrade to legacy
        # epochless packets that could replay the older boot.
        state.dock_guard.invalidate()
        state.low_fuel_streak = state.recovered_fuel_streak = 0
        return AuxObservationResult(admitted=False)

    state.aux_reads += 1
    changes: list[SceneChange] = []
    _observe_paw(state, robot, data["pulse"], request_elapsed_ms, changes)
    _observe_ambient(state, robot, data["climate"], request_elapsed_ms, changes)
    _observe_bmp280(state, robot, data.get("bmp280"), request_elapsed_ms, changes)
    _observe_nfc(state, data.get("nfc"), changes)
    aux_boot = aux_boot_epoch(data)
    _observe_dock(state, data.get("dock"), aux_boot, request_elapsed_ms, on_dock_inhibit_changed)
    power = _observe_power(
        state, robot, data["power"], aux_boot, request_elapsed_ms, received_at, changes,
    )
    if state.nose_dial.observe(
        data["angles"], boot_id=aux_boot,
        threshold=robot.nose_twist_threshold_counts,
        request_elapsed_ms=request_elapsed_ms,
    ):
        changes.append(SceneChange(
            "nose_twist", "My magnetic nose dial was rotated", 1.0
        ))
    _observe_belly(state, robot, data["force"], aux_boot, request_elapsed_ms, changes)
    _observe_proximity_and_gesture(state, robot, data["proximity"], request_elapsed_ms, changes)
    return AuxObservationResult(admitted=True, changes=changes, power=power)
