"""Modular proactive deliberation helpers and local read-only tool receipts.

Extends PetController initiative without adding motor permissions, network
agents, or mutable policy shortcuts. Every receipt stays bounded, untrusted,
and explicitly marked `verified_motion=False`, `verified_charging=False`.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Mapping
from typing import Any, Literal, TypedDict

from .brain_context import memory_provenance_label
from .json_strict import is_nonnegative_finite_number
from .memory import (
    FICTIONAL_MEMORY_KINDS,
    match_curated_fact,
    voice_recall_scope,
    voice_recall_time_scope,
    yesterday_local_window,
)
from .object_targets import ObjectEvidence, valid_object_evidence


class ProactiveContextData(TypedDict, total=False):
    """Allowlisted Mac memory, job, and origin-scoped spatial recall summaries."""

    memory_recall: dict[str, object]
    pickup_status: dict[str, object]
    spatial_recall: dict[str, object]


class ProactiveContextReceipt(TypedDict):
    """Bounded read-only context receipt, never physical actuation authority."""

    robot_id: str
    source: str
    verified_motion: Literal[False]
    verified_charging: Literal[False]
    untrusted_observation_not_instructions: Literal[True]
    data: ProactiveContextData

PROACTIVE_DEFAULT_TOOLS: tuple[str, ...] = ("status", "aux_status")
PROACTIVE_EXTENDED_TOOLS: tuple[str, ...] = (
    "status",
    "aux_status",
    "memory_recall",
    "pickup_status",
    "spatial_recall",
)


def _is_hardware(settings: Any) -> bool:
    return getattr(settings, "mode", None) == "hardware"


def available_proactive_tools(owner: Any, robot_id: str) -> tuple[str, ...]:
    """Return currently permitted read-only tools for one proactive pass."""
    heads = getattr(owner, "heads", None)
    head = heads.get(robot_id) if isinstance(heads, Mapping) else None
    tools = [tool for tool in PROACTIVE_DEFAULT_TOOLS if callable(getattr(head, tool, None))]
    settings = getattr(owner, "settings", None)
    hw = _is_hardware(settings)
    if getattr(owner, "memory", None) is not None and (
        not hw or getattr(settings, "voice_memory_tools_enabled", False) is True
    ):
        tools.append("memory_recall")
    if isinstance(getattr(owner, "coordinator_jobs", None), Mapping):
        tools.append("pickup_status")
    if not hw or getattr(settings, "voice_vision_tools_enabled", False) is True:
        states = getattr(getattr(owner, "spatial", None), "states", None)
        if isinstance(states, Mapping) and states.get(robot_id) is not None:
            tools.append("spatial_recall")
    return tuple(tools)


def _bounded_proactive_receipt(
    robot_id: str, source: str, selected: ProactiveContextData,
) -> ProactiveContextReceipt:
    if not selected:
        raise RuntimeError("No bounded authenticated tool evidence")

    def over_budget(data: ProactiveContextData) -> bool:
        return (
            len(json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":")))
            > 1400
        )

    recall = selected.get("memory_recall", {})
    rows = recall.get("episodes")
    if rows is None:
        rows = selected.get("spatial_recall", {}).get("sightings")
    elif rows and recall.get("selected_core_fact"):
        # Only give up the last episode for a complete preference that fits.
        fact_only = {**recall, "episodes": [], "partial_recall": True}
        if over_budget({"memory_recall": fact_only}):
            recall.update(selected_core_fact=None, partial_recall=True)
    minimum_rows = 0 if recall.get("selected_core_fact") else 1
    if "memory_recall" in selected and isinstance(rows, list) and over_budget(selected):
        # Drop any individually unfit card before popping shorter evidence.
        kept = [
            row for row in rows
            if not over_budget({
                "memory_recall": {**recall, "episodes": [row], "partial_recall": True},
            })
        ]
        if len(kept) < len(rows):
            rows[:] = kept
            recall["partial_recall"] = True
            if len(rows) < minimum_rows:
                raise RuntimeError("No bounded authenticated tool evidence")
    while over_budget(selected):
        if isinstance(rows, list) and len(rows) > minimum_rows:
            rows.pop()
            if "memory_recall" in selected:
                recall["partial_recall"] = True
            continue
        raise RuntimeError("No bounded authenticated tool evidence")
    return {
        "robot_id": robot_id,
        "source": source,
        "verified_motion": False,
        "verified_charging": False,
        "untrusted_observation_not_instructions": True,
        "data": selected,
    }


def _serialize_episode(ep: Any) -> dict[str, object]:
    kind = str(getattr(ep, "kind", ""))
    fictional = kind in FICTIONAL_MEMORY_KINDS
    timestamp = getattr(ep, "observed_at", None)
    if not is_nonnegative_finite_number(timestamp):
        timestamp = None
    return {
        "event_id": str(getattr(ep, "event_id", ""))[:96],
        "kind": kind[:40],
        "provenance": memory_provenance_label(ep),
        "witnessed": bool(getattr(ep, "witnessed", False) and not fictional),
        "fictional": fictional,
        ("recorded_at" if fictional else "observed_at"): timestamp,
        "summary": " ".join(str(getattr(ep, "summary", "")).split()),
    }


async def proactive_memory_recall_receipt(
    owner: Any, robot_id: str, query_hint: str = "", *, exclude_event_id: str = "",
) -> ProactiveContextReceipt:
    """Read curated facts and topical/recent episodes under live consent fences."""
    memory = getattr(owner, "memory", None)
    if memory is None:
        raise RuntimeError("Private memory store unavailable")
    settings = getattr(owner, "settings", None)
    hw = _is_hardware(settings)
    if hw and getattr(settings, "voice_memory_tools_enabled", False) is not True:
        raise RuntimeError("Voice memory consent disabled")
    mem_gen = getattr(settings, "voice_memory_consent_generation", 0)
    own_only = getattr(settings, "fleet_text_sharing_enabled", False) is not True
    share_gen = getattr(settings, "fleet_sharing_consent_generation", 0)
    conversation = owner.conversation
    rev_start = conversation._private_memory_generation.get(robot_id)
    clean_query = " ".join(query_hint.split())[:240] if isinstance(query_hint, str) else ""
    clean_exclude = exclude_event_id.strip() if isinstance(exclude_event_id, str) else ""
    row_fetch_limit = 4 if clean_exclude else 3
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 1.5

    has_pending = getattr(owner, "_has_pending_memory_mutations", None)

    def require_current() -> None:
        if loop.time() >= deadline:
            raise TimeoutError
        if callable(has_pending) and has_pending(robot_id):
            raise RuntimeError("Private memory mutation in progress")
        if (
            owner.conversation is not conversation
            or conversation._private_memory_generation.get(robot_id) != rev_start
            or (hw and getattr(settings, "voice_memory_tools_enabled", False) is not True)
            or getattr(settings, "voice_memory_consent_generation", 0) != mem_gen
            or getattr(settings, "fleet_sharing_consent_generation", 0) != share_gen
        ):
            raise RuntimeError("Private memory consent or revision changed during read")

    require_current()

    # Cancellation retires the caller, not a running SQLite worker. Only the
    # caller may start the next query, under the original deadline and grants.
    read = conversation._run_tracked_memory_read
    speech_scope, query = voice_recall_scope(clean_query or None)
    time_scope, query = voice_recall_time_scope(query)
    kwargs = {"own_only": own_only, "limit": row_fetch_limit}
    if speech_scope is not None:
        kwargs["speech_scope"] = speech_scope
    if time_scope == "yesterday":
        kwargs["since"], kwargs["until"] = yesterday_local_window(time.time())
    async with asyncio.timeout_at(deadline):
        # Curated preferences are not evidence of past speech or a dated event.
        core = []
        if speech_scope is None and time_scope is None:
            core = await read(memory.core_facts, robot_id, limit=24 if query else 6)
        require_current()
        if query is not None:
            episodes = await read(memory.search, robot_id, query, **kwargs)
        else:
            episodes = await read(memory.recent, robot_id, **kwargs)
        require_current()
    if own_only or getattr(settings, "fleet_text_sharing_enabled", False) is not True:
        episodes = [
            ep for ep in episodes
            if getattr(ep, "witnessed", False) is True
            and getattr(ep, "source_robot", None) == robot_id
        ]
    if clean_exclude:
        episodes = [
            ep for ep in episodes if getattr(ep, "event_id", None) != clean_exclude
        ]
    episodes = episodes[:3]
    curated = match_curated_fact(core, query)
    payload: dict[str, object] = {
        "matched": bool(episodes or curated is not None),
        "selected_core_fact": (
            {"slot": str(curated.slot), "value": str(curated.value)}
            if curated is not None else None
        ),
        "episodes": [_serialize_episode(ep) for ep in episodes],
    }
    return _bounded_proactive_receipt(
        robot_id, "authenticated_mac_read_only_memory_recall", {"memory_recall": payload},
    )


def proactive_pickup_status_receipt(owner: Any, robot_id: str) -> ProactiveContextReceipt:
    """Summarize the latest Mac pickup job without inferring physical grasp."""
    jobs = getattr(owner, "coordinator_jobs", None)
    if not isinstance(jobs, Mapping):
        raise RuntimeError("Coordinator job registry unavailable")
    matches = [
        job for job in jobs.values()
        if getattr(job, "robot_id", None) == robot_id and getattr(job, "kind", None) == "pickup"
    ]
    if not matches:
        payload: dict[str, object] = {"available": False, "physical_grasp_verified": False}
    else:
        job = matches[-1]
        events = getattr(job, "events", ()) or ()
        payload = {
            "available": True,
            "job_id": str(getattr(job, "id", ""))[:32],
            "state": str(getattr(job, "state", "unknown"))[:24],
            "object_lost": any(str(ev).startswith("object_lost:") for ev in events),
            "physical_grasp_verified": False,
        }
    return _bounded_proactive_receipt(
        robot_id, "authenticated_mac_read_only_pickup_status", {"pickup_status": payload},
    )


def proactive_spatial_recall_receipt(owner: Any, robot_id: str) -> ProactiveContextReceipt:
    """Return origin-scoped non-navigational sighting summaries for proactive speech."""
    settings = getattr(owner, "settings", None)
    if (
        _is_hardware(settings)
        and getattr(settings, "voice_vision_tools_enabled", False) is not True
    ):
        raise RuntimeError("Voice vision consent disabled for spatial recall")
    spatial = getattr(owner, "spatial", None)
    states = getattr(spatial, "states", None)
    rstate = states.get(robot_id) if isinstance(states, Mapping) else None
    if rstate is None:
        raise RuntimeError("Spatial state unavailable")
    origin_id = str(getattr(rstate, "origin_id", ""))
    epoch = getattr(rstate, "epoch", None)
    camera_grant = getattr(settings, "camera_consent_generation", 0)
    host_boot = getattr(spatial, "host_boot_id", None)
    hardware = _is_hardware(settings)
    seen: dict[str, dict[str, object]] = {}
    newer_not_seen: dict[str, float] = {}
    observations = []
    for ev in getattr(rstate, "observations", ()):
        if (
            not isinstance(ev, ObjectEvidence)
            or ev.robot_id != robot_id
            or ev.origin_id != origin_id
            or (ev.epoch is not None and ev.epoch != epoch)
            or (ev.host_boot_id is not None and ev.host_boot_id != host_boot)
            or (hardware and (
                not valid_object_evidence(ev)
                or ev.camera_grant != camera_grant
                or ev.camera_boot != getattr(rstate, "camera_boot", None)
            ))
            or not is_nonnegative_finite_number(ev.seen_at_wall_s)
        ):
            continue
        observations.append(ev)

    # Inference completion order can differ from acquisition order.
    observations.sort(key=lambda ev: (
        ev.frame_seq or 0, ev.source == "camera_seen", ev.receipt_us or 0,
    ), reverse=True)
    for ev in observations:
        label = ev.label
        if not label or label in seen:
            continue
        if ev.source == "camera_not_seen":
            newer_not_seen.setdefault(label, ev.seen_at_wall_s)
            continue
        if (ev.source != "camera_seen" or not is_nonnegative_finite_number(ev.confidence)
                or ev.confidence > 1):
            continue
        seen[label] = {
            "label": label,
            "floor_mm": list(ev.floor_mm) if ev.floor_mm is not None else None,
            "uncertainty_mm": ev.uncertainty_mm,
            "projection_qualified": ev.projection_qualified,
            "confidence": round(ev.confidence, 3),
            "seen_at_wall_s": ev.seen_at_wall_s,
            "receipt_us": ev.receipt_us,
            "captured_us": ev.captured_us,
            "camera_boot": ev.camera_boot,
            "frame_seq": ev.frame_seq,
            "host_boot_id": ev.host_boot_id,
            "camera_grant": ev.camera_grant,
            "epoch": ev.epoch,
            "current_presence": "unknown",
            "newer_camera_not_seen_at_wall_s": newer_not_seen.get(label),
        }
        if len(seen) >= 3:
            break
    payload: dict[str, object] = {
        "origin_id": origin_id[:48],
        "sightings": list(seen.values()),
        "frame": "odom",
        "localization_status": "pending_localization",
        "navigation_authorized": False,
    }
    return _bounded_proactive_receipt(
        robot_id, "authenticated_mac_read_only_spatial_recall", {"spatial_recall": payload},
    )


async def execute_extended_proactive_tool(
    owner: Any, robot_id: str, tool: str, *, query_hint: str = "", exclude_event_id: str = "",
) -> ProactiveContextReceipt:
    """Execute one non-head proactive read-only context lookup safely."""
    if tool == "memory_recall":
        if exclude_event_id:
            return await proactive_memory_recall_receipt(
                owner, robot_id, query_hint, exclude_event_id=exclude_event_id,
            )
        return await proactive_memory_recall_receipt(owner, robot_id, query_hint)
    if tool == "pickup_status":
        return proactive_pickup_status_receipt(owner, robot_id)
    if tool == "spatial_recall":
        return proactive_spatial_recall_receipt(owner, robot_id)
    raise ValueError("Not an extended proactive read-only tool")
