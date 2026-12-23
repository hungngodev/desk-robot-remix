"""Fast Mac CI must not be queued behind a long physical firmware build."""

import os
import shlex
import subprocess
from pathlib import Path

import yaml


def test_host_verification_uses_independent_bounded_job_lanes():
    workflow = yaml.safe_load(
        (Path(__file__).resolve().parents[2]
         / ".github/workflows/host-verification.yml").read_text()
    )
    assert "concurrency" not in workflow
    jobs = workflow["jobs"]
    expected = {
        "mac-fast", "python-and-head-host", "body-platformio", "body-host", "sense-idf",
    }
    assert expected <= jobs.keys()
    for lane in expected:
        job = jobs[lane]
        concurrent = job["concurrency"]
        assert concurrent["cancel-in-progress"] is False
        # First attempts still share one bounded PR queue; an explicit
        # run_attempt > 1 can verify an exact SHA despite ongoing pushes.
        assert "github.run_attempt > 1 && github.run_id" in concurrent["group"]
        assert concurrent["group"] == (
            "host-verification-" + lane + "-"
            + "${{ github.run_attempt > 1 && github.run_id || github.event.pull_request.number || github.ref }}"
        )
        assert "Verify exact source commit under test" in (
            str(job["steps"])
        )
        if lane == "mac-fast":
            tests = str(job["steps"])
            assert "tests/test_native_omni_xiaozhi.py" in tests
            assert "tests/test_voice_memory_reuse.py" in tests
            assert "tests/test_runtime_voice_priority.py" in tests
            assert "tests/test_control.py::test_hardware_fleet_allows_only_one_moving_pet_until_acknowledged_stop" in tests
            assert "tests/test_control.py::test_fleet_motion_owner_latches_failed_stop_until_explicit_recovery" in tests
            assert "tests/test_stop_transport_failure.py::StopTransportFailureTests::test_cooperative_job_cancellation_preserves_failed_physical_stop" in tests
            assert "tests/test_stop_transport_failure.py::StopTransportFailureTests::test_terminal_stop_halts_body_but_short_pulse_preserves_arm" in tests
            assert "tests/test_memory_*.py" in tests
            assert "tests/test_conversation_*.py" in tests
            assert "tests/test_core_memory_mutation_race.py" in tests
            assert "tests/test_vision_worker.py::test_scene_comparator_unhashable_model_kind_is_rejected_without_crash" in tests
            assert "tests/test_multimodal.py::test_unhashable_multimodal_cues_are_rejected_without_mutation" in tests
            # These new Mac source regressions must actually run in the
            # independent lane, not only exist in a frequently canceled
            # long full-Python CI job.
            assert "tests/test_grasp_feedback.py" in tests
            for native_voice_test in (
                "test_native_kokoro_voice_is_bound_to_current_pets_without_config_bleed",
                "test_native_voice_refuses_missing_or_malformed_operator_mapping",
                "test_native_kokoro_voice_fails_closed_for_unmapped_provider",
                "test_native_voice_mapping_export_matches_fleet_and_rejects_duplicates",
                "test_pinned_upstream_connection_initializes_per_device_native_tts",
                "test_actual_pinned_xiaozhi_tts_initializer_selects_each_registered_voice",
            ):
                assert f"tests/test_server_bridge.py::{native_voice_test}" in tests
            steps = job["steps"]
            restore = next(
                index for index, step in enumerate(steps)
                if step.get("name") == "Restore pinned Xiaozhi server fixture"
            )
            verify = next(
                index for index, step in enumerate(steps)
                if step.get("name") == "Verify bounded Mac voice, memory and fleet ownership"
            )
            assert restore < verify
            pinned = "d9c2e8c5d92627b670dec57d72a07a4226a410a3"
            assert pinned in steps[restore]["run"]
            assert "test \"$(git -C upstream/xiaozhi-esp32-server rev-parse HEAD)\"" in steps[restore]["run"]
        checkout = next(
            step for step in job["steps"]
            if step.get("uses", "").startswith("actions/checkout@")
        )
        assert checkout["with"]["ref"] == (
            "${{ github.event.pull_request.head.sha || github.sha }}"
        )
        steps = job["steps"]
        assert steps[0] == checkout
        assert steps[1]["name"] == "Verify exact source commit under test"
        assert steps[2] == jobs["python-and-head-host"]["steps"][2]
        assert steps[2]["name"] == "Prevent partial repository trees"
        assert steps[2]["shell"] == "bash"



def test_sense_python_test_syntax_checked_before_expensive_setup():
    workflow = yaml.safe_load(
        (Path(__file__).resolve().parents[2]
         / ".github/workflows/host-verification.yml").read_text()
    )
    steps = workflow["jobs"]["python-and-head-host"]["steps"]
    compiled = next(
        index for index, step in enumerate(steps)
        if step.get("name") == "Compile head test Python before expensive toolchain setup"
    )
    dependencies = next(
        index for index, step in enumerate(steps)
        if step.get("name") == "Install Python and locked dependencies"
    )
    assert compiled < dependencies
    expected = [
        "laptop/src", "laptop/server/overlay", "laptop/server/*.py", "tests",
        "scripts", "firmware/head/*.py", "firmware/head/tests",
    ]
    assert steps[compiled]["working-directory"] == "code"
    assert steps[compiled]["run"].split() == ["python3", "-m", "compileall", "-q", *expected]
    lint = next(step for step in steps if step.get("name") == "Python lint")
    assert lint["working-directory"] == "code"
    assert lint["run"].split() == ["uv", "run", "--no-sync", "ruff", "check", *expected]


def test_tree_guard_rejects_missing_worktree_and_partial_index(tmp_path):
    workflow = yaml.safe_load(
        (Path(__file__).resolve().parents[2]
         / ".github/workflows/host-verification.yml").read_text()
    )
    guard = next(
        step["run"] for step in workflow["jobs"]["python-and-head-host"]["steps"]
        if step.get("name") == "Prevent partial repository trees"
    )
    counts = {
        "code/laptop/src": 75, "code/laptop/server": 9,
        "code/tests": 350, "code/scripts": 40,
        "code/firmware/head": 120, "code/firmware/body": 100,
        "code/firmware/room_station": 25, "code/firmware/dock": 2,
        "docs": 150,
    }
    sentinels = (
        ".agent3d/fixture", ".github/fixture", ".gitignore", "AGENTS.md",
        "LICENSE", "README.md", "THIRD_PARTY_NOTICES.md",
        "code/firmware/body/include/BodyPins.h",
        "code/firmware/head/sense/config.h", "docs/hardware/full-feature-plan.json",
        "docs/records/verification.md", "code/laptop/src/desk_robot/handling.py",
        "agents/README.md", "docs/README.md", "docs/product-definition.md",
        "docs/source-map.md", "docs/ATTRIBUTION.md",
        "docs/records/requirements-coverage.md", "docs/records/physical-trials.csv",
        "docs/reviews/100_page_procedure_trace.json",
    )
    for name in sentinels:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    for scope, count in counts.items():
        folder = tmp_path / scope
        folder.mkdir(parents=True, exist_ok=True)
        for index in range(count):
            (folder / f"fixture-{index}").touch()
    unusual = tmp_path / "code/scripts/line\nbreak"
    unusual.touch()
    (tmp_path / "dangling").symlink_to("absent")
    scratch = tmp_path / "temporary files"
    scratch.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    def verify(prefix=""):
        result = subprocess.run(
            ["bash", "-e", "-c", prefix + guard], cwd=tmp_path, capture_output=True, text=True,
            env={
                **os.environ, "TMPDIR": str(scratch), "GIT_TEST_ASSUME_DIFFERENT_OWNER": "1",
                "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory",
                "GIT_CONFIG_VALUE_0": "",
            },
        )
        assert not any(scratch.iterdir())
        return result

    git("init", "-q")
    git("add", ".")
    assert verify().returncode == 0
    # Fail only the final inventory; use real Git for sentinels and scoped counts.
    for output in ("", r"printf 'README.md\0'"):
        failed = verify(f"""
            git() {{
                if [[ "$*" == *" ls-files -z" ]]; then
                    {output}
                    return 128
                fi
                command git "$@"
            }}
        """)
        assert failed.returncode == 128, (output, failed.stdout, failed.stderr)
        assert "::error::" in failed.stdout
    for name in ("agents/README.md", "docs/records/requirements-coverage.md"):
        document = tmp_path / name
        document.unlink()
        assert verify().returncode != 0
        document.touch()
        git("rm", "--cached", "-f", name)
        assert verify().returncode != 0
        git("add", name)
    for scope in ("code/firmware/room_station", "code/firmware/dock"):
        git("rm", "-r", "--cached", "-f", scope)
        partial = verify()
        assert partial.returncode != 0
        assert f"{scope} has only 0 tracked files" in partial.stdout
        git("add", scope)
    for i in range(35):
        git("rm", "--cached", "-f", f"docs/fixture-{i}")
    docs_partial = verify()
    assert docs_partial.returncode != 0
    assert "docs has only" in docs_partial.stdout
    for i in range(35):
        git("add", f"docs/fixture-{i}")
    for i in range(60):
        git("rm", "--cached", "-f", f"code/tests/fixture-{i}")
    root_partial = verify()
    assert root_partial.returncode != 0
    assert ". has only" in root_partial.stdout
    for i in range(60):
        git("add", f"code/tests/fixture-{i}")
    notice = tmp_path / "THIRD_PARTY_NOTICES.md"
    notice.unlink()
    git("rm", "--cached", "-f", "THIRD_PARTY_NOTICES.md")
    assert verify().returncode != 0
    notice.touch()
    git("add", "THIRD_PARTY_NOTICES.md")
    unusual.unlink()
    missing = verify()
    assert missing.returncode != 0
    assert f"Missing tracked worktree path: {unusual.relative_to(tmp_path)}" in missing.stdout
    unusual.touch()
    git("rm", "-r", "--cached", "-f", "code/firmware/head")
    git("add", "code/firmware/head/sense/config.h")
    partial = verify()
    assert partial.returncode != 0
    assert "code/firmware/head has only 1 tracked files" in partial.stdout


def test_fast_lane_collects_private_memory_conversation_and_tool_fences():
    code = Path(__file__).resolve().parents[1]
    workflow = yaml.safe_load(
        (code.parent / ".github/workflows/host-verification.yml").read_text()
    )
    steps = workflow["jobs"]["mac-fast"]["steps"]
    command = next(
        step["run"] for step in steps
        if step.get("name") == "Verify bounded Mac voice, memory and fleet ownership"
    )
    # Resolve the actual unquoted shell globs, not substrings in step comments.
    args = shlex.split(command.replace(chr(92) + "\n", ""))
    assert args[:4] == ["uv", "run", "--no-sync", "pytest"]
    assert (
        "tests/test_stop_transport_failure.py::StopTransportFailureTests::"
        "test_uart_status_disconnect_fences_queued_control_until_halt"
    ) in args
    selected = set()
    for arg in args[4:]:
        if arg.startswith("tests/") and "::" not in arg:
            selected.update(code.glob(arg))
    required = set(code.glob("tests/test_memory_*.py"))
    required.update(code.glob("tests/test_conversation_*.py"))
    required.update(code / "tests" / name for name in (
        "test_api_motion_lifecycle.py",
        "test_handling_drive_boundary.py",
        "test_episode_memory_mutation_race.py",
        "test_native_startup_memory_fence.py",
        "test_native_omni_consent_grant.py",
        "test_native_spoken_grant.py",
        "test_native_transcript_consent_grant.py",
        "test_tool_receipt_bridge_signature.py",
        "test_tool_receipt_operator_scope.py",
    ))
    assert required <= selected, sorted(str(p.relative_to(code)) for p in required - selected)


def test_firmware_lanes_skip_only_docs_only_pull_requests(tmp_path):
    workflow = yaml.safe_load(
        (Path(__file__).resolve().parents[2]
         / ".github/workflows/host-verification.yml").read_text()
    )
    jobs = workflow["jobs"]
    for lane in ("body-platformio", "body-host", "sense-idf"):
        steps = jobs[lane]["steps"]
        assert steps[3]["id"] == "scope"
        assert steps[3] == jobs["body-platformio"]["steps"][3]
        assert all(
            step.get("if") == "steps.scope.outputs.run_firmware == 'true'"
            for step in steps[4:]
        )
    raw = jobs["body-platformio"]["steps"][3]["run"]

    def run_scope(
        name: str,
        event_name: str,
        files: list[str],
        *,
        fetch_ok: bool = True,
        diff_ok: bool = True,
    ) -> str:
        repo = tmp_path / name
        repo.mkdir()
        out = repo / "github_output"
        script = raw.replace("${{ github.event_name }}", event_name).replace(
            "${{ github.event.pull_request.base.sha }}", "deadbeef",
        )
        nul_paths = "".join(f"{path}\\0" for path in files)
        diff_rc = "0" if diff_ok else "128"
        stub = (
            "git() {\n"
            '  if [[ "$*" == *" fetch "* ]]; then return ' + ("0" if fetch_ok else "1") + "; fi\n"
            '  if [[ "$*" == *" diff --name-only -z "* ]]; then printf \''
            + nul_paths
            + f"'; return {diff_rc}; fi\n"
            '  command git "$@"\n'
            "}\n"
        )
        subprocess.run(
            ["bash", "-e", "-c", stub + script],
            cwd=repo,
            check=True,
            env={**os.environ, "GITHUB_OUTPUT": str(out)},
        )
        return out.read_text().strip()

    assert run_scope("push-md", "push", ["README.md"]) == "run_firmware=true"
    assert run_scope("pr-docs", "pull_request", ["docs/a.md", "AGENTS.md"]) == "run_firmware=false"
    assert run_scope("pr-json", "pull_request", ["docs/a.md", "docs/hardware/full-feature-plan.json"]) == "run_firmware=true"
    assert run_scope("pr-py", "pull_request", ["docs/a.md", "code/x.py"]) == "run_firmware=true"
    assert run_scope("pr-fetch-fail", "pull_request", ["docs/a.md"], fetch_ok=False) == "run_firmware=true"
    assert run_scope("pr-diff-fail", "pull_request", ["docs/a.md"], diff_ok=False) == "run_firmware=true"
    assert run_scope("pr-empty", "pull_request", []) == "run_firmware=true"
