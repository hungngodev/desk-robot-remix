"""Run real source verification stages and emit an honest, local JSON receipt.

Unlike a GitHub PR badge, this command records actual subprocess exit codes.
It cannot certify a charger, printed assembly or live five robot acoustics.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

from desk_robot.json_strict import make_unique_pairs_hook

ROOT = Path(__file__).resolve().parents[2]
CODE = ROOT / "code"


SUITES = ("python", "body", "wroom", "sense", "room", "dock", "virtual", "lab", "all")
LAB_FILES = (
    "tests/test_desk_lab.py",
    "tests/test_phase5_virtual_desk_and_handoff.py",
    "tests/test_project_week.py",
    "tests/test_spatial_projection.py",
    "tests/test_spatial_runtime_integration.py",
    "tests/test_virtual_desk_turn_cadence.py",
    "tests/test_virtual_sensor_parity.py",
    "tests/test_virtual_spatial_startup.py",
    "tests/test_pip_cart.py",
)


def steps(suite: str, build: Path) -> list[tuple[str, list[str], Path, int]]:
    if suite not in SUITES:
        raise ValueError("Unknown verification suite")
    jobs: list[tuple[str, list[str], Path, int]] = []
    if suite in ("python", "all"):
        jobs += [
            ("python-tests", [sys.executable, "-m", "pytest", "-q", "-ra",
                              "tests", "firmware/head/tests"], CODE, 2400),
            ("python-lint", [sys.executable, "-m", "ruff", "check",
                             "laptop/src", "laptop/server/overlay",
                             "laptop/server", "tests", "scripts",
                             # Match CI's head Python files and test directory.
                             "firmware/head/audio_debug_server.py",
                             "firmware/head/install_overlay.py",
                             "firmware/head/private_config.py",
                             "firmware/head/verify_sense_ci_assets.py",
                             "firmware/head/tests"], CODE, 180),
        ]
    if suite in ("body", "all"):
        jobs += [
            ("body-cmake", ["cmake", "-S", str(CODE / "firmware/body"),
                            "-B", str(build), "-DBODY_SANITIZERS=ON",
                            "-DCMAKE_BUILD_TYPE=Debug"], ROOT, 120),
            ("body-compile", ["cmake", "--build", str(build),
                              "--parallel", "2"], ROOT, 300),
            ("body-ctest", ["ctest", "--test-dir", str(build),
                            "--output-on-failure", "--no-tests=error"], ROOT, 300),
        ]
    if suite in ("wroom", "all"):
        jobs += [
            (f"wroom-{env}", ["pio", "run", "-d",
                             str(CODE / "firmware/body"), "-e", env],
             ROOT, 900)
            for env in (
                "esp32_stepper",
                "esp32_full",
                "esp32_dc_full",
                "esp32_vl53l0x_bench",
                "esp32_servo_center_bench",
                "esp32dev",
            )
        ]
    if suite in ("sense", "all"):
        jobs.append(
            ("sense-build", ["bash", str(CODE / "scripts/build_head.sh"),
                             "--board", "sense"], CODE, 2100)
        )
    if suite in ("room", "all"):
        jobs.append(
            ("room-host-tests", [sys.executable,
                                 str(CODE / "scripts/verify_room_station_host.py")],
             ROOT, 1200)
        )
        jobs += [
            (f"room-{env}", ["pio", "run", "-d",
                             str(CODE / "firmware/room_station"), "-e", env],
             ROOT, 900)
            for env in ("xiao_nrf52840_room_bench",
                        "xiao_nrf52840_room_full")
        ]
    if suite in ("dock", "all"):
        jobs += [
            (f"dock-{num:02d}", ["pio", "run", "-d",
                                str(CODE / "firmware/dock"), "-e",
                                f"bench_nano_dock_{num:02d}"], ROOT, 600)
            for num in range(1, 6)
        ]
    if suite == "lab":
        jobs.append(("lab", [sys.executable, "-m", "pytest", "-q", "-ra", *LAB_FILES,
                             "--junitxml", str(build / "lab.xml")], CODE, 900))
    if suite == "virtual":
        phases = [
            "tests/test_phase1_brain_reconciliation.py",
            "tests/test_phase2_virtual_pet.py",
            "tests/test_phase3_voice_and_initiative.py",
            "tests/test_phase4_tools_and_memory.py",
            "tests/test_phase5_virtual_desk_and_handoff.py",
            "tests/test_phase6_device_interfaces_and_docs.py",
            "tests/test_phase7_virtual_sessions.py",
            "tests/test_virtual_dashboard.py",
            "tests/test_mac_voice.py",
        ]
        jobs += [
            (
                "virtual-sessions",
                [
                    sys.executable, "-m", "pytest", "-q", "-ra",
                    *phases,
                ],
                CODE,
                300,
            ),
            (
                "virtual-lint",
                [
                    sys.executable, "-m", "ruff", "check", "--no-cache",
                    "laptop/src",
                    *phases,
                    "scripts/verify_system.py",
                ],
                CODE,
                120,
            ),
        ]
    return jobs


def _verification_git_env() -> dict[str, str]:
    # Git repository and index overrides must not redirect source provenance.
    return {key: value for key, value in os.environ.items()
            if not key.startswith("GIT_")}


def _git_output(cwd: Path, env: dict[str, str], *args: str) -> str:
    """Run a bounded Git read in the checkout whose provenance is being verified."""
    return subprocess.check_output(
        ["git", *args], cwd=cwd, env=env, text=True, stderr=subprocess.DEVNULL, timeout=10,
    )


_unique_lock_fields = make_unique_pairs_hook("Duplicate upstream lock field: ")


def required_upstream_fixture_errors() -> list[str]:
    """Validate pinned test fixtures without cloning or modifying a checkout.

    A fresh local clone must never turn missing test prerequisites into an
    ambiguous source regression. The user may restore the exact pinned
    sources with the existing scripts/restore_upstreams.py command.
    """
    lock_path = CODE / "upstream-lock.json"
    if lock_path.is_symlink() or not lock_path.is_file():
        raise ValueError("Upstream lock must be a regular, non-symlink file")
    lock = json.loads(lock_path.read_text(encoding="utf-8"),
                      object_pairs_hook=_unique_lock_fields)
    if not isinstance(lock, dict) or not isinstance(lock.get("repositories"), list):
        raise ValueError("Invalid upstream repository list")
    sources = {}
    for source in lock["repositories"]:
        if not isinstance(source, dict) or not isinstance(source.get("name"), str):
            raise ValueError("Invalid upstream repository identity")
        name = source["name"]
        if not name or name in sources:
            raise ValueError("Missing or duplicate upstream repository identity")
        sources[name] = source
    git_env = _verification_git_env()
    missing = []
    for name in ("xiaozhi-esp32", "xiaozhi-esp32-server"):
        source = sources.get(name)
        if not isinstance(source, dict):
            missing.append(f"{name}: absent from upstream lock")
            continue
        expected_path = f"upstream/{name}"
        pin = source.get("commit")
        if (source.get("path") != expected_path or not isinstance(pin, str)
                or len(pin) != 40 or any(ch not in "0123456789abcdef" for ch in pin)):
            missing.append(f"{name}: invalid canonical fixture path or commit pin")
            continue
        directory = CODE / expected_path
        metadata = directory / ".git"
        if any(path.is_symlink() for path in (directory.parent, directory, metadata)):
            missing.append(f"{name}: redirected upstream checkout")
            continue
        if not directory.is_dir() or not metadata.is_dir():
            missing.append(f"{name}: pinned standalone source directory absent")
            continue
        try:
            top = _git_output(directory, git_env, "rev-parse", "--show-toplevel").strip()
            common = _git_output(directory, git_env, "rev-parse", "--git-common-dir").strip()
            if (not top or not common or Path(top).resolve() != directory.resolve()
                    or (directory / common).resolve() != metadata.resolve()):
                missing.append(f"{name}: upstream worktree or metadata mismatch")
                continue
            actual = _git_output(directory, git_env, "rev-parse", "HEAD").strip()
        except (OSError, subprocess.CalledProcessError,
                subprocess.TimeoutExpired):
            actual = ""
        if actual != pin:
            missing.append(f"{name}: expected locked SHA {pin}")
            continue
        try:
            modifications = _git_output(
                directory, git_env, "status", "--porcelain", "--untracked-files=no",
            )
        except (OSError, subprocess.CalledProcessError,
                subprocess.TimeoutExpired):
            missing.append(f"{name}: cannot inspect tracked fixture changes")
            continue
        if modifications.strip():
            missing.append(f"{name}: tracked fixture files differ from pinned commit")
    return missing


def _check_lab_report(path: Path) -> dict[str, int]:
    cases = list(ET.parse(path).iter("testcase"))
    counts = {file: 0 for file in LAB_FILES}
    for case in cases:
        if case.find("skipped") is not None:
            raise ValueError(f"skipped required lab case {case.get('name')}")
        module = case.get("classname", "").split(".")
        file = "/".join(module[:2]) + ".py"
        if file in counts:
            counts[file] += 1
    missing = [file for file, count in counts.items() if not count]
    if missing:
        raise ValueError("missing lab results for " + ", ".join(missing))
    return counts


def run(name: str, argv: list[str], cwd: Path, timeout: int) -> dict:
    started = time.monotonic()
    result = {
        "name": name, "argv": argv, "cwd": str(cwd),
        "pass": False, "exit_code": None, "error": None,
        "elapsed_s": None, "output_tail": "",
    }
    env = {**_verification_git_env(), "PYTHONUNBUFFERED": "1"}
    if name in ("python-tests", "virtual-sessions", "lab"):
        env.pop("PYTEST_ADDOPTS", None)
    if name == "python-tests":
        try:
            fixture_errors = required_upstream_fixture_errors()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            fixture_errors = ["upstream lock unreadable: " + str(exc)[:160]]
        if fixture_errors:
            result["error"] = (
                "INCOMPLETE: " + "; ".join(fixture_errors) +
                ". Restore exact pinned test fixtures with "
                "python scripts/restore_upstreams.py, then retry."
            )
            result["elapsed_s"] = round(time.monotonic() - started, 2)
            return result
    try:
        response = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True,
            errors="replace", timeout=timeout, check=False,
            env=env,
        )
        result["exit_code"] = response.returncode
        result["pass"] = response.returncode == 0
        if name == "lab" and result["pass"]:
            try:
                result["executed"] = _check_lab_report(Path(argv[-1]))
            except (ET.ParseError, OSError, ValueError) as exc:
                result["pass"] = False
                result["error"] = f"INCOMPLETE: {exc}"
        result["output_tail"] = (response.stdout + "\n" + response.stderr)[-12000:]
    except subprocess.TimeoutExpired as exc:
        # subprocess may supply partial output as BYTES even with text=True.
        # Keep bounded compiler/test context so timeouts are diagnosable.
        stdout, stderr = exc.stdout or b"", exc.stderr or b""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        result["output_tail"] = (stdout + "\n" + stderr)[-12000:]
        result["error"] = type(exc).__name__ + ": " + str(exc)[:300]
    except OSError as exc:
        result["error"] = type(exc).__name__ + ": " + str(exc)[:300]
    result["elapsed_s"] = round(time.monotonic() - started, 2)
    return result


def source_snapshot() -> dict:
    """Identify the exact tracked checkout used by an executed verification.

    Pull request CI may check out a synthetic merge commit rather than the
    PR branch head. Record what actually ran, never infer a different SHA.
    """
    snapshot = {"sha": None, "tracked_clean": None,
                "root_tree_intact": False, "error": None}
    git_env = _verification_git_env()
    try:
        top = _git_output(ROOT, git_env, "rev-parse", "--show-toplevel").strip()
        if not top or Path(top).resolve() != ROOT.resolve():
            raise ValueError("Git worktree does not match the verification root")
        sha = _git_output(ROOT, git_env, "rev-parse", "HEAD").strip()
        if len(sha) != 40 or any(ch not in "0123456789abcdef" for ch in sha):
            raise ValueError("Git did not return a full commit SHA")
        changes = _git_output(ROOT, git_env, "status", "--porcelain", "--untracked-files=no")
        snapshot["sha"] = sha
        snapshot["tracked_clean"] = not bool(changes.strip())
        tracked = _git_output(ROOT, git_env, "ls-files", "-z").split("\0")
        if tracked and tracked[-1] == "":
            tracked.pop()
        # Git's index includes skip-worktree paths in sparse checkouts.
        # The full worktree must contain every tracked file, not merely 400
        # index entries and a handful of sentinels. Broken symlink entries
        # count as present Git objects; missing files and sparse directories
        # do not. NUL framing handles unusual Git filenames without ambiguity.
        tracked_present = all(
            (ROOT / name).exists() or (ROOT / name).is_symlink()
            for name in tracked
        )
        # Mirror CI's root sentinels and 350-file conservative floor.
        # A valid-looking commit can still refer to a truncated Git tree.
        directories = (".agent3d", ".github", "code", "docs")
        files = (".gitignore", "AGENTS.md", "LICENSE", "README.md",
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
                 "docs/records/physical-trials.csv")
        snapshot["root_tree_intact"] = (
            len(tracked) >= 350
            and tracked_present
            and all((ROOT / name).is_dir() for name in directories)
            and all((ROOT / name).is_file() for name in files)
        )
    except (OSError, subprocess.CalledProcessError,
            subprocess.TimeoutExpired, ValueError) as exc:
        snapshot["error"] = type(exc).__name__ + ": " + str(exc)[:200]
    return snapshot


def _installed_platformio() -> tuple[str, str, dict[str, str]]:
    """Identify the already installed Core without upgrading or invoking a build."""
    path = shutil.which("pio")
    if path is None:
        raise FileNotFoundError(
            "PlatformIO executable not on PATH; from code/, add "
            "../.tools/body-pio-venv/bin to PATH if using the documented isolated toolchain"
        )
    path = os.path.abspath(path)
    lock = json.loads((CODE / "toolchain-lock.json").read_text(encoding="utf-8"),
                      object_pairs_hook=_unique_lock_fields)
    body = lock["body"]["platformio"]
    room = lock["room_station"]["platformio"]
    if not all(isinstance(pin, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}", pin)
               for pin in (body, room)):
        raise ValueError("Invalid PlatformIO pin in toolchain-lock.json")
    check = run("platformio-version", [path, "--version"], ROOT, 10)
    if not check["pass"]:
        raise ValueError(check["error"] or f"PlatformIO version exited {check['exit_code']}")
    match = re.fullmatch(r"PlatformIO Core, version (\S+)", check["output_tail"].strip())
    if match is None:
        raise ValueError("Unrecognized PlatformIO Core version")
    # Dock builds use the same Core as WROOM in CI; room has its own lock entry.
    return path, match[1], {"wroom": body, "room": room, "dock": body}


def run_stages(jobs: list[tuple[str, list[str], Path, int]]) -> list[dict]:
    """Continue independent checks; require prerequisites for dependent stages."""
    dependencies = {"body-compile": "body-cmake", "body-ctest": "body-compile"}
    records = []
    by_name = {}
    pio = pio_error = None
    for name, argv, cwd, timeout in jobs:
        dependency = dependencies.get(name)
        skip = None
        if dependency is not None and not by_name[dependency]["pass"]:
            skip = f"SKIPPED: prerequisite {dependency} did not pass"
        elif argv[0] == "pio":
            if pio is None and pio_error is None:
                try:
                    pio = _installed_platformio()
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    pio_error = f"INCOMPLETE: {type(exc).__name__}: {str(exc)[:300]}"
            skip = pio_error
            if pio is not None:
                executable, version, pins = pio
                expected = pins[name.split("-", 1)[0]]
                if version != expected:
                    skip = (
                        f"INCOMPLETE: toolchain-lock.json requires PlatformIO Core {expected}, "
                        f"found {version}; use the pinned toolchain"
                    )
                else:
                    argv = [executable, *argv[1:]]
        if skip is not None:
            record = {
                "name": name, "argv": argv, "cwd": str(cwd),
                "pass": False, "exit_code": None, "error": skip,
                "elapsed_s": None, "output_tail": "",
            }
        else:
            record = run(name, argv, cwd, timeout)
        records.append(record)
        by_name[name] = record
        print(f"{name}: {'PASS' if record['pass'] else 'FAIL'} "
              f"(exit={record['exit_code']}, time={record['elapsed_s']}s)",
              flush=True)
        if not record["pass"]:
            if record["error"]:
                print(record["error"], file=sys.stderr)
            if record["output_tail"].strip():
                print(record["output_tail"][-2000:], file=sys.stderr)
    return records


def _open_report_parent(parent: Path, *, create_missing: bool = True) -> int:
    """Open real directories, stopping at the first missing component in preflight."""
    absolute = parent.absolute()
    if ".." in absolute.parts:
        raise OSError("Report path must not contain parent traversal")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(absolute.anchor, flags)
    try:
        for component in absolute.parts[1:]:
            try:
                child = os.open(component, flags, dir_fd=directory)
            except FileNotFoundError:
                if not create_missing:
                    break
                try:
                    os.mkdir(component, mode=0o700, dir_fd=directory)
                except FileExistsError:
                    pass  # Another writer created it; validate by opening it.
                child = os.open(component, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        return os.dup(directory)
    finally:
        os.close(directory)


def _publish_report(directory: int, name: str, contents: str) -> None:
    """Publish only complete report text, without replacing older evidence."""
    temporary = f".verification-report-{secrets.token_hex(16)}.tmp"
    fd = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600, dir_fd=directory,
    )
    try:
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                fd = -1
                output.write(contents)
        finally:
            if fd >= 0:
                os.close(fd)
        # Both names stay in the validated directory; a concurrent owner wins.
        os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory,
                follow_symlinks=False)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except OSError:
            print("Could not remove temporary verification report.", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--suite",
        choices=SUITES,
        default="body",
    )
    parser.add_argument("--report", type=Path,
                        default=Path("verification-result.json"),
                        help="Unused file under real directories (no symlinks or ..)")
    parser.add_argument(
        "--build-dir", type=Path,
        help="Keep or reuse a body CMake build directory (default: fresh temporary directory)",
    )
    args = parser.parse_args()
    # Verification receipts are immutable evidence, not scratch output.
    # Refuse even a dangling symlink before starting expensive checks.
    if args.report.exists() or args.report.is_symlink():
        parser.error("Verification report already exists; choose an unused path")
    # Check existing directories now; reopen and create missing ones only at publication.
    try:
        os.close(_open_report_parent(args.report.parent, create_missing=False))
    except OSError as exc:
        parser.exit(1, f"Cannot create verification report directory: {exc}\n")
    checkout_before = source_snapshot()
    # A workspace or remote environment failing before pytest/cmake/Pio is
    # explicitly INCOMPLETE. Never manufacture a green CI result.
    # Body stages run from ROOT; resolve the CLI path before changing their cwd.
    with ExitStack() as stack:
        build = args.build_dir
        if args.suite == "lab":
            build = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="desk-robot-lab-")))
        if build is None and args.suite in ("body", "all"):
            try:
                build = Path(stack.enter_context(
                    tempfile.TemporaryDirectory(prefix="desk-robot-body-verify-"),
                ))
            except OSError:
                parser.exit(1, "Cannot create temporary body build directory; use --build-dir.\n")
        jobs = steps(args.suite, (build or CODE).absolute())
        records = run_stages(jobs)
    checkout_after = source_snapshot()
    clean_same_commit = (
        checkout_before["sha"] is not None
        and checkout_before == checkout_after
        and checkout_before["tracked_clean"] is True
        and checkout_before["root_tree_intact"] is True
    )
    receipt = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "checkout_before": checkout_before,
        "checkout_after": checkout_after,
        "same_commit_clean_checkout": clean_same_commit,
        "suite": args.suite, "stages": records,
        "source_suite_pass": (
            bool(records) and len(records) == len(jobs) and all(r["pass"] for r in records)
        ),
        "physical_hardware_verified": False,
        # Seeed XIAO ESP32S3 Sense SD connector shares GPIO7/8/9 with
        # selected speaker and optional RGB. A firmware build cannot prove
        # J3 has been physically isolated and verified by continuity meter.
        "sense_sd_j3_isolation_verified": False,
        # Seeed requires an isolated external source at XIAO 5V/VBUS.
        # A USB flash test cannot certify safe simultaneous laptop/boost power.
        "sense_vbus_power_path_verified": False,
        "charging_verified": False,
        "print_fit_verified": False,
        "five_robot_acoustics_verified": False,
        # Model weights, firmware and source-level CAD reuse do not grant
        # commercial rights to SMARS CC BY-NC-SA chassis/forklift derivatives.
        "commercial_cad_rights_verified": False,
        "commercial_batch_release_ready": False,
        "assembly_ready": False,
    }
    try:
        report_dir = _open_report_parent(args.report.parent)
    except OSError as exc:
        parser.exit(1, f"Cannot create verification report directory: {exc}\n")
    try:
        _publish_report(report_dir, args.report.name, json.dumps(receipt, indent=2) + "\n")
    except FileExistsError:
        parser.error("Verification report already exists; choose an unused path")
    except OSError as exc:
        parser.exit(1, f"Cannot write verification report: {exc}\n")
    finally:
        os.close(report_dir)
    print("Machine-readable verification: " + str(args.report))
    if receipt["source_suite_pass"] and not clean_same_commit:
        snapshots = (checkout_before, checkout_after)
        if any(snapshot["sha"] is None or snapshot.get("error") for snapshot in snapshots):
            reason = "could not read checkout identity"
        elif checkout_before["sha"] != checkout_after["sha"]:
            reason = "checkout commit changed during verification"
        elif any(snapshot["tracked_clean"] is not True for snapshot in snapshots):
            reason = "tracked checkout was not clean"
        elif any(snapshot["root_tree_intact"] is not True for snapshot in snapshots):
            reason = "tracked checkout was incomplete"
        else:
            reason = "checkout evidence changed during verification"
        print(
            f"INCOMPLETE: {reason}. See checkout_before and checkout_after in the report.",
            file=sys.stderr,
        )
    return 0 if receipt["source_suite_pass"] and clean_same_commit else 1


if __name__ == "__main__":
    raise SystemExit(main())
