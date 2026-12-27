"""Cohesive single-pet brain turn, active tools, standing intents, and check-ins.

Extracted from `pet.py` so `PetController` stays a clean delegation surface while
keeping hardware safety, privacy fences, and atomic SQLite CAS checks explicit.
"""
from __future__ import annotations

import asyncio
import re
import time
import unicodedata
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from .brain_arbiter import PRIORITY_STOP
from .config import is_local_endpoint
from .expression_policy import model_mood_event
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


def intent_tokens(text: str) -> frozenset[str]:
    if not isinstance(text, str):
        return frozenset()
    normalized = unicodedata.normalize("NFC", text).casefold()
    return frozenset(_INTENT_TOKEN_RE.findall(normalized))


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
    character, prefs, habits, _rev = host._load_effective_behavior(robot_id)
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
        effective_preferences=prefs,
        learned_habits=habits,
    )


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
        mm = host.multimodal
        if mm is not None:
            hub = getattr(mm, "hub", None)
            frames = getattr(hub, "frames", {}).get(robot_id, ()) if hub is not None else ()
            if frames:
                latest = frames[-1]
                return {
                    "source": "multimodal_hub",
                    "target": focus or None,
                    "captured": True,
                    "received_at": float(getattr(latest, "received_at", 0.0)),
                    "verified_motion": False,
                }
        head = host.heads.get(robot_id)
        snapshot_fn = getattr(head, "snapshot", None) if head is not None else None
        if not callable(snapshot_fn):
            raise RuntimeError("camera_unavailable")
        jpeg = await snapshot_fn()
        return {
            "source": "head_snapshot",
            "target": focus or None,
            "captured": bool(jpeg),
            "bytes": len(jpeg) if isinstance(jpeg, (bytes, bytearray)) else 0,
            "verified_motion": False,
        }

    async def handle_recall(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        if not is_local_endpoint(endpoint_url):
            return {
                "local_only": True,
                "privacy_fenced": True,
                "memories": [],
                "standing_intents": [],
                "sightings": [],
            }
        if (
            host.settings.mode == "hardware"
            and not host.settings.voice_memory_tools_enabled
        ):
            raise RuntimeError("memory_consent_disabled")
        query = str(
            call.arguments.get("query") or turn.active_target or turn.text
        ).strip()[:240]
        own_only = not bool(getattr(host.settings, "fleet_text_sharing_enabled", False))
        memories: list[dict[str, object]] = []
        if query and hasattr(host.memory, "search"):
            rows = host.memory.search(robot_id, query, own_only=own_only, limit=5)
            memories = [
                {
                    "event_id": r.event_id,
                    "kind": r.kind,
                    "summary": r.summary[:200],
                }
                for r in rows
            ]
        intents: list[dict[str, object]] = []
        if hasattr(host.memory, "list_standing_intents"):
            intents = [
                {
                    "id": it.id,
                    "trigger_query": it.trigger_query,
                    "message": it.message,
                    "state": it.state,
                }
                for it in host.memory.list_standing_intents(
                    robot_id, states=("armed", "claimed", "ambiguous"),
                )
            ]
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
            "memories": memories,
            "standing_intents": intents,
            "sightings": sightings,
        }

    async def handle_express(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        mood = str(call.arguments.get("mood") or "neutral").strip().casefold()
        event = model_mood_event(mood) or "mood:neutral"
        cue = host._head_face_event(robot_id)
        if cue is None:
            return {"mood": mood, "sent": False, "reason": "face_unavailable"}
        try:
            await cue(event)
        except (HeadError, OSError, TimeoutError, asyncio.TimeoutError):
            return {"mood": mood, "sent": False, "reason": "face_error"}
        return {"mood": mood, "sent": True, "event": event}

    async def handle_remind(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        if not turn.is_directed:
            raise RuntimeError("remind_requires_directed_user_request")
        op = str(call.arguments.get("op") or "create").strip().casefold()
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
            canceled = host.memory.cancel_standing_intent(intent_id)
            return {
                "canceled": canceled is not None,
                "intent_id": intent_id,
                "state": canceled.state if canceled is not None else None,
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
        }

    async def handle_idea(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        summary = str(call.arguments.get("summary") or turn.text).strip()[:240]
        raw_tags = call.arguments.get("context_tags") or ()
        tags = (
            tuple(str(t)[:40] for t in raw_tags if isinstance(t, str) and t.strip())
            if isinstance(raw_tags, (list, tuple)) else ()
        )
        saved = host.memory.save_idea(robot_id, summary, context_tags=tags)
        return {"saved": True, "idea_id": saved.id, "state": saved.state}

    async def handle_approach(call: ToolCall, turn: InteractionTurn) -> Mapping[str, object]:
        if not approach_motion_ready(host, robot_id):
            raise RuntimeError("approach_requires_active_motion_and_pose")
        if host_stopped(host, robot_id) or state.last_safety_fault is not None:
            raise RuntimeError("approach_preempted_by_stop_or_fault")
        target = str(call.arguments.get("target") or turn.active_target or "").strip()[:80]
        spatial = getattr(host, "spatial", None)
        plan_fn = getattr(spatial, "plan_navigation", None) if spatial is not None else None
        if callable(plan_fn):
            route_res, _obj_target, _search_res = plan_fn(
                robot_id,
                label=target or None,
                session_id=f"brain-{robot_id}",
                turn_id=f"turn-{turn.turn_generation}",
            )
            return {
                "target": target or None,
                "proposal": True,
                "route_status": getattr(route_res, "status", "unknown"),
                "route_reason": getattr(route_res, "reason", None),
                "pickup_authorized": False,
                "verified_motion": False,
            }
        return {
            "target": target or None,
            "proposal": False,
            "reason": "spatial_planner_unavailable",
            "pickup_authorized": False,
            "verified_motion": False,
        }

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
    state = host.states[robot_id]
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
    character, prefs, habits, behavior_rev = host._load_effective_behavior(robot_id)
    endpoint_url = host.settings.model_endpoint_url
    active_chat = chat if chat is not None else host.conversation.chat
    decide_fn = getattr(active_chat, "decide", None)
    if not callable(decide_fn):
        raise RuntimeError("Active chat adapter does not implement decide()")
    registry = host._build_active_tool_registry(robot_id)
    tool_summaries: list[dict[str, object]] = []
    local_model = is_local_endpoint(endpoint_url)
    mac_attention = getattr(host, "mac_attention", {}).get(robot_id)
    active_ideas: list[dict[str, object]] = []
    if local_model and host.memory is not None:
        expire_ideas = getattr(host.memory, "expire_ideas", None)
        list_ideas = getattr(host.memory, "list_active_ideas", None)
        if callable(expire_ideas):
            try:
                expire_ideas(robot_id)
            except Exception:
                pass
        if callable(list_ideas):
            try:
                active_ideas = [
                    {"id": idea.id, "summary": idea.summary[:160]}
                    for idea in list_ideas(robot_id)[:5]
                ]
            except Exception:
                active_ideas = []

    def _build_context() -> dict[str, object]:
        raw: dict[str, object] = {
            "robot_id": robot_id,
            "role": active_turn.role,
            "text": active_turn.text,
            "active_target": active_turn.active_target,
            "is_directed": active_turn.is_directed,
            "deep_focus": state.deep_focus,
            "character": character,
            "preferences": list(prefs),
            "turn_generation": start_gen,
        }
        if mac_attention is not None:
            raw["mac_attention_advisory"] = mac_attention.as_advisory_dict()
        if habits and local_model:
            raw["habits"] = list(habits)
        if active_ideas and local_model:
            raw["ideas"] = list(active_ideas)
        if tool_summaries:
            raw["tool_results"] = list(tool_summaries)
        return redact_context_for_endpoint(raw, endpoint_url=endpoint_url)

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
                host, robot_id, turn=active_turn, action="silence",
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
    outcome_label = "silence"
    if decision.action == "speak" and decision.text.strip():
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
                decision.text.strip(),
                permission_check=still_valid,
                deliberate=active_turn.is_directed,
            )
            outcome_label = "spoken" if sent else "suppressed"
        else:
            outcome_label = "suppressed"
    elif executed_tools:
        outcome_label = "tool_only"
    resolved = BrainDecision(
        action=decision.action,
        text=decision.text,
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
            host.memory.mark_standing_intent_delivered(
                intent.id, attempt_id, now=_current_ts(),
            )
            delivered_ids.append(intent.id)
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
