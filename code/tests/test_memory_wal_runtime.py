"""Existing WAL is preserved and refused before opening on unpatched runtimes."""

import hashlib
import sqlite3

import pytest
from desk_robot.memory import MemoryStore


@pytest.mark.parametrize("version,allowed", [
    ((3, 44, 5), False), ((3, 44, 6), True), ((3, 44, 7), True),
    ((3, 45, 0), False), ((3, 50, 6), False), ((3, 50, 7), True),
    ((3, 51, 0), False), ((3, 51, 2), False), ((3, 51, 3), True),
    ((3, 52, 0), True),
])
def test_existing_wal_uses_patched_runtime_without_changing_journal(
    tmp_path, monkeypatch, version, allowed,
):
    root = tmp_path / "memory"
    MemoryStore(root, ["pip"])
    path = root / "pip.sqlite3"
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    connect = sqlite3.connect
    opens = []

    def observed_connect(*args, **kwargs):
        opens.append(True)
        return connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "sqlite_version_info", version)
    monkeypatch.setattr(sqlite3, "connect", observed_connect)
    if allowed:
        assert MemoryStore(root, ["pip"]).count("pip") == 0
        assert opens
    else:
        with pytest.raises(RuntimeError, match="Existing WAL robot memory requires SQLite"):
            MemoryStore(root, ["pip"])
        assert not opens
        assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert path.read_bytes()[18:20] == b"\x02\x02"


def test_rollback_journal_remains_usable_on_older_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 40, 1))
    memory = MemoryStore(tmp_path / "memory", ["pip"])
    assert memory.count("pip") == 0
    assert (memory.root / "pip.sqlite3").read_bytes()[18:20] == b"\x01\x01"
