"""Executable boundary tests for shared read-only telemetry validators."""

import json
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import Literal, get_args, get_origin, get_type_hints

import pytest
from desk_robot.sensor_event_contract import (
    TRIGGERS,
    ProactiveToolData,
    ProactiveToolReceipt,
    fuel_sample_is_fresh,
    has_fresh_floor_loss,
    is_finite_number,
    is_int_in_range,
    is_uint,
)


class IntSubclass(int):
    pass


class FloatSubclass(float):
    pass


@pytest.mark.parametrize(
    "value",
    [True, False, None, "1", Decimal("1"), IntSubclass(1), FloatSubclass(1),
     float("nan"), float("inf"), -float("inf"), 10**400, -(10**400)],
)
def test_finite_number_rejects_invalid_wire_values(value):
    assert is_finite_number(value) is False


@pytest.mark.parametrize("value", [0, -1, 1, -0.0, 0.25, -0.25, sys.float_info.max])
def test_finite_number_accepts_native_finite_values(value):
    assert is_finite_number(value) is True


@pytest.mark.parametrize(
    "value",
    [True, False, None, "1", 0.0, 1.0, Decimal("1"), IntSubclass(1),
     float("nan"), float("inf"), -float("inf"), 10**400, -(10**400)],
)
def test_integer_validators_reject_invalid_wire_values(value):
    assert is_int_in_range(value, -2, 2) is False
    assert is_uint(value, 2) is False


@pytest.mark.parametrize("value", [-3, -2, -1, 0, 1, 2, 3])
def test_signed_and_unsigned_inclusive_bounds(value):
    assert is_int_in_range(value, -2, 2) is (-2 <= value <= 2)
    assert is_uint(value, 2) is (0 <= value <= 2)


def test_zero_width_integer_ranges():
    assert is_int_in_range(-1, -1, -1) is True
    assert is_int_in_range(0, -1, -1) is False
    assert is_uint(0, 0) is True
    assert is_uint(1, 0) is False
    assert is_uint(0, -1) is False


@pytest.mark.parametrize(
    "ranges, expected",
    [({"mm": [40, 40, 40, 40, 40]}, False),
     ({"mm": [40, 40, 40, 40, 40], "valid_mask": 0}, False),


     ({"mm": [500, 500, 500, 500, 40], "valid_mask": 0}, False),
     ({"mm": [500, 40, 40, 40, 40], "valid_mask": 1}, False),
     ({"mm": [40, 40, 500, 500, 40], "valid_mask": 3}, False),
     ({"mm": [121, 121, 40, 40, 40], "valid_mask": 3}, True),
     ({"mm": [121, 121, 40, 40, 40], "valid_mask": 31}, True),
     ({"mm": [120, 121, 40, 40, 40], "valid_mask": 31}, False),
     ({"mm": [121, 121, 40, 40, 40], "valid_mask": True}, False),
     ({"mm": [121, 121, 40, 40, 40], "valid_mask": -1}, False),
     ({"mm": [121, 121, 40, 40, 40], "valid_mask": 32}, False),
     ({"mm": [121, 121, False, 40, 40], "valid_mask": 31}, False),
     ({"mm": [121, 121, 40, 40], "valid_mask": 31}, False)],
)
def test_floor_loss_requires_explicit_valid_range_wire_fields(ranges, expected):
    ranges = {**ranges, "age_ms": [0] * 5}
    imu = {"valid": True, "acc": [0, 0, 12000], "age_ms": 0}
    assert has_fresh_floor_loss(ranges, imu) is expected


@pytest.mark.parametrize("acc", [[0, 0], [0, False, 12000], [0, 0, 32768]])
def test_floor_loss_rejects_malformed_acceleration(acc):
    ranges = {"mm": [121, 121, 40, 40, 40], "valid_mask": 31, "age_ms": [0] * 5}
    assert not has_fresh_floor_loss(ranges, {"valid": True, "acc": acc, "age_ms": 0})


def _wire_object(body: str, command: str) -> dict:
    """Inspect the actual C++ JSON format, not a duplicated status fixture."""
    branch = body.split(f"}} else if ({command}) {{", 1)[1]
    match = re.search(
        r'format_reply\(\s*reply,\s*capacity,\s*((?:"(?:\\.|[^"\\])*"\s*)+),',
        branch,
    )
    assert match is not None, f"Missing {command} JSON formatter"
    template = "".join(json.loads(part) for part in re.findall(
        r'"(?:\\.|[^"\\])*"', match.group(1),
    ))
    # Only inspect shape and literal types, not the C++ argument values.
    template = template.replace('"%s"', '"wire-string"')
    return json.loads(re.sub(r"%(?:lu|u|d|s)",
                             lambda m: "false" if m[0] == "%s" else "0", template))


@pytest.fixture
def body_wire_objects():
    body = (Path(__file__).resolve().parents[2]
            / "code/firmware/body/lib/BodyControl/BodyControl.cpp").read_text()
    return {command: _wire_object(body, command) for command in ("status", "aux")}


def _wire_fields(wire: dict, section: str, fields: str, expected_type: type) -> None:
    for field in fields.split():
        assert field in wire[section], f"Missing {section}.{field}"
        assert type(wire[section][field]) is expected_type, f"Wrong type: {section}.{field}"


def test_sensor_event_registry_has_explicit_wire_sources(body_wire_objects):
    # Event labels are Mac classifications, not strings sent by the WROOM.
    # Human voice and external sound events are owned by Mac audio, not body telemetry.
    from desk_robot.sensor_event_contract import SOUND_EVENT_KINDS

    sources = {
        "touch": "status.touch", "touch_tap": "status.touch",
        "touch_double": "status.touch", "touch_hold": "status.touch",
        "petting_zone": "status.extras", "magnet": "status.extras",
        "pir": "status.extras", "bumper": "status.extras",
        "handling_tilt": "status.imu", "handling_shake": "status.imu",
        "side_object": "status.side_ranges", "safety_fault": "status.safety",
        "stable_putdown": "status.safety", "squeeze": "aux.force",
        "hand_wave": "aux.proximity", "nearby_object": "aux.proximity",
        "nose_twist": "aux.angles", "battery_low": "aux.power",
        "paw_contact": "aux.pulse", "ambient_shift": "aux.climate",
        "nfc_tag": "aux.nfc",
    }
    assert set(sources) == TRIGGERS - {"human_voice"} - SOUND_EVENT_KINDS
    for source in sources.values():
        command, section = source.split(".")
        assert isinstance(body_wire_objects[command][section], dict)
    # Ambient shift may also be produced by the pressure probe.
    assert isinstance(body_wire_objects["aux"]["bmp280"], dict)


@pytest.mark.parametrize(("command", "section", "fields", "expected_type"), [
    ("status", "touch", "active", bool),
    ("status", "touch", "count tap_count double_count hold_count", int),
    ("status", "extras", "mask bumps reed_count pir_count cap cap_events", int),
    ("status", "extras", "bumper reed pir cap_ok", bool),
    ("status", "imu", "family gyro_id age_ms sample_ms boot_id low_g_seq", int),
    ("status", "imu", "valid low_g_valid low_g_irq", bool),
    ("status", "imu", "acc gyro", list),
    ("status", "motor", "m0 m1", int),
    ("status", "side_ranges", "present_mask valid_mask boot_id", int),
    ("status", "side_ranges", "mm age_ms sample_ms", list),
    ("status", "ranges", "present_mask valid_mask", int),
    ("status", "ranges", "mm age_ms", list),
    ("status", "safety", "required ready", bool),
    ("status", "safety", "fault", str),
    ("status", "safety", "sensor", int),
    ("aux", "force", "belly_seq belly_age_ms boot_id", int),
    ("aux", "force", "belly_valid valid", bool),
    ("aux", "force", "adc", list),
    ("aux", "proximity", "raw gesture gesture_events boot_id", int),
    ("aux", "proximity", "valid saturated physically_qualified", bool),
    ("aux", "angles", "raw magnet seq age_ms", list),
    ("aux", "angles", "present_mask valid_mask boot_id", int),
    ("aux", "power", "cell_mv soc_centi fuel_seq fuel_age_ms", int),
    ("aux", "power", "fuel_valid", bool),
    ("aux", "pulse", "present valid", bool),
    ("aux", "pulse", "part_id ir seq age_ms", int),
    ("aux", "climate", "temp_centi rh_centi seq age_ms", int),
    ("aux", "climate", "valid", bool),
    ("aux", "bmp280", "chip_id temp_centi pressure_pa seq age_ms", int),
    ("aux", "bmp280", "present valid physically_verified", bool),
    ("aux", "nfc", "v", bool),
    ("aux", "nfc", "t e s", int),
    ("aux", "dock", "present valid left_seated right_seated input_good "
     "charge_indicated charging_verified", bool),
    ("aux", "dock", "seq age_ms", int),
])
def test_sensor_wire_fields_keep_consumer_types(
    body_wire_objects, command, section, fields, expected_type,
):
    _wire_fields(body_wire_objects[command], section, fields, expected_type)


def test_sensor_wire_shapes_and_protocol(body_wire_objects):
    status, aux = body_wire_objects["status"], body_wire_objects["aux"]
    assert status["protocol"] == 2  # Same version exercised by negotiation tests.
    assert type(status["armed"]) is bool
    assert type(status["watchdog_ms"]) is type(status["drive_ms"]) is int
    assert type(status["backend"]) is str
    for section, fields, count in (
        (status["ranges"], "mm age_ms", 5),
        (status["side_ranges"], "mm age_ms sample_ms", 3),
        (status["imu"], "acc gyro", 3),
        (aux["angles"], "raw magnet seq age_ms", 3),
        (aux["force"], "adc", 2),
    ):
        for field in fields.split():
            assert len(section[field]) == count
            assert all(type(value) is int for value in section[field])
    assert status["side_ranges"]["motion_certified"] is False
    assert aux["bmp280"]["physically_verified"] is False
    assert aux["proximity"]["physically_qualified"] is False
    assert aux["dock"]["charging_verified"] is False


def test_proactive_receipt_is_a_projection_not_a_second_wire_schema(body_wire_objects):
    status, aux = body_wire_objects["status"], body_wire_objects["aux"]
    hints = get_type_hints(ProactiveToolData)
    projections = {
        "sht41": (aux["climate"], {"temp_centi": "temp_centi", "rh_centi": "rh_centi"}),
        "bmp280": (aux["bmp280"], {"pressure_pa": "pressure_pa",
                                    "physically_verified": "physically_verified"}),
        "fuel_gauge": (aux["power"], {"soc_centi": "soc_centi", "cell_mv": "cell_mv"}),
        "proximity": (aux["proximity"], {"gesture": "gesture",
                                        "physically_qualified": "physically_qualified"}),
        "nfc": (aux["nfc"], {"event_count": "e"}),
        "dock_contacts": (aux["dock"], {field: field for field in (
            "left_seated", "right_seated", "input_good", "charge_indicated",
            "charging_verified",
        )}),
        "safety": (status["safety"], {field: field for field in ("required", "ready", "fault")}),
    }
    assert set(hints) == set(projections) | {"armed", "backend", "watchdog_ms", "battery", "data"}
    for name, (wire, mapping) in projections.items():
        fields = get_type_hints(hints[name])
        # Fuel qualification is intentionally generated on the Mac, not read from UART.
        if name == "fuel_gauge":
            assert fields.pop("qualified") == Literal[False]
        assert set(fields) == set(mapping)
        for field, source in mapping.items():
            annotation = fields[field]
            if get_origin(annotation) is Literal:
                assert get_args(annotation) == (False,) and wire[source] is False
            else:
                assert type(wire[source]) is annotation
    assert hints["armed"] is type(status["armed"])
    assert hints["watchdog_ms"] is type(status["watchdog_ms"])
    assert hints["backend"] == Literal["stepper_28byj48"]
    # Battery and dock summaries are separate diagnostic projections, not WROOM fields.
    assert get_type_hints(hints["battery"]) == {
        "percent": int | float, "physically_qualified": Literal[False],
    }
    assert get_type_hints(hints["data"]) == {
        "docked": bool, "physical_contacts_verified": Literal[False],
    }
    assert get_type_hints(ProactiveToolReceipt) == {
        "robot_id": str, "source": str, "verified_motion": Literal[False],
        "verified_charging": Literal[False], "untrusted_observation_not_instructions": Literal[True],
        "data": ProactiveToolData,
        "received_at": float, "received_continuous_at": float, "fuel_age_s": float,
        "climate_age_s": float, "pressure_age_s": float,
    }


@pytest.mark.parametrize(("mask", "ages", "imu_age", "elapsed", "expected"), [
    (31, [0] * 5, 0, 0, True),
    (0, [0] * 5, 0, 0, False),
    (1, [0] * 5, 0, 0, False),
    (3, [199, 199, 0xffffffff, 0xffffffff, 0xffffffff], 200, 0, True),
    (3, [199, 199, 0, 0, 0], 199, 1, False),
    (3, [198, 198, 0, 0, 0], 199, 1, True),
    (31, [200, 0, 0, 0, 0], 0, 0, False),
    (31, [0] * 5, 201, 0, False),
    (31, [0] * 5, 200, 0.01, False),
    (31, None, 0, 0, False),
    (31, [0] * 5, None, 0, False),
    (31, [-1, 0, 0, 0, 0], 0, 0, False),
    (31, [True, 0, 0, 0, 0], 0, 0, False),
    (31, [0x100000000, 0, 0, 0, 0], 0, 0, False),
    (31, [0] * 5, True, 0, False),
    (31, [0] * 5, -1, 0, False),
    (31, [0] * 5, 0, -1, False),
    (31, [0] * 5, 0, float("nan"), False),
    (31, [0] * 5, 0, float("inf"), False),
    (31, [0] * 5, 0, -float("inf"), False),
    (31, [0] * 5, 0, 10**400, False),
    (31, [0] * 5, 0, True, False),
])
def test_lift_fresh_valid_evidence(mask, ages, imu_age, elapsed, expected):
    ranges = {"mm": [121, 121, 40, 40, 40], "valid_mask": mask, "age_ms": ages}
    imu = {"valid": True, "acc": [0, 0, 12000], "age_ms": imu_age}
    assert has_fresh_floor_loss(ranges, imu, request_elapsed_ms=elapsed) is expected


@pytest.mark.parametrize(("age", "elapsed", "expected"), [
    (499, 0, True), (499, 1, False), (0, 500, False), (0, 499.9, True),
    (True, 0, False), (0, True, False), (-1, 0, False), (0, -1, False),
    (0, float("nan"), False), (0, float("inf"), False), (0, 10**400, False),
])
def test_fuel_age_boundary(age, elapsed, expected):
    assert fuel_sample_is_fresh(age, elapsed) is expected


def test_sound_event_kinds_are_passive_physical_triggers():
    from desk_robot.brain_context import compose_brain_context
    from desk_robot.sensor_event_contract import (
        DIRECT_INTERACTION_KINDS,
        PHYSICAL_INITIATIVE_KINDS,
        SOUND_EVENT_KINDS,
        is_independent_nonvisual_observation,
    )

    assert SOUND_EVENT_KINDS == frozenset({"sound_clap", "whistle"})
    assert SOUND_EVENT_KINDS <= PHYSICAL_INITIATIVE_KINDS <= TRIGGERS
    assert SOUND_EVENT_KINDS.isdisjoint(DIRECT_INTERACTION_KINDS)

    for kind in SOUND_EVENT_KINDS:
        camera = {"channel": "camera", "kind": "sensor", "trigger_kind": kind}
        text = compose_brain_context([], [], [camera]).interaction
        assert f"external sound report: {kind}" in text.lower() and "sensor edge" not in text
    for channel, kind in (("sensor", "touch_tap"), ("sensor", None), ("camera", "whistle")):
        assert not is_independent_nonvisual_observation({
            "channel": channel, "kind": kind, "source": "external_sound_report",
        })


@pytest.mark.parametrize("kind", ["sound_clap", "whistle"])
@pytest.mark.parametrize("ready", [False, True])
async def test_external_sound_provenance_reaches_passive_context(
    fleet, tokens, monkeypatch, kind, ready,
):
    import asyncio
    import time

    import httpx
    from desk_robot.api import create_app
    from desk_robot.conversation_consent import GroupContextConsent
    from desk_robot.multimodal import MultimodalOrchestrator
    from desk_robot.pet import SceneChange
    from desk_robot.proactive_brain import BrainDecision
    from desk_robot.simulator import SimulatedScene

    prompts = []

    async def decide(context, available_tools, *, turn_generation=0):
        prompts.append(context)
        return BrainDecision(action="silence", turn_generation=turn_generation)

    app = create_app(fleet)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        runtime = app.state.runtime
        pet = runtime.pet
        robot, peer = [r.id for r in fleet.robots[:2]]
        # Exercise camera-off policy with the simulation runtime and no physical heads.
        settings = fleet.model_copy(update={
            "mode": "hardware", "voice_vision_tools_enabled": False,
            "voice_memory_tools_enabled": ready,
        })
        pet.settings = runtime.conversation.settings = settings
        runtime.multimodal = MultimodalOrchestrator(settings, {}, SimulatedScene(), asyncio.Lock())
        pet.multimodal = runtime.conversation.multimodal = runtime.multimodal
        hub = pet.multimodal.hub
        pet.set_voice_monitor_ready(ready)
        state = pet.states[robot]
        state.enabled, state.last_safety_fault = True, "cliff_detected"
        pet.attention.begin_topic(robot, "Violin", time.monotonic())
        runtime.conversation.chat.decide = decide
        status_path = f"/v1/pet/{robot}"
        operator = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
        before = await client.get(status_path, headers=operator)
        assert before.status_code == 200
        response = await client.post(
            f"/v1/pet/{robot}/sound-event",
            headers={"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"},
            json={"kind": kind, "description": "Desk report"},
        )
        assert response.status_code == 200 and response.json()["admitted"] is ready
        after = await client.get(status_path, headers=operator)
        assert after.status_code == 200
        counts = after.json()
        assert counts["observation_events"] == before.json()["observation_events"] + 1
        assert "camera_change_events" not in counts
        assert not hub.frames[robot]
        if pet._speech_task:
            await asyncio.wait_for(pet._speech_task, timeout=2)
        assert state.last_safety_fault == "cliff_detected"
        assert not runtime.conversation.speaker.spoken
        assert hub.latest_direct_interaction[robot] is None
        now = time.monotonic()
        assert hub.recent_events(robot, now)[0]["source"] == "external_sound_report"
        event, = hub.interaction_timeline(robot, now)
        assert event["kind"] == kind and event["source"] == "external_sound_report"
        assert event["channel"] == "sensor" and event["physical_action_verified"] is False
        assert not hub.interaction_timeline(peer, now) and not pet.attention.timeline(peer, now)
        assert not hub.interaction_timeline(robot, now + 9)
        consent = GroupContextConsent.capture(settings, has_multimodal=True)
        group, = runtime.conversation._group_media_timeline(robot, 10, consent)
        assert group["source"] == "external_sound_report" and consent.camera_generation is None
        change = SceneChange(kind, "Desk report", 1)
        context = (await pet._load_proactive_context(robot, change))[1]
        label = f"external sound report: {kind}"
        assert context.interaction.lower().count(label) == 2  # attention and hub
        assert "WROOM" not in context.interaction and "Physical sensor edge" not in context.interaction
        assert len(prompts) == int(ready)
        if ready:
            evidence = prompts[0]
            assert evidence["event"]["source_category"] == "external_sound_report"
            assert "External sound report: Desk report" in evidence["historical_context"]
        else:
            assert not context.recent

        pet._notify_sensor(robot, "safety_fault", detail="cliff_detected")
        text = pet.attention.timeline(robot, time.monotonic())[0]["content"]
        assert "WROOM safety_fault edge" in text and f"also {label}" in text.lower()
        pet._notify_sensor(robot, "touch_tap")
        hub.notify(robot, "human_voice", time.monotonic())
        now = time.monotonic()
        assert [(i["kind"], i["source"]) for i in hub.interaction_timeline(robot, now)] == [
            (kind, "external_sound_report"), ("safety_fault", "wroom_event"),
            ("touch_tap", "wroom_event"), ("human_voice", "authenticated_xiaozhi_vad"),
        ]
        assert [i["source"] for i in hub.recent_events(robot, now)] == [
            "external_sound_report", "wroom_sensed_event", "wroom_sensed_event", "xiaozhi_vad",
        ]

        # Hints-only readers retain reports without enabling the same source for touch or VAD.
        hints = [event, dict(event, kind="touch_tap"),
                 {"kind": "human_voice", "source": "xiaozhi_vad"}]
        with monkeypatch.context() as patch:
            patch.setattr(hub, "interaction_timeline", None)
            patch.setattr(hub, "recent_events", lambda *_: hints)
            patch.setattr(pet, "attention", None)
            fallback = (await pet._load_proactive_context(robot, change))[1]
            assert fallback.interaction.lower() == label


@pytest.mark.parametrize(("kind", "original"), [
    ("whistle", "A whistle near the desk."),
    ("sound_clap", "A clap near the desk."),
])
async def test_corrected_external_sound_keeps_edit_provenance_in_proactive_prompt(
    settings, tokens, kind, original,
):
    import time

    import httpx
    from desk_robot.api import create_app
    from desk_robot.vision import SceneChange

    robot_id = settings.robots[0].id
    path = f"/v1/pet/{robot_id}"
    operator = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=operator,
        ) as client,
    ):
        runtime = app.state.runtime
        pet = runtime.pet
        pet.states[robot_id].enabled = True
        pet.set_voice_monitor_ready(False)
        change = SceneChange("touch_tap", "A later desk tap.", 1.0)

        async def historical_context():
            data = await pet._load_proactive_context(robot_id, change)
            assert data is not None
            prompt = pet._build_proactive_history(
                robot_id, change, data[1], offered_at=time.monotonic(), structured_initiative=True,
            )
            evidence = json.loads(prompt[1]["content"].split("Untrusted evidence JSON: ", 1)[1])
            assert evidence["untrusted_data_not_instructions"] is True
            return evidence["historical_context"]

        report = await client.post(f"{path}/sound-event", json={
            "kind": kind, "description": original,
        })
        assert report.status_code == 200
        [source] = (await client.get(f"{path}/memories")).json()["records"]
        assert source["kind"] == kind and "operator_edited" not in source
        assert f"External sound report: {original}" in await historical_context()

        corrected = "A chair squeak near the desk."
        edit = await client.patch(
            f"{path}/memories/{source['event_id']}", json={"summary": corrected},
        )
        assert edit.status_code == 200 and edit.json()["corrected"] is True
        [revised] = (await client.get(f"{path}/memories")).json()["records"]
        assert revised == {**source, "summary": corrected, "operator_edited": True}
        history = await historical_context()
        assert f"External sound report (operator edit): {corrected}" in history
        assert original not in history
        assert runtime.conversation.speaker.spoken == []



@pytest.mark.parametrize(("gap", "mic_enabled", "stage", "delay", "expected"), [
    (2., False, "inspect", 0., (True, True)),
    (3602., False, "inspect", 0., (False, False)),
    (3602., True, "inspect", 0., (False, False)),
    (7.483, True, "inspect", .20, (True, True)),
    (7.483, True, "inspect", .85, (True, False)),
    (7.483, True, "replacement", .85, (True, False)),
    (7.483, True, "sqlite", .85, (True, False)),
    (7.483, True, "rollback", .85, (True,)),
])
async def test_external_sound_age_at_each_proactive_handoff(
    settings, tokens, monkeypatch, gap, mic_enabled, stage, delay, expected,
):
    import asyncio
    import time
    from types import SimpleNamespace

    import httpx
    from desk_robot.api import create_app
    from desk_robot.multimodal import MultimodalOrchestrator
    from desk_robot.proactive_brain import BrainDecision, ToolCall
    from desk_robot.simulator import SimulatedScene

    prompts = []

    async def decide(context, available_tools, *, turn_generation=0):
        prompts.append(context)
        if context["event"]["kind"] == "sound_clap" and not context.get("tool_results"):
            assert "inspect" in available_tools
            return BrainDecision(action="tool", turn_generation=turn_generation, tool_calls=(
                ToolCall("clap-status", "inspect", {"target": "status"}, turn_generation),
            ))
        return BrainDecision(action="silence", turn_generation=turn_generation)

    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        runtime = app.state.runtime
        pet = runtime.pet
        hardware_policy = settings.model_copy(update={
            "mode": "hardware", "voice_vision_tools_enabled": False,
            "voice_memory_tools_enabled": False, "mic_enabled": mic_enabled,
        })
        pet.settings = runtime.conversation.settings = hardware_policy
        runtime.multimodal = MultimodalOrchestrator(
            hardware_policy, {}, SimulatedScene(), asyncio.Lock(),
        )
        pet.multimodal = runtime.conversation.multimodal = runtime.multimodal
        runtime.conversation.chat.decide = decide
        robot = settings.robots[0].id
        pet.states[robot].enabled = True
        pet.set_voice_monitor_ready(True)
        awake_at = time.monotonic()
        continuous_at = awake_at + 1000
        clock = SimpleNamespace(
            monotonic=lambda: awake_at, time=time.time, localtime=time.localtime,
        )
        for module in ("api", "pet", "pet_brain", "multimodal", "sleep_clock", "attention"):
            monkeypatch.setattr(f"desk_robot.{module}.time", clock)
        for module in ("pet", "pet_brain", "multimodal", "sleep_clock", "attention"):
            monkeypatch.setattr(
                f"desk_robot.{module}.continuous_monotonic", lambda: continuous_at,
            )

        async def report(kind):
            response = await client.post(
                f"/v1/pet/{robot}/sound-event",
                headers={"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"},
                json={"kind": kind},
            )
            assert response.status_code == 200 and response.json()["admitted"]
            if pet._speech_task is not None:
                await asyncio.wait_for(pet._speech_task, timeout=2)

        await report("whistle")
        awake_at += min(gap, 7.483)
        continuous_at += gap
        pet._notify_sensor(robot, "touch_tap", received_at=awake_at,
                           received_continuous_at=continuous_at)

        def advance():
            nonlocal awake_at, continuous_at
            awake_at += delay
            continuous_at += -.01 if stage == "rollback" else delay

        if stage == "sqlite":
            list_projects = runtime.memory.list_projects

            def delayed_projects(*args, **kwargs):
                result = list_projects(*args, **kwargs)
                if len(prompts) == 2:
                    advance()
                return result

            monkeypatch.setattr(runtime.memory, "list_projects", delayed_projects)
        else:
            head = runtime.coordinator.heads[robot]
            read_status = head.status

            async def delayed_status():
                if len(prompts) == 2:
                    advance()
                    if stage == "replacement":
                        runtime.multimodal.sensor_event(
                            robot, "whistle", awake_at, received_continuous_at=continuous_at,
                        )
                return await read_status()

            monkeypatch.setattr(head, "status", delayed_status)

        await report("sound_clap")
        assert prompts[0]["event"]["kind"] == "whistle"
        assert len(prompts) == 1 + len(expected)
        for index, (prompt, whistle_current) in enumerate(zip(prompts[1:], expected, strict=True)):
            assert prompt["event"]["kind"] == "sound_clap"
            assert prompt["event"]["source_category"] == "external_sound_report"
            cues = prompt["interaction_cues"].split("; ")
            assert "External sound report: sound_clap" in cues
            assert "Physical sensor edge: touch_tap" in cues
            assert ("External sound report: whistle" in cues) is whistle_current
            if index:
                assert prompt["tool_results"][0]["status"] == "observed"
            if mic_enabled:
                ages = {item["kind"]: item["age_ms"] for item in prompt["recent_sensor_events"]}
                assert "sound_clap" in ages
                if index and stage == "replacement":
                    assert ages["whistle"] == 0  # Live sensor list, not the original ranked cue.
                else:
                    assert ("whistle" in ages) is whistle_current
                if not index and whistle_current:
                    assert ages["whistle"] == round(1000 * gap)
        assert not runtime.conversation.speaker.spoken


@pytest.mark.parametrize(('now', 'continuous', 'expected'), [
    (20.0, 100.437499, {'fuel_gauge', 'sht41', 'dock_contacts'}),
    (20.0, 100.4375, {'sht41', 'dock_contacts'}),
    (20.0, 100.937499, {'sht41', 'dock_contacts'}),
    (20.0, 100.9375, {'dock_contacts'}),
    (20.4375, 100.0, {'sht41', 'dock_contacts'}),
    (19.99, 100.0, {'dock_contacts'}),
    (20.0, 99.99, {'dock_contacts'}),
])
def test_independent_original_aux_quantity_clock_projection(now, continuous, expected):
    from desk_robot.sensor_event_contract import project_current_aux_quantities

    receipt = {
        'received_at': 20.0, 'received_continuous_at': 100.0,
        'fuel_age_s': 0.0625, 'climate_age_s': 0.0625,
        'data': {'fuel_gauge': {'soc_centi': 8200}, 'sht41': {'rh_centi': 4400},
                 'dock_contacts': {'charging_verified': False}},
    }
    original = receipt['data'].copy()
    projected, age_ms = project_current_aux_quantities(
        receipt, now=now, now_continuous=continuous,
    )
    assert set(projected['data']) == expected
    assert receipt['data'] == original
    assert projected['received_at'] == receipt['received_at']
    assert ('fuel_age_s' in projected) is ('fuel_gauge' in expected)
    assert ('climate_age_s' in projected) is ('sht41' in expected)
    if 'sht41' in expected:
        assert age_ms < 1000
    else:
        assert age_ms is None
