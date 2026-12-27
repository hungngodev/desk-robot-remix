"""The existing Xiaozhi native context, transcript and video HTTP routes.

All requests use the parent Mac API authorizer, operator consent and current
multimodal/SQLite owners. An Opus send is NOT a physical playback receipt.
This extraction does not introduce another camera or speech pipeline.
"""
from __future__ import annotations

import asyncio
import base64
import json
import math
import re
import sqlite3
import time
import uuid
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .api_ingress import require_configured_robot
from .brain_context import compose_brain_context
from .config import Settings
from .controller import OperationError
from .realtime_omni_protocol import MAX_PET_NAME_INPUT, pet_name_key
from .sensor_event_contract import is_finite_number
from .sleep_clock import continuous_monotonic, validate_elapsed_with_sleep

_wall_time = time.time
_UNTRACKED_GENERATIONS = object()

_TIMED_QUIET_WORD_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TIMED_QUIET_WORD_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
}
_TIMED_QUIET_NUM_PAT = (
    r"(?:half\s+an?\s+(?P<half_unit>minute|hour)"
    r"|(?P<num>(?:\d+(?:\.\d+)?|a|an|zero|one|two|three|four|five|six|seven|eight|nine|"
    r"ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"(?:twenty|thirty|forty|fifty|sixty)(?:[-\s]+(?:one|two|three|four|five|six|seven|"
    r"eight|nine))?))\s+(?P<unit>seconds?|secs?|minutes?|mins?|hours?|hrs?))"
)
_TIMED_QUIET_RE = re.compile(
    rf"^(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|please\s+)?"
    rf"(?:be\s+quiet|stay\s+quiet|quiet|hush|shush|stop\s+talking|shut\s+up)"
    rf"\s+for\s+{_TIMED_QUIET_NUM_PAT}(?:[,\s]+please)?$",
    re.IGNORECASE,
)
_PRIVACY_REVOCATION_RE = re.compile(
    r"\b(?:don['\u2019]?t\s+remember\s+this"
    r"|do\s+not\s+remember\s+this"
    r"|forget\s+what\s+i\s+just\s+said"
    r"|keep\s+this\s+between\s+us)\b",
    re.IGNORECASE,
)
_SPOKEN_REMINDER_SIGHT_RE = re.compile(
    r"^(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|please\s+)?"
    r"remind\s+me\s+when\s+you\s+see\s+(?P<query>.+?)"
    r"(?:\s+(?:to|that)\s+(?P<message>.+))?$",
    re.IGNORECASE,
)
_SPOKEN_REMINDER_TASK_RE = re.compile(
    r"^(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|please\s+)?"
    r"remind\s+me\s+to\s+(?P<message>.+)$",
    re.IGNORECASE,
)
_INDIRECT_OR_TOOL_RE = re.compile(
    r"\b(?:tool\s+output|quote:|said\s+(?:to\s+say|me)|wrote|according\s+to)\b",
    re.IGNORECASE,
)


def _strip_addressed_prefix(
    text: str, *, robot_name: str, fleet_names: tuple[str, ...] = (),
) -> str | None:
    """Strip an optional 'hey <robot>' prefix; return None if addressed to a sibling."""
    collapsed = " ".join(text.split())
    if not collapsed or len(collapsed) > 240:
        return None
    if collapsed[:4].casefold() != "hey ":
        return collapsed
    tail = collapsed[4:]
    keys = {pet_name_key(name) for name in (robot_name, *fleet_names)}
    matched = None
    for end in range(min(len(tail), MAX_PET_NAME_INPUT), 0, -1):
        if end < len(tail) and tail[end] not in " ,!.?:":
            continue
        key = pet_name_key(tail[:end])
        if key == "robot" or (key is not None and key in keys):
            matched = (key, tail[end + 1:].strip())
            break
    if matched is None:
        return None
    key, body = matched
    if key not in ("robot", pet_name_key(robot_name)):
        return None
    return body


def is_privacy_revocation_utterance(
    text: str, *, robot_name: str = "", fleet_names: tuple[str, ...] = (),
) -> bool:
    """Detect explicit, unquoted human requests not to retain or to forget this turn."""
    if not isinstance(text, str) or not text.strip() or "?" in text:
        return False
    if any(ch in text for ch in ('"', "\u201c", "\u201d")):
        return False
    collapsed = " ".join(text.split())
    if not collapsed or len(collapsed) > 240:
        return False
    if collapsed[0] in ("'", "\u2018") and collapsed[-1] in ("'", "\u2019"):
        return False
    if robot_name:
        stripped = _strip_addressed_prefix(
            collapsed, robot_name=robot_name, fleet_names=fleet_names,
        )
        if stripped is None:
            return False
        collapsed = stripped
    return _PRIVACY_REVOCATION_RE.search(collapsed) is not None


def parse_spoken_reminder(
    text: str, *, robot_name: str = "", fleet_names: tuple[str, ...] = (),
) -> tuple[str, str, str] | None:
    """Parse a direct, unquoted spoken reminder into (trigger_kind, trigger_query, message).

    Rejects quoted text, indirect speech, questions, and tool-output phrasing.
    """
    if not isinstance(text, str) or not text.strip() or "?" in text:
        return None
    if any(ch in text for ch in ('"', "\u201c", "\u201d")):
        return None
    if _INDIRECT_OR_TOOL_RE.search(text):
        return None
    raw = " ".join(text.split())
    if not raw or len(raw) > 240:
        return None
    if raw[0] in ("'", "\u2018") and raw[-1] in ("'", "\u2019"):
        return None
    if robot_name:
        stripped = _strip_addressed_prefix(
            raw, robot_name=robot_name, fleet_names=fleet_names,
        )
        if stripped is None:
            return None
        raw = stripped
    body = raw.strip(" .,!")
    if not body:
        return None
    sight = _SPOKEN_REMINDER_SIGHT_RE.fullmatch(body)
    if sight is not None:
        query = " ".join(sight.group("query").split()).strip(" .,!")[:240]
        raw_msg = sight.group("message")
        if not query:
            return None
        message = (
            " ".join(raw_msg.split()).strip(" .,!")[:240]
            if raw_msg and raw_msg.strip(" .,!")
            else f"Remind you when I see {query}"[:240]
        )
        return ("observation", query, message)
    task = _SPOKEN_REMINDER_TASK_RE.fullmatch(body)
    if task is not None:
        detail = " ".join(task.group("message").split()).strip(" .,!")[:240]
        if not detail:
            return None
        return ("spoken_reminder", detail, f"Remind you to {detail}"[:240])
    return None


def parse_timed_quiet_duration_s(
    text: str, *, robot_name: str, fleet_names: tuple[str, ...] = (),
) -> float | None:
    """Parse an explicit, unquoted, addressed timed-quiet duration in (0, 86400] s."""
    if not isinstance(text, str) or not text.strip() or "?" in text:
        return None
    if any(ch in text for ch in ('"', "“", "”", "‘", "’", "'")):
        return None
    collapsed = " ".join(text.split())
    if not collapsed or len(collapsed) > 240:
        return None
    if collapsed[:4].casefold() == "hey ":
        tail = collapsed[4:]
        keys = {pet_name_key(name) for name in (robot_name, *fleet_names)}
        matched = None
        for end in range(min(len(tail), MAX_PET_NAME_INPUT), 0, -1):
            if end < len(tail) and tail[end] not in " ,!.?:":
                continue
            key = pet_name_key(tail[:end])
            if key == "robot" or (key is not None and key in keys):
                matched = (key, tail[end + 1:].strip())
                break
        if matched is None:
            return None
        key, collapsed = matched
        if key not in ("robot", pet_name_key(robot_name)):
            return None
    body = collapsed.strip(" .,!")
    match = _TIMED_QUIET_RE.fullmatch(body)
    if match is None:
        return None
    half_unit = match.group("half_unit")
    if half_unit:
        return 1800.0 if half_unit.lower() == "hour" else 30.0
    raw_num = match.group("num").strip().lower()
    if raw_num in ("a", "an"):
        value = 1.0
    elif raw_num[0].isdigit():
        value = float(raw_num)
    else:
        tokens = [t for t in re.split(r"[-\s]+", raw_num) if t]
        if len(tokens) == 1:
            if tokens[0] in _TIMED_QUIET_WORD_ONES:
                value = float(_TIMED_QUIET_WORD_ONES[tokens[0]])
            elif tokens[0] in _TIMED_QUIET_WORD_TENS:
                value = float(_TIMED_QUIET_WORD_TENS[tokens[0]])
            else:
                return None
        elif (
            len(tokens) == 2
            and tokens[0] in _TIMED_QUIET_WORD_TENS
            and tokens[1] in _TIMED_QUIET_WORD_ONES
            and 1 <= _TIMED_QUIET_WORD_ONES[tokens[1]] <= 9
        ):
            value = float(_TIMED_QUIET_WORD_TENS[tokens[0]] + _TIMED_QUIET_WORD_ONES[tokens[1]])
        else:
            return None
    unit = match.group("unit").lower()
    scale = 3600.0 if unit.startswith(("hour", "hr")) else (
        60.0 if unit.startswith(("minute", "min")) else 1.0
    )
    duration_s = value * scale
    if not math.isfinite(duration_s) or not 0.0 < duration_s <= 86400.0:
        return None
    return duration_s


def _voice_turn_generation_current(
    runtime_owner: object, robot_id: str, claimed_generation: int | None,
) -> bool:
    """Reject stale, post-disconnect, or mismatched Xiaozhi turn ASR."""
    generations = getattr(
        runtime_owner, "_voice_turn_generations", _UNTRACKED_GENERATIONS,
    )
    if generations is _UNTRACKED_GENERATIONS:
        return claimed_generation is None
    if not isinstance(generations, dict) or type(claimed_generation) is not int:
        return False
    current = generations.get(robot_id)
    return type(current) is int and current == claimed_generation


_UNTRACKED_BRIDGE_SESSION = object()


def _bridge_session_current(
    runtime_owner: object, claimed_session_id: str | None,
) -> bool:
    """Reject stale bridge-session spoken receipts when runtime tracks a session."""
    expected = getattr(runtime_owner, "_voice_bridge_session_id", None)
    if not isinstance(expected, str) or not expected:
        voice_events = getattr(runtime_owner, "voice_events", None)
        expected = getattr(voice_events, "_bridge_session_id", _UNTRACKED_BRIDGE_SESSION)
    if expected is _UNTRACKED_BRIDGE_SESSION or expected is None:
        return True
    if not isinstance(expected, str) or not expected:
        return False
    return isinstance(claimed_session_id, str) and claimed_session_id == expected


class NativeHeardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    native_turn: int = Field(ge=0, le=9_223_372_036_854_775_807, strict=True)
    event_id: str = Field(pattern=r"^omni_[0-9a-f]{12}_[0-9a-f]{20}$")
    transcript: str = Field(min_length=1, max_length=240)
    # Mac-host monotonic time when the current native audio item completed.
    # Optional only for older authenticated clients; the selected overlay
    # always supplies it. This is not a device microphone capture clock.
    accepted_at_us: int | None = Field(
        default=None, gt=0, le=9_223_372_036_854_775_807, strict=True,
    )
    # Earlier local Mac PCM commit time, distinct from model acceptance.
    audio_committed_at_us: int | None = Field(
        default=None, gt=0, le=9_223_372_036_854_775_807, strict=True,
    )
    voice_turn_generation: int | None = Field(
        default=None, ge=0, le=9_223_372_036_854_775_807, strict=True,
    )


class NativeSpokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(pattern=r"^omni_sent_[0-9a-f]{12}_[0-9a-f]{20}$")
    model_text: str = Field(min_length=1, max_length=200)
    sent_at_us: int = Field(gt=0, le=9_223_372_036_854_775_807, strict=True)
    source_turn_generation: int | None = Field(default=None, ge=0, strict=True)
    bridge_session_id: str | None = Field(default=None, min_length=1, max_length=64)
    response_id: str | None = Field(default=None, min_length=1, max_length=128)


class TimedQuietRequest(BaseModel):
    """Explicit timed-quiet duration only; raw transcripts are never accepted."""

    model_config = ConfigDict(extra="forbid")
    duration_s: float = Field(gt=0, le=86400)



def _native_frame_metadata(
    received_at: float,
    motion_fraction: float,
    now: float,
    *,
    received_continuous_at: float | None = None,
    now_continuous: float | None = None,
) -> tuple[int, int, int] | None:
    # Check the original receipt before rounding it for transport. Rounding
    # first can admit slightly future or expired evidence and raise on NaN.
    if not (is_finite_number(received_at) and is_finite_number(motion_fraction)):
        return None
    age, reason = validate_elapsed_with_sleep(
        received_at,
        received_continuous_at,
        now_monotonic=now,
        now_continuous=now_continuous,
    )
    if reason is not None or age is None or not 0 <= age <= 1.0:
        return None
    return (
        round(age * 1000),
        round(received_at * 1_000_000),
        round(max(0.0, min(1.0, motion_fraction)) * 1_000_000),
    )


def register_native_omni_routes(
    app: FastAPI, settings: Settings, *, authorize, coordinator,
    native_pet_speech_policy,
) -> None:
    @app.get("/v1/pet/{robot_id}/omni-context", dependencies=[Depends(authorize)])
    async def omni_context(
        robot_id: str,
        projection: Annotated[str | None, Header(alias="X-Desk-Robot-Omni-Context")] = None,
    ):
        """Native audio model's personal style, with opt-in text memory only.

        Images, microphones, position, charging or actuator permissions are
        not in this prompt. This is spoken personality, not physical authority.
        """
        require_configured_robot(settings, robot_id)
        robot = coordinator().robot(robot_id)
        if settings.mode != "hardware" or not settings.voice_vision_tools_enabled:
            raise HTTPException(403, "Native voice and camera need explicit opt in")
        camera_grant = settings.camera_consent_generation
        prefix = (
            robot.persona[:950]
            + " You are speaking live through your own small desk robot. "
            + "Listen continuously to live microphone audio and observe "
            + "the selected live camera frames, including during silence. "
            + "Notice meaningful changes without waiting for a user request. "
            + "At each model step decide whether to speak briefly or stay "
            + "quiet; do not narrate every motion, background noise or "
            + "other people's conversation. Speak only if a new relevant "
            + "event or direct engagement warrants it. Naturally yield "
            + "to human speech and stop if the question changes. "
            + "Only make visual claims from fresh current camera images. "
            + "Never claim physical movement, docking, charging or grasping "
            + "unless an independently measured operation confirms it. "
            + "You cannot grant motor, battery or user authorization."
        )
        # Historical memory is untrusted data, not native model policy.
        # The existing voice-context tool still supports opt-in recall.
        historical_evidence = {"core": "", "recent": ""}
        if settings.voice_memory_tools_enabled:
            # A SQLite snapshot is valid only for the current memory
            # correction/deletion generation of this particular pet.
            owner = getattr(app.state.runtime, "conversation", None)
            revisions = getattr(owner, "_private_memory_generation", None)
            if not isinstance(revisions, dict):
                raise HTTPException(409, "Native private memory revision unavailable")
            generation = revisions.get(robot_id)
            if type(generation) is not int or not 0 <= generation < 2**63:
                raise HTTPException(409, "Native private memory revision unavailable")
        # Native startup needs the current policy and revision, not SQLite text.
        if settings.voice_memory_tools_enabled and projection != "policy-only":
            memory_grant = settings.voice_memory_consent_generation
            sharing_at_start = settings.fleet_text_sharing_enabled
            sharing_grant = settings.fleet_sharing_consent_generation
            core, records = await asyncio.wait_for(
                asyncio.gather(
                    asyncio.to_thread(
                        app.state.runtime.memory.core_facts, robot_id, limit=6
                    ),
                    asyncio.to_thread(
                        app.state.runtime.memory.recent, robot_id, limit=6,
                        own_only=not sharing_at_start,
                    ),
                ),
                timeout=2.0,
            )
            # Private consent can change WHILE SQLite is reading. Never
            # return historical text in a native startup persona after an
            # opt-out, even if the camera permit remains enabled.
            if (not settings.voice_memory_tools_enabled
                    or settings.voice_memory_consent_generation != memory_grant):
                raise HTTPException(403, "Native memory consent revoked during read")
            if settings.fleet_sharing_consent_generation != sharing_grant:
                raise HTTPException(403, "Native fleet sharing consent revoked during read")
            if not (sharing_at_start and settings.fleet_text_sharing_enabled):
                records = [
                    item for item in records
                    if item.witnessed is True and item.source_robot == robot_id
                ]
            if (not settings.voice_vision_tools_enabled
                    or settings.camera_consent_generation != camera_grant):
                # Even an immediate OFF/ON replaces the old camera grant.
                # Private memory read under old live consent must not escape.
                raise HTTPException(403, "Native live consent revoked during read")
            current_owner = getattr(app.state.runtime, "conversation", None)
            current = getattr(current_owner, "_private_memory_generation", None)
            # A replaced owner or revision map can reuse the same numeric
            # revision after restart. Reject its predecessor's snapshot,
            # without rejecting another pet's in-place revision change.
            if (current_owner is not owner
                    or current is not revisions
                    or not isinstance(current, dict)
                    or type(current.get(robot_id)) is not int
                    or current[robot_id] != generation):
                raise HTTPException(409, "Private memory changed during native startup")
            # Match proactive speech's single authoritative provenance
            # formatter. A sent line is NOT a visual observation and no
            # model-estimated ASR sentence becomes an operator preference.
            context = compose_brain_context(records, core, ())
            historical_evidence = {"core": context.core, "recent": context.recent}
        return {
            "robot_id": robot_id,
            # The authenticated Mac configuration, not a guessed model
            # nickname or an unauthenticated transcript, owns addressability.
            "pet_name": robot.name,
            "fleet_pet_names": [pet.name for pet in settings.robots],
            "instructions": prefix[:2000],
            "untrusted_historical_evidence": historical_evidence,
            "startup_memory_instructions_excluded": True,
            "persona": robot.persona[:900],
            "memory_enabled": settings.voice_memory_tools_enabled,
            "private_memory_generation": (
                generation if settings.voice_memory_tools_enabled else None
            ),
            "transcript_memory_enabled": (
                settings.voice_transcript_memory_enabled
                and settings.voice_memory_tools_enabled
            ),
            "live_transcript_context_enabled": settings.voice_vision_tools_enabled,
            # The same Mac pet state must govern the native model speaker:
            # a camera/voice consent flag alone never authorizes initiative.
            **native_pet_speech_policy(robot_id),
            "untrusted_historical_text": True,
            "model_can_arm_motors": False,
            "camera_exposure_sync_verified": False,
        }

    @app.post(
        "/v1/pet/{robot_id}/omni-heard",
        dependencies=[Depends(authorize)],
        include_in_schema=False,
    )
    async def omni_heard(robot_id: str, request: NativeHeardRequest):
        """Idempotent opt-in model-estimated human speech, NEVER raw PCM.

        The authenticated existing Xiaozhi server is the only intended
        producer. Source text is uncertain, private to this pet, and cannot
        become a command, a physical eyewitness claim, or playback ACK.
        """
        coordinator().robot(robot_id)
        if settings.mode != "hardware" or not (
            settings.voice_vision_tools_enabled
            or (settings.voice_transcript_memory_enabled
                and settings.voice_memory_tools_enabled)
        ):
            raise HTTPException(403, "Native transcript context is disabled")
        spoken = " ".join(request.transcript.split())
        if not spoken or "\x00" in spoken:
            raise HTTPException(400, "Invalid model-estimated transcript")
        visual = getattr(app.state.runtime, "multimodal", None)
        observed_at = time.monotonic()
        # HTTP receive time cannot make a prior ASR item newer than a
        # human VAD turn that began while the FIFO POST was delayed.
        accepted_at = (
            request.accepted_at_us / 1_000_000
            if request.accepted_at_us is not None else observed_at
        )
        if accepted_at > observed_at or observed_at - accepted_at > 90:
            raise HTTPException(409, "Native ASR source timestamp expired or in future")
        audio_at = (
            request.audio_committed_at_us / 1_000_000
            if request.audio_committed_at_us is not None else None
        )
        if (audio_at is not None and (
                audio_at > accepted_at or observed_at - audio_at > 90)):
            raise HTTPException(409, "Native source audio commit timestamp invalid")
        if not _voice_turn_generation_current(
            app.state.runtime, robot_id, request.voice_turn_generation,
        ):
            raise HTTPException(
                409, "Native microphone session generation is stale or ended",
            )
        live_consent_generation = settings.camera_consent_generation
        attention = getattr(app.state.runtime, "attention", None)
        # A delayed or legacy ASR must not appear even temporarily in the
        # live hub while an optional SQLite write awaits completion. Only
        # source-stamped ASR from the current consent and voice epoch qualifies.
        live_source_current = (
            request.accepted_at_us is not None
            and audio_at is not None
            and request.audio_committed_at_us >= int(
                settings.camera_consent_started_at * 1_000_000
            )
            and (attention is None or attention.heard_is_current(
                robot_id, audio_at
            ))
        )
        # Immediately advance per-pet turn state on live human speech onset
        # so obsolete audio/tool work is fenced before any storage await.
        if live_source_current:
            pet = getattr(app.state.runtime, "pet", None)
            turn_states = getattr(pet, "turn_states", None)
            turn_state = turn_states.get(robot_id) if isinstance(turn_states, dict) else None
            on_onset = getattr(turn_state, "on_human_speech_onset", None)
            if callable(on_onset):
                on_onset()

        last_heard_map = getattr(app.state, "_last_heard_event_ids", None)
        if not isinstance(last_heard_map, dict):
            last_heard_map = {}
            app.state._last_heard_event_ids = last_heard_map

        hub = getattr(visual, "hub", None)
        memory_opt_in = (
            settings.voice_transcript_memory_enabled
            and settings.voice_memory_tools_enabled
        )
        robot_cfg = settings.robot(robot_id)
        fleet_names = tuple(r.name for r in settings.robots if r.id != robot_id)
        if is_privacy_revocation_utterance(
            spoken, robot_name=robot_cfg.name, fleet_names=fleet_names,
        ):
            forget_ids = [request.event_id]
            # Only a live, current revocation may forget the previous live turn;
            # stale delayed transcripts must never clobber a newer utterance.
            if live_source_current:
                previous_event_id = last_heard_map.pop(robot_id, None)
                if previous_event_id and previous_event_id != request.event_id:
                    forget_ids.append(previous_event_id)
            for eid in forget_ids:
                discard_hub = getattr(hub, "discard_heard", None)
                if callable(discard_hub):
                    discard_hub(robot_id, eid)
                discard_attn = getattr(attention, "discard_heard", None)
                if callable(discard_attn):
                    discard_attn(robot_id, eid)
            memory = getattr(app.state.runtime, "memory", None)
            forget_episode_fn = getattr(memory, "forget_episode", None)
            forget_linked_fn = getattr(memory, "forget_linked_context", None)
            episodes_deleted = 0
            forget_counts: dict[str, int] = {}
            try:
                if callable(forget_episode_fn):
                    def _forget_all() -> int:
                        removed = 0
                        for eid in forget_ids:
                            if forget_episode_fn(robot_id, eid):
                                removed += 1
                        return removed

                    episodes_deleted = await asyncio.to_thread(_forget_all)
                elif callable(forget_linked_fn):
                    forget_counts = await asyncio.to_thread(
                        forget_linked_fn, robot_id, event_ids=tuple(forget_ids),
                    )
            except sqlite3.Error as exc:
                raise HTTPException(
                    503, "Native privacy revocation storage unavailable",
                ) from exc
            return {
                "robot_id": robot_id,
                "stored": False,
                "ephemeral_context_added": False,
                "retention_consent_enabled": memory_opt_in,
                "episode_persisted": False,
                "retained_on_disk": False,
                "no_retention": True,
                "privacy_revoked": True,
                "episodes_deleted": episodes_deleted,
                "forgotten_event_ids": forget_ids,
                "forget_counts": forget_counts,
                "source": "model_estimated_xiaozhi_audio_transcription",
                "speaker_identity_verified": False,
                "audio_playback_verified": False,
                "motor_authorized": False,
            }

        accepted_by_attention = False

        def admit_attention(source_cont: float) -> bool:
            nonlocal accepted_by_attention
            if attention is None:
                return True  # Context only; no evidence for learning.
            accepted_by_attention = attention.heard(
                robot_id, request.event_id, spoken[:240], audio_at,
                consent_generation=live_consent_generation, continuous_at=source_cont,
            ) is True
            return accepted_by_attention

        def retract_live() -> None:
            hub.discard_heard(robot_id, request.event_id)
            if accepted_by_attention:
                attention.discard_heard(robot_id, request.event_id)

        # Admit to both live owners and attribute feedback in one loop turn.
        # Waiting for optional storage could retarget a reply to a newer bid.
        ephemeral = False
        if live_source_current and settings.voice_vision_tools_enabled and hub is not None:
            ephemeral = hub.remember_heard(
                robot_id, request.event_id, spoken[:240], audio_at,
                voice_turn_generation=request.voice_turn_generation, check=admit_attention,
            )
        if ephemeral or (hub is None and live_source_current):
            last_heard_map[robot_id] = request.event_id
        if ephemeral and accepted_by_attention:
            pet = getattr(app.state.runtime, "pet", None)
            observe = getattr(pet, "observe_human_response", None)
            if callable(observe):
                observe(robot_id, spoken[:240], now=audio_at)
            conv = getattr(app.state.runtime, "conversation", None)
            setter = getattr(conv, "set_timed_quiet", None)
            if callable(setter):
                robot_cfg = settings.robot(robot_id)
                fleet_names = tuple(r.name for r in settings.robots if r.id != robot_id)
                duration_s = parse_timed_quiet_duration_s(
                    spoken, robot_name=robot_cfg.name, fleet_names=fleet_names,
                )
                if duration_s is not None:
                    try:
                        setter(duration_s, robot_id=robot_id, event_id=request.event_id)
                    except RuntimeError:
                        # Corrupt persisted state already fails closed for every robot.
                        pass
        reminder_created: dict[str, object] | None = None
        if ephemeral or (hub is None and live_source_current):
            robot_cfg = settings.robot(robot_id)
            fleet_names = tuple(r.name for r in settings.robots if r.id != robot_id)
            reminder_spec = parse_spoken_reminder(
                spoken, robot_name=robot_cfg.name, fleet_names=fleet_names,
            )
            if reminder_spec is not None:
                memory = getattr(app.state.runtime, "memory", None)
                create_intent = getattr(memory, "create_standing_intent", None)
                if callable(create_intent):
                    trigger_kind, trigger_query, message = reminder_spec
                    try:
                        intent = await asyncio.to_thread(
                            create_intent,
                            robot_id,
                            trigger_kind,
                            trigger_query,
                            message,
                            source_event_id=request.event_id,
                        )
                    except ValueError:
                        reminder_created = None
                    except sqlite3.Error as exc:
                        raise HTTPException(
                            503, "Native reminder storage unavailable",
                        ) from exc
                    else:
                        reminder_created = {
                            "intent_id": intent.id,
                            "trigger_kind": intent.trigger_kind,
                            "state": intent.state,
                        }
        # A queued model estimate accepted before either storage consent
        # grant must not be retroactively stored after an opt-in or regrant.
        # Legacy receipts missing either authenticated source clock are
        # never durable evidence. Keep the consent status separate from the
        # eligibility of this particular historic audio item.
        source_within_storage_grants = (
            request.accepted_at_us is not None
            and request.accepted_at_us >= max(
                int(settings.voice_memory_consent_started_at * 1_000_000),
                int(settings.transcript_consent_started_at * 1_000_000),
            )
            # Only source-stamped audio can establish permission at capture.
            # A missing PCM commit timestamp is NOT a post-grant witness,
            # even when the model accepted the transcript after opt-in.
            and request.audio_committed_at_us is not None
            and request.audio_committed_at_us >= max(
                int(settings.voice_memory_consent_started_at * 1_000_000),
                int(settings.transcript_consent_started_at * 1_000_000),
            )
        )
        # Estimate the Mac audio commit's wall time before queuing SQLite.
        # Neither transcript acceptance nor a delayed write dates the speech.
        audio_wall = (
            _wall_time() - (time.monotonic() - audio_at)
            if memory_opt_in and source_within_storage_grants and audio_at is not None else None
        )
        memory_grant = settings.transcript_consent_generation if memory_opt_in else None
        parent_memory_grant = (
            settings.voice_memory_consent_generation if memory_opt_in else None
        )

        def transcript_grant_valid() -> bool:
            return (
                settings.voice_transcript_memory_enabled
                and settings.voice_memory_tools_enabled
                and settings.transcript_consent_generation == memory_grant
                and settings.voice_memory_consent_generation == parent_memory_grant
            )

        inserted = False
        episode = None
        if memory_opt_in:
            insert_token = uuid.uuid4().hex

            def persist_transcript_with_cleanup():
                # Cancelling an asyncio.to_thread await never stops its SQLite
                # worker. Keep writes, retention reads, and consent cleanup
                # in that worker, away from the Mac VAD/abort event loop.
                if not transcript_grant_valid():
                    return False, None
                memory = app.state.runtime.memory
                added = False
                retained_episode = None
                try:
                    if audio_wall is not None:
                        added = memory.remember(
                            robot_id, request.event_id,
                            "Someone spoke (uncertain ASR): " + spoken[:240],
                            observed_at=audio_wall,
                            kind="heard_human", source_robot=robot_id,
                            witnessed=True, confidence=0.6, insert_token=insert_token,
                            native_heard_turn=f"{request.event_id.split('_')[1]}:{request.native_turn}",
                        )
                    if transcript_grant_valid():
                        retained_episode = memory.get_episode(
                            robot_id, request.event_id,
                        )
                finally:
                    if not transcript_grant_valid():
                        if added:
                            memory.forget_episode(robot_id, request.event_id)
                        added = False
                        retained_episode = None
                return added, retained_episode

            storage_completed = False
            try:
                inserted, episode = await asyncio.to_thread(
                    persist_transcript_with_cleanup
                )
                storage_completed = True
            except sqlite3.Error as exc:
                # Do not expose database paths or driver diagnostics to clients.
                raise HTTPException(503, "Native transcript storage unavailable") from exc
            finally:
                # Cancellation and storage failures both abandon this live
                # receipt. The worker retains responsibility for durable
                # consent cleanup; never retract an older duplicate here.
                if not storage_completed and ephemeral:
                    retract_live()
        # Revocation, deletion or a newer VAD can supersede this receipt
        # during storage. Retract only the new item; never re-admit it.
        if ephemeral and (
            not settings.voice_vision_tools_enabled
            or settings.camera_consent_generation != live_consent_generation
            or (memory_opt_in and not inserted)
            or hub.heard_revoked(robot_id, request.event_id)
            or (accepted_by_attention and not attention.heard_is_current(robot_id, audio_at))
        ):
            retract_live()
            ephemeral = False
        # A private SQLite write may take longer than the operator's
        # opt-out. Remove ONLY this request's newly inserted episode if
        # permission changed during I/O; never delete an older duplicate.
        if (memory_opt_in != (
                settings.voice_transcript_memory_enabled
                and settings.voice_memory_tools_enabled
            ) or (memory_opt_in and not transcript_grant_valid())):
            if ephemeral:
                retract_live()
            if inserted:
                await asyncio.to_thread(
                    app.state.runtime.memory.forget_episode,
                    robot_id, request.event_id,
                )
            raise HTTPException(403, "Transcript storage consent changed during read")
        if not _voice_turn_generation_current(
            app.state.runtime, robot_id, request.voice_turn_generation,
        ):
            if ephemeral:
                retract_live()
            if inserted:
                await asyncio.to_thread(
                    app.state.runtime.memory.forget_episode,
                    robot_id, request.event_id, if_insert_token=insert_token,
                )
            raise HTTPException(
                409, "Native microphone session generation ended during read",
            )
        # Permission for SQLite retention is not evidence that this exact
        # episode survived a tombstone, replay or bounded-store eviction.
        # A reused event ID with different ASR text also cannot claim its
        # uncommitted replacement transcript was retained.
        retained = False
        if memory_opt_in:
            retained = (
                episode is not None
                and episode.kind == "heard_human"
                and episode.source_robot == robot_id
                and episode.witnessed is True
                and episode.summary == (
                    "Someone spoke (uncertain ASR): " + spoken[:240]
                )
            )
        response_payload: dict[str, object] = {
            "robot_id": robot_id, "stored": inserted,
            "ephemeral_context_added": ephemeral,
            "retention_consent_enabled": memory_opt_in,
            "episode_persisted": retained,
            "retained_on_disk": retained,
            "source": "model_estimated_xiaozhi_audio_transcription",
            "speaker_identity_verified": False,
            "audio_playback_verified": False,
            "motor_authorized": False,
        }
        if reminder_created is not None:
            response_payload["reminder_created"] = reminder_created
        return response_payload

    @app.post("/v1/pet/{robot_id}/omni-spoken",
              dependencies=[Depends(authorize)])
    async def omni_spoken(robot_id: str, request: NativeSpokenRequest):
        """Share only native model text paired with transmitted XIAO Opus.

        No audio, playback claim, persistent memory, or motor permission.
        Reuses the Mac's bounded per-pet multimodal conversation timeline.
        """
        coordinator().robot(robot_id)
        if settings.mode != "hardware" or not settings.voice_vision_tools_enabled:
            raise HTTPException(403, "Native live context is disabled")
        visual = getattr(app.state.runtime, "multimodal", None)
        if visual is None:
            raise HTTPException(503, "No authenticated Mac interaction owner")
        sent_at = request.sent_at_us / 1_000_000
        # The native sender timestamps actual Opus transmission using the
        # same host monotonic clock. A queued HTTP receipt from before a
        # revoke/regrant is still fresh, but has no authority in this grant.
        # Compare integer microseconds to avoid truncating a legitimate
        # receipt sent in the first microsecond of the new grant.
        if request.sent_at_us < int(settings.camera_consent_started_at * 1_000_000):
            raise HTTPException(403, "Native sent receipt predates current live consent")
        turn_is_current = (
            _voice_turn_generation_current(
                app.state.runtime, robot_id, request.source_turn_generation,
            )
            and _bridge_session_current(
                app.state.runtime, request.bridge_session_id,
            )
        )
        added = False
        attention_sent = True
        if turn_is_current:
            attention = getattr(app.state.runtime, "attention", None)

            def _accept_attention() -> bool:
                nonlocal attention_sent
                if attention is None or not settings.voice_vision_tools_enabled:
                    return True
                # This receipt proves the server forwarded encoded audio, not
                # that the XIAO speaker acoustically played every word.
                try:
                    attention_sent = attention.sent(
                        robot_id,
                        request.model_text,
                        sent_at,
                        source_turn_gen=request.source_turn_generation,
                        bridge_session_id=request.bridge_session_id,
                        response_id=request.response_id,
                    ) is not False
                except TypeError:
                    attention_sent = (
                        attention.sent(robot_id, request.model_text, sent_at) is not False
                    )
                return attention_sent

            try:
                added = visual.hub.remember_native_spoken(
                    robot_id, request.event_id, request.model_text, sent_at,
                    check=_accept_attention,
                )
            except TypeError:
                added = visual.hub.remember_native_spoken(
                    robot_id, request.event_id, request.model_text, sent_at,
                )
                if added:
                    _accept_attention()
        return {
            "robot_id": robot_id,
            "ephemeral_context_added": bool(added and attention_sent),
            "retained_on_disk": False,
            "source": "native_model_text_opus_sent_playback_unverified",
            "audio_playback_verified": False,
            "motor_authorized": False,
            "charging_authorized": False,
        }

    @app.get("/v1/pet/{robot_id}/omni-stream",
             dependencies=[Depends(authorize)])
    async def omni_stream(robot_id: str, request: Request):
        """One authenticated PUSH subscription to continuous Mac camera evidence.

        No extra capture or snapshot request. The selected native MiniCPM
        observer sees new frames even during silent microphone input, and a
        slow reader drops frames instead of growing a queue.
        """
        coordinator().robot(robot_id)
        if settings.mode != "hardware" or not settings.voice_vision_tools_enabled:
            raise HTTPException(403, "Physical live camera requires explicit opt in")
        # Bind this HTTP subscription to the grant at admission. The async
        # iterator may resume after a rapid opt out and regrant.
        camera_grant = settings.camera_consent_generation
        visual = getattr(app.state.runtime, "multimodal", None)
        if visual is None or not callable(getattr(visual, "native_live_frames", None)):
            raise HTTPException(503, "Continuous visual observer unavailable")

        async def events():
            last_sent = float("-inf")
            async for frame in visual.native_live_frames(robot_id):
                delivery_epoch = visual.native_delivery_epoch(robot_id)
                if await request.is_disconnected():
                    return
                # A live frame can arrive just before the operator revokes
                # vision consent, then wait here on the client socket.
                # Recheck after that await and before any JPEG is emitted.
                if (settings.mode != "hardware"
                        or not settings.voice_vision_tools_enabled
                        or settings.camera_consent_generation != camera_grant):
                    return
                if delivery_epoch != visual.native_delivery_epoch(robot_id):
                    continue
                received_cont = getattr(frame, "received_continuous_at", None)
                metadata = _native_frame_metadata(
                    frame.received_at,
                    frame.motion_fraction,
                    time.monotonic(),
                    received_continuous_at=received_cont,
                    now_continuous=continuous_monotonic(),
                )
                if metadata is None or frame.received_at - last_sent < 0.85:
                    continue
                age_ms, receipt_us, motion_ppm = metadata
                last_sent = frame.received_at
                payload = {
                    "robot_id": robot_id,
                    "camera_age_ms": age_ms,
                    "camera_receipt_us": receipt_us,
                    "motion_ppm": motion_ppm,
                    "source": frame.source,
                    "jpeg_base64": base64.b64encode(frame.jpeg).decode("ascii"),
                    "motor_authorized": False,
                    "charging_authorized": False,
                }
                if is_finite_number(received_cont) and received_cont > 0:
                    payload["camera_receipt_continuous_us"] = round(
                        received_cont * 1_000_000
                    )
                yield (json.dumps(payload, separators=(",", ":")) + "\n").encode("ascii")
        return StreamingResponse(
            events(), media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Desk-Robot-Id": robot_id,
                     "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/v1/pet/{robot_id}/omni-frame", dependencies=[Depends(authorize)])
    async def omni_frame(robot_id: str):
        """One real authenticated JPEG for an opt-in native speech/video model.

        No cached simulation data, inferred camera identity, robot motion,
        charging control or user-visible scene description is produced here.
        The Xiaozhi server must fetch this over its existing local tool token.
        """
        coordinator().robot(robot_id)
        if settings.mode != "hardware" or not settings.voice_vision_tools_enabled:
            raise HTTPException(403, "Physical live camera requires explicit opt in")
        camera_grant = settings.camera_consent_generation
        visual = getattr(app.state.runtime, "multimodal", None)
        if visual is None:
            raise OperationError("No hardware camera adapter")
        # Prefer the real Mac 1 FPS VAD sampler's latest current-turn JPEG;
        # a second native video consumer must not duplicate camera HTTP I/O.
        reuse = getattr(visual, "native_frame", None)
        evidence = (
            await reuse(robot_id) if callable(reuse)
            else await visual.capture(robot_id, source="speech")
        )
        if (settings.mode != "hardware" or not settings.voice_vision_tools_enabled
                or settings.camera_consent_generation != camera_grant):
            raise HTTPException(403, "Camera consent revoked during capture")
        metadata = _native_frame_metadata(
            evidence.received_at,
            getattr(evidence, "motion_fraction", 0.0),
            time.monotonic(),
            received_continuous_at=getattr(evidence, "received_continuous_at", None),
            now_continuous=continuous_monotonic(),
        )
        if metadata is None:
            raise OperationError(
                "Stale or invalid video frame cannot be streamed to an audio model"
            )
        age_ms, receipt_us, motion_ppm = metadata
        return Response(
            content=evidence.jpeg,
            media_type="image/jpeg",
            headers={
                "X-Desk-Robot-Id": robot_id,
                "X-Desk-Camera-Age-Ms": str(age_ms),
                # Stable across rereads of ONE acquired frame. Monotonic
                # reception identity, never a fabricated camera exposure.
                "X-Desk-Camera-Receipt-Us": str(receipt_us),
                "X-Desk-Frame-Motion-Ppm": str(motion_ppm),
                "Cache-Control": "no-store",
            },
        )

    @app.post("/v1/pet/{robot_id}/timed-quiet", dependencies=[Depends(authorize)])
    async def pet_timed_quiet(robot_id: str, request: TimedQuietRequest):
        """Persist only an explicit timed-quiet expiry timestamp on conversation owner."""
        coordinator().robot(robot_id)
        if not is_finite_number(request.duration_s) or not 0 < request.duration_s <= 86400:
            raise HTTPException(400, "Invalid timed quiet duration")
        conv = getattr(app.state.runtime, "conversation", None)
        setter = getattr(conv, "set_timed_quiet", None)
        if not callable(setter):
            raise HTTPException(503, "Timed quiet owner unavailable")
        try:
            expiry = setter(request.duration_s, robot_id=robot_id)
        except RuntimeError as exc:
            raise HTTPException(503, "Persisted timed quiet state is corrupt") from exc
        return {
            "robot_id": robot_id,
            "timed_quiet_until": expiry,
            "manual_quiet_cleared": False,
            "scheduled_quiet_cleared": False,
            "motor_authorized": False,
        }

