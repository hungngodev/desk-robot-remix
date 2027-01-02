"""Round 12 paired nominal wheel / public virtual pose / real pixel geometry."""

import math
import os
import subprocess
from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
from desk_robot.desk_lab import LabDesk
from desk_robot.spatial_bracket import BracketError
from desk_robot.spatial_pose import PoseFence
from desk_robot.virtual_desk import DeskObject, VirtualDeskHead, VirtualDeskWorld
from PIL import Image

HOST = Path(os.environ["W4_WHEEL_HOST"])
BACKENDS = (VirtualDeskWorld, LabDesk)


def center(jpeg):
    rgb = np.asarray(Image.open(BytesIO(jpeg)).convert("RGB"), dtype=np.int16)
    r, g, b = rgb.transpose(2, 0, 1)
    _, xx = np.nonzero((r > 60) & (r - g > 40) & (r - b > 40))
    assert len(xx) > 20, "independent marker pixel support missing"
    return float(xx.mean())


def world_at(backend, x, y, yaw):
    a = yaw / 1000
    obj = DeskObject(
        "marker", x + 220 * math.cos(a), y + 220 * math.sin(a), (255, 20, 20), "block", radius_mm=15
    )
    return backend(x_mm=x, y_mm=y, yaw_mrad=yaw, objects={"marker": obj})


async def burst(head, left, right, count=30):
    assert (await head.command("armdrive"))["ok"]
    for _ in range(count):
        assert (await head.command(f"drive {left} {right} 180"))["ok"]
        head.world.step(150)
    assert (await head.command("halt"))["ok"]
    return await head.pose()


@pytest.mark.parametrize("backend", BACKENDS, ids=["flat", "mujoco"])
@pytest.mark.parametrize("x,y,yaw", [(300, 300, 0), (320, 240, 1571)], ids=["origin", "shifted"])
@pytest.mark.parametrize(
    "left,right,sign",
    [(-40, 40, 1), (40, -40, -1), (20, 40, 1), (40, 20, -1), (40, 40, 0), (-40, -40, 0)],
    ids=["spin-left", "spin-right", "arc-left", "arc-right", "straight", "reverse"],
)
async def test_paired_motion_pose_camera(backend, x, y, yaw, left, right, sign):
    counts_l, counts_r, hx, hy, hyaw = map(
        int, subprocess.check_output([str(HOST), str(left), str(right), "4500"], text=True).split()
    )
    a = yaw / 1000
    world = world_at(backend, x, y, yaw)
    head = VirtualDeskHead("robot-01", world)
    try:
        start = center(await head.snapshot())
        before = head.camera_identity
        assert abs(start - 159.5) < 5
        pose = await burst(head, left, right)
        end = center(await head.snapshot())
        after = head.camera_identity
        delta = 1000 * math.remainder((pose["yaw_mrad"] - yaw) / 1000, math.tau)
        forward = (pose["x_mm"] - x) * math.cos(a) + (pose["y_mm"] - y) * math.sin(a)
        lateral = -(pose["x_mm"] - x) * math.sin(a) + (pose["y_mm"] - y) * math.cos(a)
        print(
            "MOTION",
            backend.__name__,
            yaw,
            left,
            right,
            "host",
            counts_l,
            counts_r,
            hx,
            hy,
            hyaw,
            "virtual",
            round(forward, 2),
            round(lateral, 2),
            delta,
            "pixels",
            round(end - start, 2),
        )
        assert pose["quality"] == "valid"
        assert after[0] == before[0] and after[1] == before[1] + 1 and after[2] > before[2]
        assert abs(forward - hx) < 2
        if sign:
            assert sign * hyaw > 30
            assert sign * delta > 30 and sign * (end - start) > 6
            assert abs(delta - hyaw) < 5
            assert abs(lateral - hy) < 2
        else:
            assert hyaw == 0 and abs(delta) <= 1 and abs(end - start) < 3
            assert forward * (1 if left > 0 else -1) > 2 and abs(lateral) < 2
    finally:
        await head.command("halt")
        world.release_camera()


@pytest.mark.parametrize("backend", BACKENDS, ids=["flat", "mujoco"])
async def test_stale_frame_after_translation_and_fresh_recovery(backend):
    world = world_at(backend, 300, 300, 0)
    head = VirtualDeskHead("robot-01", world)
    fence = PoseFence("robot-01")

    async def cap(turn, replay=False):
        return await head.capture_stationary_frame(
            fence,
            session_id="session",
            turn_id=turn,
            origin_id="origin",
            epoch=1,
            anchor_id="anchor",
            calibration_id="calibration",
            host_boot_id="host",
            camera_grant=1,
            replay_previous_jpeg=replay,
        )

    try:
        await head.snapshot()
        fence.observe(await head.pose(), world.clock.now_s)
        world.clock.advance_ms(10)
        first = await cap("before")
        pose = await burst(head, 20, 40)
        assert pose["quality"] == "valid"
        world.clock.advance_ms(10)
        cached = head.camera_identity
        with pytest.raises(
            BracketError, match="Camera boot, sequence or stream generation changed"
        ) as stale:
            await cap("replayed", True)
        assert head.camera_identity == cached
        world.clock.advance_ms(10)
        fresh = await cap("fresh")
        print(
            "STALE",
            backend.__name__,
            str(stale.value),
            first.frame.frame_seq,
            fresh.frame.frame_seq,
            first.frame.captured_us,
            fresh.frame.captured_us,
            first.bracket.odom_base.yaw_rad,
            fresh.bracket.odom_base.yaw_rad,
            round(center(fresh.frame.jpeg) - center(first.frame.jpeg), 2),
        )
        assert (
            fresh.frame.captured_us > first.frame.captured_us
            and fresh.frame.frame_seq > first.frame.frame_seq
        )
        assert fresh.frame.jpeg != first.frame.jpeg
        assert abs(center(fresh.frame.jpeg) - center(first.frame.jpeg)) > 6
        assert fresh.bracket.odom_base.yaw_rad == pytest.approx(pose["yaw_mrad"] / 1000, abs=0.001)
    finally:
        await head.command("halt")
        world.release_camera()
