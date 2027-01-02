"""Current authenticated signal, optional observation, and directed continuation."""

import asyncio
import base64
import json
import threading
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
from desk_robot.config import RobotConfig, Settings, load_settings
from desk_robot.mac_voice import MacVoice
from desk_robot.proactive_brain import TargetReference, TurnState
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedHead, SimulatedScene, SimulationVision
from desk_robot.speech_adapters import KokoroHeadSpeaker, OllamaChat
from test_phase3_voice_and_initiative import _signed_voice_headers
from test_phase7_virtual_sessions import _csrf_from_ui, _make_settings, _open_app, _set_env_tokens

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
        "stop_lookup",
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
            assert context.get("active_target") is None and not result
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
        if lane == "stop_lookup":
            returned = asyncio.Event()
            build = rt.pet._build_active_tool_registry

            def gated_build(*args, **kwargs):
                registry = build(*args, **kwargs)
                look_handler = registry._handlers["look"]

                async def late_look(call, turn):
                    data = await look_handler(call, turn)
                    if turn.source_event_id == "pending-correction":
                        assert data["visible_matches"] == ["red key"]
                        held.set()
                        while not release.is_set():
                            try:
                                await release.wait()
                            except asyncio.CancelledError:
                                continue  # The observation already completed.
                        returned.set()
                    return data

                registry._handlers["look"] = late_look
                return registry

            monkeypatch.setattr(rt.pet, "_build_active_tool_registry", gated_build)
        rt.conversation.chat.client = rt.conversation.speaker.client = provider
        speaker = rt.conversation.speaker
        voice = MacVoice(rt, sink)
        voice.attach()
        epoch = rt.virtual_media.status(RID)["mic_epoch"]
        await voice.event({"event": "mic", "status": "listening", "epoch": epoch})
        old = fresh = duplicate = None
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
            correction = {
                "text": "Not the red block. Red keys instead.",
                "event_id": "pending-correction",
            }
            old = asyncio.create_task(operator.post(API + "/turn", json=correction))
            await asyncio.wait_for(held.wait(), 3)
            assert ts.pending_target == "red keys" and ts.active_target == "red block"
            before = ts.generation
            if lane == "stop_lookup":
                # Join the original while its captured pixels are still held. A retry
                # after settlement alone would exercise only the completed cache.
                owner = rt.pet._turn_replies[RID].pending["pending-correction"]
                duplicate = asyncio.create_task(operator.post(API + "/turn", json=correction))
                await until(lambda: owner.waiter_count == 1 or duplicate.done())
                assert not duplicate.done() and ts.generation == before
                page = (await operator.get("/ui")).raise_for_status().text
                headers = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui(page)}
                stopped = await asyncio.wait_for(
                    operator.post(f"/ui/api/pet/{RID}/stop", headers=headers), 3,
                )
                stopped.raise_for_status()
                assert not returned.is_set() and ts.generation > before
                assert ts.pending_target is None
                release.set()
                await asyncio.wait_for(returned.wait(), 3)
                origin = (await asyncio.wait_for(old, 3)).raise_for_status().json()
                assert origin["action"] == "silence" and not origin["text"]
                assert not origin["tool_results"]
                joined = (await asyncio.wait_for(duplicate, 3)).raise_for_status().json()
                retry = await operator.post(API + "/turn", json=correction)
                for replay in (joined, retry.raise_for_status().json()):
                    assert replay["event_id"] == origin["event_id"] == "pending-correction"
                    assert replay["action"] == "silence" and not replay["text"]
                    assert not replay["tool_results"] and not replay["tool_calls"]
                assert [has for _, t, _, has in model_rounds if "Red keys instead" in t] == [False]
                assert ts.pending_target is None and ts.active_target != "red keys"
                new_topic = await operator.post(API + "/turn", json={
                    "text": "Change topic to the blue mug.", "event_id": "fresh-after-stop",
                })
                assert new_topic.raise_for_status().json()["active_target"] == "blue mug"
                assert ts.active_target == "blue mug" and plays.empty() and not spoken_requests
                assert not rt.coordinator.has_motion_authority(RID)
                return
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
            for task in (old, fresh, duplicate):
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


async def test_actual_native_final_target_continues_while_old_diagnostic_owned(
    tmp_path,
    monkeypatch,
):
    UI = f"/ui/api/pet/{RID}"
    A = "terminal-visual-earlier-tool-target"
    B = "terminal-visual-next-ellipse"
    PROMPT_A = "Check the blue keys first, then focus on the red keys."
    PROMPT_B = "Do you see them?"
    X, Y = "blue keys", "red keys"
    ANSWER_A = "Blue keys are visible. Let's focus on the red keys next."
    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    pcm = b"\x10\x00" * 320
    wav = BytesIO()
    with wave.open(wav, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(pcm)
    clips = asyncio.Queue()
    trace = []
    synth_inputs = []
    enters, release, returns = threading.Event(), threading.Event(), threading.Event()
    owner = threading.get_ident()

    def service(request):
        data = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            synth_inputs.append(data["input"])
            return httpx.Response(200, content=wav.getvalue())
        assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
        context = json.loads(
            next(row["content"] for row in reversed(data["messages"]) if row["role"] == "user")
        )
        prompt = context["text"]
        reads = context.get("tool_results", ())
        wire_tool = data["messages"][-1]["role"] == "tool"
        trace.append((prompt, context.get("active_target"), reads))
        if not wire_tool and not reads:
            target = X if prompt == PROMPT_A else None
            arguments = {"focus": target} if target else {}
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps({"action": "tool", "active_target": target}),
                        "tool_calls": [
                            {
                                "id": "visible-target",
                                "function": {
                                    "name": "look",
                                    "arguments": arguments,
                                },
                            }
                        ],
                    }
                },
            )
        if prompt == PROMPT_A:
            assert wire_tool
            decision = {"action": "speak", "text": ANSWER_A, "active_target": Y}
        else:
            assert prompt == PROMPT_B and wire_tool
            decision = {"action": "speak", "text": "I do not see the red keys.", "active_target": Y}
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    def send(command):
        if command["op"] == "play":
            clips.put_nowait(command)

    async with (
        _open_app(app) as (rt, user),
        httpx.AsyncClient(
            transport=httpx.MockTransport(service),
            trust_env=False,
        ) as provider,
    ):
        headers = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await user.get("/ui")).text)}
        rt.conversation.chat.client = rt.conversation.speaker.client = provider
        voice = MacVoice(rt, send)
        voice.attach()
        await voice.event(
            {
                "event": "mic",
                "status": "listening",
                "epoch": rt.virtual_media.status(RID)["mic_epoch"],
            }
        )
        memory = rt.memory
        record = memory.record_outcome

        def held(*args, **kwargs):
            if kwargs.get("event_id") != A:
                return record(*args, **kwargs)
            assert threading.get_ident() != owner
            enters.set()
            try:
                assert release.wait(4)
                return record(*args, **kwargs)
            finally:
                returns.set()

        monkeypatch.setattr(memory, "record_outcome", held)

        async def post(path, payload):
            response = await user.post(UI + path, headers=headers, json=payload)
            assert response.is_success, (response.text, trace, synth_inputs)
            return response.raise_for_status().json()

        async def turn(event, prompt):
            return await post("/turn", {"event_id": event, "text": prompt})

        async def ack():
            clip = await asyncio.wait_for(clips.get(), 3)
            assert base64.b64decode(clip["pcm"]) == pcm
            receipt = rt.conversation.speaker.last_playback_receipt_for(RID)
            await voice.event({"event": "ended", "id": clip["id"], "played": True})
            return receipt.utterance_id

        a_task = b_task = None
        watchdog = threading.Timer(4.5, release.set)
        try:
            started = await user.post(
                f"/v1/pet/{RID}/start", headers={"Authorization": "Bearer " + "o" * 40}
            )
            started.raise_for_status()
            await post("/desk/action", {"action": "reset", "scene": "red_tape_blue_keys"})
            watchdog.start()
            a_task = asyncio.create_task(turn(A, PROMPT_A))
            first_utt = await ack()
            assert await asyncio.to_thread(enters.wait, 2)
            assert (
                rt.conversation.speaker.last_playback_confirmed_for(
                    RID,
                    utterance_id=first_utt,
                )
                and not a_task.done()
            )
            b_task = asyncio.create_task(turn(B, PROMPT_B))
            second_utt = await ack()
            assert second_utt != first_utt
            b = await asyncio.wait_for(b_task, 2)
            assert not returns.is_set()
            release.set()
            old = await asyncio.wait_for(a_task, 2)
            b_contexts = [item for item in trace if item[0] == PROMPT_B]
            assert len(b_contexts) == 2
            assert b_contexts[0][1] == Y, b_contexts
            (receipt,) = b["tool_results"]
            assert receipt["data"]["target"] == Y and receipt["data"]["detected"] is False
            assert b["active_target"] == Y and b["action"] == "speak"
            assert old["action"] == "silence" and not old["text"] and not old["tool_results"]
            assert rt.pet.turn_states[RID].active_target == Y
            assert synth_inputs[0] == ANSWER_A and len(synth_inputs) == 2
            assert not rt.coordinator.has_motion_authority(RID)
        finally:
            watchdog.cancel()
            release.set()
            for task in (a_task, b_task):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(task for task in (a_task, b_task) if task is not None), return_exceptions=True
            )
            await voice.close()
            await rt.memory_admission.drain()


@pytest.mark.parametrize(
    "variant",
    [
        "parked-then-signed", "none-then-signed", "parked-then-typed",
        "parked-then-signed-forget", "signed-restore-after-tool", "signed-followup",
        "signed-unrelated", "typed-unrelated",
    ],
)
async def test_pending_prior_correction_cannot_outrank_accepted_current_final_target(
    tmp_path, monkeypatch, variant
):
    DEVICE = "dev-01"
    URL = f"/v1/pet/{RID}"
    A = "older-parked-target-event"
    B = "signed-new-final-target-event"
    C = "fresh-ellipse-during-terminal"
    X, Y = "earlier cerulean notebook", "new crimson mug"
    PA, PB, PC = (
        "Save a note about the cerulean notebook.",
        "New independent topic: the crimson mug.",
        "What about it?",
    )
    unrelated = variant in {"signed-unrelated", "typed-unrelated"}
    implicit_target = unrelated or variant == "signed-followup"
    if implicit_target:
        X = "cerulean notebook"
        PA = "Actually, the cerulean notebook instead."
        PB = "Explain photosynthesis." if unrelated else "Where is it?"
    OP, TOOL, BRIDGE = "o" * 40, "t" * 40, "s" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", OP)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", TOOL)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", BRIDGE)
    monkeypatch.setenv("DESK_ROBOT_HEAD_01_TOKEN", "h" * 40)
    robot = RobotConfig(
        id=RID,
        name="Pip",
        device_id=DEVICE,
        head_url="http://127.0.0.1:8080",
        token_env="DESK_ROBOT_HEAD_01_TOKEN",
        motion_enabled=False,
    )
    settings = Settings(
        mode="hardware",
        virtual_interactive=False,
        pet_autostart_enabled=False,
        voice_vision_tools_enabled=True,
        voice_memory_tools_enabled=True,
        voice_transcript_memory_enabled=False,
        vision_model="local-fixture",
        model_endpoint_url="http://127.0.0.1:11434",
        model_name="qwen3:8b",
        model_api_format="ollama",
        memory_dir=tmp_path / "memory",
        trials_file=tmp_path / "trials.csv",
        robots=[robot],
        pet_quiet_hours=None,
        room_station_enabled=False,
    )
    a_held = asyncio.Event()
    a_release = asyncio.Event()
    b_diag = threading.Event()
    b_release = threading.Event()
    traces = []
    polls = []
    diag_returns = threading.Event()
    main_thread = threading.get_ident()

    def reply(decision):
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async def provider(request):
        assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
        ctx = json.loads(
            next(
                m["content"]
                for m in reversed(json.loads(request.content)["messages"])
                if m["role"] == "user"
            )
        )
        prompt = ctx["text"]
        traces.append(ctx)
        if prompt == "Remember the green notebook.":
            return reply({"action": "silence", "active_target": "green notebook"})
        if prompt == PA:
            if not ctx.get("tool_results"):
                return reply(
                    {
                        "action": "tool",
                        "active_target": X,
                        "tool_calls": [
                            {
                                "id": "save-actual-note",
                                "name": "idea",
                                "arguments": {
                                    "op": "save",
                                    "summary": "Synthetic private notebook marker",
                                },
                            }
                        ],
                    }
                )
            (row,) = ctx["tool_results"]
            assert row["ok"] and row["data"]["saved"]
            a_held.set()
            await a_release.wait()
            return reply({"action": "silence", "active_target": X})
        if prompt == PB:
            if implicit_target:
                if not unrelated:
                    assert ctx["active_target"] == X
                return reply({"action": "silence"})
            if variant == "signed-restore-after-tool":
                if not ctx.get("tool_results"):
                    assert ctx["active_target"] == Y and ctx["ideas"]
                    return reply({
                        "action": "tool",
                        "active_target": "temporary focus",
                        "tool_calls": [{"name": "inspect", "arguments": {"target": "status"}}],
                    })
                assert ctx["active_target"] == "temporary focus"
            else:
                assert ctx["active_target"] == Y
            return reply({"action": "silence", "active_target": Y})
        assert prompt == PC
        if unrelated and not ctx.get("tool_results"):
            return reply({"action": "tool", "tool_calls": [
                {"name": "recall", "arguments": {"scope": "memory"}},
            ]})
        return reply({"action": "silence"})

    async def bridge_http(request):
        assert request.headers.get("Authorization") == "Bearer " + BRIDGE
        if request.url.path == "/events":
            polls.append(request.url.path)
            return httpx.Response(
                200,
                headers={"X-Desk-Robot-Bridge-Session": "inert-signed-target-current"},
                json={
                    "cursor": 0,
                    "reset": False,
                    "lost": False,
                    "events": [],
                    "active_human_robots": [],
                    "stale_human_robots": [],
                    "voice_turn_generations": {RID: 7},
                },
            )
        if request.url.path == "/interrupt":
            assert json.loads(request.content)["device_id"] == DEVICE
            return httpx.Response(
                200,
                json={
                    "device_id": DEVICE,
                    "interrupted": True,
                    "head_flush_requested": True,
                    "head_flush_acknowledged": True,
                    "head_queue_drained": True,
                    "queued_pcm_samples": 0,
                    "flush_generation": 1,
                },
            )
        pytest.fail(f"Unexpected external/device transport: {request.url.path}")

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as model,
        httpx.AsyncClient(transport=httpx.MockTransport(bridge_http), trust_env=False) as bridge,
    ):
        # Current actual hardware-profile Runtime uses its real signed voice
        # monitor and multimodal owner; inert head/speaker only, no physical
        # movement, camera capture, audio playback, or provider request.
        heads = {RID: SimulatedHead(RID)}
        speaker = KokoroHeadSpeaker(settings, bridge, require_head_drain_receipt=True, heads=heads)
        rt = Runtime(
            settings,
            heads=heads,
            chat=OllamaChat(settings, model),
            speaker=speaker,
            scene=SimulatedScene(),
            vision=SimulationVision(),
        )
        await rt.client.aclose()
        rt.client = bridge
        app = create_app(settings, runtime=rt)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False
            ) as user,
        ):
            await until(
                lambda: rt.pet.voice_monitor_ready and rt._voice_turn_generations == {RID: 7}
            )
            assert polls and rt.multimodal is not None and rt.voice_events.monitor_ready
            auth = {"Authorization": "Bearer " + OP}
            state = rt.pet.turn_states[RID]
            actual_record = rt.memory.record_outcome

            def hold_actual_terminal(rid, *a, **kwargs):
                if kwargs.get("event_id") != B:
                    return actual_record(rid, *a, **kwargs)
                assert threading.get_ident() != main_thread
                b_diag.set()
                assert b_release.wait(5)
                try:
                    return actual_record(rid, *a, **kwargs)
                finally:
                    diag_returns.set()

            monkeypatch.setattr(rt.memory, "record_outcome", hold_actual_terminal)
            a = b = None
            try:
                if implicit_target:
                    (await user.post(URL + "/turn", headers=auth, json={
                        "event_id": "older-topic", "text": "Remember the green notebook.",
                    })).raise_for_status()
                if variant != "none-then-signed":
                    a = asyncio.create_task(
                        user.post(URL + "/turn", headers=auth, json={"event_id": A, "text": PA})
                    )
                    await asyncio.wait_for(a_held.wait(), 4)
                    old_gen = state.generation
                    assert state.pending_target == X
                    assert state.pending_target_reference.source_event_id == A
                    (await user.post(URL + "/interrupt", headers=auth)).raise_for_status()
                    assert state.generation > old_gen and state.pending_target == X
                    a_release.set()
                    interrupted = (await asyncio.wait_for(a, 4)).raise_for_status().json()
                    assert interrupted["action"] == "silence" and not interrupted["text"]
                    assert (
                        state.pending_target == X
                        and state.pending_target_reference.source_event_id == A
                    )
                    assert rt.memory.list_active_ideas(RID)[0].source_event_id == A
                payload = {"event_id": B, "text": PB}
                if implicit_target:
                    assert state.active_target == "green notebook"
                else:
                    payload["active_target"] = Y
                body = json.dumps(payload, separators=(",", ":")).encode()
                if variant in {"parked-then-typed", "typed-unrelated"}:
                    b = asyncio.create_task(
                        user.post(URL + "/turn", headers=auth, json=json.loads(body))
                    )
                else:
                    signed = _signed_voice_headers(
                        RID,
                        DEVICE,
                        7,
                        body,
                        tool_token=TOOL,
                        speech_token=BRIDGE,
                        bridge_session_id=rt.voice_events.bridge_session_id,
                        receipt_id="b9" * 16,
                    )
                    b = asyncio.create_task(
                        user.post(URL + "/voice-turn", headers=signed, content=body)
                    )
                await until(lambda: b_diag.is_set() or b.done())
                if b.done():
                    result = await b
                    pytest.fail(
                        f"B ended before held diagnostic: {result.status_code} {result.text}; "
                        f"traces={traces}"
                    )
                assert not b.done() and not diag_returns.is_set()
                if unrelated:
                    b_release.set()
                    response = (await asyncio.wait_for(b, 3)).raise_for_status().json()
                    prompt = next(ctx for ctx in traces if ctx["text"] == PB)
                    from unittest.mock import AsyncMock

                    from desk_robot import pet_brain

                    settled = state.active_target_reference
                    recall = AsyncMock(wraps=pet_brain.proactive_memory_recall_receipt)
                    monkeypatch.setattr(pet_brain, "proactive_memory_recall_receipt", recall)
                    followup = await user.post(URL + "/turn", headers=auth, json={
                        "event_id": C, "text": PC,
                    })
                    result = followup.raise_for_status().json()
                    row, = result["tool_results"]
                    assert row["name"] == "recall" and row["ok"]
                    assert row["data"]["scope"] == "memory"
                    assert rt.memory.list_active_ideas(RID)[0].source_event_id == A
                    recall.assert_awaited_once()
                    query = recall.await_args.kwargs["query_hint"]
                    assert query not in {"green notebook", X}, query
                    assert settled is None and result["active_target"] is None
                    assert prompt.get("active_target") is None
                    assert response["active_target"] is None
                    assert state.active_target_reference is None
                    return
                expected, source = (X, A) if implicit_target else (Y, B)
                assert state.active_target == expected
                assert state.active_target_reference.source_event_id == source
                if variant == "parked-then-signed-forget":
                    forgotten = (
                        (await user.post(URL + "/forget", headers=auth, json={"event_ids": [A]}))
                        .raise_for_status()
                        .json()
                    )
                    assert forgotten["ideas_deleted"] == 1
                    assert (
                        state.active_target == Y
                        and state.active_target_reference.source_event_id == B
                    )
                    assert state.pending_target is None
                c = (
                    (await user.post(URL + "/turn", headers=auth, json={"event_id": C, "text": PC}))
                    .raise_for_status()
                    .json()
                )
                assert not diag_returns.is_set() and not b.done()
                cctx = next(ctx for ctx in traces if ctx["text"] == PC)
                b_release.set()
                old = await asyncio.wait_for(b, 3)
                # Signed old origin may be 200 textless or 409 due old
                # generation/session; neither can replace newer admitted C.
                assert old.status_code in (200, 409)
                if old.status_code == 200:
                    assert not old.json().get("text")
                assert not rt.coordinator.has_motion_authority(RID)
                assert cctx.get("active_target") == c["active_target"] == expected
                assert state.active_target == expected
            finally:
                a_release.set()
                b_release.set()
                for task in (a, b):
                    if task is not None and not task.done():
                        task.cancel()
                await asyncio.gather(
                    *(task for task in (a, b) if task is not None), return_exceptions=True
                )
                await rt.memory_admission.drain()
