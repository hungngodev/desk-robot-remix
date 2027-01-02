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
                runtime.memory.update_project(
                    robot, original.id, original.revision, state="retired",
                )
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

    if remote:
        assert "project_result" not in receipt
    else:
        assert receipt["project_result"] == {
            "missing": "project_not_found_for_robot", "foreign": "project_not_found_for_robot",
            "stale": "project_revision_conflict", "retired": "project_retired",
            "success": "project_updated",
        }[case]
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
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(settings, token, provider) as session,
    ):
        yield session


@asynccontextmanager
async def _project_app(settings, token, provider):
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    runtime = Runtime(settings, speaker=SimulatedSpeaker(confirm_playback=True))
    app = create_app(settings, runtime=runtime)
    async with _open_app(app) as (rt, client):
        rt.conversation.chat.client = provider
        auth = {"Authorization": f"Bearer {token}"}
        page = (await client.get("/ui")).raise_for_status()
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui(page.text)}

        async def post(path, data, headers=None):
            if headers is None:
                headers = csrf if path.startswith("/ui/") else auth
            return (await client.post(path, json=data, headers=headers)).raise_for_status().json()

        async def ask(event, text):
            return await post("/ui/api/pet/robot-01/turn", {
                "text": text, "event_id": event,
            }, headers=csrf)

        async def projects(robot="robot-01"):
            response = await client.get(f"/v1/pet/{robot}/projects", headers=auth)
            return response.raise_for_status().json()["projects"]

        yield rt, post, ask, projects


@pytest.mark.parametrize(("length", "offset"), [
    (35, 0), (593, 0), (600, 200), (600, 220), (600, 390), (593, 558), (800, 765),
])
async def test_followup_keeps_the_whole_last_request_within_the_dialogue_budget(
    tmp_path, monkeypatch, length, offset,
):
    token, _ = _set_env_tokens(monkeypatch)
    marker = "For the poem, use the word apricot."
    request = ("A" * offset + marker).ljust(length, "B")
    assert len(request) == length
    packets = []

    def model(call):
        messages = json.loads(call.content)["messages"]
        assert [m["role"] for m in messages] == ["system", "user"]
        packets.append(json.loads(messages[-1]["content"]))
        return httpx.Response(200, json={"message": {"content": "Noted."}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, _):
        rt.conversation.histories["robot-01"] = [
            {"role": role, "content": "older " + ("x" * 392)}
            for _ in range(8) for role in ("user", "assistant")
        ]
        await ask("poem", request)
        await ask("followup", "What word did I ask you to use?")
        first, second = packets
        assert first["text"] == request
        assert second["text"] == "What word did I ask you to use?"
        prior = second["prior_dialogue"]
        assert prior[-2:] == [
            {"role": "user", "content": request}, {"role": "assistant", "content": "Noted."},
        ]
        assert len(prior) <= 12 and sum(len(m["content"]) for m in prior) <= 12 * 240


def _native_project_calls(arguments, *, prefix="project"):
    return httpx.Response(200, json={"message": {"content": "", "tool_calls": [
        {"id": f"{prefix}_{index}", "function": {"name": "idea", "arguments": data}}
        for index, data in enumerate(arguments)
    ]}})


async def test_corrected_project_reaches_next_planner_in_full_after_restart(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    contexts = []

    def model(request):
        contexts.append(json.loads(json.loads(request.content)["messages"][-1]["content"]))
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    robot = "robot-01"
    changes = {
        "summary": "Corrected card. " + "blue " * 40 + "violet",
        "last_verified_step": "Tried " + "paper " * 37 + "successfully",
        "next_experiment": "Test " + "shades " * 31 + "with green",
    }
    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, _):
        original = rt.memory.create_project(robot, "Origami", "Old")
        saved = rt.memory.update_project(robot, original.id, original.revision, **changes)
        for n in range(6):
            rt.memory.create_project(robot, f"Other {n}", "Unrelated")
    async with _authorized_project_session(tmp_path, token, model) as (_, _, ask, _):
        await ask("check-tail", "Tell me about origami.")
    active = contexts[0]["active_projects"]
    assert len(active) == 5
    picked, = [item for item in active if item["id"] == saved.id]
    assert picked["revision"] == saved.revision
    assert {key: picked[key] for key in changes} == changes


@pytest.mark.parametrize("case", ["active", "paused", "stale", "undirected", "repeat-pause"])
async def test_project_retirement_respects_paused_state_and_revision(tmp_path, monkeypatch, case):
    token, _ = _set_env_tokens(monkeypatch)
    robot = "robot-01"
    receipts = []

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if rows := context.get("tool_results"):
            receipts.extend(rows)
            return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})
        return _native_project_calls([{
            "op": "pause_project" if case == "repeat-pause" else "retire_project",
            "project_id": game.id,
            "expected_revision": game.revision - int(case == "stale"),
        }])

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, _):
        game = rt.memory.create_project(robot, "Guess the block")
        other = rt.memory.create_project(robot, "Keep playing")
        if case != "active":
            game = rt.memory.update_project(robot, game.id, game.revision, state="paused")
        turn = InteractionTurn(
            robot, 0, "human", "Pause it." if case == "repeat-pause" else "Retire my block game.",
            is_directed=case != "undirected",
        )
        await rt.pet.run_brain_turn(robot, turn)
        after = rt.memory.get_project(robot, game.id)
        assert rt.memory.get_project(robot, other.id) == other
        if case in ("undirected", "stale"):
            assert after == game and not any(r["ok"] for r in receipts)
        else:
            receipt, = receipts
            assert receipt["ok"]
            assert after.state == ("paused" if case == "repeat-pause" else "retired")
            assert after.revision == game.revision + 1


async def test_distinct_saved_project_roots_survive_reopen_and_forget_together(
    tmp_path, monkeypatch,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    api = "/v1/pet/robot-01"
    first, second, other = "Paper stars", "Block sorting", "Tea experiment"
    combined = f"Promote both saved ideas {first} and {second} into separate projects."
    independent = f"Promote the separate {other} idea into its own project."
    roots, observed, requests = {}, [], []

    def model(request):
        payload = json.loads(request.content)
        context = json.loads(payload["messages"][-1]["content"])
        requests.append(context["text"])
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

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, projects):
        before = len(requests), rt.pet.turn_states["robot-01"].generation
        late = await ask("two-roots", combined)
        assert late["action"] == "silence" and not late["text"] and not late["tool_results"]
        assert before == (len(requests), rt.pet.turn_states["robot-01"].generation)
        assert not rt.conversation.speaker.spoken
        assert await projects() == [unrelated]

    assert len(original) == 2
    assert {p["origin_idea_id"] for p in original} == {roots[first], roots[second]}
    assert all(p["source_event_id"] == "two-roots" for p in original)
    assert {r["data"]["project_id"] for r in receipts} == {p["id"] for p in original}
    assert forgotten["projects_deleted"] == 2


@pytest.mark.parametrize("case", [
    "missing", "foreign", "valid-replay", "changed-proposal", "rootless",
])
async def test_new_project_origin_must_exist_for_pet_but_existing_project_outlives_idea(
    tmp_path, monkeypatch, case,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    api, peer_api = "/v1/pet/robot-01", "/v1/pet/robot-02"
    title = "A durable project"
    replay = case in {"valid-replay", "changed-proposal"}
    root_id = None
    two_pets = case == "foreign"

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if results := context.get("tool_results"):
            if results[0]["data"].get("state") == "retired":
                return httpx.Response(200, json={"message": {"content": "I restarted it."}})
            return httpx.Response(200, json={"message": {"content": ""}})
        request = {"op": "promote_project", "title": title, "summary": "Initial progress"}
        if root_id is not None:
            request["idea_id"] = root_id
        if replay and context["text"] == "Promote this saved idea.":
            if case == "changed-proposal":
                request["next_experiment"] = "Compare colors."
                return _native_project_calls([
                    request, {**request, "next_experiment": "Compare shapes."},
                ])
            # A duplicate wake of the same idea is not a second project or update.
            return _native_project_calls([request, {**request, "summary": "Repeated wake"}])
        return _native_project_calls([request])

    async with _authorized_project_session(tmp_path, token, model, two_pets=two_pets) as (
        rt, post, ask, projects,
    ):
        if case == "missing":
            root_id = "idea_not_saved"
        elif two_pets or replay:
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
        if replay:
            again = result["tool_results"][1]
            assert again["data"]["project_id"] == prior["id"]
            assert prior["summary"] == "Initial progress"
            if case == "changed-proposal":
                assert prior["next_experiment"] == "Compare colors."
            assert prior["revision"] == again["data"]["revision"] == 1
            assert [row["data"]["created"] for row in result["tool_results"]] == [True, False]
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
        if replay:
            # A new event with the same durable root still resolves to the same project.
            reopened = await ask("wake-project", "Resume the original project.")
            assert reopened["tool_results"][0]["data"]["project_id"] == prior["id"]
            assert reopened["tool_results"][0]["data"]["created"] is False
            assert await projects() == [prior]
            await post(api + "/projects/" + prior["id"], {
                "expected_revision": prior["revision"], "state": "retired",
            })
            late = await ask("late-wake", "Resume the original project.")
            assert late["tool_results"][0]["data"]["project_id"] == prior["id"]
            assert late["tool_results"][0]["data"]["created"] is False
            assert late["text"] == "No new project was created."
            assert await projects() == []
            assert rt.memory.get_project("robot-01", prior["id"]).state == "retired"


@pytest.mark.parametrize(
    "case", ["pair", "renamed_reopen", "same_runtime", "linked_tombstone", "mixed"]
)
async def test_rootless_project_creation_receipts_keep_source_identity_truthful(
    tmp_path,
    monkeypatch,
    case,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    api, peer_api = "/v1/pet/robot-01", "/v1/pet/robot-02"
    source = "rootless-project-pair"
    pair = "Start two independent projects: Paper folding and Desk organizing."
    separate = "Start a separate Paper folding project."
    observed, requests = [], []
    root = None

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        requests.append(context["text"])
        receipts = context.get("tool_results")
        if receipts:
            observed.append(receipts)
            count = sum(r["ok"] and r["data"].get("created") is True for r in receipts)
            answer = (
                "Both projects were created."
                if count == 2
                else "One project was created."
                if count == 1
                else "No new project was created."
            )
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps({"action": "speak", "text": answer}),
                    }
                },
            )
        titles = (
            ("Paper folding", "Desk organizing") if context["text"] == pair else ("Paper folding",)
        )
        arguments = [
            {"op": "promote_project", "title": title, "summary": f"Progress on {title}"}
            for title in titles
        ]
        if root is not None and context["text"] == pair:
            arguments[0]["idea_id"] = root
        return _native_project_calls(arguments)

    two_pets = case == "linked_tombstone"
    async with _authorized_project_session(tmp_path, token, model, two_pets=two_pets) as (
        rt,
        post,
        ask,
        projects,
    ):
        if case == "mixed":
            root = (await post(api + "/ideas", {"summary": "Saved paper folding idea"}))["id"]
        result = await ask(source, pair)
        receipts = result["tool_results"]
        (current,) = await projects()
        project_id = current["id"]
        assert receipts == observed[-1] and len(receipts) == 2
        assert all(r["ok"] and r["data"]["project_id"] == project_id for r in receipts)
        assert current["source_event_id"] == source and current["origin_idea_id"] == root
        assert current["title"] == "Paper folding" and current["revision"] == 1
        assert not rt.coordinator.has_motion_authority("robot-01")
        if case in {"pair", "mixed"}:
            assert [r["data"]["created"] for r in receipts] == [True, False]
            assert result["text"] == "One project was created."
            return
        if case == "same_runtime":
            count = len(requests)
            replay = await ask(source, pair)
            assert replay["tool_results"] == receipts and len(requests) == count
            assert await projects() == [current]
            return
        await post(
            api + "/projects/" + project_id,
            {
                "expected_revision": 1,
                "title": "Fold a paper constellation",
                "summary": "New progress",
            },
        )
        (revised,) = await projects()
        assert revised["revision"] == 2 and revised["title"] == "Fold a paper constellation"
        # A different real source, not a title alias, can start its own project.
        distinct = await ask("independent-project", separate)
        data = distinct["tool_results"][0]["data"]
        assert data["created"] is True and data["project_id"] != project_id
        other = next(p for p in await projects() if p["id"] == data["project_id"])
        peer = None
        if two_pets:
            peer_result = await post(
                peer_api + "/turn", {"text": other["title"] + ".", "event_id": source}
            )
            (peer,) = await projects("robot-02")
            assert peer_result["tool_results"][0]["data"]["created"] is True
            assert peer["id"] not in {project_id, other["id"]}

    async with _authorized_project_session(tmp_path, token, model, two_pets=two_pets) as (
        _,
        post,
        ask,
        projects,
    ):
        prior = await projects()
        reopened = await ask(source, pair)
        rereceipts = reopened["tool_results"]
        assert rereceipts == observed[-1] and len(rereceipts) == 2
        assert all(
            r["ok"] and r["data"]["project_id"] == project_id and r["data"]["revision"] == 2
            for r in rereceipts
        )
        assert await projects() == prior and revised in prior and other in prior
        if case == "renamed_reopen":
            assert [r["data"]["created"] for r in rereceipts] == [False, False]
            assert reopened["text"] == "No new project was created."
            return
        forgotten = await post(api + "/forget", {"event_ids": [source]})
        assert forgotten["projects_deleted"] == 1 and await projects() == [other]
        assert await projects("robot-02") == [peer]

    async with _authorized_project_session(tmp_path, token, model, two_pets=two_pets) as (
        rt,
        _,
        ask,
        projects,
    ):
        before = len(requests), rt.pet.turn_states["robot-01"].generation
        late = await ask(source, pair)
        assert late["action"] == "silence" and not late["text"] and not late["tool_results"]
        assert before == (len(requests), rt.pet.turn_states["robot-01"].generation)
        assert not rt.conversation.speaker.spoken
        assert await projects() == [other] and await projects("robot-02") == [peer]


async def test_plain_creation_cannot_repair_a_rejected_sighting(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    proposal = {"op": "promote_project", "title": "Keys"}
    claim = "I saved the sighting."

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        rows = context.get("tool_results", [])
        if not rows:
            return _native_project_calls([{**proposal, "look_call_id": "missing"}])
        if len(rows) == 1:
            assert rows[0]["project_result"] == "project_observation_unavailable"
            return _native_project_calls([proposal], prefix="plain")
        assert rows[1]["project_result"] == "project_created"
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "action": "speak", "text": claim,
        })}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, projects):
        result = await ask("missing-view", "Save the project with what you saw.")
        project, = await projects()
        assert project["observation_event_id"] is None
        assert "couldn't verify" in result["text"] and claim not in result["text"]
        assert rt.conversation.speaker.spoken == [("robot-01", result["text"])]


@pytest.mark.parametrize("case", ["mixed", "retry", "temporary", "missing_root"])
async def test_temporary_idea_cannot_confirm_a_continuing_project(tmp_path, monkeypatch, case):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    claim = "I've saved the guessing game as a continuing project!"
    invitation = "Want to pick a color?"
    project = {"title": "Block game", "next_experiment": "Guess a color"}

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        results = context.get("tool_results", [])
        if not results:
            args = {"op": "save", "summary": "Guess which block moved.", "context_tags": ["game"]}
            if case == "missing_root":
                args = {"op": "promote_project", "idea_id": "missing", **project}
            elif case != "temporary":
                args.update(project)
            return _native_project_calls([args])
        if case == "retry" and len(results) == 1:
            assert not results[0]["ok"] and "promote_project" in results[0]["error"]
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "id": "corrected", "function": {
                    "name": "idea", "arguments": {"op": "promote_project", **project},
                },
            }]}})
        text = invitation if case == "temporary" else f"{claim} {invitation}"
        content = json.dumps({"action": "speak", "text": text})
        return httpx.Response(200, json={"message": {"content": content}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, projects):
        result = await ask("save-blocks", "Please save the game as a continuing project.")
        first = result["tool_results"][0]
        assert first["ok"] == (case == "temporary")
        assert bool(rt.memory.list_active_ideas("robot-01")) == (case == "temporary")
        assert bool(await projects()) == (case == "retry")
        assert (claim in result["text"]) == (case == "retry")
        if case in ("temporary", "retry"):
            assert invitation in result["text"]
        else:
            assert result["text"] == "I couldn't verify that the project was saved."
        assert rt.conversation.speaker.spoken == [("robot-01", result["text"])]


@pytest.mark.parametrize("granted", [False, True])
async def test_hardware_free_time_uses_private_projects_only_with_memory_consent(
    tmp_path, granted,
):
    from test_pet import PassiveBudgetSimulatedSpeaker
    from test_phase7_virtual_sessions import _make_pet

    rid = "robot-01"
    private = "Let's try the secret spiral pattern."
    independent = "How about a game of shapes?"
    prompts = []

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        prompts.append(context)
        project = context.get("active_projects", [])
        text = project[0]["next_experiment"] if project else independent
        return httpx.Response(200, json={"message": {"tool_calls": [
            {"function": {"name": "speak", "arguments": {"text": text}}},
        ]}})

    settings, memory, _, speaker, conversation, pet = _make_pet(
        tmp_path, speaker=PassiveBudgetSimulatedSpeaker(),
    )
    settings.virtual_interactive = False
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = granted
    settings.camera_enabled = settings.voice_vision_tools_enabled = False
    try:
        memory.create_project(rid, "Spirals", next_experiment=private)
        memory.save_idea(rid, "Another private idea.")
        memory.create_standing_intent(rid, "visual", "my keys", "Pack the bag.")
        async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
            conversation.chat = OllamaChat(settings, client)
            pet.states[rid].enabled = True
            await pet._reconsider_activity()
            await pet._speech_tasks[rid]
        context, = prompts
        assert context["event"] is None
        for field in ("active_projects", "ideas", "standing_intents"):
            assert (field in context) is granted, field
        assert speaker.spoken == [(rid, private if granted else independent)]
    finally:
        await pet.close()


@pytest.mark.parametrize("case", ["replay", "rejected", "other_round", "distinct"])
async def test_one_project_receipt_cannot_verify_a_different_save(tmp_path, monkeypatch, case):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    claim = "I saved both projects."
    first = {"op": "promote_project", "title": "Blocks"}
    second = {"op": "promote_project", "title": "Paper stars"}

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        results = context.get("tool_results", [])
        if not results:
            if case == "other_round":
                return _native_project_calls([{**second, "op": "save", "summary": "Paper"}])
            return _native_project_calls([first, second])
        if case == "other_round" and len(results) == 1:
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "id": "unrelated", "function": {"name": "idea", "arguments": first},
            }]}})
        content = json.dumps({"action": "speak", "text": claim})
        return httpx.Response(200, json={"message": {"content": content}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, ask, projects):
        if case == "distinct":
            for proposal in (first, second):
                saved = await post("/v1/pet/robot-01/ideas", {"summary": proposal["title"]})
                proposal["idea_id"] = saved["id"]
        if case == "rejected":
            second["idea_id"] = "missing"
        reply = await ask("two-games", "Save Blocks and Paper stars as separate projects.")
        receipts = reply["tool_results"]
        assert len(receipts) == 2
        saved = await projects()
        assert len(saved) == (2 if case == "distinct" else 1)
        if case == "replay":
            assert [r["data"]["created"] for r in receipts] == [True, False]
            assert {r["data"]["project_id"] for r in receipts} == {saved[0]["id"]}
        expected = {
            "distinct": claim,
            "replay": "One project was created.",
        }.get(case, "I confirmed one project change. I couldn't verify the other.")
        assert reply["text"] == expected
        assert rt.conversation.speaker.spoken == [("robot-01", expected)]


def _assert_project_reply(rt, result, *, quiet, repaired, claim):
    from test_virtual_dashboard import _run_browser_scenario

    partial = "I confirmed one project change. I couldn't verify the other."
    text = "" if quiet else claim if repaired else partial
    assert result["action"] == ("silence" if quiet else "speak")
    assert result["text"] == text
    assert rt.conversation.speaker.spoken == ([] if quiet else [("robot-01", text)])
    expected = [text or "(silence)"]
    if quiet and not repaired:
        assert result["project_notice"] == partial
        expected.append(partial)
    else:
        assert "project_notice" not in result
    _run_browser_scenario("project", turn={"payload": result, "expected": expected})


@pytest.mark.parametrize("case", ["stale_first", "stale_last", "retry"])
@pytest.mark.parametrize("quiet", [True, False])
async def test_dashboard_settles_independent_edits_and_corrected_retry(
    tmp_path, monkeypatch, case, quiet,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    robot = "robot-01"
    claim = "I updated both projects."
    retry = case == "retry"
    observed = []

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        results = context.get("tool_results", [])
        if not results:
            edits = [current, stale] if case == "stale_last" else [stale, current]
            return _native_project_calls(edits)
        observed.append(results)
        if retry and len(results) == 2:
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "id": "corrected", "function": {
                    "name": "idea", "arguments": {**stale, "expected_revision": 2},
                },
            }]}})
        reply = {"action": "silence"} if quiet else {"action": "speak", "text": claim}
        return httpx.Response(200, json={"message": {"content": json.dumps(reply)}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, _):
        a = rt.memory.create_project(robot, "Paper kite", "Old")
        b = rt.memory.create_project(robot, "Moon chart", "Old")
        rt.memory.update_project(robot, b.id, b.revision, summary="Owner correction")
        current = {"op": "update_project", "project_id": a.id, "expected_revision": 1,
                   "summary": "New kite"}
        stale = {**current, "project_id": b.id, "summary": "New chart"}
        result = await ask("edits", "Change both projects.")
        assert result["tool_results"] == observed[-1]
        assert [r["ok"] for r in observed[-1]] == {
            "stale_first": [False, True], "stale_last": [True, False], "retry": [False, True, True],
        }[case]
        _assert_project_reply(rt, result, quiet=quiet, repaired=retry, claim=claim)

    async with _authorized_project_session(tmp_path, token, model) as (_, _, _, projects):
        assert {p["id"]: (p["revision"], p["summary"]) for p in await projects()} == {
            a.id: (2, "New kite"), b.id: (3, "New chart") if retry else (2, "Owner correction"),
        }


@pytest.mark.parametrize("quiet", [True, False])
@pytest.mark.parametrize(("second_edit", "repaired"), [
    ({"next_experiment": "Check the moonrise"}, False),
    ({"summary": "Different summary"}, False),
    ({"summary": "New chart"}, True),
])
async def test_project_retry_matches_the_requested_fields_and_values(
    tmp_path, monkeypatch, quiet, second_edit, repaired,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    claim = "I changed the summary to New chart."
    seen = []

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        receipts = context.get("tool_results", [])
        seen.append(receipts)
        if len(receipts) < 2:
            revision = len(receipts) + 1
            edit = second_edit if receipts else {"summary": "New chart"}
            return httpx.Response(200, json={"message": {"tool_calls": [{
                "id": f"edit_{revision}", "function": {"name": "idea", "arguments": {
                    "op": "update_project", "project_id": chart.id, "expected_revision": revision,
                    **edit,
                }},
            }]}})
        reply = {"action": "silence"} if quiet else {"action": "speak", "text": claim}
        return httpx.Response(200, json={"message": {"content": json.dumps(reply)}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, _):
        chart = rt.memory.create_project("robot-01", "Moon chart", "Old")
        rt.memory.update_project("robot-01", chart.id, 1, summary="Owner correction")
        result = await ask("edit-chart", "Set the summary to New chart. Check the moonrise next.")
        assert result["tool_results"] == seen[-1]
        assert [r["project_result"] for r in seen[-1]] == [
            "project_revision_conflict", "project_updated",
        ]
        _assert_project_reply(rt, result, quiet=quiet, repaired=repaired, claim=claim)

    async with _authorized_project_session(tmp_path, token, model) as (_, _, _, projects):
        saved, = await projects()
        assert saved["id"] == chart.id and saved["revision"] == 3
        assert saved["summary"] == second_edit.get("summary", "Owner correction")
        assert saved["next_experiment"] == second_edit.get("next_experiment", "")


@pytest.mark.parametrize("intervening_edit", [{}, {"summary": "Revised"}], ids=["empty", "real"])
async def test_pending_project_edit_only_conflicts_with_a_real_change(
    tmp_path, monkeypatch, intervening_edit,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    submitted = []

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if context.get("tool_results"):
            return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})
        edit = {"summary": "Pending"} if submitted else intervening_edit
        submitted.append(edit)
        return _native_project_calls([{**original, **edit}], prefix=f"edit{len(submitted)}")

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, projects):
        chart = rt.memory.create_project("robot-01", "Moon chart", "Old")
        original = {
            "op": "update_project", "project_id": chart.id, "expected_revision": chart.revision,
        }
        intervening = await ask("intervening", "Review the chart.")
        if not intervening_edit:
            refused, = intervening["tool_results"]
            assert not refused["ok"] and refused["project_result"] == "project_empty_update"
        between, = await projects()
        result = await ask("pending", "Set the chart summary to Pending.")
        receipt, = result["tool_results"]
        assert submitted == [intervening_edit, {"summary": "Pending"}]
        expected = "project_revision_conflict" if intervening_edit else "project_updated"

    async with _authorized_project_session(tmp_path, token, model) as (_, _, _, projects):
        saved, = await projects()
        assert receipt["project_result"] == expected, (
            between["revision"], between["summary"], saved["summary"],
        )
        assert between["revision"] == chart.revision + int(bool(intervening_edit))
        assert saved["id"] == chart.id and saved["revision"] == chart.revision + 1
        assert saved["summary"] == intervening_edit.get("summary", "Pending")


async def test_fieldless_project_request_preserves_explicit_clear(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)

    async with _authorized_project_session(tmp_path, token, None) as (rt, post, _, projects):
        game = rt.memory.create_project("robot-01", "Puzzle", reconsider_at=1234.0)
        route = f"/v1/pet/robot-01/projects/{game.id}"
        edit = {"expected_revision": game.revision}
        with pytest.raises(httpx.HTTPStatusError) as exc:
            await post(route, edit)
        assert exc.value.response.status_code == 422
        saved, = await projects()
        assert saved["revision"] == game.revision and saved["reconsider_at"] == 1234.0
        cleared = await post(route, {**edit, "reconsider_at": None})
        assert cleared["reconsider_at"] is None and cleared["revision"] == game.revision + 1


@pytest.mark.parametrize("retry", [True, False])
async def test_project_edit_replay_after_owner_correction(tmp_path, monkeypatch, retry):
    token, _ = _set_env_tokens(monkeypatch)
    robot = "robot-01"
    request_text = "Set the Moon chart's next experiment to Sketch the craters."

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if context.get("tool_results"):
            return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})
        chart, = context["active_projects"]
        return _native_project_calls([{
            "op": "update_project", "project_id": chart["id"],
            "expected_revision": chart["revision"], "next_experiment": "Sketch the craters.",
        }])

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, projects):
        chart = rt.memory.create_project(robot, "Moon chart", "Observe the moon.")
        await ask("craters", request_text)
        edited, = await projects()
        assert edited["next_experiment"] == "Sketch the craters."
        corrected = rt.memory.update_project(
            robot, chart.id, edited["revision"], next_experiment="Track the phases.",
        )

    async with _authorized_project_session(tmp_path, token, model) as (_, _, ask, projects):
        before, = await projects()
        assert before["next_experiment"] == "Track the phases."
        await ask("craters" if retry else "new-request", request_text)
        after, = await projects()
        assert after["id"] == chart.id
        assert (after["next_experiment"], after["revision"]) == (
            ("Track the phases.", corrected.revision) if retry
            else ("Sketch the craters.", corrected.revision + 1)
        )
