"""Consolidated config contract tests."""

import traceback
from pathlib import Path

import pytest
from desk_robot.config import ConfigurationError, Settings, load_settings

# --- Merged from test_config_device_identity.py ---

@pytest.mark.parametrize("device_id", [" ", " head-01", "head-01 ", "head\t01", "head\n01"])
def test_device_identity_rejects_whitespace_before_runtime_start(tmp_path, device_id):
    config = tmp_path / "fleet.toml"
    config.write_text(
        'mode = "hardware"\n[[robots]]\nid = "robot-01"\n'
        'name = "Pip"\ntoken_env = "HEAD_TOKEN"\n'
    )
    robot = {"id": "robot-01", "name": "Pip", "token_env": "HEAD_TOKEN", "device_id": device_id}
    with pytest.raises(ValueError, match="device_id"):
        load_settings(config, overrides={"robots": [robot]})


@pytest.mark.parametrize("device_id", ["", "AA:BB:CC:DD:EE:FF", "head-01"])
def test_unmapped_or_exact_device_identity_is_preserved(device_id):
    settings = Settings.model_validate({"robots": [{
        "id": "robot-01", "name": "Pip", "token_env": "HEAD_TOKEN", "device_id": device_id,
    }]})
    assert settings.robots[0].device_id == device_id


def test_autostart_cannot_accept_a_padded_device_mapping():
    with pytest.raises(ValueError, match="device_id"):
        Settings.model_validate({
            "robots": [{
                "id": "robot-01", "name": "Pip", "token_env": "HEAD_TOKEN",
                "device_id": " head-01 ",
            }],
            "pet_autostart_enabled": True,
            "voice_vision_tools_enabled": True,
            "vision_model": "local-model",
        })



@pytest.mark.parametrize(
    ("header", "overrides", "expected"),
    [
        ("", None, "memory"),
        ('mode = "hardware"\n', None, "memory"),
        ('mode = "simulation"\n', None, "simulation-memory"),
        ('mode = "simulation"\nmemory_dir = "../data/private/memory"\n', None, "memory"),
        ('mode = "simulation"\nmemory_dir = "../data/private/custom"\n', None, "custom"),
        ('mode = "hardware"\n', {"mode": "simulation"}, "simulation-memory"),
        ('mode = "simulation"\n', {"memory_dir": "../data/private/override"}, "override"),
        (
            'mode = "simulation"\n',
            {"memory_dir": "/configured/private/memory"},
            "/configured/private/memory",
        ),
    ],
)
def test_memory_directory_default_follows_mode(tmp_path, header, overrides, expected):
    path = tmp_path / "robots.toml"
    path.write_text(
        header + '[[robots]]\nid = "robot-01"\nname = "Pip"\ntoken_env = "HEAD_TOKEN"\n',
        encoding="utf-8",
    )
    settings = load_settings(path, overrides=overrides)
    assert settings.memory_dir == tmp_path / "../data/private" / expected


@pytest.mark.parametrize("obsolete_value", ["true", "false"])
def test_obsolete_memory_enabled_knob_is_not_a_configuration_option(tmp_path, obsolete_value):
    path = tmp_path / "robots.toml"
    current = (
        'mode = "simulation"\nvoice_memory_tools_enabled = true\n'
        '[[robots]]\nid = "robot-01"\nname = "Pip"\ntoken_env = "HEAD_TOKEN"\n'
    )
    path.write_text(f"memory_enabled = {obsolete_value}\n" + current)
    with pytest.raises(ConfigurationError, match="unknown field"):
        load_settings(path)

    path.write_text(current)
    settings = load_settings(path)
    assert settings.voice_memory_tools_enabled is True
    assert "memory_enabled" not in settings.model_dump()
    generation = settings.voice_memory_consent_generation
    settings.voice_memory_tools_enabled = False
    assert settings.voice_memory_consent_generation == generation + 1


# --- Merged from test_config_startup_redaction.py ---

@pytest.mark.parametrize(
    "suffix, diagnostic",
    [
        ('\n"synthetic-private-marker" = "synthetic-private-value"\n', "unknown field"),
        ('\nmotion_enabled = "synthetic-private-value"\n', "robots.0.motion_enabled"),
        ('\n["synthetic-private-marker"]\n["synthetic-private-marker"]\n', "invalid TOML"),
    ],
)
def test_rejected_config_diagnostic_is_safe(tmp_path, suffix, diagnostic):
    path = tmp_path / "robots.toml"
    valid = 'mode = "simulation"\n[[robots]]\nid = "pip"\nname = "Pip"\ntoken_env = "HEAD_TOKEN"\n'
    path.write_text(valid + suffix)
    with pytest.raises(ConfigurationError, match=diagnostic) as caught:
        load_settings(path)
    error = caught.value
    rendered = "".join(traceback.format_exception(error))
    assert "synthetic-private" not in rendered
    assert error.__context__ is None
    assert error.__cause__ is None
    path.write_text(valid)
    assert load_settings(path).robots[0].motion_enabled is False


@pytest.mark.parametrize("failure", [FileNotFoundError, PermissionError, IsADirectoryError])
def test_config_open_error_is_safe(tmp_path, monkeypatch, failure):
    marker = "synthetic-private-path"
    path = tmp_path / marker

    def reject(*args, **kwargs):
        raise failure(13, "Cannot open", str(path))

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", reject)
        with pytest.raises(ConfigurationError, match="Cannot read configuration") as caught:
            load_settings(path)
    error = caught.value
    assert marker not in "".join(traceback.format_exception(error))
    assert error.__context__ is None
    assert error.__cause__ is None


@pytest.mark.parametrize(
    "field", ["config", "calibration", "dock_calibration", "vision_weights", "trials_file"],
)
@pytest.mark.parametrize("failure", [OSError, RuntimeError, ValueError])
def test_config_resolution_error_is_safe(tmp_path, monkeypatch, field, failure):
    marker = "synthetic-private-path"
    path = tmp_path / (marker if field == "config" else "robots.toml")
    valid = 'mode = "simulation"\n[[robots]]\nid = "pip"\nname = "Pip"\ntoken_env = "HEAD_TOKEN"\n'
    overrides = None
    if field in {"calibration", "dock_calibration"}:
        valid += f'{field} = "{marker}"\n'
    elif field != "config":
        overrides = {field: marker}
    path.write_text(valid)
    original = Path.resolve

    def reject(self, *args, **kwargs):
        if self.name == marker:
            raise failure(f"Cannot resolve {self}")
        return original(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "resolve", reject)
        with pytest.raises(ConfigurationError, match="Cannot resolve configuration path") as caught:
            load_settings(path, overrides=overrides)
    error = caught.value
    assert marker not in "".join(traceback.format_exception(error))
    assert error.__context__ is None
    assert error.__cause__ is None
