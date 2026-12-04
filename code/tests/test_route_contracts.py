"""Consolidated route contract tests."""

from dataclasses import replace

import pytest
from desk_robot import route_planner as planner
from desk_robot.route_planner import (
    GridSnapshot,
    RouteRequest,
    SafetyEnvelope,
    plan_route,
    revalidate_route_step,
)

# --- Merged from test_route_clearance_work.py ---

def fixture(width=80, height=80):
    grid = planner.GridSnapshot(
        "r", "o", 1, "a", "c", width, height, 10,
        ("safe",) * (width * height), 100, 5000, True,
    )
    request = planner.RouteRequest(
        "r", "o", 1, "a", "s", "t", (15, 40), 0, (65, 40), 4000,
    )
    envelope = planner.SafetyEnvelope(100, 0, 0, 120, True)
    return grid, request, envelope


def test_clearance_geometry_work_is_bounded_per_radius(monkeypatch):
    grid, request, envelope = fixture()
    original = planner.math.hypot
    calls = 0

    def counted(*args):
        nonlocal calls
        calls += 1
        return original(*args)

    monkeypatch.setattr(planner.math, "hypot", counted)
    result = planner.plan_route(grid, request, envelope, now_us=1000)
    assert result.status == "planned"
    assert result.cells == tuple((x, 40) for x in range(15, 66))
    assert result.may_execute is False
    # At most one half-width scan per row for each of the two radii.
    assert calls <= 23 * 12 + 27 * 14


@pytest.mark.parametrize("marker", ["unknown", "occupied", "stale", "unsafe"])
@pytest.mark.parametrize("offset", [(0, -1), (0, 1), (-1, 0), (1, 0)])
def test_tangent_cells_are_never_skipped(marker, offset):
    grid, request, _ = fixture()
    x, y = request.start
    dx, dy = offset
    support = list(grid.support)
    support[(y + dy) * grid.width + x + dx] = marker
    grid = replace(grid, support=tuple(support))
    envelope = planner.SafetyEnvelope(5, 0, 0, 5, True)
    result = planner.plan_route(grid, request, envelope, now_us=1000)
    assert result.reason == "unsafe_start"
    assert not result.cells


def test_oversized_simulation_grid_does_not_relax_production_limit():
    grid, request, envelope = fixture(200, 200)
    result = planner.plan_route(grid, request, envelope, now_us=1000)
    assert result.reason == "invalid_grid"
    assert not result.cells


# --- Merged from test_route_tie_regression.py ---

def _fixture():
    rows = (
        ".....#.",
        "..#....",
        "..###.#",
        ".......",
        ".#..#..",
        "......#",
        "#...#.#",
    )
    grid = GridSnapshot(
        "r", "o", 1, "a", "c", 7, 7, 20,
        tuple("safe" if cell == "." else "occupied" for row in rows for cell in row),
        1, 1000, True,
    )
    request = RouteRequest("r", "o", 1, "a", "s", "t", (3, 5), 2, (2, 0), 1000,
                           goal_heading=0)
    return grid, request, SafetyEnvelope(1, 0, 0, 1, True)


def test_equal_weighted_cost_prefers_fewer_turns_deterministically():
    grid, request, envelope = _fixture()
    expected = ((3, 5), (2, 5), (1, 5), (0, 5), (0, 4), (0, 3),
                (0, 2), (0, 1), (0, 0), (1, 0), (2, 0))
    for _ in range(3):
        result = plan_route(grid, request, envelope, now_us=2)
        assert result.status == "planned"
        assert result.cells == expected
        assert len(result.cells) == len(set(result.cells))
        assert result.final_heading == 0
        assert result.may_execute is False


def test_stationary_request_never_moves_and_walled_goal_is_unreachable():
    grid, request, envelope = _fixture()
    stationary = replace(request, goal=request.start, goal_heading=request.heading)
    result = plan_route(grid, stationary, envelope, now_us=2, max_expansions=1)
    assert (result.reason, result.cells, result.may_execute) == (
        "at_observation_pose", (request.start,), False,
    )
    cells = list(grid.support)
    for x, y in ((1, 0), (3, 0), (2, 1)):
        cells[y * grid.width + x] = "occupied"
    result = plan_route(replace(grid, support=tuple(cells)), request, envelope, now_us=2)
    assert (result.status, result.reason, result.cells, result.may_execute) == (
        "rejected", "no_safe_route", (), False,
    )


def test_stale_queue_entries_do_not_consume_expansion_budget():
    rows = ("....#", "#....", "..#..", ".....", ".#.##")
    grid, request, envelope = _fixture()
    grid = replace(
        grid, width=5, height=5,
        support=tuple("safe" if cell == "." else "occupied" for row in rows for cell in row),
    )
    request = replace(request, start=(0, 0), heading=0, goal=(2, 4), goal_heading=3)
    assert plan_route(grid, request, envelope, now_us=2, max_expansions=46).reason == (
        "search_budget_exhausted"
    )
    result = plan_route(grid, request, envelope, now_us=2, max_expansions=47)
    assert (result.reason, result.cells, result.may_execute) == ("no_safe_route", (), False)


# --- Merged from test_route_turn_corner_clearance.py ---

@pytest.mark.parametrize("marker", ["unsafe", "unknown", "occupied", "stale"])
@pytest.mark.parametrize("corner", [(4, 4), (8, 9)])
def test_diagonal_corner_intersection_vetoes_exact_turn(marker, corner):
    grid = GridSnapshot(
        "pet", "origin", 3, "tag", "cal", 15, 15, 20,
        ("safe",) * 225, 500, 4000, True,
    )
    start, goal = (6, 6), (6, 7)
    request = RouteRequest("pet", "origin", 3, "tag", "s", "t", start, 0, goal, 3000)
    envelope = SafetyEnvelope(5, 2, 2, 39, True)
    proposal = plan_route(grid, request, envelope, now_us=1000)
    assert proposal.cells == (start, goal) and not proposal.may_execute

    support = list(grid.support)
    x, y = corner
    support[y * grid.width + x] = marker
    updated = replace(grid, support=tuple(support), observed_at_us=1400)
    # The nearest corner is sqrt(30**2 + 30**2), about 42.43 mm,
    # while the cell center is 56.57 mm away. Each fixture hits just
    # one endpoint's 43 mm disk and neither straight footprint.
    for radius, permitted in ((38, True), (39, False)):
        measured = replace(envelope, swept_turn_radius_mm=radius)
        result = plan_route(updated, request, measured, now_us=1500)
        assert (result.cells == (start, goal)) is permitted
        assert not result.may_execute
        assert revalidate_route_step(
            updated, proposal, measured, start=start, heading=0, goal=goal, now_us=1500,
        ) is permitted


@pytest.mark.parametrize("x", [1, 13])
@pytest.mark.parametrize("heading", [0, 2])
def test_off_map_turn_tangency_is_not_safe_support(x, heading):
    grid = GridSnapshot(
        "pet", "origin", 3, "tag", "cal", 15, 15, 20,
        ("safe",) * 225, 500, 4000, True,
    )
    start, goal = (x, 6), (x, 7)
    request = RouteRequest("pet", "origin", 3, "tag", "s", "t", start, heading, goal, 3000)
    envelope = SafetyEnvelope(5, 2, 2, 25, True)
    proposal = plan_route(grid, request, envelope, now_us=1000)
    assert proposal.cells == (start, goal) and not proposal.may_execute
    tangent = replace(envelope, swept_turn_radius_mm=26)
    assert not revalidate_route_step(
        grid, proposal, tangent, start=start, heading=heading, goal=goal, now_us=1500,
    )
    result = plan_route(grid, request, tangent, now_us=1500)
    assert result.cells != (start, goal) and not result.may_execute
    straight = replace(request, heading=1)
    result = plan_route(grid, straight, tangent, now_us=1500)
    assert result.cells == (start, goal) and not result.may_execute
