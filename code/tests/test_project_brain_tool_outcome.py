"""Project tool mutation receipts as seen by the next planner request."""

import json

import httpx
import pytest
from desk_robot.config import RobotConfig, Settings
from desk_robot.proactive_brain import InteractionTurn
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat


@pytest.mark.parametrize(
    ("op", "case", "remote"),
    [
        ("update_project", "missing", False),
        ("update_project", "foreign", False),
        ("update_project", "stale", False),
        ("update_project", "retired", False),
        ("update_project", "success", False),
        ("pause_project", "missing", False),
        ("pause_project", "stale", False),
        ("pause_project", "success", False),
        ("pause_project", "stale", True),
        ("update_project", "missing", True),
        ("update_project", "success", True),
    ],
)
async def test_project_update_and_pause_receipts_are_truthful_to_next_planner(
    tmp_path, op, case, remote,
):
    robot = "robot-01"
    peer = "robot-02"
    settings = Settings(
        mode="simulation",
        memory_dir=tmp_path,
        model_endpoint_url=(
            "https://fixture.invalid" if remote else "http://127.0.0.1:11434"
        ),
        robots=[
            RobotConfig(id=robot, name="Pip", token_env="DESK_ROBOT_HEAD_01_TOKEN"),
            RobotConfig(id=peer, name="Mochi", token_env="DESK_ROBOT_HEAD_02_TOKEN"),
        ],
    )
    mutation = {"op": op, "summary": "Updated during this turn"}
    planner_inputs = []

    def reply(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        prompts = json.loads(request.content)["messages"]
        planner_inputs.append(json.loads(prompts[-1]["content"]))
        if len(planner_inputs) == 1:
            return httpx.Response(200, json={"message": {
                "content": "",
                "tool_calls": [{"function": {"name": "idea", "arguments": mutation}}],
            }})
        return httpx.Response(200, json={"message": {"content": ""}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply), trust_env=False) as client:
        runtime = Runtime(settings, chat=OllamaChat(settings, client), speaker=SimulatedSpeaker())
        try:
            original = runtime.memory.create_project(robot, "Local project", "Original")
            foreign = runtime.memory.create_project(peer, "Private to the other pet", "Unchanged")
            mutation["project_id"] = {
                "foreign": foreign.id, "missing": "proj_missing",
            }.get(case, original.id)
            if case != "success" or op == "update_project":
                mutation["expected_revision"] = original.revision
            if case == "stale":
                runtime.memory.update_project(
                    robot, original.id, original.revision, summary="Newer",
                )
            elif case == "retired":
                runtime.memory.retire_project(robot, original.id)
            before = runtime.memory.get_project(robot, original.id)
            turn = InteractionTurn(
                robot, 0, "human", "Please change the project.", is_directed=True,
            )
            decision = await runtime.pet.run_brain_turn(robot, turn)
            after = runtime.memory.get_project(robot, original.id)
            assert runtime.memory.get_project(peer, foreign.id) == foreign
        finally:
            await runtime.close()

    assert len(planner_inputs) == 2
    receipt, = planner_inputs[1]["tool_results"]
    assert dict(decision.tool_results[0]) == receipt
    assert receipt["name"] == "idea"
    assert receipt["ok"] is (case == "success")
    assert receipt["status"] == ("observed" if case == "success" else "failed")
    if remote:
        assert "data" not in receipt
        assert planner_inputs[1]["privacy_fenced"] is True

    if case == "success":
        assert after.revision == before.revision + 1
        assert after.summary == mutation["summary"]
        assert after.state == ("paused" if op == "pause_project" else "active")
        assert "error" not in receipt
        if not remote:
            assert receipt["data"] == {
                "updated": True,
                "project_id": original.id,
                "revision": after.revision,
                "state": after.state,
            }
    else:
        assert after == before
        if remote:
            assert receipt["error"] == "local_tool_error"
        else:
            expected = {
                "missing": "project_not_found_for_robot",
                "foreign": "project_not_found_for_robot",
                "stale": "Project revision conflict",
                "retired": "Project is retired",
            }
            assert receipt["error"].startswith(expected[case])
            assert receipt["data"] == {}
