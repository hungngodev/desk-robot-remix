"""Replay synthetic speech through one local Pip without capture or audible output."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import subprocess
import tempfile
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from desk_robot.api import create_app
from desk_robot.config import is_local_endpoint, load_settings
from desk_robot.mac_voice import MacVoice, build_helper

PROMPTS = (
    "What is your battery level?", "Yeah.", "Actually, look for the red keys.", "Stop!",
)


def transcribe(helper, paths):
    result = subprocess.run([helper, "--transcribe", *paths], capture_output=True, timeout=90)
    if result.returncode == 3:
        raise RuntimeError("Requires macOS 26, Swift 6.2 and installed English speech assets")
    result.check_returncode()
    events = [json.loads(line) for line in result.stdout.splitlines()]
    if sum(e["event"] == "words" for e in events) != len(paths):
        raise RuntimeError("Missing on-device transcription")
    return events


async def replay(events, settings):
    played = asyncio.Queue()
    stopped, decisions = [], []

    def send(message):
        if message["op"] == "play":
            played.put_nowait(message)
        if message["op"] == "stop":
            stopped.append(message["id"])

    @asynccontextmanager
    async def device(rt, stop):
        nonlocal voice
        voice = MacVoice(rt, send, stop)
        voice.attach()
        try:
            yield
        finally:
            await voice.close()

    async def feed(phrase):
        for event in events:
            if event["phrase"] == phrase:
                await voice.event({**event, "epoch": epoch})

    async def response():
        pending = asyncio.create_task(played.get())
        try:
            done, _ = await asyncio.wait(
                (pending, voice.turn), timeout=90, return_when=asyncio.FIRST_COMPLETED,
            )
            if pending not in done:
                if voice.turn in done:
                    await voice.turn
                raise RuntimeError("No local clip. Check the model decision and Kokoro.")
            return pending.result()
        finally:
            pending.cancel()

    # Replace only the OS device. Keep the application's startup and STOP owner.
    voice = None
    env = {f"DESK_ROBOT_{k}_TOKEN": secrets.token_hex(24) for k in ("API", "TOOL", "SPEECH")}
    with patch.dict(os.environ, env), patch("desk_robot.mac_voice.mac_voice_session", device):
        app = create_app(settings, local_voice=True)
        async with app.router.lifespan_context(app):
            rt = app.state.runtime
            rid = voice.rid
            await rt.apply_owner_permissions(rid, mic_enabled=True, camera_enabled=True)
            epoch = rt.virtual_media.status(rid)["mic_epoch"]
            await voice.event(dict(event="mic", epoch=epoch, status="listening"))
            run = rt.pet.run_brain_turn

            async def observe(*args, **kwargs):
                result = await run(*args, **kwargs)
                decisions.extend(result.tool_results)
                return result

            rt.pet.run_brain_turn = observe
            await feed(1)
            first = await response()
            generation = rt.pet.turn_states[rid].generation
            await feed(2)
            if stopped or rt.pet.turn_states[rid].generation != generation:
                raise RuntimeError("Listener acknowledgment interrupted Pip")
            decisions.clear()
            await feed(3)
            if stopped != [first["id"]]:
                raise RuntimeError("Correction did not stop the original clip exactly once")
            second = await response()
            # A file sink never confirms that an acoustic sample was heard.
            await voice.event(dict(event="ended", id=second["id"], played=False))
            await voice.turn
            if not rt.pet.states[rid].enabled:
                raise RuntimeError("Pet was already stopped")
            await feed(4)
            confirmed = rt.conversation.speaker.last_playback_confirmed_for(rid)
            if rt.pet.states[rid].enabled or confirmed:
                raise RuntimeError("STOP or playback state was incorrect")
    grounded = any(
        d["name"] == "look" and d["ok"] and d["data"].get("visible_matches") == ["red key"]
        for d in decisions
    )
    return [first, second], grounded


def main():
    helper = build_helper()
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        settings = load_settings(
            Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
            overrides={
                "memory_dir": folder / "memory", "trials_file": folder / "trials.csv",
                "virtual_world": "mujoco",
            },
        )
        if settings.mode != "simulation" or not settings.virtual_interactive:
            raise RuntimeError("Expected the interactive virtual pet")
        if not all(map(is_local_endpoint, (settings.model_endpoint.url, settings.kokoro_url))):
            raise RuntimeError("Only local endpoints are supported")
        inputs = []
        for index, phrase in enumerate(PROMPTS):
            path = folder / f"in-{index}.aiff"
            subprocess.run(["/usr/bin/say", "-o", path, phrase], check=True, timeout=20)
            inputs.append(path)
        events = transcribe(helper, inputs)
        words = [e["text"] for e in events if e["event"] == "words"]
        for text, expected in zip(words, PROMPTS, strict=True):
            if text.casefold().strip(".!? ") != expected.casefold().strip(".!? "):
                raise RuntimeError(f"Recognized {text!r} instead of {expected!r}")
        clips, grounded = asyncio.run(replay(events, settings))
        outputs = []
        for i, clip in enumerate(clips):
            output = folder / f"out-{i}.wav"
            with wave.open(str(output), "wb") as stream:
                stream.setparams((1, 2, clip["rate"], 0, "NONE", ""))
                stream.writeframes(base64.b64decode(clip["pcm"], validate=True))
            outputs.append(output)
        replies = transcribe(helper, outputs)
        print(json.dumps({
            "synthetic_input": words,
            "decoded_output": [e["text"] for e in replies if e["event"] == "words"],
            "red_key_grounded": grounded, "physical_playback": False,
        }))
        if not grounded:
            raise SystemExit("The corrected reply had no successful red-key look receipt")


if __name__ == "__main__":
    main()
