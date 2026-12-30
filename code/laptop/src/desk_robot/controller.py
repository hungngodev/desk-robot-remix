from __future__ import annotations

import asyncio
import contextvars
import inspect
import logging
import math
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from types import MappingProxyType
from typing import Awaitable, Callable, Literal

from .aux import validate_aux
from .calibration import Calibration
from .command_framing import (
    drive_duration_ms,
    expected_ack,
    validate_command,
)
from .config import Settings
from .dock_ir import validate_motion_ir
from .dock_progress import DockApproachProgress
from .dock_runtime import (
    detect_bounded,
    load_real_dock_calibration,
    unpack_dock_frame,
    verify_selected_dock_frame,
)
from .dock_timing import dock_time_remaining
from .dock_vision import assess_dock
from .grasp_feedback import (
    GraspHoldLease,
    await_commanded_jaw_target,
    await_commanded_lift_target,
    await_hold_interval,
    force_observation,
    fresh_jaw_sequence,
    guarded_grasp,
    require_fresh_grasp_hold,
    verify_grasp_hold,
)
from .motion_authority import HostStopState, StopConfirmationTracker
from .object_detector import select_unique_detection
from .object_search import ObjectSearchResult, summarize_search_observation
from .object_targets import ObjectTarget
from .operations import OperationError, dispatch_job_command, require_active_operation
from .operations import bounded_head_reply as _bounded_head_reply
from .operations import bounded_pulse_stop as _bounded_pulse_stop
from .operations import require_command_receipt as _require_command_receipt
from .realtime_omni_protocol import PICKUP_COLORS, PickupColor
from .sensor_event_contract import (
    fuel_sample_is_fresh,
    is_finite_number,
    is_valid_fuel_measurement,
)
from .sleep_clock import (
    ClockStamp,
    continuous_clock_supported,
    continuous_monotonic,
    is_valid_clock_sample,
    validate_elapsed_with_sleep,
)
from .spatial_bracket import BracketError
from .transport import Head, HeadError
from .vision import Detection, Vision, validated_camera_sizes


def _clock_stamp() -> ClockStamp:
    """Capture paired module-global clocks so test monkeypatches stay effective."""
    return ClockStamp(time.monotonic(), continuous_monotonic())


def _stamp_age_s(start: ClockStamp, now: ClockStamp | None = None) -> float:
    """Return suspend-inclusive elapsed seconds, or ``math.inf`` on invalid clocks."""
    current = _clock_stamp() if now is None else now
    elapsed, reason = current.elapsed_since(start)
    if reason is not None or elapsed is None:
        return math.inf
    return elapsed


def _dock_hold_result(
    reason: str,
    *,
    terminal_seat_state: str | None = None,
    help_requested: bool = False,
    include_motor_authorized: bool = False,
) -> dict:
    """Canonical non-authorizing hold payload for guarded dock approach exits."""
    result: dict[str, object] = {"phase": "hold", "reason": reason}
    if terminal_seat_state is not None:
        result["terminal_seat_state"] = terminal_seat_state
    if help_requested:
        result["help_requested"] = True
    if include_motor_authorized:
        result["motor_authorized"] = False
    result["charging_authorized"] = False
    result["physical_acceptance_pass"] = False
    return result


async def _motion_frame(
    media, robot_id: str, after: float, *, operation: Literal["exploration", "pickup"],
):
    """Reuse only a fresh post-action frame, or ask the current stream for one."""
    sources = ("proactive", "speech") if operation == "pickup" else ("proactive",)

    def eligible(frame) -> bool:
        return (
            frame.source in sources and frame.received_at > after
            and _stamp_age_s(ClockStamp(
                frame.received_at, getattr(frame, "received_continuous_at", None),
            )) <= 1.0
        )

    for frame in reversed(media.hub.frames[robot_id]):
        if eligible(frame):
            return frame

    try:
        frame = await media.wait_for_motion_frame(robot_id, after, sources=sources, timeout_s=2.0)
    except TimeoutError as exc:
        raise OperationError(f"Live {operation} camera stalled ({exc})") from exc
    return frame if frame is not None and eligible(frame) else None


async def _motion_image_size(jpeg: bytes, *, max_bytes: int) -> tuple[int, int]:
    """Validate pixels on the existing bounded native worker, not the motion loop."""
    try:
        (size,) = await _bounded_head_reply(
            validated_camera_sizes((jpeg,), max_bytes=max_bytes), seconds=2.0,
            timeout_message="Camera JPEG validation timeout",
        )
    except TimeoutError as exc:
        # TimeoutError subclasses OSError; keep timeout distinct from corrupt JPEG.
        raise OperationError("Camera JPEG validation timeout") from exc
    return size


async def _bounded_body_stop(head: Head, robot_id: str) -> dict:
    """Terminal user/task STOP must revoke WROOM arming, not just wheel speed.

    Use the existing body 'halt': motor targets zero, armed false, servo PWM
    retained for a held object. An HTTP ACK is a command receipt, not a
    physically measured wheel or grasp stop.
    """
    receipt = await _bounded_head_reply(
        head.command("halt"), seconds=1.0,
        timeout_message="WROOM STOP transport acknowledgement unconfirmed",
    )
    try:
        return _require_command_receipt(receipt, robot_id, expected_ack("halt"))
    except OperationError as exc:
        raise HeadError("WROOM STOP acknowledgement missing, failed or mismatched") from exc


def _valid_ranging_samples(
    readings: object,
    ages: object,
    *,
    max_age_inclusive: int | float,
    request_elapsed_ms: float = 0.0,
) -> bool:
    """Validate all five ToF lanes, enforcing >30 mm on forward obstacle lane 4."""
    if not is_finite_number(request_elapsed_ms) or request_elapsed_ms < 0:
        return False
    return (
        isinstance(ages, list) and len(ages) == 5
        and isinstance(readings, list) and len(readings) == 5
        and all(
            type(age) is int
            and 0 <= age <= max_age_inclusive
            and age + request_elapsed_ms <= max_age_inclusive
            for age in ages
        )
        and all(
            type(mm) is int and (31 if lane == 4 else 30) <= mm <= 1300
            for lane, mm in enumerate(readings)
        )
    )


def _require_safe_fuel_sample(
    power: object, *, min_cell_mv: int, min_soc_centi: int,
    context: str, depleted_message: str,
) -> None:
    """Reject malformed claimed-valid fuel evidence before motion decisions.

    A missing optional power section or an explicit fuel_valid:false is not
    a current measurement. The independent WROOM still owns motor cutoffs.
    """
    if power is None:
        return
    if not isinstance(power, dict) or type(power.get("fuel_valid")) is not bool:
        raise OperationError(f"{context}: malformed battery telemetry")
    if power["fuel_valid"] is False:
        return
    cell_mv = power.get("cell_mv")
    soc_centi = power.get("soc_centi")
    if not is_valid_fuel_measurement(cell_mv, soc_centi):
        raise OperationError(f"{context}: malformed battery telemetry")
    if cell_mv < min_cell_mv or soc_centi < min_soc_centi:
        raise OperationError(depleted_message)


def _require_fresh_auto_dock_fuel(
    power: object, *, max_soc_centi: int, elapsed_ms: float,
) -> None:
    """An old low-battery request is not evidence that the pack is still low."""
    if (not isinstance(power, dict) or power.get("fuel_valid") is not True
            or type(power.get("fuel_seq")) is not int
            or not 1 <= power["fuel_seq"] <= 0xffffffff
            or not fuel_sample_is_fresh(power.get("fuel_age_ms"), elapsed_ms)
            or not is_valid_fuel_measurement(power.get("cell_mv"), power.get("soc_centi"))
            or power["soc_centi"] > max_soc_centi):
        raise OperationError("Autonomous dock requires fresh low battery evidence")


def _body_fault_suffix(body: object, robot_id: str) -> str:
    """Preserve a bounded, same-robot WROOM fault code in host job errors."""
    if not isinstance(body, dict) or body.get("robot_id") != robot_id:
        return ""
    safety = body.get("safety")
    fault = safety.get("fault") if isinstance(safety, dict) else None
    if (type(fault) is str and fault != "none" and 0 < len(fault) <= 40
            and fault.isascii() and fault.isidentifier() and fault.islower()):
        return f"; WROOM safety fault={fault}"
    return ""


class _DockIrQueueExpired(Exception):
    pass


class _DockCameraQueueExpired(Exception):
    pass


_CURRENT_HEALTH_JOB: contextvars.ContextVar[Job | None] = contextvars.ContextVar(
    "desk_robot_health_job", default=None,
)
_PENDING_STOP_ERROR = "STOP requested; WROOM acknowledgement pending"


@dataclass
class Job:
    id: str
    robot_id: str
    kind: str
    state: str = "queued"
    result: dict | None = None
    error: str | None = None
    events: list[str] = field(default_factory=list)
    _motion_epoch: int | None = field(default=None, repr=False)
    _body_boot: int | None = field(default=None, repr=False)
    _motion_toggle_generation: int | None = field(default=None, repr=False)
    _origin: str | None = field(default=None, repr=False)
    _turn_current: Callable[[], bool] | None = field(default=None, repr=False)
    _terminal_stop: Literal["pending", "acknowledged", "unconfirmed"] | None = field(
        default=None, repr=False,
    )

    def data(self):
        data = asdict(self)
        data.pop("_motion_epoch")
        data.pop("_body_boot")
        data.pop("_motion_toggle_generation")
        data.pop("_origin")
        data.pop("_turn_current")
        data.pop("_terminal_stop")
        return data


def _deferred_clocks() -> tuple[float, float] | None:
    if not continuous_clock_supported():
        return None
    try:
        awake, continuous = time.monotonic(), continuous_monotonic()
    except OSError:
        return None
    if not is_valid_clock_sample(awake) or not is_valid_clock_sample(continuous):
        return None
    return awake, continuous


@dataclass
class DeferredMotionRequest:
    id: str
    robot_id: str
    kind: str
    requested_at: tuple[float, float]
    max_wait_seconds: float
    queue_generation: int
    submit_fn: Callable[[], Job] = field(repr=False)
    robot_generation: int = 0
    motion_toggle_generation: int = 0
    consent_check: Callable[[], bool] | None = field(default=None, repr=False)
    state: str = "queued"  # queued, dispatched, discarded, expired, failed
    job_id: str | None = None
    error: str | None = None

    def dispatch_sample(self) -> tuple[float, float] | None:
        now = _deferred_clocks()
        if now is not None:
            elapsed, _ = validate_elapsed_with_sleep(
                *self.requested_at, now_monotonic=now[0], now_continuous=now[1],
                require_continuous=True,
            )
            if elapsed is not None and elapsed < self.max_wait_seconds:
                return now
        self.state = "expired"
        self.error = "Deferred motion permit wait window expired"
        return None

    def data(self) -> dict:
        return {
            "id": self.id,
            "robot_id": self.robot_id,
            "kind": self.kind,
            "state": self.state,
            "job_id": self.job_id,
            "error": self.error,
            "status_url": f"/v1/robots/{self.robot_id}/deferred/{self.id}",
            "physical_action_verified": False,
        }


def _check_deferred_consent(req: DeferredMotionRequest) -> bool:
    """Retire a dequeued request when its live consent check fails."""
    if req.consent_check is None:
        return True
    try:
        if req.consent_check() is True:
            return True
    except asyncio.CancelledError:
        req.state = "discarded"
        req.error = "Deferred motion consent check cancelled; fresh consent required"
        raise
    except Exception:
        req.state = "failed"
        req.error = "Deferred motion consent check failed; fresh consent required"
        return False
    req.state = "discarded"
    req.error = "Deferred motion consent revoked; fresh consent required"
    return False


class Coordinator:
    def __init__(self, settings: Settings, heads: dict[str, Head], vision: Vision):
        self.settings = settings
        self.heads = heads
        self.vision = vision
        # Runtime injects its EXISTING continuous camera owner. Never create
        # an independent physical video client for exploration.
        self.multimodal = None
        self.locks = {r.id: asyncio.Lock() for r in settings.robots}
        # This initial fleet has ONE authorized moving pet at a time.
        # Keep ownership through WROOM STOP, not merely job-state changes.
        # A failed STOP latches the fleet until an explicit successful STOP.
        self._fleet_motion_owner: str | None = None
        self._motion_children: dict[str, tuple[asyncio.Task, ...]] = {}
        self.jobs: dict[str, Job] = {}
        self.tasks: dict[str, asyncio.Task] = {}
        self.closed = False
        self.is_quiet: Callable[[str], bool] | None = None
        self.on_robot_stop: Callable[[str], object] | None = None
        self.permits: dict[str, float] = {}
        self._permit_continuous_deadlines: dict[str, float] = {}
        self.shutdown_stop_failures: dict[str, str] = {}
        self._permit_epoch = {r.id: 0 for r in settings.robots}
        self._permit_motion_generation: dict[str, int] = {}
        self._stop_confirmations = StopConfirmationTracker(r.id for r in settings.robots)
        self._voice_active_robots: set[str] = set()
        self._voice_monitor_enforced = False
        self._voice_monitor_ready = True
        self._voice_stop_unconfirmed = False
        self._voice_block_generation = 0
        self._deferred_voice_queue: deque[DeferredMotionRequest] = deque()
        self._deferred_requests: dict[str, DeferredMotionRequest] = {}
        self._deferred_voice_generation = 0
        self._deferred_robot_generation: dict[str, int] = {}
        self._deferred_autonomous_dock: dict[str, tuple[bool, float, int]] = {}
        self._deferred_dispatch_lock = asyncio.Lock()
        self._deferred_dispatch_task: asyncio.Task | None = None
        self._last_body_status: dict[str, dict] = {}
        self._pending_stop_acks: dict[str, int] = {}
        self._owned_stop_tasks: set[asyncio.Task] = set()
        self._active_stop_by_robot: dict[tuple[str, bool, bool], asyncio.Task] = {}
        self._stop_waiters: dict[str, int] = {}
        self._optional_preemption_degraded: dict[str, dict[str, object]] = {}
        self.stationary_capture: Callable[[str, str, str], Awaitable[object | None]] | None = None

    def robot(self, robot_id):
        try:
            return self.settings.robot(robot_id)
        except KeyError as exc:
            raise OperationError("Unknown robot") from exc

    async def _hardware_preflight(self, robot_id: str) -> dict | None:
        """Read the actual WROOM safety state, never infer safety from a permit.

        The head transports this status from the body UART. This is an extra
        software refusal gate, not a substitute for the WROOM's independent
        fail-closed cliff, touch and watchdog enforcement.
        """
        if self.settings.mode != "hardware":
            return
        robot = self.robot(robot_id)
        selected_backend = robot.motor_backend
        if selected_backend not in ("stepper_28byj48", "dc_pwm_guarded"):
            raise OperationError(
                "Hardware preflight: verified motor backend is not configured"
            )
        status_started = _clock_stamp()
        reader_epoch = self._permit_epoch[robot_id]
        reader_toggle = getattr(robot, "motion_toggle_generation", 0)
        status = await _bounded_head_reply(
            self.heads[robot_id].status(), seconds=2.5,
            timeout_message="WROOM preflight status timeout",
        )
        if getattr(robot, "motion_toggle_generation", 0) != reader_toggle:
            reason = "motion_enabled toggled" if robot.motion_enabled else "motion_enabled=false"
            raise OperationError(f"{reason}; no body status admitted")
        if robot.motor_backend != selected_backend:
            raise OperationError(
                "Hardware preflight: motor backend differs from verified assembly"
            )
        if (self.closed or self._permit_epoch[robot_id] != reader_epoch
                or self.settings.mode != "hardware"):
            raise OperationError("Hardware preflight superseded before status admission")
        status_elapsed_s, status_clock_reason = _clock_stamp().elapsed_since(status_started)
        if status_clock_reason is not None or status_elapsed_s is None:
            raise OperationError("Hardware preflight: local clock invalid or regressed")
        status_elapsed_ms = max(0, int(status_elapsed_s * 1000.0))
        if not isinstance(status, dict) or status.get("robot_id") != robot_id:
            raise OperationError("Hardware preflight: body identity missing or mismatched")
        self._record_local_fault(robot_id, status)
        if (status.get("backend") != selected_backend
                or robot.motor_backend != selected_backend):
            # A firmware swap or operator profile change cannot authorize an
            # actuator driver wired for a different physical assembly.
            raise OperationError(
                "Hardware preflight: motor backend differs from verified assembly"
            )
        if status.get("armed") is not False:
            raise OperationError("Hardware preflight: guarded body must be present and disarmed")
        touch = status.get("touch")
        if not isinstance(touch, dict) or touch.get("active") is not False:
            raise OperationError("Hardware preflight: touch input unavailable or pressed")
        safety = status.get("safety")
        if (
            not isinstance(safety, dict)
            or safety.get("required") is not True
            or safety.get("ready") is not True
            or safety.get("fault") != "none"
        ):
            raise OperationError("Hardware preflight: five-channel local safety not clear")
        # Fresh six-axis identity and data are compulsory in the actual WROOM
        # motion profile. This is only a presence/freshness gate; no unmeasured
        # tilt angle or handheld state is inferred from raw sensor units.
        imu = status.get("imu")
        if (
            not isinstance(imu, dict)
            or type(imu.get("family")) is not int
            or imu["family"] not in (1, 2, 3, 4)
            or imu.get("valid") is not True
            or type(imu.get("age_ms")) is not int
            or not 0 <= imu["age_ms"] + status_elapsed_ms <= 200.0
            or any(
                not isinstance(imu.get(axis), list)
                or len(imu[axis]) != 3
                or any(type(v) is not int or not -32768 <= v <= 32767
                       for v in imu[axis])
                for axis in ("acc", "gyro")
            )
        ):
            raise OperationError("Hardware preflight: six-axis IMU missing or stale")
        ranges = status.get("ranges")
        if not isinstance(ranges, dict):
            raise OperationError("Hardware preflight: range diagnostics unavailable")
        if (
            type(ranges.get("present_mask")) is not int
            or ranges["present_mask"] != 31
            or type(ranges.get("valid_mask")) is not int
            or ranges["valid_mask"] != 31
        ):
            raise OperationError("Hardware preflight: missing or invalid ToF channels")
        ages = ranges.get("age_ms")
        readings = ranges.get("mm")
        if not _valid_ranging_samples(
            readings, ages, max_age_inclusive=199,
            request_elapsed_ms=status_elapsed_ms,
        ):
            raise OperationError("Hardware preflight: stale or malformed ranging telemetry")
        _require_safe_fuel_sample(
            status.get("power"), min_cell_mv=3350, min_soc_centi=500,
            context="Hardware preflight",
            depleted_message="Hardware preflight: battery critical (<3350 mV or <5% SoC)",
        )
        return status

    def _robot_busy(self, robot_id: str) -> bool:
        return self.locks[robot_id].locked() or any(
            job.robot_id == robot_id and job.state in {"queued", "running"}
            for job in self.jobs.values()
        )

    def _require_live_permit(self, robot_id: str) -> None:
        cont_deadline = getattr(self, "_permit_continuous_deadlines", {}).get(robot_id)
        if (
            self.permits.get(robot_id, 0) < time.monotonic()
            or (cont_deadline is not None and cont_deadline < continuous_monotonic())
        ):
            self.permits.pop(robot_id, None)
            if hasattr(self, "_permit_continuous_deadlines"):
                self._permit_continuous_deadlines.pop(robot_id, None)
            if hasattr(self, "_permit_motion_generation"):
                self._permit_motion_generation.pop(robot_id, None)
            raise OperationError("Operator permit missing or expired; enable one operation first")
        expected_toggle = getattr(self, "_permit_motion_generation", {}).get(robot_id)
        if (
            expected_toggle is not None
            and getattr(self.robot(robot_id), "motion_toggle_generation", 0) != expected_toggle
        ):
            self._retire_permit(robot_id)
            raise OperationError("motion_enabled toggled; fresh authorization required")

    def _retire_permit(self, robot_id: str) -> int:
        self._permit_epoch[robot_id] += 1
        self.permits.pop(robot_id, None)
        if hasattr(self, "_permit_continuous_deadlines"):
            self._permit_continuous_deadlines.pop(robot_id, None)
        if hasattr(self, "_permit_motion_generation"):
            self._permit_motion_generation.pop(robot_id, None)
        return self._permit_epoch[robot_id]

    def _record_local_fault(self, robot_id: str, body: object) -> None:
        if not isinstance(body, dict) or body.get("robot_id") != robot_id:
            return
        cache = getattr(self, "_last_body_status", None)
        if cache is None:
            cache = {}
            self._last_body_status = cache
        cache[robot_id] = body
        safety = body.get("safety")
        if (isinstance(safety, dict) and safety.get("required") is True
                and safety.get("fault") != "not_required"
                and _body_fault_suffix(body, robot_id)):
            self._stop_confirmations.latch_fault(robot_id)
            self._retire_permit(robot_id)
            self.discard_deferred_motion(
                robot_id=robot_id, reason="WROOM local fault; explicit recovery required",
            )
            self._notify_robot_stop(robot_id)

    def _notify_robot_stop(self, robot_id: str, *, generation: int | None = None) -> None:
        on_stop = getattr(self, "on_robot_stop", None)
        if callable(on_stop):
            try:
                on_stop(robot_id)
            except (Exception, asyncio.CancelledError) as exc:
                degraded = getattr(self, "_optional_preemption_degraded", None)
                if degraded is None:
                    degraded = {}
                    self._optional_preemption_degraded = degraded
                prev = degraded.get(robot_id, {"count": 0})
                count = prev["count"] if type(prev.get("count")) is int else 0
                degraded[robot_id] = {
                    "count": count + 1,
                    "last_error_class": type(exc).__name__,
                    "last_generation": generation,
                    "distinct_from_physical_stop": True,
                }
                logging.getLogger(__name__).warning(
                    "Optional work revocation failed for %s (%s, gen=%s)",
                    robot_id, type(exc).__name__, generation,
                )

    def optional_preemption_telemetry(self, robot_id: str) -> dict[str, object] | None:
        """Bounded per-robot optional revocation failure metadata without raw error text."""
        degraded = getattr(self, "_optional_preemption_degraded", None)
        if not isinstance(degraded, dict):
            return None
        entry = degraded.get(robot_id)
        return dict(entry) if isinstance(entry, dict) else None

    async def operator_arm(self, robot_id: str, *, require_low_battery: bool = False):
        await self._authorize_one_job(robot_id, require_low_battery=require_low_battery)
        return {
            "robot_id": robot_id,
            "operator_permit": True,
            "expires_in_seconds": 30,
            "physical_armed": False,
            "note": "One bounded job may consume this permit; no idle keepalive",
        }

    async def approach(
        self, robot_id: str, *, label: str, session_id: str, turn_id: str,
        turn_current: Callable[[], bool], max_steps: int | None,
    ) -> Job:
        """Admit one pet request under the owner's live Motion choice."""
        camera = self._camera_motion_grant()
        memory = self.settings.voice_memory_consent_generation
        if not turn_current():
            raise OperationError("Approach superseded before preflight")
        await self._authorize_one_job(robot_id)
        # No await between grant, final validation and consumption.
        try:
            self._require_camera_motion_grant(camera)
            if not turn_current() or memory != self.settings.voice_memory_consent_generation:
                raise OperationError("Approach superseded during preflight")
            return self.navigate(
                robot_id, label=label, session_id=session_id, turn_id=turn_id,
                max_steps=max_steps, turn_current=turn_current,
            )
        finally:
            if robot_id in self.permits:
                self._retire_permit(robot_id)

    async def _authorize_one_job(
        self, robot_id: str, *, require_low_battery: bool = False,
    ) -> None:
        robot = self.robot(robot_id)
        if self.closed:
            raise OperationError("Coordinator closing")
        if not robot.motion_enabled:
            raise OperationError("motion_enabled=false; no arm sent")
        if self.dock_inhibited(robot_id):
            raise OperationError("Robot seated or powered on dock; no permit granted")
        if self._stop_confirmations.blocked(robot_id):
            raise OperationError(
                "WROOM STOP pending or unconfirmed, or local fault latched; "
                "require explicit acknowledged halt"
            )
        voice_reason = self.voice_blocks_motion()
        if voice_reason is not None:
            raise OperationError(voice_reason)
        if self._robot_busy(robot_id):
            raise OperationError("Robot busy")
        # Retire any older in-flight preflight before awaiting the head.
        owner_epoch = self._retire_permit(robot_id)
        toggle_generation = getattr(robot, "motion_toggle_generation", 0)
        request_started = _clock_stamp()
        status = await self._hardware_preflight(robot_id)
        arm_elapsed_s, arm_clock_reason = _clock_stamp().elapsed_since(request_started)
        if arm_clock_reason is not None or arm_elapsed_s is None or arm_elapsed_s >= 30.0:
            raise OperationError("Hardware preflight expired before permit grant")
        if require_low_battery:
            _require_fresh_auto_dock_fuel(
                status.get("power") if isinstance(status, dict) else None,
                max_soc_centi=robot.battery_low_percent * 100,
                elapsed_ms=arm_elapsed_s * 1000.0,
            )
        if not self.robot(robot_id).motion_enabled:
            raise OperationError("motion_enabled=false; no permit granted")
        if getattr(self.robot(robot_id), "motion_toggle_generation", 0) != toggle_generation:
            raise OperationError("motion_enabled toggled; no permit granted")
        voice_reason = self.voice_blocks_motion()
        if voice_reason is not None:
            raise OperationError(voice_reason)
        if (self.closed or self._permit_epoch[robot_id] != owner_epoch
                or self._robot_busy(robot_id)):
            raise OperationError("Operator arm superseded or robot became busy")
        self.permits[robot_id] = request_started.awake_s + 30
        if hasattr(self, "_permit_motion_generation"):
            self._permit_motion_generation[robot_id] = toggle_generation
        deadlines = getattr(self, "_permit_continuous_deadlines", None)
        if deadlines is not None:
            deadlines[robot_id] = request_started.continuous_s + 30

    async def stop(self, robot_id: str):
        """An explicit requested HALT may recover host motion admission."""
        return await self._tracked_stop(robot_id, explicit_recovery=True)

    async def stop_motion_only(self, robot_id: str):
        """Retire motion permission through the same HALT owner, not the speech turn."""
        return await self._tracked_stop(
            robot_id, explicit_recovery=True, preempt_turn=False,
        )

    async def stop_for_local_fault(self, robot_id: str):
        """Automatic physical fault handling must never grant recovery."""
        return await self._tracked_stop(
            robot_id, explicit_recovery=False, local_fault=True,
        )

    def host_stop_state(self, robot_id: str | None = None) -> HostStopState:
        """Expose the typed, source-labelled host WROOM STOP latch state."""
        if robot_id is not None:
            self.robot(robot_id)
        owner = self.jobs.get(self._fleet_motion_owner)
        terminal = None
        if owner is not None and owner._terminal_stop in ("pending", "unconfirmed"):
            terminal = (owner.robot_id, owner._terminal_stop)
        return self._stop_confirmations.host_stop_state(robot_id, terminal=terminal)

    async def _tracked_stop(
        self, robot_id: str, *, explicit_recovery: bool, local_fault: bool = False,
        preempt_turn: bool = True,
    ):
        self.robot(robot_id)
        if local_fault:
            self._stop_confirmations.latch_fault(robot_id)
        active_map = getattr(self, "_active_stop_by_robot", None)
        owned = getattr(self, "_owned_stop_tasks", None)
        waiters = getattr(self, "_stop_waiters", None)
        if active_map is None:
            active_map = {}
            self._active_stop_by_robot = active_map
        if owned is None:
            owned = set()
            self._owned_stop_tasks = owned
        if waiters is None:
            waiters = {}
            self._stop_waiters = waiters
        key = (robot_id, explicit_recovery, preempt_turn)
        if (
            self._stop_confirmations.pending_limit_reached(robot_id)
            and (active_task := active_map.get(key)) is not None
            and not active_task.done()
        ):
            if waiters.get(robot_id, 0) >= 16:
                raise OperationError("Too many concurrent STOP waiters for robot")
            waiters[robot_id] = waiters.get(robot_id, 0) + 1
            try:
                return await asyncio.shield(active_task)
            finally:
                remaining = waiters.get(robot_id, 1) - 1
                if remaining > 0:
                    waiters[robot_id] = remaining
                else:
                    waiters.pop(robot_id, None)
        # Fence new permits and fleet admission even for an idle body.
        # If pending generation cap is reached on a storm, latch fault and
        # wait on any active stop task for this robot.
        try:
            generation = self._stop_confirmations.begin(
                robot_id, local_fault=local_fault,
            )
        except RuntimeError:
            for recovery, notified_turn in ((False, True), (True, True), (True, False)):
                existing = active_map.get((robot_id, recovery, notified_turn))
                if existing is not None and not existing.done():
                    if preempt_turn and not notified_turn:
                        # A real STOP must retire the current turn even when
                        # its HALT shares an already pending Motion Off.
                        self._notify_robot_stop(robot_id)
                        active_map[key] = existing
                    return await asyncio.shield(existing)
            raise

        async def _run_owned_stop():
            acknowledged = False
            try:
                if preempt_turn:
                    self._notify_robot_stop(robot_id, generation=generation)
                acknowledgement = await self._stop(
                    robot_id, explicit_recovery=explicit_recovery,
                )
                acknowledged = True
                return acknowledgement
            finally:
                self._stop_confirmations.finish(
                    robot_id, generation, acknowledged=acknowledged,
                    explicit_recovery=explicit_recovery,
                )
                # A broad STOP may have joined this physical owner at the
                # cap. Retire its aliases, never a newer stop task.
                for active_key, active_task in tuple(active_map.items()):
                    if active_task is stop_task:
                        active_map.pop(active_key)
                owned.discard(stop_task)

        stop_task = asyncio.create_task(_run_owned_stop())
        active_map[key] = stop_task
        owned.add(stop_task)
        # Keep the coordinator-owned HALT running to bounded completion even if
        # the calling observer task is cancelled mid-await.
        return await asyncio.shield(stop_task)

    async def _stop(self, robot_id: str, *, explicit_recovery: bool = True):
        self.discard_deferred_motion(
            robot_id=robot_id,
            reason="STOP requested; deferred motion discarded",
        )
        self._retire_permit(robot_id)
        # Capture one set of jobs for cancellation and STOP accounting.
        # The UI must not display "running" during an urgent STOP request,
        # even if a cancelled third-party task refuses to finish.
        active_job_ids = [
            jid for jid, task in self.tasks.items()
            if self.jobs[jid].robot_id == robot_id and not task.done()
        ]
        running = [self.tasks[jid] for jid in active_job_ids]
        for jid in active_job_ids:
            if self.jobs[jid].state in {"queued", "running"}:
                self.jobs[jid].state = "cancelled"
                self.jobs[jid].error = _PENDING_STOP_ERROR
                pending_acks = getattr(self, "_pending_stop_acks", None)
                if pending_acks is not None:
                    pending_acks[jid] = pending_acks.get(jid, 0) + 1
        for jid, task in zip(active_job_ids, running, strict=True):
            if not task.cancelling() and not getattr(self.jobs[jid], "_terminal_stop", None):
                task.cancel()
        # Stop physical wheels FIRST. A canceled job can be stuck in camera,
        # network or model cleanup; waiting for it would delay the real WROOM
        # stop command despite an urgent operator or human request.
        stop_acknowledged = False
        unsettled: set[asyncio.Task] = set()
        try:
            acknowledgement = await _bounded_body_stop(self.heads[robot_id], robot_id)
            stop_acknowledged = True
        except BaseException:
            # A transport failure is not physical evidence of stopped wheels,
            # regardless of whether the cancelled job's Python task exited.
            for jid in active_job_ids:
                self.jobs[jid].state = "failed"
                self.jobs[jid].error = (
                    "WROOM physical STOP unconfirmed; rely on local watchdog"
                )
            raise
        finally:
            if running:
                # asyncio.wait_for(gather(...)) is NOT bounded if a task
                # catches cancellation. A wait() set timeout returns even
                # when an uncooperative child refuses to finish.
                done, pending = await asyncio.wait(running, timeout=2.0)
                unsettled = pending
                for task in done:
                    if not task.cancelled():
                        task.exception()  # observe any failure
                if pending:
                    for jid, task in self.tasks.items():
                        if (self.jobs[jid].robot_id == robot_id
                                and task in pending):
                            self.jobs[jid].state = "failed"
                            if stop_acknowledged:
                                self.jobs[jid].error = (
                                    "Cancelled job ignored timeout; WROOM stop dispatched"
                                )
        for jid in active_job_ids:
            task = self.tasks[jid]
            pending_acks = getattr(self, "_pending_stop_acks", None)
            remaining_acks = 0
            if pending_acks is not None and jid in pending_acks:
                remaining_acks = max(0, pending_acks[jid] - 1)
                if remaining_acks:
                    pending_acks[jid] = remaining_acks
                else:
                    pending_acks.pop(jid, None)
            if task.cancelled() and self.jobs[jid].state != "failed":
                # Only this STOP's jobs may change. A task cancelled before
                # its first instruction must not erase a failed STOP receipt.
                self.jobs[jid].state = "cancelled"
                self.jobs[jid].error = "Operator cancelled before job started"
            elif (
                not unsettled
                and remaining_acks == 0
                and self.jobs[jid].state == "cancelled"
                and self.jobs[jid].error == _PENDING_STOP_ERROR
            ):
                self.jobs[jid].error = "Operator cancelled"
        owner_id = getattr(self, "_fleet_motion_owner", None)
        if stop_acknowledged and explicit_recovery and owner_id is not None:
            owner = self.jobs.get(owner_id)
            owner_task = self.tasks.get(owner_id)
            if (owner is not None and owner_task is not None
                    and owner.robot_id == robot_id and owner_task.done()
                    and all(task.done() for task in self._motion_children.get(owner_id, ()))):
                # A completed abandoned job may have failed its final STOP.
                # The operator's *new* acknowledged halt is the only explicit
                # recovery; a STOP for some other pet cannot release it.
                for child in self._motion_children.pop(owner_id, ()):
                    if not child.cancelled():
                        child.exception()
                self._fleet_motion_owner = None
        return acknowledgement

    async def stop_active_exploration(self) -> tuple[str, ...]:
        """A real human voice or lost VAD monitor preempts optional roaming.

        Only autonomously exploring bodies are stopped. Do not cancel a
        manually initiated pickup, dock or other operator-approved job merely
        because another pet heard a voice. Reuse stop(), so outstanding WROOM
        permits are revoked and physical STOP is sent BEFORE job cleanup.
        Never automatically resume after speech_end or transport recovery.
        """
        active_jobs = [
            job for jid, job in self.jobs.items()
            if job.kind == "exploration"
            and job.state in {"queued", "running"}
            and jid in self.tasks
            and not self.tasks[jid].done()
        ]
        active = tuple(sorted({job.robot_id for job in active_jobs}))
        if not active:
            if self._stop_confirmations.blocked():
                raise OperationError("Voice preemption of roaming: WROOM STOP unconfirmed")
            return ()
        for job in active_jobs:
            job.events.append("Autonomous roaming preempted by live human or monitor loss")
        results = await asyncio.gather(
            *(self._tracked_stop(robot_id, explicit_recovery=False) for robot_id in active),
            return_exceptions=True,
        )
        errors = [
            result for result in results if isinstance(result, BaseException)
        ]
        if errors:
            # A failed STOP is NOT proof the motors stopped. The WROOM local
            # watchdog is still required, and the monitoring caller sees the
            # unresolved physical abort rather than a fabricated success.
            raise OperationError(
                "Voice preemption of roaming: WROOM STOP unconfirmed"
            ) from errors[0]
        if self._stop_confirmations.blocked():
            raise OperationError("Voice preemption of roaming: WROOM STOP unconfirmed")
        return active

    async def close(self):
        """Revoke permits and send bounded physical STOP before slow cleanup."""
        self.closed = True
        self.discard_deferred_motion(reason="Coordinator closing")
        self.shutdown_stop_failures.clear()  # Each close attempt owns fresh evidence.
        self.permits.clear()
        if hasattr(self, "_permit_continuous_deadlines"):
            self._permit_continuous_deadlines.clear()
        for robot_id in self._permit_epoch:
            self._permit_epoch[robot_id] += 1
        wait_targets = [task for task in self.tasks.values() if not task.done()]
        wait_targets.extend(
            child for group in self._motion_children.values()
            for child in group if not child.done()
        )
        dispatch_task = self._deferred_dispatch_task
        if dispatch_task is not None and not dispatch_task.done():
            wait_targets.append(dispatch_task)
        for task in wait_targets:
            if not task.cancelling():
                task.cancel()
        # Every configured hardware body needs a STOP on shutdown, not just
        # active jobs: a previously uncertain command can leave motors armed.
        # One disconnected head cannot delay STOP on the other four.
        if self.settings.mode == "hardware":
            ids = sorted(self.heads)
            receipts = await asyncio.gather(
                *(_bounded_body_stop(self.heads[robot_id], robot_id) for robot_id in ids),
                return_exceptions=True,
            )
            for robot_id, result in zip(ids, receipts, strict=True):
                if isinstance(result, BaseException):
                    self.shutdown_stop_failures[robot_id] = type(result).__name__
                    for job in self.jobs.values():
                        if job.robot_id == robot_id and job.state in {"queued", "running"}:
                            job.state = "failed"
                            job.error = "Shutdown STOP unconfirmed; rely on WROOM watchdog"
        if wait_targets:
            done, pending = await asyncio.wait(wait_targets, timeout=2.0)
            for task in done:
                if not task.cancelled():
                    task.exception()
            for jid, task in self.tasks.items():
                if task in pending:
                    self.jobs[jid].state = "failed"
                    self.jobs[jid].error = (
                        "Shutdown task ignored cancellation; WROOM watchdog required"
                    )
            if pending:
                raise TimeoutError("Coordinator shutdown unconfirmed: tasks still retiring")

    def voice_blocks_motion(self) -> str | None:
        if self._voice_stop_unconfirmed:
            return "Voice priority: speaker STOP unconfirmed"
        if self._voice_monitor_enforced and not self._voice_monitor_ready:
            return "Voice priority: voice monitor unavailable"
        if self._voice_active_robots:
            return "Voice priority: human speech active"
        return None

    def set_voice_state(
        self,
        *,
        active_robots: frozenset[str] | set[str] | None = None,
        monitor_enforced: bool | None = None,
        monitor_ready: bool | None = None,
        voice_stop_unconfirmed: bool | None = None,
    ) -> None:
        if active_robots is not None:
            self._voice_active_robots = set(active_robots)
        if monitor_enforced is not None:
            self._voice_monitor_enforced = bool(monitor_enforced)
        if monitor_ready is not None:
            self._voice_monitor_ready = bool(monitor_ready)
        if voice_stop_unconfirmed is not None:
            self._voice_stop_unconfirmed = bool(voice_stop_unconfirmed)
        if self.voice_blocks_motion() is not None:
            self._voice_block_generation += 1
            dispatch_task = self._deferred_dispatch_task
            if dispatch_task is not None and not dispatch_task.done():
                dispatch_task.cancel()
        if self._voice_stop_unconfirmed or (
            self._voice_monitor_enforced and not self._voice_monitor_ready
        ):
            self.discard_deferred_motion(
                reason="Voice monitor outage or unconfirmed STOP discarded deferred motion"
            )

    def discard_deferred_motion(
        self, *, robot_id: str | None = None, reason: str = "Deferred motion discarded",
    ) -> int:
        if robot_id is None:
            self._deferred_voice_generation += 1
        else:
            self._deferred_robot_generation[robot_id] = (
                self._deferred_robot_generation.get(robot_id, 0) + 1
            )
        kept: deque[DeferredMotionRequest] = deque()
        discarded = 0
        while self._deferred_voice_queue:
            req = self._deferred_voice_queue.popleft()
            if robot_id is None or req.robot_id == robot_id:
                req.state = "discarded"
                req.error = reason
                self.permits.pop(req.robot_id, None)
                if req.robot_id in self._permit_epoch:
                    self._permit_epoch[req.robot_id] += 1
                discarded += 1
            else:
                kept.append(req)
        self._deferred_voice_queue = kept
        if robot_id is None:
            discarded += len(self._deferred_autonomous_dock)
            self._deferred_autonomous_dock.clear()
        elif self._deferred_autonomous_dock.pop(robot_id, None) is not None:
            discarded += 1
        return discarded

    def defer_motion(
        self,
        robot_id: str,
        kind: str,
        *,
        submit_fn: Callable[[], Job],
        consent_check: Callable[[], bool] | None = None,
        max_wait_seconds: float = 30.0,
    ) -> DeferredMotionRequest:
        """Queue a voice-deferred request FIFO while expiring its old permit.

        Original permits NEVER survive across speech_end or resume canceled
        pre-speech exploration; dispatch requires fresh hardware preflight.
        """
        robot = self.robot(robot_id)
        if self.closed or self._stop_confirmations.blocked(robot_id):
            raise OperationError("Robot unavailable or STOP unconfirmed; cannot defer motion")
        if not robot.motion_enabled:
            raise OperationError("Deferred motion requires motion_enabled=true")
        if self._voice_stop_unconfirmed or (
            self._voice_monitor_enforced and not self._voice_monitor_ready
        ):
            raise OperationError("Voice monitor unavailable; cannot defer motion")
        try:
            self._require_live_permit(robot_id)
        except OSError as exc:
            self._retire_permit(robot_id)
            raise OperationError("Deferred motion clock unavailable") from exc
        # Consume and retire the pre-speech permit immediately so it cannot
        # outlive the turn or bypass fresh preflight at speech_end dispatch.
        self._retire_permit(robot_id)
        requested_at = _deferred_clocks()
        if requested_at is None:
            raise OperationError("Deferred motion clock unavailable")
        if not is_finite_number(max_wait_seconds) or max_wait_seconds <= 0:
            raise OperationError("Deferred motion wait must be finite and positive")
        if len(self._deferred_voice_queue) >= 16:
            raise OperationError("Deferred voice motion queue is full")
        if len(self._deferred_requests) >= 128:
            for oldest_id in list(self._deferred_requests):
                if self._deferred_requests[oldest_id].state != "queued":
                    del self._deferred_requests[oldest_id]
                    break
        request = DeferredMotionRequest(
            id=uuid.uuid4().hex,
            robot_id=robot_id,
            kind=kind,
            requested_at=requested_at,
            max_wait_seconds=max_wait_seconds,
            queue_generation=self._deferred_voice_generation,
            robot_generation=self._deferred_robot_generation.get(robot_id, 0),
            motion_toggle_generation=getattr(robot, "motion_toggle_generation", 0),
            submit_fn=submit_fn,
            consent_check=consent_check,
        )
        self._deferred_voice_queue.append(request)
        self._deferred_requests[request.id] = request
        return request

    def deferred_request(self, robot_id: str, request_id: str) -> DeferredMotionRequest:
        """Look up one retained deferred request without mutating queue state."""
        self.robot(robot_id)
        request = self._deferred_requests.get(request_id)
        if request is None or request.robot_id != robot_id:
            raise KeyError("Deferred motion request not found")
        return request

    def schedule_deferred_dispatch(self) -> asyncio.Task | None:
        """Schedule deferred-motion preflight off synchronous/voice listener callbacks."""
        if (
            self.closed
            or (
                not self._deferred_voice_queue
                and not self._deferred_autonomous_dock
            )
            or self._fleet_motion_owner is not None
            or self.voice_blocks_motion() is not None
        ):
            return None
        existing = self._deferred_dispatch_task
        if existing is not None and not existing.done():
            return existing
        voice_gen = self._voice_block_generation
        task = asyncio.create_task(
            self.dispatch_next_deferred(expected_voice_generation=voice_gen)
        )
        self._deferred_dispatch_task = task
        task.add_done_callback(
            lambda done: None if done.cancelled() else done.exception()
        )
        return task

    async def dispatch_next_deferred(
        self, *, expected_voice_generation: int | None = None,
    ) -> Job | None:
        async with self._deferred_dispatch_lock:
            while self._deferred_voice_queue:
                if (
                    self.closed
                    or self._fleet_motion_owner is not None
                    or self.voice_blocks_motion() is not None
                ):
                    return None
                voice_gen = (
                    self._voice_block_generation
                    if expected_voice_generation is None
                    else expected_voice_generation
                )
                if self._voice_block_generation != voice_gen:
                    return None
                req = self._deferred_voice_queue[0]
                if (
                    self._stop_confirmations.blocked(req.robot_id)
                ):
                    return None
                if req.dispatch_sample() is None:
                    self._deferred_voice_queue.popleft()
                    continue
                if (
                    not self.robot(req.robot_id).motion_enabled
                    or getattr(self.robot(req.robot_id), "motion_toggle_generation", 0)
                    != req.motion_toggle_generation
                    or (
                        self.dock_inhibited(req.robot_id)
                        and req.kind in {"manual", "exploration", "pickup", "navigate"}
                    )
                ):
                    self._deferred_voice_queue.popleft()
                    req.state = "discarded"
                    req.error = "Motion permission or dock state revoked before dispatch"
                    continue
                self._deferred_voice_queue.popleft()
                if not _check_deferred_consent(req):
                    continue
                dispatch_epoch = self._permit_epoch[req.robot_id]
                try:
                    await self._hardware_preflight(req.robot_id)
                    task = asyncio.current_task()
                    if task is not None and task.cancelling():
                        raise asyncio.CancelledError
                except asyncio.CancelledError:
                    req.state = "discarded"
                    req.error = "Deferred motion preflight cancelled; fresh consent required"
                    raise
                except Exception as exc:
                    req.state = "failed"
                    req.error = str(exc) or type(exc).__name__
                    return None
                if (
                    self.closed
                    or req.queue_generation != self._deferred_voice_generation
                    or req.robot_generation != self._deferred_robot_generation.get(req.robot_id, 0)
                    or self._permit_epoch[req.robot_id] != dispatch_epoch
                    or self._stop_confirmations.blocked(req.robot_id)
                    or not self.robot(req.robot_id).motion_enabled
                    or getattr(self.robot(req.robot_id), "motion_toggle_generation", 0)
                    != req.motion_toggle_generation
                    or (
                        self.dock_inhibited(req.robot_id)
                        and req.kind in {"manual", "exploration", "pickup", "navigate"}
                    )
                    or self._fleet_motion_owner is not None
                ):
                    req.state = "discarded"
                    req.error = "STOP, fault, or permission change superseded deferred dispatch"
                    return None
                if not _check_deferred_consent(req):
                    return None
                if (
                    self.voice_blocks_motion() is not None
                    or self._voice_block_generation != voice_gen
                ):
                    # Human spoke again during preflight: discard instead of replaying.
                    req.state = "discarded"
                    req.error = "New human voice or monitor loss interrupted deferred dispatch"
                    return None
                now = req.dispatch_sample()
                if now is None:
                    continue
                self.permits[req.robot_id] = now[0] + 5.0
                if hasattr(self, "_permit_motion_generation"):
                    self._permit_motion_generation[req.robot_id] = (
                        req.motion_toggle_generation
                    )
                if hasattr(self, "_permit_continuous_deadlines"):
                    self._permit_continuous_deadlines[req.robot_id] = now[1] + 5.0
                try:
                    job = req.submit_fn()
                except asyncio.CancelledError:
                    self.permits.pop(req.robot_id, None)
                    if hasattr(self, "_permit_continuous_deadlines"):
                        self._permit_continuous_deadlines.pop(req.robot_id, None)
                    req.state = "discarded"
                    req.error = "Deferred motion submission cancelled; fresh consent required"
                    raise
                except Exception as exc:
                    self.permits.pop(req.robot_id, None)
                    if hasattr(self, "_permit_continuous_deadlines"):
                        self._permit_continuous_deadlines.pop(req.robot_id, None)
                    req.state = "failed"
                    req.error = (
                        str(exc)
                        if isinstance(exc, OperationError) and str(exc)
                        else f"Deferred {req.kind} submission failed ({type(exc).__name__})"
                    )
                    return None
                req.state = "dispatched"
                req.job_id = job.id
                return job
            while self._deferred_autonomous_dock:
                if (
                    self.closed
                    or self._fleet_motion_owner is not None
                    or self.voice_blocks_motion() is not None
                ):
                    return None
                robot_id = next(iter(self._deferred_autonomous_dock))
                initial_low, expires_at, camera_grant = self._deferred_autonomous_dock.pop(robot_id)
                if (
                    time.monotonic() >= expires_at
                    or self._stop_confirmations.blocked(robot_id)
                    or self.dock_inhibited(robot_id)
                ):
                    continue
                job = await self.request_autonomous_low_battery_dock(
                    robot_id, initial_low=initial_low,
                    _expires_at=expires_at, _camera_grant=camera_grant,
                )
                if job is not None:
                    return job
            return None

    def _submit(
        self, robot_id: str, kind: str, work: Callable[[Job], Awaitable[dict]],
        *, requires_servos: bool = False, origin: str | None = None,
        turn_current: Callable[[], bool] | None = None,
    ) -> Job:
        self.robot(robot_id)
        self._require_live_permit(robot_id)
        if (
            self.closed
            or self._robot_busy(robot_id)
        ):
            raise OperationError("Robot busy or coordinator closing")
        fleet_reason = self._stop_confirmations.fleet_block_reason(self._fleet_motion_owner)
        if fleet_reason is not None:
            raise OperationError(fleet_reason)
        if self._stop_confirmations.blocked(robot_id):
            raise OperationError("WROOM local fault latched; require explicit acknowledged halt")
        voice_reason = self.voice_blocks_motion()
        if voice_reason is not None:
            raise OperationError(voice_reason)
        # Retain only bounded history; never accumulate infinite tasks/results
        # in a long-running server.
        if len(self.jobs) >= 100:
            for jid in list(self.jobs):
                if self.tasks[jid].done():
                    del self.jobs[jid]
                    del self.tasks[jid]
                    break
        robot = self.robot(robot_id)
        toggle_generation = getattr(robot, "motion_toggle_generation", 0)
        epoch = self._retire_permit(robot_id)  # consume once, even if ACK/job later fails
        job = Job(
            uuid.uuid4().hex,
            robot_id,
            kind,
            _motion_epoch=epoch,
            _motion_toggle_generation=toggle_generation,
            _origin=origin,
            _turn_current=turn_current,
        )
        if self.settings.mode == "hardware" and kind == "navigate":
            job._body_boot = self.spatial.state(robot_id).body_boot
        # Claim synchronously, before the task is even scheduled. No queued
        # second body can slip in between per-robot task starts.
        self._fleet_motion_owner = job.id
        self.jobs[job.id] = job
        self.tasks[job.id] = asyncio.create_task(
            self._run(job, work, requires_servos=requires_servos),
        )
        return job

    def _require_navigation_body_boot(self, job: Job, status: object) -> None:
        """A reboot retires the route's original WROOM motion authority."""
        if self.settings.mode != "hardware" or job.kind != "navigate":
            return
        imu = status.get("imu") if isinstance(status, dict) else None
        boot = imu.get("boot_id") if isinstance(imu, dict) else None
        if (
            not isinstance(status, dict)
            or status.get("robot_id") != job.robot_id
            or type(boot) is not int
            or not 1 <= boot <= 0xffffffff
            or boot != job._body_boot
        ):
            self.spatial.invalidate_robot(job.robot_id, reason="body_boot_changed")
            raise OperationError("Navigation halted: WROOM boot changed or unavailable")

    def _require_job_motion(self, job: Job) -> None:
        parent = self.tasks.get(job.id)
        if self.closed or (parent is not None and parent.cancelling()):
            raise asyncio.CancelledError
        if job._motion_epoch is not None and (
            self._permit_epoch[job.robot_id] != job._motion_epoch
            or self._fleet_motion_owner != job.id
        ):
            raise asyncio.CancelledError
        if job._turn_current is not None and not job._turn_current():
            job.error = "Navigation cancelled by a superseding turn"
            raise asyncio.CancelledError
        # An admitted job must recheck the operator toggle at the actual
        # transport boundary, including ARM and KEEPALIVE queued behind I/O.
        robot = self.robot(job.robot_id)
        if job._motion_epoch is not None and not robot.motion_enabled:
            raise OperationError("motion_enabled=false; no movement sent")
        if (
            job._motion_toggle_generation is not None
            and getattr(robot, "motion_toggle_generation", 0) != job._motion_toggle_generation
        ):
            raise OperationError("motion_enabled toggled; fresh authorization required")
        # Private phase helpers are also exercised directly in host tests.
        require_active_operation(job.state if job.id in self.jobs else "running")

    async def _motion_command(
        self, job: Job, command: str, *, dispatch_check: Callable[[], None] | None = None,
    ) -> dict:
        return await dispatch_job_command(
            self.heads[job.robot_id], command, lambda: self._require_job_motion(job),
            robot_id=job.robot_id, dispatch_check=dispatch_check,
        )

    async def _keepalive(self, job: Job, acknowledged: asyncio.Event):
        while True:
            await self._motion_command(job, "keepalive")
            acknowledged.set()
            await asyncio.sleep(0.1)

    async def _watch_keepalive(self, acknowledged: asyncio.Event):
        # This separate task remains responsive even if the command adapter
        # stalls or ignores cancellation. Allow less than the local 500 ms
        # watchdog window between host receipts; this is not device timing.
        while True:
            try:
                async with asyncio.timeout(0.4):
                    await acknowledged.wait()
            except TimeoutError as exc:
                raise OperationError("WROOM keepalive acknowledgement timeout") from exc
            acknowledged.clear()

    async def _run(self, job: Job, work, *, requires_servos: bool = False):
        async with self.locks[job.robot_id]:
            job.state = "running"
            keeper = None
            watchdog = None
            operation = None
            operation_result = None
            operation_finished = False
            job_deadline: asyncio.Timeout | None = None
            try:
                # A head can disconnect, touch can be pressed and a floor
                # sample can expire after the operator granted the permit.
                # Recheck the real body immediately before requesting arm.
                status = await self._hardware_preflight(job.robot_id)
                self._require_navigation_body_boot(job, status)
                self._require_job_motion(job)
                if not self.robot(job.robot_id).motion_enabled:
                    raise OperationError("motion_enabled=false; no arm sent")
                voice_reason = self.voice_blocks_motion()
                if voice_reason is not None:
                    raise OperationError(voice_reason)
                if self.settings.mode == "hardware":
                    servo = status.get("servo") if isinstance(status, dict) else None
                    detached = isinstance(servo, dict) and servo.get("attached") is False
                else:
                    detached = getattr(self.heads[job.robot_id], "servos_attached", None) is False
                # Retained PWM stays attached: preserve a held object using the
                # existing fully guarded arm. Never disarm it for convenience.
                arm_command = "armdrive" if detached and not requires_servos else "arm"
                await self._motion_command(job, arm_command)
                self._require_job_motion(job)
                # A changed configuration while ARM is in flight cannot
                # authorize subsequent actuator commands. HALT in finally.
                if not self.robot(job.robot_id).motion_enabled:
                    raise OperationError("motion_enabled=false; no movement sent")
                voice_reason = self.voice_blocks_motion()
                if voice_reason is not None:
                    raise OperationError(voice_reason)
                acknowledged = asyncio.Event()
                keeper = asyncio.create_task(self._keepalive(job, acknowledged))
                watchdog = asyncio.create_task(self._watch_keepalive(acknowledged))
                operation = asyncio.create_task(work(job))
                # A parent task can finish or be cancelled again while one
                # of these children is still unwinding. Keep the true owners.
                self._motion_children[job.id] = (keeper, watchdog, operation)
                # A failed keepalive cancels the operation immediately; do not continue blindly.
                # Exploration is a single persistent operator-approved job;
                # never require another two-minute token while it is safely
                # running. Body pulses still expire in <=250ms and the local
                # 500ms watchdog remains independent of the Mac.
                timeout = None if job.kind == "exploration" else self.settings.max_job_seconds
                async with asyncio.timeout(timeout) as job_deadline:
                    done, _ = await asyncio.wait(
                        {keeper, watchdog, operation}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if (
                        operation in done
                        and not operation.cancelled()
                        and operation.exception() is not None
                    ):
                        await operation
                    if watchdog in done:
                        await watchdog
                        raise OperationError("Keepalive watchdog ended unexpectedly")
                    if keeper in done:
                        await keeper
                        raise OperationError("Keepalive ended unexpectedly")
                    operation_result = await operation
                    self._require_job_motion(job)
                    operation_finished = True
            except asyncio.CancelledError:
                # An operator STOP can already have failed at the transport.
                # Cancellation of this Python task must never erase that
                # stronger physical failure or claim the WROOM stopped.
                if job.state != "failed":
                    job.state = "cancelled"
                    job.error = job.error or "Operator cancelled"
            except Exception as exc:
                job.state = "failed"
                job.error = str(exc) or (
                    "Motion job exceeded the configured time limit"
                    if (isinstance(exc, TimeoutError)
                        and job_deadline is not None and job_deadline.expired())
                    else type(exc).__name__
                )
            finally:
                job._terminal_stop = "pending"
                job._turn_current = None
                # Fence children before cancellation or any awaited terminal HALT.
                if (job._motion_epoch is not None
                        and self._permit_epoch[job.robot_id] == job._motion_epoch):
                    self._retire_permit(job.robot_id)
                for task in (operation, keeper, watchdog):
                    if task is not None and not task.done():
                        task.cancel()
                # Dispatch WROOM stop before potentially slow canceled camera
                # or model cleanup. No second actor may treat this as charging.
                stop_acknowledged = False
                repeated_cancel = False
                try:
                    await _bounded_body_stop(self.heads[job.robot_id], job.robot_id)
                    stop_acknowledged = True
                    job.events.append(
                        "stop acknowledged; servo positions are commanded, not measured"
                    )
                except asyncio.CancelledError:
                    repeated_cancel = True
                    job.error = (
                        f"{job.error or ''}; "
                        "STOP interrupted by repeated cancellation; rely on body watchdog"
                    )
                    job.state = "failed"
                except Exception as exc:
                    job.error = f"{job.error or ''}; STOP failed: {exc}; rely on body watchdog"
                    job.state = "failed"
                finally:
                    job._terminal_stop = "acknowledged" if stop_acknowledged else "unconfirmed"
                pending = [t for t in (operation, keeper, watchdog) if t is not None]
                unresponsive: set[asyncio.Task] = set()
                if pending:
                    deadline = time.monotonic() + 2.0
                    done: set[asyncio.Task] = set()
                    while True:
                        remaining = max(0.0, deadline - time.monotonic())
                        try:
                            finished, _ = await asyncio.wait(
                                pending, timeout=remaining,
                            )
                            done.update(finished)
                            break
                        except asyncio.CancelledError:
                            repeated_cancel = True
                            # Continue settling within budget so cleanup and
                            # ownership bookkeeping cannot be skipped.
                    for task in done:
                        if not task.cancelled():
                            task.exception()
                    unresponsive = {t for t in pending if not t.done()}
                    if unresponsive:
                        job.error = (
                            f"{job.error or ''}; cancellation cleanup timed out"
                        )
                        job.state = "failed"
                if repeated_cancel and job.state != "failed":
                    job.state = "failed"
                    job.error = (
                        f"{job.error or ''}; "
                        "repeated cancellation interrupted terminal cleanup"
                    )
                if job.state == "failed":
                    # A recovered HALT confirms stopping, not renewed intent.
                    # Retire deferred requests for this failed body before
                    # releasing the fleet owner or scheduling another dispatch.
                    self.discard_deferred_motion(
                        robot_id=job.robot_id,
                        reason="Motion failure discarded deferred requests; fresh consent required",
                    )
                if stop_acknowledged and not unresponsive:
                    # An operation result is not a completed job until the
                    # terminal HALT receipt and cancelled children settle.
                    if operation_finished and job.state == "running":
                        job.result = operation_result
                        job.state = "succeeded"
                    pending_acks = getattr(self, "_pending_stop_acks", None)
                    if (
                        not repeated_cancel
                        and job.state == "cancelled"
                        and job.error == _PENDING_STOP_ERROR
                        and (pending_acks is None or pending_acks.get(job.id, 0) == 0)
                    ):
                        job.error = "Operator cancelled"
                    if getattr(self, "_fleet_motion_owner", None) == job.id:
                        self._motion_children.pop(job.id, None)
                        self._fleet_motion_owner = None
                        if (
                            not self.closed
                            and (
                                self._deferred_voice_queue
                                or self._deferred_autonomous_dock
                            )
                            and self.voice_blocks_motion() is None
                        ):
                            self.schedule_deferred_dispatch()

    def manual(self, robot_id: str, command: str) -> Job:
        """Start an operator-permitted manual drive, lift, or grip command.

        Dock contact/charge inhibition refuses all manual drive, lift, and grip
        commands at admission, dispatch, and active-task cancellation.
        """
        robot = self.robot(robot_id)
        if self.dock_inhibited(robot_id):
            raise OperationError("Manual movement refused: robot is seated or powered on dock")
        op = validate_command(command)
        if not robot.motion_enabled or op not in {"drive", "lift", "grip"}:
            raise OperationError(
                "Manual movement requires motion_enabled and drive/lift/grip command"
            )

        async def work(job):
            result = await self._motion_command(job, command)
            if op == "drive":
                duration_ms = drive_duration_ms(command)
                await asyncio.sleep(duration_ms / 1000)
            else:
                await asyncio.sleep(2)  # bounded ramp/settling; does not claim measured position
            return result

        return self._submit(robot_id, "manual", work, requires_servos=op != "drive")

    async def _health_for_job(
        self, job: Job, *, require_front_clearance: bool = False,
    ) -> dict:
        """Bind _assert_armed_health to caller job before awaiting hardware status."""
        self._require_job_motion(job)
        token = _CURRENT_HEALTH_JOB.set(job)
        try:
            return await self._assert_armed_health(
                job.robot_id, require_front_clearance=require_front_clearance,
            )
        finally:
            _CURRENT_HEALTH_JOB.reset(token)

    async def _assert_armed_health(
        self,
        robot_id: str,
        *,
        require_front_clearance: bool = False,
        job: Job | None = None,
    ) -> dict:
        """Recheck WROOM local sensor verdict before every physical movement.

        This is shared by sustained exploration and each pickup phase.
        A remote status never clears a local fault or creates a new permit.
        """
        caller_job = job if job is not None else _CURRENT_HEALTH_JOB.get()
        owner_job = caller_job
        if owner_job is None and self._fleet_motion_owner is not None:
            candidate = self.jobs.get(self._fleet_motion_owner)
            if candidate is not None and candidate.robot_id == robot_id:
                owner_job = candidate
        expected_owner = owner_job.id if owner_job is not None else None
        expected_epoch = (
            owner_job._motion_epoch
            if owner_job is not None and owner_job._motion_epoch is not None
            else self._permit_epoch[robot_id]
        )
        # Exploration has no overall job deadline. An alternate head adapter
        # holding this status request must not keep the WROOM armed forever.
        body_started = _clock_stamp()
        body = await _bounded_head_reply(
            self.heads[robot_id].status(), seconds=2.5,
            timeout_message="WROOM active health status timeout",
        )
        body_elapsed_s, body_clock_reason = _clock_stamp().elapsed_since(body_started)
        body_elapsed_ms = (
            max(0, int(body_elapsed_s * 1000.0))
            if body_clock_reason is None and body_elapsed_s is not None
            else 999_999
        )
        # Fence retired/cancelled callers before mutating fault or navigation state.
        if caller_job is not None:
            self._require_job_motion(caller_job)
        elif (
            self.closed
            or self._permit_epoch[robot_id] != expected_epoch
            or self._fleet_motion_owner != expected_owner
            or (owner_job is not None and owner_job.state != "running")
        ):
            raise asyncio.CancelledError
        if self.settings.mode == "hardware":
            self._record_local_fault(robot_id, body)
        if owner_job is not None and owner_job.robot_id == robot_id:
            self._require_navigation_body_boot(owner_job, body)
        fault_suffix = (
            _body_fault_suffix(body, robot_id) if self.settings.mode == "hardware" else ""
        )
        if not isinstance(body, dict) or body.get("armed") is not True:
            raise OperationError("Operation stopped: body disarmed or unavailable" + fault_suffix)
        if self.settings.mode != "hardware":
            return body
        # Preflight identity alone is insufficient. Every subsequent motion
        # health read must still belong to this WROOM, including after a
        # head reconnect or reassignment of an alternate transport adapter.
        if body.get("robot_id") != robot_id:
            raise OperationError("Operation blocked: body identity mismatch")
        safety = body.get("safety")
        ranges = body.get("ranges")
        imu = body.get("imu")
        touch = body.get("touch")
        if (
            not isinstance(safety, dict)
            or safety.get("required") is not True
            or safety.get("ready") is not True
            or safety.get("fault") != "none"
            or not isinstance(ranges, dict)
            or type(ranges.get("present_mask")) is not int
            or ranges["present_mask"] != 31
            or type(ranges.get("valid_mask")) is not int
            or ranges["valid_mask"] != 31
            or not isinstance(ranges.get("mm"), list)
            or len(ranges["mm"]) != 5
            or not isinstance(ranges.get("age_ms"), list)
            or len(ranges["age_ms"]) != 5
            or not _valid_ranging_samples(
                ranges["mm"], ranges["age_ms"], max_age_inclusive=150,
                request_elapsed_ms=body_elapsed_ms,
            )
            or (require_front_clearance and ranges["mm"][4] <= 250)
            or not isinstance(imu, dict)
            or imu.get("valid") is not True
            or type(imu.get("age_ms")) is not int
            or not 0 <= imu["age_ms"] + body_elapsed_ms <= 200.0
            or not isinstance(touch, dict)
            or touch.get("active") is not False
        ):
            raise OperationError("Operation blocked by local sensor or corridor" + fault_suffix)
        _require_safe_fuel_sample(
            body.get("power"), min_cell_mv=3300, min_soc_centi=300,
            context="Operation blocked",
            depleted_message=(
                "Operation blocked: battery depleted below motor operating limit"
            ),
        )
        return body

    def dock_inhibited(self, robot_id: str) -> bool:
        """True while dock seat/power/CHG telemetry inhibits away-from-dock motion."""
        return bool(getattr(self, "_dock_charging_inhibited", {}).get(robot_id, False))

    def has_motion_authority(self, robot_id: str) -> bool:
        """True if host holds an active permit, queued/running job, or fleet owner."""
        if robot_id in self.permits:
            return True
        if any(
            job.robot_id == robot_id and job.state in {"queued", "running"}
            for job in self.jobs.values()
        ):
            return True
        owner = self.jobs.get(self._fleet_motion_owner) if self._fleet_motion_owner else None
        return owner is not None and owner.robot_id == robot_id

    def set_dock_charge_inhibition(self, robot_id: str, inhibited: bool) -> None:
        """Sync read-only dock seat/charge-pin status into motion admission.

        Dock inhibition refuses and cancels all away-from-dock motion, including
        active manual drive, lift, and grip jobs so WROOM is immediately halted.
        """
        table = getattr(self, "_dock_charging_inhibited", None)
        if table is None:
            table = {}
            self._dock_charging_inhibited = table
        flag = bool(inhibited)
        table[robot_id] = flag
        if not flag:
            return
        # Clearing dock telemetry must never revive an earlier operator grant.
        self._retire_permit(robot_id)
        discard = getattr(self, "discard_deferred_motion", None)
        if callable(discard):
            discard(robot_id=robot_id, reason="Robot seated or powered on dock")
        active = self.jobs.get(self._fleet_motion_owner) if self._fleet_motion_owner else None
        task = self.tasks.get(active.id) if active is not None else None
        if (
            active is not None
            and active.robot_id == robot_id
            and active.kind in {"manual", "exploration", "pickup", "navigate", "dock_approach"}
            and task is not None
            and not task.done()
            and not task.cancelling()
        ):
            active.error = "Stopped: robot seated or powered on dock"
            task.cancel()

    def explore(self, robot_id: str) -> Job:
        """Start operator enabled, persistent but locally guarded exploration.

        Movement always uses the same Coordinator._run session and WROOM local
        cliff/watchdog authority as pickup. No model free-text can choose speed
        or send bypass commands. Firmware and physical swept-space qualification
        are necessary before enabling this on an assembled desk.
        """
        robot = self.robot(robot_id)
        if callable(getattr(self, "is_quiet", None)) and self.is_quiet(robot_id):
            raise OperationError("Exploration refused: quiet mode active")
        if not robot.motion_enabled:
            raise OperationError("Exploration requires motion_enabled=true")
        if self.dock_inhibited(robot_id):
            raise OperationError("Exploration refused: robot is seated or powered on dock")
        return self._submit(robot_id, "exploration", self._explore)

    async def request_autonomous_low_battery_dock(
        self, robot_id: str, *, initial_low: bool = False,
        _expires_at: float | None = None, _camera_grant: int | None = None,
    ) -> Job | None:
        """Queue or start bounded dock approach on sustained low battery.

        Fail-closed: requires autonomous_low_battery_dock_enabled, motion_enabled,
        measured calibration, assigned beacon, valid
        steering signs, active camera consent in hardware mode, no dock/charger
        inhibition, no active fleet motion job, and fresh _hardware_preflight +
        operator_arm + dock() checks. Never authorizes terminal charging.
        """
        robot = self.robot(robot_id)
        expires_at = time.monotonic() + 30 if _expires_at is None else _expires_at
        expires_cont = (
            continuous_monotonic() + max(0.0, expires_at - time.monotonic())
        )
        camera_grant = (
            self.settings.camera_consent_generation if _camera_grant is None else _camera_grant
        )
        if (time.monotonic() >= expires_at
                or continuous_monotonic() >= expires_cont
                or self.settings.camera_consent_generation != camera_grant):
            return None
        if not robot.autonomous_low_battery_dock_enabled:
            return None
        if not robot.motion_enabled:
            return None
        if (
            robot.dock_turn_sign not in (-1, 1)
            or robot.dock_forward_sign != 1
            or robot.dock_beacon_id is None
            or robot.dock_calibration is None
        ):
            return None
        if self.settings.mode == "hardware" and not self.settings.voice_vision_tools_enabled:
            return None
        if self.dock_inhibited(robot_id):
            return None
        try:
            expected_marker = getattr(robot, "dock_marker_id", None)
            cal_kwargs: dict[str, object] = {"robot_id": robot_id}
            if expected_marker is not None:
                cal_kwargs["expected_marker_id"] = expected_marker
            load_real_dock_calibration(robot.dock_calibration, **cal_kwargs)
        except (OSError, ValueError) as exc:
            # Calibration paths and parser messages may contain private data.
            logging.getLogger(__name__).warning(
                "Autonomous dock calibration rejected for %s: %s",
                robot_id, type(exc).__name__,
            )
            return None
        if any(not task.done() for task in self.tasks.values()):
            return None

        if self.voice_blocks_motion() is not None:
            self._deferred_autonomous_dock[robot_id] = (initial_low, expires_at, camera_grant)
            return None
        try:
            await self.operator_arm(robot_id, require_low_battery=True)
            if (
                time.monotonic() >= expires_at
                or self.settings.camera_consent_generation != camera_grant
                or not robot.autonomous_low_battery_dock_enabled
                or not robot.motion_enabled
                or self.dock_inhibited(robot_id)
            ):
                self.permits.pop(robot_id, None)
                return None
            if self.settings.mode == "hardware" and not self.settings.voice_vision_tools_enabled:
                self.permits.pop(robot_id, None)
                return None
            job = self.dock(robot_id)
            if isinstance(job, Job):
                job._origin = "autonomous_low_battery"
            return job
        except OperationError:
            self.permits.pop(robot_id, None)
            return None

    def _motion_camera_guard(
        self, robot_id: str, grant: int | None, *, operation: Literal["pickup", "exploration"],
    ) -> Callable[[], None]:
        """A replacement camera cannot validate the previous owner's observations."""
        if self.settings.mode != "hardware":
            return lambda: None
        media = self.multimodal
        unavailable = f"Hardware {operation} requires connected live XIAO camera stream"
        if media is None:
            raise OperationError(unavailable)
        current = media.motion_camera_scope(robot_id)

        def require_current() -> None:
            if operation == "exploration" and (
                not self.settings.voice_vision_tools_enabled
                or self.settings.camera_consent_generation != grant
            ):
                raise OperationError("Hardware exploration camera consent revoked")
            self._require_camera_motion_grant(grant)
            if (not self.settings.voice_vision_tools_enabled
                    or not media.stream_owns_camera(robot_id)
                    or not media.status(robot_id)["camera_stream_connected"]):
                raise OperationError(unavailable)
            if self.multimodal is not media or not current():
                raise OperationError(f"Live {operation} camera stalled (source changed)")

        require_current()
        return require_current

    async def _explore(self, job: Job) -> dict:
        head = self.heads[job.robot_id]
        last_live_frame_at = float("-inf")
        camera_grant = (
            self.settings.camera_consent_generation
            if self.settings.mode == "hardware" else None
        )

        require_camera = self._motion_camera_guard(
            job.robot_id, camera_grant, operation="exploration",
        )

        def require_motion_authority() -> None:
            if job.id in self.jobs and job.state != "running":
                raise OperationError("Exploration halted: job no longer owns motion")
            if callable(getattr(self, "is_quiet", None)) and self.is_quiet(job.robot_id):
                raise OperationError("Exploration halted: quiet mode active")
            voice_reason = self.voice_blocks_motion()
            if voice_reason is not None:
                raise OperationError(voice_reason)
            if not self.robot(job.robot_id).motion_enabled:
                raise OperationError("Exploration halted: motion_enabled=false")
            if self.dock_inhibited(job.robot_id):
                raise OperationError("Exploration halted: robot seated or powered on dock")

        async def observe_camera() -> Callable[[], None]:
            nonlocal last_live_frame_at
            require_camera()
            if self.settings.mode == "hardware":
                # Hardware exploration MUST consume a genuinely NEW
                # authenticated XIAO frame from the one Mac MJPEG owner.
                # A successful but stale snapshot is not motion evidence.
                frame = await _motion_frame(
                    self.multimodal, job.robot_id, last_live_frame_at, operation="exploration",
                )
                require_camera()
                if frame is None:
                    raise OperationError("Live exploration camera stalled")
                last_live_frame_at = frame.received_at
                last_live_frame_cont = getattr(frame, "received_continuous_at", None)
                jpeg = frame.jpeg
            else:
                # Simulation retains its historical synthetic snapshot.
                last_live_frame_cont = None
                jpeg = await _bounded_head_reply(
                    head.snapshot(), seconds=2.0,
                    timeout_message="Camera snapshot timeout",
                )
            # An HTTP success with an empty, partial or non-JPEG response
            # is not evidence of a functioning XIAO camera stream.
            if (not isinstance(jpeg, bytes) or not 4 <= len(jpeg) <= 512000
                    or not jpeg.startswith(b"\xff\xd8")
                    or not jpeg.endswith(b"\xff\xd9")):
                raise OperationError("Exploration camera returned invalid JPEG")
            try:
                width, height = await _motion_image_size(jpeg, max_bytes=512000)
            except (OSError, ValueError, SyntaxError) as exc:
                raise OperationError("Exploration camera returned invalid JPEG") from exc
            if not 80 <= width <= 2048 or not 80 <= height <= 1536:
                raise OperationError("Exploration camera returned invalid JPEG dimensions")
            stamp = ClockStamp(last_live_frame_at, last_live_frame_cont)

            def require_fresh() -> None:
                require_camera()
                if camera_grant is not None and _stamp_age_s(stamp) > 1.0:
                    raise OperationError("Exploration camera observation expired")

            require_fresh()
            return require_fresh

        steps = 0
        # This loop persists until a stop, quiet mode, failure, or disconnect.
        # There is no unbounded drive: every track movement expires after 100ms.
        while True:
            require_motion_authority()
            require_camera()
            await self._health_for_job(job, require_front_clearance=True)
            # The reused Sense camera source must be alive before and after
            # each short pulse; an image does not by itself prove a clear path.
            require_fresh = await observe_camera()
            # A camera request can hang while a local cliff, touch or IMU
            # fault disarms WROOM. Never drive from a pre-camera verdict.
            await self._health_for_job(job, require_front_clearance=True)
            # A voice edge or operator revocation may arrive while health IO
            # is suspended, before the separate asynchronous STOP task runs.
            require_motion_authority()
            require_fresh()
            await self._motion_command(job, "drive 20 20 100", dispatch_check=require_fresh)
            await asyncio.sleep(0.12)
            await _bounded_pulse_stop(head, job.robot_id)
            if camera_grant is not None:
                # A receipt buffered during the pulse cannot describe its result.
                last_live_frame_at = max(last_live_frame_at, time.monotonic())
            steps += 1
            if len(job.events) >= 96:
                job.events.pop(0)
            job.events.append(
                f"bounded exploration pulse {steps}, "
                "STOP acknowledged before reobservation; physical standstill unverified"
            )
            await observe_camera()
            # No blind reverse/turn when only one forward beam exists. Swept
            # turns need real footprint and obstacle qualification.
            await asyncio.sleep(0.35)

    def _camera_motion_grant(self) -> int | None:
        """Bind physical camera-guided work to one operator grant epoch."""
        if self.settings.mode != "hardware":
            return None
        if not self.settings.voice_vision_tools_enabled:
            raise OperationError("Hardware motion requires camera consent")
        return self.settings.camera_consent_generation

    def _require_camera_motion_grant(self, grant: int | None) -> None:
        if grant is not None and (
            not self.settings.voice_vision_tools_enabled
            or self.settings.camera_consent_generation != grant
        ):
            raise OperationError("Camera consent revoked during physical operation")

    def dock(self, robot_id: str, *, origin: str | None = None) -> Job:
        """Permit-gated camera approach ending BEFORE unqualified charge contacts."""
        robot = self.robot(robot_id)
        if self.dock_inhibited(robot_id):
            raise OperationError("Dock approach refused: robot is seated or powered on dock")
        if not robot.motion_enabled:
            raise OperationError(
                "Dock motion requires operator motion_enabled=true "
                "and measured physical qualification"
            )
        if self.settings.mode != "hardware":
            raise OperationError("Dock approach requires hardware mode and physical qualification")
        if robot.dock_turn_sign not in (-1, 1) or robot.dock_forward_sign not in (-1, 1):
            raise OperationError("Dock turn and forward motor polarity are not measured")
        if robot.dock_forward_sign != 1:
            raise OperationError("Dock reverse direction clearance unqualified")
        expected_beacon = robot.dock_beacon_id
        station_markers = getattr(self.settings, "dock_station_markers", None) or {}
        expected_marker = getattr(robot, "dock_marker_id", None)
        if station_markers and expected_beacon is not None:
            if expected_beacon not in station_markers:
                raise OperationError(
                    "Dock approach requires authoritative station marker-beacon assignment"
                )
            authoritative_marker = station_markers[expected_beacon]
            if expected_marker is not None and expected_marker != authoritative_marker:
                raise OperationError(
                    "Dock marker_id and dock_beacon_id belong to different stations"
                )
            expected_marker = authoritative_marker
        try:
            camera, target_mm = load_real_dock_calibration(
                robot.dock_calibration, robot_id=robot.id,
                head_device_id=robot.device_id,
                expected_marker_id=expected_marker,
                expected_beacon_id=expected_beacon,
            )
        except (OSError, ValueError, TypeError) as exc:
            raise OperationError(f"Dock calibration required: {exc}") from exc
        if (
            robot.dock_marker_id is not None
            and camera.marker_id != robot.dock_marker_id
        ):
            raise OperationError("Dock calibration marker differs from robot assignment")
        # Read-only AprilTag diagnostics may retain legacy zero-distortion
        # assumptions. Physically permitted docking must not assume that
        # an unmeasured XIAO lens has zero distortion.
        if camera.distortion_coeffs is None:
            raise OperationError(
                "Dock motion requires measured camera lens distortion"
            )
        if camera.image_width_px is None or camera.image_height_px is None:
            raise OperationError(
                "Dock motion requires calibrated camera frame resolution"
            )
        if (camera.mount_lateral_offset_mm is None
                or camera.mount_forward_offset_mm is None
                or camera.mount_yaw_deg is None):
            raise OperationError(
                "Dock motion requires measured camera to chassis mounting geometry"
            )
        if camera.camera_sensor_pid not in ("OV3660", "OV5640"):
            raise OperationError(
                "Dock motion requires recorded actual camera sensor PID"
            )
        if expected_beacon is None:
            raise OperationError("Dock approach needs the assigned physical NEC beacon")
        if (
            station_markers
            and camera.beacon_id is None
            and station_markers.get(expected_beacon) != camera.marker_id
        ):
            raise OperationError("Dock calibration marker differs from station beacon")
        camera_grant = self._camera_motion_grant()
        return self._submit(
            robot_id, "dock_approach",
            lambda job: self._dock_approach(
                job, camera, target_mm, robot.dock_turn_sign,
                robot.dock_forward_sign, camera_grant=camera_grant,
            ),
            origin=origin,
        )

    def _ir_elapsed_ms(self, ir_request_at: tuple[float, float | None]) -> float:
        """Compute suspend-inclusive elapsed ms since head.ir_status() started."""
        elapsed_s, reason = validate_elapsed_with_sleep(
            ir_request_at[0],
            ir_request_at[1],
            now_monotonic=time.monotonic(),
            now_continuous=continuous_monotonic(),
            require_continuous=self.settings.mode == "hardware",
        )
        if reason is not None or elapsed_s is None:
            raise ValueError(f"Invalid or suspended IR clock: {reason}")
        return elapsed_s * 1000.0

    def _dock_dispatch_checks(
        self, job: Job, head: Head, *, camera_grant: int | None,
        expected_dock: int | None, observation: object, reading: object,
        ir_request_at: tuple[float, float | None],
        frame_clock_pair: tuple[float, float | None] | None = None,
    ) -> tuple[Callable[[], None], Callable[[], None]]:
        """Bind both checks to one approach attempt, even if an adapter retains them."""
        def verify_before_post() -> None:
            self._require_camera_motion_grant(camera_grant)
            try:
                unpack_dock_frame(
                    observation,
                    require_full_provenance=self.settings.mode == "hardware",
                )
            except ValueError as exc:
                raise _DockCameraQueueExpired(str(exc)) from exc
            if frame_clock_pair is not None:
                elapsed_s, clock_reason = validate_elapsed_with_sleep(
                    frame_clock_pair[0], frame_clock_pair[1],
                    now_monotonic=time.monotonic(),
                    now_continuous=continuous_monotonic(),
                    require_continuous=(
                        self.settings.mode == "hardware" and frame_clock_pair[1] is not None
                    ),
                )
                if clock_reason is not None or elapsed_s is None or elapsed_s > 0.20:
                    raise _DockCameraQueueExpired("Dock camera receipt expired across suspend")
            if expected_dock is not None:
                try:
                    validate_motion_ir(
                        reading, job.robot_id, expected_dock_id=expected_dock,
                        elapsed_ms=self._ir_elapsed_ms(ir_request_at),
                        require_receiver_codes=True,
                    )
                except ValueError as exc:
                    raise _DockIrQueueExpired(str(exc)) from exc
            if self.dock_inhibited(job.robot_id):
                raise OperationError(
                    "Dock approach refused: robot is seated or powered on dock"
                )

        def verify_at_dispatch() -> None:
            verify_before_post()
            # A same-PID reconnect can retire the selected stream inside a command lock.
            verify_now = getattr(head, "dock_receipt_current_now", None)
            if not callable(verify_now):
                raise OperationError("Dock dispatch camera source verifier unavailable")
            try:
                if verify_now(observation) is not None:
                    raise ValueError("Dock dispatch camera source verification denied")
            except Exception as exc:
                raise OperationError("Dock JPEG source changed at guarded dispatch") from exc

        return verify_before_post, verify_at_dispatch

    async def _dock_approach(
        self, job: Job, camera, target_mm: float,
        turn_sign: int, forward_sign: int,
        *, camera_grant: int | None = None,
    ) -> dict:
        """Camera plus fresh assigned dock IR plus local guard; NEVER charge."""
        if forward_sign != 1:
            raise OperationError("Dock reverse direction clearance unqualified")
        self._require_camera_motion_grant(camera_grant)
        head = self.heads[job.robot_id]
        expected_dock = self.robot(job.robot_id).dock_beacon_id
        previous_ir: tuple[int, int] | None = None
        progress = DockApproachProgress()
        min_frame_at: float | None = None

        async def capture_current_dock_frame() -> object:
            # The bounded reply starts in a child task, after the health await.
            self._require_job_motion(job)
            self._require_camera_motion_grant(camera_grant)
            capture_dock = getattr(head, "snapshot_for_dock", head.snapshot)
            if min_frame_at is not None and callable(getattr(head, "snapshot_for_dock", None)):
                try:
                    sig = inspect.signature(capture_dock)
                    if "min_received_at" in sig.parameters:
                        return await capture_dock(min_received_at=min_frame_at)
                except (TypeError, ValueError):
                    pass
            return await capture_dock()

        for attempt in range(16):
            # Every awaited receipt belongs to this motion epoch, not its successor.
            self._require_job_motion(job)
            if self.dock_inhibited(job.robot_id):
                raise OperationError("Dock approach refused: robot is seated or powered on dock")
            # Check before vision and AGAIN afterwards: camera and PnP may
            # pause for seconds while the hardware floor/front state changes.
            await self._health_for_job(
                job, require_front_clearance=True
            )
            # Camera receipt time is NOT equivalent to image exposure time.
            # Local WROOM cliff stop remains mandatory for every short pulse.
            # Real docking reuses a strictly fresh MJPEG frame.
            self._require_job_motion(job)
            observation = await _bounded_head_reply(
                capture_current_dock_frame(), seconds=2.0,
                timeout_message="Camera snapshot timeout",
            )
            self._require_job_motion(job)
            self._require_camera_motion_grant(camera_grant)
            # Physical steering requires the selected Sense stream boot,
            # frame sequence and camera generation. Compatibility JPEGs
            # may be read by diagnostics but can never authorize a pulse.
            if self.settings.mode == "hardware" and (
                not isinstance(observation, tuple) or len(observation) != 4
                or not callable(getattr(head, "dock_receipt_current", None))
            ):
                raise OperationError(
                    "Dock motion requires authenticated live camera stream receipt"
                )
            try:
                jpeg, received_at = unpack_dock_frame(
                    observation,
                    require_full_provenance=self.settings.mode == "hardware",
                )
            except ValueError as exc:
                raise OperationError("Stale or invalid dock camera receipt") from exc
            stream_cont = getattr(head, "_stream_received_continuous_at", None)
            frame_clock_pair: tuple[float, float | None] = (
                received_at,
                stream_cont if getattr(head, "_stream_received_at", None) == received_at
                else None,
            )
            if min_frame_at is not None and received_at < min_frame_at:
                return _dock_hold_result("Dock camera receipt predates previous pulse STOP")
            if camera.camera_sensor_pid is not None:
                # This method checks Espressif's live sensor PID AND the
                # accepted JPEG boot nonce; a JSON calibration alone cannot
                # authorize steering an OV5640 with OV3660 intrinsics.
                read_identity = getattr(head, "camera_identity", None)
                if not callable(read_identity):
                    raise OperationError(
                        "Dock camera live sensor identity unavailable"
                    )
                remaining = dock_time_remaining(time.monotonic() - received_at)
                if remaining <= 0:
                    raise OperationError("Stale dock camera receipt before PID lookup")
                observed_pid = await _bounded_head_reply(
                    (read_identity(observation) if isinstance(observation, tuple)
                     and len(observation) == 4 else read_identity()), seconds=remaining,
                    timeout_message="Dock camera live sensor identity timeout",
                )
                self._require_job_motion(job)
                if observed_pid != camera.camera_sensor_pid:
                    raise OperationError(
                        "Dock camera sensor PID differs from measured calibration"
                    )
            # The isolated detector is shared with read-only diagnostics.
            # Expired or revoked evidence must never enter a native process.
            self._require_camera_motion_grant(camera_grant)
            try:
                pose = await detect_bounded(
                    jpeg, camera, captured_at=received_at
                )
            except TimeoutError:
                self._require_job_motion(job)
                return _dock_hold_result("Stale AprilTag camera receipt")
            # A centered AprilTag in the camera frame is not necessarily
            # centered on the wheel chassis. Apply measured camera yaw and
            # lateral lens offset before choosing a left/right/forward pulse.
            self._require_job_motion(job)
            try:
                aligned = camera.chassis_pose(pose) if pose is not None else None
            except ValueError as exc:
                if "not positive from stop origin" in str(exc):
                    return _dock_hold_result("Chassis forward distance within dock stop origin")
                raise OperationError(
                    "Dock motion requires measured camera to chassis mounting geometry"
                ) from exc
            decision = assess_dock(
                aligned, now=time.monotonic(), target_distance_mm=target_mm
            )
            job.events.append(f"dock observation {attempt}: {decision.phase}")
            if decision.phase == "hold":
                return _dock_hold_result(
                    decision.reason,
                    terminal_seat_state="approach_complete_unseated",
                )
            # Actual hardware docking requires BOTH independent IR receivers
            # to see the code flashed on THIS pet's assigned station. A valid
            # foreign dock NEC frame never justifies a turn/forward pulse.
            # This does not grant any movement or charging authorization:
            # the five local WROOM ranging and dock-contact interlocks still
            # own the physical STOP verdict.
            reading = None
            ir_request_at: tuple[float, float | None] = (0.0, None)
            if expected_dock is not None:
                getter = getattr(head, "ir_status", None)
                if not callable(getter):
                    raise OperationError("Assigned dock IR receiver unavailable")
                ir_request_at = (time.monotonic(), continuous_monotonic())
                reading = await _bounded_head_reply(
                    getter(), seconds=1.0,
                    timeout_message="Assigned dock IR status timeout",
                )
                self._require_job_motion(job)
                try:
                    beacon = validate_motion_ir(
                        reading, job.robot_id, expected_dock_id=expected_dock,
                        elapsed_ms=self._ir_elapsed_ms(ir_request_at),
                        require_receiver_codes=True,
                    )
                except ValueError as exc:
                    raise OperationError(f"Assigned dock IR rejected: {exc}") from exc
                if not beacon["match"]:
                    return _dock_hold_result("Assigned dock IR not jointly visible")
                current_ir = (beacon["left_seq"], beacon["right_seq"])
                if previous_ir is not None and any(
                    (new - old) & 0xffffffff not in range(1, 0x80000000)
                    for new, old in zip(current_ir, previous_ir, strict=True)
                ):
                    return _dock_hold_result("Assigned dock IR replay or stale conversion")
                previous_ir = current_ir
            # The assigned IR request may stall after the earlier camera check.
            # Read live WROOM health and corridor clearance only AFTER it.
            # A healthy pre-camera response is NEVER reused as movement
            # authority after a slow snapshot or AprilTag inference.
            body = await self._health_for_job(
                job, require_front_clearance=True
            )
            self._require_job_motion(job)
            if decision.phase == "align":
                # WROOM accepts only straight forward drive on guarded profiles.
                # Side/rear observations are context, not swept-footprint proof.
                raise OperationError(
                    "Dock turn refused: side and rear clearance unqualified"
                )
            else:
                # Stopping at least 300mm away from a detected frontal surface
                # is intentional. The final cm and charging contacts need a
                # separate physical state machine with actual contact sensing.
                if body["ranges"]["mm"][4] < 350:
                    return _dock_hold_result(
                        "Front clearance stop",
                        terminal_seat_state="approach_complete_unseated",
                    )
                command = f"drive {20 * forward_sign} {20 * forward_sign} 100"
            # IR and the second fresh WROOM status can each delay movement.
            # Never use an old camera frame simply because the NEC code matched.
            latest = assess_dock(
                aligned, now=time.monotonic(), target_distance_mm=target_mm
            )
            if latest.phase != decision.phase:
                return _dock_hold_result(latest.reason)
            # IR and WROOM checks can await across a camera reconnect.
            # Refuse any pulse that no longer belongs to the selected boot.
            try:
                await verify_selected_dock_frame(head, observation)
            except Exception as exc:
                raise OperationError("Dock JPEG source changed before drive") from exc
            self._require_job_motion(job)
            self._require_camera_motion_grant(camera_grant)
            if expected_dock is not None:
                # WROOM health and the selected camera boot are awaited after
                # the beacon read. A valid IR reply can expire during either
                # wait; never authorize a pulse from that expired sample.
                try:
                    validate_motion_ir(
                        reading, job.robot_id, expected_dock_id=expected_dock,
                        elapsed_ms=self._ir_elapsed_ms(ir_request_at),
                        require_receiver_codes=True,
                    )
                except ValueError:
                    return _dock_hold_result("Assigned dock IR expired before guarded drive")
            # Seat or charger evidence may arrive during any preceding await,
            # AND camera/IR/consent/seat freshness may expire while queued
            # behind HttpHead.lock or HttpHead.command_lock.
            _verify_before_post, _verify_at_dispatch = self._dock_dispatch_checks(
                job, head, camera_grant=camera_grant, expected_dock=expected_dock,
                observation=observation, reading=reading, ir_request_at=ir_request_at,
                frame_clock_pair=frame_clock_pair,
            )

            try:
                _verify_before_post()
                # Three 100 ms pulses on the nominal stepper advance only
                # ~0.15 mm. Unresolved travel justifies a hold, not a jam
                # diagnosis or permission to send a longer pulse.
                if (decision.phase == "approach" and aligned is not None
                        and progress.observe(aligned.z_mm)):
                    reason = (
                        "Dock progress unverified after three pulses. Marker range "
                        f"did not improve by {progress.min_improvement_mm:g} mm. "
                        "Operator help needed."
                    )
                    job.events.append(reason)
                    return _dock_hold_result(
                        reason,
                        help_requested=True,
                        include_motor_authorized=True,
                    )
                if getattr(head, "supports_dispatch_check", False):
                    # Preserve dock-specific checks at the actual POST boundary.
                    await self._motion_command(job, command, dispatch_check=_verify_at_dispatch)
                else:
                    await self._motion_command(job, command)
            except _DockCameraQueueExpired:
                return _dock_hold_result("Dock camera receipt expired before guarded drive")
            except _DockIrQueueExpired:
                return _dock_hold_result("Assigned dock IR expired before guarded drive")
            await asyncio.sleep(0.12)
            # Terminal HALT belongs to the parent; a retired pulse must not
            # send an additional STOP into a successor's operation.
            self._require_job_motion(job)
            await _bounded_pulse_stop(head, job.robot_id)
            self._require_job_motion(job)
            min_frame_at = time.monotonic()
            await asyncio.sleep(0.05)
            self._require_job_motion(job)
        return _dock_hold_result(
            "Maximum guarded approach pulses reached",
            terminal_seat_state="approach_complete_unseated",
        )

    async def preview_placement(self, robot_id: str, target: str, landmark: str) -> dict:
        from .virtual_desk import HonestDeskVision, VirtualDeskHead

        self.robot(robot_id)
        head = self.heads[robot_id]
        vision = self.vision
        if not isinstance(head, VirtualDeskHead) or not isinstance(vision, HonestDeskVision):
            raise OperationError("Placement preview requires the virtual desk camera")

        def scope():
            return (self._permit_epoch[robot_id], head.motion_epoch, head.survey_revision,
                    head.world.world_epoch, head.camera_identity[0])

        if self._robot_busy(robot_id) or head.world.armed:
            raise OperationError("Wait for the current movement to end")
        started = _clock_stamp()
        original = scope()

        def require_current(frame):
            if (self.closed or self.heads.get(robot_id) is not head or self.vision is not vision
                    or head.camera_identity != frame or scope() != original
                    or _stamp_age_s(started) > 2.0):
                raise OperationError("Placement view changed or expired")

        async def inspect_view():
            jpeg = await head.snapshot()
            frame = head.camera_identity
            require_current(frame)
            pair = await vision.preview_placement(
                jpeg, target, landmark, lab=self.settings.virtual_world == "mujoco",
            )
            require_current(frame)
            return {"frame_sequence": frame[1], **pair}

        return await _bounded_head_reply(
            inspect_view(), seconds=2.0, timeout_message="Placement preview timed out",
        )

    def require_pickup_color(self, color: PickupColor | None) -> None:
        """Reject unsupported selections before admission or voice deferral."""
        if color is None:
            return
        if color not in PICKUP_COLORS:
            raise OperationError("Unsupported pickup color")
        if self.settings.mode != "simulation" or not self.settings.virtual_interactive:
            raise OperationError("Color pickup requires an interactive simulation")

    def _load_pickup_calibration(self, robot_id: str, target: str) -> Calibration:
        robot = self.robot(robot_id)
        if target not in {"key", "candy"}:
            raise OperationError("Pickup target must be key or candy")
        if not robot.motion_enabled or robot.calibration is None:
            raise OperationError("Pickup requires motion_enabled=true and measured calibration")
        if self.dock_inhibited(robot_id):
            raise OperationError("Pickup refused: robot is seated or powered on dock")
        try:
            if not robot.calibration.is_file():
                raise OperationError("Pickup calibration is missing or not a regular file")
            calibration = Calibration.load(robot.calibration)
        except OSError:
            raise OperationError("Cannot read pickup calibration file") from None
        except ValueError:
            raise OperationError("Invalid pickup calibration file") from None
        calibration.verify_ready(robot_id=robot_id)
        return calibration

    def _submit_pickup(
        self, robot_id: str, target: str, calibration: Calibration, color: PickupColor | None,
    ) -> Job:
        robot = self.robot(robot_id)
        self.require_pickup_color(color)
        if not robot.motion_enabled:
            raise OperationError("Pickup requires motion_enabled=true and measured calibration")
        if self.dock_inhibited(robot_id):
            raise OperationError("Pickup refused: robot is seated or powered on dock")
        if calibration.simulation_only and self.settings.mode != "simulation":
            raise OperationError("Simulation calibration cannot be used on hardware")
        if calibration.robot_id is not None and calibration.robot_id != robot.id:
            raise OperationError("Pickup calibration robot identity mismatched")
        if (calibration.head_device_id is not None
                and calibration.head_device_id != robot.device_id):
            raise OperationError("Pickup calibration head device identity mismatched")
        if self.settings.mode == "hardware" and calibration.hold_seconds < 3:
            raise OperationError("Real pickup requires at least three seconds of verified hold")
        if self.settings.mode == "hardware" and calibration.grip_force_delta_raw is None:
            raise OperationError("Real pickup requires measured ADS1115 gripper contact threshold")
        if self.settings.mode == "hardware":
            if not calibration.has_pickup_floor_clearance():
                raise OperationError("Real pickup requires measured positive floor clearance")
            if (calibration.robot_id != robot.id
                    or not robot.device_id
                    or calibration.head_device_id != robot.device_id):
                raise OperationError(
                    "Real pickup requires measured calibration bound to this robot and head device"
                )
        camera_grant = self._camera_motion_grant()
        self._motion_camera_guard(robot_id, camera_grant, operation="pickup")
        return self._submit(
            robot_id, "pickup",
            lambda job: self._pickup(
                job, target, calibration, color=color, camera_grant=camera_grant,
            ),
            requires_servos=True,
        )

    def pickup(
        self, robot_id: str, target: str, *, color: PickupColor | None = None,
    ) -> Job:
        calibration = self._load_pickup_calibration(robot_id, target)
        return self._submit_pickup(robot_id, target, calibration, color)

    async def pickup_async(
        self, robot_id: str, target: str, *, color: PickupColor | None = None,
    ) -> Job:
        """Load and verify durable calibration off the event loop before pickup admission."""
        calibration = await asyncio.to_thread(self._load_pickup_calibration, robot_id, target)
        return self._submit_pickup(robot_id, target, calibration, color)

    async def _observe(
        self, robot_id: str, target: str, c: Calibration,
        *, after: float = float("-inf"),
        camera_grant: int | None = None,
    ) -> tuple[Detection, float]:
        if self.settings.mode == "hardware":
            # Grasp must share the SAME authenticated pushed XIAO MJPEG feed
            # as exploration and voice, never fall back to /api/camera.jpg.
            require_camera = self._motion_camera_guard(robot_id, camera_grant, operation="pickup")
            frame = await _motion_frame(self.multimodal, robot_id, after, operation="pickup")
            require_camera()
            if frame is None:
                raise OperationError("Live pickup camera stalled")
            jpeg = frame.jpeg
            jpeg_received_at = frame.received_at
            jpeg_received_cont = getattr(frame, "received_continuous_at", None)
        else:
            jpeg = await _bounded_head_reply(
                self.heads[robot_id].snapshot(), seconds=3.0,
                timeout_message="Pickup camera snapshot timeout",
            )
            jpeg_received_at = time.monotonic()
            jpeg_received_cont = None
        # A Mac receipt is NOT actual exposure time; a newer physical
        # stream frame is required for every successive grasp observation.
        try:
            size = await _motion_image_size(jpeg, max_bytes=4_000_000)
        except (OSError, ValueError, SyntaxError) as exc:
            raise OperationError("Pickup camera returned invalid JPEG") from exc
        if size != (c.image_width, c.image_height):
            raise OperationError("Camera resolution differs from measured calibration")
        if self.settings.mode == "hardware":
            require_camera()
            if _stamp_age_s(ClockStamp(jpeg_received_at, jpeg_received_cont)) > 2.0:
                raise OperationError("Pickup visual evidence expired during JPEG validation")
        async def detect_current() -> list[Detection]:
            # The queued inference may start after the operator opts out.
            if self.settings.mode == "hardware":
                require_camera()
            return await self.vision.detect(jpeg, target)


        results = await _bounded_head_reply(
            detect_current(), seconds=15.0,
            timeout_message="Pickup vision inference timeout",
        )
        if self.settings.mode == "hardware":
            require_camera()
            if _stamp_age_s(ClockStamp(jpeg_received_at, jpeg_received_cont)) > 2.0:
                raise OperationError("Pickup visual evidence expired during inference")
        _, detection = select_unique_detection(
            results, target, c.image_width, c.image_height, c.min_confidence,
        )
        if (detection is not None and after == float("-inf")
                and self.settings.mode == "simulation" and self.settings.virtual_interactive
                and self.settings.virtual_world == "mujoco"):
            from .desk_lab import confirm_lab_pickup

            if not confirm_lab_pickup(jpeg, detection.box, target):
                detection = None
        if detection is None:
            raise OperationError("Lost or ambiguous target; stop and request operator intervention")
        return detection, jpeg_received_at

    async def _pickup(
        self, job: Job, target: str, c: Calibration,
        *, color: PickupColor | None = None, camera_grant: int | None = None,
    ) -> dict:
        head = self.heads[job.robot_id]
        # The pickup compares multiple views across the grasp, lift and placement.
        # Bind all of them to the same camera before any jaw preposition.
        require_camera = self._motion_camera_guard(
            job.robot_id, camera_grant, operation="pickup",
        )
        if self.settings.mode == "hardware" and not c.has_pickup_floor_clearance():
            raise OperationError("Real pickup requires measured positive floor clearance")
        last_live_frame_at = float("-inf")

        # A requested cue must be independently visible on every frame.
        # The detector's query label alone is just a copy of the request.
        query = f"{color} {target}" if color else target
        observed_label = query if color else None

        async def observe() -> tuple[Detection, float]:
            nonlocal last_live_frame_at, observed_label
            require_camera()
            result = await self._observe(
                job.robot_id, query, c, after=last_live_frame_at,
                camera_grant=camera_grant,
            )
            require_camera()
            # A visible cue can contradict continuity even when both
            # predictions match the requested category. It cannot prove identity.
            if observed_label is None:
                observed_label = result[0].observed_label
            elif result[0].observed_label != observed_label:
                raise OperationError("Pickup unverified: target appearance changed or lost")
            last_live_frame_at = result[1]
            return result

        def fence_observation() -> None:
            # A newer cached JPEG may still predate movement or the hold.
            # Fence Mac receipt time at completion of each supervised phase.
            nonlocal last_live_frame_at
            last_live_frame_at = max(last_live_frame_at, time.monotonic())

        async def send_command(
            command: str, *, dispatch_check: Callable[[], None] | None = None,
        ) -> None:
            def check() -> None:
                require_camera()
                if dispatch_check is not None:
                    dispatch_check()

            await _bounded_head_reply(
                self._motion_command(job, command, dispatch_check=check),
                seconds=2.5,
                timeout_message="Pickup command acknowledgement timed out",
            )

        def require_fresh_observation() -> None:
            if self.settings.mode == "hardware":
                require_camera()
                if not 0 <= time.monotonic() - last_live_frame_at <= 2.0:
                    raise OperationError("Pickup visual evidence expired after health check")

        interactive = self.settings.mode == "simulation" and self.settings.virtual_interactive
        last_ground: tuple[float, float] | None = None

        def tracked_ground(
            detection: Detection, tolerance_mm: float = c.alignment_tolerance_mm,
        ) -> tuple[float, float]:
            # One virtual pulse moves a fraction of a millimeter. A larger
            # jump than the calibrated tolerance breaks association, even
            # if the same color reappears. Compare only table-plane views.
            nonlocal last_ground
            point = c.ground(detection.center)
            if interactive and last_ground is not None and max(
                abs(point[i] - last_ground[i]) for i in (0, 1)
            ) > tolerance_mm:
                raise OperationError("Pickup unverified: target moved between ground observations")
            last_ground = point
            return point

        body = await self._health_for_job(job)
        self._require_camera_motion_grant(camera_grant)
        guarded = not self._directional_clearance_ready(job.robot_id, body)
        if interactive or guarded or color is not None:
            precheck, _ = await observe()
            pre_point = tracked_ground(precheck)
            if not c.within(pre_point):
                raise OperationError("Target outside calibrated work area")
            pre_dx = pre_point[0] - c.grip_ground_mm[0]
            pre_dy = pre_point[1] - c.grip_ground_mm[1]
            if guarded and (
                abs(pre_dx) > c.alignment_tolerance_mm
                or (pre_dy < -c.alignment_tolerance_mm and c.forward_sign == 1)
                or (pre_dy > c.alignment_tolerance_mm and c.forward_sign == -1)
            ):
                raise OperationError(
                    "Pickup refused: guarded WROOM profile prohibits differential turn or reverse"
                )
        async def grasp_health() -> dict:
            body = await self._health_for_job(job)
            require_camera()
            servo = body.get("servo")
            if not isinstance(servo, dict) or type(servo.get("settled")) is not bool:
                raise OperationError("Pickup requires WROOM commanded servo telemetry")
            return body

        async def _await_pickup_servo(
            wait_fn: Callable[..., Awaitable[None]],
            target_angle: int,
            *,
            hold_check: Callable[[], Awaitable[None]] | None = None,
        ) -> None:
            body = await self._health_for_job(job)
            require_camera()
            if "servo" not in body and not self._uses_guarded_body_profile(job.robot_id):
                return
            prefetched = [body]

            async def _health() -> dict:
                if prefetched:
                    first = prefetched.pop()
                    servo = first.get("servo")
                    if not isinstance(servo, dict) or type(servo.get("settled")) is not bool:
                        raise OperationError("Pickup requires WROOM commanded servo telemetry")
                    return first
                return await grasp_health()

            if hold_check is None:
                await wait_fn(_health, target_angle)
            else:
                await wait_fn(_health, target_angle, hold_check=hold_check)

        self._require_camera_motion_grant(camera_grant)
        await send_command(f"grip {c.grip_open}")
        if self.settings.mode == "hardware":
            # Confirm WROOM-reported jaw settlement before commanding lift down.
            await _await_pickup_servo(await_commanded_jaw_target, c.grip_open)
        else:
            await self._health_for_job(job)
        self._require_camera_motion_grant(camera_grant)
        await send_command(f"lift {c.lift_down}")
        if self.settings.mode == "hardware":
            await _await_pickup_servo(await_commanded_lift_target, c.lift_down)
        await await_hold_interval(
            c.servo_settle_seconds, health=lambda: self._health_for_job(job),
        )
        fence_observation()
        # At 20% from rest the virtual stepper advances six half-steps in
        # 180 ms, under the 200 ms moving watchdog even without KEEPALIVE.
        pulse_ms = 180 if interactive else 100
        # The rendered key's ring can slip behind a finger, biasing the box
        # horizontally. Keep the lateral centre within about two pixels.
        lateral_mm = min(1.4, c.alignment_tolerance_mm) if interactive else c.alignment_tolerance_mm
        best_error, last_progress = math.inf, 0
        # Reserve the last observation for verification, never a blind final pulse.
        observation_limit = 24
        initial = None
        for attempt in range(observation_limit):
            await self._health_for_job(job)
            detection, visual_received_at = await observe()
            # Repositioning the jaws can partially uncover the ring. Allow
            # the same box-center bias as at withdrawal, then tighten again.
            point = tracked_ground(detection, c.alignment_tolerance_mm * (1 if attempt else 2))
            if not c.within(point):
                raise OperationError("Target outside calibrated work area")
            dx, dy = point[0] - c.grip_ground_mm[0], point[1] - c.grip_ground_mm[1]
            job.events.append(f"observe {attempt}: error_mm=({dx:.1f},{dy:.1f})")
            if abs(dx) <= lateral_mm and abs(dy) <= c.alignment_tolerance_mm:
                initial = detection
                break
            if attempt + 1 == observation_limit:
                break
            if interactive:
                # One pulse is subpixel. Eight cover 1.2 mm straight or
                # ~1.9 mm laterally here, enough for a half-pixel gain.
                error = math.hypot(dx, dy)
                if error <= best_error - 0.3:
                    best_error, last_progress = error, attempt
                elif attempt - last_progress >= 8:
                    raise OperationError("Pickup alignment made no visible progress")
            # Vision can take seconds. Require current directional clearance
            # as well as a current fault/IMU/cliff/bumper verdict.
            body = await self._health_for_job(job)
            turning = abs(dx) > lateral_mm
            error_mm, polarity = (dx, c.turn_sign) if turning else (dy, c.forward_sign)
            speed = (20 if error_mm > 0 else -20) * polarity
            if (turning or speed < 0) and not self._directional_clearance_ready(job.robot_id, body):
                raise OperationError(
                    "Pickup refused: guarded WROOM profile prohibits differential turn or reverse"
                )
            command = f"drive {speed} {-speed if turning else speed} {pulse_ms}"
            if (self.settings.mode == "hardware"
                    and time.monotonic() - visual_received_at > 2.0):
                raise OperationError("Pickup visual evidence expired before movement")
            require_camera()
            await send_command(command, dispatch_check=require_fresh_observation)
            await asyncio.sleep((pulse_ms + 20) / 1000)
            await _bounded_pulse_stop(head, job.robot_id)
            self._require_job_motion(job)
            fence_observation()
            await self._health_for_job(job)
        if initial is None:
            raise OperationError("Alignment attempt limit reached")
        body = await self._health_for_job(job)
        require_fresh_observation()
        tactile = None
        hold_lease = GraspHoldLease()
        jaw_seq = None

        async def check_hold() -> None:
            nonlocal jaw_seq
            if interactive:
                started = _clock_stamp()
                sample = await _bounded_head_reply(
                    head.aux_status(), seconds=0.5, timeout_message="Virtual jaw read timed out",
                )
                self._require_job_motion(job)
                try:
                    sample = validate_aux(sample, job.robot_id)
                    raw, seq = force_observation(sample)
                except ValueError as exc:
                    raise OperationError("Invalid virtual jaw sample") from exc
                force = sample["force"]
                if (sample.get("provenance_source") != "virtual"
                        or force.get("jaw_valid") is not True
                        or not force.get("boot_id")
                        or force["boot_id"] != body.get("imu", {}).get("boot_id")
                        or force.get("jaw_age_ms", 500) + _stamp_age_s(started) * 1000 >= 500
                        or (jaw_seq is not None and not fresh_jaw_sequence(seq, jaw_seq))):
                    raise OperationError("Fresh virtual jaw sample required")
                jaw_seq = seq
                # Synthetic ADC only: 120 open, 140 closed empty, 2400 + load on contact.
                if raw < 2400:
                    raise OperationError("Pickup unverified: virtual jaw contact missing or lost")
                return
            if tactile is None:
                return
            try:
                await verify_grasp_hold(
                    head, c, tactile, robot_id=job.robot_id,
                    require_current=lambda: self._require_job_motion(job),
                    hold_lease=hold_lease,
                )
            except OperationError as exc:
                job.events.append(str(exc))
                raise

        if self.settings.mode == "hardware":
            self._require_camera_motion_grant(camera_grant)
            tactile = await guarded_grasp(
                head, c, robot_id=job.robot_id, health=grasp_health,
                send_command=lambda command: self._motion_command(
                    job, command, dispatch_check=require_camera,
                ),
                hold_lease=hold_lease,
            )
            self._require_job_motion(job)
            job.events.append(
                f"tactile contact delta={tactile['contact_delta_raw']} "
                f"commanded_angle={tactile['commanded_angle']}; not physical acceptance"
            )
        else:
            self._require_camera_motion_grant(camera_grant)
            await send_command(f"grip {c.grip_closed}")
            if interactive:
                await check_hold()
            await await_hold_interval(
                c.servo_settle_seconds, health=lambda: self._health_for_job(job),
            )
        await self._health_for_job(job)
        await check_hold()
        if observed_label is not None:
            # Contact can come from a different object while the requested
            # target is still visible elsewhere in the image.
            fence_observation()
            closed, _ = await observe()
            if interactive:
                cx, cy = tracked_ground(closed)
                if (not c.within((cx, cy)) or abs(cx - c.grip_ground_mm[0]) > lateral_mm
                        or abs(cy - c.grip_ground_mm[1]) > c.alignment_tolerance_mm):
                    raise OperationError("Pickup unverified: target left calibrated jaw area")
            await self._health_for_job(job)
            await check_hold()
        self._require_camera_motion_grant(camera_grant)
        await send_command(
            f"lift {c.lift_up}",
            dispatch_check=lambda: require_fresh_grasp_hold(tactile, hold_lease),
        )
        if self.settings.mode == "hardware":
            await await_commanded_lift_target(
                grasp_health, c.lift_up, hold_check=check_hold,
            )
        await await_hold_interval(
            c.servo_settle_seconds,
            health=lambda: self._health_for_job(job),
            hold_check=check_hold,
        )
        # Image evidence: same category moves upward into measured raised-jaw region and remains
        # there in two fresh frames while wheels are stopped. A servo ACK alone never passes.
        await _bounded_pulse_stop(head, job.robot_id)
        await check_hold()
        fence_observation()
        a, b, x, y = c.lifted_roi_px
        observed = []
        for sample in range(2):
            if sample:
                await await_hold_interval(
                    c.hold_seconds,
                    health=lambda: self._health_for_job(job),
                    hold_check=check_hold,
                )
                fence_observation()
            await self._health_for_job(job)
            detection, _ = await observe()
            await check_hold()
            require_camera()
            px, py = detection.center
            if not (a <= px <= x and b <= py <= y):
                raise OperationError(
                    "Pickup unverified: target not in calibrated raised-jaw region"
                )
            if initial.center[1] - py < c.min_lift_displacement_px:
                raise OperationError("Pickup unverified: insufficient upward image displacement")
            if c.within(c.ground(detection.center)):
                raise OperationError(
                    "Pickup unverified: target still projects into ground work area"
                )
            observed.append(detection.center)
        if abs(observed[0][0] - observed[1][0]) > 10 or abs(observed[0][1] - observed[1][1]) > 10:
            raise OperationError(
                "Pickup unverified: target did not remain stable in raised-jaw region"
            )
        # The existing pickup ended after a hold, leaving a real key or candy
        # suspended in the claw. Placement is a separate, observed phase: do
        # not open the jaws unless the object is visibly back over the
        # calibrated ground area. No blind wheel movement or drop command.
        await self._health_for_job(job)
        require_fresh_observation()
        await check_hold()
        job.events.append(
            "lift and hold sampled target endpoints; uninterrupted travel visibility unverified"
        )
        self._require_camera_motion_grant(camera_grant)
        await send_command(
            f"lift {c.lift_down}",
            dispatch_check=lambda: require_fresh_grasp_hold(tactile, hold_lease),
        )
        if self.settings.mode == "hardware":
            await await_commanded_lift_target(
                grasp_health, c.lift_down, hold_check=check_hold,
            )
        await await_hold_interval(
            c.servo_settle_seconds,
            health=lambda: self._health_for_job(job),
            hold_check=check_hold,
        )
        fence_observation()
        lowered, _ = await observe()
        await check_hold()
        require_camera()
        lowered_ground = tracked_ground(lowered)
        if (
            not c.within(lowered_ground)
            or max(abs(lowered_ground[i] - c.grip_ground_mm[i]) for i in (0, 1))
            > c.alignment_tolerance_mm * 2
        ):
            raise OperationError("Placement unverified: object not over calibrated release area")

        await self._health_for_job(job)
        require_fresh_observation()
        # Release only after observing the object near the table, then raise
        # the empty jaws to distinguish a placed object from one stuck in them.
        self._require_camera_motion_grant(camera_grant)
        if tactile is not None:
            tactile["grasped"] = False
        await send_command(f"grip {c.grip_open}")
        if self.settings.mode == "hardware":
            # WROOM opening is limited by fresh jaw conversions, not the
            # command ACK or a fixed servo settle interval.
            await await_commanded_jaw_target(grasp_health, c.grip_open)
        await await_hold_interval(
            c.servo_settle_seconds, health=lambda: self._health_for_job(job),
        )
        if self.settings.mode == "hardware":
            await await_commanded_jaw_target(grasp_health, c.grip_open)
        else:
            await self._health_for_job(job)
        self._require_camera_motion_grant(camera_grant)
        await send_command(f"lift {c.lift_up}")
        if self.settings.mode == "hardware":
            await await_commanded_lift_target(grasp_health, c.lift_up)
        await await_hold_interval(
            c.servo_settle_seconds, health=lambda: self._health_for_job(job),
        )
        fence_observation()
        placed_positions = []
        for sample in range(2):
            if sample:
                await asyncio.sleep(0.15)
                fence_observation()
            await self._health_for_job(job)
            placed, _ = await observe()
            # With the empty jaws raised, a partly occluded ring can
            # shift the box center. Compare the two withdrawal views below.
            ground = c.ground(placed.center)
            if (
                not c.within(ground)
                or max(abs(ground[i] - lowered_ground[i]) for i in (0, 1))
                > c.alignment_tolerance_mm * 2
            ):
                raise OperationError(
                    "Placement unverified: object not stable on calibrated ground"
                )
            placed_positions.append(ground)
        if max(
            abs(placed_positions[0][i] - placed_positions[1][i]) for i in (0, 1)
        ) > c.alignment_tolerance_mm:
            raise OperationError("Placement unverified: object moved after jaw withdrawal")
        await self._health_for_job(job)
        require_fresh_observation()
        job.events.append("two frames support placement after jaw withdrawal")
        return {
            "visually_verified": True,
            "placed_visually_verified": True,
            "criterion": (
                "raised-jaw lift and hold followed by observed lower, "
                "release and stable placement"
            ),
            "physical_acceptance_pass": False,
            "target": target,
            **({"color": color} if color else {}),
            "note": (
                "Image evidence is experimental; no physical 10 mm lift "
                "or loaded object acceptance is claimed"
            ),
        }

    _STEP_VECTORS = MappingProxyType({(1, 0): 0, (0, 1): 1, (-1, 0): 2, (0, -1): 3})

    def _uses_guarded_body_profile(self, robot_id: str) -> bool:
        """All currently supported WROOM hardware profiles require qualified clearance."""
        if self.settings.mode != "hardware":
            return False
        backend = self.robot(robot_id).motor_backend
        return backend in (None, "stepper_28byj48", "dc_pwm_guarded")

    def _directional_clearance_ready(
        self, robot_id: str, body: dict | None = None,
    ) -> bool:
        if not self._uses_guarded_body_profile(robot_id):
            return True
        sample = (
            body
            if isinstance(body, dict)
            else getattr(self, "_last_body_status", {}).get(robot_id)
        )
        setup = sample.get("setup") if isinstance(sample, dict) else None
        return isinstance(setup, dict) and setup.get("dir") is True

    @classmethod
    def _route_requires_turn(
        cls,
        cells: tuple[tuple[int, int], ...] | list[tuple[int, int]],
        *,
        initial_heading: int,
        final_heading: int | None,
    ) -> bool:
        heading = initial_heading
        if cells:
            prev = cells[0]
            for nxt in cells[1:]:
                desired = cls._STEP_VECTORS.get((nxt[0] - prev[0], nxt[1] - prev[1]))
                if desired is not None and desired != heading:
                    return True
                if desired is not None:
                    heading = desired
                prev = nxt
        return final_heading is not None and final_heading != heading

    def _require_navigation_qualification(self, robot_id: str) -> None:
        robot = self.robot(robot_id)
        if robot.motion_enabled is not True:
            raise OperationError(
                "Spatial navigation requires motion_enabled=true"
            )
        if self.settings.mode == "hardware":
            body = getattr(self, "_last_body_status", {}).get(robot_id)
            safety = body.get("safety") if isinstance(body, dict) else None
            if not isinstance(safety, dict) or safety.get("ready") is not True:
                fault = (
                    safety.get("fault")
                    if isinstance(safety, dict) and safety.get("fault")
                    else "safety_not_ready"
                )
                raise OperationError(f"Navigation blocked by body safety: {fault}")

    def _navigation_horizon_us(self) -> int:
        # A virtual stepper needs several seconds to cross one cell. The planner
        # caps each route at the original map and query expiration.
        if self.settings.mode == "simulation" and self.settings.virtual_interactive:
            return int(self.settings.max_job_seconds * 1_000_000)
        return 1_500_000

    def navigate(
        self,
        robot_id: str,
        *,
        label: str | None = None,
        goal: tuple[int, int] | None = None,
        goal_heading: int | None = None,
        start: tuple[int, int] | None = None,
        heading: int | None = None,
        session_id: str = "operator-session",
        turn_id: str = "operator-turn",
        max_steps: int | None = None,
        turn_current: Callable[[], bool] | None = None,
    ) -> Job:
        """Execute a bounded, revalidated route proposal through Coordinator."""
        if max_steps is not None and (type(max_steps) is not int or max_steps < 1):
            raise ValueError("Navigation max_steps must be a positive integer")
        self._require_navigation_qualification(robot_id)
        if self.dock_inhibited(robot_id):
            raise OperationError("Navigation refused: robot is seated or powered on dock")
        spatial = getattr(self, "spatial", None)
        if spatial is None:
            raise OperationError("Spatial runtime unavailable")
        camera_grant = self._camera_motion_grant()
        memory_grant = None
        if label is not None and self.settings.mode == "hardware":
            if not self.settings.voice_memory_tools_enabled:
                raise OperationError("Object navigation requires private memory consent")
            memory_grant = self.settings.voice_memory_consent_generation
        st = spatial.state(robot_id)
        if (self.settings.mode == "hardware" or self.settings.virtual_interactive) and (
            st.map_to_odom is None
        ):
            raise OperationError("Navigation refused: map-to-odom localization unqualified")
        if label is None and goal is None:
            raise OperationError("Navigation refused: missing_goal_or_target")

        if label and self.settings.mode == "simulation" and self.settings.virtual_interactive:
            from .virtual_desk import survey_label

            label = survey_label(label, {
                item.label for item in st.observations
                if item.source == "camera_seen" and item.epoch == st.epoch
                and item.origin_id == st.origin_id and item.anchor_id == st.anchor_id
                and item.camera_grant == self.settings.camera_consent_generation
            })
        admitted_query = (
            spatial.make_query(
                robot_id, label=label, session_id=session_id, turn_id=turn_id,
                horizon_us=self._navigation_horizon_us(),
            )
            if label is not None else None
        )
        require_localized_pose = self.settings.mode == "hardware" or st.map_to_odom is not None
        if require_localized_pose and (start is None or heading is None):
            if st.grid is None or not st.grid.anchored or st.envelope is None:
                raise OperationError("Navigation refused: unanchored_or_stale_map")
            expected_epoch = st.epoch
            return self._submit(
                robot_id,
                "navigate",
                lambda job: self._navigate(
                    job,
                    route=None,
                    initial_heading=0 if heading is None else heading,
                    expected_epoch=expected_epoch,
                    label=label,
                    goal=goal,
                    goal_heading=goal_heading,
                    requested_start=start,
                    requested_heading=heading,
                    camera_grant=camera_grant,
                    memory_grant=memory_grant,
                    session_id=session_id,
                    turn_id=turn_id,
                    target=None,
                    search=None,
                    admitted_query=admitted_query,
                    max_steps=max_steps,
                ),
                turn_current=turn_current,
            )

        chosen_start = (0, 0) if start is None else start
        chosen_heading = 0 if heading is None else heading
        route, target, search = spatial.plan_navigation(
            robot_id,
            start=chosen_start,
            heading=chosen_heading,
            goal=goal,
            label=label,
            goal_heading=goal_heading,
            session_id=session_id,
            turn_id=turn_id,
            query=admitted_query,
            horizon_us=self._navigation_horizon_us(),
        )
        if (
            self.settings.mode == "hardware"
            and search is not None
            and getattr(self, "stationary_capture", None) is None
        ):
            raise OperationError("Navigation refused: camera_stationarity_unproven")
        if route.status != "planned" or route.may_execute is not False or not route.cells:
            raise OperationError(f"Navigation refused: {route.reason}")
        expected_epoch = route.epoch
        if spatial.state(robot_id).epoch != expected_epoch:
            raise OperationError("Navigation refused: spatial map invalidated")
        if not self._directional_clearance_ready(robot_id) and self._route_requires_turn(
            route.cells, initial_heading=chosen_heading, final_heading=route.final_heading,
        ):
            raise OperationError(
                "Navigation refused: guarded WROOM profile prohibits unqualified differential turn"
            )
        return self._submit(
            robot_id,
            "navigate",
            lambda job: self._navigate(
                job,
                route=route,
                initial_heading=chosen_heading,
                expected_epoch=expected_epoch,
                label=label,
                camera_grant=camera_grant,
                memory_grant=memory_grant,
                session_id=session_id,
                turn_id=turn_id,
                target=target,
                search=search,
                admitted_query=admitted_query,
                max_steps=max_steps,
            ),
            turn_current=turn_current,
        )

    async def _navigate(
        self,
        job: Job,
        *,
        route,
        initial_heading: int,
        expected_epoch: int,
        label: str | None = None,
        goal: tuple[int, int] | None = None,
        goal_heading: int | None = None,
        requested_start: tuple[int, int] | None = None,
        requested_heading: int | None = None,
        camera_grant: int | None = None,
        memory_grant: int | None = None,
        session_id: str = "operator-session",
        turn_id: str = "operator-turn",
        target: ObjectTarget | None = None,
        search: ObjectSearchResult | None = None,
        admitted_query=None,
        max_steps: int | None = None,
    ) -> dict:
        from .object_detector import DEFAULT_FRAME_FRESH_US, DetectorFrame
        from .route_planner import revalidate_route_step
        from .spatial_pose import PoseError

        spatial = getattr(self, "spatial", None)
        if spatial is None:
            raise OperationError("Spatial runtime unavailable")
        head = self.heads[job.robot_id]
        robot = self.robot(job.robot_id)
        turn_sign = robot.dock_turn_sign if robot.dock_turn_sign in (-1, 1) else 1
        forward_sign = robot.dock_forward_sign if robot.dock_forward_sign in (-1, 1) else 1
        step_vectors = self._STEP_VECTORS
        cur_heading = initial_heading
        measured_sim = self.settings.mode == "simulation" and self.settings.virtual_interactive
        receipt = None

        async def _observe_live_pose():
            pose_reader = getattr(head, "pose_status", None)
            if callable(pose_reader):
                req_start = time.monotonic()
                try:
                    pose_payload = await _bounded_head_reply(
                        pose_reader(),
                        seconds=1.0,
                        timeout_message="Spatial navigation pose status timeout",
                    )
                except Exception as exc:
                    if spatial.state(job.robot_id).epoch != expected_epoch:
                        raise OperationError(
                            "Navigation halted: spatial map invalidated during pose read"
                        ) from exc
                    spatial.invalidate_robot(job.robot_id, reason="pose_transport_lost")
                    raise
                # A replaced map cannot inherit a pending pose request.
                if spatial.state(job.robot_id).epoch != expected_epoch:
                    raise OperationError(
                        "Navigation halted: spatial map invalidated during pose read"
                    )
                return spatial.observe_pose(
                    job.robot_id,
                    pose_payload,
                    received_at=time.monotonic(),
                    request_started_at=req_start,
                    source_fence=getattr(head, "pose_fence", None),
                )
            if self.settings.mode == "hardware":
                spatial.invalidate_robot(job.robot_id, reason="pose_transport_lost")
                raise OperationError("Navigation halted: live pose unavailable")
            return None

        if route is None:
            try:
                self._require_camera_motion_grant(camera_grant)
            except OperationError:
                spatial.invalidate_robot(job.robot_id, reason="camera_consent_revoked")
                raise
            if label is not None and self.settings.mode == "hardware" and (
                memory_grant is None or not self.settings.voice_memory_tools_enabled
                or self.settings.voice_memory_consent_generation != memory_grant
            ):
                raise OperationError("Navigation halted: memory consent changed")
            if self.dock_inhibited(job.robot_id):
                raise OperationError("Navigation halted: robot seated or powered on dock")
            st_init = spatial.state(job.robot_id)
            if (st_init.epoch != expected_epoch or st_init.grid is None
                    or not st_init.grid.anchored or st_init.envelope is None
                    or st_init.map_to_odom is None):
                raise OperationError("Navigation halted: spatial map invalidated")
            receipt = await _observe_live_pose()
            if receipt is None:
                spatial.invalidate_robot(job.robot_id, reason="pose_transport_lost")
                raise OperationError("Navigation halted: live pose unavailable")
            try:
                observed_cell, observed_heading = spatial.localized_pose_cell_heading(
                    job.robot_id, receipt,
                )
            except PoseError as exc:
                spatial.invalidate_robot(job.robot_id, reason="pose_odometry_divergence")
                raise OperationError(f"Navigation halted: {exc}") from exc
            if (requested_start is not None and observed_cell != requested_start) or (
                requested_heading is not None and observed_heading != requested_heading
            ):
                spatial.invalidate_robot(job.robot_id, reason="pose_odometry_divergence")
                raise OperationError(
                    "Navigation halted: requested start diverges from localized pose"
                )
            route, target, search = await spatial.plan_navigation_async(
                job.robot_id,
                start=observed_cell,
                heading=observed_heading,
                goal=goal,
                label=label,
                goal_heading=goal_heading,
                session_id=session_id,
                turn_id=turn_id,
                query=admitted_query,
                horizon_us=self._navigation_horizon_us(),
                extra_current=lambda: (
                    self.voice_blocks_motion() is None
                    and not self.dock_inhibited(job.robot_id)
                    and spatial.state(job.robot_id).epoch == expected_epoch
                ),
            )
            if (
                self.settings.mode == "hardware"
                and search is not None
                and getattr(self, "stationary_capture", None) is None
            ):
                raise OperationError("Navigation refused: camera_stationarity_unproven")
            if route.status != "planned" or route.may_execute is not False or not route.cells:
                raise OperationError(f"Navigation halted: {route.reason}")
            if route.epoch != expected_epoch:
                raise OperationError("Navigation halted: spatial map invalidated during planning")
            cur_heading = observed_heading
            if not self._directional_clearance_ready(job.robot_id) and self._route_requires_turn(
                route.cells, initial_heading=cur_heading, final_heading=route.final_heading,
            ):
                raise OperationError(
                    (
                        "Navigation halted: guarded WROOM profile prohibits "
                        "unqualified differential turn"
                    ),
                )

        def _check_step_authority(start_cell: tuple[int, int], goal_cell: tuple[int, int]):
            self._require_navigation_qualification(job.robot_id)
            try:
                self._require_camera_motion_grant(camera_grant)
            except OperationError:
                spatial.invalidate_robot(job.robot_id, reason="camera_consent_revoked")
                raise
            if label is not None and self.settings.mode == "hardware" and (
                memory_grant is None or not self.settings.voice_memory_tools_enabled
                or self.settings.voice_memory_consent_generation != memory_grant
            ):
                raise OperationError("Navigation halted: memory consent changed")
            if self.dock_inhibited(job.robot_id):
                raise OperationError("Navigation halted: robot seated or powered on dock")
            st = spatial.state(job.robot_id)
            if (st.epoch != expected_epoch or st.grid is None or not st.grid.anchored
                    or st.envelope is None):
                reason = st.invalidated_reason or "epoch_changed"
                raise OperationError(f"Navigation halted: spatial map invalidated ({reason})")
            if self.settings.mode == "hardware":
                media = self.multimodal
                # Reuse the authenticated MJPEG owner; a cached JPEG after
                # disconnect or from another camera boot is not current evidence.
                if (media is None or not media.stream_owns_camera(job.robot_id)
                        or not media.status(job.robot_id)["camera_stream_connected"]
                        or not any(
                            frame.source == "proactive"
                            and frame.source_identity is not None
                            and frame.source_identity[0] == st.camera_boot
                            and 0 <= time.monotonic() - frame.received_at <= 1.0
                            for frame in media.hub.frames.get(job.robot_id, ())
                        )):
                    spatial.invalidate_robot(job.robot_id, reason="camera_lost")
                    raise OperationError("Navigation halted: live anchored camera unavailable")
            now_us = spatial.now_us()
            if not revalidate_route_step(
                st.grid.to_route_snapshot(now_us=now_us), route, st.envelope,
                start=start_cell, heading=cur_heading, goal=goal_cell,
                now_us=now_us, clock_us=spatial.now_us,
            ):
                raise OperationError("Navigation halted: route clearance or validity lost")

        def _check_dispatch(start_cell, goal_cell):
            _check_step_authority(start_cell, goal_cell)
            st = spatial.state(job.robot_id)
            if (measured_sim or self.settings.mode == "hardware") and (
                receipt is None or st.pose_fence.current(time.monotonic()) is not receipt
            ):
                spatial.invalidate_robot(job.robot_id, reason="pose_receipt_expired")
                raise OperationError("Navigation halted: pose receipt expired")
            if self.voice_blocks_motion() is not None:
                raise OperationError("Navigation halted: voice preempted motion")

        async def _verify_step_authority(start_cell: tuple[int, int],
                                         goal_cell: tuple[int, int]) -> None:
            nonlocal receipt
            _check_step_authority(start_cell, goal_cell)
            if not measured_sim or receipt is None:
                receipt = await _observe_live_pose()
            st_pose = spatial.state(job.robot_id)
            if measured_sim or self.settings.mode == "hardware" or st_pose.map_to_odom is not None:
                if receipt is None:
                    spatial.invalidate_robot(job.robot_id, reason="pose_transport_lost")
                    raise OperationError("Navigation halted: live pose unavailable")
                try:
                    spatial.verify_pose_matches_route_state(
                        job.robot_id,
                        receipt,
                        expected_cell=start_cell,
                        expected_heading=cur_heading,
                    )
                except PoseError as exc:
                    raise OperationError(f"Navigation halted: {exc}") from exc
            # Pose IO can yield to sensor updates, STOP and consent revocation.
            # Refresh local health and then recheck the full inflated edge
            # synchronously immediately before the caller dispatches a pulse.
            await self._health_for_job(
                job, require_front_clearance=start_cell != goal_cell,
            )
            _check_dispatch(start_cell, goal_cell)

        async def _move_edge(command, start, end, *, turn_to=None):
            from .spatial_frames import odom_base_transform, wrap_yaw_rad
            from .spatial_grid import CELL_MM

            nonlocal receipt

            def dispatch():
                _check_dispatch(start, end)

            if not measured_sim:
                await self._motion_command(job, command, dispatch_check=dispatch)
                await asyncio.sleep(0.05)
                await _bounded_pulse_stop(head, job.robot_id)
                return

            # Pose rounds to mm and mrad. Allow equal samples during ramp-up.
            last_progress = receipt.sample_us
            while True:
                await self._motion_command(job, command, dispatch_check=dispatch)
                await asyncio.sleep(0.05)
                before = receipt
                receipt = await _observe_live_pose()
                await self._health_for_job(job, require_front_clearance=True)
                dispatch()
                if receipt.sample_us - before.sample_us >= 150_000:
                    raise OperationError("Navigation halted: missed virtual drive renewal")
                state = spatial.state(job.robot_id)
                transform = state.map_to_odom
                if transform is None:
                    raise OperationError("Navigation halted: localization lost")
                old = transform.compose(odom_base_transform(before))
                new = transform.compose(odom_base_transform(receipt))
                cell = state.grid.cell_at_mm(new.x_mm, new.y_mm)
                if turn_to is not None:
                    target = turn_to * math.pi / 2
                    remaining = abs(wrap_yaw_rad(target - new.yaw_rad))
                    progress = abs(wrap_yaw_rad(target - old.yaw_rad)) - remaining
                    if cell != start:
                        break
                    arrived = remaining <= 0.025
                else:
                    dx, dy = end[0] - start[0], end[1] - start[1]
                    progress = dx * (new.x_mm - old.x_mm) + dy * (new.y_mm - old.y_mm)
                    drift = wrap_yaw_rad(new.yaw_rad - cur_heading * math.pi / 2)
                    if cell not in (start, end) or abs(drift) > math.pi / 6:
                        break
                    cx, cy = (end[0] + 0.5) * CELL_MM, (end[1] + 0.5) * CELL_MM
                    offset = dx * (new.x_mm - cx) + dy * (new.y_mm - cy)
                    margin = max(1, state.envelope.localization_error_mm)
                    arrived = cell == end and abs(offset) <= CELL_MM / 2 - margin
                    if offset > 0 and not arrived:
                        break
                if progress < 0 or receipt.sample_us - last_progress > 800_000:
                    break
                if progress > 0:
                    last_progress = receipt.sample_us
                if arrived:
                    await _bounded_pulse_stop(head, job.robot_id)
                    return
            spatial.invalidate_robot(job.robot_id, reason="pose_odometry_divergence")
            raise OperationError("Navigation halted: no verified progress along the route")

        def _pulse(left: int, right: int) -> str:
            speed, duration = (40, 200) if measured_sim else (20, 100)
            return f"drive {speed * left} {speed * right} {duration}"

        def _turn_once(target_heading: int) -> str:
            if not self._directional_clearance_ready(job.robot_id):
                raise OperationError(
                    (
                        "Navigation halted: guarded WROOM profile prohibits "
                        "unqualified differential turn"
                    ),
                )
            delta = (target_heading - cur_heading) % 4
            if delta == 1:
                direction = turn_sign
            elif delta == 3:
                direction = -turn_sign
            else:
                raise OperationError("Navigation refused uncalibrated 180-degree spin")
            return _pulse(direction, -direction)

        try:
            if len(route.cells) <= 1 and (
                route.final_heading is None or route.final_heading == cur_heading
            ):
                await self._health_for_job(job, require_front_clearance=False)
                await _verify_step_authority(route.cells[0], route.cells[0])
            else:
                prev_cell = route.cells[0]
                steps_taken = 0
                for next_cell in route.cells[1:]:
                    await self._health_for_job(job, require_front_clearance=True)
                    voice_block = self.voice_blocks_motion()
                    if voice_block is not None:
                        return {
                            "status": "stopped_for_voice",
                            "reason": voice_block,
                            "arrived": False,
                            "motor_authorized": False,
                            "charging_authorized": False,
                            "physical_acceptance_pass": False,
                        }
                    await _verify_step_authority(prev_cell, next_cell)
                    dx = next_cell[0] - prev_cell[0]
                    dy = next_cell[1] - prev_cell[1]
                    desired_heading = step_vectors.get((dx, dy))
                    if desired_heading is None:
                        raise OperationError("Navigation halted: non-adjacent route cell")
                    if desired_heading != cur_heading:
                        cmd = _turn_once(desired_heading)
                        await _move_edge(cmd, prev_cell, next_cell, turn_to=desired_heading)
                        cur_heading = desired_heading
                        await self._health_for_job(
                            job, require_front_clearance=True
                        )
                        if self.voice_blocks_motion() is not None:
                            return {
                                "status": "stopped_for_voice",
                                "reason": "voice_barge_in",
                                "arrived": False,
                                "motor_authorized": False,
                                "charging_authorized": False,
                                "physical_acceptance_pass": False,
                            }
                        await _verify_step_authority(prev_cell, next_cell)
                    await _move_edge(
                        _pulse(forward_sign, forward_sign), prev_cell, next_cell,
                    )
                    job.events.append(f"nav step {next_cell} heading={cur_heading}")
                    prev_cell = next_cell
                    steps_taken += 1
                    if (
                        max_steps is not None
                        and steps_taken >= max_steps
                        and prev_cell != route.cells[-1]
                    ):
                        await _verify_step_authority(prev_cell, prev_cell)
                        return {
                            "status": "step_budget_reached",
                            "arrived": False,
                            "steps_taken": steps_taken,
                            "max_steps": max_steps,
                            "final_cell": prev_cell,
                            "final_heading": cur_heading,
                            "motor_authorized": False,
                            "charging_authorized": False,
                            "physical_acceptance_pass": False,
                        }

                if route.final_heading is not None and route.final_heading != cur_heading:
                    raise OperationError("Navigation halted: unplanned final turn")

            if len(route.cells) > 1 and (
                self.settings.mode == "hardware"
                or spatial.state(job.robot_id).map_to_odom is not None
            ):
                await _verify_step_authority(route.cells[-1], route.cells[-1])
            _check_step_authority(route.cells[-1], route.cells[-1])
            if label is None:
                return {
                    "status": "waypoint_reached",
                    "arrived": True,
                    "final_cell": route.cells[-1],
                    "final_heading": cur_heading,
                    "motor_authorized": False,
                    "charging_authorized": False,
                    "physical_acceptance_pass": False,
                }

            def target_result(status: str, reason: str) -> dict:
                return summarize_search_observation(
                    label=label, final_cell=route.cells[-1], target=target,
                    search=search, observation_status=status, reason=reason,
                )

            await self._health_for_job(job)
            _check_step_authority(route.cells[-1], route.cells[-1])
            if self.voice_blocks_motion() is not None:
                return target_result("rejected", "voice_barge_in")

            bracket = None
            if self.settings.mode == "hardware":
                provider = getattr(self, "stationary_capture", None)
                if provider is None:
                    return target_result("rejected", "camera_capture_clock_unmapped")
                try:
                    capture = await provider(job.robot_id, route.session_id, route.turn_id)
                except BracketError:
                    return target_result("rejected", "camera_stationarity_unproven")
                _check_step_authority(route.cells[-1], route.cells[-1])
                if capture is None:
                    return target_result("rejected", "camera_stationarity_unproven")
                frame, bracket = capture.frame, capture.bracket
            else:
                try:
                    jpeg = await _bounded_head_reply(
                        head.snapshot(), seconds=2.0,
                        timeout_message="Navigation verification snapshot timeout",
                    )
                except (HeadError, OSError, TimeoutError):
                    _check_step_authority(route.cells[-1], route.cells[-1])
                    return target_result("rejected", "camera_unavailable")
                _check_step_authority(route.cells[-1], route.cells[-1])
                if not isinstance(jpeg, bytes):
                    return target_result("rejected", "invalid_camera_jpeg")
                st = spatial.state(job.robot_id)
                now_us = spatial.now_us()
                frame_seq = 1 + max((
                    item.frame_seq for item in st.observations
                    if item.camera_boot == st.camera_boot
                    and item.host_boot_id == spatial.host_boot_id
                    and item.camera_grant == self.settings.camera_consent_generation
                    and type(item.frame_seq) is int
                ), default=0)
                if not 1 <= frame_seq <= 0xFFFFFFFF:
                    return target_result("rejected", "simulation_frame_sequence_exhausted")
                frame = DetectorFrame(
                    robot_id=job.robot_id,
                    session_id=route.session_id,
                    turn_id=route.turn_id,
                    origin_id=st.origin_id,
                    epoch=st.epoch,
                    anchor_id=st.anchor_id,
                    calibration_id=st.calibration_id,
                    camera_boot=st.camera_boot,
                    host_boot_id=spatial.host_boot_id,
                    camera_grant=self.settings.camera_consent_generation,
                    frame_seq=frame_seq,
                    captured_us=now_us,
                    received_us=now_us,
                    seen_at_wall_s=time.time(),
                    jpeg=jpeg,
                )
            receipt = await spatial.confirm_target_frame(
                self.vision,
                frame,
                label=label,
                session_id=route.session_id,
                turn_id=route.turn_id,
                model_qualified=True,
                stationary_bracket=bracket,
                query=admitted_query,
                safety_clear=lambda: (
                    spatial.state(job.robot_id).epoch == expected_epoch
                    and not self.dock_inhibited(job.robot_id)
                    and self.voice_blocks_motion() is None
                ),
                request_is_current=lambda: (
                    not job.id or self.jobs.get(job.id, job).state == "running"
                ),
            )
            await self._health_for_job(job)
            _check_step_authority(route.cells[-1], route.cells[-1])
            if self.voice_blocks_motion() is not None:
                return target_result("rejected", "voice_barge_in")
            current_us = spatial.now_us()
            if (type(current_us) is not int
                    or not 0 <= current_us - frame.captured_us <= DEFAULT_FRAME_FRESH_US):
                return target_result("rejected", "frame_expired")
            if receipt.evidence is not None:
                admitted = spatial.record_object_sighting(
                    job.robot_id, receipt.evidence, stationary_bracket=bracket,
                )
                if (
                    admitted is True
                    and receipt.status == "camera_not_seen"
                    and search is not None
                    and search.status == "viewpoint_proposal"
                    and search.viewpoint_id is not None
                ):
                    spatial.record_viewpoint_inspected(
                        job.robot_id,
                        label=label,
                        session_id=route.session_id,
                        turn_id=route.turn_id,
                        viewpoint_id=search.viewpoint_id,
                        cell=route.cells[-1],
                        heading=cur_heading,
                        expected_epoch=expected_epoch,
                        expected_origin_id=route.origin_id,
                        expected_anchor_id=route.anchor_id,
                        expected_calibration_id=frame.calibration_id,
                        expected_camera_boot=frame.camera_boot,
                        expected_camera_grant=frame.camera_grant,
                    )
            return target_result(receipt.status, receipt.reason)
        except asyncio.CancelledError:
            # A retired route must not invalidate a newer spatial anchor.
            if spatial.state(job.robot_id).epoch == expected_epoch:
                spatial.invalidate_robot(job.robot_id, reason="navigation_cancelled")
            raise
