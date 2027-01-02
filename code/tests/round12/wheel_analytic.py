"""Independent geometric wheel/SE(2) calculation; reads prior synthetic traces."""

import argparse
import math
from pathlib import Path

STEP_MM = math.pi * 32.5 / 4075.7728
TRACK_MM = 100.0


def arc(left: float, right: float) -> tuple[float, float, float]:
    # Solve signed concentric circular paths: right arc radius = left radius + track.
    # This yaw follows from differential travel even if the wheel ratio varies.
    # Endpoint x/y assumes constant curvature and is NOT exact through unequal ramps.
    sweep = (right - left) / TRACK_MM
    mean = (right + left) / 2
    if sweep == 0:
        return mean, 0.0, 0.0
    radius = mean / sweep
    # 2 sin^2(sweep/2) avoids catastrophic cancellation near equal travel.
    return radius * math.sin(sweep), 2 * radius * math.sin(sweep / 2) ** 2, sweep


def wrap(angle: float) -> float:
    return math.atan2(math.sin(angle), math.cos(angle))


def place(local: tuple[float, float, float], x0: float, y0: float, a0: float):
    x, y, a = local
    c, s = math.cos(a0), math.sin(a0)
    return x0 + c * x - s * y, y0 + s * x + c * y, wrap(a0 + a)


def project(local: tuple[float, float, float], x0: float, y0: float, a0: float):
    # Independent ideal pinhole basis. Marker initially 220 mm straight ahead.
    # Flat silhouette reference height 10 mm; 3-D block centroid and shadows vary.
    # Only the sign, not exact rendered magnitude, is used as an acceptance oracle.
    x, y, a = place(local, x0, y0, a0)
    target_x, target_y = x0 + 220 * math.cos(a0), y0 + 220 * math.sin(a0)
    c, s = math.cos(a), math.sin(a)
    dx, dy = target_x - (x + 38 * c), target_y - (y + 38 * s)
    z = 10 - 93
    pitch = math.atan2(0.423, 0.906)
    optical_depth = (dx * c + dy * s) * math.cos(pitch) - z * math.sin(pitch)
    assert optical_depth > 0
    focal = 120 / math.tan(math.radians(47))
    return focal * (dx * s - dy * c) / optical_depth


def sign(value: float) -> int:
    return (value > 0) - (value < 0)


def controls():
    # Constant-curvature closed form verification: left stationary, right travels
    # quarter-turn radius TRACK, so midpoint radius TRACK/2 and x=y=TRACK/2.
    quarter = arc(0, TRACK_MM * math.pi / 2)
    assert all(
        abs(got - want) < 1e-10 for got, want in zip(quarter, (50, 50, math.pi / 2), strict=True)
    )
    mirror = arc(TRACK_MM * math.pi / 2, 0)
    assert math.isclose(quarter[0], mirror[0]) and math.isclose(quarter[1], -mirror[1])
    assert math.isclose(quarter[2], -mirror[2])
    straight = arc(10, 10)
    assert straight == (10, 0, 0)
    assert arc(-10, -10) == (-10, 0, 0)
    assert arc(-10, 10)[:2] == (0, 0)
    # Near-straight, nonzero lateral term must not disappear via 1 - cos.
    tiny = arc(10, 10 + 1e-8)
    assert tiny[1] > 0 and math.isclose(tiny[1], 10 * tiny[2] / 2, rel_tol=1e-8)
    one_step = arc(611 * STEP_MM, 612 * STEP_MM)
    assert 0 < 1000 * one_step[2] < 1 and int(1000 * one_step[2]) == 0
    # A proper rotated/translated map preserves differential turn and handedness.
    turn = arc(-611 * STEP_MM, 611 * STEP_MM)
    for x0, y0, a0 in [(300, 300, 0.0), (320, 240, 1.571), (1e3, -1e3, math.pi - 0.1)]:
        x, y, a = place(quarter, x0, y0, a0)
        c, s = math.cos(a0), math.sin(a0)
        assert math.isclose(c * c + s * s, 1, abs_tol=1e-12)  # det(R)=+1
        back_x = c * (x - x0) + s * (y - y0)
        back_y = -s * (x - x0) + c * (y - y0)
        assert math.isclose(back_x, quarter[0], abs_tol=1e-10)
        assert math.isclose(back_y, quarter[1], abs_tol=1e-10)
        assert math.isclose(wrap(place(turn, x0, y0, a0)[2] - a0), turn[2], abs_tol=1e-12)
        assert project(turn, x0, y0, a0) > 0
        assert project(arc(611 * STEP_MM, -611 * STEP_MM), x0, y0, a0) < 0
    wrapped = place(turn, 1000, -1000, math.pi - 0.1)[2]
    print(
        f"BOUNDARIES quarter={quarter}, near-zero lateral={tiny[1]:.12g}mm, "
        f"one-half-step={one_step[2] * 1000:.6f}mrad (quantized=0), wrap={wrapped:.6f}rad"
    )


def analyze(host_path: Path, turn_path: Path):
    host = {}
    rejected = False
    for line in host_path.read_text().splitlines():
        if line.startswith("HOST "):
            left_cmd, right_cmd, lc, rc, x, y, yaw = map(int, line.split()[1:])
            host[left_cmd, right_cmd] = (lc, rc, x, y, yaw)
        elif line.startswith("rejected_opposite_gyro "):
            rejected = True
    assert len(host) == 6 and rejected
    for (left_cmd, right_cmd), (lc, rc, hx, hy, hyaw) in host.items():
        ideal = arc(lc * STEP_MM, rc * STEP_MM)
        dx, dy, theta = ideal
        # Python uses full-precision nominal circumference vs integer nm/count in
        # the host fixture; host outputs quantize mm/mrad and integrate each pair.
        assert abs(theta * 1000 - hyaw) < 1.0
        assert abs(dx - hx) < 2 and abs(dy - hy) < 2
        print(
            f"HOST {left_cmd:3d} {right_cmd:3d} count=({lc},{rc}) nominal=({dx:.6f},{dy:.6f},"
            f"{1000 * theta:.6f}mrad) host=({hx},{hy},{hyaw}mrad) "
            f"ideal_marker={project(ideal, 300, 300, 0):.3f}px"
        )

    pairs = set()
    reverse_turns = straight_controls = 0
    for line in turn_path.read_text().splitlines():
        if "MOTION " not in line:
            continue
        fields = line[line.index("MOTION ") :].split()
        assert len(fields) == 17, (fields, len(fields))
        (
            _,
            backend,
            initial,
            left_cmd,
            right_cmd,
            tag1,
            lc,
            rc,
            hx,
            hy,
            hyaw,
            tag2,
            vx,
            vy,
            vyaw,
            tag3,
            pix,
        ) = fields
        assert (tag1, tag2, tag3) == ("host", "virtual", "pixels")
        initial, left_cmd, right_cmd = int(initial), int(left_cmd), int(right_cmd)
        assert (int(lc), int(rc), int(hx), int(hy), int(hyaw)) == host[left_cmd, right_cmd]
        key = (backend, initial, left_cmd, right_cmd)
        assert key not in pairs
        pairs.add(key)
        dx, dy, theta = arc(int(lc) * STEP_MM, int(rc) * STEP_MM)
        a0 = initial / 1000
        x0, y0 = (300, 300) if initial == 0 else (320, 240)
        expected_pixel = project((dx, dy, theta), x0, y0, a0)
        vdelta, observed = float(vyaw), float(pix)
        assert abs(dx - float(vx)) < 2
        # Arc lateral motion may fall below integer pose resolution. Yaw is decisive.
        if theta:
            assert sign(expected_pixel) == sign(theta)
            assert sign(vdelta) == -sign(theta) == sign(observed)
            assert abs(abs(vdelta) - abs(theta) * 1000) < 2
            reverse_turns += 1
        else:
            assert abs(vdelta) <= 1 and abs(observed) < 1 and abs(expected_pixel) < 1e-10
            straight_controls += 1
    assert len(pairs) == 24 and reverse_turns == 16 and straight_controls == 8
    print(
        "TRACE CHECK",
        len(pairs),
        "unique paired trace rows;",
        reverse_turns,
        "virtual turn reversals;",
        straight_controls,
        "straight/reverse controls",
    )
    print("The CHECK PASS means agreement with the recorded discrepancy, NOT a product pass.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("host", type=Path)
    p.add_argument("turn", type=Path)
    args = p.parse_args()
    controls()
    analyze(args.host, args.turn)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    main()
