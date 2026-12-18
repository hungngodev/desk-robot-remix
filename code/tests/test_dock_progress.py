"""Dock approach must not oscillate indefinitely around the closest pose."""

import math

import pytest
from desk_robot.dock_progress import DockApproachProgress


@pytest.mark.parametrize("distances", [(500, 500, 500, 500), (500, 510, 505, 510)])
def test_three_failed_pulses_require_help(distances):
    progress = DockApproachProgress()
    assert [progress.observe(distance) for distance in distances] == [False] * 3 + [True]


def test_only_new_closest_distance_resets_failures():
    progress = DockApproachProgress()
    distances = (500, 510, 505, 490, 500, 495, 490)
    assert [progress.observe(distance) for distance in distances] == [False] * 6 + [True]


def test_continuous_progress_preserves_existing_pulse_budget():
    progress = DockApproachProgress()
    assert not any(progress.observe(distance) for distance in range(500, 484, -1))


def test_equal_range_and_subthreshold_drops_do_not_reset_stall():
    progress = DockApproachProgress()
    assert not progress.observe(500.0)
    assert progress.best_distance_mm == 500.0
    assert progress.failed_attempts == 0
    assert not progress.observe(500.0)
    assert progress.failed_attempts == 1
    assert not progress.observe(math.nextafter(500.0, math.inf))
    assert progress.failed_attempts == 2
    # A one-ULP decrease must not reset the stall budget (#695).
    closer = math.nextafter(500.0, 0.0)
    assert progress.observe(closer) is True
    assert progress.failed_attempts == 3
    assert progress.best_distance_mm == 500.0


def test_intermittent_ulp_record_lows_hold_well_before_16_observations():
    progress = DockApproachProgress()
    d = 500.0
    holds = []
    for _ in range(16):
        holds.append(progress.observe(d))
        d = math.nextafter(d, 0.0)
    assert holds[:4] == [False, False, False, True]


def test_meaningful_threshold_boundary_and_cumulative_progress():
    progress = DockApproachProgress(min_improvement_mm=1.0)
    assert not progress.observe(500.0)
    # 0.4 + 0.4 = 0.8 mm < 1.0 mm -> 2 failed attempts, anchor stays at 500.0.
    assert not progress.observe(499.6)
    assert progress.failed_attempts == 1
    assert progress.best_distance_mm == 500.0
    assert not progress.observe(499.2)
    assert progress.failed_attempts == 2
    assert progress.best_distance_mm == 500.0
    # Cumulative drop reaches exact 1.0 mm -> resets anchor and failure count.
    assert not progress.observe(499.0)
    assert progress.failed_attempts == 0
    assert progress.best_distance_mm == 499.0


@pytest.mark.parametrize("bad", [0, -1, -0.1, math.nan, math.inf, -math.inf, True, "1"])
def test_invalid_min_improvement_mm_rejected(bad):
    with pytest.raises(ValueError, match="min_improvement_mm"):
        DockApproachProgress(min_improvement_mm=bad)


@pytest.mark.parametrize(
    "invalid",
    [
        math.nan, math.inf, -math.inf, -1, 0, -0.0, True, False, None, "500",
        pytest.param(10**1000, id="huge-int"),
    ],
)
@pytest.mark.parametrize("distances", [(), (500, 510, 505)])
def test_invalid_distance_requests_hold_without_mutating_progress(invalid, distances):
    progress = DockApproachProgress()
    for distance in distances:
        assert not progress.observe(distance)
    previous = (progress.best_distance_mm, progress.failed_attempts)
    assert progress.observe(invalid) is True
    assert (progress.best_distance_mm, progress.failed_attempts) == previous
