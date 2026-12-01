"""Regression coverage for exceptions crossing the thread/asyncio boundary."""

import asyncio
from threading import Event

import pytest
from desk_robot.memory_worker import OptionalMemoryWriter


def test_stop_iteration_write_failure_is_sanitized_and_pool_reusable():
    writer = OptionalMemoryWriter(1)
    entered, release = Event(), Event()

    def write():
        entered.set()
        assert release.wait(2), "Test did not release write"
        raise StopIteration("private memory payload")

    async def scenario():
        loop_errors = []
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _, context: loop_errors.append(context))
        task = asyncio.create_task(writer.run(write))
        drain = None
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            drain = asyncio.create_task(writer.drain())
            await asyncio.sleep(0)
            assert not drain.done()
            release.set()
            with pytest.raises(
                ValueError, match="^Optional memory write ended unexpectedly$"
            ) as failure:
                await asyncio.wait_for(task, 1)
            assert failure.value.__context__ is None
            assert failure.value.__cause__ is None
            await asyncio.wait_for(drain, 1)
            assert not writer.has_pending()
            await writer.run(lambda: None)
            assert not loop_errors
        finally:
            release.set()
            await asyncio.to_thread(writer.close)
            if drain is not None:
                drain.cancel()
                await asyncio.gather(drain, return_exceptions=True)
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
