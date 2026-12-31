import asyncio
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def installer(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "server_overlay_inventory", ROOT / "laptop/server/install_overlay.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    overlay = tmp_path / "server/overlay"
    overlay.mkdir(parents=True)
    for name in (
        "desk_robot_bridge.py",
        "desk_robot_native_omni.py",
        "desk_robot_omni_audio.py",
        "desk_robot_omni_http_protocol.py",
        "desk_robot_tools.py",
        "desk_robot_voice_intents.py",
        "desk_robot_json_strict.py",
    ):
        (overlay / name).write_text(f"# {name}\n")
    shared = overlay.parent.parent / "src/desk_robot/spoken_requests.py"
    shared.parent.mkdir(parents=True)
    shared.write_bytes((ROOT / "laptop/src/desk_robot/spoken_requests.py").read_bytes())
    monkeypatch.setattr(module, "HERE", overlay.parent)
    return module, overlay


def test_new_extracted_module_is_included(installer):
    module, overlay = installer
    extra = overlay / "desk_robot_new_helper.py"
    extra.write_text("VALUE = 42\n")
    sources = module.overlay_sources()
    expected = {path.name: path.read_text() for path in overlay.glob("*.py")}
    expected["plugins_func/functions/desk_robot_tools.py"] = expected.pop("desk_robot_tools.py")
    assert sources == expected


@pytest.mark.parametrize("name", [
    "desk_robot_voice_intents.py", "desk_robot_tools.py", "desk_robot_json_strict.py",
])
def test_required_overlay_module_cannot_silently_disappear(installer, name):
    module, overlay = installer
    (overlay / name).unlink()
    with pytest.raises(FileNotFoundError):
        module.overlay_sources()


@pytest.mark.parametrize(
    "name", [
        "other.py", "nested/desk_robot_helper.py", "desk_robot_omni_wire.py",
        "desk_robot_spoken_requests.py",
    ],
)
def test_unsupported_overlay_layout_fails_closed(installer, name):
    module, overlay = installer
    path = overlay / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("VALUE = 42\n")
    with pytest.raises(ValueError, match="Unexpected server overlay module"):
        module.overlay_sources()


def test_standalone_speech_checks_humidity_against_aux_facts(installer, tmp_path, monkeypatch):
    module, _ = installer
    monkeypatch.setattr(module, "HERE", ROOT / "laptop/server")
    changes = module.files(ROOT / "upstream/xiaozhi-esp32-server/main/xiaozhi-server")
    for name, source in changes.items():
        if name.startswith("desk_robot_"):
            (tmp_path / name).write_text(source)
    # No site packages: exercise the installed flat modules, not the Mac wheel.
    subprocess.run([sys.executable, "-S", "-c", """
from desk_robot_spoken_requests import SpokenTimer, parse_spoken_reminder
from desk_robot_voice_intents import native_tool_speech_violates_facts as rejects
timer = parse_spoken_reminder("Pip, remind me in five minutes to stretch", robot_name="Pip")
assert isinstance(timer, SpokenTimer) and timer.delay_s == 300
assert parse_spoken_reminder("She said remind me in five minutes to stretch") is None
assert rejects("Reminder saved.", [{"reminder_created": False}])
facts = [{"source": "unqualified_wroom_gauge", "estimated_percent": 48, "cell_mv": 3800}]
assert rejects("Battery 48%, humidity 48%", facts)
assert rejects("Relative humidity is eighty-four percent", facts)
assert rejects("84%", facts)
assert rejects("Fully charged", facts)
assert not rejects("48% at 3.8 V", facts)
facts.append({"source": "validated_wroom_raw_aux_not_calibrated",
              "sht41": {"humidity_centi": 3200}})
assert not rejects("Battery 48%, humidity 32%", facts)
assert not rejects("Thirty-two percent RH", facts)
assert rejects("RH is 48%", facts)
"""], check=True, cwd=tmp_path, env={})


def test_generated_omni_wire_matches_mac_protocol_and_manifest(installer, tmp_path, monkeypatch):
    module, overlay = installer
    expected = (ROOT / "laptop/src/desk_robot/realtime_omni_protocol.py").read_bytes()
    # Mirror the laptop layout without editing the real canonical source.
    canonical = overlay.parent.parent / "src/desk_robot/realtime_omni_protocol.py"
    canonical.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_bytes(expected)
    brain_arbiter = overlay.parent.parent / "src/desk_robot/brain_arbiter.py"
    brain_arbiter.write_bytes((ROOT / "laptop/src/desk_robot/brain_arbiter.py").read_bytes())
    # Isolate unrelated upstream anchor substitutions, not the wire generation,
    # inventory, installation, hashing or verification paths under test.
    monkeypatch.setattr(module, "once", lambda source, old, new: source)
    upstream = tmp_path / "upstream"
    root = upstream / "main/xiaozhi-server"
    for name in (
        "core/connection.py",
        "core/api/vision_handler.py",
        "core/websocket_server.py",
        "core/handle/receiveAudioHandle.py",
        "app.py",
        "core/providers/asr/fun_local.py",
        "core/providers/tools/server_plugins/plugin_executor.py",
        "core/providers/tools/unified_tool_handler.py",
        "core/handle/intentHandler.py",
    ):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Pinned upstream fixture: 声音\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=upstream, check=True)
    subprocess.run(["git", "add", "."], cwd=upstream, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Overlay Test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture"],
        cwd=upstream, check=True,
    )
    pin = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=upstream, text=True).strip()
    monkeypatch.setattr(module, "PIN", pin)

    name = "desk_robot_omni_wire.py"
    assert module.files(root)[name].encode() == expected
    output = tmp_path / "installed"
    module.install(upstream, output)
    installed = output / "main/xiaozhi-server" / name
    marker = output / ".desk-robot-server-overlay.json"
    assert installed.read_bytes() == expected
    assert json.loads(marker.read_text())[name] == hashlib.sha256(expected).hexdigest()
    module.verify_installed_overlay(upstream, output)

    # A later canonical change must invalidate the previous manifest and
    # regenerate the actual module, rather than retaining a stale copy.
    updated = expected + b"\n# Updated canonical protocol\n"
    canonical.write_bytes(updated)
    with pytest.raises(ValueError, match="Server overlay is stale or incomplete"):
        module.verify_installed_overlay(upstream, output)
    module.install(upstream, output)
    assert installed.read_bytes() == updated
    assert json.loads(marker.read_text())[name] == hashlib.sha256(updated).hexdigest()
    module.verify_installed_overlay(upstream, output)

    installed.write_bytes(expected)
    with pytest.raises(ValueError, match="Server overlay file differs before launch"):
        module.verify_installed_overlay(upstream, output)


def _setup_overlay_repo(tmp_path: Path, installer, monkeypatch) -> tuple[object, Path]:
    module, overlay = installer
    expected = (ROOT / "laptop/src/desk_robot/realtime_omni_protocol.py").read_bytes()
    canonical = overlay.parent.parent / "src/desk_robot/realtime_omni_protocol.py"
    canonical.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_bytes(expected)
    brain_arbiter = overlay.parent.parent / "src/desk_robot/brain_arbiter.py"
    brain_arbiter.write_bytes((ROOT / "laptop/src/desk_robot/brain_arbiter.py").read_bytes())
    monkeypatch.setattr(module, "once", lambda source, old, new: source)
    upstream = tmp_path / "upstream"
    root = upstream / "main/xiaozhi-server"
    for name in (
        "core/connection.py",
        "core/api/vision_handler.py",
        "core/websocket_server.py",
        "core/handle/receiveAudioHandle.py",
        "app.py",
        "requirements.txt",
        "core/providers/asr/fun_local.py",
        "core/providers/tools/server_plugins/plugin_executor.py",
        "core/providers/tools/unified_tool_handler.py",
        "core/handle/intentHandler.py",
    ):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Pinned upstream fixture: 声音\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=upstream, check=True)
    subprocess.run(["git", "add", "."], cwd=upstream, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Overlay Test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture"],
        cwd=upstream, check=True,
    )
    pin = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=upstream, text=True).strip()
    monkeypatch.setattr(module, "PIN", pin)
    return module, upstream


def test_refresh_refuses_missing_unmanaged_tracked_requirement(
    installer, tmp_path, monkeypatch,
):
    module, upstream = _setup_overlay_repo(tmp_path, installer, monkeypatch)
    output = tmp_path / "installed"
    module.install(upstream, output)
    root = output / "main/xiaozhi-server"
    requirements = root / "requirements.txt"
    original_requirements = requirements.read_bytes()
    requirements.unlink()
    marker = output / ".desk-robot-server-overlay.json"
    installed = root / "desk_robot_bridge.py"
    before = {path: path.read_bytes() for path in (marker, installed)}

    changed = b"# refreshed overlay\n"
    (installer[1] / installed.name).write_bytes(changed)
    with pytest.raises(ValueError, match="Unmanaged tracked changes in server build"):
        module.install(upstream, output)

    assert not requirements.exists()
    assert {path: path.read_bytes() for path in before} == before
    requirements.write_bytes(original_requirements)
    module.install(upstream, output)
    assert installed.read_bytes() == changed
    module.verify_installed_overlay(upstream, output)


def test_launch_and_refresh_require_visible_installed_worktree(
    installer, tmp_path, monkeypatch,
):
    module, upstream = _setup_overlay_repo(tmp_path, installer, monkeypatch)
    output = tmp_path / "installed"
    module.install(upstream, output)
    marker = output / ".desk-robot-server-overlay.json"
    installed = output / "main/xiaozhi-server/desk_robot_bridge.py"
    before = {path: path.read_bytes() for path in (marker, installed)}
    changed = b"# refreshed overlay\n"

    with monkeypatch.context() as hidden_index:
        hidden_index.setattr(module, "_has_hidden_git_worktree_flags", lambda repo: repo == output)
        with pytest.raises(ValueError, match="Cannot verify installed server build with hidden"):
            module.verify_installed_overlay(upstream, output)
        (installer[1] / installed.name).write_bytes(changed)
        with pytest.raises(ValueError, match="Cannot verify installed server build with hidden"):
            module.install(upstream, output)

    assert {path: path.read_bytes() for path in before} == before
    module.install(upstream, output)
    assert installed.read_bytes() == changed
    module.verify_installed_overlay(upstream, output)


def test_install_preflight_blocks_conflicting_ancestor_on_first_install(
    installer, tmp_path, monkeypatch,
):
    module, upstream = _setup_overlay_repo(tmp_path, installer, monkeypatch)
    blocker = tmp_path / "blocker"
    blocker.write_text("keep")
    with pytest.raises(ValueError, match="Preserve conflicting overlay ancestor"):
        module.install(upstream, blocker / "out")
    assert blocker.read_text() == "keep"

    # Preflight failure inside a newly cloned overlay must leave no partial install.
    output = tmp_path / "fresh_out"
    original_files = module.files

    def files_with_conflict(root_path: Path) -> dict[str, str]:
        result = original_files(root_path)
        result["app.py/nested_helper.py"] = "# conflict\n"
        return result

    monkeypatch.setattr(module, "files", files_with_conflict)
    with pytest.raises(ValueError, match="Preserve conflicting overlay ancestor"):
        module.install(upstream, output)
    assert not output.exists()


def test_install_preflight_blocks_conflicting_ancestor_on_refresh_preserves_files(
    installer, tmp_path, monkeypatch,
):
    module, upstream = _setup_overlay_repo(tmp_path, installer, monkeypatch)
    output = tmp_path / "installed"
    module.install(upstream, output)

    marker = output / ".desk-robot-server-overlay.json"
    server_root = output / "main/xiaozhi-server"
    snapshot_manifest = marker.read_bytes()
    snapshot_files = {
        name: (server_root / name).read_bytes()
        for name in json.loads(marker.read_text())
    }
    blocking_file = server_root / "plugins_func/blocked_parent"
    blocking_file.parent.mkdir(parents=True, exist_ok=True)
    blocking_file.write_bytes(b"unmanaged-blocker")

    original_files = module.files

    def refreshed_files(root_path: Path) -> dict[str, str]:
        updated = {k: v + "\n# updated\n" for k, v in original_files(root_path).items()}
        updated["plugins_func/blocked_parent/new_module.py"] = "# should not write\n"
        return updated

    monkeypatch.setattr(module, "files", refreshed_files)
    with pytest.raises(ValueError, match="Preserve conflicting overlay ancestor"):
        module.install(upstream, output)

    assert marker.read_bytes() == snapshot_manifest
    assert blocking_file.read_bytes() == b"unmanaged-blocker"
    for name, before_bytes in snapshot_files.items():
        assert (server_root / name).read_bytes() == before_bytes


@pytest.mark.parametrize("failure", ["stage", "source", "manifest"])
def test_failed_refresh_keeps_prior_install_and_retry(installer, tmp_path, monkeypatch, failure):
    module, upstream = _setup_overlay_repo(tmp_path, installer, monkeypatch)
    output = tmp_path / "installed"
    module.install(upstream, output)
    root = output / "main/xiaozhi-server"
    marker = output / ".desk-robot-server-overlay.json"
    private = root / "data/.config.yaml"
    private.parent.mkdir()
    private.write_text("local only")
    private.chmod(0o600)
    first = root / "desk_robot_bridge.py"
    first.chmod(0o750)
    new = root / "desk_robot_new.py"
    last = root / "desk_robot_voice_intents.py"
    prior = module.files(upstream / "main/xiaozhi-server")
    original = {path: path.read_bytes() for path in [marker, first, last, private]}
    overlay = installer[1]
    for path in (first, new, last):
        (overlay / path.name).write_text(f"# refreshed {path.name}\n")

    write, replace = Path.write_text, Path.replace

    def interrupt_write(path, data, **kwargs):
        if failure == "stage" and data == f"# refreshed {last.name}\n":
            write(path, data[:3], **kwargs)
            raise OSError("interrupted write")
        return write(path, data, **kwargs)

    def interrupt_publish(path, destination):
        if (failure == "manifest" and destination == marker) or (
            failure == "source" and destination == last
        ):
            assert first.read_bytes() != original[first] and new.is_file()
            with pytest.raises(ValueError, match="stale or incomplete"):
                module.verify_installed_overlay(upstream, output)
            raise OSError("interrupted publication")
        return replace(path, destination)

    with monkeypatch.context() as fault:
        fault.setattr(Path, "write_text", interrupt_write)
        fault.setattr(Path, "replace", interrupt_publish)
        with pytest.raises(OSError, match="interrupted"):
            module.install(upstream, output)

    assert not new.exists()
    for path, contents in original.items():
        assert path.read_bytes() == contents
    assert first.stat().st_mode & 0o777 == 0o750
    with monkeypatch.context() as original_recipe:
        original_recipe.setattr(module, "files", lambda _: prior)
        module.verify_installed_overlay(upstream, output)
    module.install(upstream, output)
    module.verify_installed_overlay(upstream, output)
    assert first.stat().st_mode & 0o777 == 0o750
    assert private.read_bytes() == original[private]
    assert private.stat().st_mode & 0o777 == 0o600


def test_overlay_installs_utf8_source_under_ascii_locale(
    installer, tmp_path, monkeypatch, offline_git,
):
    module, upstream = _setup_overlay_repo(tmp_path, installer, monkeypatch)
    output = tmp_path / "installed"
    name = "desk_robot_bridge.py"
    payload = "# Xin chào\n".encode("utf-8")
    (installer[1] / name).write_bytes(payload)
    subprocess.run(
        [sys.executable, "-X", "utf8=0", "-c", '''
import codecs
import locale
from pathlib import Path
import runpy
import sys

assert codecs.lookup(locale.getpreferredencoding(False)).name == "ascii"
script, here, pin, upstream, output = sys.argv[1:]
functions = runpy.run_path(script)
install = functions["install"]
install.__globals__.update(HERE=Path(here), PIN=pin, once=lambda source, old, new: source)
install(Path(upstream), Path(output))
functions["verify_installed_overlay"](Path(upstream), Path(output))
''', str(ROOT / "laptop/server/install_overlay.py"), str(module.HERE), module.PIN,
         str(upstream), str(output)],
        check=True,
        env={**os.environ, "LC_ALL": "C", "PYTHONCOERCECLOCALE": "0"},
    )
    assert (output / "main/xiaozhi-server" / name).read_bytes() == payload
    marker = output / ".desk-robot-server-overlay.json"
    assert json.loads(marker.read_bytes())[name] == hashlib.sha256(payload).hexdigest()


@pytest.mark.parametrize("outcome", ["recover", "exhaust", "cancel"])
async def test_pinned_local_asr_retry_yields_before_second_attempt(
    installer, monkeypatch, outcome,
):
    module, _ = installer
    monkeypatch.setattr(module, "HERE", ROOT / "laptop/server")
    root = ROOT / "upstream/xiaozhi-esp32-server/main/xiaozhi-server"
    path = "core/providers/asr/fun_local.py"
    source = module.files(root).get(path, (root / path).read_text(encoding="utf-8"))

    auto_model = Mock(side_effect=AssertionError("Do not load the real speech model"))
    for name, exports in {
        "funasr": {"AutoModel": auto_model},
        "psutil": {},
        "config.logger": {"setup_logging": Mock()},
        "core.providers.asr.base": {"ASRProviderBase": object},
        "core.providers.asr.dto.dto": {"InterfaceType": object},
        "core.providers.asr.utils": {
            "lang_tag_filter": lambda text: {"content": text},
        },
    }.items():
        monkeypatch.setitem(sys.modules, name, SimpleNamespace(**exports))
    namespace = {"__name__": "test_pinned_asr"}
    exec(compile(source, path, "exec"), namespace)

    entered, resume = asyncio.Event(), asyncio.Event()
    delays = []

    async def backoff(delay):
        delays.append(delay)
        entered.set()
        await resume.wait()

    namespace["asyncio"] = SimpleNamespace(to_thread=asyncio.to_thread, sleep=backoff)
    namespace["time"] = SimpleNamespace(
        time=lambda: 0,
        sleep=Mock(side_effect=AssertionError("ASR retry blocks the event loop")),
    )
    generate = Mock(side_effect=[
        OSError("transient input failure"),
        OSError("persistent input failure") if outcome == "exhaust"
        else [{"text": "Remember the card"}],
    ])
    provider_type = namespace["ASRProvider"]
    provider = provider_type.__new__(provider_type)
    provider.model = SimpleNamespace(generate=generate)
    provider.language = "en"
    artifacts = SimpleNamespace(pcm_bytes=b"\x00\x00", file_path=None)
    speech = asyncio.create_task(provider.speech_to_text([], "test-session", artifacts))
    waiting = asyncio.create_task(entered.wait())
    try:
        done, _ = await asyncio.wait({speech, waiting}, return_when=asyncio.FIRST_COMPLETED)
        if speech in done:
            await speech  # Surface the blocking-sleep assertion on the original source.
        assert waiting in done and not speech.done()
        assert delays == [1] and generate.call_count == 1
        if outcome == "cancel":
            speech.cancel()
            with pytest.raises(asyncio.CancelledError):
                await speech
            assert generate.call_count == 1
        else:
            resume.set()
            result = await speech
            assert result == (
                ("", None) if outcome == "exhaust" else ({"content": "Remember the card"}, None)
            )
            assert generate.call_count == 2
        auto_model.assert_not_called()
    finally:
        waiting.cancel()
        speech.cancel()
        await asyncio.gather(waiting, speech, return_exceptions=True)
