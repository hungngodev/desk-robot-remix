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
    *, text="Check the stored silver key notes.", answer="", followup=None,
):
    contexts = []
    searches = iter((arguments, followup))

    async def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        contexts.append(context)
        if (args := next(searches, None)) is not None:
            if before_tool is not None and len(contexts) == 1:
                await before_tool()
            decision = {
                "action": "tool", "text": "", "mood": "none", "active_target": None,
                "tool_calls": [{"name": "recall", "arguments": args}],
            }
        elif answer:
            decision = {"action": "speak", "text": answer, "mood": "none", "tool_calls": []}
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


@pytest.mark.parametrize(("case", "answer"), [
    pytest.param("unchanged", "", id="unchanged"),
    pytest.param("pending-edit", "Let's draw the outline first.", id="answered-pending-edit"),
    pytest.param("private-edit", "", id="private-edit"),
    pytest.param("shared-edit", "", id="shared-edit"),
    pytest.param("unchanged", "Let's draw the outline first.", id="answered"),
    pytest.param("private-edit", "Let's draw the outline first.", id="answered-private-edit"),
])
async def test_fresh_peer_prompt_after_independent_correction(settings, tokens, case, answer):
    from desk_robot.simulator import SimulatedSpeaker

    _local_settings(settings)
    settings.pet_autostart_enabled = False
    settings.fleet_text_sharing_enabled = True
    a, b = (robot.id for robot in settings.robots)
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    question = "Can we draw my silver key in the sketchbook?"
    corrected = "Silver key beside the violet tray"
    exact = {"op": "read", "event_ids": [PEER_EVENT, OWN_EVENT]}
    shared = case == "shared-edit"
    async with AsyncExitStack() as stack:
        rt, client = await _open_runtime(stack, settings)
        if shared:
            await _share_episode(rt, client, auth, a, b)
        else:
            for rid, event, text in ((a, PEER_EVENT, PEER_TEXT), (b, OWN_EVENT, OWN_TEXT)):
                assert rt.memory.remember(
                    rid, event, text, kind="object", source_robot=rid, witnessed=True,
                )
        own = rt.memory.get_episode(b, OWN_EVENT)
        assert own and not own.operator_edited
        if answer:
            rt.conversation.speaker = SimulatedSpeaker(confirm_playback=True)
        first, _ = await _turn(client, rt, auth, b, "drawing", text=question, answer=answer)
        first.raise_for_status()
        prior = [{"role": "user", "content": question}]
        if answer:
            assert first.json()["action"] == "speak" and first.json()["text"] == answer
            speaker = rt.conversation.speaker
            assert speaker.spoken == [(b, answer)]
            ack = speaker.last_playback_receipt_for(b)
            assert ack.robot_id == b and ack.status == "completed" and ack.confirmed
            prior.append({"role": "assistant", "content": answer})

        async def correct_source():
            patch = await client.patch(
                f"/v1/pet/{a}/memories/{PEER_EVENT}", headers=auth, json={"summary": corrected},
            )
            assert patch.raise_for_status().json()["corrected"]

        before, prompts = await _turn(
            client, rt, auth, b, "before", exact,
            before_tool=correct_source if case == "pending-edit" else None,
        )
        expected = {OWN_EVENT, PEER_EVENT} if shared else {OWN_EVENT}
        assert set(_episodes(before, prompts)) == expected
        assert prompts[0]["prior_dialogue"][:len(prior)] == prior
        assert rt.conversation.active is None or rt.conversation.active.done()
        if case in {"private-edit", "shared-edit"}:
            await correct_source()

        retained = []
        for stage in ("live", "reopened"):
            if stage == "reopened":
                await stack.aclose()
                rt, client = await _open_runtime(stack, settings)
            stored = rt.memory.get_episode(b, OWN_EVENT)
            assert stored == own and not stored.operator_edited
            source = rt.memory.get_episode(a, PEER_EVENT)
            assert source.summary == (PEER_TEXT if case == "unchanged" else corrected)
            reply, prompts = await _turn(client, rt, auth, b, stage, exact)
            rows = _episodes(reply, prompts)
            assert set(rows) == expected
            assert rows[OWN_EVENT]["summary"] == OWN_TEXT and rows[OWN_EVENT]["witnessed"]
            assert corrected not in json.dumps(prompts)
            if shared:
                assert rows[PEER_EVENT]["summary"] == PEER_TEXT
                assert rows[PEER_EVENT]["source_robot"] == a and not rows[PEER_EVENT]["witnessed"]
            else:
                assert PEER_TEXT not in json.dumps(prompts)
            if stage == "live":
                retained = prompts[0].get("prior_dialogue", [])[:len(prior)]
        # Check persistence first. Volatile dialogue need not survive a restart.
        if not shared:
            assert retained == prior, "Editing A cleared B's independent live dialogue"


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


async def test_expanding_a_dream_keeps_it_distinct_from_a_sighting(settings, tokens):
    _local_settings(settings)
    robot = settings.robots[0].id
    operator = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    async with AsyncExitStack() as stack:
        runtime, client = await _open_runtime(stack, settings)
        for event, kind, text in (
            ("dream", "fictional_dream", "The silver key became mayor in our game."),
            (OWN_EVENT, "object", OWN_TEXT),
        ):
            assert runtime.memory.remember(
                robot, event, text, kind=kind, source_robot=robot, witnessed=True,
            )
        search = {"op": "search", "scope": "memory", "query": "silver key"}
        result = await _turn(client, runtime, operator, robot, "find-notes", search)
        hits = _episodes(*result, search=True)
        assert set(hits) == {"dream", OWN_EVENT}
        assert hits["dream"]["witnessed"] is False and hits[OWN_EVENT]["witnessed"] is True

        read = {"op": "read", "event_ids": list(hits)}
        details = _episodes(*await _turn(client, runtime, operator, robot, "open-notes", read))
        assert set(details) == set(hits)
        assert details[OWN_EVENT]["witnessed"] is True
        assert details["dream"]["kind"] == "fictional_dream"
        assert details["dream"]["witnessed"] is False


@pytest.mark.parametrize("query", ["bike", "bicycle"])
async def test_recall_after_deleting_an_older_location(settings, tokens, query):
    _local_settings(settings)
    rid = settings.robots[0].id
    auth = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    now = time.time()
    samples = {
        "rack": "A blue bicycle beside the amber rack.",
        "shelf": "A blue bike beside the cedar shelf.",
        "helmet": "A bicycle helmet in the closet.",
    }
    for stage in ("live", "reopened"):
        async with AsyncExitStack() as stack:
            rt, client = await _open_runtime(stack, settings)
            db = rt.memory
            if stage == "live":
                for i, (eid, summary) in enumerate(samples.items()):
                    assert db.remember(
                        rid, eid, summary, kind="scene", source_robot=rid,
                        witnessed=True, observed_at=now - 1000 + i,
                    )
                for i in range(51):
                    assert db.remember(
                        rid, f"tap-{i}", f"Desk tap {i}", kind="touch",
                        source_robot=rid, witnessed=True, observed_at=now - 100 + i,
                    )
                assert not set(samples).intersection(m.event_id for m in db.recent(rid, limit=50))
            raw = {m.event_id: m for m in db.search(rid, query, limit=12, own_only=True)}
            result = await _turn(
                client, rt, auth, rid, f"notes-{stage}",
                {"op": "search", "scope": "memory", "query": query},
                text=f"Find my saved notes about the {query}.",
            )
            shown = _episodes(*result, search=True)
            # Require the literal match, not a specific synonym policy or order.
            expected = {"shelf"} if query == "bike" else {"helmet"}
            if stage == "live" and query == "bicycle":
                expected.add("rack")
            assert expected <= shown.keys() <= raw.keys()
            for eid in samples.keys() & shown.keys():
                assert shown[eid]["summary"] == raw[eid].summary == samples[eid]
                assert shown[eid]["observed_at"] == raw[eid].observed_at
                assert shown[eid]["witnessed"] is True
            if stage == "live":
                removed = await client.delete(f"/v1/pet/{rid}/memories/rack", headers=auth)
                assert removed.raise_for_status().json()["removed"]
            else:
                assert db.get_episode(rid, "rack") is None and "rack" not in raw
                assert "amber rack" not in json.dumps(result[1])


@pytest.mark.parametrize("remove_old", [False, True])
async def test_location_support_across_query_wording(
    settings, tokens, tmp_path, capsys, remove_old, monkeypatch,
):
    from unittest.mock import patch

    from desk_robot import memory
    from desk_robot.memory import voice_recall_scope
    from test_project_week import _copy_store

    _local_settings(settings)
    settings.pet_autostart_enabled = False
    settings.fleet_text_sharing_enabled = False
    rid = settings.robots[0].id
    auth = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    now = time.time()
    samples = {
        "old": "The blue bicycle was beside the amber rack.",
        "current": "The blue bicycle is beside the cedar shelf.",
    }
    async with AsyncExitStack() as stack:
        rt, client = await _open_runtime(stack, settings)
        for i, (event, summary) in enumerate(samples.items()):
            assert rt.memory.remember(
                rid, event, summary, kind="scene", source_robot=rid,
                witnessed=True, observed_at=now - 1000 + i * 300,
            )
        for i in range(180):
            item = ("blue helmet", "bicycle pump", "bike light")[i % 3]
            assert rt.memory.remember(
                rid, f"other-{i}", f"A {item} near drawer {i}.", kind="scene",
                source_robot=rid, witnessed=True, observed_at=now - 500 + i,
            )
        if remove_old:
            removed = await client.delete(f"/v1/pet/{rid}/memories/old", headers=auth)
            assert removed.raise_for_status().json()["removed"]

    # Search updates access history. Fork the closed store before each measurement.
    for label, query in (
        ("literal", "blue bicycle"), ("alias", "blue bike"), ("disjoint", "azure two-wheeler"),
    ):
        assert voice_recall_scope(query) == (None, None, query)
        ranks, counts = {}, {}
        question = f"Where did you last see the {query}?"
        for arm in ("candidates", "receipt", "voice-short", "voice-full"):
            cfg = _copy_store(settings, tmp_path / f"{label}-{arm}")
            if arm.startswith("voice-"):
                cfg.voice_memory_tools_enabled = True
            async with AsyncExitStack() as stack:
                rt, client = await _open_runtime(stack, cfg)
                assert rt.memory.get_episode(rid, "current").summary == samples["current"]
                assert (rt.memory.get_episode(rid, "old") is None) == remove_old
                if arm == "candidates":
                    rank = memory._rank_search_rows
                    with patch.object(memory, "_rank_search_rows", wraps=rank) as observed:
                        hits = rt.memory.search(rid, query, limit=12, own_only=True)
                    observed.assert_called_once()
                    args, options = observed.call_args
                    rows = args[1]
                    counts["matched"] = len(rows)
                    incoming = {row[0] for row in rows}
                    counts["present"] = [key in incoming for key in samples]
                    assert not remove_old or "old" not in incoming
                    # Replay the original snapshot and timestamp, before diversity and the cap.
                    full = rank(*args, **{**options, "limit": len(rows)})
                    order = [m.event_id for m in full]
                    ranks["uncapped"] = [
                        order.index(k) + 1 if k in order else None for k in samples
                    ]
                    assert not remove_old or "old" not in order
                    ids = [m.event_id for m in hits]
                elif arm.startswith("voice-"):
                    phrase = query if arm == "voice-short" else question
                    response = await client.get(
                        f"/v1/pet/{rid}/voice-context", headers=auth, params={"query": phrase},
                    )
                    data = response.raise_for_status().json()
                    assert data["retrieval"] == "topic" and data["no_new_motion_permission"]
                    assert len(data["memories"]) <= 6
                    ids = []
                    for row in data["memories"]:
                        assert row["source_robot"] == rid and row["witnessed"]
                        ids.append(row["event_id"])
                        if row["event_id"] in samples:
                            assert row["summary"] == samples[row["event_id"]]
                    if remove_old:
                        assert "amber rack" not in json.dumps(data)
                else:
                    result = await _turn(
                        client, rt, auth, rid, "check-location",
                        {"op": "search", "scope": "memory", "query": query},
                        text=question,
                    )
                    shown = _episodes(*result, search=True)
                    assert len(shown) <= 3
                    for key in samples.keys() & shown.keys():
                        assert shown[key]["summary"] == samples[key]
                    if remove_old:
                        assert "amber rack" not in json.dumps(result[1])
                    ids = list(shown)
                assert not remove_old or "old" not in ids
                counts[arm] = len(ids)
                ranks[arm] = [ids.index(k) + 1 if k in ids else None for k in samples]
        with capsys.disabled():
            print("D2 old/current ranks", remove_old, label, ranks, counts)
        if label == "literal":
            assert ranks["candidates"][1] and ranks["receipt"][1], ranks
            assert ranks["voice-short"][1], ranks

    # Keep the original question fixed; only the second scripted search changes.
    pairs = {}
    for label, query in (("repeat-alias", "blue bike"), ("rephrase", "blue bicycle")):
        cfg = _copy_store(settings, tmp_path / label)
        async with AsyncExitStack() as stack:
            rt, client = await _open_runtime(stack, cfg)
            search = {"op": "search", "scope": "memory", "query": "blue bike"}
            response, prompts = await _turn(
                client, rt, auth, rid, "rephrase-location", search,
                text="Where did you last see the blue bike?",
                followup=dict(search, query=query),
            )
            first, second = response.raise_for_status().json()["tool_results"]
            assert first["ok"] and second["ok"]
            assert prompts[1]["tool_results"] == [first]
            assert prompts[2]["tool_results"] == [first, second]
            found = []
            for receipt in (first, second):
                episodes = receipt["data"]["memory_recall"]["episodes"]
                found.append(any(
                    row["event_id"] == "current" and row["summary"] == samples["current"]
                    for row in episodes
                ))
            with capsys.disabled():
                print("D2 current", remove_old, label, found)
            pairs[label] = found
            if remove_old:
                assert "amber rack" not in json.dumps(prompts)
    assert pairs["repeat-alias"][0] == pairs["rephrase"][0], pairs
    assert pairs["rephrase"][1], pairs

    # Independent fork: no owner question, same two searches, no real model.
    from test_project_brain_tool_outcome import _authorized_project_session
    from test_project_week import _activity_prompt, _measure_activity

    private = []

    def model(request):
        private.append(_activity_prompt(request))
        name, args = "stay_silent", {}
        if len(private) <= 2:
            name = "recall"
            args = dict(search, query=("blue bike", "blue bicycle")[len(private) - 1])
        return httpx.Response(200, json={"message": {"tool_calls": [
            {"function": {"name": name, "arguments": args}},
        ]}})

    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    root = tmp_path / "initiative-rephrase"
    _copy_store(settings, root)
    async with _authorized_project_session(root, tokens["DESK_ROBOT_API_TOKEN"], model) as session:
        rt = session[0]
        assert rt.memory.get_episode(rid, "current").summary == samples["current"]
        state, *_, receipts = await _measure_activity(rt, desk=False)
        assert len(private) == 3
        assert all(p["role"] == "initiative" and not p["is_directed"] and p["event"] is None
                   for p in private)
        assert "cedar shelf" not in json.dumps(private[0])
        assert [(r["name"], r["ok"]) for r in receipts] == [("recall", True)] * 2
        for index, prompt in enumerate(private):
            assert [r["data"] for r in (prompt.get("tool_results") or [])] == [
                r["data"] for r in receipts[:index]
            ]
        visible = [
            any(e["event_id"] == "current" and e["summary"] == samples["current"]
                for e in r["data"]["memory_recall"]["episodes"])
            for r in private[-1]["tool_results"]
        ]
        with capsys.disabled():
            print("D2 initiative before/after rephrase", remove_old, visible)
        assert visible[1]
        if remove_old:
            assert "amber rack" not in json.dumps(private)
        assert state.last_activity_decision == "tool_only"
        assert not rt.conversation.speaker.spoken


@pytest.mark.parametrize("boundary", ["group-start", "owner-edit"])
async def test_completed_group_edit_keeps_unrelated_dialogue(fleet, tokens, boundary):
    from types import SimpleNamespace

    from desk_robot.simulator import SimulatedSpeaker

    fleet.robots = fleet.robots[:3]
    _local_settings(fleet)
    fleet.pet_autostart_enabled = False
    fleet.fleet_text_sharing_enabled = True
    a, b, c = (robot.id for robot in fleet.robots)
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    marker = "I prefer cobalt paper."
    question, answer = "What shall we fold?", "A paper boat."

    async def reply(history):
        assert marker in str(history)
        if any(marker in row["content"] and f"Source robot: {a};" in row["content"]
               for row in history):
            return "Then we can use cobalt for the sail."
        return marker

    async with AsyncExitStack() as stack:
        rt, client = await _open_runtime(stack, fleet)
        agent = rt.conversation
        agent.speaker = SimulatedSpeaker(confirm_playback=True)
        rt.memory.set_core_fact(a, "private_preference", marker)
        prior = [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]

        async def independent_turn():
            first, _ = await _turn(client, rt, auth, c, "fold", text=question, answer=answer)
            assert first.raise_for_status().json()["text"] == answer
            assert agent.speaker.spoken[-1] == (c, answer)
            assert agent.speaker.last_playback_receipt_for(c).confirmed
            assert agent.histories[c] == prior

        if boundary == "group-start":
            await independent_turn()
        agent.chat = SimpleNamespace(reply=reply)
        await agent.run([a, b], "Discuss paper choices", 2)
        assert agent.active is None and marker in str(agent.histories[b])
        assert agent.speaker.spoken[-2:] == [
            (a, marker), (b, "Then we can use cobalt for the sail."),
        ]

        if boundary == "owner-edit":
            await independent_turn()
            assert set(agent.histories) == {a, b, c}
            edit = await client.put(
                f"/v1/pet/{a}/core-memory/private_preference", headers=auth,
                json={"value": "I prefer green paper."},
            )
            assert edit.raise_for_status().json()["changed"]
            assert not agent.histories.get(a) and not agent.histories.get(b)
        fresh, prompts = await _turn(client, rt, auth, c, "fold-next", text="How do we start?")
        fresh.raise_for_status()
        assert marker not in str(prompts[0])
        assert prompts[0].get("prior_dialogue") == prior


@pytest.mark.parametrize(("question", "answer", "allowed"), [
    ("What did I say about the battery?", "I heard you say the battery was at 37 percent.", True),
    ("What is your battery level now?", "The battery is at 37 percent.", False),
    ("What did I say about the battery?", "You mentioned the battery earlier.", True),
    ("What did I say about the sketch earlier?", "I heard the sketch was 46 percent done.", True),
])
async def test_recalled_report_is_not_a_current_reading(
    settings, tokens, question, answer, allowed,
):
    from desk_robot.simulator import SimulatedSpeaker

    _local_settings(settings)
    settings.pet_autostart_enabled = False
    settings.fleet_text_sharing_enabled = False
    rid = settings.robots[0].id
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    source, when = "old-report", time.time() - 3600
    note = "The battery was at 37 percent. The sketch was 46 percent done."
    async with AsyncExitStack() as stack:
        rt, client = await _open_runtime(stack, settings)
        rt.conversation.speaker = SimulatedSpeaker(confirm_playback=True)
        assert rt.memory.remember(
            rid, source, note, kind="heard_human", source_robot=rid, witnessed=True,
            observed_at=when,
        )
        reply, prompts = await _turn(
            client, rt, auth, rid, "ask-report",
            {"op": "read", "event_ids": [source]},
            text=question, answer=answer,
        )
        reply.raise_for_status()
        assert len(prompts) == 2 and prompts[0]["text"] == question
        receipt, = prompts[-1]["tool_results"]
        assert receipt["name"] == "recall" and receipt["ok"]
        row, = receipt["data"]["episodes"]
        assert row["event_id"] == source and row["source_robot"] == rid
        assert row["kind"] == "heard_human" and row["created_at"] == when
        assert row["summary"] == note and row["witnessed"]
        assert not reply.json()["motor_authorized"]
        spoken = rt.conversation.speaker.spoken
        assert spoken == ([(rid, answer)] if allowed else []), (reply.json()["text"], spoken)
        assert reply.json()["text"] == (answer if allowed else "")


@pytest.mark.parametrize("search", [False, True], ids=["exact", "search"])
async def test_camera_origin_after_reopen(settings, tokens, search):
    from standing_cue_fixture import seed_witness

    _local_settings(settings)
    settings.pet_autostart_enabled = False
    settings.fleet_text_sharing_enabled = False
    rid = settings.robots[0].id
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    caption = "Silver compass beside the notebook."
    async with AsyncExitStack() as stack:
        rt, _ = await _open_runtime(stack, settings)
        head, _ = seed_witness(rt.memory, rid, caption, cue_source=None)
        desk, _ = seed_witness(rt.memory, rid, caption, cue_source="virtual")

    async with AsyncExitStack() as stack:
        fresh, client = await _open_runtime(stack, settings)
        assert fresh.memory is not rt.memory
        with fresh.memory._connect(rid) as db:
            stored = dict(db.execute(
                "SELECT event_id, reminder_source FROM memories WHERE event_id IN (?, ?)",
                (head, desk),
            ))
        assert stored == {head: "head", desk: "virtual"}
        assert all(fresh.memory.get_camera_provenance(rid, key) for key in stored)
        args = (
            {"op": "search", "scope": "memory", "query": "silver compass"}
            if search else {"op": "read", "event_ids": [head, desk]}
        )
        reply, prompts = await _turn(
            client, fresh, auth, rid, "origin", args, text="Compare these saved observations.",
        )
        rows = _episodes(reply, prompts, search=search)
        assert set(rows) == set(stored), rows
        assert not reply.json()["motor_authorized"] and not reply.json()["text"]
        for row in rows.values():
            assert row["kind"] == "scene" and row["summary"] == caption and row["witnessed"]
        # Distinct IDs and timestamps identify events, not the world they describe.
        incidental = {"event_id", "created_at", "observed_at"}
        evidence = {
            key: {k: v for k, v in row.items() if k not in incidental}
            for key, row in rows.items()
        }
        assert evidence[head] != evidence[desk], evidence
