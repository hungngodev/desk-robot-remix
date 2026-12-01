"""Xiaozhi head provisioning accepts only usable IPv4 host addresses."""

import asyncio
import importlib.util
import os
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


@pytest.mark.parametrize("address", ["224.0.0.1", "240.0.0.1", "255.255.255.255", "0.1.2.3"])
def test_non_host_address_rejected_before_config_access(
    configure, monkeypatch, tmp_path, capsys, address,
):
    monkeypatch.setattr(configure, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["configure.py", "--server-ip", address])
    with pytest.raises(SystemExit) as error:
        configure.main()
    assert error.value.code == 2
    assert "reachable LAN IPv4 address" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_lan_address_keeps_authenticated_head_configuration(configure, monkeypatch, tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/xiaozhi.local.example.yaml").write_text(
        "server:\n  auth:\n    enabled: true\n    allowed_devices: []\n"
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


@pytest.fixture
def provisioning(configure, monkeypatch, tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/xiaozhi.local.example.yaml").write_text("server: {}\n")
    target = tmp_path / "laptop/server/build/xiaozhi/main/xiaozhi-server/data/.config.yaml"
    target.parent.parent.mkdir(parents=True)
    monkeypatch.setattr(configure, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["configure.py", "--server-ip", "192.168.1.20"])
    return configure, target


@pytest.mark.parametrize("failure", [OSError, KeyboardInterrupt, asyncio.CancelledError])
def test_interrupted_write_never_publishes_partial_config(provisioning, monkeypatch, failure):
    configure, target = provisioning

    def interrupted_dump(data, stream, **kwargs):
        stream.write("server: [")
        stream.flush()
        raise failure("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(configure.yaml, "safe_dump", interrupted_dump)
        with pytest.raises(failure, match="interrupted"):
            configure.main()
    assert not target.exists()
    assert not list(target.parent.iterdir())
    configure.main()
    assert yaml.safe_load(target.read_text())["server"]["auth_key"]


def test_fdopen_failure_closes_descriptor(provisioning, monkeypatch):
    configure, target = provisioning
    descriptors = []

    def fail_open(fd, *args, **kwargs):
        descriptors.append(fd)
        raise OSError("stream creation failed")

    with monkeypatch.context() as patch:
        patch.setattr(configure.os, "fdopen", fail_open)
        with pytest.raises(OSError, match="stream creation failed"):
            configure.main()
    assert len(descriptors) == 1
    try:
        with pytest.raises(OSError):
            os.fstat(descriptors[0])
    finally:
        # Avoid leaking the descriptor even when this regression fails on old code.
        try:
            os.close(descriptors[0])
        except OSError:
            pass
    assert not list(target.parent.iterdir())


def test_competing_provisioner_publishes_only_complete_config(provisioning, monkeypatch, capsys):
    configure, target = provisioning
    real_dump = configure.yaml.safe_dump
    real_token = iter(["first-token", "second-token"])
    monkeypatch.setattr(configure.secrets, "token_urlsafe", lambda _: next(real_token))

    def interleaved_dump(data, stream, **kwargs):
        # Pause the first writer at the serialization boundary. A second writer
        # must be able to finish without seeing a partial final configuration.
        assert not target.exists()
        monkeypatch.setattr(configure.yaml, "safe_dump", real_dump)
        configure.main()
        real_dump(data, stream, **kwargs)

    monkeypatch.setattr(configure.yaml, "safe_dump", interleaved_dump)
    with pytest.raises(SystemExit) as error:
        configure.main()
    assert error.value.code == 2
    assert "already exists" in capsys.readouterr().err
    assert yaml.safe_load(target.read_text())["server"]["auth_key"] == "second-token"
    assert target.stat().st_mode & 0o777 == 0o600
    assert list(target.parent.iterdir()) == [target]


def test_fsync_failure_never_publishes_config(provisioning, monkeypatch):
    configure, target = provisioning

    def fail_sync(fd):
        raise OSError("sync failed")

    monkeypatch.setattr(configure.os, "fsync", fail_sync)
    with pytest.raises(OSError, match="sync failed"):
        configure.main()
    assert not list(target.parent.iterdir())
