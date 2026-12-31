"""Replay the published 16 rotated poses using the existing MuJoCo test fixture.

From code/ with dev and lab extras installed, put tests and laptop/src on PYTHONPATH.
Each line is a new simulated pickup. Direct stdout to a file for comparison with
docs/records/rotated-pickup.csv. The fixture never sees these historical results.
"""

import asyncio
import csv
import hashlib
import math
import random
import sys
import tempfile
from pathlib import Path

from pytest import MonkeyPatch

OBJECTS = {"key": "red keys", "candy": "wrapped candy"}
FIELDS = (
    "seed", "object", "request", "forward_mm", "left_mm", "yaw_mrad", "first_label",
    "outcome", "drive_pulses", "closed", "held_frame_gap_ms", "drift_mm", "initial_jpeg_sha256",
)


async def attempt(kind, request, dx, dy, yaw):
    from test_desk_lab import _interactive_pickup

    with tempfile.TemporaryDirectory() as tmp, MonkeyPatch.context() as patch:
        pet, head, app = _interactive_pickup(Path(tmp), patch, "mujoco")
        try:
            world = head.world
            name = OBJECTS[kind]
            obj = world.objects[name]
            world.objects = {name: obj}
            start = world.x_mm + dx, world.y_mm + dy
            world.move_object(name, *start)
            obj.yaw_mrad = yaw
            detect = app.vision.detect
            held_times = []
            first = None

            async def observe(jpeg, label):
                nonlocal first
                result = await detect(jpeg, label)
                if first is None:
                    labels = "|".join(d.observed_label for d in result)
                    first = labels, hashlib.sha256(jpeg).hexdigest()
                if result and world.held_object == name and world.jaw_lift_mm == 20:
                    held_times.append(world.clock.now_ms)
                return result

            app.vision.detect = observe
            pet.motion_enabled = True
            await app.operator_arm(pet.id)
            job = app.pickup(pet.id, request)
            await asyncio.wait_for(app.tasks[job.id], 30)
            result = job.result or {}
            commands = head.commands
            drives = sum(c.startswith("drive ") for c in commands)
            closed = int("grip 110" in commands)
            gap = held_times[-1] - held_times[0] if held_times else 0
            drift = math.dist(start, (obj.x_mm, obj.y_mm))
            assert commands[-1] == "halt" and not any(world.motor) and not world.armed
            assert first is not None and not world.held_object
            if kind != request:
                assert not any(c.startswith(("drive ", "grip ", "lift ")) for c in commands)
            if job.state == "succeeded":
                assert kind == request and closed and gap >= 3000
                assert result["placed_visually_verified"] and not result["physical_acceptance_pass"]
                after_closure = commands[commands.index("grip 110"):]
                assert not any(c.startswith("drive ") for c in after_closure)
                outcome = "placed"
            elif job.error == "Target outside calibrated work area":
                assert not (drives or closed)
                outcome = "outside"
            else:
                assert job.state == "failed" and job.error.startswith("Lost or ambiguous target")
                assert not closed
                if kind == request:
                    outcome = "alignment" if drives else "initial"
                else:
                    assert not drives
                    outcome = "rejected"
            return first[0], outcome, drives, closed, gap, drift, first[1]
        finally:
            await app.close()


async def replay():
    for seed in range(1822701, 1822717):
        rng = random.Random(seed)
        pose = rng.uniform(79, 81), rng.uniform(-6, 6), rng.randint(-3141, 3141)
        for kind in OBJECTS:
            for request in OBJECTS:
                values = await attempt(kind, request, *pose)
                yield (seed, kind, request, *pose, *values)


async def main():
    output = csv.writer(sys.stdout, lineterminator="\n")
    output.writerow(FIELDS)
    async for row in replay():
        output.writerow(row)


if __name__ == "__main__":
    asyncio.run(main())
