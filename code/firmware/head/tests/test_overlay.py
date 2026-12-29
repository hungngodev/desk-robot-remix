from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HEAD = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("overlay", HEAD / "install_overlay.py")
overlay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(overlay)
UPSTREAM = Path(os.environ.get("DESK_ROBOT_UPSTREAM", HEAD.parents[1] / "upstream/xiaozhi-esp32"))


def native_cpp_env() -> dict[str, str]:
    """Use Apple's actual SDK libc++ includes for the C++ harness on macOS.

    Never override a developer's explicit include path or mutate the shell.
    On non-Apple runners use the compiler's normal header discovery.
    """
    env = dict(os.environ)
    if sys.platform != "darwin" or env.get("CPLUS_INCLUDE_PATH"):
        return env
    xcrun = shutil.which("xcrun")
    if not xcrun:
        return env
    try:
        sdk = subprocess.run(
            [xcrun, "--show-sdk-path"], capture_output=True, text=True,
            check=False, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return env
    if sdk.returncode == 0 and sdk.stdout.strip():
        headers = Path(sdk.stdout.strip()) / "usr/include/c++/v1"
        if headers.is_dir():
            env["CPLUS_INCLUDE_PATH"] = str(headers)
    return env


def native_cpp_sanitizer_flags() -> list[str]:
    """Match the Linux cross-board sanitizer policy without changing Apple SDK setup."""
    if sys.platform.startswith("linux"):
        return [
            "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
            "-fno-omit-frame-pointer", "-no-pie",
        ]
    return []


class ProtocolTests(unittest.TestCase):
    def test_native_cpp_env_preserves_user_configuration(self):
        with patch.object(sys, "platform", "darwin"), patch.dict(
            os.environ, {"CPLUS_INCLUDE_PATH": "/already/configured"}
        ):
            with patch.object(shutil, "which") as lookup:
                self.assertEqual(
                    native_cpp_env()["CPLUS_INCLUDE_PATH"],
                    "/already/configured",
                )
                lookup.assert_not_called()

    def test_native_cpp_env_resolves_macos_sdk_only_when_needed(self):
        with patch.object(sys, "platform", "darwin"), patch.dict(
            os.environ, {"CPLUS_INCLUDE_PATH": ""}
        ), patch.object(shutil, "which", return_value="/usr/bin/xcrun"), patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess(
                args=[], returncode=0, stdout="/fake/MacOSX.sdk\n",
            ),
        ) as probe, patch.object(Path, "is_dir", return_value=True):
            env = native_cpp_env()
            self.assertEqual(
                env["CPLUS_INCLUDE_PATH"],
                str(Path("/fake/MacOSX.sdk") / "usr/include/c++/v1"),
            )
            probe.assert_called_once()
            self.assertEqual(probe.call_args.kwargs["timeout"], 5)
            self.assertEqual(os.environ["CPLUS_INCLUDE_PATH"], "")

    def test_native_cpp_env_skips_non_apple_platforms(self):
        for platform in ("linux", "win32"):
            with self.subTest(platform=platform), patch.object(
                sys, "platform", platform
            ), patch.dict(os.environ, {"CPLUS_INCLUDE_PATH": ""}), patch.object(
                shutil, "which"
            ) as lookup:
                self.assertEqual(native_cpp_env(), dict(os.environ))
                lookup.assert_not_called()

    def test_native_cpp_env_falls_back_on_unavailable_or_timed_out_sdk(self):
        with patch.object(sys, "platform", "darwin"), patch.dict(
            os.environ, {"CPLUS_INCLUDE_PATH": ""}
        ):
            with patch.object(shutil, "which", return_value=None):
                self.assertEqual(native_cpp_env(), dict(os.environ))
            for error in (OSError("missing xcrun"), subprocess.TimeoutExpired("xcrun", 5)):
                with self.subTest(error=error), patch.object(
                    shutil, "which", return_value="/usr/bin/xcrun"
                ), patch("subprocess.run", side_effect=error):
                    self.assertEqual(native_cpp_env(), dict(os.environ))

    def test_native_cpp_env_rejects_missing_headers_or_failed_probe(self):
        with patch.object(sys, "platform", "darwin"), patch.dict(
            os.environ, {"CPLUS_INCLUDE_PATH": ""}
        ), patch.object(shutil, "which", return_value="/usr/bin/xcrun"):
            for returncode, stdout in ((1, "/fake/sdk"), (0, ""), (0, "/fake/sdk")):
                with self.subTest(returncode=returncode, stdout=stdout), patch(
                    "subprocess.run",
                    return_value=subprocess.CompletedProcess([], returncode, stdout),
                ), patch.object(Path, "is_dir", return_value=False):
                    self.assertEqual(native_cpp_env(), dict(os.environ))

    def test_native_protocol_and_ack_regressions(self):
        compiler = shutil.which("c++")
        self.assertIsNotNone(compiler, "A native C++20 compiler is required")
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "protocol-test"
            subprocess.run([
                compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                *native_cpp_sanitizer_flags(), "-I", str(HEAD / "overlay"),
                str(HEAD / "tests/protocol_test.cc"), "-o", str(exe),
            ], check=True, env=native_cpp_env(), timeout=60)
            subprocess.run([str(exe)], check=True, timeout=30)


class BuildSelectionTests(unittest.TestCase):
    def test_target_rejects_upstream_before_install_or_removal(self):
        argv = ["install_overlay.py", "--target", "build", "--upstream", "source"]
        with patch.object(overlay, "apply") as apply, patch.object(overlay, "remove") as remove:
            for extra in ([], ["--remove"]):
                with self.subTest(extra=extra), patch.object(sys, "argv", argv + extra), patch("sys.stderr"):
                    with self.assertRaises(SystemExit) as error:
                        overlay.main()
                    self.assertEqual(error.exception.code, 2)
            apply.assert_not_called()
            remove.assert_not_called()

    def test_missing_output_pin_leaves_destination_reusable(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            upstream, repaired = root / "source", root / "repaired"
            output = root / "copies" / "bench"

            def git(repo, *args):
                return subprocess.check_output(
                    ["git", "-C", str(repo), "-c", "user.name=Test",
                     "-c", "user.email=test@example.invalid", *args],
                    text=True, stderr=subprocess.PIPE,
                ).strip()

            for repo in (upstream, repaired):
                repo.mkdir()
                git(repo, "init", "-q")
                git(repo, "commit", "--allow-empty", "--no-gpg-sign", "-qm", repo.name)
            starting_head = git(upstream, "rev-parse", "HEAD")
            pin = git(repaired, "rev-parse", "HEAD")
            self.assertNotEqual(starting_head, pin)
            argv = ["install_overlay.py", "--upstream", str(upstream), "--output", str(output)]
            with (
                patch.dict(os.environ, {"GIT_ALLOW_PROTOCOL": "file"}),
                patch.object(sys, "argv", argv),
                patch.object(overlay, "PIN", pin),
                patch.object(overlay, "apply") as apply,
            ):
                with patch("sys.stderr") as stderr, self.assertRaises(SystemExit) as missing:
                    overlay.main()
                self.assertEqual(missing.exception.code, 2)
                self.assertIn(pin, "".join(args.args[0] for args in stderr.write.call_args_list))
                self.assertFalse(output.exists())
                self.assertFalse(output.parent.exists())
                apply.assert_not_called()

                # Repair only the local source; the pin need not be on its current branch.
                git(upstream, "fetch", "-q", "--", str(repaired), "HEAD:refs/heads/restored-pin")
                overlay.main()
                apply.assert_called_once_with(output, "sense")
                self.assertEqual(git(output, "rev-parse", "HEAD"), pin)
                self.assertEqual(git(upstream, "rev-parse", "HEAD"), starting_head)

    def test_build_script_selects_distinct_board_copy_and_private_settings(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            script = root / "scripts/build_head.sh"
            script.parent.mkdir()
            shutil.copy(HEAD.parents[1] / "scripts/build_head.sh", script)
            (root / "firmware/head").mkdir(parents=True)
            shutil.copy(HEAD / "dependencies.lock", root / "firmware/head/dependencies.lock")
            for name in ("xiaozhi", "xiaozhi-modular"):
                build_script = root / "firmware/head/build" / name / "scripts/build.py"
                build_script.parent.mkdir(parents=True)
                build_script.touch()
            python = root / ".tools/sdk-bootstrap/bin/python"
            python.parent.mkdir(parents=True)
            python.write_text(
                f"#!{Path(sys.executable).resolve()}\nimport json, os, sys\n"
                "if sys.argv[1:2] == ['-c']:\n    exec(sys.argv[2])\nelse:\n"
                "    open(os.environ['TRACE_PATH'], 'w').write(json.dumps(sys.argv[1:]))\n"
            )
            python.chmod(0o755)
            export = root / ".tools/esp-idf/export.sh"
            export.parent.mkdir(parents=True)
            export.write_text(":\n")
            sdk = export.parent
            subprocess.run(["git", "-C", str(sdk), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(sdk), "add", "export.sh"], check=True)
            subprocess.run(
                [
                    "git", "-C", str(sdk),
                    "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "-qm", "locked SDK",
                ],
                check=True,
            )
            sdk_commit = subprocess.check_output(
                ["git", "-C", str(sdk), "rev-parse", "HEAD"], text=True
            ).strip()
            (root / "toolchain-lock.json").write_text(
                json.dumps({"esp_idf": {"commit": sdk_commit}})
            )
            trace = root / "args.json"
            env = dict(os.environ, TRACE_PATH=str(trace))
            subprocess.run(["bash", str(script), "--board", "cores3"], env=env, check=True)
            args = json.loads(trace.read_text())
            self.assertEqual(args[0], "firmware/head/build/xiaozhi/scripts/build.py")
            self.assertIn("desk-robot/desk-robot-core-s3", args)
            self.assertIn("disabled", args)
            subprocess.run(["bash", str(script), "--board", "modular", "--private", "--skip-merge"], env=env, check=True)
            args = json.loads(trace.read_text())
            self.assertEqual(args[0], "firmware/head/build/xiaozhi-modular/scripts/build.py")
            self.assertIn("desk-robot/desk-robot-modular-s3", args)
            self.assertIn("config.private.json", args)
            self.assertIn("--skip-merge", args)
            self.assertNotIn("disabled", args)
            invalid = subprocess.run(["bash", str(script), "--board", "wrong"], env=env, capture_output=True)
            self.assertEqual(invalid.returncode, 2)
            lock = root / "firmware/head/build/xiaozhi-modular/dependencies.lock"
            lock.write_text("changed dependency lock\n")
            invalid = subprocess.run(["bash", str(script), "--board", "modular"], env=env, capture_output=True)
            self.assertEqual(invalid.returncode, 1)
            self.assertIn(b"dependency lock differs", invalid.stderr)

    def test_modular_snapshot_freshness_and_failures(self):
        compiler = shutil.which("c++")
        self.assertIsNotNone(compiler, "A native C++23 compiler is required")
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "snapshot-test"
            subprocess.run([
                compiler, "-std=c++23", "-Wall", "-Wextra", "-Werror",
                *native_cpp_sanitizer_flags(), "-I", str(HEAD),
                str(HEAD / "tests/snapshot_test.cc"), "-o", str(exe),
            ], check=True, env=native_cpp_env(), timeout=60)
            subprocess.run([str(exe)], check=True, timeout=30)

class OverlayPathTests(unittest.TestCase):
    """Exercise the installer transaction without requiring an upstream clone."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "checkout"
        self.root.mkdir()
        self.external = Path(temp.name) / "external"
        self.external.mkdir()
        self.board = self.root / overlay.BOARD
        self.board.parent.parent.mkdir(parents=True)
        self.plan = {f"{overlay.BOARD}/config.json": b"{}"}
        self.recipe_root = Path(temp.name) / "recipe"
        (self.recipe_root / "overlay").mkdir(parents=True)
        (self.recipe_root / "install_overlay.py").write_bytes(b"installer")
        (self.recipe_root / "BOARD_README.md").write_bytes(b"board readme")
        (self.recipe_root / "audio_debug_server.py").write_bytes(b"debug receiver")
        self.driver = self.recipe_root / "overlay/driver.cc"
        self.driver.write_bytes(b"driver v1")
        recipe_root = patch.object(overlay, "HERE", self.recipe_root)
        recipe_root.start()
        self.addCleanup(recipe_root.stop)
        git = patch.object(
            overlay.subprocess, "check_output",
            side_effect=lambda args, **kwargs: overlay.PIN if "rev-parse" in args else "",
        )
        git.start()
        self.addCleanup(git.stop)
        planner = patch.object(overlay, "planned_files", return_value=self.plan)
        planner.start()
        self.addCleanup(planner.stop)

    def assert_install_refused(self):
        with self.assertRaisesRegex(ValueError, "symlink"):
            overlay.apply(self.root)
        self.assertFalse((self.root / overlay.MARKER).is_file())
        self.assertEqual(list(self.external.iterdir()), [])

    def test_untracked_board_parent_symlink(self):
        self.board.parent.symlink_to(self.external, target_is_directory=True)
        self.assert_install_refused()
        self.assertTrue(self.board.parent.is_symlink())

    def test_dangling_board_symlink(self):
        self.board.parent.mkdir()
        self.board.symlink_to(self.external / "missing", target_is_directory=True)
        self.assert_install_refused()
        self.assertTrue(self.board.is_symlink())

    def test_dangling_marker_symlink(self):
        marker = self.root / overlay.MARKER
        marker.symlink_to(self.external / "missing")
        self.assert_install_refused()
        with self.assertRaisesRegex(ValueError, "symlink"):
            overlay.remove(self.root)
        self.assertTrue(marker.is_symlink())

    def test_planned_file_symlink(self):
        path = self.root / "main/foreign.txt"
        path.symlink_to(self.external / "missing")
        self.plan["main/foreign.txt"] = b"replacement"
        self.assert_install_refused()
        self.assertTrue(path.is_symlink())

    def test_clean_install_reapply_remove(self):
        overlay.apply(self.root)
        marker = self.root / overlay.MARKER
        before = marker.read_bytes()
        overlay.apply(self.root)
        self.assertEqual(marker.read_bytes(), before)
        self.assertEqual((self.board / "config.json").read_bytes(), b"{}")
        overlay.remove(self.root)
        self.assertFalse(marker.exists())
        self.assertFalse(self.board.exists())

    def test_recovery_rejects_symlink_even_with_matching_bytes(self):
        overlay.apply(self.root)
        path = self.board / "config.json"
        other = self.root / "local.json"
        other.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(other)
        with self.assertRaisesRegex(ValueError, "path escapes pinned checkout.*symlink"):
            overlay.remove(self.root)
        self.assertTrue(path.is_symlink())
        self.assertTrue((self.root / overlay.MARKER).is_file())
        self.assertEqual(other.read_bytes(), b"{}")

    def test_removal_preflights_other_board_paths(self):
        overlay.apply(self.root)
        other = self.root / overlay.BOARDS["sense"]
        other.symlink_to(self.external, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            overlay.remove(self.root)
        self.assertTrue((self.board / "config.json").is_file())
        self.assertTrue((self.root / overlay.MARKER).is_file())
        self.assertTrue(other.is_symlink())

    def test_reapply_refuses_stale_recipe_without_changing_installed_files(self):
        overlay.apply(self.root)
        marker = self.root / overlay.MARKER
        original_marker = marker.read_bytes()
        self.driver.write_bytes(b"driver v2")
        self.plan[f"{overlay.BOARD}/config.json"] = b'{"version": 2}'
        with self.assertRaisesRegex(ValueError, "recipe changed.*--remove"):
            overlay.apply(self.root)
        self.assertEqual(marker.read_bytes(), original_marker)
        self.assertEqual((self.board / "config.json").read_bytes(), b"{}")
        overlay.remove(self.root)
        overlay.apply(self.root)
        self.assertEqual((self.board / "config.json").read_bytes(), b'{"version": 2}')

    def test_legacy_journal_remains_recoverable_but_not_current(self):
        overlay.apply(self.root)
        marker = self.root / overlay.MARKER
        state = json.loads(marker.read_text())
        for info in state.values():
            del info["recipe_sha256"]
            del info["manifest_sha256"]
        marker.write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError, "predates recipe tracking"):
            overlay.apply(self.root)
        overlay.remove(self.root)
        self.assertFalse(marker.exists())
        self.assertFalse(self.board.exists())

    def test_manifest_rejects_missing_entry_and_changed_original(self):
        existing = self.root / "main/existing.cc"
        existing.write_bytes(b"original")
        self.plan["main/existing.cc"] = b"new"
        overlay.apply(self.root)
        marker = self.root / overlay.MARKER
        original_marker = marker.read_text()
        for case in ("missing entry", "changed original"):
            with self.subTest(case=case):
                state = json.loads(original_marker)
                if case == "missing entry":
                    del state["main/existing.cc"]
                else:
                    state["main/existing.cc"]["original"] = "Zm9yZ2Vk"
                damaged = json.dumps(state)
                marker.write_text(damaged)
                for action in (overlay.apply, overlay.remove):
                    with self.assertRaisesRegex(ValueError, "manifest digest"):
                        action(self.root)
                    self.assertEqual(marker.read_text(), damaged)
                    self.assertEqual(existing.read_bytes(), b"new")
                    self.assertEqual((self.board / "config.json").read_bytes(), b"{}")
        marker.write_text(original_marker)
        overlay.remove(self.root)
        self.assertEqual(existing.read_bytes(), b"original")

    def test_recipe_only_legacy_journal_remains_recoverable_but_not_current(self):
        overlay.apply(self.root)
        marker = self.root / overlay.MARKER
        state = json.loads(marker.read_text())
        for info in state.values():
            del info["manifest_sha256"]
        marker.write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError, "predates manifest tracking"):
            overlay.apply(self.root)
        overlay.remove(self.root)
        self.assertFalse(marker.exists())

    def test_recipe_mutation_during_planning_refused_before_journal(self):
        def changing_plan(*args):
            self.driver.write_bytes(b"driver v2")
            return self.plan

        with patch.object(overlay, "planned_files", side_effect=changing_plan):
            with self.assertRaisesRegex(ValueError, "recipe changed while planning"):
                overlay.apply(self.root)
        self.assertFalse((self.root / overlay.MARKER).exists())
        self.assertFalse(self.board.exists())

    def test_recipe_digest_distinguishes_board_sources_and_shared_inputs(self):
        (self.recipe_root / "modular_snapshot.inc").write_bytes(b"snapshot")
        for board in ("modular", "sense", "waveshare"):
            folder = self.recipe_root / board
            folder.mkdir()
            (folder / "config.json").write_bytes(board.encode())
        before = {board: overlay.overlay_recipe_digest(board) for board in overlay.BOARDS}
        (self.recipe_root / "sense/config.json").write_bytes(b"sense v2")
        self.assertNotEqual(overlay.overlay_recipe_digest("sense"), before["sense"])
        for board in ("cores3", "modular", "waveshare"):
            self.assertEqual(overlay.overlay_recipe_digest(board), before[board])
        sense_digest = overlay.overlay_recipe_digest("sense")
        (self.recipe_root / "audio_debug_server.py").write_bytes(b"debug receiver v2")
        self.assertNotEqual(overlay.overlay_recipe_digest("sense"), sense_digest)
        self.driver.write_bytes(b"driver v2")
        for board in overlay.BOARDS:
            self.assertNotEqual(overlay.overlay_recipe_digest(board), before[board])

    def test_recipe_digest_tracks_copied_documentation(self):
        (self.recipe_root / "modular_snapshot.inc").write_bytes(b"snapshot")
        for board in ("modular", "sense", "waveshare"):
            folder = self.recipe_root / board
            folder.mkdir()
            (folder / "README.md").write_bytes(b"readme")
        for filename in ("sense/README.md", "BOARD_README.md"):
            before = {board: overlay.overlay_recipe_digest(board) for board in overlay.BOARDS}
            (self.recipe_root / filename).write_bytes(b"updated")
            for board in overlay.BOARDS:
                changed = overlay.overlay_recipe_digest(board) != before[board]
                self.assertEqual(changed, board == "sense" or filename == "BOARD_README.md")

    def test_malformed_recipe_digest_refused_before_removal(self):
        overlay.apply(self.root)
        marker = self.root / overlay.MARKER
        state = json.loads(marker.read_text())
        next(iter(state.values()))["recipe_sha256"] = "invalid"
        marker.write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError, "Invalid head overlay journal recipe digest"):
            overlay.remove(self.root)
        self.assertTrue(marker.is_file())
        self.assertEqual((self.board / "config.json").read_bytes(), b"{}")

    def test_malformed_journal_cannot_mutate_installed_files(self):
        overlay.apply(self.root)
        marker = self.root / overlay.MARKER
        original_marker = marker.read_text()
        state = json.loads(original_marker)
        name, entry = next(iter(state.items()))
        encoded = json.dumps(entry)
        duplicate_path = "{" + json.dumps(name) + ":" + encoded + ","
        duplicate_path += json.dumps(name) + ":" + encoded + "}"
        duplicate_field = original_marker.replace('"original": null',
                                                  '"original": null, "original": "eA=="')
        cases = {
            "duplicate path": duplicate_path,
            "duplicate field": duplicate_field,
            "overlapping paths": json.dumps({**state, name + "/child": entry}),
            "NUL path": json.dumps({**state, "main/a\u0000b": entry}),
            "unrelated script": json.dumps({**state, "scripts/unrelated.py": entry}),
            "mixed recipe": json.dumps({
                **state, "main/other": {**entry, "recipe_sha256": "0" * 64},
            }),
        }
        for label, malformed in cases.items():
            with self.subTest(label=label):
                marker.write_text(malformed)
                with self.assertRaisesRegex(ValueError, "Invalid head overlay journal"):
                    overlay.remove(self.root)
                with self.assertRaisesRegex(ValueError, "Invalid head overlay journal"):
                    overlay.apply(self.root)
                self.assertEqual(marker.read_text(), malformed)
                self.assertEqual((self.board / "config.json").read_bytes(), b"{}")
        marker.write_text(original_marker)
        overlay.remove(self.root)
        self.assertFalse(marker.exists())

    def test_journal_restores_both_new_host_scripts(self):
        names = ("scripts/audio_debug_server.py", "scripts/release.py")
        for name in names:
            script_path = self.root / name
            script_path.parent.mkdir(parents=True, exist_ok=True)
            script_path.write_bytes(b"original")
            self.plan[name] = b"hardened"
        overlay.apply(self.root)
        for name in names:
            self.assertEqual((self.root / name).read_bytes(), b"hardened")
        overlay.remove(self.root)
        for name in names:
            self.assertEqual((self.root / name).read_bytes(), b"original")

    def test_journal_allows_p3_player_host_script_and_rejects_arbitrary_path(self):
        script_path = self.root / "scripts/p3_tools/p3_gui_player.py"
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_bytes(b"original p3 player")
        self.plan["scripts/p3_tools/p3_gui_player.py"] = b"instrumented p3 player"
        overlay.apply(self.root)
        self.assertEqual(script_path.read_bytes(), b"instrumented p3 player")
        marker = self.root / overlay.MARKER
        state = json.loads(marker.read_text())
        state["unrelated/arbitrary.py"] = dict(state["scripts/p3_tools/p3_gui_player.py"])
        marker.write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError, "Invalid head overlay journal entry"):
            overlay.remove(self.root)
        del state["unrelated/arbitrary.py"]
        marker.write_text(json.dumps(state))
        overlay.remove(self.root)
        self.assertEqual(script_path.read_bytes(), b"original p3 player")


@unittest.skipUnless((UPSTREAM / "main/boards/common/esp_video.cc").is_file(), "Pinned upstream fixture unavailable")
class OverlayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        paths = ["main/Kconfig.projbuild", "main/CMakeLists.txt", "main/mcp_server.cc", "main/boards/common/camera.h", "main/boards/common/esp_video.h", "main/boards/common/esp_video.cc"]
        # Sense overlays urgent-stop and the pinned Xiaozhi I2S writer; no
        # shortcut synthetic codec is installed in the firmware clone.
        paths += [
            "main/application.cc", "main/application.h",
            "main/display/oled_display.cc", "main/display/oled_display.h",
            "main/audio/audio_service.cc", "main/audio/audio_service.h",
            "main/audio/audio_codec.cc", "main/audio/audio_codec.h",
            "main/audio/codecs/no_audio_codec.cc",
            "main/protocols/protocol.cc", "main/protocols/protocol.h",
            "main/protocols/websocket_protocol.cc",
            "main/protocols/websocket_protocol.h",
            "scripts/p3_tools/p3_gui_player.py",
            "scripts/audio_debug_server.py", "scripts/release.py",
        ]
        paths += ["main/boards/common/esp32_camera.h", "main/boards/common/esp32_camera.cc"]
        paths += [p.relative_to(UPSTREAM).as_posix() for p in (UPSTREAM / "main/boards/m5stack/core-s3").iterdir() if p.is_file()]
        self.original = {}
        for name in paths:
            data = (UPSTREAM / name).read_bytes()
            self.original[name] = data
            dest = self.root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        self.git = patch.object(overlay.subprocess, "check_output", side_effect=lambda args, **kwargs: overlay.PIN if "rev-parse" in args else "")
        self.git.start()

    def tearDown(self):
        self.git.stop()
        self.temp.cleanup()

    def test_unique_board_and_shared_camera_lock(self):
        overlay.apply(self.root)
        config = json.loads((self.root / overlay.BOARD / "config.json").read_text())
        self.assertEqual(config["type"], "desk-robot-core-s3")
        source = (self.root / overlay.BOARD / "desk_robot_core_s3.cc").read_text()
        self.assertEqual(source.count("DECLARE_BOARD("), 1)
        self.assertIn("DECLARE_BOARD(DeskRobotCoreS3Board)", source)
        self.assertLess(source.index("WifiBoard::StartNetwork();"), source.index("robot_bridge.Start();"))
        self.assertEqual((self.root / overlay.BOARD / "config.h").read_bytes(), self.original["main/boards/m5stack/core-s3/config.h"])
        mcp = (self.root / "main/mcp_server.cc").read_text()
        lock = mcp.index("camera_lock(camera->AccessMutex())")
        self.assertLess(lock, mcp.index("camera->Capture()"))
        self.assertLess(lock, mcp.index("camera->Explain(question)"))
        for name, original in self.original.items():
            if "m5stack/core-s3" in name:
                self.assertEqual((self.root / name).read_bytes(), original)

    def test_install_idempotent_remove_exactly_restores_sources(self):
        overlay.apply(self.root)
        snapshot = {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        overlay.apply(self.root)
        self.assertEqual(snapshot, {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        overlay.remove(self.root)
        for name, data in self.original.items():
            self.assertEqual((self.root / name).read_bytes(), data)
        self.assertFalse((self.root / overlay.BOARD).exists())
        self.assertFalse((self.root / overlay.MARKER).exists())

    def test_drift_is_preserved(self):
        overlay.apply(self.root)
        file = self.root / overlay.BOARD / "robot_bridge.cc"
        file.write_text(file.read_text() + "\n// local modification\n")
        with self.assertRaisesRegex(ValueError, "drift"):
            overlay.apply(self.root)
        with self.assertRaisesRegex(ValueError, "changed"):
            overlay.remove(self.root)
        self.assertIn("local modification", file.read_text())

    def test_anchor_mismatch_makes_no_partial_changes(self):
        path = self.root / "main/mcp_server.cc"
        path.write_text(path.read_text().replace("                    if (!camera->Capture()) {", "                    if (false) {"))
        with self.assertRaisesRegex(ValueError, "anchor"):
            overlay.apply(self.root)
        self.assertFalse((self.root / overlay.BOARD).exists())
        self.assertFalse((self.root / overlay.MARKER).exists())

    def test_interrupted_overlay_write_has_no_success_marker(self):
        """An interrupted source patch must not be mistaken for an install."""
        atomic_write = overlay.atomic_replace_bytes
        attempts = 0

        def interrupted_write(path, data):
            nonlocal attempts
            attempts += 1
            if attempts == 2:
                raise OSError("simulated interrupted overlay write")
            return atomic_write(path, data)

        # Journal publication now uses atomic_replace_bytes, not
        # Path.write_bytes. Inject failure in the real transaction seam.
        with patch.object(overlay, "atomic_replace_bytes",
                          side_effect=interrupted_write):
            with self.assertRaisesRegex(OSError, "simulated interrupted"):
                overlay.apply(self.root)
        self.assertGreaterEqual(attempts, 2)
        self.assertFalse((self.root / overlay.MARKER).exists())
        self.assertFalse((self.root / (overlay.MARKER + ".tmp")).exists())
        self.assertFalse((self.root / overlay.BOARD).exists())
        for name, original in self.original.items():
            self.assertEqual((self.root / name).read_bytes(), original)

    def test_wrong_commit_refused(self):
        self.git.stop()
        with patch.object(overlay.subprocess, "check_output", return_value="wrong-commit"):
            with self.assertRaisesRegex(ValueError, "Requires Xiaozhi commit"):
                overlay.apply(self.root)
        self.git.start()

    def test_sense_installed_component_inventory_and_exact_rollback(self):
        """The selected build must receive every Sense and shared board file."""
        overlay.apply(self.root, "sense")
        board = self.root / overlay.BOARDS["sense"]
        expected = {
            path.name: path.read_bytes()
            for folder in (HEAD / "sense", HEAD / "overlay")
            for path in folder.iterdir()
            if path.is_file() and path.suffix in (".cc", ".h", ".hpp", ".json", ".md")
        }
        required = {
            "config.h", "config.json", "desk_robot_sense.cc",
            "sense_reference_codec.cc", "sense_reference_codec.h",
            "reference_timeline.h", "sense_pcm_window.h", "sense_speaker_activity.hpp",
            "face_eye_display.hpp", "face_eye_animator.hpp", "stackchan_behavior.hpp",
            "robot_bridge.cc", "robot_bridge.h", "robot_protocol.h", "real_touch_edges.h",
        }
        self.assertFalse(required - expected.keys(), "Missing required source component")
        installed = {path.name: path.read_bytes() for path in board.iterdir() if path.is_file()}
        self.assertEqual(installed, expected)
        for variant, path in overlay.BOARDS.items():
            if variant != "sense":
                self.assertFalse((self.root / path).exists())
        cmake = (self.root / "main/CMakeLists.txt").read_text()
        self.assertIn(
            'elseif(CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3)\n'
            '    set(BOARD_DIR "desk-robot/desk-robot-sense-s3")', cmake,
        )
        self.assertIn(
            "if(CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3)\n"
            "    list(APPEND MAIN_PRIV_REQUIRES_EXTRA esp_http_server)", cmake,
        )
        kconfig = (self.root / "main/Kconfig.projbuild").read_text()
        self.assertIn("config BOARD_TYPE_DESK_ROBOT_SENSE_S3", kconfig)
        p3_path = "scripts/p3_tools/p3_gui_player.py"
        original_p3 = self.original[p3_path]
        installed_p3 = (self.root / p3_path).read_bytes()
        self.assertNotEqual(installed_p3, original_p3)
        self.assertEqual(
            installed_p3, overlay.instrument_p3_player(original_p3.decode()).encode(),
        )
        compile(installed_p3, p3_path, "exec")
        self.assertEqual((UPSTREAM / p3_path).read_bytes(), original_p3)
        overlay.remove(self.root)
        self.assertFalse(board.exists())
        self.assertEqual(
            {path.relative_to(self.root).as_posix(): path.read_bytes()
             for path in self.root.rglob("*") if path.is_file()},
            self.original,
        )

    def test_sense_tx_scratch_reuses_startup_buffer(self):
        """Compile the installed pinned writer and lifecycle, not a replacement."""
        compiler = shutil.which("g++") or shutil.which("clang++")
        if compiler is None:
            self.skipTest("Native C++ compiler unavailable")
        overlay.apply(self.root, "sense")
        source = (self.root / "main/audio/codecs/no_audio_codec.cc").read_text()
        base = (self.root / "main/audio/audio_codec.cc").read_text()
        header = (self.root / "main/audio/audio_codec.h").read_text()
        self.assertIn("static constexpr int kSenseTxScratchSamples = 32000;", header)
        self.assertIn("int32_t* sense_tx_scratch_ = nullptr;", header)
        self.assertIn("std::atomic<int> output_volume_{70};", header)
        writer = "int NoAudioCodec::Write(" + source.split(
            "int NoAudioCodec::Write(", 1
        )[1].split("int NoAudioCodec::Read(", 1)[0]
        lifecycle = "AudioCodec::AudioCodec()" + base.split(
            "AudioCodec::AudioCodec()", 1
        )[1].split("int AudioCodec::OutputData(", 1)[0]
        volume = "void AudioCodec::SetOutputVolume(" + base.split(
            "void AudioCodec::SetOutputVolume(", 1
        )[1].split("void AudioCodec::SetInputGain(", 1)[0]
        sense = (HEAD / "sense/sense_reference_codec.cc").read_text()
        sense_writer = "int SenseReferenceCodec::Write(" + sense.split(
            "int SenseReferenceCodec::Write(", 1
        )[1].split("void SenseReferenceCodec::ClearReference()", 1)[0]
        publish = "void SenseReferenceCodec::PublishAcceptedLocked(" + sense.split(
            "void SenseReferenceCodec::PublishAcceptedLocked(", 1
        )[1].split("bool SenseReferenceCodec::ReadReferenceLocked(", 1)[0]
        # Inject a deterministic volume update after wrapper entry but before
        # the real pinned conversion, or while I2S is consuming its scratch.
        writer = writer.replace(
            "std::lock_guard<std::mutex> lock(data_if_mutex_);",
            "std::lock_guard<std::mutex> lock(data_if_mutex_);"
            "\n    change_volume_before_conversion();",
            1,
        )
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            (temp / "writer.inc").write_text(writer)
            (temp / "lifecycle.inc").write_text(lifecycle)
            (temp / "volume.inc").write_text(volume)
            (temp / "sense_writer.inc").write_text(sense_writer)
            (temp / "publish.inc").write_text(publish)
            executable = temp / "sense_tx_scratch_test"
            subprocess.run(
                [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                 *native_cpp_sanitizer_flags(), "-I", str(temp),
                 "-I", str(HEAD / "sense"),
                 str(HEAD / "tests/sense_tx_scratch_test.cc"),
                 "-o", str(executable)],
                check=True, capture_output=True, text=True, env=native_cpp_env(),
                timeout=60,
            )
            result = subprocess.run(
                [str(executable)], check=True, capture_output=True, text=True,
                timeout=30,
            )
            self.assertIn("allocations during 1000 TX callbacks: 0", result.stdout)
            self.assertIn("PASS actual accepted PCM gain", result.stdout)
        overlay.remove(self.root)
        for path in ("main/audio/codecs/no_audio_codec.cc", "main/audio/audio_codec.cc",
                     "main/audio/audio_codec.h"):
            self.assertEqual((self.root / path).read_bytes(), self.original[path])

    def test_sense_reuses_upstream_i2s_writer_with_finite_stop_bound(self):
        overlay.apply(self.root, "sense")
        codec_path = "main/audio/codecs/no_audio_codec.cc"
        source = (self.root / codec_path).read_text()
        original = self.original[codec_path].decode()
        self.assertIn("portMAX_DELAY", original)
        self.assertIn("data_if_mutex_", original)
        self.assertIn("#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3", source)
        self.assertIn("kSenseTxChunkSamples", source)
        self.assertIn("kSenseI2sDeadlineUs", source)
        self.assertIn("sense_tx_deadline_us_.load(", source)
        self.assertIn("&chunk_written, wait_ms);", source)
        self.assertIn("size_t bytes_written = 0", source)
        self.assertIn("const int safe_volume = std::clamp(output_volume(), 0, 100);", source)
        self.assertIn("pow(double(safe_volume) / 100.0, 2) * 65536", source)
        # Only the opt-in Sense build changes gain. Upstream remains byte exact.
        self.assertNotIn("safe_volume", original)
        self.assertIn("if (err != ESP_OK)", source)
        self.assertIn("bytes_written = 0;", source)
        self.assertIn("chunk_written > chunk_bytes", source)
        self.assertIn("chunk_written % sizeof(int32_t) != 0", source)
        self.assertIn("return static_cast<int>(bytes_written / sizeof(int32_t))", source)
        self.assertIn("#else", source)
        self.assertIn("portMAX_DELAY", source)
        self.assertNotIn("pdMS_TO_TICKS(120)", original)
        service = (self.root / "main/audio/audio_service.cc").read_text()
        service_header = (self.root / "main/audio/audio_service.h").read_text()
        codec_header = (self.root / "main/audio/audio_codec.h").read_text()
        codec_base = (self.root / "main/audio/audio_codec.cc").read_text()
        protocol_header = (self.root / "main/protocols/protocol.h").read_text()
        protocol_source = (self.root / "main/protocols/protocol.cc").read_text()
        websocket_header = (
            self.root / "main/protocols/websocket_protocol.h"
        ).read_text()
        websocket_source = (
            self.root / "main/protocols/websocket_protocol.cc"
        ).read_text()
        self.assertIn("virtual int OutputData", codec_header)
        self.assertIn("return Write(data.data(), data.size());", codec_base)
        self.assertIn("on_playback_committed", service_header)
        output = service.split("void AudioService::AudioOutputTask()", 1)[1].split(
            "void AudioService::OpusCodecTask()", 1
        )[0]
        # The contiguous-prefix guard replaces the old short-write-only latch.
        self.assertIn("DeskPlaybackPrefix desk_robot_prefix;", output)
        self.assertIn("task.playback_id, task.media_position_ms,", output)
        self.assertIn("task.desk_frame_duration_ms,", output)
        self.assertIn("!task.pcm.empty() &&", output)
        self.assertIn(
            "transmitted_frames == static_cast<int>(task.pcm.size())", output
        )
        self.assertLess(
            output.index("codec_->OutputData(task.pcm)"),
            output.index("desk_robot_prefix.Accept("),
        )
        self.assertLess(
            output.index("desk_robot_prefix.Accept("),
            output.index("callbacks_.on_playback_committed("),
        )
        self.assertIn("SendI2sProgress", protocol_header)
        self.assertIn('"type\\":\\"desk_robot_i2s_progress', protocol_source)
        self.assertIn('"committed_ms\\":', protocol_source)
        self.assertNotIn('"played_ms\\":', protocol_source)
        self.assertIn("desk_playback_id_", websocket_header)
        self.assertIn(".playback_id = playback_id", websocket_source)
        self.assertIn(".media_position_ms = media_position_ms", websocket_source)
        self.assertIn('strcmp(type->valuestring, "tts") == 0', websocket_source)
        self.assertIn("constexpr int initial_decoder_rate = 24000;", service)
        self.assertIn("esp_ae_rate_cvt_open(&cfg, &output_resampler_)", service)
        # Scope the assertion to Sense's STARTUP converter. The upstream
        # decoder also closes output_resampler_ in Destroy and rate changes,
        # which must not mask a missing startup close.
        startup = service.split("constexpr int initial_decoder_rate = 24000;", 1)[1]
        startup = startup.split("esp_opus_enc_config_t opus_enc_cfg", 1)[0]
        self.assertIn("esp_ae_rate_cvt_close(output_resampler_)", startup)
        self.assertLess(
            startup.index("esp_ae_rate_cvt_close(output_resampler_)"),
            startup.index("esp_ae_rate_cvt_open(&cfg, &output_resampler_)"),
        )
        self.assertIn("output_resampler_ = nullptr;", startup)
        self.assertIn("Speaker resampler unavailable: discarding mismatched PCM", service)
        self.assertIn("decoded = !task.pcm.empty();", service)
        decoder = service.split("void AudioService::SetDecodeSampleRate(", 1)[1]
        decoder = decoder.split("void AudioService::PushTaskToEncodeQueue(", 1)[0]
        # Invalid formats cannot close the current decoder. Failed opens
        # retain its handle; successful opens swap under decoder_mutex_.
        self.assertIn("Rejecting unsupported Opus rate", decoder)
        self.assertIn("Rejecting unsupported Opus frame duration", decoder)
        self.assertIn("void* proposed_decoder = nullptr;", decoder)
        self.assertIn("void* previous_decoder = opus_decoder_;", decoder)
        self.assertLess(
            decoder.index("Rejecting unsupported Opus frame duration"),
            decoder.index("esp_opus_dec_open(&opus_dec_cfg"),
        )
        self.assertLess(
            decoder.index("esp_opus_dec_open(&opus_dec_cfg"),
            decoder.index("void* previous_decoder = opus_decoder_;"),
        )
        self.assertLess(
            decoder.index("if (proposed_decoder == nullptr)"),
            decoder.index("void* previous_decoder = opus_decoder_;"),
        )
        self.assertLess(
            decoder.index("void* previous_decoder = opus_decoder_;"),
            decoder.index("esp_opus_dec_close(previous_decoder)"),
        )
        app = (self.root / "main/application.cc").read_text()
        self.assertIn("urgent_flush", app)
        self.assertIn("audio_service_.ResetDecoder()", app)
        self.assertIn("GetAudioCodec()->EnableOutput(false)", app)
        # The original single Xiaozhi Opus owner discards buffered voice
        # packets before any further send when physical BOOT has muted PDM.
        header = (self.root / "main/application.h").read_text()
        self.assertIn("void SetSenseMicrophonePrivacyMuted(bool muted)", header)
        self.assertIn("std::atomic<bool> sense_microphone_privacy_muted_{false};", header)
        pending_send = app.split("if (bits & MAIN_EVENT_SEND_AUDIO)", 1)[1].split(
            "if (bits & MAIN_EVENT_WAKE_WORD_DETECTED)", 1
        )[0]
        self.assertIn("sense_microphone_privacy_muted_.load(", pending_send)
        self.assertIn("while (audio_service_.PopPacketFromSendQueue()) {}", pending_send)
        self.assertLess(
            pending_send.index("sense_microphone_privacy_muted_.load("),
            pending_send.index("protocol_->SendAudio("),
        )
        stop = app.split("void Application::HandleStopListeningEvent()", 1)[1].split(
            "void Application::HandleWakeWordDetectedEvent()", 1
        )[0]
        self.assertIn("sense_microphone_privacy_muted_.load(", stop)
        self.assertIn("protocol_->CloseAudioChannel();", stop)
        self.assertIn("audio_service_.ResetDecoder();", stop)
        self.assertIn("while (audio_service_.PopPacketFromSendQueue()) {}", stop)
        toggle = app.split("void Application::HandleToggleChatEvent()", 1)[1].split(
            "void Application::ContinueOpenAudioChannel(", 1
        )[0]
        self.assertIn("sense_microphone_privacy_muted_.load(", toggle)
        start = app.split("void Application::HandleStartListeningEvent()", 1)[1].split(
            "void Application::HandleStopListeningEvent()", 1
        )[0]
        self.assertIn("sense_microphone_privacy_muted_.load(", start)
        self.assertIn(
            "sense_microphone_privacy_muted_.load(",
            app.split("void Application::StartListeningAudio()", 1)[1].split(
                "void Application::ConfigureWakeWordForListening()", 1
            )[0],
        )
        # A pending network open must check again before enabling listening.
        network_open = app.split("void Application::ContinueOpenAudioChannel(", 1)[1].split(
            "void Application::HandleStartListeningEvent()", 1
        )[0]
        self.assertIn("BOOT privacy may have cancelled while OpenAudioChannel blocked",
                      network_open)
        self.assertIn("GetDeviceState() != kDeviceStateConnecting", network_open)
        self.assertIn("protocol_->CloseAudioChannel();", network_open)
        self.assertLess(network_open.index("protocol_->OpenAudioChannel()"),
                        network_open.index("BOOT privacy may have cancelled"))
        self.assertLess(network_open.index("BOOT privacy may have cancelled"),
                        network_open.rindex("SetListeningMode(mode);"))
        self.assertIn('SenseReferenceCodec', (
            self.root / overlay.BOARDS["sense"] / "desk_robot_sense.cc").read_text())
        # The source checkout remains exact and the patch is reversible.
        overlay.remove(self.root)
        self.assertEqual((self.root / codec_path).read_bytes(),
                         self.original[codec_path])

    def test_modular_variant_pins_camera_lock_and_independent_identity(self):
        overlay.apply(self.root, "modular")
        board = self.root / overlay.BOARDS["modular"]
        config = json.loads((board / "config.json").read_text())
        self.assertEqual(config["type"], "desk-robot-modular-s3")
        self.assertIn("CONFIG_SPIRAM_MODE_OCT=y", config["builds"][0]["sdkconfig_append"])
        self.assertIn("CONFIG_ESPTOOLPY_FLASHSIZE_16MB=y", config["builds"][0]["sdkconfig_append"])
        self.assertIn("CONFIG_SCCB_HARDWARE_I2C_PORT0=y", config["builds"][0]["sdkconfig_append"])
        self.assertIn("CONFIG_SCCB_HARDWARE_I2C_PORT1=n", config["builds"][0]["sdkconfig_append"])
        self.assertIn("CONFIG_SCCB_HARDWARE_I2C_DRIVER_NEW=y", config["builds"][0]["sdkconfig_append"])
        self.assertFalse((self.root / overlay.BOARD).exists())
        import re
        header = (board / "config.h").read_text()
        pins = dict(re.findall(r"#define (\w+) GPIO_NUM_(\d+)\b", header))
        self.assertEqual(len(pins.values()), len(set(pins.values())), "Peripheral GPIO collision")
        self.assertFalse({19, 20, 35, 36, 37, 43, 44, 48} & {int(pin) for pin in pins.values()})
        self.assertEqual((pins["DISPLAY_SDA_PIN"], pins["DISPLAY_SCL_PIN"]), ("38", "39"))
        self.assertEqual((pins["ROBOT_UART_TX"], pins["ROBOT_UART_RX"]), ("2", "1"))
        self.assertIn("uart_set_pin(kUart, ROBOT_UART_TX, ROBOT_UART_RX,", (board / "robot_bridge.cc").read_text())
        self.assertIn('#error "Modular head requires camera SCCB on I2C0', header)
        self.assertIn("#define DISPLAY_I2C_PORT I2C_NUM_1", header)
        self.assertIn("#define CAMERA_SCCB_I2C_PORT I2C_NUM_0", header)
        source = (board / "desk_robot_modular_s3.cc").read_text()
        self.assertEqual(source.count("DECLARE_BOARD("), 1)
        self.assertIn("new Esp32Camera(config)", source)
        self.assertIn("new OledDisplay(", source)
        self.assertIn("NoAudioCodecSimplex", source)
        self.assertLess(source.index("WifiBoard::StartNetwork();"), source.index("robot_bridge.Start();"))
        camera = (self.root / "main/boards/common/esp32_camera.cc").read_text()
        self.assertIn("Esp32Camera::SnapshotJpeg()", camera)
        self.assertEqual(camera.count("camera_lock(AccessMutex())"), 6)
        mcp = (self.root / "main/mcp_server.cc").read_text()
        self.assertLess(mcp.index("camera_lock(camera->AccessMutex())"), mcp.index("camera->Capture()"))
        with self.assertRaisesRegex(ValueError, "different board"):
            overlay.apply(self.root, "cores3")
        overlay.apply(self.root, "modular")
        overlay.remove(self.root)
        for name, data in self.original.items():
            self.assertEqual((self.root / name).read_bytes(), data)
        self.assertFalse(board.exists())

    def test_modular_drift_and_bad_camera_anchor_are_not_overwritten(self):
        path = self.root / "main/boards/common/esp32_camera.cc"
        original = path.read_text()
        path.write_text(original.replace("bool Esp32Camera::Capture() {", "bool Esp32Camera::Capture() /* changed */ {"))
        with self.assertRaisesRegex(ValueError, "anchor"):
            overlay.apply(self.root, "modular")
        self.assertFalse((self.root / overlay.MARKER).exists())
        path.write_text(original)
        overlay.apply(self.root, "modular")
        path.write_text(path.read_text() + "\n// local change\n")
        with self.assertRaisesRegex(ValueError, "drift"):
            overlay.apply(self.root, "modular")
        with self.assertRaisesRegex(ValueError, "changed"):
            overlay.remove(self.root)
        self.assertIn("local change", path.read_text())

if __name__ == "__main__":
    unittest.main()
