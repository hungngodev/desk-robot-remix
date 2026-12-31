"""Boundaries of the object detector's original pixel-coordinate contract."""

import math

import pytest
from desk_robot.object_detector import select_unique_detection
from desk_robot.vision import Detection


@pytest.mark.parametrize("box", [
    (-0.01, 0, 40, 30),
    (0, -0.01, 40, 30),
    (0, 0, 40.01, 30),
    (0, 0, 40, 30.01),
    (0, 0, 0, 30),
    (0, 0, 40, 0),
    (0, 0, 40, float("inf")),
])
def test_invalid_box_does_not_become_a_partial_observation(box):
    good = Detection("key", 0.95, (0, 0, 40, 30))
    bad = Detection("key", 0.95, box)
    for detections in ([good, bad], [bad, good]):
        assert select_unique_detection(detections, "key", 40, 30, 0.85) == (
            "invalid_detector_result", None,
        )


@pytest.mark.parametrize("score", [float("nan"), float("inf"), -0.01, 0, 1.01])
def test_invalid_score_does_not_become_absence(score):
    result = [Detection("key", score, (0, 0, 40, 30))]
    assert select_unique_detection(result, "key", 40, 30, 0.85) == ("invalid_detector_result", None)


@pytest.mark.parametrize("score, expected", [
    (math.nextafter(0.85, 0), "inconclusive_low_confidence"),
    (0.85, "camera_seen"),
    (math.nextafter(0.85, 1), "camera_seen"),
    (1, "camera_seen"),
])
def test_confidence_threshold_is_inclusive(score, expected):
    result = [Detection("key", score, (0, 0, 40, 30))]
    outcome, best = select_unique_detection(result, "key", 40, 30, 0.85)
    assert outcome == expected
    assert (best is not None) == (expected == "camera_seen")


def test_empty_result_is_distinct_from_empty_prediction_label():
    assert select_unique_detection([], "key", 40, 30, 0.85) == ("camera_not_seen", None)
    result = [Detection("", 0.95, (0, 0, 40, 30))]
    assert select_unique_detection(result, "key", 40, 30, 0.85) == ("invalid_detector_result", None)


def test_equal_boxes_have_canonical_numeric_representation_in_either_order():
    integer = Detection("key", 1, (0, 0, 40, 30))
    floating = Detection("key", 1.0, (-0.0, -0.0, 40.0, 30.0))
    for detections in ([integer, floating], [floating, integer]):
        outcome, best = select_unique_detection(detections, "key", 40, 30, 0.85)
        assert outcome == "camera_seen"
        assert best is not None
        assert type(best.confidence) is float
        assert all(type(value) is float for value in best.box)
        assert best.box == (0.0, 0.0, 40.0, 30.0)
        assert all(math.copysign(1, value) == 1 for value in best.box[:2])


def test_normalization_preserves_unique_appearance_and_rejects_conflicts():
    red = Detection("key", .96, (0, 0, 40, 30), "red key")
    blue = Detection("key", .25, red.box, "blue key")
    outcome, best = select_unique_detection([red, red], "key", 40, 30, .85)
    assert outcome == "camera_seen" and best.observed_label == "red key"
    for results in ([red, blue], [blue, red]):
        assert select_unique_detection(results, "key", 40, 30, .85) == (
            "inconclusive_multiple_candidates", None,
        )


@pytest.mark.parametrize("cue", [[], "", "red\nkey"])
def test_invalid_observed_label_fails_closed(cue):
    prediction = Detection("key", .96, (0, 0, 40, 30), cue)
    assert select_unique_detection([prediction], "key", 40, 30, .85) == (
        "invalid_detector_result", None,
    )


@pytest.mark.parametrize("other_box", [(130, 90, 150, 110), (80, 80, 100, 100)])
async def test_pickup_uses_every_candidate_to_check_identity(settings, other_box):
    from desk_robot.calibration import Calibration
    from desk_robot.controller import Coordinator, OperationError
    from desk_robot.simulator import SimulatedHead

    calibration = Calibration.load(settings.robots[0].calibration)
    strong = Detection("key", 0.98, (80, 80, 100, 100))
    weak = Detection("key", 0.25, other_box)

    class TwoPredictions:
        async def detect(self, jpeg, label):
            return [weak, strong]

    head = SimulatedHead("robot-01")
    controller = Coordinator(settings, {"robot-01": head}, TwoPredictions())
    try:
        if strong.box == weak.box:
            actual, _ = await controller._observe("robot-01", "key", calibration)
            assert actual == strong
        else:
            with pytest.raises(OperationError, match="ambiguous target"):
                await controller._observe("robot-01", "key", calibration)
        assert head.commands == []
    finally:
        await controller.close()
