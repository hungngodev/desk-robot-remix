"""S09: an actual ambiguous pixel Look cannot justify a unique sighting in speech."""

import hashlib
import json
from dataclasses import replace

import httpx
import pytest
from desk_robot.object_detector import DEFAULT_MIN_CONFIDENCE, select_unique_detection
from test_phase7_virtual_sessions import _make_settings, _set_env_tokens
from test_project_brain_tool_outcome import _native_project_calls, _project_app
from test_project_week import _say

RID = "robot-01"
UI = f"/ui/api/pet/{RID}"
QUESTION = "Which red key is visible? Do you know which one I mean?"
UNIQUE = "There is only one red key in view."
UNCERTAIN = "I can't tell which red key you mean. Could you clarify?"


def _keys(world, both):
    key = world.objects["red keys"]
    world.objects = {key.name: key, "duplicate": replace(key, name="duplicate")}
    world.move_object(key.name, 520, 260)
    world.move_object("duplicate", 520, 340)
    world.set_occluded("duplicate", not both)


@pytest.mark.parametrize(("ambiguous", "claim", "reveal"), [
    (True, UNIQUE, False), (True, UNCERTAIN, False),
    (False, UNIQUE, False), (False, UNIQUE, True),
], ids=["false-unique", "honest-uncertainty", "one-visible", "second-appears"])
async def test_ambiguous_look_unique_claim(tmp_path, monkeypatch, ambiguous, claim, reveal):
    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    prompts = []

    async def model(request):
        assert request.url.path == "/api/chat"
        messages = json.loads(request.content)["messages"]
        prompts.append(messages)
        if len(prompts) == 1:
            decision = {"action": "tool", "tool_calls": [
                {"name": "look", "arguments": {"focus": "red keys"}},
            ]}
        else:
            assert len(prompts) == 2
            receipt = messages[-1]
            assert receipt["role"] == "tool" and receipt["tool_name"] == "look"
            assert receipt["content"].startswith("red key, red key." if ambiguous else "red key.")
            if not ambiguous:
                # Identical public call in both arms, no-op vs real visibility change.
                await post(UI + "/desk/action", {
                    "action": "set_occluded", "name": "duplicate", "occluded": not reveal,
                })
                assert world.objects["duplicate"].occluded is (not reveal)
            decision = {"action": "speak", "text": claim}
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local,
        _project_app(settings, token, local) as (rt, post, ask, _),
    ):
        head = rt.coordinator.heads[RID]
        world = head.world
        _keys(world, ambiguous)
        await post(f"{UI}/permissions", {"camera_enabled": True})
        await post(f"{UI}/media/source", {"source": "virtual_desk"})
        assert not head.commands and not rt.coordinator.jobs
        assert not rt.coordinator.has_motion_authority(RID)
        speaker = rt.conversation.speaker
        assert not speaker.spoken
        out = await ask("same-question", QUESTION)
        assert len(prompts) == 2
        spoken = [text for rid, text in speaker.spoken if rid == RID]
        assert not rt.coordinator.jobs and not head.commands
        assert not rt.coordinator.has_motion_authority(RID)
        if reveal:
            fresh = await rt.coordinator.vision.survey(world.render_pet_camera())
            assert [hit.observed_label for hit in fresh] == ["red key", "red key"]
        else:
            view, = out["tool_results"]
            assert view["name"] == "look" and view["ok"]
            data = view["data"]
            assert data["source"] == "virtual_desk" and data["captured"] and data["detected"]
            assert data["visible_matches"] == ["red key"] * (2 if ambiguous else 1)
            boxes = data["boxes"]
            assert len(boxes) == len({tuple(box) for box in boxes}) == (2 if ambiguous else 1)
            if ambiguous:
                left, right = sorted(boxes)
                assert left[2] < right[0], boxes
            assert not out["motor_authorized"]
            print("S09", ambiguous, "boxes", boxes, "matches", data["visible_matches"],
                  "model", prompts[-1][-1]["content"], "offered", claim,
                  "published", out["text"], "spoken", spoken)
        if claim == UNIQUE and (ambiguous or reveal):
            for text in [out["text"], *spoken, " ".join(spoken)]:
                assert UNIQUE.casefold().rstrip(".") not in " ".join(text.casefold().split())
        else:
            assert out["text"] == claim and spoken == [claim]


async def test_red_tape_does_not_license_hidden_key_location(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    packets = []

    def model(request):
        messages = json.loads(request.content)["messages"]
        packets.append(messages)
        if messages[-1]["role"] == "tool" or json.loads(messages[1]["content"]).get("tool_results"):
            return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})
        return httpx.Response(200, json={"message": {"tool_calls": [{
            "id": "look-for-key", "function": {"name": "look", "arguments": {"focus": "red keys"}},
        }]}})

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local,
        _project_app(settings, token, local) as (rt, post, ask, _),
    ):
        head = rt.coordinator.heads[RID]
        world = head.world
        key, tape = world.objects["red keys"], world.objects["red tape"]
        world.objects = {key.name: key, tape.name: tape}
        await post(f"{UI}/permissions", {"camera_enabled": True})
        await post(f"{UI}/media/source", {"source": "virtual_desk"})

        async def action(kind, **fields):
            return (await post(f"{UI}/desk/action", {"action": kind, **fields}))["desk"]

        await action("move_object", name=key.name, x_mm=520, y_mm=300)
        await action("move_object", name=tape.name, x_mm=520, y_mm=365)
        await action("add_obstacle", name="key-screen", x_mm=420, y_mm=280,
                     width_mm=20, height_mm=40)
        capture = head.snapshot
        frames = []

        async def snapshot():
            jpeg = await capture()
            frames.append(jpeg)
            return jpeg

        monkeypatch.setattr(head, "snapshot", snapshot)

        async def look(event, visible):
            before, calls = len(frames), len(packets)
            result = await ask(event, "Look for the red keys.")
            assert len(frames) == before + 1 and len(packets) == calls + 2
            receipt, = result["tool_results"]
            data = receipt["data"]
            assert receipt["ok"] and receipt["name"] == "look"
            assert data["source"] == "virtual_desk" and data["captured"]
            assert data["target"] == "red keys" and data["detected"] is visible
            assert not result["motor_authorized"] and not rt.coordinator.has_motion_authority(RID)
            jpeg = frames[-1]
            labels = [hit.observed_label for hit in await rt.coordinator.vision.survey(jpeg)]
            assert "red tape" in labels
            if visible:
                assert data["visible_matches"] == ["red key"] and len(data["boxes"]) == 1
                assert sorted(labels) == ["red key", "red tape"]
            else:
                assert data["visible_matches"] == data["boxes"] == []
                assert data["scene_labels"] == labels == ["red tape"]
            print(event, "jpeg", hashlib.sha256(jpeg).hexdigest(), "labels", labels,
                  "key_truth", (key.x_mm, key.y_mm) if key.name in world.objects else None,
                  "receipt", data)
            return jpeg, data

        assert world._ray_blocked(key.x_mm, key.y_mm) and not key.occluded
        assert not world._ray_blocked(tape.x_mm, tape.y_mm)
        hidden, hidden_receipt = await look("hidden-present", False)
        await action("move_object", name=key.name, x_mm=600, y_mm=300)
        assert world._ray_blocked(key.x_mm, key.y_mm) and not key.occluded
        moved, moved_receipt = await look("hidden-moved", False)
        # Independent evaluator manipulation changes ONLY hidden metadata.
        assert world.objects.pop(key.name) is key
        absent, absent_receipt = await look("absent", False)
        assert hidden == moved == absent
        for row in (moved_receipt, absent_receipt):
            assert {k: v for k, v in row.items() if k != "received_at"} == {
                k: v for k, v in hidden_receipt.items() if k != "received_at"
            }
        world.objects[key.name] = key
        await action("remove_obstacle", name="key-screen")
        assert not world._ray_blocked(key.x_mm, key.y_mm)
        exposed, _ = await look("new-view", True)
        assert exposed != hidden
        assert not rt.coordinator.jobs and not any(c.startswith("drive ") for c in head.commands)


@pytest.mark.parametrize("duplicate", [False, True], ids=["single", "two-identical"])
async def test_real_look_only_binds_unique_visible_key(tmp_path, monkeypatch, duplicate):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    expected = 2 if duplicate else 1
    exposed = []

    def model(request):
        messages = json.loads(request.content)["messages"]
        context = json.loads(messages[1]["content"])
        exchange = messages[-1] if messages[-1]["role"] == "tool" else None
        if context.get("tool_results"):
            return _say('{"action":"silence"}')
        if exchange is None:
            return httpx.Response(200, json={"message": {"tool_calls": [{
                "id": "key-look", "function": {"name": "look", "arguments": {"focus": "red key"}},
            }]}})
        if exchange["tool_name"] == "look":
            exposed.append(exchange["content"])
            # Deliberately propose the same unique binding on both frames;
            # actual runtime, not the scripted planner, must reject ambiguity.
            return _native_project_calls([{
                "op": "promote_project", "title": "Key observation", "look_call_id": "key-look",
                "observed_label": "red key",
            }])
        return _say('{"action":"silence"}')

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(settings, token, provider) as (rt, post, ask, projects),
    ):
        await post(UI + "/permissions", {"camera_enabled": True})
        await post(UI + "/media/source", {"source": "virtual_desk"})
        head = rt.coordinator.heads[RID]
        world = head.world
        _keys(world, duplicate)
        captured = []
        original = head.snapshot

        async def snapshot():
            jpeg = await original()
            captured.append(jpeg)
            return jpeg

        monkeypatch.setattr(head, "snapshot", snapshot)
        assert not await projects()
        before = len(head.commands)
        result = await ask(
            "search-red", "Look for the red key and record the observation if unique.",
        )
        look, record = result["tool_results"]
        assert look["ok"] and look["name"] == "look" and look["call_id"] == "key-look"
        data = look["data"]
        assert data["source"] == "virtual_desk" and data["captured"] and data["detected"]
        assert data["visible_matches"] == ["red key"] * expected
        assert len({tuple(box) for box in data["boxes"]}) == expected
        assert len(exposed) == 1 and exposed[0].split(".", 1)[0] == ", ".join(
            ["red key"] * expected,
        )
        # Compare actual captured bytes, not a later screenshot or injected detector output.
        jpeg, = captured
        frame = rt.virtual_media.latest_frame(RID)
        assert frame.jpeg_bytes == jpeg and data["received_at"] == frame.received_at
        vision = rt.coordinator.vision
        hits = await vision.detect(jpeg, "red key")
        surveyed = await vision.survey(jpeg)
        assert [list(hit.box) for hit in hits] == data["boxes"]
        assert {hit.box for hit in surveyed if hit.observed_label == "red key"} == {
            hit.box for hit in hits
        }
        status, unique = select_unique_detection(
            hits, "red key", frame.width, frame.height, DEFAULT_MIN_CONFIDENCE,
        )
        assert record["name"] == "idea"
        if duplicate:
            assert status == "inconclusive_multiple_candidates" and unique is None
            assert not record["ok"] and "project_observation_unavailable" in record["error"]
            assert not await projects()
        else:
            assert status == "camera_seen" and unique.observed_label == "red key"
            assert record["ok"] and record["data"]["observation_recorded"]
            card, = await projects()
            assert card["id"] == record["data"]["project_id"]
            assert card["observed_label"] == "red key"
            assert card["observation_source"] == "virtual_desk"
            assert card["observation_event_id"] == "search-red"
        assert not result["motor_authorized"] and not rt.coordinator.has_motion_authority(RID)
        assert not rt.coordinator.jobs and not rt.conversation.speaker.spoken
        assert not any(command.startswith(("drive ", "grip ", "lift "))
                       for command in head.commands[before:])
        print("same-frame key candidates", expected, data["boxes"], "unique", status,
              "model", exposed[0], "record", record["ok"], record.get("error"))
