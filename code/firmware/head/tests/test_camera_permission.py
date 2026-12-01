"""Device-owned camera grants expire and cannot revive retired capture epochs."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HEAD = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_device_camera_grants_fail_closed_at_expiry_and_revoke(tmp_path, standard):
    compiler = shutil.which("c++")
    assert compiler
    executable = tmp_path / "camera-permission"
    flags = ["-fno-pie", "-no-pie"] if sys.platform.startswith("linux") else []
    subprocess.run([
        compiler, f"-std={standard}", "-Wall", "-Wextra", "-Werror", "-pthread",
        "-fsanitize=address,undefined", "-fno-sanitize-recover=all", *flags,
        "-I", str(HEAD / "overlay"), str(HEAD / "tests/camera_permission_test.cc"),
        "-o", str(executable),
    ], check=True, timeout=30)
    subprocess.run([str(executable)], check=True, timeout=15)
