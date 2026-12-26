"""An explicit visual read-only plan belongs to its original camera grant."""

import json
from types import SimpleNamespace

import pytest
from desk_robot.api import create_app
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    "initial,transition,model_route,transcript,expected_status,expected_routes",
    [
        (True, "none", "look", "Please look at my desk", 200, ["look"]),
        (True, "none", "look", "Which items are visible on the desk?", 200, ["look"]),
        (False, "none", "look", "Which items are visible on the desk?", 200, []),
        (True, "revoke_regrant", "look", "Which items are visible on the desk?", 409, None),
        (True, "none", "status", "Which items are visible on the desk?", 200, []),
        (True, "revoke_regrant", "look", "Please look at my desk", 409, None),
        (True, "revoke", "look", "Please look at my desk", 403, None),
        (False, "grant", "look", "Please look at my desk", 409, None),
        (False, "none", "look", "Please look at my desk", 200, []),
        (True, "revoke_regrant", "status", "What is your safety status?", 200, ["status"]),
    ],
)
def test_readonly_look_cannot_survive_camera_grant_change_without_frames(
    settings, tokens, initial, transition, model_route, transcript,
    expected_status, expected_routes,
):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = initial
    robot_id = settings.robots[0].id

    class Model:
        async def reply(self, _history):
            # The real model can finish after consent is revoked; this fake
            # changes the same Settings object during the awaited reply.
            if transition in {"revoke", "revoke_regrant"}:
                settings.voice_vision_tools_enabled = False
            if transition in {"grant", "revoke_regrant"}:
                settings.voice_vision_tools_enabled = True
            return json.dumps({"tools": [{"route": model_route}]})

    async def noop():
        pass

    runtime = SimpleNamespace(
        conversation=SimpleNamespace(chat=Model()),
        multimodal=None,
        start=noop,
        close=noop,
    )
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings, runtime=runtime)) as client:
        response = client.post(
            f"/v1/pet/{robot_id}/plan-readonly",
            headers=headers, json={"transcript": transcript},
        )
    assert response.status_code == expected_status
    if expected_routes is not None:
        assert [item["route"] for item in response.json()["tools"]] == expected_routes
        assert response.json()["motor_authorized"] is False
        assert response.json()["charging_authorized"] is False


@pytest.mark.parametrize(
    "question,expected",
    [
        ("How many days until my exam?", []),
        ("Which day is our meeting?", []),
        ("Which items were visible on the desk?", []),
        ("Which items are not visible on the desk?", []),
        ('"Which items are visible on the desk?" is what the sign said.', []),
        ("Which items are visible in the photo?", []),
        ("Which items are visible on the desk, don't look.", []),
        ("What size battery should I buy?", []),
        ("What shape should my future robot be?", []),
        ("What color is my favorite book cover?", []),
        ("How many keys are on my desk?", ["look"]),
        ("What color is the mug in front of you?", ["look"]),
        ("What color is this?", ["look"]),
        ("Please look at the mug", ["look"]),
    ],
)
def test_readonly_visual_quantifier_requires_scene_referent(
    settings, tokens, question, expected,
):
    """A model cannot turn unrelated number/size questions into a camera call."""
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    robot_id = settings.robots[0].id

    class OvereagerModel:
        async def reply(self, _history):
            return json.dumps({"tools": [{"route": "look"}]})

    async def noop():
        pass

    runtime = SimpleNamespace(
        conversation=SimpleNamespace(chat=OvereagerModel()),
        multimodal=None,
        start=noop,
        close=noop,
    )
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings, runtime=runtime)) as client:
        response = client.post(
            f"/v1/pet/{robot_id}/plan-readonly",
            headers=headers, json={"transcript": question},
        )
    assert response.status_code == 200
    assert [item["route"] for item in response.json()["tools"]] == expected
    assert response.json()["motor_authorized"] is False


@pytest.mark.parametrize(
    "transcript,expected",
    [
        ("I picked up a key yesterday and now the story is done", []),
        ("I watched the film What Happened yesterday", []),
        ("My pickup job was completed yesterday", []),
        ("Is the pickup job done?", ["latest-pickup"]),
        ("Did you pick up that key already?", ["latest-pickup"]),
        ("Did you finish picking up the key?", ["latest-pickup"]),
        ("Have you picked up the key?", ["latest-pickup"]),
        ("What just happened?", ["interaction-context"]),
        ("Did I touch you?", ["interaction-context"]),
        ("Can you tell me what happened?", ["interaction-context"]),
        (
            "Did you pick up the key already and what just happened?",
            ["latest-pickup", "interaction-context"],
        ),
    ],
)
def test_readonly_recent_job_and_interaction_require_human_request(
    settings, tokens, transcript, expected,
):
    """An overeager model cannot open history for an unrelated anecdote."""
    settings.mode = "hardware"
    robot_id = settings.robots[0].id

    class OvereagerModel:
        async def reply(self, _history):
            return json.dumps({"tools": [
                {"route": "latest-pickup"}, {"route": "interaction-context"},
            ]})

    async def noop():
        pass

    runtime = SimpleNamespace(
        conversation=SimpleNamespace(chat=OvereagerModel()),
        multimodal=None, start=noop, close=noop,
    )
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings, runtime=runtime)) as client:
        reply = client.post(
            f"/v1/pet/{robot_id}/plan-readonly",
            headers=headers, json={"transcript": transcript},
        )
    assert reply.status_code == 200
    assert [item["route"] for item in reply.json()["tools"]] == expected
    assert reply.json()["motor_authorized"] is False


@pytest.mark.parametrize("frames,changed,fault", [
    (1, False, False), (2, False, False), (3, False, False),
    (3, True, False), (3, False, True),
])
def test_readonly_handling_context_survives_speech_frames(
    fleet, tokens, monkeypatch, frames, changed, fault,
):
    from io import BytesIO

    from desk_robot import api_readonly_context, api_readonly_planner, attention, config, multimodal
    from PIL import Image

    # Grant predates the whole replay. Use the same clock for both API snapshots.
    now = 100.0
    for module in (config, api_readonly_context, api_readonly_planner, attention, multimodal):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now))
    for module in (attention, multimodal):
        monkeypatch.setattr(module, "continuous_monotonic", lambda: now)
    fleet.mode = "hardware"
    fleet.voice_vision_tools_enabled = True
    now += 10
    robot, peer = (r.id for r in fleet.robots[:2])
    hub = multimodal.CameraFrameHub([robot, peer])
    question = "Did I put you down?"
    calls = []

    async def capture(history):
        calls.append(history)
        return '{"tools":[]}'

    async def noop():
        pass

    def frame(moved):
        im = Image.new("L", (64, 48), 32)
        if moved:
            im.paste(220, (0, 0, 24, 24))
        stream = BytesIO()
        im.save(stream, "JPEG")
        return stream.getvalue()

    for rid in (robot, peer):
        if rid == robot:
            hub.notify(rid, "handling_tilt", now - 5.5)
            hub.notify(rid, "stable_putdown", now - 5)
        hub.remember_spoken(rid, "Hi!", now - 4.7)
        hub.notify(rid, "nearby_object", now - 4.4)
        if fault:
            hub.notify(rid, "safety_fault", now - 4.15, detail="floor_out_of_range_ch2")
        else:
            hub.notify(rid, "touch_tap", now - 4.15)
        hub.notify(rid, "human_voice", now - 3.7)
        hub.notify(rid, "touch_tap", now - 3.3)
        hub.notify(rid, "touch_tap", now - 2.55)
        for age in (2.51, 1.51, 0.51)[:frames]:
            hub.offer(rid, frame(changed and age == 0.51), now - age, source="speech")
        hub.speech_ended(rid, now - 0.47)
        assert hub.remember_heard(rid, "turn", question, now - 0.4)

    runtime = SimpleNamespace(
        conversation=SimpleNamespace(chat=SimpleNamespace(readonly_tool_plan=capture)),
        multimodal=SimpleNamespace(hub=hub), coordinator=SimpleNamespace(),
        attention=attention.AttentionLedger([robot, peer]), start=noop, close=noop,
    )
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(fleet, runtime=runtime), headers=headers) as client:
        for rid in (robot, peer):
            response = client.post(
                f"/v1/pet/{rid}/plan-readonly", json={"transcript": question},
            )
            assert response.status_code == 200
            assert response.json()["motor_authorized"] is False
        context = calls[0][-1]["content"].split("untrusted data): ")[-1]
        if fault:
            assert context.startswith("WROOM reported latched safety fault")
            return
        assert calls[0] != calls[1]
        assert question in context and "touch_tap" in context
        assert "handling_tilt" not in calls[1][-1]["content"]
        assert "handling_tilt" in context
        assert "stable_putdown (context only, no motor rearm)" in context
        assert "stable_putdown" not in calls[1][-1]["content"]

        # The attention-backed endpoint has one fewer hub slot than the planner.
        runtime.attention.begin_topic(robot, "Desk", now - 6)
        path = f"/v1/pet/{robot}/interaction-context"
        payload = client.get(path).json()
        rows = payload["current_interaction_timeline"]
        assert len(rows) <= 10 and rows[-1]["channel"] == "mac_attention"
        assert {"handling_tilt", "stable_putdown"} <= {row["kind"] for row in rows}
        latest = next(row for row in reversed(rows) if row["channel"] == "camera")
        assert latest["source_at"] == hub.frames[robot][-1].received_at
        assert (latest["motion_fraction"] > 0) == changed
        assert "stable_putdown (context only, no motor rearm)" in payload["model_context"]
        assert payload["motor_authorized"] is False
        assert payload["raw_media_included"] is False
        fleet.voice_vision_tools_enabled = False
        rows = client.get(path).json()["current_interaction_timeline"]
        assert all(row["channel"] not in {"camera", "human_transcript"} for row in rows)
        assert "stable_putdown" in {row["kind"] for row in rows}
        now += 61
        rows = client.get(path).json()["current_interaction_timeline"]
        assert not {"handling_tilt", "stable_putdown"} & {row["kind"] for row in rows}


def test_readonly_planner_expires_room_evidence_across_suspend(monkeypatch):
    """#414: _revalidate_context enforces dual-clock room TTL across host sleep."""
    import desk_robot.api_readonly_planner as planner
    from fastapi import HTTPException

    settings = SimpleNamespace(
        room_station_context_enabled=True,
        room_station_consent_generation=3,
    )
    snapshot = planner._PlanContext(
        visual=None,
        turn_at_request=None,
        camera_context_used=False,
        camera_consent_generation=0,
        camera_granted_at_request=False,
        room_context_used=True,
        room_consent_generation=3,
        memory_granted_at_request=False,
        memory_consent_generation=0,
        context="",
        room_received_at=100.0,
        room_received_continuous_at=200.0,
        room_connection_epoch=None,
    )
    app = SimpleNamespace(state=SimpleNamespace(runtime=SimpleNamespace(multimodal=None)))
    monkeypatch.setattr(planner.time, "monotonic", lambda: 101.0)
    monkeypatch.setattr(planner, "continuous_monotonic", lambda: 212.0)
    planner._revalidate_context(app, settings, "robot-01", snapshot)
    monkeypatch.setattr(planner, "continuous_monotonic", lambda: 212.1)
    with pytest.raises(HTTPException) as exc:
        planner._revalidate_context(app, settings, "robot-01", snapshot)
    assert exc.value.status_code == 409


@pytest.mark.parametrize("first_gap", [3.0, 4.0, -0.25])
def test_readonly_planner_rejects_late_or_invalid_model_clocks_then_accepts_fresh_retry(
    settings, tokens, monkeypatch, first_gap,
):
    from desk_robot import api_readonly_planner as planner

    settings.mode = "hardware"
    rid = settings.robots[0].id
    awake, continuous = 100.0, 500.0
    replies = 0

    async def reply(_history):
        nonlocal awake, continuous, replies
        replies += 1
        awake += 0.125
        continuous += first_gap if replies == 1 else 2.9375
        return '{"tools":[{"route":"status"}]}'

    async def noop():
        pass

    runtime = SimpleNamespace(
        conversation=SimpleNamespace(chat=SimpleNamespace(readonly_tool_plan=reply)),
        multimodal=None, start=noop, close=noop,
    )
    monkeypatch.setattr(planner, "time", SimpleNamespace(monotonic=lambda: awake))
    monkeypatch.setattr(planner, "continuous_monotonic", lambda: continuous)
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    payload = {"transcript": "What is your safety status?"}
    with TestClient(create_app(settings, runtime=runtime), headers=headers) as client:
        late = client.post(f"/v1/pet/{rid}/plan-readonly", json=payload)
        fresh = client.post(f"/v1/pet/{rid}/plan-readonly", json=payload)
    if late.status_code == 409:
        assert late.json() == {"error": "Existing Mac language model unavailable"}
    else:
        assert late.status_code == 200 and late.json()["tools"] == []
        assert late.json()["motor_authorized"] is False
    assert fresh.status_code == 200 and replies == 2
    assert fresh.json()["tools"] == [{"route": "status", "payload": {}}]
    assert fresh.json()["motor_authorized"] is fresh.json()["charging_authorized"] is False
