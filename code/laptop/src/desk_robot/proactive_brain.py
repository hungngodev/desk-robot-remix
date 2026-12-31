"""Modular proactive deliberation helpers and local read-only tool receipts.

Extends PetController initiative without adding motor permissions, network
agents, or mutable policy shortcuts. Every receipt stays bounded, untrusted,
and explicitly marked `verified_motion=False`, `verified_charging=False`.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

from .brain_arbiter import (
    PRIORITY_HUMAN_SPEECH,
    PRIORITY_INITIATIVE,
    PRIORITY_STOP,
)
from .brain_context import latest_pickup_job, memory_provenance_label
from .config import ModelEndpointConfig, is_local_endpoint
from .json_strict import is_nonnegative_finite_number
from .memory import (
    FICTIONAL_MEMORY_KINDS,
    MemoryStore,
    ProjectRevisionConflict,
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
READ_ONLY_ACTIVE_TOOLS: frozenset[str] = frozenset({"look", "inspect", "recall"})
PRIVATE_CONTEXT_KEYS: frozenset[str] = frozenset({
    "memories",
    "memory_recall",
    "historical_context",
    "conversation_history",
    "prior_dialogue",
    "habits",
    "standing_intents",
    "standing_intent_count",
    "reminders",
    "ideas",
    "preferences",
    "operator_curated_preferences",
    "mac_context",
    "mac_attention_advisory",
    "interaction_cues",
    "recent_sensor_events",
    "recent_user_actions",
    "active_projects",
    "projects",
})
PRIVATE_HISTORY_MARKERS: tuple[str, ...] = (
    "opt-in private past memory",
    *sorted(PRIVATE_CONTEXT_KEYS),
)

TURN_TEXT_LIMIT = 800
_DIALOGUE_CHAR_BUDGET = 12 * 240


def recent_dialogue(
    history: Sequence[object], *, recalled: set[str] | None = None,
) -> list[dict[str, str]]:
    """Keep complete recent messages, evicting the oldest first."""
    remaining = _DIALOGUE_CHAR_BUDGET
    entries = []
    for entry in reversed(history[-12:]):
        if not isinstance(entry, Mapping) or entry.get("role") not in ("user", "assistant"):
            continue
        content = entry.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        text = content.strip()
        if len(text) > remaining:
            break
        if recalled is not None:
            recalled.update(entry.get("recalled", ()))
        entries.append({"role": entry["role"], "content": text})
        remaining -= len(text)
    return entries[::-1]


PROJECT_EDITS = ("update_project", "pause_project", "retire_project")

TOOL_SCHEMAS: dict[ActiveToolName, dict[str, object]] = {
    "look": {
        "description": (
            "Find, see or identify an object with a fresh image. "
            "Use view=virtual_desk for simulated objects. Omit focus to survey "
            "the desk when you have no subject yet."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "view": {
                    "type": "string",
                    "enum": ["selected", "virtual_desk", "webcam"],
                    "description": (
                        "Use virtual_desk for a game, webcam for real surroundings in "
                        "simulation, or selected for the current camera. Never mix locations."
                    ),
                },
                "focus": {
                    "type": ["string", "null"],
                    "maxLength": 80,
                    "description": (
                        "Object label only, including color and noun. "
                        "Exclude possessives and location clues."
                    ),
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
            "Read telemetry only. Battery percentage, voltage, temperature, humidity "
            'or accessory readings require {"target":"aux_status"}. '
            "Use status for safety and ranges, pickup_status for the gripper. "
            "For objects in view use look."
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
            "Two-step local memory lookup: search returns up to three compact episode "
            "snippets, standing intents, and sightings; read fetches full episode details."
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
            "Use trigger_kind timer for a one-shot reminder. Pass due_at in Unix seconds "
            "only for timers. Explicit spoken relative delays are resolved locally. "
            "deadline_at is optional expiry in Unix seconds. "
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
                "due_at": {"type": ["number", "null"], "minimum": 0},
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
        "description": (
            "Only for a new project use op=promote_project with title, summary and "
            "next_experiment (idea_id optional). Use update_project, pause_project or "
            "retire_project with project_id for an existing one. "
            "To keep a unique virtual sighting, pass the preceding look_call_id on creation "
            "or on update_project with project_id. From a survey, "
            "choose one exact selectable_labels entry as observed_label. Use save for ideas."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "op": {
                    "type": "string",
                    "enum": [
                        "promote_project",
                        *PROJECT_EDITS,
                        "save",
                        "revisit",
                        "retire",
                    ],
                },
                "idea_id": {"type": ["string", "null"], "maxLength": 96},
                "summary": {"type": ["string", "null"], "maxLength": 240},
                "context_tags": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 32},
                    "maxItems": 8,
                },
                "extend_ttl_s": {"type": ["number", "null"], "minimum": 60, "maximum": 86400},
                "reconsider_at": {"type": ["number", "null"], "minimum": 0},
                "ttl_s": {"type": ["number", "null"], "minimum": 60, "maximum": 604800},
                "project_id": {"type": ["string", "null"], "maxLength": 96},
                "title": {"type": ["string", "null"], "maxLength": 120},
                "last_verified_step": {"type": ["string", "null"], "maxLength": 240},
                "look_call_id": {"type": ["string", "null"], "maxLength": 64},
                "observed_label": {"type": ["string", "null"], "maxLength": 64},
                "next_experiment": {"type": ["string", "null"], "maxLength": 240},
                "expected_revision": {"type": ["integer", "null"], "minimum": 0},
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


@dataclass(slots=True, eq=False)
class TargetReference:
    """One conversational target and the exact event that introduced it."""

    text: str | None
    source_event_id: str
    permission: Callable[[], bool] | None = field(default=None, repr=False)

    def permitted(self) -> bool:
        return self.permission is None or self.permission()


@dataclass(frozen=True, slots=True)
class TimerQuestion:
    """One local timing question. Only the next generation may answer through remind."""

    task: TargetReference
    generation: int
    owner: tuple[int, int, int, ModelEndpointConfig]
    session_valid: Callable[[], bool] | None
    asked_at: float
    asked_continuous_at: float | None


@dataclass(frozen=True, slots=True)
class VoiceSequence:
    """Producer identity and sequence come from the input adapter, never model arguments."""

    session: str
    sequence: int


@dataclass(frozen=True, slots=True)
class ReminderCorrection:
    intent_id: str
    source_event_id: str
    next_voice: VoiceSequence
    offered_at: float
    continuous_at: float | None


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
    voice: VoiceSequence | None = None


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


ToolResultStatus = Literal["observed", "queued", "refused", "failed", "canceled"]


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
    status: ToolResultStatus = "observed"
    project_result: str | None = None


def _validate_schema_value(key: str, value: object, spec: Mapping[str, object]) -> None:
    raw_type = spec.get("type")
    allowed_types = (
        tuple(raw_type) if isinstance(raw_type, list) else ((raw_type,) if raw_type else ())
    )
    if value is None:
        if "null" in allowed_types:
            return
        raise ValueError(f"{key} must not be null")
    if allowed_types:
        ok_type = False
        for expected in allowed_types:
            if expected == "string" and type(value) is str:
                ok_type = True
            elif expected == "boolean" and type(value) is bool:
                ok_type = True
            elif expected == "integer" and type(value) is int:
                ok_type = True
            elif expected == "number" and type(value) in (int, float):
                ok_type = True
            elif expected == "array" and isinstance(value, list):
                ok_type = True
            elif expected == "object" and isinstance(value, Mapping):
                ok_type = True
        if not ok_type:
            raise ValueError(f"{key} has invalid type")
    if type(value) in (int, float):
        if not math.isfinite(float(value)):
            raise ValueError(f"{key} must be finite")
        if "minimum" in spec and float(value) < float(spec["minimum"]):  # type: ignore[arg-type]
            raise ValueError(f"{key} below minimum")
        if "maximum" in spec and float(value) > float(spec["maximum"]):  # type: ignore[arg-type]
            raise ValueError(f"{key} above maximum")
    if type(value) is str and "maxLength" in spec and len(value) > int(spec["maxLength"]):  # type: ignore[arg-type]
        raise ValueError(f"{key} exceeds maxLength")
    if "enum" in spec and value not in spec["enum"]:  # type: ignore[operator]
        raise ValueError(f"{key} not in allowed enum values")
    if isinstance(value, list):
        if "maxItems" in spec and len(value) > int(spec["maxItems"]):  # type: ignore[arg-type]
            raise ValueError(f"{key} exceeds maxItems")
        item_spec = spec.get("items")
        if isinstance(item_spec, Mapping):
            for idx, item in enumerate(value):
                _validate_schema_value(f"{key}[{idx}]", item, item_spec)
    if isinstance(value, Mapping) and isinstance(spec.get("properties"), Mapping):
        nested_props: Mapping[str, object] = spec["properties"]  # type: ignore[assignment]
        if spec.get("additionalProperties") is False:
            extra = set(value.keys()) - set(nested_props.keys())
            if extra:
                raise ValueError(f"{key} has unexpected properties: {sorted(extra)}")
        for nkey, nval in value.items():
            nspec = nested_props.get(nkey)
            if isinstance(nspec, Mapping):
                _validate_schema_value(f"{key}.{nkey}", nval, nspec)


def _require_nonblank(args: Mapping[str, object], key: str, label: str) -> None:
    val = args.get(key)
    if type(val) is not str or not val.strip():
        raise ValueError(f"{label} requires non-empty {key}")


def requests_project_creation(arguments: Mapping[str, object]) -> bool:
    """A project-shaped save needs a project receipt, even when sent as a temporary idea."""
    op = arguments.get("op", "save")
    fields = ("project_id", "title", "last_verified_step", "next_experiment", "expected_revision")
    return op == "promote_project" or (
        op == "save" and any(arguments.get(key) not in (None, "") for key in fields)
    )


def _project_write(call: ToolCall) -> bool:
    return call.name == "idea" and (
        requests_project_creation(call.arguments)
        or call.arguments.get("op") in PROJECT_EDITS
    )


def _project_effect(call: ToolCall, data: Mapping[str, object]) -> str:
    args = call.arguments
    project = data.get("project_id")
    op = args.get("op")
    revision = data.get("revision")
    effects = [k for k in ("created", "updated", "retired") if k in data]
    if isinstance(project, str) and project.strip() and len(effects) == 1:
        if op == "promote_project" and type(revision) is int and revision > 0:
            if data.get("created") is True:
                if args.get("look_call_id") and (
                    revision != 1 or data.get("observation_recorded") is not True
                ):
                    return "unconfirmed_project_save"
                return "project_created"
            if data.get("created") is False:
                return "project_existing"
        elif project == args.get("project_id"):
            if op == "retire_project" and data.get("retired") is True:
                return "project_retired"
            expected = args.get("expected_revision")
            if (op in ("update_project", "pause_project") and data.get("updated") is True
                    and type(revision) is int and revision > 0
                    and (expected is None or revision == expected + 1)
                    and data.get("state") == ("paused" if op == "pause_project" else "active")
                    and (not args.get("look_call_id") or data.get("observation_recorded") is True)):
                return "project_updated"
    return "unconfirmed_project_save"


class InvestigationBudget:
    """Reserve a decision after private research, within the original turn deadline."""

    def __init__(self, rounds: int | None, *, scheduled: bool) -> None:
        if rounds is not None and (type(rounds) is not int or rounds < 0):
            raise ValueError("max_tool_rounds must be a non-negative integer")
        self.read_tools = READ_ONLY_ACTIVE_TOOLS
        self.reads_left = 3 if scheduled and rounds is None else None
        self.limit = rounds if rounds is not None else (
            self.reads_left + 1 if self.reads_left is not None else 2
        )

    def allows(self, name: str) -> bool:
        return name not in READ_ONLY_ACTIVE_TOOLS or (
            self.reads_left != 0 and name in self.read_tools
        )

    def after_batch(
        self, count: int, calls: Sequence[ToolCall], receipts: list[dict[str, object]],
    ) -> bool:
        if self.reads_left is None:
            return count < self.limit
        # An opening expression spends one research slot, leaving room to
        # observe and save. The next effect still ends the investigation.
        if count == 1 and len(calls) == 1 and calls[0].name == "express" and receipts[-1]["ok"]:
            self.reads_left -= 1
            return True
        if any(call.name not in READ_ONLY_ACTIVE_TOOLS for call in calls):
            self.reads_left = None
            self.limit = 2
            return count < self.limit
        self.reads_left = max(0, self.reads_left - len(calls))
        for row in receipts[-len(calls):]:
            data = row.get("data")
            if (row["name"] == "look" and row["ok"] and isinstance(data, Mapping)
                    and data.get("surveyed_shapes") and data.get("other_views") == []):
                self.read_tools = self.read_tools - {"look"}
        if len(calls) == 1 and len(receipts) >= 2:
            previous, last = receipts[-2:]
            before, after = previous.get("data"), last.get("data")
            if (previous["name"] == last["name"] == "look"
                    and isinstance(before, Mapping) and isinstance(after, Mapping)
                    and after.get("reason") == "unsupported_label"
                    and all(before.get(k) == after.get(k) for k in (
                        "source", "source_epoch", "target", "reason", "scene_labels",
                    ))):
                last["advisory"] = "Repeated unsupported query. No new evidence."
                self.read_tools = self.read_tools - {"look"}
        return count < self.limit


class ProjectWrites:
    """Keep independent project outcomes until the turn settles."""

    def __init__(self) -> None:
        self.created: set[str] = set()
        self.confirmed = 0
        self.failures: dict[tuple[str, ...], str] = {}
        self.uncertain = False

    def record(
        self, calls: Sequence[ToolCall], results: Sequence[ToolResult], generation: int,
    ) -> None:
        receipts = {
            r.call_id: r for r in results
            if r.name == "idea" and r.error != "duplicate_call_id"
            and r.turn_generation == generation
        }
        previous = set(self.failures)
        for call in calls:
            # A refused duplicate cannot borrow the first call's result, even across operations.
            receipt = receipts.pop(call.call_id, None)
            if not _project_write(call):
                continue
            args = call.arguments
            if requests_project_creation(args):
                key = ("create", str(args.get("idea_id") or ""),
                       str(args.get("title") or "").strip(), repr(args.get("look_call_id")),
                       repr(args.get("observed_label")))
            else:
                # A corrected revision may repair the same edit, never a different field
                # or value. Keep refused (possibly non-scalar) inputs safe to compare.
                fields = ("look_call_id", "observed_label", "title", "summary",
                          "last_verified_step", "next_experiment", "reconsider_at")
                key = (str(args["op"]), str(args.get("project_id")),
                       *(repr(args.get(field, ...)) for field in fields))
            reason = "unconfirmed_project_save"
            if receipt and receipt.ok:
                reason = _project_effect(call, receipt.data)
                if reason == "project_created":
                    project_id = str(receipt.data["project_id"])
                    if project_id in self.created:
                        reason = "project_existing"
                    self.created.add(project_id)
            elif receipt and receipt.project_result:
                reason = receipt.project_result
            if receipt and receipt.ok and reason in (
                "project_created", "project_updated", "project_retired",
            ):
                self.confirmed += 1
                if key in previous:
                    self.failures.pop(key, None)
            else:
                self.failures[key] = reason
                self.uncertain |= reason in ("project_write_failed", "unconfirmed_project_save")

    def verified_summary(self, *, quiet: bool) -> str:
        if not self.failures:
            return ""
        if self.confirmed and any(r != "project_existing" for r in self.failures.values()):
            if self.confirmed == len(self.failures) == 1:
                return "I confirmed one project change. I couldn't verify the other."
            return "I confirmed some project changes, but couldn't verify all of them."
        if quiet:
            # Reuse of an existing project needs no interruption.
            return "" if all(r == "project_existing" for r in self.failures.values()) else (
                "The requested idea or project action did not complete."
            )
        if self.created:
            return ("One project was created." if len(self.created) == 1
                    else f"{len(self.created)} projects were created.")
        if all(reason == "project_existing" for reason in self.failures.values()):
            return "No new project was created."
        return "I couldn't verify that the project was saved."


def validate_tool_arguments(
    name: ActiveToolName, arguments: Mapping[str, object],
) -> dict[str, object]:
    """Validate tool arguments against TOOL_SCHEMAS and per-operation requirements."""
    if name not in TOOL_SCHEMAS:
        raise ValueError(f"Unsupported active tool: {name!r}")
    if not isinstance(arguments, Mapping):
        raise ValueError("arguments must be an object")
    schema: Mapping[str, object] = TOOL_SCHEMAS[name]["parameters"]  # type: ignore[assignment]
    props: Mapping[str, object] = schema["properties"]  # type: ignore[assignment]
    if schema.get("additionalProperties") is False:
        extra = set(arguments.keys()) - set(props.keys())
        if extra:
            raise ValueError(f"Unexpected properties: {sorted(extra)}")
    for req_key in schema.get("required", ()):  # type: ignore[union-attr]
        if req_key not in arguments or arguments[req_key] is None:
            raise ValueError(f"Missing required field: {req_key}")
    cleaned = dict(arguments)
    for key, value in cleaned.items():
        field_spec = props.get(key)
        if isinstance(field_spec, Mapping):
            _validate_schema_value(key, value, field_spec)
    if name == "recall":
        op = str(cleaned.get("op") if cleaned.get("op") is not None else "search")
        if op == "read":
            ev_ids = cleaned.get("event_ids")
            if (
                not isinstance(ev_ids, list)
                or not ev_ids
                or not all(type(eid) is str and eid.strip() for eid in ev_ids)
            ):
                raise ValueError("recall op='read' requires non-empty event_ids")
    elif name == "remind":
        op = str(cleaned.get("op") if cleaned.get("op") is not None else "create")
        if op == "create":
            _require_nonblank(cleaned, "trigger_query", "remind op='create'")
            _require_nonblank(cleaned, "message", "remind op='create'")
        elif op in ("update", "cancel"):
            _require_nonblank(cleaned, "intent_id", f"remind op='{op}'")
    elif name == "idea":
        op = str(cleaned.get("op") if cleaned.get("op") is not None else "save")
        if cleaned.get("observed_label") is not None:
            _require_nonblank(cleaned, "observed_label", "idea")
        if cleaned.get("look_call_id") is not None or cleaned.get("observed_label") is not None:
            _require_nonblank(cleaned, "look_call_id", "idea")
            if op == "promote_project":
                if any(cleaned.get(k) is not None for k in ("project_id", "expected_revision")):
                    raise ValueError("A new sighting cannot identify an existing project")
            elif op != "update_project" or type(cleaned.get("expected_revision")) is not int:
                raise ValueError("A sighting requires creation or a revisioned update")
        if op == "save":
            if requests_project_creation(cleaned):
                raise ValueError(
                    "save is temporary only. Nothing stored. Use promote_project with title "
                    "for a new project or update_project with project_id."
                )
            _require_nonblank(cleaned, "summary", "idea op='save'")
        elif op in ("revisit", "retire"):
            _require_nonblank(cleaned, "idea_id", f"idea op='{op}'")
        elif op == "promote_project":
            _require_nonblank(cleaned, "title", "idea op='promote_project'")
        elif op in PROJECT_EDITS:
            _require_nonblank(cleaned, "project_id", f"idea op='{op}'")
    elif name == "approach":
        _require_nonblank(cleaned, "target", "approach")
    return cleaned


def active_tool_inventory() -> list[dict[str, object]]:
    """Derive the canonical 7-tool inventory directly from ACTIVE_TOOLS and TOOL_SCHEMAS."""
    privacy_scopes: dict[ActiveToolName, str] = {
        "look": "camera_consent",
        "inspect": "local_telemetry",
        "recall": "private_local_memory",
        "express": "display_only",
        "remind": "private_local_memory",
        "idea": "private_local_memory",
        "approach": "motion_authority",
    }
    return [
        {
            "name": name,
            "read_only": name in READ_ONLY_ACTIVE_TOOLS,
            "privacy_scope": privacy_scopes[name],
            "description": TOOL_SCHEMAS[name]["description"],
            "parameters": TOOL_SCHEMAS[name]["parameters"],
        }
        for name in ACTIVE_TOOLS
    ]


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
    silence_reason: Literal[
        "model_chose_silence", "private_draft", "empty_model_response", "invalid_speech_response",
    ] = "model_chose_silence"
    project_notice: str = ""
    on_success: Literal["silence", "speak"] | None = None

    def tool_response(self) -> dict[str, object]:
        """Expose settled feedback separately from speech and original planner receipts."""
        response: dict[str, object] = {"tool_results": [dict(item) for item in self.tool_results]}
        if self.project_notice:
            response["project_notice"] = self.project_notice
        return response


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
        self._active_target: TargetReference | None = None
        self._pending_target: tuple[int, TargetReference] | None = None
        self._admitted_target: TargetReference | None = None
        self.timer_question: TimerQuestion | None = None
        self.reminder_correction: ReminderCorrection | None = None
        self._initiative_projects: set[str] = set()
        self._project_sources: set[str] = set()
        self._priority: int = PRIORITY_INITIATIVE
        self._active_turn_priority: int | None = None
        self._active_turn_gen: int = 0
        self._last_accepted_generation = [0] * (PRIORITY_INITIATIVE + 1)
        self._inflight: dict[str, asyncio.Task[ToolResult]] = {}

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def active_target(self) -> str | None:
        target = self.active_target_reference
        return target.text if target is not None else None

    @property
    def active_target_reference(self) -> TargetReference | None:
        target = self._active_target
        return target if target is not None and target.permitted() else None

    @property
    def pending_target(self) -> str | None:
        target = self.pending_target_reference
        return target.text if target is not None else None

    @property
    def pending_target_reference(self) -> TargetReference | None:
        target = self._pending_target[1] if self._pending_target is not None else None
        return target if target is not None and target.permitted() else None

    @property
    def priority(self) -> int:
        return self._priority

    def snapshot(self) -> TurnGeneration:
        return TurnGeneration(
            value=self._generation,
            active_target=self.active_target,
            priority=self._priority,
        )

    def superseded_since(self, generation: int, *, priority: int) -> bool:
        """A later accepted equal/higher-priority edge retires a waiting admission."""
        return any(
            accepted > generation
            for accepted in self._last_accepted_generation[:priority + 1]
        )

    def advance(
        self,
        *,
        priority: int,
        active_target: TargetReference | None = None,
        preserve_target: bool = True,
    ) -> TurnGeneration:
        """Increment generation, cancel obsolete in-flight calls, optionally keep target."""
        # Initiative cannot spend a human correction left by a signal-only interruption.
        if priority != PRIORITY_INITIATIVE:
            self._pending_target = None
        self._admitted_target = None
        self._initiative_projects.clear()
        self._project_sources.clear()
        self._generation += 1
        if PRIORITY_STOP <= priority <= PRIORITY_INITIATIVE:
            self._last_accepted_generation[priority] = self._generation
        self._priority = priority
        self._active_turn_priority = priority
        self._active_turn_gen = self._generation
        # A lower-priority optional turn must not consume the human context.
        if priority != PRIORITY_INITIATIVE:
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
        active_target: TargetReference | None = None,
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
            if self._priority != PRIORITY_INITIATIVE:
                self._pending_target = None
            self._admitted_target = None
            self._initiative_projects.clear()
            self._project_sources.clear()
            self._active_turn_priority = None

    def bind_initiative_projects(self, generation: int, project_ids: Sequence[str]) -> None:
        if self._generation == generation and self._active_turn_priority == PRIORITY_INITIATIVE:
            self._initiative_projects.update(project_ids)

    def retire_project_context(self, project_id: str) -> None:
        """An owner edit supersedes initiative planned from the old revision."""
        if project_id in self._initiative_projects:
            self.interrupt_for_human()

    def bind_project_sources(self, generation: int, sources: set[str]) -> None:
        if self._generation == generation:
            self._project_sources.update(sources)

    def retire_project_sources(self, event_ids: Sequence[str]) -> None:
        if not self._project_sources.isdisjoint(event_ids):
            self.interrupt_for_human()

    def set_active_target(self, generation: int, target: TargetReference | None) -> None:
        """Only the current nonoptional turn can commit conversational context."""
        if self._generation == generation and self._priority != PRIORITY_INITIATIVE:
            self._active_target = target
            self._pending_target = None

    def set_pending_target(self, generation: int, target: TargetReference) -> None:
        if self._generation == generation and self._priority != PRIORITY_INITIATIVE:
            self._pending_target = (generation, target)

    def bind_admitted_target(self, generation: int, target: TargetReference | None) -> None:
        if self._generation == generation:
            self._admitted_target = target

    def retire_forgotten_targets(self, event_ids: Sequence[str]) -> None:
        """Retire the exact target, including a reference held by current planning."""
        pending = self._pending_target[1] if self._pending_target is not None else None
        if self.reminder_correction and self.reminder_correction.source_event_id in event_ids:
            self.reminder_correction = None
        if self.timer_question and self.timer_question.task.source_event_id in event_ids:
            self.timer_question = None
        if (
            self._admitted_target is not None
            and self._admitted_target.source_event_id in event_ids
            and self._pending_target is not None
            and self._pending_target[0] == self._generation
        ):
            # Only the retiring planner's unfinished selection depends on its
            # admitted target. A parked earlier correction retains its owner.
            self._pending_target[1].text = None
        for target in (self._active_target, pending, self._admitted_target):
            if target is not None and target.source_event_id in event_ids:
                target.text = None
        if self._active_target is not None and self._active_target.text is None:
            self._active_target = None
        if pending is not None and pending.text is None:
            self._pending_target = None
        if self._admitted_target is not None and self._admitted_target.text is None:
            self._admitted_target = None
        self.retire_project_sources(event_ids)

    def on_stop(self) -> TurnGeneration:
        """PRIORITY_STOP (0): cancel all in-flight work immediately."""
        self.timer_question = None
        self.reminder_correction = None
        return self.advance(priority=PRIORITY_STOP, preserve_target=True)

    def on_human_speech_onset(self) -> TurnGeneration:
        """PRIORITY_HUMAN_SPEECH (1): cut obsolete audio/tools, preserve active target."""
        pending = self._pending_target
        onset = self.advance(priority=PRIORITY_HUMAN_SPEECH, preserve_target=True)
        self._pending_target = pending
        return onset

    def interrupt_for_human(self) -> None:
        """Cancel obsolete work without reserving a reply for a signal-only interruption."""
        self.on_human_speech_onset()
        self._active_turn_priority = None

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

    def read_only_view(self) -> ActiveToolRegistry:
        return ActiveToolRegistry({
            name: handler for name, handler in self._handlers.items()
            if name in READ_ONLY_ACTIVE_TOOLS
        })

    async def _run_one(
        self,
        call: ToolCall,
        turn: InteractionTurn,
        turn_state: TurnState,
        *,
        endpoint_url: str,
        motion_ready: bool,
        owner_current: Callable[[], bool] | None = None,
    ) -> ToolResult:
        if owner_current is not None and not owner_current():
            return ToolResult(
                call_id=call.call_id, name=call.name,
                turn_generation=call.turn_generation, ok=False,
                error="turn_owner_superseded", status="canceled",
            )
        if call.name == "remind" and not turn.is_directed:
            return ToolResult(
                call_id=call.call_id,
                name=call.name,
                turn_generation=call.turn_generation,
                ok=False,
                error="remind_requires_directed_user_request",
                status="refused",
            )
        if call.name == "approach" and not motion_ready:
            return ToolResult(
                call_id=call.call_id,
                name=call.name,
                turn_generation=call.turn_generation,
                ok=False,
                error="approach_requires_active_motion_and_pose",
                pickup_authorized=False,
                status="refused",
            )
        local_only = call.name == "recall" and not is_local_endpoint(endpoint_url)
        try:
            validated_args = validate_tool_arguments(call.name, call.arguments)
        except ValueError as exc:
            return ToolResult(
                call_id=call.call_id,
                name=call.name,
                turn_generation=call.turn_generation,
                ok=False,
                error=f"invalid_arguments:{exc}"[:160],
                project_result=(
                    "project_invalid_arguments" if _project_write(call) else None
                ),
                local_only=local_only,
                status="refused",
            )
        call = ToolCall(
            call_id=call.call_id,
            name=call.name,
            arguments=validated_args,
            turn_generation=call.turn_generation,
        )
        handler = self._handlers.get(call.name)
        if handler is None:
            return ToolResult(
                call_id=call.call_id,
                name=call.name,
                turn_generation=call.turn_generation,
                ok=False,
                error=f"tool_unavailable:{call.name}",
                local_only=local_only,
                status="failed",
            )
        try:
            payload = await handler(call, turn)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err_msg = str(exc)[:160]
            reason = None
            if _project_write(call):
                if isinstance(exc, ProjectRevisionConflict):
                    reason = exc.reason
                elif err_msg in {"project_paused", "project_not_found_for_robot",
                                 "project_empty_update", "project_observation_unavailable"}:
                    reason = err_msg
                else:
                    reason = "project_write_failed"
            err_status: ToolResultStatus = (
                "canceled" if "superseded" in err_msg else "failed"
            )
            return ToolResult(
                call_id=call.call_id,
                name=call.name,
                turn_generation=call.turn_generation,
                ok=False,
                error=err_msg,
                project_result=reason,
                local_only=local_only,
                status=err_status,
            )
        data = dict(payload) if isinstance(payload, Mapping) else {}
        project_result = _project_effect(call, data) if _project_write(call) else None
        if project_result == "unconfirmed_project_save":
            return ToolResult(
                call_id=call.call_id, name=call.name, turn_generation=call.turn_generation,
                ok=False, error=project_result, project_result=project_result, status="failed",
            )
        result_status: ToolResultStatus = "observed"
        if call.name == "approach":
            # Navigation proposals NEVER authorize pickup or grasping.
            data["pickup_authorized"] = False
            if data.get("dispatched") is True:
                result_status = "queued"
            elif data.get("proposal") is False:
                result_status = "refused"
        elif data.get("requires_mac_confirmation") is True or data.get("status") == "rejected":
            result_status = "refused"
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
            status=result_status,
            project_result=project_result,
        )

    async def execute_batch(
        self,
        calls: Sequence[ToolCall],
        turn: InteractionTurn,
        turn_state: TurnState,
        *,
        seen_call_ids: set[str] | None = None,
        endpoint_url: str = "http://127.0.0.1:11434",
        motion_ready: bool = False,
        owner_current: Callable[[], bool] | None = None,
    ) -> tuple[ToolResult, ...]:
        """Run read-only tools concurrently; discard stale and repeated call IDs."""
        results: list[ToolResult] = []
        bound: list[ToolCall] = []
        if seen_call_ids is None:
            seen_call_ids = set()
        for c in calls:
            if c.call_id in seen_call_ids:
                results.append(
                    ToolResult(
                        call_id=c.call_id,
                        name=c.name,
                        turn_generation=turn_state.generation,
                        ok=False,
                        error="duplicate_call_id",
                        status="refused",
                    )
                )
                continue
            seen_call_ids.add(c.call_id)
            bound.append(
                ToolCall(
                    call_id=c.call_id,
                    name=c.name,
                    arguments=c.arguments,
                    turn_generation=turn_state.generation,
                )
            )
        reads = [c for c in bound if c.name in READ_ONLY_ACTIVE_TOOLS]
        writes = [c for c in bound if c.name not in READ_ONLY_ACTIVE_TOOLS]
        if reads and (owner_current is None or owner_current()):
            tasks = []

            def start_read(call: ToolCall) -> asyncio.Task[ToolResult]:
                task = asyncio.create_task(
                    self._run_one(
                        call,
                        turn,
                        turn_state,
                        endpoint_url=endpoint_url,
                        motion_ready=motion_ready,
                        owner_current=owner_current,
                    )
                )
                turn_state.register_task(call.call_id, task)
                return task

            # Status and AUX share the pet's one bounded head-read owner. Other
            # read-only tools do not use that owner and can run concurrently.
            head_reads = [
                call for call in reads
                if call.name == "inspect"
                and call.arguments.get("target") in ("status", "aux_status")
            ]
            if len(head_reads) < 2:
                head_reads = []

            async def read_head_in_order() -> tuple[ToolResult, ...]:
                group: list[ToolResult] = []
                for call in head_reads:
                    if call.turn_generation != turn_state.generation:
                        break
                    outcome = await start_read(call)
                    group.append(outcome)
                    if outcome.status == "canceled":
                        break
                return tuple(group)

            for call in reads:
                if call not in head_reads:
                    tasks.append(start_read(call))
            if head_reads:
                tasks.append(asyncio.create_task(read_head_in_order()))
            outcomes = await asyncio.gather(*tasks, return_exceptions=True)
            accepted: dict[str, ToolResult] = {}
            for outcome in outcomes:
                for result in outcome if isinstance(outcome, tuple) else (outcome,):
                    if isinstance(result, ToolResult) and turn_state.accept_result(result):
                        accepted[result.call_id] = result
            results.extend(accepted[call.call_id] for call in reads if call.call_id in accepted)
        for call in writes:
            if call.turn_generation != turn_state.generation or (
                owner_current is not None and not owner_current()
            ):
                break
            task = asyncio.create_task(
                self._run_one(
                    call,
                    turn,
                    turn_state,
                    endpoint_url=endpoint_url,
                    motion_ready=motion_ready,
                    owner_current=owner_current,
                )
            )
            turn_state.register_task(call.call_id, task)
            try:
                outcome = await task
            except asyncio.CancelledError:
                # A caller can cancel after the child returned a real receipt,
                # before the await resumes. Preserve only an accepted result;
                # the turn owner propagates caller cancellation after accounting.
                if task.done() and not task.cancelled() and task.exception() is None:
                    completed = task.result()
                    if isinstance(completed, ToolResult) and turn_state.accept_result(completed):
                        results.append(completed)
                break
            if turn_state.accept_result(outcome):
                results.append(outcome)
        return tuple(results)


def _is_hardware(settings: Any) -> bool:
    return getattr(settings, "mode", None) == "hardware"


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


@asynccontextmanager
async def recall_memory_read(
    owner: Any, robot_id: str, *, request_current: Callable[[], bool] | None = None,
) -> AsyncIterator[tuple[MemoryStore, bool, Callable[..., Awaitable[Any]]]]:
    """Own one bounded Recall read scope, including exact episode expansion."""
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
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 1.5

    has_pending = getattr(conversation, "_has_pending_memory_mutations", None)

    def require_current() -> None:
        if loop.time() >= deadline:
            raise TimeoutError
        if request_current is not None and not request_current():
            raise RuntimeError("tool_candidate_superseded")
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

    async def read(fn, *args, **kwargs):
        require_current()
        result = await conversation._run_tracked_memory_read(fn, *args, **kwargs)
        require_current()
        return result

    require_current()
    # Cancellation retires the caller, not a running SQLite worker. Only the
    # current caller may start the next query under the original deadline/grants.
    async with asyncio.timeout_at(deadline):
        yield memory, own_only, read
        require_current()


async def proactive_memory_recall_receipt(
    owner: Any, robot_id: str, query_hint: str = "", *, exclude_event_id: str = "",
    request_current: Callable[[], bool] | None = None,
) -> ProactiveContextReceipt:
    """Read curated facts and topical/recent episodes under live consent fences."""
    settings = getattr(owner, "settings", None)
    clean_query = " ".join(query_hint.split())[:240] if isinstance(query_hint, str) else ""
    clean_exclude = exclude_event_id.strip() if isinstance(exclude_event_id, str) else ""
    async with recall_memory_read(owner, robot_id, request_current=request_current) as (
        memory, own_only, read,
    ):
        speech_scope, time_scope, query = voice_recall_scope(clean_query or None)
        kwargs = {"own_only": own_only, "limit": 4 if query is None and clean_exclude else 3}
        if speech_scope is not None:
            kwargs["speech_scope"] = speech_scope
        if time_scope is not None:
            kwargs["since"], kwargs["until"] = voice_recall_local_window(time.time(), time_scope)
        # Curated preferences are not evidence of past speech or a dated event.
        core = []
        if speech_scope is None and time_scope is None:
            core = await read(memory.core_facts, robot_id, limit=24 if query else 6)
        if query is not None:
            if clean_exclude:
                kwargs["exclude_event_id"] = clean_exclude
            episodes = await read(memory.search, robot_id, query, **kwargs)
        else:
            episodes = await read(memory.recent, robot_id, **kwargs)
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


def proactive_spatial_recall_receipt(
    owner: Any, robot_id: str, *, captured_since_us: int | None = None,
) -> ProactiveContextReceipt:
    """Return origin-scoped sightings; a capture floor requires a current camera stamp."""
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
    require_capture = captured_since_us is not None
    # The first simulated Camera regrant can advance time without changing generation.
    capture_floor_us = (
        captured_since_us if captured_since_us is not None
        else int(getattr(settings, "camera_consent_started_at", 0) * 1_000_000)
    )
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
            or (ev.camera_grant is not None and (
                type(ev.camera_grant) is not int or ev.camera_grant != camera_grant
            ))
            or (hardware and (
                not valid_object_evidence(ev)
                or ev.camera_boot != getattr(rstate, "camera_boot", None)
            ))
            or not is_nonnegative_finite_number(ev.seen_at_wall_s)
        ):
            continue
        captured_us = ev.captured_us if ev.camera_grant is not None else None
        if type(captured_us) is int:
            if (require_capture or not hardware) and captured_us < capture_floor_us:
                continue
        elif require_capture:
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
