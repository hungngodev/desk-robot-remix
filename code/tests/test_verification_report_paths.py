"""Verification receipts must stay in the explicitly selected directory."""
import errno
import importlib.util
import json
import stat
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "desk_robot_verify_report_paths", ROOT / "code/scripts/verify_system.py"
)
verify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify)


@pytest.fixture
def calls():
    return []


@pytest.fixture
def report_runner(monkeypatch, tmp_path, calls):
    stage = ("test-stage", ["true"], tmp_path, 1)
    monkeypatch.setattr(verify, "steps", lambda suite, build: [stage])

    def snapshot():
        calls.append("snapshot")
        return {
            "sha": "a" * 40, "tracked_clean": True,
            "root_tree_intact": True, "error": None,
        }

    monkeypatch.setattr(verify, "source_snapshot", snapshot)

    def run_report(report, before_write=lambda: None):
        def run_stage(*args):
            calls.append("stage")
            before_write()
            return {
                "name": "test-stage", "pass": True, "exit_code": 0,
                "elapsed_s": 0.01, "output_tail": "", "error": None,
            }

        monkeypatch.setattr(verify, "run", run_stage)
        monkeypatch.setattr(verify.sys, "argv", [
            "verify_system.py", "--suite", "body", "--report", str(report),
        ])
        return verify.main()

    return run_report


@pytest.mark.parametrize("nested", [False, True])
def test_report_rejects_redirected_parent(tmp_path, report_runner, calls, nested):
    target = tmp_path / "unselected"
    target.mkdir()
    parent = tmp_path / "reports"
    parent.symlink_to(target, target_is_directory=True)
    report = parent / "child" / "receipt.json" if nested else parent / "receipt.json"
    with pytest.raises(SystemExit) as error:
        report_runner(report)
    assert error.value.code == 1
    assert calls == []
    assert list(target.iterdir()) == []


def test_report_rejects_dangling_parent(tmp_path, report_runner, calls):
    target = tmp_path / "unselected"
    parent = tmp_path / "reports"
    parent.symlink_to(target, target_is_directory=True)
    with pytest.raises(SystemExit) as error:
        report_runner(parent / "child" / "receipt.json")
    assert error.value.code == 1
    assert calls == []
    assert not target.exists()


@pytest.mark.parametrize(("as_parent", "status"), [(True, 1), (False, 2)])
def test_report_rejects_regular_file_early(tmp_path, report_runner, calls, as_parent, status):
    existing = tmp_path / "existing"
    existing.write_text("keep")
    with pytest.raises(SystemExit) as error:
        report_runner(existing / "receipt.json" if as_parent else existing)
    assert error.value.code == status
    assert calls == []
    assert existing.read_text() == "keep"


def test_report_rechecks_parent_after_stages(tmp_path, report_runner, calls):
    target = tmp_path / "unselected"
    target.mkdir()
    parent = tmp_path / "reports"
    parent.mkdir()

    def change_parent():
        parent.rmdir()
        parent.symlink_to(target, target_is_directory=True)

    with pytest.raises(SystemExit) as error:
        report_runner(parent / "receipt.json", change_parent)
    assert error.value.code == 1
    assert calls == ["snapshot", "stage", "snapshot"]
    assert list(target.iterdir()) == []


def test_report_creates_real_nested_directories(tmp_path, report_runner, calls):
    report = tmp_path / "reports" / "body" / "receipt.json"

    def check_deferred_creation():
        assert not (tmp_path / "reports").exists()

    assert report_runner(report, check_deferred_creation) == 0
    assert calls == ["snapshot", "stage", "snapshot"]
    receipt = json.loads(report.read_text(encoding="utf-8"))
    assert receipt["source_suite_pass"] is True
    assert receipt["physical_hardware_verified"] is False
    assert receipt["assembly_ready"] is False


def test_report_refuses_parent_traversal(tmp_path, report_runner, calls):
    parent = tmp_path / "reports"
    parent.mkdir()
    with pytest.raises(SystemExit) as error:
        report_runner(parent / ".." / "receipt.json")
    assert error.value.code == 1
    assert calls == []
    assert not (tmp_path / "receipt.json").exists()


@pytest.mark.parametrize("failure_at", ["write", "close"])
def test_report_write_failure_can_retry_same_output(
    tmp_path, report_runner, monkeypatch, capsys, failure_at,
):
    report = tmp_path / "receipt.json"
    fdopen = verify.os.fdopen

    @contextmanager
    def fail_after_prefix(*args, **kwargs):
        with fdopen(*args, **kwargs) as stream:
            def write(contents):
                stream.write(contents[:32])
                stream.flush()
                if failure_at == "write":
                    raise OSError(errno.ENOSPC, "synthetic write failure")
            yield SimpleNamespace(write=write)
        raise OSError(errno.ENOSPC, "synthetic close failure")

    with monkeypatch.context() as failure:
        failure.setattr(verify.os, "fdopen", fail_after_prefix)
        with pytest.raises(SystemExit) as error:
            report_runner(report)

    assert error.value.code == 1
    output = capsys.readouterr()
    assert "Cannot write verification report" in output.err
    assert "Machine-readable verification:" not in output.out
    assert not list(tmp_path.iterdir())

    assert report_runner(report) == 0
    assert json.loads(report.read_text(encoding="utf-8"))["source_suite_pass"] is True
    assert stat.S_IMODE(report.stat().st_mode) == 0o600
    assert list(tmp_path.iterdir()) == [report]


def test_report_does_not_fall_back_to_replacing_output(
    tmp_path, report_runner, monkeypatch, capsys,
):
    def link_unsupported(*args, **kwargs):
        raise OSError(errno.EOPNOTSUPP, "verification report cannot be linked")

    monkeypatch.setattr(verify.os, "link", link_unsupported)
    with pytest.raises(SystemExit) as error:
        report_runner(tmp_path / "receipt.json")

    assert error.value.code == 1
    output = capsys.readouterr()
    assert "Cannot write verification report" in output.err
    assert "Machine-readable verification:" not in output.out
    assert not list(tmp_path.iterdir())
