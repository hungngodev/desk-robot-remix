"""Exercise documented shell expansion and real CLI parsing without hardware."""

import argparse
import asyncio
import importlib.util
import inspect
import os
import re
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest

ROOT = Path(__file__).resolve().parents[4]


class ParsedCommand(Exception):
    """Stop immediately after the real parser accepts the documented arguments."""


def parse_documented_python_command(script: str, argv: list[str], monkeypatch):
    path = ROOT / "code" / script
    spec = importlib.util.spec_from_file_location("_documented_cli", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    original_parse = argparse.ArgumentParser.parse_args
    parsed = {}

    def stop_after_parse(parser, *args, **kwargs):
        parsed.update(vars(original_parse(parser, *args, **kwargs)))
        raise ParsedCommand

    def refuse_io(*args, **kwargs):
        pytest.fail("Documented CLI parsing must not reach device or credential IO")

    with monkeypatch.context() as patch:
        patch.setattr(sys, "path", sys.path.copy())
        patch.setattr(sys, "argv", [str(path), *argv])
        spec.loader.exec_module(module)
        for name in ("robot_token_env", "read_private_env", "write_private_settings",
                     "capture_head", "preflight_private_destination", "save_wavs"):
            if hasattr(module, name):
                patch.setattr(module, name, refuse_io)
        patch.setattr(argparse.ArgumentParser, "parse_args", stop_after_parse)
        with pytest.raises(ParsedCommand):
            if inspect.iscoroutinefunction(module.main):
                asyncio.run(module.main())
            else:
                module.main()
    return module, parsed


def shell_block(path: str, needle: str) -> str:
    source = (ROOT / path).read_text()
    blocks = re.findall(r"^[ \t]*```sh\n(.*?)^[ \t]*```", source, re.MULTILINE | re.DOTALL)
    matches = [dedent(block) for block in blocks if needle in block]
    assert len(matches) == 1
    return matches[0]


def test_verification_refers_to_the_exercised_sense_camera_command():
    record = ROOT / "docs/records/verification.md"
    section = record.read_text().split("## November 12 live camera", 1)[1].split("\n## ", 1)[0]
    assert "scripts/bench_head_camera.py " not in section
    link = re.search(r"\]\(([^)]+)#native-jpeg-for-natural-live-video\)", section)
    assert link
    assert (record.parent / link[1]).resolve() == ROOT / "code/firmware/head/sense/README.md"


@pytest.mark.parametrize(
    ("path", "needle", "variable", "option", "expected"),
    [
        (
            "code/firmware/head/sense/README.md",
            "firmware/head/private_config.py --board sense",
            "MAC_LAN_IP",
            "--server-ip",
            "192.0.2.10",
        ),
        (
            "code/firmware/head/modular/README.md",
            "firmware/head/private_config.py --board modular",
            "MAC_LAN_IP",
            "--server-ip",
            "192.0.2.10",
        ),
        (
            "docs/guides/sense-aec-port.md",
            "scripts/capture_sense_aec.py",
            "SENSE_IP",
            "--head-url",
            "http://192.0.2.10:8081",
        ),
    ],
)
def test_documented_address_is_one_argument_or_fails_closed(
    tmp_path, monkeypatch, path, needle, variable, option, expected,
):
    (tmp_path / "code").mkdir()
    # Record Python argv; suppress the separate build command entirely.
    # Never connect to a head, read credentials or start a real build.
    stub = (
        'set -e\nuv() { printf "%s\\n" "$@"; }\n'
        'python3() { printf "%s\\n" "$@"; }\n'
        'bash() { :; }\n'
    )
    command = stub + shell_block(path, needle)
    env = dict(os.environ)
    env[variable] = "192.0.2.10"
    if variable == "SENSE_IP":
        env["AEC_TRIAL_ID"] = "trial_01"
    result = subprocess.run(
        ["bash", "-c", command], cwd=tmp_path, env=env,
        capture_output=True, text=True, check=False, timeout=5,
    )
    assert result.returncode == 0, result.stderr
    argv = result.stdout.splitlines()
    assert argv[argv.index(option) + 1] == expected
    script = needle.split()[0]
    assert argv.count(script) == 1
    _, parsed = parse_documented_python_command(
        script, argv[argv.index(script) + 1:], monkeypatch,
    )
    assert parsed[option[2:].replace("-", "_")] == expected
    if script == "firmware/head/private_config.py":
        assert parsed["board"] == needle.split()[-1]
        assert parsed["robot"] == "robot-01"
        assert parsed["config"] == Path("config/local.toml")
    else:
        assert parsed["robot_id"] == "robot-01"
        assert parsed["token_env"] == "DESK_ROBOT_HEAD_01_TOKEN"
        assert parsed["output_dir"] == Path("data/private/aec_trial_01")
        assert parsed["i_consent_to_private_raw_audio"] is True

    env.pop(variable)
    result = subprocess.run(
        ["bash", "-c", command], cwd=tmp_path, env=env,
        capture_output=True, text=True, check=False, timeout=5,
    )
    assert result.returncode != 0
    assert not result.stdout
    assert variable in result.stderr

@pytest.mark.parametrize(
    ("script", "seconds", "filename", "combined"),
    [
        ("bench_head_camera.py", 60, "head-bench/sense-camera-bench-local.json", False),
        ("bench_head_camera.py", 60, "head_camera_trial.json", True),
        ("bench_head_privacy.py", 15, "head-bench/sense-boot-privacy-local.json", False),
        ("bench_head_audio.py", 60, "head-bench/sense-aec-reference-local.json", False),
    ],
)
def test_documented_sense_bench_cli_and_private_report(
    tmp_path, monkeypatch, script, seconds, filename, combined,
):
    code = tmp_path / "code"
    code.mkdir()
    script = f"scripts/{script}"
    guide = "docs/guides/modular-head.md" if combined else "code/firmware/head/sense/README.md"
    command = shell_block(guide, script)
    home = tmp_path / "test home"
    home.mkdir()
    legacy_report = code / "data/private/head_camera_trial.json"
    if combined:
        # An existing public legacy parent and report must not affect a new run.
        legacy_report.parent.mkdir(parents=True)
        legacy_report.parent.chmod(0o777)
        legacy_report.write_text("keep previous report")

    def run(working_home, suffix=""):
        # The real shell expands the documented arguments, but never starts uv.
        return subprocess.run(
            ["bash", "-c", 'uv() { printf "%s\n" "$@"; }\n' + command + suffix],
            cwd=tmp_path, env={**os.environ, "HOME": str(working_home)},
            capture_output=True, text=True, check=False, timeout=5,
        )

    def parse(result):
        assert result.returncode == 0, result.stderr
        argv = result.stdout.splitlines()
        assert argv[:3] == ["run", "--no-sync", "python"]
        assert argv[3] == script
        return parse_documented_python_command(script, argv[4:], monkeypatch)

    monkeypatch.chdir(code)
    module, parsed = parse(run(home))
    assert parsed["robot"] == "robot-01"
    assert parsed["config"] == Path("config/local.toml")
    assert parsed["seconds"] == seconds
    if script == "scripts/bench_head_camera.py":
        assert parsed["stream"] is True
        assert parsed["status_period"] == 0.2
        assert parsed["score_motion"] is combined
        assert parsed["require_audio_activity"] is combined

    report = parsed["report"]
    # Exercise the actual privacy guard, not merely argparse acceptance.
    module.preflight_private_report(report)
    assert report.parent.stat().st_mode & 0o777 == 0o700
    assert not report.exists()
    if combined:
        assert report.parent.parent == home
        assert report.name == filename
        module.save_private_report(report, {"inert_run": 1})
        saved = report.read_bytes()

        _, retry = parse(run(home))
        next_report = retry.pop("report")
        assert retry == {name: value for name, value in parsed.items() if name != "report"}
        assert next_report.parent.parent == home
        assert next_report.name == filename
        assert next_report.parent != report.parent
        assert next_report.parent.stat().st_mode & 0o777 == 0o700
        module.save_private_report(next_report, {"inert_run": 2})
        assert report.read_bytes() == saved
        assert legacy_report.read_text() == "keep previous report"
        assert legacy_report.parent.stat().st_mode & 0o777 == 0o777

        sentinel = (
            '\nstatus=$?\nprintf "outer shell survived: %s\\n" "$status"\nexit "$status"\n'
        )
        failed = run(tmp_path / "missing-home", sentinel)
        assert failed.returncode == 1
        assert failed.stdout == "outer shell survived: 1\n"
    else:
        assert report == Path("data/private") / filename
    with pytest.raises(ValueError, match="parent traversal"):
        module.preflight_private_report(Path("../docs/records/reports") / filename)


@pytest.mark.parametrize("mode", ["", "set -e"])
def test_aec_commands_share_one_fresh_trial_from_repo_root(tmp_path, mode):
    guide = "docs/guides/sense-aec-port.md"
    capture = shell_block(guide, "scripts/capture_sense_aec.py")
    estimate = shell_block(guide, "scripts/estimate_aec_delay.py")
    stub = 'uv() { printf "%s\\t" "$PWD" "$@"; printf "\\n"; }\n'

    def run(commands):
        return subprocess.run(
            ["/bin/bash", "-c", mode + "\n" + stub + commands],
            cwd=tmp_path, env={"PATH": "", "SENSE_IP": "192.0.2.10"},
            capture_output=True, text=True, timeout=5, check=False,
        )

    code = tmp_path / "code"
    for command in (capture, estimate):
        failed = run("AEC_TRIAL_ID=first\n" + command)
        assert failed.returncode != 0 and not failed.stdout  # No code directory.
    code.mkdir()
    for command in (capture, estimate):
        failed = run(command)
        assert failed.returncode != 0 and not failed.stdout
        assert "AEC_TRIAL_ID" in failed.stderr

    trials = ("first", "second")
    result = run("".join(f"AEC_TRIAL_ID={trial}\n{capture}\n{estimate}\n" for trial in trials))
    assert result.returncode == 0, result.stderr
    calls = [line.rstrip("\t").split("\t") for line in result.stdout.splitlines()]
    assert len(calls) == 4 and all(Path(call[0]) == code.resolve() for call in calls)
    for trial, record, measure in zip(trials, calls[::2], calls[1::2], strict=True):
        base = f"data/private/aec_{trial}"
        assert record[record.index("--output-dir") + 1] == base
        assert measure[measure.index("--microphone") + 1] == f"{base}/microphone.wav"
        assert measure[measure.index("--speaker") + 1] == f"{base}/speaker_reference.wav"
        assert measure[measure.index("--capture-report") + 1] == f"{base}/capture.json"
