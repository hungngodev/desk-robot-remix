"""Local pinned-upstream Xiaozhi configuration safety tests."""
import importlib.util
import sys
from pathlib import Path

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


def test_effective_provider_uses_inheritance(configure_target):
    module, target = configure_target
    template = module.ROOT / "config/xiaozhi.local.example.yaml"
    data = yaml.safe_load(template.read_text())
    del data["TTS"]["CustomTTS"]["type"]
    template.write_text(yaml.safe_dump(data))
    module.main()
    assert "type" not in yaml.safe_load(target.read_text())["TTS"]["CustomTTS"]
