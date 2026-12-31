> **Canonical full five pet wiring allocation:** [complete feature and electrical plan](full-feature-plan.json). The current full `esp32_full` build also sets `DESK_ROBOT_REQUIRE_DOCK_MONITOR=1`: a present, responsive, freshly sampled MCP23017 at expansion bus `0x71`, channel 5, is mandatory. A missing, unresponsive or failed module at boot refuses motor arming; this requirement cannot be waived. A missing module, invalid GPIOA transfer, zero sample sequence, or 500 ms stale reading locally refuses motor arming and stops moving tracks; any single seat switch or charger PGOOD indication also locks out motors. The base `esp32_stepper` profile is for staged tests only. Do not apply 5 V to MCP23017 inputs, and do not energize dock contacts from firmware. This is source code, not measured electrical qualification.

> **Full battery power and actual motor permission:** Both `esp32_full` and `esp32_dc_full` also require `DESK_ROBOT_REQUIRE_FUEL_MONITOR=1`. The MAX17048 at accessory mux `0x71`, channel 4, address `0x36` must provide an independently acquired valid, fresh cell voltage and fuel sequence. Missing, invalid, or 500 ms expired gauge evidence stops guarded movement and latches a fault; clearing a missing/stale gauge latch needs a fresh conversion, whereas guarded motion stops below **3,300 mV or 3% SoC** and clearing a low-battery latch requires **at least 3,350 mV and 5% SoC**, a newer accepted reading, and deliberate local WROOM USB recovery ([battery thresholds](../../code/firmware/body/lib/BodyControl/BatterySafety.h)). An initial arm rejects readings below the stop floor, and the Mac cannot clear either latch with a remote arm. These are software thresholds, not physical qualification.

> **Unqualified stepper cutoff stays OFF:** The default `esp32_full` image sets `DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED=0` because the existing 28BYJ48/ULN2003 rail lacks a measured independent fail-low power cutoff. WROOM status reports `motor_cutoff_unqualified`, `safety.ready=false`, and refuses `arm` even after local rearm. Do not confuse five clear VL53L0X samples with motor authorization. The alternative `esp32_dc_full` source requires an external CD74HC123 motor cutoff and DRV8833 nFAULT evidence, but neither electrical wiring nor loaded cutoff timing is physically qualified. No body drive is approved for desk-edge operation until those measurements exist.


> **DC driver fault capture release gate (DRX-795):** DRV8833 `nFAULT` is active LOW and open drain, routed to MCP23017 address `0x20`, accessory mux `0x71` lane 5, GPB3 (input, internal pullup disabled). Preserve the driver-end 4.7 kΩ pullup to 3.3 V and expander-end 100 kΩ pulldown as unqualified harness candidates; verify the exact carrier, common ground, input thresholds and unplugged LOW state. Never use a 5 V pullup. The existing GPIOB polling and 250 ms freshness interlock latch observed faults, not every physical pulse. [TI DRV8833 SLVSAR1E, sections 6.5 and 7.3.5](https://www.ti.com/lit/ds/symlink/drv8833.pdf) specifies a typical 1.35 ms overcurrent retry period; overcurrent can disable only one bridge, and thermal shutdown can recover automatically. A HIGH sample after recovery is not proof no fault occurred. Before enabling `DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED`, require an independently retained fault indication and fail-low inhibit of both bridges (including CPU halt), with a deliberate local reset and no automatic restart. Scope fault input, retained indication, nSLEEP and both motor outputs during short injected active-LOW pulses between polls, sustained LOW, unplugging, rail sequencing and bus loss, using a motor-disconnected/current-limited fixture. Validate actual pulse capture and stop latency before any restrained loaded trial; do not intentionally short or overheat the motor driver. The existing software latch and CD74HC123 heartbeat alone do not establish this evidence. No new GPIO, latch circuit or component is approved by this note; the DC physical release remains HOLD.


The five-channel profile remains the earlier core WROOM safety foundation. The complete `esp32_full` profile now additionally polls left, right and rear VL53L0X channels 5 to 7, exports read-only freshness/validity, and lets the Mac react to their actual telemetry. This is implemented source but **not** qualified physical hardware. Most optional add-ons still require breakout-specific wiring, driver review, and measured bench acceptance. The 0x71 expansion mux is now quiesced before critical range reads if fitted.

> 2026-11-10 sensor correction: MPU6050 is the preferred six-axis module for the prototype, per the user's new hardware identification. Preserve the photographed BerryIMU as an optional alternative. Firmware probes MPU WHO_AM_I at register 0x75 expecting 0x68; never use BerryIMU register 0x0F for MPU. Both share WROOM GPIO21/22 I2C at 3.3V logic. Verify **this particular breakout**, its VCC regulator and pullups before power. No new GPIO is needed. A second installed IMU makes autodetection ambiguous and blocks motion. The original paragraphs below are historical build guidance and do not override this revision.

# Wiring and power — proposed stepper/sensor revision

Updated 2026-11-06. **Use only the matching profile.** `code/firmware/body/platformio.ini` selects `default_envs = esp32_full` (eight phase outputs, full ranging, dock/fuel monitors, and optional accessories); `esp32_stepper` remains available for staged five-sensor bench tests. Both still refuse to arm without real mounted sensors, measured local calibration, manual USB rearm, and qualified hardware cutoff. Explicit `esp32dev` preserves four DC H-bridge inputs in an actuator-inert legacy compatibility build and must never be connected to this stepper map. This is not physically qualified.

## Proposed WROOM allocation

Check actual ESP32-WROOM-32 development-board labels and exposed pins first.
Avoid flash GPIO6–11, strapping GPIO0/2/5/12/15 and programming UART0 GPIO1/3. GPIO4 is separately reserved by project policy, not an ESP32 strapping pin.

**Actuator reset safety (both exclusive drivetrain profiles):** ESP32 GPIO14 (left ULN2003 IN2) has a weak internal pullup after reset; GPIO13 (left ULN2003 IN1) has a weak pulldown. In addition, GPIO13 (`MTCK`/`TCK`) and GPIO14 (`MTMS`/`TMS`) share ESP32 JTAG dual ownership, so an attached debugger or pre-`setup()` reset state sits outside application pin ownership even though `all_motor_inputs_low()` runs first in `setup()`. **Physically isolate actuator power during JTAG attachment, debug, and programming**; preserve the canonical pin map and independent cutoff HOLD, and do **not** burn eFuses or reassign pins to bypass this check. Other allocated actuator pins may float before setup. See the [Espressif GPIO reset table](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32/schematic-checklist.html) and [Espressif JTAG configuration guidance](https://docs.espressif.com/projects/esp-idf/en/release-v4.4/esp32/api-guides/jtag-debugging/configure-other-jtag.html). Provide verified external LOW bias at each connected driver input (all eight ULN2003 inputs or all four DRV8833 inputs), both servo signal inputs and the DC-only GPIO23 heartbeat when fitted. **Per-profile GPIO23 separation:** on the selected `stepper` profile, GPIO23 is `right_stepper` IN4 (10 actuator bias paths total: 8 ULN2003 + 2 servo); on the `dc` profile, GPIO23 is the CD74HC123 heartbeat trigger (7 actuator bias paths total: 4 DRV8833 + 2 servo + GPIO23). The `GPIO35` 10 kΩ bumper pull-up to 3.3 V is a separate NC safety loop and **must not** substitute for actuator LOW pulldowns; see structured `actuator_reset_bias_profiles` in `docs/hardware/full-feature-plan.json`. A 10 kΩ pulldown is a starting candidate, not an accepted value: check the exact carrier's input thresholds, existing bias, leakage and drive margin. Neither a passive bias nor the software LOW preload substitutes for independently inhibited actuator power before explicit authorization. As part of independent rail cutoff qualification, capture exact-carrier measurements on an isolated, current-limited fixture with wheels unloaded across (1) reset, (2) bootloader, (3) MCU unpowered with driver supply present, and (4) debugger attached / CPU halted — recording logic levels plus rail and coil current with zero commanded coil energization while the cutoff is inactive — alongside EN reset, USB upload/reset, watchdog reset, brownout and unequal rail sequencing. Only after the logic checks pass may isolated, restrained actuator trials establish absence of unintended motion. Keep physical qualification and live mobile release HOLD until these measurements exist.

| WROOM GPIO | Proposed use |
| --- | --- |
| 16 RX / 17 TX | Sense head UART TX / RX, 115200 8N1, 3.3 V; Sense TX2 / RX1, compiled allocation |
| 18 / 19 | Lift / grip MG90S signal (GPIO18 / LEDC4 lift, GPIO19 / LEDC5 jaw; both 50 Hz, 16 bit) |
| 13, 14, 25, 26 | Left ULN2003 IN1–IN4, phase order to verify |
| 27, 32, 33, 23 | Right ULN2003 IN1–IN4, phase order to verify |
| 21 / 22 | Body I²C SDA / SCL to mux upstream |
| No GPIO | Mux active-low RESET passively pulled HIGH to 3.3V, not reserved ESP32 GPIO4 |
| GND | Head, body, sensors and actuator-supply common logic reference |
|34 | Owned Adafruit #1374 AT42QT1010 OUT, powered at 3.3 V with common GND, momentary active-high. Firmware has debounced tap, double tap, hold and local motion stop (`touch_baseline_pending` requires an initial LOW baseline). Because GPIO34 lacks internal pull resistors and [AT42QT1010 datasheet §3.9](https://www.microchip.com/content/dam/mchp/documents/OTH/ProductDocuments/DataSheets/40001946A.pdf#page=13) specifies brief intentional Hi-Z heartbeat/recalibration intervals, loss of OUT, 3.3 V supply, or GND at the head connector cannot be disambiguated by plain bare-pin software alone and must NOT blindly copy the GPIO35 bumper pullup; assign and verify a repeatable connector-loss inhibit/stop state during isolated commissioning while keeping touch, bumper, cliff, and cutoff boundaries separate and retaining physical HOLD |
| 35 / 36 / 39 | GPIO35 is the direct normally closed bumper. GPIO36/39 are now reserved **only** for left/right 38 kHz terminal IR demodulated inputs, with bounded read-only RMT decoder source but no measured receiver timing or approved final docking. Slow reed/PIR move to MCP23017 GPIOB0/B1 on mux 0x71 lane 5. See [dock checks](#dock-and-station) before wiring. |

The conservative output set has 15 pins. Steppers8 + servos2 + UART2 + I²C2
consume 14, so there are not five spare outputs for sensor XSHUT lines. The mux
isolates equal-address sensors rather than trying to assign them all new addresses.
Head display remains on the head bus: never simply join two independent MCU
masters. GPIO34–39 cannot drive outputs and lack internal pullups.

Connect each motor's existing five-pin plug to its correctly matched ULN2003
board; verify coil/common wiring, phase order and 3.3 V input behavior with the
actual parts. The ULN2003 sinks current from the four phases with the motor
common on +5 V. The Adafruit DRV8833 has two MOSFET H-bridges with current
limiting. Adafruit documents a separate unipolar hookup with the motor common
at ground. That option needs a different harness and a check of the phase and
stop behavior with the actual motor. One DRV8833 handles one stepper in this
setup. Keep the two owned ULN2003 boards for robot one's two 28BYJ-48 steppers.
[TI ULN2003A](https://www.ti.com/product/ULN2003A) ·
[Adafruit DRV8833 stepper guide](https://learn.adafruit.com/adafruit-drv8833-dc-stepper-motor-driver-breakout-board/stepper-motor-usage)
Do not modify the steppers to bipolar operation for this build. Pulse timing,
acceleration, loaded speed, stop/hold current and thermal limits need measurements.

## Sensor topology

```text
WROOM GPIO21/22 -> selected MPU6050 0x68/0x69 on the UPSTREAM body I2C bus
  -> TCA9548A RANGE mux 0x70
     CH0 front-left floor VL53L0X 0x29
     CH1 front-right floor VL53L0X 0x29
     CH2 rear-left floor VL53L0X 0x29
     CH3 rear-right floor VL53L0X 0x29
     CH4 front obstacle VL53L0X 0x29
     CH5 left-side VL53L0X 0x29, read-only
     CH6 right-side VL53L0X 0x29, read-only
     CH7 rear obstacle VL53L0X 0x29, read-only
  -> TCA9548A ACCESSORY mux 0x71
     CH0 CAP1188 0x29 default / 0x28 strapped + MAX30102 0x57
     CH1 APDS9960 0x39 + AS5600 nose 0x36
     CH2 ADS1115 force 0x48 (AIN0 belly FSR, AIN1 jaw FSR; single-ended to GND)
     CH3 SHT41 0x44 + BMP280 0x76 (verify breakout)
     CH4 INA226 0x40 + MAX17048 0x36
     CH5 MCP23017 0x20 (GPIOA mandatory dock, GPB0/GPB1 slow reed/PIR,
         GPB2 lab-only haptic edge, GPB3 DC-only nFAULT)
         + PN532 0x24 toy NFC only
     CH6 AS5600 left wheel 0x36
     CH7 AS5600 right wheel 0x36
XIAO -> independent HEAD-owned OLED GPIO5/6 bus; NOT connected to WROOM SDA/SCL
```

The haptic edge drives only the [CD74HC123/AO3400 one-shot bench candidate](full-feature-plan.json).
The AO3400 is obsolete and a substitute remains unqualified. DRV2605L is not allocated
in this harness. Haptic motor power and force calibration remain unqualified.

The earlier ST VL6180X proposal has been superseded by the selected
**VL53L0X**. The current `esp32_full` source scans **eight 0x29
VL53L0X channels** on TCA9548A 0x70: four floor, one forward and
three left/right/rear read-only directions. The first five channels
form the local movement guard; the other three add separate read-only
observations. The topology above lists the entire source allocation. Actual
optical short-range calibration and the mounting geometry are still pending.
Select only one multiplexer lane at a time for reads and configuration. Confirm channel numbering in firmware, module
supply, reset behavior, default mux address and **3.3 V signal pullups**. Generic
boards vary; an IC voltage range does not establish breakout level shifting.
Keep all WROOM signals at 3.3 V. Check SDA and SCL with both muxes off
and each of the sixteen lanes selected separately. At 400 kHz require 20–300 ns
rise, ≤3 mA sink and ≤0.4 V LOW. Check the actual IC marking. The
[SparkFun v1.1 drawing](https://cdn.sparkfun.com/assets/7/2/f/c/6/Qwiic_Mux_Schematic.pdf)
labels U2 PCA9548A and JP4 affects only the upstream pull-ups. The
[listing](https://www.sparkfun.com/sparkfun-qwiic-mux-breakout-8-channel-tca9548a.html)
names TCA9548A. Using [TI's equations](https://www.ti.com/lit/an/slva689/slva689.pdf),
five parallel 4.7 kΩ sets (two upstream, one lane and two assumed carriers)
give 940 Ω and 3.085 mA at 0.4 V. Just two sets with 200 pF give 398 ns rise.
Both cases fail. Inventory fitted resistors, measure each load and verify
reset and bus waveforms before selecting the harness.

### How the cart reaches Pip

Follow each path to its current owner. An implementation link identifies the
interface to exercise. Physical results belong in the [trial record](../records/physical-trials.csv).

| Purpose | Hardware and connection | Software or build evidence |
| --- | --- | --- |
| Speak, listen and see | Sense, built-in PDM mic and camera, OLED, MAX98357A, protected VIN branch, bypasses and 8 Ω speaker | [Head](../../code/firmware/head/sense/desk_robot_sense.cc), [Mac voice](../../code/laptop/src/desk_robot/mac_voice.py), [camera](../../code/laptop/src/desk_robot/pet_camera.py). Verify interruption, echo and actual completion separately. |
| Express and respond to contact | RGB pixel with AHCT buffer, adapter and enable. Head touch is a separate stop input. CAP1188 uses eight leads and insulated foil zones. MAX30102 needs its own opt-in. | [Touch](../../code/firmware/body/lib/ExpansionTouch/ExpansionTouch.cpp), [paw](../../code/firmware/body/lib/PulsePad/PulsePad.cpp), [events](../../code/laptop/src/desk_robot/pet_aux.py). The optical pad reports contact only. |
| Local reflexes and movement | WROOM, 28BYJ-48 pair, ULN2003 pair, bias resistors, bumpers, MPU6050, two muxes and eight optical lanes | [Wheels](../../code/firmware/body/lib/StepperDrive/StepperDrive.cpp), [range service](../../code/firmware/body/lib/TofBus/TofBus.cpp), [guard](../../code/firmware/body/lib/CliffGuard/CliffGuard.cpp). Independent motor cutoff still required. |
| Find and handle objects | Wheel encoders and magnets, two MG90S, bulk capacitor, jaw and belly FSR dividers on ADS1115 | [Localization](../../code/laptop/src/desk_robot/spatial_runtime.py), [grasp](../../code/laptop/src/desk_robot/grasp_feedback.py), [controller](../../code/laptop/src/desk_robot/controller.py). Only a request permits pickup. Rotated objects remain unreliable in simulation. |
| Notice nearby changes | Nose encoder and magnet, APDS9960, SHT41, BMP280, PN532, reed and PIR via expander | [Accessory service](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp) and [brain](../../code/laptop/src/desk_robot/pet_brain.py). Verify each enabled signal from acquisition to a grounded response. |
| Haptic response | FIT0774, switched 3 V supply, MOSFET, one-shot, timing parts, flyback and gate network | [Interlock](../../code/firmware/body/lib/AccessorySensors/HapticPulse.h). Verify uncertain trigger, LOW recovery and actual pulse width. |
| Power and dock | Protected pack, charger, TS, switch, fuse, regulators, INA226 and shunt, MAX17048, adapter, cord, inlet, Nano, dual IR, seats and contacts | [Beacon](../../code/firmware/dock/src/main.cpp), [receivers](../../code/firmware/body/lib/TerminalIr/TerminalIr.cpp), [charge evidence](../../code/laptop/src/desk_robot/dock_evidence.py). A seat indication cannot prove net charging. |
| Understand the room | USB XIAO nRF52840, SCD40, BME688, LD2410C, regulator, power branches and ventilated case | [Station](../../code/firmware/room_station/src/main.cpp) and [Mac](../../code/laptop/src/desk_robot/room_station.py). Reject stale readings. |
| Assemble one unit | Prints, hardware, harnesses, optical openings and dock geometry | [Assembly](../cad/FUSION_ONE_ROBOT_ASSEMBLY.md), [dock fit](../cad/remixes/dock/README.md). Check mounted outlines including cables. |

### Recovering a stuck bus

[TofBus](../../code/firmware/body/lib/TofBus/TofBus.cpp) can clock a transient
SDA hold clear if SCL releases. Even when both lines return high it requires
closed-channel readback on both fitted switches. Recovery supplies no valid
distance. A persistent LOW, failed isolation or repeat fault needs service.

**Operator fixture only, actuator supply physically disconnected throughout.**

1. Stop, disarm and isolate actuator power. Record the last selected address
   and channel, both line levels and both control bytes if readable. Keep a
   stuck SCL or unreadable mux quarantined. Never bypass the stop latch.
2. Check the fitted IC against the [TI TCA9548A](https://www.ti.com/product/TCA9548A)
   or [NXP PCA9548A](https://www.nxp.com/docs/en/data-sheet/PCA9548A.pdf)
   reset specifications. RESET is pulled high and has no WROOM control.
   Leave GPIO4 reserved. On the fixture, observe the actual reset pulse at
   the pin or remove all feeds, including USB and pull-up backfeeds, and
   scope VCC at each mux through its specified power-on reset cycle.
   Resetting WROOM EN alone proves nothing about either mux.
3. Before normal polling resumes, verify released lines and read back
   `0x00` at both `0x70` and `0x71`. If either fails, isolate downstream
   harnesses with power off and repeat the reset check. A fault with the
   harnesses removed implicates the upstream bus, supply or mux.
4. Leave the other mux closed. Select and verify one lane at a time, then
   close it and require both masks zero. Cover channels 0–7 at both addresses.
   Log the first address, lane and load that reproduce the hold. Stop there,
   power down, remove that branch and repeat from reset. Repair the fault.
5. Repeat the sixteen-lane sweep. Confirm transient SDA, persistent SCL
   and failed close readback leave actuators off and stale ranges invalid.
   Require new floor and forward samples, valid calibration, healthy bumper,
   touch, fuel and dock inputs, and the existing watchdog checks. Only a
   deliberate local USB `rearm` may clear the fault. It leaves motion disarmed.
   Keep the independent cutoff and fitted checks in [bring-up](#bring-up-and-stopping).

### Two accessory harnesses

**Lane 3, local ambient change.** The [ES-13522](https://7semi.com/7semi-sht41-temperature-humidity-sensor-tiny-breakout-i2c-qwiic/)
shares 3.3 V, SDA and SCL with the BMP280. Confirm connector pitch and
pin order before choosing a mate. Require a CRC-valid reading at `0x44`.
[The Mac](../../code/laptop/src/desk_robot/pet_aux.py) reports opt-in local
changes. This signal establishes neither presence nor identity.

Breath interaction remains an expansion on hold. Keep the vent open to
ambient air away from warm electronics and direct droplets. With the shell
installed, compare repeated humidity pulses against dry airflow, ordinary
room changes and self-heating. Record response and return to baseline.
Require separation from controls and reject wet or stuck readings until
recovery. [Sensirion §4.9](https://sensirion.com/media/documents/33FD6951/6A7C10A0/HT_DS_Datasheet_SHT4x_V7.3.pdf#page=14)
describes liquid water interrupting the response.

**Lane 5, anonymous tag events.** The [113020006 kit](https://www.seeedstudio.com/Grove-NFC.html)
ships in UART mode. Identify the PCB revision with power disconnected and
follow its [Seeed conversion drawing](https://wiki.seeedstudio.com/Grove_NFC/#hardware-overview).
For v1.0 verify TP1 selects I²C, TP2 goes to SCL and TP3 to SDA, with UART
links open. For v1.1 use its own pad drawing. Stop on an unidentified
revision. Verify continuity before connecting power.

| Grove signal after conversion | Accessory mux `0x71`, channel 5 |
| --- | --- |
| VCC / GND | 3.3 V / common ground |
| SCL / SDA | SC5 / SD5, shared with MCP23017 at `0x20` |

[AccessorySensors](../../code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp)
polls 7-bit `0x24`. No IRQ or reset lead is required or wired. Check for
crossed wires, shorts and backfeed. The kit lists a 200 mm four-wire 24 AWG Grove (2.0 mm pitch)
lead, separate antenna and 120 mm IPX coax. Check the contents once.
Include the mux termination in the harness. Reserve the antenna outline,
connector height, coax bends and strain relief with the shell closed.
The kit dimensions do not determine the installed antenna envelope.
Verify cold startup, a tag presentation, expander seat changes during
polling and lane isolation before accepting fit and coexistence.

Qualify four downward optical footprints beyond the relevant track contact
patch, including pivot sweep, at the final mounting height. One forward beam
covers only a limited obstacle region; it is not side/rear collision protection
or gripper-distance feedback. Use [sensor requirements](https://github.com/hungngodev/desk-robot-remix/blob/c2f33df35d8e65c9e36780b10ea4aeda97039e81/docs/research/2026-11-03-cliff-sensors.md).

The current WROOM source includes MPU6050 and revision-aware optional
BerryIMU raw six-axis drivers, immediate AT42QT1010 touch disarming,
CAP1188 petting and optional sensor telemetry. **None** has passed
physical breakout, mounting or timing tests. MPU6050 is the preferred first build; do not power a second IMU on the
shared bus until its exact revision and chip IDs are confirmed. BMP280 is wired
to accessory mux `0x71` lane 3 while any single selected IMU (MPU6050 default,
or optional historical BerryIMU alternate) sits upstream on GPIO21/22; never
infer `0x71` for BerryIMU, and verify the real chip ID and breakout address. [Archived photo identification](https://github.com/hungngodev/desk-robot-remix/blob/7323a2e477a59699e3b51a78c74e65644c2b40bc/docs/hardware/photo-inventory-2026-11-04.md).
Keep body I2C reads bounded and serialized so floor sensing retains priority.
[The electrical plan](full-feature-plan.json) also covers optional
SenseGPIO9 RGB data with a level buffer; bodyGPIO4 is not spare.

## Head boundary

The [Sense head](../../code/firmware/head/sense/README.md) has a source-level pinned board map
whose latest GitHub Actions compile remains unverified:
OLED5/6, amplifier4/7/8, UARTTX2/RX1, PDM42/41 and stock camera. Old Freenove GPIO1/2 assignments or
video GPIO1/2 I²C instructions are not a Sense allocation. Preserve native USB,
internal camera/mic pins and flash/PSRAM. Check the actual expansion board's
[SD socket paths](#xiao-external-power-and-sense-sd-j3-acceptance) before using
overlapping I2S pins. See [firmware source allocation](../../code/firmware/head/sense/README.md); physical
qualification is still pending, and its SD slot must stay empty/disabled.

[RIO's reference](https://github.com/hungngodev/desk-robot-remix/blob/c2f33df35d8e65c9e36780b10ea4aeda97039e81/docs/research/2026-11-03-sense-realtime-reuse.md) uses speaker
BCLK7/LRC8/DIN9 and amplifier SD44. Those are **not** the compiled allocation
above. Port software/reference handling to one checked map before wiring; do not
mix the two tables or add an SD44 wire to the current build.
The compiled Sense `AUDIO_AMP_SD_MODE_GPIO` is `GPIO_NUM_NC`; no MCU shutdown
or switched amplifier supply is allocated. Digital I2S disable cannot certify
pop-free shutdown, rail isolation or immediate acoustic silence. Sense AEC software reference and urgent PCM flush are in the stacked firmware implementation. No hardware acoustic interruption gate has passed.

**MAX98357A I2S GAIN and acoustic baseline (provisional, NOT physically qualified):**
For the selected digital MAX98357A, plan to leave its GAIN input electrically
floating for the nominal **+9 dB I2S gain**, rather than adopting an unknown
seller's strap. This is a *proposed configuration*, not evidence of what the
actual generic breakout supplies. Before wiring or powering it, inspect the
exact carrier revision, GAIN silkscreen, onboard bias resistors/solder bridges
and the manufacturer schematic; record the measured effective strap and do not
assume an exposed pin is truly floating. The chip also supports +3 dB
(100 kOhm to VDD), +6 dB (VDD), +12 dB (GND), and +15 dB (100 kOhm to GND)
in I2S mode. Do not connect GAIN to an XIAO GPIO or blindly copy another
breakout's solder jumper. Primary source: [Analog Devices MAX98357A](https://www.analog.com/en/products/max98357a.html)
and [MAX98357A/MAX98357B Rev. 16 datasheet](https://www.analog.com/media/en/technical-documentation/data-sheets/MAX98357A-MAX98357B.pdf).

Record the board/strap, regulated input voltage, selected **8 ohm 2 W**
speaker, actual printed cavity/port and mic-to-speaker geometry. Under actual
speech and simultaneous camera/WiFi load, measure clipping, SPL, amplifier and
speaker temperature, reference delay, AEC echo return loss enhancement (ERLE)
and self-speech false VAD. **Changing the GAIN strap, speaker or enclosure
invalidates the previous acoustic tuning**: rerun the 20 audible interruption
trials (at least 19/20 stops within 500 ms and 18/20 recognized new requests)
plus the echo-only trial in [archived audio acceptance](https://github.com/hungngodev/desk-robot-remix/blob/7323a2e477a59699e3b51a78c74e65644c2b40bc/docs/guides/audio-barge-in.md).
Neither the proposed +9 dB gain nor a compiled I2S path clears the physical
A1 acoustic gate or authorizes final assembly.



Initial two-USB head/body test joins **TX, RX and GND only**; keep 5 V rails
separate. Do not flash CoreS3/Freenove firmware onto Sense, or S3 firmware onto
the classic WROOM.

## Power

```text
matched1S cell/holder/pack -> charging + protection + regulated5V output
                           -> rated switch/fuse/distribution
                           -> approved head/WROOM inputs
                           -> separate stepper/servo/audio power branches
all grounds common; data signals remain3.3V
```

Exact cell/pack, protection/charger/output module and current rating remain
unselected. An integrated module may combine functions. Match charge current,
cell/protection/wiring input current and continuous5V output to actual loads;
a marketing peak or charge-current number is not the output rating. Keep the
battery low, retained independently of connectors, with a verified power path.
No new consumer bank is required. The owned unidentified bank is optional bench
stock only until its output/load behavior is verified.

No loaded current, thermal, stability or runtime test has passed. Measure supply
at logic and actuators during combined tracks, servos, Wi-Fi/audio. Capacitors
cannot establish sufficient supply capacity. The1S system needs regulated5V;
a2S system would require an appropriate buck and is outside this direction.

Use rated conductors for actuator power. Owned DuPont ribbons are signal leads,
not the main motor/servo supply. Never run motor/servo current through a board's
3.3 V regulator or from a laptop USB port through the board. Check the actual
MG90S voltage rating. MAX98357 speaker connects across SPK+ and SPK−, **neither
to ground**; use a documented initial MAX98357A GAIN pin left floating (nominal 9 dB) for bench AEC trials, then record the exact delivered carrier strap and measured gain before acceptance. A changed gain or speaker enclosure invalidates prior echo reduction measurements and requires a new calibration and ERLE/double talk test. Validate clipping, long speech temperature and enclosure acoustics for the fixed 8 Ω / 2 W Challenge CS20-02P110-04-1X speaker; 5 V amplifier supply is not yet physically accepted. Insulate brass/cosmetic metal.

The [Adafruit #4090](https://www.adafruit.com/product/4090) breakout is not a
qualified whole-robot high-current distributor. **Do not directly join the
robot's boosted 5 V rail to the XIAO VBUS/5V pin while a laptop USB VBUS is
connected.** Seeed's [XIAO ESP32S3 pin multiplexing guide](https://wiki.seeedstudio.com/xiao_esp32s3_pin_multiplexing/)
requires diode isolation when using the exposed 5V pin as external power input.
The final board revision must have an approved one-way, current-rated power
path or physically exclusive USB versus robot-power connection. A diode
voltage drop and reverse-current behavior must be measured under actual head
WiFi/camera/audio load; do not infer a charger or battery protection function.
Until approved, physically disconnect portable power for USB programming and
disconnect laptop USB before energizing robot power. The matched1S kit needs appropriate charging/protection; never treat Sense
charging or an arbitrary boost board as the complete actuator power system.

### Mobile load and charge budget

**Hold portable power and charging.** Run `python scripts/pip_power.py` from
`code/`. The [model](../../code/scripts/pip_power.py) solves converter demand
and cross-checks it with ngspice when installed. At 3.30 V the software can
still allow motion. The 3.35 V value in [BatterySafety.h](../../code/firmware/body/lib/BodyControl/BatterySafety.h)
is for recovery. Even an ideal converter drawing 15 W at 3.30 V needs 4.545 A,
above the [BQ24075 recommended BAT and OUT limit of 4.5 A](https://www.ti.com/lit/ds/symlink/bq24075.pdf#page=10).
The [Pololu #4082](https://www.pololu.com/product/4082) input range starts at 2.8 V.

Changing one servo target at a time still leaves holding PWM. Screen simultaneous
capture, audio, stepping and two hypothetical holding currents. The 5 V base
before servos is 1.581 A using the following inputs.

- [Sense capture](https://wiki.seeedstudio.com/xiao_esp32s3_getting_started/) at 347 mA,
  [MAX98357A](https://www.analog.com/en/products/max98357a.html) at 217 mA for 1 W
  into 8 Ω at 92% efficiency, assumed body 200 mA and miscellaneous 50 mA.
- Four conducting [50 Ω phases](https://cdn.sparkfun.com/assets/8/e/0/8/e/step-motor-5v-28byj48-datasheet.pdf)
  at nominal resistance and no driver drop draw 400 mA.
- Eight [40 mA VL53L0X peaks](https://www.st.com/resource/en/datasheet/vl53l0x.pdf#page=20)
  plus an assumed 180 mA at 3.3 V draw 367 mA from 5 V at 90% conversion.
  Check sensor inrush against [#2873 startup limiting](https://www.pololu.com/product/2873).

| Pack | Efficiency | Path including shunt | Hold per servo | 5 V load | Converter input | Pack demand |
| --- | --- | --- | --- | --- | --- | --- |
| 3.30 V | 90% | 55 mΩ | 0.20 A | 1.981 A | 3.105 V | 3.545 A |
| 3.30 V | 90% | 55 mΩ | 0.50 A | 2.581 A | 3.041 V | **4.716 A** |
| 3.30 V | 85% | 105 mΩ | 0.50 A | 2.581 A | **2.712 V** | **5.598 A** |

#### Can load scheduling keep this path?

Each row repeats 144 constant-power DC points with camera capture and both
servos holding. Idle audio draws 2.4 mA. Coils off requires zero phase current
and safe stationary support. A stop command alone cannot establish either.
Failures count each point once if demand exceeds 4.5 A or VIN falls below
2.8 V. All four low-VIN cases in the first row also exceed 4.5 A.

| Coils | Speech | Failures | Pack A at 0.50 A per servo¹ | Equal hold ceiling¹ | With 1.75 A output cap² |
| --- | --- | ---: | ---: | ---: | ---: |
| On | On | 18/144 | 5.598 | 0.291 A | 0.084 A |
| On | Idle | 6/144 | 5.019 | 0.398 A | 0.192 A |
| Off | On | 1/144 | 4.545 | 0.491 A | 0.284 A |
| Off | Idle | 0/144 | 4.018 | 0.598 A | 0.392 A |

1. At 3.30 V, 85% and 105 mΩ total series resistance, the 5 V budget is
   2.163 A before margin. Use the smaller of 4.5 A and the current that drops
   VIN to 2.8 V, multiply by loaded VIN and efficiency, then divide by 5 V.
   Subtract the base for that row and split the remainder between two servos.
   The ceilings are algebraic estimates, including values above the sweep.
2. The [#4082 continuous-current curve](https://a.pololu-files.com/picture/0J11559.600.png)
   shows roughly 1.75 A at 2.8 V in room-temperature still air. Apply this
   flat cap as a sensitivity check only. The last row still needs **1.966 A
   at 5 V from 2.878 V** at the highest hold setting. If sustained, this
   implies 1.70 W lost along the path plus 1.73 W in the converter. At
   0.30 A per servo the load falls to 1.566 A and clears both screens.
   Verify sustained output at actual VIN, enclosure temperature and airflow.

**Would a higher cell voltage or lower volume suffice?** No. The extra
144 points in [pip_power.py](../../code/scripts/pip_power.py) use a
hypothetical 3.50 V source. The rows below keep capture, all eight rangers
and the coils on at 85% converter efficiency and 105 mΩ total path resistance.
The speaker figures are electrical output assumptions. A volume setting
does not establish a power limit.

| Speaker W | Grip A | Lift A | 5 V load A | Converter VIN | Pack A |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0.25 | 0.20 | 0.05 | 1.668 | 3.176 V | 3.08979 |
| 0.25 | 0.50 | 0.40 | 2.318 | 3.027 V | **4.50455** |
| Idle | 0.50 | 0.50 | 2.366 | 3.015 V | **4.61573** |
| 1.00 | 0.50 | 0.50 | 2.581 | 2.962 V | **5.12627** |

The second row exceeds the 4.5 A bound before rounding. The first clears
the DC screens only. With the separate actuator branch below, 3.50 V at
full load still draws 5.021 A through 65 mΩ of shared path. Logic VIN
falls from 2.831 V at 95 mΩ to 2.795 V at 100 mΩ. A higher operating
threshold alone cannot qualify either circuit.

Closing a mux disconnects its bus lines. Each [ranger](../../code/firmware/body/lib/TofBus/TofBus.cpp)
continues converting. If conversions used the full 33 ms budget one at a
time, five critical and three side sensors would require
`5 × 33/200 + 3 × 33/351 = 1.107` seconds per second to meet their
[freshness limits](../../code/firmware/body/include/TofWireLimits.h), before
bus overhead. [Scan order](../../code/firmware/body/lib/TofBus/RangeScanOrder.h)
already skips side polls after half a critical window. Count every powered
sensor until a different schedule proves both freshness and current.

**Check the charger separately.** [TI SLUS810N §9.3.4.2](https://www.ti.com/lit/ds/symlink/bq24075.pdf#page=24)
describes BAT-to-OUT short detection and retries even without an input supply.
[§8.5](https://www.ti.com/lit/ds/symlink/bq24075.pdf#page=12) lists 200–300 mV
in supplement mode and a typical 250 µs deglitch time. Screening sustained
BAT-to-OUT drop below 200 mV requires **under 44.4 mΩ inside the IC at 4.5 A**
or under 49.77 mΩ at 4.018 A. Measure that pin differential separately from
the shunt, harness and cell. The published 50 mV typical, 100 mV maximum
drop at 1 A with BAT above 3 V and IN at 0 V cannot establish the high-current
drop or battery-only trip margin.

**Full overlap requires a redesign** if 0.50 A per servo is reachable.
At 3.30 V and 85%, even zero resistance requires 4.60 A. At 90% only
25.22 mΩ total fits 4.5 A. Hypothetical complete 5 A and 6 A paths at 85%
allow at most 52.69 and 92.21 mΩ respectively before margin. The latter
hits the 2.8 V floor first. Both require a converter supporting 2.581 A
at the loaded input. A 5 A pack protector alone leaves the BQ limit in place.
Before release, verify the full cell-to-load path, temperatures, inrush,
stall, reverse paths, brownout and independent cutoff. Any scheduling must
preserve holding force and remain effective on stalls, crashes and resets.

For the [INA226](https://www.ti.com/lit/ds/symlink/ina226.pdf#page=31), review
a single Kelvin-sensed 5 mΩ shunt between the protected pack and BAT, IN+
toward BAT to make charging positive. At 4.5 A the drop is 22.5 mV and loss
101 mW. Keep current conversion disabled pending a rated carrier, fuse
coordination, both-polarity calibration and thermal review. Verify the actual
pack temperature window, 103AT-2 attachment, TS open and short response,
charge current and termination on a suitable fixture.

### Split supply study

The [cart comparison](pip-cart.md#what-a-split-power-supply-and-the-remaining-electronics-could-cost)
prices an alternative to the undersized single path. It requires a new layout.
Do not attach it to the existing harness. After common pack protection and
current sensing, model BQ24075 and #4082 serving logic and audio, plus
a separate actuator branch with independent fail-low isolation upstream of
[Pololu #4012](https://www.pololu.com/product/4012). Its disabled output can
still pass battery voltage. An enable pin alone cannot isolate motors.

Run `python scripts/pip_power.py` from `code/` with ngspice. The DC model
uses 3.30 V at the cell, 85% efficiency, 65 mΩ on the logic branch and
55 mΩ on the actuator branch. The 5 V loads are 1.181 A for logic with
speech and 1.400 A for coils and two 0.50 A servo holds. Vary the common
resistance of cell, protection, contacts, shunt and wire together.

| Common mΩ | Logic VIN | Actuator VIN | Total pack current |
| ---: | ---: | ---: | ---: |
| 50 | 2.880 V | 2.879 V | 5.273 A |
| 60 | 2.816 V | 2.816 V | 5.392 A |
| 65 | 2.783 V | 2.783 V | 5.456 A |
| 105 | 2.473 V | 2.472 V | 6.141 A |

At 65 mΩ the logic input falls below the [2.8 V minimum](https://www.pololu.com/product/4082).
Below-limit rows show the demand the model tries to sustain. They cannot
predict actual converter output. Even at 50 mΩ the shared path exceeds 5 A.
Check each branch against its actual current curve, startup and stall
transients, heating, cutoff and reverse paths before choosing a layout.

The [P1830R](https://www.keeppower.com.cn/products_detail.php?id=563)
comparison requires a deeper tray, holder, protected leads and bonded sensor.
Check actual cell limits against the [TI temperature window](https://www.ti.com/lit/ds/symlink/bq24075.pdf#page=29).
The nominal 103AT-2 window spans 0–50 °C. TI's passive network can widen it only.
A narrower range needs independent inhibition including tolerance, sensor
fault and loss-of-power handling. The [reference board](https://burariweb.info/electronic-work/bq24075-development-board.html)
needs a real TS connection, timer and fail-disabled charging review. Its IC
price omits these changes. Never assume a fixed resistor senses temperature.

### Dock and station

Program the [QRC-0673](https://qualityrcparts.com/product/nano-v3-0-development-board-atmega328p-ch340g-usb-c-5v-16mhz-for-arduino-ide-single/)
with the [Nano target](../../code/firmware/dock/platformio.ini) and dock input disconnected.
Use the station USB-C data cable. Check the 5 V, 16 MHz ATmega328P marking,
header orientation, bootloader and USB power isolation before fitting.
Nano D3 drives only the two IR driver inputs. The 3 A adapter also supplies
the beacon. Only the independently limited, normally off dock path may feed
BQ IN. Leave exposed contacts dead during misalignment, removal, resets and
wire faults. An open NC seat circuit on MCP23017 GPA0 or GPA1 can be a broken
wire. Require separate positive seating validation. GPA2 and GPA3 read
active-low PGOOD and CHG with 3.3 V pull-ups. Neither signal proves positive
net charge. [TI §9.3.6](https://www.ti.com/lit/ds/symlink/bq24075.pdf#page=29)
specifies that CHG stays low during a temperature fault. With both seats
and PGOOD present, a zero-current sample must still reset the
[charging dwell](../../code/laptop/src/desk_robot/dock_evidence.py).

With actuators off, 4.7 V at OUT and 90% conversion, capture and
speech draw 1.396 A of a 1.5 A input budget before losses. At a 1.3 A limit
this leaves a 96 mA deficit. Using 140 mA average camera and 2.4 mA idle
amplifier gives about 603 mA headroom at 1.5 A.

For a tolerance check only, [TI Eq. 1](https://www.ti.com/lit/ds/symlink/bq24075.pdf#page=21)
and [§8.5](https://www.ti.com/lit/ds/symlink/bq24075.pdf#page=12) give
ILIM = K/R in resistor mode. With K = 1500–1720 A·Ω in the 0.5–1.5 A band,
1.18 kΩ ±1% gives 1.259–1.472 A. At the low limit the following headroom
remains before charger consumption, wiring, thermal regulation or charging.

| OUT and conversion | Capture + speech | Capture + idle amp | Average camera + idle amp |
| --- | ---: | ---: | ---: |
| 4.7 V, 90% | −137 mA | +117 mA | +361 mA |
| 4.3 V, 85% | −357 mA | −63 mA | +220 mA |

4.3 V is the typical threshold for reducing charge current. Neither OUT
voltage is assured. Even an exact resistor keeping peak ILIM at 1.5 A gives
at most 1.308 A at minimum K, short of 1.396 A. Test a reduced-load dock
mode through capture peaks and measure signed battery current, termination
and temperature before accepting any setting.

Keep the USB room station separate. Use XIAO nRF52840 D4/D5 for I²C and
D6 TX / D7 RX crossed to LD2410C RX / TX at 3.3 V. Configure a factory
256000 baud module to [115200 before use](../../code/firmware/room_station/README.md). Match the
[firmware](../../code/firmware/room_station/src/main.cpp) default 115200 8N1.
Provide a separate >200 mA 5 V radar branch. The [station budget](full-feature-plan.json)
allows 205 mA for SCD40 and 12 mA for BME688. The [ES-12170](https://7semi.com/bme688-environmental-sensor-nano-breakout-qwiic/)
uses the existing alternate address 0x76 at 3.3 V. Check the Qwiic cable, combined
line pull-ups and 0x01 variant ID at commissioning. At 5.2 V the external
3.3 V LDO loses about 0.412 W at 217 mA and 0.95 W at 500 mA. Verify
simultaneous VBUS capacity, cable drop, enclosure heating and resets.

## XIAO external power and Sense SD J3 acceptance

Do this with **no Li-ion pack connected, no dock contact energized, tracks
lifted, and the MAX98357A/speaker output disconnected**. A qualified person
should select and verify the current-rated XIAO external 5V isolation path
against the actual shipped Sense revision, rather than soldering a guessed
diode or tying USB and the robot boost together.

1. With supplies absent, identify the expansion revision and compare the
   [Seeed instructions](https://wiki.seeedstudio.com/xiao_esp32s3_sense_filesystem/)
   with its schematic. On [v1.0, lower right](https://files.seeedstudio.com/wiki/SeeedStudio-XIAO-ESP32S3/res/XIAO_ESP32S3_ExpBoard_v1.0_SCH.pdf)
   JP3 disconnects only the SD pull-up supply. VDD remains connected and
   GPIO7/8/9 still reach the socket through R2/R1/R3 (22 Ω each). Record
   continuity of each socket path and the pull-up supply. Keep SD disabled,
   physically block insertion and require a reviewed isolation design and
   waveform checks before using the overlapping signals. Opening J3 alone
   cannot satisfy the isolation receipt.
2. With only the isolated and current-limited **bench** supply connected to
   the approved robot 5V input, record XIAO input voltage and polarity under
   idle, camera, WiFi, OLED and a qualified dummy load for the amplifier branch. Do not attach a laptop USB
   cable or a cell. If the output browns out or the chosen diode exceeds
   its continuous/thermal ratings, reject this path.
3. Remove that supply, attach **USB alone**, and confirm normal programming.
   Measure the disconnected robot-side input with a high-impedance meter:
   there must be no unintended backfeed capable of energizing actuators,
   unprotected charge contacts or the external boost converter.
4. Only if the selected power-path design specifically permits both inputs,
   repeat with both current-limited sources, verify reverse current, diode
   temperature and correct source switching under worst-case head load.
   Otherwise enforce a mechanically exclusive USB versus portable supply
   mode and label it on the enclosure. Never extrapolate this bench result
   to a protected battery, charger or dock acceptance.

The external supply diode does not isolate the signal harness. A powered
UART transmitter or I2S/RGB signal can feed an unpowered receiver through
its input protection network. With power absent, disconnect signal harnesses
before independently powering either board for USB programming unless the
actual installed interface has qualified partial-power-down isolation or
a hardware interlock. Do not rely on firmware pin modes, a common ground,
or an open J3 as proof of power-domain isolation.

For the installed harness receipt, a qualified reviewer must verify each
applicable UART direction (Sense GPIO2 to WROOM RX16 and WROOM TX17 to
Sense GPIO1), I2S GPIO4/7/8, OLED pullups, and any fitted RGB buffer.
Include separate head-only and body-only power trials, including reset
and power transitions, with actuators and charge contacts disabled. Do not
connect an unqualified driven signal to an unpowered board to perform a
trial. Establish a safe fixture and manufacturer-specific off-domain
voltage and injection-current limits before testing. Capture maximum
unpowered-rail voltage and injection current in both directions and reject
any unintended off-domain energization. Record the actual harness revision,
J3 continuity capture, empty SD slot, GPIO isolation capture, and reviewed
limit reference in the existing XIAO power gate receipt. The receipt's six
separate phase counts include head-only and body-only trials in addition
to USB attach/detach, cold start and loaded servo start.

Log instrument model, board revision, unloaded/loaded voltages,
reverse current or verified absence of conductive backfeed, photos
and source-to-connector continuity in the physical trial record.
Neither a successful ESP-IDF build nor an unmodified STL establishes
these physical facts. The machine receipt keeps
`sense_sd_j3_isolation_verified` and
`sense_vbus_power_path_verified` false until reviewed evidence exists.

## DC cutoff fixture

Only for the optional DRV8833. The [stock DC build](../../code/firmware/body/platformio.ini)
holds GPIO23 LOW and refuses wheel drive. On Pip's stepper build GPIO23
drives the right motor's fourth input. Keep the two harnesses separate.

1. Disconnect the battery, dock, motors, servos and haptic load. With power
   off, separate the WROOM GPIO23 lead from the timer input. Verify isolation.
   Use current-limited fixture supplies and the carrier's specified levels.
   Hold all four bridge inputs LOW. Keep the WROOM off the pulse source.
2. Scope the controller side of GPIO23 separately during DC boot and disarm.
   Verify there are no rising edges or active motor outputs. Power down and
   disconnect the controller before connecting the independent generator.
   There is no network or arm command in this test.
3. Confirm [CD74HC123 channel 2](https://www.ti.com/lit/ds/symlink/cd74hc123.pdf#page=2)
   is wired for positive edges on B with A LOW. Hold B LOW when releasing
   reset. Check the exact carrier for an enable pull-up or strap. Probe B,
   noninverted Q and [DRV8833 nSLEEP](https://www.ti.com/lit/ds/symlink/drv8833.pdf#page=11)
   at the driver. Q alone controls nSLEEP. Require both LOW at idle.
4. Set a local stop and finite burst deadline on the generator before enabling
   its output. Apply one edge at B, then a bounded train with 15 ms between
   transitions. Check Q and nSLEEP rise, retrigger and return LOW after the
   last rising edge. Stop locally and separately test burst expiry. Repeat
   with the trigger frozen HIGH, frozen LOW and disconnected. Verify the
   driver returns to high impedance without a controller action.
5. Record the longest and shortest cutoffs from the last rising edge, supply,
   timing parts and scope traces. [MotorHeartbeat](../../code/firmware/body/lib/BodyControl/MotorHeartbeat.h)
   trips at 45 ms per **transition**. Two 44 ms intervals can put rising
   edges 88 ms apart. Check that case and compare the worst cutoff to the
   independently established stopping budget. Never infer a hardware timeout
   from the software timer or reuse the haptic timing network by assumption.

Keep motion disabled if the timing window is unknown, reset produces a pulse,
the driver stays awake or the source keeps running after stop. This fixture
can qualify the isolated interface only. CPU stall, loaded stopping and the
stepper rail cutoff remain separate [physical checks](https://github.com/hungngodev/desk-robot-remix/issues/171).

## Bring-up and stopping

1. Keep tracks off the surface; remove servo horns/loads. Verify supplies,
   grounds and driver mapping before enabling any output.
2. Keep the stock stepper image disarmed. Before any powered coil test, require
   a verified independent stepper rail cutoff, local guards and an approved
   restrained test setup. Only then check both directions, ramp and bounded stop.
3. Center unloaded positional servos one at a time with the USB-only
   `esp32_servo_center_bench` and motor harness disconnected. Power off before
   fitting horns. Keep the communication watchdog active for later travel tests.
4. Connect/calibrate sensors on a supported flat surface. Missing/invalid/stale
   readings, bus faults and cliffs must latch a local motor stop in every mode.
5. Measure stopping/latency and full sensor coverage with a tether/catch tray;
   recover explicitly after faults. Ordinary arm does not clear a latch; only
   local USB rearm with healthy fresh readings does, and it leaves motion disarmed. Never blindly reverse away from an edge.
6. Test Sense screen/camera/PDM/audio separately, then UART, then the integrated
   load. Require independent cutoff and verified stopping margins before
   contained low-speed movement or pickup trials.

Existing 500 ms watchdog and 250 ms pulse bounds remain independent protections;
cliff checks must meet measured clearance deadlines locally. Stop should hold
servo targets without dropping payload; explicit disarm/power-off can release
servos, so support the object first. Stepper coil hold/coast policy must be
qualified for stopping distance, current and heat. No unprotected tabletop trial.

## 2026-11-09 HTML research reconciliation

The separate `ESP32 Deskpet Ideas.html` is not an as-built wiring diagram. It
incorrectly directs the optional GY-MAX30102 heartbeat pad to Sense GPIO41/42:
these are **the onboard PDM microphone data and clock**, not spare I2C pins.
The optional MAX30102 must instead be reviewed on the WROOM body I2C
GPIO21 SDA / GPIO22 SCL, as shown in the [sensor topology](#sensor-topology)
and [electrical plan](full-feature-plan.json). Do **not** wire
it until the actual purple breakout has been identified and its regulator,
level shifting, pullups and voltage limits are verified. The reported quantity
of about five remains an unconfirmed inventory claim, not an approved BOM line.
See [Seeed's Sense pin allocation](https://wiki.seeedstudio.com/xiao_esp32s3_pin_multiplexing/)
and [the MAX30102 datasheet](https://www.analog.com/en/products/max30102.html).

ST marks the earlier VL6180X obsolete and out of production. The currently
selected low-cost range component is a genuine **VL53L0X chip on an inexpensive
generic GY-530 compatible I2C carrier**. The critical body source and host
fake already use the pinned MIT Pololu VL53L0X 1.3.1 startup library; there
is no reason to buy expensive VL53L4CD boards. A real single-carrier trial
on matte, black, reflective and transparent desktop surfaces at the actual
mounting height is still needed before authorizing many units.
No optical timing, stopping margin or material support is physically
qualified. [Historical evidence](https://github.com/hungngodev/desk-robot-remix/blob/c2f33df35d8e65c9e36780b10ea4aeda97039e81/docs/research/2026-11-09-html-verification.md).

## Five-channel sensor integration and measured local USB calibration

The current esp32_stepper target selects the cheap **VL53L0X** driver for all five critical range sensors, using pinned MIT Pololu vl53l0x-arduino v1.3.1 for initialization and bounded nonblocking Wire register reads for the local guard. The full esp32_full target adds three read-only directions. The exact generic carrier and measured local stop/edge optical margin remain unqualified. Prior premium VL53L4CD and obsolete VL6180X recommendations are explicitly NOT current purchases.

WROOM GPIO21 SDA and GPIO22 SCL connect to TCA9548A range mux 0x70. Channels 0 through 3 are independent downward corners and channel 4 is forward obstacle; channels 5 through 7 are read-only side and rear measurements. Each inexpensive generic VL53L0X GY-530 compatible I2C module uses 0x29 behind its isolated mux lane. Power only from a verified 3.3V compatible module supply and a 3.3V I2C SDA/SCL bus; do NOT assume a generic board's VIN pin, on-board regulators, pullups or XSHUT logic have Pololu #3692 electrical behavior. Verify the ACTUAL purchased PCB schematic, pin labels, pullups, dimensions and 30 to 80 mm desk range before powering a full system. Keep TCA9548A RESET tied high appropriately at 3.3V, not to reserved GPIO4. Previous Pololu #3692 carrier voltage notes are historical, not instructions for generic GY-530 boards.

Local measured calibration commands are accepted only on the WROOM programming USB Serial. They are rejected over the head UART or Mac network service. **The values below must come from a real measured rig**, actual black/glossy/transparent surfaces and loaded stopping/scan latency with a catch tray:

    calfloor 0 MIN_MM MAX_MM
    calfloor 1 MIN_MM MAX_MM
    calfloor 2 MIN_MM MAX_MM
    calfloor 3 MIN_MM MAX_MM
    calfront NEAR_MM MAX_MM
    calfresh MAX_SAMPLE_AGE_MS
    calcommit
    rearm

Limits range 30..1300 mm; freshness is 30..200 ms. All four floor, front and
freshness settings must be staged before the atomic commit; `calabort` clears
the stage. The body saves a versioned checksummed calibration in NVS, leaves
motors disarmed, and requires five fresh measurements plus a new direct USB
rearm before motion.

Production NVS stores the 50-byte WROOM eFuse-MAC-bound record. An earlier
40-byte v1 blob fails the length check and boots unconfigured. Upgraded units
require a one-time local USB physical recalibration (`calfloor`, `calfront`,
`calfresh`, `calcommit`). Reboot and recovering I2C never resume old motion.
Any stale, invalid or out-of-range sensor or bus fault latches stop. Measure
real lead and stopping margin before putting tracks on a desk.

Pinned Pololu VL53L0X v1.3.1 handles sensor startup. Its readRangeContinuousMillimeters() waits for data-ready, so local critical sampling instead checks VL53L0X register 0x13 readiness once, reads result at 0x14, validates status and distance, then clears 0x0B. Wire is configured for a 10 ms timeout per I2C transaction, not per complete sensor poll or control-loop iteration; the separate Pololu startup timeout remains 80 ms. Real timeout, surface reflectance and loaded desk-edge stop measurements are still mandatory; this software code is NOT physical safety signoff.

## Five read-only range diagnostics

The WROOM `status` response exposes five raw measurements through the existing
Sense UART bridge and authenticated Mac `Head.status()`; no second server,
motor command, new I2C transaction or calibration privilege is needed.

The `ranges.mm` array is indexed 0 through 4 (four downward corners and
one forward channel). `ranges.age_ms` is each last sample's elapsed age in
WROOM monotonic milliseconds. `ranges.present_mask` and
`ranges.valid_mask` are five-bit integers, with bit 0 for channel 0 and
bit 4 for channel 4. A zero distance accompanied by a cleared presence bit
means **missing**, not a measurement of zero clearance. A raw distance with a
cleared valid bit is **invalid**, even if the number looks plausible.
The existing `safety.ready`, `safety.fault` and fault sensor remain
authoritative for movement. Raw ranges are for diagnosing wiring, actual
sensor geometry and calibration on the catch tray, never for bypassing a stop.

Missing readings and a bus reset clear all presence flags; calibration
replacement invalidates prior readings. Until the physical sensors and
floor samples are qualified, no valid mask or visually reasonable reading
authorizes motion. Native tests verify all five arrays, reset handling and
bounded JSON responses; neither the Mac nor model gains local USB rearm rights.

## Direct USB bringup for the owned boards

Reuse `code/scripts/serial_bench.py` rather than creating a second serial
console or independently controlling the actuators through a model. On a
**stationary, disconnected motor stand or catch tray** with the correct
3.3 V sensor wiring, run from the `code/` directory:

```sh
uv run --extra dev python scripts/serial_bench.py --port /dev/ttyUSB0 --inspect --samples 10
```

Substitute the real WROOM USB port. This command issues only ten `status`
reads, reports each raw five-channel distance, age and validity, the body
fault and the BerryIMU WHO_AM_I identity, and **never** arms, calibrates, rearms,
flashes or moves a robot. It does not call software output a measured physical
pass. Validate wiring, power rails and board ID against the actual breakout,
and measure the four corner optical heights and forward obstacle detection on
the intended surfaces. When I2C is absent, the board reports missing, not safe.

After the **real** local `calfloor` / `calfront` / `calfresh` / `calcommit`
sequence has been measured and saved through WROOM USB, a trained operator
may use a separate supervised, contained rig test such as:

```sh
uv run --extra dev python scripts/serial_bench.py --port /dev/ttyUSB0 --command "grip 95" --local-rearm
```

The explicit `--local-rearm` flag exists because opening a WROOM serial
port can reset it, and reboot deliberately leaves the local safety latch
disarmed. It asks the actual body over **local USB only** to clear a fault;
the body rejects this request if measured calibration or any fresh sensor is
unhealthy. This flag is not available via Sense, HTTP, Mac AI tools or a
background pet. The operator must already have qualified the physical
hardware on a catch tray. Remove servo horns/loads for initial tests.

In the normal Mac runtime, an operator permit and the actual bounded job
both perform a fresh read-only safety preflight through the existing Sense
HTTP status and WROOM UART. Five present/valid/still-recent ToF readings,
no touch, clear guard, correct robot identity, expected stepper backend and
disarmed state are required. This is additional software refusal, **never**
proof that the physical stop margin, IMU attitude safety or supply is qualified.


## Optional historical BerryIMU six-axis alternate bringup

MPU6050 / GY-521 on upstream GPIO21/GPIO22 is the selected default single IMU;
use this section only if explicitly evaluating an already owned BerryIMU as an
unpowered or bench-isolated **optional historical alternate** (never mount or
power both IMUs together). Connect its verified **3.3V compatible** supply,
SDA and SCL on body GPIO21 and GPIO22 upstream of the TCA9548A. Do not infer
VCC pin ordering from another revision, assume 5V tolerance or attach it to
a downstream mux port (`0x70`/`0x71`). The firmware reuses the existing boot-time
WHO_AM_I probe and only initializes the selected single IMU's matching registers.
The same status and USB inspection path reports raw acceleration, raw gyro and
age with an explicit validity bit, not interpreted tilt or an optical cliff
clearance. Keep actuators unloaded during board identification and measure the
real axis orientation before considering tilt or held interlock thresholds.
A valid raw IMU sample never substitutes for any missing VL53L0X corner.


The physical WROOM profile also refuses a motion `arm` without fresh supported
IMU six-axis samples (MPU6050 default, or the selected optional alternate). It
stops/disarms if those samples become stale or invalid during a drive, without
releasing a held payload intentionally.
The Mac's authenticated permit preflight checks the same data. Neither this
heartbeat nor the existing five optical channels replaces the pending,
measured tilt/held acceptance trials. The read-only USB inspection may show
valid raw counts while the robot is still unqualified for operation.


## November 10 reserved optional sensor bus and digital inputs

Source reviewed against the WROOM pin budget, Bosch BMP280 register map,
InvenSense MPU6050 RM-MPU-6000A and Adafruit AT42QT1010 breakout:

| Input or bus | Purpose and current ownership | Real electrical gate |
| --- | --- | --- |
| GPIO21 SDA / GPIO22 SCL, TCA9548A upstream | Preferred MPU6050 at 0x68 or 0x69; one selected IMU | Real MPU WHO_AM_I register 0x75 gives 0x68; 3.3 V logic, not a second Wire instance |
| RANGE mux 0x70 channels 0 through 4 | Four actual cliff footprints and front VL53L0X | Distinct mux lanes, device 0x29, floor calibration and stopping distance |
| RANGE mux 0x70 channels 5 through 7 | Three actual read-only left, right and rear VL53L0X | Existing firmware source acquires these in esp32_full; no local reverse/turn movement permission |
| ACCESSORY mux 0x71 channels 0 through 7 | CAP/paw, gesture/nose, force, SHT41/BMP280, power gauges, MCP dock/PN532, wheel angles | See complete channel list above and source checked generated harness; chip IDs, breakout VCC and I2C pullups remain unqualified |
| GPIO34 | Required active HIGH AT42QT1010 head pad | 3.3 V power and output, explicit OUT/VDD/GND connector-open inhibit (respecting datasheet §3.9 Hi-Z heartbeat without copying GPIO35 bias blindly), and through-case physical false-touch trials |
| GPIO35, build flag DESK_ROBOT_ENABLE_BUMPER | Required in both full body profiles: two normally closed bumpers wired in series, direct raw local trip | External 3.3 V pullup is mandatory on this input-only pin; normally closed contacts hold GPIO35 LOW, opening either switch or unplugging a lead produces the active HIGH trip. A floating or unpowered input cannot prove continuity. Verify real switch release, disconnection and collision stopping with motors disconnected before physical release |
| MCP23017 GPIOB0, build flag DESK_ROBOT_ENABLE_REED | Slow read-only magnetic costume accessory reed closure | Source polls BANK=0 GPIOB 0x13, active LOW, 3.3 V pullup, actual dwell and magnet interference need measurement |
| MCP23017 GPIOB1, build flag DESK_ROBOT_ENABLE_PIR | Slow read-only PIR motion output | Source polls same expander byte, active HIGH; measured 3.3 V output, pulse dwell and external bias needed; not person recognition |
| WROOM GPIO36 and GPIO39 reserved | Two independent demodulated left/right terminal beacon inputs | **Source NEC/RMT decoder implemented, but NO physical receiver qualification or movement authority.** External bias, ESP32 RTC/ADC glitch erratum, actual interrupts/RMT version and optical baffles must be checked |

The optional reed/PIR event reports remain disabled by compile flags until
each actual MCP23017 input is wired and qualified. The bumper remains direct,
with an independently latched local motor stop. GPIO34 through GPIO39 have
no internal pull resistors and are not interchangeable with the expander. Do not plug an anonymous PIR 5 V logic output into the ESP32;
use a qualified level converter when required. A reed contact near the motors
may trigger from their magnetic fields. The BMP280 can add atmospheric pressure
and temperature *only* if its existing vendor driver is selected and tested on
the actual hardware. Its address may conflict with an optional Berry pressure
chip if someone wires both upstream: keep BMP280 on ACCESSORY mux 0x71 channel 3. No extra I2C
sampling may starve five-channel floor polling. None of this bypasses WROOM
local guard, MPU heartbeat or one-use operator permit. Use the [first-unit plan](full-feature-plan.json) for the flexible delivered target.


### Inspect extra sensor and MPU wiring without arming motors

With a qualified and physically disconnected motor supply, run the existing
`code/scripts/serial_bench.py --port <actual-WROOM-USB-port> --inspect` on
the WROOM USB serial interface. The inspection now exposes MPU6050 (family4)
raw six-axis data and the `optional_inputs` enabled bit mask, bumper/reed/PIR
levels and rising counters. It reports false physical qualification even when
values are fresh. GPIO35 is enabled in both full guarded body profiles, but GPIO36/39 remain dock IR receiver inputs until each
has measured voltage levels, hardware pull resistors and a real enclosure mount.
An active bumper also blocks the tool's *eligibility diagnostic* for a local
rearm; only actual physical calibration and the separate direct USB command can
clear the WROOM safety latch. No web or model endpoint gets that authority.


## Source-verified bounded WROOM status size

The original body reply array 752B and Sense bridge UART read cap 768B were dangerously tight after adding eight touch zones, optional event counters and future telemetry. A valid long-lived robot with several 32-bit event counters approaching 10 digits could return an `ERR status response_too_long`, hiding health diagnostics. The current integrated source uses a WROOM reply buffer of **1904 bytes** (`BodyControl.h` `kReplyCapacity`), a Sense UART line cap of **1920 bytes** (`robot_bridge.cc` `kMaxReply`, inside the 2048-byte UART RX ring), and the local USB inspector's matching **1920-byte** read bound (`body_setup.py` `USB_REPLY_CAPACITY`). Those caps retain strict malformed-frame rejection and a buffer for the CRLF terminator. Earlier 1100/1152/1536/1664 byte documentation assumptions became stale after IMU, setup, and dock diagnostics grew. The body still uses a fixed allocation and never emits a truncated JSON status as healthy. This change **does not** increase model motor permissions or alter local cliff fault handling. It is verified by the existing compiler and native tests, not yet a physical UART trace.
