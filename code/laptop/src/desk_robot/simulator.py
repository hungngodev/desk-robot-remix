"""Image-generating mock head for development; never a physical acceptance result."""

from __future__ import annotations

import asyncio
import math
import time
import uuid
import wave
from collections.abc import Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
from io import BytesIO
from logging import getLogger

import httpx
import numpy as np
from PIL import Image, ImageDraw

from .command_framing import drive_arguments, expected_ack, validate_command
from .config import Settings, is_local_endpoint
from .expression_policy import simulated_face_state
from .proactive_brain import ACTIVE_TOOLS, BrainDecision, ToolCall
from .speech_adapters import PlaybackReceipt, PlaybackStatus
from .tof_optics import validate_optics
from .transport import HeadError
from .vision import Detection, SceneChange

# Mirror guarded WROOM timing for development only; the body owns real safety.
# Quantize the sampled monotonic clock to integer milliseconds once per operation
# so rounding cannot extend a control lease at an exact expiration boundary.
BODY_IDLE_WATCHDOG_MS = 500
BODY_ACTIVE_WHEEL_WATCHDOG_MS = 200
# Synthetic image-space motion, not measured distance or localization evidence.
SIMULATED_PIXELS_PER_PWM_MS = 0.005
DEFAULT_MAX_SIMULATOR_HISTORY = 1000


def _validate_max_history(max_history: int | None) -> int | None:
    if max_history is not None and (type(max_history) is not int or max_history < 0):
        raise ValueError("max_history must be a non-negative integer or None")
    return max_history


def _append_bounded(history: list, item: object, max_history: int | None) -> None:
    history.append(item)
    if max_history is not None and len(history) > max_history:
        del history[: len(history) - max_history]


class SimulatedHead:
    def __init__(
        self,
        robot_id: str,
        *,
        max_history: int | None = DEFAULT_MAX_SIMULATOR_HISTORY,
        grip_open: int = 60,
        grip_closed: int = 110,
        lift_down: int = 60,
        lift_up: int = 110,
    ):
        self.id = robot_id
        self.grip_open = grip_open
        self.grip_closed = grip_closed
        self.lift_down = lift_down
        self.lift_up = lift_up
        self.armed = False
        self.lift_attached = False
        self.grip_attached = False
        self._max_history = _validate_max_history(max_history)
        self.commands: list[str] = []
        self._last_control_ms = 0
        self._motor = (0, 0)
        self._drive_deadline_ms = 0
        self._last_motion_ms = round(time.monotonic() * 1000)
        self._command_timeout_latched = False
        self.position = [130.0, 120.0]
        self.gripped = False
        self.lifted = False
        self.fail_command: str | None = None
        self.fail_snapshot = False
        self.fail_status = False
        self.show_target = True
        self.expression_style: dict[str, object] | None = None
        self.provenance_source: str = "virtual"
        self.current_face: str = "neutral"
        self.speech_envelope: float = 0.0
        self.face_events: list[tuple[str, float]] = []
        self._body_replay: dict | None = None
        # Synthetic floor classifications, not calibrated VL53L0X measurements.
        self._floor_safe = [True] * 4
        self._cliff_fault_sensor: int | None = None

    @property
    def servos_attached(self) -> bool:
        return self.lift_attached or self.grip_attached

    def inject_cliff_sample(self, lane: int, *, safe: bool) -> None:
        """Inject one classified floor sample; a single unsafe sample latches STOP."""
        if type(lane) is not int or not 0 <= lane < 4 or type(safe) is not bool:
            raise ValueError("Expected a floor lane 0..3 and boolean safety classification")
        self._floor_safe[lane] = safe
        if not safe:
            self._watchdog(round(time.monotonic() * 1000))
            if self._cliff_fault_sensor is None:
                self._cliff_fault_sensor = lane
            self.armed = False
            self._stop_motion()

    def local_rearm(self) -> None:
        """Model explicit local recovery; never grant or restore a drive permit."""
        self._watchdog(round(time.monotonic() * 1000))
        self.armed = False
        self._stop_motion()
        if self._body_replay is not None or not all(self._floor_safe):
            raise HeadError("Simulated local safety interlock")
        self._cliff_fault_sensor = None
        self._command_timeout_latched = False

    def replay_body_status(self, sample: dict) -> None:
        """Install one raw synthetic receipt; replay grants no motor authority.

        Preserve caller-provided identity, missing fields and bad readings so
        the actual Mac validators, not this fixture, decide what to accept.
        A new head is required to resume ordinary movement simulation.
        """
        if not isinstance(sample, dict):
            raise ValueError("Simulated body replay requires a status dictionary")
        replay = deepcopy(sample)
        self._watchdog(round(time.monotonic() * 1000))
        self._body_replay = replay
        self.armed = False
        self._stop_motion()

    def _stop_motion(self) -> None:
        self._motor = (0, 0)
        self._drive_deadline_ms = 0

    def _advance_motion(self, now: int) -> None:
        if self.armed and any(self._motor):
            end = min(now, self._drive_deadline_ms,
                      self._last_control_ms + BODY_ACTIVE_WHEEL_WATCHDOG_MS,
                      self._last_control_ms + BODY_IDLE_WATCHDOG_MS)
            elapsed = max(0, end - self._last_motion_ms)
            left, right = self._motor
            scale = elapsed * SIMULATED_PIXELS_PER_PWM_MS / 2
            self.position[0] -= (left - right) * scale
            self.position[1] -= (left + right) * scale
        self._last_motion_ms = max(self._last_motion_ms, now)

    def _watchdog(self, now: int) -> int:
        self._advance_motion(now)
        if not self.armed:
            self._stop_motion()
            return 0
        idle_deadline = self._last_control_ms + BODY_IDLE_WATCHDOG_MS
        active_deadline = self._last_control_ms + BODY_ACTIVE_WHEEL_WATCHDOG_MS
        # Simulate the first expiry even when no status poll occurred at that
        # instant. WROOM checks the active watchdog before drive expiry on a tie.
        active_expired = (
            any(self._motor)
            and self._drive_deadline_ms >= active_deadline
            and now >= active_deadline
        )
        if active_expired or now >= idle_deadline:
            self._command_timeout_latched = True
            self.armed = False
            self._stop_motion()
            return 0
        if now >= self._drive_deadline_ms:
            self._stop_motion()
        limit = BODY_ACTIVE_WHEEL_WATCHDOG_MS if any(self._motor) else BODY_IDLE_WATCHDOG_MS
        return limit - (now - self._last_control_ms)

    async def optics_status(self) -> dict:
        # This image fixture only has classified floor inputs, no raw range conversions.
        fields = {
            "present_mask": 0, "valid_mask": 0, "age_ms": [0] * 8,
            "ambient_97": [0] * 8, "signal_97": [0] * 8,
            "motor_authorized": False, "physical_qualified": False,
        }
        result = validate_optics({"robot_id": self.id, "optics": fields}, self.id, elapsed_ms=0)
        return {**result, "provenance_source": self.provenance_source}

    async def status(self):
        now = round(time.monotonic() * 1000)
        watchdog_ms = self._watchdog(now)
        if self.fail_status:
            raise HeadError("Simulated body status failure")
        if self._body_replay is not None:
            return deepcopy(self._body_replay)
        return {
            "robot_id": self.id,
            "armed": self.armed,
            "motor": {"m0": self._motor[0], "m1": self._motor[1]},
            "drive_ms": max(0, self._drive_deadline_ms - now),
            "servo": {"position_source": "commanded", "attached": self.servos_attached},
            "watchdog_ms": watchdog_ms,
            "safety": {
                "required": True,
                "ready": self._cliff_fault_sensor is None and not self._command_timeout_latched,
                "fault": (
                    "floor_out_of_range" if self._cliff_fault_sensor is not None
                    else "command_timeout_latched" if self._command_timeout_latched else "none"
                ),
                "sensor": 255 if self._cliff_fault_sensor is None else self._cliff_fault_sensor,
            },
        }

    async def command(self, command):
        op = validate_command(command)
        _append_bounded(self.commands, command, self._max_history)
        now = round(time.monotonic() * 1000)
        self._watchdog(now)
        if self.fail_command and command.startswith(self.fail_command):
            raise HeadError("Simulated uncertain ACK")
        if (self._body_replay is not None
                and op in {"arm", "armdrive", "armlift", "drive", "lift", "grip", "keepalive"}):
            raise HeadError("Simulated body replay has no motion authority")
        if op in {"arm", "armdrive", "armlift"}:
            if op == "armdrive" and self.servos_attached:
                raise HeadError("Body retains actuator PWM; preserve its hold")
            if op == "armlift" and self.grip_attached:
                raise HeadError("Body retains actuator PWM; preserve its hold")
            if self._command_timeout_latched:
                raise HeadError("Simulated command timeout latched; local rearm required")
            if self._cliff_fault_sensor is not None:
                raise HeadError("Simulated cliff safety interlock latched")
            self._stop_motion()
            self._last_motion_ms = now
            self.armed = True
            if op == "arm":
                self.lift_attached = True
                self.grip_attached = True
            elif op == "armlift":
                self.lift_attached = True
        elif op in {"disarm", "halt"}:
            self._stop_motion()
            self.armed = False
        elif op == "stop":
            self._stop_motion()
        elif op in {"drive", "lift", "grip", "keepalive"} and not self.armed:
            raise HeadError("Body disarmed")
        if op == "disarm":
            self.lift_attached = False
            self.grip_attached = False
        if (op == "lift" and not self.lift_attached) or (
            op == "grip" and not self.grip_attached
        ):
            raise HeadError("Actuator disarmed")
        if op in {
            "arm", "armdrive", "armlift", "drive", "lift", "grip", "keepalive",
        } or (op == "stop" and self.armed):
            self._last_control_ms = now
        if op == "drive":
            left, right, duration = drive_arguments(command)
            self._motor = (left, right)
            self._drive_deadline_ms = now + duration
        elif op == "grip":
            angle = int(command.split()[1])
            self.gripped = abs(angle - self.grip_closed) < abs(angle - self.grip_open)
            if not self.gripped:
                self.lifted = False
        elif op == "lift":
            angle = int(command.split()[1])
            self.lifted = self.gripped and abs(angle - self.lift_up) < abs(angle - self.lift_down)
        return {"ok": True, "reply": expected_ack(command), "robot_id": self.id}

    async def snapshot(self):
        self._watchdog(round(time.monotonic() * 1000))
        if self.fail_snapshot:
            raise HeadError("Simulated camera failure")
        with Image.new("RGB", (200, 200), "white") as image, BytesIO() as out:
            if self.show_target:
                x, y = (100, 65) if self.lifted else self.position
                ImageDraw.Draw(image).rectangle((x - 7, y - 5, x + 7, y + 5), fill=(240, 0, 0))
            image.save(out, "JPEG")
            return out.getvalue()

    async def set_expression_style(self, style: object) -> dict[str, object]:
        if hasattr(style, "as_dict"):
            payload = dict(style.as_dict())
        elif isinstance(style, Mapping):
            payload = {
                "blink_cadence_s": float(style["blink_cadence_s"]),
                "gaze_curiosity": float(style["gaze_curiosity"]),
                "resting_mood": str(style["resting_mood"]),
            }
        else:
            raise ValueError("Unsupported expression style payload")
        self.expression_style = payload
        return {"ok": True, "robot_id": self.id, "expression_style": dict(payload)}

    async def face_event(self, event: str) -> dict[str, object]:
        if type(event) is not str or not event.strip():
            raise ValueError("face_event requires a non-empty event name")
        clean = event.strip()[:48]
        self.current_face = simulated_face_state(clean)
        _append_bounded(self.face_events, (clean, time.monotonic()), self._max_history)
        return {"ok": True, "robot_id": self.id, "event": clean, "face": self.current_face}

    def set_speech_envelope(self, level: float) -> float:
        if type(level) not in (int, float) or not math.isfinite(float(level)):
            raise ValueError("speech_envelope must be a finite number")
        clamped = max(0.0, min(1.0, float(level)))
        self.speech_envelope = clamped
        return clamped


class SimulationVision:
    async def detect(self, jpeg, label):
        with BytesIO(jpeg) as source, Image.open(source) as image, image.convert("RGB") as rgb:
            pixels = np.array(rgb)
        yy, xx = np.where((pixels[:, :, 0] > 150) & (pixels[:, :, 1] < 80) & (pixels[:, :, 2] < 80))
        if len(xx) == 0:
            return []
        return [
            Detection(
                label,
                0.99,
                (float(xx.min()), float(yy.min()), float(xx.max() + 1), float(yy.max() + 1)),
            )
        ]


class SimulatedSpeaker:
    # Test-only capability: mirrors checks at the nonblocking simulated send.
    # It does not assert any physical decoder, DMA, or loudspeaker state.
    supports_permission_checks = True
    supports_utterance_correlation = True

    def __init__(
        self,
        *,
        max_history: int | None = DEFAULT_MAX_SIMULATOR_HISTORY,
        confirm_playback: bool = False,
    ):
        self._max_history = _validate_max_history(max_history)
        self._confirm_playback = bool(confirm_playback)
        self.last_playback_confirmed = False
        self._last_playback_confirmed: dict[str, bool] = {}
        self._last_playback_receipt: dict[str, PlaybackReceipt] = {}
        self.spoken = []

    def last_playback_receipt_for(self, robot_id: str) -> PlaybackReceipt | None:
        return self._last_playback_receipt.get(robot_id)

    def last_playback_confirmed_for(
        self, robot_id: str, *, utterance_id: str | None = None,
    ) -> bool:
        if utterance_id is not None:
            receipt = self._last_playback_receipt.get(robot_id)
            return (
                receipt is not None
                and receipt.utterance_id == utterance_id
                and receipt.status == "completed"
                and receipt.confirmed is True
            )
        return self._last_playback_confirmed.get(robot_id, self.last_playback_confirmed) is True

    @asynccontextmanager
    async def session(self, robots):
        yield

    async def say(self, robot, text, *, permission_check=None, utterance_id: str | None = None):
        self.last_playback_confirmed = False
        self._last_playback_confirmed[robot.id] = False
        utt_id = (
            utterance_id
            if isinstance(utterance_id, str) and utterance_id
            else f"utt_{uuid.uuid4().hex[:12]}"
        )
        if permission_check is not None and not permission_check():
            self._last_playback_receipt[robot.id] = PlaybackReceipt(
                utterance_id=utt_id,
                robot_id=robot.id,
                device_id=getattr(robot, "device_id", "") or robot.id,
                boot_id=None,
                before_seq=None,
                after_seq=None,
                status="aborted",
                confirmed=False,
            )
            raise RuntimeError("Simulated speech permission revoked")
        _append_bounded(self.spoken, (robot.id, text), self._max_history)
        self.last_playback_confirmed = self._confirm_playback
        self._last_playback_confirmed[robot.id] = self._confirm_playback
        self._last_playback_receipt[robot.id] = PlaybackReceipt(
            utterance_id=utt_id,
            robot_id=robot.id,
            device_id=getattr(robot, "device_id", "") or robot.id,
            boot_id=None,
            before_seq=None,
            after_seq=None,
            status="completed" if self._confirm_playback else "uncertain",
            confirmed=self._confirm_playback,
        )


@dataclass
class _LocalPlayback:
    key: str
    audio: bytes
    finished: asyncio.Future[bool]
    permitted: Callable[[], bool] | None
    may_take: Callable[[], bool] | None
    on_handoff: Callable[[bool], None] | None
    owner: str | None = None


class LocalVirtualSpeaker:
    """Synthesize locally. Only the audio device playing this clip may confirm delivery."""

    supports_permission_checks = True
    supports_utterance_correlation = True

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
        *,
        max_history: int | None = DEFAULT_MAX_SIMULATOR_HISTORY,
    ):
        self.settings = settings
        self.client = client
        self._max_history = _validate_max_history(max_history)
        self._receipts: dict[str, PlaybackReceipt] = {}
        self._pending: dict[str, _LocalPlayback] = {}
        self.output = None
        self.spoken: list[dict[str, object]] = []
        self.active_robot: str | None = None
        self.audio_available = False
        self.muted = False
        self.disconnected = False

    def last_playback_receipt_for(self, robot_id: str) -> PlaybackReceipt | None:
        return self._receipts.get(robot_id)

    def last_playback_confirmed_for(
        self, robot_id: str, *, utterance_id: str | None = None,
    ) -> bool:
        receipt = self._receipts.get(robot_id)
        return bool(
            receipt and receipt.confirmed
            and (utterance_id is None or receipt.utterance_id == utterance_id)
        )

    def playback_key(self, robot_id: str) -> str | None:
        clip = self._pending.get(robot_id)
        if clip is None or clip.finished.done():
            return None
        if (
            self.muted or self.disconnected or (clip.permitted and not clip.permitted())
            or (clip.owner is None and clip.may_take and not clip.may_take())
        ):
            if clip.owner is None and clip.on_handoff is not None:
                clip.on_handoff(False)
                clip.on_handoff = None
            self.cancel_local_playback(robot_id)
            return None
        return clip.key

    def take_audio(
        self, robot_id: str, key: str, session: str, *,
        deliver: Callable[[bytes], None] | None = None,
    ) -> bytes | None:
        if key != self.playback_key(robot_id):
            return None
        clip = self._pending[robot_id]
        if clip.owner is not None:
            return None
        if deliver is not None:
            try:
                deliver(clip.audio)
            except (OSError, RuntimeError):
                if clip.on_handoff is not None:
                    clip.on_handoff(False)
                    clip.on_handoff = None
                self.cancel_local_playback(robot_id)
                raise
        clip.owner = session
        self._receipts[robot_id] = replace(self._receipts[robot_id], status="transmitted")
        if clip.on_handoff is not None:
            clip.on_handoff(True)
            clip.on_handoff = None
        return clip.audio

    def finish_playback(self, robot_id: str, key: str, session: str, played: bool) -> bool:
        if key != self.playback_key(robot_id):
            return False
        clip = self._pending[robot_id]
        if clip.owner != session:
            return False
        clip.finished.set_result(played)
        return True

    @asynccontextmanager
    async def session(self, robots, *, passive: bool = False):
        yield

    def cancel_local_playback(self, rid: str) -> None:
        clip = self._pending.pop(rid, None)
        if clip and not clip.finished.done():
            # Explicit owner retirement can cancel a published key without
            # another playback_key probe. Observe it at this actual boundary,
            # not after a generic synthesis or transport failure.
            if (
                clip.owner is None and clip.on_handoff is not None
                and clip.permitted is not None and not clip.permitted()
            ):
                clip.on_handoff(False)
            clip.finished.set_result(False)
            if clip.owner and self.output:
                self.output.stop(clip.key)
        receipt = self._receipts.get(rid)
        if receipt and receipt.status in ("admitted", "transmitted"):
            self._receipts[rid] = replace(receipt, status="aborted", confirmed=False)
        if self.active_robot == rid:
            self.active_robot = None

    async def interrupt(self, robot) -> None:
        self.cancel_local_playback(robot.id if hasattr(robot, "id") else str(robot))

    async def synthesize(self, robot, text: str) -> bytes:
        url = self.settings.kokoro_url.strip().rstrip("/")
        if self.client is None or not is_local_endpoint(url):
            return b""
        try:
            resp = await self.client.post(
                f"{url}/v1/audio/speech",
                json={
                    "model": "kokoro", "voice": getattr(robot, "voice", "af_heart"),
                    "input": text, "response_format": "wav", "stream": False,
                },
                timeout=15.0,
            )
            if resp.status_code != 200 or not 44 < len(resp.content) <= 8_000_000:
                return b""
            with wave.open(BytesIO(resp.content), "rb") as wav:
                if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
                    return b""
                n = wav.getnframes()
                if not 0 < n <= wav.getframerate() * 60:
                    return b""
                if len(wav.readframes(n)) != n * wav.getnchannels() * wav.getsampwidth():
                    return b""
            return resp.content
        except (httpx.HTTPError, TimeoutError, OSError, wave.Error, EOFError):
            return b""

    async def say(
        self,
        robot,
        text: str,
        *,
        permission_check: Callable[[], bool] | None = None,
        on_handoff: Callable[[bool], None] | None = None,
        claim_deadline: object = None,
        utterance_id: str | None = None,
        admission_check: Callable[[], bool] | None = None,
    ) -> bool:
        rid = robot.id
        self.cancel_local_playback(rid)
        receipt = PlaybackReceipt(
            utterance_id=utterance_id or f"utt_{uuid.uuid4().hex}",
            robot_id=rid, device_id=getattr(robot, "device_id", "") or rid,
            boot_id=None, before_seq=None, after_seq=None, status="admitted", confirmed=False,
        )
        self._receipts[rid] = receipt
        self.active_robot = rid
        clip = None
        status: PlaybackStatus = "aborted"
        try:
            if self.muted or self.disconnected or (permission_check and not permission_check()):
                return False
            synthesis_requested = (
                self.client is not None and is_local_endpoint(self.settings.kokoro_url)
            )
            audio = await self.synthesize(robot, text)
            if self._receipts.get(rid) is not receipt:
                # This exact admission retired before a clip could exist.
                if on_handoff is not None:
                    on_handoff(False)
                return False
            if permission_check and not permission_check():
                return False
            self.audio_available = bool(audio)
            if not audio:
                if (
                    synthesis_requested and not self.muted and not self.disconnected
                    and (admission_check is None or admission_check())
                ):
                    getLogger(__name__).warning(
                        "Local voice synthesis unavailable. Check Kokoro and the selected voice. "
                        "Typed chat is still available."
                    )
                return False
            clip = _LocalPlayback(
                uuid.uuid4().hex, audio, asyncio.get_running_loop().create_future(),
                permission_check, admission_check, on_handoff,
            )
            self._pending[rid] = clip
            if self.output is None:
                return False
            self.output.submit(rid, clip.key)
            deadline = time.monotonic() + 65
            while not clip.finished.done():
                if self.playback_key(rid) is None or time.monotonic() >= deadline:
                    self.cancel_local_playback(rid)
                    break
                await asyncio.wait({clip.finished}, timeout=0.1)
            if clip.owner is None:
                return False
            played = clip.finished.result()
            if played and (not permission_check or permission_check()):
                status = "completed"
                _append_bounded(self.spoken, {
                    "robot_id": rid, "utterance_id": receipt.utterance_id, "text": text,
                    "audio_synthesized": True, "at": time.monotonic(),
                }, self._max_history)
            else:
                status = "uncertain"
            return True
        finally:
            if self._receipts.get(rid) is receipt or (
                clip is not None and self._pending.get(rid) is clip
            ):
                if clip and not clip.finished.done():
                    self.cancel_local_playback(rid)
                self._pending.pop(rid, None)
                self._receipts[rid] = replace(
                    receipt, status=status, confirmed=status == "completed",
                )
                if self.active_robot == rid:
                    self.active_robot = None


class SimulatedChat:
    """Deterministic local chat matching the real BrainDecision endpoint contract."""

    def __init__(self, *, decisions: Sequence[BrainDecision] | None = None):
        self._decisions: list[BrainDecision] = list(decisions or ())

    async def reply(self, history):
        return "I see a candy on the desk." if len(history) <= 2 else "That looks interesting."

    @staticmethod
    def _default_tool_call(
        text: str,
        active_target: str | None,
        tools: Sequence[str],
        turn_generation: int,
    ) -> ToolCall | None:
        lowered = text.casefold()
        if "look" in tools and any(k in lowered for k in ("look", "see what", "check camera")):
            return ToolCall(
                call_id=f"sim-look-{turn_generation}",
                name="look",
                arguments={"focus": active_target, "question": text[:280]},
                turn_generation=turn_generation,
            )
        if "recall" in tools and any(k in lowered for k in ("remember", "recall", "last time")):
            return ToolCall(
                call_id=f"sim-recall-{turn_generation}",
                name="recall",
                arguments={"op": "search", "query": active_target or text[:120]},
                turn_generation=turn_generation,
            )
        if "remind" in tools and "remind" in lowered:
            return ToolCall(
                call_id=f"sim-remind-{turn_generation}",
                name="remind",
                arguments={
                    "op": "list" if "list" in lowered else "create",
                    "trigger_query": active_target or "observation",
                    "message": text[:240],
                },
                turn_generation=turn_generation,
            )
        if "idea" in tools and "idea" in lowered:
            return ToolCall(
                call_id=f"sim-idea-{turn_generation}",
                name="idea",
                arguments={"op": "save", "summary": text[:240]},
                turn_generation=turn_generation,
            )
        if "approach" in tools and any(k in lowered for k in ("approach", "go to", "move to")):
            return ToolCall(
                call_id=f"sim-approach-{turn_generation}",
                name="approach",
                arguments={"target": active_target or "target"},
                turn_generation=turn_generation,
            )
        if "inspect" in tools and any(
            k in lowered for k in ("battery", "voltage", "aux", "sensor", "pickup status", "status")
        ):
            aux_hit = any(k in lowered for k in ("battery", "voltage", "aux", "sensor"))
            target = (
                "pickup_status" if "pickup" in lowered
                else "aux_status" if aux_hit
                else "status"
            )
            return ToolCall(
                call_id=f"sim-inspect-{turn_generation}",
                name="inspect",
                arguments={"target": target},
                turn_generation=turn_generation,
            )
        if "express" in tools and any(k in lowered for k in ("smile", "happy", "express")):
            return ToolCall(
                call_id=f"sim-express-{turn_generation}",
                name="express",
                arguments={"mood": "happy"},
                turn_generation=turn_generation,
            )
        return None

    async def decide(
        self,
        context: Mapping[str, object],
        tools: Sequence[str] = ACTIVE_TOOLS,
        *,
        turn_generation: int = 0,
        images: Sequence[bytes] | None = None,
    ) -> BrainDecision:
        if self._decisions:
            nxt = self._decisions.pop(0)
            return BrainDecision(
                action=nxt.action,
                text=nxt.text,
                mood=nxt.mood,
                tool_calls=tuple(
                    ToolCall(
                        call_id=c.call_id,
                        name=c.name,
                        arguments=c.arguments,
                        turn_generation=c.turn_generation or turn_generation,
                    )
                    for c in nxt.tool_calls
                ),
                active_target=nxt.active_target,
                turn_generation=nxt.turn_generation or turn_generation,
            )
        target = context.get("active_target")
        active_target = target if isinstance(target, str) and target.strip() else None
        text = str(context.get("text", "")).strip()
        if not text:
            return BrainDecision(
                action="silence", active_target=active_target, turn_generation=turn_generation,
            )
        tool_results = context.get("tool_results")
        if not tool_results:
            auto_call = self._default_tool_call(text, active_target, tools, turn_generation)
            if auto_call is not None:
                return BrainDecision(
                    action="tool",
                    tool_calls=(auto_call,),
                    active_target=active_target,
                    turn_generation=turn_generation,
                )
        reply_text = (
            "I see a candy on the desk."
            if active_target is None
            else f"Checking {active_target}."
        )
        return BrainDecision(
            action="speak",
            text=reply_text,
            mood="neutral",
            active_target=active_target,
            turn_generation=turn_generation,
        )



class SimulatedScene:
    """Deterministic fake semantics for tests only; never evidence of real vision."""

    async def compare(self, before: bytes, after: bytes) -> SceneChange | None:
        if before == after:
            return None
        return SceneChange("object", "A red desk object changed position", 0.99)
