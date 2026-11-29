"""Exercise the real touch counter at its integer and boot fence boundaries."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HEAD = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_real_touch_edges_boundaries(tmp_path: Path, standard: str) -> None:
    compiler = shutil.which("c++")
    assert compiler is not None, "A native C++ compiler is required"
    binary = tmp_path / "touch_edges"
    args = [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Wconversion", "-Werror"]
    if sys.platform.startswith("linux"):
        args += [
            "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
            "-fno-omit-frame-pointer", "-no-pie",
        ]
    args += [
        "-I", str(HEAD / "overlay"),
        str(HEAD / "tests/real_touch_edges_boundary_test.cc"),
        "-o", str(binary),
    ]
    subprocess.run(args, check=True, timeout=30)
    subprocess.run([str(binary)], check=True, timeout=10)
