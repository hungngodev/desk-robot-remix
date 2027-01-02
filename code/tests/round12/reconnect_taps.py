"""S13: independent station connection epochs and WROOM tap accounting."""
import asyncio
import json
import time
from dataclasses import replace

import pytest
from desk_robot.room_station import RoomStationDecoder
from desk_robot.runtime import Runtime
from desk_robot.simulator import (
    SimulatedChat,
    SimulatedHead,
    SimulatedScene,
    SimulatedSpeaker,
    SimulationVision,
)
from desk_robot.sleep_clock import continuous_monotonic
from test_phase7_virtual_sessions import _make_settings
from test_room_station import frame

RID = "robot-01"


@pytest.mark.parametrize("second_tap", [False, True], ids=["one", "two"])
async def test_taps_across_room_reconnect(tmp_path, second_tap):
    settings = _make_settings(tmp_path)
    # Exercise actual hardware-host reducers with simulated adapters only.
    # Do not start the physical transport tasks or open a serial port.
    settings.virtual_interactive = False
    settings.mode = "hardware"
    settings.robot(RID).device_id = ""  # No native voice device is configured in this fixture.
    settings.room_station_port = "/dev/cu.usbmodemTEST"
    settings.room_station_enabled = True
    settings.room_station_context_enabled = True
    settings.pet_autostart_enabled = False
    settings.fleet_text_sharing_enabled = False
    head = SimulatedHead(RID)
    speaker = SimulatedSpeaker(confirm_playback=True)
    rt = Runtime(settings, heads={RID: head}, chat=SimulatedChat(), speaker=speaker,
                 scene=SimulatedScene(), vision=SimulationVision())
    pet, visual = rt.pet, rt.multimodal
    hub = visual.hub
    state = pet.states[RID]
    state.enabled = True
    # No acoustic VAD or autonomous model inference is under test.
    assert not pet.voice_monitor_ready
    generation = state.generation
    loop = asyncio.get_running_loop()
    body = await head.status()

    async def tap_counter(count):
        body["touch"] = {
            "active": False, "count": count, "tap_count": count,
            "double_count": 0, "hold_count": 0,
        }
        body["imu"] = {"boot_id": 10}
        body["side_ranges"] = {"boot_id": 10}
        head.replay_body_status(body)
        await pet._touch_from_body(RID, generation)

    def taps():
        return [
            row for row in hub.recent_events(RID, time.monotonic())
            if row["kind"] == "touch_tap"
        ]

    def persisted_taps():
        return sorted(
            row.event_id for row in rt.memory.recent(RID) if row.kind == "touch_tap"
        )

    def station(decoder, seq, sensor_clock, scope, co2):
        packet = frame(seq=seq, clock=sensor_clock)
        packet["readings"]["scd40"]["co2_ppm"] = co2
        decoded = decoder.accept(json.dumps(packet), now=time.monotonic(),
                                 continuous_now=continuous_monotonic())
        return replace(decoded, acquisition_consent_generation=scope[0],
                       acquisition_connection_epoch=scope[1])

    async def settle_station(sample):
        rt._queue_room_observation(loop, sample)
        await asyncio.sleep(0)

    async def finish_camera_burst():
        task = visual._sensor_tasks.get(RID)
        if task is not None:
            await asyncio.wait_for(asyncio.shield(task), 3.0)

    try:
        old_scope = rt._room_acquisition_scope()
        old_decoder = RoomStationDecoder()
        first = station(old_decoder, 1, 1000, old_scope, 630)
        await settle_station(first)
        assert hub.admitted_room_stamp() == (first.received_at, old_scope[1])
        assert hub.shared_room.readings["scd40"]["co2_ppm"] == 630
        await tap_counter(0)
        assert not taps() and not persisted_taps()
        await tap_counter(1)
        first_taps = persisted_taps()
        assert len(first_taps) == 1 and len(taps()) == 1
        # Audio input is an external report, not evidence of a detected tap.
        await pet.observe_sound_event(RID, "sound_clap", description="Synthetic impact report")
        await finish_camera_burst()
        timeline = hub.interaction_timeline(RID, time.monotonic(), limit=16)
        camera = [row for row in timeline if row["channel"] == "camera"]
        sound = [row for row in timeline if row["kind"] == "sound_clap"]
        assert camera and camera[0]["trigger_kind"] == "touch_tap"
        assert len(sound) == 1 and sound[0]["source"] == "external_sound_report"
        assert all(not row["physical_action_verified"] for row in [*camera, *sound])
        assert len(persisted_taps()) == 1 and sum(row.get("count", 1) for row in taps()) == 1
        first_generation = hub._generation[RID]

        # Wait out the documented touch-burst window before the next new edge.
        # Camera capture is synthetic and completed, not a claimed physical observation.
        await asyncio.sleep(0.55)
        pending = station(old_decoder, 2, 1500, old_scope, 900)
        rt._queue_room_observation(loop, pending)
        assert rt._room_dispatch_pending is not None
        rt._on_room_disconnect()
        await asyncio.sleep(0)
        assert hub.shared_room is None and hub.admitted_room_stamp() is None
        assert rt._room_acquisition_scope()[1] == old_scope[1] + 1
        assert hub._generation[RID] == first_generation
        # A queued pre-disconnect acquisition cannot be relabelled on reconnect.
        await settle_station(pending)
        assert hub.shared_room is None
        await tap_counter(1)
        assert persisted_taps() == first_taps
        assert sum(row.get("count", 1) for row in taps()) == 1

        fresh_scope = rt._room_acquisition_scope()
        new = station(RoomStationDecoder(), 1, 1000, fresh_scope, 710)
        await settle_station(new)
        assert hub.admitted_room_stamp() == (new.received_at, fresh_scope[1])
        assert hub.shared_room.readings["scd40"]["co2_ppm"] == 710
        await settle_station(pending)
        assert hub.admitted_room_stamp() == (new.received_at, fresh_scope[1])
        assert hub._generation[RID] == first_generation

        # Only this independent WROOM counter increment differs between the arms.
        count = 2 if second_tap else 1
        await tap_counter(count)
        await tap_counter(count)  # exact replay must not count twice
        await finish_camera_burst()
        rows = persisted_taps()
        assert set(first_taps) <= set(rows) and len(rows) == count
        assert len(taps()) == count and sum(row.get("count", 1) for row in taps()) == count
        assert state.last_touch_boot_id == 10 and state.last_touch_count == count
        assert state.last_touch_events["tap_count"] == count
        timeline = hub.interaction_timeline(RID, time.monotonic(), limit=16)
        room, = [row for row in timeline if row["channel"] == "room_station"]
        assert room["station_seq"] == 1 and "710 ppm" in room["content"]
        assert not room["identity_verified"] and room["shared_not_robot_eyewitness"]
        assert len([row for row in timeline if row["kind"] == "touch_tap"]) == count
        assert not rt.coordinator.has_motion_authority(RID) and not speaker.spoken
        assert not head.armed
        print("taps", count, "stored IDs", len(rows), "WROOM cues", taps(),
              "station epochs", old_scope[1], fresh_scope[1], "room", room["content"],
              "camera rows", len(camera), "sound rows", len(sound))
    finally:
        state.enabled = False
        await rt.close()
    assert rt.process_shutdown_confirmed
