"""Observation persistence, receipt validation, and secondhand peer fanout."""

from __future__ import annotations

import asyncio
import sqlite3
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from types import EllipsisType
from typing import Literal, Protocol, TypeAlias, TypedDict

from .config import Settings
from .memory import CameraProvenance, MemoryStore, StoredObservation
from .observation_policy import camera_receipt_is_current, prepare_camera_receipt
from .sensor_event_contract import SOUND_EVENT_KINDS
from .vision import SceneChange

PeerBatchResult: TypeAlias = bool | BaseException
ObservationReceipt: TypeAlias = tuple[str, float, CameraProvenance | None]


class PeerShareReceipt(TypedDict):
    """Text-only secondhand memory relay, never new physical evidence."""

    from_robot: str
    to_robot: str
    source_robot: str
    event_id: str
    stored: bool
    witnessed: Literal[False]
    text_only: Literal[True]


class MemoryRobotState(Protocol):
    camera_writes: dict[str, bool]
    last_error: str | None


class MemoryHost(Protocol):
    settings: Settings
    memory: MemoryStore
    states: Mapping[str, MemoryRobotState]
    max_observation_age: float
    _vision_preemption_epoch: int

    def _camera_generation_current(
        self, robot_id: str, generation: int | None,
    ) -> bool: ...
    async def _persist_observation_eyewitness(
        self,
        robot_id: str,
        change: SceneChange,
        receipt: ObservationReceipt,
        current_visual_epoch: Callable[[], bool],
        camera_receipt_current: Callable[[], bool],
        camera_permitted: Callable[[], bool],
        *,
        cue_source: str | None | EllipsisType,
    ) -> StoredObservation | None: ...


async def store_observation(
    host: MemoryHost,
    robot_id: str,
    change: SceneChange,
    *,
    camera_derived: bool = False,
    camera_generation: int | None = None,
    camera_consent_generation: int | None = None,
    preemption_epoch: int | None = None,
    camera_received_at: float | None = None,
    camera_source_identity: tuple[int, int, int] | None = None,
    camera_received_wall_at: float | None = None,
    camera_received_continuous_at: float | None = None,
    cue_source: str | None | EllipsisType = ...,
    now_monotonic: Callable[[], float],
    now_wall: Callable[[], float],
    continuous_now: Callable[[], float | None],
) -> StoredObservation | None:
    """Same text/event ID, different eyewitness provenance per local DB.

    Use the existing MemoryStore and its provenance validation. Never send
    JPEG/PCM to another head and never claim a peer saw this firsthand.
    Operator must explicitly enable text sharing in local settings.
    Return the original retained receipt only for a newly admitted observation; a replay or
    invalidated source must not trigger a new proactive action.
    """
    current_visual_epoch, camera_receipt_current, camera_permitted = (
        observation_guards(
            host,
            robot_id,
            camera_derived,
            camera_generation,
            camera_consent_generation,
            preemption_epoch,
            camera_received_at,
            camera_received_continuous_at=camera_received_continuous_at,
            now_monotonic=now_monotonic,
            continuous_now=continuous_now,
        )
    )
    if not current_visual_epoch() or not camera_permitted():
        return None
    receipt = prepare_observation_receipt(
        host,
        robot_id,
        camera_derived,
        camera_received_at,
        camera_source_identity,
        camera_received_wall_at=camera_received_wall_at,
        camera_received_continuous_at=camera_received_continuous_at,
        now_monotonic=now_monotonic,
        now_wall=now_wall,
        continuous_now=continuous_now,
    )
    if receipt is None:
        return None
    # The operator can edit a committed sighting before the writer resumes.
    # Keep the ID reserved until this writer exits, even after invalidation.
    event_id = receipt[0]
    writes = host.states[robot_id].camera_writes if camera_derived else None
    if writes is not None:
        if event_id in writes:
            return None
        writes[event_id] = True
    try:
        stored = await host._persist_observation_eyewitness(
            robot_id,
            change,
            receipt,
            current_visual_epoch,
            camera_receipt_current,
            camera_permitted,
            cue_source=cue_source,
        )
        if stored is None:
            return None
        if (host.settings.fleet_text_sharing_enabled
                and host.settings.fleet_text_auto_fanout_enabled
                and current_visual_epoch() and camera_permitted()):
            if writes is not None and not writes[event_id]:
                return None
            if not await fanout_observation(
                host,
                robot_id,
                change,
                receipt,
                current_visual_epoch,
                camera_receipt_current,
                camera_permitted,
            ):
                return None
        return stored if writes is None or writes[event_id] else None
    finally:
        if writes is not None:
            del writes[event_id]


def observation_guards(
    host: MemoryHost,
    robot_id: str,
    camera_derived: bool,
    camera_generation: int | None,
    camera_consent_generation: int | None,
    preemption_epoch: int | None,
    camera_received_at: float | None,
    *,
    camera_received_continuous_at: float | None = None,
    now_monotonic: Callable[[], float],
    continuous_now: Callable[[], float | None],
) -> tuple[Callable[[], bool], Callable[[], bool], Callable[[], bool]]:
    admitted_camera_grant = (
        host.settings.camera_consent_generation
        if camera_consent_generation is None else camera_consent_generation
    )

    def current_visual_epoch() -> bool:
        # SQLite work runs in a native thread and can outlive the awaiter.
        # Capture both the camera reconnect identity and the direct-look
        # priority epoch, so an obsolete worker retracts its own insert.
        return (
            not camera_derived
            or ((preemption_epoch is None
                 or host._vision_preemption_epoch == preemption_epoch)
                and host._camera_generation_current(robot_id, camera_generation)
                and (host.settings.mode != "hardware"
                     or (host.settings.voice_vision_tools_enabled
                         and host.settings.camera_consent_generation
                         == admitted_camera_grant)))
        )

    def camera_receipt_current() -> bool:
        return camera_received_at is None or camera_receipt_is_current(
            received_at=camera_received_at,
            now=now_monotonic(),
            max_age=host.max_observation_age,
            received_continuous_at=camera_received_continuous_at,
            now_continuous=continuous_now(),
        )

    def camera_permitted() -> bool:
        return (not camera_derived or host.settings.mode != "hardware"
                or host.settings.voice_vision_tools_enabled)

    return current_visual_epoch, camera_receipt_current, camera_permitted


def prepare_observation_receipt(
    host: MemoryHost,
    robot_id: str,
    camera_derived: bool,
    camera_received_at: float | None,
    camera_source_identity: tuple[int, int, int] | None,
    *,
    camera_received_wall_at: float | None = None,
    camera_received_continuous_at: float | None = None,
    now_monotonic: Callable[[], float],
    now_wall: Callable[[], float],
    continuous_now: Callable[[], float | None],
) -> tuple[str, float, CameraProvenance | None] | None:
    # Camera evidence retains the original authenticated Mac receive
    # chronology, not the later, variably delayed semantic completion.
    # Device capture-completion ticks cannot be converted to Mac time
    # without a calibrated clock offset, so preserve them as identity.
    event_id, observed_at = uuid.uuid4().hex, now_wall()
    interpreted_at = observed_at
    camera_provenance = None
    if camera_received_at is not None or camera_source_identity is not None:
        if not camera_derived or camera_received_at is None:
            raise ValueError("Camera receipt provenance requires a camera observation")
        receipt = prepare_camera_receipt(
            robot_id=robot_id,
            event_id=event_id,
            wall_now=observed_at,
            monotonic_now=now_monotonic(),
            received_at=camera_received_at,
            max_age=host.max_observation_age,
            source_identity=camera_source_identity,
            receipt_wall_at=camera_received_wall_at,
            received_continuous_at=camera_received_continuous_at,
            now_continuous=continuous_now(),
        )
        if receipt is None:
            return None
        event_id, observed_at = receipt
        camera_provenance = CameraProvenance(
            received_at=observed_at,
            interpreted_at=interpreted_at,
            source_identity=camera_source_identity,
        )
    return event_id, observed_at, camera_provenance


async def persist_observation_eyewitness(
    host: MemoryHost,
    robot_id: str,
    change: SceneChange,
    receipt: tuple[str, float, CameraProvenance | None],
    current_visual_epoch: Callable[[], bool],
    camera_receipt_current: Callable[[], bool],
    camera_permitted: Callable[[], bool],
    *,
    cue_source: str | None | EllipsisType,
    stored_change_event_ids: OrderedDict[tuple[str, int], str] | None = None,
) -> StoredObservation | None:
    event_id, observed_at, camera_provenance = receipt

    def persist_eyewitness() -> StoredObservation | None:
        # Cancelling an await never cancels the SQLite worker. Retraction
        # must be owned by that worker if visual consent was withdrawn.
        if not current_visual_epoch() or not camera_receipt_current():
            return None
        inserted = host.memory.remember_observation(
            robot_id,
            event_id,
            change.description,
            kind=change.kind,
            observed_at=observed_at,
            confidence=change.confidence,
            camera_provenance=camera_provenance,
            cue_source=cue_source,
            discovery_subject=change.subject if (
                change.sighting == "discovery"
                or (cue_source == "virtual" and change.sighting == "shape_change")
            ) else None,
        )
        if (inserted and (not current_visual_epoch()
                or not camera_receipt_current()
                or not camera_permitted())):
            host.memory.forget_episode(robot_id, event_id)
            return None
        return inserted

    inserted = await asyncio.to_thread(persist_eyewitness)
    if not inserted:
        # A late revoked observation or duplicate cannot be shared just
        # because camera consent changed back before this await resumed.
        return None
    if (not current_visual_epoch()
            or not camera_permitted()):
        if inserted:
            # Permission can change while a SQLite write is in flight.
            # Retract only this new visual guess, not a physical sensor
            # or previously consented firsthand memory.
            await asyncio.to_thread(
                host.memory.forget_episode, robot_id, event_id,
            )
        return None
    record_stored_change_event_id(
        stored_change_event_ids, robot_id, change, event_id,
    )
    return inserted


def record_stored_change_event_id(
    ids: OrderedDict[tuple[str, int], str] | None,
    robot_id: str,
    change: SceneChange,
    event_id: str,
) -> None:
    if change.kind in SOUND_EVENT_KINDS or not isinstance(ids, OrderedDict):
        return
    key = (robot_id, id(change))
    ids[key] = event_id
    ids.move_to_end(key)
    while len(ids) > 64:
        ids.popitem(last=False)


async def fanout_observation(
    host: MemoryHost,
    robot_id: str,
    change: SceneChange,
    receipt: tuple[str, float, CameraProvenance | None],
    current_visual_epoch: Callable[[], bool],
    camera_receipt_current: Callable[[], bool],
    camera_permitted: Callable[[], bool],
) -> bool:
    event_id, _, _ = receipt
    # Per-robot SQLite databases are independent. A failed or busy
    # peer must not erase the eyewitness fact or suppress its reply.
    sharing_grant = host.settings.fleet_sharing_consent_generation
    fanout_grant = host.settings.fleet_auto_fanout_consent_generation
    destinations = [r.id for r in host.settings.robots if r.id != robot_id]
    relay_tokens = {peer_id: uuid.uuid4().hex for peer_id in destinations}
    # Captured after the newly inserted eyewitness record is durable.
    # Operator PATCH/DELETE advances this generation, including a
    # correction away from and back to the same description.
    source_revision = await asyncio.to_thread(
        host.memory.witnessed_episode_revision, robot_id, event_id,
    )
    if source_revision is None or source_revision[0] != change.description:
        return False

    source_current, permitted = observation_fanout_guards(
        host,
        robot_id,
        event_id,
        source_revision,
        sharing_grant,
        fanout_grant,
        current_visual_epoch,
        camera_receipt_current,
        camera_permitted,
    )

    def persist_peer_batch() -> list[PeerBatchResult]:
        return persist_observation_peer_batch(
            host,
            robot_id,
            change,
            receipt,
            destinations,
            relay_tokens,
            source_current,
            permitted,
        )

    results = await asyncio.to_thread(persist_peer_batch)
    return await reconcile_observation_peer_batch(
        host,
        robot_id,
        event_id,
        destinations,
        relay_tokens,
        results,
        source_current,
        permitted,
        current_visual_epoch,
    )


def observation_fanout_guards(
    host: MemoryHost,
    robot_id: str,
    event_id: str,
    source_revision: tuple[str, int],
    sharing_grant: int,
    fanout_grant: int,
    current_visual_epoch: Callable[[], bool],
    camera_receipt_current: Callable[[], bool],
    camera_permitted: Callable[[], bool],
) -> tuple[Callable[[], bool], Callable[[], bool]]:
    def source_current() -> bool:
        # Invoke only inside a SQLite worker, NEVER the Mac event loop.
        # The source can be removed or edited without a fleet consent
        # change. Fail closed on busy/unavailable local SQLite.
        try:
            return (
                host.memory.witnessed_episode_revision(robot_id, event_id)
                == source_revision
            )
        except (sqlite3.Error, OSError):
            return False

    def permitted() -> bool:
        if not (
            host.settings.fleet_text_sharing_enabled
            and host.settings.fleet_sharing_consent_generation
            == sharing_grant
            and host.settings.fleet_text_auto_fanout_enabled
            and host.settings.fleet_auto_fanout_consent_generation
            == fanout_grant
            and current_visual_epoch()
        ):
            return False
        try:
            current = camera_receipt_current()
        except OSError:
            # Let the worker retract its own pending copies on clock failure.
            return False
        return current and camera_permitted()

    return source_current, permitted


def persist_observation_peer_batch(
    host: MemoryHost,
    robot_id: str,
    change: SceneChange,
    receipt: tuple[str, float, CameraProvenance | None],
    destinations: list[str],
    relay_tokens: dict[str, str],
    source_current: Callable[[], bool],
    permitted: Callable[[], bool],
) -> list[PeerBatchResult]:
    event_id, observed_at, camera_provenance = receipt
    # One off-loop worker owns ALL newly inserted copies. If a
    # peer stalls and the coroutine is cancelled on opt out, a
    # completed sibling cannot escape the old gather cleanup.
    results, new_copies = [], []
    for peer_id in destinations:
        if not permitted() or not source_current():
            break
        try:
            inserted = host.memory.remember(
                peer_id,
                event_id,
                change.description,
                kind=change.kind,
                source_robot=robot_id,
                witnessed=False,
                observed_at=observed_at,
                confidence=change.confidence,
                camera_provenance=camera_provenance,
                relay_token=relay_tokens[peer_id],
            )
            results.append(inserted)
            if inserted:
                new_copies.append(peer_id)
        except Exception as exc:
            # One failed peer must not erase the eyewitness event
            # or suppress independent peers.
            results.append(exc)
    if not permitted() or not source_current():
        for peer_id in new_copies:
            # Only copies from THIS request, not older duplicates.
            host.memory.retract_peer_copy(
                peer_id, event_id, relay_tokens[peer_id],
            )
        results = [
            item if isinstance(item, BaseException) else False
            for item in results
        ]
    return results + [False] * (len(destinations) - len(results))


async def reconcile_observation_peer_batch(
    host: MemoryHost,
    robot_id: str,
    event_id: str,
    destinations: list[str],
    relay_tokens: dict[str, str],
    results: Sequence[PeerBatchResult],
    source_current: Callable[[], bool],
    permitted: Callable[[], bool],
    current_visual_epoch: Callable[[], bool],
) -> bool:
    # Reading the source here is offloaded too: the SQLite database
    # can stall even after the peer worker has completed its check.
    source_still_current = await asyncio.to_thread(source_current)
    for peer_id, result in zip(destinations, results, strict=True):
        if isinstance(result, BaseException):
            host.states[robot_id].last_error = (
                f"Peer memory {peer_id}: {type(result).__name__}: {str(result)[:80]}"
            )
        elif result is True and (not permitted() or not source_still_current):
            # A newly inserted peer copy may finish after the
            # operator revokes sharing while SQLite is running.
            # The original eyewitness record remains untouched;
            # never erase an older idempotent peer memory.
            await asyncio.to_thread(
                host.memory.retract_peer_copy,
                peer_id,
                event_id,
                relay_tokens[peer_id],
            )
    # A reconnect during the peer copy loop invalidates the source
    # eyewitness as well as every newly inserted secondhand copy.
    if not current_visual_epoch():
        await asyncio.to_thread(
            host.memory.forget_episode, robot_id, event_id,
        )
        return False
    return True


async def share_with_peer(
    host: MemoryHost,
    from_robot: str,
    to_robot: str,
    event_id: str,
) -> PeerShareReceipt:
    """Copy one eyewitness event to a peer pet's local memory as secondhand context.

    A stored eyewitness event is copied to another robot's private SQLite
    store as secondhand context. Never copy an image, synthesize an
    observation, reclassify a relay as eyewitness evidence, or grant motion.
    The automatic fanout, when enabled, already uses the same event ID so
    a manual copy of that event is an idempotent no-op.
    """
    host.settings.robot(from_robot)
    host.settings.robot(to_robot)
    if not host.settings.fleet_text_sharing_enabled:
        raise ValueError("Enable explicit local fleet text sharing first")
    # A revoke/regrant is a new consent epoch, even when sharing is ON.
    sharing_generation = host.settings.fleet_sharing_consent_generation

    def sharing_grant_active() -> bool:
        return (host.settings.fleet_text_sharing_enabled
                and host.settings.fleet_sharing_consent_generation
                == sharing_generation)

    if from_robot == to_robot:
        raise ValueError("Source and receiving robot must be different")
    if not isinstance(event_id, str) or not 1 <= len(event_id) <= 96:
        raise ValueError("Invalid memory event ID")

    # Operator-selected sharing addresses an exact retained event, not
    # just the last 50 of the pet's 250 locally stored episodes.
    source = await asyncio.to_thread(
        host.memory.get_episode, from_robot, event_id,
    )
    if source is None:
        raise ValueError("Unknown or expired source event")
    # Refuse secondhand relay so peer stores never misrepresent provenance.
    if not source.witnessed or source.source_robot != from_robot:
        raise ValueError("Only the original eyewitness may share this event")
    if not sharing_grant_active():
        raise ValueError("Fleet sharing consent revoked before peer write")
    relay_token = uuid.uuid4().hex

    def source_current() -> bool:
        current = host.memory.get_episode(from_robot, event_id)
        return (current is not None and current == source
                and current.operator_edited is source.operator_edited)

    def persist_shared_copy() -> bool:
        if not sharing_grant_active():
            return False
        # An operator may delete or correct the original while the first
        # thread is retrieving it. A stale pre-deletion eyewitness must
        # not be propagated as a newly accepted private peer episode.
        if not source_current():
            raise ValueError("Original eyewitness memory changed or expired")
        original_camera = host.memory.get_camera_provenance(
            from_robot, event_id,
        )
        stored = host.memory.remember(
            to_robot,
            source.event_id,
            source.summary,
            kind=source.kind,
            source_robot=source.source_robot,
            witnessed=False,
            observed_at=source.observed_at,
            confidence=source.confidence,
            camera_provenance=original_camera,
            relay_token=relay_token,
            relay_operator_edited=source.operator_edited,
        )
        if not stored:
            # A duplicate is idempotent only if the receiver already has
            # THIS exact secondhand episode. It might instead hold its own
            # eyewitness ID, a different story, or a deletion tombstone.
            prior = host.memory.get_episode(to_robot, source.event_id)
            if prior is None:
                raise ValueError(
                    "Receiving pet deleted or blocked this shared event"
                )
            if not (
                prior.source_robot == source.source_robot
                and prior.witnessed is False
                and prior.kind == source.kind
                and prior.summary == source.summary
                and prior.observed_at == source.observed_at
                and prior.confidence == source.confidence
                and prior.operator_edited is source.operator_edited
                and host.memory.get_camera_provenance(
                    to_robot, source.event_id,
                ) == original_camera
            ):
                raise ValueError(
                    "Receiving pet has a conflicting memory event ID"
                )
        if stored and (
            not sharing_grant_active()
            or not source_current()
        ):
            # The worker survives cancellation of an operator HTTP
            # request. Retract only THIS newly inserted secondhand copy.
            host.memory.retract_peer_copy(
                to_robot, source.event_id, relay_token,
            )
            if not sharing_grant_active():
                return False
            raise ValueError("Original eyewitness memory changed or expired")
        return stored

    stored = await asyncio.to_thread(persist_shared_copy)
    if not sharing_grant_active():
        if stored:
            # A repeated share of a preexisting event must not erase
            # older consent.
            await asyncio.to_thread(
                host.memory.retract_peer_copy,
                to_robot,
                source.event_id,
                relay_token,
            )
        raise ValueError("Fleet sharing consent revoked during peer write")
    # The caller may have been suspended while the source was deleted.
    # Do not return a new share success without one final current read.
    if not await asyncio.to_thread(source_current) or not sharing_grant_active():
        if stored:
            await asyncio.to_thread(
                host.memory.retract_peer_copy,
                to_robot,
                source.event_id,
                relay_token,
            )
        if not sharing_grant_active():
            raise ValueError("Fleet sharing consent revoked during peer write")
        raise ValueError("Original eyewitness memory changed or expired")
    return {
        "from_robot": from_robot,
        "to_robot": to_robot,
        "source_robot": source.source_robot,
        "event_id": source.event_id,
        "stored": stored,
        "witnessed": False,
        "text_only": True,
    }
