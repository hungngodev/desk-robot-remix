"""Synthetic motion and control lease regressions; not physical qualification."""
import random
from types import SimpleNamespace

import pytest
from desk_robot import simulator
from desk_robot.transport import HeadError


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["drive 0 0", "drive 0 0 100"])
async def test_zero_drive_does_not_change_simulated_scene(command):
    head = simulator.SimulatedHead("robot-01")
    await head.command("arm")
    before = await head.snapshot()
    await head.command(command)
    assert await head.snapshot() == before


@pytest.mark.asyncio
@pytest.mark.parametrize(("grip_open", "grip_closed"), [(60, 110), (110, 60)])
@pytest.mark.parametrize(("lift_down", "lift_up"), [(60, 110), (110, 60)])
async def test_simulated_servo_states_follow_configured_endpoints(
    grip_open, grip_closed, lift_down, lift_up, monkeypatch,
):
    monkeypatch.setattr(simulator, "time", SimpleNamespace(monotonic=lambda: 10.0))
    head = simulator.SimulatedHead(
        "robot-01", grip_open=grip_open, grip_closed=grip_closed,
        lift_down=lift_down, lift_up=lift_up,
    )
    vision = simulator.SimulationVision()
    [resting] = await vision.detect(await head.snapshot(), "key")
    await head.command("arm")
    await head.command(f"grip {grip_open}")
    assert not head.gripped
    await head.command(f"grip {(grip_open + grip_closed) // 2}")
    assert not head.gripped
    ack = await head.command(f"grip {grip_closed}")
    assert head.gripped
    assert ack["reply"] == f"OK grip angle={grip_closed}"
    await head.command(f"lift {lift_down}")
    assert not head.lifted
    await head.command(f"lift {(lift_down + lift_up) // 2}")
    assert not head.lifted
    ack = await head.command(f"lift {lift_up}")
    assert head.lifted
    assert ack["reply"] == f"OK lift angle={lift_up}"
    [raised] = await vision.detect(await head.snapshot(), "key")
    assert raised.center[1] < resting.center[1]

    ack = await head.command(f"grip {grip_open}")
    assert ack["reply"] == f"OK grip angle={grip_open}"
    assert not head.gripped
    assert not head.lifted
    assert await vision.detect(await head.snapshot(), "key") == [resting]


@pytest.mark.asyncio
async def test_stop_renews_only_an_armed_control_lease(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(simulator, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    head = simulator.SimulatedHead("robot-01")
    await head.command("arm")
    clock[0] = 10.4
    await head.command("stop")
    clock[0] = 10.6
    assert (await head.status())["armed"] is True
    clock[0] = 11.0
    await head.command("stop")
    assert (await head.status())["armed"] is False
    with pytest.raises(HeadError, match="disarmed"):
        await head.command("drive 20 20")


@pytest.mark.asyncio
async def test_watchdog_reports_remaining_lease_and_expires_at_boundary(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(simulator, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    head = simulator.SimulatedHead("robot-01")
    await head.command("arm")
    assert (await head.status())["watchdog_ms"] == 500
    clock[0] = 10.25
    assert (await head.status())["watchdog_ms"] == 250
    clock[0] = 10.5
    with pytest.raises(HeadError, match="disarmed"):
        await head.command("drive 20 20")
    status = await head.status()
    assert status["armed"] is False
    assert status["watchdog_ms"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("expire_via", ["status", "keepalive"])
async def test_drive_permit_expires_independently_of_control_watchdog(monkeypatch, expire_via):
    clock = [10.0]
    monkeypatch.setattr(simulator, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    head = simulator.SimulatedHead("robot-01")
    await head.command("arm")
    await head.command("drive 20 -20 250")
    clock[0] = 10.125
    await head.command("keepalive")
    active = await head.status()
    assert active["motor"] == {"m0": 20, "m1": -20}
    assert active["drive_ms"] == 125
    assert active["watchdog_ms"] == 200
    clock[0] = 10.25
    if expire_via == "keepalive":
        await head.command("keepalive")
    expired = await head.status()
    assert expired["armed"] is True
    assert expired["motor"] == {"m0": 0, "m1": 0}
    assert expired["drive_ms"] == 0
    assert expired["watchdog_ms"] == (500 if expire_via == "keepalive" else 375)
    clock[0] = 10.75
    with pytest.raises(HeadError, match="disarmed"):
        await head.command("keepalive")
    assert (await head.status())["armed"] is False


@pytest.mark.asyncio
async def test_status_failure_does_not_suspend_simulated_watchdog(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(simulator, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    head = simulator.SimulatedHead("robot-01")
    await head.command("arm")
    head.fail_status = True
    clock[0] = 10.5
    with pytest.raises(HeadError, match="status failure"):
        await head.status()
    assert head.armed is False
    head.fail_status = False
    assert (await head.status())["armed"] is False


@pytest.mark.asyncio
async def test_simulated_status_outage_disables_real_pet_poller(settings, tmp_path):
    """Synthetic transport failure through the existing hardware-mode policy."""
    import asyncio

    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.pet import PetController

    settings.mode = "hardware"
    robot_id = settings.robots[0].id
    head = simulator.SimulatedHead(robot_id)
    speaker = simulator.SimulatedSpeaker()
    memory = MemoryStore(tmp_path, [robot.id for robot in settings.robots])
    pet = PetController(
        settings, {robot_id: head},
        Conversation(settings, simulator.SimulatedChat(), speaker, memory=memory),
        memory, simulator.SimulatedScene(), interval=.01, touch_interval=.01,
    )
    state = pet.states[robot_id]
    state.enabled, state.generation = True, 1
    head.fail_status = True
    try:
        await asyncio.wait_for(pet._poll_touch(robot_id, 1), timeout=5)
        assert state.enabled is False
        assert "Pet WROOM body status unavailable" in (state.last_error or "")
        assert state.events == 0
        assert memory.recent(robot_id) == []
        assert speaker.spoken == []
        head.fail_status = False
        assert (await head.status())["robot_id"] == robot_id
        assert state.enabled is False
    finally:
        await pet.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("duration", "elapsed", "y", "timed_out"), [
    (150, 0, 120, False), (150, 50, 115, False),
    (150, 149, 105.1, False), (150, 150, 105, False), (150, 151, 105, False),
    (250, 199, 100.1, False), (250, 200, 100, True), (250, 201, 100, True),
    (200, 200, 100, True),  # Active watchdog wins ties with drive expiry.
])
async def test_body_replay_accounts_for_motion_without_a_poll(
    monkeypatch, duration, elapsed, y, timed_out,
):
    clock = [10.0]
    monkeypatch.setattr(simulator, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    frames = []
    for poll in (None, "status", "snapshot"):
        clock[0] = 10.0
        head = simulator.SimulatedHead("robot-01")
        await head.command("arm")
        await head.command(f"drive 20 20 {duration}")
        clock[0] += elapsed / 1000
        if poll:
            await getattr(head, poll)()

        sample = {"robot_id": "foreign", "armed": True, "drive_ms": "bad"}
        head.replay_body_status(sample)
        assert head.position == pytest.approx([130, y])
        assert head._command_timeout_latched is timed_out
        assert not head.armed and head._motor == (0, 0) and head._drive_deadline_ms == 0
        assert await head.status() == sample
        frames.append(await head.snapshot())
        clock[0] += 1
        assert await head.snapshot() == frames[-1]
        assert head._command_timeout_latched is timed_out
    assert frames[0] == frames[1] == frames[2]


@pytest.mark.asyncio
async def test_invalid_replay_leaves_active_drive_untouched(monkeypatch):
    monkeypatch.setattr(simulator, "time", SimpleNamespace(monotonic=lambda: 10.0))
    head = simulator.SimulatedHead("robot-01")
    await head.command("arm")
    await head.command("drive 20 20 150")
    before = await head.status()

    class Uncopyable(dict):
        def __deepcopy__(self, memo):
            raise ValueError("copy failed")

    with monkeypatch.context() as patch:
        patch.setattr(simulator.time, "monotonic", lambda: pytest.fail("unexpected clock read"))
        with pytest.raises(ValueError, match="status dictionary"):
            head.replay_body_status(None)
        with pytest.raises(ValueError, match="copy failed"):
            head.replay_body_status(Uncopyable())
    assert await head.status() == before


@pytest.mark.asyncio
async def test_body_replay_is_snapshot_isolated_and_has_no_motion_authority():
    head = simulator.SimulatedHead("robot-01")
    await head.command("arm")
    sample = {"robot_id": "robot-01", "touch": {"count": 1}}
    head.replay_body_status(sample)
    assert head.armed is False
    sample["touch"]["count"] = 2
    receipt = await head.status()
    assert receipt["touch"]["count"] == 1
    receipt["touch"]["count"] = 3
    assert (await head.status())["touch"]["count"] == 1
    with pytest.raises(HeadError, match="replay"):
        await head.command("arm")
    with pytest.raises(HeadError, match="replay"):
        await head.command("drive 20 20")
    assert (await head.command("halt"))["reply"] == "OK halt"


@pytest.mark.asyncio
async def test_body_replay_feeds_existing_sensor_fusion_and_rejects_foreign_identity(
    settings, tmp_path, monkeypatch,
):
    """Exercise one real body receipt path without creating another brain."""
    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.pet import PetController

    settings.mode = "hardware"
    robot_id = settings.robots[0].id
    head = simulator.SimulatedHead(robot_id)
    speaker = simulator.SimulatedSpeaker()
    memory = MemoryStore(tmp_path, [robot.id for robot in settings.robots])
    order = []

    async def stop(robot):
        order.append(("stop", robot))

    pet = PetController(
        settings, {robot_id: head},
        Conversation(settings, simulator.SimulatedChat(), speaker, memory=memory),
        memory, simulator.SimulatedScene(), on_local_fault=stop,
    )
    state = pet.states[robot_id]
    state.enabled, state.generation, state.quiet = True, 1, True
    receipts: list[float] = []

    def notify_sensor(
        robot: str, kind: str, *, received_at: float,
        received_continuous_at: float | None = None, detail: str | None = None,
    ) -> None:
        del received_continuous_at
        order.append((kind, robot))
        receipts.append(received_at)

    monkeypatch.setattr(pet, "_notify_sensor", notify_sensor)
    body = {
        "robot_id": robot_id,
        "touch": {"active": False, "count": 0},
        "safety": {"required": True, "ready": True, "fault": "none", "sensor": 255},
        "extras": {
            "mask": 2, "bumper": False, "bumps": 0, "reed": False,
            "reed_count": 0, "pir": False, "pir_count": 0,
            "cap": 0, "cap_ok": True, "cap_events": 0,
        },
    }
    try:
        head.replay_body_status(body)
        await pet._touch_from_body(robot_id, 1)
        body["safety"].update(ready=False, fault="floor_out_of_range", sensor=2)
        body["touch"]["count"] = 1
        body["extras"].update(cap=1, cap_events=1, reed=True, reed_count=1)
        head.replay_body_status(body)
        await pet._touch_from_body(robot_id, 1)
        await pet._touch_from_body(robot_id, 1)
        assert order[:2] == [("stop", robot_id), ("safety_fault", robot_id)]
        assert len(receipts) == 4
        assert len(set(receipts)) == 1  # One body receipt, not four fresh observations.
        events = memory.recent(robot_id)
        assert sorted(event.kind for event in events) == [
            "magnet", "petting_zone", "safety_fault", "touch",
        ]
        assert all(event.witnessed and event.source_robot == robot_id for event in events)
        body["robot_id"] = "foreign-robot"
        body["touch"]["count"] = 2
        head.replay_body_status(body)
        with pytest.raises(HeadError, match="identity mismatch"):
            await pet._touch_from_body(robot_id, 1)
        assert len(memory.recent(robot_id)) == 4
        assert speaker.spoken == []
    finally:
        state.enabled = False
        await pet.close()

@pytest.mark.asyncio
@pytest.mark.parametrize("seed", range(32))
async def test_simulated_control_lease_random_transitions(monkeypatch, seed):
    """Compare observable synthetic receipts to an integer millisecond oracle."""
    clock = [10_000]
    monkeypatch.setattr(simulator, "time", SimpleNamespace(monotonic=lambda: clock[0] / 1000))
    head = simulator.SimulatedHead("robot-01")
    rng = random.Random(seed)
    armed = False
    timeout_latched = False
    motor = (0, 0)
    last = deadline = 0
    for step in range(512):
        clock[0] += rng.choice(
            [0, 1, 2, 10, 20, 50, 100, 125, 199, 200, 201, 249, 250, 499, 500, 501]
        )
        now = clock[0]
        if armed:
            if (any(motor) and deadline >= last + 200 and now >= last + 200) or now >= last + 500:
                timeout_latched = True
                armed = False
                motor = (0, 0)
                deadline = 0
            elif now >= deadline:
                motor = (0, 0)
                deadline = 0
        op = rng.choice([
            "arm", "halt", "stop", "keepalive", "ping", "drive", "grip", "lift", "status",
            "local_rearm",
        ])
        command = op
        if op == "drive":
            left, right = rng.choice([(20, 20), (20, -20), (0, 0), (-40, 40)])
            duration = rng.choice([1, 50, 199, 200, 201, 250])
            command = f"drive {left} {right} {duration}"
        elif op in ("grip", "lift"):
            command += f" {rng.choice([60, 90, 120])}"
        rejected = op in ("drive", "grip", "lift", "keepalive") and not armed
        rejected = rejected or op == "arm" and timeout_latched
        if op == "local_rearm":
            armed = timeout_latched = False
            motor = (0, 0)
            deadline = 0
        elif op == "arm" and not rejected:
            armed = True
            motor = (0, 0)
            deadline = 0
            last = now
        elif op == "halt":
            armed = False
            motor = (0, 0)
            deadline = 0
        elif op == "stop":
            motor = (0, 0)
            deadline = 0
            if armed:
                last = now
        elif not rejected and op in ("drive", "grip", "lift", "keepalive"):
            last = now
            if op == "drive":
                motor = (left, right)
                deadline = now + duration
        if rejected:
            with pytest.raises(HeadError, match="local rearm" if op == "arm" else "disarmed"):
                await head.command(command)
        elif op == "local_rearm":
            head.local_rearm()
        elif op != "status":
            assert (await head.command(command))["ok"] is True
        status = await head.status()
        assert status["safety"]["ready"] is not timeout_latched
        assert status["safety"]["fault"] == ("command_timeout" if timeout_latched else "none")
        expected_watchdog = (200 if any(motor) else 500) - (now - last) if armed else 0
        assert (
            status["armed"],
            (status["motor"]["m0"], status["motor"]["m1"]),
            status["drive_ms"],
            status["watchdog_ms"],
        ) == (armed, motor, max(0, deadline - now), expected_watchdog), (
            seed, step, now, command
        )


@pytest.mark.asyncio
async def test_simulator_bounds_retained_history_chronologically_and_allows_opt_out():
    robot = SimpleNamespace(id="robot-01")
    assert simulator.SimulatedHead("robot-01")._max_history == simulator.DEFAULT_MAX_SIMULATOR_HISTORY
    assert simulator.SimulatedSpeaker()._max_history == simulator.DEFAULT_MAX_SIMULATOR_HISTORY

    for bad in (-1, True, "3"):
        with pytest.raises(ValueError, match="max_history"):
            simulator.SimulatedHead("robot-01", max_history=bad)
        with pytest.raises(ValueError, match="max_history"):
            simulator.SimulatedSpeaker(max_history=bad)

    bounded_head = simulator.SimulatedHead("robot-01", max_history=3)
    bounded_speaker = simulator.SimulatedSpeaker(max_history=3)
    for cmd in ("ping", "arm", "keepalive", "stop", "halt"):
        await bounded_head.command(cmd)
    async with bounded_speaker.session([robot]):
        for idx in range(5):
            await bounded_speaker.say(robot, f"m{idx}")
    assert bounded_head.commands == ["keepalive", "stop", "halt"]
    assert bounded_speaker.spoken == [
        ("robot-01", "m2"),
        ("robot-01", "m3"),
        ("robot-01", "m4"),
    ]

    unlimited_head = simulator.SimulatedHead("robot-01", max_history=None)
    unlimited_speaker = simulator.SimulatedSpeaker(max_history=None)
    for _idx in range(5):
        await unlimited_head.command("ping")
    async with unlimited_speaker.session([robot]):
        for idx in range(5):
            await unlimited_speaker.say(robot, f"u{idx}")
    assert len(unlimited_head.commands) == 5
    assert len(unlimited_speaker.spoken) == 5
