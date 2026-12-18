"""Check head selection without importing Blender or touching saved CAD."""

import argparse
import ast
import hashlib
import json
import re
import struct
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "code/scripts/render_product_concept.py"


def _capture(root, *args, background=True, fault=None):
    """Exercise argument checks and the output loop without a Blender scene or CAD."""
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    assignments = {ast.unparse(node.targets[0]): i for i, node in enumerate(tree.body)
                   if isinstance(node, ast.Assign)}
    tree.body = (
        tree.body[assignments["parser"]:assignments["scene"]]
        + [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "file_record"]
        + tree.body[assignments["views"]:]
    )
    scene = SimpleNamespace(render=SimpleNamespace())

    def write(filepath):
        path = Path(filepath)
        assert path.parent.parent == root / "build/concepts"
        mode = fault[1] if fault and fault[0] == path.name else None
        if mode == "error":
            raise OSError("synthetic output failure")
        if mode != "missing":
            path.write_bytes(b"" if mode == "empty" else path.name.encode())
        return {"CANCELLED"} if mode == "cancel" else {"FINISHED"}

    def noop(*args):
        pass

    ops = SimpleNamespace(
        render=SimpleNamespace(render=lambda write_still: write(scene.render.filepath)),
        wm=SimpleNamespace(save_as_mainfile=write),
    )
    scope = {
        "ROOT": root, "__file__": str(SCRIPT), "sys": SimpleNamespace(argv=["--", *args]),
        "Path": Path, "argparse": argparse, "hashlib": hashlib, "json": json,
        "tempfile": tempfile, "date": date, "scene": scene, "ink": None, "muted": None,
        "bpy": SimpleNamespace(app=SimpleNamespace(background=background, version_string="fake"),
                               ops=ops),
        "aim": noop, "caption": noop, "clear_text": noop, "sources": [],
        "chassis_dims": [], "head_dims": [1, 2, 3],
    }
    exec(compile(tree, str(SCRIPT), "exec"), scope)


def test_preview_runs_preserve_the_archive_and_each_other(tmp_path, capsys):
    folders = set()
    for args in ((), ("--head", "eva"), ("--head", "sparky")):
        _capture(tmp_path, *args)
        folder = Path(json.loads(capsys.readouterr().out)["output"])
        assert folder not in folders
        folders.add(folder)
        report = json.loads((folder / "evidence.json").read_text())
        assert report["head_case"] == (args[-1] if args else "sparky")
        assert not report["physical_fit_verified"] and report["print_exports"] == []
        entries = [*report["previews"], report["scene"]]
        assert {Path(row["path"]).name for row in entries} == {
            "proposed-robot.png", "side-layout.png", "front-layout.png",
            "top-layout.png", "layout-study.blend",
        }
        for row in entries:
            path = tmp_path / row["path"]
            assert path.parent == folder
            assert hashlib.sha256(path.read_bytes()).hexdigest() == row["sha256"]
    assert not (tmp_path / "docs").exists()


@pytest.mark.parametrize("name", ["side-layout.png", "layout-study.blend"])
@pytest.mark.parametrize("mode, error", [
    ("cancel", RuntimeError), ("missing", FileNotFoundError),
    ("empty", ValueError), ("error", OSError),
])
def test_failed_capture_does_not_report_success(tmp_path, capsys, name, mode, error):
    with pytest.raises(error):
        _capture(tmp_path, fault=(name, mode))
    assert not list(tmp_path.rglob("evidence.json"))
    assert not capsys.readouterr().out


def test_invalid_or_foreground_capture_writes_nothing(tmp_path):
    with pytest.raises(SystemExit):
        _capture(tmp_path, "--head", "unknown")
    with pytest.raises(RuntimeError, match="background"):
        _capture(tmp_path, background=False)
    assert not list(tmp_path.iterdir())


def _head_selection(*, optimize=-1):
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    start = next(i for i, node in enumerate(tree.body)
                 if isinstance(node, ast.Assign)
                 and ast.unparse(node.targets[0]) == "chassis.location.z")
    end = next(i for i, node in enumerate(tree.body)
               if isinstance(node, ast.FunctionDef) and node.name == "box")
    return compile(
        ast.Module(body=tree.body[start + 1:end], type_ignores=[]),
        str(SCRIPT), "exec", optimize=optimize,
    )


def test_rounded_head_never_opens_or_records_eva(tmp_path):
    calls = []
    shell = SimpleNamespace()

    def stl(path, name, material):
        calls.append(path)
        return shell, [56, 52, 54]

    scope = {"args": SimpleNamespace(head="sparky"), "ROOT": tmp_path,
             "stl": stl, "ivory": None}
    exec(_head_selection(), scope)
    assert calls == [tmp_path / "docs/cad/originals/sparky-head/sparky_shell.stl"]
    assert scope["head_dims"] == [56, 52, 54]
    assert shell.location == (0, -0.007, 0.050)


def test_eva_dimensions_follow_transformed_mesh_vertices(tmp_path):
    path = tmp_path / "docs/cad/originals/eva-head/EVA-Robot.3mf"
    path.parent.mkdir(parents=True)
    model = """<model xmlns="urn:test" unit="millimeter"><resources>
      <object id="1"><mesh><vertices>
        <vertex x="0" y="0" z="0"/><vertex x="80" y="0" z="12"/>
        <vertex x="0" y="60" z="50"/>
      </vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>
      <object id="2"><mesh><vertices>
        <vertex x="-1" y="-2" z="-3"/><vertex x="1" y="1" z="1"/>
        <vertex x="2" y="2" z="2"/>
      </vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>
    </resources></model>"""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("3D/3dmodel.model", model)
    sources, meshes = [], []
    scope = {"args": SimpleNamespace(head="eva"), "ROOT": tmp_path,
             "source_record": sources.append, "mesh": lambda *args: meshes.append(args),
             "ivory": None, "ET": ET, "zipfile": zipfile}
    exec(_head_selection(), scope)
    assert sources == [path]
    assert len(meshes) == 2
    assert scope["head_dims"] == [62, 81, 53]


@pytest.mark.parametrize("optimize", [0, 2])
@pytest.mark.parametrize("unit", [' unit="inch"', ""])
def test_eva_rejects_missing_or_wrong_units(tmp_path, optimize, unit):
    path = tmp_path / "docs/cad/originals/eva-head/EVA-Robot.3mf"
    path.parent.mkdir(parents=True)
    model = f"""<model xmlns="urn:test"{unit}><resources>
      <object id="1"><mesh><vertices>
        <vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/>
        <vertex x="0" y="1" z="0"/>
      </vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>
    </resources></model>"""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("3D/3dmodel.model", model)
    meshes = []
    scope = {"args": SimpleNamespace(head="eva"), "ROOT": tmp_path,
             "source_record": lambda path: None, "mesh": lambda *args: meshes.append(args),
             "ivory": None, "ET": ET, "zipfile": zipfile}
    with pytest.raises(ValueError, match="3MF must declare millimeter units"):
        exec(_head_selection(optimize=optimize), scope)
    assert meshes == []


@pytest.mark.parametrize("optimize", [0, 2])
@pytest.mark.parametrize("data", [b"vertex 0 0 0\n" * 4, bytes(84)])
def test_stl_rejects_incomplete_or_empty_triangles(tmp_path, optimize, data):
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    node = next(node for node in tree.body
                if isinstance(node, ast.FunctionDef) and node.name == "stl")
    meshes = []
    scope = {"source_record": lambda path: None, "mesh": lambda *args: meshes.append(args),
             "re": re, "struct": struct}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(SCRIPT), "exec",
                 optimize=optimize), scope)
    path = tmp_path / "invalid.stl"
    path.write_bytes(data)
    with pytest.raises(ValueError, match="STL must contain complete triangles"):
        scope["stl"](path, "invalid", None)
    assert meshes == []
