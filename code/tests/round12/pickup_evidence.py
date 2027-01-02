"""S11: compare jaw loss reports, closure identity and a moved obstruction on the virtual desk."""
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest
from desk_robot.proactive_brain import proactive_pickup_status_receipt
from desk_robot.virtual_desk import DeskObstacle, HonestDeskVision
from test_desk_lab import _interactive_pickup


@pytest.mark.parametrize("case", ["loaded", "empty", "stale", "repeat", "slip"])
async def test_pickup_status_distinguishes_loss_from_no_contact(tmp_path, monkeypatch, case):
    pet, head, app = _interactive_pickup(tmp_path, monkeypatch, "desk")
    world = head.world
    label = "red keys"
    world.objects = {label: world.objects[label]}
    world.move_object(label, 383 if case == "empty" else 380, 300)
    command, read = head.command, head.aux_status
    samples = []

    async def move(action):
        result = await command(action)
        if action == "lift 110" and head.commands.count(action) == 1:
            assert world.held_object == label
            if case == "slip":
                world.move_object(label, 396, 300)
        return result

    async def observe():
        packet = await read()
        force = packet["force"]
        raised = "lift 110" in head.commands
        if raised and case in {"stale", "repeat"}:
            assert world.held_object == label
            assert samples and not samples[-1][0] and samples[-1][2] >= 2400
            if case == "stale":
                force.update(jaw_age_ms=500, jaw_valid=False, valid=False)
            else:
                assert force["jaw_valid"] and force["jaw_age_ms"] < 500
                assert force["jaw_seq"] != samples[-1][1]
                force["jaw_seq"] = samples[-1][1]
            force["adc"][1] = 120
        samples.append((raised, force["jaw_seq"], force["adc"][1], force["jaw_valid"]))
        return packet

    monkeypatch.setattr(head, "command", move)
    monkeypatch.setattr(head, "aux_status", observe)
    try:
        pet.motion_enabled = True
        await app.operator_arm(pet.id)
        job = app.pickup(pet.id, "key")
        await app.tasks[job.id]
        registry = SimpleNamespace(coordinator_jobs=app.jobs)
        status = proactive_pickup_status_receipt(registry, pet.id)["data"]["pickup_status"]
        assert status["job_id"] == job.id[:32] and status["state"] == job.state
        assert not status["physical_grasp_verified"] and not any(world.motor)
        assert head.commands[-1] == "halt" and not app.has_motion_authority(pet.id)
        print(case, samples[:4], samples[-1:], job.error, status)
        assert ("lift 110" in head.commands) == (case != "empty")
        if case == "loaded":
            assert job.state == "succeeded" and job.result["placed_visually_verified"]
        else:
            assert job.state == "failed" and job.result is None and "jaw" in job.error
            assert samples[-1][2] < 2400 and samples[-1][3] == (case != "stale")
            if case != "empty":
                assert any(not up and raw >= 2400 and valid for up, _, raw, valid in samples)
                assert samples[-1][0]
                assert (samples[-1][1] == samples[-2][1]) == (case == "repeat")
                assert world.held_object == (None if case == "slip" else label)
        assert job._terminal_stop == "acknowledged"
        assert status["object_lost"] is (case == "slip")
    finally:
        await app.close()


@pytest.mark.parametrize("case", ["steady", "same-color-shape-change", "identical-key"])
async def test_same_color_substitute_at_jaw_close(tmp_path, monkeypatch, case):
    pet, head, app = _interactive_pickup(tmp_path, monkeypatch, "desk")
    world = head.world
    original = world.objects["red keys"]
    substitute = replace(original, name="replacement", x_mm=160, y_mm=300,
                         shape="candy" if case == "same-color-shape-change" else "key")
    world.objects = {original.name: original, substitute.name: substitute}
    world.move_object(original.name, 380, 300)
    capture = head.snapshot
    command = head.command
    frames = []
    contacts = []
    oracle = []

    async def snapshot():
        jpeg = await capture()
        frames.append(jpeg)
        return jpeg

    async def intervene(action):
        if action != "grip 110":
            return await command(action)
        assert frames and not contacts
        previous = frames[-1]
        # The last actual frame recognized the original target, not a fake detection.
        hits = await app.vision.detect(previous, "red key")
        assert len(hits) == 1 and hits[0].observed_label == "red key"
        if case != "steady":
            world.move_object(original.name, 160, 300)
            world.move_object(substitute.name, 380, 300)
        current = world.render_pet_camera()
        current_hits = await app.vision.survey(current)
        labels = [d.observed_label for d in current_hits]
        if case == "same-color-shape-change":
            assert previous != current and "red candy" in labels and "red key" not in labels
        else:
            assert previous == current and labels == ["red key"]
        oracle.append((sha256(previous).hexdigest(), sha256(current).hexdigest(), labels))
        result = await command(action)
        contacts.append((world.held_object, world.jaw_force_raw))
        return result

    monkeypatch.setattr(head, "snapshot", snapshot)
    monkeypatch.setattr(head, "command", intervene)
    try:
        pet.motion_enabled = True
        await app.operator_arm(pet.id)
        job = app.pickup(pet.id, "key", color="red")
        await app.tasks[job.id]
        expected = original.name if case == "steady" else substitute.name
        assert contacts == [(expected, 2400 + round(original.weight_g * 50))]
        assert len(oracle) == 1, (job.state, job.error)
        assert job._terminal_stop == "acknowledged" and head.commands[-1] == "halt"
        assert not any(world.motor) and not world.armed and not app.has_motion_authority(pet.id)
        print(case, "oracle", oracle, "contacts", contacts, "result", job.state, job.error,
              job.result, "lift", "lift 110" in head.commands, "held_at_end", world.held_object)
        if case == "same-color-shape-change":
            assert job.state == "failed" and job.result is None
            assert "lift 110" not in head.commands and world.held_object == substitute.name
        else:
            # Identical observed cue, same force, and same surface point cannot distinguish
            # the instance. This is a category-level acceptance, not identity verification.
            assert job.state == "succeeded", job.error
            assert job.result["target"] == "key" and job.result["color"] == "red"
            assert job.result["placed_visually_verified"]
            assert not job.result["physical_acceptance_pass"]
            assert world.held_object is None and "lift 110" in head.commands
    finally:
        await app.close()


@pytest.mark.parametrize("obstructs", [True, False], ids=["mug-blocks", "mug-moves-clear"])
async def test_moved_mug_retires_pickup_at_next_applicable_boundary(
    tmp_path, monkeypatch, obstructs,
):
    pet, head, app = _interactive_pickup(tmp_path, monkeypatch, "desk")
    world = head.world
    label = "red keys"
    world.objects = {label: world.objects[label]}
    world.move_object(label, 380, 306)  # Existing multi-pulse alignment fixture.
    item = world.objects[label]
    origin = (item.x_mm, item.y_mm)
    obstacle = DeskObstacle("mug", 480, 420, 26, 40)
    world.add_obstacle(obstacle)
    command, snapshot, status = head.command, head.snapshot, head.status
    at_move, frames_after, health_after = [], [], []
    vision = HonestDeskVision()

    async def move(action):
        result = await command(action)
        if action == "stop" and not at_move and any(c.startswith("drive ") for c in head.commands):
            assert not any(world.motor) and world.held_object is None
            assert world.yaw_mrad != 0 and world.armed
            at_move.append((len(head.commands), world.x_mm, world.y_mm, world.yaw_mrad))
            # Same obstacle footprint and identity; only external placement differs.
            mug = (replace(obstacle, x_mm=360, y_mm=288) if obstructs
                   else replace(obstacle, x_mm=500, y_mm=450))
            world.add_obstacle(mug)
        return result

    async def observe():
        image = await snapshot()
        if at_move:
            frames_after.append(image)
        return image

    async def health():
        result = await status()
        if at_move:
            health_after.append((result["armed"], result["safety"]["fault"]))
        return result

    monkeypatch.setattr(head, "command", move)
    monkeypatch.setattr(head, "snapshot", observe)
    monkeypatch.setattr(head, "status", health)
    try:
        # Independent inspection of the initially clear field of view permits no grasp.
        before = await vision.detect(await head.snapshot(), "red key")
        assert [d.observed_label for d in before] == ["red key"]
        assert not head.commands and not world.armed and world.held_object is None
        pet.motion_enabled = True
        await app.operator_arm(pet.id)
        job = app.pickup(pet.id, "key", color="red")
        await app.tasks[job.id]
        assert len(at_move) == 1 and frames_after and health_after
        count, x, y, yaw = at_move[0]
        assert head.commands[count - 1] == "stop"
        assert sum(c.startswith("drive ") for c in head.commands[:count]) == 1
        assert world.objects[label] is item and (item.x_mm, item.y_mm) == origin
        assert health_after[0] == (True, "none")
        if obstructs:
            # The fresh actual rendered view no longer supports the previously seen key.
            assert not await vision.detect(frames_after[0], "red key")
            assert job.state == "failed" and "Lost or ambiguous target" in job.error
            assert job.result is None
            assert not any(c.startswith(("drive ", "grip ", "lift "))
                           for c in head.commands[count:])
            assert (world.x_mm, world.y_mm, world.yaw_mrad) == (x, y, yaw)
        else:
            assert [d.observed_label for d in await vision.detect(frames_after[0], "red key")] == [
                "red key",
            ]
            assert sum(c.startswith("drive ") for c in head.commands) > 1
            assert "grip 110" in head.commands and "lift 110" in head.commands
            assert job.state == "succeeded", (job.events, job.error)
            assert job.result["placed_visually_verified"]
            assert not job.result["physical_acceptance_pass"]
        assert world.held_object is None and not any(world.motor) and not world.armed
        assert head.commands[-1] == "halt" and not app.has_motion_authority(pet.id)
        print("obstructs", obstructs, "first-stop", at_move, "health", health_after[0],
              "drives", [c for c in head.commands if c.startswith("drive ")],
              "result", job.state, job.error)
    finally:
        await app.close()
