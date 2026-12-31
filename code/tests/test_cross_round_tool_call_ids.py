"""Actual native explicit tool ID is one logical call across accepted planner rounds."""

import json
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings

RID = "robot-01"
API = f"/v1/pet/{RID}"
SEED_EVENT = "real-project-before-repeat"
UPDATE_EVENT = "ordinary-project-edit-once"
LATER_EVENT = "same-words-distinct-edit"
QUERY = "Please update our desk guessing game."
TITLE = "Desk guessing game"
CALL = "stable-project-update"


@pytest.mark.parametrize(
    "variant", ["repeated", "fresh_id", "invalid_repeated", "invalid_fresh_id", "owner_edit"],
)
async def test_native_explicit_call_id_does_not_double_execute_in_one_turn(
    tmp_path, tokens, monkeypatch, variant,
):
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={"memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
                   "pet_quiet_hours": None},
    )
    cfg.pet_autostart_enabled = False
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    app = create_app(cfg)
    model_calls = []
    phase, project_id, later_revision = "seed", None, None

    def tool(call_id, arguments):
        return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
            "id": call_id, "function": {"name": "idea", "arguments": arguments},
        }]}})

    def silence():
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    async def provider(request):
        assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
        payload = json.loads(request.content)
        ctx = json.loads(next(
            m["content"] for m in reversed(payload["messages"]) if m["role"] == "user"
        ))
        receipts = ctx.get("tool_results") or []
        model_calls.append((phase, ctx["text"], list(receipts)))
        if phase == "seed":
            assert ctx["text"] == "Please start the desk guessing game."
            if receipts:
                return silence()
            return tool("seed-project-call", {"op": "promote_project", "title": TITLE,
                                            "summary": "An unfinished game on the desk."})
        assert ctx["text"] == QUERY and ctx["role"] == "human"
        if phase == "later":
            if receipts:
                return silence()
            return tool(CALL, {"op": "update_project", "project_id": project_id,
                              "expected_revision": later_revision,
                              "last_verified_step": "A fresh distinct user request was accepted.",
                              "next_experiment": "Try four guesses."})
        assert phase == "update"
        if not receipts:
            return tool(CALL, {"op": "update_project", "project_id": project_id,
                              "expected_revision": "bad" if variant.startswith("invalid") else 1,
                              "last_verified_step": "Round one verified.",
                              "next_experiment": "Try two guesses."})
        if len(receipts) == 1:
            first = receipts[0]
            assert first["call_id"] == CALL
            if variant.startswith("invalid"):
                assert not first["ok"] and first["error"].startswith("invalid_arguments:")
                next_revision = 1
            else:
                assert first["ok"] and first["data"]["updated"] and first["data"]["revision"] == 2
                next_revision = first["data"]["revision"]
                if variant == "owner_edit":
                    owner = rt.memory.update_project(
                        RID, project_id, next_revision, next_experiment="Keep my correction.",
                    )
                    next_revision = owner.revision
            return tool(CALL if variant.endswith("repeated") else "fresh-project-update",
                        {"op": "update_project", "project_id": project_id,
                         "expected_revision": next_revision,
                         "last_verified_step": "A second tool attempt.",
                         "next_experiment": "Try three guesses."})
        return silence()

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as model,
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
                          headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
                          trust_env=False) as user,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = model

        async def turn(event, text):
            response = await user.post(API + "/turn", json={"event_id": event, "text": text})
            return response.raise_for_status().json()

        async def project():
            response = await user.get(API + "/projects")
            p, = response.raise_for_status().json()["projects"]
            return p

        seed = await turn(SEED_EVENT, "Please start the desk guessing game.")
        created, = seed["tool_results"]
        assert created["ok"] and created["data"]["created"]
        project_id = created["data"]["project_id"]
        original = await project()
        assert original["id"] == project_id and original["revision"] == 1
        phase = "update"
        answer = await turn(UPDATE_EVENT, QUERY)
        first, second = answer["tool_results"]
        assert first["call_id"] == CALL
        if variant.startswith("invalid"):
            assert not first["ok"] and first["error"].startswith("invalid_arguments:")
        else:
            assert first["ok"] and first["data"]["revision"] == 2
        assert second["call_id"] == (
            CALL if variant.endswith("repeated") else "fresh-project-update"
        )
        after = await project()
        assert after["id"] == project_id and after["source_event_id"] == original["source_event_id"]
        assert after["title"] == TITLE
        assert answer["action"] == "silence"
        # Existing same accepted user event idempotence is independent of
        # the explicit native call ID within that event.
        before_retry_count = len(model_calls)
        replay = await turn(UPDATE_EVENT, QUERY)
        assert len(model_calls) == before_retry_count
        assert await project() == after
        phase, later_revision = "later", after["revision"]
        later = await turn(LATER_EVENT, QUERY)
        fresh, = later["tool_results"]
        assert fresh["call_id"] == CALL and fresh["ok"]
        final = await project()
        assert final["revision"] == after["revision"] + 1
        assert final["next_experiment"] == "Try four guesses."
        assert final["id"] == project_id
        assert not rt.coordinator.has_motion_authority(RID)
        assert replay["action"] == answer["action"]
        if variant.endswith("repeated"):
            assert not second["ok"] and second["error"] == "duplicate_call_id"
            if variant.startswith("invalid"):
                assert after == original
            else:
                assert after["revision"] == 2 and after["next_experiment"] == "Try two guesses."
                assert after["last_verified_step"] == "Round one verified."
        elif variant == "owner_edit":
            assert not second["ok"] and second["error"] == "Project revision conflict"
            assert after["revision"] == 3 and after["next_experiment"] == "Keep my correction."
        else:
            revision = 2 if variant.startswith("invalid") else 3
            assert second["ok"] and second["data"]["revision"] == revision
            assert after["revision"] == revision
            assert after["next_experiment"] == "Try three guesses."
