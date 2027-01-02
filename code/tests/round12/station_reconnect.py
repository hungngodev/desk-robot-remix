"""Matched station reconnect probe: real serial feed, decoder, and room-cache owner."""
import asyncio
import json
import sys
import threading
import time
from collections import deque
from types import SimpleNamespace

import pytest
from desk_robot import room_station
from desk_robot.multimodal import CameraFrameHub
from desk_robot.runtime import Runtime
from test_room_station import frame


def _line(seq, clock, co2):
    payload = frame(seq=seq, clock=clock)
    payload["readings"]["scd40"]["co2_ppm"] = co2
    return json.dumps(payload).encode() + b"\n"


@pytest.mark.parametrize("reconnect", [False, True], ids=["uninterrupted", "partial-unplug"])
async def test_station_partial_reconnect(reconnect, monkeypatch):
    """Do not join an old USB suffix or re-admit a retired room observation."""
    loop = asyncio.get_running_loop()
    runtime = Runtime.__new__(Runtime)
    runtime._closed = False
    runtime._room_dispatch_lock = threading.Lock()
    runtime._room_dispatch_pending = None
    runtime._room_dispatch_enqueued = False
    runtime._room_connection_epoch = 0
    runtime.room_context_failures = 0
    runtime._room_context_outage_active = False
    runtime._last_room_context_error_log_at = None
    runtime.settings = SimpleNamespace(
        mode="hardware", room_station_context_enabled=True, room_station_consent_generation=1,
    )
    hub = CameraFrameHub(["robot-01"], room_settings=runtime.settings)
    runtime.multimodal = SimpleNamespace(hub=hub)

    first = _line(100, 5000, 630)
    pending = _line(101, 5500, 999)
    fresh = _line(102, 6000, 710)
    split = len(pending) // 2
    opened, lifecycle, observed, disconnect_errors = [], [], [], []
    gate_first, gate_fresh, gate_finish = (threading.Event() for _ in range(3))
    reported, disconnected, stop = (asyncio.Event() for _ in range(3))

    class FakeSerial:
        """Only the transport is synthetic; the decoder and sync machinery are real."""

        def __init__(self, *_args, **kwargs):
            assert kwargs["exclusive"] is True
            self.epoch = len(opened) + 1
            self.ack = None
            self.last_ack = None
            self.buffered = deque()
            if self.epoch == 1:
                actions = [(first, None)]
                if reconnect:
                    actions.extend([(pending[:split], gate_first), (OSError("unplugged"), None)])
                else:
                    actions.extend([(first, gate_first), (fresh, gate_fresh), (b"", gate_finish)])
            else:
                assert reconnect and self.epoch == 2
                # Valid stale JSON and a retired ACK appear before the new ACK.
                # The old partial frame's suffix must never join another epoch.
                self.buffered.extend([pending[split:], opened[0].last_ack, pending])
                actions = [(fresh, gate_fresh), (b"", gate_finish)]
            self.actions = deque(actions)
            opened.append(self)

        def __enter__(self):
            lifecycle.append(("open", self.epoch))
            return self

        def __exit__(self, *_args):
            lifecycle.append(("close", self.epoch))
            return False

        def write(self, request):
            assert request.startswith(b"\nSYNC ") and request.endswith(b"\n")
            self.ack = b"SYNC_ACK " + request[6:-1] + b"\r\n"
            self.last_ack = self.ack
            return len(request)

        def read_until(self, expected, *, size):
            assert expected == b"\n" and size == room_station.MAX_FRAME_BYTES + 1
            if self.buffered:
                return self.buffered.popleft()
            if self.ack is not None:
                ack, self.ack = self.ack, None
                return ack
            chunk, gate = self.actions.popleft()
            if gate is not None:
                assert gate.wait(4), "test transport gate was not released"
            if isinstance(chunk, OSError):
                raise chunk
            return chunk

    def on_observation(observation):
        observed.append(observation)
        runtime._queue_room_observation(loop, observation)
        loop.call_soon_threadsafe(reported.set)

    def on_disconnect():
        lifecycle.append(("disconnect", len(opened)))
        disconnect_errors.append(feed.last_error)
        runtime._on_room_disconnect()
        disconnected.set()

    monkeypatch.setattr(room_station, "require_local_serial_device", lambda _: None)
    monkeypatch.setitem(sys.modules, "serial", SimpleNamespace(Serial=FakeSerial))
    feed = room_station.RoomSerialFeed(
        "/dev/cu.test", on_observation, on_disconnect=on_disconnect,
        scope_provider=runtime._room_acquisition_scope,
    )
    reader = asyncio.create_task(feed.run(stop))
    try:
        await asyncio.wait_for(reported.wait(), 4)
        reported.clear()
        assert [item.seq for item in observed] == [100]
        assert hub.shared_room.seq == 100
        assert hub.admitted_room_stamp()[1] == 0
        assert "630 ppm" in hub.interaction_timeline("robot-01", now=time.monotonic())[0]["content"]
        gate_first.set()

        if reconnect:
            await asyncio.wait_for(disconnected.wait(), 4)
            assert disconnect_errors == ["OSError"]
            assert runtime._room_connection_epoch == 1
            assert hub.shared_room is None and hub.admitted_room_stamp() is None
            # Inject a delayed *real decoded* observation at the same handoff
            # used by the feed, with the immutable old acquisition epoch.
            runtime._queue_room_observation(loop, observed[0])
            assert runtime._room_dispatch_pending is None
            assert hub.interaction_timeline("robot-01", now=time.monotonic()) == []
        else:
            assert not disconnected.is_set() and runtime._room_connection_epoch == 0
        gate_fresh.set()

        await asyncio.wait_for(reported.wait(), 5)
        assert [item.seq for item in observed] == [100, 102]
        epochs = [item.acquisition_connection_epoch for item in observed]
        assert epochs == ([0, 1] if reconnect else [0, 0])
        assert all(item.acquisition_consent_generation == 1 for item in observed)
        assert hub.shared_room.seq == 102
        assert hub.admitted_room_stamp()[1] == int(reconnect)
        assert observed[1].received_at > observed[0].received_at
        content = hub.interaction_timeline("robot-01", now=time.monotonic())[0]["content"]
        assert "710 ppm" in content and "999 ppm" not in content and "630 ppm" not in content
        assert all(
            not (item.motion_authorized or item.charging_authorized or item.person_identified)
            for item in observed
        )
        assert feed.received == 2 and feed.rejected == 1 and feed.callback_failures == 0
        assert runtime.room_context_failures == 0
        print("reconnect", reconnect, "received", [o.seq for o in observed], "epochs", epochs,
              "rejected", feed.rejected)
    finally:
        stop.set()
        gate_first.set()
        gate_fresh.set()
        gate_finish.set()
        await asyncio.wait_for(reader, 5)

    assert hub.shared_room is None
    assert lifecycle == (
        [("open", 1), ("close", 1), ("disconnect", 1),
         ("open", 2), ("close", 2), ("disconnect", 2)]
        if reconnect else [("open", 1), ("close", 1), ("disconnect", 1)]
    )
