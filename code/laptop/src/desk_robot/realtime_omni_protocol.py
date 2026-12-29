"""Opt-in vLLM-Omni realtime wire protocol for native audio/video duplex.

Adapted to the documented upstream OpenAI Realtime-compatible protocol:
https://github.com/vllm-project/vllm-omni/blob/main/docs/serving/realtime_duplex_api.md

This module does NOT drive the XIAO speaker or bypass the pinned Xiaozhi
session. An actual adapter must bring real, authenticated head PCM and camera
frames, route generated 24 kHz PCM through the existing Opus speaker owner,
and report only physically acknowledged playback. Nothing here can arm,
charge or move a robot. Default deployment remains Xiaozhi + Ollama.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from typing import Literal, get_args
from urllib.parse import urlsplit

# Shared by the Mac API, registered tools and grounded job replies.
PickupColor = Literal["red", "blue", "green", "yellow"]
PICKUP_COLORS = get_args(PickupColor)

DEFAULT_COORDINATOR_URL = "http://127.0.0.1:8765"
MAX_IMAGE_BYTES = 1_000_000
MAX_PET_NAME_INPUT = 4 * 32  # A single NFC character can decompose to four code points.


def pet_name_key(value: object) -> str | None:
    """Compare bounded spoken addresses, never device IDs or display text."""
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_PET_NAME_INPUT:
        return None
    name = unicodedata.normalize("NFC", value)
    if (len(name) > 32 or not name[0].isalpha()
            or any(not (c.isalnum() or c in " _-" or unicodedata.category(c) in {"Mn", "Mc"})
                   for c in name)):
        return None
    return unicodedata.normalize("NFC", " ".join(name.split()).casefold())


def is_bounded_jpeg(value: object, *, max_bytes: int = MAX_IMAGE_BYTES) -> bool:
    """Check wire framing and byte bounds, not semantic JPEG decodability."""
    return (
        isinstance(value, bytes)
        and 10 <= len(value) <= max_bytes
        and value.startswith(b"\xff\xd8")
        and value.endswith(b"\xff\xd9")
    )


def coordinator_base_url(value: str | None = None) -> str:
    """Return the operator-controlled validated loopback coordinator origin."""
    raw = os.environ.get("DESK_ROBOT_COORDINATOR_URL") if value is None else value
    if raw is None:
        return DEFAULT_COORDINATOR_URL
    if type(raw) is not str or not raw or any(ch.isspace() or ord(ch) < 32 for ch in raw):
        raise ValueError("Coordinator URL must be a plain loopback http:// origin")
    parsed = urlsplit(raw)
    if (
        parsed.scheme != "http"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or parsed.hostname is None
    ):
        raise ValueError(
            "Coordinator URL must be a loopback http:// origin without credentials, path, or query"
        )
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Coordinator URL port is invalid") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Coordinator URL port out of range")
    host = parsed.hostname.lower()
    is_loopback = host == "localhost"
    if not is_loopback:
        try:
            is_loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_loopback = False
    if not is_loopback:
        raise ValueError("Coordinator URL must target loopback (127.0.0.1, ::1, or localhost)")
    formatted_host = f"[{host}]" if ":" in host else host
    return f"http://{formatted_host}" if port is None else f"http://{formatted_host}:{port}"


def valid_bridge_session_id(value: object) -> bool:
    """Bound the process identity used by authenticated events and tool receipts."""
    return (
        type(value) is str and 1 <= len(value) <= 128 and value.isascii()
        and all(ch.isalnum() or ch in "_-" for ch in value)
    )


def valid_voice_turn_generation(value: object) -> bool:
    """Generation zero belongs to the first registered turn. Missing is never zero."""
    return type(value) is int and 0 <= value <= 0x7FFFFFFFFFFFFFFF


def tool_receipt_message(
    robot_id: str, device_id: str, bridge_session_id: str, generation: int,
    method: str, path: str, raw_query: str, body_sha256: str,
    issued_us: int, receipt_id: str,
) -> bytes:
    """Canonical current bridge-to-Mac HMAC payload, never model supplied text."""
    return json.dumps(
        [3, robot_id, device_id, bridge_session_id, generation, method.upper(),
         path, raw_query, body_sha256, issued_us, receipt_id],
        separators=(",", ":"), ensure_ascii=True,
    ).encode("ascii")


def tool_receipt_headers(
    signing_token: str, robot_id: str, device_id: str, bridge_session_id: str,
    generation: int, method: str, path: str, raw_query: str, body_sha256: str,
) -> dict[str, str]:
    """Sign one request for this actual process and native utterance."""
    if not valid_bridge_session_id(bridge_session_id):
        raise ValueError("Invalid Xiaozhi bridge session")
    if not valid_voice_turn_generation(generation):
        raise ValueError("Invalid Xiaozhi tool turn generation")
    # Same-host monotonic domain matches the Mac's freshness verifier.
    issued_us = time.monotonic_ns() // 1000
    receipt_id = secrets.token_hex(16)
    signature = hmac.new(
        signing_token.encode("utf-8"),
        tool_receipt_message(robot_id, device_id, bridge_session_id, generation,
                             method, path, raw_query, body_sha256, issued_us, receipt_id),
        hashlib.sha256,
    ).hexdigest()
    return {
        "X-Desk-Robot-Tool-Receipt": "1",
        "X-Desk-Robot-Tool-Receipt-Id": receipt_id,
        "X-Desk-Robot-Tool-Receipt-At-Us": str(issued_us),
        "X-Desk-Robot-Tool-Receipt-Device": device_id,
        "X-Desk-Robot-Bridge-Session": bridge_session_id,
        "X-Desk-Robot-Tool-Receipt-Generation": str(generation),
        "X-Desk-Robot-Tool-Receipt-Signature": signature,
    }


def verify_native_server(greeting: dict, requested_model: str) -> None:
    """Strict upstream vLLM-Omni capability negotiation, not model guessing.

    Reuse docs/serving/realtime_duplex_api.md's session.created contract.
    An arbitrary Realtime-compatible text backend must never receive XIAO PCM
    or claim native camera and duplex support by returning only an event type.
    """
    if not isinstance(greeting, dict) or greeting.get("type") != "session.created":
        raise RuntimeError("Native realtime server did not create a session")
    session = greeting.get("session")
    if not isinstance(session, dict) or session.get("model") != requested_model:
        raise RuntimeError("Model identity mismatch in native session.created")
    capabilities = session.get("capabilities")
    if (not isinstance(capabilities, dict)
            or capabilities.get("implementation_level") != "model_native_duplex"
            or capabilities.get("supports_input_append") is not True
            or capabilities.get("supports_barge_in") is not True
            or type(capabilities.get("chunk_period_ms")) is not int
            or capabilities["chunk_period_ms"] != 1000):
        raise RuntimeError("Model lacks required native duplex or 1s video/audio capability")
    if (session.get("input_audio_format") != "pcm16"
            or session.get("output_audio_format") != "pcm16"):
        raise RuntimeError("Native model did not negotiate PCM16 input and output")
    audio = session.get("audio")
    input_fmt = audio.get("input") if isinstance(audio, dict) else None
    output_fmt = audio.get("output") if isinstance(audio, dict) else None
    input_hz = input_fmt.get("sample_rate_hz") if isinstance(input_fmt, dict) else None
    output_codec = output_fmt.get("format") if isinstance(output_fmt, dict) else None
    output_hz = (
        output_codec.get("rate") if isinstance(output_codec, dict) else None
    )
    if (type(input_hz) is not int or input_hz != 16000
            or not isinstance(output_codec, dict)
            or output_codec.get("type") != "audio/pcm"
            or type(output_hz) is not int or output_hz != 24000):
        raise RuntimeError("Native model PCM rates incompatible with XIAO Opus bridge")


@dataclass(frozen=True)
class OmniAudioDelta:
    """Actual model PCM16 output, not a playback acknowledgement."""

    response_id: str
    pcm24k: bytes
    total_generated_ms: int


@dataclass
class I2sTransmissionPrefix:
    """Bound digital I2S receipts to successfully transmitted 60 ms Opus frames.

    This is NOT a speaker playback clock. A receipt racing the WebSocket send
    is held provisionally until that exact send succeeds. Failed or cancelled
    sends poison the lease; a new response must use a new prefix.
    """

    started: bool = False
    sent_ms: int = 0
    committed_ms: int = 0
    _pending_ms: int = 0
    _deferred: bool = False
    _failed: bool = False

    def begin_send(self) -> bool:
        if self.started is not True or self._failed or self._pending_ms:
            return False
        self._pending_ms = self.sent_ms + 60
        return True

    def accept(self, committed_ms: int) -> bool:
        if (self.started is not True or self._failed or type(committed_ms) is not int
                or committed_ms != self.committed_ms + 60):
            return False
        if committed_ms <= self.sent_ms:
            self.committed_ms = committed_ms
            return True
        if committed_ms == self._pending_ms and not self._deferred:
            self._deferred = True
            return True
        return False

    def finish_send(self, success: bool) -> None:
        if not self._pending_ms:
            return
        if success is True:
            self.sent_ms = self._pending_ms
            if self._deferred:
                self.committed_ms = self._pending_ms
        else:
            self._failed = True
        self._pending_ms = 0
        self._deferred = False


def _decode_audio_delta(encoded: object, *, max_bytes: int) -> bytes:
    """Validate bounded base64 PCM before allocating decoded audio."""
    if not isinstance(encoded, str) or len(encoded) > 4 * ((max_bytes + 2) // 3):
        raise ValueError("Unbounded realtime audio delta")
    if not encoded:
        raise ValueError("Malformed or oversized 24 kHz audio PCM")
    try:
        pcm = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid base64 audio from realtime model") from exc
    if not pcm or len(pcm) % 2 or len(pcm) > max_bytes:
        raise ValueError("Malformed or oversized 24 kHz audio PCM")
    return pcm


@dataclass(frozen=True)
class RetiringPlaybackTarget:
    """Bounded record for audio-bearing interrupted output awaiting final drain cutoff."""

    response_id: str
    generation: int
    generated_bytes: int
    last_played_ms: int
    finalized: bool = False
    cutoff_ms: int | None = None
    cutoff_unknown: bool = False


class OmniDuplexWire:
    INPUT_RATE = 16000
    OUTPUT_RATE = 24000
    MAX_INPUT_MS = 1000
    MAX_IMAGE_BYTES = MAX_IMAGE_BYTES
    MAX_OUTPUT_BYTES = 96_000  # A two-second 24k PCM16 response unit.
    MAX_RESPONSES_PER_SESSION = 4096  # Bound replay state; reconnect on exhaustion.
    MAX_RETIRING_TARGETS = 16

    def __init__(self, *, model: str = "openbmb/MiniCPM-o-4_5",
                 instructions: str = "You are a helpful desk companion."):
        if (not isinstance(model, str) or not 1 <= len(model) <= 150
                or not isinstance(instructions, str)
                or not 1 <= len(instructions) <= 2000):
            raise ValueError("Invalid local omni model or instruction bounds")
        self.model = model
        self.instructions = instructions
        self.input_ms = 0
        self.epoch = 0
        self.response_id: str | None = None
        self.generated_bytes = 0
        self.played_ms = 0
        self._playback_truncated = False
        self.accept_output = True
        self.frames_sent = 0
        # Real Mac reception identity, not the position in an audio byte
        # counter. The same JPEG cannot be forwarded twice as fresh video.
        self._last_video_receipt_us = 0
        self._video_resume_audio_ms = 0  # one complete fresh unit after interruption
        self._needs_new_input = False
        self._input_after_interrupt = False
        self._speech_after_interrupt = False
        self._server_response_epoch: int | None = None
        self._server_epoch_seen = 0
        self._session_created = False
        self._min_server_epoch: int | None = None
        self._interrupted = False
        self._response_ids_seen: set[str] = set()
        self._retiring_targets: dict[tuple[str, int], RetiringPlaybackTarget] = {}
        self._seen_listen_seqs: deque[tuple[int, int]] = deque(maxlen=128)

    def session_update(self) -> dict:
        return {
            "type": "session.update",
            "session": {
                "model": self.model,
                "modalities": ["audio", "text"],
                "instructions": self.instructions,
                "input_audio_format": "pcm16",
                "output_audio_format": "pcm16",
                "turn_detection": None,
                "overlap_policy": "listen_only",
                # Do not silently mark audio 'heard' when merely queued or sent.
                "playback_commit_policy": "ack_only",
                "extra_body": {"auto_response": True},
            },
        }

    def append_audio(self, pcm16: bytes, *, speech: bool,
                     jpeg: bytes | None = None,
                     camera_age_ms: int | None = None,
                     frame_receipt_us: int | None = None) -> dict:
        """One 1..1000 ms mono 16 kHz chunk with provenance-tagged JPEG.

        vLLM-Omni duplex consumes video with the append that CLOSES each
        complete one-second model unit. Unlike Gemini Live's independent
        video input, a short unfinished audio unit cannot truthfully carry
        a processed video frame. Pick a fresh distinct frame at that boundary.
        """
        if type(speech) is not bool or not isinstance(pcm16, bytes):
            raise ValueError("Speech must be real PCM16 and VAD must be boolean")
        if not 32 <= len(pcm16) <= self.INPUT_RATE * 2:
            raise ValueError("PCM input must be between 1 and 1000 ms")
        if len(pcm16) % 32:
            raise ValueError("PCM must contain an integral millisecond at 16 kHz")
        duration = len(pcm16) // 32
        if jpeg is not None and (
            not is_bounded_jpeg(jpeg, max_bytes=self.MAX_IMAGE_BYTES)
            or type(camera_age_ms) is not int
            or not 0 <= camera_age_ms <= 1000
            or type(frame_receipt_us) is not int
            or frame_receipt_us <= 0
        ):
            raise ValueError("Only fresh bounded JPEG from current head allowed")
        previous_ms = self.input_ms
        self.input_ms += duration
        event = {
            "type": "input_audio_buffer.append",
            "audio": base64.b64encode(pcm16).decode("ascii"),
            "format": "pcm16",
            "sample_rate_hz": self.INPUT_RATE,
            "duration_ms": duration,
            "audio_end_ms": self.input_ms,
            "is_speech": speech,
        }
        if self._needs_new_input:
            self._input_after_interrupt = True
            self._speech_after_interrupt |= speech
            if (not self._speech_after_interrupt
                    and self.input_ms >= self._video_resume_audio_ms):
                # A quiet room must not permanently disable native proactive
                # output after a brief interruption. Re-enable only after one
                # full NEW unit of quiet authenticated PCM. Once speech is
                # observed, even a pause must retain the final-commit barrier.
                self._needs_new_input = False
        # The upstream MiniCPM-o duplex prefill groups one FULL second of
        # audio with the chosen frame. Never strand a JPEG on a partial unit.
        # Live video is NOT contingent on human speech. MiniCPM-o is a
        # proactive full-duplex audio/video model; it must see real quiet-room
        # visual changes alongside continuous silent/background PCM. After
        # a barge, first complete a fresh audio unit before sending images.
        if (jpeg is not None
                and self.input_ms // 1000 > previous_ms // 1000
                and self.input_ms >= self._video_resume_audio_ms
                and frame_receipt_us > self._last_video_receipt_us):
            event["video_frames"] = [base64.b64encode(jpeg).decode("ascii")]
            self._last_video_receipt_us = frame_receipt_us
            self.frames_sent += 1
        return event

    def commit(self, *, final: bool = True) -> dict:
        if type(final) is not bool:
            raise ValueError("Final must be a boolean")
        # Partial commits cannot reopen speech while a human turn is ongoing.
        if final and self._needs_new_input and self._input_after_interrupt:
            self._needs_new_input = False
        return {
            "type": "input_audio_buffer.commit",
            "final": final,
            "response_create": False,  # Model-native turn-taking.
        }

    def interrupt(self) -> tuple[dict, ...]:
        """Cancel stale backend speech; the separate head MUST flush its DMA."""
        if self.response_id is not None and self.generated_bytes > 0:
            key = (self.response_id, self.epoch)
            if key not in self._retiring_targets:
                while len(self._retiring_targets) >= self.MAX_RETIRING_TARGETS:
                    oldest_finalized = next(
                        (
                            k for k, target in self._retiring_targets.items()
                            if target.finalized
                        ),
                        None,
                    )
                    if oldest_finalized is None:
                        raise RuntimeError("Retiring playback ledger capacity exceeded")
                    del self._retiring_targets[oldest_finalized]
                self._retiring_targets[key] = RetiringPlaybackTarget(
                    response_id=self.response_id,
                    generation=self.epoch,
                    generated_bytes=self.generated_bytes,
                    last_played_ms=self.played_ms,
                )
        self.epoch += 1
        self._interrupted = True
        # Both response.cancel AND output_audio_buffer.clear advance the
        # upstream native server epoch. Count both, including consecutive
        # barge-ins before any newly created response has arrived.
        self._min_server_epoch = max(
            self._min_server_epoch or 0,
            self._server_response_epoch or 0,
            self._server_epoch_seen,
        ) + 2
        self.accept_output = False
        self.response_id = None
        self.generated_bytes = 0
        self.played_ms = 0
        self._needs_new_input = True
        self._input_after_interrupt = False
        self._speech_after_interrupt = False
        # An interrupted fractional audio unit cannot borrow a prior JPEG.
        # Resume proactive vision after one entire new model audio unit,
        # regardless of whether anyone is speaking.
        self._video_resume_audio_ms = self.input_ms + 1000
        self._server_response_epoch = None
        self._seen_listen_seqs.clear()
        return (
            {"type": "response.cancel"},
            {"type": "output_audio_buffer.clear"},
        )

    def handle_event(self, event: dict) -> OmniAudioDelta | None:
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise ValueError("Invalid realtime backend event")
        kind = event["type"]
        if kind == "error":
            raise RuntimeError("Realtime backend reported a protocol error")
        if kind == "session.created":
            if self._session_created:
                raise ValueError("Duplicate native session.created")
            session = event.get("session")
            initial = session.get("epoch", 0) if isinstance(session, dict) else 0
            if type(initial) is not int or initial < 0:
                raise ValueError("Invalid native session epoch")
            self._server_epoch_seen = initial
            self._session_created = True
            # A native session is new, so a local audio abort issued before
            # connection cannot fence every future legitimate model reply.
            self._min_server_epoch = None
            self._interrupted = False
            self._needs_new_input = False
            self._input_after_interrupt = False
            self._speech_after_interrupt = False
            self.accept_output = True
            return None
        if kind == "response.listen":
            self.model_listen_current(event)
            return None
        if kind == "response.created":
            # A queued response from before an interruption must not restart
            # physical speech while the new human turn is still being heard.
            if self._needs_new_input:
                return None
            response = event.get("response")
            nested_id = response.get("id") if isinstance(response, dict) else None
            response_id = event.get("response_id", nested_id)
            if not isinstance(response_id, str) or not 1 <= len(response_id) <= 128:
                raise ValueError("Missing realtime response identity")
            if isinstance(response, dict) and "id" in response and nested_id != response_id:
                raise ValueError("Conflicting realtime response identity")
            metadata = response.get("metadata") if isinstance(response, dict) else None
            # Official vLLM-Omni OpenAI-compatible envelope nests the raw
            # duplex event under response.metadata.duplex_event, not directly
            # in response.metadata. Without this our first barge-in would
            # permanently suppress otherwise valid subsequent responses.
            native = (
                metadata.get("duplex_event")
                if isinstance(metadata, dict) else None
            )
            if (isinstance(native, dict) and "response_id" in native
                    and native["response_id"] != response_id):
                raise ValueError("Conflicting realtime response identity")
            server_epoch = (
                native.get("epoch") if isinstance(native, dict)
                else event.get("epoch")
            )
            if isinstance(native, dict) and "epoch" in event and (
                type(event["epoch"]) is not int or event["epoch"] != server_epoch
            ):
                raise ValueError("Conflicting realtime response epoch")
            if server_epoch is not None and (
                type(server_epoch) is not int or server_epoch < 0
            ):
                raise ValueError("Invalid realtime response epoch")
            if self._session_created and server_epoch is None:
                # The authenticated model-native server advertises epochs.
                # A response without one cannot establish speech authority.
                return None
            # Never allow an old response to regain the speaker owner, even
            # AFTER a newer epoch has already been accepted. The two urgent
            # cancellation events advance the upstream epoch independently.
            if (server_epoch is not None and (
                server_epoch < self._server_epoch_seen or (
                    self._min_server_epoch is not None
                    and server_epoch < self._min_server_epoch
                )
            )) or (self._min_server_epoch is not None and server_epoch is None):
                # Once a physical barge/cancel established an epoch floor,
                # an epochless response is never safe, even after a valid new
                # response cleared _interrupted. vLLM-Omni advertises epoch
                # in response.metadata.duplex_event for native sessions.
                return None
            # Downstream terminal events can carry only response_id.
            # Never reuse an accepted identity within this model session,
            # even after a server epoch advances. A stale terminal or queued
            # audio item must not acquire authority over a newer utterance.
            if response_id == self.response_id or response_id in self._response_ids_seen:
                return None
            if len(self._response_ids_seen) >= self.MAX_RESPONSES_PER_SESSION:
                raise RuntimeError("Native response replay window exhausted; reconnect")
            self._response_ids_seen.add(response_id)
            self._interrupted = False
            if server_epoch is not None:
                self._server_epoch_seen = server_epoch
            self._server_response_epoch = server_epoch
            self.response_id = response_id
            self.generated_bytes = 0
            self.played_ms = 0
            self._playback_truncated = False
            self.accept_output = True
            return None
        if kind == "response.output_audio.delta":
            if (not self.accept_output or self._playback_truncated
                    or self.response_id is None):
                return None
            if event.get("response_id") != self.response_id:
                return None  # Old backend response after a new human turn.
            meta = event.get("metadata")
            # The native server supplies a per-delta epoch. After a barge,
            # an epochless delta cannot prove it belongs to the freshly
            # accepted response, even if its response_id looks plausible.
            if ((self._session_created or self._min_server_epoch is not None)
                    and (not isinstance(meta, dict)
                         or type(meta.get("epoch")) is not int)):
                return None
            if isinstance(meta, dict) and meta.get("epoch") is not None:
                if (type(meta["epoch"]) is not int
                        or (self._server_response_epoch is not None
                            and meta["epoch"] != self._server_response_epoch)):
                    return None
            rate = event.get("sample_rate_hz")
            if (event.get("format") != "pcm16"
                    or type(rate) is not int or rate != self.OUTPUT_RATE):
                raise ValueError("Unrecognized realtime audio codec or sample rate")
            pcm = _decode_audio_delta(event.get("delta"), max_bytes=self.MAX_OUTPUT_BYTES)
            self.generated_bytes += len(pcm)
            return OmniAudioDelta(
                response_id=self.response_id,
                pcm24k=pcm,
                total_generated_ms=self.generated_bytes * 1000
                // (self.OUTPUT_RATE * 2),
            )
        if kind == "response.done" and event.get("response_id") == self.response_id:
            self.accept_output = False
        if kind == "output_audio_buffer.cleared":
            cleared_id = event.get("response_id")
            # Upstream clear acknowledgements can arrive after a newer
            # response.created. An old or unidentifiable acknowledgement
            # cannot revoke that newer response's physical speaker lease.
            # Our own interrupt() already stops output synchronously.
            if (self.response_id is None
                    or cleared_id == self.response_id):
                self.accept_output = False
        return None

    def model_listen_current(self, event: dict) -> bool:
        """Consume only native model silence belonging to the current input.

        Model-owned listen decisions can arrive with no response.created, but
        always carry the upstream epoch. Delayed prior-turn decisions may not
        be counted as current speech arbitration after a physical barge.
        """
        if not isinstance(event, dict) or event.get("type") != "response.listen":
            return False
        sequences = [event[key] for key in ("server_event_seq", "seq", "event_seq")
                     if key in event]
        raw_seq = sequences[0] if sequences else None
        if any(type(value) is not int or value < 0 or value != raw_seq for value in sequences):
            return False
        epoch = event.get("epoch")
        response_id = event.get("response_id")
        if not (
            type(epoch) is int and epoch >= self._server_epoch_seen
            and (self._min_server_epoch is None
                 or epoch >= self._min_server_epoch)
            and not self._needs_new_input
            and (response_id is None or response_id == self.response_id)
        ):
            return False
        if raw_seq is not None:
            seq_key = (epoch, raw_seq)
            if seq_key in self._seen_listen_seqs:
                return False
            self._seen_listen_seqs.append(seq_key)
        self._server_epoch_seen = epoch
        return True

    def playback_ack(self, *, response_id: str, actually_played_ms: int,
                     truncate: bool = False) -> dict:
        """Only call from actual speaker playback progress, never from HTTP send.

        This function intentionally cannot guess progress or mark generated
        audio as heard without a caller-provided physical playback measurement.
        A hard truncate also requires playback to have actually stopped.
        """
        if (not isinstance(response_id, str) or not response_id
                or self.response_id is None
                or self._interrupted
                or self._playback_truncated
                or self.generated_bytes <= 0
                or type(actually_played_ms) is not int
                or type(truncate) is not bool
                or self.response_id != response_id
                # Duplicate or zero progress is not evidence that any
                # additional audio played. A final increasing drain receipt
                # remains valid even after response.done disabled generation.
                or actually_played_ms <= self.played_ms
                or actually_played_ms > self.generated_bytes * 1000
                   // (self.OUTPUT_RATE * 2)):
            raise ValueError("No actual monotonic playback evidence")
        self.played_ms = actually_played_ms
        if truncate:
            # A hard stop permanently closes this response, unlike normal
            # generation completion, which can still have audio draining.
            self._playback_truncated = True
            self.accept_output = False
        return {
            "type": "playback.ack",
            "response_id": response_id,
            "played_ms": actually_played_ms,
            "committed_ms": actually_played_ms,
            "truncate": truncate,
        }

    def finalize_interrupted_playback(
        self,
        *,
        response_id: str,
        generation: int,
        played_ms: int | None = None,
        cutoff_unknown: bool = False,
    ) -> dict:
        """Finalize one interrupted audio-bearing target without re-enabling output."""
        if (
            not isinstance(response_id, str)
            or not response_id
            or type(generation) is not int
            or type(cutoff_unknown) is not bool
        ):
            raise ValueError("Invalid interrupted playback finalization target")
        key = (response_id, generation)
        target = self._retiring_targets.get(key)
        if target is None or target.finalized:
            raise ValueError("No active retiring playback target")
        if cutoff_unknown:
            if played_ms is not None:
                raise ValueError("Unknown cutoff cannot simultaneously report played_ms")
            self._retiring_targets[key] = RetiringPlaybackTarget(
                response_id=target.response_id,
                generation=target.generation,
                generated_bytes=target.generated_bytes,
                last_played_ms=target.last_played_ms,
                finalized=True,
                cutoff_ms=None,
                cutoff_unknown=True,
            )
            return {
                "type": "playback.finalized",
                "response_id": response_id,
                "generation": generation,
                "played_ms": None,
                "cutoff_unknown": True,
                "history_requires_reconciliation": True,
            }
        max_ms = target.generated_bytes * 1000 // (self.OUTPUT_RATE * 2)
        if (
            type(played_ms) is not int
            or played_ms < target.last_played_ms
            or played_ms > max_ms
        ):
            raise ValueError("Invalid interrupted playback cutoff evidence")
        self._retiring_targets[key] = RetiringPlaybackTarget(
            response_id=target.response_id,
            generation=target.generation,
            generated_bytes=target.generated_bytes,
            last_played_ms=target.last_played_ms,
            finalized=True,
            cutoff_ms=played_ms,
            cutoff_unknown=False,
        )
        return {
            "type": "playback.finalized",
            "response_id": response_id,
            "generation": generation,
            "played_ms": played_ms,
            "committed_ms": played_ms,
            "cutoff_unknown": False,
            "history_requires_reconciliation": False,
        }
