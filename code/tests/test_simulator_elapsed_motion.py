"""Synthetic image movement respects elapsed time and the real lease boundaries."""

from types import SimpleNamespace

import pytest
from desk_robot import simulator
from desk_robot.transport import HeadError


@pytest.fixture
def clock(monkeypatch):
    value = [10.0]
    monkeypatch.setattr(simulator, "time", SimpleNamespace(monotonic=lambda: value[0]))
    return value


@pytest.mark.parametrize("drive,elapsed", [(None, .5), ("drive 20 20 250", .2)])
async def test_timeout_latches_until_explicit_local_recovery(clock, drive, elapsed):
    head = simulator.SimulatedHead("pip")
    await head.command("arm")
    if drive:
        await head.command(drive)
    clock[0] += elapsed
    assert (await head.status())["safety"]["fault"] == "command_timeout"
    for command in ("arm", "halt", "disarm", "stop", "arm"):
        if command == "arm":
            with pytest.raises(HeadError, match="local rearm"):
                await head.command(command)
        else:
            await head.command(command)
    head.local_rearm()
    assert (await head.status())["safety"]["ready"] is True
    assert head.armed is False
    await head.command("arm")
    await head.command("drive 10 10 100")


@pytest.mark.parametrize("speed,duration,displacement", [
    (20, 50, 5), (20, 150, 15), (10, 50, 2.5), (30, 50, 7.5),
    (20, 250, 20),  # Unrenewed active control lease cuts the pulse at 200 ms.
])
async def test_delayed_poll_integrates_only_permitted_movement(
    clock, speed, duration, displacement,
):
    head = simulator.SimulatedHead("pip")
    await head.command("arm")
    before = head.position.copy()
    await head.command(f"drive {speed} {speed} {duration}")
    assert head.position == before  # Acceptance alone causes no teleport.
    clock[0] = 11.0
    await head.snapshot()  # Camera polling must also advance and expire motion.
    assert head.position == pytest.approx([before[0], before[1] - displacement])
    await head.status()
    await head.snapshot()
    assert head.position == pytest.approx([before[0], before[1] - displacement])


async def test_keepalive_renews_watchdog_without_replaying_or_extending_travel(clock):
    head = simulator.SimulatedHead("pip")
    await head.command("arm")
    before = head.position.copy()
    await head.command("drive 20 -20 250")
    clock[0] = 10.15
    await head.command("keepalive")
    assert head.position == pytest.approx([before[0] - 15, before[1]])
    clock[0] = 10.3
    await head.status()
    assert head.armed
    assert head.position == pytest.approx([before[0] - 25, before[1]])
    clock[0] = 10.4
    await head.status()
    assert head.position == pytest.approx([before[0] - 25, before[1]])


async def test_cliff_stops_elapsed_movement_and_local_recovery_never_restores_it(clock):
    head = simulator.SimulatedHead("pip")
    await head.command("arm")
    await head.command("drive 20 20 150")
    clock[0] = 10.05
    head.inject_cliff_sample(2, safe=False)
    assert head.position == pytest.approx([130, 115])
    head.inject_cliff_sample(2, safe=True)
    head.local_rearm()
    clock[0] = 10.15
    await head.snapshot()
    assert head.position == pytest.approx([130, 115])
    assert not head.armed
