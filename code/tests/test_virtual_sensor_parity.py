"""Pip's virtual instruments through the normal head and observation interfaces."""

import asyncio
import re

import calibrate_side_ranges
import calibrate_terminal_ir
import capture_side_ranges
import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.aux import validate_aux
from desk_robot.conversation import Conversation
from desk_robot.dock_ir import dock_beacon_code, validate_ir, validate_motion_ir
from desk_robot.memory import MemoryStore
from desk_robot.pet import PetController
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
from desk_robot.transport import HeadError
from desk_robot.virtual_desk import DeskObstacle, VirtualDeskHead, VirtualDeskWorld

PIP = "robot-01"


@pytest.fixture
def virtual_settings(settings):
    settings.robots = [settings.robot(PIP)]
    settings.robot(PIP).motion_enabled = False
    settings.virtual_interactive = True
    settings.pet_autostart_enabled = False
    return settings


@pytest.fixture
async def pip(virtual_settings):
    settings = virtual_settings
    memory = MemoryStore(settings.memory_dir, [PIP])
    head = VirtualDeskHead(PIP, VirtualDeskWorld())
    pet = PetController(
        settings, heads={PIP: head}, memory=memory, scene=None,
        conversation=Conversation(settings, SimulatedChat(), SimulatedSpeaker(), memory=memory),
    )
    try:
        yield pet, head
    finally:
        await pet.close()


async def test_max17048_advances_on_world_time_and_holds_the_converted_pair():
    world = VirtualDeskWorld()
    head = VirtualDeskHead(PIP, world)

    async def conversion():
        power = validate_aux(await head.aux_status(), PIP)["power"]
        return power["fuel_seq"], power["fuel_age_ms"], power["cell_mv"], power["soc_centi"]

    assert await conversion() == (1, 0, 3950, 8200)
    world.cell_mv, world.soc_centi = 3500, 1700
    world.step(249)
    assert await conversion() == (1, 249, 3950, 8200)
    assert await conversion() == (1, 249, 3950, 8200)
    world.step(1)
    world.cell_mv, world.soc_centi = 3800, 5250
    assert await conversion() == (2, 0, 3500, 1700)
    world.step(777)  # Skip three conversions without polling.
    assert await conversion() == (5, 27, 3800, 5250)


async def test_controller_needs_distinct_fresh_conversions_and_never_dispatches_dock(pip):
    pet, head = pip
    state = pet.states[PIP]
    state.enabled = state.quiet = True
    dispatches = []
    pet.on_low_battery_dock = lambda *args: dispatches.append(args)

    async def observe(dt=0, elapsed=0, source=head):
        head.world.step(dt)
        await pet._observe_aux(
            PIP, state.generation, await head.aux_status(),
            source_head=source, request_elapsed_ms=elapsed,
        )

    await observe(source=VirtualDeskHead(PIP, VirtualDeskWorld()))
    assert state.aux_reads == 0
    await observe()
    assert state.last_battery_low is False
    head.world.soc_centi = 1800
    await observe(250)
    for _ in range(6):
        await observe(10)
    assert state.last_battery_low is False
    await observe(250)
    await observe(250)
    await observe(250, elapsed=500)
    assert not pet.memory.recent(PIP)
    await observe(250)
    await observe(250)
    assert not pet.memory.recent(PIP)
    await observe(250)
    await observe(250)
    assert [event.kind for event in pet.memory.recent(PIP)] == ["battery_low"]
    assert not dispatches and not head.commands


async def test_terminal_ir_reports_independent_receivers_replays_and_loss_of_signal():
    world = VirtualDeskWorld()
    head = VirtualDeskHead(PIP, world)

    async def read_ir():
        return validate_ir(
            await head.ir_status(), PIP, expected_dock_id=1, require_receiver_codes=True,
        )

    first = await read_ir()
    assert first["match"] and first["code"] == dock_beacon_code(1)
    assert not any(first[k] for k in ("motor_authorized", "charging_authorized",
                                      "physical_qualified"))
    world.step(20)
    replay = await read_ir()
    assert replay["left_seq"] == first["left_seq"]
    assert replay["right_seq"] == first["right_seq"]
    assert replay["left_age_ms"] == replay["right_age_ms"] == 20
    with pytest.raises(ValueError, match="Fresh NEC"):
        validate_ir(replay, PIP, elapsed_ms=181)
    world.set_dock_state(right_ir=False)
    world.step(201)
    left = await read_ir()
    assert left["left_valid"] and left["left_seq"] > first["left_seq"]
    assert not left["right_valid"] and left["right_seq"] == first["right_seq"]
    assert left["right_age_ms"] > 200
    assert not left["match"] and left["code"] == left["right_code"] == 0
    world.set_dock_state(left_ir=False, right_ir=True)
    world.step(201)
    right = await read_ir()
    assert right["right_valid"] and not right["left_valid"] and not right["match"]
    assert right["right_seq"] == first["right_seq"] + 1
    world.set_dock_state(ir_active=True)
    world.step(201)
    assert (await read_ir())["match"]
    world.set_dock_state(observing=False)
    assert not (await read_ir())["match"]


async def test_one_seat_inhibits_and_only_distinct_fresh_clear_readings_release(pip):
    pet, head = pip
    state = pet.states[PIP]
    state.enabled = True

    async def read_dock(dt=0, elapsed=0):
        head.world.step(dt)
        data = await head.aux_status()
        await pet._observe_aux(
            PIP, state.generation, data, source_head=head, request_elapsed_ms=elapsed,
        )
        return data["dock"]

    head.world.set_dock_state(left_seated=True, charging_current_ma=300)
    partial = await read_dock()
    assert partial["left_seated"] and not partial["right_seated"]
    assert not partial["input_good"] and not partial["charge_indicated"]
    assert not state.dock_seated and state.dock_contact_present
    assert pet.is_dock_charging_inhibited(PIP)
    head.world.set_dock_state(right_seated=True, contact=True)
    both = await read_dock(250)
    assert state.dock_seated and state.dock_input_good and state.dock_charge_indicated
    assert not both["charging_verified"]
    head.world.set_dock_state(seated=False, contact=False)
    clear = await read_dock(250)
    for _ in range(4):
        assert (await read_dock())["seq"] == clear["seq"]
    for visible in (False, True, False):
        head.world.set_dock_state(right_ir=visible)
        assert (await read_dock())["seq"] == clear["seq"]
    assert pet.is_dock_charging_inhibited(PIP)
    await read_dock(250)
    await read_dock(250, elapsed=500)
    await read_dock(250)
    await read_dock(250)
    assert pet.is_dock_charging_inhibited(PIP)
    await read_dock(250)
    assert not pet.is_dock_charging_inhibited(PIP)
    assert not head.commands


async def test_started_virtual_pet_polls_dock_through_the_normal_aux_task(pip):
    pet, head = pip
    head.world.set_dock_state(right_seated=True)
    inhibited = asyncio.Event()

    def changed(robot_id, active):
        if robot_id == PIP and active:
            inhibited.set()

    pet.on_dock_inhibit_changed = changed
    pet.start(PIP)
    await asyncio.wait_for(inhibited.wait(), timeout=5)
    status = pet.status(PIP)
    assert status["aux_sensor_reads"] > 0 and status["dock_motion_inhibited"]
    assert status["dock_seated"] is False
    assert status["aux_sensors_physically_qualified"] is status["charging_verified"] is False
    assert not head.commands


async def test_virtual_telemetry_cannot_be_replayed_as_hardware(pip):
    pet, head = pip
    state = pet.states[PIP]
    state.enabled = True
    pet.settings.mode = "hardware"
    head.world.set_dock_state(seated=True)
    await pet._observe_aux(PIP, state.generation, await head.aux_status(), source_head=object())
    assert state.aux_reads == 0 and not pet.is_dock_charging_inhibited(PIP)


@pytest.mark.parametrize(("direction", "x", "y"), [
    ("left", 275, 390), ("right", 275, 160), ("rear", 160, 275),
])
async def test_side_arrival_uses_real_poller_and_debounces_distinct_acquisitions(
    pip, direction, x, y,
):
    pet, head = pip
    state = pet.states[PIP]
    state.enabled = state.quiet = True
    await pet._touch_from_body(PIP, state.generation)
    head.world.add_obstacle(DeskObstacle("box", x, y, 50, 50))
    head.world.step(60)
    frame = await head.status()
    side = frame["side_ranges"]
    assert side["present_mask"] == side["valid_mask"] == 7
    assert side["motion_certified"] is False
    assert side["boot_id"] == frame["imu"]["boot_id"] == head.world.body_boot
    await pet._touch_from_body(PIP, state.generation)
    head.world.step(59)
    repeat = (await head.status())["side_ranges"]
    assert repeat["age_ms"] == [59] * 3
    assert repeat["sample_ms"] == side["sample_ms"]
    await pet._touch_from_body(PIP, state.generation)
    assert not pet.memory.recent(PIP)
    head.world.step(1)
    await pet._touch_from_body(PIP, state.generation)
    head.world.step(60)
    await pet._touch_from_body(PIP, state.generation)
    event, = pet.memory.recent(PIP)
    assert event.kind == "side_object"
    assert f"virtual {direction}" in event.summary and "90 mm" in event.summary
    assert not head.commands and not head.world.armed


async def test_side_arrival_rejects_stale_invalid_and_foreign_samples(pip):
    pet, head = pip
    state = pet.states[PIP]
    state.enabled = state.quiet = True

    async def observe(elapsed=0, source=head):
        head.world.step(80)
        await pet._observe_side_ranges(
            PIP, state.generation, await head.status(), source_head=source,
            request_elapsed_ms=elapsed,
        )

    await observe()
    head.world.add_obstacle(DeskObstacle("box", 275, 390, 50, 50))
    await observe()
    await observe(source=VirtualDeskHead(PIP, VirtualDeskWorld()))
    await observe(elapsed=351)
    head.world.range_fault_lanes.add(1)
    await observe()
    assert (await head.status())["side_ranges"]["valid_mask"] == 6
    head.world.range_fault_lanes.clear()
    await observe()
    await observe()
    assert not pet.memory.recent(PIP)


async def test_virtual_desk_controls_feed_authorized_diagnostics(virtual_settings, tokens):
    head = VirtualDeskHead(PIP, VirtualDeskWorld())
    runtime = await Runtime.create(
        virtual_settings, heads={PIP: head}, chat=SimulatedChat(), speaker=SimulatedSpeaker(),
    )
    app = create_app(virtual_settings, runtime=runtime)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
    ) as client:
        route = f"/v1/robots/{PIP}/dock/ir"
        assert (await client.get(route)).status_code == 401
        auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
        initial = (await client.get(route, headers=auth)).raise_for_status().json()
        assert validate_ir(initial, PIP, require_receiver_codes=True)["match"]
        assert initial["provenance_source"] == "virtual"
        page = (await client.get("/ui")).raise_for_status()
        csrf = re.search(r'name="desk-robot-csrf" content="([^"]+)"', page.text)
        assert csrf
        headers = {"X-Desk-Robot-UI-CSRF": csrf.group(1)}
        action = f"/ui/api/pet/{PIP}/desk/action"
        changed = (await client.post(action, headers=headers, json={
            "action": "set_dock_state", "left_ir": False, "right_seated": True,
        })).raise_for_status().json()["desk"]["dock"]
        assert changed["right_seated"] and not changed["left_seated"]
        reading = (await client.get(route, headers=auth)).raise_for_status().json()
        assert reading["right_valid"] and not reading["left_valid"]
        assert not reading["match"] and not reading["motor_authorized"]
        fuel = {"action": "set_fuel", "soc_centi": 1700, "cell_mv": 3450}
        bad = await client.post(action, headers=headers, json={**fuel, "soc_centi": 10001})
        assert bad.status_code == 422
        (await client.post(action, headers=headers, json=fuel)).raise_for_status()
        head.world.step(250)
        result = await client.get(f"/v1/robots/{PIP}/aux", headers=auth)
        data = validate_aux(result.raise_for_status().json(), PIP)
        assert data["power"]["soc_centi"] == 1700
        assert data["dock"]["right_seated"] and not data["dock"]["charging_verified"]
        assert not head.commands


async def test_virtual_readings_are_never_physical_motion_or_calibration_evidence():
    head = VirtualDeskHead(PIP, VirtualDeskWorld())
    ir = await head.ir_status()
    with pytest.raises(ValueError, match="Virtual"):
        validate_motion_ir(ir, PIP, expected_dock_id=1, elapsed_ms=0)
    with pytest.raises(ValueError, match="Virtual"):
        calibrate_terminal_ir.analyze([{
            "schema_version": 1, "received_monotonic": 1.0, "label": "center", "ir": ir,
        }], PIP)
    body = await head.status()
    with pytest.raises(ValueError, match="Virtual"):
        calibrate_side_ranges.analyze([{
            "robot_id": PIP, "direction": "left", "label": "near", "sample_id": 1,
            "side_ranges": body["side_ranges"],
        }], PIP)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=body)),
    ) as client:
        with pytest.raises(RuntimeError, match="Virtual"):
            await capture_side_ranges.capture_phase(
                client, base_url="http://127.0.0.1:8008", robot=PIP,
                token="t" * 40, side="left", label="near", count=1, interval=0.1,
                sample_id_start=1, firmware_commit="fixture", mount_id="fixture",
            )


@pytest.mark.parametrize("backend", ["desk", "mujoco"])
async def test_optical_samples_advance_on_conversion_not_read(backend):
    if backend == "mujoco":
        pytest.importorskip("mujoco")
        from desk_robot.desk_lab import LabDesk
        world = LabDesk()
    else:
        world = VirtualDeskWorld()
    head = VirtualDeskHead(PIP, world)
    world.step(32)
    old = await head.optics_status()
    assert old["provenance_source"] == "virtual"
    assert old["optics"]["age_ms"] == (32,) * 8
    assert old["optics"]["valid_mask"] == 255
    assert await head.optics_status() == old
    world.step(28)
    status = await head.status()
    optics = (await head.optics_status())["optics"]
    assert optics["age_ms"] == (27,) * 5 + (0,) * 3
    assert status["ranges"]["age_ms"] == [27] * 5
    assert status["side_ranges"]["age_ms"] == [0] * 3
    assert optics["motor_authorized"] is optics["physical_qualified"] is False
    assert head.commands == []


async def test_side_optics_dropouts_are_independent_and_boot_scoped():
    world = VirtualDeskWorld()
    head = VirtualDeskHead(PIP, world)
    world.replay_tof(5, mm=90, signal_97=32, ambient_97=8191)
    world.replay_tof(6, mm=None)
    world.replay_tof(7, mm=90, range_status=10)
    world.step(350)
    status = await head.status()
    diag = (await head.optics_status())["optics"]
    assert diag["present_mask"] == 0xbf and diag["valid_mask"] == 0x3f
    assert diag["signal_97"][5:7] == (32, 0)
    assert diag["ambient_97"][5:7] == (8191, 0)
    assert status["side_ranges"]["valid_mask"] == 1
    assert status["side_ranges"]["age_ms"] == [350, 0, 350]
    assert status["safety"]["ready"]
    world.step(1)
    assert (await head.status())["side_ranges"]["valid_mask"] == 0
    assert (await head.optics_status())["optics"]["host_valid_mask"] == 31
    world.body_boot += 1
    assert (await head.optics_status())["optics"]["valid_mask"] == 255
    assert (await head.status())["side_ranges"]["age_ms"] == [0, 0, 0]


async def test_stale_floor_stops_at_expiry_even_during_a_long_step():
    world = VirtualDeskWorld()
    head = VirtualDeskHead(PIP, world)
    world.replay_tof(1, mm=35)
    world.step(150)
    await head.command("armdrive")
    await head.command("drive 40 40 180")
    start = world.x_mm
    world.step(175)
    assert not world.armed and not any(world.motor)
    assert world.x_mm == start  # First step needs more than the remaining 49 ms.
    status = await head.status()
    assert status["safety"]["fault"] == "stale_sample"
    assert status["safety"]["sensor"] == 1
    assert status["ranges"]["mm"][1] == 35
    assert status["ranges"]["age_ms"][1] == 325
    assert status["ranges"]["valid_mask"] == 29
    world.replay_tof(1, mm=35)
    assert (await head.optics_status())["optics"]["valid_mask"] == 255
    with pytest.raises(HeadError, match="safety interlock"):
        await head.command("armdrive")
    await head.command("halt")
    await head.command("disarm")
    world.reset()
    await head.command("armdrive")


@pytest.mark.parametrize("sample,reason", [
    ({"mm": None}, "missing_sample"),
    ({"mm": 125, "range_status": 4}, "invalid_sample"),
    ({"mm": 125, "signal_97": 31}, "invalid_sample"),
    ({"mm": 8190}, "invalid_sample"),
])
async def test_invalid_front_conversion_denies_an_active_drive(sample, reason):
    world = VirtualDeskWorld()
    head = VirtualDeskHead(PIP, world)
    await head.command("armdrive")
    await head.command("drive 20 20 100")
    world.replay_tof(4, **sample)
    assert not world.armed and not any(world.motor)
    assert (await head.status())["safety"]["fault"] == reason
    assert (await head.optics_status())["optics"]["valid_mask"] == 239


@pytest.mark.parametrize("lane,mm,reason", [
    (0, 30, "floor_out_of_range"), (3, 40, "floor_out_of_range"), (4, 30, "front_obstacle"),
])
async def test_chip_valid_unsafe_range_stops_and_latches(lane, mm, reason):
    world = VirtualDeskWorld()
    head = VirtualDeskHead(PIP, world)
    await head.command("armdrive")
    await head.command("drive 40 40 150")
    world.replay_tof(lane, mm=mm)
    assert not world.armed and not any(world.motor)
    status = await head.status()
    assert status["safety"]["fault"] == reason
    assert status["safety"]["sensor"] == lane
    assert status["ranges"]["mm"][lane] == mm
    assert status["ranges"]["valid_mask"] == 31 ^ (1 << lane)
    assert (await head.optics_status())["optics"]["valid_mask"] == 255
    world.step(33)
    world.replay_tof(lane, mm=35 if lane < 4 else 31)
    assert (await head.status())["ranges"]["valid_mask"] == 31
    with pytest.raises(HeadError, match="safety interlock"):
        await head.command("armdrive")


async def test_live_front_obstacle_stops_drive_on_conversion_without_polling():
    world = VirtualDeskWorld()
    head = VirtualDeskHead(PIP, world)
    await head.command("armdrive")
    await head.command("drive 40 40 150")
    world.add_obstacle(DeskObstacle("post", world.x_mm + 30, world.y_mm - 5, 10, 10))
    world.step(32)
    assert world.armed
    world.step(1)
    assert not world.armed and not any(world.motor)
    status = await head.status()
    assert status["safety"]["fault"] == "front_obstacle"
    assert status["ranges"]["valid_mask"] == 15
    assert (await head.optics_status())["optics"]["valid_mask"] == 255


async def test_simple_image_head_reports_no_optical_sensors():
    from desk_robot.simulator import SimulatedHead

    optics = (await SimulatedHead(PIP).optics_status())["optics"]
    assert optics["present_mask"] == optics["valid_mask"] == 0
    assert optics["age_ms"] == (0,) * 8


async def test_range_and_age_are_from_same_pose_across_a_wheel_step():
    world = VirtualDeskWorld(x_mm=300.49)
    head = VirtualDeskHead(PIP, world)
    await head.command("armdrive")
    await head.command("drive 40 40 100")
    world.step(59)  # Conversion at 33 ms, then first step at 56 ms.
    assert world.measure_ranges_mm()[0] == 599
    ranges = (await head.status())["ranges"]
    assert (ranges["mm"][4], ranges["age_ms"][4]) == (600, 26)
    world.step(7)
    assert (await head.status())["ranges"]["mm"][4] == 599


async def test_held_conversion_misses_survey_before_it_expires_on_body():
    from desk_robot.virtual_spatial import _healthy

    world = VirtualDeskWorld()
    head = VirtualDeskHead(PIP, world)
    world.replay_tof(4, mm=600)
    world.step(32)
    assert _healthy(await head.status(), PIP)
    world.step(1)
    body = await head.status()
    assert body["safety"]["ready"]
    assert not _healthy(body, PIP)
