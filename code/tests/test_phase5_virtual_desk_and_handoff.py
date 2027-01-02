"""Phase 5 deterministic tests for virtual desk physics, honest vision, dock, grasp, & handoff."""

from __future__ import annotations

import base64
import math
import re
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.aux import validate_aux
from desk_robot.config import RobotConfig, Settings
from desk_robot.object_detector import select_unique_detection
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
from desk_robot.spatial_bracket import BracketError
from desk_robot.spatial_pose import PoseFence, decode_pose
from desk_robot.transport import HeadError
from desk_robot.virtual_desk import (
    DeskObstacle,
    HonestDeskVision,
    VirtualDeskClock,
    VirtualDeskHead,
    VirtualDeskWorld,
)
from standing_cue_fixture import match_stored_standing_cue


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
    assert select_unique_detection(blue_hits, "blue keys", 320, 240, 0.85)[0] == "camera_seen"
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


@pytest.mark.parametrize("change", ["reference", "dim", "partial", "hidden", "block"])
async def test_partial_key_cannot_ground_a_nonexistent_block(change):
    from io import BytesIO

    from desk_robot.virtual_desk import DeskObject, ground_desk_view
    from desk_robot.virtual_media import VirtualMediaHub
    from PIL import Image

    world = VirtualDeskWorld()
    world.reset("default")
    visible = Image.open(BytesIO(world.render_pet_camera())).convert("RGB")
    world.set_occluded("red keys", True)
    hidden = Image.open(BytesIO(world.render_pet_camera())).convert("RGB")
    if change == "block":
        world.objects["red block"] = DeskObject("red block", 622, 282, (235, 25, 25), "block")
        visible = Image.open(BytesIO(world.render_pet_camera())).convert("RGB")
    elif change == "partial":
        box = (140, 110, 162, 128)
        visible.paste(hidden.crop(box), box)
    elif change == "hidden":
        visible = hidden
    elif change == "dim":
        visible = visible.point(lambda x: round(x * 0.9))

    data = BytesIO()
    visible.save(data, "JPEG", quality=95)
    hub = VirtualMediaHub(["robot-01"])
    frame = hub.record_desk_view("robot-01", data.getvalue(), hub.desk_epoch("robot-01"))
    assert frame.source == "virtual_desk" and frame.jpeg_bytes == data.getvalue()
    with Image.open(BytesIO(frame.jpeg_bytes)) as pixels:
        full = change in {"reference", "dim"}
        for x, present in ((154, full), (166, full or change == "partial")):
            red, green, blue = pixels.getpixel((x, 119))
            assert (red - max(green, blue) > 100) == present
        red, green, blue = pixels.getpixel((115, 119))
        assert blue - max(red, green) > 100
        if change == "block":
            for x in range(163, 172):
                for y in range(99, 108):
                    red, green, blue = pixels.getpixel((x, y))
                    assert red >= 160 and max(green, blue) <= 90

    vision = HonestDeskVision()
    survey, _ = await ground_desk_view(vision, frame, "")
    assert "blue key" in survey["visible_matches"]
    unsupported, match = await ground_desk_view(vision, frame, "spoon")
    assert unsupported["reason"] == "unsupported_label" and match is None
    key, subject = await ground_desk_view(vision, frame, "red key")
    if change != "partial":
        assert key["detected"] is full
        assert subject == ("red key" if full else None)
    block, evidence = await ground_desk_view(vision, frame, "red block")
    if change == "block":
        assert evidence == "red block", block
        (left, top, right, bottom), = block["boxes"]
        assert left <= 167 < right and top <= 103 < bottom
    else:
        assert evidence is None and not block["detected"], (survey, block, evidence)


def _block_view(world, scene):
    from io import BytesIO

    from PIL import Image

    world.set_occluded("blue block", scene != "genuine")
    render = world.render_pet_camera

    def pixels():
        with Image.open(BytesIO(render())) as source:
            image = source.convert("RGB")
        if scene == "partial":
            image.paste((245, 245, 245), (140, 110, 162, 128))
        out = BytesIO()
        image.save(out, "JPEG", quality=95)
        return out.getvalue()

    return pixels


@pytest.mark.parametrize("scene", ["genuine", "absent", "partial"])
async def test_preview_does_not_invent_a_block_destination(tmp_path, monkeypatch, scene):
    from test_phase7_virtual_sessions import _open_app, _set_env_tokens

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    async with _open_app(create_app(settings)) as (rt, client):
        head = rt.coordinator.heads["robot-01"]
        commands = head.commands.copy()
        seq = head.camera_identity[1]
        path = "/v1/robots/robot-01/pickup"
        headers = {"Authorization": f"Bearer {token}"}
        request = {
            "target": "key", "color": "blue",
            "destination": {"relation": "beside", "target": "block"},
        }
        with monkeypatch.context() as patch:
            patch.setattr(head.world, "render_pet_camera", _block_view(head.world, scene))
            response = await client.post(path + "/preview", headers=headers, json=request)
        assert response.status_code == 200
        pair = response.json()
        assert pair["frame_sequence"] == seq + 1
        assert pair["object"]["observed_label"] == "blue key"
        refused = await client.post(path, headers=headers, json={"target": "block"})
        assert refused.status_code == 422
        assert head.commands == commands and not rt.coordinator.jobs
        assert not rt.coordinator.has_motion_authority("robot-01")
        if scene == "genuine":
            assert pair["status"] == "both_visible"
            assert pair["landmark"]["observed_label"] == "blue block"
        else:
            assert pair["status"] == "unresolved", pair["landmark"]


@pytest.mark.parametrize("scene", ["genuine", "absent", "partial"])
async def test_reopened_block_recheck_needs_a_real_block(tmp_path, monkeypatch, scene):
    import time

    from test_phase7_virtual_sessions import _set_env_tokens
    from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls
    from test_project_week import (
        _activity_prompt,
        _look_call,
        _measure_activity,
        _observation_trace,
        _record_view,
        _say,
    )

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    prompts = []

    def planner(request):
        context = _activity_prompt(request)
        rows = context.get("tool_results", [])
        if not rows:
            prompts.append(context)
            project, = context["active_projects"]
            call = _look_call()
            focus = project.get("observation", {}).get("label", "block")
            call["function"]["arguments"]["focus"] = focus
            return httpx.Response(200, json={"message": {"tool_calls": [call]}})
        if rows[-1]["name"] == "look" and rows[-1]["data"].get("detected"):
            project, = context["active_projects"]
            return _native_project_calls([_record_view(project, rows[-1]["call_id"])])
        return _say('{"action":"silence"}')

    traces = []
    saved = None
    for visit in range(2):
        async with _authorized_project_session(tmp_path, token, planner) as (rt, _, _, projects):
            if not visit:
                rt.memory.create_project("robot-01", "Desk journal")
            before, = await projects()
            if visit:
                assert before == saved
            head = rt.coordinator.heads["robot-01"]
            seq = head.camera_identity[1]
            with monkeypatch.context() as patch:
                patch.setattr(head.world, "render_pet_camera", _block_view(head.world, scene))
                start = time.time()
                *_, receipts = await _measure_activity(rt, desk=False)
                window = (start, time.time())
            assert head.camera_identity[1] == seq + 1
            assert len(prompts) == visit + 1
            assert receipts[0]["ok"] and receipts[0]["data"]["captured"]
            assert "detected" in receipts[0]["data"]
            saved, = await projects()
            traces.append(_observation_trace(
                prompts[visit], receipts, {before["id"]: before}, [saved], window,
            ))
    expected = ["blue block"] if scene == "genuine" else []
    assert traces[1]["confirmed_rechecks"] == expected, traces
    assert saved["observed_label"] == (expected[0] if expected else None)


async def test_same_color_neighbors_with_a_closed_ring_stay_distinct():
    world = VirtualDeskWorld()
    world.move_object("red keys", 510, 280)
    vision = HonestDeskVision()
    found = await vision.detect(world.render_pet_camera(), "red")
    assert sorted(d.observed_label for d in found) == ["red key", "red tape"]
    world.set_occluded("red keys", True)
    assert not await vision.detect(world.render_pet_camera(), "red key")


async def test_discovery_requires_one_new_visible_subject():
    world = VirtualDeskWorld()
    vision = HonestDeskVision()
    world.set_occluded("red keys", True)
    hidden = world.render_pet_camera()
    world.set_occluded("red keys", False)
    seen = world.render_pet_camera()
    change = await vision.compare(hidden, seen)
    assert (change.sighting, change.subject) == ("discovery", "red key")
    removed = await vision.compare(seen, hidden)
    assert (removed.sighting, removed.subject) == ("shape_change", "red shapes")
    world.move_object("red keys", 400, 300)
    moved = world.render_pet_camera()
    assert (await vision.compare(seen, moved)).subject == "red shapes"
    world.set_occluded("blue keys", True)
    assert (await vision.compare(hidden, world.render_pet_camera())).subject is None


@pytest.mark.parametrize(
    ("trigger_kind", "query", "typed_request"),
    [
        ("observation", "red shapes", False),
        ("virtual", "red shapes", False),
        ("virtual", "red keys", False),
        ("observation", "red shapes", True),
        ("observation", "nearby clap", False),
    ],
)
@pytest.mark.parametrize("backend", ["desk", "mujoco"])
async def test_actual_virtual_desk_sighting_qualifies_only_virtual_reminder(
    tmp_path, monkeypatch, trigger_kind, query, typed_request, backend,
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
    if backend == "mujoco":
        pytest.importorskip("mujoco")
    cfg.virtual_world = backend
    cfg.pet_autostart_enabled = False
    rid = cfg.robots[0].id
    path, ui = f"/v1/pet/{rid}", f"/ui/api/pet/{rid}"
    message = "Requested reminder. Pack the bag."
    external_report = query == "nearby clap"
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
                await asyncio.sleep(0)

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
            # Put the stimulus above the near blind strip on both cameras.
            await action({"action": "move_object", "name": "red keys", "x_mm": 410, "y_mm": 300})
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
            task.done() or meta[1] not in ("standing_intent", "standing_floor")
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
    assert st["ranges"]["valid_mask"] & 16 == 0

    # Lifted off desk invalidates pose (quality=unavailable, origin=0) and disarms.
    w.set_lifted(True)
    lifted_pose = decode_pose(await h.pose(), "robot-01", w.clock.now_s)
    assert lifted_pose.quality == "unavailable"
    assert lifted_pose.origin == 0
    with pytest.raises(HeadError, match="safety interlock"):
        await h.command("arm")

    # Driving into desk edge triggers cliff fault latch.
    w.reset("default")
    w.x_mm = w.width_mm - 85.05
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
    w.release_object()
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


@pytest.mark.parametrize("case", ["loaded", "empty", "slip", "replay"])
async def test_interactive_pickup_requires_live_jaw_contact(tmp_path, monkeypatch, case):
    import asyncio
    from types import SimpleNamespace

    from desk_robot import cli, controller, grasp_feedback

    settings = cli.load_settings(cli.ROOT / "config/virtual-pet.toml", overrides={
        "memory_dir": tmp_path / "memory", "trials_file": tmp_path / "empty.csv",
    })
    settings.virtual_world = "desk"
    pet, = settings.robots
    pet.motion_enabled = True
    heads = Runtime._build_heads(settings, None)
    head = heads[pet.id]
    world = head.world
    label = "red keys"
    world.objects = {label: world.objects[label]}
    origin = 383 if case == "empty" else 380
    world.move_object(label, origin, 300)
    app = controller.Coordinator(settings, heads, Runtime._build_vision(settings))
    clock = VirtualDeskClock()

    async def advance(seconds):
        clock.advance_us(max(1, round(seconds * 1_000_000)))
        await asyncio.sleep(0)

    monkeypatch.setattr(grasp_feedback, "time", SimpleNamespace(monotonic=lambda: clock.now_s))
    monkeypatch.setattr(grasp_feedback, "asyncio", SimpleNamespace(sleep=advance))
    command = head.command
    aux = head.aux_status
    closed = False

    async def move(action):
        nonlocal closed
        result = await command(action)
        if action.startswith("grip "):
            closed = action == "grip 110"
        if closed and case in {"empty", "slip"}:
            # A key sliding on the desk can mimic the expected lift in the image.
            if action == "lift 110":
                assert (world.held_object == label) == (case == "slip")
                world.move_object(label, 396, 300)
            if action == "lift 60":
                world.move_object(label, origin, 300)
        return result

    async def replay():
        sample = await aux()
        sample["force"]["jaw_seq"] = 1
        return sample

    monkeypatch.setattr(head, "command", move)
    if case == "replay":
        monkeypatch.setattr(head, "aux_status", replay)
    try:
        await app.operator_arm(pet.id)
        job = app.pickup(pet.id, "key")
        await app.tasks[job.id]
        if case == "loaded":
            assert job.state == "succeeded", job.error
            assert job.result["placed_visually_verified"]
            assert not job.result["physical_acceptance_pass"]
        else:
            assert job.state == "failed" and "jaw" in job.error, job.error
            assert not job.result or not job.result.get("placed_visually_verified")
            assert ("lift 110" in head.commands) == (case == "slip")
        assert not any(world.motor)
    finally:
        await app.close()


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
    settings.pet_autostart_enabled = False
    runtime = Runtime(settings, chat=SimulatedChat(), speaker=SimulatedSpeaker())
    app = create_app(settings, runtime=runtime)
    rid = "robot-01"
    ui = f"/ui/api/pet/{rid}"
    api = f"/v1/pet/{rid}"
    auth = {"Authorization": f"Bearer {op}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1",
        ) as client,
    ):
        page = await client.get("/ui")
        assert page.status_code == 200 and op not in page.text
        csrf = {"X-Desk-Robot-UI-CSRF": re.search(
            r'name="desk-robot-csrf" content="([^"]+)"', page.text,
        ).group(1)}

        async def get_json(path, headers=None):
            result = await client.get(path, headers=headers)
            assert result.status_code == 200, result.text
            return result.json()

        async def post_json(path, payload, headers=csrf):
            result = await client.post(path, headers=headers, json=payload)
            assert result.status_code == 200, result.text
            return result.json()

        async def action(action_name, **kwargs):
            return (await post_json(f"{ui}/desk/action", {"action": action_name, **kwargs}))["desk"]

        async def motion_on():
            await post_json(f"{ui}/permissions", {"motion_enabled": True})
            assert (await get_json(f"{ui}/state"))["motion_enabled"]

        await post_json(f"{api}/behavior", {
            "expected_revision": 0, "character": "Pip is playful with the mayor",
            "preferences": ["Speak briefly", "Keep the block game"],
        }, auth)
        reminder = await post_json(f"{api}/reminders", {
            "trigger_kind": "observation", "trigger_query": "red keys",
            "message": "Grab the real red keys", "source_event_id": "s14-real-reminder",
            "scope": "private",
        }, auth)
        memory = runtime.memory
        assert memory.remember(
            rid, "s14-mayor", "We nicknamed the blue block the mayor",
            kind="fictional_dream", source_robot=rid, witnessed=True,
        )
        game = memory.create_project(
            rid, "Block game", "Guess the moved mayor",
            last_verified_step="round 2", source_event_id="s14-project",
        )
        assert await match_stored_standing_cue(
            runtime.pet, rid, "red keys", cue_source="virtual",
        ) == []
        identity = await get_json(f"{api}/profile", auth)

        # The original game is edited through the ordinary owner UI.
        await action("move_object", name="blue block", x_mm=610, y_mm=155)
        await action("set_occluded", name="red keys", occluded=True)
        original = await action("add_obstacle", name="game-divider", x_mm=350, y_mm=360,
                                width_mm=45, height_mm=55)
        assert original["objects"]["blue block"]["x_mm"] == 610
        assert original["objects"]["red keys"]["occluded"] is True
        old_session = (await get_json(f"{ui}/desk"))["session"]
        old_head = runtime.device_sessions.current(rid).head
        saved_objects = {name: replace(obj) for name, obj in old_head.world.objects.items()}
        await post_json(f"{ui}/media/source", {"source": "virtual_desk"})
        media_epoch = (await get_json(f"{ui}/state"))["media"]["source_epoch"]
        old_frame = base64.b64encode(old_head.world.render_pet_camera()).decode("ascii")

        await motion_on()
        await action("set_wheel_stall", stalled=True)
        first = await action("swap_body")
        second_session = (await get_json(f"{ui}/desk"))["session"]
        assert first["robot"]["wheel_stalled"] is False
        assert second_session["session_epoch"] == old_session["session_epoch"] + 1
        assert not runtime.device_sessions.is_session_current(
            rid, old_session["device_id"], old_session["session_epoch"],
        )
        assert not (await get_json(f"{ui}/state"))["motion_enabled"]
        after_epoch = (await get_json(f"{ui}/state"))["media"]["source_epoch"]
        assert after_epoch > media_epoch
        late = await client.post(f"{ui}/media/frame", headers=csrf, json={
            "source": "webcam", "jpeg_base64": old_frame, "expected_epoch": media_epoch,
        })
        assert late.status_code == 422 and "Stale media source epoch" in late.text
        # A delayed retired head must not alias the saved game layout.
        old_head.world.move_object("blue block", 700, 200)
        old_head.world.set_occluded("red keys", False)

        # A reset affects only the temporary desk, not the suspended game.
        reset = await action("reset", scene="default")
        assert reset["objects"]["red keys"]["occluded"] is False
        assert reset["obstacles"] == {}
        temporary = await action("add_obstacle", name="temporary-divider", x_mm=445, y_mm=120,
                                 width_mm=40, height_mm=40)
        assert "temporary-divider" in temporary["obstacles"]
        await motion_on()
        returned = await action("swap_body")
        third_session = (await get_json(f"{ui}/desk"))["session"]
        assert returned["robot"]["wheel_stalled"] is False
        returned_head = runtime.device_sessions.current(rid).head
        assert returned_head is not old_head and returned_head.world is not old_head.world
        assert returned_head.world.body_boot != old_head.world.body_boot
        assert returned_head.world.head_boot != old_head.world.head_boot
        foreign = await client.post(
            "/ui/api/pet/robot-02/desk/action", headers=csrf, json={"action": "swap_body"},
        )
        assert foreign.status_code == 404
        assert third_session["session_epoch"] == second_session["session_epoch"] + 1
        assert not runtime.device_sessions.is_session_current(
            rid, second_session["device_id"], second_session["session_epoch"],
        )
        assert not (await get_json(f"{ui}/state"))["motion_enabled"]
        assert (await get_json(f"{ui}/state"))["media"]["source_epoch"] > after_epoch

        after = await get_json(f"{api}/profile", auth)
        for field in ("robot_id", "name", "character", "preferences", "revision",
                      "active_standing_intents", "active_projects"):
            assert after[field] == identity[field], field
        assert len(after["active_standing_intents"]) == 1
        assert memory.get_standing_intent(reminder["id"]).state == "armed"
        assert memory.get_project(rid, game.id).last_verified_step == "round 2"
        assert memory.get_episode(rid, "s14-mayor").summary.endswith("the mayor")

        failures = []
        if first["objects"]:
            failures.append(f"First swap is not an empty desk: {list(first['objects'])}")
        if returned["objects"] != original["objects"]:
            failures.append(
                f"Game coordinates/hide lost: mayor={returned['objects'].get('blue block')}, "
                f"keys={returned['objects'].get('red keys')}"
            )
        if returned["obstacles"] != original["obstacles"]:
            failures.append(f"Game divider lost: {returned['obstacles']}")
        assert not failures, failures
        assert returned_head.world.objects == saved_objects  # Includes non-UI metadata.
        # Explicitly resetting the resumed game still resets the current scene.
        changed = await action("reset", scene="default")
        assert changed["objects"]["blue block"]["x_mm"] == 420
        assert changed["objects"]["red keys"]["occluded"] is False
        assert changed["obstacles"] == {}


@pytest.mark.parametrize("label", ["red keys", "wrapped candy"])
async def test_held_target_stays_in_the_jaws_until_release(label):
    world = VirtualDeskWorld()
    world.objects = {label: world.objects[label]}
    world.move_object(label, 380, 300)
    head = VirtualDeskHead("robot-01", world)
    vision = HonestDeskVision()

    async def center():
        hit, = await vision.detect(await head.snapshot(), label)
        return hit.center

    await head.command("arm")
    ground = await center()
    await head.command("grip 110")
    assert await center() == ground
    await head.command("lift 110")
    raised = await center()
    assert raised[1] < ground[1]
    await head.command("drive 20 20 100")
    world.step(100)
    assert await center() == raised
    await head.command("lift 60")
    await head.command("grip 60")
    await head.command("lift 110")
    assert await center() == ground
    assert world.held_object is None
    assert world.objects[label].x_mm - 380 == pytest.approx(0.050101792)


@pytest.mark.parametrize("label", ["red keys", "wrapped candy"])
async def test_disarm_releases_load_before_wheel_only_rearm(label):
    world = VirtualDeskWorld()
    world.objects = {label: world.objects[label]}
    world.move_object(label, 380, 300)
    head = VirtualDeskHead("robot-01", world)
    vision = HonestDeskVision()

    async def jaw_force():
        return validate_aux(await head.aux_status(), head.id)["force"]["adc"][1]

    empty = await jaw_force()
    ground, = await vision.detect(await head.snapshot(), label)
    await head.command("arm")
    await head.command("grip 110")
    await head.command("lift 110")
    raised, = await vision.detect(await head.snapshot(), label)
    assert raised.center[1] < ground.center[1] and await jaw_force() > empty

    await head.command("disarm")
    assert not world.armed and not head.servos_attached
    assert world.held_object is None and await jaw_force() == empty
    dropped, = await vision.detect(await head.snapshot(), label)
    assert dropped.center == ground.center
    await head.command("armdrive")
    await head.command("drive 40 40 100")
    world.step(100)
    assert world.x_mm > 300
    assert (world.objects[label].x_mm, world.objects[label].y_mm) == (380, 300)


@pytest.mark.parametrize("interruption", ["stop", "halt", "watchdog", "dock", "lifted"])
async def test_wheel_inhibition_retains_virtual_grip_until_servos_detach(interruption):
    world = VirtualDeskWorld()
    head = VirtualDeskHead("robot-01", world)
    world.move_object("red keys", 380, 300)
    await head.command("arm")
    await head.command("grip 110")
    await head.command("lift 110")
    held_force = world.jaw_force_raw
    await head.command("drive 20 20 250")
    if interruption == "watchdog":
        world.step(200)
    elif interruption == "dock":
        world.set_dock_state(contact=True)
    elif interruption == "lifted":
        world.set_lifted(True)
    else:
        await head.command(interruption)
    assert not any(world.motor) and world.armed == (interruption == "stop")
    assert world.grip_attached and world.lift_attached
    assert world.held_object == "red keys" and world.jaw_force_raw == held_force
    await head.command("disarm")
    assert not head.servos_attached and world.held_object is None
    assert world.jaw_force_raw < 500


@pytest.mark.parametrize("fault", ["two", "blocked", "raised", "off_axis", "behind_jaws"])
async def test_virtual_grasp_requires_one_target_inside_clear_lowered_jaws(fault):
    world = VirtualDeskWorld()
    head = VirtualDeskHead("robot-01", world)
    world.move_object("red keys", 366, 300)
    await head.command("arm")
    if fault == "two":
        world.move_object("wrapped candy", 372, 310)
    elif fault == "blocked":
        world.add_obstacle(DeskObstacle("wall", 356, 280, 5, 40))
    elif fault == "raised":
        await head.command("lift 110")
    elif fault == "off_axis":
        world.move_object("red keys", 366, 335)
    else:
        world.move_object("red keys", 340, 300)
    await head.command("grip 110")
    assert world.held_object is None
    assert world.jaw_force_raw < 500
