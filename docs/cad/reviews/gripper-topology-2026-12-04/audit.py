"""Read-only diagnostic of the pinned Bluino meshes; does not repair or export STL."""
from collections import Counter
from hashlib import sha256
import json
from math import ldexp
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "code/scripts"), str(ROOT / "code/laptop/src")]
from export_fit_kit import binary_stl_triangles, closed_mesh_edges, mesh_bounds_mm


def inspect(path):
    blob = path.read_bytes()
    count = binary_stl_triangles(path)
    groups = Counter()
    degenerate = 0
    for i in range(count):
        points = tuple(struct.unpack_from("<fff", blob, 96 + 50 * i + 12 * j)
                       for j in range(3))
        a, b, c = (tuple(int(ldexp(v, 149)) for v in p) for p in points)
        ab = tuple(b[k] - a[k] for k in range(3))
        ac = tuple(c[k] - a[k] for k in range(3))
        normal = (ab[1] * ac[2] - ab[2] * ac[1],
                  ab[2] * ac[0] - ab[0] * ac[2],
                  ab[0] * ac[1] - ab[1] * ac[0])
        if not any(normal):
            degenerate += 1
        else:
            groups[tuple(sorted(points))] += 1
    # Diagnostic only: isolate unique, nonzero-area facet support. These
    # triangles are never saved as a proposed manufacturing derivative.
    incidence = Counter(tuple(sorted((face[i], face[(i + 1) % 3])))
                        for face in groups for i in range(3))
    try:
        strict = {"status": "pass", "edges": closed_mesh_edges(path)}
    except ValueError as error:
        strict = {"status": "rejected", "reason": str(error)}
    return {
        "source": path.relative_to(ROOT).as_posix(),
        "sha256": sha256(blob).hexdigest(),
        "triangles": count,
        "zero_area_triangles": degenerate,
        "duplicate_nonzero_area_triangles": sum(groups.values()) - len(groups),
        "bounds_if_coordinates_are_mm": mesh_bounds_mm(path, rounded=False),
        "strict_existing_checker": strict,
        "unique_nonzero_area_facet_screen": {
            "triangles": len(groups),
            "boundary_edges": sum(n == 1 for n in incidence.values()),
            "nonmanifold_edges": sum(n > 2 for n in incidence.values()),
            "problem_edges": [{"incidence": n, "endpoints": edge}
                              for edge, n in sorted(incidence.items()) if n != 2],
        },
    }


if __name__ == "__main__":
    report = {
        "schema_version": 1,
        "review_date": "2026-12-04",
        "status": "partial_no_validated_derivatives",
        "source_base_sha": "ac5be55ee3064915372659f5d0b8a1b7a3ddecf7",
        "author": "bluino",
        "license": "CC-BY-4.0",
        "source_manifest": "docs/cad/originals/gripper/source.json",
        "unit_status": "STL is unitless; mm interpretation is provisional pending measured servo",
        "meshes": [inspect(ROOT / "docs/cad/originals/gripper" / f"{name}.stl")
                   for name in ("arm_rack", "servo_case_arm", "pinion_gear")],
    }
    output = Path(__file__).with_name("topology.json")
    output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    for mesh in report["meshes"]:
        screen = mesh["unique_nonzero_area_facet_screen"]
        print(Path(mesh["source"]).name, mesh["strict_existing_checker"]["status"],
              f"zero-area={mesh['zero_area_triangles']}",
              f"duplicates={mesh['duplicate_nonzero_area_triangles']}",
              f"boundary={screen['boundary_edges']}",
              f"nonmanifold={screen['nonmanifold_edges']}")
