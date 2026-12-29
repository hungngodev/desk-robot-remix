"""Deterministic tests for SQLite standing intents, short-lived ideas, and ACT-R ranking."""

from __future__ import annotations

import pytest
from desk_robot.memory import MemoryStore, petrov_base_level_activation


def test_standing_intent_cas_lifecycle_and_ambiguous_reopen(tmp_path):
    root = tmp_path / "memory"
    t0 = 1_700_000_000.0
    store = MemoryStore(root, ["robot-01"])

    # armed -> claimed -> delivered (second claim while claimed or after delivered returns None)
    intent = store.create_standing_intent(
        "robot-01",
        "object_seen",
        "red keys",
        "Remind me where I left the red keys",
        deadline_at=t0 + 600.0,
        source_event_id="evt_keys_1",
        now=t0,
    )
    assert intent.state == "armed"

    claimed = store.claim_standing_intent(intent.id, "att-1", now=t0 + 5.0)
    assert claimed is not None and claimed.state == "claimed"
    assert store.claim_standing_intent(intent.id, "att-2", now=t0 + 6.0) is None

    # Pre-floor rollback: claimed -> armed (wrong attempt_id fails)
    assert store.release_standing_intent_claim(intent.id, "att-wrong", now=t0 + 7.0) is None
    rolled_back = store.release_standing_intent_claim(intent.id, "att-1", now=t0 + 8.0)
    assert rolled_back is not None and rolled_back.state == "armed"

    reclaimed = store.claim_standing_intent(intent.id, "att-3", now=t0 + 9.0)
    assert reclaimed is not None and reclaimed.state == "claimed"
    delivered = store.mark_standing_intent_delivered(intent.id, "att-3", now=t0 + 10.0)
    assert delivered is not None and delivered.state == "delivered"
    assert store.claim_standing_intent(intent.id, "att-4", now=t0 + 11.0) is None
    # Cannot cancel delivered intent.
    assert store.cancel_standing_intent(intent.id, now=t0 + 12.0) is None

    # Ambiguous delivery survives SQLite reopen; check-in succeeds at most once.
    amb = store.create_standing_intent(
        "robot-01", "timer", "tea", "Did you grab the tea?", now=t0,
    )
    assert store.claim_standing_intent(amb.id, "att-amb", now=t0 + 1.0) is not None
    marked = store.mark_standing_intent_ambiguous(amb.id, "att-amb", now=t0 + 2.0)
    assert marked is not None and marked.state == "ambiguous"

    reopened = MemoryStore(root, ["robot-01"])
    persisted = reopened.get_standing_intent(amb.id)
    assert persisted is not None and persisted.state == "ambiguous"
    assert reopened.reserve_standing_intent_checkin(persisted, now=t0 + 20.0) is not None
    assert reopened.reserve_standing_intent_checkin(persisted, now=t0 + 21.0) is None

    # cancel_standing_intent is terminal.
    canc = reopened.create_standing_intent("robot-01", "timer", "water", "Drink water", now=t0)
    canceled = reopened.cancel_standing_intent(canc.id, now=t0 + 1.0)
    assert canceled is not None and canceled.state == "canceled"
    assert reopened.claim_standing_intent(canc.id, "att-c", now=t0 + 2.0) is None

    # expire_due_intents marks overdue armed -> expired.
    due = reopened.create_standing_intent(
        "robot-01", "timer", " stretches", "Stretch break", deadline_at=t0 + 30.0, now=t0,
    )
    assert reopened.expire_due_intents("robot-01", now=t0 + 29.0) == 0
    assert reopened.expire_due_intents("robot-01", now=t0 + 30.0) == 1
    expired = reopened.get_standing_intent(due.id)
    assert expired is not None and expired.state == "expired"


def test_short_lived_ideas_persist_expire_dismiss_without_hardware_permission(tmp_path):
    root = tmp_path / "memory"
    t0 = 1_700_000_000.0
    store = MemoryStore(root, ["robot-01"])

    idea_keep = store.save_idea(
        "robot-01",
        "Check if mug moved near monitor",
        context_tags=("desk", "mug"),
        expires_at=t0 + 600.0,
        source_event_id="evt_mug_1",
        now=t0,
    )
    idea_dismiss = store.save_idea(
        "robot-01",
        "Mention battery once idle",
        context_tags=("battery",),
        expires_at=t0 + 600.0,
        now=t0,
    )
    assert not hasattr(idea_keep, "motor_authorized")
    assert not hasattr(idea_keep, "pickup_authorized")

    # Persists across SQLite reopen.
    reopened = MemoryStore(root, ["robot-01"])
    active = reopened.list_active_ideas("robot-01", now=t0 + 10.0)
    assert {item.id for item in active} == {idea_keep.id, idea_dismiss.id}

    dismissed = reopened.dismiss_idea(idea_dismiss.id, now=t0 + 20.0)
    assert dismissed is not None and dismissed.state == "dismissed"
    assert reopened.dismiss_idea(idea_dismiss.id, now=t0 + 21.0) is None
    assert [i.id for i in reopened.list_active_ideas("robot-01", now=t0 + 22.0)] == [idea_keep.id]

    assert reopened.expire_ideas("robot-01", now=t0 + 600.0) == 1
    assert reopened.list_active_ideas("robot-01", now=t0 + 601.0) == []


def test_actr_petrov_ranking_numbered_locations_tombstone_and_linked_forgetting(
    tmp_path, monkeypatch,
):
    root = tmp_path / "memory"
    now = 1_700_000_000.0
    day = 86_400.0
    monkeypatch.setattr("desk_robot.memory.time.time", lambda: now)

    # Pure math check: recurring 20-day habit outscores equal-age or 6-day 1-off sighting.
    habit_score = petrov_base_level_activation(
        created_at=now - 20 * day,
        last_access_at=now - 1 * day,
        access_count=20,
        now=now,
    )
    oneoff_score = petrov_base_level_activation(
        created_at=now - 6 * day,
        last_access_at=now - 6 * day,
        access_count=1,
        now=now,
    )
    assert habit_score > oneoff_score

    # End-to-end SQLite search ranking check with equal BM25 summary relevance.
    store = MemoryStore(root, ["robot-01"])
    assert store.remember(
        "robot-01", "evt_habit", "Keys sit beside the brass coaster on the desk",
        kind="vision_event", source_robot="robot-01", witnessed=True,
        observed_at=now - 20 * day, confidence=0.8,
    )
    assert store.remember(
        "robot-01", "evt_oneoff", "Keys sit beside the brass coaster on the desk",
        kind="vision_event", source_robot="robot-01", witnessed=True,
        observed_at=now - 6 * day, confidence=0.8,
    )
    with store._connect("robot-01") as db:
        db.execute(
            "UPDATE memories SET last_access_at=?, access_count=? WHERE event_id='evt_habit'",
            (now - 1 * day, 20),
        )
        db.execute(
            "UPDATE memories SET last_access_at=?, access_count=1 WHERE event_id='evt_oneoff'",
            (now - 6 * day,),
        )
    ranked = store.search("robot-01", "keys brass coaster desk", limit=2)
    assert [m.event_id for m in ranked] == ["evt_habit", "evt_oneoff"]

    # Numbered locations remain exact: drawer 1 must never match drawer 10.
    assert store.remember(
        "robot-01", "evt_d1", "Spare cable stored inside drawer 1",
        kind="vision_event", source_robot="robot-01", witnessed=True,
        observed_at=now - 60,
    )
    assert store.remember(
        "robot-01", "evt_d10", "Spare cable stored inside drawer 10",
        kind="vision_event", source_robot="robot-01", witnessed=True,
        observed_at=now - 30,
    )
    d1 = store.search("robot-01", "drawer 1", limit=5)
    d10 = store.search("robot-01", "drawer 10", limit=5)
    assert [m.event_id for m in d1] == ["evt_d1"]
    assert [m.event_id for m in d10] == ["evt_d10"]

    # Tombstone blocks late replay and linked writes for a forgotten event_id.
    assert store.forget_episode("robot-01", "evt_d1") is True
    assert store.remember(
        "robot-01", "evt_d1", "Late replayed drawer 1 cable",
        kind="vision_event", source_robot="robot-01", witnessed=True,
        observed_at=now,
    ) is False
    assert store.get_episode("robot-01", "evt_d1") is None
    with pytest.raises(ValueError, match="forgotten"):
        store.save_idea("robot-01", "Late idea", source_event_id="evt_d1", now=now)
    with pytest.raises(ValueError, match="forgotten"):
        store.create_standing_intent(
            "robot-01", "reminder", "cable", "Late reminder",
            source_event_id="evt_d1", now=now,
        )
    with pytest.raises(ValueError, match="forgotten"):
        store.record_outcome(
            "robot-01", event_id="evt_d1", chosen_action="recall", outcome="answered",
            cue="late cue", now=now,
        )

    # Linked forgetting purges ideas, standing intents, projects, and outcome cues/feedback.
    store.save_idea(
        "robot-01", "Follow up on drawer 1", source_event_id="evt_linked_1", now=now,
    )
    store.create_standing_intent(
        "robot-01", "reminder", "cable", "Check drawer 1 cable",
        source_event_id="evt_linked_1", now=now,
    )
    store.create_project(
        "robot-01", "Cable game", "Track drawer cables",
        source_event_id="evt_linked_1", now=now,
    )
    store.record_outcome(
        "robot-01",
        event_id="evt_linked_1",
        chosen_action="recall",
        outcome="answered",
        cue="drawer 1 cable",
        now=now,
    )
    store.attach_outcome_feedback("robot-01", "evt_linked_1", "wrong drawer")
    purged = store.forget_linked_context("robot-01", event_ids=("evt_linked_1",))
    assert purged == {
        "ideas_deleted": 1,
        "intents_removed": 1,
        "projects_deleted": 1,
        "outcomes_cleared": 1,
    }
    assert store.list_active_ideas("robot-01", now=now) == []
    assert store.list_standing_intents("robot-01") == []
    assert store.list_projects("robot-01") == []
    outcomes = store.list_outcomes("robot-01", since_days=7.0, now=now)
    assert len(outcomes) == 1
    assert outcomes[0].cue == ""
    assert outcomes[0].feedback is None
