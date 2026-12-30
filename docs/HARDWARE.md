# Hardware — Unit 1 Specification & Commissioning

**Status:** Physical qualification and purchasing remain **HOLD**. Compile/CI checks never certify power, acoustics, stopping distance, or charging safety.

Hardware records and generated shopping view
- [First-unit shopping review](hardware/pip-cart.md) with seller links, pack counts, reported stock and missing prices
- Component allocation and delivered target: [hardware/full-feature-plan.json](hardware/full-feature-plan.json)
- Detailed pin, bus, reset-bias & power wiring: [hardware/wiring.md](hardware/wiring.md)
- Physical measurement ledger: [records/physical-trials.csv](records/physical-trials.csv)
- CAD meshes, STL/3MF, renders & topology reviews: `cad/`

## Unit 1 architecture

| Subsystem | Selected hardware | Key interface & constraints |
| --- | --- | --- |
| **Head** | Seeed Studio **XIAO ESP32S3 Sense** (8 MB flash / 8 MB PSRAM) | Stock camera; onboard PDM mic (`GPIO42` CLK / `GPIO41` DATA, 16 kHz + ESP-SR AFE/AEC); SSD1306 128×64 OLED (`GPIO5/6` I2C1); MAX98357A I2S (`GPIO4/7/8`, 32 kHz, GAIN provisional floating +9 dB); **Challenge `CS20-02P110-04-1X`** 8 Ω/2 W speaker (differential `SPK+/SPK-`, never GND); UART `TX2/RX1` to body; SD empty and blocked, verify socket isolation on the actual revision; isolated external 5 V input. |
| **Body MCU** | **ESP32-WROOM-32** | UART `RX16/TX17` (`115200 8N1`, 3.3 V, `<1904`-byte frames: `kReplyCapacity = 1904`). |
| **Drivetrain** | 2× **28BYJ-48 + ULN2003** (selected Unit 1) | Left `GPIO13,14,25,26`; Right `GPIO27,32,33,23`. External LOW pulldowns required. `GPIO13/14` overlap JTAG — isolate actuator power during flashing/debug. `DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED=0` until fail-low rail cutoff is measured. |
| **Gripper / lift** | 2× **MG90S** positional servos | `GPIO18` lift (LEDC4), `GPIO19` jaw (LEDC5), 50 Hz 16-bit. Fixed head (no neck servo). |
| **Range mux (`0x70`)** | **TCA9548A** + 8× generic **VL53L0X** (GY-530, `0x29`) | `GPIO21/22` I2C, 3.3 V, RESET tied HIGH to 3.3 V (`kMuxReset=-1`). Ch 0–3 downward cliff corners + ch 4 front obstacle (**safety-critical**); ch 5–7 left/right/rear (**read-only** diagnostics). |
| **Upstream IMU** | **MPU6050** (GY-521, `0x68/0x69`) | Upstream on `GPIO21/22` (`WHO_AM_I` `0x75` = `0x68`). BerryIMU is unqualified spare only — never mount both. |
| **Accessory mux (`0x71`)** | **TCA9548A** | Ch 0 `CAP1188` (`0x29/0x28`) + opt `MAX30102` (`0x57`); ch 1 `APDS9960` (`0x39`) + `AS5600` nose (`0x36`); ch 2 `ADS1115` (`0x48`, belly/jaw **FSR**); ch 3 `SHT41` (`0x44`) + `BMP280` (`0x76`); ch 4 `INA226` (`0x40`) + **`MAX17048`** (`0x36` fuel gauge); ch 5 **`MCP23017`** (`0x20` dock lockouts, reed, PIR, lab haptic, DC nFAULT) + `PN532` (`0x24` anonymous NFC); ch 6–7 **`AS5600`** left/right wheel encoders (`0x36`). |
| **Direct inputs** | `AT42QT1010` touch, NC bumper, IR receivers | `GPIO34` touch (3.3 V, active HIGH, no internal pull); `GPIO35` NC bumper series loop (external 3.3 V pullup, active HIGH trip); `GPIO36/39` left/right 38 kHz dock IR receivers (RMT decoder; input-only, no internal pull). |
| **Dedicated dock** | Classic NEC IR beacon (`bench_nano_dock_01..05`) | Non-magnetic recessed spring contacts preferred (normally unpowered). Any magnetic pogo requires shroud, default-OFF seat interlock, and breakaway pull < stepper undock traction. |
| **Room station** | **Seeed XIAO nRF52840** (`102010448`) | Shared read-only node: `SCD40`, `BME688`, `LD2410C`, deferred optional `SEN0193` soil probe (`ROOM_SOIL_FITTED=1` in `room_full`). Requires **external >=500 mA 3.3 V regulator** off USB 5 V (onboard LDO is 250 mA max < SCD40 205 mA peak + BME688) plus >200 mA 5 V radar branch. |

## Head & body runtime interfaces (Wave 2)

| Interface | Behavior & safety boundary |
| --- | --- |
| **`GET/POST /api/expression_style`** (head) | Authenticated endpoint persisting compact `ExpressionStyle` (`blink_cadence_s` 1.5–12.0 s, `gaze_curiosity` 0.0–1.0, `resting_mood` `0..3`) in ESP-IDF NVS namespace **`dr_expr`** and loading it at boot. Zero prompts or personal history stored on the head (Q32). |
| **Mid-speech `kVadOnset`** (head) | `FaceWakeKind::kVadOnset` triggers attentive listening eyes even while `device_state == kDeviceStateSpeaking` — immediate local visual feedback without waiting for a Mac round-trip. Loud non-speech impulse handling stays gated against false wake. |
| **Optional RGB LED mood link** (head) | When `CONFIG_DESK_ROBOT_RGB_HEART_ENABLED` (`SingleLed`) is fitted, maps cosmetic brain mood while idle/listening. **Mic-mute/privacy and fault indication remain strictly separate and highest priority.** |
| **`playback_completed_seq` in `/api/status`** (head) | Read-only atomic monotonic integer incremented on actual `kDeviceStateSpeaking -> !kDeviceStateSpeaking` playback completion (Q8). This reports device-wide progress. It carries no utterance ID and cannot establish delivery of an individual reminder. |
| **WROOM optional-accessory auto-discovery** (body) | Standard `esp32_full` / `esp32_stepper` builds safely probe optional I2C/mux accessories on boot (`BMP280` `0x76` lane 3, `APDS9960` `0x39` lane 1, `MCP23017` `0x20` lane 5, `INA226` `0x40` lane 4) with timeout/error isolation and expose a discovered bitmask in telemetry without crashing if absent. Sensitive optical/thermal sensors remain opt-in / fail-closed without consent; `DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED=0`, `DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED=0`, `inhibit_unqualified_motor_cutoff()`, and `kReplyCapacity=1904` remain strictly enforced. |

## Power & procurement baseline

- **Battery & protection:** Protected 1S flat LiPo pouch (`<=14 mm`, `>=5 A` continuous PCM; cylindrical `18650` requires `>=22 mm` tray redesign) + **Semitec `103AT-2`** NTC (`10 kΩ @ 25 °C`, `B25/85 = 3435 K`).
- **Charger:** TI **`BQ24075`** power path with real pack NTC on `TS`. [TI SLUS810N §§8.3, 8.5](https://www.ti.com/lit/ds/symlink/bq24075.pdf) lists 4.5 A maximum recommended discharge, 1.5 A charge and 50 mV typical / 100 mV maximum BAT-to-OUT drop at 1 A, VIN = 0 and VBAT > 3 V. Verify loaded drop and heating on the exact carrier. `MCP73871` and `IP5306` rejected.
- **5 V rail:** **Pololu `#4082` (`S13V30F5`)** buck-boost (pending low-VIN bench qualification). Generic `XL63070`/`TPS63070` clones rejected. The [DC sweep](hardware/wiring.md#mobile-load-and-charge-budget) finds cases above the charger discharge limit and below the converter input minimum. Keep portable power, live charging and actuator release on hold.
- **Current measurement:** [Body firmware](../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp) defaults `DESK_ROBOT_PACK_SHUNT_MOHM` to `0` (current conversion disabled). The only enabled value is `5`. [Vishay WSL25125L000FEA18](https://www.lcsc.com/product-detail/C844694.html) is a 5 mΩ resistor candidate. Require a rated INA226 current path, Kelvin sense routing, thermal checks and signed calibration.
- **The flexible $300 delivered target** includes the $13.67 Sense payment, dock and shared station. Prefer widely supported parts. Choose the lowest delivered cost among compatible designs and explain any premium. **No new Adafruit hardware purchases.**

### First-unit shopping

Use the [generated review](hardware/pip-cart.md) for one Pip, its own dock and the complete shared station. The [source plan](hardware/full-feature-plan.json) has 42 robot/dock roles and seven station roles. Its 14 linked decisions supply station choices, alternatives and additional parts. The amplifier shares the existing Pololu #4082 rail. Count the four two-packs of range sensors in the budget, with one sample pack evaluated first. The two TENSTAR prices remain older observations because the seller listings could not be rechecked.

**What still blocks checkout**

1. Recount positional MG90S servos (one documented, two required) and MAX30102 boards. Inspect the already paid Sense. Reuse the photographed P1374 touch board, FIT0774 motor, KY-025-style reed module and BMP280 after inspection. The analog PAM8403 and DC-only DRV8833 stay in spares. Retain both owned stepper/ULN2003 pairs. Check the [inventory evidence](https://github.com/hungngodev/desk-robot-remix/blob/7323a2e477a59699e3b51a78c74e65644c2b40bc/docs/hardware/fleet-inventory.json) and reconcile any additional prior spend.
2. Require a protected pouch drawing, connector rating, real [103AT-2](https://www.semitec-global.com/products/thermistor_at/) pack sensor, BQ24075 carrier schematic, charger interlock, independent fail-low cutoff, fuse and wiring quote. Confirm both independent NC dock seat switches separately from the bumper pair. Check insertion depth, polarity and current on the entire [P1J harness](https://files.trcelectronics.com/datasheets/gst18a.pdf#page=4).
3. [AOS marks AO3400 obsolete](https://www.aosmd.com/products/mosfets/low-voltage-mosfets-12v-30v/ao3400). Review the suggested AOSS32334C independently before changing the haptic circuit. The dock uses AO3400A. Check the [station LDO](https://7semi.com/7semi-ap7361c-ldo-5v-input-to-fixed-3-3v-output/) at full load. At 5.2 V in, 3.3 V out and 500 mA the nominal loss is 0.95 W.
4. Verify the included [AS5600 magnets](https://electropeak.com/as5600-12bit-magnetic-encoder-induction-angle-measurement-sensor-module) before pricing replacements. [Radial 8995](https://www.digikey.com/en/products/detail/radial-magnets-inc/8995/5126077) is a 6 × 2.5 mm diametric candidate at $0.40 each if needed. Confirm field, gap, secure retention and mount clearance.
5. Compare the [listings](hardware/pip-cart.md#lower-cost-listings-pending-review) against the selected order with freight, tax, battery handling, duties and prior payments counted once. Use the [private quote worksheet](hardware/pip-cart.md). Retain the [SparkFun mux](cad/FUSION_MEASUREMENT_SHEET.md) because the cheaper COM-05-067 listing has conflicting board images and mounting geometry.
6. Resolve the [battery tray conflict](cad/remixes/one_robot_adapter_kit_README.md#reproducible-prototype-stl-export) before buying the enclosure or printing a chassis. The mounting tabs make the flat tray longer than the reference chassis diagonal. Recheck the complete pack and wiring against the revised assembly.

**Assembly details checked 2026-12-29**

- Check the reported signal ribbons and scrap first. [DFRobot FIT0030](https://www.dfrobot.com/product-356.html) costs $1.80 for ten 23 cm leads. Reserve eight for [CS1–CS8](https://www.microchip.com/content/dam/mchp/documents/OTH/ProductDocuments/DataSheets/CAP1188.pdf#page=11). Check male pin access on the [0.1-inch breakout](https://electropeak.com/cap1188-capacitive-touch-module). Trim each foil end to fit. One [5 mm strip](https://www.sparkfun.com/copper-tape-conductive-adhesive-5mm-50ft.html) centered on [12 mm polyimide](https://www.lcsc.com/product-detail/C165257.html) leaves 3.5 mm per edge. The [single-roll tier](https://www.lcsc.com/category/1731.html) rounds to $1.06. Quote fabrication and strain relief with the shell. Verify coverage, [untouched capacitance](https://www.microchip.com/content/dam/mchp/documents/OTH/ProductDocuments/DataSheets/CAP1188.pdf#page=14) and adjacent-zone interference after fitting.
- [Interlink p. 7](https://www.interlinkelectronics.com/downloads/datasheets/fsr-400-series-datasheet.pdf#page=7) lists solder tabs and a 12.7 mm active area for 34-00015. Check both tab assemblies, strain relief and actual force footprints. Choose the [measuring resistors](https://www.interlinkelectronics.com/downloads/integration-guides/fsr-400-series-integration-guide.pdf#page=19) separately for AIN0 and AIN1.
- [SSH094](https://superstitionhobbies.com/products/ssh094-jst-2pin-male-female-plug-connector) includes both halves at $1.99. It adds a [separate shipment](https://superstitionhobbies.com/pages/shipping-and-billing-policy). Compare one [Pololu #2180](https://www.pololu.com/product/2180) and one [#2181](https://www.pololu.com/product/2181) at $2.95 each. The $3.91 difference can disappear in freight. Use one pair only. Verify contact ratings, polarity, fit and cable run before accepting either.

**Power parts to reject or verify first**

- [BatterySpace's nominal 5 A pouch](https://www.batteryspace.com/custom-polymer-li-ion-battery-3-7v-1050mah-3-9wh-5a-rate-with-thermistor.aspx) lists 24 AWG leads and only 4.5 A for short bursts. Exclude it even if it fits. Require pack and PCM limits, temperature window, contact ratings, lead bend clearance and the complete assembled drawing.
- For the dock, [0906-3 contacts](https://www.digikey.com/en/products/detail/mill-max-manufacturing-corp/0906-3-15-20-75-14-11-0/1147051) are rated at 2 A per pin. One forward and one return pin carry the same current. The 3 A adapter requires independent limiting before exposed contacts. Check the two 60 gf mid-travel forces together with both [80 gf seat switches](https://www.digikey.com/en/products/detail/aratas-formerly-omron-components/D2F-01L3/368448). Direct simultaneous actuation could require about 2.75 N before friction. Measure leverage, overtravel, worst-case alignment and traction before committing the dock geometry.
- Keep the [Grove PN532](https://www.seeedstudio.com/Grove-NFC.html) for 3.3 V I²C review. [ElectroPeak RFID-01-002](https://electropeak.com/pn532-nfc-rfid-reader-writer) lists 5 V TTL on I²C.

## Active PlatformIO environments

| Project | Kept envs | Removed superseded lab envs |
| --- | --- | --- |
| `code/firmware/body/platformio.ini` | `esp32_full` (default), `esp32_stepper`, `esp32_dc_full`, `esp32_vl53l0x_bench`, `esp32_servo_center_bench`, `esp32dev` | `esp32_full_pulse_reversed_lab`, `esp32_full_interaction_lab`, `esp32_full_haptic_lab`, `esp32_full_shunt_lab`, `esp32_dc_watchdog_lab`, `esp32_dc_integrated_lab` |
| `code/firmware/room_station/platformio.ini` | `xiao_nrf52840_room_bench` (default), `xiao_nrf52840_room_full` | 4× `feather_nrf52840_*` |
| `code/firmware/dock/` | `bench_nano_dock_01..05` (CI builds `bench_nano_dock_01`) | — |

## Guided first-run calibration & setup

Goal: replace manual `*_qualified` attestation flags and per-unit C++ constants with one guided setup flow storing versioned installation measurements (while keeping local safety/watchdog enforcement unchanged):

1. **Power & isolation check (actuators disconnected):** check [Sense socket routing and backfeed](hardware/wiring.md#xiao-external-power-and-sense-sd-j3-acceptance) on the actual revision. An open JP3 leaves the v1.0 signal paths connected. Verify isolated 5 V input, UART power sequencing, 3.3 V I2C pullups and bus levels.
2. **Read-only USB inspect:** run `serial_bench.py --port <PORT> --inspect --samples 10` to verify `MPU6050` `0x68`, all 8 `VL53L0X` presence/validity bits, `MAX17048` SoC/mV, `MCP23017` dock states, bumper continuity, optional-accessory discovery bitmask, and `<1904`-byte status frame.
3. **Floor/front range calibration (WROOM USB only):** measure real surface limits on matte/black/glossy/transparent desk surfaces with catch tray, then stage & commit NVS (50-byte eFuse-MAC-bound record):
   ```text
   calfloor 0 MIN_MM MAX_MM
   calfloor 1 MIN_MM MAX_MM
   calfloor 2 MIN_MM MAX_MM
   calfloor 3 MIN_MM MAX_MM
   calfront NEAR_MM MAX_MM
   calfresh MAX_SAMPLE_AGE_MS
   calcommit
   rearm
   ```
   (`MIN/MAX` 30–1300 mm; freshness 30–200 ms; `calabort` clears staged values. Head UART / Mac cannot calibrate or `rearm`.)
4. **Servo & gripper calibration:** disconnect motors, remove horns, flash `esp32_servo_center_bench`, center lift/grip, install horns, then run `calibrate_jaw_fsr.py` for jaw force thresholds.
5. **Handling, side ranges, IR & dock camera:** run `capture_handling_trials.py` / `calibrate_handling.py`, `capture_side_ranges.py` / `calibrate_side_ranges.py`, `calibrate_terminal_ir.py`, `capture_dock_checkerboard.py` / `calibrate_dock_camera.py`.
6. **Acoustic barge-in & AEC:** run `capture_sense_aec.py` + `estimate_aec_delay.py` + `check_barge_in_trials.py` (changing MAX98357A GAIN, speaker, or enclosure invalidates AEC tuning).
7. **Record outcomes:** log actual measurements in [records/physical-trials.csv](records/physical-trials.csv). Never fabricate physical passes from software checks.
