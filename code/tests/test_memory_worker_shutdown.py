"""Shutdown drains admitted optional memory without blocking audio scheduling."""

import asyncio
import gc
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import pytest
from desk_robot.memory_worker import MemoryAdmissionController, MemoryWriteBackpressure

# These noncoalescable test writes use the actual optional admission owner.
_OPTIONAL = dict(
    request_id="write", robot_id="robot-01", source="peer_conversation",
    kind="own_utterance", consent_epoch=0, observed_at=0.0, coalescable=False,
)


def test_cancelled_queued_write_survives_drain_and_close(tmp_path):
    path = tmp_path / "memory.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE memories (value TEXT)")
    entered, release = Event(), Event()
    writer = MemoryAdmissionController(optional_workers=1)
    writer._optional_executor.shutdown(wait=True)

    def initialize():
        entered.set()
        assert release.wait(5), "Executor initializer not released"

    # A real executor with a blocked initializer makes the admitted but not
    # yet running future deterministic, unlike racing a newly created thread.
    writer._optional_executor = ThreadPoolExecutor(max_workers=1, initializer=initialize)

    def persist():
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("INSERT INTO memories VALUES ('retained')")

    async def run():
        task = asyncio.create_task(writer.submit_optional(write=persist, **_OPTIONAL))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await asyncio.sleep(0)
            with pytest.raises(MemoryWriteBackpressure):
                await asyncio.wait_for(writer.submit_optional(write=lambda: None, **_OPTIONAL), 0.2)
            draining = asyncio.create_task(writer.drain())
            await asyncio.sleep(0)
            assert not draining.done()
            draining.cancel()
            with pytest.raises(asyncio.CancelledError):
                await draining
            release.set()
            await asyncio.wait_for(writer.drain(), 2)
            await asyncio.to_thread(writer.close)
            with closing(sqlite3.connect(path)) as db, db:
                assert db.execute("SELECT value FROM memories").fetchall() == [("retained",)]
        finally:
            release.set()
            await asyncio.to_thread(writer.close)

    asyncio.run(run())


def test_close_joins_admitted_write(tmp_path, monkeypatch):
    path = tmp_path / "memory.sqlite3"
    writer = MemoryAdmissionController(optional_workers=1)
    inserted, closing_pool, release = Event(), Event(), Event()
    shutdown = writer._optional_executor.shutdown

    def persist():
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE memories (value TEXT)")
            db.execute("INSERT INTO memories VALUES ('joined')")
            inserted.set()
            assert release.wait(5), "Test did not release the transaction"

    def observed_shutdown(*args, **kwargs):
        closing_pool.set()
        return shutdown(*args, **kwargs)

    monkeypatch.setattr(writer._optional_executor, "shutdown", observed_shutdown)

    async def run():
        write = asyncio.create_task(writer.submit_optional(write=persist, **_OPTIONAL))
        closed = None
        try:
            assert await asyncio.to_thread(inserted.wait, 2)
            closed = asyncio.get_running_loop().run_in_executor(None, writer.close)
            assert await asyncio.to_thread(closing_pool.wait, 2)
            done, _ = await asyncio.wait({closed}, timeout=0.1)
            assert not done, "close returned before the admitted write could commit"

            release.set()
            await asyncio.wait_for(closed, 2)
            with closing(sqlite3.connect(path)) as db:
                assert db.execute("SELECT value FROM memories").fetchall() == [("joined",)]
            assert (await asyncio.wait_for(write, 2)).committed
        finally:
            release.set()
            await asyncio.to_thread(writer.close)
            await asyncio.gather(write, return_exceptions=True)
            if closed is not None:
                await asyncio.gather(closed, return_exceptions=True)

    asyncio.run(run())


def test_drain_waits_for_real_sqlite_write_without_blocking_loop(tmp_path):
    path = tmp_path / "memory.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE memories (value TEXT)")
    lock = sqlite3.connect(path)
    lock.execute("BEGIN IMMEDIATE")
    started = Event()
    writer = MemoryAdmissionController(optional_workers=1)

    def persist():
        with closing(sqlite3.connect(path, timeout=3)) as db, db:
            started.set()
            db.execute("INSERT INTO memories VALUES ('flushed')")

    async def run():
        task = asyncio.create_task(writer.submit_optional(write=persist, **_OPTIONAL))
        draining = None
        try:
            assert await asyncio.to_thread(started.wait, 2)
            draining = asyncio.create_task(writer.drain())
            await asyncio.sleep(0)
            assert not draining.done() and not task.done()
            tick = asyncio.Event()
            asyncio.get_running_loop().call_soon(tick.set)
            await asyncio.wait_for(tick.wait(), 0.5)
            assert not draining.done() and not task.done()
            lock.rollback()
            await asyncio.wait_for(draining, 2)
            assert (await asyncio.wait_for(task, 2)).committed
            # A regular drain does not seal the still-owned admission pool.
            assert (await writer.submit_optional(write=lambda: None, **_OPTIONAL)).committed
            assert lock.execute("SELECT value FROM memories").fetchall() == [("flushed",)]
        finally:
            lock.rollback()
            await asyncio.to_thread(writer.close)
            await asyncio.gather(task, return_exceptions=True)
            if draining is not None:
                await asyncio.gather(draining, return_exceptions=True)

    try:
        asyncio.run(run())
    finally:
        lock.close()


def test_runtime_close_drains_after_urgent_owners(monkeypatch):
    from threading import Lock
    from types import SimpleNamespace

    from desk_robot.runtime import Runtime

    writer = MemoryAdmissionController(optional_workers=1)
    entered, release, finished = Event(), Event(), Event()

    def persist():
        entered.set()
        assert release.wait(5), "Shutdown test did not release memory write"
        finished.set()

    async def run():
        order = []
        drain_entered = asyncio.Event()

        def owner(label):
            async def stop():
                order.append(label)
            return stop

        original_drain = writer.drain

        async def observed_drain():
            order.append("memory")
            drain_entered.set()
            await original_drain()

        monkeypatch.setattr(writer, "drain", observed_drain)
        runtime = Runtime.__new__(Runtime)
        runtime.memory_admission = writer
        runtime.settings = SimpleNamespace(mode="simulation")
        runtime.coordinator = SimpleNamespace(
            close=owner("motion"), shutdown_stop_failures={},
        )
        runtime.pet = SimpleNamespace(close=owner("pet"))
        runtime.conversation = SimpleNamespace(stop=owner("conversation"))
        runtime.client = SimpleNamespace(aclose=owner("http"))
        runtime.multimodal = None
        runtime._voice_task = None
        runtime._room_dispatch_lock = Lock()
        runtime._room_dispatch_pending = None
        pending = asyncio.create_task(writer.submit_optional(write=persist, **_OPTIONAL))
        shutdown = None
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            shutdown = asyncio.create_task(runtime.close())
            await asyncio.wait_for(drain_entered.wait(), 2)
            assert order == ["motion", "pet", "conversation", "http", "memory"]
            assert not shutdown.done() and not finished.is_set()
            release.set()
            await asyncio.wait_for(shutdown, 2)
            assert finished.is_set()
        finally:
            release.set()
            await asyncio.to_thread(writer.close)
            await asyncio.gather(pending, return_exceptions=True)
            if shutdown is not None:
                await asyncio.gather(shutdown, return_exceptions=True)

    asyncio.run(run())


@pytest.mark.parametrize("pending_read", [False, True])
@pytest.mark.parametrize("late_failure", [False, True])
async def test_memory_executor_close_keeps_one_owner_across_deadlines(
    settings, monkeypatch, pending_read, late_failure,
):
    from threading import get_ident

    from desk_robot.runtime import Runtime

    runtime = await Runtime.create(settings)
    executor = runtime.memory_admission._optional_executor
    shutdown = executor.shutdown
    loop_thread = get_ident()
    entered, release = Event(), Event()
    calls = []

    def held_shutdown(*args, **kwargs):
        calls.append(get_ident())
        assert runtime.coordinator.closed and calls[-1] != loop_thread
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
            if late_failure:
                raise RuntimeError("late executor failure")
        shutdown(*args, **kwargs)

    monkeypatch.setattr(executor, "shutdown", held_shutdown)
    if pending_read:
        monkeypatch.setattr(runtime.conversation, "has_pending_memory_reads",
                            lambda: not entered.is_set())
    real_wait = asyncio.wait
    retry_started = asyncio.Event()

    async def first_memory_deadline(fs, *, timeout=None, **kwargs):
        if timeout == 4.0 and runtime.client.is_closed:
            if not entered.is_set():
                assert await asyncio.to_thread(entered.wait, 2)
                return set(), fs
            retry_started.set()
        return await real_wait(fs, timeout=timeout, **kwargs)

    monkeypatch.setattr(asyncio, "wait", first_memory_deadline)
    try:
        with pytest.raises(TimeoutError, match="Memory work shutdown unconfirmed"):
            await runtime.close()
        assert not runtime.process_shutdown_confirmed
        drain = runtime._unsettled_memory_drain
        assert drain is not None and not drain.done()
        if late_failure:
            release.set()
            await real_wait({drain}, timeout=2)
            assert drain.done()
            with pytest.raises(RuntimeError, match="late executor failure"):
                await runtime.close()
            assert not runtime.process_shutdown_confirmed and len(calls) == 1
        else:
            retry = asyncio.create_task(runtime.close())
            await asyncio.wait_for(retry_started.wait(), 2)
            retry.cancel()
            await asyncio.sleep(0)
            assert not retry.done() and not runtime.process_shutdown_confirmed
            assert runtime._unsettled_memory_drain is drain
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await retry
        await runtime.close()
        await runtime.close()
        assert runtime.process_shutdown_confirmed and runtime._unsettled_memory_drain is None
        assert len(calls) == (2 if late_failure else 1)
    finally:
        release.set()
        await asyncio.to_thread(shutdown)


def test_runtime_close_retains_and_reports_outliving_memory_writer(monkeypatch):
    """A write outliving the shutdown deadline stays owned and marks shutdown unconfirmed."""
    from threading import Lock
    from types import SimpleNamespace

    from desk_robot.runtime import Runtime

    writer = MemoryAdmissionController(optional_workers=1)
    entered, release, finished = Event(), Event(), Event()

    def blocked_persist():
        entered.set()
        assert release.wait(5), "Test did not release blocked SQLite write"
        finished.set()

    async def run():
        async def noop():
            return None

        runtime = Runtime.__new__(Runtime)
        runtime.memory_admission = writer
        runtime.settings = SimpleNamespace(mode="simulation", robots=[])
        runtime.coordinator = SimpleNamespace(close=noop, shutdown_stop_failures={})
        runtime.pet = SimpleNamespace(close=noop)
        runtime.conversation = SimpleNamespace(stop=noop)
        runtime.client = SimpleNamespace(aclose=noop)
        runtime.multimodal = None
        runtime._voice_task = None
        runtime._room_dispatch_lock = Lock()
        runtime._room_dispatch_pending = None

        real_wait = asyncio.wait

        async def fast_memory_deadline(fs, *, timeout=None, **kwargs):
            if timeout == 4.0 and getattr(runtime, "_unsettled_memory_drain", None) is not None:
                timeout = 0.05
            return await real_wait(fs, timeout=timeout, **kwargs)

        monkeypatch.setattr("desk_robot.runtime.asyncio.wait", fast_memory_deadline)
        pending = asyncio.create_task(writer.submit_optional(write=blocked_persist, **_OPTIONAL))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            with pytest.raises(
                TimeoutError,
                match="Memory work shutdown unconfirmed; process shutdown unconfirmed",
            ):
                await runtime.close()
            assert runtime.process_shutdown_confirmed is False
            assert writer.has_pending() is True
            retained = runtime._unsettled_memory_drain
            assert retained is not None and not retained.done()

            # Retry joins the same retained worker and closes the sealed admission owner.
            release.set()
            await runtime.close()
            assert finished.is_set()
            assert runtime.process_shutdown_confirmed is True
            assert runtime._unsettled_memory_drain is None
            assert writer.has_pending() is False
            with pytest.raises(MemoryWriteBackpressure, match="sealed"):
                await writer.submit_optional(write=lambda: None, **_OPTIONAL)
        finally:
            release.set()
            await asyncio.to_thread(writer.close)
            await asyncio.gather(pending, return_exceptions=True)

    asyncio.run(run())


@pytest.mark.parametrize("method", ["recent", "search"])
async def test_stopped_group_skips_queued_memory_reads(fleet, tmp_path, monkeypatch, method):
    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.simulator import SimulatedChat, SimulatedSpeaker

    ids = [robot.id for robot in fleet.robots]
    memory = MemoryStore(tmp_path, ids)
    read = getattr(memory, method)
    loop = asyncio.get_running_loop()
    loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
    entered, release = asyncio.Event(), Event()
    calls = []

    def blocked_read(robot_id, *args, **kwargs):
        calls.append(robot_id)
        if not release.is_set():
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(5)
        return read(robot_id, *args, **kwargs)

    monkeypatch.setattr(memory, method, blocked_read)
    speaker = SimulatedSpeaker()
    conv = Conversation(fleet, SimulatedChat(), speaker, memory=memory)
    task = asyncio.create_task(conv.run(ids, "old", 1))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        await asyncio.wait_for(conv.stop(), 1)
        assert task.cancelled() and conv.has_pending_memory_reads()
    finally:
        release.set()
        await conv.drain_memory_reads()

    assert len(calls) == 1
    assert not conv.histories and not speaker.spoken
    assert len(await conv.run(ids, "fresh", 1)) == 1
    assert sorted(calls[1:]) == sorted(ids)


@pytest.mark.parametrize("stage", [
    "persona", "topical", "pet", "scheduled_pet", "inspect", "spatial",
])
def test_runtime_close_tracks_and_drains_in_flight_group_memory_read(
    monkeypatch, settings, tmp_path, stage,
):
    """Blocked group memory reads outlive Conversation.stop() and drain at shutdown (#429)."""
    from threading import Lock
    from types import SimpleNamespace

    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.pet import PetController
    from desk_robot.proactive_brain import proactive_memory_recall_receipt
    from desk_robot.runtime import Runtime
    from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
    from desk_robot.vision import SceneChange

    entered, release, finished = Event(), Event(), Event()
    closed_order = []
    diagnostics = []

    class BlockingMemory(MemoryStore):
        def wait_for_release(self):
            entered.set()
            assert release.wait(5), "Test did not release blocked group memory read"
            finished.set()

        def recent(self, *args, **kwargs):
            if stage == "persona":
                self.wait_for_release()
            result = super().recent(*args, **kwargs)
            if stage in {"pet", "scheduled_pet", "inspect"}:
                self.wait_for_release()
            return result

        def search(self, robot_id: str, query: str, limit: int = 3, *, own_only=False):
            if stage in {"topical", "inspect"}:
                self.wait_for_release()
            if stage in {"pet", "scheduled_pet", "inspect"}:
                return super().search(robot_id, query, limit=limit, own_only=own_only)
            return []

    memory = BlockingMemory(tmp_path, [robot.id for robot in settings.robots])
    if stage in {"pet", "scheduled_pet", "inspect"}:
        memory.remember("robot-01", "retiring_read", "A private key observation",
                        kind="object", source_robot="robot-01", witnessed=True)
    conv = Conversation(settings, SimulatedChat(), SimulatedSpeaker(), memory=memory)
    writer = conv.memory_admission
    close_writer = writer.close

    def observed_close():
        close_writer()
        closed_order.append("mem_admission_closed")

    monkeypatch.setattr(writer, "close", observed_close)

    async def run():
        asyncio.get_running_loop().set_exception_handler(
            lambda _loop, context: diagnostics.append(context),
        )

        async def noop():
            return None

        runtime = Runtime.__new__(Runtime)
        runtime.settings = settings
        runtime.coordinator = SimpleNamespace(close=noop, shutdown_stop_failures={})
        runtime.pet = SimpleNamespace(close=noop)
        runtime.conversation = conv
        runtime.client = SimpleNamespace(aclose=noop)
        runtime.memory_admission = writer
        runtime.multimodal = None
        runtime._voice_task = None
        runtime._room_dispatch_lock = Lock()
        runtime._room_dispatch_pending = None

        real_wait = asyncio.wait

        async def fast_memory_deadline(fs, *, timeout=None, **kwargs):
            if timeout == 4.0 and getattr(runtime, "_unsettled_memory_drain", None) is not None:
                timeout = 0.05
            return await real_wait(fs, timeout=timeout, **kwargs)

        monkeypatch.setattr("desk_robot.runtime.asyncio.wait", fast_memory_deadline)
        if stage == "spatial":
            import httpx
            from desk_robot.api_spatial_pose import register_spatial_pose_route
            from fastapi import FastAPI

            def recall(robot_id, key):
                memory.wait_for_release()
                return {"robot_id": robot_id, "object_key": key}

            state = SimpleNamespace(epoch=1, body_boot=7, origin_id="desk")
            spatial = SimpleNamespace(state=lambda _: state, recall_memory=recall)
            app = FastAPI()
            app.state.runtime = runtime
            register_spatial_pose_route(
                app, operator=lambda: None, spatial=lambda: spatial, settings=settings,
                coordinator=lambda: SimpleNamespace(robot=lambda _: None),
            )
            client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
            url = "/v1/robots/robot-01/spatial/memory?object_key=key"
            task = asyncio.create_task(client.get(url))
        elif stage in {"pet", "scheduled_pet", "inspect"}:
            pet = PetController(settings, {}, conv, memory, scene=None)
            runtime.pet = pet
            pet.states["robot-01"].enabled = True
            kind = "activity_reconsideration" if stage == "scheduled_pet" else "touch_tap"
            read = (
                proactive_memory_recall_receipt(pet, "robot-01", "key")
                if stage == "inspect"
                else pet._load_proactive_context("robot-01", SceneChange(kind, "key", 1.0))
            )
            task = asyncio.create_task(read)
        else:
            task = asyncio.create_task(conv.run(["robot-01", "robot-02"], "hello", 2))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            if stage in {"pet", "scheduled_pet", "inspect", "spatial"}:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(task, timeout=1.0)
            if stage in {"pet", "scheduled_pet", "inspect"}:
                assert memory.forget_episode("robot-01", "retiring_read")
                conv.invalidate_private_memory("robot-01")
            # Conversation.stop() stays fast and does not wait on blocked SQLite read thread.
            await asyncio.wait_for(conv.stop(), timeout=1.0)
            assert conv.has_pending_memory_reads() is True
            assert not finished.is_set()

            with pytest.raises(
                TimeoutError,
                match="Memory work shutdown unconfirmed; process shutdown unconfirmed",
            ):
                await runtime.close()
            assert runtime.process_shutdown_confirmed is False
            assert conv.has_pending_memory_reads() is True
            if stage == "spatial":
                assert (await client.get(url)).status_code == 503
            assert closed_order == []

            release.set()
            await runtime.close()
            assert finished.is_set()
            assert conv.has_pending_memory_reads() is False
            assert runtime.process_shutdown_confirmed is True
            assert closed_order == ["mem_admission_closed"]
            if stage in {"pet", "scheduled_pet", "inspect"}:
                assert memory.search("robot-01", "private key") == []
                assert not memory.remember(
                    "robot-01", "retiring_read", "Replayed private key observation",
                    kind="object", source_robot="robot-01", witnessed=True,
                )
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if stage == "spatial":
                await client.aclose()
            await asyncio.to_thread(close_writer)
            gc.collect()
            await asyncio.sleep(0)

    asyncio.run(run())
    assert diagnostics == []


@pytest.mark.parametrize("mutation", ["set_style", "reset", "set_other"])
async def test_detached_habit_mutation_owns_old_runtime_until_native_commit(
    tmp_path, monkeypatch, mutation,
):
    import base64
    import json
    import wave
    from io import BytesIO

    import httpx
    from desk_robot.api import create_app
    from desk_robot.mac_voice import MacVoice
    from test_phase7_virtual_sessions import _make_settings, _set_env_tokens

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path, two_pets=True)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    rid, peer = "robot-01", "robot-02"
    path = f"/v1/pet/{rid}"
    app = create_app(settings)
    entered, release, returned = Event(), Event(), Event()
    clips = asyncio.Queue()
    pcm = b"\x10\x00" * 320
    audio = BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(pcm)

    def provider(request):
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "action": "speak", "text": "A fresh local answer.",
            })}})
        assert request.url.path == "/v1/audio/speech"
        return httpx.Response(200, content=audio.getvalue())

    def send(command):
        if command["op"] == "play":
            clips.put_nowait(command)

    def style(runtime, robot=rid):
        return next(
            (habit for habit in runtime.memory.list_habits(robot)
             if habit.key == "last_response_style"), None,
        )

    def floor(runtime, robot=rid):
        with runtime.memory._connect(robot) as db:
            row = db.execute(
                "SELECT response_style_order FROM pet_settings WHERE singleton=1",
            ).fetchone()
            return row[0] if row else 0

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as mock,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + token}, trust_env=False,
        ) as user,
    ):
        lifecycle = app.router.lifespan_context(app)
        await lifecycle.__aenter__()
        old = app.state.runtime
        exit_started = False
        caller = None
        try:
            for robot in (rid, peer):
                (await user.post(f"/v1/pet/{robot}/habits", json={
                    "key": "last_response_style", "value": {"choice": robot},
                })).raise_for_status()
            before = style(old)
            peer_before = style(old, peer)
            before_floor = floor(old)
            peer_floor = floor(old, peer)
            private_generation = dict(old.conversation._private_memory_generation)
            pending = app.state._has_pending_memory_mutations
            assert old._has_pending_memory_mutations is pending
            assert not pending()
            original = old.memory.reset_habits if mutation == "reset" else old.memory.set_habit

            def held(*args, **kwargs):
                entered.set()
                try:
                    assert release.wait(12)
                    return original(*args, **kwargs)
                finally:
                    returned.set()

            monkeypatch.setattr(
                old.memory, "reset_habits" if mutation == "reset" else "set_habit", held,
            )
            suffix = "/habits/reset" if mutation == "reset" else "/habits"
            body = None if mutation == "reset" else {
                "key": "last_response_style" if mutation == "set_style" else "unrelated_choice",
                "value": {"choice": "retiring"},
            }
            caller = asyncio.create_task(user.post(path + suffix, json=body))
            assert await asyncio.to_thread(entered.wait, 3)
            caller.cancel()
            with pytest.raises(asyncio.CancelledError):
                await caller
            assert pending() and not pending(rid) and not pending(peer), (
                "A detached exact habit write is owned lifecycle work, not a private read embargo"
            )
            assert old.conversation._private_memory_generation == private_generation
            assert old.memory_admission.metrics()["pending_count"] >= 1
            assert style(old, peer) == peer_before
            exit_started = True
            with pytest.raises(TimeoutError, match="Memory work shutdown unconfirmed"):
                await asyncio.wait_for(lifecycle.__aexit__(None, None, None), 8)
            assert not old.process_shutdown_confirmed and pending() and not returned.is_set()
            with pytest.raises(RuntimeError, match="Previous runtime shutdown remains unconfirmed"):
                async with app.router.lifespan_context(app):
                    pytest.fail("An unconfirmed old explicit writer cannot authorize a new runtime")
            assert app.state.runtime is old
            release.set()
            assert await asyncio.to_thread(returned.wait, 3)
            await asyncio.wait_for(old.close(), 5)
            assert old.process_shutdown_confirmed and not pending()
            retired_floor = floor(old)
            if mutation == "reset":
                assert style(old) is None and retired_floor > before_floor
            elif mutation == "set_style":
                assert style(old).value == {"choice": "retiring"} and retired_floor > before_floor
            else:
                assert style(old) == before and retired_floor == before_floor
                assert any(h.key == "unrelated_choice" for h in old.memory.list_habits(rid))
        finally:
            release.set()
            if caller is not None and not caller.done():
                caller.cancel()
                await asyncio.gather(caller, return_exceptions=True)
            if not exit_started:
                await lifecycle.__aexit__(None, None, None)
            if not old.process_shutdown_confirmed:
                await asyncio.gather(old.close(), return_exceptions=True)

        async with app.router.lifespan_context(app):
            new = app.state.runtime
            assert new is not old and new.memory is not old.memory
            assert floor(new) == retired_floor and floor(new, peer) == peer_floor
            new.conversation.chat.client = new.conversation.speaker.client = mock
            voice = MacVoice(new, send)
            voice.attach()
            current = None
            try:
                await voice.event({
                    "event": "mic", "status": "listening",
                    "epoch": new.virtual_media.status(rid)["mic_epoch"],
                })
                (await user.post(path + "/start")).raise_for_status()
                for event in ("fresh-native-b", "fresh-native-c"):
                    current = asyncio.create_task(user.post(path + "/turn", json={
                        "event_id": event, "text": "Please give a fresh reply.",
                    }))
                    clip = await asyncio.wait_for(clips.get(), 4)
                    assert base64.b64decode(clip["pcm"]) == pcm
                    receipt = new.conversation.speaker.last_playback_receipt_for(rid)
                    await voice.event({"event": "ended", "id": clip["id"], "played": True})
                    result = (await asyncio.wait_for(current, 4)).raise_for_status().json()
                    assert result["action"] == "speak"
                    assert new.conversation.speaker.last_playback_confirmed_for(
                        rid, utterance_id=receipt.utterance_id,
                    )
                    row, = [
                        item for item in new.memory.list_outcomes(rid) if item.event_id == event
                    ]
                    assert row.outcome == "spoken_confirmed"
                    with new.memory._connect(rid) as db:
                        owner, = db.execute(
                            "SELECT source_event_id FROM learned_habits WHERE key=?",
                            ("last_response_style",),
                        ).fetchone()
                    assert owner == event and floor(new) > retired_floor
                    retired_floor = floor(new)
                assert style(new, peer) == peer_before and floor(new, peer) == peer_floor
                assert not new.coordinator.has_motion_authority(rid)
            finally:
                if current is not None and not current.done():
                    current.cancel()
                    await asyncio.gather(current, return_exceptions=True)
                await voice.close()


async def test_habit_mutations_use_bounded_required_admission_without_privacy_embargo(
    tmp_path, monkeypatch,
):
    import httpx
    from desk_robot.api import create_app
    from test_phase7_virtual_sessions import _make_settings, _set_env_tokens

    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path, two_pets=True)
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    rid, peer = "robot-01", "robot-02"
    entered, other_entered, release = Event(), Event(), Event()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + token}, trust_env=False,
        ) as user,
    ):
        runtime = app.state.runtime
        memory = runtime.memory
        original = memory.set_habit

        def held(robot_id, *args, **kwargs):
            (entered if robot_id == rid else other_entered).set()
            assert release.wait(5)
            return original(robot_id, *args, **kwargs)

        monkeypatch.setattr(memory, "set_habit", held)
        tasks = [
            asyncio.create_task(user.post(f"/v1/pet/{robot}/habits", json={
                "key": "last_response_style", "value": {"choice": robot},
            }))
            for robot in (rid, peer)
        ]
        pending = app.state._has_pending_memory_mutations
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            assert await asyncio.to_thread(other_entered.wait, 2)
            assert pending() and not pending(rid) and not pending(peer)
            refused = await asyncio.wait_for(user.post(f"/v1/pet/{rid}/habits/reset"), 1)
            assert refused.status_code == 503
            assert refused.json() == {"detail": "Required memory lane busy; retry"}
            assert memory.list_habits(rid) == memory.list_habits(peer) == []
        finally:
            release.set()
            results = await asyncio.gather(*tasks, return_exceptions=True)
        assert all(result.status_code == 200 for result in results)
        assert not pending()
        assert memory.list_habits(rid)[0].value == {"choice": rid}
        peer_before = memory.list_habits(peer)
        invalid = await user.post(f"/v1/pet/{rid}/habits", json={
            "key": "last_response_style", "source": " ", "value": {"choice": "invalid"},
        })
        assert invalid.status_code == 422
        assert memory.list_habits(rid)[0].value == {"choice": rid}
        reset = await user.post(f"/v1/pet/{rid}/habits/reset")
        assert reset.status_code == 200 and reset.json()["removed"] == 1
        assert memory.list_habits(rid) == []
        assert memory.list_habits(peer) == peer_before
