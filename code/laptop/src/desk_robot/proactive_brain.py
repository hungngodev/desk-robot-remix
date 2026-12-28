"""Modular proactive deliberation helpers and local read-only tool receipts.

Extends PetController initiative without adding motor permissions, network
agents, or mutable policy shortcuts. Every receipt stays bounded, untrusted,
and explicitly marked `verified_motion=False`, `verified_charging=False`.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

from .brain_arbiter import (
    PRIORITY_HUMAN_SPEECH,
    PRIORITY_INITIATIVE,
    PRIORITY_STOP,
    PRIORITY_TOOL_REPLY,
)
from .brain_context import latest_pickup_job, memory_provenance_label
from .config import is_local_endpoint
from .json_strict import is_nonnegative_finite_number
from .memory import (
    FICTIONAL_MEMORY_KINDS,
    match_curated_fact,
    voice_recall_local_window,
    voice_recall_scope,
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

# --- Unified Single-Pet Brain Core Contracts ---

ActiveToolName = Literal[
    "look", "inspect", "recall", "express", "remind", "idea", "approach",
]
ACTIVE_TOOLS: tuple[ActiveToolName, ...] = (
    "look",
    "inspect",
    "recall",
    "express",
    "remind",
    "idea",
    "approach",
)
_READ_ONLY_ACTIVE_TOOLS: frozenset[str] = frozenset({"look", "inspect", "recall"})
PRIVATE_CONTEXT_KEYS: frozenset[str] = frozenset({
    "memories",
    "memory_recall",
    "historical_context",
    "conversation_history",
    "habits",
    "standing_intents",
    "reminders",
    "ideas",
    "preferences",
    "operator_curated_preferences",
    "mac_context",
    "mac_attention_advisory",
    "interaction_cues",
    "recent_user_actions",
})
PRIVATE_HISTORY_MARKERS: tuple[str, ...] = (
    "opt-in private past memory",
    *sorted(PRIVATE_CONTEXT_KEYS),
)

TOOL_SCHEMAS: dict[ActiveToolName, dict[str, object]] = {
    "look": {
        "description": (
            "Capture a fresh frame from the robot camera and optionally ask "
            "the local VLM a visual question."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "focus": {
                    "type": ["string", "null"],
                    "maxLength": 80,
                    "description": "Optional object or region to focus on.",
                },
                "question": {
                    "type": ["string", "null"],
                    "maxLength": 280,
                    "description": "Optional visual question for the local VLM.",
                },
            },
            "additionalProperties": False,
        },
    },
    "inspect": {
        "description": (
            "Read-only check of live robot hardware or job telemetry "
            "(status, aux_status, or pickup_status) before stating any "
            "battery, voltage, sensor, dock, or pickup fact."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "enum": ["status", "aux_status", "pickup_status"],
                    "description": "Bounded read-only telemetry target to inspect.",
                },
            },
            "required": ["target"],
            "additionalProperties": False,
        },
    },
    "recall": {
        "description": (
            "Two-step local memory lookup: search returns compact snippets, "
            "standing intents, and sightings; read fetches full episode details."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["search", "read"], "default": "search"},
                "scope": {
                    "type": "string",
                    "enum": ["all", "memory", "spatial"],
                    "default": "all",
                    "description": (
                        "Recall scope: all (memory + spatial), memory only, or spatial only."
                    ),
                },
                "query": {
                    "type": ["string", "null"],
                    "maxLength": 240,
                    "description": "Search query for op='search'.",
                },
                "event_ids": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 96},
                    "maxItems": 10,
                    "description": "Episode IDs to expand for op='read'.",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
            },
            "additionalProperties": False,
        },
    },
    "express": {
        "description": (
            "Update the robot's OLED face mood and optionally push compact "
            "idle expression timing."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "mood": {
                    "type": "string",
                    "enum": ["neutral", "happy", "thinking", "surprised"],
                },
                "style_update": {
                    "type": ["object", "null"],
                    "properties": {
                        "blink_cadence_s": {"type": "number", "minimum": 1.5, "maximum": 12.0},
                        "gaze_curiosity": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                        "resting_mood": {
                            "type": "string",
                            "enum": ["neutral", "happy", "thinking", "surprised"],
                        },
                    },
                    "additionalProperties": False,
                },
            },
            "required": ["mood"],
            "additionalProperties": False,
        },
    },
    "remind": {
        "description": (
            "Manage standing reminders (create, update, cancel, or list). "
            "Requires a directed user request."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "op": {
                    "type": "string",
                    "enum": ["create", "update", "cancel", "list"],
                    "default": "create",
                },
                "intent_id": {"type": ["string", "null"], "maxLength": 96},
                "trigger_kind": {"type": "string", "maxLength": 64, "default": "observation"},
                "trigger_query": {"type": ["string", "null"], "maxLength": 240},
                "message": {"type": ["string", "null"], "maxLength": 240},
                "deadline_at": {"type": ["number", "null"], "minimum": 0},
                "scope": {"type": "string", "enum": ["private", "shared"], "default": "private"},
                "identity_uncertain": {"type": "boolean", "default": False},
                "bystander_present": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    "idea": {
        "description": "Save, revisit, or retire a short-lived local idea or thought.",
        "parameters": {
            "type": "object",
            "properties": {
                "op": {
                    "type": "string",
                    "enum": ["save", "revisit", "retire"],
                    "default": "save",
                },
                "idea_id": {"type": ["string", "null"], "maxLength": 96},
                "summary": {"type": ["string", "null"], "maxLength": 240},
                "context_tags": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 32},
                    "maxItems": 8,
                },
                "extend_ttl_s": {"type": ["number", "null"], "minimum": 60, "maximum": 86400},
            },
            "additionalProperties": False,
        },
    },
    "approach": {
        "description": (
            "Plan and, when motion is active with an anchored pose, run a "
            "bounded navigation approach to a target. Never authorizes pickup."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "maxLength": 80},
                "max_steps": {"type": ["integer", "null"], "minimum": 1, "maximum": 12},
            },
            "required": ["target"],
            "additionalProperties": False,
        },
    },
}


@dataclass(frozen=True, slots=True)
class TurnGeneration:
    """Monotonic turn fence preserving active interaction target across barge-in."""

    value: int
    active_target: str | None = None
    priority: int = PRIORITY_INITIATIVE


@dataclass(frozen=True, slots=True)
class InteractionTurn:
    """One normalized human, pet, tool, or sensory turn."""

    robot_id: str
    turn_generation: int
    role: Literal["human", "observation", "initiative", "pet", "tool", "event"]
    text: str
    priority: int = PRIORITY_HUMAN_SPEECH
    active_target: str | None = None
    is_directed: bool = False
    source_event_id: str | None = None
    device_session_id: str | None = None


@dataclass(frozen=True, slots=True)
class ToolCall:
    """Structured call targeting one of the 7 active brain tools."""

    call_id: str
    name: ActiveToolName
    arguments: Mapping[str, object] = field(default_factory=dict)
    turn_generation: int = 0

    def __post_init__(self) -> None:
        if self.name not in ACTIVE_TOOLS:
            raise ValueError(f"Unsupported active tool: {self.name!r}")


@dataclass(frozen=True, slots=True)
class ToolResult:
    """Generation-tagged tool output; stale generations must be discarded."""

    call_id: str
    name: ActiveToolName
    turn_generation: int
    ok: bool
    data: Mapping[str, object] = field(default_factory=dict)
    error: str | None = None
    local_only: bool = False
    verified_motion: bool = False
    verified_charging: bool = False
    pickup_authorized: bool = False


@dataclass(frozen=True, slots=True)
class BrainDecision:
    """Unified output contract shared by real model endpoints and SimulatedChat."""

    action: Literal["silence", "speak", "tool"]
    text: str = ""
    mood: str = "none"
    tool_calls: tuple[ToolCall, ...] = ()
    active_target: str | None = None
    turn_generation: int = 0
    tool_results: tuple[dict[str, object], ...] = ()


def redact_context_for_endpoint(
    context: Mapping[str, object],
    *,
    endpoint_url: str,
) -> dict[str, object]:
    """Strip private memories, habits, and Mac context for remote model endpoints."""
    if is_local_endpoint(endpoint_url):
        return dict(context)
    cleaned = {
        key: value
        for key, value in context.items()
        if key not in PRIVATE_CONTEXT_KEYS
    }
    cleaned["privacy_fenced"] = True
    return cleaned


class TurnState:
    """Tracks monotonic turn_generation, active target, and in-flight tool cancellation."""

    def __init__(self) -> None:
        self._generation = 0
        self._active_target: str | None = None
        self._priority: int = PRIORITY_INITIATIVE
        self._active_turn_priority: int | None = None
        self._active_turn_gen: int = 0
        self._inflight: dict[str, asyncio.Task[ToolResult]] = {}

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def active_target(self) -> str | None:
        return self._active_target

    @property
    def priority(self) -> int:
        return self._priority

    def snapshot(self) -> TurnGeneration:
        return TurnGeneration(
            value=self._generation,
            active_target=self._active_target,
            priority=self._priority,
        )

    def advance(
        self,
        *,
        priority: int,
        active_target: str | None = None,
        preserve_target: bool = True,
    ) -> TurnGeneration:
        """Increment generation, cancel obsolete in-flight calls, optionally keep target."""
        self._generation += 1
        self._priority = priority
        self._active_turn_priority = priority
        self._active_turn_gen = self._generation
        if active_target is not None:
            self._active_target = active_target
        elif not preserve_target:
            self._active_target = None
        self.cancel_inflight()
        return self.snapshot()

    def try_advance(
        self,
        *,
        priority: int,
        active_target: str | None = None,
        preserve_target: bool = True,
    ) -> TurnGeneration | None:
        """Advance only if no higher-priority turn is currently active."""
        if self._active_turn_priority is not None and priority > self._active_turn_priority:
            return None
        return self.advance(
            priority=priority,
            active_target=active_target,
            preserve_target=preserve_target,
        )

    def finish(self, generation: int) -> None:
        """Release the active-turn priority lock once `generation` exits."""
        if self._active_turn_gen == generation:
            self._active_turn_priority = None

    def set_active_target(self, generation: int, target: str | None) -> None:
        """Update active target only if `generation` is still current."""
        if self._generation == generation:
            self._active_target = target

    def on_stop(self) -> TurnGeneration:
        """PRIORITY_STOP (0): cancel all in-flight work immediately."""
        return self.advance(priority=PRIORITY_STOP, preserve_target=True)

    def on_human_speech_onset(self) -> TurnGeneration:
        """PRIORITY_HUMAN_SPEECH (1): cut obsolete audio/tools, preserve active target."""
        return self.advance(priority=PRIORITY_HUMAN_SPEECH, preserve_target=True)

    def on_tool_reply(self, *, active_target: str | None = None) -> TurnGeneration:
        return self.advance(
            priority=PRIORITY_TOOL_REPLY,
            active_target=active_target,
            preserve_target=True,
        )

    def register_task(self, call_id: str, task: asyncio.Task[ToolResult]) -> None:
        self._inflight[call_id] = task

        def _cleanup(done: asyncio.Task[ToolResult]) -> None:
            if self._inflight.get(call_id) is done:
                self._inflight.pop(call_id, None)
            if not done.cancelled():
                done.exception()

        task.add_done_callback(_cleanup)

    def cancel_inflight(self) -> int:
        tasks = list(self._inflight.values())
        self._inflight.clear()
        for task in tasks:
            if not task.done():
                task.cancel()
        return len(tasks)

    def accept_result(self, result: ToolResult) -> bool:
        """Strictly discard late results from superseded turn generations."""
        return result.turn_generation == self._generation


ActiveToolHandler = Callable[[ToolCall, InteractionTurn], Awaitable[Mapping[str, object]]]


class ActiveToolRegistry:
    """Unified registry and concurrent read executor for the 7 active brain tools."""

    def __init__(self, handlers: Mapping[ActiveToolName, ActiveToolHandler] | None = None) -> None:
        self._handlers: dict[ActiveToolName, ActiveToolHandler] = dict(handlers or {})

    def register(self, name: ActiveToolName, handler: ActiveToolHandler) -> None:
        if name not in ACTIVE_TOOLS:
            raise ValueError(f"Unsupported active tool: {name!r}")
        self._handlers[name] = handler

    @property
    def available(self) -> tuple[ActiveToolName, ...]:
        return tuple(name for name in ACTIVE_TOOLS if name in self._handlers)

    async def _run_one(
        self,
        call: ToolCall,
        turn: InteractionTurn,
        turn_state: TurnState,
        *,
        endpoint_url: str,
        motion_ready: bool,
    ) -> ToolResult:
        if call.name == "remind" and not turn.is_directed:
            return ToolResult(
                call_id=call.call_id,
                name=call.name,
                turn_generation=call.turn_generation,
                ok=False,
                error="remind_requires_directed_user_request",
            )
        if call.name == "approach" and not motion_ready:
            return ToolResult(
                call_id=call.call_id,
                name=call.name,
                turn_generation=call.turn_generation,
                ok=False,
                error="approach_requires_active_motion_and_pose",
                pickup_authorized=False,
            )
        local_only = call.name == "recall" and not is_local_endpoint(endpoint_url)
        handler = self._handlers.get(call.name)
        if handler is None:
            return ToolResult(
                call_id=call.call_id,
                name=call.name,
                turn_generation=call.turn_generation,
                ok=False,
                error=f"tool_unavailable:{call.name}",
                local_only=local_only,
            )
        try:
            payload = await handler(call, turn)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return ToolResult(
                call_id=call.call_id,
                name=call.name,
                turn_generation=call.turn_generation,
                ok=False,
                error=str(exc)[:160],
                local_only=local_only,
            )
        data = dict(payload) if isinstance(payload, Mapping) else {}
        if call.name == "approach":
            # Navigation proposals NEVER authorize pickup or grasping.
            data["pickup_authorized"] = False
        return ToolResult(
            call_id=call.call_id,
            name=call.name,
            turn_generation=call.turn_generation,
            ok=True,
            data=data,
            local_only=local_only,
            verified_motion=False,
            verified_charging=False,
            pickup_authorized=False,
        )

    async def execute_batch(
        self,
        calls: Sequence[ToolCall],
        turn: InteractionTurn,
        turn_state: TurnState,
        *,
        endpoint_url: str = "http://127.0.0.1:11434",
        motion_ready: bool = False,
    ) -> tuple[ToolResult, ...]:
        """Run read-only tools concurrently; discard any result from a stale generation."""
        bound = [
            ToolCall(
                call_id=c.call_id,
                name=c.name,
                arguments=c.arguments,
                turn_generation=turn_state.generation,
            )
            for c in calls
        ]
        reads = [c for c in bound if c.name in _READ_ONLY_ACTIVE_TOOLS]
        writes = [c for c in bound if c.name not in _READ_ONLY_ACTIVE_TOOLS]
        results: list[ToolResult] = []
        if reads:
            tasks = []
            for call in reads:
                task = asyncio.create_task(
                    self._run_one(
                        call,
                        turn,
                        turn_state,
                        endpoint_url=endpoint_url,
                        motion_ready=motion_ready,
                    )
                )
                turn_state.register_task(call.call_id, task)
                tasks.append(task)
            outcomes = await asyncio.gather(*tasks, return_exceptions=True)
            for outcome in outcomes:
                if isinstance(outcome, ToolResult) and turn_state.accept_result(outcome):
                    results.append(outcome)
        for call in writes:
            if call.turn_generation != turn_state.generation:
                break
            task = asyncio.create_task(
                self._run_one(
                    call,
                    turn,
                    turn_state,
                    endpoint_url=endpoint_url,
                    motion_ready=motion_ready,
                )
            )
            turn_state.register_task(call.call_id, task)
            try:
                outcome = await task
            except asyncio.CancelledError:
                break
            if turn_state.accept_result(outcome):
                results.append(outcome)
        return tuple(results)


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
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 1.5

    has_pending = getattr(conversation, "_has_pending_memory_mutations", None)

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
    speech_scope, time_scope, query = voice_recall_scope(clean_query or None)
    kwargs = {"own_only": own_only, "limit": 4 if query is None and clean_exclude else 3}
    if speech_scope is not None:
        kwargs["speech_scope"] = speech_scope
    if time_scope is not None:
        kwargs["since"], kwargs["until"] = voice_recall_local_window(time.time(), time_scope)
    async with asyncio.timeout_at(deadline):
        # Curated preferences are not evidence of past speech or a dated event.
        core = []
        if speech_scope is None and time_scope is None:
            core = await read(memory.core_facts, robot_id, limit=24 if query else 6)
        require_current()
        if query is not None:
            if clean_exclude:
                kwargs["exclude_event_id"] = clean_exclude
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
    if clean_exclude and query is None:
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
    job = latest_pickup_job(jobs.values(), robot_id)
    if job is None:
        payload: dict[str, object] = {"available": False, "physical_grasp_verified": False}
    else:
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
        return await proactive_memory_recall_receipt(
            owner, robot_id, query_hint, exclude_event_id=exclude_event_id,
        )
    if tool == "pickup_status":
        return proactive_pickup_status_receipt(owner, robot_id)
    if tool == "spatial_recall":
        return proactive_spatial_recall_receipt(owner, robot_id)
    raise ValueError("Not an extended proactive read-only tool")
