"""Cohesive WROOM body-sensor observation handlers extracted from PetController.

Covers MPU6050 handling, body safety faults, CAP1188 zones, optional bumper/reed/PIR
counters, calibrated side-range detection, and body touch counters. No asyncio polling,
SQLite, or motor authority originates here.
"""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Protocol

from .calibration import calibration_digest
from .config import RobotConfig, Settings
from .handling import HandlingGate
from .memory import StoredObservation
from .pet_aux import admit_boot_epoch, sensor_counter_advance
from .sensor_event_contract import has_fresh_floor_loss, has_fresh_floor_support
from .side_ranging import SideRangeCalibration, SideRangeEvents
from .virtual_desk import VirtualDeskHead
from .vision import SceneChange


@dataclass
class BodyBatch:
    source_head: object | None = None
    received_continuous_at: float | None = None
    offered_turn_gen: int | None = None
    offered_quiet_revision: int | None = None
    offered_deep_focus_revision: int | None = None
    publications: list[Callable[[], Awaitable[object]]] = field(default_factory=list)
    cleanup_errors: list[Exception] = field(default_factory=list)

    async def finish(self) -> None:
        for publish in self.publications:
            await publish()
        if self.cleanup_errors:
            primary = self.cleanup_errors[0]
            for error in self.cleanup_errors[1:]:
                primary.add_note(
                    f"Additional body cleanup failure: {type(error).__name__}: {error}",
                )
            raise primary


class BodySensorState(Protocol):
    enabled: bool
    generation: int
    events: int
    handling_events: int
    safety_fault_events: int
    last_event: str | None
    last_error: str | None
    last_aux_kind: str | None
    quiet_changed_at: float
    quiet_revision: int
    deep_focus_revision: int
    last_initiative_gate_reason: str | None
    deferred_speech_candidate: object
    handling_gate: HandlingGate
    last_imu_at: float | None
    last_imu_continuous_at: float | None
    last_safety_fault: str | None
    last_safety_ready: bool | None
    last_safety_received_at: float
    last_social_ready_continuous_at: float | None
    last_social_fault_at: float
    lift_reference: tuple[float, float, float] | None
    last_cap_events: int | None
    last_cap_mask: int | None
    last_extra_mask: int | None
    last_extra_events: dict[str, int] | None
    last_extra_boot_id: int | None
    retired_extra_boot_ids: set[int]
    side_events: SideRangeEvents
    last_touch_count: int | None
    last_touch_events: dict[str, int] | None
    last_touch_boot_id: int | None
    retired_touch_boot_ids: set[int]
    touch_burst_generation: int | None

    def suppress_initiative(self, reason: str, *, legacy_reason: str | None = None) -> None: ...


class BodySensorHost(Protocol):
    settings: Settings
    heads: dict[str, Any]
    _closed: bool
    _side_calibrations: dict[str, tuple[Path, str, SideRangeCalibration]]
    _speech_participants: set[str]
    _speech_task: object
    on_local_fault: Callable[[str], Awaitable[object]] | None

    def _fleet_human_turn_generation(self) -> int | None: ...
    def _observation_age_s(
        self,
        offered_at: float,
        offered_continuous_at: float | None = None,
        *,
        now_monotonic: float | None = None,
        now_continuous: float | None = None,
    ) -> float | None: ...
    def _notify_sensor(
        self,
        robot_id: str,
        kind: str,
        *,
        received_at: float | None = None,
        received_continuous_at: float | None = None,
        detail: str | None = None,
        side: str | None = None,
    ) -> None: ...
    async def _persist_body_observation(
        self, robot_id: str, change: SceneChange, *, source_head: object | None = None,
    ) -> StoredObservation | None: ...
    async def _publish_body_observation(
        self,
        robot_id: str,
        generation: int,
        change: SceneChange,
        received_at: float,
        *,
        offer_speech: bool = True,
        batch: BodyBatch | None = None,
    ) -> None: ...
    def _consider_speech(
        self,
        robot_id: str,
        change: SceneChange,
        generation: int,
        *,
        received_at: float | None = None,
        received_continuous_at: float | None = None,
        offered_turn_gen: int | None = None,
        offered_quiet_revision: int | None = None,
        offered_deep_focus_revision: int | None = None,
        observation: StoredObservation | None = None,
        source_head: object | None = None,
        body_epoch_current: Callable[[], bool] | None = None,
    ) -> bool: ...
    async def _notify_touch_safety_stop(self, robot_id: str, generation: int) -> None: ...
    async def _remember_touch(
        self,
        robot_id: str,
        generation: int,
        kind: str,
        phrase: str,
        *,
        received_at: float,
        received_continuous_at: float | None = None,
        batch: BodyBatch | None = None,
    ) -> None: ...
    async def _cancel_speech(self, robot_id: str) -> None: ...
    def _clear_deferred_speech(self, state: Any) -> None: ...


def sensor_source_allowed(
    host: BodySensorHost, robot_id: str, source: object, frame: object = None,
) -> bool:
    """Only the configured virtual desk may provide simulated sensor observations."""
    virtual = host.settings.mode == "simulation"
    if isinstance(frame, dict) and (frame.get("provenance_source") == "virtual") != virtual:
        return False
    if not virtual:
        return not isinstance(source, VirtualDeskHead)
    active = host.heads.get(robot_id)
    return (
        isinstance(active, VirtualDeskHead) and active.id == robot_id
        and (source is None or source is active)
    )


async def observe_imu(
    host: BodySensorHost,
    state: BodySensorState,
    robot_id: str,
    generation: int,
    body: dict[str, Any],
    *,
    received_at: float,
    request_elapsed_ms: float = 0.0,
    received_continuous_at: float | None = None,
    batch: BodyBatch | None = None,
    invalidate_spatial: Callable[[str], None] | None = None,
) -> None:
    """Connect genuine WROOM six-axis telemetry to contextual pet events."""
    if not state.enabled or state.generation != generation or host._closed:
        return
    turn_gen = host._fleet_human_turn_generation()
    if batch is not None:
        # This first observer samples the fleet turn before any packet cleanup awaits.
        batch.offered_turn_gen = turn_gen
    admission_s = host._observation_age_s(received_at, received_continuous_at)
    if admission_s is None:
        state.handling_gate._revoke_pose_keep_acquisition()
        return
    total_elapsed_ms = float(request_elapsed_ms) + admission_s * 1000.0
    if (
        received_continuous_at is not None
        and state.last_imu_at is not None
        and state.last_imu_continuous_at is not None
    ):
        gap_s = host._observation_age_s(
            state.last_imu_at,
            state.last_imu_continuous_at,
            now_monotonic=received_at,
            now_continuous=received_continuous_at,
        )
        if gap_s is None or gap_s > 1.0:
            state.handling_gate._revoke_pose_keep_acquisition()
    state.last_imu_at = received_at
    if received_continuous_at is not None:
        state.last_imu_continuous_at = received_continuous_at
    robot = host.settings.robot(robot_id)
    events = state.handling_gate.observe(
        body, received_at,
        hardware=host.settings.mode == "hardware",
        tilt_threshold_deg=robot.handling_tilt_threshold_deg,
        shake_delta_mg=robot.handling_shake_delta_mg,
        request_elapsed_ms=total_elapsed_ms,
    )
    ongoing_shake = (
        state.handling_gate.shake_hits == 2
        and state.handling_gate.last_at == received_at
        and "handling_shake" not in events
    )
    if not events and not ongoing_shake:
        return
    source_head = (batch.source_head if batch is not None and batch.source_head is not None
                   else host.heads.get(robot_id))
    source_boot = state.handling_gate.last_boot_id

    async def publish() -> None:
        if not state.enabled or state.generation != generation:
            return
        if ongoing_shake and invalidate_spatial is not None:
            invalidate_spatial(robot_id)
        for kind in events:
            if not state.enabled or state.generation != generation:
                return
            description = (
                "My qualified MPU6050 sensed sustained movement away "
                "from my startup upright orientation"
                if kind == "handling_tilt" else
                "My qualified MPU6050 sensed a short acceleration and rotation event"
            )
            change = SceneChange(kind, description, 1.0)
            host._notify_sensor(
                robot_id, kind, received_at=received_at,
                received_continuous_at=received_continuous_at,
            )
            state.events += 1
            state.handling_events += 1
            state.last_event = description
            stored = await host._persist_body_observation(
                robot_id, change,
                source_head=source_head if batch is None or not batch.cleanup_errors else None,
            )
            if stored is None or (batch is not None and batch.cleanup_errors):
                continue
            host._consider_speech(
                robot_id, change, generation, received_at=received_at,
                received_continuous_at=received_continuous_at,
                offered_turn_gen=turn_gen,
                offered_quiet_revision=(
                    batch.offered_quiet_revision if batch is not None else None
                ),
                offered_deep_focus_revision=(
                    batch.offered_deep_focus_revision if batch is not None else None
                ),
                observation=stored, source_head=source_head,
                body_epoch_current=lambda: state.handling_gate.last_boot_id == source_boot,
            )

    if batch is None:
        await publish()
    else:
        batch.publications.append(publish)


async def observe_body_safety(
    host: BodySensorHost,
    state: BodySensorState,
    robot_id: str,
    generation: int,
    body: dict[str, Any],
    *,
    received_at: float,
    now_monotonic: Callable[[], float],
    request_elapsed_ms: float = 0.0,
    batch: BodyBatch | None = None,
) -> None:
    """Record actual local WROOM fault transitions, never inferred movement."""
    if not state.enabled or state.generation != generation:
        return
    safety = body.get("safety")
    fault = safety.get("fault") if isinstance(safety, dict) else None
    invalid = (
        not isinstance(fault, str) or not 1 <= len(fault) <= 48
        or not isinstance(safety, dict)
        or safety.get("required") is not True
        or type(safety.get("ready")) is not bool
        or any(ch not in "abcdefghijklmnopqrstuvwxyz_" for ch in fault)
    )
    previous = state.last_safety_fault
    new_fault = not invalid and previous != fault and fault not in ("none", "not_required")
    readiness_lost = (
        not new_fault and previous == "none" and state.last_safety_ready is True
        and received_at >= state.last_safety_received_at
        and (invalid or fault != "none" or not safety["ready"])
        and host.settings.mode == "hardware"
    )
    if new_fault or readiness_lost:
        state.last_social_fault_at = now_monotonic()
    if invalid:
        if received_at >= state.last_safety_received_at:
            state.last_safety_ready = None
            state.last_social_ready_continuous_at = None
            state.last_safety_received_at = received_at
        return
    # A routine status received before a fault must not clear the fault
    # while its urgent stop is pending.
    if (previous not in (None, "none", "not_required")
            and fault in ("none", "not_required")
            and (fault != "none" or safety["ready"] is not True
                 or received_at <= state.last_safety_received_at)):
        if received_at > state.last_safety_received_at:
            state.last_safety_received_at = received_at
            state.last_safety_ready = False
            state.last_social_ready_continuous_at = None
        return
    if received_at >= state.last_safety_received_at:
        state.last_safety_ready = safety["ready"]
        state.last_social_ready_continuous_at = None
        if safety["ready"] and batch is not None:
            stamp = batch.received_continuous_at
            state.last_social_ready_continuous_at = stamp if stamp is not None else -math.inf
        state.last_safety_received_at = received_at
        state.last_safety_fault = fault
    elif fault not in ("none", "not_required") or safety["ready"] is not True:
        # Fail closed on ambiguous older unsafe reports without overwriting
        # the newer coherent fault kind or timestamp; defensive stop still fires.
        state.last_safety_ready = False
        state.last_social_ready_continuous_at = None
    else:
        return
    gate = state.handling_gate
    same_lift = state.lift_reference is not None and state.lift_reference is gate.reference
    if (not same_lift or fault not in ("floor_out_of_range", "touch_active")
            or (fault == "touch_active" and gate.upright_at != received_at)):
        state.lift_reference = None
    if fault == "touch_active" or previous is None:
        if (new_fault and safety["ready"] is False and state.enabled
                and state.generation == generation
                and host.on_local_fault is not None):
            try:
                await host.on_local_fault(robot_id)
            except Exception as exc:
                state.last_error = (
                    f"Local safety baseline/touch stop: {type(exc).__name__}: {str(exc)[:80]}"
                )
        return
    if (
        previous == fault
        or fault in ("none", "not_required")
        or safety["ready"] is True
        or not state.enabled
        or state.generation != generation
    ):
        if (fault == "none" and safety["ready"] is True
                and state.enabled and state.generation == generation
                and previous in ("floor_out_of_range", "touch_active") and same_lift
                and gate.upright_at == received_at
                and has_fresh_floor_support(
                    body.get("ranges"), body.get("imu"), request_elapsed_ms=request_elapsed_ms,
                )):
            host._notify_sensor(robot_id, "stable_putdown", received_at=received_at)
        return
    sensor = safety.get("sensor")
    location = (
        f" at channel {sensor}" if type(sensor) is int and 0 <= sensor <= 4
        else ""
    )
    detail = f"{fault}_ch{sensor}" if type(sensor) is int and 0 <= sensor <= 4 else fault
    if (fault == "floor_out_of_range"
            and state.handling_gate.upright_at == received_at
            and has_fresh_floor_loss(
                body.get("ranges"), body.get("imu"), request_elapsed_ms=request_elapsed_ms,
            )):
        detail = "floor_out_of_range_upright_lift"
        state.lift_reference = state.handling_gate.reference
    detail = detail[:64]
    description = (
        f"My WROOM body reported a latched {fault} safety fault{location} "
        "and disarmed motion"
    )
    state.safety_fault_events += 1
    state.events += 1
    state.last_event = description
    if host.on_local_fault is not None:
        try:
            await host.on_local_fault(robot_id)
        except Exception as exc:
            state.last_error = f"Local stop: {type(exc).__name__}: {str(exc)[:80]}"
    if state.enabled and state.generation == generation:
        host._notify_sensor(robot_id, "safety_fault", received_at=received_at, detail=detail)
    publish = partial(
        host._persist_body_observation, robot_id,
        SceneChange("safety_fault", description, 1.0),
    )
    if batch is not None:
        batch.publications.insert(0, publish)
    else:
        await publish()


async def observe_cap(
    host: BodySensorHost,
    state: BodySensorState,
    robot_id: str,
    generation: int,
    extra: dict[str, Any],
    *,
    received_at: float,
    batch: BodyBatch | None = None,
) -> None:
    """Record actual CAP1188 rising-zone counters, never assume optional contact."""
    if not {"cap", "cap_ok", "cap_events"}.issubset(extra):
        return
    mask, good, count = extra["cap"], extra["cap_ok"], extra["cap_events"]
    if (type(mask) is not int or not 0 <= mask <= 255
            or type(good) is not bool
            or type(count) is not int or not 0 <= count <= 0xffffffff):
        return
    if not state.enabled or state.generation != generation or host._closed:
        return
    if not good:
        state.last_cap_events = None
        state.last_cap_mask = None
        return
    old = state.last_cap_events
    prior_mask = state.last_cap_mask
    if old is None:
        state.last_cap_events = count
        state.last_cap_mask = mask
        return
    advance = sensor_counter_advance(count, old)
    if advance == 0:
        if count == old and prior_mask is not None:
            state.last_cap_mask = None if mask & ~prior_mask else mask
        return
    if advance is None or advance > 8:
        state.last_cap_events = count
        state.last_cap_mask = mask
        return
    delta = advance
    state.last_cap_events = count
    state.last_cap_mask = mask
    if not state.enabled or state.generation != generation:
        return
    rising = mask & (~prior_mask & 0xFF) if prior_mask is not None else 0
    if delta == 1 and rising.bit_count() == 1:
        zone = rising.bit_length()
        description = f"My physical CAP1188 petting pad {zone} was touched"
    else:
        description = (
            f"My physical CAP1188 petting pads registered {delta} new touch "
            f"{'contact' if delta == 1 else 'contacts'}"
            + (f"; currently active zones bitmask {mask}" if mask else "")
        )
    state.events += 1
    state.last_event = description
    change = SceneChange("petting_zone", description, 1.0)
    host._notify_sensor(robot_id, "petting_zone", received_at=received_at)
    await host._publish_body_observation(
        robot_id, generation, change, received_at, batch=batch,
    )


async def observe_optional(
    host: BodySensorHost,
    state: BodySensorState,
    robot_id: str,
    generation: int,
    body: dict[str, Any],
    *,
    received_at: float,
    batch: BodyBatch | None = None,
    cap_callback: Callable[..., Awaitable[None]] | None = None,
) -> None:
    """Use real WROOM mask and counters, without inventing sensor evidence."""
    extra = body.get("extras")
    if not isinstance(extra, dict):
        return
    mask = extra.get("mask")
    if type(mask) is not int or not 0 <= mask <= 7:
        return
    keys = ("bumps", "reed_count", "pir_count")
    if any(type(extra.get(key)) is not int or not 0 <= extra[key] <= 0xffffffff
           for key in keys):
        return
    if any(type(extra.get(key)) is not bool for key in ("bumper", "reed", "pir")):
        return
    if not state.enabled or state.generation != generation or host._closed:
        return

    reported_boot_ids = [
        section["boot_id"]
        for name in ("imu", "side_ranges")
        if isinstance((section := body.get(name)), dict)
        and "boot_id" in section
    ]
    if reported_boot_ids:
        if (any(type(value) is not int or not 1 <= value <= 0xffffffff
                for value in reported_boot_ids)
                or len(set(reported_boot_ids)) != 1):
            return
        boot_id = reported_boot_ids[0]
        admitted, boot_changed = admit_boot_epoch(
            boot_id, state.last_extra_boot_id, state.retired_extra_boot_ids,
        )
        if not admitted:
            return
        if state.last_extra_boot_id is not None and boot_changed:
            state.last_extra_events = None
            state.last_extra_mask = None
            state.last_cap_events = None
            state.last_cap_mask = None
        state.last_extra_boot_id = boot_id
    elif state.last_extra_boot_id is not None:
        return

    owns_batch = batch is None
    if batch is None:
        batch = BodyBatch()
    cap_fn = cap_callback if cap_callback is not None else partial(observe_cap, host, state)
    batch.publications.append(partial(
        cap_fn, robot_id, generation, dict(extra),
        received_at=received_at, batch=batch,
    ))

    values = {key: extra[key] for key in keys}
    previous = state.last_extra_events
    previous_mask = state.last_extra_mask

    if previous is None or previous_mask is None:
        state.last_extra_mask = mask
        state.last_extra_events = dict(values)
    else:
        for key, bit, kind, description in (
            ("bumps", 1, "bumper",
             "My optional bumper registered a contact and stopped my tracks"),
            ("reed_count", 2, "magnet",
             "My optional reed switch detected a magnetic accessory closure"),
            ("pir_count", 4, "pir",
             "My optional PIR detected changing infrared motion, not an identified person"),
        ):
            if not state.enabled or state.generation != generation or host._closed:
                break
            current = values[key]
            prior = previous.get(key)
            advance = sensor_counter_advance(current, prior)
            if advance == 0 and current != prior:
                continue
            state.last_extra_mask = (state.last_extra_mask & ~bit) | (mask & bit)
            if not (mask & bit and previous_mask & bit) or advance is None:
                state.last_extra_events[key] = current
                continue
            if advance == 0:
                continue
            if advance > 20:
                state.last_extra_events[key] = current
                continue
            state.last_extra_events[key] = current
            if key == "bumps":
                if host.on_local_fault is not None:
                    try:
                        await host.on_local_fault(robot_id)
                    except Exception as exc:
                        state.last_error = f"Bumper stop: {type(exc).__name__}: {str(exc)[:80]}"
                if state.enabled and state.generation == generation and not host._closed:
                    try:
                        await host._cancel_speech(robot_id)
                    except (TimeoutError, RuntimeError) as exc:
                        batch.cleanup_errors.append(exc)
            change = SceneChange(kind, description, 1.0)
            if state.enabled and state.generation == generation:
                state.events += 1
                state.last_event = description
                host._notify_sensor(robot_id, kind, received_at=received_at)
            batch.publications.append(partial(
                host._publish_body_observation,
                robot_id, generation, change, received_at, offer_speech=key != "bumps",
                batch=batch,
            ))

    if owns_batch:
        await batch.finish()


def verified_side_threshold(
    host: BodySensorHost,
    state: BodySensorState,
    robot: RobotConfig,
) -> int | None:
    """Load and verify measured side-range calibration against robot config."""
    path = robot.side_calibration
    if path is None:
        state.side_events.reset_votes()
        return None
    try:
        raw_text = path.read_text(encoding="utf-8")
        digest = calibration_digest(raw_text)
        cached = host._side_calibrations.get(robot.id)
        if cached is not None and cached[0] == path and cached[1] == digest:
            calibration = cached[2]
        else:
            calibration = SideRangeCalibration.load(path)
            host._side_calibrations[robot.id] = (path, digest, calibration)
            state.side_events.reset_votes()
        calibration.verify_ready(
            robot_id=robot.id,
            head_device_id=robot.device_id or None,
        )
        configured_mm = robot.side_near_threshold_mm
        if configured_mm is not None and configured_mm != calibration.side_near_threshold_mm:
            raise ValueError(
                "Configured side_near_threshold_mm mismatches measured side calibration"
            )
    except (OSError, UnicodeError, ValueError) as exc:
        state.last_error = f"Side calibration rejected: {type(exc).__name__}"
        state.side_events.reset_votes()
        return None
    return calibration.side_near_threshold_mm


async def observe_side_ranges(
    host: BodySensorHost,
    state: BodySensorState,
    robot_id: str,
    generation: int,
    body: dict[str, Any],
    *,
    request_elapsed_ms: float = 0.0,
    received_at: float,
    received_continuous_at: float | None = None,
    offered_turn_gen: int | None = None,
    source_head: object | None = None,
) -> None:
    """Admit read-only channels 5..7 through the same per-boot acquisition fence."""
    robot = host.settings.robot(robot_id)
    source_head = source_head if source_head is not None else host.heads.get(robot_id)
    if (not state.enabled or state.generation != generation or host._closed
            or not sensor_source_allowed(host, robot_id, source_head, body)):
        return
    virtual = host.settings.mode == "simulation"
    if virtual and body.get("robot_id") != robot_id:
        return
    near_mm = (
        (robot.side_near_threshold_mm or 150) if virtual
        else verified_side_threshold(host, state, robot)
    )
    if near_mm is None:
        return
    side_quiet_rev = state.quiet_revision
    side_focus_rev = state.deep_focus_revision
    detected = state.side_events.observe(
        body, now=received_at, near_mm=near_mm,
        require_hardware_identity=True,
        request_elapsed_ms=request_elapsed_ms,
        continuous_at=received_continuous_at,
    )
    source_boot = state.side_events.active_boot_id
    for direction, mm in detected:
        if not state.enabled or state.generation != generation:
            return
        change = SceneChange(
            "side_object",
            f"My {'virtual' if virtual else 'physical'} {direction} distance sensor "
            f"noticed an object "
            f"about {mm} mm away; this is not a mapped obstacle",
            1.0,
        )
        state.events += 1
        state.last_event = change.description
        state.last_aux_kind = change.kind
        host._notify_sensor(
            robot_id, change.kind, received_at=received_at,
            received_continuous_at=received_continuous_at, side=direction,
        )
        stored = await host._persist_body_observation(robot_id, change, source_head=source_head)
        if stored is None:
            continue
        host._consider_speech(
            robot_id, change, generation, received_at=received_at,
            received_continuous_at=received_continuous_at,
            offered_turn_gen=offered_turn_gen,
            offered_quiet_revision=side_quiet_rev,
            offered_deep_focus_revision=side_focus_rev,
            observation=stored, source_head=source_head,
            body_epoch_current=lambda: state.side_events.active_boot_id == source_boot,
        )


async def observe_touch(
    host: BodySensorHost,
    state: BodySensorState,
    robot_id: str,
    generation: int,
    body: dict[str, Any],
    *,
    received_at: float,
    now_monotonic: Callable[[], float],
    batch: BodyBatch | None = None,
    end_touch_burst: Callable[[str], None] | None = None,
) -> None:
    """Consume WROOM edge and typed touch counters without manufacturing frames."""
    touch = body.get("touch") if isinstance(body, dict) else None
    if not isinstance(touch, dict):
        return
    count = touch.get("count")
    if type(count) is not int or not 0 <= count <= 0xffffffff:
        return
    if not state.enabled or state.generation != generation or host._closed:
        return
    reported_boot_ids = [
        section["boot_id"]
        for name in ("imu", "side_ranges")
        if isinstance((section := body.get(name)), dict)
        and "boot_id" in section
    ]
    if reported_boot_ids:
        if (any(type(value) is not int or not 1 <= value <= 0xffffffff
                for value in reported_boot_ids)
                or len(set(reported_boot_ids)) != 1):
            return
        boot_id = reported_boot_ids[0]
        admitted, boot_changed = admit_boot_epoch(
            boot_id, state.last_touch_boot_id, state.retired_touch_boot_ids,
        )
        if not admitted:
            return
        if state.last_touch_boot_id is not None and boot_changed:
            state.last_touch_count = None
            state.last_touch_events = None
            state.touch_burst_generation = None
            if end_touch_burst is not None:
                end_touch_burst(robot_id)
        state.last_touch_boot_id = boot_id
    elif state.last_touch_boot_id is not None:
        return
    previous_count = state.last_touch_count
    legacy_reset = (
        not reported_boot_ids and previous_count is not None
        and previous_count > 0 and count == 0
    )
    raw_delta = 0
    if previous_count is not None and not legacy_reset:
        if reported_boot_ids:
            raw_delta = sensor_counter_advance(count, previous_count) or 0
            if count != previous_count and raw_delta == 0:
                return
        else:
            raw_delta = count - previous_count
            if raw_delta < 0:
                return
    keys = ("tap_count", "double_count", "hold_count")
    if all(key in touch for key in keys):
        counters = {key: touch[key] for key in keys}
        if any(type(v) is not int or not 0 <= v <= 0xffffffff
               for v in counters.values()):
            return
        old = state.last_touch_events
        if old is None or previous_count is None or legacy_reset:
            state.last_touch_count = count
            state.last_touch_events = counters
            return
        if reported_boot_ids:
            deltas = {
                key: sensor_counter_advance(counters[key], old[key]) or 0
                for key in keys
            }
            if any(counters[key] != old[key] and deltas[key] == 0 for key in keys):
                return
        else:
            deltas = {key: counters[key] - old[key] for key in keys}
            if any(delta < 0 for delta in deltas.values()):
                return
        state.last_touch_count = count
        state.last_touch_events = counters
        overflow = raw_delta > 20 or any(delta > 20 for delta in deltas.values())
        pending = None
        if overflow and deltas["hold_count"]:
            state.quiet_changed_at = math.nextafter(now_monotonic(), math.inf)
            state.quiet_revision += 1
            if robot_id in host._speech_participants:
                pending = host._speech_task
            reason = "touch_hold_freshness_unknown"
            if pending is not None or state.deferred_speech_candidate is not None:
                state.suppress_initiative(reason)
            else:
                state.last_initiative_gate_reason = reason
            host._clear_deferred_speech(state)
        if raw_delta > 0 or any(deltas[key] > 0 for key in keys):
            await host._notify_touch_safety_stop(robot_id, generation)
        if overflow:
            if (pending is not None and pending is host._speech_task
                    and state.enabled and state.generation == generation and not host._closed):
                try:
                    await host._cancel_speech(robot_id)
                except (TimeoutError, RuntimeError) as exc:
                    if batch is None:
                        raise
                    batch.cleanup_errors.append(exc)
            return
        for key, kind, phrase in (
            ("hold_count", "touch_hold", "Someone has held my touch pad"),
            ("double_count", "touch_double", "Someone has tapped me twice"),
            ("tap_count", "touch_tap", "Someone has tapped me"),
        ):
            if deltas[key]:
                await host._remember_touch(
                    robot_id, generation, kind, phrase,
                    received_at=received_at,
                    received_continuous_at=(
                        batch.received_continuous_at if batch is not None else None
                    ),
                    batch=batch,
                )
        return

    if any(key in touch for key in keys):
        return
    if state.last_touch_events is not None and not legacy_reset:
        return
    state.last_touch_count = count
    if previous_count is None or legacy_reset:
        state.last_touch_events = None
        return

    if raw_delta > 0:
        await host._notify_touch_safety_stop(robot_id, generation)
    if 0 < raw_delta <= 20:
        await host._remember_touch(
            robot_id, generation, "touch", "Someone has just touched my body",
            received_at=received_at,
            received_continuous_at=(
                batch.received_continuous_at if batch is not None else None
            ),
            batch=batch,
        )
