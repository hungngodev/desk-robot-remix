# Printable passive dock alignment gauge

This is an example **fit tester**, not the final charging dock.

The standard fit-kit exporter generates all three dock STL candidates:

| Exported path (relative to `docs/cad/remixes/`) | Provisional use |
| --- | --- |
| `dock_stls/dock_passive_fit.stl` | Full passive cradle prototype |
| `dock_stls/dock_rail_entry_coupon.stl` | Rail entry coupon |
| `dock_stls/dock_ir_pair_position_coupon.stl` | IR emitter pair position coupon |

The filenames in the manual OpenSCAD examples below are written to the
current directory; the standard exporter places them under `dock_stls/`.
The separate contact recess gauge and AprilTag backplate are listed in the
[complete print inventory](../one_robot_adapter_kit_README.md). None of
these prints approves physical fit, autonomous approach, or charging.

From the repository root, render and print the smaller rail entry coupon:

```sh
openscad --export-format binstl -o dock_rail_entry_coupon.stl \
  -D 'part="dock_rail_entry_coupon"' docs/cad/remixes/dock/dock_passive_fit.scad
```

The default 96 mm track example yields a 126 by 48 by 15 mm coupon,
including the entire flare and 11 mm of straight guide. Measure the actual
track pair against its 114 mm entry mouth and 100 mm straight channel,
then update the track width and clearance parameters. It has no tag,
backstop, contacts, or charging function; passing does not qualify docking.
The default `part="dock_passive_fit"` still renders the full cradle.
`code/scripts/export_fit_kit.py` exports all three dock models, including
the IR pair position coupon described below.

Source: [dock_passive_fit.scad](dock_passive_fit.scad) in the same directory. Change
track_outer_width_mm and side_clearance_each_mm to measured values in
OpenSCAD or Fusion. A 96 mm example outer track width plus 2 mm
clearance per side creates a 100 mm final channel and a flared entry.

The nominal straight channel is the track width plus twice the side clearance;
the entry mouth adds twice the entry flare. With the example values, the
centered, zero-yaw geometric lateral clearance is 9 mm per side at the
mouth and 2 mm per side in the straight channel. A 5 mm offset is therefore
only a candidate entry trial, not a proven seating tolerance. Measure the
actual printed part and robot, including yaw and stopping travel, before
claiming repeatable passive capture or seating.

This model has no live battery contacts, charging circuit or automatic
approach motor permission. The high rear backstop is a convenient
surface for positioning a printed AprilTag board; mark and measure its
side size with calipers for the actual XIAO camera calibration. Do not
print the tag distorted or assume that the backstop is a safe contact stop.

Nominal model geometry checked locally via OpenSCAD's CGAL renderer
and trimesh: **126 by 138 by 93 mm**, single connected watertight
triangle surface. The vertical backstop now has a centered shallow pocket
for a **60 mm black AprilTag with 5 mm white paper border on each side**.
The calibration value `tag_side_mm` is the measured 60 mm black tag, NOT
the 70 mm paper square. Measure the physical camera lateral offset and yaw
relative to the robot's chassis before permitting any docking motion. This is a CAD topology check, not a real fit test or
charger qualification. The example STL is generated separately and may
not be the actual user's eventual dimensions.

To modify it in Fusion 360, import the example STL as a mesh for visual
reference, but use the editable SCAD source and the Fusion assembly guide
for real dimensional revisions; do not blindly scale the mesh and call
it a parametric dock.

See [Fusion assembly](../../FUSION_ONE_ROBOT_ASSEMBLY.md) and
[measurement sheet](../../FUSION_MEASUREMENT_SHEET.md).


## Reversible two beam alignment coupon

The independent NEC transmitter electronics use two physically aimed 38 kHz
channels but their actual emitter carriers, current limiting, vertical aim
and beam overlap are not mechanically qualified. To check a **trial**
left/right separation without modifying or powering the full cradle, export:

```sh
openscad --export-format binstl -o dock_ir_pair_position_coupon.stl \
  -D 'part="dock_ir_pair_position_coupon"' docs/cad/remixes/dock/dock_passive_fit.scad
```

The nominal flat plate uses the same 126 mm dock width and has two
5.5 mm inspection bores at x=14 and x=112 mm, deliberately outside the
71.2 mm AprilTag paper pocket and its white quiet margin. The 98 mm
spacing is a starting reference, NOT measured IR bearing accuracy or
selected emitter housing. Measure the real LED/transmitter carrier,
receiver pair, beam angular response, line of sight to the approaching
pet and screw fit before adapting the final backstop. This coupon has
no emitter electronics, mounting authority, charging contacts or power.
Its exported source and watertight mesh are checked by the regular
`export_fit_kit.py` route.

The procurement pilot reference is the bare Vishay **TSAL6200** 5 mm LED,
not a complete emitter carrier; the 5.5 mm bore is a clearance test only.
One bench Nano ATmega328P per dock supplies the same NEC signal from D3 to
both separately aimed, transistor-driven and current-limited channels.
The two **TSOP38438** receivers belong on the robot behind separate baffles,
not in these emitter coupon bores. This does not select a final driver,
receiver carrier or mount and does not release purchasing or physical fit.


## Source checked, print scale accurate AprilTag paper

The dock vision consumer uses OpenCV's **AprilTag 36h11** dictionary and
the same explicit marker ID in the per robot camera calibration.
The generated artwork uses the installed OpenCV dictionary, not a separately
vendored AprilTag detector. See [OpenCV license](https://github.com/opencv/opencv/blob/4.x/LICENSE)
(Apache-2.0) and [AprilTag source and notice](https://github.com/AprilRobotics/apriltag/blob/master/LICENSE.md)
(BSD-2-Clause). Retain the notices of the exact installed package and applicable
bundled third-party files; this is not a claim that every OpenCV wheel artifact
is covered solely by Apache-2.0.
Do not draw an arbitrary QR pattern or use printer "fit to page" scaling.
Generate a true vector tag directly from the installed OpenCV AprilTag dictionary:

```sh
cd code
uv sync --extra dev --extra vision --python 3.11 --locked
uv run --no-sync python scripts/generate_dock_tag.py --dock-id 1 --marker-id 12 \
  --output ../docs/cad/remixes/dock/tag_dock01_id12.svg
uv run --no-sync python scripts/generate_dock_tag.py --dock-id 1 --marker-id 12 \
  --output ../docs/cad/remixes/dock/tag_dock01_id12.svg --verify
cd ..
```

Use `--verify` to check an existing SVG or `--overwrite` to replace it, never
both. The generator exits 0 on success. Invalid arguments, rejected tag data
and file errors exit 2 with a diagnostic on stderr and no success message.

ID 12 is a **candidate example**, not evidence of a qualified dock.
`tag_assignments.json` now lists one distinct candidate AprilTag 36h11 marker
for each of the five docks. Each manifest row contains `dock_id`, `beacon_id`
and `marker_id`; `beacon_id` equals `dock_id` and corresponds to the robot's
configured NEC `dock_beacon_id`. Each robot's actual `DockCalibration.marker_id` must match
the printed marker on its designated dock. The generator checks the **whole**
five-dock assignment manifest before printing or verifying any tag, rejecting
duplicate optical markers, duplicate beacon IDs, missing docks, and mismatched
dock/marker pairs. The SVG provenance includes the manifest SHA256, so any
assignment change requires fresh print verification and camera calibration.
Change the reviewed candidate manifest and all affected calibrations together;
do not reuse the same black marker pattern on two independent docks.

These assignments remain **candidate only**. They do not prove installed
geometry, physical camera calibration, NEC signal identity, seating or charging.
The tool reads the active SCAD dimensions, prints exactly **60 mm** of
8 by 8 tag modules with a **5 mm white quiet margin on every side**,
and records the SCAD SHA256 inside the invisible SVG description.
The resulting **70 mm** paper art fits the nominal **71.2 mm** registration
pocket, leaving **0.6 mm** slack per side. It never adds a label in
the white quiet margin. Put a human dock ID label outside that border.

Print SVG at **100 percent actual size**, measure the real outer black
square with a ruler or calipers, verify it remains 60 mm after printing,
then confirm the camera's real fitted pose with checkerboard calibration.
The offline checkerboard tool
`code/scripts/calibrate_dock_camera.py` requires `--robot-id` and
`--head-device-id` for the *actual selected pet and fitted Sense head*.
Record their configured identities in every per-pet calibration. Two pets
with the same OV5640 model and JPEG resolution cannot share measured lens
intrinsics or camera-to-chassis offset data. The tool emits
`"measured": false` candidates, not motion approval. The candidate and runtime
loader require integer `"schema_version": 1`. Older unversioned camera files
must be regenerated and physically reviewed; do not blindly relabel old evidence. Only real measured
per-pet lens, mounting and approach trials can justify an operator-reviewed
record. A replaced camera module or remounted head requires fresh
measurements and a new record; nominal model PID alone is not enough.
The SVG byte verifier does **not** measure printed paper, certify camera
pose, command autonomous docking, verify either independent seat switch,
or authorize any contact charging.


## Measured dual NC switch mounting screen

The two normally closed seat switches are independent mechanical safety
inputs. Neither a valid AprilTag nor two optical NEC frames substitutes
for physical switch actuation or verified charging. Before finalizing a
switch bracket, measure the actual physical switch bodies, separation,
positions, pretravel, planned mechanical stop and safe total travel.
After the [locked Python 3.11 setup](../../../../code/README.md), return to
the repository root. Create a **blank** per-dock JSON template with source
hashes from the current CAD, never prefilled sample measurements:

```sh
uv run --project code --no-sync python code/scripts/screen_dock_seat_mechanics.py --template-for-dock 1 --output dock01_measurements.json
```

Enter the actual independent switch and dummy contact carrier dimensions
only after caliper measurements. The generator refuses to overwrite an
existing record, and the validator rejects the blank form. With the completed
user-supplied JSON, run
`uv run --project code --no-sync python code/scripts/screen_dock_seat_mechanics.py --measurements dock01_measurements.json`
from the repository root. The JSON must include `dock_id` (1 through 5),
`cad_source_sha256` of this exact SCAD file,
and **separately for left and right**, each key prefixed `left_` and
`right_`: `switch_center_x_mm` (measured independently from the dock
reference so paired offsets are not silently assumed centered),
`switch_body_width_mm`, `switch_body_height_mm`,
`switch_center_z_mm`, `ir_emitter_center_z_mm`,
`operating_displacement_mm`, `planned_stop_displacement_mm`,
`safe_total_displacement_mm`, and `required_travel_reserve_mm`.
These are distinct mounted bodies, not one nominally repeated switch. The measured
travel reserve must fit both after the operating point and before the
manufacturer's maximum total plunger travel; the program will reject a
hard stop at the switch's travel limit. The mounted IR aperture must also
remain inside the actual backstop height.

The tool rejects missing, ambiguous or stale evidence. It checks both
switch footprints against the actual printed tag pocket, nominal IR hole
positions and available backstop perimeter, plus mechanical travel.
This is a **2D paper clearance screen only**. Do not substitute example
test dimensions for physical calipers, assume an NC contact polarity,
cut unmeasured final switch holes, or energize charge contacts.


## Source linked, nonpowered contact carrier layout preflight

The same read only seat switch program also checks whether the original
**nonconductive** 54 by 25 by 9 mm contact fit coupon can even sit in the
unpowered dock channel without crossing the backstop or the physically
measured robot underside. The source is
[remaining_fit_gauges.scad](../remaining_fit_gauges.scad) and its
`dock_contact_recess_gauge` part. Provide the exact
`contact_cad_source_sha256` of that file with the actual measured
`contact_center_y_mm`, `robot_underside_z_at_stop_mm` (relative to
the desk surface, so the dock base thickness counts), and
`required_contact_top_gap_mm` (at least 2 mm). The chosen example
dimensions used in tests are **synthetic only** and are not docking
measurements. The program explicitly refuses an overlapping backstop,
too narrow rail channel, missing clearance or old file hash.

This screen is only for a dummy **unpowered** gauge, not pogo pins.
It cannot choose electrical contacts, determine polarity, accommodate real
spring stroke, validate the robot's final approaching path, or energize
charger rails. The result always marks `unpowered_contact_floor_layout.physical_contact_mate_verified`
and top-level `charging_authorized` false regardless of apparent envelope fit.

## Spring contact travel remains a separate physical gate

The nominal rail half-angle is atan2(entry_flare_each_mm, entry_flare_run_mm)
(about 10.71 degrees for the example). The low brace begins at y=125 mm and
the high backstop begins at y=133 mm, measured from the entry. These are
CAD surfaces, not measured robot stop positions or supplier spring limits.

For each of the two charging contacts (separate from the NC seat switches),
record the exact part and datasheet, installed free protrusion range P_min
to P_max from the carrier datum, and mating pad gap range G_min to G_max
along that contact's compression axis. Include printed tolerances, pad
height, yaw, mounting variation and measured coast after the earliest seat
switch actuation; do not assume continued drive to the high backstop.
The worst-case compression interval is P_min - G_max to P_max - G_min.
Both endpoints must be inside that contact's manufacturer-recommended
working stroke range, with a measured reserve below the maximum safe travel.
Record force, return, contact bounce and independent NC switch travel at
the actual unpowered stop; reject an open contact or a bottomed spring.
No nominal pogo stroke or force is specified until a contact is selected.

PGOOD is an electrical charger status, not a mechanical contact travel
specification. Neither a CAD mesh nor this interval calculation proves
contact current rating, polarity, net battery charge, or release readiness.
Keep contacts isolated and A12 on HOLD until physical evidence is recorded.
