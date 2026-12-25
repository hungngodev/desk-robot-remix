"""Enabled service endpoints fail at configuration load, before network I/O."""

import traceback

import pytest
from desk_robot.config import ConfigurationError, RobotConfig, Settings, load_settings


def _configuration(tmp_path, mode="hardware", *, device_id="voice-pip"):
    path = tmp_path / "robots.toml"
    path.write_text(
        f'mode = "{mode}"\n[[robots]]\nid = "pip"\nname = "Pip"\ntoken_env = "HEAD_TOKEN"\n'
        f'device_id = "{device_id}"\n'
    )
    return path


@pytest.mark.parametrize("mode", ["hardware", "simulation"])
@pytest.mark.parametrize("field", ["ollama_url", "kokoro_url", "speech_bridge_url"])
@pytest.mark.parametrize("url", [
    "", " \t\n", "http://", "http://:80", "http:///private-host",
    "http://private-host:wrong", "http://private-host:65536", "http://private-host:0",
    "http://private-host:", "http://[malformed", "http://user:private-secret@localhost",
    "http://private-host/path?token=private-secret", "ftp://private-host",
    "\nhttp://private-host", "http://private-host\t", "http://private-host\x00",
])
def test_enabled_service_url_rejected_during_load(tmp_path, mode, field, url):
    config = _configuration(tmp_path, mode)
    if mode == "simulation" and field == "kokoro_url":
        assert getattr(load_settings(config, overrides={field: url}), field) == url
        return
    with pytest.raises(ConfigurationError) as caught:
        load_settings(config, overrides={field: url})
    rendered = "".join(traceback.format_exception(caught.value))
    assert "private-host" not in rendered
    assert "private-secret" not in rendered
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None


@pytest.mark.parametrize("mode", ["hardware", "simulation"])
def test_unmapped_voice_does_not_require_unused_bridge_endpoint(tmp_path, mode):
    settings = load_settings(_configuration(tmp_path, mode, device_id=""), overrides={
        "speech_bridge_url": "",
    })
    assert settings.speech_bridge_url == ""


@pytest.mark.parametrize("mode", ["hardware", "simulation"])
@pytest.mark.parametrize(
    "device_ids", [("voice-pip", ""), ("", "voice-pop")],
    ids=["mapped-first", "mapped-last"],
)
def test_mixed_voice_fleet_requires_bridge_endpoint(tmp_path, mode, device_ids):
    pip_device_id, pop_device_id = device_ids
    config = _configuration(tmp_path, mode, device_id=pip_device_id)
    with config.open("a") as stream:
        stream.write(
            '\n[[robots]]\nid = "pop"\nname = "Pop"\ntoken_env = "PEER_TOKEN"\n'
            'head_url = "http://127.0.0.2:8081"\nvoice = "af_bella"\n'
            f'device_id = "{pop_device_id}"\n'
        )

    bridge_url = "http://127.0.0.1:8766/voice"
    settings = load_settings(config, overrides={"speech_bridge_url": bridge_url})
    assert settings.speech_bridge_url == bridge_url
    assert tuple(robot.device_id for robot in settings.robots) == device_ids
    with pytest.raises(ConfigurationError):
        load_settings(config, overrides={"speech_bridge_url": ""})


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:1", "https://localhost:65535", "http://[::1]:11434",
    "https://local-service.example/base/", "http://localhost",
])
def test_enabled_service_urls_accept_supported_address_forms(tmp_path, url):
    settings = load_settings(_configuration(tmp_path), overrides={
        field: url for field in ("ollama_url", "kokoro_url", "speech_bridge_url")
    })
    assert settings.ollama_url == settings.kokoro_url == settings.speech_bridge_url == url


@pytest.mark.parametrize("minimum,maximum", [(5, 5), (5, 600), (600, 600)])
def test_activity_interval_equality_and_boundaries_load(tmp_path, minimum, maximum):
    settings = load_settings(_configuration(tmp_path), overrides={
        "pet_activity_min_interval_seconds": minimum,
        "pet_activity_max_interval_seconds": maximum,
    })
    assert (settings.pet_activity_min_interval_seconds,
            settings.pet_activity_max_interval_seconds) == (minimum, maximum)


@pytest.mark.parametrize("minimum,maximum", [(5.001, 5), (600, 599.999), (30, 29)])
def test_reversed_activity_intervals_fail_during_load(tmp_path, minimum, maximum):
    with pytest.raises(ConfigurationError):
        load_settings(_configuration(tmp_path), overrides={
            "pet_activity_min_interval_seconds": minimum,
            "pet_activity_max_interval_seconds": maximum,
        })


@pytest.mark.parametrize("field,lower", [
    ("max_job_seconds", 1), ("pet_activity_min_interval_seconds", 5),
    ("pet_activity_max_interval_seconds", 5), ("fleet_social_min_interval_seconds", 30),
])
@pytest.mark.parametrize("invalid", [0, -1])
def test_positive_intervals_reject_zero_and_negative_in_model_and_loader(
    tmp_path, field, lower, invalid,
):
    base = {"pet_activity_min_interval_seconds": 5, "pet_activity_max_interval_seconds": 600}
    robot = RobotConfig(id="pip", name="Pip", token_env="HEAD_TOKEN")
    with pytest.raises(ValueError, match=field):
        Settings(robots=[robot], **{**base, field: invalid})
    with pytest.raises(ConfigurationError, match=field):
        load_settings(_configuration(tmp_path), overrides={**base, field: invalid})
    assert getattr(Settings(robots=[robot], **{**base, field: lower}), field) == lower
    assert getattr(load_settings(_configuration(tmp_path), overrides={**base, field: lower}),
                   field) == lower
