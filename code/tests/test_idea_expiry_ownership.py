"""Current idea expiry is durable, but a no-due check is never a competing writer."""

import asyncio
import json
import sqlite3
import threading
import time
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path

import desk_robot.memory as memory_module
import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.memory import MemoryStore, MemoryWriteSealed
from standing_cue_fixture import seed_witness

RID = "robot-01"
PEER = "robot-02"
URL = f"/v1/pet/{RID}"


async def _until(predicate, timeout=3):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


@asynccontextmanager
async def _runtime(tmp_path, tokens, monkeypatch, provider=None, *, activity_interval_s=None):
    overrides = {
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
        "pet_quiet_hours": None,
    }
    if activity_interval_s is not None:
        overrides.update(
            pet_activity_min_interval_seconds=activity_interval_s,
            pet_activity_max_interval_seconds=activity_interval_s,
        )
    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml", overrides=overrides,
    )
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    monkeypatch.delenv(settings.speech_bridge_token_env, raising=False)
    app = create_app(settings)

    async def unexpected(request):
        pytest.fail(f"Unexpected request to local model: {request.url.path}")

    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.MockTransport(provider or unexpected), trust_env=False,
    ) as model, httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
        trust_env=False, headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
    ) as api:
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = model
        yield rt, api


async def _idea(api, summary, ttl=600):
    return (await api.post(URL + "/ideas", json={
        "summary": summary, "ttl_s": ttl,
    })).raise_for_status().json()


async def _reminder(api):
    return (await api.post(URL + "/reminders", json={
        "trigger_kind": "observation", "trigger_query": "silver pen",
        "message": "Synthetic independent reminder",
    })).raise_for_status().json()


def _idea_state(store, robot_id, idea_id):
    with store._connect(robot_id) as db:
        return db.execute(
            "SELECT state FROM short_lived_ideas WHERE id=?", (idea_id,),
        ).fetchone()[0]


@asynccontextmanager
async def _held_reminder_cancel(rt, api, monkeypatch, reminder_id):
    """Hold a genuine authorized required-lane SQLite commit at the source."""
    original_connect = rt.memory._connect
    original_cancel = rt.memory.cancel_standing_intent
    writer_local = threading.local()
    locked, release = threading.Event(), threading.Event()

    @contextmanager
    def hold_connection(robot_id, *args, **kwargs):
        with original_connect(robot_id, *args, **kwargs) as db:
            yield db
            if getattr(writer_local, "reminder_cancel", False) and db.in_transaction:
                assert db.execute("SELECT state FROM standing_intents WHERE id=?",
                                  (reminder_id,)).fetchone() == ("canceled",)
                locked.set()
                assert release.wait(3)

    def cancel(*args, **kwargs):
        writer_local.reminder_cancel = True
        try:
            return original_cancel(*args, **kwargs)
        finally:
            writer_local.reminder_cancel = False

    monkeypatch.setattr(rt.memory, "_connect", hold_connection)
    monkeypatch.setattr(rt.memory, "cancel_standing_intent", cancel)
    operation = asyncio.create_task(api.delete(URL + "/reminders/" + reminder_id))
    try:
        await _until(locked.is_set)
        yield release, operation
    finally:
        release.set()
        response = await asyncio.wait_for(operation, 3)
        assert response.raise_for_status().json()["state"] == "canceled"


@pytest.mark.parametrize("expires_while_planning", [True, False], ids=["expires", "live"])
async def test_exact_idea_retirement_after_current_local_planning_wait(
    tmp_path, tokens, monkeypatch, expires_while_planning,
):
    idea = unrelated = None
    final_rows = []
    observed_live = False

    async def provider(request):
        nonlocal observed_live
        assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
        messages = json.loads(request.content)["messages"]
        ctx = json.loads(next(m["content"] for m in reversed(messages) if m["role"] == "user"))
        rows = ctx.get("tool_results")
        if not rows:
            assert {idea["id"], unrelated["id"]} <= {row["id"] for row in ctx["ideas"]}
            assert time.time() < idea["expires_at"]
            observed_live = True
            if expires_while_planning:
                await asyncio.sleep(max(0, idea["expires_at"] - time.time()) + 0.07)
            else:
                await asyncio.sleep(0.8)
            assert (time.time() >= idea["expires_at"]) is expires_while_planning
            assert _idea_state(rt.memory, RID, idea["id"]) == "active"
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [
                {"id": "retire-exact-idea", "function": {
                    "name": "idea", "arguments": {"op": "retire", "idea_id": idea["id"]},
                }},
            ]}})
        final_rows.extend(rows)
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    async with _runtime(tmp_path, tokens, monkeypatch, provider) as (rt, api):
        unrelated = await _idea(api, "Synthetic independent ongoing idea")
        reminder = await _reminder(api)
        idea = await _idea(
            api, "Synthetic notebook experiment", 0.9 if expires_while_planning else 600,
        )
        result = (await api.post(URL + "/turn", json={
            "event_id": "current-exact-retire",
            "text": "Retire the notebook experiment idea, not my other thought.",
        })).raise_for_status().json()
        assert observed_live and len(final_rows) == 1
        assert final_rows == result["tool_results"]
        assert final_rows[0]["ok"] and final_rows[0]["call_id"] == "retire-exact-idea"
        expected = not expires_while_planning
        assert final_rows[0]["data"] == {
            "retired": expected, "idea_id": idea["id"], "state": "dismissed" if expected else None,
        }
        assert _idea_state(rt.memory, RID, idea["id"]) == ("dismissed" if expected else "expired")
        assert _idea_state(rt.memory, RID, unrelated["id"]) == "active"
        assert rt.memory.get_standing_intent(reminder["id"]).state == "armed"
        assert not result["motor_authorized"]


@pytest.mark.parametrize("crosses_ttl", [True, False], ids=["expires-under-lock", "still-live"])
async def test_normal_owner_delete_uses_wall_time_after_actual_writer_wait(
    tmp_path, tokens, monkeypatch, crosses_ttl,
):
    async with _runtime(tmp_path, tokens, monkeypatch) as (rt, api):
        unrelated = await _idea(api, "Synthetic independent tea idea")
        reminder = await _reminder(api)
        idea = await _idea(api, "Synthetic exact notebook idea", 0.9 if crosses_ttl else 600)
        original_dismiss = rt.memory.dismiss_idea
        entered = threading.Event()
        actual_times = {}

        def observe_dismiss(*args, **kwargs):
            actual_times["entry"] = time.time()
            entered.set()
            result = original_dismiss(*args, **kwargs)
            actual_times["return"] = time.time()
            return result

        monkeypatch.setattr(rt.memory, "dismiss_idea", observe_dismiss)
        async with _held_reminder_cancel(rt, api, monkeypatch, reminder["id"]) as (release, _):
            operation = asyncio.create_task(api.delete(URL + "/ideas/" + idea["id"]))
            try:
                await _until(entered.is_set)
                assert actual_times["entry"] < idea["expires_at"]
                if crosses_ttl:
                    await asyncio.sleep(max(0, idea["expires_at"] - time.time()) + 0.07)
                else:
                    await asyncio.sleep(0.3)
                assert not operation.done()
                actual_times["release"] = time.time()
                assert (actual_times["release"] >= idea["expires_at"]) is crosses_ttl
            finally:
                release.set()
            response = await asyncio.wait_for(operation, 3)
            assert actual_times["return"] >= actual_times["release"]
        assert response.status_code == (404 if crosses_ttl else 200)
        expected_state = "expired" if crosses_ttl else "dismissed"
        assert _idea_state(rt.memory, RID, idea["id"]) == expected_state
        assert _idea_state(rt.memory, RID, unrelated["id"]) == "active"


async def test_no_due_expiry_does_not_contend_with_actual_required_writer(
    tmp_path, tokens, monkeypatch,
):
    async with _runtime(tmp_path, tokens, monkeypatch) as (rt, api):
        idea = await _idea(api, "Synthetic still-current idea")
        reminder = await _reminder(api)
        async with _held_reminder_cancel(rt, api, monkeypatch, reminder["id"]) as (release, writer):
            # Both ordinary store methods must finish their no-due reads
            # while the actual unrelated writer is still uncommitted.
            checks = [
                asyncio.create_task(asyncio.to_thread(fn, RID))
                for fn in (rt.memory.expire_ideas, rt.memory.expire_due_intents)
            ]
            finished, pending = await asyncio.wait(checks, timeout=0.5)
            if pending:
                release.set()
                await asyncio.gather(*checks, return_exceptions=True)
                pytest.fail("No-due housekeeping waited on a competing SQLite writer")
            assert len(finished) == 2 and [task.result() for task in checks] == [0, 0]
            assert not writer.done() and not release.is_set()
        assert _idea_state(rt.memory, RID, idea["id"]) == "active"


def test_true_due_maintenance_preserves_claimed_peer_and_durable_terminal_state(tmp_path):
    store = MemoryStore(tmp_path / "private", [RID, PEER])
    now = time.time()
    due_idea = store.save_idea(RID, "Exact due idea", expires_at=now - 1)
    live_idea = store.save_idea(RID, "Exact live idea", expires_at=now + 100)
    peer_idea = store.save_idea(PEER, "Exact peer due idea", expires_at=now - 1)
    due = store.create_standing_intent(RID, "observation", "notebook", "Exact due reminder",
                                      deadline_at=now - 1)
    claimed = store.create_standing_intent(RID, "observation", "key", "Exact claimed reminder",
                                          deadline_at=now + 1)
    source = seed_witness(store, RID, "The key is on the desk")
    claimed = store.claim_standing_intent(claimed, "attempt-1", source=source, now=now)
    assert claimed is not None
    peer = store.create_standing_intent(PEER, "observation", "pen", "Exact peer reminder",
                                       deadline_at=now - 1)

    assert store.expire_ideas(RID, now=now + 2) == 1
    assert store.expire_due_intents(RID, now=now + 2) == 1
    assert _idea_state(store, RID, due_idea.id) == "expired"
    assert _idea_state(store, RID, live_idea.id) == "active"
    assert _idea_state(store, PEER, peer_idea.id) == "active"
    expired = store.get_standing_intent(due.id)
    assert expired.state == "expired" and expired.revision == due.revision + 1
    assert store.get_standing_intent(claimed.id) == claimed
    assert store.get_standing_intent(peer.id) == peer
    # A materialized expired record never becomes active on a backward cutoff.
    assert [idea.id for idea in store.list_active_ideas(RID, now=now - 2)] == [live_idea.id]
    assert store.expire_ideas(RID, now=now + 2) == 0
    assert store.expire_due_intents(RID, now=now + 2) == 0


@pytest.mark.parametrize("sealed", [False, True], ids=["forgotten-source", "sealed-source"])
def test_exact_expired_materialization_respects_source_and_pet_owner(tmp_path, monkeypatch, sealed):
    monkeypatch.setattr(memory_module, "_MAX_DELETED_EPISODE_IDS", 1)
    store = MemoryStore(tmp_path / "private", [RID, PEER])
    now = time.time()
    expired = store.save_idea(RID, "Exact expired thought", expires_at=now - 1)
    peer = store.save_idea(PEER, "Exact peer expired thought", expires_at=now - 1)
    store.forget_episode(RID, "forgotten-source")
    if sealed:
        store.forget_episode(RID, "overflow-source")
        source, error = "new-source", MemoryWriteSealed
    else:
        source, error = "forgotten-source", ValueError
    with pytest.raises(error):
        store.dismiss_idea(expired.id, robot_id=RID, source_event_id=source)
    assert _idea_state(store, RID, expired.id) == "active"
    assert store.dismiss_idea(peer.id, robot_id=RID) is None
    assert _idea_state(store, PEER, peer.id) == "active"
    # A genuinely source-free same-pet operator request may retire its exact
    # logical expiry independently of a sealed event-linked write lane.
    assert store.dismiss_idea(expired.id, robot_id=RID) is None
    assert _idea_state(store, RID, expired.id) == "expired"
    assert _idea_state(store, PEER, peer.id) == "active"


@pytest.mark.parametrize("stop", ["expiry", "dismiss", "forget"])
def test_new_promotion_requires_live_idea_but_retry_keeps_the_project(tmp_path, stop):
    store = MemoryStore(tmp_path / "private", [RID])
    original = store.save_idea(RID, "Original", now=1000, ttl_s=60)
    saved = store.create_project(RID, "First", origin_idea_id=original.id, now=1059)
    other = store.save_idea(RID, "Second", now=1000, ttl_s=60, source_event_id="second")
    now = 1060 if stop == "expiry" else 1059
    if stop == "dismiss":
        store.dismiss_idea(other.id, robot_id=RID, now=now)
    elif stop == "forget":
        store.forget_linked_context(RID, event_ids=("second",))

    with pytest.raises(ValueError, match="Origin idea"):
        store.create_project(RID, "Too late", origin_idea_id=other.id, now=now)
    assert store.create_project(RID, "Replay", origin_idea_id=original.id, now=1070) == saved
    assert store.list_projects(RID) == [saved]


def test_idea_must_still_be_live_when_the_project_writer_starts(tmp_path, monkeypatch):
    store = MemoryStore(tmp_path / "private", [RID])
    idea = store.save_idea(RID, "Expiring", now=1000, ttl_s=60)
    connect = store._connect
    now = 1059

    @contextmanager
    def delayed_writer(robot_id):
        def advance(statement):
            nonlocal now
            if statement == "BEGIN IMMEDIATE":
                now = idea.expires_at

        with connect(robot_id) as db:
            db.set_trace_callback(advance)
            yield db

    monkeypatch.setattr(store, "_connect", delayed_writer)
    monkeypatch.setattr(time, "time", lambda: now)
    with pytest.raises(ValueError, match="Origin idea"):
        store.create_project(RID, "Late project", origin_idea_id=idea.id)
    assert not store.list_projects(RID)


def test_explicit_dismiss_cutoff_keeps_caller_time_semantics(tmp_path):
    store = MemoryStore(tmp_path / "private", [RID])
    then = time.time() - 30
    idea = store.save_idea(RID, "Explicit cutoff idea", now=then, expires_at=then + 10)
    result = store.dismiss_idea(idea.id, robot_id=RID, now=then + 5)
    assert result is not None and result.state == "dismissed"
    assert result.updated_at == then + 5


def test_explicit_revisit_cutoff_keeps_caller_time_semantics(tmp_path):
    store = MemoryStore(tmp_path / "private", [RID])
    then = time.time() - 30
    idea = store.save_idea(RID, "Explicit revisit cutoff", now=then, expires_at=then + 10)
    result = store.revisit_idea(idea.id, robot_id=RID, now=then + 5, extend_ttl_s=12)
    assert result is not None and result.updated_at == then + 5
    assert result.expires_at == then + 17 and result.source_event_id == idea.source_event_id
    assert store.revisit_idea(idea.id, robot_id=RID, now=then + 17) is None


async def test_idea_list_readonly_and_delete_real_storage_failure(
    tmp_path, tokens, monkeypatch,
):
    async with _runtime(tmp_path, tokens, monkeypatch) as (rt, api):
        target = await _idea(api, "Synthetic exact manual thought")
        unrelated = await _idea(api, "Synthetic independent current thought")
        due = await _idea(api, "Synthetic expired independent thought", 0.08)
        await asyncio.sleep(0.12)
        path = rt.memory.root / f"{RID}.sqlite3"
        # A genuine independent RESERVED lease still allows read-only queries.
        # The selected Idea DELETE uses the real stock SQLite busy timeout.
        with closing(sqlite3.connect(path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            try:
                listed = await api.get(URL + "/ideas")
                assert listed.status_code == 200
                assert {idea["id"] for idea in listed.json()["ideas"]} == {
                    target["id"], unrelated["id"],
                }
                assert _idea_state(rt.memory, RID, due["id"]) == "active"
                response = await api.delete(URL + "/ideas/" + target["id"])
            finally:
                writer.rollback()
        assert response.status_code == 503
        assert response.json() == {"detail": "Local memory unavailable"}
        assert not rt._has_pending_memory_mutations()
        assert _idea_state(rt.memory, RID, target["id"]) == "active"
        assert _idea_state(rt.memory, RID, unrelated["id"]) == "active"
        retry = await api.delete(URL + "/ideas/" + target["id"])
        assert retry.status_code == 200 and retry.json()["state"] == "dismissed"
        assert (await api.delete(URL + "/ideas/" + target["id"])).status_code == 404
        assert (await api.delete(URL + "/ideas/bad%20ID")).status_code == 422
        assert (await api.delete(URL + "/ideas/" + due["id"])).status_code == 404
        assert _idea_state(rt.memory, RID, due["id"]) == "expired"
        assert _idea_state(rt.memory, RID, unrelated["id"]) == "active"
