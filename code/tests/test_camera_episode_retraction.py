"""DOT-093: editing or deleting a camera memory must also retire its prompt copy."""

from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.sleep_clock import validate_elapsed_with_sleep
from desk_robot.vision import SceneChange
from standing_cue_fixture import match_stored_standing_cue
from test_pet import ChangingCamera, wait_for


@asynccontextmanager
async def _camera_session(fleet, tokens, edit_source, mutation):
    rid = "robot-01"
    description = "A visitor walked up to the desk."

    comparisons = 0

    async def compare(before, after):
        nonlocal comparisons
        comparisons += 1
        return SceneChange("person", description, .96)

    async def silent(context, available_tools, *, turn_generation=0):
        return BrainDecision(action="silence", turn_generation=turn_generation)

    fleet.voice_vision_tools_enabled = fleet.voice_memory_tools_enabled = True
    fleet.model_endpoint_url = "http://127.0.0.1:11434"
    app = create_app(fleet)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver",
            headers={"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"},
        ) as client,
    ):
        rt = app.state.runtime
        pet = rt.pet
        pet.interval = .01
        pet.heads = {rid: ChangingCamera()}
        pet.scene = SimpleNamespace(compare=compare)
        rt.conversation.chat = SimpleNamespace(decide=silent)
        state = pet.states[rid]
        pet.start(rid)
        await wait_for(lambda: state.scene_checkpoint is not None and pet._speech_task is None)
        checkpoint = state.scene_checkpoint
        source = pet._stored_change_event_ids[(rid, id(checkpoint.change))]
        assert checkpoint.summary(pet, rid)["description"] == description
        assert rt.memory.remember(rid, "book", "A book", kind="scene",
                                  source_robot=rid, witnessed=True)
        target = source if edit_source else "book"

        async def mutate():
            path = f"/v1/pet/{rid}/memories/{target}"
            if mutation == "correct":
                before = rt.memory.get_episode(rid, target)
                provenance = rt.memory.get_camera_provenance(rid, target)
                assert (provenance is not None) == edit_source
                text = "A coat was on the chair." if edit_source else "A notebook"
                response = await client.patch(path, json={"summary": text})
                assert response.status_code == 200 and response.json()["corrected"] is True
                current = rt.memory.get_episode(rid, target)
                assert current == replace(before, summary=text) and current.operator_edited
                assert rt.memory.get_camera_provenance(rid, target) == provenance
            else:
                response = await client.delete(path)
                assert response.status_code == 200 and response.json()["removed"]
                assert rt.memory.get_episode(rid, target) is None
            assert rt.memory.get_episode(rid, "book" if edit_source else source) is not None

        try:
            yield rt, rid, description, mutate, target, client
        finally:
            assert comparisons == 1, "a second scene comparison confounded the fixture"


@pytest.mark.parametrize("mutation", ["delete", "correct"])
@pytest.mark.parametrize("edit_source", [False, True], ids=["book", "source"])
async def test_pet_status_after_camera_episode_edit(fleet, tokens, edit_source, mutation):
    async with _camera_session(fleet, tokens, edit_source, mutation) as session:
        _, rid, description, mutate, _, client = session

        async def status():
            response = await client.get(f"/v1/pet/{rid}")
            return response.raise_for_status().json()

        before = await status()
        assert before["last_event"] == description
        await mutate()
        after = await status()
        assert after["observation_events"] == before["observation_events"]
        current = after["last_event"]
        if edit_source:
            assert description not in (current or "")
        else:
            assert current == description


@pytest.mark.parametrize("mutation", ["delete", "correct"])
@pytest.mark.parametrize("edit_source", [False, True], ids=["book", "source"])
async def test_next_prompt_after_camera_episode_edit(fleet, tokens, edit_source, mutation):
    prompts = []

    async def record(context, available_tools, *, turn_generation=0):
        age, _ = validate_elapsed_with_sleep(
            checkpoint.received_at, checkpoint.received_continuous_at, require_continuous=True,
        )
        assert age is not None and age <= pet.max_observation_age
        prompts.append(context["observations"].get("latest_change"))
        return BrainDecision(action="silence", turn_generation=turn_generation)

    async with _camera_session(fleet, tokens, edit_source, mutation) as session:
        rt, rid, description, mutate, _, _ = session
        pet = rt.pet
        checkpoint = pet.states[rid].scene_checkpoint
        await mutate()
        turn = InteractionTurn(
            rid, pet.turn_states[rid].generation, "human", "How is your day going?",
            is_directed=True, source_event_id="after-edit",
        )
        await pet.run_brain_turn(rid, turn, chat=SimpleNamespace(decide=record))
        latest, = prompts
        if edit_source:
            assert latest is None
        else:
            assert latest["description"] == description


@pytest.mark.parametrize("mutation", ["delete", "correct"])
@pytest.mark.parametrize("edit_source", [False, True], ids=["book", "source"])
async def test_camera_edit_while_project_edit_is_pending(fleet, tokens, edit_source, mutation):
    await _journal_edit(fleet, tokens, edit_source, mutation, after_commit=False)


@pytest.mark.parametrize("mutation", ["delete", "correct"])
@pytest.mark.parametrize("edit_source", [False, True], ids=["book", "source"])
async def test_camera_edit_after_project_edit_commits(fleet, tokens, edit_source, mutation):
    await _journal_edit(fleet, tokens, edit_source, mutation, after_commit=True)


async def _journal_edit(fleet, tokens, edit_source, mutation, *, after_commit):
    offered = []
    async with _camera_session(fleet, tokens, edit_source, mutation) as session:
        rt, rid, description, mutate, target, _ = session
        project = rt.memory.create_project(rid, "Visitor journal", "Keep a desk sketch")

        async def revise(context, available_tools, *, turn_generation=0):
            if context.get("tool_results"):
                return BrainDecision(action="silence", turn_generation=turn_generation)
            latest = context["observations"]["latest_change"]
            assert latest["description"] == description and "idea" in available_tools
            shown, = context["active_projects"]
            assert shown["id"] == project.id
            offered.append(shown["revision"])
            args = {
                "op": "update_project", "project_id": shown["id"],
                "expected_revision": shown["revision"], "summary": latest["description"],
            }
            # Operator mutation after prompt capture, before the planner returns.
            if not after_commit:
                await mutate()
            return BrainDecision(
                action="tool", turn_generation=turn_generation,
                tool_calls=(ToolCall("edit", "idea", args, turn_generation=turn_generation),),
            )

        turn = InteractionTurn(
            rid, rt.pet.turn_states[rid].generation, "human",
            "Update my visitor journal from the last remembered desk observation.",
            is_directed=True, source_event_id="revise-journal",
        )
        await rt.pet.run_brain_turn(rid, turn, chat=SimpleNamespace(decide=revise))
        assert offered == [project.revision]
        if after_commit:
            committed = rt.memory.get_project(rid, project.id)
            assert (committed.summary, committed.revision) == (description, project.revision + 1)
            # An independent record with identical words is not a camera derivative.
            story = rt.memory.create_project(rid, "Fiction", description)
            await mutate()
        episode = rt.memory.get_episode(rid, target)
        assert (episode is None) == (mutation == "delete")
        after = rt.memory.get_project(rid, project.id)

    reopened = create_app(fleet)
    async with reopened.router.lifespan_context(reopened):
        current = reopened.state.runtime
        fresh = current.memory
        assert fresh is not rt.memory and fresh.get_episode(rid, target) == episode
        if mutation == "correct":
            assert fresh.get_episode(rid, target).operator_edited
        saved = fresh.get_project(rid, project.id)
        assert saved == after
        assert saved is not None
        if after_commit:
            assert fresh.get_project(rid, story.id) == story
            prompts = []

            async def read(context, available_tools, *, turn_generation=0):
                prompts.append({p["id"]: p["summary"] for p in context["active_projects"]})
                return BrainDecision(action="silence", turn_generation=turn_generation)

            turn = InteractionTurn(
                rid, current.pet.turn_states[rid].generation, "human",
                "What are my current projects?", is_directed=True, source_event_id="reopen",
            )
            await current.pet.run_brain_turn(rid, turn, chat=SimpleNamespace(decide=read))
            shown, = prompts
            assert shown[story.id] == description
            assert shown[project.id] == saved.summary
            if edit_source:
                assert description not in saved.summary
            else:
                assert saved == committed
            return
        expected = (project.summary, project.revision) if edit_source else (
            description, project.revision + 1,
        )
        assert (saved.summary, saved.revision) == expected


@pytest.mark.parametrize("deleted", ["blue", "red"])
def test_reopened_owner_words_survive_replaced_sighting(tmp_path, deleted):
    from desk_robot.memory import MemoryStore
    from desk_robot.pet_brain import _load_local_active_projects

    rid = "robot-01"
    db = MemoryStore(tmp_path, [rid])
    game = db.create_project(rid, "Guess", "Keep score", next_experiment="Round two")
    words = "The key was blue"
    for event, at in (("blue", 100.0), ("red", 200.0)):
        assert db.remember(
            rid, event, f"{event} key", kind="object", source_robot=rid,
            witnessed=True, observed_at=at,
        )
    first = db.update_project(
        rid, game.id, game.revision, summary=words, source_event_id="blue",
        desk_observation=lambda: ("blue key", 100.0),
    )
    assert first.summary == words
    second = db.update_project(
        rid, game.id, first.revision, summary="The key was red",
        next_experiment="Why red?", source_event_id="red",
        desk_observation=lambda: ("red key", 200.0),
    )
    assert second.summary == "The key was red"
    # Operator edits carry no model turn ID. Reuse the exact words from the old sighting.
    owner = db.update_project(rid, game.id, second.revision, summary=words)
    assert owner.observation_event_id == "red" and owner.next_experiment == "Why red?"
    assert db.forget_episode(rid, deleted)

    fresh = MemoryStore(tmp_path, [rid])
    assert fresh.get_episode(rid, deleted) is None
    assert fresh.get_episode(rid, "red" if deleted == "blue" else "blue") is not None
    row, = _load_local_active_projects(SimpleNamespace(memory=fresh), rid, query_text="", habits=())
    assert row["summary"] == words and owner.revision == 4
    assert row["revision"] == owner.revision + int(deleted == "red")
    if deleted == "blue":
        assert row["observation"]["label"] == "red key"
        assert row["next_experiment"] == "Why red?"
    else:
        assert "observation" not in row and row["next_experiment"] == "Round two"


@pytest.mark.parametrize("edit_source", [False, True], ids=["book", "visitor"])
async def test_camera_forget_keeps_owner_reminder_after_reopen(fleet, tokens, edit_source):
    async with _camera_session(fleet, tokens, edit_source, "delete") as session:
        rt, rid, _, mutate, _, client = session
        change = rt.pet.states[rid].scene_checkpoint.change
        source = rt.pet._stored_change_event_ids[(rid, id(change))]

        async def create(event, message):
            response = await client.post(f"/v1/pet/{rid}/reminders", json={
                "trigger_kind": "visual", "trigger_query": "red notebook",
                "source_event_id": event, "message": message,
            })
            row = rt.memory.get_standing_intent(response.raise_for_status().json()["id"])
            assert row.source_event_id == event and row.state == "armed"
            return row

        linked = await create(source, "Show the visitor the notebook.")
        owner = await create("packing-request", "Pack the notebook.")
        assert linked.id != owner.id
        await mutate()

    fleet.pet_autostart_enabled = False
    app = create_app(fleet)
    async with app.router.lifespan_context(app):
        fresh = app.state.runtime
        assert fresh.memory is not rt.memory
        assert fresh.memory.get_standing_intent(owner.id) == owner
        assert fresh.memory.get_standing_intent(linked.id) == (None if edit_source else linked)
        if edit_source:
            fresh.pet.set_voice_monitor_ready(True)
            speaker = SimulatedSpeaker(confirm_playback=True)
            fresh.conversation.speaker = speaker
            delivered = await match_stored_standing_cue(fresh.pet, rid, "Red notebook on desk")
            assert delivered == [owner.id] and speaker.spoken == [(rid, owner.message)]
            saved = fresh.memory.get_standing_intent(owner.id)
            assert saved.state == "delivered" and saved.delivery_count == 1


@pytest.mark.parametrize("edit_source", [False, True], ids=["book", "visitor"])
async def test_camera_forget_after_reminder_claim(fleet, tokens, edit_source):
    import asyncio

    entered, release = asyncio.Event(), asyncio.Event()

    class HeldSpeaker(SimulatedSpeaker):
        @asynccontextmanager
        async def session(self, robots):
            async with super().session(robots):
                entered.set()
                await release.wait()
                yield

    async with _camera_session(fleet, tokens, edit_source, "delete") as session:
        rt, rid, _, mutate, _, _ = session
        change = rt.pet.states[rid].scene_checkpoint.change
        source = rt.pet._stored_change_event_ids[(rid, id(change))]
        # Shared so the visitor's presence cannot independently veto delivery.
        item = rt.memory.create_standing_intent(
            rid, "visual", "red notebook", "Show the notebook.",
            source_event_id=source, scope="shared",
        )
        speaker = HeldSpeaker(confirm_playback=True)
        rt.conversation.speaker = speaker
        task = asyncio.create_task(match_stored_standing_cue(rt.pet, rid, "Red notebook on desk"))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            claim = rt.memory.get_standing_intent(item.id)
            assert claim.state == "claimed" and claim.attempt_id and not claim.delivery_count
            assert not speaker.spoken and speaker.last_playback_receipt_for(rid) is None
            await mutate()
            assert rt.memory.get_standing_intent(item.id) == (None if edit_source else claim)
            release.set()
            delivered = await asyncio.wait_for(task, 5)
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        saved = rt.memory.get_standing_intent(item.id)
        confirmed = speaker.last_playback_confirmed_for(rid, utterance_id=claim.attempt_id)
        if edit_source:
            assert delivered == [] and not speaker.spoken and not confirmed and saved is None
        else:
            assert delivered == [item.id] and speaker.spoken == [(rid, item.message)]
            assert confirmed and saved.state == "delivered" and saved.delivery_count == 1

    fleet.pet_autostart_enabled = False
    app = create_app(fleet)
    async with app.router.lifespan_context(app):
        store = app.state.runtime.memory
        assert store is not rt.memory and store.get_standing_intent(item.id) == saved


@pytest.mark.parametrize("edit_source", [False, True], ids=["book", "visitor"])
@pytest.mark.parametrize("scope", ["private", "shared"])
async def test_forget_keeps_fresh_bystander_protection(fleet, tokens, edit_source, scope):
    async with _camera_session(fleet, tokens, edit_source, "delete") as session:
        rt, rid, _, mutate, _, _ = session
        checkpoint = rt.pet.states[rid].scene_checkpoint
        speaker = SimulatedSpeaker(confirm_playback=True)
        rt.conversation.speaker = speaker
        reminder = rt.memory.create_standing_intent(
            rid, "visual", "red notebook", "Pack the notebook.",
            source_event_id="packing-request", scope=scope,
        )
        await mutate()
        delivered = await match_stored_standing_cue(rt.pet, rid, "Red notebook on desk")
        age, _ = validate_elapsed_with_sleep(
            checkpoint.received_at, checkpoint.received_continuous_at, require_continuous=True,
        )
        assert age is not None and age <= rt.pet.max_observation_age
        saved = rt.memory.get_standing_intent(reminder.id)
        if scope == "private":
            assert not delivered and not speaker.spoken
            # A known-unsent claim can be released without consuming the reminder.
            assert saved is not None and saved.revision >= reminder.revision
            assert replace(
                saved, revision=reminder.revision, updated_at=reminder.updated_at,
            ) == reminder
        else:
            assert delivered == [reminder.id] and speaker.spoken == [(rid, reminder.message)]
            assert saved.state == "delivered" and saved.delivery_count == 1


@pytest.mark.parametrize("forget", [False, True], ids=["retained", "deleted"])
async def test_scheduled_recall_edit_after_source_decision(tmp_path, monkeypatch, forget):
    from desk_robot.runtime import Runtime
    from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens
    from test_project_brain_tool_outcome import _native_project_calls
    from test_project_week import _activity_prompt, _measure_activity, _say

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = settings.camera_enabled = False
    rid, source = "robot-01", "violin-report"
    detail = "The violin case is in the cedar cabinet."
    proposals = []

    async def planner(request):
        prompt = _activity_prompt(request)
        assert prompt["role"] == "initiative"
        rows = prompt.get("tool_results", [])
        if not rows:
            assert b"cedar cabinet" not in request.content
            call = {"name": "recall", "arguments": {
                "op": "search", "scope": "memory", "query": "violin",
            }}
            return httpx.Response(200, json={"message": {"tool_calls": [{"function": call}]}})
        if rows[-1]["name"] == "idea":
            return _say('{"action":"silence"}')
        receipt, = rows
        assert receipt["name"] == "recall" and receipt["ok"]
        card, = receipt["data"]["memory_recall"]["episodes"]
        assert card["event_id"] == source and card["summary"] == detail
        shown, = prompt["active_projects"]
        assert shown["id"] == project.id and shown["revision"] == project.revision
        # Settle the deletion after Recall, before returning this same model decision.
        if forget:
            response = await client.delete(f"/v1/pet/{rid}/memories/{source}")
            assert response.raise_for_status().json()["removed"]
        proposals.append(card["event_id"])
        return _native_project_calls([{
            "op": "update_project", "project_id": shown["id"], "summary": card["summary"],
        }])

    runtime = Runtime(settings, speaker=SimulatedSpeaker(confirm_playback=True))
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(planner), trust_env=False) as provider,
        _open_app(create_app(settings, runtime=runtime)) as (rt, client),
    ):
        client.headers["Authorization"] = f"Bearer {token}"
        rt.conversation.chat.client = provider
        project = rt.memory.create_project(rid, "Music notebook", "Choose a subject")
        assert rt.memory.remember(
            rid, source, detail, kind="heard_human", source_robot=rid, witnessed=True,
        )
        # Keep the requested detail out of the initial recent-memory preview.
        for i in range(13):
            assert rt.memory.remember(
                rid, f"desk-{i}", f"Notebook page {i}", kind="heard_human",
                source_robot=rid, witnessed=True,
            )
        *_, receipts = await _measure_activity(rt, desk=False)
        assert proposals == [source] and not rt.conversation.speaker.spoken
        assert receipts[0]["name"] == "recall" and receipts[0]["ok"]
        edits = [r for r in receipts if r["name"] == "idea" and r["ok"]]
        assert len(edits) == (0 if forget else 1), receipts
        after = rt.memory.get_project(rid, project.id)

    reopened = _make_settings(tmp_path)
    reopened.pet_autostart_enabled = reopened.camera_enabled = False
    async with _open_app(create_app(reopened)) as (fresh, _):
        assert fresh.memory is not rt.memory
        assert (fresh.memory.get_episode(rid, source) is None) is forget
        assert fresh.memory.get_project(rid, project.id) == after
        if forget:
            assert after == project
        else:
            assert after.summary == detail and after.revision == project.revision + 1


@pytest.mark.parametrize("mutation", ["delete", "correct"])
@pytest.mark.parametrize("edit_source", [False, True], ids=["book", "source"])
async def test_camera_recall_after_cold_restart(fleet, tokens, edit_source, mutation):
    async with _camera_session(fleet, tokens, edit_source, mutation) as session:
        rt, rid, description, mutate, target, _ = session
        change = rt.pet.states[rid].scene_checkpoint.change
        source = rt.pet._stored_change_event_ids[(rid, id(change))]
        original = rt.memory.get_episode(rid, source)
        evidence = rt.memory.get_camera_provenance(rid, source)
        assert original.summary == description and evidence is not None
        await mutate()

    fleet.pet_autostart_enabled = False
    app = create_app(fleet)
    async with app.router.lifespan_context(app):
        fresh = app.state.runtime
        assert fresh.memory is not rt.memory
        prompts = []

        async def read(context, available_tools, *, turn_generation=0):
            prompts.append(context)
            if context.get("tool_results"):
                return BrainDecision(action="silence", turn_generation=turn_generation)
            return BrainDecision(
                action="tool", turn_generation=turn_generation,
                tool_calls=(ToolCall("history", "recall", {
                    "op": "read", "event_ids": [source, "book"],
                }, turn_generation),),
            )

        turn = InteractionTurn(
            rid, fresh.pet.turn_states[rid].generation, "human",
            "Check the saved visitor and book notes.", is_directed=True,
            source_event_id="cold-review",
        )
        await fresh.pet.run_brain_turn(rid, turn, chat=SimpleNamespace(decide=read))
        first, second = prompts
        assert not first["observations"].get("latest_change")
        receipt, = second["tool_results"]
        assert receipt["name"] == "recall" and receipt["ok"]
        rows = {row["event_id"]: row for row in receipt["data"]["episodes"]}
        expected = {source: description, "book": "A book"}
        if mutation == "delete":
            del expected[target]
        else:
            expected[target] = "A coat was on the chair." if edit_source else "A notebook"
        assert {key: row["summary"] for key, row in rows.items()} == expected
        stored = fresh.memory.get_camera_provenance(rid, source)
        if source in rows:
            current = fresh.memory.get_episode(rid, source)
            assert current.operator_edited is (edit_source and mutation == "correct")
            assert stored == evidence and rows[source]["created_at"] == original.observed_at
        else:
            assert stored is None


@pytest.mark.parametrize("edit_source", [False, True], ids=["book", "source"])
@pytest.mark.parametrize("sent", [False, True], ids=["before-send", "after-send"])
async def test_camera_reply_after_delete(fleet, tokens, edit_source, sent):
    async with _camera_session(fleet, tokens, edit_source, "delete") as session:
        rt, rid, description, mutate, target, _ = session
        checkpoint = rt.pet.states[rid].scene_checkpoint
        grants = []

        class DelayedSpeaker(SimulatedSpeaker):
            @asynccontextmanager
            async def session(self, robots):
                assert not self.spoken and self.last_playback_receipt_for(rid) is None
                async with super().session(robots):
                    if not sent:
                        await retract()
                    yield
                    if sent:
                        assert self.spoken == [(rid, description)]
                        assert self.last_playback_receipt_for(rid).confirmed
                        await retract()

        async def retract():
            await mutate()
            assert rt.memory.get_episode(rid, target) is None
            assert not rt.conversation.histories.get(rid)
            grants.append(target)

        speaker = DelayedSpeaker(confirm_playback=True)
        rt.conversation.speaker = speaker

        async def answer(context, available_tools, *, turn_generation=0):
            latest = context["observations"]["latest_change"]
            assert latest["description"] == description
            return BrainDecision(
                action="speak", text=latest["description"], turn_generation=turn_generation,
            )

        turn = InteractionTurn(
            rid, rt.pet.turn_states[rid].generation, "human", "What just happened?",
            is_directed=True, source_event_id="late-description",
        )
        result = await rt.pet.run_brain_turn(rid, turn, chat=SimpleNamespace(decide=answer))
        assert grants == [target]
        age, _ = validate_elapsed_with_sleep(
            checkpoint.received_at, checkpoint.received_continuous_at,
            require_continuous=True,
        )
        assert age is not None and age <= rt.pet.max_observation_age
        if sent:
            # Inspect dialogue alone: latest_change has a separate retirement test.
            history = []

            async def followup(context, available_tools, *, turn_generation=0):
                history.append(context.get("conversation_history", []))
                return BrainDecision(action="silence", turn_generation=turn_generation)

            fresh = InteractionTurn(
                rid, rt.pet.turn_states[rid].generation, "human", "What shall we do now?",
                is_directed=True, source_event_id="after-settlement",
            )
            await rt.pet.run_brain_turn(rid, fresh, chat=SimpleNamespace(decide=followup))
            previous, = history
            replies = [row["content"] for row in previous if row["role"] == "assistant"]
            assert replies == ([] if edit_source else [description])
        elif edit_source:
            assert description not in result.text and all(
                description not in text for _, text in speaker.spoken
            ), (result.text, speaker.spoken)
        else:
            assert result.text == description and speaker.spoken == [(rid, description)]
            assert speaker.last_playback_receipt_for(rid).confirmed

