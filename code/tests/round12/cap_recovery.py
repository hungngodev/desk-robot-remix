"""S13: a replayed old CAP fault cannot erase a newer healthy counter."""

from copy import deepcopy

import pytest
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
from desk_robot.virtual_desk import VirtualDeskHead
from test_phase7_virtual_sessions import _make_settings

RID = "robot-01"


@pytest.mark.parametrize(
    "replay", ["valid-cache", "actual-recovery", "invalid-cache",
               "wrap-stale", "wrap-current"],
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

    def ids():
        return {m.event_id for m in memory.recent(RID) if m.kind == "petting_zone"}

    try:
        # Same boot. A genuine outage preserves the counter in BodyControl.
        wrap = replay.startswith("wrap-")
        before, first, second = (0xffffffff, 0, 1) if wrap else (8, 9, 10)
        await fresh("baseline", 0, True, before)
        await fresh("old-real-fault", 0, False, before)
        await fresh("recovered", 0, True, before)
        await fresh("first-tap", 4 if wrap else 1, True, first)
        await fresh("first-release", 0, True, first)
        first_ids = ids()
        assert len(first_ids) == 1 and state.last_cap_events == first
        if replay == "valid-cache":
            await cached("cache-valid", "baseline")
        elif replay in {"actual-recovery", "wrap-current"}:
            await fresh("new-real-fault", 0, False, first)
            if not wrap:
                await fresh("new-recovery", 0, True, first)
            # In wrap-current the body acquired a healthy 0 between host
            # polls. The host sees contact 1 as its first recovery baseline.
        else:
            await cached("cache-invalid", "old-real-fault")
        assert ids() == first_ids
        await fresh("second-tap", 1 if wrap else 2, True, second)
        second_ids = ids()
        await cached("second-repeat", "second-tap")
        await fresh("second-release", 0, True, second)
        assert ids() == second_ids and first_ids <= second_ids
        assert state.last_cap_events == second
        if wrap:
            await fresh("third-tap", 2, True, 2)
            third_ids = ids()
            await cached("third-repeat", "third-tap")
            await fresh("third-release", 0, True, 2)
            assert state.last_cap_events == 2
            assert ids() == third_ids and second_ids < third_ids
            assert len(third_ids - second_ids) == 1
        assert len(reads) == len(trace) and not rt.coordinator.has_motion_authority(RID)
        assert not rt.conversation.speaker.spoken
        print("S13_COUNTER", replay, trace)
        assert len(second_ids) == (1 if replay == "wrap-current" else 2)
    finally:
        state.enabled = False
        await rt.close()
