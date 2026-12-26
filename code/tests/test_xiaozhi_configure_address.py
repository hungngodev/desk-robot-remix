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
    # This auth-only template inherits every selection from the installation.
    roles = ("VAD", "ASR", "LLM", "TTS", "Memory", "Intent")
    defaults = {role: {"installed": {}} for role in roles}
    defaults["selected_module"] = dict.fromkeys(roles, "installed")
    (target.parent.parent / "config.yaml").write_text(yaml.safe_dump(defaults))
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


@pytest.mark.parametrize("manager", [
    None, [], "private-test-marker", {"url": "https://private-test-marker.invalid/"},
    {"url": "http://127.0.0.1:3000"}, {"url": " "}, {"url": False},
])
def test_manager_settings_are_not_published(configure, configuration_paths, capsys, manager):
    template, target = configuration_paths
    template.write_text(template.read_text() + yaml.safe_dump({"manager-api": manager}))
    with pytest.raises(SystemExit) as error:
        configure.main()
    assert error.value.code == 2
    assert "private-test-marker" not in capsys.readouterr().err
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


def test_lan_address_keeps_authenticated_head_configuration(configure, configuration_paths):
    _, target = configuration_paths
    configure.main()
    server = yaml.safe_load(target.read_text())["server"]
    assert server["port"] == 8000
    assert server["websocket"] == "ws://192.168.1.20:8000/xiaozhi/v1/"
    assert server["auth"] == {"enabled": True, "allowed_devices": []}
    assert len(server["auth_key"]) >= 32
    assert target.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("port", [1, 8001, 65535])
def test_advertise_listener_port(configure, configuration_paths, port):
    template, target = configuration_paths
    config = yaml.safe_load(template.read_text())
    config["server"].update(port=port, websocket="ws://old:8000/xiaozhi/v1/")
    template.write_text(yaml.safe_dump(config))
    configure.main()
    server = yaml.safe_load(target.read_text())["server"]
    assert server["port"] == port
    assert server["websocket"] == f"ws://192.168.1.20:{port}/xiaozhi/v1/"


@pytest.mark.parametrize("port", [
    -1, 0, 65536, True, 8000.0, "8000", None, [], {}, "private-test-marker",
])
def test_invalid_listener_port_rejected_before_provisioning(
    configure, configuration_paths, monkeypatch, capsys, port,
):
    template, target = configuration_paths
    config = yaml.safe_load(template.read_text())
    config["server"]["port"] = port
    template.write_text(yaml.safe_dump(config))
    monkeypatch.setattr(configure.secrets, "token_urlsafe", lambda _: pytest.fail("generated key"))
    with pytest.raises(SystemExit) as error:
        configure.main()
    assert error.value.code == 2
    output = capsys.readouterr()
    assert "server.port" in output.err
    assert "private-test-marker" not in output.err + output.out
    assert not target.parent.exists()


@pytest.fixture
def provisioning(configure, configuration_paths):
    _, target = configuration_paths
    return configure, target


@pytest.mark.parametrize(("failure", "message"), [
    ("occupied", "A non-directory entry occupies the installed Xiaozhi data path."),
    ("permission",
     "Cannot create the installed Xiaozhi data directory; check build path permissions."),
])
def test_unavailable_data_directory_has_actionable_diagnostic(
    provisioning, monkeypatch, capsys, failure, message,
):
    configure, target = provisioning
    auth_marker = "PRIVATE-AUTH-KEY-CANARY-" + "x" * 32
    monkeypatch.setattr(configure.secrets, "token_urlsafe", lambda _: auth_marker)
    if failure == "occupied":
        target.parent.write_bytes(b"preserve this file")
    else:
        mkdir = Path.mkdir

        def denied(path, *args, **kwargs):
            if path == target.parent:
                raise PermissionError(f"PRIVATE-DATA-CANARY: {path}")
            return mkdir(path, *args, **kwargs)

        monkeypatch.setattr(Path, "mkdir", denied)
    monkeypatch.setattr(
        configure, "write_private_config", lambda *_: pytest.fail("unexpected write"),
    )

    with pytest.raises(SystemExit) as error:
        configure.main()

    output = capsys.readouterr()
    assert error.value.code == 2 and not output.out
    assert output.err.splitlines()[-1] == f"configure.py: error: {message}"
    for private in (auth_marker, "PRIVATE-DATA-CANARY", str(target.parent), "Traceback"):
        assert private not in output.err
    if failure == "occupied":
        assert target.parent.read_bytes() == b"preserve this file"
    else:
        assert not target.parent.exists()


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


@pytest.mark.parametrize(("obstruction", "message"), [
    ("directory", "A directory occupies the private configuration path."),
    ("link", "The private configuration path is occupied by a non-regular entry."),
    ("unknown", "Could not confirm what is at the private configuration path."),
])
def test_occupied_config_path_is_not_always_an_existing_config(
    provisioning, monkeypatch, capsys, obstruction, message,
):
    configure, target = provisioning
    target.parent.mkdir()
    sibling = target.parent / "prior.yaml"
    if obstruction == "directory":
        target.mkdir()
    elif obstruction == "link":
        sibling.write_text("preserved synthetic data")
        target.symlink_to(sibling.name)
    else:
        target.write_text("preserved synthetic data")
        original_lstat = Path.lstat

        def unavailable(path):
            if path == target:
                raise FileNotFoundError("PRIVATE-METADATA-CANARY")
            return original_lstat(path)

        monkeypatch.setattr(Path, "lstat", unavailable)

    with pytest.raises(SystemExit) as error:
        configure.main()

    captured = capsys.readouterr()
    assert error.value.code == 2 and not captured.out
    assert captured.err.splitlines()[-1] == f"configure.py: error: {message} No file was replaced."
    assert "Keep it in place" not in captured.err
    assert "PRIVATE-METADATA-CANARY" not in captured.err
    if obstruction == "directory":
        assert target.is_dir()
    elif obstruction == "link":
        assert target.is_symlink() and sibling.read_text() == "preserved synthetic data"
    else:
        assert target.read_text() == "preserved synthetic data"
    assert not list(target.parent.glob(".configure-*"))


def test_fsync_failure_never_publishes_config(provisioning, monkeypatch):
    configure, target = provisioning

    def fail_sync(fd):
        raise OSError("sync failed")

    monkeypatch.setattr(configure.os, "fsync", fail_sync)
    with pytest.raises(OSError, match="sync failed"):
        configure.main()
    assert not list(target.parent.iterdir())
