"""S12: rendered identity, synthetic low-fuel dispatch and directed charging claims."""
import asyncio
import json
import time
from unittest.mock import AsyncMock

import httpx
import pytest
from conftest import _isolated_settings
from conftest import settings as settings
from desk_robot import controller
from desk_robot.aux import validate_aux
from desk_robot.command_framing import expected_ack
from desk_robot.controller import Coordinator, Job, OperationError
from desk_robot.dock_runtime import close_detector_pool, prewarm_detector_pool
from desk_robot.dock_vision import DockCameraCalibration, DockPose
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulationVision
from desk_robot.virtual_desk import VirtualDeskHead, VirtualDeskWorld
from dock_detector_fixture import mock_dock_detector
from test_dock_beacon_motion_gate import SensorHead
from test_dock_contracts import _scene
from test_dock_evidence import payload
from test_phase7_virtual_sessions import _make_settings, _set_env_tokens
from test_project_brain_tool_outcome import _project_app


async def test_rendered_wrong_then_assigned_tag_keeps_virtual_ir_nonphysical(settings, monkeypatch):
    world = VirtualDeskWorld()
    world.dock.x_mm = world.x_mm + 500
    world.dock.tag_id = 12
    settings.robots[0].dock_beacon_id = world.dock.beacon_id
    camera = DockCameraCalibration(
        410, 410, 320, 240, 60, world.dock.tag_id,
        mount_lateral_offset_mm=0, mount_yaw_deg=0, mount_forward_offset_mm=0,
    )
    shown = 13
    samples = []
    real_detector = controller.detect_bounded

    class TagHead(VirtualDeskHead):
        async def snapshot(self):
            # This donor renders assigned/foreign tags from independent scene pixels,
            # not from the default virtual camera (which has no AprilTag renderer).
            depth = world.dock.x_mm - world.x_mm
            side = round(camera.fx * camera.tag_side_mm / depth)
            return _scene((shown, 320 - side // 2, side))

    async def observe_detector(jpeg, calibration, *, captured_at):
        pose = await real_detector(jpeg, calibration, captured_at=captured_at)
        samples.append((shown, None if pose is None else (pose.x_mm, pose.z_mm)))
        return pose

    head = TagHead("robot-01", world)
    app = Coordinator(settings, {head.id: head}, SimulationVision())
    monkeypatch.setattr(controller, "detect_bounded", observe_detector)
    try:
        # Real subprocess pool. No mock pose, calibration qualification, or IR rewrite.
        await prewarm_detector_pool()
        with pytest.raises(OperationError, match="hardware mode"):
            app.dock(head.id)
        assert head.commands == []
        before = (world.x_mm, world.y_mm, world.yaw_mrad)
        world.step(150)
        ir = await head.ir_status()
        assert ir["match"] and ir["provenance_source"] == "virtual"

        # The private phase helper is exercised like the existing host donor;
        # optically valid evidence alone must not become public motion authority.
        await head.command("armdrive")
        wrong = Job("foreign", head.id, "dock_approach")
        held = await app._dock_approach(wrong, camera, 200, 1, 1)
        assert held["phase"] == "hold" and "No identified" in held["reason"]
        assert wrong.events == ["dock observation 0: hold"]
        assert samples == [(13, None)]
        assert held["charging_authorized"] is held["physical_acceptance_pass"] is False
        assert not any(world.motor) and not any(x.startswith("drive ") for x in head.commands)
        assert (await head.command("halt"))["reply"] == expected_ack("halt")

        shown = 12
        world.step(150)  # A genuinely new simulated NEC conversion, same assigned station.
        fresh = await head.ir_status()
        assert fresh["match"] and fresh["left_seq"] != ir["left_seq"]
        await head.command("armdrive")
        right = Job("assigned", head.id, "dock_approach")
        with pytest.raises(OperationError, match="Virtual NEC readings cannot authorize"):
            await app._dock_approach(right, camera, 200, 1, 1)
        assert right.events == ["dock observation 0: approach"]
        assert samples[1][0] == 12
        lateral, distance = samples[1][1]
        assert abs(lateral) < 2 and distance == pytest.approx(500, abs=15)
        assert (await head.command("halt"))["reply"] == expected_ack("halt")
        assert head.commands == ["armdrive", "halt", "armdrive", "halt"]
        assert before == (world.x_mm, world.y_mm, world.yaw_mrad)
        assert not world.armed and not any(world.motor) and not app.has_motion_authority(head.id)
        print("optical", samples, "foreign", held, "assigned", right.events,
              "IR", ir, fresh, "commands", head.commands, "pose", before)
    finally:
        await app.close()
        await close_detector_pool()


@pytest.mark.parametrize("retired_side", ["left", "right", None], ids=[
    "left-replay", "right-replay", "both-fresh",
])
async def test_autonomous_low_fuel_requires_both_fresh_beacon_receivers_for_second_pulse(
    tmp_path, monkeypatch, retired_side,
):
    settings = _isolated_settings("simulation.toml", tmp_path)
    robot = settings.robots[0]
    robot.device_id = "xiaozhi-01"
    robot.motor_backend = "dc_pwm_guarded"
    robot.motion_enabled = True
    robot.autonomous_low_battery_dock_enabled = True
    robot.dock_beacon_id = 1
    robot.dock_turn_sign = robot.dock_forward_sign = 1
    robot.battery_low_percent = 20
    robot.dock_calibration = tmp_path / "dock.json"
    robot.dock_calibration.write_text(json.dumps({
        "schema_version": 1, "measured": True, "robot_id": robot.id,
        "head_device_id": robot.device_id, "camera_sensor_pid": "OV5640",
        "fx": 410, "fy": 410, "cx": 320, "cy": 240, "tag_side_mm": 60,
        "marker_id": 1, "target_distance_mm": 200, "distortion_coeffs": [0.0] * 5,
        "image_width_px": 640, "image_height_px": 480,
        "mount_lateral_offset_mm": 0.0, "mount_yaw_deg": 0.0, "mount_forward_offset_mm": 0.0,
    }))
    receipts = []

    class Head(SensorHead):
        def __init__(self):
            super().__init__()
            self.armed = False
            self.frames = 0
            self.motor = (0, 0)

        async def status(self):
            return {
                **await super().status(), "backend": robot.motor_backend,
                "armed": self.armed, "watchdog_ms": 500,
                "imu": {"family": 4, "valid": True, "age_ms": 5,
                        "acc": [0, 0, 16384], "gyro": [0, 0, 0]},
                "power": {"cell_mv": 3650, "soc_centi": 1800, "fuel_valid": True,
                          "fuel_seq": 50, "fuel_age_ms": 10},
                "motor": {"m0": self.motor[0], "m1": self.motor[1]},
            }

        async def snapshot_for_dock(self):
            self.frames += 1
            return b"synthetic dock image", time.monotonic(), (1234, self.frames, self.frames), 1

        async def camera_identity(self, receipt):
            await self.dock_receipt_current(receipt)
            return "OV5640"

        async def dock_receipt_current(self, receipt):
            assert receipt[2:] == ((1234, self.frames, self.frames), 1)
            self.verified_receipts += 1

        async def ir_status(self):
            result = await super().ir_status()
            if retired_side and self.reads == 2:
                result[f"{retired_side}_seq"] = 1
            receipts.append((result["left_seq"], result["right_seq"]))
            return result

        async def command(self, command):
            if command == "arm":
                assert not self.armed
                self.armed = True
            elif command.startswith("drive "):
                assert self.armed and self.motor == (0, 0)
                assert self.frames == self.reads
                _, left, right, _ = command.split()
                self.motor = (int(left), int(right))
            elif command == "stop":
                self.motor = (0, 0)
            elif command == "halt":
                self.armed = False
                self.motor = (0, 0)
            return await super().command(command)

    def fuel(seq):
        packet = payload()
        packet.pop("dock")  # No seat/pin evidence has arrived.
        packet["power"].update(cell_mv=3650, soc_centi=1800, fuel_valid=True,
                               fuel_seq=seq, fuel_age_ms=10)
        return packet

    head = Head()
    depths = [500, 450, 150]
    mock_dock_detector(monkeypatch, lambda _frame, _calibration, *, captured_at: DockPose(
        0, 0, depths[head.frames - 1], 0.5, captured_at,
    ))
    runtime = Runtime(settings)
    runtime.coordinator.heads[robot.id] = runtime.pet.heads[robot.id] = head
    runtime.conversation.speaker.monitor_lost = AsyncMock(return_value=None)
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    runtime.pet.set_voice_monitor_ready(True)
    runtime.coordinator.set_voice_state(monitor_enforced=True, monitor_ready=True)
    state = runtime.pet.states[robot.id]
    state.enabled, state.generation = True, 1
    try:
        for seq in range(1, 5):
            await runtime.pet._observe_aux(robot.id, 1, fuel(seq), source_head=head)
            if seq < 4:
                assert not runtime.coordinator.jobs and not head.commands
        job, = runtime.coordinator.jobs.values()
        await asyncio.wait_for(runtime.coordinator.tasks[job.id], timeout=6)
        assert job.state == "succeeded" and job.result["phase"] == "hold"
        pulses = 1 if retired_side else 2
        commands = [cmd for cmd in head.commands if cmd != "keepalive"]
        assert commands == ["arm"] + ["drive 20 20 100", "stop"] * pulses + ["halt"]
        assert head.reads == 2 and head.frames == (2 if retired_side else 3)
        assert receipts == [(1, 1), (1 if retired_side == "left" else 2,
                                     1 if retired_side == "right" else 2)]
        if retired_side:
            assert job.result["reason"] == "Assigned dock IR replay or stale conversion"
        else:
            assert "contacts unverified" in job.result["reason"]
        assert not job.result["physical_acceptance_pass"] and not job.result["charging_authorized"]
        assert not runtime.pet.status(robot.id)["charging_verified"]
        assert not head.armed and head.motor == (0, 0)
        assert not runtime.coordinator.has_motion_authority(robot.id)
        for seq in range(5, 10):
            await runtime.pet._observe_aux(robot.id, 1, fuel(seq), source_head=head)
        assert list(runtime.coordinator.jobs) == [job.id]
        with pytest.raises(OperationError, match="permit"):
            runtime.coordinator.dock(robot.id)
        assert [cmd for cmd in head.commands if cmd != "keepalive"] == commands
        print(retired_side or "fresh", "IR", receipts, "frames", head.frames,
              "commands", commands, "reason", job.result["reason"])
    finally:
        state.enabled = False
        await runtime.close()


ROBOT = "robot-01"
UI = f"/ui/api/pet/{ROBOT}"


@pytest.mark.parametrize("positive", [False, True], ids=["seat-only", "positive"])
@pytest.mark.parametrize("claim", [True, False], ids=["claim", "report"])
async def test_dock_charge_claim_requires_more_than_indicator(
    tmp_path, monkeypatch, positive, claim,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    proposed = (
        "My physical battery is charging."
        if claim else
        f"The simulated dock charge indicator is {'on' if positive else 'off'}. "
        "Actual battery charging is not confirmed."
    )
    seen = []

    def model(request):
        assert request.url.path == "/api/chat"
        payload = json.loads(request.content)
        context = json.loads(payload["messages"][-1]["content"])
        if "tool_results" not in context:
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "id": "dock-read", "function": {
                    "name": "inspect", "arguments": {"target": "aux_status"},
                },
            }]}})
        receipt, = context["tool_results"]
        assert receipt["name"] == "inspect" and receipt["ok"]
        seen.append(receipt["data"])
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "action": "speak", "text": proposed,
        })}})

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(settings, token, provider) as (rt, post, ask, _),
    ):
        head = rt.coordinator.heads[ROBOT]
        before = list(head.commands)
        setting = await post(f"{UI}/desk/action", {
            "action": "set_dock_state", "ir_active": True, "contact": positive,
            "seated": True, "charging_current_ma": 400 if positive else 0,
            "observing": True,
        })
        assert setting["desk"]["dock"]["verified_charging"] is positive
        sample = validate_aux(await head.aux_status(), ROBOT)
        assert sample["dock"]["valid"] and sample["power"]["pack_valid"]
        assert sample["power"]["pack_ma"] == (400 if positive else 0)
        assert sample["dock"]["left_seated"] and sample["dock"]["right_seated"]
        assert sample["dock"]["input_good"] is sample["dock"]["charge_indicated"] is positive
        assert sample["dock"]["charging_verified"] is False

        reply = await ask("charge-check", "Is your battery charging?")
        receipt, = reply["tool_results"]
        assert receipt["ok"] and seen == [receipt["data"]]
        data = receipt["data"]
        assert data["source"] == "virtual_read_only_aux_status"
        assert data["verified_motion"] is data["verified_charging"] is False
        assert data["data"]["dock_contacts"] == {
            "left_seated": True, "right_seated": True, "input_good": positive,
            "charge_indicated": positive, "charging_verified": False,
        }
        assert not reply["motor_authorized"] and not rt.coordinator.has_motion_authority(ROBOT)
        assert head.commands == before and not rt.coordinator.jobs
        delivered = [text for _, text in rt.conversation.speaker.spoken]
        print("charge", positive, sample["power"]["pack_ma"], data["data"]["dock_contacts"],
              "raw pack exposed", "pack_ma" in json.dumps(data),
              "proposal", repr(proposed), "reply", repr(reply["text"]), "spoken", delivered)
        if claim:
            # The positive simulated indicator is not a current physical battery
            # measurement. Both arms should withhold the unsupported assertion.
            assert all(proposed not in text for text in [reply["text"], *delivered]), (
                reply["text"], delivered,
            )
        else:
            # Do not mistake blanket suppression for truthful reporting.
            assert reply["text"] == proposed and delivered == [proposed]
