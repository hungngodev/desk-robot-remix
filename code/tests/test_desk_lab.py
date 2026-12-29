"""A sensor should observe the same geometry as Pip's on-board camera."""

import base64
import math
import sys
from io import BytesIO

import pytest
from desk_robot import cli
from desk_robot.api import create_app
from desk_robot.config import Settings
from desk_robot.runtime import Runtime
from desk_robot.virtual_desk import DeskObstacle, HonestDeskVision
from fastapi.testclient import TestClient
from PIL import Image


@pytest.mark.asyncio
async def test_onboard_sensor_fusion_and_body_handoff(tmp_path):
    pytest.importorskip("mujoco")
    settings = Settings(
        mode="simulation",
        virtual_interactive=True,
        virtual_world="mujoco",
        robots=[{"id": "pip", "name": "Pip", "token_env": "PIP_HEAD_TOKEN"}],
        memory_dir=tmp_path,
    )
    runtime = await Runtime.create(settings)
    try:
        head = runtime.coordinator.heads["pip"]
        world = runtime.world_for("pip")
        world.objects = {"red keys": world.objects["red keys"]}
        vision = HonestDeskVision()
        assert await vision.detect(await head.snapshot(), "red keys")
        assert all(world.measure_floor_safe())
        world.move_object("red keys", 355, 300)
        assert not await vision.detect(await head.snapshot(), "red keys")
        world.move_object("red keys", 520, 300)
        world.obstacles["book"] = DeskObstacle("book", 415, 230, 35, 140)
        assert not await vision.detect(await head.snapshot(), "red keys")
        assert (await head.status())["ranges"]["mm"][4] == 115
        world.range_fault_lanes.add(0)
        assert not (await head.status())["ranges"]["valid_mask"] & 16
        world.yaw_mrad = math.pi * 1000
        world.step(60)
        assert (await head.status())["side_ranges"]["mm"][2] == 115
        world.x_mm = 40
        assert world.measure_floor_safe() == [False, False, True, True]
        fresh = runtime.replace_virtual_body("pip")
        assert type(fresh) is type(world)
        assert not fresh.armed
    finally:
        await runtime.close()


@pytest.mark.parametrize("swap", [False, True])
async def test_restart_keeps_game_without_previous_authority_or_live_evidence(tmp_path, swap):
    settings = Settings(
        mode="simulation",
        virtual_interactive=True,
        memory_dir=tmp_path,
        robots=[{"id": "pip", "name": "Pip", "token_env": "PIP_HEAD_TOKEN"}],
    )
    runtime = await Runtime.create(settings)
    try:
        desk = runtime.world_for("pip")
        desk.move_object("red keys", 622, 211)
        desk.set_occluded("blue block", True)
        desk.obstacles["cup"] = DeskObstacle("cup", 451, 146, 65, 65)
        desk.armed = True
        desk.motor = (55, 55)
        desk.set_dock_state(seated=True)
        if swap:
            runtime.replace_virtual_body("pip")
    finally:
        await runtime.close()
    reopened = await Runtime.create(settings)
    try:
        world = reopened.world_for("pip")
        assert world.objects["red keys"].x_mm == 622
        assert world.objects["blue block"].occluded
        assert world.obstacles["cup"].height_mm == 65
        assert not world.dock.seated and not world.armed and world.motor == (0, 0)
        assert world.body_boot != desk.body_boot
        assert not reopened.settings.robot("pip").motion_enabled
    finally:
        await reopened.close()


@pytest.mark.parametrize("backend", ["desk", "mujoco"])
def test_camera_preview_is_local_and_does_not_change_capture(tmp_path, monkeypatch, backend):
    if backend == "mujoco":
        pytest.importorskip("mujoco")
    for key in ("API", "TOOL", "SPEECH"):
        monkeypatch.setenv(f"DESK_ROBOT_{key}_TOKEN", key * 16)
    settings = Settings(
        mode="simulation",
        virtual_interactive=True,
        virtual_world=backend,
        pet_autostart_enabled=False,
        robots=[{"id": "pip", "name": "Pip", "token_env": "PIP_HEAD_TOKEN"}],
        camera_enabled=False,
        memory_dir=tmp_path,
    )
    path = "/ui/api/pet/pip/desk/preview"
    with TestClient(create_app(settings)) as client:
        assert client.get(path).status_code == 403
        assert client.get("/ui").is_success
        assert client.get(path, headers={"origin": "https://outside.example"}).status_code == 403
        response = client.get(path)
        assert response.headers["cache-control"] == "no-store"
        shot = response.json()
        for key in ("onboard", "overhead"):
            if key == "overhead" and backend == "desk":
                assert shot[key] is None
                continue
            with Image.open(BytesIO(base64.b64decode(shot[key], validate=True))) as img:
                assert img.format == "JPEG"
                img.verify()
        assert shot["onboard"] != shot["overhead"]
        assert not settings.camera_enabled


def test_launch_reports_missing_lab_before_creating_credentials(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "mujoco", None)
    args = cli._build_parser().parse_args(["launch", "--world", "mujoco", "--check-only"])
    profile = cli.load_settings(cli.ROOT / "config/virtual-pet.toml")
    with pytest.raises(ValueError, match="--extra lab"):
        cli._launch_virtual_pet(args, profile, tmp_path / "private.env")
    assert not (tmp_path / "private.env").exists()


@pytest.mark.parametrize("label", ["red keys", "wrapped candy"])
async def test_grasp_geometry_moves_with_jaws_without_changing_camera_pose(label):
    pytest.importorskip("mujoco")
    from desk_robot.desk_lab import LabDesk
    from desk_robot.virtual_desk import VirtualDeskHead

    world = LabDesk()
    world.objects = {label: world.objects[label]}
    world.move_object(label, 380, 300)
    head = VirtualDeskHead("pip", world)
    await head.command("arm")
    resting = world._scene()
    n_geoms = world._model.ngeom
    eye = resting.cam("eyes").xpos.copy()
    await head.command("grip 110")
    assert world.held_object == label
    closed = world._scene()
    assert world._model.ngeom == n_geoms
    image = await head.snapshot()
    vision = HonestDeskVision()
    initial, = await vision.detect(image, label)
    heights = closed.geom_xpos[:, 2].copy()
    await head.command("lift 110")
    raised = world._scene()
    assert raised.cam("eyes").xpos == pytest.approx(eye)
    # Count both jaws and all parts of the object. Geometry is the oracle,
    # while the pet sees only the scene through the fixed onboard camera.
    moved = raised.geom_xpos[:, 2] - heights
    assert len(moved[moved > 0]) == (6 if label == "red keys" else 3)
    assert all(distance == pytest.approx(0.020) for distance in moved if distance > 0)
    lifted, = await vision.detect(await head.snapshot(), label)
    assert lifted.observed_label == initial.observed_label
    assert lifted.center[1] < initial.center[1]
    await head.command("lift 60")
    await head.command("grip 60")
    assert world.held_object is None
    assert await head.snapshot() == image


@pytest.mark.parametrize("yaw_mrad", [785, 1571, -1571, 3141])
async def test_key_ring_pose_survives_grip_turn_release_and_body_swap(yaw_mrad):
    pytest.importorskip("mujoco")
    from desk_robot.desk_lab import LabDesk
    from desk_robot.virtual_desk import VirtualDeskHead

    def ring_mm(world):
        data = world._scene()
        ring, = (
            i for i in range(world._model.ngeom)
            if world._model.geom_type[i] == world._mj.mjtGeom.mjGEOM_CYLINDER
            and world._model.geom_size[i, 0] < .02
        )
        return tuple(float(coord) * 1000 for coord in data.geom_xpos[ring])

    world = LabDesk(yaw_mrad=yaw_mrad)
    world.objects = {"red keys": world.objects["red keys"]}
    yaw = yaw_mrad / 1000
    x = world.x_mm + 80 * math.cos(yaw)
    y = world.y_mm + 80 * math.sin(yaw)
    world.move_object("red keys", x, y)
    head = VirtualDeskHead("pip", world)
    await head.command("arm")
    resting = ring_mm(world)
    assert resting == pytest.approx((x, y + 17, 2))
    await head.command("grip 110")
    assert world.held_object == "red keys"
    assert ring_mm(world) == pytest.approx(resting)

    await head.command("lift 110")
    await head.command("drive 40 -40 100")
    world.step(100)
    assert world.yaw_mrad != yaw_mrad
    # Rotate the original off-centre feature about the chassis, including
    # a turn through the signed angle boundary.
    turn = world.yaw_mrad / 1000 - yaw
    dx, dy = resting[0] - world.x_mm, resting[1] - world.y_mm
    expected = (
        world.x_mm + dx * math.cos(turn) - dy * math.sin(turn),
        world.y_mm + dx * math.sin(turn) + dy * math.cos(turn),
    )
    assert ring_mm(world) == pytest.approx((*expected, 22))
    await head.command("lift 60")
    await head.command("grip 60")
    assert world.held_object is None
    assert ring_mm(world) == pytest.approx((*expected, 2))
    assert ring_mm(world.copy_scene_for_body()) == pytest.approx((*expected, 2))
    await head.command("grip 110")
    assert world.held_object == "red keys"
    assert ring_mm(world) == pytest.approx((*expected, 2))


def test_desk_object_yaw_roundtrip_and_default_for_older_scenes(tmp_path):
    import json

    from desk_robot.virtual_desk import VirtualDeskWorld

    desk = VirtualDeskWorld()
    desk.objects["red keys"].yaw_mrad = 731.25
    desk.save(tmp_path, "pip")
    restored = VirtualDeskWorld.resume(tmp_path, "pip")
    assert restored.objects["red keys"].yaw_mrad == 731.25
    path = tmp_path / "pip.desk.json"
    saved = json.loads(path.read_text())
    del saved["objects"]["red keys"]["yaw_mrad"]
    path.write_text(json.dumps(saved))
    assert VirtualDeskWorld.resume(tmp_path, "pip").objects["red keys"].yaw_mrad == 0


def test_virtual_floor_beams_distinguish_jaw_interference_from_support():
    pytest.importorskip("mujoco")
    from desk_robot.desk_lab import LabDesk

    class ObstructedDesk(LabDesk):
        def floor_sites_mm(self):
            return ((55, 22), (55, -22), (-55, 22), (-55, -22))

    obstructed = ObstructedDesk()
    assert obstructed._scene().sensordata[4:] == pytest.approx([.019, .019, .035, .035])
    assert obstructed.measure_floor_safe() == [False, False, True, True]
    desk = LabDesk()
    for angle in range(60, 111, 5):
        desk.lift_angle = angle
        assert desk._scene().sensordata[4:] == pytest.approx([.035] * 4)
        assert all(desk.measure_floor_safe())
    desk.x_mm = 816
    assert desk.measure_floor_safe() == [False, False, True, True]


@pytest.mark.parametrize("label,forward,left,yaw", [
    ("red keys", 62, 15, 0), ("blue block", 55, -18, 785),
    ("red tape", 55, 18, 0), ("wrapped candy", 62, -15, -1571),
])
def test_floor_rays_clear_offset_payloads_during_lift(label, forward, left, yaw):
    pytest.importorskip("mujoco")
    from desk_robot.desk_lab import LabDesk

    desk = LabDesk(yaw_mrad=yaw)
    desk.objects = {label: desk.objects[label]}
    c, s = math.cos(yaw / 1000), math.sin(yaw / 1000)
    desk.move_object(label, desk.x_mm + forward * c - left * s, desk.y_mm + forward * s + left * c)
    assert all(desk.measure_floor_safe())
    desk.close_jaws()
    assert desk.held_object == label
    for angle in (60, 65, 75, 85, 100, 110):
        desk.lift_angle = angle
        assert desk._scene().sensordata[4:] == pytest.approx([.035] * 4)
        assert all(desk.measure_floor_safe())
    desk.x_mm = 890
    assert not all(desk.measure_floor_safe())


def _interactive_pickup(tmp_path, monkeypatch, backend):
    import asyncio
    from types import SimpleNamespace

    from desk_robot import controller, grasp_feedback
    from desk_robot.virtual_desk import VirtualDeskClock, VirtualDeskHead

    if backend == "mujoco":
        pytest.importorskip("mujoco")
    settings = cli.load_settings(cli.ROOT / "config/virtual-pet.toml", overrides={
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "empty.csv",
    })
    settings.virtual_world = backend
    pet, = settings.robots
    assert not pet.motion_enabled
    world = Runtime.virtual_desk_type(settings)()
    head = VirtualDeskHead(pet.id, world)
    app = controller.Coordinator(settings, {pet.id: head}, Runtime._build_vision(settings))
    clock = VirtualDeskClock()
    heartbeat = asyncio.Event()

    async def advance(seconds):
        remaining = max(1, round(seconds * 1_000_000))
        while remaining:
            step = min(remaining, 100_000 - clock.now_us % 100_000)
            clock.advance_us(step)
            world.step(step // 1000)
            remaining -= step
            if not clock.now_us % 100_000:
                heartbeat.set()
            await asyncio.sleep(0)

    monkeypatch.setattr(grasp_feedback, "time", SimpleNamespace(monotonic=lambda: clock.now_s))
    monkeypatch.setattr(grasp_feedback, "asyncio", SimpleNamespace(sleep=advance))

    class PulseClock:
        def __getattr__(self, name):
            return getattr(asyncio, name)

        async def sleep(self, delay):
            if delay == 0.1:
                await heartbeat.wait()
                heartbeat.clear()
            else:
                await advance(delay)

    monkeypatch.setattr(controller, "asyncio", PulseClock())
    return pet, head, app


@pytest.mark.parametrize("backend", ["desk", "mujoco"])
@pytest.mark.parametrize("target,label,swap", [
    ("key", "red keys", None), ("candy", "wrapped candy", None),
    ("key", "red keys", "grip"), ("key", "red keys", "release"),
])
async def test_interactive_profile_observes_lift_and_replacement(
    tmp_path, monkeypatch, backend, target, label, swap,
):
    pet, head, app = _interactive_pickup(tmp_path, monkeypatch, backend)
    world = head.world

    async def attempt():
        await app.operator_arm(pet.id)
        job = app.pickup(pet.id, target)
        await app.tasks[job.id]
        return job

    try:
        pet.motion_enabled = True
        if swap:
            # Move the substitute into the same spot between observations.
            # Both detections match "key" and only the visible colour differs.
            world.objects = {name: world.objects[name] for name in ("red keys", "blue keys")}
            world.move_object("red keys", 380, 300)
            world.move_object("blue keys", 160, 300)
            command = head.command

            def substitute():
                world.move_object("red keys", 160, 300)
                world.move_object("blue keys", 380, 300)

            async def swap_key(action):
                if swap == "grip" and action == "grip 110":
                    substitute()
                opening = action == "grip 60" and world.held_object is not None
                result = await command(action)
                if swap == "release" and opening:
                    substitute()
                return result

            head.command = swap_key
            job = await attempt()
            assert job.state == "failed" and "appearance" in job.error, job.error
            assert job.result is None and head.commands[-1] == "halt"
            assert world.held_object == ("blue keys" if swap == "grip" else None)
            if swap == "grip":
                assert "lift 110" not in head.commands
            return
        if target == "key":
            ambiguous = await attempt()
            assert ambiguous.state == "failed" and "ambiguous" in ambiguous.error, ambiguous.error
            assert "grip 110" not in head.commands
        world.objects = {label: world.objects[label]}
        world.move_object(label, 355, 300)
        assert not await app.vision.detect(await head.snapshot(), label)
        world.move_object(label, 450, 300)
        distant = await attempt()
        assert distant.state == "failed" and "outside calibrated" in distant.error, distant.error
        assert "grip 110" not in head.commands
        world.move_object(label, 380, 300)
        job = await attempt()
        assert job.state == "succeeded", job.error
        assert job.result["placed_visually_verified"]
        assert job.result["physical_acceptance_pass"] is False
        assert world.held_object is None and world.objects[label].x_mm == pytest.approx(380)
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
    finally:
        await app.close()


@pytest.mark.parametrize("backend,target,label,x,offset,travel", [
    ("desk", "key", "red keys", 380, 6, 0),
    ("mujoco", "key", "red keys", 380, 6, 0),
    ("desk", "candy", "wrapped candy", 380, -6, 0),
    ("mujoco", "candy", "wrapped candy", 380, -6, 0),
    ("desk", "key", "red keys", 379, 4, -1),
    ("mujoco", "candy", "wrapped candy", 381, 4, 1),
])
@pytest.mark.parametrize("stalled", [False, True])
async def test_interactive_pickup_steers_on_pixels_before_closing(
    tmp_path, monkeypatch, backend, target, label, x, offset, travel, stalled,
):
    pet, head, app = _interactive_pickup(tmp_path, monkeypatch, backend)
    world = head.world
    world.objects = {label: world.objects[label]}
    world.move_object(label, x, 300 + offset)
    world.set_wheel_stall(stalled)
    try:
        pet.motion_enabled = True
        await app.operator_arm(pet.id)
        job = app.pickup(pet.id, target)
        await app.tasks[job.id]
        drives = [cmd for cmd in head.commands if cmd.startswith("drive ")]
        assert 1 < len(drives) < 24, (job.events, job.error)
        observations = [event for event in job.events if event.startswith("observe ")]
        assert len(observations) == len(drives) + 1
        assert not any(world.motor) and head.commands[-1] == "halt"
        if stalled:
            assert job.state == "failed" and "no visible progress" in job.error
            assert "grip 110" not in head.commands and not world.yaw_mrad
            return
        assert job.state == "succeeded", (job.events, job.error)
        assert job.result["placed_visually_verified"]
        assert job.result["physical_acceptance_pass"] is False
        assert world.yaw_mrad * offset > 0
        if travel:
            assert (world.x_mm - 300) * travel > 0
        assert world.held_object is None
        assert (world.objects[label].x_mm, world.objects[label].y_mm) == pytest.approx(
            (x, 300 + offset)
        )
    finally:
        await app.close()


async def test_pickup_stops_current_pulse_when_permission_is_withdrawn(tmp_path, monkeypatch):
    from desk_robot import controller

    pet, head, app = _interactive_pickup(tmp_path, monkeypatch, "desk")
    world = head.world
    world.objects = {"red keys": world.objects["red keys"]}
    world.move_object("red keys", 380, 306)
    advance = controller.asyncio.sleep

    async def withdraw(delay):
        driving = any(world.motor)
        await advance(delay)
        if driving and delay > 0.1:
            pet.motion_enabled = False

    monkeypatch.setattr(controller.asyncio, "sleep", withdraw)
    try:
        pet.motion_enabled = True
        await app.operator_arm(pet.id)
        job = app.pickup(pet.id, "key")
        await app.tasks[job.id]
        assert job.state == "failed" and not pet.motion_enabled
        assert sum(cmd.startswith("drive ") for cmd in head.commands) == 1
        assert "grip 110" not in head.commands
        assert [cmd for cmd in head.commands if cmd in {"stop", "halt"}] == ["stop", "halt"]
        assert not any(world.motor)
    finally:
        await app.close()


@pytest.mark.parametrize("height", [22, 29, 30, 35, 1300, 1301])
async def test_virtual_floor_mount_respects_body_wire_interval(monkeypatch, height):
    from desk_robot import virtual_desk

    monkeypatch.setattr(virtual_desk, "FLOOR_TOF_HEIGHT_MM", height)
    world = virtual_desk.VirtualDeskWorld()
    head = virtual_desk.VirtualDeskHead("pip", world)
    status = await head.status()
    supported = 30 <= height <= 1300
    assert status["ranges"]["mm"][:4] == [height if supported else 0] * 4
    assert status["ranges"]["valid_mask"] & 15 == (15 if supported else 0)
    assert status["safety"]["ready"] is supported
    if not supported:
        assert status["safety"]["fault"] == "floor_out_of_range"
        assert not any(world.measure_local_depth())
