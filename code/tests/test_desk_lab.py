"""A sensor should observe the same geometry as Pip's on-board camera."""

import base64
import csv
import math
import sys
from io import BytesIO
from unittest.mock import Mock

import numpy as np
import pytest
from desk_robot import cli
from desk_robot.api import create_app
from desk_robot.config import Settings
from desk_robot.runtime import Runtime
from desk_robot.virtual_desk import DeskObject, DeskObstacle, HonestDeskVision
from fastapi.testclient import TestClient
from PIL import Image


@pytest.mark.asyncio
async def test_onboard_sensor_fusion_and_body_handoff(tmp_path, monkeypatch):
    mj = pytest.importorskip("mujoco")
    renderer = mj.Renderer
    opened = []

    def create(*args, **kwargs):
        real = renderer(*args, **kwargs)
        view = Mock(wraps=real, width=real.width, height=real.height, model=real.model)
        opened.append(view)
        return view

    monkeypatch.setattr(mj, "Renderer", create)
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
        first = await head.snapshot()
        assert await vision.detect(first, "red keys")
        world.yaw_mrad = 75
        assert await head.snapshot() != first
        world.yaw_mrad = 0
        assert await head.snapshot() == first
        assert len(opened) == 1
        opened[0].close.assert_not_called()
        assert all(world.measure_floor_safe())
        world.move_object("red keys", 355, 300)
        assert not await vision.detect(await head.snapshot(), "red keys")
        assert len(opened) == 2
        opened[0].close.assert_called_once_with()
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
        opened[-1].close.assert_called_once_with()
        assert fresh.render_pet_camera()
    finally:
        await runtime.close()
    opened[-1].close.assert_called_once_with()


def test_rangefinder_measures_gray_obstacle_without_painting_it_yellow():
    pytest.importorskip("mujoco")
    from desk_robot.desk_lab import LabDesk

    world = LabDesk()
    world.objects.clear()
    world.obstacles = {"wall": DeskObstacle("wall", 460, 260, 10, 80)}
    try:
        assert world.measure_ranges_mm()[0] == 160
        with Image.open(BytesIO(world.render_pet_camera())) as image:
            red, green, blue = np.moveaxis(np.asarray(image, dtype=np.int16), 2, 0)
            assert not np.any(np.minimum(red, green) > blue + 60)
        assert world.measure_ranges_mm()[0] == 160
    finally:
        world.release_camera()


def test_retiring_one_lab_camera_keeps_the_other_world_intact():
    pytest.importorskip("mujoco")
    from desk_robot.desk_lab import LabDesk

    first, second = LabDesk(), LabDesk()
    try:
        second.move_object("red keys", 380, 300)
        before = first.render_pet_camera()
        expected = second.render_pet_camera()
        assert before != expected
        first.release_camera()
        assert second.render_pet_camera() == expected
    finally:
        first.release_camera()
        second.release_camera()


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


@pytest.mark.parametrize("missing", ["mujoco", "cv2"])
def test_launch_reports_missing_lab_before_creating_credentials(tmp_path, monkeypatch, missing):
    monkeypatch.setitem(sys.modules, missing, None)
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


@pytest.fixture
async def lab_http(tmp_path, monkeypatch):
    import httpx
    from desk_robot.simulator import SimulatedChat, SimulatedSpeaker

    pytest.importorskip("mujoco")
    operator, tool = "o" * 40, "t" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", operator)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", tool)
    settings = cli.load_settings(cli.ROOT / "config/virtual-pet.toml", overrides={
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "empty.csv",
        "virtual_world": "mujoco", "pet_autostart_enabled": False,
    })
    robot, = settings.robots
    owner = Runtime(settings, chat=SimulatedChat(), speaker=SimulatedSpeaker(confirm_playback=True))
    app = create_app(settings, runtime=owner)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1",
    ) as client:
        yield (robot, owner, client, {"Authorization": f"Bearer {operator}"},
               {"Authorization": f"Bearer {tool}"})


async def test_s11_preview_pairs_pixels_without_motion_or_grant(lab_http):
    robot, owner, client, op, tool = lab_http
    head = owner.coordinator.heads[robot.id]
    world = head.world
    world.objects = {k: world.objects[k] for k in ("red keys", "blue block")}
    world.move_object("red keys", 380, 300)
    before = head.commands.copy()
    path = f"/v1/robots/{robot.id}/pickup"
    dest = {"relation": "beside", "target": "block"}
    request = {"target": "key", "color": "red", "destination": dest}

    async def preview():
        response = await client.post(path + "/preview", headers=op, json=request)
        assert response.status_code == 200, response.text
        assert response.json()["request"] == request
        return response.json()

    assert not robot.motion_enabled
    assert (await client.post(path + "/preview", headers=tool, json=request)).status_code == 403
    seq = head.camera_identity[1]
    visible = await preview()
    assert visible["frame_sequence"] == seq + 1 == head.camera_identity[1]
    assert visible["object"]["observed_label"] == "red key"
    assert visible["landmark"]["observed_label"] == "blue block"
    assert visible["status"] == "both_visible"
    world.objects["other block"] = DeskObject(
        "other block", 420, 390, (25, 55, 235), "block",
    )
    ambiguous = await preview()
    assert ambiguous["landmark"]["status"] == "inconclusive_multiple_candidates"
    assert ambiguous["status"] == "unresolved"
    world.set_occluded("other block", True)
    world.set_occluded("blue block", True)
    hidden = await preview()
    assert hidden["landmark"] == {"status": "camera_not_seen"}
    assert hidden["status"] == "unresolved"
    dest["target"] = "mug"
    assert (await preview())["landmark"] == {"status": "unsupported_label"}
    assert (await client.post(path, headers=tool, json=request)).status_code == 422
    dest["relation"] = "drop"
    assert (await client.post(path + "/preview", headers=op, json=request)).status_code == 422
    assert head.commands == before and not owner.coordinator.jobs


@pytest.mark.parametrize("retire", ["move", "stop", "new_frame"])
async def test_s11_preview_discards_late_evidence(lab_http, monkeypatch, retire):
    robot, owner, client, op, _ = lab_http
    head = owner.coordinator.heads[robot.id]
    api = f"/v1/robots/{robot.id}"
    vision = owner.coordinator.vision
    detect = vision.detect
    frames = []

    async def change_scene(jpeg, query):
        frames.append(jpeg)
        seen = await detect(jpeg, query)
        if query == "block":
            if retire == "move":
                head.world.move_object("blue block", 500, 300)
            elif retire == "new_frame":
                await head.snapshot()
            else:
                assert (await client.post(api + "/stop", headers=op)).status_code == 200
        return seen

    monkeypatch.setattr(vision, "detect", change_scene)
    result = await client.post(api + "/pickup/preview", headers=op, json={
        "target": "candy", "destination": {"relation": "beside", "target": "block"},
    })
    assert result.status_code == 409 and "changed" in result.json()["error"]
    assert len(frames) == 2 and frames[0] is frames[1]
    assert not owner.coordinator.jobs and not head.world.armed


@pytest.mark.parametrize("target,label,event", [
    ("key", "red keys", "hold"),
    ("candy", "wrapped candy", "hold"),
    ("key", "red keys", "stop"),
    ("key", "red keys", "stop_after_release"),
    ("key", "red keys", "slip"),
])
async def test_s11_pickup_http_retains_world_and_reports_outcome(
    lab_http, monkeypatch, target, label, event,
):
    import asyncio

    from desk_robot.proactive_brain import proactive_pickup_status_receipt

    robot, owner, client, op, headers = lab_http
    head = owner.coordinator.heads[robot.id]
    world = head.world
    item = world.objects[label]
    world.objects = {label: item}
    world.move_object(label, 380, 300)
    start = item.x_mm, item.y_mm
    capture = head.snapshot
    stopping = event in {"stop", "stop_after_release"}
    stop_ready = asyncio.Event()
    samples = []

    async def observe():
        jpeg = await capture()
        if world.jaw_lift_mm < 10:
            return jpeg
        if world.held_object == label:
            samples.append(world.clock.now_ms)
        released = samples and world.held_object is None
        if (event == "stop" and samples) or (event == "stop_after_release" and released):
            stop_ready.set()
            await asyncio.Event().wait()
        return jpeg

    if event == "slip":
        read_aux = head.aux_status
        slipped = []

        async def sample_contact():
            if samples and not slipped and world.clock.now_ms - samples[0] >= 600:
                assert len(samples) == 1 and world.held_object == label
                slipped.append(len(head.commands))
                world.release_object()
            return await read_aux()

        monkeypatch.setattr(head, "aux_status", sample_contact)

    monkeypatch.setattr(head, "snapshot", observe)
    robot.motion_enabled = True
    api = f"/v1/robots/{robot.id}"
    assert (await client.post(api + "/enable", headers=op)).status_code == 200
    request = {"target": target}
    if target == "key":
        request["color"] = "red"
    response = await client.post(api + "/pickup", headers=headers, json=request)
    assert response.status_code == 202 and response.json()["result"] is None
    job_id = response.json()["id"]
    async with asyncio.timeout(20):
        if stopping:
            await stop_ready.wait()
            if event == "stop_after_release":
                assert world.armed and len(samples) >= 2
                assert samples[-1] - samples[0] >= 3000
            at_stop = len(head.commands)
            assert (await client.post(api + "/stop", headers=op)).status_code == 200
        task = owner.coordinator.tasks[job_id]
        if not task.cancelled():
            await task
    job = (await client.get(api + "/jobs/latest-pickup", headers=headers)).json()
    assert job["id"] == job_id
    receipt = proactive_pickup_status_receipt(owner.pet, robot.id)["data"]["pickup_status"]
    assert (receipt["job_id"], receipt["state"]) == (job_id, job["state"])
    assert receipt["physical_grasp_verified"] is False
    assert head.world is world and world.objects[label] is item
    assert not world.armed
    if stopping:
        assert job["state"] == "cancelled" and job["result"] is None
        assert not any(cmd.startswith(("drive ", "lift ", "grip "))
                       for cmd in head.commands[at_stop:])
        assert world.held_object == (label if event == "stop" else None)
        assert "two frames support placement after jaw withdrawal" not in job["events"]
    elif event == "slip":
        at_loss, = slipped
        assert job["state"] == "failed" and job["result"] is None
        assert "jaw contact missing or lost" in job["error"]
        assert not any(cmd.startswith(("drive ", "lift ", "grip "))
                       for cmd in head.commands[at_loss:])
    else:
        assert job["state"] == "succeeded", job["error"]
        assert job["result"]["placed_visually_verified"]
        assert not job["result"]["physical_acceptance_pass"]
        assert len(samples) >= 2 and samples[-1] - samples[0] >= 3000
        assert world.held_object is None
        # The pickup contract verifies a return in place, never a delivery.
        assert (item.x_mm, item.y_mm) == start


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
        raised_frames = []
        capture = head.snapshot

        async def snapshot():
            jpeg = await capture()
            if world.held_object == label and world.jaw_lift_mm >= 10:
                raised_frames.append(world.clock.now_ms)
            return jpeg

        monkeypatch.setattr(head, "snapshot", snapshot)
        job = await attempt()
        assert job.state == "succeeded", job.error
        assert len(raised_frames) >= 2
        assert raised_frames[-1] - raised_frames[0] >= 3000
        assert job.result["placed_visually_verified"]
        assert job.result["physical_acceptance_pass"] is False
        assert world.held_object is None and world.objects[label].x_mm == pytest.approx(380)
        assert not any(cmd.startswith("drive ") for cmd in head.commands)
    finally:
        await app.close()


@pytest.mark.parametrize("target,label,x,y,yaw", [
    ("key", "red keys", 381, 300, -3012),
    ("key", "red keys", 380, 300, -408),
    ("candy", "wrapped candy", 380.300, 301.491, -2040),
    ("candy", "wrapped candy", 379.470, 304.458, 1851),
    ("candy", "wrapped candy", 380.994, 305.193, -2592),
])
async def test_pickup_keeps_rotated_target_in_view_through_lift(
    tmp_path, monkeypatch, target, label, x, y, yaw,
):
    pet, head, app = _interactive_pickup(tmp_path, monkeypatch, "mujoco")
    try:
        world = head.world
        world.objects = {label: world.objects[label]}
        world.move_object(label, x, y)
        world.objects[label].yaw_mrad = yaw
        pet.motion_enabled = True
        await app.operator_arm(pet.id)
        job = app.pickup(pet.id, target)
        await app.tasks[job.id]
        assert "lift 110" in head.commands
        assert job.state == "succeeded", job.error
        assert job.result["placed_visually_verified"]
        assert world.held_object is None and head.commands[-1] == "halt"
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
        assert len(observations) == len(drives) + 1, (job.error, job.events)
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


@pytest.mark.parametrize("backend", ["desk", "mujoco"])
@pytest.mark.parametrize("case", [
    "red", "blue", "duplicate", "missing", "echo",
    "preposition", "pulse", "grip", "hold", "release",
])
async def test_pickup_binds_requested_color_across_jaw_motion(
    tmp_path, monkeypatch, tokens, backend, case,
):
    from types import SimpleNamespace

    import httpx

    pet, head, coordinator = _interactive_pickup(tmp_path, monkeypatch, backend)
    world = head.world
    world.objects = {name: world.objects[name] for name in ("red keys", "blue keys")}
    color = "blue" if case == "blue" else "red"
    chosen = f"{color} keys"
    other, = world.objects.keys() - {chosen}
    start_y = 306 if case in {"red", "preposition", "pulse"} else 300
    world.move_object(chosen, 380, start_y)
    world.move_object(other, 480, 335)
    if case == "echo":
        from dataclasses import replace

        detect = coordinator.vision.detect

        async def echo_only(jpeg, label):
            return [replace(d, observed_label=None) for d in await detect(jpeg, label)]

        coordinator.vision.detect = echo_only
    if case == "duplicate":
        world.objects[other].color_rgb = world.objects[chosen].color_rgb
    if case == "missing":
        world.objects[chosen].color_rgb = world.objects[other].color_rgb
    command = head.command
    loads = []

    async def intervene(action):
        if ((case == "pulse" and action.startswith("drive "))
                or (case == "preposition" and action == "lift 60")):
            # Six mm cannot be explained by one subpixel correction.
            world.move_object(chosen, 380, 300)
        if case == "grip" and action == "grip 110":
            # The requested key is still visible. A different key makes contact.
            world.move_object(chosen, 480, 335)
            world.move_object(other, 380, 300)
        releasing = action == "grip 60" and world.held_object is not None
        result = await command(action)
        if action == "grip 110":
            loads.append(world.held_object)
        if (case == "hold" and action == "lift 110") or (case == "release" and releasing):
            world.objects[chosen].color_rgb = world.objects[other].color_rgb
        return result

    head.command = intervene
    app = create_app(coordinator.settings, runtime=SimpleNamespace(
        coordinator=coordinator, close=coordinator.close,
    ))
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost",
        headers={"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"},
    ) as client:
        pet.motion_enabled = True
        uri = f"/v1/robots/{pet.id}/pickup"
        request = {"target": "key", "color": color}
        assert (await client.post(uri, json=request)).status_code == 409
        await coordinator.operator_arm(pet.id)
        for invalid in ("purple", None, ["red"], "red or blue"):
            assert (await client.post(uri, json={**request, "color": invalid})).status_code == 422
        assert len(await coordinator.vision.detect(await head.snapshot(), "key")) == 2
        if case == "blue":
            # Deferral must keep the cue across the new preflight.
            coordinator.set_voice_state(active_robots={pet.id})
            accepted = await client.post(f"{uri}?defer_on_voice=true", json=request)
            assert accepted.status_code == 202 and accepted.json()["job_id"] is None
            coordinator.set_voice_state(active_robots=set())
            dispatched = await coordinator.dispatch_next_deferred()
            assert dispatched is not None
            job_id = dispatched.id
        else:
            accepted = await client.post(uri, json=request)
            assert accepted.status_code == 202, accepted.text
            job_id = accepted.json()["id"]
        await coordinator.tasks[job_id]
        assert pet.id not in coordinator.permits
        job = (await client.get(f"/v1/robots/{pet.id}/jobs/latest-pickup")).json()
        assert job["id"] == job_id and head.commands[-1] == "halt"
        if case in {"red", "blue"}:
            assert job["state"] == "succeeded", job
            assert job["result"]["color"] == color and job["result"]["target"] == "key"
            assert job["result"]["placed_visually_verified"]
            assert job["result"]["physical_acceptance_pass"] is False
            assert loads == [chosen] and world.held_object is None
            assert world.objects[other].x_mm == 480
            assert world.objects[chosen].y_mm == pytest.approx(start_y)
        else:
            assert job["state"] == "failed" and job["result"] is None, job
            if case in {"missing", "duplicate", "echo"}:
                assert not loads and "grip 60" not in head.commands
            elif case in {"preposition", "pulse"}:
                assert not loads and "moved" in job["error"]
            elif case == "grip":
                assert loads == [other] and "lift 110" not in head.commands
            elif case == "hold":
                assert loads == [chosen] and head.commands.count("grip 60") == 1
            else:
                assert loads == [chosen] and world.held_object is None


@pytest.mark.parametrize("target", ["key", "candy"])
async def test_foreshortened_blue_wrapper_cannot_stand_in_for_a_key(tmp_path, monkeypatch, target):
    pet, head, app = _interactive_pickup(tmp_path, monkeypatch, "mujoco")
    world = head.world
    wrapper = world.objects["wrapped candy"]
    wrapper.color_rgb = (25, 55, 235)
    world.objects = {wrapper.name: wrapper}
    world.move_object(wrapper.name, 379.55, 300)
    try:
        pet.motion_enabled = True
        await app.operator_arm(pet.id)
        job = app.pickup(pet.id, target, color="blue")
        await app.tasks[job.id]
        if target == "key":
            assert job.state == "failed" and "grip 110" not in head.commands
        else:
            assert job.state == "succeeded", (job.events, job.error)
            assert job.result["placed_visually_verified"] and world.held_object is None
    finally:
        await app.close()


@pytest.mark.parametrize("forward,left", [
    (120, -90), (80, 0), (100, 0), (130, 0), (150, 35), (210, 45), (295, 0),
])
async def test_mujoco_blue_block_is_not_candy_even_with_a_partly_hidden_edge(forward, left):
    pytest.importorskip("mujoco")
    from desk_robot.desk_lab import LabDesk

    world = LabDesk()
    if (forward, left) != (120, -90):
        world.objects = {"blue block": world.objects["blue block"]}
        world.move_object("blue block", world.x_mm + forward, world.y_mm + left)
    jpeg = world.render_pet_camera()
    vision = HonestDeskVision()
    assert len(await vision.detect(jpeg, "blue block")) == 1
    assert not await vision.detect(jpeg, "blue candy")
    if (forward, left) == (120, -90):
        # The default image includes the blue key and real yellow wrapper.
        assert len(await vision.detect(jpeg, "blue key")) == 1
        assert [d.observed_label for d in await vision.detect(jpeg, "candy")] == ["yellow candy"]
    else:
        # The narrow yellow line behind the cube is also not a wrapper.
        assert not await vision.detect(jpeg, "key")
        assert not await vision.detect(jpeg, "candy")


@pytest.mark.parametrize("use_color", [False, True])
@pytest.mark.parametrize("target,shape,color,rgb,forward,left,yaw", [
    ("key", "block", "blue", (25, 55, 235), 80, 0, 0),
    ("candy", "tape", "yellow", (240, 210, 25), 72, -2, 2097),
    ("candy", "block", "blue", (25, 55, 235), 80, 0, 0),
    ("candy", "key", "red", (235, 25, 25), 79.664, 0.069, 2034),
    ("candy", "key", "blue", (25, 55, 235), 77, 8, 1191),
    ("candy", "key", "green", (25, 185, 30), 78, -14, -736),
    ("key", "candy", "yellow", (240, 210, 25), 77, 6, 2940),
    ("candy", "key", "red", (235, 25, 25), 70, -9, -1263),
    ("key", "tape", "red", (235, 25, 25), 69, 1, 2952),
    ("key", "tape", "red", (235, 25, 25), 74, -6, -2922),
    ("key", "tape", "red", (235, 25, 25), 73, 4, 523),
    ("candy", "key", "red", (235, 25, 25), 70, -7, -1106),
    ("candy", "key", "red", (235, 25, 25), 71, 10, -2127),
    ("candy", "key", "green", (25, 185, 30), 71, -8, -1407),
    ("candy", "tape", "yellow", (240, 210, 25), 67, 3, -918),
    ("key", "tape", "green", (25, 185, 30), 69, -5, -2891),
])
async def test_mujoco_occluded_distractor_cannot_start_pickup(
    tmp_path, monkeypatch, target, shape, color, rgb, forward, left, yaw, use_color,
):
    pet, head, app = _interactive_pickup(tmp_path, monkeypatch, "mujoco")
    world = head.world
    world.objects = {"object": DeskObject(
        "object", world.x_mm + forward, world.y_mm + left, rgb, shape, yaw_mrad=yaw,
    )}
    try:
        pet.motion_enabled = True
        await app.operator_arm(pet.id)
        job = app.pickup(pet.id, target, color=color if use_color else None)
        await app.tasks[job.id]
        assert job.state == "failed" and "ambiguous" in job.error
        assert not any(cmd.startswith(("drive ", "grip ", "lift ")) for cmd in head.commands)
        assert head.commands[-1] == "halt"
    finally:
        await app.close()


@pytest.mark.parametrize("yaw,forward,left", [
    (9, 79.617, 1.781), (785, 150, 35), (1450, 145, 0), (-1571, 165, -28), (1720, 175, 42),
])
async def test_mujoco_off_axis_key_has_one_unambiguous_label(yaw, forward, left):
    pytest.importorskip("mujoco")
    from desk_robot.desk_lab import LabDesk

    world = LabDesk()
    world.objects = {"red keys": world.objects["red keys"]}
    world.objects["red keys"].yaw_mrad = yaw
    world.move_object("red keys", world.x_mm + forward, world.y_mm + left)
    jpeg = world.render_pet_camera()
    vision = HonestDeskVision()
    assert [d.observed_label for d in await vision.detect(jpeg, "key")] == ["red key"]
    for other in ("tape", "block", "candy"):
        assert not await vision.detect(jpeg, other)


@pytest.mark.parametrize("yaw", [430, 785])
async def test_partial_rotated_key_can_be_unknown_but_not_a_wrapper_or_roll(yaw):
    pytest.importorskip("mujoco")
    from desk_robot.desk_lab import LabDesk

    world = LabDesk()
    world.objects = {"red keys": world.objects["red keys"]}
    world.objects["red keys"].yaw_mrad = yaw
    world.move_object("red keys", 380, 300)
    detections = await HonestDeskVision().detect(world.render_pet_camera(), "red")
    assert {d.observed_label for d in detections} <= {"red key"}


@pytest.mark.parametrize("name,yaw", [("red keys", 117), ("blue keys", 640)])
async def test_post_cutting_key_in_half_leaves_its_bow_unidentified(name, yaw):
    pytest.importorskip("mujoco")
    from desk_robot.desk_lab import LabDesk

    world = LabDesk()
    world.objects = {name: world.objects[name]}
    world.objects[name].yaw_mrad = yaw
    world.move_object(name, 475, 300)
    world.obstacles = {"post": DeskObstacle("post", 412, 292, 9, 8)}
    vision = HonestDeskVision()
    assert not await vision.detect(world.render_pet_camera(), name.split()[0])


@pytest.mark.parametrize("name,yaw,forward,left", [
    ("red keys", 910, 230, -42), ("red keys", 1450, 230, -42),
    ("red keys", 1720, 230, 42), ("red tape", 1180, 230, -42),
    ("red tape", 1450, 85, 0), ("red tape", 1450, 200, -42),
    ("red tape", 1450, 230, 42), ("red tape", 1720, 85, 0),
    ("red tape", 1720, 230, 42),
    ("red keys", 0, 82, -28), ("red keys", 250, 82, -28),
    ("red keys", 1500, 165, -28), ("red keys", 3000, 82, -28),
    ("red tape", 500, 82, 12), ("red tape", 3000, 82, 12),
    ("red tape", 785, 80, 0), ("red tape", 1450, 85, 42),
])
async def test_one_obscured_object_cannot_become_two_or_change_kind(name, yaw, forward, left):
    pytest.importorskip("mujoco")
    from desk_robot.desk_lab import LabDesk

    world = LabDesk()
    obj = world.objects[name]
    world.objects = {name: obj}
    obj.yaw_mrad = yaw
    world.move_object(name, world.x_mm + forward, world.y_mm + left)
    jpeg = world.render_pet_camera()
    vision = HonestDeskVision()
    found = await vision.detect(jpeg, "red")
    assert len(found) <= 1
    if found:
        assert found[0].observed_label == ("red key" if name == "red keys" else "red tape")


@pytest.mark.parametrize("name,color,yaw,forward,left,wrong", [
    ("red keys", "green", -383, 130, 34, "tape"),
    ("red keys", "blue", -426, 84, 35, "candy"),
    ("blue block", "green", 1882, 87, -22, "key"),
    ("blue block", "green", 1333, 85, -3, "key"),
])
async def test_shadow_or_split_silhouette_cannot_start_wrong_grip(
    tmp_path, monkeypatch, name, color, yaw, forward, left, wrong,
):
    pet, head, app = _interactive_pickup(tmp_path, monkeypatch, "mujoco")
    world = head.world
    obj = world.objects[name]
    world.objects = {name: obj}
    obj.color_rgb = (25, 185, 30) if color == "green" else (25, 55, 235)
    obj.yaw_mrad = yaw
    world.move_object(name, world.x_mm + forward, world.y_mm + left)
    try:
        jpeg = world.render_pet_camera()
        assert not await app.vision.detect(jpeg, f"{color} {wrong}")
        if wrong != "tape":
            pet.motion_enabled = True
            await app.operator_arm(pet.id)
            job = app.pickup(pet.id, wrong, color=color)
            await app.tasks[job.id]
            assert job.state == "failed"
            assert not any(cmd.startswith(("drive ", "grip ", "lift ")) for cmd in head.commands)
    finally:
        await app.close()


async def test_rotated_pickup_replay_preserves_successful_returns():
    pytest.importorskip("mujoco")
    from replay_rotated_pickup import FIELDS, replay

    rows = [dict(zip(FIELDS, row, strict=True)) async for row in replay()]
    assert len(rows) == 64
    placed = {(str(r["seed"]), r["object"]) for r in rows if r["outcome"] == "placed"}
    with (cli.ROOT.parent / "docs/records/rotated-pickup.csv").open(newline="") as archive:
        baseline = {(r["seed"], r["object"]) for r in csv.DictReader(archive)
                    if r["outcome"] == "placed"}
    assert {kind for _, kind in baseline} == {"key", "candy"}
    assert baseline <= placed, baseline - placed


@pytest.mark.asyncio
@pytest.mark.parametrize("yaw, expected", [(0, (1300, 162)), (math.pi * 1000, (162, 1300))])
async def test_dock_range_and_beacon_at_opposite_headings(yaw, expected):
    pytest.importorskip("mujoco")
    from desk_robot.desk_lab import LabDesk
    from desk_robot.dock_ir import validate_motion_ir
    from desk_robot.virtual_desk import VirtualDeskHead

    world = LabDesk(
        x_mm=300, y_mm=300, yaw_mrad=yaw,
        objects={"block": DeskObject("block", 520, 450, (235, 25, 25), "block")},
    )
    head = VirtualDeskHead("pip", world)
    try:
        world.step(300)
        status = await head.status()
        front, sides = status["ranges"], status["side_ranges"]
        # The dock face is at 120 + 18 mm. The opposite ray has no hit.
        assert front["valid_mask"] & 16 and sides["valid_mask"] & 4
        assert (front["mm"][4], sides["mm"][2]) == expected
        assert not sides["motion_certified"]
        both = await head.ir_status()
        assert both["match"] and both["left_age_ms"] == both["right_age_ms"] == 0
        assert both["provenance_source"] == "virtual"
        for key in ("motor_authorized", "charging_authorized", "physical_qualified"):
            assert both[key] is False
        with pytest.raises(ValueError, match="Virtual NEC"):
            validate_motion_ir(both, "pip", expected_dock_id=1, elapsed_ms=0)

        world.set_dock_state(left_ir=False)
        world.step(300)
        masked = await head.ir_status()
        assert not masked["match"] and not masked["left_valid"] and masked["right_valid"]
        assert masked["left_seq"] == both["left_seq"] and masked["left_age_ms"] == 300
        assert masked["right_seq"] > both["right_seq"] and masked["right_age_ms"] == 0
        assert (world.x_mm, world.y_mm, world.yaw_mrad) == pytest.approx((300, 300, yaw))
        assert not world.armed and world.motor == (0, 0) and not head.commands
    finally:
        world.release_camera()
