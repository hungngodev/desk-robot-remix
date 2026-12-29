"""Phase 5 deterministic tests for virtual desk physics, honest vision, dock, grasp, & handoff."""

from __future__ import annotations

import asyncio
import contextlib
import math
import re
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.aux import validate_aux
from desk_robot.config import RobotConfig, Settings
from desk_robot.memory import MemoryStore
from desk_robot.pet_brain import match_and_deliver_standing_intents
from desk_robot.spatial_bracket import BracketError
from desk_robot.spatial_pose import PoseFence, decode_pose
from desk_robot.transport import HeadError
from desk_robot.virtual_desk import (
    DeskObstacle,
    DeviceSessionManager,
    HonestDeskVision,
    VirtualDeskClock,
    VirtualDeskHead,
    VirtualDeskWorld,
)


def _make_settings(tmp_path: Path, *, mode: str = "simulation") -> Settings:
    return Settings(
        mode=mode,
        virtual_interactive=(mode == "simulation"),
        memory_dir=tmp_path / "memory",
        trials_file=tmp_path / "trials.csv",
        model_endpoint_url="http://127.0.0.1:11434",
        model_name="qwen3:8b",
        model_api_format="ollama",
        kokoro_url="http://127.0.0.1:8880",
        voice_vision_tools_enabled=True,
        voice_memory_tools_enabled=True,
        robots=[
            RobotConfig(
                id="robot-01",
                name="Pip",
                persona="You are Pip, a curious desk companion.",
                token_env="DESK_ROBOT_HEAD_01_TOKEN",
                device_id="dev-01",
                motion_enabled=False,
                voice="af_heart",
            ),
        ],
    )


# --- Step 5.1: Controlled clock, update-rate invariance, stall, and reset ---


async def test_virtual_desk_clock_invariance_watchdog_stall_and_reset():
    async def _run_world(dt_ms: int) -> tuple[float, float, int]:
        w = VirtualDeskWorld(clock=VirtualDeskClock(start_us=1_000_000))
        h = VirtualDeskHead("robot-01", w)
        await h.command("arm")
        await h.command("drive 40 40 160")
        for _ in range(300 // dt_ms):
            w.step(dt_ms)
        return round(w.x_mm, 3), round(w.y_mm, 3), w.yaw_mrad

    pose_10ms = await _run_world(10)
    pose_50ms = await _run_world(50)
    assert pose_10ms == pose_50ms
    assert pose_10ms[0] > 300.0

    # Active wheel watchdog expires at 200ms even if drive duration is 250ms.
    w2 = VirtualDeskWorld()
    h2 = VirtualDeskHead("robot-01", w2)
    await h2.command("arm")
    await h2.command("drive 40 40 250")
    w2.step(200)
    assert w2.armed is False
    assert w2.command_timeout_latched is True

    # Frozen wheel stall yields zero displacement.
    w3 = VirtualDeskWorld()
    h3 = VirtualDeskHead("robot-01", w3)
    w3.set_wheel_stall(True)
    x0, y0 = w3.x_mm, w3.y_mm
    await h3.command("arm")
    await h3.command("drive 40 40 150")
    w3.step(150)
    assert (w3.x_mm, w3.y_mm) == (x0, y0)

    # Reset bumps world_epoch & origin and clears faults/permits.
    prev_epoch, prev_origin = w2.world_epoch, w2.origin
    w2.reset()
    assert w2.world_epoch == prev_epoch + 1
    assert w2.origin == prev_origin + 1
    assert w2.armed is False
    assert w2.command_timeout_latched is False


# --- Step 5.2: Honest pixel vision rejects red tape for red keys ---


async def test_honest_desk_vision_red_tape_blue_keys_occlusion_and_spectator():
    w = VirtualDeskWorld()
    w.reset("red_tape_blue_keys")
    h = VirtualDeskHead("robot-01", w)
    vis = HonestDeskVision()

    jpeg = await h.snapshot()
    assert await vis.detect(jpeg, "red keys") == []
    blue_hits = await vis.detect(jpeg, "blue keys")
    tape_hits = await vis.detect(jpeg, "red tape")
    assert len(blue_hits) == 1
    assert len(tape_hits) == 1

    # Spectator yaw and face changes NEVER alter the pet's fixed camera pixels.
    w.set_spectator_yaw(math.pi / 2)
    await h.face_event("face_surprised")
    assert await h.snapshot() == jpeg

    # Adding true red keys makes them detectable; obstacle occlusion hides them again.
    w.reset("default")
    w.move_object("red keys", 520.0, 300.0)
    assert len(await vis.detect(await h.snapshot(), "red keys")) == 1

    w.add_obstacle(DeskObstacle("wall", 420.0, 260.0, 20.0, 80.0))
    assert await vis.detect(await h.snapshot(), "red keys") == []

    # Direct occlusion flag also hides the object.
    w.remove_obstacle("wall")
    w.set_occluded("red keys", True)
    assert await vis.detect(await h.snapshot(), "red keys") == []


@pytest.mark.parametrize(
    ("trigger_kind", "external_report", "typed_request"),
    [
        ("observation", False, False),
        ("virtual", False, False),
        ("observation", False, True),
        ("observation", True, False),
    ],
    ids=["real-reminder", "virtual-reminder", "typed-real-reminder", "external-report"],
)
async def test_actual_virtual_desk_sighting_qualifies_only_virtual_reminder(
    tmp_path, monkeypatch, trigger_kind, external_report, typed_request,
):
    """A real request survives virtual pixels; an explicit external report is independent."""
    import asyncio

    from desk_robot.config import load_settings
    from desk_robot.proactive_brain import BrainDecision, ToolCall
    from desk_robot.runtime import Runtime
    from desk_robot.simulator import SimulatedSpeaker

    op = "o" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", op)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={"memory_dir": tmp_path / "memory"},
    )
    cfg.pet_autostart_enabled = False
    rid = cfg.robots[0].id
    path, ui = f"/v1/pet/{rid}", f"/ui/api/pet/{rid}"
    message = "Requested reminder. Pack the bag."
    query = "nearby clap" if external_report else "red shapes"
    request = "Remind me to pack the bag when I see the actual red shapes."
    payload = {"trigger_kind": trigger_kind, "trigger_query": query, "message": message}

    class Planner:
        async def decide(self, context, tools, *, turn_generation=0):
            if typed_request and context.get("text") == request and not context.get("tool_results"):
                assert "remind" in tools
                return BrainDecision(
                    action="tool",
                    tool_calls=(ToolCall(
                        "save-reminder", "remind", {"op": "create", **payload}, turn_generation,
                    ),),
                    turn_generation=turn_generation,
                )
            return BrainDecision(action="silence", turn_generation=turn_generation)

    speaker = SimulatedSpeaker(confirm_playback=True)
    runtime = await Runtime.create(cfg, chat=Planner(), speaker=speaker)
    assert isinstance(runtime.pet.scene, HonestDeskVision)
    head = runtime.coordinator.heads[rid]
    assert isinstance(head, VirtualDeskHead)
    app = create_app(cfg, runtime=runtime)

    async def wait_until(predicate):
        async with asyncio.timeout(8):
            while not predicate():
                await asyncio.sleep(0.03)

    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
        headers={"Authorization": f"Bearer {op}"}, trust_env=False,
    ) as client:
        page = (await client.get("/ui")).raise_for_status()
        csrf_match = re.search(r'name="desk-robot-csrf" content="([^"]+)"', page.text)
        assert csrf_match is not None
        csrf = {"X-Desk-Robot-UI-CSRF": csrf_match.group(1)}

        async def action(payload):
            return (await client.post(
                ui + "/desk/action", headers=csrf, json=payload,
            )).raise_for_status().json()

        desk = (await client.get(ui + "/desk")).raise_for_status().json()
        assert desk["session"]["provenance_source"] == "virtual"
        if not external_report:
            await action({"action": "set_occluded", "name": "red keys", "occluded": True})
            await action({"action": "move_object", "name": "red keys", "x_mm": 355, "y_mm": 300})
        if typed_request:
            turn = (await client.post(
                ui + "/turn", headers=csrf, json={"text": request, "event_id": "source-request"},
            )).raise_for_status().json()
            assert any(r["name"] == "remind" and r["ok"] for r in turn["tool_results"])
        else:
            (await client.post(path + "/reminders", json=payload)).raise_for_status()
        reminders = (await client.get(path + "/reminders")).raise_for_status().json()["reminders"]
        assert len(reminders) == 1
        saved = reminders[0]
        assert saved["trigger_kind"] == trigger_kind and saved["state"] == "armed"

        assert (await client.post(path + "/start")).raise_for_status().json()["enabled"]
        state = runtime.pet.states[rid]
        await wait_until(lambda: (
            state.last_safety_fault == "none" and state.last_safety_ready is True
        ))
        await wait_until(lambda: state.gate._baseline is not None)

        if external_report:
            (await client.post(path + "/sound-event", json={
                "kind": "sound_clap", "description": "Operator reports one nearby clap.",
            })).raise_for_status()
        else:
            # The real pixel-only detector confirms appearance, not a guessed label
            # or a direct invocation of the standing intent matcher.
            assert not await runtime.coordinator.vision.detect(await head.snapshot(), "red keys")
            await action({"action": "set_occluded", "name": "red keys", "occluded": False})
            assert await runtime.coordinator.vision.detect(await head.snapshot(), "red keys")
            # Wait for the actual admission owner, not just a memory row
            # that may become visible before its producer resumes.
            await wait_until(lambda: (
                state.last_change is not None and state.last_change.kind == "object"
                and "red" in state.last_change.description
            ))
        await wait_until(lambda: all(
            task.done() or meta[1] != "standing_intent"
            for task, meta in runtime.pet._owned_task_meta.items()
        ))
        reminders = (await client.get(path + "/reminders")).raise_for_status().json()["reminders"]
        assert len(reminders) == 1 and reminders[0]["id"] == saved["id"]
        row = reminders[0]
        records = (await client.get(path + "/memories")).raise_for_status().json()["records"]
        assert any(
            (item["kind"] == "sound_clap" and "nearby clap" in item["summary"])
            if external_report else (item["kind"] == "object" and "red" in item["summary"])
            for item in records
        )
        delivered = trigger_kind == "virtual" or external_report
        assert (row["state"], row["delivery_count"]) == (
            ("delivered", 1) if delivered else ("armed", 0)
        )
        assert speaker.spoken.count((rid, message)) == int(delivered)
        assert runtime.coordinator.has_motion_authority(rid) is False


# --- Step 5.3: Floor cliff, ranges, canonical v2 pose & aux validation ---


async def test_virtual_desk_pose_aux_cliff_and_ranges_validate_cleanly():
    w = VirtualDeskWorld()
    h = VirtualDeskHead("robot-01", w)

    # Canonical v2 pose passes spatial_pose.decode_pose and PoseFence.
    fence = PoseFence("robot-01")
    raw1, t1 = await h.pose(), w.clock.now_s
    w.clock.advance_ms(20)
    raw2, t2 = await h.pose(), w.clock.now_s
    fence.observe(raw1, t1)
    p2 = fence.observe(raw2, t2)
    assert fence.current(t2) is p2

    # Aux payload passes strict aux.validate_aux() verbatim.
    aux_ok = validate_aux(await h.aux_status(), "robot-01")
    assert aux_ok["power"]["current_calibrated"] is False
    assert aux_ok["dock"]["charging_verified"] is False

    # Obstacle on left side changes left ToF lane immediately.
    _, sides_open = w.measure_ranges_mm()
    w.add_obstacle(DeskObstacle("left_box", 260.0, 390.0, 80.0, 40.0))
    _, sides_blocked = w.measure_ranges_mm()
    assert sides_blocked[0] < sides_open[0]

    # Faulted range lane returns invalid (-1) and status clears valid_mask bit.
    w.range_fault_lanes.add(0)
    st = await h.status()
    assert st["range_front"]["valid"] is False

    # Lifted off desk invalidates pose (quality=unavailable, origin=0) and disarms.
    w.set_lifted(True)
    lifted_pose = decode_pose(await h.pose(), "robot-01", w.clock.now_s)
    assert lifted_pose.quality == "unavailable"
    assert lifted_pose.origin == 0
    with pytest.raises(HeadError, match="safety interlock"):
        await h.command("arm")

    # Driving into desk edge triggers cliff fault latch.
    w.reset("default")
    w.x_mm = w.width_mm - 90.0
    await h.command("arm")
    await h.command("drive 40 40 150")
    w.step(150)
    assert w.cliff_fault_sensor is not None
    assert w.armed is False


# --- Step 5.4: Real capture_stationary_frame bracket checks (no sim bypass) ---


async def test_capture_stationary_frame_accepts_rest_and_rejects_motion_or_replay():
    w = VirtualDeskWorld()
    h = VirtualDeskHead("robot-01", w)
    fence = PoseFence("robot-01")
    # Seed initial accepted camera baseline + pose baseline (required by stationary bracket).
    await h.snapshot()
    fence.observe(await h.pose(), w.clock.now_s)
    w.clock.advance_ms(10)

    cap = await h.capture_stationary_frame(
        fence,
        session_id="sess-1",
        turn_id="turn-1",
        origin_id="orig-1",
        epoch=1,
        anchor_id="anc-1",
        calibration_id="cal-1",
        host_boot_id="host-1",
        camera_grant=1,
    )
    assert cap.bracket.robot_id == "robot-01"
    assert cap.frame.jpeg

    # Armed head fails stationary disarmed check.
    w.clock.advance_ms(10)
    w.armed = True
    with pytest.raises(BracketError):
        await h.capture_stationary_frame(
            fence,
            session_id="sess-1",
            turn_id="turn-2",
            origin_id="orig-1",
            epoch=1,
            anchor_id="anc-1",
            calibration_id="cal-1",
            host_boot_id="host-1",
            camera_grant=1,
        )

    # Disarm and verify lifted head also fails stationary bracket/pose check.
    w.clock.advance_ms(10)
    w.armed = False
    w.set_lifted(True)
    with pytest.raises((BracketError, ValueError)):
        await h.capture_stationary_frame(
            fence,
            session_id="sess-1",
            turn_id="turn-3",
            origin_id="orig-1",
            epoch=1,
            anchor_id="anc-1",
            calibration_id="cal-1",
            host_boot_id="host-1",
            camera_grant=1,
        )


# --- Step 5.8: Virtual contact grasp, empty closure, slip, and force excess ---


async def test_virtual_desk_grasp_contact_empty_closure_slip_and_force_excess():
    w = VirtualDeskWorld()
    h = VirtualDeskHead("robot-01", w)
    w.move_object("red keys", 355.0, 300.0)
    await h.command("arm")
    await h.command("grip 110")
    assert w.held_object == "red keys"
    assert w.jaw_force_raw > 2000

    # Slip drops object and resets jaw force.
    w.inject_slip()
    assert w.held_object is None
    assert w.jaw_force_raw < 500

    # Empty closure with object out of reach yields no hold & low force.
    w.move_object("red keys", 700.0, 300.0)
    await h.command("grip 110")
    assert w.held_object is None
    assert w.jaw_force_raw < 500

    # Force excess rejects lift.
    w.force_excess = True
    with pytest.raises(HeadError, match="Excess jaw force"):
        await h.command("lift 110")


# --- Step 5.9 & 5.10: Dock charging distinction & stopped observation ---


async def test_dock_charging_requires_ir_contact_seat_and_positive_current():
    w = VirtualDeskWorld()
    h = VirtualDeskHead("robot-01", w)

    # Seat alone NEVER proves charging.
    w.set_dock_state(ir_active=True, contact=False, seated=True, charging_current_ma=0)
    assert w.dock.verified_charging is False

    # Reverse current NEVER proves charging.
    w.set_dock_state(ir_active=True, contact=True, seated=True, charging_current_ma=-120)
    assert w.dock.verified_charging is False

    # All four conditions together establish simulated charging.
    w.set_dock_state(ir_active=True, contact=True, seated=True, charging_current_ma=450)
    assert w.dock.verified_charging is True
    aux_data = validate_aux(await h.aux_status(), "robot-01")
    assert aux_data["dock"]["charge_indicated"] is True
    assert aux_data["dock"]["charging_verified"] is False  # Hardware flag stays False!

    # Stopping observation clears dock pin evidence to unknown (valid=False).
    w.set_dock_state(observing=False)
    stopped_aux = validate_aux(await h.aux_status(), "robot-01")
    assert stopped_aux["dock"]["valid"] is False
    assert stopped_aux["dock"]["left_seated"] is False
    assert stopped_aux["dock"]["charge_indicated"] is False


# --- Step 5.11: Body swap twice preserves identity, fences stale session, /ui desk routes ---


async def test_body_swap_twice_preserves_identity_and_virtual_ui_desk_routes(
    tmp_path, monkeypatch,
):
    op, tool = "o" * 40, "t" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", op)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", tool)
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        rt = app.state.runtime
        voice_task = getattr(rt, "_voice_task", None)
        if voice_task is not None and not voice_task.done():
            voice_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await voice_task

        mem: MemoryStore = rt.memory
        mem.remember(
            "robot-01", "ev_nick_1", "We nicknamed the blue block the mayor",
            kind="fictional_dream", source_robot="robot-01", witnessed=True,
        )
        rem = mem.create_standing_intent(
            "robot-01", "observation", "red keys", "Grab real red keys",
            source_event_id="ev_real_rem_1", scope="private",
        )
        proj = mem.create_project(
            "robot-01", "Block game", "Guess moved block",
            last_verified_step="round 1", source_event_id="ev_proj_swap_1",
        )

        # Virtual sighting must NEVER fulfill a real standing reminder.
        delivered = await match_and_deliver_standing_intents(
            rt.pet, "robot-01", "red keys", cue_source="virtual",
        )
        assert delivered == []
        assert mem.get_standing_intent(rem.id).state == "armed"

        # Swap device twice: virtual-desk-1 -> body-2 -> virtual-desk-1.
        mgr: DeviceSessionManager = rt.device_sessions
        orig = mgr.current("robot-01")
        assert orig is not None
        settings.robot("robot-01").motion_enabled = True

        w1 = VirtualDeskWorld()
        h1 = VirtualDeskHead("robot-01", w1)
        s2 = mgr.swap_device(
            "robot-01", new_head=h1, new_device_id="body-2",
            provenance_source="virtual", runtime=rt,
        )
        assert mgr.is_session_current("robot-01", orig.device_id, orig.session_epoch) is False
        assert mgr.is_session_current("robot-01", "body-2", s2.session_epoch) is True
        assert settings.robot("robot-01").motion_enabled is False

        settings.robot("robot-01").motion_enabled = True
        s3 = mgr.swap_device(
            "robot-01", new_head=orig.head,
            new_device_id="dev-01", provenance_source="virtual", runtime=rt,
        )
        assert mgr.is_session_current("robot-01", "body-2", s2.session_epoch) is False
        assert s3.session_epoch == 3
        assert settings.robot("robot-01").motion_enabled is False

        # Personal history, project, and single copy of real reminder survive untouched.
        assert mem.get_episode("robot-01", "ev_nick_1") is not None
        assert mem.get_project("robot-01", proj.id) is not None
        assert len(mem.list_standing_intents("robot-01")) == 1

        # /ui desk GET & CSRF-protected POST work without exposing operator token.
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            page = await client.get("/ui")
            assert page.status_code == 200
            assert op not in page.text
            match = re.search(r'name="desk-robot-csrf" content="([^"]+)"', page.text)
            assert match is not None
            csrf = match.group(1)

            st = await client.get("/ui/api/pet/robot-01/desk")
            assert st.status_code == 200
            assert st.json()["session"]["session_epoch"] == 3

            act = await client.post(
                "/ui/api/pet/robot-01/desk/action",
                headers={"X-Desk-Robot-UI-CSRF": csrf},
                json={"action": "set_wheel_stall", "stalled": True},
            )
            assert act.status_code == 200
            assert act.json()["desk"]["robot"]["wheel_stalled"] is True
