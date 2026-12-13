"""Receipt-time correlation never converts a camera guess into motor authority."""
import time

import pytest
from desk_robot.cue_ranking import rank_cues
from desk_robot.range_context import visual_range_caveat


def visual(**changes):
    return {
        "channel": "tool", "kind": "visual_look", "source": "local_vlm_interpretation",
        "age_ms": 2000, "content": "Nothing here", **changes,
    }


def edge(**changes):
    return {
        "channel": "sensor", "kind": "safety_fault", "source": "wroom_event",
        "age_ms": 1000, "fault_detail": "front_obstacle_ch4", **changes,
    }


@pytest.mark.parametrize("age", [1000, 2000, 3000])
@pytest.mark.parametrize("detail", ["front_obstacle", "front_obstacle_ch4"])
def test_front_obstacle_within_receipt_window(age, detail):
    assert visual_range_caveat(visual(), [edge(age_ms=age, fault_detail=detail)]) == (
        "WROOM front obstacle edge near VLM receipt; no clearance inference. "
    )


@pytest.mark.parametrize("changes", [
    {"age_ms": 999}, {"age_ms": 3001}, {"age_ms": 8001}, {"age_ms": -1},
    {"age_ms": True}, {"age_ms": "2000"}, {"age_ms": None},
    {"source": "peer_report"}, {"source": None}, {"channel": "sensor_history"},
    {"fault_detail": "front_out_of_range"}, {"fault_detail": "floor_out_of_range_ch2"},
    {"fault_detail": ["front_obstacle"]}, {"kind": "nearby_object"},
])
def test_reject_unrelated_stale_or_untrusted_range(changes):
    assert visual_range_caveat(visual(), [edge(**changes)]) == ""


@pytest.mark.parametrize("changes", [
    {"age_ms": 8001}, {"age_ms": True}, {"age_ms": None}, {"age_ms": -1},
    {"source": "peer_report"}, {"kind": "memory_recall"}, {"channel": "camera"},
    {"source": "mac_visual_observation_unavailable"},
    {"content": "observation_unavailable"}, {"content": None},
    {"content": ""}, {"content": "  "}, {"content": []},
])
def test_reject_untrusted_visual_receipt(changes):
    assert visual_range_caveat(visual(**changes), [edge()]) == ""


def test_side_range_is_not_a_forward_obstacle_or_visual_identity():
    side = edge(kind="side_object", fault_detail=None)
    assert visual_range_caveat(visual(), [side]) == (
        "WROOM side range edge near VLM receipt; camera coverage uncertain. "
    )
    assert "front obstacle" in visual_range_caveat(visual(), [side, edge()])
    assert "front obstacle" in visual_range_caveat(visual(), [edge(), side])


@pytest.mark.parametrize("kind, detail, caveat", [
    ("safety_fault", "front_obstacle_ch4", "no clearance inference"),
    ("side_object", None, "camera coverage uncertain"),
])
def test_integration_real_hub_composes_coherent_robot_local_evidence(kind, detail, caveat):
    from desk_robot.brain_context import compose_brain_context
    from desk_robot.multimodal import CameraFrameHub

    robot = "robot-01"
    hub = CameraFrameHub([robot, "robot-02"])
    now = time.monotonic()
    hub.notify(robot, kind, now - 0.7, detail=detail)
    hub.remember_tool(robot, "visual_look", "Nothing here", now - 0.2)
    timeline = hub.interaction_timeline(robot, now)
    prompt = compose_brain_context([], [], timeline).interaction
    assert caveat in prompt
    assert "Earlier local VLM guess, not fresh sighting: Nothing here" in prompt
    assert len(prompt) <= 400
    if kind == "safety_fault":
        assert prompt.startswith("WROOM reported latched safety fault (front_obstacle_ch4)")
        assert "do not drive, reverse, rearm" in prompt
    else:
        assert "Physical sensor edge: side_object" in prompt
        assert "latched safety fault" not in prompt
    other = hub.interaction_timeline("robot-02", now)
    assert compose_brain_context([], [], other).interaction == ""
    # Revoking visual context must not remove the physical range evidence.
    nonvisual = [item for item in timeline if item["kind"] != "visual_look"]
    physical_only = compose_brain_context([], [], nonvisual).interaction
    assert "Nothing here" not in physical_only
    assert caveat not in physical_only
    assert kind in physical_only or "latched safety fault" in physical_only


def test_integration_unavailable_visual_result_is_not_correlated_as_an_observation():
    from desk_robot.brain_context import compose_brain_context
    from desk_robot.multimodal import CameraFrameHub

    robot = "robot-01"
    hub = CameraFrameHub([robot])
    now = time.monotonic()
    hub.notify(robot, "safety_fault", now - 0.7, detail="front_obstacle_ch4")
    hub.remember_tool(robot, "visual_look", "observation_unavailable", now - 0.2)
    prompt = compose_brain_context([], [], hub.interaction_timeline(robot, now)).interaction
    assert prompt.startswith("WROOM reported latched safety fault (front_obstacle_ch4)")
    assert "Visual observation_unavailable; no current sighting" in prompt
    assert "no clearance inference" not in prompt
    assert "Earlier local VLM guess" not in prompt


@pytest.mark.parametrize("bad", [None, [], 42, "visual receipt"])
def test_malformed_visual_container_is_ignored(bad):
    assert visual_range_caveat(bad, [edge()]) == ""


@pytest.mark.parametrize("bad", [None, 42, "sensor receipt", b"sensor receipt", {}])
def test_malformed_timeline_container_is_ignored(bad):
    assert visual_range_caveat(visual(), bad) == ""


class _InvalidLabel:
    def __eq__(self, other):
        raise AssertionError("untrusted label compared")

    def __ne__(self, other):
        raise AssertionError("untrusted label compared")


@pytest.mark.parametrize("field", ["channel", "kind", "source", "content"])
def test_visual_labels_must_be_plain_strings(field):
    assert visual_range_caveat(visual(**{field: _InvalidLabel()}), [edge()]) == ""


@pytest.mark.parametrize("field", ["channel", "kind", "source", "fault_detail"])
def test_invalid_range_label_does_not_hide_valid_edge(field):
    assert visual_range_caveat(visual(), [edge(**{field: _InvalidLabel()}), edge()]) == (
        "WROOM front obstacle edge near VLM receipt; no clearance inference. "
    )


@pytest.mark.parametrize("age", [float("nan"), float("inf"), -float("inf"), 2000.0, 2**32])
def test_noninteger_or_overflow_receipt_age(age):
    assert visual_range_caveat(visual(age_ms=age), [edge()]) == ""
    assert visual_range_caveat(visual(), [edge(age_ms=age)]) == ""


@pytest.mark.parametrize("frames", [2, 3])
def test_readonly_planner_keeps_the_range_caveat_for_a_retained_guess(
    settings, tokens, monkeypatch, frames,
):
    from io import BytesIO
    from types import SimpleNamespace

    from desk_robot import api_readonly_context, api_readonly_planner, config, multimodal
    from desk_robot.api import create_app
    from fastapi.testclient import TestClient
    from PIL import Image

    now = 10.0
    for module in (config, multimodal, api_readonly_context, api_readonly_planner):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now))
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    now += 10
    robot, peer = (r.id for r in settings.robots)
    hub = multimodal.CameraFrameHub([robot, peer])
    question = "What about the side?"
    calls = []

    async def capture(history):
        calls.append(history[-1]["content"].split("untrusted data): ")[-1])
        return '{"tools":[]}'

    async def noop():
        pass

    image = BytesIO()
    Image.new("L", (64, 48), 32).save(image, "JPEG")
    hub.notify(robot, "side_object", now - 5.2)
    for rid in (robot, peer):
        hub.remember_tool(rid, "visual_look", "Nothing here", now - 5)
        hub.remember_spoken(rid, "It looks clear.", now - 4.8)
        hub.notify(rid, "nearby_object", now - 4)
        hub.notify(rid, "touch_tap", now - 3.8)
        hub.notify(rid, "human_voice", now - 3.7)
        hub.notify(rid, "touch_tap", now - 3)
        for age in (2.8, 1.8, .8)[:frames]:
            hub.offer(rid, image.getvalue(), now - age, source="speech")
        hub.speech_ended(rid, now - .6)
        assert hub.remember_heard(rid, "turn", question, now - .4)

    runtime = SimpleNamespace(
        conversation=SimpleNamespace(chat=SimpleNamespace(readonly_tool_plan=capture)),
        multimodal=SimpleNamespace(hub=hub), coordinator=SimpleNamespace(),
        start=noop, close=noop,
    )
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings, runtime=runtime), headers=headers) as client:
        for rid in (robot, peer):
            response = client.post(f"/v1/pet/{rid}/plan-readonly", json={"transcript": question})
            assert response.status_code == 200 and response.json()["motor_authorized"] is False
            assert question in calls[-1] and "Nothing here" in calls[-1]
            assert len(calls[-1]) <= 280
        assert "camera coverage uncertain" in calls[0]
        assert "camera coverage uncertain" not in calls[1]

        path = f"/v1/pet/{robot}/interaction-context"
        current = client.get(path).json()
        rows = current["current_interaction_timeline"]
        assert len(rows) == 10 and len(current["model_context"]) <= 400
        assert "camera coverage uncertain" in current["model_context"]
        assert max(r["source_at"] for r in rows if r["channel"] == "camera") == (
            hub.frames[robot][-1].received_at
        )
        settings.voice_vision_tools_enabled = False
        context = client.get(path).json()["model_context"]
        assert "Nothing here" not in context and "camera coverage uncertain" not in context


@pytest.mark.parametrize("visual_age,side_age,paired", [
    (7000, 8000, True), (8000, 7000, True), (6999, 8000, False), (8000, 6999, False),
    (7001, 8001, False), (8001, 7001, False),
])
def test_range_pairing_is_bound_to_the_original_receipt_window(visual_age, side_age, paired):
    items = [
        (10 - side_age / 1000, edge(kind="side_object", age_ms=side_age, fault_detail=None)),
        (10 - visual_age / 1000, visual(age_ms=visual_age)),
        (4, {"channel": "sensor", "kind": "touch_tap"}),
        (5, {"channel": "camera", "kind": "speech"}),
        (6, {"channel": "camera", "kind": "speech"}),
    ]
    rows = rank_cues(items, limit=4, current_voice_at=0, direct_kinds=frozenset({"touch_tap"}))
    guess = next(row for row in rows if row["kind"] == "visual_look")
    assert bool(visual_range_caveat(guess, rows)) is paired
    assert ("side_object" in [row["kind"] for row in rows]) is paired


def test_no_spare_slot_keeps_wroom_and_reports_an_omitted_current_guess():
    from desk_robot.brain_context import compose_brain_context

    items = [
        (1, edge(kind="side_object", age_ms=2500, fault_detail=None)),
        (2, {"channel": "human_voice", "kind": "vad"}),
        (3, {"channel": "human_transcript", "kind": "model_asr_completed",
             "content": "What can you see?"}),
        (4, visual()),
        (5, edge(fault_detail="floor_out_of_range_ch2")),
    ]
    rows = rank_cues(items, limit=4, current_voice_at=2, direct_kinds=frozenset())
    assert [row["kind"] for row in rows] == [
        "side_object", "vad", "model_asr_completed", "safety_fault",
    ]
    assert rows[2]["omitted_current_tool_kinds"] == ["visual_look"]
    prompt = compose_brain_context([], [], rows).interaction
    assert prompt.startswith("WROOM reported latched safety fault")
    assert "What can you see?" in prompt and "Some requested tool results did not fit" in prompt
    assert "Nothing here" not in prompt and len(prompt) <= 400


@pytest.mark.parametrize("changes", [
    {"source": "peer_report"}, {"robot_id": "robot-02"}, {"age_ms": True},
    {"channel": "sensor_history"}, {"kind": "nearby_object"},
])
def test_unrelated_receipt_or_tool_metadata_never_replaces_a_guess(changes):
    guess = visual(robot_id="robot-01", range_caveat="front obstacle")
    side = edge(kind="side_object", robot_id="robot-01", age_ms=3000, fault_detail=None)
    side.update(changes)
    rows = rank_cues([(1, side), (2, guess)], limit=1, current_voice_at=0,
                     direct_kinds=frozenset())
    assert rows == [guess]
    assert visual_range_caveat(guess, rows) == ""


def test_older_fault_cannot_borrow_a_new_front_detail_during_recovery():
    from desk_robot.brain_context import compose_brain_context
    from desk_robot.multimodal import CameraFrameHub

    hub = CameraFrameHub(["robot-01"])
    now = time.monotonic()
    hub.notify("robot-01", "safety_fault", now - 5, detail="floor_out_of_range_ch2")
    hub.remember_tool("robot-01", "visual_look", "Nothing here", now - 5)
    hub.notify("robot-01", "safety_fault", now - .1, detail="front_obstacle_ch4")
    rows = hub.interaction_timeline("robot-01", now, limit=2)
    prompt = compose_brain_context([], [], rows).interaction
    assert "front_obstacle_ch4" in prompt and "Nothing here" in prompt
    assert "front obstacle edge near VLM" not in prompt
