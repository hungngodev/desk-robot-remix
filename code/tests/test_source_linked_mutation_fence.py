"""Durable forgotten-event admission for local idea, project and reminder effects."""

import asyncio
import json
from contextlib import asynccontextmanager

import desk_robot.memory as memory_module
import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from test_memory_tombstone_budget import read_fence
from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens

_ROBOT = "robot-01"
_PEER = "robot-02"
_API = f"/v1/pet/{_ROBOT}"
_PEER_API = f"/v1/pet/{_PEER}"
_SEALED = "Private event-linked writes sealed after deletion fence budget"
_FORGOTTEN = "Source event was forgotten"


def _reply(tool, arguments):
    return httpx.Response(200, json={"message": {"content": "", "tool_calls": [
        {"id": "local_effect", "function": {"name": tool, "arguments": arguments}},
    ]}})


def _silence():
    return httpx.Response(200, json={"message": {"content": ""}})


@asynccontextmanager
async def _session(tmp_path, token, model):
    settings = _make_settings(tmp_path, two_pets=True)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    runtime = Runtime(settings, speaker=SimulatedSpeaker(confirm_playback=True))
    app = create_app(settings, runtime=runtime)
    async with (
        _open_app(app) as (rt, client),
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
    ):
        rt.conversation.chat.client = provider
        client.headers["Authorization"] = f"Bearer {token}"

        async def post(path, data):
            return (await client.post(path, json=data)).raise_for_status().json()

        async def turn(event, text, robot_id=_ROBOT):
            return await post(f"/v1/pet/{robot_id}/turn", {"event_id": event, "text": text})

        async def rows(kind, robot_id=_ROBOT):
            result = await client.get(f"/v1/pet/{robot_id}/{kind}")
            return {row["id"]: row for row in result.raise_for_status().json()[kind]}

        yield rt, client, post, turn, rows


async def _forget(post, event_id, *, sealed):
    if sealed:
        for filler in ("fence-filler-one", "fence-filler-two"):
            await post(_API + "/forget", {"event_ids": [filler]})
    return await post(_API + "/forget", {"event_ids": [event_id]})


def _assert_fence(rt, source, fresh, *, sealed):
    assert read_fence(rt.memory.root, _ROBOT) == ((2, 1) if sealed else (1, 0))
    assert read_fence(rt.memory.root, _PEER) == (0, 0)
    with rt.memory._connect(_ROBOT) as db:
        rows = db.execute(
            "SELECT event_id FROM deleted_episode_ids WHERE event_id IN (?,?)",
            (source, fresh),
        ).fetchall()
    assert rows == ([] if sealed else [(source,)])


def _one(answer):
    receipt, = answer["tool_results"]
    return receipt


def _refused(receipt, *, sealed):
    assert not receipt["ok"] and receipt["data"] == {}
    assert receipt["status"] == "failed"
    assert receipt["error"] == (_SEALED if sealed else _FORGOTTEN)


@pytest.mark.parametrize("sealed", [False, True], ids=["preseal", "postseal"])
@pytest.mark.parametrize("kind", ["ideas", "reminders", "projects", "rooted_projects"])
async def test_forgotten_source_cannot_recreate_derived_row_after_restart(
    tmp_path, monkeypatch, kind, sealed,
):
    """Known tombstones or sealed absence cannot authorize new linked rows."""
    monkeypatch.setattr(memory_module, "_MAX_DELETED_EPISODE_IDS", 2)
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    source, keep, fresh = "old-derived-source", "kept-derived-source", "fresh-derived-source"
    old_text, keep_text, fresh_text = (
        "Old red notebook", "Keep blue notebook", "Fresh green notebook",
    )
    peer_text = "Peer reminder or idea"
    rooted = kind == "rooted_projects"
    endpoint = "projects" if rooted else kind
    roots = {}
    model_receipts = []
    model_requests = []

    def args(text):
        if endpoint == "projects":
            result = {"op": "promote_project", "title": text, "summary": "Synthetic desk project"}
            if rooted:
                result["idea_id"] = roots[text]
            return "idea", result, "project_id"
        if endpoint == "ideas":
            return "idea", {"op": "save", "summary": text}, "idea_id"
        return "remind", {
            "op": "create", "trigger_kind": "observation", "trigger_query": text,
            "message": "Synthetic cue " + text,
        }, "intent_id"

    def model(request):
        assert request.url.path == "/api/chat" and request.url.host == "127.0.0.1"
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        model_requests.append(ctx["text"])
        if ctx.get("tool_results"):
            model_receipts.extend(ctx["tool_results"])
            return _silence()
        tool, arguments, _ = args(ctx["text"])
        return _reply(tool, arguments)

    def result_id(answer, text):
        receipt = _one(answer)
        assert receipt["ok"] and receipt == model_receipts[-1]
        return receipt["data"][args(text)[2]]

    async with _session(tmp_path, token, model) as (rt, _, post, turn, rows):
        if rooted:
            for text in (old_text, keep_text, fresh_text):
                roots[text] = (await post(_API + "/ideas", {"summary": text}))["id"]
            roots[peer_text] = (await post(_PEER_API + "/ideas", {"summary": peer_text}))["id"]
        old = result_id(await turn(source, old_text), old_text)
        other = result_id(await turn(keep, keep_text), keep_text)
        peer = result_id(await turn(source, peer_text, _PEER), peer_text)
        assert old != other and old != peer
        original = await rows(endpoint)
        peer_before = await rows(endpoint, _PEER)
        assert set(original) == {old, other} and set(peer_before) == {peer}
        forgotten = await _forget(post, source, sealed=sealed)
        count_key = {"ideas": "ideas_deleted", "reminders": "intents_removed",
                     "projects": "projects_deleted"}[endpoint]
        assert forgotten[count_key] == 1
        assert await rows(endpoint) == {other: original[other]}
        _assert_fence(rt, source, fresh, sealed=sealed)

    async with _session(tmp_path, token, model) as (rt, client, post, turn, rows):
        # Existing exact source reuse does not create a new row. A retained
        # rooted idea is not authority to create a new event-linked project.
        assert result_id(await turn(keep, keep_text), keep_text) == other
        assert await rows(endpoint) == {other: original[other]}
        before = len(model_requests), len(model_receipts), rt.pet.turn_states[_ROBOT].generation
        late = await turn(source, old_text)
        if sealed:
            _refused(_one(late), sealed=True)
            assert _one(late) == model_receipts[-1]
        else:
            assert late["action"] == "silence" and not late["text"] and not late["tool_results"]
            assert before == (
                len(model_requests), len(model_receipts), rt.pet.turn_states[_ROBOT].generation,
            )
        current = _one(await turn(fresh, fresh_text))
        assert current == model_receipts[-1]
        final = await rows(endpoint)
        _assert_fence(rt, source, fresh, sealed=sealed)
        assert await rows(endpoint, _PEER) == peer_before
        if sealed:
            _refused(current, sealed=True)
            assert final == {other: original[other]}
        else:
            assert current["ok"]
            new_id = current["data"][args(fresh_text)[2]]
            assert new_id not in {old, other}
            assert set(final) == {other, new_id}
        if rooted:
            assert set(await rows("ideas")) == set(roots.values()) - {roots[peer_text]}

        if endpoint in ("ideas", "reminders"):
            _, body, _ = args(old_text)
            body.pop("op")
            direct = await client.post(_API + "/" + endpoint, json={
                **body, "source_event_id": source,
            })
            assert direct.status_code == (503 if sealed else 422)
            assert direct.json() == {"detail": (
                "Local memory writes sealed by deletion protection" if sealed else _FORGOTTEN
            )}
            if sealed:
                new_direct = await client.post(_API + "/" + endpoint, json={
                    **body, "source_event_id": "new-explicit-operator-link",
                })
                assert new_direct.status_code == 503 and new_direct.json() == direct.json()
            assert await rows(endpoint) == final
            manual = await post(_API + "/" + endpoint, body)
            assert manual["source_event_id"] is None
            assert (await rows(endpoint))[manual["id"]] == manual
            removed = await client.delete(_API + "/" + endpoint + "/" + manual["id"])
            assert removed.status_code == 200
        else:
            manual = await post(_API + "/projects/" + other, {
                "expected_revision": original[other]["revision"],
                "summary": "Manual source-free project edit",
            })
            assert manual["summary"] == "Manual source-free project edit"
            assert manual["source_event_id"] == keep
        assert await rows(endpoint, _PEER) == peer_before
        assert not rt.coordinator.has_motion_authority(_ROBOT)


@pytest.mark.parametrize("sealed", [False, True], ids=["preseal", "postseal"])
@pytest.mark.parametrize(("kind", "op"), [
    ("ideas", "revisit"), ("ideas", "retire"),
    ("projects", "update_project"), ("projects", "pause_project"), ("projects", "retire_project"),
    ("reminders", "update"), ("reminders", "cancel"),
])
async def test_forgotten_initiating_event_cannot_mutate_unrelated_existing_row(
    tmp_path, monkeypatch, kind, op, sealed,
):
    """The initiating event is not the durable origin of the target row."""
    monkeypatch.setattr(memory_module, "_MAX_DELETED_EPISODE_IDS", 2)
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    old, new, fresh = "forgotten-old-command", "unrelated-newer-command", "genuine-fresh-command"
    old_text = "Old requested revision"
    new_text = "Newer legitimate revision"
    fresh_text = "Fresh requested revision"
    terminal = op in ("retire", "retire_project", "cancel")
    target = None
    model_receipts = []
    model_requests = []

    def model(request):
        assert request.url.path == "/api/chat" and request.url.host == "127.0.0.1"
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        model_requests.append(ctx["text"])
        if ctx.get("tool_results"):
            model_receipts.extend(ctx["tool_results"])
            return _silence()
        text = ctx["text"]
        if text.startswith("Make project"):
            return _reply("idea", {"op": "promote_project", "title": text})
        if text == "List current reminders":
            return _reply("remind", {"op": "list"})
        if kind == "ideas":
            arguments = {"op": op, "idea_id": target}
            if op == "revisit":
                arguments["summary"] = text
            return _reply("idea", arguments)
        if kind == "projects":
            arguments = {"op": op, "project_id": target}
            if op in ("update_project", "pause_project"):
                arguments["summary"] = text
            return _reply("idea", arguments)
        arguments = {"op": op, "intent_id": target}
        if op == "update":
            arguments["message"] = text
        return _reply("remind", arguments)

    async def make_target(post, turn, text, robot_id=_ROBOT):
        api = f"/v1/pet/{robot_id}"
        if kind == "projects":
            answer = await turn("root-" + text.replace(" ", "-"), "Make project " + text, robot_id)
            return _one(answer)["data"]["project_id"]
        if kind == "ideas":
            item = await post(api + "/ideas", {"summary": text})
        else:
            item = await post(api + "/reminders", {
                "trigger_kind": "observation", "trigger_query": text, "message": "Original cue",
            })
        return item["id"]

    async def mutate(turn, event, text):
        receipt = _one(await turn(event, text))
        assert receipt == model_receipts[-1]
        return receipt

    async with _session(tmp_path, token, model) as (rt, _, post, turn, rows):
        target = await make_target(post, turn, "first target")
        peer_target = await make_target(post, turn, "peer target", _PEER)
        initial = (await rows(kind))[target]
        peer_before = await rows(kind, _PEER)
        assert _one(await turn(old, old_text))["ok"]
        if terminal:
            # The old request had a real earlier effect. A later distinct live
            # target must not be consumed by re-executing that old request.
            target = await make_target(post, turn, "second target")
        else:
            assert (await mutate(turn, new, new_text))["ok"]
            updated = (await rows(kind))[target]
            assert updated != initial
            assert updated["source_event_id"] == initial["source_event_id"] != old
        before = await rows(kind)
        assert target in before and peer_target in peer_before
        await _forget(post, old, sealed=sealed)
        assert await rows(kind) == before
        _assert_fence(rt, old, fresh, sealed=sealed)

    async with _session(tmp_path, token, model) as (rt, client, post, turn, rows):
        assert await rows(kind) == before
        counts = len(model_requests), len(model_receipts), rt.pet.turn_states[_ROBOT].generation
        late = await turn(old, old_text)
        # Project and reminder edit receipts survive even when no tombstone fits.
        if sealed and kind == "ideas":
            _refused(_one(late), sealed=True)
            assert _one(late) == model_receipts[-1]
        else:
            assert late["action"] == "silence" and not late["text"] and not late["tool_results"]
            assert counts == (
                len(model_requests), len(model_receipts), rt.pet.turn_states[_ROBOT].generation,
            )
        after_old = await rows(kind)
        assert after_old == before
        current = await mutate(turn, fresh, fresh_text)
        after_fresh = await rows(kind)
        if sealed:
            _refused(current, sealed=True)
            assert after_fresh == before
        else:
            assert current["ok"] and after_fresh != before
        # Read-only tool and actual operator control stay available after seal.
        listed = await mutate(turn, "independent-read", "List current reminders")
        assert listed["ok"] and "reminders" in listed["data"]
        if sealed:
            if kind == "projects":
                manual = await post(_API + "/projects/" + target, {
                    "expected_revision": before[target]["revision"],
                    "summary": "Manual source-free edit",
                })
                assert manual["summary"] == "Manual source-free edit"
            else:
                manual = await client.delete(_API + "/" + kind + "/" + target)
                assert manual.status_code == 200
                assert manual.json()["state"] == ("dismissed" if kind == "ideas" else "canceled")
        assert await rows(kind, _PEER) == peer_before
        _assert_fence(rt, old, fresh, sealed=sealed)
        assert not rt.coordinator.has_motion_authority(_ROBOT)


@pytest.mark.parametrize("forget", [False, True], ids=["current", "late_forget"])
async def test_source_fence_after_planner_admission_before_mutation(
    tmp_path, monkeypatch, forget,
):
    """An admitted model cannot evade the transactional source check."""
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    source = "held-edit-source"
    entered = asyncio.Event()
    release = asyncio.Event()
    target = None

    async def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if ctx.get("tool_results"):
            return _silence()
        entered.set()
        await release.wait()
        return _reply("remind", {"op": "update", "intent_id": target, "message": "Changed cue"})

    async with _session(tmp_path, token, model) as (rt, _, post, turn, rows):
        original = await post(_API + "/reminders", {
            "trigger_kind": "observation", "trigger_query": "desk", "message": "Original cue",
        })
        target = original["id"]
        pending = asyncio.create_task(turn(source, "Change the cue."))
        try:
            await asyncio.wait_for(entered.wait(), timeout=3)
            if forget:
                await post(_API + "/forget", {"event_ids": [source]})
                _assert_fence(rt, source, "unrelated-fresh", sealed=False)
            release.set()
            answer = await asyncio.wait_for(pending, timeout=3)
        finally:
            release.set()
            if not pending.done():
                await pending
        after = (await rows("reminders"))[target]
        if forget:
            assert after == original
            # The current durable store guards the late effect; an independent
            # in-memory owner may instead retire the reply before dispatch.
            if answer["tool_results"]:
                _refused(_one(answer), sealed=False)
            else:
                assert answer["action"] == "silence" and not answer["text"]
        else:
            assert _one(answer)["ok"]
            assert after["message"] == "Changed cue"
            assert after["revision"] == original["revision"] + 1
