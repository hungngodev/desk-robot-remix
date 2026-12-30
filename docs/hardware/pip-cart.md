# Pip · first-unit shopping review

**Purchasing HOLD** · One robot, one dock and one shared station. Flexible delivered target **$300.00** (USD).

**$270.89 accounted for** = $257.22 in 52 listing lines + $13.67 prior spend including Sense. This is **$29.11 below target** before 20 open rows, shipping, sales tax, duties, fees and any other prior receipts.

Listings are dated price observations. Recheck stock, exact options, seller minima and checkout totals. Unpriced rows can overlap quoted components. Quote only the missing material or work. No order, fit or power approval follows from this sheet.

[Feature and code map](wiring.md#how-the-cart-reaches-pip) · [Source plan](full-feature-plan.json) · [Stock and payment evidence](https://github.com/hungngodev/desk-robot-remix/blob/7323a2e477a59699e3b51a78c74e65644c2b40bc/docs/hardware/fleet-inventory.json) · [Assembly holds and cheaper alternatives](../HARDWARE.md#first-unit-shopping)

From `code/`, run `uv run --no-sync python scripts/pip_cart.py` to regenerate. Use `--checkout-template` to regenerate the private JSON worksheet. For an alternative basket, use the same `--substitute ROLE` arguments when generating and checking the worksheet. Repeat the argument for each substitution. For pack listings, `order_quantity` counts packs. Multiply by `units_per_order` to check the number of pieces. Once the open rows are resolved, match each seller’s SKU, pack size, order quantity and line total to the plan, then enter ISO dates and all charges as USD strings (including `0.00`). Exclude already listed receipts from `other_prior_usd`. Use `--checkout /private/path.json` locally. Keep addresses and receipts out of Git.

## Compare checkout totals

The same lines grouped by store, before shipping and tax. Count each line once.

| Store | Lines | USD |
| --- | ---: | ---: |
| 7semi.com | 5 | $57.28 |
| aliexpress.com | 2 | $14.55 |
| dfrobot.com | 2 | $7.70 |
| digikey.com | 20 | $46.66 |
| electropeak.com | 5 | $16.34 |
| hlktech.net | 1 | $2.46 |
| lcsc.com | 5 | $3.49 |
| pololu.com | 2 | $23.90 |
| qualityrcparts.com | 1 | $8.49 |
| seeedstudio.com | 2 | $26.49 |
| sparkfun.com | 4 | $22.90 |
| superstitionhobbies.com | 1 | $1.99 |
| trcelectronics.com | 2 | $24.97 |

## Lower-cost listings pending review

These are price comparisons. Check the exact variant before switching. Compare shipping and tax for the whole order, including a separate range sample shipment if needed.

| Replacement role | Listing | USD | Check before substitution |
| --- | --- | ---: | --- |
| `fsr` | [RobotShop 34-00015](https://www.robotshop.com/products/interlink-electronics-circular-fsr-short-34-00015) · 2 × $7.30 · 2026-12-30 | $14.60 | Same 34-00015 solder tabs. Switch only if the extra delivered charges are below the saving. |
| `dock_ir_beacon_controller` | [ElectroPeak ARD-01-052](https://electropeak.com/nano-ch340g-arduino-usb-type-c-interface) · 1 × $2.15 · 2026-12-30 | $2.15 | The USB-C listing identifies ATmega328P and CH340G but omits clock and logic voltage. Verify 16 MHz and 5 V before substitution. |

| Substitutions | Sellers | Items and prior spend | Change before delivery |
| --- | ---: | ---: | ---: |
| Original | 13 | $270.89 | — |
| fsr | 14 | $266.79 | $4.10 saved |
| dock_ir_beacon_controller | 12 | $264.55 | $6.34 saved |
| fsr + dock_ir_beacon_controller | 13 | $260.45 | $10.44 saved |

Any saving disappears if extra delivered charges reach that amount.

## Pip · $146.53 listed

| Part | Need | Listing, order size and observation date | USD |
| --- | ---: | --- | ---: |
| MPU6050 GY521 compatible six axis breakout | 1 | [ElectroPeak SEN-03-004](https://electropeak.com/gyro-accelerometer-gy521-mpu6050) · 1 × $1.94 · 2026-12-29 | $1.94 |
| VL53L0X GY-530 double-hole carrier candidate TENSTAR CJVL53L0XV2 | 8 | [TENSTAR ROBOT CJVL53L0XV2](https://www.aliexpress.com/item/1005008660297436.html) · 4 × 2-pack @ $2.99 · 2026-12-04 | $11.96 |
| TCA9548A 8 channel 3.3V compatible I2C multiplexer | 2 | [SparkFun BOB-16784](https://www.sparkfun.com/sparkfun-qwiic-mux-breakout-8-channel-tca9548a.html) · 2 × $6.95 · 2026-12-29 | $13.90 |
| MAX98357A I2S mono amplifier | 1 | [TENSTAR ROBOT MAX98357A-BGA](https://www.aliexpress.com/item/1005008660121858.html) · 1 × 3-pack @ $2.59 · 2026-12-04 | $2.59 |
| Challenge Electronics CS20-02P110-04-1X 8 ohm 2 watt 20 x 16 mm speaker | 1 | [Challenge Electronics CS20-02P110-04-1X](https://www.digikey.com/en/products/detail/challenge-electronics/CS20-02P110-04-1X/30407069) · 1 × $3.24 · 2026-12-29 | $3.24 |
| CAP1188 8 zone capacitive touch breakout | 1 | [ElectroPeak SEN-25-020](https://electropeak.com/cap1188-capacitive-touch-module) · 1 × $6.95 · 2026-12-29 | $6.95 |
| CAP1188 electrode leads, 23 cm F/F before trimming, one per zone | 8 | [DFRobot FIT0030](https://www.dfrobot.com/product-356.html) · 1 × 10-pack @ $1.80 · 2026-12-29 | $1.80 |
| Conductive adhesive copper foil, 5 mm by 50 ft roll | 1 | [SparkFun PRT-13827](https://www.sparkfun.com/copper-tape-conductive-adhesive-5mm-50ft.html) · 1 × $6.25 · 2026-12-29 | $6.25 |
| Polyimide backing, BEST 12 mm × 33 m × 0.06 mm roll | 1 | [BEST C165257](https://www.lcsc.com/product-detail/C165257.html) · [1 × $1.0647](https://www.lcsc.com/category/1731.html) · 2026-12-29 | $1.06 |
| APDS9960 gesture proximity color light module | 1 | [ElectroPeak SEN-24-027](https://electropeak.com/apds-9960-infrared-gesture-sensor-module) · 1 × $2.25 · 2026-12-29 | $2.25 |
| FSR402 type force sensing resistor | 2 | [Interlink Electronics 34-00015](https://www.digikey.com/en/products/detail/interlink-electronics/34-00015/5416350) · 2 × $9.35 · 2026-12-29 | $18.70 |
| ADS1115 4 channel ADC breakout | 1 | [ElectroPeak COM-05-045](https://electropeak.com/ads1115-16-bit-adc-4-channel-programmable-gain-amplifier-b00soy52cu) · 1 × $1.96 · 2026-12-29 | $1.96 |
| Single diffused WS2812B RGB pixel | 1 | [SparkFun BOB-13282](https://www.sparkfun.com/sparkfun-rgb-led-breakout-ws2812b.html) · 1 × $1.50 · 2026-12-29 | $1.50 |
| 74AHCT1G125 RGB buffer (bare IC) | 1 | [Texas Instruments SN74AHCT1G125DBVR](https://www.lcsc.com/product-detail/C7484.html) · [5 × $0.1272](https://www.lcsc.com/product-image/C7484.html) · 2026-12-29 | $0.64 |
| SOT-23-5 adapter for the RGB buffer, bare PCB | 1 | [SparkFun BOB-00717](https://www.sparkfun.com/sparkfun-sot23-to-dip-adapter.html) · 1 × $1.25 · 2026-12-29 | $1.25 |
| AS5600 magnetic rotary angle breakout | 3 | [ElectroPeak SEN-23-011](https://electropeak.com/as5600-12bit-magnetic-encoder-induction-angle-measurement-sensor-module) · 3 × $1.08 · 2026-12-29 | $3.24 |
| 5 mOhm shunt, 2512, 1%, 2 W | 1 | [Vishay WSL25125L000FEA18](https://www.lcsc.com/product-detail/C844694.html) · 1 × $0.52 · 2026-12-29 | $0.52 |
| MAX17048 single cell fuel gauge | 1 | [7Semi BO-10143](https://7semi.com/max17048-lipoly-liion-fuel-gauge-mini-breakout/) · 1 × $4.70 · 2026-12-29 | $4.70 |
| Dedicated regulated 3.3V expansion sensor supply | 1 | [Pololu 2873](https://www.pololu.com/product/2873) · 1 × $5.95 · 2026-12-29 | $5.95 |
| MAX98357A VIN branch, one keyed mating pair with 20 AWG leads for the shared #4082 rail | 1 | [Superstition Hobbies SSH094](https://superstitionhobbies.com/products/ssh094-jst-2pin-male-female-plug-connector) · 1 × $1.99 · 2026-12-29 | $1.99 |
| 470 uF, 10 V servo bulk capacitor | 1 | [Panasonic EEU-FR1A471](https://www.digikey.com/en/products/detail/panasonic-electronic-components/EEU-FR1A471/9921021) · 1 × $0.71 · 2026-12-29 | $0.71 |
| 1N5817 Schottky for head isolation review | 1 | [Diotec 1N5817](https://www.digikey.com/en/products/detail/diotec-semiconductor/1N5817/22599051) · 1 × $0.30 · 2026-12-29 | $0.30 |
| 10 kOhm 5% bias resistors (10 actuator, 1 bumper, 1 haptic) | 12 | [Stackpole CF14JT10K0](https://www.digikey.com/en/products/detail/stackpole-electronics-inc/CF14JT10K0/1741265) · 12 × $0.0270 · 2026-12-29 | $0.32 |
| 100 nF X7R 0805 (one each for amp, timer and RGB buffer) | 3 | [Yageo CC0805KRX7R9BB104](https://www.digikey.com/en/products/detail/yageo/CC0805KRX7R9BB104/302874) · 3 × $0.18 · 2026-12-29 | $0.54 |
| 10 uF X7R 16 V 1206 for amplifier | 1 | [Samsung CL31B106KOHNNNE](https://www.digikey.com/en/products/detail/samsung-electro-mechanics/CL31B106KOHNNNE/3886740) · 1 × $0.26 · 2026-12-29 | $0.26 |
| Normally closed micro bumper switch | 2 | [Aratas (formerly Omron Components) D2F-01L3](https://www.digikey.com/en/products/detail/omron-electronics-inc-emc-div/D2F-01L3/368448) · 2 × $2.35 · 2026-12-29 | $4.70 |
| SHT41 opt-in local ambient change, breath interaction on hold | 1 | [7Semi ES-13522](https://7semi.com/7semi-sht41-temperature-humidity-sensor-tiny-breakout-i2c-qwiic/) · 1 × $3.20 · 2026-12-29 | $3.20 |
| Grove PN532, convert UART to four-wire 3.3 V I2C polling on lane 5 at 0x24, no IRQ or reset lead | 1 | [Seeed Studio 113020006](https://www.seeedstudio.com/Grove-NFC.html) · 1 × $16.50 · 2026-12-29 | $16.50 |
| MCP23017 16 channel I2C GPIO expander | 1 | [DFRobot DFR0626](https://www.dfrobot.com/product-2002.html) · 1 × $5.90 · 2026-12-29 | $5.90 |
| Hardware one-shot, 16-pin DIP | 1 | [TI CD74HC123E](https://www.digikey.com/en/products/detail/texas-instruments/CD74HC123E/376825) · 1 × $0.99 · 2026-12-29 | $0.99 |
| 180 kOhm 1% timing resistor | 1 | [Yageo MFR-25FBF52-180K](https://www.digikey.com/en/products/detail/yageo/MFR-25FBF52-180K/9138057) · 1 × $0.10 · 2026-12-29 | $0.10 |
| 1 uF film timing capacitor | 1 | [KEMET R82DC4100DQ60J](https://www.digikey.com/en/products/detail/kemet/R82DC4100DQ60J/1930801) · 1 × $0.66 · 2026-12-29 | $0.66 |
| 100 kOhm gate pulldown | 1 | [Stackpole CF14JT100K](https://www.digikey.com/en/products/detail/stackpole-electronics-inc/CF14JT100K/1741263) · 1 × $0.10 · 2026-12-29 | $0.10 |
| 220 Ohm gate series resistor | 1 | [Stackpole CF14JT220R](https://www.digikey.com/en/products/detail/stackpole-electronics-inc/CF14JT220R/1741346) · 1 × $0.10 · 2026-12-29 | $0.10 |
| 1N4148 flyback diode for pulse-current review | 1 | [SMC 1N4148](https://www.digikey.com/en/products/detail/smc-diode-solutions/1N4148/6022448) · 1 × $0.13 · 2026-12-29 | $0.13 |
| 38 kHz dock IR receiver for individual directional baffle | 2 | [Vishay TSOP38438](https://www.digikey.com/en/products/detail/vishay-semiconductor-opto-division/TSOP38438/4073478) · 2 × $0.84 · 2026-12-29 | $1.68 |
| 5V switching regulator | 1 | [Pololu 4082](https://www.pololu.com/product/4082) · 1 × $17.95 · 2026-12-29 | $17.95 |

## Dock · $44.19 listed

| Part | Need | Listing, order size and observation date | USD |
| --- | ---: | --- | ---: |
| Independent powered 38 kHz classic NEC dock beacon controller and programmable board | 1 | [Quality RC Parts QRC-0673](https://qualityrcparts.com/product/nano-v3-0-development-board-atmega328p-ch340g-usb-c-5v-16mhz-for-arduino-ide-single/) · 1 × $8.49 · 2026-12-29 | $8.49 |
| 940 nm 38 kHz dock IR emitter (bare LED) | 2 | [Vishay TSAL6200](https://www.lcsc.com/product-detail/C55528.html) · [5 × $0.1758](https://www.lcsc.com/product-image/C55528.html) · 2026-12-29 | $0.88 |
| Two independent NC seat inputs, separate from both bumpers | 2 | [Aratas D2F-01L3](https://www.digikey.com/en/products/detail/aratas-formerly-omron-components/D2F-01L3/368448) · 2 × $2.35 · 2026-12-29 | $4.70 |
| Recessed input and return spring pins, 2 A each, 60 gf at mid travel | 2 | [Mill-Max 0906-3-15-20-75-14-11-0](https://www.digikey.com/en/products/detail/mill-max-manufacturing-corp/0906-3-15-20-75-14-11-0/1147051) · 2 × $0.90 · 2026-12-29 | $1.80 |
| Robot-side SMT contact targets, 0.093 inch diameter | 2 | [Mill-Max 1593-2-57-15-00-00-03-0](https://www.digikey.com/en/products/detail/mill-max-manufacturing-corp/1593-2-57-15-00-00-03-0/12323677) · 2 × $0.67 · 2026-12-29 | $1.34 |
| Independent rated 5V dock adapter | 1 | [MEAN WELL GST18A05-P1J](https://www.trcelectronics.com/products/mean-well-gst18a05-p1j) · 1 × $18.07 · 2026-12-29 | $18.07 |
| Grounded NEMA 5-15P to IEC320-C13 mains cord (per powered dock) | 1 | [TRC Electronics TRC-C13-03-3-NA](https://www.trcelectronics.com/collections/ac-power-cords/products/ac-cord-trc-c13-03-3-na) · 1 × $6.90 · 2026-12-29 | $6.90 |
| 2.1 x 5.5 mm 8 A right-angle PCB jack | 1 | [Same Sky PJ-063AH](https://www.digikey.com/en/products/detail/same-sky-formerly-cui-devices/PJ-063AH/2161208) · 1 × $1.62 · 2026-12-29 | $1.62 |
| IR emitter driver (bare MOSFET) | 2 | [Alpha & Omega Semiconductor AO3400A](https://www.lcsc.com/product-detail/C20917.html) · [5 × $0.0788](https://www.lcsc.com/product-image/C20917.html) · 2026-12-29 | $0.39 |

## Station · $66.50 listed

| Part | Need | Listing, order size and observation date | USD |
| --- | ---: | --- | ---: |
| SCD40 real CO2 | 1 | [7Semi ES-12129-v1](https://7semi.com/7semi-scd40-co2-temperature-and-humidity-sensor-breakout-mini/) · 1 × $33.00 · 2026-12-29 | $33.00 |
| BME688 VOC gas and ambient | 1 | [7Semi ES-12170](https://7semi.com/bme688-environmental-sensor-nano-breakout-qwiic/) · 1 × $14.86 · 2026-12-29 | $14.86 |
| LD2410C mmWave presence module | 1 | [Hi-Link HLK-LD2410C](https://www.hlktech.net/index.php?id=1095) · 1 × $2.46 · 2026-12-29 | $2.46 |
| Station controller with timestamped USB serial protocol, Seeed Studio XIAO nRF52840 (XIAO BLE) | 1 | [Seeed Studio 102010448](https://www.seeedstudio.com/Seeed-XIAO-BLE-nRF52840-p-5201.html) · 1 × $9.99 · 2026-12-29 | $9.99 |
| External >=500 mA 3.3 V regulator off USB 5 V (for SCD40/BME688) | 1 | [7Semi BO-10156](https://7semi.com/7semi-ap7361c-ldo-5v-input-to-fixed-3-3v-output/) · 1 × $1.52 · 2026-12-29 | $1.52 |
| 1 m USB-C to USB-C data cable for the station (check spares first) | 1 | [Amphenol 10165794-Z0100YBLF](https://www.digikey.com/en/products/detail/amphenol-icc-fci/10165794-Z0100YBLF/22527932) · 1 × $4.67 · 2026-12-29 | $4.67 |

## Missing prices and recounts

| Scope | Item | Need | Action |
| --- | --- | ---: | --- |
| Pip | MG90S positional servo | 2 | Recount, 1 documented. Recount both positional units. [Metal MTR-06-003-M](https://electropeak.com/towerpro-mg90s-9g-metal-gear-servo) is $1.79 per missing unit. Check case, horn and travel. |
| Pip | MAX30102 optical heartbeat paw pad breakout | 1 | Recount, 0 documented. Recount first. [SEN-22-005](https://electropeak.com/max30102-blood-oxygen-wrist-heart-rate-pulse-detection-sensor-module-compatible-with-uno-r3-stm32) is $1.25 but its 3.3 V minimum exceeds the 3.201 V rail minimum. Do not order for this rail. |
| Pip | 3.3 V FSR resistance-divider assembly (belly AIN0) | 1 | Quote solder-tab termination, strain relief and a measuring resistor. Calibrate 3.3 V AIN0 separately. Existing bias resistors are allocated. |
| Pip | 3.3 V FSR resistance-divider assembly (jaw AIN1) | 1 | Quote a second solder-tab termination, strain relief and a jaw measuring resistor. Calibrate 3.3 V AIN1 independently. |
| Pip | RGB buffer mounting and enable wiring | 1 | Quote assembly and default-disabled OE control. Adapter and third 100 nF capacitor listed separately. |
| Pip | INA226 current monitor | 1 | Quote the rated carrier and Kelvin routing. Shunt listed separately. |
| Pip | Matched protected rechargeable 1S power assembly with charge and load sharing | 1 | Review integrator quote. Deduct included pack, charger, regulator and gauge lines. |
| Pip | Rated switch, fuse, power leads, JST style keyed connectors, decoupling | 1 | Quote remaining wiring, fuse, switch and independent fail-low cutoff. Exclude the listed amplifier lead pair. |
| Pip | MAX98357A VIN branch overcurrent protection | 1 | Include a coordinated branch fuse or limiter with the power harness. |
| Pip | Amplifier bypass mounting and layout (capacitors listed separately) | 1 | Include mounting for the listed 100 nF and 10 uF capacitors with the harness. |
| Pip | AO3400 haptic driver with CD74HC123 hardware one-shot, flyback and pulldown | 1 | Replace obsolete AO3400 after review. Quote carrier and switched supply. |
| Dock | Keyed charging contacts and alignment switch set | 1 | Price carrier, shrouds, keying, independent seat validation and normally off current-limited interlock. Verify target overlap, travel, seating force and contact drop. |
| Dock | Printed docking cradle, printed camera marker and 5V charging input | 1 | Quote cradle, optical baffles, marker and retention hardware with the prints. |
| Pip | Filament, printed chassis/head/gripper mounts, fasteners, inserts, insulated harness | 1 | Slice the chassis, head, gripper and both brackets. Quote hardware, filament and harness net of stock. Include fabrication, termination and strain relief for eight touch pads. Exclude the listed leads and tapes. |
| Station | Room station power branch decoupling, terminals and >200 mA 5 V VBUS wiring for LD2410C | 1 | Price radar wiring on a separate >200 mA VBUS branch, terminals and bypass parts. Verify USB and LDO thermal budget. |
| Station | Ventilated stationary USB enclosure | 1 | Slice vented case with robot prints. Check sensor airflow and temperature bias. |
| Pip | BQ24075 power path with real TS input and no duplicate gauge | 1 | Quote the carrier with pack TS, CHG and PGOOD, thermal review and input limiting. Include both 3.3 V status pull-ups unless already fitted. The 20 bias resistors in the comparison are allocated elsewhere. |
| Pip | Protected 1S pack with connected NTC | 1 | Quote a protected 4.2 V 1S pouch, bonded 103AT-2 with keyed temperature lead and mating termination, and rated keyed 22 AWG or thicker power leads. Require a finished drawing within 86 x 35 x 14 mm, >=5 A continuous PCM and matching cell limits. |
| Dock | DC harness, strain relief and inlet mounting (jack listed separately) | 1 | Quote inlet mounting, leads and strain relief. Check insertion and polarity. Adapter, jack and cord are listed. |
| Dock | Driver carrier, gate resistor, pulldown, LED current limiting and connector | 2 | Two sets of gate, pulldown and LED resistors with carrier and connectors. Include both receiver bias circuits on the robot harness. |

## Reported, paid or bundled

| Item | Need | Action |
| --- | ---: | --- |
| XIAO ESP32S3 Sense camera + microphone | 1 | Paid, inspect delivery |
| ESP32 WROOM32 development board | 1 | Reuse 1, inspect |
| GME12864-11 SSD1306 0.96 inch OLED | 1 | Reuse 1, inspect |
| 28BYJ48 5V stepper motor | 2 | Reuse 2, inspect |
| ULN2003 driver for 28BYJ48 | 2 | Reuse 2, inspect |
| Adafruit #1374 (P1374) AT42QT1010 momentary head touch | 1 | Reuse 1, inspect |
| Diametric AS5600 compatible magnets | 3 | Included in SEN-23-011 pricing. Check diametric field, gap and fit. |
| KY-025-style reed comparator | 1 | Reuse 1, inspect |
| PIR SB00622A-2-V1.3 motion sensor | 1 | Reuse 1, inspect |
| Adafruit BMP280 pressure and temperature breakout (reuse only) | 1 | Reuse 1, inspect |
| DFRobot FIT0774 3 V coin vibration motor | 1 | Reuse 1, inspect |

## What a split power supply and the remaining electronics could cost

Design comparison only. These **do not enter checkout**. The cylinder requires a different enclosure. [Power calculations and limits](wiring.md#split-supply-study) explain why neither power layout is ready. The shared lots replace entire listed lines where indicated. Allow five AO3400A devices for two IR switches, one haptic switch, one candidate RGB enable and a spare.

| Part | Order × USD | Added USD | Allocation |
| --- | ---: | ---: | --- |
| AO3400A | [Alpha & Omega Semiconductor AO3400A](https://www.lcsc.com/product-detail/C20917.html) · [5 × $0.0788](https://www.lcsc.com/product-image/C20917.html) · 2026-12-29 | $0.00 | Shared lot after crediting the dock order |
| [KeepPower P1830R](https://illumn.com/batteries/18650/18650-keeppower-3000mah-samsung-inr18650-30q-protected-high-discharge-button-top.html) | 1 × $9.99 | $9.99 | Protected cylinder, requires a deeper shell and a qualified holder |
| [103AT-2](https://www.digikey.com/en/products/detail/semitec-usa-corp/103AT-2/16579059) | 1 × $0.68 | $0.68 | Require bonded assembly and a separate keyed TS lead and termination. The two XT30U contacts are power only. |
| [BQ24075RGTR](https://www.lcsc.com/product-image/C15464.html) | 1 × $1.029 | $1.03 | Logic power path IC only, carrier and TS circuit required |
| [TMP390A2DRLR](https://www.digikey.com/en/products/detail/texas-instruments/TMP390A2DRLR/10434748) | 1 × $0.86 | $0.86 | Independent temperature cutout IC, no passives or fail-safe circuit included |
| [Pololu 4012](https://www.pololu.com/product/4012) | 1 × $9.95 | $9.95 | Dedicated actuator boost, external isolation required |
| [TPS259470LRPWR](https://www.digikey.com/en/products/detail/texas-instruments/TPS259470LRPWR/14124014) | 1 × $1.72 | $1.72 | Actuator branch protection IC only |
| [XT30U-F](https://www.lcsc.com/product-image/C99102.html) | 5 × $0.2081 | $1.04 | Pack side, five-piece minimum |
| [XT30U-M](https://www.lcsc.com/product-image/C99101.html) | 5 × $0.231 | $1.16 | Controller side, five-piece minimum |
| [CAB-01-088-18AWG](https://electropeak.com/18awg-sillicone-wire-0-5m-black-0-5m-red) | 1 × $0.45 | $0.45 | Power pair, 0.5 m each color |
| [INA226AIDGSR](https://www.digikey.com/en/products/detail/texas-instruments/INA226AIDGSR/2687236) | 1 × $3.19 | $3.19 | Cut tape, IC only. Use the listed 5 mΩ shunt once on a rated carrier |
| [ELC-10-009](https://electropeak.com/double-sided-universal-board-3x7cm) | 5 × $0.24 | $1.20 | Five signal boards shared by IR, station and accessories |
| [ELC-09-024](https://electropeak.com/catalog/product/view/id/6970/s/sot23-3-to-dip-3-pin-adapter-breakout-board/category/241/) | 50 × $0.02 | $1.00 | SOT-23 adapters, minimum lot shared by dock and accessories |
| [Pololu 2491](https://www.pololu.com/product/2491/specs) | 1 × $3.55 | $3.55 | Four terminals for two emitters, radar and regulator |
| [CAB-01-088-20AWG](https://electropeak.com/20awg-sillicone-wire-0-5m-black-0-5m-red) | 1 × $0.27 | $0.27 | 0.5 m each color for dock, emitters and station. Check cut lengths |
| [FIT0343](https://www.dfrobot.com/product-1026.html) | 1 × $0.60 | $0.60 | 50 cable ties. Separate strain retention required |
| [CF14JT1K00](https://www.digikey.com/en/products/detail/stackpole-electronics-inc/CF14JT1K00/1741314) | 2 × $0.10 | $0.20 | Two IR gates |
| [CF14JT220R](https://www.digikey.com/en/products/detail/stackpole-electronics-inc/CF14JT220R/1741346) | 10 × $0.027 | $0.17 | Haptic, IR emitter and receiver circuits (replaces $0.10) |
| [CF14JT10K0](https://www.digikey.com/en/products/detail/stackpole-electronics-inc/CF14JT10K0/1741265) | 20 × $0.027 | $0.22 | Twelve existing biases, four IR and four RGB (replaces $0.32) |
| [CC0805KRX7R9BB104](https://www.lcsc.com/product-image/C49678.html) | 50 × $0.0166 | $0.29 | LCSC C49678 lot for existing bypasses, both receivers and radar (replaces $0.54) |
| [PRT-17912](https://www.sparkfun.com/flexible-qwiic-cable-breadboard-jumper-4-pin.html) | 1 × $1.95 | $1.95 | BME688 lead if absent from kit |
| [MFR-25FTE52-47K](https://www.digikey.com/en/products/detail/yageo/MFR-25FTE52-47K/9140226) | 2 × $0.10 | $0.20 | One test divider per belly and jaw channel. Check contact area |
| [MCP1700-3002E/TO](https://www.digikey.com/en/products/detail/microchip-technology/MCP1700-3002E-TO/651116) | 1 × $0.50 | $0.50 | Haptic 3 V supply, check stall load and heat |
| [CL31B106KOHNNNE](https://www.digikey.com/en/products/detail/samsung-electro-mechanics/CL31B106KOHNNNE/3886740) | 3 × $0.26 | $0.52 | Amplifier plus regulator input and output (replaces $0.26) |
| [1551V4WH](https://www.digikey.com/en/products/detail/hammond-manufacturing/1551V4WH/9991609) | 1 × $3.62 | $3.62 | Vented case only. Requires board adapter, mounting hardware and RF review |

**$315.25 before delivery** including $44.36 of changes and the recorded prior payment. This design is $15.25 over the target at this stage.

This comparison assumes the servo and paw inventory suffices. Still missing are carrier fabrication, pack assembly and holder, protection and cutoff circuits, fasteners, prints, the dock interlock, remaining harness work and delivered charges. The total is a partial estimate.


## Excluded from this order

- Deferred · Capacitive soil probe
- Deferred · NFC game tags and magnets
- Deferred · AMG8833 thermal array
- Alternate · N20 100:1 MP 6V motor alternative
- Alternate · DRV8833 dual H bridge alternative
