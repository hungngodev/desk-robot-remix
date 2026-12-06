# Bluino SMARS gripper — topology-repaired derivatives

Derived from **bluino**'s original [SMARS Gripper Arm](https://www.thingiverse.com/thing:4253681/files)
meshes, released under **[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)**.
The unaltered originals remain in [originals/gripper](../../originals/gripper/README.md) with
their original download hashes intact; never modify or delete those originals.

## Validated derivative files

| Part | Original (unchanged) | Validated derivative | Topological check (`closed_mesh_edges`) | Source geometry preserved |
| --- | --- | --- | --- | --- |
| Jaw rack | [arm_rack.stl](../../originals/gripper/arm_rack.stl) (344 tris; zero-area / over-shared facets) | [arm_rack_repaired.stl](arm_rack_repaired.stl) | **Pass**: 334 triangles, 501 manifold edges (`chi = 2`, 0 boundary, 0 nonmanifold, 0 zero-area) | Exact `[36.333, 8.6, 27.497]` mm envelope; 95 rack tooth/upper vertices match within `<= 6e-8` mm |
| Jaw servo case arm | [servo_case_arm.stl](../../originals/gripper/servo_case_arm.stl) (8062 tris; 50 boundary / 63 nonmanifold edges / 7 zero-area) | [servo_case_arm_repaired.stl](servo_case_arm_repaired.stl) | **Pass**: 8028 triangles, 12042 manifold edges (`chi = -4`, 0 boundary, 0 nonmanifold, 0 zero-area) | Exact `[36.0, 29.5, 64.764]` mm envelope; `23.50 x 11.85` mm pocket opening & 3713 flange/ear vertices match within `<= 8e-6` mm |
| Pinion gear | [pinion_gear.stl](../../originals/gripper/pinion_gear.stl) | Original passes unchanged (no repair copy needed) | **Pass**: 1364 triangles, 2046 manifold edges | Exact `[14.16, 4.8, 13.225]` mm envelope |

Provenance digests and structured geometry metrics live in [manifest.json](manifest.json).

## Units and scope boundary (topology != print or mechanical fit)

- **Units:** Binary STLs store unitless coordinates; match the source millimeter scale
  (`[36.333, 8.6, 27.497]` mm rack, `[36.0, 29.5, 64.764]` mm case, `[14.16, 4.8, 13.225]` mm pinion)
  on import and slicing.
- **Slicer qualification remains separate (`slicer_fit_qualified: false`):** Closing manifold edges does not
  verify printer extrusion tolerance, material shrinkage, support interfaces, or backlash.
- **Unpowered & powered fit remain HOLD (`physical_fit_verified: false`):** Print
  [mg90s_pocket_fit_gauges.scad](../mg90s_pocket_fit_gauges.scad) with measured MG90S calipers first,
  then verify unpowered tooth meshing, rack retention, horn centering, and loaded trials per
  [first-gripper-test.md](../../../guides/first-gripper-test.md). Do not scale the rack or pinion globally.
