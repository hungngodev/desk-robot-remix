"""Private text replacement preserves the primary failure during cleanup."""

import asyncio
import os
from pathlib import Path

import pytest
from desk_robot.private_files import read_private_text, replace_private_text


@pytest.mark.parametrize("failure_type", [OSError, asyncio.CancelledError])
@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_failed_replacement_preserves_primary_error(tmp_path, monkeypatch, failure_type, cleanup_fails):
    destination = tmp_path / "credentials.env"
    destination.write_text("old", encoding="utf-8")
    failure = failure_type("original failure")
    real_unlink = Path.unlink

    def fail_replace(source, target):
        assert Path(source).stat().st_mode & 0o777 == 0o600
        assert target == destination
        raise failure

    def unlink(path, *args, **kwargs):
        if cleanup_fails and path.name.startswith(".desk-robot-"):
            raise PermissionError("private cleanup path")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "replace", fail_replace)
    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(failure_type) as caught:
        replace_private_text(destination, "new")
    assert caught.value is failure
    assert destination.read_text(encoding="utf-8") == "old"
    leftovers = list(tmp_path.glob(".desk-robot-*"))
    if cleanup_fails:
        assert caught.value.__notes__ == ["Private temporary file cleanup failed"]
        assert len(leftovers) == 1
        assert leftovers[0].stat().st_mode & 0o777 == 0o600
    else:
        assert not leftovers
        assert not getattr(caught.value, "__notes__", [])


@pytest.mark.parametrize("failure_type", [OSError, asyncio.CancelledError])
def test_failed_read_preserves_primary_error(tmp_path, monkeypatch, failure_type):
    path = tmp_path / "credentials.env"
    path.touch(mode=0o600)
    failure = failure_type("original failure")
    real_close = os.close
    opened_fd = None
    close_calls = []

    def fail_stat(fd):
        nonlocal opened_fd
        opened_fd = fd
        raise failure

    def fail_close(fd):
        if fd != opened_fd:
            return real_close(fd)
        close_calls.append(fd)
        real_close(fd)
        raise OSError("private cleanup detail")

    with monkeypatch.context() as patch:
        patch.setattr(os, "fstat", fail_stat)
        patch.setattr(os, "close", fail_close)
        with pytest.raises(failure_type) as caught:
            read_private_text(path)
    assert caught.value is failure
    assert caught.value.__notes__ == ["Private credential descriptor cleanup failed"]
    assert close_calls == [opened_fd]


def test_replace_private_text_receipt_and_pre_post_publication_failures(tmp_path, monkeypatch):
    from desk_robot import private_files
    from desk_robot.private_files import replace_private_text

    target = tmp_path / "state.json"
    receipt = replace_private_text(target, "first", fsync_dir=True)
    assert receipt == {"atomic_replace": True, "file_fsynced": True, "dir_fsynced": True}
    assert target.read_text(encoding="utf-8") == "first"

    def fail_replace(src, dst):
        raise OSError("disk full before replace")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_replace)
        with pytest.raises(OSError, match="disk full before replace"):
            replace_private_text(target, "second", fsync_dir=True)
    assert target.read_text(encoding="utf-8") == "first"

    def fail_dir_fsync(directory):
        raise OSError("dir fsync failed")

    with monkeypatch.context() as patch:
        patch.setattr(private_files, "_fsync_directory", fail_dir_fsync)
        with pytest.raises(OSError, match="dir fsync failed"):
            replace_private_text(target, "third", fsync_dir=True)
    # Post-publication directory fsync failure surfaces loudly instead of claiming durability.
    assert target.read_text(encoding="utf-8") == "third"
