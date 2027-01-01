"""DOT-093: deleting a camera memory must also retire its prompt copy."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall
from desk_robot.vision import SceneChange
from test_pet import ChangingCamera, wait_for


@asynccontextmanager
async def _camera_session(fleet, tokens, delete_source):
    rid = "robot-01"
    description = "A visitor walked up to the desk."

    async def compare(before, after):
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
        target = source if delete_source else "book"

        async def remove():
            response = await client.delete(f"/v1/pet/{rid}/memories/{target}")
            assert response.status_code == 200 and response.json()["removed"]
            assert rt.memory.get_episode(rid, target) is None
            assert rt.memory.get_episode(rid, "book" if delete_source else source) is not None

        yield rt, rid, description, remove, target


@pytest.mark.parametrize("delete_source", [False, True])
async def test_next_prompt_after_camera_episode_delete(fleet, tokens, delete_source):
    prompts = []

    async def record(context, available_tools, *, turn_generation=0):
        prompts.append(context["observations"].get("latest_change"))
        return BrainDecision(action="silence", turn_generation=turn_generation)

    async with _camera_session(fleet, tokens, delete_source) as session:
        rt, rid, description, remove, _ = session
        pet = rt.pet
        await remove()
        turn = InteractionTurn(
            rid, pet.turn_states[rid].generation, "human", "How is your day going?",
            is_directed=True, source_event_id="after-delete",
        )
        await pet.run_brain_turn(rid, turn, chat=SimpleNamespace(decide=record))
        latest, = prompts
        if delete_source:
            assert latest is None
        else:
            assert latest["description"] == description


@pytest.mark.parametrize("delete_source", [False, True])
async def test_camera_delete_while_project_edit_is_pending(fleet, tokens, delete_source):
    offered = []
    async with _camera_session(fleet, tokens, delete_source) as session:
        rt, rid, description, remove, target = session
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
            await remove()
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
        assert rt.memory.get_episode(rid, target) is None
        after = rt.memory.get_project(rid, project.id)

    reopened = create_app(fleet)
    async with reopened.router.lifespan_context(reopened):
        fresh = reopened.state.runtime.memory
        assert fresh is not rt.memory and fresh.get_episode(rid, target) is None
        saved = fresh.get_project(rid, project.id)
        assert saved == after
        assert saved is not None
        expected = (project.summary, project.revision) if delete_source else (
            description, project.revision + 1,
        )
        assert (saved.summary, saved.revision) == expected
