"""Exercise Mac owner lifecycle without claiming any physical STOP receipt."""

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from desk_robot.api_lifecycle import runtime_lifespan, runtime_ready
from desk_robot.runtime import Runtime
from starlette.datastructures import State


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["startup", "serving"])
@pytest.mark.parametrize("failure_type", [ValueError, asyncio.CancelledError])
async def test_lifespan_preserves_primary_failure_and_reports_cleanup_failure(
    stage, failure_type, caplog,
):
    state = State()
    failure = failure_type("primary lifecycle failure")
    calls = []

    async def start():
        assert not runtime_ready(state)
        calls.append("start")
        if stage == "startup":
            raise failure

    async def close():
        assert not runtime_ready(state)
        calls.append("close")
        raise RuntimeError("STOP unconfirmed")

    state.runtime = SimpleNamespace(start=start, close=close)
    with pytest.raises(failure_type) as caught:
        async with runtime_lifespan(state):
            assert runtime_ready(state)
            assert stage == "serving"
            raise failure

    assert caught.value is failure
    assert failure.__notes__ == ["Runtime shutdown also failed: RuntimeError"]
    assert calls == ["start", "close"]
    assert not runtime_ready(state)
    assert "STOP unconfirmed" in caplog.text


def _runtime_with_cleanup(*, pet_close=None, motion_close=None):
    runtime = Runtime.__new__(Runtime)
    runtime.settings = SimpleNamespace(mode="simulation")
    runtime.start = AsyncMock()
    runtime.coordinator = SimpleNamespace(
        close=AsyncMock(side_effect=motion_close), shutdown_stop_failures={},
    )
    runtime.pet = SimpleNamespace(close=AsyncMock(side_effect=pet_close))
    runtime.conversation = SimpleNamespace(stop=AsyncMock())
    runtime.client = SimpleNamespace(aclose=AsyncMock())
    runtime.multimodal = None
    runtime._voice_task = None
    runtime._room_stop = asyncio.Event()
    runtime._room_dispatch_lock = threading.Lock()
    runtime._room_dispatch_pending = None
    runtime._room_dispatch_enqueued = False
    return runtime


@pytest.mark.asyncio
async def test_failed_lifespan_blocks_replacement_until_real_cleanup_is_confirmed(monkeypatch):
    monkeypatch.setattr("desk_robot.runtime._RUNTIME_PET_STOP_TIMEOUT_S", 0.02)
    cancelled, release = asyncio.Event(), asyncio.Event()
    owners = []

    async def slow_pet_close():
        owners.append(asyncio.current_task())
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            await release.wait()

    runtime = _runtime_with_cleanup(pet_close=slow_pet_close)
    state = State({"runtime": runtime})
    replacement = _runtime_with_cleanup()
    factory = AsyncMock(return_value=replacement)
    try:
        with pytest.raises(TimeoutError, match="Pet observer shutdown unconfirmed"):
            async with runtime_lifespan(state):
                assert runtime_ready(state)
        await asyncio.wait_for(cancelled.wait(), timeout=1)
        assert not runtime.process_shutdown_confirmed
        assert not owners[0].done()
        assert not runtime_ready(state)

        with pytest.raises(RuntimeError, match="shutdown.*unconfirmed"):
            async with runtime_lifespan(state, create_runtime=factory):
                pass
        factory.assert_not_awaited()
        assert state.runtime is runtime

        release.set()
        await asyncio.wait_for(owners[0], timeout=1)
        # A completed child alone cannot certify the aggregate cleanup.
        with pytest.raises(RuntimeError, match="shutdown.*unconfirmed"):
            async with runtime_lifespan(state, create_runtime=factory):
                pass
        await runtime.close()
        assert runtime.process_shutdown_confirmed is True

        async with runtime_lifespan(state, create_runtime=factory):
            assert runtime_ready(state)
            assert state.runtime is replacement
        factory.assert_awaited_once()
        runtime.pet.close.assert_awaited_once()
    finally:
        release.set()
        await asyncio.gather(*owners, return_exceptions=True)
        await runtime.close()


@pytest.mark.asyncio
async def test_lifespan_reports_cleanup_failure_without_primary_failure():
    state = State()

    async def close():
        assert not runtime_ready(state)
        raise RuntimeError("STOP unconfirmed")

    state.runtime = SimpleNamespace(close=close)
    with pytest.raises(RuntimeError, match="STOP unconfirmed"):
        async with runtime_lifespan(state):
            assert runtime_ready(state)
    assert not runtime_ready(state)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["startup", "serving"])
async def test_lifespan_keeps_cleanup_bound_to_started_owner(stage):
    state = State()
    calls = []

    async def replacement_close():
        calls.append("replacement close")

    replacement = SimpleNamespace(close=replacement_close)

    async def start():
        calls.append("original start")
        if stage == "startup":
            state.runtime = replacement

    async def close():
        assert not runtime_ready(state)
        calls.append("original close")

    state.runtime = SimpleNamespace(start=start, close=close)
    if stage == "startup":
        with pytest.raises(RuntimeError, match="Runtime owner changed during startup"):
            async with runtime_lifespan(state):
                pytest.fail("replacement runtime must not be admitted")
    else:
        async with runtime_lifespan(state):
            assert runtime_ready(state)
            state.runtime = replacement
            assert not runtime_ready(state)

    assert calls == ["original start", "original close"]
    assert not runtime_ready(state)


@pytest.mark.asyncio
async def test_cancelled_lifespan_allows_replacement_after_confirmed_real_cleanup():
    entered, release = asyncio.Event(), asyncio.Event()

    async def close_motion():
        entered.set()
        await release.wait()

    runtime = _runtime_with_cleanup(motion_close=close_motion)
    state = State({"runtime": runtime})
    replacement = _runtime_with_cleanup()
    factory = AsyncMock(return_value=replacement)

    async def serve():
        async with runtime_lifespan(state):
            assert runtime_ready(state)

    worker = asyncio.create_task(serve())
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        worker.cancel()
        await asyncio.sleep(0)
        worker.cancel()
        await asyncio.sleep(0)
        assert not worker.done()
        assert not runtime_ready(state)
        with pytest.raises(RuntimeError, match="already active"):
            async with runtime_lifespan(state, create_runtime=factory):
                pass
        factory.assert_not_awaited()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(worker, timeout=1)
        assert runtime.process_shutdown_confirmed is True
        runtime.coordinator.close.assert_awaited_once()
        async with runtime_lifespan(state, create_runtime=factory):
            assert state.runtime is replacement
            assert runtime_ready(state)
        factory.assert_awaited_once()
    finally:
        release.set()
        await asyncio.gather(worker, return_exceptions=True)


@pytest.mark.asyncio
async def test_fatal_error_does_not_retain_a_confirmed_retired_runtime():
    runtime = _runtime_with_cleanup()
    state = State({"runtime": runtime})
    fatal = RuntimeError("fatal service failed")
    with pytest.raises(RuntimeError, match="fatal service failed") as caught:
        async with runtime_lifespan(state):
            assert runtime_ready(state)
            runtime._fatal_service_error = fatal
    assert caught.value is fatal
    assert runtime.process_shutdown_confirmed is True

    replacement = _runtime_with_cleanup()
    async with runtime_lifespan(state, create_runtime=AsyncMock(return_value=replacement)):
        assert state.runtime is replacement
        assert runtime_ready(state)
