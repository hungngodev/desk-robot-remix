"""Exercise actual spawned workers, including an unreturning native-call surrogate."""
import asyncio
import json
import os
import signal
import sys
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from desk_robot import dock_runtime
from desk_robot.dock_process import DetectorPool, DockDetectorBusy
from desk_robot.dock_vision import DockCameraCalibration

CAMERA = DockCameraCalibration(410, 410, 320, 240, 60, 12)
FAKE_WORKER = r'''
import base64, json, os, sys, time
print("ready", flush=True)
for line in sys.stdin:
    request = json.loads(line)
    image = base64.b64decode(request["jpeg"])
    if image == b"hang":
        time.sleep(60)
    elif image == b"crash":
        os._exit(23)
    elif image == b"malformed":
        print("not-json", flush=True)
        continue
    elif image == b"oversized":
        print("x" * 100000, flush=True)
        continue
    elif image == b"duplicate":
        print('{"id":0,"id":%d,"pose":null}' % request["id"], flush=True)
        continue
    result = {"id": request["id"], "pose": {
        "x_mm": 0, "y_mm": 0, "z_mm": 400, "reprojection_error_px": 0.5,
        "captured_at": request["captured_at"],
    }}
    if image == b"wrong-id":
        result["id"] -= 1
    elif image == b"wrong-clock":
        result["pose"]["captured_at"] -= 1
    elif image == b"nan":
        result["pose"]["z_mm"] = float("nan")
    elif image == b"out-of-range":
        result["pose"]["z_mm"] = 2001
    elif image == b"high-error":
        result["pose"]["reprojection_error_px"] = 4
    elif image == b"fresh":
        result["pose"]["z_mm"] = 450
    print(json.dumps(result), flush=True)
'''


@pytest.fixture
def pool():
    return DetectorPool((sys.executable, "-u", "-c", FAKE_WORKER))


async def request(pool, jpeg=b"fresh"):
    return await pool.detect(jpeg, CAMERA, captured_at=time.monotonic())


async def test_failed_start_is_distinct_from_warming_during_retry(pool, monkeypatch):
    from types import SimpleNamespace

    now = 100.0
    starts = []

    async def unavailable():
        starts.append(now)
        raise RuntimeError("unavailable test worker")

    monkeypatch.setattr(pool, "_start_one", unavailable)
    monkeypatch.setattr("desk_robot.dock_process.time", SimpleNamespace(monotonic=lambda: now))
    try:
        await pool.prewarm()
        now = 100.999
        with pytest.raises(DockDetectorBusy, match="startup failed"):
            await pool.detect(b".", CAMERA, captured_at=now)
        now = 101.0
        with pytest.raises(DockDetectorBusy, match="warming"):
            await pool.detect(b".", CAMERA, captured_at=now)
        await pool.prewarm()
        assert starts == [100.0, 100.0, 101.0, 101.0]
        assert pool._sequence == 0
    finally:
        await pool.close()


@pytest.mark.parametrize("failure", [
    b"hang", b"crash", b"malformed", b"oversized", b"duplicate", b"wrong-id",
    b"wrong-clock", b"nan", b"out-of-range", b"high-error",
])
async def test_failed_child_is_reaped_then_fresh_frame_uses_warm_spare(pool, failure):
    await pool.prewarm()
    assert len(pool._ready) == 2
    failed, spare = pool._ready
    try:
        start = time.monotonic()
        with pytest.raises((TimeoutError, ValueError, RuntimeError)):
            await request(pool, failure)
        assert failed.returncode is not None and failed not in pool._owned
        with pytest.raises(ProcessLookupError):
            os.kill(failed.pid, 0)
        pose = await request(pool)
        assert pose.z_mm == 450
        assert pool._ready[0] is spare
        assert time.monotonic() - start < 0.5
        await pool.prewarm()
        assert len(pool._ready) == 2
        assert failed not in pool._owned
    finally:
        await pool.close()
    assert not pool._owned


async def test_sigstop_native_freeze_cancellation_and_parallel_refusal(pool):
    await pool.prewarm()
    frozen = pool._ready[0]
    os.kill(frozen.pid, signal.SIGSTOP)
    observer = asyncio.create_task(request(pool))
    try:
        await asyncio.sleep(0.02)
        with pytest.raises(DockDetectorBusy):
            await request(pool)
        observer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await observer
        async with asyncio.timeout(0.4):
            while pool._active is not None:
                await asyncio.sleep(0.001)
        assert frozen.returncode == -signal.SIGKILL
        assert (await request(pool)).z_mm == 450
    finally:
        await pool.close()
    assert not pool._owned


async def test_cancel_before_exchange_and_concurrent_close(pool):
    await pool.prewarm()
    active = asyncio.create_task(request(pool, b"hang"))
    await asyncio.sleep(0)
    active.cancel()
    with pytest.raises(asyncio.CancelledError):
        await active
    await asyncio.gather(pool.close(), pool.close())
    assert not pool._owned
    with pytest.raises(DockDetectorBusy):
        await request(pool)


async def test_close_fences_active_frame_and_kills_all_children(pool):
    await pool.prewarm()
    processes = tuple(pool._owned)
    pending = asyncio.create_task(request(pool, b"hang"))
    await asyncio.sleep(0.02)
    await pool.close()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert not pool._owned
    assert all(process.returncode is not None for process in processes)


async def test_cold_and_expired_frames_are_not_queued(pool):
    try:
        with pytest.raises(TimeoutError):
            await pool.detect(b"hang", CAMERA, captured_at=time.monotonic() - 1)
        assert not pool._owned and pool._warming is None
        with pytest.raises(DockDetectorBusy, match="warming"):
            await request(pool, b"hang")
        await pool.prewarm()
        assert (await request(pool)).z_mm == 450
    finally:
        await pool.close()


async def test_real_opencv_worker_receives_generated_jpeg():
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    if not hasattr(cv2, "aruco"):
        pytest.skip("OpenCV vision extra does not provide AprilTag")
    frame = np.full((480, 640), 255, np.uint8)
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
    frame[160:320, 240:400] = cv2.aruco.generateImageMarker(dictionary, 12, 160)
    ok, jpeg = cv2.imencode(".jpg", frame)
    assert ok
    ok, wrong_mode = cv2.imencode(".jpg", frame[:240, :320])
    assert ok
    camera = replace(CAMERA, image_width_px=640, image_height_px=480)
    pool = DetectorPool()
    try:
        await pool.prewarm()
        first, spare = pool._ready
        for invalid in (wrong_mode.tobytes(), b"\xff\xd8\xff\xd9"):
            assert await pool.detect(invalid, camera, captured_at=time.monotonic()) is None
            assert pool._ready == [first, spare]
        captured = time.monotonic()
        pose = await pool.detect(jpeg.tobytes(), camera, captured_at=captured)
        assert pool._ready == [first, spare]
        assert pose is not None and 140 < pose.z_mm < 170
        assert pose.captured_at == captured

        expired = replace(camera, expires_at="2000-01-01T00:00:00Z")
        with pytest.raises(ValueError):
            await pool.detect(wrong_mode.tobytes(), expired, captured_at=time.monotonic())
        assert first.returncode is not None and first not in pool._owned
    finally:
        await pool.close()
    assert not pool._owned


async def test_large_request_backpressure_and_cancelled_close(pool):
    await pool.prewarm()
    child = pool._ready[0]
    os.kill(child.pid, signal.SIGSTOP)
    active = asyncio.create_task(request(pool, b"a" * 512000))
    try:
        await asyncio.sleep(0.02)
        closer = asyncio.create_task(pool.close())
        await asyncio.sleep(0)
        closer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await closer
        await pool.close()
        with pytest.raises(asyncio.CancelledError):
            await active
        assert child.returncode == -signal.SIGKILL and not pool._owned
    finally:
        await pool.close()


async def test_kill_failure_latches_and_retains_native_owner(pool, monkeypatch):
    await pool.prewarm()
    child = pool._ready[0]
    real_kill = pool._kill
    os.kill(child.pid, signal.SIGSTOP)

    def denied(process):
        if process is child:
            raise PermissionError("injected kill failure")
        real_kill(process)

    monkeypatch.setattr(pool, "_kill", denied)
    try:
        with pytest.raises(DockDetectorBusy, match="retirement unconfirmed"):
            await request(pool)
        assert child in pool._owned and pool._faulted
        with pytest.raises(DockDetectorBusy):
            await request(pool)
        with pytest.raises(DockDetectorBusy, match="retirement unconfirmed"):
            await pool.close()
        assert pool._owned == {child}
    finally:
        monkeypatch.setattr(pool, "_kill", real_kill)
        await pool.close()
    assert not pool._owned


@pytest.mark.parametrize("boundary", ["queued", "reply", "delivery", "verification"])
@pytest.mark.parametrize("retirement_unconfirmed", [False, True])
async def test_passive_pose_obeys_standby_retirement_latch(
    monkeypatch, boundary, retirement_unconfirmed,
):
    entered, release, fail_start = asyncio.Event(), asyncio.Event(), asyncio.Event()
    writes = []
    pool = DetectorPool()

    class Child:
        returncode = None

        def kill(self):
            self.returncode = -9

        async def communicate(self):
            return b"", b""

    async def pause_at(stage):
        if boundary == stage:
            entered.set()
            await release.wait()

    async def ready_reply():
        if not writes:
            return b"ready\n"
        await pause_at("reply")
        request = writes[-1]
        return (json.dumps({"id": request["id"], "pose": {
            "x_mm": 0, "y_mm": 0, "z_mm": 400, "reprojection_error_px": 0.5,
            "captured_at": request["captured_at"],
        }}) + "\n").encode()

    async def bad_greeting():
        await fail_start.wait()
        return b"not ready\n"

    ready, standby = Child(), Child()
    ready.stdin = SimpleNamespace(
        write=lambda data: writes.append(json.loads(data)), drain=AsyncMock(),
    )
    ready.stdout = SimpleNamespace(readline=ready_reply)
    standby.stdout = SimpleNamespace(readline=bad_greeting)

    kill = pool._kill

    def check_kill(child):
        if child is standby and retirement_unconfirmed:
            raise PermissionError("synthetic retirement fault")
        kill(child)

    exchange = pool._request

    async def paused_exchange(*args):
        await pause_at("queued")
        pose = await exchange(*args)
        await pause_at("delivery")
        return pose

    async def verify_receipt(receipt):
        await pause_at("verification")

    camera = replace(CAMERA, camera_sensor_pid="OV3660")
    head = SimpleNamespace(
        snapshot=AsyncMock(return_value=(b"\xff\xd8\xff\xd9", 100.0, (1, 1, 1), 1)),
        camera_identity=AsyncMock(return_value="OV3660"),
        dock_receipt_current=AsyncMock(side_effect=verify_receipt),
    )
    robot = SimpleNamespace(id="robot-01", dock_calibration=None)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(side_effect=(ready, standby)))
    monkeypatch.setattr(pool, "_kill", check_kill)
    monkeypatch.setattr(pool, "_request", paused_exchange)
    monkeypatch.setattr(dock_runtime, "_DETECTOR_POOL", pool)
    monkeypatch.setattr(dock_runtime, "load_real_dock_calibration", lambda *_a, **_k: (camera, 60))
    monkeypatch.setattr("desk_robot.dock_process.time", SimpleNamespace(monotonic=lambda: 100.0))
    monkeypatch.setattr(dock_runtime, "time", SimpleNamespace(monotonic=lambda: 100.0))
    observer = None
    try:
        await pool._start_one()
        observer = asyncio.create_task(dock_runtime.observe_actual_dock(head, robot))
        async with asyncio.timeout(1):
            await entered.wait()
            assert len(writes) == (0 if boundary == "queued" else 1)
            fail_start.set()
            await pool._warming
            assert pool._faulted is retirement_unconfirmed
            assert (standby in pool._owned) is retirement_unconfirmed
            release.set()
            result = await observer
        assert len(writes) == (0 if boundary == "queued" and retirement_unconfirmed else 1)
        if retirement_unconfirmed and boundary != "verification":
            head.dock_receipt_current.assert_not_awaited()
        else:
            head.dock_receipt_current.assert_awaited_once()
        if retirement_unconfirmed:
            assert result["phase"] == "hold"
            assert result["source"] == "apriltag_detector_busy"
            assert result["pose"] is None
            with pytest.raises(DockDetectorBusy, match="retirement unconfirmed"):
                await pool.detect(b"fresh", camera, captured_at=100.0)
        else:
            assert result["pose"]["z_mm"] == 400
        assert result["motor_authorized"] is False
        assert result["charging_authorized"] is False
        assert result["physical_acceptance_pass"] is False
        assert ready in pool._owned
    finally:
        fail_start.set()
        release.set()
        monkeypatch.setattr(pool, "_kill", kill)
        await pool.close()
        if observer is not None:
            await asyncio.gather(observer, return_exceptions=True)
    assert not pool._owned


async def test_real_opencv_frozen_child_recovers_with_different_jpeg():
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    if not hasattr(cv2, "aruco"):
        pytest.skip("OpenCV vision extra does not provide AprilTag")
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
    images = []
    for size in (160, 170):
        frame = np.full((480, 640), 255, np.uint8)
        frame[240-size//2:240+size//2, 320-size//2:320+size//2] = (
            cv2.aruco.generateImageMarker(dictionary, 12, size)
        )
        ok, jpeg = cv2.imencode(".jpg", frame)
        assert ok
        images.append(jpeg.tobytes())
    pool = DetectorPool()
    try:
        await pool.prewarm()
        failed, spare = pool._ready
        os.kill(failed.pid, signal.SIGSTOP)
        start = time.monotonic()
        with pytest.raises(TimeoutError):
            await pool.detect(images[0], CAMERA, captured_at=start)
        assert failed.returncode == -signal.SIGKILL
        fresh = time.monotonic()
        pose = await pool.detect(images[1], CAMERA, captured_at=fresh)
        assert pose is not None and 140 < pose.z_mm < 150
        assert pose.captured_at == fresh and pool._ready[0] is spare
        assert time.monotonic() - start < 0.5
    finally:
        await pool.close()
    assert not pool._owned


async def test_cancel_during_timeout_retirement_keeps_active_slot(pool, monkeypatch):
    """Caller cancellation must not interrupt an already retiring native owner."""
    await pool.prewarm()
    failed = pool._ready[0]
    entered = asyncio.Event()
    release = asyncio.Event()
    retire = pool._retire

    async def gated_retire(process):
        if process is failed:
            entered.set()
            await release.wait()
        await retire(process)

    monkeypatch.setattr(pool, "_retire", gated_retire)
    observer = asyncio.create_task(request(pool, b"hang"))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        observer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await observer
        # Allow cancellation and the active owner's completion callback to run.
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        with pytest.raises(DockDetectorBusy):
            await request(pool)
        assert failed in pool._owned
        release.set()
        async with asyncio.timeout(2):
            while pool._active is not None:
                await asyncio.sleep(0.001)
        assert failed.returncode is not None and failed not in pool._owned
        assert (await request(pool)).z_mm == 450
    finally:
        release.set()
        await pool.close()


async def test_close_before_queued_exchange_never_writes_jpeg(pool, monkeypatch):
    await pool.prewarm()
    child = pool._ready[0]
    writes = []
    original_write = child.stdin.write

    def record_write(payload):
        writes.append(payload)
        original_write(payload)

    monkeypatch.setattr(child.stdin, "write", record_write)
    # The observer schedules _request, then close sets its fence before
    # that exchange or the separately scheduled close cleanup can run.
    observer = asyncio.create_task(request(pool))
    closer = asyncio.create_task(pool.close())
    try:
        await closer
        with pytest.raises(asyncio.CancelledError):
            await observer
        assert not writes
        assert not pool._owned
    finally:
        await pool.close()
