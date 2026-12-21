"""Same 12-byte VL53L0X raw quality data, never new motion authority."""
from __future__ import annotations

from copy import deepcopy

import pytest
from desk_robot import tof_optics
from desk_robot.tof_optics import validate_optics


def sample() -> dict:
    return {
        "robot_id": "robot-01",
        "optics": {
            "ambient_97": [291, 0, 0, 0, 0, 32, 0, 0],
            "signal_97": [17767, 0, 0, 0, 0, 1024, 0, 0],
            "age_ms": [50, 0, 0, 0, 0, 350, 0, 0],
            "present_mask": 0b00100001,
            "valid_mask": 0b00100001,
            "physical_qualified": False,
            "motor_authorized": False,
        },
    }


def test_raw_optics_are_private_unqualified_and_match_the_two_freshness_budgets():
    result = validate_optics(sample(), "robot-01")
    assert result["robot_id"] == "robot-01"
    assert result["optics"]["signal_97"] == (17767, 0, 0, 0, 0, 1024, 0, 0)
    assert result["optics"]["valid_mask"] == 33
    assert result["optics"]["raw_97_mcps_not_calibrated"]
    assert result["optics"]["motor_authorized"] is False
    assert result["optics"]["physical_qualified"] is False


@pytest.mark.parametrize("mutate", [
    lambda x: x.update({"robot_id": "robot-02"}),
    lambda x: x["optics"].update({"motor_authorized": True}),
    lambda x: x["optics"].update({"physical_qualified": True}),
    lambda x: x["optics"].update({"valid_mask": 255}),
    lambda x: x["optics"].update({"present_mask": True}),
    lambda x: x["optics"].update({"ambient_97": [0] * 7}),
    lambda x: x["optics"].update({"signal_97": [0] * 9}),
    lambda x: x["optics"].update({"signal_97": [0] * 7 + [65536]}),
    lambda x: x["optics"].update({"signal_97": [0] * 7 + [False]}),
    lambda x: x["optics"].update({"age_ms": [0] * 7 + [-1]}),
    lambda x: x["optics"].update({"age_ms": [200, 0, 0, 0, 0, 350, 0, 0]}),
    lambda x: x["optics"].update({"age_ms": [50, 0, 0, 0, 0, 351, 0, 0]}),
    lambda x: x["optics"].pop("age_ms"),
    lambda x: x["optics"].pop("motor_authorized"),
])
def test_malformed_or_unqualified_optical_receipt_fails_closed(mutate):
    data = deepcopy(sample())
    mutate(data)
    with pytest.raises(ValueError):
        validate_optics(data, "robot-01")


def test_invalid_or_missing_optics_cannot_be_treated_as_conversation_evidence():
    for raw in (None, {}, [], {"robot_id": "robot-01"}):
        with pytest.raises(ValueError):
            validate_optics(raw, "robot-01")


def test_old_optical_raw_words_can_be_reported_without_fake_validity():
    data = sample()
    data["optics"]["valid_mask"] = 0
    data["optics"]["age_ms"][0] = 4294967295
    data["optics"]["age_ms"][5] = 4294967295
    result = validate_optics(data, "robot-01")
    assert result["optics"]["signal_97"][0] == 17767
    assert result["optics"]["valid_mask"] == 0

@pytest.mark.parametrize("field", ["ambient_97", "signal_97", "age_ms"])
@pytest.mark.parametrize("channel", [1, 2, 3, 4, 6, 7])
def test_absent_optical_lane_cannot_contain_raw_measurement(field, channel):
    data = sample()
    data["optics"][field][channel] = 1
    with pytest.raises(ValueError, match="Absent optical lane contains sample data"):
        validate_optics(data, "robot-01")


@pytest.mark.parametrize("channel", range(8))
@pytest.mark.parametrize("signal", [0, 31, 32, 33])
def test_signal_validity_matches_wroom_minimum(channel, signal):
    data = sample()
    optics = data["optics"]
    for field in ("ambient_97", "signal_97", "age_ms"):
        optics[field] = [0] * 8
    optics["present_mask"] = optics["valid_mask"] = 1 << channel
    optics["ambient_97"][channel] = 65535
    optics["signal_97"][channel] = signal
    if signal < 32:
        with pytest.raises(ValueError, match="Weak optical sample marked valid"):
            validate_optics(data, "robot-01")
        optics["valid_mask"] = 0
    result = validate_optics(data, "robot-01")["optics"]
    assert result["signal_97"][channel] == signal
    assert result["valid_mask"] == (1 << channel if signal >= 32 else 0)

@pytest.mark.parametrize("model", ["VL53L4CD", "VL6180X", "TCRT5000"])
@pytest.mark.parametrize("field", ["sensor_model", "sensor_family", "carrier"])
def test_optics_rejects_alternate_unqualified_hardware(model, field):
    data = sample()
    data["optics"][field] = model
    with pytest.raises(ValueError, match="Unexpected optical diagnostic fields"):
        validate_optics(data, "robot-01")


def test_optics_rejects_self_claimed_alternate_qualification():
    data = sample()
    data["optics"].update(sensor_model="VL53L4CD", qualified=True, evidence="claimed")
    with pytest.raises(ValueError, match="Unexpected optical diagnostic fields"):
        validate_optics(data, "robot-01")


@pytest.mark.parametrize("failure_mask", range(256))
def test_all_lane_error_masks_preserve_optical_provenance(failure_mask):
    data = sample()
    optics = data["optics"]
    optics.update(
        ambient_97=list(range(8)),
        signal_97=list(range(32, 40)),
        age_ms=[199] * 5 + [350] * 3,
        present_mask=255,
        valid_mask=255 ^ failure_mask,
    )
    result = validate_optics(data, "robot-01")["optics"]
    assert result["present_mask"] == 255
    assert result["valid_mask"] == 255 ^ failure_mask
    for field in ("ambient_97", "signal_97", "age_ms"):
        assert result[field] == tuple(optics[field])
    assert result["motor_authorized"] is False
    assert result["physical_qualified"] is False


@pytest.mark.parametrize("replacement", [[float("nan")], [-1], [float("inf")], []])
def test_optics_validates_the_snapshot_it_returns(monkeypatch, replacement):
    data = sample()
    ambient = data["optics"]["ambient_97"]
    expected = tuple(ambient)
    original = tof_optics.is_uint

    def mutate_after_check(value, upper):
        accepted = original(value, upper)
        if value == 291 and upper == 65535:
            # Deterministically interleave a producer update during validation.
            ambient[:1] = replacement
        return accepted

    monkeypatch.setattr(tof_optics, "is_uint", mutate_after_check)
    receipt = validate_optics(data, "robot-01")["optics"]
    assert ambient != list(expected)
    assert receipt["ambient_97"] == expected


@pytest.mark.parametrize(
    ("elapsed_ms", "expect_critical", "expect_side"),
    [
        (199 - 10, True, True),
        (200 - 10, False, True),
        (201 - 10, False, True),
        (350 - 10, False, True),
        (351 - 10, False, False),
        (352 - 10, False, False),
        (-1, False, False),
        (float("nan"), False, False),
    ],
)
def test_optics_host_valid_mask_expires_critical_and_side_separately(
    elapsed_ms, expect_critical, expect_side,
):
    data = sample()
    data["optics"]["present_mask"] = (1 << 0) | (1 << 5)
    data["optics"]["valid_mask"] = (1 << 0) | (1 << 5)
    data["optics"]["age_ms"] = [10, 0, 0, 0, 0, 10, 0, 0]
    data["optics"]["ambient_97"] = [10, 0, 0, 0, 0, 10, 0, 0]
    data["optics"]["signal_97"] = [64, 0, 0, 0, 0, 64, 0, 0]
    receipt = validate_optics(data, "robot-01", elapsed_ms=elapsed_ms)["optics"]
    # Source-time valid_mask is preserved; host_valid_mask ages conservatively.
    assert receipt["valid_mask"] == ((1 << 0) | (1 << 5))
    assert bool(receipt["host_valid_mask"] & (1 << 0)) is expect_critical
    assert bool(receipt["host_valid_mask"] & (1 << 5)) is expect_side
