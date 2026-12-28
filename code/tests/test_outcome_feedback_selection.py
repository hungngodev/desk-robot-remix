"""Operator feedback selects one current outcome before learning from it."""

import asyncio
import time

import pytest
from desk_robot.api import create_app
from desk_robot.proactive_brain import BrainDecision
from desk_robot.simulator import SimulatedSpeaker
from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens

_RID = "robot-01"
_PET = f"/v1/pet/{_RID}"


@pytest.fixture
def feedback_app(tmp_path, monkeypatch):
    op, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path, two_pets=True)
    settings.pet_autostart_enabled = False
    return create_app(settings), {"Authorization": f"Bearer {op}"}


def _signal(memory):
    return next((h.value for h in memory.list_habits(_RID) if h.key == "feedback_signal"), None)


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
])
async def test_completed_simulated_reply_preserves_feedback_learning(
    feedback_app, select_outcome, feedback, signal,
):
    app, auth = feedback_app
    event_id = "completed-turn"

    class Planner:
        async def decide(self, context, tools, *, turn_generation=0):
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
        assert row.outcome == "spoken"
        payload = {"event_id": event_id, "feedback": feedback}
        if select_outcome:
            payload["outcome_id"] = row.id
        result = await client.post(f"{_PET}/feedback", headers=auth, json=payload)
        assert result.status_code == 200 and result.json()["updated"] == 1
        assert _signal(rt.memory) == {"signal": signal, "event_id": event_id}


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
        other = mem.record_outcome(
            "robot-02", event_id=ev, cue="Speech", chosen_action="speak", outcome="spoken",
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
        assert (await submit(displayed.id, "Not helpful")).json()["updated"] == 1
        assert mem.get_outcome(_RID, muted.id).feedback == "Helpful"
        assert mem.get_outcome(_RID, displayed.id).feedback == "Not helpful"
        assert _signal(mem) == {"signal": "negative", "event_id": ev}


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
            _RID, event_id=ev, cue="Speech", chosen_action="speak", outcome="spoken",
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
