"""Spatial runtime admission regressions."""

from types import SimpleNamespace

import pytest
from desk_robot.memory import MemoryStore
from desk_robot.route_planner import RouteResult, SafetyEnvelope
from desk_robot.spatial_runtime import SpatialRuntime


@pytest.fixture
def spatial(tmp_path, monkeypatch):
    settings = SimpleNamespace(robots=[SimpleNamespace(id="robot-01")])
    runtime = SpatialRuntime(settings, MemoryStore(tmp_path / "mem", ["robot-01"]))
    grid = runtime.bind_qualified_grid(
        "robot-01", body_boot=7, origin_id="11", anchor_id="tag-1",
        calibration_id="cal-1", camera_boot=21, width=6, height=6,
        envelope=SafetyEnvelope(3, 2, 2, 15, True), anchored=True,
    )

    def unexpected_snapshot(**kwargs):
        pytest.fail("Invalid timing must be rejected before reading the grid")

    monkeypatch.setattr(grid, "to_route_snapshot", unexpected_snapshot)
    return runtime


@pytest.mark.parametrize("field", ["now_us", "horizon_us"])
@pytest.mark.parametrize(
    "bad", [float("nan"), float("inf"), -float("inf"), -1, True, False, 1.5, "100"],
)
def test_navigation_rejects_invalid_timing(spatial, field, bad):
    timing = {"now_us": 100, "horizon_us": 100}
    timing[field] = bad
    assert spatial.plan_navigation("robot-01", goal=(2, 2), **timing) == (
        RouteResult("rejected", "invalid_budget"), None, None,
    )


@pytest.mark.parametrize("bad", [0, None])
def test_navigation_rejects_nonpositive_or_missing_horizon(spatial, bad):
    assert spatial.plan_navigation(
        "robot-01", goal=(2, 2), now_us=100, horizon_us=bad,
    ) == (RouteResult("rejected", "invalid_budget"), None, None)


def test_navigation_rejects_invalid_implicit_clock(spatial, monkeypatch):
    monkeypatch.setattr(spatial, "now_us", lambda: float("nan"))
    assert spatial.plan_navigation("robot-01", label="cup") == (
        RouteResult("rejected", "invalid_budget"), None, None,
    )
