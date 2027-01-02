"""Verification runner must never turn failed CI into a fake accepted robot."""
import importlib.util
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "desk_robot_verify", ROOT / "code/scripts/verify_system.py"
)
verify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify)


def test_every_real_host_and_firmware_stage_is_in_canonical_runner(tmp_path):
    jobs = verify.steps("all", tmp_path)
    names = [name for name, *_ in jobs]
    assert names == [
        "python-tests", "python-lint", "body-cmake", "body-compile",
        "body-ctest", "wroom-esp32_stepper", "wroom-esp32_full",
        "wroom-esp32_dc_full", "wroom-esp32_vl53l0x_bench",
        "wroom-esp32_servo_center_bench", "wroom-esp32dev",
        "sense-build", "room-host-tests",
        "room-xiao_nrf52840_room_bench",
        "room-xiao_nrf52840_room_full",
        "dock-01", "dock-02", "dock-03", "dock-04", "dock-05",
    ]
    assert verify.steps("body", tmp_path)[-1][0] == "body-ctest"
    assert [job[0] for job in verify.steps("room", tmp_path)] == [
        "room-host-tests",
        "room-xiao_nrf52840_room_bench",
        "room-xiao_nrf52840_room_full",
    ]
    assert [job[0] for job in verify.steps("dock", tmp_path)] == [
        "dock-01", "dock-02", "dock-03", "dock-04", "dock-05"
    ]
    assert len(names) == len(set(names)) == 20
    with pytest.raises(ValueError):
        verify.steps("physical-accepted-by-a-badge", tmp_path)


def test_native_room_runner_and_empty_body_suite_guard(tmp_path):
    for suite in ("room", "all"):
        jobs = {name: (argv, cwd, timeout) for name, argv, cwd, timeout in
                verify.steps(suite, tmp_path)}
        assert jobs["room-host-tests"] == (
            [verify.sys.executable, str(verify.CODE / "scripts/verify_room_station_host.py")],
            ROOT, 1200,
        )
    body = {name: argv for name, argv, _, _ in verify.steps("body", tmp_path)}
    assert "--no-tests=error" in body["body-ctest"]


def test_all_ci_jobs_check_the_reviewed_pr_head_not_synthetic_merge():
    workflow = (ROOT / ".github/workflows/host-verification.yml").read_text()
    ref = "${{ github.event.pull_request.head.sha || github.sha }}"
    for job in yaml.safe_load(workflow)["jobs"].values():
        checkout, verify_head = job["steps"][:2]
        assert checkout["uses"] == "actions/checkout@11d5960a326750d5838078e36cf38b85af677262"
        assert checkout["with"]["ref"] == ref
        assert verify_head["name"] == "Verify exact source commit under test"
        assert f'expected="{ref}"' in verify_head["run"]
        assert 'actual="$(git -c safe.directory="$PWD" rev-parse HEAD)"' in verify_head["run"]
        assert 'test "$actual" = "$expected"' in verify_head["run"]
    assert "pull_request_target:" not in workflow


def test_local_lint_covers_same_head_python_sources_as_ci(tmp_path):
    """Source receipt must include every Python Sense overlay file CI lints."""
    jobs = dict((name, argv) for name, argv, _, _ in
                verify.steps("python", tmp_path))
    local_paths = set(jobs["python-lint"][4:])
    workflow = (ROOT / ".github/workflows/host-verification.yml").read_text()
    assert "ruff check laptop/src laptop/server/overlay " in workflow
    head = ROOT / "code/firmware/head"
    expected = {"firmware/head/" + path.name for path in head.glob("*.py")}
    assert expected
    assert expected <= local_paths
    assert "firmware/head/tests" in local_paths
    assert "firmware/head/*.py firmware/head/tests" in workflow


def test_every_declared_platformio_environment_is_exercised(tmp_path):
    """New lab builds may not silently disappear from the release matrix."""
    stages = {name for name, *_ in verify.steps("all", tmp_path)}
    for directory, prefix in (
        ("body", "wroom-"),
        ("room_station", "room-"),
        ("dock", "dock-"),
    ):
        config = (ROOT / "code/firmware" / directory / "platformio.ini").read_text()
        environments = set(re.findall(r"^\[env:([^\]]+)\]$", config,
                                      flags=re.MULTILINE))
        assert environments, directory
        expected = {prefix + name for name in environments}
        if directory == "dock":
            expected = {"dock-" + name[-2:] for name in environments}
        actual = {stage for stage in stages if stage.startswith(prefix)}
        if directory == "room_station":
            actual.remove("room-host-tests")
        assert actual == expected


def test_github_actions_also_compiles_all_body_and_room_envs():
    """The CI runner, not just the optional local script, must build every profile."""
    workflow = (ROOT / ".github/workflows/host-verification.yml").read_text()
    for directory in ("body", "room_station"):
        config = (ROOT / "code/firmware" / directory / "platformio.ini").read_text()
        environments = re.findall(r"^\[env:([^\]]+)\]$", config,
                                  flags=re.MULTILINE)
        assert environments, directory
        for name in environments:
            if directory == "body" and name == "esp32dev":
                continue
            command = f"pio run -d code/firmware/{directory} -e {name}"
            assert command in workflow, f"Missing GitHub Actions build: {command}"
        if directory == "room_station":
            default = re.search(r"^default_envs\s*=\s*(\w+)$", config, re.MULTILINE)
            assert default and default[1] in environments
    # The primary NEC bench dock beacon is built directly in CI.
    assert "pio run -d code/firmware/dock -e bench_nano_dock_01" in workflow


def test_python_suite_reports_missing_pinned_upstreams_before_pytest(
    monkeypatch, tmp_path,
):
    import json

    sources = [
        {
            "name": name, "path": f"upstream/{name}",
            "commit": letter * 40,
        }
        for name, letter in (
            ("xiaozhi-esp32", "a"),
            ("xiaozhi-esp32-server", "b"),
        )
    ]
    (tmp_path / "upstream-lock.json").write_text(json.dumps({
        "repositories": sources,
    }))
    monkeypatch.setattr(verify, "CODE", tmp_path)
    executed = []

    def should_not_run(*args, **kwargs):
        executed.append(args)
        raise AssertionError("Never launch pytest without its pinned sources")

    monkeypatch.setattr(verify.subprocess, "run", should_not_run)
    result = verify.run("python-tests", ["python", "-m", "pytest"],
                        tmp_path, 2)
    assert result["pass"] is False
    assert result["exit_code"] is None
    assert "INCOMPLETE" in result["error"]
    assert "scripts/restore_upstreams.py" in result["error"]
    assert "xiaozhi-esp32-server" in result["error"]
    assert executed == []


def test_python_suite_accepts_exact_pinned_upstream_commits(
    monkeypatch, tmp_path,
):
    import json

    commits = {"xiaozhi-esp32": "a" * 40,
               "xiaozhi-esp32-server": "b" * 40}
    (tmp_path / "upstream-lock.json").write_text(json.dumps({
        "repositories": [
            {"name": name, "path": "upstream/" + name, "commit": sha}
            for name, sha in commits.items()
        ],
    }))
    for name in commits:
        (tmp_path / "upstream" / name / ".git").mkdir(parents=True)
    monkeypatch.setattr(verify, "CODE", tmp_path)
    calls = []
    monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "0")
    monkeypatch.setenv("DRX311_ENV_SENTINEL", "preserved")

    def pinned_git(args, **kwargs):
        env = kwargs["env"]
        assert not any(key.startswith("GIT_") for key in env)
        assert env["DRX311_ENV_SENTINEL"] == "preserved"
        if args == ["git", "rev-parse", "--show-toplevel"]:
            return str(kwargs["cwd"])
        if args == ["git", "rev-parse", "--git-common-dir"]:
            return ".git"
        if args == ["git", "status", "--porcelain", "--untracked-files=no"]:
            return ""  # Synthetic locked fixture has no tracked modifications.
        assert args == ["git", "rev-parse", "HEAD"]
        return commits[kwargs["cwd"].name] + "\n"

    def successful_pytest(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="1 passed",
                               stderr="")

    monkeypatch.setattr(verify.subprocess, "check_output", pinned_git)
    monkeypatch.setattr(verify.subprocess, "run", successful_pytest)
    result = verify.run("python-tests", ["python", "-m", "pytest"],
                        tmp_path, 2)
    assert result["pass"] is True
    assert result["exit_code"] == 0
    assert len(calls) == 1


def test_local_pytest_selection_cannot_narrow_the_python_stage(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k smoke")
    monkeypatch.setattr(verify, "CODE", tmp_path)
    monkeypatch.setattr(verify, "required_upstream_fixture_errors", lambda: [])
    for folder, filename, case in (
        ("tests", "test_smoke.py", "def test_smoke(): assert True"),
        ("firmware/head/tests", "test_head.py", "def test_head(): assert False"),
    ):
        directory = tmp_path / folder
        directory.mkdir(parents=True)
        (directory / filename).write_text(case + "\n", encoding="utf-8")
    result = verify.run(*verify.steps("python", tmp_path)[0])
    assert result["pass"] is False
    assert result["exit_code"] == 1
    assert "1 failed, 1 passed" in result["output_tail"]


def test_runner_returns_real_failures_and_does_not_retry_motion(monkeypatch, tmp_path):
    calls = []

    def failed(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=7, stdout="compiler failed",
                               stderr="test assertion failed")

    monkeypatch.setattr(verify.subprocess, "run", failed)
    result = verify.run("body-ctest", ["ctest", "--test-dir", str(tmp_path)],
                        tmp_path, 1)
    assert result["pass"] is False
    assert result["exit_code"] == 7
    assert "compiler failed" in result["output_tail"]
    assert len(calls) == 1


def test_missing_tool_returns_incomplete_not_success(monkeypatch, tmp_path):
    def missing(*args, **kwargs):
        raise FileNotFoundError("pio not installed")

    monkeypatch.setattr(verify.subprocess, "run", missing)
    result = verify.run("wroom-full", ["pio", "run"], tmp_path, 1)
    assert result["pass"] is False
    assert result["exit_code"] is None
    assert "FileNotFoundError" in result["error"]


@pytest.mark.parametrize("platformio", ("locked", "older", "missing", "timeout", "unreadable"))
def test_firmware_receipt_uses_installed_locked_platformio(
    monkeypatch, tmp_path, capsys, platformio,
):
    import json
    import shutil

    locks = json.loads((ROOT / "code/toolchain-lock.json").read_text())
    pinned = locks["body"]["platformio"]
    executable = str(tmp_path / "installed pio")
    probes = []
    calls = []

    def find_tool(name):
        assert name == "pio"
        probes.append(name)
        return executable if platformio != "missing" else None

    def run(argv, **kwargs):
        calls.append(argv)
        if argv[-1] == "--version":
            assert argv == [executable, "--version"]
            if platformio == "timeout":
                raise verify.subprocess.TimeoutExpired(argv, timeout=kwargs["timeout"])
            output = {
                "locked": f"PlatformIO Core, version {pinned}\n",
                "older": "PlatformIO Core, version 0.0.0\n",
                "unreadable": "unexpected version response\n",
            }[platformio]
            return SimpleNamespace(returncode=0, stdout=output, stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(shutil, "which", find_tool)
    monkeypatch.setattr(verify.subprocess, "run", run)
    monkeypatch.setattr(verify, "required_upstream_fixture_errors", lambda: [])
    monkeypatch.setattr(verify, "source_snapshot", lambda: {
        "sha": "a" * 40, "tracked_clean": True, "root_tree_intact": True,
    })
    jobs = verify.steps("all", tmp_path)
    report = tmp_path / "verification.json"
    monkeypatch.setattr(verify.sys, "argv", [
        "verify_system.py", "--suite", "all", "--report", str(report),
    ])
    good = platformio == "locked"
    assert verify.main() == (0 if good else 1)
    if platformio == "missing":
        assert "../.tools/body-pio-venv/bin to PATH" in capsys.readouterr().err
    receipt = json.loads(report.read_text())
    assert receipt["source_suite_pass"] is good
    assert receipt["physical_hardware_verified"] is False
    assert receipt["same_commit_clean_checkout"] is True
    assert probes == ["pio"]
    assert calls.count([executable, "--version"]) == (0 if platformio == "missing" else 1)
    assert [item["name"] for item in receipt["stages"]] == [name for name, *_ in jobs]
    pio_profiles = {
        name: [executable, *argv[1:]]
        for name, argv, _, _ in jobs if argv[0] == "pio"
    }
    assert len(pio_profiles) == 13
    assert [argv for argv in calls if argv[0] in (executable, "pio") and argv[1] == "run"] == (
        list(pio_profiles.values()) if good else []
    )
    expected_error = {
        "older": f"requires PlatformIO Core {pinned}, found 0.0.0",
        "missing": "FileNotFoundError",
        "timeout": "TimeoutExpired",
        "unreadable": "Unrecognized PlatformIO Core version",
    }.get(platformio)
    for item in receipt["stages"]:
        if item["name"] not in pio_profiles:
            assert item["pass"]
            continue
        if good:
            assert item["pass"] and item["argv"] == pio_profiles[item["name"]]
        else:
            assert not item["pass"] and item["exit_code"] is None
            assert expected_error in item["error"]


def test_timeout_preserves_bounded_partial_compiler_logs(monkeypatch, tmp_path):
    def timed_out(*args, **kwargs):
        raise verify.subprocess.TimeoutExpired(
            cmd=["cmake", "--build", str(tmp_path)], timeout=2,
            output=b"compiler: validating pins..." + bytes([10]) + b"a" * 20000,
            stderr=b"fatal: module failed" + bytes([10, 255]),
        )

    monkeypatch.setattr(verify.subprocess, "run", timed_out)
    result = verify.run("body-compile", ["cmake", "--build", str(tmp_path)],
                        tmp_path, 2)
    assert result["pass"] is False and result["exit_code"] is None
    assert result["error"].startswith("TimeoutExpired")
    assert "fatal: module failed" in result["output_tail"]
    assert len(result["output_tail"]) <= 12000
    assert chr(0xFFFD) in result["output_tail"]  # invalid UTF8 decoded safely


def test_passing_source_checks_never_clear_commercial_or_physical_batch_gates(
    monkeypatch, tmp_path, capsys,
):
    import json

    stages = [("standalone", ["true"], tmp_path, 1)]
    monkeypatch.setattr(verify, "steps", lambda suite, build: stages)
    monkeypatch.setattr(verify, "source_snapshot", lambda: {
        "sha": "a" * 40, "tracked_clean": True,
        "root_tree_intact": True, "error": None,
    })
    monkeypatch.setattr(verify, "run", lambda *args: {
        "name": "standalone", "pass": True, "exit_code": 0,
        "elapsed_s": 0.1, "output_tail": "", "error": None,
    })
    report = tmp_path / "release-receipt.json"
    monkeypatch.setattr(verify.sys, "argv", [
        "verify_system.py", "--suite", "all", "--report", str(report),
    ])
    assert verify.main() == 0  # source program succeeded, NOT a product release
    assert capsys.readouterr().err == ""
    receipt = json.loads(report.read_text())
    assert receipt["source_suite_pass"] is True
    assert receipt["commercial_cad_rights_verified"] is False
    assert receipt["commercial_batch_release_ready"] is False
    assert receipt["assembly_ready"] is False
    assert receipt["charging_verified"] is False
    assert receipt["sense_sd_j3_isolation_verified"] is False
    assert receipt["sense_vbus_power_path_verified"] is False
    assert receipt["print_fit_verified"] is False
    assert receipt["five_robot_acoustics_verified"] is False
    assert receipt["same_commit_clean_checkout"] is True
    assert receipt["checkout_before"]["sha"] == "a" * 40


@pytest.mark.parametrize(("fault", "reason"), [
    ("changed_commit", "checkout commit changed during verification"),
    ("dirty_tree", "tracked checkout was not clean"),
    ("missing_git", "could not read checkout identity"),
    ("partial_tree", "tracked checkout was incomplete"),
])
def test_successful_test_stages_do_not_certify_unpinned_checkout(
    monkeypatch, tmp_path, capsys, fault, reason,
):
    stages = [("stage", ["true"], tmp_path, 1)]
    monkeypatch.setattr(verify, "steps", lambda suite, build: stages)
    monkeypatch.setattr(verify, "run", lambda *args: {
        "name": "stage", "pass": True, "exit_code": 0,
        "elapsed_s": 0.1, "output_tail": "", "error": None,
    })
    clean = {"sha": "a" * 40, "tracked_clean": True,
             "root_tree_intact": True, "error": None}
    if fault == "changed_commit":
        final = {**clean, "sha": "b" * 40}
    elif fault == "dirty_tree":
        final = {**clean, "tracked_clean": False}
    elif fault == "partial_tree":
        final = {**clean, "root_tree_intact": False}
    else:
        final = {"sha": None, "tracked_clean": None,
                 "root_tree_intact": False, "error": "raw git diagnostic private-marker"}
    snapshots = iter((clean, final))
    monkeypatch.setattr(verify, "source_snapshot", lambda: next(snapshots))
    report = tmp_path / "pin-receipt.json"
    monkeypatch.setattr(verify.sys, "argv", [
        "verify_system.py", "--suite", "all", "--report", str(report),
    ])
    assert verify.main() == 1
    assert capsys.readouterr().err.strip() == (
        f"INCOMPLETE: {reason}. See checkout_before and checkout_after in the report."
    )
    import json
    receipt = json.loads(report.read_text())
    assert receipt["source_suite_pass"] is True
    assert receipt["same_commit_clean_checkout"] is False
    assert receipt["assembly_ready"] is False


@pytest.mark.parametrize("build_path", ["relative", "absolute", "default"])
def test_body_cli_interprets_build_path_from_invoking_directory(monkeypatch, tmp_path, build_path):
    import json

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(verify.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(verify, "source_snapshot", lambda: {
        "sha": "a" * 40, "tracked_clean": True,
        "root_tree_intact": True, "error": None,
    })
    calls, builds, existed_after = [], [], []
    flags = ("-B", "--build", "--test-dir")

    def run(argv, *, cwd, **kwargs):
        flag = flags[len(calls)]
        build = Path(argv[argv.index(flag) + 1])
        if build_path == "default":
            assert build.parent == tmp_path
            build.mkdir(exist_ok=True)
        calls.append((build, cwd))
        return verify.subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(verify.subprocess, "run", run)
    requested = tmp_path / "build output" / "profile"
    if build_path != "default":
        requested.mkdir(parents=True)
    for index in range(2):
        calls.clear()
        report = tmp_path / f"verification-{index}.json"
        args = ["verify_system.py", "--suite", "body", "--report", report.name]
        if build_path != "default":
            value = requested.relative_to(tmp_path) if build_path == "relative" else requested
            args.extend(["--build-dir", str(value)])
        monkeypatch.setattr(verify.sys, "argv", args)

        assert verify.main() == 0
        actual = calls[0][0]
        assert calls == [(actual, ROOT)] * 3
        existed_after.append(actual.exists())
        if build_path != "default":
            assert actual == requested
        builds.append(actual)
        receipt = json.loads(report.read_text(encoding="utf-8"))
        assert receipt["source_suite_pass"] is True
        assert receipt["physical_hardware_verified"] is False
    assert len(set(builds)) == (2 if build_path == "default" else 1)
    assert existed_after == [build_path != "default"] * 2


def test_body_verification_refuses_unavailable_temporary_build_dir(monkeypatch, tmp_path, capsys):
    report = tmp_path / "verification.json"
    monkeypatch.setattr(verify.sys, "argv", [
        "verify_system.py", "--suite", "body", "--report", str(report),
    ])
    monkeypatch.setattr(verify, "source_snapshot", lambda: {})

    def no_temp(**_kwargs):
        raise OSError("temporary directory unavailable")

    monkeypatch.setattr(verify.tempfile, "TemporaryDirectory", no_temp)
    monkeypatch.setattr(verify, "run_stages", lambda _: pytest.fail("started verification"))
    with pytest.raises(SystemExit) as exc:
        verify.main()
    assert exc.value.code == 1
    assert capsys.readouterr().err == (
        "Cannot create temporary body build directory; use --build-dir.\n"
    )
    assert not report.exists()


def test_source_snapshot_rejects_unverified_or_dirty_git(monkeypatch):
    outputs = iter((str(verify.ROOT), "a" * 40, " M code/scripts/verify_system.py\\n", ""))
    monkeypatch.setattr(verify.subprocess, "check_output",
                        lambda *args, **kwargs: next(outputs))
    result = verify.source_snapshot()
    assert result["sha"] == "a" * 40
    assert result["tracked_clean"] is False
    assert result["root_tree_intact"] is False


def test_source_snapshot_rejects_sparse_checkout_with_missing_real_files(
    tmp_path, monkeypatch,
):
    """A clean Git index cannot hide an absent non-sentinel subtree."""
    import subprocess

    checkout = tmp_path / "sparse-reproduction"
    checkout.mkdir()
    tracked = (
        ".agent3d/agent.txt",
        ".github/workflows/host-verification.yml",
        ".gitignore",
        "AGENTS.md",
        "LICENSE",
        "README.md",
        "THIRD_PARTY_NOTICES.md",
        "code/firmware/body/include/BodyPins.h",
        "code/firmware/head/sense/config.h",
        "code/laptop/src/desk_robot/handling.py",
        "docs/README.md",
        "docs/PRODUCT.md",
        "docs/BRAIN.md",
        "docs/HARDWARE.md",
        "docs/DECISIONS.md",
        "docs/hardware/full-feature-plan.json",
        "docs/hardware/wiring.md",
        "docs/records/physical-trials.csv",
        "nested/only-non-sentinel-file.txt",
    )
    for name in tracked:
        file = checkout / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("tracked fixture\n", encoding="utf-8")
    # The old ls-files count passed with these still in the index even when
    # sparse checkout removed a whole unrelated subtree from the worktree.
    for index in range(410):
        file = checkout / "filler" / f"file-{index:03d}.txt"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("present\n", encoding="utf-8")

    def git(*args):
        subprocess.run(
            ["git", "-C", str(checkout), *args],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )

    git("init", "-q")
    git("config", "user.email", "robot-test@example.org")
    git("config", "user.name", "Robot Verification Fixture")
    git("add", "-A")
    git("commit", "-qm", "fixture with complete nested tree")
    monkeypatch.setattr(verify, "ROOT", checkout)
    complete = verify.source_snapshot()
    assert complete["tracked_clean"] is True
    assert complete["root_tree_intact"] is True

    git("sparse-checkout", "init", "--cone")
    git("sparse-checkout", "set", ".agent3d", ".github",
        "code", "docs", "filler")
    assert not (checkout / "nested" / "only-non-sentinel-file.txt").exists()
    sparse = verify.source_snapshot()
    assert sparse["sha"] == complete["sha"]
    assert sparse["tracked_clean"] is True  # Git legitimately skips that path.
    assert sparse["root_tree_intact"] is False


@pytest.mark.parametrize("kind", ("existing", "symlink", "dangling_symlink"))
def test_verification_report_never_overwrites_existing_evidence_or_source(
    monkeypatch, tmp_path, kind,
):
    protected = tmp_path / "source.py"
    protected.write_text("keep this source intact\\n", encoding="utf-8")
    report = tmp_path / "verification.json"
    if kind == "existing":
        report.write_text("older receipt\\n", encoding="utf-8")
    elif kind == "symlink":
        report.symlink_to(protected)
    else:
        report.symlink_to(tmp_path / "not-created.json")

    calls = []
    monkeypatch.setattr(verify, "run", lambda *args: calls.append(args))
    monkeypatch.setattr(verify.sys, "argv", [
        "verify_system.py", "--suite", "body", "--report", str(report),
    ])
    with pytest.raises(SystemExit) as error:
        verify.main()
    assert error.value.code == 2
    assert calls == []
    assert protected.read_text(encoding="utf-8") == "keep this source intact\\n"
    if kind == "existing":
        assert report.read_text(encoding="utf-8") == "older receipt\\n"
    else:
        assert report.is_symlink()


def test_verification_report_refuses_a_concurrent_creator(monkeypatch, tmp_path, capsys):
    report = tmp_path / "verification.json"
    stage = ("test-stage", ["true"], tmp_path, 1)
    monkeypatch.setattr(verify, "steps", lambda suite, build: [stage])
    monkeypatch.setattr(verify, "source_snapshot", lambda: {
        "sha": "a" * 40, "tracked_clean": True,
        "root_tree_intact": True, "error": None,
    })

    def competing_writer(*args):
        report.write_text("another writer's evidence\\n", encoding="utf-8")
        return {
            "name": "test-stage", "pass": True, "exit_code": 0,
            "elapsed_s": 0.01, "output_tail": "", "error": None,
        }

    monkeypatch.setattr(verify, "run", competing_writer)
    monkeypatch.setattr(verify.sys, "argv", [
        "verify_system.py", "--suite", "body", "--report", str(report),
    ])
    with pytest.raises(SystemExit) as error:
        verify.main()
    assert error.value.code == 2
    assert "already exists" in capsys.readouterr().err
    assert report.read_text(encoding="utf-8") == "another writer's evidence\\n"


def test_invalid_executable_is_failed_stage(tmp_path):
    tool = tmp_path / "not-a-tool"
    tool.write_text("not an executable format\n")
    tool.chmod(0o700)
    result = verify.run("body-compile", [str(tool)], tmp_path, 2)
    assert result["pass"] is False
    assert result["exit_code"] is None
    assert result["error"].startswith("OSError:")


def test_unusable_report_directory(monkeypatch, tmp_path, capsys):
    parent = tmp_path / "not-a-directory"
    parent.write_text("protected content\n")
    monkeypatch.setattr(verify, "steps", lambda suite, build: [
        ("stage", ["true"], tmp_path, 1),
    ])
    monkeypatch.setattr(verify, "source_snapshot", lambda: {
        "sha": "a" * 40, "tracked_clean": True,
        "root_tree_intact": True, "error": None,
    })
    monkeypatch.setattr(verify.sys, "argv", [
        "verify_system.py", "--report", str(parent / "report.json"),
    ])
    with pytest.raises(SystemExit) as error:
        verify.main()
    assert error.value.code == 1
    assert "Cannot create verification report directory" in capsys.readouterr().err
    assert parent.read_text() == "protected content\n"


@pytest.mark.parametrize("fault", [
    "absolute", "traversal", "symlink", "duplicate", "nested", "git_env", "duplicate_key",
])
def test_fixture_path_and_lock_faults(monkeypatch, tmp_path, fault):
    import json
    import subprocess

    def git(cwd, *args):
        return subprocess.check_output(
            ["git", "-C", str(cwd), *args], text=True,
        ).strip()

    def make_fixture(root):
        root.mkdir(parents=True)
        git(root, "init", "-q")
        git(root, "config", "user.email", "robot-test@example.org")
        git(root, "config", "user.name", "Robot Test")
        (root / "fixture.py").write_text("pass\n")
        git(root, "add", "fixture.py")
        git(root, "commit", "-qm", "fixture")
        return git(root, "rev-parse", "HEAD")

    code = tmp_path / "code"
    code.mkdir()
    monkeypatch.setattr(verify, "CODE", code)
    sources = []
    for name in ("xiaozhi-esp32", "xiaozhi-esp32-server"):
        directory = code / "upstream" / name
        sha = make_fixture(directory)
        sources.append({"name": name, "path": f"upstream/{name}", "commit": sha})
    first = code / sources[0]["path"]
    if fault in ("absolute", "traversal", "symlink", "nested"):
        external = tmp_path / "outside"
        first.rename(external)
        if fault == "absolute":
            sources[0]["path"] = str(external)
        elif fault == "traversal":
            sources[0]["path"] = "../outside"
        elif fault == "symlink":
            first.symlink_to(external, target_is_directory=True)
        else:
            first.mkdir()
            (external / ".git").rename(code / "upstream" / ".git")
            (external / "fixture.py").rename(code / "upstream" / "fixture.py")
    elif fault == "duplicate":
        sources.insert(0, dict(sources[0], commit="0" * 40))
    elif fault == "git_env":
        sources[0]["commit"] = sources[1]["commit"]
        git(first, "commit", "--allow-empty", "-qm", "different")
        second = code / sources[1]["path"]
        monkeypatch.setenv("GIT_DIR", str(second / ".git"))
        monkeypatch.setenv("GIT_WORK_TREE", str(second))
    lock = json.dumps({"repositories": sources})
    if fault == "duplicate_key":
        lock = lock.replace('"repositories":', '"repositories": [], "repositories":', 1)
    (code / "upstream-lock.json").write_text(lock)

    executed = []
    real_run = subprocess.run

    def should_not_run(*args, **kwargs):
        if args and args[0][0] == "git":
            return real_run(*args, **kwargs)
        executed.append(args)
        raise AssertionError("Never launch pytest for ambiguous fixture provenance")

    monkeypatch.setattr(verify.subprocess, "run", should_not_run)
    result = verify.run("python-tests", ["python", "-m", "pytest"], tmp_path, 2)
    assert result["pass"] is False
    assert result["exit_code"] is None
    assert "INCOMPLETE" in result["error"]
    assert executed == []


def test_source_snapshot_not_redirected_by_inherited_git_environment(monkeypatch, tmp_path):
    import shutil
    import subprocess

    root = tmp_path / "real"
    root.mkdir()
    files = (
        ".agent3d/agent.txt", ".github/workflows/host-verification.yml",
        ".gitignore", "AGENTS.md", "LICENSE", "README.md",
        "THIRD_PARTY_NOTICES.md",
        "code/firmware/body/include/BodyPins.h",
        "code/firmware/head/sense/config.h",
        "code/laptop/src/desk_robot/handling.py",
        "docs/README.md", "docs/PRODUCT.md", "docs/BRAIN.md",
        "docs/HARDWARE.md", "docs/DECISIONS.md",
        "docs/hardware/full-feature-plan.json",
        "docs/hardware/wiring.md", "docs/records/physical-trials.csv",
    )
    for name in (*files, *(f"filler/{i}.txt" for i in range(400))):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("original\n")

    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(root), *args], text=True,
        ).strip()

    git("init", "-q")
    git("config", "user.name", "Robot Test")
    git("config", "user.email", "robot@example.org")
    git("add", "-A")
    git("commit", "-qm", "original")
    sha = git("rev-parse", "HEAD")
    other = tmp_path / "other"
    shutil.copytree(root, other)
    (root / "code/laptop/src/desk_robot/handling.py").write_text("changed\n")
    monkeypatch.setattr(verify, "ROOT", root)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    snapshot = verify.source_snapshot()
    assert snapshot["sha"] == sha
    assert snapshot["root_tree_intact"] is True
    assert snapshot["tracked_clean"] is False


@pytest.mark.parametrize("failed_prerequisite, skipped", [
    ("body-cmake", ["body-compile", "body-ctest"]),
    ("body-compile", ["body-ctest"]),
])
def test_independent_stages_continue_and_failed_dependencies_skip(
    monkeypatch, tmp_path, failed_prerequisite, skipped,
):
    import json

    monkeypatch.setattr(verify, "_installed_platformio", lambda: (
        str(tmp_path / "pio"), "6.1.18", dict.fromkeys(("wroom", "dock", "room"), "6.1.18"),
    ))
    jobs = verify.steps("all", tmp_path)
    names = [name for name, *_ in jobs]
    calls = []

    def execute(name, argv, cwd, timeout):
        calls.append(name)
        missing = name == "python-tests"
        failed = name == failed_prerequisite
        return {
            "name": name, "argv": argv, "cwd": str(cwd),
            "pass": not (missing or failed),
            "exit_code": None if missing else (7 if failed else 0),
            "elapsed_s": 0.1, "output_tail": "assertion failed" if failed else "",
            "error": "FileNotFoundError: tool missing" if missing else None,
        }

    monkeypatch.setattr(verify, "run", execute)
    monkeypatch.setattr(verify, "source_snapshot", lambda: {
        "sha": "a" * 40, "tracked_clean": True,
        "root_tree_intact": True, "error": None,
    })
    report = tmp_path / "partial.json"
    monkeypatch.setattr(verify.sys, "argv", [
        "verify_system.py", "--suite", "all", "--report", str(report),
    ])
    assert verify.main() == 1
    receipt = json.loads(report.read_text())
    assert receipt["source_suite_pass"] is False
    assert receipt["physical_hardware_verified"] is False
    records = receipt["stages"]
    assert [record["name"] for record in records] == names
    assert calls == [name for name in names if name not in skipped]
    by_name = {record["name"]: record for record in records}
    assert by_name["python-tests"]["exit_code"] is None
    assert "FileNotFoundError" in by_name["python-tests"]["error"]
    assert by_name[failed_prerequisite]["exit_code"] == 7
    for name in skipped:
        assert by_name[name]["pass"] is False
        assert by_name[name]["exit_code"] is None
        assert by_name[name]["error"].startswith("SKIPPED:")
    assert by_name["dock-05"]["pass"] is True


@pytest.mark.parametrize("stderr", [b"", b"partial compiler diagnostic\n"])
def test_stage_timeout_surfaces_error_and_partial_output(
    monkeypatch, tmp_path, capsys, stderr,
):
    def timeout(*args, **kwargs):
        raise verify.subprocess.TimeoutExpired(
            cmd=["cmake"], timeout=1, stderr=stderr,
        )

    monkeypatch.setattr(verify.subprocess, "run", timeout)
    records = verify.run_stages([("body-cmake", ["cmake"], tmp_path, 1)])
    assert records[0]["pass"] is False
    assert records[0]["exit_code"] is None
    assert records[0]["error"].startswith("TimeoutExpired")
    captured = capsys.readouterr()
    assert "TimeoutExpired" in captured.err
    if stderr:
        assert stderr.decode().strip() in captured.err


@pytest.mark.parametrize("result", ["passed", "skipped", "empty", "missing", "truncated"])
def test_lab_verification_requires_executed_cases_even_on_exit_zero(tmp_path, monkeypatch, result):
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k unrelated")
    monkeypatch.setattr(verify, "LAB_FILES", ("tests/test_camera.py", "tests/test_power.py"))
    name, argv, cwd, timeout = verify.steps("lab", tmp_path)[0]

    def invoke(command, *, env, **kwargs):
        assert "PYTEST_ADDOPTS" not in env
        path = Path(command[command.index("--junitxml") + 1])
        camera = '<testcase classname="tests.test_camera" name="frame"/>'
        power = '<testcase classname="tests.test_power" name="sweep">{}</testcase>'
        cases = camera + power.format("<skipped/>" if result == "skipped" else "")
        if result == "empty":
            cases = camera
        if result != "missing":
            xml = "<testsuite>" if result == "truncated" else f"<testsuite>{cases}</testsuite>"
            path.write_text(xml)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(verify.subprocess, "run", invoke)
    record = verify.run(name, argv, cwd, timeout)
    assert record["pass"] == (result == "passed")
    if result == "passed":
        assert record["executed"] == {"tests/test_camera.py": 1, "tests/test_power.py": 1}
    else:
        assert record["error"].startswith("INCOMPLETE:")


@pytest.mark.parametrize("selection", ["full", "partial", "override"])
def test_lab_checks_partial_collection_with_both_modules_present(tmp_path, monkeypatch, selection):
    partial = selection != "full"
    monkeypatch.setattr(verify, "CODE", tmp_path)
    monkeypatch.setattr(verify, "LAB_FILES", ("tests/test_camera.py", "tests/test_power.py"))
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_camera.py").write_text(
        "def test_frame(): pass\ndef test_second_frame(): pass\n", encoding="utf-8",
    )
    (tests / "test_power.py").write_text("def test_sweep(): pass\n", encoding="utf-8")
    options = "addopts = -k 'not second_frame'" if partial else ""
    (tmp_path / "pytest.ini").write_text(f"[pytest]\n{options}\n", encoding="utf-8")

    name, argv, cwd, timeout = verify.steps("lab", tmp_path)[0]
    if selection == "override":
        # Counterfactual only: leave the configured runner and its normal failure visible.
        index = argv.index("--junitxml")
        argv[index:index] = ["-o", "addopts="]
    record = verify.run(name, argv, cwd, timeout)
    expected = {"test_frame", "test_second_frame", "test_sweep"}
    report = tmp_path / "lab.xml"
    if not report.exists():
        assert selection == "partial" and not record["pass"]
        assert "INCOMPLETE" in (record["error"] or ""), record
        return
    ran = {case.get("name") for case in ET.parse(report).iter("testcase")}
    assert record["exit_code"] == 0, record["output_tail"]
    if selection == "override":
        assert ran == expected and record["pass"], record
        return
    assert ran == expected or (partial and ran == expected - {"test_second_frame"})
    assert record["pass"] == (ran == expected), (ran, record.get("executed"))
