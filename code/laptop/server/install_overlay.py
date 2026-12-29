#!/usr/bin/env python3
"""Create an isolated pinned Xiaozhi server build and add the small speech/tool adapter."""

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path

PIN = "d9c2e8c5d92627b670dec57d72a07a4226a410a3"
HERE = Path(__file__).resolve().parent


def once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"Upstream anchor changed: {old[:60]}")
    return source.replace(old, new, 1)


def patch_plugin_executor(source: str) -> str:
    """Backport upstream's dedicated worker pool without upgrading custom hooks.

    Sync Xiaozhi plugin functions must not monopolize the live audio/VAD
    event loop. Async plugins still run as coroutines on that loop.
    Derived from upstream xinnan-tech/xiaozhi-esp32-server (MIT).
    """
    source = once(
        source, "import asyncio\n",
        "import asyncio\nimport functools\nimport threading\n"
        "from concurrent.futures import ThreadPoolExecutor\n",
    )
    source = once(
        source, "\n\nclass ServerPluginExecutor(ToolExecutor):",
        '\n\n_PLUGIN_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="plugin")'
        '\n_PLUGIN_SLOTS = threading.BoundedSemaphore(8)'
        "\n\nclass ServerPluginExecutor(ToolExecutor):",
    )
    old = (
        "            # 根据工具类型决定如何调用\n"
        '            if hasattr(func_item, "type"):\n'
        "                func_type = func_item.type\n"
        "                if func_type.code in [4, 5]:  # SYSTEM_CTL, IOT_CTL (需要conn参数)\n"
        "                    result = func_item.func(conn, **arguments)\n"
        "                elif func_type.code == 2:  # WAIT\n"
        "                    result = func_item.func(**arguments)\n"
        "                elif func_type.code == 3:  # CHANGE_SYS_PROMPT\n"
        "                    result = func_item.func(conn, **arguments)\n"
        "                else:\n"
        "                    result = func_item.func(**arguments)\n"
        "            else:\n"
        "                # 默认不传conn参数\n"
        "                result = func_item.func(**arguments)\n"
        "\n"
        "            # 兼容 async def 工具函数\n"
        "            if asyncio.iscoroutine(result):\n"
        "                result = await result"
    )
    new = (
        '            func_type = getattr(func_item, "type", None)\n'
        "            if func_type is not None and func_type.code in [3, 4, 5]:\n"
        "                call = functools.partial(func_item.func, conn, **arguments)\n"
        "            else:\n"
        "                call = functools.partial(func_item.func, **arguments)\n"
        "\n"
        "            if asyncio.iscoroutinefunction(func_item.func):\n"
        "                result = await call()\n"
        "            else:\n"
        "                # Strictly bound native work, even if asyncio cancels the awaiter.\n"
        "                if not _PLUGIN_SLOTS.acquire(blocking=False):\n"
        '                    raise RuntimeError("Synchronous plugin capacity exhausted")\n'
        "                try:\n"
        "                    native = _PLUGIN_POOL.submit(call)\n"
        "                except (RuntimeError, OSError):\n"
        "                    _PLUGIN_SLOTS.release()\n"
        "                    raise\n"
        "                def finished(completed):\n"
        "                    try:\n"
        "                        if not completed.cancelled():\n"
        "                            completed.exception()\n"
        "                    finally:\n"
        "                        _PLUGIN_SLOTS.release()\n"
        "                native.add_done_callback(finished)\n"
        "                result = await asyncio.wrap_future(native)\n"
        "                if asyncio.iscoroutine(result):\n"
        "                    result = await result"
    )
    return once(source, old, new)


def patch_unified_tool_handler(source: str) -> str:
    """Backport the pinned multi-tool ActionResponse result contract.

    The upstream _combine_responses reads response.content, but its actual
    ActionResponse defines result, response and action only. Preserve data
    from each valid tool call while dropping silent cancelled tool results.
    Do not change upstream tool actions or replay old audio.
    """
    old = (
        "            if response.content:\n"
        "                contents.append(response.content)\n"
    )
    new = (
        "            # The pinned ActionResponse has .result, not .content.\n"
        "            # Action.NONE with no payload must remain truly silent.\n"
        "            value = getattr(response, 'result', None)\n"
        "            if response.action != Action.NONE and value is not None:\n"
        "                contents.append(value if isinstance(value, str)\n"
        "                                else json.dumps(value, ensure_ascii=False, default=str))\n"
    )
    return once(source, old, new)


def patch_intent_speech_guard(source: str) -> str:
    """Fence late pinned intent/tool results to the original desk-robot VAD turn.

    The upstream process_function_call worker may outlive a later human speech
    event. The existing tool HTTP generation guard alone cannot fence the
    intent model's replyResult or the final synchronous speak_txt enqueue.
    Only registered desk robot heads are changed.
    """
    source = once(
        source,
        'async def handle_user_intent(conn: "ConnectionHandler", text):\n',
        'async def handle_user_intent(conn: "ConnectionHandler", text):\n'
        '    import desk_robot_bridge as _desk_turn\n'
        '    _desk_device = getattr(conn, "device_id", None)\n'
        '    _desk_registered = _desk_turn.robot_for_device(_desk_device) is not None\n'
        '    _desk_generation = (\n'
        '        _desk_turn.voice_turn_generation.get(_desk_device, 0)\n'
        '        if _desk_registered else None\n'
        '    )\n',
    )
    source = once(
        source,
        '    if conn.intent_type == "function_call":\n',
        '    def current_utterance():\n'
        '        return not _desk_registered or (\n'
        '            _desk_turn.connections.get(_desk_device) is conn\n'
        '            and _desk_turn.voice_turn_generation.get(_desk_device, 0)\n'
        '                == _desk_generation\n'
        '        )\n'
        '    if _desk_registered:\n'
        '        await _desk_turn.inject_live_context_into_legacy_llm(conn)\n'
        '        if not current_utterance():\n'
        '            return True\n'
        '    if conn.intent_type == "function_call":\n',
    )
    classify = '    intent_result = await analyze_intent_with_llm(conn, text)\n'
    source = once(
        source, classify,
        classify + '    if not current_utterance():\n'
        '        return True\n',
    )
    source = once(
        source, "    return await process_intent_result(conn, intent_result, text)\n",
        "    return await process_intent_result(\n"
        "        conn, intent_result, text, expected_generation=_desk_generation\n"
        "    )\n",
    )
    source = once(
        source,
        'async def process_intent_result(\n'
        '    conn: "ConnectionHandler", intent_result, original_text\n'
        '):\n'
        '    """处理意图识别结果"""\n',
        'async def process_intent_result(\n'
        '    conn: "ConnectionHandler", intent_result, original_text,\n'
        '    expected_generation=None,\n'
        '):\n'
        '    """处理意图识别结果"""\n'
        '    import desk_robot_bridge as _desk_turn\n'
        '    def current_utterance():\n'
        '        return expected_generation is None or (\n'
        '            _desk_turn.connections.get(conn.device_id) is conn\n'
        '            and _desk_turn.voice_turn_generation.get(conn.device_id, 0)\n'
        '                == expected_generation\n'
        '        )\n'
        '    if not current_utterance():\n'
        '        return True  # A newer human turn already owns audio.\n',
    )
    source = once(
        source,
        '                def process_context_result():\n'
        '                    conn.dialogue.put(Message(role="user", content=original_text))',
        '                def process_context_result():\n'
        '                    if not current_utterance():\n'
        '                        return\n'
        '                    conn.dialogue.put(Message(role="user", content=original_text))',
    )
    source = once(
        source,
        '                    if response:\n'
        '                        speak_txt(conn, response)\n',
        '                    if response and current_utterance():\n'
        '                        speak_txt(conn, response)\n',
    )
    source = once(
        source,
        '            def process_function_call():\n'
        '                conn.dialogue.put(Message(role="user", content=original_text))',
        '            def process_function_call():\n'
        '                if not current_utterance():\n'
        '                    return\n'
        '                if expected_generation is None:\n'
        '                    conn.dialogue.put(Message(role="user", content=original_text))',
    )
    source = once(
        source,
        '                # 上报工具调用结果\n'
        '                if result:\n',
        '                # The new voice owner must not receive an old tool result,\n'
        '                # TTS or dialogue history even if replyResult is still busy.\n'
        '                if not current_utterance():\n'
        '                    return\n'
        '                if expected_generation is not None:\n'
        '                    conn.dialogue.put(Message(role="user", content=original_text))\n'
        '                # 上报工具调用结果\n'
        '                if result:\n',
    )
    source = once(
        source,
        '                        speak_txt(conn, llm_result)\n',
        '                        if current_utterance():\n'
        '                            speak_txt(conn, llm_result)\n',
    )
    # STT delivery can suspend while a newer human turn sets client_abort.
    for spaces in (12, 16):
        indent = " " * spaces
        stt = indent + "await send_stt_message(conn, original_text)\n"
        reset = indent + "conn.client_abort = False\n"
        source = once(
            source, "\n" + stt + reset,
            "\n" + stt + indent + "if not current_utterance():\n"
            + indent + "    return True\n" + reset,
        )
    # The thread's check cannot authorize an event-loop coroutine that
    # starts after a different human turn or a replacement head connects.
    source = once(
        source,
        '            def process_function_call():\n',
        '            async def dispatch_current_tool():\n'
        '                if not current_utterance():\n'
        '                    return None\n'
        '                return await conn.func_handler.handle_llm_function_call(\n'
        '                    conn, function_call_data\n'
        '                )\n\n'
        '            def process_function_call():\n',
    )
    source = once(
        source,
        '                        conn.func_handler.handle_llm_function_call(\n'
        '                            conn, function_call_data\n'
        '                        ),\n',
        '                        dispatch_current_tool(),\n',
    )
    # Synchronous result branches have no await once the turn is checked;
    # only the possibly slow nested replyResult requires a second fence.
    return source


def overlay_sources() -> dict[str, str]:
    """Ship extracted flat modules while preserving the plugin's discovery path."""
    overlay = HERE / "overlay"
    names = {
        "desk_robot_bridge.py",
        "desk_robot_json_strict.py",
        "desk_robot_native_omni.py",
        "desk_robot_omni_audio.py",
        "desk_robot_omni_http_protocol.py",
        "desk_robot_tools.py",
        "desk_robot_voice_intents.py",
    }
    for path in overlay.rglob("*.py"):
        if (
            path.parent != overlay
            or not path.name.startswith("desk_robot_")
            or path.name in {
                "desk_robot_omni_wire.py", "desk_robot_brain_arbiter.py",
                "desk_robot_spoken_requests.py",
            }
        ):
            raise ValueError(f"Unexpected server overlay module: {path.relative_to(overlay)}")
        names.add(path.name)
    return {
        (f"plugins_func/functions/{name}" if name == "desk_robot_tools.py" else name):
        (overlay / name).read_text(encoding="utf-8")
        for name in sorted(names)
    }


def files(root):
    changes = {}
    path = "core/connection.py"
    source = (root / path).read_text(encoding="utf-8")
    source = once(
        source,
        "            self.websocket = ws",
        "            self.websocket = ws\n            import desk_robot_bridge\n            await desk_robot_bridge.register_reconnecting(self)",
    )
    source = once(
        source,
        '        """消息路由"""',
        '        """消息路由"""\n        import desk_robot_bridge\n        if desk_robot_bridge.suppress_message(self, message):\n            return',
    )
    source = once(
        source,
        "            tts = initialize_tts(self.config)",
        "            import desk_robot_bridge\n"
        "            tts = initialize_tts(desk_robot_bridge.native_tts_config(self))",
    )
    # A mapped fleet head must never inherit upstream's unassigned default
    # voice, even when binding is pending or provider initialization returns None.
    source = once(
        source,
        "        if tts is None:\n"
        "            tts = DefaultTTS(self.config, delete_audio_file=True)",
        "        if tts is None:\n"
        "            import desk_robot_bridge\n"
        "            if desk_robot_bridge.robot_for_device(self.device_id) is not None:\n"
        '                raise RuntimeError("Fleet native TTS cannot fall back to DefaultTTS")\n'
        "            tts = DefaultTTS(self.config, delete_audio_file=True)",
    )
    # Ollama supplies (text, tool_calls) tuples, including the literal word "content".
    source = once(
        source,
        '                    if "content" in response:\n',
        '                    if isinstance(response, dict) and "content" in response:\n',
    )
    for method in ("response", "response_with_functions"):
        call = f"                llm_responses = self.llm.{method}(\n                    self.session_id,\n"
        source = once(
            source,
            call + "                    self.dialogue.get_llm_dialogue_with_memory(",
            "                import desk_robot_bridge\n" + call
            + "                    desk_robot_bridge.legacy_model_messages(self,",
        )
    changes[path] = source
    path = "core/api/vision_handler.py"
    source = (root / path).read_text(encoding="utf-8")
    source = once(
        source,
        '            select_vllm_module = current_config["selected_module"].get("VLLM")\n'
        '            if not select_vllm_module:\n'
        '                raise ValueError("您还未设置默认的视觉分析模块")',
        '            import desk_robot_bridge\n'
        '            select_vllm_module = desk_robot_bridge.select_vllm_module(current_config)\n'
        '            if not select_vllm_module:\n'
        '                raise ValueError("您还未设置默认的视觉分析模块")',
    )
    changes[path] = source
    path = "core/websocket_server.py"
    source = (root / path).read_text(encoding="utf-8")
    source = once(
        source,
        "        finally:\n            # 强制关闭连接",
        "        finally:\n            import desk_robot_bridge\n            desk_robot_bridge.unregister(handler)\n            # 强制关闭连接",
    )
    changes[path] = source
    path = "core/handle/receiveAudioHandle.py"
    source = (root / path).read_text(encoding="utf-8")
    source = once(
        source,
        "    # 服务端AEC功能需要实时触发打断",
        "    import desk_robot_bridge\n"
        "    try:\n"
        "        await desk_robot_bridge.interrupt_for_user_voice(conn, have_voice)\n"
        "        await desk_robot_bridge.interrupt_for_normal_voice(conn, have_voice)\n"
        "    except Exception as stop_error:\n"
        "        # Failed device STOP must not discard a real human microphone frame.\n"
        "        # Head generation remains aborted; never claim physical silence.\n"
        "        import logging\n"
        "        logging.getLogger('desk_robot_bridge').warning(\n"
        "            'Xiaozhi speaker STOP unconfirmed; preserving human PCM: %s',\n"
        "            type(stop_error).__name__,\n"
        "        )\n"
        "    desk_robot_bridge.observe_idle_human_voice(conn, have_voice, pcm_frame)\n"
        "    import desk_robot_native_omni\n"
        "    if desk_robot_native_omni.route_audio(conn, pcm_frame, have_voice):\n"
        "        return\n"
        "    # 服务端AEC功能需要实时触发打断",
    )
    source = once(
        source,
        'async def startToChat(conn: "ConnectionHandler", text):',
        'async def startToChat(conn: "ConnectionHandler", text):\n'
        '    import desk_robot_bridge\n'
        '    if (desk_robot_bridge.muted(conn.device_id)\n'
        '            and not desk_robot_bridge.was_interrupted_by_human(conn.device_id)):\n'
        '        return\n'
        '    _desk_device = conn.device_id\n'
        '    _desk_generation = (\n'
        '        desk_robot_bridge.voice_turn_generation.get(_desk_device, 0)\n'
        '        if desk_robot_bridge.robot_for_device(_desk_device) is not None else None\n'
        '    )\n'
        '    def current_utterance():\n'
        '        return _desk_generation is None or (\n'
        '            desk_robot_bridge.connections.get(_desk_device) is conn\n'
        '            and desk_robot_bridge.voice_turn_generation.get(_desk_device, 0)\n'
        '                == _desk_generation\n'
        '        )\n',
    )
    intent = '    intent_handled = await handle_user_intent(conn, actual_text)\n'
    source = once(
        source, intent + '\n    if intent_handled:\n',
        '    if not current_utterance():\n'
        '        return\n'
        + intent + '    if intent_handled or not current_utterance():\n',
    )
    stt = '    await send_stt_message(conn, actual_text)\n'
    source = once(
        source, stt,
        stt + '    if not current_utterance():\n'
        '        return\n',
    )
    source = once(
        source, '    conn.executor.submit(conn.chat, actual_text)\n',
        '    if _desk_generation is None:\n'
        '        conn.executor.submit(conn.chat, actual_text)\n'
        '        return\n'
        '    _desk_robot = desk_robot_bridge.robot_for_device(_desk_device)\n'
        '    _desk_unified_ready = getattr(\n'
        '        desk_robot_bridge, "unified_turn_configured", None,\n'
        '    )\n'
        '    if (\n'
        '        _desk_robot is not None\n'
        '        and callable(_desk_unified_ready)\n'
        '        and _desk_unified_ready()\n'
        '    ):\n'
        '        if current_utterance():\n'
        '            await desk_robot_bridge.forward_unified_turn(\n'
        '                _desk_robot,\n'
        '                actual_text,\n'
        '                device_id=_desk_device,\n'
        '                voice_turn_generation=_desk_generation,\n'
        '                current_check=current_utterance,\n'
        '            )\n'
        '        return\n'
        '    def chat_current():\n'
        '        if current_utterance():\n'
        '            return conn.chat(actual_text)\n'
        '    conn.executor.submit(chat_current)\n',
    )
    changes[path] = source
    path = "app.py"
    source = (root / path).read_text(encoding="utf-8")
    source = once(
        source,
        "    ws_server = WebSocketServer(config)",
        "    import desk_robot_bridge\n    robot_speech_runner = await desk_robot_bridge.start()\n"
        "    ws_server = WebSocketServer(config)\n"
        "    ws_server._desk_voice_characters = globals().pop('_desk_voice_characters', {})",
    )
    source = once(
        source,
        "        # 停止全局GC管理器",
        "        await robot_speech_runner.cleanup()\n        # 停止全局GC管理器",
    )
    changes[path] = source
    changes.update(overlay_sources())
    # Reuse the same vLLM Omni protocol from the Mac package.
    changes["desk_robot_omni_wire.py"] = (
        HERE.parent / "src/desk_robot/realtime_omni_protocol.py"
    ).read_text(encoding="utf-8")
    changes["desk_robot_spoken_requests.py"] = once(
        (HERE.parent / "src/desk_robot/spoken_requests.py").read_text(encoding="utf-8"),
        "from .realtime_omni_protocol import ",
        "from desk_robot_omni_wire import ",
    )
    changes["desk_robot_brain_arbiter.py"] = once(
        (HERE.parent / "src/desk_robot/brain_arbiter.py").read_text(encoding="utf-8"),
        "from .json_strict import is_finite_number\n"
        "from .json_strict import is_nonnegative_finite_number as _valid_stamp",
        "from desk_robot_json_strict import is_finite_number\n"
        "from desk_robot_json_strict import is_nonnegative_finite_number as _valid_stamp",
    )
    # A transient failure must not block other sockets or voice turns.
    path = "core/providers/asr/fun_local.py"
    changes[path] = once(
        (root / path).read_text(encoding="utf-8"),
        "                time.sleep(RETRY_DELAY)\n",
        "                await asyncio.sleep(RETRY_DELAY)\n",
    )
    path = "core/providers/tools/server_plugins/plugin_executor.py"
    changes[path] = patch_plugin_executor((root / path).read_text(encoding="utf-8"))
    path = "core/providers/tools/unified_tool_handler.py"
    changes[path] = patch_unified_tool_handler((root / path).read_text(encoding="utf-8"))
    path = "core/handle/intentHandler.py"
    changes[path] = patch_intent_speech_guard((root / path).read_text(encoding="utf-8"))
    # Verify syntax before modifying any build source.
    for name, source in changes.items():
        compile(source, name, "exec")
    return changes


def checked_path(root: Path, name: str) -> Path:
    """Never follow a link or accept a path outside the managed build."""
    relative = Path(name)
    if relative.is_absolute() or not relative.parts or ".." in relative.parts:
        raise ValueError(f"Invalid managed overlay path: {name}")
    path = root
    if path.is_symlink():
        raise ValueError(f"Symbolic link in managed overlay path: {path}")
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            raise ValueError(f"Symbolic link in managed overlay path: {path}")
    if path.is_file() and path.stat().st_nlink != 1:
        raise ValueError(f"Hard link in managed overlay path: {path}")
    return path


def _has_hidden_git_worktree_flags(repo: Path) -> bool:
    tracked = subprocess.check_output(["git", "ls-files", "-v"], cwd=repo, text=True)
    return any(
        line and (line[0].islower() or line[0] == "S")
        for line in tracked.splitlines()
    )


def verify_upstream(upstream: Path) -> None:
    pin = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=upstream, text=True).strip()
    if pin != PIN:
        raise ValueError("Use the pinned server source from upstream-lock.json")
    if (
        subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=no"], cwd=upstream, text=True,
        ).strip()
        or _has_hidden_git_worktree_flags(upstream)
    ):
        raise ValueError("Preserve upstream source changes before installing")


def _require_managed_worktree(
    output: Path, overlay_names: Iterable[str], *, dirty_message: str,
) -> None:
    tracked = subprocess.check_output(
        ["git", "diff", "--name-only", "-z", "HEAD", "--"], cwd=output,
    )
    allowed = {f"main/xiaozhi-server/{name}".encode() for name in overlay_names}
    if set(tracked.split(b"\0")) - allowed - {b""}:
        raise ValueError(dirty_message)
    if _has_hidden_git_worktree_flags(output):
        raise ValueError(
            "Cannot verify installed server build with hidden Git worktree flags; "
            "use a clean build copy"
        )


def verify_installed_overlay(upstream: Path, output: Path) -> None:
    """Require the current pinned overlay before opening authenticated sockets."""
    try:
        verify_upstream(upstream)
        marker = checked_path(output, ".desk-robot-server-overlay.json")
        root = checked_path(output, "main/xiaozhi-server")
        current = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=output, text=True,
        ).strip()
        if current != PIN or not marker.is_file():
            raise ValueError("Launch requires the pinned managed server build")
        changes = files(upstream / "main/xiaozhi-server")
        expected = {
            name: hashlib.sha256(source.encode()).hexdigest()
            for name, source in changes.items()
        }
        if json.loads(marker.read_text()) != expected:
            raise ValueError("Server overlay is stale or incomplete; reinstall before launch")
        for name, digest in expected.items():
            path = checked_path(root, name)
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Server overlay file differs before launch: {name}")
        _require_managed_worktree(
            output, changes,
            dirty_message="Unmanaged tracked changes in server build; preserve before launch",
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError("Cannot verify installed pinned server build") from exc


def _check_ancestor_dirs(
    path: Path,
    stop_at: Path,
    label: str,
    *,
    reject_symlinks: bool = True,
) -> None:
    """Reject any blocking non-directory (and optionally symlink) ancestor."""
    cur = path.parent
    while cur != stop_at and cur != cur.parent:
        if (reject_symlinks and cur.is_symlink()) or (
            cur.exists() and not cur.is_dir()
        ):
            raise ValueError(f"Preserve conflicting overlay ancestor before refresh: {label}")
        cur = cur.parent


def _preflight_overlay_targets(
    upstream: Path,
    output: Path,
    root: Path,
    marker: Path,
    destinations: dict[str, Path],
    manifest: dict[str, object],
) -> None:
    """Validate every target path and existing ancestor before any overlay write."""
    if output.is_symlink() or (output.exists() and not output.is_dir()):
        raise ValueError("Existing output is not a valid directory")
    if marker.is_symlink() or (marker.exists() and not marker.is_file()):
        raise ValueError("Invalid managed overlay manifest")
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        raise ValueError("Existing server root is not a valid directory")
    for name, path in destinations.items():
        _check_ancestor_dirs(path, output, name)
        if path.is_symlink() or (path.exists() and path.is_dir()):
            raise ValueError(f"Preserve conflicting overlay destination before refresh: {name}")
        if name in manifest or not path.exists():
            continue
        # A newly managed path can replace only pristine pinned upstream data.
        # Missing manifest entries must not authorize overwriting local edits.
        try:
            original = subprocess.check_output(
                ["git", "show", f"HEAD:main/xiaozhi-server/{name}"],
                cwd=upstream, stderr=subprocess.DEVNULL,
            )
        except subprocess.CalledProcessError as exc:
            raise ValueError(f"Preserve unmanaged overlay file before refresh: {name}") from exc
        if not path.is_file() or path.read_bytes() != original:
            raise ValueError(f"Preserve unmanaged overlay file before refresh: {name}")


def _publish_overlay(output: Path, writes: dict[Path, str]) -> None:
    """Stage the preflighted files together; replace the manifest last."""
    stage = Path(tempfile.mkdtemp(dir=output, prefix=".desk-robot-refresh-"))
    prepared = []
    published = []
    recovery_needed = False
    try:
        for path, source in writes.items():
            relative = path.relative_to(output)
            staged = stage / "new" / relative
            staged.parent.mkdir(parents=True, exist_ok=True)
            staged.write_text(source, encoding="utf-8")
            backup = None
            if path.exists():
                backup = stage / "old" / relative
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, backup)
                shutil.copymode(path, staged)
            prepared.append((staged, path, backup))
        for staged, path, backup in prepared:
            path.parent.mkdir(parents=True, exist_ok=True)
            staged.replace(path)
            published.append((path, backup))
    except OSError as error:
        for path, backup in reversed(published):
            try:
                current = checked_path(output, str(path.relative_to(output)))
                if not current.is_file() or current.read_bytes() != writes[path].encode():
                    raise ValueError("File changed after publication")
                if backup is None:
                    path.unlink()
                else:
                    backup.replace(path)
            except (OSError, ValueError) as failure:
                recovery_needed = True
                error.add_note(f"Could not restore {path}; retained {stage}: {failure}")
        raise
    finally:
        if not recovery_needed:
            shutil.rmtree(stage, ignore_errors=True)


def install(upstream: Path, output: Path):
    verify_upstream(upstream)
    changes = files(upstream / "main/xiaozhi-server")
    if output.is_symlink() or (output.exists() and not output.is_dir()):
        raise ValueError("Existing output is not a valid directory")
    _check_ancestor_dirs(
        output,
        Path(output.anchor) if output.anchor else Path("."),
        output.name,
        reject_symlinks=False,
    )
    marker = checked_path(output, ".desk-robot-server-overlay.json")
    root = checked_path(output, "main/xiaozhi-server")
    manifest: dict[str, object] = {}
    created_output = False
    if output.exists():
        if marker.is_symlink() or not marker.is_file():
            raise ValueError("Existing output is not this pinned managed build")
        if root.is_symlink() or not root.is_dir():
            raise ValueError("Existing output is not this pinned managed build")
        current = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=output, text=True,
        ).strip()
        if current != PIN:
            raise ValueError("Existing output is not this pinned managed build")
        manifest = json.loads(marker.read_text())
        if not isinstance(manifest, dict) or not manifest:
            raise ValueError("Invalid managed overlay manifest")
        for name, checksum in manifest.items():
            path = checked_path(root, name)
            if (
                path.is_symlink()
                or not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest() != checksum
            ):
                raise ValueError(f"Preserve changed overlaid file before refresh: {name}")
        _require_managed_worktree(
            output, changes,
            dirty_message=(
                "Unmanaged tracked changes in server build; preserve them and use a clean build copy"
            ),
        )
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        created_output = True
        try:
            subprocess.run(
                ["git", "clone", "--no-hardlinks", str(upstream.resolve()), str(output.resolve())],
                check=True,
            )
            subprocess.run(["git", "checkout", "--detach", PIN], cwd=output, check=True)
        except Exception:
            if created_output and output.exists():
                shutil.rmtree(output, ignore_errors=True)
            raise
    try:
        # Validate every destination and ancestor before changing any managed file,
        # including new paths absent from an older manifest.
        root = checked_path(output, "main/xiaozhi-server")
        destinations = {name: checked_path(root, name) for name in changes}
        _preflight_overlay_targets(upstream, output, root, marker, destinations, manifest)
        updated = {
            name: hashlib.sha256(source.encode()).hexdigest() for name, source in changes.items()
        }
        writes = {
            destinations[name]: source for name, source in changes.items()
            if manifest.get(name) != updated[name]
        }
        writes[marker] = json.dumps(updated, indent=2) + "\n"
        _publish_overlay(output, writes)
    except Exception:
        if created_output and output.exists():
            shutil.rmtree(output, ignore_errors=True)
        raise
    print(f"Installed server adapter in {root}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    install(args.upstream, args.output)
