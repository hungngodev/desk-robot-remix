"""Exact Recall expansion shares the current tracked private-memory read owner."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from contextlib import AsyncExitStack

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.speech_adapters import OllamaChat

PEER_EVENT = "peer-silver-key"
OWN_EVENT = "own-silver-key"
PEER_TEXT = "Silver key under PEER COBALT CLOTH"
OWN_TEXT = "Silver key next to MY AMBER NOTEBOOK"


def _local_settings(settings):
    settings.model_endpoint_url = "http://127.0.0.1:11434"
    settings.model_api_format = "ollama"
    settings.model_name = "inert-local-parser"
    settings.fleet_text_auto_fanout_enabled = False
    for robot in settings.robots:
        robot.motion_enabled = False


async def _open_runtime(stack, settings):
    app = create_app(settings)
    await stack.enter_async_context(app.router.lifespan_context(app))
    client = await stack.enter_async_context(httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
    ))
    return app.state.runtime, client


async def _share_episode(runtime, client, operator, source, recipient):
    # Only the actual authenticated share operation creates the secondhand copy.
    assert runtime.memory.remember(
        source, PEER_EVENT, PEER_TEXT, kind="object", source_robot=source, witnessed=True,
    )
    assert runtime.memory.remember(
        recipient, OWN_EVENT, OWN_TEXT, kind="object", source_robot=recipient, witnessed=True,
    )
    assert runtime.memory.get_episode(recipient, PEER_EVENT) is None
    response = await client.post(
        f"/v1/pet/{source}/share", headers=operator,
        json={"to_robot": recipient, "event_id": PEER_EVENT},
    )
    assert response.status_code == 200 and response.json()["stored"] is True
    copied = runtime.memory.get_episode(recipient, PEER_EVENT)
    assert copied is not None and copied.source_robot == source and not copied.witnessed


async def _turn(
    client, runtime, operator, robot, event, arguments=None, before_tool=None,
    *, text="Check the stored silver key notes.",
):
    contexts = []

    async def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        contexts.append(context)
        if arguments is not None and len(contexts) == 1:
            if before_tool is not None:
                await before_tool()
            decision = {
                "action": "tool", "text": "", "mood": "none", "active_target": None,
                "tool_calls": [{"name": "recall", "arguments": arguments}],
            }
        else:
            decision = {"action": "silence", "text": "", "mood": "none", "tool_calls": []}
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local:
        runtime.conversation.chat = OllamaChat(runtime.settings, local)
        response = await client.post(
            f"/v1/pet/{robot}/turn", headers=operator,
            json={"event_id": event, "text": text},
        )
    return response, contexts


def _episodes(response, contexts, *, search=False):
    assert response.status_code == 200, response.text
    receipt, = response.json()["tool_results"]
    assert receipt["ok"], receipt
    assert contexts[-1]["tool_results"][0] == receipt
    data = receipt["data"]
    rows = data["memory_recall"]["episodes"] if search else data["episodes"]
    return {row["event_id"]: row for row in rows}


@pytest.mark.parametrize("reopen", [False, True])
async def test_explicit_read_respects_current_peer_sharing(settings, tokens, reopen):
    _local_settings(settings)
    settings.fleet_text_sharing_enabled = True
    source, recipient = (robot.id for robot in settings.robots)
    operator = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    exact = {"op": "read", "event_ids": [PEER_EVENT, OWN_EVENT, "absent-event"]}
    async with AsyncExitStack() as stack:
        runtime, client = await _open_runtime(stack, settings)
        await _share_episode(runtime, client, operator, source, recipient)
        allowed = _episodes(*await _turn(client, runtime, operator, recipient, "granted", exact))
        assert set(allowed) == {PEER_EVENT, OWN_EVENT}
        assert allowed[PEER_EVENT]["summary"] == PEER_TEXT and not allowed[PEER_EVENT]["witnessed"]
        assert allowed[PEER_EVENT]["source_robot"] == source
        assert allowed[OWN_EVENT]["summary"] == OWN_TEXT and allowed[OWN_EVENT]["witnessed"]
        if reopen:
            await stack.aclose()
        settings.fleet_text_sharing_enabled = False
        if reopen:
            runtime, client = await _open_runtime(stack, settings)
        # The operator may still inspect and delete the retained historical copy.
        listing = await client.get(f"/v1/pet/{recipient}/memories", headers=operator)
        assert listing.status_code == 200 and PEER_TEXT in listing.text and OWN_TEXT in listing.text
        search = {"op": "search", "scope": "memory", "query": "silver key"}
        reply, contexts = await _turn(client, runtime, operator, recipient, "search-off", search)
        assert set(_episodes(reply, contexts, search=True)) == {OWN_EVENT}
        assert PEER_TEXT not in json.dumps(contexts)
        reply, contexts = await _turn(client, runtime, operator, recipient, "read-off", exact)
        denied = _episodes(reply, contexts)
        assert set(denied) == {OWN_EVENT} and denied[OWN_EVENT]["summary"] == OWN_TEXT
        assert PEER_TEXT not in json.dumps(contexts)
        settings.fleet_text_sharing_enabled = True
        fresh = _episodes(*await _turn(client, runtime, operator, recipient, "regranted", exact))
        assert set(fresh) == {PEER_EVENT, OWN_EVENT}
        settings.fleet_text_sharing_enabled = False
        removed = await client.delete(
            f"/v1/pet/{recipient}/memories/{PEER_EVENT}", headers=operator,
        )
        assert removed.status_code == 200
        assert runtime.memory.get_episode(recipient, PEER_EVENT) is None
        assert runtime.memory.get_episode(source, PEER_EVENT) is not None
        assert runtime.memory.get_episode(recipient, OWN_EVENT) is not None


@pytest.mark.parametrize("locked", [False, True])
async def test_explicit_read_allows_urgent_simulated_halt_before_sqlite_release(
    settings, tokens, locked,
):
    _local_settings(settings)
    rid = settings.robots[0].id
    operator = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    async with AsyncExitStack() as stack:
        runtime, client = await _open_runtime(stack, settings)
        assert runtime.memory.remember(
            rid, OWN_EVENT, OWN_TEXT, kind="object", source_robot=rid, witnessed=True,
        )
        dbpath = runtime.memory.root / f"{rid}.sqlite3"
        with sqlite3.connect(dbpath) as db:
            assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        acquired, released = threading.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        read_started = asyncio.Event()
        settled = asyncio.Event()
        errors = []
        worker = None
        started = 0.0
        halt_receipts = []
        head = runtime.coordinator.heads[rid]
        command = head.command
        real_read = runtime.memory.get_episode

        def observe_read(robot, event):
            if started and robot == rid and event == OWN_EVENT:
                loop.call_soon_threadsafe(read_started.set)
            return real_read(robot, event)

        runtime.memory.get_episode = observe_read

        def hold():
            try:
                with sqlite3.connect(dbpath, timeout=2.0) as db:
                    db.execute("BEGIN EXCLUSIVE")
                    acquired.set()
                    # Real independent SQLite writer release, never event-loop dependent.
                    time.sleep(0.45)
                    db.rollback()
            except BaseException as error:
                errors.append(error)
                acquired.set()
            finally:
                released.set()

        async def before_tool():
            nonlocal worker, started
            if locked:
                worker = threading.Thread(target=hold, daemon=True)
                worker.start()
                assert await asyncio.to_thread(acquired.wait, 1.0)
                assert not errors and not released.is_set()
            started = time.monotonic()

        async def traced_command(name):
            receipt = await command(name)
            if name == "halt":
                halt_receipts.append((not released.is_set(), receipt))
            return receipt

        head.command = traced_command

        async def read_turn():
            exact = {"op": "read", "event_ids": [OWN_EVENT]}
            result = await _turn(client, runtime, operator, rid, "stop-read", exact, before_tool)
            settled.set()
            return result

        async def heartbeat_stop():
            await asyncio.wait_for(read_started.wait(), 2.0)
            heartbeat = time.monotonic() - started
            if not locked:
                # This control checks a completed receipt. STOP may retire a pending one.
                await asyncio.wait_for(settled.wait(), 2.0)
            assert not halt_receipts
            response = await client.post(f"/v1/robots/{rid}/stop", headers=operator)
            return heartbeat, response

        try:
            (reply, contexts), (heartbeat, stop) = await asyncio.gather(
                read_turn(), heartbeat_stop(),
            )
            assert stop.status_code == 200, stop.text
            assert heartbeat < 0.20
            before_release, receipt = halt_receipts[0]
            assert receipt["ok"] and (not locked or before_release)
            if not locked:
                assert set(_episodes(reply, contexts)) == {OWN_EVENT}
            # The terminal diagnostic can independently delay the final HTTP ACK.
            # This checks the simulated HALT receipt while the read lock is held.
        finally:
            if worker is not None:
                await asyncio.to_thread(worker.join, 2.0)
                assert not worker.is_alive() and not errors


@pytest.mark.parametrize("retire", [
    "sharing", "forget", "stop", "newer_turn", "recipient_fault", "peer_fault",
])
async def test_explicit_read_retires_held_worker_without_next_id(settings, tokens, retire):
    _local_settings(settings)
    settings.fleet_text_sharing_enabled = True
    source, recipient = (robot.id for robot in settings.robots)
    operator = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    async with AsyncExitStack() as stack:
        runtime, client = await _open_runtime(stack, settings)
        await _share_episode(runtime, client, operator, source, recipient)
        entered, release = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        read_ids = []
        real_read = runtime.memory.get_episode

        def held_read(robot, event):
            row = real_read(robot, event)
            if robot == recipient:
                read_ids.append(event)
                if event == PEER_EVENT and len(read_ids) == 1:
                    loop.call_soon_threadsafe(entered.set)
                    assert release.wait(4.0)
            return row

        runtime.memory.get_episode = held_read
        exact = {"op": "read", "event_ids": [PEER_EVENT, OWN_EVENT]}
        old = asyncio.create_task(_turn(client, runtime, operator, recipient, "held-read", exact))
        try:
            await asyncio.wait_for(entered.wait(), 2.0)
            assert runtime.conversation.has_pending_memory_reads()
            if retire in {"recipient_fault", "peer_fault"}:
                target = recipient if retire == "recipient_fault" else source
                turns = runtime.pet.turn_states
                before = {rid: turns[rid].generation for rid in (source, recipient)}
                runtime.coordinator._record_local_fault(target, {
                    "robot_id": target,
                    "safety": {"required": True, "ready": False, "fault": "floor_out_of_range"},
                })
                assert {rid for rid in before if turns[rid].generation != before[rid]} == {target}
            elif retire == "sharing":
                settings.fleet_text_sharing_enabled = False
            elif retire == "forget":
                removed = await client.delete(
                    f"/v1/pet/{recipient}/memories/{PEER_EVENT}", headers=operator,
                )
                assert removed.status_code == 200, removed.text
            elif retire == "stop":
                ack = await client.post(f"/v1/robots/{recipient}/stop", headers=operator)
                assert ack.status_code == 200, ack.text
            else:
                newer, _ = await _turn(client, runtime, operator, recipient, "newer-turn")
                assert newer.status_code == 200, newer.text
            if retire in {"stop", "newer_turn", "recipient_fault"}:
                # The caller settles independently of the still-owned read worker.
                await asyncio.wait_for(asyncio.shield(old), 1.0)
                assert runtime.conversation.has_pending_memory_reads()
        finally:
            release.set()
            await runtime.conversation.drain_memory_reads()
        reply, contexts = await old
        assert reply.status_code == 200, reply.text
        assert not runtime.conversation.has_pending_memory_reads()
        if retire == "peer_fault":
            assert set(_episodes(reply, contexts)) == {PEER_EVENT, OWN_EVENT}
            assert read_ids == [PEER_EVENT, OWN_EVENT]
            return
        assert PEER_TEXT not in reply.text
        assert PEER_TEXT not in json.dumps(contexts[-1].get("tool_results", []))
        assert OWN_EVENT not in read_ids


@pytest.mark.parametrize("stop", [False, True])
async def test_scheduled_recall_during_operator_stop(tmp_path, monkeypatch, stop):
    from test_phase7_virtual_sessions import _set_env_tokens
    from test_project_brain_tool_outcome import _authorized_project_session
    from test_project_week import _activity_prompt, _say

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    rid, note = "robot-01", "The compass is in the cedar cabinet."
    entered, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    prompts, queries, proposed = [], [], []

    def held(robot, *, limit=12):
        rows = facts(robot, limit=limit)
        if robot != rid or limit != 24:
            return rows
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return rows

    def tracked(robot, query, **kwargs):
        queries.append(query)
        return search(robot, query, **kwargs)

    def model(request):
        prompt = _activity_prompt(request)
        prompts.append(prompt)
        if len(prompts) == 1:
            assert prompt["role"] == "initiative" and b"cedar cabinet" not in request.content
            # Only hold the tool read, never the initial context load.
            monkeypatch.setattr(rt.memory, "core_facts", held)
            monkeypatch.setattr(rt.memory, "search", tracked)
            proposed.append(loop.time())
            call = {"name": "recall", "arguments": {
                "op": "search", "scope": "memory", "query": "compass",
            }}
            return httpx.Response(200, json={"message": {"tool_calls": [{"function": call}]}})
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        facts, search = rt.memory.core_facts, rt.memory.search
        now = time.time()
        for i, summary in enumerate((note, "A notebook", "A pencil", "A folder")):
            assert rt.memory.remember(
                rid, f"record-{i}", summary, kind="heard_human", source_robot=rid,
                witnessed=True, observed_at=now - 40 + i * 10,
            )
        pet = rt.pet
        pet.states[rid].enabled = True
        pet.set_voice_monitor_ready(True)
        await pet._reconsider_activity()
        task = pet._speech_tasks[rid]
        try:
            await asyncio.wait_for(entered.wait(), 2)
            assert not task.done() and rt.conversation.has_pending_memory_reads()
            if stop:
                ack = await asyncio.wait_for(post(f"/v1/robots/{rid}/stop", {}), 3)
                assert ack["ok"] and ack["robot_id"] == rid and ack["reply"] == "OK halt"
                assert not pet.states[rid].enabled and task.done()
                # Exclude the independent Recall timeout as the reason for settling.
                assert loop.time() - proposed[0] < 1.5
                assert rt.conversation.has_pending_memory_reads()
        finally:
            release.set()
            await rt.conversation.drain_memory_reads()
        if not task.cancelled():
            await task
        assert not rt.conversation.speaker.spoken
        assert not rt.conversation.has_pending_memory_reads()
        assert not pet.states[rid].last_error
        assert queries == ([] if stop else ["compass"])
        assert len(prompts) == (1 if stop else 2)
        if not stop:
            receipt, = prompts[1]["tool_results"]
            assert receipt["name"] == "recall" and receipt["ok"]
            episode, = receipt["data"]["memory_recall"]["episodes"]
            assert episode["event_id"] == "record-0" and episode["summary"] == note


@pytest.mark.parametrize("remote", [False, True])
async def test_speech_onset_retires_search_before_episode_read(
    settings, tokens, monkeypatch, remote,
):
    _local_settings(settings)
    if remote:
        settings.model_endpoint_url = "https://remote.example.invalid"
    rid = settings.robots[0].id
    operator = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    async with AsyncExitStack() as stack:
        runtime, client = await _open_runtime(stack, settings)
        store = runtime.memory
        assert store.remember(
            rid, OWN_EVENT, OWN_TEXT, kind="object", source_robot=rid, witnessed=True,
        )
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()
        facts, search = store.core_facts, store.search
        queries = []

        def held_facts(*args, **kwargs):
            rows = facts(*args, **kwargs)
            loop.call_soon_threadsafe(started.set)
            assert release.wait(4)
            return rows

        def track_search(robot, query, **kwargs):
            queries.append(query)
            return search(robot, query, **kwargs)

        async def before_tool():
            monkeypatch.setattr(store, "core_facts", held_facts)
            monkeypatch.setattr(store, "search", track_search)

        args = {"op": "search", "scope": "memory", "query": "silver key"}
        question = "Do you remember the silver key?"
        if remote:
            await before_tool()
        old = asyncio.create_task(_turn(
            client, runtime, operator, rid, "old", args, before_tool, text=question,
        ))
        try:
            await asyncio.wait_for(started.wait(), 2)
            await runtime._on_voice_interrupt(rid, "speech_start")
            assert runtime.conversation.has_pending_memory_reads()
        finally:
            release.set()
        reply, contexts = await old
        await runtime.conversation.drain_memory_reads()
        assert reply.status_code == 200, reply.text
        assert not queries
        assert reply.json()["action"] == "silence"
        assert OWN_TEXT not in reply.text and OWN_TEXT not in json.dumps(contexts)
        await runtime._on_voice_interrupt(rid, "speech_end")
        fresh, seen = await _turn(client, runtime, operator, rid, "fresh", args, text=question)
        if remote:
            assert not contexts and not seen
            assert "AMBER" in fresh.text
        else:
            assert OWN_EVENT in _episodes(fresh, seen, search=True)
        assert len(queries) == 1
