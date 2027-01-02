"""S07 joined held Recall, selected review, delayed writer, deletion and full reopen."""
import asyncio
import json
from contextlib import asynccontextmanager
from threading import Event

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens

RID, PEER = "robot-01", "robot-02"
EVENT, KEEP = "s07-source", "s07-unrelated"
SECRET = "Synthetic cobalt acorn 731."
SURVIVOR = "Synthetic amber notebook 852."
PEER_NOTE = "Synthetic peer violet compass 963."
QUERY = "Read my two notes."
LATER_QUERY = "What are we working on now?"


@asynccontextmanager
async def _session(tmp_path, token):
    settings = _make_settings(tmp_path, two_pets=True)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    prompts = []

    def model(request):
        payload = json.loads(request.content)
        prompts.append(payload)
        context = json.loads(payload["messages"][-1]["content"])
        if context["text"] == LATER_QUERY:
            return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})
        if not context.get("tool_results"):
            call = {
                "id": "s07-recall",
                "function": {
                    "name": "recall", "arguments": {"op": "read", "event_ids": [EVENT, KEEP]},
                },
            }
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [call]}})
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    auth = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider:
        runtime = Runtime(
            settings, chat=OllamaChat(settings, provider),
            speaker=SimulatedSpeaker(confirm_playback=True),
        )
        async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
            async def get(path):
                return await client.get(path, headers=auth)

            async def post(path, data):
                return await client.post(path, headers=auth, json=data)

            async def delete(path):
                return await client.delete(path, headers=auth)

            async def ask(event, text=QUERY):
                return await post(f"/v1/pet/{RID}/turn", {"event_id": event, "text": text})

            yield rt, get, post, delete, ask, prompts


def _episodes(reply):
    row, = reply.raise_for_status().json()["tool_results"]
    assert row["name"] == "recall" and row["ok"]
    return {item["event_id"]: item["summary"] for item in row["data"]["episodes"]}


async def _export_context(get, prompts, api, expected):
    before = len(prompts)
    data = (await get(api + "/context")).raise_for_status().json()
    assert data["robot_id"] == RID and data["local_only"] and not data["motor_authorized"]
    assert len(prompts) == before  # local operator snapshot, not a model request
    context = data["context"]
    actual = {item["id"]: item["summary"] for item in context.get("active_projects", [])}
    assert actual == expected
    packed = json.dumps(data)
    assert SURVIVOR in packed and PEER_NOTE not in packed
    assert (SECRET in packed) is (SECRET in expected.values())
    print("operator context", len(actual), "source secret", SECRET in packed,
          "unrelated", SURVIVOR in packed)
    return data


def _habit_keys(memory):
    return {row.key for row in memory.list_habits(RID)}


@pytest.mark.parametrize("forget_target", [True, False], ids=["owner-forget", "peer-control"])
async def test_joined_forget_read_review_and_reopen(tmp_path, monkeypatch, forget_target):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    api = f"/v1/pet/{RID}"
    async with _session(tmp_path, token) as (rt, get, post, delete, ask, prompts):
        memory = rt.memory
        for robot, event, content in (
            (RID, EVENT, SECRET), (RID, KEEP, SURVIVOR), (PEER, EVENT, PEER_NOTE),
        ):
            assert memory.remember(
                robot, event, content, kind="heard_human", source_robot=robot, witnessed=True,
            )
        project = memory.create_project(RID, "Synthetic project", SECRET, source_event_id=EVENT)
        keep_project = memory.create_project(
            RID, "Independent project", SURVIVOR, source_event_id=KEEP,
        )
        original = {project.id: SECRET, keep_project.id: SURVIVOR}
        await _export_context(get, prompts, api, original)
        outcome = memory.record_outcome(
            RID, event_id=EVENT, cue=SECRET, chosen_action="speak", outcome="spoken_confirmed",
        )
        rated = await post(
            api + "/feedback", {"event_id": EVENT, "outcome_id": outcome.id, "feedback": "thanks!"},
        )
        assert rated.raise_for_status().json()["updated"] == 1
        assert "feedback_signal" in _habit_keys(memory)
        chosen = (await post(api + "/review-selection", {
            "outcome_id": outcome.id,
        })).raise_for_status().json()["selection_id"]
        review_path = f"/v1/review/{chosen}"
        assert SECRET in (await get(review_path)).raise_for_status().text

        read_started, review_started, write_started = (asyncio.Event() for _ in range(3))
        release = Event()
        real_read, real_review = memory.get_episode, memory.get_outcome
        loop = asyncio.get_running_loop()
        read_ids, writes = [], []

        def hold_read(robot, event):
            row = real_read(robot, event)
            if robot == RID:
                read_ids.append(event)
            if robot == RID and event == EVENT and not read_started.is_set():
                assert row is not None and row.summary == SECRET
                loop.call_soon_threadsafe(read_started.set)
                assert release.wait(8)
            return row

        def hold_review(robot, selected, *args, **kwargs):
            row = real_review(robot, selected, *args, **kwargs)
            if robot == RID and selected == outcome.id and not review_started.is_set():
                assert row is not None and row.cue == SECRET
                loop.call_soon_threadsafe(review_started.set)
                assert release.wait(8)
            return row

        def delayed_write():
            loop.call_soon_threadsafe(write_started.set)
            assert release.wait(8)
            writes.append(memory.remember(
                RID, EVENT, "Resurrected " + SECRET, kind="heard_human",
                source_robot=RID, witnessed=True,
            ))

        tasks = []
        with monkeypatch.context() as hooks:
            hooks.setattr(memory, "get_episode", hold_read)
            hooks.setattr(memory, "get_outcome", hold_review)
            old = asyncio.create_task(ask("s07-held"))
            review = asyncio.create_task(get(review_path))
            writer = asyncio.create_task(rt.memory_admission.submit_optional(
                request_id="s07-delayed-native-write", robot_id=RID, source="synthetic-held",
                kind="episode", consent_epoch=0, observed_at=loop.time(),
                write=delayed_write, coalescable=False,
            ))
            tasks.extend((old, review, writer))
            try:
                await asyncio.wait_for(asyncio.gather(
                    read_started.wait(), review_started.wait(), write_started.wait(),
                ), 3)
                assert all(not task.done() for task in tasks)
                assert rt.conversation.has_pending_memory_reads()
                assert rt.memory_admission.has_pending()
                before = len(prompts)
                if forget_target:
                    grant = rt.settings.voice_memory_consent_generation
                    rt.settings.voice_memory_tools_enabled = False
                    assert rt.settings.voice_memory_consent_generation > grant
                robot = RID if forget_target else PEER
                removed = await delete(f"/v1/pet/{robot}/memories/{EVENT}")
                assert removed.raise_for_status().json()["removed"] is True
                assert all(not task.done() for task in (review, writer))
            finally:
                release.set()
                results = await asyncio.gather(*tasks, return_exceptions=True)

        assert not any(isinstance(result, BaseException) for result in results), results
        old_reply, selected, receipt = results
        assert receipt.committed and writes == [False]
        assert not rt.conversation.has_pending_memory_reads()
        assert not rt.memory_admission.has_pending()
        if forget_target:
            assert old_reply.status_code == 200 and SECRET not in old_reply.text
            assert SECRET not in json.dumps(prompts[before:])
            assert KEEP not in read_ids
            assert selected.status_code == 410 and SECRET not in selected.text
            assert (await get(review_path)).status_code == 410
            assert memory.get_episode(RID, EVENT) is None
            assert memory.get_project(RID, project.id) is None
            assert "feedback_signal" not in _habit_keys(memory)
            assert memory.get_episode(PEER, EVENT).summary == PEER_NOTE
        else:
            assert _episodes(old_reply) == {EVENT: SECRET, KEEP: SURVIVOR}
            assert selected.status_code == 200 and SECRET in selected.text
            assert memory.get_episode(RID, EVENT).summary == SECRET
            assert memory.get_project(RID, project.id).summary == SECRET
            assert "feedback_signal" in _habit_keys(memory)
            assert memory.get_episode(PEER, EVENT) is None
        assert memory.get_episode(RID, KEEP).summary == SURVIVOR

    # New full app/runtime with the same private DB and current memory grant.
    assert rt.process_shutdown_confirmed
    async with _session(tmp_path, token) as (fresh, get, post, _, ask, prompts):
        assert (await get(review_path)).status_code == 410
        expected_export = {keep_project.id: SURVIVOR} if forget_target else original
        await _export_context(get, prompts, api, expected_export)
        listing = (await get(api + "/memories")).raise_for_status().json()["records"]
        assert {row["event_id"]: row["summary"] for row in listing} == (
            {KEEP: SURVIVOR} if forget_target else {EVENT: SECRET, KEEP: SURVIVOR}
        )
        assert fresh is not rt and fresh.memory is not memory
        assert fresh.memory.root == memory.root and not prompts
        response = await ask("s07-reopened")
        expected = {KEEP: SURVIVOR} if forget_target else {EVENT: SECRET, KEEP: SURVIVOR}
        assert _episodes(response) == expected
        first, followup = prompts
        initial_context = json.loads(first["messages"][-1]["content"])
        recall_context = json.loads(followup["messages"][-1]["content"])
        assert initial_context["text"] == recall_context["text"] == QUERY
        assert not initial_context.get("tool_results")
        recalled, = recall_context["tool_results"]
        assert recalled == response.json()["tool_results"][0]
        assert {
            item["event_id"]: item["summary"] for item in recalled["data"]["episodes"]
        } == expected
        assert SURVIVOR in json.dumps(followup) and PEER_NOTE not in json.dumps(prompts)
        assert (SECRET in json.dumps(prompts)) is not forget_target

        # A distinct later ordinary owner turn, not a replay or another Recall.
        later = (await ask("s07-later-prompt", LATER_QUERY)).raise_for_status().json()
        assert later["action"] == "silence" and not later["tool_results"]
        assert len(prompts) == 3
        later_context = json.loads(prompts[-1]["messages"][-1]["content"])
        assert later_context["text"] == LATER_QUERY and not later_context.get("tool_results")
        assert PEER_NOTE not in json.dumps(prompts[-1])
        assert (SECRET in json.dumps(prompts[-1])) is not forget_target
        shown_projects = later_context.get("active_projects", [])
        assert {p["id"]: p["summary"] for p in shown_projects} == expected_export
        assert any(p["id"] == project.id and p["summary"] == SECRET
                   for p in shown_projects) is not forget_target
        if forget_target:
            assert SECRET not in json.dumps(first) and SECRET not in json.dumps(followup)
        print("S07 later provider", forget_target, "exact recall", expected,
              "later projects", len(shown_projects), "peer marker absent")
        assert fresh.memory.get_episode(RID, KEEP).summary == SURVIVOR
        assert ("feedback_signal" in _habit_keys(fresh.memory)) is not forget_target
        project_after = fresh.memory.get_project(RID, project.id)
        assert (project_after is None) is forget_target
        assert fresh.memory.get_project(RID, keep_project.id).summary == SURVIVOR
        selected = await post(api + "/review-selection", {"outcome_id": outcome.id})
        assert selected.status_code == (404 if forget_target else 200)
        assert not fresh.conversation.speaker.spoken
    assert fresh.process_shutdown_confirmed
