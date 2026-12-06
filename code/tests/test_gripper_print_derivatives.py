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


def test_gripper_repaired_rack_and_servo_case_preserve_critical_geometry():
    orig_rack = _stl_vertices(ORIG_DIR / "arm_rack.stl")
    rep_rack = _stl_vertices(REMIX_DIR / "arm_rack_repaired.stl")
    tooth_o = [v for v in orig_rack if -217.5 < v[2] < -211.0 and v[0] < 24.5]
    tooth_r = [v for v in rep_rack if -217.5 < v[2] < -211.0 and v[0] < 24.5]
    assert len(tooth_o) == len(tooth_r) == 95
    assert max(math.dist(a, b) for a, b in zip(tooth_o, tooth_r, strict=True)) <= 1e-6

    orig_case = _stl_vertices(ORIG_DIR / "servo_case_arm.stl")
    rep_case = _stl_vertices(REMIX_DIR / "servo_case_arm_repaired.stl")
    pocket_x_o = sorted({
        round(v[0], 4)
        for v in orig_case
        if -4.67 <= v[1] <= 7.20 and -205.0 < v[2] < -184.0 and 7.0 < v[0] < 32.0
    })
    pocket_x_r = sorted({
        round(v[0], 4)
        for v in rep_case
        if -4.67 <= v[1] <= 7.20 and -205.0 < v[2] < -184.0 and 7.0 < v[0] < 32.0
    })
    assert pocket_x_o == pocket_x_r == [7.6937, 31.1937]

    flange_o = [v for v in orig_case if v[0] < 6.4 or v[0] > 32.4]
    flange_r = [v for v in rep_case if v[0] < 6.4 or v[0] > 32.4]
    assert len(flange_o) == len(flange_r) == 3713
    max_diff = max(
        math.dist(a, b) for a, b in zip(flange_o, flange_r, strict=True)
    )
    assert max_diff <= 1e-5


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
