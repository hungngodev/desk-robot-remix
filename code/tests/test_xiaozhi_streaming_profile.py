"""One optional pinned-upstream Xiaozhi streaming profile, no fake credentials."""
import importlib.util
import json
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def configure_module():
    spec = importlib.util.spec_from_file_location(
        "desk_server_configure", ROOT / "laptop/server/configure.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def profile_env():
    return {
        "DASHSCOPE_API_KEY": "test-private-api-key",
        "VOLCENGINE_TTS_APPID": "test-private-app-id",
        "VOLCENGINE_TTS_ACCESS_TOKEN": "test-private-token",
        "VOLCENGINE_TTS_SPEAKER": "test-private-enabled-english-speaker",
    }


def test_explicit_streamed_voice_reuses_real_xiaozhi_provider_type_ids():
    module = configure_module()
    original = yaml.safe_load(
        (ROOT / "config/xiaozhi.local.example.yaml").read_text()
    )
    baseline = deepcopy(original)
    result = module.enable_streaming_voice(original, profile_env())
    assert result["selected_module"]["ASR"] == "AliyunBLStreamASR"
    assert result["selected_module"]["TTS"] == "HuoshanDoubleStreamTTSV2"
    assert result["ASR"]["AliyunBLStreamASR"]["type"] == "aliyunbl_stream"
    assert result["TTS"]["HuoshanDoubleStreamTTSV2"]["type"] == "huoshan_double_stream"
    assert result["TTS"]["HuoshanDoubleStreamTTSV2"]["resource_id"] == "seed-tts-2.0"
    # Provider-side PCM format is not the compressed head Opus wire bitrate.
    assert result["ASR"]["AliyunBLStreamASR"]["format"] == "pcm"
    assert result["ASR"]["AliyunBLStreamASR"]["sample_rate"] == 16000
    assert result["selected_module"]["LLM"] == original["selected_module"]["LLM"]
    assert result["selected_module"]["Intent"] == "function_call"
    assert result["selected_module"]["VAD"] == baseline["selected_module"]["VAD"]
    assert result["server"] == baseline["server"]
    assert result["Intent"] == baseline["Intent"]
    assert result["ASR"]["FunASR"] == baseline["ASR"]["FunASR"]
    assert result["TTS"]["CustomTTS"] == baseline["TTS"]["CustomTTS"]
    # Never mutate the default local FunASR, Ollama or Kokoro profile in place.
    assert original == baseline
    assert original["selected_module"]["ASR"] == "FunASR"
    assert original["selected_module"]["TTS"] == "CustomTTS"
    assert "HuoshanDoubleStreamTTSV2" not in original["TTS"]


@pytest.mark.parametrize("silence", [800, 1200, None])
async def test_manual_silence_is_local_to_the_pinned_recognition_task(monkeypatch, silence):
    root = ROOT / "upstream/xiaozhi-esp32-server/main/xiaozhi-server"
    path = "core/providers/asr/aliyunbl_stream.py"
    spec = importlib.util.spec_from_file_location(
        "streaming_installer", ROOT / "laptop/server/install_overlay.py"
    )
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    source = installer.files(root).get(path, (root / path).read_text())
    conn = SimpleNamespace(client_listen_mode="manual")
    socket = AsyncMock()
    connect = AsyncMock(side_effect=OSError)
    monkeypatch.setitem(sys.modules, "websockets", SimpleNamespace(connect=connect))
    monkeypatch.setitem(sys.modules, "config.logger", SimpleNamespace(setup_logging=Mock()))
    monkeypatch.setitem(
        sys.modules, "core.providers.asr.base", SimpleNamespace(ASRProviderBase=object)
    )
    monkeypatch.setitem(sys.modules, "core.providers.asr.dto.dto", SimpleNamespace(
        InterfaceType=SimpleNamespace(STREAM="stream"),
    ))
    namespace = {"__name__": "streaming_asr"}
    exec(compile(source, path, "exec"), namespace)
    config = {} if silence is None else {"max_sentence_silence": silence}
    asr = namespace["ASRProvider"](config, False)
    asr._forward_results = AsyncMock()
    with pytest.raises(OSError):
        await asr._start_recognition(conn)
    await asr._cleanup()

    async def connected(*args, **kwargs):
        # A mode switch during connection must affect only the next task.
        conn.client_listen_mode = "auto" if conn.client_listen_mode == "manual" else "manual"
        return socket

    connect.side_effect = connected
    for mode in ("auto", "manual", "manual", "auto", "realtime"):
        conn.client_listen_mode = mode
        await asr._start_recognition(conn)
        await asr.forward_task
        await asr._cleanup()
    tasks = [json.loads(call.args[0]) for call in socket.send.await_args_list]
    limits = [task["payload"]["parameters"]["max_sentence_silence"] for task in tasks
              if task["header"]["action"] == "run-task"]
    configured = 200 if silence is None else silence
    assert limits == [configured, 6000, 6000, configured, configured]
    assert asr.max_sentence_silence == configured


@pytest.mark.parametrize("missing", [
    "DASHSCOPE_API_KEY", "VOLCENGINE_TTS_APPID",
    "VOLCENGINE_TTS_ACCESS_TOKEN", "VOLCENGINE_TTS_SPEAKER",
])
@pytest.mark.parametrize("value", [None, "", " \t\n"])
def test_streaming_profile_refuses_unconfigured_secrets(missing, value):
    module = configure_module()
    original = yaml.safe_load(
        (ROOT / "config/xiaozhi.local.example.yaml").read_text()
    )
    baseline = deepcopy(original)
    env = profile_env()
    if value is None:
        env.pop(missing)
    else:
        env[missing] = value
    with pytest.raises(ValueError, match=missing):
        module.enable_streaming_voice(original, env)
    assert original == baseline
    assert original["selected_module"]["ASR"] == "FunASR"


@pytest.mark.parametrize("address", ["not-an-ip", "127.0.0.1", "0.0.0.0", "::1"])
def test_configure_invalid_address(monkeypatch, capsys, address):
    module = configure_module()
    monkeypatch.setattr(sys, "argv", ["configure.py", "--server-ip", address])
    with pytest.raises(SystemExit) as exc:
        module.main()
    assert exc.value.code == 2
    assert "reachable LAN IPv4" in capsys.readouterr().err


@pytest.fixture
def configure_target(monkeypatch, tmp_path):
    module = configure_module()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    template = tmp_path / "config/xiaozhi.local.example.yaml"
    template.parent.mkdir()
    template.write_text((ROOT / "config/xiaozhi.local.example.yaml").read_text())
    target = tmp_path / "laptop/server/build/xiaozhi/main/xiaozhi-server/data/.config.yaml"
    target.parent.parent.mkdir(parents=True)
    (target.parent.parent / "config.yaml").write_text(
        "selected_module: {Memory: nomem}\nMemory: {nomem: {type: nomem}}\n"
        "TTS: {CustomTTS: {type: custom}}\n"
    )
    monkeypatch.setattr(sys, "argv", ["configure.py", "--server-ip", "192.168.1.10"])
    return module, target


@pytest.mark.parametrize("address", ["192.168.1.10", "192.168.1.21"])
def test_configure_rerun_preserves_file(configure_target, capsys, monkeypatch, address):
    module, target = configure_target
    module.main()
    original = target.read_bytes()
    assert target.stat().st_mode & 0o777 == 0o600
    monkeypatch.setattr(sys, "argv", ["configure.py", "--server-ip", address])
    with pytest.raises(SystemExit) as exc:
        module.main()
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert "already exists" in captured.err
    assert "docs/guides/local-ai.md" in captured.err
    assert yaml.safe_load(original)["server"]["auth_key"] not in captured.err + captured.out
    assert target.read_bytes() == original
    assert target.stat().st_mode & 0o777 == 0o600


def test_configure_missing_provider_credentials(configure_target, monkeypatch, capsys):
    module, target = configure_target
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--streaming-profile", "aliyun-volcengine"])
    with pytest.raises(SystemExit) as exc:
        module.main()
    assert exc.value.code == 2
    assert "DASHSCOPE_API_KEY" in capsys.readouterr().err
    assert not target.exists()


@pytest.mark.parametrize(("role", "value"), [
    ("ASR", "private-marker"), ("LLM", None), ("Intent", []),
    ("Memory", {"type": None}), ("VAD", {"type": " "}),
])
def test_invalid_selection_fails_before_publication(configure_target, capsys, role, value):
    module, target = configure_target
    template = module.ROOT / "config/xiaozhi.local.example.yaml"
    data = yaml.safe_load(template.read_text())
    if role == "ASR":
        data["selected_module"][role] = value
    else:
        data[role] = {data["selected_module"][role]: value}
    template.write_text(yaml.safe_dump(data))
    with pytest.raises(SystemExit) as exc:
        module.main()
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert role in error and "private-marker" not in error
    assert not target.parent.exists()


def test_effective_provider_uses_inheritance_and_profile_overrides(configure_target, monkeypatch):
    module, target = configure_target
    template = module.ROOT / "config/xiaozhi.local.example.yaml"
    data = yaml.safe_load(template.read_text())
    del data["TTS"]["CustomTTS"]["type"]
    template.write_text(yaml.safe_dump(data))
    module.main()
    assert "type" not in yaml.safe_load(target.read_text())["TTS"]["CustomTTS"]
    target.unlink()
    data["selected_module"]["ASR"] = "ReplacedByProfile"
    template.write_text(yaml.safe_dump(data))
    for key, value in profile_env().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--streaming-profile", "aliyun-volcengine"])
    module.main()
    assert yaml.safe_load(target.read_text())["selected_module"]["ASR"] == "AliyunBLStreamASR"


def test_configure_streaming_cli_round_trip(configure_target, monkeypatch, capsys):
    module, target = configure_target
    baseline = yaml.safe_load((ROOT / "config/xiaozhi.local.example.yaml").read_text())
    padded_env = {
        "DASHSCOPE_API_KEY": "  test-private-cli-api-key \n",
        "VOLCENGINE_TTS_APPID": "\ttest-private-cli-app-id  ",
        "VOLCENGINE_TTS_ACCESS_TOKEN": "  test-private-cli-token\t",
        "VOLCENGINE_TTS_SPEAKER": "  test-private-cli-speaker  ",
    }
    for key, value in padded_env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--streaming-profile", "aliyun-volcengine"])
    module.main()
    captured = capsys.readouterr()
    assert target.stat().st_mode & 0o777 == 0o600
    for secret_value in padded_env.values():
        stripped = secret_value.strip()
        assert stripped not in captured.out
        assert stripped not in captured.err

    written = yaml.safe_load(target.read_text())
    assert written["read_config_from_api"] is False
    assert written["server"]["websocket"] == "ws://192.168.1.10:8000/xiaozhi/v1/"
    assert written["server"]["auth"] == {"enabled": True, "allowed_devices": []}
    auth_key = written["server"]["auth_key"]
    assert isinstance(auth_key, str) and len(auth_key.strip()) >= 32
    assert auth_key != "LOCAL_RANDOM_SECRET"

    assert written["selected_module"]["ASR"] == "AliyunBLStreamASR"
    assert written["selected_module"]["TTS"] == "HuoshanDoubleStreamTTSV2"
    assert written["selected_module"]["LLM"] == baseline["selected_module"]["LLM"]
    assert written["selected_module"]["Intent"] == "function_call"
    assert written["selected_module"]["VAD"] == baseline["selected_module"]["VAD"]
    assert written["Intent"] == baseline["Intent"]
    assert written["ASR"]["FunASR"] == baseline["ASR"]["FunASR"]
    assert written["TTS"]["CustomTTS"] == baseline["TTS"]["CustomTTS"]
    assert written["ASR"]["AliyunBLStreamASR"]["api_key"] == "test-private-cli-api-key"
    assert written["ASR"]["AliyunBLStreamASR"]["model"] == "paraformer-realtime-v2"
    assert written["ASR"]["AliyunBLStreamASR"]["sample_rate"] == 16000
    assert (
        written["TTS"]["HuoshanDoubleStreamTTSV2"]["ws_url"]
        == "wss://openspeech.bytedance.com/api/v3/tts/bidirection"
    )
    assert written["TTS"]["HuoshanDoubleStreamTTSV2"]["appid"] == "test-private-cli-app-id"
    assert written["TTS"]["HuoshanDoubleStreamTTSV2"]["access_token"] == "test-private-cli-token"
    assert written["TTS"]["HuoshanDoubleStreamTTSV2"]["speaker"] == "test-private-cli-speaker"
