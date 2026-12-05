# Third-party notices

The [root MIT license](LICENSE) covers original integration code only.
The authoritative source and reuse inventory is [docs/ATTRIBUTION.md](docs/ATTRIBUTION.md).
Do not apply the root MIT grant to upstream software, model weights, CAD,
fonts, or other assets.

- [Pinned upstream revisions](code/upstream-lock.json).
- [VerdureBuddyRover MIT](docs/licenses/VerdureBuddyRover-MIT.txt).
- [Xiaozhi device MIT](docs/licenses/xiaozhi-esp32-MIT.txt).
- [Xiaozhi server MIT](docs/licenses/xiaozhi-esp32-server-MIT.txt).
- Stackchan-agent: [MIT license](docs/licenses/Stackchan-agent-MIT.txt),
  [pinned upstream Behavior.hpp](https://github.com/botamochi6277/stackchan-agent/blob/bfb98fb8bdb4f8ecc4b7c1c4f9bc90ee5227e613/include/Behavior.hpp)
  and [adapted HSM with retained notice](code/firmware/head/overlay/stackchan_behavior.hpp).
- [Body firmware notices](code/firmware/body/THIRD_PARTY_NOTICES.md), including
  [Seeed PN532 BSD-3-Clause](docs/licenses/Seeed-PN532-BSD-3-Clause.txt).
- [Original CAD source records](docs/cad/originals/) and
  [mechanical remixes](docs/cad/remixes/README.md).

## Revision-specific distribution boundaries

- ESP-SR: the pinned Xiaozhi device manifest selects
  `espressif/esp-sr ==2.4.7`. The [version-specific ESPRESSIF MIT license](https://components.espressif.com/components/espressif/esp-sr/versions/2.4.7/license)
  restricts use to Espressif products; it is not unrestricted MIT.
  Retain the actual component notice with firmware distributions. Review the
  packaged models and [wake-word trademark restrictions](https://components.espressif.com/components/espressif/esp-sr/versions/2.4.7/readme)
  separately. The resolved component archive and model inventory have not
  been independently audited here; do not infer clearance for non-Espressif
  targets or commercial use of third-party wake words.
- Pololu VL53L0X: release `1.3.1` resolved to
  `9f3773cb48d4e4e844d689cfc529a06f96d1d264` at the November 25 audit.
  Its [exact upstream notice](https://github.com/pololu/vl53l0x-arduino/blob/9f3773cb48d4e4e844d689cfc529a06f96d1d264/LICENSE.txt)
  contains both Pololu MIT and STMicroelectronics BSD-3-Clause terms.
  The complete text is retained in the body firmware notices above.
- Room station mmWave presence library (`ncmreynolds/ld2410` `v0.2.2`,
  pinned in `code/firmware/room_station/platformio.ini`): licensed under
  [GNU LGPL-2.1](docs/licenses/ld2410-LGPL-2.1.txt)
  ([exact upstream license](https://github.com/ncmreynolds/ld2410/blob/9e202ad6f2340bc79ee0dd802e1ef58b0ae2cfa2/LICENSE)).
  For statically linked room-station firmware, Section 6(a) is one compliance
  route: distribute the applicable notices and license, complete corresponding
  library source including modifications, and application object code and/or
  source plus the materials needed to relink against a modified library.
  Distribution terms must permit modification for the recipient's own use
  and reverse engineering to debug such modifications. Other Section 6 routes
  require their own verification; a notice or upstream link alone is insufficient.
  Binary distribution remains on HOLD until the linked dependency inventory,
  source and relinking package are verified for the chosen distribution method
  (or a compatible replacement driver is qualified), with legal review as needed.
- SMARS: [original chassis](docs/cad/originals/smars/source.json),
  [stepper remix](docs/cad/originals/smars-stepper/source.json) and
  [forklift](docs/cad/originals/forklift/source.json) retain recorded
  CC BY-NC-SA 4.0 terms or ancestry. These are separate mechanical assets,
  not MIT firmware; the repository as a whole is **not NC-free**.
  Commercial release remains on hold until rights are resolved or
  independently licensed replacement geometry is qualified.

Room station: the [toolchain lock](code/toolchain-lock.json) records the four
commit-pinned direct drivers, the twelve historically resolved transitive
library versions, and revision-specific upstream notice sources for all sixteen,
including the Bosch BME68x notice. CI installs the exact locked registry versions
before compilation and rejects resolved library inventory drift. Registry
archive bytes and the full binary redistribution bundle are not yet verified;
retain the actual notices and satisfy the LGPL obligations before distribution.

The selected XIAO station target additionally pins Seeed's
[Apache-2.0 PlatformIO platform](https://github.com/Seeed-Studio/platform-seeedboards/blob/b791542c0c85ba67ba434df11d0612fe92fe0a2d/LICENSE)
and [LGPL-2.1-or-later nRF52 Arduino core](https://github.com/Seeed-Studio/Adafruit_nRF52_Arduino/blob/667f05fdaafd01a05d8027d7dbbf1f4e0b137047/LICENSE).
The core's USB CDC implementation comes from its pinned
[Adafruit TinyUSB MIT submodule](https://github.com/adafruit/Adafruit_TinyUSB_Arduino/blob/e58ed11de15e2cfbd71f1a79cf84a2372ba27e08/LICENSE).
These sources retain their upstream notices; the room-station source and
relinking distribution hold above also applies to the linked core.
The XIAO profiles use immutable core source instead of Seeed's mutable hosted
archive; the four Feather profiles retain their separate existing platform and core pins.

Keep dependency and model notices from the exact distributed revisions.
Research references are not automatically incorporated dependencies.
Generated concept layouts retain upstream mesh provenance and are not
commercial manufacturing approval. The recorded SMARS noncommercial
share-alike ancestor terms and separate head-shell terms require review
before redistribution or commercial use, including mixed adaptations.

This index is not a complete release bill of materials or a substitute
for the actual license texts and component-specific attribution.
