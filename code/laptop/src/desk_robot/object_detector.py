"""Bounded read-only object detection on one authenticated Sense camera frame.

Reuse the existing single-job Vision/YoloWorldVision inference owner. Model
qualification is an operator-supplied gate, not a promise that weights or real
key/candy accuracy were measured. Never dispatch a motor or infer floor pose.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Callable

from .object_targets import (
    ObjectEvidence,
    ObjectOwner,
    ObjectQuery,
    _identity,
    _label,
    _valid_request_identity,
)
from .vision import Detection, Vision, YoloWorldVision, validated_camera_sizes

DEFAULT_FRAME_FRESH_US = 250_000
DEFAULT_MIN_CONFIDENCE = 0.85


@dataclass(frozen=True)
class DetectorFrame:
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
    frame_seq: int
    # Both timestamps must be trusted Mac monotonic times in host_boot_id.
    # Unmapped Sense capture clocks must never be substituted here.
    captured_us: int
    received_us: int
    seen_at_wall_s: float
    jpeg: bytes = field(repr=False)


@dataclass(frozen=True)
class DetectorReceipt:
    status: str  # camera_seen, camera_not_seen, inconclusive, rejected
    reason: str
    evidence: ObjectEvidence | None = None
    box: tuple[float, float, float, float] | None = None
    may_execute: bool = False
    arrived: bool = False
    model_sha256: str | None = None
    model_asset_identity: str | None = None


def _frame_valid(frame: DetectorFrame, query: ObjectQuery, owner: ObjectOwner,
                 *, now_us: int, fresh_us: int) -> str | None:
    if (not all(_identity(s) for s in (
                frame.robot_id, frame.session_id, frame.turn_id, frame.origin_id,
                frame.anchor_id, frame.calibration_id, frame.host_boot_id))
            or type(frame.frame_seq) is not int
            or not 1 <= frame.frame_seq <= 0xFFFFFFFF
            or any(type(x) is not int or not 0 <= x <= 0xFFFFFFFF
                   for x in (frame.camera_boot, frame.camera_grant))
            or type(frame.epoch) is not int or frame.epoch < 0
            or any(type(x) is not int or x < 0
                   for x in (frame.captured_us, frame.received_us))
            or type(frame.seen_at_wall_s) not in (float, int)
            or not 0 <= frame.seen_at_wall_s <= 4_102_444_800):
        return "invalid_frame"
    if (frame.robot_id, frame.session_id, frame.turn_id) != (
            query.robot_id, query.session_id, query.turn_id):
        return "foreign_or_old_turn_frame"
    if (frame.origin_id, frame.epoch, frame.anchor_id,
            frame.calibration_id, frame.camera_boot, frame.host_boot_id,
            frame.camera_grant) != (
            query.origin_id, query.epoch, query.anchor_id,
            query.calibration_id, query.camera_boot, query.host_boot_id,
            query.camera_grant):
        return "camera_or_map_changed"
    if (owner.robot_id, owner.session_id, owner.turn_id) != (
            query.robot_id, query.session_id, query.turn_id):
        return "turn_or_robot_changed"
    if (owner.origin_id, owner.epoch, owner.anchor_id,
            owner.calibration_id, owner.camera_boot, owner.host_boot_id,
            owner.camera_grant) != (
            query.origin_id, query.epoch, query.anchor_id,
            query.calibration_id, query.camera_boot, query.host_boot_id,
            query.camera_grant):
        return "camera_or_map_changed"
    if owner.camera_allowed is not True or owner.memory_allowed is not True:
        return "observation_consent_revoked"
    if (frame.captured_us < query.created_us
            or frame.received_us < frame.captured_us
            or frame.received_us > now_us
            or now_us - frame.captured_us > fresh_us):
        return "stale_or_unmapped_frame"
    return None


def select_unique_detection(
    results: object, label: str, width: int, height: int, threshold: float,
) -> tuple[str, Detection | None]:
    """A low score is uncertain, not a trustworthy negative observation."""
    if type(results) is not list or len(results) > 128:
        return "invalid_detector_result", None
    checked: list[Detection] = []
    for item in results:
        if (type(item) is not Detection or type(item.label) is not str
                or item.label != label
                or (item.observed_label is not None and not _label(item.observed_label))):
            return "invalid_detector_result", None
        box = item.box
        if (type(item.confidence) not in (int, float)
                or not 0 < item.confidence <= 1
                or type(box) is not tuple or len(box) != 4
                or any(type(v) not in (int, float) for v in box)):
            return "invalid_detector_result", None
        x0, y0, x1, y1 = box
        if not 0 <= x0 < x1 <= width or not 0 <= y0 < y1 <= height:
            return "invalid_detector_result", None
        checked.append(item)
    if not checked:
        return "camera_not_seen", None
    best = max(checked, key=lambda d: d.confidence)
    if best.confidence < threshold:
        return "inconclusive_low_confidence", None
    # A weaker distinct candidate still prevents a unique object association.
    # Equal boxes can coalesce only when their appearance cues agree.
    if len({(d.box, d.observed_label) for d in checked}) > 1:
        return "inconclusive_multiple_candidates", None
    # Normalize only after validation and unique candidate selection. Equal
    # numeric boxes must not produce order-dependent types or signed zero.
    x0, y0, x1, y1 = best.box
    box = (float(x0) + 0.0, float(y0) + 0.0, float(x1), float(y1))
    return "camera_seen", Detection(best.label, float(best.confidence), box, best.observed_label)


def _valid_sha256_hex(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 64
        and all(ch in "0123456789abcdefABCDEF" for ch in value)
    )


async def detect_object_frame(
    detector: Vision,
    frame: DetectorFrame,
    query: ObjectQuery,
    owner: ObjectOwner,
    *,
    model_qualified: bool = True,
    qualified_model_sha256: str | None = None,
    model_asset_identity: str | None = None,
    now_us: int,
    clock_us: Callable[[], int],
    request_is_current: Callable[[], bool],
    safety_clear: Callable[[], bool],
    fresh_us: int = DEFAULT_FRAME_FRESH_US,
    timeout_s: float = 2.0,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
) -> DetectorReceipt:
    """Inspect one frame, fail closed on stale completion or human/STOP priority.

    Only a measured and explicitly enabled model can produce camera evidence.
    YoloWorldVision already retains its native single-job semaphore when an
    asyncio waiter times out; this adapter does not create a competing pool.
    """
    def reject(reason: str) -> DetectorReceipt:
        return DetectorReceipt("rejected", reason)

    if (not isinstance(frame, DetectorFrame)
            or not _valid_request_identity(query, owner)
            or type(model_qualified) is not bool
            or (qualified_model_sha256 is not None
                and not _valid_sha256_hex(qualified_model_sha256))
            or (model_asset_identity is not None
                and (type(model_asset_identity) is not str or not model_asset_identity.strip()))
            or type(now_us) is not int or now_us < 0
            or type(fresh_us) is not int or not 1 <= fresh_us <= 5_000_000
            or type(timeout_s) not in (int, float)
            or not 0.01 <= timeout_s <= 5.0
            or type(min_confidence) not in (int, float)
            or not 0 < min_confidence <= 1
            or not callable(clock_us) or not callable(request_is_current)
            or not callable(safety_clear)):
        return reject("invalid_detection_request")
    if model_qualified is not True:
        return reject("detector_not_qualified")
    if query.cancelled:
        return reject("cancelled")
    if (type(query.created_us) is not int or type(query.deadline_us) is not int
            or not 0 <= query.created_us <= now_us < query.deadline_us):
        return reject("deadline_or_clock_invalid")

    last_clock_us = now_us

    def live() -> str | None:
        nonlocal last_clock_us
        try:
            if safety_clear() is not True:
                return "safety_preempted"
            if request_is_current() is not True:
                return "request_invalidated"
            current = clock_us()
        except Exception:
            return "owner_unavailable"
        if type(current) is not int or current < last_clock_us:
            return "invalid_clock"
        last_clock_us = current
        if current >= query.deadline_us:
            return "deadline_expired"
        # Validate capture metadata before doing arithmetic on an untrusted frame.
        if type(frame.captured_us) is not int or frame.captured_us < 0:
            return "invalid_frame"
        if current - frame.captured_us > fresh_us:
            return "frame_expired"
        return _frame_valid(frame, query, owner, now_us=current, fresh_us=fresh_us)

    reason = live()
    if reason:
        return reject(reason)
    loop = asyncio.get_running_loop()
    real_deadline = loop.time() + timeout_s

    async def wait_current(task: asyncio.Task) -> str | None:
        # Cancel the obsolete waiter, not the shielded native decoder or
        # the running YOLO worker. Both retain their own admission slots.
        task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        try:
            while not task.done():
                reason = live()
                if reason:
                    return reason
                remaining = real_deadline - loop.time()
                if remaining <= 0:
                    return "inference_timeout"
                await asyncio.wait((task,), timeout=min(0.025, remaining))
            # The event loop may resume after both the deadline and completion.
            if loop.time() >= real_deadline:
                return "inference_timeout"
            return live()
        finally:
            if not task.done():
                task.cancel()

    expected_sha256: str | None = (
        qualified_model_sha256.lower() if qualified_model_sha256 is not None else None
    )
    resolved_asset_identity = model_asset_identity or getattr(
        detector, "runtime_asset_identity", None
    )
    verify_weights = getattr(detector, "verify_weights_identity", None)
    verify_weights_async = getattr(detector, "verify_weights_async", None)
    requires_provenance = (
        isinstance(detector, YoloWorldVision)
        or qualified_model_sha256 is not None
        or callable(verify_weights)
    )

    async def _verify_weights_bounded() -> tuple[str | None, str | None]:
        if not callable(verify_weights) or expected_sha256 is None:
            return None, "detector_provenance_unverified"
        if callable(verify_weights_async):
            verify_task = asyncio.create_task(verify_weights_async())
        else:
            verify_task = asyncio.create_task(asyncio.to_thread(verify_weights))
        v_reason = await wait_current(verify_task)
        if v_reason:
            return None, v_reason
        if verify_task.cancelled():
            return None, "detector_provenance_unverified"
        try:
            sha = verify_task.result()
        except Exception:
            return None, "detector_provenance_unverified"
        if not _valid_sha256_hex(sha) or sha.lower() != expected_sha256:
            return None, "detector_provenance_unverified"
        if loop.time() >= real_deadline:
            return None, "inference_timeout"
        post_live = live()
        if post_live:
            return None, post_live
        return sha.lower(), None

    verified_sha256: str | None = None
    if requires_provenance:
        verified_sha256, v_err = await _verify_weights_bounded()
        if v_err is not None:
            return reject(v_err)
        if (
            model_asset_identity is not None
            and getattr(detector, "runtime_asset_identity", None)
            not in (None, model_asset_identity)
        ):
            return reject("detector_provenance_unverified")

    validation = asyncio.create_task(
        validated_camera_sizes((frame.jpeg,), max_bytes=4_000_000),
    )
    try:
        reason = await wait_current(validation)
        if reason:
            return reject(reason)
        if validation.cancelled():
            return reject("camera_validation_cancelled")
        ((width, height),) = validation.result()
    except TimeoutError:
        return reject("inference_timeout")
    except RuntimeError:
        return reject("camera_validation_busy")
    except (OSError, ValueError, TypeError):
        return reject("invalid_camera_jpeg")
    reason = live()
    if reason:
        return reject(reason)
    if loop.time() >= real_deadline:
        return reject("inference_timeout")

    # A noncooperative native inference must not retain an obsolete callback.
    # The existing Vision worker, not this coroutine, owns native completion.
    async def predict():
        return await detector.detect(frame.jpeg, query.label)

    task = asyncio.create_task(predict())
    try:
        reason = await wait_current(task)
        if reason:
            return reject(reason)
        if task.cancelled():
            return reject("detector_cancelled")
        # Native completion, not merely request submission, is the receipt.
        try:
            results = task.result()
        except Exception:
            return reject("detector_failed")
        reason = live()
        if reason:
            return reject(reason)
        outcome, best = select_unique_detection(results, query.label, width, height, min_confidence)
        if outcome == "invalid_detector_result":
            return reject(outcome)
        if outcome in ("inconclusive_low_confidence", "inconclusive_multiple_candidates"):
            return DetectorReceipt(
                "inconclusive", outcome,
                model_sha256=verified_sha256,
                model_asset_identity=resolved_asset_identity,
            )
        if requires_provenance:
            _, post_err = await _verify_weights_bounded()
            if post_err is not None:
                return reject(post_err)
        if loop.time() >= real_deadline:
            return reject("inference_timeout")
        reason = live()
        if reason:
            return reject(reason)
        # Source receipt remains the original Mac-frame receipt, NOT the time
        # a delayed model finished. Guide50 must separately project to floor.
        evidence = ObjectEvidence(
            robot_id=query.robot_id, label=query.label, source=outcome,
            seen_at_wall_s=frame.seen_at_wall_s, receipt_us=frame.received_us,
            captured_us=frame.captured_us,
            origin_id=query.origin_id, epoch=query.epoch,
            anchor_id=query.anchor_id, calibration_id=query.calibration_id,
            camera_boot=query.camera_boot, host_boot_id=query.host_boot_id,
            camera_grant=query.camera_grant, frame_seq=frame.frame_seq,
            confidence=float(best.confidence) if best is not None else 1.0,
        )
        return DetectorReceipt(
            outcome, "qualified_frame_detection", evidence,
            best.box if best is not None else None,
            model_sha256=verified_sha256,
            model_asset_identity=resolved_asset_identity,
        )
    except asyncio.CancelledError:
        task.cancel()
        raise
