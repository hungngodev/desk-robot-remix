import asyncio
import inspect

import pytest
from desk_robot.operations import bounded_head_reply


@pytest.mark.asyncio
@pytest.mark.parametrize("seconds", [float("nan"), float("inf"), -1, 0, True, 10**400, "1"])
async def test_invalid_timeout_rejects_completed_reply(seconds):
    receipt = asyncio.get_running_loop().create_future()
    receipt.set_result({"ok": True})
    with pytest.raises(TimeoutError, match="Receipt expired"):
        await bounded_head_reply(receipt, seconds=seconds, timeout_message="Receipt expired")


@pytest.mark.asyncio
async def test_invalid_timeout_closes_unscheduled_coroutine():
    async def reply():
        pytest.fail("Expired operation must not start")

    request = reply()
    try:
        with pytest.raises(TimeoutError, match="Receipt expired"):
            await bounded_head_reply(request, seconds=0, timeout_message="Receipt expired")
        assert inspect.getcoroutinestate(request) == inspect.CORO_CLOSED
    finally:
        request.close()


@pytest.mark.asyncio
async def test_invalid_timeout_cancels_existing_pending_future():
    receipt = asyncio.get_running_loop().create_future()
    with pytest.raises(TimeoutError, match="Receipt expired"):
        await bounded_head_reply(receipt, seconds=-1, timeout_message="Receipt expired")
    assert receipt.cancelled()


@pytest.mark.asyncio
async def test_positive_timeout_preserves_completed_reply():
    receipt = asyncio.get_running_loop().create_future()
    receipt.set_result({"ok": True})
    assert await bounded_head_reply(receipt, seconds=1, timeout_message="Receipt expired") == {
        "ok": True,
    }
