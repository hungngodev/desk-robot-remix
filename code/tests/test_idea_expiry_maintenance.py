"""Real accepted local/idle expiry work is bounded, off-loop, and source-independent."""

import asyncio
import json
import threading
import time
from contextlib import contextmanager

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from test_idea_expiry_ownership import (
    RID,
    URL,
    _held_reminder_cancel,
    _idea,
    _idea_state,
    _reminder,
    _runtime,
    _until,
)
from test_phase7_virtual_sessions import _make_settings, _set_env_tokens


def _context(request):
    assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
    return json.loads(
        next(
            row["content"]
            for row in reversed(json.loads(request.content)["messages"])
            if row["role"] == "user"
        )
    )


def _silent():
    return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})


def _tools(*calls):
    return httpx.Response(200, json={"message": {"content": "", "tool_calls": calls}})


def _call(cid, name, **arguments):
    return {"id": cid, "function": {"name": name, "arguments": arguments}}


async def _listening(rt):
    voice = MacVoice(rt, lambda _command: None)
    voice.attach()
    await voice.event(
        {"event": "mic", "status": "listening", "epoch": rt.virtual_media.status(RID)["mic_epoch"]}
    )
    return voice


@pytest.mark.parametrize("kind", ["directed", "optional-sound", "natural-idle"])
async def test_due_maintenance_keeps_actual_stop_responsive(tmp_path, tokens, monkeypatch, kind):
    contexts, calls, gaps, timing = [], [], [], {}
    release_model = asyncio.Event()

    async def provider(request):
        contexts.append(_context(request))
        await release_model.wait()
        return _silent()

    async with _runtime(tmp_path, tokens, monkeypatch, provider, activity_interval_s=5) as (
        rt,
        api,
    ):
        unrelated = await _reminder(api)
        expired = await _idea(api, "Synthetic due notebook idea", 0.08)
        current = await _idea(api, "Synthetic independent current thought")
        due_intent = None
        if kind == "natural-idle":
            due_intent = (
                (
                    await api.post(
                        URL + "/reminders",
                        json={
                            "trigger_kind": "observation",
                            "trigger_query": "blue cup",
                            "message": "Synthetic time-limited cue",
                            "deadline_at": time.time() + 0.1,
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
        await asyncio.sleep(0.12)
        original_connect = rt.memory._connect
        original_cancel = rt.memory.cancel_standing_intent
        original_ideas, original_intents = rt.memory.expire_ideas, rt.memory.expire_due_intents
        armed, begin, locked, release, entered = (threading.Event() for _ in range(5))
        owner = threading.local()
        loop = asyncio.get_running_loop()
        stop_task = None
        main = threading.get_ident()

        @contextmanager
        def hold_connection(robot, *args, **kwargs):
            with original_connect(robot, *args, **kwargs) as db:
                yield db
                if getattr(owner, "cancel", False) and db.in_transaction:
                    assert db.execute(
                        "SELECT state FROM standing_intents WHERE id=?", (unrelated["id"],)
                    ).fetchone() == ("canceled",)
                    locked.set()
                    assert release.wait(4)

        def hold_cancel(*args, **kwargs):
            owner.cancel = True
            armed.set()
            assert begin.wait(12)
            try:
                return original_cancel(*args, **kwargs)
            finally:
                owner.cancel = False

        def observe(method, name, *args, **kwargs):
            calls.append((name, threading.get_ident()))
            if not entered.is_set() and name == ("intents" if kind == "natural-idle" else "ideas"):
                # Start the genuine competing authorized transaction at the
                # actual maintenance entry (including the legal idle wake).
                begin.set()
                assert locked.wait(2)
                timing["entered"] = time.monotonic()
                entered.set()
            result = method(*args, **kwargs)
            timing[name + "_finished"] = time.monotonic()
            return result

        monkeypatch.setattr(rt.memory, "_connect", hold_connection)
        monkeypatch.setattr(rt.memory, "cancel_standing_intent", hold_cancel)
        monkeypatch.setattr(
            rt.memory, "expire_ideas", lambda *a, **k: observe(original_ideas, "ideas", *a, **k)
        )
        monkeypatch.setattr(
            rt.memory,
            "expire_due_intents",
            lambda *a, **k: observe(original_intents, "intents", *a, **k),
        )

        async def stop():
            (await api.post(f"/v1/robots/{RID}/stop")).raise_for_status()
            timing["stop_ack"] = time.monotonic()

        def queue_stop():
            if not entered.wait(12):
                release.set()
                return
            timing["stop_queued"] = time.monotonic()

            def schedule():
                nonlocal stop_task
                stop_task = asyncio.create_task(stop())

            loop.call_soon_threadsafe(schedule)
            time.sleep(0.65)
            timing["writer_release"] = time.monotonic()
            release.set()
            loop.call_soon_threadsafe(release_model.set)

        async def heartbeat():
            last = time.monotonic()
            while True:
                await asyncio.sleep(0.01)
                now = time.monotonic()
                gaps.append(now - last)
                last = now

        voice = await _listening(rt) if kind != "directed" else None
        writer = asyncio.create_task(api.delete(URL + "/reminders/" + unrelated["id"]))
        pulse = asyncio.create_task(heartbeat())
        thread = threading.Thread(target=queue_stop, daemon=True)
        thread.start()
        work = None
        try:
            await _until(armed.is_set)
            if kind == "directed":
                work = asyncio.create_task(
                    api.post(
                        URL + "/turn",
                        json={
                            "event_id": "current-true-due-turn",
                            "text": "What ideas are active?",
                        },
                    )
                )
            else:
                started = time.monotonic()
                assert (await api.post(URL + "/start")).raise_for_status().json()["enabled"]
                if kind == "optional-sound":
                    await _until(lambda: rt.pet.states[RID].last_safety_ready is True)
                    cue = (
                        (
                            await api.post(
                                URL + "/sound-event",
                                json={
                                    "kind": "sound_clap",
                                    "description": "Operator reports a notebook clap.",
                                },
                            )
                        )
                        .raise_for_status()
                        .json()
                    )
                    assert cue["admitted"]
                    await _until(lambda: RID in rt.pet._speech_tasks)
                    work = rt.pet._speech_tasks[RID]
            await _until(entered.is_set, 8)
            if kind == "natural-idle":
                assert timing["entered"] - started >= 4.8
            await _until(lambda: stop_task is not None and stop_task.done(), 4)
            await stop_task
            assert (await writer).raise_for_status().json()["state"] == "canceled"
            await _until(lambda: "ideas_finished" in timing)
            if work is not None:
                await asyncio.wait_for(asyncio.gather(work, return_exceptions=True), 4)
            assert _idea_state(rt.memory, RID, expired["id"]) == "expired"
            assert _idea_state(rt.memory, RID, current["id"]) == "active"
            if due_intent is not None:
                assert rt.memory.get_standing_intent(due_intent["id"]).state == "expired"
            assert all(thread_id != main for _, thread_id in calls)
            assert timing["stop_ack"] < timing["writer_release"] and max(gaps) < 0.25
            assert not contexts and not rt.coordinator.has_motion_authority(RID)
        finally:
            begin.set()
            release.set()
            release_model.set()
            tasks = [t for t in (writer, pulse, work, stop_task) if t is not None]
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.to_thread(thread.join, 1)
            if voice is not None:
                await voice.close()


async def test_one_accepted_local_turn_not_one_expiry_per_model_round(
    tmp_path, tokens, monkeypatch
):
    contexts, expiry = [], []

    async def provider(request):
        contexts.append(_context(request))
        if len(contexts) < 3:
            return _tools(_call(f"actual-job-{len(contexts)}", "inspect", target="pickup_status"))
        return _silent()

    async with _runtime(tmp_path, tokens, monkeypatch, provider) as (rt, api):
        old = await _idea(api, "Synthetic soon-expired", 0.08)
        active = await _idea(api, "Synthetic current thought")
        await asyncio.sleep(0.12)
        original = rt.memory.expire_ideas

        def observe(*args, **kwargs):
            expiry.append(threading.get_ident())
            return original(*args, **kwargs)

        monkeypatch.setattr(rt.memory, "expire_ideas", observe)
        result = (
            (
                await api.post(
                    URL + "/turn",
                    json={
                        "event_id": "real-three-local-rounds",
                        "text": "What active ideas are here and is there a pickup job?",
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        assert result["action"] == "silence" and not result["motor_authorized"]
        assert len(contexts) == 3 and all(
            [e["id"] for e in c["ideas"]] == [active["id"]] for c in contexts
        )
        assert _idea_state(rt.memory, RID, old["id"]) == "expired"
        assert len(expiry) == 1 and expiry[0] != threading.get_ident()


async def test_optional_capacity_refusal_still_enforces_idea_ttl(tmp_path, tokens, monkeypatch):
    contexts, expiry, receipts = [], [], []
    old = live = None

    async def provider(request):
        ctx = _context(request)
        contexts.append(ctx)
        if not ctx.get("tool_results"):
            assert [entry["id"] for entry in ctx["ideas"]] == [live["id"]]
            return _tools(
                _call("retire-expired-explicit", "idea", op="retire", idea_id=old["id"]),
                _call("retire-current-explicit", "idea", op="retire", idea_id=live["id"]),
            )
        receipts.extend(ctx["tool_results"])
        return _silent()

    async with _runtime(tmp_path, tokens, monkeypatch, provider) as (rt, api):
        old = await _idea(api, "Synthetic old explicit idea", 0.08)
        await _idea(api, "Synthetic independent expired idea", 0.08)
        live = await _idea(api, "Synthetic live explicit idea")
        await asyncio.sleep(0.12)
        original = rt.memory.expire_ideas

        def observe(*args, **kwargs):
            expiry.append(threading.get_ident())
            return original(*args, **kwargs)

        monkeypatch.setattr(rt.memory, "expire_ideas", observe)
        release = threading.Event()
        lane = rt.conversation.memory_admission
        capacity = lane._per_robot_optional_limit
        entered = [threading.Event() for _ in range(capacity)]

        def independent_write(index):
            entered[index].set()
            assert release.wait(4)
            rt.memory.remember(
                RID,
                f"independent-optional-owner-{index}",
                "Synthetic independent retained statement",
                kind="own_utterance",
                source_robot=RID,
                witnessed=True,
                observed_at=time.time(),
            )

        jobs = [
            asyncio.create_task(
                lane.submit_optional(
                    request_id=f"independent-optional-owner-{index}",
                    robot_id=RID,
                    source="test-existing-optional-worker",
                    kind="own_utterance",
                    consent_epoch=0,
                    observed_at=time.monotonic(),
                    write=lambda index=index: independent_write(index),
                    coalescable=False,
                )
            )
            for index in range(capacity)
        ]
        try:
            await _until(lambda: all(event.is_set() for event in entered))
            before = lane.metrics()
            assert before["pending_count"] >= capacity
            result = (
                (
                    await api.post(
                        URL + "/turn",
                        json={
                            "event_id": "real-explicit-ttl-under-quota",
                            "text": "Retire the exact old idea and the current live idea.",
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
            assert result["action"] == "silence" and result["tool_results"] == receipts
            assert receipts[0]["ok"] and receipts[0]["data"] == {
                "retired": False,
                "idea_id": old["id"],
                "state": None,
            }
            assert receipts[1]["ok"] and receipts[1]["data"] == {
                "retired": True,
                "idea_id": live["id"],
                "state": "dismissed",
            }
            assert _idea_state(rt.memory, RID, old["id"]) == "expired"
            assert _idea_state(rt.memory, RID, live["id"]) == "dismissed"
            after = lane.metrics()
            assert not expiry and after["dropped_optional_counts"].get(RID, 0) > before[
                "dropped_optional_counts"
            ].get(RID, 0)
            assert len(contexts) == 2 and not contexts[1].get("ideas")
        finally:
            release.set()
            actual = await asyncio.wait_for(asyncio.gather(*jobs), 4)
            assert all(receipt.committed for receipt in actual)


async def test_no_due_current_model_and_stop_before_required_writer_release(
    tmp_path, tokens, monkeypatch
):
    contexts, calls = [], []
    model_entered, model_release = asyncio.Event(), asyncio.Event()
    active = None

    async def provider(request):
        ctx = _context(request)
        contexts.append(ctx)
        assert [idea["id"] for idea in ctx["ideas"]] == [active["id"]]
        model_entered.set()
        await model_release.wait()
        return _tools(
            _call("late-stale-save", "idea", op="save", summary="Obsolete synthetic successor")
        )

    async with _runtime(tmp_path, tokens, monkeypatch, provider) as (rt, api):
        active = await _idea(api, "Synthetic independent current thought")
        intent = await _reminder(api)
        expire = rt.memory.expire_ideas

        def observe(*args, **kwargs):
            value = expire(*args, **kwargs)
            calls.append((threading.get_ident(), value))
            return value

        monkeypatch.setattr(rt.memory, "expire_ideas", observe)
        async with _held_reminder_cancel(rt, api, monkeypatch, intent["id"]) as (release, writer):
            current = asyncio.create_task(
                api.post(
                    URL + "/turn",
                    json={
                        "event_id": "no-due-current-with-required-writer",
                        "text": "What should we do with my ideas?",
                    },
                )
            )
            try:
                await asyncio.wait_for(model_entered.wait(), 2)
                assert not release.is_set() and not writer.done() and not current.done()
                assert len(calls) == 1 and calls[0][0] != threading.get_ident() and calls[0][1] == 0
                (await asyncio.wait_for(api.post(f"/v1/robots/{RID}/stop"), 2)).raise_for_status()
                assert not release.is_set()
                release.set()
                model_release.set()
                result = (await asyncio.wait_for(current, 3)).raise_for_status().json()
                assert result["action"] == "silence" and not result["tool_results"]
                assert [idea.id for idea in rt.memory.list_active_ideas(RID)] == [active["id"]]
                assert len(contexts) == 1 and not rt.coordinator.has_motion_authority(RID)
            finally:
                release.set()
                model_release.set()
                await asyncio.gather(current, return_exceptions=True)


@pytest.mark.parametrize("matching", [True, False], ids=["exact-source", "unrelated-source"])
async def test_actual_due_commit_pending_receipt_and_linked_forget(
    tmp_path, tokens, monkeypatch, matching
):
    contexts, calls = [], []
    ready, release = threading.Event(), threading.Event()
    a, d, fresh = (
        "current-source-held-expiry",
        "unrelated-source-held-expiry",
        "fresh-after-held-expiry",
    )

    async def provider(request):
        contexts.append(_context(request))
        return _silent()

    async with _runtime(tmp_path, tokens, monkeypatch, provider) as (rt, api):
        due = await _idea(api, "Synthetic independent due idea", 0.08)
        linked = {}
        for source in (a, d):
            linked[source] = (
                (
                    await api.post(
                        URL + "/ideas",
                        json={
                            "summary": f"Synthetic independently authorized {source}",
                            "source_event_id": source,
                            "ttl_s": 600,
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
        await asyncio.sleep(0.12)
        original = rt.memory.expire_ideas
        main = threading.get_ident()

        def hold_commit(*args, **kwargs):
            result = original(*args, **kwargs)
            calls.append((threading.get_ident(), result))
            if not ready.is_set():
                assert threading.get_ident() != main and result == 1
                ready.set()
                assert release.wait(5)
            return result

        monkeypatch.setattr(rt.memory, "expire_ideas", hold_commit)

        async def ask(event):
            return (
                (
                    await api.post(
                        URL + "/turn",
                        json={"event_id": event, "text": "What ideas are active now?"},
                    )
                )
                .raise_for_status()
                .json()
            )

        owner = asyncio.create_task(ask(a))
        waiter = None
        try:
            await _until(ready.is_set)
            assert not contexts and _idea_state(rt.memory, RID, due["id"]) == "expired"
            waiter = asyncio.create_task(ask(a))
            await _until(
                lambda: getattr(rt.pet._turn_replies[RID].pending.get(a), "waiter_count", 0) > 0
            )
            source = a if matching else d
            other = d if matching else a
            result = (
                (await api.post(URL + "/forget", json={"event_ids": [source]}))
                .raise_for_status()
                .json()
            )
            assert result["ideas_deleted"] == 1 and result["local_only"]
            with rt.memory._connect(RID) as db:
                assert (
                    db.execute(
                        "SELECT id FROM short_lived_ideas WHERE id=?", (linked[source]["id"],)
                    ).fetchone()
                    is None
                )
            assert _idea_state(rt.memory, RID, linked[other]["id"]) == "active"
            if matching:
                retired = await asyncio.wait_for(asyncio.shield(waiter), 2)
                assert (
                    retired["action"] == "silence"
                    and not retired["text"]
                    and not retired["tool_results"]
                )
            else:
                assert not waiter.done()
            assert not contexts
            release.set()
            first, second = await asyncio.wait_for(asyncio.gather(owner, waiter), 4)
            assert first["action"] == second["action"] == "silence"
            assert not first["tool_results"] and not second["tool_results"]
            assert len(contexts) == (0 if matching else 1)
            if not matching:
                assert [row["id"] for row in contexts[0]["ideas"]] == [linked[a]["id"]]
            replay = await ask(a)
            assert replay["action"] == "silence" and not replay["tool_results"]
            assert len(contexts) == (0 if matching else 1)
            assert (await ask(fresh))["action"] == "silence"
            assert [row["id"] for row in contexts[-1]["ideas"]] == [linked[other]["id"]]
            assert len(contexts) == (1 if matching else 2)
            assert not rt.coordinator.has_motion_authority(RID)
        finally:
            release.set()
            tasks = [t for t in (owner, waiter) if t is not None]
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.parametrize("newer", [True, False], ids=["newer-human", "no-newer-human"])
async def test_original_idle_offer_survives_only_without_newer_human(
    tmp_path, tokens, monkeypatch, newer
):
    contexts, calls = [], []
    ready, release, completed = threading.Event(), threading.Event(), asyncio.Event()

    async def provider(request):
        contexts.append(_context(request))
        return _silent()

    async with _runtime(tmp_path, tokens, monkeypatch, provider, activity_interval_s=5) as (
        rt,
        api,
    ):
        expired = await _idea(api, "Synthetic due idle idea", 0.08)
        active = await _idea(api, "Synthetic independent current thought")
        expire, reconsider = rt.memory.expire_ideas, rt.pet._reconsider_activity
        main = threading.get_ident()

        def observe_expire(*args, **kwargs):
            result = expire(*args, **kwargs)
            calls.append((time.monotonic(), threading.get_ident(), result))
            if not ready.is_set():
                assert threading.get_ident() != main and result == 1
                ready.set()
                assert release.wait(5)
            return result

        async def observe_reconsider():
            try:
                return await reconsider()
            finally:
                completed.set()

        monkeypatch.setattr(rt.memory, "expire_ideas", observe_expire)
        monkeypatch.setattr(rt.pet, "_reconsider_activity", observe_reconsider)
        voice = await _listening(rt)
        try:
            started = time.monotonic()
            assert (await api.post(URL + "/start")).raise_for_status().json()["enabled"]
            await _until(ready.is_set, 8)
            assert calls[0][0] - started >= 4.8 and not contexts and not completed.is_set()
            assert _idea_state(rt.memory, RID, expired["id"]) == "expired"
            prior = rt.pet.turn_states[RID].generation
            if newer:
                result = (
                    (
                        await api.post(
                            URL + "/turn",
                            json={
                                "event_id": "newer-human-while-idle-expiry-owned",
                                "text": "What ideas are active right now?",
                            },
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                assert result["action"] == "silence" and rt.pet.turn_states[RID].generation > prior
                assert (
                    len(contexts) == 1 and contexts[0]["role"] == "human" and not completed.is_set()
                )
            release.set()
            await _until(completed.is_set)
            task = rt.pet._speech_tasks.get(RID)
            if task is not None:
                await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 3)
            if not newer:
                await _until(lambda: bool(contexts), 2)
            assert len(contexts) == 1 and (contexts[0]["role"] == "human") is newer
            if not newer:
                assert contexts[0]["role"] == "initiative" and contexts[0]["event"] is None
                assert not contexts[0]["is_directed"]
            assert [idea.id for idea in rt.memory.list_active_ideas(RID)] == [active["id"]]
            assert not rt.coordinator.has_motion_authority(RID)
        finally:
            release.set()
            await voice.close()
            await rt.memory_admission.drain()


async def test_direct_idea_delete_detached_waiter_keeps_required_owner(
    tmp_path, tokens, monkeypatch
):
    async with _runtime(tmp_path, tokens, monkeypatch) as (rt, api):
        idea = await _idea(api, "Synthetic exact manual retirement")
        other = await _idea(api, "Synthetic independent idea")
        entered, release = threading.Event(), threading.Event()
        actual = rt.memory.dismiss_idea

        def hold(*args, **kwargs):
            assert args[0] == idea["id"] and kwargs["robot_id"] == RID
            entered.set()
            assert release.wait(4)
            return actual(*args, **kwargs)

        monkeypatch.setattr(rt.memory, "dismiss_idea", hold)
        request = asyncio.create_task(api.delete(URL + "/ideas/" + idea["id"]))
        drain = None
        try:
            await _until(entered.is_set)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            assert rt._has_pending_memory_mutations() and not rt._has_pending_memory_mutations(RID)
            drain = asyncio.create_task(rt._drain_operator_memory_mutations())
            await asyncio.sleep(0)
            assert not drain.done()
            release.set()
            await asyncio.wait_for(drain, 3)
            assert not rt._has_pending_memory_mutations()
            assert _idea_state(rt.memory, RID, idea["id"]) == "dismissed"
            assert _idea_state(rt.memory, RID, other["id"]) == "active"
            assert (await api.delete(URL + "/ideas/" + idea["id"])).status_code == 404
        finally:
            release.set()
            await asyncio.gather(
                request, *(t for t in (drain,) if t is not None), return_exceptions=True
            )


@pytest.mark.parametrize(
    "newer", [RID, "robot-02", None], ids=["selected-pet-human", "other-pet-human", "no-human"]
)
async def test_actual_original_fleet_wake_human_priority(tmp_path, monkeypatch, newer):
    peer_id = "robot-02"
    token, _ = _set_env_tokens(monkeypatch)
    cfg = _make_settings(tmp_path, two_pets=True)
    cfg = type(cfg).model_validate(
        {
            **cfg.model_dump(),
            "virtual_interactive": False,
            "chat_backend": "local_model",
            "speaker_backend": "simulated",
            "pet_autostart_enabled": False,
            "camera_enabled": False,
            "pet_activity_min_interval_seconds": 5.0,
            "pet_activity_max_interval_seconds": 5.0,
            "pet_quiet_hours": None,
        }
    )
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    app = create_app(cfg)
    contexts = []
    entered = threading.Event()
    release = threading.Event()
    finished = asyncio.Event()

    async def provider(request):
        contexts.append(_context(request))
        return _silent()

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as model,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            trust_env=False,
            headers={"Authorization": "Bearer " + token},
        ) as api,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = model
        expired = (
            (
                await api.post(
                    f"/v1/pet/{RID}/ideas",
                    json={"summary": "Synthetic due idea for first pet", "ttl_s": 0.08},
                )
            )
            .raise_for_status()
            .json()
        )
        peer = (
            (
                await api.post(
                    f"/v1/pet/{peer_id}/ideas",
                    json={"summary": "Synthetic independent peer thought", "ttl_s": 600},
                )
            )
            .raise_for_status()
            .json()
        )
        actual = rt.memory.expire_ideas
        reconsider = rt.pet._reconsider_activity
        main = threading.get_ident()

        def hold(robot, *a, **k):
            value = actual(robot, *a, **k)
            if robot == RID and not entered.is_set():
                assert threading.get_ident() != main and value == 1
                entered.set()
                assert release.wait(5)
            return value

        async def observe():
            try:
                return await reconsider()
            finally:
                finished.set()

        monkeypatch.setattr(rt.memory, "expire_ideas", hold)
        monkeypatch.setattr(rt.pet, "_reconsider_activity", observe)
        try:
            begin = time.monotonic()
            for rid in (RID, peer_id):
                assert (await api.post(f"/v1/pet/{rid}/start")).raise_for_status().json()["enabled"]
            await _until(entered.is_set, 9)
            assert time.monotonic() - begin >= 4.8 and not contexts and not finished.is_set()
            assert _idea_state(rt.memory, RID, expired["id"]) == "expired"
            if newer:
                gen = rt.pet.turn_states[newer].generation
                result = (
                    (
                        await api.post(
                            f"/v1/pet/{newer}/turn",
                            json={
                                "event_id": "actual-newer-human-during-old-fleet-wake",
                                "text": "What ideas do I have now?",
                            },
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                assert result["action"] == "silence" and rt.pet.turn_states[newer].generation > gen
                assert (
                    not finished.is_set() and len(contexts) == 1 and contexts[0]["role"] == "human"
                )
            release.set()
            await _until(finished.is_set)
            tasks = [
                task
                for task in rt.pet._speech_tasks.values()
                if task is not None and not task.done()
            ]
            if tasks:
                await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 3)
            if newer is None:
                await _until(lambda: bool(contexts), 2)
            assert len(contexts) == 1
            assert contexts[0]["robot_id"] == (newer or RID)
            assert (contexts[0]["role"] == "human") is (newer is not None)
            assert [idea.id for idea in rt.memory.list_active_ideas(peer_id)] == [peer["id"]]
            assert not any(rt.coordinator.has_motion_authority(rid) for rid in (RID, peer_id))
        finally:
            release.set()
            await rt.memory_admission.drain()
