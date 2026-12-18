"""AprilTag and NEC observation freshness must retain their exact boundaries."""

import asyncio
import math
from types import SimpleNamespace

import pytest
from desk_robot import dock_runtime
from desk_robot.dock_ir import dock_beacon_code, validate_ir
from desk_robot.dock_timing import dock_age_is_fresh, dock_time_remaining
from desk_robot.dock_vision import DockPose, assess_dock


@pytest.mark.parametrize("age, expected_phase", [
    (math.nextafter(0.0, -1.0), "hold"),
    (0.0, "approach"),
    (math.nextafter(0.2, 0.0), "approach"),
    (0.2, "approach"),
    (math.nextafter(0.2, math.inf), "hold"),
])
def test_marker_age_boundary(age, expected_phase):
    pose = DockPose(0, 0, 250, 1, 0.0)
    assessment = assess_dock(pose, now=age, target_distance_mm=100)
    assert assessment.phase == expected_phase
    assert not assessment.motor_authorized
    assert not assessment.charging_authorized


def test_marker_custom_age_limit_is_preserved():
    pose = DockPose(0, 0, 250, 1, 0.0)
    assert assess_dock(pose, now=0.1, target_distance_mm=100,
                       max_age_seconds=0.1).phase == "approach"
    assert assess_dock(pose, now=0.15, target_distance_mm=100,
                       max_age_seconds=0.1).phase == "hold"


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("elapsed_ms, valid", [(19, True), (20, True), (20.01, False)])
def test_beacon_age_boundary_includes_transport(side, elapsed_ms, valid):
    code = dock_beacon_code(1)
    reading = {
        "robot_id": "robot-01", "left_valid": True, "right_valid": True,
        "match": True, "left_seq": 1, "right_seq": 1,
        "left_age_ms": 100, "right_age_ms": 100, "code": code,
        "motor_authorized": False, "charging_authorized": False,
        "physical_qualified": False,
    }
    reading[f"{side}_age_ms"] = 180
    if valid:
        assert validate_ir(reading, "robot-01", elapsed_ms=elapsed_ms) == reading
    else:
        with pytest.raises(ValueError, match="Fresh NEC"):
            validate_ir(reading, "robot-01", elapsed_ms=elapsed_ms)


@pytest.mark.parametrize("age, fresh", [
    (math.nextafter(0.0, -1.0), False),
    (0.0, True),
    (0.2, True),
    (math.nextafter(0.2, math.inf), False),
])
def test_camera_receipt_age_matches_pose_assessment(monkeypatch, age, fresh):
    monkeypatch.setattr(dock_runtime, "time", SimpleNamespace(monotonic=lambda: age))
    receipt = (b"jpeg", 0.0)
    if fresh:
        assert dock_runtime.unpack_dock_frame(receipt) == receipt
    else:
        with pytest.raises(ValueError, match="Invalid or stale dock camera receipt"):
            dock_runtime.unpack_dock_frame(receipt)


def test_camera_source_verifier_requires_time_remaining(monkeypatch):
    class Head:
        async def dock_receipt_current(self, observation):
            raise AssertionError("Expired frame must not reach source verifier")

    monkeypatch.setattr(dock_runtime, "time", SimpleNamespace(monotonic=lambda: 0.2))
    receipt = (b"jpeg", 0.0, (1, 1, 1), 1)
    with pytest.raises(ValueError, match="Invalid or stale dock camera receipt"):
        asyncio.run(dock_runtime.verify_selected_dock_frame(Head(), receipt))


@pytest.mark.parametrize("age", [
    math.nextafter(0.0, -1.0), 0.2, math.nextafter(0.2, math.inf),
    math.nan, math.inf, -math.inf,
])
def test_no_remaining_work_budget_at_invalid_or_expired_age(age):
    assert dock_time_remaining(age) == 0.0


def test_observation_boundary_is_inclusive_but_work_budget_is_not():
    assert dock_age_is_fresh(0.2, 0.2)
    assert dock_time_remaining(0.2) == 0.0
    assert dock_time_remaining(0.0) == 0.2
    almost_expired = math.nextafter(0.2, 0.0)
    assert dock_time_remaining(almost_expired) == 0.2 - almost_expired > 0
    assert dock_time_remaining(0.125) == 0.2 - 0.125


def test_detector_warm_backoff_includes_exact_retry_boundary(monkeypatch):
    from desk_robot import dock_process

    now = [10.0]
    monkeypatch.setattr(dock_process, "time", SimpleNamespace(monotonic=lambda: now[0]))
    pool = dock_process.DetectorPool()
    starts = []

    async def fail_start():
        starts.append(now[0])
        raise RuntimeError("startup failed")

    async def scenario():
        monkeypatch.setattr(pool, "_start_one", fail_start)
        await pool.prewarm()
        assert starts == [10.0, 10.0]
        assert pool._retry_at == 11.0
        now[0] = math.nextafter(11.0, 0.0)
        await pool.prewarm()
        assert starts == [10.0, 10.0]
        now[0] = 11.0
        await pool.prewarm()
        assert starts == [10.0, 10.0, 11.0, 11.0]
        assert pool._retry_at == 12.0
        await pool.prewarm()
        assert len(starts) == 4
        await pool.close()

    asyncio.run(scenario())


async def test_prewarm_wait_can_end_while_the_pool_still_owns_startup(monkeypatch):
    from desk_robot import dock_process

    pool = dock_process.DetectorPool()
    started, release = asyncio.Event(), asyncio.Event()
    starts = 0

    async def wait_for_start():
        nonlocal starts
        starts += 1
        if starts == 2:
            started.set()
        await release.wait()

    monkeypatch.setattr(pool, "_start_one", wait_for_start)
    caller = asyncio.create_task(pool.prewarm())
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        warming = pool._warming
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller

        monkeypatch.setattr(dock_process, "_START_S", 0.0)
        await asyncio.wait_for(pool.prewarm(), timeout=1)
        assert pool._warming is warming and not warming.done()
        assert starts == 2 and not pool._ready

        closing = asyncio.create_task(pool.close())
        await asyncio.sleep(0)
        assert pool._closing and not closing.done()
    finally:
        release.set()
        await pool.close()
    await closing
    assert warming.done() and not warming.cancelled() and starts == 2


class _DerivedInt(int):
    pass


class _DerivedFloat(float):
    pass


@pytest.mark.parametrize(
    "bad",
    [True, False, None, "0", math.nan, math.inf, -math.inf, -1,
     10**1000, _DerivedInt(0), _DerivedFloat(0)],
    ids=["true", "false", "none", "text", "nan", "inf", "negative_inf",
         "negative", "huge", "int_subclass", "float_subclass"],
)
def test_malformed_dock_age_or_limit_fails_closed(bad):
    assert dock_age_is_fresh(bad, 0.2) is False
    assert dock_age_is_fresh(0.0, bad) is False
    assert dock_time_remaining(bad) == 0.0


def test_dock_age_rejects_infinite_limit_even_for_infinite_age():
    assert not dock_age_is_fresh(math.inf, math.inf)
    assert dock_age_is_fresh(200, 200)
