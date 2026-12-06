# Desk Robot Remix repository audit and repair plan

Audit date: 2026-12-05, America/New_York.

## Purpose and completion standard

This document gives the next engineer an evidence-based repair queue for the complete desk robot, its dock, and its shared station. It includes verified defects, source-confirmed integration gaps, unresolved hardware roles, existing local fixes, and the checks needed to close them. Software fixes and hardware work are subsequent assignments.

The immediate deliverable is this Markdown document. The audit has inspected selected production paths and indexed every open issue in the recorded snapshot. The coverage register identifies titles that have only been indexed. An indexed issue still requires comparison with current code before its historical claim can be accepted.

Use the current machine plan, product definition, wiring records, and GitHub Issues as the authorities for their existing responsibilities. Update this document when the next review changes a finding's disposition. Keep long-term task progress on the existing issues.

- [Requirements](../product-definition.md)
- [Build sequence](../PLAN.md)
- [Canonical component plan](../hardware/full-feature-plan.json)
- [Generated first-unit order review](../hardware/first-robot-order-review.md)
- [Wiring](../hardware/wiring.md)
- [Verification evidence](../records/verification.md)
- [Open issues](https://github.com/hungngodev/desk-robot-remix/issues)

## Current continuation — 2026-12-06 06:51 EST

Read this update before the dated December 5 findings below. The source baseline for this
continuation is `9b755bef0b94eb556b25690b24e0f57678568ad7`. The default contains
924 tracked files, including this audit. The prior 291-issue inventory changed to
383 open issues in the 06:29 snapshot. The register retains all original entries, marks 42
that are now closed on GitHub, and adds 134 new open reports. A title indexed
in that register still requires current-source verification.

### Local work was inspected before remote updates

The 06:00 run captured 52 existing checkouts and worktrees before fetching remote refs.
It read current local branch heads, staged/unstaged states, untracked paths, and focused
diffs. The original main checkout still has 349 pending paths including untracked
material. The older maintenance checkout still has its two modified Python files.
Those working files were preserved.
Their heads and pending path states were checked again at 06:50 without changing
the original checkouts. The traction checkout's five pending files also remain intact.

The default had already incorporated 29 first-parent changes since `ac5be55e` before
this continuation. Several formerly local fixes therefore already existed remotely.
The local P01 commit `0f2d91ab` matches the current default in 11 of its 12 touched files,
including its tests, current cap, stock, product, and station instructions. The release
guide has additional current evidence changes. Porting that whole older patch again
would duplicate work.

Two local contributions still require explicit disposition:

- `feat/stage4-a13-traction` has five pending files. It adds an attestation API,
  expiry/interlock handling, and fixtures, but still has no qualified production
  ground-contact caller. Those edits are preserved for the A13 producer decision.
- `cdcdb1bee` contains touch/JTAG/wiring documentation and duplicated force-divider
  classifiers. The classifier functions have no production acquisition or grasp
  consumer. PR #681 carries forward the source-owned harness and commissioning
  guidance, describing the actual current converter behavior. The original helper
  candidate remains recoverable in its local branch.

### Verified integration and new repairs

| Unit | Current disposition | Evidence |
| --- | --- | --- |
| Remaining baseline failures A01/A02 | #486 merged before this run | Current default CI at `c6587c48` passed |
| Known multipack legacy shape A03 | #534 merged before this run | Fresh in-memory removal of all four pack keys returns `PACKAGE_QUOTE_REQUIRED`, amplifier omitted from priced lines |
| USB arm state A04 | #536 merged | Exact Boolean status validation now present |
| STOP evidence A05 | #535 merged | Transport evidence and urgent flush fix integrated |
| Overlap owner/native consumption A06 | #541 merged | Reassess new cross-transport reports against this implementation |
| Trial history A08 | #551 merged | Current run selection integrated, fitted qualification remains its own evidence |
| Build-bound measured receipts A09 | #560 merged | Structured build identity integrated |
| Signed-current stepper test profile A12 | #547 merged | Guarded shunt lab profile exists, exact carrier and physical current evidence remain open |
| AS5600 integrity A14 | #537 merged | Raw register-integrity rejection integrated |
| Native passive peer admission B01 | #552 merged; external Mac path repaired by #688 | Current peer predicate reused at lease, START and Opus boundaries |
| Proactive lifecycle B02 | #561 merged | Bid lifecycle and persistent backoff now have production calls |
| Fuel deadline B03 | #553 merged | Actual decoder expiry still tracked by #604 |
| Post-close memory B04 | #582 merged in this run | Exact six checks green, combined candidate passed 99 focused tests |
| Gripper derivatives | #577 merged in this run | Exact six checks green, originals/geometry/attribution checked in the same 99-test candidate |
| Post-send dedup | #680 merged as `caaee2e5` after all six checks passed | Real PetController/Conversation red reproduction, 14 guarded cases, 902 related tests passed |
| Local commissioning guidance | #681 merged as `41abfe6c` after all six checks passed | 95 harness/builder/GPIO tests and Ruff passed |
| Mac passive peer priority | #688 merged as `1bcce354` after all six checks passed | Lease/START/Opus failures reproduced, 6 entrypoint cases and 782 related tests passed |
| Superseded native PCM | Implemented in #703; code tested at `dc6f982a` | Actual sender failures reproduced; 17 response/transport cases and 939 related tests passed |
| Scheduler lifecycle reports #333/#334 | Original capacity witnesses no longer reproduce | 26 current repository regressions passed; five synchronous factory failures retired and a replacement succeeded |

The new dedup repair keeps a completed transport send in bounded duplicate suppression
when only its fuel receipt expires. Private history still requires the receipt and
current consent. STOP, turn retirement, private revision, close, and tool authority
continue to govern retention. The tests use controlled session-release/write barriers
and preserve prior valid memory.

The Mac admission repair reuses the current native peer-priority predicate before
external lease admission and under the device lock before nonterminal controls and
Opus packets. Direct-speech and terminal-STOP controls are covered. It addresses the
three production boundaries from #575 without adding a second speech owner.

The repairs in [#680](https://github.com/hungngodev/desk-robot-remix/pull/680),
[#681](https://github.com/hungngodev/desk-robot-remix/pull/681), and
[#688](https://github.com/hungngodev/desk-robot-remix/pull/688) were reviewed and merged
after successful checks at their exact proposed heads. Related reviews on #582 were read. The combined
bid/fuel/peer oracle remains in #625, actual decoder expiry in #604, and the competing
SQLite-writer/session-occupancy experiment relates to #352.

The replacement-response repair in
[#703](https://github.com/hungngodev/desk-robot-remix/pull/703) binds START and Opus to
the response identity before encoding and after acquiring the actual send lock. It
retires old PCM after an awaited send, rejects obsolete terminal tails, flushes the
old decoder, and wakes an idle sender when a replacement has no new PCM. Native and
grounded-tool positive controls preserve normal completion. The tests use the real
framer and sender with deterministic fake encoding and transport. No acoustic timing
or physical playback was measured. That PR's exact-head CI and merge receipt record
publication status; the separate encoder-reset investigation remains in #428.

Current scheduler source and executed evidence were posted to
[#333](https://github.com/hungngodev/desk-robot-remix/issues/333#issuecomment-7456861663)
and [#334](https://github.com/hungngodev/desk-robot-remix/issues/334#issuecomment-7456861784).
Those issues remain open for their distinct cross-owner fault, late-admission and
consent/connection matrices. The capacity passes do not close those broader criteria.

### Current purchasing and next engineering work

The real generated order review still lists 49 parent roles and 14 linked decisions.
Its partial quoted subtotal is $233.87. It reports 7 subassembly roles requiring child
components, 3 exact-carrier roles, 4 indexed quotes to reconfirm, and remaining stock
inspection/recount/reconciliation work. Full purchase approval, verified landed total,
and strict physical release are false. Use that generated review for current identities.

Require exact-head CI for each repair, then prioritize actual decoder-bound freshness (#604),
combined bid settlement (#625), the independent XY producer in A13, and unresolved exact
power/dock/station assemblies. Original hardware qualification rows remain open where
measurements are still required. Historical issue closure alone cannot establish a
physical result.

## 1. December 5 recorded source and repository state

| Surface | Audited identity | Recorded state |
| --- | --- | --- |
| GitHub default | `codex/initial-remix`, `ac5be55ee3064915372659f5d0b8a1b7a3ddecf7` | 917 tracked files |
| PR #486 | `fix/ci-ntc-line-length`, `2bd619cc38471e2f7c2c797c64178676c2975162` | Five checks passed including security, Python/head host suite failed |
| PR #517 | `fix/cad-clean-checkout-imports`, `e8e445ed6a7f22ae7f08c516973609eeb568b3b3` | Based on #486, failed host check, standalone CAD fix published |
| PR #518 | `fix/tof-carrier-build-record`, `237722f27862dbba721689554e062f662fee087d` | Based on #486, failed host check, ToF documentation changes published |
| Prepared complete-order accounting | `fix/full-order-pack-totals`, `acd26c271e92074a62def4222360fd762dea6fe8` | Local commit, partial listing subtotal $233.87 |
| Prepared pilot publication | `fix/pilot-package-pricing`, `06fa902b` | Local branch with pilot calculation and consumer-test repairs |
| Open issue snapshot | 291 open issues | Every ID appears once in the appendix |
| Canonical physical trial CSV | Header only | Zero recorded measured trials in this source snapshot |
| Original main checkout | `aa7fb7de` plus 349 pending paths including untracked files | Preserve index, working files, and untracked material |
| Maintenance checkout | `27af7abb` plus two modified Python files | Preserve the older pet and conversation-regression edits |

The main development checkout and the remote default have different histories. The original pending edits must be evaluated relative to their own base. Source equivalence and behavior determine recovery decisions.

The baseline was rechecked through GitHub while preparing this document. Recheck it before implementing a repair. A moved default head or PR head can supersede a local patch.

PR links: [#486](https://github.com/hungngodev/desk-robot-remix/pull/486), [#517](https://github.com/hungngodev/desk-robot-remix/pull/517), [#518](https://github.com/hungngodev/desk-robot-remix/pull/518).

## 2. December 5 starting action queue

| Order | Result to obtain | Dependency | Finish line |
| --- | --- | --- | --- |
| 1 | Repair both remaining #486 host failures | Current #486 head | Inventory and inheritance tests pass with strict drift rejection, then every required check passes on the new head |
| 2 | Review the CAD and ToF dependent PRs against the repaired default | #486 merge | Each head includes the repair, has a reviewed scoped diff, and passes its own checks |
| 3 | Correct the newly reproduced legacy pack-data regression before publishing the accounting stack | Prepared accounting stack | A known multipack cannot become a single-unit quote when all pack fields are absent |
| 4 | Publish the saved urgent STOP and overlap-owner fixes, then implement native consumption | Existing local commits and current voice owner | Send telemetry is truthful, bookkeeping failure still attempts STOP, pending overlap cannot admit initiative, actual native callbacks consume the classification once |
| 5 | Close the shopping and builder mismatches that prevent a complete reviewable order | Canonical role plan and prepared stock fixes | Every required assembly has an exact part or a clearly specified custom assembly, installed demand and retail quantities agree, and checkout gaps are enumerated |

These actions allow parallel read-only reviews of body acquisition, consent, commissioning identity, and mechanics. Changes to a shared runtime owner should land in a sequence that can be tested independently.

## 3. Evidence and priority rules

Evidence labels used in this document:

- **Reproduced** means a stated command or in-memory probe exercised the affected production function and observed the reported behavior.
- **Source-confirmed** means the owning implementation and relevant caller were inspected at the stated revision.
- **Existing report** means an issue describes evidence that still needs current-source reproduction.
- **Local fix available** means a saved commit exists with recorded tests. It still requires integration review and checks at its proposed head.
- **Partially addressed** means current code covers a portion of an issue's original claim.
- **Physical measurement required** names a specific electrical, mechanical, optical, acoustic, or thermal observation.
- **Indexed** means the issue's title and identity have been mapped to a workstream. Its current implementation has not been adjudicated by that indexing step.

Audit priorities describe repair order:

- **Critical** covers a broken verification baseline or an identified path that can skip urgent retirement or misstate safety evidence.
- **High** covers incorrect component quantities, missing required integration, identity/provenance errors, and behavior that violates speech or motion ownership.
- **Medium** covers bounded diagnostics, maintainability, test coverage, and builder clarity where a broader failure has not been demonstrated.

Robot runtime priority remains the existing P0 safety/STOP, P1 human speech, P2 current tools, P3 optional initiative. Do not equate an audit priority with permission to move hardware.

For every accepted repair, record the failing case, owning entry point, smallest coherent change, affected callers, exact test result, commit, and residual gate. Closing a tracker requires checking all of its independent acceptance clauses.

## 4. Reproduced failures and immediate integration defects

### A01 — The proposed baseline has an inconsistent implementation inventory

**Priority:** Critical merge blocker. **Evidence:** Reproduced at `2bd619cc`.

The implementation inventory parser collects Markdown links under its inventory heading. The XIAO addition places `code/toolchain-lock.json` in that section, while the enumerated source patterns do not include the root lock. The equality assertion therefore sees an extra listed item.

**Owners:** `code/tests/test_source_map_inventory.py`, `docs/source-map.md`.

**Repair assignment:** Move the toolchain metadata reference to an appropriate section outside the exhaustive implementation inventory. Retain the inventory equality and duplicate-link checks.

**Closure:** The focused inventory tests and the required host job pass. The source map still links all actual implementation files and the toolchain metadata in their appropriate sections.

[Failing CI](https://github.com/hungngodev/desk-robot-remix/actions/runs/47576524120/job/145850970238)

### A02 — The common firmware lock test cannot represent the selected XIAO template

**Priority:** Critical merge blocker. **Evidence:** Reproduced at `2bd619cc`.

The lock validator accepts inheritance parents only when their section names begin with `env:`. The selected XIAO environments legitimately extend the shared `[xiao_nrf52840]` section. The assertion rejects that template despite successful firmware builds.

**Owners:** `code/tests/test_stepper_wroom_contracts.py::_assert_locked`, station PlatformIO configuration, toolchain lock.

**Repair assignment:** Resolve the explicitly allowed shared XIAO template and compare its effective board, immutable platform/core revisions, and package versions with the selected lock. Preserve common Feather checks. Reject arbitrary parents and unpinned child overrides.

**Closure cases:** Both XIAO profiles, all retained Feather profiles, missing template, unexpected inheritance, wrong board, changed core SHA, floating package version, and an external configuration override.

[PR #486](https://github.com/hungngodev/desk-robot-remix/pull/486)

### A03 — Removing all pack metadata silently restores fractional-pack pricing

**Priority:** High purchasing defect. **Evidence:** Reproduced at prepared commit `acd26c27`, after the advertised pack fix.

`_order_listing_package_projection` starts with a one-unit package and a comparative unit price. It enters the strict package path only when at least one package marker is present. Removing every package marker from the selected amplifier's quote makes the record look like a unit listing.

Observed through the actual `first_robot_order_review(plan, generate(plan))` path:

| In-memory input | Required demand | Projected delivered units | Listed line cents | Partial listed subtotal |
| --- | ---: | ---: | ---: | ---: |
| Current amplifier pack quote | 1 | 3 | 259 | $233.87 |
| Same selected listing with all four pack fields removed | 1 | 1 | 86 | $232.14 |

Removed keys were `price_basis`, `units_per_package`, `package_price_usd`, and `listing_identity`. The probe edited a copy in memory. Both results retained `landed_total_verified=false`.

**Owners:** `code/scripts/procurement_release.py::_order_listing_package_projection`, canonical listing identity, `test_procurement_order_review.py`.

**Why existing coverage misses it:** The new mutation test deletes one field at a time. Another package marker remains, so every tested case still enters the strict path.

**Repair assignment:** Establish the known selected listing's pack basis independently of the optional quote fields. An older record for a known multipack must require renewed pack evidence. Reuse the existing package arithmetic and complete-source identity checks. Preserve supported genuine unit listings.

**Closure cases:** All four fields absent together, empty quote shape, each field absent separately, wrong SKU, wrong URL, changed variant, valid unit listing, one/five amplifier demand, eight ToF boards, incomplete quotes, and projected surplus. Exercise JSON and Markdown outputs. Confirm incomplete input remains visible in checkout blockers.

Relates to [#494](https://github.com/hungngodev/desk-robot-remix/issues/494), [#477](https://github.com/hungngodev/desk-robot-remix/issues/477), and the purchasing mutation families [#273](https://github.com/hungngodev/desk-robot-remix/issues/273), [#295](https://github.com/hungngodev/desk-robot-remix/issues/295). Treat this as an additional failing case on the prepared fix.

### A04 — USB diagnostics turn unknown arm state into a disarmed display

**Priority:** High operator-information defect. **Evidence:** Reproduced at default `ac5be55e`.

`inspect_status` renders `status.get("armed") is True`. Missing, null, numeric, and string values become the same displayed false value as a real disarmed Boolean.

| Input armed value | Displayed armed | Manual rearm eligible in the inspected fixture |
| --- | --- | --- |
| false | false | true |
| true | true | false |
| null | false | false |
| string "true" | false | false |
| integer 0 | false | false |
| omitted | false | false |

The eligibility predicate separately requires an exact false value. The demonstrated consequence concerns misleading status presentation.

**Owners:** `serial_bench.py::_inspect_primary_status`, `inspect_status`, and the USB recovery report consumer.

**Repair assignment:** Validate an exact Boolean for the selected guarded status schema. If an older diagnostic schema is supported, represent its unknown state explicitly. Carry the same interpretation into displayed recovery status.

**Closure:** Test every value above through the public report path and eligibility predicate. Test both real Boolean values. Preserve local firmware rearm ownership.

[#516](https://github.com/hungngodev/desk-robot-remix/issues/516)

### A05 — Successful socket send is recorded as head receipt and digital cutoff

**Priority:** Critical evidence and urgent-retirement boundary. **Evidence:** Source-confirmed on default, local regression and fix available.

The bridge and native flush paths assign `head_received_at`, `digital_cutoff_at`, and confirmed-delivery status after WebSocket send completion. They also populate some earlier milestones from flush-entry time. Those observations do not establish when the head received STOP or disabled output.

A second path calls `wire.interrupt()` before the flush. An exception can prevent the urgent physical transport attempt. Saved commit `640591e2` addresses both with production-entrypoint regressions and records 756 passing related tests.

**Owners:** `desk_robot_bridge.py::_send_urgent_flush_stop`, native `flush_head`, `_invalidate_head_first`, tool reservation, and `StopLatencyTrace`.

**Repair assignment:** Review and integrate the saved commit. Preserve unknown milestones, actual identities, and uncertain floor ownership. If correlated firmware acknowledgement is later added, bind it to the authenticated connection, playback/STOP generation, and current head boot.

**Closure cases:** Successful send without ACK, disconnected head, delayed send, cancellation, local bookkeeping exception, tool reservation interruption, duplicate/stale ACK if supported, and actual acoustic evidence supplied separately.

[#267](https://github.com/hungngodev/desk-robot-remix/issues/267), [#233](https://github.com/hungngodev/desk-robot-remix/issues/233)

### A06 — Overlap classification is disconnected from native turn consumption

**Priority:** High conversation correctness. **Evidence:** Source-confirmed on default, owner-level regression/fix available.

The default P3 suppression loop stops vetoing an unresolved candidate after its deadline. Native transcription calls `resolve()` and then accepts the transcript and considers tools without consuming the classification. Mic onset also advances turn-related work before the final distinction between backchannel and interruption.

Saved commit `2194e8f1` preserves the expired veto until the owner consumes the interrupt once. It records 566 passing relevant tests. The native integration checkout contains this prerequisite and the STOP fix, with no native consumption implementation yet.

**Repair assignment:** Use the current native owner to hold pending ambiguity, consume classification once, and run a bounded deadline callback. A timely backchannel preserves the active task. A correction or expiry commits interruption. Explicit STOP and privacy revocation follow their existing immediate paths. Retire timers on connection, consent, turn, and close transitions.

**Closure cases:** "mm-hm" during speech, "stop", genuine correction, ambiguous silence, exact deadline, repeated resolution, late transcript, reconnect, revoke/regrant, external speaker, and two robots. Verify audio beginning/pre-roll survives and a retired candidate cannot cancel a newer tool.

[#293](https://github.com/hungngodev/desk-robot-remix/issues/293), [#267](https://github.com/hungngodev/desk-robot-remix/issues/267)

### A07 — The STOP race test has inconsistent results that need a targeted explanation

**Priority:** Medium investigation. **Evidence:** Historical broad failure and current isolated pass.

The local broad host run at `2bd619cc` failed `test_real_aiohttp_delayed_interrupt_remains_fenced_until_settled`. GitHub's full run passed it. The audit's fresh isolated run passed it again, alongside the two reproducible failures.

**Repair assignment:** Reproduce with controlled request/acknowledgement events and inspect the pending-disconnect fence under load. Determine whether scheduling assumptions or production state cause the discrepancy. Preserve the semantics of a late interrupt settling after the caller returns.

**Closure:** A deterministic interleaving distinguishes intended completion from premature release. Rerun its neighbors and the relevant full host job. Explain any environment dependence with captured timings. A longer sleep alone does not establish the cause.

## 5. Commissioning records and physical safety evidence

### A08 — Gripper history cannot select one current run while retaining older runs

**Priority:** High commissioning correctness. **Evidence:** Source-confirmed, prior issue contains a scorer reproduction.

The scorer selects all rows for a robot/category and requires unique canonical trial numbers 1–10. Rebuilding the same robot and retaining a second 20-row run creates duplicate trial numbers. The canonical ledger does not expose an explicit current run selector.

**Owners:** `check_trials.py::summarize`, `physical_trial_ledger.py`, A5 evidence and manifests.

**Repair assignment:** Preserve prior runs and their manifests while selecting one explicit commissioned run for current scoring. Bind the selection to assembly, firmware, calibration, and CSV digest. An archived pass cannot fill a failed current run's denominator.

**Closure cases:** Passing old/failed current, failed old/passing current, identical robot ID after rebuild, mixed assemblies, repeated trial numbers within one run, omitted failed attempt, and stale selected manifest. Keep all 20 required key/candy attempts attributable.

[#514](https://github.com/hungngodev/desk-robot-remix/issues/514)

### A09 — Measured procedure matching does not establish one fitted build

**Priority:** High release-evidence integrity. **Evidence:** Source-confirmed matcher fields, existing acceptance gap.

The immutable procedure matcher compares procedure, source, gate, operator, device revision, test date, and measurement presence. It does not match the actual fitted assembly, installed firmware image, or applicable calibration identity. A shared board revision and source commit cannot identify one assembled unit.

**Owners:** `verify_playbook_receipts.py` signoff and record matching, commissioned release target.

**Repair assignment:** Reuse the existing receipt/record model and add the commissioned-build identity needed for physical procedures. Preserve fixture and fleet scope where those procedures legitimately differ. Migrate older records as historical evidence requiring renewed binding.

**Closure cases:** Same carrier/different assembly, same source/different image or configuration, replaced calibration, stale record, wrong robot, valid fixture scope, and a correctly matched first unit.

[#515](https://github.com/hungngodev/desk-robot-remix/issues/515)

### A10 — A direct touch lead fault lacks a defined observable state

**Priority:** High electrical design decision. **Evidence:** Source-confirmed sampling and existing issue.

The direct head-touch input is read as a Boolean at GPIO34 and configured as plain INPUT. The required stop input's behavior after loss of OUT, sensor supply, or ground needs an explicit circuit/connector contract. GPIO34's external bias and the actual AT42QT1010 output behavior must be considered together.

**Repair assignment:** Specify each head-connector fault and what the WROOM can observe. Preserve separate bumper, cliff, touch, and independent cutoff owners. Review intentional AT42QT1010 heartbeat/high-impedance intervals before choosing an external network or timeout.

**Closure:** Source schematic plus repeatable disconnected-lead/supply/ground evidence on the selected module. If ordinary idle and lead loss electrically alias, record the resulting restricted claim or add a justified independent validity mechanism.

[#521](https://github.com/hungngodev/desk-robot-remix/issues/521)

### A11 — Force conversion validity does not detect every divider rail fault

**Priority:** High force-evidence design. **Evidence:** Source-confirmed raw conversion helper, existing issue with isolated probe.

The force helper rejects converter endpoint codes. With the configured ADS1115 range, a divider stuck at the 3.3 V rail can remain below the ADC endpoint. Zero can be both a legitimate unloaded state and a ground fault depending on the fitted circuit.

**Repair assignment:** Define the legitimate electrical force envelope and fault observability for both belly and jaw dividers. Keep transport validity, conversion completion, electrical plausibility, calibration validity, and force cutoff separate. Avoid silently turning an in-range conversion into qualified grasp evidence.

**Closure cases:** Unloaded, known loads, both rails, open sensor, open return, stale conversion, wrong ADS channel, saturation, and interrupted actuator operation. Use measured tolerances for the fitted circuit.

[#522](https://github.com/hungngodev/desk-robot-remix/issues/522), divider purchasing [#503](https://github.com/hungngodev/desk-robot-remix/issues/503)

### A12 — Signed pack-current evidence has no selected guarded-stepper build path

**Priority:** High required-feature integration. **Evidence:** Source-confirmed selected profile flags and current helper.

The first unit selects guarded stepper. The checked-in 5 mOhm signed-shunt setting appears on the DC integrated lab profile, while the selected full stepper profile does not configure that shunt path. The converter requires the exact 5 mOhm value. An INA226 shopping line therefore cannot establish this selected profile's live net-current evidence.

**Repair assignment:** Select or specify the exact Kelvin-sensed carrier, then connect the existing read-only signed-current producer into a guarded stepper test profile. Preserve the independent cutoff's qualification setting. Trace data into dock charge decisions and diagnostics.

**Closure:** Build the selected profile, exercise positive/negative/zero current, overflow, saturated shunt, bus loss, stale data, and wrong shunt configuration through the real service. Obtain sign/polarity and loaded/net-charge measurements at commissioning.

[#493](https://github.com/hungngodev/desk-robot-remix/issues/493), exact carrier [#487](https://github.com/hungngodev/desk-robot-remix/issues/487)

### A13 — Qualified translation has no production traction-evidence producer

**Priority:** High required navigation integration. **Evidence:** Source-confirmed at default \`ac5be55e\`.

\`WheelPoseIntegrator::Evidence::ground_traction_verified\` defaults to false. The production \`BodyControl.cpp\` creates evidence records without asserting that field. The only explicit true assignment found in the body tree is in \`wheel_pose_integrator_tests.cpp\`. The integrator keeps XY unavailable until an independent traction check is attested. The Mac's \`qualified_xy\` property requires valid v2 aggregate, heading, and XY evidence.

The format and denial branches therefore exist while a real qualifying input is missing. Wheel-angle observations and heading can still provide their supported diagnostics. This gap prevents claiming the full changed-start object-return feature through the selected live pose path.

**Repair assignment:** Identify the existing stationary anchor, camera, and encoder evidence paths that can supply an independent ground-truth check. Specify its source, robot/origin/boot binding, acquisition time, expiry, and dropout behavior before connecting it to the current pose owner. A commanded wheel displacement or agreement between wheel and gyro cannot establish independent traction evidence.

**Closure:** Exercise one explicitly labeled positive fixture through the complete body/Sense/Mac route, retain denial without qualifying input, and implement the actual producer. Test pickup, changed origin, wrong robot, slip, old calibration, stale external evidence, and return from a changed starting position. Record the exact fitted qualification required by the selected source. Recheck the accepted spatial requirements before marking navigation implemented.

[Spatial contract](spatial-first-unit/00-contract.md), [object-return requirements](spatial-first-unit/60-object-recall-and-navigation.md)

### A14 — Encoder acquisition masks inconsistent bytes before renewing identity

**Priority:** Medium sensor-integrity hardening. **Evidence:** Source-confirmed at default \`ac5be55e\`.

\`AccessorySensors::angle\` at lines 303–318 reads AS5600 status and angle, masks status with \`0x38\` and angle with \`0x0fff\`, checks the masked magnet state, then advances time and sequence. Byte values containing unexpected high bits can be normalized into the same accepted observation as clean bytes when the reads succeed. That is a semantic-integrity question beyond transport success.

**Repair assignment:** Verify the selected device's register semantics against its pinned manufacturer source, then reject inconsistent raw bytes before normalization or acquisition renewal. Preserve the existing magnet-present and angle-only scope.

**Closure:** Through the actual fake-bus service, inject clean frames, unexpected angle high bits, unexpected status bits, missing/weak/strong magnet, failed second read, and a valid frame after a fault. Prove that rejected input cannot refresh prior angle identity. Trace the accepted result into wheel capture without claiming traction from magnet rotation.

[#454](https://github.com/hungngodev/desk-robot-remix/issues/454)

## 6. Brain, tools, memory, and behavior review assignments

### B01 — Passive native speech can attempt to preempt an existing peer

**Priority:** High behavior investigation. **Evidence:** Source-confirmed control flow, actual race regression still required.

After passive eligibility checks, `claim_speaker` obtains the previous native owner and calls its `_invalidate_head_first()`. The inspected path has no explicit passive rejection solely because that peer currently owns output. Eligibility and permission to preempt another pet must be tested as distinct decisions.

**Repair assignment:** Reproduce an eligible passive bid from robot B during robot A's current P2 response. Confirm whether the desired policy admits a new owner, defers the passive bid, or cancels existing speech. Put the admission decision in the existing floor owner.

**Closure:** Two real native sessions with controlled send locks, active tool response, eligible and ineligible passive bids, human cut-in during handoff, and uncertain prior STOP. Check both cancellation calls and final owner.

[#375](https://github.com/hungngodev/desk-robot-remix/issues/375)

### B02 — Proactive outcomes and backoff need live lifecycle evidence

**Priority:** High missing integration. **Evidence:** Source-confirmed production references at default \`ac5be55e\`.

\`pet.py\` creates \`ProactiveBidTracker\` at line 559. Its three production method calls, at lines 3918, 4099, and 5800, read \`blocked_reason\`. A repository search of the production package found no calls on that tracker for \`record_bid\`, \`confirm_delivery\`, \`cancel_neutral\`, \`record_engagement\`, or outcome finalization. Those methods exist in \`brain_arbiter.py\`. The object therefore lacks the production lifecycle inputs needed to derive the advertised bid outcomes. Other cooldown mechanisms still exist and must be evaluated independently.

Follow the actual candidate from creation to speech transmission, playback evidence if available, human response window, outcome finalization, cancellation, and restart. Connect attributable events through the existing PetController and floor owners.

**Repair assignment:** Wire only missing lifecycle calls through existing owners. Distinguish a neutral cancelled bid from an ignored completed interaction. Persist bounded backoff using the current private-state boundary. A queued audio packet cannot establish that the user heard the bid.

**Closure:** Candidate created/retired, blocked floor, transmitted response, unavailable playback evidence, consent revoke, human response, no response, and process restart. Use real PetController and native entry points.

[#340](https://github.com/hungngodev/desk-robot-remix/issues/340), [#281](https://github.com/hungngodev/desk-robot-remix/issues/281), [#339](https://github.com/hungngodev/desk-robot-remix/issues/339)

### B03 — Fuel and other observed claims must stay fresh until speech

**Priority:** High factual-response correctness. **Evidence:** Saved fuel fix with recorded regressions, broader issue remains open.

The saved fuel commit carries source age, transport duration, monotonic and suspend-aware receipt clocks into final speech permission. It arms a short freshness limit for claims depending on that receipt. Social language can have a different evidence requirement.

**Repair assignment:** Integrate `2f2af703`, then inspect the native text-plus-PCM path independently. Trace typed facts through generated text, audio production, queueing, speaker admission, and memory. Reject a result that became obsolete during any wait.

**Closure:** Source/transport/model/queue delay, Mac sleep, wrong robot, superseding human turn, revoke/regrant, grounded fresh claim, and a social control response. For native audio, prove that spoken claims correspond to the accepted tool outcome.

[#421](https://github.com/hungngodev/desk-robot-remix/issues/421), [#282](https://github.com/hungngodev/desk-robot-remix/issues/282)

### B04 — Recheck partially addressed memory-publication reports before rewriting them

**Priority:** High disposition review. **Evidence:** Current guarded writer inspected.

The current `_persist_transmitted_proactive_speech` path passes a commit predicate into the memory write and optional memory admission, with a cancellation event. This covers a substantial portion of the older unguarded-thread report.

**Repair assignment:** Compare each #461 clause against the present writer and transaction boundary. Retain current guards. Add a regression only for a surviving failure at session exit, queued write, cancellation, wake, or consent revision.

**Closure:** Demonstrate current state and exact remaining boundary for each clause. If all are covered, close with current-source and test evidence instead of introducing another writer.

[#461](https://github.com/hungngodev/desk-robot-remix/issues/461)

### B05 — Cancellation ownership must be assessed at the sink

**Priority:** High cross-owner review. **Evidence:** Existing reports with partially addressed scheduling paths.

The scheduler now has terminal-task reconciliation, which appears to address older pre-start capacity leaks. A retired tool can still cross other boundaries if a provider, callback, memory fanout, or speaker session completes late.

**Repair assignment:** Trace task creation, reservation, execution, cancellation, cleanup timeout, and publication. Check the real sink after the final await. Avoid duplicating cancellation registries until a concrete ownership conflict is demonstrated.

**Closure:** Cancellation before coroutine entry, factory exception, repeated cancellation, cleanup timeout, replaced runtime, old room epoch, cross-robot completion, and correct current completion. Verify eventual capacity and bounded teardown.

[#331](https://github.com/hungngodev/desk-robot-remix/issues/331), [#381](https://github.com/hungngodev/desk-robot-remix/issues/381), [#272](https://github.com/hungngodev/desk-robot-remix/issues/272), [#429](https://github.com/hungngodev/desk-robot-remix/issues/429)

### B06 — Visual and room context need end-to-end consent and identity tracing

**Priority:** High review queue. **Evidence:** Existing reports, no new full-path reproduction in this audit.

Walk scene capture, JPEG metadata, pose pairing, room sample, memory retrieval, prompt assembly, tool result, spoken response, and storage. Verify robot, head boot, source sequence, source time, consent epoch, and human-turn ownership at the relevant consumers.

**Closure:** Wrong robot, wrong boot, old origin, reordered sample, disconnected room station, revoked camera consent, revoked peer sharing, slow recall, and a valid observation that produces one grounded response. Record diagnostics when a geometric consumer cannot use otherwise useful context.

Related issue families include [#307](https://github.com/hungngodev/desk-robot-remix/issues/307), [#313](https://github.com/hungngodev/desk-robot-remix/issues/313), [#383](https://github.com/hungngodev/desk-robot-remix/issues/383), and the memory/vision rows in the appendix.

## 7. Firmware acquisition and actuation review assignments

The following items require current production-service tests before claiming their historical report still fails. Inspect bus selection, initialization, conversion, validity, sequence, freshness, and final consumer as separate stages.

| Concern | Specific review and expected evidence | Existing issue |
| --- | --- | --- |
| Accessory startup state | Prove that successful mux discovery cannot substitute for completed sensor initialization after partial setup failure | [#464](https://github.com/hungngodev/desk-robot-remix/issues/464) |
| CAP1188 and paw mux integrity | Inject uncertain write/STOP completion and show that the current critical safety owner sees the fault before admitting motion | [#436](https://github.com/hungngodev/desk-robot-remix/issues/436) |
| AS5600 raw integrity | Check reserved bits and magnet/angle semantics before masking values or refreshing acquisition identity | [#454](https://github.com/hungngodev/desk-robot-remix/issues/454) |
| INA226 overflow | Exercise the overflow bit through the shared Wire service and prove prior valid current cannot become newly fresh | [#463](https://github.com/hungngodev/desk-robot-remix/issues/463) |
| Servo output receipts | Validate pulse configuration and distinguish rejected LEDC output from successfully applied state at the actuator owner | [#441](https://github.com/hungngodev/desk-robot-remix/issues/441) |
| APDS9960 saturation | Verify actual observability, clear/retry behavior, classifier retirement, and a distinct post-clear conversion | [#471](https://github.com/hungngodev/desk-robot-remix/issues/471) |
| VL53L0X startup | Accumulate transport failures throughout initialization and reject boot-health admission after a failed stage | [#442](https://github.com/hungngodev/desk-robot-remix/issues/442) |
| IMU after qualification | A conversion acquired while disabled cannot become the first qualifying conversion after re-enable | [#470](https://github.com/hungngodev/desk-robot-remix/issues/470) |
| PN532 initial transient fault | Prove bounded recovery after initial NACK through the real service with current consent | [#462](https://github.com/hungngodev/desk-robot-remix/issues/462) |
| MPU6050 identity | Record physical I2C address independently of WHO_AM_I; verify AD0 configuration and actual carrier | [#520](https://github.com/hungngodev/desk-robot-remix/issues/520) |
| Sensor diagnostic ranges | Separate BMP280 diagnostic plausibility from manufacturer-range environmental evidence | [#472](https://github.com/hungngodev/desk-robot-remix/issues/472) |
| Haptic uncertainty | Recheck possible HIGH edge followed by failed readback, verified LOW, recovery window, and queued movement at the boundary | Accessory service and body owner, review existing haptic issues |
| Pose and traction | Require the existing translation-quality evidence contract at map/route consumers; identify the real qualified XY producer | Spatial guides and current pose issues |
| Dock attempts | Cancel a pending capture, retry with a new attempt, then deliver the older frame/IR result; prove no old movement or completion | Dock/controller issue family |

A passing helper test should be followed by the production service/fake-bus case that supplies the observation to the body owner. Physical stopping distance, independent cutoff timing, actuator force, and optical geometry need their own measurements.

## 8. Purchasing, exact assemblies, and builder blockers

The first-unit boundary is one complete robot, one dock, and one shared station. The approved cap is $300 landed with prior spend. ZIP 01002 is the recorded estimate destination. The selected drivetrain remains 5 V 28BYJ-48/ULN2003.

### P01 — Active instructions still disagree about cap and stock

**Priority:** High builder correctness. **Evidence:** Current source inspection.

The active shopping-agent checklist still contains $50 instructions at lines 5, 42, 124, and 140. The spatial contract also retains $50 at line 30. The decision log has both the current $300 decision and older prose asserting an unchanged $50 cap. Older station prose describes owned Feather stock, while the current selected controller is XIAO with zero reported owned stock.

**Repair assignment:** Review every active inbound link. Mark dated historical decisions clearly and make operative instructions derive from the current policy and stock. Integrate local `f4ee88ef` where it applies, then fix remaining active clauses that commit does not cover.

**Closure:** Assert current cap and exact selected stock through builder-facing outputs. Preserve the corrected $13.67 Sense payment once. Verify old quoted prices stay historical.

[#495](https://github.com/hungngodev/desk-robot-remix/issues/495), [#496](https://github.com/hungngodev/desk-robot-remix/issues/496), [#320](https://github.com/hungngodev/desk-robot-remix/issues/320)

### P02 — Complete the following role decisions and trace their implementation

| Role or assembly | Decision/evidence to obtain | Integration check | Issue |
| --- | --- | --- | --- |
| Protected 1S pack and BQ24075 temperature path | Exact protected pack, connector, NTC arrangement, charger settings, restraint | Actual charge/temperature producer and independent cutoff inputs | #72, #94, #25 |
| INA226 5 mOhm Kelvin carrier | Exact carrier or fully specified reviewed assembly and sense wiring | Guarded stepper signed-current producer | #487, #493 |
| XIAO station power | Exact regulator/module, decoupling, USB 5 V branches, connectors, loaded and thermal envelope | Station sensor startup and simultaneous peak sampling | #492, #513 |
| Non-magnetic dock contacts | Exact mating geometry, retention, current path, cold-contact interlock | Contact/seat/charge state transitions and CPU-stall behavior | #490 |
| Dock adapter connection | Selected GST18A05-P1J mating harness and separately required cord | Polarity, strain relief, fuse and charger connection | #509 |
| Speaker and amplifier enclosure | Selected rectangular speaker plus actual amp PCB dimensions and openings | Head speaker/mic path and fitted AEC | #491, #480, #47 |
| Amplifier straps and protected feed | Delivered SD_MODE, gain, decoupling and protected supply assembly | 32 kHz output path and bounded reset/shutdown behavior | #499, #500 |
| Belly and jaw divider pair | Two complete divider assemblies, reference rail, returns, connector and values | ADS1115 channels and fault plausibility | #503, #522 |
| Reset bias | Each profile's actuator and driver startup bias components | Reset/brownout/startup remains inhibited | #508 |
| Capacitive touch and Qwiic-like wiring | Exact breakout connector pitch, electrode harness, direct-stop connection | Actual pinout, addressed controller and touch events | #150, #507, #521 |
| NFC | Selected Grove PN532 conversion to four-wire I2C with mode settings and harness | Probe/retry and normalized observation consumer | #519 |
| Dock beacon | Selected Nano A000005, upload interface/cable, exact beacon assembly | Timer/code path, identity, terminal optical geometry | #510 |
| Camera | Actual supplied Sense sensor/module and focus behavior | Capture metadata, per-resolution calibration, enclosure fit | #512 |
| Encoder magnets | Bundled magnet geometry and real quantities before purchasing replacements | AS5600 magnetic quality and signed wheel capture | #504 |
| Optional RGB and lab PIR | Scope classification and explicit selected profile | Optional degradation and correct first-unit gating | #505, #498 |
| Selected station controller evidence | XIAO source/build ownership on its buy row | Buildable XIAO profiles and external power route | #497, #483–#485, #489 |
| ToF stock and packs | Accepted installation stock, two-pack identity, eight lane positions | No credit for uninspected or evaluation-only parts | #478, #477, #494 |
| Selected mux pilot | Two SparkFun BOB-16784 boards, paired address setup and exact listing quote | Canonical two-mux isolation and source tests | #506 |
| Short-tail FSR | Exact Interlink 34-00015 selection and mounting/rim/lead route | Force calibration and jaw geometry | #502 |
| Haptic and switched power | Exact role choice and cutoff/feed compatibility | Existing opt-in profile and uncertainty interlock | #162, #157, #156 |

Selecting an exact compatible part can proceed from source specifications, established same-feature references, electrical analysis, dimensional checks, and implementation contracts. Commissioning measurements close the named fitted operating claims. Keep the ordering review, actual checkout calculation, and physical release decisions individually inspectable.

### P03 — Use one complete quantity and cost calculation

Publish pilot pack math, accepted stock allocation, and complete-order pack math as tested dependent units. Recheck A03 before publication.

Required accounting cases:

- One amplifier needs one three-pack at the recorded $2.59 quote.
- Five amplifiers need two packs and deliver six units.
- Eight ToF boards need four two-packs at the recorded $2.99 quote.
- Evaluation-only or rejected ToF boards do not reduce installed demand.
- Accepted stock reduces demand before retail rounding.
- Projected pack surplus does not create received stock.
- Unknown package identities and prices stay explicitly unknown.
- Prior paid stock remains in prior spend even if rejected for installation.
- Shipping/tax/discount/duties apply at the documented seller/order boundary.
- Required custom assemblies contribute their real child components.
- An incomplete total must identify which categories and lines remain unpriced.

The prepared $233.87 subtotal excludes unresolved roles and delivered fees. The $13.67 known Sense payment is a documented prior-spend floor. Reconcile the complete spend register before asserting total remaining budget.

## 9. CAD, assembly, and clean-checkout workflow

| Assignment | Required result | Existing work |
| --- | --- | --- |
| Standalone exporter/Fusion import | The documented commands find their shared validator without a global app install | PR #517, 92 related tests passed and 61 OpenSCAD-dependent skips recorded |
| ToF carrier fit datums | Exact mounting holes, pin/header direction, optical window, height and retention are measurable | PR #518 and local `2d197301` |
| Amp carrier fit | Actual selected PCB dimensions, straps, connector, thermal/clearance and feed entry are recorded | Local `7d501503` |
| Gripper derivatives | Separate attributed repaired copies preserve intended tooth, shaft, rack, horn and backlash geometry | #475, original topology problems remain |
| Temporary reference classification | Manifest and builder labels identify FSR pocket and ToF apertures as fit references until qualified | #511 |
| MG90S screen input | Duplicate/nonfinite/type-confused JSON cannot influence a sweep result | Local `fa9d7ff7`, #482 |
| Printable assembly | Scale/orientation, source license, dimensions, all eight optical paths, servo sweep, battery restraint and connectors form a reproducible route | CAD/build issue family |

Use the original licensed meshes as provenance. A watertight repaired mesh still requires dimensional and functional validation. A source bounding box or fit coupon cannot establish a completed protective battery assembly or loaded gripper.

## 10. Code quality improvements with concrete reasons

### Q01 — Separate current instructions from historical decisions

Contradictory cap, stock, camera, and station statements can redirect builders and agents toward different implementations. Preserve rationale in dated history, then put current normative instructions behind the current canonical plan and decision rows.

**Proof of improvement:** Follow each active builder link and compare part identity, quantity, voltage, driver profile, and cost scope with the generated view. A dated quote remains attributable and cannot silently set a current total.

### Q02 — Protect public behavior before splitting large owners

At the default snapshot:

| Module | Lines | Responsibilities to inspect before extraction |
| --- | ---: | --- |
| `pet.py` | 6,080 | Event admission, initiative, evidence grants, speech, memory publication, handling and shutdown |
| Native voice overlay | 4,150 | Backend stream, VAD/ASR, tool routing, video, speaker floor and shutdown |
| Procurement release script | 3,462 | Plan validation, projections, pilot quotes, stock, costs, evidence attachment and Markdown |
| Controller | 3,105 | Motion requests, perception, grasp, dock, permit and attempt lifetimes |
| Multimodal path | 2,868 | Context construction, tool/vision ownership and obsolete-result handling |

Size is a review locator. Begin extraction only after naming a duplicated policy or an ownership conflict. Prefer pure parsers/renderers and immutable evidence calculations where existing callers can retain their public interface. Keep asynchronous retirement and physical authority in their present owners until a tested migration covers every caller.

**Closure:** A narrow diff with callers traced, supported older data covered, no new parallel owner, and the same behavioral entrypoint tests before and after extraction.

### Q03 — Replace wording-sensitive checks with behavior-preserving assertions

The baseline's two earlier IMU failures froze an audit phrase. The replacement checks current allocation, hardware selection, and qualification state. Apply that principle to shopping and builder tests that currently accept a header or phrase while missing changed quantities or authority.

**Closure:** Mutating the relevant quantity, selected SKU, approval state, owner, or freshness boundary causes the test to fail. Cosmetic text changes preserve coverage.

### Q04 — Test combinations that erase a discriminator

A03 demonstrates why individual field deletion is insufficient. Review schema tests where every negative case retains another marker that selects a safer branch.

**Cases:** All metadata absent, empty mapping, historical supported schema, multiple fields missing, falsy-versus-missing values, wrong but well-formed identity, and a valid positive control.

### Q05 — Keep build reproducibility complete

The runtime lock does not constrain every isolated build dependency. `code/pyproject.toml` declares unrestricted Hatchling in its build system.

**Repair assignment:** Determine how the workflow creates its isolated build environment, then constrain its backend using the established toolchain policy. Verify installation and wheel/sdist construction with the pinned environment. Document the actual resolved backend.

[#459](https://github.com/hungngodev/desk-robot-remix/issues/459)

### Q06 — Exercise the selected profile in every verifier

The selected XIAO profiles were absent from the common verifier and CI before #486. Audit declared environments, common verifier jobs, workflow compile steps, dependency checks and builder defaults as one set. Include profile-specific package inheritance, board identity and supported optional combinations.

**Closure:** Every declared supported environment has the intended verification path. A newly added environment missing from that path fails an inventory test. Preserve reference profiles deliberately.

### Q07 — Make errors and diagnostics truthful at the consumer

Apply the A04 and A05 distinctions across status, acquisition, action and evidence APIs. A missing Boolean must remain unknown or be rejected. A command request, successful transport, actuator output, sensor observation and physical result need distinct states where the product depends on that difference.

**Closure:** Failure and partial-completion cases cannot produce the same successful consumer claim as the real positive path. No additional state is needed where existing fields already express the distinction.

### Q08 — Use a single reviewable recovery record for local work

Historical snapshots, prepared fixes and current default code overlap. A filename hash is a starting point. Classify each behavior as equivalent, carried forward, combined, superseded, retained locally, or blocked.

**Closure:** Every accepted change has a current owner and evidence. Unrelated editor indexes, private files, recovered patches and generated dependencies stay outside the project diff. The original main checkout's 349 pending paths remain recoverable.

## 11. Public interfaces and compatibility decisions for later repairs

| Boundary | Intended compatibility treatment | Required negative case |
| --- | --- | --- |
| Pack quote input | Supported historical unit quotes remain readable; a selected known multipack requires explicit verified pack basis | All optional pack fields absent on a known multipack |
| USB status | Selected guarded schema requires exact arm Boolean; any supported older diagnostic response reports unknown explicitly | Missing/null/string/numeric arm field |
| STOP trace | Missing identity or milestone remains unknown; observed send has its own timestamp | A successful send without matching device evidence |
| Overlap outcome | One current candidate yields one consumed terminal action | Late transcription or timeout from a retired candidate |
| Physical evidence | Historical records remain attributable; current build selection is explicit | Same source/carrier but different assembly/image/calibration |
| Station profile | Selected XIAO has its own pinned board/core; Feather remains a declared reference where retained | XIAO resolves through wrong core or default board |
| Pose | Existing diagnostic formats stay explicitly supported where intended; translation consumers require their current evidence contract | Legacy aggregate quality treated as sufficient XY |
| Memory publication | Existing transaction predicates remain final authority at commit | Revoked permission between queueing and actual write |

Each implementation assignment should state whether it changes a wire schema, stored record, CLI output, or internal predicate. Include migrations and caller changes in that unit. This audit does not introduce a new protocol.

## 12. Repair sequence and dependencies

### Stage 1 — Restore the proposed baseline

Repair A01 and A02 on #486. Run focused tests, required Ruff, all relevant firmware inventory checks and the full host suite. Investigate A07 without weakening its semantic fence. Review all related PR comments. Merge when all required results match the proposed head.

### Stage 2 — Integrate published and saved units

After #486 merges, update #517/#518 to include the corrected baseline, retarget them to the default branch, inspect their distinct changes, and run their own checks.

Then publish coherent units for pilot packs, stock allocation, complete-order packs with A03 corrected, selected XIAO builder defaults, UART profile mapping, STOP truth, overlap owner, and fuel freshness. Each unit carries a receipt and current-source review.

### Stage 3 — Complete live runtime and safety integration

Implement native overlap consumption, proactive bid lifecycle, outstanding publication/cancellation boundaries, and selected-profile sensor integration. Run real entrypoint interleavings before claiming whole trackers complete.

### Stage 4 — Finish exact first-unit purchasing and mechanical design

Close exact roles in section 8. Resolve the remaining assembly/source/wiring details before asking a builder to order the whole system. Derive the full cart from the current plan. Reconcile stock and prior spend, obtain checkout fees, and show every remaining uncertainty.

### Stage 5 — Execute commissioning against one identified fitted build

Use the corrected evidence identity and run selection. Carry out each named physical procedure with the selected assembly. Keep current failures, prior attempts, calibrated values and residual limits attributable. Expansion to five pets follows the first-unit acceptance contract.

## 13. Original saved-work inventory

These entries retain the original local references. Use the current continuation above to identify subsequently merged work before attempting a new integration.

| Unit | Commit or head | Publication/disposition | Recorded verification |
| --- | --- | --- | --- |
| Baseline XIAO/CI recovery | `2bd619cc` | Published #486, two host blockers | Six station builds and inventories, room sanitizers, all five former failing nodes passed |
| CAD standalone import | `e8e445ed` | Published #517 | Two isolated regressions, 92 passed/61 skipped |
| Selected ToF guide/fit | `237722f2` | Published #518 | 477 focused checks |
| Pilot pack publication | `f485d657`, `9d01dd0a`, `06fa902b` | Local, includes downstream test repairs | 683 relevant tests |
| ToF installation stock | `64443eea` | Local, depends on pilot representation | Broader combined accounting checks recorded |
| Complete-order pack totals | `acd26c27` | Local, A03 remains to fix | Prior suite 1,207 passed; A03 probe found an uncovered case |
| XIAO builder route | `689c63c0` plus seven modified files | Local unfinished unit | Final verification incomplete |
| STOP evidence/urgent flush | `640591e2` | Local | 756 related tests |
| Overlap deadline owner | `2194e8f1` | Local | 566 related tests |
| Native overlap integration branch | `f5fbb6d8` | Contains prerequisite cherry-picks only | Native integration still to implement |
| Fuel receipt deadline | `2f2af703` | Local | 119 proactive plus 350 neighboring tests |
| Head profile UART | `d30edf23` | Local | 130 overlay tests and 47 subtests in stable worktree |
| Charging architecture guide | `15ab6afb` | Local | Targeted documentation/contracts recorded |
| Strict MG90S JSON screen | `fa9d7ff7` | Local | 24 focused tests |
| Amp fit record | `7d501503` | Local, follows ToF record | Focused documentation checks |
| Shopping checklist parity | `f4ee88ef` | Local | Canonical cap/stock/FSR checks recorded |
| Selected mux pilot | Branch `fix/selected-mux-pilot` at `acd26c27` | No implementation edits saved | Assignment remains open |

For integration, rebase or port only the distinct change onto the then-current default. Inspect full resulting diffs and preserve unrelated local work.

## 14. Validation procedures for the next engineer

### Baseline checks

Run from `code/` in the selected implementation checkout.

```bash
uv sync --extra dev --python 3.11 --locked
uv run --no-sync pytest -q   tests/test_source_map_inventory.py   tests/test_stepper_wroom_contracts.py   tests/test_room_station_dependency_lock.py   tests/test_verify_system.py
uv run --no-sync ruff check   laptop/src laptop/server/overlay laptop/server/*.py   tests scripts firmware/head/*.py firmware/head/tests
uv run --no-sync pytest -q -ra tests firmware/head/tests
```

Use the current workflow for exact firmware and sanitizer commands, pinned upstream restoration, and OpenCV installation. Mac-local C++ probes may need the SDK C++ include directory set for that process. Record that environment condition instead of modifying project source to mask it.

### Cross-layer scenario matrix

| Scenario | Observation that closes the software case |
| --- | --- |
| STOP while bookkeeping raises | Urgent bounded send is attempted, uncertain owner retained, failure cannot admit new speech |
| Backchannel then correction | Initial backchannel leaves current tool active, correction retires it once |
| Deadline with no ASR | Pending candidate produces the intended interruption and cannot reopen P3 prematurely |
| Late tool after revoke/regrant | Result cannot enter prompt, playback or memory under the new grant |
| Fuel sample ages during queue | Measured claim is denied at final speech admission while a valid social control can proceed |
| Wrong robot or rebooted head | Observation cannot extend the other robot's current continuity |
| Bus fault during optional read | Critical safety owner receives the fault in time to deny the next request |
| Pickup while route/capture pending | Old origin and pending result cannot authorize translation |
| Dock cancellation and retry | Late old frame/IR/contact result cannot advance the new attempt |
| Legacy pack quote | Known multipack remains unpriced until exact package evidence is supplied |
| Same robot rebuilt | Current run alone scores while old rows and manifests remain recoverable |
| Same source, different installed image | Measured acceptance cannot be silently transferred |
| Clean checkout builder walk | Every advertised command, artifact path, connector and quantity resolves through one coherent route |

### Audit document checks

Before handing off this document:

1. Verify the default and PR heads recorded in section 1.
2. Count open issues and compare their ID set with the appendix.
3. Require exactly one primary workstream per indexed issue.
4. Check local relative links and duplicate headings/IDs.
5. Confirm every reproduced claim states its revision and observed result.
6. Keep source-confirmed concerns distinct from unexecuted historical reports.
7. Review the documentation diff and working-tree status for unrelated changes.

## 15. Audit coverage and limits

The audit checked the live default and PR identities, source tree count, canonical physical trial count, saved branch heads, specific status/voice/accounting/evidence paths, active documentation drift, and all issue identities/titles in the snapshot. Current isolated probes reproduced the two baseline failures and the USB arm-state display defect. The prepared pack regression was reproduced against `acd26c27` in memory.

The earlier full #486 GitHub run had 2 failures, 16,695 passes, 2 skips and 53 passing subtests. The local broad run had 3 failures, 16,577 passes, 119 skips and 53 passing subtests. The audit rerun of those three nodes returned 2 failures and 1 pass. These counts belong to their recorded source and environment.

Parallel read-only scans stopped at a service usage limit. Their preliminary source observations are included with appropriate evidence labels. No additional sanitizer completion or exhaustive per-line review is claimed from those interrupted runs.

Every open issue is indexed below. Many historical reports require fresh verification because the current implementation may already cover part or all of their original claim. New source changes should trigger a targeted refresh of the affected findings.

## 16. Issue coverage register with current GitHub state

The register assigns all 425 unique issues from the original and refreshed snapshots a primary workstream. It includes 383 currently open issues and 42 original issues now closed on GitHub. A primary assignment guides the first review and does not erase cross-layer dependencies. Titles are retained for searchability.

Review status meanings:

- **Finding** links to a detailed item above.
- **Saved work** identifies a prepared change requiring integration review.
- **Partial/current check** identifies an issue whose original claim appears partly addressed.
- **Physical** identifies an explicitly fitted measurement assignment.
- **Tracker** identifies a ledger or broad coordination record.
- **Indexed** requires reading the current source and original evidence before disposition.



### Workstream counts

| Primary workstream | Recorded issues |
| --- | ---: |
| Body sensing and safety | 64 |
| Brain, voice and lifecycle | 149 |
| CAD and builder documents | 14 |
| CI and reproducibility | 26 |
| Head firmware and transport | 9 |
| Memory and privacy | 18 |
| Physical commissioning | 28 |
| Purchasing and hardware roles | 47 |
| Spatial, dock and motion | 32 |
| Test quality and contracts | 36 |
| Tracking and reconciliation | 2 |
| **Total** | **425** |

### Issue-by-issue disposition

GitHub state was refreshed on 2026-12-06 06:29 EST. Closed rows retain their historical audit references.

| Issue | Original title | Primary workstream | Review status |
| --- | --- | --- | --- |
| [#19](https://github.com/hungngodev/desk-robot-remix/issues/19) | DRR-013 · Collect proof of same-feature use | Purchasing and hardware roles | Indexed |
| [#24](https://github.com/hungngodev/desk-robot-remix/issues/24) | DRR-077 · Benchmark local detector candidates | Spatial, dock and motion | Indexed |
| [#25](https://github.com/hungngodev/desk-robot-remix/issues/25) | DRR-087 · Resolve the exact protected 1S path | Purchasing and hardware roles | Indexed |
| [#32](https://github.com/hungngodev/desk-robot-remix/issues/32) | DRR-079 · Verify target and hard-negative fixtures | Test quality and contracts | Indexed |
| [#46](https://github.com/hungngodev/desk-robot-remix/issues/46) | DRR-014 · Verify the exact GY-530 carrier | Purchasing and hardware roles | Indexed |
| [#47](https://github.com/hungngodev/desk-robot-remix/issues/47) | DRR-016 · Confirm the selected playback pair | Purchasing and hardware roles | Indexed |
| [#72](https://github.com/hungngodev/desk-robot-remix/issues/72) | DRR-125 · Resolve the exact protected pack and connector | Purchasing and hardware roles | Indexed |
| [#83](https://github.com/hungngodev/desk-robot-remix/issues/83) | DRR-020 · Compute landed cost and prior spend | Purchasing and hardware roles | Indexed |
| [#94](https://github.com/hungngodev/desk-robot-remix/issues/94) | DRR-126 · Resolve the exact charger and temperature input | Purchasing and hardware roles | Indexed |
| [#119](https://github.com/hungngodev/desk-robot-remix/issues/119) | DRR-078 · Pin the selected detector’s provenance | Spatial, dock and motion | Indexed |
| [#131](https://github.com/hungngodev/desk-robot-remix/issues/131) | DRR-146 · Confirm stocked WROOM, OLED and positional servos | Purchasing and hardware roles | Indexed |
| [#145](https://github.com/hungngodev/desk-robot-remix/issues/145) | DRR-166 · Verify the final print pack contents against actual measurements | Physical commissioning | Physical, sections 8/9/14 |
| [#150](https://github.com/hungngodev/desk-robot-remix/issues/150) | DRR-171 · Resolve purchase role touch_electrodes | Purchasing and hardware roles | Indexed |
| [#156](https://github.com/hungngodev/desk-robot-remix/issues/156) | DRR-178 · Resolve purchase role cap_power | Purchasing and hardware roles | Indexed |
| [#157](https://github.com/hungngodev/desk-robot-remix/issues/157) | DRR-179 · Resolve purchase role switch_power | Purchasing and hardware roles | Indexed |
| [#162](https://github.com/hungngodev/desk-robot-remix/issues/162) | DRR-184 · Resolve purchase role haptic_driver | Purchasing and hardware roles | Indexed |
| [#169](https://github.com/hungngodev/desk-robot-remix/issues/169) | DRR-091 · Verify passive dock fit | Physical commissioning | Physical, sections 8/9/14 |
| [#170](https://github.com/hungngodev/desk-robot-remix/issues/170) | DRR-051 · Measure optical capture lag | Physical commissioning | Physical, sections 8/9/14 |
| [#171](https://github.com/hungngodev/desk-robot-remix/issues/171) | DRR-090 · Prove independent cutoff under CPU stall | Physical commissioning | Physical, sections 8/9/14 |
| [#172](https://github.com/hungngodev/desk-robot-remix/issues/172) | DRR-043 · Qualify fitted lift and jaw endpoints | Physical commissioning | Physical, sections 8/9/14 |
| [#174](https://github.com/hungngodev/desk-robot-remix/issues/174) | DRR-100 · Verify pack restraint and connector fit | Physical commissioning | Physical, sections 8/9/14 |
| [#175](https://github.com/hungngodev/desk-robot-remix/issues/175) | DRR-101 · Verify all eight optical paths and retention | Physical commissioning | Physical, sections 8/9/14 |
| [#176](https://github.com/hungngodev/desk-robot-remix/issues/176) | DRR-102 · Verify servo sweep and interference | Physical commissioning | Physical, sections 8/9/14 |
| [#177](https://github.com/hungngodev/desk-robot-remix/issues/177) | DRR-103 · Verify the speaker and microphone openings | Physical commissioning | Physical, sections 8/9/14 |
| [#178](https://github.com/hungngodev/desk-robot-remix/issues/178) | DRR-121 · Verify the exact complete delivered cart | Physical commissioning | Physical, sections 8/9/14 |
| [#179](https://github.com/hungngodev/desk-robot-remix/issues/179) | DRR-034 · Measure the swept stopping envelope | Physical commissioning | Physical, sections 8/9/14 |
| [#180](https://github.com/hungngodev/desk-robot-remix/issues/180) | DRR-067 · Calibrate camera intrinsics per resolution | Physical commissioning | Physical, sections 8/9/14 |
| [#181](https://github.com/hungngodev/desk-robot-remix/issues/181) | DRR-069 · Verify tag identity and actual placement | Physical commissioning | Physical, sections 8/9/14 |
| [#182](https://github.com/hungngodev/desk-robot-remix/issues/182) | DRR-094 · Measure net charge and thermal faults | Physical commissioning | Physical, sections 8/9/14 |
| [#183](https://github.com/hungngodev/desk-robot-remix/issues/183) | DRR-108 · Walk the complete assembly and commissioning route | Physical commissioning | Physical, sections 8/9/14 |
| [#184](https://github.com/hungngodev/desk-robot-remix/issues/184) | DRR-142 · Qualify real fitted-head barge-in | Physical commissioning | Physical, sections 8/9/14 |
| [#185](https://github.com/hungngodev/desk-robot-remix/issues/185) | DRR-065 · Measure concurrent Mac and Xiaozhi sessions | Physical commissioning | Physical, sections 8/9/14 |
| [#186](https://github.com/hungngodev/desk-robot-remix/issues/186) | DRR-033 · Qualify mounted IMU pickup and put-down | Physical commissioning | Physical, sections 8/9/14 |
| [#187](https://github.com/hungngodev/desk-robot-remix/issues/187) | DRR-038 · Measure wheel radius and track width | Physical commissioning | Physical, sections 8/9/14 |
| [#188](https://github.com/hungngodev/desk-robot-remix/issues/188) | DRR-054 · Qualify fitted OLED and deliberate touch | Physical commissioning | Physical, sections 8/9/14 |
| [#189](https://github.com/hungngodev/desk-robot-remix/issues/189) | DRR-044 · Qualify keys and wrapped candy separately | Physical commissioning | Physical, sections 8/9/14 |
| [#190](https://github.com/hungngodev/desk-robot-remix/issues/190) | DRR-086 · Qualify re-anchor and moved-start returns | Physical commissioning | Physical, sections 8/9/14 |
| [#191](https://github.com/hungngodev/desk-robot-remix/issues/191) | DRR-143 · Qualify dock approach before electrical tests | Physical commissioning | Physical, sections 8/9/14 |
| [#192](https://github.com/hungngodev/desk-robot-remix/issues/192) | DRR-120 · Trace physical acceptance to one assembly | Physical commissioning | Physical, sections 8/9/14 |
| [#193](https://github.com/hungngodev/desk-robot-remix/issues/193) | DRR-124 · Gate expansion on the complete first unit | Physical commissioning | Physical, sections 8/9/14 |
| [#194](https://github.com/hungngodev/desk-robot-remix/issues/194) | DRR-150 · Qualify real five-pet stationary behavior | Physical commissioning | Physical, sections 8/9/14 |
| [#200](https://github.com/hungngodev/desk-robot-remix/issues/200) | DRR-164 · Verify physical station controller and transport | Physical commissioning | Physical, sections 8/9/14 |
| [#220](https://github.com/hungngodev/desk-robot-remix/issues/220) | DRX-2117 RFC: fitted-head AEC delay confidence and contiguous 600-second echo stability evidence | Physical commissioning | Physical, sections 8/9/14 |
| [#233](https://github.com/hungngodev/desk-robot-remix/issues/233) | DRX-2201 RFC: end-to-end audible STOP deadline and per-hop latency evidence | Brain, voice and lifecycle | Finding A05 |
| [#240](https://github.com/hungngodev/desk-robot-remix/issues/240) | Chat audit: November 30–December 1 findings and verification receipts | Tracking and reconciliation | Tracker |
| [#265](https://github.com/hungngodev/desk-robot-remix/issues/265) | Batch 13 Audit & Research Ledger (DRX-2279..DRX-3014) | Tracking and reconciliation | Tracker |
| [#266](https://github.com/hungngodev/desk-robot-remix/issues/266) | [DRX-2280] Wire async read lifecycle to live turn and P0 authority after fixing scheduler retirement | Brain, voice and lifecycle | Indexed |
| [#267](https://github.com/hungngodev/desk-robot-remix/issues/267) | [DRX-2279] Wire overlap arbitration and correlated STOP telemetry into live runtime | Brain, voice and lifecycle | Finding A05 |
| [#268](https://github.com/hungngodev/desk-robot-remix/issues/268) | [DRX-2281] Wire orthogonal brain arbitration into live preemption boundaries and test mixed triggers | Test quality and contracts | Indexed |
| [#269](https://github.com/hungngodev/desk-robot-remix/issues/269) | [DRX-2282] Wire abrupt-turn and consent retirement into proactive bid ownership | Brain, voice and lifecycle | Indexed |
| [#270](https://github.com/hungngodev/desk-robot-remix/issues/270) | [DRX-2283] Bind claim grants to actual acquisition and turn epochs at publication | Brain, voice and lifecycle | Indexed |
| [#271](https://github.com/hungngodev/desk-robot-remix/issues/271) | [DRX-2284] Preserve suspend-aware proactive receipt and turn epochs across wake and barge-in | Brain, voice and lifecycle | Indexed |
| [#272](https://github.com/hungngodev/desk-robot-remix/issues/272) | [DRX-2285] Consolidate concurrent cancellation ownership and bound provider stream teardown | Brain, voice and lifecycle | Closed on GitHub; Indexed |
| [#273](https://github.com/hungngodev/desk-robot-remix/issues/273) | [DRX-2286] Shopping guide assertions miss role, quantity, price and release-state mutations | Purchasing and hardware roles | Finding Q03/Q04 |
| [#274](https://github.com/hungngodev/desk-robot-remix/issues/274) | [DRX-2287] Strengthen brain arbitration tests against independent fence mutations and interleaved preemption | Test quality and contracts | Indexed |
| [#276](https://github.com/hungngodev/desk-robot-remix/issues/276) | [DRX-2288] Preserve consecutive read-to-clear MPU6050 low-g receipts | Body sensing and safety | Indexed |
| [#277](https://github.com/hungngodev/desk-robot-remix/issues/277) | [DRX-2289] Require explicit drivetrain selection or stepper-first header default | Body sensing and safety | Indexed |
| [#278](https://github.com/hungngodev/desk-robot-remix/issues/278) | [DRX-2290] Fail closed on procurement CI pipeline failures and migrate stale release source authority | CI and reproducibility | Indexed |
| [#279](https://github.com/hungngodev/desk-robot-remix/issues/279) | [DRX-2291] Distinguish provisional battery fit coupon from final CAD cavity and release CLI from review | CAD and builder documents | Indexed |
| [#280](https://github.com/hungngodev/desk-robot-remix/issues/280) | [DRX-2292] configure.py can publish inconsistent listener and advertised WebSocket ports | CI and reproducibility | Indexed |
| [#281](https://github.com/hungngodev/desk-robot-remix/issues/281) | [DRX-2293] Wire scoped proactive bid outcomes and evidence grants into PetController | Brain, voice and lifecycle | Closed on GitHub; Finding B02 |
| [#282](https://github.com/hungngodev/desk-robot-remix/issues/282) | [DRX-2294] Bind extended proactive receipts to source freshness and consent through speech | Brain, voice and lifecycle | Closed on GitHub; Finding B03 |
| [#283](https://github.com/hungngodev/desk-robot-remix/issues/283) | [DRX-2297] Bound proactive penalty state and isolate evidence snapshots under burst load | Brain, voice and lifecycle | Indexed |
| [#284](https://github.com/hungngodev/desk-robot-remix/issues/284) | [DRX-2300] Assert proactive receipt contents and interleaved cancellation at real publication boundaries | Test quality and contracts | Indexed |
| [#285](https://github.com/hungngodev/desk-robot-remix/issues/285) | [DRX-2301] Strengthen duplex mutation oracles at real speech, privacy and STOP boundaries | Test quality and contracts | Indexed |
| [#286](https://github.com/hungngodev/desk-robot-remix/issues/286) | [DRX-2302] MPU6050 read-to-clear low-g evidence can be undercounted across consecutive polls | Body sensing and safety | Indexed |
| [#287](https://github.com/hungngodev/desk-robot-remix/issues/287) | [DRX-2304] Reject ambiguous lift calibration inputs and lock the example readiness contract | Spatial, dock and motion | Indexed |
| [#288](https://github.com/hungngodev/desk-robot-remix/issues/288) | [DRX-2305] PLAN Stage 1/3 lacks canonical Fusion measurement and independent stepper cutoff gates | CAD and builder documents | Indexed |
| [#289](https://github.com/hungngodev/desk-robot-remix/issues/289) | [DRX-2306] Existing Xiaozhi overlay refresh lacks recovery after write failure | Head firmware and transport | Indexed |
| [#290](https://github.com/hungngodev/desk-robot-remix/issues/290) | [DRX-2307] Brain orchestration RFC: authoritative statechart regions and scoped resource retirement | Brain, voice and lifecycle | Indexed |
| [#291](https://github.com/hungngodev/desk-robot-remix/issues/291) | [DRX-2308] Revalidate live receptivity at P3 delivery and define consent-scoped interruptibility | Brain, voice and lifecycle | Indexed |
| [#292](https://github.com/hungngodev/desk-robot-remix/issues/292) | [DRX-2309] Extract pure backoff metadata parsing and qualitative claim predicates | Brain, voice and lifecycle | Indexed |
| [#293](https://github.com/hungngodev/desk-robot-remix/issues/293) | [DRX-2310] Overlap deadline releases P3 before resolution; native caller ignores classification | Brain, voice and lifecycle | Finding A06 |
| [#294](https://github.com/hungngodev/desk-robot-remix/issues/294) | [DRX-2313] Touch burst overflow bypasses protected attention eviction and leaks timestamp metadata | Brain, voice and lifecycle | Indexed |
| [#295](https://github.com/hungngodev/desk-robot-remix/issues/295) | [DRX-2315] Complete active shopping identity mutation matrix and projection contract coverage | Purchasing and hardware roles | Finding Q04 |
| [#296](https://github.com/hungngodev/desk-robot-remix/issues/296) | [DRX-2316] Separate MAX17048 register-read freshness from physical conversion freshness before motor recovery | Body sensing and safety | Indexed |
| [#297](https://github.com/hungngodev/desk-robot-remix/issues/297) | [DRX-2319] Clarify SparkFun mux dimensional datums and verify CAD envelope parity | CAD and builder documents | Indexed |
| [#298](https://github.com/hungngodev/desk-robot-remix/issues/298) | [DRX-2320] Launcher preflight needs executable failure-path contract coverage | CI and reproducibility | Indexed |
| [#299](https://github.com/hungngodev/desk-robot-remix/issues/299) | [DRX-2321] Preserve pickup and barge-in audio continuity across speaker cleanup and pre-roll overflow | Brain, voice and lifecycle | Indexed |
| [#300](https://github.com/hungngodev/desk-robot-remix/issues/300) | [DRX-2323] Fence mic pre-roll acquisition and overlap callbacks against retired epochs | Brain, voice and lifecycle | Indexed |
| [#301](https://github.com/hungngodev/desk-robot-remix/issues/301) | [DRX-2327] Close strict head drain receipt mismatch and fence wake/barge speaker handoff | Head firmware and transport | Indexed |
| [#302](https://github.com/hungngodev/desk-robot-remix/issues/302) | [DRX-2328] Strengthen conversation mutation oracles for lease waits, head receipts and real VAD interleavings | Test quality and contracts | Indexed |
| [#303](https://github.com/hungngodev/desk-robot-remix/issues/303) | [DRX-2329] Cover real Runtime.close repeated cancellation at the API lifespan seam | Brain, voice and lifecycle | Indexed |
| [#304](https://github.com/hungngodev/desk-robot-remix/issues/304) | [DRX-2330] Fence yaw continuity on missed low-g evidence and expired acquisition lifetime | Spatial, dock and motion | Indexed |
| [#305](https://github.com/hungngodev/desk-robot-remix/issues/305) | [DRX-2333] Specify selected 5V stepper fit datums and independent cutoff gate in Fusion assembly guide | CAD and builder documents | Indexed |
| [#306](https://github.com/hungngodev/desk-robot-remix/issues/306) | [DRX-2334] Bound passive dock IR observation across head-lock wait and adapter cancellation | Spatial, dock and motion | Indexed |
| [#307](https://github.com/hungngodev/desk-robot-remix/issues/307) | [DRX-2336] Scope semantic claim versions and atomically consolidate evidence before voice recall | Memory and privacy | Indexed |
| [#308](https://github.com/hungngodev/desk-robot-remix/issues/308) | [DRX-2340] Isolate VAD preemption from optional attention failures and retain uncertain lease recovery | Brain, voice and lifecycle | Indexed |
| [#309](https://github.com/hungngodev/desk-robot-remix/issues/309) | [DRX-2342] Strengthen memory route mutation oracles and required-write interleaving coverage | Spatial, dock and motion | Indexed |
| [#310](https://github.com/hungngodev/desk-robot-remix/issues/310) | [DRX-2343] Strengthen readonly planner interleaving tests with production callback parity and bounded failure recovery | Test quality and contracts | Indexed |
| [#311](https://github.com/hungngodev/desk-robot-remix/issues/311) | [DRX-2345] Centralize ToF driver cache expiry and controller freshness boundaries | Body sensing and safety | Indexed |
| [#312](https://github.com/hungngodev/desk-robot-remix/issues/312) | [DRX-2348] Failed runtime shutdown permits replacement while prior cleanup is still pending | Brain, voice and lifecycle | Indexed |
| [#313](https://github.com/hungngodev/desk-robot-remix/issues/313) | [DRX-2349] Bind native speech receipts and attention mutations to the authoritative scoped turn lease | Test quality and contracts | Closed on GitHub; Indexed |
| [#314](https://github.com/hungngodev/desk-robot-remix/issues/314) | [DRX-2350] Add bounded visual-first proactive bid escalation without blocking the speech floor | Brain, voice and lifecycle | Indexed |
| [#315](https://github.com/hungngodev/desk-robot-remix/issues/315) | [DRX-2354] Fence body receipt epochs across pickup, touch burst, putdown and immediate VAD | Body sensing and safety | Indexed |
| [#316](https://github.com/hungngodev/desk-robot-remix/issues/316) | [DRX-2355] Preserve consumed touch burst when proactive speaker cancellation times out | Brain, voice and lifecycle | Indexed |
| [#317](https://github.com/hungngodev/desk-robot-remix/issues/317) | [DRX-2356] Strengthen spatial pose response and interleaved memory regression assertions | Spatial, dock and motion | Indexed |
| [#318](https://github.com/hungngodev/desk-robot-remix/issues/318) | [DRX-2357] Attention test coverage gaps in authenticated VAD provenance, owner fencing, and cancellation teardown | Test quality and contracts | Indexed |
| [#319](https://github.com/hungngodev/desk-robot-remix/issues/319) | [DRX-2358] Bound UART reply serialization and reject empty payloads | Head firmware and transport | Indexed |
| [#320](https://github.com/hungngodev/desk-robot-remix/issues/320) | [DRX-2361] Rounded CAD concept and product definition retain superseded procurement and sensor assumptions | CAD and builder documents | Finding P01 |
| [#321](https://github.com/hungngodev/desk-robot-remix/issues/321) | [DRX-2362] Validate robot status response before admitting telemetry receipts | Brain, voice and lifecycle | Indexed |
| [#322](https://github.com/hungngodev/desk-robot-remix/issues/322) | [DRX-2364] Pre-roll overflow and variable frame capacity can silently truncate barge-in audio | Brain, voice and lifecycle | Indexed |
| [#323](https://github.com/hungngodev/desk-robot-remix/issues/323) | [DRX-2367] Extract proactive memory receipt payload from consent-fenced IO (RFC) | Memory and privacy | Indexed |
| [#324](https://github.com/hungngodev/desk-robot-remix/issues/324) | [DRX-2369] Touch receipt loses suspend clock and turn fence across pickup/putdown awaits | Brain, voice and lifecycle | Indexed |
| [#325](https://github.com/hungngodev/desk-robot-remix/issues/325) | [DRX-2370] Preserve original ASR sleep-clock provenance in delayed pickup reconciliation and strengthen lift tests | Test quality and contracts | Indexed |
| [#326](https://github.com/hungngodev/desk-robot-remix/issues/326) | [DRX-2371] Add independent reset high-water and generation mutation witnesses | Test quality and contracts | Indexed |
| [#327](https://github.com/hungngodev/desk-robot-remix/issues/327) | [DRX-2373] Retire latched INA226 conversion-ready evidence across shared accessory bus faults | Body sensing and safety | Indexed |
| [#328](https://github.com/hungngodev/desk-robot-remix/issues/328) | [DRX-2372] Recover CliffGuard acquisition after a silent lane exceeds the uint32 half-range | Body sensing and safety | Indexed |
| [#329](https://github.com/hungngodev/desk-robot-remix/issues/329) | [DRX-2374] Make CLI default robot template stepper-first and pin disarmed example contract | Body sensing and safety | Indexed |
| [#330](https://github.com/hungngodev/desk-robot-remix/issues/330) | [DRX-2376] Reject targetless navigation before voice deferral consumes a permit | Spatial, dock and motion | Indexed |
| [#331](https://github.com/hungngodev/desk-robot-remix/issues/331) | [DRX-2377] Retire pre-start cancelled tool leases and verify end-to-end obsolete-result fences | Brain, voice and lifecycle | Partial/current check B04/B05 |
| [#332](https://github.com/hungngodev/desk-robot-remix/issues/332) | [DRX-2378] Fence abrupt user corrections from reservation entry through recall and speech | Memory and privacy | Indexed |
| [#333](https://github.com/hungngodev/desk-robot-remix/issues/333) | [DRX-2379] Fix pre-entry tool cancellation and factory-failure capacity leaks; verify cross-owner P0 fence | Brain, voice and lifecycle | Indexed |
| [#334](https://github.com/hungngodev/desk-robot-remix/issues/334) | [DRX-2380] Retire pre-start cancelled tool leases and fence abrupt consent/turn changes | Brain, voice and lifecycle | Indexed |
| [#335](https://github.com/hungngodev/desk-robot-remix/issues/335) | [DRX-2382] Fence rapid quiet/focus ABA transitions with monotonic revisions and chaos regressions | Brain, voice and lifecycle | Indexed |
| [#336](https://github.com/hungngodev/desk-robot-remix/issues/336) | [DRX-2383] Bound handling boot high-water retention across pet restarts and cover burst overflow | Memory and privacy | Indexed |
| [#337](https://github.com/hungngodev/desk-robot-remix/issues/337) | [DRX-2384] Independently test resumption consent grants, exact expiry boundaries and provenance | Test quality and contracts | Indexed |
| [#338](https://github.com/hungngodev/desk-robot-remix/issues/338) | [DRX-2390] Preserve auxiliary acquisition replay fences across invalid samples | Brain, voice and lifecycle | Indexed |
| [#339](https://github.com/hungngodev/desk-robot-remix/issues/339) | [DRX-2391] RFC: deterministic utility arbitration among eligible P3 speech candidates | Brain, voice and lifecycle | Closed on GitHub; Finding B02 |
| [#340](https://github.com/hungngodev/desk-robot-remix/issues/340) | [DRX-2392] Wire verified proactive bid outcomes and restart-safe exponential backoff | Brain, voice and lifecycle | Closed on GitHub; Finding B02 |
| [#341](https://github.com/hungngodev/desk-robot-remix/issues/341) | [DRX-2399] Strengthen PCM format, packet pacing and camera receipt mutation witnesses | Test quality and contracts | Indexed |
| [#342](https://github.com/hungngodev/desk-robot-remix/issues/342) | [DRX-2404] Persist monotonic calibration expiry and reject singular projection domains | Spatial, dock and motion | Indexed |
| [#343](https://github.com/hungngodev/desk-robot-remix/issues/343) | [DRX-2405] Explicit wake edge and stale work fencing across Sense face HSM and Mac turn arbitration | Brain, voice and lifecycle | Indexed |
| [#344](https://github.com/hungngodev/desk-robot-remix/issues/344) | [DRX-2408] Prioritize host touch and bumper safety revocation before optional body persistence | Body sensing and safety | Indexed |
| [#345](https://github.com/hungngodev/desk-robot-remix/issues/345) | [DRX-2409] Fence social decision consent and reject stale sound receipts before memory admission | Memory and privacy | Indexed |
| [#346](https://github.com/hungngodev/desk-robot-remix/issues/346) | [DRX-2410] Preserve cancellation and surface unconfirmed speaker lease retirement across pickup chaos | Brain, voice and lifecycle | Indexed |
| [#347](https://github.com/hungngodev/desk-robot-remix/issues/347) | [DRX-2412] Cover generation-only fanout mutants, cancellation and post-edit write attempts | Memory and privacy | Indexed |
| [#348](https://github.com/hungngodev/desk-robot-remix/issues/348) | [DRX-2413] Strengthen ambient freshness mutation and overlapping turn coverage | Test quality and contracts | Indexed |
| [#349](https://github.com/hungngodev/desk-robot-remix/issues/349) | [DRX-2414] CAP1188 poll admits noise-invalid and reset-default touch evidence | Body sensing and safety | Indexed |
| [#350](https://github.com/hungngodev/desk-robot-remix/issues/350) | [DRX-2418] Bind hardware CLI requests to hardware runtime mode | Brain, voice and lifecycle | Indexed |
| [#351](https://github.com/hungngodev/desk-robot-remix/issues/351) | [DRX-2419] Preserve semantic read-only planner capacity and enforce closed JSON intent envelopes | Brain, voice and lifecycle | Indexed |
| [#352](https://github.com/hungngodev/desk-robot-remix/issues/352) | [DRX-2420] Preserve SQLite writer leases across MemoryStore file validation and qualify WAL contention | Memory and privacy | Indexed |
| [#353](https://github.com/hungngodev/desk-robot-remix/issues/353) | [DRX-2421] Carry original visual preemption epoch through buffered candidates and P3 speech delivery | Brain, voice and lifecycle | Indexed |
| [#354](https://github.com/hungngodev/desk-robot-remix/issues/354) | [DRX-2422] Fence unrelated proactive speech against live jobs and ground physical action claims | Brain, voice and lifecycle | Indexed |
| [#355](https://github.com/hungngodev/desk-robot-remix/issues/355) | [DRX-2423] Retain proactive head read ownership until actual retirement and fence receipt commits | Brain, voice and lifecycle | Indexed |
| [#356](https://github.com/hungngodev/desk-robot-remix/issues/356) | [DRX-2425] Bound retired visual HTTP tool ownership across repeated barge-in and prove server teardown | Brain, voice and lifecycle | Indexed |
| [#357](https://github.com/hungngodev/desk-robot-remix/issues/357) | [DRX-2426] Missing independent false-VAD and actuator subgate mutation assertions in acoustic trial tests | Test quality and contracts | Indexed |
| [#358](https://github.com/hungngodev/desk-robot-remix/issues/358) | [DRX-2427] Strengthen consent and memory test oracles at real speech, migration and regrant boundaries | Memory and privacy | Indexed |
| [#359](https://github.com/hungngodev/desk-robot-remix/issues/359) | [DRX-2430] Require complete polling coverage for audio benchmark CLI success | Test quality and contracts | Indexed |
| [#360](https://github.com/hungngodev/desk-robot-remix/issues/360) | [DRX-2433] RFC: Incrementally separate PetController policy decisions from async IO | Brain, voice and lifecycle | Indexed |
| [#361](https://github.com/hungngodev/desk-robot-remix/issues/361) | [DRX-2434] Freeze visual episode provenance across deferred speech and bound recurring nuisance suppression | Brain, voice and lifecycle | Indexed |
| [#362](https://github.com/hungngodev/desk-robot-remix/issues/362) | [DRX-2435] Drain the latest fleet cooldown snapshot before PetController shutdown | Test quality and contracts | Indexed |
| [#363](https://github.com/hungngodev/desk-robot-remix/issues/363) | [DRX-2437] Decouple external speaker STOP from blocked native peer invalidation | Brain, voice and lifecycle | Indexed |
| [#364](https://github.com/hungngodev/desk-robot-remix/issues/364) | [DRX-2438] Bound barge-in send-lock retirement without blocking fresh audio admission | Brain, voice and lifecycle | Indexed |
| [#365](https://github.com/hungngodev/desk-robot-remix/issues/365) | [DRX-2439] Close suspend-aware visual receipt and queued deadline gaps across Xiaozhi and Mac | Brain, voice and lifecycle | Indexed |
| [#366](https://github.com/hungngodev/desk-robot-remix/issues/366) | [DRX-2440] Strengthen battery voice receipt mutation and interleaving coverage | Test quality and contracts | Indexed |
| [#367](https://github.com/hungngodev/desk-robot-remix/issues/367) | [DRX-2441] Exercise actual deferred battery dock dispatch and kill battery trigger mutants | Spatial, dock and motion | Indexed |
| [#368](https://github.com/hungngodev/desk-robot-remix/issues/368) | [DRX-2442] Define framed STOP/HALT receipt overflow semantics on head UART | Head firmware and transport | Indexed |
| [#369](https://github.com/hungngodev/desk-robot-remix/issues/369) | [DRX-2443] Haptic motion recovery is anchored to pre-I2C timestamps instead of verified edge completion | Body sensing and safety | Indexed |
| [#370](https://github.com/hungngodev/desk-robot-remix/issues/370) | [DRX-2445] Route archival SMARS README to the selected stepper CAD and BOM | CAD and builder documents | Indexed |
| [#371](https://github.com/hungngodev/desk-robot-remix/issues/371) | [DRX-2447] Make semantic withdrawal and topic replacement revoke obsolete turn work | Brain, voice and lifecycle | Indexed |
| [#372](https://github.com/hungngodev/desk-robot-remix/issues/372) | [DRX-2448] Finalize retiring native playback generations and reconcile model history after barge-in | Brain, voice and lifecycle | Indexed |
| [#373](https://github.com/hungngodev/desk-robot-remix/issues/373) | [DRX-2449] Reject nullable quiet authorization and fence queued native media across consent epochs | Brain, voice and lifecycle | Indexed |
| [#374](https://github.com/hungngodev/desk-robot-remix/issues/374) | [DRX-2450] Fence native microphone commit and TTS control continuations after preemption | Brain, voice and lifecycle | Indexed |
| [#375](https://github.com/hungngodev/desk-robot-remix/issues/375) | [DRX-2451] Native proactive speaker can preempt direct peer replies; shared initiative admission gap | Brain, voice and lifecycle | Closed on GitHub; Finding B01 |
| [#376](https://github.com/hungngodev/desk-robot-remix/issues/376) | [DRX-2454] Strengthen audio benchmark mutation oracles, receipt parity and cancellation timing | Test quality and contracts | Indexed |
| [#377](https://github.com/hungngodev/desk-robot-remix/issues/377) | [DRX-2455] Strengthen audio bench exception boundary with deterministic recovery and cancellation regressions | Brain, voice and lifecycle | Indexed |
| [#378](https://github.com/hungngodev/desk-robot-remix/issues/378) | [DRX-2460] Fence dock dwell continuity on failed reads, robot identity and clock faults | Spatial, dock and motion | Indexed |
| [#379](https://github.com/hungngodev/desk-robot-remix/issues/379) | [DRX-2461] Extend signed power/status/aux receipt turn-fence and combined-context validation | Brain, voice and lifecycle | Indexed |
| [#380](https://github.com/hungngodev/desk-robot-remix/issues/380) | [DRX-2462] Preserve explicit memory admission, coalesced receipt identity and shutdown ownership | Memory and privacy | Indexed |
| [#381](https://github.com/hungngodev/desk-robot-remix/issues/381) | [DRX-2463] Native Omni tool scheduler can retain cancelled queued leases and outlive retirement timeout | Brain, voice and lifecycle | Closed on GitHub; Partial/current check B04/B05 |
| [#382](https://github.com/hungngodev/desk-robot-remix/issues/382) | [DRX-2464] Define atomic transcript admission under native Omni queue pressure and explicit shutdown ownership | Brain, voice and lifecycle | Indexed |
| [#383](https://github.com/hungngodev/desk-robot-remix/issues/383) | [DRX-2466] Carry visual consent and question provenance through final legacy dialogue admission | Brain, voice and lifecycle | Closed on GitHub; Indexed |
| [#384](https://github.com/hungngodev/desk-robot-remix/issues/384) | [DRX-2468] Strengthen room bench callback authority and deadline mutation coverage | Test quality and contracts | Indexed |
| [#385](https://github.com/hungngodev/desk-robot-remix/issues/385) | [DRX-2469] Jaw force policy source assertions accept inactive firmware wiring | Test quality and contracts | Indexed |
| [#386](https://github.com/hungngodev/desk-robot-remix/issues/386) | [DRX-2474] Passive dock IR status omits transport age from freshness validation | Spatial, dock and motion | Indexed |
| [#387](https://github.com/hungngodev/desk-robot-remix/issues/387) | [DRX-2475] Bound shared direct and proactive VLM retirement capacity; isolate P1 admission from STOP ACK | Brain, voice and lifecycle | Indexed |
| [#388](https://github.com/hungngodev/desk-robot-remix/issues/388) | [DRX-2476] Context-aware proactive novelty: paraphrase suppression, fresh facts, and bounded utterance history | Brain, voice and lifecycle | Indexed |
| [#389](https://github.com/hungngodev/desk-robot-remix/issues/389) | [DRX-2477] Preserve sensor wake generation across in-flight JPEG commits and bind fault detail to its receipt | Brain, voice and lifecycle | Indexed |
| [#390](https://github.com/hungngodev/desk-robot-remix/issues/390) | [DRX-2478] Fence stale speech sampler cleanup across question pivots, consent changes and close | Brain, voice and lifecycle | Indexed |
| [#391](https://github.com/hungngodev/desk-robot-remix/issues/391) | [DRX-2479] Fence retired snapshot acquisition and final live JPEG delivery with original turn ownership | Brain, voice and lifecycle | Indexed |
| [#392](https://github.com/hungngodev/desk-robot-remix/issues/392) | [DRX-2480] Human barge-in can bypass urgent head flush on optional native adapter failure | Brain, voice and lifecycle | Indexed |
| [#393](https://github.com/hungngodev/desk-robot-remix/issues/393) | [DRX-2481] Exercise real Xiaozhi look cancellation, VAD reask and late VLM receipt across the signed ASGI boundary | Brain, voice and lifecycle | Indexed |
| [#394](https://github.com/hungngodev/desk-robot-remix/issues/394) | [DRX-2482] Strengthen brain context mutation oracles and proactive tool signature coverage | Test quality and contracts | Indexed |
| [#395](https://github.com/hungngodev/desk-robot-remix/issues/395) | [DRX-2483] Freeze brain context identifier test clock and strengthen validation mutation oracles | Test quality and contracts | Indexed |
| [#396](https://github.com/hungngodev/desk-robot-remix/issues/396) | [DRX-2486] Head build accepts dirty SDK and rewritten component lock; align CLI and CI receipts | Brain, voice and lifecycle | Indexed |
| [#397](https://github.com/hungngodev/desk-robot-remix/issues/397) | [DRX-2488] Make dock detector warmup readiness observable and cover exact IPC boundaries | Spatial, dock and motion | Indexed |
| [#398](https://github.com/hungngodev/desk-robot-remix/issues/398) | [DRX-2489] Preserve host high-water and delayed handling ASR provenance across out-of-order callbacks | Brain, voice and lifecycle | Indexed |
| [#399](https://github.com/hungngodev/desk-robot-remix/issues/399) | [DRX-2491] Align proactive frame wake watermark with quiet-epoch admission to avoid repeated false wakeups | Brain, voice and lifecycle | Indexed |
| [#400](https://github.com/hungngodev/desk-robot-remix/issues/400) | [DRX-2492] Source-only turn invalidation does not promptly cancel in-flight visual tool | Brain, voice and lifecycle | Indexed |
| [#401](https://github.com/hungngodev/desk-robot-remix/issues/401) | [DRX-2493] Retire completed native JPEG futures and room consent listeners after camera shutdown | Brain, voice and lifecycle | Indexed |
| [#402](https://github.com/hungngodev/desk-robot-remix/issues/402) | [DRX-2494] Bind room observations to their original acquisition consent epoch before callback handoff | Brain, voice and lifecycle | Indexed |
| [#403](https://github.com/hungngodev/desk-robot-remix/issues/403) | [DRX-2495] Prevent repeated voice cancellation from interrupting owned teardown during room and memory overlap | Memory and privacy | Indexed |
| [#404](https://github.com/hungngodev/desk-robot-remix/issues/404) | [DRX-2496] Close independent attention-guard mutation gaps in brain context refactor tests | Test quality and contracts | Indexed |
| [#405](https://github.com/hungngodev/desk-robot-remix/issues/405) | [DRX-2497] Exercise real core-memory edits across active dialogue and stale recall publication | Memory and privacy | Indexed |
| [#406](https://github.com/hungngodev/desk-robot-remix/issues/406) | [DRX-2498] Strengthen cliff test oracles at replacement expiry, half-range ordering and masked lane expiry | Test quality and contracts | Indexed |
| [#407](https://github.com/hungngodev/desk-robot-remix/issues/407) | [DRX-2500] Define dock camera CLI failure and publication receipt contract | Spatial, dock and motion | Indexed |
| [#408](https://github.com/hungngodev/desk-robot-remix/issues/408) | [DRX-2502] Align dock approach progress metric with chassis stop-origin assessment | Spatial, dock and motion | Indexed |
| [#409](https://github.com/hungngodev/desk-robot-remix/issues/409) | [DRX-2503] Qualify shared tool receipt authorization and adapter integration contract | Brain, voice and lifecycle | Indexed |
| [#410](https://github.com/hungngodev/desk-robot-remix/issues/410) | [DRX-2504] Preserve topical evidence and distinguish no-hit recall; benchmark hybrid memory ranking | Memory and privacy | Indexed |
| [#411](https://github.com/hungngodev/desk-robot-remix/issues/411) | [DRX-2505] Extract pure camera admission and event selection policies without changing ownership | Brain, voice and lifecycle | Indexed |
| [#412](https://github.com/hungngodev/desk-robot-remix/issues/412) | [DRX-2506] Exercise mixed trigger preemption and bound proactive STOP ownership | Brain, voice and lifecycle | Indexed |
| [#413](https://github.com/hungngodev/desk-robot-remix/issues/413) | [DRX-2507] Revalidate conversation ownership at final session exit and preserve interrupted cleanup | Brain, voice and lifecycle | Indexed |
| [#414](https://github.com/hungngodev/desk-robot-remix/issues/414) | [DRX-2509] Room station evidence and USB deadlines remain fresh across macOS suspend | Brain, voice and lifecycle | Indexed |
| [#415](https://github.com/hungngodev/desk-robot-remix/issues/415) | [DRX-2510] Strengthen retrieval test oracles and deterministic trigger interleavings | Test quality and contracts | Indexed |
| [#416](https://github.com/hungngodev/desk-robot-remix/issues/416) | [DRX-2511] Calibration threshold tests do not distinguish a fitted result from constant defaults | Spatial, dock and motion | Indexed |
| [#417](https://github.com/hungngodev/desk-robot-remix/issues/417) | [DRX-2514] Handling calibration CLI lacks end-to-end output and exit contract coverage | Spatial, dock and motion | Indexed |
| [#419](https://github.com/hungngodev/desk-robot-remix/issues/419) | [DRX-2516] Enforce positive dock receipt work budget after awaited camera identity check | Spatial, dock and motion | Indexed |
| [#420](https://github.com/hungngodev/desk-robot-remix/issues/420) | [DRX-2517] Qualify shared logical intent ownership across Ollama and native duplex planners | Brain, voice and lifecycle | Indexed |
| [#421](https://github.com/hungngodev/desk-robot-remix/issues/421) | [DRX-2518] Scope proactive spoken claims to actual sensor receipts and gate native audio | Brain, voice and lifecycle | Closed on GitHub; Finding B03 |
| [#422](https://github.com/hungngodev/desk-robot-remix/issues/422) | [DRX-2524] Prove camera consent grant forwarding and late-stage action fences with mutation-sensitive tests | Test quality and contracts | Indexed |
| [#423](https://github.com/hungngodev/desk-robot-remix/issues/423) | [DRX-2525] Camera/audio window tests mask independent codec counter mutations and rely on wall-clock scheduling | Test quality and contracts | Indexed |
| [#424](https://github.com/hungngodev/desk-robot-remix/issues/424) | [DRX-2528] Bind jaw FSR candidate geometry to the sampled robot before manual capture | Brain, voice and lifecycle | Indexed |
| [#425](https://github.com/hungngodev/desk-robot-remix/issues/425) | [DRX-2526] Yaw capture tests miss three timestamp and low-g provenance mutations | Spatial, dock and motion | Indexed |
| [#426](https://github.com/hungngodev/desk-robot-remix/issues/426) | [DRX-2530] Hold docking decisions when plausible planar tag poses disagree at approach boundaries | Spatial, dock and motion | Indexed |
| [#427](https://github.com/hungngodev/desk-robot-remix/issues/427) | [DRX-2531] RFC: separate anonymous room arrivals from active voice and tool ownership | Brain, voice and lifecycle | Indexed |
| [#428](https://github.com/hungngodev/desk-robot-remix/issues/428) | [DRX-2532] Scope native Opus encoder state to decoder reset and test pacing discontinuities | Head firmware and transport | Indexed |
| [#429](https://github.com/hungngodev/desk-robot-remix/issues/429) | [DRX-2533] Own and bound in-flight group memory reads across cancellation and shutdown | Memory and privacy | Closed on GitHub; Indexed |
| [#430](https://github.com/hungngodev/desk-robot-remix/issues/430) | [DRX-2534] Extract pure conversation prompt and receipt helpers without moving async ownership | Brain, voice and lifecycle | Indexed |
| [#433](https://github.com/hungngodev/desk-robot-remix/issues/433) | [DRX-3019] Charge IMU receipt latency once and admit touch edges before optional persistence | Body sensing and safety | Indexed |
| [#434](https://github.com/hungngodev/desk-robot-remix/issues/434) | [DRX-3020] Preserve suspend-inclusive acquisition and human-turn fences for delayed touch bids | Brain, voice and lifecycle | Indexed |
| [#435](https://github.com/hungngodev/desk-robot-remix/issues/435) | [DRX-3022] Neutralize all eight stepper phase GPIOs in the isolated servo centering fixture | Body sensing and safety | Indexed |
| [#436](https://github.com/hungngodev/desk-robot-remix/issues/436) | [DRX-3024] Propagate CAP1188 and PulsePad mux integrity faults to the existing cliff safety latch | Body sensing and safety | Closed on GitHub; Indexed |
| [#437](https://github.com/hungngodev/desk-robot-remix/issues/437) | [DRX-3025] Model TCA9548A last-byte semantics and uncertain STOP completion in shared Wire fake | Body sensing and safety | Indexed |
| [#438](https://github.com/hungngodev/desk-robot-remix/issues/438) | [P2] Keep optional OLED unpublished until LVGL registration is ready | Head firmware and transport | Indexed |
| [#439](https://github.com/hungngodev/desk-robot-remix/issues/439) | [DRX-3029] Reject coerced camera geometry scalars in copied calibration examples | Spatial, dock and motion | Indexed |
| [#440](https://github.com/hungngodev/desk-robot-remix/issues/440) | [DRX-3036] Preserve scheduled bid clock/turn provenance and actively expire group awaits after Mac wake | Brain, voice and lifecycle | Indexed |
| [#441](https://github.com/hungngodev/desk-robot-remix/issues/441) | [DRX-3037] Guard servo pulse configuration and distinguish LEDC output failure from applied-state receipts | Body sensing and safety | Closed on GitHub; Indexed |
| [#442](https://github.com/hungngodev/desk-robot-remix/issues/442) | [DRX-3039] Require cumulative VL53L0X startup transport integrity before boot-health admission | Body sensing and safety | Indexed |
| [#443](https://github.com/hungngodev/desk-robot-remix/issues/443) | [DRX-3040] Cover VL53L0X result-stage timeout separately from readiness and pin Wire fake HAL semantics | Body sensing and safety | Indexed |
| [#444](https://github.com/hungngodev/desk-robot-remix/issues/444) | [DRX-3041] Pin simulation calibration and reconcile synthetic servo endpoint semantics | Body sensing and safety | Indexed |
| [#445](https://github.com/hungngodev/desk-robot-remix/issues/445) | [DRX-3042] Align generic fleet personality profiles with full hardware configuration and guard template parity | Test quality and contracts | Indexed |
| [#446](https://github.com/hungngodev/desk-robot-remix/issues/446) | [DRX-3043] Expose independent peer memory fanout consent in the hardware fleet template | Spatial, dock and motion | Indexed |
| [#447](https://github.com/hungngodev/desk-robot-remix/issues/447) | [DRX-3044] Isolate simulated fleet SQLite memory from physical pet memory and repair demo fixture isolation | Body sensing and safety | Indexed |
| [#449](https://github.com/hungngodev/desk-robot-remix/issues/449) | [DRX-3049] Recover HandlingGate after a suspend-spanning uint32 IMU rollover outside the narrow wrap window | Body sensing and safety | Indexed |
| [#450](https://github.com/hungngodev/desk-robot-remix/issues/450) | [DRX-3050] Split touch burst context across Mac suspend and retain original clock pairs through bounce storms | Brain, voice and lifecycle | Indexed |
| [#452](https://github.com/hungngodev/desk-robot-remix/issues/452) | [DRX-3052] Make ToF configured wait-budget assertions nonwrapping and reject zero call counts | Body sensing and safety | Indexed |
| [#453](https://github.com/hungngodev/desk-robot-remix/issues/453) | [DRX-3053] Enforce exact C++11/C++17 ToF host parity and cover retained five-lane configuration | Body sensing and safety | Indexed |
| [#454](https://github.com/hungngodev/desk-robot-remix/issues/454) | [DRX-3054] Validate AS5600 raw register integrity before renewing angle acquisition provenance | Body sensing and safety | Closed on GitHub; Finding A14 |
| [#455](https://github.com/hungngodev/desk-robot-remix/issues/455) | [DRX-3055] Preserve accepted MAX17048 payload on rejected register pairs and enforce accessory host parity | Body sensing and safety | Indexed |
| [#456](https://github.com/hungngodev/desk-robot-remix/issues/456) | [DRX-3056] Preserve private pet memory continuity across starter and fleet hardware templates | Memory and privacy | Indexed |
| [#457](https://github.com/hungngodev/desk-robot-remix/issues/457) | [DRX-3057] Make simulation demo exit nonzero on failed or cancelled pickup | Body sensing and safety | Indexed |
| [#458](https://github.com/hungngodev/desk-robot-remix/issues/458) | [DRX-3058] Validate selected Xiaozhi provider mappings before publishing the local voice configuration | Spatial, dock and motion | Indexed |
| [#459](https://github.com/hungngodev/desk-robot-remix/issues/459) | [DRX-3059] Constrain isolated Hatchling build dependencies independently of the runtime lock | CI and reproducibility | Closed on GitHub; Finding Q05 |
| [#461](https://github.com/hungngodev/desk-robot-remix/issues/461) | [DRX-3065] Fence pending proactive utterance memory publication across wake, barge-in and consent revision | Memory and privacy | Closed on GitHub; Partial/current check B04/B05 |
| [#462](https://github.com/hungngodev/desk-robot-remix/issues/462) | [DRX-3067] Retry initial PN532 probe after transient NACK without requiring consent toggle | Body sensing and safety | Closed on GitHub; Indexed |
| [#463](https://github.com/hungngodev/desk-robot-remix/issues/463) | [DRX-3068] Exercise INA226 math-overflow rejection through the shared Wire host fake | Body sensing and safety | Closed on GitHub; Indexed |
| [#464](https://github.com/hungngodev/desk-robot-remix/issues/464) | [DRX-3069] Separate accessory mux discovery from completed startup before polling | Body sensing and safety | Closed on GitHub; Indexed |
| [#465](https://github.com/hungngodev/desk-robot-remix/issues/465) | [DRX-3070] Exercise fitted BMP280 startup and sampling through the shared Wire host fake | Body sensing and safety | Closed on GitHub; Indexed |
| [#466](https://github.com/hungngodev/desk-robot-remix/issues/466) | [DRX-3073] Reject invalid or impossible BOOT privacy trial timing before operator instructions and report preflight | Brain, voice and lifecycle | Indexed |
| [#467](https://github.com/hungngodev/desk-robot-remix/issues/467) | [DRX-3072] Distinguish camera benchmark deadline expiry from nested stream and scoring timeouts | Head firmware and transport | Indexed |
| [#468](https://github.com/hungngodev/desk-robot-remix/issues/468) | [DRX-3074] Separate room station USB continuity from strict nominal frame rate diagnostics | Brain, voice and lifecycle | Indexed |
| [#469](https://github.com/hungngodev/desk-robot-remix/issues/469) | [DRX-3077] Preserve elapsed idle-decay intervals across irregular proactive arbitration polls | Brain, voice and lifecycle | Indexed |
| [#470](https://github.com/hungngodev/desk-robot-remix/issues/470) | [DRX-3079] Fence first post-qualification IMU conversion against samples received while disabled | Body sensing and safety | Indexed |
| [#471](https://github.com/hungngodev/desk-robot-remix/issues/471) | [DRX-3082] Establish APDS9960 saturation observability before publishing proximity evidence | Body sensing and safety | Indexed |
| [#472](https://github.com/hungngodev/desk-robot-remix/issues/472) | [DRX-3084] Distinguish BMP280 diagnostic pressure plausibility from datasheet-range ambient evidence | Body sensing and safety | Closed on GitHub; Indexed |
| [#474](https://github.com/hungngodev/desk-robot-remix/issues/474) | Use the active head profile’s GPIO map for bridge UART initialization | Head firmware and transport | Closed on GitHub; Saved work, section 13 |
| [#475](https://github.com/hungngodev/desk-robot-remix/issues/475) | Validate print derivatives for the gripper rack and servo case | CAD and builder documents | Closed on GitHub; Indexed |
| [#476](https://github.com/hungngodev/desk-robot-remix/issues/476) | Separate CJVL53L0XV2 seller voltage claims from the 3.3 V wiring rule | Purchasing and hardware roles | Closed on GitHub; Indexed |
| [#477](https://github.com/hungngodev/desk-robot-remix/issues/477) | Distinguish pilot quantities from purchasable pack totals | Purchasing and hardware roles | Closed on GitHub; Saved work, section 13 |
| [#478](https://github.com/hungngodev/desk-robot-remix/issues/478) | Track which ToF pilot boards count toward the eight installed lanes | Purchasing and hardware roles | Closed on GitHub; Saved work, section 13 |
| [#479](https://github.com/hungngodev/desk-robot-remix/issues/479) | Add CJVL53L0XV2 mount datums to the first-unit fit record | CAD and builder documents | Closed on GitHub; Saved work, section 13 |
| [#480](https://github.com/hungngodev/desk-robot-remix/issues/480) | Give the selected head amp carrier its own fit record | Purchasing and hardware roles | Closed on GitHub; Saved work, section 13 |
| [#481](https://github.com/hungngodev/desk-robot-remix/issues/481) | Lead the charging guide with the current BQ24075 architecture | Purchasing and hardware roles | Closed on GitHub; Saved work, section 13 |
| [#482](https://github.com/hungngodev/desk-robot-remix/issues/482) | Reject ambiguous JSON in the MG90S assembly sweep screen | CAD and builder documents | Closed on GitHub; Saved work, section 13 |
| [#483](https://github.com/hungngodev/desk-robot-remix/issues/483) | Make the selected XIAO the room-station builder route | Purchasing and hardware roles | Closed on GitHub; Saved work, section 13 |
| [#484](https://github.com/hungngodev/desk-robot-remix/issues/484) | Compile and dependency-check both selected XIAO room targets in CI | CI and reproducibility | Closed on GitHub; Saved work, section 13 |
| [#485](https://github.com/hungngodev/desk-robot-remix/issues/485) | Fix XIAO room profiles that resolve to an unknown PlatformIO board | CI and reproducibility | Closed on GitHub; Saved work, section 13 |
| [#487](https://github.com/hungngodev/desk-robot-remix/issues/487) | Select or design the exact 5 mΩ Kelvin INA226 pack-current carrier | Purchasing and hardware roles | Indexed |
| [#489](https://github.com/hungngodev/desk-robot-remix/issues/489) | Change the room-station default after the selected XIAO bench target builds | Purchasing and hardware roles | Closed on GitHub; Saved work, section 13 |
| [#490](https://github.com/hungngodev/desk-robot-remix/issues/490) | Finish the selected non-magnetic dock contact mount and cold-contact interlock design | Spatial, dock and motion | Indexed |
| [#491](https://github.com/hungngodev/desk-robot-remix/issues/491) | Finish the fitted head enclosure for the selected rectangular speaker | CAD and builder documents | Indexed |
| [#492](https://github.com/hungngodev/desk-robot-remix/issues/492) | Track the required XIAO station power assembly as an unpriced purchase dependency | Purchasing and hardware roles | Indexed |
| [#493](https://github.com/hungngodev/desk-robot-remix/issues/493) | Define a guarded stepper build path for signed INA226 pack-current evidence | Body sensing and safety | Closed on GitHub; Finding A12 |
| [#494](https://github.com/hungngodev/desk-robot-remix/issues/494) | Round the listed order estimate to purchasable pack sizes | Purchasing and hardware roles | Closed on GitHub; Finding A03 |
| [#495](https://github.com/hungngodev/desk-robot-remix/issues/495) | Use the canonical first-unit cap in the shopping agent checklist | Purchasing and hardware roles | Finding P01 |
| [#496](https://github.com/hungngodev/desk-robot-remix/issues/496) | Derive the first-unit reuse checklist from current stock and part choices | Purchasing and hardware roles | Finding P01 |
| [#497](https://github.com/hungngodev/desk-robot-remix/issues/497) | Make the selected XIAO purchase row point to XIAO implementation evidence | Purchasing and hardware roles | Indexed |
| [#498](https://github.com/hungngodev/desk-robot-remix/issues/498) | Keep the lab-only body PIR out of unconditional purchase requirements | Purchasing and hardware roles | Indexed |
| [#499](https://github.com/hungngodev/desk-robot-remix/issues/499) | Qualify the selected MAX98357A carrier by its actual SD_MODE and gain straps | Purchasing and hardware roles | Indexed |
| [#500](https://github.com/hungngodev/desk-robot-remix/issues/500) | Bind the protected MAX98357A supply branch to the purchase ledger | Purchasing and hardware roles | Indexed |
| [#501](https://github.com/hungngodev/desk-robot-remix/issues/501) | Make fit-kit export and Fusion preflight runnable in a clean checkout | CAD and builder documents | Closed on GitHub; Saved work, section 13 |
| [#502](https://github.com/hungngodev/desk-robot-remix/issues/502) | Align the builder shopping checklist with the selected short-tail FSR402 | Purchasing and hardware roles | Saved work, section 13 |
| [#503](https://github.com/hungngodev/desk-robot-remix/issues/503) | Track both force-sensor divider assemblies in the parts list | Purchasing and hardware roles | Indexed |
| [#504](https://github.com/hungngodev/desk-robot-remix/issues/504) | Model bundled AS5600 magnets before requiring separate replacements | Purchasing and hardware roles | Indexed |
| [#505](https://github.com/hungngodev/desk-robot-remix/issues/505) | Align the optional Sense RGB add-on with first-unit purchase and release gates | Purchasing and hardware roles | Indexed |
| [#506](https://github.com/hungngodev/desk-robot-remix/issues/506) | Offer the selected SparkFun mux in the first-unit bench pilot worksheet | Purchasing and hardware roles | Closed on GitHub; Indexed |
| [#507](https://github.com/hungngodev/desk-robot-remix/issues/507) | Verify ES-13522 connector pitch before claiming direct Qwiic compatibility | Purchasing and hardware roles | Indexed |
| [#508](https://github.com/hungngodev/desk-robot-remix/issues/508) | Track per-profile actuator reset-bias parts in the first-unit harness BOM | Purchasing and hardware roles | Indexed |
| [#509](https://github.com/hungngodev/desk-robot-remix/issues/509) | Track the separately required dock power cord and P1J mating harness in checkout | Purchasing and hardware roles | Indexed |
| [#510](https://github.com/hungngodev/desk-robot-remix/issues/510) | Align the first-unit dock beacon checklist with the selected Nano SKU and upload path | Purchasing and hardware roles | Indexed |
| [#511](https://github.com/hungngodev/desk-robot-remix/issues/511) | Mark the jaw FSR and ToF aperture prints as temporary fit references in the CAD manifest | CAD and builder documents | Closed on GitHub; Indexed |
| [#512](https://github.com/hungngodev/desk-robot-remix/issues/512) | Record the actual XIAO Sense camera module instead of assuming OV5640 autofocus | Head firmware and transport | Indexed |
| [#513](https://github.com/hungngodev/desk-robot-remix/issues/513) | Stop treating a 500 mA regulator nameplate as XIAO station rail qualification | Purchasing and hardware roles | Indexed |
| [#514](https://github.com/hungngodev/desk-robot-remix/issues/514) | Preserve A5 trial history when the same robot is rebuilt or retested | Test quality and contracts | Closed on GitHub; Finding A08 |
| [#515](https://github.com/hungngodev/desk-robot-remix/issues/515) | Bind measured first-unit procedure receipts to the fitted unit and build | Brain, voice and lifecycle | Closed on GitHub; Finding A09 |
| [#516](https://github.com/hungngodev/desk-robot-remix/issues/516) | Do not report the WROOM disarmed when USB status lacks a valid armed flag | Body sensing and safety | Closed on GitHub; Finding A04 |
| [#519](https://github.com/hungngodev/desk-robot-remix/issues/519) | Document the selected Grove PN532 as a four-wire, I2C-converted assembly | Purchasing and hardware roles | Indexed |
| [#520](https://github.com/hungngodev/desk-robot-remix/issues/520) | Record the actual MPU6050 bus address separately from WHO_AM_I at GY-521 intake | Purchasing and hardware roles | Indexed |
| [#521](https://github.com/hungngodev/desk-robot-remix/issues/521) | Define the GPIO34 touch-stop state when its head lead or supply is lost | Body sensing and safety | Finding A10 |
| [#522](https://github.com/hungngodev/desk-robot-remix/issues/522) | Qualify ADS1115 divider rail faults separately from ADC full-scale clipping | Body sensing and safety | Finding A11 |
| [#523](https://github.com/hungngodev/desk-robot-remix/issues/523) | Include MAX30102 FIFO dwell in the optical paw sample age | Brain, voice and lifecycle | Indexed |
| [#524](https://github.com/hungngodev/desk-robot-remix/issues/524) | Qualify 3.3 V PWM at the actual MG90S lift and jaw inputs | Brain, voice and lifecycle | Indexed |
| [#525](https://github.com/hungngodev/desk-robot-remix/issues/525) | Require an end-to-end loaded VIN bound in the 1S power preflight | Brain, voice and lifecycle | Indexed |
| [#526](https://github.com/hungngodev/desk-robot-remix/issues/526) | Align the commissioning wiring guide with the WROOM battery stop and recovery floors | Body sensing and safety | Indexed |
| [#527](https://github.com/hungngodev/desk-robot-remix/issues/527) | Qualify MAX17048 SoC across the chosen pack's temperature and load range | Body sensing and safety | Indexed |
| [#528](https://github.com/hungngodev/desk-robot-remix/issues/528) | Bind XIAO isolation trial limits to the reviewed board and harness | Brain, voice and lifecycle | Indexed |
| [#529](https://github.com/hungngodev/desk-robot-remix/issues/529) | Define the fitted SCD40 air path and thermal clearance in the shared station enclosure | Brain, voice and lifecycle | Indexed |
| [#530](https://github.com/hungngodev/desk-robot-remix/issues/530) | Specify and verify SCD40 self-calibration for a continuously occupied room | CI and reproducibility | Indexed |
| [#531](https://github.com/hungngodev/desk-robot-remix/issues/531) | Verify the fitted LD2410C Bluetooth interface is disabled for USB-only station use | Brain, voice and lifecycle | Indexed |
| [#532](https://github.com/hungngodev/desk-robot-remix/issues/532) | Verify the selected BME688 variant independently of the station I²C address | Brain, voice and lifecycle | Indexed |
| [#533](https://github.com/hungngodev/desk-robot-remix/issues/533) | Pass measured battery lead relief into the integrated fit screen | Brain, voice and lifecycle | Indexed |
| [#554](https://github.com/hungngodev/desk-robot-remix/issues/554) | Separate the battery body from the tray envelope on the A4 fit sheet | Brain, voice and lifecycle | Indexed |
| [#555](https://github.com/hungngodev/desk-robot-remix/issues/555) | Reject conflicting I²C pull-up rail evidence before reporting a paper pass | Brain, voice and lifecycle | Indexed |
| [#556](https://github.com/hungngodev/desk-robot-remix/issues/556) | Qualify the dock IR LED driver independently of firmware carrier duty | Brain, voice and lifecycle | Indexed |
| [#557](https://github.com/hungngodev/desk-robot-remix/issues/557) | Apply LCSC order minimums to the first dock’s IR component totals | Body sensing and safety | Indexed |
| [#558](https://github.com/hungngodev/desk-robot-remix/issues/558) | Verify locked registry owners in the resolved room-station library inventory | Brain, voice and lifecycle | Indexed |
| [#563](https://github.com/hungngodev/desk-robot-remix/issues/563) | Qualify shared-station signal levels when one power rail is off | Brain, voice and lifecycle | Indexed |
| [#565](https://github.com/hungngodev/desk-robot-remix/issues/565) | [DRX-3093] Require explicit JTAG/reset isolation acceptance for GPIO13/14 stepper phases | CI and reproducibility | Indexed |
| [#566](https://github.com/hungngodev/desk-robot-remix/issues/566) | [DRX-3090] Distinguish unconfirmed physical-action outcomes from ordinary tool transport errors | Brain, voice and lifecycle | Indexed |
| [#567](https://github.com/hungngodev/desk-robot-remix/issues/567) | [DRX-3096] Propagate final tracked-worktree inventory errors in all host verification lanes | Brain, voice and lifecycle | Indexed |
| [#568](https://github.com/hungngodev/desk-robot-remix/issues/568) | [DRX-3104] Retire passive dock observation when its requesting client disconnects | Brain, voice and lifecycle | Indexed |
| [#569](https://github.com/hungngodev/desk-robot-remix/issues/569) | [DRX-3107] Require exact VL53L0X new-sample-ready status and correct the shared Wire fake | Body sensing and safety | Indexed |
| [#570](https://github.com/hungngodev/desk-robot-remix/issues/570) | [DRX-3110] Distinguish local dev tests from fixture-complete CI and document command roots | CI and reproducibility | Indexed |
| [#571](https://github.com/hungngodev/desk-robot-remix/issues/571) | [DRX-3111] Distinguish README baseline host tests from fixture-complete CI evidence | CI and reproducibility | Indexed |
| [#573](https://github.com/hungngodev/desk-robot-remix/issues/573) | [DRX-3112] Replace merged PR #17 live CI links in the README verification route | CI and reproducibility | Indexed |
| [#574](https://github.com/hungngodev/desk-robot-remix/issues/574) | [DRX-3116] Measure ingress phase latency and characterize successful ASGI request replay | Brain, voice and lifecycle | Indexed |
| [#575](https://github.com/hungngodev/desk-robot-remix/issues/575) | [DRX-3119] Recheck peer P2 reservations at Mac passive decoder admission after lease grant | Brain, voice and lifecycle | Fix in PR #688; CI/merge pending |
| [#576](https://github.com/hungngodev/desk-robot-remix/issues/576) | [DRX-3125] Align copied pickup calibration guide with required robot identity and hold interval | Spatial, dock and motion | Indexed |
| [#578](https://github.com/hungngodev/desk-robot-remix/issues/578) | [DRX-3126] Diagnose invalid simulation calibration before pickup and normalize file-read failures | Body sensing and safety | Indexed |
| [#580](https://github.com/hungngodev/desk-robot-remix/issues/580) | [DRX-3129] Propagate optional CAP1188 and PulsePad startup mux faults before later bus clients | Body sensing and safety | Indexed |
| [#581](https://github.com/hungngodev/desk-robot-remix/issues/581) | [DRX-3131] Apply live context eligibility before bounded cue ranking | Brain, voice and lifecycle | Indexed |
| [#583](https://github.com/hungngodev/desk-robot-remix/issues/583) | [DRX-3139] Clarify fleet device ID whitespace rejection and test copied TOML input | Test quality and contracts | Indexed |
| [#584](https://github.com/hungngodev/desk-robot-remix/issues/584) | [DRX-3140] Keep private head build commands bound to the same fleet configuration as the Mac | Brain, voice and lifecycle | Indexed |
| [#585](https://github.com/hungngodev/desk-robot-remix/issues/585) | [DRX-3142] B02 HTTP arbitration regression crosses event-loop owners and skips hardware startup | Brain, voice and lifecycle | Indexed |
| [#586](https://github.com/hungngodev/desk-robot-remix/issues/586) | [DRX-3143] Normalize malformed MG90S keepout containers to documented HOLD exit | Brain, voice and lifecycle | Indexed |
| [#587](https://github.com/hungngodev/desk-robot-remix/issues/587) | [DRX-3145] Enroll spatial recall in runtime-owned memory read lifecycle | Memory and privacy | Indexed |
| [#588](https://github.com/hungngodev/desk-robot-remix/issues/588) | [DRX-3147] Preserve neutral bid outcome reasons and expose STOP trace recorder degradation | Purchasing and hardware roles | Indexed |
| [#589](https://github.com/hungngodev/desk-robot-remix/issues/589) | [DRX-3149] Verify MCP23017 input polarity before trusting dock and optional GPIO evidence | Body sensing and safety | Indexed |
| [#590](https://github.com/hungngodev/desk-robot-remix/issues/590) | [DRX-3152] Correct stale Feather soil pin instructions in the hardware fleet template after XIAO migration | Brain, voice and lifecycle | Indexed |
| [#591](https://github.com/hungngodev/desk-robot-remix/issues/591) | [DRX-3153] Correct stale Feather soil pin instructions in the selected XIAO hardware fleet template | Brain, voice and lifecycle | Indexed |
| [#592](https://github.com/hungngodev/desk-robot-remix/issues/592) | [DRX-3154] Decouple standalone simulation demo from private hardware credential loading | Body sensing and safety | Indexed |
| [#593](https://github.com/hungngodev/desk-robot-remix/issues/593) | [DRX-3156] Settle proactive feedback once per complete ASR item, not per storage chunk | Brain, voice and lifecycle | Indexed |
| [#594](https://github.com/hungngodev/desk-robot-remix/issues/594) | [DRX-3158] Reject expired handling evidence when preserving fresh ASR across wake | Brain, voice and lifecycle | Indexed |
| [#595](https://github.com/hungngodev/desk-robot-remix/issues/595) | [DRX-3162] Keep proactive playback confirmation deadlines immutable across replay and reconnect | Brain, voice and lifecycle | Indexed |
| [#596](https://github.com/hungngodev/desk-robot-remix/issues/596) | [DRX-3164] Pin both conservative attitude norm rounding boundaries in guarded ARM and recovery tests | Test quality and contracts | Indexed |
| [#597](https://github.com/hungngodev/desk-robot-remix/issues/597) | [DRX-3167] Reject silently ignored doctor robot selectors and clarify local versus live diagnostics | Brain, voice and lifecycle | Indexed |
| [#598](https://github.com/hungngodev/desk-robot-remix/issues/598) | [DRX-3165] Require accepted MAX17048 acquisition identity before publishing fuel telemetry | Body sensing and safety | Indexed |
| [#599](https://github.com/hungngodev/desk-robot-remix/issues/599) | [DRX-3169] Preserve valid proactive cooldown snapshots across short writes, corrupt timestamps and clock changes | Brain, voice and lifecycle | Indexed |
| [#600](https://github.com/hungngodev/desk-robot-remix/issues/600) | [DRX-3170] Align proactive restart snapshot age cutoff with multi-hour idle decay | Brain, voice and lifecycle | Indexed |
| [#601](https://github.com/hungngodev/desk-robot-remix/issues/601) | Separate clean speech headroom from the MAX98357A distortion-limit power figure | Brain, voice and lifecycle | Indexed |
| [#602](https://github.com/hungngodev/desk-robot-remix/issues/602) | [DRX-3172] Bound retired group memory reads before new dialogue admission | Memory and privacy | Indexed |
| [#603](https://github.com/hungngodev/desk-robot-remix/issues/603) | [DRX-3174] Preserve split current-turn ASR intent and requested receipt omissions under cue saturation | Brain, voice and lifecycle | Indexed |
| [#604](https://github.com/hungngodev/desk-robot-remix/issues/604) | [DRX-3175] Carry fuel claim expiry through Mac HTTP bridge to actual decoder send | Brain, voice and lifecycle | Indexed |
| [#605](https://github.com/hungngodev/desk-robot-remix/issues/605) | [DRX-3177] Register six omitted body host scenarios and verify CTest dispatcher coverage | Test quality and contracts | Indexed |
| [#606](https://github.com/hungngodev/desk-robot-remix/issues/606) | [DRX-3179] Enforce optical consent at BodyControl ingestion and telemetry boundaries | Brain, voice and lifecycle | Indexed |
| [#607](https://github.com/hungngodev/desk-robot-remix/issues/607) | [DRX-3180] Validate single-robot simulation demo eligibility before runtime startup | Body sensing and safety | Indexed |
| [#608](https://github.com/hungngodev/desk-robot-remix/issues/608) | [DRX-3185] Remove contradictory upright floor-loss test vector and verify qualification caller coverage | Test quality and contracts | Indexed |
| [#609](https://github.com/hungngodev/desk-robot-remix/issues/609) | [DRX-3186] Fence stale passive dock pose publication and carry explicit observation freshness | CI and reproducibility | Indexed |
| [#610](https://github.com/hungngodev/desk-robot-remix/issues/610) | [DRX-3190] Bound native model response stalls independently of WebSocket liveness | Brain, voice and lifecycle | Indexed |
| [#611](https://github.com/hungngodev/desk-robot-remix/issues/611) | [DRX-3192] Exercise real paired DC duty ramps in output-path regression and verify coast on reversal | CI and reproducibility | Indexed |
| [#612](https://github.com/hungngodev/desk-robot-remix/issues/612) | [DRX-3193] Account for intersample gyro integration uncertainty before qualifying yaw pose | Spatial, dock and motion | Indexed |
| [#613](https://github.com/hungngodev/desk-robot-remix/issues/613) | [DRX-3196] Keep builder guide uv sync commands locked to the CI Python contract | CI and reproducibility | Indexed |
| [#614](https://github.com/hungngodev/desk-robot-remix/issues/614) | [DRX-3199] Distinguish selected single-lane mux quotes from historical evaluation accounting after #543 | Purchasing and hardware roles | Indexed |
| [#615](https://github.com/hungngodev/desk-robot-remix/issues/615) | [DRX-3200] Reconcile partial autonomous peer exchanges with rolling dialogue admission and speech evidence | CI and reproducibility | Indexed |
| [#616](https://github.com/hungngodev/desk-robot-remix/issues/616) | [DRX-3202] Require directional coherence in the stationary IMU handling reference window | Body sensing and safety | Indexed |
| [#617](https://github.com/hungngodev/desk-robot-remix/issues/617) | [DRX-3198] Independently exercise all negative proactive no-response qualification guards | CI and reproducibility | Indexed |
| [#618](https://github.com/hungngodev/desk-robot-remix/issues/618) | [DRX-3206] Qualify heartbeat GPIO commit timing and stale-edge suppression on CPU resume | Body sensing and safety | Indexed |
| [#619](https://github.com/hungngodev/desk-robot-remix/issues/619) | [DRX-3208] Separate audio benchmark startup rejection from measured integrity failure | Brain, voice and lifecycle | Indexed |
| [#620](https://github.com/hungngodev/desk-robot-remix/issues/620) | [DRX-3210] Repair stale live camera bench command and validate sampling periods before preflight | Brain, voice and lifecycle | Indexed |
| [#621](https://github.com/hungngodev/desk-robot-remix/issues/621) | [DRX-3213] Preserve current human ASR intent after overlap deadline without issuing a second STOP | Brain, voice and lifecycle | Indexed |
| [#622](https://github.com/hungngodev/desk-robot-remix/issues/622) | Distinguish the selected SHT41 ambient feature from unqualified breath interaction | Brain, voice and lifecycle | Indexed |
| [#623](https://github.com/hungngodev/desk-robot-remix/issues/623) | [DRX-3216] Scope voice replay cursors and pending interruption receipts to the bridge session | Brain, voice and lifecycle | Indexed |
| [#624](https://github.com/hungngodev/desk-robot-remix/issues/624) | [DRX-3215] Retire same-epoch audio admission after terminal playback without losing drain cancellation | Brain, voice and lifecycle | Indexed |
| [#625](https://github.com/hungngodev/desk-robot-remix/issues/625) | [DRX-3218] Replay seeded proactive bid, fuel expiry and native peer admission interleavings | Brain, voice and lifecycle | Indexed |
| [#626](https://github.com/hungngodev/desk-robot-remix/issues/626) | [DRX-3219] Prevent due servo step from being committed by STOP or HALT dispatch | Body sensing and safety | Indexed |
| [#627](https://github.com/hungngodev/desk-robot-remix/issues/627) | [DRX-3220] Distinguish AT42QT1010 timeout recalibration from verified physical touch release | Spatial, dock and motion | Indexed |
| [#628](https://github.com/hungngodev/desk-robot-remix/issues/628) | [DRX-3224] Separate active BOOT counter bench from pending-connection privacy trials in live docs and CI | CI and reproducibility | Indexed |
| [#629](https://github.com/hungngodev/desk-robot-remix/issues/629) | [DRX-3222] Align combined camera/audio benchmark activity claims with measured counter coverage | Brain, voice and lifecycle | Indexed |
| [#630](https://github.com/hungngodev/desk-robot-remix/issues/630) | [DRX-3225] Mutation-test persisted proactive idle-age bounds and independent fleet restart decay | Test quality and contracts | Indexed |
| [#631](https://github.com/hungngodev/desk-robot-remix/issues/631) | [DRX-3227] Compile actual UART board selector in head pin mapping regression | Spatial, dock and motion | Indexed |
| [#632](https://github.com/hungngodev/desk-robot-remix/issues/632) | [DRX-3232] Serialize retired provider advance and async generator close after bounded conversation cancellation | Brain, voice and lifecycle | Indexed |
| [#633](https://github.com/hungngodev/desk-robot-remix/issues/633) | [DRX-3235] Bound within-pair curvature uncertainty before qualifying wheel XY odometry | Brain, voice and lifecycle | Indexed |
| [#634](https://github.com/hungngodev/desk-robot-remix/issues/634) | [DRX-3233] Bound AS5600 acquisition timing uncertainty before accepting signed wheel deltas | Body sensing and safety | Indexed |
| [#635](https://github.com/hungngodev/desk-robot-remix/issues/635) | [DRX-3234] Carry paired wheel interval timing uncertainty into pose qualification | Spatial, dock and motion | Indexed |
| [#636](https://github.com/hungngodev/desk-robot-remix/issues/636) | [DRX-3237] Align the selected XIAO room USB capture guide and CLI help with CI coverage | CI and reproducibility | Indexed |
| [#637](https://github.com/hungngodev/desk-robot-remix/issues/637) | [DRX-3238] Make head build wrapper help read-only and available before SDK preflight | Brain, voice and lifecycle | Indexed |
| [#638](https://github.com/hungngodev/desk-robot-remix/issues/638) | [DRX-3243] Preserve benign personality speech when conservative numeric claim gate rejects it | Brain, voice and lifecycle | Indexed |
| [#639](https://github.com/hungngodev/desk-robot-remix/issues/639) | [DRX-3246] Expire native pending overlap across Mac suspend before semantic ASR resolution | Memory and privacy | Indexed |
| [#640](https://github.com/hungngodev/desk-robot-remix/issues/640) | [DRX-3247] Verify VL53L0X interrupt retirement before renewing CliffGuard acquisition evidence | Body sensing and safety | Indexed |
| [#641](https://github.com/hungngodev/desk-robot-remix/issues/641) | [DRX-3250] Link head board build READMEs to pinned SDK and upstream setup; test recovery guidance | Test quality and contracts | Indexed |
| [#642](https://github.com/hungngodev/desk-robot-remix/issues/642) | Require thermistor curve evidence before a battery pack clears the paper purchase screen | Purchasing and hardware roles | Indexed |
| [#643](https://github.com/hungngodev/desk-robot-remix/issues/643) | [DRX-3259] Expire historical group dialogue context across Mac suspend before proactive context assembly | Brain, voice and lifecycle | Indexed |
| [#644](https://github.com/hungngodev/desk-robot-remix/issues/644) | [DRX-3257] Negotiate native MiniCPM cancellation semantics before advancing the server epoch fence | CI and reproducibility | Indexed |
| [#645](https://github.com/hungngodev/desk-robot-remix/issues/645) | [DRX-3266] Align jaw calibration guide with strict physical ADC sample acceptance | Spatial, dock and motion | Indexed |
| [#646](https://github.com/hungngodev/desk-robot-remix/issues/646) | [DRX-3264] Preserve transport timing coverage in MPU6050 calibration candidate JSON | Body sensing and safety | Indexed |
| [#647](https://github.com/hungngodev/desk-robot-remix/issues/647) | [DRX-3271] Preserve external sound provenance across camera and attention context | Brain, voice and lifecycle | Indexed |
| [#648](https://github.com/hungngodev/desk-robot-remix/issues/648) | [DRX-3272] Preserve suspend clock provenance and normalize clock acquisition failures | Brain, voice and lifecycle | Indexed |
| [#649](https://github.com/hungngodev/desk-robot-remix/issues/649) | [DRX-3275] Fence MAX30102 ambient overflow quarantine against FIFO writes between pointer and status reads | Brain, voice and lifecycle | Indexed |
| [#650](https://github.com/hungngodev/desk-robot-remix/issues/650) | [DRX-3276] Separate PulsePad hardware shutdown from software consent invalidation | Body sensing and safety | Indexed |
| [#651](https://github.com/hungngodev/desk-robot-remix/issues/651) | [DRX-3280] Align side-range calibration cadence, CI fixtures and runtime vote documentation | CAD and builder documents | Indexed |
| [#652](https://github.com/hungngodev/desk-robot-remix/issues/652) | [DRX-3282] Independently reject foreign, unknown and finalized proactive engagement receipts | Brain, voice and lifecycle | Indexed |
| [#653](https://github.com/hungngodev/desk-robot-remix/issues/653) | [DRX-3283] Bind A5 trial CSV digest and scored rows to one immutable snapshot | Brain, voice and lifecycle | Indexed |
| [#654](https://github.com/hungngodev/desk-robot-remix/issues/654) | Require the selected ToF pack size in the pilot landed-cost worksheet | Brain, voice and lifecycle | Indexed |
| [#655](https://github.com/hungngodev/desk-robot-remix/issues/655) | [DRX-3286] Preserve natural multilingual sentence boundaries in streamed Ollama speech | Brain, voice and lifecycle | Indexed |
| [#656](https://github.com/hungngodev/desk-robot-remix/issues/656) | [DRX-3290] Qualify per-wheel stepper GPIO commit spacing and suppress stale phase writes after a pause | CI and reproducibility | Indexed |
| [#657](https://github.com/hungngodev/desk-robot-remix/issues/657) | [DRX-3292] Align terminal IR calibration guide with private evidence directory requirements | Spatial, dock and motion | Indexed |
| [#658](https://github.com/hungngodev/desk-robot-remix/issues/658) | [DRX-3294] Separate interactive checkerboard prompts from the JSON capture receipt | Brain, voice and lifecycle | Indexed |
| [#659](https://github.com/hungngodev/desk-robot-remix/issues/659) | [DRX-3298] Preserve configured streaming ASR endpointing across manual to automatic listen transitions | Brain, voice and lifecycle | Indexed |
| [#660](https://github.com/hungngodev/desk-robot-remix/issues/660) | [DRX-3304] Make TerminalIr RX capacity and upstream packet loss explicit before accepting dock evidence | CI and reproducibility | Indexed |
| [#661](https://github.com/hungngodev/desk-robot-remix/issues/661) | [DRX-3305] Release TerminalIr RMT ownership on receiver teardown and enforce exclusive fake installation | Body sensing and safety | Indexed |
| [#662](https://github.com/hungngodev/desk-robot-remix/issues/662) | [DRX-3307] Validate handling capture CLI before physical prompts and align output bounds | Brain, voice and lifecycle | Indexed |
| [#663](https://github.com/hungngodev/desk-robot-remix/issues/663) | [DRX-3308] Align IMU handling capture guide with replay filtering and current evidence schema | Body sensing and safety | Indexed |
| [#664](https://github.com/hungngodev/desk-robot-remix/issues/664) | [DRX-3311] Bind Fusion imports to one verified CAD snapshot across concurrent fit-kit publication | CAD and builder documents | Indexed |
| [#665](https://github.com/hungngodev/desk-robot-remix/issues/665) | [DRX-3314] Verify configured Kokoro voice availability separately from Xiaozhi launcher preflight | CI and reproducibility | Indexed |
| [#666](https://github.com/hungngodev/desk-robot-remix/issues/666) | [DRX-3313] Qualify native tool speech text/audio correspondence before recording answered facts | Purchasing and hardware roles | Indexed |
| [#667](https://github.com/hungngodev/desk-robot-remix/issues/667) | [DRX-3312] Retire superseded response PCM within the native Opus frame drain | Brain, voice and lifecycle | Indexed |
| [#668](https://github.com/hungngodev/desk-robot-remix/issues/668) | [DRX-3319] Reject unresolved competing IMU identity reads before startup family selection | Body sensing and safety | Indexed |
| [#669](https://github.com/hungngodev/desk-robot-remix/issues/669) | [DRX-3320] Reject Sense AEC READY receipts arriving after the polling deadline | Brain, voice and lifecycle | Indexed |
| [#670](https://github.com/hungngodev/desk-robot-remix/issues/670) | [DRX-3322] Reject invalid side-range capture CLI configuration before physical setup prompts | Brain, voice and lifecycle | Indexed |
| [#671](https://github.com/hungngodev/desk-robot-remix/issues/671) | [DRX-3323] Scope scheduled P3 habituation to relevant stimuli and calibrate B02 timing against interruptibility | Body sensing and safety | Indexed |
| [#672](https://github.com/hungngodev/desk-robot-remix/issues/672) | [DRX-3325] Isolate power preflight Decimal context to prevent inconsistent paper approval | CI and reproducibility | Indexed |
| [#673](https://github.com/hungngodev/desk-robot-remix/issues/673) | [DRX-3326] Preserve independent APDS9960 proximity and gesture acquisition lifetimes through Mac admission | Body sensing and safety | Indexed |
| [#674](https://github.com/hungngodev/desk-robot-remix/issues/674) | [DRX-3327] Keep calibration expiry lock and disk IO off the shared async pickup control loop | Spatial, dock and motion | Indexed |
| [#675](https://github.com/hungngodev/desk-robot-remix/issues/675) | [DRX-3331] Retire ToF diagnostic epoch on rejected initialization retry | Brain, voice and lifecycle | Indexed |
| [#676](https://github.com/hungngodev/desk-robot-remix/issues/676) | [DRX-3335] Preserve valid UTF-8 JSONL record framing in acoustic trial checker | Purchasing and hardware roles | Indexed |
| [#677](https://github.com/hungngodev/desk-robot-remix/issues/677) | [DRX-3332] Preserve raw VL53L0X rejection status and optical quality in bench receipts | Body sensing and safety | Indexed |
| [#678](https://github.com/hungngodev/desk-robot-remix/issues/678) | [DRX-3336] Align acoustic trial checker operator commands with the locked Python environment and CI | CI and reproducibility | Indexed |
| [#679](https://github.com/hungngodev/desk-robot-remix/issues/679) | [DRX-3340] Make command grammar subset and decimal boundary expectations explicit across Mac and firmware tests | CI and reproducibility | Indexed |
| [#682](https://github.com/hungngodev/desk-robot-remix/issues/682) | [DRX-3346] Distinguish optional mux probe timeout from absence before VL53L0X bench admission | Body sensing and safety | Indexed |
| [#683](https://github.com/hungngodev/desk-robot-remix/issues/683) | [DRX-3345] Enforce or qualify servo centering 400 ms output deadline independently of loop service | Body sensing and safety | Indexed |
| [#684](https://github.com/hungngodev/desk-robot-remix/issues/684) | [DRX-3348] Normalize malformed budget fee arguments to exit 2 without Decimal tracebacks | CI and reproducibility | Indexed |
| [#685](https://github.com/hungngodev/desk-robot-remix/issues/685) | [DRX-3347] Cover above-ceiling clear, red and green APDS optical quality regressions | Body sensing and safety | Indexed |
| [#686](https://github.com/hungngodev/desk-robot-remix/issues/686) | [DRX-3349] Give canonical budget failures the same CLI exit contract as historical inputs | Brain, voice and lifecycle | Indexed |
| [#687](https://github.com/hungngodev/desk-robot-remix/issues/687) | [DRX-3350] Normalize out-of-range A5 manifest integer duration errors across both validators | Brain, voice and lifecycle | Indexed |
