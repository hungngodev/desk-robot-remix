"""Adversarial bounds for auxiliary acquisition and nose dial decisions."""
import pytest
from desk_robot.aux import NoseDialGate, _fresh_aux_acquisition


def _angles(seq, raw=100, age=0):
    return {
        "boot_id": 1, "raw": [raw, 0, 0], "valid_mask": 1,
        "present_mask": 1, "magnet": [32, 0, 0],
        "seq": [seq, 0, 0], "age_ms": [age, 0, 0],
    }


@pytest.mark.parametrize("threshold", [None, True, -1, 79, 1801, float("nan"),
                                       float("inf"), "80"])
def test_invalid_nose_threshold_does_not_consume_sequence(threshold):
    gate = NoseDialGate()
    assert not gate.observe(_angles(1), boot_id=1, threshold=80, request_elapsed_ms=0)
    assert not gate.observe(_angles(2, 500), boot_id=1, threshold=threshold,
                            request_elapsed_ms=0)
    assert gate.last_angle is None
    assert gate.last_seq == 1
    assert not gate.observe(_angles(2, 500), boot_id=1, threshold=80, request_elapsed_ms=0)
    assert gate.observe(_angles(3, 581), boot_id=1, threshold=80, request_elapsed_ms=0)


@pytest.mark.parametrize("previous_seq", [True, 0, -1, 2**32, 1.5, float("nan"), "1"])
def test_invalid_previous_acquisition_sequence_is_rejected(previous_seq):
    reading = {"valid": True, "seq": 2, "age_ms": 0}
    assert not _fresh_aux_acquisition(reading, previous_seq=previous_seq, max_age_ms=350)


@pytest.mark.parametrize("max_age_ms", [True, 0, -1, 2**32, 1.5, float("nan"),
                                       float("inf"), "350"])
def test_invalid_acquisition_lifetime_is_rejected(max_age_ms):
    reading = {"valid": True, "seq": 2, "age_ms": 0}
    assert not _fresh_aux_acquisition(reading, previous_seq=1, max_age_ms=max_age_ms)


def test_valid_nose_rollover_and_exact_deadband():
    gate = NoseDialGate()
    assert not gate.observe(_angles(0xffffffff, 4090), boot_id=1, threshold=80,
                            request_elapsed_ms=0)
    assert not gate.observe(_angles(1, 74), boot_id=1, threshold=80, request_elapsed_ms=0)
    assert gate.observe(_angles(2, 155), boot_id=1, threshold=80, request_elapsed_ms=0)
    assert not gate.observe(_angles(1, 1000), boot_id=1, threshold=80, request_elapsed_ms=0)
    assert gate.last_seq == 2
    assert gate.last_angle == 155
