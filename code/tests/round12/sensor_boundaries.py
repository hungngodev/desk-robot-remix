"""Synthetic controls across independent acquisition, pose epochs, dock and delivery."""

from copy import deepcopy

import pytest
import test_desk_lab
import test_virtual_spatial_startup
from desk_robot.aux import validate_aux
from desk_robot.desk_lab import LabDesk
from desk_robot.dock_evidence import classify_dock
from desk_robot.grasp_feedback import force_observation, fresh_jaw_sequence
from desk_robot.object_detector import select_unique_detection
from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall
from desk_robot.spatial_pose import PoseError, PoseFence
from desk_robot.transport import HeadError
from desk_robot.virtual_desk import (
    DEPTH_PIXELS,
    DeskObject,
    HonestDeskVision,
    VirtualDeskClock,
    VirtualDeskHead,
    VirtualDeskWorld,
)

ROBOT = "robot-01"

# Reuse existing real runtime fixture owners rather than copy them.
lab_http = test_desk_lab.lab_http
clock = test_virtual_spatial_startup.clock
launch = test_virtual_spatial_startup.launch


async def test_fixed_world_time_optional_jaw_is_not_independent_conversion():
    world = VirtualDeskWorld()
    head = VirtualDeskHead(ROBOT, world)
    initial = world.clock.now_us
    one = validate_aux(await head.aux_status(), ROBOT)
    two = validate_aux(await head.aux_status(), ROBOT)
    a, sa = force_observation(one)
    b, sb = force_observation(two)
    print(
        "AUX-SAME-TIME",
        initial,
        world.clock.now_us,
        a,
        b,
        sa,
        sb,
        one["power"]["fuel_seq"],
        two["power"]["fuel_seq"],
        [one[k]["seq"] for k in ("pulse", "climate", "proximity")],
        [two[k]["seq"] for k in ("pulse", "climate", "proximity")],
    )
    assert world.clock.now_us == initial and a == b
    assert one["power"]["fuel_seq"] == two["power"]["fuel_seq"]
    assert one["dock"]["seq"] == two["dock"]["seq"]
    world.step(250)
    three = validate_aux(await head.aux_status(), ROBOT)
    assert three["power"]["fuel_seq"] > two["power"]["fuel_seq"]
    # Do not call two polling receipts at identical simulated acquisition time
    # separate jaw conversions. This distinguishes sensor simulation shortcuts.
    assert not fresh_jaw_sequence(sb, sa)


async def test_pose_clock_reset_needs_new_boot_and_retires_old_boot():
    old = VirtualDeskWorld()
    head = VirtualDeskHead(ROBOT, old)
    fence = PoseFence(ROBOT)
    t = 2000.0
    a = await head.pose()
    fence.observe(a, t, request_started_at=t)
    old.step(20)
    t += 0.02
    b = await head.pose()
    fence.observe(b, t, request_started_at=t)
    assert fence.current(t) is not None
    # New device boot and clock start, while host clock remains monotonic.
    new = VirtualDeskWorld(clock=VirtualDeskClock(1000), body_boot=2, head_boot=2)
    replacement = VirtualDeskHead(ROBOT, new)
    t += 0.02
    with pytest.raises(PoseError, match="re-anchor required"):
        fence.observe(await replacement.pose(), t, request_started_at=t)
    assert fence.needs_reanchor and fence.current(t) is None
    for _ in range(2):
        new.step(20)
        t += 0.02
        fence.observe(await replacement.pose(), t, request_started_at=t)
    fresh = fence.current(t)
    assert fresh is not None and fresh.body_boot == 2 and fence.needs_reanchor
    t += 0.02
    old.step(20)
    with pytest.raises(PoseError, match="Retired or failed"):
        fence.observe(await head.pose(), t, request_started_at=t)
    assert fence.current(t) is None
    # Stable identity cannot legitimize a reset source clock.
    separate = PoseFence(ROBOT)
    t += 0.02
    separate.observe(await replacement.pose(), t, request_started_at=t)
    new.step(20)
    t += 0.02
    separate.observe(await replacement.pose(), t, request_started_at=t)
    assert separate.current(t) is not None
    new.clock = VirtualDeskClock(50)
    t += 0.02
    with pytest.raises(PoseError, match="clock reset"):
        separate.observe(await replacement.pose(), t, request_started_at=t)
    assert separate.current(t) is None
    print("CLOCK", b["sample_us"], fresh.sample_us, "new origin required; retired old boot blocked")


@pytest.mark.parametrize("backend", [VirtualDeskWorld, LabDesk], ids=["flat", "mujoco"])
async def test_hidden_off_axis_block_changes_depth_not_point_rays(backend):
    world = backend(
        objects={"marker": DeskObject("marker", 520, 300, (255, 20, 20), "block", radius_mm=6)}
    )
    head = VirtualDeskHead(ROBOT, world)
    try:
        pixel = DEPTH_PIXELS.index((4, 2))
        before = world.measure_local_depth()
        ranges_a = world.measure_ranges_mm()
        floor_a = world.measure_floor_safe()
        assert before[pixel] == 35 and all(floor_a)
        world.objects["occluded blocker"] = DeskObject(
            "occluded blocker", 380, 340, (20, 220, 20), "block", radius_mm=6, occluded=True
        )
        after = world.measure_local_depth()
        ranges_b = world.measure_ranges_mm()
        floor_b = world.measure_floor_safe()
        print(
            "FLOOR",
            backend.__name__,
            ranges_a,
            ranges_b,
            floor_a,
            floor_b,
            sum(x is not None for x in before),
            sum(x is not None for x in after),
            before[pixel],
            after[pixel],
        )
        assert ranges_a == ranges_b and floor_a == floor_b
        assert after[pixel] is None
        assert sum(x is not None for x in after) < sum(x is not None for x in before)
        raw = await head.status()
        assert raw["side_ranges"]["motion_certified"] is False
        assert raw["provenance_source"] == "virtual"
    finally:
        world.release_camera()


async def test_dock_contact_stops_and_contradictory_raw_pins_stay_diagnostic():
    world = VirtualDeskWorld()
    head = VirtualDeskHead(ROBOT, world)
    await head.command("armdrive")
    await head.command("drive 20 20 120")
    world.step(20)
    world.set_dock_state(left_seated=True)
    assert not world.armed and world.motor == (0, 0)
    w1 = validate_aux(await head.aux_status(), ROBOT)
    assert classify_dock(w1["dock"]) == "asymmetric_seat_or_fault"
    with pytest.raises(HeadError):
        await head.command("armdrive")
    world.set_dock_state(seated=True, contact=True, charging_current_ma=250, ir_active=False)
    no_ir = validate_aux(await head.aux_status(), ROBOT)
    assert no_ir["power"]["pack_ma"] == 250
    assert classify_dock(no_ir["dock"]) == "input_present_chg_inactive"
    world.set_dock_state(ir_active=True)
    yes_ir = validate_aux(await head.aux_status(), ROBOT)
    assert yes_ir["power"]["pack_ma"] == 250
    assert yes_ir["power"]["pack_seq"] == no_ir["power"]["pack_seq"]
    assert classify_dock(yes_ir["dock"]) == "charger_reports_active"
    assert yes_ir["dock"]["seq"] > no_ir["dock"]["seq"]
    assert yes_ir["dock"]["charging_verified"] is False
    # Deliberately inject a contradiction through the actual parser; no physical read.
    contradictory = deepcopy(yes_ir)
    contradictory["dock"]["input_good"] = False
    parsed = validate_aux(contradictory, ROBOT)
    assert classify_dock(parsed["dock"]) == "charge_signal_without_input_fault"
    forged = deepcopy(yes_ir)
    forged["dock"]["charging_verified"] = True
    with pytest.raises(ValueError, match="Invalid optional read only dock"):
        validate_aux(forged, ROBOT)
    world.set_dock_state(observing=False)
    unavailable = validate_aux(await head.aux_status(), ROBOT)
    assert classify_dock(unavailable["dock"]) == "dock_telemetry_unavailable"
    assert not world.armed
    print(
        "DOCK",
        classify_dock(w1["dock"]),
        classify_dock(no_ir["dock"]),
        classify_dock(yes_ir["dock"]),
        classify_dock(parsed["dock"]),
        classify_dock(unavailable["dock"]),
        "same pack sample",
        yes_ir["power"]["pack_seq"],
    )


@pytest.mark.parametrize("target,label", [("key", "red keys"), ("candy", "wrapped candy")])
async def test_delivery_destination_rejected_even_with_motion_permission(lab_http, target, label):
    robot, owner, client, operator, tool = lab_http
    head = owner.coordinator.heads[robot.id]
    world = head.world
    world.objects = {k: world.objects[k] for k in (label, "blue block")}
    world.move_object(label, 380, 300)
    api = f"/v1/robots/{robot.id}"
    request = {"target": target, "destination": {"relation": "beside", "target": "block"}}
    if target == "key":
        request["color"] = "red"
    robot.motion_enabled = True
    assert (await client.post(api + "/enable", headers=operator)).status_code == 200
    before = list(head.commands)
    preview = await client.post(api + "/pickup/preview", headers=operator, json=request)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["status"] == "both_visible", body
    for headers in (operator, tool):
        refused = await client.post(api + "/pickup", headers=headers, json=request)
        assert refused.status_code == 422, refused.text
    assert head.commands == before and not owner.coordinator.jobs and not world.armed
    print(
        "DELIVERY",
        target,
        body["object"]["observed_label"],
        body["landmark"]["observed_label"],
        "preview only; execution 422",
    )


@pytest.mark.parametrize("count", [1, 2])
async def test_identical_label_mujoco_position_recall(tmp_path, clock, count, monkeypatch):
    rt = await launch(tmp_path, "mujoco")
    replies = []

    class Planner:
        async def decide(self, context, tools, *, turn_generation):
            if rows := context.get("tool_results"):
                replies.extend(rows)
                return BrainDecision(action="silence")
            return BrainDecision(
                action="tool",
                tool_calls=(
                    ToolCall(
                        "seen", "recall", {"op": "search", "scope": "spatial"}, turn_generation
                    ),
                ),
            )

    try:
        head = rt.coordinator.heads[ROBOT]
        head.world.objects = {
            k: v for k, v in head.world.objects.items() if k in ("red keys", "blue keys")
        }
        head.world.objects["blue keys"].color_rgb = (235, 25, 25)
        head.world.objects["blue keys"].occluded = count == 1
        frames = {}
        snapshot = head.snapshot

        async def record():
            jpeg = await snapshot()
            frames[head.camera_identity[1]] = jpeg
            return jpeg

        monkeypatch.setattr(head, "snapshot", record)
        clock.now += 0.1
        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        state = rt.spatial.state(ROBOT)
        assert state.map_to_odom and state.map_to_odom.point(0, 0) != (0, 0)
        points = [
            (ev.frame_seq, ev.floor_mm)
            for ev in state.observations
            if ev.label == "red keys" and ev.floor_mm is not None
        ]
        print("MUJOCO POINTS", count, points)
        assert len(set(points)) == count, "independent projection prerequisite not met"
        (seq,) = {p[0] for p in points}
        hits = await HonestDeskVision().survey(frames[seq])
        boxes = [h.box for h in hits if h.observed_label == "red key"]
        focused = await HonestDeskVision().detect(frames[seq], "red key")
        result, _ = select_unique_detection(focused, "red key", 320, 240, 0.85)
        print("MUJOCO BOXES", count, boxes, result)
        assert len(set(boxes)) == count and result == (
            "camera_seen" if count == 1 else "inconclusive_multiple_candidates"
        )
        rt.pet.states[ROBOT].enabled = True
        rt.pet.conversation.chat = Planner()
        await rt.pet.run_brain_turn(
            ROBOT,
            InteractionTurn(
                ROBOT,
                0,
                "human",
                "Where did you see things?",
                is_directed=True,
                source_event_id="desk-recall",
            ),
        )
        (receipt,) = replies
        assert receipt["ok"]
        spatial = receipt["data"]["spatial_recall"]
        assert not spatial["navigation_authorized"]
        rows = [r for r in spatial["sightings"] if r["label"] == "red keys"]
        print(
            "MUJOCO ROWS",
            count,
            [
                (r["frame_seq"], r["floor_mm"], r["projection_qualified"], r["current_presence"])
                for r in rows
            ],
        )
        assert all(r["current_presence"] == "unknown" for r in rows)
        if count == 1:
            assert len(rows) == 1 and rows[0]["projection_qualified"]
        else:
            assert not (len(rows) == 1 and rows[0]["projection_qualified"] and rows[0]["floor_mm"])
    finally:
        await rt.close()
