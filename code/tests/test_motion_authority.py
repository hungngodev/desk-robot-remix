import pytest
from desk_robot.motion_authority import StopConfirmationTracker


@pytest.mark.parametrize("latest_acknowledged", [False, True])
@pytest.mark.parametrize("latest_finishes_first", [False, True])
def test_overlapping_stop_attempts_keep_latest_receipt_and_all_pending_counts(
    latest_acknowledged: bool, latest_finishes_first: bool,
) -> None:
    tracker = StopConfirmationTracker(["a", "b"])
    older = tracker.begin("a")
    newer = tracker.begin("a")
    assert newer > older
    attempts = [(older, not latest_acknowledged), (newer, latest_acknowledged)]
    if latest_finishes_first:
        attempts.reverse()
    for index, (generation, acknowledged) in enumerate(attempts):
        tracker.finish("a", generation, acknowledged=acknowledged)
        assert tracker.pending.get("a", 0) == 1 - index
        assert not tracker.blocked("b")
        if index == 0:
            assert tracker.blocked()
    assert tracker.blocked("a") is (not latest_acknowledged)
    assert tracker.blocked() is (not latest_acknowledged)
    assert not tracker.pending


def test_peer_stop_cannot_clear_failed_stop_and_owner_has_priority() -> None:
    tracker = StopConfirmationTracker(["a", "b"])
    tracker.finish("a", tracker.begin("a"), acknowledged=False)
    tracker.finish("b", tracker.begin("b"), acknowledged=True)
    assert tracker.blocked("a")
    assert not tracker.blocked("b")
    assert tracker.fleet_block_reason("job") == (
        "Fleet motion busy: one moving pet until WROOM STOP is acknowledged"
    )
    assert tracker.fleet_block_reason(None) == (
        "Fleet motion blocked: WROOM STOP pending or unconfirmed"
    )
    tracker.finish("a", tracker.begin("a"), acknowledged=True)
    assert tracker.fleet_block_reason(None) is None


def test_pending_idle_stop_blocks_fleet_until_receipt() -> None:
    tracker = StopConfirmationTracker(["a", "b"])
    generation = tracker.begin("b")
    assert not tracker.blocked("a")
    assert tracker.blocked("b")
    assert tracker.fleet_block_reason(None) is not None
    tracker.finish("b", generation, acknowledged=True)
    assert tracker.fleet_block_reason(None) is None


def test_local_fault_halt_needs_explicit_recovery_even_after_ack() -> None:
    tracker = StopConfirmationTracker(["a", "b"])
    tracker.finish("a", tracker.begin("a", local_fault=True),
                   acknowledged=True, explicit_recovery=False)
    assert tracker.blocked("a")
    assert not tracker.blocked("b")
    assert tracker.fleet_block_reason(None) is None
    tracker.finish("a", tracker.begin("a"), acknowledged=True, explicit_recovery=False)
    assert tracker.blocked("a")
    tracker.finish("b", tracker.begin("b"), acknowledged=True)
    assert tracker.blocked("a")
    tracker.finish("a", tracker.begin("a"), acknowledged=True)
    assert not tracker.blocked("a")


@pytest.mark.parametrize("automatic_finishes_first", [False, True])
def test_automatic_ack_cannot_hide_overlapping_failed_stop(automatic_finishes_first):
    tracker = StopConfirmationTracker(["a"])
    older = tracker.begin("a")
    automatic = tracker.begin("a")
    attempts = [(older, False, True), (automatic, True, False)]
    if automatic_finishes_first:
        attempts.reverse()
    for generation, acknowledged, explicit in attempts:
        tracker.finish("a", generation, acknowledged=acknowledged,
                       explicit_recovery=explicit)
    assert tracker.blocked()
    tracker.finish("a", tracker.begin("a"), acknowledged=True)
    assert not tracker.blocked()


def test_old_explicit_recovery_cannot_clear_new_local_fault() -> None:
    tracker = StopConfirmationTracker(["a"])
    recovery = tracker.begin("a")
    fault = tracker.begin("a", local_fault=True)
    tracker.finish("a", fault, acknowledged=True, explicit_recovery=False)
    tracker.finish("a", recovery, acknowledged=True)
    assert tracker.blocked("a")
    tracker.finish("a", tracker.begin("a"), acknowledged=False)
    assert tracker.blocked("a")
    tracker.finish("a", tracker.begin("a"), acknowledged=True)
    assert not tracker.blocked("a")


def test_fault_observation_fences_recovery_without_pending_stop() -> None:
    tracker = StopConfirmationTracker(["a"])
    recovery = tracker.begin("a")
    tracker.latch_fault("a")
    tracker.finish("a", recovery, acknowledged=True)
    assert not tracker.pending
    assert tracker.blocked("a")
    tracker.finish("a", tracker.begin("a"), acknowledged=True)
    assert not tracker.blocked("a")


def test_duplicate_completion_cannot_consume_another_pending_stop() -> None:
    tracker = StopConfirmationTracker(["a", "b"])
    older = tracker.begin("a")
    newer = tracker.begin("a")
    tracker.finish("a", older, acknowledged=True)
    before = tracker.host_stop_state()
    tracker.finish("a", older, acknowledged=True)
    assert tracker.host_stop_state() == before
    assert tracker.pending == {"a": 1}
    tracker.finish("a", newer, acknowledged=True)
    assert not tracker.blocked()


@pytest.mark.parametrize("invalid", [True, 1.0, -1, 0, 2, float("nan"), float("inf"), "1"])
def test_unmatched_completion_preserves_pending_and_fault(invalid) -> None:
    tracker = StopConfirmationTracker(["a"])
    generation = tracker.begin("a", local_fault=True)
    before = tracker.host_stop_state()
    tracker.finish("a", invalid, acknowledged=True)
    assert tracker.host_stop_state() == before
    tracker.finish("a", generation, acknowledged=True)
    assert not tracker.blocked("a")


def test_fault_generation_without_stop_cannot_confirm_recovery() -> None:
    tracker = StopConfirmationTracker(["a"])
    older = tracker.begin("a")
    tracker.latch_fault("a")
    before = tracker.host_stop_state()
    tracker.finish("a", older + 1, acknowledged=True)
    assert tracker.host_stop_state() == before
    tracker.finish("a", older, acknowledged=True)
    assert tracker.blocked("a")


@pytest.mark.parametrize("invalid", [None, 1, "false", float("nan"), float("inf")])
@pytest.mark.parametrize("field", ["acknowledged", "explicit_recovery"])
def test_malformed_completion_flags_fail_closed(invalid, field) -> None:
    tracker = StopConfirmationTracker(["a"])
    generation = tracker.begin("a", local_fault=True)
    flags = {"acknowledged": True, "explicit_recovery": True}
    flags[field] = invalid
    tracker.finish("a", generation, **flags)
    assert tracker.unconfirmed == {"a"}
    assert tracker.local_faults == {"a"}
    assert not tracker.pending
    assert tracker.blocked()
    tracker.finish("a", tracker.begin("a"), acknowledged=True)
    assert not tracker.blocked("a")


def test_pending_stop_generations_are_bounded_per_robot() -> None:
    from desk_robot.motion_authority import MAX_PENDING_GENERATIONS_PER_ROBOT

    tracker = StopConfirmationTracker(["a"])
    gens = [tracker.begin("a") for _ in range(MAX_PENDING_GENERATIONS_PER_ROBOT)]
    assert tracker.pending_limit_reached("a")
    with pytest.raises(RuntimeError, match="Too many pending STOP"):
        tracker.begin("a")
    tracker.finish("a", gens[0], acknowledged=True)
    assert not tracker.pending_limit_reached("a")
