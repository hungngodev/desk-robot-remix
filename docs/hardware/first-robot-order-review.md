# First robot, dock and shared station: ordering review

Generated from `full-feature-plan.json` with `python code/scripts/procurement_release.py --format order-review-markdown`.

Source review date: 2026-12-04. Selected drivetrain: guarded stepper. One fuel gauge. Optional thermal, soil probe (D351) and NFC extras stay deferred.

This is the complete role inventory for choosing orders before delivery. Listing prices and reported stock do not prove received stock, delivered cost, physical qualification, or purchase approval.

**Priced subset only: $233.35.** Known prior paid floor: $13.67; prior spend remains unreconciled. Shipping, tax and the unpriced roles are excluded. The approved cap is $300.00. The exact full-cart total and overage are still unknown.

## Listed order quantities

Demand is separate from whole packages and their projected contents. Projected surplus is not received or inspected stock. Listed subtotals exclude shipping and tax.

| Role | New demand | Units per pack | Packs | Transacted units | Surplus | Listed pack USD | Listed line USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| robot:cliff_obstacle | 8 | 2 | 4 | 8 | 0 | $2.99 | $11.96 |
| robot:i2c_mux | 2 | 1 | 2 | 2 | 0 | $6.95 | $13.90 |
| robot:amp | 1 | 3 | 1 | 3 | 2 | $2.59 | $2.59 |
| robot:speaker | 1 | 1 | 1 | 1 | 0 | $4.44 | $4.44 |
| robot:cap1188 | 1 | 1 | 1 | 1 | 0 | $6.95 | $6.95 |
| robot:apds9960 | 1 | 1 | 1 | 1 | 0 | $2.25 | $2.25 |
| robot:fsr | 2 | 1 | 2 | 2 | 0 | $9.35 | $18.70 |
| robot:ads1115 | 1 | 1 | 1 | 1 | 0 | $1.50 | $1.50 |
| robot:rgb | 1 | 1 | 1 | 1 | 0 | $1.50 | $1.50 |
| robot:logic_level | 1 | 1 | 1 | 1 | 0 | $0.12 | $0.12 |
| robot:as5600 | 3 | 1 | 3 | 3 | 0 | $1.08 | $3.24 |
| robot:max17048 | 1 | 1 | 1 | 1 | 0 | $4.70 | $4.70 |
| robot:sensor_3v3 | 1 | 1 | 1 | 1 | 0 | $5.95 | $5.95 |
| robot:bumper | 2 | 1 | 2 | 2 | 0 | $2.35 | $4.70 |
| robot:sht41 | 1 | 1 | 1 | 1 | 0 | $3.20 | $3.20 |
| robot:pn532 | 1 | 1 | 1 | 1 | 0 | $17.50 | $17.50 |
| robot:mcp23017 | 1 | 1 | 1 | 1 | 0 | $5.90 | $5.90 |
| robot:dock_ir_receivers | 2 | 1 | 2 | 2 | 0 | $0.90 | $1.80 |
| robot:dock_ir_beacon_controller | 1 | 1 | 1 | 1 | 0 | $17.99 | $17.99 |
| station:scd40 | 1 | 1 | 1 | 1 | 0 | $33.00 | $33.00 |
| station:bme688 | 1 | 1 | 1 | 1 | 0 | $21.99 | $21.99 |
| station:ld2410c | 1 | 1 | 1 | 1 | 0 | $2.46 | $2.46 |
| station:room_controller | 1 | 1 | 1 | 1 | 0 | $10.99 | $10.99 |
| robot:cap_power:boost_5v_candidate | 1 | 1 | 1 | 1 | 0 | $17.95 | $17.95 |
| robot:dock_fixture:dock_5v_adapter | 1 | 1 | 1 | 1 | 0 | $18.07 | $18.07 |

## Required checkout work

- Unpriced required carriers, harnesses, protection and assembly items remain.
- Listing stock is not reserved stock; confirm variants, quantities and ship dates.
- Shipping, tax, duties and discounts require seller/destination checkout quotes.
- Reconcile all prior spending; known Sense payment is not the entire history.
- Keep the approved $300.00 cap until a complete exact landed total and overage are verified.
- Incomplete or unverified listing/package quotes excluded from priced subtotal: robot:dock_ir_emitter_channels, robot:dock_ir_emitter_channels:dock_ir_transistor_channels.

## All 49 parent roles

| Role | First unit qty | New qty if reported stock works | Selection | State |
| --- | ---: | ---: | --- | --- |
| robot:xiao_sense | 1 | 0 | At least one ordered; do not duplicate order | PAID_OR_ORDERED_RECONCILIATION_PENDING |
| robot:wroom | 1 | 0 | Already reported at least one | REPORTED_STOCK_INSPECTION_PENDING |
| robot:oled | 1 | 0 | Already reported at least one | REPORTED_STOCK_INSPECTION_PENDING |
| robot:stepper | 2 | 0 | Reuse two of five reported-owned 5V 28BYJ48 motors and matching ULN2003 drivers; user-selected stepper architecture. | REPORTED_STOCK_INSPECTION_PENDING |
| robot:uln2003 | 2 | 0 | Reuse two of five reported-owned 5V 28BYJ48 motors and matching ULN2003 drivers; user-selected stepper architecture. | REPORTED_STOCK_INSPECTION_PENDING |
| robot:mg90s | 2 | 0 | About 10 estimated owned; recount before buying | ESTIMATED_STOCK_RECOUNT_PENDING |
| robot:imu | 1 | 1 | Generic GY-521 MPU6050 six-axis breakout (3.3V logic, I2C 0x68); stock audit 2026-12-04 confirmed zero owned. | EXACT_CARRIER_REQUIRED |
| robot:head_touch | 1 | 0 | At least one photographed; retain as independent local stop | REPORTED_STOCK_INSPECTION_PENDING |
| robot:max30102 | 1 | 0 | Original user HTML says this is APPROVED as a robot-mounted paw pad and claims about five are already owned. Independent photo audit did not establish exact stock. No purchase before recount and module voltage check. Use WROOM I2C 0x57, not Sense GPIO41/42 PDM mic. | ESTIMATED_STOCK_RECOUNT_PENDING |
| robot:cliff_obstacle | 8 | 8 | Eight TENSTAR CJVL53L0XV2 double-hole GY-530 VL53L0X positions. Obtain one 2-piece sample pack first and match its PCB revision for the remaining boards. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:i2c_mux | 2 | 2 | Two SparkFun BOB-16784 TCA9548A red boards. Leave the range mux at 0x70 and close ADR0 for accessory mux 0x71. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:amp | 1 | 1 | TENSTAR ROBOT MAX98357A I2S mono amplifier (3-piece BGA/WLP-9 pack, $2.59 = $0.86/pc) for the Sense head. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:speaker | 1 | 1 | Challenge CS20-02P110-04-1X, rectangular 20 × 16 × 4.7 mm, 8 Ω, 2 W. DigiKey 2603-CS20-02P110-04-1X-ND (2030 4 Ω rejected for 3.2 W peak load and CAD pocket mismatch). | INDEXED_QUOTE_RECONFIRM |
| robot:cap1188 | 1 | 1 | ElectroPeak SEN-25-020 assembled eight-input CAP1188 touch controller. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:touch_electrodes | 1 | 1 | Eight zones per pet, not more controllers | SUBASSEMBLY_COMPONENTS_REQUIRED |
| robot:apds9960 | 1 | 1 | ElectroPeak SEN-24-027 APDS9960 for proximity and gesture. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:fsr | 2 | 2 | Two Interlink 34-00015 FSR402 short-tail pads, one for the belly and one for the jaw. | INDEXED_QUOTE_RECONFIRM |
| robot:ads1115 | 1 | 1 | ElectroPeak COM-05-045 ADS1115 four-channel breakout for the belly and jaw FSR inputs. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:rgb | 1 | 1 | One SparkFun BOB-13282 WS2812B single pixel for the Sense expression output. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:logic_level | 1 | 1 | TI SN74AHCT1G125DBVR single buffer, DBV SOT-23-5. DigiKey cut tape 296-4708-1-ND. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:as5600 | 3 | 3 | Three ElectroPeak SEN-23-011 AS5600 modules for nose, left wheel and right wheel. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:encoder_magnets | 3 | 3 | Three diametric magnets. First screen the magnets supplied with the chosen SEN-23-011 boards. | EXACT_CARRIER_REQUIRED |
| robot:ina226 | 1 | 1 | Default INA226 0x40 firmware expects a 10 mOhm shunt; opt-in esp32_full_shunt_lab targets an EXACT 5 mOhm Kelvin shunt. Candidate resistor Vishay WSL25125L000FEA18, 0.005 ohm 1 percent 2 watt 2512, LCSC C844694 around $0.52 each before shipping versus DigiKey around $1.78 each. Exact resistor pinout and rating source https://www.lcsc.com/product-detail/C844694.html. This selects the low-cost RESISTOR VALUE and reference SKU, not an electrically qualified generic INA226 breakout or charger board. Check actual installed shunt, proper Kelvin layout, high current 2W copper dissipation, connector, source calibration and polarity before installing battery. | EXACT_CARRIER_REQUIRED |
| robot:max17048 | 1 | 1 | 7Semi BO-10143 MAX17048 LiPoly/LiIon Fuel Gauge Mini Breakout; single standalone 0x36 fuel gauge with no second charger-integrated BQ27441/MAX17048 gauge. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:cap_power | 1 | 1 | Protected 1S pack with real 10k NTC to BQ24075 TS, Pololu #4082 fixed 5V and one MAX17048; separate components. | SUBASSEMBLY_COMPONENTS_REQUIRED |
| robot:sensor_3v3 | 1 | 1 | Pololu #2873 S9V11F3S5C3 for the dedicated 3.3 V expansion sensor rail. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:switch_power | 1 | 1 | One rated assembly kit; no high current DuPont wires. Must include: 1N5817 Schottky (head 5V backfeed block), 470uF >=10V servo bulk cap, MAX98357A 0.1uF + 10uF bypass caps, main power switch, fuse + holder, GPIO35 bumper pull-up resistor, per-profile actuator reset-bias pulldowns, and Kapton insulating backing for touch foil. | SUBASSEMBLY_COMPONENTS_REQUIRED |
| robot:bumper | 2 | 2 | Two exact D2F-01L3 low-current SPDT simulated-roller switches. Wire COM and NC in the GPIO35 series loop. | INDEXED_QUOTE_RECONFIRM |
| robot:reed | 1 | 0 | One owned; optional read-only MCP23017 GPIOB0 active-low reed input on mux 0x71 lane 5. WROOM GPIO36 is reserved exclusively for left terminal IR receiver. | REPORTED_STOCK_INSPECTION_PENDING |
| robot:pir | 1 | 0 | One owned; optional read-only MCP23017 GPIOB1 active-high PIR input on mux 0x71 lane 5, level verified <=3.3V. Gated on explicit esp32_full_interaction_lab (-DDESK_ROBOT_ENABLE_PIR=1). WROOM GPIO39 is reserved exclusively for right terminal IR receiver. | REPORTED_STOCK_INSPECTION_PENDING |
| robot:bmp280 | 1 | 0 | One photographed; do not mistake for humidity sensor | REPORTED_STOCK_INSPECTION_PENDING |
| robot:sht41 | 1 | 1 | 7Semi ES-13522 SHT41 Digital Humidity and Temperature Sensor Tiny Breakout I2C Qwiic (14.35 × 6.12 mm, fixed 0x44) for opt-in local temperature and humidity changes. Deliberate breath interaction remains an unqualified expansion. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:pn532 | 1 | 1 | Seeed Grove NFC PN532 113020006, set the carrier to I2C mode for accessory lane 5. | INDEXED_QUOTE_RECONFIRM |
| robot:mcp23017 | 1 | 1 | DFRobot DFR0626 MCP23017 expander at 0x20 on accessory lane 5. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:haptic_motor | 1 | 0 | One photographed; buy further units after count | REPORTED_STOCK_INSPECTION_PENDING |
| robot:haptic_driver | 1 | 1 | MCP23017 GPB2 triggers a generic 3.3V CD74HC123 hardware one-shot into an AO3400 low-side MOSFET stage (requires exact RC/bias passives: 180kOhm timing R, 1uF timing C, 100nF VCC decoupling, 10kOhm GPB2 pulldown, 100kOhm gate pulldown, gate series R, 1N4148 flyback diode). See docs/hardware/haptic-one-shot-wiring.md. | SUBASSEMBLY_COMPONENTS_REQUIRED |
| robot:dock_ir_receivers | 2 | 2 | Two Vishay TSOP38438 through-hole 38 kHz receivers for the left and right dock channels. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:dock_ir_beacon_controller | 1 | 1 | Selected classic Arduino Nano ATmega328P 5V; exact reference SKU A000005 for one dock. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| robot:dock_ir_emitter_channels | 2 | 2 | Two independently aimed Vishay TSAL6200 940nm emitters; one AO3400A channel and current limiting per emitter. | CURRENT_QUOTE_REQUIRED |
| robot:dock_contacts | 1 | 1 | Non-magnetic recessed keyed spring contacts preferred (charger INPUT only, never bare cell), paired with two independent NC seat switches and hardware default-OFF dock interlock. Magnetic pogo sets require shrouding against ferrous desk debris AND measured breakaway pull force strictly below 28BYJ-48 stepper undock traction. | SUBASSEMBLY_COMPONENTS_REQUIRED |
| robot:dock_fixture | 1 | 1 | Physical autonomous docking unqualified; separately mounted dock per pet | SUBASSEMBLY_COMPONENTS_REQUIRED |
| robot:assembly | 1 | 1 | Parent assembly includes reported filament, printed chassis/head/gripper, two physical wheel-encoder brackets or qualified integrated mounts, magnet fixtures, optic and camera alignment, each pet's dock fit fixtures, fasteners/inserts/insulated cables and proper rated power connectors. These passive parts are owned here and MUST NOT be charged again as linked encoder purchases. Exact printed mass, actual mount, revision, pack fit and delivered consumables remain unresolved. | SUBASSEMBLY_COMPONENTS_REQUIRED |
| station:scd40 | 1 | 1 | Selected 7Semi SCD40 breakout mini ES-12129-v1 for shared station. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| station:bme688 | 1 | 1 | Selected Waveshare BME688 Environmental Sensor SKU24244; explicitly select BME688 rather than cheaper BME680. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| station:ld2410c | 1 | 1 | Selected genuine Hi-Link HLK-LD2410C, not LD2410B or an unidentified clone. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |
| station:soil_probe | 0 | 0 | DFRobot Gravity capacitive soil probe SEN0193 ($5.90 ref) deferred per D351 hold for Wave 1; retain role visibility and firmware A0 ADC support (ROOM_SOIL_FITTED=1) without first-robot checkout. | DEFERRED_OPTIONAL |
| station:nfc_game_props | 0 | 0 | New purchase deferred by user; retain role visibility without first-robot checkout. | DEFERRED_OPTIONAL |
| station:amg8833 | 0 | 0 | New purchase deferred by user; retain role visibility without first-robot checkout. | DEFERRED_OPTIONAL |
| station:room_controller | 1 | 1 | Selected Seeed Studio XIAO nRF52840 (XIAO BLE, SKU 102010448) for shared room station (stock audit 2026-12-04 confirmed Feather nRF52840 is NOT owned). MUST pair with an external >=500 mA 3.3 V regulator off USB 5 V for SCD40/BME688 (onboard SGM2040-3.3 is 250 mA max) and a >200 mA 5 V VBUS branch for LD2410C. | SOURCE_REVIEWED_CONFIRM_CHECKOUT |

## Fourteen linked component decisions

- **n20_motor_candidate**: Not selected: reuse the user-approved owned 5V 28BYJ48 + ULN2003 pair.. Additional quantity 0; REJECTED_ALTERNATIVE. Parent: `robot:stepper`.
- **drv8833_driver_candidate**: Not selected: reuse the user-approved owned 5V 28BYJ48 + ULN2003 pair.. Additional quantity 0; REJECTED_ALTERNATIVE. Parent: `robot:uln2003`.
- **bq24075_charger_candidate**: BQ24075 power-path selected at IC level (50 mOhm / 4.5 A BAT-to-OUT, real Semitec 103AT-2 B25/85=3435K 10k NTC to TS, no second fuel gauge); MCP73871 is REJECTED (200 mOhm / ~1.0-1.8 A BAT-to-OUT fails depleted-cell load, generic boards tie fixed 10k THERM). Exact compact carrier unresolved.. Additional quantity 1; EXACT_CARRIER_REQUIRED. Parent: `robot:cap_power`.
- **boost_5v_candidate**: Selected Pololu S13V30F5 #4082 fixed 5V buck-boost, one for the first robot (XL63070/TPS63070 clones REJECTED for depleted 3.0V->5.0V droop and loaded startup hiccup).. Additional quantity 1; SOURCE_REVIEWED_CONFIRM_CHECKOUT. Parent: `robot:cap_power`.
- **protected_ntc_pack**: Protected 1S flat pouch pack (<=86 x 35 x 14 mm CAD envelope, >=5 A continuous PCM, >=22 AWG rated connector) with real Semitec 103AT-2 NTC (10 kOhm @ 25 C, B25/85 = 3435 K per TI BQ24075 SLUS810N 9.3.6). Cylindrical 18650 (dia 18.2 mm, ~21-22 mm w/ holder) does NOT fit the 14 mm tray without deepening tray to >=22 mm + >=5 A PCM + Kapton-strapped 103AT-2 NTC.. Additional quantity 1; EXACT_CARRIER_REQUIRED. Parent: `robot:cap_power`.
- **dock_5v_adapter**: Selected MEAN WELL GST18A05-P1J; grounded C13 mains lead and matching center-positive DC harness also required.. Additional quantity 1; SOURCE_REVIEWED_CONFIRM_CHECKOUT. Parent: `robot:dock_fixture`.
- **dock_ir_transistor_channels**: Two Alpha & Omega AO3400A SOT-23 low-side channels paired with two TSAL6200 emitters; complete passive/carrier BOM required.. Additional quantity 2; CURRENT_QUOTE_REQUIRED. Parent: `robot:dock_ir_emitter_channels`.
- **shared_room_controller**: Selected Seeed Studio XIAO nRF52840 (XIAO BLE, SKU 102010448) for shared room station (stock audit 2026-12-04 confirmed Feather nRF52840 is NOT owned). MUST pair with an external >=500 mA 3.3 V regulator off USB 5 V for SCD40/BME688 (onboard SGM2040-3.3 is 250 mA max) and a >200 mA 5 V VBUS branch for LD2410C.. Additional quantity 0; INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE. Parent: `station:room_controller`.
- **room_scd40**: Selected 7Semi SCD40 breakout mini ES-12129-v1 for shared station.. Additional quantity 0; INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE. Parent: `station:scd40`.
- **room_bme688**: Selected Waveshare BME688 Environmental Sensor SKU24244; explicitly select BME688 rather than cheaper BME680.. Additional quantity 0; INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE. Parent: `station:bme688`.
- **room_ld2410c**: Selected genuine Hi-Link HLK-LD2410C, not LD2410B or an unidentified clone.. Additional quantity 0; INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE. Parent: `station:ld2410c`.
- **room_amg8833**: New purchase deferred by user; retain role visibility without first-robot checkout.. Additional quantity 0; DEFERRED_OPTIONAL. Parent: `station:amg8833`.
- **room_soil_probe**: DFRobot Gravity capacitive soil probe SEN0193 ($5.90 ref) deferred per D351 hold for Wave 1; retain role visibility and firmware A0 ADC support (ROOM_SOIL_FITTED=1) without first-robot checkout.. Additional quantity 0; DEFERRED_OPTIONAL. Parent: `station:soil_probe`.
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

Generic GY-521 MPU6050 six-axis breakout (3.3V logic, I2C 0x68); stock audit 2026-12-04 confirmed zero owned.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

WROOM upstream I2C bus expects 3.3V-safe MPU6050 at 0x68 (WHO_AM_I 0x75=0x68). Generic GY-521 carriers include an onboard 3.3V LDO and pull-ups; verify pull-up voltage and genuine MPU6050 die before energizing.

- Source owner: [code/firmware/body/lib/BerryImu/BerryImu.cpp](../../code/firmware/body/lib/BerryImu/BerryImu.cpp)
- Verification source: [code/firmware/body/tests/berry_imu_tests.cpp](../../code/firmware/body/tests/berry_imu_tests.cpp)
- Source classification: `identity_and_readonly_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://invensense.tdk.com/wp-content/uploads/2015/02/MPU-6000-Datasheet1.pdf)
- Sourcing: Confirm exact generic GY-521 seller listing, landed checkout price, and 3.3V I2C pull-up domain (do not expose WROOM SDA/SCL to 5V).
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.
- After delivery: Measure SDA/SCL pull-up voltage at 3.3V, verify WHO_AM_I 0x68 and axis orientation on bench before mounting.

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

Eight TENSTAR CJVL53L0XV2 double-hole GY-530 VL53L0X positions. Obtain one 2-piece sample pack first and match its PCB revision for the remaining boards.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: TENSTAR ROBOT / CJVL53L0XV2.

[Selected product](https://www.aliexpress.com/item/1005008660297436.html)

Listed unit price $1.50 observed 2026-12-04: Seller page lists 2pcs CJVL53L0X option in stock at $2.99 ($1.50/pc) without a reserved quantity. Reconfirm the actual variant, quantity and checkout total.

The listing and CJVL53L0XV2 pinout guide describe a 24.6 × 12.0 mm double-hole purple VL53L0X carrier (25.0 × 12.0 mm CAD envelope) with 2.6–5.5 V supply and onboard 2.8 V LDO. The WROOM uses the ST chip at 0x29 on eight separate 0x70 mux lanes.

- Source owner: [code/firmware/body/lib/TofBus/TofBus.cpp](../../code/firmware/body/lib/TofBus/TofBus.cpp)
- Verification source: [code/firmware/body/tests/tof_mux_tests.cpp](../../code/firmware/body/tests/tof_mux_tests.cpp)
- Source classification: `local_guarded_ranger_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.aliexpress.com/item/1005008660297436.html)
- [Compatibility source 2](https://www.espboards.dev/sensors/vl53l0xv2/)
- [Compatibility source 3](https://www.st.com/resource/datasheet/vl53l0x.pdf)
- Sourcing: Confirm the AliExpress listing ships the exact CJVL53L0XV2 purple double-hole PCB revision for all eight. Minimum pack size is 2 pieces ($2.99, $1.50/pc); the displayed eight-unit price is a cost projection.
- After delivery: Verify the sample chip identity, SDA/SCL pull-up voltage, short-range floor readings and loaded desk-edge response before obtaining matching boards for the remaining positions.

### robot:i2c_mux

Two SparkFun BOB-16784 TCA9548A red boards. Leave the range mux at 0x70 and close ADR0 for accessory mux 0x71.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: SparkFun / BOB-16784.

[Selected product](https://www.sparkfun.com/sparkfun-qwiic-mux-breakout-8-channel-tca9548a.html)

Listed unit price $6.95 observed 2026-11-30: Manufacturer page lists in stock. Reconfirm the actual variant, quantity and checkout total.

The exact red board has eight switched pairs, a 3.3 V Qwiic supply, address jumpers, documented pull-up options and a published schematic. The cheaper COM-05-067 listing has a conflicting PCA9548A board image.

- Source owner: [code/firmware/body/lib/TofBus/TofBus.cpp](../../code/firmware/body/lib/TofBus/TofBus.cpp)
- Verification source: [code/firmware/body/tests/tof_mux_tests.cpp](../../code/firmware/body/tests/tof_mux_tests.cpp)
- Source classification: `two_mux_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.sparkfun.com/sparkfun-qwiic-mux-breakout-8-channel-tca9548a.html)
- [Compatibility source 2](https://learn.sparkfun.com/tutorials/qwiic-mux-hookup-guide/all)
- Sourcing: Include the required upstream connector pigtails and downstream harness in the assembly quote.
- After delivery: Confirm both addresses, the received pull-up configuration, single-lane isolation and the complete installed bus timing.

### robot:amp

TENSTAR ROBOT MAX98357A I2S mono amplifier (3-piece BGA/WLP-9 pack, $2.59 = $0.86/pc) for the Sense head.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: TENSTAR ROBOT / MAX98357A-BGA.

[Selected product](https://www.aliexpress.com/item/1005008660121858.html)

Listed unit price $0.86 observed 2026-12-04: AliExpress listing shows 3pcs MAX98357 BGA pack at $2.59 ($0.86/pc) in stock without reserved fleet quantity. Reconfirm the actual variant, quantity and checkout total.

The ~19 × 18 mm purple MAX98357A module accepts 2.5–5.5 V supply, defaults to 9 dB gain and (L+R)/2 mono mix, and supports the compiled 32 kHz I2S feed. Direct-solder speaker leads flat to +/− pads instead of the tall screw terminal for head clearance.

- Source owner: [code/firmware/head/sense/sense_reference_codec.cc](../../code/firmware/head/sense/sense_reference_codec.cc)
- Verification source: [code/firmware/head/tests/test_sense.py](../../code/firmware/head/tests/test_sense.py)
- Source classification: `native_i2s_audio_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.aliexpress.com/item/1005008660121858.html)
- [Compatibility source 2](https://www.analog.com/media/en/technical-documentation/data-sheets/MAX98357A-MAX98357B.pdf)
- Sourcing: Minimum listing pack is 3 pieces ($2.59 total, $0.86/pc on AliExpress); confirm MAX98357A (+AKM BGA/WLP or +AKK QFN) and avoid MAX98357B.
- Required subcomponents (INCOMPLETE (HOLD)):
  - `amp_vin_shared_5v_rail`: Shared regulated 5 V rail feed (Pololu S13V30F5 #4082) (first-unit 1, fleet 5, binding `linked_existing_decision`, price unknown, HOLD)
  - `amp_vin_branch_leads_connector`: MAX98357A VIN branch >=22 AWG leads and keyed connector (first-unit 1, fleet 5, binding `linked_existing_role`, price unknown, HOLD)
  - `amp_vin_branch_protection`: MAX98357A VIN branch overcurrent protection (first-unit 1, fleet 5, binding `linked_existing_role`, price unknown, HOLD)
  - `amp_local_decoupling`: Local MAX98357A 0.1 uF + 10 uF 5 V bypass capacitors (first-unit 1, fleet 5, binding `linked_existing_role`, price unknown, HOLD)
- After delivery: Verify chip mark (+AKM/+AKK), measure SD pull-up resistor ('105' 1 MOhm vs '501' 500 Ohm), floating GAIN (9 dB), 0.1 uF + 10 uF local 5V decoupling, head cavity clearance, load, SPL and thermal/AEC response.

### robot:speaker

Challenge CS20-02P110-04-1X, rectangular 20 × 16 × 4.7 mm, 8 Ω, 2 W. DigiKey 2603-CS20-02P110-04-1X-ND (2030 4 Ω rejected for 3.2 W peak load and CAD pocket mismatch).

State: **INDEXED_QUOTE_RECONFIRM**. Vendor/SKU: Challenge Electronics / CS20-02P110-04-1X.

[Selected product](https://www.digikey.com/en/products/detail/challenge-electronics/CS20-02P110-04-1X/30407069)

Listed unit price $4.44 observed 2026-12-04: DigiKey 2603-CS20-02P110-04-1X-ND indexed live stock (~999 in stock at $4.44 qty 1 / $3.38 qty 10); reconfirm checkout shipping.. Reconfirm the actual variant, quantity and checkout total.

Exact rectangular 20 × 16 × 4.7 mm, 8 Ω speaker with a separate 2 W speaker power rating, locked to the head CAD pocket. MAX98357A typical output at VDD=5 V, 8 Ω + 68 μH, f=1 kHz, 12 dB gain: 1.4 W @ 1% THD+N (clean speech headroom) vs 1.8 W @ 10% THD+N (max-load thermal/power); proposed floating carrier GAIN is +9 dB nominal and unmeasured. Reject 2030 4 Ω speakers (up to 3.2 W peak load and incompatible 20 × 30 mm enclosure).

- Source owner: [docs/cad/remixes/speaker_rect_fit_gauge.scad](../../docs/cad/remixes/speaker_rect_fit_gauge.scad)
- Verification source: [code/tests/test_export_fit_kit.py](../../code/tests/test_export_fit_kit.py)
- Source classification: `speaker_fit_reference_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.digikey.com/en/products/detail/challenge-electronics/CS20-02P110-04-1X/30407069)
- [Compatibility source 2](https://www.challengeelectronics.com/speakers/pdf/CS20-02P110-04-1X.pdf)
- Sourcing: Reconfirm live DigiKey qty-1 price ($4.44 observed 2026-12-04, ~$3.38 at qty 10) and shipping/tax at checkout; confirm final enclosure baffle around rectangular frame.
- After delivery: Check printed rectangular pocket and lead exit, keep both speaker terminals differential, qualify clean speech headroom (<=1% THD+N, 1.4 W typ @ 8 Ω + 68 μH, 12 dB gain) separately from max-load thermal/power testing (up to 10% THD+N, 1.8 W typ) against the 2 W speaker rating, and measure fitted SPL, temperature and echo.

### robot:cap1188

ElectroPeak SEN-25-020 assembled eight-input CAP1188 touch controller.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: ElectroPeak / SEN-25-020.

[Selected product](https://electropeak.com/cap1188-capacitive-touch-module)

Listed unit price $6.95 observed 2026-11-30: Seller page lists in stock without a reserved quantity. Reconfirm the actual variant, quantity and checkout total.

The seller specifies 3–5 V supply and address selection on the named 8-input breakout. The WROOM uses 3.3 V I2C at 0x29 or 0x28 on accessory lane 0.

- Source owner: [code/firmware/body/lib/ExpansionTouch/ExpansionTouch.cpp](../../code/firmware/body/lib/ExpansionTouch/ExpansionTouch.cpp)
- Verification source: [code/firmware/body/tests/optional_i2c_io_tests.cpp](../../code/firmware/body/tests/optional_i2c_io_tests.cpp)
- Source classification: `touch_driver_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://electropeak.com/cap1188-capacitive-touch-module)
- [Compatibility source 2](https://www.microchip.com/en-us/product/CAP1188)
- Sourcing: Confirm the received PCB and strap match the eight-electrode I2C configuration.
- After delivery: Check the actual address, pull-ups, electrode baseline and crosstalk with the shell fitted.

### robot:touch_electrodes

Eight zones per pet, not more controllers

State: **SUBASSEMBLY_COMPONENTS_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [docs/cad/remixes/one_robot_adapter_kit.scad](../../docs/cad/remixes/one_robot_adapter_kit.scad)
- Verification source: [code/tests/test_assembly_harness.py](../../code/tests/test_assembly_harness.py)
- Source classification: `passive_bom_geometry_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Choose the eight electrode dimensions, foil or pad material, insulation and lead lengths for the printed shell.

### robot:apds9960

ElectroPeak SEN-24-027 APDS9960 for proximity and gesture.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: ElectroPeak / SEN-24-027.

[Selected product](https://electropeak.com/apds-9960-infrared-gesture-sensor-module)

Listed unit price $2.25 observed 2026-11-30: Seller page lists in stock without a reserved quantity. Reconfirm the actual variant, quantity and checkout total.

This listing identifies a 3.3 V APDS9960 carrier with SDA/SCL and optional LED supply pin. It matches the WROOM 0x39 client on accessory lane 1.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/accessory_math_tests.cpp](../../code/firmware/body/tests/accessory_math_tests.cpp)
- Source classification: `optional_gesture_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://electropeak.com/apds-9960-infrared-gesture-sensor-module)
- [Compatibility source 2](https://www.broadcom.com/products/optical-sensors/integrated-ambient-light-and-proximity-sensors/apds-9960)
- After delivery: Check the LED supply jumper and installed 3.3 V signals before testing near/gesture calibration and saturation recovery.

### robot:fsr

Two Interlink 34-00015 FSR402 short-tail pads, one for the belly and one for the jaw.

State: **INDEXED_QUOTE_RECONFIRM**. Vendor/SKU: Interlink Electronics / 34-00015.

[Selected product](https://www.digikey.com/en/products/detail/interlink-electronics/34-00015/5416350)

Listed unit price $9.35 observed 2026-11-30: Indexed DigiKey listing (1027-1018-ND) shows $9.35 for qty 1 (1,600+ in stock); direct fetch returned 403 so live stock and checkout price require reconfirmation.. Reconfirm the actual variant, quantity and checkout total.

Interlink identifies the exact MPN as FSR402 short tail with a 12.7 mm active circle. This is the documented FSR402 form factor for the existing jaw pocket and two ADS1115 resistance-divider inputs.

- Source owner: [code/laptop/src/desk_robot/grasp_feedback.py](../../code/laptop/src/desk_robot/grasp_feedback.py)
- Verification source: [code/tests/test_grasp_feedback.py](../../code/tests/test_grasp_feedback.py)
- Source classification: `closed_loop_host_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.digikey.com/en/products/detail/interlink-electronics/34-00015/5416350)
- [Compatibility source 2](https://www.interlinkelectronics.com/downloads/datasheets/fsr-400-series-datasheet.pdf#page=7)
- Sourcing: Direct DigiKey page fetch returned 403; reconfirm live single-unit price ($9.35 indexed on DigiKey 1027-1018-ND), stock, and mating two-pin termination/breakout at checkout.
- Required subcomponents (INCOMPLETE (HOLD)):
  - `fsr_divider_belly_ain0`: 3.3 V FSR resistance-divider assembly (belly AIN0) (first-unit 1, fleet 5, binding `separate_unresolved`, price unknown, HOLD, 3.3 V AIN0 single_ended_to_gnd, resistor UNQUALIFIED_HOLD)
  - `fsr_divider_jaw_ain1`: 3.3 V FSR resistance-divider assembly (jaw AIN1) (first-unit 1, fleet 5, binding `separate_unresolved`, price unknown, HOLD, 3.3 V AIN1 single_ended_to_gnd, resistor UNQUALIFIED_HOLD)
- After delivery: Verify both mounts and tail routing on the fitted parts, then record independent baseline and loaded calibration.

### robot:ads1115

ElectroPeak COM-05-045 ADS1115 four-channel breakout for the belly and jaw FSR inputs.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: ElectroPeak / COM-05-045.

[Selected product](https://electropeak.com/ads1115-16-bit-adc-4-channel-programmable-gain-amplifier-b00soy52cu)

Listed unit price $1.50 observed 2026-11-30: Seller page lists in stock without a reserved quantity. Reconfirm the actual variant, quantity and checkout total.

The seller identifies the ADS1115 I2C module and lists supply compatibility with 3.3 V. Use the TI ADDR-to-GND selection for 0x48 on accessory lane 2, with the dividers on AIN0 and AIN1.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/optional_i2c_io_tests.cpp](../../code/firmware/body/tests/optional_i2c_io_tests.cpp)
- Source classification: `adc_driver_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://electropeak.com/ads1115-16-bit-adc-4-channel-programmable-gain-amplifier-b00soy52cu)
- [Compatibility source 2](https://www.ti.com/product/ADS1115)
- After delivery: Inspect actual chip marking, ADDR and I2C pull-ups. Qualify calibration under load for each sensor.

### robot:rgb

One SparkFun BOB-13282 WS2812B single pixel for the Sense expression output.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: SparkFun / BOB-13282.

[Selected product](https://www.sparkfun.com/sparkfun-rgb-led-breakout-ws2812b.html)

Listed unit price $1.50 observed 2026-11-30: Manufacturer page lists in stock. Reconfirm the actual variant, quantity and checkout total.

The exact breakout exposes 5 V power and the one-wire data input used by the GPIO9 path. The separate AHCT buffer adapts the 3.3 V logic signal.

- Source owner: [code/firmware/head/sense/desk_robot_sense.cc](../../code/firmware/head/sense/desk_robot_sense.cc)
- Verification source: [code/firmware/head/tests/test_sense.py](../../code/firmware/head/tests/test_sense.py)
- Source classification: `opt_in_rgb_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.sparkfun.com/sparkfun-rgb-led-breakout-ws2812b.html)
- [Compatibility source 2](https://learn.sparkfun.com/tutorials/ws2812-breakout-hookup-guide/all)
- After delivery: Verify GPIO9/J3 isolation on the received Sense board and check the fitted diffuser, startup behavior and signal level.

### robot:logic_level

TI SN74AHCT1G125DBVR single buffer, DBV SOT-23-5. DigiKey cut tape 296-4708-1-ND.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: Texas Instruments / SN74AHCT1G125DBVR.

[Selected product](https://www.lcsc.com/product-detail/C7484.html)

Listed unit price $0.12 observed 2026-11-30: LCSC C7484 live catalog API reports 3,225 in stock (TI SN74AHCT1G125DBVR, MOQ 5 at $0.1133/ea rounded up to $0.12); bare IC only, carrier and shipping unverified.. Reconfirm the actual variant, quantity and checkout total.

TI specifies 4.5–5.5 V supply, TTL-compatible input and output enable for the identified buffer. Use the design’s 5 V RGB rail and the 3.3 V GPIO9 signal.

- Source owner: [code/firmware/head/sense/config.h](../../code/firmware/head/sense/config.h)
- Verification source: [code/tests/test_assembly_harness.py](../../code/tests/test_assembly_harness.py)
- Source classification: `physical_electronics_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.digikey.com/en/products/detail/texas-instruments/SN74AHCT1G125DBVR/376028)
- [Compatibility source 2](https://www.ti.com/product/SN74AHCT1G125/part-details/SN74AHCT1G125DBVR)
- [Compatibility source 3](https://www.lcsc.com/product-detail/C7484.html)
- Sourcing: LCSC C7484 requires MOQ 5 ($0.1133/ea = $0.57 minimum bare-IC line before shipping, rounded up to $0.12/unit in partial subtotal); DigiKey cut tape 296-4708-1-ND is an MOQ-1 alternative ($0.14 indexed).
- Sourcing: Select the SOT-23-5 adapter and record its decoupling and enable wiring in the harness BOM. Current quote must cover the finished buffer assembly.
- After delivery: Verify the assembled adapter pinout, decoupling and output-enable/startup behavior.

### robot:as5600

Three ElectroPeak SEN-23-011 AS5600 modules for nose, left wheel and right wheel.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: ElectroPeak / SEN-23-011.

[Selected product](https://electropeak.com/as5600-12bit-magnetic-encoder-induction-angle-measurement-sensor-module)

Listed unit price $1.08 observed 2026-11-30: Seller page lists in stock without a reserved quantity. Reconfirm the actual variant, quantity and checkout total.

The exact listing identifies a 23.3 × 22.8 mm I2C module with 3.3 V operation and one included magnet. The WROOM’s three 0x36 clients use separate accessory mux lanes 1, 6 and 7.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/accessory_math_tests.cpp](../../code/firmware/body/tests/accessory_math_tests.cpp)
- Source classification: `angle_driver_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://electropeak.com/as5600-12bit-magnetic-encoder-induction-angle-measurement-sensor-module)
- [Compatibility source 2](https://github.com/RobTillaart/AS5600)
- Sourcing: Model the published board footprint at each mount. Allocate the included magnets only after the seller confirms their geometry and diametric polarization.
- After delivery: Check board clearance, axle coupling, magnet field and gap, signed wheel travel and nose direction.

### robot:encoder_magnets

Three diametric magnets. First screen the magnets supplied with the chosen SEN-23-011 boards.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [docs/cad/remixes/one_robot_adapter_kit.scad](../../docs/cad/remixes/one_robot_adapter_kit.scad)
- Verification source: [code/tests/test_assembly_harness.py](../../code/tests/test_assembly_harness.py)
- Source classification: `passive_bom_geometry_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Confirm included magnet diameter, thickness and diametric polarization. Choose a separately priced replacement only if the included magnets do not fit.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.
- Kit-bundled magnet candidates (not verified stock): unknown=3, kit_covered=0, rejected=0, separate_sku_required=None.

### robot:ina226

Default INA226 0x40 firmware expects a 10 mOhm shunt; opt-in esp32_full_shunt_lab targets an EXACT 5 mOhm Kelvin shunt. Candidate resistor Vishay WSL25125L000FEA18, 0.005 ohm 1 percent 2 watt 2512, LCSC C844694 around $0.52 each before shipping versus DigiKey around $1.78 each. Exact resistor pinout and rating source https://www.lcsc.com/product-detail/C844694.html. This selects the low-cost RESISTOR VALUE and reference SKU, not an electrically qualified generic INA226 breakout or charger board. Check actual installed shunt, proper Kelvin layout, high current 2W copper dissipation, connector, source calibration and polarity before installing battery.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/optional_i2c_io_tests.cpp](../../code/firmware/body/tests/optional_i2c_io_tests.cpp)
- Source classification: `readonly_power_telemetry_source`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Find a documented INA226 board with a true 5 mΩ Kelvin shunt and rated current path, or finalize the carrier and external WSL25125L000FEA18 shunt as one assembly. The shunt SKU alone does not specify the board.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.

### robot:max17048

7Semi BO-10143 MAX17048 LiPoly/LiIon Fuel Gauge Mini Breakout; single standalone 0x36 fuel gauge with no second charger-integrated BQ27441/MAX17048 gauge.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: 7Semi / BO-10143.

[Selected product](https://7semi.com/max17048-lipoly-liion-fuel-gauge-mini-breakout/)

Listed unit price $4.70 observed 2026-11-30: Manufacturer page reports InStock, shipped in 24 hours from Mumbai Warehouse; quantity and checkout delivery unverified.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer manual specifies standalone MAX17048 at default I2C address 0x36, 2.5–4.5 V operating supply (3.3 V typical), Qwiic/header I2C pins, and dedicated Battery +ve / Battery -ve cell-sense terminals. Keeps the single gauge separate from the BQ24075 charger.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/optional_i2c_io_tests.cpp](../../code/firmware/body/tests/optional_i2c_io_tests.cpp)
- Source classification: `readonly_fuel_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://7semi.com/max17048-lipoly-liion-fuel-gauge-mini-breakout/)
- [Compatibility source 2](https://7semi.com/content/datasheets/MAX17048.pdf)
- [Compatibility source 3](https://7semi.com/content/datasheets/BO-10143.pdf)
- Sourcing: Obtain or verify full PCB schematic, onboard I2C pull-up resistance, and cell-sense wiring polarity against the final protected 1S pack before connecting battery power; confirm Mumbai-to-destination shipping at checkout.
- After delivery: Verify MAX17048 VERSION register (0x001x) at 0x36 on accessory lane 4, cell polarity before power-up, pull-up loading on the 3.3 V bus, and SoC/voltage correlation under load.

### robot:cap_power

Protected 1S pack with real 10k NTC to BQ24075 TS, Pololu #4082 fixed 5V and one MAX17048; separate components.

State: **SUBASSEMBLY_COMPONENTS_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/scripts/power_preflight.py](../../code/scripts/power_preflight.py)
- Verification source: [code/tests/test_power_preflight.py](../../code/tests/test_power_preflight.py)
- Source classification: `power_calculator_not_schematic`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Exact protected pack, compatible BQ24075 carrier, polarized connector, harness and protection remain unresolved; see linked decisions.

### robot:sensor_3v3

Pololu #2873 S9V11F3S5C3 for the dedicated 3.3 V expansion sensor rail.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: Pololu / 2873.

[Selected product](https://www.pololu.com/product/2873)

Listed unit price $5.95 observed 2026-11-30: Manufacturer lists backorders. Reconfirm the actual variant, quantity and checkout total.

Use the default 3.3 V output and the protected regulated 5 V input already allocated in the power design. Pololu publishes 3 V fixed cutoff and about 700 mA startup limit. Sustained output depends on input and thermal conditions.

- Source owner: [code/scripts/emit_wiring_manifest.py](../../code/scripts/emit_wiring_manifest.py)
- Verification source: [code/tests/test_i2c_electrical_preflight.py](../../code/tests/test_i2c_electrical_preflight.py)
- Source classification: `power_harness_signal_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.pololu.com/product/2873)
- [Compatibility source 2](https://www.pololu.com/product/2873/specs)
- After delivery: Verify default SEL, combined sensor startup, sustained current, ripple and temperature with the received board.

### robot:switch_power

One rated assembly kit; no high current DuPont wires. Must include: 1N5817 Schottky (head 5V backfeed block), 470uF >=10V servo bulk cap, MAX98357A 0.1uF + 10uF bypass caps, main power switch, fuse + holder, GPIO35 bumper pull-up resistor, per-profile actuator reset-bias pulldowns, and Kapton insulating backing for touch foil.

State: **SUBASSEMBLY_COMPONENTS_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/scripts/emit_wiring_manifest.py](../../code/scripts/emit_wiring_manifest.py)
- Verification source: [code/tests/test_xiao_power_integrity.py](../../code/tests/test_xiao_power_integrity.py)
- Source classification: `power_harness_signal_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Source missing passives kit: 470uF >=10V servo bulk cap, 0.1uF + 10uF MAX98357A decoupling, 1N5817 Schottky, main power switch, rated fuse/holder, 10k bumper pull-up (separate from actuator bias), per-profile actuator LOW pulldowns (unqualified 10k candidates), Kapton backing, and >=22AWG keyed power leads.
- Required subcomponents (INCOMPLETE (HOLD)):
  - `amp_vin_branch_leads_connector`: MAX98357A VIN branch >=22 AWG leads and keyed connector (from Pololu #4082 5 V rail) (first-unit 1, fleet 5, binding `separate_unresolved`, price unknown, HOLD)
  - `amp_vin_branch_protection`: MAX98357A VIN branch overcurrent protection (first-unit 1, fleet 5, binding `separate_unresolved`, price unknown, HOLD)
  - `amp_local_decoupling`: Local MAX98357A 0.1 uF + 10 uF 5 V bypass capacitors (first-unit 1, fleet 5, binding `separate_unresolved`, price unknown, HOLD)
- Active actuator reset-bias profile (`stepper`, GPIO23=`right_stepper_in4`, first-unit=10, fleet=50, carriers_verified=False): GPIO35 10 kOhm pull-up to 3.3 V is for the NC bumper safety loop only and MUST NOT substitute for actuator LOW pulldowns.

### robot:bumper

Two exact D2F-01L3 low-current SPDT simulated-roller switches. Wire COM and NC in the GPIO35 series loop.

State: **INDEXED_QUOTE_RECONFIRM**. Vendor/SKU: Aratas (formerly Omron Components) / D2F-01L3.

[Selected product](https://www.digikey.com/en/products/detail/omron-electronics-inc-emc-div/D2F-01L3/368448)

Listed unit price $2.35 observed 2026-11-30: Indexed DigiKey and Mouser listings show $2.35 for qty 1; direct fetch was blocked so live stock and checkout price require reconfirmation.. Reconfirm the actual variant, quantity and checkout total.

The exact PCB-terminal switch supplies the normally closed contact required by the existing bumper input. The lever and its dimensions must be used in the mount and cable design.

- Source owner: [code/firmware/body/src/main.cpp](../../code/firmware/body/src/main.cpp)
- Verification source: [code/firmware/body/tests/body_tests.cpp](../../code/firmware/body/tests/body_tests.cpp)
- Source classification: `local_nc_bumper_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.digikey.com/en/products/detail/omron-electronics-inc-emc-div/D2F-01L3/368448)
- [Compatibility source 2](https://components.omron.com/eu-en/system/files/2023-01/datasheet_pdf/B036-E1.pdf)
- Sourcing: Direct DigiKey/Mouser page fetch returned 403/JS-gated; reconfirm live single-unit price ($2.35 indexed on DigiKey and Mouser 653-D2F-01L3), stock, and shipping at checkout.
- After delivery: Verify terminal identity, intrusion travel, bounce and broken-loop stop on the fitted assembly.

### robot:reed

One owned; optional read-only MCP23017 GPIOB0 active-low reed input on mux 0x71 lane 5. WROOM GPIO36 is reserved exclusively for left terminal IR receiver.

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/optional_i2c_io_tests.cpp](../../code/firmware/body/tests/optional_i2c_io_tests.cpp)
- Source classification: `optional_gpio_read_source`. These are source references; this generator does not run tests or qualify the received part.

### robot:pir

One owned; optional read-only MCP23017 GPIOB1 active-high PIR input on mux 0x71 lane 5, level verified <=3.3V. Gated on explicit esp32_full_interaction_lab (-DDESK_ROBOT_ENABLE_PIR=1). WROOM GPIO39 is reserved exclusively for right terminal IR receiver.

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

7Semi ES-13522 SHT41 Digital Humidity and Temperature Sensor Tiny Breakout I2C Qwiic (14.35 × 6.12 mm, fixed 0x44) for opt-in local temperature and humidity changes. Deliberate breath interaction remains an unqualified expansion.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: 7Semi / ES-13522.

[Selected product](https://7semi.com/7semi-sht41-temperature-humidity-sensor-tiny-breakout-i2c-qwiic/)

Listed unit price $3.20 observed 2026-11-30: Manufacturer page reports InStock, shipped in 24 hours from Mumbai Warehouse; quantity and checkout delivery unverified.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer manual specifies Sensirion SHT41, 1.08–3.6 V supply (3.3 V typical), fixed I2C address 0x44, 14.35 × 6.12 mm footprint. Although labeled Qwiic, 7Semi's ES-13522 listing specifies a 1.27 mm connector pitch; SparkFun specifies 1 mm for Qwiic. Direct mating to BOB-16784 on accessory lane 3 is unverified.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/accessory_math_tests.cpp](../../code/firmware/body/tests/accessory_math_tests.cpp)
- Source classification: `environment_driver_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://7semi.com/7semi-sht41-temperature-humidity-sensor-tiny-breakout-i2c-qwiic/)
- [Compatibility source 2](https://7semi.com/content/datasheets/7Semi%20_ES-13522_SHT41_BREAKOUT_1.0.pdf)
- [Compatibility source 3](https://7semi.com/content/datasheets/Datasheet_SHT4x.pdf)
- [Compatibility source 4](https://learn.sparkfun.com/tutorials/i2c/qwiic-connect-system)
- [Compatibility source 5](https://www.sparkfun.com/sparkfun-qwiic-mux-breakout-8-channel-tca9548a.html)
- Sourcing: Confirm the exact breakout revision, connector pitch, keying, and pin order before selecting a mating lead; confirm mounting that protects the ambient probe from condensation and Mumbai-to-destination shipping in the checkout quote.
- After delivery: Verify received SHT41 chip identity, onboard I2C pull-ups on accessory lane 3, 0x44 CRC reads, and local temperature and humidity readings after mounting.

### robot:pn532

Seeed Grove NFC PN532 113020006, set the carrier to I2C mode for accessory lane 5.

State: **INDEXED_QUOTE_RECONFIRM**. Vendor/SKU: Seeed Studio / 113020006.

[Selected product](https://www.seeedstudio.com/Grove-NFC.html)

Listed unit price $17.50 observed 2026-11-30: Manufacturer listing shows in stock. Reconfirm the actual variant, quantity and checkout total.

Seeed documents 3.3 V operation, selectable I2C and PN532 address 0x24. Its published Arduino example uses the same Seeed I2C protocol family as the WROOM driver. The carrier ships with UART as the documented default.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/pn532_frames_tests.cpp](../../code/firmware/body/tests/pn532_frames_tests.cpp)
- Source classification: `read_only_nfc_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.seeedstudio.com/Grove-NFC.html)
- [Compatibility source 2](https://wiki.seeedstudio.com/Grove_NFC/)
- [Compatibility source 3](https://wiki.seeedstudio.com/I2C_And_I2C_Address_of_Seeed_Product/)
- Sourcing: Account for the exact Grove-to-body lead in the harness.
- After delivery: Set I2C mode for the delivered revision and verify startup, tag polling, antenna fit and coexistence with MCP dock sampling.

### robot:mcp23017

DFRobot DFR0626 MCP23017 expander at 0x20 on accessory lane 5.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: DFRobot / DFR0626.

[Selected product](https://www.dfrobot.com/product-2002.html)

Listed unit price $5.90 observed 2026-11-30: Manufacturer lists a single-unit purchase price. Reconfirm the actual variant, quantity and checkout total.

The named module supports 3.3 V operation, GPIOA and GPIOB access, and hardware address settings 0x20–0x27. It matches the firmware’s 0x20 expander bus.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/haptic_mcp_bus_tests.cpp](../../code/firmware/body/tests/haptic_mcp_bus_tests.cpp)
- Source classification: `dock_gpio_haptic_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.dfrobot.com/product-2002.html)
- [Compatibility source 2](https://wiki.dfrobot.com/dfr0626)
- Sourcing: Account for mounting and cable exit on this carrier in the harness.
- After delivery: Verify received address switch positions, connector pin order and normally closed input behavior for both dock seat switches and charger status.

### robot:haptic_motor

One photographed; buy further units after count

State: **REPORTED_STOCK_INSPECTION_PENDING**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/firmware/body/tests/haptic_pulse_tests.cpp](../../code/firmware/body/tests/haptic_pulse_tests.cpp)
- Source classification: `opt_in_haptic_source`. These are source references; this generator does not run tests or qualify the received part.

### robot:haptic_driver

MCP23017 GPB2 triggers a generic 3.3V CD74HC123 hardware one-shot into an AO3400 low-side MOSFET stage (requires exact RC/bias passives: 180kOhm timing R, 1uF timing C, 100nF VCC decoupling, 10kOhm GPB2 pulldown, 100kOhm gate pulldown, gate series R, 1N4148 flyback diode). See docs/hardware/haptic-one-shot-wiring.md.

State: **SUBASSEMBLY_COMPONENTS_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [docs/hardware/haptic-one-shot-wiring.md](../../docs/hardware/haptic-one-shot-wiring.md)
- Verification source: [code/tests/test_haptic_wiring_contract.py](../../code/tests/test_haptic_wiring_contract.py)
- Source classification: `external_hardware_timing_unverified`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Source CD74HC123 (HC not HCT), AO3400, 1N4148 flyback, and exact one-shot passives (180kOhm, 1uF, 100nF, 10kOhm, 100kOhm, 100-330 Ohm gate R) plus rated 3V motor feed.

### robot:dock_ir_receivers

Two Vishay TSOP38438 through-hole 38 kHz receivers for the left and right dock channels.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: Vishay / TSOP38438.

[Selected product](https://www.lcsc.com/product-detail/C145271.html)

Listed unit price $0.90 observed 2026-11-30: LCSC C145271 live catalog API reports 3,470 in stock (Vishay TSOP38438, MOQ 1 at $0.8965/ea rounded up to $0.90); checkout shipping unverified.. Reconfirm the actual variant, quantity and checkout total.

The receiver supports 3.3 V supply and demodulated active-low output for GPIO36/39. Use the manufacturer’s pin numbering and separate directional baffles.

- Source owner: [code/firmware/body/lib/TerminalIr/TerminalIr.cpp](../../code/firmware/body/lib/TerminalIr/TerminalIr.cpp)
- Verification source: [code/firmware/body/tests/terminal_ir_tests.cpp](../../code/firmware/body/tests/terminal_ir_tests.cpp)
- Source classification: `read_only_dual_nec_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.digikey.com/en/products/detail/vishay-semiconductor-opto-division/TSOP38438/4073478)
- [Compatibility source 2](https://www.vishay.com/docs/82491/tsop382.pdf)
- [Compatibility source 3](https://www.lcsc.com/product-detail/C145271.html)
- Sourcing: LCSC C145271 lists $0.8965/unit (rounded up to $0.90 in partial subtotal), MOQ 1; confirm final shipping/tax or alternative single-vendor consolidation (e.g., Pololu #2471) at checkout.
- After delivery: Verify the fitted baffle geometry, burst recognition, ambient light rejection and loss of either cue.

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

[Selected product](https://www.lcsc.com/product-detail/C55528.html)

Manufacturer specifies a 940nm leaded 5mm emitter; device limits do not select the complete resistor/transistor carrier.

- Source owner: [code/firmware/dock/src/main.cpp](../../code/firmware/dock/src/main.cpp)
- Verification source: [code/tests/test_dock_beacon_reference.py](../../code/tests/test_dock_beacon_reference.py)
- Source classification: `dock_beacon_firmware_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.vishay.com/en/product/81010/)
- [Compatibility source 2](https://www.lcsc.com/product-detail/C55528.html)
- Sourcing: LCSC C55528 historically required MOQ 5 ($0.1778/ea = $0.89 minimum line before shipping); confirm the seller minimum, order increment and line price before counting this piece-priced listing.
- Sourcing: Finalize current-limiting, gate resistor, pulldown and carrier/connector BOM.
- Sourcing: Current seller price, availability and delivered quote required.
- After delivery: Measure optical coverage, sunlight immunity, LED current, duty, temperature and baffle alignment.

### robot:dock_contacts

Non-magnetic recessed keyed spring contacts preferred (charger INPUT only, never bare cell), paired with two independent NC seat switches and hardware default-OFF dock interlock. Magnetic pogo sets require shrouding against ferrous desk debris AND measured breakaway pull force strictly below 28BYJ-48 stepper undock traction.

State: **SUBASSEMBLY_COMPONENTS_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
- Verification source: [code/tests/test_dock_charge_pins.py](../../code/tests/test_dock_charge_pins.py)
- Source classification: `readonly_contact_detection_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Choose recessed unpowered contacts (non-magnetic spring contacts preferred; if magnetic pogo, require recessed shroud, independent hardware default-OFF interlock, and measured breakaway force below 28BYJ-48 stepper traction), two NC seat switches, and current-limited input harness.

### robot:dock_fixture

Physical autonomous docking unqualified; separately mounted dock per pet

State: **SUBASSEMBLY_COMPONENTS_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [docs/cad/remixes/dock/dock_passive_fit.scad](../../docs/cad/remixes/dock/dock_passive_fit.scad)
- Verification source: [code/tests/test_export_fit_kit.py](../../code/tests/test_export_fit_kit.py)
- Source classification: `passive_dock_adapter_only`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Finish the dock geometry, optical baffles, contact carrier, supply lead and retention hardware BOM.

### robot:assembly

Parent assembly includes reported filament, printed chassis/head/gripper, two physical wheel-encoder brackets or qualified integrated mounts, magnet fixtures, optic and camera alignment, each pet's dock fit fixtures, fasteners/inserts/insulated cables and proper rated power connectors. These passive parts are owned here and MUST NOT be charged again as linked encoder purchases. Exact printed mass, actual mount, revision, pack fit and delivered consumables remain unresolved.

State: **SUBASSEMBLY_COMPONENTS_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [docs/cad/remixes/fusion_assembly_scaffold.py](../../docs/cad/remixes/fusion_assembly_scaffold.py)
- Verification source: [code/tests/test_fusion_scaffold.py](../../code/tests/test_fusion_scaffold.py)
- Source classification: `cad_scaffold_not_assembly`. These are source references; this generator does not run tests or qualify the received part.
- Sourcing: Name the printable revisions, mounting screws and inserts, encoder brackets, connectors and consumable quantities.
- Active actuator reset-bias profile (`stepper`, GPIO23=`right_stepper_in4`, first-unit=10, fleet=50, carriers_verified=False): GPIO35 10 kOhm pull-up to 3.3 V is for the NC bumper safety loop only and MUST NOT substitute for actuator LOW pulldowns.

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
- After delivery: SCD40 ASC policy (#530): room-pod stationary carrier ASC mode must be read back on startup/recovery/restart without routine EEPROM writes; CO2 readings remain unverified until firmware readback and physical fresh-air exposure check pass.

### station:bme688

Selected Waveshare BME688 Environmental Sensor SKU24244; explicitly select BME688 rather than cheaper BME680.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: Waveshare / 24244.

[Selected product](https://www.waveshare.com/bme68x-environmental-sensor.htm?sku=24244)

Listed unit price $21.99 observed 2026-11-30: Direct live manufacturer listing (SKU 24244, BME688 Environmental Sensor) reports InStock with Add to Cart; checkout quantity and delivery unverified.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer listing specifies 3.3V/5V power, onboard logic translation and default I2C. Account for gas heater peaks.

- Source owner: [code/firmware/room_station/src/main.cpp](../../code/firmware/room_station/src/main.cpp)
- Verification source: [code/tests/test_room_station.py](../../code/tests/test_room_station.py)
- Source classification: `station_read_only_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.waveshare.com/bme68x-environmental-sensor.htm?sku=24244)
- Sourcing: Explicitly select the BME688 SKU 24244 option (not BME680) and confirm destination shipping and checkout quantity.
- After delivery: Confirm SKU/PCB, address/pullups and heater peaks; calibrate ambient offsets, report VOC resistance without claiming calibrated gas identification.

### station:ld2410c

Selected genuine Hi-Link HLK-LD2410C, not LD2410B or an unidentified clone.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: Hi-Link / HLK-LD2410C.

[Selected product](https://www.hlktech.net/index.php?id=1095)

Listed unit price $2.46 observed 2026-11-30: Direct live Hi-Link manufacturer store page displays $2.46 with Add to cart / Buy now; exact stock count and US checkout delivery unverified.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer manual specifies 5V supply with capacity above 200mA, 3.3V IO and default UART 256000 8N1; do not power from Feather 3.3V.

- Source owner: [code/firmware/room_station/src/main.cpp](../../code/firmware/room_station/src/main.cpp)
- Verification source: [code/tests/test_room_station.py](../../code/tests/test_room_station.py)
- Source classification: `station_read_only_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.hlktech.net/index.php?id=1095)
- [Compatibility source 2](https://r0.hlktech.com/download/HLK-LD2410C-24G/1/HLK%20LD2410C%E7%94%9F%E5%91%BD%E5%AD%98%E5%9C%A8%E6%84%9F%E5%BA%94%E6%A8%A1%E7%BB%84%E8%AF%B4%E6%98%8E%E4%B9%A6%20V1.09.pdf)
- Sourcing: Confirm bare-module vs pin-header variant, shipping, and delivery lead time at Hi-Link checkout.
- After delivery: Inspect genuine module, verify 5V peaks, 3.3V UART, pod transport and presence zones/delays after placement.

### station:soil_probe

DFRobot Gravity capacitive soil probe SEN0193 ($5.90 ref) deferred per D351 hold for Wave 1; retain role visibility and firmware A0 ADC support (ROOM_SOIL_FITTED=1) without first-robot checkout.

State: **DEFERRED_OPTIONAL**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/room_station/src/soil_sample.h](../../code/firmware/room_station/src/soil_sample.h)
- Verification source: [code/tests/test_room_station_full_profile.py](../../code/tests/test_room_station_full_profile.py)
- Source classification: `full_profile_soil_source`. These are source references; this generator does not run tests or qualify the received part.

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

Selected Seeed Studio XIAO nRF52840 (XIAO BLE, SKU 102010448) for shared room station (stock audit 2026-12-04 confirmed Feather nRF52840 is NOT owned). MUST pair with an external >=500 mA 3.3 V regulator off USB 5 V for SCD40/BME688 (onboard SGM2040-3.3 is 250 mA max) and a >200 mA 5 V VBUS branch for LD2410C.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: Seeed Studio / 102010448.

[Selected product](https://www.seeedstudio.com/Seeed-XIAO-BLE-nRF52840-p-5201.html)

Listed unit price $10.99 observed 2026-12-04: Seeed Studio official store lists $10.99 qty 1 ($9.99 at 10+); checkout quantity and shipping unverified.. Reconfirm the actual variant, quantity and checkout total.

3.3 V nRF52840 USB CDC controller with Wire (D4/D5), Serial1 (D6/D7), and A0 (D0). Onboard 3.3 V LDO (SGM2040-3.3) is 250 mA max (<100 mA recommended external load) and CANNOT power SCD40 (205 mA peak); supply 3.3 V I2C sensors from an external >=500 mA 3.3 V regulator off USB 5 V and LD2410C from a separate >200 mA 5 V VBUS branch.

- Source owner: [code/firmware/room_station/src/main.cpp](../../code/firmware/room_station/src/main.cpp)
- Verification source: [code/tests/test_room_station.py](../../code/tests/test_room_station.py)
- Source classification: `station_usb_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.seeedstudio.com/Seeed-XIAO-BLE-nRF52840-p-5201.html)
- [Compatibility source 2](https://wiki.seeedstudio.com/XIAO_BLE/)
- Sourcing: Include an external >=500 mA 3.3 V regulator (e.g., AMS1117-3.3/buck off USB 5 V) and USB-C data cable in the room station assembly BOM; confirm shipping at checkout.
- Required subcomponents (INCOMPLETE (HOLD)):
  - `room_ext_3v3_regulator`: External >=500 mA 3.3 V regulator off USB 5 V (for SCD40/BME688) (first-unit 1, fleet 1, binding `separate_unresolved`, price unknown, HOLD)
  - `room_power_branch_parts`: Room station power branch decoupling, terminals and >200 mA 5 V VBUS wiring for LD2410C (first-unit 1, fleet 1, binding `separate_unresolved`, price unknown, HOLD)
  - `room_usb_c_data_cable`: Data-capable USB-C cable (not charge-only) (first-unit 1, fleet 1, binding `separate_unresolved`, price unknown, HOLD)
  - `room_ventilated_enclosure`: Ventilated stationary USB enclosure (first-unit 1, fleet 1, binding `separate_unresolved`, price unknown, HOLD)
- After delivery: Verify XIAO nRF52840 pinout (D4/D5 I2C, D6/D7 Serial1, A0), external 3.3 V regulator rail during SCD40 205 mA peaks, 5 V LD2410C branch, resets, and USB CDC continuity.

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

BQ24075 power-path selected at IC level (50 mOhm / 4.5 A BAT-to-OUT, real Semitec 103AT-2 B25/85=3435K 10k NTC to TS, no second fuel gauge); MCP73871 is REJECTED (200 mOhm / ~1.0-1.8 A BAT-to-OUT fails depleted-cell load, generic boards tie fixed 10k THERM). Exact compact carrier unresolved.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

TI BQ24075 supports 1S Li-ion power path (50 mOhm, up to 4.5 A BAT-to-OUT) and Semitec 103AT-2 (10k @ 25C, B25/85=3435K) external NTC on TS. Microchip MCP73871 is electrically unsuitable (200 mOhm BAT-to-OUT pass FET, ~1.0-1.8 A limit browns out undocked). Carrier must expose usable TS, CHG, PGOOD; fixed TS resistor is not a pack thermistor.

- Source owner: [code/scripts/power_preflight.py](../../code/scripts/power_preflight.py)
- Verification source: [code/tests/test_power_preflight.py](../../code/tests/test_power_preflight.py)
- Source classification: `charger_paper_screen_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.ti.com/lit/ds/symlink/bq24075.pdf)
- Sourcing: No compact off-the-shelf non-Adafruit BQ24075 carrier with verified schematic, real TS wiring, and compatible current/thermal behavior established (use TI BQ24075EVM-656 for bench or JLCPCB open-source compact BQ24075 breakout).
- Sourcing: REJECTED: Microchip MCP73871 (fails 4.5 A BAT-to-OUT / depleted-cell draw; generic modules lack real pack-NTC TS) and SparkFun PRT-13777 (duplicates MAX17048 with BQ27441).
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.
- After delivery: Verify pack 103AT-2 NTC-to-TS continuity, hot/cold open/short inhibition, CHG/PGOOD, input limiting and load-sharing faults.

### boost_5v_candidate

Selected Pololu S13V30F5 #4082 fixed 5V buck-boost, one for the first robot (XL63070/TPS63070 clones REJECTED for depleted 3.0V->5.0V droop and loaded startup hiccup).

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: Pololu / 4082.

[Selected product](https://www.pololu.com/product/4082)

Listed unit price $17.95 observed 2026-11-30: Rationed (Active and Preferred); backorders allowed. Immediate quantity not guaranteed.. Reconfirm the actual variant, quantity and checkout total.

Published input 2.8-22V spans BQ24075 OUT (3.0V depleted cell to 5.6V docked). Do NOT substitute TPS63070/XL63070 clones (3.6A switch limit derates to ~0.5-1.0A at 3.0V->5.0V and hiccups on loaded startup). Continuous output still depends on VIN, temperature and load.

- Source owner: [code/scripts/power_preflight.py](../../code/scripts/power_preflight.py)
- Verification source: [code/tests/test_power_preflight.py](../../code/tests/test_power_preflight.py)
- Source classification: `boost_paper_screen_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.pololu.com/product/4082)
- Sourcing: Confirm ship date/available quantity; backorders allowed does not mean in stock.
- After delivery: Measure depleted-cell input current, BQ24075 BAT/OUT drop, boost transients and temperature with steppers, servos, audio and sensors.

### protected_ntc_pack

Protected 1S flat pouch pack (<=86 x 35 x 14 mm CAD envelope, >=5 A continuous PCM, >=22 AWG rated connector) with real Semitec 103AT-2 NTC (10 kOhm @ 25 C, B25/85 = 3435 K per TI BQ24075 SLUS810N 9.3.6). Cylindrical 18650 (dia 18.2 mm, ~21-22 mm w/ holder) does NOT fit the 14 mm tray without deepening tray to >=22 mm + >=5 A PCM + Kapton-strapped 103AT-2 NTC.

State: **EXACT_CARRIER_REQUIRED**. Vendor/SKU: unselected / unselected.

- Source owner: [code/scripts/screen_vendor_battery_harness.py](../../code/scripts/screen_vendor_battery_harness.py)
- Verification source: [code/tests/test_vendor_battery_harness.py](../../code/tests/test_vendor_battery_harness.py)
- Source classification: `pack_paper_screen_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.batteryspace.com/custom-polymer-li-ion-battery-3-7v-2000mah-7-4-wh-4a-rate-with-10k-thermistor.aspx)
- [Compatibility source 2](https://www.ti.com/lit/ds/symlink/bq24075.pdf)
- Sourcing: Existing manufacturer variants do not establish assembled envelope, continuous plus transient current (>=5 A PCM), connector ampacity, Semitec 103AT-2 (10 kOhm @ 25 C, B25/85 = 3435 K) NTC characteristic and polarity together.
- Sourcing: Cylindrical 18650 cells (18.2 mm OD) fail the nominal provisional 86 x 35 x 14 mm fit-coupon parameters (not a final cavity); either source a <=14 mm protected 3-wire pouch (103AT-2 3435 K) or deliberately redesign the CAD tray to >=22 mm depth with >=5 A 1S PCM and Kapton-taped 103AT-2 NTC.
- Sourcing: Compare the complete protected pack, connector and bend relief with the nominal provisional 86 × 35 × 14 mm fit-coupon parameters (not a final cavity). The 86 mm LPHD7430085 already uses the full provisional length before lead exit and clearance.
- Sourcing: Exact purchasable vendor/SKU/carrier and its current quote required.
- After delivery: Inspect actual dimensions, protection, lead/connector identity and Semitec 103AT-2 (B25/85 = 3435 K) NTC resistance vs temperature; qualify current, thermal limits and clearance.

### dock_5v_adapter

Selected MEAN WELL GST18A05-P1J; grounded C13 mains lead and matching center-positive DC harness also required.

State: **SOURCE_REVIEWED_CONFIRM_CHECKOUT**. Vendor/SKU: MEAN WELL / GST18A05-P1J.

[Selected product](https://www.trcelectronics.com/products/mean-well-gst18a05-p1j)

Listed unit price $18.07 observed 2026-11-30: Authorized US distributor TRC Electronics live listing reports 52 in stock, ready to ship; checkout reservation and shipping unverified.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer identifies 5V variant as 3A/15W and Class I C14 input. Source the appropriate grounded mains lead; this is dock supply, not direct battery wiring.

- Source owner: [code/scripts/power_preflight.py](../../code/scripts/power_preflight.py)
- Verification source: [code/tests/test_power_preflight.py](../../code/tests/test_power_preflight.py)
- Source classification: `dock_adapter_paper_screen_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.meanwell.com/Upload/PDF/GST18A/GST18A-SPEC.PDF)
- [Compatibility source 2](https://www.trcelectronics.com/products/mean-well-gst18a05-p1j)
- Sourcing: Add a US-compatible grounded NEMA 5-15P to IEC320-C13 mains cord (e.g., TRC-C13-03-3-NA) and matching center-positive DC jack/harness; shipping and tax require checkout quote.
- Required subcomponents (INCOMPLETE (HOLD)):
  - `dock_c13_mains_cord`: Grounded NEMA 5-15P to IEC320-C13 mains cord (per powered dock) (first-unit 1, fleet 5, binding `separate_unresolved`, price unknown, HOLD)
  - `dock_p1j_dc_harness`: P1J-compatible center-positive rated DC inlet/harness (>=3 A, per powered dock) (first-unit 1, fleet 5, binding `separate_unresolved`, price unknown, HOLD)
- After delivery: Verify received polarity/marking, dock input protection and loaded voltage/current before energizing contacts.

### dock_ir_transistor_channels

Two Alpha & Omega AO3400A SOT-23 low-side channels paired with two TSAL6200 emitters; complete passive/carrier BOM required.

State: **CURRENT_QUOTE_REQUIRED**. Vendor/SKU: Alpha & Omega Semiconductor / AO3400A.

[Selected product](https://www.lcsc.com/product-detail/C20917.html)

Manufacturer specifies RDS(on) at VGS 2.5V and 4.5V; 5V Nano output is within gate ratings. Package pinout and current-limiting design still need final carrier.

- Source owner: [code/firmware/dock/src/main.cpp](../../code/firmware/dock/src/main.cpp)
- Verification source: [code/tests/test_dock_beacon_reference.py](../../code/tests/test_dock_beacon_reference.py)
- Source classification: `dock_driver_source_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.aosmd.com/products/mosfets/low-voltage-mosfets-12v-30v/ao3400a)
- [Compatibility source 2](https://www.lcsc.com/product-detail/C20917.html)
- Sourcing: LCSC C20917 historically required MOQ 5 ($0.0786/ea = $0.39 minimum line before shipping); confirm the seller minimum, order increment and line price before counting this piece-priced listing.
- Sourcing: Exact carrier or assembly BOM, current/gate resistors, pulldowns and delivered quote for two complete channels required.
- Sourcing: Current seller price, availability and delivered quote required.
- After delivery: Verify MOSFET pinout, fail-low gate bias, LED current and thermal behavior at actual 38kHz duty.

### shared_room_controller

Selected Seeed Studio XIAO nRF52840 (XIAO BLE, SKU 102010448) for shared room station (stock audit 2026-12-04 confirmed Feather nRF52840 is NOT owned). MUST pair with an external >=500 mA 3.3 V regulator off USB 5 V for SCD40/BME688 (onboard SGM2040-3.3 is 250 mA max) and a >200 mA 5 V VBUS branch for LD2410C.

State: **INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE**. Vendor/SKU: Seeed Studio / 102010448.

[Selected product](https://www.seeedstudio.com/Seeed-XIAO-BLE-nRF52840-p-5201.html)

Listed unit price $10.99 observed 2026-12-04: Seeed Studio official store lists $10.99 qty 1 ($9.99 at 10+); checkout quantity and shipping unverified.. Reconfirm the actual variant, quantity and checkout total.

3.3 V nRF52840 USB CDC controller with Wire (D4/D5), Serial1 (D6/D7), and A0 (D0). Onboard 3.3 V LDO (SGM2040-3.3) is 250 mA max (<100 mA recommended external load) and CANNOT power SCD40 (205 mA peak); supply 3.3 V I2C sensors from an external >=500 mA 3.3 V regulator off USB 5 V and LD2410C from a separate >200 mA 5 V VBUS branch.

- Source owner: [code/firmware/room_station/platformio.ini](../../code/firmware/room_station/platformio.ini)
- Verification source: [code/tests/test_room_station_full_profile.py](../../code/tests/test_room_station_full_profile.py)
- Source classification: `shared_xiao_firmware_only`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.seeedstudio.com/Seeed-XIAO-BLE-nRF52840-p-5201.html)
- [Compatibility source 2](https://wiki.seeedstudio.com/XIAO_BLE/)
- Sourcing: Include an external >=500 mA 3.3 V regulator (e.g., AMS1117-3.3/buck off USB 5 V) and USB-C data cable in the room station assembly BOM; confirm shipping at checkout.
- Required subcomponents (INCOMPLETE (HOLD)):
  - `room_ext_3v3_regulator`: External >=500 mA 3.3 V regulator off USB 5 V (for SCD40/BME688) (first-unit 1, fleet 1, binding `separate_unresolved`, price unknown, HOLD)
  - `room_power_branch_parts`: Room station power branch decoupling, terminals and >200 mA 5 V VBUS wiring for LD2410C (first-unit 1, fleet 1, binding `separate_unresolved`, price unknown, HOLD)
  - `room_usb_c_data_cable`: Data-capable USB-C cable (not charge-only) (first-unit 1, fleet 1, binding `separate_unresolved`, price unknown, HOLD)
  - `room_ventilated_enclosure`: Ventilated stationary USB enclosure (first-unit 1, fleet 1, binding `separate_unresolved`, price unknown, HOLD)
- After delivery: Verify XIAO nRF52840 pinout (D4/D5 I2C, D6/D7 Serial1, A0), external 3.3 V regulator rail during SCD40 205 mA peaks, 5 V LD2410C branch, resets, and USB CDC continuity.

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
- After delivery: SCD40 ASC policy (#530): room-pod stationary carrier ASC mode must be read back on startup/recovery/restart without routine EEPROM writes; CO2 readings remain unverified until firmware readback and physical fresh-air exposure check pass.

### room_bme688

Selected Waveshare BME688 Environmental Sensor SKU24244; explicitly select BME688 rather than cheaper BME680.

State: **INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE**. Vendor/SKU: Waveshare / 24244.

[Selected product](https://www.waveshare.com/bme68x-environmental-sensor.htm?sku=24244)

Listed unit price $21.99 observed 2026-11-30: Direct live manufacturer listing (SKU 24244, BME688 Environmental Sensor) reports InStock with Add to Cart; checkout quantity and delivery unverified.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer listing specifies 3.3V/5V power, onboard logic translation and default I2C. Account for gas heater peaks.

- Source owner: [code/firmware/room_station/src/main.cpp](../../code/firmware/room_station/src/main.cpp)
- Verification source: [code/tests/test_room_station.py](../../code/tests/test_room_station.py)
- Source classification: `station_read_only_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.waveshare.com/bme68x-environmental-sensor.htm?sku=24244)
- Sourcing: Explicitly select the BME688 SKU 24244 option (not BME680) and confirm destination shipping and checkout quantity.
- After delivery: Confirm SKU/PCB, address/pullups and heater peaks; calibrate ambient offsets, report VOC resistance without claiming calibrated gas identification.

### room_ld2410c

Selected genuine Hi-Link HLK-LD2410C, not LD2410B or an unidentified clone.

State: **INCLUDED_IN_PARENT_NO_EXTRA_PURCHASE**. Vendor/SKU: Hi-Link / HLK-LD2410C.

[Selected product](https://www.hlktech.net/index.php?id=1095)

Listed unit price $2.46 observed 2026-11-30: Direct live Hi-Link manufacturer store page displays $2.46 with Add to cart / Buy now; exact stock count and US checkout delivery unverified.. Reconfirm the actual variant, quantity and checkout total.

Manufacturer manual specifies 5V supply with capacity above 200mA, 3.3V IO and default UART 256000 8N1; do not power from Feather 3.3V.

- Source owner: [code/firmware/room_station/src/main.cpp](../../code/firmware/room_station/src/main.cpp)
- Verification source: [code/tests/test_room_station.py](../../code/tests/test_room_station.py)
- Source classification: `station_read_only_source`. These are source references; this generator does not run tests or qualify the received part.
- [Compatibility source 1](https://www.hlktech.net/index.php?id=1095)
- [Compatibility source 2](https://r0.hlktech.com/download/HLK-LD2410C-24G/1/HLK%20LD2410C%E7%94%9F%E5%91%BD%E5%AD%98%E5%9C%A8%E6%84%9F%E5%BA%94%E6%A8%A1%E7%BB%84%E8%AF%B4%E6%98%8E%E4%B9%A6%20V1.09.pdf)
- Sourcing: Confirm bare-module vs pin-header variant, shipping, and delivery lead time at Hi-Link checkout.
- After delivery: Inspect genuine module, verify 5V peaks, 3.3V UART, pod transport and presence zones/delays after placement.

### room_amg8833

New purchase deferred by user; retain role visibility without first-robot checkout.

State: **DEFERRED_OPTIONAL**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/room_station/src/thermal_pixels.h](../../code/firmware/room_station/src/thermal_pixels.h)
- Verification source: [code/firmware/room_station/tests/thermal_pixels_tests.cpp](../../code/firmware/room_station/tests/thermal_pixels_tests.cpp)
- Source classification: `station_thermal_source`. These are source references; this generator does not run tests or qualify the received part.

### room_soil_probe

DFRobot Gravity capacitive soil probe SEN0193 ($5.90 ref) deferred per D351 hold for Wave 1; retain role visibility and firmware A0 ADC support (ROOM_SOIL_FITTED=1) without first-robot checkout.

State: **DEFERRED_OPTIONAL**. Vendor/SKU: unselected / unselected.

- Source owner: [code/firmware/room_station/src/soil_sample.h](../../code/firmware/room_station/src/soil_sample.h)
- Verification source: [code/tests/test_soil_calibration.py](../../code/tests/test_soil_calibration.py)
- Source classification: `station_soil_source`. These are source references; this generator does not run tests or qualify the received part.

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
