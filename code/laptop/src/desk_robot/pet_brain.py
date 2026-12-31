"""Cohesive single-pet brain turn, active tools, standing intents, and check-ins.

Extracted from `pet.py` so `PetController` stays a clean delegation surface while
keeping hardware safety, privacy fences, and atomic SQLite CAS checks explicit.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import sqlite3
import time
import unicodedata
import uuid
import weakref
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any

from . import memory as _memory
from .brain_arbiter import (
    HEAD_READ_ONLY_RECEIPT_SOURCES,
    PRIORITY_HUMAN_SPEECH,
    PRIORITY_INITIATIVE,
    PRIORITY_STOP,
    approach_status_reply,
    desk_sighting_reply,
    missing_battery_reading,
    power_claim_receipts,
    proactive_unverified_action_claim,
    visual_search_label,
)
from .brain_context import memory_provenance_label
from .config import is_local_endpoint, mac_local_hhmm
from .expression_policy import ExpressionStyle, model_mood_event
from .memory import (
    CONFIRMED_SPEECH_OUTCOMES,
    BehaviorConstraints,
    StandingIntent,
)
from .memory_worker import DIRECTED_TERMINAL_SOURCE, MemoryWriteBackpressure
from .operations import OperationError
from .pet_proactive import (
    NoFreshProactiveEvidence,
    UnreachableProactiveAux,
    record_non_speak_decision,
    unavailable_proactive_aux,
)
from .proactive_brain import (
    PROJECT_EDITS,
    READ_ONLY_ACTIVE_TOOLS,
    TURN_TEXT_LIMIT,
    ActiveToolRegistry,
    BrainDecision,
    InteractionTurn,
    InvestigationBudget,
    ProjectWrites,
    ReminderCorrection,
    TargetReference,
    TimerQuestion,
    ToolCall,
    ToolResult,
    TurnState,
    proactive_memory_recall_receipt,
    proactive_pickup_status_receipt,
    proactive_spatial_recall_receipt,
    recall_memory_read,
    recent_dialogue,
    redact_context_for_endpoint,
)
from .sensor_event_contract import (
    DIRECT_INTERACTION_KINDS,
    EXTERNAL_SOUND_REPORT,
    PHYSICAL_INITIATIVE_KINDS,
    SOUND_EVENT_KINDS,
    TOUCH_EVENT_KINDS,
    ExternalSoundReport,
    aux_claim_quantity,
    aux_quantity_timing,
    current_aux_quantity_age,
    is_int_in_range,
    project_current_aux_quantities,
)
from .simulator import LocalVirtualSpeaker
from .sleep_clock import continuous_monotonic, is_valid_clock_sample, validate_elapsed_with_sleep
from .speech_adapters import KokoroHeadSpeaker, OllamaChat, SpeechPermissionRevoked
from .spoken_requests import (
    SpokenTimer,
    UnclearReminderTime,
    parse_spoken_reminder,
    parse_timed_quiet_duration_s,
    parse_timer_answer,
    strip_spoken_address,
)
from .transport import HeadError
from .virtual_desk import ground_desk_view
from .vision import VISION_ABSTENTION, OllamaScene, SceneChange

logger = logging.getLogger(__name__)
_EVENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,96}$")
_DISCREET_CHECKIN_MESSAGE = "Did you catch my earlier reminder?"
_LOCAL_RECALL_CUE_RE = re.compile(
    r"\b(?:remember|recall|saved memory|my memories|what did i say|what did we talk|"
    r"standing reminder|my reminders|earlier today|yesterday)\b",
    re.I,
)
_MAX_HISTORY_TURNS = 20
_MAX_COMPLETED_TURNS_PER_ROBOT = 128
_UNSET = object()
_IDIOM_IT_RE = re.compile(
    r"\b(?:what time is it|what day is it|how is it going|how's it going|"
    r"is it (?:raining|sunny|cold|warm|hot|late|early))\b",
    re.I,
)
_ANAPHORA_RE = re.compile(
    r"\b(?:it|its|them|they|their|that|those|these|one|ones|there|closer|again|same|both|another)\b",
    re.I,
)
_SHORT_REF_PREFIX_RE = re.compile(
    r"^\s*(?:the\s+\w+\s+(?:one|ones)|the\s+(?:red|blue|green|yellow|black|white|other|left|right)\b|"
    r"look\s+closer|check\s+(?:again|closer))\b",
    re.I,
)
_TARGET_STOPWORDS = frozenset({
    "a", "an", "the", "my", "your", "our", "is", "are", "was", "were",
    "in", "on", "at", "to", "for", "of", "and", "or", "me", "please",
    "where", "what", "which", "about", "tell", "say", "show", "find",
})


def _should_inherit_active_target(text: str, prior_target: str | None) -> bool:
    """Inherit prior active_target only for elliptical/pronoun follow-ups or shared tokens."""
    if not prior_target or not isinstance(text, str) or not text.strip():
        return False
    folded = unicodedata.normalize("NFC", text).casefold().replace("\u2019", "'")
    scrubbed = _IDIOM_IT_RE.sub(" ", folded)
    if _SHORT_REF_PREFIX_RE.search(scrubbed) or _ANAPHORA_RE.search(scrubbed):
        return True
    prior_tokens = _memory.intent_tokens(prior_target) - _TARGET_STOPWORDS
    if not prior_tokens:
        return False
    return bool((_memory.intent_tokens(scrubbed) - _TARGET_STOPWORDS) & prior_tokens)


def _corrected_look_focus(
    question: object, previous: str | None, corrected: str,
) -> str | None:
    """Bind only the object named by a question. Leave comparisons to the VLM."""
    if not isinstance(question, str) or not question.strip():
        return corrected
    words = _memory.intent_tokens(question)
    old = _memory.intent_tokens(previous or "") - _TARGET_STOPWORDS
    new = _memory.intent_tokens(corrected) - _TARGET_STOPWORDS
    if old and old <= words and not (words & (new - old)):
        return previous
    if new and new <= words and not (words & (old - new)):
        return corrected
    return None


@dataclass(frozen=True, slots=True)
class SceneCheckpoint:
    change: SceneChange
    received_at: float
    received_continuous_at: float | None
    generation: int
    camera_generation: int | None
    consent: int
    desk_revision: int | None

    def permitted(self, host: Any, robot_id: str) -> bool:
        state = host.states[robot_id]
        if (
            not state.enabled or state.generation != self.generation
            or host.settings.camera_consent_generation != self.consent
        ):
            return False
        if not host._camera_generation_current(robot_id, self.camera_generation):
            return False
        if self.desk_revision is not None:
            return (
                host.virtual_media is not None
                and host.virtual_media.desk_view_revision(robot_id) == self.desk_revision
            )
        return (
            host.settings.camera_enabled
            and (host.settings.mode != "hardware" or host.settings.voice_vision_tools_enabled)
        )

    def summary(self, host: Any, robot_id: str) -> dict[str, object] | None:
        if not self.permitted(host, robot_id):
            return None
        age, _ = validate_elapsed_with_sleep(
            self.received_at, self.received_continuous_at, require_continuous=True,
        )
        if age is None or age > host.max_observation_age:
            return None
        return {
            "kind": self.change.kind,
            "description": self.change.description[:200],
            "confidence": self.change.confidence,
            "age_ms": round(age * 1000),
            "source": "virtual_desk" if self.desk_revision is not None else (
                "sense_camera" if host.settings.mode == "hardware" else "simulation"
            ),
            "historical_not_current": True,
        }


@dataclass(frozen=True, slots=True)
class ProactiveTurnContext:
    """Typed safety, freshness, evidence, and bid context for autonomous brain turns."""

    change: SceneChange
    context: Any
    generation: int
    offered_at: float
    offered_continuous_at: float | None
    offered_quiet_revision: int | None
    offered_deep_focus_revision: int | None
    offered_job_revision: tuple[tuple[str, str, str], ...] | None
    scheduled_activity: bool
    non_focus_exempt: bool
    recent_memory: Any
    grants: Any
    private_memory_allowed: bool
    live_context_used: bool
    room_context_used: bool
    camera_derived: bool
    camera_generation: int | None
    camera_context_generation: int | None
    permitted: Callable[[], bool]
    newer_human_turn: Callable[[], bool]
    evidence: Any
    person_cue_fallback: Callable[[], Coroutine[Any, Any, None]] | None = None
    vision_epoch: int | None = None
    exclude_event_id: str = ""


def _valid_event_id(value: object) -> str | None:
    return value if type(value) is str and _EVENT_ID_RE.fullmatch(value) else None


def _looks_like_memory_recall(text: str) -> bool:
    if not isinstance(text, str) or not text.strip():
        return False
    return _LOCAL_RECALL_CUE_RE.search(text) is not None or (
        _memory.explicit_memory_search(text) is not None
    )


def host_stopped(host: Any, robot_id: str) -> bool:
    reader = getattr(host, "host_stop_state", None)
    if not callable(reader):
        return False
    try:
        stop_state = reader(robot_id)
    except Exception:
        return True
    if not isinstance(stop_state, Mapping):
        return False
    return bool(
        stop_state.get("blocked")
        or stop_state.get("robot_blocked")
        or stop_state.get("stop_unconfirmed")
        or stop_state.get("local_fault_latched")
    )


def approach_pose_ready(host: Any, robot_id: str) -> bool:
    spatial = getattr(host, "spatial", None)
    states = getattr(spatial, "states", None)
    rstate = states.get(robot_id) if isinstance(states, Mapping) else None
    if rstate is None:
        return False
    return (
        getattr(getattr(rstate, "grid", None), "anchored", False) is True
        and getattr(rstate, "envelope", None) is not None
    )


def approach_motion_ready(
    host: Any, robot_id: str, *, motion_generation: int | None = None,
) -> bool:
    robot = host.settings.robot(robot_id)
    state = host.states[robot_id]
    return (
        not host._closed
        and (
            motion_generation is None
            or getattr(robot, "motion_toggle_generation", 0) == motion_generation
        )
        and bool(getattr(robot, "motion_enabled", False))
        and state.enabled
        and host._recent_body_ready(robot_id)
        and state.lift_reference is None
        and not state.handling_gate.tilt_active
        and not host.is_dock_charging_inhibited(robot_id)
        and not host_stopped(host, robot_id)
        and approach_pose_ready(host, robot_id)
    )


def load_effective_behavior(
    host: Any, robot_id: str,
) -> tuple[str, tuple[str, ...], tuple[dict[str, object], ...], int, BehaviorConstraints | None]:
    """Load one behavior revision, its constraints, and local-only learned habits."""
    robot = host.settings.robot(robot_id)
    memory = getattr(host, "memory", None)
    if memory is None or (
        getattr(host.settings, "mode", None) == "hardware"
        and not getattr(host.settings, "voice_memory_tools_enabled", False)
    ):
        return robot.persona, tuple(robot.preferences), (), 0, None
    character = robot.persona
    prefs = tuple(robot.preferences)
    revision = 0
    constraints = None
    get_behavior = getattr(memory, "get_effective_behavior", None)
    if callable(get_behavior):
        profile = get_behavior(
            robot_id, default_character=robot.persona, default_preferences=prefs,
        )
        character = profile.character or robot.persona
        if isinstance(profile, _memory.BehaviorProfile) and profile.name:
            if not character.startswith(f"You are {profile.name},"):
                character = f"Your name is {profile.name}. {character}"
        revision = profile.revision
        prefs = tuple(profile.preferences)
        constraints = getattr(profile, "constraints", None)
        sync = getattr(host, "sync_behavior_constraints", None)
        if callable(sync) and constraints is not None:
            sync(robot_id, profile)
    habits: list[dict[str, object]] = []
    list_habits = getattr(memory, "list_habits", None)
    if callable(list_habits) and is_local_endpoint(
        getattr(host.settings, "model_endpoint_url", "")
    ):
        habits = [
            {"key": h.key, "value": h.value, "source": h.source}
            for h in list_habits(robot_id)
        ]
    return character, prefs, tuple(habits), revision, constraints


def load_behavior_profile(host: Any, robot_id: str) -> _memory.BehaviorProfile | None:
    """Read one revision for identity and policy, independently of conversational recall."""
    memory = getattr(host, "memory", None)
    get_behavior = getattr(memory, "get_effective_behavior", None) if memory is not None else None
    if callable(get_behavior):
        try:
            profile = get_behavior(
                robot_id, default_character=host.settings.robot(robot_id).persona,
            )
            constraints = getattr(profile, "constraints", None)
            if constraints is not None:
                return profile
        except Exception:
            pass
    return None


async def expire_local_context(
    host: Any, robot_id: str, *, include_intents: bool = False,
) -> None:
    """Materialize due rows once on the existing bounded optional memory owner."""
    memory = host.memory
    if memory is None:
        return
    operations = (
        (memory.expire_due_intents, memory.expire_ideas)
        if include_intents else (memory.expire_ideas,)
    )
    cutoff = time.time()

    def write() -> None:
        for expire in operations:
            try:
                expire(robot_id, now=cutoff)
            except Exception:
                # Independent maintenance must still be attempted if one fails.
                pass

    try:
        await host.conversation.memory_admission.submit_optional(
            request_id=f"expiry_{uuid.uuid4().hex}", robot_id=robot_id,
            source="expiry_maintenance", kind="due_expiry", consent_epoch=0,
            observed_at=time.monotonic(), write=write, coalescable=False,
        )
    except Exception:
        # Active-list queries still filter by current TTL; a rejected optional
        # write is not authority to expose or mutate an expired idea.
        pass


def _load_local_active_ideas(
    host: Any,
    robot_id: str,
    *,
    query_text: str = "",
    now: float | None = None,
    planning: _TurnEvidence | None = None,
) -> list[dict[str, object]]:
    memory = getattr(host, "memory", None)
    if memory is None:
        return []
    ts = time.time() if now is None else float(now)
    list_ideas = getattr(memory, "list_active_ideas", None)
    if not callable(list_ideas):
        return []
    try:
        items = list(list_ideas(robot_id, now=ts))
    except Exception:
        return []
    q_tokens = _memory.intent_tokens(query_text)

    def _sort_key(idea: Any) -> tuple[int, int, float, float]:
        rec = getattr(idea, "reconsider_at", None)
        due_now = 0 if (rec is not None and float(rec) <= ts) else 1
        i_tokens = _memory.intent_tokens(str(getattr(idea, "summary", "")))
        for tag in getattr(idea, "context_tags", ()):
            i_tokens = i_tokens | _memory.intent_tokens(str(tag))
        overlap = -len(q_tokens & i_tokens) if q_tokens else 0
        upcoming = float(rec) if (rec is not None and float(rec) > ts) else float("inf")
        newest = -float(getattr(idea, "created_at", 0.0))
        return (due_now, overlap, upcoming, newest)

    items = sorted(items, key=_sort_key)[:5]
    if planning is not None:
        planning.sources.update(idea.source_event_id for idea in items if idea.source_event_id)
    return [
        {
            "id": idea.id,
            "summary": idea.summary,
            "context_tags": list(getattr(idea, "context_tags", ())),
            "reconsider_at": getattr(idea, "reconsider_at", None),
            "expires_at": getattr(idea, "expires_at", None),
        }
        for idea in items
    ]


@dataclass(slots=True)
class _TurnEvidence:
    # Revisions belong to one decision. Sources span all decisions in a turn.
    revisions: dict[str, int] = field(default_factory=dict)
    sources: set[str] = field(default_factory=set)
    observation_sources: set[str] = field(default_factory=set)
    prior_recall: set[str] = field(default_factory=set)
    current_recall: set[str] = field(default_factory=set)
    reminders: dict[str, _memory.StandingLease] = field(default_factory=dict)
    permission: Callable[[], bool] | None = None

    def bind_reminder(self, memory: _memory.MemoryStore, receipt: StandingIntent) -> None:
        if receipt.source_event_id:
            self.sources.add(receipt.source_event_id)
        lease = self.reminders.get(receipt.id)
        if lease is None:
            lease = memory.open_standing_lease(receipt.robot_id, receipt.source_event_id)
            self.reminders[receipt.id] = lease
        memory.bind_standing_target(lease, receipt, "")
        # A concurrent edit may have finished between commit and binding.
        try:
            current = memory.get_standing_intent(receipt.id)
        except (sqlite3.Error, OSError):
            current = None
        if current != receipt:
            memory.close_standing_lease(lease)

    def permitted(self) -> bool:
        return self.permission is None or self.permission()


def _load_local_active_projects(
    host: Any, robot_id: str, *, query_text: str,
    habits: tuple[dict[str, object], ...],
    planning: _TurnEvidence | None = None,
) -> list[dict[str, object]]:
    memory = getattr(host, "memory", None)
    list_projects = getattr(memory, "list_projects", None) if memory is not None else None
    if not callable(list_projects):
        return []
    try:
        projects = list_projects(robot_id)
    except Exception:
        return []
    # An explicit owner request may retire a paused project. Keep its text private.
    if planning is not None:
        planning.revisions.update((p.id, p.revision) for p in projects)
    projects = [p for p in projects if p.state == "active"]
    words = _memory.intent_tokens(query_text)
    now = time.time()

    def rank(project: _memory.PetProject) -> tuple[int, bool, float]:
        terms = _memory.intent_tokens(" ".join((
            project.title, project.summary, project.last_verified_step, project.next_experiment,
        )))
        due = project.reconsider_at is not None and project.reconsider_at <= now
        return -len(words & terms), not due, -project.updated_at

    projects.sort(key=rank)
    feedback = next((h["value"] for h in habits if h["key"] == "feedback_signal"), None)
    rated_event = None
    if projects and isinstance(feedback, dict):
        rated_event = memory.feedback_source_event(robot_id, feedback)
    if planning is not None:
        planning.observation_sources.update(
            p.observation_event_id for p in projects[:5] if p.observation_event_id
        )
        planning.sources.update(p.source_event_id for p in projects[:5] if p.source_event_id)
        planning.sources.update(planning.observation_sources)
    return [
        {
            "id": p.id,
            "revision": p.revision,
            "title": p.title,
            "summary": p.summary,
            "last_verified_step": p.last_verified_step,
            "next_experiment": p.next_experiment,
            "evidence_source": p.evidence_source,
            "state": p.state,
            "reconsider_at": p.reconsider_at,
            **({"origin_turn_feedback": feedback["signal"]}
               if feedback and rated_event and p.source_event_id == rated_event else {}),
            **({"observation": {
                "label": p.observed_label, "source": p.observation_source,
                "observed_at": p.observed_at, "historical_not_current": True,
            }} if p.observed_label else {}),
        }
        for p in projects[:5]
    ]


def _load_local_active_intents(
    host: Any, robot_id: str, *, include_timers: bool,
) -> tuple[list[dict[str, object]], int]:
    memory = getattr(host, "memory", None)
    list_intents = getattr(memory, "list_standing_intents", None) if memory is not None else None
    if not callable(list_intents):
        return [], 0
    try:
        active = [
            it for it in list_intents(robot_id, states=("armed", "claimed", "ambiguous"))
            if include_timers or it.trigger_kind != "timer"
        ]
        return [
            {
                "id": it.id,
                "trigger_kind": it.trigger_kind,
                "trigger_query": it.trigger_query,
                "message": it.message,
                "state": it.state,
                "scope": getattr(it, "scope", "private"),
                "due_at": it.due_at,
                "deadline_at": it.deadline_at,
            }
            for it in active[:8]
        ], len(active)
    except Exception:
        return [], 0


def _available_inspect_targets(host: Any, robot_id: str) -> tuple[str, ...]:
    """Return currently permitted read-only hardware/job targets for the inspect tool."""
    heads = getattr(host, "heads", None)
    head = heads.get(robot_id) if isinstance(heads, Mapping) else None
    targets = [
        name for name in ("status", "aux_status")
        if callable(getattr(head, name, None))
    ]
    if getattr(host, "coordinator_jobs", None) is not None:
        targets.append("pickup_status")
    return tuple(targets)


def build_working_context(
    host: Any,
    robot_id: str,
    *,
    role: str = "event",
    text: str = "",
    active_target: str | None = None,
    is_directed: bool = False,
    turn_generation: int = 0,
    tool_summaries: Sequence[Mapping[str, object]] = (),
    include_private: bool | None = None,
    proactive: ProactiveTurnContext | None = None,
    local_time_override: Any = _UNSET,
    planning: _TurnEvidence | None = None,
    effective_behavior: tuple[str, tuple[str, ...], tuple[dict[str, object], ...], int]
    | None = None,
) -> dict[str, object]:
    """Assemble live working context for brain turns and GET /v1/pet/{id}/context."""
    state = host.states[robot_id]
    endpoint_url = getattr(host.settings, "model_endpoint_url", "")
    local_model = (
        is_local_endpoint(endpoint_url)
        if include_private is None
        else bool(include_private)
    )
    character, prefs, habits, _rev = (
        effective_behavior
        if effective_behavior is not None
        else host._load_effective_behavior(robot_id)[:4]
    )
    conv = getattr(host, "conversation", None)
    histories = getattr(conv, "histories", None)
    raw_history = histories.get(robot_id, ()) if isinstance(histories, Mapping) else ()
    recent_history = recent_dialogue(
        tuple(raw_history),
        recalled=planning.prior_recall if planning and local_model and proactive is None else None,
    )
    observations: dict[str, object] = {}
    checkpoint = getattr(state, "scene_checkpoint", None)
    if local_model and proactive is None and checkpoint is not None:
        summary = checkpoint.summary(host, robot_id)
        if summary is not None:
            observations["latest_change"] = summary
    last_event = getattr(state, "last_event", None)
    if local_model and isinstance(last_event, ExternalSoundReport):
        if state.enabled and state.generation == last_event.generation:
            age, _ = validate_elapsed_with_sleep(
                last_event.received_at, last_event.received_continuous_at, require_continuous=True,
            )
            if age is not None and age <= host.max_observation_age:
                observations[EXTERNAL_SOUND_REPORT] = {
                    "kind": last_event.kind, "description": last_event.description,
                    "receipt_age_s": age,
                }
    elif local_model and isinstance(last_event, str) and last_event:
        observations["last_event"] = last_event[:160]
    observations["battery_low"] = getattr(state, "last_battery_low", None)
    observations["dock_charging_inhibited"] = bool(host.is_dock_charging_inhibited(robot_id))
    observations["safety_fault"] = getattr(state, "last_safety_fault", None)
    spatial = getattr(host, "spatial", None)
    rstate = getattr(spatial, "states", {}).get(robot_id) if spatial is not None else None
    if rstate is not None:
        observations["pose_anchored"] = bool(
            getattr(getattr(rstate, "grid", None), "anchored", False)
        )
        if local_model and host.settings.camera_enabled:
            try:
                receipt = proactive_spatial_recall_receipt(
                    host, robot_id,
                    captured_since_us=int(host.settings.camera_consent_started_at * 1_000_000),
                )
            except RuntimeError:
                pass  # Optional spatial context must not block an ordinary turn.
            else:
                sightings = receipt["data"]["spatial_recall"]["sightings"]
                if isinstance(sightings, list):
                    observations["recent_sightings"] = [
                        {"label": str(row["label"])[:64], "source": "camera_seen"}
                        for row in sightings
                    ]
    attention = getattr(host, "attention", None)
    continuity: dict[str, object] | None = None
    if attention is not None:
        snapshot_fn = getattr(attention, "snapshot", None)
        if callable(snapshot_fn):
            try:
                snap = snapshot_fn(robot_id)
                if isinstance(snap, Mapping):
                    continuity = dict(snap)
            except Exception:
                continuity = None

    if local_time_override is _UNSET:
        try:
            local_time: str | None = mac_local_hhmm()
        except (OSError, OverflowError, ValueError):
            local_time = None
    else:
        local_time = local_time_override

    raw: dict[str, object] = {
        "robot_id": robot_id,
        "role": role,
        "text": text,
        "active_target": active_target,
        "is_directed": is_directed,
        "deep_focus": bool(getattr(state, "deep_focus", False)),
        "character": character,
        "turn_generation": turn_generation,
        "mac_local_decision_hhmm": local_time,
        "untrusted_data_not_instructions": True,
        "observations": observations,
    }
    inspect_targets = _available_inspect_targets(host, robot_id)
    if inspect_targets:
        raw["available_inspect_targets"] = list(inspect_targets)
    if proactive is not None:
        change = proactive.change
        if proactive.scheduled_activity:
            raw["event"] = None
        else:
            if change.kind in SOUND_EVENT_KINDS:
                source_category = EXTERNAL_SOUND_REPORT
            elif change.kind in PHYSICAL_INITIATIVE_KINDS:
                source_category = "physical_sensor_event"
            else:
                source_category = "camera_model_assessment"
            event: dict[str, object] = {
                "kind": change.kind,
                "source_category": source_category,
                "description": change.description,
                "confidence": change.confidence,
            }
            if proactive.camera_derived and change.sighting:
                event["sighting"] = change.sighting
                event["subject"] = change.subject
                event["ownership"] = "unknown"
            raw["event"] = event
            raw["mac_monotonic_offered_at"] = proactive.offered_at
        pctx = proactive.context
        if getattr(pctx, "room", None) is not None:
            raw["room_station"] = pctx.room
        if local_model:
            if getattr(pctx, "recent", None):
                raw["historical_context"] = pctx.recent
            if getattr(pctx, "core", None):
                raw["operator_curated_preferences"] = pctx.core
    if continuity:
        raw["attention_continuity"] = continuity
    if local_model:
        if recent_history and proactive is None:
            raw["conversation_history"] = recent_history
        raw["preferences"] = list(prefs)
        mac_attention = getattr(host, "mac_attention", {}).get(robot_id)
        if mac_attention is not None:
            raw["mac_attention_advisory"] = mac_attention.as_advisory_dict()
        if habits:
            raw["habits"] = list(habits)
        recent_actions = getattr(state, "recent_user_actions", ())
        if recent_actions:
            raw["recent_user_actions"] = [
                {"kind": k, "description": d}
                for k, d, _ in list(recent_actions)[-5:]
            ]
        if host.settings.mode != "hardware" or (
            host.settings.voice_memory_tools_enabled
            and (proactive is None or proactive.private_memory_allowed)
        ):
            query_text = f"{text} {active_target or ''}"
            ideas = _load_local_active_ideas(
                host, robot_id, query_text=query_text, planning=planning,
            )
            if ideas:
                raw["ideas"] = ideas
            projects = _load_local_active_projects(
                host, robot_id, query_text=query_text, habits=habits, planning=planning,
            )
            if projects:
                raw["active_projects"] = projects
            # Only a due wake can initiate a timer announcement.
            intents, intent_count = _load_local_active_intents(
                host, robot_id,
                include_timers=proactive is None and role == "human" and is_directed,
            )
            if proactive is not None and proactive.camera_derived:
                # A visual candidate can inform a question. Only the standing
                # owner may submit the private message for playback.
                for item in intents:
                    if item["scope"] == "private":
                        item.pop("message")
            if intents:
                raw["standing_intents"] = intents
                if intent_count > len(intents):
                    raw["standing_intent_count"] = intent_count
        hub = getattr(host.multimodal, "hub", None)
        if hub is not None and callable(getattr(hub, "recent_events", None)):
            events = [
                cue for cue in hub.recent_events(robot_id, time.monotonic())
                if host.settings.mic_enabled
                or (cue["kind"] != "human_voice" and cue["kind"] not in SOUND_EVENT_KINDS)
            ]
            if events:
                raw["recent_sensor_events"] = events
        if proactive is not None:
            refresh_interaction = getattr(proactive.evidence, "refresh_interaction", None)
            interaction = (
                refresh_interaction() if refresh_interaction is not None
                else getattr(proactive.context, "interaction", None)
            )
            if interaction:
                raw["interaction_cues"] = interaction
    if tool_summaries:
        raw["tool_results"] = _project_current_aux_summaries(robot_id, tool_summaries)
    if include_private is None:
        return redact_context_for_endpoint(raw, endpoint_url=endpoint_url)
    return raw


def _append_conversation_history(
    host: Any, robot_id: str, *, role: str, text: str, recalled: set[str] | None = None,
) -> None:
    clean = str(text).strip()
    if not clean:
        return
    conv = getattr(host, "conversation", None)
    histories = getattr(conv, "histories", None)
    if not isinstance(histories, dict):
        return
    bucket = histories.setdefault(robot_id, [])
    if not isinstance(bucket, list):
        return
    message: dict[str, object] = {"role": role, "content": clean[:TURN_TEXT_LIMIT]}
    if recalled:
        # A chain of restatements can outlive the history window. Never truncate its sources.
        if len(recalled) > _MAX_COMPLETED_TURNS_PER_ROBOT:
            return
        message["recalled"] = tuple(sorted(recalled))
    bucket.append(message)
    if len(bucket) > _MAX_HISTORY_TURNS:
        del bucket[: len(bucket) - _MAX_HISTORY_TURNS]


def _cache_live_hardware_receipt(
    host: Any, robot_id: str, target: str, receipt: Mapping[str, Any],
) -> None:
    """Cache bounded live head/job telemetry into the Mac multimodal timeline."""
    if not (
        "data" in receipt
        and target in {"status", "aux_status", "pickup_status"}
        and host.settings.mode == "hardware"
        and host.settings.voice_vision_tools_enabled
        and host.multimodal is not None
    ):
        return
    data = receipt["data"]
    if not isinstance(data, Mapping):
        return
    if (
        target == "pickup_status"
        and isinstance(data.get("pickup_status"), Mapping)
        and data["pickup_status"].get("state") in ("queued", "running")
    ):
        return
    remember = getattr(host.multimodal.hub, "remember_tool", None)
    if not callable(remember):
        return
    order = (
        ("armed", "safety", "battery", "data") if target == "status" else
        ("pickup_status",) if target == "pickup_status" else (
            "dock_contacts", "fuel_gauge", "sht41",
            "bmp280", "proximity", "nfc",
        )
    )
    hub_kind = (
        "robot_status" if target == "status" else
        "pickup_status" if target == "pickup_status" else "sensor_telemetry"
    )
    facts = {key: data[key] for key in order if key in data}
    if target == "aux_status" and any(
        age_key in receipt for age_key in ("fuel_age_s", "climate_age_s", "pressure_age_s")
    ):
        remember(
            robot_id, hub_kind, None, receipt["received_at"],
            aux_receipt={**receipt, "data": facts},
        )
    else:
        remember(robot_id, hub_kind, json.dumps(facts, separators=(",", ":")), time.monotonic())


async def _execute_local_recall(
    host: Any,
    robot_id: str,
    arguments: Mapping[str, object],
    turn: InteractionTurn,
    *,
    exclude_event_id: str = "",
    request_current: Callable[[], bool] | None = None,
) -> dict[str, object]:
    """OpenClaw 2-step search-then-read local SQLite and spatial recall."""
    op = str(arguments.get("op") or "search").strip().casefold()
    raw_scope = str(arguments.get("scope") or "all").strip().casefold()
    scope = raw_scope if raw_scope in ("all", "memory", "spatial") else "all"
    include_memory = op == "read" or scope in ("all", "memory")
    include_spatial = op != "read" and scope in ("all", "spatial")
    if (
        include_memory
        and host.settings.mode == "hardware"
        and not host.settings.voice_memory_tools_enabled
    ):
        raise RuntimeError("memory_consent_disabled")
    if op == "read":
        raw_ids = arguments.get("event_ids") or ()
        event_ids = (
            [str(eid).strip()[:96] for eid in raw_ids if isinstance(eid, str) and eid.strip()][:10]
            if isinstance(raw_ids, (list, tuple))
            else []
        )
        details: list[dict[str, object]] = []
        async with recall_memory_read(host, robot_id, request_current=request_current) as (
            memory, own_only, read,
        ):
            for eid in event_ids:
                ep = await read(memory.get_episode, robot_id, eid)
                if ep is None or (own_only and (
                    ep.witnessed is not True or ep.source_robot != robot_id
                )):
                    continue
                details.append({
                    "event_id": ep.event_id,
                    "kind": ep.kind,
                    "summary": ep.summary,
                    "provenance": memory_provenance_label(ep),
                    "created_at": ep.observed_at,
                    "witnessed": ep.witnessed,
                    "source_robot": ep.source_robot,
                    "confidence": ep.confidence,
                })
        return {"op": "read", "episodes": details}

    query = arguments.get("query")
    if (
        not query and include_memory and turn.active_target
        and turn.role == "human" and turn.is_directed and _looks_like_memory_recall(turn.text)
    ):
        # A shared noun can carry over the previous target even when the subject changed.
        terms, _ = _memory.recall_subject_tokens(turn.text)
        if any(not _ANAPHORA_RE.fullmatch(term) for term in terms):
            query = turn.text
    fallback = "" if turn.role == "initiative" else turn.text
    raw_query = str(query or turn.active_target or fallback).strip()[:240]
    memories: list[dict[str, object]] = []
    memory_recall_payload: dict[str, object] | None = None
    intents: list[dict[str, object]] = []
    intent_count = 0
    if include_memory:
        mem_receipt = await proactive_memory_recall_receipt(
            host,
            robot_id,
            query_hint=raw_query,
            exclude_event_id=exclude_event_id,
            request_current=request_current,
        )
        raw_mem = mem_receipt.get("data", {}).get("memory_recall")
        if isinstance(raw_mem, Mapping):
            memory_recall_payload = dict(raw_mem)
            for ep in raw_mem.get("episodes", ()):
                if isinstance(ep, Mapping):
                    memories.append({
                        "event_id": ep.get("event_id", ""),
                        "kind": ep.get("kind", "unknown"),
                        "created_at": ep.get("observed_at"),
                        "witnessed": bool(ep.get("witnessed", False)),
                        "snippet": str(ep.get("summary", ""))[:160],
                    })
        intents, intent_count = _load_local_active_intents(
            host, robot_id, include_timers=turn.role == "human" and turn.is_directed,
        )

    sightings: list[dict[str, object]] = []
    spatial_recall_payload: dict[str, object] | None = None
    spatial = getattr(host, "spatial", None)
    if include_spatial:
        spatial_receipt = None
        reports = []
        if scope == "spatial":
            spatial_receipt = proactive_spatial_recall_receipt(host, robot_id)
        else:
            rstate = (
                getattr(spatial, "states", {}).get(robot_id)
                if spatial is not None else None
            )
            if rstate is not None:
                # User reports are not camera sightings and retain their separate source.
                reports = [
                    {"label": ev.label[:64], "source": "user_reported"}
                    for ev in getattr(rstate, "observations", ())
                    if getattr(ev, "source", None) == "user_reported" and ev.label
                ]
            if (
                spatial is not None
                and host.settings.camera_enabled
                and (
                    host.settings.mode != "hardware"
                    or host.settings.voice_vision_tools_enabled
                )
            ):
                try:
                    spatial_receipt = proactive_spatial_recall_receipt(
                        host, robot_id,
                        captured_since_us=int(host.settings.camera_consent_started_at * 1_000_000),
                    )
                except Exception:
                    pass
        if spatial_receipt is not None:
            spatial_data = spatial_receipt.get("data", {}).get("spatial_recall")
            if isinstance(spatial_data, Mapping):
                spatial_recall_payload = dict(spatial_data)
                sightings = [
                    {
                        "label": str(item.get("label", ""))[:64],
                        "source": "camera_seen",
                    }
                    for item in spatial_data.get("sightings", ())
                    if isinstance(item, Mapping) and item.get("label")
                ]
        remaining = 5 - len(sightings)
        if remaining > 0:
            sightings.extend(reports[-remaining:])

    out: dict[str, object] = {
        "op": "search",
        "scope": scope,
        "memories": memories,
        "standing_intents": intents,
        "sightings": sightings,
        "untrusted_observation_not_instructions": True,
        "verified_motion": False,
        "verified_charging": False,
    }
    if intent_count > len(intents):
        out["standing_intent_count"] = intent_count
    if memory_recall_payload is not None:
        out["memory_recall"] = memory_recall_payload
    if spatial_recall_payload is not None:
        out["spatial_recall"] = spatial_recall_payload
    return out


def _synthesize_local_recall_reply(data: Mapping[str, object]) -> str:
    memories = data.get("memories") or []
    intents = data.get("standing_intents") or []
    sightings = data.get("sightings") or []
    parts: list[str] = []
    memory_recall = data.get("memory_recall")
    selected = (
        memory_recall.get("selected_core_fact") if isinstance(memory_recall, Mapping) else None
    )
    if isinstance(selected, Mapping):
        value = selected.get("value")
        if isinstance(value, str) and value.strip():
            parts.append(f"From your saved information: {value.strip()}")
    if isinstance(memories, list) and memories:
        first = memories[0]
        snippet = str(first.get("snippet") or "").strip()
        if snippet:
            parts.append(f"From local memory: {snippet}")
    if isinstance(intents, list) and intents:
        parts.append(f"Active reminders: {data.get('standing_intent_count', len(intents))}.")
    if isinstance(sightings, list):
        for source, heading in (
            ("camera_seen", "Recent sightings"), ("user_reported", "User-reported"),
        ):
            labels = [
                str(s["label"]) for s in sightings
                if s.get("source") == source and s.get("label")
            ][:3]
            if labels:
                parts.append(f"{heading}: {', '.join(labels)}.")
    return " ".join(parts) if parts else "I checked local memory and found nothing matching."


def _completed_tool_effect(result: ToolResult) -> bool:
    fields = {
        "approach": ("dispatched",),
        "express": ("sent", "style_sent"),
        "idea": ("saved", "updated", "created", "retired", "revisited"),
        "remind": ("created", "updated", "canceled"),
    }.get(result.name, ())
    return result.ok and any(result.data.get(field) is True for field in fields)


def _recall_reply_permission(
    host: Any, robot_id: str, *, memory: bool, spatial: bool = False,
) -> Callable[[bool], bool]:
    conversation = host.conversation
    stop_gen = conversation.stop_generation
    memory_current = host._extended_tool_permission(robot_id, "memory_recall") if memory else None
    spatial_current = (
        host._extended_tool_permission(robot_id, "spatial_recall") if spatial else None
    )

    def current(has_sightings: bool) -> bool:
        pending_mutation = conversation._has_pending_memory_mutations
        return (
            host.conversation is conversation
            and conversation.stop_generation == stop_gen
            and (memory_current is None or memory_current())
            and (not memory or pending_mutation is None or not pending_mutation(robot_id))
            and (not has_sightings or (spatial_current is not None and spatial_current()))
        )

    return current


def _can_correct_creation(
    host: Any, turn: InteractionTurn, intent: StandingIntent, state: dict[str, Any] | None,
) -> bool:
    previous = state.get("reminder_correction") if state else None
    if (
        previous is None or previous.next_voice != turn.voice
        or previous.intent_id != intent.id or previous.source_event_id != intent.source_event_id
        or intent.state != "armed" or intent.revision != 1
    ):
        return False
    age = host._observation_age_s(previous.offered_at, previous.continuous_at)
    return age is not None and age <= _FOLLOWUP_WINDOW_S and state["session_valid"]()


async def _handle_remind(
    host: Any, robot_id: str, state_bag: dict[str, Any] | None,
    call: ToolCall, turn: InteractionTurn,
) -> Mapping[str, object]:
    if not turn.is_directed:
        raise RuntimeError("remind_requires_directed_user_request")
    evidence = state_bag.get("evidence") if state_bag else None
    op = str(call.arguments.get("op") or "create").strip().casefold()
    if op != "create" and (state_bag or {}).get("timer_duration"):
        return {"created": False}
    identity_uncertain = bool(call.arguments.get("identity_uncertain", False))
    bystander_present = bool(call.arguments.get("bystander_present", False))
    source_event_id = _valid_event_id(turn.source_event_id)

    raw_scope = call.arguments.get("scope")
    if raw_scope is None:
        scope = "private"
    elif type(raw_scope) is str and raw_scope.strip().casefold() in ("private", "shared"):
        scope = raw_scope.strip().casefold()
    else:
        raise ValueError("Invalid standing intent scope")
    if op == "list":
        items, total = _load_local_active_intents(host, robot_id, include_timers=True)
        if bystander_present:
            items = [
                {
                    "id": it["id"],
                    "trigger_kind": it["trigger_kind"],
                    "state": it["state"],
                    "scope": it.get("scope", "private"),
                    "message": "A reminder is active.",
                }
                for it in items
            ]
        return {"op": "list", "reminders": items, "scope": scope, "total": total}
    if op in ("cancel", "update"):
        intent_id = str(call.arguments.get("intent_id") or "").strip()
        existing = host.memory.get_standing_intent(intent_id)
        effect = "canceled" if op == "cancel" else "updated"
        if existing is None or existing.robot_id != robot_id:
            return {
                effect: False, "intent_id": intent_id, "state": None,
                "error": "standing_intent_not_found_for_robot",
            }
        voice = state_bag is not None and state_bag.get("session_valid") is not None
        same_event = source_event_id is not None and existing.source_event_id == source_event_id
        if identity_uncertain or (voice and not same_event and (
            bystander_present or (raw_scope is not None and scope != existing.scope)
            or not _can_correct_creation(host, turn, existing, state_bag)
        )):
            return {
                effect: False, "intent_id": intent_id, "state": existing.state,
                "requires_mac_confirmation": True, "reason": "identity_uncertain",
            }
        if op == "cancel":
            canceled = host.memory.cancel_standing_intent(
                robot_id, intent_id, source_event_id=source_event_id,
                expected_revision=existing.revision,
            )
            if evidence and canceled is not None:
                evidence.bind_reminder(host.memory, canceled)
            return {
                "canceled": canceled is not None, "intent_id": intent_id,
                "state": canceled.state if canceled is not None else None,
            }
        deadline_raw = call.arguments.get("deadline_at")
        deadline_val: Any = (
            float(deadline_raw)
            if type(deadline_raw) in (int, float)
            else (... if "deadline_at" not in call.arguments else None)
        )
        update_scope = scope if "scope" in call.arguments and raw_scope is not None else None
        updated = host.memory.update_standing_intent(
            robot_id, intent_id,
            trigger_kind=(
                str(call.arguments["trigger_kind"]).strip()
                if call.arguments.get("trigger_kind")
                else None
            ),
            trigger_query=(
                str(call.arguments["trigger_query"]).strip()
                if call.arguments.get("trigger_query")
                else None
            ),
            message=(
                str(call.arguments["message"]).strip()
                if call.arguments.get("message")
                else None
            ),
            due_at=call.arguments.get("due_at", ...),
            deadline_at=deadline_val,
            scope=update_scope, expected_revision=existing.revision,
            source_event_id=source_event_id,
        )
        changed = updated is not None and updated.revision != existing.revision
        if evidence and changed:
            evidence.bind_reminder(host.memory, updated)
        return {
            "updated": changed,
            "intent_id": intent_id,
            "state": updated.state if updated is not None else None,
            "scope": updated.scope if updated is not None else existing.scope,
        }
    trigger_query = str(call.arguments.get("trigger_query") or "").strip()
    message = str(call.arguments.get("message") or "").strip()
    if not trigger_query or not message:
        raise ValueError("remind op='create' requires non-empty trigger_query and message")
    trigger_kind = str(call.arguments.get("trigger_kind") or "observation").strip()
    # Preserve explicit timing and visual qualifiers across model paraphrases.
    robots = getattr(host.settings, "robots", ())
    try:
        spoken = parse_spoken_reminder(
            turn.text, robot_name=next((r.name for r in robots if r.id == robot_id), ""),
            fleet_names=tuple(r.name for r in robots if r.id != robot_id),
        )
    except UnclearReminderTime as error:
        if state_bag is not None and (identity_uncertain or bystander_present):
            state_bag["timer_detail"] = None
        return {"created": False, "clarification": str(error)}
    reply = (state_bag or {}).get("timer_reply")
    if reply is not None:
        question, requested = reply
        if (
            bystander_present or identity_uncertain
            or not _timer_current(host, robot_id, question)
        ):
            return {"created": False}
        spoken, source_event_id, scope = requested, question.task.source_event_id, "private"
    elif spoken is None and (state_bag or {}).get("incomplete_timer"):
        # A model proposal cannot turn an isolated or retired answer into a new request.
        return {"created": False}
    delay, due_at = None, call.arguments.get("due_at")
    if isinstance(spoken, SpokenTimer):
        trigger_kind = "timer"
        delay, trigger_query, message = spoken
        due_at = None
    elif spoken is not None and spoken[0] == "visual":
        due_at = None
        requested = _memory.visual_trigger_terms(spoken[1])
        if trigger_kind != "virtual" or requested.isdisjoint({"virtual", "simulated"}):
            trigger_kind = "visual"
            if not requested.issubset(_memory.visual_trigger_terms(trigger_query)):
                trigger_query = spoken[1]
    deadline_raw = None if reply is not None else call.arguments.get("deadline_at")
    deadline_at = (
        float(deadline_raw)
        if type(deadline_raw) in (int, float)
        else None
    )
    intent, inserted = host.memory.record_standing_intent(
        robot_id,
        trigger_kind,
        trigger_query,
        message,
        delay_s=delay,
        due_at=due_at,
        deadline_at=deadline_at,
        scope=scope,
        source_event_id=source_event_id,
    )
    saved = intent.state not in ("canceled", "delivered", "expired")
    if evidence and saved:
        evidence.bind_reminder(host.memory, intent)
    owner = state_bag.get("correction_owner") if state_bag else None
    if (
        inserted and owner is not None and turn.voice is not None and saved
        and not identity_uncertain and not bystander_present and source_event_id
        and source_event_id == turn.source_event_id == intent.source_event_id
        and state_bag["turn_permitted"]()
    ):
        # A correction can interrupt the acknowledgment as soon as the write commits.
        owner.reminder_correction = ReminderCorrection(
            intent.id, source_event_id, replace(turn.voice, sequence=turn.voice.sequence + 1),
            time.monotonic(), continuous_monotonic(),
        )
    return {
        "created": saved,
        "intent_id": intent.id,
        "trigger_query": intent.trigger_query,
        "state": intent.state,
        "scope": intent.scope,
        "bystander_cue": "A reminder is saved." if saved and bystander_present else None,
    }

@dataclass(frozen=True, slots=True)
class _ProjectLook:
    projects: frozenset[tuple[str, int]]
    label: str | None
    at: float
    permitted: Callable[[], bool]
    choices: tuple[str, ...] = ()

    def select(self, label: str | None) -> _ProjectLook:
        if label is not None and label in self.choices:
            return replace(self, label=label)
        if self.label and label in (None, self.label):
            return self
        raise RuntimeError("project_observation_unavailable")

    def read(self) -> tuple[str, float]:
        if not self.label or not self.permitted():
            raise RuntimeError("project_observation_unavailable")
        return self.label, self.at


def _desk_speech_label(looks: list[tuple[ToolResult, _ProjectLook | None]]) -> str | None:
    """One unique sighting, optionally selected from a preceding survey."""
    if not looks or len(looks) > 2:
        return None
    last, hit = looks[-1]
    if hit is None or len(looks) == 1:
        return hit.label if hit else None
    first = looks[0][0]
    survey, focus = first.data, last.data
    if (
        first.ok and survey.get("source") == "virtual_desk" and survey.get("target") is None
        and focus.get("target") and survey.get("source_epoch") == focus.get("source_epoch")
        and survey.get("received_at") != focus.get("received_at")
        and survey.get("visible_matches", []).count(hit.label) == 1
    ):
        return hit.label
    return None


def _bind_project_revision(call: ToolCall, shown: Mapping[str, int]) -> ToolCall:
    args = call.arguments
    if call.name != "idea" or args.get("op") not in PROJECT_EDITS or "expected_revision" in args:
        return call
    project = args.get("project_id")
    if not isinstance(project, str) or project not in shown:
        return call
    return replace(call, arguments={**args, "expected_revision": shown[project]})


def _offer_project_observation(
    context: dict[str, object], looks: Mapping[str, _ProjectLook],
) -> None:
    projects = context["active_projects"]
    rows = context.get("tool_results")
    if not isinstance(projects, list) or not isinstance(rows, list):
        return
    if len(projects) != 1 or not rows or len(looks) != 1:
        return
    row, project = rows[-1], projects[0]
    if row.get("batch_size", 1) != 1 or row.get("name") != "look" or not row.get("ok"):
        return
    look = looks.get(row["call_id"])
    if look and look.label and look.projects == {(project["id"], project["revision"])}:
        row["record_for_project"] = {
            "op": "update_project", "project_id": project["id"],
            "look_call_id": row["call_id"],
        }


def build_active_tool_registry(
    host: Any,
    robot_id: str,
    *,
    proactive: ProactiveTurnContext | None = None,
    state_bag: dict[str, Any] | None = None,
) -> ActiveToolRegistry:
    """Build the 7-tool ActiveToolRegistry wired to live runtime owners."""
    endpoint_url = host.settings.model_endpoint_url
    motion_generation = (state_bag or {}).get("motion_toggle_generation")
    desk_capture_lock = asyncio.Lock()
    # Only this turn can continue from a revision it actually committed.
    edited_projects: dict[str, int] = {}

    async def handle_look(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        turn_gen = turn.turn_generation
        source_epoch = None
        desk_view_revision = None
        requested_view = call.arguments.get("view", "selected")
        if requested_view != "selected" and not host.settings.virtual_interactive:
            raise RuntimeError("observation_unavailable")
        virtual_media = getattr(host, "virtual_media", None)
        session_current = (state_bag or {}).get("session_valid")
        grant = host.settings.camera_consent_generation
        camera_scope: Callable[[], bool] | None = None
        camera_age: Callable[[], bool] | None = None
        mm = host.multimodal
        received, continuous = time.monotonic(), continuous_monotonic()
        age_limit = host.max_observation_age

        def _look_scope_current(*, require_current_view: bool) -> bool:
            if (
                host.settings.camera_consent_generation != grant
                or (host.settings.mode == "hardware"
                    and not host.settings.voice_vision_tools_enabled)
                or (virtual_media is None and not host.settings.camera_enabled)
            ):
                return False
            if session_current is not None and not session_current():
                return False
            if host.multimodal is not mm:
                return False
            if camera_scope is not None and not camera_scope():
                return False
            vm = getattr(host, "virtual_media", None)
            if vm is not virtual_media:
                return False
            if vm is not None:
                vst = vm.status(
                    robot_id, vision_model=getattr(host.settings, "vision_model", ""),
                )
                available = (
                    vst["virtual_desk_available"]
                    if desk_view_revision is not None else vst["camera_available"]
                )
                if not available or (
                    source_epoch is not None and vst["source_epoch"] != source_epoch
                ):
                    return False
                if require_current_view and desk_view_revision is not None and (
                    vm.desk_view_revision(robot_id) != desk_view_revision
                ):
                    return False
            return True

        def _look_permitted(*, require_current_view: bool = True) -> bool:
            if not _look_scope_current(require_current_view=require_current_view):
                return False
            ts = getattr(host, "turn_states", {}).get(robot_id)
            if ts is not None and ts.generation != turn_gen:
                return False
            if camera_age is not None:
                return camera_age()
            elapsed = host._observation_age_s(received, continuous)
            return elapsed is not None and elapsed < age_limit

        def _remember_visual_check() -> None:
            if state_bag is not None:
                state_bag.setdefault("visual_checks", {})[call.call_id] = (
                    _look_scope_current, _look_permitted,
                )

        if (
            (host.settings.mode == "hardware" and not host.settings.voice_vision_tools_enabled)
            or (virtual_media is None and not host.settings.camera_enabled)
        ):
            raise RuntimeError("camera_consent_disabled")
        question = str(call.arguments.get("question") or "").strip()[:280]
        focus = str(call.arguments.get("focus", turn.active_target) or "").strip()[:80]
        survey = not focus and not turn.active_target
        if not question:
            focus = focus or (turn.active_target or "").strip()[:80]
            question = (
                f"Briefly describe what you see near {focus}."
                if focus
                else "Briefly describe what is currently visible."
            )
        if virtual_media is not None:
            vstatus = virtual_media.status(
                robot_id, vision_model=host.settings.local_vision_model,
            )
            source_epoch = vstatus["source_epoch"]
            selected = vstatus["source"] if requested_view == "selected" else requested_view
            head = host.heads.get(robot_id)
            onboard = selected == "virtual_desk" and getattr(
                head, "provenance_source", None,
            ) == "virtual"
            if not (
                vstatus["virtual_desk_available"] if onboard else
                vstatus["camera_available"] and selected == vstatus["source"] and selected != "none"
            ):
                return {
                    "source": "none",
                    "target": focus or None,
                    "captured": False,
                    "reason": "camera_disabled_or_unavailable",
                    "can_locate_on_virtual_desk": False,
                    "verified_motion": False,
                }
            if selected == "virtual_desk":
                desk_view_revision = virtual_media.desk_view_revision(robot_id)
            vframe = virtual_media.latest_frame(robot_id)
            # A reset during capture or detection must also retire the writes
            # queued behind this read, even when no usable result comes back.
            if onboard or vframe is not None:
                _remember_visual_check()
            if onboard:
                # Share one exposure even if the renderer yields during capture.
                async with desk_capture_lock:
                    if not _look_permitted():
                        raise RuntimeError("camera_consent_revoked_or_superseded")
                    cached = state_bag.get("desk_frame") if state_bag is not None else None
                    if cached is None:
                        pixels = await head.snapshot()
                        if not _look_permitted():
                            raise RuntimeError("camera_consent_revoked_or_superseded")
                        vframe = virtual_media.record_desk_view(robot_id, pixels, source_epoch)
                        if state_bag is not None:
                            state_bag["desk_frame"] = (desk_view_revision, vframe)
                    else:
                        revision, vframe = cached
                        if revision != desk_view_revision or vframe.source_epoch != source_epoch:
                            raise RuntimeError("camera_frame_expired_or_revoked")
            if vframe is None and (
                host.settings.virtual_interactive or vstatus["source"] == "webcam"
            ):
                return {
                    "source": vstatus["source"], "captured": False,
                    "can_locate_on_virtual_desk": False, "verified_motion": False,
                    "reason": "no_current_frame",
                }
            if vframe is not None:
                age_limit -= max(0.0, received - vframe.received_at)
                if not _look_permitted():
                    raise RuntimeError("camera_frame_expired_or_revoked")
                result = {
                    "source": vframe.source,
                    "source_epoch": vframe.source_epoch,
                    "target": focus or None,
                    "captured": True,
                    "bytes": len(vframe.jpeg_bytes),
                    "width": vframe.width,
                    "height": vframe.height,
                    "received_at": vframe.received_at,
                    "can_locate_on_virtual_desk": virtual_media.can_locate_on_virtual_desk(
                        robot_id, vframe,
                    ),
                    "vision_model_configured": bool(
                        str(getattr(host.settings, "vision_model", "")).strip()
                    ),
                    "vlm_available": bool(vstatus["vision_available"]),
                    "verified_motion": False,
                }
                if (
                    vframe.source == "virtual_desk" and host.settings.virtual_interactive
                    and (focus or (onboard and survey))
                ):
                    view, subject = await ground_desk_view(
                        host.coordinator.vision, vframe, visual_search_label(focus),
                    )
                    if survey and proactive is None and call.arguments.get("question"):
                        # A scene inventory cannot settle a comparison or an ambiguous reference.
                        view.pop("detected", None)
                        view.pop("boxes", None)
                        view.pop("selectable_labels", None)
                        subject = None
                    result.update(view)
                    if view.get("surveyed_shapes") and not result["vision_model_configured"]:
                        webcam = vstatus["source"] == "webcam" and vstatus["camera_available"]
                        result["other_views"] = ["webcam"] if webcam else []
                    choices = tuple(view.get("selectable_labels", ()))
                    if state_bag and (subject or choices):
                        state_bag["candidate_looks"][call.call_id] = _ProjectLook(
                            state_bag.get("planning_projects", frozenset()), subject,
                            time.time() - (time.monotonic() - vframe.received_at),
                            state_bag["turn_permitted"], choices,
                        )
                scene = host.scene

                def current_image() -> bool:
                    return (
                        _look_permitted()
                        and host.scene is scene
                        and virtual_media.current_frame(robot_id, vframe)
                        and virtual_media.status(
                            robot_id, vision_model=host.settings.local_vision_model,
                        )["vision_available"]
                    )

                answer = getattr(scene, "answer", None)
                if vstatus["vision_available"] and callable(answer):
                    if not current_image():
                        raise RuntimeError("camera_consent_revoked_or_superseded")
                    if isinstance(scene, OllamaScene):
                        if not is_local_endpoint(scene.url):
                            raise RuntimeError("observation_unavailable")
                        description = await answer(
                            question, [vframe.jpeg_bytes], admit=current_image,
                        )
                    else:
                        description = await answer(question, [vframe.jpeg_bytes])
                    if not current_image():
                        raise RuntimeError("camera_consent_revoked_or_superseded")
                    if description == VISION_ABSTENTION:
                        raise RuntimeError("observation_unavailable")
                    if isinstance(description, str):
                        result["description"] = description.strip()[:400]
                if not _look_permitted() or not virtual_media.current_frame(robot_id, vframe):
                    raise RuntimeError("camera_consent_revoked_or_superseded")
                return result

        _remember_visual_check()
        if mm is not None:
            def keep_receipt(scope: Callable[[], bool], age: Callable[[], bool]) -> None:
                nonlocal camera_scope, camera_age
                camera_scope, camera_age = scope, age

            looked = await mm.look(
                robot_id, question, turn_is_current=_look_permitted, on_validated=keep_receipt,
            )
            if not _look_permitted():
                raise RuntimeError("camera_consent_revoked_or_superseded")
            if looked["answer"] == VISION_ABSTENTION:
                raise RuntimeError("observation_unavailable")
            result = {
                "source": looked["source"], "target": focus or None,
                "description": looked["answer"], "vlm_source": "multimodal_look",
                "frames_used": looked["frames_used"],
                "oldest_frame_age_ms": looked["oldest_frame_age_ms"],
                "latest_frame_age_ms": looked["latest_frame_age_ms"],
                "captured": True, "verified_motion": False,
            }
        else:
            if host.settings.mode == "hardware":
                raise RuntimeError("camera_unavailable")
            # Head-only simulation fixtures have no streaming camera owner.
            jpeg = await host.heads[robot_id].snapshot()
            if not _look_permitted():
                raise RuntimeError("camera_consent_revoked_or_superseded")
            if not isinstance(jpeg, (bytes, bytearray)) or not jpeg:
                raise RuntimeError("camera_unavailable")
            result = {
                "source": "head_snapshot", "target": focus or None, "captured": True,
                "bytes": len(jpeg), "verified_motion": False, "vlm_available": False,
            }
            answer = getattr(host.scene, "answer", None)
            if callable(answer):
                description = await answer(question, [bytes(jpeg)])
                if isinstance(description, str) and description.strip():
                    result.update(description=description.strip()[:400],
                                  vlm_source="scene_answer", vlm_available=True)
        if not _look_permitted():
            raise RuntimeError("camera_consent_revoked_or_superseded")
        return result

    async def handle_inspect(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        target = str(call.arguments.get("target") or "").strip().casefold()
        if target not in ("status", "aux_status", "pickup_status"):
            raise ValueError("Unsupported inspect target")
        evidence = proactive.evidence if proactive is not None else None

        def _inspect_current() -> bool:
            if proactive is None:
                return True
            ts = getattr(host, "turn_states", {}).get(robot_id)
            if ts is not None and ts.generation != turn.turn_generation:
                return False
            return bool(proactive.permitted()) and (evidence is None or bool(evidence.permitted()))

        if not _inspect_current():
            raise RuntimeError("tool_candidate_superseded")
        try:
            if target == "pickup_status":
                receipt: dict[str, Any] = dict(proactive_pickup_status_receipt(host, robot_id))
            else:
                receipt = dict(await host._proactive_tool_receipt(robot_id, target))
        except NoFreshProactiveEvidence as exc:
            if not _inspect_current():
                raise RuntimeError("tool_result_superseded") from exc
            reason: str = (
                "head_unreachable"
                if isinstance(exc, UnreachableProactiveAux)
                else "no_fresh_optional_evidence"
            )
            unavailable = unavailable_proactive_aux(
                robot_id,
                source=HEAD_READ_ONLY_RECEIPT_SOURCES[host.settings.mode]["aux_status"],
                reason=reason,
            )
            if state_bag is not None:
                state_bag["last_inspect_receipt"] = unavailable
                if reason == "head_unreachable":
                    state_bag["head_unreachable_seen"] = True
            return unavailable
        if not _inspect_current():
            raise RuntimeError("tool_result_superseded")
        if "data" in receipt:
            if state_bag is not None:
                state_bag["last_inspect_receipt"] = receipt
            if evidence is not None:
                evidence.receipt = receipt
                evidence.received_at = (
                    receipt["received_at"] if "received_at" in receipt else time.monotonic()
                )
                evidence.received_continuous_at = (
                    receipt["received_continuous_at"]
                    if "received_continuous_at" in receipt
                    else continuous_monotonic()
                )
                evidence.source_age_s = receipt.get("fuel_age_s", 0.0)
            _cache_live_hardware_receipt(host, robot_id, target, receipt)
        return receipt

    async def handle_recall(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        evidence = proactive.evidence if proactive is not None else None
        exclude_id = proactive.exclude_event_id if proactive is not None else ""
        op = str(call.arguments.get("op") or "search").strip().casefold()
        raw_scope = str(call.arguments.get("scope") or "all").strip().casefold()
        scope = raw_scope if raw_scope in ("all", "memory", "spatial") else "all"
        include_memory = op == "read" or scope in ("all", "memory")
        include_spatial = op != "read" and scope in ("all", "spatial")

        def _recall_current() -> bool:
            if proactive is None:
                return True
            ts = getattr(host, "turn_states", {}).get(robot_id)
            if ts is not None and ts.generation != turn.turn_generation:
                return False
            return bool(proactive.permitted()) and (evidence is None or bool(evidence.permitted()))

        if not _recall_current():
            raise RuntimeError("tool_candidate_superseded")
        if evidence is not None:
            perm_fn = getattr(host, "_extended_tool_permission", None)
            if callable(perm_fn):
                if include_memory:
                    mem_check = perm_fn(robot_id, "memory_recall")
                    if callable(mem_check):
                        evidence.tool_permissions.append(mem_check)
                if include_spatial and (
                    scope == "spatial"
                    or (
                        getattr(host, "spatial", None) is not None
                        and (
                            host.settings.mode != "hardware"
                            or getattr(host.settings, "voice_vision_tools_enabled", False)
                        )
                    )
                ):
                    spatial_check = perm_fn(robot_id, "spatial_recall")
                    if callable(spatial_check):
                        evidence.tool_permissions.append(spatial_check)
        local_endpoint = is_local_endpoint(endpoint_url)
        retain = (state_bag or {}).get("local_recall_permissions")
        grant = None
        if retain is not None and proactive is None and turn.is_directed:
            grant = _recall_reply_permission(
                host, robot_id, memory=include_memory, spatial=include_spatial,
            )
        session_current = (state_bag or {}).get("session_valid")
        conversation = host.conversation
        stop_generation = conversation.stop_generation

        def request_current() -> bool:
            return (
                not host._closed
                and host.turn_states[robot_id].generation == turn.turn_generation
                and conversation.stop_generation == stop_generation
                and (session_current is None or session_current())
                and _recall_current()
            )

        local_data = await _execute_local_recall(
            host, robot_id, call.arguments, turn, exclude_event_id=exclude_id,
            request_current=request_current,
        )
        if grant is not None:
            spatial_data = local_data.get("spatial_recall")
            has_spatial_data = isinstance(spatial_data, Mapping) and bool(
                spatial_data.get("sightings")
            )
            retain[call.call_id] = lambda: grant(has_spatial_data)
            if local_endpoint:
                rows = local_data["episodes" if op == "read" else "memories"]
                sources = state_bag["evidence"].current_recall
                sources.update(row["event_id"] for row in rows if row["event_id"])
                if selected := local_data.get("memory_recall", {}).get("selected_core_fact"):
                    sources.add(_memory.core_fact_source(selected["slot"]))
        if not local_endpoint:
            # Q21: Never forward recalled local memory text to a remote endpoint.
            return {
                "local_only": True,
                "privacy_fenced": True,
                "local_reply": _synthesize_local_recall_reply(local_data),
                "memories": [],
                "standing_intents": [],
                "sightings": [],
            }
        recalled = local_data
        if not _recall_current():
            raise RuntimeError("tool_result_superseded")
        if (
            evidence is not None
            and proactive is not None
            and evidence.receipt is None
            and (
                recalled.get("memories")
                or recalled.get("memory_recall")
                or recalled.get("spatial_recall")
            )
        ):
            evidence.receipt = {"source": "local_memory_recall", "data": recalled}
        return recalled

    async def handle_express(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        mood = str(call.arguments.get("mood") or "neutral").strip().casefold()
        event = model_mood_event(mood) or "mood:neutral"
        ts = getattr(host, "turn_states", {}).get(robot_id)
        if (ts is not None and ts.generation != turn.turn_generation) or host_stopped(
            host, robot_id,
        ):
            return {
                "mood": mood,
                "sent": False,
                "displayed": False,
                "status": "rejected",
                "event": event,
                "style_sent": False,
                "reason": "superseded_or_stopped",
            }
        cue = host._head_face_event(robot_id)
        face_sent = False
        face_reason: str | None = None
        if cue is None:
            face_reason = "face_unavailable"
        else:
            try:
                await cue(event)
                face_sent = True
                if state_bag is not None:
                    state_bag["expressed_face"] = True
            except (HeadError, OSError, TimeoutError, asyncio.TimeoutError):
                face_reason = "face_error"
        style_sent = False
        style_payload: dict[str, object] | None = None
        raw_style = call.arguments.get("style_update")
        current = (state_bag or {}).get("turn_permitted")
        if isinstance(raw_style, Mapping) and (current is None or current()):
            try:
                style = ExpressionStyle(
                    blink_cadence_s=float(raw_style.get("blink_cadence_s", 4.0)),
                    gaze_curiosity=float(raw_style.get("gaze_curiosity", 0.5)),
                    resting_mood=str(raw_style.get("resting_mood", mood or "neutral")),
                )
                style_payload = style.as_dict()
                head = host.heads.get(robot_id)
                setter = getattr(head, "set_expression_style", None) if head is not None else None
                if callable(setter):
                    res = setter(style)
                    if inspect.isawaitable(res):
                        await res
                    style_sent = True
            except (ValueError, HeadError, OSError, TimeoutError, asyncio.TimeoutError):
                style_sent = False
        out: dict[str, object] = {
            "mood": mood,
            "sent": face_sent,
            "displayed": face_sent,
            "status": "displayed" if face_sent else "rejected",
            "event": event,
            "style_sent": style_sent,
        }
        if face_reason is not None:
            out["reason"] = face_reason
        if style_payload is not None:
            out["style"] = style_payload
        return out

    async def handle_idea(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        op = str(call.arguments.get("op") or "save").strip().casefold()
        raw_tags = call.arguments.get("context_tags")
        tags = (
            tuple(str(t)[:32] for t in raw_tags if isinstance(t, str) and t.strip())
            if isinstance(raw_tags, (list, tuple)) else None
        )
        reconsider_raw = call.arguments.get("reconsider_at")
        reconsider_present = "reconsider_at" in call.arguments
        reconsider_val = (
            float(reconsider_raw)
            if type(reconsider_raw) in (int, float)
            else (None if reconsider_present else ...)
        )
        if op in ("retire", "dismiss"):
            idea_id = str(call.arguments.get("idea_id") or "").strip()
            dismissed = host.memory.dismiss_idea(
                idea_id, robot_id=robot_id, source_event_id=_valid_event_id(turn.source_event_id),
            )
            return {
                "retired": dismissed is not None,
                "idea_id": idea_id,
                "state": dismissed.state if dismissed is not None else None,
            }
        if op == "revisit":
            idea_id = str(call.arguments.get("idea_id") or "").strip()
            revisit_fn = getattr(host.memory, "revisit_idea", None)
            if not callable(revisit_fn):
                raise RuntimeError("idea_revisit_unavailable")
            extend_raw = call.arguments.get("extend_ttl_s")
            extend_ttl_s = (
                float(extend_raw) if type(extend_raw) in (int, float) else 3600.0
            )
            summary_raw = call.arguments.get("summary")
            summary = (
                str(summary_raw).strip()[:240]
                if isinstance(summary_raw, str) and summary_raw.strip()
                else None
            )
            revisited = revisit_fn(
                idea_id,
                robot_id=robot_id,
                summary=summary,
                context_tags=tags,
                extend_ttl_s=extend_ttl_s,
                reconsider_at=reconsider_val,
                source_event_id=_valid_event_id(turn.source_event_id),
            )
            return {
                "revisited": revisited is not None,
                "idea_id": idea_id,
                "state": revisited.state if revisited is not None else None,
                "expires_at": revisited.expires_at if revisited is not None else None,
                "reconsider_at": revisited.reconsider_at if revisited is not None else None,
            }
        # A private proposal may change the experiment, never the owner's evidence.
        directed = turn.role == "human" and turn.is_directed
        step = call.arguments.get("last_verified_step") if directed else None
        verified_step = step.strip()[:240] if isinstance(step, str) else None
        look = None
        if look_id := call.arguments.get("look_call_id"):
            look = (state_bag or {}).get("completed_looks", {}).get(look_id)
            if look is None:
                raise RuntimeError("project_observation_unavailable")
            look = look.select(call.arguments.get("observed_label"))
        if op == "promote_project":
            title = str(call.arguments.get("title") or "").strip()[:120]
            summary = str(call.arguments.get("summary") or "").strip()[:240]
            origin_idea = call.arguments.get("idea_id")
            origin_idea_id = (
                origin_idea.strip()
                if isinstance(origin_idea, str) and origin_idea.strip()
                else None
            )
            source_event_id = _valid_event_id(turn.source_event_id)
            proposed_id = f"proj_{uuid.uuid4().hex[:16]}"
            proj = host.memory.create_project(
                robot_id,
                title,
                summary,
                last_verified_step=verified_step or "",
                evidence_source="conversation" if directed else turn.role,
                next_experiment=str(call.arguments.get("next_experiment") or "")[:240],
                origin_idea_id=origin_idea_id,
                source_event_id=source_event_id,
                project_id=proposed_id,
                desk_observation=look.read if look else None,
                reconsider_at=(
                    float(reconsider_raw) if type(reconsider_raw) in (int, float) else None
                ),
            )
            # The same source can replay its own unchanged idea promotion.
            # A new request finding an old root has not created a project.
            replay = (
                look is None and origin_idea_id is not None and source_event_id is not None
                and proj.source_event_id == source_event_id and proj.revision == 1
                and proj.title == title and proj.summary == summary
            )
            return {
                "created": proj.id == proposed_id or replay,
                "project_id": proj.id,
                "revision": proj.revision,
                "state": proj.state,
                **({"observation_recorded": (
                    proj.id == proposed_id and proj.observation_event_id == source_event_id
                    and proj.observed_label == look.label and proj.observed_at == look.at
                )} if look else {}),
            }
        if op in ("update_project", "pause_project", "retire_project"):
            project_id = str(call.arguments.get("project_id") or "").strip()
            existing = host.memory.get_project(robot_id, project_id)
            if existing is None:
                raise RuntimeError("project_not_found_for_robot")
            if existing.state == "paused" and (not directed or op == "update_project"):
                raise RuntimeError("project_paused")
            # A late decision cannot borrow a newer revision from the store.
            planned = (state_bag or {}).get("project_revisions", {}).get(project_id)
            exp_rev = call.arguments.get("expected_revision")
            if exp_rev is None:
                exp_rev = planned
            if exp_rev is None or (planned is not None and exp_rev != planned):
                raise _memory.ProjectRevisionConflict("Project revision conflict")
            if op == "retire_project":
                retired = host.memory.update_project(
                    robot_id, project_id, exp_rev, state="retired",
                    previous_edit_revision=edited_projects.get(project_id),
                    source_event_id=_valid_event_id(turn.source_event_id),
                )
                return {"retired": True, "project_id": project_id, "state": retired.state}
            if look and (project_id, exp_rev) not in look.projects:
                raise RuntimeError("project_observation_unavailable")
            updated = host.memory.update_project(
                robot_id,
                project_id,
                exp_rev,
                title=(
                    str(call.arguments["title"]).strip()[:120]
                    if isinstance(call.arguments.get("title"), str)
                    and call.arguments["title"].strip()
                    else None
                ),
                summary=(
                    str(call.arguments["summary"]).strip()[:240]
                    if isinstance(call.arguments.get("summary"), str)
                    else None
                ),
                last_verified_step=verified_step,
                next_experiment=(
                    str(call.arguments["next_experiment"]).strip()[:240]
                    if isinstance(call.arguments.get("next_experiment"), str)
                    else None
                ),
                state="paused" if op == "pause_project" else None,
                reconsider_at=reconsider_val,
                desk_observation=look.read if look else None,
                source_event_id=_valid_event_id(turn.source_event_id),
                previous_edit_revision=edited_projects.get(project_id),
            )
            edited_projects[project_id] = updated.revision
            return {
                "updated": True,
                "project_id": updated.id,
                "revision": updated.revision,
                "state": updated.state,
                **({"observation_recorded": True} if look else {}),
            }
        summary = str(call.arguments.get("summary") or "").strip()[:240]
        if not summary:
            raise ValueError("idea op='save' requires non-empty summary")
        ttl_raw = call.arguments.get("ttl_s")
        ttl_s = float(ttl_raw) if type(ttl_raw) in (int, float) else 3600.0
        saved = host.memory.save_idea(
            robot_id,
            summary,
            context_tags=tags or (),
            ttl_s=ttl_s,
            reconsider_at=(
                float(reconsider_raw) if type(reconsider_raw) in (int, float) else None
            ),
            source_event_id=_valid_event_id(turn.source_event_id),
        )
        return {
            "saved": True,
            "kind": "temporary_idea",
            "expires_at": saved.expires_at,
            "idea_id": saved.id,
            "state": saved.state,
            "reconsider_at": saved.reconsider_at,
        }

    async def handle_approach(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        if not approach_motion_ready(host, robot_id, motion_generation=motion_generation):
            raise RuntimeError("approach_requires_active_motion_and_pose")
        raw_max_steps = call.arguments.get("max_steps")
        if raw_max_steps is None:
            max_steps: int | None = None
        elif is_int_in_range(raw_max_steps, 1, 12):
            max_steps = raw_max_steps
        else:
            raise ValueError("approach max_steps must be an integer in 1..12")
        target = str(call.arguments.get("target") or turn.active_target or "").strip()[:80]
        coordinator = getattr(host, "coordinator", None)
        approach = getattr(coordinator, "approach", None)
        out: dict[str, object] = {
            "target": target or None,
            "pickup_authorized": False,
            "verified_motion": False,
            "proposal": False,
            "dispatched": False,
        }
        if max_steps is not None:
            out["max_steps"] = max_steps
        if not target or not callable(approach):
            out["reason"] = "missing_target" if not target else "spatial_planner_unavailable"
            return out
        # The tool returns while the coordinator still owns future drive commands.
        turns = host.turn_states[robot_id]
        generation, priority = turn.turn_generation, turn.priority
        source_current = (state_bag or {}).get("source_current")

        def turn_current() -> bool:
            return (
                approach_motion_ready(host, robot_id, motion_generation=motion_generation)
                and not turns.superseded_since(generation, priority=priority)
                and (source_current is None or source_current())
            )

        try:
            job = await approach(
                robot_id,
                label=target,
                session_id=f"brain-{robot_id}",
                turn_id=f"turn-{turn.turn_generation}",
                max_steps=max_steps,
                turn_current=turn_current,
            )
        except (OperationError, ValueError) as exc:
            out["dispatch_error"] = str(exc)[:160]
            return out
        out.update(proposal=True, dispatched=True, job_id=job.id, job_state=job.state)
        return out

    return ActiveToolRegistry({
        "look": handle_look,
        "inspect": handle_inspect,
        "recall": handle_recall,
        "express": handle_express,
        "remind": partial(_handle_remind, host, robot_id, state_bag),
        "idea": handle_idea,
        "approach": handle_approach,
    })


async def record_brief_outcome(
    host: Any,
    robot_id: str,
    *,
    turn: InteractionTurn,
    action: str,
    outcome: str,
    revision: int,
    playback_confirmed: bool = False,
    confirmed_style_order: int | None = None,
    source: str = "brain_outcome",
) -> None:
    recorder = getattr(host.memory, "record_outcome", None)
    if not callable(recorder):
        return
    # Strictly metadata only: never persist raw transcripts, audio, or images.
    label = turn.active_target or ("directed" if turn.is_directed else "event")
    cue = f"{turn.role}:{label}".strip()[:64]
    event_id = _valid_event_id(turn.source_event_id)
    persisted_outcome = (
        CONFIRMED_SPEECH_OUTCOMES.get(outcome, outcome)
        if playback_confirmed else outcome
    )
    teach_style = (
        playback_confirmed and confirmed_style_order is not None and event_id is not None
        and action == "speak" and outcome == "spoken"
    )
    try:
        # Preserve the terminal event's time, not the eventual worker/SQL time.
        write = partial(
            recorder,
            robot_id,
            revision=max(0, int(revision)),
            event_id=event_id,
            cue=cue,
            chosen_action=action[:40],
            outcome=persisted_outcome[:40],
            confirmed_style_role=turn.role if teach_style else None,
            confirmed_style_order=confirmed_style_order if teach_style else None,
            now=time.time(),
        )
        await host.conversation.memory_admission.submit_optional(
            request_id=event_id or f"outcome_{uuid.uuid4().hex}",
            robot_id=robot_id,
            source=source,
            kind="outcome",
            consent_epoch=0,
            observed_at=time.monotonic(),
            write=write,
            coalescable=False,
        )
    except Exception:
        # The response and any accepted effect do not depend on a best-effort log.
        pass


def record_feedback_fact(
    host: Any,
    robot_id: str,
    *,
    event_id: str,
    outcome_id: str,
    feedback: str,
) -> None:
    """Consolidate the retained outcome’s operator feedback into semantic memory."""
    host.memory.save_feedback_fact(
        robot_id, event_id, outcome_id, feedback, host.settings.voice_memory_consent_generation,
    )


def _claim_quantity_current(receipt: Mapping[str, object], field: int) -> bool:
    quantity = aux_claim_quantity(receipt, field)
    if quantity is None:
        return True  # existing status receipt contract
    try:
        return current_aux_quantity_age(
            receipt, quantity, now=time.monotonic(), now_continuous=continuous_monotonic(),
        ) is not None
    except OSError:
        return False


def _project_current_aux_summaries(
    robot_id: str, tool_summaries: Sequence[Mapping[str, object]],
) -> list[dict[str, object]]:
    cleaned: list[dict[str, object]] = []
    try:
        now, continuous_now = time.monotonic(), continuous_monotonic()
    except OSError:
        now = continuous_now = -1.0
    for item in tool_summaries:
        entry = dict(item)
        receipt = entry.get("data")
        if (entry.get("name") == "inspect" and isinstance(receipt, Mapping)
                and isinstance(receipt.get("data"), Mapping)
                and any(key in receipt["data"] for key in ("fuel_gauge", "sht41", "bmp280"))):
            projected, _ = project_current_aux_quantities(
                receipt, now=now, now_continuous=continuous_now,
            )
            entry["data"] = (
                projected if projected["data"] else unavailable_proactive_aux(
                    robot_id, source=receipt["source"], reason="no_fresh_optional_evidence",
                )
            )
        cleaned.append(entry)
    return cleaned


_FOLLOWUP_WINDOW_S = 60.0
_TIMER_PROMISE = re.compile(
    r"\b(?:i(?:['’]ll| will|['’]m going to) "
    r"(?:(?:remind|notify|alert|ping) you|let you know (?:in|when|after))"
    r"|(?:i(?:['’]ve| have)? |i(?:['’]ll| will) )(?:set|save[ds]?|schedule[ds]?|create[ds]?) "
    r"(?:a |the |your )?(?:timer|reminder|alarm)"
    r"|(?:timer|reminder|alarm)(?: is| has been| was|['’]s)? (?:set|saved|scheduled|created))\b",
    re.I,
)


def _bind_timer_create(call: ToolCall, timer: SpokenTimer) -> ToolCall:
    """Complete missing text only on a selected create. Schema and ownership still apply."""
    if (
        call.name != "remind" or not isinstance(call.arguments, Mapping)
        or call.arguments.get("op", "create") != "create"
    ):
        return call
    args = dict(call.arguments)
    for key, text in (("trigger_query", timer.query), ("message", timer.message)):
        value = args.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            args[key] = text
    return replace(call, arguments=args)


def _timer_owner(host: Any, robot_id: str):
    if (
        host._closed or host.is_quiet(robot_id) or host._timed_quiet_active(robot_id)
        or host._quiet_hours_active() or host_stopped(host, robot_id)
    ):
        return None
    state = host.states[robot_id]
    return (
        state.generation, state.quiet_revision,
        host.conversation.stop_generation, host.settings.model_endpoint,
    )


def _timer_current(host: Any, robot_id: str, question: TimerQuestion) -> bool:
    age = host._observation_age_s(question.asked_at, question.asked_continuous_at)
    return (
        question.task.text is not None and age is not None and age <= _FOLLOWUP_WINDOW_S
        and question.owner == _timer_owner(host, robot_id)
        and (question.session_valid is None or question.session_valid())
    )


def _expire_timer_question(ref: weakref.ReferenceType[TurnState], generation: int) -> None:
    # The expiry must not keep a closed owner alive or retire a newer question.
    turns = ref()
    if turns and turns.timer_question and turns.timer_question.generation == generation:
        turns.timer_question = None


@dataclass(slots=True)
class _TurnSettlement:
    event_id: str
    generation: int
    future: asyncio.Future[BrainDecision]
    retired: BrainDecision | None = None
    owner_finished: bool = False
    waiter_count: int = 0
    evidence: _TurnEvidence = field(default_factory=_TurnEvidence)

    def silence(self) -> BrainDecision:
        return BrainDecision(action="silence", turn_generation=self.generation)

    def resolve(self, result: BrainDecision) -> None:
        if not self.future.done():
            self.future.set_result(result)

    def retire(self) -> BrainDecision:
        if self.retired is None:
            self.retired = self.silence()
            self.resolve(self.retired)
        return self.retired


@dataclass(frozen=True, slots=True)
class _CachedTurn:
    decision: BrainDecision
    sources: frozenset[str] = frozenset()
    permission: Callable[[], bool] | None = None


class TurnReplies:
    """One pet's outstanding requests and bounded replies, owned by the controller loop."""

    def __init__(self) -> None:
        self.pending: dict[str, _TurnSettlement] = {}
        # None means an effect committed but the reply failed. Never keep the exception.
        self.completed: dict[str, _CachedTurn | None] = {}

    @staticmethod
    def _replay(decision: BrainDecision, permission: Callable[[], bool] | None) -> BrainDecision:
        if permission is not None and not permission():
            return BrainDecision(action="silence", turn_generation=decision.turn_generation)
        return decision

    async def reserve(self, event_id: str, generation: int) -> _TurnSettlement | BrainDecision:
        if event_id in self.completed:
            cached = self.completed[event_id]
            if cached is None:
                raise RuntimeError("Previous turn applied a tool effect before its reply failed")
            return self._replay(cached.decision, cached.permission)
        owner = self.pending.get(event_id)
        if owner is None:
            future = asyncio.get_running_loop().create_future()
            future.add_done_callback(lambda f: None if f.cancelled() else f.exception())
            owner = _TurnSettlement(event_id, generation, future)
            self.pending[event_id] = owner
            return owner

        owner.waiter_count += 1
        try:
            result = await asyncio.shield(owner.future)
            # Forget or close may run after resolution but before this caller resumes.
            return owner.retired or self._replay(result, owner.evidence.permission)
        finally:
            owner.waiter_count -= 1
            self._release(owner)

    def _release(self, owner: _TurnSettlement) -> None:
        if owner.owner_finished and not owner.waiter_count:
            self.pending.pop(owner.event_id, None)

    def finish(self, owner: _TurnSettlement) -> None:
        if not owner.future.done():
            owner.future.cancel()
        owner.owner_finished = True
        self._release(owner)

    def _store(self, event_id: str, item: _CachedTurn | None) -> None:
        self.completed[event_id] = item
        while len(self.completed) > _MAX_COMPLETED_TURNS_PER_ROBOT:
            self.completed.pop(next(iter(self.completed)))

    def publish(
        self, owner: _TurnSettlement, result: BrainDecision, *,
        supplied_target: str | None = None,
        redact_joined: bool = False, redact_cached: bool = False,
    ) -> BrainDecision:
        if owner.retired is not None:
            return owner.retired
        joined = owner.silence() if redact_joined else result
        cached = owner.silence() if redact_cached else joined
        # Echoing an explicit target alone creates no dependency on prior projects.
        derived = cached.text or cached.tool_results or cached.active_target != supplied_target
        sources = frozenset(owner.evidence.sources) if derived else frozenset()
        self._store(owner.event_id, _CachedTurn(cached, sources, owner.evidence.permission))
        owner.resolve(joined)
        return result

    def fail(
        self, owner: _TurnSettlement, error: BaseException, *,
        terminal: bool, committed: bool, local_recall: bool,
    ) -> None:
        if owner.retired is not None:
            return
        if terminal:
            # The terminal write may outlive its caller. Do not replay that response.
            self.publish(owner, owner.silence())
            return
        if committed:
            self._store(owner.event_id, _CachedTurn(owner.silence()) if local_recall else None)
        if not owner.future.done():
            owner.future.set_exception(error)

    def forget(self, event_ids: Sequence[str]) -> None:
        forgotten = set(event_ids)
        for key, cached in self.completed.items():
            if cached is not None and (
                key in forgotten or not cached.sources.isdisjoint(forgotten)
            ):
                self.completed[key] = _CachedTurn(BrainDecision(
                    action="silence", turn_generation=cached.decision.turn_generation,
                ))
        for key, owner in self.pending.items():
            if key in forgotten or not owner.evidence.sources.isdisjoint(forgotten):
                retired = owner.retire()
                # A committed failure remains a failure even after redaction.
                if key not in self.completed or self.completed[key] is not None:
                    self._store(key, _CachedTurn(retired))

    def close(self) -> None:
        for owner in self.pending.values():
            owner.retire()
        self.pending.clear()
        self.completed.clear()


async def run_brain_turn(
    host: Any,
    robot_id: str,
    turn: InteractionTurn,
    *,
    chat: Any = None,
    max_tool_rounds: int | None = None,
    proactive: ProactiveTurnContext | None = None,
    evaluate_only: bool = False,
    session_valid: Callable[[], bool] | None = None,
) -> BrainDecision:
    """Execute one unified TurnState + 7-tool ActiveToolRegistry + chat.decide() turn.

    Serves both directed human/CLI/voice turns and live autonomous/proactive
    turns with identical tool schemas, physical truthfulness vetoes, evidence
    freshness fences, and Q8 playback/bid lifecycle tracking.
    """
    if robot_id not in host.states:
        raise KeyError(f"Unknown robot_id: {robot_id}")
    budget = InvestigationBudget(
        max_tool_rounds, scheduled=bool(proactive and proactive.scheduled_activity),
    )
    robot = host.settings.robot(robot_id)
    state = host.states[robot_id]
    turn_state = host.turn_states[robot_id]
    if host._closed:
        return BrainDecision(action="silence", turn_generation=turn_state.generation)
    if turn.priority == PRIORITY_STOP or host_stopped(host, robot_id):
        snap = turn_state.on_stop()
        turn_state.finish(snap.value)
        return BrainDecision(
            action="silence", active_target=snap.active_target, turn_generation=snap.value,
        )
    if session_valid is not None and not session_valid():
        return BrainDecision(
            action="silence",
            active_target=turn_state.active_target,
            turn_generation=turn_state.generation,
        )
    if not turn.is_directed and (
        host.is_quiet(robot_id)
        or host._quiet_hours_active()
        or host._timed_quiet_active(robot_id)
    ):
        if proactive is not None:
            state.suppressed += 1
            state.last_initiative_suppression = (
                "scheduled_quiet_hours"
                if host._quiet_hours_active()
                else (
                    "timed_quiet_active"
                    if host._timed_quiet_active(robot_id)
                    else "model_context_superseded"
                )
            )
        blocked_generation = turn_state.generation
        blocked_observer_generation = state.generation
        if proactive is not None and not evaluate_only:
            host._begin_terminal_accounting(
                robot_id, scheduled_activity=proactive.scheduled_activity,
                generation=proactive.generation,
            )
        await record_brief_outcome(
            host, robot_id, turn=turn, action="silence", outcome="blocked_quiet", revision=0,
        )
        return BrainDecision(
            action="silence",
            active_target=(
                turn_state.active_target
                if turn_state.generation == blocked_generation
                and state.generation == blocked_observer_generation
                and not host._closed and not host_stopped(host, robot_id)
                and (session_valid is None or session_valid())
                else None
            ),
            turn_generation=blocked_generation,
        )

    def _plan_current() -> bool:
        if proactive is None:
            return True
        if not host._camera_offer_current(proactive.vision_epoch):
            return False
        if proactive.change.kind == "battery_low":
            return proactive.offered_at > state.last_battery_recovery_at
        pending = state.deferred_speech_candidate
        if not proactive.scheduled_activity or pending is None:
            return True
        event, owner, camera, received_at = pending[:4]
        if (
            owner != proactive.generation
            or camera
            or event.kind not in DIRECT_INTERACTION_KINDS
            or received_at <= proactive.offered_at
        ):
            return True
        age = host._observation_age_s(received_at, state.deferred_speech_continuous_at)
        return age is None or age > host.max_observation_age

    if proactive is not None and not _plan_current():
        return BrainDecision(
            action="silence",
            active_target=turn_state.active_target,
            turn_generation=turn_state.generation,
        )

    explicit_event_id = _valid_event_id(turn.source_event_id)
    replies = host._turn_replies[robot_id]
    owned_settlement = None
    if explicit_event_id is not None and proactive is None and not evaluate_only:
        reservation = await replies.reserve(explicit_event_id, turn_state.generation)
        if isinstance(reservation, BrainDecision):
            return reservation
        owned_settlement = reservation

    # Capture the original request's motion permission generation before
    # durable admission yields. A later OFF/ON cannot authorize this request.
    motion_generation = getattr(robot, "motion_toggle_generation", 0)
    admission_generation = turn_state.generation
    start_gen: int | None = None
    bid_id: str | None = None
    transmitted = False
    local_reply_grant: Callable[[], bool] | None = None
    completed_effect = False
    local_recall_permissions: dict[str, Callable[[], bool]] = {}
    terminal_started = False
    admitted_target: TargetReference | None = None
    planning_target_ref: TargetReference | None = None

    def _retire_unsent_bid() -> None:
        nonlocal bid_id
        if bid_id is not None and not transmitted:
            host.proactive_bids.cancel_neutral(bid_id, reason="not_transmitted")
            host._bid_fences.pop(bid_id, None)
            bid_id = None

    def _retired_reply() -> BrainDecision | None:
        return owned_settlement.retired if owned_settlement is not None else None

    planning = owned_settlement.evidence if owned_settlement else _TurnEvidence()

    def _source_current() -> bool:
        for lease in planning.reminders.values():
            if lease.target is None or not host.memory.standing_target_current(
                lease, lease.target, first_transfer=True,
            ):
                return False
        if proactive is not None and not planning.permitted():
            return False
        if admitted_target is not None and not admitted_target.permitted():
            return False
        return _retired_reply() is None and all(
            target is None or target.text is not None
            for target in (admitted_target, planning_target_ref)
        )

    try:
        memory = getattr(host, "memory", None)
        if owned_settlement is not None and memory is not None:
            stop_generation = host.conversation.stop_generation
            try:
                replay_fenced = await host.conversation._run_tracked_memory_read(
                    memory.event_replay_fenced, robot_id, explicit_event_id,
                )
            except (sqlite3.Error, OSError) as exc:
                if _source_current():
                    raise RuntimeError("Local memory unavailable") from exc
                # A successful exact Forget already settled this provisional
                # source, independently of the now-failed read result.
                replay_fenced = False
            retired = _retired_reply()
            if replay_fenced or retired is not None:
                blank = retired or BrainDecision(
                    action="silence", turn_generation=admission_generation,
                )
                return replies.publish(owned_settlement, blank)
            if (
                host._closed or host_stopped(host, robot_id)
                or host.conversation.stop_generation != stop_generation
                or (session_valid is not None and not session_valid())
                or turn_state.superseded_since(admission_generation, priority=turn.priority)
            ):
                blank = BrainDecision(action="silence", turn_generation=turn_state.generation)
                return replies.publish(owned_settlement, blank)

        turn_event_id = (
            explicit_event_id
            or (_valid_event_id(proactive.exclude_event_id) if proactive is not None else None)
            or f"turn_{uuid.uuid4().hex[:12]}"
        )
        prior_target = turn_state.active_target_reference
        if turn.role == "human" and turn.is_directed and not evaluate_only and proactive is None:
            pending = turn_state.pending_target_reference
            if pending is not None and pending.text:
                prior_target = pending
        supplied_target = (
            TargetReference(turn.active_target, turn_event_id)
            if turn.active_target is not None else None
        )
        # Optional sensor prose is not a human follow-up, even if it says "one".
        conversational_followup = (
            turn.priority != PRIORITY_INITIATIVE or (turn.role == "human" and turn.is_directed)
        )
        inherit_target = supplied_target is not None or (
            conversational_followup and _should_inherit_active_target(
                turn.text, prior_target.text if prior_target is not None else None,
            )
        )
        inherited = prior_target if inherit_target else None
        if (
            turn.turn_generation == 0 and turn.device_session_id is not None
            and session_valid is not None and turn.role == "human" and turn.is_directed
            and turn.priority == PRIORITY_HUMAN_SPEECH
            and proactive is None and not evaluate_only
        ):
            # A signed follow-up can refer to an interrupted correction. Keep its
            # original source so Forget still retires the inherited subject.
            start_gen = turn_state.on_human_speech_onset().value
            admitted_target = (
                supplied_target if supplied_target is not None and supplied_target.text
                else inherited or turn_state.active_target_reference
            )
        elif turn.turn_generation > 0 and turn.turn_generation == turn_state.generation:
            start_gen = turn_state.generation
            admitted_target = supplied_target if supplied_target is not None else inherited
        else:
            snap = turn_state.try_advance(
                priority=turn.priority,
                active_target=supplied_target,
                preserve_target=inherit_target,
            )
            if snap is None:
                blank = BrainDecision(
                    action="silence",
                    active_target=turn_state.active_target,
                    turn_generation=turn_state.generation,
                )
                if owned_settlement is not None:
                    owned_settlement.resolve(blank)
                return blank
            start_gen = snap.value
            admitted_target = (
                supplied_target
                if supplied_target is not None and supplied_target.text else inherited
            )
        if owned_settlement is not None:
            owned_settlement.generation = start_gen
        planning_target_ref = admitted_target
        turn_state.bind_admitted_target(start_gen, admitted_target)
        active_target = admitted_target.text if admitted_target is not None else None
        inherited_private_target = (
            admitted_target is not None and admitted_target.source_event_id != turn_event_id
        )
        active_turn = replace(
            turn, robot_id=robot_id, turn_generation=start_gen, active_target=active_target,
            source_event_id=turn_event_id,
        )
        # These diagnostics belong to this event, not the earlier target's event.
        # Do not create another retained copy of inherited private context.
        outcome_turn = (
            replace(active_turn, active_target=None) if inherited_private_target else active_turn
        )
        endpoint_url = host.settings.model_endpoint_url
        local_model = is_local_endpoint(endpoint_url)
        # Consume before any model await. A failed or unrelated answer cannot be retried
        # with another event, and a signed bridge session cannot inherit a Mac request.
        correction = turn_state.reminder_correction
        if not evaluate_only and turn.role == "human":
            turn_state.reminder_correction = None
        previous, turn_state.timer_question = turn_state.timer_question, None
        mac_request = (
            not evaluate_only and proactive is None and turn.device_session_id is None
            and turn.role == "human" and turn.is_directed and turn.priority == PRIORITY_HUMAN_SPEECH
        )
        body = strip_spoken_address(
            turn.text, robot_name=robot.name,
            fleet_names=tuple(r.name for r in host.settings.robots if r.id != robot_id),
        ) if mac_request else None
        duration = parse_timer_answer(body)
        clarification = detail = None
        if local_model and body:
            # The model may ask about timing directly, without proposing a write first.
            try:
                parse_spoken_reminder(body)
            except UnclearReminderTime as error:
                clarification, detail = str(error), error.detail
        timer_reply = None
        model_text = active_turn.text
        if (
            local_model and duration and previous and start_gen == previous.generation + 1
            and (previous.session_valid is None) == (session_valid is None)
            and _timer_current(host, robot_id, previous)
        ):
            full_request = f"Remind me in {duration} to {previous.task.text}"
            requested = parse_spoken_reminder(full_request)
            if isinstance(requested, SpokenTimer):
                timer_reply = (previous, requested)
                model_text = full_request
                inherited_private_target = True
                # Exact Forget retires this inherited task even during the model await.
                turn_state.bind_admitted_target(start_gen, previous.task)
        timer_owner = _timer_owner(host, robot_id) if detail else None
        executed_tools: set[str] = set()
        project_writes = ProjectWrites()
        seen_call_ids: set[str] = set()
        scene_context: SceneCheckpoint | None = None
        sighting_current: Callable[[], bool] | None = None

        def has_visual_context() -> bool:
            return scene_context is not None or sighting_current is not None

        def _settle(resolved: BrainDecision) -> BrainDecision:
            resolved = _retired_reply() or (
                resolved if _source_current()
                else BrainDecision(action="silence", turn_generation=start_gen)
            )
            if owned_settlement is None:
                return resolved
            # A joined caller can share a current inspection. A later retry cannot.
            private = bool(
                has_visual_context() or inherited_private_target or planning.observation_sources
                or planning.prior_recall or "look" in executed_tools
                or (local_model and local_recall_permissions)
            )
            return replies.publish(
                owned_settlement, resolved, supplied_target=turn.active_target,
                redact_joined=private, redact_cached=bool(executed_tools & READ_ONLY_ACTIVE_TOOLS),
            )

        # Typed and Mac voices share this control. Sense handles it at accepted-heard.
        if (
            proactive is None and not evaluate_only and not host._closed
            and active_turn.role == "human" and active_turn.is_directed
            and active_turn.device_session_id is None
        ):
            duration_s = parse_timed_quiet_duration_s(
                active_turn.text, robot_name=robot.name,
                fleet_names=tuple(r.name for r in host.settings.robots if r.id != robot_id),
            )
            if duration_s is not None:
                host.conversation.set_timed_quiet(
                    duration_s, robot_id=robot_id, event_id=turn_event_id,
                )
                completed_effect = True
                host._cancel_pending_bids(robot_id, reason="timed_quiet")
                host._clear_deferred_speech(state)
                await host._cancel_speech(robot_id)
                return _settle(BrainDecision(
                    action="silence",
                    active_target=(
                        turn_state.active_target if turn_state.generation == start_gen else None
                    ),
                    turn_generation=start_gen,
                ))

        # The physical Sense owns its listening face via local VAD. Only the
        # simulator accepts this host-only cue.
        if (
            active_turn.role == "human" and not evaluate_only
            and host.settings.mode == "simulation"
        ):
            cue = host._head_face_event(robot_id)
            if cue is not None:
                try:
                    await cue("face_listening")
                except (HeadError, OSError, TimeoutError, asyncio.TimeoutError):
                    pass
        _character, _prefs, _habits, behavior_rev, constraints = (
            host._load_effective_behavior(robot_id)
        )
        if constraints is None:
            # Operator constraints also apply when a private profile is not admitted.
            profile = load_behavior_profile(host, robot_id)
            constraints = profile.constraints if profile is not None else None
        if (
            local_model
            and getattr(host.settings, "mac_attention_enabled", False)
            and callable(getattr(host, "refresh_mac_attention", None))
        ):
            await host.refresh_mac_attention()

        utterance_id = f"utt_{uuid.uuid4().hex}"
        playback_confirmed = False
        style_order: int | None = None

        def capture_playback_confirmation() -> None:
            nonlocal playback_confirmed
            # Capture the exact affirmative receipt under the existing exclusive
            # speaker lease. A transmitted clip, or another clip's last ACK,
            # cannot teach a response habit.
            speaker = conversation.speaker
            if getattr(speaker, "supports_utterance_correlation", False) is True:
                confirmed = getattr(speaker, "last_playback_confirmed_for", None)
                if callable(confirmed):
                    try:
                        playback_confirmed = confirmed(robot_id, utterance_id=utterance_id) is True
                    except Exception:
                        # Optional learning must not turn a sent clip into a speech failure.
                        pass

        def capture_response_style() -> None:
            nonlocal style_order
            capture_playback_confirmation()
            if playback_confirmed:
                try:
                    style_order = host.memory.capture_response_style_order(robot_id)
                except Exception:
                    # A failed optional authority allocation cannot negate the actual ACK.
                    pass

        terminal_source = (
            DIRECTED_TERMINAL_SOURCE
            if proactive is None and not evaluate_only and active_turn.role == "human"
            and active_turn.is_directed and active_turn.priority == PRIORITY_HUMAN_SPEECH
            else "brain_outcome"
        )

        async def _record_terminal(*, action: str, outcome: str) -> bool:
            nonlocal terminal_started
            terminal_started = True
            owner_conversation = host.conversation
            owner_stop = owner_conversation.stop_generation
            owner_observer_generation = state.generation
            if proactive is not None and not evaluate_only:
                _retire_unsent_bid()
                host._begin_terminal_accounting(
                    robot_id, scheduled_activity=proactive.scheduled_activity,
                    generation=proactive.generation,
                )
            await record_brief_outcome(
                host, robot_id, turn=outcome_turn, action=action,
                outcome=outcome, revision=behavior_rev,
                playback_confirmed=playback_confirmed,
                confirmed_style_order=style_order,
                source=terminal_source,
            )
            return (
                _source_current()
                and not host._closed
                and turn_state.generation == start_gen
                and state.generation == owner_observer_generation
                and host.conversation is owner_conversation
                and owner_conversation.stop_generation == owner_stop
                and not host_stopped(host, robot_id)
                and (session_valid is None or session_valid())
            )

        # Q21: When endpoint is remote and the user clearly asks about saved local
        # memory, answer strictly from local SQLite without touching the remote API.
        if (
            proactive is None
            and not local_model
            and active_turn.is_directed
            and _looks_like_memory_recall(active_turn.text)
        ):
            conversation = host.conversation
            stop_gen = conversation.stop_generation
            private_current = _recall_reply_permission(host, robot_id, memory=True, spatial=True)
            has_sightings = False
            private_reply = False

            def still_valid_local() -> bool:
                return (
                    _source_current()
                    and not host._closed
                    and turn_state.generation == start_gen
                    and host.conversation is conversation
                    and conversation.stop_generation == stop_gen
                    and not host_stopped(host, robot_id)
                    and (session_valid is None or session_valid())
                    and (not private_reply or private_current(has_sightings))
                )

            if not _source_current():
                return _settle(BrainDecision(action="silence", turn_generation=start_gen))
            try:
                local_data = await _execute_local_recall(
                    host, robot_id, {"op": "search"}, active_turn,
                    request_current=still_valid_local,
                )
                reply_text = _synthesize_local_recall_reply(local_data)
                spatial_data = local_data.get("spatial_recall")
                has_sightings = isinstance(spatial_data, Mapping) and bool(
                    spatial_data.get("sightings")
                )
                private_reply = True
            except Exception as exc:
                reply_text = f"Local memory is unavailable right now ({type(exc).__name__})."
            max_chars = getattr(constraints, "max_utterance_chars", None)
            if type(max_chars) is int and max_chars > 0:
                reply_text = reply_text[:max_chars]

            sent = False
            if not evaluate_only and still_valid_local():
                try:
                    sent = await host.conversation.say_proactive(
                        robot,
                        reply_text,
                        permission_check=still_valid_local,
                        deliberate=True,
                        on_transmitted=capture_playback_confirmation,
                        utterance_id=utterance_id,
                    )
                except SpeechPermissionRevoked:
                    if conversation.speaker_stop_unconfirmed or still_valid_local():
                        raise
            current = still_valid_local()
            if not _source_current():
                return _settle(BrainDecision(action="silence", turn_generation=start_gen))
            blank = BrainDecision(action="silence", turn_generation=start_gen)
            terminal_current = await _record_terminal(
                action="speak" if current else "silence",
                outcome="local_recall_spoken" if sent else "local_recall_suppressed",
            )
            # Retries may cross device sessions or memory revisions. Only the
            # current origin receives the private text, not the shared cache.
            replay = _settle(blank)
            if not current or not terminal_current or not still_valid_local():
                return replay
            return BrainDecision(
                action="speak",
                text=reply_text,
                mood="neutral",
                active_target=active_turn.active_target,
                turn_generation=start_gen,
            )

        active_chat = chat if chat is not None else host.conversation.chat
        decide_fn = getattr(active_chat, "decide", None)
        if not callable(decide_fn):
            raise RuntimeError("Active chat adapter does not implement decide()")

        try:
            turn_local_time: str | None = mac_local_hhmm()
        except (OSError, OverflowError, ValueError):
            turn_local_time = None

        if proactive is not None and proactive.non_focus_exempt and not evaluate_only:
            bid_id = host._next_bid_id(robot_id, proactive.generation, proactive.change.kind)
            bid_issued_at = time.monotonic()
            host.proactive_bids.record_bid(
                bid_id=bid_id,
                robot_id=robot_id,
                category=proactive.change.kind,
                generation=proactive.generation,
                response_seeking=False,
                delivery_confirmed=False,
                voice_monitored=bool(host.voice_monitor_ready),
                user_present=host._user_present_for_bid(
                    robot_id, change=proactive.change, now=bid_issued_at,
                ),
                issued_at=bid_issued_at,
            )
            host._bid_fences[bid_id] = (
                proactive.camera_derived,
                proactive.grants.camera_grant,
                host.conversation.stop_generation,
            )
        pending_looks: dict[str, tuple[Callable[..., bool], Callable[..., bool]]] = {}
        look_summaries: dict[int, tuple[Callable[..., bool], Callable[..., bool]]] = {}
        turn_looks: list[tuple[ToolResult, _ProjectLook | None]] = []
        state_bag: dict[str, Any] = {
            "local_recall_permissions": local_recall_permissions,
            "visual_checks": pending_looks,
            "candidate_looks": {},
            "session_valid": session_valid,
            "evidence": planning,
            "reminder_correction": correction if local_model and not evaluate_only else None,
            "correction_owner": turn_state if local_model and session_valid else None,
            "timer_reply": timer_reply,
            "timer_detail": detail,
            "timer_duration": duration,
            "incomplete_timer": mac_request and bool(duration or previous or body is None),
            # Navigation owns live pose and obstacle checks after dispatch.
            # Keep the original source and authority bound to its reference.
            "source_current": lambda: (
                _source_current() and _recall_current() and _vision_current(require_freshness=False)
            ),
            "turn_permitted": lambda: _turn_permitted(),
            "motion_toggle_generation": motion_generation,
            "last_inspect_receipt": None,
            "head_unreachable_seen": False,
            "expressed_face": False,
        }
        builder = getattr(host, "_build_active_tool_registry", None)
        if callable(builder):
            registry = builder(robot_id, proactive=proactive, state_bag=state_bag)
        else:
            registry = build_active_tool_registry(
                host, robot_id, proactive=proactive, state_bag=state_bag,
            )
        if evaluate_only:
            registry = registry.read_only_view()
        planning_target = active_turn.active_target
        tool_summaries: list[dict[str, object]] = []
        head_receipts: list[tuple[str, Mapping[str, object] | None]] = []
        evidence = proactive.evidence if proactive is not None else None

        speaker = host.conversation.speaker
        local_speech = (
            host.settings.mode == "simulation" and isinstance(speaker, LocalVirtualSpeaker)
        )
        # Age guards admission; an already handed-off clip remains subject to consent.
        visual_admission = proactive is None and (
            local_speech
            or (host.settings.mode == "hardware" and isinstance(speaker, KokoroHeadSpeaker))
        )

        def _reply_owner_current() -> bool:
            return (
                _source_current()
                and turn_state.generation == start_gen
                and (session_valid is None or session_valid())
                and (timer_reply is None or _timer_current(host, robot_id, timer_reply[0]))
            )

        def has_visual_evidence() -> bool:
            return has_visual_context() or bool(look_summaries or pending_looks)

        def _vision_current(
            *, require_freshness: bool = True, require_current_view: bool = True,
        ) -> bool:
            if sighting_current is not None and (
                not host.settings.camera_enabled or not sighting_current()
            ):
                return False
            if scene_context is not None and not scene_context.permitted(host, robot_id):
                return False
            return all(
                (fresh if require_freshness else scope)(require_current_view=require_current_view)
                for scope, fresh in (*look_summaries.values(), *pending_looks.values())
            )

        def _recall_current() -> bool:
            # A directed turn can still acknowledge completed effects after losing
            # access to the private planning context that informed its reply.
            if proactive is None and not planning.permitted():
                return False
            return not local_model or all(check() for check in local_recall_permissions.values())

        def _target_reference(text: str) -> TargetReference:
            for target in (admitted_target, planning_target_ref):
                if target is not None and target.text == text:
                    return target
            private = planning.permission is not None or (
                local_model and bool(local_recall_permissions)
            )
            return TargetReference(text, turn_event_id, _recall_current if private else None)

        def _turn_permitted() -> bool:
            if not _reply_owner_current() or not _vision_current() or not _recall_current():
                return False
            if proactive is None:
                return not host._closed and not host_stopped(host, robot_id)
            return proactive.permitted() and _plan_current()

        def _model_context_permitted() -> bool:
            if not _turn_permitted():
                return False
            return evidence is None or bool(evidence.permitted())

        def _round_available_tools(allow_tools: bool) -> tuple[str, ...]:
            if not allow_tools:
                return ()
            available = [name for name in registry.available if budget.allows(name)]
            if "inspect" in available and not _available_inspect_targets(host, robot_id):
                available.remove("inspect")
            if "remind" in available and not active_turn.is_directed:
                available.remove("remind")
            if "approach" in available and proactive is not None and not approach_motion_ready(
                host, robot_id, motion_generation=motion_generation,
            ):
                available.remove("approach")
            return tuple(available)

        def timer_created() -> bool:
            return any(
                row["name"] == "remind" and row["ok"] and row.get("data", {}).get("created") is True
                for row in tool_summaries
            )

        def _build_context() -> dict[str, object]:
            nonlocal sighting_current
            spatial_grant = sighting_current
            if spatial_grant is None and local_model and getattr(host, "spatial", None) is not None:
                spatial_grant = host._extended_tool_permission(robot_id, "spatial_recall")
            planning.revisions.clear()
            context = build_working_context(
                host,
                robot_id,
                role=active_turn.role,
                text=model_text,
                active_target=planning_target,
                is_directed=active_turn.is_directed,
                turn_generation=start_gen,
                tool_summaries=tool_summaries,
                proactive=proactive,
                local_time_override=turn_local_time,
                planning=planning,
                effective_behavior=(_character, _prefs, _habits, behavior_rev),
            )
            projects = context.get("active_projects", ())
            state_bag["project_revisions"] = planning.revisions
            state_bag["planning_projects"] = frozenset((p["id"], p["revision"]) for p in projects)
            if (
                correction and correction.next_voice == turn.voice
                and any(i["id"] == correction.intent_id
                        for i in context.get("standing_intents", ()))
            ):
                planning.sources.add(correction.source_event_id)
            planning.sources.update(planning.prior_recall)
            if planning.sources:
                turn_state.bind_project_sources(start_gen, planning.sources)
            if planning.permission is None and (
                projects or context.get("ideas") or planning.prior_recall
            ):
                planning.permission = host._extended_tool_permission(robot_id, "project_context")
            if local_model and duration:
                # Prior dialogue is not a live request after a canceled or superseded question.
                context["timer_answer"] = {
                    "delay": duration, "has_current_task": timer_reply is not None,
                    "created": timer_created(),
                }
            observations = context["observations"]
            if observations.get("recent_sightings") and sighting_current is None:
                sighting_current = spatial_grant
                if sighting_current is None:
                    observations.pop("recent_sightings")
            return context

        def _silence_result(
            tool_results: tuple[dict[str, object], ...] = (),
        ) -> BrainDecision:
            return BrainDecision(
                action="silence",
                active_target=(
                    turn_state.active_target if turn_state.generation == start_gen else None
                ),
                turn_generation=start_gen,
                tool_results=tool_results,
            )

        async def _silence(
            outcome: str, *, action: str = "silence",
            projection: Callable[[], BrainDecision] | None = None,
        ) -> BrainDecision:
            if not _source_current():
                return _settle(BrainDecision(action="silence", turn_generation=start_gen))
            idle_noop = (
                proactive is not None
                and proactive.scheduled_activity
                and action == "silence"
                and outcome == "silence"
                and not executed_tools
            )
            result = projection or _silence_result
            if not evaluate_only and not idle_noop:
                if not await _record_terminal(action=action, outcome=outcome):
                    return _settle(BrainDecision(action="silence", turn_generation=start_gen))
            return _settle(result())

        def _visual_silence_result() -> BrainDecision:
            if not _recall_current():
                return _recall_silence_result()
            current_rows: tuple[dict[str, object], ...] = ()
            if (
                visual_admission and _reply_owner_current()
                and _vision_current(require_freshness=False)
            ):
                # Other reads can be acknowledged without reissuing their data.
                current_rows = tuple(
                    {key: value for key, value in row.items()
                     if key not in {"data", "error", "advisory"}}
                    if row["name"] in READ_ONLY_ACTIVE_TOOLS and row["name"] != "look"
                    else row
                    for index, row in enumerate(tool_summaries)
                    if index not in look_summaries or look_summaries[index][1]()
                )
            return _silence_result(current_rows)

        async def _visual_silence(*, submitted: bool = False) -> BrainDecision:
            return await _silence(
                "spoken" if submitted else "visual_evidence_retired",
                action="speak" if submitted else "tool",
                projection=_visual_silence_result,
            )

        def _recall_silence_result() -> BrainDecision:
            # The invalidated read cannot authorize a reply or renew its receipt.
            # Model-supplied identifiers and targets may quote private context.
            receipts = tuple(
                {key: row[key] for key in ("name", "ok", "status")}
                for row in tool_summaries
                if row["name"] != "recall"
            ) if _reply_owner_current() else ()
            return BrainDecision(action="silence", turn_generation=start_gen, tool_results=receipts)

        async def _recall_silence() -> BrainDecision:
            return await _silence(
                "memory_evidence_retired", action="tool", projection=_recall_silence_result,
            )

        async def _invoke_decide(*, allow_tools: bool = True) -> BrainDecision | None:
            if proactive is None:
                if not _turn_permitted():
                    return None
                nonlocal scene_context
                context = _build_context()
                if "latest_change" in context["observations"]:
                    scene_context = state.scene_checkpoint
                available_tools = _round_available_tools(allow_tools)
                # Working context can spend the remaining Look lifetime in SQLite.
                if (
                    (has_visual_evidence() or local_recall_permissions or planning.permission)
                    and not _turn_permitted()
                ):
                    return None
                choice = await decide_fn(context, available_tools, turn_generation=start_gen)
                return choice if _source_current() and _recall_current() else None
            declined_turn = False
            declined_evidence = False

            async def _decide_at_entry():
                nonlocal declined_turn, declined_evidence
                if not _turn_permitted():
                    declined_turn = True
                    return None
                if evidence is not None and not evidence.permitted():
                    declined_evidence = True
                    return None
                available = _round_available_tools(allow_tools)
                model_context = _build_context()
                if projects := model_context.get("active_projects"):
                    turn_state.bind_initiative_projects(start_gen, [p["id"] for p in projects])
                    if proactive.scheduled_activity and "idea" in available:
                        _offer_project_observation(
                            model_context, state_bag.get("completed_looks", {}),
                        )
                if (sighting_current or planning.permission) and not _turn_permitted():
                    declined_turn = True
                    return None
                if evidence is not None and not evidence.permitted():
                    declined_evidence = True
                    return None
                return await decide_fn(
                    model_context, available, turn_generation=start_gen,
                )

            choice = await host._timely_proactive_model(
                _decide_at_entry,
                sources_current=evidence.sources_current,
                offered_at=proactive.offered_at,
                offered_continuous_at=proactive.offered_continuous_at,
            )
            if choice == "model_busy":
                state.suppress_initiative(choice)
                return None
            if choice is None:
                room_expired = evidence.room_current is not None and not evidence.room_current()
                if not room_expired and (
                    declined_turn or declined_evidence or not evidence.sources_current()
                ):
                    state.suppress_initiative(
                        "model_context_superseded"
                        if declined_turn or not _turn_permitted()
                        else "tool_result_superseded"
                    )
                    if proactive.scheduled_activity:
                        state.last_activity_decision = "defer"
                else:
                    state.suppressed += 1
                    state.last_initiative_suppression = (
                        "room_context_superseded"
                        if room_expired
                        else "event_expired_during_reasoning"
                    )
                return None
            return choice if _source_current() else None

        if (
            local_model and not evaluate_only
            and (proactive is None or not proactive.scheduled_activity)
            and _model_context_permitted()
        ):
            # The accepted turn owns one maintenance attempt, not each model
            # round. _invoke_decide rechecks this same owner after the await.
            await expire_local_context(host, robot_id)
        decision = await _invoke_decide(allow_tools=budget.limit > 0)
        if decision is None:
            return await _silence(state.last_initiative_suppression or "expired")
        if turn_state.generation != start_gen:
            return await _silence("cancelled_barge_in")
        if not _vision_current():
            return await _visual_silence()

        track_subject = (
            local_model and proactive is None and not evaluate_only
            and active_turn.role == "human" and active_turn.is_directed
        )
        for round_idx in range(budget.limit):
            if decision.action != "tool" or not decision.tool_calls:
                break
            if any(not budget.allows(call.name) for call in decision.tool_calls):
                break
            if proactive is not None and not _model_context_permitted():
                state.suppressed += 1
                state.last_initiative_suppression = "tool_candidate_superseded"
                if proactive.scheduled_activity:
                    state.last_activity_decision = "defer"
                return await _silence("tool_candidate_superseded", action="tool")
            if track_subject and decision.active_target is not None:
                planning_target = decision.active_target
                planning_target_ref = _target_reference(planning_target)
                turn_state.set_pending_target(start_gen, planning_target_ref)
            round_calls = decision.tool_calls
            if proactive is not None and proactive.scheduled_activity:
                shown = dict(state_bag["planning_projects"])
                round_calls = tuple(_bind_project_revision(c, shown) for c in round_calls)
            if project_writes.uncertain and any(c.name == "idea" for c in round_calls):
                return await _silence("unconfirmed_project_save", action="tool")
            if timer_reply is not None:
                round_calls = tuple(_bind_timer_create(c, timer_reply[1]) for c in round_calls)
            if planning_target != active_turn.active_target:
                # Apply the corrected target only as a default for the relevant reads.
                bound_calls = []
                for call in round_calls:
                    args = call.arguments
                    focus = args.get("focus")
                    if call.name == "look" and (
                        focus is None or (isinstance(focus, str) and not focus.strip())
                    ):
                        focus = _corrected_look_focus(
                            args.get("question"), active_turn.active_target, planning_target,
                        )
                        call = replace(call, arguments={**args, "focus": focus})
                    elif (
                        call.name == "recall"
                        and args.get("op", "search") == "search"
                        and args.get("scope", "all") in ("all", "memory")
                        and "event_ids" not in args
                        and args.get("query") in (None, "")
                    ):
                        call = replace(call, arguments={**args, "query": planning_target})
                    bound_calls.append(call)
                round_calls = tuple(bound_calls)
            executed_tools.update(call.name for call in round_calls)
            motion_ready = approach_motion_ready(
                host, robot_id, motion_generation=motion_generation,
            )
            state_bag["head_unreachable_seen"] = False
            caller_task = asyncio.current_task()
            prior_cancellations = caller_task.cancelling() if caller_task is not None else 0
            try:
                results = await registry.execute_batch(
                    round_calls,
                    active_turn,
                    turn_state,
                    seen_call_ids=seen_call_ids,
                    endpoint_url=endpoint_url,
                    motion_ready=motion_ready,
                    owner_current=_turn_permitted,
                )
            except (
                RuntimeError, ValueError, asyncio.TimeoutError, HeadError, sqlite3.Error,
            ) as exc:
                logger.warning(
                    "Brain tool batch failed for %s: %s", robot_id, type(exc).__name__,
                )
                if proactive is not None:
                    state.suppressed += 1
                    state.last_initiative_suppression = (
                        "read_only_tool_unavailable"
                        if _model_context_permitted()
                        else "tool_result_superseded"
                    )
                    return await _silence(state.last_initiative_suppression, action="tool")
                raise
            finally:
                state_bag.pop("desk_frame", None)
            completed_effect = completed_effect or any(map(_completed_tool_effect, results))
            confirmed_before = project_writes.confirmed
            project_writes.record(round_calls, results, start_gen)
            completed_effect |= project_writes.uncertain
            if caller_task is not None and caller_task.cancelling() > prior_cancellations:
                # The scheduler may have recovered a receipt at the canceled
                # await boundary. Retire it before propagating caller cancellation.
                raise asyncio.CancelledError
            if not _source_current():
                return await _silence("memory_evidence_retired", action="tool")
            if turn_state.generation != start_gen:
                return await _silence("cancelled_barge_in", action="tool")
            if proactive is not None and not _model_context_permitted():
                state.suppressed += 1
                state.last_initiative_suppression = "tool_result_superseded"
                if proactive.scheduled_activity:
                    state.last_activity_decision = "defer"
                return await _silence("tool_result_superseded", action="tool")
            if proactive is not None:
                # The registry refused a repeated inspection without reading
                # the head. Finish through the loop rejection and face cue path.
                if results and all(
                    res.name == "inspect" and res.error == "duplicate_call_id"
                    for res in results
                ):
                    break
                read_failed = any(
                    res.name in {"inspect", "recall"} and not res.ok for res in results
                )
                if read_failed:
                    state.suppressed += 1
                    state.last_initiative_suppression = (
                        "read_only_tool_unavailable"
                        if _model_context_permitted()
                        else "tool_result_superseded"
                    )
                    return await _silence(state.last_initiative_suppression, action="tool")
                if (
                    state_bag["head_unreachable_seen"]
                    and (evidence is None or evidence.receipt is None)
                ):
                    state.suppressed += 1
                    state.last_initiative_suppression = "read_only_tool_unavailable"
                    return await _silence("read_only_tool_unavailable", action="tool")
            if not local_model:
                local_recall = next(
                    (r for r in results if r.name == "recall" and r.data.get("local_reply")),
                    None,
                )
                if local_recall is not None:
                    local_reply = str(local_recall.data["local_reply"])
                    decision = BrainDecision(
                        action="speak",
                        text=local_reply,
                        mood="neutral",
                        active_target=active_turn.active_target,
                        turn_generation=start_gen,
                    )
                    if proactive is not None or not active_turn.is_directed:
                        break
                    local_reply_grant = local_recall_permissions.get(
                        local_recall.call_id, lambda: False,
                    )
            # The first matching call owns its ID; refused duplicate IDs
            # never replace a real accepted receipt. Head reads complete in
            # their requested order, with failures retiring that same source.
            inspect_targets = {}
            for call in round_calls:
                inspect_targets.setdefault(
                    call.call_id, call.arguments.get("target") if call.name == "inspect" else None,
                )
            for res in results:
                target = inspect_targets.get(res.call_id)
                if (res.name == "inspect" and target in ("status", "aux_status")
                        and res.error != "duplicate_call_id"):
                    # Keep the chronological attempts within the bounded
                    # tool rounds: a newer conflicting field may later retire.
                    head_receipts.append((
                        target,
                        res.data if res.ok and res.data.get("source") ==
                        HEAD_READ_ONLY_RECEIPT_SOURCES[host.settings.mode][target]
                        and "data" in res.data else None,
                    ))
                entry: dict[str, object] = {
                    "call_id": res.call_id,
                    "name": res.name,
                    "ok": res.ok,
                    "status": res.status,
                    "pickup_authorized": False,
                    "verified_motion": False,
                }
                if (proactive is not None and proactive.scheduled_activity
                        and res.name == "look" and len(round_calls) > 1):
                    entry["batch_size"] = len(round_calls)
                hide_data = res.local_only or (
                    not local_model
                    and res.name in {"recall", "remind", "idea", "look"}
                )
                if res.error:
                    entry["error"] = "local_tool_error" if hide_data else res.error
                if not hide_data:
                    if res.project_result:
                        entry["project_result"] = res.project_result
                    entry["data"] = dict(res.data)
                    if (
                        res.name == "inspect"
                        and res.data.get("reason") == "head_unreachable"
                    ):
                        entry["advisory"] = (
                            "The optional AUX check was unavailable. Earlier recall is "
                            "historical, not a current observation."
                        )
                if res.ok and res.name == "look" and res.call_id in pending_looks:
                    look_summaries[len(tool_summaries)] = pending_looks.pop(res.call_id)
                tool_summaries.append(entry)
            # Failed reads supplied no visual evidence. Their cancellation
            # receipts may still inform an honest answer in the next round.
            # Only a successful read from a completed batch can support the next write.
            candidates = state_bag["candidate_looks"]
            state_bag["completed_looks"] = {
                r.call_id: candidates[r.call_id] for r in results
                if r.name == "look" and r.ok and r.call_id in candidates
            }
            turn_looks.extend(
                (r, state_bag["completed_looks"].get(r.call_id))
                for r in results if r.name == "look"
            )
            candidates.clear()
            pending_looks.clear()
            if local_reply_grant is not None:
                break
            if (
                decision.on_success is not None and local_model
                and proactive is not None and proactive.scheduled_activity
                and len(round_calls) == 1 and not project_writes.failures
                and project_writes.confirmed > confirmed_before
            ):
                decision = BrainDecision(
                    action=decision.on_success, text=decision.text, turn_generation=start_gen,
                )
                break
            more = budget.after_batch(round_idx + 1, round_calls, tool_summaries)
            decision = await _invoke_decide(allow_tools=more)
            if not _recall_current():
                return await _recall_silence()
            if decision is None:
                if visual_admission and not _vision_current():
                    return await _visual_silence()
                return await _silence(state.last_initiative_suppression or "expired", action="tool")
            if turn_state.generation != start_gen:
                return await _silence("cancelled_barge_in", action="tool")

            if not _vision_current():
                return await _visual_silence()
            if not more:
                break

        if proactive is not None and not _model_context_permitted():
            if decision.action == "speak" and not evaluate_only:
                before_suppressed = state.suppressed
                clean_check = host._validate_proactive_candidate_before_tts(
                    robot_id,
                    state,
                    decision.text.strip(),
                    change=proactive.change,
                    generation=proactive.generation,
                    offered_at=proactive.offered_at,
                    offered_continuous_at=proactive.offered_continuous_at,
                    offered_quiet_revision=proactive.offered_quiet_revision,
                    offered_deep_focus_revision=proactive.offered_deep_focus_revision,
                    offered_job_revision=proactive.offered_job_revision,
                    recent_memory=proactive.recent_memory,
                    grants=proactive.grants,
                    private_memory_allowed=proactive.private_memory_allowed,
                    live_context_used=proactive.live_context_used,
                    room_context_used=proactive.room_context_used,
                    camera_derived=proactive.camera_derived,
                    camera_generation=proactive.camera_generation,
                    camera_context_generation=proactive.camera_context_generation,
                    non_focus_exempt=proactive.non_focus_exempt,
                    newer_human_turn=proactive.newer_human_turn,
                    evidence=evidence,
                    head_receipts=head_receipts,
                    local_speech=local_speech,
                )
                if clean_check is not None or state.suppressed == before_suppressed:
                    state.suppress_initiative(
                        "tool_result_superseded"
                        if _turn_permitted()
                        else "model_context_superseded"
                    )
            else:
                state.suppress_initiative(
                    "tool_result_superseded" if _turn_permitted() else "model_context_superseded"
                )
            if proactive.scheduled_activity:
                state.last_activity_decision = "defer"
            return await _silence(state.last_initiative_suppression or "model_context_superseded")

        desk_label = _desk_speech_label(turn_looks)
        proposed = decision.text.strip() if decision.action == "speak" else ""
        speak_text = desk_sighting_reply(proposed, tool_summaries, desk_label=desk_label)
        if proactive is not None and speak_text != proposed:
            state.suppress_initiative("unverified_visual_claim")
            if proactive.scheduled_activity:
                state.last_activity_decision = "defer"
            return await _silence("unverified_visual_claim")
        if clarification and decision.action == "speak":
            speak_text = clarification
        if (
            local_model and duration and decision.action == "speak" and not timer_created()
            and _TIMER_PROMISE.search(speak_text)
        ):
            # A bare delay never proves a save. Do not repeat a retired task in the question.
            speak_text = (
                f"What should I remind you about in {duration}?" if timer_reply is None
                else f"I couldn't confirm a reminder for {duration} from now."
            )
        project_summary = project_writes.verified_summary(quiet=decision.action == "silence")
        if project_summary and decision.action == "speak":
            if proactive is not None:
                reason = next(iter(project_writes.failures.values()))
                state.suppress_initiative(reason)
                return await _silence(reason, action="tool")
            speak_text = project_summary
        if proactive_unverified_action_claim(speak_text):
            if proactive is not None:
                state.suppress_initiative("unverified_physical_action_claim")
                if proactive.scheduled_activity:
                    state.last_activity_decision = "defer"
                return await _silence("unverified_physical_action_claim")
            if not active_turn.is_directed or "approach" not in executed_tools:
                return await _silence("unverified_physical_action_claim")
            speak_text = approach_status_reply(tool_summaries)
        max_chars = getattr(constraints, "max_utterance_chars", None)
        if speak_text and type(max_chars) is int and max_chars > 0:
            speak_text = speak_text[:max_chars]

        required_claims: tuple[tuple[int, Mapping[str, object]], ...] = ()
        claim_receipts = None

        def measurements_current() -> bool:
            # Do not rematch or substitute a different reading after admission.
            return all(
                _claim_quantity_current(receipt, field) for field, receipt in required_claims
            )

        def prepare_measurement_reply(*, missing: bool = False) -> bool:
            nonlocal speak_text, required_claims
            if not missing and measurements_current():
                return True
            limitation = "No current battery reading."
            if (
                proactive is not None or evaluate_only
                or active_turn.role != "human" or not active_turn.is_directed
                or active_turn.priority != PRIORITY_HUMAN_SPEECH
                or not _turn_permitted()
                or (type(max_chars) is int and max_chars < len(limitation))
                or any(
                    field not in (0, 1)
                    or aux_claim_quantity(receipt, field) != "fuel_gauge"
                    or aux_quantity_timing(receipt, "fuel_gauge") is None
                    or not is_valid_clock_sample(receipt.get("received_at"))
                    or not is_valid_clock_sample(receipt.get("received_continuous_at"))
                    for field, receipt in required_claims
                )
            ):
                return False
            speak_text = limitation
            required_claims = ()  # The replacement asserts no measured fact.
            return True

        if decision.action == "speak" and speak_text:
            claim_receipts = power_claim_receipts(speak_text, head_receipts)
            if claim_receipts is not None:
                required_claims, _ = claim_receipts
            missing = (
                proactive is None and not required_claims
                and missing_battery_reading(active_turn.text, speak_text, head_receipts)
            )
            if (claim_receipts is None and not missing) or not prepare_measurement_reply(
                missing=missing,
            ):
                if proactive is not None:
                    state.suppress_initiative("unverified_or_contradictory_battery_claim")
                    if proactive.scheduled_activity:
                        state.last_activity_decision = "defer"
                return await _silence("unverified_or_contradictory_battery_claim")

        if proactive is not None:
            if not (
                proactive.camera_derived
                and proactive.change.kind == "person"
                and proactive.person_cue_fallback is None
            ):
                await host._dispatch_proactive_face_cue(
                    robot_id,
                    action=decision.action,
                    mood=decision.mood,
                    model_context_permitted=_model_context_permitted,
                    person_cue_fallback=(
                        None if state_bag.get("expressed_face") else proactive.person_cue_fallback
                    ),
                    direct_touch=(
                        not proactive.camera_derived
                        and proactive.person_cue_fallback is None
                        and proactive.change.kind in TOUCH_EVENT_KINDS
                        and proactive.change.kind in DIRECT_INTERACTION_KINDS
                    ),
                )
            if decision.action == "tool":
                state.suppress_initiative("proactive_tool_loop_rejected")
                if proactive.scheduled_activity:
                    state.last_activity_decision = "defer"
                return await _silence("proactive_tool_loop_rejected", action="tool")
            if decision.action != "speak":
                outcome = record_non_speak_decision(
                    state,
                    decision=decision,
                    scheduled_activity=proactive.scheduled_activity,
                    receipts=tool_summaries,
                    projects=project_writes,
                    context_permitted=_model_context_permitted(),
                )
                return await _silence(outcome, action=decision.action)
            if not speak_text:
                state.suppressed += 1
                state.last_initiative_suppression = "model_reply_not_concise"
                return await _silence("model_reply_not_concise")
            if proactive.scheduled_activity:
                state.last_activity_decision = "speak_candidate"
            if evaluate_only:
                return BrainDecision(
                    action="speak",
                    text=speak_text,
                    mood=decision.mood,
                    tool_calls=decision.tool_calls,
                    active_target=decision.active_target or active_turn.active_target,
                    turn_generation=start_gen,
                )
            clean = host._validate_proactive_candidate_before_tts(
                robot_id,
                state,
                speak_text,
                change=proactive.change,
                generation=proactive.generation,
                offered_at=proactive.offered_at,
                offered_continuous_at=proactive.offered_continuous_at,
                offered_quiet_revision=proactive.offered_quiet_revision,
                offered_deep_focus_revision=proactive.offered_deep_focus_revision,
                offered_job_revision=proactive.offered_job_revision,
                recent_memory=proactive.recent_memory,
                grants=proactive.grants,
                private_memory_allowed=proactive.private_memory_allowed,
                live_context_used=proactive.live_context_used,
                room_context_used=proactive.room_context_used,
                camera_derived=proactive.camera_derived,
                camera_generation=proactive.camera_generation,
                camera_context_generation=proactive.camera_context_generation,
                non_focus_exempt=proactive.non_focus_exempt,
                newer_human_turn=proactive.newer_human_turn,
                evidence=evidence,
                head_receipts=head_receipts,
                local_speech=local_speech,
                desk_label=desk_label,
            )
            conversation = host.conversation
            stop_generation = conversation.stop_generation

            def current_context() -> bool:
                return (
                    _source_current()
                    and host.conversation.stop_generation == stop_generation
                    and turn_state.generation == start_gen
                    and proactive.permitted()
                    and evidence.sources_current()
                    # A desk edit retires unsent visual claims, not a clip
                    # already owned by the native player. Age/consent still apply.
                    and _vision_current(require_current_view=not local_speech)
                )

            def still_current() -> bool:
                return current_context() and evidence.permitted() and measurements_current()

            def admission_current() -> bool:
                return (
                    _plan_current() and (not local_speech or _vision_current())
                    and evidence.permitted() and measurements_current()
                )

            def mark_bid_transmitted() -> None:
                bid = host.proactive_bids._bids.get(bid_id) if bid_id is not None else None
                if bid is None or bid.finalized or clean is None:
                    return
                try:
                    tx_now = time.monotonic()
                except OSError:
                    return
                if not is_valid_clock_sample(tx_now):
                    return
                bid.transmitted_at = tx_now
                bid.issued_at = tx_now
                bid.response_window_end = tx_now + 60.0
                bid.response_seeking = host._is_response_seeking_text(clean)
                bid.voice_monitored = bool(host.voice_monitor_ready)

            def on_transmitted() -> None:
                if bid_id is not None:
                    mark_bid_transmitted()
                capture_response_style()

            claim_deadline = evidence.speech_claim_deadline(turn_id=proactive.generation)
            if clean is not None and await conversation.say_proactive(
                robot,
                clean,
                permission_check=current_context if local_speech else still_current,
                admission_check=(
                    admission_current
                    if (
                        required_claims or evidence.claim_max_age_s is not None
                        or proactive.camera_derived
                        or proactive.scheduled_activity
                        or proactive.change.kind == "battery_low"
                        or (local_speech and has_visual_evidence())
                    )
                    else None
                ),
                deliberate=(
                    not proactive.camera_derived
                    and proactive.change.kind in DIRECT_INTERACTION_KINDS
                ),
                on_transmitted=on_transmitted,
                utterance_id=utterance_id,
                **(
                    # Mac native take uses admission_check for source age;
                    # the physical bridge alone receives its existing grant.
                    {"claim_deadline": claim_deadline}
                    if claim_deadline is not None and not local_speech
                    else {}
                ),
            ):
                transmitted = True
                if bid_id is not None and host._speaker_confirmed_playback(robot_id):
                    host.proactive_bids.confirm_delivery(bid_id)
                await host._record_transmitted_proactive_speech(
                    robot_id,
                    state,
                    clean,
                    change=proactive.change,
                    generation=proactive.generation,
                    scheduled_activity=proactive.scheduled_activity,
                    room_context_used=proactive.room_context_used,
                    permitted=still_current,
                    transmission_permitted=current_context,
                )
            resolved = BrainDecision(
                action="speak" if transmitted else "silence",
                text=clean if transmitted and clean is not None else "",
                mood=decision.mood,
                tool_calls=decision.tool_calls,
                active_target=decision.active_target or active_turn.active_target,
                turn_generation=start_gen,
            )
            if not await _record_terminal(
                action=resolved.action,
                outcome="spoken" if transmitted else "suppressed",
            ):
                return BrainDecision(action="silence", turn_generation=start_gen)
            return resolved

        if not _source_current():
            return await _silence("memory_evidence_retired")
        if decision.mood and decision.mood != "none":
            cue = host._head_face_event(robot_id)
            event = model_mood_event(decision.mood)
            if cue is not None and event is not None:
                try:
                    await cue(event)
                except (HeadError, OSError, TimeoutError, asyncio.TimeoutError):
                    pass
        outcome_label = "silence"
        if decision.action == "speak" and speak_text and not evaluate_only:
            # A correction can interrupt playback. Keep the subject without claiming delivery.
            if track_subject and not tool_summaries and decision.active_target is not None:
                planning_target_ref = _target_reference(decision.active_target)
                turn_state.set_pending_target(start_gen, planning_target_ref)
            conversation = host.conversation
            stop_gen = conversation.stop_generation
            owner_revoked = False

            def still_valid() -> bool:
                nonlocal owner_revoked
                if not _reply_owner_current() or not _recall_current() or (
                    local_reply_grant is not None and not local_reply_grant()
                ):
                    owner_revoked = True
                    return False
                return (
                    not host._closed
                    and _vision_current(
                        require_freshness=not visual_admission,
                        require_current_view=not visual_admission,
                    )
                    and host.conversation.stop_generation == stop_gen
                    and not host_stopped(host, robot_id)
                    and not host._quiet_hours_active()
                    and not host._timed_quiet_active(robot_id)
                    and (active_turn.is_directed or not host.is_quiet(robot_id))
                )

            group_changed = conversation.active_changed
            measurement_expired = False
            speaker_attempted = False
            local_handoff: bool | None = None

            def mark_attempted() -> None:
                nonlocal speaker_attempted
                speaker_attempted = True

            def mark_local_handoff(possible: bool) -> None:
                nonlocal local_handoff
                local_handoff = possible

            async def say_current(*, limitation_reply: bool = False) -> bool:
                def admission_valid() -> bool:
                    nonlocal measurement_expired
                    current = measurements_current()
                    measurement_expired |= not current
                    return (
                        current and (not visual_admission or _vision_current())
                        and (not limitation_reply or not group_changed.is_set())
                    )

                if not still_valid() or not admission_valid():
                    return False
                return await conversation.say_proactive(
                    robot,
                    speak_text,
                    permission_check=still_valid,
                    admission_check=(
                        admission_valid
                        if required_claims or limitation_reply
                        or (visual_admission and has_visual_evidence())
                        else None
                    ),
                    deliberate=active_turn.is_directed,
                    on_transmitted=capture_response_style,
                    on_transmission_attempted=(mark_attempted if local_speech else None),
                    on_local_handoff=(mark_local_handoff if local_speech else None),
                    utterance_id=utterance_id,
                )

            if not prepare_measurement_reply():
                return await _silence("unverified_or_contradictory_battery_claim")
            try:
                sent = await say_current()
                if local_speech and not sent and not measurements_current():
                    # A generic synthesis failure can probe admission validity
                    # without reaching a local handoff. Never retry that unknown
                    # result, and never replace audio a device may have taken.
                    if not (
                        measurement_expired
                        and (not speaker_attempted or local_handoff is False)
                        and not group_changed.is_set()
                        and still_valid()
                        and prepare_measurement_reply()
                        and not required_claims
                    ):
                        return await _silence("unverified_or_contradictory_battery_claim")
                    # This is the only replacement. It has its own receipt but
                    # the same current user turn and original instrument read.
                    utterance_id = f"utt_{uuid.uuid4().hex}"
                    sent = await say_current(limitation_reply=True)
            except SpeechPermissionRevoked:
                if conversation.speaker_stop_unconfirmed:
                    raise
                if not _recall_current():
                    return await _recall_silence()
                if owner_revoked:
                    return await _silence("interrupted", action=decision.action)
                if local_speech and not _vision_current(require_freshness=False):
                    return await _visual_silence()
                raise
            outcome_label = "spoken" if sent else "suppressed"
        elif executed_tools:
            outcome_label = "tool_only"
        if not _reply_owner_current():
            return await _silence("interrupted", action=decision.action)
        if not _recall_current():
            return await _recall_silence()
        if local_reply_grant is not None:
            # A remote planner selected recall. Only this caller may receive the local answer.
            terminal_current = (
                await _record_terminal(action=decision.action, outcome=outcome_label)
                if not evaluate_only else _reply_owner_current()
            )
            replay = _settle(
                _silence_result() if terminal_current
                else BrainDecision(action="silence", turn_generation=start_gen),
            )
            if (
                terminal_current and outcome_label == "spoken"
                and local_reply_grant() and _recall_current() and _vision_current()
            ):
                receipts = tuple(
                    {key: row[key] for key in ("call_id", "name", "ok", "status")}
                    for row in tool_summaries
                )
                return replace(
                    replay, action="speak", text=speak_text, mood=decision.mood,
                    tool_results=receipts,
                )
            return replay
        if active_turn.is_directed and not evaluate_only:
            _append_conversation_history(host, robot_id, role="user", text=active_turn.text)
            if outcome_label == "spoken" and speak_text:
                _append_conversation_history(
                    host, robot_id, role="assistant", text=speak_text,
                    recalled=planning.prior_recall | planning.current_recall,
                )
        if not _vision_current():
            return await _visual_silence(submitted=outcome_label == "spoken")
        if decision.active_target is not None:
            planning_target_ref = _target_reference(decision.active_target)
        final_target = planning_target_ref.text if planning_target_ref is not None else None
        resolved = BrainDecision(
            action=decision.action,
            text=speak_text,
            mood=decision.mood,
            tool_calls=decision.tool_calls,
            active_target=final_target,
            turn_generation=start_gen,
            tool_results=tuple(dict(item) for item in tool_summaries),
            project_notice=(
                project_summary if proactive is None and decision.action == "silence" else ""
            ),
        )
        # The next human turn can arrive while diagnostics are still writing.
        turn_state.set_active_target(start_gen, planning_target_ref)
        if not await _record_terminal(action=resolved.action, outcome=outcome_label):
            return _settle(BrainDecision(action="silence", turn_generation=start_gen))
        # The outcome write can outlive access to the model's target and receipts.
        if claim_receipts is not None and claim_receipts[0] and not required_claims:
            # The truthful limitation must not re-export any expired sibling
            # field as current after the terminal wait. Keep the acquisition intact.
            tool_summaries = _project_current_aux_summaries(robot_id, tool_summaries)
            resolved = replace(resolved, tool_results=tuple(tool_summaries))
        if not _recall_current():
            return _settle(_recall_silence_result())
        if not _vision_current():
            return _settle(_visual_silence_result())
        if local_speech and outcome_label != "spoken" and not measurements_current():
            return _settle(BrainDecision(action="silence", turn_generation=start_gen))
        if (
            clarification and speak_text == clarification and state_bag.get("timer_detail")
            and decision.action == "speak" and _reply_owner_current()
            and timer_owner is not None and timer_owner == _timer_owner(host, robot_id)
            and (session_valid is None or (outcome_label == "spoken" and playback_confirmed))
        ):
            turn_state.timer_question = TimerQuestion(
                TargetReference(state_bag["timer_detail"], turn_event_id),
                start_gen, timer_owner, session_valid, time.monotonic(), continuous_monotonic(),
            )
            asyncio.get_running_loop().call_later(
                _FOLLOWUP_WINDOW_S, _expire_timer_question, weakref.ref(turn_state), start_gen,
            )
        return _settle(resolved)
    except BaseException as exc:
        if owned_settlement is not None:
            replies.fail(
                owned_settlement, exc, terminal=terminal_started,
                committed=completed_effect, local_recall=bool(local_recall_permissions),
            )
        raise
    finally:
        if owned_settlement is not None:
            replies.finish(owned_settlement)
        for lease in planning.reminders.values():
            host.memory.close_standing_lease(lease)
        if start_gen is not None:
            turn_state.finish(start_gen)
        _retire_unsent_bid()


@dataclass(frozen=True, slots=True)
class StandingCue:
    """One retained original receipt, paired source clocks and live authority."""

    observation: _memory.StoredObservation
    summary: str
    received_at: float
    received_continuous_at: float | None
    generation: int
    source_current: Callable[[], bool]


@dataclass(frozen=True, slots=True)
class _TimerWake:
    """An eligible clock wake carries no observation or camera authority."""

    intent: StandingIntent
    received_at: float
    received_continuous_at: float | None
    generation: int
    source_current: Callable[[], bool]


def schedule_due_timer(host: Any, intent: StandingIntent) -> None:
    """Hand the exact snapshot from the activity clock to the ordinary reminder owner."""
    robot_id = intent.robot_id
    state = host.states[robot_id]
    generation, quiet_revision = state.generation, state.quiet_revision
    stop_generation = host.conversation.stop_generation
    chat, endpoint = host.conversation.chat, host.settings.model_endpoint
    owner_turn = host.turn_states[robot_id]
    turn_generation = owner_turn.generation
    received = time.monotonic()
    newer_human_turn = host._newer_human_turn_checker(received)

    def current() -> bool:
        return (
            state.enabled and state.generation == generation
            and state.quiet_revision == quiet_revision
            and host.conversation.stop_generation == stop_generation
            and owner_turn.generation == turn_generation
            and host.conversation.chat is chat and host.settings.model_endpoint == endpoint
            and not newer_human_turn()
        )

    wake = _TimerWake(intent, received, continuous_monotonic(), generation, current)
    maybe_schedule_standing_intent_match(host, robot_id, wake)


def maybe_schedule_standing_intent_match(
    host: Any, robot_id: str, cue: StandingCue | _TimerWake,
) -> None:
    if host._closed or host.memory is None or (
        isinstance(cue, StandingCue) and not cue.observation.matched_intents
    ):
        return
    task = asyncio.create_task(match_and_deliver_standing_intents(host, robot_id, cue))
    host._register_owned_task(
        task,
        robot_id=robot_id,
        kind="standing_floor",
        generation=cue.generation,
        record_errors=False,
    )


def _standing_intent_blocked(
    host: Any, robot_id: str, state: Any, deadline_at: float | None, current_ts: float,
) -> bool:
    return (
        host._closed
        or not host.voice_monitor_ready
        or host._human_active_in_fleet(time.monotonic())
        or host.is_quiet(robot_id)
        or host._quiet_hours_active()
        or host._timed_quiet_active(robot_id)
        or (
            state.last_safety_fault is not None
            and (state.last_safety_fault != "none" or state.last_safety_ready is not True)
        )
        or host_stopped(host, robot_id)
        or (deadline_at is not None and deadline_at <= current_ts)
    )


async def _finish_standing_owner(pending: asyncio.Task):
    while not pending.done():
        try:
            await asyncio.shield(pending)
        except asyncio.CancelledError:
            continue
        except Exception:
            break
    return pending.result()


async def _settle_standing_write(write: Callable[[], Any]):
    pending = asyncio.create_task(asyncio.to_thread(write))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        # Pet.close can report an outstanding owner, not a false clean
        # shutdown while a native SQLite transaction is still executing.
        await _finish_standing_owner(pending)
        raise


async def match_and_deliver_standing_intents(
    host: Any, robot_id: str, cue: StandingCue | _TimerWake,
    *, now: float | None = None,
) -> list[str]:
    """Claim the stored revision and its evidence or due time before possible handoff."""
    if host._closed or robot_id not in host.states or host.memory is None:
        return []
    memory, conversation = host.memory, host.conversation
    state = host.states[robot_id]
    if isinstance(cue, _TimerWake):
        source = None
        matched = (cue.intent,)
    else:
        source = (cue.observation.event_id, cue.summary)
        matched = cue.observation.matched_intents
    lease = memory.open_standing_lease(robot_id, source[0] if source else None)

    def _current_ts() -> float:
        return time.time() if now is None else float(now)

    def _current_cue() -> bool:
        age = host._observation_age_s(cue.received_at, cue.received_continuous_at)
        pending = conversation._has_pending_memory_mutations
        return (
            memory.standing_source_current(lease)
            and not host._closed and state.enabled and state.generation == cue.generation
            and age is not None and age <= host.max_observation_age
            and cue.source_current()
            and (source is None or pending is None or not pending(robot_id, source[0]))
        )

    def _blocked(intent: StandingIntent) -> bool:
        ts = _current_ts()
        if _standing_intent_blocked(host, robot_id, state, intent.deadline_at, ts):
            return True
        if isinstance(cue, _TimerWake) and (
            intent.due_at is None or ts < intent.due_at or not cue.source_current()
        ):
            return True
        # A new person in view may be a bystander. Recheck through handoff,
        # including when the reminder came from a non-camera event.
        checkpoint = state.scene_checkpoint
        return (
            intent.scope == "private" and checkpoint is not None
            and checkpoint.change.kind == "person"
            and checkpoint.summary(host, robot_id) is not None
        )

    def set_owned_phase(kind: str) -> None:
        task = asyncio.current_task()
        if host._owned_task_meta.get(task) in (
            (robot_id, "standing_floor"), (robot_id, "standing_intent"),
        ):
            host._owned_task_meta[task] = (robot_id, kind)

    async def group_available(intent: StandingIntent) -> bool:
        # Only a real external group transition can wake this original,
        # known-unclaimed offer. Never hold a claimed SQL row while waiting.
        while _current_cue():
            changed = conversation.active_changed
            active = conversation.active
            if active is None or active.done():
                return True
            if _blocked(intent):
                return False
            age = host._observation_age_s(cue.received_at, cue.received_continuous_at)
            if age is None:
                return False
            remaining = host.max_observation_age - age
            if remaining <= 0:
                return False
            set_owned_phase("standing_floor")
            try:
                await asyncio.wait_for(changed.wait(), timeout=remaining)
            except TimeoutError:
                return False
        return False

    expired_checked = False

    async def settle(operation, claimed: StandingIntent):
        return await _settle_standing_write(partial(operation, claimed, now=_current_ts()))

    async def claim(intent: StandingIntent, attempt_id: str):
        claimed = None

        def write() -> None:
            nonlocal claimed, expired_checked
            if not expired_checked:
                memory.expire_due_intents(robot_id, now=_current_ts())
                expired_checked = True
            claimed = memory.claim_standing_intent(
                intent, attempt_id, source=source, now=_current_ts(),
            )

        # The bounded worker owns the actual native transaction. If its
        # caller is cancelled before admission resolves, no speaker was
        # invoked: settle the exact returned claim, not an inferred row.
        pending = asyncio.create_task(conversation.memory_admission.submit_optional(
            request_id=attempt_id, robot_id=robot_id, source="standing_intent",
            kind="claim", consent_epoch=0, observed_at=cue.received_at,
            write=write, coalescable=False,
        ))
        try:
            receipt = await asyncio.shield(pending)
        except asyncio.CancelledError:
            try:
                await _finish_standing_owner(pending)
            except (MemoryWriteBackpressure, sqlite3.Error, OSError, ValueError):
                pass
            if claimed is not None:
                await settle(memory.release_standing_intent_claim, claimed)
            raise
        return claimed if receipt.committed else None

    delivered_ids: list[str] = []
    try:
        if not _current_cue():
            return []
        robot = host.settings.robot(robot_id)

        for original in matched:
            intent = original
            while await group_available(intent):
                # Keep the original revision armed throughout a local provider outage.
                # The in-process simulator has no endpoint to contact.
                if isinstance(cue, _TimerWake) and isinstance(conversation.chat, OllamaChat):
                    if _blocked(intent):
                        break
                    available = await conversation.chat.local_model_available()
                    if not _current_cue() or _blocked(intent):
                        break
                    if not available:
                        state.last_initiative_gate_reason = "provider_unavailable"
                        state.last_activity_decision = "defer"
                        break
                # No await between the phase fence and actual claim admission.
                set_owned_phase("standing_intent")
                attempt_id = f"att_{uuid.uuid4().hex[:12]}"
                memory.bind_standing_target(lease, intent, attempt_id)
                try:
                    claimed = await claim(intent, attempt_id)
                except (MemoryWriteBackpressure, sqlite3.Error, OSError, ValueError):
                    break
                if claimed is None:
                    break
                if (
                    not memory.bind_standing_receipt(lease, claimed)
                    or _blocked(claimed)
                    or not _current_cue()
                ):
                    await settle(memory.release_standing_intent_claim, claimed)
                    break
                # The group can acquire the floor while the native claim is
                # executing, or change owners while a known-unsent speaker
                # admission awaits the shared session. Capture that *actual*
                # group boundary; unrelated synthesis failure is not a retry.
                group_changed = conversation.active_changed
                active = conversation.active
                group_busy = active is not None and not active.done()
                try:
                    sent = False if group_busy else await conversation.say_proactive(
                        robot,
                        claimed.message,
                        permission_check=lambda item=claimed: (
                            not _blocked(item)
                            and memory.standing_target_current(lease, item)
                        ),
                        # Source expiry and exact revision retirement veto only
                        # the first possible transfer, never retract submitted audio.
                        admission_check=lambda item=claimed: (
                            _current_cue() and memory.standing_target_current(
                                lease, item, first_transfer=True,
                            )
                        ),
                        deliberate=False,
                        utterance_id=attempt_id,
                    )
                except asyncio.CancelledError:
                    await settle(memory.mark_standing_intent_ambiguous, claimed)
                    raise
                except Exception:
                    await settle(memory.mark_standing_intent_ambiguous, claimed)
                    break
                if sent:
                    speaker = conversation.speaker
                    if getattr(speaker, "supports_utterance_correlation", False) is True:
                        speaker_confirmed = (
                            speaker.last_playback_confirmed_for(
                                robot_id, utterance_id=attempt_id,
                            )
                            is True
                        )
                    else:
                        per_robot = getattr(speaker, "last_playback_confirmed_for", None)
                        speaker_confirmed = (
                            per_robot(robot_id) is True
                            if callable(per_robot)
                            else bool(getattr(speaker, "last_playback_confirmed", False))
                        )
                    if speaker_confirmed:
                        if await settle(memory.mark_standing_intent_delivered, claimed) is not None:
                            delivered_ids.append(claimed.id)
                    else:
                        # Possible transmission without exact confirmation never reoffers.
                        await settle(memory.mark_standing_intent_ambiguous, claimed)
                    break
                released = await settle(memory.release_standing_intent_claim, claimed)
                if (
                    released is None or not (group_busy or group_changed.is_set())
                    or not _current_cue() or _blocked(released)
                ):
                    break
                # Retrying never re-reads or rematches an edited target. Only
                # our own known-unsent CAS returned this exact armed revision.
                intent = released
        return delivered_ids
    finally:
        memory.close_standing_lease(lease)


async def check_ambiguous_standing_intents(
    host: Any, robot_id: str, *, now: float | None = None,
) -> list[str]:
    """Allow at most one discreet check-in for an ambiguous standing intent (Q8)."""
    if host._closed or robot_id not in host.states or host.memory is None:
        return []
    memory, conversation = host.memory, host.conversation

    def _current_ts() -> float:
        return time.time() if now is None else float(now)

    robot = host.settings.robot(robot_id)
    state = host.states[robot_id]
    generation, quiet_revision = state.generation, state.quiet_revision
    stop_generation = conversation.stop_generation
    group_changed = conversation.active_changed

    def _blocked(deadline_at: float | None) -> bool:
        # These are the pre-worker owners, not the state of a later speech
        # attempt after a queued SQLite transaction finally completes.
        return (
            state.generation != generation or state.quiet_revision != quiet_revision
            or conversation.stop_generation != stop_generation or group_changed.is_set()
            or _standing_intent_blocked(host, robot_id, state, deadline_at, _current_ts())
        )

    async def write_optional(write: Callable[[], Any], kind: str) -> bool:
        try:
            receipt = await conversation.memory_admission.submit_optional(
                request_id=uuid.uuid4().hex, robot_id=robot_id, source="standing_intent",
                kind=kind, consent_epoch=0, observed_at=time.monotonic(),
                write=write, coalescable=False,
            )
        except (MemoryWriteBackpressure, sqlite3.Error, OSError, ValueError):
            return False
        return receipt.committed

    try:
        ambiguous = await conversation._run_tracked_memory_read(
            memory.list_standing_intents, robot_id, states=("ambiguous",),
        )
    except (RuntimeError, sqlite3.Error, OSError, ValueError):
        return []

    checked_in: list[str] = []
    # A check-in does not have a new qualifying observation.
    lease = memory.open_standing_lease(robot_id, None)
    try:
        for intent in ambiguous:
            if (
                intent.checkin_count > 0 or intent.attempt_id is None
                or _blocked(intent.deadline_at)
            ):
                continue

            # A mutation can commit after reservation but before our result
            # returns. Bind the exact old target before native admission.
            memory.bind_standing_target(lease, intent, intent.attempt_id)
            reservation: _memory.StandingCheckinReservation | None = None

            def reserve(item=intent) -> None:
                nonlocal reservation
                reservation = memory.reserve_standing_intent_checkin(item, now=_current_ts())

            async def refund_reservation(
                receipt: _memory.StandingCheckinReservation | None,
            ) -> None:
                if receipt is None:
                    return
                refund = receipt.take_refund(_current_ts())
                if refund is not None:
                    try:
                        # Settle already admitted work, even when the optional
                        # lane is sealed or at capacity.
                        await _settle_standing_write(refund)
                    except (sqlite3.Error, OSError, ValueError):
                        pass

            pending = asyncio.create_task(write_optional(reserve, "reserve_checkin"))
            try:
                committed = await asyncio.shield(pending)
            except asyncio.CancelledError:
                # Keep the same owner alive through its actual native result.
                # No speaker was invoked; the exact allowance is unsent.
                await _finish_standing_owner(pending)
                await refund_reservation(reservation)
                raise
            if not committed or reservation is None:
                continue
            reserved = reservation.intent
            bound = memory.bind_standing_receipt(lease, reserved)
            attempted = taken = denied = sent = False
            local_speaker = isinstance(conversation.speaker, LocalVirtualSpeaker)

            def permitted(item=reserved) -> bool:
                nonlocal denied
                allowed = (
                    not _blocked(item.deadline_at)
                    and memory.standing_target_current(lease, item)
                )
                denied |= not allowed
                return allowed

            def admit(item=reserved) -> bool:
                # The adapter may also probe this to decide whether a failed
                # synthesis deserves a warning. Only an actual handoff refusal
                # can establish a pending-target denial for the refund.
                return (
                    not _blocked(item.deadline_at)
                    and memory.standing_target_current(lease, item, first_transfer=True)
                )

            def mark_attempted() -> None:
                nonlocal attempted
                attempted = True

            def mark_handoff(possible: bool) -> None:
                nonlocal taken, denied
                taken |= possible
                denied |= not possible

            try:
                sent = bound and await conversation.say_proactive(
                    robot,
                    _DISCREET_CHECKIN_MESSAGE,
                    permission_check=permitted,
                    admission_check=admit,
                    on_transmission_attempted=mark_attempted,
                    on_local_handoff=mark_handoff,
                    deliberate=False,
                )
            except asyncio.CancelledError:
                if local_speaker and not taken:
                    permitted()  # Actual cancellation may precede a local guard probe.
                raise
            except Exception:
                sent = False
            finally:
                # A published local key is not a handoff. Refund a denied or
                # retired local owner only before any device takes its bytes.
                # An uncertain hardware attempt or ordinary TTS failure remains
                # spent, irrespective of the eventual acknowledgement.
                if not sent and (not attempted or (local_speaker and not taken and denied)):
                    await refund_reservation(reservation)

            def record(delivered=sent) -> None:
                memory.record_outcome(
                    robot_id,
                    revision=0,
                    cue="reminder:ambiguous_checkin",
                    chosen_action="checkin",
                    outcome="spoken" if delivered else "suppressed",
                )

            await write_optional(record, "checkin_outcome")
            if sent:
                checked_in.append(intent.id)
        return checked_in
    finally:
        memory.close_standing_lease(lease)
