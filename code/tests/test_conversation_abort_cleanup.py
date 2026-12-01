import asyncio
import gc
from types import SimpleNamespace

import pytest
from desk_robot.conversation import _bounded_speaker_abort, _validate_head_drain_receipt


def test_cancelled_abort_observes_already_failed_interrupt():
    async def scenario():
        loop = asyncio.get_running_loop()
        reports = []
        loop.set_exception_handler(lambda _loop, context: reports.append(context))

        owner: asyncio.Task[object] | None = None

        async def interrupt(_robot):
            assert owner is not None
            owner.cancel()
            raise RuntimeError("injected interrupt failure")

        owner = asyncio.create_task(_bounded_speaker_abort(interrupt, object()))
        try:
            await owner
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("owner did not cancel")
        owner = None
        for _ in range(3):
            await asyncio.sleep(0)
            gc.collect()
        assert not reports, [report.get("message") for report in reports]

    asyncio.run(scenario())


def test_abort_propagates_interrupt_error():
    async def interrupt(_robot):
        raise RuntimeError("injected interrupt failure")

    with pytest.raises(RuntimeError, match="injected interrupt failure"):
        asyncio.run(_bounded_speaker_abort(interrupt, object()))


def test_abort_returns_success_receipt():
    receipt = object()

    async def interrupt(_robot):
        return receipt

    assert asyncio.run(_bounded_speaker_abort(interrupt, object())) is receipt


@pytest.mark.parametrize("generation", [0, 2, 100, True, -1])
def test_head_drain_rejects_nonmatching_generation(generation):
    robot = SimpleNamespace(device_id="head-one")
    receipt = {
        "device_id": robot.device_id,
        "interrupted": True,
        "head_flush_requested": True,
        "head_flush_acknowledged": True,
        "head_queue_drained": True,
        "queued_pcm_samples": 0,
        "flush_generation": generation,
    }
    with pytest.raises(RuntimeError, match="head drain unconfirmed"):
        _validate_head_drain_receipt(robot, receipt, 1)


def test_head_drain_accepts_exact_generation():
    robot = SimpleNamespace(device_id="head-one")
    receipt = {
        "device_id": robot.device_id,
        "interrupted": True,
        "head_flush_requested": True,
        "head_flush_acknowledged": True,
        "head_queue_drained": True,
        "queued_pcm_samples": 0,
        "flush_generation": 1,
    }
    assert _validate_head_drain_receipt(robot, receipt, 1) is receipt


@pytest.mark.parametrize("generation", [0, 2, -1, True])
def test_head_drain_shape_validation_without_expected_generation(generation):
    robot = SimpleNamespace(device_id="head-one")
    receipt = {
        "device_id": robot.device_id,
        "interrupted": True,
        "head_flush_requested": True,
        "head_flush_acknowledged": True,
        "head_queue_drained": True,
        "queued_pcm_samples": 0,
        "flush_generation": generation,
    }
    if type(generation) is int and generation >= 0:
        assert _validate_head_drain_receipt(robot, receipt, None) is receipt
    else:
        with pytest.raises(RuntimeError, match="head drain unconfirmed"):
            _validate_head_drain_receipt(robot, receipt, None)
