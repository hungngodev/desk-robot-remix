# First robot, dock and shared station: ordering review

Generated from `full-feature-plan.json` with `python code/scripts/procurement_release.py --format order-review-markdown`.

Source review date: 2026-11-30. Selected drivetrain: guarded stepper. One fuel gauge. Optional thermal and NFC extras stay deferred.

This is the complete role inventory for choosing orders before delivery. Listing prices and reported stock do not prove received stock, delivered cost, physical qualification, or purchase approval.

**Priced subset only: $96.83.** Known prior paid floor: $13.67; prior spend remains unreconciled. Shipping, tax and the unpriced roles are excluded. The unchanged cap is $50.00. The exact full-cart total and overage are still unknown.

## Required checkout work

- Unpriced required carriers, harnesses, protection and assembly items remain.
- Listing stock is not reserved stock; confirm variants, quantities and ship dates.
- Shipping, tax, duties and discounts require seller/destination checkout quotes.
- Reconcile all prior spending; known Sense payment is not the entire history.
- Keep the $50 cap until a complete exact landed total and overage are approved.

## All 49 parent roles

| Role | First unit qty | New qty if reported stock works | Selection | State |
| --- | ---: | ---: | --- | --- |
| robot:xiao_sense | 1 | 0 | At least one ordered; do not duplicate order | PAID_OR_ORDERED_RECONCILIATION_PENDING |
| robot:wroom | 1 | 0 | Already reported at least one | REPORTED_STOCK_INSPECTION_PENDING |
| robot:oled | 1 | 0 | Already reported at least one | REPORTED_STOCK_INSPECTION_PENDING |
| robot:stepper | 2 | 0 | Reuse two of five reported-owned 5V 28BYJ48 motors and matching ULN2003 drivers; user-selected stepper architecture. | REPORTED_STOCK_INSPECTION_PENDING |
| robot:uln2003 | 2 | 0 | Reuse two of five reported-owned 5V 28BYJ48 motors and matching ULN2003 drivers; user-selected stepper architecture. | REPORTED_STOCK_INSPECTION_PENDING |
| robot:mg90s | 2 | 0 | About 10 estimated owned; recount before buying | ESTIMATED_STOCK_RECOUNT_PENDING |
| robot:imu | 1 | 0 | At least one reported; BerryIMU preserved as spare | REPORTED_STOCK_INSPECTION_PENDING |
| robot:head_touch | 1 | 0 | At least one photographed; retain as independent local stop | REPORTED_STOCK_INSPECTION_PENDING |
| robot:max30102 | 1 | 0 | Original user HTML says this is APPROVED as a robot-mounted paw pad and claims about five are already owned. Independent photo audit did not establish exact stock. No purchase before recount and module voltage check. Use WROOM I2C 0x57, not Sense GPIO41/42 PDM mic. | ESTIMATED_STOCK_RECOUNT_PENDING |
| robot:cliff_obstacle | 8 | 8 | Four downward cliff sensors, one front and three read-only directions (8 total per robot). One exact low-price SOURCE CANDIDATE: ElectroPeak SEN-19-006 GY-530 VL53L0X, advertised 10.5 x 13.3 mm, 2.8 to 5V carrier power, 30mm to 2m sensing and USD $1.44 listed 2026-11-18 before shipping and tax. This vendor page does not verify physical SDA/SCL 3.3V pullups, cloned IC or motor-loaded 30-80mm optical desk safety. Buy or borrow one sample to qualify, NEVER order all 40 without measurements. Rejected $80 premium VL53L4CD. | EXACT_CARRIER_REQUIRED |
| robot:i2c_mux | 2 | 2 | One at 0x70 for optical, one at 0x71 for interaction | EXACT_CARRIER_REQUIRED |
| robot:amp | 1 | 1 | Direct Sense audio; do not buy an analog DAC for owned PAM8403 | EXACT_CARRIER_REQUIRED |
| robot:speaker | 1 | 1 | Current fixed source candidate is active Challenge Electronics CS20-02P110-04-1X, 8 ohm rated 2W, 20 x 16 x 4.7 mm, DigiKey 2603-CS20-02P110-04-1X-ND. MAX98357A 5V output can deliver about 1.8W into 8 ohm, within 2W nominal rating but still needs verified volume, transients, thermal and acoustic baffle. Manufacturer performance quotes 1cc sealed enclosure, not the existing open 20mm round grille. The rectangular geometry and lead routing are only a printed prototype fit until physically measured. Differential speaker + and - must NEVER be grounded. Manufacturer datasheet: https://www.challengeelectronics.com/speakers/pdf/CS20-02P110-04-1X.pdf | EXACT_CARRIER_REQUIRED |
| robot:cap1188 | 1 | 1 | Choose generic 3.3V CAP1188 I2C breakout at common 0x29 or strapped 0x28; range 0x70 mux is verified off before 0x71 lane0 opens | EXACT_CARRIER_REQUIRED |
| robot:touch_electrodes | 1 | 1 | Eight zones per pet, not more controllers | EXACT_CARRIER_REQUIRED |
| robot:apds9960 | 1 | 1 | One multifunction optical sensor | EXACT_CARRIER_REQUIRED |
| robot:fsr | 2 | 2 | One belly, one gripper; not proof of loaded grip without calibration | EXACT_CARRIER_REQUIRED |
| robot:ads1115 | 1 | 1 | 3.3V analog input for two FSR dividers | EXACT_CARRIER_REQUIRED |
| robot:rgb | 1 | 1 | Sense GPIO9, dedicated logic buffer | EXACT_CARRIER_REQUIRED |
| robot:logic_level | 1 | 1 | 5V part and input threshold from vendor spec | EXACT_CARRIER_REQUIRED |
| robot:as5600 | 3 | 3 | Three AS5600 roles per pet: two actual measured wheel-angle/displacement channels for first-unit remembered-object navigation and one twist-nose input, on isolated mux segments. Wheel coupling, actual gear ratio, wrap rate, magnetic gap, source timing and encoder-to-wheel transmission remain unqualified. AS5600 board alone is not a complete mounted encoder. | EXACT_CARRIER_REQUIRED |
| robot:encoder_magnets | 3 | 3 | Three diametric magnets per pet, mechanically paired with AS5600 only when shaft coupling and axial gap are physically measured. Require the correct magnet size, polarity, bracket clearance and drive-shaft support; do not order either the final wheel encoder hardware or its brackets before selected drivetrain and mount compatibility are checked. | EXACT_CARRIER_REQUIRED |
| robot:ina226 | 1 | 1 | Existing INA226 0x40 firmware now has a dedicated signed pack-line current source in opt-in esp32_dc_integrated_lab for EXACT five milliohm Kelvin shunt. Candidate resistor Vishay WSL25125L000FEA18, 0.005 ohm 1 percent 2 watt 2512, LCSC C844694 around $0.52 each before shipping versus DigiKey around $1.78 each. Exact resistor pinout and rating source https://www.lcsc.com/product-detail/C844694.html. This selects the low-cost RESISTOR VALUE and reference SKU, not an electrically qualified generic INA226 breakout or charger board. Check actual installed shunt, proper Kelvin layout, high current 2W copper dissipation, connector, source calibration and polarity before installing battery. | EXACT_CARRIER_REQUIRED |
| robot:max17048 | 1 | 1 | Exactly one MAX17048 gauge; no second charger-integrated BQ27441/MAX17048 gauge. | EXACT_CARRIER_REQUIRED |
| robot:cap_power | 1 | 1 | Protected 1S pack with real 10k NTC to BQ24075 TS, Pololu #4082 fixed 5V and one MAX17048; separate components. | SUBASSEMBLY_COMPONENTS_REQUIRED |
| robot:sensor_3v3 | 1 | 1 | Regulator and bulk/decoupling based on verified sensor power | EXACT_CARRIER_REQUIRED |
| robot:switch_power | 1 | 1 | One rated assembly kit; no high current DuPont wires. Include a rated Schottky diode only in the external 5V feed to XIAO Sense (anode on fused robot boost, cathode on XIAO 5V) so USB flashing cannot backfeed servos. Source reuse: Seeed official XIAO external 5V instructions and MIT cgro00/desk-robot 1N5817 diode plus 470uF local 5V servo bulk. These are reference components, NOT proof this robot's two motor plus two servo supply is adequately sized. Design a local MAX98357A 0.1uF plus 10uF bypass per manufacturer, separately verify diode current and heat, power rail ripple, connector polarity and boost transients. | EXACT_CARRIER_REQUIRED |
| robot:bumper | 2 | 2 | Two NC in series to WROOM GPIO35 with external pullup | EXACT_CARRIER_REQUIRED |
| robot:reed | 1 | 0 | One owned; optional read-only MCP23017 GPIOB0 active-low reed input on mux 0x71 lane 5. WROOM GPIO36 is reserved exclusively for left terminal IR receiver. | REPORTED_STOCK_INSPECTION_PENDING |
| robot:pir | 1 | 0 | One owned; optional read-only MCP23017 GPIOB1 active-high PIR input on mux 0x71 lane 5, level verified <=3.3V. WROOM GPIO39 is reserved exclusively for right terminal IR receiver. | REPORTED_STOCK_INSPECTION_PENDING |
| robot:bmp280 | 1 | 0 | One photographed; do not mistake for humidity sensor | REPORTED_STOCK_INSPECTION_PENDING |
| robot:sht41 | 1 | 1 | Breath reaction with condensation resistant mounting | EXACT_CARRIER_REQUIRED |
| robot:pn532 | 1 | 1 | Select genuine 3.3V I2C PN532 breakout at 0x24; WROOM already has bounded read-only Seeed-derived SAM and tag polling. Current source polls without controlling reset/IRQ pins through MCP23017. Verify the exact carrier mode straps, startup/reset requirements, I2C readiness and mechanical antenna fit before physical qualification. | EXACT_CARRIER_REQUIRED |
| robot:mcp23017 | 1 | 1 | Required MCP23017 GPIOA dock seating/charger status is a local fail-closed WROOM motion interlock. GPIOB0 reed and GPIOB1 PIR are read-only optional signals. I2C expander never directly drives motors or charging. | EXACT_CARRIER_REQUIRED |
| robot:haptic_motor | 1 | 0 | One photographed; buy further units after count | REPORTED_STOCK_INSPECTION_PENDING |
| robot:haptic_driver | 1 | 1 | MCP23017 GPB2 triggers a generic 3.3V HC123 hardware one-shot into a MOSFET motor stage; CAP1188 local petting event, dock-first source gating and OLATB readback are implemented in opt-in esp32_full_haptic_lab and esp32_dc_integrated_lab, NOT production power-qualified. Verify exact timer board, pulse bound, motor current/thermal and fail-off during I2C stall. See docs/hardware/haptic-one-shot-wiring.md. | EXACT_CARRIER_REQUIRED |
| robot:dock_ir_receivers | 2 | 2 | One receiver to WROOM GPIO36 and one to GPIO39; 3.3V supply, active LOW, external bias and the correct physical TSOP pin order. Reuse reference Vishay TSOP38438 datasheet and ESP32 RMT receiver source. Receiver chip candidate only, no measured sunlight immunity, range or fit. | EXACT_CARRIER_REQUIRED |
| robot:dock_ir_beacon_controller | 1 | 1 | Selected classic Arduino Nano ATmega328P 5V; exact reference SKU A000005 for one dock. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:dock_ir_emitter_channels | 2 | 2 | Two independently aimed Vishay TSAL6200 940nm emitters; one AO3400A channel and current limiting per emitter. | CURRENT_QUOTE_REQUIRED |
| robot:dock_contacts | 1 | 1 | Matched protected 1S charger INPUT only, never directly to bare cell. Include two independent normally closed seat/position switches and independently sampled charger PGOOD, with protected unpowered recessed contacts until safe charger netlist is reviewed. | EXACT_CARRIER_REQUIRED |
| robot:dock_fixture | 1 | 1 | Physical autonomous docking unqualified; separately mounted dock per pet | EXACT_CARRIER_REQUIRED |
| robot:assembly | 1 | 1 | Parent assembly includes reported filament, printed chassis/head/gripper, two physical wheel-encoder brackets or qualified integrated mounts, magnet fixtures, optic and camera alignment, each pet's dock fit fixtures, fasteners/inserts/insulated cables and proper rated power connectors. These passive parts are owned here and MUST NOT be charged again as linked encoder purchases. Exact printed mass, actual mount, revision, pack fit and delivered consumables remain unresolved. | EXACT_CARRIER_REQUIRED |
| station:scd40 | 1 | 1 | Selected 7Semi SCD40 breakout mini ES-12129-v1 for shared station. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| station:bme688 | 1 | 1 | Selected Waveshare BME688 Environmental Sensor SKU24244; explicitly select BME688 rather than cheaper BME680. | INDEXED_QUOTE_RECONFIRM |
| station:ld2410c | 1 | 1 | Selected genuine Hi-Link HLK-LD2410C, not LD2410B or an unidentified clone. | CURRENT_QUOTE_REQUIRED |
| station:soil_probe | 1 | 1 | Selected DFRobot Gravity capacitive soil probe SEN0193, one shared external plant accessory. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| station:nfc_game_props | 0 | 0 | New purchase deferred by user; retain role visibility without first-robot checkout. | DEFERRED_OPTIONAL |
| station:amg8833 | 0 | 0 | New purchase deferred by user; retain role visibility without first-robot checkout. | DEFERRED_OPTIONAL |
| station:room_controller | 1 | 0 | Reuse reported-owned Adafruit Feather nRF52840 Express #4062; no new Adafruit purchase. | REPORTED_STOCK_INSPECTION_PENDING |

## Fourteen linked component decisions

- **n20_motor_candidate**: Not selected: reuse the user-approved owned 5V 28BYJ48 + ULN2003 pair.. Additional quantity 0; REJECTED_ALTERNATIVE. Parent: `robot:stepper`.
- **drv8833_driver_candidate**: Not selected: reuse the user-approved owned 5V 28BYJ48 + ULN2003 pair.. Additional quantity 0; REJECTED_ALTERNATIVE. Parent: `robot:uln2003`.
- **bq24075_charger_candidate**: BQ24075 power-path selected at IC level with real pack 10k NTC to TS and no second fuel gauge; exact carrier unresolved.. Additional quantity 1; EXACT_CARRIER_REQUIRED. Parent: `robot:cap_power`.
- **boost_5v_candidate**: Selected Pololu S13V30F5 #4082 fixed 5V buck-boost, one for the first robot.. Additional quantity 1; SOURCE_REVIEWED_CONFIRM_CHECKOUT. Parent: `robot:cap_power`.
- **protected_ntc_pack**: Protected 1S pack with real 10k NTC and rated complete connector/lead harness; exact pack not selected.. Additional quantity 1; EXACT_CARRIER_REQUIRED. Parent: `robot:cap_power`.
- **dock_5v_adapter**: Selected MEAN WELL GST18A05-P1J; grounded C13 mains lead and matching center-positive DC harness also required.. Additional quantity 1; CURRENT_QUOTE_REQUIRED. Parent: `robot:dock_fixture`.
- **dock_ir_transistor_channels**: Two Alpha & Omega AO3400A SOT-23 low-side channels paired with two TSAL6200 emitters; complete passive/carrier BOM required.. Additional quantity 2; CURRENT_QUOTE_REQUIRED. Parent: `robot:dock_ir_emitter_channels`.
- **shared_room_controller**: Reuse reported-owned Adafruit Feather nRF52840 Express #4062; no new Adafruit purchase.. Additional quantity 0; INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE. Parent: `station:room_controller`.
- **room_scd40**: Selected 7Semi SCD40 breakout mini ES-12129-v1 for shared station.. Additional quantity 0; INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE. Parent: `station:scd40`.
- **room_bme688**: Selected Waveshare BME688 Environmental Sensor SKU24244; explicitly select BME688 rather than cheaper BME680.. Additional quantity 0; INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE. Parent: `station:bme688`.
- **room_ld2410c**: Selected genuine Hi-Link HLK-LD2410C, not LD2410B or an unidentified clone.. Additional quantity 0; INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE. Parent: `station:ld2410c`.
- **room_amg8833**: New purchase deferred by user; retain role visibility without first-robot checkout.. Additional quantity 0; DEFERRED_OPTIONAL. Parent: `station:amg8833`.
- **room_soil_probe**: Selected DFRobot Gravity capacitive soil probe SEN0193, one shared external plant accessory.. Additional quantity 0; INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE. Parent: `station:soil_probe`.
- **room_nfc_game_tokens**: New purchase deferred by user; retain role visibility without first-robot checkout.. Additional quantity 0; DEFERRED_OPTIONAL. Parent: `station:nfc_game_props`.

## Source, compatibility and remaining checks by role

### robot:xiao_sense

At least one ordered; do not duplicate order

State: **PAID_OR_ORDERED_RECONCILIATION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/head/sense/desk_robot_sense.cc](../../code/firmware/head/sense/desk_robot_sense.cc)
- Verification source: [code/firmware/head/tests/test_sense.py](../../code/firmware/head/tests/test_sense.py)
- Source classification: `head_camera_mic_firmware`. These are source references; this generator does not run tests or qualify the received part.

### robot:wroom

Already reported at least one

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/src/main.cpp](../../code/firmware/body/src/main.cpp)
- Verification source: [code/firmware/body/tests/body_tests.cpp](../../code/firmware/body/tests/body_tests.cpp)
- Source classification: `local_motor_safety_source`. These are source references; this generator does not run tests or qualify the received part.

### robot:oled

Already reported at least one

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/head/sense/desk_robot_sense.cc](../../code/firmware/head/sense/desk_robot_sense.cc)
- Verification source: [code/firmware/head/tests/test_sense.py](../../code/firmware/head/tests/test_sense.py)
- Source classification: `head_display_firmware`. These are source references; this generator does not run tests or qualify the received part.

### robot:stepper

Reuse two of five reported-owned 5V 28BYJ48 motors and matching ULN2003 drivers; user-selected stepper architecture.

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/StepperDrive/StepperDrive.cpp](../../code/firmware/body/lib/StepperDrive/StepperDrive.cpp)
- Verification source: [code/firmware/body/tests/stepper_tests.cpp](../../code/firmware/body/tests/stepper_tests.cpp)
- Source classification: `exclusive_legacy_motor_source`. These are source references; this generator does not run tests or qualify the received part.
- After delivery: Verify actual 5V motor/driver variant, loaded current, wheel fit, independent motor cutoff and loaded stopping.

### robot:uln2003

Reuse two of five reported-owned 5V 28BYJ48 motors and matching ULN2003 drivers; user-selected stepper architecture.

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/src/main.cpp](../../code/firmware/body/src/main.cpp)
- Verification source: [code/firmware/body/tests/guarded_body_tests.cpp](../../code/firmware/body/tests/guarded_body_tests.cpp)
- Source classification: `exclusive_legacy_motor_source`. These are source references; this generator does not run tests or qualify the received part.
- After delivery: Verify actual 5V motor/driver variant, loaded current, wheel fit, independent motor cutoff and loaded stopping.

### robot:mg90s

About 10 estimated owned; recount before buying

State: **ESTIMATED_STOCK_RECOUNT_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/src/main.cpp](../../code/firmware/body/src/main.cpp)
- Verification source: [code/firmware/body/tests/body_tests.cpp](../../code/firmware/body/tests/body_tests.cpp)
- Source classification: `servo_output_source`. These are source references; this generator does not run tests or qualify the received part.

### robot:imu

At least one reported; BerryIMU preserved as spare

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/BerryImu/BerryImu.cpp](../../code/firmware/body/lib/BerryImu/BerryImu.cpp)
- Verification source: [code/firmware/body/tests/berry_imu_tests.cpp](../../code/firmware/body/tests/berry_imu_tests.cpp)
- Source classification: `identity_and_readonly_source`. These are source references; this generator does not run tests or qualify the received part.

### robot:head_touch

At least one photographed; retain as independent local stop

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/src/main.cpp](../../code/firmware/body/src/main.cpp)
- Verification source: [code/firmware/body/tests/body_tests.cpp](../../code/firmware/body/tests/body_tests.cpp)
- Source classification: `local_touch_stop_source`. These are source references; this generator does not run tests or qualify the received part.

### robot:max30102

Original user HTML says this is APPROVED as a robot-mounted paw pad and claims about five are already owned. Independent photo audit did not establish exact stock. No purchase before recount and module voltage check. Use WROOM I2C 0x57, not Sense GPIO41/42 PDM mic.

State: **ESTIMATED_STOCK_RECOUNT_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/PulsePad/PulsePad.cpp](../../code/firmware/body/lib/PulsePad/PulsePad.cpp)
- Verification source: [code/firmware/body/tests/pulse_raw_tests.cpp](../../code/firmware/body/tests/pulse_raw_tests.cpp)
- Source classification: `optical_raw_source`. These are source references; this generator does not run tests or qualify the received part.

### robot:cliff_obstacle

Four downward cliff sensors, one front and three read-only directions (8 total per robot). One exact low-price SOURCE CANDIDATE: ElectroPeak SEN-19-006 GY-530 VL53L0X, advertised 10.5 x 13.3 mm, 2.8 to 5V carrier power, 30mm to 2m sensing and USD $1.44 listed 2026-11-18 before shipping and tax. This vendor page does not verify physical SDA/SCL 3.3V pullups, cloned IC or motor-loaded 30-80mm optical desk safety. Buy or borrow one sample to qualify, NEVER order all 40 without measurements. Rejected $80 premium VL53L4CD.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/TofBus/TofBus.cpp](../../code/firmware/body/lib/TofBus/TofBus.cpp)
- Verification source: [code/firmware/body/tests/tof_mux_tests.cpp](../../code/firmware/body/tests/tof_mux_tests.cpp)
- Source classification: `local_guarded_ranger_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:i2c_mux

One at 0x70 for optical, one at 0x71 for interaction

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/TofBus/TofBus.cpp](../../code/firmware/body/lib/TofBus/TofBus.cpp)
- Verification source: [code/firmware/body/tests/tof_mux_tests.cpp](../../code/firmware/body/tests/tof_mux_tests.cpp)
- Source classification: `two_mux_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:amp

Direct Sense audio; do not buy an analog DAC for owned PAM8403

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/head/sense/sense_reference_codec.cc](../../code/firmware/head/sense/sense_reference_codec.cc)
- Verification source: [code/firmware/head/tests/test_sense.py](../../code/firmware/head/tests/test_sense.py)
- Source classification: `native_i2s_audio_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:speaker

Current fixed source candidate is active Challenge Electronics CS20-02P110-04-1X, 8 ohm rated 2W, 20 x 16 x 4.7 mm, DigiKey 2603-CS20-02P110-04-1X-ND. MAX98357A 5V output can deliver about 1.8W into 8 ohm, within 2W nominal rating but still needs verified volume, transients, thermal and acoustic baffle. Manufacturer performance quotes 1cc sealed enclosure, not the existing open 20mm round grille. The rectangular geometry and lead routing are only a printed prototype fit until physically measured. Differential speaker + and - must NEVER be grounded. Manufacturer datasheet: https://www.challengeelectronics.com/speakers/pdf/CS20-02P110-04-1X.pdf

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [docs/cad/remixes/speaker_rect_fit_gauge.scad](../../docs/cad/remixes/speaker_rect_fit_gauge.scad)
- Verification source: [code/tests/test_export_fit_kit.py](../../code/tests/test_export_fit_kit.py)
- Source classification: `speaker_fit_reference_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:cap1188

Choose generic 3.3V CAP1188 I2C breakout at common 0x29 or strapped 0x28; range 0x70 mux is verified off before 0x71 lane0 opens

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/ExpansionTouch/ExpansionTouch.cpp](../../code/firmware/body/lib/ExpansionTouch/ExpansionTouch.cpp)
- Verification source: [code/firmware/body/tests/optional_i2c_io_tests.cpp](../../code/firmware/body/tests/optional_i2c_io_tests.cpp)
- Source classification: `touch_driver_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:touch_electrodes

Eight zones per pet, not more controllers

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [docs/cad/remixes/one_robot_adapter_kit.scad](../../docs/cad/remixes/one_robot_adapter_kit.scad)
- Verification source: [code/tests/test_assembly_harness.py](../../code/tests/test_assembly_harness.py)
- Source classification: `passive_bom_geometry_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:apds9960

One multifunction optical sensor

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/accessory_math_tests.cpp](../../code/firmware/body/tests/accessory_math_tests.cpp)
- Source classification: `optional_gesture_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:fsr

One belly, one gripper; not proof of loaded grip without calibration

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/laptop/src/desk_robot/grasp_feedback.py](../../code/laptop/src/desk_robot/grasp_feedback.py)
- Verification source: [code/tests/test_grasp_feedback.py](../../code/tests/test_grasp_feedback.py)
- Source classification: `closed_loop_host_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:ads1115

3.3V analog input for two FSR dividers

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/optional_i2c_io_tests.cpp](../../code/firmware/body/tests/optional_i2c_io_tests.cpp)
- Source classification: `adc_driver_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:rgb

Sense GPIO9, dedicated logic buffer

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/head/sense/desk_robot_sense.cc](../../code/firmware/head/sense/desk_robot_sense.cc)
- Verification source: [code/firmware/head/tests/test_sense.py](../../code/firmware/head/tests/test_sense.py)
- Source classification: `opt_in_rgb_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:logic_level

5V part and input threshold from vendor spec

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/head/sense/config.h](../../code/firmware/head/sense/config.h)
- Verification source: [code/tests/test_assembly_harness.py](../../code/tests/test_assembly_harness.py)
- Source classification: `physical_electronics_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:as5600

Three AS5600 roles per pet: two actual measured wheel-angle/displacement channels for first-unit remembered-object navigation and one twist-nose input, on isolated mux segments. Wheel coupling, actual gear ratio, wrap rate, magnetic gap, source timing and encoder-to-wheel transmission remain unqualified. AS5600 board alone is not a complete mounted encoder.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/accessory_math_tests.cpp](../../code/firmware/body/tests/accessory_math_tests.cpp)
- Source classification: `angle_driver_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:encoder_magnets

Three diametric magnets per pet, mechanically paired with AS5600 only when shaft coupling and axial gap are physically measured. Require the correct magnet size, polarity, bracket clearance and drive-shaft support; do not order either the final wheel encoder hardware or its brackets before selected drivetrain and mount compatibility are checked.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [docs/cad/remixes/one_robot_adapter_kit.scad](../../docs/cad/remixes/one_robot_adapter_kit.scad)
- Verification source: [code/tests/test_assembly_harness.py](../../code/tests/test_assembly_harness.py)
- Source classification: `passive_bom_geometry_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:ina226

Existing INA226 0x40 firmware now has a dedicated signed pack-line current source in opt-in esp32_dc_integrated_lab for EXACT five milliohm Kelvin shunt. Candidate resistor Vishay WSL25125L000FEA18, 0.005 ohm 1 percent 2 watt 2512, LCSC C844694 around $0.52 each before shipping versus DigiKey around $1.78 each. Exact resistor pinout and rating source https://www.lcsc.com/product-detail/C844694.html. This selects the low-cost RESISTOR VALUE and reference SKU, not an electrically qualified generic INA226 breakout or charger board. Check actual installed shunt, proper Kelvin layout, high current 2W copper dissipation, connector, source calibration and polarity before installing battery.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/optional_i2c_io_tests.cpp](../../code/firmware/body/tests/optional_i2c_io_tests.cpp)
- Source classification: `readonly_power_telemetry_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:max17048

Exactly one MAX17048 gauge; no second charger-integrated BQ27441/MAX17048 gauge.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/optional_i2c_io_tests.cpp](../../code/firmware/body/tests/optional_i2c_io_tests.cpp)
- Source classification: `readonly_fuel_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Select a non-Adafruit exact MAX17048 carrier with schematic, PCB identity, pullups, stock and delivered quote; a chip name is not an orderable breakout.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:cap_power

Protected 1S pack with real 10k NTC to BQ24075 TS, Pololu #4082 fixed 5V and one MAX17048; separate components.

State: **SUBASSEMBLY_COMPONENTS_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/scripts/power_preflight.py](../../code/scripts/power_preflight.py)
- Verification source: [code/tests/test_power_preflight.py](../../code/tests/test_power_preflight.py)
- Source classification: `power_calculator_not_schematic`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact protected pack, compatible BQ24075 carrier, polarized connector, harness and protection remain unresolved; see linked decisions.

### robot:sensor_3v3

Regulator and bulk/decoupling based on verified sensor power

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/scripts/emit_wiring_manifest.py](../../code/scripts/emit_wiring_manifest.py)
- Verification source: [code/tests/test_i2c_electrical_preflight.py](../../code/tests/test_i2c_electrical_preflight.py)
- Source classification: `power_harness_signal_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:switch_power

One rated assembly kit; no high current DuPont wires. Include a rated Schottky diode only in the external 5V feed to XIAO Sense (anode on fused robot boost, cathode on XIAO 5V) so USB flashing cannot backfeed servos. Source reuse: Seeed official XIAO external 5V instructions and MIT cgro00/desk-robot 1N5817 diode plus 470uF local 5V servo bulk. These are reference components, NOT proof this robot's two motor plus two servo supply is adequately sized. Design a local MAX98357A 0.1uF plus 10uF bypass per manufacturer, separately verify diode current and heat, power rail ripple, connector polarity and boost transients.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/scripts/emit_wiring_manifest.py](../../code/scripts/emit_wiring_manifest.py)
- Verification source: [code/tests/test_xiao_power_integrity.py](../../code/tests/test_xiao_power_integrity.py)
- Source classification: `power_harness_signal_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:bumper

Two NC in series to WROOM GPIO35 with external pullup

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/src/main.cpp](../../code/firmware/body/src/main.cpp)
- Verification source: [code/firmware/body/tests/body_tests.cpp](../../code/firmware/body/tests/body_tests.cpp)
- Source classification: `local_nc_bumper_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:reed

One owned; optional read-only MCP23017 GPIOB0 active-low reed input on mux 0x71 lane 5. WROOM GPIO36 is reserved exclusively for left terminal IR receiver.

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/optional_i2c_io_tests.cpp](../../code/firmware/body/tests/optional_i2c_io_tests.cpp)
- Source classification: `optional_gpio_read_source`. These are source references; this generator does not run tests or qualify the received part.

### robot:pir

One owned; optional read-only MCP23017 GPIOB1 active-high PIR input on mux 0x71 lane 5, level verified <=3.3V. WROOM GPIO39 is reserved exclusively for right terminal IR receiver.

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/optional_i2c_io_tests.cpp](../../code/firmware/body/tests/optional_i2c_io_tests.cpp)
- Source classification: `optional_gpio_read_source`. These are source references; this generator does not run tests or qualify the received part.

### robot:bmp280

One photographed; do not mistake for humidity sensor

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/accessory_math_tests.cpp](../../code/firmware/body/tests/accessory_math_tests.cpp)
- Source classification: `environment_driver_source`. These are source references; this generator does not run tests or qualify the received part.

### robot:sht41

Breath reaction with condensation resistant mounting

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/accessory_math_tests.cpp](../../code/firmware/body/tests/accessory_math_tests.cpp)
- Source classification: `environment_driver_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:pn532

Select genuine 3.3V I2C PN532 breakout at 0x24; WROOM already has bounded read-only Seeed-derived SAM and tag polling. Current source polls without controlling reset/IRQ pins through MCP23017. Verify the exact carrier mode straps, startup/reset requirements, I2C readiness and mechanical antenna fit before physical qualification.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/pn532_frames_tests.cpp](../../code/firmware/body/tests/pn532_frames_tests.cpp)
- Source classification: `read_only_nfc_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:mcp23017

Required MCP23017 GPIOA dock seating/charger status is a local fail-closed WROOM motion interlock. GPIOB0 reed and GPIOB1 PIR are read-only optional signals. I2C expander never directly drives motors or charging.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/haptic_mcp_bus_tests.cpp](../../code/firmware/body/tests/haptic_mcp_bus_tests.cpp)
- Source classification: `dock_gpio_haptic_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:haptic_motor

One photographed; buy further units after count

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/haptic_pulse_tests.cpp](../../code/firmware/body/tests/haptic_pulse_tests.cpp)
- Source classification: `opt_in_haptic_source`. These are source references; this generator does not run tests or qualify the received part.

### robot:haptic_driver

MCP23017 GPB2 triggers a generic 3.3V HC123 hardware one-shot into a MOSFET motor stage; CAP1188 local petting event, dock-first source gating and OLATB readback are implemented in opt-in esp32_full_haptic_lab and esp32_dc_integrated_lab, NOT production power-qualified. Verify exact timer board, pulse bound, motor current/thermal and fail-off during I2C stall. See docs/hardware/haptic-one-shot-wiring.md.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [docs/hardware/haptic-one-shot-wiring.md](../../docs/hardware/haptic-one-shot-wiring.md)
- Verification source: [code/tests/test_haptic_wiring_contract.py](../../code/tests/test_haptic_wiring_contract.py)
- Source classification: `external_hardware_timing_unverified`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:dock_ir_receivers

One receiver to WROOM GPIO36 and one to GPIO39; 3.3V supply, active LOW, external bias and the correct physical TSOP pin order. Reuse reference Vishay TSOP38438 datasheet and ESP32 RMT receiver source. Receiver chip candidate only, no measured sunlight immunity, range or fit.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/TerminalIr/TerminalIr.cpp](../../code/firmware/body/lib/TerminalIr/TerminalIr.cpp)
- Verification source: [code/firmware/body/tests/terminal_ir_tests.cpp](../../code/firmware/body/tests/terminal_ir_tests.cpp)
- Source classification: `read_only_dual_nec_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:dock_ir_beacon_controller

Selected classic Arduino Nano ATmega328P 5V; exact reference SKU A000005 for one dock.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: Arduino / A000005.

[Selected product](https://store-usa.arduino.cc/products/arduino-nano)

Listed unit price $17.99 observed 2026-11-30: Add to cart displayed; 30% sale from $25.70. Stock quantity and checkout unverified.. Reconfirm the actual variant, quantity and checkout total.

Official classic Nano is 5V AVR/ATmega328, 16MHz, Mini-B USB; matches existing classic Nano dock firmware target.

- Source owner: [code/firmware/dock/src/main.cpp](../../code/firmware/dock/src/main.cpp)
- Verification source: [code/tests/test_dock_beacon_reference.py](../../code/tests/test_dock_beacon_reference.py)
- Source classification: `dock_beacon_firmware_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://store-usa.arduino.cc/products/arduino-nano)
- After delivery: Inspect classic ATmega328P board, upload pinned dock firmware and measure 38kHz timing and duty.

### robot:dock_ir_emitter_channels

Two independently aimed Vishay TSAL6200 940nm emitters; one AO3400A channel and current limiting per emitter.

State: **CURRENT_QUOTE_REQUIRED**. Vendor/SKU: Vishay / TSAL6200.

[Selected product](https://www.vishay.com/en/product/81010/)

Manufacturer specifies a 940nm leaded 5mm emitter; device limits do not select the complete resistor/transistor carrier.

- Source owner: [code/firmware/dock/src/main.cpp](../../code/firmware/dock/src/main.cpp)
- Verification source: [code/tests/test_dock_beacon_reference.py](../../code/tests/test_dock_beacon_reference.py)
- Source classification: `dock_beacon_firmware_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.vishay.com/en/product/81010/)
- Sourcing: Obtain current seller quote/stock for two genuine emitters; pilot price is historical.
- Sourcing: Finalize current-limiting, gate resistor, pulldown and carrier/connector BOM.
- Sourcing: Current seller price, availability and delivered quote required.
- After delivery: Measure optical coverage, sunlight immunity, LED current, duty, temperature and baffle alignment.

### robot:dock_contacts

Matched protected 1S charger INPUT only, never directly to bare cell. Include two independent normally closed seat/position switches and independently sampled charger PGOOD, with protected unpowered recessed contacts until safe charger netlist is reviewed.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/tests/test_dock_charge_pins.py](../../code/tests/test_dock_charge_pins.py)
- Source classification: `readonly_contact_detection_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:dock_fixture

Physical autonomous docking unqualified; separately mounted dock per pet

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [docs/cad/remixes/dock/dock_passive_fit.scad](../../docs/cad/remixes/dock/dock_passive_fit.scad)
- Verification source: [code/tests/test_export_fit_kit.py](../../code/tests/test_export_fit_kit.py)
- Source classification: `passive_dock_adapter_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:assembly

Parent assembly includes reported filament, printed chassis/head/gripper, two physical wheel-encoder brackets or qualified integrated mounts, magnet fixtures, optic and camera alignment, each pet's dock fit fixtures, fasteners/inserts/insulated cables and proper rated power connectors. These passive parts are owned here and MUST NOT be charged again as linked encoder purchases. Exact printed mass, actual mount, revision, pack fit and delivered consumables remain unresolved.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [docs/cad/remixes/fusion_assembly_scaffold.py](../../docs/cad/remixes/fusion_assembly_scaffold.py)
- Verification source: [code/tests/test_fusion_scaffold.py](../../code/tests/test_fusion_scaffold.py)
- Source classification: `cad_scaffold_not_assembly`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### station:scd40

Selected 7Semi SCD40 breakout mini ES-12129-v1 for shared station.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: 7Semi / ES-12129-v1.

[Selected product](https://7semi.com/7semi-scd40-co2-temperature-and-humidity-sensor-breakout-mini/)

Listed unit price $33.00 observed 2026-11-30: Listing says 8 left, ships in 24 hours from Mumbai. No checkout reservation or US delivery guarantee.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer lists 2.4-5.5V supply and I2C; use 3.3V pod logic and ventilated enclosure, confirm actual carrier pullups/current.

- Source owner: [code/firmware/room_station/src/main.cpp](../../code/firmware/room_station/src/main.cpp)
- Verification source: [code/tests/test_room_station.py](../../code/tests/test_room_station.py)
- Source classification: `station_read_only_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://7semi.com/7semi-scd40-co2-temperature-and-humidity-sensor-breakout-mini/)
- After delivery: Inspect exact carrier/pullups and current; apply warmup, altitude/pressure and ambient exposure calibration after assembly.

### station:bme688

Selected Waveshare BME688 Environmental Sensor SKU24244; explicitly select BME688 rather than cheaper BME680.

State: **INDEXED_QUOTE_RECONFIRM**. Vendor/SKU: Waveshare / 24244.

[Selected product](https://www.waveshare.com/bme68x-environmental-sensor.htm?sku=24244)

Listed unit price $21.99 observed 2026-11-30: Indexed listing displays Add to Cart; direct live fetch returned 403. Stock unverified.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer listing specifies 3.3V/5V power, onboard logic translation and default I2C. Account for gas heater peaks.

- Source owner: [code/firmware/room_station/src/main.cpp](../../code/firmware/room_station/src/main.cpp)
- Verification source: [code/tests/test_room_station.py](../../code/tests/test_room_station.py)
- Source classification: `station_read_only_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.waveshare.com/bme68x-environmental-sensor.htm?sku=24244)
- Sourcing: Search index reports a three-month-old crawl; reconfirm price, stock and exact BME688 option directly.
- After delivery: Confirm SKU/PCB, address/pullups and heater peaks; calibrate ambient offsets, report VOC resistance without claiming calibrated gas identification.

### station:ld2410c

Selected genuine Hi-Link HLK-LD2410C, not LD2410B or an unidentified clone.

State: **CURRENT_QUOTE_REQUIRED**. Vendor/SKU: Hi-Link / HLK-LD2410C.

[Selected product](https://www.hlktech.net/index.php?id=1095)

Manufacturer manual specifies 5V supply with capacity above 200mA, 3.3V IO and default UART 256000 8N1; do not power from Feather 3.3V.

- Source owner: [code/firmware/room_station/src/main.cpp](../../code/firmware/room_station/src/main.cpp)
- Verification source: [code/tests/test_room_station.py](../../code/tests/test_room_station.py)
- Source classification: `station_read_only_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.hlktech.net/index.php?id=1095)
- [Compatibility source 2](https://r0.hlktech.com/download/HLK-LD2410C-24G/1/HLK%20LD2410C%E7%94%9F%E5%91%BD%E5%AD%98%E5%9C%A8%E6%84%9F%E5%BA%94%E6%A8%A1%E7%BB%84%E8%AF%B4%E6%98%8E%E4%B9%A6%20V1.09.pdf)
- Sourcing: Obtain exact genuine manufacturer/authorized-seller price, stock and delivered quote.
- Sourcing: Current seller price, availability and delivered quote required.
- After delivery: Inspect genuine module, verify 5V peaks, 3.3V UART, pod transport and presence zones/delays after placement.

### station:soil_probe

Selected DFRobot Gravity capacitive soil probe SEN0193, one shared external plant accessory.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: DFRobot / SEN0193.

[Selected product](https://www.dfrobot.com/product-1385.html)

Listed unit price $5.90 observed 2026-11-30: Manufacturer catalog reports In Stock; quantity and checkout delivery unverified.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer lists 3.3-5.5V supply, analog 1.2-2.5V output and included PH2.0 3-pin cable; use pod analog input at 3.3V.

- Source owner: [code/firmware/room_station/src/soil_sample.h](../../code/firmware/room_station/src/soil_sample.h)
- Verification source: [code/tests/test_room_station_full_profile.py](../../code/tests/test_room_station_full_profile.py)
- Source classification: `full_profile_soil_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.dfrobot.com/product-1385.html)
- After delivery: Measure output against Feather ADC limits; calibrate dry/wet substrate and keep electronics above soil/water line.

### station:nfc_game_props

New purchase deferred by user; retain role visibility without first-robot checkout.

State: **DEFERRED_OPTIONAL**. Vendor/SKU: unselected / unselected.

- Source owner: [code/laptop/src/desk_robot/handling.py](../../code/laptop/src/desk_robot/handling.py)
- Verification source: [code/tests/test_handling_integration.py](../../code/tests/test_handling_integration.py)
- Source classification: `host_nfc_game_logic_source`. These are source references; this generator does not run tests or qualify the received part.

### station:amg8833

New purchase deferred by user; retain role visibility without first-robot checkout.

State: **DEFERRED_OPTIONAL**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/room_station/src/thermal_pixels.h](../../code/firmware/room_station/src/thermal_pixels.h)
- Verification source: [code/firmware/room_station/tests/thermal_pixels_tests.cpp](../../code/firmware/room_station/tests/thermal_pixels_tests.cpp)
- Source classification: `station_thermal_source`. These are source references; this generator does not run tests or qualify the received part.

### station:room_controller

Reuse reported-owned Adafruit Feather nRF52840 Express #4062; no new Adafruit purchase.

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: Adafruit / 4062.

[Selected product](https://www.adafruit.com/product/4062)

3.3V logic controller; supply/USB budgets must include simultaneous sensor peaks. LD2410C needs a qualified 5V supply branch.

- Source owner: [code/firmware/room_station/src/main.cpp](../../code/firmware/room_station/src/main.cpp)
- Verification source: [code/tests/test_room_station.py](../../code/tests/test_room_station.py)
- Source classification: `station_usb_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.adafruit.com/product/4062)
- After delivery: Inspect owned board and USB cable; measure simultaneous pod rail/USB peaks, resets, warmup and serial continuity.

### n20_motor_candidate

Not selected: reuse the user-approved owned 5V 28BYJ48 + ULN2003 pair.

State: **REJECTED_ALTERNATIVE**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/platformio.ini](../../code/firmware/body/platformio.ini)
- Verification source: [code/firmware/body/tests/guarded_body_tests.cpp](../../code/firmware/body/tests/guarded_body_tests.cpp)
- Source classification: `alternate_dc_firmware_only`. These are source references; this generator does not run tests or qualify the received part.

### drv8833_driver_candidate

Not selected: reuse the user-approved owned 5V 28BYJ48 + ULN2003 pair.

State: **REJECTED_ALTERNATIVE**. Vendor/SKU: unselected / unselected.

- Source owner: [docs/hardware/dc-motor-independent-watchdog.md](../../docs/hardware/dc-motor-independent-watchdog.md)
- Verification source: [code/tests/test_dc_motor_watchdog_contract.py](../../code/tests/test_dc_motor_watchdog_contract.py)
- Source classification: `alternate_dc_firmware_only`. These are source references; this generator does not run tests or qualify the received part.

### bq24075_charger_candidate

BQ24075 power-path selected at IC level with real pack 10k NTC to TS and no second fuel gauge; exact carrier unresolved.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

TI BQ24075 supports 1S Li-ion power path and external NTC. Carrier must expose usable TS, CHG, PGOOD and controls with rated BAT-to-OUT path; fixed TS resistor is not a pack thermistor.

- Source owner: [code/scripts/power_preflight.py](../../code/scripts/power_preflight.py)
- Verification source: [code/tests/test_power_preflight.py](../../code/tests/test_power_preflight.py)
- Source classification: `charger_paper_screen_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.ti.com/lit/ds/symlink/bq24075.pdf)
- Sourcing: No exact purchasable non-Adafruit carrier with verified schematic, TS wiring, PCB revision and compatible current/thermal behavior established.
- Sourcing: SparkFun PRT-13777 includes BQ27441 and duplicates the selected MAX17048; do not substitute.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.
- After delivery: Verify pack NTC-to-TS continuity, hot/cold open/short inhibition, CHG/PGOOD, input limiting and load-sharing faults.

### boost_5v_candidate

Selected Pololu S13V30F5 #4082 fixed 5V buck-boost, one for the first robot.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: Pololu / 4082.

[Selected product](https://www.pololu.com/product/4082)

Listed unit price $17.95 observed 2026-11-30: Rationed (Active and Preferred); backorders allowed. Immediate quantity not guaranteed.. Reconfirm the actual variant, quantity and checkout total.

Published input 2.8-22V spans intended BQ24075 OUT voltage range. Continuous output depends on VIN, temperature and load; 3A headline is not a 1S loaded-robot guarantee.

- Source owner: [code/scripts/power_preflight.py](../../code/scripts/power_preflight.py)
- Verification source: [code/tests/test_power_preflight.py](../../code/tests/test_power_preflight.py)
- Source classification: `boost_paper_screen_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.pololu.com/product/4082)
- Sourcing: Confirm ship date/available quantity; backorders allowed does not mean in stock.
- After delivery: Measure depleted-cell input current, BQ24075 BAT/OUT drop, boost transients and temperature with steppers, servos, audio and sensors.

### protected_ntc_pack

Protected 1S pack with real 10k NTC and rated complete connector/lead harness; exact pack not selected.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/scripts/screen_vendor_battery_harness.py](../../code/scripts/screen_vendor_battery_harness.py)
- Verification source: [code/tests/test_vendor_battery_harness.py](../../code/tests/test_vendor_battery_harness.py)
- Source classification: `pack_paper_screen_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.batteryspace.com/custom-polymer-li-ion-battery-3-7v-2000mah-7-4-wh-4a-rate-with-10k-thermistor.aspx)
- Sourcing: Existing manufacturer variants do not establish assembled envelope, continuous plus transient current, connector ampacity, NTC characteristic and polarity together.
- Sourcing: Resolve canonical protected-pack/harness audit and obtain exact protected assembled pack quote; do not assume any third wire is a compatible NTC.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.
- After delivery: Inspect actual dimensions, protection, lead/connector identity and NTC characteristic; qualify current, thermal limits and clearance.

### dock_5v_adapter

Selected MEAN WELL GST18A05-P1J; grounded C13 mains lead and matching center-positive DC harness also required.

State: **CURRENT_QUOTE_REQUIRED**. Vendor/SKU: MEAN WELL / GST18A05-P1J.

[Selected product](https://www.meanwell.com/Upload/PDF/GST18A/GST18A-SPEC.PDF)

Manufacturer identifies 5V variant as 3A/15W and Class I C14 input. Source the appropriate grounded mains lead; this is dock supply, not direct battery wiring.

- Source owner: [code/scripts/power_preflight.py](../../code/scripts/power_preflight.py)
- Verification source: [code/tests/test_power_preflight.py](../../code/tests/test_power_preflight.py)
- Source classification: `dock_adapter_paper_screen_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.meanwell.com/Upload/PDF/GST18A/GST18A-SPEC.PDF)
- Sourcing: Select seller SKU/stock, US-compatible grounded C13 cord and matching DC jack/harness; shipping and tax unknown.
- Sourcing: Current seller price, availability and delivered quote required.
- After delivery: Verify received polarity/marking, dock input protection and loaded voltage/current before energizing contacts.

### dock_ir_transistor_channels

Two Alpha & Omega AO3400A SOT-23 low-side channels paired with two TSAL6200 emitters; complete passive/carrier BOM required.

State: **CURRENT_QUOTE_REQUIRED**. Vendor/SKU: Alpha & Omega Semiconductor / AO3400A.

[Selected product](https://www.aosmd.com/products/mosfets/low-voltage-mosfets-12v-30v/ao3400a)

Manufacturer specifies RDS(on) at VGS 2.5V and 4.5V; 5V Nano output is within gate ratings. Package pinout and current-limiting design still need final carrier.

- Source owner: [code/firmware/dock/src/main.cpp](../../code/firmware/dock/src/main.cpp)
- Verification source: [code/tests/test_dock_beacon_reference.py](../../code/tests/test_dock_beacon_reference.py)
- Source classification: `dock_driver_source_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.aosmd.com/products/mosfets/low-voltage-mosfets-12v-30v/ao3400a)
- Sourcing: Exact carrier or assembly BOM, current/gate resistors, pulldowns and seller quote for two complete channels required.
- Sourcing: Current seller price, availability and delivered quote required.
- After delivery: Verify MOSFET pinout, fail-low gate bias, LED current and thermal behavior at actual 38kHz duty.

### shared_room_controller

Reuse reported-owned Adafruit Feather nRF52840 Express #4062; no new Adafruit purchase.

State: **INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE**. Vendor/SKU: Adafruit / 4062.

[Selected product](https://www.adafruit.com/product/4062)

3.3V logic controller; supply/USB budgets must include simultaneous sensor peaks. LD2410C needs a qualified 5V supply branch.

- Source owner: [code/firmware/room_station/platformio.ini](../../code/firmware/room_station/platformio.ini)
- Verification source: [code/tests/test_room_station_full_profile.py](../../code/tests/test_room_station_full_profile.py)
- Source classification: `shared_feather_firmware_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.adafruit.com/product/4062)
- Sourcing: Current seller price, availability and delivered quote required.
- After delivery: Inspect owned board and USB cable; measure simultaneous pod rail/USB peaks, resets, warmup and serial continuity.

### room_scd40

Selected 7Semi SCD40 breakout mini ES-12129-v1 for shared station.

State: **INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE**. Vendor/SKU: 7Semi / ES-12129-v1.

[Selected product](https://7semi.com/7semi-scd40-co2-temperature-and-humidity-sensor-breakout-mini/)

Listed unit price $33.00 observed 2026-11-30: Listing says 8 left, ships in 24 hours from Mumbai. No checkout reservation or US delivery guarantee.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer lists 2.4-5.5V supply and I2C; use 3.3V pod logic and ventilated enclosure, confirm actual carrier pullups/current.

- Source owner: [code/firmware/room_station/src/main.cpp](../../code/firmware/room_station/src/main.cpp)
- Verification source: [code/tests/test_room_station.py](../../code/tests/test_room_station.py)
- Source classification: `station_read_only_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://7semi.com/7semi-scd40-co2-temperature-and-humidity-sensor-breakout-mini/)
- After delivery: Inspect exact carrier/pullups and current; apply warmup, altitude/pressure and ambient exposure calibration after assembly.

### room_bme688

Selected Waveshare BME688 Environmental Sensor SKU24244; explicitly select BME688 rather than cheaper BME680.

State: **INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE**. Vendor/SKU: Waveshare / 24244.

[Selected product](https://www.waveshare.com/bme68x-environmental-sensor.htm?sku=24244)

Listed unit price $21.99 observed 2026-11-30: Indexed listing displays Add to Cart; direct live fetch returned 403. Stock unverified.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer listing specifies 3.3V/5V power, onboard logic translation and default I2C. Account for gas heater peaks.

- Source owner: [code/firmware/room_station/src/main.cpp](../../code/firmware/room_station/src/main.cpp)
- Verification source: [code/tests/test_room_station.py](../../code/tests/test_room_station.py)
- Source classification: `station_read_only_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.waveshare.com/bme68x-environmental-sensor.htm?sku=24244)
- Sourcing: Search index reports a three-month-old crawl; reconfirm price, stock and exact BME688 option directly.
- After delivery: Confirm SKU/PCB, address/pullups and heater peaks; calibrate ambient offsets, report VOC resistance without claiming calibrated gas identification.

### room_ld2410c

Selected genuine Hi-Link HLK-LD2410C, not LD2410B or an unidentified clone.

State: **INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE**. Vendor/SKU: Hi-Link / HLK-LD2410C.

[Selected product](https://www.hlktech.net/index.php?id=1095)

Manufacturer manual specifies 5V supply with capacity above 200mA, 3.3V IO and default UART 256000 8N1; do not power from Feather 3.3V.

- Source owner: [code/firmware/room_station/src/main.cpp](../../code/firmware/room_station/src/main.cpp)
- Verification source: [code/tests/test_room_station.py](../../code/tests/test_room_station.py)
- Source classification: `station_read_only_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.hlktech.net/index.php?id=1095)
- [Compatibility source 2](https://r0.hlktech.com/download/HLK-LD2410C-24G/1/HLK%20LD2410C%E7%94%9F%E5%91%BD%E5%AD%98%E5%9C%A8%E6%84%9F%E5%BA%94%E6%A8%A1%E7%BB%84%E8%AF%B4%E6%98%8E%E4%B9%A6%20V1.09.pdf)
- Sourcing: Obtain exact genuine manufacturer/authorized-seller price, stock and delivered quote.
- Sourcing: Current seller price, availability and delivered quote required.
- After delivery: Inspect genuine module, verify 5V peaks, 3.3V UART, pod transport and presence zones/delays after placement.

### room_amg8833

New purchase deferred by user; retain role visibility without first-robot checkout.

State: **DEFERRED_OPTIONAL**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/room_station/src/thermal_pixels.h](../../code/firmware/room_station/src/thermal_pixels.h)
- Verification source: [code/firmware/room_station/tests/thermal_pixels_tests.cpp](../../code/firmware/room_station/tests/thermal_pixels_tests.cpp)
- Source classification: `station_thermal_source`. These are source references; this generator does not run tests or qualify the received part.

### room_soil_probe

Selected DFRobot Gravity capacitive soil probe SEN0193, one shared external plant accessory.

State: **INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE**. Vendor/SKU: DFRobot / SEN0193.

[Selected product](https://www.dfrobot.com/product-1385.html)

Listed unit price $5.90 observed 2026-11-30: Manufacturer catalog reports In Stock; quantity and checkout delivery unverified.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer lists 3.3-5.5V supply, analog 1.2-2.5V output and included PH2.0 3-pin cable; use pod analog input at 3.3V.

- Source owner: [code/firmware/room_station/src/soil_sample.h](../../code/firmware/room_station/src/soil_sample.h)
- Verification source: [code/tests/test_soil_calibration.py](../../code/tests/test_soil_calibration.py)
- Source classification: `station_soil_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.dfrobot.com/product-1385.html)
- After delivery: Measure output against Feather ADC limits; calibrate dry/wet substrate and keep electronics above soil/water line.

### room_nfc_game_tokens

New purchase deferred by user; retain role visibility without first-robot checkout.

State: **DEFERRED_OPTIONAL**. Vendor/SKU: unselected / unselected.

- Source owner: [code/laptop/src/desk_robot/handling.py](../../code/laptop/src/desk_robot/handling.py)
- Verification source: [code/tests/test_handling_integration.py](../../code/tests/test_handling_integration.py)
- Source classification: `nfc_host_logic_source`. These are source references; this generator does not run tests or qualify the received part.

## Assembly qualification after delivery

- Inspect actual received quantity, PCB revision, polarity and connector pinout before applying power.
- Complete existing isolated rail, thermal, charging, stall-cutoff and loaded motion acceptance before their applicable physical release.
- Calibrate range/cliff surfaces, encoders, grip, touch, soil dry/wet points, room sensor offsets and dock optics after delivery.
