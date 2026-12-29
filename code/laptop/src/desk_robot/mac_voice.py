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
import uuid
import wave
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path

import httpx

from .brain_arbiter import PRIORITY_HUMAN_SPEECH
from .proactive_brain import InteractionTurn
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

    def attach(self):
        self.connected = True
        self.speaker.output = self
        self.media.mic_changed = self.sync_mic
        self.sync_mic(self.rid)

    def sync_mic(self, rid):
        if rid != self.rid:
            return
        self._retire()
        state = self.media.status(rid)
        enabled = bool(state["mic_available"])
        self.rt.mac_mic = "starting" if enabled else "muted"
        self.send({"op": "listen", "epoch": state["mic_epoch"], "enabled": enabled})

    def _retire(self):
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
        audio = self.speaker.take_audio(rid, key, self.owner)
        if audio is None:
            return
        with wave.open(BytesIO(audio), "rb") as stream:
            self.send({
                "op": "play", "id": key, "rate": stream.getframerate(),
                "pcm": base64.b64encode(stream.readframes(stream.getnframes())).decode("ascii"),
            })

    def stop(self, key):
        if self.connected:
            self.send({"op": "stop", "id": key})

    def _current(self, epoch, device):
        status = self.media.status(self.rid)
        return (
            self.connected and self.device == device and status["mic_available"]
            and status["mic_epoch"] == epoch
        )

    async def event(self, message):
        if not self.connected:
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
            enabled = not self.media.status(rid)["mic_enabled"]
            from .controller import OperationError
            from .runtime import InputPermissionSaveError

            try:
                await self.rt.apply_owner_permissions(rid, mic_enabled=enabled)
            except (InputPermissionSaveError, OperationError):
                log.warning("Mic change was not saved. Check Pip's microphone setting.")
                self.rt.mac_mic = "save failed"
            return
        if kind == "mic":
            self.rt.mac_mic = message["status"]
            if self.rt.mac_mic != "listening":
                self._retire()
            return
        device = self.device
        if not self._current(epoch, device) or self.rt.mac_mic != "listening":
            return
        phrase = message["phrase"]
        if kind == "onset" and phrase > self.last_phrase:
            self.last_phrase = phrase
            generation = self.pet.turn_states[rid].on_human_speech_onset().value
            self.pending = (phrase, generation)
            self.rt.coordinator.set_voice_state(active_robots={rid})
            self.speaker.cancel_local_playback(rid)
            if self.turn and not self.turn.done() and not self.turn.cancelling():
                self.turn.cancel()
            await asyncio.gather(
                self.pet.finish_interruption(rid),
                self.rt.coordinator.stop_active_exploration(),
            )
        elif kind == "words" and self.pending and phrase == self.pending[0]:
            _, generation = self.pending
            self.pending = None
            self.rt.coordinator.set_voice_state(active_robots=set())
            text = message["text"].strip()
            if not 0 < len(text) <= 800 or self.pet.turn_states[rid].generation != generation:
                self.pet.turn_states[rid].finish(generation)
                return
            command = text.casefold().strip(" .!,")
            name = self.rt.settings.robot(rid).name.casefold()
            commands = ("stop", "please stop", f"{name} stop", f"{name}, stop")
            if self.stop_pet and command in commands:
                try:
                    await self.stop_pet(rid, quiet=False, explicit_recovery=False)
                finally:
                    self.pet.turn_states[rid].finish(generation)
                return
            turn = InteractionTurn(
                robot_id=rid, turn_generation=generation, role="human", text=text,
                priority=PRIORITY_HUMAN_SPEECH, is_directed=True,
                source_event_id=f"mac_{self.owner}_{phrase}",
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
            await self.pet.run_brain_turn(
                rid, turn, session_valid=lambda: self._current(epoch, device),
            )
        except (RuntimeError, ModelDecisionError, OllamaStreamProviderError, httpx.HTTPError):
            log.warning("Pip could not finish the local voice turn. Check the model service.")
        finally:
            self.pet.turn_states[rid].finish(turn.turn_generation)

    async def close(self):
        self.connected = False
        self.media.mic_changed = None
        self._retire()
        self.speaker.cancel_local_playback(self.rid)
        self.speaker.output = None
        self.rt.mac_mic = "unavailable"
        if self.turn:
            await asyncio.gather(self.turn, return_exceptions=True)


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
        if proc.returncode is None and not proc.stdin.is_closing():
            proc.stdin.write(json.dumps(message).encode() + b"\n")

    voice = MacVoice(rt, send, stop_pet)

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
