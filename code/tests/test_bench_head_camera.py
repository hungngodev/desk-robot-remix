"""Source-only camera/status bench contracts; never physical acoustic evidence."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "desk_robot_camera_bench", ROOT / "scripts/bench_head_camera.py"
)
bench = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bench)

JPEG = b"\xff\xd8" + b"real frame" + b"\xff\xd9"


async def test_hardware_camera_cli_requires_live_mjpeg_not_snapshots(
    tmp_path, monkeypatch, capsys,
):
    import sys

    monkeypatch.setattr(sys, "argv", [
        "bench_head_camera.py", "--robot", "robot-01",
        "--report", str(tmp_path / "camera.json"),
    ])
    with pytest.raises(SystemExit) as exc:
        await bench.main()
    assert exc.value.code == 2
    assert "requires --stream persistent MJPEG" in capsys.readouterr().err
    assert not (tmp_path / "camera.json").exists()


@pytest.mark.parametrize("option", ["--camera-period", "--status-period"])
@pytest.mark.parametrize("value", ["-1", "0", "0.049", "10.001", "nan", "inf", "-inf"])
async def test_camera_cli_rejects_bad_period_before_setup(
    tmp_path, monkeypatch, capsys, option, value,
):
    import sys

    def unexpected_setup(*args, **kwargs):
        pytest.fail("Invalid periods must fail before settings, report or client setup")

    monkeypatch.setattr(bench, "load_settings", unexpected_setup)
    monkeypatch.setattr(bench, "preflight_private_report", unexpected_setup)
    monkeypatch.setattr(bench.httpx, "AsyncClient", unexpected_setup)
    monkeypatch.setattr(sys, "argv", [
        "bench_head_camera.py", "--robot", "robot-01", "--stream",
        "--report", str(tmp_path / "private" / "camera.json"), f"{option}={value}",
    ])
    with pytest.raises(SystemExit) as caught:
        await bench.main()
    assert caught.value.code == 2
    assert option in capsys.readouterr().err.splitlines()[-1]

    field = option[2:].replace("-", "_") + "_s"
    with pytest.raises(ValueError, match="periods"):
        await bench.measure(object(), "robot-01", seconds=5, **{field: float(value)})


def test_camera_only_pass_cannot_certify_simultaneous_aec_activity():
    result = {
        "camera_frames_received": 7,
        "status_latency": {"count": 7},
        "camera_error_count": 0,
        "status_error_count": 0,
        "concurrent_audio_driver_activity_observed": False,
    }
    assert bench.bench_passed(result, require_audio=False)
    assert not bench.bench_passed(result, require_audio=True)
    result["concurrent_audio_driver_activity_observed"] = True
    assert bench.bench_passed(result, require_audio=True)
    result["camera_error_count"] = 1
    assert not bench.bench_passed(result, require_audio=True)


def test_camera_bench_report_private_exclusive_and_preflighted(tmp_path):
    path = tmp_path / "private" / "trial.json"
    bench.preflight_private_report(path)
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    bench.save_private_report(path, {"robot_id": "robot-01", "stream": True})
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == {
        "robot_id": "robot-01", "stream": True,
    }
    with pytest.raises(FileExistsError):
        bench.preflight_private_report(path)
    with pytest.raises(FileExistsError):
        bench.save_private_report(path, {"stream": False})
    assert json.loads(path.read_text())["stream"] is True
    public = tmp_path / "public"
    public.mkdir(mode=0o755)
    public.chmod(0o755)
    with pytest.raises(ValueError, match="private mode"):
        bench.preflight_private_report(public / "another.json")


def test_camera_bench_rejects_symlinked_ancestor_of_private_report(tmp_path):
    # The direct parent is genuinely 0700 and not a link. A replaceable
    # ancestor must still be refused before a private bench record escapes.
    attacker = tmp_path / "attacker"
    attacker.mkdir(mode=0o700)
    (attacker / "reports").mkdir(mode=0o700)
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o777)
    shared.chmod(0o777)
    (shared / "alias").symlink_to(attacker, target_is_directory=True)
    output = shared / "alias" / "reports" / "camera.json"
    assert not output.parent.is_symlink()
    assert stat.S_IMODE(output.parent.stat().st_mode) == 0o700
    with pytest.raises(ValueError, match="unsafe symlink"):
        bench.preflight_private_report(output)
    with pytest.raises(ValueError, match="unsafe symlink"):
        bench.save_private_report(output, {"robot_id": "robot-01"})
    assert not (attacker / "reports" / "camera.json").exists()


def test_camera_bench_rejects_ancestor_alias_before_creating_missing_directory(tmp_path):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o777)
    shared.chmod(0o777)
    (shared / "alias").symlink_to(private, target_is_directory=True)
    created = private / "not_yet_created"
    output = shared / "alias" / created.name / "camera.json"
    with pytest.raises(ValueError, match="unsafe symlink"):
        bench.preflight_private_report(output)
    assert not created.exists()
    with pytest.raises(ValueError, match="unsafe symlink"):
        bench.save_private_report(output, {"camera_frames_received": 1})
    assert not created.exists()


def test_camera_bench_rejects_lexical_parent_traversal_without_mkdir(tmp_path):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    output = private / "alias" / ".." / "created" / "camera.json"
    with pytest.raises(ValueError, match="parent traversal"):
        bench.preflight_private_report(output)
    with pytest.raises(ValueError, match="parent traversal"):
        bench.save_private_report(output, {"camera_frames_received": 1})
    assert not (private / "created").exists()


async def test_camera_bench_keeps_status_independent_and_never_qualifies_hardware():
    class Head:
        def __init__(self):
            self.sequence = 0
            self.status_calls = 0

        async def snapshot(self):
            self.sequence += 1
            self._last_camera = (7, self.sequence, self.sequence * 100)
            return JPEG

        async def status(self):
            self.status_calls += 1
            return {"robot_id": "robot-01"}

    head = Head()
    result = await bench.measure(
        head, "robot-01", seconds=0.21,
        camera_period_s=0.05, status_period_s=0.05,
    )
    assert result["camera_latency"]["count"] >= 2
    assert result["status_latency"]["count"] >= 2
    assert result["distinct_source_camera_identities"] >= 2
    assert result["camera_error_count"] == 0
    assert result["status_error_count"] == 0
    assert result["sensor_exposure_clock_synchronized"] is False
    assert result["physical_aec_latency_measured"] is False
    assert result["charging_verified"] is False
    assert result["assembly_ready"] is False


async def test_hung_jpeg_does_not_prevent_body_status_reading_or_bounded_exit():
    class HungCamera:
        def __init__(self):
            self.reads = 0

        async def snapshot(self):
            await asyncio.Event().wait()

        async def status(self):
            self.reads += 1
            return {"robot_id": "robot-01"}

    head = HungCamera()
    report = await asyncio.wait_for(bench.measure(
        head, "robot-01", seconds=0.23,
        camera_period_s=0.05, status_period_s=0.05,
    ), timeout=1.0)
    assert head.reads >= 2
    assert report["camera_error_count"] >= 1
    assert "TimeoutError" in report["camera_errors"][0]
    assert report["status_error_count"] == 0
    assert report["camera_latency"]["count"] == 0


async def test_replayed_xiao_frame_identity_rejected_by_camera_bench():
    class ReplayedHead:
        _last_camera = (17, 42, 900)

        async def snapshot(self):
            return JPEG

        async def status(self):
            return {"robot_id": "robot-01"}

    report = await bench.measure(
        ReplayedHead(), "robot-01", seconds=0.16,
        camera_period_s=0.05, status_period_s=0.05,
    )
    assert report["camera_latency"]["count"] == 1
    assert report["camera_error_count"] >= 1
    assert "duplicate camera identity" in report["camera_errors"][0]


@pytest.mark.parametrize("later_sequence", [42, 41])
async def test_changed_completion_timestamp_cannot_hide_snapshot_replay(
    later_sequence,
):
    """A new completion clock never turns an old frame sequence into fresh JPEG."""
    class ReplayedHead:
        def __init__(self):
            self.reads = 0
            self._last_camera = None
            self.status_calls = 0

        async def snapshot(self):
            self.reads += 1
            sequence = 42 if self.reads == 1 else later_sequence
            self._last_camera = (17, sequence, self.reads * 1_000)
            return JPEG

        async def status(self):
            self.status_calls += 1
            return {"robot_id": "robot-01"}

    head = ReplayedHead()
    result = await bench.measure(
        head, "robot-01", seconds=.16,
        camera_period_s=.05, status_period_s=.05,
    )
    assert result["camera_latency"]["count"] == 1
    assert result["camera_error_count"] >= 1
    assert "replayed camera sequence" in result["camera_errors"][0]
    assert result["status_error_count"] == 0
    assert head.status_calls >= 2
    assert not bench.bench_passed(result, require_audio=False)


async def test_snapshot_camera_bench_rejects_reboot_without_hiding_status():
    class RebootedHead:
        def __init__(self):
            self.sequence = 0
            self._last_camera = None
            self.status_calls = 0

        async def snapshot(self):
            self.sequence += 1
            boot = 17 if self.sequence < 3 else 18
            self._last_camera = (boot, self.sequence, self.sequence * 1000)
            return JPEG

        async def status(self):
            self.status_calls += 1
            return {"robot_id": "robot-01"}

    head = RebootedHead()
    result = await bench.measure(
        head, "robot-01", seconds=0.22,
        camera_period_s=0.05, status_period_s=0.05,
    )
    assert result["camera_acquisition_mode"] == "legacy_snapshot"
    assert result["camera_frames_received"] == 2
    assert result["camera_error_count"] >= 1
    assert "Sense camera rebooted during snapshot bench" in result["camera_errors"][0]
    assert result["distinct_source_camera_identities"] == 2
    assert result["status_error_count"] == 0
    assert head.status_calls >= 2
    assert result["assembly_ready"] is False


@pytest.mark.parametrize("frame_base", [0, (1 << 32) - 321])
async def test_real_mjpeg_bench_receives_continuous_frames_without_snapshot_http(frame_base):
    import time

    class StreamingHead:
        def __init__(self):
            self._last_camera = None
            self.snapshot_calls = 0
            self.status_calls = 0
            self.audio_calls = 0

        async def audio_reference_status(self):
            self.audio_calls += 1
            return {
                "robot_id": "robot-01", "boot": 31337,
                "microphone_frames_read": frame_base + self.audio_calls * 160,
                "speaker_frames_accepted": frame_base + self.audio_calls * 320,
                "reference_overwrite_reads": 0,
                "discarded_stale_writes": 0,
                "short_output_writes": 0,
                "microphone_privacy_epoch": 7,
                "reference_underflow_reads": 8,
                "microphone_privacy_muted": False,
                "reference_integrity_failed": False,
                "speaker_playback_verified": False,
                "aec_physically_qualified": False,
            }

        async def snapshot(self):
            self.snapshot_calls += 1
            raise AssertionError("MJPEG bench must never pull single snapshots")

        async def stream_frames(self):
            for seq in range(12):
                await asyncio.sleep(.025)
                self._last_camera = (31337, seq + 1, (seq + 1) * 25000)
                yield JPEG, time.monotonic()

        async def status(self):
            self.status_calls += 1
            return {"robot_id": "robot-01"}

    head = StreamingHead()
    result = await bench.measure(
        head, "robot-01", seconds=.21, status_period_s=.05, stream=True
    )
    assert result["camera_acquisition_mode"] == "persistent_mjpeg"
    assert result["camera_frames_received"] >= 4
    assert result["successful_camera_fps"] > 4
    assert result["distinct_source_camera_identities"] >= 4
    assert result["stream_frame_interarrival"]["count"] >= 3
    assert result["camera_latency"]["count"] == 0  # no snapshot timing invented
    assert result["status_latency"]["count"] >= 3
    assert head.snapshot_calls == 0
    assert head.status_calls >= 3
    assert head.audio_calls >= 3
    assert result["concurrent_audio_samples"] >= 2
    assert result["concurrent_audio_errors"] == []
    assert result["concurrent_audio_driver_activity_observed"] is True
    assert result["concurrent_audio_counter_delta"]["microphone_frames_read"] > 0
    assert result["concurrent_audio_counter_delta"]["speaker_frames_accepted"] > 0
    assert result["physical_aec_latency_measured"] is False
    assert result["speaker_silence_verified"] is False
    assert result["camera_error_count"] == 0


@pytest.mark.parametrize("later_sequence", [42, 41])
async def test_changed_completion_timestamp_cannot_hide_mjpeg_replay(
    later_sequence,
):
    """The source sequence must increase independently of network and source time."""
    class ReplayedHead:
        def __init__(self):
            self._last_camera = None
            self.status_calls = 0

        async def stream_frames(self):
            for i, sequence in enumerate((42, later_sequence)):
                await asyncio.sleep(.02)
                self._last_camera = (17, sequence, (i + 1) * 20_000)
                yield JPEG, time.monotonic()

        async def status(self):
            self.status_calls += 1
            return {"robot_id": "robot-01"}

    head = ReplayedHead()
    result = await bench.measure(
        head, "robot-01", seconds=.16,
        status_period_s=.05, stream=True,
    )
    assert result["camera_frames_received"] == 1
    assert result["camera_error_count"] >= 1
    assert "camera sequence replayed" in result["camera_errors"][0]
    assert result["status_error_count"] == 0
    assert head.status_calls >= 2
    assert not bench.bench_passed(result, require_audio=False)


async def test_camera_continuity_cannot_claim_simultaneous_speech_without_audio(
):
    import time

    class SilentCodecHead:
        def __init__(self):
            self._last_camera = None

        async def stream_frames(self):
            for n in range(12):
                await asyncio.sleep(.02)
                self._last_camera = (8, n + 1, (n + 1) * 20000)
                yield JPEG, time.monotonic()

        async def status(self):
            return {"robot_id": "robot-01"}

        async def audio_reference_status(self):
            return {
                "robot_id": "robot-01", "boot": 8,
                "microphone_frames_read": 10,
                "speaker_frames_accepted": 10,
                "reference_overwrite_reads": 0,
                "discarded_stale_writes": 0,
                "short_output_writes": 0,
                "microphone_privacy_epoch": 7,
                "reference_underflow_reads": 0,
                "microphone_privacy_muted": False,
                "reference_integrity_failed": False,
                "speaker_playback_verified": False,
                "aec_physically_qualified": False,
            }

    result = await bench.measure(
        SilentCodecHead(), "robot-01", seconds=.17,
        status_period_s=.05, stream=True,
    )
    assert result["camera_frames_received"] >= 3
    assert result["concurrent_audio_samples"] >= 2
    assert result["concurrent_audio_errors"] == []
    assert result["concurrent_audio_driver_activity_observed"] is False
    assert result["concurrent_audio_counter_delta"]["microphone_frames_read"] == 0
    assert result["concurrent_audio_counter_delta"]["speaker_frames_accepted"] == 0


@pytest.mark.parametrize("wrong_receipt", [
    {"robot_id": "robot-02"}, {"speaker_playback_verified": True},
    {"microphone_frames_read": 1 << 53}, {"speaker_frames_accepted": 1 << 53},
    {"microphone_frames_read": True}, {"speaker_frames_accepted": -1},
    {"reference_underflow_reads": 1 << 32}, {"microphone_privacy_epoch": 1 << 32},
])
async def test_foreign_or_fabricated_audio_receipt_cannot_join_camera_bench(
    wrong_receipt,
):
    import time

    class Head:
        def __init__(self):
            self._last_camera = None

        async def stream_frames(self):
            for index in range(12):
                await asyncio.sleep(.02)
                self._last_camera = (19, index + 1, (index + 1) * 20000)
                yield JPEG, time.monotonic()

        async def status(self):
            return {"robot_id": "robot-01"}

        async def audio_reference_status(self):
            return {
                "robot_id": "robot-01", "boot": 19,
                "microphone_frames_read": 160,
                "speaker_frames_accepted": 320,
                "reference_overwrite_reads": 0,
                "discarded_stale_writes": 0,
                "short_output_writes": 0,
                "microphone_privacy_epoch": 7,
                "reference_underflow_reads": 0,
                "microphone_privacy_muted": False,
                "reference_integrity_failed": False,
                "speaker_playback_verified": False,
                "aec_physically_qualified": False,
                **wrong_receipt,
            }

    report = await bench.measure(
        Head(), "robot-01", seconds=.16,
        status_period_s=.05, stream=True,
    )
    assert report["camera_frames_received"] >= 3
    assert report["status_error_count"] == 0
    assert report["concurrent_audio_samples"] == 0
    assert report["concurrent_audio_errors"]
    assert report["concurrent_audio_driver_activity_observed"] is False



@pytest.mark.parametrize("failure", [
    "privacy_regrant", "reference_overwrite", "discarded_write",
    "short_output", "other_boot", "missing_privacy_epoch",
])
async def test_camera_aec_concurrency_cannot_hide_consent_or_codec_fault(failure, monkeypatch):
    """Changing mic permission or losing playback integrity voids A/V evidence."""
    clock = [100.0]
    audio_fault_observed = asyncio.Event()
    monkeypatch.setattr(bench, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    class Head:
        def __init__(self):
            self._last_camera = None
            self.audio_reads = 0

        async def stream_frames(self):
            for seq in range(3):
                clock[0] += .02
                self._last_camera = (73, seq + 1, (seq + 1) * 20_000)
                yield JPEG, clock[0]
            # Exercise fault admission independently of runner scheduling.
            await asyncio.wait_for(audio_fault_observed.wait(), timeout=2)
            clock[0] = 100.17

        async def status(self):
            return {"robot_id": "robot-01"}

        async def audio_reference_status(self):
            self.audio_reads += 1
            sample = {
                "robot_id": "robot-01", "boot": 73,
                "microphone_frames_read": self.audio_reads * 160,
                "speaker_frames_accepted": self.audio_reads * 320,
                "reference_underflow_reads": 0,
                "reference_overwrite_reads": 0,
                "discarded_stale_writes": 0,
                "short_output_writes": 0,
                "microphone_privacy_muted": False,
                "microphone_privacy_epoch": 7,
                "reference_integrity_failed": False,
                "speaker_playback_verified": False,
                "aec_physically_qualified": False,
            }
            if failure == "privacy_regrant" and self.audio_reads > 1:
                sample["microphone_privacy_epoch"] = 8
            elif failure == "reference_overwrite" and self.audio_reads > 1:
                sample["reference_overwrite_reads"] = self.audio_reads - 1
            elif failure == "discarded_write" and self.audio_reads > 1:
                sample["discarded_stale_writes"] = self.audio_reads - 1
            elif failure == "short_output" and self.audio_reads > 1:
                sample["short_output_writes"] = self.audio_reads - 1
            elif failure == "other_boot":
                sample["boot"] = 74
            elif failure == "missing_privacy_epoch":
                del sample["microphone_privacy_epoch"]
            if self.audio_reads >= 2:
                audio_fault_observed.set()
            return sample

    head = Head()
    report = await bench.measure(
        head, "robot-01", seconds=.17, status_period_s=.05, stream=True,
    )
    assert head.audio_reads >= 2
    assert report["camera_frames_received"] >= 3
    assert report["camera_error_count"] == 0
    assert report["concurrent_audio_driver_activity_observed"] is False
    assert not bench.bench_passed(report, require_audio=True)
    if failure == "other_boot":
        assert report["concurrent_audio_errors"] == []
        assert report["concurrent_audio_boot_matches_camera"] is False
    elif failure in ("privacy_regrant", "missing_privacy_epoch"):
        assert report["concurrent_audio_errors"]
    else:
        counter = {
            "reference_overwrite": "reference_overwrite_reads",
            "discarded_write": "discarded_stale_writes",
            "short_output": "short_output_writes",
        }[failure]
        assert report["concurrent_audio_errors"] == []
        assert report["concurrent_audio_counter_delta"][counter] > 0


async def test_cancelled_camera_bench_closes_stream_lease():
    """Cancelling a bench must release the same live MJPEG HTTP lease."""
    entered, closed = asyncio.Event(), asyncio.Event()

    class Head:
        async def stream_frames(self):
            try:
                entered.set()
                while True:
                    await asyncio.sleep(10)
                    yield b"unused", 0
            finally:
                closed.set()

        async def status(self):
            return {"robot_id": "robot-01"}

    task = asyncio.create_task(
        bench.measure(Head(), "robot-01", seconds=60,
                      status_period_s=.05, stream=True)
    )
    await asyncio.wait_for(entered.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed.is_set()  # Lease closed before cancellation completes.


@pytest.mark.parametrize("failure", ["stream", "scoring", "close"])
async def test_recent_frame_cannot_hide_nested_timeout(monkeypatch, failure):
    now = 0.0
    ready, closed = asyncio.Event(), asyncio.Event()
    monkeypatch.setattr(bench, "time", SimpleNamespace(monotonic=lambda: now))

    def score(jpeg):
        if now == 4.5:
            raise TimeoutError("scoring")
        return jpeg, bytes(64 * 48), 1.0

    monkeypatch.setattr(bench, "prepare_frame", score)

    class Head:
        async def status(self):
            ready.set()
            return {"robot_id": "robot-01"}

        async def stream_frames(self):
            nonlocal now
            await ready.wait()
            try:
                for seq in range(1, 6):
                    now = seq - 0.5
                    self._last_camera = (1, seq, seq * 1_000_000)
                    yield JPEG, now
                if failure == "stream":
                    raise TimeoutError("stream")
                now = 5.0
                yield JPEG, now  # End the loop, then let aclosing retire this generator.
            finally:
                closed.set()
                now = 5.0
                if failure == "close":
                    raise TimeoutError("close")

    report = await bench.measure(
        Head(), "robot-01", seconds=5, status_period_s=.05, stream=True,
        score_motion=failure == "scoring",
    )
    assert closed.is_set() and report["camera_frames_received"] == 5
    assert report["status_latency"]["count"] and not report["status_error_count"]
    assert report["camera_error_count"] == 1
    assert "timed out" in report["camera_errors"][0]
    assert not bench.bench_passed(report, require_audio=False)
    assert not report["physical_motion_qualified"] and not report["physical_aec_latency_measured"]


@pytest.mark.parametrize("case", ["deadline", "deadline_and_close_error", "cancel_and_close_error"])
async def test_stream_timeout_preserves_deadline_and_caller_cancellation(case):
    entered, closed = asyncio.Event(), asyncio.Event()

    class Head:
        _last_camera = (1, 1, 100_000)

        async def stream_frames(self):
            try:
                yield JPEG, time.monotonic()
                entered.set()
                await asyncio.Event().wait()
            finally:
                closed.set()
                if case != "deadline":
                    raise TimeoutError("close")

    run = bench._BenchRun(Head(), "robot-01", .12, 1, .05, True, False)
    task = asyncio.create_task(run.receive_stream())
    await asyncio.wait_for(entered.wait(), 1)
    if case == "cancel_and_close_error":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await asyncio.wait_for(task, 2)
        assert run.camera_error_count == int(case == "deadline_and_close_error")
    assert closed.is_set()


async def test_stalled_continuous_mjpeg_is_reported_not_mistaken_for_live():
    class StalledHead:
        _last_camera = None
        status_calls = 0

        async def stream_frames(self):
            await asyncio.Event().wait()
            yield JPEG, 0.0

        async def status(self):
            self.status_calls += 1
            return {"robot_id": "robot-01"}

    head = StalledHead()
    report = await asyncio.wait_for(
        bench.measure(
            head, "robot-01", seconds=.12,
            status_period_s=.05, stream=True,
        ), timeout=1.5
    )
    assert report["camera_frames_received"] == 0
    assert report["camera_error_count"] >= 1
    assert report["status_latency"]["count"] >= 2
    assert head.status_calls >= 2
    assert report["speaker_silence_verified"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("cleanup_error", [False, True])
@pytest.mark.parametrize("period", [None, 0.05, 10])
async def test_cli_ignores_ambient_proxy_for_authenticated_live_camera_bench(
    tmp_path, monkeypatch, cleanup_error, period,
):
    """The live MJPEG and status bearer cannot inherit a system HTTP proxy."""
    import sys

    monkeypatch.setenv("HTTPS_PROXY", "http://unexpected-proxy.invalid:8080")
    monkeypatch.setenv("ALL_PROXY", "http://unexpected-proxy.invalid:8080")
    monkeypatch.setattr(sys, "argv", [
        "bench_head_camera.py", "--robot", "robot-01", "--stream",
        "--seconds", "5", "--report", str(tmp_path / "camera.json"),
    ])

    if period is not None:
        sys.argv.extend(["--camera-period", str(period), "--status-period", str(period)])

    class Robot:
        id = "robot-01"
        device_id = "unique-sense-device"

    class Settings:
        mode = "hardware"
        voice_vision_tools_enabled = True
        camera_consent_generation = 0

        def robot(self, name):
            assert name == "robot-01"
            return Robot()

    monkeypatch.setattr(bench, "load_settings", lambda _config: Settings())
    client_options = []

    class Client:
        def __init__(self, **kwargs):
            client_options.append(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    monkeypatch.setattr(bench.httpx, "AsyncClient", Client)
    cleanups = []

    async def revoke(*, force):
        cleanups.append(force)
        if cleanup_error:
            raise bench.HeadError("Synthetic revoke failure")

    def head_factory(robot, client, *, strict_capture, camera_grant):
        from types import SimpleNamespace

        assert robot.id == "robot-01"
        assert isinstance(client, Client)
        assert strict_capture is True
        assert camera_grant() == (0, True)
        return SimpleNamespace(
            retire_camera_permission=lambda: None, camera_permission_needs_revoke=True,
            revoke_camera_permission=revoke,
        )

    monkeypatch.setattr(bench, "HttpHead", head_factory)

    async def fake_measure(
        head, robot_id, *, seconds, camera_period_s, status_period_s,
        stream, score_motion,
    ):
        assert head is not None
        assert robot_id == "robot-01"
        assert seconds == 5
        assert camera_period_s == (1.0 if period is None else period)
        assert status_period_s == (0.2 if period is None else period)
        assert stream is True
        assert score_motion is False
        return {"camera_frames_received": 0, "speaker_silence_verified": False,
                "camera_error_count": 0, "camera_errors": []}

    monkeypatch.setattr(bench, "measure", fake_measure)
    monkeypatch.setattr(bench, "bench_passed", lambda _r, *, require_audio: False)
    assert await bench.main() == 1
    assert client_options == [{"trust_env": False}]
    assert cleanups == [True]
    saved = json.loads((tmp_path / "camera.json").read_text())
    assert saved["camera_error_count"] == int(cleanup_error)
    assert bool(saved["camera_errors"]) is cleanup_error
    assert saved["speaker_silence_verified"] is False
    assert saved["concurrent_audio_required_by_operator"] is False


async def test_camera_bench_requires_operator_consent_before_creating_client(tmp_path, monkeypatch):
    import sys

    report = tmp_path / "must-not-exist.json"
    monkeypatch.setattr(sys, "argv", [
        "bench_head_camera.py", "--robot", "robot-01", "--stream", "--seconds", "5",
        "--report", str(report),
    ])
    monkeypatch.setattr(bench, "load_settings", lambda _: SimpleNamespace(
        mode="hardware", voice_vision_tools_enabled=False,
    ))

    def unexpected_client(**_kwargs):
        raise AssertionError("Camera opt-out must fail before client construction")

    monkeypatch.setattr(bench.httpx, "AsyncClient", unexpected_client)
    with pytest.raises(SystemExit) as caught:
        await bench.main()
    assert caught.value.code == 2
    assert not report.exists()


@pytest.mark.parametrize("identity", [
    None, [], (1, 2), (True, 1, 1), (1, 0, 1), (1, 1, 0),
    (1, 1, 1 << 63), (1, 1, float("nan")), (-1, 1, 1),
    (1, [], 1), (1, 1 << 32, 1),
])
@pytest.mark.parametrize("stream", [False, True])
async def test_camera_bench_rejects_missing_or_malformed_provenance(identity, stream):
    class Head:
        _last_camera = identity

        async def snapshot(self):
            return JPEG

        async def stream_frames(self):
            yield JPEG, time.monotonic()

        async def status(self):
            return {"robot_id": "robot-01"}

    result = await bench.measure(
        Head(), "robot-01", seconds=.12, stream=stream,
        camera_period_s=.05, status_period_s=.05,
    )
    assert result["camera_frames_received"] == 0
    assert result["camera_error_count"] >= 1
    assert "invalid authenticated camera frame identity" in result["camera_errors"][0]
    assert result["status_error_count"] == 0
    assert not bench.bench_passed(result, require_audio=False)


@pytest.mark.parametrize("completed", [100, 99])
async def test_snapshot_bench_rejects_regressed_completion_with_new_sequence(completed):
    class Head:
        seq = 0

        async def snapshot(self):
            self.seq += 1
            self._last_camera = (1, self.seq, 100 if self.seq == 1 else completed)
            return JPEG

        async def status(self):
            return {"robot_id": "robot-01"}

    result = await bench.measure(
        Head(), "robot-01", seconds=.16, camera_period_s=.05, status_period_s=.05,
    )
    assert result["camera_frames_received"] == 1
    assert result["camera_error_count"] >= 1
    assert "completion clock regressed" in result["camera_errors"][0]


@pytest.mark.parametrize("received", [float("nan"), float("inf"), -1, True])
async def test_stream_bench_rejects_invalid_receipt_clock(received):
    class Head:
        _last_camera = (1, 1, 1)

        async def stream_frames(self):
            yield JPEG, received

        async def status(self):
            return {"robot_id": "robot-01"}

    result = await bench.measure(
        Head(), "robot-01", seconds=.12, stream=True, status_period_s=.05,
    )
    assert result["camera_frames_received"] == 0
    assert "Invalid camera stream receipt clock" in result["camera_errors"][0]


async def test_cancelled_status_poll_releases_camera_and_audio_leases():
    """A child cancellation must not leave sibling bench tasks running."""
    camera_entered, audio_entered = asyncio.Event(), asyncio.Event()
    camera_closed, audio_closed = asyncio.Event(), asyncio.Event()

    class Head:
        async def stream_frames(self):
            try:
                camera_entered.set()
                await asyncio.Event().wait()
                yield JPEG, 0.0
            finally:
                camera_closed.set()

        async def status(self):
            await camera_entered.wait()
            await audio_entered.wait()
            raise asyncio.CancelledError

        async def audio_reference_status(self):
            try:
                audio_entered.set()
                await asyncio.Event().wait()
            finally:
                audio_closed.set()

    baseline = asyncio.all_tasks()
    try:
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(
                bench.measure(Head(), "robot-01", seconds=60, stream=True),
                timeout=2,
            )
        assert camera_closed.is_set()
        assert audio_closed.is_set()
    finally:
        # Keep the negative regression isolated even on the unfixed code.
        pending = asyncio.all_tasks() - baseline
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


@pytest.mark.parametrize("score_motion", [False, True])
async def test_motion_scoring_preserves_frame_accounting_and_one_hz_gate(
    monkeypatch, score_motion,
):
    """Use a logical receipt clock instead of sleeps to exercise scoring cadence."""
    class Clock:
        now = 0.0

        def monotonic(self):
            return self.now

    clock = Clock()
    monkeypatch.setattr(bench, "time", clock)
    prepared = []
    comparisons = []

    def prepare(jpeg):
        prepared.append(jpeg)
        return jpeg, jpeg, 10.0 * len(prepared)

    def change(before, after):
        comparisons.append((before, after))
        return 0.375

    monkeypatch.setattr(bench, "prepare_frame", prepare)
    monkeypatch.setattr(bench, "change_fraction", change)
    frames = [JPEG + bytes([i]) + b"\xff\xd9" for i in range(3)]

    class Head:
        async def stream_frames(self):
            for i, received in enumerate((0.1, 0.6, 1.2)):
                clock.now = received
                self._last_camera = (7, i + 1, round(received * 1_000_000))
                yield frames[i], received
            clock.now = 1.3

        async def status(self):
            return {"robot_id": "robot-01"}

    report = await bench.measure(
        Head(), "robot-01", seconds=1.3, stream=True, score_motion=score_motion,
    )
    assert report["camera_frames_received"] == 3
    assert report["distinct_source_camera_identities"] == 3
    assert report["camera_error_count"] == 0
    assert report["stream_frame_interarrival"]["count"] == 2
    assert report["motion_score_instrumented"] is score_motion
    assert report["motion_sample_pair_count"] == int(score_motion)
    assert report["motion_changed_fraction_max"] == (0.375 if score_motion else None)
    assert report["motion_changed_fraction_p95"] == (0.375 if score_motion else None)
    assert report["brightness_change_max"] == (10.0 if score_motion else None)
    assert prepared == ([frames[0], frames[2]] if score_motion else [])
    assert comparisons == ([(frames[0], frames[2])] if score_motion else [])
    assert report["physical_motion_qualified"] is False


async def test_final_audio_diagnostic_does_not_dilute_camera_fps(monkeypatch):
    """Advance only the benchmark clock during the final optional GET."""
    class Clock:
        offset = 0.0

        def monotonic(self):
            return time.monotonic() + self.offset

    clock = Clock()
    monkeypatch.setattr(bench, "time", clock)

    class Head:
        seq = 0
        audio_calls = 0

        async def snapshot(self):
            self.seq += 1
            self._last_camera = (7, self.seq, self.seq * 100)
            return JPEG

        async def status(self):
            return {"robot_id": "robot-01"}

        async def audio_reference_status(self):
            self.audio_calls += 1
            clock.offset += 100.0
            return {"diagnostic": "read-only"}

    head = Head()
    report = await bench.measure(
        head, "robot-01", seconds=0.1, camera_period_s=0.05, status_period_s=0.05,
    )
    assert head.audio_calls == 1
    assert report["camera_frames_received"] > 0
    assert report["elapsed_s"] < 100.0
    assert report["successful_camera_fps"] > 1.0
    assert report["aec_reference_diagnostics"] == {"diagnostic": "read-only"}
    assert report["aec_reference_probe_error"] is None
    assert report["concurrent_audio_samples"] == 0
    assert report["speaker_silence_verified"] is False
