"""Modular proactive deliberation helpers and local read-only tool receipts.

Extends PetController initiative without adding motor permissions, network
agents, or mutable policy shortcuts. Every receipt stays bounded, untrusted,
and explicitly marked `verified_motion=False`, `verified_charging=False`.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Literal, TypedDict

from .brain_context import memory_provenance_label
from .json_strict import is_nonnegative_finite_number
from .memory import FICTIONAL_MEMORY_KINDS, match_curated_fact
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


def available_proactive_tools(owner: Any, _robot_id: str) -> tuple[str, ...]:
    """Return currently permitted read-only tools for one proactive pass."""
    tools: list[str] = list(PROACTIVE_DEFAULT_TOOLS)
    settings = getattr(owner, "settings", None)
    hw = _is_hardware(settings)
    if getattr(owner, "memory", None) is not None and (
        not hw or getattr(settings, "voice_memory_tools_enabled", False) is True
    ):
        tools.append("memory_recall")
    if isinstance(getattr(owner, "coordinator_jobs", None), Mapping):
        tools.append("pickup_status")
    if getattr(owner, "spatial", None) is not None and (
        not hw or getattr(settings, "voice_vision_tools_enabled", False) is True
    ):
        tools.append("spatial_recall")
    return tuple(tools)


def invoke_proactive_decision(
    decide: Callable[..., Awaitable[dict]],
    history: list[dict[str, Any]],
    *,
    tools: Sequence[str] | None,
) -> Awaitable[dict]:
    """Call decide(history[, tools=...]) while preserving 1-arg test doubles."""
    try:
        params = inspect.signature(decide).parameters
    except (TypeError, ValueError):
        return decide(history)
    accepts_tools = "tools" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    if accepts_tools:
        bound = None if tools is None else tuple(tools)
        return decide(history, tools=bound)
    return decide(history)


def _bounded_proactive_receipt(
    robot_id: str, source: str, selected: ProactiveContextData,
) -> ProactiveContextReceipt:
    encoded = json.dumps(selected, ensure_ascii=True, allow_nan=False)
    if not selected or len(encoded) > 1400:
        raise RuntimeError("No bounded authenticated tool evidence")
    return {
        "robot_id": robot_id,
        "source": source,
        "verified_motion": False,
        "verified_charging": False,
        "untrusted_observation_not_instructions": True,
        "data": selected,
    }


def _call_memory_query(
    method: Callable[..., Any], robot_id: str, query: str | None, *, own_only: bool, limit: int,
) -> Any:
    try:
        accepts_own = "own_only" in inspect.signature(method).parameters
    except (TypeError, ValueError):
        accepts_own = False
    kwargs = {"own_only": True} if own_only and accepts_own else {}
    if query is None:
        return method(robot_id, limit=limit, **kwargs)
    return method(robot_id, query, limit=limit, **kwargs)


def _serialize_episode(ep: Any) -> dict[str, object]:
    kind = str(getattr(ep, "kind", ""))
    fictional = kind in FICTIONAL_MEMORY_KINDS
    return {
        "event_id": str(getattr(ep, "event_id", ""))[:96],
        "kind": kind[:40],
        "provenance": memory_provenance_label(ep),
        "witnessed": bool(getattr(ep, "witnessed", False) and not fictional),
        "fictional": fictional,
        "summary": " ".join(str(getattr(ep, "summary", "")).split())[:140],
    }


async def proactive_memory_recall_receipt(
    owner: Any, robot_id: str, query_hint: str = "",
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
    share_start = bool(getattr(settings, "fleet_text_sharing_enabled", True))
    share_gen = getattr(settings, "fleet_sharing_consent_generation", 0)
    rev_map = getattr(getattr(owner, "conversation", None), "_private_memory_generation", None)
    rev_start = rev_map.get(robot_id) if isinstance(rev_map, Mapping) else None
    clean_query = " ".join(query_hint.split())[:240] if isinstance(query_hint, str) else ""
    own_only = hw and not share_start

    def _read() -> tuple[list[Any], list[Any]]:
        core = memory.core_facts(robot_id, limit=6)
        episodes = (
            _call_memory_query(memory.search, robot_id, clean_query, own_only=own_only, limit=3)
            if clean_query else []
        )
        if not episodes:
            episodes = _call_memory_query(
                memory.recent, robot_id, None, own_only=own_only, limit=3,
            )
        return list(core), list(episodes)

    core, episodes = await asyncio.wait_for(asyncio.to_thread(_read), timeout=1.5)
    rev_after_map = getattr(
        getattr(owner, "conversation", None), "_private_memory_generation", None,
    )
    rev_after = rev_after_map.get(robot_id) if isinstance(rev_after_map, Mapping) else None
    if (
        (hw and getattr(settings, "voice_memory_tools_enabled", False) is not True)
        or getattr(settings, "voice_memory_consent_generation", 0) != mem_gen
        or getattr(settings, "fleet_sharing_consent_generation", 0) != share_gen
        or rev_after != rev_start
    ):
        raise RuntimeError("Private memory consent or revision changed during read")
    if hw and not (share_start and getattr(settings, "fleet_text_sharing_enabled", False)):
        episodes = [
            ep for ep in episodes
            if getattr(ep, "witnessed", False) is True
            and getattr(ep, "source_robot", None) == robot_id
        ]
    curated = match_curated_fact(core, clean_query or None)
    payload: dict[str, object] = {
        "matched": bool(episodes or curated is not None),
        "selected_core_fact": (
            {"slot": str(curated.slot), "value": str(curated.value)[:120]}
            if curated is not None else None
        ),
        "episodes": [_serialize_episode(ep) for ep in episodes[:3]],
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
    for ev in reversed(getattr(rstate, "observations", ())):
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
        label = ev.label.strip()[:40]
        key = label.lower()
        if not key or key in seen:
            continue
        if ev.source == "camera_not_seen":
            newer_not_seen.setdefault(key, ev.seen_at_wall_s)
            continue
        if (ev.source != "camera_seen" or not is_nonnegative_finite_number(ev.confidence)
                or ev.confidence > 1):
            continue
        seen[key] = {
            "label": label,
            "floor_mm": list(ev.floor_mm) if ev.floor_mm is not None else None,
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
            "newer_camera_not_seen_at_wall_s": newer_not_seen.get(key),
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
    owner: Any, robot_id: str, tool: str, *, query_hint: str = "",
) -> ProactiveContextReceipt:
    """Execute one non-head proactive read-only context lookup safely."""
    if tool == "memory_recall":
        return await proactive_memory_recall_receipt(owner, robot_id, query_hint)
    if tool == "pickup_status":
        return proactive_pickup_status_receipt(owner, robot_id)
    if tool == "spatial_recall":
        return proactive_spatial_recall_receipt(owner, robot_id)
    raise ValueError("Not an extended proactive read-only tool")
