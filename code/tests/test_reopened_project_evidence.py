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
    assert store.get_project(rid, chart.id) == first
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
