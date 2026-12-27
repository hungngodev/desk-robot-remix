"""Cohesive single-pet brain turn, active tools, standing intents, and check-ins.

Extracted from `pet.py` so `PetController` stays a clean delegation surface while
keeping hardware safety, privacy fences, and atomic SQLite CAS checks explicit.
"""
from __future__ import annotations

import asyncio
import inspect
import re
import time
import unicodedata
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from .brain_arbiter import PRIORITY_STOP
from .config import is_local_endpoint
from .expression_policy import ExpressionStyle, model_mood_event
from .pet_proactive import PROACTIVE_DEFAULT_TOOLS
from .pet_proactive import build_proactive_history as _proactive_build_history
from .proactive_brain import (
    ActiveToolRegistry,
    BrainDecision,
    InteractionTurn,
    ToolCall,
    redact_context_for_endpoint,
)
from .transport import HeadError
from .vision import SceneChange

_INTENT_TOKEN_RE = re.compile(r"[^\W_]+")
_DISCREET_CHECKIN_MESSAGE = "Did you catch my earlier reminder?"
_LOCAL_RECALL_CUE_RE = re.compile(
    r"\b(?:remember|recall|saved memory|my memories|what did i say|what did we talk|"
    r"standing reminder|my reminders|earlier today|yesterday)\b",
    re.I,
)
_MAX_HISTORY_TURNS = 20


def intent_tokens(text: str) -> frozenset[str]:
    if not isinstance(text, str):
        return frozenset()
    normalized = unicodedata.normalize("NFC", text).casefold()
    return frozenset(_INTENT_TOKEN_RE.findall(normalized))


def _looks_like_memory_recall(text: str) -> bool:
    if not isinstance(text, str) or not text.strip():
        return False
    return _LOCAL_RECALL_CUE_RE.search(text) is not None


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
        getattr(rstate, "grid", None) is not None
        and getattr(rstate, "envelope", None) is not None
    )


def approach_motion_ready(host: Any, robot_id: str) -> bool:
    robot = host.settings.robot(robot_id)
    state = host.states[robot_id]
    return (
        not host._closed
        and bool(getattr(robot, "motion_enabled", False))
        and state.last_safety_fault is None
        and not host.is_dock_charging_inhibited(robot_id)
        and not host_stopped(host, robot_id)
        and approach_pose_ready(host, robot_id)
    )


def load_effective_behavior(
    host: Any, robot_id: str,
) -> tuple[str, tuple[str, ...], tuple[dict[str, object], ...], int]:
    """Load effective character, preferences, and local-only learned habits."""
    robot = host.settings.robot(robot_id)
    memory = getattr(host, "memory", None)
    if memory is None or (
        getattr(host.settings, "mode", None) == "hardware"
        and not getattr(host.settings, "voice_memory_tools_enabled", False)
    ):
        return robot.persona, tuple(robot.preferences), (), 0
    character = robot.persona
    prefs = tuple(robot.preferences)
    revision = 0
    get_behavior = getattr(memory, "get_effective_behavior", None)
    if callable(get_behavior):
        profile = get_behavior(robot_id, default_character=robot.persona)
        character = profile.character or robot.persona
        revision = profile.revision
        if profile.revision > 0:
            prefs = tuple(profile.preferences)
    habits: list[dict[str, object]] = []
    list_habits = getattr(memory, "list_habits", None)
    if callable(list_habits) and is_local_endpoint(
        getattr(host.settings, "model_endpoint_url", "")
    ):
        habits = [
            {"key": h.key, "value": h.value, "source": h.source}
            for h in list_habits(robot_id)
        ]
    return character, prefs, tuple(habits), revision


def load_behavior_constraints(host: Any, robot_id: str) -> Any:
    """Return active BehaviorConstraints (all lenient/inactive by default)."""
    memory = getattr(host, "memory", None)
    get_behavior = getattr(memory, "get_effective_behavior", None) if memory is not None else None
    if callable(get_behavior):
        try:
            profile = get_behavior(
                robot_id, default_character=host.settings.robot(robot_id).persona,
            )
            constraints = getattr(profile, "constraints", None)
            if constraints is not None:
                return constraints
        except Exception:
            pass
    return None


def _load_local_active_ideas(host: Any, robot_id: str) -> list[dict[str, object]]:
    memory = getattr(host, "memory", None)
    if memory is None:
        return []
    expire_ideas = getattr(memory, "expire_ideas", None)
    list_ideas = getattr(memory, "list_active_ideas", None)
    if callable(expire_ideas):
        try:
            expire_ideas(robot_id)
        except Exception:
            pass
    if callable(list_ideas):
        try:
            return [
                {
                    "id": idea.id,
                    "summary": idea.summary[:160],
                    "context_tags": list(getattr(idea, "context_tags", ())),
                }
                for idea in list_ideas(robot_id)[:5]
            ]
        except Exception:
            return []
    return []


def _load_local_active_intents(host: Any, robot_id: str) -> list[dict[str, object]]:
    memory = getattr(host, "memory", None)
    list_intents = getattr(memory, "list_standing_intents", None) if memory is not None else None
    if not callable(list_intents):
        return []
    try:
        return [
            {
                "id": it.id,
                "trigger_kind": it.trigger_kind,
                "trigger_query": it.trigger_query,
                "message": it.message,
                "state": it.state,
                "deadline_at": it.deadline_at,
            }
            for it in list_intents(robot_id, states=("armed", "claimed", "ambiguous"))[:8]
        ]
    except Exception:
        return []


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
) -> dict[str, object]:
    """Assemble live working context for brain turns and GET /v1/pet/{id}/context."""
    state = host.states[robot_id]
    endpoint_url = getattr(host.settings, "model_endpoint_url", "")
    local_model = (
        is_local_endpoint(endpoint_url)
        if include_private is None
        else bool(include_private)
    )
    character, prefs, habits, _rev = host._load_effective_behavior(robot_id)
    conv = getattr(host, "conversation", None)
    histories = getattr(conv, "histories", None)
    raw_history = histories.get(robot_id, ()) if isinstance(histories, Mapping) else ()
    recent_history = [
        {"role": str(item.get("role", "user")), "content": str(item.get("content", ""))[:240]}
        for item in tuple(raw_history)[-12:]
        if isinstance(item, Mapping) and item.get("content")
    ]
    observations: dict[str, object] = {}
    last_change = getattr(state, "last_change", None)
    if last_change is not None:
        observations["latest_change"] = {
            "kind": getattr(last_change, "kind", None),
            "description": str(getattr(last_change, "description", ""))[:200],
            "confidence": getattr(last_change, "confidence", None),
        }
    if getattr(state, "last_event", None):
        observations["last_event"] = str(state.last_event)[:160]
    observations["battery_low"] = getattr(state, "last_battery_low", None)
    observations["dock_charging_inhibited"] = bool(host.is_dock_charging_inhibited(robot_id))
    observations["safety_fault"] = getattr(state, "last_safety_fault", None)
    spatial = getattr(host, "spatial", None)
    rstate = getattr(spatial, "states", {}).get(robot_id) if spatial is not None else None
    if rstate is not None:
        observations["pose_anchored"] = bool(
            getattr(rstate, "grid", None) is not None
            and getattr(getattr(rstate, "grid", None), "anchored", False)
        )
        observations["recent_sightings"] = [
            {
                "label": str(getattr(ev, "label", ""))[:64],
                "source": str(getattr(ev, "source", "unknown"))[:32],
            }
            for ev in tuple(getattr(rstate, "observations", ()))[-5:]
            if getattr(ev, "label", None)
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

    raw: dict[str, object] = {
        "robot_id": robot_id,
        "role": role,
        "text": text,
        "active_target": active_target,
        "is_directed": is_directed,
        "deep_focus": bool(getattr(state, "deep_focus", False)),
        "character": character,
        "turn_generation": turn_generation,
        "observations": observations,
    }
    if continuity:
        raw["attention_continuity"] = continuity
    if local_model:
        if recent_history:
            raw["conversation_history"] = recent_history
        raw["preferences"] = list(prefs)
        mac_attention = getattr(host, "mac_attention", {}).get(robot_id)
        if mac_attention is not None:
            raw["mac_attention_advisory"] = mac_attention.as_advisory_dict()
        if habits:
            raw["habits"] = list(habits)
        ideas = _load_local_active_ideas(host, robot_id)
        if ideas:
            raw["ideas"] = ideas
        intents = _load_local_active_intents(host, robot_id)
        if intents:
            raw["standing_intents"] = intents
    if tool_summaries:
        raw["tool_results"] = [dict(item) for item in tool_summaries]
    if include_private is None:
        return redact_context_for_endpoint(raw, endpoint_url=endpoint_url)
    return raw


def _append_conversation_history(
    host: Any, robot_id: str, *, role: str, text: str,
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
    bucket.append({"role": role, "content": clean[:400]})
    if len(bucket) > _MAX_HISTORY_TURNS:
        del bucket[: len(bucket) - _MAX_HISTORY_TURNS]


def build_host_proactive_history(
    host: Any,
    robot_id: str,
    change: SceneChange,
    context: Any,
    *,
    offered_at: float,
    structured_initiative: bool = False,
    available_tools: Sequence[str] = PROACTIVE_DEFAULT_TOOLS,
) -> list[dict[str, Any]]:
    endpoint_url = getattr(host.settings, "model_endpoint_url", "")
    local_model = is_local_endpoint(endpoint_url)
    character, prefs, habits, _rev = host._load_effective_behavior(robot_id)
    mac_attention = getattr(host, "mac_attention", {}).get(robot_id) if local_model else None
    ideas = _load_local_active_ideas(host, robot_id) if local_model else ()
    return _proactive_build_history(
        host.settings.robot(robot_id),
        robot_id,
        change,
        context,
        deep_focus=host.states[robot_id].deep_focus,
        offered_at=offered_at,
        structured_initiative=structured_initiative,
        available_tools=available_tools,
        effective_character=character,
        effective_preferences=prefs if local_model else (),
        learned_habits=habits if local_model else (),
        mac_attention=mac_attention.as_advisory_dict() if mac_attention is not None else None,
        active_ideas=ideas,
        local_model=local_model,
    )


def _execute_local_recall(
    host: Any,
    robot_id: str,
    arguments: Mapping[str, object],
    turn: InteractionTurn,
) -> dict[str, object]:
    """OpenClaw 2-step search-then-read local SQLite recall."""
    if (
        host.settings.mode == "hardware"
        and not host.settings.voice_memory_tools_enabled
    ):
        raise RuntimeError("memory_consent_disabled")
    memory = host.memory
    op = str(arguments.get("op") or "search").strip().casefold()
    own_only = not bool(getattr(host.settings, "fleet_text_sharing_enabled", False))
    if op == "read":
        raw_ids = arguments.get("event_ids") or ()
        event_ids = (
            [str(eid).strip()[:96] for eid in raw_ids if isinstance(eid, str) and eid.strip()][:10]
            if isinstance(raw_ids, (list, tuple))
            else []
        )
        details: list[dict[str, object]] = []
        get_ep = getattr(memory, "get_episode", None)
        recent_fn = getattr(memory, "recent", None)
        by_id: dict[str, Any] = {}
        if not callable(get_ep) and callable(recent_fn):
            try:
                for ep in recent_fn(robot_id, own_only=own_only, limit=250):
                    eid = str(getattr(ep, "event_id", ""))
                    if eid:
                        by_id[eid] = ep
            except Exception:
                by_id = {}
        for eid in event_ids:
            ep = get_ep(robot_id, eid) if callable(get_ep) else by_id.get(eid)
            if ep is None:
                continue
            details.append({
                "event_id": getattr(ep, "event_id", eid),
                "kind": getattr(ep, "kind", "unknown"),
                "summary": getattr(ep, "summary", ""),
                "created_at": getattr(ep, "observed_at", None),
                "witnessed": bool(getattr(ep, "witnessed", False)),
                "source_robot": getattr(ep, "source_robot", robot_id),
                "confidence": getattr(ep, "confidence", None),
            })
        return {"op": "read", "episodes": details}

    raw_limit = arguments.get("limit", 5)
    limit = int(raw_limit) if type(raw_limit) is int and 1 <= raw_limit <= 10 else 5
    query = str(
        arguments.get("query") or turn.active_target or turn.text
    ).strip()[:240]
    memories: list[dict[str, object]] = []
    if query and hasattr(memory, "search"):
        rows = memory.search(robot_id, query, own_only=own_only, limit=limit)
        memories = [
            {
                "event_id": r.event_id,
                "kind": r.kind,
                "created_at": getattr(r, "observed_at", None),
                "witnessed": bool(getattr(r, "witnessed", False)),
                "snippet": r.summary[:160],
            }
            for r in rows
        ]
    intents = _load_local_active_intents(host, robot_id)
    sightings: list[dict[str, object]] = []
    spatial = getattr(host, "spatial", None)
    rstate = (
        getattr(spatial, "states", {}).get(robot_id)
        if spatial is not None else None
    )
    if rstate is not None:
        for ev in tuple(getattr(rstate, "observations", ()))[-5:]:
            label = getattr(ev, "label", None)
            if label:
                sightings.append({
                    "label": str(label)[:64],
                    "source": str(getattr(ev, "source", "unknown"))[:32],
                })
    return {
        "op": "search",
        "memories": memories,
        "standing_intents": intents,
        "sightings": sightings,
    }


def _synthesize_local_recall_reply(data: Mapping[str, object]) -> str:
    memories = data.get("memories") or []
    intents = data.get("standing_intents") or []
    sightings = data.get("sightings") or []
    parts: list[str] = []
    if isinstance(memories, list) and memories:
        first = memories[0]
        snippet = str(first.get("snippet") or first.get("summary") or "").strip()
        if snippet:
            parts.append(f"From local memory: {snippet}")
    if isinstance(intents, list) and intents:
        parts.append(f"Active reminders: {len(intents)}.")
    if isinstance(sightings, list) and sightings:
        labels = ", ".join(str(s.get("label", "")) for s in sightings[:3] if s.get("label"))
        if labels:
            parts.append(f"Recent sightings: {labels}.")
    return " ".join(parts) if parts else "I checked local memory and found nothing matching."


def build_active_tool_registry(host: Any, robot_id: str) -> ActiveToolRegistry:
    """Build the 6-tool ActiveToolRegistry wired to live runtime owners."""
    endpoint_url = host.settings.model_endpoint_url
    state = host.states[robot_id]

    async def handle_look(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        if (
            host.settings.mode == "hardware"
            and not host.settings.voice_vision_tools_enabled
        ):
            raise RuntimeError("camera_consent_disabled")
        focus = str(call.arguments.get("focus") or turn.active_target or "").strip()[:80]
        question = str(call.arguments.get("question") or "").strip()[:280]
        if not question:
            question = (
                f"Briefly describe what you see near {focus}."
                if focus
                else "Briefly describe what is currently visible."
            )
        jpeg_bytes: bytes | None = None
        source = "unavailable"
        received_at: float | None = None
        mm = host.multimodal
        if mm is not None:
            hub = getattr(mm, "hub", None)
            frames = getattr(hub, "frames", {}).get(robot_id, ()) if hub is not None else ()
            if frames:
                latest = frames[-1]
                source = "multimodal_hub"
                received_at = float(getattr(latest, "received_at", 0.0))
                raw_jpeg = getattr(latest, "jpeg", None)
                if isinstance(raw_jpeg, (bytes, bytearray)) and raw_jpeg:
                    jpeg_bytes = bytes(raw_jpeg)
        if jpeg_bytes is None:
            head = host.heads.get(robot_id)
            snapshot_fn = getattr(head, "snapshot", None) if head is not None else None
            if callable(snapshot_fn):
                raw_snap = await snapshot_fn()
                if isinstance(raw_snap, (bytes, bytearray)) and raw_snap:
                    jpeg_bytes = bytes(raw_snap)
                    source = "head_snapshot"
        if jpeg_bytes is None and source == "unavailable":
            raise RuntimeError("camera_unavailable")

        description: str | None = None
        vlm_source: str | None = None
        scene = getattr(host, "scene", None)
        answer_fn = getattr(scene, "answer", None) if scene is not None else None
        if callable(answer_fn) and jpeg_bytes is not None:
            try:
                ans = await answer_fn(question, [jpeg_bytes])
                if isinstance(ans, str) and ans.strip():
                    description = ans.strip()[:400]
                    vlm_source = "scene_answer"
            except (ValueError, RuntimeError, OSError, TimeoutError, asyncio.TimeoutError):
                description = None
        if description is None and mm is not None and callable(getattr(mm, "look", None)):
            try:
                looked = await mm.look(robot_id, question)
                if isinstance(looked, Mapping):
                    text = looked.get("answer") or looked.get("description")
                    if isinstance(text, str) and text.strip():
                        description = text.strip()[:400]
                        vlm_source = "multimodal_look"
            except (ValueError, RuntimeError, OSError, TimeoutError, asyncio.TimeoutError):
                description = None

        result: dict[str, object] = {
            "source": source,
            "target": focus or None,
            "captured": jpeg_bytes is not None or received_at is not None,
            "bytes": len(jpeg_bytes) if jpeg_bytes is not None else 0,
            "verified_motion": False,
        }
        if received_at is not None:
            result["received_at"] = received_at
        if description is not None:
            result["description"] = description
            result["vlm_source"] = vlm_source
        else:
            result["vlm_available"] = False
        return result

    async def handle_recall(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        if not is_local_endpoint(endpoint_url):
            # Q21: Never forward recalled local memory text to a remote endpoint.
            local_data = _execute_local_recall(host, robot_id, call.arguments, turn)
            return {
                "local_only": True,
                "privacy_fenced": True,
                "local_reply": _synthesize_local_recall_reply(local_data),
                "memories": [],
                "standing_intents": [],
                "sightings": [],
            }
        return _execute_local_recall(host, robot_id, call.arguments, turn)

    async def handle_express(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        mood = str(call.arguments.get("mood") or "neutral").strip().casefold()
        event = model_mood_event(mood) or "mood:neutral"
        cue = host._head_face_event(robot_id)
        face_sent = False
        face_reason: str | None = None
        if cue is None:
            face_reason = "face_unavailable"
        else:
            try:
                await cue(event)
                face_sent = True
            except (HeadError, OSError, TimeoutError, asyncio.TimeoutError):
                face_reason = "face_error"
        style_sent = False
        style_payload: dict[str, object] | None = None
        raw_style = call.arguments.get("style_update")
        if isinstance(raw_style, Mapping):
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
            "event": event,
            "style_sent": style_sent,
        }
        if face_reason is not None:
            out["reason"] = face_reason
        if style_payload is not None:
            out["style"] = style_payload
        return out

    async def handle_remind(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        if not turn.is_directed:
            raise RuntimeError("remind_requires_directed_user_request")
        op = str(call.arguments.get("op") or "create").strip().casefold()
        identity_uncertain = bool(call.arguments.get("identity_uncertain", False))
        bystander_present = bool(call.arguments.get("bystander_present", False))
        raw_scope = str(call.arguments.get("scope") or "private").strip().casefold()
        scope = "shared" if raw_scope == "shared" else "private"
        if op == "list":
            items = _load_local_active_intents(host, robot_id)
            if bystander_present:
                items = [
                    {
                        "id": it["id"],
                        "trigger_kind": it["trigger_kind"],
                        "state": it["state"],
                        "message": "A reminder is active.",
                    }
                    for it in items
                ]
            return {"op": "list", "reminders": items, "scope": scope}
        if op == "cancel":
            intent_id = str(call.arguments.get("intent_id") or "").strip()
            existing = host.memory.get_standing_intent(intent_id)
            if existing is None or existing.robot_id != robot_id:
                return {
                    "canceled": False,
                    "intent_id": intent_id,
                    "state": None,
                    "error": "standing_intent_not_found_for_robot",
                }
            if identity_uncertain:
                # Q6 / Q10: keep reminder open and require Mac confirmation when uncertain.
                return {
                    "canceled": False,
                    "intent_id": intent_id,
                    "state": existing.state,
                    "requires_mac_confirmation": True,
                    "reason": "identity_uncertain",
                }
            canceled = host.memory.cancel_standing_intent(intent_id)
            return {
                "canceled": canceled is not None,
                "intent_id": intent_id,
                "state": canceled.state if canceled is not None else None,
            }
        if op == "update":
            intent_id = str(call.arguments.get("intent_id") or "").strip()
            existing = host.memory.get_standing_intent(intent_id)
            if existing is None or existing.robot_id != robot_id:
                return {
                    "updated": False,
                    "intent_id": intent_id,
                    "state": None,
                    "error": "standing_intent_not_found_for_robot",
                }
            if identity_uncertain:
                return {
                    "updated": False,
                    "intent_id": intent_id,
                    "state": existing.state,
                    "requires_mac_confirmation": True,
                    "reason": "identity_uncertain",
                }
            update_fn = getattr(host.memory, "update_standing_intent", None)
            if not callable(update_fn):
                raise RuntimeError("standing_intent_update_unavailable")
            deadline_raw = call.arguments.get("deadline_at")
            deadline_val: Any = (
                float(deadline_raw)
                if type(deadline_raw) in (int, float)
                else (... if "deadline_at" not in call.arguments else None)
            )
            updated = update_fn(
                intent_id,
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
                deadline_at=deadline_val,
            )
            return {
                "updated": updated is not None,
                "intent_id": intent_id,
                "state": updated.state if updated is not None else None,
                "scope": scope,
            }
        trigger_query = str(
            call.arguments.get("trigger_query") or turn.active_target or ""
        ).strip()
        message = str(call.arguments.get("message") or "").strip()
        trigger_kind = str(call.arguments.get("trigger_kind") or "observation").strip()
        deadline_raw = call.arguments.get("deadline_at")
        deadline_at = (
            float(deadline_raw)
            if type(deadline_raw) in (int, float)
            else None
        )
        created = host.memory.create_standing_intent(
            robot_id, trigger_kind, trigger_query, message, deadline_at=deadline_at,
        )
        return {
            "created": True,
            "intent_id": created.id,
            "trigger_query": created.trigger_query,
            "state": created.state,
            "scope": scope,
            "bystander_cue": "A reminder is saved." if bystander_present else None,
        }

    async def handle_idea(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        op = str(call.arguments.get("op") or "save").strip().casefold()
        raw_tags = call.arguments.get("context_tags")
        tags = (
            tuple(str(t)[:32] for t in raw_tags if isinstance(t, str) and t.strip())
            if isinstance(raw_tags, (list, tuple)) else None
        )
        if op in ("retire", "dismiss"):
            idea_id = str(call.arguments.get("idea_id") or "").strip()
            dismissed = host.memory.dismiss_idea(idea_id)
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
                summary=summary,
                context_tags=tags,
                extend_ttl_s=extend_ttl_s,
            )
            return {
                "revisited": revisited is not None,
                "idea_id": idea_id,
                "state": revisited.state if revisited is not None else None,
            }
        summary = str(call.arguments.get("summary") or turn.text).strip()[:240]
        saved = host.memory.save_idea(robot_id, summary, context_tags=tags or ())
        return {"saved": True, "idea_id": saved.id, "state": saved.state}

    async def handle_approach(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        if not approach_motion_ready(host, robot_id):
            raise RuntimeError("approach_requires_active_motion_and_pose")
        if host_stopped(host, robot_id) or state.last_safety_fault is not None:
            raise RuntimeError("approach_preempted_by_stop_or_fault")
        target = str(call.arguments.get("target") or turn.active_target or "").strip()[:80]
        spatial = getattr(host, "spatial", None)
        plan_fn = getattr(spatial, "plan_navigation", None) if spatial is not None else None
        if not callable(plan_fn):
            return {
                "target": target or None,
                "proposal": False,
                "reason": "spatial_planner_unavailable",
                "pickup_authorized": False,
                "verified_motion": False,
            }
        route_res, _obj_target, _search_res = plan_fn(
            robot_id,
            label=target or None,
            session_id=f"brain-{robot_id}",
            turn_id=f"turn-{turn.turn_generation}",
        )
        route_status = getattr(route_res, "status", "unknown")
        route_reason = getattr(route_res, "reason", None)
        out: dict[str, object] = {
            "target": target or None,
            "proposal": True,
            "route_status": route_status,
            "route_reason": route_reason,
            "pickup_authorized": False,
            "verified_motion": False,
        }
        coordinator = getattr(host, "coordinator", None)
        navigate_fn = getattr(coordinator, "navigate", None) if coordinator is not None else None
        if (
            route_status == "planned"
            and callable(navigate_fn)
            and approach_motion_ready(host, robot_id)
            and not host_stopped(host, robot_id)
            and state.last_safety_fault is None
        ):
            try:
                job = navigate_fn(
                    robot_id,
                    label=target or None,
                    session_id=f"brain-{robot_id}",
                    turn_id=f"turn-{turn.turn_generation}",
                )
                out["dispatched"] = True
                out["job_id"] = getattr(job, "id", None)
                out["job_state"] = getattr(job, "state", None)
            except Exception as exc:
                out["dispatched"] = False
                out["dispatch_error"] = str(exc)[:160]
        return out

    return ActiveToolRegistry({
        "look": handle_look,
        "recall": handle_recall,
        "express": handle_express,
        "remind": handle_remind,
        "idea": handle_idea,
        "approach": handle_approach,
    })


def record_brief_outcome(
    host: Any,
    robot_id: str,
    *,
    turn: InteractionTurn,
    action: str,
    outcome: str,
    revision: int,
) -> None:
    recorder = getattr(host.memory, "record_outcome", None)
    if not callable(recorder):
        return
    # Strictly metadata only: never persist raw transcripts, audio, or images.
    label = turn.active_target or ("directed" if turn.is_directed else "event")
    cue = f"{turn.role}:{label}".strip()[:64]
    try:
        recorder(
            robot_id,
            revision=max(0, int(revision)),
            cue=cue,
            chosen_action=action[:40],
            outcome=outcome[:40],
        )
    except Exception:
        pass
    if action == "speak" and outcome == "spoken":
        set_habit = getattr(host.memory, "set_habit", None)
        if callable(set_habit):
            try:
                set_habit(
                    robot_id,
                    "last_response_style",
                    {"role": turn.role, "outcome": outcome},
                    source="confirmed_outcome",
                )
            except Exception:
                pass


def record_feedback_learning(
    host: Any,
    robot_id: str,
    *,
    event_id: str,
    feedback: str,
) -> None:
    """Hook confirmed operator feedback into learned habits & semantic consolidation."""
    memory = getattr(host, "memory", None)
    if memory is None:
        return
    lowered = feedback.casefold()
    set_habit = getattr(memory, "set_habit", None)
    if callable(set_habit):
        signal = (
            "positive"
            if any(w in lowered for w in ("good", "nice", "helpful", "thanks", "great"))
            else (
                "negative"
                if any(w in lowered for w in ("too much", "stop", "bad", "annoying", "less"))
                else "neutral"
            )
        )
        try:
            set_habit(
                robot_id,
                "feedback_signal",
                {"signal": signal, "event_id": event_id[:64]},
                source="operator_feedback",
            )
        except Exception:
            pass
    consolidate = getattr(memory, "consolidate_semantic_fact", None)
    if callable(consolidate):
        consent_epoch = int(getattr(host.settings, "voice_memory_consent_generation", 0))
        try:
            consolidate(
                robot_id,
                fact_key=f"feedback_{event_id[:24]}".lower().replace("-", "_"),
                predicate="operator_feedback",
                value=feedback[:160],
                source_event_ids=[event_id],
                confidence=0.9,
                consent_epoch=consent_epoch,
                verified_at=time.time(),
            )
        except Exception:
            pass


async def run_brain_turn(
    host: Any,
    robot_id: str,
    turn: InteractionTurn,
    *,
    chat: Any = None,
    max_tool_rounds: int = 2,
) -> BrainDecision:
    """Execute one unified TurnState + ActiveToolRegistry + chat.decide() turn."""
    if robot_id not in host.states:
        raise KeyError(f"Unknown robot_id: {robot_id}")
    if type(max_tool_rounds) is not int or max_tool_rounds < 0:
        raise ValueError("max_tool_rounds must be a non-negative integer")
    robot = host.settings.robot(robot_id)
    turn_state = host.turn_states[robot_id]
    if turn.priority == PRIORITY_STOP or host_stopped(host, robot_id):
        snap = turn_state.on_stop()
        return BrainDecision(
            action="silence", active_target=snap.active_target, turn_generation=snap.value,
        )
    if not turn.is_directed and (
        host.is_quiet(robot_id)
        or host._quiet_hours_active()
        or host._timed_quiet_active(robot_id)
    ):
        record_brief_outcome(
            host, robot_id, turn=turn, action="silence", outcome="blocked_quiet", revision=0,
        )
        return BrainDecision(
            action="silence",
            active_target=turn_state.active_target,
            turn_generation=turn_state.generation,
        )
    if turn.turn_generation > 0 and turn.turn_generation == turn_state.generation:
        start_gen = turn_state.generation
        active_target = turn.active_target or turn_state.active_target
    else:
        snap = turn_state.advance(
            priority=turn.priority,
            active_target=turn.active_target,
            preserve_target=True,
        )
        start_gen = snap.value
        active_target = snap.active_target
    active_turn = InteractionTurn(
        robot_id=robot_id,
        turn_generation=start_gen,
        role=turn.role,
        text=turn.text,
        priority=turn.priority,
        active_target=active_target,
        is_directed=turn.is_directed,
    )
    _character, _prefs, _habits, behavior_rev = host._load_effective_behavior(robot_id)
    constraints = load_behavior_constraints(host, robot_id)
    endpoint_url = host.settings.model_endpoint_url
    local_model = is_local_endpoint(endpoint_url)

    # Q21: When endpoint is remote and the user clearly asks about saved local
    # memory, answer strictly from local SQLite without touching the remote API.
    if not local_model and active_turn.is_directed and _looks_like_memory_recall(active_turn.text):
        try:
            local_data = _execute_local_recall(host, robot_id, {"op": "search"}, active_turn)
            reply_text = _synthesize_local_recall_reply(local_data)
        except Exception as exc:
            reply_text = f"Local memory is unavailable right now ({type(exc).__name__})."
        max_chars = getattr(constraints, "max_utterance_chars", None)
        if type(max_chars) is int and max_chars > 0:
            reply_text = reply_text[:max_chars]
        stop_gen = host.conversation.stop_generation

        def still_valid_local() -> bool:
            return (
                not host._closed
                and turn_state.generation == start_gen
                and host.conversation.stop_generation == stop_gen
                and not host_stopped(host, robot_id)
            )

        sent = False
        if still_valid_local():
            sent = await host.conversation.say_proactive(
                robot,
                reply_text,
                permission_check=still_valid_local,
                deliberate=True,
            )
        # Never append Q21 local-recall replies into history visible to remote endpoints.
        if local_model:
            _append_conversation_history(host, robot_id, role="user", text=active_turn.text)
            if sent:
                _append_conversation_history(host, robot_id, role="assistant", text=reply_text)
        record_brief_outcome(
            host, robot_id, turn=active_turn, action="speak",
            outcome="local_recall_spoken" if sent else "local_recall_suppressed",
            revision=behavior_rev,
        )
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
    registry = host._build_active_tool_registry(robot_id)
    tool_summaries: list[dict[str, object]] = []

    def _build_context() -> dict[str, object]:
        return build_working_context(
            host,
            robot_id,
            role=active_turn.role,
            text=active_turn.text,
            active_target=active_turn.active_target,
            is_directed=active_turn.is_directed,
            turn_generation=start_gen,
            tool_summaries=tool_summaries,
        )

    decision = await decide_fn(
        _build_context(), registry.available, turn_generation=start_gen,
    )
    if turn_state.generation != start_gen:
        record_brief_outcome(
            host, robot_id, turn=active_turn, action="silence",
            outcome="cancelled_barge_in", revision=behavior_rev,
        )
        return BrainDecision(
            action="silence",
            active_target=turn_state.active_target,
            turn_generation=turn_state.generation,
        )
    executed_tools = False
    for _round in range(max_tool_rounds):
        if decision.action != "tool" or not decision.tool_calls:
            break
        executed_tools = True
        motion_ready = approach_motion_ready(host, robot_id)
        results = await registry.execute_batch(
            decision.tool_calls,
            active_turn,
            turn_state,
            endpoint_url=endpoint_url,
            motion_ready=motion_ready,
        )
        if turn_state.generation != start_gen:
            record_brief_outcome(
                host, robot_id, turn=active_turn, action="tool",
                outcome="cancelled_barge_in", revision=behavior_rev,
            )
            return BrainDecision(
                action="silence",
                active_target=turn_state.active_target,
                turn_generation=turn_state.generation,
            )
        # Q21: If a remote endpoint turn invoked recall, synthesize and return
        # locally so recalled memories never transit the remote endpoint.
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
                break
        for res in results:
            entry: dict[str, object] = {
                "call_id": res.call_id,
                "name": res.name,
                "ok": res.ok,
                "pickup_authorized": False,
                "verified_motion": False,
            }
            if res.error:
                entry["error"] = res.error
            hide_data = res.local_only or (
                not local_model
                and res.name in {"recall", "remind", "idea"}
            )
            if not hide_data:
                entry["data"] = dict(res.data)
            tool_summaries.append(entry)
        decision = await decide_fn(
            _build_context(), registry.available, turn_generation=start_gen,
        )
        if turn_state.generation != start_gen:
            record_brief_outcome(
                host, robot_id, turn=active_turn, action="tool",
                outcome="cancelled_barge_in", revision=behavior_rev,
            )
            return BrainDecision(
                action="silence",
                active_target=turn_state.active_target,
                turn_generation=turn_state.generation,
            )
    if decision.mood and decision.mood != "none":
        cue = host._head_face_event(robot_id)
        event = model_mood_event(decision.mood)
        if cue is not None and event is not None:
            try:
                await cue(event)
            except (HeadError, OSError, TimeoutError, asyncio.TimeoutError):
                pass
    speak_text = decision.text.strip()
    max_chars = getattr(constraints, "max_utterance_chars", None)
    if speak_text and type(max_chars) is int and max_chars > 0:
        speak_text = speak_text[:max_chars]
    outcome_label = "silence"
    if decision.action == "speak" and speak_text:
        stop_gen = host.conversation.stop_generation

        def still_valid() -> bool:
            return (
                not host._closed
                and turn_state.generation == start_gen
                and host.conversation.stop_generation == stop_gen
                and not host_stopped(host, robot_id)
                and not host._quiet_hours_active()
                and not host._timed_quiet_active(robot_id)
                and (active_turn.is_directed or not host.is_quiet(robot_id))
            )

        if still_valid():
            sent = await host.conversation.say_proactive(
                robot,
                speak_text,
                permission_check=still_valid,
                deliberate=active_turn.is_directed,
            )
            outcome_label = "spoken" if sent else "suppressed"
        else:
            outcome_label = "suppressed"
    elif executed_tools:
        outcome_label = "tool_only"
    if active_turn.is_directed:
        _append_conversation_history(host, robot_id, role="user", text=active_turn.text)
        if outcome_label == "spoken" and speak_text:
            _append_conversation_history(host, robot_id, role="assistant", text=speak_text)
    resolved = BrainDecision(
        action=decision.action,
        text=speak_text,
        mood=decision.mood,
        tool_calls=decision.tool_calls,
        active_target=decision.active_target or active_turn.active_target,
        turn_generation=start_gen,
    )
    record_brief_outcome(
        host, robot_id, turn=active_turn, action=resolved.action,
        outcome=outcome_label, revision=behavior_rev,
    )
    return resolved


def maybe_schedule_standing_intent_match(
    host: Any, robot_id: str, cue_text: str, *, event_id: str | None = None,
) -> None:
    if host._closed or host.memory is None:
        return
    list_fn = getattr(host.memory, "list_standing_intents", None)
    if not callable(list_fn):
        return
    cue_tokens = intent_tokens(cue_text)
    if not cue_tokens:
        return
    try:
        armed = list_fn(robot_id, states=("armed",))
    except Exception:
        return
    matched = any(
        (q := intent_tokens(it.trigger_query)) and q.issubset(cue_tokens)
        for it in armed
    )
    if not matched:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(
        host._match_and_deliver_standing_intents(
            robot_id, cue_text, event_id=event_id,
        )
    )
    host._register_owned_task(
        task,
        robot_id=robot_id,
        kind="standing_intent",
        generation=host.states[robot_id].generation,
        record_errors=False,
    )


async def match_and_deliver_standing_intents(
    host: Any,
    robot_id: str,
    cue_text: str,
    *,
    event_id: str | None = None,
    now: float | None = None,
) -> list[str]:
    """Match armed standing intents against a fresh cue and deliver via atomic CAS."""
    if host._closed or robot_id not in host.states or host.memory is None:
        return []
    expire_fn = getattr(host.memory, "expire_due_intents", None)
    list_fn = getattr(host.memory, "list_standing_intents", None)
    if not (callable(expire_fn) and callable(list_fn)):
        return []

    def _current_ts() -> float:
        return time.time() if now is None else float(now)

    expire_fn(robot_id, now=_current_ts())
    cue_tokens = intent_tokens(cue_text)
    if not cue_tokens:
        return []
    armed = list_fn(robot_id, states=("armed",))
    robot = host.settings.robot(robot_id)
    state = host.states[robot_id]
    delivered_ids: list[str] = []

    def _blocked(deadline_at: float | None) -> bool:
        current_ts = _current_ts()
        return (
            host._closed
            or not host.voice_monitor_ready
            or host.is_quiet(robot_id)
            or host._quiet_hours_active()
            or host._timed_quiet_active(robot_id)
            or state.last_safety_fault is not None
            or host_stopped(host, robot_id)
            or (deadline_at is not None and deadline_at <= current_ts)
        )

    for intent in armed:
        query_tokens = intent_tokens(intent.trigger_query)
        if not query_tokens or not query_tokens.issubset(cue_tokens):
            continue
        attempt_id = f"att_{uuid.uuid4().hex[:12]}"
        claimed = host.memory.claim_standing_intent(intent.id, attempt_id, now=_current_ts())
        if claimed is None:
            continue
        if _blocked(claimed.deadline_at):
            host.memory.release_standing_intent_claim(
                intent.id, attempt_id, now=_current_ts(),
            )
            continue
        try:
            sent = await host.conversation.say_proactive(
                robot,
                claimed.message,
                permission_check=lambda d=claimed.deadline_at: not _blocked(d),
                deliberate=False,
            )
        except asyncio.CancelledError:
            host.memory.mark_standing_intent_ambiguous(
                intent.id, attempt_id, now=_current_ts(),
            )
            raise
        except Exception:
            host.memory.mark_standing_intent_ambiguous(
                intent.id, attempt_id, now=_current_ts(),
            )
            continue
        if sent:
            speaker_confirmed = bool(
                getattr(host.conversation.speaker, "last_playback_confirmed", False)
            )
            if speaker_confirmed:
                host.memory.mark_standing_intent_delivered(
                    intent.id, attempt_id, now=_current_ts(),
                )
                delivered_ids.append(intent.id)
            else:
                # Bytes transmitted without head playback confirmation -> Q8 check-in path.
                host.memory.mark_standing_intent_ambiguous(
                    intent.id, attempt_id, now=_current_ts(),
                )
        else:
            host.memory.release_standing_intent_claim(
                intent.id, attempt_id, now=_current_ts(),
            )
    return delivered_ids


async def check_ambiguous_standing_intents(
    host: Any, robot_id: str, *, now: float | None = None,
) -> list[str]:
    """Allow at most one discreet check-in for an ambiguous standing intent (Q8)."""
    if host._closed or robot_id not in host.states or host.memory is None:
        return []
    list_fn = getattr(host.memory, "list_standing_intents", None)
    checkin_fn = getattr(host.memory, "record_standing_intent_checkin", None)
    if not (callable(list_fn) and callable(checkin_fn)):
        return []

    def _current_ts() -> float:
        return time.time() if now is None else float(now)

    robot = host.settings.robot(robot_id)
    state = host.states[robot_id]

    def _blocked(deadline_at: float | None) -> bool:
        current_ts = _current_ts()
        return (
            host._closed
            or not host.voice_monitor_ready
            or host.is_quiet(robot_id)
            or host._quiet_hours_active()
            or host._timed_quiet_active(robot_id)
            or state.last_safety_fault is not None
            or host_stopped(host, robot_id)
            or (deadline_at is not None and deadline_at <= current_ts)
        )

    checked_in: list[str] = []
    for intent in list_fn(robot_id, states=("ambiguous",)):
        if intent.checkin_count > 0 or _blocked(intent.deadline_at):
            continue
        if not checkin_fn(intent.id, now=_current_ts()):
            continue
        try:
            sent = await host.conversation.say_proactive(
                robot,
                _DISCREET_CHECKIN_MESSAGE,
                permission_check=lambda d=intent.deadline_at: not _blocked(d),
                deliberate=False,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            sent = False
        recorder = getattr(host.memory, "record_outcome", None)
        if callable(recorder):
            try:
                recorder(
                    robot_id,
                    revision=0,
                    cue="reminder:ambiguous_checkin",
                    chosen_action="checkin",
                    outcome="spoken" if sent else "suppressed",
                )
            except Exception:
                pass
        if sent:
            checked_in.append(intent.id)
    return checked_in
