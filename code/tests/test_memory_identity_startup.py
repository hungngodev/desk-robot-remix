"""A private SQLite file must establish existing ownership before initialization."""

import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest
from desk_robot.api import create_app
from desk_robot.memory import MemoryStore
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens

ORIGINAL = "robot-01"
OTHER = "robot-02"
VALUE = "Synthetic private original-pet core preference"


def _single_settings(tmp_path, robot_id):
    settings = _make_settings(tmp_path, two_pets=True)
    settings.robots = [robot for robot in settings.robots if robot.id == robot_id]
    settings.pet_autostart_enabled = False
    return settings


async def _runtime(settings):
    return await Runtime.create(settings, chat=SimulatedChat(), speaker=SimulatedSpeaker())


@pytest.mark.parametrize(
    "missing_identity,rename",
    [(False, True), (True, True), (True, False)],
    ids=["intact-wrong-pet", "unbound-wrong-pet", "unbound-original-name"],
)
async def test_current_core_only_store_rejects_unknown_private_owner(
    tmp_path, monkeypatch, missing_identity, rename,
):
    op, _ = _set_env_tokens(monkeypatch)
    auth = {"Authorization": f"Bearer {op}"}
    settings = _single_settings(tmp_path, ORIGINAL)
    first = await _runtime(settings)
    async with _open_app(create_app(settings, runtime=first)) as (_, client):
        saved = await client.put(
            f"/v1/pet/{ORIGINAL}/core-memory/favorite_game", headers=auth,
            json={"value": VALUE},
        )
        assert saved.status_code == 200 and saved.json()["changed"]
        own = (await client.get(
            f"/v1/pet/{ORIGINAL}/core-memory", headers=auth,
        )).raise_for_status().json()
        assert own["robot_id"] == ORIGINAL and own["core_facts"][0]["value"] == VALUE
        assert (await client.get(
            f"/v1/pet/{ORIGINAL}/memories", headers=auth,
        )).raise_for_status().json()["records"] == []
    assert first.process_shutdown_confirmed

    # An ordinary same-owner restart remains supported.
    settings = _single_settings(tmp_path, ORIGINAL)
    reopened = await _runtime(settings)
    async with _open_app(create_app(settings, runtime=reopened)) as (_, client):
        assert (await client.get(
            f"/v1/pet/{ORIGINAL}/core-memory", headers=auth,
        )).raise_for_status().json() == own
    assert reopened.process_shutdown_confirmed

    path = settings.memory_dir / f"{ORIGINAL}.sqlite3"
    if missing_identity:
        # Explicitly model an unsupported, damaged identity-less synthetic file,
        # not an alternative legacy schema or an authorized memory mutation.
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP TABLE memory_identity")
            assert db.execute("SELECT COUNT(*) FROM memories").fetchone() == (0,)
            assert db.execute("SELECT value FROM core_facts").fetchone() == (VALUE,)
    requested = OTHER if rename else ORIGINAL
    if rename:
        renamed = path.with_name(f"{requested}.sqlite3")
        path.rename(renamed)
        path = renamed
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    settings = _single_settings(tmp_path, requested)

    try:
        unexpected = await _runtime(settings)
    except ValueError as exc:
        expected = (
            "Private memory database identity unavailable" if missing_identity
            else "Private memory database identity mismatch"
        )
        assert str(exc) == expected
    else:
        # On a broken implementation, exercise and close the actual admitted
        # runtime before failing, rather than leaking a test-owned worker.
        async with _open_app(create_app(settings, runtime=unexpected)) as (_, client):
            exposed = (await client.get(
                f"/v1/pet/{requested}/core-memory", headers=auth,
            )).raise_for_status().json()
            assert exposed["robot_id"] == requested
            assert exposed["core_facts"][0]["value"] == VALUE
        pytest.fail("A private store with an unknown or wrong owner was admitted")

    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT value FROM core_facts").fetchone() == (VALUE,)
        if missing_identity:
            assert db.execute(
                "SELECT name FROM sqlite_master WHERE name='memory_identity'"
            ).fetchone() is None
        else:
            assert db.execute("SELECT robot_id FROM memory_identity").fetchone() == (ORIGINAL,)


async def test_genuinely_empty_database_can_bind_on_first_start(tmp_path, monkeypatch):
    op, _ = _set_env_tokens(monkeypatch)
    auth = {"Authorization": f"Bearer {op}"}
    settings = _single_settings(tmp_path, ORIGINAL)
    settings.memory_dir.mkdir(mode=0o700)
    path = settings.memory_dir / f"{ORIGINAL}.sqlite3"
    path.touch(mode=0o600)
    assert path.stat().st_size == 0
    runtime = await _runtime(settings)
    async with _open_app(create_app(settings, runtime=runtime)) as (_, client):
        data = (await client.get(
            f"/v1/pet/{ORIGINAL}/core-memory", headers=auth,
        )).raise_for_status().json()
        assert data["robot_id"] == ORIGINAL and data["core_facts"] == []
    assert runtime.process_shutdown_confirmed
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT robot_id FROM memory_identity").fetchone() == (ORIGINAL,)


def test_fresh_initialization_failure_rolls_back_identity_and_retries(tmp_path, monkeypatch):
    path = tmp_path / "pet1.sqlite3"
    connect = sqlite3.connect

    class BrokenRebuild(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            if sql == "INSERT INTO memories_fts(memories_fts) VALUES ('rebuild')":
                raise sqlite3.OperationalError("synthetic first-start FTS rebuild failure")
            return super().execute(sql, parameters)

    with monkeypatch.context() as patch:
        patch.setattr(
            sqlite3, "connect", lambda *a, **k: connect(*a, **k, factory=BrokenRebuild),
        )
        with pytest.raises(sqlite3.OperationalError, match="synthetic first-start"):
            MemoryStore(tmp_path, ["pet1"])

    with closing(connect(path)) as db:
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == []
    store = MemoryStore(tmp_path, ["pet1"])
    with store._connect("pet1") as db:
        assert db.execute("SELECT robot_id FROM memory_identity").fetchall() == [("pet1",)]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_concurrent_initialization_of_empty_database_uses_one_binding(tmp_path):
    path = tmp_path / "pet1.sqlite3"
    path.touch(mode=0o600)
    ready = Barrier(2)

    def open_store():
        ready.wait(timeout=5)
        return MemoryStore(tmp_path, ["pet1"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = (pool.submit(open_store) for _ in range(2))
        stores = [first.result(timeout=10), second.result(timeout=10)]
    for store in stores:
        with store._connect("pet1") as db:
            assert db.execute("SELECT robot_id FROM memory_identity").fetchall() == [("pet1",)]
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
