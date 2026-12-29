"""Validated RAM-only virtual camera, webcam, and audio hub for simulation mode.

Isolates capability failures (mic, camera, vision_model, speech), fences frames by
source_epoch across source switches, and guarantees webcam frames can never locate
objects on the virtual desk. Zero disk writes and zero network calls.
"""

from __future__ import annotations

import array
import math
import time
import wave
from collections.abc import Iterable
from dataclasses import dataclass, field
from io import BytesIO
from typing import Literal

from PIL import Image, UnidentifiedImageError

MediaSource = Literal["none", "virtual_desk", "webcam"]
FrameSource = Literal["virtual_desk", "webcam"]
AudioFormat = Literal["pcm16", "wav"]
CapabilityName = Literal["mic", "camera", "vision_model", "speech"]

_VALID_MEDIA_SOURCES = frozenset({"none", "virtual_desk", "webcam"})
_VALID_FRAME_SOURCES = frozenset({"virtual_desk", "webcam"})
_VALID_SAMPLE_RATES = frozenset({8000, 16000, 22050, 24000, 44100, 48000})
_VALID_CAPABILITIES = frozenset({"mic", "camera", "vision_model", "speech"})
_MAX_JPEG_BYTES = 2_000_000
_MAX_IMAGE_DIM = 4096
_MAX_AUDIO_BYTES = 1_048_576
_SPEECH_RMS_THRESHOLD = 500.0


@dataclass(frozen=True, slots=True)
class VirtualFrame:
    robot_id: str
    source: FrameSource
    source_epoch: int
    received_at: float
    width: int
    height: int
    jpeg_bytes: bytes


@dataclass(frozen=True, slots=True)
class AudioChunkReceipt:
    robot_id: str
    sample_rate: int
    channels: int
    format: AudioFormat
    num_samples: int
    rms: float
    speech_detected: bool
    received_at: float


@dataclass
class _RobotMediaState:
    camera_enabled: bool
    mic_enabled: bool
    source: MediaSource
    mic_epoch: int = 1
    source_epoch: int = 1
    desk_view_revision: int = 0
    desk_frame: VirtualFrame | None = None
    capture_active: bool = False
    latest_frame: VirtualFrame | None = None
    faults: dict[str, str | None] = field(
        default_factory=lambda: {
            "mic": None,
            "camera": None,
            "vision_model": None,
            "speech": None,
        }
    )


def _validate_jpeg(jpeg_bytes: bytes) -> tuple[int, int]:
    if not isinstance(jpeg_bytes, (bytes, bytearray)) or not (
        10 <= len(jpeg_bytes) <= _MAX_JPEG_BYTES
    ):
        raise ValueError("Invalid JPEG byte length")
    raw = bytes(jpeg_bytes)
    if not raw.startswith(b"\xff\xd8") or not raw.endswith(b"\xff\xd9"):
        raise ValueError("Invalid JPEG framing markers")
    try:
        with Image.open(BytesIO(raw)) as img:
            if img.format != "JPEG":
                raise ValueError("Image payload is not JPEG")
            width, height = img.size
            if not (1 <= width <= _MAX_IMAGE_DIM and 1 <= height <= _MAX_IMAGE_DIM):
                raise ValueError("JPEG dimensions out of bounds")
            img.verify()
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValueError("Corrupt or unreadable JPEG payload") from exc
    return int(width), int(height)


def _pcm16_rms(pcm: bytes) -> tuple[int, float]:
    if not pcm or len(pcm) % 2 != 0:
        raise ValueError("PCM16 payload must be non-empty with even byte length")
    samples = array.array("h")
    samples.frombytes(pcm)
    if array.array("h").itemsize != 2:  # pragma: no cover
        raise ValueError("Unsupported platform int16 width")
    total_sq = sum(float(s) * float(s) for s in samples)
    return len(samples), math.sqrt(total_sq / len(samples))


class VirtualMediaHub:
    """In-memory per-robot virtual media boundary with strict source fencing."""

    def __init__(
        self,
        robot_ids: Iterable[str],
        *,
        camera_enabled: bool = True,
        mic_enabled: bool = True,
    ) -> None:
        self.mic_changed = None
        initial_source: MediaSource = "virtual_desk"
        self._states: dict[str, _RobotMediaState] = {
            rid: _RobotMediaState(
                camera_enabled=bool(camera_enabled),
                mic_enabled=bool(mic_enabled),
                source=initial_source,
            )
            for rid in robot_ids
        }

    def _state(self, robot_id: str) -> _RobotMediaState:
        st = self._states.get(robot_id)
        if st is None:
            raise KeyError(robot_id)
        return st

    def set_camera_enabled(self, robot_id: str, enabled: bool) -> dict[str, object]:
        if type(enabled) is not bool:
            raise ValueError("camera_enabled must be a boolean")
        st = self._state(robot_id)
        st.camera_enabled = enabled
        if not enabled:
            st.source_epoch += 1
            st.capture_active = False
            st.latest_frame = None
        elif st.source == "none":
            st.source = "virtual_desk"
        return self.status(robot_id)

    def set_mic_enabled(self, robot_id: str, enabled: bool) -> dict[str, object]:
        if type(enabled) is not bool:
            raise ValueError("mic_enabled must be a boolean")
        st = self._state(robot_id)
        if st.mic_enabled != enabled:
            st.mic_epoch += 1
            st.mic_enabled = enabled
            if self.mic_changed:
                self.mic_changed(robot_id)
        return self.status(robot_id)

    def retire_device(self, robot_id: str) -> None:
        st = self._state(robot_id)
        st.mic_epoch += 1
        if self.mic_changed:
            self.mic_changed(robot_id)
        self.set_source(robot_id, st.source)

    def desk_epoch(self, robot_id: str) -> int | None:
        st = self._state(robot_id)
        if st.source != "none":
            return st.source_epoch
        return None

    def desk_view_revision(self, robot_id: str) -> int:
        return self._state(robot_id).desk_view_revision

    def retire_desk_view(self, robot_id: str) -> None:
        # An owner edit changes current visual evidence, not the camera source.
        st = self._state(robot_id)
        st.desk_view_revision += 1
        st.desk_frame = None
        if st.source == "virtual_desk":
            st.latest_frame = None

    def record_desk_view(self, robot_id: str, pixels: bytes, epoch: int) -> VirtualFrame:
        """Only the in-process renderer can provide virtual geometry evidence."""
        if self.desk_epoch(robot_id) != epoch:
            raise ValueError("Stale virtual desk epoch")
        width, height = _validate_jpeg(pixels)
        frame = VirtualFrame(
            robot_id, "virtual_desk", epoch, time.monotonic(), width, height, pixels,
        )
        st = self._state(robot_id)
        st.desk_frame = frame
        if st.source == "virtual_desk" and st.camera_enabled:
            st.latest_frame = frame
        return frame

    def current_frame(self, robot_id: str, frame: VirtualFrame) -> bool:
        st = self._state(robot_id)
        if frame.source == "virtual_desk" and frame is st.desk_frame:
            return frame.source_epoch == self.desk_epoch(robot_id)
        return self.latest_frame(robot_id) is frame

    def set_source(self, robot_id: str, source: MediaSource) -> dict[str, object]:
        if type(source) is not str or source not in _VALID_MEDIA_SOURCES:
            raise ValueError("Invalid media source")
        st = self._state(robot_id)
        st.source = source  # type: ignore[assignment]
        st.source_epoch += 1
        st.capture_active = False
        st.latest_frame = None
        return self.status(robot_id)

    def report_fault(
        self, robot_id: str, capability: CapabilityName, reason: str,
    ) -> dict[str, object]:
        if type(capability) is not str or capability not in _VALID_CAPABILITIES:
            raise ValueError("Invalid media capability")
        clean_reason = str(reason or "fault").strip()[:120] or "fault"
        st = self._state(robot_id)
        if capability == "mic":
            st.mic_epoch += 1
        st.faults[capability] = clean_reason
        if capability == "mic" and self.mic_changed:
            self.mic_changed(robot_id)
        if capability == "camera":
            st.source_epoch += 1
            st.capture_active = False
            st.latest_frame = None
        return self.status(robot_id)

    def clear_fault(
        self, robot_id: str, capability: CapabilityName,
    ) -> dict[str, object]:
        if type(capability) is not str or capability not in _VALID_CAPABILITIES:
            raise ValueError("Invalid media capability")
        st = self._state(robot_id)
        st.faults[capability] = None
        if capability == "mic" and self.mic_changed:
            self.mic_changed(robot_id)
        return self.status(robot_id)

    def ingest_frame(
        self,
        robot_id: str,
        jpeg_bytes: bytes,
        *,
        source: FrameSource,
        expected_epoch: int | None = None,
    ) -> VirtualFrame:
        st = self._state(robot_id)
        if not st.camera_enabled:
            raise PermissionError("Camera permission disabled")
        if st.faults["camera"] is not None:
            raise PermissionError(f"Camera unavailable: {st.faults['camera']}")
        if type(source) is not str or source not in _VALID_FRAME_SOURCES:
            raise ValueError("Invalid frame source")
        if expected_epoch is not None and (
            type(expected_epoch) is not int or expected_epoch != st.source_epoch
        ):
            raise ValueError("Stale media source epoch")
        if source != st.source:
            raise ValueError("Frame source does not match active media source")
        width, height = _validate_jpeg(jpeg_bytes)
        frame = VirtualFrame(
            robot_id=robot_id,
            source=source,  # type: ignore[arg-type]
            source_epoch=st.source_epoch,
            received_at=time.monotonic(),
            width=width,
            height=height,
            jpeg_bytes=bytes(jpeg_bytes),
        )
        st.latest_frame = frame
        st.capture_active = source == "webcam"
        return frame

    def latest_frame(self, robot_id: str) -> VirtualFrame | None:
        st = self._state(robot_id)
        if not st.camera_enabled or st.faults["camera"] is not None:
            return None
        return st.latest_frame

    def can_locate_on_virtual_desk(
        self, robot_id: str, frame: VirtualFrame | None = None,
    ) -> bool:
        st = self._state(robot_id)
        candidate = frame if frame is not None else st.latest_frame
        if candidate is None:
            return False
        return (
            candidate.robot_id == robot_id
            and candidate.source == "virtual_desk"
            and candidate.source_epoch == st.source_epoch
            and self.current_frame(robot_id, candidate)
        )

    def ingest_audio_chunk(
        self,
        robot_id: str,
        data: bytes,
        *,
        sample_rate: int,
        channels: int = 1,
        fmt: AudioFormat = "pcm16",
    ) -> AudioChunkReceipt:
        st = self._state(robot_id)
        if not st.mic_enabled:
            raise PermissionError("Microphone permission disabled")
        if st.faults["mic"] is not None:
            raise PermissionError(f"Microphone unavailable: {st.faults['mic']}")
        if type(sample_rate) is not int or sample_rate not in _VALID_SAMPLE_RATES:
            raise ValueError("Unsupported audio sample rate")
        if type(channels) is not int or channels != 1:
            raise ValueError("Only mono (1 channel) audio is supported")
        if not isinstance(data, (bytes, bytearray)) or not (1 <= len(data) <= _MAX_AUDIO_BYTES):
            raise ValueError("Invalid audio payload size")
        raw = bytes(data)
        if fmt == "pcm16":
            num_samples, rms = _pcm16_rms(raw)
        elif fmt == "wav":
            try:
                with wave.open(BytesIO(raw), "rb") as wf:
                    if wf.getnchannels() != 1 or wf.getsampwidth() != 2:
                        raise ValueError("WAV must be mono 16-bit PCM")
                    if wf.getframerate() != sample_rate:
                        raise ValueError("WAV sample rate does not match declared sample_rate")
                    nframes = wf.getnframes()
                    if nframes <= 0:
                        raise ValueError("WAV payload contains no audio frames")
                    pcm = wf.readframes(nframes)
            except (wave.Error, EOFError) as exc:
                raise ValueError("Invalid WAV container") from exc
            num_samples, rms = _pcm16_rms(pcm)
        else:
            raise ValueError("Unsupported audio format")
        return AudioChunkReceipt(
            robot_id=robot_id,
            sample_rate=sample_rate,
            channels=channels,
            format=fmt,
            num_samples=num_samples,
            rms=rms,
            speech_detected=rms >= _SPEECH_RMS_THRESHOLD,
            received_at=time.monotonic(),
        )

    def status(self, robot_id: str, *, vision_model: str = "") -> dict[str, object]:
        st = self._state(robot_id)
        frame = st.latest_frame if st.camera_enabled and st.faults["camera"] is None else None
        age_ms = (
            max(0, int((time.monotonic() - frame.received_at) * 1000))
            if frame is not None
            else None
        )
        return {
            "virtual_desk_available": self.desk_epoch(robot_id) is not None,
            "camera_enabled": st.camera_enabled,
            "camera_capture_active": st.capture_active and st.camera_enabled and (
                st.faults["camera"] is None
            ),
            "camera_available": st.camera_enabled and st.faults["camera"] is None,
            "mic_enabled": st.mic_enabled,
            "mic_epoch": st.mic_epoch,
            "mic_available": st.mic_enabled and st.faults["mic"] is None,
            "vision_available": bool(str(vision_model).strip()) and (
                st.faults["vision_model"] is None
            ),
            "speech_available": st.faults["speech"] is None,
            "typed_chat_available": True,
            "face_available": True,
            "source": st.source,
            "source_epoch": st.source_epoch,
            "latest_frame_source": frame.source if frame is not None else None,
            "latest_frame_age_ms": age_ms,
            "faults": dict(st.faults),
        }
