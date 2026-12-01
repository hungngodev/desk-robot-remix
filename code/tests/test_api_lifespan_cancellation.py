"""The original lifespan cancellation and failures must preserve cleanup contracts."""

import asyncio
from unittest.mock import create_autospec

import pytest
from desk_robot.api import create_app
from desk_robot.api_lifecycle import runtime_ready
from desk_robot.runtime import Runtime


def _autospec_runtime(start_impl, close_impl):
    runtime = create_autospec(Runtime, instance=True)
    runtime._closed = False
    runtime._fatal_service_error = None
    runtime.start.side_effect = start_impl
    runtime.close.side_effect = close_impl
    return runtime


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["startup", "serving"])
async def test_cancelled_lifespan_preserves_cancellation(settings, tokens, caplog, stage):
    startup_entered = asyncio.Event()
    serving_entered = asyncio.Event()
    close_entered = asyncio.Event()
    close_release = asyncio.Event()
    start_calls = 0
    close_calls = 0

    async def start():
        nonlocal start_calls
        start_calls += 1
        assert app.state.runtime_lifespan_active is True
        assert app.state.runtime_started is False
        assert app.state.runtime_lifespan_owner is runtime
        assert runtime_ready(app.state) is False
        if stage == "startup":
            startup_entered.set()
            await asyncio.Event().wait()

    async def close():
        nonlocal close_calls
        close_calls += 1
        assert app.state.runtime_started is False
        assert app.state.runtime_lifespan_owner is None
        assert app.state.runtime_lifespan_active is True
        assert runtime_ready(app.state) is False
        close_entered.set()
        await asyncio.wait_for(close_release.wait(), timeout=2)
        raise RuntimeError("STOP unconfirmed")

    runtime = _autospec_runtime(start, close)
    app = create_app(settings, runtime=runtime)

    async def lifespan():
        async with app.router.lifespan_context(app):
            assert app.state.runtime_started is True
            assert app.state.runtime_lifespan_owner is runtime
            assert app.state.runtime_lifespan_active is True
            assert runtime_ready(app.state) is True
            serving_entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(lifespan())
    try:
        gate = startup_entered if stage == "startup" else serving_entered
        await asyncio.wait_for(gate.wait(), timeout=2)
        task.cancel()
        await asyncio.wait_for(close_entered.wait(), timeout=2)
        assert app.state.runtime_started is False
        assert app.state.runtime_lifespan_owner is None
        assert app.state.runtime_lifespan_active is True
        close_release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=2)
        assert start_calls == 1
        assert close_calls == 1
        assert app.state.runtime_started is False
        assert app.state.runtime_lifespan_owner is None
        assert app.state.runtime_lifespan_active is False
        assert "STOP unconfirmed" in caplog.text
    finally:
        close_release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_primary_failure_preserves_secondary_close_note_and_clears_ownership(
    settings, tokens,
):
    close_entered = asyncio.Event()
    close_release = asyncio.Event()
    start_calls = 0
    close_calls = 0

    async def start():
        nonlocal start_calls
        start_calls += 1
        assert runtime_ready(app.state) is False

    async def close():
        nonlocal close_calls
        close_calls += 1
        assert app.state.runtime_started is False
        assert app.state.runtime_lifespan_owner is None
        assert app.state.runtime_lifespan_active is True
        close_entered.set()
        await asyncio.wait_for(close_release.wait(), timeout=2)
        raise RuntimeError("STOP unconfirmed")

    runtime = _autospec_runtime(start, close)
    app = create_app(settings, runtime=runtime)

    async def run_failing_lifespan():
        async with app.router.lifespan_context(app):
            assert runtime_ready(app.state) is True
            raise ValueError("serving failure")

    task = asyncio.create_task(run_failing_lifespan())
    try:
        await asyncio.wait_for(close_entered.wait(), timeout=2)
        assert app.state.runtime_lifespan_owner is None
        assert app.state.runtime_lifespan_active is True
        close_release.set()
        with pytest.raises(ValueError, match="serving failure") as exc_info:
            await asyncio.wait_for(task, timeout=2)
        assert any(
            "Runtime shutdown also failed: RuntimeError" in note
            for note in getattr(exc_info.value, "__notes__", ())
        )
        assert start_calls == 1
        assert close_calls == 1
        assert app.state.runtime_started is False
        assert app.state.runtime_lifespan_owner is None
        assert app.state.runtime_lifespan_active is False
    finally:
        close_release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_uncancelled_lifespan_reports_close_failure(settings, tokens):
    close_calls = 0

    async def start():
        pass

    async def close():
        nonlocal close_calls
        close_calls += 1
        raise RuntimeError("STOP unconfirmed")

    runtime = _autospec_runtime(start, close)
    app = create_app(settings, runtime=runtime)
    with pytest.raises(RuntimeError, match="STOP unconfirmed"):
        async with app.router.lifespan_context(app):
            pass
    assert close_calls == 1
    assert app.state.runtime_started is False
    assert app.state.runtime_lifespan_owner is None
    assert app.state.runtime_lifespan_active is False
