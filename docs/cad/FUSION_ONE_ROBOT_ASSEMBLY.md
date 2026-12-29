# Fusion 360 full one-pet assembly guide

## Source provenance gate

Start with the [source register](README.md) and a fresh copy of the
[measurement sheet](FUSION_MEASUREMENT_SHEET.md) for this robot and assembly
revision. Record part markings, units, measurement method and uncertainty.
Keep missing, conflicting or stale inputs on **HOLD**. Keep power disconnected
during fitting. The tray and floor optics below both need design work.

From a clean checkout with OpenSCAD on PATH and the [locked Python 3.11
environment](../../code/README.md) prepared, run at the repository root.

```sh
uv run --project code --no-sync python code/scripts/export_fit_kit.py
uv run --project code --no-sync python code/scripts/export_fit_kit.py --verify
```

Stop on any failure. Keep `fit_kit_manifest.json` with the design as described
in the [adapter guide](remixes/one_robot_adapter_kit_README.md). Use the [A4 overlays](README.md#a4-paper-overlays-for-unpowered-fit-screening)
at actual size and check both horizontal bars (100 and 50 mm) and the vertical
25 mm reference on paper. Never drill from these overlays. Exclude temporary
gauges from the installed parts list.

The [Fusion scaffold](remixes/fusion_one_robot_scaffold.py) checks the twelve
original STL Git blobs before creating a new design and checks generated
references against the manifest when present. Preserve the original licenses
and recheck affected joints before changing any pinned revision. Save and
align its unplaced meshes in steps 1–2, or import them manually once.

## Cozmars packaging comparison before Sparky fallback

Evaluate Cozmars V2 before freezing the saved Sparky shell because its creator
published an editable full robot assembly specifically intended to be adapted to
different electronics. The upstream model repository is
`r-cute/rcute-cozmars-model-v2` at commit
`515f980d4ee91f6a279406085f591b882254aad8`. That revision contains
`cozmars-v2.f3z` Git blob `4ea3952fdc452081dfc711839e8b500e033a20ee`
and `cozmars-v2.step` Git blob
`aabc2da472af675a90ad51e425bd576ba1d31383`. The model repository itself
contains no LICENSE file. The creator's Cozmars V2 distribution page states
Creative Commons Attribution NonCommercial ShareAlike and the related server
repository says commercial use is prohibited.

Treat Cozmars V2 as an external noncommercial packaging reference only for
this personal prototype until its exact CAD redistribution grant is preserved
with the model. Do not copy its F3Z or STEP into this repository, do not
relicense it, and do not make a five robot commercial manufacturing claim from
this comparison. Its original Raspberry Pi Zero, three 9 g servos, N20 motors,
1.14 inch display, 10 by 35 by 65 mm battery and 20 by 35 by 3.5 mm speaker
are not our selected hardware and cannot be used as substitute dimensions.

For the comparison, open the upstream STEP or Fusion assembly separately and
record only measured interface envelopes that matter to this robot: track and
body packaging, front claw clearance, head electronics volume, service access,
wire bend space and center of gravity. Compare those values against the actual
parts entered in `FUSION_MEASUREMENT_SHEET.md`. Preserve the requested fixed
retro TV head, inset monochrome face, XIAO Sense camera and microphone, two
MG90S lift and jaw servos, eight VL53L0X placements and protected power stack.
If Cozmars geometry cannot accept those measured interfaces without violating
its license, appearance, safety clearances or drivetrain assumptions, record
the mismatch and use the already saved Sparky v0.1 head meshes as the fallback
reference. Sparky therefore remains executable fallback geometry, not the
unexamined first choice.

## What is real today

This is the exact mechanical integration plan for the requested **full featured**
one-robot build, not an electronics-free toy. The repository contains original STL
parts, not a dimensionally qualified printable all-in-one assembly. The last
rounded render is a layout drawing using partially illustrative track/arm mounts.

Use the existing printed sources as reference components. Never scale all parts
to fix one servo pocket. Preserve author/source/license information in
the original README files, including noncommercial and share alike restrictions.

| Fusion component | Existing repo file | Basis |
| --- | --- | --- |
| Main chassis | [SMARS_2BJY8-Chassis.stl](originals/smars-stepper/SMARS_2BJY8-Chassis.stl) | ~58.0 by 86.2 by 41.6 mm source extents, verify units |
| Stepper output wheel | [SMARS_28BYJ-48-RearWheel.stl](originals/smars-stepper/SMARS_28BYJ-48-RearWheel.stl) | ~21.0 by 32.5 by 32.5 mm |
| Tracks, compatible slave wheels | [mechanical_track.stl](originals/smars/mechanical_track.stl), [slave_wheel_SL.stl](originals/smars/slave_wheel_SL.stl) | verify mating axle, do not mix original N20 motor wheel |
| Forklift mounting/lift | [fork_lift_e.stl](originals/forklift/fork_lift_e.stl), [fork_lift_f.stl](originals/forklift/fork_lift_f.stl) | alignment to stepper chassis not proven |
| Jaw servo case/rack/pinion | [servo_case_arm.stl](originals/gripper/servo_case_arm.stl), [arm_rack.stl](originals/gripper/arm_rack.stl), [pinion_gear.stl](originals/gripper/pinion_gear.stl); topology-repaired print derivatives: [servo_case_arm_repaired.stl](remixes/gripper/servo_case_arm_repaired.stl), [arm_rack_repaired.stl](remixes/gripper/arm_rack_repaired.stl) ([derivative notes](remixes/gripper/README.md)) | Attributed Bluino CC-BY-4.0 originals preserved; repaired case/rack derivatives pass closed-mesh topology without proving slicer or MG90S fit |
| Rounded shell | [sparky_shell.stl](originals/sparky-head/sparky_shell.stl) | ~56.0 by 52.0 by 54.0 mm |
| Head collar/lid, if used | [sparky_collar.stl](originals/sparky-head/sparky_collar.stl), [sparky_lid.stl](originals/sparky-head/sparky_lid.stl) | their separate mesh origins are not assembly transforms |
| Servo clearance gauge | [mg90s_pocket_fit_gauges.scad](remixes/mg90s_pocket_fit_gauges.scad) | print once before altering jaw servo mount |

## Step-by-step in Fusion

1. Save the scaffold design or a new blank design as **DeskPet01** in millimeters. Under Modify > Change
   Parameters, record measured actual board width, board length, shaft locations,
   screw diameter, servo case length/width and horn center, battery enclosure
   envelope, track outside width, the active Challenge CS20-02P110-04-1X 8-ohm 2 W, 20 × 16 × 4.7 mm rectangular speaker body, solder pads, gasket and cavity, camera assembly
   width/depth and each TENSTAR CJVL53L0XV2 (GY-530 VL53L0X) candidate PCB and lens offset. Set values from
   calipers/vendor STEP models of the **actual purchased breakout**, not guessed
   values from the rendered concept.
2. In the Browser group the parts into eight components named Chassis, Drivetrain, Lift, Gripper,
   Head, Electronics, Range Sensors, Dock. Ground Chassis. For any missing
   STL use **Design > Mesh > Create > Insert Mesh** with Unit Type millimeter.
   STL has no unit metadata. Verify the chassis bounding width is roughly
   58 mm before proceeding. Never treat the original coordinate offsets
   as assembled positions. Use Modify > Move/Copy and align using actual
   axle, shaft and mating geometry. Autodesk help:
   https://help.autodesk.com/cloudhelp/ENU/Fusion-Mesh/files/MESH-INSERT-MESH.htm
3. In the selected **reported-owned 5 V 28BYJ-48 / ULN2003** stepper design (see [stock and cart](../hardware/pip-cart.md) — distinguish stock inspection from any new purchase), install two **28BYJ48** motor envelope
   components and ULN2003 electronics placeholders in the chassis. These are
   reference envelopes, not a released drivetrain qualification, and the firmware
   default (`esp32_full`, `DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED=0`) keeps
   coil energization blocked until an **independent fail-low motor-rail cutoff**
   assembly is designed, fitted, and physically qualified. Record the actual stepper
   body envelope, mounting ear/hole pitch and fastener depth, shaft projection/flat
   and wheel mating, populated ULN2003 height/connector/wire exit envelope, and
   cutoff assembly clearance in [the measurement sheet](FUSION_MEASUREMENT_SHEET.md).
   Do not reuse the fit result for the guarded DC alternative. Align real shaft centers, verify two wheels,
   rear/slave and repeated track links rotate without intersecting chassis.
   Use the SMARS original instructions for exact track piece count; do not
   infer track count from one STL file. Check wheel axle length and fastener
   retention unpowered. Leave output torque for qualified bench testing.
4. Align the two original forklift pieces and three original gripper meshes.
   Assemble the two **positional MG90S** envelopes as Lift and Jaw only.
   Install a sliding rack and servo-driven pinion; use joints for actual
   degrees of freedom. Print the four MG90S pocket coupons first and correct
   only the mounting pocket and horn interface. Do not scale either gear.
   During [isolated commissioning](../hardware/wiring.md#bring-up-and-stopping),
   use [`esp32_servo_center_bench`](../../code/firmware/body/platformio.ini)
   with the motor driver harness disconnected and both horns removed. Center
   one unloaded servo at a time in the fixture. Detach PWM and remove servo
   power before fitting horns. In Fusion, align the pinion shaft to the
   measured rack pitch line and couple a revolute joint to the slider using
   measured travel per degree, not a guessed gear ratio. Use **Inspect >
   Interference** throughout the collision-free measured range for each
   servo and in combined lift/jaw poses. The old nominal 60 to 120 degree
   sweep is not a qualified endpoint pair; do not power the installed
   mechanism at either extreme before measurement.
   With power disconnected, reverse the pinion at multiple rack positions
   and measure lost rack travel, axial/radial play, tooth engagement, rack
   retention and remaining tooth travel at both ends. Check actual printed
   interference and tooth root/tip clearance, horn screw/fastener clearance,
   and repeat with installed FSR, silicone, tail and representative object.
   Record opening and closing backlash separately. Choose safe endpoints
   inside the measured collision-free interval with reserve for backlash,
   print tolerance, cable sweep and loaded deflection. The WROOM measured
   lift and jaw travel/force limits and no-motion commissioning gate stay
   authoritative; a command ACK is not a measured horn position.
5. If the Cozmars comparison requires the fallback, insert the **Sparky v0.1**
   shell as a head reference, with center
   facing the vehicle's forward axis. Preserve its visible outside surface.
   Design a new small solid *adapter plate* between chassis and shell, with
   measured M2/M3 clearance holes and trapped heat-set inserts. Design a
   removable XIAO Sense bracket and SSD1306 bezel inside the head. Do not
   reinterpret the tiny front LED aperture as a verified camera aperture.
   Leave accessible camera view, PDM microphone sound port, speaker rear
   cavity, BOOT button and connectors. Ensure physical access to the Sense
   board's [socket isolation and backfeed checks](../hardware/wiring.md#xiao-external-power-and-sense-sd-j3-acceptance).
6. Add an electronics envelope for WROOM, 2 ULN boards, 2 TCA9548A muxes,
   MAX98357A amp, 3.3 V sensor rail, the actual protected charge and boost
   assembly, strain relief and fused main switch. Design cable passages
   and avoid routing motor current through Dupont signal ribbons. Do not
   put a guessed bare 18650 beside unprotected charging contacts.
7. Place four downward and four outward (front, left, right, rear) VL53L0X
   carriers on range mux `0x70`. Use individually removable brackets. Model
   each connector, cover, actual optical center and full field of view.
   The [adapter](remixes/one_robot_adapter_kit.scad) uses a 25 × 12 mm envelope.
   Its `tof_adjustable` face is upright and its aperture center is 10.5 mm
   above the adapter base datum. Reorient for downward viewing and design
   a retainer from the [measured holes and lens](FUSION_MEASUREMENT_SHEET.md#cjvl53l0xv2-mount-datum-record).
   The base slots do not secure a PCB. Check track and jaw shadows, then
   complete the [floor and stopping checks](#floor-and-stopping-checks).
8. Create small, independent mounting/vent openings for eight capacitive
   touch electrodes, the MAX30102 finger contact pad, APDS9960 gesture sensor,
   two FSR pads (belly and jaw), SHT41 vent, RGB heart, PN532 toy reader,
   tactile bumper switches, encoder magnets and magnetic hat reed sensor.
   Keep the finger/optical sensors accessible to fingers, protect
   microphones from fan and motor vibration, and avoid all exposed mains.
9. Assemble the dock as a **separate component**: guide ramp geometry from
   actual measured overall track width, rigid tag board clearly visible from
   the XIAO camera, and a stopped position that leaves the dock charge
   contacts mechanically recessed. Model electrical contacts only when an
   actual protected, current rated charging path is selected. Before
   cutting the backstop for IR electronics, print the separate unpowered
   `dock_ir_pair_position_coupon` and measure both real emitter carriers,
   independent WROOM receiver views, left/right field overlap and aim.
   Place two electrically independent fail-closed seat switches with measured
   travel and service access; the AprilTag and decoded IR are not seat
   evidence. Complete the [unpowered seat checks](#unpowered-seat-checks).
10. Use **Inspect > Section Analysis** to examine assembly and removable
    service access. Sweep the track and servo models through all allowed
    poses and inspect camera and cliff lens obstructions.
    Record the battery center of mass relative to the track footprint.
    Check [loaded stability](#loaded-whole-robot-static-stability-screen)
    before any loaded grip or moving dock trial.
    Use Mesh > Prepare > Generate Face Groups and Mesh > Modify > Convert Mesh
    only on simplified local shapes you need as Fusion solids. For dense
    curved meshes, keep source STL as mesh reference and model your
    new bracket as a native parametric Fusion solid. Autodesk reference:
    https://www.autodesk.com/support/technical/article/caas/sfdcarticles/sfdcarticles/How-to-Convert-a-Mesh-to-a-BRep-in-Fusion-360.html
11. Export **each physical component separately**, with model origin and
    units recorded, to 3MF or binary STL. Slice the small fit gauge and
    bracket first. Mount against real hardware, remeasure and adjust
    parameter values. Export a final print plate only after you verify
    no missing gear, track, insert, connector or electrical clearance.
12. Record source revision, material, quantity, orientation, fasteners,
    critical dimensions and sliced mass, time and cost per plate. Trace each
    harness end by connector, viewing side, cavity, rail, signal direction,
    logic level, gauge, termination, protection and length against the
    [wiring plan](../hardware/wiring.md). Rehearse isolation, programming
    access, unplugging and teardown before closing the shell.

Use [commissioning and stopping](../hardware/wiring.md#bring-up-and-stopping)
for independent electrical review, fail-low cutoff and isolated tests. Keep
motion disabled and charging contacts unpowered. Record actual results in
[physical trials](../records/physical-trials.csv) under the same assembly ID.
CAD, paper and simulation checks grant no actuation, charging or print release.

## Floor and stopping checks

Use the [height coupons](remixes/vl53l0x_gy530_fit_gauge.scad) unpowered.
35, 45 and 55 mm specify **PCB support rim heights**. Measure from the actual
lens to the desk after installation. Never add an adapter offset to this
height. A vertical lens 10.5 mm above the desk would fail the 30 mm minimum.

1. Record four distinct lens positions on lanes 0–3, each with height
   `h > 0`, tilt `t` from downward vertical and calibrated integer floor
   interval `30 ≤ min ≤ max ≤ 1300` mm. Check both [range limits](../../code/firmware/body/include/TofWireLimits.h)
   and [floor calibration](../../code/firmware/body/lib/BodyControl/BodyControl.cpp).
   In degree mode use the nominal 25° full cone, half-angle `b = 12.5°`.
   Require `0 ≤ t < 90° − b`. Both `h / cos(max(0°, t − b))` and
   `h / cos(t + b)` must fall inside that lane's interval. Repeat at
   tolerance extremes. Inspect the full cone through the cover in every pose.
2. For each forward, reverse, turning and pivot command, plot all loaded
   contacts and lenses about the drive axle midpoint (X forward, Y left).
   Use signed wheel speeds `L,R` in mm/s and positive track center spacing
   `W` in mm. With `v = (L+R)/2` and `w = (R−L)/W`, the velocity at contact
   `(x,y)` is `(v−w y, w x)`. For each moving contact divide that vector by
   its speed `s` to get unit tangent `u`. A stationary trial provides no check.
3. For displacement `d` from contact to lens, count only lanes with
   `abs(d.x u.y − d.y u.x)` within measured lateral detection coverage.
   Use zero until demonstrated and cap coverage at `h tan(b)`. For at least
   one such lane per moving contact, require positive remaining margin
   `d·u − h tan(t+b) − s × latency_ms / 1000 − stop_mm − reserve_mm > 0`.
   The cone setback allows a late floor echo in any direction.
   Use peak speeds, worst positive detection latency and worst measured
   loaded braking distance including coast (positive and at least p95).
   The 10 mm design reserve is provisional. Record the limiting contact
   and lane. Missing measurements, uncovered contacts or failed margins stop
   the check. Repeat after any height or load change.

A partial floor return may hide an edge. Verify each real surface, reflection,
freshness and fault response in isolated, restrained trials with a catch tray.
A straight-line calculation cannot qualify a curved stop or live edge detection.

## Unpowered seat checks

Record dock ID, robot revision and current source and mesh hashes from the
verified kit for the [passive dock](remixes/dock/dock_passive_fit.scad),
IR pair coupon and [dummy contact carrier](remixes/remaining_fit_gauges.scad).
Use dock X left to right across the opening, Y from entry toward the stop
and Z from the desk. Reject stale records. Check worst fit tolerances.

1. In the backstop view draw each real switch body at its own measured
   X/Z center and the two emitter apertures at their individual heights
   and actual spacing. Require left X < right X. Leave ≥4 mm between
   switch bodies and ≥2 mm from each to the backstop edges, full tag
   pocket including quiet zone, brace and aperture rims. Keep apertures
   ≥2 mm above the brace and inside the backstop with ≥2 mm web. Preserve
   the coupon's ≥3 mm webs at the tag and outer edges.
2. For each normally closed switch, measure from its free position. Require
   `operating travel + reserve ≤ stop travel ≤ safe total travel − reserve`
   throughout stop variation, with positive reserve. Check independent
   operation, return, polarity, bounce, wiring, faults and service clearance.
3. Center the nonconductive recess gauge across the clear channel at the
   measured stop Y. Leave ≥2 mm to each rail, entry edge, brace and backstop.
   Require `base thickness + carrier height + required gap ≤ underside Z`
   at the stop, with gap ≥2 mm. Check the swept approach and wire exits.
   Separately measure each actual spring contact's axis, free protrusion,
   mating gap extremes, working compression, safe reserve, force and return
   against its datasheet. The gauge cannot establish seating or electrical
   safety. Never connect a bare cell to live pads.

## Removable cosmetic qualification (G018 / G024)

These are reserved cosmetic interfaces, not fitted hat/ear/antenna geometry
or a qualified personality input. Follow the [product definition](../PRODUCT.md)
and [measurement sheet](FUSION_MEASUREMENT_SHEET.md). Do not release a
costume solely because the bare head or a watertight accessory mesh fits.

For each distinct accessory and allowed combination, model its installed
geometry, installation/removal path, worst measured mounting offset,
retention play, print tolerance and flexible antenna deflection. Compare
the complete swept envelope against the actual assembly, including the
full lift/jaw travel and dock seating path. Check the following against
the undecorated baseline:

| Interface | Required comparison with cosmetic installed |
| --- | --- |
| [Actual fitted Sense camera](../../code/firmware/head/sense/README.md#pin-source-and-allocation) | Measured lens center and horizontal/vertical field of view remain clear across the full image; verify edge/corner targets and absence of new reflections or shadows. Do not assume the supplied camera revision has a particular field angle. |
| Eight VL53L0X lanes (0x70) | All four down, front, left, right and rear optical envelopes remain clear, including reflected IR from costume surfaces; repeat each lane's installed range/validity and controlled edge/obstacle trials under the existing safety procedure. The three read-only lanes gain no motion authority. |
| PDM microphone | Keep the physical sound inlet open and isolated from vibration; GPIO42 clock and GPIO41 data are electrical connections, not extra acoustic ports. Compare capture level, noise, echo and double talk with the existing [Sense AEC procedure](../../code/firmware/head/sense/README.md#live-aec-reference-integrity-bench). |
| Speaker | Preserve the full grille open area, rear cavity, gasket and lead seal; compare audible output, clipping, rattling and barge-in with the same speaker/gain configuration. |
| BOOT (GPIO0), USB and switch | Retain deliberate finger/tool and connector insertion/removal access; the attachment must not press BOOT or obstruct emergency power-off. Check with power disconnected first. |
| Cooling and RF | Keep Sense, WROOM and amplifier cooling paths and their actual Wi-Fi antenna keepouts clear. Compare temperatures and connectivity under the same sustained workload and ambient conditions; a vent visible in CAD is not thermal acceptance. |
| Retention and sensors | Capture magnets mechanically, insulate conductive decorations, and check accidental reed activation, touch, encoder magnets, mechanical snag and loose-part risk. A flexible cosmetic antenna is passive, not a mains probe or a second radio. |
| Terminal IR receivers (`TSOP38438`, dock-compatible only) | For any costume permitted during terminal docking, keep both independent left and right TSOP38438 receiver/baffle aperture envelopes clear (`terminal_ir_left`, `terminal_ir_right`), and compare installed versus bare reception using the existing read-only beacon procedure. Otherwise mark the accessory explicitly incompatible with terminal docking. |

Use the [OpenSCAD costume keepout guard](remixes/costume_keepouts.scad) as a
conservative preflight before exporting any modeled costume. In a common
assembly coordinate frame, supply nonempty swept accessory bounding boxes
expanded for tolerance, play and deflection, and nonempty measured protected
boxes for camera, ToF lanes 0 through 7, PDM inlet, speaker, and the Sense,
WROOM and amplifier cooling paths, in the order returned by `costume_interfaces()`
for an unfitted baseline (without claiming dock compatibility), or pass
`terminal_dock_fitted=true` with records in the order returned by
`terminal_dock_costume_interfaces()` (adding `terminal_ir_left` and
`terminal_ir_right`) for a costume permitted during terminal docking.
Wrap the accessory geometry in `costume_keepout_guard(swept, keepouts, terminal_dock_fitted=...) { ... }`.
Each box is `[minimum_xyz, maximum_xyz]` in millimeters; protected volumes
must include the required clearance. Missing inputs, overlap and even contact
fail the screen. A passing screen only checks the supplied boxes, not whether
they actually enclose the full geometry, optics or airflow; all physical and
other mechanical/RF comparisons above remain mandatory. No default measured
coordinates or release authorization are provided.

Record accessory ID/revision, robot/assembly ID, exact CAD and firmware
revisions, measured offsets and minimum clearances by interface and pose,
baseline and installed measurements, trial conditions, results and evidence.
Keep missing or failed comparisons unqualified; remove the attachment
before powered use rather than relaxing a safety threshold or reusing
bare-head optical/acoustic acceptance. Do not add motion permission or
automatic personality changes from a reed closure. G018 identity and G024
optional input remain independently unqualified until the existing sensor
and interaction evidence supports them.

## Read the automatic battery packaging warning

After exporting provisional OpenSCAD fit coupons, the Fusion scaffold
verifies their mesh hashes and source bounds. The original chassis source
XY envelope is approximately 58.002 by 86.194 mm, with a 103.892 mm
diagonal. The provisional battery tray with mounting tabs spans
107.6 × 40.6 mm. Because this physical span exceeds the
chassis's entire outer planar diagonal, **no flat yaw rotation** can place
the whole tray inside the original chassis outer XY footprint. Tilting
out of plane or external mounting changes the system and still needs
full modeled track, power, cable and stability clearance.

Removing both tabs also fails. For yaw `a` measured from the long chassis
axis, the 91.6 × 40.6 mm base projects `91.6 cos(a) + 40.6 sin(a)` along it
and `91.6 sin(a) + 40.6 cos(a)` across it. From 0° to 15° the length is at
least 91.6 mm. From 15° to 90° the width exceeds 62.9 mm. Compare a low
external cradle, larger chassis or equally rated smaller protected pack
with a redesigned tray. Check the whole interior, dock approach, expansion
space, insulation, fuse, switch, sensor views and loaded stability again.

**Do not silently resize the protected pack, omit charging, cut through
a motor mount, or declare an external battery placement safe.** Use the
full assembly to redesign the battery location with measured connector
bend radius, battery removal, crash protection, track/servo swept space
and real protected charger/boost dimensions. A passing outer bounding
box is never proof of interior fit or charging acceptance.

### Trial saddle on the unmodified stepper chassis

Use the exported `fit_stls/battery_saddle_gauge.stl` for a **stationary,
unpowered dummy trial only**. It exchanges both end tabs for four feet
and two locating keys. Gravity seats the gauge. Nothing locks it down.
The common tray keeps the 2.8 mm floor, 2.4 mm walls, strap slots and
86 × 35 × 14 mm allowance. With 0.4 mm XY clearance per side the open
pocket measures 86.8 × 35.8 × 14 mm. The LPHD7430085 reference body is
86 × 30 × 7.4 mm before leads.

1. In an isolated comparison, hide the original end-tab tray. Leave the
   saddle in its native coordinates. Translate the native chassis mesh by
   `source_chassis_battery_footprint.saddle_trial.chassis_translation_mm`
   from the verified manifest, approximately (0, 249.484421, −26.588383) mm.
   This centers its XY bounds and puts the highest rail at Z = 0. The long
   axis is source Y here. Register the pair together to the vehicle frame.
2. Check both sides at |X| = 27.2 mm, Y = −31 and +16 mm. Each foot
   overlaps a nominal 2.4 × 10 mm strip of top rail. The locating keys
   enter the side openings at Y = −20.4 to +4.6 mm. The floor sits 2.8 mm
   below the rails, the rim 14 mm above. Center an inert body at (0, 0, 3.7)
   mm. Even centered, its ends sit only about 0.097 mm inside the outer
   chassis limits. No connector or strain relief has been fitted.
3. Read `below_rail_projection_gap_mm` in the same record. For straight
   insertion the exporter clips the source facets at the floor bottom and
   the saddle facets below the feet. It compares their projected XY boxes.
   Current separation is about 0.60 mm. A zero result flags possible contact.
   The source has degenerate triangles, so this checks only recorded faces.
   The CAD tests sample all four opposed faces within 0.001 mm of the rail
   plane and flag a +1 mm shift along either X or Y. These are digital checks.

For a local OpenSCAD preview after export, use these paths relative to
`docs/cad/remixes/`. Refresh the translation from the manifest if the source
changes. Keep the meshes separate.

```scad
color("CadetBlue") translate([0, 249.484421, -26.588383])
    import("../originals/smars-stepper/SMARS_2BJY8-Chassis.stl");
color("Goldenrod") import("fit_stls/battery_saddle_gauge.stl");
color("Ivory") translate([-15, -43, 0]) cube([30, 86, 7.4]);
```

| Packaging choice | Dimensional consequence before wiring or protection clearances |
| --- | --- |
| External saddle | 56.8 × 91.6 × 16.8 mm in source XYZ. Each end overhangs 2.703 mm. Recheck the jaw, dock stop and head bridge. |
| Larger body with the original end tabs | Reserve at least 40.6 × 107.6 × 16.8 mm of clear space in this orientation. The current outer length falls short by 21.406 mm even before shell walls. |
| Shorter pack without end tabs | At most 80.594 mm body length along Y using the same walls and XY allowance, even assuming the whole outer length were free. No equally rated protected replacement is established. |

Keep purchase and assembly on hold. Record actual seating, slip and access
in the [measurement sheet](FUSION_MEASUREMENT_SHEET.md). Resolve retention,
impact protection, cable bends, motor and lift sweeps, all eight sightlines,
dock seating, service access and [loaded stability](#loaded-whole-robot-static-stability-screen)
with the complete protected stack before selecting a design.

## Measurements that remain necessary

These are the last actual physical design inputs, not missing theoretical
features: MG90S case and horn, dimensions of delivered XIAO Sense expansion
and camera, current rated battery/boost/charge hardware, full track outer
width and axle geometry, exact 0.96 inch OLED module, 8 ranging PCB carriers
and their mounting standoff, speaker/mic openings, two FSR sizes, and printed
parts tolerances on your chosen filament/printer. Do not replace these with
invented numbers just to output an impressive but unprintable final STL.

## Passive dock test geometry included

The original editable passive alignment gauge is now in
[remixes/dock/dock_passive_fit.scad](remixes/dock/dock_passive_fit.scad).
It intentionally has no electrical contacts and is only a dimensioned
mechanical test piece. Regenerate it with the real track width and
clearance after the track assembly is printed. The example 96 mm model
was checked locally as one watertight mesh, but that example width is
not a measurement of the user's robot.

## Explicit print readiness

* **Raw source print meshes:** present and downloadable, as listed above.
* **Servo fit gauge:** parametric source is present. Nominal local mesh checked.
* **One integrated printer-ready full robot set:** NOT present.
* **One assembled working robot:** NOT present.
* **Charging dock with a safe qualified charger:** NOT present.
* **Fusion native combined assembly (.f3d):** NOT present.

Sources/licensing: docs/cad/README.md and the individual original-source
README files. This guide is a reproducible mechanical work order and does not
claim the user's physical fit has passed.


## Loaded whole-robot static stability screen

The original SMARS chassis cannot contain the provisional protected power
tray flat within its XY footprint. Any outboard battery relocation or lifted
jaw changes the robot's stability and desk-edge clearance. Do not solve
battery packaging with an unsupported overhanging cell.

Use X forward, Y left, Z up, millimeters and grams. Bind every record to
the same robot and saved assembly revision. Check **stowed empty, key grasp
extended, wrapped candy lifted and stopped at dock** separately. Include
other critical poses along the path.

1. For each pose draw the convex hull around at least three distinct,
   noncollinear measured XY contacts carrying upward load on Z=0. Include
   loaded track, wheel, caster or dock supports only on that plane. Exclude
   lateral stops, unloaded contacts and elevated guides. Never combine poses.
   If support depends on other reactions, this calculation cannot clear it.
2. List each mass and XYZ center once for body/tracks, complete power stack,
   fixed head, lift/gripper, sensors/wires and payload. Include hardware.
   Use positive masses with centers above Z=0, except zero payload when
   empty. Use actual key and candy masses. Keep fixed centers and all robot
   masses unchanged across poses. Only articulated and payload centers move.
3. Calculate each coordinate of the combined center `(x,y,z)` as
   `sum(mass × coordinate) / sum(mass)`. Record maximum absolute measured
   roll `r` and pitch `p` (each 0–25°) and the required static reserve
   (2–100 mm). Outside these screening bounds keep the design on hold.
4. In degree mode draw the four corners given by all sign combinations of
   `x ± z tan(p)/cos(r)` and `y ± z tan(r)/cos(p)`. This rectangle covers
   coupled tilt in either rotation order. Record the smallest inward signed
   perpendicular distance from any corner to any hull edge line. Reject a
   pose if this falls below the reserve, including any point outside.

This checks static geometry only. Verify real weight distribution, dynamic
tipping, stopping and edge behavior separately under commissioning controls.

## DRX-768 MG90S assembly sweep: HOLD (DRX-1797)

The Fusion scaffold imports unaligned reference components. It does not
measure installed pivots or execute a sweep on those components. The
standalone `mg90s_sweep_screen.py` helper is a conservative AABB rejection
screen, not an integrated Fusion interference check or physical qualification.

After aligning the actual measured robot, save an operator-supplied JSON
record outside the repository with a nonempty `assembly_revision` identifying
the exact saved CAD revision, and separate `lift` and `jaw` objects.
Each object requires:

* `pivot_mm`: two coordinates in its own rotation-plane XY frame.
* `reach_mm`: positive radial centerline reach.
* `start_deg` and `end_deg`: measured ordered travel endpoints in that frame.
* `z_span_mm`: ordered lower and upper axial bounds.
* `margin_mm`: positive allowance for transverse geometry, hardware,
  measurement uncertainty, tolerances and deflection.
* `keepouts_mm`: mapping of `tof_0` through `tof_7` (including each full
  optical envelope), `battery_cover`, and any additional relevant obstacles
  to their lower and upper XYZ bounds, all in that servo's same frame.

Do not use the imported STL coordinates, supplier nominal dimensions or
synthetic test fixtures as installed measurements. Preserve the exact
assembly revision, transform and measurement method with the record.

From the repository root, substitute the saved record’s actual path.

```sh
python3 docs/cad/remixes/mg90s_sweep_screen.py /path/to/measured-assembly.json
```

Exit 0 means neither supplied bounding sweep intersects its supplied
keepouts; exit 1 reports possible overlaps; exit 2 means invalid/missing
input. The receipt always identifies inputs as operator-supplied and
unverified and physical qualification as HOLD, even with exit 0. The
screen does not verify the claimed CAD revision, frame transformations,
combined lift/jaw motion, optical clearance or actual collision-free travel.
Retain the manual Fusion Inspect > Interference checks over combined poses
and unpowered real assembly measurements before any final print or motion.
DRX-768 remains HOLD for measured assembly evidence; the standalone helper
and its synthetic host tests do not satisfy that gate.
