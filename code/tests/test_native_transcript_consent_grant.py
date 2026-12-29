"""Revoking transcript retention aborts pending SQLite writes despite regrant."""

import time
from types import SimpleNamespace

import pytest
from desk_robot.api_memory_mutations import create_memory_mutation_owner
from desk_robot.api_native_omni_routes import register_native_omni_routes
from desk_robot.memory import MemoryStore
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.mark.parametrize("previously_stored", [False, True])
def test_regrant_during_native_transcript_write_preserves_only_prior_data(
    settings, tmp_path, previously_stored,
):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    settings.voice_transcript_memory_enabled = True
    robot_id = settings.robots[0].id
    store = MemoryStore(tmp_path / "private", [r.id for r in settings.robots])
    event_id = "omni_" + "a" * 12 + "_" + "b" * 20
    original = store.remember
    if previously_stored:
        assert original(
            robot_id, event_id, "A previously accepted transcript",
            kind="heard_human", source_robot=robot_id, witnessed=True,
            confidence=0.6,
        )
    before = store.count(robot_id)
    grant = settings.transcript_consent_generation

    def write_then_revoke(*args, **kwargs):
        result = original(*args, **kwargs)
        settings.voice_transcript_memory_enabled = False
        settings.voice_transcript_memory_enabled = True
        return result

    store.remember = write_then_revoke
    app = FastAPI()
    app.state.runtime = SimpleNamespace(
        memory=store, multimodal=None, attention=None,
    )
    register_native_omni_routes(
        app, settings, apply_mutation=create_memory_mutation_owner(app, settings),
        authorize=lambda: None,
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _robot_id: {},
    )
    source_stamp_us = time.monotonic_ns() // 1000
    with TestClient(app) as client:
        response = client.post(
            f"/v1/pet/{robot_id}/omni-heard",
            json={
                "native_turn": 0,
                "event_id": event_id,
                "transcript": "A private sentence sent before opt out",
                "accepted_at_us": source_stamp_us,
                "audio_committed_at_us": source_stamp_us,
            },
        )
    assert response.status_code == 403
    assert settings.voice_transcript_memory_enabled is True
    assert settings.transcript_consent_generation > grant
    assert store.count(robot_id) == before
    if previously_stored:
        episode = store.get_episode(robot_id, event_id)
        assert episode is not None
        assert episode.summary == "A previously accepted transcript"
    else:
        assert store.get_episode(robot_id, event_id) is None


@pytest.mark.parametrize("previously_stored", [False, True])
@pytest.mark.parametrize("regrant", [False, True])
def test_parent_memory_revocation_cleans_native_transcript_write(
    settings, tmp_path, previously_stored, regrant,
):
    """Parent memory consent is required throughout a SQLite ASR write."""
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    settings.voice_transcript_memory_enabled = True
    robot_id = settings.robots[0].id
    store = MemoryStore(tmp_path / "private", [r.id for r in settings.robots])
    event_id = "omni_" + "a" * 12 + "_" + "c" * 20
    original = store.remember
    if previously_stored:
        assert original(
            robot_id, event_id, "Previously retained before memory opt out",
            kind="heard_human", source_robot=robot_id, witnessed=True,
            confidence=0.6,
        )
    count_before = store.count(robot_id)
    original_generation = settings.voice_memory_consent_generation

    def parent_revoke_while_writing(*args, **kwargs):
        result = original(*args, **kwargs)
        settings.voice_memory_tools_enabled = False
        if regrant:
            settings.voice_memory_tools_enabled = True
        return result

    store.remember = parent_revoke_while_writing
    app = FastAPI()
    app.state.runtime = SimpleNamespace(
        memory=store, multimodal=None, attention=None,
    )
    register_native_omni_routes(
        app, settings, authorize=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _robot_id: {},
    )
    source_stamp_us = time.monotonic_ns() // 1000
    with TestClient(app) as client:
        response = client.post(
            f"/v1/pet/{robot_id}/omni-heard",
            json={
                "native_turn": 0,
                "event_id": event_id,
                "transcript": "A sentence before parent memory opt out",
                "accepted_at_us": source_stamp_us,
                "audio_committed_at_us": source_stamp_us,
            },
        )
    assert response.status_code == 403
    assert settings.voice_transcript_memory_enabled is True
    assert settings.voice_memory_tools_enabled is regrant
    assert settings.voice_memory_consent_generation > original_generation
    assert store.count(robot_id) == count_before
    episode = store.get_episode(robot_id, event_id)
    if previously_stored:
        assert episode is not None
        assert episode.summary == "Previously retained before memory opt out"
    else:
        assert episode is None


@pytest.mark.parametrize("live_context_enabled", [False, True])
def test_parent_memory_disabled_never_retains_native_transcript(
    settings, tmp_path, live_context_enabled,
):
    """Transcript flag alone must not grant private storage at runtime."""
    import time

    from desk_robot.multimodal import CameraFrameHub

    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = False
    settings.voice_transcript_memory_enabled = True
    settings.voice_vision_tools_enabled = live_context_enabled
    robot_id = settings.robots[0].id
    store = MemoryStore(tmp_path / "private", [r.id for r in settings.robots])
    hub = CameraFrameHub([r.id for r in settings.robots])
    app = FastAPI()
    app.state.runtime = SimpleNamespace(
        memory=store, multimodal=SimpleNamespace(hub=hub), attention=None,
    )
    register_native_omni_routes(
        app, settings, authorize=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _robot_id: {},
    )
    source_stamp_us = time.monotonic_ns() // 1000
    with TestClient(app) as client:
        response = client.post(
            f"/v1/pet/{robot_id}/omni-heard",
            json={
                "native_turn": 0,
                "event_id": "omni_" + "d" * 12 + "_" + "e" * 20,
                "transcript": "A sentence without durable memory permission",
                "accepted_at_us": source_stamp_us,
                "audio_committed_at_us": source_stamp_us,
            },
        )
    assert response.status_code == (200 if live_context_enabled else 403)
    if live_context_enabled:
        assert response.json()["stored"] is False
        assert response.json()["retained_on_disk"] is False
        assert response.json()["ephemeral_context_added"] is True
    assert store.count(robot_id) == 0


@pytest.mark.parametrize("regrant", [False, True])
def test_live_asr_revoke_during_durable_write_retracts_ephemeral_receipt(
    settings, tmp_path, regrant,
):
    """An old voice/live grant cannot revive transient ASR on an ON/OFF/ON."""
    import time

    from desk_robot.attention import AttentionLedger
    from desk_robot.multimodal import CameraFrameHub

    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    settings.voice_transcript_memory_enabled = True
    settings.voice_vision_tools_enabled = True
    ids = [r.id for r in settings.robots]
    robot_id = ids[0]
    store = MemoryStore(tmp_path / "private", ids)
    hub = CameraFrameHub(ids)
    event_id = "omni_" + "a" * 12 + "_" + "8" * 20
    original = store.remember
    attention = AttentionLedger(ids)
    feedback = []
    original_generation = settings.camera_consent_generation

    def live_revoke_while_writing(*args, **kwargs):
        assert hub.heard_history[robot_id][-1][0] == event_id
        assert attention._state(robot_id).last_heard_id == event_id
        assert feedback == [robot_id]
        inserted = original(*args, **kwargs)
        settings.voice_vision_tools_enabled = False
        if regrant:
            settings.voice_vision_tools_enabled = True
        return inserted

    store.remember = live_revoke_while_writing
    app = FastAPI()
    app.state.runtime = SimpleNamespace(
        memory=store, multimodal=SimpleNamespace(hub=hub),
        attention=attention,
        pet=SimpleNamespace(observe_human_response=lambda rid, *_a, **_kw: feedback.append(rid)),
    )
    register_native_omni_routes(
        app, settings, authorize=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _robot_id: {},
    )
    source_stamp_us = time.monotonic_ns() // 1000
    with TestClient(app) as client:
        response = client.post(
            f"/v1/pet/{robot_id}/omni-heard",
            json={"native_turn": 0, "event_id": event_id, "transcript": "A fleeting live ASR cue",
                  "accepted_at_us": source_stamp_us,
                  "audio_committed_at_us": source_stamp_us},
        )
    assert response.status_code == 200
    assert response.json()["stored"] is True
    assert response.json()["ephemeral_context_added"] is False
    assert store.get_episode(robot_id, event_id) is not None
    assert not hub.heard_history[robot_id]
    assert not hub.interaction_timeline(robot_id, time.monotonic())
    assert attention.timeline(robot_id, time.monotonic()) == []
    assert feedback == [robot_id]
    assert settings.camera_consent_generation == original_generation + 1
    assert settings.voice_vision_tools_enabled is regrant


def test_native_asr_replay_after_four_display_slots_never_reenters_context(settings):
    """The actual authenticated route keeps ID replay apart from display TTL."""
    import time

    from desk_robot.multimodal import CameraFrameHub

    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = False
    settings.voice_transcript_memory_enabled = False
    robot_id = settings.robots[0].id
    hub = CameraFrameHub([robot_id])
    heard_calls = []
    app = FastAPI()
    app.state.runtime = SimpleNamespace(
        multimodal=SimpleNamespace(hub=hub),
        attention=SimpleNamespace(
            heard_is_current=lambda *_args: True,
            # The production attention ledger accepts fresh ASR with True.
            # A list.append-only mock returns None and falsely rejects it.
            heard=lambda *args, **kwargs: (heard_calls.append((args, kwargs)) or True),
        ),
        memory=None,
    )
    register_native_omni_routes(
        app, settings, authorize=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _robot_id: {},
    )
    ids = [f"omni_{index:012x}_{index:020x}" for index in range(1, 6)]
    route = f"/v1/pet/{robot_id}/omni-heard"
    with TestClient(app) as client:
        for index, event_id in enumerate(ids):
            source_stamp_us = time.monotonic_ns() // 1000
            response = client.post(
                route,
                json={
                    "native_turn": 0,
                    "event_id": event_id,
                    "transcript": f"Current turn {index}",
                    "accepted_at_us": source_stamp_us,
                    "audio_committed_at_us": source_stamp_us,
                },
            )
            assert response.status_code == 200
            assert response.json()["ephemeral_context_added"] is True
            assert response.json()["retained_on_disk"] is False
        # The first ID has already fallen out of the four displayed slots.
        assert [item[0] for item in hub.heard_history[robot_id]] == ids[1:]
        source_stamp_us = time.monotonic_ns() // 1000
        replay = client.post(
            route, json={
                "native_turn": 0,
                "event_id": ids[0],
                "transcript": "OLD REQUEST MUST NOT REENTER",
                "accepted_at_us": source_stamp_us,
                "audio_committed_at_us": source_stamp_us,
            },
        )
        assert replay.status_code == 200
        assert replay.json()["ephemeral_context_added"] is False
        assert replay.json()["stored"] is False
        # The voice path can drop live display context on reconnect without
        # renewing an already used source ID from an earlier session.
        hub.heard_history[robot_id].clear()
        source_stamp_us = time.monotonic_ns() // 1000
        again = client.post(
            route, json={
                "native_turn": 0,
                "event_id": ids[0],
                "transcript": "OLD REQUEST AFTER RESET",
                "accepted_at_us": source_stamp_us,
                "audio_committed_at_us": source_stamp_us,
            },
        )
        assert again.status_code == 200
        assert again.json()["ephemeral_context_added"] is False
    assert len(heard_calls) == 5
    assert not any(
        item["channel"] == "human_transcript"
        for item in hub.interaction_timeline(robot_id, time.monotonic())
    )


def test_native_asr_replay_capacity_fails_closed_and_is_per_pet():
    """A flood must not evict an in-window receipt or mix pet identities."""
    import time

    from desk_robot.multimodal import CameraFrameHub

    hub = CameraFrameHub(["robot-01", "robot-02"])
    now = time.monotonic()
    for index in range(1024):
        assert hub.remember_heard(
            "robot-01", f"receipt-{index}", f"Message {index}", now,
        )
    assert len(hub.heard_history["robot-01"]) == 4
    assert not hub.remember_heard(
        "robot-01", "receipt-1024", "Overflow must be dropped", now,
    )
    assert not hub.remember_heard(
        "robot-01", "receipt-0", "Replay must be dropped", now,
    )
    assert hub.remember_heard(
        "robot-02", "receipt-0", "Independent pet speech", now,
    )
    hub.clear("robot-01")
    assert not hub.remember_heard(
        "robot-01", "receipt-0", "Replay after clear", now,
    )


def test_native_asr_freshness_and_replay_preserve_the_live_slots(monkeypatch):
    from desk_robot import multimodal

    clock = [100.0, 100.0]
    monkeypatch.setattr(multimodal, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(multimodal, "continuous_monotonic", lambda: clock[1])
    hub = multimodal.CameraFrameHub(["pet", "peer"])
    assert hub.remember_heard("pet", "first", "No", 100)
    hub.discard_heard("pet", "deleted")
    for i in range(130):
        hub.discard_heard("pet", f"deleted-{i}")
    for i in range(4):
        assert hub.remember_heard("pet", f"live-{i}", "Yes", 100)
    before = list(hub.heard_history["pet"])
    assert not hub.remember_heard("pet", "stale", "No", 69)
    for delta in (29, 30, 31, 59, 60, 61, 89, 90):
        clock[:] = [100 + delta] * 2
        assert not hub.remember_heard("pet", "first", "No", clock[0])
        assert not hub.remember_heard("pet", "deleted", "No", clock[0])
        assert list(hub.heard_history["pet"]) == before
    assert hub.remember_heard("peer", "first", "Yes", clock[0])
    clock[:] = [191, 191]
    assert hub.remember_heard("pet", "first", "Genuinely new", clock[0])
    assert hub.interaction_timeline("pet", clock[0])
    clock[0] -= 1
    assert not hub.remember_heard("pet", "regression", "No", clock[0])
    clock[0] += 1
    clock[1] += 31
    assert not hub.interaction_timeline("pet", clock[0])
    assert not hub.remember_heard("pet", "first", "Duplicate after wake", clock[0])

    for i in range(1023):
        hub.discard_heard("pet", f"full-{i}")
    hub.discard_heard("pet", "overflow")
    clock[0] += 5
    hub.discard_heard("pet", "last")
    hub.discard_heard("pet", "first")
    assert hub.heard_revoked("pet", "first")
    assert list(hub.heard_history["pet"]) == before[1:]
    clock[0] += 90
    assert not hub.remember_heard("pet", "last", "No", clock[0])
    clock[0] += 1
    assert hub.remember_heard("pet", "new", "Yes", clock[0])


def test_only_fresh_joint_admissions_reach_feedback(settings, tmp_path, monkeypatch):
    from desk_robot import api_native_omni_routes, attention, config, multimodal

    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = True
    settings.voice_transcript_memory_enabled = True
    ids = [r.id for r in settings.robots]
    pet, peer = ids[:2]
    hub = multimodal.CameraFrameHub(ids)
    ledger = attention.AttentionLedger(ids)
    now = int(time.monotonic()) + 120
    continuous = now
    monkeypatch.setattr(multimodal, "continuous_monotonic", lambda: continuous)
    for owner in (api_native_omni_routes, attention, config, multimodal):
        monkeypatch.setattr(owner, "time", SimpleNamespace(monotonic=lambda: now))
    feedback = []
    runtime = SimpleNamespace(
        memory=MemoryStore(tmp_path / "private", ids), multimodal=SimpleNamespace(hub=hub),
        attention=ledger, _voice_turn_generations={pet: 1, peer: 1},
        pet=SimpleNamespace(observe_human_response=lambda rid, text, now: feedback.append(rid)),
    )
    app = FastAPI()
    app.state.runtime = runtime
    register_native_omni_routes(
        app, settings, authorize=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _robot_id: {},
    )

    def receipt(index, age=0):
        return {
            "native_turn": 0,
            "event_id": f"omni_aaaaaaaaaaaa_{index:020x}",
            "transcript": "Not now, leave me alone.",
            "accepted_at_us": (now - age) * 1_000_000,
            "audio_committed_at_us": (now - age) * 1_000_000,
            "voice_turn_generation": 1,
        }

    with TestClient(app) as client:
        def post(item, robot=pet):
            return client.post(f"/v1/pet/{robot}/omni-heard", json=item)

        for age in (91, 90, 89, 61, 60, 59, 31, 30, 29):
            response = post(receipt(age, age))
            if age > 90:
                assert response.status_code == 409
            else:
                assert response.status_code == 200 and response.json()["stored"]
                assert response.json()["ephemeral_context_added"] is (age <= 30)
        assert feedback == [pet, pet]
        # The 29s-old item does not get a new 30s/90s window on receipt.
        assert hub.interaction_timeline(pet, now)
        continuous += 2
        assert not hub.interaction_timeline(pet, now)
        assert ledger.timeline(pet, now, now_continuous=continuous)
        continuous += 60
        assert not ledger.timeline(pet, now, now_continuous=continuous)
        feedback.clear()
        assert not post(receipt(29, 29)).json()["ephemeral_context_added"]
        revoked = receipt(10)
        hub.discard_heard(pet, revoked["event_id"])
        assert not post(revoked).json()["ephemeral_context_added"]
        assert post({**receipt(11), "voice_turn_generation": 0}).status_code == 409
        for i in range(4):
            assert hub.remember_heard(pet, f"current-{i}", "Recent", now)
        before = list(hub.heard_history[pet])
        assert post({**receipt(12), "event_id": "invalid"}).status_code == 422
        refused = receipt(12)
        assert ledger.heard(pet, refused["event_id"], "Already accepted", now)
        assert not post(refused).json()["ephemeral_context_added"]
        assert list(hub.heard_history[pet]) == before
        for i in range(1024):
            hub.remember_heard(pet, f"fill-{i}", "Filler", now)
        assert not post(receipt(13)).json()["ephemeral_context_added"]
        assert not feedback
        assert post(revoked, peer).json()["ephemeral_context_added"]
        assert feedback == [peer]
        settings.voice_vision_tools_enabled = False
        history = post(receipt(14), peer)
        assert history.json()["stored"] and not history.json()["ephemeral_context_added"]
        now += 1
        settings.voice_vision_tools_enabled = True
        assert not post(receipt(15, 1), peer).json()["ephemeral_context_added"]
        runtime.attention = None
        assert post(receipt(16), peer).json()["ephemeral_context_added"]
        assert feedback == [peer]


def test_delayed_native_asr_post_cannot_relabel_prior_speech_as_new_vad(settings):
    """Source stamped before a newer VAD stays historical after FIFO delivery."""
    import time

    from desk_robot.attention import AttentionLedger
    from desk_robot.multimodal import CameraFrameHub

    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = False
    settings.voice_transcript_memory_enabled = False
    robot_id = settings.robots[0].id
    hub = CameraFrameHub([robot_id])
    attention = AttentionLedger([robot_id])
    app = FastAPI()
    app.state.runtime = SimpleNamespace(
        multimodal=SimpleNamespace(hub=hub), attention=attention, memory=None,
    )
    register_native_omni_routes(
        app, settings, authorize=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _robot_id: {},
    )
    # The old item passed the overlay's current-turn check and was queued.
    # Its source stamp must survive the queue, not become HTTP receipt time.
    old_source_us = time.monotonic_ns() // 1000
    time.sleep(0.005)
    attention.human_started(robot_id, time.monotonic())
    old_id = "omni_" + "a" * 12 + "_" + "a" * 20
    fresh_id = "omni_" + "b" * 12 + "_" + "b" * 20
    url = f"/v1/pet/{robot_id}/omni-heard"
    with TestClient(app) as client:
        delayed = client.post(url, json={
            "native_turn": 0,
            "event_id": old_id, "transcript": "Turn left from the old question",
            "accepted_at_us": time.monotonic_ns() // 1000,
            "audio_committed_at_us": old_source_us,
        })
        assert delayed.status_code == 200
        assert delayed.json()["ephemeral_context_added"] is False
        assert old_id not in [entry[0] for entry in hub.heard_history[robot_id]]
        assert "Turn left from the old question" not in str(
            attention.timeline(robot_id, time.monotonic())
        )

        # An older authenticated client with no source stamp is not
        # promoted to current live evidence just because HTTP arrived now.
        legacy = client.post(url, json={
            "native_turn": 0,
            "event_id": "omni_" + "c" * 12 + "_" + "c" * 20,
            "transcript": "Undated old words",
        })
        assert legacy.status_code == 200
        assert legacy.json()["ephemeral_context_added"] is False

        source_stamp_us = time.monotonic_ns() // 1000
        current = client.post(url, json={
            "native_turn": 0,
            "event_id": fresh_id, "transcript": "What is the temperature now?",
            "accepted_at_us": source_stamp_us,
            "audio_committed_at_us": source_stamp_us,
        })
        assert current.status_code == 200
        assert current.json()["ephemeral_context_added"] is True
        assert [entry[0] for entry in hub.heard_history[robot_id]] == [fresh_id]
        timeline = str(attention.timeline(robot_id, time.monotonic()))
        assert "What is the temperature now?" in timeline
        assert "Turn left from the old question" not in timeline


def test_native_durable_asr_requires_real_audio_commit_timestamp(settings, tmp_path):
    """Model completion alone cannot prove the microphone had consent."""
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = False
    settings.voice_memory_tools_enabled = True
    settings.voice_transcript_memory_enabled = True
    ids = [r.id for r in settings.robots]
    robot_id = ids[0]
    store = MemoryStore(tmp_path / "private", ids)
    app = FastAPI()
    app.state.runtime = SimpleNamespace(memory=store)
    register_native_omni_routes(
        app, settings, authorize=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _robot_id: {},
    )
    route = f"/v1/pet/{robot_id}/omni-heard"
    with TestClient(app) as client:
        accepted = time.monotonic_ns() // 1000
        unknown_audio = client.post(route, json={
            "native_turn": 0,
            "event_id": "omni_" + "a" * 12 + "_" + "b" * 20,
            "transcript": "Recorded before consent but decoded after",
            "accepted_at_us": accepted,
        })
        assert unknown_audio.status_code == 200
        assert unknown_audio.json()["retention_consent_enabled"] is True
        assert unknown_audio.json()["stored"] is False
        assert unknown_audio.json()["episode_persisted"] is False
        assert store.count(robot_id) == 0

        valid_at = time.monotonic_ns() // 1000
        current_audio = client.post(route, json={
            "native_turn": 0,
            "event_id": "omni_" + "c" * 12 + "_" + "d" * 20,
            "transcript": "Current source-confirmed human words",
            "accepted_at_us": valid_at,
            "audio_committed_at_us": valid_at,
        })
        assert current_audio.status_code == 200
        assert current_audio.json()["stored"] is True
        assert current_audio.json()["episode_persisted"] is True
        assert store.count(robot_id) == 1
        assert store.count(ids[1]) == 0


@pytest.mark.parametrize("end_kind", ["rollover", "disconnect"])
def test_omni_heard_rejects_stale_and_midwrite_disconnected_generation(
    settings, tmp_path, end_kind,
):
    """Voice session generation fencing rejects stale ASR before and during writes."""
    from desk_robot.multimodal import CameraFrameHub

    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = True
    settings.voice_transcript_memory_enabled = True
    ids = [r.id for r in settings.robots]
    robot_id = ids[0]
    store = MemoryStore(tmp_path / "private", ids)
    hub = CameraFrameHub(ids)
    runtime = SimpleNamespace(
        memory=store,
        multimodal=SimpleNamespace(hub=hub),
        attention=None,
        _voice_turn_generations={robot_id: 2},
    )
    app = FastAPI()
    app.state.runtime = runtime
    register_native_omni_routes(
        app, settings, authorize=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _robot_id: {},
    )
    url = f"/v1/pet/{robot_id}/omni-heard"
    stamp = time.monotonic_ns() // 1000
    with TestClient(app) as client:
        for extra in ({}, {"voice_turn_generation": 1}):
            resp = client.post(url, json={
                "native_turn": 0,
                "event_id": "omni_" + "d" * 12 + "_" + "a" * 20,
                "transcript": "Stale or missing session generation",
                "accepted_at_us": stamp,
                "audio_committed_at_us": stamp,
                **extra,
            })
            assert resp.status_code == 409
            assert store.count(robot_id) == 0
            assert not hub.heard_history[robot_id]

        # Session disconnect mid-write rolls back both SQLite and live hub context.
        orig_remember = store.remember
        midwrite_id = "omni_" + "e" * 12 + "_" + "b" * 20

        def end_session_while_writing(*args, **kwargs):
            ok = orig_remember(*args, **kwargs)
            if end_kind == "rollover":
                runtime._voice_turn_generations[robot_id] = 3
            else:
                runtime._voice_turn_generations = None
            return ok

        store.remember = end_session_while_writing
        raced = client.post(url, json={
            "native_turn": 0,
            "event_id": midwrite_id,
            "transcript": "Written while socket ended",
            "accepted_at_us": stamp,
            "audio_committed_at_us": stamp,
            "voice_turn_generation": 2,
        })
        assert raced.status_code == 409
        assert store.count(robot_id) == 0
        assert store.get_episode(robot_id, midwrite_id) is None
        assert not hub.heard_history[robot_id]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("be quiet for five minutes", 300.0),
        ("hey pip, be quiet for 5 minutes", 300.0),
        ("hush for half an hour", 1800.0),
        ("stop talking for 30 seconds", 30.0),
        ("shut up for five minutes", 300.0),
        ("shut up", None),
        ("shut up for five minutes?", None),
        ("please stay quiet for twenty-five mins", 1500.0),
        ("hey dot, be quiet for 5 minutes", None),
        ("be quiet", None),
        ("not now", None),
        ('"be quiet for 5 minutes"', None),
        ("I said be quiet for 5 minutes", None),
        ("be quiet for 5 minutes?", None),
        ("be quiet for 25 hours", None),
        ("be quiet for 0 minutes", None),
        ("be quiet for 5 minutes" + " " * 230 + "?", None),
        ("be quiet for 5 minutes" + " a" * 130, None),
    ],
)
def test_parse_timed_quiet_duration_s_boundaries(text, expected):
    from desk_robot.api_native_omni_routes import parse_timed_quiet_duration_s

    assert parse_timed_quiet_duration_s(text, robot_name="Pip", fleet_names=("Dot",)) == expected


@pytest.mark.parametrize("phrase", ["be quiet for 5 minutes", "shut up for five minutes"])
def test_omni_heard_sets_per_robot_timed_quiet_without_bid_or_transcript(
    settings, tmp_path, phrase,
):
    """#1245: /omni-heard sets per-robot timed quiet with no active bid and no raw transcript."""
    import json

    from desk_robot.conversation import Conversation
    from desk_robot.multimodal import CameraFrameHub
    from desk_robot.simulator import SimulatedChat, SimulatedSpeaker

    settings.mode = "hardware"
    settings.memory_dir = tmp_path / "private"
    settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = False
    settings.voice_transcript_memory_enabled = False
    ids = [r.id for r in settings.robots]
    robot_id, peer_id = ids[0], ids[1]
    store = MemoryStore(settings.memory_dir, ids)
    hub = CameraFrameHub(ids)
    conv = Conversation(settings, SimulatedChat(), SimulatedSpeaker())

    class AdmitAllAttention:
        def heard_is_current(self, _rid, _audio_at):
            return True

        def heard(self, _rid, _eid, _text, _audio_at, *, consent_generation, continuous_at):
            return True

        def discard_heard(self, _rid, _eid):
            pass

    app = FastAPI()
    app.state.runtime = SimpleNamespace(
        memory=store,
        multimodal=SimpleNamespace(hub=hub),
        attention=AdmitAllAttention(),
        conversation=conv,
        _voice_turn_generations={robot_id: 2},
    )
    register_native_omni_routes(
        app, settings, authorize=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _robot_id: {},
    )
    url = f"/v1/pet/{robot_id}/omni-heard"
    stamp = time.monotonic_ns() // 1000
    with TestClient(app) as client:
        for idx, text in enumerate((
            "be quiet",
            "not now",
            '"be quiet for 5 minutes"',
            f"hey {settings.robots[1].name}, be quiet for 5 minutes",
            '"shut up for five minutes"',
            f"hey {settings.robots[1].name}, shut up for five minutes",
        )):
            resp = client.post(url, json={
                "native_turn": 0,
                "event_id": f"omni_{'a' * 12}_{idx:020d}",
                "transcript": text,
                "accepted_at_us": stamp,
                "audio_committed_at_us": stamp,
                "voice_turn_generation": 2,
            })
            assert resp.status_code == 200
        assert not (settings.memory_dir / "timed_quiet.json").exists()
        assert conv.timed_quiet_active(robot_id) is False

        eid = "omni_" + "b" * 12 + "_" + "1" * 20
        ok = client.post(url, json={
            "native_turn": 0,
            "event_id": eid,
            "transcript": f"hey {settings.robots[0].name}, {phrase}",
            "accepted_at_us": stamp,
            "audio_committed_at_us": stamp,
            "voice_turn_generation": 2,
        })
        assert ok.status_code == 200
        assert conv.timed_quiet_active(robot_id) is True
        assert conv.timed_quiet_active(peer_id) is False
        persisted_path = settings.memory_dir / "timed_quiet.json"
        raw = persisted_path.read_text(encoding="utf-8")
        assert "quiet" not in raw.lower()
        assert "shut up" not in raw.lower()
        assert set(json.loads(raw)["by_robot"]) == {robot_id}
        first_expiry = conv._timed_quiet_by_robot[robot_id][0]
        # Replay of the same event_id after hub reset cannot extend expiry.
        hub.heard_history[robot_id].clear()
        reloaded = Conversation(settings, SimulatedChat(), SimulatedSpeaker())
        app.state.runtime.conversation = reloaded
        replay = client.post(url, json={
            "native_turn": 0,
            "event_id": eid,
            "transcript": f"hey {settings.robots[0].name}, be quiet for 10 minutes",
            "accepted_at_us": stamp,
            "audio_committed_at_us": stamp,
            "voice_turn_generation": 2,
        })
        assert replay.status_code == 200
        assert reloaded._timed_quiet_by_robot[robot_id][0] == first_expiry
        # Corrupt persisted state fails closed without 500 or un-quieting peers.
        persisted_path.write_text("{corrupt", encoding="utf-8")
        persisted_path.chmod(0o600)
        corrupt = Conversation(settings, SimulatedChat(), SimulatedSpeaker())
        app.state.runtime.conversation = corrupt
        during_corrupt = client.post(url, json={
            "native_turn": 0,
            "event_id": "omni_" + "c" * 12 + "_" + "2" * 20,
            "transcript": f"hey {settings.robots[0].name}, be quiet for 5 minutes",
            "accepted_at_us": stamp,
            "audio_committed_at_us": stamp,
            "voice_turn_generation": 2,
        })
        assert during_corrupt.status_code == 200
        assert persisted_path.read_text(encoding="utf-8") == "{corrupt"
        assert corrupt.timed_quiet_active(robot_id) is True
        assert corrupt.timed_quiet_active(peer_id) is True
