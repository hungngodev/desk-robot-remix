"""Current authenticated signal, optional observation, and directed continuation."""

import asyncio
import base64
import json
import wave
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.brain_arbiter import (
    PRIORITY_HUMAN_SPEECH,
    PRIORITY_INITIATIVE,
    PRIORITY_TOOL_REPLY,
)
from desk_robot.config import load_settings
from desk_robot.mac_voice import MacVoice
from desk_robot.proactive_brain import TargetReference, TurnState

RID = "robot-01"
API = f"/v1/pet/{RID}"
CUE = "Operator reports one whistle by the lamp."
SECOND_CUE = "Operator reports one clap by the window."
FOLLOWUP = "Where is it?"
PCM = b"\x01\x30" * 320


async def until(predicate, timeout=3):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize(
    "lane",
    [
        "immediate_typed",
        "signal_optional_typed",
        "signal_optional_voice",
        "repeat_optional_voice",
        "vad_held_voice",
        "stop",
        "new_topic",
    ],
)
async def test_accepted_pending_correction_survives_optional_observation(
    tmp_path, tokens, monkeypatch, lane
):
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "pet_quiet_hours": None,
            "trials_file": tmp_path / "trials.csv",
        },
    )
    cfg.pet_autostart_enabled = False
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    app = create_app(cfg)
    held = asyncio.Event()
    release = asyncio.Event()
    model_rounds = []
    seen = []
    follow_targets = []
    follow_look = []
    spoken_requests = []
    commands = []
    plays = asyncio.Queue()
    wav = BytesIO()
    with wave.open(wav, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(PCM)

    def decision(value):
        return httpx.Response(200, json={"message": {"content": json.dumps(value)}})

    def look(call_id, focus=None):
        args = {} if focus is None else {"focus": focus}
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": "",
                    "tool_calls": [
                        {"id": call_id, "function": {"name": "look", "arguments": args}}
                    ],
                }
            },
        )

    async def service(request):
        payload = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            spoken_requests.append(payload["input"])
            return httpx.Response(200, content=wav.getvalue())
        assert request.url.path == "/api/chat"
        messages = payload["messages"]
        context = json.loads(next(m["content"] for m in reversed(messages) if m["role"] == "user"))
        result = [m for m in messages if m["role"] == "tool"]
        text = context["text"]
        model_rounds.append((context["role"], text, context.get("active_target"), bool(result)))
        if context["role"] == "observation":
            assert CUE in text or SECOND_CUE in text
            seen.append(context.get("active_target"))
            return decision({"action": "silence"})
        if "Previous answer" in text:
            return decision({"action": "silence", "active_target": "red block"})
        if "Red keys instead" in text:
            if not result:
                return look("old-correction", "red keys")
            assert result[0]["content"].startswith("red key.")
            held.set()
            await release.wait()
            return decision(
                {
                    "action": "speak",
                    "text": "Old answer: a red key is visible.",
                    "active_target": "red keys",
                }
            )
        if "blue mug" in text:
            return decision({"action": "silence", "active_target": "blue mug"})
        assert text == FOLLOWUP, text
        if not result:
            follow_targets.append(context.get("active_target"))
            return look("fresh-implicit")
        follow_look.extend(m["content"] for m in result)
        if any(m["content"].startswith("red key.") for m in result):
            return decision({"action": "speak", "text": "A red key is visible."})
        return decision({"action": "speak", "text": "Which object should I check?"})

    def sink(cmd):
        commands.append(cmd)
        if cmd["op"] == "play":
            plays.put_nowait(cmd)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(service), trust_env=False) as provider,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            trust_env=False,
            headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
        ) as operator,
    ):
        rt = app.state.runtime
        ts = rt.pet.turn_states[RID]
        rt.conversation.chat.client = rt.conversation.speaker.client = provider
        speaker = rt.conversation.speaker
        voice = MacVoice(rt, sink)
        voice.attach()
        epoch = rt.virtual_media.status(RID)["mic_epoch"]
        await voice.event({"event": "mic", "status": "listening", "epoch": epoch})
        old = fresh = None
        try:
            (await operator.post(API + "/start")).raise_for_status()
            await until(lambda: rt.pet.states[RID].last_safety_ready is True)
            prior = (
                (
                    await operator.post(
                        API + "/turn",
                        json={
                            "text": "Previous answer, about a red block.",
                            "event_id": "prior-target",
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
            assert prior["active_target"] == "red block" and ts.active_target == "red block"
            old = asyncio.create_task(
                operator.post(
                    API + "/turn",
                    json={
                        "text": "Not the red block. Red keys instead.",
                        "event_id": "pending-correction",
                    },
                )
            )
            await asyncio.wait_for(held.wait(), 3)
            assert ts.pending_target == "red keys" and ts.active_target == "red block"
            before = ts.generation
            signal = (
                (
                    await operator.post(
                        API + "/media/audio",
                        json={
                            "format": "pcm16",
                            "sample_rate": 16000,
                            "channels": 1,
                            "data_base64": base64.b64encode(PCM).decode(),
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
            assert signal["speech_detected"] and ts.generation > before
            assert ts._active_turn_priority is None and ts.pending_target == "red keys"
            signal_generation = ts.generation
            release.set()
            assert (await asyncio.wait_for(old, 3)).raise_for_status().json()["text"] == ""
            assert not plays.qsize() and not spoken_requests and ts.pending_target == "red keys"
            if lane == "stop":
                page = (await operator.get("/ui")).raise_for_status().text
                csrf = page.split('name="desk-robot-csrf" content="')[1].split('"')[0]
                (
                    await operator.post(
                        f"/ui/api/pet/{RID}/stop", headers={"X-Desk-Robot-UI-CSRF": csrf}, json={}
                    )
                ).raise_for_status()
                assert ts.pending_target is None
                assert not plays.qsize() and not spoken_requests
                return
            if lane == "new_topic":
                accepted = (
                    (
                        await operator.post(
                            API + "/turn",
                            json={"text": "Change topic to the blue mug.", "event_id": "new-topic"},
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                assert accepted["active_target"] == "blue mug" and ts.active_target == "blue mug"
                assert ts.pending_target is None
                assert not plays.qsize() and not spoken_requests
                return
            if lane == "vad_held_voice":
                await voice.event({"event": "onset", "phrase": 1, "epoch": epoch})
                assert voice.pending and ts._active_turn_priority == PRIORITY_HUMAN_SPEECH
                assert ts.pending_target == "red keys"
            if lane != "immediate_typed":
                (
                    await operator.post(
                        API + "/sound-event", json={"kind": "whistle", "description": CUE}
                    )
                ).raise_for_status()
                if lane == "vad_held_voice":
                    await until(lambda: rt.pet.states[RID].last_initiative_suppression is not None)
                    assert not seen and ts.pending_target == "red keys"
                else:
                    await until(lambda: bool(seen))
                    optional = rt.pet._speech_tasks.get(RID)
                    if optional is not None:
                        await asyncio.wait_for(optional, 3)
                    assert ts.generation > signal_generation and ts.priority == PRIORITY_INITIATIVE
                    if lane == "repeat_optional_voice":
                        optional_gen = ts.generation
                        (
                            await operator.post(
                                API + "/sound-event",
                                json={"kind": "sound_clap", "description": SECOND_CUE},
                            )
                        ).raise_for_status()
                        await until(lambda: len(seen) == 2)
                        another = rt.pet._speech_tasks.get(RID)
                        if another is not None:
                            await asyncio.wait_for(another, 3)
                        assert ts.generation > optional_gen and ts.priority == PRIORITY_INITIATIVE
                    assert set(seen) <= {None, "red block"}
            pending_after_optional = ts.pending_target
            if lane.endswith("_voice"):
                if lane != "vad_held_voice":
                    await voice.event({"event": "onset", "phrase": 1, "epoch": epoch})
                await voice.event({"event": "words", "phrase": 1, "epoch": epoch, "text": FOLLOWUP})
                assert voice.turn
                fresh = voice.turn
            else:
                fresh = asyncio.create_task(
                    operator.post(API + "/turn", json={"text": FOLLOWUP, "event_id": "followup"})
                )
            clip = await asyncio.wait_for(plays.get(), 3)
            assert base64.b64decode(clip["pcm"]) == PCM
            await voice.event({"event": "ended", "id": clip["id"], "played": True})
            result = await asyncio.wait_for(fresh, 3)
            if not lane.endswith("_voice"):
                assert result.raise_for_status().json()["text"] == spoken_requests[-1]
            # The new model saw the real prior candidate, not a seeded target
            # in the request. The detector must see the actual rendered key.
            assert follow_targets == ["red keys"], (
                lane,
                pending_after_optional,
                seen,
                model_rounds,
                follow_look,
                spoken_requests,
            )
            assert pending_after_optional == "red keys" and ts.pending_target is None
            assert len(follow_look) == 1 and follow_look[0].startswith("red key.")
            assert spoken_requests == ["A red key is visible."]
            assert speaker.last_playback_confirmed_for(RID)
            assert not rt.coordinator.has_motion_authority(RID)
        finally:
            release.set()
            for task in (old, fresh):
                if task and not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            await voice.close()


def test_optional_finish_is_idempotent_and_old_finish_cannot_retire_human_pending_target():
    # The actual path above exercises one generation superseding another.
    # Repeated completions of that generation cannot spend a human correction.
    state = TurnState()
    human = state.on_human_speech_onset()
    state.set_pending_target(human.value, TargetReference("red keys", "fixture-target"))
    state.interrupt_for_human()
    optional = state.try_advance(priority=PRIORITY_INITIATIVE)
    assert optional is not None
    assert state.pending_target == "red keys"
    state.finish(human.value)
    state.finish(optional.value)
    state.finish(optional.value)
    assert state.pending_target == "red keys"
    # Existing P2 and explicit STOP still retire the pending target.
    tool = state.try_advance(priority=PRIORITY_TOOL_REPLY)
    assert tool is not None and state.pending_target is None
    state.finish(tool.value)
