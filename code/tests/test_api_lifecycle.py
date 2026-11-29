"""Lifecycle ownership is exclusive through startup, serving and shutdown."""

import asyncio
from types import SimpleNamespace

import pytest
from desk_robot.api_lifecycle import runtime_lifespan, runtime_ready
from starlette.datastructures import State


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["startup", "serving", "shutdown"])
async def test_overlapping_lifespan_does_not_mutate_active_owner(phase):
    state = State()
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def pause_at(current):
        calls.append(current)
        if current == phase and calls.count(current) == 1:
            entered.set()
            await release.wait()

    async def start():
        await pause_at("startup")

    async def close():
        await pause_at("shutdown")

    state.runtime = owner = SimpleNamespace(start=start, close=close)

    async def first_lifespan():
        async with runtime_lifespan(state):
            await pause_at("serving")

    task = asyncio.create_task(first_lifespan())
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        with pytest.raises(RuntimeError, match="Runtime lifespan already active"):
            async with runtime_lifespan(state):
                pytest.fail("Overlapping lifespan admitted")
        assert state.runtime is owner
        assert runtime_ready(state) is (phase == "serving")
        assert calls.count("startup") == 1
        assert calls.count("shutdown") == (phase == "shutdown")
    finally:
        release.set()
        await asyncio.wait_for(task, timeout=1)
    assert calls == ["startup", "serving", "shutdown"]
    assert not runtime_ready(state)


@pytest.mark.asyncio
async def test_factory_is_claimed_before_await_and_released_after_cancellation():
    state = State()
    entered = asyncio.Event()
    calls = []

    async def blocked_factory():
        calls.append("create")
        entered.set()
        await asyncio.Event().wait()

    async def first_lifespan():
        async with runtime_lifespan(state, create_runtime=blocked_factory):
            pytest.fail("Cancelled factory must not serve")

    task = asyncio.create_task(first_lifespan())
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        with pytest.raises(RuntimeError, match="Runtime lifespan already active"):
            async with runtime_lifespan(state, create_runtime=blocked_factory):
                pytest.fail("Overlapping factory admitted")
        assert calls == ["create"]
        assert not runtime_ready(state)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    async def close():
        calls.append("close")

    async def retry_factory():
        calls.append("retry")
        return SimpleNamespace(close=close)

    async with runtime_lifespan(state, create_runtime=retry_factory):
        assert runtime_ready(state)
    assert calls == ["create", "retry", "close"]
    assert not runtime_ready(state)
