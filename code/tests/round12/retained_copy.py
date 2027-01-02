"""#2316: same visible words but different owner authorship; no text-matching deletion."""
import json
import time

import httpx
from test_phase7_virtual_sessions import _make_settings, _set_env_tokens
from test_project_brain_tool_outcome import _native_project_calls, _project_app
from test_project_week import _copy_store, _measure_activity, _opportunity, _say

ROBOT = "robot-01"
API = f"/v1/pet/{ROBOT}"
WORDS = "Try a new clue; start with the violet key."
PROGRESS = "Owner verified round one."
NEXT = "Compare shapes."


async def test_forget_origin_distinguishes_same_word_owner_rewrite(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    initial = time.time()
    now = [initial]
    monkeypatch.setattr(time, "time", lambda: now[0])
    settings = _make_settings(tmp_path / "seed")
    promoting = True
    contexts = []

    def model(request):
        ctx = json.loads(json.loads(request.content)["messages"][1]["content"])
        contexts.append(ctx)
        if promoting and not ctx.get("tool_results"):
            idea, = ctx["ideas"]
            return _native_project_calls([{
                "op": "promote_project", "idea_id": idea["id"], "title": "Clue game",
                "summary": idea["summary"], "next_experiment": NEXT,
            }])
        return _say('{"action":"silence"}')

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider:
        async with _project_app(settings, token, provider) as (rt, post, _, projects):
            # An older independently authored project is a guard against
            # global text deletion; same words alone confer no source link.
            independent = rt.memory.create_project(
                ROBOT, "Owner note", summary=WORDS, evidence_source="owner",
                source_event_id="independent-root",
            )
            idea = await post(f"{API}/ideas", {
                "summary": WORDS, "source_event_id": "origin-thought", "ttl_s": 86400,
            })
            _, *_, receipts = await _measure_activity(rt, desk=False)
            write, = [r for r in receipts if r.get("project_result") == "project_created"]
            assert write["ok"]
            game = next(p for p in await projects() if p["id"] == write["data"]["project_id"])
            assert game["summary"] == WORDS and game["origin_idea_id"] == idea["id"]
            assert game["source_event_id"] and game["source_event_id"] != idea["source_event_id"]
            promoting = False
            await post(f"{API}/projects/{game['id']}", {
                "expected_revision": game["revision"], "last_verified_step": PROGRESS,
                "evidence_source": "owner",
            })
            game = next(p for p in await projects() if p["id"] == game["id"])

        pre, after, visible = {}, {}, {}
        for name in ("copy", "same_words_owner"):
            branch = _copy_store(settings, tmp_path / name)
            now[0] = initial + 900
            async with _project_app(branch, token, provider) as (rt, post, _, projects):
                # Same disclosed content and revision, different field-level action:
                # one is an unrelated no-op owner edit; the other explicitly
                # reauthors the summary in identical words.
                field, value = ("summary", WORDS) if name == "same_words_owner" else (
                    "next_experiment", NEXT,
                )
                edit = {field: value}
                await post(f"{API}/projects/{game['id']}", {
                    "expected_revision": game["revision"], **edit,
                })
                pre[name] = {p["id"]: p for p in await projects()}
                assert pre[name][game["id"]]["revision"] == game["revision"] + 1
                assert pre[name][game["id"]]["summary"] == WORDS
                removed = await post(f"{API}/forget", {"event_ids": [idea["source_event_id"]]})
                assert removed["ideas_deleted"] == 1 and removed["projects_deleted"] == 0
                assert not rt.memory.list_active_ideas(ROBOT)
            now[0] += 86400
            async with _project_app(branch, token, provider) as (rt, _, _, projects):
                after[name] = {p["id"]: p for p in await projects()}
                before = len(contexts)
                await _opportunity(rt)
                visible[name] = {p["id"]: p for p in contexts[before]["active_projects"]}
                assert not rt.conversation.speaker.spoken
                for card in (after[name][game["id"]], visible[name][game["id"]]):
                    assert card["last_verified_step"] == PROGRESS
                    assert card["next_experiment"] == NEXT
                assert after[name][independent.id]["summary"] == WORDS
                assert visible[name][independent.id]["summary"] == WORDS
    assert pre["copy"] == pre["same_words_owner"], "Visible store pre-intervention must match"
    print("retained discriminator", {
        name: {
            "persisted_copy": after[name][game["id"]]["summary"] == WORDS,
            "visible_copy": visible[name][game["id"]]["summary"] == WORDS,
            "old_origin_link": after[name][game["id"]]["origin_idea_id"] == idea["id"],
            "revision": after[name][game["id"]]["revision"],
        } for name in after
    })
    assert after["same_words_owner"][game["id"]]["summary"] == WORDS
    assert visible["same_words_owner"][game["id"]]["summary"] == WORDS
    assert WORDS not in after["copy"][game["id"]]["summary"], "Source-derived copy survives Forget"
    assert WORDS not in visible["copy"][game["id"]]["summary"], "Forgotten copy enters planner"
