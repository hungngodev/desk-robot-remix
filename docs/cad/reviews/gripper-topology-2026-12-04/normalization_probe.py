"""Blender-only feasibility probe. Outputs rejected scratch meshes under /tmp.

Run with --background --factory-startup --python-exit-code 1 --python FILE.
Never use these probes as manufacturing derivatives. No hole filling, wrapping,
scaling, voxel remeshing or added faces is performed.
"""
import json
from collections import Counter
from hashlib import sha256
from math import ldexp
from pathlib import Path
import struct
import sys

import bmesh
import bpy

ROOT = Path(__file__).resolve().parents[4]
OUT = Path('/tmp/gripper-normalization-probes')
OUT.mkdir(exist_ok=True)
sys.path[:0] = [str(ROOT / 'code/scripts'), str(ROOT / 'code/laptop/src')]
from export_fit_kit import closed_mesh_edges, mesh_bounds_mm

results = {'blender_version': bpy.app.version_string, 'weld_limit_mm': 0.0001,
           'status': 'rejected_not_manufacturing_derivatives', 'meshes': {}}
for name in ('arm_rack', 'servo_case_arm'):
    source = ROOT / 'docs/cad/originals/gripper' / f'{name}.stl'
    blob = source.read_bytes()
    faces = {}
    for i in range(int.from_bytes(blob[80:84], 'little')):
        points = tuple(struct.unpack_from('<fff', blob, 96 + 50 * i + 12 * j)
                       for j in range(3))
        a, b, c = (tuple(int(ldexp(v, 149)) for v in p) for p in points)
        u = tuple(b[k] - a[k] for k in range(3))
        v = tuple(c[k] - a[k] for k in range(3))
        if any((u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])):
            faces[tuple(sorted(points))] = points
    vertices = list(dict.fromkeys(p for face in faces.values() for p in face))
    lookup = {p: i for i, p in enumerate(vertices)}
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], [[lookup[p] for p in f] for f in faces.values()])
    mesh.update()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=0.0001)
    bmesh.ops.dissolve_degenerate(bm, edges=list(bm.edges), dist=0.0001)
    incidence = Counter(len(e.link_faces) for e in bm.edges)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    bm.to_mesh(mesh)
    bm.free()
    candidate = OUT / f'{name}-rejected-probe.stl'
    data = bytearray(b'REJECTED DIAGNOSTIC PROBE NOT FOR PRINTING'.ljust(80, b'\0'))
    data.extend(struct.pack('<I', len(mesh.polygons)))
    for face in mesh.polygons:
        coords = [tuple(mesh.vertices[i].co) for i in face.vertices]
        data.extend(struct.pack('<12fH', *tuple(face.normal),
                                *(v for p in coords for v in p), 0))
    candidate.write_bytes(data)
    try:
        check = {'status': 'pass', 'edges': closed_mesh_edges(candidate)}
    except ValueError as error:
        check = {'status': 'rejected', 'reason': str(error)}
    results['meshes'][name] = {
        'source_sha256': sha256(blob).hexdigest(),
        'probe_sha256': sha256(data).hexdigest(),
        'scratch_probe': str(candidate),
        'boundary_edges': incidence[1],
        'nonmanifold_edges': sum(n for k, n in incidence.items() if k > 2),
        'bounds_if_coordinates_are_mm': mesh_bounds_mm(candidate, rounded=False),
        'strict_existing_checker': check,
    }
report = Path(__file__).with_name('normalization-probe.json')
report.write_text(json.dumps(results, indent=2) + '\n')
print(json.dumps(results, indent=2))
