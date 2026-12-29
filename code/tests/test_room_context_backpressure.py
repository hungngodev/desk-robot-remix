"""Latest-only shared room context cannot monopolize the realtime Mac loop."""
from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from desk_robot.multimodal import CameraFrameHub
from desk_robot.room_station import RoomObservation
from desk_robot.runtime import Runtime


class QueuedLoop:
    def __init__(self):
        self.callbacks = []

    def call_soon_threadsafe(self, callback):
        self.callbacks.append(callback)


def make_runtime():
    runtime = Runtime.__new__(Runtime)
    runtime._room_dispatch_lock = threading.Lock()
    runtime._room_dispatch_pending = None
    runtime._room_dispatch_enqueued = False
    runtime._closed = False
    delivered = []
    runtime.settings = SimpleNamespace(room_station_context_enabled=True)
    runtime.multimodal = SimpleNamespace(
        hub=SimpleNamespace(
            remember_room=lambda observation, **kwargs: delivered.append(observation),
        ),
    )
    return runtime, delivered


def room(seq):
    return RoomObservation(
        seq=seq, at_ms=seq, received_at=float(seq),
        readings={}, summary=f"Room sample {seq}",
    )


def test_room_usb_burst_schedules_one_callback_and_retains_freshest():
    runtime, delivered = make_runtime()
    loop = QueuedLoop()

    def producer():
        for seq in range(1000):
            runtime._queue_room_observation(loop, room(seq))

    worker = threading.Thread(target=producer)
    worker.start()
    worker.join(timeout=2)
    assert not worker.is_alive()
    # Enqueueing 1000 replaceable environmental samples must never enqueue
    # 1000 event loop callbacks ahead of the human voice owner.
    assert len(loop.callbacks) == 1
    assert delivered == []
    loop.callbacks.pop()()
    assert [item.seq for item in delivered] == [999]
    assert runtime._room_dispatch_pending is None
    assert runtime._room_dispatch_enqueued is False

    runtime._queue_room_observation(loop, room(1000))
    assert len(loop.callbacks) == 1
    loop.callbacks.pop()()
    assert [item.seq for item in delivered] == [999, 1000]


def test_room_callback_pending_at_shutdown_cannot_publish_late_evidence():
    runtime, delivered = make_runtime()
    loop = QueuedLoop()
    runtime._queue_room_observation(loop, room(1))
    runtime._closed = True
    runtime._room_dispatch_pending = None  # Runtime.close clears queued data.
    loop.callbacks.pop()()
    runtime._queue_room_observation(loop, room(2))
    assert delivered == []
    assert not loop.callbacks
    assert runtime._room_dispatch_pending is None


def test_closing_loop_clears_pending_usb_observation_and_fails_closed():
    runtime, _ = make_runtime()

    class ClosingLoop:
        def call_soon_threadsafe(self, callback):
            runtime._closed = True
            raise RuntimeError("Event loop is closed")

    runtime._queue_room_observation(ClosingLoop(), room(1))
    assert runtime._room_dispatch_pending is None
    assert runtime._room_dispatch_enqueued is False


def test_unexpected_live_loop_scheduling_failure_is_not_suppressed():
    runtime, _ = make_runtime()

    class BrokenLoop:
        def call_soon_threadsafe(self, callback):
            raise RuntimeError("Not a normal shutdown")

    with pytest.raises(RuntimeError, match="Not a normal shutdown"):
        runtime._queue_room_observation(BrokenLoop(), room(1))
    assert runtime._room_dispatch_pending is None
    assert runtime._room_dispatch_enqueued is False


def test_pending_room_report_is_not_regranted_after_consent_cycle(settings):
    """The async USB handoff carries the grant that admitted each report."""
    runtime, delivered = make_runtime()
    runtime.settings = settings
    loop = QueuedLoop()

    settings.room_station_context_enabled = True
    first_generation = settings.room_station_consent_generation
    runtime._queue_room_observation(loop, room(1))
    settings.room_station_context_enabled = False
    settings.room_station_context_enabled = True
    assert settings.room_station_consent_generation == first_generation + 1
    loop.callbacks.pop()()
    assert delivered == []

    # A new real report under the new grant is still accepted normally.
    runtime._queue_room_observation(loop, room(2))
    loop.callbacks.pop()()
    assert [observation.seq for observation in delivered] == [2]

    # Sampling the USB feed while context is OFF cannot pre-authorize delivery
    # when a human grants sharing later.
    settings.room_station_context_enabled = False
    runtime._queue_room_observation(loop, room(3))
    assert not loop.callbacks
    settings.room_station_context_enabled = True
    assert [observation.seq for observation in delivered] == [2]

    runtime._queue_room_observation(loop, room(4))
    loop.callbacks.pop()()
    assert [observation.seq for observation in delivered] == [2, 4]
    assert runtime._room_dispatch_pending is None


def test_room_grant_changes_mid_usb_queue_snapshot_are_rejected():
    """Consent cannot flip while a serial thread samples its grant identity."""
    runtime, delivered = make_runtime()
    loop = QueuedLoop()

    class Settings:
        generation = 0
        switched = False

        @property
        def room_station_consent_generation(self):
            return self.generation

        @property
        def room_station_context_enabled(self):
            if not self.switched:
                # Deterministically simulate ON -> OFF -> ON after the
                # first generation read and before the permission read.
                self.switched = True
                self.generation += 1
            return True

    runtime.settings = Settings()
    runtime._queue_room_observation(loop, room(1))
    assert not loop.callbacks
    assert delivered == []

    # A subsequent sample captured entirely under the new grant is valid.
    runtime._queue_room_observation(loop, room(2))
    loop.callbacks.pop()()
    assert [observation.seq for observation in delivered] == [2]


@pytest.mark.parametrize("boundary", ["runtime", "hub"])
@pytest.mark.parametrize("change", ["consent", "disconnect"])
def test_room_delivery_preserves_original_epochs(monkeypatch, boundary, change):
    runtime, _ = make_runtime()
    runtime.settings = SimpleNamespace(
        mode="hardware", room_station_context_enabled=True,
        room_station_consent_generation=0,
    )
    hub = CameraFrameHub(["robot-01", "robot-02"], room_settings=runtime.settings)
    runtime.multimodal = SimpleNamespace(hub=hub)
    loop = QueuedLoop()

    runtime._queue_room_observation(loop, room(1))
    target, name = (
        (runtime, "_on_room_observation") if boundary == "runtime"
        else (hub, "remember_room")
    )
    original = getattr(target, name)

    def interrupt_delivery(observation, **kwargs):
        if change == "consent":
            runtime.settings.room_station_context_enabled = False
            runtime.settings.room_station_consent_generation += 1
            runtime.settings.room_station_context_enabled = True
        else:
            runtime._on_room_disconnect()
        original(observation, **kwargs)

    monkeypatch.setattr(target, name, interrupt_delivery)
    loop.callbacks.pop()()
    assert hub.shared_room is None
    monkeypatch.setattr(target, name, original)
    runtime._queue_room_observation(loop, room(2))
    loop.callbacks.pop()()
    assert hub.shared_room.seq == 2


@pytest.mark.parametrize("cleared", [False, True])
def test_room_outage_requires_a_new_admitted_stamp(monkeypatch, cleared):
    runtime, _ = make_runtime()
    runtime.settings = SimpleNamespace(
        mode="hardware", room_station_context_enabled=True, room_station_consent_generation=1,
    )
    hub = CameraFrameHub(["robot-01"], room_settings=runtime.settings)
    runtime.multimodal = SimpleNamespace(hub=hub)
    loop = QueuedLoop()
    now = time.monotonic()

    def deliver(sample):
        runtime._queue_room_observation(loop, sample)
        loop.callbacks.pop()()

    def fail(*args, **kwargs):
        raise RuntimeError("private room reading")

    first = replace(room(1), received_at=now - 2)
    fresh = replace(room(2), received_at=now - 1)
    deliver(first)
    with monkeypatch.context() as patch:
        patch.setattr(hub, "remember_room", fail)
        deliver(fresh)
    assert runtime._room_context_outage_active
    deliver(first)  # Equal timestamp: the prior stamp is not a new acceptance.
    assert runtime._room_context_outage_active
    deliver(fresh)
    assert not runtime._room_context_outage_active

    invalidate = hub.invalidate_room

    def interrupted_disconnect(*, epoch):
        if cleared:
            invalidate(epoch=epoch)
        raise RuntimeError("private room reading")

    runtime._queue_room_observation(loop, fresh)
    monkeypatch.setattr(hub, "invalidate_room", interrupted_disconnect)
    runtime._on_room_disconnect()
    loop.callbacks.pop()()
    assert runtime.room_context_failures == 2
    assert runtime._room_context_outage_active
    assert hub.shared_room is None
    assert hub.admitted_room_stamp() is None
    assert hub.interaction_timeline("robot-01", now) == []
    hub.remember_room(fresh, epoch=0)
    assert hub.admitted_room_stamp() is None

    runtime._queue_room_observation(loop, fresh)
    runtime.settings.room_station_consent_generation += 1
    loop.callbacks.pop()()  # A regrant cannot recover using the previous grant.
    assert runtime._room_context_outage_active
    assert hub.admitted_room_stamp() is None
    deliver(replace(room(3), received_at=now - 30))
    assert runtime._room_context_outage_active
    deliver(replace(room(4), received_at=now))
    assert hub.admitted_room_stamp() == (now, 1)
    assert not runtime._room_context_outage_active


async def test_failed_room_invalidation_does_not_mask_terminal_exit(monkeypatch, caplog):
    runtime, _ = make_runtime()

    def fail(**kwargs):
        raise RuntimeError("private room reading")

    monkeypatch.setattr(runtime.multimodal.hub, "invalidate_room", fail, raising=False)
    escalations = []
    runtime._on_service_done = lambda label, task: escalations.append((label, task))
    task = runtime._room_task = asyncio.get_running_loop().create_future()
    task.set_result(None)
    runtime._on_optional_room_service_done(task)
    assert runtime._room_task is None
    assert runtime.room_context_failures == 1
    assert "private room reading" not in caplog.text
    assert not escalations and runtime.room_station_degraded
    assert runtime.room_station_last_error == "stopped"


def test_room_disabled_flood_never_schedules_dispatch():
    runtime, delivered = make_runtime()
    loop = QueuedLoop()
    runtime.settings.room_station_context_enabled = False
    for seq in range(1000):
        runtime._queue_room_observation(loop, room(seq))
        assert not loop.callbacks
    assert runtime._room_dispatch_pending is None
    assert runtime._room_dispatch_enqueued is False

    runtime.settings.room_station_context_enabled = True
    runtime._queue_room_observation(loop, room(1000))
    assert len(loop.callbacks) == 1
    runtime.settings.room_station_context_enabled = False
    runtime._queue_room_observation(loop, room(1001))
    assert runtime._room_dispatch_pending is None
    runtime.settings.room_station_context_enabled = True
    runtime._queue_room_observation(loop, room(1002))
    assert len(loop.callbacks) == 1
    loop.callbacks.pop()()
    assert [item.seq for item in delivered] == [1002]


@pytest.mark.parametrize("transition", [
    "repeat", "new", "malformed_repeat", "expired_repeat",
    "invalid", "all_invalid", "malformed_invalid", "invalid_after_new", "recovery_after_invalid",
])
@pytest.mark.parametrize("sleep", [False, True])
def test_pending_room_cue_respects_coalesced_conversion_deadline(
    monkeypatch, transition, sleep,
):
    # Feed real decoded observations to the Runtime's latest-only queue.
    # The earlier cue still owns its conversion, even after a newer one lands.
    import json

    import desk_robot.multimodal as mm
    from desk_robot.room_station import SENSORS, STATION, RoomStationDecoder, fresh_room_summary

    runtime, _ = make_runtime()
    runtime.settings = SimpleNamespace(
        mode="hardware", room_station_context_enabled=True, room_station_consent_generation=7,
    )
    robot_id = "robot-01"
    hub = CameraFrameHub([robot_id], room_settings=runtime.settings)
    runtime.multimodal = SimpleNamespace(hub=hub)
    loop = QueuedLoop()
    decoder = RoomStationDecoder()
    clocks = [100.0, 200.0]
    monkeypatch.setattr(mm, "time", SimpleNamespace(monotonic=lambda: clocks[0]))
    monkeypatch.setattr(mm, "continuous_monotonic", lambda: clocks[1])

    def queue(seq, tick, sample, *, delay=0, malformed=False, invalid=False, all_invalid=False):
        readings = {sensor: {"valid": False} for sensor in SENSORS}
        if not all_invalid:
            readings["scd40"] = {
                "valid": True, "sample_ms": tick, "co2_ppm": 620,
                "temp_c": 25, "humidity_pct": 40,
            }
        if not invalid and not all_invalid:
            readings["bme688"] = {
                "valid": True, "sample_ms": sample, "temp_c": 24, "humidity_pct": 44,
                "pressure_pa": 100830, "gas_ohms": 35000,
            }
        if malformed:
            readings["amg8833"] = {"valid": True, "sample_ms": tick, "pixels_c": []}
        observation = decoder.accept(
            json.dumps({
                "v": 1, "station": STATION, "seq": seq, "at_ms": tick, "readings": readings,
            }),
            now=clocks[0], continuous_now=clocks[1], transport_delay_ms=delay,
        )
        runtime._queue_room_observation(loop, replace(
            observation, acquisition_consent_generation=7, acquisition_connection_epoch=0,
        ))
        assert len(loop.callbacks) == 1
        return observation

    def cue():
        items, stamp = hub.interaction_timeline_with_room_stamp(robot_id, clocks[0])
        assert stamp is not None
        summary = next(item["content"] for item in items if item["channel"] == "room_station")
        assert "BME688 24.0 C" in summary
        pending = hub.room_cue(stamp, summary)
        assert pending is not None and pending()
        return pending

    first = queue(1, 1000, 1000)
    loop.callbacks.pop()()
    hub.notify(robot_id, "touch_tap", clocks[0])
    pending = cue()
    detached = hub.shared_room
    detached.readings["bme688"]["temp_c"] = 84
    assert hub.shared_room.readings["bme688"]["temp_c"] == 24

    if transition in {
        "invalid", "all_invalid", "malformed_invalid",
        "invalid_after_new", "recovery_after_invalid",
    }:
        clocks[:] = [100.8, 201.0] if sleep else [101.0, 201.0]
        if transition == "malformed_invalid":
            with pytest.raises(ValueError, match="64 thermal values"):
                queue(2, 2000, 1000, invalid=True, malformed=True)
            assert pending() and not loop.callbacks
            return

        queue(
            2, 2000, 2000, invalid=transition in {"invalid", "recovery_after_invalid"},
            all_invalid=transition == "all_invalid",
        )
        if transition in {"invalid_after_new", "recovery_after_invalid"}:
            # Either the newer healthy conversion or the recovery is coalesced.
            clocks[:] = [101.2, 201.5] if sleep else [101.5, 201.5]
            queue(3, 2500, 2500, invalid=transition == "invalid_after_new")
        assert hub.shared_room.seq == 1 and len(loop.callbacks) == 1
        assert not pending()  # Producer invalidation already retired captured evidence.
        assert first.readings["bme688"]["valid"] and first.sensor_revoked_acquisitions_ms == {}
        assert first.sensor_deadlines["bme688"] == 103  # Old diagnostics stay detached.
        old_summary = fresh_room_summary(first, now=clocks[0], continuous_now=clocks[1])
        if transition == "all_invalid":
            assert old_summary is None
        else:
            assert old_summary is not None and "CO2 620 ppm" in old_summary
            assert "BME688" not in old_summary

        loop.callbacks.pop()()
        assert not pending()  # A fresh recovery never revives the old conversion.
        items, _ = hub.interaction_timeline_with_room_stamp(robot_id, clocks[0])
        assert any(item["kind"] == "touch_tap" for item in items)
        summary = next((item["content"] for item in items if item["channel"] == "room_station"), "")
        assert ("CO2 620 ppm" in summary) is (transition != "all_invalid")
        assert ("BME688" in summary) is (transition == "recovery_after_invalid")
        return

    if transition == "expired_repeat":
        clocks[:] = [102.0, 202.0]
        expired = queue(2, 3000, 1000, delay=2000)
        assert not expired.readings["bme688"]["valid"]
        assert not pending()  # Even before the event-loop callback runs.
        clocks[:] = [102.2, 202.2]
        queue(3, 3200, 3200, delay=200)
        loop.callbacks.pop()()
        cue()
        assert not pending()
        return

    clocks[:] = [101.0, 201.0]
    if transition == "malformed_repeat":
        with pytest.raises(ValueError, match="64 thermal values"):
            queue(2, 2000, 1000, delay=1000, malformed=True)
        second = queue(2, 2000, 1000)
    else:
        second = queue(2, 2000, 1000 if transition == "repeat" else 2000, delay=1000)
    assert second.sensor_deadlines["bme688"] == (102 if transition == "repeat" else 103)

    clocks[:] = [101.9, 201.9]
    queue(3, 2900, 2900, delay=900)
    loop.callbacks.pop()()
    assert hub.shared_room.seq == 3  # Receipt 2 did not reach the hub.
    assert first.sensor_deadlines["bme688"] == 103  # Receipt diagnostics remain snapshots.

    clocks[:] = [101.95 if sleep else 102.0, 202.0]
    assert pending()  # Inclusive bound.
    clocks[:] = [101.95 if sleep else 102.01, 202.01]
    assert pending() is (transition != "repeat")
    cue()
