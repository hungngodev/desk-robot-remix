"""Authenticated UI /turn with native tool proposals; actual runtime, virtual desk and SQLite.

Seven separate arms; proposed Approach is refused because startup Motion is OFF.
A simulated display/sighting/queued work is not physical evidence. The model is
scripted, never an actual provider. Run from code/ with locked dev dependencies.
"""
import json

import httpx
import pytest
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session
from test_project_week import _set_scene

ROBOT = "robot-01"
PEER = "robot-02"
CASES = [
    ("look", {"view": "virtual_desk", "focus": "blue key"}, "Please look for the blue key."),
    ("inspect", {"target": "status"}, "Please check your status."),
    ("recall", {"op": "read", "event_ids": ["own-note"]}, "Where is my lantern?"),
    ("express", {"mood": "happy"}, "Please show a happy expression."),
    ("remind", {"op": "create", "trigger_query": "lantern", "message": "Pack the lantern.",
                "scope": "private"}, "Please remind me to pack the lantern."),
    ("idea", {"op": "promote_project", "title": "Mosaic experiment", "summary": "Try a mosaic."},
     "Please create a mosaic experiment."),
    ("approach", {"target": "desk lamp", "max_steps": 2}, "Please approach the desk lamp."),
]

@pytest.mark.parametrize(("tool", "arguments", "text"), CASES, ids=[c[0] for c in CASES])
async def test_seven_tools_through_real_ui_turn(tmp_path, monkeypatch, tool, arguments, text):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    requests = []
    offered = []
    def model(request):
        payload = json.loads(request.content)
        requests.append(payload)
        offered.append({entry["function"]["name"] for entry in payload.get("tools", ())})
        if len(requests) == 1:
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "id": "r12-" + tool, "function": {"name": tool, "arguments": arguments},
            }]}})
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})
    async with _authorized_project_session(
        tmp_path, token, model, two_pets=True,
    ) as (rt, post, ask, projects):
        await _set_scene(post, "red_tape_blue_keys")
        assert rt.memory.remember(ROBOT, "own-note", "Lantern on the east shelf.",
                                  kind="object", source_robot=ROBOT, witnessed=True)
        assert rt.memory.remember(PEER, "peer-note", "Peer lantern on a west shelf.",
                                  kind="object", source_robot=PEER, witnessed=True)
        assert not rt.coordinator.has_motion_authority(ROBOT)
        response = await ask("r12-" + tool, text)
        rows = [r for r in response.get("tool_results", ()) if r["name"] == tool]
        print(tool, "offered", tool in offered[0], "requests", len(requests),
              "response action", response["action"], "statuses", [r["status"] for r in rows])
        assert not rt.conversation.speaker.spoken
        assert not rt.coordinator.has_motion_authority(ROBOT)
        assert tool in offered[0] and len(rows) == 1
        row, = rows
        assert row["pickup_authorized"] is False and row["verified_motion"] is False
        data = row["data"]
        if tool == "approach":
            # This arm requires an actual refused proposal, not omitted coverage.
            assert not row["ok"] and row["status"] == "refused"
            assert row["error"] == "approach_requires_active_motion_and_pose"
            assert not data.get("dispatched")
            return
        assert row["ok"] and row["status"] == "observed", row
        if tool == "look":
            assert data["source"] == "virtual_desk" and data["captured"] and data["detected"]
            assert data["visible_matches"] == ["blue key"] and len(data["boxes"]) == 1
        elif tool == "inspect":
            assert data["robot_id"] == ROBOT and data["source"] == "virtual_read_only_status"
            assert data["data"]["armed"] is False and data["verified_charging"] is False
        elif tool == "recall":
            episode, = data["episodes"]
            assert episode["event_id"] == "own-note" and episode["source_robot"] == ROBOT
            assert episode["summary"] == "Lantern on the east shelf."
        elif tool == "express":
            assert data["displayed"] and data["sent"] and data["mood"] == "happy"
        elif tool == "remind":
            intent = rt.memory.get_standing_intent(data["intent_id"])
            assert data["created"] and intent.robot_id == ROBOT and intent.scope == "private"
            assert intent.message == "Pack the lantern." and intent.revision == 1
            assert intent.state == "armed" and intent.delivery_count == 0
            assert not rt.memory.list_standing_intents(PEER)
            saved = rt.memory.list_standing_intents(ROBOT)
            before = len(requests)
            await ask("r12-" + tool, text)
            assert len(requests) == before and rt.memory.list_standing_intents(ROBOT) == saved
        elif tool == "idea":
            project, = await projects()
            assert data["created"] and data["project_id"] == project["id"]
            assert project["revision"] == 1 and project["title"] == "Mosaic experiment"
            assert not await projects(PEER)
            before = len(requests)
            await ask("r12-" + tool, text)
            assert len(requests) == before and await projects() == [project]
