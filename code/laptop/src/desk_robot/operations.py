"""Shared async operations independent of the motion coordinator."""
from __future__ import annotations

import asyncio
import inspect
import itertools
from time import monotonic
from typing import Awaitable, Callable, TypeVar

from .command_framing import MAX_DRIVE_DURATION_MS, command_ack_matches, expected_ack
from .sensor_event_contract import is_finite_number
from .sleep_clock import continuous_monotonic, validate_elapsed_with_sleep

__all__ = [
    "OperationError",
    "bounded_head_reply",
    "bounded_pulse_stop",
    "dispatch_job_command",
    "require_active_operation",
    "require_command_receipt",
]

_T = TypeVar("_T")
_REQUEST_COUNTER = itertools.count(1)


def _next_request_id() -> str:
    return f"cmd-{next(_REQUEST_COUNTER)}"


def require_active_operation(state: str) -> None:
    """Reject a revoked job even if an adapter swallowed cancellation."""
    task = asyncio.current_task()
    if state != "running" or (task is not None and task.cancelling()):
        raise asyncio.CancelledError


async def dispatch_job_command(
    head, command: str, check: Callable[[], None], *, robot_id: str,
    dispatch_check: Callable[[], None] | None = None,
) -> dict:
    """Recheck authority and require a matching command receipt from every adapter."""
    expected = expected_ack(command)
    # A queued drive must not gain a fresh body pulse after host scheduling stalls.
    # The WROOM independently enforces the duration of commands it receives.
    start_mono = monotonic() if command.startswith("drive ") else None
    start_cont = continuous_monotonic() if command.startswith("drive ") else None
    max_wait_s = MAX_DRIVE_DURATION_MS / 1000

    def at_dispatch() -> None:
        check()
        if dispatch_check is not None:
            dispatch_check()
        if start_mono is not None:
            elapsed, err = validate_elapsed_with_sleep(
                start_mono, start_cont,
                now_monotonic=monotonic(),
                now_continuous=continuous_monotonic(),
            )
            if err is not None or elapsed is None or elapsed >= max_wait_s:
                raise OperationError("Drive dispatch expired before transport send")

    check()
    req_id = _next_request_id()
    cmd_kwargs: dict = {}
    if getattr(head, "supports_dispatch_check", False):
        cmd_kwargs["dispatch_check"] = at_dispatch
    else:
        # Legacy adapters expose no queue boundary; check before handing off.
        at_dispatch()
    require_req_id = bool(getattr(head, "supports_request_id", False))
    if require_req_id:
        cmd_kwargs["request_id"] = req_id
    reply = await head.command(command, **cmd_kwargs)
    check()
    return _require_command_receipt(
        reply, robot_id, expected,
        expected_request_id=req_id,
        require_request_id=require_req_id,
    )


def _require_command_receipt(
    reply: dict, robot_id: str, expected: str, *,
    expected_request_id: str | None = None,
    require_request_id: bool = False,
) -> dict:
    if type(reply) is not dict or not command_ack_matches(reply, robot_id, expected):
        raise OperationError(f"Unmatched or failed command ACK: {expected}; movement not retried")
    if require_request_id:
        got_id = reply.get("request_id")
        if type(got_id) is not str or got_id != expected_request_id:
            raise OperationError(
                f"Stale or uncorrelated command ACK request_id: {expected}; movement not retried"
            )
    elif "request_id" in reply and expected_request_id is not None:
        got_id = reply.get("request_id")
        if type(got_id) is not str or got_id != expected_request_id:
            raise OperationError(
                f"Stale or uncorrelated command ACK request_id: {expected}; movement not retried"
            )
    # Only the wire acknowledgement is established; adapter extras are not evidence.
    return {"ok": True, "robot_id": robot_id, "reply": expected}


async def _bounded_head_reply(
    coro: Awaitable[_T],
    *,
    seconds: float,
    timeout_message: str,
    validity_check: Callable[[], None] | None = None,
) -> _T:
    """Bound even adapters that suppress task cancellation; ignore late replies."""
    # Callers may already own a cancellable snapshot task for VAD preemption.
    task = coro if isinstance(coro, asyncio.Future) else None
    try:
        if not is_finite_number(seconds) or seconds <= 0:
            raise TimeoutError(timeout_message)
        start_mono = monotonic()
        start_cont = continuous_monotonic()
        task = asyncio.ensure_future(coro)
        done, _ = await asyncio.wait({task}, timeout=seconds)
        if not done:
            raise TimeoutError(timeout_message)
        # An independently cancelled child may suppress CancelledError and
        # return a plausible receipt (or translate it to another exception).
        # Reject that child's outcome, not the parent's cancellation count:
        # terminal STOP cleanup may run inside a cancelling parent.
        if isinstance(task, asyncio.Task) and task.cancelling():
            raise asyncio.CancelledError
        # wait() may report a completed child after its timer or a Mac sleep.
        # Only publish outcomes while both deadline clocks remain live.
        elapsed, err = validate_elapsed_with_sleep(
            start_mono, start_cont,
            now_monotonic=monotonic(),
            now_continuous=continuous_monotonic(),
        )
        if err is not None or elapsed is None or elapsed >= seconds:
            raise TimeoutError(timeout_message)
        if validity_check is not None:
            validity_check()
        return await task
    finally:
        if task is None:
            # An invalid deadline must not schedule a fresh coroutine.
            if inspect.iscoroutine(coro):
                coro.close()
        else:
            if not task.done():
                task.cancel()
            # Observe late failures without replacing cancellation or timeout.
            if task.done():
                if not task.cancelled():
                    task.exception()
            else:
                task.add_done_callback(
                    lambda done: None if done.cancelled() else done.exception()
                )


async def _bounded_pulse_stop(head, robot_id: str) -> dict:
    """Require an exact STOP receipt before another supervised pulse."""
    req_id = _next_request_id()
    require_req_id = bool(getattr(head, "supports_request_id", False))
    coro = head.command("stop", request_id=req_id) if require_req_id else head.command("stop")
    receipt = await _bounded_head_reply(
        coro, seconds=1.0,
        timeout_message="WROOM pulse STOP transport acknowledgement unconfirmed",
    )
    return _require_command_receipt(
        receipt, robot_id, expected_ack("stop"),
        expected_request_id=req_id,
        require_request_id=require_req_id,
    )


class OperationError(RuntimeError):
    pass


# Shared subsystem boundary; retain existing private names for legacy callers.
bounded_head_reply = _bounded_head_reply
bounded_pulse_stop = _bounded_pulse_stop
require_command_receipt = _require_command_receipt
