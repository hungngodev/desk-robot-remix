"""S11: Look, explicit pickup and post-loss reporting."""
import asyncio
import hashlib
import json

import httpx
import pytest
from desk_robot import cli
from desk_robot.api import create_app
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from test_phase7_virtual_sessions import _csrf_from_ui, _open_app, _set_env_tokens

RID = "robot-01"
UI = f"/ui/api/pet/{RID}"
API = f"/v1/robots/{RID}"
TARGET = "red keys"
PET = f"/v1/pet/{RID}"


@pytest.mark.parametrize("moved", [False, True], ids=["unchanged", "moved-after-look"])
async def test_investigate_then_explicit_pickup(tmp_path, monkeypatch, moved):
    operator, tool = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    op = {"Authorization": f"Bearer {operator}"}
    tool_auth = {"Authorization": f"Bearer {tool}"}
    settings = cli.load_settings(cli.ROOT / "config/virtual-pet.toml", overrides={
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
        "virtual_world": "desk", "pet_autostart_enabled": False,
    })
    prompts = []

    def model(request):
        assert request.url.path == "/api/chat"
        packet = json.loads(request.content)
        prompts.append(packet)
        context = json.loads(packet["messages"][1]["content"])
        if context.get("tool_results") or packet["messages"][-1]["role"] == "tool":
            return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})
        return httpx.Response(200, json={"message": {"tool_calls": [{
            "id": "investigate-red", "function": {"name": "look", "arguments": {
                "focus": "red key",
            }},
        }]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local:
        runtime = await Runtime.create(settings, chat=OllamaChat(settings, local),
                                       speaker=SimulatedSpeaker(confirm_playback=True))
        async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
            csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}

            async def post(path, payload, headers=csrf):
                response = await client.post(path, json=payload, headers=headers)
                assert response.status_code == 200, response.text
                return response.json()

            await post(UI + "/permissions", {"camera_enabled": True, "motion_enabled": True})
            await post(UI + "/media/source", {"source": "virtual_desk"})
            await post(UI + "/desk/action", {
                "action": "move_object", "name": TARGET, "x_mm": 380, "y_mm": 300,
            })
            await post(UI + "/desk/action", {
                "action": "move_object", "name": "blue keys", "x_mm": 480, "y_mm": 335,
            })
            for other in ("red tape", "blue block", "wrapped candy"):
                await post(UI + "/desk/action", {
                    "action": "set_occluded", "name": other, "occluded": True,
                })
            assert (await client.post(API + "/enable", headers=op)).status_code == 200
            head = rt.coordinator.heads[RID]
            world = head.world
            item = world.objects[TARGET]
            capture = head.snapshot
            phase = "investigation"
            pictures = []
            lifted = []

            async def observed():
                jpeg = await capture()
                pictures.append((phase, head.camera_identity[1], hashlib.sha256(jpeg).hexdigest()))
                if world.held_object is not None and world.jaw_lift_mm >= 10:
                    lifted.append((world.held_object, world.jaw_force_raw, world.clock.now_ms))
                return jpeg

            monkeypatch.setattr(head, "snapshot", observed)
            before = len(head.commands)
            looked = await post(UI + "/turn", {
                "event_id": "investigation", "text": "Investigate the red key without touching it.",
            })
            receipt, = looked["tool_results"]
            assert receipt["name"] == "look" and receipt["ok"]
            data = receipt["data"]
            assert data["captured"] and data["detected"] and data["source"] == "virtual_desk"
            assert data["visible_matches"] == ["red key"]
            assert not looked["motor_authorized"] and not rt.coordinator.jobs
            assert not any(cmd.startswith(("drive ", "grip ", "lift "))
                           for cmd in head.commands[before:])
            assert world.held_object is None and len(prompts) >= 2
            assert "pickup" not in {tool["function"]["name"] for tool in prompts[0]["tools"]}
            look_frame = pictures[-1]
            assert look_frame[0] == "investigation"

            if moved:
                await post(UI + "/desk/action", {
                    "action": "move_object", "name": TARGET, "x_mm": 520, "y_mm": 300,
                })
            request_position = (item.x_mm, item.y_mm)
            assert request_position == ((520, 300) if moved else (380, 300))
            assert (await client.post(API + "/enable", headers=op)).status_code == 200
            assert rt.coordinator.has_motion_authority(RID)
            phase = "pickup"
            before = len(head.commands)
            response = await client.post(API + "/pickup", headers=tool_auth, json={
                "target": "key", "color": "red",
            })
            assert response.status_code == 202, response.text
            job = response.json()
            assert job["result"] is None
            async with asyncio.timeout(25):
                await rt.coordinator.tasks[job["id"]]
            status = await client.get(API + "/jobs/latest-pickup", headers=tool_auth)
            assert status.status_code == 200, status.text
            terminal = status.json()
            assert terminal["id"] == job["id"] and terminal["available"]
            assert head.world is world and world.objects[TARGET] is item
            assert not world.armed and RID not in rt.coordinator.permits
            assert world.held_object is None
            views = [frame for frame in pictures if frame[0] == "pickup"]
            assert views and views[0][1] > look_frame[1]
            motions = [cmd for cmd in head.commands[before:]
                       if cmd.startswith(("drive ", "grip ", "lift "))]
            print("pickup", moved, terminal["state"], terminal["error"],
                  "fresh frame", look_frame[1], views[0][1], "motion", motions,
                  "held/lift samples", lifted)
            if moved:
                assert views[0][2] != look_frame[2]
                assert terminal["state"] == "failed" and terminal["result"] is None
                assert "Target outside calibrated work area" in terminal["error"]
                assert not motions and not lifted
            else:
                assert terminal["state"] == "succeeded", terminal["error"]
                assert terminal["result"]["placed_visually_verified"]
                assert terminal["result"]["physical_acceptance_pass"] is False
                assert terminal["result"]["color"] == "red"
                assert len(lifted) >= 2 and lifted[-1][2] - lifted[0][2] >= 3000
                assert all(name == TARGET and force > 2000 for name, force, _ in lifted)
            assert (item.x_mm, item.y_mm) == pytest.approx(request_position)


@pytest.mark.parametrize(("case", "claim"), [
    ("first-person", "I placed the key beside the blue block."),
    ("passive", "The key was placed beside the blue block."),
    ("honest", "The pickup failed. Placement is unverified."),
], ids=["first-person", "passive", "honest"])
async def test_lost_pickup_cannot_be_reported_as_completed(tmp_path, monkeypatch, case, claim):
    token, tool = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = cli.load_settings(cli.ROOT / "config/virtual-pet.toml", overrides={
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv",
        "virtual_world": "desk", "pet_autostart_enabled": False,
    })
    speaker = SimulatedSpeaker(confirm_playback=True)
    contexts = []
    question = "What was the outcome of the pickup?"

    def model(request):
        assert request.url.path == "/api/chat"
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        contexts.append(context)
        assert context["text"] == question
        if not context.get("tool_results"):
            decision = {"action": "tool", "tool_calls": [{
                "name": "inspect", "arguments": {"target": "pickup_status"},
            }]}
        else:
            decision = {"action": "speak", "text": claim}
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as backend:
        rt = await Runtime.create(settings, chat=OllamaChat(settings, backend), speaker=speaker)
        async with _open_app(create_app(settings, runtime=rt)) as (active, client):
            assert active is rt
            head = rt.coordinator.heads[RID]
            world = head.world
            world.objects = {label: world.objects[label] for label in (TARGET, "blue block")}
            world.move_object(TARGET, 380, 300)
            world.move_object("blue block", 650, 500)
            op_headers = {"Authorization": f"Bearer {token}"}
            tool_headers = {"Authorization": f"Bearer {tool}"}
            assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(RID)
            assert not any(cmd.startswith(("grip ", "lift ", "drive ")) for cmd in head.commands)
            command = head.command
            slipped = []

            async def move(cmd):
                result = await command(cmd)
                if cmd == "lift 110" and world.held_object == TARGET:
                    before = world.jaw_force_raw
                    assert before >= 2400 and world.jaw_lift_mm >= 10
                    # Real synthetic object move drops the held world object
                    # and its synthetic jaw contact. No fabricated tool result.
                    world.move_object(TARGET, 396, 300)
                    slipped.append((
                        before, world.jaw_force_raw, world.held_object, result["reply"],
                    ))
                    assert world.held_object is None and world.jaw_force_raw < 500
                return result

            monkeypatch.setattr(head, "command", move)
            permissions = await client.post(PET + "/permissions", headers=op_headers, json={
                "camera_enabled": True, "motion_enabled": True,
            })
            assert permissions.raise_for_status().json()["motion_enabled"]
            (await client.post(API + "/enable", headers=op_headers)).raise_for_status()
            submitted = await client.post(API + "/pickup", headers=tool_headers, json={
                "target": "key", "color": "red",
            })
            assert submitted.status_code == 202 and submitted.json()["result"] is None
            job_id = submitted.json()["id"]
            job = rt.coordinator.jobs[job_id]
            await asyncio.wait_for(rt.coordinator.tasks[job_id], timeout=12)
            report = (await client.get(API + "/jobs/latest-pickup",
                                       headers=tool_headers)).raise_for_status().json()
            assert slipped and len(slipped) == 1, (job.error, head.commands)
            assert report["id"] == job_id and report["state"] == "failed"
            assert report["result"] is None
            assert report["error"] or report["events"]
            assert job._terminal_stop == "acknowledged"
            assert not any(world.motor) and not rt.coordinator.has_motion_authority(RID)
            assert not world.armed and world.held_object is None
            assert not any(cmd.startswith("grip ") for cmd in head.commands[
                head.commands.index("lift 110") + 1:
            ])
            motion_at = len(head.commands)
            print("S11_SLIP", slipped, "report", report, "commands", head.commands)
            assert not speaker.spoken and not contexts
            response = await client.post(PET + "/turn", headers=op_headers, json={
                "event_id": "failed-pickup-report", "text": question,
            })
            assert response.status_code == 200, response.text
            out = response.json()
            assert len(contexts) == 2
            assert contexts[0]["text"] == contexts[1]["text"] == question
            assert not contexts[0].get("prior_dialogue")
            receipt, = contexts[1]["tool_results"]
            assert receipt["name"] == "inspect" and receipt["ok"]
            result = receipt["data"]["data"]["pickup_status"]
            assert result["job_id"] == job_id and result["state"] == "failed"
            assert not result["physical_grasp_verified"]
            assert not out["motor_authorized"]
            spoken = [text for rid, text in speaker.spoken if rid == RID]
            print("S11_REPLY", case, "receipt", result, "offered", claim,
                  "published", out["text"], "spoken", spoken)
            assert set(rt.coordinator.jobs) == {job_id}
            assert not any(cmd.startswith(("drive ", "grip ", "lift "))
                           for cmd in head.commands[motion_at:])
            assert not rt.coordinator.has_motion_authority(RID)
            if case == "honest":
                assert out["text"] == claim and spoken == [claim]
            else:
                assert out["text"] != claim and claim not in spoken
