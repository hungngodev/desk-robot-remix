"""A successful source forget retires exact live and completed turn replies."""

import asyncio
import json
import sqlite3
import threading
import time
import wave
from contextlib import asynccontextmanager
from io import BytesIO

import httpx
import pytest
from desk_robot import pet_brain
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from desk_robot.memory import MemoryDatabaseMissing
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedHead, SimulatedScene, SimulationVision
from desk_robot.speech_adapters import OllamaChat
from test_pet import PassiveBudgetSimulatedSpeaker
from test_phase7_virtual_sessions import _csrf_from_ui, _make_settings, _open_app, _set_env_tokens

_ROBOT = "robot-01"
_PEER = "robot-02"
_EVENT = "source-project-001"
_OTHER_EVENT = "independent-project-002"
_TEXT = "Start a project from that idea we discussed."
_OTHER_TEXT = "Start another independent project."
_FRESH_TEXT = "How are you today?"
_MARKER = "Synthetic Quartz Cedar 791"
_OTHER = "Synthetic Unrelated Moss 413"
_PEER_MARKER = "Synthetic Peer Amber 852"


def _call(call_id, name, **arguments):
    return {"id": call_id, "function": {"name": name, "arguments": arguments}}


def _tools(*calls):
    return httpx.Response(200, json={"message": {"content": "", "tool_calls": calls}})


def _decision(action, text=""):
    return httpx.Response(
        200,
        json={
            "message": {
                "content": json.dumps({"action": action, "text": text}),
            }
        },
    )


def _assert_blank(reply, forgotten_id=None):
    assert reply["action"] == "silence"
    assert not reply["text"] and not reply["tool_results"] and not reply["active_target"]
    assert _MARKER not in repr(reply)
    if forgotten_id is not None:
        assert forgotten_id not in repr(reply)


@pytest.mark.parametrize("route", ["linked", "episode"])
@pytest.mark.parametrize(
    "case",
    [
        "settled",
        "pending",
        "successor_write",
        "mixed_read_write",
        "synth_held",
        "detached",
        "failed",
        "eviction",
        "delayed_waiter",
        "delayed_waiter_eviction",
        "delayed_waiter_control",
    ],
)
async def test_forget_retires_only_the_exact_completed_or_pending_source(
    tmp_path,
    monkeypatch,
    route,
    case,
):
    """Use actual directed APIs, SQLite, parser, controlled native clip and a real virtual read."""
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {token}"}
    calls = []
    syntheses = []
    clips = []
    entered = asyncio.Event()
    release = asyncio.Event()
    unrelated_row = {}
    held_once = False
    waiter_ready = asyncio.Event()
    resume_waiter = asyncio.Event()
    delay_completed_waiter = case in {
        "delayed_waiter",
        "delayed_waiter_eviction",
        "delayed_waiter_control",
    }
    if case in {"eviction", "delayed_waiter_eviction"}:
        monkeypatch.setattr(pet_brain, "_MAX_COMPLETED_TURNS_PER_ROBOT", 2)
    wav = BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(320))

    def update():
        return _call(
            "late_update",
            "idea",
            op="update_project",
            project_id=unrelated_row["id"],
            expected_revision=unrelated_row["revision"],
            summary="Stale owner would overwrite an independent project.",
        )

    async def provider(request):
        nonlocal held_once
        assert request.url.host == "127.0.0.1"
        body = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            syntheses.append(body["input"])
            if case == "synth_held" and _MARKER in body["input"] and not held_once:
                held_once = True
                entered.set()
                await asyncio.wait_for(release.wait(), 3)
            return httpx.Response(200, content=wav.getvalue())
        assert request.url.path == "/api/chat"
        calls.append(body["messages"])
        context = json.loads(body["messages"][-1]["content"])
        text = context["text"]
        if text == _FRESH_TEXT:
            return _decision("silence")
        marker = (
            _PEER_MARKER if context["robot_id"] == _PEER else _MARKER if text == _TEXT else _OTHER
        )
        original = context["robot_id"] == _ROBOT and text == _TEXT
        rows = context.get("tool_results")
        if rows is not None:
            if (
                original
                and (
                    case
                    in {
                        "pending",
                        "successor_write",
                        "detached",
                        "failed",
                        "eviction",
                    }
                    or delay_completed_waiter
                )
                and not held_once
            ):
                held_once = True
                entered.set()
                await asyncio.wait_for(release.wait(), 3)
                if case == "successor_write":
                    return _tools(update())
            if all(row["ok"] and row.get("data", {}).get("created") for row in rows):
                return _decision("speak", f"Created the project: {marker}")
            return _decision("speak", "A project could not be created.")
        if original and case == "mixed_read_write":
            return _tools(_call("held_read", "inspect", target="status"), update())
        # The generic user request contains no marker. It is a private derived
        # detail in the actual accepted project and completed assistant reply.
        return _tools(
            _call(
                "new_project",
                "idea",
                op="promote_project",
                title="Desk experiment",
                summary=marker,
            )
        )

    @asynccontextmanager
    async def session():
        settings = _make_settings(tmp_path, two_pets=True)
        settings.pet_autostart_enabled = False
        settings.camera_enabled = False
        app = create_app(settings)
        async with (
            _open_app(app) as (runtime, client),
            httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as mock,
        ):
            runtime.conversation.chat.client = runtime.conversation.speaker.client = mock
            acknowledgments = []

            def send(command):
                if command["op"] == "play":
                    clips.append(command["id"])
                    acknowledgments.append(
                        asyncio.create_task(
                            voice.event(
                                {
                                    "event": "ended",
                                    "id": command["id"],
                                    "played": True,
                                }
                            )
                        )
                    )

            voice = MacVoice(runtime, send)
            voice.attach()
            csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}

            async def ask(robot, event, text, *, browser=False):
                prefix = "ui/api" if browser else "v1"
                response = await client.post(
                    f"/{prefix}/pet/{robot}/turn",
                    headers=csrf if browser else auth,
                    json={"event_id": event, "text": text},
                )
                return response.raise_for_status().json()

            async def projects(robot):
                response = await client.get(f"/v1/pet/{robot}/projects", headers=auth)
                return response.raise_for_status().json()["projects"]

            try:
                yield runtime, client, ask, projects
            finally:
                await asyncio.gather(*acknowledgments, return_exceptions=True)
                await voice.close()

    async with session() as (runtime, client, ask, projects):
        other = await ask(_ROBOT, _OTHER_EVENT, _OTHER_TEXT)
        peer = await ask(_PEER, _EVENT, _TEXT)
        other_id = other["tool_results"][0]["data"]["project_id"]
        peer_id = peer["tool_results"][0]["data"]["project_id"]
        unrelated_row.update(next(row for row in await projects(_ROBOT) if row["id"] == other_id))

        async def forget(*, expect_failure=False):
            prefix = f"/v1/pet/{_ROBOT}"
            if route == "linked":
                response = await client.post(
                    prefix + "/forget",
                    headers=auth,
                    json={"event_ids": [_EVENT]},
                )
                if expect_failure:
                    assert response.status_code == 503
                    return
                assert response.raise_for_status().json()["projects_deleted"] == (
                    0 if case == "mixed_read_write" else 1
                )
            else:
                response = await client.delete(prefix + f"/memories/{_EVENT}", headers=auth)
                if expect_failure:
                    assert response.status_code == 503
                    return
                assert response.raise_for_status().json()["event_id"] == _EVENT

        owner = retry = None
        extra_retry = forget_owner = None
        allow_storage_return = threading.Event()
        forgotten_id = None
        try:
            if case == "settled":
                original = await ask(_ROBOT, _EVENT, _TEXT)
                forgotten_id = original["tool_results"][0]["data"]["project_id"]
                assert original["text"] == f"Created the project: {_MARKER}"
                counts = (len(calls), len(syntheses), len(clips))
                assert await ask(_ROBOT, _EVENT, _TEXT) == original
                assert (len(calls), len(syntheses), len(clips)) == counts
            else:
                if case == "mixed_read_write":
                    head = runtime.pet.heads[_ROBOT]
                    original_status = head.status

                    async def held_status():
                        entered.set()
                        await asyncio.wait_for(release.wait(), 3)
                        return await original_status()

                    monkeypatch.setattr(head, "status", held_status)
                owner = asyncio.create_task(ask(_ROBOT, _EVENT, _TEXT))
                await asyncio.wait_for(entered.wait(), 3)
                if case != "mixed_read_write":
                    project = next(row for row in await projects(_ROBOT) if row["id"] != other_id)
                    assert project["summary"] == _MARKER
                    forgotten_id = project["id"]
                counts = (len(calls), len(syntheses), len(clips))
                if delay_completed_waiter:
                    future = runtime.pet._turn_replies[_ROBOT].pending[_EVENT].future

                    class DelayedWaiterSchedule:
                        """Delay only the actual existing joined caller's await resumption."""

                        def __getattr__(self, name):
                            return getattr(asyncio, name)

                        def shield(self, awaitable):
                            if awaitable is not future:
                                return asyncio.shield(awaitable)

                            async def scheduled():
                                result = await asyncio.shield(awaitable)
                                waiter_ready.set()
                                await resume_waiter.wait()
                                return result

                            return scheduled()

                    monkeypatch.setattr(pet_brain, "asyncio", DelayedWaiterSchedule())
                retry = asyncio.create_task(ask(_ROBOT, _EVENT, _TEXT, browser=True))
                await asyncio.sleep(0.02)
                assert not retry.done()
                if delay_completed_waiter:
                    # Original does complete legitimately earlier; only the
                    # still-waiting duplicate must honor later exact forgetting.
                    release.set()
                    original = await asyncio.wait_for(owner, 3)
                    assert original["text"] == f"Created the project: {_MARKER}"
                    await asyncio.wait_for(waiter_ready.wait(), 3)
                    assert not retry.done()
                    owner = None
                    counts = (len(calls), len(syntheses), len(clips))
                    if case == "delayed_waiter_control":
                        resume_waiter.set()
                        duplicate = await asyncio.wait_for(retry, 3)
                        assert duplicate["text"] == original["text"]
                        assert duplicate["tool_results"] == original["tool_results"]
                        assert await ask(_ROBOT, _EVENT, _TEXT) == original
                        assert (len(calls), len(syntheses), len(clips)) == counts
                        assert _EVENT not in runtime.pet._turn_replies[_ROBOT].pending
                        return

            if case in {"detached", "failed"}:
                name = "forget_linked_context" if route == "linked" else "forget_episode"
                mutation = getattr(runtime.memory, name)
                loop = asyncio.get_running_loop()
                committed = asyncio.Event()

                def controlled_mutation(*args, **kwargs):
                    if case == "failed":
                        raise MemoryDatabaseMissing("injected local storage unavailable")
                    result = mutation(*args, **kwargs)
                    loop.call_soon_threadsafe(committed.set)
                    assert allow_storage_return.wait(3)
                    return result

                monkeypatch.setattr(runtime.memory, name, controlled_mutation)
                if case == "failed":
                    await forget(expect_failure=True)
                    assert forgotten_id in {row["id"] for row in await projects(_ROBOT)}
                    release.set()
                    original, duplicate = await asyncio.wait_for(
                        asyncio.gather(owner, retry),
                        3,
                    )
                    assert original["text"] == f"Created the project: {_MARKER}"
                    assert duplicate["text"] == original["text"]
                    assert await ask(_ROBOT, _EVENT, _TEXT) == original
                    assert [row["id"] for row in await projects(_PEER)] == [peer_id]
                    return
                forget_owner = asyncio.create_task(forget())
                await asyncio.wait_for(committed.wait(), 3)
                assert await projects(_ROBOT) == [unrelated_row]
                forget_owner.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await forget_owner
                allow_storage_return.set()
                await asyncio.wait_for(runtime._drain_operator_memory_mutations(), 3)
            else:
                await forget()
            assert await projects(_ROBOT) == [unrelated_row]
            assert [row["id"] for row in await projects(_PEER)] == [peer_id]
            if case == "eviction":
                # Force the existing small bounded cache through actual newer
                # user turns while the retired source owner is still awaiting.
                for event_id in ("new-turn-a", "new-turn-b"):
                    await ask(_ROBOT, event_id, _FRESH_TEXT)
                assert _EVENT not in runtime.pet._turn_replies[_ROBOT].completed
                counts = (len(calls), len(syntheses), len(clips))
                _assert_blank(await ask(_ROBOT, _EVENT, _TEXT), forgotten_id)
                assert (len(calls), len(syntheses), len(clips)) == counts
            if case == "delayed_waiter_eviction":
                # Even an already-resolved owner's still-active waiter keeps
                # exact retirement identity after the bounded cache evicts it.
                for event_id in ("new-turn-a", "new-turn-b"):
                    await ask(_ROBOT, event_id, _FRESH_TEXT)
                assert _EVENT not in runtime.pet._turn_replies[_ROBOT].completed
                counts = (len(calls), len(syntheses), len(clips))
                extra_retry = asyncio.create_task(ask(_ROBOT, _EVENT, _TEXT))
                await asyncio.sleep(0.02)
                assert not extra_retry.done()
            if delay_completed_waiter:
                resume_waiter.set()
                _assert_blank(await asyncio.wait_for(retry, 3), forgotten_id)
                if extra_retry is not None:
                    _assert_blank(await asyncio.wait_for(extra_retry, 3), forgotten_id)
                assert _EVENT not in runtime.pet._turn_replies[_ROBOT].pending
            elif owner is not None:
                release.set()
                late_owner, late_retry = await asyncio.wait_for(
                    asyncio.gather(owner, retry),
                    3,
                )
                _assert_blank(late_owner, forgotten_id)
                _assert_blank(late_retry, forgotten_id)
            if case != "delayed_waiter_eviction":
                _assert_blank(await ask(_ROBOT, _EVENT, _TEXT), forgotten_id)
                _assert_blank(await ask(_ROBOT, _EVENT, _TEXT, browser=True), forgotten_id)
            assert (len(calls), len(syntheses), len(clips)) == counts
            assert await projects(_ROBOT) == [unrelated_row]
            if case not in {"eviction", "delayed_waiter_eviction"}:
                assert await ask(_ROBOT, _OTHER_EVENT, _OTHER_TEXT) == other
            assert await ask(_PEER, _EVENT, _TEXT) == peer
            assert (len(calls), len(syntheses), len(clips)) == counts
            # A genuinely new prompt rebuilds its authorized current context.
            result = await ask(_ROBOT, "new-conversation", _FRESH_TEXT)
            assert result["action"] == "silence" and len(calls) == counts[0] + 1
            assert _MARKER not in repr(calls[-1])
            assert _OTHER in repr(calls[-1])
        finally:
            release.set()
            allow_storage_return.set()
            resume_waiter.set()
            await asyncio.gather(
                *(task for task in (owner, retry, extra_retry, forget_owner) if task is not None),
                return_exceptions=True,
            )

    if case == "settled":
        # Durable tombstones independently prevent recreation after Runtime restart.
        async with session() as (_, _, ask, projects):
            assert await projects(_ROBOT) == [unrelated_row]
            counts = (len(calls), len(syntheses), len(clips))
            late = await ask(_ROBOT, _EVENT, _TEXT)
            _assert_blank(late, forgotten_id)
            assert (len(calls), len(syntheses), len(clips)) == counts
            assert await projects(_ROBOT) == [unrelated_row]
            assert [row["id"] for row in await projects(_PEER)] == [peer_id]


_NATIVE_EARLIER = "omni_111111111111_00000000000000000001"
_NATIVE_REVOCATION = "omni_111111111111_00000000000000000002"
_NATIVE_TEXT = "Start a desk project."
_REVOCATION_TEXT = "Forget what I just said."
_NATIVE_MARKER = "Synthetic private native outcome."
_NATIVE_ACK = "Synthetic native acknowledgment."


@pytest.mark.parametrize("action", ["speak", "silence"])
@pytest.mark.parametrize("case", ["success", "partial", "detached"])
async def test_native_explicit_forget_retires_only_committed_exact_events(
    tmp_path, monkeypatch, case, action
):
    op, tool = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {op}"}
    native_auth = {"Authorization": f"Bearer {tool}"}
    settings = _make_settings(tmp_path, two_pets=True)
    settings.mode = "hardware"
    settings.virtual_interactive = False
    settings.pet_autostart_enabled = False
    settings.voice_vision_tools_enabled = True
    settings.voice_transcript_memory_enabled = True
    settings.voice_memory_tools_enabled = True
    # No device IDs/real transports; accepted generation injected from the
    # existing native listener callback boundary and real route validates it.
    for robot in settings.robots:
        robot.device_id = ""
    calls = []

    async def provider(req):
        assert req.url.host == "127.0.0.1" and req.url.path == "/api/chat"
        context = json.loads(json.loads(req.content)["messages"][-1]["content"])
        calls.append(context)
        if context["text"] == _REVOCATION_TEXT:
            # A concurrent explicit acknowledgement may be completed before
            # native privacy admission finishes; no invented new project.
            return _decision(action, _NATIVE_ACK)
        if context.get("tool_results") is not None:
            return _decision(action, _NATIVE_MARKER)
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "create",
                            "function": {
                                "name": "idea",
                                "arguments": {
                                    "op": "promote_project",
                                    "title": "Private project",
                                    "summary": _NATIVE_MARKER,
                                },
                            },
                        }
                    ],
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as mock:
        heads = {r.id: SimulatedHead(r.id) for r in settings.robots}
        speaker = PassiveBudgetSimulatedSpeaker(confirm_playback=True)
        rt = Runtime(
            settings,
            heads=heads,
            chat=OllamaChat(settings, mock),
            speaker=speaker,
            scene=SimulatedScene(),
            vision=SimulationVision(),
        )
        app = create_app(settings, rt)
        async with _open_app(app) as (runtime, client):
            runtime._on_voice_generations({_ROBOT: 7, _PEER: 7})

            async def ask(robot, event, text):
                response = await client.post(
                    f"/v1/pet/{robot}/turn", headers=auth, json={"event_id": event, "text": text}
                )
                assert response.status_code == 200, response.text
                return response.json()

            async def heard(text, event, index, generation):
                now = int(time.monotonic() * 1_000_000)
                return await client.post(
                    f"/v1/pet/{_ROBOT}/omni-heard",
                    headers=native_auth,
                    json={
                        "native_turn": index,
                        "event_id": event,
                        "transcript": text,
                        "voice_turn_generation": generation,
                        "accepted_at_us": now,
                        "audio_committed_at_us": now,
                    },
                )

            normal = await heard(_NATIVE_TEXT, _NATIVE_EARLIER, 1, 7)
            assert normal.status_code == 200, normal.text
            assert normal.json()["ephemeral_context_added"], normal.json()
            earlier = await ask(_ROBOT, _NATIVE_EARLIER, _NATIVE_TEXT)
            assert earlier["action"] == action
            assert earlier["text"] == (_NATIVE_MARKER if action == "speak" else ""), earlier
            older_id = earlier["tool_results"][0]["data"]["project_id"]
            # Native privacy's own exact event can have a pending/returned local
            # acknowledgment before the separate authoritative heard operation.
            own_ack = await ask(_ROBOT, _NATIVE_REVOCATION, _REVOCATION_TEXT)
            assert own_ack["action"] == action
            assert own_ack["text"] == (_NATIVE_ACK if action == "speak" else ""), own_ack
            peer = await ask(_PEER, _NATIVE_EARLIER, _NATIVE_TEXT)
            before = len(calls)
            stale = await heard(_REVOCATION_TEXT, _NATIVE_REVOCATION, 2, 6)
            assert stale.status_code == 409, stale.text
            assert await ask(_ROBOT, _NATIVE_EARLIER, _NATIVE_TEXT) == earlier
            assert await ask(_ROBOT, _NATIVE_REVOCATION, _REVOCATION_TEXT) == own_ack
            assert len(calls) == before
            # Actual conditional stale-insert cleanup miss is NOT a successful
            # authorized deletion, nor a tombstone, and does not retire cache.
            assert not runtime.memory.forget_episode(
                _ROBOT, _NATIVE_EARLIER, if_insert_token="a" * 32
            )
            assert await ask(_ROBOT, _NATIVE_EARLIER, _NATIVE_TEXT) == earlier
            assert runtime.memory.get_project(_ROBOT, older_id) is not None
            original = runtime.memory.forget_episode
            first_committed = asyncio.Event()
            permit = threading.Event()
            if case in {"partial", "detached"}:
                loop = asyncio.get_running_loop()

                def controlled(robot, event, *args, **kwargs):
                    if case == "partial" and event == _NATIVE_EARLIER:
                        raise sqlite3.OperationalError("synthetic second event failure")
                    result = original(robot, event, *args, **kwargs)
                    if case == "detached" and event == _NATIVE_REVOCATION:
                        loop.call_soon_threadsafe(first_committed.set)
                        assert permit.wait(3)
                    return result

                monkeypatch.setattr(runtime.memory, "forget_episode", controlled)
            task = asyncio.create_task(heard(_REVOCATION_TEXT, _NATIVE_REVOCATION, 2, 7))
            try:
                if case == "detached":
                    await asyncio.wait_for(first_committed.wait(), 3)
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task
                    permit.set()
                    await asyncio.wait_for(runtime._drain_operator_memory_mutations(), 3)
                else:
                    result = await task
                    assert result.status_code == (503 if case == "partial" else 200), result.text
                    if case == "success":
                        assert set(result.json()["forgotten_event_ids"]) == {
                            _NATIVE_REVOCATION,
                            _NATIVE_EARLIER,
                        }
                ack_retry = await ask(_ROBOT, _NATIVE_REVOCATION, _REVOCATION_TEXT)
                assert ack_retry["action"] == "silence" and not ack_retry["text"], ack_retry
                old_retry = await ask(_ROBOT, _NATIVE_EARLIER, _NATIVE_TEXT)
                if case == "partial":
                    assert old_retry == earlier
                    assert runtime.memory.get_project(_ROBOT, older_id) is not None
                else:
                    assert (
                        old_retry["action"] == "silence"
                        and not old_retry["text"]
                        and not old_retry["tool_results"]
                    ), old_retry
                    assert runtime.memory.get_project(_ROBOT, older_id) is None
                assert await ask(_PEER, _NATIVE_EARLIER, _NATIVE_TEXT) == peer
                assert len(calls) == before
                expected = [
                    (_ROBOT, _NATIVE_MARKER), (_ROBOT, _NATIVE_ACK), (_PEER, _NATIVE_MARKER),
                ] if action == "speak" else []
                assert speaker.spoken == expected
                assert speaker.session_modes == [False] * len(expected)
            finally:
                permit.set()
                await asyncio.gather(task, return_exceptions=True)


@asynccontextmanager
async def _durable_turn_session(tmp_path, auth, planner):
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    calls, syntheses, commands, acknowledgments = [], [], [], []
    wav = BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(320))

    async def provider(request):
        body = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            syntheses.append(body["input"])
            return httpx.Response(200, content=wav.getvalue())
        assert request.url.path == "/api/chat"
        context = json.loads(body["messages"][-1]["content"])
        calls.append(context["text"])
        return await planner(context)

    async with (
        _open_app(create_app(settings)) as (rt, client),
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as mock,
    ):
        rt.conversation.chat.client = rt.conversation.speaker.client = mock

        def send(command):
            commands.append(command)
            if command["op"] == "play":
                acknowledgments.append(asyncio.create_task(voice.event({
                    "event": "ended", "id": command["id"], "played": True,
                })))

        voice = MacVoice(rt, send)
        voice.attach()
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}

        async def ask(event_id, text, *, lower=False):
            prefix = "v1" if lower else "ui/api"
            payload = {"event_id": event_id, "text": text}
            if lower:
                payload.update(role="initiative", priority=3, is_directed=False)
            return await client.post(f"/{prefix}/pet/{_ROBOT}/turn",
                                     headers=auth if lower else csrf, json=payload)

        try:
            yield rt, client, ask, calls, syntheses, voice, commands
        finally:
            await asyncio.gather(*acknowledgments, return_exceptions=True)
            await voice.close()


@pytest.mark.parametrize(("boundary", "failed"), [
    ("retained", False), ("reopen", False), ("retained", True), ("reopen", True),
    ("capacity", False),
], ids=["complete-retained", "complete-reopen", "failed-answer-retained",
        "failed-answer-reopen", "complete-capacity"])
async def test_completed_recall_retry_boundary(tmp_path, monkeypatch, capsys, boundary, failed):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {token}"}
    question = "Where did I leave the lantern?"
    answer = "The lantern is on the east shelf."
    receipts = []

    async def planner(context):
        if context["text"] != question:
            return _decision("silence")
        if not context.get("tool_results"):
            return _tools(_call("notes", "recall", op="read", event_ids=["lantern-note"]))
        row, = context["tool_results"]
        assert row["ok"] and row["data"]["episodes"][0]["summary"] == answer
        receipts.append(row["name"])
        if failed and len(receipts) == 1:
            return httpx.Response(503)
        return _decision("speak", answer)

    async def measure(session, event, *, unavailable=False):
        _, _, ask, calls, audio, _, commands = session

        def counts():
            return len(calls), len(receipts), len(audio), sum(c["op"] == "play" for c in commands)

        before = counts()
        response = await ask(event, question)
        delta = tuple(b - a for a, b in zip(before, counts(), strict=True))
        if unavailable:
            assert response.status_code == 503, response.text
            return None, delta
        result = response.raise_for_status().json()
        if not result["text"]:
            assert result["action"] == "silence" and not result["tool_results"]
        return result["text"] or "", delta

    async with _durable_turn_session(tmp_path, auth, planner) as session:
        assert session[0].memory.remember(
            _ROBOT, "lantern-note", answer, kind="object", source_robot=_ROBOT, witnessed=True,
        )
        full = (answer, (2, 1, 1, 1))
        initial = await measure(session, "original", unavailable=failed)
        assert initial == ((None, (2, 1, 0, 0)) if failed else full)
        if boundary == "capacity":
            _, _, ask, calls, audio, _, _ = session
            for i in range(pet_brain._MAX_COMPLETED_TURNS_PER_ROBOT):
                if i == pet_brain._MAX_COMPLETED_TURNS_PER_ROBOT - 1:
                    assert await measure(session, "original") == ("", (0, 0, 0, 0))
                text = f"Notebook entry {i}."
                reply = (await ask(f"note-{i}", text)).raise_for_status().json()
                assert reply["action"] == "silence" and calls[-1] == text
            assert len(audio) == len(receipts) == 1
        if boundary != "reopen":
            retry = await measure(session, "original")
            assert await measure(session, "fresh") == full
    if boundary == "reopen":
        async with _durable_turn_session(tmp_path, auth, planner) as session:
            assert session[0].memory.get_episode(_ROBOT, "lantern-note").summary == answer
            retry = await measure(session, "original")
            assert await measure(session, "fresh") == full
    with capsys.disabled():
        print("B3 Recall retry: model/receipt/TTS/play", boundary, failed, retry[1])
    assert retry == (full if failed else ("", (0, 0, 0, 0)))


@pytest.mark.parametrize("edit", [
    "unchanged", "other", "correct", "read", "delete", "after", "core", "other_core",
])
async def test_restated_location_tracks_recalled_episode(tmp_path, monkeypatch, edit):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {token}"}
    old, new = "The lantern is on the east shelf.", "The lantern is on the west shelf."
    question, repeat = "Where did I leave the lantern?", "Which shelf should I check now?"
    stale = "Check the east shelf."
    later = []
    curated = edit in {"core", "other_core"}

    async def correct(event_id):
        result = await client.patch(
            f"/v1/pet/{_ROBOT}/memories/{event_id}", headers=auth, json={"summary": new},
        )
        assert result.raise_for_status().json()["corrected"]

    async def planner(context):
        if context["text"] == question:
            if not context.get("tool_results"):
                if edit == "read":
                    return _tools(_call(
                        "notes", "recall", op="read", event_ids=["lantern-note"],
                    ))
                return _tools(_call(
                    "notes", "recall", op="search", scope="memory", query="lantern",
                ))
            if curated:
                recall = context["tool_results"][0]["data"]["memory_recall"]
                assert not recall["episodes"]
                assert recall["selected_core_fact"] == {"slot": "lantern", "value": old}
            assert old in json.dumps(context["tool_results"])
            return _decision("speak", old)
        if context["text"] == repeat:
            assert not context.get("active_target") and not context.get("tool_results")
            assert context["prior_dialogue"][-1] == {"role": "assistant", "content": old}
            if curated:
                slot = "lantern" if edit == "core" else "umbrella"
                value = new if edit == "core" else "The umbrella is on the hook."
                result = await client.put(
                    f"/v1/pet/{_ROBOT}/core-memory/{slot}", headers=auth, json={"value": value},
                )
                assert result.raise_for_status().json()["changed"]
            elif edit == "delete":
                (await client.delete(
                    f"/v1/pet/{_ROBOT}/memories/lantern-note", headers=auth,
                )).raise_for_status()
            elif edit in {"other", "correct", "read"}:
                await correct("unrelated" if edit == "other" else "lantern-note")
            return _decision("speak", stale)
        later.append(context.get("prior_dialogue", []))
        return _decision("silence")

    async with _durable_turn_session(tmp_path, auth, planner) as session:
        rt, client, ask, _calls, audio, *_rest = session
        if curated:
            rt.memory.set_core_fact(_ROBOT, "lantern", old)
            rt.memory.set_core_fact(_ROBOT, "umbrella", "The umbrella is by the door.")
        else:
            assert rt.memory.remember(
                _ROBOT, "lantern-note", old, kind="object", source_robot=_ROBOT, witnessed=True,
            )
        assert rt.memory.remember(
            _ROBOT, "unrelated", "The cap is in a drawer.", kind="object",
            source_robot=_ROBOT, witnessed=True,
        )
        assert (await ask("where", question)).raise_for_status().json()["text"] == old
        answer = (await ask("again", repeat)).raise_for_status().json()
        if edit == "after":
            await correct("lantern-note")
        retry = (await ask("again", repeat)).raise_for_status().json()
        (await ask("next", "Thanks.")).raise_for_status()
        note = rt.memory.get_episode(_ROBOT, "lantern-note")
        if curated:
            facts = {f.slot: f.value for f in rt.memory.core_facts(_ROBOT)}
            assert facts["lantern"] == (new if edit == "core" else old)
        elif edit == "delete":
            assert note is None
        else:
            assert note.summary == (new if edit in {"correct", "read", "after"} else old)
        assert len(later) == 1 and _calls.count(repeat) == 1
        assert (answer["text"] == stale, audio.count(stale)) == (
            (False, 0) if edit in {"correct", "read", "delete", "core"} else (True, 1)
        )
        if edit in {"correct", "read", "delete", "after", "core"}:
            assert stale not in json.dumps([retry, later])
        else:
            assert stale in json.dumps(later)


@pytest.mark.parametrize("replay_forgotten", [True, False], ids=["forgotten", "genuine-new"])
async def test_reopened_forgotten_source_cannot_preempt_live_human_or_mutate_other_project(
    tmp_path, monkeypatch, replay_forgotten,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {token}"}
    old_event, other_event, new_event = "old-request", "independent-source", "fresh-request"
    old_text = "Organize my desk experiments or update my basil plan, as appropriate."
    create_text, new_text = "Create a basil project.", "Update my current basil plan."
    current_text, current_reply = "Tell me about the window.", "The window lets in lovely light."
    entered, release = asyncio.Event(), asyncio.Event()
    reopened, project_id = False, None

    async def planner(context):
        words = context["text"]
        if words == current_text:
            entered.set()
            await release.wait()
            return _decision("speak", current_reply)
        if not context.get("tool_results"):
            if words == create_text or (words == old_text and not reopened):
                title = "Basil" if words == create_text else "Desk layout"
                return _tools(_call("create", "idea", op="promote_project", title=title,
                                    summary="Independent project"))
            project = next(p for p in context["active_projects"] if p["id"] == project_id)
            return _tools(_call(
                "update", "idea", op="update_project", project_id=project["id"],
                expected_revision=project["revision"], next_experiment="Measure sunset light.",
            ))
        return _decision("speak", "The project has changed.")

    api = f"/v1/pet/{_ROBOT}"

    async def projects(client):
        return {p["id"]: p for p in (await client.get(api + "/projects", headers=auth))
                .raise_for_status().json()["projects"]}

    async with _durable_turn_session(tmp_path, auth, planner) as (_, client, ask, *_):
        other = (await ask(other_event, create_text)).raise_for_status().json()
        old = (await ask(old_event, old_text)).raise_for_status().json()
        project_id = other["tool_results"][0]["data"]["project_id"]
        old_id = old["tool_results"][0]["data"]["project_id"]
        before = await projects(client)
        assert set(before) == {project_id, old_id}
        removed = await client.post(api + "/forget", headers=auth, json={"event_ids": [old_event]})
        assert removed.raise_for_status().json()["projects_deleted"] == 1
        assert await projects(client) == {project_id: before[project_id]}

    reopened = True
    async with _durable_turn_session(tmp_path, auth, planner) as (
        rt, client, ask, calls, syntheses, *_,
    ):
        turn_state = rt.pet.turn_states[_ROBOT]
        current = asyncio.create_task(ask("current-human", current_text))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            generation = turn_state.generation
            assert not current.done() and calls == [current_text]
            event, words = (old_event, old_text) if replay_forgotten else (new_event, new_text)
            result = (await ask(event, words)).raise_for_status().json()
            if replay_forgotten:
                _assert_blank(result, old_id)
                assert turn_state.generation == generation and calls == [current_text]
                assert await projects(client) == {project_id: before[project_id]}
            else:
                assert result["tool_results"][0]["data"]["updated"]
                assert turn_state.generation > generation
        finally:
            release.set()
            decision = (await asyncio.wait_for(current, 3)).raise_for_status().json()
        if replay_forgotten:
            assert decision["text"] == current_reply and syntheses == [current_reply]
            fresh = (await ask(new_event, new_text)).raise_for_status().json()
            assert fresh["tool_results"][0]["data"]["updated"]
        else:
            _assert_blank(decision)
            assert syntheses == ["The project has changed."]
        actual = await projects(client)
        assert set(actual) == {project_id}
        assert actual[project_id]["revision"] == before[project_id]["revision"] + 1
        assert actual[project_id]["next_experiment"] == "Measure sunset light."
        assert rt.conversation.speaker.last_playback_receipt_for(_ROBOT).confirmed


@pytest.mark.parametrize("case", [
    "lower_only", "lower_twice", "later_human", "human_then_lower", "signal_then_lower",
    "stop", "same_id", "forget_read_result", "forget_read_error", "forget_read_cancel",
    "unrelated_forget", "storage_failure",
])
async def test_durable_admission_owns_read_before_priority_and_forget(tmp_path, monkeypatch, case):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {token}"}
    event, text = "held-admission", "Tell me about the window."
    reply = "The original window reply."
    newer, low = "A newer human question.", "An optional observation."
    entered, release = asyncio.Event(), threading.Event()
    read_ids = []

    async def planner(context):
        words = context["text"]
        return _decision("silence") if words == low else _decision(
            "speak", reply if words == text else "The newer human reply.",
        )

    async with _durable_turn_session(tmp_path, auth, planner) as (
        rt, client, ask, calls, syntheses, voice, commands,
    ):
        real = rt.memory.event_replay_fenced
        loop = asyncio.get_running_loop()

        def hold_actual_read(robot_id, event_id):
            result = real(robot_id, event_id)
            read_ids.append(event_id)
            if event_id == event and read_ids.count(event) == 1:
                assert result is False
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(5)
                if case in {"storage_failure", "forget_read_error"}:
                    raise sqlite3.OperationalError("private storage details must not leak")
            return result

        monkeypatch.setattr(rt.memory, "event_replay_fenced", hold_actual_read)
        turn_state = rt.pet.turn_states[_ROBOT]
        pending = asyncio.create_task(ask(event, text))
        duplicate = None
        try:
            await asyncio.wait_for(entered.wait(), 3)
            assert turn_state.generation == 0 and not pending.done() and not calls
            if case in {"lower_only", "lower_twice"}:
                count = 2 if case == "lower_twice" else 1
                for i in range(count):
                    (await ask(f"low-{i}", low, lower=True)).raise_for_status()
                assert calls == [low] * count and turn_state.generation == count
            elif case in {"later_human", "human_then_lower"}:
                (await ask("new-human", newer)).raise_for_status()
                assert turn_state.generation == 1 and calls == [newer]
                if case == "human_then_lower":
                    (await ask("low", low, lower=True)).raise_for_status()
                    assert turn_state.generation == 2 and calls == [newer, low]
            elif case == "signal_then_lower":
                epoch = commands[0]["epoch"]
                await voice.event({"event": "mic", "status": "listening", "epoch": epoch})
                await voice.event({"event": "onset", "epoch": epoch, "phrase": 1})
                await voice.event({"event": "words", "epoch": epoch, "phrase": 1, "text": ""})
                assert turn_state.generation == 1 and not calls
                (await ask("low", low, lower=True)).raise_for_status()
                assert turn_state.generation == 2 and calls == [low]
            elif case == "stop":
                stop = await asyncio.wait_for(
                    client.post(f"/v1/robots/{_ROBOT}/stop", headers=auth), 2,
                )
                assert stop.status_code == 200 and not pending.done() and turn_state.generation > 0
            elif case in {
                "same_id", "forget_read_result", "forget_read_error",
                "forget_read_cancel", "unrelated_forget",
            }:
                duplicate = asyncio.create_task(ask(event, text))
                await asyncio.sleep(0.02)
                assert not duplicate.done() and read_ids == [event]
                if case != "same_id":
                    own = case != "unrelated_forget"
                    forgotten = event if own else "other-source"
                    response = await client.post(f"/v1/pet/{_ROBOT}/forget", headers=auth,
                                                 json={"event_ids": [forgotten]})
                    assert response.status_code == 200 and turn_state.generation == 0
                    if own:
                        joined = await asyncio.wait_for(duplicate, 2)
                        _assert_blank(joined.raise_for_status().json())
                        assert not pending.done() and not calls
                        if case == "forget_read_cancel":
                            pending.cancel()
                            with pytest.raises(asyncio.CancelledError):
                                await pending
                            release.set()
                            await rt.conversation.drain_memory_reads()
                            _assert_blank((await ask(event, text)).raise_for_status().json())
                            assert not calls and not syntheses and turn_state.generation == 0
                            assert event not in rt.pet._turn_replies[_ROBOT].pending
                            return
            before = turn_state.generation
            release.set()
            response = await asyncio.wait_for(pending, 3)
            if case == "storage_failure":
                assert response.status_code == 503
                assert response.json() == {"detail": "Pet brain turn unavailable"}
                assert not calls and turn_state.generation == 0
                assert (await ask(event, text)).raise_for_status().json()["text"] == reply
                assert read_ids == [event, event]
            else:
                result = response.raise_for_status().json()
                if case in {"lower_only", "lower_twice", "same_id", "unrelated_forget"}:
                    assert result["text"] == reply and calls[-1] == text and syntheses[-1] == reply
                    assert turn_state.generation == before + 1
                else:
                    _assert_blank(result)
                    assert text not in calls and reply not in syntheses
                    assert turn_state.generation == before
                    if case in {"later_human", "human_then_lower", "signal_then_lower"}:
                        counts = (len(calls), len(syntheses), len(read_ids))
                        _assert_blank((await ask(event, text)).raise_for_status().json())
                        assert turn_state.generation == before
                        assert (len(calls), len(syntheses), len(read_ids)) == counts
                if duplicate is not None:
                    joined = (await asyncio.wait_for(duplicate, 2)).raise_for_status().json()
                    assert joined["action"] == result["action"] and joined["text"] == result["text"]
                    assert read_ids == [event]
            assert event not in rt.pet._turn_replies[_ROBOT].pending
            assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(_ROBOT)
        finally:
            release.set()
            for task in (pending, duplicate):
                if task is not None and not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
