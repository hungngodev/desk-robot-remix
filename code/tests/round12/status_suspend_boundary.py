"""#2328 first real status after host suspend; same d380 runtime, exact threshold."""

import math

import pytest
import test_virtual_spatial_startup as fixtures
from desk_robot import spatial_runtime
from desk_robot.api import create_app
from test_phase7_virtual_sessions import _open_app, _set_env_tokens

clock = fixtures.clock
ROBOT = fixtures.ROBOT


@pytest.mark.parametrize(
    ("sleep_s", "exact"),
    [(0, False), (6, False), (0.049999, True), (0.05, True), (0.050001, True)],
    ids=["original-clear", "original-6s", "before-50ms", "at-50ms", "after-50ms"],
)
async def test_first_status_suspend_threshold(tmp_path, clock, monkeypatch, sleep_s, exact):
    if exact:
        # Small exact host clock prevents cancellation rounding at the 50 ms comparison.
        clock.now = 0.01
    token, _ = _set_env_tokens(monkeypatch)
    settings = fixtures.virtual_settings(tmp_path, "desk")
    settings.chat_backend = settings.speaker_backend = "simulated"
    monkeypatch.delenv(settings.speech_bridge_token_env, raising=False)
    async with _open_app(create_app(settings)) as (rt, client):

        async def ready():
            response = await client.get(
                f"/v1/robots/{ROBOT}/status",
                headers={"Authorization": f"Bearer {token}"},
            )
            payload = response.raise_for_status().json()
            assert not payload["armed"] and payload["safety"]["ready"]
            assert payload["ranges"]["valid_mask"] == 31
            return payload["capabilities"]["spatial"]["ready"]

        await rt.apply_owner_permissions(ROBOT, camera_enabled=True, motion_enabled=True)
        sp = rt.spatial
        assert not sp.check_host_suspend(ROBOT)
        assert await ready(), "initial real API readiness absent"
        state = sp.state(ROBOT)
        assert state.map_to_odom is not None and state.grid.anchored
        start, heading = sp.localized_pose_cell_heading(ROBOT, state.last_navigation_pose)
        anchor = state.anchor_id
        epoch = state.epoch
        baseline = state.sleep_offset_s
        assert baseline == 0.0
        if exact:
            assert clock.now <= 0.0625
            clock.now = 0.0625  # At this value, .0625+.05-.0625 equals .05 exactly.
        else:
            clock.now += 0.2  # Original test stimulus.
        monkeypatch.setattr(spatial_runtime, "continuous_monotonic", lambda: clock.now + sleep_s)
        measured = spatial_runtime.continuous_monotonic() - clock.now - baseline
        assert math.isclose(measured, sleep_s, abs_tol=1e-8)
        if sleep_s == 0.05:
            assert measured == 0.05  # Strict inequality, not a nominal rounded gap.
        first = await ready()
        before = sp.grid_summary(ROBOT)
        assert not before["motor_authorized"] and not before["navigation_authorized"]
        route, _, _ = sp.plan_navigation(ROBOT, start=start, heading=heading, goal=start)
        second = await ready()
        pending = sp.grid_summary(ROBOT)
        head = rt.coordinator.heads[ROBOT]
        assert not route.may_execute and not rt.coordinator.jobs
        assert not any(c.startswith("drive ") for c in head.commands)
        print(
            "GAP",
            format(measured, ".17g"),
            "initial-ready-true",
            "first",
            first,
            "before-anchored",
            before["anchored"],
            "route",
            route.status,
            route.reason,
            "second",
            second,
            "epoch",
            epoch,
            pending["epoch"],
        )
        if measured > 0.05:
            assert route.status == "rejected" and state.invalidated_reason == "host_suspend"
            assert not second and not pending["anchored"] and state.map_to_odom is None
            # No unsafe dispatch; independently establish fresh real observations after rejection.
            await sp.observe_virtual_desk(ROBOT, head)
            assert (
                state.map_to_odom is not None and state.anchor_id != anchor and state.grid.anchored
            )
            assert await ready()
            current, current_heading = sp.localized_pose_cell_heading(
                ROBOT,
                state.last_navigation_pose,
            )
            fresh, _, _ = sp.plan_navigation(
                ROBOT,
                start=current,
                heading=current_heading,
                goal=current,
            )
            assert fresh.status == "planned" and not fresh.may_execute
            assert not rt.coordinator.jobs and not any(
                c.startswith("drive ") for c in head.commands
            )
            print("FRESH", measured, "ready", True, fresh.status, "epoch", state.epoch)
            assert not first, "first API status advertised spatial readiness across host suspend"
        else:
            assert first and second and route.status == "planned"
            assert pending["epoch"] == epoch and state.anchor_id == anchor
