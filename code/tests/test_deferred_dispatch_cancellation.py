import asyncio
import time

import pytest
from desk_robot.controller import Coordinator, DeferredMotionRequest
from desk_robot.sleep_clock import continuous_monotonic


@pytest.fixture
def coordinator(settings):
    return Coordinator(settings, {}, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("swallow", [False, True])
async def test_cancelled_deferred_preflight_discards_request(coordinator, swallow):
    started = asyncio.Event()

    async def preflight(robot_id):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            if not swallow:
                raise

    def submit():
        pytest.fail("Cancelled deferred motion must never submit a job")

    request = DeferredMotionRequest(
        "request", "robot-01", "manual", (time.monotonic(), continuous_monotonic()), 30, 0, submit,
    )
    coordinator._deferred_voice_queue.append(request)
    coordinator._hardware_preflight = preflight
    task = asyncio.create_task(coordinator.dispatch_next_deferred())
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1)
        assert request.state == "discarded"
        assert "cancelled" in request.error
        assert not coordinator.permits
        assert not coordinator._deferred_voice_queue
        assert request.job_id is None
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_at", [1, 2])
@pytest.mark.parametrize("error_type", [RuntimeError, TimeoutError, asyncio.CancelledError])
async def test_deferred_consent_failure_retires_request(coordinator, failure_at, error_type):
    checks = 0
    preflights = []

    def consent():
        nonlocal checks
        checks += 1
        if checks == failure_at:
            raise error_type("private consent diagnostic")
        return True

    async def preflight(robot_id):
        preflights.append(robot_id)

    def submit():
        pytest.fail("Failed consent must never submit a motion job")

    request = DeferredMotionRequest(
        "request", "robot-01", "exploration", (time.monotonic(), continuous_monotonic()), 30, 0,
        submit, consent_check=consent,
    )
    coordinator._deferred_voice_queue.append(request)
    coordinator._hardware_preflight = preflight
    if error_type is asyncio.CancelledError:
        with pytest.raises(asyncio.CancelledError):
            await coordinator.dispatch_next_deferred()
        assert request.state == "discarded"
        assert request.error == "Deferred motion consent check cancelled; fresh consent required"
    else:
        assert await coordinator.dispatch_next_deferred() is None
        assert request.state == "failed"
        assert request.error == "Deferred motion consent check failed; fresh consent required"
    assert checks == failure_at
    assert preflights == ([] if failure_at == 1 else ["robot-01"])
    assert not coordinator.permits
    assert not coordinator._deferred_voice_queue
    assert not coordinator._deferred_dispatch_lock.locked()
    assert request.job_id is None
    assert await coordinator.dispatch_next_deferred() is None
    assert checks == failure_at


@pytest.mark.asyncio
async def test_cancelled_deferred_submission_retires_permit(coordinator):
    async def preflight(robot_id):
        pass

    def submit():
        assert "robot-01" in coordinator.permits
        assert "robot-01" in coordinator._permit_continuous_deadlines
        raise asyncio.CancelledError("private submit diagnostic")

    request = DeferredMotionRequest(
        "request", "robot-01", "manual", (time.monotonic(), continuous_monotonic()), 30, 0, submit,
    )
    coordinator._deferred_voice_queue.append(request)
    coordinator._hardware_preflight = preflight
    with pytest.raises(asyncio.CancelledError):
        await coordinator.dispatch_next_deferred()
    assert not coordinator.permits
    assert not coordinator._permit_continuous_deadlines
    assert request.state == "discarded"
    assert request.error == "Deferred motion submission cancelled; fresh consent required"
    assert request.job_id is None
    assert not coordinator._deferred_voice_queue
    assert not coordinator._deferred_dispatch_lock.locked()
    assert await coordinator.dispatch_next_deferred() is None
