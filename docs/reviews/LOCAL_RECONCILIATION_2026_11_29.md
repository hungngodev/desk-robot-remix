# Local reconciliation begun November 29, 2026

Closeout completed November 30, 2026 (America/New_York).

## November 30 implementation and review follow-through

Local recovery closeout above does not mean PR review, the complete cart, or
physical commissioning is complete. The implementation branch now includes
these additional, separately reviewable changes:

| Commit | Result |
| --- | --- |
| `2b8115e9` | Authenticated bodyless urgent STOP has a reserved HTTP worker, independent of the four ordinary command slots. A failed/incorrect halt receipt remains uncertain. |
| `008d6316`, `7c7d3011` | Tool receipts reject contradictory failure flags; blank visual answers fail; enabled service URLs validate early; private filesystem errors are normalized; vulnerable existing WAL databases are rejected before opening. |
| `a50845b6` | Simulator watchdog timeout latches until local recovery; motion integrates elapsed wheel command only through the first permit/watchdog boundary. |
| `b1462486` | Body pins validate before GPIO/Wire access; fake register pointers are isolated per responder and mux lane. |
| `068034e4` | Actual pinned station Wire and BME code receives target-local adaptations with executable fault injection. Wire transactions share a 10 ms budget; BME conversion flags and SCD40 40,000 ppm bound are checked. Soil raw ADC is separate from unqualified probe continuity. |
| `72b87e9f`, `0a513d33` | All 49 parent purchasing roles and 14 linked choices remain visible in the generated order review, including owned items and unresolved carriers. Strict release gates are unchanged. |
| `97b4d590`, `edb22612` | Regression fixtures follow the real STOP, route capacity, missing database, soil validity and sensor bounds contracts. |
| `eeb58a34`, `4690d361` | Camera acquisition boots disabled and requires a 3-second device-owned boot/generation-bound lease. Actual Capture/Explain/snapshot/MJPEG paths, Mac consent retirement, and bench/checkerboard cleanup share that boundary. BOOT remains microphone-only. |
| `64d51911` | After APDS saturation, successful PICLEAR must be followed by a successful PDATA drain. A conversion acquired before clear cannot become fresh evidence on the next poll; a failed drain keeps recovery pending. |

### Verification tied to its source

- Published `4690d361de967a6aac5a37a4d643c7572bb14423` passed all five jobs in
  [run 46504764876](https://github.com/hungngodev/desk-robot-remix/actions/runs/46504764876):
  Python/head host, Mac conversation/memory, body sanitizers, WROOM firmware,
  and pinned Sense ESP-IDF 6.1 firmware.
- The clean committed-source local run on that same SHA passed **16,122 tests,
  51 subtests**, with **119 documented skips** and three warnings. Most skips
  require the unavailable OpenSCAD CLI; the remaining archived/legacy cases
  are identified in pytest output. This is software evidence, not physical fit.
- For `64d51911`, the added APDS stale-after-clear assertion first failed
  against the preceding production implementation. The fix passed all **63**
  body tests with address/undefined-behavior sanitizers and compiled
  `esp32_full`, `esp32_dc_full`, `esp32_full_haptic_lab`, and
  `esp32_dc_integrated_lab`. The isolated source commit `912d6095` and integrated
  `64d51911` have identical changed-file blobs. Later remote checks must be
  inspected for their own exact SHA; this record does not forecast their result.
- Detailed local command logs and recovery artifacts remain private in the
  existing recovery directory. Test-generated private memory databases were
  preserved there and excluded from commits. The original source checkouts
  remain separate recovery sources.

The APDS recovery follows the manufacturer's register behavior: PICLEAR clears
the saturation latch, while reading PDATA retires PVALID. Reading PDATA after
the successful clear also closes the acquisition-before-clear race. See the
[Adafruit upstream APDS9960 register descriptions](https://github.com/adafruit/Adafruit_APDS9960/blob/master/Adafruit_APDS9960.h)
and [Broadcom APDS-9960 product documentation](https://www.broadcom.com/products/optical-sensors/integrated-ambient-light-and-proximity-sensors/apds-9960).

### GitHub findings were acted on

**42 specific PR review threads** have evidence replies and were resolved in
this follow-through. This includes the newly implemented camera gate, host,
simulator and station fixes, and recovered calibration, touch, slip-detection,
receipt-ordering and motion-generation changes whose production paths and
regressions now close their original findings. A closure is not a claim that
all 42 fixes were newly invented here, nor that every other thread is closed.
The following links are the posted evidence, rather than a private read-only
review count:

<details>
<summary>42 posted review resolutions</summary>

- [Finding 4703539036](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744781041)
- [Finding 4706002981](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747327543)
- [Finding 4706448436](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744781800)
- [Finding 4719294983](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744782333)
- [Finding 4725747376](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747040966)
- [Finding 4725796147](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747041481)
- [Finding 4725928192](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747041791)
- [Finding 4726008183](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747042218)
- [Finding 4726144728](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747042558)
- [Finding 4726216286](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747042975)
- [Finding 4726261756](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747043493)
- [Finding 4726274775](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747043792)
- [Finding 4726489489](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747044154)
- [Finding 4726496769](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747044475)
- [Finding 4726496828](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747044811)
- [Finding 4726661018](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747045042)
- [Finding 4726837077](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747045368)
- [Finding 4727414910](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747327936)
- [Finding 4727457173](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747045769)
- [Finding 4730293371](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744783118)
- [Finding 4730393064](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747018746)
- [Finding 4730454182](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744783798)
- [Finding 4730498881](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744784539)
- [Finding 4730507495](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747328273)
- [Finding 4730543852](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744785151)
- [Finding 4730601545](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747440490)
- [Finding 4730661970](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747328533)
- [Finding 4730677248](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747328808)
- [Finding 4730696859](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747329101)
- [Finding 4730735085](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744785843)
- [Finding 4730735137](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744786540)
- [Finding 4730750038](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744787502)
- [Finding 4731005647](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744788164)
- [Finding 4731043186](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744788981)
- [Finding 4731043265](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744789857)
- [Finding 4731067205](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744790658)
- [Finding 4731067245](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744791522)
- [Finding 4731142727](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747329425)
- [Finding 4731142781](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747329750)
- [Finding 4731222678](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747330104)
- [Finding 4731240646](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4747330482)
- [Finding 4731271434](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4744792216)

</details>

Station held-bus timing and recovery measurements were handed to the existing
[station acceptance issue #200](https://github.com/hungngodev/desk-robot-remix/issues/200#issuecomment-7290349264).
It remains open. Uncertain haptic timing, actual ground-truth XY production,
physical grasp/dock/acoustic trials, and other unresolved implementation or
review findings are not closed by the passing test count.

### Additional review acceptance cases

Four focused follow-ups extend the existing implementation's evidence:

- `d7ac8673`: a zero-footprint envelope must return a rejected empty route;
  the registered scene-scoring entry point receives the complete invalid
  threshold matrix; the wiring guide and a source-parity regression now use
  the actual shared **10 ms** Wire limit. A transaction limit still does not
  prove the elapsed full poll/recovery or physical cutoff bound.
- `d81eb0ef`: constant, reversing and insufficiently separated jaw curves,
  saturation at 32767, non-finite and wrong-type ADCs are rejected. Every
  rejected curve also runs through the CLI and leaves the original geometry
  unchanged with no candidate file. Valid reversed raw polarity remains
  supported and is tested independently of a reversing phase trend.
- `aedc8760`: a hardware-mode Runtime with two actual HttpHead objects and one
  shared HTTP client receives robot 2's exact HALT receipt and revokes its
  permit before releasing robot 1's stalled status response. Authentication,
  identity, reserved endpoint negotiation, and independent robot 1 authority
  are asserted; the existing same-head queued-command regression remains.
- `f98d0d46`: the production auxiliary observer receives exact 19.99/20/20.01
  percent low boundaries and 21.99/22/22.01 percent recovery boundaries.
  Three fresh low acquisitions and two fresh recovery acquisitions are
  required; invalid, stale-at-consumption, replayed and backward samples break
  the streak. A new dock episode is admitted only after recovery. Status-tool
  speech uses varied returned readings, is silent until the tool is released,
  and rejects missing, foreign and case-mismatched robot identity.

The combined affected suites passed **875 tests and two subtests** in 38.17
seconds, with one dependency deprecation warning; the full workflow Ruff scope
also passed. No production Python behavior was changed by these four commits.
These cases close specific evidence gaps after the published candidate passes
its own remote checks; they do not create physical playback, force, charging,
or stopping measurements.

### Published-run failure and timing-fixture correction

[Run 46538264323](https://github.com/hungngodev/desk-robot-remix/actions/runs/46538264323)
on published `d737b629` passed Mac, body sanitizers, WROOM and Sense jobs, but
failed the broad Python job: 16,238 tests passed and the deferred-touch B026
fixture failed. It used a 0.5-second sleeping floor owner while assuming two
threaded database writes would complete inside a 0.25-second admission TTL.
A private reproduction delaying the second write by 0.35 seconds produced the
same missing-candidate failure against the prior test.

`f68f7828` replaces the timed floor with explicit ownership and patches only
the pet owner's admission clock, leaving asyncio's clock live. The revised
case passes under the same delayed write, explicitly advances time to prove
both stale-at-entry and queued-then-expired rejection, and verifies quiet
cancellation without an arbitrary settling sleep. No production TTL is relaxed.
A neighboring group-deadline fixture also assumed context preparation would
finish within half a second. It now records the requested absolute deadline
and forces expiry at the lock boundary, separating deadline-anchoring evidence
from the existing real elapsed-time timeout test. The affected pet, battery,
and fleet suites passed **574 tests** in 34.33 seconds, with one dependency
warning. The failed published run remains visible; the new head requires its
own complete remote run before the pending review resolutions are advanced.

### Verified follow-up head and complete ordering trace

Published `a8d0443a8ec3a4ddeb5a8a90da070ab42ec3f1fb` passed all five jobs in
[run 46540712174](https://github.com/hungngodev/desk-robot-remix/actions/runs/46540712174).
The broad Linux host step passed **16,297 tests and 51 subtests**, with two
explicit legacy/archive skips and three warnings. Its OpenSCAD-enabled runner
also exercised the CAD cases skipped on this Mac. The formerly intermittent
touch fixture passed. Ten additional specific evidence replies were posted
and resolved, bringing the linked total above to **41**.

Two further focused commits are ready for their own published checks:

- `619424f8` extends the real guarded BodyControl + StepperDrive expiry case
  to 250 ms. A single keepalive at 100 ms avoids the earlier communication
  timeout; fresh safety samples continue, motion remains active at 249 ms,
  and both outputs and the coil mask become zero at 250 ms. Subsequent
  keepalives cannot revive that expired drive. The original 50 ms case stays.
  All **63** body sanitizer tests passed in 12.33 seconds. This is software
  boundary evidence, not a measured physical stopping time.
- `b9435afa` joins the ordering view to the existing source-ownership
  projection. All **49 parent roles and 14 linked decisions** now show their
  canonical implementation/wiring/assembly owner, verification source and
  implementation classification in the generated shopping review. Missing,
  unsafe or dangling source/test references and absent classifications fail
  generation. A documentation owner remains explicitly different from code;
  the generator does not run tests or promote a part to physical qualification.
  The **257** relevant procurement/inventory cases passed in 3.40 seconds.
  Quantities, partial prices, strict release gates and the source-of-truth
  ownership register are unchanged.

### Pack ordering eligibility is now a separate decision

`c150893b62ca494079a1806af4a4af8402f0b91d` passed all five jobs in
[run 46542842967](https://github.com/hungngodev/desk-robot-remix/actions/runs/46542842967).
The maximum-permit review was then resolved with its posted evidence, bringing
the current linked count to **42**.

`822c3b5c` separates the vendor pack screen's ordering-specification decision
from installed power qualification. `pack_purchase_eligible_from_published_specs`
can be true when a complete protected pack fits the declared cavity and load,
has adequate published pack/connector/lead current ratings and the specified
10k NTC, and has an exact terminal map matching the selected harness.
`pack_purchase_spec_blockers` names missing or inadequate specifications.
Physical blockers remain in their own list; neither the installed power-path
qualification nor checkout/budget approval can become true through this screen.
The legacy whole-power-path flag remains false rather than being reused as a
pack-only verdict. The existing CAD envelope and power-sizing math are reused.

The **415** focused pack, supply, integrated 1S, inspection and ordering cases
passed in 0.88 seconds. The explicit positive unit/CLI fixture is synthetic;
negative cases cover missing ratings, insufficient current, protection/NTC,
missing/mismatched pin roles and invalid or nonfitting dimensions. No real pack
or charger was newly selected, and no price, stock or physical result was invented.
The [power guide](../hardware/one-robot-power-gate.md) now explains which ordering
facts are still missing without treating prior physical trials as a universal
prerequisite to selecting every pack. This follow-up needs its own remote run.

### Complete shopping decision still requires exact inputs

Use the generated [first-robot order review](../hardware/first-robot-order-review.md),
not a new hand-maintained cart. It retains all 49 parent roles and 14 linked
choices. The selected currently priced subset progressed from **$96.83 item-only**
(`2c781431`) to **$171.94 item-only** (`0a070653`) and now **$226.21 item-only**
on `2026-11-30` after recording non-Adafruit live quotes for `7Semi ES-13522`
SHT41, `7Semi BO-10143` MAX17048, live Waveshare `24244` BME688 reconfirmation,
Hi-Link `HLK-LD2410C`, TRC `GST18A05-P1J`, LCSC `TSOP38438`/`TSAL6200`/`AO3400A`/
`SN74AHCT1G125DBVR`, and indexed DigiKey/Mouser quotes for `34-00015` and
`D2F-01L3`. That is still neither the complete cart nor a delivered quote. The
known prior Sense payment floor ($13.67) is separate and unreconciled. Exact
remaining blockers — `robot:speaker` (`CS20-02P110-04-1X`), `encoder_magnets`,
`ina226` (5 mOhm Kelvin carrier), `bq24075_charger_candidate`,
`protected_ntc_pack`, the seven subassembly/harness/dock BOMs, seller-level
shipping/tax, prior spend, and the resulting complete delivered total — still
need evidence. The first-unit landed cap was explicitly raised from $50.00 to
$300.00 on 2026-11-30 (`budget_change_approved: true`,
`complete_robot_purchase_approved: false`, `strict_physical_release_approved: false`). No purchase was made.

The shipping destination supplied by the user is stored privately for estimates
and is deliberately absent from public source. Physical qualification remains
separate from selecting and pricing a suitable part; a missing exact carrier
or connector rating is a sourcing/design gap, not merely a request to test an
unspecified purchase.

## Candidate and recovery

Integration starts from PR #17 at `17e2fc257aa7488fe6d68008b5be5ba6747e3dc5`.
The local branch is `codex/local-reconciliation-2026-11-29` in the isolated
`desk-robot-remix-integration` checkout beside the shopping checkout.

Private recovery material is in the sibling `.local-reconciliation` directory.
It includes binary staged and unstaged patches, changed working files, file
hashes and modes, index entries, refs, and Git bundles. Recovery checks restored
the main, PR-local, and shopping index and working changes byte for byte. The
Step 4 controller was also recovered from the bundle. Original checkouts remain
the recovery source and will be checked again before handoff.

| Source | Saved changed entries | Saved base |
| --- | ---: | --- |
| Main | 349 | `aa7fb7de` |
| PR-local | 55 | `ae261770` |
| Shopping | 12 | `18c8afce` |
| Reconcile | 20 | `83378188` |
| Head, laptop, overlay worktrees | 0 working changes | Saved commit refs |

Staging intent is preserved separately: main had 321 staged paths and no
unstaged paths; PR-local had 55 unstaged paths; shopping had one unstaged and
11 untracked paths; reconcile had 19 unstaged paths and an untracked upstream
symlink. No source had simultaneous staged and unstaged edits at capture.
Both patch channels were saved, including empty channels. External upstream
symlinks were inspected as references and were not copied into the candidate.

The private recovery guide explains individual index-object, working-file and
historical commit restoration. Saved bundles include Step 4 and its parents,
plus head/laptop/overlay history. `repository-identities.json` records the exact
common directories and upstreams; `source-recheck.json` records unchanged
HEAD, branch, index and changed-file bytes/modes for all seven sources.

## Verification environment

The candidate uses a fresh locked Python 3.11.15 environment from `code/uv.lock`.
The initial probe using another checkout's editable environment loaded that
checkout's source. That probe is discarded. All subsequent tests explicitly
select candidate source or use the candidate's own environment.

## Work and evidence

- Baseline Ruff reproduced E501 in `api_native_omni_routes.py` and I001 in
  `test_motion_authority.py`. Wrapped the unchanged error message and corrected
  the import block. The full configured Ruff scope passes.
- Baseline deferred-touch failure reproduced against candidate source. Its
  fixture used `-1000.0` for prior speech, which the current policy deliberately
  rejects as an invalid monotonic timestamp. The unset value is `-math.inf`.
  Reset the independent quiet-cancellation case to that sentinel and retain a
  diagnostic assertion before quiet is toggled. Ruff and 32 focused tests pass.
- Recovered APDS analog saturation clear/retry logic, body haptic movement
  inhibition, and the production NVS calibration decoder with the local upgrade
  regression. Kept GitHub's stronger IMU continuity and stored checksum tests.
- Fixed a recovered haptic defect: an attempted HIGH with failed readback can
  still fire the monostable. Retain the possible edge tail until both timing
  windows and verified LOW permit recovery. A C++11 regression exits 1 with the
  old completion branch and 0 after the fix. Rollover cases also pass.
- Configured the body build with sanitizers and the installed macOS SDK C++
  headers (the default toolchain lookup lacked `cstddef`). All 63 CTest cases
  passed in 17.23 seconds. Logs are in private recovery storage.

## Local outcome

All 476 saved file contributions have a disposition. The original edits and
staging intent remain recoverable. The candidate integrates the useful body,
pose, calibration, dispatch, voice and pet changes, with current interfaces and
stricter upstream checks preserved. Publication remains a separate step.

The complete host run at implementation commit
`cab2491e052ebf4f41191f252cf93aeb037fda6a` passed **15,903 tests and 51 subtests**,
with **119 skipped**, in 604.29 seconds. No failures remained. The skips comprise
117 OpenSCAD-dependent cases, one archived-original-HTML provenance case, and
one deliberately unsupported legacy side-source case without boot identity.
OpenSCAD is not installed in the checked local executable locations; no CAD
rendering or printable assembly release is claimed.

A subsequent cleanup commit `6cb1dde25b9521c3d83ca918172058e3459a5655`
removes one shadowed `Calibration.robot_id` declaration. The resulting JSON
schema is identical to the tested implementation. A fresh check of calibration,
expiry, dock, side-ranging and jaw capture passed **231 tests**, with the same
one legacy-source skip. Full Ruff scope passed again. Subsequent changes are
builder documentation and this evidence record. This distinction preserves
which source each check actually ran against.

GitHub Actions has not run for these unpublished commits. Firmware compilation
and native sanitizer results are local reproduction. Physical and purchasing
qualification remain governed by actual unit and cart evidence.

## Integrated changes and focused results

| Change | Verification |
| --- | --- |
| Body APDS, haptic interlock, NVS loader and pose quality math | 63 sanitizer CTest cases pass; the uncertain-HIGH probe fails before its fix and passes afterward. |
| WROOM firmware | Pinned PlatformIO 6.1.18 compiled esp32_stepper, esp32_full, esp32_dc_full, esp32_full_haptic_lab and esp32_dc_integrated_lab. All five succeeded. Six additional body profiles and the Nano dock also compiled successfully. |
| Shared Feather station | All four bench/full and thermal profiles compiled. Each resolved dependency inventory passed its verifier. |
| Pose v2 through body, Sense, authenticated transport and Mac | 281 spatial/controller/replay cases and 72 geometry/transport/head cases pass. V1 remains readable diagnostics. V2 requires explicit XY for continuity and map localization. |
| Calibration anti-rollback | Added transaction locking, rejected empty persisted state, and removed per-poll side-calibration writes. 183 calibration/dock/side cases pass, including the new concurrent update and write-count regressions. One pre-existing legacy side-source case is skipped because its source has no boot identity. |
| Consent and grasp follow-up | 217 focused cases pass. A new turn retires only that robot's old context; another robot's current context survives. Recovered early-disarm grasp case preserves the two baseline conversions and forbids another force read or reopening after disarm. |
| Source equivalence | 322 main saved blobs are reachable in PR ancestry; every newly added Step 4 regression function already exists in the integrated tests. |

Sense sources first compiled to the linker in the workspace, where upstream
prebuilt-library flags split the directory name at its space. The generated
build was moved to `/private/tmp/drr-sense-reconciliation` and rebuilt there
with installed ESP-IDF 6.1 and its Python 3.12 environment. The final result is
successful default and compiler-only PCM builds are recorded in the private logs. The default asset layout was verified; all project source remains in the candidate.

The final complete host run passed as recorded above. Original source-state and root-tree checks also passed.

## Reproducing local verification

The Python environment was created in the integration checkout, from the
existing lockfile. Optional vision/room dependencies were installed before the
final complete run so camera and station checks could execute.

```bash
cd code
uv sync --extra dev --extra vision --extra room --python 3.11 --locked
uv run --no-sync ruff check laptop/src laptop/server/overlay laptop/server/*.py tests scripts firmware/head/*.py firmware/head/tests
uv run --no-sync pytest -q -ra tests firmware/head/tests
```

Local socket fixtures require permission to bind loopback sockets. On this Mac,
native compiler fixtures also required the installed SDK's C++ include path in
`CPLUS_INCLUDE_PATH`; Linux CI supplies its normal compiler headers. An initial
restricted-socket attempt is not counted as a production regression.

Body verification used `BODY_SANITIZERS=ON`, `CMAKE_BUILD_TYPE=Debug`, an
out-of-tree `/tmp/drr-reconciliation-body` build and
`ctest --test-dir /tmp/drr-reconciliation-body --output-on-failure --no-tests=error`.
The additional macOS compiler flag was
`-isystem /Library/Developer/CommandLineTools/SDKs/MacOSX.sdk/usr/include/c++/v1`.

PlatformIO 6.1.18 built all 11 body environments, the Nano dock environment and
four Feather station environments from the existing platform/package pins.
The station's portable native tests also ran with ASan/UBSan. Resolved station
dependency inventories were checked with the existing verifier.

Sense used pinned Xiaozhi firmware `c435f99a88066029ec2dbd2d758c8cc9d051565b` as
identified by the lockfile and installed overlay, and pinned ESP-IDF
`9a97f6c54ec638111ce55cd36581b3c192f15207`. These identities match the complete commits in the existing lockfiles.
The board build selects `desk-robot/desk-robot-sense-s3`, language `en-US`, and
disabled wake-word assets. The default image was built first and its asset
layout verified. A separate compiler-only bench configuration enabled
continuous audio and PCM capture with delay zero and a synthetic fixture token.
That bench image is private build evidence, not a release or flashed device.

The generated Sense source was built under a path without spaces because the
pinned upstream prebuilt-library link flags split a spaced workspace path.
`robot_bridge.cc` and `robot_protocol.h` in that build were byte-compared with
the committed candidate. The compiler-only fixture stays outside tracked source.

Private logs include `body-tests.log`, `body-firmware.log`,
`body-extra-firmware.log`, `station-firmware.log`, `station-host.log`,
`sense-firmware-no-spaces.log`, `sense-bench-firmware.log`, and the host suite
logs. `check-log-manifest.json` and the firmware manifest record artifact hashes.
They are local evidence, not GitHub Actions runs or physical receipts.

## Review of older sources

The private register compares 476 saved file contributions across eight source
families. Of the 349 main-checkout changes, 322 exact blobs are reachable in
PR #17 history. This establishes that these full-file versions were already
part of the PR before subsequent edits. They are preserved in recovery storage
and superseded by current source. Identical and cleanly redundant deltas are
accounted for separately. Every new Step 4 test function already exists in the
integrated tests. Current body, controller, and dock suites verify the owning
paths rather than reinstating the older implementation.

Old verification notes were read as leads. Current source already has ToF bus
recovery, priority scan order, eight selected VL53L0X roles, a build route,
firmware host guards, disconnected native cancellation, and the corrected
Sense payment of USD 13.67. The notes' all-CI-failed, five-sensor cart, universal
speaker replacement, and feature-cut suggestions are stale or unsupported.
Their useful remaining physical questions are retained below.

The older five-worker prompt excerpts are superseded by agents/README.md,
the shared contract and current task cards. Raw Tab 22 remains archived. The
shopping draft's quantities and historical prices do not replace the generated
first-unit projection. The November 18 local checkpoint's proposed budget and
visibility changes do not override the current explicitly accepted plan.

## Remaining gates and next observations

| Priority | Remaining requirement | Owner and closure evidence |
| --- | --- | --- |
| P1 | Independent traction or position evidence | Body and spatial owners. Provide a real producer and prove fresh same-origin XY evidence through body, Sense and Mac. Heading and wheel/gyro agreement alone cannot qualify translation. |
| P1 | Loaded stopping and CPU-stall cutoff | Body and power owners. Measure the assembled drivetrain, pulse bounds, swept envelope and independent cutoff, then record exact assembly, firmware and results. |
| P1 | Protected power and actual charging | Power and dock owners. Verify exact pack, thermal protection, rail limits, contacts, load sharing and signed net pack current on the built unit. |
| P1 | Fitted optical paths, grasp and acoustics | CAD/body/head owners. Measure actual carrier and pack envelopes, four-corner sensing, jaw and lift endpoints, key and candy trials, microphone/speaker double talk and actual playback cancellation. |
| P2 | Complete first-unit sourcing and cost | Hardware records and procurement script. Supply reviewed exact variants, usable-stock allocation, complete prior-spend register and a dated delivered quote. Current output has 49 parent roles, 14 linked decisions, unselected drivetrain and no verified checkout total. |
| P2 | Shared station commissioning | Station owner. Bind controller and sensor identities, calibrate real samples and verify one consented station-to-pet interaction. |
| P2 | Five-pet expansion | Fleet owner. Retain the accepted goal and qualify the first assembled core before multiplying physical allocations. |

Software verification below is maintained against the local candidate. Remote
CI for unpublished commits has not run. Private source captures, local indexes,
editor settings and upstream symlinks remain outside the candidate.

## Behavior-level reconciliation

The file register below is the coverage ledger. These narrower units distinguish
independent behaviors that share a file. A passing touch regression does not
close quiet reporting, fault provenance, voice privacy, or physical acceptance.

| Unit | Local contribution and current owner | Resolution and distinguishing check |
| --- | --- | --- |
| R01 | CI baseline and deferred touch admission | `3481beb9`: preserve the error message; repair imports and use the policy's unset-clock sentinel. `test_deferred_touch_coalesces_busy_floor_and_enforces_expiry_vetoes` first proves a candidate exists, then quiet removes it without playback. |
| R02 | APDS analog saturation and clearing | `bfb9bbb0`: the accessory service invalidates proximity and gesture, retries clearing, and requires a later conversion. `optional_i2c_io_tests` and APDS quality cases exercise the fake bus and the decoder. |
| R03 | Haptic pulse and uncertain delivery | `bfb9bbb0`: an attempted HIGH retains its possible one-shot tail even if readback fails. Haptic state and MCP bus tests cover LOW retry, rollover, reconnect and arm/drive denial. The old-branch C++ probe fails before this correction. |
| R04 | Stored cliff records | `bfb9bbb0`: current production length/owner protection remains authoritative. Stored-record tests cover malformed and legacy records; the builder must recalibrate a legacy 40-byte NVS record. |
| R05 | Pickup, dock and side-calibration expiry | `5ed2e0af`: private sidecars bind receipt digests and high-water time; locking covers the entire transaction. Restart/rollback, empty state, concurrent updates and cached-poll write-count tests distinguish durability from in-process expiry. |
| R06 | Jaw force and floor-clearance provenance | `5ed2e0af`: force-only capture clears prior floor clearance. Lift and hold polling check grasp loss without reclosing; early disarm cannot consume another force conversion or reopen the jaw. See `test_calibrate_jaw_fsr.py` and `test_grasp_feedback.py`. |
| R07 | Permit ownership through asynchronous work | `5ed2e0af`: motion-toggle generation retires disable/re-enable work. Health requests retain the owning job before awaiting status, so an old receipt cannot invalidate a successor's pose. `test_control.py` covers dispatch and health races. |
| R08 | Native transcript and voice turns | `5ed2e0af`: turn freshness composes with current consent and room connection checks. Late writes are rejected; independent robots retain their own current entries. Native transcript, group ASR and brain-context regressions exercise production admission and views. |
| R09 | Counted touch bursts | `5ed2e0af`: coalesce per-robot kind counts and first/last receipt times while retaining immediate hold/STOP behavior. Attention's boolean result still reports a new kind, rather than every duplicate. |
| R10 | Manual versus scheduled quiet | `5ed2e0af`: shared quiet rules preserve distinct status reasons and the same speech veto. `test_activity_local_veto_reports_manual_and_scheduled_quiet_distinction` covers both sources. |
| R11 | Safety receipt ordering and optional events | Preserve upstream stricter range/IMU freshness and rejected-clear readiness. `test_out_of_order_unready_clear_does_not_overwrite_newer_safety_clock` prevents an older ready report clearing a newer unready receipt. Invalid channels are not positive lift evidence. |
| R12 | Pose evidence across body, Sense and Mac | `6dd3719c`: v1 is diagnostic input; v2 separates heading and XY. Explicit qualified XY is required for continuity/localization. Compiled UART replay admits complete v2, admits heading-only diagnostics, and rejects missing, unknown or contradictory quality fields. |
| R13 | Historical controller/dock backup | The newer attempt, capture deadline and cancellation owners supersede Step 4. All newly introduced Step 4 test function names already exist in current tests; `test_control.py` and `test_dock_runtime.py` test current entry points. No old controller was copied over the live owner. |
| R14 | Inventory, manual carts and builder notes | Canonical generated projection supersedes the historical manual cart. USD 13.67 is documented prior Sense payment, not total project spending. Photo evidence does not establish inspected quantity, electrical variant or allocated usable stock. |
| R16 | Duplicate calibration identity declaration | `6cb1dde2`: removed the shadowed declaration while preserving the later strict owner constraints. JSON schema is byte-equivalent after canonical serialization; 231 affected tests pass. |
| R15 | Current-contract test failures | `cab2491e`: use explicit v2 positive fixtures, valid sample-age arrays and masks, a plain-tuple planner fault injection, exact upstream license revision, resolved interpreter paths, and compiler-safe C++ fixture types. Safety admission checks remain intact. |

## Relevant existing PR reviews

The live PR contains 564 review threads; 76 were unresolved when inspected.
This is an inventory of discussion state, not a claim that all 76 defects still
exist. Historical comments can be superseded by current source. No remote
thread was resolved or replied to during this local-only integration.

These existing requests correspond directly to recovered behavior:

| Existing request | Local disposition |
| --- | --- |
| [APDS PGSAT](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4727414910) | R02; clear and fresh-conversion cases now covered. |
| [Haptic one-shot tail](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726754439) | R03; also fixes uncertain HIGH delivery beyond the original local attempt. |
| [NVS legacy/owner evidence](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726216286) | R04 plus corrected upgrade instructions. |
| [Calibration restart rollback](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726489489) | R05; durable state and restart regression. |
| [Dock expiry](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726496769) | R05; typed expiry in the actual loader. |
| [Side threshold provenance](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726496828) | R05; per-robot measured receipt instead of an unqualified active integer. |
| [Carried floor clearance](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726837077) | R06; a force candidate clears the old clearance. |
| [Force loss during lift/hold](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4725928192) | R06; bounded hold checks remain separate from physical grasp qualification. |
| [Retired health request](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726274775) | R07; captured job ownership is checked before consuming the awaited result. |
| [Disable/re-enable dispatch](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726661018) | R07; generation-bound permits and queued actions. |
| [Delayed native transcript](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726700122) | R08; disconnected, stale and mid-write cases exercise the admission route. Physical microphone privacy remains a separate device contract. |
| [Touch burst context](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726008183) | R09; counted histories with immediate stop/hold edges. |
| [Quiet reason vocabulary](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4725747376) | R10; shared reasons and both activity tests. |
| [Invalid ranges as lift evidence](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726144728) | R11; current stricter upstream checks retained. |
| [Rejected clear receipt fence](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726261756) | R11; newer unready receipt retains the latch and advances ordering. |
| [Traction evidence](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4726127562) | R12 implements the distinction. The independent real XY producer is still missing. |
| [Driver address extraction](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4725796147) | Recovered source/plan address cross-checks for the accessory clients. |
| [Duplicate calibration identity](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4730750038) | R16; the stricter effective field remains the single declaration. |
| [Module prose count](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4727457173) | Corrected to 74 direct Python modules. |

## Remaining software work, distinct from physical trials

The reconciliation does not make the entire product feature-complete. Existing
review requests outside the recovered behavior remain follow-up work. The
following closure criteria identify the most consequential owning paths; their
linked review requests retain the detailed reproductions and acceptance scope.

| Priority / owner | Current gap and required closure |
| --- | --- |
| P1 / body and spatial | There is no independent runtime ground-traction/position producer. Add one with robot, boot, origin, sequence and acquisition-time provenance, and exercise real v2 XY through localization and the existing motion authority. Synthetic qualified fixtures cover only the positive software contract. |
| P1 / head HTTP ingress | [Urgent STOP ingress](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4703539036) still needs an HTTP-level proof under a stalled partial request and UART command. Direct concurrent `Transact()` tests do not prove HTTP dispatcher availability. Close with bounded ingress and a second-connection STOP reaching WROOM before the stalled request completes. |
| P1 / head audio and host turns | [Actual playback progress](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4607693546) is not supplied by network delivery or accepted I2S bytes. Implement a response/session-bound real playback/drain source and consumer; then measure audible progress and cut-in on the fitted head. Until then, do not call `playback_ack()` as heard-audio evidence. |
| P1 / head audio | [Abort confirmation](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4691406547) needs device queue/drain provenance before a successor response is admitted. Close with stalled/cancelled/disconnected drain cases through the live route, followed separately by the speaker test. |
| P1 / head privacy | [Camera privacy](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4730393064) needs an accepted device-versus-host permission contract. If BOOT privacy must stop device images, gate the capture owner, retire queued frames and test reconnect/re-enable. Current microphone gating alone cannot prove that property. |
| P2 / body timing | [Shared Wire timing](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4700300516) remains a transaction allowance rather than a measured whole-loop bound. Record complete loaded service timing and independently prove the CPU-stall motor cutoff. |
| P1 / body bus initialization | [Pin validation](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4731271434) requests canonical SDA/SCL/RESET validation before GPIO or Wire use. Current production supplies its selected pin map; arbitrary invalid callers still need a negative regression that counts every GPIO access and proves no motor/heartbeat pin can be toggled. This was outside the recovered patch. |
| P2 / body bus harness | [Fake register pointers](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4731005647) still share one offset. Track offsets per addressed device and add an interleaved two-device read regression before claiming general interleaved peripheral coverage. Current accessory tests cover their immediate transaction sequences. |
| P2 / station acquisition | [Persistent I2C stall](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4719294983), [BME heater/gas qualification](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4730293371), [CO2 boundary](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4730454182), and [floating soil input](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4730968791) require separate acquisition-boundary cases. Reject faulty values without renewing cached timestamps; prove the intended reconnect and sensor-disconnect behavior. These were not changed by the local recovery. |
| P2 / perception and memory | [Camera self-motion](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4706002981) and [durable landmark decay](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4731029259) remain separate features. Close with camera-motion hard negatives and persisted identity-isolated map landmark expiry through real consumers. |
| P2 / native voice | [Per-pet acoustic identity](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4713855204) needs a provider-supported selector on the native PCM path and concurrent/reconnect tests. A Kokoro configuration or descriptive persona does not prove native-route voices. |
| P2 / settings | [Service endpoint validation](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4731043186) should reject required empty/malformed endpoints at startup and apply enabled-consumer rules. Add empty, whitespace, missing-host and malformed-port cases. |
| P2 / simulation | [Watchdog latching](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4731067205) and [elapsed movement](https://github.com/hungngodev/desk-robot-remix/pull/17#discussion_r4731067245) need guarded-body parity and speed/time-aware scene motion. Close with explicit rearm and bounded-duration comparisons, not command-count displacement. |
| P2 / evidence owners | Remaining review requests include tool success semantics, task-specific procedure receipts, interface JSON keys, cross-pet STOP integration, and geometry hard negatives. They remain open on PR #17. Reproduce each against its current owner and close with its requested assertion; this local branch does not declare those reviews resolved. |

## Purchasing decision snapshot

Use [the canonical first-unit guide](../hardware/one-robot-inventory-and-shopping.md)
and its generator, not this dated audit, as the cart authority. Current generated
outputs preserve one robot, one dock and one shared station; 49 parent roles;
14 linked decisions; documented Sense payment of 1,367 cents; and unreconciled
remaining prior spend. The drivetrain is still unresolved and the verified
checkout total is absent. Complete first-unit purchase approval is false.

Selection/fit/code reachability must be reviewed together for these linked roles:

| Role | Existing implementation evidence | What is still needed |
| --- | --- | --- |
| N20 motors and DRV8833 | Opt-in DC profiles and watchdog contracts | Review drivetrain substitution, exact motor ratio/encoder/carrier and shaft fit; cost the chosen pair without also buying the stepper drivetrain. |
| Protected NTC pack | Vendor harness screen | Exact orderable pack, actual dimensions, connector/polarity, protection and connected NTC specifications; separate order eligibility from delivered physical qualification. |
| BQ24075 power path and 5 V regulator | Power preflight | Compatible exact carrier/gauge ownership and full voltage/current/thermal envelope; assembly wiring and delivered quote. |
| Dock adapter and IR transistor channels | Power preflight and dock firmware | Exact rated supply, current-limited contact design, driver parts and terminal optical geometry; fit and charging measurements remain distinct. |
| Shared Feather controller | Four compiled station profiles | Exact board and usable stock allocation, actual USB/identity evidence and landed quote. |
| SCD40, BME688 and LD2410C | Station read-only acquisition | Exact carriers, voltage and connector fit, source-specific validity cases above, and reviewed quotes. |
| AMG8833 | Optional thermal acquisition and tests | Review optional role, carrier and privacy defaults, stock allocation, fit and quote. |
| Soil probe | Soil sample and calibration paths | Exact protected probe/interface, disconnect handling and measured wet/dry calibration, stock and quote. |
| NFC game tokens | Host handling logic | Compatible tag type, intended count, reader path, stock allocation and quote. |

For a completed cart, supply seller/orderable SKU, pack size, required and spare
quantity, allocated usable stock, dated availability, shipping/tax/duty and
prior-spend treatment. Apply the approved USD 300 landed-cost rule without
silently dropping features. Every remaining physical gate must name its unit,
flashed revision, measurement and pass condition in the canonical evidence
ledger. A successful compile does not supply those measurements.

## Advancement and handoff

The integration branch is ready for local review. Its original PR parent is
still the live head `17e2fc257aa7488fe6d68008b5be5ba6747e3dc5` at the final
read-only remote check. The tested implementation is `cab2491e`; the final
calibration cleanup is `6cb1dde2`. The closeout commit adds only documentation.
The branch's exact final commit is available with `git rev-parse HEAD`; it is
also recorded in the private final receipt beside the recovery bundles.

All seven original source states match their capture. The candidate retains
every original root entry, has 98 modified paths plus this one added review
record, and changes only `code/` and `docs/`. No deletion, rename, unexpected
mode change, dependency-pin change or private recovery artifact is included.
The generated host-test data was moved to private recovery storage.

Local verification supports reviewing and publishing this software candidate
in a separate step. Remote CI remains unrun for the candidate. OpenSCAD-dependent
render checks and archived-original-HTML provenance remain explicitly unrun;
physical trials, exact unresolved hardware selections, delivered cost and
purchase approval remain at their actual recorded states. The remaining-work
tables above name the responsible owners and observations needed for closure.

## Contribution register

66 already-present, 55 carried-forward, 1 combined, 16 keep-local, 338 superseded.

<details>
<summary>All 476 source contributions and their dispositions</summary>

| ID | Source | Original base SHA | Path | Comparison | Disposition | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| pr-local-001 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/lib/AccessorySensors/AccessoryReadings.h` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-002 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-003 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/lib/AccessorySensors/AccessorySensors.h` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-004 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/lib/AccessorySensors/ApdsOpticalQuality.h` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-005 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/lib/AccessorySensors/HapticPulse.h` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-006 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/lib/BodyControl/BodyControl.cpp` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 6dd3719c. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-007 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/lib/BodyControl/BodyControl.h` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-008 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/lib/BodyControl/WheelPoseIntegrator.h` | overlap-review | carried-forward | Recovered through the current owner; candidate commit 6dd3719c. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-009 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/lib/CliffGuard/StoredCliffCalibration.h` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-010 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/src/main.cpp` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-011 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/tests/ApdsOpticalQualityTests.h` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-012 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/tests/fakes/Wire.h` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-013 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/tests/guarded_body_tests.cpp` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-014 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/tests/haptic_mcp_bus_tests.cpp` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-015 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/tests/haptic_pulse_tests.cpp` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-016 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/tests/optional_i2c_io_tests.cpp` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-017 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/tests/pose_read_only_tests.cpp` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 6dd3719c. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-018 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/tests/stored_cliff_calibration_tests.cpp` | overlap-review | carried-forward | Recovered through the current owner; candidate commit bfb9bbb0. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-019 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/firmware/body/tests/wheel_pose_integrator_tests.cpp` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 6dd3719c. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-020 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/server/overlay/desk_robot_native_omni.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-021 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/api_native_omni_routes.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-022 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/api_readonly_context.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-023 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/attention.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-024 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/brain_context.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-025 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/calibration.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 6cb1dde2. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-026 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/config.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-027 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/controller.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-028 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/conversation.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-029 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/conversation_consent.py` | overlap-review | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-030 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/dock_runtime.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-031 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/dock_vision.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-032 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/grasp_feedback.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-033 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/initiative_policy.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-034 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/multimodal.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-035 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/pet.py` | overlap-review | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-036 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/runtime.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-037 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/sensor_event_contract.py` | overlap-review | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-038 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/laptop/src/desk_robot/side_ranging.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-039 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/scripts/calibrate_jaw_fsr.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-040 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_brain_context.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-041 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_calibrate_jaw_fsr.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-042 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_calibration_expiry.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-043 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_control.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-044 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_dock_runtime.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-045 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_i2c_address_domains.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-046 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_native_omni_xiaozhi.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-047 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_native_transcript_consent_grant.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-048 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_pet.py` | overlap-review | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-049 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_runtime_voice_priority.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-050 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_sensor_event_contract.py` | overlap-review | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-051 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_side_ranging.py` | overlap-review | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-052 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `code/tests/test_source_map_inventory.py` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-053 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `docs/guides/firmware-foundation.md` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-054 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `docs/hardware/wiring.md` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| pr-local-055 | pr-local | `ae2617703470a1d1d85abb6d2b2a099156a2ab66` | `docs/source-map.md` | clean-candidate | carried-forward | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| main-001 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `.github/workflows/host-verification.yml` | overlap-review | superseded | Exact saved blob c21c3cef8b97088c4a278e469c86f33c7d888e00 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-002 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `AGENTS.md` | overlap-review | superseded | Exact saved blob ca63519ae70d70e7517959e5eb86d61c48887751 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-003 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `README.md` | overlap-review | superseded | Exact saved blob 0bdab67860653d1eb18422452c89ecb79a6e0ea9 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-004 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/config/fleet.example.toml` | overlap-review | superseded | Exact saved blob 17c9108ecc0e817351f3734ba6adb073b48f8700 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-005 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/config/fleet.hardware.example.toml` | overlap-review | superseded | Exact saved blob 1a255f27289b6c0827b9dad0e2ee980205834baf is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-006 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/config/robots.example.toml` | overlap-review | superseded | Exact saved blob f0f37b833a384c3ce2c2f3586a4d83b22ee9fc4c is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-007 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/config/xiaozhi.local.example.yaml` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-008 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/CMakeLists.txt` | overlap-review | superseded | Exact saved blob d25319089ea3f14e110aac5a44e3d939ac8c0131 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-009 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/THIRD_PARTY_NOTICES.md` | overlap-review | superseded | Exact saved blob 050aa07d3faae5c0137057d297f7abb97f6776a6 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-010 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/include/BodyPins.h` | overlap-review | superseded | Exact saved blob efc59e6caf97e63a553a15d69230e70e6ebf98ef is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-011 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/AccessorySensors/AccessoryReadings.h` | overlap-review | superseded | Exact saved blob d1f5a5041008b4c65ce25ecc61af6054274d7afb is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-012 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp` | overlap-review | superseded | Exact saved blob 5330fd841acb95da129a4439503517f289a00d94 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-013 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/AccessorySensors/AccessorySensors.h` | overlap-review | superseded | Exact saved blob 27e5f415e3fa9e2d0b7a4b1798fb6b9534708c69 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-014 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/AccessorySensors/Bmp280Math.h` | overlap-review | superseded | Exact saved blob f9778e6e7cdba982c51ec6774dae5ab5716190fa is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-015 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/AccessorySensors/GestureDecoder.h` | overlap-review | superseded | Exact saved blob e2bd53a950679430fce035535937f516ce44a10c is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-016 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/AccessorySensors/HapticPulse.h` | overlap-review | superseded | Exact saved blob b2ed31335508ec34e59dad475812d7c39cadcadd is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-017 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/AccessorySensors/Pn532Frames.h` | overlap-review | superseded | Exact saved blob 596be47807c102300e9d810e51db277409f9687e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-018 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/BerryImu/BerryImu.cpp` | overlap-review | superseded | Exact saved blob 2516e89c12d01a0cf816b00340c7f052ef3a67b6 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-019 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/BerryImu/BerryImu.h` | overlap-review | superseded | Exact saved blob 1c3b015209a6c8c4a762173d6aa7f7712ef0548b is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-020 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/BodyControl/BodyControl.cpp` | overlap-review | superseded | Exact saved blob dc2bb5a54b7c446c90c70380b6200aec8debee0f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-021 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/BodyControl/BodyControl.h` | overlap-review | superseded | Exact saved blob bf8b2bdb8320aae934d2181300506dda0bdef4f2 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-022 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/BodyControl/MotorHeartbeat.h` | overlap-review | superseded | Exact saved blob 9a540b3c9fbc937086b973afcae8fdabe5a69352 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-023 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/CliffGuard/CliffGuard.cpp` | overlap-review | superseded | Exact saved blob dec3e0ee9998cffc61a9d3059559ffa352456e87 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-024 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/CliffGuard/CliffGuard.h` | overlap-review | superseded | Exact saved blob cf0d2f0f89a80a00a42455ab856017409fb41ae0 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-025 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/ExpansionTouch/ExpansionTouch.cpp` | overlap-review | superseded | Exact saved blob 18ef16ea6f31cfcfac9f9c3da3815114aacab3dd is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-026 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/ExpansionTouch/ExpansionTouch.h` | overlap-review | superseded | Exact saved blob 205b34c3966436bdcc0c31502650fe24f01628e8 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-027 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/PulsePad/OpticalRaw.h` | overlap-review | superseded | Exact saved blob f4ad5d2f5f43a4d4aa711d64c0b765141a9af993 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-028 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/PulsePad/PulsePad.cpp` | overlap-review | superseded | Exact saved blob 1c85f9f2b971d364f138baade5aaecb674225e0d is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-029 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/PulsePad/PulsePad.h` | overlap-review | superseded | Exact saved blob 23e062ec00085acc2768106ff3c8da8613f68651 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-030 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/TerminalIr/NecBurst.h` | overlap-review | superseded | Exact saved blob ac11783d31defdb5ad75dc57b3d8ddcc063b2c40 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-031 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/TerminalIr/TerminalIr.cpp` | overlap-review | superseded | Exact saved blob 83bc63c4cdb455fe21b3d5c687f0d99600f580c5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-032 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/TerminalIr/TerminalIr.h` | overlap-review | superseded | Exact saved blob 99bfd327b0e85d81cbc07d2bf414fa7750d13fb0 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-033 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/TofBus/RangeScanOrder.h` | overlap-review | superseded | Exact saved blob 79330bae2790f0a5350434991b838908d93740a4 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-034 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/TofBus/TofBus.cpp` | overlap-review | superseded | Exact saved blob bfbd0b4216a3110bcaa036f53d7ade0a519332db is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-035 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/lib/TofBus/TofBus.h` | overlap-review | superseded | Exact saved blob ef1b55f5fd680852ebfcbff7c02d4eecdddac327 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-036 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/platformio.ini` | overlap-review | superseded | Exact saved blob c5bb2a3265468c3f38b3f368aec1e963913af4ad is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-037 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/src/main.cpp` | overlap-review | superseded | Exact saved blob c4895e82dec708fed254e69d6238ef052271f267 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-038 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/src/vl53l0x_bench.cpp` | overlap-review | superseded | Exact saved blob 3d8b745e2282f4f6ffb7d706e7a5c06754ed9ab5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-039 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/accessory_math_tests.cpp` | overlap-review | superseded | Exact saved blob 1141127cd172cb425e91931880ee0adda125180b is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-040 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/berry_imu_register_tests.cpp` | overlap-review | superseded | Exact saved blob 1e9469ec84480f6f7b8305d97cbee78ec566c11f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-041 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/berry_imu_tests.cpp` | overlap-review | superseded | Exact saved blob 65a4429af1b730d423a5d47bc28efd3a9bb61853 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-042 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/cliff_tests.cpp` | overlap-review | superseded | Exact saved blob 616f10068325d9750380925adbc047965d1ac36c is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-043 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/fakes/Arduino.h` | overlap-review | superseded | Exact saved blob b9f21e87725c648bb59f637fa145e7c9d94cf7bb is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-044 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/fakes/VL53L0X.h` | overlap-review | superseded | Exact saved blob 1116caa011c44fd780958f5f6ac62da38ad153d4 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-045 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/fakes/Wire.h` | overlap-review | superseded | Exact saved blob 42d9620c9b777426f60bab3449cb6fe5c00aa955 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-046 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/guarded_body_tests.cpp` | overlap-review | superseded | Exact saved blob 4b07e0624dc47d9fb26df2247b198659d5d8f069 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-047 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/haptic_mcp_bus_tests.cpp` | overlap-review | superseded | Exact saved blob 135b490410d3d96a1a38dec0e2b4c5a1fa5cf170 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-048 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/haptic_pulse_tests.cpp` | overlap-review | superseded | Exact saved blob 45032ce0cd4c09fd08b52d12e272de49e2a3c2ec is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-049 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/imu_fakes/Wire.h` | overlap-review | superseded | Exact saved blob 07562033e0a637e36df2aa580ed161213bbc6b1d is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-050 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/motor_heartbeat_tests.cpp` | overlap-review | superseded | Exact saved blob cd2988cfa1337509289faab38468ec7f7c80c03d is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-051 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/optional_i2c_io_tests.cpp` | overlap-review | superseded | Exact saved blob a65bb19b1cf53e4735e0f39c6576014b3e5e00ea is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-052 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/pack_current_tests.cpp` | overlap-review | superseded | Exact saved blob 8ed323642227e5374ea221a2fb0739fb63c590e6 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-053 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/pn532_frames_tests.cpp` | overlap-review | superseded | Exact saved blob e91576a42e01ccb8b09c0d62c58d7d63702b5bbe is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-054 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/pulse_raw_tests.cpp` | overlap-review | superseded | Exact saved blob e6cdf4241e09c24e0d695b8fc0ebeec611b41ea5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-055 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/range_scan_tests.cpp` | overlap-review | superseded | Exact saved blob e146643e2d6fc1f0347316c16a7b5949b6e5d6be is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-056 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/terminal_ir_tests.cpp` | overlap-review | superseded | Exact saved blob 8fcdab82b59732d6a7a6a6c598603e300d13600b is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-057 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/body/tests/tof_mux_tests.cpp` | overlap-review | superseded | Exact saved blob 578192970b0e6e54c454b714b67e4909a35c4499 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-058 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/dock/platformio.ini` | overlap-review | superseded | Exact saved blob c7dcf0e7c38f0014383d8f82355eabc3602bc392 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-059 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/dock/src/main.cpp` | overlap-review | superseded | Exact saved blob 0a82ccf2fd4872ca995a2fd972f564d6d632bd50 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-060 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/install_overlay.py` | overlap-review | superseded | Exact saved blob 094488c4a5bd115091d68dfcefd89043e48fd420 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-061 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/modular_snapshot.inc` | overlap-review | superseded | Exact saved blob 174c21232bdb17394ba2206d0736cbd7ea3cc08e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-062 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/overlay/real_touch_edges.h` | overlap-review | superseded | Exact saved blob 73ebd11b49a7b19c1861b9828206903b14c95546 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-063 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/overlay/robot_bridge.cc` | overlap-review | superseded | Exact saved blob 1b3039f108c3401059792842e6311283520a1b7e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-064 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/overlay/robot_bridge.h` | overlap-review | superseded | Exact saved blob 613ea987d138b71ba0abbe73897eaf1473dbfd5b is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-065 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/overlay/robot_protocol.h` | overlap-review | superseded | Exact saved blob d5c1b4d413c06c870fdfc0b77d2308aaa5fadb7a is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-066 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/overlay/stackchan_behavior.hpp` | overlap-review | superseded | Exact saved blob f4243c39ce86baaed7cc0b4dff7ad628d486bff0 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-067 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/private_config.py` | overlap-review | superseded | Exact saved blob 4fc9754cbcfc6f0b864ebcb82486aae371a3b38f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-068 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/sense/README.md` | overlap-review | superseded | Exact saved blob 3a4cf96407b358ce0cca3a66ec482d37459482c2 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-069 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/sense/config.h` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-070 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/sense/config.json` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-071 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/sense/desk_robot_sense.cc` | overlap-review | superseded | Exact saved blob 935da9365842a271c3f2c9c69348721fba029c07 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-072 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/sense/reference_timeline.h` | overlap-review | superseded | Exact saved blob e25c2d4d114d7ceaf5ac46f32bdae7f71e59ea85 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-073 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/sense/sense_reference_codec.cc` | overlap-review | superseded | Exact saved blob 40046a7f49b01df8879992597f73a387499af86a is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-074 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/sense/sense_reference_codec.h` | overlap-review | superseded | Exact saved blob 2a1854c0af8e68aa9d42e90009cdc013c81442eb is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-075 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/tests/protocol_test.cc` | overlap-review | superseded | Exact saved blob 21d80f7b8b4e7f819d6f21b1b475970ec2e24ddf is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-076 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/tests/reference_timeline_test.cc` | overlap-review | superseded | Exact saved blob c6420fe81b670c5ee011ee6f0ec4a1fb0cb3bfb4 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-077 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/tests/snapshot_test.cc` | overlap-review | superseded | Exact saved blob 6ff8f002adfe6365f9c73c986b23f5c3faa6928b is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-078 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/tests/test_overlay.py` | overlap-review | superseded | Exact saved blob 9d7010f24521fe5d95df6a90513d0b326c770834 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-079 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/head/tests/test_sense.py` | overlap-review | superseded | Exact saved blob 72849fea34d436511fa5efae8c29b848d8a87bad is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-080 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/room_station/README.md` | overlap-review | superseded | Exact saved blob a00d2d2950aff5ff7d8a088ac8693f6994b142f7 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-081 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/room_station/platformio.ini` | overlap-review | superseded | Exact saved blob 60544978e79f0fcf4946e7ceead48e60630a4bc2 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-082 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/room_station/src/main.cpp` | overlap-review | superseded | Exact saved blob f20ffbdbbdaf0ef0ff3bf2ec8a974b9558f14595 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-083 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/room_station/src/soil_sample.h` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-084 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/room_station/src/thermal_pixels.h` | overlap-review | superseded | Exact saved blob b1c38da57be7db1956d4dafe21d7ed9860433fa8 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-085 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/room_station/tests/soil_sample_tests.cpp` | overlap-review | superseded | Exact saved blob 9ddc1a33016ce01cb76d68f9b070225baf9fbc8b is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-086 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/firmware/room_station/tests/thermal_pixels_tests.cpp` | overlap-review | superseded | Exact saved blob ccd0f47ae6060ad03bb6e1406a75a7be8b29a5f1 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-087 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/server/configure.py` | overlap-review | superseded | Exact saved blob a883e3150b9930cc7ecdf5b5c1bd1fb5a3371a18 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-088 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/server/install_overlay.py` | overlap-review | superseded | Exact saved blob 7a2e140b2178ecd4c8dbb77f4f0dd70694d508be is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-089 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/server/overlay/desk_robot_bridge.py` | overlap-review | superseded | Exact saved blob a29de9130c35a3624e58c0b11eb51b5ed6be84f3 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-090 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/server/overlay/desk_robot_native_omni.py` | overlap-review | superseded | Exact saved blob 630342c5f380f819f34131775938c1f03ac556a5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-091 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/server/overlay/desk_robot_tools.py` | overlap-review | superseded | Exact saved blob 4fe1d40007c5f566bb6051c923821a5125f9b989 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-092 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/server/overlay/desk_robot_voice_intents.py` | overlap-review | superseded | Exact saved blob 75dffa98efe6c1f8ca26c2fd4a3d9901865ef653 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-093 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/api.py` | overlap-review | superseded | Exact saved blob 59f17436644f0d7f05a75a1b5b9246ee6d5bb5b2 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-094 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/aux.py` | overlap-review | superseded | Exact saved blob c5a87c94eb2ba46e4f5e165093412b2926bc2b31 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-095 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/brain_context.py` | overlap-review | superseded | Exact saved blob 60519bc8f5d005d0ecbdf791b4acfca8d35a677e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-096 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/calibration.py` | overlap-review | superseded | Exact saved blob 0eb005e6df1adc05c8fc13673cdc5e37995ac384 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-097 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/cli.py` | overlap-review | superseded | Exact saved blob 742c59a759fcfbfd49857676da2dd25c533e3ab5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-098 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/config.py` | overlap-review | superseded | Exact saved blob 5dfd2884fa258f776591516c6dd2c62dee677233 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-099 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/controller.py` | overlap-review | superseded | Exact saved blob 1cd680373e28d10709afb459d769515e4cb00fcd is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-100 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/conversation.py` | overlap-review | superseded | Exact saved blob ace09efa0ce13f0842a5c10631bc2e691e99b639 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-101 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/dock_evidence.py` | overlap-review | superseded | Exact saved blob 071b41e2c140c241bc958a975265b588f037a760 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-102 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/dock_ir.py` | overlap-review | superseded | Exact saved blob 78cde93b89eace19caf2d096607da9e04b78f82a is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-103 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/dock_runtime.py` | overlap-review | superseded | Exact saved blob 7232059183e2414199216967dafb50b07a3cbacd is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-104 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/dock_vision.py` | overlap-review | superseded | Exact saved blob f49a46043167a5b91bcea92861c861cd4f6e6bb0 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-105 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/grasp_feedback.py` | overlap-review | superseded | Exact saved blob 0d06c32721a2a62c315f2ff2fd86caf57ef7701f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-106 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/handling.py` | overlap-review | superseded | Exact saved blob 53431c6a4c881f163216e8ea03ae40d50b3a77e9 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-107 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/live_voice_events.py` | overlap-review | superseded | Exact saved blob 522ec1eaad244e0978a57538a178ab32b2e82c21 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-108 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/memory.py` | overlap-review | superseded | Exact saved blob 82c176e96fc42e87bc8b8039be42bd1595b202b2 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-109 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/multimodal.py` | overlap-review | superseded | Exact saved blob db920176f1abab86b8c4386e045285656d195acc is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-110 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/pet.py` | overlap-review | superseded | Exact saved blob b9a235016f9273762234b721645f70cb222e173e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-111 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/realtime_omni_protocol.py` | overlap-review | superseded | Exact saved blob 8fa7852771df630a8d9828d9d8d6c40a93c226c5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-112 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/room_station.py` | overlap-review | superseded | Exact saved blob b7dec459a2ba9d7d4f31882336b558cc6acfb871 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-113 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/runtime.py` | overlap-review | superseded | Exact saved blob 87944621a4108b0287f374c70a64c1ad9ecfd570 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-114 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/sensor_event_contract.py` | overlap-review | superseded | Exact saved blob c762b8c7fecd75c4b6b7c77dce84bfeee2af3ffe is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-115 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/side_ranging.py` | overlap-review | superseded | Exact saved blob 28491e33c5b4572965ca785571c341b8da298546 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-116 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/simulator.py` | overlap-review | superseded | Exact saved blob 367745c1515d6e3b1cbf24e55d137c807095d026 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-117 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/soil_calibration.py` | overlap-review | superseded | Exact saved blob 6a50dbbe94fb08866500ff3a300b69343e1342e0 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-118 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/streamed_ollama.py` | overlap-review | superseded | Exact saved blob 626e83fc4f0ed777a195b41f852f526945f6a859 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-119 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/tof_optics.py` | overlap-review | superseded | Exact saved blob b142fef93941b143795b869e842eaae09b4b4a58 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-120 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/transport.py` | overlap-review | superseded | Exact saved blob 9f757500d2ffe5efdb8c3c8f6ebd132cfe1cdecd is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-121 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/laptop/src/desk_robot/vision.py` | overlap-review | superseded | Exact saved blob 4dd13061da422c81d180de352b52d41052a1b374 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-122 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/pyproject.toml` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-123 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/bench_head_camera.py` | overlap-review | superseded | Exact saved blob ec57b6dbf4cad1b93a02c93aa838292aad2d2947 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-124 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/calibrate_dock_camera.py` | overlap-review | superseded | Exact saved blob 8de46104b3872c8ea4d910ec868bb2518a83f11c is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-125 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/calibrate_handling.py` | overlap-review | superseded | Exact saved blob ce2c99bf9e62c218059fb80f1a8375191feee660 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-126 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/calibrate_jaw_fsr.py` | overlap-review | superseded | Exact saved blob 88d552b9235a3a846dc55a536a4956786416b3d3 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-127 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/calibrate_side_ranges.py` | overlap-review | superseded | Exact saved blob cbcf5b9b4261555bdc06d2cf11c65d3a93fd1b6f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-128 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/calibrate_terminal_ir.py` | overlap-review | superseded | Exact saved blob bcec4d5974c7dc229aef1db59383139f2ca34433 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-129 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/capture_dock_checkerboard.py` | overlap-review | superseded | Exact saved blob 79c2b8ce5170609075429f32e37f78385c13fadb is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-130 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/capture_handling_trials.py` | overlap-review | superseded | Exact saved blob ce5c00131362a0a5537ca35bb516ea949d505ebc is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-131 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/check_barge_in_trials.py` | overlap-review | superseded | Exact saved blob 8840ff1feae46421a84cb5c065a4b7ea4da9e6f8 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-132 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/cliff_mount_preflight.py` | overlap-review | superseded | Exact saved blob 909f1de66d766091c0f8f3daad4889b89cbe0bba is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-133 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/emit_wiring_manifest.py` | overlap-review | superseded | Exact saved blob 8e4805a85d4cfdc1cd73ec0ed3a5bd0f5c932729 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-134 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/estimate_aec_delay.py` | overlap-review | superseded | Exact saved blob 969f0b4d754911183ca01a36c5933ddc1b06ffb9 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-135 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/export_fit_kit.py` | overlap-review | superseded | Exact saved blob 4a497984a010837079445497cc89a81eb271f89f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-136 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/i2c_electrical_preflight.py` | overlap-review | superseded | Exact saved blob 2c1145980a5ae34775d415d67b9778cdc96815d7 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-137 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/omni_duplex_smoke.py` | overlap-review | superseded | Exact saved blob 84325fda09480d9e2c3796c80f50f498857aedb0 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-138 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/power_preflight.py` | overlap-review | superseded | Exact saved blob 6e9bd73d06b0d268ad6e8a98e3a84e169bff3390 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-139 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/procurement_release.py` | overlap-review | superseded | Exact saved blob 09084a02492e52c0e9a1a029edce2d54426e52f4 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-140 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/screen_vendor_battery_harness.py` | overlap-review | superseded | Exact saved blob ecb97912dba0e28b2a7b7fd2400b8dffe816f8c3 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-141 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/serial_bench.py` | overlap-review | superseded | Exact saved blob 6bc17d05f2318704ae480fa1d995f31194a8fe6f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-142 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/scripts/verify_system.py` | overlap-review | superseded | Exact saved blob 1dcde61124427e8639b33e3dea73ea0bbafb5bb8 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-143 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_aec_delay_estimation.py` | overlap-review | superseded | Exact saved blob 64bd1c09e6fd6e98878aadf7864f6434f382c48f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-144 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_api_conversation.py` | overlap-review | superseded | Exact saved blob b39aa21f494c94448f624a4d26267a99a10a4f7f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-145 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_assembly_harness.py` | overlap-review | superseded | Exact saved blob 6c9703241bc21fdb701ae1a4b20fbad60ec5756d is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-146 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_aux_telemetry.py` | overlap-review | superseded | Exact saved blob fdcb22d99b555b9c1eaa6ca61343555b80161db6 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-147 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_barge_in_trials.py` | overlap-review | superseded | Exact saved blob 439fd086f1a72e57fb241b9f858189c15574fc6b is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-148 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_bench_head_camera.py` | overlap-review | superseded | Exact saved blob a3c835a5494707a88b2e73b473cf1c5af2178a88 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-149 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_brain_context.py` | overlap-review | superseded | Exact saved blob b0fb77e08c031086e58d08ce88c55e1e7504ea2a is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-150 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_brain_core_memory.py` | overlap-review | superseded | Exact saved blob b1d10f6b90f447f6b49aed5e502553dadd03c14b is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-151 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_brain_memory_retrieval.py` | overlap-review | superseded | Exact saved blob 67ef9438e89bf7642d62b8f7820cb5977e3d547e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-152 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_calibrate_dock_camera.py` | overlap-review | superseded | Exact saved blob e30c0d776ad2f730724d8ffff64605480f78d292 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-153 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_calibrate_handling.py` | overlap-review | superseded | Exact saved blob 1550b1169d34e03b1d31105318a6be904a11ff14 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-154 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_calibrate_side_ranges.py` | overlap-review | superseded | Exact saved blob 798a0fc73c1fef852454f4e87c9180d8713c9de6 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-155 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_calibrate_terminal_ir.py` | overlap-review | superseded | Exact saved blob a850ade7b771258d8c677182f2d2744767f25c77 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-156 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_capture_dock_checkerboard.py` | overlap-review | superseded | Exact saved blob 7aaa3113313736bcf7a42e661760522956fb7c5e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-157 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_capture_handling_trials.py` | overlap-review | superseded | Exact saved blob 0a4e46de850cb53401a6e28a3cf956ef9a2dc804 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-158 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_cli_live.py` | overlap-review | superseded | Exact saved blob d9e5e55622d2d5a05d77575a44dbf108be7ace87 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-159 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_cliff_mount_preflight.py` | overlap-review | superseded | Exact saved blob 198418c54beeb4f6402dad37ae15668fe349a84f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-160 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_complete_component_ownership.py` | overlap-review | superseded | Exact saved blob bb55a28b3686ef456e1c82da3cf79d6235e6dcc2 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-161 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_control.py` | overlap-review | superseded | Exact saved blob 979b50fe86b9a284a9e2e9616b07d5428dd012b4 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-162 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_dc_motor_watchdog_contract.py` | overlap-review | superseded | Exact saved blob a2925a23a8edee496a9dfda2583035cd4d317985 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-163 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_dock_beacon_motion_gate.py` | overlap-review | superseded | Exact saved blob a3fe0ea624561977a30443d973221fd23137e515 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-164 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_dock_beacon_reference.py` | overlap-review | superseded | Exact saved blob b9ed06b31b14d1928d1f5ea4cb7d5216bedbaefe is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-165 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_dock_charge_pins.py` | overlap-review | superseded | Exact saved blob ecac90bf74ff25f547657d7e6e6bdbc7c6a32cea is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-166 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_dock_evidence.py` | overlap-review | superseded | Exact saved blob 79973a9ce80ff66f3786b3b1e5607123891202c6 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-167 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_dock_ir.py` | overlap-review | superseded | Exact saved blob f6b28c398d99d5e851a40cc8b343b39c9e08093a is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-168 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_dock_motion.py` | overlap-review | superseded | Exact saved blob 4ab69cd80dbfa380f34fd4e072772e3dcd79a8c2 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-169 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_dock_runtime.py` | overlap-review | superseded | Exact saved blob 1adeee25d6b3fc1d96246d4f4b50c54a6ef96761 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-170 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_dock_vision.py` | overlap-review | superseded | Exact saved blob f62eb6a9823430d29c69560ea476475dd574446f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-171 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_export_fit_kit.py` | overlap-review | superseded | Exact saved blob 604ef70777f5c6c5aff1359de09efb6a3263f924 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-172 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_fleet.py` | overlap-review | superseded | Exact saved blob 0bb23bb087ce7575bbff7fc2206b76453a6617ff is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-173 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_full_feature_plan.py` | overlap-review | superseded | Exact saved blob 0d4a386cf32b8f54896fc647e124f32fca3e96a7 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-174 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_full_purchase_register_integrity.py` | overlap-review | superseded | Exact saved blob 9b42518b62aee5876e7538cc4d1851725e8c1516 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-175 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_fusion_scaffold.py` | overlap-review | superseded | Exact saved blob 7e33d50205ca0acd6dcbf696adf699940a3e0abc is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-176 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_grasp_feedback.py` | overlap-review | superseded | Exact saved blob 7ca835a57b7c21b599958a88a368ac31beab13c2 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-177 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_handling.py` | overlap-review | superseded | Exact saved blob ab339491662f5d9fccc26e31e1a97920e7cf68ac is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-178 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_handling_integration.py` | overlap-review | superseded | Exact saved blob b4ab24207ddb78cb3af8c80da45515b0ae307c98 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-179 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_haptic_wiring_contract.py` | overlap-review | superseded | Exact saved blob 70585871fe1490a99dc71fa8d0d7801682a3fc4b is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-180 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_head_camera_bench.py` | overlap-review | superseded | Exact saved blob 68f7cea98d43afb09da85d0a1d9a4ab08a732ff3 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-181 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_head_identity.py` | overlap-review | superseded | Exact saved blob 037ad7048ddb22d41103208efb588513b1002e7a is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-182 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_i2c_electrical_preflight.py` | overlap-review | superseded | Exact saved blob d4c5a189e9a4180e6196cb13c8e2f9d4d9efd8f0 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-183 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_integrated_1s_power_stack_contract.py` | overlap-review | superseded | Exact saved blob 59c467ce51ecfe41ac86c5a35bf8ccfdd815cec7 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-184 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_integration_contracts.py` | overlap-review | superseded | Exact saved blob a558ce0a62b5673583459ec006857591782f94a4 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-185 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_jaw_calibration.py` | overlap-review | superseded | Exact saved blob bb5b21623dfe1c911492e6eca14b581eb8957b0e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-186 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_live_voice_events.py` | overlap-review | superseded | Exact saved blob d706d689ef6cc9027bb3bb374ab39456b9ccb64f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-187 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_memory_duplicate_identity.py` | overlap-review | superseded | Exact saved blob a7846cfb26209664d0e624b3a51fb57b437b2b92 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-188 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_memory_identifier_types.py` | overlap-review | superseded | Exact saved blob 74ac7f01dba6118099418c5bee0baec52a6ab349 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-189 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_memory_numeric_bounds.py` | overlap-review | superseded | Exact saved blob b71fe4e73cb9f1acc972a3ff0bc2e52673d310d0 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-190 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_memory_robot_identity_types.py` | overlap-review | superseded | Exact saved blob 55a9e9458980b1de1763d72eb027711ae41ba6a5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-191 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_multimodal.py` | overlap-review | superseded | Exact saved blob 94c486d8b1a9c4b5d12a0fedb6ef4d1b5f8160f2 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-192 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_multimodal_api.py` | overlap-review | superseded | Exact saved blob 01c42373fe455cd58ce32c7f7832e4a19e39fd33 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-193 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_native_omni_xiaozhi.py` | overlap-review | superseded | Exact saved blob 4ffc5bcf2f8f6f1f77c11232f3e4c45983b919d0 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-194 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_omni_duplex_smoke.py` | overlap-review | superseded | Exact saved blob 9bb0f75f36a5921de9ba2426107abe4d3c1053bb is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-195 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_original_html_provenance.py` | overlap-review | superseded | Exact saved blob 38eed9a2a27453a4bae9e74a0e1a0214f926313f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-196 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_pet.py` | overlap-review | superseded | Exact saved blob c398fef856ec1bcdf0e26ce655e56b7529f9057d is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-197 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_playbook_procedure_trace.py` | overlap-review | superseded | Exact saved blob f642e6cfd05d8b7ac73e7be9532c8438eed767e6 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-198 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_power_preflight.py` | overlap-review | superseded | Exact saved blob 3ff53424cff6a1ba83330962c74e231c4deb3bb1 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-199 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_proactive_fleet_event_identity.py` | overlap-review | superseded | Exact saved blob c2a1839fcd6146c273db9ad2ebeb9e86b0833593 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-200 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_procurement_release.py` | overlap-review | superseded | Exact saved blob 968c3825096d4be0c570f910373fa87d229166d6 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-201 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_realtime_omni_protocol.py` | overlap-review | superseded | Exact saved blob 14d1b194d03e93235d5a2a7564e709c4600156be is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-202 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_records_budget.py` | overlap-review | superseded | Exact saved blob 19f9eff3f83eee2253ca5c553aedce513432f540 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-203 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_room_context_backpressure.py` | overlap-review | superseded | Exact saved blob 5e2b1fe9fcff279b560bf6559d108b30814f0729 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-204 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_room_station.py` | overlap-review | superseded | Exact saved blob e37972e4772801de6ce35e6030efa35312adb4a8 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-205 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_room_station_full_profile.py` | overlap-review | superseded | Exact saved blob ecad383d0be55f82d14447c00d63f041f572de50 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-206 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_runtime_room_shutdown.py` | overlap-review | superseded | Exact saved blob c6d902ba5c265a56ea1ac2df44081f71e7834768 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-207 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_runtime_voice_priority.py` | overlap-review | superseded | Exact saved blob a40cf32643157b86f6afcb0dac9ec378b179bd46 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-208 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_server_bridge.py` | overlap-review | superseded | Exact saved blob b224c7774eb57196fc1079984c2ba847edb38c25 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-209 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_side_ranging.py` | overlap-review | superseded | Exact saved blob 06a46533a13dcdbb0ec49dfd015d43947dad48bc is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-210 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_soil_calibration.py` | overlap-review | superseded | Exact saved blob dbebf01712cba3bf7a6803b48294c8a9ca0aea2d is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-211 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_stop_transport_failure.py` | overlap-review | superseded | Exact saved blob be34715666c7255fb761f2dd34fe906dc85c520e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-212 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_streamed_ollama.py` | overlap-review | superseded | Exact saved blob fa419a3bd272f2626cb143195f7e22115f46d2ca is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-213 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_tof_optics.py` | overlap-review | superseded | Exact saved blob 28db134c4f1cf60d2cbfed10604d17179a71dcb8 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-214 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_transport_calibration.py` | overlap-review | superseded | Exact saved blob 4e085ce7c14d25fcab5e0c9ff424dbce6338dfbe is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-215 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_vendor_battery_harness.py` | overlap-review | superseded | Exact saved blob 19ebf5c5ed3061df43b46118cb8911acf98ccbdd is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-216 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_verify_system.py` | overlap-review | superseded | Exact saved blob fa7d6ddbda47607c7e64e229be0a201b5dbd05b0 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-217 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_vision_worker.py` | overlap-review | superseded | Exact saved blob ee4e884d1af5b051c883e04d493fc5a1aaf8639d is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-218 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_voice_memory_reuse.py` | overlap-review | superseded | Exact saved blob 0378db2eafd346c6b29728290d9a9f48209cb6d7 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-219 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_xiao_power_integrity.py` | overlap-review | superseded | Exact saved blob de5690dd70741004320cca153e8fe403ca26c80c is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-220 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_xiaozhi_intent_guard.py` | overlap-review | superseded | Exact saved blob bf766482f5897d68fac8a73c19fd458c77e4b654 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-221 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_xiaozhi_pickup_target_types.py` | overlap-review | superseded | Exact saved blob cd3cabeee1548d8631dcb4e522f6d26b17fce78c is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-222 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_xiaozhi_streaming_profile.py` | overlap-review | superseded | Exact saved blob 33f1e558cf026269532051370056ed6d20a5c53e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-223 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/tests/test_xiaozhi_tool_resilience.py` | overlap-review | superseded | Exact saved blob 4d4909dc07302161c5ae02cac8558e9c126fba01 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-224 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `code/uv.lock` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-225 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/ATTRIBUTION.md` | overlap-review | superseded | Exact saved blob 1321c27a0f4cc90322f237c37412b21705735180 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-226 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/PLAN.md` | overlap-review | superseded | Exact saved blob 909118f506f917df698a027b7b6cf11b449b279e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-227 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/README.md` | overlap-review | superseded | Exact saved blob 812b51b237dec5a7a0233f55a3cb6997b00b1ec0 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-228 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/FUSION_MEASUREMENT_SHEET.md` | overlap-review | superseded | Exact saved blob 0ba4b8af62094ddcbdd54de5aaf199cbaaf82cb8 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-229 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/FUSION_ONE_ROBOT_ASSEMBLY.md` | overlap-review | superseded | Exact saved blob fc5626835b2c0bfbdb93ede7cc33af0eebb09649 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-230 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/originals/smars-stepper/README.md` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-231 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/remixes/README.md` | overlap-review | superseded | Exact saved blob 42d9e438d233cb6b5c12edbb02dd1fa249814f69 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-232 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/remixes/dock/README.md` | overlap-review | superseded | Exact saved blob 4860bd32c8a8892b87d612a61aff3dbf267f0521 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-233 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/remixes/dock/dock_passive_fit.scad` | overlap-review | superseded | Exact saved blob 88a1f35f285f5f076dbb2de712bc61e47748f215 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-234 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/remixes/fusion_assembly_scaffold.py` | overlap-review | superseded | Exact saved blob 6e324568d7579d854f1f70c6f2d9bddea80c82e4 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-235 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/remixes/fusion_one_robot_scaffold.py` | overlap-review | superseded | Exact saved blob 9be76ee08dee90d75d977a0aeb7dcde18afa1b39 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-236 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/remixes/mg90s_pocket_fit_gauges.scad` | overlap-review | superseded | Exact saved blob d3e09e1dddfc5609ef55f9104b7e4c6e987bcb94 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-237 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/remixes/one_robot_adapter_kit.scad` | overlap-review | superseded | Exact saved blob 870f146d4b97e021e1f525f77b04f1b8af8fc09c is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-238 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/remixes/one_robot_adapter_kit_README.md` | overlap-review | superseded | Exact saved blob a9a24a7baf415f38272146e7f10d29e2b9b23b3b is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-239 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/remixes/remaining_fit_gauges.scad` | overlap-review | superseded | Exact saved blob 540201b724adc2d68dd6ca69ba308d79d7474a81 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-240 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/remixes/speaker_rect_fit_gauge.scad` | overlap-review | superseded | Exact saved blob c78d400d0e1c516ffb6760311a0003dc792c1276 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-241 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/cad/remixes/vl53l0x_gy530_fit_gauge.scad` | overlap-review | superseded | Exact saved blob 933c28e31f241390c97ab45be1ea543dbcd1e30a is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-242 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/decision-log.md` | overlap-review | superseded | Exact saved blob a1716760c35d61343f9ecd548748eb2e6b5ecebc is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-243 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/audio-barge-in.md` | overlap-review | superseded | Exact saved blob 2c2a784103d646df2c1c66e12c4c08d416e5bf8a is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-244 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/build.md` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-245 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/firmware-foundation.md` | overlap-review | superseded | Exact saved blob 29149d8cefc9067547573746d20aa8616a84a38d is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-246 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/five-robots.md` | overlap-review | superseded | Exact saved blob 1d9de620cd31f131c73547c2e0c539379f40356f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-247 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/force-feedback-gripper.md` | overlap-review | superseded | Exact saved blob df235edf2bd2be3321c9311947997313513b566d is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-248 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/imu-handling.md` | overlap-review | superseded | Exact saved blob ba53746bd2a66df16110a3ccb8d1c9e9f874f5df is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-249 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/interfaces.md` | overlap-review | superseded | Exact saved blob b35ef24f2631fbb4f8c2ff1679c8710500c386ac is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-250 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/jaw-calibration-helper.md` | overlap-review | superseded | Exact saved blob b24e7ed624fb50ab8bc6cb0dd6e1f844a8e91e75 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-251 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/live-conversation.md` | overlap-review | superseded | Exact saved blob 3216f85a182092080835d9490a8e5b83324402ae is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-252 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/minicpm-native-realtime-backend.md` | overlap-review | superseded | Exact saved blob 966afc59e0a8116128d9e7d6047934a88c55151c is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-253 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/modular-head.md` | overlap-review | superseded | Exact saved blob a6e220b8e01c3b4cfd7f3e7593d9ef77db6c66f1 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-254 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/multimodal-voice-video-orchestration.md` | overlap-review | superseded | Exact saved blob e11ecfc140c2550db329a1f764de2436e0ef19f5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-255 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/pickup-and-two-robots.md` | overlap-review | superseded | Exact saved blob b258916d2a72ece96a24ea45b363df2f99fdd357 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-256 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/sense-aec-port.md` | overlap-review | superseded | Exact saved blob 23c70b3649d85ffa7f43413fa86a1b2f12981be8 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-257 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/side-ranging-proactive-perception.md` | overlap-review | superseded | Exact saved blob a92bfa1747dad29a5863130e3322dabc25deefd7 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-258 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/xiaozhi-natural-full-duplex.md` | overlap-review | superseded | Exact saved blob 6d08f84a38e5b6c2f4caac8d8150ce3a683b8c59 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-259 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/xiaozhi-voice-event-integration.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-260 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/guides/xiaozhi-voice-memory.md` | overlap-review | superseded | Exact saved blob 67c94948b205c13f44420956323488acec3ee5d2 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-261 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/2026-11-16-complete-63-row-integration-audit.md` | overlap-review | superseded | Exact saved blob 714c743f51059d28c788bc5c55c045fb17722688 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-262 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/2026-11-16-five-pet-purchase-register.md` | overlap-review | superseded | Exact saved blob 0aafa6bbdddb46560d1b310d42d3832b9cfd4ae5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-263 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/2026-11-17-one-pet-protected-power-circuit.md` | overlap-review | superseded | Exact saved blob 242a06417d9c38b4965c0585e27d0dd9438f736e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-264 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/2026-11-17-protected-pack-and-connector-audit.md` | overlap-review | superseded | Exact saved blob b15dd16d46d0fac2f57f5a7b052f03787df999a1 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-265 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/2026-11-17-proven-upstream-crosscheck.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-266 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/2026-11-17-sixteen-lane-i2c-electrical-review.md` | overlap-review | superseded | Exact saved blob 996b38ccec2a4719f23bb1fba9b68fff46af8238 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-267 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/2026-11-17-vl53l0x-cliff-geometry-release.md` | overlap-review | superseded | Exact saved blob c46914f3c32134f2e1b3bd86ccc6d0db19fcf2fe is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-268 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/bom.json` | overlap-review | superseded | Exact saved blob 550eb9cb629d982f11655f2c09ea63098ba8ac84 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-269 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/charging-design-and-validation.md` | overlap-review | superseded | Exact saved blob 70086a6d503a887b0c981d0d51cf943c1cd18cb5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-270 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/complete-shopping-checklist.md` | overlap-review | superseded | Exact saved blob 0f138cf47e72af3c137028282a1328833f0020c8 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-271 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/dc-motor-independent-watchdog.md` | overlap-review | superseded | Exact saved blob 69c7e497c1ba4a03b6e9698471ff516a94bf4616 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-272 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/fleet-components.csv` | overlap-review | superseded | Exact saved blob d0ee78def1964f2f8a2c2214f780e0ede29777f6 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-273 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/fleet-inventory.json` | overlap-review | superseded | Exact saved blob 5c66aa0df6a1346f18d70242096e29c7e4bc4e6c is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-274 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/full-63-role-source-ownership.json` | overlap-review | superseded | Exact saved blob d48a531b02b4f07d5e401eec72f40b5ea3fa58d5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-275 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/full-feature-plan.json` | overlap-review | superseded | Exact saved blob 2cdd4a6e7b91caa896154c636e74ae2bfd041e1e is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-276 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/full-feature-wiring-and-shopping.md` | overlap-review | superseded | Exact saved blob 8dff6635c30a34f540a3dc23a23263985f5fd6b5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-277 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/haptic-one-shot-wiring.md` | overlap-review | superseded | Exact saved blob e5ba5206678e8ba2d09918212f057dba7c7f47ac is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-278 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/interaction-sensors.md` | overlap-review | superseded | Exact saved blob 22acb0898ab9d667e75b825468f0f6e7f0523546 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-279 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/one-robot-inventory-and-shopping.md` | overlap-review | superseded | Exact saved blob d1bbf337a8a5453c3242dce6b64d815029e1c3a8 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-280 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/one-robot-power-gate.md` | overlap-review | superseded | Exact saved blob aeafe163cb89e9d04b5abd1d9938f71dc2b9b525 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-281 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/one-robot-signal-harness.generated.md` | overlap-review | superseded | Exact saved blob 0ad4da40c7a342159f970ab2776b361e0e98f704 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-282 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/parts.md` | overlap-review | superseded | Exact saved blob f83dc9eddf65f89e498fef734a45fe0e38aa81d7 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-283 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/photo-inventory-2026-11-04.md` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-284 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/procurement-pass-2026-11-10.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-285 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/read-only-dock-charge-pins.md` | overlap-review | superseded | Exact saved blob 98b768a0f5ac6e65ba72ffd3e6bda99c34ed2696 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-286 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/hardware/wiring.md` | overlap-review | superseded | Exact saved blob 426d4bb1a7d36b571f76ff24bab919cbfd5c69b7 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-287 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/product-definition.md` | overlap-review | superseded | Exact saved blob e5249de6a45c2b0d54c208b3c4401ece6ff8702a is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-288 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/records/verification.md` | overlap-review | superseded | Exact saved blob f23db5d8823dae372096c00dfc46d232f7fd4446 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-289 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-03-active-pet-sources.md` | overlap-review | superseded | Exact saved blob 7f7f5d282ddfa25bab1acd44fe8e07bf07d9a5e4 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-290 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-09-html-verification.md` | overlap-review | superseded | Exact saved blob 9fa7597c39563c85ab9e4ddcc2241e5c121b7d4c is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-291 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-10-active-open-source-reuse-pass.md` | overlap-review | superseded | Exact saved blob 6393af85faa1c39ef1f32b31c48a7929ea06be95 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-292 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-10-apriltag-docking-reuse.md` | overlap-review | superseded | Exact saved blob 30aef68296fa3b84f7d6bc646b2fd06ea467ee79 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-293 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-10-natural-voice-acceptance.md` | overlap-review | superseded | Exact saved blob bd4e073a5bc725d8606c73f09ad1ba47c2b7dfaa is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-294 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-10-original-html-link-and-hardware-audit.md` | overlap-review | superseded | Exact saved blob ed23d38b47f3b56974b13e0989fa8e4d711656d9 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-295 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-10-rio-aec-calibration-reuse.md` | overlap-review | superseded | Exact saved blob a43a1ef53acbb64d346b0994ca02f71931046fb5 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-296 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-12-apriltag-worker-timeout-reuse.md` | overlap-review | superseded | Exact saved blob 1d869bcdea6b8acde692a13d15c84c96b5ff846b is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-297 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-12-boost-sustained-input-qualification.md` | overlap-review | superseded | Exact saved blob 5bad0f332ba43b45bb1782066d9d8f17e852a986 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-298 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-12-bq25895-driver-dependency-and-power-path-gate.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-299 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-12-bq25895-driver-selection-boundary.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-300 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-12-live-voice-framework-reuse-decision.md` | overlap-review | superseded | Exact saved blob ed50fa2117b602b54164d775f6e54e35ffcea32c is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-301 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-12-protected-1s-charger-power-path-reuse.md` | overlap-review | superseded | Exact saved blob 8b11017db4bc1f440e427c369fac7c701d253995 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-302 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-12-terminal-dock-ir-integration.md` | overlap-review | superseded | Exact saved blob 2b4ebb63873ceff5437be1621bacddbf271d8eb9 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-303 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-12-terminal-ir-backlog-freshness-design.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-304 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-12-terminal-ir-idf44-reuse-review.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-305 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-12-xiaozhi-playback-stop-ack-boundary.md` | overlap-review | superseded | Exact saved blob 77ac9b977e792fd5d0ae45022faea31958d570a7 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-306 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-13-1s-regulator-current-qualification.md` | overlap-review | superseded | Exact saved blob 7debdf1c3447aa14d0022e516fc5103ba30a6ec2 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-307 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-13-apriltag-distortion-calibration-boundary.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-308 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-13-authenticated-turn-receipt-reuse.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-309 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-13-grasp-observation-action-reuse.md` | overlap-review | superseded | Exact saved blob 270547d1d34571fc8e8cf7bad491ff9d450b2cda is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-310 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-13-nav2-dock-recovery-boundary.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-311 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-13-nav2-docking-charge-proof-boundary.md` | overlap-review | superseded | Exact saved blob b7c317843b22eca460b4ed7990276c11cd276b96 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-312 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/research/2026-11-13-vl53l4cd-carrier-logic-level-gate.md` | overlap-review | superseded | Exact saved blob 441448b688fe4ff238ae5838d459d93c31dbf13d is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-313 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/reviews/100_page_procedure_trace.json` | overlap-review | superseded | Exact saved blob 1d93b6f7fd5f3b52c82517d826cb4e0fa024a3ba is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-314 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/reviews/2026-11-12-apriltag-bounded-worker-implementation.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-315 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/reviews/2026-11-12-apriltag-task-slot-ownership.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-316 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/reviews/2026-11-12-terminal-ir-reset-lifecycle.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-317 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/reviews/CI_RUNNER_PRESTEP_TRIAGE_2026_11_11.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-318 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/reviews/CLOSED_PR_RECONCILIATION.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-319 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/reviews/PARALLEL_CHAT_HANDOFF.md` | overlap-review | superseded | Exact saved blob 0ad75d5f1a73a8c8bd876c63cb236f154bc1a4fb is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-320 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/reviews/REACHY_MINI_PROACTIVE_REUSE_2026_11_11.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-321 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `docs/source-map.md` | overlap-review | superseded | Exact saved blob 217237bf31e922705a65f473002f1bed50fd46de is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| main-322 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `.codebase-memory/.gitattributes` | clean-candidate | keep-local | Generated local index or editor configuration preserved in private snapshots. |
| main-323 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `.codebase-memory/artifact.json` | clean-candidate | keep-local | Generated local index or editor configuration preserved in private snapshots. |
| main-324 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `.codebase-memory/graph.db.zst` | binary-review | keep-local | Generated local index or editor configuration preserved in private snapshots. |
| main-325 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `.vscode/settings.json` | clean-candidate | keep-local | Generated local index or editor configuration preserved in private snapshots. |
| main-326 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/README.md` | overlap-review | superseded | Current agents/README.md, shared/contract.md, task cards and launch runbooks cover the shared contract, ownership, publication, verification and evidence requirements. Old five-worker Tab 22 excerpts remain in the private snapshot and original raw archive. |
| main-327 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/raw/tab_22_raw.txt` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| main-328 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/shared/00_meta_instructions.md` | overlap-review | superseded | Current agents/README.md, shared/contract.md, task cards and launch runbooks cover the shared contract, ownership, publication, verification and evidence requirements. Old five-worker Tab 22 excerpts remain in the private snapshot and original raw archive. |
| main-329 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/shared/01_agent_worktree_rules.md` | overlap-review | superseded | Current agents/README.md, shared/contract.md, task cards and launch runbooks cover the shared contract, ownership, publication, verification and evidence requirements. Old five-worker Tab 22 excerpts remain in the private snapshot and original raw archive. |
| main-330 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/shared/02_continuation_and_review_loop.md` | overlap-review | superseded | Current agents/README.md, shared/contract.md, task cards and launch runbooks cover the shared contract, ownership, publication, verification and evidence requirements. Old five-worker Tab 22 excerpts remain in the private snapshot and original raw archive. |
| main-331 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/shared/03_parallel_push_queue.md` | overlap-review | superseded | Current agents/README.md, shared/contract.md, task cards and launch runbooks cover the shared contract, ownership, publication, verification and evidence requirements. Old five-worker Tab 22 excerpts remain in the private snapshot and original raw archive. |
| main-332 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/shared/04_scope_and_ownership.md` | overlap-review | superseded | Current agents/README.md, shared/contract.md, task cards and launch runbooks cover the shared contract, ownership, publication, verification and evidence requirements. Old five-worker Tab 22 excerpts remain in the private snapshot and original raw archive. |
| main-333 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/shared/05_acceptance_criteria.md` | overlap-review | superseded | Current agents/README.md, shared/contract.md, task cards and launch runbooks cover the shared contract, ownership, publication, verification and evidence requirements. Old five-worker Tab 22 excerpts remain in the private snapshot and original raw archive. |
| main-334 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/workers/worker_01_head_manifest/PROMPT.md` | overlap-review | superseded | Current agents/README.md, shared/contract.md, task cards and launch runbooks cover the shared contract, ownership, publication, verification and evidence requirements. Old five-worker Tab 22 excerpts remain in the private snapshot and original raw archive. |
| main-335 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/workers/worker_02_incremental_integration/PROMPT.md` | overlap-review | superseded | Current agents/README.md, shared/contract.md, task cards and launch runbooks cover the shared contract, ownership, publication, verification and evidence requirements. Old five-worker Tab 22 excerpts remain in the private snapshot and original raw archive. |
| main-336 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/workers/worker_03_cross_layer_replays/PROMPT.md` | overlap-review | superseded | Current agents/README.md, shared/contract.md, task cards and launch runbooks cover the shared contract, ownership, publication, verification and evidence requirements. Old five-worker Tab 22 excerpts remain in the private snapshot and original raw archive. |
| main-337 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/workers/worker_04_builder_docs_and_route/PROMPT.md` | overlap-review | superseded | Current agents/README.md, shared/contract.md, task cards and launch runbooks cover the shared contract, ownership, publication, verification and evidence requirements. Old five-worker Tab 22 excerpts remain in the private snapshot and original raw archive. |
| main-338 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `agents/workers/worker_05_evidence_and_review_closure/PROMPT.md` | overlap-review | superseded | Current agents/README.md, shared/contract.md, task cards and launch runbooks cover the shared contract, ownership, publication, verification and evidence requirements. Old five-worker Tab 22 excerpts remain in the private snapshot and original raw archive. |
| main-339 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `verification/01-sensor-consistency.md` | clean-candidate | keep-local | Reviewed historical audit lead. Its zero-green-CI, five-sensor basket, generic speaker fit and scope-cut proposals contradict current verification, eight-role plan or accepted full-unit requirements. Current docs/guides/build.md, docs/hardware and docs/records own the remaining physical gates. No unverified audit conclusion promoted to current fact. |
| main-340 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `verification/02-ci-and-tests.md` | clean-candidate | keep-local | Reviewed historical audit lead. Its zero-green-CI, five-sensor basket, generic speaker fit and scope-cut proposals contradict current verification, eight-role plan or accepted full-unit requirements. Current docs/guides/build.md, docs/hardware and docs/records own the remaining physical gates. No unverified audit conclusion promoted to current fact. |
| main-341 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `verification/03-hardware-budget.md` | clean-candidate | keep-local | Reviewed historical audit lead. Its zero-green-CI, five-sensor basket, generic speaker fit and scope-cut proposals contradict current verification, eight-role plan or accepted full-unit requirements. Current docs/guides/build.md, docs/hardware and docs/records own the remaining physical gates. No unverified audit conclusion promoted to current fact. |
| main-342 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `verification/04-firmware-gaps.md` | clean-candidate | keep-local | Reviewed historical audit lead. Its zero-green-CI, five-sensor basket, generic speaker fit and scope-cut proposals contradict current verification, eight-role plan or accepted full-unit requirements. Current docs/guides/build.md, docs/hardware and docs/records own the remaining physical gates. No unverified audit conclusion promoted to current fact. |
| main-343 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `verification/05-safety-and-qualification.md` | clean-candidate | keep-local | Reviewed historical audit lead. Its zero-green-CI, five-sensor basket, generic speaker fit and scope-cut proposals contradict current verification, eight-role plan or accepted full-unit requirements. Current docs/guides/build.md, docs/hardware and docs/records own the remaining physical gates. No unverified audit conclusion promoted to current fact. |
| main-344 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `verification/06-documentation-contradictions.md` | clean-candidate | keep-local | Reviewed historical audit lead. Its zero-green-CI, five-sensor basket, generic speaker fit and scope-cut proposals contradict current verification, eight-role plan or accepted full-unit requirements. Current docs/guides/build.md, docs/hardware and docs/records own the remaining physical gates. No unverified audit conclusion promoted to current fact. |
| main-345 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `verification/07-component-sourcing.md` | clean-candidate | keep-local | Reviewed historical audit lead. Its zero-green-CI, five-sensor basket, generic speaker fit and scope-cut proposals contradict current verification, eight-role plan or accepted full-unit requirements. Current docs/guides/build.md, docs/hardware and docs/records own the remaining physical gates. No unverified audit conclusion promoted to current fact. |
| main-346 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `verification/08-open-source-reuse.md` | clean-candidate | keep-local | Reviewed historical audit lead. Its zero-green-CI, five-sensor basket, generic speaker fit and scope-cut proposals contradict current verification, eight-role plan or accepted full-unit requirements. Current docs/guides/build.md, docs/hardware and docs/records own the remaining physical gates. No unverified audit conclusion promoted to current fact. |
| main-347 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `verification/09-assembly-readiness.md` | clean-candidate | keep-local | Reviewed historical audit lead. Its zero-green-CI, five-sensor basket, generic speaker fit and scope-cut proposals contradict current verification, eight-role plan or accepted full-unit requirements. Current docs/guides/build.md, docs/hardware and docs/records own the remaining physical gates. No unverified audit conclusion promoted to current fact. |
| main-348 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `verification/10-action-plan.md` | clean-candidate | keep-local | Reviewed historical audit lead. Its zero-green-CI, five-sensor basket, generic speaker fit and scope-cut proposals contradict current verification, eight-role plan or accepted full-unit requirements. Current docs/guides/build.md, docs/hardware and docs/records own the remaining physical gates. No unverified audit conclusion promoted to current fact. |
| main-349 | main | `aa7fb7deebbefda0d1642894165f4398849f360f` | `verification/README.md` | clean-candidate | keep-local | Reviewed historical audit lead. Its zero-green-CI, five-sensor basket, generic speaker fit and scope-cut proposals contradict current verification, eight-role plan or accepted full-unit requirements. Current docs/guides/build.md, docs/hardware and docs/records own the remaining physical gates. No unverified audit conclusion promoted to current fact. |
| shopping-001 | shopping | `18c8afce367b3ed3eb2dfc1863cda31ebad3c290` | `docs/hardware/one-robot-inventory-and-shopping.md` | overlap-review | superseded | Current docs/plans/first-unit-shopping-agent-checklist.md, spatial-first-unit guides and agents/tasks retain the work. Current BOM records Sense payment 1367 cents. Canonical generated first-robot output preserves 49 roles and 14 linked decisions. The old manual cart cannot establish a full delivered quote. |
| shopping-002 | shopping | `18c8afce367b3ed3eb2dfc1863cda31ebad3c290` | `docs/plans/desk-robot-remix-agent-guide.md` | clean-candidate | superseded | Current docs/plans/first-unit-shopping-agent-checklist.md, spatial-first-unit guides and agents/tasks retain the work. Current BOM records Sense payment 1367 cents. Canonical generated first-robot output preserves 49 roles and 14 linked decisions. The old manual cart cannot establish a full delivered quote. |
| shopping-003 | shopping | `18c8afce367b3ed3eb2dfc1863cda31ebad3c290` | `docs/plans/first-unit-shopping-agent-checklist.md` | overlap-review | superseded | Exact saved blob f766f1c795c425f258c679f8b8c8679971a332d8 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| shopping-004 | shopping | `18c8afce367b3ed3eb2dfc1863cda31ebad3c290` | `docs/plans/spatial-first-unit/00-contract.md` | overlap-review | superseded | Exact saved blob 39a02394c3ca1e85832e2f207eb92ed2db0b454f is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| shopping-005 | shopping | `18c8afce367b3ed3eb2dfc1863cda31ebad3c290` | `docs/plans/spatial-first-unit/10-requirements-and-shopping.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| shopping-006 | shopping | `18c8afce367b3ed3eb2dfc1863cda31ebad3c290` | `docs/plans/spatial-first-unit/20-body-safety-and-odometry.md` | overlap-review | superseded | Exact saved blob 3d2d21c9d9998ed3eed9ba42f74c399e0169dd41 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| shopping-007 | shopping | `18c8afce367b3ed3eb2dfc1863cda31ebad3c290` | `docs/plans/spatial-first-unit/30-sense-camera-and-interface.md` | overlap-review | superseded | Exact saved blob 76e8c81d9556e3feb80b6e334767437dcca7f968 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| shopping-008 | shopping | `18c8afce367b3ed3eb2dfc1863cda31ebad3c290` | `docs/plans/spatial-first-unit/40-voice-and-proactive-behavior.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| shopping-009 | shopping | `18c8afce367b3ed3eb2dfc1863cda31ebad3c290` | `docs/plans/spatial-first-unit/50-map-and-spatial-memory.md` | overlap-review | superseded | Exact saved blob 04795944c59a38b2555875345019ba5873abec35 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| shopping-010 | shopping | `18c8afce367b3ed3eb2dfc1863cda31ebad3c290` | `docs/plans/spatial-first-unit/60-object-recall-and-navigation.md` | overlap-review | superseded | Exact saved blob 9a5503d13a11f8ce37cd6638ab27c4ec8d8565ee is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| shopping-011 | shopping | `18c8afce367b3ed3eb2dfc1863cda31ebad3c290` | `docs/plans/spatial-first-unit/70-fit-power-manipulation-and-dock.md` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| shopping-012 | shopping | `18c8afce367b3ed3eb2dfc1863cda31ebad3c290` | `docs/plans/spatial-first-unit/90-integration-and-release-evidence.md` | overlap-review | superseded | Exact saved blob b7232de16444ae47405b1c5e51e2f307f39c3d17 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| reconcile-001 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/firmware/body/lib/BerryImu/BerryImu.h` | overlap-review | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-002 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/laptop/server/overlay/desk_robot_native_omni.py` | overlap-review | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-003 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/pyproject.toml` | clean-candidate | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-004 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/scripts/calibrate_jaw_fsr.py` | overlap-review | superseded | Exact saved blob e40d0477be90866b365a54e3507031bb3b3ef7f3 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| reconcile-005 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/scripts/serial_bench.py` | overlap-review | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-006 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/conftest.py` | overlap-review | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-007 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_api_conversation.py` | clean-candidate | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-008 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_aux_telemetry.py` | overlap-review | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-009 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_control.py` | overlap-review | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-010 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_dock_motion.py` | clean-candidate | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-011 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_dock_runtime.py` | clean-candidate | superseded | Exact saved blob 488ca9753cb09ed762a5991de1bf1237417e17e9 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| reconcile-012 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_dock_vision.py` | clean-candidate | superseded | Exact saved blob 29abbfa9d5240fbcac0839efb137fc4df6e3d821 is reachable in PR #17 ancestry; current baseline carries subsequent changes. |
| reconcile-013 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_fleet.py` | clean-candidate | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-014 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_grasp_feedback.py` | overlap-review | combined | Recovered through the current owner; candidate commit 5ed2e0af. See behavior units R02–R12 and the focused/full local verification record; physical claims remain separate. |
| reconcile-015 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_live_voice_events.py` | clean-candidate | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-016 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_multimodal.py` | overlap-review | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-017 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_pet.py` | overlap-review | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-018 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_transport_calibration.py` | clean-candidate | already-present | Review of local diff found import formatting or behavior already carried by current source. BerryImu firmware-only fields are guarded, native interrupt invalidates disconnected wire state, current Ruff configuration passes, and legacy test expectations follow current identity-bound contracts. |
| reconcile-019 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `docs/PLAN.md` | overlap-review | superseded | November 18 continuation checkpoint reviewed. Current canonical build route, verification ledger, decision log and spatial-first-unit guides retain full-unit features and fit work. Historical privacy, budget, CI and worktree assumptions conflict with the currently authorized integration plan. |
| reconcile-special-435 | reconcile | `83378188b836225cebd811af574846fa1cbae37c` | `code/upstream` | special-entry | keep-local | Untracked external code/upstream symlink preserved as a link, excluded from candidate. |
| step4-001 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/laptop/src/desk_robot/calibration.py` | overlap-review | already-present | All newly added Step 4 regression functions exist in current integration. Current controller and docking retain newer dispatch, cancellation and freshness gates; full control/dock suites pass in the final complete host run. |
| step4-002 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/laptop/src/desk_robot/controller.py` | overlap-review | already-present | All newly added Step 4 regression functions exist in current integration. Current controller and docking retain newer dispatch, cancellation and freshness gates; full control/dock suites pass in the final complete host run. |
| step4-003 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/laptop/src/desk_robot/dock_ir.py` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| step4-004 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/laptop/src/desk_robot/dock_runtime.py` | overlap-review | already-present | All newly added Step 4 regression functions exist in current integration. Current controller and docking retain newer dispatch, cancellation and freshness gates; full control/dock suites pass in the final complete host run. |
| step4-005 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/laptop/src/desk_robot/dock_vision.py` | overlap-review | already-present | All newly added Step 4 regression functions exist in current integration. Current controller and docking retain newer dispatch, cancellation and freshness gates; full control/dock suites pass in the final complete host run. |
| step4-006 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/laptop/src/desk_robot/initiative_policy.py` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| step4-007 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/laptop/src/desk_robot/pet.py` | overlap-review | already-present | All newly added Step 4 regression functions exist in current integration. Current controller and docking retain newer dispatch, cancellation and freshness gates; full control/dock suites pass in the final complete host run. |
| step4-008 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/scripts/calibrate_dock_camera.py` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| step4-009 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_aux_telemetry.py` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| step4-010 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_control.py` | overlap-review | already-present | All newly added Step 4 regression functions exist in current integration. Current controller and docking retain newer dispatch, cancellation and freshness gates; full control/dock suites pass in the final complete host run. |
| step4-011 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_dock_attempt_epoch.py` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| step4-012 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_dock_beacon_motion_gate.py` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| step4-013 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_dock_ir_health_after_wait.py` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| step4-014 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_dock_ir_receiver_codes.py` | overlap-review | already-present | All newly added Step 4 regression functions exist in current integration. Current controller and docking retain newer dispatch, cancellation and freshness gates; full control/dock suites pass in the final complete host run. |
| step4-015 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_dock_motion.py` | overlap-review | already-present | All newly added Step 4 regression functions exist in current integration. Current controller and docking retain newer dispatch, cancellation and freshness gates; full control/dock suites pass in the final complete host run. |
| step4-016 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_dock_vision.py` | overlap-review | already-present | All newly added Step 4 regression functions exist in current integration. Current controller and docking retain newer dispatch, cancellation and freshness gates; full control/dock suites pass in the final complete host run. |
| step4-017 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_initiative_policy.py` | overlap-review | already-present | All newly added Step 4 regression functions exist in current integration. Current controller and docking retain newer dispatch, cancellation and freshness gates; full control/dock suites pass in the final complete host run. |
| step4-018 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_motor_battery_cutoff.py` | identical | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| step4-019 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_pet.py` | overlap-review | already-present | All newly added Step 4 regression functions exist in current integration. Current controller and docking retain newer dispatch, cancellation and freshness gates; full control/dock suites pass in the final complete host run. |
| step4-020 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_pet_state_ownership.py` | covered-by-merge | already-present | Exact bytes or three-way application leaves the pinned PR unchanged. |
| step4-021 | step4 | `77e005652967479b5dfb2a81125164589b48d468` | `code/tests/test_spatial_runtime_integration.py` | overlap-review | already-present | All newly added Step 4 regression functions exist in current integration. Current controller and docking retain newer dispatch, cancellation and freshness gates; full control/dock suites pass in the final complete host run. |
| head-commit-001 | head-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `firmware/head/.gitignore` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| head-commit-002 | head-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `firmware/head/BOARD_README.md` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| head-commit-003 | head-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `firmware/head/install_overlay.py` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| head-commit-004 | head-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `firmware/head/overlay/robot_bridge.cc` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| head-commit-005 | head-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `firmware/head/overlay/robot_bridge.h` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| head-commit-006 | head-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `firmware/head/overlay/robot_protocol.h` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| head-commit-007 | head-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `firmware/head/tests/protocol_test.cc` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| head-commit-008 | head-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `firmware/head/tests/test_overlay.py` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| laptop-commit-001 | laptop-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `laptop/src/desk_robot/__init__.py` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| laptop-commit-002 | laptop-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `laptop/src/desk_robot/calibration.py` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| laptop-commit-003 | laptop-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `laptop/src/desk_robot/config.py` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| laptop-commit-004 | laptop-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `laptop/src/desk_robot/controller.py` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| laptop-commit-005 | laptop-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `laptop/src/desk_robot/conversation.py` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| laptop-commit-006 | laptop-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `laptop/src/desk_robot/simulator.py` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| laptop-commit-007 | laptop-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `laptop/src/desk_robot/transport.py` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| laptop-commit-008 | laptop-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `laptop/src/desk_robot/vision.py` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| laptop-commit-009 | laptop-commit | `34ccda3242ae291abd23a7befcbc3360bf0ca183` | `pyproject.toml` | clean-candidate | superseded | Pre-layout source path moved beneath code/. Current firmware/head or laptop module owns behavior. Existing overlays, APIs, and tests retain the integration. |
| overlay-commit-001 | overlay-commit | `83378188b836225cebd811af574846fa1cbae37c` | `code/laptop/server/install_overlay.py` | overlap-review | already-present | Current server installer applies user/normal-voice interruption and idle-human observation before native route_audio. Current test_server_bridge covers pinned-server installation and actual audio dispatch. |
| overlay-commit-002 | overlay-commit | `83378188b836225cebd811af574846fa1cbae37c` | `code/tests/test_server_bridge.py` | overlap-review | already-present | Current server installer applies user/normal-voice interruption and idle-human observation before native route_audio. Current test_server_bridge covers pinned-server installation and actual audio dispatch. |

</details>

## Integrated diff ownership

<details>
<summary>All changed paths relative to the pinned PR, including new regression fixtures</summary>

| Path | Reconciliation unit |
| --- | --- |
| `code/firmware/body/lib/AccessorySensors/AccessoryReadings.h` | R02–R03 / accessory and interlock |
| `code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp` | R02–R03 / accessory and interlock |
| `code/firmware/body/lib/AccessorySensors/AccessorySensors.h` | R02–R03 / accessory and interlock |
| `code/firmware/body/lib/AccessorySensors/ApdsOpticalQuality.h` | R02–R03 / accessory and interlock |
| `code/firmware/body/lib/AccessorySensors/HapticPulse.h` | R02–R03 / accessory and interlock |
| `code/firmware/body/lib/BodyControl/BodyControl.cpp` | R08 / voice freshness, context and consumption |
| `code/firmware/body/lib/BodyControl/BodyControl.h` | R08 / voice freshness, context and consumption |
| `code/firmware/body/lib/BodyControl/WheelPoseIntegrator.h` | R12 / pose producers, readers and fixtures |
| `code/firmware/body/lib/CliffGuard/StoredCliffCalibration.h` | R04 / production calibration |
| `code/firmware/body/src/main.cpp` | R04 / production calibration |
| `code/firmware/body/tests/ApdsOpticalQualityTests.h` | R02–R03 / accessory and interlock |
| `code/firmware/body/tests/fakes/Wire.h` | R08 / voice freshness, context and consumption |
| `code/firmware/body/tests/guarded_body_tests.cpp` | R03 / pulse motion exclusion |
| `code/firmware/body/tests/haptic_mcp_bus_tests.cpp` | R03 / pulse motion exclusion |
| `code/firmware/body/tests/haptic_pulse_tests.cpp` | R03 / pulse motion exclusion |
| `code/firmware/body/tests/optional_i2c_io_tests.cpp` | R02–R03 / accessory and interlock |
| `code/firmware/body/tests/pose_read_only_tests.cpp` | R12 / pose producers, readers and fixtures |
| `code/firmware/body/tests/stored_cliff_calibration_tests.cpp` | R04 / production calibration |
| `code/firmware/body/tests/wheel_pose_integrator_tests.cpp` | R12 / pose producers, readers and fixtures |
| `code/firmware/head/overlay/robot_bridge.cc` | R12 / pose producers, readers and fixtures |
| `code/firmware/head/overlay/robot_protocol.h` | R12 / pose producers, readers and fixtures |
| `code/firmware/head/tests/cross_board_safety_test.cc` | R12 / pose producers, readers and fixtures |
| `code/firmware/head/tests/test_cosmetic_mood_range.py` | R15 / current-contract regression |
| `code/firmware/head/tests/test_face_framebuffer_bounds.py` | R15 / current-contract regression |
| `code/firmware/head/tests/test_face_panel_flush.py` | R15 / current-contract regression |
| `code/firmware/head/tests/test_overlay.py` | R15 / current-contract regression |
| `code/firmware/head/tests/test_pose_wire_nul.py` | R12 / pose producers, readers and fixtures |
| `code/firmware/head/tests/test_sense.py` | R08 / voice freshness, context and consumption |
| `code/firmware/head/tests/test_uart_transaction.py` | R12 / pose producers, readers and fixtures |
| `code/firmware/head/tests/test_waveshare.py` | R15 / current-contract regression |
| `code/laptop/server/overlay/desk_robot_native_omni.py` | R08 / voice freshness, context and consumption |
| `code/laptop/src/desk_robot/api_native_omni_routes.py` | R08 / voice freshness, context and consumption |
| `code/laptop/src/desk_robot/api_readonly_context.py` | R08 / voice freshness, context and consumption |
| `code/laptop/src/desk_robot/api_spatial_pose.py` | R12 / pose producers, readers and fixtures |
| `code/laptop/src/desk_robot/attention.py` | R08–R11 / interaction, quiet and event ordering |
| `code/laptop/src/desk_robot/brain_context.py` | R08 / voice freshness, context and consumption |
| `code/laptop/src/desk_robot/calibration.py` | R05–R06 / calibration and actuator evidence; R16 / duplicate identity cleanup |
| `code/laptop/src/desk_robot/config.py` | R06–R07 / force and dispatch ownership |
| `code/laptop/src/desk_robot/controller.py` | R06–R07 / force and dispatch ownership |
| `code/laptop/src/desk_robot/conversation.py` | R08 / voice freshness, context and consumption |
| `code/laptop/src/desk_robot/conversation_consent.py` | R08 / voice freshness, context and consumption |
| `code/laptop/src/desk_robot/dock_runtime.py` | R05–R06 / calibration and actuator evidence |
| `code/laptop/src/desk_robot/dock_vision.py` | R05–R06 / calibration and actuator evidence |
| `code/laptop/src/desk_robot/grasp_feedback.py` | R05–R06 / calibration and actuator evidence |
| `code/laptop/src/desk_robot/initiative_policy.py` | R08–R11 / interaction, quiet and event ordering |
| `code/laptop/src/desk_robot/multimodal.py` | R08–R11 / interaction, quiet and event ordering |
| `code/laptop/src/desk_robot/pet.py` | R08–R11 / interaction, quiet and event ordering |
| `code/laptop/src/desk_robot/runtime.py` | R08 / voice freshness, context and consumption |
| `code/laptop/src/desk_robot/sensor_event_contract.py` | R08–R11 / interaction, quiet and event ordering |
| `code/laptop/src/desk_robot/side_ranging.py` | R05–R06 / calibration and actuator evidence |
| `code/laptop/src/desk_robot/spatial_pose.py` | R12 / pose producers, readers and fixtures |
| `code/laptop/src/desk_robot/spatial_runtime.py` | R12 / pose producers, readers and fixtures |
| `code/laptop/src/desk_robot/transport.py` | R12 / pose producers, readers and fixtures |
| `code/scripts/calibrate_jaw_fsr.py` | R05–R06 / calibration and actuator evidence |
| `code/tests/test_api_pose_age_truth.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_api_spatial_pose.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_battery_warning.py` | R15 / current-contract regression |
| `code/tests/test_brain_context.py` | R08 / voice freshness, context and consumption |
| `code/tests/test_calibrate_jaw_fsr.py` | R05–R06 / calibration and actuator evidence |
| `code/tests/test_calibration_expiry.py` | R05–R06 / calibration and actuator evidence |
| `code/tests/test_control.py` | R06–R07 / force and dispatch ownership |
| `code/tests/test_dock_runtime.py` | R05–R06 / calibration and actuator evidence |
| `code/tests/test_drx710_stationary_pose_camera_lag.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_first_unit_pose_camera_replay.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_grasp_feedback.py` | R05–R06 / calibration and actuator evidence |
| `code/tests/test_group_asr_consent_boundary.py` | R08 / voice freshness, context and consumption |
| `code/tests/test_handling_integration.py` | R15 / current-contract regression |
| `code/tests/test_i2c_address_domains.py` | Driver address review / implementation-plan parity |
| `code/tests/test_integration_contracts.py` | R15 / current-contract regression |
| `code/tests/test_motion037_odometry_truth.py` | R08 / voice freshness, context and consumption |
| `code/tests/test_motion_authority.py` | R08 / voice freshness, context and consumption |
| `code/tests/test_native_omni_xiaozhi.py` | R08 / voice freshness, context and consumption |
| `code/tests/test_native_transcript_consent_grant.py` | R08 / voice freshness, context and consumption |
| `code/tests/test_pet.py` | R08–R11 / interaction, quiet and event ordering |
| `code/tests/test_pet_putdown_provenance.py` | R15 / current-contract regression |
| `code/tests/test_pose_clock_transition.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_pose_epoch_replay.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_restore_upstreams.py` | R15 / current-contract regression |
| `code/tests/test_route_planner_termination.py` | R15 / current-contract regression |
| `code/tests/test_runtime_voice_priority.py` | R08 / voice freshness, context and consumption |
| `code/tests/test_sensor_event_contract.py` | R08–R11 / interaction, quiet and event ordering |
| `code/tests/test_side_ranging.py` | R05–R06 / calibration and actuator evidence |
| `code/tests/test_source_map_inventory.py` | R14 / canonical source inventory |
| `code/tests/test_spatial_bracket.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_spatial_bracket_intermediate.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_spatial_frame_roundtrips.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_spatial_frames.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_spatial_geometry_helpers.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_spatial_pose.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_spatial_pose_transport.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_spatial_runtime_integration.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_transport_calibration.py` | R12 / pose producers, readers and fixtures |
| `code/tests/test_upstream_license_notice_integrity.py` | R15 / current-contract regression |
| `code/tests/test_wheel_geometry_authority.py` | R12 / pose producers, readers and fixtures |
| `docs/guides/firmware-foundation.md` | R04 / production calibration |
| `docs/guides/interfaces.md` | R12 / versioned read-only contract |
| `docs/hardware/wiring.md` | R04 / production calibration |
| `docs/reviews/LOCAL_RECONCILIATION_2026_11_29.md` | Record / source coverage |
| `docs/source-map.md` | R14 / canonical source inventory |

</details>
