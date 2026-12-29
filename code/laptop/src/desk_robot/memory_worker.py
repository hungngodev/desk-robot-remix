"""Bound optional SQLite writes independently of voice and transport workers."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from threading import BoundedSemaphore, Lock
from typing import Literal

# Internal source for the admitted human-directed turn's terminal diagnostic.
# It shares the existing optional executor, never the required mutation reserve.
DIRECTED_TERMINAL_SOURCE = "human_directed_terminal"


class MemoryWriteBackpressure(RuntimeError):
    """Optional memory admission exhausted; no transaction was submitted."""


class OptionalMemoryWriter:
    """Keep complete transactions off-loop without an unbounded executor queue.

    A slot belongs to the underlying thread future, not its cancellable awaiter.
    Required operator corrections/deletions must not use this optional lane.
    """

    def __init__(self, workers: int):
        if type(workers) is not int or workers < 1:
            raise ValueError("Memory worker capacity must be a positive integer")
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="pet-memory")
        self._slots = BoundedSemaphore(workers)
        self._pending: set[Future[None]] = set()
        self._pending_lock = Lock()

    async def run(self, write: Callable[[], None]) -> None:
        if not self._slots.acquire(blocking=False):
            raise MemoryWriteBackpressure("Optional memory workers are busy")
        try:
            with self._pending_lock:
                future = self._executor.submit(copy_context().run, self._execute, write)
                self._pending.add(future)
        except BaseException:
            self._slots.release()
            raise
        future.add_done_callback(self._retire)
        await asyncio.shield(self._observe(future))

    @staticmethod
    def _execute(write: Callable[[], None]) -> None:
        try:
            write()
        except StopIteration:
            # Older asyncio futures reject StopIteration; newer ones wrap it
            # in RuntimeError. Neither is a safe optional-write failure contract.
            pass
        else:
            return
        # Raise outside the handler so private iterator data is not chained.
        raise ValueError("Optional memory write ended unexpectedly")

    def _retire(self, future: Future[None]) -> None:
        with self._pending_lock:
            self._pending.remove(future)
            self._slots.release()

    @staticmethod
    def _observe(future: Future[None]) -> asyncio.Future[None]:
        wrapped = asyncio.wrap_future(future)
        # Cancellation of an audio waiter must not cancel an admitted write,
        # including one whose executor thread has not started yet. Observe
        # late exceptions even when the original waiter has departed.
        wrapped.add_done_callback(
            lambda done: None if done.cancelled() else done.exception()
        )
        return wrapped

    def has_pending(self) -> bool:
        with self._pending_lock:
            return any(not future.done() for future in self._pending)

    async def drain(self) -> None:
        """Wait off the audio path for admitted writes after producers stop.

        A cancelled shutdown waiter does not cancel the actual transactions.
        Keep this shared pool reusable across runtime lifespans.
        """
        while True:
            with self._pending_lock:
                pending = tuple(self._pending)
            if not pending:
                return
            await asyncio.wait([self._observe(future) for future in pending])

    def close(self) -> None:
        """Join admitted transactions from outside the event loop."""
        self._executor.shutdown(wait=True)


# At most one worker per pet in the five-pet fleet, shared across conversations.
# SQLite itself still owns each database's transaction ordering and rollback.
optional_memory_writer = OptionalMemoryWriter(5)


@dataclass(frozen=True)
class MemoryCommitReceipt:
    """Explicit admission and durable commit receipt without private payload leaks."""

    request_id: str
    robot_id: str
    lane: Literal["optional", "required"]
    committed: bool
    coalesced: bool = False
    observed_at: float | None = None
    error: str | None = None


@dataclass
class _CoalescedSlot:
    observed_at: float
    write: Callable[[], None]
    pending_write: Callable[[], None] | None = None
    active: bool = True


class MemoryAdmissionController:
    """Fairness-scoped optional writes (with safe coalescing) + reserved required lane."""

    def __init__(
        self,
        *,
        optional_workers: int = 5,
        per_robot_optional_limit: int = 1,
        reserved_required_slots: int = 2,
        coalesce_max_age_s: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            optional_workers < 1
            or per_robot_optional_limit < 1
            or reserved_required_slots < 1
            or coalesce_max_age_s <= 0
        ):
            raise ValueError("Invalid memory admission capacity bounds")
        self._optional_executor = ThreadPoolExecutor(
            max_workers=optional_workers, thread_name_prefix="pet-opt-mem"
        )
        self._required_executor = ThreadPoolExecutor(
            max_workers=reserved_required_slots, thread_name_prefix="pet-req-mem"
        )
        self._optional_slots = BoundedSemaphore(optional_workers)
        self._required_slots = BoundedSemaphore(reserved_required_slots)
        self._per_robot_optional_limit = per_robot_optional_limit
        self._coalesce_max_age_s = coalesce_max_age_s
        self._clock = clock
        self._lock = Lock()
        self._sealed = False
        self._optional_in_flight: dict[tuple[str, bool], int] = {}
        self._coalesce_slots: dict[tuple[str, str, str, int], _CoalescedSlot] = {}
        self._pending_futures: set[Future[object]] = set()
        self._required_receipts: dict[tuple[str, str], MemoryCommitReceipt] = {}
        self._required_futures: dict[tuple[str, str], asyncio.Future[MemoryCommitReceipt]] = {}
        self.dropped_optional_counts: dict[str, int] = {}
        self.admitted_optional_count = 0
        self.coalesced_optional_count = 0
        self.committed_required_count = 0

    def has_pending(self) -> bool:
        with self._lock:
            return any(not fut.done() for fut in self._pending_futures)

    def metrics(self) -> dict[str, object]:
        """Counters only; no private memory text or paths exposed."""
        with self._lock:
            return {
                "sealed": self._sealed,
                "pending_count": sum(1 for fut in self._pending_futures if not fut.done()),
                "dropped_optional_counts": dict(self.dropped_optional_counts),
                "admitted_optional_count": self.admitted_optional_count,
                "coalesced_optional_count": self.coalesced_optional_count,
                "committed_required_count": self.committed_required_count,
            }

    async def submit_optional(
        self,
        *,
        request_id: str,
        robot_id: str,
        source: str,
        kind: str,
        consent_epoch: int,
        observed_at: float,
        write: Callable[[], None],
        coalescable: bool = True,
    ) -> MemoryCommitReceipt:
        key = (robot_id, source, kind, consent_epoch)
        directed_terminal = source == DIRECTED_TERMINAL_SOURCE
        if directed_terminal and coalescable:
            raise ValueError("Directed terminal diagnostics cannot be coalesced")
        quota_key = (robot_id, directed_terminal)
        quota_limit = 1 if directed_terminal else self._per_robot_optional_limit
        now = self._clock()
        slot: _CoalescedSlot | None = None
        with self._lock:
            if self._sealed:
                self.dropped_optional_counts[robot_id] = (
                    self.dropped_optional_counts.get(robot_id, 0) + 1
                )
                raise MemoryWriteBackpressure("Memory admission is sealed")
            existing = self._coalesce_slots.get(key) if coalescable else None
            if (
                existing is not None
                and existing.active
                and 0.0 <= now - existing.observed_at <= self._coalesce_max_age_s
                and observed_at >= existing.observed_at
            ):
                existing.pending_write = write
                self.coalesced_optional_count += 1
                return MemoryCommitReceipt(
                    request_id=request_id,
                    robot_id=robot_id,
                    lane="optional",
                    committed=False,
                    coalesced=True,
                    observed_at=observed_at,
                )
            if self._optional_in_flight.get(quota_key, 0) >= quota_limit:
                self.dropped_optional_counts[robot_id] = (
                    self.dropped_optional_counts.get(robot_id, 0) + 1
                )
                raise MemoryWriteBackpressure("Per-robot optional memory quota busy")
            if not self._optional_slots.acquire(blocking=False):
                self.dropped_optional_counts[robot_id] = (
                    self.dropped_optional_counts.get(robot_id, 0) + 1
                )
                raise MemoryWriteBackpressure("Global optional memory capacity busy")
            self._optional_in_flight[quota_key] = self._optional_in_flight.get(quota_key, 0) + 1
            if coalescable:
                slot = _CoalescedSlot(observed_at=observed_at, write=write)
                self._coalesce_slots[key] = slot

        def _run_optional() -> None:
            try:
                OptionalMemoryWriter._execute(write)
                if slot is not None:
                    for _ in range(8):
                        with self._lock:
                            next_write = slot.pending_write
                            if next_write is None:
                                slot.active = False
                                if self._coalesce_slots.get(key) is slot:
                                    del self._coalesce_slots[key]
                                break
                            slot.pending_write = None
                        OptionalMemoryWriter._execute(next_write)
            finally:
                if slot is not None:
                    with self._lock:
                        slot.active = False
                        if self._coalesce_slots.get(key) is slot:
                            del self._coalesce_slots[key]

        def _retire_optional(done: Future[object] | None = None) -> None:
            with self._lock:
                if done is not None:
                    self._pending_futures.discard(done)
                remaining = self._optional_in_flight[quota_key] - 1
                if remaining:
                    self._optional_in_flight[quota_key] = remaining
                else:
                    del self._optional_in_flight[quota_key]
                if slot is not None and self._coalesce_slots.get(key) is slot:
                    del self._coalesce_slots[key]
                self._optional_slots.release()

        try:
            with self._lock:
                future = self._optional_executor.submit(copy_context().run, _run_optional)
                self._pending_futures.add(future)
                self.admitted_optional_count += 1
        except BaseException:
            _retire_optional()
            raise

        future.add_done_callback(_retire_optional)
        await asyncio.shield(OptionalMemoryWriter._observe(future))
        return MemoryCommitReceipt(
            request_id=request_id,
            robot_id=robot_id,
            lane="optional",
            committed=True,
            coalesced=False,
            observed_at=slot.observed_at if slot is not None else observed_at,
        )

    async def submit_required(
        self,
        *,
        request_id: str,
        robot_id: str,
        write: Callable[[], None],
    ) -> MemoryCommitReceipt:
        """Reserve dedicated required lane before execution and return honest commit receipt."""
        req_key = (robot_id, request_id)
        loop = asyncio.get_running_loop()
        with self._lock:
            existing_receipt = self._required_receipts.get(req_key)
            if existing_receipt is not None:
                return existing_receipt
            existing_wait = self._required_futures.get(req_key)
            if existing_wait is not None:
                wait_fut = existing_wait
                owner = False
            else:
                if self._sealed:
                    raise MemoryWriteBackpressure("Memory admission is sealed")
                if not self._required_slots.acquire(blocking=False):
                    raise MemoryWriteBackpressure("Required memory lane busy; retry")
                wait_fut = loop.create_future()
                self._required_futures[req_key] = wait_fut
                owner = True

        if not owner:
            return await asyncio.shield(wait_fut)

        def _run_required() -> None:
            OptionalMemoryWriter._execute(write)

        try:
            with self._lock:
                future = self._required_executor.submit(copy_context().run, _run_required)
                self._pending_futures.add(future)
        except BaseException:
            with self._lock:
                self._required_futures.pop(req_key, None)
            self._required_slots.release()
            raise

        def _retire_required(done: Future[object]) -> None:
            exc = done.exception() if not done.cancelled() else RuntimeError("cancelled")
            if exc is None:
                receipt = MemoryCommitReceipt(
                    request_id=request_id,
                    robot_id=robot_id,
                    lane="required",
                    committed=True,
                )
            else:
                receipt = MemoryCommitReceipt(
                    request_id=request_id,
                    robot_id=robot_id,
                    lane="required",
                    committed=False,
                    error=type(exc).__name__,
                )
            with self._lock:
                self._pending_futures.discard(done)
                if receipt.committed:
                    self._required_receipts[req_key] = receipt
                    while len(self._required_receipts) > 256:
                        oldest = next(iter(self._required_receipts))
                        del self._required_receipts[oldest]
                    self.committed_required_count += 1
                self._required_futures.pop(req_key, None)
            self._required_slots.release()
            loop.call_soon_threadsafe(
                lambda: wait_fut.set_result(receipt) if not wait_fut.done() else None
            )

        future.add_done_callback(_retire_required)
        return await asyncio.shield(wait_fut)

    async def drain(self) -> None:
        """Wait for currently pending admitted writes without sealing future work."""
        while True:
            with self._lock:
                pending = tuple(self._pending_futures)
            if not pending:
                return
            await asyncio.wait([OptionalMemoryWriter._observe(f) for f in pending])

    async def seal_and_drain(
        self,
        *,
        timeout_s: float | None = None,
        extra_drain: Callable[[], Awaitable[None]] | None = None,
    ) -> bool:
        """Seal new admissions and wait until admitted transactions actually settle."""
        with self._lock:
            self._sealed = True

        async def _drain_all() -> None:
            await self.drain()
            if extra_drain is not None:
                await extra_drain()

        drain_task = asyncio.create_task(_drain_all())
        self._active_drain_task = drain_task
        if timeout_s is None:
            await asyncio.shield(drain_task)
            return not self.has_pending()
        try:
            await asyncio.wait_for(asyncio.shield(drain_task), timeout=timeout_s)
        except asyncio.TimeoutError:
            return False
        return not self.has_pending()

    def close(self) -> None:
        with self._lock:
            self._sealed = True
        self._optional_executor.shutdown(wait=True)
        self._required_executor.shutdown(wait=True)


_DEFAULT_OPTIONAL_MEMORY_WRITER = optional_memory_writer
