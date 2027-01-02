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


@pytest.mark.parametrize("transition,expected", [
    ("at_deadline", 200), ("awake_expiry", 409), ("continuous_expiry", 409),
    ("same_value_replacement", 409), ("disconnect", 409), ("clipped", 200),
])
def test_readonly_plan_belongs_to_captured_room_conversion(settings, tokens, monkeypatch,
                                                          transition, expected):
    from desk_robot import api_readonly_planner, multimodal
    from desk_robot.multimodal import CameraFrameHub
    from desk_robot.room_station import SENSORS, STATION, RoomStationDecoder

    settings.mode = "hardware"
    settings.room_station_context_enabled = True
    robot = settings.robots[0].id
    hub = CameraFrameHub([robot], room_settings=settings)
    clock = [100., 200.]
    for owner in (api_readonly_planner, multimodal):
        monkeypatch.setattr(owner, "time", SimpleNamespace(monotonic=lambda: clock[0]))
        monkeypatch.setattr(owner, "continuous_monotonic", lambda: clock[1])
    decoder = RoomStationDecoder()

    def admit(seq, at_ms, scd_ms):
        sensors = {name: {"valid": False} for name in SENSORS}
        sensors["scd40"] = {"valid": True, "sample_ms": scd_ms, "co2_ppm": 801,
                            "temp_c": 22, "humidity_pct": 43}
        sensors["bme688"] = {"valid": True, "sample_ms": at_ms, "temp_c": 19,
                             "humidity_pct": 40, "pressure_pa": 100000, "gas_ohms": 32000}
        observation = decoder.accept(json.dumps({
            "v": 1, "station": STATION, "seq": seq, "at_ms": at_ms, "readings": sensors,
        }), now=clock[0], continuous_now=clock[1])
        hub.remember_room(observation, grant_generation=settings.room_station_consent_generation)

    admit(1, 10000, 1625)  # 125 ms until SCD40 expires, not the packet or BME688.
    if transition == "clipped":
        hub.notify(robot, "touch_tap", clock[0])
        hub.remember_tool(robot, "robot_status", "Ready for a new request.", clock[0])
        hub.remember_tool(robot, "sensor_telemetry", "Climate and pressure. " * 5, clock[0])
    prompts = []

    async def reply(history):
        prompt = history[-1]["content"]
        prompts.append(prompt)
        if len(prompts) == 1:
            if transition != "continuous_expiry":
                clock[0] += .125 if transition == "at_deadline" else .25
            clock[1] += .125 if transition in ("awake_expiry", "at_deadline") else .25
            if transition == "same_value_replacement":
                admit(2, 10250, 10250)
            elif transition in ("clipped", "disconnect"):
                hub.invalidate_room()
        # Make the selected tool actually depend on the supplied station cue.
        selected = "801 ppm" in prompt or "raw WROOM accessory read" in prompt
        return json.dumps({"tools": [{"route": "aux-status"}] if selected else []})

    async def noop():
        pass

    runtime = SimpleNamespace(
        multimodal=SimpleNamespace(hub=hub, _turn_epoch={robot: 0}),
        conversation=SimpleNamespace(chat=SimpleNamespace(readonly_tool_plan=reply)),
        start=noop, close=noop,
    )
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings, runtime=runtime), headers=headers) as client:
        def plan():
            return client.post(f"/v1/pet/{robot}/plan-readonly",
                               json={"transcript": "Do your temperature readings agree?"})

        first, retry = plan(), plan()
    if transition == "clipped":
        assert "room USB station" not in prompts[0] and "raw WROOM accessory read" in prompts[0]
    else:
        assert "801 ppm, 22.0 C" in prompts[0] and "BME688 19.0 C" in prompts[0]
    assert first.status_code == expected
    selected = [{"route": "aux-status", "payload": {}}]
    if expected == 409:
        assert "tools" not in first.json()
    else:
        assert first.json()["tools"] == selected
    assert retry.status_code == 200
    assert ("BME688 19.0 C" in prompts[1]) is (transition not in ("disconnect", "clipped"))
    assert ("801 ppm" in prompts[1]) is (transition in ("at_deadline", "same_value_replacement"))
    should_select = "801 ppm" in prompts[1] or transition == "clipped"
    assert retry.json()["tools"] == (selected if should_select else [])
    assert retry.json()["motor_authorized"] is retry.json()["charging_authorized"] is False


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


@pytest.mark.parametrize(("question", "memory", "routes"), [
    pytest.param("Where did you last see the blue bike?", True, ["voice-context"], id="past"),
    pytest.param("Where did you last see the blue bike?", False, [], id="past-memory-off"),
    pytest.param("Where do you see the blue bike right now?", True, ["look"], id="present"),
    pytest.param("Do you remember where you last saw the blue bike?", True,
                 ["voice-context"], id="recall"),
    pytest.param("I remember the blue bike.", True, [], id="statement"),
    pytest.param("Do you remember the blue bike and can you look at the desk?", True,
                 ["voice-context", "look"], id="both"),
])
def test_readonly_plan_separates_last_sighting_from_live_view(
    settings, tokens, question, memory, routes,
):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = memory
    rid = settings.robots[0].id
    requests = []

    async def propose(history):
        requests.append(history)
        return '{"tools":[{"route":"voice-context"},{"route":"look"}]}'

    async def noop():
        pass

    runtime = SimpleNamespace(
        conversation=SimpleNamespace(chat=SimpleNamespace(readonly_tool_plan=propose)),
        multimodal=None, start=noop, close=noop,
    )
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings, runtime=runtime), headers=headers) as client:
        response = client.post(f"/v1/pet/{rid}/plan-readonly", json={"transcript": question})
    assert response.status_code == 200, response.text
    assert len(requests) == 1 and question in requests[0][1]["content"]
    plan = response.json()
    assert plan["motor_authorized"] is plan["charging_authorized"] is False
    assert plan["tools"] == [
        {"route": route, "payload": {"question": question}} for route in routes
    ], plan
