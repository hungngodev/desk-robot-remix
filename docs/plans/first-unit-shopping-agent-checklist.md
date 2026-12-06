# Desk Robot Remix first-unit shopping and implementation checklist

## Assignment

Produce one complete order list for **one robot, its dock, and one shared room station**. Include the cables, connectors, mounting hardware, and printed parts needed to assemble it. Price every required part and compare the cumulative delivered cost with the **[canonical first-unit cap](../hardware/full-feature-plan.json)** (`$300.00` USD, raised from the historical `$50` prototype cap on 2026-11-30), including prior spending. If the compatible build exceeds the canonical cap, show the full cart and the exact overage for the owner to decide. Keep all accepted features and leave fleet quantities out of this order. [Canonical first-unit plan](../hardware/full-feature-plan.json)

For each feature, prefer the component family people routinely use for that same job in comparable builds. Use open-source projects with working code and wiring or schematics as evidence. Choose a low-cost board with the same chip, voltage, pinout, interface, and fit. Reuse suitable hardware. Buy no new Adafruit hardware. Account for the cables, headers, adapters, and minimum package sizes required to make each option work.

Keep the local Mac and Xiaozhi behavior, Sense camera and mic, WROOM local safety, 0.96-inch monochrome SSD1306, fixed rounded head, tracked chassis, and two positional MG90S servos for lift and grip. Preserve ordinary-speech interruption, camera-triggered initiative, handling and touch responses, and safe pickup and placement. Keep all eight range positions, two muxes, the independent stopping inputs, and the MAX98357A and exact 8 Ω Challenge speaker. Keep each accepted add-on, the dedicated dock, and the read-only shared station.

Read the current `codex/initial-remix` head, repository instructions, open issues
and related PRs before editing. Use one isolated branch and a small PR per
observable result. Preserve concurrent edits, refresh base and head before
publication, and require the checks for the reviewed commit before merging.
Record completion evidence on the owning issue. Continue independent work while
a quote or measurement is pending.

Generate the first-unit projection at the live head before allocating parts. Account for every parent role and linked decision. Expand kits into their actual contents and count each purchase once. Use the product definition for scope, the hardware plan for quantities, and the ownership map to locate the normal firmware or assembly path. [Product definition](../product-definition.md) · [Hardware plan](../hardware/full-feature-plan.json) · [Role-to-source map](../hardware/full-63-role-source-ownership.json)

## Work in this order

1. **Reconcile owned stock and earlier payments.** Match the photos, board markings, and order records to role IDs. Allocate received, usable stock to the first unit. If identity or condition is uncertain, name the exact marking, photo, or inspection needed. Record orders awaiting delivery separately so the owner can avoid a duplicate purchase without counting those parts as usable stock. Review private invoices and refunds through the existing spending reconciliation procedure. [Photo inventory](../hardware/photo-inventory-2026-11-04.md) · [Prior spending reconciliation](../hardware/one-robot-inventory-and-shopping.md#strict-first-unit-prior-spending-reconciliation)
2. **Select the drivetrain before sizing power.** Resolve motor and driver choice against the track and encoder fit, load, speed, and independent cutoff requirements. Use the chosen motor and simultaneous load limits to finish the battery, charger, regulated rails, dock contacts, and adapter as a matched system. If a published rating cannot settle the decision, identify the exact load or clearance measurement needed. [Power selection and qualification](../hardware/one-robot-power-gate.md)
3. **Close independent choices while power work is open.** Resolve the exact range carriers and muxes, head audio, interaction boards, station modules, and passive hardware using the tables below. Quote the complete quantities. Use datasheets, board drawings, existing fit gauges, and exact seller listings to close decisions before requesting a sample. When the exact delivered carrier or fit still needs a sample, record which decision the result will settle. [Mechanical measurements](../cad/FUSION_MEASUREMENT_SHEET.md)
4. **Trace the selected parts to the build.** Check the normal firmware profile, wiring, or CAD location for each item. Fix any missing required feature path with the existing subsystem owner and verify it through the normal entry point. Generate the cart and cost summary from the same selections and stock allocation.
5. **Review the complete order and the commissioning steps.** Apply the line and full-cart checks below. Record calibration and powered tests in the build guide or verification ledger. Keep motion disarmed and charging disconnected until the applicable measured checks pass. [Assembly and commissioning guide](../guides/one-complete-robot.md)

## How widely is each part used for its feature?

**Generic means a part people commonly use for the specific feature you want.** For example, compare cliff sensors against other robots’ downward cliff sensors. A general-purpose distance tutorial helps with wiring and firmware. Comparable robot builds provide the evidence for that role. Label the result for each feature as repeated comparable use, one documented comparable build, or interface documentation only. Use the actual wiring, source and build records to substantiate each claim.

| Feature | Evidence for the current choice and what to verify |
| --- | --- |
| **Cliff sensing** | The **VL53L0X** has repeated use for downward cliff sensing. The Xiaozhi desk robot uses one for floor and cliff sensing. A separate open-source rover documents four VL53L0X cliff sensors behind a TCA9548A. The **GY-530 CJVL53L0XV2** double-hole purple carrier is this project's exact carrier candidate. Verify its board layout, M3 hole pitch, and 3.3 V wiring. [Xiaozhi desk robot](https://github.com/hudrucan/xiaozhi-desk-robot) · [Four-sensor rover](https://github.com/stevej52/jetnano_robot) |
| **Desk-robot camera, mic and speaker** | One open-source desk robot documents a **XIAO ESP32S3 Sense** for its camera and microphone. The Xiaozhi rover uses a **MAX98357A-compatible amplifier** for its I²S speaker output. **TENSTAR `MAX98357A-BGA`** (`3 pcs`, `$0.86/pc`) is the low-cost amp candidate chosen to source (confirm `+AKM`/`+AKK`, `SD` pull-up & `10 µF` decoupling). Keep the exact Challenge speaker because its impedance, rating, and size are part of the user's design. [Sense desk robot](https://github.com/cgro00/desk-robot) · [Xiaozhi audio and hardware](https://github.com/hudrucan/xiaozhi-desk-robot) · [TENSTAR listing](https://www.aliexpress.com/item/1005008660121858.html) |
| **Wheel angle and jaw motion** | Two open-source projects document **AS5600** for wheel-angle and odometry work. A printed gripper project documents an **MG90S** moving its jaws. Use these as starting points for shaft and magnet fit, and for servo mounting. The nose mount, lift load, and actual jaw force still have their own requirements. [Cake robot](https://github.com/BenchRobotics/Cake) · [AS5600 odometry](https://github.com/lucimobility/encoder-to-odom-library) · [MG90S gripper](https://github.com/Nicohoyoz/robotics_proj) |
| **Touch, NFC and force sensing** | ESPHome documents **CAP1188** for capacitive touch and **PN532** for NFC tag reading. The **FSR402** has open-source force-sensing examples. Confirm the electrode layout, NFC voltage and read-only mode, and the force pad placement for this robot. Record an actual comparable lift or gripper example when selecting the final jaw sensor. [CAP1188](https://esphome.io/components/binary_sensor/cap1188/) · [PN532](https://esphome.io/components/binary_sensor/pn532/) · [FSR402 examples](https://github.com/RobTillaart/FSR40X) |
| **Room sensing** | The **SCD40** and **LD2410C** have open-source integrations for room CO₂ and presence. Bosch supports the **BME688** through its BME68x API. DFRobot documents the **SEN0193** capacitive soil probe and calibration. These are purpose-matched references for the selected XIAO nRF52840 station. Confirm the exact board, power and signal levels, and delivered price. [CO₂](https://esphome.io/components/sensor/scd4x/) · [Presence](https://esphome.io/components/sensor/ld2410/) · [Bosch gas and ambient API](https://github.com/boschsensortec/BME68x_SensorAPI) · [Soil probe](https://wiki.dfrobot.com/sen0193) |
| **Drive, power and docking** | Find comparable builds that actually use the drive for a small tracked base, the charger for an equivalent protected 1S load, and the dock circuit for alignment and protected charging. Then verify rated current, connector polarity, and fit for this robot. An exact part choice and an orderable supplier listing complete the sourcing record. [Existing source reuse and its limits](https://github.com/hungngodev/desk-robot-remix/blob/7978bc6b5e2c94dd5bac08d75276ac8aa75af64a/docs/hardware/2026-11-17-proven-upstream-crosscheck.md) |

For all other order roles, carry out the same feature-level comparison. Prefer the commonly used, documented choice among options that satisfy the hard requirements, and compare delivered price with the full set of adapters included. Check the actual seller variant separately. The low-cost mux listing has conflicting photo evidence and the low-cost CO₂ page groups SCD40 and SCD41. [Mux listing](https://electropeak.com/tca9548a-1-to-8-i2c-8-way-multi-channel-expansion-board) · [CO₂ listing](https://electropeak.com/scd40-scd41-co2-gas-sensor-module)

## Bench Pilot Evaluation and Complete First Robot

**Bench Pilot Evaluation:** `costs.scope = "evaluation"` covers exactly one GY-530 and one mux. The broader `--format pilot-cart-markdown` preview quotes one GY-530 and two muxes plus other historical bench candidates; neither preview authorizes checkout. The ElectroPeak [COM-05-067 mux](https://electropeak.com/tca9548a-1-to-8-i2c-8-way-multi-channel-expansion-board) is quote-only HOLD because the pictured chip conflicts with the listing. The [DFR0954 amplifier](https://www.dfrobot.com/product-2614.html) is the historical sample quote source; other distributor links are comparisons, not interchangeable price receipts.

**Complete First Robot:** `--format first-robot-markdown` covers eight GY-530 and two muxes, one dock and one shared station, with every required role and linked decision visible. Keep exactly two purchasing lists: owned or incoming (inspection pending where applicable), and still to buy or HOLD. These are alternative views of one budget, not additive carts. A purchased sample counts once in prior spending. Only inspected, accepted samples can cover installation demand. The [canonical first-unit delivered cap](../hardware/full-feature-plan.json) (`$300.00`, raised from the historical `$50` cap on 2026-11-30) includes prior spending, shipping and tax; the strict physical release remains HOLD.

If a sample is needed, quote one **CJVL53L0XV2 GY-530** (2-piece minimum pack), one **TENSTAR `MAX98357A-BGA` amplifier** (3-piece pack), and one **Challenge CS20-02P110-04-1X speaker** as applicable. Use the owned WROOM and Pololu’s direct single-sensor example for the range check. Keep the full quantities and the remaining order lines visible while evaluating samples. Confirm identity, quantity, availability, and delivered cost for compatible parts before ordering. Schedule ordinary add-on calibration after delivery. Validate safe stopping, independent motor cutoff, and protected charging before using those functions.

## Confirm reuse and choose the drive

- [ ] **Reconcile role-based inventory.** Generate `first-robot-markdown` using
  the commands below and read its stock columns for every robot, dock and station
  role. Distinguish reported stock, estimated stock, paid incoming orders and
  inspected usable allocation. Only the last can cover installation demand.
  The current stock audit records zero MPU6050 and zero Feather nRF52840. The
  selected station controller is Seeed XIAO BLE `102010448`; quote the current
  IMU and station shortfalls from the generated role rows. Record the $13.67
  Sense payment once, preserve other payment/refund evidence, and inspect
  incoming items before allocating them. [Generated role-based inventory](../hardware/first-robot-order-review.md)
- [ ] **Retain the selected track drive.** Use two 5 V 28BYJ-48 motors and two
  ULN2003 drivers for the first robot. Check usable stock, mounts, encoders,
  rated leads, independent cutoff and the matching WROOM stepper profile. Size
  the complete power system for that selected drive. Keep DC alternatives in
  their separately documented profiles and purchasing decisions.

## Robot electronics and interaction

| Role and qty | Check off when the agent finishes this |
| --- | --- |
| `cliff_obstacle` ×8 | Quote all eight matching TENSTAR **CJVL53L0XV2** double-hole carriers (four 2-piece packs). Record the exact board revision, headers, lens dimensions, M3 ear spacing, and documented 3.3 V connections. If the carrier needs an evaluation, use one 2-piece sample pack with the existing Pololu example. Use the normal eight-lane firmware for integration. [Part or design reference](https://www.aliexpress.com/item/1005008660297436.html) · [Pinout guide](https://www.espboards.dev/sensors/vl53l0xv2/) · [Pololu single-sensor example](https://github.com/pololu/vl53l0x-arduino/blob/master/examples/Single/Single.ino) |
| `i2c_mux` ×2 | Quote two documented TCA9548A boards with usable address settings for `0x70` and `0x71`. Start with **BOB-16784** and include required Qwiic-to-header leads and channel wiring. Compare equivalent documented boards and confirm any cheaper listing's exact silicon and pinout. [Part or design reference](https://www.sparkfun.com/sparkfun-qwiic-mux-breakout-8-channel-tca9548a.html) |
| `amp` ×1 | Quote **TENSTAR `MAX98357A-BGA`** (3-piece pack at `$2.59`, `$0.86/pc`), MAX98357A I²S mono. Verify chip marking (`+AKM`/`+AKK`), `SD` pull-up (`105`/`501`), `9 dB` `GAIN`, local `0.1 µF + 10 µF` decoupling, flat-soldered speaker leads, and the existing Sense audio path (`GPIO4/7/8`, J3 open). [Part or design reference](https://www.aliexpress.com/item/1005008660121858.html) |
| `speaker` ×1 | Quote **Challenge CS20-02P110-04-1X**, 8 Ω, 2 W, 20 × 16 × 4.7 mm. Include lead and enclosure details needed for fit. [Part or design reference](https://www.digikey.com/en/products/detail/challenge-electronics/CS20-02P110-04-1X/30407069) |
| `cap1188` ×1 | Quote **ElectroPeak SEN-25-020** or an exact documented compatible CAP1188. Check the existing 3.3 V address and interrupt requirements and the eight electrode connections. [Part or design reference](https://electropeak.com/cap1188-capacitive-touch-module) |
| `touch_electrodes` ×1 set | List the foil, insulating backing, wire, and retention needed for eight fitted electrodes. Confirm dimensions from the head and body CAD and account for usable supplies already owned. [Part or design reference](https://www.digikey.com/en/product-highlight/3/3m/copper-foil-tape-1181) |
| `apds9960` ×1 | Quote **ElectroPeak SEN-24-027** or an exact compatible breakout with a 3.3 V I²C connection. Record its orientation, window clearance, and normal gesture path. [Part or design reference](https://electropeak.com/apds-9960-infrared-gesture-sensor-module) |
| `fsr` ×2 | Quote the selected Interlink **34-00015 FSR402 short-tail** for both positions. Verify the short-tail routing and termination against the fitted mounts. Include two divider circuits and connectors. Fit one to the belly and one to the jaw. Calibrate relative force after installation. [Part or design reference](https://www.digikey.com/en/products/detail/interlink-electronics/34-00015/5416350) |
| `ads1115` ×1 | Quote **ElectroPeak COM-05-045**. Confirm the exact ADS1115 chip, 3.3 V connections, I²C address and two inputs for the force pads. [Part or design reference](https://electropeak.com/ads1115-16-bit-adc-4-channel-programmable-gain-amplifier-b00soy52cu) · [Open-source examples](https://github.com/RobTillaart/ADS1X15) |
| `rgb` ×1 | Find shelf stock for **BOB-13282** or document one compatible diffused WS2812B pixel. Verify data direction, protocol, power and mount before substitution. [Part or design reference](https://www.sparkfun.com/sparkfun-rgb-led-breakout-ws2812b.html) · [Same SKU at another seller](https://www.tme.com/us/en-us/details/sf-bob-13282/light-sources-led-modules/sparkfun-electronics/bob-13282/) |
| `logic_level` ×1 | Quote **SN74AHCT1G125DBVR**, including its SOT-23-5 adapter or matching footprint and required decoupling. Verify the Sense RGB signal and level-shifted LED input path. [Part or design reference](https://www.digikey.com/en/products/detail/texas-instruments/SN74AHCT1G125DBVR/376028) |
| `as5600` ×3 | Quote **ElectroPeak SEN-23-011** for two wheel angles and one twist nose. Check signal voltage, their isolated I²C lanes, and the package contents. [Part or design reference](https://electropeak.com/as5600-12bit-magnetic-encoder-induction-angle-measurement-sensor-module) · [Open-source examples](https://github.com/RobTillaart/AS5600) |
| `encoder_magnets` ×3 | Name exact diametrically magnetized discs sized for the two shafts and nose mount. Count supplied magnets once if the angle board package includes suitable ones. [Part or design reference](https://github.com/RobTillaart/AS5600) |
| `bumper` ×2 | Quote **D2F-01L3** or a documented normally closed equivalent with matching actuator geometry. Include the mounting hardware and wiring for the independent local stop. [Part or design reference](https://www.newark.com/aratas/d2f-01l3/microswitch-d2f-01l3/dp/45Y5018) |
| `sht41` ×1 | Quote **7Semi ES-13522**. Confirm the 3.3 V bus, connector, mount, and protected opening for humidity sensing. [Part or design reference](https://7semi.com/7semi-sht41-temperature-humidity-sensor-tiny-breakout-i2c-qwiic/) |
| `pn532` ×1 | Quote **Seeed 113020006** or a documented direct 3.3 V I²C alternative. Include the mode-selection and wired accessories. Keep the existing read-only NFC behavior. [Part or design reference](https://wiki.seeedstudio.com/Grove_NFC/) · [Exact Seeed board](https://www.seeedstudio.com/Grove-NFC.html) |
| `mcp23017` ×1 | Quote **ElectroPeak COM-05-093**. Verify the I²C voltage, address, reset handling, and the pin assignments for the dock, reed, PIR, and haptic signals. [Part or design reference](https://electropeak.com/mcp23017-e-ss-16-channel-i-o-expansion-module-i2c-interface) |
| `haptic_driver` ×1 kit | Turn the existing one-shot and switching design into exact part lines, including the timer, driver device, flyback protection, timing passives, and harness. Match it to the owned 3 V motor. Keep fail-off behavior and check whether the selected normal build enables the feature. [Part or design reference](https://github.com/hungngodev/desk-robot-remix/blob/7978bc6b5e2c94dd5bac08d75276ac8aa75af64a/docs/hardware/haptic-one-shot-wiring.md) |

## Power, docking, and physical assembly

| Role and qty | Check off when the agent finishes this |
| --- | --- |
| `ina226` ×1 | Choose an exact INA226 carrier and rated shunt implementation. The specified 5 mΩ reference applies where required by the selected current-monitor profile. Include the Kelvin wiring and compatible current path. [Part or design reference](https://www.lcsc.com/product-detail/C844694.html) |
| `max17048` ×1 | Source an actually available exact MAX17048 carrier that matches 1S voltage and the 3.3 V bus. Use the retired SparkFun breakout as a schematic reference. Resolve any substitute against the existing monitoring code before ordering. [Part or design reference](https://www.analog.com/en/products/max17048.html) · [Retired reference board and schematic](https://www.sparkfun.com/qwiic-fuel-gauge-max17048.html?___store=default) |
| `cap_power` ×1 kit | Publish the exact protected rechargeable 1S pack with NTC, matching charger and load-sharing arrangement, and rated 5 V boost. Choose an integrated pack/charger solution or list all separate parts. Check polarity, documented output at the selected input voltage, and CAD dimensions. Count included pieces once. [Part or design reference](https://github.com/hungngodev/desk-robot-remix/blob/7978bc6b5e2c94dd5bac08d75276ac8aa75af64a/docs/hardware/one-robot-power-gate.md) |
| `sensor_3v3` ×1 | Quote **Pololu #2873** or a suitable documented equivalent. Check its input source, 3.3 V load rating, dropout or cutoff behavior, and related connectors. [Part or design reference](https://www.pololu.com/product/2873) |
| `switch_power` ×1 kit | List the specific switch, fuse and holder, leads, strain relief, polarized connectors, isolation parts, and decoupling required by the selected schematic. Include the power path for the head, body, and motor and servo branches. [Part or design reference](https://wiki.seeedstudio.com/xiao_esp32s3_getting_started/) |
| `dock_ir_receivers` ×2 | Quote **Vishay TSOP38438** or the documented equivalent selected by the receiver design. Include leads, supply decoupling and the two mounts. Verify the existing decoder's frequency and signal polarity assumptions. [Part or design reference](https://www.digikey.com/en/products/detail/vishay-semiconductor-opto-division/TSOP38438/4073478) |
| `dock_ir_beacon_controller` ×1 | Quote **ElectroPeak ARD-01-019** ATmega328P Nano or a documented equivalent. Include its USB data cable, supply connection, and exact configured Arduino-IRremote build. [Part or design reference](https://electropeak.com/nano-ch340g-arduino) |
| `dock_ir_emitter_channels` ×2 | Quote **two Vishay TSAL6200** LEDs and the exact driver and current-limiting parts for **two complete channels**. Verify the circuit and mounts using the existing beacon design. [Part or design reference](https://www.digikey.com/en/products/detail/vishay-semiconductor-opto-division/TSAL6200/1681339) |
| `dock_contacts` ×1 set | List the exact protected contact pair, two independent seat switches, fit, rated connectors and wiring, and the charger-status interface. Verify polarity, contact isolation, and the existing charge and stop logic. [Part or design reference](https://github.com/hungngodev/desk-robot-remix/blob/7978bc6b5e2c94dd5bac08d75276ac8aa75af64a/docs/hardware/charging-design-and-validation.md) |
| `dock_fixture` ×1 set | List the cradle print, camera marker, rated 5 V adapter, plug, cable, and hardware from the final dock layout. Confirm how the externally powered dock mates with the protected power path. [Part or design reference](https://github.com/hungngodev/desk-robot-remix/blob/7978bc6b5e2c94dd5bac08d75276ac8aa75af64a/docs/guides/one-complete-robot.md) |
| `assembly` ×1 set | List actual quantities and sizes of fasteners, inserts, filament, mounts, insulated wire, headers, and connectors. Include print orientation, file names, and the fitted chassis, head, claw, sensor and pack mounts. Preserve upstream license terms. [Part or design reference](https://github.com/hungngodev/desk-robot-remix/blob/7978bc6b5e2c94dd5bac08d75276ac8aa75af64a/docs/guides/one-complete-robot.md) |

## Shared station

| Role and qty | Check off when the agent finishes this |
| --- | --- |
| `room_controller` ×1 | Quote the selected **Seeed Studio XIAO nRF52840 (`102010448`)** (`0` owned stock; Feather nRF52840 is not owned) plus its required external `>=500 mA` `3.3 V` regulator off USB `5 V` and separate `>200 mA` `5 V` VBUS radar branch. [Part or design reference](https://www.seeedstudio.com/Seeed-XIAO-BLE-nRF52840-p-5201.html) |
| `scd40` ×1 | Quote exact **7Semi ES-12129 SCD40** and compare a cheaper listing once its SCD40 identity is confirmed. Include its 3.3 V-compatible wiring, connector, and ventilation. [Part or design reference](https://7semi.com/7semi-scd40-co2-temperature-and-humidity-sensor-breakout-i2c-qwiic/) · [Cheaper listing that needs variant confirmation](https://electropeak.com/scd40-scd41-co2-gas-sensor-module) |
| `bme688` ×1 | Quote **Waveshare `24244`** (or an exact documented BME688 breakout matching the canonical order review). Confirm address, pinout, USD delivered cost, and the existing station's ambient and raw gas reporting. [Part or design reference](https://www.waveshare.com/bme68x-environmental-sensor.htm?sku=24244) |
| `ld2410c` ×1 | Quote exact **Hi-Link HLK-LD2410C**, including a suitable 5 V feed, 3.3 V UART connections and any needed header or cable. [Part or design reference](https://www.hlktech.net/index.php?cateid=755&id=1095) |
| `soil_probe` ×0 (deferred optional) | Keep **DFRobot SEN0193** deferred at zero default first-unit order quantity per D351 unless explicitly enabled. If enabled later, include a 3.3 V-compatible analog cable and mount and calibrate on actual soil after delivery. [Part or design reference](https://www.dfrobot.com/product-1385.html) |

Treat the protected cell, recommended charger and regulator, DC alternative, dock adapter and drivers, and station subparts as linked details of the above roles. Keep the deferred thermal array, deferred soil probe, and loose NFC game props at zero unless the user changes scope. Track the selected **Seeed Studio XIAO nRF52840 (`102010448`)** as a new station purchase (`0` owned stock); Feather nRF52840 is not owned (`0`) and remains a historical firmware reference only.

## Implement and release the order list

### Make every selected part usable

Map each electronic part to its normal firmware build, configuration, and integration test. Map each passive part to the exact connection or CAD location. Follow the existing WROOM, Sense, dock, station, and Mac paths. Fix missing or disabled required features through those paths. Verify ordinary-speech interruption, camera-triggered initiative, lift and grip, independent stops, and dock interlocks in the applicable tests. Check related review feedback and record its resolution with the change or evidence.

### Generate one cart from the existing register

Use the [procurement generator](../../code/scripts/procurement_release.py) with the existing hardware register and the first-unit evidence. Keep one source for quantities. Extend the existing first-unit Markdown and JSON output if the current projection is missing fields needed for checkout. Keep the fleet projection and the strict release commands intact.

For each role, include its assembly and feature, exact manufacturer and seller SKU, required units, confirmed usable stock, pending deliveries, and quantity to order. Include the package contents, required accessories, seller link, quote date, availability at the required quantity, and price. Link the compatibility evidence for voltage, signal levels, current, and fit as applicable. Link its implementation, wiring, or CAD evidence.

Give each line a disposition that the buyer can act on:

- **Reuse** when the identified, usable stock covers the required quantity.
- **Order** for the verified shortfall when the exact variant, compatibility, availability, and current delivered quote are documented. List any post-delivery calibration with the corresponding commissioning step.
- **Hold** when a part selection, inspection, quote, or essential compatibility check is still open. Name the missing fact, who can provide it, and the smallest check that settles it. Continue work on independent lines.
- **Deferred** for a documented optional role with zero order quantity. Record the decision and its scope.

### Calculate delivered cost and resolve the budget

Use the existing [landed-cost calculator](../../code/scripts/landed_cost.py) with `costs.scope` set to `first_robot`. Verify price and stock for the actual quantity at each seller. Check bundle contents, minimum quantities, and combined shipments before totaling item prices, shipping, tax, duties, and discounts. Count bundled items and paid orders once. Keep original invoices and payment statements private and use the existing evidence references for review.

Show **amount due now**, **cumulative cost including prior spending**, and **headroom or overage against the [canonical first-unit cap](../hardware/full-feature-plan.json)** (`$300.00`, raised from the historical `$50` cap on 2026-11-30). Mark missing charges explicitly and identify any subtotal as partial. If the least expensive verified compatible cart exceeds the canonical cap, include the complete cart and exact overage for the owner to decide. Record any accepted budget change before applying it to the strict release check. Keep the accepted features in the calculation.

## Verify the result and hand off

Run the full list and cost views from the live PR checkout. Run the sample view when a sample affects a selection. In the evidence commands, set `evidence` to the actual private operator JSON path.

```sh
uv run --project code --no-sync python -B code/scripts/procurement_release.py --format first-robot-markdown
uv run --project code --no-sync python -B code/scripts/procurement_release.py --format pilot-cart-markdown
evidence='/absolute/path/to/private-checkout-evidence.json'
uv run --project code --no-sync python -B code/scripts/procurement_release.py --evidence "$evidence" --format first-robot-markdown
uv run --project code --no-sync python -B code/scripts/procurement_release.py --evidence "$evidence" --format landed-cost-markdown
uv run --project code --no-sync python -B code/scripts/procurement_release.py --evidence "$evidence" --format first-robot-markdown --require-first-robot
```

1. **Reconcile every role.** Check the generated cart against every parent role and linked decision. Verify that it covers one robot, one dock, and one station. Review quantities and delivered totals against the seller evidence. Confirm that only the selected drivetrain is charged and that paid stock and kit contents are counted once.
2. **Exercise the shopping rules.** If the generator changes, test a complete cart, a wrong seller variant, a stale quote, an inventory shortfall, duplicate kit contents, unknown shipping, and a complete cart above the [canonical first-unit cap](../hardware/full-feature-plan.json) (`$300.00`). Check that a pending calibration leaves an independently compatible line orderable and that missing essential compatibility evidence holds the affected line.
3. **Recheck the source.** For implementation changes, run the affected tests through the normal entry points. Verify the Mac, Python and head host, body C++ sanitizer, WROOM, and Sense jobs at the exact revision used for strict release. Diagnose failed jobs before claiming a pass and record the revision and run links. [Verification ledger](../records/verification.md)
4. **Record commissioning separately.** Include fitted calibration, current and thermal checks, independent motor cutoff, measured edge stopping, and protected charging and docking in the build handoff. Keep the strict release on HOLD if the command fails. Record which assembly and revision each physical receipt covers. [Assembly and commissioning guide](../guides/one-complete-robot.md)
5. **Give the owner one checkout decision.** Hand off the complete generated reuse and order lists, the verified delivered total, and any exact budget overage. If the whole order is held, give the owner the affected lines and the evidence needed to clear each one. Mark the whole cart ready to order only after every required role is covered and the owner has resolved the budget. The current preview and sample commands provide planning evidence. Use the strict command and real receipts to report strict release approval.
