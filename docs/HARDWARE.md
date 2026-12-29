# Hardware — Unit 1 Specification & Commissioning

**Status:** Physical qualification and purchasing remain **HOLD**. Compile/CI checks never certify power, acoustics, stopping distance, or charging safety.

Canonical source files (preserved untouched):
- Component allocation & pricing cap: [hardware/full-feature-plan.json](hardware/full-feature-plan.json)
- Detailed pin, bus, reset-bias & power wiring: [hardware/wiring.md](hardware/wiring.md)
- Physical measurement ledger: [records/physical-trials.csv](records/physical-trials.csv)
- CAD meshes, STL/3MF, renders & topology reviews: `cad/`

## Unit 1 architecture

| Subsystem | Selected hardware | Key interface & constraints |
| --- | --- | --- |
| **Head** | Seeed Studio **XIAO ESP32S3 Sense** (8 MB flash / 8 MB PSRAM) | Stock camera; onboard PDM mic (`GPIO42` CLK / `GPIO41` DATA, 16 kHz + ESP-SR AFE/AEC); SSD1306 128×64 OLED (`GPIO5/6` I2C1); MAX98357A I2S (`GPIO4/7/8`, 32 kHz, GAIN provisional floating +9 dB); **Challenge `CS20-02P110-04-1X`** 8 Ω/2 W speaker (differential `SPK+/SPK-`, never GND); UART `TX2/RX1` to body; SD slot empty & **J3 isolated**; isolated external 5 V input. |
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
- **Charger:** TI **`BQ24075`** power-path (`50 mΩ`, real pack NTC on `TS`). `MCP73871` and `IP5306` rejected.
- **5 V rail:** **Pololu `#4082` (`S13V30F5`)** buck-boost (pending low-VIN bench qualification). Generic `XL63070`/`TPS63070` clones rejected.
- **Cap & policy:** **$300.00 USD** delivered Unit 1 cap (includes `$13.67` prior Sense spend, dock, and shared station). **No new Adafruit hardware purchases.**

## Active PlatformIO environments

| Project | Kept envs | Removed superseded lab envs |
| --- | --- | --- |
| `code/firmware/body/platformio.ini` | `esp32_full` (default), `esp32_stepper`, `esp32_dc_full`, `esp32_vl53l0x_bench`, `esp32_servo_center_bench`, `esp32dev` | `esp32_full_pulse_reversed_lab`, `esp32_full_interaction_lab`, `esp32_full_haptic_lab`, `esp32_full_shunt_lab`, `esp32_dc_watchdog_lab`, `esp32_dc_integrated_lab` |
| `code/firmware/room_station/platformio.ini` | `xiao_nrf52840_room_bench` (default), `xiao_nrf52840_room_full` | 4× `feather_nrf52840_*` |
| `code/firmware/dock/` | `bench_nano_dock_01..05` (CI builds `bench_nano_dock_01`) | — |

## Guided first-run calibration & setup

Goal: replace manual `*_qualified` attestation flags and per-unit C++ constants with one guided setup flow storing versioned installation measurements (while keeping local safety/watchdog enforcement unchanged):

1. **Power & isolation check (actuators disconnected):** verify Sense SD J3 open, isolated 5 V rail, no signal backfeed across head/body UART (`TX/RX/GND` only during dual-USB bench), 3.3 V I2C pullups and bus levels.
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
