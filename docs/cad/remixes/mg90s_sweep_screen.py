"""Conservative MG90S sweep screen in measured assembly coordinates (mm).

Use separately for lift and jaw in each servo's rotation plane (XY).
Transform all obstacle bounds into that same frame. Reach bounds the radial
centerline; margin must cover all transverse offsets, hardware and measurement
uncertainty. Include the full axial span and ToF optical keepouts. This is only
an analytical rejection screen, never a physical qualification or servo limit.
"""
import argparse
import json
import os
import stat
import sys
from collections.abc import Mapping
from math import ceil, cos, floor, inf, nextafter, radians, sin
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "code/laptop/src"))
from desk_robot.json_strict import (
    is_finite_number,
    loads_strict,
    make_finite_float_parser,
)

REQUIRED_KEEPOUTS = frozenset({f"tof_{lane}" for lane in range(8)} | {"battery_cover"})
MAX_RECORD_BYTES = 1_048_576
# Upper bound for float angle->radian conversion + libm cos/sin error.
_TRIG_REL_RAD_ERR = 1e-15
_TRIG_ABS_ERR = 1e-14


def _outward_down(value: float, steps: int = 2) -> float:
    for _ in range(steps):
        value = nextafter(value, -inf)
    return value


def _outward_up(value: float, steps: int = 2) -> float:
    for _ in range(steps):
        value = nextafter(value, inf)
    return value


def _trig_interval(angle_deg: float, fn) -> tuple[float, float]:
    """Return a conservative [lo, hi] enclosure of exact cos/sin(angle_deg)."""
    if angle_deg % 90 == 0:
        exact = round(fn(radians(angle_deg)))
        return (float(exact), float(exact))
    est = fn(radians(angle_deg))
    err = _TRIG_ABS_ERR + max(abs(angle_deg), 1.0) * _TRIG_REL_RAD_ERR
    return (max(-1.0, _outward_down(est - err)), min(1.0, _outward_up(est + err)))


def _add_scaled_interval(origin: float, reach: float, interval: tuple[float, float]) -> tuple[float, float]:
    lo_t, hi_t = interval
    return (
        _outward_down(origin + _outward_down(reach * lo_t)),
        _outward_up(origin + _outward_up(reach * hi_t)),
    )


def sweep_bounds(pivot, reach, start_deg, end_deg, z_span, margin):
    """Enclose the continuous radial segment sweep with outward rounding bounds."""
    x, y = pivot
    low_z, high_z = z_span
    values = (x, y, reach, start_deg, end_deg, low_z, high_z, margin)
    if not all(is_finite_number(v) for v in values):
        raise ValueError("Sweep dimensions must be finite")
    if not (reach > 0 and margin > 0 and low_z < high_z
            and -360 <= start_deg <= end_deg <= 360 and end_deg - start_deg <= 360):
        raise ValueError("Invalid measured sweep or clearance margin")
    angles = [start_deg, end_deg]
    angles.extend(90 * i for i in range(ceil(start_deg / 90), floor(end_deg / 90) + 1))
    x_los, x_his = [float(x)], [float(x)]
    y_los, y_his = [float(y)], [float(y)]
    for a in angles:
        xl, xh = _add_scaled_interval(float(x), float(reach), _trig_interval(float(a), cos))
        yl, yh = _add_scaled_interval(float(y), float(reach), _trig_interval(float(a), sin))
        x_los.append(xl)
        x_his.append(xh)
        y_los.append(yl)
        y_his.append(yh)
    return (
        (_outward_down(min(x_los) - margin), _outward_down(min(y_los) - margin),
         _outward_down(low_z - margin)),
        (_outward_up(max(x_his) + margin), _outward_up(max(y_his) + margin),
         _outward_up(high_z + margin)),
    )


def overlapping_keepouts(sweep, keepouts):
    """Return every potential interference; touching also fails the screen."""
    if not isinstance(keepouts, Mapping):
        raise TypeError("keepouts_mm must be a mapping")
    if not REQUIRED_KEEPOUTS <= keepouts.keys():
        raise ValueError("All eight ToF keepouts and the battery cover are required")
    for lower, upper in [sweep, *keepouts.values()]:
        if (len(lower) != 3 or len(upper) != 3
                or not all(is_finite_number(v) for v in (*lower, *upper))
                or not all(a < b for a, b in zip(lower, upper, strict=True))):
            raise ValueError("Invalid assembly bounding box")
    low, high = sweep
    return tuple(sorted(name for name, (a, b) in keepouts.items()
                        if all(lo <= hi2 and lo2 <= hi for lo, hi, lo2, hi2
                               in zip(low, high, a, b, strict=True))))


def screen_assembly_record(record):
    """Screen both operator-supplied servo frames, never certify their provenance."""
    revision = record["assembly_revision"]
    if not isinstance(revision, str) or not revision.strip():
        raise ValueError("An aligned assembly revision is required")
    results = {}
    for servo in ("lift", "jaw"):
        frame = record[servo]
        bounds = sweep_bounds(
            frame["pivot_mm"], frame["reach_mm"], frame["start_deg"],
            frame["end_deg"], frame["z_span_mm"], frame["margin_mm"],
        )
        overlaps = overlapping_keepouts(bounds, frame["keepouts_mm"])
        results[servo] = {"bounds_mm": bounds, "potential_overlaps": overlaps}
    return {
        "assembly_revision": revision,
        "input_provenance": "operator_supplied_unverified",
        "screen_scope": "standalone_aabb_rejection_only",
        "physical_qualification": "HOLD",
        "servos": results,
    }


def _read_bounded_regular_file(path: Path, limit: int = MAX_RECORD_BYTES) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("Assembly record must be a regular file")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, limit + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError(f"Assembly record exceeds {limit} byte limit")
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8")
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path, help="Measured aligned assembly JSON")
    args = parser.parse_args()
    try:
        record = loads_strict(
            _read_bounded_regular_file(args.record), parse_float=make_finite_float_parser(),
        )
        result = screen_assembly_record(record)
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError) as exc:
        parser.error(f"MG90S assembly screen HOLD: {exc}")
    print(json.dumps(result, indent=2))
    return int(any(servo["potential_overlaps"] for servo in result["servos"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
