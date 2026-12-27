"""Operator-owned pet profile, outcome history, behavior revision, and reminder routes.

All routes require an operator bearer token and never grant motor, pickup,
camera, microphone, quiet-hour, budget, or cutoff permissions.
"""
from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from dataclasses import asdict
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from .api_ingress import require_configured_robot, token_matches
from .config import RobotConfig, Settings
from .memory import (
    BehaviorProfile,
    BehaviorRevisionConflict,
    PetIdea,
    StandingIntent,
    StandingIntentState,
)

_SAFE_KEY_PATTERN = r"^[a-z][a-z0-9_.:-]{0,63}$"
_EVENT_ID_PATTERN = r"^[A-Za-z0-9_-]{1,96}$"
_VALID_INTENT_STATES = frozenset({
    "armed", "claimed", "delivered", "ambiguous", "canceled", "expired",
})


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(pattern=_EVENT_ID_PATTERN)
    feedback: str = Field(min_length=1, max_length=240)


class BehaviorUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(strict=True, ge=0)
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
    deadline_at: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    max_deliveries: int = Field(default=1, strict=True, ge=1, le=10)
    source_event_id: str | None = Field(default=None, pattern=_EVENT_ID_PATTERN)


def _serialize_behavior(profile: BehaviorProfile) -> dict[str, object]:
    return {
        "robot_id": profile.robot_id,
        "revision": profile.revision,
        "character": profile.character,
        "preferences": list(profile.preferences),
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
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except (sqlite3.OperationalError, OSError) as exc:
        raise HTTPException(503, "Local memory unavailable") from exc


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


def _default_character(robot: RobotConfig | None) -> str:
    if robot is None:
        return ""
    return str(getattr(robot, "persona", "") or "")


def register_pet_routes(
    app: FastAPI,
    runtime: object | None,
    ingress: object | None,
    *,
    settings: Settings | None = None,
    operator: Callable[..., object] | None = None,
) -> None:
    """Register authenticated operator routes for pet profiles, outcomes, and reminders."""
    op_dep = operator if operator is not None else _default_operator_dependency(app, ingress)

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
                    memory.get_effective_behavior, robot.id, _default_character(robot),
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
            memory.get_effective_behavior, robot_id, _default_character(robot),
        )
        habits = await _run_memory(memory.list_habits, robot_id)
        active_intents = await _run_memory(
            memory.list_standing_intents, robot_id, states=("armed", "claimed", "ambiguous"),
        )
        active_ideas = await _run_memory(memory.list_active_ideas, robot_id)
        return {
            "robot_id": robot_id,
            "name": getattr(robot, "name", robot_id) if robot is not None else robot_id,
            "character": profile.character,
            "preferences": list(profile.preferences),
            "revision": profile.revision,
            "note": profile.note,
            "learned_habits": [asdict(habit) for habit in habits],
            "active_standing_intents": [_serialize_intent(item) for item in active_intents],
            "active_ideas": [_serialize_idea(item) for item in active_ideas],
            "capabilities": _capabilities_summary(robot),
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
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        try:
            updated = await _run_memory(
                memory.attach_outcome_feedback,
                robot_id,
                request.event_id,
                request.feedback,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {
            "robot_id": robot_id,
            "event_id": request.event_id,
            "updated": updated,
            "rules_mutated": False,
            "motor_authorized": False,
        }

    @app.post("/v1/pet/{robot_id}/behavior", dependencies=[Depends(op_dep)])
    async def update_pet_behavior(robot_id: str, request: BehaviorUpdateRequest):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        try:
            profile = await _run_memory(
                memory.save_behavior_revision,
                robot_id,
                request.expected_revision,
                character=request.character,
                preferences=tuple(request.preferences),
                note=request.note,
            )
        except BehaviorRevisionConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _serialize_behavior(profile)

    @app.post("/v1/pet/{robot_id}/behavior/undo", dependencies=[Depends(op_dep)])
    async def undo_pet_behavior(robot_id: str, request: BehaviorUndoRequest):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        try:
            profile = await _run_memory(
                memory.undo_behavior_revision,
                robot_id,
                request.target_revision,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _serialize_behavior(profile)

    @app.post("/v1/pet/{robot_id}/habits/reset", dependencies=[Depends(op_dep)])
    async def reset_pet_habits(robot_id: str):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        removed = await _run_memory(memory.reset_habits, robot_id)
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
            intent = await _run_memory(
                memory.create_standing_intent,
                robot_id,
                request.trigger_kind,
                request.trigger_query,
                request.message,
                deadline_at=request.deadline_at,
                max_deliveries=request.max_deliveries,
                source_event_id=request.source_event_id,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _serialize_intent(intent)

    @app.delete("/v1/pet/{robot_id}/reminders/{intent_id}", dependencies=[Depends(op_dep)])
    async def delete_pet_reminder(robot_id: str, intent_id: str):
        _, active_settings, memory = _resolve_runtime_and_settings(app, runtime, settings)
        _require_robot(active_settings, memory, robot_id)
        try:
            existing = await _run_memory(memory.get_standing_intent, intent_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if existing is None or existing.robot_id != robot_id:
            raise HTTPException(404, "Reminder not found")
        canceled = await _run_memory(memory.cancel_standing_intent, intent_id)
        if canceled is None:
            raise HTTPException(409, "Reminder is already terminal and cannot be canceled")
        return _serialize_intent(canceled)
