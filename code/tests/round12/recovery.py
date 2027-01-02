"""S15: real timer, selected model, tracked lookup and app-lifespan recovery."""
import asyncio
import json
import threading
import time
from contextlib import AsyncExitStack

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.memory import MemoryStore
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens

RID = "robot-01"
TURN = f"/v1/pet/{RID}/turn"
NOTE_ID = "s15-fixture-note"
NOTE = "Synthetic silver key next to AMBER NOTEBOOK"


async def _offer_timer_tasks(rt):
    await rt.pet._offer_due_timers()
    return [
        task for task, (robot, kind) in rt.pet._owned_task_meta.items()
        if robot == RID and kind in ("standing_floor", "standing_intent")
    ]


async def test_s15_selected_model_timer_lookup_shutdown_reopen(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    headers = {"Authorization": f"Bearer {token}"}
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    endpoint, selected = settings.model_endpoint_url, settings.model_name
    unavailable = False
    stage = "create"
    calls = []
    payloads = []
    reminders = {}
    ledger = []

    def model(request):
        if request.method == "GET":
            assert str(request.url) == endpoint + "/api/tags" and not request.content
            calls.append("catalog")
            return httpx.Response(503) if unavailable else httpx.Response(
                200, json={"models": [{"name": selected}]},
            )
        payload = json.loads(request.content)
        assert str(request.url) == endpoint + "/api/chat" and payload["model"] == selected
        calls.append("chat")
        payloads.append(payload)
        if unavailable:
            return httpx.Response(503, text="synthetic selected model offline")
        context = json.loads(payload["messages"][1]["content"])
        if context.get("tool_results") or payload["messages"][-1]["role"] == "tool":
            decision = {"action": "silence"}
        elif stage == "create":
            decision = {"action": "tool", "tool_calls": [{"name": "remind", "arguments": {
                "op": "create", "trigger_kind": "timer", "trigger_query": "owner request",
                "message": "Owner timer", "scope": "private",
            }}]}
        elif stage == "lookup":
            decision = {"action": "tool", "tool_calls": [{"name": "recall", "arguments": {
                "op": "read", "event_ids": [NOTE_ID],
            }}]}
        else:
            decision = {"action": "speak", "text": "Reply: " + context["text"]}
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    class Speaker(SimulatedSpeaker):
        async def say(self, robot, text, *, permission_check=None, utterance_id=None):
            claimed = None
            if text in reminders:
                claimed = self.runtime.memory.get_standing_intent(reminders[text])
                assert claimed.state == "claimed" and claimed.delivery_count == 0
                assert claimed.attempt_id == utterance_id and utterance_id
            await super().say(robot, text, permission_check=permission_check,
                              utterance_id=utterance_id)
            if claimed is not None:
                receipt = self.last_playback_receipt_for(robot.id)
                assert receipt.utterance_id == claimed.attempt_id
                assert receipt.status == "completed" and receipt.confirmed is True
                ledger.append((claimed.id, receipt))

    async def open_app(stack, current_settings, local):
        speaker = Speaker(confirm_playback=True)
        chat = OllamaChat(current_settings, local)
        runtime = await Runtime.create(current_settings, chat=chat, speaker=speaker)
        speaker.runtime = runtime
        app = create_app(current_settings, runtime=runtime)
        rt, client = await stack.enter_async_context(_open_app(app))
        assert rt is runtime and rt.conversation.chat is chat
        # Explicit scheduler wakes exercise production admission/worker without
        # an unrelated background activity loop or real acoustic VAD.
        rt.pet.states[RID].enabled = True
        rt.pet.voice_monitor_ready = True
        return rt, client, speaker, chat

    async def ask(client, event, text):
        response = await client.post(TURN, headers=headers, json={"event_id": event, "text": text})
        assert response.status_code == 200, response.text
        return response.json()

    async def wake(rt):
        await asyncio.wait_for(asyncio.gather(*(await _offer_timer_tasks(rt))), timeout=3)

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local:
        async with AsyncExitStack() as stack:
            rt, client, spk, chat = await open_app(stack, settings, local)
            for event, text, delay in (
                ("due-request", "Remind me in five minutes to stretch.", 300),
                ("future-request", "Remind me in ten minutes to water the plant.", 600),
            ):
                out = await ask(client, event, text)
                receipt, = out["tool_results"]
                assert receipt["ok"] and receipt["data"]["created"]
                saved = rt.memory.get_standing_intent(receipt["data"]["intent_id"])
                assert saved.source_event_id == event and saved.scope == "private"
                assert saved.due_at == now + delay and saved.state == "armed"
                reminders[saved.message] = saved.id
                if delay == 300:
                    timer = saved
                else:
                    future = saved
            assert not spk.spoken and timer.message != future.message
            assert rt.memory.due_timer(RID) is None
            assert rt.memory.remember(RID, NOTE_ID, NOTE, kind="object",
                                      source_robot=RID, witnessed=True)

            stage = "normal"
            unavailable = True
            now = timer.due_at + 1
            failed = await client.post(TURN, headers=headers, json={
                "event_id": "offline", "text": "Hello while offline.",
            })
            assert failed.status_code == 503
            assert failed.json() == {"detail": "Model backend unavailable"}
            before = len(calls)
            await wake(rt)
            assert calls[before:] == ["catalog"], rt.pet.states[RID].last_initiative_gate_reason
            assert rt.memory.get_standing_intent(timer.id) == timer
            assert timer.attempt_id is None and timer.delivery_count == 0
            assert rt.memory.get_standing_intent(future.id) == future
            assert not ledger and not spk.spoken
            assert rt.pet.states[RID].last_initiative_gate_reason == "provider_unavailable"

            unavailable = False
            before = len(calls)
            await wake(rt)
            await wake(rt)
            assert calls[before:] == ["catalog"]
            delivered = rt.memory.get_standing_intent(timer.id)
            assert delivered.state == "delivered" and delivered.delivery_count == 1
            assert delivered.attempt_id is None and delivered.revision == timer.revision + 2
            assert delivered.source_event_id == timer.source_event_id
            assert spk.spoken == [(RID, timer.message)]
            assert [item[0] for item in ledger] == [timer.id]
            assert rt.memory.get_standing_intent(future.id) == future
            assert rt.conversation.chat is chat and chat.client is local
            assert (settings.model_endpoint_url, settings.model_name) == (endpoint, selected)
            replies = []
            for i, text in enumerate(("Hello again.", "Tell me something new.", "Thanks Pip.")):
                out = await ask(client, f"recovered-{i}", text)
                assert out["text"] == "Reply: " + text and not out["motor_authorized"]
                replies.append((RID, out["text"]))
            assert spk.spoken == [(RID, timer.message), *replies]

            # Hold only the real requested SQLite read, after obtaining the row.
            entered, drain_entered = asyncio.Event(), asyncio.Event()
            release, finished = threading.Event(), threading.Event()
            loop = asyncio.get_running_loop()
            actual_read = rt.memory.get_episode
            actual_drain = rt.conversation.drain_memory_reads

            def held_read(robot, event):
                row = actual_read(robot, event)
                if robot == RID and event == NOTE_ID:
                    assert row.summary == NOTE
                    loop.call_soon_threadsafe(entered.set)
                    assert release.wait(8)
                    finished.set()
                return row

            async def traced_drain():
                drain_entered.set()
                await actual_drain()
                assert finished.is_set() and not rt.conversation.has_pending_memory_reads()

            monkeypatch.setattr(rt.memory, "get_episode", held_read)
            monkeypatch.setattr(rt.conversation, "drain_memory_reads", traced_drain)
            stage = "lookup"
            before = len(payloads)
            lookup = asyncio.create_task(client.post(TURN, headers=headers, json={
                "event_id": "held-lookup", "text": "Read my stored note.",
            }))
            close = None
            try:
                await asyncio.wait_for(entered.wait(), 2)
                assert rt.conversation.has_pending_memory_reads() and not finished.is_set()
                close = asyncio.create_task(stack.aclose())
                await asyncio.wait_for(drain_entered.wait(), 3)
                assert not close.done() and not rt.process_shutdown_confirmed
                assert rt.conversation.has_pending_memory_reads() and not finished.is_set()
            finally:
                release.set()
                if close is not None:
                    await asyncio.wait_for(close, 6)
            old, = await asyncio.gather(lookup, return_exceptions=True)
            assert finished.is_set() and rt.process_shutdown_confirmed
            assert not rt.conversation.has_pending_memory_reads()
            assert rt._closed and rt.pet._closed and rt.client.is_closed and client.is_closed
            assert not any(not task.done() for task in rt.pet._owned_task_meta)
            assert len(payloads[before:]) == 1 and NOTE not in json.dumps(payloads[before:])
            if isinstance(old, httpx.Response):
                assert NOTE not in old.text
                assert old.status_code == 503 or (
                    old.status_code == 200 and old.json()["action"] == "silence"
                )
            else:
                assert isinstance(old, asyncio.CancelledError), old
            assert spk.spoken == [(RID, timer.message), *replies]
            assert len(ledger) == 1
            status = old.status_code if isinstance(old, httpx.Response) else type(old)
            print("drained lookup", status, "confirmed", rt.process_shutdown_confirmed)

        # Reopen a fresh app and provider adapter on the same private SQLite.
        db_path = settings.memory_dir / f"{RID}.sqlite3"
        identity = (db_path.stat().st_dev, db_path.stat().st_ino)
        async with AsyncExitStack() as stack:
            fresh_settings = _make_settings(tmp_path)
            fresh_settings.pet_autostart_enabled = False
            stage = "normal"
            reopened, client, fresh_spk, _ = await open_app(stack, fresh_settings, local)
            assert reopened is not rt and reopened.memory is not rt.memory
            assert reopened.memory.root == rt.memory.root
            assert (db_path.stat().st_dev, db_path.stat().st_ino) == identity
            assert reopened.memory.get_episode(RID, NOTE_ID).summary == NOTE
            assert reopened.memory.get_standing_intent(timer.id) == delivered
            assert reopened.memory.get_standing_intent(future.id) == future
            armed = reopened.memory.list_standing_intents(RID, states=("armed",))
            assert {it.id for it in armed} == {future.id}
            before = len(calls)
            await wake(reopened)
            assert not fresh_spk.spoken and len(ledger) == 1 and len(calls) == before
            now = future.due_at + 1
            await wake(reopened)
            await wake(reopened)
            assert fresh_spk.spoken == [(RID, future.message)]
            assert [item[0] for item in ledger] == [timer.id, future.id]
            assert ledger[0][1].utterance_id != ledger[1][1].utterance_id
            assert reopened.memory.get_standing_intent(timer.id) == delivered
            fresh_delivered = reopened.memory.get_standing_intent(future.id)
            assert fresh_delivered.state == "delivered" and fresh_delivered.delivery_count == 1
            assert not reopened.coordinator.has_motion_authority(RID)
            print("confirmed independent deliveries", [
                (item[0], item[1].utterance_id) for item in ledger
            ])


@pytest.mark.parametrize("cancel", [True, False], ids=["owner-cancels", "retained-control"])
async def test_cancel_due_timer_while_selected_model_unavailable(tmp_path, monkeypatch, cancel):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = settings.camera_enabled = False
    wall = [1_800_000_000.0]
    monkeypatch.setattr(time, "time", lambda: wall[0])
    path = f"/v1/pet/{RID}/reminders"
    auth = {"Authorization": f"Bearer {token}"}
    model_name, model_url = settings.model_name, settings.model_endpoint_url
    old_text, fresh_text = "Time for the cobalt tea.", "Check the amber notebook."
    entered, release, restored = (asyncio.Event() for _ in range(3))
    phase = "offline"
    requests, submitted = [], []

    async def model(request):
        assert request.method == "GET" and str(request.url) == model_url + "/api/tags"
        assert not request.content
        requests.append(phase)
        if phase == "offline":
            return httpx.Response(503)
        if phase == "held-recovery":
            entered.set()
            await release.wait()
            restored.set()
        return httpx.Response(200, json={"models": [{"name": model_name}]})

    class Speaker(SimulatedSpeaker):
        async def say(self, robot, text, *, permission_check=None, utterance_id=None):
            claimed, = [item for item in runtime.memory.list_standing_intents(robot.id)
                        if item.state == "claimed" and item.attempt_id == utterance_id]
            assert claimed.message == text
            await super().say(
                robot, text, permission_check=permission_check, utterance_id=utterance_id,
            )
            receipt = self.last_playback_receipt_for(robot.id)
            assert receipt.utterance_id == claimed.attempt_id and receipt.confirmed
            submitted.append((claimed.id, receipt.utterance_id, text))

    speaker = Speaker(confirm_playback=True)
    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider:
        runtime = Runtime(settings, chat=OllamaChat(settings, provider), speaker=speaker)
        async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
            rt.pet.states[RID].enabled = True  # Explicit, deterministic scheduler offers below.
            rt.pet.set_voice_monitor_ready(True)

            async def create(event, text, due):
                return (await client.post(path, headers=auth, json={
                    "trigger_kind": "timer", "trigger_query": text, "message": text,
                    "due_at": due, "source_event_id": event, "scope": "private",
                })).raise_for_status().json()

            async def rows():
                data = (await client.get(path, headers=auth)).raise_for_status().json()
                return {row["id"]: row for row in data["reminders"]}

            async def wake():
                await asyncio.wait_for(asyncio.gather(*(await _offer_timer_tasks(rt))), timeout=3)

            old = await create("outage-old", old_text, wall[0] + 5)
            wall[0] += 10
            await wake()
            assert requests == ["offline"] and speaker.spoken == []
            assert (await rows())[old["id"]] == old
            assert rt.pet.states[RID].last_initiative_gate_reason == "provider_unavailable"
            fresh = await create("outage-fresh", fresh_text, wall[0] + 20)
            assert fresh["id"] != old["id"] and fresh["delivery_count"] == 0

            phase = "held-recovery"
            pending = await _offer_timer_tasks(rt)
            try:
                await asyncio.wait_for(entered.wait(), 1)
                assert pending and not any(task.done() for task in pending)
                assert (await rows())[old["id"]] == old and not submitted
                if cancel:
                    retired = (await client.delete(
                        path + "/" + old["id"], headers=auth,
                    )).raise_for_status().json()
                    assert retired["state"] == "canceled"
                    assert retired["revision"] == old["revision"] + 1
                else:
                    retired = old
                assert not restored.is_set() and not submitted
            finally:
                phase = "ready"
                release.set()
                await asyncio.wait_for(asyncio.gather(*pending), timeout=3)
            assert restored.is_set() and requests == ["offline", "held-recovery"]
            after = await rows()
            expected = [] if cancel else [(RID, old_text)]
            assert speaker.spoken == expected
            assert after[old["id"]]["state"] == ("canceled" if cancel else "delivered")
            assert after[old["id"]]["delivery_count"] == int(not cancel)
            if cancel:
                assert after[old["id"]] == retired
            assert after[fresh["id"]] == fresh
            await wake()
            assert requests == ["offline", "held-recovery"] and speaker.spoken == expected

            wall[0] += 21
            await wake()
            final = await rows()
            assert speaker.spoken == expected + [(RID, fresh_text)]
            expected_ids = [fresh["id"]] if cancel else [old["id"], fresh["id"]]
            assert [item[0] for item in submitted] == expected_ids
            assert len({item[1] for item in submitted}) == len(submitted)
            assert final[fresh["id"]]["state"] == "delivered"
            assert final[fresh["id"]]["delivery_count"] == 1
            assert final[old["id"]] == after[old["id"]]
            await wake()
            assert requests == ["offline", "held-recovery", "ready"]
            assert not rt.coordinator.has_motion_authority(RID)
            assert (await rows()) == final
            print("S15", cancel, "old", final[old["id"]]["state"], "fresh", submitted,
                  "probes", requests)

    reopened = MemoryStore(settings.memory_dir, [RID])
    assert reopened.get_standing_intent(old["id"]).state == ("canceled" if cancel else "delivered")
    assert reopened.get_standing_intent(fresh["id"]).delivery_count == 1
    assert reopened.due_timer(RID) is None
