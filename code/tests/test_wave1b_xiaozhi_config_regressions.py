"""Wave 1B regressions for local Xiaozhi VLLM, per-pet identity, and English TTS."""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import json
import sys
import types
from collections.abc import Mapping
from copy import deepcopy
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ROOT = REPO_ROOT / "code"
UPSTREAM = ROOT / "upstream/xiaozhi-esp32-server/main/xiaozhi-server"


def _load_module(monkeypatch, name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


def _load_bridge(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "laptop/src"))
    monkeypatch.syspath_prepend(str(ROOT / "laptop/server/overlay"))
    _load_module(
        monkeypatch,
        "desk_robot_omni_wire",
        ROOT / "laptop/src/desk_robot/realtime_omni_protocol.py",
    )
    bridge = _load_module(
        monkeypatch,
        "desk_robot_bridge_w1b4",
        ROOT / "laptop/server/overlay/desk_robot_bridge.py",
    )
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", bridge)
    return bridge


def _merge_configs_fn():
    src = (UPSTREAM / "config/config_loader.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn_node = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "merge_configs"
    )
    ns = {"Mapping": Mapping}
    exec(
        compile(ast.Module(body=[fn_node], type_ignores=[]), "config_loader_merge.py", "exec"),
        ns,
    )
    return ns["merge_configs"]


def _load_overlaid_vision_handler(monkeypatch, overlay, create_instance_fn):
    vision_src = overlay.files(UPSTREAM)["core/api/vision_handler.py"]
    fake_logger = SimpleNamespace(
        bind=lambda **kw: SimpleNamespace(debug=lambda *a: None, error=lambda *a: None)
    )

    class _BaseHandler:
        def __init__(self, cfg):
            self.config = cfg
            self.logger = fake_logger

        def _add_cors_headers(self, resp):
            return None

    modules = {
        "config": types.ModuleType("config"),
        "config.logger": SimpleNamespace(setup_logging=lambda *a, **kw: fake_logger),
        "config.config_loader": SimpleNamespace(get_private_config_from_api=None),
        "core": types.ModuleType("core"),
        "core.api": types.ModuleType("core.api"),
        "core.api.base_handler": SimpleNamespace(BaseHandler=_BaseHandler),
        "core.utils": types.ModuleType("core.utils"),
        "core.utils.util": SimpleNamespace(
            get_vision_url=lambda cfg: "http://127.0.0.1:8003/mcp/vision/explain",
            is_valid_image_file=lambda data: data.startswith(b"\xff\xd8"),
        ),
        "core.utils.vllm": SimpleNamespace(create_instance=create_instance_fn),
        "core.utils.auth": SimpleNamespace(
            AuthToken=type("AuthToken", (), {
                "__init__": lambda self, key: None,
                "verify_token": lambda self, tok: (True, "mac-01"),
            })
        ),
        "plugins_func": types.ModuleType("plugins_func"),
        "plugins_func.register": SimpleNamespace(
            Action=SimpleNamespace(RESPONSE=SimpleNamespace(name="RESPONSE"))
        ),
    }
    for name, mod in modules.items():
        monkeypatch.setitem(sys.modules, name, mod)
    ns = {}
    exec(compile(vision_src, "overlaid_vision_handler.py", "exec"), ns)
    return ns["VisionHandler"]


class _MultipartField:
    def __init__(self, payload: bytes):
        self._payload = payload

    async def text(self) -> str:
        return self._payload.decode("utf-8")

    async def read(self) -> bytes:
        return self._payload


class _MultipartReader:
    def __init__(self, question: str, image: bytes):
        self._items = iter(
            [_MultipartField(question.encode("utf-8")), _MultipartField(image)]
        )

    async def next(self):
        return next(self._items, None)


def _vision_request(question: str = "What is on the desk?"):
    return SimpleNamespace(
        headers={
            "Authorization": "Bearer valid-token",
            "Device-Id": "mac-01",
            "Client-Id": "client-01",
        },
        multipart=lambda: asyncio.sleep(
            0, result=_MultipartReader(question, b"\xff\xd8\xff\xd9")
        ),
    )


@pytest.mark.asyncio
async def test_1250_local_vllm_blocks_cloud_fallback_and_runs_loopback(monkeypatch):
    _load_bridge(monkeypatch)
    overlay = _load_module(monkeypatch, "overlay_1250", ROOT / "laptop/server/install_overlay.py")
    merge_configs = _merge_configs_fn()
    defaults = yaml.safe_load((UPSTREAM / "config.yaml").read_text(encoding="utf-8"))
    template_path = ROOT / "config/xiaozhi.local.example.yaml"
    template = yaml.safe_load(template_path.read_text(encoding="utf-8"))

    # Shipped template explicitly clears selected_module.VLLM across upstream merge.
    merged_shipped = merge_configs(defaults, template)
    assert merged_shipped["selected_module"]["VLLM"] is None

    # Legacy profile omitting selected_module.VLLM inherits ChatGLMVLLM after merge;
    # overlaid VisionHandler must block it without invoking the provider SDK.
    legacy_local = yaml.safe_load(template_path.read_text(encoding="utf-8"))
    del legacy_local["selected_module"]["VLLM"]
    merged_legacy = merge_configs(defaults, legacy_local)
    assert merged_legacy["selected_module"]["VLLM"] == "ChatGLMVLLM"

    calls = []

    def fake_create_instance(vllm_type, cfg):
        calls.append((vllm_type, cfg.get("url") or cfg.get("base_url"), cfg.get("model_name")))
        return SimpleNamespace(response=lambda q, img: f"local saw: {q}")

    VisionHandler = _load_overlaid_vision_handler(monkeypatch, overlay, fake_create_instance)

    for cfg in (merged_legacy, merged_shipped):
        resp = await VisionHandler(cfg).handle_post(_vision_request())
        assert json.loads(resp.text)["success"] is False
        assert calls == []

    # Explicit loopback provider succeeds locally; offline local fails without cloud fallback.
    local_cfg = json.loads(json.dumps(merged_shipped))
    local_cfg["selected_module"]["VLLM"] = "LocalOllamaVLLM"
    local_cfg["VLLM"]["LocalOllamaVLLM"] = {
        "type": "openai",
        "model_name": "qwen2.5vl:7b",
        "url": "http://127.0.0.1:11434/v1",
        "api_key": "ollama",
    }
    resp_ok = await VisionHandler(local_cfg).handle_post(_vision_request("Check lamp"))
    assert json.loads(resp_ok.text) == {
        "success": True,
        "action": "RESPONSE",
        "response": "local saw: Check lamp",
    }
    assert calls == [("openai", "http://127.0.0.1:11434/v1", "qwen2.5vl:7b")]

    calls.clear()

    def failing_local(vllm_type, cfg):
        calls.append((vllm_type, cfg.get("url") or cfg.get("base_url")))
        raise RuntimeError("local ollama offline")

    VisionFail = _load_overlaid_vision_handler(monkeypatch, overlay, failing_local)
    resp_down = await VisionFail(local_cfg).handle_post(_vision_request("Check lamp"))
    assert json.loads(resp_down.text)["success"] is False
    assert calls == [("openai", "http://127.0.0.1:11434/v1")]


def test_1253_only_current_local_model_requests_receive_their_pet_character(monkeypatch, tmp_path):
    bridge = _load_bridge(monkeypatch)
    runner = _load_module(monkeypatch, "run_server_1253", ROOT / "laptop/server/run_server.py")
    overlay = _load_module(
        monkeypatch, "install_overlay", ROOT / "laptop/server/install_overlay.py",
    )
    files = overlay.files(UPSTREAM)
    common = yaml.safe_load((ROOT / "config/xiaozhi.local.example.yaml").read_text())
    common["server"]["auth_key"] = "x" * 40
    local = tmp_path / "laptop/server/build/xiaozhi/main/xiaozhi-server/data/.config.yaml"
    local.parent.mkdir(parents=True)
    local.write_text(yaml.safe_dump(common))
    local.chmod(0o600)
    fleet = tmp_path / "local.toml"
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(
        runner, "read_private_env",
        lambda _path, *, missing_ok: (
            {} if missing_ok else pytest.fail("unexpected required secrets")
        ),
    )
    monkeypatch.setattr(overlay, "verify_installed_overlay", lambda *_: None)
    monkeypatch.setattr(sys, "argv", ["run_server.py", "--config", str(fleet)])
    monkeypatch.setattr(runner.os, "environ", {})
    monkeypatch.chdir(tmp_path)

    # Exercise the installed server binding and both dispatches without opening sockets.
    server = SimpleNamespace()
    startup = next(n for n in ast.parse(files["app.py"]).body if getattr(n, "name", "") == "main")
    bind = [n for n in startup.body if isinstance(n, ast.Assign)
            and ast.unparse(n.targets[0]).startswith("ws_server")]

    def launch(path, *, run_name, init_globals=None):
        scope = dict(init_globals or {}, WebSocketServer=lambda _: server, config=common)
        exec(compile(ast.Module(bind, []), str(path), "exec"), scope)

    monkeypatch.setattr(runner, "runpy", SimpleNamespace(run_path=launch))
    dispatch = next(n for n in ast.walk(ast.parse(files["core/connection.py"]))
                    if isinstance(n, ast.If) and any(isinstance(stmt, ast.Assign)
                    and ast.unparse(stmt.targets[0]) == "llm_responses" for stmt in n.body))
    request = compile(ast.Module([dispatch], []), "chat", "exec")

    calls = []

    def render(head, tools):
        calls.clear()
        scope = dict(self=head, memory_str=None, speaker_for_system=None, functions=deepcopy(tools))
        exec(request, scope)
        if tools is None:
            assert calls == [("response", head.session_id, {})]
        else:
            assert calls == [("response_with_functions", head.session_id, {"functions": tools})]
        return scope["llm_responses"][0]["content"]

    def capture(method, session_id, messages, **kwargs):
        calls.append((method, session_id, kwargs))
        return messages

    def head(device):
        llm = SimpleNamespace(
            response=partial(capture, "response"),
            response_with_functions=partial(capture, "response_with_functions"),
            base_url="http://127.0.0.1:11434/v1",
        )
        history = [{"role": "system", "content": common["prompt"]}]
        dialogue = SimpleNamespace(get_llm_dialogue_with_memory=lambda *_: history)
        current = SimpleNamespace(device_id=device, config=common, server=server, llm=llm,
                                  intent_type="function_call", session_id=f"turn-{device}",
                                  dialogue=dialogue)
        bridge.register(current)
        return current

    for name, style in (("Pip", "Be curious."), ("Hazel", "Speak with dry humor.")):
        fleet.write_text(
            '[[robots]]\nid="robot-01"\ndevice_id="mac-01"\nvoice="af_heart"\n'
            f'name="{name}"\npersona="{style}"\n'
            '[[robots]]\nid="robot-02"\ndevice_id="mac-02"\nvoice="am_adam"\n'
            'name="Dot"\npersona="Stay calm."\n'
        )
        runner.main()
        first, second = head("mac-01"), head("mac-02")
        status_tool = {"type": "function", "function": {"name": "fixture_status"}}
        for tools in ([status_tool], [], None):
            text = render(first, tools)
            assert common["prompt"] in text and name in text and text.count(style) == 1
            assert "Stay calm." not in text
            other = render(second, tools)
            assert "Dot" in other and "Stay calm." in other and style not in other
            assert render(head("unmapped"), tools) == common["prompt"]
        assert style not in str(runner.os.environ)
        assert first.dialogue.get_llm_dialogue_with_memory()[0]["content"] == common["prompt"]
        with monkeypatch.context() as mismatch:
            mismatch.setenv("DESK_ROBOT_DEVICE_MAP", '{"robot-02":"mac-01","robot-01":"mac-02"}')
            assert render(first, []) == render(second, []) == common["prompt"]
        with monkeypatch.context() as alternate:
            alternate.setitem(common["selected_module"], "LLM", "OtherLLM")
            assert render(first, []) == common["prompt"]
        del first.llm.base_url
        assert render(first, []) == common["prompt"]
        first.llm.base_url = "https://remote.invalid/v1"
        assert render(first, []) == common["prompt"]
        bridge.unregister(first)
        bridge.unregister(second)
        replacement = head("mac-02")
        assert render(second, []) == common["prompt"]
        assert "Stay calm." in render(replacement, [])
        bridge.unregister(replacement)


def test_1254_english_tts_defaults_override_chinese_after_upstream_merge(monkeypatch):
    bridge = _load_bridge(monkeypatch)
    merge_configs = _merge_configs_fn()
    defaults = yaml.safe_load((UPSTREAM / "config.yaml").read_text(encoding="utf-8"))
    local = yaml.safe_load(
        (ROOT / "config/xiaozhi.local.example.yaml").read_text(encoding="utf-8")
    )

    merged = merge_configs(defaults, local)
    custom = merged["TTS"]["CustomTTS"]
    assert custom["language"] == "English"
    assert custom["params"]["lang_code"] == "a"

    # PromptManager selects English rather than 中文, while preserving explicit overrides.
    def resolve_prompt_lang(cfg: dict) -> str:
        return (
            cfg.get("TTS", {})
            .get(cfg.get("selected_module", {}).get("TTS", ""), {})
            .get("language")
            or "中文"
        )

    assert resolve_prompt_lang(merged) == "English"
    japanese = json.loads(json.dumps(local))
    japanese["TTS"]["CustomTTS"]["language"] = "Japanese"
    japanese["TTS"]["CustomTTS"]["params"]["lang_code"] = "j"
    merged_jp = merge_configs(defaults, japanese)
    assert resolve_prompt_lang(merged_jp) == "Japanese"
    assert merged_jp["TTS"]["CustomTTS"]["params"]["lang_code"] == "j"

    # Per-pet voice isolation preserves lang_code="a" and language="English".
    monkeypatch.setenv(
        "DESK_ROBOT_DEVICE_MAP", json.dumps({"robot-01": "mac-01", "robot-02": "mac-02"})
    )
    monkeypatch.setenv(
        "DESK_ROBOT_NATIVE_VOICE_MAP", json.dumps({"robot-01": "af_heart", "robot-02": "am_adam"})
    )
    c1 = SimpleNamespace(device_id="mac-01", config=merged)
    c2 = SimpleNamespace(device_id="mac-02", config=merged)
    bridge.register(c1)
    bridge.register(c2)
    t1 = bridge.native_tts_config(c1)["TTS"]["CustomTTS"]
    t2 = bridge.native_tts_config(c2)["TTS"]["CustomTTS"]
    assert (
        t1["language"] == "English"
        and t1["params"]["lang_code"] == "a"
        and t1["params"]["voice"] == "af_heart"
    )
    assert (
        t2["language"] == "English"
        and t2["params"]["lang_code"] == "a"
        and t2["params"]["voice"] == "am_adam"
    )

    guide = (REPO_ROOT / "docs/guides/local-ai.md").read_text(encoding="utf-8")
    assert "TTS.CustomTTS.language: English" in guide
    assert "TTS.CustomTTS.params.lang_code: a" in guide
    assert "VLLM: null" in guide
