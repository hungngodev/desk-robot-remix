"""Operator-owned pet profile, outcome history, behavior revision, and reminder routes.

All routes require an operator bearer token and never grant motor, pickup,
camera, microphone, quiet-hour, budget, or cutoff permissions.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import secrets
import uuid
from collections.abc import Callable
from dataclasses import asdict
from functools import partial
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from .api_ingress import require_configured_robot, token_matches
from .api_memory_mutations import _memory_storage_errors
from .brain_arbiter import PRIORITY_HUMAN_SPEECH, MacAttentionSignal
from .config import RobotConfig, Settings
from .expression_policy import derive_expression_style
from .memory import (
    BehaviorConstraints,
    BehaviorProfile,
    BehaviorRevisionConflict,
    PetIdea,
    ProjectRevisionConflict,
    StandingIntent,
    StandingIntentState,
    clean_behavior_character,
)
from .pet_brain import record_feedback_fact
from .proactive_brain import TURN_TEXT_LIMIT, InteractionTurn, VoiceSequence
from .realtime_omni_protocol import pet_name_key
from .runtime import audio_permission_fields
from .speech_adapters import ModelDecisionError
from .streamed_ollama import OllamaStreamProviderError

_SAFE_KEY_PATTERN = r"^[a-z][a-z0-9_.:-]{0,63}$"
_EVENT_ID_PATTERN = r"^[A-Za-z0-9_-]{1,96}$"
_VALID_INTENT_STATES = frozenset({
    "armed", "claimed", "delivered", "ambiguous", "canceled", "expired",
})


_MAX_REVIEW_SELECTIONS = 64


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(pattern=_EVENT_ID_PATTERN)
    feedback: str = Field(min_length=1, max_length=240)
    outcome_id: str | None = Field(default=None, pattern=_EVENT_ID_PATTERN)


class ProjectUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    expected_revision: int = Field(strict=True, ge=0)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    summary: str | None = Field(default=None, max_length=240)
    last_verified_step: str | None = Field(default=None, max_length=240)
    next_experiment: str | None = Field(default=None, max_length=240)
    evidence_source: str | None = Field(default=None, min_length=1, max_length=64)
    state: Literal["active", "paused", "retired"] | None = None
    reconsider_at: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class ReviewSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome_id: str = Field(pattern=_EVENT_ID_PATTERN)
    remote_inference: bool = False


class BehaviorUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(strict=True, ge=0)
    name: str | None = Field(default=None, max_length=128)
    voice: str | None = Field(default=None, max_length=64)
    character: str = Field(max_length=600)
    preferences: list[str] = Field(default_factory=list, max_length=24)
    note: str = Field(default="", max_length=200)


class BehaviorUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_revision: int = Field(strict=True, ge=0)


class ReminderCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    trigger_kind: str = Field(pattern=_SAFE_KEY_PATTERN)
    trigger_query: str = Field(min_length=1, max_length=240)
    message: str = Field(min_length=1, max_length=240)
    due_at: float | None = Field(default=None, ge=0, strict=True)
    deadline_at: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    max_deliveries: int = Field(default=1, strict=True, ge=1, le=10)
    source_event_id: str | None = Field(default=None, pattern=_EVENT_ID_PATTERN)
    scope: Literal["private", "shared"] = "private"


class BrainTurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=TURN_TEXT_LIMIT)
    role: Literal["human", "observation", "initiative"] = "human"
    active_target: str | None = Field(default=None, max_length=80)
    is_directed: bool = True
    priority: int = Field(default=PRIORITY_HUMAN_SPEECH, strict=True, ge=0, le=3)
    event_id: str | None = Field(default=None, pattern=_EVENT_ID_PATTERN)


class VoiceBrainTurnRequest(BaseModel):
    """Tool-authenticated voice turn request; role, priority, and permissions are server-locked."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=TURN_TEXT_LIMIT)
    active_target: str | None = Field(default=None, max_length=80)
    event_id: str | None = Field(default=None, pattern=_EVENT_ID_PATTERN)


class MacAttentionRequest(BaseModel):
    """Advisory-only Mac signal; rejects app names, titles, keystrokes, and screen text."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    idle_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    app_switch_count: int = Field(default=0, strict=True, ge=0, le=10000)
    focus_active: bool = False


class IdeaCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    summary: str = Field(min_length=1, max_length=240)
    context_tags: list[str] = Field(default_factory=list, max_length=8)
    ttl_s: float = Field(default=3600.0, gt=0, le=86400, allow_inf_nan=False)
    source_event_id: str | None = Field(default=None, pattern=_EVENT_ID_PATTERN)


class HabitSetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    key: str = Field(pattern=_SAFE_KEY_PATTERN)
    value: object
    source: str = Field(default="operator", min_length=1, max_length=40)


class ConstraintsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    expected_revision: int = Field(strict=True, ge=0)
    backoff_enabled: bool = False
    dedup_window_s: float = Field(default=0.0, ge=0.0, le=86400.0, allow_inf_nan=False)
    max_utterance_chars: int | None = Field(default=None, strict=True, ge=1, le=2000)
    activity_interval_s: float | None = Field(
        default=None, gt=0.0, le=3600.0, allow_inf_nan=False,
    )
    note: str = Field(default="constraints_update", max_length=200)


class PermissionsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    camera_enabled: bool | None = None
    mic_enabled: bool | None = None
    motion_enabled: bool | None = None
    host_audio_cues_enabled: bool | None = None


class MediaSourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["none", "virtual_desk", "webcam"]


class MediaFrameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["webcam"]
    jpeg_base64: str = Field(min_length=4, max_length=3_000_000)
    expected_epoch: int | None = Field(default=None, strict=True, ge=1)


class MediaAudioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["pcm16", "wav"] = "pcm16"
    sample_rate: int = Field(strict=True, ge=8000, le=48000)
    channels: int = Field(default=1, strict=True, ge=1, le=2)
    data_base64: str = Field(min_length=4, max_length=1_500_000)


class MediaFaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capability: Literal["mic", "camera", "vision_model", "speech"]
    reason: str | None = Field(default=None, max_length=120)


def _serialize_behavior(profile: BehaviorProfile) -> dict[str, object]:
    return {
        "robot_id": profile.robot_id,
        "revision": profile.revision,
        "name": profile.name,
        "voice": profile.voice,
        "character": profile.character,
        "preferences": list(profile.preferences),
        "constraints": profile.constraints.as_dict(),
        "note": profile.note,
        "created_at": profile.created_at,
        "motor_authorized": False,
        "local_only": True,
    }


def _serialize_intent(intent: StandingIntent) -> dict[str, object]:
    return asdict(intent)


def _serialize_idea(idea: PetIdea) -> dict[str, object]:
    data = asdict(idea)
    data["context_tags"] = list(idea.context_tags)
    return data


def _capabilities_summary(robot: RobotConfig | None) -> dict[str, object]:
    return {
        "local_only": True,
        "motor_authorized": False,
        "motion_enabled": bool(getattr(robot, "motion_enabled", False)) if robot else False,
        "motor_backend": getattr(robot, "motor_backend", None) if robot else None,
        "preferences_can_modify_permissions": False,
    }


def _default_operator_dependency(app: FastAPI, ingress: object | None):
    security = HTTPBearer(auto_error=False)

    async def require_operator(
        credentials: HTTPAuthorizationCredentials | None = Depends(security),
    ) -> None:
        token = getattr(app.state, "operator_token", None)
        if not isinstance(token, str) or not token:
            tokens_fn = getattr(ingress, "tokens", None)
            if callable(tokens_fn):
                pair = tokens_fn()
                if isinstance(pair, tuple) and pair and isinstance(pair[0], str):
                    token = pair[0]
        if (
            not isinstance(token, str)
            or not token
            or credentials is None
            or not credentials.credentials.isascii()
            or not token_matches(credentials.credentials, token)
        ):
            raise HTTPException(403, "An operator token is required")

    return require_operator


async def _run_memory(fn, *args, **kwargs):
    with _memory_storage_errors():
        return await asyncio.to_thread(fn, *args, **kwargs)


def retire_review_selections(app: FastAPI, robot_id: str, forgotten_ids: set[str]) -> None:
    """Retire only the selected interactions whose memory owner forgot them."""
    store = getattr(app.state, "review_selections", None)
    if not isinstance(store, dict):
        return
    for sel_id, entry in tuple(store.items()):
        if (
            entry is not None
            and entry.get("robot_id") == robot_id
            and entry.get("event_id") in forgotten_ids
        ):
            store.pop(sel_id, None)


def _resolve_runtime_and_settings(
    app: FastAPI,
    runtime: object | None,
    settings: Settings | None,
):
    active_runtime = getattr(app.state, "runtime", None)
    if active_runtime is None:
        active_runtime = runtime
    if active_runtime is None:
        raise HTTPException(503, "Runtime unavailable")
    active_settings = (
        settings
        or getattr(active_runtime, "settings", None)
        or getattr(app.state, "settings", None)
    )
    memory = getattr(active_runtime, "memory", None)
    if memory is None:
        raise HTTPException(503, "Local memory unavailable")
    return active_runtime, active_settings, memory


def _default_behavior(robot: RobotConfig | None) -> tuple[str, tuple[str, ...]]:
    return (robot.persona, robot.preferences) if robot is not None else ("", ())


def register_pet_routes(
    app: FastAPI,
    runtime: object | None,
    ingress: object | None,
    *,
    apply_mutation,
    settings: Settings | None = None,
    operator: Callable[..., object] | None = None,
    authorize: Callable[..., object] | None = None,
    requested_tool_context: Callable[..., object] | None = None,
    current_tool_context: Callable[..., None] | None = None,
) -> None:
    """Register authenticated operator and tool-scoped pet routes."""
    op_dep = operator if operator is not None else _default_operator_dependency(app, ingress)
    auth_dep = authorize if authorize is not None else op_dep

    def _require_robot(active_settings: Settings | None, memory: object, robot_id: str):
        if active_settings is not None:
            return require_configured_robot(active_settings, robot_id)
        if robot_id not in getattr(memory, "robot_ids", ()):
            raise HTTPException(404, "Robot not found")
        return None

    @app.get("/v1/pets", dependencies=[Depends(op_dep)])
    async def list_pets():
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        configured = (
            getattr(active_settings, "robots", None) if active_settings is not None else None
        )
        items: list[dict[str, object]] = []
        if configured:
            for robot in configured:
                profile = await _run_memory(
                    memory.get_effective_behavior, robot.id, *_default_behavior(robot),
                )
                items.append({
                    "robot_id": robot.id,
                    "name": robot.name,
                    "revision": profile.revision,
                    "preferences_count": len(profile.preferences),
                })
        else:
            for robot_id in sorted(getattr(memory, "robot_ids", ())):
                profile = await _run_memory(memory.get_effective_behavior, robot_id, "")
                items.append({
                    "robot_id": robot_id,
                    "name": robot_id,
                    "revision": profile.revision,
                    "preferences_count": len(profile.preferences),
                })
        return {"pets": items, "local_only": True, "motor_authorized": False}

    @app.get("/v1/pet/{robot_id}/profile", dependencies=[Depends(op_dep)])
    async def pet_profile(robot_id: str):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        robot = _require_robot(active_settings, memory, robot_id)
        profile = await _run_memory(
            memory.get_effective_behavior, robot_id, *_default_behavior(robot),
        )
        habits = await _run_memory(memory.list_habits, robot_id)
        active_intents = await _run_memory(
            memory.list_standing_intents, robot_id, states=("armed", "claimed", "ambiguous"),
        )
        active_ideas = await _run_memory(memory.list_active_ideas, robot_id)
        list_projects = getattr(memory, "list_projects", None)
        active_projects = (
            await _run_memory(list_projects, robot_id) if callable(list_projects) else []
        )
        return {
            "robot_id": robot_id,
            "name": profile.name or getattr(robot, "name", robot_id),
            "voice": profile.voice or getattr(robot, "voice", None),
            "character": profile.character,
            "preferences": list(profile.preferences),
            "revision": profile.revision,
            "note": profile.note,
            "learned_habits": [asdict(habit) for habit in habits],
            "active_standing_intents": [_serialize_intent(item) for item in active_intents],
            "active_ideas": [_serialize_idea(item) for item in active_ideas],
            "active_projects": [asdict(item) for item in active_projects],
            "expression_style": derive_expression_style(profile.character).as_dict(),
            "capabilities": _capabilities_summary(robot),
        }

    def _review_selections() -> dict[str, dict[str, object]]:
        store = getattr(app.state, "review_selections", None)
        if not isinstance(store, dict):
            store = {}
            app.state.review_selections = store
        return store

    @app.get("/v1/pet/{robot_id}/projects", dependencies=[Depends(op_dep)])
    async def pet_projects(robot_id: str):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        projects = await _run_memory(memory.list_projects, robot_id)
        return {
            "robot_id": robot_id,
            "projects": [asdict(item) for item in projects],
            "local_only": True,
            "motor_authorized": False,
        }

    @app.post("/v1/pet/{robot_id}/projects/{project_id}", dependencies=[Depends(op_dep)])
    async def update_pet_project(
        robot_id: str, project_id: str, request: ProjectUpdateRequest,
    ):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        _require_robot(active_settings, memory, robot_id)

        def retire_previous_project() -> None:
            pet = getattr(active_runtime, "pet", None)
            turn = getattr(pet, "turn_states", {}).get(robot_id)
            if turn is not None:
                turn.retire_project_context(project_id)

        reconsider_arg: object = (
            request.reconsider_at
            if "reconsider_at" in request.model_fields_set
            else ...
        )
        try:
            updated = await apply_mutation(
                None,
                partial(
                    memory.update_project,
                    title=request.title,
                    summary=request.summary,
                    last_verified_step=request.last_verified_step,
                    next_experiment=request.next_experiment,
                    evidence_source=request.evidence_source,
                    state=request.state,
                    reconsider_at=reconsider_arg,
                ),
                robot_id, project_id, request.expected_revision,
                invalidate=retire_previous_project, privacy_reads=False,
            )
        except KeyError as exc:
            raise HTTPException(404, "Project not found") from exc
        except ProjectRevisionConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {**asdict(updated), "local_only": True, "motor_authorized": False}

    @app.get("/v1/pet/{robot_id}/outcomes/{outcome_id}", dependencies=[Depends(op_dep)])
    async def pet_outcome_detail(robot_id: str, outcome_id: str):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        robot = _require_robot(active_settings, memory, robot_id)
        try:
            outcome = await _run_memory(memory.get_outcome, robot_id, outcome_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if outcome is None:
            raise HTTPException(404, "Outcome not found")
        rev_profile = await _run_memory(
            memory.get_behavior_revision, robot_id, outcome.revision,
        )
        current_profile = await _run_memory(
            memory.get_effective_behavior, robot_id, *_default_behavior(robot),
        )
        latest = await _run_memory(memory.get_outcome, robot_id, outcome_id)
        if latest is None:
            raise HTTPException(404, "Outcome not found")
        if latest != outcome:
            raise HTTPException(409, "Outcome changed during read")
        return {
            "robot_id": robot_id,
            "outcome": asdict(outcome),
            "settings_at_turn": (
                _serialize_behavior(rev_profile) if rev_profile is not None else "unknown"
            ),
            "current_settings_revision": current_profile.revision,
            "local_only": True,
            "motor_authorized": False,
        }

    @app.post("/v1/pet/{robot_id}/review-selection", dependencies=[Depends(op_dep)])
    async def create_review_selection(robot_id: str, request: ReviewSelectionRequest):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        try:
            outcome = await _run_memory(memory.get_outcome, robot_id, request.outcome_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if outcome is None:
            raise HTTPException(404, "Outcome not found")
        if request.remote_inference:
            # The operator may use an independent example, not a disguised real
            # case. Do not create an assistant-readable link to the selected row.
            return {
                "fictional_only": True,
                "read_only": True,
                "replay": {
                    "events": [
                        {"relative_time_s": 0, "kind": "observation",
                         "description": "A visitor sorts blue buttons."},
                        {"relative_time_s": 1, "kind": "tool", "tool": "Look",
                         "outcome": "observed", "description": "A yellow button is beside a cup."},
                        {"relative_time_s": 2, "kind": "decision", "chosen_action": "speak",
                         "description": "Point out the yellow button."},
                        {"relative_time_s": 5, "kind": "playback", "outcome": "interrupted",
                         "description": "The visitor speaks; playback completion is unknown."},
                    ],
                    "review_question": (
                        "Was the timing choice appropriate, or did delivery fail?"
                    ),
                },
                "owner_guidance": (
                    "This invented example does not analyze the selected interaction. "
                    "Review and edit it before you share it yourself."
                ),
            }
        store = _review_selections()
        while len(store) >= _MAX_REVIEW_SELECTIONS:
            store.pop(next(iter(store)))
        selection_id = f"rev_{secrets.token_hex(8)}"
        store[selection_id] = {
            "robot_id": robot_id,
            "outcome_id": outcome.id,
            "event_id": outcome.event_id,
        }
        return {
            "selection_id": selection_id,
            "robot_id": robot_id,
            "outcome_id": outcome.id,
            "fictional_only": False,
            "read_only": True,
        }

    @app.delete(
        "/v1/pet/{robot_id}/review-selection/{selection_id}",
        dependencies=[Depends(op_dep)],
    )
    async def revoke_review_selection(robot_id: str, selection_id: str):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        store = _review_selections()
        entry = store.get(selection_id)
        if entry is None or entry.get("robot_id") != robot_id:
            raise HTTPException(404, "Review selection not found")
        store.pop(selection_id, None)
        return {"selection_id": selection_id, "revoked": True}

    @app.get("/v1/review/{selection_id}", dependencies=[Depends(auth_dep)])
    async def read_scoped_review(selection_id: str, http_request: Request):
        if http_request.query_params:
            raise HTTPException(403, "Scoped review forbids listing or parameter overrides")
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        store = _review_selections()
        entry = store.get(selection_id)
        if entry is None:
            raise HTTPException(410, "Review selection revoked or unknown")
        sel_robot = str(entry["robot_id"])
        sel_outcome = str(entry["outcome_id"])
        robot = _require_robot(active_settings, memory, sel_robot)
        outcome = await _run_memory(memory.get_outcome, sel_robot, sel_outcome)
        # Recheck revocation after the async read so mid-read revoke returns nothing.
        if store.get(selection_id) is not entry:
            raise HTTPException(410, "Review selection revoked during read")
        if outcome is None:
            store.pop(selection_id, None)
            raise HTTPException(410, "Selected outcome forgotten or expired")
        rev_profile = await _run_memory(
            memory.get_behavior_revision, sel_robot, outcome.revision,
        )
        if store.get(selection_id) is not entry:
            raise HTTPException(410, "Review selection revoked during read")
        current_profile = await _run_memory(
            memory.get_effective_behavior, sel_robot, *_default_behavior(robot),
        )
        # Settings reads can race revocation, forgetting or the retention deadline.
        latest = await _run_memory(memory.get_outcome, sel_robot, sel_outcome)
        if store.get(selection_id) is not entry or latest != outcome:
            store.pop(selection_id, None)
            raise HTTPException(410, "Review selection changed during read")
        return {
            "selection_id": selection_id,
            "robot_id": sel_robot,
            "fictional_only": False,
            "read_only": True,
            "outcome": asdict(outcome),
            "settings_at_turn": (
                _serialize_behavior(rev_profile) if rev_profile is not None else "unknown"
            ),
            "current_settings_revision": current_profile.revision,
        }

    @app.get("/v1/pet/{robot_id}/outcomes", dependencies=[Depends(op_dep)])
    async def pet_outcomes(
        robot_id: str,
        since_days: float = Query(default=7.0, gt=0.0, le=7.0),
        limit: int = Query(default=100, ge=1, le=200),
    ):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        try:
            outcomes = await _run_memory(
                memory.list_outcomes, robot_id, since_days=since_days, limit=limit,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {
            "robot_id": robot_id,
            "since_days": since_days,
            "outcomes": [asdict(item) for item in outcomes],
            "local_only": True,
        }

    @app.post("/v1/pet/{robot_id}/feedback", dependencies=[Depends(op_dep)])
    async def pet_feedback(robot_id: str, request: FeedbackRequest):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        _require_robot(active_settings, memory, robot_id)
        try:
            selection = await _run_memory(
                memory.attach_outcome_feedback,
                robot_id,
                request.event_id,
                request.feedback,
                outcome_id=request.outcome_id,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        selected_id, can_teach = selection if selection is not None else (None, False)
        if can_teach:
            await _run_memory(
                record_feedback_fact,
                active_runtime.pet if getattr(active_runtime, "pet", None) is not None
                else active_runtime,
                robot_id,
                event_id=request.event_id,
                outcome_id=selected_id,
                feedback=request.feedback,
            )
        return {
            "robot_id": robot_id,
            "event_id": request.event_id,
            "outcome_id": selected_id,
            "updated": int(selection is not None),
            "rules_mutated": False,
            "motor_authorized": False,
        }

    name_writes = asyncio.Lock()

    def check_name(active_settings: Settings | None, robot_id: str, name: str | None) -> None:
        if active_settings is None:
            return
        key = pet_name_key(name or active_settings.robot(robot_id).configured_name)
        if any(r.id != robot_id and pet_name_key(r.name) == key for r in active_settings.robots):
            raise ValueError("Another pet already uses that name")

    @app.post("/v1/pet/{robot_id}/behavior", dependencies=[Depends(op_dep)])
    async def update_pet_behavior(robot_id: str, request: BehaviorUpdateRequest):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        robot = _require_robot(active_settings, memory, robot_id)
        character = request.character
        preferences = tuple(request.preferences)
        if "preferences" not in request.model_fields_set and (
            request.name is not None or request.voice is not None
        ):
            current = await _run_memory(
                memory.get_effective_behavior, robot_id, *_default_behavior(robot),
            )
            preferences = current.preferences
        try:
            if request.name is not None and robot is not None:
                character = clean_behavior_character(character, robot.name, request.name)
            profile = await _mutate_behavior_profile(
                active_runtime,
                robot_id,
                memory.save_behavior_revision,
                request.expected_revision,
                character=character,
                validate_name=(
                    partial(check_name, active_settings, robot_id) if request.name else None
                ),
                name=request.name,
                voice=request.voice,
                preferences=preferences,
                note=request.note,
            )
        except BehaviorRevisionConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _serialize_behavior(profile)

    async def _mutate_behavior_profile(
        active_runtime: object, robot_id: str, mutate: Callable[..., BehaviorProfile],
        *args, **kwargs,
    ) -> BehaviorProfile:
        committed: list[BehaviorProfile] = []

        def commit(target_robot: str) -> BehaviorProfile:
            profile = mutate(target_robot, *args, **kwargs)
            committed.append(profile)
            return profile

        def sync() -> None:
            pet = getattr(active_runtime, "pet", None)
            sync_fn = getattr(pet, "sync_behavior_constraints", None) if pet is not None else None
            if callable(sync_fn):
                sync_fn(robot_id, committed[0])

        return await apply_mutation(
            None, commit, robot_id, invalidate=sync, privacy_reads=False,
            serialize=name_writes if kwargs.get("validate_name") else None,
        )

    @app.post("/v1/pet/{robot_id}/behavior/undo", dependencies=[Depends(op_dep)])
    async def undo_pet_behavior(robot_id: str, request: BehaviorUndoRequest):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        robot = _require_robot(active_settings, memory, robot_id)
        try:
            profile = await _mutate_behavior_profile(
                active_runtime,
                robot_id,
                memory.undo_behavior_revision,
                request.target_revision,
                *_default_behavior(robot),
                validate_name=partial(check_name, active_settings, robot_id),
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _serialize_behavior(profile)

    @app.post("/v1/pet/{robot_id}/habits/reset", dependencies=[Depends(op_dep)])
    async def reset_pet_habits(robot_id: str):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        removed = await apply_mutation(
            None, memory.reset_habits, robot_id,
            invalidate=lambda: None, privacy_reads=False,
        )
        return {
            "robot_id": robot_id,
            "removed": removed,
            "character_preserved": True,
            "motor_authorized": False,
        }

    @app.get("/v1/pet/{robot_id}/reminders", dependencies=[Depends(op_dep)])
    async def list_pet_reminders(
        robot_id: str,
        state: list[
            Literal["armed", "claimed", "delivered", "ambiguous", "canceled", "expired"]
        ] | None = Query(default=None),
    ):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        states: tuple[StandingIntentState, ...] | None = None
        if state is not None:
            if any(item not in _VALID_INTENT_STATES for item in state):
                raise HTTPException(422, "Invalid standing intent state")
            states = tuple(state)
        intents = await _run_memory(memory.list_standing_intents, robot_id, states=states)
        return {
            "robot_id": robot_id,
            "reminders": [_serialize_intent(item) for item in intents],
            "local_only": True,
            "motor_authorized": False,
        }

    @app.post("/v1/pet/{robot_id}/reminders", dependencies=[Depends(op_dep)])
    async def create_pet_reminder(robot_id: str, request: ReminderCreateRequest):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        try:
            intent = await apply_mutation(
                None,
                partial(
                    memory.create_standing_intent,
                    due_at=request.due_at,
                    deadline_at=request.deadline_at,
                    max_deliveries=request.max_deliveries,
                    source_event_id=request.source_event_id,
                    scope=request.scope,
                ),
                robot_id, request.trigger_kind, request.trigger_query, request.message,
                invalidate=lambda: None, privacy_reads=False,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _serialize_intent(intent)

    @app.delete("/v1/pet/{robot_id}/reminders/{intent_id}", dependencies=[Depends(op_dep)])
    async def delete_pet_reminder(robot_id: str, intent_id: str):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        def cancel_owned(target_robot: str):
            existing = memory.get_standing_intent(intent_id)
            if existing is None or existing.robot_id != target_robot:
                raise HTTPException(404, "Reminder not found")
            canceled = memory.cancel_standing_intent(target_robot, intent_id)
            if canceled is None:
                raise HTTPException(409, "Reminder is already terminal and cannot be canceled")
            return canceled

        try:
            canceled = await apply_mutation(
                None, cancel_owned, robot_id,
                invalidate=lambda: None,
                target_scope=lambda: memory.begin_standing_target_mutation(
                    robot_id, intent_ids=(intent_id,),
                ),
                privacy_reads=False,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _serialize_intent(canceled)

    @app.post("/v1/pet/{robot_id}/turn", dependencies=[Depends(op_dep)])
    async def pet_brain_turn(robot_id: str, request: BrainTurnRequest):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        _require_robot(active_settings, memory, robot_id)
        pet = getattr(active_runtime, "pet", None)
        run_turn = getattr(pet, "run_brain_turn", None)
        if pet is None or not callable(run_turn):
            raise HTTPException(503, "Pet brain controller unavailable")
        turn_event_id = request.event_id or f"turn_{uuid.uuid4().hex[:12]}"
        turn = InteractionTurn(
            robot_id=robot_id,
            turn_generation=0,
            role=request.role,
            text=request.text,
            priority=request.priority,
            active_target=request.active_target,
            is_directed=request.is_directed,
            source_event_id=turn_event_id,
        )
        try:
            decision = await run_turn(robot_id, turn)
        except KeyError as exc:
            raise HTTPException(404, "Robot not found") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (ModelDecisionError, OllamaStreamProviderError, httpx.HTTPError) as exc:
            raise HTTPException(503, "Model backend unavailable") from exc
        except RuntimeError as exc:
            raise HTTPException(503, "Pet brain turn unavailable") from exc
        return {
            "robot_id": robot_id,
            "event_id": turn_event_id,
            "action": decision.action,
            "text": decision.text,
            "mood": decision.mood,
            "active_target": decision.active_target,
            "turn_generation": decision.turn_generation,
            "tool_calls": [
                {"call_id": c.call_id, "name": c.name, "arguments": dict(c.arguments)}
                for c in decision.tool_calls
            ],
            "tool_results": [dict(item) for item in decision.tool_results],
            "motor_authorized": False,
        }

    @app.post("/v1/pet/{robot_id}/voice-turn", dependencies=[Depends(auth_dep)])
    async def pet_voice_brain_turn(
        robot_id: str,
        request: VoiceBrainTurnRequest,
        http_request: Request,
    ):
        if not callable(requested_tool_context) or not callable(current_tool_context):
            raise HTTPException(503, "Voice tool authentication unavailable")
        owner = requested_tool_context(http_request, robot_id)
        if owner is None:
            raise HTTPException(403, "Signed voice tool receipt required")
        current_tool_context(owner, robot_id, "Voice brain turn receipt missing or superseded")
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        robot = _require_robot(active_settings, memory, robot_id)
        pet = getattr(active_runtime, "pet", None)
        run_turn = getattr(pet, "run_brain_turn", None)
        if pet is None or not callable(run_turn):
            raise HTTPException(503, "Pet brain controller unavailable")
        turn_event_id = request.event_id or f"turn_{uuid.uuid4().hex[:12]}"
        voice = None
        if isinstance(owner, tuple) and len(owner) == 6:
            dev_id = getattr(robot, "device_id", "") or robot_id
            device_session_id = f"{dev_id}:{owner[4]}:{owner[2]}"
            session = http_request.headers.get("x-desk-robot-bridge-session")
            if session:
                voice = VoiceSequence(f"bridge:{dev_id}:{session}:{owner[4]}", owner[2])
        else:
            owner_dev = getattr(owner, "device_id", "")
            owner_gen = getattr(owner, "generation", "")
            device_session_id = (
                f"{owner_dev}:{owner_gen}" if owner_dev != "" or owner_gen != "" else None
            )

        def _session_still_valid() -> bool:
            try:
                current_tool_context(
                    owner, robot_id, "Voice brain turn superseded during execution",
                )
            except HTTPException:
                return False
            return True

        turn = InteractionTurn(
            robot_id=robot_id,
            turn_generation=0,
            role="human",
            text=request.text,
            priority=PRIORITY_HUMAN_SPEECH,
            active_target=request.active_target,
            is_directed=True,
            source_event_id=turn_event_id,
            device_session_id=device_session_id,
            voice=voice,
        )
        try:
            decision = await run_turn(robot_id, turn, session_valid=_session_still_valid)
        except KeyError as exc:
            raise HTTPException(404, "Robot not found") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (ModelDecisionError, OllamaStreamProviderError, httpx.HTTPError) as exc:
            raise HTTPException(503, "Model backend unavailable") from exc
        except RuntimeError as exc:
            raise HTTPException(503, "Pet brain turn unavailable") from exc
        current_tool_context(owner, robot_id, "Voice brain turn superseded during execution")
        return {
            "robot_id": robot_id,
            "event_id": turn_event_id,
            "action": decision.action,
            "text": decision.text,
            "mood": decision.mood,
            "active_target": decision.active_target,
            "turn_generation": decision.turn_generation,
            "tool_calls": [
                {"call_id": c.call_id, "name": c.name, "arguments": dict(c.arguments)}
                for c in decision.tool_calls
            ],
            "tool_results": [dict(item) for item in decision.tool_results],
            "motor_authorized": False,
            "pickup_authorized": False,
        }

    @app.post("/v1/pet/{robot_id}/attention", dependencies=[Depends(op_dep)])
    async def pet_mac_attention(robot_id: str, request: MacAttentionRequest):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        _require_robot(active_settings, memory, robot_id)
        pet = getattr(active_runtime, "pet", None)
        if pet is None:
            raise HTTPException(503, "Pet brain controller unavailable")
        signal = MacAttentionSignal(
            idle_seconds=request.idle_seconds,
            app_switch_count=request.app_switch_count,
            focus_active=request.focus_active,
        )
        setter = getattr(pet, "set_manual_mac_attention", None)
        if callable(setter):
            setter(robot_id, signal)
        else:
            store = getattr(pet, "mac_attention", None)
            if not isinstance(store, dict):
                store = {}
                pet.mac_attention = store
            store[robot_id] = signal
        return {
            "robot_id": robot_id,
            "advisory_only": True,
            "hard_veto": False,
            **signal.as_advisory_dict(),
        }

    @app.get("/v1/pet/{robot_id}/context", dependencies=[Depends(op_dep)])
    async def pet_context(robot_id: str):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        _require_robot(active_settings, memory, robot_id)
        pet = getattr(active_runtime, "pet", None)
        builder = getattr(pet, "build_working_context", None) if pet is not None else None
        if not callable(builder):
            raise HTTPException(503, "Pet brain controller unavailable")
        try:
            ctx = builder(robot_id, include_private=True)
        except KeyError as exc:
            raise HTTPException(404, "Robot not found") from exc
        return {
            "robot_id": robot_id,
            "context": ctx,
            "local_only": True,
            "motor_authorized": False,
        }

    @app.get("/v1/pet/{robot_id}/ideas", dependencies=[Depends(op_dep)])
    async def list_pet_ideas(robot_id: str):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        ideas = await _run_memory(memory.list_active_ideas, robot_id)
        return {
            "robot_id": robot_id,
            "ideas": [_serialize_idea(item) for item in ideas],
            "local_only": True,
            "motor_authorized": False,
        }

    @app.post("/v1/pet/{robot_id}/ideas", dependencies=[Depends(op_dep)])
    async def create_pet_idea(robot_id: str, request: IdeaCreateRequest):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        try:
            idea = await apply_mutation(
                None,
                partial(
                    memory.save_idea,
                    context_tags=tuple(request.context_tags),
                    ttl_s=request.ttl_s,
                    source_event_id=request.source_event_id,
                ),
                robot_id, request.summary,
                invalidate=lambda: None, privacy_reads=False,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _serialize_idea(idea)

    @app.delete("/v1/pet/{robot_id}/ideas/{idea_id}", dependencies=[Depends(op_dep)])
    async def delete_pet_idea(robot_id: str, idea_id: str):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)

        def dismiss_owned(target_robot: str):
            return memory.dismiss_idea(idea_id, robot_id=target_robot)

        try:
            dismissed = await apply_mutation(
                None, dismiss_owned, robot_id,
                invalidate=lambda: None, privacy_reads=False,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if dismissed is None or dismissed.robot_id != robot_id:
            raise HTTPException(404, "Active idea not found")
        return _serialize_idea(dismissed)

    @app.get("/v1/pet/{robot_id}/habits", dependencies=[Depends(op_dep)])
    async def list_pet_habits(robot_id: str):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        habits = await _run_memory(memory.list_habits, robot_id)
        return {
            "robot_id": robot_id,
            "habits": [asdict(item) for item in habits],
            "local_only": True,
            "motor_authorized": False,
        }

    @app.post("/v1/pet/{robot_id}/habits", dependencies=[Depends(op_dep)])
    async def set_pet_habit(robot_id: str, request: HabitSetRequest):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        try:
            habit = await apply_mutation(
                None, partial(memory.set_habit, source=request.source),
                robot_id, request.key, request.value,
                invalidate=lambda: None, privacy_reads=False,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {**asdict(habit), "local_only": True, "motor_authorized": False}

    @app.get("/v1/pet/{robot_id}/constraints", dependencies=[Depends(op_dep)])
    async def get_pet_constraints(robot_id: str):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        robot = _require_robot(active_settings, memory, robot_id)
        profile = await _run_memory(
            memory.get_effective_behavior, robot_id, *_default_behavior(robot),
        )
        return {
            "robot_id": robot_id,
            "revision": profile.revision,
            "constraints": profile.constraints.as_dict(),
            "local_only": True,
            "motor_authorized": False,
        }

    @app.post("/v1/pet/{robot_id}/constraints", dependencies=[Depends(op_dep)])
    async def update_pet_constraints(robot_id: str, request: ConstraintsUpdateRequest):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        robot = _require_robot(active_settings, memory, robot_id)
        current = await _run_memory(
            memory.get_effective_behavior, robot_id, *_default_behavior(robot),
        )
        constraints = BehaviorConstraints(
            backoff_enabled=request.backoff_enabled,
            dedup_window_s=request.dedup_window_s,
            max_utterance_chars=request.max_utterance_chars,
            activity_interval_s=request.activity_interval_s,
        )
        try:
            saved = await _mutate_behavior_profile(
                active_runtime,
                robot_id,
                memory.save_behavior_revision,
                request.expected_revision,
                character=current.character,
                preferences=current.preferences,
                constraints=constraints,
                note=request.note,
            )
        except BehaviorRevisionConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {
            "robot_id": robot_id,
            "revision": saved.revision,
            "constraints": saved.constraints.as_dict(),
            "local_only": True,
            "motor_authorized": False,
        }

    def _media_status(active_runtime: object, active_settings: Settings, robot_id: str) -> dict:
        media = getattr(active_runtime, "virtual_media", None)
        if media is not None:
            return media.status(robot_id, vision_model=active_settings.local_vision_model)
        return {
            "camera_enabled": bool(active_settings.camera_enabled),
            "camera_available": bool(active_settings.voice_vision_tools_enabled),
            **audio_permission_fields(active_settings),
            "mic_available": (
                None if active_settings.mode == "hardware" else bool(active_settings.mic_enabled)
            ),
            "vision_available": bool(active_settings.local_vision_model.strip()),
            "speech_available": True,
            "typed_chat_available": True,
            "face_available": True,
            "source": "none",
            "source_epoch": 0,
        }

    @app.get("/v1/pet/{robot_id}/permissions", dependencies=[Depends(op_dep)])
    async def get_pet_permissions(robot_id: str):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        robot = _require_robot(active_settings, memory, robot_id)
        pet = getattr(active_runtime, "pet", None)
        return {
            "robot_id": robot_id,
            "camera_enabled": bool(active_settings.camera_enabled),
            **audio_permission_fields(active_settings),
            "motion_enabled": bool(robot.motion_enabled) if robot is not None else False,
            "motion_resets_on_restart": True,
            "quiet": bool(pet.is_quiet(robot_id)) if pet is not None else False,
            "media": _media_status(active_runtime, active_settings, robot_id),
        }

    @app.post("/v1/pet/{robot_id}/permissions", dependencies=[Depends(op_dep)])
    async def update_pet_permissions(robot_id: str, request: PermissionsUpdateRequest):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        robot = _require_robot(active_settings, memory, robot_id)
        await active_runtime.apply_owner_permissions(
            robot_id, camera_enabled=request.camera_enabled, mic_enabled=request.mic_enabled,
            motion_enabled=request.motion_enabled,
            host_audio_cues_enabled=request.host_audio_cues_enabled,
        )
        pet = getattr(active_runtime, "pet", None)
        return {
            "robot_id": robot_id,
            "camera_enabled": bool(active_settings.camera_enabled),
            **audio_permission_fields(active_settings),
            "motion_enabled": bool(robot.motion_enabled) if robot is not None else False,
            "motion_resets_on_restart": True,
            "quiet": bool(pet.is_quiet(robot_id)) if pet is not None else False,
            "media": _media_status(active_runtime, active_settings, robot_id),
        }

    @app.post("/v1/pet/{robot_id}/media/source", dependencies=[Depends(op_dep)])
    async def set_pet_media_source(robot_id: str, request: MediaSourceRequest):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        _require_robot(active_settings, memory, robot_id)
        media = getattr(active_runtime, "virtual_media", None)
        if media is None:
            raise HTTPException(503, "Virtual media hub unavailable")
        return media.set_source(robot_id, request.source)

    @app.post("/v1/pet/{robot_id}/media/frame", dependencies=[Depends(op_dep)])
    async def ingest_pet_media_frame(robot_id: str, request: MediaFrameRequest):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        _require_robot(active_settings, memory, robot_id)
        media = getattr(active_runtime, "virtual_media", None)
        if media is None:
            raise HTTPException(503, "Virtual media hub unavailable")
        try:
            raw = base64.b64decode(request.jpeg_base64, validate=True)
            frame = media.ingest_frame(
                robot_id, raw, source=request.source, expected_epoch=request.expected_epoch,
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return {
            "accepted": True,
            "source": frame.source,
            "source_epoch": frame.source_epoch,
            "width": frame.width,
            "height": frame.height,
            "can_locate_on_virtual_desk": media.can_locate_on_virtual_desk(robot_id, frame),
        }

    @app.post("/v1/pet/{robot_id}/media/audio", dependencies=[Depends(op_dep)])
    async def ingest_pet_media_audio(robot_id: str, request: MediaAudioRequest):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        _require_robot(active_settings, memory, robot_id)
        media = getattr(active_runtime, "virtual_media", None)
        if media is None:
            raise HTTPException(503, "Virtual media hub unavailable")
        try:
            raw = base64.b64decode(request.data_base64, validate=True)
            receipt = media.ingest_audio_chunk(
                robot_id,
                raw,
                sample_rate=request.sample_rate,
                channels=request.channels,
                fmt=request.format,
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        if receipt.speech_detected:
            pet = getattr(active_runtime, "pet", None)
            if pet is not None and callable(getattr(pet, "interrupt", None)):
                await pet.interrupt(robot_id)
            coord = getattr(active_runtime, "coordinator", None)
            head = coord.heads.get(robot_id) if coord is not None else None
            face_fn = getattr(head, "face_event", None) if head is not None else None
            if callable(face_fn):
                await face_fn("face_listening")
        return {
            "accepted": True,
            "sample_rate": receipt.sample_rate,
            "num_samples": receipt.num_samples,
            "rms": round(receipt.rms, 2),
            "speech_detected": receipt.speech_detected,
        }

    @app.post("/v1/pet/{robot_id}/media/fault", dependencies=[Depends(op_dep)])
    async def set_pet_media_fault(robot_id: str, request: MediaFaultRequest):
        active_runtime, active_settings, memory = _resolve_runtime_and_settings(
            app, runtime, settings,
        )
        _require_robot(active_settings, memory, robot_id)
        media = getattr(active_runtime, "virtual_media", None)
        if media is None:
            raise HTTPException(503, "Virtual media hub unavailable")
        if request.reason is None:
            return media.clear_fault(robot_id, request.capability)
        return media.report_fault(robot_id, request.capability, request.reason)
