"""Consolidated pose object contract tests."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from io import BytesIO

import pytest
from desk_robot.config import ConfigurationError, RobotConfig, Settings
from desk_robot.object_detector import DetectorFrame, detect_object_frame
from desk_robot.object_targets import (
    MAX_SEARCH_HINT_AGE_US,
    ObjectEvidence,
    ObjectOwner,
    ObjectQuery,
    resolve_object_target,
)
from desk_robot.spatial_pose import PoseError, PoseFence
from desk_robot.vision import Detection, YoloWorldVision
from PIL import Image

# --- Merged from test_object_detector_provenance.py ---

def _sample_frame():
    buf = BytesIO()
    Image.new("RGB", (40, 30), "white").save(buf, format="JPEG")
    query = ObjectQuery(
        "robot-01", "key", "s1", "t1", "origin-1", 1, "tag-1", "cal-1",
        7, "boot-1", 1, 100, 1_000_000,
    )
    owner = ObjectOwner(
        "robot-01", "s1", "t1", "origin-1", 1, "tag-1", "cal-1",
        7, "boot-1", 1, True, True,
    )
    frame = DetectorFrame(
        "robot-01", "s1", "t1", "origin-1", 1, "tag-1", "cal-1",
        7, "boot-1", 1, 3, 200, 300, 1_800_000_000.0, buf.getvalue(),
    )
    return query, owner, frame


def test_detector_frame_repr_omits_raw_jpeg():
    _, _, frame = _sample_frame()
    assert frame.jpeg.startswith(b"\xff\xd8")
    rendered = repr(frame)
    assert "ff\\xd8" not in rendered and "JFIF" not in rendered
    assert "jpeg=" not in rendered


def test_settings_rejects_invalid_vision_weights_sha256():
    robots = [RobotConfig(id="robot-01", name="Pet", token_env="DESK_ROBOT_HEAD_1_TOKEN")]
    with pytest.raises((ConfigurationError, ValueError), match="64-character SHA-256"):
        Settings(mode="simulation", robots=robots, vision_weights_sha256="not-hex")
    valid = Settings(mode="simulation", robots=robots, vision_weights_sha256="A" * 64)
    assert valid.vision_weights_sha256 == "a" * 64


@pytest.mark.asyncio
async def test_yolo_detector_requires_matching_checkpoint_sha256(tmp_path):
    weights = tmp_path / "yolov8s-worldv2.pt"
    weights.write_bytes(b"fake-yolo-weights-v1")
    digest = hashlib.sha256(b"fake-yolo-weights-v1").hexdigest()
    query, owner, frame = _sample_frame()

    # Arbitrary weights path without expected qualified_model_sha256 is rejected.
    vision = YoloWorldVision(weights, runtime_asset_identity="yolov8s-worldv2+cpu")
    try:
        missing = await detect_object_frame(
            vision, frame, query, owner, model_qualified=True,
            now_us=500, clock_us=lambda: 500,
            request_is_current=lambda: True, safety_clear=lambda: True,
        )
        assert missing.reason == "detector_provenance_unverified"

        # Mismatched expected digest fails closed before inference.
        wrong = await detect_object_frame(
            vision, frame, query, owner, model_qualified=True,
            qualified_model_sha256="0" * 64,
            now_us=500, clock_us=lambda: 500,
            request_is_current=lambda: True, safety_clear=lambda: True,
        )
        assert wrong.reason == "detector_provenance_unverified"

        # Replace predict path to isolate SHA-256 identity binding offline.
        async def fake_detect(_jpeg, _label):
            return [Detection("key", 0.95, (2.0, 2.0, 12.0, 12.0))]

        vision.detect = fake_detect  # type: ignore[method-assign]
        vision.verify_weights_identity()

        matched = await detect_object_frame(
            vision, frame, query, owner, model_qualified=True,
            qualified_model_sha256=digest,
            model_asset_identity="yolov8s-worldv2+cpu",
            now_us=500, clock_us=lambda: 500,
            request_is_current=lambda: True, safety_clear=lambda: True,
        )
        assert matched.status == "camera_seen"
        assert matched.model_sha256 == digest
        assert matched.model_asset_identity == "yolov8s-worldv2+cpu"

        # Replacing the weights file after qualification must fail closed.
        weights.write_bytes(b"tampered-weights-v2")
        tampered = await detect_object_frame(
            vision, frame, query, owner, model_qualified=True,
            qualified_model_sha256=digest,
            now_us=500, clock_us=lambda: 500,
            request_is_current=lambda: True, safety_clear=lambda: True,
        )
        assert tampered.reason == "detector_provenance_unverified"
    finally:
        await vision.close()


# --- Merged from test_object_search_hint_expiry.py ---

@pytest.fixture
def evidence():
    query = ObjectQuery(
        "robot-01", "key", "session", "turn", "origin", 1, "tag", "cal", 1,
        "host", 1, 30_000_000, 32_000_000,
    )
    owner = ObjectOwner(
        "robot-01", "session", "turn", "origin", 1, "tag", "cal", 1,
        "host", 1, True, True,
    )
    seen = ObjectEvidence(
        "robot-01", "key", "camera_seen", 1800000000.0,
        receipt_us=1_000_000, captured_us=1_000_000, origin_id="origin",
        epoch=1, anchor_id="tag", calibration_id="cal", camera_boot=1,
        host_boot_id="host", camera_grant=1, frame_seq=1,
        floor_mm=(120, 220), projection_qualified=True, confidence=0.95,
    )
    return query, owner, seen


@pytest.mark.parametrize("offset, expected", [(-1, (120, 220)), (0, None), (1, None)])
def test_hint_expires_at_capture_age_boundary(evidence, offset, expected):
    query, owner, seen = evidence
    now_us = seen.captured_us + MAX_SEARCH_HINT_AGE_US + offset
    target = resolve_object_target(query, owner, [seen], now_us=now_us)
    assert target.status == "last_seen"
    assert target.search_hint_mm == expected
    assert target.seen_at_wall_s == seen.seen_at_wall_s
    assert target.confirmed_floor_mm is None and not target.may_execute


@pytest.mark.parametrize(("changes", "now_us"), [
    ({"host_boot_id": "previous-host"}, 30_000_000),
    ({"captured_us": None}, 30_000_000),
    ({"receipt_us": 31_000_000}, 31_000_000),
])
def test_unprovable_age_or_delayed_receipt_cannot_renew_hint(evidence, changes, now_us):
    query, owner, seen = evidence
    target = resolve_object_target(query, owner, [replace(seen, **changes)], now_us=now_us)
    assert target.status == "last_seen"
    assert target.reason == "search_hint_expired"
    assert target.search_hint_mm is None
    assert target.seen_at_wall_s == seen.seen_at_wall_s


def test_new_capture_can_replace_expired_hint(evidence):
    query, owner, seen = evidence
    newer = replace(seen, captured_us=30_000_000, receipt_us=30_000_000,
                    frame_seq=2, floor_mm=(240, 320))
    target = resolve_object_target(query, owner, [seen, newer], now_us=31_000_000)
    assert target.status == "last_seen"
    assert target.search_hint_mm == newer.floor_mm
    assert not target.arrived and not target.may_execute


# --- Merged from test_pose_clock_transition.py ---

def packet_1(seq, sample_us, **changes):
    data = dict(robot_id="robot-01", v=2, heading_quality="valid", xy_quality="valid",
                body_boot=9, origin=3, head_boot=12,
                seq=seq, sample_us=sample_us, x_mm=0, y_mm=0, yaw_mrad=0,
                quality="valid")
    data.update(changes)
    return data


@pytest.mark.parametrize("identity", [{"origin": 4}, {"head_boot": 13}])
def test_same_body_boot_transition_does_not_erase_accumulated_lag(identity):
    fence = PoseFence("robot-01")
    fence.observe(packet_1(1, 1_000_000), 100.0)
    fence.observe(packet_1(2, 1_100_000), 100.2)
    with pytest.raises(PoseError, match="re-anchor"):
        fence.observe(packet_1(3, 1_200_000, **identity), 100.5)
    for seq, stamp, sample in [(4, 100.6, 1_300_000), (5, 100.7, 1_400_000)]:
        with pytest.raises(PoseError, match="lags"):
            fence.observe(packet_1(seq, sample, **identity), stamp)
        assert fence.current(stamp) is None
    fence.observe(packet_1(6, 1_800_000, **identity), 100.8)
    fresh = fence.observe(packet_1(7, 1_900_000, **identity), 100.9)
    assert fence.current(100.9) is fresh
    assert fence.needs_reanchor


@pytest.mark.parametrize("identity", [{"origin": 4}, {"head_boot": 13}])
def test_same_body_boot_transition_rejects_implausible_clock_jump(identity):
    fence = PoseFence("robot-01")
    fence.observe(packet_1(1, 1_000_000), 100.0)
    fence.observe(packet_1(2, 1_100_000), 100.1)
    with pytest.raises(PoseError, match="implausibly"):
        fence.observe(packet_1(3, 20_000_000, **identity), 100.2)
    assert fence.current(100.2) is None
    assert fence.last.seq == 2
    with pytest.raises(PoseError, match="re-anchor"):
        fence.observe(packet_1(4, 1_300_000, **identity), 100.3)
    fence.observe(packet_1(5, 1_400_000, **identity), 100.4)
    fresh = fence.observe(packet_1(6, 1_500_000, **identity), 100.5)
    assert fence.current(100.5) is fresh


# --- Merged from test_pose_epoch_replay.py ---

def packet_2(seq, *, body=9, origin=3, head=12):
    return dict(robot_id="robot-01", v=2, heading_quality="valid" if origin else "unavailable",
                xy_quality="valid" if origin else "unavailable", body_boot=body, origin=origin,
                seq=seq, sample_us=seq * 100_000, x_mm=0, y_mm=0,
                yaw_mrad=0, quality="valid" if origin else "unavailable",
                head_boot=head)


def observe(fence, seq, **kwargs):
    return fence.observe(packet_2(seq, **kwargs), 100 + seq / 10)


def transition(fence, seq, **kwargs):
    with pytest.raises(PoseError, match="re-anchor"):
        observe(fence, seq, **kwargs)
    assert fence.current(100 + seq / 10) is None


@pytest.mark.parametrize("changed,replay", [
    ({"origin": 4}, {"head": 13}),
    ({"body": 10}, {"head": 13}),
    ({"head": 13}, {"origin": 4}),
])
def test_retired_identity_cannot_be_recombined(changed, replay):
    fence = PoseFence("robot-01")
    observe(fence, 1)
    original = observe(fence, 2)
    transition(fence, 3, **changed)
    observe(fence, 4, **changed)
    observe(fence, 5, **changed)
    assert fence.current(100.5) is not None
    for seq in (6, 7, 8):
        with pytest.raises(PoseError, match="Retired or failed"):
            observe(fence, seq, **replay)
        assert fence.current(100 + seq / 10) is None
    assert not fence.owns_continuous_receipt(original)


def test_zero_origin_can_report_repeated_pickup_without_reusing_old_origin():
    fence = PoseFence("robot-01")
    observe(fence, 1)
    observe(fence, 2)
    transition(fence, 3, origin=0)
    assert observe(fence, 4, origin=0).quality == "unavailable"
    transition(fence, 5, origin=4)
    observe(fence, 6, origin=4)
    observe(fence, 7, origin=4)
    transition(fence, 8, origin=0)
    assert observe(fence, 9, origin=0).quality == "unavailable"
    assert fence.current(100.9) is None
    transition(fence, 10, origin=5)
    observe(fence, 11, origin=5)
    current = observe(fence, 12, origin=5)
    assert fence.current(101.2) is current
    with pytest.raises(PoseError, match="Retired or failed"):
        observe(fence, 13, origin=4, head=13)


@pytest.mark.parametrize("changed", [{"head": 13}, {"origin": 4}])
def test_body_clock_does_not_restart_when_only_head_or_origin_changes(changed):
    fence = PoseFence("robot-01")
    observe(fence, 1)
    observe(fence, 2)
    with pytest.raises(PoseError, match="sequence"):
        fence.observe(packet_2(1, **changed), 100.3)
    assert fence.last.seq == 2
    assert fence.current(100.3) is None
    transition(fence, 4, **changed)
    observe(fence, 5, **changed)
    current = observe(fence, 6, **changed)
    assert fence.current(100.6) is current
