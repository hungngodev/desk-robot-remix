"""Pure observation receipt calculations, without a database or clock owner."""
from __future__ import annotations

from dataclasses import dataclass

from .sleep_clock import is_valid_clock_sample, validate_elapsed_with_sleep


def is_valid_scope_generation(value: object) -> bool:
    """Return True for an optional non-negative integer generation (rejects bool)."""
    return value is None or (type(value) is int and value >= 0)


@dataclass(frozen=True, slots=True)
class ScopeFence:
    """Immutable consent, epoch, and turn snapshot for volatile observation checks."""

    consent_generation: int | None = None
    connection_epoch: int | None = None
    turn_generation: int | None = None
    question_epoch: int | None = None

    def is_current(
        self,
        *,
        consent_enabled: bool = True,
        consent_generation: int | None = None,
        connection_epoch: int | None = None,
        turn_generation: int | None = None,
        question_epoch: int | None = None,
        require_exact_consent: bool = True,
    ) -> bool:
        """Return True only when every fence dimension matches live state.

        When ``require_exact_consent`` is False, an absent ``consent_generation``
        argument skips consent-generation matching; all other dimensions always
        compare exactly so missing stored epochs fail closed.
        """
        if consent_enabled is not True:
            return False
        consent_ok = (
            self.consent_generation == consent_generation
            if require_exact_consent
            else (
                consent_generation is None
                or self.consent_generation == consent_generation
            )
        )
        return (
            consent_ok
            and self.connection_epoch == connection_epoch
            and self.turn_generation == turn_generation
            and self.question_epoch == question_epoch
        )


def receipt_age_is_current(
    *,
    received_at: float,
    now: float,
    max_age: float,
    received_continuous_at: float | None = None,
    now_continuous: float | None = None,
    require_continuous: bool = False,
) -> bool:
    """Reject impossible or expired Mac receipt times before admission."""
    if not is_valid_clock_sample(max_age):
        return False
    elapsed, reason = validate_elapsed_with_sleep(
        received_at,
        received_continuous_at,
        now_monotonic=now,
        now_continuous=now_continuous,
        require_continuous=require_continuous,
    )
    if reason is not None or elapsed is None:
        return False
    return elapsed <= float(max_age)


# Preserve the camera-specific call site while sharing the age rule with initiative.
camera_receipt_is_current = receipt_age_is_current


def prepare_camera_receipt(
    *, robot_id: str, event_id: str, wall_now: float, monotonic_now: float,
    received_at: float, max_age: float, source_identity: tuple[int, int, int] | None,
    receipt_wall_at: float | None = None,
    received_continuous_at: float | None = None,
    now_continuous: float | None = None,
) -> tuple[str, float] | None:
    """Calculate replay identity and original wall time before any SQLite write."""
    if not receipt_age_is_current(
        received_at=received_at,
        now=monotonic_now,
        max_age=max_age,
        received_continuous_at=received_continuous_at,
        now_continuous=now_continuous,
    ):
        return None
    if receipt_wall_at is not None:
        # Invalid supplied provenance is not equivalent to an absent legacy receipt.
        if not is_valid_clock_sample(receipt_wall_at):
            return None
        observed_at = float(receipt_wall_at)
    else:
        if not is_valid_clock_sample(wall_now):
            return None
        try:
            observed_at = wall_now - (monotonic_now - received_at)
        except OverflowError:
            return None
        if not is_valid_clock_sample(observed_at):
            return None
    if source_identity is not None:
        identity = source_identity
        if (type(identity) is not tuple or len(identity) != 3
                or any(type(value) is not int for value in identity)
                or not 0 <= identity[0] <= 0xffffffff
                or not 1 <= identity[1] <= 0xffffffff
                or not 1 <= identity[2] <= 0xffffffffffffffff):
            raise ValueError("Invalid device camera completion identity")
        event_id = (
            f"camera_{robot_id}_{identity[0]:08x}_"
            f"{identity[1]:08x}_{identity[2]:x}"
        )
    return event_id, observed_at
