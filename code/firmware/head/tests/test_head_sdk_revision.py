"""Exercise the real build wrapper against a synthetic local SDK checkout."""

import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

CODE = Path(__file__).resolve().parents[3]


def git(cwd, *args):
    return subprocess.check_output(["git", "-C", str(cwd), *args], text=True).strip()


@pytest.fixture
def head_build(tmp_path):
    code = tmp_path / "code"
    scripts = code / "scripts"
    scripts.mkdir(parents=True)
    shutil.copyfile(CODE / "scripts/build_head.sh", scripts / "build_head.sh")
    build = code / "firmware/head/build/xiaozhi-sense"
    (build / "scripts").mkdir(parents=True)
    (build / "scripts/build.py").write_text(
        'import json, sys\nprint("BUILD_RAN")\nprint(json.dumps(sys.argv[1:]))\n'
    )
    (code / "firmware/head/dependencies.lock").write_text("locked\n")
    tools = tmp_path / ".tools"
    sdk = tools / "esp-idf"
    sdk.mkdir(parents=True)
    (sdk / "export.sh").write_text('echo SDK_EXPORTED\n')
    git(sdk, "init", "-q")
    git(sdk, "add", "export.sh")
    git(sdk, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "locked SDK")
    expected = git(sdk, "rev-parse", "HEAD")
    (code / "toolchain-lock.json").write_text(json.dumps({"esp_idf": {"commit": expected}}))
    python = tools / "sdk-bootstrap/bin/python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    return code, build, sdk


def run_build(code, args=("--board", "sense")):
    return subprocess.run(
        ["bash", str(code / "scripts/build_head.sh"), *args],
        capture_output=True, text=True, timeout=10, check=False,
    )


def assert_rejected(result, diagnostic):
    assert result.returncode != 0
    assert diagnostic in result.stderr
    assert "SDK_EXPORTED" not in result.stdout
    assert "BUILD_RAN" not in result.stdout


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_head_help_without_setup(tmp_path, flag):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copyfile(CODE / "scripts/build_head.sh", scripts / "build_head.sh")
    result = run_build(tmp_path, [flag])
    assert result.returncode == 0, result.stderr
    for item in ("Usage:", "default: sense", "modular", "cores3", "waveshare", "--private",
                 "-- --help"):
        assert item in result.stdout
    assert not (tmp_path / "firmware").exists()


def test_head_help_skips_lock_and_sdk_but_still_validates_board(head_build):
    code, build, _ = head_build
    result = run_build(code, ["--board", "sense", "--private", "--help"])
    assert result.returncode == 0 and "Usage:" in result.stdout
    assert "SDK_EXPORTED" not in result.stdout and "BUILD_RAN" not in result.stdout
    for args in (["--help", "--board"], ["--board", "unknown", "-h"]):
        assert run_build(code, args).returncode == 2
    assert not (build / "dependencies.lock").exists()


def test_head_upstream_help_preserves_arguments_and_preflight(head_build):
    code, build, _ = head_build
    args = ["--board", "sense", "--", "--help", "--name", "two words"]
    result = run_build(code, args)
    assert result.returncode == 0 and "SDK_EXPORTED" in result.stdout
    assert json.loads(result.stdout.splitlines()[-1])[-4:] == ["disabled", *args[3:]]
    (build / "dependencies.lock").write_text("different\n")
    assert_rejected(run_build(code, args), "Build dependency lock differs")


@pytest.mark.parametrize(
    "case", ["wrong_revision", "missing_git", "invalid_json", "missing_commit"]
)
def test_head_build_requires_locked_sdk_revision(head_build, case):
    code, _, sdk = head_build
    if case == "wrong_revision":
        git(sdk, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "--allow-empty", "-qm", "different SDK")
    elif case == "missing_git":
        shutil.rmtree(sdk / ".git")
    elif case == "invalid_json":
        (code / "toolchain-lock.json").write_text("{")
    elif case == "missing_commit":
        (code / "toolchain-lock.json").write_text('{"esp_idf": {}}')
    assert_rejected(run_build(code), "ESP-IDF revision")


@pytest.mark.parametrize("staged", [False, True])
def test_head_build_stops_before_export_when_sdk_tracked_file_changed(head_build, staged):
    code, _, sdk = head_build
    export = sdk / "export.sh"
    content = export.read_text() + "# Local SDK edit\n"
    export.write_text(content)
    if staged:
        git(sdk, "add", "export.sh")
    index = (sdk / ".git/index").read_bytes()

    assert_rejected(run_build(code), "ESP-IDF checkout is not verified clean")
    assert export.read_text() == content
    assert (sdk / ".git/index").read_bytes() == index


def test_head_build_ignores_untracked_output_but_checks_tracked_sdk_submodules(head_build):
    code, _, sdk = head_build
    source = sdk.parent / "fixture-component"
    source.mkdir()
    git(source, "init", "-q")
    (source / "input.txt").write_text("pinned\n")
    git(source, "add", "input.txt")
    git(source, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "component input")
    git(sdk, "-c", "protocol.file.allow=always", "submodule", "add", str(source), "fixture-component")
    git(sdk, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "pinned SDK with component")
    expected = git(sdk, "rev-parse", "HEAD")
    (code / "toolchain-lock.json").write_text(json.dumps({"esp_idf": {"commit": expected}}))

    component = sdk / "fixture-component"
    outputs = [sdk / "generated.tmp", component / "generated.tmp"]
    for output in outputs:
        output.write_text("generated output\n")
    result = run_build(code)
    assert result.returncode == 0 and "SDK_EXPORTED" in result.stdout
    assert "BUILD_RAN" in result.stdout

    tracked = component / "input.txt"
    tracked.write_text("local component edit\n")
    assert_rejected(run_build(code), "ESP-IDF checkout is not verified clean")
    assert tracked.read_text() == "local component edit\n"
    assert all(output.read_text() == "generated output\n" for output in outputs)


@pytest.mark.parametrize("existing_lock", [False, True])
def test_head_build_uses_pinned_component_lock(head_build, existing_lock):
    code, build, _ = head_build
    canonical = code / "firmware/head/dependencies.lock"
    local = build / "dependencies.lock"
    if existing_lock:
        shutil.copyfile(canonical, local)
    result = run_build(code)
    assert result.returncode == 0, result.stderr
    assert "SDK_EXPORTED" in result.stdout
    assert "BUILD_RAN" in result.stdout
    assert local.read_bytes() == canonical.read_bytes()


@pytest.mark.parametrize("change", ["rewrite", "remove"])
@pytest.mark.parametrize("build_exit", [0, 7])
def test_head_build_checks_component_lock_after_success(head_build, change, build_exit):
    code, build, _ = head_build
    local = build / "dependencies.lock"
    mutation = (
        "lock.write_text('resolved\\n')" if change == "rewrite" else "lock.unlink()"
    )
    (build / "scripts/build.py").write_text(
        "from pathlib import Path\n"
        "lock = Path(__file__).resolve().parents[1] / 'dependencies.lock'\n"
        "print('BUILD_RAN')\n"
        f"{mutation}\n"
        f"raise SystemExit({build_exit})\n"
    )

    result = run_build(code)
    assert "BUILD_RAN" in result.stdout
    assert result.returncode == (build_exit or 1)
    assert ("Build dependency lock changed" in result.stderr) == (build_exit == 0)
    if change == "rewrite":
        assert local.read_text() == "resolved\n"
    else:
        assert not local.exists()
    assert (code / "firmware/head/dependencies.lock").read_text() == "locked\n"


def test_head_build_rejects_changed_component_lock_without_overwriting(head_build):
    code, build, _ = head_build
    local = build / "dependencies.lock"
    local.write_text("different\n")
    assert_rejected(run_build(code), "Build dependency lock differs")
    assert local.read_text() == "different\n"
    assert (code / "firmware/head/dependencies.lock").read_text() == "locked\n"


@pytest.mark.parametrize("existing_lock", [False, True])
def test_head_build_rejects_missing_canonical_component_lock(head_build, existing_lock):
    code, build, _ = head_build
    local = build / "dependencies.lock"
    if existing_lock:
        local.write_text("locked\n")
    (code / "firmware/head/dependencies.lock").unlink()
    assert_rejected(run_build(code), "dependencies.lock")
    assert local.exists() == existing_lock


def test_missing_build_copy_points_to_shared_setup(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copyfile(CODE / "scripts/build_head.sh", scripts / "build_head.sh")
    result = run_build(tmp_path, [])
    assert result.returncode == 1
    assert_rejected(result, "code/firmware/head/build/xiaozhi-sense")
    assert "docs/README.md" in result.stderr
    assert (CODE.parent / "docs/README.md").is_file()
    assert not (tmp_path / "firmware").exists()


def test_default_build_is_the_public_sense_image(head_build):
    code, _, _ = head_build
    result = run_build(code, [])
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.splitlines()[-1]) == [
        "desk-robot/desk-robot-sense-s3", "--name", "desk-robot-sense-s3",
        "--language", "en-US", "--wake-word", "disabled",
    ]


def test_documented_sense_build_modes_forward_exact_arguments(head_build):
    code, _, _ = head_build
    readme = (CODE / "firmware/head/sense/README.md").read_text()
    commands = [
        shlex.split(line) for line in readme.splitlines()
        if line.startswith("bash scripts/build_head.sh ")
    ]
    assert len(commands) == 2
    assert commands == [
        ["bash", "scripts/build_head.sh", "--board", "sense"],
        ["bash", "scripts/build_head.sh", "--board", "sense", "--private"],
    ]
    common = ["desk-robot/desk-robot-sense-s3", "--name", "desk-robot-sense-s3",
              "--language", "en-US"]
    expected = [
        common + ["--wake-word", "disabled"],
        common + ["--config", "config.private.json", "--wake-word", "hiesp"],
    ]
    for command, arguments in zip(commands, expected, strict=True):
        result = subprocess.run(
            command, cwd=code, capture_output=True, text=True, timeout=10, check=False,
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout.splitlines()[-1]) == arguments


def test_build_head_ignores_ambient_git_env_vars(tmp_path):
    # #935: GIT_DIR / GIT_WORK_TREE must not spoof the pinned ESP-IDF check.
    code = tmp_path / "code"
    sdk = tmp_path / ".tools/esp-idf"
    boot = tmp_path / ".tools/sdk-bootstrap/bin"
    build = code / "firmware/head/build/xiaozhi-sense"
    (code / "scripts").mkdir(parents=True)
    (build / "scripts").mkdir(parents=True)
    boot.mkdir(parents=True)
    sdk.mkdir(parents=True)
    (code / "scripts/build_head.sh").write_text(
        (Path(__file__).resolve().parents[3] / "scripts/build_head.sh").read_text(),
        encoding="utf-8",
    )
    (code / "firmware/head/dependencies.lock").write_text("lock\n", encoding="utf-8")
    (build / "dependencies.lock").write_text("lock\n", encoding="utf-8")
    (build / "scripts/build.py").write_text("print('ok')\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=sdk, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=sdk, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=sdk, check=True)
    (sdk / "export.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=sdk, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=sdk, check=True)
    real_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=sdk, text=True).strip()
    (code / "toolchain-lock.json").write_text(
        json.dumps({"esp_idf": {"commit": real_sha}}), encoding="utf-8",
    )
    fake_repo = tmp_path / "fake_repo"
    fake_repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=fake_repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=fake_repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=fake_repo, check=True)
    (fake_repo / "f").write_text("x", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=fake_repo, check=True)
    subprocess.run(["git", "commit", "-qm", "fake"], cwd=fake_repo, check=True)
    py_shim = boot / "python"
    py_shim.write_text("#!/bin/sh\nexec python3 \"$@\"\n", encoding="utf-8")
    py_shim.chmod(0o755)
    import os

    env = dict(os.environ)
    env["GIT_DIR"] = str(fake_repo / ".git")
    env["GIT_WORK_TREE"] = str(fake_repo)
    res = subprocess.run(
        ["bash", "scripts/build_head.sh", "--board", "sense"],
        cwd=code, env=env, capture_output=True, text=True, timeout=15, check=False,
    )
    assert res.returncode == 0, res.stderr
