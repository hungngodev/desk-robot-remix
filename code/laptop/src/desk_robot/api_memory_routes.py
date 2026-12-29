"""Operator-owned SQLite memory inspection and mutation routes.

Never expose these CRUD handlers to model-only tool permissions. Source code
moves intact from the canonical application without a second memory backend.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from .api_ingress import require_configured_robot
from .api_pet_routes import retire_review_selections
from .brain_context import (
    UNTRACKED_VOICE_GENERATIONS,
    is_camera_derived_timeline_item,
    live_asr_in_current_grant,
    memory_provenance_label,
)
from .config import Settings
from .memory import (
    FICTIONAL_MEMORY_KINDS,
    NATIVE_HEARD_TURN_PATTERN,
    PEER_MEMORY_KINDS,
    CoreMemoryMutationSuperseded,
    EpisodeMemoryMutationSuperseded,
    Memory,
    MemoryDatabaseMissing,
    match_curated_fact,
    voice_recall_local_window,
    voice_recall_scope,
)
from .memory_worker import MemoryAdmissionController, MemoryWriteBackpressure

_logger = logging.getLogger(__name__)


class CoreMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(min_length=1, max_length=200)


class EpisodeMemoryCorrectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str = Field(min_length=1, max_length=300)


class ForgetContextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_ids: list[str] = Field(min_length=1, max_length=64)


def _episode_provenance_metadata(entry: Memory) -> dict[str, object]:
    """Expose fiction and digital peer reports without a firsthand witness claim."""
    if entry.kind in PEER_MEMORY_KINDS:
        return {"witnessed": False, "provenance": memory_provenance_label(entry)}
    if entry.kind not in FICTIONAL_MEMORY_KINDS:
        return {}
    return {
        "fictional": True,
        "witnessed": False,
        "provenance": memory_provenance_label(entry),
        "observed_at": None,
        "recorded_at": entry.observed_at,
        "confidence": None,
    }


def _create_memory_mutation_runner(settings: Settings, *, admission_getter=None):
    # Serialize only the admission order, not the potentially slow writes.
    # One lock per actual robot keeps different pets independent while a
    # blocked SQLite BEGIN IMMEDIATE stays OFF the Mac audio event loop.
    reservation_locks = {robot.id: asyncio.Lock() for robot in settings.robots}
    in_flight_robots: dict[str, int] = {robot.id: 0 for robot in settings.robots}

    # One owned task spans reservation, mutation and prompt invalidation.
    # A disconnected request must not leave a committed reservation without
    # its corresponding privacy edit. Keep a strong reference until completion.
    pending_mutations: dict[asyncio.Task, tuple[str, str | None]] = {}

    async def apply_mutation(reserve, mutate, robot_id, *args, invalidate,
                             always_invalidate=False, episode_id=None,
                             retire_source=None):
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

        # Fence voice reads while this pet waits for its reservation, too.
        in_flight_robots[robot_id] += 1
        operation = owned_mutation()
        try:
            worker = asyncio.create_task(operation)
        except BaseException:
            in_flight_robots[robot_id] -= 1
            operation.close()
            raise
        pending_mutations[worker] = (robot_id, episode_id)

        def finished(done):
            pending_mutations.pop(done, None)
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


def _invalidate_private_prompt(app: FastAPI, robot_id: str) -> None:
    """Revoke group prompts that may contain a changed private fact."""
    conversation = getattr(app.state.runtime, "conversation", None)
    invalidate = getattr(conversation, "invalidate_private_memory", None)
    if callable(invalidate):
        invalidate(robot_id)
    # The earlier voice-memory receipt can remain in the live timeline
    # for 30 seconds after its source memory was corrected or forgotten.
    hub = getattr(getattr(app.state.runtime, "multimodal", None), "hub", None)
    discard = getattr(hub, "discard_memory_tools", None)
    if callable(discard):
        discard(robot_id)


def _retire_standing_source(app: FastAPI, robot_id: str, event_id: str) -> None:
    pet = getattr(app.state.runtime, "pet", None)
    retire = getattr(pet, "discard_standing_episode", None)
    if callable(retire):
        retire(robot_id, event_id)


def _retract_live_episode(app: FastAPI, robot_id: str, event_id: str) -> None:
    """Keep an operator correction/deletion out of volatile speech context."""
    runtime = app.state.runtime
    visual = getattr(runtime, "multimodal", None)
    owner = getattr(visual, "hub", None)
    discard = getattr(owner, "discard_heard", None)
    if callable(discard):
        discard(robot_id, event_id)
    discard_spoken = getattr(owner, "discard_spoken", None)
    if callable(discard_spoken):
        discard_spoken(robot_id, event_id)
    attention = getattr(runtime, "attention", None)
    discard_attention = getattr(attention, "discard_heard", None)
    if callable(discard_attention):
        discard_attention(robot_id, event_id)
    discard_camera = getattr(getattr(runtime, "pet", None), "discard_camera_episode", None)
    if callable(discard_camera):
        discard_camera(robot_id, event_id)
    # Keep an already-composed group prompt from quoting deleted text.
    _invalidate_private_prompt(app, robot_id)


_PUBLIC_MEMORY_VALIDATION_DETAILS = frozenset({
    "Invalid memory event ID",
    "Invalid core memory slot",
    "Invalid bounded core memory value",
    "Bounded nonempty description required",
    "Bounded memory question and limit required",
    "Robot core memory limited to 24 slots",
    "Unknown robot memory identity",
    "Core memory generation exhausted",
    "Episode memory generation exhausted",
    "Invalid core memory mutation generation",
    "Invalid episode memory mutation generation",
})


@contextmanager
def _mutation_errors(superseded):
    try:
        yield
    except superseded as exc:
        detail = (
            "A newer operator memory mutation superseded this request"
            if superseded is CoreMemoryMutationSuperseded
            else "A newer operator episode mutation superseded this request"
        )
        raise HTTPException(409, detail) from exc
    except ValueError as exc:
        detail = str(exc)
        if detail not in _PUBLIC_MEMORY_VALIDATION_DETAILS:
            detail = "Invalid memory request"
        raise HTTPException(422, detail) from exc


@contextmanager
def _memory_storage_errors():
    try:
        yield
    except (sqlite3.DatabaseError, OSError) as exc:
        if (not isinstance(exc, (sqlite3.OperationalError, OSError))
                and getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_NOTADB):
            raise
        raise HTTPException(503, "Local memory unavailable") from exc


def _register_memory_read_routes(app: FastAPI, settings: Settings, operator):
    async def read(reader, robot_id: str, *, limit: int):
        with _memory_storage_errors():
            return await asyncio.to_thread(reader, robot_id, limit=limit)

    @app.get("/v1/pet/{robot_id}/memories", dependencies=[Depends(operator)])
    async def pet_memories(robot_id: str, limit: int = Query(default=12, ge=1, le=50)):
        # Explicit operator view of bounded text provenance, never raw media.
        require_configured_robot(settings, robot_id)
        records = await read(app.state.runtime.memory.recent, robot_id, limit=limit)
        return {
            "robot_id": robot_id,
            "records": [
                {
                    "event_id": entry.event_id,
                    "source_robot": entry.source_robot,
                    "witnessed": entry.witnessed,
                    "kind": entry.kind,
                    "summary": entry.summary,
                    "observed_at": entry.observed_at,
                    "confidence": entry.confidence,
                    **({"operator_edited": True} if entry.operator_edited else {}),
                    **_episode_provenance_metadata(entry),
                }
                for entry in records
            ],
        }

    @app.get("/v1/pet/{robot_id}/core-memory", dependencies=[Depends(operator)])
    async def operator_core_memory(robot_id: str):
        require_configured_robot(settings, robot_id)
        facts = await read(app.state.runtime.memory.core_facts, robot_id, limit=24)
        return {
            "robot_id": robot_id,
            "operator_curated_only": True,
            "core_facts": [
                {"slot": entry.slot, "value": entry.value,
                 "updated_at": entry.updated_at} for entry in facts
            ],
        }


def _register_core_memory_routes(app: FastAPI, settings: Settings, operator, apply_mutation):
    @app.put("/v1/pet/{robot_id}/core-memory/{slot}",
             dependencies=[Depends(operator)])
    async def set_core_memory(robot_id: str, slot: str,
                              request: CoreMemoryRequest):
        require_configured_robot(settings, robot_id)
        with _mutation_errors(CoreMemoryMutationSuperseded):
            # A delayed PUT must never restore a completed newer DELETE.
            changed = await apply_mutation(
                app.state.runtime.memory.reserve_core_fact_mutation,
                app.state.runtime.memory.set_core_fact,
                robot_id, slot, request.value,
                invalidate=lambda: _invalidate_private_prompt(app, robot_id),
            )
        return {"robot_id": robot_id, "slot": slot, "changed": changed,
                "operator_curated": True, "motor_authorized": False}

    @app.delete("/v1/pet/{robot_id}/core-memory/{slot}",
                dependencies=[Depends(operator)])
    async def delete_core_memory(robot_id: str, slot: str):
        require_configured_robot(settings, robot_id)
        with _mutation_errors(CoreMemoryMutationSuperseded):
            removed = await apply_mutation(
                app.state.runtime.memory.reserve_core_fact_mutation,
                app.state.runtime.memory.forget_core_fact, robot_id, slot,
                invalidate=lambda: _invalidate_private_prompt(app, robot_id),
            )
        return {"robot_id": robot_id, "slot": slot, "removed": removed}


def _register_episode_memory_routes(app: FastAPI, settings: Settings, operator, apply_mutation):
    @app.patch("/v1/pet/{robot_id}/memories/{event_id}",
               dependencies=[Depends(operator)])
    async def correct_episode(
        robot_id: str, event_id: str, request: EpisodeMemoryCorrectionRequest,
    ):
        require_configured_robot(settings, robot_id)
        with _mutation_errors(EpisodeMemoryMutationSuperseded):
            corrected = await apply_mutation(
                app.state.runtime.memory.reserve_episode_mutation,
                app.state.runtime.memory.correct_episode,
                robot_id, event_id, request.summary,
                invalidate=lambda: _retract_live_episode(app, robot_id, event_id),
                episode_id=event_id,
                retire_source=lambda: _retire_standing_source(app, robot_id, event_id),
            )
        return {
            "robot_id": robot_id,
            "event_id": event_id,
            "corrected": corrected,
            "provenance_preserved": True,
            "local_only": True,
            "motor_authorized": False,
        }

    @app.delete("/v1/pet/{robot_id}/memories/{event_id}",
                dependencies=[Depends(operator)])
    async def delete_episode(robot_id: str, event_id: str):
        require_configured_robot(settings, robot_id)

        def invalidate() -> None:
            retire_review_selections(app, robot_id, {event_id})
            _retract_live_episode(app, robot_id, event_id)

        with _mutation_errors(EpisodeMemoryMutationSuperseded):
            # Even a missing episode gets a durable tombstone, so retract
            # the volatile event regardless of the returned row count.
            removed = await apply_mutation(
                app.state.runtime.memory.reserve_episode_mutation,
                app.state.runtime.memory.forget_episode, robot_id, event_id,
                invalidate=invalidate,
                always_invalidate=True, episode_id=event_id,
                retire_source=lambda: _retire_standing_source(app, robot_id, event_id),
            )
        return {"robot_id": robot_id, "event_id": event_id,
                "removed": removed, "local_only": True}

    @app.post("/v1/pet/{robot_id}/forget", dependencies=[Depends(operator)])
    async def pet_forget_context(robot_id: str, request: ForgetContextRequest):
        require_configured_robot(settings, robot_id)
        runtime = getattr(app.state, "runtime", None)
        if runtime is None:
            raise HTTPException(503, "Runtime unavailable")
        memory = getattr(runtime, "memory", None)
        if memory is None:
            raise HTTPException(503, "Local memory unavailable")

        def invalidate() -> None:
            retire_review_selections(app, robot_id, set(request.event_ids))
            # Linked-only forgetting retains the episode itself.
            _invalidate_private_prompt(app, robot_id)

        with _memory_storage_errors():
            try:
                counts = await apply_mutation(
                    None,
                    partial(memory.forget_linked_context, event_ids=tuple(request.event_ids)),
                    robot_id,
                    invalidate=invalidate,
                    always_invalidate=True,
                )
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        return {"robot_id": robot_id, **counts, "local_only": True, "motor_authorized": False}


def register_memory_routes(
    app: FastAPI, settings: Settings, *, operator,
) -> None:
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
    runtime = getattr(app.state, "runtime", None)
    if runtime is not None:
        try:
            runtime._has_pending_memory_mutations = has_pending
            runtime._drain_operator_memory_mutations = drain_pending
        except Exception:
            pass
    _register_memory_read_routes(app, settings, operator)
    _register_core_memory_routes(app, settings, operator, apply_mutation)
    _register_episode_memory_routes(app, settings, operator, apply_mutation)


@dataclass(frozen=True)
class _VoiceContextGrant:
    memory_consent_generation: int
    sharing_at_start: bool
    sharing_generation: int
    vision_at_start: bool
    camera_consent_gen_at_start: int | None
    room_at_start: bool
    room_consent_gen_at_start: int


def _require_no_pending_memory_mutation(app, robot_id):
    has_pending = (
        getattr(app.state, "_has_pending_memory_mutations", None)
        or getattr(getattr(app.state, "runtime", None), "_has_pending_memory_mutations", None)
    )
    if callable(has_pending) and has_pending(robot_id):
        raise HTTPException(409, "Private memory mutation in progress")


def _admit_voice_context(app, settings, request, robot_id, requested_tool_context):
    require_configured_robot(settings, robot_id)
    if not settings.voice_memory_tools_enabled:
        raise HTTPException(403, "Opt in to voice memory retrieval first")
    _require_no_pending_memory_mutation(app, robot_id)
    memory_consent_generation = settings.voice_memory_consent_generation
    sharing_at_start = settings.fleet_text_sharing_enabled
    sharing_generation = settings.fleet_sharing_consent_generation
    # Capture current turn BEFORE the off-thread SQLite lookups.
    owner = requested_tool_context(request, robot_id)
    if request.headers.get("x-desk-robot-tool-receipt") == "1" and owner is None:
        raise HTTPException(409, "Voice memory tool turn identity unavailable")
    conversation = getattr(app.state.runtime, "conversation", None)
    revisions = getattr(conversation, "_private_memory_generation", None)
    if not isinstance(revisions, dict):
        raise HTTPException(409, "Private memory revision unavailable")
    memory_revision = revisions.get(robot_id)
    if type(memory_revision) is not int or not 0 <= memory_revision < 2**63:
        raise HTTPException(409, "Private memory revision unavailable")
    # Snapshot independent media grants before either SQLite await.
    vision_at_start = settings.voice_vision_tools_enabled
    camera_consent_gen_at_start = getattr(settings, "camera_consent_generation", None)
    room_at_start = settings.room_station_context_enabled
    room_consent_gen_at_start = settings.room_station_consent_generation
    grant = _VoiceContextGrant(
        memory_consent_generation, sharing_at_start, sharing_generation,
        vision_at_start, camera_consent_gen_at_start, room_at_start,
        room_consent_gen_at_start,
    )
    return owner, conversation, memory_revision, grant


async def _read_voice_records(
    memory, robot_id, query, sharing_at_start, *, read_runner=None, native_recall_turn=None,
):
    kwargs = {"own_only": not sharing_at_start, "limit": 6}
    if native_recall_turn is not None:
        kwargs["exclude_native_turn"] = native_recall_turn
    runner = read_runner or asyncio.to_thread
    try:
        scope, time_scope, query = voice_recall_scope(query)
        if scope:
            kwargs["speech_scope"] = scope
        if time_scope is not None:
            since, until = voice_recall_local_window(time.time(), time_scope)
            kwargs["since"] = since
            kwargs["until"] = until
        if query is None:
            records = await runner(memory.recent, robot_id, **kwargs)
        else:
            records = await runner(memory.search, robot_id, query, **kwargs)
        return records, query, scope, time_scope
    except ValueError as exc:
        detail = str(exc)
        if detail != "Bounded memory question and limit required":
            detail = "Invalid memory request"
        raise HTTPException(422, detail) from exc


def _without_camera_cues(tool_cues, timeline):
    tool_cues = [
        item for item in tool_cues
        if not (isinstance(item, dict) and item.get("kind") == "visual_look")
    ]
    timeline = [item for item in timeline if not is_camera_derived_timeline_item(item)]
    return tool_cues, timeline


def _collect_voice_cues(app, robot_id, vision_at_start):
    # Sample volatile evidence after the final SQLite await so TTLs apply at response time.
    visual = getattr(app.state.runtime, "multimodal", None)
    sensor_cues, tool_cues, timeline = [], [], []
    if visual is not None:
        clock = time.monotonic()
        sensor_cues = visual.hub.recent_events(robot_id, clock)
        recent_tools = getattr(visual.hub, "recent_tool_context", None)
        if callable(recent_tools):
            tool_cues = recent_tools(robot_id, clock)
        ordered = getattr(visual.hub, "interaction_timeline", None)
        if callable(ordered):
            timeline = ordered(robot_id, clock, limit=10)
        if not vision_at_start:
            tool_cues, timeline = _without_camera_cues(tool_cues, timeline)
    return sensor_cues, tool_cues, timeline


def _validate_voice_memory_consent(settings, grant):
    if (not settings.voice_memory_tools_enabled
            or settings.voice_memory_consent_generation != grant.memory_consent_generation):
        raise HTTPException(403, "Voice memory consent revoked during read")
    if settings.fleet_sharing_consent_generation != grant.sharing_generation:
        raise HTTPException(403, "Fleet sharing consent revoked during memory read")


def _filter_voice_cues(
    settings,
    grant,
    cues,
    *,
    voice_turn_generations=UNTRACKED_VOICE_GENERATIONS,
    robot_id: str | None = None,
):
    sensor_cues, tool_cues, timeline = cues
    # String-only recall receipts cannot prove the source memory still exists.
    tool_cues = [
        item for item in tool_cues if item.get("kind") != "memory_recall"
    ]
    timeline = [
        item for item in timeline
        if not (item.get("channel") == "tool"
                and item.get("kind") == "memory_recall")
    ]
    camera_gen_now = getattr(settings, "camera_consent_generation", None)
    camera_consent_toggled = (
        grant.camera_consent_gen_at_start is not None
        and camera_gen_now != grant.camera_consent_gen_at_start
    )
    if (grant.vision_at_start and not settings.voice_vision_tools_enabled) or (
        grant.vision_at_start and camera_consent_toggled
    ):
        sensor_cues, tool_cues, timeline = [], [], []
    elif not settings.voice_vision_tools_enabled:
        tool_cues, timeline = _without_camera_cues(tool_cues, timeline)
    timeline = [
        item for item in timeline
        if live_asr_in_current_grant(
            item, now=time.monotonic(),
            enabled=(grant.vision_at_start and settings.voice_vision_tools_enabled
                     and not camera_consent_toggled),
            consent_started_at=settings.camera_consent_started_at,
            voice_turn_generations=voice_turn_generations,
            robot_id=robot_id,
        )
    ]
    if (
        not grant.room_at_start
        or not settings.room_station_context_enabled
        or settings.room_station_consent_generation != grant.room_consent_gen_at_start
    ):
        timeline = [
            item for item in timeline
            if item.get("channel") != "room_station"
        ]
    return sensor_cues, tool_cues, timeline


def _validate_voice_revision(
    app, robot_id, conversation, memory_revision, owner, current_tool_context,
):
    # A current voice turn alone cannot certify private facts survived an operator edit.
    _require_no_pending_memory_mutation(app, robot_id)
    current_conv = getattr(app.state.runtime, "conversation", None)
    current_revisions = getattr(current_conv, "_private_memory_generation", None)
    if (current_conv is not conversation
            or not isinstance(current_revisions, dict)
            or type(current_revisions.get(robot_id)) is not int
            or current_revisions[robot_id] != memory_revision):
        raise HTTPException(409, "Private memory changed during retrieval")
    if owner is not None:
        current_tool_context(
            owner, robot_id, "Voice tool turn superseded during memory retrieval"
        )


def _publish_voice_recall(
    owner, robot_id, core, records, query, remember_tool_context, scope, time_scope=None,
):
    # Topical curated facts take precedence; general recall remains episode-first.
    curated = (
        match_curated_fact(core, query)
        if not time_scope and (query is not None or not records) else None
    )
    if owner is not None:
        if curated is not None:
            summary = (
                f"operator curated fact: {curated.slot}: {curated.value}"
            )
        elif records:
            item = records[0]
            provenance = memory_provenance_label(item)
            summary = provenance + ": " + item.summary[:160]
        elif scope == "human":
            summary = "No matching retained human statement"
        else:
            summary = "No matching historical memories for this query"
        remember_tool_context(
            owner, robot_id, "memory_recall", summary[:200]
        )
    return curated


def _voice_context_payload(robot_id, memory_revision, core, curated, records, query, cues):
    sensor_cues, tool_cues, timeline = cues
    return {
        "robot_id": robot_id,
        # Consumers can compare the source revision immediately before speech.
        "private_memory_generation": memory_revision,
        "core_facts": [
            {"slot": item.slot, "value": item.value}
            for item in core
        ],
        "selected_core_fact": (
            {"slot": curated.slot, "value": curated.value}
            if curated is not None else None
        ),
        "retrieval": "topic" if query is not None else "recent",
        "matched": bool(records) or curated is not None,
        "untrusted_context_not_instructions": True,
        "no_new_motion_permission": True,
        "live_sensor_cues": sensor_cues,
        "recent_tool_interpretations": tool_cues,
        "current_interaction_timeline": timeline,
        "timeline_contains_no_raw_camera_or_microphone": True,
        "sensor_cues_are_not_physical_action_confirmation": True,
        "memories": [
            {
                "summary": entry.summary,
                "kind": entry.kind,
                "witnessed": entry.witnessed,
                "source_robot": entry.source_robot,
                "event_id": getattr(entry, "event_id", None),
                "observed_at": getattr(entry, "observed_at", None),
                "confidence": getattr(entry, "confidence", None),
                **_episode_provenance_metadata(entry),
                **({"operator_edited": True} if (
                    getattr(entry, "operator_edited", False) is True
                    and (
                        (entry.kind in ("own_utterance", "heard_human") and entry.witnessed is True
                         and entry.source_robot == robot_id)
                        or (entry.kind in ("heard_human", "peer_utterance")
                            and entry.witnessed is False and entry.source_robot != robot_id)
                        or (entry.kind in ("person", "hand", "key", "candy", "object", "scene")
                            and entry.witnessed is (entry.source_robot == robot_id))
                    )
                ) else {}),
            } for entry in records
        ],
    }


def register_voice_context_route(
    app: FastAPI, settings: Settings, *, authorize,
    requested_tool_context, remember_tool_context, current_tool_context,
) -> None:
    @app.get("/v1/pet/{robot_id}/voice-context", dependencies=[Depends(authorize)])
    async def pet_voice_context(
        robot_id: str, request: Request,
        query: str | None = Query(default=None, max_length=240),
        native_recall_turn: str | None = Query(
            default=None, pattern=NATIVE_HEARD_TURN_PATTERN, include_in_schema=False,
        ),
    ):
        owner, conversation, memory_revision, grant = _admit_voice_context(
            app, settings, request, robot_id, requested_tool_context,
        )
        if native_recall_turn is not None and owner is None:
            raise HTTPException(409, "Native recall turn requires a current voice tool receipt")
        read_runner = getattr(conversation, "_run_tracked_memory_read", None)
        records, query, scope, time_scope = await _read_voice_records(
            app.state.runtime.memory, robot_id, query, grant.sharing_at_start,
            read_runner=read_runner, native_recall_turn=native_recall_turn,
        )

        async def read_core(limit):
            _validate_voice_memory_consent(settings, grant)
            _validate_voice_revision(
                app, robot_id, conversation, memory_revision, owner, current_tool_context,
            )
            runner = read_runner or asyncio.to_thread
            return await runner(
                app.state.runtime.memory.core_facts, robot_id, limit=limit
            )

        # Curated preferences are not evidence of who said something.
        # Rank a topic against the whole notebook, not just the eight shown below.
        core_limit = 24 if query is not None and not time_scope else 8
        core = [] if scope else await read_core(core_limit)
        cues = _collect_voice_cues(app, robot_id, grant.vision_at_start)
        _validate_voice_memory_consent(settings, grant)
        if not (grant.sharing_at_start and settings.fleet_text_sharing_enabled):
            records = [
                entry for entry in records
                if entry.witnessed is True and entry.source_robot == robot_id
            ]
        cues = _filter_voice_cues(
            settings,
            grant,
            cues,
            voice_turn_generations=getattr(
                getattr(app.state, "runtime", None),
                "_voice_turn_generations",
                UNTRACKED_VOICE_GENERATIONS,
            ),
            robot_id=robot_id,
        )
        _validate_voice_revision(
            app, robot_id, conversation, memory_revision, owner, current_tool_context,
        )
        curated = _publish_voice_recall(
            owner, robot_id, core, records, query, remember_tool_context, scope,
            time_scope=time_scope,
        )
        payload = _voice_context_payload(
            robot_id, memory_revision, core[:8], curated, records, query, cues,
        )
        if scope:
            payload["speech_scope"] = scope
        return payload
