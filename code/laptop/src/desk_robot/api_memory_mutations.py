"""The one required API memory mutation owner, shared by all three registrars."""
from __future__ import annotations

import asyncio
import logging
import secrets
import sqlite3
from collections.abc import Sequence
from contextlib import contextmanager

from fastapi import FastAPI, HTTPException

from .config import Settings
from .memory import MemoryDatabaseMissing, MemoryWriteSealed
from .memory_worker import MemoryAdmissionController, MemoryWriteBackpressure

_logger = logging.getLogger(__name__)


@contextmanager
def _memory_storage_errors():
    try:
        yield
    except MemoryWriteSealed as exc:
        raise HTTPException(503, "Local memory writes sealed by deletion protection") from exc
    except (sqlite3.DatabaseError, OSError) as exc:
        if (not isinstance(exc, (sqlite3.OperationalError, OSError))
                and getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_NOTADB):
            raise
        raise HTTPException(503, "Local memory unavailable") from exc


def retire_forgotten_turns(app: FastAPI, robot_id: str, event_ids: Sequence[str]) -> None:
    pet = getattr(app.state.runtime, "pet", None)
    retire = getattr(pet, "retire_forgotten_turns", None)
    if callable(retire):
        retire(robot_id, event_ids)


def _create_memory_mutation_runner(settings: Settings, *, admission_getter=None):
    # Serialize only the admission order, not the potentially slow writes.
    # One lock per actual robot keeps different pets independent while a
    # blocked SQLite BEGIN IMMEDIATE stays OFF the Mac audio event loop.
    reservation_locks = {robot.id: asyncio.Lock() for robot in settings.robots}
    in_flight_robots: dict[str, int] = {robot.id: 0 for robot in settings.robots}

    # One owned task spans reservation, mutation and prompt invalidation.
    # A disconnected request must not leave a committed reservation without
    # its corresponding privacy edit. Keep a strong reference until completion.
    pending_mutations: dict[asyncio.Task, tuple[str, str | None] | None] = {}

    async def apply_mutation(reserve, mutate, robot_id, *args, invalidate,
                             always_invalidate=False, episode_id=None,
                             retire_source=None, target_scope=None, privacy_reads=True):
        def storage_call(operation, **kwargs):
            try:
                return operation(robot_id, *args, **kwargs)
            except MemoryDatabaseMissing as exc:
                # A missing file detected before SQLite opens is not a commit failure.
                raise HTTPException(503, "Local memory unavailable") from exc

        async def owned_mutation():
            lock = reservation_locks[robot_id]
            admission = admission_getter() if callable(admission_getter) else None
            if isinstance(admission, MemoryAdmissionController):
                outcome: list[object] = []
                failure: list[BaseException] = []

                loop = asyncio.get_running_loop()
                released = False

                def release_reservation() -> None:
                    nonlocal released
                    if not released:
                        released = True
                        lock.release()

                def _run_required_mutation() -> None:
                    try:
                        # A rejected edit must not supersede an admitted write.
                        # Release ordering on the loop as soon as SQLite reserves it.
                        # Linked-context forgetting is already one atomic transaction.
                        mutation_args = (
                            {"mutation_generation": storage_call(reserve)}
                            if reserve is not None else {}
                        )
                        if retire_source is not None:
                            # Reservation advances the source revision even
                            # when the following edit is a textual no-op.
                            loop.call_soon_threadsafe(retire_source)
                        loop.call_soon_threadsafe(release_reservation)
                        outcome.append(storage_call(mutate, **mutation_args))
                    except BaseException as exc:
                        failure.append(exc)
                        raise

                await lock.acquire()
                try:
                    receipt = await admission.submit_required(
                        request_id=f"op:{secrets.token_hex(16)}",
                        robot_id=robot_id,
                        write=_run_required_mutation,
                    )
                except MemoryWriteBackpressure as exc:
                    raise HTTPException(503, str(exc)) from exc
                finally:
                    # No worker callback on rejection, submission or reservation failure.
                    release_reservation()
                if failure:
                    raise failure[0]
                if not receipt.committed:
                    raise RuntimeError(
                        receipt.error or "Required operator memory mutation failed"
                    )
                changed = outcome[0]
            else:
                async with lock:
                    mutation_args = (
                        {"mutation_generation": await asyncio.to_thread(storage_call, reserve)}
                        if reserve is not None else {}
                    )
                    if retire_source is not None:
                        retire_source()
                changed = await asyncio.to_thread(storage_call, mutate, **mutation_args)
            if changed or always_invalidate:
                invalidate()
            return changed

        # The pending target scope goes live before the first await, and
        # belongs to the actual worker, not a possibly disconnected caller.
        finish_target = target_scope() if target_scope is not None else None
        # A reminder-only cancel must not revoke unrelated private reads.
        if privacy_reads:
            in_flight_robots[robot_id] += 1
        operation = owned_mutation()
        try:
            worker = asyncio.create_task(operation)
        except BaseException:
            if privacy_reads:
                in_flight_robots[robot_id] -= 1
            if finish_target is not None:
                finish_target()
            operation.close()
            raise
        pending_mutations[worker] = (robot_id, episode_id) if privacy_reads else None

        def finished(done):
            if finish_target is not None:
                finish_target()
            pending_mutations.pop(done, None)
            if privacy_reads:
                in_flight_robots[robot_id] -= 1
            if not done.cancelled():
                done.exception()

        worker.add_done_callback(finished)
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            def report_detached_failure(done):
                if not done.cancelled() and done.exception() is not None:
                    _logger.warning("Detached operator memory mutation failed")

            worker.add_done_callback(report_detached_failure)
            raise

    def has_pending(robot_id: str | None = None, episode_id: str | None = None) -> bool:
        if episode_id is not None:
            return (robot_id, episode_id) in pending_mutations.values()
        if robot_id is not None:
            return in_flight_robots.get(robot_id, 0) > 0
        return bool(pending_mutations) or any(v > 0 for v in in_flight_robots.values())

    async def drain_pending() -> None:
        while pending_mutations:
            await asyncio.wait(tuple(pending_mutations))

    apply_mutation.has_pending = has_pending
    apply_mutation.drain_pending = drain_pending
    return apply_mutation



def create_memory_mutation_owner(app: FastAPI, settings: Settings):
    apply_mutation = _create_memory_mutation_runner(
        settings,
        admission_getter=lambda: getattr(
            getattr(app.state, "runtime", None), "memory_admission", None,
        ),
    )
    has_pending = apply_mutation.has_pending
    drain_pending = apply_mutation.drain_pending
    app.state._has_pending_memory_mutations = has_pending
    app.state._drain_operator_memory_mutations = drain_pending
    return apply_mutation
