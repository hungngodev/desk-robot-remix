"""Actual directed target lineage through interruptions, optional work, and forgetting."""

import asyncio
import base64
import json
import wave
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.brain_arbiter import PRIORITY_INITIATIVE
from desk_robot.config import RobotConfig, load_settings
from desk_robot.mac_voice import MacVoice

RID = "robot-01"
PEER = "robot-02"
A = "source-target-a"
B = "source-target-b"
MARKER = "Cerulean memory motif 917"
OTHER = "Independent crimson motif"
OLD = "Start a new project from that idea."
ELLIPSE = "What about it?"
FOLLOWUP = "Where is it?"
EXPLICIT = "Use the named target now."
NEWER = "Change topic to the crimson motif."
CUE = "Operator reports one whistle by the lamp."


async def until(predicate):
    async with asyncio.timeout(4):
        while not predicate():
            await asyncio.sleep(0.01)


def reply(action="silence", *, text="", target=None, tool=None):
    decision = {"action": action, "text": text, "active_target": target}
    if tool is not None:
        decision["tool_calls"] = [tool]
    return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})


def context(request):
    assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
    messages = json.loads(request.content)["messages"]
    return json.loads(next(m["content"] for m in reversed(messages) if m["role"] == "user"))


def project(title, summary):
    return {"name": "idea", "arguments": {
        "op": "promote_project", "title": title, "summary": summary,
    }}


@asynccontextmanager
async def local_session(tmp_path, tokens, monkeypatch, provider, *, two_pets=False, camera=False):
    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={"memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
                   "pet_quiet_hours": None},
    )
    settings.pet_autostart_enabled = False
    settings.camera_enabled = camera
    if two_pets:
        settings.robots.append(RobotConfig(
            id=PEER, name="Mochi", persona="A calm second pet.",
            token_env="DESK_ROBOT_HEAD_02_TOKEN", voice="am_adam",
        ))
    monkeypatch.delenv(settings.speech_bridge_token_env, raising=False)
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as local,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
            headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
        ) as client,
    ):
        runtime = app.state.runtime
        runtime.conversation.chat.client = runtime.conversation.speaker.client = local
        yield runtime, client


async def ask(client, event, text, *, robot=RID, target=None):
    payload = {"event_id": event, "text": text}
    if target is not None:
        payload["active_target"] = target
    response = await client.post(f"/v1/pet/{robot}/turn", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


async def forget_source(client, event=A):
    response = await client.post(f"/v1/pet/{RID}/forget", json={"event_ids": [event]})
    assert response.status_code == 200, response.text
    assert response.json()["projects_deleted"] == (1 if event == A else 0)


@pytest.mark.parametrize("case", [
    "pending_signal", "pending_p3", "inherit_none", "inherit_echo", "newer_explicit",
    "newer_model", "explicit_same", "pending_inherited", "inherited_prior_write",
    "forget_inheriting_b", "forget_explicit_b",
])
async def test_exact_forget_retires_target_origin_not_independent_context(
    tmp_path, tokens, monkeypatch, case,
):
    held, release, optional = asyncio.Event(), asyncio.Event(), asyncio.Event()
    seen = []
    independent_prompt = "Start an independent notebook."
    independent_title = "Independent notebook"
    write_prompt = "What about it? Update the independent notebook too."

    async def provider(request):
        ctx = context(request)
        seen.append(ctx)
        prompt = ctx["text"]
        if ctx["role"] == "observation":
            assert CUE in prompt
            optional.set()
            return reply()
        if ctx["robot_id"] == PEER:
            return reply(target="Peer motif")
        if prompt == independent_prompt:
            if not ctx.get("tool_results"):
                return reply("tool", tool=project(independent_title, "Initial notes"))
            return reply()
        if prompt == OLD:
            if not ctx.get("tool_results"):
                return reply("tool", target=MARKER, tool=project("Private experiment", MARKER))
            if case in {"pending_signal", "pending_p3"}:
                held.set()
                await asyncio.wait_for(release.wait(), 4)
            return reply(target=MARKER)
        if prompt in {ELLIPSE, EXPLICIT, write_prompt}:
            assert ctx.get("active_target") == MARKER
            if prompt == write_prompt and not ctx.get("tool_results"):
                current = next(p for p in ctx["active_projects"] if p["title"] == independent_title)
                return reply("tool", tool={"name": "idea", "arguments": {
                    "op": "update_project", "project_id": current["id"],
                    "expected_revision": current["revision"], "summary": "Verified new notes",
                }})
            held.set()
            await asyncio.wait_for(release.wait(), 4)
            if prompt == write_prompt:
                # The old target must not authorize a new successor tool.
                return reply("tool", tool={"name": "idea", "arguments": {
                    "op": "save", "summary": MARKER,
                }})
            return reply(target=MARKER if case in {"inherit_echo", "pending_inherited"} else None)
        if prompt == NEWER:
            return reply(target=OTHER if case == "newer_model" else None)
        assert prompt == FOLLOWUP
        return reply()

    async with local_session(
        tmp_path, tokens, monkeypatch, provider, two_pets=True,
    ) as (rt, client):
        state = rt.pet.turn_states[RID]
        peer = await ask(client, A, OLD, robot=PEER)
        assert peer["active_target"] == "Peer motif"
        pending = duplicate = None
        explicit = MARKER if case in {"explicit_same", "forget_explicit_b"} else None
        requested_b = EXPLICIT if explicit else (
            write_prompt if case == "inherited_prior_write" else ELLIPSE
        )
        forgotten = B if case in {"forget_inheriting_b", "forget_explicit_b"} else A
        try:
            if case == "inherited_prior_write":
                await ask(client, "independent-notebook", independent_prompt)
            if case == "pending_p3":
                (await client.post(f"/v1/pet/{RID}/start")).raise_for_status()
                await until(lambda: rt.pet.states[RID].last_safety_ready is True)
            if case in {"pending_signal", "pending_p3"}:
                pending = asyncio.create_task(ask(client, A, OLD))
                await asyncio.wait_for(held.wait(), 4)
                assert state.pending_target == MARKER
                old_generation = state.generation
                (await client.post(f"/v1/pet/{RID}/interrupt")).raise_for_status()
                assert state.generation > old_generation and state.pending_target == MARKER
                release.set()
                assert not (await asyncio.wait_for(pending, 4))["text"]
                if case == "pending_p3":
                    before = state.generation
                    (await client.post(f"/v1/pet/{RID}/sound-event", json={
                        "kind": "whistle", "description": CUE,
                    })).raise_for_status()
                    await asyncio.wait_for(optional.wait(), 4)
                    task = rt.pet._speech_tasks.get(RID)
                    if task is not None:
                        await asyncio.wait_for(task, 4)
                    assert state.generation > before and state.priority == PRIORITY_INITIATIVE
                    assert state.pending_target == MARKER
            else:
                original = await ask(client, A, OLD)
                assert original["active_target"] == state.active_target == MARKER
                if case in {"newer_explicit", "newer_model"}:
                    result = await ask(
                        client, B, NEWER, target=OTHER if case == "newer_explicit" else None,
                    )
                    assert result["active_target"] == OTHER
                else:
                    pending = asyncio.create_task(ask(client, B, requested_b, target=explicit))
                    await asyncio.wait_for(held.wait(), 4)
                    duplicate = asyncio.create_task(ask(client, B, requested_b, target=explicit))
                    await until(lambda: rt.pet._turn_replies[RID].pending[B].waiter_count == 1)
                    if case not in {"pending_inherited", "inherited_prior_write"}:
                        release.set()
                        origin, joined = await asyncio.gather(pending, duplicate)
                        assert origin["active_target"] == state.active_target == MARKER
                        assert joined["active_target"] == (MARKER if explicit else None)
            await forget_source(client, forgotten)
            if case in {"pending_inherited", "inherited_prior_write"}:
                release.set()
                origin, joined = await asyncio.gather(pending, duplicate)
                assert origin["active_target"] is None and joined["active_target"] is None
                assert not origin["text"] and not origin["tool_results"]
            if case not in {"pending_signal", "pending_p3", "newer_explicit", "newer_model"}:
                count = len(seen)
                replay = await ask(client, B, requested_b, target=explicit)
                assert len(seen) == count
                assert replay["active_target"] == (MARKER if explicit and forgotten == A else None)
            outcomes = (await client.get(f"/v1/pet/{RID}/outcomes")).raise_for_status()
            rows = outcomes.json()["outcomes"]
            if case == "explicit_same":
                assert any(row["event_id"] == B and MARKER in row["cue"] for row in rows)
            else:
                assert all(MARKER not in row["cue"] for row in rows), rows
            remaining = rt.memory.list_projects(RID)
            if case == "inherited_prior_write":
                retained, = remaining
                assert retained.title == independent_title
                assert retained.summary == "Verified new notes"
                assert retained.revision == 2
            elif forgotten == B:
                retained, = remaining
                assert retained.summary == MARKER
            else:
                assert not remaining
            if case == "inherited_prior_write":
                assert not rt.memory.list_active_ideas(RID)
            receipt = await ask(client, "fresh-after-forget", FOLLOWUP)
            current = next(ctx for ctx in reversed(seen) if ctx["text"] == FOLLOWUP)
            expected = OTHER if case in {"newer_explicit", "newer_model"} else explicit
            if forgotten == B:
                expected = MARKER if case == "forget_inheriting_b" else None
            assert current.get("active_target") == receipt["active_target"] == expected
            assert rt.pet.turn_states[PEER].active_target == "Peer motif"
        finally:
            release.set()
            await asyncio.gather(*(task for task in (pending, duplicate) if task is not None),
                                 return_exceptions=True)


@pytest.mark.parametrize("variant", [
    "direct", "optional", "optional_new_target", "new_human_topic",
])
async def test_independent_optional_speech_preserves_human_goal(
    tmp_path, tokens, monkeypatch, variant,
):
    old, new, follow = "Focus on the red keys.", "New topic: the green mug.", "Where is it?"
    pcm = b"\x01\x30" * 320
    clip_queue = asyncio.Queue()
    optionals, follow_contexts, follow_receipts, synthesized = [], [], [], []
    wav = BytesIO()
    with wave.open(wav, "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", ""))
        output.writeframes(pcm)

    async def provider(request):
        payload = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            synthesized.append(payload["input"])
            return httpx.Response(200, content=wav.getvalue())
        ctx = context(request)
        if ctx["role"] == "observation":
            assert CUE in ctx["text"]
            optionals.append(ctx)
            return reply("speak", text="Thanks for the whistle.",
                         target="blue block" if variant == "optional_new_target" else None)
        if ctx["text"] == old:
            return reply(target="red keys")
        if ctx["text"] == new:
            return reply(target="green mug")
        assert ctx["text"] == follow
        tool = [m["content"] for m in payload["messages"] if m["role"] == "tool"]
        if not tool:
            follow_contexts.append(ctx)
            if ctx.get("active_target") is None:
                return reply("speak", text="Which object?")
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "id": "implicit-inspection", "function": {"name": "look", "arguments": {}},
            }]}})
        follow_receipts.extend(tool)
        return reply("speak", text="I checked that object.")

    def send(command):
        if command["op"] == "play":
            clip_queue.put_nowait(command)

    async with local_session(tmp_path, tokens, monkeypatch, provider, camera=True) as (rt, client):
        state = rt.pet.turn_states[RID]
        speaker = rt.conversation.speaker
        voice = MacVoice(rt, send)
        voice.attach()
        epoch = rt.virtual_media.status(RID)["mic_epoch"]
        await voice.event({"event": "mic", "status": "listening", "epoch": epoch})
        pending = None

        async def finish_clip():
            received = await asyncio.wait_for(clip_queue.get(), 4)
            assert base64.b64decode(received["pcm"]) == pcm
            receipt = speaker.last_playback_receipt_for(RID)
            assert not receipt.confirmed and speaker.playback_key(RID) == received["id"]
            await voice.event({"event": "ended", "id": received["id"], "played": True})
            return receipt

        try:
            (await client.post(f"/v1/pet/{RID}/start")).raise_for_status()
            await until(lambda: rt.pet.states[RID].last_safety_ready is True)
            original = await ask(client, "human-red-keys", old)
            assert original["active_target"] == state.active_target == "red keys"
            if variant != "direct":
                (await client.post(f"/v1/pet/{RID}/sound-event", json={
                    "kind": "whistle", "description": CUE,
                })).raise_for_status()
                await until(lambda: not clip_queue.empty())
                assert state.priority == PRIORITY_INITIATIVE
                task = rt.pet._speech_tasks[RID]
                receipt = await finish_clip()
                await asyncio.wait_for(task, 4)
                assert speaker.last_playback_confirmed_for(RID, utterance_id=receipt.utterance_id)
                assert synthesized == ["Thanks for the whistle."]
                assert len(optionals) == 1 and optionals[0].get("active_target") is None
                if variant != "new_human_topic":
                    assert state.active_target == "red keys"
            if variant == "new_human_topic":
                current = await ask(client, "human-green-mug", new)
                assert current["active_target"] == state.active_target == "green mug"
            pending = asyncio.create_task(ask(client, "ellipse-followup", follow))
            receipt = await finish_clip()
            result = await asyncio.wait_for(pending, 4)
            assert speaker.last_playback_confirmed_for(RID, utterance_id=receipt.utterance_id)
            expected = "green mug" if variant == "new_human_topic" else "red keys"
            assert follow_contexts[0].get("active_target") == expected
            assert follow_receipts and result["text"] == "I checked that object."
            if expected == "red keys":
                assert follow_receipts[0].startswith("red key.")
            assert not rt.coordinator.has_motion_authority(RID)
        finally:
            if pending is not None and not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            await voice.close()


@pytest.mark.parametrize("variant", ["retired_dependency", "no_forget", "completed_independent"])
async def test_unfinished_retarget_cannot_escape_its_retired_admission(
    tmp_path, tokens, monkeypatch, variant,
):
    held, release = asyncio.Event(), asyncio.Event()
    selected = "Uncompleted amber notebook motif"
    seen, inspected = [], []

    async def provider(request):
        ctx = context(request)
        seen.append(ctx)
        if ctx["text"] == OLD:
            if not ctx.get("tool_results"):
                return reply("tool", target=MARKER, tool=project("Private experiment", MARKER))
            return reply(target=MARKER)
        if ctx["text"] == ELLIPSE:
            assert ctx.get("active_target") in (MARKER, selected)
            if not ctx.get("tool_results"):
                return reply("tool", target=selected, tool={
                    "name": "inspect", "arguments": {"target": "status"},
                })
            inspected.extend(ctx["tool_results"])
            if variant != "completed_independent":
                held.set()
                await asyncio.wait_for(release.wait(), 4)
            return reply(target=selected)
        assert ctx["text"] == FOLLOWUP
        return reply()

    async with local_session(tmp_path, tokens, monkeypatch, provider) as (rt, client):
        state = rt.pet.turn_states[RID]
        prior = await ask(client, A, OLD)
        assert prior["active_target"] == state.active_target == MARKER
        pending = None
        try:
            if variant == "completed_independent":
                completed = await ask(client, B, ELLIPSE)
                assert completed["active_target"] == state.active_target == selected
                assert state.pending_target is None
                await forget_source(client)
            else:
                pending = asyncio.create_task(ask(client, B, ELLIPSE))
                await asyncio.wait_for(held.wait(), 4)
                assert state.active_target == MARKER and state.pending_target == selected
                if variant == "retired_dependency":
                    await forget_source(client)
                    assert state.active_target is None and not pending.done()
                else:
                    assert rt.memory.list_projects(RID)
            assert len(inspected) == 1 and inspected[0]["ok"] is True
            # A real next human arrives while the old model has not returned.
            current = await ask(client, "fresh-ellipse", FOLLOWUP)
            observed = next(ctx for ctx in reversed(seen) if ctx["text"] == FOLLOWUP)
            expected = None if variant == "retired_dependency" else selected
            release.set()
            if pending is not None:
                assert not (await asyncio.wait_for(pending, 4))["text"]
            assert observed.get("active_target") == current["active_target"] == expected
        finally:
            release.set()
            if pending is not None:
                await asyncio.gather(pending, return_exceptions=True)


async def test_retired_current_optional_owner_cannot_clear_older_parked_human_goal(
    tmp_path, tokens, monkeypatch,
):
    human_held, human_release = asyncio.Event(), asyncio.Event()
    optional_held, optional_release = asyncio.Event(), asyncio.Event()
    human_goal = "Parked blue notebook"
    optional_goal = "Independent optional topic"
    human_prompt = "Please check the blue notebook."
    optional_prompt = "Record the independent topic."
    seen = []

    async def provider(request):
        ctx = context(request)
        seen.append(ctx)
        if ctx["text"] == human_prompt:
            if not ctx.get("tool_results"):
                return reply("tool", target=human_goal, tool={
                    "name": "inspect", "arguments": {"target": "status"},
                })
            human_held.set()
            await asyncio.wait_for(human_release.wait(), 4)
            return reply(target=human_goal)
        if ctx["text"] == optional_prompt:
            assert ctx["active_target"] == optional_goal
            if not ctx.get("tool_results"):
                return reply("tool", tool={"name": "idea", "arguments": {
                    "op": "save", "summary": optional_goal,
                }})
            optional_held.set()
            await asyncio.wait_for(optional_release.wait(), 4)
            return reply(target=optional_goal)
        assert ctx["text"] == FOLLOWUP
        return reply()

    async with local_session(tmp_path, tokens, monkeypatch, provider) as (rt, client):
        state = rt.pet.turn_states[RID]
        human = asyncio.create_task(ask(client, "parked-human", human_prompt))
        optional = None
        try:
            await asyncio.wait_for(human_held.wait(), 4)
            assert state.pending_target == human_goal
            (await client.post(f"/v1/pet/{RID}/interrupt")).raise_for_status()
            human_release.set()
            assert not (await asyncio.wait_for(human, 4))["text"]
            assert state.pending_target == human_goal
            optional = asyncio.create_task(client.post(f"/v1/pet/{RID}/turn", json={
                "event_id": "optional-owner", "text": optional_prompt, "role": "observation",
                "priority": PRIORITY_INITIATIVE, "is_directed": False,
                "active_target": optional_goal,
            }))
            await asyncio.wait_for(optional_held.wait(), 4)
            assert state.pending_target == human_goal
            forgotten = await client.post(f"/v1/pet/{RID}/forget", json={
                "event_ids": ["optional-owner"],
            })
            assert forgotten.status_code == 200 and forgotten.json()["ideas_deleted"] == 1
            assert state.pending_target == human_goal and not optional.done()
            current = await ask(client, "new-human", FOLLOWUP)
            assert seen[-1]["active_target"] == current["active_target"] == human_goal
            optional_release.set()
            result = (await asyncio.wait_for(optional, 4)).raise_for_status().json()
            assert not result["text"] and result["active_target"] is None
        finally:
            human_release.set()
            optional_release.set()
            await asyncio.gather(*(task for task in (human, optional) if task is not None),
                                 return_exceptions=True)
