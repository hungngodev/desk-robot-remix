"""Sense AEC diagnostic polling cannot claim physical playback or leak PCM."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import stat
import sys
import time
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "sense_audio_bench", ROOT / "scripts/bench_head_audio.py"
)
bench = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bench)


def test_audio_diagnostic_receipts_are_private_and_exclusive(tmp_path):
    path = tmp_path / "audio-private" / "diagnostic.json"
    bench.preflight_private_report(path)
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    bench.save_private_report(path, {"robot_id": "robot-01", "aec": False})
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text())["aec"] is False
    with pytest.raises(FileExistsError):
        bench.save_private_report(path, {"aec": True})
    assert json.loads(path.read_text())["aec"] is False
    public = tmp_path / "public"
    public.mkdir(mode=0o755)
    public.chmod(0o755)
    with pytest.raises(ValueError, match="private mode"):
        bench.preflight_private_report(public / "leak.json")


def test_audio_diagnostic_report_rejects_replaceable_ancestor_symlink(tmp_path):
    # The immediate child is 0700 and not itself a symlink. An older
    # preflight trusted it even though an ancestor redirected the write.
    target = tmp_path / "attacker"
    target.mkdir(mode=0o700)
    (target / "reports").mkdir(mode=0o700)
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o777)
    shared.chmod(0o777)
    (shared / "alias").symlink_to(target, target_is_directory=True)
    report = shared / "alias" / "reports" / "acoustic.json"
    with pytest.raises(ValueError, match="unsafe symlink"):
        bench.preflight_private_report(report)
    with pytest.raises(ValueError, match="unsafe symlink"):
        bench.save_private_report(report, {"private": True})
    assert not (target / "reports" / "acoustic.json").exists()


def test_audio_bench_rejects_symlink_ancestor_without_creating_target_directory(
    tmp_path,
):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o777)
    shared.chmod(0o777)
    (shared / "alias").symlink_to(private, target_is_directory=True)
    unexpected = private / "not_yet_created"
    output = shared / "alias" / unexpected.name / "diagnostic.json"
    with pytest.raises(ValueError, match="unsafe symlink"):
        bench.preflight_private_report(output)
    assert not unexpected.exists()
    with pytest.raises(ValueError, match="unsafe symlink"):
        bench.save_private_report(output, {"microphone_frames_read": 1})
    assert not unexpected.exists()


def test_audio_bench_rejects_parent_traversal_before_mkdir(tmp_path):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    output = private / "alias" / ".." / "created" / "diagnostic.json"
    with pytest.raises(ValueError, match="parent traversal"):
        bench.preflight_private_report(output)
    with pytest.raises(ValueError, match="parent traversal"):
        bench.save_private_report(output, {"microphone_frames_read": 1})
    assert not (private / "created").exists()


@pytest.fixture(autouse=True)
def _nominal_receipt_clock(monkeypatch):
    """Keep unrelated negative cases from failing solely on rate drift."""
    receipt_times = count(0, 1_000_000_000)
    monkeypatch.setattr(bench, "time", SimpleNamespace(
        monotonic=time.monotonic, monotonic_ns=lambda: next(receipt_times),
    ))


def _sample(n: int, *, robot_id: str = "robot-01", failure=False,
            underflow_reads: int = 8) -> dict:
    return {
        "robot_id": robot_id,
        "boot": 19,
        "reference_underflow_reads": underflow_reads,
        "reference_overwrite_reads": 0,
        "discarded_stale_writes": 0,
        "short_output_writes": 0,
        "microphone_frames_read": n * 16000,
        "speaker_frames_accepted": n * 32000,
        "sample_time_us": n * 1_000_000,
        "microphone_privacy_muted": False,
        "microphone_privacy_epoch": 0,
        "reference_integrity_failed": failure,
        "speaker_playback_verified": False,
        "aec_physically_qualified": False,
    }


@pytest.mark.parametrize(("mic_hz", "speaker_hz", "healthy"), [
    (16000, 32000, True),
    (15840, 31680, True),
    (16160, 32320, True),
    (15839, 31678, False),
    (16161, 32322, False),
    (16000, 31679, False),
    (16000, 32321, False),
    (8000, 16000, False),
    (15840, 32320, False),
    (16000, 0, False),
])
async def test_audio_bench_samples_real_codec_status_without_pcm_or_motor(
    mic_hz, speaker_hz, healthy,
):

    class Head:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return dict(
                _sample(self.calls),
                microphone_frames_read=self.calls * mic_hz,
                speaker_frames_accepted=self.calls * speaker_hz,
            )

    head = Head()
    report = await bench.measure(
        head, "robot-01", seconds=0.17, poll_period_s=0.05,
    )
    assert head.calls >= 2
    assert report["samples"] >= 2
    assert report["reference_counter_delta"]["reference_underflow_reads"] == 0
    assert report["probe_errors"] == 0
    assert report["counter_interval_s"] == report["samples"] - 1
    assert report["counter_throughput_hz"] == {
        "microphone_frames_read": mic_hz, "speaker_frames_accepted": speaker_hz,
    }
    assert report["counter_rate_within_tolerance"] is healthy
    assert report["reference_software_integrity_observed"] is healthy
    assert report["physical_aec_delay_measured"] is False
    assert report["actual_speaker_playback_verified"] is False
    assert report["natural_human_barge_in_verified"] is False
    assert report["raw_pcm_captured"] is False


@pytest.mark.parametrize(("first_delay", "expected", "errors"), [
    (60, 60, 0),
    (0, 0, 0),
    (250, 250, 0),
    (None, 110, 1),
    (True, 110, 1),
    (251, 110, 1),
])
async def test_audio_bench_reports_configuration_from_first_admitted_sample(
    monkeypatch, first_delay, expected, errors,
):
    token_env = "INERT_AUDIO_REPORT_BEARER"
    monkeypatch.setenv(token_env, "a" * 32)
    robot = SimpleNamespace(
        id="robot-01", head_url="http://head.test", token_env=token_env,
    )
    calls = 0

    def respond(request):
        nonlocal calls
        assert request.method == "GET" and request.url.path == "/api/audio.reference"
        calls += 1
        sample = _sample(calls)
        delay = first_delay if calls == 1 else 110
        if delay is not None:
            sample["aec_delay_config_ms"] = delay
        return httpx.Response(200, json=sample)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        report = await bench.measure(
            bench.HttpHead(robot, client), robot.id, seconds=0.17, poll_period_s=0.05,
        )

    assert report["samples"] >= 2
    assert report["probe_errors"] == errors
    assert report["head_boot"] == 19
    assert report["first_sample_aec_delay_config_ms"] == expected
    assert report["reference_software_integrity_observed"] is (errors == 0)
    assert report["physical_aec_delay_measured"] is False


@pytest.mark.parametrize("bad", [
    _sample(1, robot_id="robot-02"),
    dict(_sample(1), speaker_playback_verified=True),
    dict(_sample(1), reference_overwrite_reads=True),
    dict(_sample(1), aec_physically_qualified=True),
])
async def test_audio_bench_rejects_foreign_and_untrusted_status(bad):
    class Head:
        async def audio_reference_status(self):
            return bad

    report = await bench.measure(
        Head(), "robot-01", seconds=0.11, poll_period_s=0.05,
    )
    assert report["samples"] == 0
    assert report["probe_errors"] >= 1
    assert report["reference_software_integrity_observed"] is False


async def test_audio_bench_rejects_fresh_reference_underflows():
    class Head:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return _sample(self.calls, underflow_reads=8 + self.calls)

    result = await bench.measure(
        Head(), "robot-01", seconds=0.13, poll_period_s=0.05,
    )
    assert result["samples"] >= 2
    assert result["reference_counter_delta"]["reference_underflow_reads"] > 0
    assert result["counter_rate_within_tolerance"] is True
    assert result["reference_software_integrity_observed"] is False
    assert result["physical_aec_delay_measured"] is False


@pytest.mark.parametrize("missing", [
    "microphone_frames_read", "speaker_frames_accepted",
])
async def test_audio_bench_cannot_pass_with_idle_microphone_or_speaker(missing):
    class SilentPathHead:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return dict(_sample(self.calls), **{missing: 0})

    result = await bench.measure(
        SilentPathHead(), "robot-01", seconds=0.17, poll_period_s=0.05,
    )
    assert result["samples"] >= 2
    assert result["reference_counter_delta"][missing] == 0
    assert result["reference_software_integrity_observed"] is False
    assert result["physical_aec_delay_measured"] is False


async def test_audio_bench_rejects_active_boot_privacy_mute():
    class MutedHead:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return dict(_sample(self.calls), microphone_privacy_muted=True,
                        microphone_privacy_epoch=1)

    result = await bench.measure(
        MutedHead(), "robot-01", seconds=0.16, poll_period_s=0.05,
    )
    assert result["samples"] >= 2
    assert result["microphone_privacy_muted_observed"] is True
    assert result["counter_rate_within_tolerance"] is True
    assert result["reference_software_integrity_observed"] is False
    assert result["actual_speaker_playback_verified"] is False


async def test_audio_bench_rejects_mute_epoch_change_even_after_unmute():
    class ToggledHead:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return dict(_sample(self.calls),
                        microphone_privacy_muted=self.calls == 2,
                        microphone_privacy_epoch=max(0, self.calls - 1))

    result = await bench.measure(
        ToggledHead(), "robot-01", seconds=0.2, poll_period_s=0.05,
    )
    assert result["samples"] >= 2
    assert result["microphone_privacy_muted_observed"] is True
    assert result["microphone_privacy_epoch_delta"] > 0
    assert result["reference_software_integrity_observed"] is False


async def test_audio_bench_rejects_privacy_regrant_between_samples():
    # Both observations say unmuted, but the device privacy epoch proves
    # a revoke and regrant occurred between samples.
    class RegrantedHead:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return dict(_sample(self.calls),
                        microphone_privacy_epoch=7 if self.calls == 1 else 8)

    report = await bench.measure(
        RegrantedHead(), "robot-01", seconds=0.17, poll_period_s=0.05,
    )
    assert report["samples"] >= 2
    assert report["probe_errors"] == 0
    assert report["microphone_privacy_muted_observed"] is False
    assert report["microphone_privacy_epoch_delta"] == 1
    assert report["counter_rate_within_tolerance"] is True
    assert report["reference_software_integrity_observed"] is False
    assert report["actual_speaker_playback_verified"] is False
    assert report["physical_aec_delay_measured"] is False


async def test_audio_bench_rejects_regressed_privacy_epoch():
    class EpochRewindHead:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return dict(_sample(self.calls), microphone_privacy_epoch=(8 if self.calls == 1 else 7))

    result = await bench.measure(
        EpochRewindHead(), "robot-01", seconds=0.13, poll_period_s=0.05,
    )
    assert result["counter_regressions"] >= 1
    assert result["reference_software_integrity_observed"] is False


async def test_audio_bench_rejects_incomplete_speaker_output_receipts():
    class Head:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return dict(_sample(self.calls), short_output_writes=self.calls - 1)

    result = await bench.measure(
        Head(), "robot-01", seconds=0.15, poll_period_s=0.05,
    )
    assert result["samples"] >= 2
    assert result["reference_counter_delta"]["short_output_writes"] > 0
    assert result["counter_rate_within_tolerance"] is True
    assert result["reference_software_integrity_observed"] is False
    assert result["actual_speaker_playback_verified"] is False


async def test_audio_bench_rejects_regressed_output_integrity_counter():
    class Head:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return dict(_sample(self.calls), short_output_writes=5 if self.calls == 1 else 4)

    result = await bench.measure(
        Head(), "robot-01", seconds=0.15, poll_period_s=0.05,
    )
    assert result["counter_regressions"] >= 1
    assert result["reference_software_integrity_observed"] is False


async def test_audio_bench_counter_reset_cannot_be_healthy():
    class ResetHead:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return _sample(
                self.calls, underflow_reads=10 if self.calls == 1 else 9,
            )

    report = await bench.measure(
        ResetHead(), "robot-01", seconds=0.12, poll_period_s=0.05,
    )
    assert report["counter_regressions"] >= 1
    assert report["reference_software_integrity_observed"] is False


async def test_audio_bench_rejects_silent_device_reboot_with_zero_counters():
    class RebootingHead:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return dict(
                _sample(self.calls, underflow_reads=0),
                boot=19 if self.calls == 1 else 20,
            )

    report = await bench.measure(
        RebootingHead(), "robot-01", seconds=0.15, poll_period_s=0.05,
    )
    assert report["head_boot"] == 19
    assert report["counter_regressions"] >= 1
    assert report["reference_software_integrity_observed"] is False
    assert report["actual_speaker_playback_verified"] is False


async def test_audio_bench_hung_endpoint_cannot_block_completion():
    class Head:
        async def audio_reference_status(self):
            await asyncio.Event().wait()

    report = await asyncio.wait_for(
        bench.measure(Head(), "robot-01", seconds=0.12, poll_period_s=0.05),
        timeout=0.5,
    )
    assert report["samples"] == 0
    assert report["probe_errors"] >= 1
    assert report["actual_speaker_playback_verified"] is False


@pytest.mark.parametrize("seconds, period", [
    (float("nan"), 0.2), (0.2, float("inf")), (True, 0.2),
    (0, 0.2), (0.5, 0), (0.5, 20),
])
async def test_audio_bench_rejects_unbounded_intervals(seconds, period):
    with pytest.raises(ValueError, match="Invalid bounded audio"):
        await bench.measure(None, "robot-01", seconds=seconds, poll_period_s=period)


@pytest.mark.parametrize("fault", [
    "missing", "malformed", "unknown", "occupied", "public", "unwritable",
    "duration", "period", "simulation", "device",
])
async def test_cli_rejects_audio_setup_before_client(tmp_path, monkeypatch, capsys, fault):
    config = tmp_path / "private-value.toml"
    report = tmp_path / "reports" / "private-value.json"
    report.parent.mkdir(mode=0o700)
    robot = "private-value" if fault == "unknown" else "robot-01"
    mode = "simulation" if fault == "simulation" else "hardware"
    device = "" if fault == "device" else "synthetic"
    if fault == "malformed":
        config.write_text('key = "private-value')
    elif fault != "missing":
        config.write_text(
            f'mode = "{mode}"\n[[robots]]\nid = "robot-01"\nname = "Test"\n'
            f'token_env = "TEST_TOKEN"\ndevice_id = "{device}"\n'
        )
    if fault == "occupied":
        report.write_text("earlier")
    elif fault == "public":
        report.parent.chmod(0o755)
    elif fault == "unwritable":
        def denied(_path):
            raise PermissionError("private-value")
        monkeypatch.setattr(bench, "preflight_private_report", denied)

    monkeypatch.setattr("sys.argv", [
        "bench", "--config", str(config), "--robot", robot, "--report", str(report),
        "--seconds", "4" if fault == "duration" else "5",
        "--poll-period", "3" if fault == "period" else "0.2",
    ])
    monkeypatch.setattr(bench.httpx, "AsyncClient", lambda **kw: pytest.fail("unexpected client"))
    with pytest.raises(SystemExit) as exc:
        await bench.main()
    captured = capsys.readouterr()
    assert exc.value.code == 2 and not captured.out and "error:" in captured.err
    assert "private-value" not in captured.err
    if fault == "occupied":
        assert report.read_text() == "earlier"
    else:
        assert not report.exists()


@pytest.fixture
def audio_client(tmp_path, monkeypatch):
    """The operator's bearer and AEC diagnostics stay on the selected device."""
    monkeypatch.setenv("HTTPS_PROXY", "http://unexpected-proxy.invalid:8080")
    monkeypatch.setenv("ALL_PROXY", "http://unexpected-proxy.invalid:8080")
    monkeypatch.setattr(sys, "argv", [
        "bench_head_audio.py", "--robot", "robot-01",
        "--seconds", "5", "--report", str(tmp_path / "audio.json"),
    ])

    class Robot:
        id = "robot-01"
        device_id = "unique-sense-device"

    class Settings:
        mode = "hardware"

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

    head = SimpleNamespace()

    def head_factory(robot, client):
        assert robot.id == "robot-01"
        assert isinstance(client, Client)
        return head

    monkeypatch.setattr(bench, "HttpHead", head_factory)
    return client_options, head


@pytest.fixture
def audio_cli(audio_client, monkeypatch):
    client_options, _ = audio_client

    async def fake_measure(head, robot_id, *, seconds, poll_period_s):
        assert head is not None
        assert robot_id == "robot-01"
        assert seconds == 5
        assert poll_period_s == 0.2
        return report

    report = {
        "coverage_complete": True,
        "reference_software_integrity_observed": False,
        "actual_speaker_playback_verified": False,
    }
    monkeypatch.setattr(bench, "measure", fake_measure)
    return client_options, report


@pytest.mark.parametrize("first_gap_ns,span_ns,gaps,complete", [
    (300_000_000, 4_800_000_000, 0, True),
    (899_999_999, 4_800_000_000, 0, True),
    (900_000_000, 4_100_000_000, 0, True),
    (900_000_001, 4_800_000_000, 1, False),
    (300_000_000, 4_099_999_999, 0, False),
    (300_000_000, 4_100_000_001, 0, True),
    (300_000_000, 3_900_000_000, 0, False),
])
async def test_audio_cli_requires_coverage_even_with_healthy_counters(
    tmp_path, monkeypatch, capsys, audio_client, first_gap_ns, span_ns, gaps, complete,
):
    _, head = audio_client
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--poll-period", "0.3"])
    # At 300 ms per poll, the maximum gap is 900 ms and the 5 s span floor is 4.1 s.
    ticks = iter([*range(first_gap_ns, span_ns, 300_000_000), span_ns, 5_000_000_000])
    now_ns = 0

    async def advance(_delay):
        nonlocal now_ns
        now_ns = next(ticks)

    async def sample():
        mic = round(now_ns * 16_000 / 1_000_000_000)
        return dict(
            _sample(0),
            microphone_frames_read=mic,
            speaker_frames_accepted=2 * mic,
            sample_time_us=now_ns // 1000,
        )

    head.audio_reference_status = sample
    monkeypatch.setattr(bench, "time", SimpleNamespace(
        monotonic=lambda: now_ns / 1_000_000_000,
        monotonic_ns=lambda: now_ns,
    ))
    monkeypatch.setattr(bench, "asyncio", SimpleNamespace(
        sleep=advance, wait_for=asyncio.wait_for, CancelledError=asyncio.CancelledError,
    ))
    status = await bench.main()
    report = json.loads((tmp_path / "audio.json").read_text())
    assert report == json.loads(capsys.readouterr().out)
    assert report["reference_software_integrity_observed"] is True
    assert report["counter_interval_s"] == pytest.approx(
        span_ns / 1_000_000_000, abs=1e-6,
    )
    assert report["first_receipt_span_s"] == round(span_ns / 1_000_000_000, 3)
    assert report["gap_count"] == gaps
    assert report["coverage_complete"] is complete
    assert status == (0 if complete else 1)


@pytest.mark.parametrize("integrity", [False, True])
async def test_cli_ignores_ambient_proxy_for_authenticated_audio_bench(
    tmp_path, capsys, audio_cli, integrity,
):
    client_options, receipt = audio_cli
    receipt["reference_software_integrity_observed"] = integrity
    assert await bench.main() == (0 if integrity else 1)
    assert client_options == [{"trust_env": False}]
    report = json.loads((tmp_path / "audio.json").read_text())
    assert report == receipt == json.loads(capsys.readouterr().out)
    assert report["actual_speaker_playback_verified"] is False


@pytest.mark.parametrize("failure", [PermissionError, ValueError])
async def test_cli_failed_audio_save_has_no_receipt(audio_cli, monkeypatch, capsys, failure):
    def denied(*args):
        raise failure("private-value")

    monkeypatch.setattr(bench, "save_private_report", denied)
    with pytest.raises(SystemExit) as exc:
        await bench.main()
    captured = capsys.readouterr()
    assert exc.value.code == 3 and not captured.out and "report" in captured.err
    assert "private-value" not in captured.err


@pytest.mark.parametrize("failure", [OSError, RuntimeError, asyncio.CancelledError])
async def test_cli_propagates_audio_measurement_errors(audio_cli, monkeypatch, capsys, failure):
    async def failed(*args, **kwargs):
        raise failure()

    monkeypatch.setattr(bench, "measure", failed)
    with pytest.raises(failure):
        await bench.main()
    assert not capsys.readouterr().out


@pytest.mark.parametrize("missing", ["microphone_frames_read", "speaker_frames_accepted"])
async def test_audio_bench_rejects_missing_counter_between_healthy_receipts(missing):
    class Head:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            sample = _sample(self.calls)
            if self.calls == 2:
                del sample[missing]
            return sample

    report = await bench.measure(Head(), "robot-01", seconds=0.22, poll_period_s=0.05)
    assert report["samples"] >= 2
    assert report["probe_errors"] == 1
    assert report["counter_rate_within_tolerance"] is True
    assert report["reference_software_integrity_observed"] is False
    assert report["actual_speaker_playback_verified"] is False


async def test_audio_bench_uses_source_sample_time_across_http_jitter(monkeypatch):
    receipt_times = count(0, 1_060_000_000)
    monkeypatch.setattr(bench, "time", SimpleNamespace(
        monotonic=time.monotonic, monotonic_ns=lambda: next(receipt_times),
    ))

    class Head:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return _sample(min(self.calls, 2))

    report = await bench.measure(Head(), "robot-01", seconds=0.11, poll_period_s=0.05)
    assert report["source_rate_available"] is True
    assert report["counter_interval_s"] == 1.0
    assert report["counter_rate_within_tolerance"] is True


async def test_audio_bench_rejects_non_increasing_sample_time_us():
    class Head:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return dict(_sample(self.calls), sample_time_us=1_000_000)

    report = await bench.measure(Head(), "robot-01", seconds=0.11, poll_period_s=0.05)
    assert report["counter_regressions"] >= 1
    assert report["probe_errors"] >= 1
    assert report["reference_software_integrity_observed"] is False


async def test_audio_bench_accepts_64bit_progress_and_rejects_missing_sample_time():
    base = 0x1_0000_0000

    class HighCountHead:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            return dict(
                _sample(self.calls),
                microphone_frames_read=base + self.calls * 16000,
                speaker_frames_accepted=2 * base + self.calls * 32000,
            )

    high = await bench.measure(HighCountHead(), "robot-01", seconds=0.11, poll_period_s=0.05)
    assert high["probe_errors"] == 0
    assert high["counter_rate_within_tolerance"] is True

    class LegacyHead:
        def __init__(self):
            self.calls = 0

        async def audio_reference_status(self):
            self.calls += 1
            s = _sample(self.calls)
            del s["sample_time_us"]
            return s

    legacy = await bench.measure(LegacyHead(), "robot-01", seconds=0.11, poll_period_s=0.05)
    assert legacy["source_rate_available"] is False
    assert legacy["counter_rate_within_tolerance"] is False
    assert legacy["reference_software_integrity_observed"] is False
