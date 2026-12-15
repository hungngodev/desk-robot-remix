"""Fair, latest-only admission for optional fleet JPEG preprocessing."""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from contextlib import asynccontextmanager
from typing import Any, TypeVar

from .sensor_event_contract import is_finite_number


class FrameAdmissionDropped(RuntimeError):
    """An optional frame lost admission; no native work was submitted."""


def _remaining_frame_budget(received: float, now: float) -> float:
    """Validate native timestamps before subtracting or reserving capacity."""
    if is_finite_number(received) and is_finite_number(now):
        age = now - received
        if 0 <= age < 1.0:
            return 1.0 - age
    raise FrameAdmissionDropped("Camera preprocessing admission invalidated or expired")


class LatestFrameAdmission:
    """One pending ticket per robot; replacement never changes fleet order."""

    def __init__(self) -> None:
        self._pending: dict[str, tuple[object, float]] = {}
        self._changed = asyncio.Event()
        self._closed = False

    def notify(self) -> None:
        """Wake waiters on the owning event loop after native capacity returns."""
        self._changed.set()

    def close(self) -> None:
        self._closed = True
        self.notify()

    async def acquire(
        self, robot_id: str, received: float, *, clock: Callable[[], float],
        reserve: Callable[[], bool], admit: Callable[[], bool],
    ) -> None:
        if self._closed or admit() is not True:
            raise FrameAdmissionDropped("Camera preprocessing admission invalidated or expired")
        if type(robot_id) is not str or not robot_id:
            raise FrameAdmissionDropped("Invalid camera admission identity")
        _remaining_frame_budget(received, clock())
        previous = self._pending.get(robot_id)
        if previous is not None and received <= previous[1]:
            raise FrameAdmissionDropped("Camera preprocessing superseded by newer frame")
        ticket = (object(), received)
        self._pending[robot_id] = ticket
        self.notify()
        try:
            while True:
                if self._pending.get(robot_id) is not ticket:
                    raise FrameAdmissionDropped("Camera preprocessing superseded by newer frame")
                if self._closed or admit() is not True:
                    raise FrameAdmissionDropped(
                        "Camera preprocessing admission invalidated or expired"
                    )
                remaining = _remaining_frame_budget(received, clock())
                if next(iter(self._pending)) == robot_id:
                    reserved = reserve()
                    if reserved is True:
                        return
                    if reserved is not False:
                        raise FrameAdmissionDropped("Invalid camera capacity reservation result")
                self._changed.clear()
                try:
                    async with asyncio.timeout(remaining):
                        await self._changed.wait()
                except TimeoutError as exc:
                    raise FrameAdmissionDropped("Camera preprocessing admission expired") from exc
        finally:
            if self._pending.get(robot_id) is ticket:
                del self._pending[robot_id]
                self.notify()


@asynccontextmanager
async def vision_lock_until(lock: asyncio.Lock, remaining: float):
    """Retire queued JPEG references by their oldest frame's deadline."""
    if not is_finite_number(remaining) or remaining <= 0:
        raise RuntimeError("Camera observation expired while queued")
    try:
        async with asyncio.timeout(remaining):
            await lock.acquire()
    except TimeoutError as exc:
        raise RuntimeError("Camera observation expired while queued") from exc
    try:
        yield
    finally:
        lock.release()


_Result = TypeVar("_Result")


class VisionCallAdmission:
    """One current model call plus at most one cancellation-resistant retiree.

    When camera consent is revoked, any in-flight revoked call holds the sole
    model slot until its local task settles so a regranted query cannot overlap
    pre-revocation inference work. Local cancellation does not prove a remote
    model server terminated computation.
    """

    def __init__(self) -> None:
        # Charge the actual provider until it settles. Its bounded waiter may
        # already own cancellation, including the cleanup after preemption.
        self._tasks: dict[asyncio.Task[Any], asyncio.Task[Any]] = {}
        self._revoked_tasks: set[asyncio.Task[Any]] = set()

    def active(self) -> set[asyncio.Task[Any]]:
        return {task for task in self._tasks if not task.done()}

    def revoke(self) -> set[asyncio.Task[Any]]:
        active = self.active()
        self._revoked_tasks.update(active)
        for task in active:
            owner = self._tasks[task]
            if not owner.done() and not owner.cancelling():
                owner.cancel()
        return active

    def start(
        self, request: Callable[[], Coroutine[Any, Any, _Result]], *,
        cancel_owner: asyncio.Task[Any] | None = None,
    ) -> asyncio.Task[_Result]:
        if any(not task.done() for task in self._revoked_tasks):
            raise RuntimeError(
                "Visual model capacity occupied by unfinished revoked call"
            )
        if len(self.active()) >= 2:
            raise RuntimeError("Visual model capacity occupied by unfinished calls")
        call = request()
        try:
            task = asyncio.create_task(call)
        except BaseException:
            call.close()
            raise
        self._tasks[task] = cancel_owner if cancel_owner is not None else task
        task.add_done_callback(self._retire)
        return task

    def _retire(self, task: asyncio.Task[Any]) -> None:
        try:
            if not task.cancelled():
                task.exception()
        finally:
            self._tasks.pop(task, None)
            self._revoked_tasks.discard(task)
