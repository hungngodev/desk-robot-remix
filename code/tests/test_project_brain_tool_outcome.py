"""Project tool mutation receipts as seen by the next planner request."""

import json
from contextlib import asynccontextmanager

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, Settings
from desk_robot.proactive_brain import InteractionTurn
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from test_phase7_virtual_sessions import _csrf_from_ui, _make_settings, _open_app, _set_env_tokens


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




@asynccontextmanager
async def _authorized_project_session(tmp_path, token, model, *, two_pets=False):
    settings = _make_settings(tmp_path, two_pets=two_pets)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    runtime = Runtime(settings, speaker=SimulatedSpeaker(confirm_playback=True))
    app = create_app(settings, runtime=runtime)
    async with (
        _open_app(app) as (rt, client),
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
    ):
        rt.conversation.chat.client = provider
        auth = {"Authorization": f"Bearer {token}"}
        page = (await client.get("/ui")).raise_for_status()
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui(page.text)}

        async def post(path, data, headers=auth):
            return (await client.post(path, json=data, headers=headers)).raise_for_status().json()

        async def ask(event, text):
            return await post("/ui/api/pet/robot-01/turn", {
                "text": text, "event_id": event,
            }, headers=csrf)

        async def projects(robot="robot-01"):
            response = await client.get(f"/v1/pet/{robot}/projects", headers=auth)
            return response.raise_for_status().json()["projects"]

        yield rt, post, ask, projects


def _native_project_calls(arguments):
    return httpx.Response(200, json={"message": {"content": "", "tool_calls": [
        {"id": f"project_{index}", "function": {"name": "idea", "arguments": data}}
        for index, data in enumerate(arguments)
    ]}})


async def test_distinct_saved_project_roots_survive_reopen_and_forget_together(
    tmp_path, monkeypatch,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    api = "/v1/pet/robot-01"
    first, second, other = "Paper stars", "Block sorting", "Tea experiment"
    combined = f"Promote both saved ideas {first} and {second} into separate projects."
    independent = f"Promote the separate {other} idea into its own project."
    roots, observed = {}, []

    def model(request):
        payload = json.loads(request.content)
        context = json.loads(payload["messages"][-1]["content"])
        if context.get("tool_results"):
            observed.append(context["tool_results"])
            return httpx.Response(200, json={"message": {"content": ""}})
        names = (first, second) if context["text"] == combined else (other,)
        current_roots = {idea["summary"]: idea["id"] for idea in context["ideas"]}
        assert all(current_roots[n] == roots[n] for n in names)
        return _native_project_calls([
            {"op": "promote_project", "title": name, "idea_id": current_roots[name],
             "summary": f"Keep independent progress for {name}"}
            for name in names
        ])

    async with _authorized_project_session(tmp_path, token, model) as (_, post, ask, projects):
        for name in (first, second, other):
            item = await post(api + "/ideas", {"summary": name})
            roots[name] = item["id"]
        result = await ask("two-roots", combined)
        receipts = result["tool_results"]
        assert receipts == observed[-1] and len(receipts) == 2
        assert all(r["ok"] and r["data"]["created"] for r in receipts)
        original = await projects()
        await ask("separate-project", independent)
        saved = await projects()
        unrelated = next(p for p in saved if p["title"] == other)
        before = len(observed)
        duplicate = await ask("two-roots", combined)
        assert duplicate["tool_results"] == receipts and len(observed) == before
        assert await projects() == saved

    async with _authorized_project_session(tmp_path, token, model) as (_, post, ask, projects):
        assert await projects() == saved
        # A new process has to use the existing durable identity, not a turn cache.
        retry = await ask("two-roots", combined)
        assert retry["tool_results"] == receipts and await projects() == saved
        forgotten = await post(api + "/forget", {"event_ids": ["two-roots"]})
        assert await projects() == [unrelated]

    async with _authorized_project_session(tmp_path, token, model) as (_, _, ask, projects):
        late = await ask("two-roots", combined)
        assert all(not r["ok"] and r["error"] == "Source event was forgotten"
                   for r in late["tool_results"])
        assert await projects() == [unrelated]

    assert len(original) == 2
    assert {p["origin_idea_id"] for p in original} == {roots[first], roots[second]}
    assert all(p["source_event_id"] == "two-roots" for p in original)
    assert {r["data"]["project_id"] for r in receipts} == {p["id"] for p in original}
    assert forgotten["projects_deleted"] == 2


@pytest.mark.parametrize("case", ["missing", "foreign", "valid-replay", "rootless"])
async def test_new_project_origin_must_exist_for_pet_but_existing_project_outlives_idea(
    tmp_path, monkeypatch, case,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    api, peer_api = "/v1/pet/robot-01", "/v1/pet/robot-02"
    title = "A durable project"
    root_id = None
    two_pets = case == "foreign"

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if context.get("tool_results"):
            return httpx.Response(200, json={"message": {"content": ""}})
        request = {"op": "promote_project", "title": title, "summary": "Initial progress"}
        if root_id is not None:
            request["idea_id"] = root_id
        if case == "valid-replay" and context["text"] == "Promote this saved idea.":
            # A duplicate wake of the same idea is not a second project or update.
            return _native_project_calls([request, {**request, "summary": "Repeated wake"}])
        return _native_project_calls([request])

    async with _authorized_project_session(tmp_path, token, model, two_pets=two_pets) as (
        rt, post, ask, projects,
    ):
        if case == "missing":
            root_id = "idea_not_saved"
        elif case in {"foreign", "valid-replay"}:
            idea = await post((peer_api if two_pets else api) + "/ideas", {
                "summary": "Original thought", "source_event_id": "independent-idea-source",
            })
            root_id = idea["id"]
        result = await ask("promote-root", "Promote this saved idea.")
        if case in {"missing", "foreign"}:
            row, = result["tool_results"]
            assert not row["ok"] and row["error"] == "Origin idea not found for robot"
            assert await projects() == []
            if two_pets:
                assert await projects("robot-02") == []
                assert root_id in {i.id for i in rt.memory.list_active_ideas("robot-02")}
            return
        prior, = await projects()
        assert result["tool_results"][0]["data"]["project_id"] == prior["id"]
        if case == "valid-replay":
            again = result["tool_results"][1]
            assert again["data"]["project_id"] == prior["id"]
            assert prior["summary"] == "Initial progress"
            # Drive the existing idea-expiration owner with a controlled future time.
            # The independent project must not inherit the idea's short TTL.
            assert rt.memory.expire_ideas("robot-01", now=idea["expires_at"] + 1) == 1
            assert not rt.memory.list_active_ideas("robot-01")
            assert await projects() == [prior]
            forgotten = await post(api + "/forget", {"event_ids": ["independent-idea-source"]})
            assert forgotten["ideas_deleted"] == 1 and forgotten["projects_deleted"] == 0
            assert await projects() == [prior]

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, ask, projects):
        retry = await ask("promote-root", "Resume the original project.")
        assert retry["tool_results"][0]["data"]["project_id"] == prior["id"]
        assert await projects() == [prior]
        if case == "valid-replay":
            # A new event with the same durable root still resolves to the same project.
            reopened = await ask("wake-project", "Resume the original project.")
            assert reopened["tool_results"][0]["data"]["project_id"] == prior["id"]
            assert await projects() == [prior]
            await post(api + "/projects/" + prior["id"], {
                "expected_revision": prior["revision"], "state": "retired",
            })
            late = await ask("late-wake", "Resume the original project.")
            assert late["tool_results"][0]["data"]["project_id"] == prior["id"]
            assert await projects() == []
            assert rt.memory.get_project("robot-01", prior["id"]).state == "retired"
