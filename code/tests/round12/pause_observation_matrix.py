"""Matched pause/reappearance controls at the real app/SQLite boundary."""
import json

import pytest
from desk_robot.proactive_brain import ActiveToolRegistry
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls
from test_project_week import _opportunity, _say

ROBOT = "robot-01"
API = f"/v1/pet/{ROBOT}"
SAME = "Continue the block game."


@pytest.mark.parametrize("mode", ["idle", "sound"])
@pytest.mark.parametrize(("title", "summary", "policy"), [
    pytest.param("Block game", SAME, "block", id="exact"),
    pytest.param("BLOCK game", SAME, "block", id="case"),
    pytest.param("Block  game", SAME, "block", id="spacing"),
    pytest.param("BLOCK  game", SAME, "block", id="case-spacing"),
    pytest.param("Block game!", SAME, "diagnostic", id="punctuation"),
    pytest.param("Paper folding", "Fold paper.", "allow", id="distinct"),
    pytest.param(
        "Block game", "A new word-count puzzle using the words Block game.",
        "diagnostic", id="name-reuse",
    ),
])
async def test_paused_project_alias_under_matched_proposals(
    tmp_path, monkeypatch, mode, title, summary, policy,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    roles, receipts = [], []

    def model(request):
        body = json.loads(request.content)
        context = json.loads(body["messages"][1]["content"])
        roles.append(context["role"])
        if len(roles) > 1:
            return _say('{"action":"silence"}')
        assert "idea" in {tool["function"]["name"] for tool in body["tools"]}
        assert not any(p["id"] == game.id for p in context.get("active_projects", []))
        return _native_project_calls([{
            "op": "promote_project", "title": title, "summary": summary,
        }])

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        game = rt.memory.create_project(
            ROBOT, "Block game", "Guess the moved blue blocks.", evidence_source="initiative",
        )
        await post(f"{API}/projects/{game.id}", {
            "state": "paused", "expected_revision": game.revision,
        })
        execute = ActiveToolRegistry.execute_batch

        async def observe(registry, calls, *args, **kwargs):
            results = await execute(registry, calls, *args, **kwargs)
            for row in results:
                if row.name == "idea":
                    receipts.append((
                        row.ok, row.project_result, row.error, row.data.get("created"),
                    ))
            return results

        monkeypatch.setattr(ActiveToolRegistry, "execute_batch", observe)
        if mode == "idle":
            await _opportunity(rt)
        else:
            rt.pet.states[ROBOT].enabled = True
            rt.pet.set_voice_monitor_ready(True)
            event = await post(f"{API}/sound-event", {
                "kind": "whistle", "description": "A nearby whistle.",
            })
            assert event["admitted"]
            await rt.pet._speech_tasks[ROBOT]
        assert roles and set(roles) == {"initiative" if mode == "idle" else "observation"}
        assert not rt.pet.states[ROBOT].last_error, rt.pet.states[ROBOT].last_error
        assert len(receipts) == 1, receipts
        assert not rt.conversation.speaker.spoken
        assert not rt.coordinator.has_motion_authority(ROBOT)

    async with _authorized_project_session(tmp_path, token, model) as (_, _, _, projects):
        rows = await projects()
        original, = [p for p in rows if p["id"] == game.id]
        assert (original["state"], original["revision"], original["summary"]) == (
            "paused", game.revision + 1, game.summary,
        )
        others = [p for p in rows if p["id"] != game.id]
        observed = [
            (p["title"], p["summary"], p["state"], p["evidence_source"]) for p in others
        ]
        print(mode, repr(title), policy, "receipts", receipts, "reopened", observed)
        assert len(others) <= 1
        if policy == "block":
            # Same normalized title *and* same continuation proposal, not a fuzzy title ban.
            assert not others, (receipts, observed)
        elif policy == "allow":
            new, = others
            assert new["title"] == title and new["summary"] == summary
            assert new["state"] == "active" and new["id"] != game.id
            assert receipts and receipts[-1][0] and receipts[-1][3] is True
        # Punctuation/title reuse is intentionally diagnostic: no new policy imposed.
