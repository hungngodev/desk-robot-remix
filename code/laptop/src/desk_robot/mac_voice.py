"""One Mac audio device for the interactive pet. The UI never owns a turn."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import plistlib
import subprocess
import sys
import tempfile
import unicodedata
import uuid
import wave
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path

import httpx

from .brain_arbiter import PRIORITY_HUMAN_SPEECH, PRIORITY_STOP
from .duplex_turn_arbiter import classify_overlap
from .proactive_brain import InteractionTurn, VoiceSequence
from .simulator import LocalVirtualSpeaker
from .speech_adapters import ModelDecisionError
from .streamed_ollama import OllamaStreamProviderError

log = logging.getLogger(__name__)


def build_helper() -> Path:
    source = Path(__file__).with_name("MacVoice.swift")
    info = plistlib.dumps({
        "CFBundleIdentifier": "org.deskrobot.pip.voice",
        "CFBundleName": "Pip",
        "NSMicrophoneUsageDescription": "Pip listens on this Mac while Mic is on.",
        "NSSpeechRecognitionUsageDescription": "Pip transcribes speech on this Mac only.",
    })
    revision = hashlib.sha256(source.read_bytes() + info).hexdigest()[:16]
    cache = Path.home() / "Library/Caches/desk-robot/voice"
    cache.mkdir(parents=True, mode=0o700, exist_ok=True)
    path = cache / f"Pip-{revision}"
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            plist = Path(tmp) / "Info.plist"
            plist.write_bytes(info)
            binary = Path(tmp) / "Pip"
            subprocess.run([
                "/usr/bin/swiftc", "-swift-version", "5", str(source), "-o", str(binary),
                "-Xlinker", "-sectcreate", "-Xlinker", "__TEXT", "-Xlinker", "__info_plist",
                "-Xlinker", str(plist),
            ], check=True, timeout=90)
            os.replace(binary, path)
    return path


class MacVoice:
    def __init__(self, rt, send, stop_pet=None):
        self.stop_pet = stop_pet
        self.rt = rt
        self.media = rt.virtual_media
        self.pet = rt.pet
        self.rid = rt.settings.robots[0].id
        self.speaker = rt.conversation.speaker
        self.send = send
        self.owner = uuid.uuid4().hex
        self.pending = None
        self.turn = None
        self.connected = False
        self.device = 0
        self.last_phrase = 0
        self.listener_phrase = None
        self.preemption = None
        self.on_disconnect = None
        self._mic_status = "unavailable"
        self._mic_retry: bool | None = None
        self._mic_changed_callback = self.sync_mic
        self._mic_choice_callback = self._mic_choice

    def attach(self):
        self.connected = True
        self.speaker.output = self
        self.media.mic_changed = self._mic_changed_callback
        self.rt.mic_permission_choice = self._mic_choice_callback
        self.sync_mic(self.rid)

    def _publish_mic_status(self):
        status = self._mic_status
        if self._mic_retry is not None:
            choice = "ON" if self._mic_retry else "OFF"
            status += f" · {choice} not saved; retry"
        self.rt.mac_mic = status

    def _send_mic_retry(self):
        try:
            self.send({
                "op": "mic_save", "epoch": self.media.status(self.rid)["mic_epoch"],
                "retry": self._mic_retry,
            })
        except (OSError, RuntimeError):
            # A menu status transport failure cannot undo a committed choice.
            log.warning("Mac microphone menu status unavailable.")

    def _set_mic_retry(self, choice: bool | None):
        if not self.connected or self.speaker.output is not self:
            return
        changed = self._mic_retry is not choice
        self._mic_retry = choice
        self._publish_mic_status()
        if changed or choice is not None:
            self._send_mic_retry()

    def _mic_choice(self, rid, enabled, phase):
        if rid == self.rid and (
            phase == "committed"
            or (phase == "requested" and self._mic_retry is not None
                and self._mic_retry is not enabled)
        ):
            # A newer opposite choice supersedes Retry even before its save.
            self._set_mic_retry(None)

    def sync_mic(self, rid):
        if rid != self.rid or not self.connected or self.speaker.output is not self:
            return
        self._retire()
        state = self.media.status(rid)
        enabled = bool(state["mic_available"])
        self._mic_status = "starting" if enabled else "muted"
        self._publish_mic_status()
        try:
            self.send({"op": "listen", "epoch": state["mic_epoch"], "enabled": enabled})
        except (OSError, RuntimeError):
            self._mic_status = "unavailable"
            self._publish_mic_status()
            log.warning("Mac microphone control unavailable.")

    def _retire(self):
        self.listener_phrase = None
        if self.pending:
            self.pet.turn_states[self.rid].finish(self.pending[1])
        self.pending = None
        self.rt.coordinator.set_voice_state(active_robots=set())
        self.device += 1
        if self.turn and not self.turn.done() and not self.turn.cancelling():
            self.turn.cancel()

    def submit(self, rid, key):
        if rid != self.rid or not self.connected:
            self.speaker.cancel_local_playback(rid)
            return

        def deliver(audio):
            with wave.open(BytesIO(audio), "rb") as stream:
                self.send({
                    "op": "play", "id": key, "rate": stream.getframerate(),
                    "pcm": base64.b64encode(stream.readframes(stream.getnframes())).decode("ascii"),
                })

        try:
            self.speaker.take_audio(rid, key, self.owner, deliver=deliver)
        except (OSError, RuntimeError):
            self._disconnected()

    def stop(self, key):
        if self.connected:
            try:
                self.send({"op": "stop", "id": key})
            except (OSError, RuntimeError):
                self._disconnected()

    def _disconnected(self):
        self.connected = False
        self.rt.mac_mic = "unavailable"
        if self.on_disconnect:
            self.on_disconnect()

    def _cleanup_done(self, task):
        if not task.cancelled() and task.exception() is not None:
            log.warning("Mac voice interruption failed. Restart Pip to reconnect.")
            if self.connected and self.speaker.output is self:
                self._disconnected()

    def _interrupt(self, phrase):
        rid = self.rid
        generation = self.pet.turn_states[rid].on_human_speech_onset().value
        self.pending = (phrase, generation)
        self.rt.coordinator.set_voice_state(active_robots={rid})
        self.speaker.cancel_local_playback(rid)
        if self.turn and not self.turn.done() and not self.turn.cancelling():
            self.turn.cancel()
        # Keep consuming partials, especially STOP, while old output retires.
        if self.preemption is None or self.preemption.done():
            self.preemption = asyncio.gather(
                self.pet.finish_interruption(rid),
                self.rt.coordinator.stop_active_exploration(),
            )
            self.preemption.add_done_callback(self._cleanup_done)

    def _current(self, epoch, device):
        status = self.media.status(self.rid)
        return (
            self.connected and self.speaker.output is self
            and self.device == device and status["mic_available"]
            and status["mic_epoch"] == epoch
        )

    async def event(self, message):
        if not self.connected or self.speaker.output is not self:
            return
        kind = message.get("event")
        rid = self.rid
        if kind == "ended":
            self.speaker.finish_playback(
                rid, message["id"], self.owner, message.get("played") is True,
            )
            return
        epoch = message.get("epoch")
        if epoch != self.media.status(rid)["mic_epoch"]:
            return
        if kind == "toggle":
            # A click on a retired Retry label must not become the opposite toggle.
            if message.get("retry") is not self._mic_retry:
                self._send_mic_retry()
                return
            enabled = (
                self._mic_retry if self._mic_retry is not None
                else not self.media.status(rid)["mic_enabled"]
            )
            from .controller import OperationError
            from .runtime import InputPermissionSaveError

            try:
                await self.rt.apply_owner_permissions(rid, mic_enabled=enabled)
            except InputPermissionSaveError:
                log.warning("Mic change was not saved. Retry Pip's microphone setting.")
                self._set_mic_retry(enabled)
            except OperationError:
                # A newer admission already retired a contrary retry. The same
                # unsaved choice remains valid until a current commit.
                pass
            else:
                self._set_mic_retry(None)
            return
        if kind == "mic":
            self._mic_status = message["status"]
            self._publish_mic_status()
            if self._mic_status != "listening":
                self._retire()
            return
        device = self.device
        if not self._current(epoch, device) or self._mic_status != "listening":
            return
        phrase = message["phrase"]
        text = message.get("text", "").strip()
        name = unicodedata.normalize("NFC", self.rt.settings.robot(rid).name.casefold())
        command = unicodedata.normalize("NFC", text.casefold()).strip(" .!,?")
        stop = command in (
            "stop", "please stop", f"{name} stop", f"{name}, stop",
            "dừng lại", f"{name} dừng lại", f"{name}, dừng lại",
        )
        state = self.pet.turn_states[rid]

        def stop_current(started: int) -> bool:
            # A project edit can retire the previous output during this
            # mic phrase. An intervening STOP retires even a late STOP.
            return stop and self.stop_pet is not None and not state.superseded_since(
                started, priority=PRIORITY_STOP,
            )

        if kind == "onset" and phrase > self.last_phrase:
            self.last_phrase = phrase
            self.listener_phrase = None
            if self.speaker.playback_key(rid) is not None and (
                classify_overlap(text, robot_speaking=True) == "backchannel"
            ):
                self.listener_phrase = (phrase, state.generation)
                return
            self._interrupt(phrase)
        elif kind not in ("partial", "words") or phrase != self.last_phrase:
            return
        elif self.listener_phrase:
            _, started = self.listener_phrase
            if (classify_overlap(text, robot_speaking=True) != "interrupt"
                    or (started != state.generation and not stop_current(started))):
                if kind == "words":
                    self.listener_phrase = None
                return
            self.listener_phrase = None
            self._interrupt(phrase)

        if not self.pending or phrase != self.pending[0]:
            return
        _, generation = self.pending
        if kind != "words" and not (stop and self.stop_pet):
            return
        self.pending = None
        self.rt.coordinator.set_voice_state(active_robots=set())
        if stop_current(generation):
            try:
                await self.stop_pet(rid, quiet=False, explicit_recovery=False)
            finally:
                state.finish(generation)
            return
        if not 0 < len(text) <= 800 or state.generation != generation:
            state.finish(generation)
            return
        turn = InteractionTurn(
            robot_id=rid, turn_generation=generation, role="human", text=text,
            priority=PRIORITY_HUMAN_SPEECH, is_directed=True,
            source_event_id=f"mac_{self.owner}_{phrase}",
            voice=VoiceSequence(f"mac:{self.owner}:{epoch}:{device}", phrase),
        )
        self.turn = self.pet._register_owned_task(
            asyncio.create_task(self._respond(turn, epoch, device)),
            robot_id=rid,
            kind="mac_voice_turn",
            generation=self.pet.states[rid].generation,
            record_errors=False,
        )

    async def _respond(self, turn, epoch, device):
        rid = self.rid
        if self.pet.turn_states[rid].generation != turn.turn_generation:
            return
        try:
            if self.preemption is not None:
                await asyncio.shield(self.preemption)
            if (not self._current(epoch, device)
                    or self.pet.turn_states[rid].generation != turn.turn_generation):
                return
            await self.pet.run_brain_turn(
                rid, turn, session_valid=lambda: self._current(epoch, device),
            )
        except (RuntimeError, ModelDecisionError, OllamaStreamProviderError, httpx.HTTPError):
            log.warning("Pip could not finish the local voice turn. Check the model service.")
        finally:
            self.pet.turn_states[rid].finish(turn.turn_generation)

    async def close(self):
        self.connected = False
        if self.media.mic_changed is self._mic_changed_callback:
            self.media.mic_changed = None
        if self.rt.mic_permission_choice is self._mic_choice_callback:
            self.rt.mic_permission_choice = None
        if self.speaker.output is self:
            self._retire()
            self.speaker.cancel_local_playback(self.rid)
            self.speaker.output = None
            self.rt.mac_mic = "unavailable"
        elif self.turn and not self.turn.done() and not self.turn.cancelling():
            self.turn.cancel()
        if self.turn:
            await asyncio.gather(self.turn, return_exceptions=True)
        if self.preemption is not None:
            if not self.preemption.done():
                self.preemption.cancel()
            await asyncio.gather(self.preemption, return_exceptions=True)


@asynccontextmanager
async def mac_voice_session(rt, stop_pet):
    rt.mac_mic = "unavailable"
    if (sys.platform != "darwin" or rt.settings.mode != "simulation"
            or not rt.settings.virtual_interactive
            or not isinstance(rt.conversation.speaker, LocalVirtualSpeaker)):
        yield
        return
    try:
        binary = await asyncio.to_thread(build_helper)
        proc = await asyncio.create_subprocess_exec(
            str(binary), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )
    except (OSError, subprocess.SubprocessError):
        log.warning("Mac voice unavailable. Check the Swift toolchain. Typed chat is available.")
        yield
        return

    async with _device_session(rt, proc, stop_pet):
        yield


@asynccontextmanager
async def _device_session(rt, proc, stop_pet=None):
    def send(message):
        if proc.returncode is not None or proc.stdin.is_closing():
            raise BrokenPipeError("Mac voice helper is unavailable")
        proc.stdin.write(json.dumps(message).encode() + b"\n")

    voice = MacVoice(rt, send, stop_pet)
    voice.on_disconnect = proc.stdin.close

    async def read():
        try:
            voice.attach()
            while line := await proc.stdout.readline():
                await voice.event(json.loads(line))
        except (TimeoutError, RuntimeError, ValueError, KeyError, OSError):
            log.warning("Mac voice disconnected. Restart Pip to reconnect.")
        finally:
            proc.stdin.close()
            await voice.close()

    reader = asyncio.create_task(read())
    try:
        yield
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=2)
        except TimeoutError:
            proc.kill()
            await proc.wait()
        await reader
