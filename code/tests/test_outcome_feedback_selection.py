"""Operator feedback selects one current outcome before learning from it."""

import asyncio
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import desk_robot.memory as memory_module
import pytest
from desk_robot.api import create_app
from desk_robot.memory import MemoryStore, MemoryWriteSealed
from desk_robot.pet_brain import load_effective_behavior
from desk_robot.proactive_brain import BrainDecision
from desk_robot.simulator import SimulatedSpeaker
from fastapi.testclient import TestClient
from test_memory_tombstone_budget import read_fence
from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens

_RID = "robot-01"
_PET = f"/v1/pet/{_RID}"


@pytest.fixture
def feedback_app(tmp_path, monkeypatch):
    op, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path, two_pets=True)
    settings.pet_autostart_enabled = False
    return create_app(settings), {"Authorization": f"Bearer {op}"}


def _signal(memory, robot_id=_RID):
    return next((h.value for h in memory.list_habits(robot_id) if h.key == "feedback_signal"), None)


@pytest.mark.parametrize("select_outcome", [False, True])
async def test_actual_interruption_can_be_annotated_without_learning(feedback_app, select_outcome):
    app, auth = feedback_app
    entered, release = asyncio.Event(), asyncio.Event()
    event_id = "old-interrupted-turn"

    class Planner:
        async def decide(self, context, tools, *, turn_generation=0):
            if context["text"] == "Review my first task":
                entered.set()
                await release.wait()
            return BrainDecision(action="silence", turn_generation=turn_generation)

    async with _open_app(app) as (rt, client):
        rt.conversation.chat = Planner()
        old = asyncio.create_task(client.post(
            f"{_PET}/turn", headers=auth,
            json={"text": "Review my first task", "event_id": event_id},
        ))
        try:
            async with asyncio.timeout(5):
                await entered.wait()
                new = await client.post(
                    f"{_PET}/turn", headers=auth, json={"text": "Never mind, change task"},
                )
                assert new.status_code == 200
                release.set()
                assert (await old).json()["action"] == "silence"
        finally:
            if not old.done():
                old.cancel()
                await asyncio.gather(old, return_exceptions=True)
        [row] = [r for r in rt.memory.list_outcomes(_RID) if r.event_id == event_id]
        assert row.outcome == "cancelled_barge_in"
        payload = {"event_id": event_id, "feedback": "Helpful"}
        if select_outcome:
            payload["outcome_id"] = row.id
        result = await client.post(f"{_PET}/feedback", headers=auth, json=payload)
        assert result.status_code == 200 and result.json()["updated"] == 1
        assert _signal(rt.memory) is None
        assert result.json()["outcome_id"] == row.id
        assert rt.memory.get_outcome(_RID, row.id).feedback == "Helpful"


@pytest.mark.parametrize(("select_outcome", "feedback", "signal"), [
    (False, "Helpful", "positive"), (True, "Not helpful", "negative"),
    (True, "Thanks.", "positive"),
    (True, "No thanks.", "negative"),
    (True, "No, thanks.", "negative"),
    (True, "Rất hữu ích.", "positive"), (False, "Không hữu ích.", "negative"),
    (True, "Tôi chưa có ý kiến.", None), (True, "Cái này hay xảy ra.", None),
    (False, "Hữu ích không?", None), (True, "Không hay lắm.", "negative"),
    (False, "Bad time.", "timing_negative"), (True, "Not now", "timing_negative"),
    (True, "I don't like this timing", "timing_negative"), (False, "I liked it less", "negative"),
    (False, "Not a bad time.", None), (True, "I did not like the joke.", "negative"),
    (True, "I don’t like that game.", "negative"), (False, "I liked that idea.", "positive"),
    (True, "I don't like when you interrupt", None), (False, "Would I like it?", None),
])
async def test_completed_simulated_reply_preserves_feedback_learning(
    feedback_app, select_outcome, feedback, signal,
):
    app, auth = feedback_app
    event_id = "completed-turn"

    prompts = []

    class Planner:
        async def decide(self, context, tools, *, turn_generation=0):
            prompts.append(context)
            return BrainDecision(
                action="speak", text="I can help with that.", turn_generation=turn_generation,
            )

    async with _open_app(app) as (rt, client):
        rt.conversation.chat = Planner()
        speaker = SimulatedSpeaker(confirm_playback=True)
        rt.conversation.speaker = speaker
        result = await client.post(
            f"{_PET}/turn", headers=auth, json={"text": "Please help", "event_id": event_id},
        )
        assert result.status_code == 200 and result.json()["action"] == "speak"
        assert speaker.spoken == [(_RID, "I can help with that.")]
        [row] = [r for r in rt.memory.list_outcomes(_RID) if r.event_id == event_id]
        assert row.outcome == "spoken_confirmed"
        payload = {"event_id": event_id, "feedback": feedback}
        if select_outcome:
            payload["outcome_id"] = row.id
        result = await client.post(f"{_PET}/feedback", headers=auth, json=payload)
        assert result.status_code == 200 and result.json()["updated"] == 1
        assert rt.memory.get_outcome(_RID, row.id).feedback == feedback
        expected = {"signal": signal, "event_id": event_id} if signal else None
        assert _signal(rt.memory) == expected

        followup = await client.post(
            f"{_PET}/turn", headers=auth, json={"text": "Any ideas?", "event_id": "followup"},
        )
        assert followup.status_code == 200 and len(prompts) == 2
        habits = prompts[-1].get("habits", ())
        learned = [h["value"] for h in habits if h["key"] == "feedback_signal"]
        assert learned == ([expected] if expected else [])


async def test_feedback_requires_selected_effect_but_keeps_operator_annotation(feedback_app):
    app, auth = feedback_app
    async with _open_app(app) as (rt, client):
        mem = rt.memory
        ev = "two-effects"
        muted = mem.record_outcome(
            _RID, event_id=ev, cue="Speech", chosen_action="speak", outcome="suppressed",
        )
        displayed = mem.record_outcome(
            _RID, event_id=ev, cue="Expression", chosen_action="express", outcome="displayed",
        )
        submitted = mem.record_outcome(
            _RID, event_id=ev, cue="Sent speech", chosen_action="speak", outcome="spoken",
        )
        other = mem.record_outcome(
            "robot-02", event_id=ev, cue="Speech", chosen_action="speak",
            outcome="spoken_confirmed",
        )

        async def submit(outcome_id=None, feedback="Helpful"):
            payload = {"event_id": ev, "feedback": feedback}
            if outcome_id is not None:
                payload["outcome_id"] = outcome_id
            return await client.post(f"{_PET}/feedback", headers=auth, json=payload)

        conflict = await submit()
        assert conflict.status_code == 422 and "outcome_id" in conflict.json()["detail"]
        assert mem.get_outcome(_RID, muted.id).feedback is None
        assert mem.get_outcome(_RID, displayed.id).feedback is None
        assert _signal(mem) is None
        assert (await submit(other.id)).json()["updated"] == 0
        assert mem.get_outcome("robot-02", other.id).feedback is None

        assert (await submit(muted.id)).json()["updated"] == 1
        assert mem.get_outcome(_RID, muted.id).feedback == "Helpful"
        assert mem.get_outcome(_RID, displayed.id).feedback is None
        assert _signal(mem) is None
        assert (await submit(submitted.id)).json()["updated"] == 1
        assert mem.get_outcome(_RID, submitted.id).feedback == "Helpful"
        assert _signal(mem) is None
        assert (await submit(displayed.id, "Not helpful")).json()["updated"] == 1
        assert mem.get_outcome(_RID, muted.id).feedback == "Helpful"
        assert mem.get_outcome(_RID, displayed.id).feedback == "Not helpful"
        assert _signal(mem) == {"signal": "negative", "event_id": ev}


@pytest.mark.parametrize(("text", "topic"), [
    ("Not right now", None), ("Wrong moment", None),
    ("Great suggestion, wrong moment", "positive"),
    ("Helpful, but badly timed", "positive"), ("Not helpful, bad timing", "negative"),
    ("Hay lắm, nhưng sai thời điểm.", "positive"),
    ("I like it, but not now.", "positive"), ("I didn't like this, bad time.", "negative"),
    ("Helpful, nhưng không đúng lúc.", "positive"),
    ("Không hữu ích, bad timing.", "negative"), ("Sai thời điểm.", None),
])
def test_timing_is_distinct_from_usefulness(tmp_path, text, topic):
    store = MemoryStore(tmp_path, [_RID])
    store.record_outcome(
        _RID, event_id="art", cue="art", chosen_action="speak", outcome="spoken_confirmed",
    )
    store.attach_outcome_feedback(_RID, "art", text)
    learned = _signal(MemoryStore(tmp_path, [_RID]))
    assert learned["signal"] == "timing_negative"
    assert learned.get("topic") == topic


@pytest.mark.parametrize(("text", "expected"), [
    ("Perfect timing", {"signal": "timing_positive"}),
    ("I didn't like that idea. Good timing.", {"signal": "timing_positive", "topic": "negative"}),
    ("Good timing. I didn't like that idea.", {"signal": "timing_positive", "topic": "negative"}),
    ("I liked that idea. Wrong moment.", {"signal": "timing_negative", "topic": "positive"}),
    ("Wrong moment. I liked that idea.", {"signal": "timing_negative", "topic": "positive"}),
    ("Helpful, and it was the right time.", {"signal": "timing_positive", "topic": "positive"}),
    ("Helpful, but it was not the right time.", {"signal": "timing_negative", "topic": "positive"}),
    ("Helpful, but it wasn't the right time.", {"signal": "timing_negative", "topic": "positive"}),
    ("Helpful, wasn’t the right moment.", {"signal": "timing_negative", "topic": "positive"}),
    ("That isn’t good timing.", {"signal": "timing_negative"}),
    ("Helpful, but it wasn’t a bad time.", {"signal": "positive"}),
    ("Well-timed, but not useful.", {"signal": "timing_positive", "topic": "negative"}),
    ("Not the right moment, great idea.", {"signal": "timing_negative", "topic": "positive"}),
    ("Not good timing", {"signal": "timing_negative"}),
])
def test_timing_feedback_is_independent_of_the_topic(tmp_path, text, expected):
    store = MemoryStore(tmp_path, [_RID])
    yesterday = time.time() - 86400
    profile = store.save_behavior_revision(
        _RID, 0, character="A thoughtful gardener.", preferences=["Short replies."], now=yesterday,
    )
    row = store.record_outcome(
        _RID, revision=profile.revision, event_id="art", cue="art",
        chosen_action="speak", outcome="spoken_confirmed", now=yesterday,
    )
    store.attach_outcome_feedback(_RID, "art", text, now=yesterday)
    advice = {**expected, "event_id": "art"}
    reopened = MemoryStore(tmp_path, [_RID])
    assert _signal(reopened) == advice
    assert reopened.feedback_source_event(_RID, advice) == "art"
    assert reopened.get_outcome(_RID, row.id).feedback == text
    assert reopened.get_effective_behavior(_RID) == profile

    revised = reopened.save_behavior_revision(
        _RID, profile.revision, character="A curious cloud watcher.",
        preferences=profile.preferences,
    )
    revised_store = MemoryStore(tmp_path, [_RID])
    assert _signal(revised_store) == advice
    assert revised_store.get_effective_behavior(_RID) == revised
    revised_store.reset_habits(_RID)

    reset = MemoryStore(tmp_path, [_RID])
    assert _signal(reset) is None
    assert reset.feedback_source_event(_RID, advice) is None
    assert reset.get_outcome(_RID, row.id).feedback == text
    assert reset.get_effective_behavior(_RID) == revised


@pytest.mark.parametrize("correction", ["Not helpful", "Good timing, but not helpful"])
async def test_timing_praise_does_not_mask_a_reversed_rating(feedback_app, correction):
    app, auth = feedback_app
    prompts = []

    class Planner:
        async def decide(self, context, tools, *, turn_generation=0):
            prompts.append(context)
            return BrainDecision(action="silence", turn_generation=turn_generation)

    async with _open_app(app) as (rt, client):
        row = rt.memory.record_outcome(
            _RID, event_id="sketch", cue="art", chosen_action="express", outcome="displayed",
        )
        for text in ("Helpful", correction):
            result = await client.post(f"{_PET}/feedback", headers=auth, json={
                "event_id": row.event_id, "outcome_id": row.id, "feedback": text,
            })
            assert result.raise_for_status().json()["updated"] == 1
            if text == "Helpful":
                assert _signal(rt.memory)["signal"] == "positive"

        rt.conversation.chat = Planner()
        followup = await client.post(
            f"{_PET}/turn", headers=auth, json={"text": "Any ideas?", "event_id": "followup"},
        )
        assert followup.status_code == 200
        root = rt.memory.root

    reopened = MemoryStore(root, [_RID])
    assert reopened.get_outcome(_RID, row.id).feedback == correction
    prompt, = prompts
    advice, = [h["value"] for h in prompt["habits"] if h["key"] == "feedback_signal"]
    assert advice == _signal(reopened)
    assert advice.get("topic", advice["signal"]) == "negative"


@pytest.mark.parametrize("change", ["withdraw", "reverse", "sibling"])
def test_upgrade_identifies_a_single_rated_sibling(tmp_path, change):
    store = MemoryStore(tmp_path, [_RID])
    event = "legacy-reply"
    store.remember(_RID, event, "Game", source_robot=_RID, witnessed=True, kind="user_statement")

    def record():
        return store.record_outcome(
            _RID, event_id=event, cue="face", chosen_action="express", outcome="displayed",
        )

    def rate(row, text):
        _, teach = store.attach_outcome_feedback(_RID, event, text, outcome_id=row.id)
        if teach:
            store.save_feedback_fact(_RID, event, row.id, text, 0)

    first, sibling = record(), record()
    rate(first, "Helpful")
    with store._connect(_RID) as db:
        db.execute("ALTER TABLE learned_habits DROP COLUMN source_outcome_id")
        db.execute("ALTER TABLE semantic_fact_sources DROP COLUMN source_outcome_id")
    store = MemoryStore(tmp_path, [_RID])
    if change == "sibling":
        rate(sibling, "Helpful")
        rate(sibling, "Withdraw my rating")
    else:
        rate(first, "Not helpful" if change == "reverse" else "Withdraw my rating")
    reopened = MemoryStore(tmp_path, [_RID])
    actual = [f.value for f in reopened.active_semantic_facts(_RID, predicate="operator_feedback")]
    assert actual == {"withdraw": [], "reverse": ["Not helpful"], "sibling": ["Helpful"]}[change]
    if change == "withdraw":
        assert _signal(reopened) is None


@pytest.mark.parametrize("other", ["Helpful", "Not helpful"])
@pytest.mark.parametrize("reverse", [False, True])
def test_legacy_advice_survives_only_with_a_supporting_rating(tmp_path, other, reverse):
    store = MemoryStore(tmp_path, [_RID])
    event = "legacy-two"
    store.remember(_RID, event, "Game", source_robot=_RID, witnessed=True, kind="user_statement")
    replies = [
        store.record_outcome(
            _RID, event_id=event, cue="face", chosen_action="express", outcome="displayed",
        ).id for _ in range(2)
    ]
    # The previous schema kept the first fact but the last habit for an event.
    store.attach_outcome_feedback(_RID, event, "Helpful", outcome_id=replies[0])
    store.save_feedback_fact(_RID, event, replies[0], "Helpful", 0)
    store.attach_outcome_feedback(_RID, event, other, outcome_id=replies[1])
    with store._connect(_RID) as db:
        db.execute("ALTER TABLE learned_habits DROP COLUMN source_outcome_id")
        db.execute("ALTER TABLE semantic_fact_sources DROP COLUMN source_outcome_id")
    if reverse:
        replies.reverse()
    for i, reply in enumerate(replies):
        store = MemoryStore(tmp_path, [_RID])
        store.attach_outcome_feedback(_RID, event, "Withdraw my rating", outcome_id=reply)
        facts = store.active_semantic_facts(_RID, predicate="operator_feedback")
        assert [f.value for f in facts] == (
            ["Helpful"] if i == 0 and (reverse or other == "Helpful") else []
        )
        assert bool(_signal(store)) == (i == 0 and (not reverse or other == "Helpful"))


@pytest.mark.parametrize("newer", ["none", "sibling", "other", "manual"])
async def test_withdraw_rating_only_revokes_its_own_evidence(feedback_app, newer):
    app, auth = feedback_app
    event = "same-reply"
    async with _open_app(app) as (rt, client):
        store = rt.memory
        store.remember(
            _RID, event, "Game", source_robot=_RID, witnessed=True, kind="user_statement",
        )

        def record(source, outcome_id=None):
            return store.record_outcome(
                _RID, event_id=source, outcome_id=outcome_id,
                cue="face", chosen_action="express", outcome="displayed",
            )

        async def rate(row, text):
            response = await client.post(f"{_PET}/feedback", headers=auth, json={
                "event_id": row.event_id, "outcome_id": row.id, "feedback": text,
            })
            assert response.raise_for_status().json()["updated"] == 1

        first = record(event)
        await rate(first, "Helpful")
        await rate(first, "Not helpful")
        assert [f.value for f in store.active_semantic_facts(
            _RID, predicate="operator_feedback",
        )] == ["Not helpful"]
        if newer in ("sibling", "other"):
            await rate(record(event if newer == "sibling" else "other", "B" * 96), "Helpful")
        if newer == "manual":
            store.set_habit(_RID, "feedback_signal", _signal(store), source="operator_feedback")
        expected = None if newer == "none" else _signal(store)
        withdrawal = "Please disregard my rating; I have no opinion."
        await rate(first, withdrawal)
        # A delayed writer from the previous rating must not restore the withdrawn advice.
        store.save_feedback_fact(_RID, event, first.id, "Not helpful", 0)
        assert store.get_outcome(_RID, first.id).feedback == withdrawal
        habits = load_effective_behavior(rt.pet, _RID)[2]
        assert next((h["value"] for h in habits if h["key"] == "feedback_signal"), None) == expected
        assert _signal(store) == expected
        root = store.root

    reopened = MemoryStore(root, [_RID])
    assert _signal(reopened) == expected
    assert [f.value for f in reopened.active_semantic_facts(
        _RID, predicate="operator_feedback",
    )] == (["Helpful"] if newer == "sibling" else [])


@pytest.mark.parametrize("retired", ["expired", "forgotten"])
@pytest.mark.parametrize("select_outcome", [False, True])
async def test_retired_outcome_is_neither_annotated_nor_learned(
    feedback_app, retired, select_outcome,
):
    app, auth = feedback_app
    ev = "retired-outcome"
    async with _open_app(app) as (rt, client):
        mem = rt.memory
        now = time.time()
        row = mem.record_outcome(
            _RID, event_id=ev, cue="Speech", chosen_action="speak", outcome="spoken_confirmed",
            now=now - 8 * 86400 if retired == "expired" else now,
        )
        if retired == "forgotten":
            forgotten = await client.post(f"{_PET}/forget", headers=auth, json={"event_ids": [ev]})
            assert forgotten.status_code == 200, forgotten.text
        payload = {"event_id": ev, "feedback": "Helpful"}
        if select_outcome:
            payload["outcome_id"] = row.id
        result = await client.post(f"{_PET}/feedback", headers=auth, json=payload)
        assert result.status_code == 200 and result.json()["updated"] == 0
        assert _signal(mem) is None


@pytest.mark.parametrize("route", ["forget", "memories"])
@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("order", ["before", "during", "after"])
def test_forgetting_feedback_retires_habit(feedback_app, monkeypatch, route, explicit, order):
    app, headers = feedback_app
    event_id = "r" * 95 + "A"
    with TestClient(app) as client:
        runtime = app.state.runtime
        store = runtime.memory
        assert store.remember(
            _RID, event_id, "robot heard hello", kind="heard_human",
            source_robot=_RID, witnessed=True,
        )
        outcome = store.record_outcome(
            _RID, event_id=event_id, chosen_action="speak", outcome="spoken_confirmed", cue="hello",
        )
        payload = {"event_id": event_id, "feedback": "thanks!"}
        if explicit:
            payload["outcome_id"] = outcome.id

        def forget():
            response = (
                client.post(f"{_PET}/forget", headers=headers, json={"event_ids": [event_id]})
                if route == "forget"
                else client.delete(f"{_PET}/memories/{event_id}", headers=headers)
            )
            assert response.status_code == 200, response.text

        def feedback():
            response = client.post(f"{_PET}/feedback", headers=headers, json=payload)
            assert response.status_code == 200, response.text
            return response.json()["updated"]

        if order == "before":
            forget()
            assert feedback() == 0
        elif order == "after":
            assert feedback() == 1
            assert any(h.key == "feedback_signal" for h in store.list_habits(_RID))
            forget()
        else:
            selected, resume = Event(), Event()
            original = store.attach_outcome_feedback

            def delay_return(*args, **kwargs):
                result = original(*args, **kwargs)
                selected.set()
                assert resume.wait(4)
                return result

            monkeypatch.setattr(store, "attach_outcome_feedback", delay_return)
            with ThreadPoolExecutor(max_workers=1) as workers:
                pending = workers.submit(feedback)
                try:
                    assert selected.wait(4)
                    forget()
                finally:
                    resume.set()
                assert pending.result(timeout=4) == 1

        assert all(h.key != "feedback_signal" for h in store.list_habits(_RID))
        _, _, habits, _, _ = load_effective_behavior(runtime.pet, _RID)
        assert all(h["key"] != "feedback_signal" for h in habits)


@pytest.mark.parametrize("manual", [False, True])
def test_forget_preserves_replacement_feedback_habit(feedback_app, manual):
    app, headers = feedback_app
    event_a, event_b = "r" * 95 + "A", "r" * 95 + "B"
    with TestClient(app) as client:
        store = app.state.runtime.memory
        for event_id in [event_a, event_b]:
            store.record_outcome(
                _RID, event_id=event_id, chosen_action="speak",
                outcome="spoken_confirmed", cue="hello",
            )
            response = client.post(
                f"{_PET}/feedback", headers=headers,
                json={"event_id": event_id, "feedback": "thanks"},
            )
            assert response.status_code == 200 and response.json()["updated"] == 1

        def signal():
            return next(
                (h for h in store.list_habits(_RID) if h.key == "feedback_signal"), None,
            )

        current = signal()
        assert current is not None
        if manual:
            # An independent writer can supply exactly the same public value and source.
            response = client.post(
                f"{_PET}/habits", headers=headers,
                json={"key": current.key, "value": current.value, "source": current.source},
            )
            assert response.status_code == 200
        for event_id in [event_a, event_b]:
            response = client.post(
                f"{_PET}/forget", headers=headers, json={"event_ids": [event_id]},
            )
            assert response.status_code == 200
            assert (signal() is not None) == (manual or event_id == event_a)


@pytest.mark.parametrize("route", ["forget", "memories"])
@pytest.mark.parametrize("explicit", [False, True])
async def test_sealed_episode_store_rejects_feedback_after_forget(
    feedback_app, monkeypatch, route, explicit,
):
    # Same small-cap fixture used by the persistent deletion fence tests.
    monkeypatch.setattr(memory_module, "_MAX_DELETED_EPISODE_IDS", 2)
    app, auth = feedback_app
    peer = "robot-02"
    event = "feedback-target"
    async with _open_app(app) as (rt, client):
        mem = rt.memory
        rows = {}
        for robot_id, event_id in [
            (_RID, "old-note-a"), (_RID, "old-note-b"), (_RID, event),
            (_RID, "kept-note"), (peer, event),
        ]:
            assert mem.remember(
                robot_id, event_id, f"heard {event_id}", kind="heard_human",
                source_robot=robot_id, witnessed=True,
            )
            rows[robot_id, event_id] = mem.record_outcome(
                robot_id, event_id=event_id, cue="helpful response",
                chosen_action="speak", outcome="spoken_confirmed",
            )

        async def feedback(robot_id, event_id, text="Helpful"):
            payload = {"event_id": event_id, "feedback": text}
            if explicit:
                payload["outcome_id"] = rows[robot_id, event_id].id
            result = await client.post(
                f"/v1/pet/{robot_id}/feedback", headers=auth, json=payload,
            )
            assert result.status_code == 200, result.text
            return result.json()["updated"]

        assert await feedback(_RID, event) == 1
        assert _signal(mem) == {"signal": "positive", "event_id": event}
        assert await feedback(peer, event, "Not helpful") == 1
        for old_event in ("old-note-a", "old-note-b"):
            deleted = await client.delete(f"{_PET}/memories/{old_event}", headers=auth)
            assert deleted.status_code == 200 and deleted.json()["removed"]
            assert await feedback(_RID, old_event) == 0
        assert read_fence(mem.root, _RID) == (2, 1)
        with pytest.raises(MemoryWriteSealed):
            mem.remember(
                _RID, "next-note", "heard next", kind="heard_human",
                source_robot=_RID, witnessed=True,
            )

        kept = rows[_RID, "kept-note"]
        assert mem.get_outcome(_RID, kept.id) == kept
        assert mem.get_episode(_RID, "kept-note").summary == "heard kept-note"
        forgotten = (
            await client.post(f"{_PET}/forget", headers=auth, json={"event_ids": [event]})
            if route == "forget"
            else await client.delete(f"{_PET}/memories/{event}", headers=auth)
        )
        assert forgotten.status_code == 200, forgotten.text
        assert _signal(mem) is None

        # A repeated annotation must not resurrect a forgotten teaching event.
        updated = await feedback(_RID, event)
        learned = _signal(mem)
        assert _signal(mem, peer) == {"signal": "negative", "event_id": event}
        assert await feedback(peer, event) == 1
        assert _signal(mem, peer) == {"signal": "positive", "event_id": event}
        assert read_fence(mem.root, peer) == (0, 0)
        assert read_fence(mem.root, _RID) == (2, 1)
        assert (updated, learned) == (0, None)

        # A sealed store retains history but cannot attach new event-derived feedback.
        assert await feedback(_RID, "kept-note") == 0
        assert mem.get_outcome(_RID, kept.id) == kept
        assert _signal(mem) is None
        manual = await client.post(
            f"{_PET}/habits", headers=auth,
            json={"key": "feedback_signal", "value": {"signal": "uncertain"}, "source": "manual"},
        )
        assert manual.status_code == 200, manual.text
        assert _signal(mem) == {"signal": "uncertain"}


def test_confirmed_style_and_record_share_the_same_event_transaction(tmp_path):
    store = MemoryStore(tmp_path / "memory", [_RID])
    recorded = store.record_outcome(
        _RID, event_id="confirmed-a", cue="human:directed", chosen_action="speak",
        outcome="spoken_confirmed", confirmed_style_role="human",
        confirmed_style_order=store.capture_response_style_order(_RID),
    )
    prior = store.list_habits(_RID)
    assert len(prior) == 1 and prior[0].updated_at == recorded.created_at
    assert prior[0].value == {"role": "human", "outcome": "spoken"}
    with pytest.raises(sqlite3.IntegrityError):
        store.record_outcome(
            _RID, event_id="refused-b", cue="observation:event", chosen_action="speak",
            outcome="spoken_confirmed", confirmed_style_role="observation", outcome_id=recorded.id,
            confirmed_style_order=store.capture_response_style_order(_RID),
        )
    assert store.list_habits(_RID) == prior
    assert store.list_outcomes(_RID) == [recorded]
    # Link deletion wins inside the same transaction; the prior habit is safe.
    store.forget_linked_context(_RID, event_ids=("forgotten-c",))
    with pytest.raises(ValueError, match="Event was forgotten"):
        store.record_outcome(
            _RID, event_id="forgotten-c", cue="human:directed", chosen_action="speak",
            outcome="spoken_confirmed", confirmed_style_role="human",
            confirmed_style_order=store.capture_response_style_order(_RID),
        )
    assert store.list_habits(_RID) == prior
    # Eventless check-in diagnostics are valid, but cannot authorize learning.
    with pytest.raises(ValueError, match="Confirmed response style"):
        store.record_outcome(
            _RID, cue="checkin", chosen_action="speak", outcome="spoken_confirmed",
            confirmed_style_role="human",
            confirmed_style_order=store.capture_response_style_order(_RID),
        )
    assert store.list_habits(_RID) == prior
    store.forget_linked_context(_RID, event_ids=("confirmed-a",))
    assert not store.list_habits(_RID)


def test_response_style_order_uses_durable_floor_not_wall_time(tmp_path):
    peer = "robot-02"
    root = tmp_path / "memory"
    store = MemoryStore(root, [_RID, peer])
    now = time.time()

    def record(memory, robot, event, role, order, stamp):
        return memory.record_outcome(
            robot, event_id=event, cue=f"{role}:directed", chosen_action="speak",
            outcome="spoken_confirmed", confirmed_style_role=role,
            confirmed_style_order=order, now=stamp,
        )

    def style(memory, robot=_RID):
        return next(
            (habit for habit in memory.list_habits(robot) if habit.key == "last_response_style"),
            None,
        )

    peer_order = store.capture_response_style_order(peer)
    record(store, peer, "peer-confirmed", "human", peer_order, now)
    peer_before = style(store, peer)
    a = store.capture_response_style_order(_RID)
    b = store.capture_response_style_order(_RID)
    record(store, _RID, "newer-b", "human", b, now)
    before = style(store)
    record(store, _RID, "older-a", "observation", a, now + 1)
    assert style(store) == before  # Later accounting time does not supersede a newer ACK.
    c = store.capture_response_style_order(_RID)
    d = store.capture_response_style_order(_RID)
    record(store, _RID, "newer-d", "initiative", d, now - 1)
    assert style(store).value["role"] == "initiative"  # Wall clock went backwards.
    store.forget_linked_context(_RID, event_ids=("newer-d",))
    assert style(store) is None
    historic = record(store, _RID, "older-c", "observation", c, now + 2)
    assert store.get_outcome(_RID, historic.id) == historic
    assert style(store) is None  # Forgetting current style never revives an older pending style.
    e = store.capture_response_style_order(_RID)
    assert store.reset_habits(_RID) == 0
    record(store, _RID, "older-e", "observation", e, now + 3)
    assert style(store) is None
    fresh = store.capture_response_style_order(_RID)
    record(store, _RID, "fresh-f", "human", fresh, now)
    manual = store.set_habit(_RID, "last_response_style", {"role": "manual"}, source="operator")
    store.forget_linked_context(_RID, event_ids=("fresh-f",))
    assert style(store) == manual and style(store, peer) == peer_before
    store.save_manual_quiet(_RID, True, can_commit=lambda: True)
    assert store.save_input_permissions(_RID, False, True, can_commit=lambda _field: True) == (
        False, True,
    )
    with store._connect(_RID) as db:
        floor, = db.execute(
            "SELECT response_style_order FROM pet_settings WHERE singleton=1",
        ).fetchone()
    reopened = MemoryStore(root, [_RID, peer])
    assert reopened.initial_manual_quiet == {_RID}
    assert reopened.initial_input_permissions[_RID] == (False, True)
    assert style(reopened) == manual and style(reopened, peer) == peer_before
    later = reopened.capture_response_style_order(_RID)
    assert later > floor
    record(reopened, _RID, "fresh-after-reopen", "human", later, now)
    assert style(reopened).value == {"role": "human", "outcome": "spoken"}
    assert style(reopened, peer) == peer_before


def test_current_habit_database_can_learn_and_forget_after_reopen(tmp_path):
    root = tmp_path / "memory"
    store = MemoryStore(root, [_RID])
    store.set_habit(_RID, "tempo", 3, source="manual", now=10)
    reopened = MemoryStore(root, [_RID])
    reopened.record_outcome(
        _RID, event_id="note", chosen_action="speak", outcome="spoken_confirmed", cue="hi",
    )
    reopened.attach_outcome_feedback(_RID, event_id="note", feedback="helpful")
    assert _signal(reopened) == {"signal": "positive", "event_id": "note"}
    reopened = MemoryStore(root, [_RID])
    reopened.forget_linked_context(_RID, event_ids=("note",))
    assert {h.key: h.value for h in reopened.list_habits(_RID)} == {"tempo": 3}


@pytest.mark.parametrize(("rating", "signal"), [
    (None, None),
    ("Bad time.", {"signal": "timing_negative"}),
    ("Good timing. I didn't like that idea.", {"signal": "timing_positive", "topic": "negative"}),
    ("I liked that idea. Wrong moment.", {"signal": "timing_negative", "topic": "positive"}),
    ("I didn't like that idea. Good timing.", {"signal": "timing_positive", "topic": "negative"}),
], ids=["unanswered", "rated-next-day", "topic-no", "topic-yes", "topic-no-reversed"])
async def test_delivered_invitation_needs_explicit_feedback(tmp_path, monkeypatch, rating, signal):
    import json

    from test_project_brain_tool_outcome import _authorized_project_session
    from test_project_week import _activity_prompt, _invite, _opportunity, _say

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    now = time.mktime((2026, 2, 1, 14, 0, 0, 0, 0, -1))
    localtime = time.localtime
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(time, "localtime", lambda t=None: localtime(now if t is None else t))
    invitation = "Would you like to try origami?"
    prompts, systems = [], []
    character = "A curious cloud watcher."

    def advice():
        return [
            h["value"] for h in prompts[-1].get("habits", []) if h["key"] == "feedback_signal"
        ]

    def model(request):
        systems.append(json.loads(request.content)["messages"][0]["content"])
        prompts.append(_activity_prompt(request))
        return _invite(invitation) if len(prompts) == 1 else _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, _):
        await _opportunity(rt)
        assert rt.conversation.speaker.spoken == [(_RID, invitation)]
        row, = rt.memory.list_outcomes(_RID)
        assert row.outcome == "spoken_confirmed" and row.chosen_action == "speak"
        assert row.event_id and row.feedback is None and _signal(rt.memory) is None

    now += 86400
    expected = dict(signal, event_id=row.event_id) if signal else None
    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        assert rt.memory.get_outcome(_RID, row.id).feedback is None
        assert _signal(rt.memory) is None
        if rating:
            result = await post(_PET + "/feedback", {
                "event_id": row.event_id, "outcome_id": row.id, "feedback": rating,
            })
            assert result["updated"] == 1 and result["outcome_id"] == row.id
            assert rt.memory.feedback_source_event(_RID, expected) == row.event_id
        await _opportunity(rt)
        assert len(prompts) == 2 and not rt.conversation.speaker.spoken
        assert all(p["role"] == "initiative" for p in prompts)
        assert advice() == ([expected] if rating else [])
        if signal and "topic" in signal:
            profile = rt.memory.get_effective_behavior(_RID)
            saved = await post(_PET + "/behavior", {
                "expected_revision": profile.revision,
                "character": character,
                "preferences": list(profile.preferences),
            })
            assert saved["revision"] > profile.revision and saved["character"] == character

    fresh = MemoryStore(tmp_path / "memory", [_RID])
    assert _signal(fresh) == expected
    assert fresh.get_outcome(_RID, row.id).feedback == rating

    if signal and "topic" in signal:
        assert fresh.get_effective_behavior(_RID).character == character
        now += 86400
        for reset in (False, True):
            async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
                assert _signal(rt.memory) == expected
                if reset:
                    await post(_PET + "/habits/reset", {})
                before = len(prompts)
                await _opportunity(rt)
                assert len(prompts) == before + 1 and prompts[-1]["role"] == "initiative"
                assert character in systems[-1]
                assert advice() == ([] if reset else [expected])
                assert rt.memory.get_outcome(_RID, row.id).feedback == rating
