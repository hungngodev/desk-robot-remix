"""S13: a replayed old CAP fault cannot erase a newer healthy counter."""

from copy import deepcopy

import pytest
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
from desk_robot.virtual_desk import VirtualDeskHead
from test_phase7_virtual_sessions import _make_settings

RID = "robot-01"


@pytest.mark.parametrize(
    "replay", ["valid-cache", "actual-recovery", "invalid-cache"],
)
async def test_old_cap_fault_cannot_mask_second_contact(tmp_path, monkeypatch, replay):
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    rt = await Runtime.create(settings, chat=SimulatedChat(), speaker=SimulatedSpeaker())
    pet, memory = rt.pet, rt.memory
    state = pet.states[RID]
    head = rt.coordinator.heads[RID]
    assert isinstance(head, VirtualDeskHead)
    original_status = head.status
    state.enabled, state.quiet = True, True
    generation = state.generation
    raw = {}
    reads = []
    snapshots = {}
    trace = []

    async def fixture_status():
        reads.append(deepcopy(raw))
        return deepcopy(raw)

    monkeypatch.setattr(head, "status", fixture_status)

    async def fresh(name, mask, valid, count):
        nonlocal raw
        # The virtual renderer/safety/boot source is actual; only the absent
        # optional CAP fields are a synthetic WROOM-schema fixture.
        raw = await original_status()
        raw["extras"] = {
            "mask": 0, "bumper": False, "bumps": 0, "reed": False, "reed_count": 0,
            "pir": False, "pir_count": 0, "cap": mask, "cap_ok": valid, "cap_events": count,
        }
        snapshots[name] = deepcopy(raw)
        await consume(name)

    async def consume(name):
        await pet._touch_from_body(RID, generation)
        rows = [m for m in memory.recent(RID) if m.kind == "petting_zone"]
        trace.append((
            name, raw["extras"]["cap_ok"], raw["extras"]["cap_events"], state.last_cap_events,
            len(rows), sorted(m.summary for m in rows),
        ))

    async def cached(name, source):
        nonlocal raw
        raw = deepcopy(snapshots[source])
        assert raw["imu"]["boot_id"] == head.world.body_boot
        await consume(name)

    try:
        await fresh("baseline", 0, True, 8)
        await fresh("old-real-fault", 0, False, 8)
        await fresh("recovered", 0, True, 8)
        await fresh("first-tap", 1, True, 9)
        await fresh("first-release", 0, True, 9)
        first_ids = {m.event_id for m in memory.recent(RID) if m.kind == "petting_zone"}
        assert len(first_ids) == 1 and state.last_cap_events == 9
        if replay == "valid-cache":
            await cached("cache-valid", "baseline")
        elif replay == "actual-recovery":
            # A genuinely new same-count fault leaves no known contact before
            # a fresh recovery baseline, then a separately counting new tap.
            await fresh("new-real-fault", 0, False, 9)
            await fresh("new-recovery", 0, True, 9)
        else:
            await cached("cache-invalid", "old-real-fault")
        assert {m.event_id for m in memory.recent(RID) if m.kind == "petting_zone"} == first_ids
        # The second tap is a new sensor edge after valid release, not a
        # guessed event during an outage, and has a strictly higher count.
        await fresh("second-tap", 2, True, 10)
        second_ids = {m.event_id for m in memory.recent(RID) if m.kind == "petting_zone"}
        await cached("second-repeat", "second-tap")
        await fresh("second-release", 0, True, 10)
        ids = {m.event_id for m in memory.recent(RID) if m.kind == "petting_zone"}
        assert state.last_cap_events == 10 and first_ids <= ids
        assert len(reads) == len(trace) and not rt.coordinator.has_motion_authority(RID)
        assert not rt.conversation.speaker.spoken
        print("S13_COUNTER", replay, trace)
        assert ids == second_ids and len(ids) == 2
    finally:
        state.enabled = False
        await rt.close()
