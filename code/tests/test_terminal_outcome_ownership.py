"""Actual response settlement, optional diagnostic capacity, and native outcome timing."""

import asyncio
import base64
import json
import sqlite3
import threading
import time
import wave
from contextlib import closing
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.mac_voice import MacVoice
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker

RID, PEER = "robot-01", "robot-02"
API = f"/v1/pet/{RID}"


@pytest.mark.parametrize("disruption", ["healthy", "stop", "forget", "cancel", "locked_stop"])
async def test_actual_terminal_owner_after_completed_effect(
    tmp_path,
    tokens,
    monkeypatch,
    disruption,
):
    EVENT = "directed-terminal-owned-effect"
    QUESTION = "Please correct my one reminder."
    MESSAGE = "Pack the corrected notebook."
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
            "pet_quiet_hours": None,
            "pet_autostart_enabled": False,
        },
    )
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    app = create_app(cfg)
    intent_id = None
    trace, records = [], []
    entered, release, returned = threading.Event(), threading.Event(), threading.Event()
    owner_thread = threading.get_ident()
    model_ready, model_release = asyncio.Event(), asyncio.Event()

    async def planner(request):
        assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
        data = json.loads(request.content)
        context = json.loads(
            next(row["content"] for row in reversed(data["messages"]) if row["role"] == "user")
        )
        assert context["text"] == QUESTION
        trace.append(bool(context.get("tool_results")))
        if not context.get("tool_results"):
            decision = {
                "action": "tool",
                "text": "",
                "tool_calls": [
                    {
                        "name": "remind",
                        "arguments": {
                            "op": "update",
                            "intent_id": intent_id,
                            "message": MESSAGE,
                        },
                    },
                ],
            }
        else:
            (receipt,) = context["tool_results"]
            assert receipt["ok"]
            if disruption == "locked_stop":
                model_ready.set()
                await model_release.wait()
            decision = {"action": "silence", "text": "", "tool_calls": []}
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(planner), trust_env=False) as provider,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
            trust_env=False,
        ) as user,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = provider
        memory = rt.memory
        original = memory.record_outcome

        def held(*args, **kwargs):
            if kwargs.get("event_id") != EVENT:
                return original(*args, **kwargs)
            records.append(threading.get_ident())
            entered.set()
            try:
                if disruption != "locked_stop":
                    assert release.wait(4), "Actual terminal worker did not release"
                return original(*args, **kwargs)
            finally:
                returned.set()

        monkeypatch.setattr(memory, "record_outcome", held)

        async def post(route, body=None):
            return (await user.post(API + route, json=body)).raise_for_status().json()

        body = {"event_id": EVENT, "text": QUESTION}
        origin = duplicate = None
        db = timer = heartbeat = None
        watchdog = threading.Timer(4.5, release.set)
        try:
            await post("/start")
            saved = await post(
                "/reminders",
                {
                    "trigger_kind": "observation",
                    "trigger_query": "a clap",
                    "message": "Pack the old notebook.",
                },
            )
            intent_id = saved["id"]
            if disruption == "forget":
                assert memory.remember(
                    RID,
                    EVENT,
                    "An earlier synthetic related human observation.",
                    kind="heard_human",
                    source_robot=RID,
                    witnessed=True,
                )
            watchdog.start()
            origin = asyncio.create_task(post("/turn", body))
            if disruption == "locked_stop":
                await asyncio.wait_for(model_ready.wait(), 2)
                db = sqlite3.connect(memory.root / f"{RID}.sqlite3", check_same_thread=False)
                db.execute("BEGIN IMMEDIATE")
                timer = threading.Timer(0.6, db.rollback)
                timer.start()
                model_release.set()
            assert await asyncio.to_thread(entered.wait, 2)
            assert len(records) == 1 and records[0] != owner_thread
            assert not origin.done() and rt.memory_admission.has_pending()
            committed = memory.get_standing_intent(intent_id)
            assert committed.message == MESSAGE and committed.revision == saved["revision"] + 1
            duplicate = asyncio.create_task(post("/turn", body))
            async with asyncio.timeout(1):
                while True:
                    settlement = rt.pet._turn_replies[RID].pending.get(EVENT)
                    if settlement is not None and settlement.waiter_count == 1:
                        break
                    await asyncio.sleep(0.005)
            assert trace == [False, True] and not returned.is_set()
            if disruption in {"stop", "locked_stop"}:
                if disruption == "locked_stop":
                    heartbeat = asyncio.get_running_loop().create_future()
                    start = asyncio.get_running_loop().time()
                    asyncio.get_running_loop().call_later(0.03, heartbeat.set_result, None)
                reply = await asyncio.wait_for(user.post(f"/v1/robots/{RID}/stop"), 0.3)
                assert reply.raise_for_status().json()["ok"] and not returned.is_set()
                if disruption == "locked_stop":
                    await asyncio.wait_for(heartbeat, 0.2)
                    assert asyncio.get_running_loop().time() - start < 0.3
                    assert not returned.is_set() and db.in_transaction
            elif disruption == "forget":
                forgotten = await user.delete(API + "/memories/" + EVENT)
                assert forgotten.raise_for_status().json()["removed"]
                assert not returned.is_set()
            elif disruption == "cancel":
                origin.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await origin
                joined = await asyncio.wait_for(duplicate, 0.3)
                assert joined["action"] == "silence" and not joined["tool_results"]
                assert not returned.is_set() and rt.memory_admission.has_pending()
            else:
                assert not duplicate.done() and not origin.done()
            release.set()
            assert await asyncio.to_thread(returned.wait, 2)
            await rt.memory_admission.drain()
            if disruption == "cancel":
                results = [await duplicate]
            else:
                results = await asyncio.gather(origin, duplicate)
            if disruption == "healthy":
                assert all(result["tool_results"][0]["ok"] for result in results)
            else:
                assert all(
                    result["action"] == "silence" and not result["tool_results"]
                    for result in results
                )
            if disruption == "forget":
                assert not [row for row in memory.list_outcomes(RID) if row.event_id == EVENT]
            else:
                (row,) = [row for row in memory.list_outcomes(RID) if row.event_id == EVENT]
                assert row.outcome == "tool_only"
            if disruption in {"stop", "locked_stop"}:
                await post("/start")
            replay = await post("/turn", body)
            assert trace == [False, True]
            assert len(records) == 1
            assert memory.get_standing_intent(intent_id) == committed
            if disruption == "healthy":
                assert replay["tool_results"][0]["ok"]
            else:
                assert not replay["tool_results"]
            assert not rt.coordinator.has_motion_authority(RID)
        finally:
            watchdog.cancel()
            model_release.set()
            release.set()
            if timer is not None:
                timer.join()
            if db is not None:
                db.rollback()
                db.close()
            for task in (origin, duplicate):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(task for task in (origin, duplicate) if task is not None), return_exceptions=True
            )
            await rt.memory_admission.drain()


async def test_actual_prior_directed_terminal_slot_never_blocks_new_human_response(
    tmp_path,
    tokens,
    monkeypatch,
):
    A, B, C = "terminal-slot-a", "terminal-slot-b", "terminal-slot-c"
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
            "pet_quiet_hours": None,
            "pet_autostart_enabled": False,
            "speaker_backend": "simulated",
        },
    )
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    app = create_app(cfg)
    trace, records = [], []
    entered, release, returned = threading.Event(), threading.Event(), threading.Event()
    owner_thread = threading.get_ident()

    def planner(request):
        assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
        data = json.loads(request.content)
        context = json.loads(
            next(row["content"] for row in reversed(data["messages"]) if row["role"] == "user")
        )
        trace.append(context["text"])
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "action": "speak",
                            "text": "Your request is understood.",
                        }
                    )
                }
            },
        )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(planner), trust_env=False) as provider,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
            trust_env=False,
        ) as user,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = provider
        assert isinstance(rt.conversation.speaker, SimulatedSpeaker)
        memory = rt.memory
        original = memory.record_outcome

        def held(*args, **kwargs):
            event_id = kwargs.get("event_id")
            if event_id in {A, B, C}:
                records.append((event_id, threading.get_ident()))
            if event_id != A:
                return original(*args, **kwargs)
            entered.set()
            try:
                assert release.wait(4)
                return original(*args, **kwargs)
            finally:
                returned.set()

        monkeypatch.setattr(memory, "record_outcome", held)

        async def post(route, body=None):
            return (await user.post(API + route, json=body)).raise_for_status().json()

        async def turn(event):
            return await post(
                "/turn",
                {
                    "event_id": event,
                    "text": f"Please acknowledge {event}.",
                },
            )

        def selected(event):
            return [row for row in memory.list_outcomes(RID) if row.event_id == event]

        watchdog = threading.Timer(4.5, release.set)
        origin = None
        try:
            await post("/start")
            watchdog.start()
            origin = asyncio.create_task(turn(A))
            assert await asyncio.to_thread(entered.wait, 2)
            assert len(records) == 1 and records[0][1] != owner_thread
            assert rt.memory_admission.metrics()["pending_count"] == 1
            assert len(rt.conversation.speaker.spoken) == 1 and not origin.done()
            rejected_before = rt.memory_admission.metrics()["dropped_optional_counts"].get(RID, 0)

            # The genuine next human event gets its actual response even when
            # the prior directed terminal diagnostic remains owned. No queued
            # retry or second native action for an honestly refused record.
            b = await asyncio.wait_for(turn(B), 1)
            assert b["action"] == "speak" and b["text"]
            assert (
                rt.memory_admission.metrics()["dropped_optional_counts"].get(
                    RID,
                    0,
                )
                == rejected_before + 1
            )
            assert not selected(B) and not returned.is_set()
            assert len(rt.conversation.speaker.spoken) == 2
            same_b = await turn(B)
            assert same_b == b and len(trace) == 2
            assert len(rt.conversation.speaker.spoken) == 2

            # Existing required explicit writes never compete for this slot.
            committed_before = rt.memory_admission.metrics()["committed_required_count"]
            habit = await post("/habits", {"key": "separate_choice", "value": "operator"})
            assert habit["value"] == "operator"
            assert rt.memory_admission.metrics()["committed_required_count"] == committed_before + 1
            assert rt.memory_admission.metrics()["pending_count"] == 1

            release.set()
            old = await asyncio.wait_for(origin, 2)
            assert old["action"] == "silence" and not old["text"]
            assert len(selected(A)) == 1 and not selected(B)
            assert await turn(A) == old
            assert await turn(B) == b and len(trace) == 2
            fresh = await turn(C)
            assert fresh["action"] == "speak" and len(selected(C)) == 1
            assert [event for event, _ in records] == [A, C]
            assert len(rt.conversation.speaker.spoken) == len(trace) == 3
            assert not rt.coordinator.has_motion_authority(RID)
        finally:
            watchdog.cancel()
            release.set()
            if origin is not None:
                await asyncio.gather(origin, return_exceptions=True)
            await rt.memory_admission.drain()


@pytest.mark.parametrize("held_history,hold_peer", [(1, False), (4, False), (4, True)])
async def test_actual_optional_history_quota_and_directed_visible_result(
    settings,
    tokens,
    monkeypatch,
    held_history,
    hold_peer,
):
    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config/simulation.toml",
        overrides={
            "memory_dir": settings.memory_dir,
            "trials_file": settings.trials_file,
            "pet_autostart_enabled": False,
            "pet_quiet_hours": None,
            "camera_enabled": True,
            "mic_enabled": True,
            "chat_backend": "simulated",
            "speaker_backend": "simulated",
        },
    )
    for robot in settings.robots:
        robot.motion_enabled = False
    app = create_app(settings)
    peer_api = f"/v1/pet/{PEER}"
    entered = threading.Condition()
    release = threading.Event()
    held = []
    total_pending = held_history * (2 if hold_peer else 1)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
            trust_env=False,
        ) as user,
    ):
        rt = app.state.runtime
        assert isinstance(rt.conversation.chat, SimulatedChat)
        assert isinstance(rt.conversation.speaker, SimulatedSpeaker)
        admission, memory = rt.memory_admission, rt.memory
        assert admission._per_robot_optional_limit == 4
        original = memory.remember

        def hold_native_group_history(robot_id, event_id, summary, *args, **kwargs):
            if (robot_id == RID or (hold_peer and robot_id == PEER)) and kwargs.get("kind") in {
                "own_utterance",
                "peer_utterance",
            }:
                with entered:
                    held.append((robot_id, event_id, kwargs["kind"]))
                    entered.notify_all()
                assert release.wait(10)
            return original(robot_id, event_id, summary, *args, **kwargs)

        async def post(route, body=None):
            response = await user.post(route, json=body)
            assert response.status_code == 200, response.text
            return response.json()

        async def wait_held():
            async with asyncio.timeout(4):
                while True:
                    with entered:
                        if len(held) == total_pending:
                            return
                    await asyncio.sleep(0.01)

        group, b = None, None
        try:
            await post(API + "/start")
            await post(peer_api + "/start")
            seed = await post(
                API + "/turn",
                {
                    "event_id": "preexisting-selected-diagnostic",
                    "text": "Please say hello.",
                },
            )
            assert seed["action"] == "speak"
            (old,) = [
                row
                for row in memory.list_outcomes(RID)
                if row.event_id == "preexisting-selected-diagnostic"
            ]
            previous_spoken = len(rt.conversation.speaker.spoken)
            monkeypatch.setattr(memory, "remember", hold_native_group_history)
            group = asyncio.create_task(
                post(
                    "/v1/conversation",
                    {
                        "robot_ids": [RID, PEER],
                        "topic": "A brief greeting",
                        "utterances": held_history,
                    },
                )
            )
            await wait_held()
            grouped = await asyncio.wait_for(group, 4)
            assert len(grouped["transcript"]) == held_history
            assert len(rt.conversation.speaker.spoken) == previous_spoken + held_history
            if not hold_peer:
                # Group return can precede peer persistence. Keep RID's writes held.
                async with asyncio.timeout(3):
                    while rt.conversation.group_activity_timeline(PEER)[0]["memory_write_pending"]:
                        await asyncio.sleep(0.01)
                assert not rt.conversation.group_activity_timeline(PEER)[0]["memory_write_failures"]
            assert admission.metrics()["pending_count"] == total_pending
            assert admission._optional_in_flight[(RID, False)] == held_history
            assert admission._optional_in_flight.get((PEER, False), 0) == (
                held_history if hold_peer else 0
            )
            before = admission.metrics().copy()

            event = {
                "event_id": f"directed-terminal-under-{held_history}-history",
                "text": "Please answer my new ordinary question.",
            }
            b = asyncio.create_task(post(API + "/turn", event))
            answer = await asyncio.wait_for(b, 4)
            assert answer["action"] == "speak" and answer["text"]
            b_outcomes = [
                row for row in memory.list_outcomes(RID) if row.event_id == event["event_id"]
            ]
            # Ordinary per-pet capacity is independent of one accepted human terminal.
            assert len(b_outcomes) == (0 if hold_peer else 1)
            if b_outcomes:
                assert b_outcomes[0].outcome in {"spoken", "spoken_confirmed"}
            after = admission.metrics().copy()
            assert after["pending_count"] == total_pending
            # An accepted local turn attempts ordinary expiry once before its
            # model, then separately attempts its existing directed terminal.
            expiry_admitted = held_history < admission._per_robot_optional_limit
            terminal_admitted = not hold_peer
            assert after["admitted_optional_count"] - before["admitted_optional_count"] == (
                int(expiry_admitted) + int(terminal_admitted)
            )
            assert sum(after["dropped_optional_counts"].values()) - sum(
                before["dropped_optional_counts"].values()
            ) == int(not expiry_admitted) + int(not terminal_admitted)
            assert admission._optional_in_flight[(RID, False)] == held_history
            assert admission._optional_in_flight.get((PEER, False), 0) == (
                held_history if hold_peer else 0
            )
            assert not admission._optional_in_flight.get((RID, True), 0)
            assert len(rt.conversation.speaker.spoken) == previous_spoken + held_history + 1
            replay = await post(API + "/turn", event)
            assert replay == answer
            assert admission.metrics() == after  # No second expiry or terminal admission.
            assert len(rt.conversation.speaker.spoken) == previous_spoken + held_history + 1

            # Existing required lane is genuinely independent of held history.
            # Real required Forget and Quiet remain independent. This supported
            # nonvirtual two-pet simulation applies camera/mic runtime permission
            # without a durable single-Mac input owner; test that boundary honestly.
            await post(API + "/forget", {"event_ids": [old.event_id]})
            assert memory.get_outcome(RID, old.id) is None
            permissions = await post(
                API + "/permissions",
                {
                    "camera_enabled": False,
                    "mic_enabled": False,
                },
            )
            assert not permissions["camera_enabled"] and not permissions["mic_enabled"]
            quiet = await post(API + "/quiet", {"quiet": True})
            assert quiet["quiet"] is True
            with memory._connect(RID) as db:
                state = db.execute(
                    "SELECT manual_quiet,camera_enabled,mic_enabled FROM pet_settings "
                    "WHERE singleton=1"
                ).fetchone()
                assert state == (1, None, None)
            assert rt._input_permission_owner is None
            assert admission.metrics()["committed_required_count"] >= (
                before["committed_required_count"] + 2
            )
            assert admission.metrics()["pending_count"] == total_pending
            assert not rt.coordinator.has_motion_authority(RID)
            release.set()
            await admission.drain()
            assert len(
                [row for row in memory.list_outcomes(RID) if row.event_id == event["event_id"]]
            ) == len(b_outcomes)
            await post(API + "/quiet", {"quiet": False})
            fresh_event = dict(event, event_id="fresh-after-capacity-returns")
            fresh = await post(API + "/turn", fresh_event)
            assert fresh["action"] == "speak" and fresh["text"]
            assert (
                len(
                    [
                        row
                        for row in memory.list_outcomes(RID)
                        if row.event_id == fresh_event["event_id"]
                    ]
                )
                == 1
            )
        finally:
            release.set()
            if group is not None:
                await asyncio.gather(group, return_exceptions=True)
            if b is not None:
                await asyncio.gather(b, return_exceptions=True)
            await asyncio.wait_for(admission.drain(), 6)


async def test_ordinary_optional_silence_outcome_does_not_stall_owner_loop(
    tmp_path, tokens, monkeypatch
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
    marker = "Operator reports a nearby whistle."

    async def model(request):
        assert request.url.path == "/api/chat"
        messages = json.loads(request.content)["messages"]
        ctx = json.loads(next(m["content"] for m in reversed(messages) if m["role"] == "user"))
        if marker in ctx["text"] and ctx["role"] == "observation":
            held.set()
            await release.wait()
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            trust_env=False,
            headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
        ) as operator,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = provider
        owner_thread = threading.get_ident()
        recorder = rt.memory.record_outcome
        calls = []
        timer = None
        db = None
        callback = None

        def trace(*a, **kw):
            begin = time.monotonic()
            thread = threading.get_ident()
            try:
                return recorder(*a, **kw)
            finally:
                calls.append((thread, time.monotonic() - begin, kw.get("outcome")))

        monkeypatch.setattr(rt.memory, "record_outcome", trace)
        api = "/v1/pet/robot-01"
        (await operator.post(api + "/start")).raise_for_status()
        async with asyncio.timeout(3):
            while rt.pet.states["robot-01"].last_safety_ready is not True:
                await asyncio.sleep(0.01)
        (
            await operator.post(
                api + "/sound-event", json={"kind": "whistle", "description": marker}
            )
        ).raise_for_status()
        await asyncio.wait_for(held.wait(), 3)
        origin = rt.pet._speech_tasks["robot-01"]
        try:
            db = sqlite3.connect(
                rt.settings.memory_dir / "robot-01.sqlite3", check_same_thread=False
            )
            db.execute("BEGIN IMMEDIATE")
            heartbeat = asyncio.get_running_loop().create_future()
            start = time.monotonic()
            callback = asyncio.get_running_loop().call_later(
                0.03, lambda: heartbeat.set_result(time.monotonic() - start)
            )
            timer = threading.Timer(0.45, db.rollback)
            timer.start()
            release.set()
            await asyncio.wait_for(origin, 3)
            latency = await asyncio.wait_for(heartbeat, 3)
            assert not rt.conversation.speaker.spoken
            assert len(calls) == 1 and calls[0][0] != owner_thread
            assert latency < 0.15, (latency, calls, owner_thread)
        finally:
            release.set()
            if callback:
                callback.cancel()
            if timer:
                timer.join()
            if db:
                db.rollback()
                db.close()
            if not origin.done():
                origin.cancel()
                await asyncio.gather(origin, return_exceptions=True)


async def until(predicate):
    async with asyncio.timeout(4):
        while not predicate():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("hold_kind", ["history", "terminal", "interrupted"])
async def test_native_accounting_preserves_newer_directed_history_and_controls(
    tmp_path,
    tokens,
    monkeypatch,
    hold_kind,
):
    B_EVENT = "native-directed-response-b"
    SOUND = "Operator reports a clear whistle near the desk window."
    REPLY_A = "That reported whistle is interesting."
    REPLY_B = "Here is the note you asked about."
    QUESTION = "Please answer about my note."
    correction = "Actually, tell me about the paper star."
    corrected = "The paper star is folded from one sheet."
    PCM = b"\x10\x00" * 320
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
            "pet_quiet_hours": None,
        },
    )
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = False
    cfg.voice_memory_tools_enabled = True
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    app = create_app(cfg)
    clips = asyncio.Queue()
    played = []
    stops = []
    contexts = []
    entered, release = threading.Event(), threading.Event()
    wav = BytesIO()
    with wave.open(wav, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(PCM)

    def service(request):
        data = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            assert data["input"] in {REPLY_A, REPLY_B, corrected}
            return httpx.Response(200, content=wav.getvalue())
        assert request.url.path == "/api/chat"
        raw = json.loads(
            next(m["content"] for m in reversed(data["messages"]) if m["role"] == "user")
        )
        contexts.append((raw["role"], raw["text"]))
        if raw["role"] == "observation":
            assert "whistle" in raw["text"] and SOUND in raw["text"]
            text = REPLY_A
        elif raw["text"] == correction:
            text = corrected
        else:
            assert raw["role"] == "human" and raw["text"] == QUESTION
            text = REPLY_B
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "action": "speak",
                            "text": text,
                            "mood": "none",
                        }
                    )
                }
            },
        )

    def send(command):
        if command["op"] == "stop":
            stops.append(command["id"])
        if command["op"] == "play":
            clips.put_nowait(command)
            played.append(command["id"])

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(service), trust_env=False) as provider,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
            trust_env=False,
        ) as user,
    ):
        rt = app.state.runtime
        speaker = rt.conversation.speaker
        rt.conversation.chat.client = speaker.client = provider
        memory = rt.memory
        voice = MacVoice(rt, send)
        voice.attach()
        await voice.event(
            {
                "event": "mic",
                "status": "listening",
                "epoch": rt.virtual_media.status(RID)["mic_epoch"],
            }
        )

        original_record = memory.record_outcome
        captured_a = []
        owner_thread = threading.get_ident()

        def held_record(*args, **kwargs):
            if str(kwargs.get("cue", "")).startswith("observation:"):
                assert threading.get_ident() != owner_thread
                assert type(kwargs.get("now")) is float
                captured_a.append(kwargs["now"])
                entered.set()
                assert release.wait(6), "held terminal diagnostic did not join"
            return original_record(*args, **kwargs)

        underlying_remember = memory.remember

        def held_history(robot_id, event_id, summary, *args, **kwargs):
            if kwargs.get("kind") == "own_utterance" and summary == REPLY_A:
                entered.set()
                assert release.wait(6)
            return underlying_remember(robot_id, event_id, summary, *args, **kwargs)

        if hold_kind != "history":
            monkeypatch.setattr(memory, "record_outcome", held_record)
        else:
            monkeypatch.setattr(memory, "remember", held_history)

        def style():
            return next(
                (h for h in memory.list_habits(RID) if h.key == "last_response_style"),
                None,
            )

        def style_owner():
            with closing(sqlite3.connect(memory.root / f"{RID}.sqlite3")) as db:
                row = db.execute(
                    "SELECT source_event_id FROM learned_habits WHERE robot_id=? AND key=?",
                    (RID, "last_response_style"),
                ).fetchone()
                return row[0] if row else None

        async def post(route, body=None):
            return (await user.post(API + route, json=body)).raise_for_status().json()

        async def get_clip():
            return await asyncio.wait_for(clips.get(), 4)

        async def ack(clip, confirmed):
            assert base64.b64decode(clip["pcm"]) == PCM
            assert speaker.playback_key(RID) == clip["id"]
            utt_id = speaker.last_playback_receipt_for(RID).utterance_id
            await voice.event({"event": "ended", "id": clip["id"], "played": confirmed})
            return utt_id

        try:
            await post("/start")
            await until(
                lambda: (
                    rt.pet.states[RID].last_safety_fault == "none"
                    and rt.pet.states[RID].last_safety_ready is True
                )
            )
            assert style() is None
            offered = await post("/sound-event", {"kind": "whistle", "description": SOUND})
            assert offered["admitted"], rt.pet.states[RID].last_initiative_suppression
            clip_a = await get_clip()
            observation = rt.pet._speech_task
            a_id = await ack(clip_a, True)
            assert await asyncio.to_thread(entered.wait, 4), "actual terminal worker never reached"
            # A reached actual post-transmission history or terminal accounting.
            assert speaker.last_playback_confirmed_for(RID, utterance_id=a_id) is True
            assert style() is None
            (source,) = [row for row in memory.recent(RID, limit=12) if row.summary == SOUND]
            assert source.kind == "whistle"

            pending_b = asyncio.create_task(post("/turn", {"text": QUESTION, "event_id": B_EVENT}))
            clip_b = await get_clip()
            if hold_kind == "interrupted":
                phrase = dict(
                    epoch=rt.virtual_media.status(RID)["mic_epoch"], phrase=1, text=correction,
                )
                await voice.event(dict(event="onset", **phrase))
                assert stops == [clip_b["id"]]
                assert not speaker.last_playback_confirmed_for(RID)
                interrupted = await asyncio.wait_for(pending_b, 4)
                assert not interrupted["text"] and interrupted["action"] == "silence"
                await voice.event(dict(event="words", **phrase))
                clip_c = await get_clip()
                await voice.event(dict(event="ended", id=clip_b["id"], played=True))
                assert not speaker.last_playback_confirmed_for(RID)
                latest_id = await ack(clip_c, True)
                await asyncio.wait_for(voice.turn, 4)
                latest_event = f"mac_{voice.owner}_1"
            else:
                latest_id = await ack(clip_b, True)
                answer = await asyncio.wait_for(pending_b, 4)
                assert answer["text"] == REPLY_B and answer["action"] == "speak"
                latest_event = B_EVENT
            assert latest_id != a_id and len(set(played)) == len(played)
            assert speaker.last_playback_confirmed_for(RID, utterance_id=latest_id) is True
            assert not speaker.last_playback_confirmed_for(RID, utterance_id=a_id)
            b_style = style()
            b_owner = style_owner()
            outcomes = memory.list_outcomes(RID)
            if hold_kind == "interrupted":
                outcomes = [row for row in outcomes if row.outcome == "spoken_confirmed"]
            (latest,) = outcomes
            assert latest.event_id == latest_event
            assert latest.outcome == "spoken_confirmed"
            assert b_style is not None
            assert b_style.value == {"role": "human", "outcome": "spoken"}
            assert b_owner == latest_event
            assert entered.is_set() and not release.is_set()

            assert rt.memory_admission.metrics()["pending_count"] == 1
            if hold_kind != "history":
                assert len(captured_a) == 1 and latest.created_at >= captured_a[0]
            else:
                assert rt.memory_admission._per_robot_optional_limit == 4
                assert rt._input_permission_owner == RID
                required_before = rt.memory_admission.metrics()["committed_required_count"]
                saved = await post("/permissions", {"camera_enabled": False, "mic_enabled": False})
                assert not saved["camera_enabled"] and not saved["mic_enabled"]
                with memory._connect(RID) as db:
                    assert db.execute(
                        "SELECT camera_enabled,mic_enabled FROM pet_settings WHERE singleton=1",
                    ).fetchone() == (0, 0)
                assert (
                    rt.memory_admission.metrics()["committed_required_count"] == required_before + 1
                )
                assert rt.memory_admission.metrics()["pending_count"] == 1
            # The newest confirmed reply is durable before A's actual SQLite recorder.
            assert memory.get_outcome(RID, latest.id).event_id == latest_event
            expected = 3 if hold_kind == "interrupted" else 2
            assert len(played) == expected
            release.set()
            if observation is not None:
                await asyncio.gather(observation, return_exceptions=True)
            await rt.memory_admission.drain()
            if hold_kind != "history":
                (a_row,) = [
                    row for row in memory.list_outcomes(RID) if row.cue.startswith("observation:")
                ]
                assert a_row.created_at == captured_a[0]
                assert a_row.created_at <= latest.created_at
                assert a_row.outcome == "spoken_confirmed" and a_row.event_id != latest_event
                assert style_owner() == latest_event
                assert memory.get_episode(RID, source.event_id) is not None
            if hold_kind == "interrupted":
                assert [
                    (row["robot_id"], row["utterance_id"], row["text"]) for row in speaker.spoken
                ] == [(RID, a_id, REPLY_A), (RID, latest_id, corrected)]
            assert len(played) == expected and not rt.coordinator.has_motion_authority(RID)
        finally:
            release.set()
            await voice.close()


@pytest.mark.parametrize("stage", ["terminal", "model", "speaker", "close"])
async def test_actual_silent_terminal_releases_peer_floor_only_after_decision(
    tmp_path,
    tokens,
    monkeypatch,
    stage,
):
    A_SOUND = "One operator-reported whistle at the left lamp."
    B_SOUND = "One operator-reported clap at the right lamp."
    A_REPLY = "That whistle caught my attention."
    B_REPLY = "That clap caught my attention."
    accounting_only = stage in {"terminal", "close"}
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/simulation.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
            "pet_quiet_hours": None,
            "pet_autostart_enabled": False,
            "chat_backend": "local_model",
            "speaker_backend": "simulated",
        },
    )
    for robot in cfg.robots:
        robot.motion_enabled = False
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    app = create_app(cfg)
    enters, release = threading.Event(), threading.Event()
    model_ready, release_model = asyncio.Event(), asyncio.Event()
    traces = []
    owner_thread = threading.get_ident()

    async def model(request):
        assert request.url.path == "/api/chat" and request.url.host == "127.0.0.1"
        payload = json.loads(request.content)
        ctx = json.loads(
            next(m["content"] for m in reversed(payload["messages"]) if m["role"] == "user")
        )
        traces.append((ctx["robot_id"], ctx["role"], ctx["text"]))
        if ctx["robot_id"] == RID:
            assert A_SOUND in ctx["text"] and ctx["role"] == "observation"
            if stage == "model":
                model_ready.set()
                await release_model.wait()
            value = (
                {"action": "speak", "text": A_REPLY}
                if stage == "speaker"
                else {"action": "silence", "mood": "thinking"}
            )
        else:
            assert ctx["robot_id"] == PEER and B_SOUND in ctx["text"]
            value = {"action": "speak", "text": B_REPLY}
        return httpx.Response(200, json={"message": {"content": json.dumps(value)}})

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            trust_env=False,
            headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
        ) as user,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = provider
        memory = rt.memory
        record = memory.record_outcome
        called = []

        def held(robot_id, *args, **kwargs):
            if accounting_only and robot_id == RID:
                called.append(threading.get_ident())
                enters.set()
                assert release.wait(6)
            return record(robot_id, *args, **kwargs)

        monkeypatch.setattr(memory, "record_outcome", held)
        speaker = rt.conversation.speaker
        original_say = speaker.say

        async def hold_real_speaker(robot, text, **kwargs):
            if robot.id == RID:
                assert text == A_REPLY
                model_ready.set()
                await release_model.wait()
            return await original_say(robot, text, **kwargs)

        if stage == "speaker":
            monkeypatch.setattr(speaker, "say", hold_real_speaker)

        async def post(rid, path, body=None):
            return (await user.post(f"/v1/pet/{rid}" + path, json=body)).raise_for_status().json()

        async def until(condition):
            async with asyncio.timeout(3):
                while not condition():
                    await asyncio.sleep(0.01)

        a_task = None
        try:
            for rid in (RID, PEER):
                await post(rid, "/start")
            await until(lambda: all(rt.pet.states[rid].last_safety_ready for rid in (RID, PEER)))
            a = await post(RID, "/sound-event", {"kind": "whistle", "description": A_SOUND})
            assert a["admitted"]
            if accounting_only:
                assert await asyncio.to_thread(enters.wait, 3)
                assert len(called) == 1 and called[0] != owner_thread
                assert rt.memory_admission.has_pending()
            else:
                await asyncio.wait_for(model_ready.wait(), 3)
                a_task = rt.pet._speech_tasks[RID]
                assert not a_task.done()
            b = await post(PEER, "/sound-event", {"kind": "sound_clap", "description": B_SOUND})
            assert b["admitted"] is accounting_only, (
                b,
                rt.pet.states[PEER].last_initiative_suppression,
            )
            if not accounting_only:
                assert rt.pet._speech_task is a_task and len(traces) == 1
                release_model.set()
                await asyncio.wait_for(a_task, 3)
                if stage == "speaker":
                    assert speaker.spoken == [(RID, A_REPLY)]
            else:
                await until(lambda: rt.conversation.speaker.spoken == [(PEER, B_REPLY)])
                await until(lambda: len(memory.list_outcomes(PEER)) == 1)
                assert not release.is_set() and rt.memory_admission.has_pending()
                assert len(traces) == 2 and not memory.list_outcomes(RID)
                (terminal_owner,) = [
                    task
                    for task, meta in rt.pet._owned_task_meta.items()
                    if meta == (RID, "terminal_accounting")
                ]
                assert not terminal_owner.done() and RID not in rt.pet._speech_tasks
                if stage == "close":
                    closing = [asyncio.create_task(rt.close()) for _ in range(2)]
                    try:
                        await asyncio.sleep(0.05)
                        assert all(not task.done() for task in closing)
                        closing[0].cancel()
                        await asyncio.sleep(0.03)
                        assert all(not task.done() for task in closing)
                        assert rt.memory_admission.has_pending() and not release.is_set()
                        release.set()
                        results = await asyncio.gather(*closing, return_exceptions=True)
                        assert isinstance(results[0], asyncio.CancelledError) and results[1] is None
                        assert terminal_owner.done() and not rt.memory_admission.has_pending()
                    finally:
                        release.set()
                        await asyncio.gather(*closing, return_exceptions=True)
                else:
                    # Already silent A may stop/restart without waiting on storage.
                    stopped = await asyncio.wait_for(user.post(f"/v1/robots/{RID}/stop"), 0.4)
                    assert stopped.raise_for_status().json()["ok"] and not release.is_set()
                    await post(RID, "/start")
                    assert rt.pet.states[RID].enabled and rt.memory_admission.has_pending()
                    assert len(rt.conversation.speaker.spoken) == 1
                    assert terminal_owner.done()
                    release.set()
                    await rt.memory_admission.drain()
                assert len(memory.list_outcomes(RID)) == 1
            assert not rt.coordinator.has_motion_authority(RID)
        finally:
            release.set()
            release_model.set()
            await rt.memory_admission.drain()


@pytest.mark.parametrize("resist", [False, True])
async def test_shutdown_owns_scheduled_provider_until_settled(tmp_path, monkeypatch, resist):
    from test_phase7_virtual_sessions import _make_settings, _set_env_tokens
    from test_project_brain_tool_outcome import _native_project_calls
    from test_project_week import _activity_prompt, _opportunity, _say

    _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = settings.camera_enabled = False
    app = create_app(settings)
    entered, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []

    async def provider(request):
        assert _activity_prompt(request)["role"] == "initiative"
        calls.append(asyncio.current_task())
        if len(calls) > 1:
            return _say('{"action":"silence"}')
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.set()
            if not resist:
                raise
            await asyncio.wait_for(release.wait(), 10)
        return _native_project_calls([{"op": "promote_project", "title": "Late puzzle"}])

    transport = httpx.MockTransport(provider)
    async with httpx.AsyncClient(transport=transport, trust_env=False) as model:
        try:
            try:
                async with app.router.lifespan_context(app):
                    old = app.state.runtime
                    old.conversation.chat.client = model
                    old.pet.states[RID].enabled = True
                    old.pet.set_voice_monitor_ready(True)
                    await old.pet._reconsider_activity()
                    owner = old.pet._speech_tasks[RID]
                    await asyncio.wait_for(entered.wait(), 3)
                    admission = old.pet._proactive_chat_admission
                    assert admission.active() == {calls[0]} and calls[0] is not owner
                    assert not owner.done()
                assert cancelled.is_set() and owner.done() and old.process_shutdown_confirmed
                active_at_close = calls[0] in admission.active()
            except (RuntimeError, TimeoutError) as exc:
                if not resist or not cancelled.is_set() or old.process_shutdown_confirmed:
                    raise
                assert "shutdown unconfirmed" in str(exc) or "did not stop" in str(exc)
                assert calls[0] in admission.active()
                release.set()
                await asyncio.gather(calls[0], return_exceptions=True)
                await old.close()
                assert old.process_shutdown_confirmed
                active_at_close = False

            async with app.router.lifespan_context(app):
                fresh = app.state.runtime
                assert fresh is not old
                fresh.conversation.chat.client = model
                await _opportunity(fresh)
                assert len(calls) == 2
                overlap = not calls[0].done()
                release.set()
                await asyncio.gather(calls[0], return_exceptions=True)
                assert not admission.active()
                assert not fresh.memory.list_projects(RID)
                assert not old.conversation.speaker.spoken
                assert not fresh.conversation.speaker.spoken
                assert not active_at_close and not overlap, (active_at_close, overlap)
        finally:
            release.set()
            await asyncio.gather(*calls, return_exceptions=True)
