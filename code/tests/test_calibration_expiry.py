import json
from datetime import UTC, datetime

import pytest
from desk_robot import calibration as calibration_module
from desk_robot.calibration import Calibration


def _payload():
    return {
        "measured": True,
        "image_width": 200,
        "image_height": 200,
        "pixel_points": [[0, 0], [199, 0], [199, 199], [0, 199]],
        "ground_points_mm": [[0, 0], [199, 0], [199, 199], [0, 199]],
        "work_area_mm": [20, 90, 180, 180],
        "grip_ground_mm": [100, 100],
        "lifted_roi_px": [75, 40, 125, 80],
    }


def test_empty_expiry_state_is_corrupt_and_cannot_reset_high_water(tmp_path):
    from desk_robot.calibration import verify_durable_calibration_expiry

    path = tmp_path / "calibration.json"
    sidecar = tmp_path / ".calibration.json.expiry_state.json"
    sidecar.touch(mode=0o600)
    with pytest.raises(ValueError, match="corrupt"):
        verify_durable_calibration_expiry(
            path, "a" * 64, datetime(2099, 1, 2, tzinfo=UTC),
            now_utc=datetime(2099, 1, 1, tzinfo=UTC),
        )


def test_concurrent_expiry_updates_preserve_latest_time(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from desk_robot.calibration import verify_durable_calibration_expiry

    path = tmp_path / "calibration.json"
    reading, release = Event(), Event()
    read = calibration_module._read_expiry_state

    def slow_read(*args, **kwargs):
        state = read(*args, **kwargs)
        if not reading.is_set():
            reading.set()
            assert release.wait(3)
        return state

    monkeypatch.setattr(calibration_module, "_read_expiry_state", slow_read)
    expiry = datetime(2099, 1, 2, tzinfo=UTC)
    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(
            verify_durable_calibration_expiry, path, "a" * 64, expiry,
            now_utc=datetime(2099, 1, 1, 0, 0, 1, tzinfo=UTC),
        )
        assert reading.wait(3)
        second = workers.submit(
            verify_durable_calibration_expiry, path, "b" * 64, expiry,
            now_utc=datetime(2099, 1, 1, 0, 0, 10, tzinfo=UTC),
        )
        release.set()
        first.result(timeout=3)
        second.result(timeout=3)
    state = json.loads((tmp_path / ".calibration.json.expiry_state.json").read_text())
    assert state["high_water_utc"] == "2099-01-01T00:00:10+00:00"


def test_cached_side_calibration_does_not_rewrite_high_water_each_poll(tmp_path, monkeypatch):
    from desk_robot.side_ranging import SideRangeCalibration

    path = tmp_path / "side.json"
    calibration = SideRangeCalibration.model_validate({
        "measured": True, "robot_id": "robot-01", "side_near_threshold_mm": 180,
        "expires_at": "2099-01-01T00:00:10Z",
    })
    calibration.save(path)
    writes = []
    replace = calibration_module.replace_private_text

    def record(target, contents, **kwargs):
        writes.append((target, kwargs.get("fsync_dir", False)))
        return replace(target, contents, **kwargs)

    monkeypatch.setattr(calibration_module, "replace_private_text", record)
    calibration.verify_ready(robot_id="robot-01")
    calibration.verify_ready(robot_id="robot-01")
    calibration.verify_ready(robot_id="robot-01")
    assert len(writes) == 1
    assert writes[0][1] is True


def test_expired_calibration_blocks_pickup_admission(tmp_path):
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps({**_payload(), "expires_at": "2000-01-01T00:00:00Z"}))
    calibration = Calibration.load(path)
    with pytest.raises(ValueError, match="expired.*re-calibrate"):
        calibration.verify_ready()


def test_future_expiry_survives_save_and_load(tmp_path):
    path = tmp_path / "calibration.json"
    calibration = Calibration.model_validate(
        {**_payload(), "expires_at": "2099-01-01T05:00:00+05:00"}
    )
    calibration.save(path)
    restored = Calibration.load(path)
    assert restored == calibration
    assert restored.expires_at == datetime(2099, 1, 1, tzinfo=UTC)
    restored.verify_ready()


def test_calibration_expiry_rejects_naive_timestamp():
    with pytest.raises(ValueError, match="timezone"):
        Calibration.model_validate({**_payload(), "expires_at": "2099-01-01T00:00:00"})


def test_legacy_calibration_does_not_invent_expiry():
    calibration = Calibration.model_validate(_payload())
    assert calibration.expires_at is None
    calibration.verify_ready()


def test_exact_expiry_in_different_timezone_blocks_pickup(monkeypatch):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            return datetime(2099, 1, 1, tzinfo=UTC)

    monkeypatch.setattr(calibration_module, "datetime", FixedClock)
    calibration = Calibration.model_validate(
        {**_payload(), "expires_at": "2099-01-01T05:00:00+05:00"}
    )
    with pytest.raises(ValueError, match="expired"):
        calibration.verify_ready()


@pytest.mark.parametrize("wall_expired", [False, True])
def test_rollback_cannot_extend_or_revive_robot_calibration(monkeypatch, wall_expired):
    wall = datetime(2099, 1, 1, 0, 0, 0, tzinfo=UTC)
    ticks = 100.0

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            return wall

    monkeypatch.setattr(calibration_module, "datetime", FixedClock)
    monkeypatch.setattr(calibration_module, "monotonic", lambda: ticks)
    calibration = Calibration.model_validate({
        **_payload(), "robot_id": "robot-01", "expires_at": "2099-01-01T00:00:10Z",
    })
    calibration.verify_ready(robot_id="robot-01")
    with pytest.raises(ValueError, match="does not match"):
        calibration.verify_ready(robot_id="robot-02")
    ticks = 105.0
    if wall_expired:
        wall = datetime(2099, 1, 1, 0, 0, 10, tzinfo=UTC)
        with pytest.raises(ValueError, match="expired"):
            calibration.verify_ready(robot_id="robot-01")
    wall = datetime(2098, 12, 31, tzinfo=UTC)
    if not wall_expired:
        calibration.verify_ready(robot_id="robot-01")
        ticks = 110.0
    with pytest.raises(ValueError, match="expired"):
        calibration.verify_ready(robot_id="robot-01")


def test_forward_clock_correction_shortens_deadline_before_expiry(monkeypatch):
    wall = datetime(2099, 1, 1, tzinfo=UTC)
    ticks = 100.0

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            return wall

    monkeypatch.setattr(calibration_module, "datetime", FixedClock)
    monkeypatch.setattr(calibration_module, "monotonic", lambda: ticks)
    calibration = Calibration.model_validate({
        **_payload(), "robot_id": "robot-01", "expires_at": "2099-01-01T00:00:10Z",
    })
    calibration.verify_ready(robot_id="robot-01")

    # A forward correction leaves three seconds, not the original eight.
    ticks = 102.0
    wall = datetime(2099, 1, 1, 0, 0, 7, tzinfo=UTC)
    calibration.verify_ready(robot_id="robot-01")

    # Rolling back the wall clock cannot restore the discarded five seconds.
    wall = datetime(2098, 12, 31, tzinfo=UTC)
    ticks = 104.999
    calibration.verify_ready(robot_id="robot-01")
    ticks = 105.0
    with pytest.raises(ValueError, match="expired.*re-calibrate"):
        calibration.verify_ready(robot_id="robot-01")
    ticks = 106.0
    with pytest.raises(ValueError, match="expired.*re-calibrate"):
        calibration.verify_ready(robot_id="robot-01")


def test_durable_anti_rollback_survives_process_restart_before_and_after_expiry(
    tmp_path, monkeypatch,
):
    """Sidecar high-water UTC and expired digest reject clock rollback across restarts."""
    wall = datetime(2099, 1, 1, 0, 0, 5, tzinfo=UTC)
    ticks = 100.0

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            return wall

    monkeypatch.setattr(calibration_module, "datetime", FixedClock)
    monkeypatch.setattr(calibration_module, "monotonic", lambda: ticks)
    path = tmp_path / "cal.json"
    cal = Calibration.model_validate({
        **_payload(), "robot_id": "robot-01", "expires_at": "2099-01-01T00:00:10Z",
    })
    cal.save(path)

    # First process verifies at 00:00:05.
    Calibration.load(path).verify_ready(robot_id="robot-01")

    # Restart after rolling clock backwards to 00:00:01 (still before expires_at).
    wall = datetime(2099, 1, 1, 0, 0, 1, tzinfo=UTC)
    ticks = 1.0
    with pytest.raises(ValueError, match="rolled back"):
        Calibration.load(path).verify_ready(robot_id="robot-01")

    # Advance past expiry, triggering latched digest, then roll clock back again.
    wall = datetime(2099, 1, 1, 0, 0, 10, tzinfo=UTC)
    ticks = 20.0
    with pytest.raises(ValueError, match="expired"):
        Calibration.load(path).verify_ready(robot_id="robot-01")

    wall = datetime(2099, 1, 1, 0, 0, 2, tzinfo=UTC)
    with pytest.raises(ValueError, match="expired"):
        Calibration.load(path).verify_ready(robot_id="robot-01")

    # Corrupt sidecar also fails closed.
    sidecar = path.with_name(f".{path.name}.expiry_state.json")
    sidecar.write_text("{corrupt", encoding="utf-8")
    wall = datetime(2099, 1, 1, 0, 0, 5, tzinfo=UTC)
    with pytest.raises(ValueError, match="corrupt"):
        Calibration.load(path).verify_ready(robot_id="robot-01")


@pytest.mark.parametrize(
    "incomplete",
    [
        {"version": 1},
        {"version": 1, "high_water_utc": "2099-01-01T00:00:00+00:00"},
        {"version": 1, "expired_digests": []},
        {"version": 1, "high_water_utc": None, "expired_digests": []},
    ],
)
def test_incomplete_expiry_sidecar_is_rejected(tmp_path, incomplete):
    from desk_robot.calibration import verify_durable_calibration_expiry

    path = tmp_path / "cal.json"
    sidecar = path.with_name(f".{path.name}.expiry_state.json")
    sidecar.write_text(json.dumps(incomplete), encoding="utf-8")
    sidecar.chmod(0o600)
    with pytest.raises(ValueError, match="corrupt"):
        verify_durable_calibration_expiry(
            path, "a" * 64, datetime(2099, 1, 2, tzinfo=UTC),
            now_utc=datetime(2099, 1, 1, tzinfo=UTC),
        )


def test_monotonic_expiry_persists_digest_even_when_wall_time_stalls(tmp_path):
    from desk_robot.calibration import verify_durable_calibration_expiry

    path = tmp_path / "cal.json"
    digest = "b" * 64
    early = datetime(2099, 1, 1, tzinfo=UTC)
    exp = datetime(2099, 1, 2, tzinfo=UTC)
    with pytest.raises(ValueError, match="expired"):
        verify_durable_calibration_expiry(
            path, digest, exp, now_utc=early, monotonic_expired=True,
        )
    sidecar = json.loads(path.with_name(f".{path.name}.expiry_state.json").read_text())
    assert digest in sidecar["expired_digests"]


def test_calibration_rejects_non_int_and_equal_lift_endpoints():
    from pathlib import Path

    raw = json.loads(
        (Path(__file__).resolve().parents[1] / "config/calibration.simulation.json").read_text()
    )
    with pytest.raises(ValueError):
        Calibration.model_validate({**raw, "lift_down": 60.0})
    with pytest.raises(ValueError, match="identical"):
        Calibration.model_validate({**raw, "lift_down": 90, "lift_up": 90})


def test_expiry_state_fsyncs_directory_and_preserves_prior_on_write_failure(tmp_path, monkeypatch):
    import os

    from desk_robot.calibration import verify_durable_calibration_expiry

    path = tmp_path / "cal.json"
    sidecar = path.with_name(f".{path.name}.expiry_state.json")
    t1 = datetime(2099, 1, 1, 0, 0, 1, tzinfo=UTC)
    t2 = datetime(2099, 1, 1, 0, 0, 5, tzinfo=UTC)
    exp = datetime(2099, 1, 2, tzinfo=UTC)
    calls = []
    real_replace = calibration_module.replace_private_text

    def spy_replace(target, contents, **kwargs):
        calls.append((target, kwargs.get("fsync_dir", False)))
        return real_replace(target, contents, **kwargs)

    monkeypatch.setattr(calibration_module, "replace_private_text", spy_replace)
    verify_durable_calibration_expiry(path, "a" * 64, exp, now_utc=t1)
    assert calls == [(sidecar, True)]
    before = sidecar.read_text(encoding="utf-8")

    def fail_os_replace(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os, "replace", fail_os_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        verify_durable_calibration_expiry(path, "a" * 64, exp, now_utc=t2)
    assert sidecar.read_text(encoding="utf-8") == before
