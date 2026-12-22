"""Run core safety suites in fresh pytest processes with reproducible file orders."""

import os
import random
import shlex
import subprocess
import sys
from pathlib import Path

CORE = (
    "test_control.py",
    "test_b015_motion_authority.py",
    "test_stop_transport_failure.py",
    "test_runtime_voice_priority.py",
    "test_fleet.py",
)
SEED = 1461
# Match the full Python suite's per-process budget in verify_system.py.
PYTEST_TIMEOUT_S = 900


def suite_orders(code: Path) -> tuple[tuple[str, list[str]], ...]:
    tests = code / "tests"
    memory = sorted(tests.glob("test_memory_*.py"))
    files = [tests / name for name in CORE] + memory
    missing = [path.name for path in files if not path.is_file()]
    if not memory:
        missing.append("test_memory_*.py")
    if missing:
        raise ValueError(f"Missing required suites in tests/: {', '.join(missing)}")
    baseline = [path.relative_to(code).as_posix() for path in sorted(files)]
    shuffled = baseline.copy()
    random.Random(SEED).shuffle(shuffled)
    return ("baseline", baseline), ("reverse", baseline[::-1]), (f"seed={SEED}", shuffled)


def verify(code: Path) -> int:
    env = os.environ.copy()
    env.pop("PYTEST_ADDOPTS", None)
    failed = False
    orders = suite_orders(code)
    for index, (label, files) in enumerate(orders):
        command = [sys.executable, "-m", "pytest", "-q", "-ra", "-o", "addopts=", *files]
        print(f"{label}: {shlex.join(command)}", flush=True)
        try:
            result = subprocess.run(
                command, cwd=code, env=env, check=False, timeout=PYTEST_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as exc:
            error = f"pytest timed out after {exc.timeout:g}s"
        except OSError as exc:
            error = f"could not run pytest: {exc}"
        else:
            print(f"{label}: pytest exit {result.returncode}", flush=True)
            failed |= result.returncode != 0
            continue
        print(f"{label}: {error}", file=sys.stderr, flush=True)
        if unattempted := ", ".join(name for name, _ in orders[index + 1:]):
            print(f"Unattempted test orders: {unattempted}", file=sys.stderr, flush=True)
        return 1
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(verify(Path(__file__).resolve().parents[1]))
