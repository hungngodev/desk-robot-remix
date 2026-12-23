"""Derived per-capability readiness from observed telemetry and runtime state."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

CapabilityStatus = Literal["ready", "needs_setup", "unavailable", "fault"]

_SETUP_FAULTS = frozenset({
    "uncalibrated",
    "imu_attitude_unqualified",
    "lift_limits_unqualified",
    "jaw_limits_unqualified",
    "directional_clearance_unqualified",
})
_UNAVAILABLE_FAULTS = frozenset({
    "motor_cutoff_unqualified",
    "missing_guard",
    "imu_missing_or_stale",
    "imu_low_g_status_unavailable",
    "fuel_monitor_missing_or_stale",
    "dc_driver_fault_unavailable",
    "dock_gpio_missing_or_stale",
    "directional_sensor_stale",
})
_DOCK_FAULTS = frozenset({
    "dock_power_connected",
    "dock_monitor_latched",
    "dock_gpio_missing_or_stale",
})


@dataclass(frozen=True)
class CapabilityState:
    ready: bool
    state: CapabilityStatus
    blockers: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "ready": self.ready,
            "state": self.state,
            "blockers": list(self.blockers),
        }


@dataclass(frozen=True)
class _BodySnapshot:
    present: bool
    safety_ready: bool | None
    safety_fault: str | None
    setup_imu: bool | None
    setup_lift: bool | None
    setup_grip: bool | None
    setup_dir: bool | None

    @classmethod
    def from_payload(cls, payload: Mapping[str, object] | None) -> _BodySnapshot:
        if not isinstance(payload, Mapping):
            return cls(False, None, None, None, None, None, None)
        safety = payload.get("safety")
        setup = payload.get("setup")
        safety_map = safety if isinstance(safety, Mapping) else {}
        setup_map = setup if isinstance(setup, Mapping) else {}
        raw_ready = safety_map.get("ready")
        raw_fault = safety_map.get("fault")
        return cls(
            present=True,
            safety_ready=raw_ready if type(raw_ready) is bool else None,
            safety_fault=raw_fault if isinstance(raw_fault, str) and raw_fault else None,
            setup_imu=setup_map.get("imu") if type(setup_map.get("imu")) is bool else None,
            setup_lift=setup_map.get("lift") if type(setup_map.get("lift")) is bool else None,
            setup_grip=setup_map.get("grip") if type(setup_map.get("grip")) is bool else None,
            setup_dir=setup_map.get("dir") if type(setup_map.get("dir")) is bool else None,
        )


def _classify_status(blockers: tuple[str, ...]) -> CapabilityStatus:
    has_unavailable = False
    for blocker in blockers:
        if (
            blocker in _UNAVAILABLE_FAULTS
            or blocker.endswith(("_unavailable", "_disabled"))
        ):
            has_unavailable = True
        elif (
            blocker not in _SETUP_FAULTS
            and not blocker.endswith("_setup_required")
            and blocker != "setup_status_missing"
        ):
            return "fault"
    return "unavailable" if has_unavailable else "needs_setup"


def _actuator_state(
    snap: _BodySnapshot,
    *,
    simulation: bool,
    host_blocked: bool,
    setup_flag: bool | None,
    setup_blocker: str,
    ignored_faults: frozenset[str] = frozenset(),
) -> CapabilityState:
    if host_blocked:
        return CapabilityState(False, "fault", ("host_stop_blocked",))
    if not snap.present:
        return CapabilityState(False, "unavailable", ("body_status_unavailable",))
    blockers: list[str] = []
    if not simulation:
        if snap.setup_imu is False:
            blockers.append("imu_attitude_unqualified")
        elif snap.setup_imu is None:
            blockers.append("setup_status_missing")
        if setup_flag is False:
            blockers.append(setup_blocker)
        elif setup_flag is None and snap.setup_imu is not None:
            blockers.append("setup_status_missing")
    fault = snap.safety_fault
    if fault and fault not in ("none", "not_required") and fault not in ignored_faults:
        blockers.append(fault)
    elif snap.safety_ready is None:
        blockers.append("safety_status_unavailable")
    elif snap.safety_ready is False and fault in (None, "none", "not_required"):
        blockers.append("safety_not_ready")
    unique = tuple(dict.fromkeys(blockers))
    if not unique:
        return CapabilityState(True, "ready", ())
    return CapabilityState(False, _classify_status(unique), unique)


def _camera_state(
    *,
    simulation: bool,
    host_blocked: bool,
    camera_ready: bool | None,
    camera_blockers: tuple[str, ...],
) -> CapabilityState:
    if host_blocked:
        return CapabilityState(False, "fault", ("host_stop_blocked",))
    blockers = list(camera_blockers)
    if not blockers and camera_ready is not True:
        blockers.append("camera_consent_disabled" if not simulation else "camera_unavailable")
    unique = tuple(dict.fromkeys(blockers))
    if not unique:
        return CapabilityState(True, "ready", ())
    return CapabilityState(False, _classify_status(unique), unique)


def _spatial_state(
    spatial_summary: Mapping[str, object] | None, *, host_blocked: bool,
) -> CapabilityState:
    if host_blocked:
        return CapabilityState(False, "fault", ("host_stop_blocked",))
    if not isinstance(spatial_summary, Mapping):
        return CapabilityState(False, "unavailable", ("spatial_runtime_unavailable",))
    blocked = spatial_summary.get("blocked_reason")
    reason = blocked if isinstance(blocked, str) and blocked else None
    if spatial_summary.get("initialized") is not True:
        return CapabilityState(False, "needs_setup", (reason or "spatial_grid_uninitialized",))
    if spatial_summary.get("anchored") is not True:
        return CapabilityState(False, "needs_setup", (reason or "spatial_map_unanchored",))
    return CapabilityState(True, "ready", ())


def _dock_state(
    snap: _BodySnapshot,
    *,
    simulation: bool,
    host_blocked: bool,
    dock_inhibited: bool,
    dock_qualified: bool,
    dock_setup_blockers: tuple[str, ...] | None = None,
) -> CapabilityState:
    if host_blocked:
        return CapabilityState(False, "fault", ("host_stop_blocked",))
    if dock_inhibited:
        return CapabilityState(False, "fault", ("dock_inhibited",))
    if not snap.present:
        return CapabilityState(False, "unavailable", ("body_status_unavailable",))
    fault = snap.safety_fault
    if fault in _DOCK_FAULTS:
        state: CapabilityStatus = "unavailable" if fault in _UNAVAILABLE_FAULTS else "fault"
        return CapabilityState(False, state, (fault,))
    if not simulation:
        if dock_setup_blockers is not None:
            if dock_setup_blockers:
                return CapabilityState(False, "needs_setup", dock_setup_blockers)
        elif not dock_qualified:
            return CapabilityState(False, "needs_setup", ("dock_motion_unqualified",))
    return _actuator_state(
        snap,
        simulation=simulation,
        host_blocked=False,
        setup_flag=snap.setup_imu if not simulation else True,
        setup_blocker="imu_attitude_unqualified",
        ignored_faults=frozenset({"lift_limits_unqualified", "jaw_limits_unqualified"}),
    )


def derive_capability_readiness(
    body_status: Mapping[str, object] | None,
    *,
    mode: str = "hardware",
    host_stop: Mapping[str, object] | None = None,
    camera_ready: bool | None = None,
    camera_blockers: tuple[str, ...] = (),
    spatial_summary: Mapping[str, object] | None = None,
    dock_inhibited: bool = False,
    dock_qualified: bool = False,
    dock_setup_blockers: tuple[str, ...] | None = None,
) -> dict[str, dict[str, object]]:
    """Derive fail-closed capability readiness for wheels, lift, grip, camera, spatial, dock."""
    simulation = mode == "simulation"
    host_blocked = isinstance(host_stop, Mapping) and host_stop.get("blocked") is True
    snap = _BodySnapshot.from_payload(body_status)
    wheels = _actuator_state(
        snap,
        simulation=simulation,
        host_blocked=host_blocked,
        setup_flag=True if simulation else snap.setup_imu,
        setup_blocker="imu_attitude_unqualified",
        ignored_faults=frozenset({"lift_limits_unqualified", "jaw_limits_unqualified"}),
    )
    turn_reverse = _actuator_state(
        snap,
        simulation=simulation,
        host_blocked=host_blocked,
        setup_flag=True if simulation else snap.setup_dir,
        setup_blocker="directional_clearance_unqualified",
        ignored_faults=frozenset({"lift_limits_unqualified", "jaw_limits_unqualified"}),
    )
    lift = _actuator_state(
        snap,
        simulation=simulation,
        host_blocked=host_blocked,
        setup_flag=True if simulation else snap.setup_lift,
        setup_blocker="lift_setup_required",
        ignored_faults=frozenset({"jaw_limits_unqualified", "directional_clearance_unqualified"}),
    )
    grip = _actuator_state(
        snap,
        simulation=simulation,
        host_blocked=host_blocked,
        setup_flag=True if simulation else snap.setup_grip,
        setup_blocker="grip_setup_required",
        ignored_faults=frozenset({"lift_limits_unqualified", "directional_clearance_unqualified"}),
    )
    camera = _camera_state(
        simulation=simulation,
        host_blocked=host_blocked,
        camera_ready=camera_ready,
        camera_blockers=camera_blockers,
    )
    spatial = _spatial_state(spatial_summary, host_blocked=host_blocked)
    dock = _dock_state(
        snap,
        simulation=simulation,
        host_blocked=host_blocked,
        dock_inhibited=dock_inhibited,
        dock_qualified=dock_qualified,
        dock_setup_blockers=dock_setup_blockers,
    )
    return {
        "wheels": wheels.to_dict(),
        "turn_reverse": turn_reverse.to_dict(),
        "lift": lift.to_dict(),
        "grip": grip.to_dict(),
        "camera": camera.to_dict(),
        "spatial": spatial.to_dict(),
        "dock": dock.to_dict(),
    }
