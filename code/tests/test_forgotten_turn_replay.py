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
from desk_robot.simulator import SimulatedHead, SimulatedScene, SimulatedSpeaker, SimulationVision
from desk_robot.speech_adapters import OllamaChat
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
                    tracked = runtime.pet._inflight_turns[(_ROBOT, _EVENT)]
                    future = getattr(tracked, "future", tracked)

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
                        assert (_ROBOT, _EVENT) not in runtime.pet._inflight_turns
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
                assert _EVENT not in runtime.pet._completed_turns[_ROBOT]
                counts = (len(calls), len(syntheses), len(clips))
                _assert_blank(await ask(_ROBOT, _EVENT, _TEXT), forgotten_id)
                assert (len(calls), len(syntheses), len(clips)) == counts
            if case == "delayed_waiter_eviction":
                # Even an already-resolved owner's still-active waiter keeps
                # exact retirement identity after the bounded cache evicts it.
                for event_id in ("new-turn-a", "new-turn-b"):
                    await ask(_ROBOT, event_id, _FRESH_TEXT)
                assert _EVENT not in runtime.pet._completed_turns[_ROBOT]
                counts = (len(calls), len(syntheses), len(clips))
                extra_retry = asyncio.create_task(ask(_ROBOT, _EVENT, _TEXT))
                await asyncio.sleep(0.02)
                assert not extra_retry.done()
            if delay_completed_waiter:
                resume_waiter.set()
                _assert_blank(await asyncio.wait_for(retry, 3), forgotten_id)
                if extra_retry is not None:
                    _assert_blank(await asyncio.wait_for(extra_retry, 3), forgotten_id)
                assert (_ROBOT, _EVENT) not in runtime.pet._inflight_turns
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
            late = await ask(_ROBOT, _EVENT, _TEXT)
            assert late["text"] == "A project could not be created."
            assert all(not row["ok"] for row in late["tool_results"])
            assert _MARKER not in repr(late) and forgotten_id not in repr(late)
            assert await projects(_ROBOT) == [unrelated_row]
            assert [row["id"] for row in await projects(_PEER)] == [peer_id]


_NATIVE_EARLIER = "omni_111111111111_00000000000000000001"
_NATIVE_REVOCATION = "omni_111111111111_00000000000000000002"
_NATIVE_TEXT = "Start a desk project."
_REVOCATION_TEXT = "Forget what I just said."
_NATIVE_MARKER = "Synthetic private native outcome."
_NATIVE_ACK = "Synthetic native acknowledgment."


@pytest.mark.parametrize("case", ["success", "partial", "detached"])
async def test_native_explicit_forget_retires_only_committed_exact_events(
    tmp_path, monkeypatch, case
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
            return httpx.Response(
                200,
                json={
                    "message": {"content": json.dumps({"action": "silence", "text": _NATIVE_ACK})}
                },
            )
        if context.get("tool_results") is not None:
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps({"action": "silence", "text": _NATIVE_MARKER})
                    }
                },
            )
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
        rt = Runtime(
            settings,
            heads=heads,
            chat=OllamaChat(settings, mock),
            speaker=SimulatedSpeaker(confirm_playback=True),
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
            assert earlier["text"] == _NATIVE_MARKER, earlier
            older_id = earlier["tool_results"][0]["data"]["project_id"]
            # Native privacy's own exact event can have a pending/returned local
            # acknowledgment before the separate authoritative heard operation.
            own_ack = await ask(_ROBOT, _NATIVE_REVOCATION, _REVOCATION_TEXT)
            assert own_ack["text"] == _NATIVE_ACK, own_ack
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
            finally:
                permit.set()
                await asyncio.gather(task, return_exceptions=True)
