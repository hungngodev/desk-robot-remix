"""A source-event retry cannot replace a commitment or repeat a completed tool effect."""

import asyncio
import json
import sqlite3
from types import SimpleNamespace

import httpx
import pytest
from desk_robot import pet_brain
from desk_robot.api import create_app
from desk_robot.memory import MemoryStore
from desk_robot.pet_brain import build_active_tool_registry
from desk_robot.proactive_brain import InteractionTurn, ToolCall, TurnState
from desk_robot.speech_adapters import OllamaChat
from fastapi.testclient import TestClient
from standing_cue_fixture import seed_witness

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


async def test_reminder_list_distinguishes_empty_from_unavailable(tmp_path, monkeypatch):
    store = MemoryStore(tmp_path, [_ROBOT])
    query = {"op": "list"}
    empty, = await _remind(store, "empty", query)
    assert empty.ok and empty.data["total"] == 0
    store.create_standing_intent(_ROBOT, **_CHARGER)

    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError("Reminder read unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(store, "list_standing_intents", unavailable)
        failed, = await _remind(store, "unavailable", query)
    recovered, = await _remind(store, "recovered", query)
    assert recovered.ok and recovered.data["total"] == 1
    assert not failed.ok and failed.status == "failed"


async def test_reopened_reminder_list_distinguishes_deadline_from_due_time(tmp_path):
    store = MemoryStore(tmp_path, [_ROBOT])
    store.create_standing_intent(
        _ROBOT, "timer", "tea", "Check tea.", now=100, due_at=110, deadline_at=120,
    )
    overdue = store.create_standing_intent(
        _ROBOT, "timer", "oven", "Check oven.", now=100, due_at=115,
    )
    reopened = MemoryStore(tmp_path, [_ROBOT])
    assert reopened.due_timer(_ROBOT) == overdue
    result, = await _remind(reopened, "inventory", {"op": "list"})
    assert result.ok and result.data["total"] == 1
    assert [row["id"] for row in result.data["reminders"]] == [overdue.id]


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
        source = seed_witness(store, intent.robot_id, intent.trigger_query)
        claimed = store.claim_standing_intent(intent, "attempt_1", source=source, now=_DEADLINE - 1)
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


@pytest.mark.parametrize("change", ["trigger", "away_and_back", "unchanged", "canceled", "held"])
async def test_one_cue_cannot_claim_an_edited_later_reminder(tmp_path, monkeypatch, change):
    """A fresh cue matches the current reminder, not a snapshot retired while waiting."""
    from pathlib import Path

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
                await asyncio.sleep(0)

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
                task.done() or meta[1] not in ("standing_intent", "standing_floor")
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
            if change in ("canceled", "held"):
                target = first if change == "held" else second
                canceled = (await client.delete(path + "/reminders/" + target["id"]))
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
        first_state = "canceled" if change == "held" else "delivered"
        assert runtime.memory.get_standing_intent(first["id"]).state == first_state
        later = runtime.memory.get_standing_intent(second["id"])
        if change == "held":
            assert speaker.spoken == [(_ROBOT, original.message)]
            assert later.state == "delivered"
        elif change == "unchanged":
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


@pytest.mark.parametrize("stage", ["after_effect", "before_effect", "read_only"])
async def test_reminder_turn_provider_failure_retires_only_completed_effect(
    settings, tokens, monkeypatch, stage
):
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    base = f"/v1/pet/{_ROBOT}"
    old_text = ("What reminder is currently saved?" if stage == "read_only"
                else "Change the saved reminder to Pack notebook.")
    new_text = "Actually change the reminder to Pack laptop."
    old_request = {"text": old_text, "event_id": "failed-old-turn"}
    new_request = {"text": new_text, "event_id": "fresh-correction-turn"}
    trace = []
    outage = True
    model_entered, waiter_entered, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    monkeypatch.setattr(pet_brain, "_MAX_COMPLETED_TURNS_PER_ROBOT", 2)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test",
            headers=headers, trust_env=False,
        ) as client,
    ):
        rt = app.state.runtime
        initial = await client.post(
            f"{base}/reminders", json={**_CHARGER, "source_event_id": _SOURCE},
        )
        assert initial.status_code == 200, initial.text
        intent_id = initial.json()["id"]
        original_turn = rt.pet.run_brain_turn
        attempts = 0

        async def observe_turn(robot, turn, **kwargs):
            nonlocal attempts
            if outage and turn.source_event_id == old_request["event_id"]:
                attempts += 1
                if attempts == 2:
                    waiter_entered.set()
            return await original_turn(robot, turn, **kwargs)

        monkeypatch.setattr(rt.pet, "run_brain_turn", observe_turn)

        async def model(request):
            assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
            context = json.loads(json.loads(request.content)["messages"][-1]["content"])
            text = context["text"]
            results = context.get("tool_results", [])
            trace.append((text, bool(results)))
            if text == old_text and outage and (stage == "before_effect" or results):
                if stage == "after_effect":
                    model_entered.set()
                    await release.wait()
                return httpx.Response(503, json={"error": "Synthetic local model offline"})
            if not results:
                args = ({"op": "list"} if text == old_text and stage == "read_only" else {
                    "op": "update", "intent_id": intent_id,
                    "message": "Pack notebook." if text == old_text else "Pack laptop.",
                })
                decision = {"action": "tool", "text": "", "tool_calls": [
                    {"name": "remind", "arguments": args},
                ]}
            else:
                assert results[-1]["ok"], results
                decision = {"action": "silence", "text": "", "tool_calls": []}
            return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(model), trust_env=False,
        ) as provider:
            rt.conversation.chat = OllamaChat(settings, provider)
            if stage == "after_effect":
                origin = asyncio.create_task(client.post(f"{base}/turn", json=old_request))
                waiting = None
                try:
                    await asyncio.wait_for(model_entered.wait(), 3)
                    waiting = asyncio.create_task(client.post(f"{base}/turn", json=old_request))
                    await asyncio.wait_for(waiter_entered.wait(), 3)
                    release.set()
                    failed, duplicate = await asyncio.wait_for(asyncio.gather(origin, waiting), 3)
                    assert duplicate.status_code == failed.status_code == 503
                    assert duplicate.json() == failed.json()
                    assert trace == [(old_text, False), (old_text, True)]
                finally:
                    release.set()
                    await asyncio.gather(
                        *[task for task in (origin, waiting) if task is not None],
                        return_exceptions=True,
                    )
            else:
                failed = await client.post(f"{base}/turn", json=old_request)
            assert failed.status_code == 503, failed.text
            assert failed.json()["detail"] == "Model backend unavailable"
            stored = rt.memory.get_standing_intent(intent_id)
            expected = "Pack notebook." if stage == "after_effect" else _CHARGER["message"]
            assert stored.message == expected
            assert stored.state == "armed"

            outage = False
            if stage != "before_effect":
                newer = await client.post(f"{base}/turn", json=new_request)
                assert newer.status_code == 200, newer.text
                assert newer.json()["tool_results"][0]["data"]["updated"] is True
                assert rt.memory.get_standing_intent(intent_id).message == "Pack laptop."
            prior_calls = len(trace)
            retry = await client.post(f"{base}/turn", json=old_request)
            trace_after = trace[prior_calls:]
            final = await client.get(f"{base}/reminders")
            only, = final.json()["reminders"]
            assert only["id"] == intent_id and only["state"] == "armed"
            assert only["delivery_count"] == 0
            if stage == "after_effect":
                assert only["message"] == "Pack laptop."
                assert retry.status_code == 503 and not trace_after
                assert retry.json()["detail"] == "Pet brain turn unavailable"
                again = await client.post(f"{base}/turn", json=old_request)
                assert again.status_code == 503 and again.json() == retry.json()
                assert len(trace) == prior_calls
                # A genuinely new event still works, and the original bounded
                # completion cache retires the oldest entry at its existing cap.
                fresh = await client.post(f"{base}/turn", json={
                    **new_request, "event_id": "another-fresh-turn",
                })
                assert fresh.status_code == 200 and len(trace) == prior_calls + 2
                assert set(rt.pet._turn_replies[_ROBOT].completed) == {
                    new_request["event_id"], "another-fresh-turn",
                }
            elif stage == "before_effect":
                assert retry.status_code == 200, retry.text
                assert only["message"] == "Pack notebook."
                assert trace_after == [(old_text, False), (old_text, True)]
            else:
                assert retry.status_code == 200, retry.text
                assert only["message"] == "Pack laptop."
                listed, = retry.json()["tool_results"][0]["data"]["reminders"]
                assert listed["message"] == "Pack laptop."
                assert trace_after == [(old_text, False), (old_text, True)]


@pytest.mark.parametrize("same_event", [True, False], ids=["retry", "new-request"])
async def test_reopened_reminder_edit_after_lost_answer(tmp_path, monkeypatch, same_event):
    from test_forgotten_turn_replay import _call, _decision, _durable_turn_session, _tools
    from test_phase7_virtual_sessions import _set_env_tokens

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {token}"}
    original = "Change the reminder to Pack notebook."
    correction = "Actually, change the reminder to Pack laptop."
    lose_answer = True

    async def planner(context):
        if not context.get("tool_results"):
            item, = context["standing_intents"]
            message = "Pack notebook." if context["text"] == original else "Pack laptop."
            return _tools(_call(
                "edit", "remind", op="update", intent_id=item["id"], message=message,
            ))
        if lose_answer:
            assert context["tool_results"][0]["data"]["updated"] is True
            return httpx.Response(503, json={"error": "Lost answer after update"})
        return _decision("silence")

    async with _durable_turn_session(tmp_path, auth, planner) as session:
        rt, client, ask, *_ = session
        created = await client.post(
            f"/v1/pet/{_ROBOT}/reminders", headers=auth,
            json={**_CHARGER, "source_event_id": _SOURCE},
        )
        key = created.raise_for_status().json()["id"]
        assert (await ask("old-edit", original)).status_code == 503
        assert rt.memory.get_standing_intent(key).message == "Pack notebook."
        lose_answer = False
        (await ask("correction", correction)).raise_for_status()
        saved = rt.memory.get_standing_intent(key)
        assert saved.message == "Pack laptop." and saved.state == "armed"

    async with _durable_turn_session(tmp_path, auth, planner) as session:
        rt, _, ask, calls, audio, *_rest = session
        assert rt.memory.get_standing_intent(key) == saved
        reply = await ask("old-edit" if same_event else "new-edit", original)
        current = rt.memory.get_standing_intent(key)
        if same_event:
            assert current == saved
            assert reply.raise_for_status().json()["action"] == "silence"
            assert not calls and not audio
        else:
            reply.raise_for_status()
            assert current.message == "Pack notebook." and current.revision == saved.revision + 1


@pytest.mark.parametrize("fields", [{}, {"deadline_at": None}], ids=["omitted", "clear"])
async def test_reminder_update_receipt_matches_saved_change(tmp_path, fields):
    store = MemoryStore(tmp_path, [_ROBOT])
    before = store.create_standing_intent(_ROBOT, **_KEYS)
    edit = {"op": "update", "intent_id": before.id, **fields}
    result, = await _remind(store, "edit", edit)
    after = store.get_standing_intent(before.id)
    if fields:
        assert result.ok and result.data["updated"] is True
        assert after.deadline_at is None and after.revision == before.revision + 1
    else:
        assert after == before
        assert result.data.get("updated") is not True


def test_edit_receipt_is_atomic_and_private_to_one_pet(tmp_path):
    store = MemoryStore(tmp_path, [_ROBOT, "robot-02"])
    item = store.create_standing_intent(_ROBOT, **_CHARGER)
    change = {"source_event_id": "edit", "message": "New message"}
    assert store.update_standing_intent(
        _ROBOT, item.id, expected_revision=item.revision + 1, **change,
    ) is None
    assert not store.event_replay_fenced(_ROBOT, "edit")
    updated = store.update_standing_intent(_ROBOT, item.id, **change)
    assert updated and updated.message == change["message"]
    reopened = MemoryStore(tmp_path, [_ROBOT, "robot-02"])
    assert reopened.event_replay_fenced(_ROBOT, "edit")
    assert not reopened.event_replay_fenced("robot-02", "edit")
    assert reopened.cancel_standing_intent(_ROBOT, item.id, source_event_id="edit") is None
    assert reopened.get_standing_intent(item.id) == updated
    assert reopened.cancel_standing_intent(_ROBOT, item.id, source_event_id="cancel")
    assert reopened.event_replay_fenced(_ROBOT, "cancel")


@pytest.mark.parametrize("effect", ["cancel", "idea"])
async def test_failed_turn_never_replays_completed_cancel_or_idea(settings, tokens, effect):
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    base = f"/v1/pet/{_ROBOT}"
    event = {"event_id": "committed-before-reply",
             "text": "Cancel the reminder." if effect == "cancel" else "Save the sorting idea."}
    calls = []
    entered, release = asyncio.Event(), asyncio.Event()
    outage = True
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test",
            headers=headers, trust_env=False,
        ) as client,
    ):
        rt = app.state.runtime
        initial = await client.post(f"{base}/reminders", json=_CHARGER)
        assert initial.status_code == 200, initial.text
        intent_id = initial.json()["id"]

        async def model(request):
            assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
            context = json.loads(json.loads(request.content)["messages"][-1]["content"])
            results = context.get("tool_results", [])
            calls.append(bool(results))
            if not results:
                call = ({"name": "remind", "arguments": {"op": "cancel", "intent_id": intent_id}}
                        if effect == "cancel" else {"name": "idea", "arguments": {
                            "op": "save", "summary": (
                                "Sort the buttons." if outage else "Organize the buttons."
                            ),
                        }})
                decision = {"action": "tool", "text": "", "tool_calls": [call]}
            elif outage:
                if effect == "idea":
                    entered.set()
                    await release.wait()
                return httpx.Response(503, json={"error": "Synthetic offline"})
            else:
                decision = {"action": "silence", "text": "", "tool_calls": []}
            return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(model), trust_env=False,
        ) as provider:
            rt.conversation.chat = OllamaChat(settings, provider)
            if effect == "idea":
                pending = asyncio.create_task(client.post(f"{base}/turn", json=event))
                try:
                    await asyncio.wait_for(entered.wait(), 3)
                    assert [idea.summary for idea in rt.memory.list_active_ideas(_ROBOT)] == [
                        "Sort the buttons.",
                    ]
                    pending.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await pending
                finally:
                    release.set()
                    await asyncio.gather(pending, return_exceptions=True)
            else:
                failed = await client.post(f"{base}/turn", json=event)
                assert failed.status_code == 503
                assert failed.json()["detail"] == "Model backend unavailable"
                assert rt.memory.get_standing_intent(intent_id).state == "canceled"
            outage = False
            retry = await client.post(f"{base}/turn", json=event)
            assert retry.status_code == 503
            assert retry.json()["detail"] == "Pet brain turn unavailable"
            assert calls == [False, True]
            stopped = await client.post(f"/v1/robots/{_ROBOT}/stop")
            assert stopped.status_code == 200, stopped.text
            after_stop = await client.post(f"{base}/turn", json=event)
            if after_stop.status_code == 200:
                reply = after_stop.json()
                assert reply["action"] == "silence" and not reply["text"]
                assert not reply["tool_results"]
            else:
                assert after_stop.status_code == 503
            assert calls == [False, True]
            assert rt.memory.get_standing_intent(intent_id).state == (
                "canceled" if effect == "cancel" else "armed"
            )
            assert [idea.summary for idea in rt.memory.list_active_ideas(_ROBOT)] == (
                ["Sort the buttons."] if effect == "idea" else []
            )


@pytest.mark.parametrize("boundary", ["after_commit", "before_commit", "read_only"])
async def test_caller_cancel_at_tool_result_boundary_keeps_only_completed_effect(
    settings, tokens, monkeypatch, boundary
):
    settings.pet_autostart_enabled = False
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    base = f"/v1/pet/{_ROBOT}"
    old_text = "List the reminder." if boundary == "read_only" else "Change it to Pack notebook."
    old = {"event_id": "cancel-at-tool-return", "text": old_text}
    correction = {"event_id": "new-correction", "text": "Change it to Pack laptop."}
    planning, second_waiter, begin_tool = asyncio.Event(), asyncio.Event(), asyncio.Event()
    trace, cancel_trace, completed = [], [], []
    active = True
    origin = duplicate = None
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test",
            headers=headers, trust_env=False,
        ) as client,
    ):
        rt = app.state.runtime
        seed = await client.post(f"{base}/reminders", json=_CHARGER)
        assert seed.status_code == 200, seed.text
        intent_id = seed.json()["id"]
        mem = rt.memory
        loop = asyncio.get_running_loop()
        real_update = mem.update_standing_intent
        real_list = pet_brain._load_local_active_intents
        real_turn = rt.pet.run_brain_turn
        callers = 0

        def cancel_origin():
            cancel_trace.append((origin.cancel(), origin.cancelling()))

        def record_child_return():
            assert asyncio.current_task() is not origin
            completed.append(rt.pet.turn_states[_ROBOT].generation)
            # Actual HTTP caller cancellation arrives before the child's
            # completed result await resumes, without changing turn generation.
            loop.call_soon(cancel_origin)

        def observe_update(*args, **kwargs):
            updated = real_update(*args, **kwargs)
            if active and boundary == "after_commit" and updated is not None:
                assert updated.message == "Pack notebook."
                assert mem.get_standing_intent(intent_id) == updated
                record_child_return()
            return updated

        def observe_list(*args, **kwargs):
            records = real_list(*args, **kwargs)
            if (
                active and boundary == "read_only" and not completed
                and trace == [(old_text, False)]
            ):
                assert records
                record_child_return()
            return records

        async def observe_turn(robot, turn, **kwargs):
            nonlocal callers
            if active and turn.source_event_id == old["event_id"]:
                callers += 1
                if callers == 2:
                    second_waiter.set()
            return await real_turn(robot, turn, **kwargs)

        monkeypatch.setattr(mem, "update_standing_intent", observe_update)
        monkeypatch.setattr(pet_brain, "_load_local_active_intents", observe_list)
        monkeypatch.setattr(rt.pet, "run_brain_turn", observe_turn)

        async def model(request):
            assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
            context = json.loads(json.loads(request.content)["messages"][-1]["content"])
            text, results = context["text"], context.get("tool_results", [])
            trace.append((text, bool(results)))
            if active:
                if len(trace) > 1:
                    return httpx.Response(503, json={"error": "Synthetic local model unavailable"})
                planning.set()
                await begin_tool.wait()
            if not results:
                args = ({"op": "list"} if boundary == "read_only" else {
                    "op": "update", "intent_id": intent_id,
                    "message": "Pack notebook." if text == old_text else "Pack laptop.",
                })
                decision = {"action": "tool", "text": "",
                            "tool_calls": [{"name": "remind", "arguments": args}]}
            else:
                assert results[-1]["ok"], results
                decision = {"action": "silence", "text": "", "tool_calls": []}
            return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(model), trust_env=False,
        ) as provider:
            rt.conversation.chat = OllamaChat(settings, provider)
            origin = asyncio.create_task(client.post(f"{base}/turn", json=old))
            try:
                await asyncio.wait_for(planning.wait(), 3)
                duplicate = asyncio.create_task(client.post(f"{base}/turn", json=old))
                await asyncio.wait_for(second_waiter.wait(), 3)
                if boundary == "before_commit":
                    cancel_origin()
                else:
                    begin_tool.set()
                outcomes = await asyncio.wait_for(
                    asyncio.gather(origin, duplicate, return_exceptions=True), 3,
                )
                assert all(isinstance(item, asyncio.CancelledError) for item in outcomes), (
                    outcomes, trace, cancel_trace,
                )
                assert origin.cancelled() and duplicate.cancelled()
                assert trace == [(old_text, False)] and cancel_trace == [(True, 1)]
                if boundary == "before_commit":
                    assert not completed
                else:
                    assert completed == [rt.pet.turn_states[_ROBOT].generation]
            finally:
                begin_tool.set()
                await asyncio.gather(
                    *[task for task in (origin, duplicate) if task is not None],
                    return_exceptions=True,
                )

            row = mem.get_standing_intent(intent_id)
            expected = "Pack notebook." if boundary == "after_commit" else _CHARGER["message"]
            assert row.message == expected
            active = False
            if boundary == "after_commit":
                newer = await client.post(f"{base}/turn", json=correction)
                assert newer.status_code == 200
                assert mem.get_standing_intent(intent_id).message == "Pack laptop."
                prior = len(trace)
                retry = await client.post(f"{base}/turn", json=old)
                assert retry.status_code == 503
                assert retry.json()["detail"] == "Pet brain turn unavailable"
                assert len(trace) == prior
                assert mem.get_standing_intent(intent_id).message == "Pack laptop."
            else:
                retry = await client.post(f"{base}/turn", json=old)
                assert retry.status_code == 200, retry.text
                assert trace == [(old_text, False), (old_text, False), (old_text, True)]
                result = mem.get_standing_intent(intent_id)
                expected = "Pack notebook." if boundary == "before_commit" else _CHARGER["message"]
                assert result.message == expected
                if boundary == "before_commit":
                    # A request owner with an already caught cancellation count
                    # must not be mistaken for a newly canceled active tool await.
                    async def fresh_after_caught_cancel():
                        task = asyncio.current_task()
                        task.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await asyncio.sleep(0)
                        assert task.cancelling() == 1
                        return await client.post(f"{base}/turn", json=correction)

                    fresh = await asyncio.create_task(fresh_after_caught_cancel())
                    assert fresh.status_code == 200, fresh.text
                    assert mem.get_standing_intent(intent_id).message == "Pack laptop."


@pytest.mark.parametrize("boundary", ["retry", "fresh", "retained", "evicted"])
async def test_reopened_duration_retry_cannot_answer_a_different_question(
    tmp_path, monkeypatch, boundary,
):
    from test_forgotten_turn_replay import _call, _decision, _durable_turn_session, _tools
    from test_phase7_virtual_sessions import _set_env_tokens

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {token}"}
    delay = "In five minutes."

    if boundary in {"retained", "evicted"}:
        capacity = 3 if boundary == "retained" else 2
        monkeypatch.setattr(pet_brain, "_MAX_COMPLETED_TURNS_PER_ROBOT", capacity)

    async def planner(context):
        if context["text"] == "Nice weather.":
            return _decision("silence")
        if context.get("tool_results"):
            return _decision("silence")
        if context.get("timer_answer", {}).get("has_current_task"):
            return _tools(_call("timer", "remind", op="create"))
        return _decision("speak", "How long?")

    async def check_bread(rt, ask, tea):
        question = await ask("bread", "Remind me in a bit to check the bread.")
        assert "How long" in question.raise_for_status().json()["text"]
        if boundary != "fresh":
            (await ask("tea-delay", delay)).raise_for_status()
            assert list(rt.memory.list_standing_intents(_ROBOT)) == [tea]
        (await ask("bread-delay", delay)).raise_for_status()
        rows = rt.memory.list_standing_intents(_ROBOT)
        assert tea in rows
        bread, = [r for r in rows if r != tea]
        assert bread.trigger_kind == "timer" and bread.message == "Remind you to check the bread"
        assert bread.source_event_id == "bread" and bread.due_at == bread.created_at + 300

    async with _durable_turn_session(tmp_path, auth, planner) as (rt, _, ask, *_):
        question = await ask("tea", "Remind me in a bit to stir the tea.")
        assert "How long" in question.raise_for_status().json()["text"]
        (await ask("tea-delay", delay)).raise_for_status()
        tea, = rt.memory.list_standing_intents(_ROBOT)
        assert tea.trigger_kind == "timer" and tea.message == "Remind you to stir the tea"
        assert tea.source_event_id == "tea" and tea.due_at == tea.created_at + 300
        if boundary in {"retained", "evicted"}:
            (await ask("weather", "Nice weather.")).raise_for_status()
            await check_bread(rt, ask, tea)
            return

    async with _durable_turn_session(tmp_path, auth, planner) as (rt, _, ask, *_):
        await check_bread(rt, ask, tea)


@pytest.mark.parametrize("requested_minutes", [2, 10])
async def test_relative_timer_edit_uses_requested_duration(
    tmp_path, monkeypatch, requested_minutes,
):
    import time

    from test_forgotten_turn_replay import _call, _decision, _durable_turn_session, _tools
    from test_phase7_virtual_sessions import _set_env_tokens

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {token}"}
    now = 1_800_000_000.0
    monkeypatch.setattr(time, "time", lambda: now)

    async def planner(context):
        if context.get("tool_results"):
            return _decision("silence")
        if context["text"].startswith("Remind me"):
            return _tools(_call(
                "create", "remind", op="create", trigger_kind="timer",
                trigger_query="tea", message="Tea.", due_at=now + 120,
            ))
        timer, = context["standing_intents"]
        return _tools(_call(
            "edit", "remind", op="update", intent_id=timer["id"], due_at=now + 120,
        ))

    async with _durable_turn_session(tmp_path, auth, planner) as (rt, _, ask, *_):
        (await ask("tea", "Remind me in five minutes to pour tea.")).raise_for_status()
        before, = rt.memory.list_standing_intents(_ROBOT)
        assert before.due_at == now + 300
        now += 30
        text = f"Change the tea reminder to {requested_minutes} minutes from now."
        response = (await ask("later", text)).raise_for_status().json()
        after, = rt.memory.list_standing_intents(_ROBOT)
        assert (after.id, after.message) == (before.id, before.message)
        if requested_minutes != 2 and not any(
            r["data"].get("updated") for r in response["tool_results"]
        ):
            assert after == before
            return
        assert after.revision == before.revision + 1
        assert after.due_at == now + requested_minutes * 60
