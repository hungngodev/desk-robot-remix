# One Robot Fusion mechanical measurement sheet

Fill the actual part dimensions before replacing a parameter in Fusion.
These blank fields are **intentional** and are not permission to guess a fit.

| Interface | Measured mm | Proposed Fusion parameter |
| --- | --- | --- |
| Overall track outside width | | track_outer_width |
| Main stepper motor shaft center spacing | | motor_center_spacing |
| Reported-owned 5 V 28BYJ-48 body envelope, mounting ear/hole pitch and max fastener insertion depth | | stepper_body_l_w_d / stepper_mount_pitch / stepper_fastener_depth |
| 28BYJ-48 shaft projection, flat chord and wheel hub mating engagement | | stepper_shaft_proj / stepper_flat_mm / wheel_hub_fit |
| Populated ULN2003 driver height, header/connector overhang, wire exit envelope and independent fail-low motor-rail cutoff clearance | | driver_h_connector_envelope / motor_wire_exit / stepper_cutoff_clearance |
| MG90S case length / width / body thickness | | servo_case_l / w / h |
| MG90S horn shaft center and screw boss | | servo_horn_center |
| Jaw pinion tooth count, measured pitch diameter, rack pitch, shaft-to-rack pitch line offset and engagement length | | jaw_pinion_teeth / pitch_d / rack_pitch / rack_offset / engagement |
| Unpowered jaw reversal lost travel in mm at open, intermediate and closed positions, both directions; axial/radial play and tooth clearance | | jaw_backlash_by_pose / pinion_axial_play / pinion_radial_play / tooth_clearance |
| Actual lift and jaw horn orientation at unloaded center, signed travel per commanded degree, collision-free endpoints and reserved travel before binding | | lift_center / jaw_center / lift_min_deg / lift_max_deg / jaw_open_deg / jaw_closed_deg / jaw_endpoint_margin |
| FSR402 actual body OD, active region, thickness, adhesive, tail width/length and connector clearance | | fsr_d / fsr_active_d / fsr_sensor_h / fsr_adhesive_h / fsr_tail_w / fsr_tail_l / fsr_connector_clearance |
| Installed uncompressed silicone stack and adjacent grip plane, recessed rigid rim and compressed pad height at representative contact | | fsr_stack_h_mm / fsr_grip_plane_mm / fsr_rim_relief_mm / compressed_pad_h |
| Jaw pad flatness, measured clearance to rack/case/horn across combined lift/jaw poses, unloaded and loaded ADC channel 1 baseline/threshold/ceiling | | jaw_pad_flatness / jaw_swept_clearance / jaw_adc_baseline / jaw_adc_contact / jaw_adc_ceiling |
| XIAO Sense assembled board width, height and camera depth | | sense_w / h / depth |
| Installed XIAO camera optical center above actual tabletop and signed forward displacement from the odometry base_link origin | | camera_height_mm / camera_forward_offset_mm |
| Installed XIAO camera lateral displacement (right positive) and yaw (right positive), pitch below horizontal (down positive) | | mount_lateral_offset_mm / mount_yaw_deg / pitch_down_deg |
| SSD1306 PCB width, height and window active area | | oled_pcb_w / h, oled_screen_w / h |
| Exact Challenge CS20-02P110-04-1X 20 x 16 x 4.7 mm body, solder pads and gasket dimensions | | speaker_l / speaker_w / speaker_depth / acoustics_1cc |
| Acoustic cup net volume, compressed gasket thickness, sealed lead feedthrough and interference to camera/mic/OLED | | speaker_air_cc / gasket_h / lead_seal / head_clearance |
| Installed grille clear area (exclude M2 bores), microphone inlet center/diameter, separate sealed gasket path and speaker-active double talk | | grille_clear_mm2 / mic_port_xy_d / mic_gasket_seal / acoustic_trial |
| WROOM dev board assembled envelope and USB service clearance | | wroom_w / l / usb_clearance |
| Protected 1S pack complete body including PCM and NTC exit width / length / height | | pack_body_w / pack_body_l / pack_body_h |
| [Saddle trial](FUSION_ONE_ROBOT_ASSEMBLY.md#trial-saddle-on-the-unmodified-stepper-chassis) with inert dummy. Record four rail gaps, sideways and fore/aft play, end overhangs and removal clearance with head, lift, motors and cables in place. | | saddle_rail_gaps / saddle_play_xy / saddle_overhangs / saddle_service_clearance |
| Pack connector housing width / length / height, free lead length, wire gauge and minimum safe bend radius | | pack_connector_w / pack_connector_l / pack_connector_h / pack_lead_free_l / pack_lead_awg / pack_lead_bend_r |
| Charger board complete envelope including TS parts, USB or terminal overhang and required insulated clearance | | charger_w / charger_l / charger_h / charger_service_clearance |
| Boost regulator complete envelope including tallest component, connector overhang and thermal clearance | | boost_w / boost_l / boost_h / boost_thermal_clearance |
| Fuse, power switch, strain relief and battery removal/service path envelopes | | fuse_envelope / switch_envelope / power_strain_relief / battery_service_clearance |
| TCA9548A and ULN2003 board physical widths | | mux_w, driver_w |
| TENSTAR CJVL53L0XV2 (GY-530 VL53L0X) candidate length, width, lens center and 3.3 V pullup verification | | tof_l / w / lens_offset |
| Installed lens-to-desk height, excluding any added adapter offset | | tof_floor_height |
| Each downward mux lane 0 through 3: mount datum, installed lens height, tilt from downward vertical (degrees), measured minimum/maximum calibrated floor interval (mm) | | floor_mount_records[4] |
| Per command and load, drive midpoint, track center spacing, signed L/R speeds, support XY, peak speed, lateral coverage, worst latency, p95 and worst loaded coast/braking distance, reserve and limiting lane/contact margin | | stopping_records |
| Dock ID, robot and CAD revision, source/mesh hashes, X/Z center and body bounds per seat switch, positive travel reserve and actual stop displacement extrema | | dock_seat_records |
| Dummy contact gauge center Y, rail/entry/brace/backstop gaps, base and carrier heights, underside Z at stop and required top clearance | | dock_floor_record |
| Dock track guide clear width | | dock_clear_width |
| Two independent terminal IR emitter carriers, their lateral separation, lens height, aim and optical overlap | | dock_ir_spacing / ir_left_z / ir_right_z / ir_yaw |
| Exact two independent seat switch bodies, mount pitch / hole diameter, free and operating positions, normally closed polarity, overtravel and wire clearance | | dock_seat_left / dock_seat_right / dock_seat_body / dock_seat_mount_pitch / dock_seat_hole_d / dock_seat_fp / dock_seat_op / dock_seat_overtravel / dock_seat_wire_clearance |
| Each charging spring contact independently (not the NC seat switches): exact part/datasheet, compression axis, installed free protrusion and mating gap extrema at measured unpowered stop, working stroke, maximum safe travel/reserve, force and return/bounce | | dock_contact_left / dock_contact_right / dock_contact_stroke / dock_contact_gap / dock_contact_force |
| AprilTag printed black square size and camera height | | tag_square_mm, tag_center_height |
| Key and candy actual width and thickness | | object_w / h |
| Measured wheel/track/caster/dock-guide XY contacts providing upward support on Z=0 only (X forward, Y left). Exclude lateral guide/backstop faces and elevated contacts. Record separately for stowed, extended key, lifted candy, and docked. | | poses[].support_contacts_mm |
| Actual mass and 3D center of mass for body and tracks, full protected power stack, head, gripper, sensors/wires, key and candy in four poses | | stability_mass_groups / stability_com_xyz |
| Maximum mounted chassis roll and pitch during loaded approach, and required static perimeter reserve | | stability_roll_max_deg / stability_pitch_max_deg / static_edge_margin_mm |
| Actual printer coupon record (process, material, source part/SHA, print orientation, supports/contact faces, nominal vs measured XYZ, hole clearance, min wall) | | print_wall, clearance_xy, coupon_process_records |

## IMU, eight ranging brackets and cable sweep evidence

The selected installed IMU is the MPU6050 / GY-521. The reported BerryIMU is
a spare; record its envelope separately only if an explicitly approved
alternative mount is being evaluated. Do not mount both by default.

| Interface | Actual measured value | Fusion parameter / evidence |
| --- | --- | --- |
| GY-521 populated PCB, mounting pitch and hole diameters, tallest part, solder/header and connector envelope | | imu_board_mount_envelope |
| GY-521 body-frame axis orientation and retention, mounting surface and minimum surrounding clearance | | imu_axes / imu_mount / imu_min_clearance |
| Optional spare BerryIMU revision and complete envelope, if evaluated separately | | spare_imu_revision / spare_imu_envelope |
| Front VL53L0X PCB/retainer clearance with jaw stowed, extended and lifted | | front_tof_min_clearance_by_pose |
| Rear VL53L0X PCB/retainer clearance to dock guides, backstop, contacts and wires | | rear_tof_min_clearance_by_pose |
| Each downward, front, left, right and rear module: lens center XYZ in body frame, aim, actual connector envelope and unobstructed optical path | | tof_lane_geometry[8] |
| XIAO camera flex and each internal signal cable: part/revision, thickness/width, connector withdrawal envelope, specified static/dynamic bend radius and observed minimum radius | | cable_route_records |
| Each cable route: minimum free clearance to closed shell, screw tips, head bridge, tracks, rack, jaw, brackets and dock through all allowed motion | | cable_min_clearance_by_pose |
| Cable restraints: location, protected edge/exit, service loop, verified strain relief and connector retention | | cable_restraint_records |

Record the common body origin used by odometry before transferring any lens
coordinates. Body +X is forward, +Y left, +Z up. Camera floor projection
uses `camera_forward_offset_mm = X`, `camera_height_mm` measured above the
actual tabletop, `mount_lateral_offset_mm = -Y`, and right-positive camera
yaw (negative body yaw). Camera pitch is down from horizontal; the four
floor ToF tilts are measured from downward vertical. Record each ToF lens
center in the same body frame, not the carrier center or aperture rim. For
cliff clearance use the signed projected lead from the wheel contact to the
sensor along the direction of travel, not the camera forward offset.
Do not substitute nominal adapter offsets for installed lens measurements.
`spatial_bracket.py` validates stationary receipt timing only; the camera
mount transform is applied in `spatial_projection.py`.

Use Fusion Inspect > Interference on the real populated component envelopes
and retain a separate measurement record for each lane and cable. Sweep the
full permitted gripper and drivetrain travel, head removal and dock seating;
a single nominal assembly pose is insufficient. Measure the camera ribbon's
specified bend radius for its exact flex and connector; do not assume the
wire-clip slot is suitable for a camera ribbon or that a tie is strain relief.
Reject pinching, rubbing, hard folds, contact with moving/fastener parts and
any unsupported clearance or bend-radius claim. Record the smallest measured
gap and its pose; do not substitute an arbitrary generic tolerance for a
supplier constraint or measured manufacturing stack-up. Start these trials
unpowered and retain all existing physical safety and release gates.

## MAX98357A-BGA amplifier carrier fit record

Use the TENSTAR MAX98357A-BGA candidate in the
[Pip cart](../hardware/pip-cart.md). Record seller SKU,
received PCB revision, board markings, sample ID and photo reference with the
measurements below. The amplifier IC package and the speaker dimensions do not
establish the carrier's installed size. Each field is **unmeasured**.

| Carrier interface | Measured mm | Fusion parameter |
| --- | --- | --- |
| PCB outline and thickness | | amp_pcb_l / amp_pcb_w / amp_pcb_h |
| Mount-hole centers and diameters, if fitted | | amp_mount_holes |
| Tallest component and installed height above the mounting plane | | amp_installed_h |
| Speaker terminals, solder joints and fitted header bounds | | amp_terminal_bounds / amp_header_bounds |
| Mating connector, wire exit and minimum bend/service clearance | | amp_connector_clearance / amp_wire_bend_r / amp_service_clearance |
| Clearance to head walls, speaker cup, microphone inlet, OLED and camera | | amp_head_clearances |

Check the carrier, mated leads and mounting hardware in the head assembly before
recording fit acceptance. Electrical gain, supply and acoustic measurements
remain recorded in the playback qualification record.

## CJVL53L0XV2 mount datum record

Record the received board's seller SKU, PCB revision, photo reference and sample
ID with these measurements. Use the component-side view, with the PCB's lower
left corner as `(0, 0, 0)`, X along its length and Z above the PCB. Record the
chosen connector edge and board orientation so the Fusion mount uses the same
frame. All fields below are **unmeasured** and the current mount is provisional.

| Measurement | Measured mm | Fusion parameter |
| --- | --- | --- |
| PCB length, width and thickness | | tof_l / tof_w / tof_pcb_h |
| First mounting-hole center X/Y and bore diameter | | tof_hole_0_x / tof_hole_0_y / tof_hole_0_d |
| Second mounting-hole center X/Y and bore diameter | | tof_hole_1_x / tof_hole_1_y / tof_hole_1_d |
| Hole center-to-center pitch | | tof_hole_pitch |
| Optical aperture center X/Y/Z, including the fitted sensor package | | tof_lens_x / tof_lens_y / tof_lens_z |
| Installed header/connector X/Y/Z bounds, mating plug and cable bend clearance | | tof_connector_bounds / tof_cable_clearance |

Transfer these datums to the carrier mount and optical keepout in the
[Fusion assembly](FUSION_ONE_ROBOT_ASSEMBLY.md). Check the exported hole centers,
aperture and connector opening against this record before marking fit accepted.

## Supplier reference envelopes, not measured fit (November 21)

These are verified seller or manufacturer **nominal board dimensions**, not
measurements of the actual shipped PCB, headers, attached leads or installed
lens offsets. The blank `Measured mm` cells above intentionally remain
blank. Use these numbers to prepare reversible CAD fit coupons, then inspect
the physical revision before releasing printed parts.

1. [TENSTAR GY-530 VL53L0X carrier CJVL53L0XV2](https://www.aliexpress.com/item/1005008660297436.html) uses a double-hole
   **24.6 by 12.0 mm** purple carrier outline ([pinout reference](https://www.espboards.dev/sensors/vl53l0xv2/)), housed in a **25.0 by 12.0 mm** CAD candidate envelope, with a
   [firmware acceptance interval](../../code/firmware/body/include/TofWireLimits.h)
   of **30–1300 mm**. Verify actual holes, pin order, pullups at 3.3 V,
   lens offset and aim. The [adapter aperture](remixes/one_robot_adapter_kit.scad)
   center is 10.5 mm above its base in the upright reference. The retired
   10.5 mm pilot board width is a separate dimension. Neither gives the
   installed lens height. The 35/45/55 mm trials specify PCB rim height.
2. Selected mux: [SparkFun Qwiic Mux Breakout - 8 Channel (TCA9548A) BOB-16784](https://www.sparkfun.com/sparkfun-qwiic-mux-breakout-8-channel-tca9548a.html)
   (two per robot: range mux `0x70` and accessory mux `0x71`, per [full-feature-plan.json](../hardware/full-feature-plan.json)),
   has a **bare PCB outline of 54.61 by 35.56 mm** (**2.15 by 1.40 in**) in the
   [SparkFun v1.1 dimensional drawing](https://cdn.sparkfun.com/assets/5/4/1/3/9/Qwiic_Mux_Dimensions.pdf).
   The [pinned SparkFun Eagle board](https://github.com/sparkfun/Qwiic_Mux_TCA9548A/blob/56dd001df74e9eb9a9dd2ba8cd68dbdd1274345b/Hardware/Qwiic%20Mux.brd)
   gives **49.53 by 30.48 mm** hole-center pitch (long axis by short axis).
   The [Adafruit assembled-product listing](https://www.adafruit.com/product/4704) separately reports
   **55.1 by 36.0 by 4.7 mm**; treat that as a provisional envelope, not a SparkFun
   drawing datum or installed clearance. The drawing gives no assembled height.
   It advertises 3.3 V Qwiic power, but the actual shipped PCB outline,
   connector/header clearance, installed fit, and breakout pullups must be measured
   on the delivered 3.3 V bus. *(Historical note: ElectroPeak COM-05-067 at 30 by 21 by 2 mm is rejected/historical due to a conflicting PCA9548A board listing image and must not be used for final CAD mounts.)*
3. [Pololu S13V30F5 #4082](https://www.pololu.com/product/4082) is a
   candidate, not a released converter. Its manufacturer mechanical envelope
   is **22.9 by 22.9 by 9.7 mm** before wiring and thermal air space. Its
   low-cell current, mounting and enclosure fit remain separate power
   qualification gates.

**The 68 mm battery gauge was undersized and is now corrected as a body-only fit coupon.** The LPHD7430085 protected 1S candidate is listed as 86 mm long plus leads. `docs/cad/remixes/remaining_fit_gauges.scad` now uses `power_l = 86` mm and refuses shorter overrides. This does **not** establish clearance for the leads, protection board, NTC connector, charger, boost or strain relief; the complete power assembly is still unqualified. Do not treat that gauge as an acceptable enclosure for the candidate pack. A selected cell, NTC connector, protection board, DC boost and strain relief must be measured and fitted together before changing final printed geometry. The 1 W speaker was rejected as the final model; an 8 ohm 2 W Challenge CS20-02P110-04-1X is now the exact fixed candidate. The source-proved 20 x 16 x 4.7 mm rectangular fit coupon (docs/cad/remixes/speaker_rect_fit_gauge.scad) renders watertight, but does NOT establish speaker seating, the stated 1cc sealed acoustic enclosure, real amplifier thermals or speech double talk.

## Provisional coupon tolerances and optical acceptance

The FSR402 retaining ring defaults produce a 34.3 x 34.3 x 3.5 mm
source envelope. The actual sensor body, adhesive stack and compressed
silicone height must still be measured. Record both retaining fit and the
rigid rim clearance before allowing jaw force. Source geometry checks use
2 mm minimum structural webs where specified; the speaker pocket floor
minimum is 1.5 mm. These are screening floors, not material strength or
printer qualification. Measure the printed coupon and actual screw shank,
head, washer and insertion depth before approving a mounting interface.

For each GY-530 lane and the XIAO camera, record the exact optical center,
recess depth, clear aperture in both axes, supplier field of view and
worst-case assembly offset and aim. Inspect the complete ray envelope
against the enclosure, bracket, fasteners and moving gripper in all
permitted poses. A nominal circular opening and watertight STL cannot
establish optical clearance. Verify floor returns and cliff detection
at the calibrated installed heights on the actual desk surfaces before
permitting movement. Use all four lane records in the
[floor and stopping checks](FUSION_ONE_ROBOT_ASSEMBLY.md#floor-and-stopping-checks).
A successful paper screen does not replace calibration or loaded stopping tests.

## Repeatable unpowered coupon trial record

Before printing final robot or dock enclosures, run an unpowered coupon trial
for each target envelope (`MG90S`, `GY-530`, `Challenge speaker`, and `dock rail entry`)
using the table below and reject any print with unmeasured clearance or fit error:

| Record field | Required entry before moving to next coupon or assembly |
| --- | --- |
| Trial role & source part / SHA-256 | e.g. `mg90s_fit_030`, `vl53l0x_gy530_fit_gauge`, `speaker_rect_fit_gauge`, or `dock_rail_entry_coupon` + `fit_kit_manifest.json` `source_sha256` / `mesh_sha256` |
| Printer build XYZ (mm), process & material | Actual measured usable printer X/Y/Z, FDM or MSLA/SLA process, exact filament/resin |
| Slicer profile & print orientation in source XYZ | Exact profile name/version + exported STL axis orientation on build plate |
| Layer settings & critical-face support exclusion | Layer height, wall count/exposure, support placement (excluded from bore/datum/pocket faces) |
| Postprocessing state before measurement | Support removal, wash/cure, deburring, or sanded/as-printed condition |
| Nominal vs post-finishing measured XYZ & feature fit error (mm) | Caliper/pin readings across overall XYZ and tightest hole/slot/pocket mating feature |
| Allowed error rationale & accept/reject | Derived from mating part clearance (never an arbitrary universal tolerance); `ACCEPT` or `REJECT` |

Do not fabricate any blank measurement to claim print-ready geometry.
