"""Consolidated head audio camera contract tests."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import wave
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import httpx
import numpy as np
import pytest
import yaml
from desk_robot.config import RobotConfig
from desk_robot.dock_vision import DockCameraCalibration, detect_apriltag
from desk_robot.spatial_projection import FloorProjectionCalibration
from desk_robot.transport import HeadError, HttpHead
from PIL import Image

# --- Merged from test_aec_fixed_delay_drift_gate.py ---

@pytest.mark.parametrize("ppm", [0, 50, 200, -200])
def test_cli_with_clock_slip(tmp_path, ppm):
    rng = np.random.default_rng(281)
    # Slightly band-limit the broadband stimulus so global correlation still
    # finds a peak even when the delay drifts over the ten-second recording.
    ref = np.convolve(rng.normal(0, 0.15, 160000), np.ones(8) / 8, mode="same")
    pos = np.arange(len(ref))
    mic = np.interp(pos - 1120 - pos * ppm / 1_000_000, pos, ref, left=0, right=0)
    for name, samples in (("speaker.wav", ref), ("mic.wav", mic)):
        with wave.open(str(tmp_path / name), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(np.rint(samples * 32768).astype("<i2").tobytes())
    script = Path(__file__).resolve().parents[1] / "scripts/estimate_aec_delay.py"
    result = subprocess.run(
        [sys.executable, str(script), "--speaker", str(tmp_path / "speaker.wav"),
         "--microphone", str(tmp_path / "mic.wav")],
        capture_output=True, text=True, check=True, timeout=30,
    )
    report = json.loads(result.stdout)
    needs_review = abs(ppm) > 100
    assert report["clock_drift_ppm_estimate"] == pytest.approx(ppm, abs=25)
    assert report["clock_drift_needs_hardware_review"] is needs_review
    assert report["esp_idf_delay_setting_applicable"] is not needs_review
    assert report["esp_idf_delay_setting_ms"] == (None if needs_review else 70)
    assert report["aec_physically_verified"] is False
    assert report["natural_barge_in_verified"] is False


# --- Merged from test_bench_head_audio_error_boundary.py ---

ROOT_1 = Path(__file__).resolve().parents[1]
SPEC_1 = importlib.util.spec_from_file_location(
    "sense_audio_error_boundary", ROOT_1 / "scripts/bench_head_audio.py"
)
bench_1 = importlib.util.module_from_spec(SPEC_1)
SPEC_1.loader.exec_module(bench_1)


@pytest.mark.parametrize("error_type", [HeadError, TimeoutError, ValueError])
@pytest.mark.asyncio
async def test_expected_probe_errors_remain_failed_receipts(error_type):
    class Head:
        async def audio_reference_status(self):
            raise error_type("probe failed")

    report = await bench_1.measure(Head(), "robot-01", seconds=0.1, poll_period_s=0.05)
    assert report["samples"] == 0
    assert report["probe_errors"] >= 1
    assert report["probe_error_details"] == [
        f"{error_type.__name__}: probe failed"
    ] * report["probe_errors"]
    assert report["reference_software_integrity_observed"] is False
    assert report["actual_speaker_playback_verified"] is False


@pytest.mark.parametrize(
    "error_type", [TypeError, AssertionError, RuntimeError, asyncio.CancelledError],
)
@pytest.mark.asyncio
async def test_unexpected_probe_errors_and_cancellation_propagate(error_type):
    class Head:
        async def audio_reference_status(self):
            raise error_type("probe failed")

    with pytest.raises(error_type, match="probe failed"):
        await bench_1.measure(Head(), "robot-01", seconds=0.1, poll_period_s=0.05)


# --- Merged from test_camera_audio_window.py ---

SPEC_2 = importlib.util.spec_from_file_location(
    "camera_window_bench", Path(__file__).resolve().parents[1] / "scripts/bench_head_camera.py"
)
bench_2 = importlib.util.module_from_spec(SPEC_2)
SPEC_2.loader.exec_module(bench_2)


def _counters(count):
    return {
        key: count if key in ("microphone_frames_read", "speaker_frames_accepted") else 0
        for key in bench_2.CONCURRENT_AUDIO_COUNTERS
    }


def test_audio_request_window_brackets_reject_disjoint_or_straddling_samples():
    samples = [
        (0.0, 0.5, _counters(0)),
        (0.5, 1.5, _counters(10)),  # begins before first accepted JPEG
        (2.0, 2.5, _counters(10)),
        (3.0, 3.5, _counters(10)),
        (4.5, 5.5, _counters(20)),  # finishes after last accepted JPEG
        (6.0, 6.5, _counters(30)),
    ]
    count, delta, span = bench_2._audio_progress(samples, window=(1.0, 5.0))
    assert count == 2
    assert span == 1000
    assert delta == _counters(0)
    assert bench_2._audio_progress(samples, window=(None, 5.0)) == (0, None, None)
    assert bench_2._audio_progress(samples, window=(1.0, 2.0)) == (0, None, None)
    assert bench_2._audio_progress(samples, window=(1.0, 3.0)) == (1, None, None)
    samples[3] = (3.0, 3.5, _counters(15))
    assert bench_2._audio_progress(samples, window=(1.0, 5.0)) == (2, _counters(5), 1000)


def test_audio_request_window_includes_exact_boundaries_and_rejects_reversed_intervals():
    samples = [
        (1.0, 1.25, _counters(10)),
        (2.0, 2.0, _counters(12)),  # equal clock ticks are valid
        (3.5, 3.0, _counters(15)),  # reversed request clock is not
        (4.75, 5.0, _counters(20)),
    ]
    assert bench_2._audio_progress(samples, window=(1.0, 5.0)) == (3, _counters(10), 3750)


def test_audio_request_window_requires_two_distinct_camera_receipt_times():
    samples = [(2.0, 2.0, _counters(10)), (2.0, 2.0, _counters(20))]
    for first, last in ((None, None), (None, 2.0), (2.0, None), (2.0, 2.0), (3.0, 1.0)):
        assert bench_2._audio_progress(samples, window=(first, last)) == (0, None, None)


@pytest.mark.parametrize("mic, speaker", [
    ((2,), (2,)), ((4,), (4,)), ((6,), (6,)),  # One brief early, middle or late pulse.
    ((2, 4, 6), (2, 4, 6)), ((2,), (6,)),     # Distributed or disjoint progress.
    ((), ()), ((3,), ()), ((), (4,)),
])
def test_camera_window_reports_aggregate_progress_not_continuous_activity(mic, speaker):
    run = bench_2._BenchRun(None, "robot-01", 8, 1, 0.2, stream=True, score_motion=False)
    run.camera_window_first, run.camera_window_last = 1, 6.5
    run.seen_camera_identities.add((7, 1, 1))
    run.camera_sizes.append(100)
    run.status_times.append(0.01)
    for tick in range(8):
        sample = {
            **_counters(0), "boot": 7,
            "microphone_frames_read": sum(step <= tick for step in mic),
            "speaker_frames_accepted": sum(step <= tick for step in speaker),
        }
        run.concurrent_audio_samples.append((tick, tick + 0.5, sample))

    report = run.report(8, None, None)
    assert report["concurrent_audio_mac_span_ms"] == 7000
    assert report["camera_window_audio_samples"] == 6
    assert report["camera_window_audio_mac_span_ms"] == 5000
    delta = report["camera_window_audio_counter_delta"]
    assert delta["microphone_frames_read"] == len(mic)
    assert delta["speaker_frames_accepted"] == len(speaker)
    assert bench_2.bench_passed(report, require_audio=True) is bool(mic and speaker)
    assert bench_2.bench_passed(report, require_audio=False)


async def test_pre_camera_codec_activity_cannot_pass_combined_bench():
    class Head:
        def __init__(self):
            self._last_camera = None
            self.audio_reads = 0
            self.advanced = asyncio.Event()

        async def audio_reference_status(self):
            self.audio_reads += 1
            if self.audio_reads >= 2:
                self.advanced.set()
            return {
                **_counters(min(self.audio_reads, 2) * 160),
                "robot_id": "robot-01", "boot": 7,
                "microphone_privacy_epoch": 1,
                "microphone_privacy_muted": False,
                "reference_integrity_failed": False,
                "speaker_playback_verified": False,
                "aec_physically_qualified": False,
            }

        async def stream_frames(self):
            await self.advanced.wait()
            await asyncio.sleep(.04)
            for seq in range(40):
                self._last_camera = (7, seq + 1, (seq + 1) * 25_000)
                yield b"\xff\xd8frame\xff\xd9", time.monotonic()
                await asyncio.sleep(.025)

        async def status(self):
            return {"robot_id": "robot-01"}

    report = await bench_2.measure(Head(), "robot-01", seconds=.6, status_period_s=.05, stream=True)
    assert report["camera_error_count"] == 0
    assert report["concurrent_audio_errors"] == []
    assert report["concurrent_audio_counter_delta"]["speaker_frames_accepted"] > 0
    assert report["camera_window_audio_samples"] >= 2
    assert report["camera_window_audio_counter_delta"] == _counters(0)
    assert not report["concurrent_audio_driver_activity_observed"]
    assert not bench_2.bench_passed(report, require_audio=True)


# --- Merged from test_camera_intrinsics.py ---

@pytest.mark.parametrize("count", [4, 5, 8, 12, 14])
def test_opencv_parameters_preserve_intrinsics_and_distortion_order(count):
    coefficients = tuple(i / 1000 for i in range(count))
    lens = DockCameraCalibration(410, 380, 301, 217, 60, 12, coefficients)
    assert lens.opencv_parameters() == (
        ((410, 0, 301), (0, 380, 217), (0, 0, 1)), coefficients,
    )
    assert replace(lens, distortion_coeffs=None).opencv_parameters()[1] == (0.0,) * 5


def test_shared_lens_preserves_dock_pose_and_off_axis_floor_projection(monkeypatch):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    if not hasattr(cv2, "aruco") or not hasattr(cv2.aruco, "ArucoDetector"):
        pytest.skip("OpenCV AprilTag detector unavailable")
    coefficients = (0.10, -0.03, 0.002, -0.004, 0.01)
    lens = DockCameraCalibration(
        410, 380, 301, 217, 60, 12, coefficients, 640, 480, "OV5640", 0, 0,
    )
    # Independent reference matrix: do not generate expected observations
    # with the helper being tested, or a swapped focal axis could pass.
    k = np.array([[410., 0., 301.], [0., 380., 217.], [0., 0., 1.]])
    d = np.array(coefficients)
    square = np.array([[-30., 30., 0.], [30., 30., 0.],
                       [30., -30., 0.], [-30., -30., 0.]])
    corners, _ = cv2.projectPoints(
        square, np.array([3.05, 0.12, 0.05]), np.array([40., 20., 300.]), k, d,
    )

    class Detector:
        def detectMarkers(self, frame):
            return [corners.reshape(1, 4, 2)], np.array([[12]]), []

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", lambda dictionary: Detector())
    jpeg = BytesIO()
    Image.new("L", (640, 480), 128).save(jpeg, format="JPEG")
    calls = []
    original = DockCameraCalibration.opencv_parameters

    def tracked(calibration):
        calls.append(calibration)
        return original(calibration)

    monkeypatch.setattr(DockCameraCalibration, "opencv_parameters", tracked)
    pose = detect_apriltag(jpeg.getvalue(), lens, captured_at=1.0)
    assert pose is not None
    assert (pose.x_mm, pose.y_mm, pose.z_mm) == pytest.approx((40, 20, 300), abs=0.01)

    floor = FloorProjectionCalibration(
        lens, "shared-lens", 100, 0, 30, (0, 0, 640, 480),
        (-1000, 1000), (-1000, 1000), 10, measured=True,
    )
    pixel, _ = cv2.projectPoints(
        np.array([[0.45, 0.25, 1.0]]), np.zeros(3), np.zeros(3), k, d,
    )
    u, v = pixel[0, 0]
    point = floor.project(float(u), float(v), image_width=640, image_height=480,
                          camera_sensor_pid="OV5640")
    assert (point.x_mm, point.y_mm) == pytest.approx((103.4220286821, -62.8047468673), abs=0.01)
    assert calls == [lens, lens]


# --- Merged from test_optical_fifo_config.py ---

@pytest.mark.parametrize("flag, expected", [(None, 0), ("0", 0), ("1", 1),
                                             ("2", None), ("-1", None),
                                             ("typo", None)])
def test_optical_fifo_config(tmp_path, flag, expected):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        pytest.skip("C++ compiler unavailable")
    header = Path(__file__).resolve().parents[1] / "firmware/body/lib/PulsePad"
    source = tmp_path / "probe.cpp"
    source.write_text(
        '#include "OpticalRaw.h"\n'
        'int main() {\n'
        '  const std::uint8_t fifo[] = {0, 0, 7, 0, 0, 19};\n'
        '  auto c = desk_robot::decode_optical_channels(fifo, desk_robot::kOpticalFifoIrFirst);\n'
        f'  return c.red == {19 if expected else 7} && '
        f'c.ir == {7 if expected else 19} ? 0 : 1;\n'
        '}\n'
    )
    exe = tmp_path / "probe"
    cmd = [compiler, "-std=c++11", "-Wall", "-Wextra", "-Werror", "-I", str(header)]
    if flag is not None:
        cmd.append(f"-DDESK_ROBOT_MAX30102_FIFO_IR_FIRST={flag}")
    result = subprocess.run(cmd + [str(source), "-o", str(exe)], capture_output=True,
                            text=True, timeout=30)
    if expected is None:
        assert result.returncode != 0
    else:
        assert result.returncode == 0, result.stderr
        subprocess.run([str(exe)], check=True, timeout=10)


# --- Merged from test_sense_audio_diagnostics.py ---

def _head(client):
    return HttpHead(
        RobotConfig(
            id="robot-01", name="Sense pet", token_env="SENSE_DIAG_TEST_TOKEN",
            head_url="http://sense.local",
        ),
        client,
    )


@pytest.mark.asyncio
async def test_actual_sense_reference_counters_are_authenticated_and_bounded(
    monkeypatch,
):
    monkeypatch.setenv("SENSE_DIAG_TEST_TOKEN", "s" * 32)
    calls = []

    def reply(request):
        calls.append((request.method, request.url.path, request.headers.get("authorization")))
        return httpx.Response(200, json={
            "robot_id": "robot-01",
            "boot": 41,
            "reference_underflow_reads": 11,
            "reference_overwrite_reads": 2,
            "discarded_stale_writes": 3,
            "short_output_writes": 0,
            "microphone_frames_read": 110,
            "speaker_frames_accepted": 80,
            "reference_integrity_failed": True,
            "microphone_privacy_muted": False,
            "microphone_privacy_epoch": 0,
            "aec_delay_config_ms": 90,
            "speaker_playback_verified": False,
            "aec_physically_qualified": False,
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        observed = await _head(client).audio_reference_status()
    assert observed["reference_underflow_reads"] == 11
    assert observed["reference_integrity_failed"] is True
    assert observed["microphone_privacy_muted"] is False
    assert observed["microphone_frames_read"] == 110
    assert observed["aec_delay_config_ms"] == 90
    assert calls == [("GET", "/api/audio.reference", "Bearer " + "s" * 32)]


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [
    {"robot_id": "robot-02"},
    {"boot": True},
    {"boot": -1},
    {"short_output_writes": True},
    {"reference_underflow_reads": -1},
    {"reference_underflow_reads": True},
    {"reference_overwrite_reads": 0x1_0000_0000},
    {"discarded_stale_writes": "3"},
    {"microphone_frames_read": -1},
    {"speaker_frames_accepted": 0x1_0000_0000},
    {"reference_integrity_failed": 0},
    {"microphone_privacy_muted": "no"},
    {"microphone_privacy_epoch": -1},
    {"aec_delay_config_ms": None},
    {"aec_delay_config_ms": True},
    {"aec_delay_config_ms": "0"},
    {"aec_delay_config_ms": -1},
    {"aec_delay_config_ms": 251},
    {"rx_queue_overflows": -1},
    {"rx_queue_overflows": True},
    {"rx_queue_overflow_bytes": 0x1_0000_0000},
    {"rx_queue_overflows": 1, "reference_integrity_failed": False},
    {"speaker_playback_verified": True},
    {"aec_physically_qualified": True},
])
async def test_no_foreign_or_fabricated_reference_evidence(monkeypatch, changed):
    monkeypatch.setenv("SENSE_DIAG_TEST_TOKEN", "s" * 32)
    receipt = {
        "robot_id": "robot-01",
        "boot": 41,
        "reference_underflow_reads": 0,
        "reference_overwrite_reads": 0,
        "discarded_stale_writes": 0,
        "short_output_writes": 0,
        "microphone_frames_read": 0,
        "speaker_frames_accepted": 0,
        "reference_integrity_failed": False,
        "microphone_privacy_muted": False,
        "microphone_privacy_epoch": 0,
        "aec_delay_config_ms": 90,
        "speaker_playback_verified": False,
        "aec_physically_qualified": False,
    }
    receipt.update(changed)
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json=receipt)
    )) as client:
        with pytest.raises(HeadError, match="Untrusted Sense AEC"):
            await _head(client).audio_reference_status()


# --- Merged from test_sense_audio_transport.py ---

def receipt() -> dict:
    return {
        "robot_id": "robot-01",
        "boot": 19,
        "reference_underflow_reads": 0,
        "reference_overwrite_reads": 0,
        "discarded_stale_writes": 0,
        "short_output_writes": 0,
        "microphone_frames_read": 32000,
        "speaker_frames_accepted": 64000,
        "microphone_privacy_muted": False,
        "microphone_privacy_epoch": 0,
        "aec_delay_config_ms": 90,
        "reference_integrity_failed": False,
        "speaker_playback_verified": False,
        "aec_physically_qualified": False,
    }


async def query(payload: dict, monkeypatch):
    monkeypatch.setenv("SENSE_AUDIO_TEST_TOKEN", "x" * 32)

    def respond(request):
        assert request.url.path == "/api/audio.reference"
        assert request.headers["authorization"] == "Bearer " + "x" * 32
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        head = HttpHead(RobotConfig(
            id="robot-01", name="Pip", head_url="http://head.example",
            token_env="SENSE_AUDIO_TEST_TOKEN",
        ), client)
        return await head.audio_reference_status()


async def test_real_sense_audio_status_is_read_only_and_not_playback_ack(monkeypatch):
    data = await query(receipt(), monkeypatch)
    assert data["microphone_frames_read"] == 32000
    assert data["speaker_frames_accepted"] == 64000
    assert data["microphone_privacy_muted"] is False
    assert data["microphone_privacy_epoch"] == 0
    assert data["aec_delay_config_ms"] == 90
    assert data["speaker_playback_verified"] is False
    assert data["aec_physically_qualified"] is False


@pytest.mark.parametrize("change", [
    {"robot_id": "robot-02"},
    {"boot": None},
    {"boot": True},
    {"boot": -1},
    {"boot": 0x100000000},
    {"microphone_frames_read": None},
    {"microphone_frames_read": False},
    {"microphone_frames_read": -1},
    {"microphone_frames_read": 0x100000000},
    {"speaker_frames_accepted": 0.5},
    {"short_output_writes": "0"},
    {"short_output_writes": True},
    {"microphone_privacy_muted": 1},
    {"microphone_privacy_muted": None},
    {"microphone_privacy_epoch": True},
    {"microphone_privacy_epoch": -1},
    {"microphone_privacy_epoch": 0x100000000},
    {"aec_delay_config_ms": None},
    {"aec_delay_config_ms": True},
    {"aec_delay_config_ms": 251},
    {"speaker_playback_verified": True},
    {"aec_physically_qualified": True},
    {"reference_integrity_failed": "false"},
])
async def test_sense_audio_status_rejects_bad_identity_or_provenance(
    monkeypatch, change,
):
    data = receipt()
    data.update(change)
    with pytest.raises(HeadError, match="Untrusted Sense AEC"):
        await query(data, monkeypatch)


# --- Merged from test_sense_board_audio_contract.py ---

CONFIG = Path(__file__).resolve().parents[1] / "firmware/head/sense/config.h"


@pytest.fixture
def compile_board(tmp_path):
    compiler = shutil.which("c++")
    if compiler is None:
        pytest.skip("C++17 compiler unavailable")
    driver = tmp_path / "driver"
    driver.mkdir()
    pins = "\n".join(f"#define GPIO_NUM_{i} {i}" for i in range(49))
    (driver / "gpio.h").write_text(pins + "\n#define GPIO_NUM_NC -1\n")
    (driver / "i2c_types.h").write_text("#define I2C_NUM_0 0\n#define I2C_NUM_1 1\n")
    (tmp_path / "sdkconfig.h").write_text(
        "#define CONFIG_SCCB_HARDWARE_I2C_PORT0 1\n"
        "#define CONFIG_SCCB_HARDWARE_I2C_DRIVER_NEW 1\n"
    )
    source = tmp_path / "board.cc"
    source.write_text('#include "config.h"\nint main() { return 0; }\n')

    def compile_header(header: str) -> subprocess.CompletedProcess[str]:
        (tmp_path / "config.h").write_text(header)
        return subprocess.run(
            [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-fsyntax-only",
             "-I", str(tmp_path), str(source)],
            capture_output=True, text=True, timeout=30, check=False,
        )

    return compile_header


def test_selected_audio_board_compiles(compile_board):
    result = compile_board(CONFIG.read_text())
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("original", "replacement", "diagnostic"),
    [
        ("AUDIO_OUTPUT_SAMPLE_RATE 32000", "AUDIO_OUTPUT_SAMPLE_RATE 24000", "32/16 kHz"),
        ("AUDIO_INPUT_SAMPLE_RATE 16000", "AUDIO_INPUT_SAMPLE_RATE 8000", "32/16 kHz"),
        (
            "AUDIO_AMP_SD_MODE_GPIO GPIO_NUM_NC",
            "AUDIO_AMP_SD_MODE_GPIO GPIO_NUM_9",
            "no qualified MCU shutdown connection",
        ),
        (
            "AUDIO_I2S_SPK_GPIO_LRCK GPIO_NUM_7\n#define AUDIO_I2S_SPK_GPIO_DOUT GPIO_NUM_8",
            "AUDIO_I2S_SPK_GPIO_LRCK GPIO_NUM_8\n#define AUDIO_I2S_SPK_GPIO_DOUT GPIO_NUM_7",
            "GPIO4/7/8",
        ),
        (
            "AUDIO_PDM_MIC_GPIO_SCK GPIO_NUM_42\n#define AUDIO_PDM_MIC_GPIO_DIN GPIO_NUM_41",
            "AUDIO_PDM_MIC_GPIO_SCK GPIO_NUM_41\n#define AUDIO_PDM_MIC_GPIO_DIN GPIO_NUM_42",
            "GPIO42/41",
        ),
    ],
)
def test_audio_board_rejects_clock_or_pin_drift(compile_board, original, replacement, diagnostic):
    header = CONFIG.read_text()
    assert header.count(original) == 1
    result = compile_board(header.replace(original, replacement))
    assert result.returncode != 0
    assert diagnostic in result.stderr


# --- Merged from test_sense_face_register.py ---

ROOT_2 = Path(__file__).resolve().parents[2]


def test_face_source_register_matches_selected_hsm_and_lvgl_consumer():
    source = (ROOT_2 / "docs/source-map.md").read_text()
    decisions = (ROOT_2 / "docs/decision-log.md").read_text()
    board = (ROOT_2 / "code/firmware/head/sense/desk_robot_sense.cc").read_text()
    renderer = (ROOT_2 / "code/firmware/head/overlay/face_eye_display.hpp").read_text()
    animator = (ROOT_2 / "code/firmware/head/overlay/face_eye_animator.hpp").read_text()
    upstream = (ROOT_2 / "code/firmware/head/overlay/stackchan_behavior.hpp").read_text()

    row = next(line for line in source.splitlines() if line.startswith("| `F023` |"))
    assert "SOURCE IMPLEMENTED; A1 PHYSICAL HOLD" in row
    assert "face_eye_animator.hpp" in row
    assert "face_eye_display.hpp" in row
    assert "Action.motion" in row
    assert "GPLv3 RoboEyes was not copied" in row
    assert "five-minute Mac-offline" in row
    assert "| `G001` |" in source
    assert "MIT behavior HSM is vendored" in source
    assert "MIT License" in upstream
    assert "const Action action = board->face_behavior_.update(obs);" in board
    assert "board->eye_animator_.Step(" in board
    assert "now_ms, board->local_eye_display_->IdleMotionLocked(action.motion)," in board
    assert "board->local_eye_display_->ShowEyes(eyes);" in board
    assert "desk_robot::FaceEyeAnimator eye_animator_" in board
    assert "case Motion::kLookLeft:" in animator
    assert "blink_active_" in animator
    assert "OledDisplay::SetupUI();" in renderer
    assert "DisplayLockGuard lock(this);" in renderer
    assert "void ShowEyes(const EyeFrame& frame)" in renderer
    assert "D07 **head face engine and license**" in decisions
    assert "A1 physical HOLD remains" in decisions


def test_face_decision_preserves_hardware_gate_and_no_gpl_claim():
    source = (ROOT_2 / "docs/source-map.md").read_text()
    decisions = (ROOT_2 / "docs/decision-log.md").read_text()
    assert "not yet imported. Map head poses" not in source
    assert "renderer/license/0.96in-fit decision" not in source
    assert "final face selection open" not in decisions
    assert "GPLv3 RoboEyes remains reference only" in decisions
    assert "actual 128×64 overlay alignment" in decisions
    assert "20-expression coverage" in decisions
    assert "no unexpected motor action" in decisions


def test_stackchan_retains_complete_pinned_mit_notice():
    """A license label alone cannot satisfy the pinned upstream MIT notice."""
    source = (ROOT_2 / "code/firmware/head/overlay/stackchan_behavior.hpp").read_text(
        encoding="utf-8"
    )
    notice = source.partition("/*\n")[2].partition("\n*/")[0]
    # LICENSE at Stackchan-agent commit bfb98fb8bdb4f8ecc4b7c1c4f9bc90ee5227e613.
    assert hashlib.sha256(notice.strip().encode("utf-8")).hexdigest() == (
        "9daf65f5fd4fa2ed3b8d9c608e61cd3ce5113fb34fe198ab35d8ab0eb7c67e5a"
    )


# --- Merged from test_speaker_source_owner.py ---

ROOT_3 = Path(__file__).resolve().parents[2]


def test_speaker_source_register_tracks_real_sense_i2s_and_fit_owners():
    register = json.loads(
        (ROOT_3 / "docs/hardware/full-63-role-source-ownership.json").read_text()
    )
    speaker = register["pet_roles"]["speaker"]
    assert speaker["source"] == "docs/cad/remixes/speaker_rect_fit_gauge.scad"
    assert speaker["source_state"] == "speaker_fit_reference_only"
    assert (ROOT_3 / speaker["source"]).is_file()
    assert (ROOT_3 / speaker["host_test"]).is_file()

    secondary = speaker["secondary_implementation"]
    assert secondary["purpose"] == (
        "Sense digital I2S speaker output and resampling source"
    )
    assert secondary["source"] == (
        "code/firmware/head/sense/sense_reference_codec.cc"
    )
    assert secondary["host_test"] == "code/firmware/head/tests/test_sense.py"
    assert secondary["physical_qualification_guide"] == (
        "docs/guides/audio-barge-in.md"
    )
    assert secondary["physical_qualification_completed"] is False

    codec = (ROOT_3 / secondary["source"]).read_text()
    tests = (ROOT_3 / secondary["host_test"]).read_text()
    assert "NoAudioCodecSimplexPdm" in codec
    assert "kSpeakerRate" in codec
    assert "sense_reference_codec.cc" in tests
    assert (ROOT_3 / secondary["physical_qualification_guide"]).is_file()
    assert "acoustic" in speaker["remaining_qualification"]


# --- Merged from test_xiaozhi_build_asset_regressions.py ---

UPSTREAM = Path(__file__).resolve().parents[1] / "upstream/xiaozhi-esp32"
PIN = "c435f99a88066029ec2dbd2d758c8cc9d051565b"


@pytest.fixture(scope="module")
def upstream() -> Path:
    if not (UPSTREAM / ".git").exists():
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("CI must restore the pinned Xiaozhi firmware fixture")
        pytest.skip("Restore the pinned Xiaozhi firmware fixture to run these suites")
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=UPSTREAM, text=True, timeout=10
    ).strip()
    assert head == PIN, f"Expected Xiaozhi {PIN}, found {head}"
    return UPSTREAM


@pytest.mark.parametrize(
    ("suite", "timeout"),
    [
        ("test_spiffs_assets.py", 120),
        ("test_build_default_assets.py", 120),
        ("test_build.py", 1200),
        ("test_ci_selection.py", 300),
    ],
)
def test_pinned_xiaozhi_build_asset_suite(upstream: Path, suite: str, timeout: int) -> None:
    if suite == "test_spiffs_assets.py":
        missing = [name for name in ("numpy", "PIL", "packaging")
                   if importlib.util.find_spec(name) is None]
        assert not missing, f"SPIFFS suite dependencies unavailable: {missing}"
    script = upstream / "scripts/tests" / suite
    assert script.is_file(), f"Missing pinned upstream regression suite: {script}"
    result = subprocess.run(
        [sys.executable, "-B", str(script), "-q"],
        cwd=upstream,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert re.search(r"Ran [1-9][0-9]* tests?\b", result.stderr), output
    assert "skipped=" not in result.stderr, output


# --- Merged from test_xiaozhi_endpointing.py ---

ROOT_4 = Path(__file__).resolve().parents[1]


def test_local_and_streaming_endpointing_allow_breathing_pauses():
    spec = importlib.util.spec_from_file_location(
        "desk_endpoint_configure", ROOT_4 / "laptop/server/configure.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    local = yaml.safe_load((ROOT_4 / "config/xiaozhi.local.example.yaml").read_text())
    streaming = module.enable_streaming_voice(local, {
        "DASHSCOPE_API_KEY": "test",
        "VOLCENGINE_TTS_APPID": "test",
        "VOLCENGINE_TTS_ACCESS_TOKEN": "test",
        "VOLCENGINE_TTS_SPEAKER": "test",
    })
    vad = local["VAD"]["SileroVAD"]
    asr = streaming["ASR"]["AliyunBLStreamASR"]
    assert local["selected_module"]["VAD"] == "SileroVAD"
    assert vad["min_silence_duration_ms"] == 800
    assert asr["max_sentence_silence"] == 800
    assert asr["semantic_punctuation_enabled"] is False
    assert asr["multi_threshold_mode_enabled"] is False
    assert streaming["VAD"] == local["VAD"]
    # Do not trade slower interruption for a longer end-of-turn silence.
    assert (vad["threshold"], vad["threshold_low"]) == (0.5, 0.3)
