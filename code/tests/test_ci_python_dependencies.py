"""Verify the host Python contract and exercise the CI dependency fence."""

import copy
import json
import os
import re
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

_EXACT_PEP440_PIN = re.compile(r"^([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+-]+)$")
_REQUIRED_HATCHLING_CLOSURE = frozenset({
    "hatchling",
    "packaging",
    "pathspec",
    "pluggy",
    "tomlkit",
    "trove-classifiers",
})


def _normalize_dist(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _parse_exact_pins(entries: list[str], *, label: str) -> dict[str, str]:
    assert isinstance(entries, list) and entries, f"{label} must be a non-empty list"
    parsed: dict[str, str] = {}
    for entry in entries:
        assert isinstance(entry, str), f"{label} entry must be a string: {entry!r}"
        match = _EXACT_PEP440_PIN.fullmatch(entry.strip())
        assert match is not None, f"{label} entry must use an exact == pin: {entry!r}"
        dist = _normalize_dist(match.group(1))
        assert dist not in parsed, f"Duplicate {label} entry for {dist}"
        parsed[dist] = match.group(2)
    return parsed


def _assert_build_backend_pinned(project: dict, uv_lock: dict, toolchain_lock: dict) -> None:
    build_lock = toolchain_lock["python_build"]
    build_system = project["build-system"]
    assert build_system["build-backend"] == build_lock["backend"] == "hatchling.build"

    requires_pins = _parse_exact_pins(build_system["requires"], label="build-system.requires")
    lock_requires = _parse_exact_pins(build_lock["requires"], label="toolchain-lock python_build.requires")
    assert requires_pins == lock_requires
    assert "hatchling" in requires_pins

    uv_cfg = project.get("tool", {}).get("uv", {})
    constraint_pins = _parse_exact_pins(
        uv_cfg.get("build-constraint-dependencies"),
        label="tool.uv.build-constraint-dependencies",
    )
    assert _REQUIRED_HATCHLING_CLOSURE <= constraint_pins.keys()
    for dist, version in requires_pins.items():
        assert constraint_pins.get(dist) == version

    expected_constraints = {
        _normalize_dist(name): version
        for name, version in build_lock["build_constraints"].items()
    }
    assert constraint_pins == expected_constraints

    licenses = {_normalize_dist(name): value for name, value in build_lock["licenses"].items()}
    assert set(licenses) == set(expected_constraints)
    for dist, lic in licenses.items():
        assert isinstance(lic, str) and lic.strip(), f"Missing license for {dist}"
        assert "GPL-3" not in lic.upper(), f"Disallowed GPL-3 license for {dist}: {lic}"

    manifest_constraints = uv_lock.get("manifest", {}).get("build-constraints")
    assert isinstance(manifest_constraints, list) and manifest_constraints
    lock_manifest_pins = _parse_exact_pins(
        [f"{row['name']}{row['specifier']}" for row in manifest_constraints],
        label="uv.lock manifest.build-constraints",
    )
    assert lock_manifest_pins == constraint_pins

    # Build backend stays isolated; never add hatchling to runtime or optional extras.
    runtime_and_extras = list(project["project"].get("dependencies", []))
    for group in project["project"].get("optional-dependencies", {}).values():
        runtime_and_extras.extend(group)
    assert not any(
        _normalize_dist(re.match(r"[A-Za-z0-9_.-]+", req).group(0)) == "hatchling"
        for req in runtime_and_extras
    )


@pytest.mark.parametrize(
    ("job", "step_name"),
    [
        ("mac-fast", "Verify imports with locked runtime dependencies only"),
        ("mac-fast", "Install locked Mac test dependencies"),
        ("python-and-head-host", "Install Python and locked dependencies"),
    ],
)
def test_host_ci_python_matches_toolchain_lock(job, step_name):
    code = Path(__file__).resolve().parents[1]
    reference = json.loads((code / "toolchain-lock.json").read_text())["python"]
    project = tomllib.loads((code / "pyproject.toml").read_text())
    assert project["project"]["requires-python"] == f">={reference}"
    workflow = yaml.safe_load(
        (code.parent / ".github/workflows/host-verification.yml").read_text()
    )
    step = next(
        step for step in workflow["jobs"][job]["steps"] if step.get("name") == step_name
    )
    lines = step["run"].splitlines()
    assert [line for line in lines if line.startswith("uv python install ")] == [
        f"uv python install {reference}"
    ]
    sync = [line.split() for line in lines if line.startswith("uv sync ")]
    assert len(sync) == 1
    assert sync[0][sync[0].index("--python") + 1] == reference
    assert "--locked" in sync[0]


@pytest.mark.parametrize(
    "fault",
    ["none", "numpy-drift", "missing-opencv", "bad-metadata", "extra-package", "wrong-opencv"],
)
def test_opencv_install_preserves_locked_environment(tmp_path, fault):
    code = Path(__file__).resolve().parents[1]
    workflow = yaml.safe_load(
        (code.parent / ".github/workflows/host-verification.yml").read_text()
    )
    step = next(
        step for step in workflow["jobs"]["python-and-head-host"]["steps"]
        if step.get("name") == "Install pinned headless OpenCV for dock geometry tests"
    )
    fake_uv = tmp_path / "uv"
    fake_uv.write_text(
        """#!/bin/bash
set -eu
case "$1 $2" in
  'pip freeze')
    if [ -f installed ]; then
      if [ "$FAULT" = numpy-drift ]; then echo 'numpy==9.9'; else echo 'numpy==2.4.6'; fi
      case "$FAULT" in
        missing-opencv) ;;
        wrong-opencv) echo 'opencv-python-headless==4.0.0' ;;
        *) echo 'opencv-python-headless==4.13.0.92' ;;
      esac
      if [ "$FAULT" = extra-package ]; then echo 'unexpected-package==1.0'; fi
    else
      echo 'numpy==2.4.6'
    fi
    echo 'pytest==9.2.0'
    ;;
  'pip install')
    shift 2
    [ "$*" = '--python .venv/bin/python --no-deps --only-binary :all: --require-hashes -r requirements-ci-opencv.txt' ]
    touch installed
    ;;
  'pip check')
    [ "$FAULT" != bad-metadata ]
    ;;
  *) exit 99 ;;
esac
"""
    )
    fake_uv.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "FAULT": fault}
    result = subprocess.run(
        ["bash", "-c", step["run"]], cwd=tmp_path, env=env,
        capture_output=True, text=True, timeout=30,
    )
    assert (result.returncode == 0) == (fault == "none"), result.stdout + result.stderr


def test_python_build_backend_and_closure_are_pinned_in_pyproject_lock_and_toolchain():
    code = Path(__file__).resolve().parents[1]
    project = tomllib.loads((code / "pyproject.toml").read_text(encoding="utf-8"))
    uv_lock = tomllib.loads((code / "uv.lock").read_text(encoding="utf-8"))
    toolchain_lock = json.loads((code / "toolchain-lock.json").read_text(encoding="utf-8"))
    _assert_build_backend_pinned(project, uv_lock, toolchain_lock)


@pytest.mark.parametrize(
    "mutation",
    [
        "unpinned-backend",
        "range-backend",
        "wrong-backend",
        "missing-constraints",
        "empty-constraints",
        "range-constraint",
        "missing-transitive",
        "backend-constraint-mismatch",
        "missing-lock-manifest",
        "drifted-lock-manifest",
        "hatchling-in-runtime",
        "hatchling-in-dev",
        "gpl3-license",
        "missing-license",
    ],
)
def test_python_build_backend_policy_rejects_unconstrained_or_drifted_mutations(mutation):
    code = Path(__file__).resolve().parents[1]
    project = copy.deepcopy(tomllib.loads((code / "pyproject.toml").read_text(encoding="utf-8")))
    uv_lock = copy.deepcopy(tomllib.loads((code / "uv.lock").read_text(encoding="utf-8")))
    toolchain_lock = copy.deepcopy(
        json.loads((code / "toolchain-lock.json").read_text(encoding="utf-8"))
    )

    if mutation == "unpinned-backend":
        project["build-system"]["requires"] = ["hatchling"]
    elif mutation == "range-backend":
        project["build-system"]["requires"] = ["hatchling>=1.33.0,<2"]
    elif mutation == "wrong-backend":
        project["build-system"]["build-backend"] = "setuptools.build_meta"
    elif mutation == "missing-constraints":
        project["tool"]["uv"].pop("build-constraint-dependencies")
    elif mutation == "empty-constraints":
        project["tool"]["uv"]["build-constraint-dependencies"] = []
    elif mutation == "range-constraint":
        project["tool"]["uv"]["build-constraint-dependencies"] = [
            "packaging>=24.2" if item.startswith("packaging==") else item
            for item in project["tool"]["uv"]["build-constraint-dependencies"]
        ]
    elif mutation == "missing-transitive":
        project["tool"]["uv"]["build-constraint-dependencies"] = [
            item
            for item in project["tool"]["uv"]["build-constraint-dependencies"]
            if not item.startswith("pathspec==")
        ]
    elif mutation == "backend-constraint-mismatch":
        project["build-system"]["requires"] = ["hatchling==1.32.0"]
    elif mutation == "missing-lock-manifest":
        uv_lock.pop("manifest")
    elif mutation == "drifted-lock-manifest":
        uv_lock["manifest"]["build-constraints"][0]["specifier"] = "==1.32.0"
    elif mutation == "hatchling-in-runtime":
        project["project"]["dependencies"].append("hatchling==1.33.0")
    elif mutation == "hatchling-in-dev":
        project["project"]["optional-dependencies"]["dev"].append("hatchling==1.33.0")
    elif mutation == "gpl3-license":
        toolchain_lock["python_build"]["licenses"]["pathspec"] = "GPL-3.0-only"
    elif mutation == "missing-license":
        toolchain_lock["python_build"]["licenses"].pop("tomlkit")

    with pytest.raises(AssertionError):
        _assert_build_backend_pinned(project, uv_lock, toolchain_lock)
