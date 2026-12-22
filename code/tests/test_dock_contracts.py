"""Consolidated dock contract tests."""

from __future__ import annotations

import ast
import asyncio
import hashlib
import importlib.util
import logging
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from desk_robot import controller, operations
from desk_robot.command_framing import MAX_DRIVE_DURATION_MS, expected_ack
from desk_robot.config import load_settings
from desk_robot.controller import Coordinator, Job, OperationError
from desk_robot.conversation import Conversation
from desk_robot.dock_ir import dock_beacon_code, validate_ir
from desk_robot.dock_process import DetectorPool, DockDetectorBusy
from desk_robot.dock_vision import DockCameraCalibration, DockPose, detect_apriltag
from desk_robot.memory import MemoryStore
from desk_robot.pet import PetController
from desk_robot.simulator import (
    SimulatedChat,
    SimulatedHead,
    SimulatedScene,
    SimulatedSpeaker,
    SimulationVision,
)

# --- Merged from test_auto_dock_calibration_errors.py ---

@pytest.fixture
def coordinator(tmp_path):
    robot = SimpleNamespace(
        autonomous_low_battery_dock_enabled=True,
        motion_enabled=True,
        dock_motion_qualified=True,
        dock_turn_sign=1,
        dock_forward_sign=1,
        dock_beacon_id=1,
        dock_calibration=tmp_path / "private-calibration.json",
    )
    return SimpleNamespace(
        robot=Mock(return_value=robot),
        settings=SimpleNamespace(
            camera_consent_generation=1, mode="hardware", voice_vision_tools_enabled=True,
        ),
        dock_inhibited=Mock(return_value=False),
        tasks={},
        voice_blocks_motion=Mock(return_value=None),
        permits={},
        operator_arm=AsyncMock(),
        dock=Mock(),
    )


@pytest.mark.parametrize("error_type", [FileNotFoundError, PermissionError, ValueError])
async def test_expected_calibration_failure_is_logged_and_blocks_motion(
    coordinator, monkeypatch, caplog, error_type,
):
    loader = Mock(side_effect=error_type("private-calibration-content"))
    monkeypatch.setattr(controller, "load_real_dock_calibration", loader)
    with caplog.at_level(logging.WARNING, logger=controller.__name__):
        result = await controller.Coordinator.request_autonomous_low_battery_dock(
            coordinator, "robot-01",
        )
    assert result is None
    loader.assert_called_once_with(
        coordinator.robot.return_value.dock_calibration, robot_id="robot-01",
    )
    assert f"Autonomous dock calibration rejected for robot-01: {error_type.__name__}" in (
        caplog.messages
    )
    assert "private-calibration-content" not in caplog.text
    coordinator.operator_arm.assert_not_awaited()
    coordinator.dock.assert_not_called()
    assert coordinator.permits == {}


@pytest.mark.parametrize("error_type", [RuntimeError, TypeError, asyncio.CancelledError,
                                       KeyboardInterrupt])
async def test_unexpected_calibration_failure_propagates_without_motion(
    coordinator, monkeypatch, error_type,
):
    failure = error_type("injected failure")
    monkeypatch.setattr(controller, "load_real_dock_calibration", Mock(side_effect=failure))
    with pytest.raises(error_type) as caught:
        await controller.Coordinator.request_autonomous_low_battery_dock(
            coordinator, "robot-01",
        )
    assert caught.value is failure
    coordinator.operator_arm.assert_not_awaited()
    coordinator.dock.assert_not_called()
    assert coordinator.permits == {}


# --- Merged from test_dock_assignment_exclusivity.py ---

def _scene(*markers):
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
    canvas = np.full((480, 640), 255, dtype=np.uint8)
    for marker_id, x, size in markers:
        y = 240 - size // 2
        canvas[y:y + size, x:x + size] = cv2.aruco.generateImageMarker(
            dictionary, marker_id, size,
        )
    ok, jpeg = cv2.imencode(".jpg", canvas)
    assert ok
    # A passing test must actually contain every requested optical identity.
    detector = cv2.aruco.ArucoDetector(dictionary)
    _, ids, _ = detector.detectMarkers(cv2.imdecode(jpeg, cv2.IMREAD_GRAYSCALE))
    assert ids is not None
    assert sorted(ids.ravel().tolist()) == sorted(marker[0] for marker in markers)
    return jpeg.tobytes()


@pytest.mark.parametrize(("assigned", "peer"), [(12, 13), (13, 12)])
def test_peer_dock_nearer_than_assigned_dock_never_wins(assigned, peer):
    camera = DockCameraCalibration(410, 410, 320, 240, 60, assigned)
    own = (assigned, 150, 80)
    foreign = (peer, 360, 160)
    own_only = detect_apriltag(_scene(own), camera, captured_at=1.0)
    peer_only = detect_apriltag(
        _scene(foreign), replace(camera, marker_id=peer), captured_at=1.0,
    )
    assert own_only is not None and peer_only is not None
    assert peer_only.z_mm < own_only.z_mm
    assert detect_apriltag(_scene(foreign), camera, captured_at=1.0) is None
    mixed = detect_apriltag(_scene(own, foreign), camera, captured_at=1.0)
    assert mixed is not None
    assert mixed.z_mm == pytest.approx(own_only.z_mm, abs=2)
    assert mixed.x_mm == pytest.approx(own_only.x_mm, abs=2)


def test_duplicate_assigned_marker_is_ambiguous_even_with_peer_present():
    camera = DockCameraCalibration(410, 410, 320, 240, 60, 12)
    jpeg = _scene((12, 70, 80), (12, 240, 80), (13, 400, 120))
    assert detect_apriltag(jpeg, camera, captured_at=1.0) is None


# --- Merged from test_dock_attempt_epoch.py ---

STAGES = ("health", "snapshot", "identity", "detector", "ir", "health_after_ir", "verify")


@pytest.mark.parametrize("stage", STAGES)
async def test_retired_dock_stops_at_next_await(settings, monkeypatch, stage):
    settings.mode = "hardware"
    settings.robots[0].dock_beacon_id = 1
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def checkpoint(name):
        calls.append(name)
        if name == stage:
            entered.set()
            await release.wait()

    class Head:
        async def snapshot_for_dock(self):
            await checkpoint("snapshot")
            return b"jpeg", time.monotonic(), (1, 1, 1), 1

        snapshot = snapshot_for_dock

        async def camera_identity(self, receipt):
            await checkpoint("identity")
            return "OV5640"

        async def ir_status(self):
            await checkpoint("ir")
            return {
                "robot_id": "robot-01",
                "left_valid": True, "right_valid": True, "match": True,
                "left_seq": 8, "right_seq": 9,
                "left_age_ms": 0, "right_age_ms": 0,
                "code": dock_beacon_code(1),
                "left_code": dock_beacon_code(1),
                "right_code": dock_beacon_code(1),
                "motor_authorized": False, "charging_authorized": False,
                "physical_qualified": False,
            }

        async def dock_receipt_current(self, receipt):
            await checkpoint("verify")

        async def command(self, command):
            pytest.fail(f"Retired attempt sent {command}")

    async def health(*args, **kwargs):
        await checkpoint("health_after_ir" if "ir" in calls else "health")
        return {"ranges": {"mm": [50, 50, 50, 50, 600]}}

    async def detect(jpeg, camera, *, captured_at):
        await checkpoint("detector")
        return DockPose(0, 0, 500, 0.5, captured_at)

    coordinator = Coordinator(settings, {"robot-01": Head()}, SimulationVision())
    monkeypatch.setattr(coordinator, "_assert_armed_health", health)
    monkeypatch.setattr(controller, "detect_bounded", detect)
    robot_id = "robot-01"
    job = Job("first-attempt", robot_id, "dock_approach",
              _motion_epoch=coordinator._permit_epoch[robot_id])
    coordinator._fleet_motion_owner = job.id
    camera = DockCameraCalibration(
        410, 410, 320, 240, 60, 1, camera_sensor_pid="OV5640",
        mount_lateral_offset_mm=0, mount_yaw_deg=0, mount_forward_offset_mm=0,
    )
    task = asyncio.create_task(coordinator._dock_approach(job, camera, 200, 1, 1))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        # Model the common ownership revocation used by STOP and job teardown.
        # Deliberately let the old adapter reply instead of cancelling its task.
        coordinator._retire_permit(robot_id)
        coordinator._fleet_motion_owner = "second-attempt"
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        assert calls == list(STAGES[:STAGES.index(stage) + 1])
        assert coordinator._fleet_motion_owner == "second-attempt"
        assert job.result is None
        if stage in ("health", "snapshot", "identity", "detector"):
            assert not job.events
    finally:
        release.set()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


# --- Merged from test_dock_cad_assignment_contract.py ---

ROOT_1 = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "dock_seat_assignment_screen", ROOT_1 / "code/scripts/screen_dock_seat_mechanics.py"
)
assert SPEC is not None and SPEC.loader is not None
SCREEN = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SCREEN)


@pytest.mark.parametrize(
    ("name", "override"),
    [
        ("entry_flare_each_mm", "  entry_flare_each_mm = 1;"),
        ("entry_flare_run_mm", "\tentry_flare_run_mm = 20;"),
        ("side_clearance_each_mm", "side_clearance_each_mm = 1+1;"),
    ],
)
def test_duplicate_dock_datum_rejected(tmp_path, name, override):
    source = tmp_path / "duplicate.scad"
    source.write_text(SCREEN.CAD.read_text() + "\n" + override + "\n")
    with pytest.raises(ValueError, match=f"Missing or ambiguous dock CAD datum: {name}"):
        SCREEN.dock_constants(source)


def test_indented_unique_dock_datum_accepted(tmp_path):
    source = tmp_path / "indented.scad"
    original = SCREEN.CAD.read_text()
    source.write_text(original.replace("\nentry_flare_each_mm =", "\n  entry_flare_each_mm ="))
    expected = SCREEN.dock_constants()
    actual = SCREEN.dock_constants(source)
    assert actual.pop("source_sha256") != expected.pop("source_sha256")
    assert actual == expected


# --- Merged from test_dock_dispatch_capture.py ---

def test_dock_dispatch_checks_keep_attempt_evidence(monkeypatch):
    checked = []
    expired = set()

    def unpack(observation, *, require_full_provenance=False):
        checked.append(("camera", observation))
        if observation in expired:
            raise ValueError("expired")

    def validate(
        reading, robot_id, *, expected_dock_id, elapsed_ms,
        require_receiver_codes=False,
    ):
        checked.append(("ir", reading, robot_id, expected_dock_id, elapsed_ms))

    monkeypatch.setattr(controller, "unpack_dock_frame", unpack)
    monkeypatch.setattr(controller, "validate_motion_ir", validate)
    monkeypatch.setattr(controller, "time", SimpleNamespace(monotonic=lambda: 10.0))
    coordinator = SimpleNamespace(
        settings=SimpleNamespace(mode="simulation"),
        _require_camera_motion_grant=lambda grant: checked.append(("grant", grant)),
        dock_inhibited=lambda robot_id: False,
    )
    coordinator._ir_elapsed_ms = lambda pair: Coordinator._ir_elapsed_ms(coordinator, pair)
    head = SimpleNamespace(
        dock_receipt_current_now=lambda observation: checked.append(("boot", observation)),
    )
    job = Job("job", "pet", "dock")
    checks = []
    for index in (1, 2):
        checks.append(Coordinator._dock_dispatch_checks(
            coordinator, job, head, camera_grant=index, expected_dock=7,
            observation=index, reading=index, ir_request_at=(10.0 - index / 8, None),
        ))

    checks[0][1]()
    assert checked == [
        ("grant", 1), ("camera", 1), ("ir", 1, "pet", 7, 125.0), ("boot", 1),
    ]
    checked.clear()
    expired.add(1)
    with pytest.raises(controller._DockCameraQueueExpired, match="expired"):
        checks[0][1]()
    assert checked == [("grant", 1), ("camera", 1)]
    checked.clear()
    checks[1][1]()
    assert checked == [
        ("grant", 2), ("camera", 2), ("ir", 2, "pet", 7, 250.0), ("boot", 2),
    ]


# --- Merged from test_dock_evidence_import_boundary.py ---

def test_dock_evidence_uses_shared_operations_without_controller():
    path = Path(__file__).resolve().parents[1] / "laptop/src/desk_robot/dock_evidence.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.level == 1
        and node.module == "operations"
        and any(alias.name == "bounded_head_reply" for alias in node.names)
        for node in tree.body
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert not (
                node.module in {"controller", "desk_robot.controller"}
                or node.module in {None, "desk_robot"}
                and any(alias.name == "controller" for alias in node.names)
            )
        elif isinstance(node, ast.Import):
            assert all(alias.name != "desk_robot.controller" for alias in node.names)


# --- Merged from test_dock_fleet_dispatch.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["valid", "peer_owner", "retired_epoch", "deadline"])
async def test_dock_pulse_rechecks_fleet_authority_at_dispatch(monkeypatch, boundary):
    entered, release = asyncio.Event(), asyncio.Event()
    sent = []
    now = 10.0
    monkeypatch.setattr(operations, "monotonic", lambda: now)

    class QueuedHead:
        supports_dispatch_check = True

        async def command(self, command, *, dispatch_check):
            entered.set()
            await release.wait()
            dispatch_check()
            sent.append(command)
            return {
                "ok": True, "robot_id": "robot-01", "reply": expected_ack(command),
            }

    coordinator = object.__new__(Coordinator)
    job = Job("dock", "robot-01", "dock_approach", state="running", _motion_epoch=1)
    coordinator.closed = False
    coordinator.tasks = {}
    coordinator.jobs = {job.id: job}
    coordinator.robot = lambda _id: SimpleNamespace(motion_enabled=True)
    coordinator._permit_epoch = {job.robot_id: 1}
    coordinator._fleet_motion_owner = job.id
    coordinator.heads = {job.robot_id: QueuedHead()}
    command = "drive 20 20 100"
    task = asyncio.create_task(coordinator._motion_command(job, command))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        if boundary == "peer_owner":
            coordinator._fleet_motion_owner = "peer-job"
        elif boundary == "retired_epoch":
            coordinator._permit_epoch[job.robot_id] += 1
        elif boundary == "deadline":
            assert MAX_DRIVE_DURATION_MS == 250
            now += 0.250
        release.set()
        if boundary == "valid":
            assert await task == {
                "ok": True, "robot_id": job.robot_id, "reply": expected_ack(command),
            }
            assert sent == [command]
        elif boundary == "deadline":
            with pytest.raises(OperationError, match="Drive dispatch expired"):
                await task
            assert not sent
        else:
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not sent
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


# --- Merged from test_dock_ir_cross_layer.py ---

BODY = Path(__file__).resolve().parents[1] / "firmware/body"
NEC = BODY / "lib/TerminalIr"


def _receipt(line: str) -> dict:
    keys = (
        "left_valid", "right_valid", "match", "left_seq", "right_seq",
        "left_age_ms", "right_age_ms", "code", "left_code", "right_code",
        "motor_authorized", "charging_authorized",
    )
    data = dict(zip(keys, map(int, line.split()), strict=True))
    for key in ("left_valid", "right_valid", "match", "motor_authorized", "charging_authorized"):
        assert data[key] in (0, 1)
        data[key] = bool(data[key])
    return {**data, "robot_id": "robot-01", "physical_qualified": False}


@pytest.fixture(scope="module")
def firmware_receipts(tmp_path_factory):
    compiler = shutil.which("g++")
    if compiler is None:
        pytest.skip("g++ required for NEC cross-layer host test")
    directory = tmp_path_factory.mktemp("nec_receipts")
    binary = directory / "terminal_ir_poll_tests"
    subprocess.run(
        [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-DDESK_ROBOT_STEPPER=1",
         "-I", str(BODY / "tests/fakes/terminal_ir"), "-I", str(NEC),
         str(BODY / "tests/terminal_ir_poll_tests.cpp"), str(NEC / "TerminalIr.cpp"),
         "-o", str(binary)], check=True, capture_output=True, text=True,
    )
    output = subprocess.run(
        [str(binary), "--emit-mac-receipts"], check=True, capture_output=True, text=True,
    )
    receipts = [_receipt(line) for line in output.stdout.splitlines()]
    assert len(receipts) == 80
    return receipts


@pytest.mark.parametrize("dock_id", range(1, 6))
@pytest.mark.parametrize("saturated_side", [0, 1])
def test_firmware_receipts_match_mac_validator(firmware_receipts, dock_id, saturated_side):
    start = ((dock_id - 1) * 2 + saturated_side) * 8
    rows = firmware_receipts[start:start + 8]
    expected_code = dock_beacon_code(dock_id)
    assert [row["match"] for row in rows] == [True, True, False, False, True, False, False, True]
    assert [row["left_seq"] for row in rows] == [1, 1, 1, 1, 2, 2, 2, 3]
    assert [row["right_seq"] for row in rows] == [1, 1, 1, 1, 2, 2, 2, 3]
    for row in rows:
        assert validate_ir(row, "robot-01", expected_dock_id=dock_id) is row
        assert row["code"] == row["left_code"] == row["right_code"] == (
            expected_code if row["match"] else 0
        )
        assert row["left_valid"] is row["right_valid"] is row["match"]
        assert not row["motor_authorized"] and not row["charging_authorized"]
    assert rows[1]["left_age_ms"] == 200
    assert rows[2]["left_age_ms"] == 201
    with pytest.raises(ValueError, match="Fresh NEC"):
        validate_ir(rows[1], "robot-01", expected_dock_id=dock_id, elapsed_ms=1)
    with pytest.raises(ValueError, match="Foreign NEC"):
        validate_ir(rows[0], "robot-01", expected_dock_id=dock_id % 5 + 1)


# --- Merged from test_dock_layout_primitives.py ---

ROOT_2 = Path(__file__).resolve().parents[2]
SCRIPT_1 = ROOT_2 / "code/scripts/screen_dock_seat_mechanics.py"


def load():
    spec = importlib.util.spec_from_file_location("dock_layout", SCRIPT_1)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("old,new", [
    ("[inner_wall_x, entry_flare_run_mm]", "[inner_wall_x, 40]"),
    ("[inner_wall_x - guide_wall_mm, entry_flare_run_mm]",
     "[inner_wall_x - guide_wall_mm, 40]"),
    ("translate([x, ir_coupon_height_mm/2, -0.1])",
     "translate([x, ir_coupon_height_mm/2 + 1, -0.1])"),
    ("d=ir_probe_bore_d_mm);", "d=ir_probe_bore_d_mm + 1);"),
])
def test_changed_printable_primitives_are_not_silently_screened(tmp_path, old, new):
    tool = load()
    raw = tool.CAD.read_text(encoding="utf-8")
    assert raw.count(old) == 1
    changed = tmp_path / "drift.scad"
    changed.write_text(raw.replace(old, new), encoding="utf-8")
    with pytest.raises(ValueError, match="Missing or changed dock CAD primitive"):
        tool.dock_constants(changed)


def test_nominal_funnel_and_flat_coupon_datums():
    g = load().dock_constants()
    assert g["entry_flare_half_angle_deg"] == pytest.approx(10.713123, abs=1e-5)
    assert g["ir_coupon_center_y_mm"] == 8


# --- Merged from test_dock_process_retirement.py ---

@pytest.mark.asyncio
async def test_cancelled_native_retirement_fences_warm_spare(monkeypatch):
    worker = 'import sys, time; print("ready", flush=True); sys.stdin.readline(); time.sleep(60)'
    pool = DetectorPool((sys.executable, "-u", "-c", worker))
    camera = DockCameraCalibration(410, 410, 320, 240, 60, 12)
    await pool.prewarm()
    child = pool._ready[0]
    entered = asyncio.Event()
    real_kill = pool._kill
    real_communicate = child.communicate

    async def blocked_communicate():
        entered.set()
        await asyncio.Event().wait()

    # Inject an unconfirmed OS retirement; the worker remains alive until cleanup.
    monkeypatch.setattr(pool, "_kill", lambda process: None)
    monkeypatch.setattr(child, "communicate", blocked_communicate)
    observer = asyncio.create_task(pool.detect(b"hang", camera, captured_at=time.monotonic()))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        owner = pool._active
        assert owner is not None and pool._active_retiring
        # Event-loop shutdown may cancel the actual owner, not merely its awaiter.
        owner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await observer
        assert child in pool._owned and child.returncode is None
        assert pool._faulted
        with pytest.raises(DockDetectorBusy, match="busy, closing or retirement unconfirmed"):
            await pool.detect(b"fresh", camera, captured_at=time.monotonic())
        assert pool._sequence == 1
    finally:
        monkeypatch.setattr(pool, "_kill", real_kill)
        monkeypatch.setattr(child, "communicate", real_communicate)
        await pool.close()
    assert not pool._owned
    assert child.returncode is not None


@pytest.mark.asyncio
async def test_cancel_before_native_exchange_preserves_both_workers(monkeypatch):
    worker = '''import json, sys
print("ready", flush=True)
for line in sys.stdin:
    request = json.loads(line)
    print(json.dumps({"id": request["id"], "pose": None}), flush=True)
'''
    pool = DetectorPool((sys.executable, "-u", "-c", worker))
    camera = DockCameraCalibration(410, 410, 320, 240, 60, 12)
    await pool.prewarm()
    original_request = pool._request
    entered = asyncio.Event()

    async def gated_request(*args):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(pool, "_request", gated_request)
    try:
        children = tuple(pool._ready)
        observer = asyncio.create_task(pool.detect(b"first", camera, captured_at=time.monotonic()))
        await asyncio.wait_for(entered.wait(), 1)
        with pytest.raises(DockDetectorBusy):
            await pool.detect(b"second", camera, captured_at=time.monotonic())
        observer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await observer
        async with asyncio.timeout(1):
            while pool._active is not None:
                await asyncio.sleep(0)
        assert tuple(pool._ready) == children
        assert all(child.returncode is None for child in children)
        assert not pool._faulted and pool._sequence == 1
        monkeypatch.setattr(pool, "_request", original_request)
        assert await pool.detect(b"fresh", camera, captured_at=time.monotonic()) is None
        assert pool._sequence == 2
    finally:
        await pool.close()
    assert not pool._owned


@pytest.mark.asyncio
async def test_cancelled_replenishment_does_not_prevent_close():
    worker = 'import sys; print("ready", flush=True); sys.stdin.read()'
    pool = DetectorPool((sys.executable, "-u", "-c", worker))
    camera = DockCameraCalibration(410, 410, 320, 240, 60, 12)
    await pool.prewarm()
    children = tuple(pool._ready)
    failed, spare = children
    try:
        await pool._retire(failed)
        pool._schedule_warm()
        warming = pool._warming
        assert warming is not None and not warming.done()
        warming.cancel()
        with pytest.raises(asyncio.CancelledError):
            await warming
        assert pool._owned == {spare} and spare.returncode is None
        await asyncio.gather(pool.close(), pool.close())
        assert not pool._owned and not pool._ready
        assert all(child.returncode is not None for child in children)
        with pytest.raises(DockDetectorBusy):
            await pool.detect(b"fresh", camera, captured_at=time.monotonic())
        assert pool._sequence == 0
    finally:
        # Ensure the regression's failing baseline also leaves no child alive.
        for child in tuple(pool._owned):
            await pool._retire(child)


# --- Merged from test_dock_seat_primitive_contract.py ---

ROOT_3 = Path(__file__).resolve().parents[2]
CAD = ROOT_3 / "docs/cad/remixes/dock/dock_passive_fit.scad"
SCRIPT_2 = ROOT_3 / "code/scripts/screen_dock_seat_mechanics.py"


def _geometry_reader():
    spec = importlib.util.spec_from_file_location("screen_dock_seat", SCRIPT_2)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.dock_constants


def test_nominal_and_parameterized_stop_primitives_are_supported(tmp_path):
    source = CAD.read_text(encoding="utf-8")
    read_geometry = _geometry_reader()
    nominal = read_geometry(CAD)
    assert nominal["backstop_front_y_mm"] == 133
    assert nominal["backstop_brace_front_y_mm"] == 125
    assert nominal["source_sha256"] == hashlib.sha256(CAD.read_bytes()).hexdigest()

    original = "backstop_brace_depth_mm = 8;"
    assert source.count(original) == 1
    changed = tmp_path / "dock.scad"
    changed.write_text(source.replace(original, "backstop_brace_depth_mm = 9;"), encoding="utf-8")
    assert read_geometry(changed) == {
        **nominal,
        "backstop_brace_front_y_mm": 124,
        "source_sha256": hashlib.sha256(changed.read_bytes()).hexdigest(),
    }


@pytest.mark.parametrize(
    "original,replacement,primitive",
    [
        ("translate([0,backstop_front_y_mm,base_thickness_mm])",
         "translate([0,backstop_front_y_mm-1,base_thickness_mm])", "backstop"),
        ("translate([0,backstop_brace_front_y_mm,base_thickness_mm])",
         "translate([0,backstop_brace_front_y_mm-1,base_thickness_mm])", "brace"),
        ("cube([outside_width_mm,backstop_brace_depth_mm,backstop_brace_height_mm]);",
         "cube([outside_width_mm,backstop_brace_depth_mm,backstop_brace_height_mm+3]);",
         "brace"),
        ("translate([outside_width_mm,0,base_thickness_mm])",
         "translate([outside_width_mm-1,0,base_thickness_mm])", "rail assembly"),
        ("cube([outside_width_mm, base_length_mm, base_thickness_mm]);",
         "cube([outside_width_mm, base_length_mm, base_thickness_mm+1]);",
         "rail assembly"),
        ("[inner_wall_x, guide_run_mm]",
         "[inner_wall_x+1, guide_run_mm]", "rail profile"),
        ("d=ir_probe_bore_d_mm);", "d=ir_probe_bore_d_mm+1);", "IR coupon aperture"),
    ],
)
def test_cad_primitives_cannot_drift_while_parameters_stay_unchanged(
    tmp_path, original, replacement, primitive,
):
    source = CAD.read_text(encoding="utf-8")
    assert source.count(original) == 1
    changed = tmp_path / "dock.scad"
    changed.write_text(source.replace(original, replacement), encoding="utf-8")
    with pytest.raises(ValueError, match=f"^Missing or changed dock CAD primitive: {primitive}$"):
        _geometry_reader()(changed)


@pytest.mark.parametrize("decoy", ["line comment", "block comment", "string", "duplicate"])
def test_backstop_requires_exactly_one_active_primitive(tmp_path, decoy):
    source = CAD.read_text(encoding="utf-8")
    original = (
        "translate([0,backstop_front_y_mm,base_thickness_mm])\n"
        "                cube([outside_width_mm,backstop_thickness_mm,backstop_height_mm]);"
    )
    assert source.count(original) == 1
    if decoy == "line comment":
        replacement = "\n".join("// " + line for line in original.splitlines())
    elif decoy == "block comment":
        replacement = f"/* {original} */"
    elif decoy == "string":
        single_line = " ".join(original.splitlines())
        replacement = f'echo("{single_line}");'
    else:
        replacement = f"{original}\n{original}"
    changed = tmp_path / "dock.scad"
    changed.write_text(source.replace(original, replacement), encoding="utf-8")
    with pytest.raises(ValueError, match="^Missing or changed dock CAD primitive: backstop$"):
        _geometry_reader()(changed)


# --- Merged from test_pause_recovery_dock_dispatch.py ---

@pytest.mark.parametrize("restarted", [False, True])
async def test_pause_retires_dock_dispatch_across_environmental_recovery(tmp_path, restarted):
    fleet = load_settings(Path(__file__).resolve().parents[1] / "config/fleet.simulation.toml")
    robot_id = "robot-01"
    heads = {robot.id: SimulatedHead(robot.id) for robot in fleet.robots}
    coordinator = Coordinator(fleet, heads, SimulationVision())
    memory = MemoryStore(tmp_path, list(heads))
    dock = AsyncMock()
    pet = PetController(
        fleet, heads, Conversation(fleet, SimulatedChat(), SimulatedSpeaker(), memory=memory),
        memory, SimulatedScene(), on_local_fault=coordinator.stop,
        on_low_battery_dock=dock,
        on_dock_inhibit_changed=coordinator.set_dock_charge_inhibition,
    )
    state = pet.states[robot_id]
    state.enabled, state.generation = True, 7
    healthy = {"safety": {"required": True, "ready": True, "fault": "none"}}
    cliff = {"safety": {"required": True, "ready": False, "fault": "floor_out_of_range"}}
    try:
        await coordinator.operator_arm(robot_id)
        await pet._observe_body_safety(robot_id, 7, healthy)
        await pet._observe_body_safety(robot_id, 7, cliff)
        assert robot_id not in coordinator.permits
        await coordinator.stop(robot_id)
        await pet.pause(robot_id)
        paused_generation = state.generation

        # Late putdown/ToF receipt and contact transitions are not consent.
        await pet._observe_body_safety(robot_id, 7, healthy)
        pet._notify_dock_inhibit(robot_id, True)
        pet._notify_dock_inhibit(robot_id, False)
        assert not state.enabled
        assert state.generation == paused_generation
        assert robot_id not in coordinator.permits

        if restarted:
            # Simulate a new observer grant without launching background polling.
            state.enabled = True
            state.generation += 1
        await pet._dispatch_aux_changes(robot_id, 7, [], time.monotonic(), True)
        dock.assert_not_awaited()
        assert not any(cmd.split()[0] in {"arm", "drive"} for cmd in heads[robot_id].commands)

        if restarted:
            # Positive control: a fresh grant still admits a fresh request.
            await pet._dispatch_aux_changes(
                robot_id, state.generation, [], time.monotonic(), True,
            )
            dock.assert_awaited_once_with(robot_id, True)
    finally:
        await pet.close()
        await coordinator.close()


async def test_snapshot_for_dock_waits_past_pre_stop_stream_frame():
    """#877: HttpHead.snapshot_for_dock(min_received_at=...) skips frames before the fence."""
    import httpx
    from desk_robot.config import RobotConfig
    from desk_robot.transport import HttpHead

    robot = RobotConfig(
        id="robot-01", name="Pip", head_url="http://127.0.0.1:9", token_env="HEAD_TOKEN",
    )
    client = httpx.AsyncClient()
    head = HttpHead(robot, client)
    try:
        head._stream_connected = True
        head._stream_generation = 1
        head._last_camera = (1234, 1, 100)
        head._stream_version = 1
        head._stream_latest = b"pre-stop-jpeg"
        now = time.monotonic()
        head._stream_received_at = now - 0.05

        with pytest.raises(ValueError, match="minimum camera receipt timestamp"):
            await head.snapshot_for_dock(min_received_at=float("nan"))

        task = asyncio.create_task(head.snapshot_for_dock(min_received_at=now))
        await asyncio.sleep(0.02)
        assert not task.done()
        async with head._stream_condition:
            head._stream_version = 2
            head._stream_latest = b"post-stop-jpeg"
            head._stream_received_at = time.monotonic()
            head._last_camera = (1234, 2, 200)
            head._stream_condition.notify_all()
        jpeg, ts, cam, gen = await asyncio.wait_for(task, timeout=1.0)
        assert jpeg == b"post-stop-jpeg"
        assert ts >= now
        assert cam == (1234, 2, 200)
        assert gen == 1
    finally:
        await client.aclose()
