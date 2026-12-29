"""A source-event retry cannot silently replace or re-arm a standing reminder."""

from types import SimpleNamespace

import pytest
from desk_robot.api import create_app
from desk_robot.memory import MemoryStore
from desk_robot.pet_brain import build_active_tool_registry
from desk_robot.proactive_brain import InteractionTurn, ToolCall, TurnState
from fastapi.testclient import TestClient

_ROBOT = "robot-01"
_SOURCE = "one_reminder_request"
_CONFLICT = "This request already has a different reminder. Ask separately to create another."
_DEADLINE = 2_000_000_000.0
_KEYS = {
    "trigger_kind": "observation",
    "trigger_query": "red keys",
    "message": "Put the red keys in the bag.",
    "deadline_at": _DEADLINE,
}
_CHARGER = {
    "trigger_kind": "observation",
    "trigger_query": "charger",
    "message": "Pack the charger.",
}


async def _remind(store, source, *proposals):
    state = TurnState()
    generation = state.on_human_speech_onset().value
    turn = InteractionTurn(
        _ROBOT, generation, "human", "Please save my reminder requests.",
        is_directed=True, source_event_id=source,
    )
    host = SimpleNamespace(
        settings=SimpleNamespace(model_endpoint_url="http://127.0.0.1:11434"),
        states={_ROBOT: object()},
        memory=store,
    )
    registry = build_active_tool_registry(host, _ROBOT)
    calls = [
        ToolCall(f"rem_{i}", "remind", {"bystander_present": True, **args}, generation)
        for i, args in enumerate(proposals)
    ]
    return await registry.execute_batch(calls, turn, state)


async def test_distinct_reminder_from_same_turn_is_not_acknowledged_as_saved(tmp_path):
    store = MemoryStore(tmp_path, [_ROBOT])
    keys, charger, retry = await _remind(store, _SOURCE, _KEYS, _CHARGER, _KEYS)
    assert keys.ok and keys.data["created"] is True
    assert keys.data["bystander_cue"] == "A reminder is saved."
    assert not charger.ok and charger.error == _CONFLICT and not charger.data
    assert retry.ok and retry.data["intent_id"] == keys.data["intent_id"]
    assert [item.message for item in store.list_standing_intents(_ROBOT)] == [_KEYS["message"]]

    other, = await _remind(store, "separate_reminder_request", _CHARGER)
    assert other.ok and other.data["created"] is True
    assert other.data["intent_id"] != keys.data["intent_id"]


@pytest.mark.parametrize("terminal", ["canceled", "delivered", "expired"])
async def test_terminal_reminder_replay_returns_state_without_new_save(tmp_path, terminal):
    store = MemoryStore(tmp_path, [_ROBOT])
    created, = await _remind(store, _SOURCE, _KEYS)
    intent_id = created.data["intent_id"]
    if terminal == "canceled":
        store.cancel_standing_intent(_ROBOT, intent_id)
    elif terminal == "delivered":
        intent = store.get_standing_intent(intent_id)
        assert intent is not None
        claimed = store.claim_standing_intent(intent, "attempt_1", now=_DEADLINE - 1)
        assert claimed is not None
        assert store.mark_standing_intent_delivered(claimed)
    else:
        store.expire_due_intents(_ROBOT, now=_DEADLINE)

    reopened = MemoryStore(tmp_path, [_ROBOT])
    retry, conflict = await _remind(reopened, _SOURCE, _KEYS, _CHARGER)
    assert retry.ok and retry.data["intent_id"] == intent_id
    assert retry.data["created"] is False and retry.data["state"] == terminal
    assert retry.data["bystander_cue"] is None
    assert not conflict.ok and conflict.error == _CONFLICT
    assert [(row.id, row.state) for row in reopened.list_standing_intents(_ROBOT)] == [
        (intent_id, terminal),
    ]


@pytest.mark.parametrize("change", ["trigger", "away_and_back", "unchanged", "canceled"])
async def test_one_cue_cannot_claim_an_edited_later_reminder(tmp_path, monkeypatch, change):
    """A fresh cue matches the current reminder, not a snapshot retired while waiting."""
    import asyncio
    from pathlib import Path

    import httpx
    from desk_robot.config import load_settings
    from desk_robot.proactive_brain import BrainDecision
    from desk_robot.runtime import Runtime
    from desk_robot.simulator import SimulatedSpeaker

    token = "o" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", token)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={"memory_dir": tmp_path / "memory"},
    )
    cfg.pet_autostart_enabled = False
    initial_query, changed_query = "nearby whistle", "single clap"
    changed_message = "Check the blue bag instead."
    entered, release = asyncio.Event(), asyncio.Event()
    updates = {}
    first_message = ""

    class HeldSpeaker(SimulatedSpeaker):
        async def say(self, robot, text, **kwargs):
            if text == first_message and not release.is_set():
                entered.set()
                await asyncio.wait_for(release.wait(), timeout=5)
            return await super().say(robot, text, **kwargs)

    class Planner:
        async def decide(self, context, tools, *, turn_generation=0):
            update = updates.get(context.get("text"))
            if update is not None and not context.get("tool_results"):
                assert "remind" in tools
                return BrainDecision(
                    action="tool",
                    tool_calls=(ToolCall(
                        "edit-reminder", "remind", {"op": "update", **update}, turn_generation,
                    ),),
                    turn_generation=turn_generation,
                )
            return BrainDecision(action="silence", turn_generation=turn_generation)

    speaker = HeldSpeaker(confirm_playback=True)
    runtime = await Runtime.create(cfg, chat=Planner(), speaker=speaker)

    async def wait_until(predicate):
        async with asyncio.timeout(6):
            while not predicate():
                await asyncio.sleep(0.02)

    path = f"/v1/pet/{_ROBOT}"
    app = create_app(cfg, runtime=runtime)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
        headers={"Authorization": f"Bearer {token}"}, trust_env=False,
    ) as client:
        async def sound(kind, description):
            (await client.post(path + "/sound-event", json={
                "kind": kind, "description": description,
            })).raise_for_status()

        async def edit(text, query, message, intent_id):
            updates[text] = {
                "intent_id": intent_id, "trigger_query": query, "message": message,
            }
            response = (await client.post(path + "/turn", json={
                "text": text, "event_id": f"edit-{len(updates)}",
            })).raise_for_status().json()
            assert any(
                result["name"] == "remind" and result["ok"] and result["data"]["updated"]
                for result in response["tool_results"]
            )

        def settled():
            return all(
                task.done() or meta[1] != "standing_intent"
                for task, meta in runtime.pet._owned_task_meta.items()
            )

        assert (await client.post(path + "/start")).raise_for_status().json()["enabled"]
        state = runtime.pet.states[_ROBOT]
        await wait_until(lambda: (
            state.last_safety_fault == "none" and state.last_safety_ready is True
        ))
        for message in ("Remember to pack the notebook.", "Remember to bring the charger."):
            (await client.post(path + "/reminders", json={
                "trigger_kind": "observation", "trigger_query": initial_query, "message": message,
            })).raise_for_status()
        reminders = (await client.get(path + "/reminders")).raise_for_status().json()["reminders"]
        first, second = reminders
        first_message = first["message"]
        original = runtime.memory.get_standing_intent(second["id"])
        assert original is not None and original.state == "armed"
        await sound("whistle", "Operator reports one nearby whistle.")
        try:
            await asyncio.wait_for(entered.wait(), timeout=3)
            assert runtime.memory.get_standing_intent(first["id"]).state == "claimed"
            assert runtime.memory.get_standing_intent(second["id"]) == original
            assert not speaker.spoken
            if change == "canceled":
                canceled = (await client.delete(path + "/reminders/" + second["id"]))
                assert canceled.raise_for_status().json()["state"] == "canceled"
            elif change in ("trigger", "away_and_back"):
                coerce_now = runtime.memory._coerce_now
                with monkeypatch.context() as patch:
                    if change == "away_and_back":
                        patch.setattr(runtime.memory, "_coerce_now", lambda now: (
                            original.updated_at if now is None else coerce_now(now)
                        ))
                    await edit("Change the second request to a clap.", changed_query,
                               changed_message, second["id"])
                    edited = runtime.memory.get_standing_intent(second["id"])
                    assert (edited.trigger_query, edited.message) == (
                        changed_query, changed_message,
                    )
                    if change == "away_and_back":
                        await edit("Restore the second whistle request.", initial_query,
                                   original.message, second["id"])
                        restored = runtime.memory.get_standing_intent(second["id"])
                        assert (
                            restored.trigger_query, restored.message, restored.updated_at,
                        ) == (original.trigger_query, original.message, original.updated_at)
        finally:
            release.set()
        await wait_until(settled)
        assert runtime.memory.get_standing_intent(first["id"]).state == "delivered"
        later = runtime.memory.get_standing_intent(second["id"])
        if change == "unchanged":
            assert (later.state, later.delivery_count) == ("delivered", 1)
            assert speaker.spoken == [(_ROBOT, first_message), (_ROBOT, original.message)]
        else:
            expect = "canceled" if change == "canceled" else "armed"
            assert (later.state, later.delivery_count) == (expect, 0)
            assert speaker.spoken == [(_ROBOT, first_message)]
        assert not runtime.coordinator.has_motion_authority(_ROBOT)
        records = (await client.get(path + "/memories")).raise_for_status().json()["records"]
        assert any(row["kind"] == "whistle" and initial_query in row["summary"] for row in records)

        # A legitimate later observation can still satisfy the current revision.
        if change in ("trigger", "away_and_back"):
            if change == "trigger":
                await sound("sound_clap", "Operator reports one single clap.")
                expected_message = changed_message
            else:
                await sound("whistle", "Operator reports a second nearby whistle.")
                expected_message = original.message
            await wait_until(settled)
            latest = runtime.memory.get_standing_intent(second["id"])
            assert (latest.state, latest.delivery_count) == ("delivered", 1)
            assert speaker.spoken == [(_ROBOT, first_message), (_ROBOT, expected_message)]


def test_authenticated_reminders_validate_replay_content_and_keep_forget_fence(settings, tokens):
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    path = f"/v1/pet/{_ROBOT}/reminders"
    payload = {**_KEYS, "source_event_id": _SOURCE}
    with TestClient(create_app(settings)) as client:
        first = client.post(path, headers=headers, json=payload)
        assert first.status_code == 200
        intent_id = first.json()["id"]
        retry = client.post(
            path, headers=headers, json={**payload, "trigger_query": "  red keys  "},
        )
        assert retry.status_code == 200 and retry.json()["id"] == intent_id
        for change in (
            {"trigger_kind": "timer"}, {"trigger_query": "charger"}, {"message": "Pack it."},
            {"deadline_at": None}, {"max_deliveries": 2}, {"scope": "shared"},
        ):
            response = client.post(path, headers=headers, json=payload | change)
            assert response.status_code == 422
            assert response.json() == {"detail": _CONFLICT}
        assert len(client.get(path, headers=headers).json()["reminders"]) == 1
        forgotten = client.post(
            f"/v1/pet/{_ROBOT}/forget", headers=headers, json={"event_ids": [_SOURCE]},
        )
        assert forgotten.status_code == 200 and forgotten.json()["intents_removed"] == 1
    with TestClient(create_app(settings)) as client:
        response = client.post(path, headers=headers, json=payload)
        assert response.status_code == 422
        assert response.json() == {"detail": "Source event was forgotten"}
        assert client.get(path, headers=headers).json()["reminders"] == []
