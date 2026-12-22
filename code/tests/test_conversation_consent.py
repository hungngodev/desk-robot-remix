from asyncio import CancelledError
from types import SimpleNamespace

import pytest
from desk_robot.conversation_consent import GroupContextConsent


def grants(**overrides):
    values = dict(
        mode="hardware", fleet_text_sharing_enabled=True,
        voice_memory_tools_enabled=True, voice_vision_tools_enabled=True,
        room_station_context_enabled=True, fleet_sharing_consent_generation=0,
        voice_memory_consent_generation=0, camera_consent_generation=0,
        room_station_consent_generation=0, camera_consent_started_at=10.0,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.parametrize(("flag", "generation"), [
    ("fleet_text_sharing_enabled", "fleet_sharing_consent_generation"),
    ("voice_memory_tools_enabled", "voice_memory_consent_generation"),
    ("voice_vision_tools_enabled", "camera_consent_generation"),
    ("room_station_context_enabled", "room_station_consent_generation"),
])
def test_admitted_source_revocation_cannot_be_regranted(flag, generation):
    settings = grants()
    fence = GroupContextConsent.capture(settings, has_multimodal=True)
    fence.admit_room()
    assert not fence.revoked(private_memory_current=True)
    setattr(settings, flag, False)
    assert fence.revoked(private_memory_current=True)
    setattr(settings, generation, 1)
    setattr(settings, flag, True)
    fence.admit_camera()
    fence.admit_room()
    assert fence.revoked(private_memory_current=True)


def test_late_camera_and_room_admission_preserve_first_generation():
    settings = grants(voice_vision_tools_enabled=False, room_station_context_enabled=False)
    fence = GroupContextConsent.capture(settings, has_multimodal=True)
    assert not fence.revoked(private_memory_current=True)
    settings.camera_consent_generation = 4
    settings.room_station_consent_generation = 7
    settings.voice_vision_tools_enabled = True
    settings.room_station_context_enabled = True
    fence.admit_camera()
    fence.admit_room()
    assert not fence.revoked(private_memory_current=True)
    settings.camera_consent_generation += 1
    fence.admit_camera()
    assert fence.revoked(private_memory_current=True)


def test_unadmitted_sources_do_not_revoke_but_private_correction_does():
    settings = grants(fleet_text_sharing_enabled=False)
    fence = GroupContextConsent.capture(settings, has_multimodal=True)
    settings.fleet_text_sharing_enabled = True
    settings.fleet_sharing_consent_generation += 1
    settings.camera_consent_generation += 1
    settings.voice_memory_consent_generation += 1
    settings.room_station_consent_generation += 1
    assert fence.sharing_generation is None
    assert fence.memory_generation is None
    assert not fence.revoked(private_memory_current=True)
    assert fence.revoked(private_memory_current=False)


@pytest.mark.parametrize("text", [
    "Do not share my conversation",
    "I might allow you to remember",
    "The phrase is 'you have permission'",
    "Yes, but not with the other robots",
])
@pytest.mark.parametrize("disabled", [
    "fleet_text_sharing_enabled", "voice_vision_tools_enabled",
])
def test_transcript_text_cannot_grant_permission(text, disabled):
    settings = grants(**{disabled: False})
    fence = GroupContextConsent.capture(settings, has_multimodal=True)
    transcript = {"channel": "human_transcript", "source_at": 20.0, "content": text}
    sensor = {"channel": "sensor", "source": "wroom_event"}
    assert fence.filter_live_transcripts([transcript, sensor], now=21.0) == [sensor]
    assert getattr(settings, disabled) is False


@pytest.mark.parametrize(("stamp", "accepted"), [
    (9.999, False), (10.0, False), (19.999, False), (20.0, True),
    (49.999, True), (50.0, True), (50.001, False),
    (None, False), (True, False), ("49.0", False), (float("nan"), False),
])
def test_group_transcript_grant_and_freshness_boundaries(stamp, accepted):
    fence = GroupContextConsent.capture(grants(), has_multimodal=True)
    transcript = {"channel": "human_transcript", "source_at": stamp, "age_ms": 0}
    assert fence.filter_live_transcripts([transcript], now=50.0) == (
        [transcript] if accepted else []
    )


def test_new_group_session_does_not_revive_old_transcripts_or_fence():
    settings = grants()
    previous = GroupContextConsent.capture(settings, has_multimodal=True)
    old = {"channel": "human_transcript", "source_at": 20.0}
    assert previous.filter_live_transcripts([old], now=21.0) == [old]
    settings.fleet_sharing_consent_generation += 1
    settings.camera_consent_generation += 1
    settings.camera_consent_started_at = 22.0
    current = GroupContextConsent.capture(settings, has_multimodal=True)
    new = {"channel": "human_transcript", "source_at": 23.0}
    assert previous.revoked(private_memory_current=True)
    assert previous.filter_live_transcripts([old, new], now=24.0) == []
    assert not current.revoked(private_memory_current=True)
    assert current.filter_live_transcripts([old, new], now=24.0) == [new]


@pytest.mark.parametrize(("stamp", "accepted"), [(39.999, False), (40.0, True)])
def test_fresh_transcript_must_also_belong_to_current_grant(stamp, accepted):
    fence = GroupContextConsent.capture(
        grants(camera_consent_started_at=40.0), has_multimodal=True,
    )
    transcript = {"channel": "human_transcript", "source_at": stamp}
    assert fence.filter_live_transcripts([transcript], now=50.0) == (
        [transcript] if accepted else []
    )


@pytest.mark.parametrize(("flag", "generation", "social_allowed"), [
    ("fleet_text_sharing_enabled", "fleet_sharing_consent_generation", False),
    ("voice_vision_tools_enabled", "camera_consent_generation", True),
])
def test_group_admission_and_revocation_agree(flag, generation, social_allowed):
    settings = grants(fleet_social_autonomy_enabled=True)
    fence = GroupContextConsent.capture(settings, has_multimodal=True)
    transcript = {"channel": "human_transcript", "source_at": 20.0}
    sensor = {"channel": "sensor", "source": "wroom_event"}
    timeline = [transcript, sensor]
    assert fence.allows_autonomous_social(has_permission_check=True)
    assert not fence.allows_autonomous_social(has_permission_check=False)
    assert fence.filter_live_transcripts(timeline, now=21.0) == timeline
    assert not fence.revoked(private_memory_current=True)
    for enabled, current_generation in ((False, 0), (True, 1)):
        setattr(settings, flag, enabled)
        setattr(settings, generation, current_generation)
        assert fence.revoked(private_memory_current=True)
        assert fence.filter_live_transcripts(timeline, now=21.0) == [sensor]
        assert fence.allows_autonomous_social(has_permission_check=True) is social_allowed


@pytest.mark.parametrize("bad_clock", [-1.0, float("nan"), float("inf"), True, "20", 10**400])
@pytest.mark.parametrize("clock_field", ["now", "camera_consent_started_at"])
def test_invalid_transcript_clock_preserves_independent_sensor(bad_clock, clock_field):
    settings = grants()
    now = 21.0
    if clock_field == "now":
        now = bad_clock
    else:
        settings.camera_consent_started_at = bad_clock
    fence = GroupContextConsent.capture(settings, has_multimodal=True)
    transcript = {"channel": "human_transcript", "source_at": 20.0}
    sensor = {"channel": "sensor", "source": "wroom_event"}
    assert fence.filter_live_transcripts([transcript, sensor], now=now) == [sensor]


@pytest.mark.parametrize("bad_clock", [-1.0, float("nan"), float("inf"), True, "1", 10**400])
@pytest.mark.parametrize("clock_field", ["now", "received_at"])
def test_invalid_room_clock_revokes_admitted_evidence(bad_clock, clock_field):
    fence = GroupContextConsent.capture(grants(), has_multimodal=True)
    received_at = bad_clock if clock_field == "received_at" else 0.0
    now = bad_clock if clock_field == "now" else 1.0
    fence.admit_room(received_at=received_at)
    assert fence.revoked(private_memory_current=True, now=now)


@pytest.mark.parametrize(("now", "revoked"), [
    (9.99, True), (10.0, False), (22.0, False), (22.01, True),
])
def test_room_monotonic_age_boundaries(now, revoked):
    fence = GroupContextConsent.capture(grants(), has_multimodal=True)
    fence.admit_room(received_at=10.0)
    assert fence.revoked(private_memory_current=True, now=now) is revoked


def test_room_validity_callback_only_checks_admitted_evidence():
    fence = GroupContextConsent.capture(grants(), has_multimodal=True)
    calls = []

    def unavailable():
        calls.append(True)
        raise RuntimeError("private diagnostic")

    assert not fence.revoked(private_memory_current=True, room_current=unavailable)
    assert not calls
    fence.admit_room()
    assert fence.revoked(private_memory_current=True, room_current=unavailable)
    assert calls == [True]


def test_nonfinite_source_and_current_clock_are_not_live():
    fence = GroupContextConsent.capture(grants(), has_multimodal=True)
    transcript = {"channel": "human_transcript", "source_at": float("inf")}
    assert fence.filter_live_transcripts([transcript], now=float("inf")) == []


def test_room_callback_cancellation_propagates():
    fence = GroupContextConsent.capture(grants(), has_multimodal=True)
    fence.admit_room()

    def cancelled():
        raise CancelledError

    with pytest.raises(CancelledError):
        fence.revoked(private_memory_current=True, room_current=cancelled)


def test_invalid_room_stamp_revokes_even_during_prompt_cleanup():
    fence = GroupContextConsent.capture(grants(), has_multimodal=True)
    fence.admit_room(received_at=float("nan"))
    assert fence.revoked(private_memory_current=True)


def test_room_consent_expires_across_suspend_on_continuous_clock():
    """#414: GroupContextConsent evaluates room TTL using awake + continuous clocks."""
    fence = GroupContextConsent.capture(grants(), has_multimodal=True)
    fence.admit_room(received_at=100.0, received_continuous_at=200.0, connection_epoch=1)
    assert not fence.revoked(
        private_memory_current=True, now=101.0, continuous_now=212.0,
    )
    assert fence.revoked(
        private_memory_current=True, now=101.0, continuous_now=212.1,
    )
    assert fence.revoked(
        private_memory_current=True, now=101.0, continuous_now=199.9,
    )
