"""Guard automatic room station C++ test discovery and fatal failures."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/verify_room_station_host.py"
SPEC = importlib.util.spec_from_file_location("verify_room_station_host", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
RUNNER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RUNNER)


def _assert_compiles_and_runs(calls, sources, build):
    assert sources
    multi = {"soil_profile_tests.cpp", "thermal_consent_tests.cpp"}
    expected_calls = sum(12 if s.name in multi else 2 for s in sources)
    assert len(calls) == expected_calls
    required_flags = {
        "-Wall", "-Wextra", "-Wconversion", "-Werror",
        "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined",
        "-fno-omit-frame-pointer",
    }
    pos = 0
    for source in sources:
        profiles = [("-std=c++17",)]
        if source.name == "soil_profile_tests.cpp":
            profiles = [
                ("-std=c++11", "-DEXPECT_SOIL_ENABLED=0"),
                ("-std=c++11", "-DEXPECT_SOIL_ENABLED=0", "-DROOM_SOIL_FITTED=0"),
                ("-std=c++11", "-DEXPECT_SOIL_ENABLED=1", "-DROOM_SOIL_FITTED=1"),
                ("-std=c++17", "-DEXPECT_SOIL_ENABLED=0"),
                ("-std=c++17", "-DEXPECT_SOIL_ENABLED=0", "-DROOM_SOIL_FITTED=0"),
                ("-std=c++17", "-DEXPECT_SOIL_ENABLED=1", "-DROOM_SOIL_FITTED=1"),
            ]
        elif source.name == "thermal_consent_tests.cpp":
            profiles = [
                ("-std=c++11",),
                ("-std=c++11", "-DROOM_AMG_FITTED=0"),
                ("-std=c++11", "-DROOM_AMG_FITTED=1"),
                ("-std=c++17",),
                ("-std=c++17", "-DROOM_AMG_FITTED=0"),
                ("-std=c++17", "-DROOM_AMG_FITTED=1"),
            ]
        executable = str(build / source.stem)
        for profile in profiles:
            compile_cmd, compile_options = calls[pos]
            run_cmd, run_options = calls[pos + 1]
            pos += 2
            assert compile_cmd[0] == "c++"
            assert required_flags <= set(compile_cmd)
            # Compare the complete profile, including absence of a soil override
            # for the default build. A repeated or conflicting flag must fail.
            assert tuple(
                flag for flag in compile_cmd if flag.startswith(("-std=", "-D", "-U"))
            ) == profile
            assert f"-I{source.parent.parent / 'src'}" in compile_cmd
            assert f"-I{build}" in compile_cmd
            assert compile_cmd[-3:] == [str(source), "-o", executable]
            assert compile_options["check"] and run_options["check"]
            assert compile_options["timeout"] == 30
            assert run_options["timeout"] == 15
            assert run_cmd == [executable]


def test_room_station_runner_discovers_new_sources(tmp_path, monkeypatch):
    station = tmp_path / "station"
    sources = station / "tests"
    sources.mkdir(parents=True)
    includes = station / "src"
    includes.mkdir()
    (includes / "main.cpp").write_text(
        "#ifndef ROOM_SOIL_FITTED\n#define ROOM_SOIL_FITTED 0\n#endif\n"
        "namespace {\nconstexpr uint32_t kReportMs = 1000;\n"
        "bool finite_temperature(float) { return true; }\n"
        "void jsbool(bool value) {}\nvoid number();\n"
        "void bme_step(unsigned) {}\nvoid bme_observation();\n"
        "#if ROOM_SOIL_FITTED\nvoid soil_step() {}\n#endif\n"
        "// The pinned Adafruit AMG88xx\n"
    )
    (sources / "bme_step_tests.cpp").touch()
    (sources / "new_tests.cpp").touch()
    (sources / "probe.cpp").touch()
    (sources / "soil_profile_tests.cpp").touch()
    (sources / "README.md").touch()
    calls = []
    monkeypatch.setattr(RUNNER.shutil, "which", lambda _: "c++")
    monkeypatch.setattr(RUNNER.subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw)))
    RUNNER.run_tests(station, tmp_path)
    _assert_compiles_and_runs(
        calls,
        [sources / name for name in (
            "bme_step_tests.cpp", "new_tests.cpp", "probe.cpp", "soil_profile_tests.cpp",
        )],
        tmp_path,
    )
    assert "void bme_step(unsigned) {}" in (tmp_path / "bme_step_under_test.h").read_text()


def test_room_station_runner_covers_live_sources(tmp_path, monkeypatch):
    station = SCRIPT.parents[1] / "firmware/room_station"
    # Enumerate independently of the runner's glob so a narrowed pattern,
    # hardcoded inventory, duplicate or skipped execution fails this contract.
    sources = sorted(
        path for path in (station / "tests").iterdir()
        if path.is_file() and path.suffix == ".cpp"
    )
    calls = []
    monkeypatch.setattr(RUNNER.shutil, "which", lambda _: "c++")
    monkeypatch.setattr(RUNNER.subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw)))
    RUNNER.run_tests(station, tmp_path)
    _assert_compiles_and_runs(calls, sources, tmp_path)


def test_room_station_runner_rejects_empty_suite(tmp_path, monkeypatch):
    monkeypatch.setattr(RUNNER.shutil, "which", lambda _: "c++")
    with pytest.raises(RuntimeError, match="No room station C\\+\\+ tests found"):
        RUNNER.run_tests(tmp_path, tmp_path)


@pytest.mark.parametrize("failure_phase", ["compile", "execute"])
@pytest.mark.parametrize("error_type", [
    subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError,
])
def test_room_station_runner_propagates_failed_test(
    tmp_path, monkeypatch, failure_phase, error_type,
):
    station = tmp_path / "station"
    (station / "tests").mkdir(parents=True)
    (station / "src").mkdir()
    (station / "src/main.cpp").write_text(
        "bool finite_temperature(float) {}\nvoid jsbool();\n"
        "void bme_step(unsigned) {}\nvoid bme_observation();\n"
        "void revoke_thermal_scan() {}\nvoid thermal_observation();\n"
    )
    (station / "tests/thermal_consent_tests.cpp").touch()
    (station / "tests/z_later.cpp").touch()
    monkeypatch.setattr(RUNNER.shutil, "which", lambda _: "c++")
    calls = []
    selected = False
    failure = None

    def fail_on_command(cmd, *, timeout, check):
        nonlocal selected, failure
        calls.append(cmd)
        executing = len(cmd) == 1
        if not executing:
            selected = "-std=c++17" in cmd and "-DROOM_AMG_FITTED=1" in cmd
        if selected and executing == (failure_phase == "execute"):
            assert timeout == (15 if executing else 30) and check
            if error_type is subprocess.CalledProcessError:
                failure = error_type(7, cmd)
            elif error_type is subprocess.TimeoutExpired:
                failure = error_type(cmd, timeout)
            else:
                failure = error_type("Unable to launch child")
            raise failure

    monkeypatch.setattr(RUNNER.subprocess, "run", fail_on_command)
    with pytest.raises(error_type) as exc:
        RUNNER.run_tests(station, tmp_path)
    assert exc.value is failure
    assert exc.value.__notes__ == [
        f"Room station sanitizer {failure_phase} failed: thermal_consent_tests.cpp c++17 fitted"
    ]
    # Never run an old executable after a failed compile or start the later source.
    assert len(calls) == (11 if failure_phase == "compile" else 12)


@pytest.mark.parametrize(("argument", "status", "diagnostic"), [
    ("--help", 0, "Compile and run every portable room station C++ test"),
    ("--only-bme", 2, "unrecognized arguments: --only-bme"),
])
def test_room_station_cli_preflights_arguments_without_compiler(
    tmp_path, monkeypatch, argument, status, diagnostic,
):
    monkeypatch.setenv("PATH", str(tmp_path))
    result = subprocess.run(
        [sys.executable, str(SCRIPT), argument],
        capture_output=True, text=True, timeout=10,
    )

    assert result.returncode == status
    if status == 0:
        assert diagnostic in result.stdout and not result.stderr
    else:
        assert diagnostic in result.stderr and not result.stdout
    assert "Sanitizer test:" not in result.stdout
    assert "compiler is required" not in result.stderr
