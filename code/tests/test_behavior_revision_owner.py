"""Actual operator behavior revisions own their durable and live policy settlement."""

import asyncio
import json
import threading
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings

RID = "robot-01"
API = f"/v1/pet/{RID}"


def _app(tmp_path, monkeypatch):
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
            "pet_quiet_hours": None,
        },
    )
    cfg.pet_autostart_enabled = False
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    return create_app(cfg)


def _operator(app, tokens):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
        headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
        trust_env=False,
    )


async def _save(user, revision, enabled, interval, *, cap=40):
    response = await user.post(API + "/constraints", json={
        "expected_revision": revision, "backoff_enabled": enabled,
        "max_utterance_chars": cap, "activity_interval_s": interval,
    })
    return response.raise_for_status().json()


async def _mutate(user, mutation):
    if mutation == "undo":
        return (await user.post(API + "/behavior/undo", json={
            "target_revision": 1,
        })).raise_for_status().json()
    if mutation == "behavior":
        return (await user.post(API + "/behavior", json={
            "expected_revision": 2,
            "character": "Curious about tea and books.",
            "preferences": ["Be concise"],
        })).raise_for_status().json()
    return await _save(user, 2, True, 45)


async def _current(user):
    return (await user.get(API + "/constraints")).raise_for_status().json()


def _assert_live(runtime, revision, constraints):
    live_revision, live_constraints = runtime.pet._synced_constraints[RID]
    assert live_revision == revision and live_constraints.as_dict() == constraints
    assert (
        runtime.pet.proactive_bids._backoff_enabled_by_robot[RID]
        is constraints["backoff_enabled"]
    )


async def _wait_owned_mutations(app):
    async with asyncio.timeout(3):
        while app.state._has_pending_memory_mutations():
            await asyncio.sleep(0.005)


def _mutation_method(mutation):
    return "undo_behavior_revision" if mutation == "undo" else "save_behavior_revision"


def _record_behavior_reads(runtime, monkeypatch):
    owner_thread = threading.get_ident()
    read_threads = []
    original = runtime.memory.get_effective_behavior

    def read(*args, **kwargs):
        read_threads.append(threading.get_ident())
        return original(*args, **kwargs)

    monkeypatch.setattr(runtime.memory, "get_effective_behavior", read)
    return read_threads, owner_thread


@pytest.mark.parametrize("mutation", ["undo", "constraints", "behavior"])
@pytest.mark.parametrize("detached", [True, False])
async def test_actual_behavior_write_syncs_committed_policy_without_caller(
    tmp_path, tokens, monkeypatch, mutation, detached,
):
    app = _app(tmp_path, monkeypatch)
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    prompts = []

    async def provider(request):
        assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
        payload = json.loads(request.content)
        prompts.append(json.loads(next(
            m["content"] for m in reversed(payload["messages"]) if m["role"] == "user"
        )))
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    async with (
        app.router.lifespan_context(app),
        _operator(app, tokens) as user,
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as model,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = model
        seed = await _save(user, 0, True, 45)
        previous = await _save(user, 1, False, 90)
        expected = previous["constraints"] if mutation == "behavior" else seed["constraints"]
        assert previous["revision"] == 2
        _assert_live(rt, 2, previous["constraints"])
        private_generation = dict(rt.conversation._private_memory_generation)
        method = _mutation_method(mutation)
        original = getattr(rt.memory, method)
        read_threads, owner_thread = _record_behavior_reads(rt, monkeypatch)

        def held(*args, **kwargs):
            entered.set()
            try:
                assert release.wait(8)
                return original(*args, **kwargs)
            finally:
                finished.set()

        monkeypatch.setattr(rt.memory, method, held)
        task = asyncio.create_task(_mutate(user, mutation))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            assert await _current(user) == previous
            pending = app.state._has_pending_memory_mutations
            assert pending() and not pending(RID)
            if detached:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert pending() and not finished.is_set()
            release.set()
            if not detached:
                assert (await task)["revision"] == 3
            assert await asyncio.to_thread(finished.wait, 3)
            await _wait_owned_mutations(app)
            persisted = await _current(user)
            assert persisted["revision"] == 3 and persisted["constraints"] == expected
            if mutation == "behavior":
                profile = (await user.get(API + "/profile")).raise_for_status().json()
                assert profile["character"] == "Curious about tea and books."
                assert profile["preferences"] == ["Be concise"]
            assert read_threads and owner_thread not in read_threads
            _assert_live(rt, 3, persisted["constraints"])

            # A genuine subsequent model admission owns the same revision and
            # uses the exact current policy, not a separate stale tracker.
            answer = (await user.post(API + "/turn", json={
                "event_id": "observe-revision-after-detached-commit",
                "text": "A straightforward current local question.",
            })).raise_for_status().json()
            assert answer["action"] == "silence" and len(prompts) == 1
            _assert_live(rt, 3, persisted["constraints"])
            rows = (await user.get(API + "/outcomes")).raise_for_status().json()["outcomes"]
            row = next(r for r in rows if r["event_id"] == "observe-revision-after-detached-commit")
            assert row["revision"] == 3

            monkeypatch.setattr(rt.memory, method, original)
            newer = await _save(user, 3, False, 75)
            assert newer["revision"] == 4 and await _current(user) == newer
            _assert_live(rt, 4, newer["constraints"])
            assert rt.conversation._private_memory_generation == private_generation
            assert not rt.coordinator.has_motion_authority(RID)
        finally:
            release.set()
            if entered.is_set():
                await asyncio.to_thread(finished.wait, 3)
            if not task.done():
                await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("mutation", ["undo", "constraints", "behavior"])
async def test_actual_older_commit_receipt_cannot_revert_newer_live_policy(
    tmp_path, tokens, monkeypatch, mutation,
):
    app = _app(tmp_path, monkeypatch)
    committed, release = threading.Event(), threading.Event()
    async with app.router.lifespan_context(app), _operator(app, tokens) as user:
        rt = app.state.runtime
        seed = await _save(user, 0, True, 45)
        prior = await _save(user, 1, False, 90)
        character_edit = mutation == "behavior"
        expected = prior["constraints"] if character_edit else seed["constraints"]
        _assert_live(rt, 2, prior["constraints"])
        method = _mutation_method(mutation)
        original = getattr(rt.memory, method)
        read_threads, owner_thread = _record_behavior_reads(rt, monkeypatch)

        def hold_after_commit(*args, **kwargs):
            profile = original(*args, **kwargs)
            if profile.revision == 3:
                assert profile.constraints.as_dict() == expected
                committed.set()
                assert release.wait(8)
            return profile

        monkeypatch.setattr(rt.memory, method, hold_after_commit)
        older = asyncio.create_task(_mutate(user, mutation))
        try:
            assert await asyncio.to_thread(committed.wait, 3)
            assert not older.done()
            old_durable = await _current(user)
            assert old_durable["revision"] == 3
            assert old_durable["constraints"] == expected
            # For character-only A, newer B changes cap/backoff as well as interval.
            newer = await asyncio.wait_for(
                _save(user, 3, character_edit, 75, cap=22 if character_edit else 40),
                3,
            )
            assert newer["revision"] == 4 and await _current(user) == newer
            _assert_live(rt, 4, newer["constraints"])
            release.set()
            old_result = await asyncio.wait_for(older, 3)
            assert old_result["revision"] == 3
            assert old_result["constraints"] == expected
            if character_edit:
                profile = (await user.get(API + "/profile")).raise_for_status().json()
                assert old_result["character"] == profile["character"]
                assert profile["character"] == "Curious about tea and books."
                assert old_result["preferences"] == profile["preferences"] == ["Be concise"]
            assert await _current(user) == newer
            _assert_live(rt, 4, newer["constraints"])
            assert read_threads and owner_thread not in read_threads
        finally:
            release.set()
            if not older.done():
                await asyncio.gather(older, return_exceptions=True)


@pytest.mark.parametrize("mutation", ["undo", "constraints", "behavior"])
async def test_detached_actual_behavior_worker_owns_old_runtime_until_commit(
    tmp_path, tokens, monkeypatch, mutation,
):
    app = _app(tmp_path, monkeypatch)
    entered, release, returned = threading.Event(), threading.Event(), threading.Event()
    async with _operator(app, tokens) as user:
        lifecycle = app.router.lifespan_context(app)
        await lifecycle.__aenter__()
        old = app.state.runtime
        exit_started = False
        caller = None
        try:
            initial = await _save(user, 0, True, 45)
            current_2 = await _save(user, 1, False, 90)
            expected = (
                current_2["constraints"] if mutation == "behavior" else initial["constraints"]
            )
            private_generation = dict(old.conversation._private_memory_generation)
            method = _mutation_method(mutation)
            original = getattr(old.memory, method)

            def held(*args, **kwargs):
                entered.set()
                try:
                    assert release.wait(12)
                    return original(*args, **kwargs)
                finally:
                    returned.set()

            monkeypatch.setattr(old.memory, method, held)
            caller = asyncio.create_task(_mutate(user, mutation))
            assert await asyncio.to_thread(entered.wait, 3)
            caller.cancel()
            with pytest.raises(asyncio.CancelledError):
                await caller
            pending = app.state._has_pending_memory_mutations
            assert pending() and not pending(RID)
            assert old.conversation._private_memory_generation == private_generation
            assert await _current(user) == current_2 and not returned.is_set()
            exit_started = True
            with pytest.raises(TimeoutError, match="Memory work shutdown unconfirmed"):
                await asyncio.wait_for(lifecycle.__aexit__(None, None, None), 8)
            assert not old.process_shutdown_confirmed and pending() and not returned.is_set()
            with pytest.raises(RuntimeError, match="Previous runtime shutdown remains unconfirmed"):
                async with app.router.lifespan_context(app):
                    pytest.fail("Unconfirmed behavior writer cannot authorize a new Runtime")
            assert app.state.runtime is old
            release.set()
            assert await asyncio.to_thread(returned.wait, 3)
            await asyncio.wait_for(old.close(), 5)
            assert old.process_shutdown_confirmed and not pending()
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
            fresh = app.state.runtime
            assert fresh is not old and fresh.memory is not old.memory
            restored = await _current(user)
            assert restored["revision"] == 3 and restored["constraints"] == expected
            if mutation == "behavior":
                profile = (await user.get(API + "/profile")).raise_for_status().json()
                assert profile["character"] == "Curious about tea and books."
                assert profile["preferences"] == ["Be concise"]
            _assert_live(fresh, 3, restored["constraints"])
            newer = await _save(user, 3, False, 75)
            assert newer["revision"] == 4 and await _current(user) == newer
            _assert_live(fresh, 4, newer["constraints"])
            assert not fresh.coordinator.has_motion_authority(RID)
