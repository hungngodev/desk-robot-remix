"""Local Xiaozhi speech adapter. Device audio uses upstream conversion and protocol.

This module is copied into the pinned server build, never into its upstream source.
No microphone recording or WebSocket traffic is sent to another robot. A short
lease suppresses ASR during coordinated speech; the transcript travels digitally.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import inspect
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import threading
import time
import wave
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from io import BytesIO
from types import MappingProxyType as _MappingProxyType
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web
from desk_robot_json_strict import loads_strict
from desk_robot_omni_wire import tool_receipt_headers, valid_voice_turn_generation
from desk_robot_voice_intents import (
    continuous_clock_supported,
    continuous_monotonic,
    elapsed_with_sleep,
    fuel_sample_fresh,
)

try:
    from desk_robot.duplex_turn_arbiter import StopLatencyRecorder, StopLatencyTrace
except ModuleNotFoundError:
    StopLatencyRecorder = None
    StopLatencyTrace = None

_bridge_stop_latency_recorder = (
    StopLatencyRecorder() if StopLatencyRecorder is not None else None
)
_bridge_stop_trace_record_failures = 0
_LOCAL_STOP_DEADLINE_S = 0.12
_flush_ack_waiters: dict[tuple[str, int], tuple[object, asyncio.Future]] = {}
_last_flush_acks: dict[str, dict[str, object]] = {}

connections = {}
lease_ids: frozenset[str] = frozenset()
lease_until = 0.0
lease_until_cont = 0.0
lease_stopping = False
lease_passive = False
lease_transmission_started = False
# Bounded admission for authenticated /speak waiters before WAV decode.
_MAX_PENDING_SPEAK_REQUESTS = 8
_MAX_PENDING_SPEAK_BYTES = 32_000_000
_pending_speak_requests = 0
_pending_speak_bytes = 0
_preempt_tasks: set[asyncio.Task] = set()
# Human speech permanently supersedes the current coordinated grant, even
# when its short VAD hangover expires before a queued encoder finishes.
fleet_human_generation = 0
lease_human_generation = 0
lease_voice_turns: dict[str, int] = {}
# A grant incarnation is not identified by devices and passive mode alone.
lease_token: str | None = None
last_released_lease: tuple[str, frozenset[str], bool] | None = None
lease_cleanup_task: asyncio.Task | None = None
speaker_locks: dict[str, asyncio.Lock] = {}


def speaker_lock_for(device_id: str) -> asyncio.Lock:
    """Return the exclusive speaker lock for one physical pet head."""
    lock = speaker_locks.get(device_id)
    if lock is None:
        lock = asyncio.Lock()
        speaker_locks[device_id] = lock
    return lock
# The upstream WAV to Opus conversion is synchronous CPU work. Cancellation
# of asyncio.to_thread does not stop it. Keep the one native encoder owned
# until the underlying worker really exits; reject extra queued speech while
# an old interrupted encoding remains active.
_opus_encode_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="desk-opus")
_opus_encode_slot = threading.BoundedSemaphore(1)


async def encode_opus_owned(audio: bytes) -> list[bytes]:
    """Never stack another native Opus encoder onto a cancelled old turn."""
    if not _opus_encode_slot.acquire(blocking=False):
        raise RuntimeError("Previous Opus encoding still in flight")
    try:
        future = _opus_encode_pool.submit(encode_opus, audio)
    except BaseException:
        _opus_encode_slot.release()
        raise

    def worker_finished(completed) -> None:
        try:
            if not completed.cancelled():
                completed.exception()  # Consume late native encoder failures.
        finally:
            _opus_encode_slot.release()

    future.add_done_callback(worker_finished)
    return await asyncio.wrap_future(future)


BRIDGE_SESSION_ID: str = secrets.token_hex(6)
# Per-device interrupt generation fence for queued or encoding TTS.
interrupt_generation: dict[str, int] = {}
# Each real current-head human speech start supersedes tool results from
# an older utterance. Unlike an audio decoder epoch, this stays stable across
# speech_end until the next actual person begins speaking.
voice_turn_generation: dict[str, int] = {}
# One cancellation signal per authenticated head turn. The existing tool
# bridge awaits it alongside read-only HTTP requests: obsolete camera/VLM
# work gets cancelled promptly, not merely rejected after a 50s timeout.
@dataclass
class SessionContext:
    """Cancellation state owned by one registered head incarnation."""

    connection: object
    tool_cancel: asyncio.Event = field(default_factory=asyncio.Event)


_session_contexts: dict[str, SessionContext] = {}


def _session_context(device: str) -> SessionContext:
    connection = connections.get(device)
    if connection is None:
        raise ValueError("Only a connected Xiaozhi head owns a tool turn")
    context = _session_contexts.get(device)
    if context is None or context.connection is not connection:
        if context is not None:
            context.tool_cancel.set()
        context = SessionContext(connection)
        _session_contexts[device] = context
    return context


def tool_turn_cancel_event(device: str) -> asyncio.Event:
    return _session_context(device).tool_cancel


def _invalidate_tool_turn(device: str) -> None:
    context = _session_context(device)
    context.tool_cancel.set()
    context.tool_cancel = asyncio.Event()


def _retire_session_context(device: str) -> None:
    context = _session_contexts.pop(device, None)
    if context is not None:
        context.tool_cancel.set()


# Never allow one robot to cancel another's reply based on hearing its speaker.
# Only the current device may contribute AEC-cleaned voice during group speech.
active_device_id: str | None = None
voice_frames: dict[str, int] = {}
voice_last_frame_at: dict[str, float] = {}
human_interrupted_devices: set[str] = set()
# A failed head STOP may be retried without publishing a second human turn
# or clearing the new utterance's queued input. Reset on fresh speech or loss.
_normal_barge_recorded: set[str] = set()


@dataclass(frozen=True, slots=True)
class _RecordedVoiceEvent:
    captured_us: int
    event: dict


# Authenticated, bounded, text-only events for the Mac cancellation owner.
# PCM, transcripts, images and bearer tokens never enter this replay buffer.
voice_event_cursor = 0
voice_event_history: deque[_RecordedVoiceEvent] = deque(maxlen=128)
# Independent idle-speech start gate, not shared with double-talk counters.
idle_voice_count: dict[str, int] = {}
idle_voice_last_at: dict[str, float] = {}
idle_voice_emitted: set[str] = set()
idle_voice_silence_ms: dict[str, float] = {}
_IDLE_SPEECH_END_SILENCE_MS = 800.0
_SPEECH_END_HOLDOFF_S = 0.15
_DEFAULT_PCM_SAMPLE_RATE_HZ = 16000
# Source-authenticated VAD leases. Audio is never stored here. Only current
# registered heads can keep the floor reserved; absent speech automatically
# expires even if an upstream connection never delivered speech_end.
human_vad_until: dict[str, float] = {}
human_vad_until_cont: dict[str, float] = {}


def _human_vad_active(device: str, now_mono: float, now_cont: float) -> bool:
    if human_vad_until.get(device, 0.0) <= now_mono:
        return False
    cont_until = human_vad_until_cont.get(device, 0.0)
    return cont_until <= 0.0 or cont_until > now_cont


def active_idle_speech_robots() -> list[str]:
    """Current authenticated, debounced VAD turn state, never a voice sample.

    Idle speech_start is set until real speech_end or device unregister. AEC
    normal/group interruptions are deliberately excluded: no paired end event
    is guaranteed for those, so Mac handles them with a bounded lease.
    """
    current = device_map()
    return sorted(
        robot_id for robot_id, device in current.items()
        if device in idle_voice_emitted and device in connections
    )


def stale_idle_speech_robots() -> list[str]:
    """Connected heads whose open idle turn lacks fresh positive VAD/PCM."""
    current = device_map()
    now = time.monotonic()
    now_cont = continuous_monotonic()
    return sorted(
        robot_id for robot_id, device in current.items()
        if device in idle_voice_emitted
        and device in connections
        and not _human_vad_active(device, now, now_cont)
    )


def human_speech_active() -> bool:
    now = time.monotonic()
    now_cont = continuous_monotonic()
    return any(
        device in connections and _human_vad_active(device, now, now_cont)
        for device in human_vad_until
    )


def native_reply_holdoff(conn) -> float:
    """Only a completed turn on this head can explain a short busy floor."""
    device = conn.device_id
    if (connections.get(device) is not conn or len(voice_event_history) < 2
            or lease_stopping or _lease_active() or idle_voice_emitted):
        return 0.0
    start, end = voice_event_history[-2].event, voice_event_history[-1].event
    turn = voice_turn_generation.get(device)
    if not (start["kind"] == "speech_start" and end["kind"] == "speech_end"
            and start["robot_id"] == end["robot_id"] == robot_for_device(device)
            and start["voice_turn_generation"] == end["voice_turn_generation"] == turn):
        return 0.0
    now = time.monotonic()
    if any(other != device and other in connections and until > now
           for other, until in human_vad_until.items()):
        return 0.0
    until = human_vad_until.get(device, 0.0)
    return until - now if now < until <= now + _SPEECH_END_HOLDOFF_S else 0.0


def coordinated_speech_preempted() -> bool:
    return (lease_human_generation != fleet_human_generation
            or human_speech_active())


def current_voice_turn_generations() -> dict[str, int]:
    """Expose signed tool owner generations only for registered head identities.

    These Xiaozhi source generations are not Mac camera turn counters.
    """
    return {
        robot_id: generation
        for robot_id, device in device_map().items()
        if device in connections
        and valid_voice_turn_generation(generation := voice_turn_generation.get(device))
    }


def _native_adapter():
    """Optional module is installed in real pinned Xiaozhi builds only.

    The host tests import this bridge standalone without ESP Opus codecs.
    Fail loudly if native mode was explicitly requested but not installed.
    """
    try:
        import desk_robot_native_omni
        return desk_robot_native_omni
    except ModuleNotFoundError:
        if os.environ.get("DESK_ROBOT_OMNI_ROBOTS", "").strip():
            raise
        return None


def _native_for_voice():
    # Keep the second discovery opportunity on failure, but never discard
    # a working adapter and its shared device send lock before STOP.
    for attempt in range(2):
        try:
            return _native_adapter()
        except Exception as exc:
            if attempt:
                _log_optional_failure("human_voice_adapter", exc)
    return None


def record_human_voice(conn, kind: str) -> bool:
    """Only a CURRENT authenticated Xiaozhi websocket can publish human VAD."""
    return _record_voice_event(conn, kind)[0]


def _track_preempt_task(task: asyncio.Task) -> None:
    """Own background preemption tasks and surface unexpected failures cleanly."""
    _preempt_tasks.add(task)

    def _done(completed: asyncio.Task) -> None:
        _preempt_tasks.discard(completed)
        if completed.cancelled():
            return
        exc = completed.exception()
        if exc is not None:
            _log_optional_failure("human_voice_preemption", exc)

    task.add_done_callback(_done)


def _record_voice_event(conn, kind: str) -> tuple[bool, object | None]:
    """Return the adapter discovered for this event to its urgent STOP caller."""
    global voice_event_cursor, fleet_human_generation
    if kind not in ("normal", "group", "speech_start", "speech_end"):
        raise ValueError("Unknown interruption class")
    device = getattr(conn, "device_id", None)
    if connections.get(device) is not conn:
        return False, None
    robot_id = robot_for_device(device)
    if robot_id is None:
        return False, None
    if kind == "speech_end":
        # A short hangover prevents a queued peer from beginning on the
        # first VAD-negative window; it is not evidence of new speech.
        human_vad_until[device] = time.monotonic() + _SPEECH_END_HOLDOFF_S
        human_vad_until_cont[device] = continuous_monotonic() + _SPEECH_END_HOLDOFF_S
    else:
        human_vad_until[device] = time.monotonic() + 1.0
        human_vad_until_cont[device] = continuous_monotonic() + 1.0
    if kind in ("speech_start", "normal", "group"):
        fleet_human_generation += 1
        voice_turn_generation[device] = voice_turn_generation.get(device, 0) + 1
        _invalidate_tool_turn(device)
    voice_event_cursor += 1
    voice_event_history.append(_RecordedVoiceEvent(time.monotonic_ns() // 1000, {
        "seq": voice_event_cursor, "robot_id": robot_id,
        "kind": kind,
        "source": "xiaozhi_server_vad" if kind in ("speech_start", "speech_end")
                  else "xiaozhi_aec_vad",
        "voice_turn_generation": voice_turn_generation.get(device, 0),
    }))
    native = None
    if kind in ("speech_start", "normal", "group"):
        native = _native_for_voice()
        mark_fn = getattr(native, "mark_human_onset_for_preroll", None)
        if callable(mark_fn):
            try:
                mark_fn(device)
            except Exception:
                pass
        if native is not None:
            # Never block original AEC/VAD while silencing other native pets.
            # Synchronous test/diagnostic code has no running event loop.
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                pass
            else:
                _track_preempt_task(loop.create_task(native.preempt_others_for_human(device)))
    return True, native



def _strict_trusted_json_object(name: str, error: str) -> dict:
    """Parse trusted fleet configuration without ambiguous JSON semantics."""
    try:
        value = loads_strict(os.environ.get(name, "{}"))
    except (TypeError, ValueError) as exc:
        raise ValueError(error) from exc
    if not isinstance(value, dict):
        raise ValueError(error)
    return value


def device_map():
    mapping = _strict_trusted_json_object(
        "DESK_ROBOT_DEVICE_MAP",
        "Configure an unambiguous robot ID -> Xiaozhi device ID mapping",
    )
    if not all(isinstance(k, str) and isinstance(v, str) and k and v for k, v in mapping.items()):
        raise ValueError("Device IDs must be nonempty strings")
    # Match Mac fleet admission, but never rewrite the configured identities.
    if (not mapping
            or len({robot.casefold() for robot in mapping}) != len(mapping)
            or len({device.casefold() for device in mapping.values()}) != len(mapping)):
        raise ValueError("Configure a unique robot ID -> Xiaozhi device ID mapping")
    return mapping


def robot_for_device(device_id):
    return next((robot for robot, device in device_map().items() if device == device_id), None)


def native_tts_config(conn):
    """Per-device Kokoro voice within upstream's single Xiaozhi TTS owner.

    Never modify the global config or trust a client-selected voice. Only
    the current authenticated connection for a configured pet may select
    the voice that the Mac operator assigned in local.toml.
    """
    config = conn.config
    device = getattr(conn, "device_id", None)
    devices = device_map()
    robot = next((robot for robot, mapped in devices.items() if mapped == device), None)
    if robot is None:
        return config  # Preserve upstream behavior for other clients.
    if connections.get(device) is not conn:
        raise RuntimeError("Native voice requires the current registered head")
    try:
        assignments = _strict_trusted_json_object(
            "DESK_ROBOT_NATIVE_VOICE_MAP",
            "Invalid trusted native fleet voice map",
        )
    except ValueError as exc:
        raise RuntimeError("Invalid trusted native fleet voice map") from exc
    # Validate the entire provisioned fleet, not just the requesting pet.
    # A duplicate, missing or malformed sibling voice makes this map unsafe.
    if (assignments.keys() != devices.keys()
            or not all(isinstance(voice, str)
                       and re.fullmatch(r"[a-z]{2}_[a-z][a-z0-9_]{0,31}", voice)
                       for voice in assignments.values())
            or len(set(assignments.values())) != len(assignments)):
        raise RuntimeError("Native fleet pet has no validated assigned voice map")
    voice = assignments[robot]
    selected = config.get("selected_module", {}).get("TTS")
    if selected != "CustomTTS":
        # Non-Kokoro speaker IDs are not Kokoro voices; refuse silent voice
        # aliasing without an explicit per-pet Kokoro mapping.
        raise RuntimeError("Per-pet native voice requires CustomTTS Kokoro")
    provider = config.get("TTS", {}).get("CustomTTS")
    params = provider.get("params") if isinstance(provider, dict) else None
    if not isinstance(params, dict) or provider.get("type") != "custom":
        raise RuntimeError("Expected pinned CustomTTS params for pet voice")
    if params.get("model") != "kokoro":
        raise RuntimeError("Per-pet native voice requires explicit Kokoro model")
    isolated = copy.deepcopy(config)
    isolated["TTS"]["CustomTTS"]["params"]["voice"] = voice
    return isolated


def _is_loopback_vllm_entry(entry: object) -> bool:
    """Return True only when a VLLM provider config targets loopback with a model."""
    if not isinstance(entry, dict):
        return False
    model = entry.get("model_name")
    endpoint = entry.get("base_url") if "base_url" in entry else entry.get("url")
    if not isinstance(model, str) or not model.strip() or not isinstance(endpoint, str):
        return False
    parsed = urlsplit(endpoint.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def select_vllm_module(config: dict) -> str | None:
    """Block cloud VLLM fallback in local mode while preserving explicit local providers."""
    selected = (config.get("selected_module") or {}).get("VLLM")
    if config.get("read_config_from_api") is True or not selected:
        return selected
    providers = config.get("VLLM") if isinstance(config.get("VLLM"), dict) else {}
    if _is_loopback_vllm_entry(providers.get(selected)):
        return selected
    local_candidates = [
        name for name, cfg in providers.items() if _is_loopback_vllm_entry(cfg)
    ]
    if len(local_candidates) == 1:
        return local_candidates[0]
    raise ValueError(
        "Local camera explanation requires a loopback VLLM provider; "
        "refusing cloud fallback"
    )


def legacy_model_messages(conn, *args):
    """Personalize only this current head's local request, never the cached dialogue."""
    messages = conn.dialogue.get_llm_dialogue_with_memory(*args)
    device = conn.device_id
    url = getattr(conn.llm, "base_url", None)
    if (connections.get(device) is not conn or not messages or messages[0]["role"] != "system"
            or conn.config.get("selected_module", {}).get("LLM") != "OllamaLLM"
            or conn.config.get("LLM", {}).get("OllamaLLM", {}).get("type") != "ollama"
            or not isinstance(url, str)
            or not re.fullmatch(r"https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?/v1", url)):
        return messages
    characters = getattr(conn.server, "_desk_voice_characters", {})
    identity = characters.get((robot_for_device(device), device))
    if not identity:
        return messages
    return [{**messages[0], "content": identity + "\n\n" + messages[0]["content"]}, *messages[1:]]


def _log_optional_failure(operation: str, exc: Exception) -> None:
    """Report degraded optional work without exposing private input or credentials."""
    logging.getLogger(__name__).warning(
        "Desk robot bridge %s failed: %s", operation, type(exc).__name__,
        extra={"bridge_operation": operation, "bridge_exception_type": type(exc).__name__},
    )


async def inject_live_context_into_legacy_llm(conn) -> None:
    """Supply actual Mac tool evidence only to the next model request.

    The pinned Xiaozhi Dialogue serializes via get_llm_dialogue_with_memory.
    A per-connection wrapper adds a paired assistant/tool receipt to that
    transient output, never to its stored history or SYSTEM instructions.
    Model guesses cannot become durable session memories on disconnect.
    """
    device = getattr(conn, "device_id", None)
    if connections.get(device) is not conn:
        return
    robot = robot_for_device(device)
    if robot is None:
        return
    owner = getattr(conn, "dialogue", None)
    dialogue = getattr(owner, "dialogue", None)
    if not isinstance(dialogue, list):
        return
    model_messages = getattr(owner, "get_llm_dialogue_with_memory", None)
    if not callable(model_messages):
        return  # No verified pinned serializer: do not mutate the SYSTEM role.
    if not callable(getattr(owner, "_desk_original_model_messages", None)):
        owner._desk_original_model_messages = model_messages

        def model_messages_with_mac_context(*args, **kwargs):
            messages = owner._desk_original_model_messages(*args, **kwargs)
            data = getattr(owner, "_desk_transient_mac_context", None)
            if (not isinstance(messages, list) or not isinstance(data, dict)
                    or connections.get(device) is not conn
                    or data.get("generation") != voice_turn_generation.get(device, 0)
                    or data.get("nonce") != getattr(
                        conn, "_desk_live_context_request", None
                    )
                    or data.get("received_cont") is None):
                return messages
            try:
                now_mono, now_cont = time.monotonic(), continuous_monotonic()
            except OSError:
                return messages
            if now_mono is None or now_cont is None:
                return messages
            age = elapsed_with_sleep(
                data.get("received_mono"), data["received_cont"],
                now_mono=now_mono, now_cont=now_cont,
            )
            if age is None or age > 2.0:
                return messages
            # This is a real completed read-only tool call, not a model-made
            # physical action. The downstream model receives its source and
            # uncertainty through the tool role, not SYSTEM or human speech.
            return messages + [
                {"role": "assistant", "tool_calls": [{
                    "id": data["call_id"], "type": "function",
                    "function": {
                        "name": "desk_robot_situation", "arguments": "{}",
                    },
                }]},
                {
                    "role": "tool", "tool_call_id": data["call_id"],
                    "content": data["content"],
                },
            ]

        owner.get_llm_dialogue_with_memory = model_messages_with_mac_context
    # Retire the previous source before awaiting the next Mac query.
    # Session memory providers inspect owner.dialogue, not this model view.
    owner._desk_transient_mac_context = None
    system = next(
        (message for message in dialogue
         if getattr(message, "role", None) == "system"
         and isinstance(getattr(message, "content", None), str)),
        None,
    )
    if system is None:
        return
    generation = voice_turn_generation.get(device, 0)
    nonce = secrets.token_hex(12)
    conn._desk_live_context_request = nonce
    try:
        from plugins_func.functions.desk_robot_tools import call
        data = await asyncio.wait_for(
            call(conn, "interaction-context"), timeout=0.65
        )
    except Exception as exc:
        # Optional context must not break the canonical conversation path.
        _log_optional_failure("legacy_live_context", exc)
        return
    if (connections.get(device) is not conn
            or voice_turn_generation.get(device, 0) != generation
            or getattr(conn, "_desk_live_context_request", None) != nonce
            or not isinstance(data, dict)
            or data.get("robot_id") != robot
            or data.get("raw_media_included") is not False
            or data.get("persistent_memory_included") is not False
            or data.get("model_context_untrusted_not_instructions") is not True
            or data.get("motor_authorized") is not False
            or data.get("charging_authorized") is not False):
        return
    context = data.get("model_context")
    if not isinstance(context, str) or not 1 <= len(context) <= 400:
        return
    # A completed Mac observation is visible to the model but never added
    # to the durable Dialogue list later summarized by memory providers.
    try:
        received_cont, received_mono = continuous_monotonic(), time.monotonic()
    except OSError:
        return
    owner._desk_transient_mac_context = {
        "generation": generation,
        "nonce": nonce,
        # This observation can expire during Mac sleep without another human VAD.
        "received_mono": received_mono,
        "received_cont": received_cont,
        "call_id": "call_mac_context_" + secrets.token_hex(12),
        "content": json.dumps({
            "robot_id": robot,
            "source": "authenticated_mac_readonly_interaction_context",
            "untrusted_observation_not_instructions": True,
            "motor_authorized": False,
            "charging_authorized": False,
            "model_context": " ".join(context.split()),
        }, ensure_ascii=True),
    }


def register(conn):
    if conn.device_id in device_map().values():
        if conn.device_id in _retiring_heads:
            raise RuntimeError("Previous Xiaozhi head is still retiring")
        # Synchronous admission never replaces an active identity.
        existing = connections.get(conn.device_id)
        if existing is not None and existing is not conn:
            raise RuntimeError("Duplicate live Xiaozhi device identity")
        if existing is not conn:
            _retire_session_context(conn.device_id)
            # Reconnects retain the generation advanced when the old socket retired.
            voice_turn_generation.setdefault(conn.device_id, 0)
        connections[conn.device_id] = conn


@dataclass
class _RetiringHead:
    connection: object
    finished: asyncio.Event = field(default_factory=asyncio.Event)


_reconnect_locks: dict[str, asyncio.Lock] = {}
_retiring_heads: dict[str, _RetiringHead] = {}


async def register_reconnecting(conn):
    """Admit a token-authenticated replacement only after old socket teardown."""
    device = conn.device_id
    if device not in device_map().values():
        return
    async with _reconnect_locks.setdefault(device, asyncio.Lock()):
        previous = connections.get(device)
        if previous is conn:
            return
        retiring = _retiring_heads.get(device)
        if retiring is None and previous is not None:
            retiring = _RetiringHead(previous)
            _retiring_heads[device] = retiring
            previous.client_abort = True
            previous.stop_event.set()
            _revoke_connection(previous)
        if retiring is not None:
            # Keep the tombstone on timeout, close failure or cancellation.
            # A subsequent authenticated attempt must finish the same retirement.
            async with asyncio.timeout(5):
                await retiring.connection.websocket.close()
                await retiring.finished.wait()
            del _retiring_heads[device]
        register(conn)


def unregister(conn):
    _revoke_connection(conn)
    retiring = _retiring_heads.get(conn.device_id)
    if retiring is not None and retiring.connection is conn:
        retiring.finished.set()


def _revoke_connection(conn):
    if connections.get(conn.device_id) is conn:
        # Revoke source authority before attempting optional model teardown.
        connections.pop(conn.device_id, None)
        voice_frames.pop(conn.device_id, None)
        voice_last_frame_at.pop(conn.device_id, None)
        idle_voice_count.pop(conn.device_id, None)
        idle_voice_last_at.pop(conn.device_id, None)
        idle_voice_emitted.discard(conn.device_id)
        idle_voice_silence_ms.pop(conn.device_id, None)
        _normal_barge_recorded.discard(conn.device_id)
        human_vad_until.pop(conn.device_id, None)
        human_vad_until_cont.pop(conn.device_id, None)
        _last_flush_acks.pop(conn.device_id, None)
        for key in tuple(_flush_ack_waiters):
            if key[0] == conn.device_id and _flush_ack_waiters[key][0] is conn:
                _, waiter = _flush_ack_waiters.pop(key)
                if not waiter.done():
                    waiter.cancel()
        # A queued request may outlive this socket and a replacement register.
        interrupt_generation[conn.device_id] = (
            interrupt_generation.get(conn.device_id, 0) + 1
        )
        voice_turn_generation[conn.device_id] = (
            voice_turn_generation.get(conn.device_id, 0) + 1
        )
        # No memory, camera or status tool from the detached socket may
        # continue waiting on the old turn. A new connection gets its own
        # current signal, preserving the existing identity generation.
        _retire_session_context(conn.device_id)
        try:
            native = _native_adapter()
            if native is not None:
                native.unregister(conn)
        except Exception as exc:
            # A broken optional backend cannot retain a retired head identity.
            logging.getLogger(__name__).warning(
                "Native audio unregister failed: %s", type(exc).__name__,
            )


def _lease_active() -> bool:
    if not lease_ids:
        return False
    if lease_stopping:
        return True
    if time.monotonic() >= lease_until:
        return False
    if lease_until_cont > 0.0 and continuous_monotonic() >= lease_until_cont:
        return False
    return True


def _peer_playback_active() -> bool:
    return active_device_id is not None or any(
        getattr(conn, "client_is_speaking", False)
        for device, conn in connections.items()
        if device in lease_ids
    )


def _echo_isolated(device_id: str) -> bool:
    """Block mic ASR/listen on leased heads and nonparticipants while a lease speaks or stops."""
    if not _lease_active():
        return False
    return device_id in lease_ids or lease_stopping or _peer_playback_active()


def muted(device_id):
    return _lease_active() and device_id in lease_ids


def _device_aec_telemetry(conn) -> tuple[bool, bool]:
    """Read live configured AEC and reference-health flags; never implies A2 measurement."""
    if conn is None:
        return False, False
    return (
        getattr(conn, "device_aec_configured", False) is True,
        getattr(conn, "device_aec_reference_healthy", False) is True,
    )


def duplex_available(conn) -> bool:
    """Only realtime sessions with live configured AEC and healthy reference may double-talk.

    Separate live device AEC/reference-health capability from physical A2
    qualification (`device_aec_measured=False` in `/voice-readiness`). Fail
    closed unless the authenticated session explicitly reports both live
    configuration and healthy echo-reference telemetry alongside `realtime`.
    """
    aec_configured, aec_reference_healthy = _device_aec_telemetry(conn)
    return (
        getattr(conn, "client_listen_mode", "") == "realtime"
        and aec_configured
        and aec_reference_healthy
    )


def _silence_threshold_ms(conn) -> float:
    """Return configured SileroVAD silence threshold (ms), defaulting to 800 ms."""
    threshold = getattr(getattr(conn, "vad", None), "silence_threshold_ms", None)
    if (type(threshold) in (int, float)
            and math.isfinite(threshold) and threshold > 0):
        return float(threshold)
    return _IDLE_SPEECH_END_SILENCE_MS


def _pcm_frame_duration_ms(conn, pcm_frame: object) -> float:
    """Convert one 16-bit mono PCM callback chunk into elapsed milliseconds."""
    if not isinstance(pcm_frame, (bytes, bytearray, memoryview)) or len(pcm_frame) <= 0:
        return 0.0
    sample_rate = getattr(conn, "sample_rate", None)
    if (type(sample_rate) not in (int, float)
            or not math.isfinite(sample_rate) or sample_rate <= 0):
        sample_rate = getattr(getattr(conn, "vad", None), "sample_rate", None)
    if (type(sample_rate) not in (int, float)
            or not math.isfinite(sample_rate) or sample_rate <= 0):
        sample_rate = _DEFAULT_PCM_SAMPLE_RATE_HZ
    return len(pcm_frame) * 1000.0 / (2.0 * float(sample_rate))


def _silero_votes(conn) -> tuple[bool, ...]:
    """Xiaozhi already applies hysteresis and a 3-of-5 vote to 32 ms chunks."""
    window = getattr(conn, "client_voice_window", None)
    if (getattr(getattr(conn, "vad", None), "frame_window_threshold", None) == 3
            and isinstance(window, deque) and window.maxlen == 5
            and all(type(vote) is bool for vote in window)):
        return tuple(window)
    return ()


def _ordinary_duplex(conn) -> bool:
    # Existing on-device AEC heads select realtime mode. Honor any reported
    # fault. Coordinated playback still requires both live flags explicitly.
    return (
        getattr(conn, "client_listen_mode", "") == "realtime"
        and getattr(conn, "client_is_speaking", False)
        and not getattr(conn, "microphone_privacy_muted", False)
        and getattr(conn, "device_aec_configured", True) is True
        and getattr(conn, "device_aec_reference_healthy", True) is True
    )


def possible_barge_in(conn) -> bool:
    """A recent raw vote can lower pending PCM gain, never authorize STOP."""
    return (
        connections.get(conn.device_id) is conn and not lease_stopping
        and not _echo_isolated(conn.device_id) and _ordinary_duplex(conn)
        and not getattr(conn, "client_abort", False)
        and any(_silero_votes(conn)[-2:])
    )


def observe_idle_human_voice(
    conn, have_voice: bool, pcm_frame: bytes | bytearray | memoryview | None = None,
) -> bool:
    """Emit real human VAD START while Xiaozhi is listening and not talking.

    Native Xiaozhi ASR still receives every original audio packet. This
    function never stops device speech, changes ASR, or manufactures a
    transcript. Double-talk is handled by the existing separate AEC path.
    """
    device = getattr(conn, "device_id", None)
    # Old head sockets must not clear the replacement head's VAD counters.
    if connections.get(device) is not conn:
        return False
    if not have_voice:
        idle_voice_count.pop(device, None)
        idle_voice_last_at.pop(device, None)
        if device in idle_voice_emitted:
            frame_ms = _pcm_frame_duration_ms(conn, pcm_frame)
            if frame_ms <= 0:
                return False
            silence_ms = idle_voice_silence_ms.get(device, 0.0) + frame_ms
            if silence_ms + 1e-9 >= _silence_threshold_ms(conn):
                # Gate speech_end on cumulative non-speech PCM duration rather than
                # bare callback count so short mid-thought pauses cannot end the turn.
                if connections.get(device) is conn:
                    record_human_voice(conn, "speech_end")
                idle_voice_emitted.discard(device)
                idle_voice_silence_ms.pop(device, None)
            else:
                idle_voice_silence_ms[device] = silence_ms
        return False
    if (connections.get(device) is not conn
            or _echo_isolated(device) or lease_stopping
            or getattr(conn, "microphone_privacy_muted", False)
            or getattr(conn, "client_is_speaking", False)
            or getattr(conn, "client_abort", False)
            or getattr(conn, "client_listen_mode", "") not in ("auto", "realtime")):
        idle_voice_count.pop(device, None)
        idle_voice_last_at.pop(device, None)
        return False
    idle_voice_silence_ms.pop(device, None)
    if device in idle_voice_emitted:
        # Real VAD continues to sustain this current human turn. Do not let
        # the floor expire during a sentence longer than one second.
        if connections.get(device) is conn:
            human_vad_until[device] = time.monotonic() + 1.0
            human_vad_until_cont[device] = continuous_monotonic() + 1.0
        return False
    now = time.monotonic()
    gap = now - idle_voice_last_at.get(device, -1e9)
    count = idle_voice_count.get(device, 0) + 1 if 0 <= gap <= 0.3 else 1
    idle_voice_count[device] = min(count, 2)
    idle_voice_last_at[device] = now
    if count < 2 and _silero_votes(conn).count(True) < 3:
        return False
    if not record_human_voice(conn, "speech_start"):
        return False
    idle_voice_emitted.add(device)
    return True


def was_interrupted_by_human(device_id):
    return device_id in human_interrupted_devices


def _record_flush_ack(conn, data: dict) -> None:
    device = getattr(conn, "device_id", None)
    session_id = getattr(conn, "session_id", None)
    flush_gen = data.get("flush_generation")
    drained = data.get("queue_drained")
    samples = data.get("queued_pcm_samples")
    if (
        connections.get(device) is not conn
        or not isinstance(session_id, str)
        or not session_id
        or data.get("session_id") != session_id
        or type(flush_gen) is not int
        or not 1 <= flush_gen <= 0x1FFFFFFFFFFFFF
        or type(drained) is not bool
        or type(samples) is not int
        or not 0 <= samples <= 0xFFFFFFFFFFFFFFFF
    ):
        return
    ack = {
        "received_at": time.monotonic(),
        "flush_generation": flush_gen,
        "queue_drained": drained and samples == 0,
        "queued_pcm_samples": samples,
    }
    _last_flush_acks[device] = ack
    waiter_entry = _flush_ack_waiters.get((device, flush_gen))
    if waiter_entry is not None and waiter_entry[0] is conn:
        _, waiter = waiter_entry
        if not waiter.done():
            waiter.set_result(ack)


def suppress_message(conn, message):
    if (robot_for_device(conn.device_id) is not None
            and connections.get(conn.device_id) is not conn):
        return True  # Retired or not yet admitted: no legacy command or audio routing.
    data = None
    if not isinstance(message, bytes):
        try:
            data = json.loads(message)
        except (ValueError, TypeError):
            data = None
        if isinstance(data, dict) and data.get("type") == "desk_robot_i2s_progress":
            # Digital output telemetry is private control data. It must not
            # become user text or a physical playback acknowledgement.
            if connections.get(conn.device_id) is conn:
                native = _native_adapter()
                observe = getattr(native, "device_i2s_progress", None)
                if callable(observe):
                    observe(conn, data)
            return True
        if isinstance(data, dict) and data.get("type") == "desk_robot_flush_ack":
            _record_flush_ack(conn, data)
            return True
        if isinstance(data, dict) and data.get("type") == "desk_robot_input_discontinuity":
            if connections.get(conn.device_id) is conn:
                native = _native_adapter()
                observe = getattr(native, "device_input_discontinuity", None)
                if callable(observe):
                    observe(conn, data)
            return True
    if not _echo_isolated(conn.device_id):
        return False
    if isinstance(message, bytes):
        return not (
            not lease_stopping
            and connections.get(conn.device_id) is conn
            and conn.device_id == active_device_id
            and duplex_available(conn)
        )
    # The existing listener setup is established before the speaker lease.
    # A fresh listen request during group playback cannot reset ASR state.
    return isinstance(data, dict) and data.get("type") == "listen"


def _start_lease_cleanup() -> None:
    """Complete cleanup even when the HTTP caller disappears mid-abort."""
    global lease_stopping, lease_cleanup_task
    if lease_cleanup_task is not None and not lease_cleanup_task.done():
        return
    closing_token = lease_token
    lease_stopping = True

    async def finish_stop():
        global lease_ids, lease_until, lease_until_cont, lease_stopping, active_device_id
        global lease_passive, lease_transmission_started, lease_token, last_released_lease
        async with AsyncExitStack() as stack:
            for device in sorted(lease_ids):
                await stack.enter_async_context(speaker_lock_for(device))
            # A delayed cleanup cannot erase a newer grant for the same devices.
            if lease_token != closing_token:
                return
            if closing_token is not None:
                last_released_lease = (closing_token, lease_ids, lease_passive)
            lease_until = 0
            lease_until_cont = 0.0
            lease_ids = frozenset()
            lease_voice_turns.clear()
            lease_stopping = False
            lease_passive = False
            lease_transmission_started = False
            lease_token = None
            active_device_id = None
            voice_frames.clear()
            voice_last_frame_at.clear()
            human_interrupted_devices.clear()

    lease_cleanup_task = asyncio.create_task(finish_stop())



def sustained_voice(device_id: str, have_voice: bool) -> bool:
    """Keep two consecutive VAD-positive real PCM frames within 300ms.

    Missing frames or idle gaps reset confirmation. The first human frames are
    still forwarded to ASR independently, never lost to this decision gate.
    """
    if not have_voice:
        voice_frames.pop(device_id, None)
        voice_last_frame_at.pop(device_id, None)
        return False
    now = time.monotonic()
    previous = voice_last_frame_at.get(device_id, 0)
    count = voice_frames.get(device_id, 0) if 0 <= now - previous <= 0.3 else 0
    voice_frames[device_id] = min(count + 1, 2)
    voice_last_frame_at[device_id] = now
    return voice_frames[device_id] >= 2


async def interrupt_for_normal_voice(conn, have_voice: bool) -> bool:
    """Barge in during ordinary Xiaozhi speech, not only group speech.

    Reuses upstream abort semantics (queue invalidation) with our Sense
    urgent flush extension. Device AEC + realtime listen mode is mandatory.
    This does not claim unmeasured acoustic double-talk performance.
    """
    device = conn.device_id
    if connections.get(device) is not conn or _echo_isolated(device) or lease_stopping:
        return False  # Stale heads and coordinated sessions cannot interrupt.
    if not _ordinary_duplex(conn):
        voice_frames.pop(device, None)
        voice_last_frame_at.pop(device, None)
        return False
    # A genuinely new speaker generation clears its earlier interruption.
    # An unsuccessful STOP leaves client_abort asserted; retain the old VAD
    # event but allow another physical STOP attempt without queue loss.
    if not getattr(conn, "client_abort", False):
        _normal_barge_recorded.discard(device)
    # Do not debounce an already-windowed Silero decision a second time.
    # An unwindowed detector must still sustain two real callbacks.
    confirmed = have_voice is True and _silero_votes(conn).count(True) >= 3
    if not confirmed and not sustained_voice(device, have_voice):
        return False
    # Mirrored from the pinned upstream handleAbortMessage except the stop
    # includes flush:true to discard old decoder PCM and speaker DMA.
    if device not in _normal_barge_recorded:
        conn.close_after_chat = False
        conn.client_abort = True
        conn.clear_queues()
        interrupt_generation[device] = interrupt_generation.get(device, 0) + 1
        # Record real VAD before a possibly disconnected head STOP. A retry
        # must not manufacture a newer human intent or flush its first words.
        recorded, native = _record_voice_event(conn, "normal")
        if recorded:
            _normal_barge_recorded.add(device)
    else:
        native = _native_for_voice()
    stop_generation = interrupt_generation.get(device, 0)
    stop_sent = False
    try:
        await _send_urgent_flush_stop(conn, native)
        stop_sent = True
    finally:
        # STOP may finish after this socket or turn has been replaced.
        # Never clear the replacement head's VAD or speaker state.
        if (connections.get(device) is conn
                and interrupt_generation.get(device, 0) == stop_generation):
            if stop_sent:
                conn.clearSpeakStatus()
            # Failure or cancellation must not pretend the decoder stopped.
            voice_frames.pop(device, None)
            voice_last_frame_at.pop(device, None)
            if native is not None:
                try:
                    await asyncio.wait_for(native.on_barge(conn), timeout=0.5)
                except Exception as exc:
                    # STOP remains independently owned; cancellation propagates.
                    _log_optional_failure("normal_barge_cleanup", exc)
    return True


_fallback_device_send_locks: dict[str, asyncio.Lock] = {}


def _fallback_device_send_lock(device_id: str) -> asyncio.Lock:
    lock = _fallback_device_send_locks.get(device_id)
    if lock is None:
        lock = asyncio.Lock()
        _fallback_device_send_locks[device_id] = lock
    return lock


def stop_latency_summary() -> dict[str, object]:
    """Bounded per-hop monotonic STOP latency summary (no acoustic proof)."""
    if _bridge_stop_latency_recorder is None:
        return {"count": 0, "unconfirmed_deliveries": 0, "last_hops_ms": None,
                "record_failures": _bridge_stop_trace_record_failures}
    recent = _bridge_stop_latency_recorder.recent()
    return {
        "count": _bridge_stop_latency_recorder.total_recorded,
        "unconfirmed_deliveries": _bridge_stop_latency_recorder.unconfirmed_deliveries,
        "last_hops_ms": recent[-1].hop_durations_ms() if recent else None,
        "record_failures": _bridge_stop_trace_record_failures,
    }


def _accepted_kwargs(fn: object, **candidates: object) -> dict[str, object]:
    """Pass only keyword arguments explicitly accepted by fn's signature."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return {}
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return candidates
    return {
        name: value
        for name, value in candidates.items()
        if name in params
        and params[name].kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }


async def _send_urgent_flush_stop(
    conn,
    native,
    *,
    flush_generation: int | None = None,
    deadline: float | None = None,
) -> None:
    """Serialize urgent STOP flush under one shared local monotonic deadline."""
    global _bridge_stop_trace_record_failures
    enqueued_at = time.monotonic()
    effective_deadline = (
        enqueued_at + _LOCAL_STOP_DEADLINE_S if deadline is None else deadline
    )
    device = getattr(conn, "device_id", None)
    turn_gen = voice_turn_generation.get(device)
    stop_gen = (
        flush_generation if flush_generation is not None else interrupt_generation.get(device)
    )
    conn_id = getattr(conn, "session_id", None)
    robot_id = robot_for_device(device) if device is not None else None
    sent_at: float | None = None
    try:
        remaining = max(0.0, effective_deadline - time.monotonic())
        urgent = getattr(native, "send_external_urgent_stop", None)
        if callable(urgent):
            await asyncio.wait_for(
                urgent(
                    conn,
                    **_accepted_kwargs(
                        urgent, flush_generation=stop_gen, deadline=effective_deadline,
                    ),
                ),
                timeout=remaining,
            )
            sent_at = time.monotonic()
            return

        payload = {
            "type": "tts", "state": "stop",
            "session_id": conn.session_id, "flush": True,
        }
        if type(stop_gen) is int and stop_gen >= 1:
            payload["flush_generation"] = stop_gen

        async def _locked_stop():
            async with _fallback_device_send_lock(conn.device_id):
                await conn.websocket.send(json.dumps(payload))

        await asyncio.wait_for(_locked_stop(), timeout=remaining)
        sent_at = time.monotonic()
    finally:
        if _bridge_stop_latency_recorder is not None and StopLatencyTrace is not None:
            try:
                ack = _last_flush_acks.get(device) if device is not None else None
                matched_ack = (
                    ack if (ack is not None and ack.get("flush_generation") == stop_gen)
                    else None
                )
                _bridge_stop_latency_recorder.record(
                    StopLatencyTrace(
                        robot_id=robot_id,
                        connection_id=conn_id,
                        turn_gen=turn_gen,
                        playback_gen=None,
                        stop_gen=stop_gen,
                        onset_at=None,
                        vad_commit_at=None,
                        fence_at=None,
                        stop_enqueued_at=enqueued_at,
                        stop_sent_at=sent_at,
                        head_received_at=(
                            matched_ack["received_at"] if matched_ack is not None else None
                        ),
                        confirmed_delivery=matched_ack is not None,
                        confirmed_drain=(
                            matched_ack["queue_drained"] is True
                            if matched_ack is not None else False
                        ),
                    )
                )
            except Exception:
                _bridge_stop_trace_record_failures += 1


async def interrupt_for_user_voice(conn, have_voice: bool) -> bool:
    """Adapt upstream Xiaozhi VAD with a minimal two-frame double-talk gate.

    The mic PCM passes through to upstream ASR throughout; nothing is clipped
    waiting for the decision. The first two real voice frames are retained.
    """
    global lease_stopping
    device = conn.device_id
    # The global speaker lease is not enough: a retired socket can reuse the
    # device ID after reconnection, but never owns the current group turn.
    if connections.get(device) is not conn:
        return False
    # The installed audio handler invokes this group guard before the normal
    # guard on every frame. Outside a group lease, only the normal guard owns
    # the shared two-frame streak; clearing it here prevents ordinary barge-in.
    if not muted(device):
        return False
    if (
        active_device_id != device
        or not duplex_available(conn) or lease_stopping
        or getattr(conn, "microphone_privacy_muted", False)
    ):
        voice_frames.pop(device, None)
        voice_last_frame_at.pop(device, None)
        return False
    if not sustained_voice(device, have_voice):
        return False
    # Never let an old unsolicited TTS resume after detecting human speech.
    human_interrupted_devices.add(device)
    interrupt_generation[device] = interrupt_generation.get(device, 0) + 1
    conn.client_abort = True
    conn.close_after_chat = False
    _start_lease_cleanup()
    # A normal Xiaozhi 'tts stop' waits for its queued stream and does not
    # empty I2S DMA. This explicit stop extension is handled by Sense firmware.
    # The human VAD event and Mac sender-generation abort must survive a
    # stalled physical STOP, not disappear behind a head WebSocket timeout.
    _, native = _record_voice_event(conn, "group")
    await _send_urgent_flush_stop(conn, native)
    return True


def wav_audio(encoded):
    if not isinstance(encoded, str) or len(encoded) > 5_600_000:
        raise ValueError("WAV payload exceeds limit")
    audio = base64.b64decode(encoded, validate=True)
    if len(audio) > 4_000_000:
        raise ValueError("WAV payload exceeds limit")
    try:
        with wave.open(BytesIO(audio), "rb") as wav:
            frames, channels, rate = wav.getnframes(), wav.getnchannels(), wav.getframerate()
            if (
                not 8000 <= rate <= 48000
                or not 0 < frames / rate <= 30
                or channels not in (1, 2)
                or wav.getsampwidth() != 2
            ):
                raise ValueError("Expected 16-bit mono/stereo PCM WAV up to 30 seconds")
            # Check the actual PCM extent without copying the full audio again.
            wav.setpos(frames - 1)
            try:
                tail = wav.readframes(2)
            except RuntimeError:
                # wave's internal RIFF seek rejects positions past the declared container.
                tail = b""
            if len(tail) != channels * 2:
                raise ValueError("Truncated or misaligned WAV PCM")
    except EOFError as exc:
        raise ValueError("Incomplete WAV header") from exc
    return audio


def encode_opus(audio):
    from core.utils.util import audio_bytes_to_data_stream

    frames = []
    audio_bytes_to_data_stream(audio, "wav", True, frames.append, sample_rate=16000)
    if not frames or len(frames) > 501:
        raise ValueError("Opus duration exceeds limit")
    return frames


_MAX_CLAIM_GRANT_AGE_S = 60.0
_ALLOWED_CLAIM_GRANT_KEYS = frozenset({
    "claim_kind",
    "device_id",
    "lease_id",
    "source_age_s",
    "max_age_s",
    "started_mono",
    "started_cont",
    "turn_id",
})
_REQUIRED_CLAIM_GRANT_KEYS = frozenset({
    "claim_kind",
    "device_id",
    "lease_id",
    "source_age_s",
    "max_age_s",
    "started_mono",
})


def _valid_claim_clock(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(float(value)) and float(value) >= 0.0


_CLAIM_KIND_MAX_AGE_S = _MappingProxyType({"fuel_receipt": 0.5})


def validated_claim_grant(
    raw: object, *, device_id: str, lease_id: str | None,
) -> dict[str, object]:
    """Validate an immutable measured-speech claim grant bound to device & lease."""
    if type(raw) is not dict:
        raise ValueError("Speech claim_grant must be a JSON object")
    keys = set(raw)
    if keys - _ALLOWED_CLAIM_GRANT_KEYS or not (_REQUIRED_CLAIM_GRANT_KEYS <= keys):
        raise ValueError("Invalid speech claim_grant fields")
    kind = raw["claim_kind"]
    if type(kind) is not str or kind not in _CLAIM_KIND_MAX_AGE_S:
        raise ValueError("Unsupported speech claim_grant kind")
    kind_ceiling = _CLAIM_KIND_MAX_AGE_S[kind]
    if raw["device_id"] != device_id:
        raise RuntimeError("Speech claim_grant device mismatch")
    if type(raw["lease_id"]) is not str or not raw["lease_id"] or raw["lease_id"] != lease_id:
        raise RuntimeError("Speech claim_grant lease mismatch")
    if "turn_id" in raw and (type(raw["turn_id"]) is not int or raw["turn_id"] < 0):
        raise ValueError("Invalid speech claim_grant turn_id")
    source_age_s = raw["source_age_s"]
    max_age_s = raw["max_age_s"]
    started_mono = raw["started_mono"]
    started_cont = raw.get("started_cont")
    if (
        not _valid_claim_clock(source_age_s)
        or not _valid_claim_clock(max_age_s)
        or not 0.0 < float(max_age_s) <= min(_MAX_CLAIM_GRANT_AGE_S, kind_ceiling)
        or not _valid_claim_clock(started_mono)
    ):
        raise ValueError("Invalid or non-finite speech claim_grant timing")
    if continuous_clock_supported():
        if not _valid_claim_clock(started_cont):
            raise ValueError("Missing suspend-aware clock in speech claim_grant")
    elif started_cont is not None and not _valid_claim_clock(started_cont):
        raise ValueError("Invalid continuous clock in speech claim_grant")
    return {
        "claim_kind": kind,
        "device_id": device_id,
        "lease_id": lease_id,
        "source_age_s": float(source_age_s),
        "max_age_s": float(max_age_s),
        "started_mono": float(started_mono),
        "started_cont": float(started_cont) if started_cont is not None else None,
        **({"turn_id": raw["turn_id"]} if "turn_id" in raw else {}),
    }


def claim_grant_fresh(grant: dict[str, object]) -> bool:
    """True only while original source age + awake/sleep elapsed < max_age_s."""
    return fuel_sample_fresh(
        grant["source_age_s"],
        grant["started_mono"],
        grant["started_cont"],
        now_mono=time.monotonic(),
        now_cont=continuous_monotonic(),
        max_age_s=grant["max_age_s"],
    )


async def transmit(
    conn, text, frames, *, passive: bool = False, claim_grant: dict | None = None,
):
    from core.handle.sendAudioHandle import send_tts_message

    global active_device_id
    if type(passive) is not bool:
        raise ValueError("Passive speech flag must be a boolean")
    validated_claim = (
        validated_claim_grant(claim_grant, device_id=conn.device_id, lease_id=lease_token)
        if claim_grant is not None
        else None
    )

    def claim_allows_send() -> bool:
        return validated_claim is None or claim_grant_fresh(validated_claim)

    if not claim_allows_send():
        raise RuntimeError("Speech claim deadline expired before decoder transmission")
    if conn.conn_from_mqtt_gateway:
        raise ValueError("Speech bridge currently requires direct Xiaozhi WebSocket transport")
    # This is the SAME physical decoder used by native MiniCPM. Preserve
    # Mac proactive and social pet speech, but never let it overlap a human
    # voice/tool answer or a peer robot's already claimed speech.
    # The human generation must be captured BEFORE yielding to the async
    # native speaker lease. Otherwise a VAD race can reset client_abort and
    # accidentally restart a superseded proactive remark.
    generation = interrupt_generation.get(conn.device_id, 0)
    native = _native_adapter()
    begin = getattr(native, "begin_external_speech", None)
    leased = False
    if callable(begin):
        leased = await begin(conn, passive=True) if passive else await begin(conn)
        if not leased:
            raise RuntimeError("Live human/native tool speech owns the Xiaozhi speaker")
    if (connections.get(conn.device_id) is not conn or not muted(conn.device_id)
            or generation != interrupt_generation.get(conn.device_id, 0)
            or coordinated_speech_preempted()
            or not claim_allows_send()):
        # The lease succeeded, but a real human started speaking or the
        # measured claim expired while awaiting it. Release it BEFORE raising.
        if leased:
            await native.end_external_speech(conn)
        raise RuntimeError(
            "Speech interrupted or claim expired before the speaker lease started"
        )
    active_device_id = conn.device_id
    voice_frames.pop(conn.device_id, None)
    voice_last_frame_at.pop(conn.device_id, None)
    # The speaker lock and callers serialize transmission, but cancellation
    # does not wait for that lock. Capture generation before clearing stale
    # abort state; once interrupted this exact transmission cannot restart.
    conn.client_abort = False
    conn.client_is_speaking = True
    control = getattr(native, "send_external_tts_control", None)
    async def send_control(state: str, content: str | None = None) -> None:
        async def deliver():
            await send_tts_message(conn, state, content)
        if leased and callable(control):
            await control(conn, generation, deliver, pre_send_check=current)
        else:
            if not current():
                raise RuntimeError(
                    "Coordinated speech lease expired or interrupted before TTS control send"
                )
            await deliver()

    def current() -> bool:
        return (
            connections.get(conn.device_id) is conn and not conn.client_abort
            and generation == interrupt_generation.get(conn.device_id, 0)
            and muted(conn.device_id) and not coordinated_speech_preempted()
            and claim_allows_send()
        )

    async def stream():
        global lease_transmission_started
        # Even a failed START send may have reached the decoder.
        lease_transmission_started = True
        await send_control("start")
        if passive:
            record_passive = getattr(native, "record_external_passive_start", None)
            if not leased or not callable(record_passive):
                raise RuntimeError(
                    "Native adapter cannot account for passive fleet speech"
                )
            await record_passive(conn)
        # The real microphone may have interrupted during the async START.
        # Never publish even the old caption or subsequent Opus in that case.
        if not current():
            raise RuntimeError("Speech interrupted or claim expired before the first sentence")
        await send_control("sentence_start", text)
        for packet in frames:
            if not current():
                raise RuntimeError("Speech interrupted, expired or session closed")
            # Reuse the firmware's existing 16 kHz mono, 60 ms Opus
            # framing. The native adapter already owns the device send lock:
            # a human STOP must not race past an in-flight Mac Opus packet.
            send_native = getattr(native, "send_external_opus", None)
            packet_started = time.monotonic()
            if leased and callable(send_native):
                await send_native(conn, packet, generation, pre_send_check=current)
            else:
                async with _fallback_device_send_lock(conn.device_id):
                    if not current():
                        raise RuntimeError("Speech interrupted or expired before Opus packet")
                    await conn.websocket.send(packet)
            conn.last_activity_time = time.time() * 1000
            # Transport time already consumed part of this 60 ms frame.
            # Never add a second full frame of delay after the socket send.
            await asyncio.sleep(max(0.0, 0.06 - (time.monotonic() - packet_started)))
        await asyncio.sleep(0.24)  # estimated buffer tail; no physical playback acknowledgement
        if not current():
            raise RuntimeError("Speech interrupted or expired during playback tail")

    async def retire():
        global active_device_id
        stop_confirmed = False
        try:
            async def send_stop():
                # Mac Opus is already paced. An incomplete stream must discard
                # queued decoder audio, not wait on Xiaozhi's unrelated TTS queue.
                flush = not completed or not current()
                if flush or (leased and callable(control)):
                    if getattr(conn, "websocket", None) is None:
                        raise ConnectionError("No head socket for Mac STOP")
                    await conn.websocket.send(json.dumps({
                        "type": "tts", "state": "stop",
                        "session_id": getattr(conn, "session_id", None),
                        **({"flush": True} if flush else {}),
                    }))
                else:
                    await send_tts_message(conn, "stop")
            if leased and callable(control):
                await control(conn, generation, send_stop, terminal=True)
            else:
                async with asyncio.timeout(0.8), _fallback_device_send_lock(conn.device_id):
                    if connections.get(conn.device_id) is not conn:
                        raise RuntimeError("Head replaced before Mac STOP")
                    await send_stop()
                    if connections.get(conn.device_id) is not conn:
                        raise RuntimeError("Head replaced during Mac STOP")
            # A sent transport command is not an acoustic playback ACK,
            # but a failed send must never release the five-pet speaker.
            stop_confirmed = True
        finally:
            try:
                conn.clearSpeakStatus()
            finally:
                if active_device_id == conn.device_id:
                    active_device_id = None
                if leased:
                    if stop_confirmed:
                        await native.end_external_speech(conn)
                    else:
                        await native.end_external_speech(
                            conn, stop_confirmed=False,
                        )

    completed = False
    cancelled = None
    try:
        await stream()
        completed = True
    except asyncio.CancelledError as exc:
        cancelled = exc
    finally:
        # Join the bounded STOP and lease release under the device speaker lock. Cancelling
        # an asyncio.wait waiter does not cancel the task it owns.
        retirement = asyncio.create_task(retire())
        while not retirement.done():
            try:
                await asyncio.wait({retirement})
            except asyncio.CancelledError as exc:
                cancelled = cancelled or exc
        if cancelled is not None:
            raise cancelled from (None if retirement.cancelled() else retirement.exception())
        retirement.result()
    if not current():
        raise RuntimeError("Speech interrupted or expired during STOP")


def _build_auth_middleware(expected_digest: bytes):
    """Enforce per-app bearer token authentication and consistent JSON errors."""

    @web.middleware
    async def auth(request, handler):
        values = request.headers.getall("Authorization", [])
        if len(values) != 1 or not values[0].isascii():
            raise web.HTTPUnauthorized()
        scheme, _, credential = values[0].partition(" ")
        if (
            scheme.lower() != "bearer"
            or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", credential)
            or not secrets.compare_digest(
                hashlib.sha256(credential.encode("ascii")).digest(), expected_digest
            )
        ):
            raise web.HTTPUnauthorized()
        try:
            return await handler(request)
        except (ValueError, wave.Error) as exc:
            raise web.HTTPBadRequest(text=str(exc)) from exc
        except RuntimeError as exc:
            raise web.HTTPConflict(text=str(exc)) from exc

    return auth


def _parse_session_request(body: object) -> tuple[bool, frozenset[str], bool, str]:
    """Validate `/session` payload and normalize its device set and lease token."""
    if type(body) is not dict:
        raise ValueError("Request body must be a JSON object")
    ids = body.get("device_ids")
    passive = body.get("passive", False)
    if type(passive) is not bool:
        raise ValueError("passive must be a boolean")
    if (
        not isinstance(ids, list)
        or not ids
        or len(ids) > 5
        or not all(isinstance(i, str) for i in ids)
    ):
        raise ValueError("Choose one to five device IDs")
    selected = frozenset(ids)
    if len(selected) != len(ids) or not selected.issubset(set(device_map().values())):
        raise ValueError("Unknown or duplicate device identity")
    token = body.get("lease_id")
    # Older grant-only callers may receive an issued token, but every
    # release and send must present that exact opaque grant identity.
    if body.get("enabled") is True and token is None:
        token = secrets.token_hex(16)
    if not isinstance(token, str) or re.fullmatch(r"[0-9a-f]{32}", token) is None:
        raise ValueError("Valid per-grant lease_id required")
    enabled = body.get("enabled")
    if type(enabled) is not bool:
        raise ValueError("enabled must be a boolean")
    return enabled, selected, passive, token


def retire_idle_passive_lease() -> bool:
    """Retire an idle passive Mac reservation before transmission starts.

    Preserves turn generations for pending native P2 work while keeping active,
    stopping, direct, or speaking leases strictly fenced.
    """
    global lease_ids, lease_until, lease_until_cont, lease_passive
    global lease_transmission_started, lease_token, last_released_lease
    if (
        not lease_ids
        or not lease_passive
        or lease_stopping
        or lease_transmission_started
        or any(speaker_locks[d].locked() for d in lease_ids if d in speaker_locks)
        or active_device_id is not None
        or human_speech_active()
    ):
        return False
    for device in lease_ids:
        conn = connections.get(device)
        if conn is None:
            continue
        tts = getattr(conn, "tts", None)
        if (
            getattr(conn, "client_is_speaking", False)
            or getattr(conn, "calling", False)
            or (tts is not None and (
                not tts.tts_text_queue.empty()
                or not tts.tts_audio_queue.empty()
            ))
        ):
            return False
    if lease_token is not None:
        last_released_lease = (lease_token, lease_ids, lease_passive)
    lease_ids = frozenset()
    lease_until = 0.0
    lease_until_cont = 0.0
    lease_passive = False
    lease_transmission_started = False
    lease_token = None
    return True


def _grant_session_lease(selected: frozenset[str], passive: bool, token: str) -> None:
    """Admit a coordinated speech lease when acoustic and native gates allow."""
    global lease_ids, lease_until, lease_until_cont
    global lease_passive, lease_transmission_started, lease_token, lease_human_generation
    global lease_voice_turns
    if last_released_lease is not None and token == last_released_lease[0]:
        raise RuntimeError("Previously released lease identity reused")
    if passive and len(selected) != 1:
        raise ValueError("Passive initiative must own exactly one robot")
    native = _native_adapter()
    if native is not None and any(
        (
            floor_fn(device)
            if callable(floor_fn := getattr(native, "owns_speech_floor", None))
            else native.active(device)
        )
        for device in device_map().values()
    ):
        raise RuntimeError("Native realtime model owns the shared fleet speech floor")
    if passive:
        allowed = getattr(native, "passive_speech_allowed", None)
        if not callable(allowed):
            raise RuntimeError("Native adapter lacks the shared passive speech budget")
        if not allowed():
            raise RuntimeError("Passive fleet speech cooldown is active")
    # A deliberate physical touch bypasses the passive chatter
    # timer, never the authenticated human speech floor.
    # A gap in callbacks is not a speech end. Keep the open turn's input
    # available to resume before granting optional speech on any pet.
    if human_speech_active() or (passive and active_idle_speech_robots()):
        raise RuntimeError("A human turn owns the speech floor")
    # Expiry revokes permission, not the old sender's ownership of
    # the transmit/STOP critical section. Do not admit its successor
    # until that section has settled, even for a different device.
    if (
        lease_stopping
        or any(lock.locked() for lock in speaker_locks.values())
        or _lease_active()
    ):
        raise RuntimeError("A coordinated session is already active")
    for device in selected:
        conn = connections.get(device)
        if conn is None or conn.tts is None:
            raise RuntimeError("Selected robot is offline or audio is not ready")
    # A single-pet grant still shares the room's acoustic floor.
    for conn in connections.values():
        tts = getattr(conn, "tts", None)
        if (
            conn.client_is_speaking
            or conn.calling
            or (tts is not None and (
                not tts.tts_text_queue.empty()
                or not tts.tts_audio_queue.empty()
            ))
        ):
            raise RuntimeError("Wait for the current robot speech to finish")
    lease_ids = selected
    lease_until = time.monotonic() + 305
    lease_until_cont = continuous_monotonic() + 305
    lease_passive = passive
    lease_transmission_started = False
    lease_token = token
    lease_human_generation = fleet_human_generation
    # The device ID can outlive its connection while the Mac synthesizes a line.
    lease_voice_turns = {device: voice_turn_generation.get(device, 0) for device in selected}


async def _release_session_lease(
    selected: frozenset[str], passive: bool, token: str,
) -> dict | None:
    """Release the matching lease and await any in-flight speaker cleanup."""
    if lease_token != token:
        # Retrying an already completed stop is safe only when no
        # replacement session now owns the shared acoustic floor.
        if not lease_ids and last_released_lease == (token, selected, passive):
            return {
                "device_ids": sorted(selected),
                "enabled": False,
                "expires_in_seconds": 0,
                "lease_id": token,
                **({"passive": True} if passive else {}),
            }
        raise RuntimeError("Session lease incarnation differs")
    if lease_ids and lease_ids != selected:
        raise RuntimeError("Session identities differ")
    if lease_ids and passive is not lease_passive:
        raise RuntimeError("Session passive mode differs")
    if not lease_stopping:
        for device in lease_ids:
            interrupt_generation[device] = interrupt_generation.get(device, 0) + 1
            if device in connections and device not in human_interrupted_devices:
                connections[device].client_abort = True
        _start_lease_cleanup()
    if lease_cleanup_task is not None:
        await asyncio.shield(lease_cleanup_task)
    return None


async def _read_speech_request(request):
    try:
        return await request.json(loads=loads_strict)
    except (ValueError, RecursionError):
        raise ValueError("Request body must be a JSON object") from None


async def _handle_session(request):
    enabled, selected, passive, token = _parse_session_request(await _read_speech_request(request))
    if enabled:
        _grant_session_lease(selected, passive, token)
    else:
        idempotent = await _release_session_lease(selected, passive, token)
        if idempotent is not None:
            return web.json_response(idempotent)
    response = {
        "device_ids": sorted(selected),
        "enabled": enabled,
        "expires_in_seconds": 305 if enabled else 0,
        "lease_id": token,
    }
    if passive:
        response["passive"] = True
    return web.json_response(response)


async def _handle_speak(request):
    global _pending_speak_requests, _pending_speak_bytes
    body = await _read_speech_request(request)
    if type(body) is not dict:
        raise ValueError("Request body must be a JSON object")
    device, text = body.get("device_id"), body.get("text")
    request_token = body.get("lease_id")
    connection = connections.get(device) if isinstance(device, str) else None
    if (connection is None or lease_stopping or not muted(device)
            or not isinstance(request_token, str)
            or request_token != lease_token):
        raise RuntimeError("No active matching coordinated session for this robot")
    if coordinated_speech_preempted():
        raise RuntimeError("Coordinated session interrupted by human speech")
    if lease_voice_turns.get(device) != voice_turn_generation.get(device, 0):
        raise RuntimeError("Coordinated speech target disconnected after grant")
    if not isinstance(text, str) or not 1 <= len(text) <= 2000:
        raise ValueError("Speech text must be 1..2000 characters")
    raw_wav = body.get("wav_base64")
    if not isinstance(raw_wav, str) or len(raw_wav) > 5_600_000:
        raise ValueError("WAV payload exceeds limit")
    claim_grant = (
        validated_claim_grant(
            body["claim_grant"], device_id=device, lease_id=request_token,
        )
        if "claim_grant" in body
        else None
    )
    if claim_grant is not None and not claim_grant_fresh(claim_grant):
        raise RuntimeError("Speech claim deadline expired before queue admission")
    encoded_bytes = len(raw_wav)
    request_limit = max(_MAX_PENDING_SPEAK_REQUESTS, len(device_map()) + 2)
    if (_pending_speak_requests >= request_limit
            or _pending_speak_bytes + encoded_bytes > _MAX_PENDING_SPEAK_BYTES):
        raise RuntimeError("Speech admission queue busy; retry shortly")
    _pending_speak_requests += 1
    _pending_speak_bytes += encoded_bytes
    try:
        audio = wav_audio(raw_wav)
        # Snapshot before the potentially long speaker queue and Opus encoding.
        # Never clear a more recent interrupt by beginning an obsolete request.
        generation = interrupt_generation.get(device, 0)
        async with asyncio.timeout(40):
            async with speaker_lock_for(device):
                if (lease_stopping or not muted(device) or connections.get(device) is not connection
                        or coordinated_speech_preempted()
                        or request_token != lease_token
                        or generation != interrupt_generation.get(device, 0)
                        or (claim_grant is not None and not claim_grant_fresh(claim_grant))):
                    raise RuntimeError(
                        "Coordinated session stopped, interrupted, expired or robot disconnected"
                    )
                frames = await encode_opus_owned(audio)
                if (lease_stopping or not muted(device) or connections.get(device) is not connection
                        or coordinated_speech_preempted()
                        or request_token != lease_token
                        or generation != interrupt_generation.get(device, 0)
                        or (claim_grant is not None and not claim_grant_fresh(claim_grant))):
                    raise RuntimeError(
                        "Coordinated session stopped, interrupted, expired or robot disconnected"
                    )
                transmit_kwargs: dict[str, object] = {}
                if lease_passive:
                    transmit_kwargs["passive"] = True
                if claim_grant is not None:
                    transmit_kwargs["claim_grant"] = claim_grant
                await transmit(connection, text, frames, **transmit_kwargs)
    finally:
        _pending_speak_requests -= 1
        _pending_speak_bytes -= encoded_bytes
    return web.json_response({
        "device_id": device, "transmitted": True,
        "physical_playback_verified": False,
    })


async def _handle_interrupt(request):
    """Immediate authenticated head DMA flush without awaiting speaker_lock_for(device).

    Only the specified registered device is canceled. The generation bump
    fences previously queued, encoding and transmitting requests. A returned
    result acknowledges the request to flush, not queue drain or audible stop.
    """
    body = await _read_speech_request(request)
    device = body.get("device_id") if isinstance(body, dict) else None
    revoke = body.get("revoke_initiative", False) if isinstance(body, dict) else False
    monitor_lost = body.get("monitor_unavailable", False) if isinstance(body, dict) else False
    if type(revoke) is not bool or type(monitor_lost) is not bool or (revoke and monitor_lost):
        raise ValueError("Exactly one valid operator or monitor interruption reason required")
    if not isinstance(device, str) or device not in device_map().values():
        raise ValueError("Known device_id required")
    connection = connections.get(device)
    if connection is None:
        raise RuntimeError("Robot is offline")
    interrupt_generation[device] = interrupt_generation.get(device, 0) + 1
    flush_gen = interrupt_generation[device]
    connection.client_abort = True
    if revoke or monitor_lost:
        _invalidate_tool_turn(device)
    deadline = time.monotonic() + _LOCAL_STOP_DEADLINE_S
    waiter_key = (device, flush_gen)
    ack_future: asyncio.Future = asyncio.get_running_loop().create_future()
    _flush_ack_waiters[waiter_key] = (connection, ack_future)
    # A normal VAD barge cancels just this response generation. An
    # operator explicitly revokes future unsolicited initiative. These
    # intents must never share a hidden quiet-mode side effect.
    stopped_native = False
    native = None
    ack = None
    try:
        try:
            native = _native_adapter()
            if native is not None:
                action = getattr(
                    native,
                    "suspend_proactive_for_operator" if revoke else
                    "suspend_proactive_for_monitor_loss" if monitor_lost else
                    "on_barge",
                    None,
                )
                if callable(action):
                    kwargs = _accepted_kwargs(
                        action, flush_generation=flush_gen, deadline=deadline,
                    )
                    stopped_native = await action(connection, **kwargs) is True
        except Exception as exc:
            # An unavailable native module, broken model connection or
            # failed remote cancel is NEVER allowed to suppress the physical
            # XIAO STOP fallback. Sending STOP twice is safer than sending
            # none; its decoder flush is an idempotent safety action.
            _log_optional_failure("operator_interrupt", exc)
            stopped_native = False
        if not stopped_native:
            # A Mac Opus packet can still be in flight when the native model
            # session is absent. Use its shared physical device lock before
            # requesting DMA flush, not an unordered direct WebSocket STOP.
            await _send_urgent_flush_stop(
                connection, native, flush_generation=flush_gen, deadline=deadline,
            )
        remaining = max(0.0, deadline - time.monotonic())
        if ack_future.done() and not ack_future.cancelled():
            ack = ack_future.result()
        elif remaining > 0.0:
            try:
                ack = await asyncio.wait_for(asyncio.shield(ack_future), timeout=remaining)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                ack = None
    finally:
        current_entry = _flush_ack_waiters.get(waiter_key)
        if current_entry is not None and current_entry[1] is ack_future:
            _flush_ack_waiters.pop(waiter_key, None)
        if not ack_future.done():
            ack_future.cancel()
    valid_ack = (
        isinstance(ack, dict)
        and connections.get(device) is connection
        and ack.get("flush_generation") == flush_gen
    )
    payload: dict[str, object] = {
        "interrupted": True,
        "device_id": device,
        "head_flush_requested": True,
        "head_flush_acknowledged": valid_ack,
        "head_queue_drained": bool(
            valid_ack and ack["queue_drained"] is True and ack["queued_pcm_samples"] == 0
        ),
        "flush_generation": flush_gen,
        "audible_stop_verified": False,
    }
    if valid_ack:
        payload["queued_pcm_samples"] = ack["queued_pcm_samples"]
    return web.json_response(payload)


async def _handle_voice_readiness(request):
    """Read the actual connected Xiaozhi session, not a stored configuration.

    The server cannot verify analog acoustic AEC performance or audible
    cancellation. Preserve these false flags until measured WAV trials.
    """
    device = request.query.get("device_id")
    if device not in device_map().values():
        raise ValueError("Known device_id required")
    conn = connections.get(device)
    connected = conn is not None
    mode = getattr(conn, "client_listen_mode", None) if connected else None
    if mode not in ("auto", "manual", "realtime"):
        mode = None
    selector_wired = _voice_selector_wired(device)
    native_info = (
        native.status(device) if (native := _native_adapter()) is not None
        else {
            "native_backend_connected": False,
            "head_audio_playback_acknowledged": False,
            # Acoustic voice identity is not qualified until physical rendering is verified.
            "native_voice_identity_qualified": False,
            "per_pet_voice_selector_wired": selector_wired,
        }
    )
    aec_configured, aec_reference_healthy = _device_aec_telemetry(conn)
    return web.json_response({
        "device_id": device,
        "connected": connected,
        "reported_listen_mode": mode,
        "realtime_audio_path_available": connected and mode == "realtime",
        "speaking": bool(getattr(conn, "client_is_speaking", False)) if connected else False,
        "device_aec_configured": aec_configured,
        "device_aec_reference_healthy": aec_reference_healthy,
        "device_aec_measured": False,
        "microphone_double_talk_measured": False,
        "audible_flush_measured": False,
        "natural_barge_in_certified": False,
        "stop_latency": stop_latency_summary(),
        "native_omni": native_info,
    })


async def _handle_voice_events(request):
    """Replay actual interruption metadata without raw voice or model text."""
    raw = request.query.get("after", "0")
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 19:
        raise ValueError("Invalid voice event cursor")
    after = int(raw)
    if after > 0x7fffffffffffffff:
        raise ValueError("Voice event cursor out of range")
    if request.query.get("bootstrap") == "1":
        return web.json_response(
            {
                "cursor": voice_event_cursor, "events": [],
                "reset": False, "lost": False,
                "active_human_robots": active_idle_speech_robots(),
                "stale_human_robots": stale_idle_speech_robots(),
                "voice_turn_generations": current_voice_turn_generations(),
            },
            headers={
                "X-Desk-Robot-Bridge-Session": BRIDGE_SESSION_ID,
                "X-Desk-Robot-Event-Timestamps": "{}",
            },
        )
    if after > voice_event_cursor:
        return web.json_response(
            {
                "cursor": voice_event_cursor, "events": [],
                "reset": True, "lost": False,
                "active_human_robots": active_idle_speech_robots(),
                "stale_human_robots": stale_idle_speech_robots(),
                "voice_turn_generations": current_voice_turn_generations(),
            },
            headers={
                "X-Desk-Robot-Bridge-Session": BRIDGE_SESSION_ID,
                "X-Desk-Robot-Event-Timestamps": "{}",
            },
        )
    earliest = (voice_event_history[0].event["seq"] if voice_event_history
                else voice_event_cursor + 1)
    events = []
    ts_map = {}
    for row in voice_event_history:
        if (seq := row.event["seq"]) > after:
            events.append(row.event)
            ts_map[str(seq)] = row.captured_us
    return web.json_response(
        {
            "cursor": voice_event_cursor,
            "events": events,
            "reset": False, "lost": after < earliest - 1,
            "active_human_robots": active_idle_speech_robots(),
            "stale_human_robots": stale_idle_speech_robots(),
            "voice_turn_generations": current_voice_turn_generations(),
        },
        headers={
            "X-Desk-Robot-Bridge-Session": BRIDGE_SESSION_ID,
            "X-Desk-Robot-Event-Timestamps": json.dumps(ts_map, separators=(",", ":")),
        },
    )


def create_app():
    token = os.environ.get("DESK_ROBOT_SPEECH_TOKEN", "")
    if len(token) < 24 or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        raise ValueError("Set private DESK_ROBOT_SPEECH_TOKEN to a valid ASCII bearer token")
    expected_digest = hashlib.sha256(token.encode("ascii")).digest()
    device_map()
    app = web.Application(
        middlewares=[_build_auth_middleware(expected_digest)],
        client_max_size=5_700_000,
    )
    app.router.add_get("/events", _handle_voice_events)
    app.router.add_post("/session", _handle_session)
    app.router.add_post("/speak", _handle_speak)
    app.router.add_post("/interrupt", _handle_interrupt)
    app.router.add_get("/voice-readiness", _handle_voice_readiness)
    return app


def _voice_selector_wired(device: str) -> bool:
    """Return True when this device maps to a validated per-pet Kokoro voice."""
    robot_id = robot_for_device(device)
    if robot_id is None:
        return False
    raw = os.environ.get("DESK_ROBOT_NATIVE_VOICE_MAP", "")
    if not raw:
        return False
    try:
        mapping = json.loads(raw)
    except ValueError:
        return False
    voice = mapping.get(robot_id) if isinstance(mapping, dict) else None
    return isinstance(voice, str) and bool(
        re.fullmatch(r"[a-z]{2}_[a-z][a-z0-9_]{0,31}", voice)
    )


def _is_valid_bridge_token(value: str) -> bool:
    return (
        isinstance(value, str)
        and len(value) >= 24
        and re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", value) is not None
    )


def _validated_loopback_coordinator_url(base_url: str | None = None) -> str:
    raw_url = (
        base_url if base_url is not None else os.environ.get("DESK_ROBOT_COORDINATOR_URL", "")
    ).strip().rstrip("/")
    parsed = urlsplit(raw_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("DESK_ROBOT_COORDINATOR_URL must be an explicit loopback http(s) URL")
    host = parsed.hostname.strip("[]").lower()
    is_loopback = host == "localhost"
    if not is_loopback:
        try:
            is_loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_loopback = False
    if not is_loopback:
        raise ValueError("Unified brain turn routing requires a loopback Mac coordinator URL")
    return raw_url


def unified_turn_configured() -> bool:
    """True when loopback Mac coordinator URL and distinct tool/speech tokens are set."""
    try:
        _validated_loopback_coordinator_url()
    except ValueError:
        return False
    tool_token = os.environ.get("DESK_ROBOT_TOOL_TOKEN", "").strip()
    speech_token = os.environ.get("DESK_ROBOT_SPEECH_TOKEN", "").strip()
    return (
        _is_valid_bridge_token(tool_token)
        and _is_valid_bridge_token(speech_token)
        and not secrets.compare_digest(tool_token, speech_token)
    )


async def forward_unified_turn(
    robot_id: str,
    text: str,
    *,
    device_id: str,
    voice_turn_generation: int,
    active_target: str | None = None,
    event_id: str | None = None,
    base_url: str | None = None,
    tool_token: str | None = None,
    signing_token: str | None = None,
    timeout_s: float = 35.0,
    current_check: Callable[[], bool] | None = None,
) -> dict[str, object] | None:
    """Forward a registered voice turn to Mac POST /v1/pet/{robot_id}/voice-turn.

    Authenticates strictly with DESK_ROBOT_TOOL_TOKEN + HMAC receipt signed by
    DESK_ROBOT_SPEECH_TOKEN (never DESK_ROBOT_OPERATOR_TOKEN). Returns None if
    superseded by a newer turn or reconnect.
    """
    if not isinstance(robot_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,64}", robot_id) is None:
        raise ValueError("Invalid robot_id for unified brain turn")
    if (
        not isinstance(text, str)
        or "\x00" in text
        or not 1 <= len(text.strip()) <= 800
    ):
        raise ValueError("Unified turn text must be 1..800 characters")
    if (
        not isinstance(device_id, str)
        or not 1 <= len(device_id.strip()) <= 64
        or "\x00" in device_id
    ):
        raise ValueError("Invalid device_id for unified brain turn")
    if not valid_voice_turn_generation(voice_turn_generation):
        raise ValueError("Invalid voice_turn_generation for unified brain turn")
    raw_url = _validated_loopback_coordinator_url(base_url)
    auth_token = (
        tool_token if tool_token is not None else os.environ.get("DESK_ROBOT_TOOL_TOKEN", "")
    ).strip()
    receipt_key = (
        signing_token
        if signing_token is not None
        else os.environ.get("DESK_ROBOT_SPEECH_TOKEN", "")
    ).strip()
    if (
        not _is_valid_bridge_token(auth_token)
        or not _is_valid_bridge_token(receipt_key)
        or secrets.compare_digest(auth_token, receipt_key)
    ):
        raise ValueError(
            "Valid distinct DESK_ROBOT_TOOL_TOKEN and DESK_ROBOT_SPEECH_TOKEN are required"
        )
    if callable(current_check) and not current_check():
        return None
    clean_target = (
        active_target.strip()[:80]
        if isinstance(active_target, str) and active_target.strip()
        else None
    )
    if event_id is not None:
        if not isinstance(event_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,96}", event_id) is None:
            raise ValueError("Invalid event_id for unified brain turn")
        resolved_event_id = event_id
    else:
        dev_hash = hashlib.sha256(device_id.strip().encode("utf-8")).hexdigest()[:8]
        resolved_event_id = f"vx_{BRIDGE_SESSION_ID}_{dev_hash}_{voice_turn_generation}"
    payload: dict[str, object] = {
        "text": text.strip(),
        "active_target": clean_target,
        "event_id": resolved_event_id,
    }
    raw_body = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    body_sha256 = hashlib.sha256(raw_body).hexdigest()
    path = f"/v1/pet/{robot_id}/voice-turn"
    url = f"{raw_url}{path}"
    headers = {
        "Authorization": f"Bearer {auth_token}",
        "Content-Type": "application/json",
        **tool_receipt_headers(
            receipt_key, robot_id, device_id.strip(), BRIDGE_SESSION_ID,
            voice_turn_generation, "POST", path, "", body_sha256,
        ),
    }
    timeout = aiohttp.ClientTimeout(total=timeout_s)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
        async with session.post(url, data=raw_body, headers=headers) as resp:
            if callable(current_check) and not current_check():
                return None
            resp.raise_for_status()
            body = await resp.json(loads=loads_strict)
            if callable(current_check) and not current_check():
                return None
            if not isinstance(body, dict):
                raise RuntimeError("Unified brain turn returned non-object JSON")
            return body


async def start():
    runner = web.AppRunner(create_app())
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 8766).start()
    except BaseException:
        await runner.cleanup()
        raise
    return runner
