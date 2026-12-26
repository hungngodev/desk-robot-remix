"""Read-only, source-qualified object recall for a single active robot turn.

This accepts typed observations from the future per-robot spatial store. It
never decodes camera frames, manufactures floor projection, or permits motion.
A remembered position is only a search hint, never proof of arrival.
A qualified 2D floor projection does not measure object thickness, jaw height,
or swept clearance. Pickup must independently qualify its physical geometry.
"""

from __future__ import annotations

from dataclasses import dataclass

from .json_strict import is_finite_number

# Historical descriptions outlive metric search hints. Use the original capture clock.
MAX_SEARCH_HINT_AGE_US = 30_000_000

_MAX_EVIDENCE_ROWS = 128

_SOURCES = frozenset({"camera_seen", "camera_not_seen", "user_reported"})


@dataclass(frozen=True)
class ObjectQuery:
    robot_id: str
    label: str
    session_id: str
    turn_id: str
    origin_id: str
    epoch: int
    anchor_id: str
    calibration_id: str
    camera_boot: int
    host_boot_id: str  # Mac monotonic clock boot, not Sense boot.
    camera_grant: int  # Bump on every consent revoke/regrant.
    created_us: int
    deadline_us: int
    cancelled: bool = False
    created_continuous_us: int | None = None
    deadline_continuous_us: int | None = None


@dataclass(frozen=True)
class ObjectOwner:
    """Fresh identities from the live turn, map, and camera owners."""

    robot_id: str
    session_id: str
    turn_id: str
    origin_id: str
    epoch: int
    anchor_id: str
    calibration_id: str
    camera_boot: int
    host_boot_id: str
    camera_grant: int
    camera_allowed: bool
    memory_allowed: bool


@dataclass(frozen=True)
class ObjectEvidence:
    robot_id: str
    label: str
    source: str  # camera_seen, camera_not_seen, user_reported
    seen_at_wall_s: float  # Descriptive only, never used for live freshness.
    receipt_us: int | None = None  # Trusted Mac monotonic receipt, same host boot.
    origin_id: str | None = None
    epoch: int | None = None
    anchor_id: str | None = None
    calibration_id: str | None = None
    camera_boot: int | None = None
    host_boot_id: str | None = None
    camera_grant: int | None = None
    frame_seq: int | None = None
    floor_mm: tuple[int, int] | None = None
    projection_qualified: bool = False
    confidence: float = 0.0
    # Original capture mapped to the same Mac monotonic host boot. Legacy
    # receipt-only evidence may be historical but never a current sighting.
    captured_us: int | None = None
    # Stationary camera exposure/latency interval when derived from a bracket.
    captured_earliest_us: int | None = None
    captured_latest_us: int | None = None
    # Mac admission time for a human correction, never a camera receipt.
    reported_us: int | None = None
    # Finite positive floor-projection uncertainty (mm); None means unknown, never zero.
    uncertainty_mm: float | None = None
    receipt_continuous_us: int | None = None
    captured_earliest_continuous_us: int | None = None


@dataclass(frozen=True)
class ObjectTarget:
    status: str  # current_sighting, last_seen, user_reported, unknown, rejected
    reason: str
    robot_id: str
    label: str
    source: str | None = None
    seen_at_wall_s: float | None = None
    confirmed_floor_mm: tuple[int, int] | None = None
    search_hint_mm: tuple[int, int] | None = None
    may_execute: bool = False
    arrived: bool = False
    # Bind a resolved target to the exact request. A historical floor hint
    # alone does not authorize reuse after another turn, map or camera grant.
    request_fence: ObjectQuery | None = None
    # Same-host monotonic capture time, only for a qualified historical hint.
    hint_captured_us: int | None = None
    uncertainty_mm: float | None = None


def _identity(value: object) -> bool:
    return type(value) is str and 0 < len(value) <= 96 and "\x00" not in value


def _label(value: object) -> bool:
    return (_identity(value) and len(value) <= 64
            and value[0].isalpha()
            and all(c.isascii() and (c.isalnum() or c in " _") for c in value))


def _valid_request_identity(query: object, owner: object) -> bool:
    """Validate identities before equality checks or any camera inference."""
    return (isinstance(query, ObjectQuery) and isinstance(owner, ObjectOwner)
            and all(_identity(s) for s in (
                query.robot_id, query.session_id, query.turn_id, query.origin_id,
                query.anchor_id, query.calibration_id, query.host_boot_id,
                owner.robot_id, owner.session_id, owner.turn_id, owner.origin_id,
                owner.anchor_id, owner.calibration_id, owner.host_boot_id))
            and _label(query.label)
            and all(type(x) is int and x >= 0 for x in (query.epoch, owner.epoch))
            and all(type(x) is int and 0 <= x <= 0xFFFFFFFF for x in (
                query.camera_boot, query.camera_grant, owner.camera_boot, owner.camera_grant))
            and type(query.cancelled) is bool
            and type(owner.camera_allowed) is bool
            and type(owner.memory_allowed) is bool)


def _floor(value: object) -> bool:
    return (isinstance(value, tuple) and len(value) == 2
            and all(type(v) is int and -100_000 <= v <= 100_000 for v in value))


def _valid_uncertainty(value: object) -> bool:
    if value is None:
        return True
    return is_finite_number(value) and 0 < value <= 1_000_000


def valid_object_evidence(e: object) -> bool:
    if not isinstance(e, ObjectEvidence):
        return False
    if (not _identity(e.robot_id) or not _label(e.label)
            or type(e.source) is not str or e.source not in _SOURCES
            or type(e.seen_at_wall_s) not in (float, int)
            or not 0 <= e.seen_at_wall_s <= 4_102_444_800
            or type(e.confidence) not in (float, int)
            or not 0 <= e.confidence <= 1
            or e.projection_qualified is not True and e.projection_qualified is not False
            or not _valid_uncertainty(e.uncertainty_mm)):
        return False
    if e.source == "user_reported":
        # A human report requires host ordering and never acquires camera/metric proof.
        ordered = (_identity(e.host_boot_id) and type(e.reported_us) is int and e.reported_us >= 0)
        return (ordered and e.receipt_us is None and e.captured_us is None
                and e.captured_earliest_us is None and e.captured_latest_us is None
                and e.camera_boot is None and e.camera_grant is None
                and e.frame_seq is None and e.floor_mm is None
                and e.projection_qualified is False
                and e.uncertainty_mm is None)
    return (e.reported_us is None and type(e.receipt_us) is int and e.receipt_us >= 0
            and (e.captured_us is None or
                 (type(e.captured_us) is int and 0 <= e.captured_us <= e.receipt_us))
            and (e.receipt_continuous_us is None
                 or (type(e.receipt_continuous_us) is int and e.receipt_continuous_us >= 0))
            and (e.captured_earliest_continuous_us is None
                 or (type(e.captured_earliest_continuous_us) is int
                     and e.captured_earliest_continuous_us >= 0
                     and (e.receipt_continuous_us is None
                          or e.captured_earliest_continuous_us <= e.receipt_continuous_us)))
            and (
                (e.captured_earliest_us is None and e.captured_latest_us is None)
                or (
                    type(e.captured_earliest_us) is int
                    and type(e.captured_latest_us) is int
                    and 0 <= e.captured_earliest_us <= e.captured_latest_us <= e.receipt_us
                    and (e.captured_us is None
                         or e.captured_earliest_us <= e.captured_us <= e.captured_latest_us)
                )
            )
            and type(e.camera_boot) is int and 0 <= e.camera_boot <= 0xFFFFFFFF
            and _identity(e.host_boot_id)
            and type(e.camera_grant) is int and 0 <= e.camera_grant <= 0xFFFFFFFF
            and type(e.frame_seq) is int and 0 < e.frame_seq <= 0xFFFFFFFF
            and _identity(e.origin_id) and type(e.epoch) is int and e.epoch >= 0
            and _identity(e.anchor_id) and _identity(e.calibration_id)
            and (e.floor_mm is None or _floor(e.floor_mm))
            and (e.source != "camera_not_seen" or
                 (e.floor_mm is None and e.projection_qualified is False
                  and e.uncertainty_mm is None)))


def _result(
    query: ObjectQuery,
    status: str,
    reason: str,
    selected: ObjectEvidence | None = None,
    *,
    confirmed: tuple[int, int] | None = None,
    hint: tuple[int, int] | None = None,
) -> ObjectTarget:
    robot_id = query.robot_id if isinstance(query, ObjectQuery) else ""
    label = query.label if isinstance(query, ObjectQuery) else ""
    return ObjectTarget(status, reason,
                        robot_id if _identity(robot_id) else "",
                        label if _label(label) else "",
                        selected.source if selected else None,
                        selected.seen_at_wall_s if selected else None,
                        confirmed, hint,
                        request_fence=query if status != "rejected" else None,
                        hint_captured_us=(
                            selected.captured_us if hint is not None and selected else None
                        ),
                        uncertainty_mm=(
                            float(selected.uncertainty_mm)
                            if selected is not None and selected.uncertainty_mm is not None
                            and (confirmed is not None or hint is not None)
                            else None
                        ))


def _request_rejection(
    query: ObjectQuery, owner: ObjectOwner,
    evidence: tuple[ObjectEvidence, ...] | list[ObjectEvidence],
    now_us: int, fresh_us: int, min_confidence: float,
    now_continuous_us: int | None = None,
) -> str | None:
    if (not _valid_request_identity(query, owner)
            or any(type(x) is not int for x in (
                query.created_us, query.deadline_us, now_us, fresh_us))
            or min(query.created_us, now_us) < 0
            or not 1 <= fresh_us <= 5_000_000
            or type(min_confidence) not in (int, float)
            or not 0 < min_confidence <= 1
            or type(evidence) not in (tuple, list) or len(evidence) > _MAX_EVIDENCE_ROWS):
        return "invalid_request_or_evidence_budget"
    if query.cancelled:
        return "cancelled"
    if query.created_us > now_us or query.deadline_us <= now_us:
        return "deadline_or_clock_invalid"
    if (query.created_continuous_us is not None or query.deadline_continuous_us is not None):
        if (type(query.created_continuous_us) is not int
                or type(query.deadline_continuous_us) is not int
                or type(now_continuous_us) is not int
                or query.created_continuous_us < 0
                or query.created_continuous_us > now_continuous_us
                or query.deadline_continuous_us <= now_continuous_us):
            return "deadline_or_clock_invalid"
    if ((query.robot_id, query.session_id, query.turn_id) !=
            (owner.robot_id, owner.session_id, owner.turn_id)):
        return "turn_or_robot_changed"
    if ((query.origin_id, query.epoch, query.anchor_id, query.calibration_id,
         query.camera_boot, query.host_boot_id, query.camera_grant) !=
            (owner.origin_id, owner.epoch, owner.anchor_id, owner.calibration_id,
             owner.camera_boot, owner.host_boot_id, owner.camera_grant)):
        return "origin_map_or_camera_changed"
    if not owner.memory_allowed:
        return "memory_consent_revoked"
    return None


def _matching_records(
    query: ObjectQuery, evidence: tuple[ObjectEvidence, ...] | list[ObjectEvidence], now_us: int,
) -> list[ObjectEvidence]:
    # Reject evidence from another robot even if a store accidentally mixes rows.
    # A receipt in the future of this same Mac monotonic clock is impossible.
    # Do not downgrade it into a historical metric search hint. Other host
    # boots have incomparable monotonic clocks and remain historical only.
    return [e for e in evidence if valid_object_evidence(e)
            and e.robot_id == query.robot_id and e.label == query.label
            and not (e.host_boot_id == query.host_boot_id
                     and e.receipt_us is not None and e.receipt_us > now_us)]


def _same_map(e: ObjectEvidence, query: ObjectQuery) -> bool:
    return ((e.origin_id, e.epoch, e.anchor_id, e.calibration_id) ==
            (query.origin_id, query.epoch, query.anchor_id,
             query.calibration_id))


def _capture_bounds(e: ObjectEvidence) -> tuple[int, int] | None:
    if e.captured_earliest_us is not None and e.captured_latest_us is not None:
        return e.captured_earliest_us, e.captured_latest_us
    if e.captured_us is not None:
        return e.captured_us, e.captured_us
    return None


def _fresh(
    e: ObjectEvidence, query: ObjectQuery, owner: ObjectOwner, now_us: int, fresh_us: int,
    *, now_continuous_us: int | None = None,
) -> bool:
    bounds = _capture_bounds(e)
    cont_ok = True
    if query.created_continuous_us is not None:
        cont_start = e.captured_earliest_continuous_us
        if cont_start is None:
            cont_start = e.receipt_continuous_us
        cont_ok = (
            type(now_continuous_us) is int
            and type(cont_start) is int
            and type(e.receipt_continuous_us) is int
            and query.created_continuous_us <= cont_start
            <= e.receipt_continuous_us <= now_continuous_us
            and now_continuous_us - cont_start <= fresh_us
        )
    elif (e.captured_earliest_continuous_us is not None
          and type(now_continuous_us) is int):
        cont_ok = (
            0 <= now_continuous_us - e.captured_earliest_continuous_us <= fresh_us
        )
    return (owner.camera_allowed and _same_map(e, query)
            and e.camera_boot == query.camera_boot
            and e.host_boot_id == query.host_boot_id
            and e.camera_grant == query.camera_grant
            and e.receipt_us is not None
            and bounds is not None
            and query.created_us <= bounds[0] and bounds[1] <= e.receipt_us <= now_us
            and now_us - bounds[0] <= fresh_us
            and cont_ok)


def _frame_scope(e: ObjectEvidence) -> tuple:
    return (e.host_boot_id, e.camera_boot, e.camera_grant,
            e.origin_id, e.epoch, e.anchor_id, e.calibration_id)


def _frame_identity(e: ObjectEvidence) -> tuple:
    return _frame_scope(e), e.frame_seq


def _capture_conflicts(records: list[ObjectEvidence]) -> dict[tuple, int]:
    # One acquisition window per frame, even across late, negative or uncertain
    # detections. A missing legacy time gives no basis for comparison.
    captures: dict[tuple, tuple[int | None, tuple[int, int] | None]] = {}
    conflicts: dict[tuple, int] = {}
    for e in records:
        bounds = _capture_bounds(e)
        if e.captured_us is None and bounds is None:
            continue
        frame = _frame_identity(e)
        sig = (e.captured_us, bounds)
        if captures.setdefault(frame, sig) != sig:
            scope, seq = frame
            conflicts[scope] = max(conflicts.get(scope, 0), seq)
    return conflicts


def _projected_locations(selected: ObjectEvidence, candidates: list[ObjectEvidence]) -> set:
    # Multiple detections of the same class in one frame do not identify
    # which physical object the user meant. Identical receipts may coalesce.
    return {tuple(e.floor_mm) if e.projection_qualified and e.floor_mm is not None
            else None for e in candidates
            if _frame_identity(e) == _frame_identity(selected)}


def _latest_fresh_frames(
    records: list[ObjectEvidence], seen: list[ObjectEvidence], query: ObjectQuery,
    owner: ObjectOwner, now_us: int, fresh_us: int,
    *, now_continuous_us: int | None = None,
) -> tuple[ObjectEvidence | None, ObjectEvidence | None]:
    positives = [
        e for e in seen
        if _fresh(e, query, owner, now_us, fresh_us, now_continuous_us=now_continuous_us)
    ]
    negatives = [
        e for e in records if e.source == "camera_not_seen"
        and _fresh(e, query, owner, now_us, fresh_us, now_continuous_us=now_continuous_us)
    ]
    # Native camera frames are ordered by frame sequence inside one
    # authenticated camera boot. Inference can finish out of order: the
    # receipt time of an OLD frame cannot override a newer missing-object
    # frame. For conflicting results on the same frame, fail closed.
    latest_seen = max(positives, key=lambda e: (e.frame_seq, e.receipt_us),
                      default=None)
    latest_absent = max(negatives, key=lambda e: (e.frame_seq, e.receipt_us),
                        default=None)
    return latest_seen, latest_absent


def _resolve_current(
    query: ObjectQuery, seen: list[ObjectEvidence], absent_frames: set[tuple],
    latest_seen: ObjectEvidence | None, latest_absent: ObjectEvidence | None,
) -> ObjectTarget | None:
    if (latest_seen is None
            or _frame_identity(latest_seen) in absent_frames
            or (latest_absent is not None and latest_seen.frame_seq <= latest_absent.frame_seq)):
        return None
    # Freshness selects the view, not which objects existed in that view.
    # A conflicting detection from the same frame remains ambiguous even
    # if its individual receipt has aged out.
    locations = _projected_locations(latest_seen, seen)
    if len(locations) > 1:
        return _result(query, "current_sighting", "ambiguous_projected_view", latest_seen)
    if latest_seen.projection_qualified and latest_seen.floor_mm is not None:
        return _result(query, "current_sighting", "fresh_projected_view", latest_seen,
                      confirmed=latest_seen.floor_mm)
    return _result(query, "current_sighting", "fresh_view_no_metric_projection", latest_seen)


def _historical_candidates(seen: list[ObjectEvidence]) -> list[ObjectEvidence]:
    # Historical observations cannot prove where a moved/hidden target is now.
    # A later user correction takes precedence but stays explicitly reported.
    # Wall time is descriptive and may jump backwards. Select the latest
    # frame within each authenticated stream before comparing streams.
    streams: dict[tuple, ObjectEvidence] = {}
    for observation in seen:
        stream = (observation.host_boot_id, observation.camera_boot,
                  observation.camera_grant)
        previous = streams.get(stream)
        rank = (observation.frame_seq, observation.receipt_us,
                observation.seen_at_wall_s)
        if previous is None or rank > (previous.frame_seq, previous.receipt_us,
                                       previous.seen_at_wall_s):
            streams[stream] = observation

    return list(streams.values())


def _select_past(candidates: list[ObjectEvidence]) -> ObjectEvidence | None:
    if len(candidates) == 1:
        return candidates[0]
    if len({e.host_boot_id for e in candidates}) != 1:
        return None
    # A late inference result must not overtake a correction made after capture,
    # and overlapping exposure intervals cannot establish a definite order.
    intervals = [
        (e.reported_us, e.reported_us) if e.source == "user_reported" else _capture_bounds(e)
        for e in candidates
    ]
    if any(b is None for b in intervals):
        return None
    winner_idx = max(range(len(intervals)), key=lambda idx: (intervals[idx][1], intervals[idx][0]))  # type: ignore[index]
    w_lo = intervals[winner_idx][0]  # type: ignore[index]
    for idx, bound in enumerate(intervals):
        if idx != winner_idx and bound[1] >= w_lo:  # type: ignore[index]
            return None
    return candidates[winner_idx]


def _resolve_past(
    query: ObjectQuery, past: ObjectEvidence, seen: list[ObjectEvidence],
    absent_frames: set[tuple], latest_absent: ObjectEvidence | None, now_us: int,
    *, now_continuous_us: int | None = None,
) -> ObjectTarget:
    if _frame_identity(past) in absent_frames:
        return _result(query, "unknown", "contradictory_camera_frame")
    if len(_projected_locations(past, seen)) > 1:
        return _result(query, "last_seen", "ambiguous_projected_view", past)
    metric_hint = (past.projection_qualified and past.floor_mm is not None
                   and _same_map(past, query))
    bounds = _capture_bounds(past)
    cont_hint_ok = True
    if past.captured_earliest_continuous_us is not None and type(now_continuous_us) is int:
        cont_hint_ok = (
            0 <= now_continuous_us - past.captured_earliest_continuous_us
            < MAX_SEARCH_HINT_AGE_US
        )
    elif (query.created_continuous_us is not None
          and past.receipt_continuous_us is not None
          and type(now_continuous_us) is int):
        cont_hint_ok = (
            0 <= now_continuous_us - past.receipt_continuous_us < MAX_SEARCH_HINT_AGE_US
        )
    hint_fresh = (past.host_boot_id == query.host_boot_id
                  and bounds is not None
                  and 0 <= now_us - bounds[0] < MAX_SEARCH_HINT_AGE_US
                  and cont_hint_ok)
    hint = past.floor_mm if metric_hint and hint_fresh else None
    if metric_hint and not hint_fresh:
        return _result(query, "last_seen", "search_hint_expired", past)
    reason = "not_currently_confirmed" if latest_absent else "historical_sighting_only"
    return _result(query, "last_seen", reason, past, hint=hint)


def _resolve_history(
    query: ObjectQuery, seen: list[ObjectEvidence], reports: list[ObjectEvidence],
    absent_frames: set[tuple], latest_absent: ObjectEvidence | None, now_us: int,
    *, now_continuous_us: int | None = None,
) -> ObjectTarget:
    candidates = _historical_candidates(seen)
    if reports:
        candidates.extend(reports)
    else:
        # Camera-only history prefers the running host to prior boots.
        current_host = [e for e in candidates if e.host_boot_id == query.host_boot_id]
        if current_host:
            candidates = current_host
    if not candidates:
        return _result(query, "unknown", "no_qualified_observation")
    past = _select_past(candidates)
    if past is None or (past.host_boot_id == query.host_boot_id
                        and past.reported_us is not None and past.reported_us > now_us):
        # Never fall back to a metric hint when a correction cannot be ordered.
        return _result(query, "last_seen" if seen else "unknown", "historical_order_uncertain")
    if past.source == "user_reported":
        return _result(query, "user_reported", "unverified_user_location", past)
    return _resolve_past(
        query, past, seen, absent_frames, latest_absent, now_us,
        now_continuous_us=now_continuous_us,
    )


def resolve_object_target(
    query: ObjectQuery,
    owner: ObjectOwner,
    evidence: tuple[ObjectEvidence, ...] | list[ObjectEvidence],
    *,
    now_us: int,
    now_continuous_us: int | None = None,
    fresh_us: int = 250_000,
    min_confidence: float = 0.75,
) -> ObjectTarget:
    """Resolve evidence without granting actuation or declaring arrival.

    The owner must be obtained *after* the request starts and checked again by
    the caller after any await. The caller must also reject a superseded owner
    before planning or dispatch, even if this synchronous result was valid.
    """
    # Freeze a bounded snapshot before validation and iteration. An extra row
    # preserves the rejection of oversized inputs without copying an unbounded list.
    if type(evidence) is list:
        evidence = tuple(evidence[:_MAX_EVIDENCE_ROWS + 1])
    rejection = _request_rejection(
        query, owner, evidence, now_us, fresh_us, min_confidence, now_continuous_us,
    )
    if rejection is not None:
        return _result(query, "rejected", rejection)

    records = _matching_records(query, evidence, now_us)
    conflicts = _capture_conflicts(records)
    seen = [e for e in records if e.source == "camera_seen"
            and e.confidence >= min_confidence]
    reports = [e for e in records if e.source == "user_reported"]
    if conflicts:
        # Dropping only the disputed frame would revive an older location.
        seen = [e for e in seen if e.frame_seq > conflicts.get(_frame_scope(e), 0)]
        if not seen and not reports:
            return _result(query, "unknown", "contradictory_camera_frame")
    # Contradictions attach to the frame identity, not receipt freshness.
    absent_frames = {_frame_identity(e) for e in records
                     if e.source == "camera_not_seen"}
    latest_seen, latest_absent = _latest_fresh_frames(
        records, seen, query, owner, now_us, fresh_us,
        now_continuous_us=now_continuous_us,
    )
    current = _resolve_current(query, seen, absent_frames, latest_seen, latest_absent)
    if current is not None:
        return current
    return _resolve_history(
        query, seen, reports, absent_frames, latest_absent, now_us,
        now_continuous_us=now_continuous_us,
    )
