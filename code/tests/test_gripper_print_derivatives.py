"""Validate topology-repaired gripper derivatives without claiming slicer or physical fit."""

import hashlib
import importlib.util
import json
import math
import struct
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ORIG_DIR = ROOT / "docs/cad/originals/gripper"
REMIX_DIR = ROOT / "docs/cad/remixes/gripper"
MANIFEST_PATH = REMIX_DIR / "manifest.json"


def _export_kit():
    spec = importlib.util.spec_from_file_location(
        "desk_export_fit_kit", ROOT / "code/scripts/export_fit_kit.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _stl_vertices(path: Path) -> list[tuple[float, float, float]]:
    blob = path.read_bytes()
    count = int.from_bytes(blob[80:84], "little")
    verts: set[tuple[float, float, float]] = set()
    for index in range(count):
        offset = 84 + 50 * index + 12
        for corner in range(3):
            verts.add(struct.unpack_from("<fff", blob, offset + 12 * corner))
    return sorted(verts)


def _euler_characteristic(path: Path) -> int:
    blob = path.read_bytes()
    faces = int.from_bytes(blob[80:84], "little")
    verts: set[tuple[float, float, float]] = set()
    edges: set[tuple[tuple[float, float, float], tuple[float, float, float]]] = set()
    for index in range(faces):
        offset = 84 + 50 * index + 12
        pts = tuple(
            struct.unpack_from("<fff", blob, offset + 12 * corner) for corner in range(3)
        )
        for corner in range(3):
            verts.add(pts[corner])
            u, v = pts[corner], pts[(corner + 1) % 3]
            edges.add((u, v) if u < v else (v, u))
    return len(verts) - len(edges) + faces


def test_gripper_originals_remain_unchanged_and_topologically_flagged():
    orig_manifest = json.loads((ORIG_DIR / "source.json").read_text(encoding="utf-8"))
    efk = _export_kit()
    for entry in orig_manifest["files"]:
        path = ORIG_DIR / entry["file"]
        blob = path.read_bytes()
        assert len(blob) == entry["bytes"]
        assert hashlib.sha256(blob).hexdigest() == entry["sha256"]
    assert efk.closed_mesh_edges(ORIG_DIR / "pinion_gear.stl") == 2046
    for failing in ("arm_rack.stl", "servo_case_arm.stl"):
        with pytest.raises(ValueError):
            efk.closed_mesh_edges(ORIG_DIR / failing)


def test_gripper_repaired_derivatives_pass_closed_mesh_and_preserve_bounds():
    efk = _export_kit()
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert manifest["author"] == "bluino"
    assert manifest["license"] == "CC-BY-4.0"
    assert "thing:4253681" in manifest["upstream_source_url"]
    assert manifest["physical_fit_verified"] is False
    assert manifest["slicer_fit_qualified"] is False
    assert manifest["unpowered_fit_qualified"] is False

    for entry in manifest["files"]:
        derivative = REMIX_DIR / entry["file"]
        source = (REMIX_DIR / entry["source_file"]).resolve()
        assert derivative.is_file()
        assert not derivative.is_symlink()
        blob = derivative.read_bytes()
        assert len(blob) == entry["bytes"]
        assert hashlib.sha256(blob).hexdigest() == entry["sha256"]
        assert hashlib.sha256(source.read_bytes()).hexdigest() == entry["source_sha256"]
        assert efk.binary_stl_triangles(derivative) == entry["triangles"]
        assert efk.closed_mesh_edges(derivative) == entry["closed_edges"]
        assert _euler_characteristic(derivative) == entry["euler_characteristic"]
        orig_bounds = efk.mesh_bounds_mm(source, rounded=False)
        deriv_bounds = efk.mesh_bounds_mm(derivative, rounded=False)
        assert orig_bounds["minimum_mm"] == deriv_bounds["minimum_mm"]
        assert orig_bounds["maximum_mm"] == deriv_bounds["maximum_mm"]


def _stl_triangles(path: Path) -> list[tuple[tuple[float, float, float], ...]]:
    blob = path.read_bytes()
    count = int.from_bytes(blob[80:84], "little")
    return [
        tuple(
            struct.unpack_from("<fff", blob, 84 + 50 * index + 12 + 12 * corner)
            for corner in range(3)
        )
        for index in range(count)
    ]


def _servo_pocket_cross_section(path: Path) -> dict[str, object]:
    """Measure both inner X and inner Y servo pocket wall spans at explicit sections."""
    tris = _stl_triangles(path)
    verts = sorted({pt for tri in tris for pt in tri})
    # X walls across pocket core cross-section (y in [-4.67, 7.20], z in [-205, -184]).
    x_walls = sorted({
        round(v[0], 4)
        for v in verts
        if -4.67 <= v[1] <= 7.20 and -205.0 < v[2] < -184.0 and 7.0 < v[0] < 32.0
    })
    # Ray X intersection through pocket center (y = 1.265, z = -195.0).
    x_ray: list[float] = []
    qy, qz = 1.265, -195.0
    for a, b, c in tris:
        d0y, d0z = b[1] - a[1], b[2] - a[2]
        d1y, d1z = c[1] - a[1], c[2] - a[2]
        det = d0y * d1z - d1y * d0z
        if abs(det) < 1e-9:
            continue
        py, pz = qy - a[1], qz - a[2]
        u = (py * d1z - d1y * pz) / det
        v = (d0y * pz - py * d0z) / det
        if u >= -1e-6 and v >= -1e-6 and u + v <= 1 + 1e-6:
            hit_x = (1.0 - u - v) * a[0] + u * b[0] + v * c[0]
            if 7.0 < hit_x < 32.0:
                x_ray.append(round(hit_x, 4))

    # Y walls on explicit pocket side walls (x = 31.1937, z = -183.8157, and y-floor ray).
    y_side_wall: list[float] = []
    for tri in tris:
        if (
            all(abs(pt[2] + 183.8157) < 0.01 and 7.6 <= pt[0] <= 31.3 for pt in tri)
            or all(
                abs(pt[0] - 31.1937) < 0.01 and -207.30 <= pt[2] <= -183.80 for pt in tri
            )
        ):
            y_side_wall.extend(round(pt[1], 4) for pt in tri)
    y_floor_ray: list[float] = []
    qx = 19.44
    for a, b, c in tris:
        d0x, d0z = b[0] - a[0], b[2] - a[2]
        d1x, d1z = c[0] - a[0], c[2] - a[2]
        det = d0x * d1z - d1x * d0z
        if abs(det) < 1e-9:
            continue
        px, pz = qx - a[0], qz - a[2]
        u = (px * d1z - d1x * pz) / det
        v = (d0x * pz - px * d0z) / det
        if u >= -1e-6 and v >= -1e-6 and u + v <= 1 + 1e-6:
            hit_y = (1.0 - u - v) * a[1] + u * b[1] + v * c[1]
            if -5.5 < hit_y < 8.0:
                y_floor_ray.append(round(hit_y, 4))

    assert len(x_walls) == 2 and sorted(set(x_ray)) == x_walls
    assert y_side_wall and y_floor_ray
    y_min, y_max = min(y_side_wall), max(y_side_wall)
    assert sorted(set(y_floor_ray)) == [y_min]
    return {
        "x_walls_mm": x_walls,
        "x_span_mm": round(x_walls[1] - x_walls[0], 4),
        "y_walls_mm": [y_min, y_max],
        "y_span_mm": round(y_max - y_min, 4),
    }


def _assert_servo_pocket_matches_source(
    orig_path: Path, rep_path: Path, *, tol_mm: float = 1e-4,
) -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    case_entry = next(
        entry for entry in manifest["files"] if entry["file"] == "servo_case_arm_repaired.stl"
    )
    expected_x, expected_y = case_entry["geometry_checks"]["servo_pocket_span_mm"]
    orig_sec = _servo_pocket_cross_section(orig_path)
    rep_sec = _servo_pocket_cross_section(rep_path)
    assert orig_sec["x_walls_mm"] == rep_sec["x_walls_mm"]
    assert orig_sec["y_walls_mm"] == rep_sec["y_walls_mm"]
    for a, b in zip(orig_sec["x_walls_mm"], rep_sec["x_walls_mm"], strict=True):
        assert abs(a - b) <= tol_mm
    for a, b in zip(orig_sec["y_walls_mm"], rep_sec["y_walls_mm"], strict=True):
        assert abs(a - b) <= tol_mm
    assert abs(rep_sec["x_span_mm"] - expected_x) <= tol_mm
    assert abs(rep_sec["y_span_mm"] - expected_y) <= tol_mm


def test_gripper_repaired_rack_and_servo_case_preserve_critical_geometry():
    orig_rack = _stl_vertices(ORIG_DIR / "arm_rack.stl")
    rep_rack = _stl_vertices(REMIX_DIR / "arm_rack_repaired.stl")
    tooth_o = [v for v in orig_rack if -217.5 < v[2] < -211.0 and v[0] < 24.5]
    tooth_r = [v for v in rep_rack if -217.5 < v[2] < -211.0 and v[0] < 24.5]
    assert len(tooth_o) == len(tooth_r) == 95
    assert max(math.dist(a, b) for a, b in zip(tooth_o, tooth_r, strict=True)) <= 1e-6

    orig_case_path = ORIG_DIR / "servo_case_arm.stl"
    rep_case_path = REMIX_DIR / "servo_case_arm_repaired.stl"
    _assert_servo_pocket_matches_source(orig_case_path, rep_case_path)

    orig_case = _stl_vertices(orig_case_path)
    rep_case = _stl_vertices(rep_case_path)
    flange_o = [v for v in orig_case if v[0] < 6.4 or v[0] > 32.4]
    flange_r = [v for v in rep_case if v[0] < 6.4 or v[0] > 32.4]
    assert len(flange_o) == len(flange_r) == 3713
    max_diff = max(
        math.dist(a, b) for a, b in zip(flange_o, flange_r, strict=True)
    )
    assert max_diff <= 1e-5


def test_gripper_pocket_geometry_check_rejects_shifted_inner_y_wall(tmp_path):
    """Shifting an inner pocket Y wall without changing outer bounds or X must fail (#579)."""
    efk = _export_kit()
    orig_path = ORIG_DIR / "servo_case_arm.stl"
    rep_path = REMIX_DIR / "servo_case_arm_repaired.stl"
    blob = bytearray(rep_path.read_bytes())
    count = int.from_bytes(blob[80:84], "little")
    shifted_vertices = 0
    for index in range(count):
        tri_off = 84 + 50 * index + 12
        for corner in range(3):
            v_off = tri_off + 12 * corner
            x, y, z = struct.unpack_from("<fff", blob, v_off)
            if abs(y + 4.66) < 0.01 and 6.0 <= x <= 33.0 and -211.0 <= z <= -178.0:
                struct.pack_into("<fff", blob, v_off, x, -4.58, z)
                shifted_vertices += 1
    assert shifted_vertices > 0
    mutated = tmp_path / "servo_case_arm_shifted_y.stl"
    mutated.write_bytes(bytes(blob))

    # Outer bounds and inner X walls are unchanged, proving why Y checks matter.
    assert efk.mesh_bounds_mm(orig_path, rounded=False) == efk.mesh_bounds_mm(
        mutated, rounded=False
    )
    assert efk.closed_mesh_edges(mutated) == 12042
    with pytest.raises(AssertionError):
        _assert_servo_pocket_matches_source(orig_path, mutated)


def test_gripper_builder_guides_link_repaired_derivatives_and_keep_holds():
    readme = (REMIX_DIR / "README.md").read_text(encoding="utf-8")
    assert "CC BY 4.0" in readme
    assert "physical_fit_verified: false" in readme
    assert "slicer_fit_qualified: false" in readme

    for doc_rel, link_prefix in (
        ("docs/cad/FUSION_ONE_ROBOT_ASSEMBLY.md", "remixes/gripper/"),
        ("docs/cad/README.md", "remixes/gripper/"),
        ("docs/guides/first-gripper-test.md", "../cad/remixes/gripper/"),
    ):
        text = (ROOT / doc_rel).read_text(encoding="utf-8")
        assert f"{link_prefix}arm_rack_repaired.stl" in text
        assert f"{link_prefix}servo_case_arm_repaired.stl" in text
        assert f"{link_prefix}README.md" in text


def test_gripper_self_intersection_check_catches_closed_crossing_and_matches_exception(tmp_path):
    """Verify #697: closed_mesh_edges passes crossing shells while self-intersection fails."""
    efk = _export_kit()
    assert efk.mesh_self_intersections(REMIX_DIR / "arm_rack_repaired.stl") == []
    assert efk.mesh_self_intersections(REMIX_DIR / "servo_case_arm_repaired.stl") == [
        (7607, 7647), (7607, 7648),
    ]

    def write_stl(dest: Path, tris: list[tuple[tuple[float, float, float], ...]]):
        buf = bytearray(84 + 50 * len(tris))
        buf[80:84] = len(tris).to_bytes(4, "little")
        for idx, (a, b, c) in enumerate(tris):
            off = 84 + 50 * idx + 12
            struct.pack_into("<fffffffff", buf, off, *a, *b, *c)
        dest.write_bytes(bytes(buf))

    poly = [(0.0, 0.0), (10.0, 0.0), (8.0, 8.0), (12.0, 2.0), (7.0, 6.0), (0.0, 10.0)]
    c_bot, c_top = (2.0, 5.0, 0.0), (2.0, 5.0, 5.0)
    tris = []
    n = len(poly)
    for k in range(n):
        x0, y0 = poly[k]
        x1, y1 = poly[(k + 1) % n]
        b0, b1 = (x0, y0, 0.0), (x1, y1, 0.0)
        t0, t1 = (x0, y0, 5.0), (x1, y1, 5.0)
        tris.append((c_bot, b1, b0))
        tris.append((c_top, t0, t1))
        tris.append((b0, b1, t1))
        tris.append((b0, t1, t0))
    bad_stl = tmp_path / "closed_self_crossing.stl"
    write_stl(bad_stl, tris)
    assert efk.closed_mesh_edges(bad_stl) > 0
    assert efk.mesh_self_intersections(bad_stl) != []
