import numpy as np
import pytest
from desk_robot.calibration import Calibration


@pytest.fixture
def payload():
    return {
        "measured": True,
        "image_width": 200,
        "image_height": 200,
        "pixel_points": [[0, 0], [199, 0], [199, 199], [0, 199]],
        "ground_points_mm": [[0, 0], [199, 0], [199, 199], [0, 199]],
        "work_area_mm": [20, 90, 180, 180],
        "grip_ground_mm": [100, 100],
        "lifted_roi_px": [75, 40, 125, 80],
    }


@pytest.mark.parametrize("field", ["turn_sign", "forward_sign"])
@pytest.mark.parametrize("value", [True, "1", "-1", 1.0, -1.0])
def test_motor_polarity_requires_integer(payload, field, value):
    with pytest.raises(ValueError, match=field):
        Calibration.model_validate({**payload, field: value})


@pytest.mark.parametrize("sign", [-1, 1])
def test_integer_motor_polarity_preserved(payload, sign):
    calibration = Calibration.model_validate({**payload, "turn_sign": sign, "forward_sign": sign})
    assert calibration.turn_sign == calibration.forward_sign == sign
    assert calibration.ground((100, 100)) == pytest.approx((100, 100))


def test_overflowing_homography_rejected_before_linear_algebra(payload):
    payload["ground_points_mm"] = [[0, 0], [1e308, 0], [1e308, 1e308], [0, 1e308]]
    with np.errstate(over="raise", invalid="raise"):
        with pytest.raises(ValueError, match="Nonfinite calibration design"):
            Calibration.model_validate(payload)
