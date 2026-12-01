"""JPEG byte budgets are finite, integral and bounded before decoder admission."""
import asyncio
from io import BytesIO
from unittest.mock import Mock

import pytest
from desk_robot import vision
from PIL import Image


@pytest.fixture
def jpeg():
    with BytesIO() as output:
        Image.new("RGB", (16, 16)).save(output, "JPEG")
        return output.getvalue()


@pytest.mark.parametrize("budget", [
    True, None, "1000", float("nan"), float("inf"), -float("inf"),
    1000.5, -1, 0, 11, 4_000_001, 10**400,
])
def test_invalid_budget_rejected_before_decoder(jpeg, budget, monkeypatch):
    decoder = Mock(side_effect=AssertionError("Invalid budget reached decoder"))
    monkeypatch.setattr(vision.Image, "open", decoder)
    with pytest.raises(ValueError, match="Bounded JPEG"):
        with vision._open_camera_jpeg(jpeg, max_bytes=budget):
            pytest.fail("Invalid byte budget admitted camera evidence")
    decoder.assert_not_called()


@pytest.mark.parametrize("budget", [float("inf"), None, 4_000_001])
def test_invalid_budget_rejected_before_worker(jpeg, budget, monkeypatch):
    async def check():
        loop = asyncio.get_running_loop()
        submit = Mock(side_effect=AssertionError("Invalid budget reached executor"))
        monkeypatch.setattr(loop, "run_in_executor", submit)
        with pytest.raises(ValueError, match="Bounded JPEG"):
            await vision.validated_camera_sizes((jpeg,), max_bytes=budget)
        submit.assert_not_called()

    asyncio.run(check())


def test_valid_budget_boundaries(jpeg):
    with pytest.raises(ValueError, match="Bounded JPEG"):
        vision._check_camera_jpeg(jpeg, max_bytes=len(jpeg) - 1, decode=True)
    assert vision._check_camera_jpeg(jpeg, max_bytes=len(jpeg), decode=True) == (16, 16)
    assert asyncio.run(vision.validated_camera_sizes(
        (jpeg,), max_bytes=4_000_000,
    )) == ((16, 16),)
