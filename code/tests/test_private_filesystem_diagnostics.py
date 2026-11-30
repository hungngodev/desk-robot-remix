"""Private OS error filenames never escape memory or command boundaries."""

import os
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace

import pytest
from desk_robot import cli
from desk_robot.memory import MemoryStore


def _assert_private(error):
    assert "synthetic-private-path" not in "".join(traceback.format_exception(error))
    assert error.__context__ is None
    assert error.__cause__ is None


@pytest.mark.parametrize("failure", [
    OSError, PermissionError, FileNotFoundError, IsADirectoryError, NotADirectoryError,
])
@pytest.mark.parametrize("operation", ["mkdir", "lstat", "chmod"])
def test_memory_startup_redacts_os_paths(tmp_path, monkeypatch, failure, operation):
    root = tmp_path / "synthetic-private-path"

    def denied(*args, **kwargs):
        raise failure(13, "synthetic-private-path operation failed", str(root))

    with monkeypatch.context() as patch:
        patch.setattr(os if operation == "chmod" else Path, operation, denied)
        with pytest.raises(OSError) as caught:
            MemoryStore(root, ["pip"])
    _assert_private(caught.value)
    assert "memory" in str(caught.value)


@pytest.mark.parametrize("operation", ["lstat", "iterdir", "open", "fstat", "fchmod"])
def test_runtime_memory_filesystem_errors_are_redacted_and_recover(
    tmp_path, monkeypatch, operation,
):
    root = tmp_path / "synthetic-private-path"
    memory = MemoryStore(root, ["pip"])

    def denied(*args, **kwargs):
        raise PermissionError(13, "synthetic-private-path denied", str(root))

    with monkeypatch.context() as patch:
        patch.setattr(Path if operation in {"lstat", "iterdir"} else os, operation, denied)
        with pytest.raises(PermissionError) as caught:
            memory.count("pip")
    _assert_private(caught.value)
    assert memory.count("pip") == 0


@pytest.mark.parametrize("failure,category", [
    (PermissionError, "permission denied"), (FileNotFoundError, "file unavailable"),
    (IsADirectoryError, "file type invalid"), (NotADirectoryError, "file type invalid"),
    (OSError, "file operation failed"),
])
def test_cli_filesystem_diagnostic_omits_private_error_chain(
    tmp_path, monkeypatch, capsys, failure, category,
):
    settings = SimpleNamespace(mode="simulation")
    monkeypatch.setattr(cli, "load_settings", lambda _: settings)
    monkeypatch.setattr(sys, "argv", ["desk-robot", "--secrets", "local.env", "doctor"])

    def denied(_path):
        # OSError(13, ...) is automatically a PermissionError in Python.
        errno = 5 if failure is OSError else 13
        raise failure(
            errno, "synthetic-private-path failed", str(tmp_path / "synthetic-private-path"),
        )

    monkeypatch.setattr(cli, "load_env", denied)
    with pytest.raises(SystemExit) as caught:
        cli.main()
    assert caught.value.code == 1
    output = capsys.readouterr()
    assert category in output.err
    assert "synthetic-private-path" not in output.out + output.err
    _assert_private(caught.value)
