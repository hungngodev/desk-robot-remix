"""Authenticated episode edits remain ordered across delayed SQLite workers."""

import time
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event

import pytest
from desk_robot.api import create_app
from desk_robot.memory import (
    EpisodeMemoryMutationSuperseded,
    MemoryStore,
)
from desk_robot.runtime import Runtime
from fastapi.testclient import TestClient


def _remember(store, robot_id, event_id):
    assert store.remember(
        robot_id, event_id, "A silver key appeared", kind="key",
        source_robot=robot_id, witnessed=True,
        observed_at=1234.5, confidence=0.75,
    )


def test_episode_mutation_tokens_are_durable_private_and_checked(tmp_path):
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    _remember(store, "robot-01", "shared_id")
    _remember(store, "robot-02", "shared_id")
    early = store.reserve_episode_mutation("robot-01", "shared_id", "first")
    newer = store.reserve_episode_mutation("robot-01", "shared_id", "final")
    assert newer > early
    assert store.correct_episode(
        "robot-01", "shared_id", "final", mutation_generation=newer,
    )
    with pytest.raises(EpisodeMemoryMutationSuperseded):
        store.correct_episode(
            "robot-01", "shared_id", "first", mutation_generation=early,
        )
    assert store.recent("robot-01")[0].summary == "final"
    assert store.recent("robot-02")[0].summary == "A silver key appeared"
    assert MemoryStore(tmp_path, ["robot-01", "robot-02"]).recent(
        "robot-01"
    )[0].summary == "final"

    for invalid in (0, -1, True, 3.5, "3"):
        with pytest.raises(ValueError, match="generation"):
            store.correct_episode(
                "robot-01", "shared_id", "bad", mutation_generation=invalid,
            )
    with pytest.raises(ValueError, match="Bounded"):
        store.reserve_episode_mutation("robot-01", "shared_id", "\x00")
    old = store.reserve_episode_mutation("robot-01", "shared_id", "old")
    # An internal safety cleanup must retire pending HTTP patch generations.
    assert store.forget_episode("robot-01", "shared_id")
    with pytest.raises(EpisodeMemoryMutationSuperseded):
        store.correct_episode(
            "robot-01", "shared_id", "old", mutation_generation=old,
        )
    assert not store.remember(
        "robot-01", "shared_id", "resurrection", kind="key",
        source_robot="robot-01", witnessed=True,
    )
    assert store.count("robot-02") == 1


@pytest.mark.parametrize("newer_action", ["patch", "delete"])
def test_authenticated_episode_mutation_rejects_stale_patch(
    settings, tokens, tmp_path, monkeypatch, newer_action,
):
    settings.memory_dir = tmp_path
    headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    records_path = "/v1/pet/robot-01/memories"
    target = f"{records_path}/slow_episode"
    peer = "/v1/pet/robot-02/memories/slow_episode"
    started, release = Event(), Event()

    with TestClient(create_app(settings)) as client:
        store = client.app.state.runtime.memory
        _remember(store, "robot-01", "slow_episode")
        _remember(store, "robot-02", "slow_episode")
        original_row = next(
            row for row in client.get(records_path, headers=headers).json()["records"]
            if row["event_id"] == "slow_episode"
        )
        assert "operator_edited" not in original_row
        original = store.correct_episode

        def delayed_patch(robot_id, event_id, summary, *, mutation_generation=None):
            if robot_id == "robot-01" and summary == "old request":
                started.set()
                assert release.wait(timeout=8), "Old PATCH never released"
            return original(
                robot_id, event_id, summary,
                mutation_generation=mutation_generation,
            )

        monkeypatch.setattr(store, "correct_episode", delayed_patch)
        with ThreadPoolExecutor(max_workers=1) as pool:
            old = pool.submit(
                client.patch, target, headers=headers,
                json={"summary": "old request"},
            )
            try:
                assert started.wait(timeout=8), "Old PATCH not dispatched"
                assert client.patch(
                    peer, headers=headers, json={"summary": "independent peer"},
                ).status_code == 200
                if newer_action == "patch":
                    newer = client.patch(
                        target, headers=headers, json={"summary": "final request"},
                    )
                    assert newer.status_code == 200
                    assert newer.json()["corrected"] is True
                else:
                    newer = client.delete(target, headers=headers)
                    assert newer.status_code == 200
                    assert newer.json()["removed"] is True
            finally:
                release.set()
            assert old.result(timeout=8).status_code == 409

        listed = client.get(records_path, headers=headers).json()["records"]
        if newer_action == "patch":
            corrected_row = next(r for r in listed if r["event_id"] == "slow_episode")
            assert corrected_row == {
                **original_row, "summary": "final request", "operator_edited": True,
            }
            assert store.search("robot-01", "final")
            assert not store.search("robot-01", "old")
        else:
            assert not any(r["event_id"] == "slow_episode" for r in listed)
            assert store.search("robot-01", "silver") == []
        assert store.recent("robot-02")[0].summary == "independent peer"

    reopened = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    actual = reopened.get_episode("robot-01", "slow_episode")
    if newer_action == "patch":
        assert actual is not None and actual.summary == "final request"
    else:
        assert actual is None
    assert reopened.get_episode("robot-02", "slow_episode").summary == "independent peer"


@contextmanager
def _after_commit(client, monkeypatch, path, payload):
    """Pause the first optional insert while required operator edits can still run."""
    runtime = client.app.state.runtime
    remember = runtime.memory.remember
    committed, resume = Event(), Event()
    row = []

    def pause(robot, event_id, summary, **kwargs):
        added = remember(robot, event_id, summary, **kwargs)
        if added and robot == "robot-01" and not row:
            row.append((event_id, summary))
            committed.set()
            assert resume.wait(8)
        return added

    monkeypatch.setattr(runtime.memory, "remember", pause)
    with ThreadPoolExecutor(1) as pool:
        post = pool.submit(client.post, path, json=payload)
        try:
            assert committed.wait(8)
            yield post, *row[0]
        finally:
            resume.set()
    # The group task may be cancelled while its SQLite worker still owns cleanup.
    client.portal.call(runtime.memory_admission.drain)


@pytest.mark.parametrize("action", ["edit", "reaffirm", "unrelated", "delete", "normal"])
def test_group_cleanup_only_retracts_its_untouched_insert(settings, tokens, monkeypatch, action):
    auth = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    base = "/v1/pet/robot-01/memories/"
    with TestClient(create_app(settings), headers=auth) as client:
        store = client.app.state.runtime.memory
        _remember(store, "robot-01", "book")
        body = {"robot_ids": ["robot-01", "robot-02"], "topic": "Books", "utterances": 2}
        with _after_commit(client, monkeypatch, "/v1/conversation", body) as (post, event, text):
            if action in ("edit", "reaffirm"):
                value = "Corrected line" if action == "edit" else text
                patch = client.patch(base + event, json={"summary": value})
                assert patch.json()["corrected"] is (action == "edit")
            if action in ("reaffirm", "unrelated"):
                # Same invalidation, same group text, different ownership.
                assert client.patch(base + "book", json={"summary": "A book"}).json()["corrected"]
            if action == "delete":
                assert client.delete(base + event).json()["removed"]

        try:
            assert post.result().status_code == 200
        except CancelledError:
            assert action != "normal"
        current = store.get_episode("robot-01", event)
        if action in ("unrelated", "delete"):
            assert current is None
            assert not store.remember(
                "robot-01", event, text, kind="own_utterance", source_robot="robot-01",
                witnessed=True,
            )
        else:
            assert current is not None
            assert current.summary == ("Corrected line" if action == "edit" else text)


@pytest.mark.parametrize("edit,rollover", [(True, True), (True, False), (False, True)])
def test_voice_rollover_preserves_acknowledged_transcript_in_recall(
    settings, tokens, monkeypatch, edit, rollover,
):
    # Serve the native route with a simulated runtime, not a device or model.
    runtime = Runtime(settings)
    api_settings = settings.model_copy()
    api_settings.mode = "hardware"
    api_settings.voice_memory_tools_enabled = True
    api_settings.voice_transcript_memory_enabled = True
    auth = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    base = "/v1/pet/robot-01"

    def heard(index, text):
        now = time.monotonic_ns() // 1000
        return {
            "native_turn": 0,
            "event_id": f"omni_aaaaaaaaaaaa_{index:020d}", "transcript": text,
            "audio_committed_at_us": now, "accepted_at_us": now, "voice_turn_generation": 2,
        }

    with TestClient(create_app(api_settings, runtime=runtime), headers=auth) as client:
        client.portal.call(runtime._on_voice_generations, {"robot-01": 2})
        route = base + "/omni-heard"
        first = client.post(route, json=heard(1, "The violin is in the hall."))
        assert first.json()["stored"]
        second = heard(2, "I moved the violin to the den.")
        correction = "I moved the violin to the study."
        with _after_commit(client, monkeypatch, route, second) as (post, event, _):
            if edit:
                patch = client.patch(base + "/memories/" + event, json={"summary": correction})
                assert patch.json()["corrected"]
            if rollover:
                client.portal.call(runtime._on_voice_generations, {"robot-01": 3})
        assert post.result().status_code == (409 if rollover else 200)
        reply = client.get(
            base + "/voice-context", params={"query": "What do you remember about my violin?"},
        )
        memories = [row["summary"] for row in reply.json()["memories"]]
        assert memories == ([correction] if edit else []) + [
            "Someone spoke (uncertain ASR): The violin is in the hall."
        ]


def test_late_rollback_cannot_claim_a_replacement_or_a_peer_relay(tmp_path):
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    original, replacement = "a" * 32, "b" * 32
    _remember(store, "robot-01", "same_id")
    args = ("robot-02", "same_id")
    peer = {"kind": "peer_utterance", "source_robot": "robot-01", "witnessed": False}
    # An absent row must not acquire a replay fence. The two receipt namespaces
    # cannot retract each other even if their random digits happen to coincide.
    assert not store.forget_episode(*args, if_insert_token=original)
    with pytest.raises(ValueError):
        store.remember(*args, "Hello", relay_token=original, insert_token=replacement, **peer)
    assert store.remember(*args, "Hello", relay_token=original, **peer)
    assert not store.forget_episode(*args, if_insert_token=original)
    assert store.retract_peer_copy(*args, original)
    assert store.remember(*args, "Hello", insert_token=replacement, **peer)
    assert not store.retract_peer_copy(*args, replacement)
    pending = store.reserve_episode_mutation(*args, "Edited")
    assert not store.forget_episode(*args, if_insert_token=original)
    assert store.correct_episode(*args, "Edited", mutation_generation=pending)
    assert not store.forget_episode(*args, if_insert_token=replacement)
    assert store.forget_episode(*args)
    assert not store.remember(*args, "Hello", insert_token=original, **peer)
    assert store.get_episode("robot-01", "same_id").summary == "A silver key appeared"
