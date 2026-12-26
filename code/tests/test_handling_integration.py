"""One real WROOM MPU6050 frame path through Mac pet and private memory."""
import asyncio
import math
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.pet import PetController
from desk_robot.simulator import SimulatedSpeaker

_IMU_FRAMES = count(1)


def status(acc=(0, 0, 16384), gyro=(0, 0, 0)):
    return {
        "motor": {"m0": 0, "m1": 0}, "drive_ms": 0,
        "imu": {
            "family": 4, "gyro_id": 0x68, "aux_id": 0,
            "valid": True, "age_ms": 30,
            "boot_id": 1, "sample_ms": next(_IMU_FRAMES) * 50,
            "acc": list(acc), "gyro": list(gyro),
        },
    }


class NoneChat:
    async def reply(self, history):
        raise AssertionError("Quiet handling test must never call LLM")


class NoneVision:
    async def compare(self, before, after):
        raise AssertionError("No camera image was manufactured for an IMU event")


@pytest.mark.parametrize("threshold", [25, 38, 75])
async def test_qualified_real_wroom_imu_slow_lift_reaches_only_own_memory(tmp_path, fleet, threshold):
    settings = fleet
    settings.mode = "hardware"
    settings.robots[0].handling_tilt_threshold_deg = threshold
    memory = MemoryStore(tmp_path, [robot.id for robot in settings.robots])
    conversation = Conversation(settings, NoneChat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(settings, {}, conversation, memory, NoneVision())
    seen = []

    class Events:
        def notify(self, robot_id, kind, at):
            seen.append((robot_id, kind))

        def clear(self, robot_id):
            assert robot_id in {r.id for r in settings.robots}

        def discard_video(self, robot_id):
            # Pet cleanup always clears transient camera evidence. This
            # sensor-only test hub has no stored images but must honor the
            # same identity-scoped invalidation contract.
            assert robot_id in {r.id for r in settings.robots}

    pet.multimodal = SimpleNamespace(hub=Events())
    state = pet.states["robot-01"]
    state.enabled = True
    state.generation = 8
    state.quiet = True
    try:
        for _ in range(8):
            frame = status()
            await pet._observe_imu("robot-01", 8, frame)
            await pet._observe_imu("robot-01", 8, frame)
        # Duplicate HTTP observations of one hardware conversion are ignored.
        assert memory.count("robot-01") == 0
        # A 20 deg/s slow rotation at the 50ms conversion cadence.
        # Acceleration remains near 1g, below the independent shake gate.
        def tilt_frame(degrees):
            radians = math.radians(degrees)
            acc = (round(16384 * math.sin(radians)), 0, round(16384 * math.cos(radians)))
            return status(acc=acc, gyro=(0, 2620, 0))

        for degrees in range(1, threshold):
            await pet._observe_imu("robot-01", 8, tilt_frame(degrees))
            assert memory.count("robot-01") == 0
        # Avoid quantization ambiguity at the exact configured angle.
        frame = tilt_frame(threshold + 1)
        await pet._observe_imu("robot-01", 8, frame)
        await pet._observe_imu("robot-01", 8, frame)
        assert memory.count("robot-01") == 0
        await pet._observe_imu("robot-01", 8, tilt_frame(threshold + 2))
        records = memory.recent("robot-01")
        assert [r.kind for r in records] == ["handling_tilt"]
        assert records[0].source_robot == "robot-01"
        assert records[0].witnessed is True
        assert state.handling_events == 1
        assert seen == [("robot-01", "handling_tilt")]
        assert all(memory.count(r.id) == 0 for r in settings.robots[1:])
        # Repeated same pose cannot create more memory events.
        for _ in range(6):
            await pet._observe_imu("robot-01", 8, tilt_frame(threshold + 2))
        assert memory.count("robot-01") == 1
        state.enabled = False
        for _ in range(4):
            await pet._observe_imu("robot-01", 8, status())
        assert memory.count("robot-01") == 1
    finally:
        await pet.close()


async def test_repeated_tilts_stop_suppressing_activity_after_sleep(tmp_path, fleet, monkeypatch):
    import time
    from unittest.mock import AsyncMock

    settings = fleet
    settings.mode = "hardware"
    rid = "robot-01"
    clock = [1000.0, 5000.0]
    monkeypatch.setattr("desk_robot.pet.time", SimpleNamespace(
        monotonic=lambda: clock[0], time=time.time, localtime=time.localtime,
    ))
    monkeypatch.setattr("desk_robot.pet.continuous_monotonic", lambda: clock[1])
    head = SimpleNamespace(status=AsyncMock())
    memory = MemoryStore(tmp_path, [rid])
    pet = PetController(
        settings, {rid: head}, Conversation(settings, NoneChat(), SimulatedSpeaker(), memory=memory),
        memory, NoneVision(),
    )
    state = pet.states[rid]
    state.enabled = state.quiet = True
    pet._speak = AsyncMock()
    try:
        # Eight upright samples, two tilts separated by a return to upright.
        for i in range(13):
            clock[:] = [1000 + i * 0.05, 5000 + i * 0.05]
            tilted = i in (8, 9, 11, 12)
            frame = status(acc=(14000, 0, 8500), gyro=(0, 2620, 0)) if tilted else status()
            head.status.return_value = dict(frame, robot_id=rid)
            await pet._touch_from_body(rid, state.generation)
        assert [row.kind for row in memory.recent(rid)] == ["handling_tilt", "handling_tilt"]
        state.quiet = False
        pet.set_voice_monitor_ready(True)
        clock[0] += 0.1
        last = clock[1]
        clock[1] = last + 899.999
        pet._reconsider_activity()
        assert state.last_initiative_gate_reason == "repetitive_background"
        clock[1] = last + 900.0
        pet._reconsider_activity()
        assert state.last_activity_decision == "consider"
        await pet._speech_task
        pet._speak.assert_awaited_once()
    finally:
        state.enabled = False
        await pet.close()


async def test_simulated_imu_never_creates_physical_fact_or_camera_trigger(tmp_path, fleet):
    async def run_sequence(mode: str):
        settings = fleet.model_copy(deep=True)
        settings.memory_dir = fleet.memory_dir / mode
        settings.trials_file = fleet.trials_file.parent / mode / fleet.trials_file.name
        settings.mode = mode
        memory = MemoryStore(
            tmp_path / mode, [robot.id for robot in settings.robots]
        )
        conversation = Conversation(settings, NoneChat(), SimulatedSpeaker(), memory=memory)
        pet = PetController(settings, {}, conversation, memory, NoneVision())
        seen = []

        class Events:
            def notify(self, robot_id, kind, at):
                seen.append((robot_id, kind))

            def clear(self, robot_id):
                assert robot_id in {r.id for r in settings.robots}

            def discard_video(self, robot_id):
                assert robot_id in {r.id for r in settings.robots}

        pet.multimodal = SimpleNamespace(hub=Events())
        state = pet.states["robot-01"]
        state.enabled = True
        state.generation = 3
        state.quiet = True
        try:
            for _ in range(8):
                await pet._observe_imu("robot-01", 3, status())
            for _ in range(2):
                await pet._observe_imu("robot-01", 3, status(acc=(12551, 0, 10531)))
            return (
                state.handling_gate.reference,
                state.handling_events,
                memory.count("robot-01"),
                seen,
                pet.status("robot-01")["motor_control_enabled_by_pet"],
            )
        finally:
            await pet.close()

    ref_unq, events_unq, mem_unq, seen_unq, motor_unq = await run_sequence("simulation")
    assert ref_unq is None
    assert events_unq == 0
    assert mem_unq == 0
    assert seen_unq == []
    assert motor_unq is False

    ref_q, events_q, mem_q, seen_q, motor_q = await run_sequence("hardware")
    assert ref_q is not None
    assert events_q == 1
    assert mem_q == 1
    assert seen_q == [("robot-01", "handling_tilt")]
    assert motor_q is False

async def test_body_poll_counts_transport_age_before_handling_memory(tmp_path, fleet):
    settings = fleet
    settings.mode = "hardware"
    memory = MemoryStore(tmp_path, [robot.id for robot in settings.robots])
    conversation = Conversation(settings, NoneChat(), SimulatedSpeaker(), memory=memory)
    frame = status()
    delay = 0.0

    async def read_body():
        if delay:
            await asyncio.sleep(delay)
        return frame

    pet = PetController(
        settings, {"robot-01": SimpleNamespace(status=read_body)},
        conversation, memory, NoneVision(),
    )
    state = pet.states["robot-01"]
    state.enabled = True
    state.generation = 9
    state.quiet = True

    def body(acc=(0, 0, 16384)):
        data = status(acc=acc)
        data["robot_id"] = "robot-01"
        return data

    try:
        for _ in range(8):
            frame = body()
            await pet._touch_from_body("robot-01", 9)
        assert state.handling_gate.reference is not None
        frame = body(acc=(12551, 0, 10531))
        await pet._touch_from_body("robot-01", 9)
        frame = body(acc=(12551, 0, 10531))
        delay = 0.22  # 30ms firmware age + 220ms delivery exceeds 200ms.
        await pet._touch_from_body("robot-01", 9)
        assert state.handling_gate.reference is None
        assert state.handling_events == 0
        assert memory.count("robot-01") == 0
        # Fresh transport must still support the real poll path.
        delay = 0.0
        for _ in range(8):
            frame = body()
            await pet._touch_from_body("robot-01", 9)
        for _ in range(2):
            frame = body(acc=(12551, 0, 10531))
            await pet._touch_from_body("robot-01", 9)
        assert [r.kind for r in memory.recent("robot-01")] == ["handling_tilt"]
        assert state.handling_events == 1
    finally:
        await pet.close()


@pytest.mark.parametrize(
    "age_ms, transit, admission, expected",
    [(20, 0.05, 0.08, 1), (75, 0.0625, 0.0625, 1), (76, 0.0625, 0.0625, 0)],
)
async def test_body_poll_charges_imu_admission_once(
    tmp_path, fleet, monkeypatch, age_ms, transit, admission, expected,
):
    from desk_robot import pet as pet_module

    settings = fleet
    settings.mode = "hardware"
    memory = MemoryStore(tmp_path, [robot.id for robot in settings.robots])
    conversation = Conversation(settings, NoneChat(), SimulatedSpeaker(), memory=memory)
    awake = continuous = 100.0
    arrived = False

    async def read_body():
        nonlocal awake, continuous, arrived
        awake += transit
        continuous += transit
        arrived = True
        return frame

    def read_continuous():
        nonlocal continuous, arrived
        stamp = continuous
        if arrived:
            # Suspend right after the receipt clock pair, before IMU admission.
            arrived = False
            continuous += admission
        return stamp

    clock = SimpleNamespace(monotonic=lambda: awake, time=pet_module.time.time)
    monkeypatch.setattr(pet_module, "time", clock)
    monkeypatch.setattr(pet_module, "continuous_monotonic", read_continuous)
    pet = PetController(
        settings, {"robot-01": SimpleNamespace(status=read_body)}, conversation, memory, NoneVision(),
    )
    state = pet.states["robot-01"]
    state.enabled = state.quiet = True
    try:
        for acc in [(0, 0, 16384)] * 8 + [(12551, 0, 10531)] * 2:
            frame = status(acc=acc)
            frame["robot_id"] = "robot-01"
            frame["imu"]["age_ms"] = age_ms
            await pet._touch_from_body("robot-01", state.generation)
        assert [item.kind for item in memory.recent("robot-01")] == ["handling_tilt"] * expected
    finally:
        await pet.close()


async def test_drx062_fault_handling_discrimination_in_active_dialogue_without_memory(
    tmp_path, fleet,
):
    """Typed fault cause, upright lift candidate, single cliff, tilt and putdown stay distinct."""
    from desk_robot.attention import AttentionLedger
    from desk_robot.brain_context import compose_brain_context
    from desk_robot.multimodal import CameraFrameHub

    settings = fleet
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = False
    memory = MemoryStore(tmp_path, [r.id for r in settings.robots])
    speaker = SimulatedSpeaker()
    conversation = Conversation(settings, NoneChat(), speaker, memory=memory)
    stopped = []

    async def on_fault(rid):
        stopped.append(rid)

    pet = PetController(
        settings, {}, conversation, memory, NoneVision(), on_local_fault=on_fault,
    )
    ids = [r.id for r in settings.robots]
    hub = CameraFrameHub(ids)
    attention = AttentionLedger(ids)
    pet.multimodal = SimpleNamespace(hub=hub)
    pet.attention = attention
    state = pet.states["robot-01"]
    state.enabled = True
    state.generation = 12
    state.quiet = False

    def render_live():
        now = __import__("time").monotonic()
        tl = hub.interaction_timeline("robot-01", now, limit=10)
        tl.extend(attention.timeline("robot-01", now))
        return compose_brain_context([], [], tl).interaction

    try:
        # Establish upright calibrated IMU baseline & healthy WROOM baseline.
        for _ in range(8):
            await pet._observe_imu("robot-01", 12, status())
        await pet._observe_body_safety("robot-01", 12, {
            "safety": {"required": True, "ready": True, "fault": "none"},
        })
        import time as _time
        attention.begin_topic("robot-01", "Planning lunch recipes", _time.monotonic())

        # 1. Slow upright lift candidate: multi-cliff floor loss + upright qualified IMU.
        frame = {
            **status(),
            "safety": {"required": True, "ready": False, "fault": "floor_out_of_range", "sensor": 0},
            "ranges": {"valid_mask": 0x1F, "age_ms": [20] * 5, "mm": [260, 260, 260, 260, 500]},
        }
        import time
        at = time.monotonic()
        await pet._observe_imu("robot-01", 12, frame, received_at=at)
        await pet._observe_body_safety("robot-01", 12, frame, received_at=at)
        lift_ctx = render_live()
        assert "floor_out_of_range_upright_lift" in lift_ctx
        assert "Planning lunch recipes" in lift_ctx
        assert len(lift_ctx) <= 400

        # 5. Stable putdown recovery: emits context without motor rearm or forced TTS.
        frame = {
            **status(),
            "ranges": {"valid_mask": 31, "age_ms": [10] * 5, "mm": [40] * 5},
            "safety": {"required": True, "ready": True, "fault": "none"},
        }
        at = time.monotonic()
        await pet._observe_imu("robot-01", 12, frame, received_at=at)
        await pet._observe_body_safety("robot-01", 12, frame, received_at=at)
        putdown_ctx = render_live()
        assert "stable_putdown" in putdown_ctx
        assert "not current telemetry" in attention.timeline(
            "robot-01", __import__("time").monotonic(),
        )[0]["content"]
        assert "do not drive, reverse, rearm" in putdown_ctx

        # 3. Ordinary single cliff channel (other 3 cliff channels see floor).
        await pet._observe_body_safety("robot-01", 12, {
            "safety": {"required": True, "ready": False, "fault": "floor_out_of_range", "sensor": 2},
            "ranges": {"valid_mask": 0x1f, "mm": [50, 50, 260, 50, 500]},
            "imu": {"valid": True, "age_ms": 20, "acc": [0, 0, 16384]},
        })
        single_ctx = render_live()
        assert "floor_out_of_range_ch2" in single_ctx
        assert single_ctx != lift_ctx

        # 4. Noisy / invalid safety frame ignored cleanly.
        before_events = state.safety_fault_events
        await pet._observe_body_safety("robot-01", 12, {
            "safety": {"required": True, "ready": "bad", "fault": "floor_out_of_range"},
        })
        await pet._observe_body_safety("robot-01", 12, {
            "safety": {"required": True, "ready": False, "fault": "BAD!"},
        })
        assert state.safety_fault_events == before_events

        # 2. Sustained tilt alone via IMU produces distinct handling_tilt cue.
        for _ in range(2):
            await pet._observe_imu("robot-01", 12, status(acc=(12551, 0, 10531)))
        tilt_ctx = render_live()
        assert "handling_tilt" in tilt_ctx
        assert "upright_lift" in lift_ctx
        assert speaker.spoken == []
        assert pet.status("robot-01")["motor_control_enabled_by_pet"] is False
    finally:
        state.enabled = False
        await pet.close()


async def test_object_labeled_jaw_grasp_and_release_integration_cycles(monkeypatch):
    """DRX-1302: key/candy object trials bind jaw ADC samples and grasp/release steps."""
    import asyncio
    import hashlib
    import runpy

    from desk_robot.controller import OperationError
    from desk_robot.grasp_feedback import (
        GraspLimitation,
        await_commanded_jaw_target,
        await_commanded_lift_target,
        guarded_grasp,
        verify_grasp_hold,
    )

    root = Path(__file__).resolve().parents[1]
    cal_tool = runpy.run_path(str(root / "scripts/calibrate_jaw_fsr.py"))
    trial_tool = runpy.run_path(str(root / "scripts/check_trials.py"))

    real_sleep = asyncio.sleep
    clock_s = 100.0

    async def instant(seconds):
        nonlocal clock_s
        clock_s += seconds
        await real_sleep(0)

    from types import SimpleNamespace

    monkeypatch.setattr("desk_robot.grasp_feedback.asyncio.sleep", instant)
    monkeypatch.setattr(
        "desk_robot.grasp_feedback.time", SimpleNamespace(monotonic=lambda: clock_s),
    )
    monkeypatch.setattr("desk_robot.grasp_feedback.continuous_monotonic", lambda: clock_s)
    proposed = cal_tool["propose_force_limits"]({
        "free": [(120 + (i % 3), i + 1) for i in range(8)],
        "contact": [(720 + (i % 3), i + 9) for i in range(8)],
        "upper": [(2000 + (i % 3), i + 17) for i in range(8)],
    })
    assert proposed["manual_review_required"] is True
    assert proposed["physical_force_safety_qualified"] is False

    class JawCal:
        grip_open = 60
        grip_closed = 76
        grip_force_delta_raw = proposed["grip_force_delta_raw"]
        grip_force_limit_raw = proposed["grip_force_limit_raw"]
        grip_force_sign = proposed["grip_force_sign"]
        grip_step_deg = 4
        lift_down = 60
        lift_up = 90

    cal = JawCal()

    class ObjectTrialHead:
        def __init__(self, samples, *, release_settles=True, release_clear_adc=122):
            self.samples = iter(samples)
            self.seq = 0
            self.grip = cal.grip_open
            self.grip_target = cal.grip_open
            self.lift = cal.lift_down
            self.lift_target = cal.lift_down
            self.release_settles = release_settles
            self.release_clear_adc = release_clear_adc
            self.commands = []

        async def aux_status(self):
            nonlocal clock_s
            item = next(self.samples)
            if isinstance(item, dict):
                return item
            if isinstance(item, tuple):
                adc, self.seq, boot_id, age_ms = item
            else:
                self.seq += 1
                adc, boot_id, age_ms = item, 5103, 5
            clock_s += 0.005
            return {
                "robot_id": "robot-01",
                "force": {
                    "valid": True, "jaw_valid": True, "calibrated": False,
                    "jaw_seq": self.seq, "adc": [0, adc],
                    "jaw_age_ms": age_ms, "boot_id": boot_id,
                },
            }

        async def command(self, cmd: str):
            self.commands.append(cmd)
            verb, val = cmd.split()[0], int(cmd.split()[1])
            if verb == "grip":
                self.grip_target = val
                if val != cal.grip_open or self.release_settles:
                    self.grip = val
            elif verb == "lift":
                self.lift_target = val
                self.lift = val
            return {"ok": True, "robot_id": "robot-01", "reply": f"OK {verb} angle={val}"}

        async def health(self):
            return {
                "robot_id": "robot-01", "armed": True, "imu": {"boot_id": 5103},
                "servo": {
                    "attached": True, "position_source": "commanded",
                    "grip": self.grip, "grip_target": self.grip_target,
                    "lift": self.lift, "lift_target": self.lift_target,
                    "settled": self.grip == self.grip_target and self.lift == self.lift_target,
                },
            }

    for target_label, contact_adc in (("key", 730), ("wrapped_candy", 690)):
        # Sequence: baseline x2, angle-1 break, angle-2 contact x2, lift hold, post-release clear
        head = ObjectTrialHead([
            122,
            124,
            130,
            contact_adc,
            contact_adc + 5,
            contact_adc + 8,
            122,
        ])
        tactile = await guarded_grasp(head, cal, robot_id="robot-01", health=head.health)
        assert tactile["grasped"] is True
        assert tactile["physical_acceptance_pass"] is False

        await head.command(f"lift {cal.lift_up}")
        await await_commanded_lift_target(head.health, cal.lift_up)
        await verify_grasp_hold(head, cal, tactile, robot_id="robot-01")
        assert tactile["grasped"] is True

        await head.command(f"grip {cal.grip_open}")
        await await_commanded_jaw_target(head.health, cal.grip_open)
        post_release = await head.aux_status()
        assert next(head.samples, None) is None
        trial_record = {
            "target_label": target_label,
            "tactile": tactile,
            "commands": list(head.commands),
            "post_release_clear": (
                post_release["force"]["adc"][1] - tactile["baseline_raw"]
            ) < cal.grip_force_delta_raw,
            "physical_qualification_verified": False,
        }
        assert trial_record["post_release_clear"] is True
        assert trial_record["physical_qualification_verified"] is False
        assert f"grip {cal.grip_open}" in trial_record["commands"]

    # 1. Miss: no tactile contact across full closing sweep; safe relief opens jaw.
    miss_head = ObjectTrialHead([120, 125, 125, 130, 130, 132, 132, 135, 135, 138, 138])
    with pytest.raises(GraspLimitation, match="no confirmed tactile contact"):
        await guarded_grasp(miss_head, cal, robot_id="robot-01", health=miss_head.health)
    assert miss_head.commands[-1] == f"grip {cal.grip_open}"

    # 2. Slip during hold check: tactile contact drops below calibrated threshold.
    slip_head = ObjectTrialHead([122, 124, 720, 725, 125])
    slip_tactile = await guarded_grasp(slip_head, cal, robot_id="robot-01", health=slip_head.health)
    with pytest.raises(OperationError, match="object_lost"):
        await verify_grasp_hold(slip_head, cal, slip_tactile, robot_id="robot-01")
    assert slip_tactile["grasped"] is False

    # 3. Incomplete release: jaw target never settles at grip_open.
    stuck_head = ObjectTrialHead([122, 124, 720, 725], release_settles=False)
    await guarded_grasp(stuck_head, cal, robot_id="robot-01", health=stuck_head.health)
    await stuck_head.command(f"lift {cal.lift_down}")
    await stuck_head.command(f"grip {cal.grip_open}")
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await await_commanded_jaw_target(stuck_head.health, cal.grip_open)

    # 4. Interrupted capture: stale/expired jaw sample (>=500 ms) fails closed.
    stale_head = ObjectTrialHead([(122, 1, 5103, 500)])
    with pytest.raises(OperationError, match="Fresh force feedback required") as exc_info:
        await guarded_grasp(stale_head, cal, robot_id="robot-01", health=stale_head.health)
    assert isinstance(exc_info.value.__cause__, ValueError)
    assert "stale ADS1115 gripper sample" in str(exc_info.value.__cause__)

    # 5. Tampered-pass defense: valid 10/10 CSV rows with mismatched manifest digest or
    # placeholder reviewer cannot claim A5/DRR-044 readiness (nor can IMU handling_tilt alone).
    base_rows = []
    for category, desc in (("key", "brass house key"), ("candy", "wrapped hard candy")):
        for trial_idx in range(1, 11):
            row = {
                "robot_id": "robot-01", "category": category, "trial": str(trial_idx),
                "object_description": desc, "date": "2026-11-28",
                "firmware": "body-abc123", "calibration": "jaw-cal-1", "assembly_id": "unit-1",
                "placed_under_control": "true", "assisted": "false",
                "mass_g": "12.5", "lift_mm": "15.0", "hold_seconds": "4.0",
            }
            if category == "key":
                row["flat_start"] = "true"
            base_rows.append(row)
    tampered_manifest = {
        "run_id": "run-1", "commit_sha": "a" * 40, "robot_id": "robot-01",
        "assembly_id": "unit-1", "firmware": "body-abc123", "calibration": "jaw-cal-1",
        "calibration_sha": "b" * 40, "objective_evidence_path": "evidence/a5",
        "reviewer": "Alice", "acceptance_state": "bench_passed",
        "trials_csv_sha256": hashlib.sha256(b"tampered").hexdigest(),
    }
    with pytest.raises(ValueError, match="trials_csv_sha256 disagrees"):
        trial_tool["summarize"](
            base_rows, "robot-01", run_manifest=tampered_manifest,
            csv_sha256=hashlib.sha256(b"actual-csv").hexdigest(),
        )



@pytest.mark.parametrize(("rest", "current", "rate", "mutation", "possible"), [
    (16384, (0, 0, 16384), 0, "", True),
    *[(16384, (0, 0, 16384), 0, case, True) for case in (
        "return_replay", "return_stale", "return_tilt", "return_boot",
        "return_missing", "return_far", "return_touch",
    )],
    (-16384, (0, 0, -16384), 0, "", True),
    (16384, (0, 0, -16384), 0, "", False),
    (16384, (12000, 0, 16384), 0, "", False),
    (16384, (0, 0, 32767), 0, "", False),
    (16384, (0, 0, 16384), 10000, "", False),
    (16384, (0, 0, 16384), 0, "replay", False),
    (16384, (0, 0, 16384), 0, "reboot", False),
    (16384, (0, 0, 16384), 0, "missing", False),
])
async def test_current_mount_pose_qualifies_context_without_suppressing_stop(
    tmp_path, fleet, monkeypatch, rest, current, rate, mutation, possible,
):
    settings = fleet
    settings.mode = "hardware"
    rid = "robot-01"
    memory = MemoryStore(tmp_path, [robot.id for robot in settings.robots])
    stopped = []

    async def stop(robot_id):
        stopped.append(robot_id)

    frame = status()

    async def read():
        return frame

    pet = PetController(
        settings, {rid: SimpleNamespace(status=read)},
        Conversation(settings, NoneChat(), SimulatedSpeaker(), memory=memory),
        memory, NoneVision(), on_local_fault=stop,
    )
    events = []
    monkeypatch.setattr(pet, "_notify_sensor", lambda _, kind, **kw: events.append(kind))
    state = pet.states[rid]
    state.enabled, state.generation, state.quiet = True, 3, True
    try:
        for _ in range(9):
            frame = dict(status(acc=(0, 0, rest)), robot_id=rid,
                         safety={"required": True, "ready": True, "fault": "none"})
            await pet._touch_from_body(rid, 3)
        assert state.handling_gate.reference is not None
        if mutation != "replay":
            frame = dict(status(acc=current, gyro=(rate, 0, 0)), robot_id=rid)
        if mutation == "reboot":
            frame["imu"]["boot_id"] += 1
        if mutation == "missing":
            del frame["imu"]["gyro"]
        frame["safety"] = {"required": True, "ready": False, "fault": "floor_out_of_range"}
        frame["ranges"] = {"valid_mask": 31, "age_ms": [10] * 5, "mm": [220] * 5}
        await pet._touch_from_body(rid, 3)
        assert stopped == [rid]
        assert (state.lift_reference is not None) is possible
        if possible:
            if mutation == "return_touch":
                frame = dict(status(), robot_id=rid,
                             safety={"required": True, "ready": False, "fault": "touch_active"})
                await pet._touch_from_body(rid, 3)
            if mutation != "return_replay":
                frame = dict(status(acc=(0, 0, rest)), robot_id=rid)
            if mutation == "return_stale":
                frame["imu"]["age_ms"] = 201
            if mutation == "return_tilt":
                frame["imu"]["acc"] = [16384, 0, 0]
            if mutation == "return_boot":
                frame["imu"]["boot_id"] += 1
            if mutation == "return_missing":
                del frame["imu"]
            frame["safety"] = {"required": True, "ready": True, "fault": "none"}
            distance = 220 if mutation == "return_far" else 40
            frame["ranges"] = {"valid_mask": 31, "age_ms": [10] * 5, "mm": [distance] * 5}
            await pet._touch_from_body(rid, 3)
            await pet._touch_from_body(rid, 3)
            assert events.count("stable_putdown") == int(mutation in ("", "return_touch"))
    finally:
        state.enabled = False
        await pet.close()


@pytest.mark.parametrize("mixed", [False, True])
async def test_continuous_shake_has_one_social_edge_and_no_false_baseline(
    tmp_path, fleet, monkeypatch, mixed,
):
    settings = fleet
    settings.mode = "hardware"
    rid = "robot-01"
    memory = MemoryStore(tmp_path, [rid])
    speaker = SimulatedSpeaker()
    pet = PetController(
        settings, {}, Conversation(settings, NoneChat(), speaker, memory=memory),
        memory, NoneVision(),
    )
    retired, cues = [], []
    pet.spatial = SimpleNamespace(invalidate_robot=lambda _, reason: retired.append(reason))
    state = pet.states[rid]
    state.enabled, state.generation, state.quiet = True, 3, True
    monkeypatch.setattr(PetController, "_observation_age_s", staticmethod(lambda *a, **kw: 0))
    monkeypatch.setattr(pet, "_consider_speech", lambda _, change, *a, **kw: cues.append(change.kind))
    try:
        for i in range(8):
            acc = (5604 * (-1) ** i, 0, 15396) if mixed else (0, 0, 16384)
            await pet._observe_imu(rid, 3, status(acc=acc), received_at=100 + i * .15)
        assert (state.handling_gate.reference is None) is mixed
        for i in range(50):
            frame = status(acc=(0, 0, 26000), gyro=(16500, 0, 0))
            await pet._observe_imu(rid, 3, frame, received_at=102 + i * .15)
        assert state.handling_events == memory.count(rid) == int(not mixed)
        assert cues == ([] if mixed else ["handling_shake"])
        assert len(retired) == (0 if mixed else 49)
        assert not speaker.spoken
    finally:
        state.enabled = False
        await pet.close()


@pytest.mark.parametrize("error_type", [None, TimeoutError, RuntimeError])
async def test_body_poll_keeps_handling_evidence_without_speech_after_failed_cleanup(
    tmp_path, fleet, monkeypatch, error_type,
):
    from desk_robot import attention as attention_module
    from desk_robot import pet as pet_module
    from desk_robot.attention import AttentionLedger

    fleet.mode = "hardware"
    fleet.fleet_text_sharing_enabled = False
    rid = "robot-01"
    robot_ids = [robot.id for robot in fleet.robots]
    memory = MemoryStore(tmp_path, robot_ids)
    speaker = SimulatedSpeaker()
    cleanup_error = error_type("speaker release unconfirmed") if error_type else None
    ownership, offered = [], []
    now = pet_module.time.monotonic()

    async def on_local_fault(robot_id):
        ownership.append(("motion-stop", robot_id))

    async def cancel_speech(robot_id):
        ownership.append(("speech-cancel", robot_id))
        if cleanup_error is not None:
            raise cleanup_error

    def packet(acc=(0, 0, 16384), *, bumps=0):
        return dict(status(acc=acc), robot_id=rid, extras={
            "mask": 1, "bumps": bumps, "reed_count": 0, "pir_count": 0,
            "bumper": bool(bumps), "reed": False, "pir": False,
        })

    async def read_body():
        nonlocal now
        now += 0.05
        return frame

    monkeypatch.setattr(pet_module, "time", SimpleNamespace(
        monotonic=lambda: now, time=pet_module.time.time,
    ))
    monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: now)
    monkeypatch.setattr(attention_module, "continuous_monotonic", lambda: now)
    conversation = Conversation(fleet, NoneChat(), speaker, memory=memory)
    pet = PetController(
        fleet, {rid: SimpleNamespace(status=read_body)},
        conversation, memory, NoneVision(), on_local_fault=on_local_fault,
    )
    pet.attention = AttentionLedger(robot_ids)
    pet.attention.begin_topic(rid, "Holding a conversation", now, continuous_at=now)
    state = pet.states[rid]
    state.enabled, state.generation = True, 3
    monkeypatch.setattr(
        pet, "_consider_speech", lambda _, change, *a, **kw: offered.append(change.kind),
    )
    try:
        for _ in range(8):
            frame = packet()
            await pet._touch_from_body(rid, 3)
        frame = packet((12551, 0, 10531))
        await pet._touch_from_body(rid, 3)
        assert memory.recent(rid) == [] and offered == []
        frame = packet((12551, 0, 10531), bumps=1)
        with monkeypatch.context() as patch:
            patch.setattr(pet, "_cancel_speech", cancel_speech)
            if error_type is None:
                await pet._touch_from_body(rid, 3)
            else:
                with pytest.raises(error_type) as caught:
                    await pet._touch_from_body(rid, 3)
                assert caught.value is cleanup_error
        assert ownership == [("motion-stop", rid), ("speech-cancel", rid)]
        records = memory.recent(rid)
        assert {item.kind for item in records} == {"bumper", "handling_tilt"}
        assert all(item.source_robot == rid and item.witnessed is True for item in records)
        cue, = pet.attention.timeline(rid, now, now_continuous=now)
        assert "handling_tilt" in cue["content"] and "bumper" in cue["content"]
        assert cue["motor_authorized"] is False and speaker.spoken == []
        assert offered == (["handling_tilt"] if error_type is None else [])
    finally:
        try:
            await pet.close()
        finally:
            conversation.memory_admission.close()
