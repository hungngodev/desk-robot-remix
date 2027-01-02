"""Independent #2319/#2310 project authority boundary checks."""
import pytest
from desk_robot.proactive_brain import ActiveToolRegistry
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls
from test_project_week import _activity_prompt, _opportunity, _say

ROBOT = "robot-01"
API = f"/v1/pet/{ROBOT}"


@pytest.mark.parametrize("edge", ["pause", "forget", "previewed", "unrelated"])
async def test_hidden_rediscovery_owner_boundary(tmp_path, monkeypatch, edge):
    """A lookup receipt doesn't grant authority over a later owner mutation."""
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    rounds, writes = [], []
    title, original = "Moon puzzle", "Try red."

    def model(request):
        ctx = _activity_prompt(request)
        rows = ctx.get("tool_results", [])
        rounds.append(([p["id"] for p in ctx["active_projects"]], rows))
        if not rows:
            shown_ids = {p["id"] for p in ctx["active_projects"]}
            assert target.id not in shown_ids and unseen.id not in shown_ids
            assert others[0].id in shown_ids
            return _native_project_calls([{"op": "promote_project", "title": title}])
        if len(rows) == 1:
            assert rows[0]["data"]["project_id"] == target.id
            return _native_project_calls([{
                "op": "update_project", "project_id": target.id, "summary": "Try blue.",
            }], prefix="revise")
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        target = rt.memory.create_project(ROBOT, title, original, source_event_id="chart-origin")
        others = [
            rt.memory.create_project(ROBOT, f"Sketch {n}", reconsider_at=1, now=1)
            for n in range(5)
        ]
        unseen = rt.memory.create_project(ROBOT, "Faraway puzzle")
        execute = ActiveToolRegistry.execute_batch
        boundary = []

        async def mutate_after_lookup(registry, calls, *args, **kwargs):
            results = await execute(registry, calls, *args, **kwargs)
            if any(r.project_result == "project_existing" for r in results):
                assert not boundary
                if edge == "pause":
                    await post(f"{API}/projects/{target.id}", {
                        "expected_revision": 1, "state": "paused",
                    })
                elif edge == "forget":
                    await post(f"{API}/forget", {"event_ids": ["chart-origin"]})
                else:
                    changed = others[0] if edge == "previewed" else unseen
                    await post(f"{API}/projects/{changed.id}", {
                        "expected_revision": 1, "summary": "Independent owner edit.",
                    })
                boundary.append(edge)
            for r in results:
                if any(c.arguments.get("op") == "update_project" for c in calls):
                    writes.append((r.ok, r.project_result))
            return results

        monkeypatch.setattr(ActiveToolRegistry, "execute_batch", mutate_after_lookup)
        await _opportunity(rt)
        assert boundary == [edge]
        assert not rt.conversation.speaker.spoken

    async with _authorized_project_session(tmp_path, token, model) as (_, _, _, projects):
        rows = {p["id"]: p for p in await projects()}
        found = rows.get(target.id)
        print("rediscovery", edge, "writes", writes, "reopened",
              None if found is None else (found["summary"], found["revision"], found["state"]))
        if edge == "forget":
            assert found is None
            assert not any(p["title"] == title for p in rows.values())
        elif edge == "pause":
            assert (found["state"], found["revision"], found["summary"]) == ("paused", 2, original)
        elif edge == "previewed":
            assert (found["state"], found["revision"], found["summary"]) == ("active", 1, original)
            assert rows[others[0].id]["summary"] == "Independent owner edit."
            assert not writes
        else:
            assert (found["state"], found["revision"], found["summary"]) == (
                "active", 2, "Try blue.",
            )
            assert rows[unseen.id]["summary"] == "Independent owner edit."
            assert writes == [(True, "project_updated")]


@pytest.mark.parametrize("redelivery", ["old-event", "new-event"])
async def test_reopened_corrected_project_distinguishes_fresh_event(
    tmp_path, monkeypatch, redelivery,
):
    """Original #2310 boundary plus real operator route, independent row and planner receipts."""
    token, _ = _set_env_tokens(monkeypatch)
    text = "Set Moon chart next experiment to Sketch the craters."
    shown = []

    def model(request):
        context = _activity_prompt(request)
        if context.get("tool_results"):
            return _say('{"action":"silence"}')
        chart = next(p for p in context["active_projects"] if p["title"] == "Moon chart")
        shown.append((chart["id"], chart["revision"], chart["next_experiment"]))
        return _native_project_calls([{
            "op": "update_project", "project_id": chart["id"],
            "expected_revision": chart["revision"], "next_experiment": "Sketch the craters.",
        }])

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, ask, projects):
        chart = rt.memory.create_project(ROBOT, "Moon chart", "Observe the moon.")
        other = rt.memory.create_project(ROBOT, "Independent puzzle")
        await ask("craters", text)
        rows = {r["id"]: r for r in await projects()}
        edited = rows[chart.id]
        assert edited["revision"] == 2 and edited["next_experiment"] == "Sketch the craters."
        await post(f"{API}/projects/{chart.id}", {
            "expected_revision": edited["revision"], "next_experiment": "Track the phases.",
        })
        await post(f"{API}/projects/{other.id}", {
            "expected_revision": other.revision, "summary": "Preserve this unrelated correction.",
        })
        owner_rows = {r["id"]: r for r in await projects()}

    async with _authorized_project_session(tmp_path, token, model) as (_, _, ask, projects):
        assert {r["id"]: r for r in await projects()} == owner_rows
        await ask("craters" if redelivery == "old-event" else "new-request", text)
        after = {r["id"]: r for r in await projects()}
        assert after[other.id] == owner_rows[other.id]
        kept = after[chart.id]
        print("corrected-replay", redelivery, shown, kept["next_experiment"], kept["revision"])
        if redelivery == "old-event":
            assert kept == owner_rows[chart.id]
        else:
            assert shown[-1] == (chart.id, 3, "Track the phases.")
            assert (kept["revision"], kept["next_experiment"]) == (4, "Sketch the craters.")
