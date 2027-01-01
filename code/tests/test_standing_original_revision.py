"""Actual original visual receipt committed before a genuine directed reminder edit."""

import asyncio
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from desk_robot.virtual_desk import HonestDeskVision, VirtualDeskHead

RID = "robot-01"
BASE = f"/v1/pet/{RID}"
UI = f"/ui/api/pet/{RID}"
OLD = "Remember to bring the old notebook."
NEW = "Remember to bring the revised notebook."
REQUEST = "Update my reminder to the revised notebook when red shapes change."


@pytest.mark.parametrize("case", [
    "query-edit", "short-query", "message-edit", "late-create", "before-insert", "unchanged",
    "same-view", "hidden-view", "same-body", "swap-body",
])
async def test_revised_target_not_eligible_from_old_camera_source(tmp_path, monkeypatch, case):
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "o" * 40)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
            "pet_quiet_hours": None,
        },
    )
    cfg.pet_autostart_enabled = False
    speaker = SimulatedSpeaker(confirm_playback=True)
    rt = await Runtime.create(cfg, speaker=speaker)
    assert isinstance(rt.pet.scene, HonestDeskVision)
    assert isinstance(rt.coordinator.heads[RID], VirtualDeskHead)
    assert isinstance(rt.conversation.chat, OllamaChat)
    query_edit = case in ("query-edit", "short-query")
    target_id = None
    calls = []

    async def model(request):
        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        ctx = json.loads(
            next(m["content"] for m in reversed(body["messages"]) if m["role"] == "user")
        )
        if ctx["text"] == REQUEST and not ctx.get("tool_results"):
            calls.append(REQUEST)
            args = {
                "op": "update",
                "intent_id": target_id,
                "trigger_query": "shapes" if case == "short-query" else "red shapes",
                "message": NEW,
            }
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "actual-update",
                                "function": {"name": "remind", "arguments": args},
                            }
                        ],
                    }
                },
            )
        return httpx.Response(200, json={"message": {"content": json.dumps({"action": "silence"})}})

    entered, release = asyncio.Event(), asyncio.Event()
    actual_store = rt.pet._store_observation
    stored = []

    captured, allow_store = asyncio.Event(), asyncio.Event()

    async def held_store(robot_id, change, **kwargs):
        if case == "before-insert" and not stored and kwargs.get("camera_derived"):
            captured.set()
            await asyncio.wait_for(allow_store.wait(), 5)
        ret = await actual_store(robot_id, change, **kwargs)
        if ret is not None and kwargs.get("camera_derived") and "red" in change.description:
            stored.append((ret, change))
            if len(stored) == 1:
                entered.set()
                await asyncio.wait_for(release.wait(), 5)
        return ret

    monkeypatch.setattr(rt.pet, "_store_observation", held_store)
    app = create_app(cfg, runtime=rt)

    async def wait(p, seconds=9):
        async with asyncio.timeout(seconds):
            while not p():
                await asyncio.sleep(0.02)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as planner,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + "o" * 40},
            trust_env=False,
        ) as user,
    ):
        rt.conversation.chat.client = planner
        csrf = {
            "X-Desk-Robot-UI-CSRF": re.search(
                r'name="desk-robot-csrf" content="([^"]+)"',
                (await user.get("/ui")).raise_for_status().text,
            )[1]
        }

        async def action(payload):
            return (
                (await user.post(UI + "/desk/action", headers=csrf, json=payload))
                .raise_for_status()
                .json()
            )

        async def rows():
            return (await user.get(BASE + "/memories")).raise_for_status().json()["records"]

        def current():
            return rt.memory.get_standing_intent(target_id)

        def settled():
            return (rt.pet._speech_task is None or rt.pet._speech_task.done()) and all(
                t.done() or m[1] not in ("standing_intent", "standing_floor", "deferred_speech")
                for t, m in rt.pet._owned_task_meta.items()
            )

        try:
            await action({"action": "set_occluded", "name": "red keys", "occluded": True})
            await action({"action": "move_object", "name": "red keys", "x_mm": 400, "y_mm": 300})
            assert not await rt.coordinator.vision.detect(
                await rt.coordinator.heads[RID].snapshot(), "red keys"
            )
            async def create_target(query, message):
                return (
                    await user.post(
                        BASE + "/reminders",
                        json={
                            "trigger_kind": "virtual", "trigger_query": query,
                            "message": message, "max_deliveries": 2,
                            "source_event_id": "original-request",
                        },
                    )
                ).raise_for_status().json()["id"]

            view_case = case in ("same-view", "hidden-view")
            if not view_case and case not in ("late-create", "before-insert"):
                target_id = await create_target(
                    "blue shapes" if query_edit else "red shapes", OLD
                )
            assert (await user.post(BASE + "/start")).raise_for_status().json()["enabled"]
            state = rt.pet.states[RID]
            await wait(
                lambda: (
                    state.gate._baseline is not None
                    and state.last_safety_fault == "none"
                    and state.last_safety_ready is True
                )
            )
            await action({"action": "set_occluded", "name": "red keys", "occluded": False})
            assert await rt.coordinator.vision.detect(
                await rt.coordinator.heads[RID].snapshot(), "red keys"
            )
            if case == "before-insert":
                await asyncio.wait_for(captured.wait(), 8)
                target_id = await create_target("red shapes", NEW)
                allow_store.set()
            await asyncio.wait_for(entered.wait(), 8)
            original, captured_change = stored[0]
            summary = captured_change.description
            retained_id = original.event_id
            (first,) = [r for r in await rows() if r["event_id"] == retained_id]
            assert (
                first["witnessed"]
                and first["kind"] == "object"
                and rt.memory.witnessed_episode_revision(RID, retained_id) == (summary, 0)
            )
            assert state.last_change is None or state.last_change.kind != "object"
            if view_case:
                media = rt.virtual_media
                epoch = media.desk_epoch(RID)
                captured_view = media.desk_view_revision(RID)
                watermark = state.last_scene_frame_at
                hide = case == "hidden-view"
                await action({"action": "set_occluded", "name": "red keys", "occluded": hide})
                assert media.desk_epoch(RID) == epoch
                assert (media.desk_view_revision(RID) != captured_view) is hide
                consider = rt.pet._consider_speech
                revisions = []
                errors = []

                def record(robot_id, change, *args, **kwargs):
                    try:
                        admitted = consider(robot_id, change, *args, **kwargs)
                        checkpoint = state.scene_checkpoint
                        if checkpoint and checkpoint.change is change is captured_change:
                            context = rt.pet.build_working_context(RID)
                            latest = context["observations"].get("latest_change")
                            revisions.append((checkpoint.desk_revision, latest))
                        return admitted
                    except Exception as exc:
                        errors.append(exc)
                        raise

                monkeypatch.setattr(rt.pet, "_consider_speech", record)
                release.set()
                await wait(lambda: errors or revisions or state.last_scene_frame_at != watermark)
                assert not errors and state.last_error is None, (errors, state.last_error)
                if not hide:
                    assert revisions
                for revision, latest in revisions:
                    if hide:
                        assert (revision, latest) == (captured_view, None)
                    else:
                        assert revision == captured_view and latest is not None
                        assert latest["historical_not_current"] is True
                        assert latest["description"] == summary[:200]
                return
            if case == "before-insert":
                assert first["observed_at"] < current().created_at
            else:
                assert [(item.id, item.revision) for item in original.matched_intents] == (
                    [] if query_edit or case == "late-create" else [(target_id, 1)]
                )
            if case in ("same-body", "swap-body"):
                admitted, resume = asyncio.Event(), asyncio.Event()
                session = speaker.session
                owners = []

                @asynccontextmanager
                async def held_session(robots):
                    async with session(robots):
                        owners.append(asyncio.current_task())
                        admitted.set()
                        await asyncio.wait_for(resume.wait(), 6)
                        yield

                monkeypatch.setattr(speaker, "session", held_session)
                prior = rt.coordinator.heads[RID]
                release.set()
                try:
                    await asyncio.wait_for(admitted.wait(), 4)
                    claim = current()
                    assert claim.state == "claimed" and claim.attempt_id
                    assert not speaker.spoken
                    swap = case == "swap-body"
                    if swap:
                        await action({"action": "swap_body"})
                    assert (rt.coordinator.heads[RID] is not prior) is swap
                finally:
                    resume.set()
                owner, = owners
                assert await asyncio.wait_for(owner, 4) == ([] if swap else [target_id])
                await wait(settled)
                row = current()
                assert row.state == "armed" and row.attempt_id is None  # Two deliveries allowed.
                assert row.delivery_count == int(not swap)
                assert speaker.spoken == ([] if swap else [(RID, OLD)])
                assert rt.memory.witnessed_episode_revision(RID, retained_id) == (summary, 0)
                assert not rt.coordinator.has_motion_authority(RID)
                return
            if case == "late-create":
                assert not rt.memory.list_standing_intents(RID)
                target_id = await create_target("red shapes", NEW)
                assert current().revision == 1
                assert not calls
            else:
                assert (
                    current().revision == 1
                    and current().state == "armed"
                    and current().delivery_count == 0
                )
            if query_edit or case == "message-edit":
                result = (
                    (
                        await user.post(
                            BASE + "/turn",
                            json={"event_id": "genuine-user-update", "text": REQUEST},
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                assert calls == [REQUEST]
                (update,) = [t for t in result["tool_results"] if t["name"] == "remind"]
                if case == "short-query":
                    assert current().trigger_query != "shapes", "Lost the requested red qualifier"
                    if not update["ok"] or not update["data"].get("updated"):
                        assert current().trigger_query == "blue shapes" and current().revision == 1
                        return
                assert update["ok"] and update["data"]["updated"] is True
                assert (
                    current().revision == 2
                    and current().message == NEW
                    and current().trigger_query == "red shapes"
                )
            else:
                assert current().revision == 1
            release.set()
            await wait(
                lambda: (
                    state.last_change is not None
                    and state.last_change.kind == "object"
                    and settled()
                )
            )
            after = current()
            first_speaks = tuple(speaker.spoken)
            print(
                "AFTER ORIGINAL",
                case,
                "SOURCE",
                retained_id,
                "ROW",
                after.state,
                after.revision,
                after.delivery_count,
                "SPOKEN",
                first_speaks,
            )
            assert [
                r["event_id"]
                for r in await rows()
                if r["kind"] == "object" and "red" in r["summary"]
            ] == [retained_id]
            # A new, independently acquired visible change legitimately matches
            # the current exact target; no artificial clock or repeated cue.
            await action({"action": "set_occluded", "name": "red keys", "occluded": True})
            assert not await rt.coordinator.vision.detect(
                await rt.coordinator.heads[RID].snapshot(), "red keys"
            )
            await wait(
                lambda: (
                    len(stored) == 2
                    and settled()
                    and current().delivery_count >= after.delivery_count + 1
                )
            )
            second = current()
            assert (
                stored[0][0].event_id != stored[1][0].event_id
                and len(
                    [r for r in await rows() if r["kind"] == "object" and "red" in r["summary"]]
                )
                == 2
            )
            assert not rt.coordinator.has_motion_authority(RID)
            print(
                "FRESH",
                case,
                "SOURCE",
                stored[1][0].event_id,
                "ROW",
                second.state,
                second.revision,
                second.delivery_count,
                "SPOKEN",
                speaker.spoken,
            )
            if case == "before-insert":
                later, = [r for r in await rows() if r["event_id"] == stored[1][0].event_id]
                assert later["observed_at"] > second.created_at == after.created_at
            if case == "unchanged":
                assert (
                    first_speaks == ((RID, OLD),)
                    and after.delivery_count == 1
                    and second.delivery_count == 2
                )
            else:
                assert (
                    first_speaks == ()
                    and after.delivery_count == 0
                    and second.delivery_count == 1
                    and speaker.spoken == [(RID, NEW)]
                )
        finally:
            allow_store.set()
            release.set()
