"""S01/S03: verify restart ownership and scheduler inputs across character and focus."""

import json

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from test_phase7_virtual_sessions import _csrf_from_ui, _make_settings, _open_app, _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session
from test_project_week import _activity_prompt, _look_call, _opportunity, _say, _set_scene


@pytest.mark.parametrize("muted", [False, True])
async def test_dashboard_reopen_preserves_mic_owner_not_motion(tmp_path, monkeypatch, muted):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    rid = "robot-01"
    ui = f"/ui/api/pet/{rid}"
    auth = {"Authorization": f"Bearer {token}"}
    character = "Patient and perceptive"
    for restart in (False, True):
        cfg = _make_settings(tmp_path)
        cfg.pet_autostart_enabled = False
        async with _open_app(create_app(cfg)) as (rt, client):
            commands = []
            voice = MacVoice(rt, commands.append)
            voice.attach()
            try:
                assert list(rt.coordinator.heads) == [rid]
                grant, = commands
                assert grant["op"] == "listen"
                page = (await client.get("/ui")).raise_for_status().text
                headers = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui(page)}
                if not restart:
                    (await client.post(f"/v1/pet/{rid}/behavior", headers=auth, json={
                        "expected_revision": 0, "character": character,
                        "preferences": [], "note": "synthetic",
                    })).raise_for_status()
                    (await client.post(ui + "/permissions", headers=headers, json={
                        "camera_enabled": True, "mic_enabled": not muted, "motion_enabled": True,
                    })).raise_for_status()
                current = [c for c in commands if c["op"] == "listen"][-1]
                assert current["enabled"] is not muted
                if not muted:
                    await voice.event({"event": "mic", "status": "listening",
                                       "epoch": current["epoch"]})
                count = len(commands)
                for _ in range(2):
                    assert token not in (await client.get("/ui")).raise_for_status().text
                    state = (await client.get(ui + "/state")).raise_for_status().json()
                    assert state["mac_mic"] == ("muted" if muted else "listening")
                    assert state["media"]["mic_enabled"] is not muted
                    assert state["media"]["camera_enabled"]
                    assert state["motion_enabled"] is not restart
                    assert state["motion_resets_on_restart"]
                    assert len(commands) == count and voice.speaker.output is voice
                profile = await client.get(f"/v1/pet/{rid}/profile", headers=auth)
                assert profile.raise_for_status().json()["character"] == character
                assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(rid)
                print("restart", restart, "muted", muted, commands)
            finally:
                await voice.close()
            assert voice.speaker.output is None and rt.virtual_media.mic_changed is None
        assert rt.process_shutdown_confirmed


RID = "robot-01"
API = f"/v1/pet/{RID}"


@pytest.mark.parametrize("character", ["Reflective gardener", "Playful puzzle maker"])
@pytest.mark.parametrize("focus", [False, True])
@pytest.mark.parametrize("prior", ["red", "blue"])
async def test_reopened_project_context_with_identical_look(
    tmp_path, monkeypatch, character, focus, prior,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    calls = []

    def planner(request):
        context = _activity_prompt(request)
        calls.append((context, json.loads(request.content)))
        if context.get("tool_results"):
            return _say('{"action":"silence"}')
        return httpx.Response(200, json={"message": {"tool_calls": [_look_call()]}})

    async with _authorized_project_session(tmp_path, token, planner) as (rt, post, _, _):
        await post(API + "/behavior", {"expected_revision": 0, "character": character,
                                       "preferences": [], "note": "Synthetic"})
        project = rt.memory.create_project(
            RID, "Color journal", summary=f"Owner reported a {prior} key.",
            next_experiment="Compare the next key sighting.", source_event_id="journal-start",
        )
    assert not calls and rt.process_shutdown_confirmed

    async with _authorized_project_session(tmp_path, token, planner) as (fresh, post, _, _):
        await post("/ui/api/pet/robot-01/permissions", {"camera_enabled": True})
        await post("/ui/api/pet/robot-01/media/source", {"source": "virtual_desk"})
        await _set_scene(post, hide=("blue keys",))
        await post(API + "/deep-focus", {"active": focus})
        state = await _opportunity(fresh)
        assert state.last_initiative_suppression == "model_chose_silence"
        initial, after = calls
        for ctx, packet in (initial, after):
            assert ctx["deep_focus"] is focus
            assert character in packet["messages"][0]["content"]
            row, = ctx["active_projects"]
            assert row["id"] == project.id and row["summary"] == project.summary
        result, = after[0]["tool_results"]
        assert result["ok"] and result["data"]["visible_matches"] == ["red key"]
        hint = result["data"]["optional_idea_arguments_to_record_this_observation"]
        assert hint["project_id"] == project.id and hint["look_call_id"] == result["call_id"]
        assert not fresh.conversation.speaker.spoken and not fresh.coordinator.jobs
        assert fresh.memory.get_project(RID, project.id) == project
