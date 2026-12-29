"""Shared exposure-compensated motion scoring for camera consumers."""
from dataclasses import dataclass

import numpy as np

DEFAULT_CHANGE_FRACTION = 0.008


def _lighting_transform(a: np.ndarray, b: np.ndarray) -> tuple[float, float, bool]:
    mean_a, mean_b = a.mean(), b.mean()
    x, y = a - mean_a, b - mean_b
    variance_a, variance_b = x @ x, y @ y
    covariance = x @ y
    # A mostly blank desk may have only a few textured cells. Agreement
    # across those cells can still distinguish dimming from a new object.
    if (variance_a > 0 and covariance > 0
            and covariance * covariance >= 0.90 * variance_a * variance_b):
        gain = covariance / variance_a
        if 0.55 <= gain <= 2.5:
            return gain, mean_b - gain * mean_a, True
    return 1.0, float(np.median(b - a)), False


def _signed_mask(delta: np.ndarray, threshold: int) -> bytes:
    mask = np.zeros(delta.shape, dtype=np.uint8)
    mask[delta >= threshold] = 1
    mask[delta <= -threshold] = 2
    return mask.tobytes()


def scene_change_mask(a: bytes, b: bytes, *, threshold: int = 16) -> bytes:
    """Ignore broad lighting shifts while retaining signed localized changes."""
    if type(threshold) is not int or not 1 <= threshold <= 255:
        raise ValueError("Scene change threshold must be an integer in [1, 255]")
    if type(a) is not bytes or type(b) is not bytes:
        raise ValueError("Frame fingerprints must be immutable bytes")
    if len(a) != len(b) or len(a) != 64 * 48:
        raise ValueError("Frame fingerprints have incompatible dimensions")
    return _signed_mask(_exposure_residual(a, b, threshold), threshold)


def _exposure_residual(a: bytes, b: bytes, threshold: int) -> np.ndarray:
    before = np.frombuffer(a, np.uint8).astype(float)
    after = np.frombuffer(b, np.uint8).astype(float)
    gain, offset, _ = _lighting_transform(before, after)
    delta = after - (gain * before + offset)
    clipped = (after <= 8) | (after >= 247)
    if not np.any(clipped & (after != before)) or np.max(np.abs(delta)) < threshold:
        return delta
    # Refit where the camera still has measurable detail, but score every
    # pixel. An object can legitimately cover a saturated highlight.
    valid = ~clipped & (before > 8) & (before < 247)
    if np.count_nonzero(valid) < len(a) // 2:
        return delta
    gain, offset, fitted = _lighting_transform(before[valid], after[valid])
    if not fitted:
        return delta
    adjusted = after - np.clip(gain * before + offset, 0, 255)
    if np.count_nonzero(np.abs(adjusted) >= threshold) < np.count_nonzero(
        np.abs(delta) >= threshold
    ):
        return adjusted
    return delta


def registered_scene_change_mask(a: bytes, b: bytes, *, threshold: int = 16) -> bytes | None:
    """Estimate a bounded global integer translation; score only shared pixels.

    Require distinctive, distributed gradient agreement rather than fitting a
    single moving foreground object. Ambiguous or unsupported shifts return
    None so the caller retains its ordinary exposure-only change mask. This is
    an image registration heuristic, not calibrated camera pose or optical flow.
    """
    if type(threshold) is not int or not 1 <= threshold <= 255:
        raise ValueError("Scene change threshold must be an integer in [1, 255]")
    if type(a) is not bytes or type(b) is not bytes:
        raise ValueError("Frame fingerprints must be immutable bytes")
    if len(a) != 64 * 48 or len(b) != 64 * 48:
        raise ValueError("Frame fingerprints have incompatible dimensions")
    before = np.frombuffer(a, dtype=np.uint8).reshape(48, 64).astype(np.int16)
    after = np.frombuffer(b, dtype=np.uint8).reshape(48, 64).astype(np.int16)
    radius = 6
    # Sample the same interior support for every shift. Gradient signs are
    # insensitive to additive exposure and positive gain, unlike raw pixels.
    yy, xx = np.mgrid[radius:48 - radius - 1:3, radius:64 - radius - 1:3]
    y, x = yy.ravel(), xx.ravel()
    dy, dx = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    dy, dx = dy.ravel(), dx.ravel()
    by, bx = y[None, :] + dy[:, None], x[None, :] + dx[:, None]
    old = np.concatenate((before[y, x + 1] - before[y, x], before[y + 1, x] - before[y, x]))
    new = np.concatenate((after[by, bx + 1] - after[by, bx],
                          after[by + 1, bx] - after[by, bx]), axis=1)
    textured = np.abs(old) >= 12
    matches = (np.sign(new) == np.sign(old)) & (np.abs(new) >= 6)
    quadrant_scores = []
    for top in (False, True):
        for left in (False, True):
            region = ((y < 24) == top) & ((x < 32) == left)
            active = np.tile(region, 2) & textured
            if np.count_nonzero(active) < 16:
                return None
            quadrant_scores.append(matches[:, active].mean(axis=1))
    scores = np.asarray(quadrant_scores).min(axis=0)
    best = int(np.argmax(scores))
    zero = len(scores) // 2
    # A nonzero winner needs support everywhere, clear improvement over no
    # motion, and separation from alternatives (e.g. repetitive stripes).
    if (best == zero or scores[best] < 0.85 or scores[best] - scores[zero] < 0.15
            or scores[best] - np.partition(scores, -2)[-2] < 0.08):
        return None
    sy, sx = int(dy[best]), int(dx[best])
    y0, y1 = max(0, -sy), min(48, 48 - sy)
    x0, x1 = max(0, -sx), min(64, 64 - sx)
    overlap_a = before[y0:y1, x0:x1].astype(np.uint8).tobytes()
    overlap_b = after[y0 + sy:y1 + sy, x0 + sx:x1 + sx].astype(np.uint8).tobytes()
    residual = _signed_mask(_exposure_residual(overlap_a, overlap_b, threshold), threshold)
    # Keep residuals in baseline coordinates for signed persistence. Newly
    # exposed borders lack corresponding evidence and cannot prove motion.
    result = np.zeros((48, 64), dtype=np.uint8)
    result[y0:y1, x0:x1] = np.frombuffer(residual, dtype=np.uint8).reshape(y1 - y0, x1 - x0)
    return result.tobytes()


@dataclass(frozen=True, slots=True)
class KeyframeProposal:
    """A signed change for persistence, or a fully compensated camera move."""

    mask: bytes = b""
    rebase: bool = False

    @property
    def fraction(self) -> float:
        return (len(self.mask) - self.mask.count(0)) / (64 * 48)


def _subcell_translation(after: np.ndarray, delta: np.ndarray) -> bool:
    # Linearized brightness constancy at the midpoint of the exposure-corrected
    # pair. If a single subcell translation explains most of the residual, the
    # scene may have moved with the camera. This is not evidence of body pose.
    slopes = np.stack(np.gradient(after - delta / 2), axis=-1).reshape(-1, 2)
    difference = delta.ravel()
    shift = np.linalg.lstsq(slopes, difference, rcond=None)[0]
    if np.max(np.abs(shift)) > 1:
        return False
    error = difference - slopes @ shift
    return error @ error <= 0.4 * (difference @ difference)


def _flat_patch(frame: np.ndarray) -> np.ndarray:
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(frame, 1, mode="edge"), (3, 3))
    return np.ptp(windows, axis=(-2, -1)) < 18


def _local_change(delta: np.ndarray) -> bytes:
    # Weak contrast needs a stronger neighbor and a low noise floor. Score
    # signed, adjacent cells without joining the end of one row to the next.
    magnitude = np.abs(delta)
    noise = float(np.percentile(magnitude, 90))
    support = magnitude >= max(1.5, 2 * noise)
    min_contrast = max(9, 6 * noise)
    active = np.zeros(delta.shape, dtype=bool)
    for y, x in ((1, 0), (0, 1)):
        left, right = np.s_[:48 - y, :64 - x], np.s_[y:, x:]
        pair = (support[left] & support[right]
                & (magnitude[left] + magnitude[right] >= min_contrast))
        active[left] |= pair
        active[right] |= pair
    return _signed_mask(np.where(active, delta, 0), 1) if active.any() else b""


def propose_keyframe(
    a: bytes, b: bytes, *, min_changed_fraction: float = DEFAULT_CHANGE_FRACTION,
) -> KeyframeProposal:
    """Shared stream and semantic admission on already decoded fingerprints."""
    if type(a) is not bytes or type(b) is not bytes or len(a) != 3072 or len(b) != 3072:
        raise ValueError("Expected immutable 64x48 grayscale fingerprints")
    if a == b:
        return KeyframeProposal()
    delta = _exposure_residual(a, b, 3).reshape(48, 64)
    if np.max(np.abs(delta)) < 4.5:
        return KeyframeProposal()
    broad = np.count_nonzero(np.abs(delta) >= 18) >= min_changed_fraction * delta.size
    if broad:
        registered = registered_scene_change_mask(a, b, threshold=18)
        if registered is not None:
            changed = len(registered) - registered.count(0)
            if changed >= min_changed_fraction * delta.size:
                return KeyframeProposal(registered)
            return KeyframeProposal(rebase=changed == 0)
    elif min_changed_fraction > DEFAULT_CHANGE_FRACTION:
        return KeyframeProposal()
    after = np.frombuffer(b, np.uint8).reshape(48, 64)
    if _subcell_translation(after, delta):
        # Jitter across an edge can look like a new object. Preserve strong
        # changes in a previously smooth patch (or a newly uncovered one).
        flat = _flat_patch(after) | _flat_patch(after - delta)
        independent = np.where(flat & (np.abs(delta) >= 18), delta, 0)
        if min_changed_fraction > DEFAULT_CHANGE_FRACTION:
            if np.count_nonzero(independent) < min_changed_fraction * delta.size:
                return KeyframeProposal()
        return KeyframeProposal(_local_change(independent))
    return KeyframeProposal(_signed_mask(delta, 18) if broad else _local_change(delta))


def change_fraction(a: bytes, b: bytes, *, threshold: int = 16) -> float:
    """Cheap exposure-compensated motion score, not calibrated optical flow."""
    mask = scene_change_mask(a, b, threshold=threshold)
    return (len(mask) - mask.count(0)) / len(mask)


def consistent_change_mask(previous: bytes | None, current: bytes) -> bool:
    """Require half the smaller nonempty changed region to persist with the same sign."""
    if type(current) is not bytes or max(current, default=0) > 2:
        raise ValueError("Invalid signed change mask")
    if previous is None:
        return False
    if type(previous) is not bytes or max(previous, default=0) > 2:
        raise ValueError("Invalid signed change mask")
    if len(previous) != len(current):
        raise ValueError("Change masks have incompatible dimensions")
    overlap = sum(old != 0 and old == new for old, new in zip(previous, current, strict=True))
    smaller = min(len(previous) - previous.count(0), len(current) - current.count(0))
    return smaller > 0 and 2 * overlap >= smaller
