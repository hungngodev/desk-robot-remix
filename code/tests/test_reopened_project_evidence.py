"""Check which evidence and effects survive a new store or a new turn."""

import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.memory import MemoryStore, ProjectRevisionConflict
from desk_robot.pet_brain import _load_local_active_projects
from desk_robot.proactive_brain import ActiveToolRegistry
from test_memory_retention_status import record
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls


@pytest.mark.parametrize("retract", [False, True], ids=["keep", "forget-view"])
def test_reopened_journal_keeps_independent_same_words(tmp_path, retract):
    rid = "robot-01"
    store = MemoryStore(tmp_path, [rid])
    now = time.time()
    detail = "Blue key beside the tray"
    assert record(store, rid, "view", now, detail)
    journal = store.create_project(rid, "Journal", "Original note", source_event_id="start")
    # A second project has the same words but an independent owner.
    other = store.create_project(rid, "Story", detail, source_event_id="owner")
    seen = store.update_project(
        rid, journal.id, journal.revision, source_event_id="view",
        desk_observation=lambda: ("blue key", now), summary=detail,
        next_experiment="Try the tray",
    )
    store.update_project(rid, journal.id, seen.revision, next_experiment="Check the shelf")
    idea = store.save_idea(rid, detail, source_event_id="view", now=now)
    timer = store.create_standing_intent(
        rid, "timer", "tea", "Stir tea", delay_s=300, source_event_id="tea", now=now,
    )
    store.set_habit(rid, "favorite_game", "chess")

    def check(db, removed):
        projects = _load_local_active_projects(
            SimpleNamespace(memory=db), rid, query_text="", habits=(),
        )
        by_id = {p["id"]: p for p in projects}
        assert by_id[other.id]["summary"] == detail
        current = by_id[journal.id]
        assert current["revision"] == (4 if removed else 3)
        assert current["summary"] == ("Original note" if removed else detail)
        assert current["next_experiment"] == "Check the shelf"
        assert current.get("observation", {}).get("label") == (None if removed else "blue key")
        assert (db.get_episode(rid, "view") is None) == removed
        assert [i.id for i in db.list_active_ideas(rid, now=now)] == ([] if removed else [idea.id])
        assert not db.list_active_ideas(rid, now=now + 3601)
        assert db.get_standing_intent(timer.id) == timer
        habit, = db.list_habits(rid)
        assert (habit.key, habit.value) == ("favorite_game", "chess")

    check(store, False)
    reopened = MemoryStore(tmp_path, [rid])
    check(reopened, False)
    if retract:
        assert reopened.forget_episode(rid, "view")
    check(MemoryStore(tmp_path, [rid]), retract)


@pytest.mark.parametrize("boundary", ["lost_answer", "before_dispatch", "before_receipt"])
async def test_project_edit_after_lost_answer(tmp_path, monkeypatch, boundary):
    token, _ = _set_env_tokens(monkeypatch)
    old, new = "Sketch the craters.", "Track the phases."
    receipts, requests = [], []

    def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        requests.append(ctx.get("text"))
        if rows := ctx.get("tool_results"):
            receipt, = rows
            assert receipt["ok"] and receipt["data"]["updated"]
            receipts.append(receipt)
            if boundary == "lost_answer" and len(receipts) == 1:
                return httpx.Response(503, json={"error": "Lost answer"})
            return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})
        chart, = ctx["active_projects"]
        return _native_project_calls([{
            "op": "update_project", "project_id": chart["id"],
            "expected_revision": chart["revision"], "next_experiment": ctx["text"],
        }])

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, projects):
        chart = rt.memory.create_project("robot-01", "Moon chart")
        if boundary == "lost_answer":
            with pytest.raises(httpx.HTTPStatusError) as lost:
                await ask("original", old)
            assert lost.value.response.status_code == 503
            assert receipts[0]["data"]["project_id"] == chart.id
        else:
            reached = asyncio.Event()
            dispatch = ActiveToolRegistry.execute_batch

            async def pause(registry, calls, *args, **kwargs):
                call, = calls
                assert call.name == "idea"
                if boundary == "before_receipt":
                    result, = await dispatch(registry, calls, *args, **kwargs)
                    assert result.ok and result.data["updated"]
                    assert result.call_id == call.call_id
                reached.set()
                await asyncio.Event().wait()  # Caller disappears at this boundary.

            with monkeypatch.context() as patch:
                patch.setattr(ActiveToolRegistry, "execute_batch", pause)
                task = asyncio.create_task(ask("original", old))
                try:
                    await asyncio.wait_for(reached.wait(), 3)
                    held, = await projects()
                    assert held["revision"] == (1 if boundary == "before_dispatch" else 2)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                assert task.cancelled() and not receipts
            if boundary == "before_dispatch":
                await ask("original", old)
                assert receipts[0]["data"]["project_id"] == chart.id
        saved, = await projects()
        assert (saved["revision"], saved["next_experiment"]) == (2, old)

        await ask("correction", new)
        corrected, = await projects()
        assert (corrected["revision"], corrected["next_experiment"]) == (3, new)
        prior = len(requests)
        if boundary == "lost_answer":
            with pytest.raises(httpx.HTTPStatusError) as retry:
                await ask("original", old)
            assert retry.value.response.status_code == 503
        else:
            assert (await ask("original", old))["action"] == "silence"
        assert len(requests) == prior
        assert await projects() == [corrected]

    async with _authorized_project_session(tmp_path, token, model) as (_, _, ask, projects):
        assert (await ask("original", old))["action"] == "silence"
        assert await projects() == [corrected]
        assert len(requests) == prior
        assert len(receipts) == (1 if boundary == "before_receipt" else 2)
        await ask("fresh", old)
        final, = await projects()
        assert (final["id"], final["revision"], final["next_experiment"]) == (chart.id, 4, old)


@pytest.mark.parametrize("boundary", ["complete", "before-second", "after-second"])
async def test_cancel_between_project_edits(tmp_path, monkeypatch, boundary):
    cancel = boundary != "complete"
    second_committed = boundary != "before-second"
    token, _ = _set_env_tokens(monkeypatch)
    rid = "robot-01"
    both, correction = "Update both projects.", "Correct the moon chart."
    reached, release = asyncio.Event(), asyncio.Event()
    requests, writes = [], []
    run = ActiveToolRegistry._run_one

    async def barrier(registry, call, *args, **kwargs):
        if call.call_id == "pair_1" and boundary != "after-second":
            reached.set()
            await release.wait()
        writes.append(call.call_id)
        result = await run(registry, call, *args, **kwargs)
        assert result.ok and result.data["updated"]
        if call.call_id == "pair_1" and boundary == "after-second":
            reached.set()
            await release.wait()
        return result

    def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        requests.append(ctx["text"])
        if rows := ctx.get("tool_results"):
            assert all(row["ok"] and row["data"]["updated"] for row in rows)
            return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})
        shown = {p["id"]: p for p in ctx["active_projects"]}
        assert shown.keys() == {kite.id, moon.id}
        pair = ctx["text"] == both
        edits = [(kite.id, "New kite"), (moon.id, "New chart")] if pair else [
            (moon.id, "Corrected chart")
        ]
        return _native_project_calls([
            {"op": "update_project", "project_id": key, "expected_revision": shown[key]["revision"],
             "summary": summary} for key, summary in edits
        ], prefix="pair" if pair else "fresh")

    async def snapshot(projects):
        return {p["id"]: (p["revision"], p["summary"]) for p in await projects()}

    monkeypatch.setattr(ActiveToolRegistry, "_run_one", barrier)
    async with _authorized_project_session(tmp_path, token, model) as (rt, post, ask, projects):
        kite = rt.memory.create_project(rid, "Paper kite", "Old kite")
        moon = rt.memory.create_project(rid, "Moon chart", "Old chart")
        task = asyncio.create_task(ask("original", both))
        try:
            await asyncio.wait_for(reached.wait(), 3)
            expected = {kite.id: (2, "New kite"), moon.id: (1, "Old chart")}
            if boundary == "after-second":
                expected[moon.id] = (2, "New chart")
            assert await snapshot(projects) == expected
            assert writes == (["pair_0", "pair_1"] if boundary == "after-second" else ["pair_0"])
            if cancel:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 3)
            else:
                release.set()
                result = await asyncio.wait_for(task, 3)
                assert [row["call_id"] for row in result["tool_results"]] == ["pair_0", "pair_1"]
                expected[moon.id] = (2, "New chart")
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert await snapshot(projects) == expected
        assert writes == (["pair_0", "pair_1"] if second_committed else ["pair_0"])
        assert len(requests) == (1 if cancel else 2)
        before = requests.copy(), writes.copy()
        await post(f"/v1/pet/{rid}/projects/{kite.id}", {
            "expected_revision": 2, "summary": "Owner correction",
        })
        expected[kite.id] = (3, "Owner correction")
        assert await snapshot(projects) == expected and not rt.conversation.speaker.spoken
        if cancel:
            with pytest.raises(httpx.HTTPStatusError) as retry:
                await ask("original", both)
            assert retry.value.response.status_code == 503
            assert retry.value.response.json()["detail"] == "Pet brain turn unavailable"
        else:
            await ask("original", both)
        assert (requests, writes) == before and await snapshot(projects) == expected

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, ask, projects):
        assert await snapshot(projects) == expected
        replay = await ask("original", both)
        assert replay["action"] == "silence" and not replay["tool_results"]
        assert (requests, writes) == before and await snapshot(projects) == expected
        await ask("fresh-correction", correction)
        expected[moon.id] = (expected[moon.id][0] + 1, "Corrected chart")
        assert writes == before[1] + ["fresh_0"]
        assert await snapshot(projects) == expected and not rt.conversation.speaker.spoken


def test_reopened_project_edit_requires_current_continuation(tmp_path):
    rid = "robot-01"
    store = MemoryStore(tmp_path, [rid])
    chart = store.create_project(rid, "Moon chart")
    old = "Sketch the craters."
    first = store.update_project(
        rid, chart.id, chart.revision, source_event_id="original", next_experiment=old,
    )
    assert first.revision == 2 and store.event_replay_fenced(rid, "original")
    with pytest.raises(ProjectRevisionConflict, match="already applied"):
        store.update_project(rid, chart.id, 2, source_event_id="original", summary="Review sketch")

    def check_receipt(receipt):
        saved = MemoryStore(tmp_path, [rid]).get_project(rid, chart.id)
        assert saved == receipt, "stored project diverged from receipt"

    check_receipt(first)
    continued = store.update_project(
        rid, chart.id, 2, source_event_id="original", summary="Review sketch",
        previous_edit_revision=first.revision,
    )
    assert (continued.revision, continued.summary) == (3, "Review sketch")
    corrected = store.update_project(rid, chart.id, 3, next_experiment="Track the phases.")
    store = MemoryStore(tmp_path, [rid])
    assert store.get_project(rid, chart.id) == corrected and corrected.revision == 4
    for prior in (None, continued.revision):
        with pytest.raises(ProjectRevisionConflict, match="already applied"):
            store.update_project(
                rid, chart.id, 4, source_event_id="original",
                previous_edit_revision=prior, next_experiment=old,
            )
        assert store.get_project(rid, chart.id) == corrected
    fresh = store.update_project(rid, chart.id, 4, source_event_id="fresh", next_experiment=old)
    assert (fresh.revision, fresh.next_experiment) == (5, old)
    check_receipt(fresh)

    # Canary: misuse continuation authority to commit the same edit twice,
    # but give the verifier only the original successful receipt.
    duplicate = store.update_project(
        rid, chart.id, fresh.revision, source_event_id="fresh", next_experiment=old,
        previous_edit_revision=fresh.revision,
    )
    assert (duplicate.revision, duplicate.next_experiment) == (6, old)
    with pytest.raises(AssertionError, match="stored project diverged from receipt"):
        check_receipt(fresh)
    check_receipt(duplicate)


async def test_reopened_journal_is_not_a_navigation_hint(settings, monkeypatch):
    from desk_robot.object_search import SearchViewpoint
    from desk_robot.object_targets import ObjectEvidence
    from desk_robot.runtime import Runtime
    from test_spatial_runtime_integration import SpatialHead, _seed_safe_grid

    rid = "robot-01"
    store = MemoryStore(settings.memory_dir, [robot.id for robot in settings.robots])
    at = time.time() - 20
    assert record(store, rid, "view", at, "Blue key beside the tray")
    journal = store.create_project(rid, "Journal", source_event_id="start")
    store.update_project(
        rid, journal.id, journal.revision, source_event_id="view",
        desk_observation=lambda: ("blue key", at),
    )
    rt = Runtime(settings)
    try:
        assert rt.memory is not store
        project, = _load_local_active_projects(rt.pet, rid, query_text="keys", habits=())
        observation = project["observation"]
        assert observation["historical_not_current"] and observation["label"] == "blue key"
        now = rt.spatial.now_us()
        monkeypatch.setattr(rt.spatial, "now_us", lambda: now)
        _seed_safe_grid(rt.spatial, rid, SpatialHead(rid))
        st = rt.spatial.state(rid)
        rt.spatial.register_viewpoint(rid, SearchViewpoint(
            robot_id=rid, origin_id=st.origin_id, epoch=st.epoch, anchor_id=st.anchor_id,
            calibration_id=st.calibration_id, viewpoint_id="east", cell=(4, 2), heading=0,
            priority=1, previously_reachable=True, inspected_in_request=False,
        ))

        def plan():
            return rt.spatial.plan_navigation(
                rid, start=(2, 2), heading=0, label=observation["label"], now_us=now,
            )

        control, _, _ = rt.spatial.plan_navigation(rid, start=(2, 2), goal=(4, 2), now_us=now)
        assert control.status == "planned" and not control.may_execute
        route, target, search = plan()
        assert route.status == "rejected" and search.reason == "no_same_map_last_seen_hint"
        assert target.status == "unknown" and target.search_hint_mm is None
        assert rt.spatial.record_object_sighting(rid, ObjectEvidence(
            robot_id=rid, label=observation["label"], source="camera_seen",
            seen_at_wall_s=time.time() - 4, receipt_us=now - 3_000_000, captured_us=now - 3_000_000,
            origin_id=st.origin_id, epoch=st.epoch, anchor_id=st.anchor_id,
            calibration_id=st.calibration_id, camera_boot=st.camera_boot,
            host_boot_id=rt.spatial.host_boot_id, camera_grant=settings.camera_consent_generation,
            frame_seq=1, floor_mm=(240, 50), projection_qualified=True, confidence=0.9,
        ))
        route, target, search = plan()
        assert route.status == "planned" and not route.may_execute
        assert target.status == "last_seen" and target.confirmed_floor_mm is None
        assert search.status == "viewpoint_proposal" and search.viewpoint_id == "east"
        assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(rid)
    finally:
        await rt.close()
