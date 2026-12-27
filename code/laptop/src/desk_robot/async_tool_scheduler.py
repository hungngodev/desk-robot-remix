"""Scoped async read-only tool scheduler and observation plan validation.

Separates tool execution lifecycle from grounded speech delivery while keeping
P0 physical safety and P1 human voice interruptions non-preemptible.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from .json_strict import is_nonnegative_finite_number as _valid_monotonic

ToolExecutionState = Literal[
    "queued", "running", "succeeded", "failed", "cancelled", "timed_out"
]
DeliveryPolicy = Literal["SILENT", "WHEN_IDLE", "INTERRUPT"]

READONLY_ROUTE_ORDER = (
    "look",
    "status",
    "power-status",
    "aux-status",
    "latest-pickup",
    "interaction-context",
    "voice-context",
)
_ALLOWED_READONLY_ROUTES = frozenset(READONLY_ROUTE_ORDER)
CONSENT_GATED_READONLY_ROUTES = frozenset({"look", "voice-context"})


@dataclass(frozen=True)
class AsyncToolLease:
    """Immutable turn, consent, deadline and delivery lease for one tool call."""

    tool_call_id: str
    route: str
    robot_id: str
    connection_id: str
    turn_gen: int
    consent_epoch: int
    delivery_policy: DeliveryPolicy
    created_at: float
    deadline_at: float
    coordinator_owned: bool = False


@dataclass(frozen=True)
class ProgressAckPolicy:
    """Context-sensitive acknowledgement and bounded progress updates (no timer spam)."""

    ack_delay_s: float = 0.85
    progress_delay_s: float = 5.0
    max_progress_updates: int = 1

    def should_emit_ack(
        self,
        *,
        now: float,
        lease: AsyncToolLease,
        human_speaking: bool,
        quiet: bool,
        consent_valid: bool,
        completed: bool,
        already_acked: bool,
    ) -> bool:
        if (
            not _valid_monotonic(now)
            or human_speaking
            or quiet
            or not consent_valid
            or completed
            or already_acked
            or now > lease.deadline_at
        ):
            return False
        return now - lease.created_at >= self.ack_delay_s

    def should_emit_progress(
        self,
        *,
        now: float,
        lease: AsyncToolLease,
        stage_changed: bool,
        updates_sent: int,
        human_speaking: bool,
        quiet: bool,
        consent_valid: bool,
        completed: bool,
    ) -> bool:
        if (
            not stage_changed
            or updates_sent >= self.max_progress_updates
            or not _valid_monotonic(now)
            or human_speaking
            or quiet
            or not consent_valid
            or completed
            or now > lease.deadline_at
        ):
            return False
        return now - lease.created_at >= self.progress_delay_s

    @staticmethod
    def heartbeat(lease: AsyncToolLease, stage: str, *, now: float) -> dict[str, object]:
        """Internal telemetry heartbeat; never extends or renews deadline_at."""
        age = max(0.0, now - lease.created_at) if _valid_monotonic(now) else 0.0
        return {
            "tool_call_id": lease.tool_call_id,
            "stage": stage,
            "age_s": round(age, 3),
            "deadline_at": lease.deadline_at,
        }


@dataclass
class _TrackedToolWork:
    lease: AsyncToolLease
    state: ToolExecutionState
    dedup_key: tuple[str, int, str, str]
    task: asyncio.Task[object] | None = None
    execution: asyncio.Task[object] | None = None
    result: object = None
    error: str | None = None
    revoked: bool = False
    cancellation_requested: bool = False
    exited: asyncio.Event = field(default_factory=asyncio.Event)


class AsyncToolScheduler:
    """Bounded per-robot/fleet async tool tracker with real exit observation."""

    MAX_RETAINED_RETIRED = 128

    def __init__(
        self,
        *,
        max_per_robot: int = 3,
        max_fleet: int = 6,
        active_fleet: set[AsyncToolScheduler] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_per_robot < 1 or max_fleet < max_per_robot:
            raise ValueError("Invalid async tool concurrency bounds")
        self.max_per_robot = max_per_robot
        self.max_fleet = max_fleet
        self._clock = clock
        # Share capacity on one event loop, not call IDs, results or cancellation.
        self._active_fleet = active_fleet if active_fleet is not None else set()
        self._active: dict[str, _TrackedToolWork] = {}
        self._retired: dict[str, _TrackedToolWork] = {}
        self._revoked_keys: dict[tuple, None] = {}
        self._revoked_consent: dict[tuple[str, str], int] = {}
        self._sealed = False

    def seal(self) -> None:
        """Stop admission while the current owners release their work."""
        self._sealed = True

    async def drain(self) -> None:
        """Observe runner termination without passing cancellation to the tools."""
        tasks = {item.task for item in self._active.values() if item.task is not None}
        if tasks:
            await asyncio.wait(tasks)

    def _remove_active(self, tool_id: str) -> None:
        del self._active[tool_id]
        if not self._active:
            self._active_fleet.discard(self)

    def _reconcile_terminal(self, item: _TrackedToolWork) -> None:
        tool_id = item.lease.tool_call_id
        task = item.task
        if self._active.get(tool_id) is not item or task is None or not task.done():
            return
        if task.cancelled():
            item.state = "cancelled"
        elif (failure := task.exception()) is not None:
            item.state = "failed"
            item.error = type(failure).__name__
        self._remove_active(tool_id)
        # History retains the outcome, not ended tasks and their traceback frames.
        item.task = item.execution = None
        self._retired[tool_id] = item
        if len(self._retired) > self.MAX_RETAINED_RETIRED:
            del self._retired[next(iter(self._retired))]
        item.exited.set()

    def _find(self, tool_call_id: str) -> _TrackedToolWork | None:
        return self._active.get(tool_call_id) or self._retired.get(tool_call_id)

    @staticmethod
    def _request_cancellation(item: _TrackedToolWork) -> bool:
        task = item.execution if item.execution is not None else item.task
        if task is None or task.done() or item.cancellation_requested:
            return False
        item.cancellation_requested = True
        task.cancel()
        return True

    def _revoke(self, item: _TrackedToolWork) -> bool:
        item.revoked = True
        item.result = None
        self._revoked_keys[item.dedup_key] = None
        if len(self._revoked_keys) > self.MAX_RETAINED_RETIRED:
            del self._revoked_keys[next(iter(self._revoked_keys))]
        return self._request_cancellation(item)

    def admit(
        self,
        lease: AsyncToolLease,
        factory: Callable[[], Coroutine[Any, Any, object]],
        *,
        request_signature: str | None = None,
        now: float | None = None,
    ) -> str:
        """Admit a bounded turn-scoped read or coordinator tool work item."""
        if self._sealed:
            raise RuntimeError("Async tool scheduler is sealed")
        check_now = self._clock() if now is None else now
        if (
            not isinstance(lease.tool_call_id, str)
            or not lease.tool_call_id
            or lease.route not in _ALLOWED_READONLY_ROUTES
            or not lease.robot_id
            or not lease.connection_id
            or lease.turn_gen < 0
            or lease.consent_epoch < 0
            or not _valid_monotonic(lease.created_at)
            or not _valid_monotonic(lease.deadline_at)
            or not _valid_monotonic(check_now)
            or lease.deadline_at <= check_now
        ):
            raise ValueError("Invalid async tool lease")

        sig = request_signature or lease.tool_call_id
        dedup_key = (
            lease.robot_id,
            lease.connection_id,
            lease.consent_epoch,
            lease.turn_gen,
            lease.route,
            sig,
        )
        scope = (lease.robot_id, lease.connection_id)
        if dedup_key in self._revoked_keys:
            raise RuntimeError("Async tool lease turn was revoked")
        if lease.consent_epoch < self._revoked_consent.get(scope, 0):
            raise RuntimeError("Async tool lease consent epoch was revoked")
        for owner in tuple(self._active_fleet):
            for existing in tuple(owner._active.values()):
                owner._reconcile_terminal(existing)
        if self._find(lease.tool_call_id) is not None:
            return lease.tool_call_id
        for existing_id, existing in self._active.items():
            if existing.dedup_key == dedup_key:
                return existing_id

        active = [item for owner in self._active_fleet for item in owner._active.values()]
        robot_active = sum(item.lease.robot_id == lease.robot_id for item in active)
        if robot_active >= self.max_per_robot or len(active) >= self.max_fleet:
            raise RuntimeError("Async tool scheduler capacity reached")

        item = _TrackedToolWork(lease=lease, state="queued", dedup_key=dedup_key)
        self._active[lease.tool_call_id] = item
        self._active_fleet.add(self)

        async def _runner() -> None:
            item.state = "running"
            if item.revoked:
                item.state = "cancelled"
                return
            remaining = lease.deadline_at - self._clock()
            if remaining <= 0:
                item.state = "timed_out"
                item.error = "deadline_exceeded"
                return
            execution = asyncio.create_task(factory())
            item.execution = execution
            try:
                result = await asyncio.wait_for(
                    asyncio.shield(execution), timeout=remaining,
                )
            except asyncio.TimeoutError:
                self._request_cancellation(item)
                await asyncio.gather(execution, return_exceptions=True)
                item.state = "timed_out"
                item.error = "deadline_exceeded"
            except asyncio.CancelledError:
                self._request_cancellation(item)
                await asyncio.gather(execution, return_exceptions=True)
                item.state = "cancelled"
                raise
            except Exception as exc:
                item.state = "failed"
                item.error = type(exc).__name__
            else:
                if item.revoked:
                    item.state = "cancelled"
                else:
                    item.result = result
                    item.state = "succeeded"

        runner = _runner()
        try:
            task = asyncio.create_task(runner)
        except BaseException:
            runner.close()
            self._remove_active(lease.tool_call_id)
            raise
        item.task = task

        task.add_done_callback(lambda _done: self._reconcile_terminal(item))
        return lease.tool_call_id

    def state(self, tool_call_id: str) -> ToolExecutionState | None:
        item = self._find(tool_call_id)
        if item is not None:
            self._reconcile_terminal(item)
        return item.state if item is not None else None

    def result(self, tool_call_id: str) -> object | None:
        item = self._find(tool_call_id)
        if item is None or item.revoked or item.state != "succeeded":
            return None
        return item.result

    def cancel_call(self, tool_call_id: str) -> bool:
        """Cancel and revoke one admitted tool call lease by ID."""
        item = self._find(tool_call_id)
        return self._revoke(item) if item is not None else False

    def cancel_turn(
        self,
        robot_id: str,
        *,
        older_than_or_equal_turn: int,
        include_coordinator_jobs: bool = False,
    ) -> list[str]:
        """Cancel turn-scoped work; coordinator jobs survive unless requested."""
        cancelled: list[str] = []
        for item in (*self._active.values(), *self._retired.values()):
            if (
                item.lease.robot_id == robot_id
                and item.lease.turn_gen <= older_than_or_equal_turn
                and (include_coordinator_jobs or not item.lease.coordinator_owned)
            ):
                if self._revoke(item):
                    cancelled.append(item.lease.tool_call_id)
        return cancelled

    def p0_preempt_robot(self, robot_id: str) -> list[str]:
        """Immediately cancel and revoke optional turn reads on P0 safety preemption."""
        cancelled: list[str] = []
        failures = getattr(self, "preemption_failures", None)
        if failures is None:
            failures = {}
            self.preemption_failures = failures
        for item in (*self._active.values(), *self._retired.values()):
            if item.lease.robot_id == robot_id and not item.lease.coordinator_owned:
                scope = (item.lease.robot_id, item.lease.connection_id)
                prev_c = self._revoked_consent.get(scope, 0)
                if item.lease.consent_epoch > prev_c:
                    self._revoked_consent[scope] = item.lease.consent_epoch
                try:
                    if self._revoke(item):
                        cancelled.append(item.lease.tool_call_id)
                except Exception as exc:
                    prev = failures.get(robot_id, {"count": 0})
                    failures[robot_id] = {
                        "count": prev["count"] + 1,
                        "last_error_class": type(exc).__name__,
                    }
        return cancelled

    async def await_retired(self, tool_call_id: str, *, timeout: float = 1.0) -> bool:
        """Observe actual task exit rather than treating cancel() as termination."""
        item = self._find(tool_call_id)
        if item is None:
            return True
        self._reconcile_terminal(item)
        if item.exited.is_set():
            return True
        try:
            await asyncio.wait_for(item.exited.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            return False
        return item.exited.is_set()

    def can_publish_context(
        self,
        tool_call_id: str,
        *,
        now: float,
        current_turn_gen: int,
        current_connection_id: str,
        current_consent_epoch: int,
    ) -> bool:
        item = self._find(tool_call_id)
        if item is None or item.revoked or item.state != "succeeded" or not _valid_monotonic(now):
            return False
        lease = item.lease
        return (
            now <= lease.deadline_at
            and lease.turn_gen == current_turn_gen
            and lease.connection_id == current_connection_id
            and lease.consent_epoch == current_consent_epoch
        )

    def can_speak_result(
        self,
        tool_call_id: str,
        *,
        now: float,
        current_turn_gen: int,
        current_connection_id: str,
        current_consent_epoch: int,
        human_speaking: bool,
        floor_idle: bool,
        safety_stop_active: bool,
    ) -> bool:
        """Delivery gate: SILENT never speaks, INTERRUPT never overrides P0 or VAD."""
        if human_speaking or safety_stop_active:
            return False
        if not self.can_publish_context(
            tool_call_id,
            now=now,
            current_turn_gen=current_turn_gen,
            current_connection_id=current_connection_id,
            current_consent_epoch=current_consent_epoch,
        ):
            return False
        item = self._find(tool_call_id)
        assert item is not None
        lease = item.lease
        if lease.delivery_policy == "SILENT":
            return False
        if lease.delivery_policy == "WHEN_IDLE":
            return floor_idle
        return True


@dataclass(frozen=True)
class ValidatedObservationPlan:
    """Strictly validated read-only observation selection with capacity telemetry."""

    routes: tuple[str, ...]
    capacity_exceeded: bool
    rejected_routes: tuple[str, ...]
    deduped_routes: tuple[str, ...]
    unavailable_requested_routes: tuple[str, ...]


def validate_readonly_observation_plan(
    choices: object,
    *,
    recall_only: bool,
    intents: Mapping[str, bool],
    camera_enabled: bool,
    memory_allowed: bool,
    max_routes: int = 3,
) -> ValidatedObservationPlan:
    """Filter untrusted planner route proposals against explicit turn grants."""
    if type(max_routes) is not int or not 1 <= max_routes <= 8:
        raise ValueError("Invalid observation plan max_routes")
    picked: list[str] = []
    rejected: list[str] = []
    deduped: list[str] = []
    unavailable: list[str] = []
    capacity_exceeded = False
    for item in choices[:8] if isinstance(choices, list) else []:
        raw_route = item.get("route") if isinstance(item, dict) else None
        route = raw_route
        if route == "status" and intents.get("power-status") and not intents.get("status"):
            route = "power-status"
        if not isinstance(route, str) or route not in _ALLOWED_READONLY_ROUTES:
            if isinstance(raw_route, str):
                rejected.append(raw_route)
            continue
        if route in picked:
            deduped.append(route)
            continue
        if not intents.get(route, False):
            rejected.append(route)
            continue
        if recall_only and route != "voice-context":
            rejected.append(route)
            continue
        if (route == "look" and not camera_enabled) or (
            route == "voice-context" and not memory_allowed
        ):
            assert route in CONSENT_GATED_READONLY_ROUTES
            rejected.append(route)
            if route not in unavailable:
                unavailable.append(route)
            continue
        if len(picked) >= max_routes:
            capacity_exceeded = True
            continue
        picked.append(route)
    eligible_count = sum(
        1
        for route, requested in intents.items()
        if requested
        and route in _ALLOWED_READONLY_ROUTES
        and (not recall_only or route == "voice-context")
        and (route != "look" or camera_enabled)
        and (route != "voice-context" or memory_allowed)
    )
    if eligible_count > max_routes:
        capacity_exceeded = True
    return ValidatedObservationPlan(
        routes=tuple(picked),
        capacity_exceeded=capacity_exceeded,
        rejected_routes=tuple(rejected),
        deduped_routes=tuple(deduped),
        unavailable_requested_routes=tuple(unavailable),
    )
