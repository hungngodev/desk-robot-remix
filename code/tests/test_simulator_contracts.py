"""Consolidated simulator contract tests."""

import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from desk_robot import simulator
from desk_robot.simulator import SimulatedHead
from desk_robot.transport import HeadError
from PIL import Image, UnidentifiedImageError

# --- Merged from test_simulator_cliff_parity.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("lane", range(4))
async def test_one_unsafe_floor_sample_stops_and_latches_until_local_rearm(monkeypatch, lane):
    clock = [10.0]
    monkeypatch.setattr(simulator, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    head = simulator.SimulatedHead("robot-01")
    await head.command("arm")
    await head.command("drive 40 40 250")
    clock[0] = 10.001
    head.inject_cliff_sample(lane, safe=False)
    assert head.armed is False
    assert head._motor == (0, 0)
    assert head._drive_deadline_ms == 0
    status = await head.status()
    assert status["armed"] is False
    assert status["motor"] == {"m0": 0, "m1": 0}
    assert status["drive_ms"] == status["watchdog_ms"] == 0
    assert status["safety"] == {
        "required": True, "ready": False, "fault": "floor_out_of_range", "sensor": lane,
    }
    with pytest.raises(HeadError, match="interlock"):
        head.local_rearm()
    other_lane = (lane + 1) % 4
    head.inject_cliff_sample(other_lane, safe=False)
    head.inject_cliff_sample(lane, safe=True)
    assert (await head.status())["safety"]["sensor"] == lane
    with pytest.raises(HeadError, match="interlock"):
        head.local_rearm()
    head.inject_cliff_sample(other_lane, safe=True)
    for command in ("stop", "halt", "disarm"):
        await head.command(command)
        with pytest.raises(HeadError, match="latched"):
            await head.command("arm")
        with pytest.raises(HeadError, match="disarmed"):
            await head.command("drive 40 40")
    head.local_rearm()
    status = await head.status()
    assert status["safety"]["ready"] is True
    assert status["armed"] is False
    assert status["motor"] == {"m0": 0, "m1": 0}
    await head.command("arm")
    assert (await head.status())["drive_ms"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lane,safe",
    [(4, False), (5, False), (7, False), (-1, False), (True, False), (0, 0), (0, None)],
)
async def test_non_floor_or_malformed_samples_do_not_change_cliff_state(lane, safe):
    head = simulator.SimulatedHead("robot-01")
    await head.command("arm")
    with pytest.raises(ValueError, match="floor lane"):
        head.inject_cliff_sample(lane, safe=safe)
    assert (await head.status())["armed"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "command",
    ["drive 41 40", "drive -41 0", "drive 40 40 251", "drive 40 40 0", "drive 40 40 -1"],
)
async def test_invalid_drive_cannot_renew_or_change_motor_permit(monkeypatch, command):
    clock = [10.0]
    monkeypatch.setattr(simulator, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    head = simulator.SimulatedHead("robot-01")
    await head.command("arm")
    await head.command("drive 40 40")
    clock[0] = 10.1
    before = await head.status()
    with pytest.raises(ValueError):
        await head.command(command)
    assert await head.status() == before
    clock[0] = 10.2
    assert (await head.status())["armed"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["drive 40 40", "drive 40 40 250"])
async def test_maximum_permit_expires_at_250_ms_even_after_keepalive(monkeypatch, command):
    clock = [10.0]
    monkeypatch.setattr(simulator, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    head = simulator.SimulatedHead("robot-01")
    await head.command("arm")
    assert (await head.command(command))["reply"] == "OK drive left=40 right=40 ms=250"
    clock[0] = 10.125
    await head.command("keepalive")
    clock[0] = 10.249
    status = await head.status()
    assert status["motor"] == {"m0": 40, "m1": 40}
    assert status["drive_ms"] == 1
    clock[0] = 10.25
    status = await head.status()
    assert status["motor"] == {"m0": 0, "m1": 0}
    assert status["drive_ms"] == 0
    assert status["armed"] is True


# --- Merged from test_simulator_elapsed_motion.py ---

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


# --- Merged from test_simulator_resource_lifetime.py ---

@pytest.fixture
def buffers(monkeypatch):
    opened = []

    def track(*args):
        stream = BytesIO(*args)
        opened.append(stream)  # Prevent garbage collection from masking leaks.
        return stream

    monkeypatch.setattr(simulator, "BytesIO", track)
    return opened


@pytest.mark.asyncio
async def test_snapshot_closes_buffer_and_preserves_jpeg(buffers):
    jpeg = await simulator.SimulatedHead("robot-01").snapshot()
    assert len(buffers) == 1 and buffers[0].closed
    with BytesIO(jpeg) as source, Image.open(source) as image:
        assert image.format == "JPEG"
        assert image.size == (200, 200)


@pytest.mark.asyncio
async def test_snapshot_closes_buffer_on_encoder_failure(buffers, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("encoder failed")

    monkeypatch.setattr(Image.Image, "save", fail)
    with pytest.raises(OSError, match="encoder failed"):
        await simulator.SimulatedHead("robot-01").snapshot()
    assert len(buffers) == 1 and buffers[0].closed


@pytest.mark.asyncio
async def test_detect_closes_buffer_and_preserves_detection(buffers):
    jpeg = await simulator.SimulatedHead("robot-01").snapshot()
    detections = await simulator.SimulationVision().detect(jpeg, "candy")
    assert len(detections) == 1 and detections[0].label == "candy"
    assert len(buffers) == 2 and all(stream.closed for stream in buffers)


@pytest.mark.asyncio
async def test_detect_closes_buffer_on_invalid_jpeg(buffers):
    with pytest.raises(UnidentifiedImageError):
        await simulator.SimulationVision().detect(b"not a JPEG", "candy")
    assert len(buffers) == 1 and buffers[0].closed


# --- Merged from test_simulator_transport.py ---

@pytest.mark.parametrize("terminal", ["stop", "halt", "disarm", "arm"])
def test_simulator_stop_clears_live_drive(terminal):
    async def scenario():
        head = SimulatedHead("robot-01")
        await head.command("arm")
        await head.command("drive 20 20 100")
        assert (await head.status())["motor"] == {"m0": 20, "m1": 20}
        await head.command(terminal)
        status = await head.status()
        assert status["motor"] == {"m0": 0, "m1": 0}
        assert status["drive_ms"] == 0
        assert status["armed"] is (terminal in {"stop", "arm"})

    with patch("desk_robot.simulator.time.monotonic", return_value=1.0):
        asyncio.run(scenario())


def test_simulator_drive_expiry_and_watchdog():
    async def scenario(clock):
        head = SimulatedHead("robot-01")
        await head.command("arm")
        await head.command("drive 20 20 100")
        clock.return_value = 1.05
        await head.command("keepalive")
        assert (await head.status())["motor"] == {"m0": 20, "m1": 20}
        clock.return_value = 1.125
        status = await head.status()
        assert status["motor"] == {"m0": 0, "m1": 0}
        assert status["drive_ms"] == 0
        assert status["armed"]
        clock.return_value = 1.625
        assert not (await head.status())["armed"]
        with pytest.raises(HeadError, match="Body disarmed"):
            await head.command("drive 20 20 100")

    with patch("desk_robot.simulator.time.monotonic", return_value=1.0) as clock:
        asyncio.run(scenario(clock))


def test_simulator_zero_drive_does_not_move_or_keep_old_wheels():
    async def scenario():
        head = SimulatedHead("robot-01")
        await head.command("arm")
        await head.command("drive 20 20 100")
        position = head.position.copy()
        await head.command("drive 0 0 100")
        assert head.position == position
        assert (await head.status())["motor"] == {"m0": 0, "m1": 0}

    with patch("desk_robot.simulator.time.monotonic", return_value=1.0):
        asyncio.run(scenario())
