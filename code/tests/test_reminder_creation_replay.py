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
        store.cancel_standing_intent(intent_id)
    elif terminal == "delivered":
        assert store.claim_standing_intent(intent_id, "attempt_1", now=_DEADLINE - 1)
        assert store.mark_standing_intent_delivered(intent_id, "attempt_1")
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
