"""Exercise Mac owner lifecycle without claiming any physical STOP receipt."""

import asyncio
import gc
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from weakref import ref

import pytest
from desk_robot.api import create_app
from desk_robot.api_lifecycle import runtime_lifespan, runtime_ready
from desk_robot.controller import Coordinator
from desk_robot.multimodal import CameraFrameHub, MultimodalOrchestrator
from desk_robot.room_station import RoomObservation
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


@pytest.mark.asyncio
async def test_app_lifespan_only_loads_credentials_for_the_claimed_owner(settings, monkeypatch):
    current_tokens = ("a" * 32, "b" * 32)
    next_tokens = ("c" * 32, "d" * 32)
    credentials = Mock(return_value=current_tokens)
    owner = SimpleNamespace(start=AsyncMock(), close=AsyncMock())
    replacement = SimpleNamespace(start=AsyncMock(), close=AsyncMock())
    factory = AsyncMock(side_effect=[owner, replacement])
    monkeypatch.setattr("desk_robot.api.api_credentials", credentials)
    monkeypatch.setattr(Runtime, "create", staticmethod(factory))
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        assert app.state.runtime is owner and runtime_ready(app.state)
        credentials.return_value = next_tokens
        with pytest.raises(RuntimeError, match="Runtime lifespan already active"):
            async with app.router.lifespan_context(app):
                pytest.fail("Overlapping runtime was admitted")
        credentials.assert_called_once_with(settings)
        factory.assert_awaited_once_with(settings)
        assert (app.state.operator_token, app.state.tool_token) == current_tokens
        assert app.state.runtime is owner and runtime_ready(app.state)
        owner.start.assert_awaited_once()
        owner.close.assert_not_awaited()
    owner.close.assert_awaited_once()

    credentials.side_effect = ValueError("invalid synthetic credentials")
    with pytest.raises(ValueError, match="invalid synthetic credentials"):
        async with app.router.lifespan_context(app):
            pytest.fail("Invalid credentials admitted a runtime")
    factory.assert_awaited_once_with(settings)
    assert not runtime_ready(app.state) and not app.state.runtime_lifespan_active
    assert (app.state.operator_token, app.state.tool_token) == current_tokens
    owner.close.assert_awaited_once()

    credentials.side_effect = None
    async with app.router.lifespan_context(app):
        assert app.state.runtime is replacement and runtime_ready(app.state)
        assert (app.state.operator_token, app.state.tool_token) == next_tokens
        replacement.start.assert_awaited_once()
    replacement.close.assert_awaited_once()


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


def test_room_listener_registration_recovers_after_failed_camera_startup(settings, monkeypatch):
    # Exercise the real consent policy without opening any devices.
    settings.mode = "hardware"
    settings.room_station_context_enabled = True
    live = CameraFrameHub(["robot-01"], room_settings=settings)
    live.remember_room(RoomObservation(
        seq=1, at_ms=100, received_at=time.monotonic(), readings={}, summary="current",
    ))
    assert live.shared_room is not None

    def fail_pool(**kwargs):
        raise RuntimeError("JPEG pool unavailable")

    # A failed constructor has registered a hub but cannot return an owner to close it.
    with monkeypatch.context() as patch:
        patch.setattr("desk_robot.multimodal.ThreadPoolExecutor", fail_pool)
        for _ in range(3):
            with pytest.raises(RuntimeError, match="JPEG pool unavailable"):
                MultimodalOrchestrator(settings, {}, None, asyncio.Lock())
    gc.collect()

    replacement = CameraFrameHub(["robot-02"], room_settings=settings)
    assert len(settings._room_revocation_listeners) == 2
    replacement.close()
    settings.room_station_context_enabled = False
    # Inspect the cache directly so a lazy read cannot mask a lost subscription.
    assert live._shared_room is None
    live.close()
    assert not settings._room_revocation_listeners


@pytest.mark.asyncio
async def test_lifespan_replacement_detaches_only_retired_room_consent_listener(
    settings, tokens, monkeypatch,
):
    observer = Mock()
    settings._room_revocation_listeners.append(ref(observer))

    async def create(shared_settings):
        # The app reuses settings across real lifespan entries. Stub out
        # all device work, but retain Runtime.close and the actual room hub.
        assert shared_settings is settings
        owner = _runtime_with_cleanup()
        owner.settings = shared_settings
        owner.multimodal = MultimodalOrchestrator(settings, {}, None, asyncio.Lock())
        return owner

    monkeypatch.setattr(Runtime, "create", staticmethod(create))
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        retired = app.state.runtime
        retired_hub = retired.multimodal.hub
        retired_sync = Mock(wraps=retired_hub._sync_room_consent)
        monkeypatch.setattr(retired_hub, "_sync_room_consent", retired_sync)

    assert retired.process_shutdown_confirmed is True

    async with app.router.lifespan_context(app):
        current = app.state.runtime
        assert current is not retired
        hub = current.multimodal.hub
        live_sync = Mock(wraps=hub._sync_room_consent)
        monkeypatch.setattr(hub, "_sync_room_consent", live_sync)
        settings.room_station_context_enabled = True
        settings.room_station_context_enabled = False
        retired_sync.assert_not_called()
        live_sync.assert_called_once_with()
        observer.assert_called_once_with(settings)

    # Repeated close must not disturb the unrelated listener either.
    hub.close()
    assert [entry() for entry in settings._room_revocation_listeners] == [observer]


@pytest.mark.asyncio
async def test_shutdown_waits_for_cancelled_voice_dispatch_before_replacement(fleet):
    runtime = _runtime_with_cleanup()
    runtime.settings = fleet
    coordinator = runtime.coordinator = Coordinator(fleet, {}, None)
    state = State({"runtime": runtime})
    robot_id = fleet.robots[0].id
    fleet.robots[0].motion_enabled = True
    started, cleanup, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def preflight(_robot_id):
        started.set()
        try:
            await asyncio.Future()
        finally:
            cleanup.set()
            await release.wait()

    try:
        with pytest.raises(TimeoutError, match="Coordinator shutdown unconfirmed"):
            async with runtime_lifespan(state):
                await coordinator.operator_arm(robot_id)
                coordinator.set_voice_state(active_robots={robot_id})
                request = coordinator.defer_motion(
                    robot_id, "manual", submit_fn=lambda: pytest.fail("Unexpected submission"),
                )
                coordinator._hardware_preflight = preflight
                await runtime._on_voice_interrupt(robot_id, "speech_end")
                await asyncio.wait_for(started.wait(), 1)
                dispatcher = coordinator._deferred_dispatch_task
                coordinator.set_voice_state(active_robots={robot_id})
                await asyncio.wait_for(cleanup.wait(), 1)

        assert not runtime.process_shutdown_confirmed
        assert not dispatcher.done() and dispatcher.cancelling() == 1
        assert not coordinator.shutdown_stop_failures
        with pytest.raises(RuntimeError, match="shutdown remains unconfirmed"):
            async with runtime_lifespan(state):
                pytest.fail("The old dispatcher is still in cleanup")
    finally:
        release.set()

    await runtime.close()
    assert runtime.process_shutdown_confirmed
    assert dispatcher.cancelled() and request.state == "discarded"
    assert not coordinator.jobs and not coordinator.permits
    runtime.pet.close.assert_awaited_once()
    runtime.conversation.stop.assert_awaited_once()
    runtime.client.aclose.assert_awaited_once()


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
