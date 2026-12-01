"""Xiaozhi head provisioning accepts only usable IPv4 host addresses."""

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def configure():
    spec = importlib.util.spec_from_file_location(
        "xiaozhi_configure_address", ROOT / "laptop/server/configure.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("address", [
    "224.0.0.1", "240.0.0.1", "255.255.255.255", "0.1.2.3",
    "", "256.0.0.1", "-1.0.0.1", "127.0.0.1", "::1", "0.0.0.0",
])
def test_non_host_address_rejected_before_config_access(
    configure, monkeypatch, tmp_path, capsys, address,
):
    monkeypatch.setattr(configure, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["configure.py", f"--server-ip={address}"])
    with pytest.raises(SystemExit) as error:
        configure.main()
    assert error.value.code == 2
    assert "reachable LAN IPv4 address" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


@pytest.fixture
def configuration_paths(configure, monkeypatch, tmp_path):
    template = tmp_path / "config/xiaozhi.local.example.yaml"
    template.parent.mkdir()
    template.write_text(
        "read_config_from_api: false\nserver:\n  auth:\n    enabled: true\n"
        "    allowed_devices: []\n"
    )
    target = tmp_path / "laptop/server/build/xiaozhi/main/xiaozhi-server/data/.config.yaml"
    target.parent.parent.mkdir(parents=True)
    monkeypatch.setattr(configure, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["configure.py", "--server-ip", "192.168.1.20"])
    return template, target


@pytest.mark.parametrize("contents", [
    "", "null", "[]", "server: null", "server: [", "server: {}",
    "read_config_from_api: false\nserver: {auth: {enabled: false, allowed_devices: []}}",
    "read_config_from_api: false\nserver: {auth: {enabled: true, allowed_devices: [head]}}",
    "read_config_from_api: true\nserver: {auth: {enabled: true, allowed_devices: []}}",
])
def test_invalid_template_is_not_published(configure, configuration_paths, capsys, contents):
    template, target = configuration_paths
    template.write_text(contents)
    with pytest.raises(SystemExit) as error:
        configure.main()
    assert error.value.code == 2
    assert "configuration template" in capsys.readouterr().err
    assert not target.exists()


@pytest.mark.parametrize("value", [None, 0, False, [], " \t"])
def test_streaming_credentials_reject_invalid_values(configure, value):
    env = {
        "DASHSCOPE_API_KEY": value,
        "VOLCENGINE_TTS_APPID": "test-app",
        "VOLCENGINE_TTS_ACCESS_TOKEN": "test-token",
        "VOLCENGINE_TTS_SPEAKER": "test-speaker",
    }
    with pytest.raises(ValueError, match="DASHSCOPE_API_KEY"):
        configure.enable_streaming_voice({}, env)


@pytest.mark.parametrize("config", [None, [], {}, {"selected_module": None}])
def test_streaming_requires_configuration_mappings(configure, config):
    env = {
        "DASHSCOPE_API_KEY": "test-key",
        "VOLCENGINE_TTS_APPID": "test-app",
        "VOLCENGINE_TTS_ACCESS_TOKEN": "test-token",
        "VOLCENGINE_TTS_SPEAKER": "test-speaker",
    }
    with pytest.raises(ValueError, match="configuration mappings"):
        configure.enable_streaming_voice(config, env)


@pytest.mark.parametrize("env", [None, []])
def test_streaming_requires_environment_mapping(configure, env):
    with pytest.raises(ValueError, match="environment mapping"):
        configure.enable_streaming_voice({}, env)


@pytest.mark.parametrize("contents", [None, b"\xff", b"server: [private-test-marker"])
def test_template_read_errors_hide_contents(configure, configuration_paths, capsys, contents):
    template, target = configuration_paths
    if contents is None:
        template.unlink()
    else:
        template.write_bytes(contents)
    with pytest.raises(SystemExit) as error:
        configure.main()
    assert error.value.code == 2
    captured = capsys.readouterr()
    assert "Cannot read local configuration template" in captured.err
    assert "private-test-marker" not in captured.err
    assert not target.exists()


def test_lan_address_keeps_authenticated_head_configuration(configure, monkeypatch, tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/xiaozhi.local.example.yaml").write_text(
        "read_config_from_api: false\nserver:\n  auth:\n"
        "    enabled: true\n    allowed_devices: []\n"
    )
    target = tmp_path / "laptop/server/build/xiaozhi/main/xiaozhi-server/data/.config.yaml"
    target.parent.parent.mkdir(parents=True)
    monkeypatch.setattr(configure, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["configure.py", "--server-ip", "192.168.1.20"])
    configure.main()
    server = yaml.safe_load(target.read_text())["server"]
    assert server["websocket"] == "ws://192.168.1.20:8000/xiaozhi/v1/"
    assert server["auth"] == {"enabled": True, "allowed_devices": []}
    assert len(server["auth_key"]) >= 32
    assert target.stat().st_mode & 0o777 == 0o600
