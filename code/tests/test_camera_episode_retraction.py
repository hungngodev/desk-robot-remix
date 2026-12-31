"""DOT-093: deleting a camera memory must also retire its prompt copy."""

from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.proactive_brain import BrainDecision, InteractionTurn
from desk_robot.vision import SceneChange
from test_pet import ChangingCamera, wait_for


@pytest.mark.parametrize("delete_source", [False, True])
async def test_next_prompt_after_camera_episode_delete(fleet, tokens, delete_source):
    rid = "robot-01"
    description = "A visitor walked up to the desk."
    prompts = []

    async def compare(before, after):
        return SceneChange("person", description, .96)

    async def silent(context, available_tools, *, turn_generation=0):
        return BrainDecision(action="silence", turn_generation=turn_generation)

    async def record(context, available_tools, *, turn_generation=0):
        prompts.append(context["observations"].get("latest_change"))
        return await silent(context, available_tools, turn_generation=turn_generation)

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
        response = await client.delete(f"/v1/pet/{rid}/memories/{target}")
        assert response.status_code == 200 and response.json()["removed"]
        assert rt.memory.get_episode(rid, target) is None
        assert rt.memory.get_episode(rid, "book" if delete_source else source) is not None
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
