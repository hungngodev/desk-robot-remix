# Desk Robot Remix repository audit and repair plan

Audit date: 2026-12-05, America/New_York.

## Purpose and completion standard

This document gives the next engineer an evidence-based repair queue for the complete desk robot, its dock, and its shared station. It includes verified defects, source-confirmed integration gaps, unresolved hardware roles, existing local fixes, and the checks needed to close them. Software fixes and hardware work are subsequent assignments.

The active deliverable is the approved implementation programme and its verified incremental repairs. The original audit deliverable remains recorded below. The audit has inspected selected production paths and indexed every open issue in the recorded snapshot. The coverage register identifies titles that have only been indexed. An indexed issue still requires comparison with current code before its historical claim can be accepted.

Use the current machine plan, product definition, wiring records, and GitHub Issues as the authorities for their existing responsibilities. Update this document when the next review changes a finding's disposition. Keep long-term task progress on the existing issues.

- [Requirements](../product-definition.md)
- [Build sequence](../PLAN.md)
- [Canonical component plan](../hardware/full-feature-plan.json)
- [Generated first-unit order review](../hardware/first-robot-order-review.md)
- [Wiring](../hardware/wiring.md)
- [Verification evidence](../records/verification.md)
- [Open issues](https://github.com/hungngodev/desk-robot-remix/issues)

## Completion and simplification — approved December 8, 2026

This is the active queue. The U/W programmes below retain historical IDs and
source evidence; they are inputs to this queue, not parallel assignments.
One implementing owner uses small PRs and independent reviews. Remove duplicate
attestations and missing-path refusals by completing their real owners. Keep
physical protection, privacy, current identity and cancellation. Installation
geometry persists until the installation changes; acquisition freshness remains
separate. Normal operation uses Motion, Camera and Mic Mute.

| Unit | Observable deliverable | State |
| --- | --- | --- |
| 01 | Recover local contributions and refresh actual remote/source identities | Original recovery retained; remaining contributions need current comparison. |
| 02 | Finish wheel-only arming and bounded status transport | #1168: five host failures reproduced at `159b6d4f`; reply capacity and shared arm error contracts repaired. 104 targeted tests and 66 body sanitizer checks passed locally; exact-head CI pending. |
| 03 | Remove test-double signature compatibility from production | Five reflection/fallback paths removed; real owner signatures used directly. 2,907 focused/neighboring tests and full Ruff scope passed locally; independent review found no blocker. Publication/CI pending. |
| 04 | Consolidate error, cancellation, SQLite and shutdown ownership | Pending; retain reviewed partial repairs. |
| 05 | Independent Motion, Camera and real device Mic Mute controls | Pending; separate camera consent from live voice consent. |
| 06 | Derived per-capability readiness with actionable setup/fault reasons | Pending; no new manual attestation switches. |
| 07 | Resumable persistent setup for floor, joints, encoders and installation | IMU setup merged; remaining stages pending. |
| 08 | Independent actuator attachment and explicit operator recovery | Wheels in #1168; independent joints/recovery pending. |
| 09 | Exact protected pack, NTC, charger carrier, shunt and harness design | Pending; BQ24075 chip selection is not an orderable carrier. |
| 10 | Selected stepper's actual independent rail cutoff and current acquisition | Pending; ULN2003 has no enable input; DC tests do not establish this. |
| 11 | Production encoder/yaw/odometry setup and startup | Pending; existing classes are not configured by startup. |
| 12 | Estimated odometry with uncertainty and external anchoring | Pending; remove unattainable manual traction attestation requirement. |
| 13 | Direction-specific reverse/turn swept-footprint protection | Pending; replace blanket refusal through actual ranging/output owner. |
| 14 | Reachable optional sensor collection, consent and useful events | NFC manual gate removed; PN532 enable and paw consent routes still missing. |
| 15 | Real clock mapping, stationary capture, pose pairing and buffer ownership | Pending. |
| 16 | Production map/grid/projection/range ingestion and durable setup | Pending; current binding methods lack production callers. |
| 17 | Remember/find/return through anchored bounded navigation | Pending; demonstrate positive arrival and moved-target handling. |
| 18 | Requested pickup/verification/hold/place for key and wrapped candy | Pending; use force-limited existing controller. |
| 19 | Terminal dock/seat/charge/isolate/depart state machine | Pending; current optical approach stops before contacts. |
| 20 | Grounded proactive triggers, current tools, human priority and playback | Pending; complete actual native and playback sinks. |
| 21 | Memory consent/lifetime, station acquisition and five-peer integration | Pending; preserve identity and one moving robot during bring-up. |
| 22 | Fitted editable assembly, numbered prints and complete landed cart | Pending; $300 including prior spend, destination 01002. |
| 23 | Consolidated supported profiles, behavioral tests and builder documentation | Pending; preserve licenses and useful coverage; avoid file-count churn. |

Every unit must have a positive production-entrypoint check, focused neighbors,
reviewed diff and exact-head CI before merge. Retire redundant checks/docs in the
same owning change. Keep software, purchase readiness and commissioning separate.
Do not require post-delivery physical receipts before buying. The complete cart
must identify exact variants, passive assemblies, package quantities, prior spend,
shipping and tax. Report a real overage without silently deleting requirements.

Disposition each live issue as fixed, already covered, duplicate, superseded,
unnecessary audit request, necessary commissioning, or a specific unresolved
constraint. Link evidence and a closure predicate. Do not treat an indexed title
as a reproduced defect. Consolidate necessary physical checks once; never claim
unperformed measurements. Completion requires reachable accepted implementations,
a reproducible builder package, honest full costs, green integrated CI and current
issue dispositions, rather than another collection of refusal tests.

## Plug-and-play implementation — approved December 7, 2026

The [current product requirement](../product-definition.md#plug-and-play-operation--approved-december-7-2026)
supersedes audit-only attestations and blanket hardware refusals as the desired
operating design. Preserve real guards and implement the missing paths rather
than setting qualification flags true. One owner implements; reviews remain independent.

| Unit | Deliverable | Current state |
| --- | --- | --- |
| U01 | Preserve and refresh baseline | #1111 merged as `bc2d8668` after all six checks passed; original checkouts preserved. |
| U02 | Derived capability report and three controls | Pending. |
| U03 | Guided setup and persistent installation measurements | IMU slice implemented: guided USB capture, verified owner-bound NVS and runtime load replace per-unit attitude defines. 554 neighboring host tests, 66 sanitizer checks and both guarded target builds passed; independent review passed. Merged via #1113 as `6a600c06` after all six exact-head checks; other setup stages pending. |
| U04 | Independent actuator readiness and operator recovery | Wheel-only arming implemented locally across body, head and Mac; 447 neighboring checks passed (11 optional head cases skipped locally). 66 body sanitizer checks and both guarded target builds also passed; hardware selector and head protocol regressions passed after independent review. PR publication/checks and independent joint setup/recovery still pending. |
| U05 | Directional clearance and complete cutoff integration | Pending; turning/reverse still have a blanket refusal and actual stepper cutoff remains unresolved. |
| U06 | Hardware capture, estimated pose and anchored navigation | Pending; hardware capture paths still return unconditional refusals. |
| U07 | Automatic optional sensing and bounded brain intents | NFC attestation removal merged via #1112 as `24f0e9f8`: seven focused and 918 neighboring host tests plus all six exact-head CI checks passed. Other sensors/intents pending. |
| U08 | Builder, purchasing and issue consolidation | #1023 closed not planned with actual production-poller evidence; its remaining mutation-boundary expansion was not a reproduced product defect. Remaining issues still need individual disposition. |

## Approved implementation continuation — 2026-12-07 03:42 EST

Source baseline: `ff2c7ed08529fc251567f50861495571de100be1` on `codex/initial-remix`.
The main checkout is clean, with **924 tracked files** (757 code, 158 docs, one agents entry point and eight root/config files).
The initial execution snapshot had 789 open issues; the post-#1107 snapshot has **788 open issues**. No PR was open at baseline. Runtime repair [#1107](https://github.com/hungngodev/desk-robot-remix/pull/1107) merged as `fb55bdb83612b9fc8018a19aa51663232c349ab8` after all six exact-head checks passed.
The pinned baseline passed [run 47682910902](https://github.com/hungngodev/desk-robot-remix/actions/runs/47682910902).

This is the user-approved execution programme: **one implementing owner, independent reviews, small tested PRs**.
New unit IDs use `W-` to distinguish them from historical finding IDs A01–A14/Bxx/Pxx/Qxx and original DRR cards.
The register is an issue-coverage inventory. Indexing a title does not establish a defect, a source disposition, implementation, purchase readiness or a physical result.

### Current recovery and implementation evidence

- Recovery captured 29 existing locations; 25 historical paths are absent. Four dirty sources retain 38 pending paths: maintenance two, reconciliation 20, shopping/planning 12 and gripper investigation four.
- Private recovery preserves staged/unstaged binary patches, index listings, original refs and untracked project bytes. Three dirty tracked sources were reconstructed with disposable indexes; untracked copies were hash-verified. Original HEADs and path states were unchanged.
- The prior main checkout's 349-pending-path statement belongs to the recorded morning snapshot, not the current main.
- `W-B01` lifecycle repair merged via #1107 at `fb55bdb8`: red reproduced on the baseline; 144 focused, neighboring and identity tests passed. Proposed head `297ac44de1e23ffaac316ebe22698d0ddc0efa04` passed all six required checks after correcting a successful-adapter compatibility failure. Independent review found no blocker.
- The neighboring memory suite's cancelled-gather diagnostic also reproduces against unchanged baseline source with asyncio debug enabled (90 tests passed). It is tracked under #743 / W-B07, not claimed fixed by W-B01.

### Repairs already integrated

Execution update, December 7: the issue counts above remain dated snapshots.
Original dirty checkouts remain preserved; they have not all been synchronized or semantically reconciled.

| Unit | Verified result and publication state |
| --- | --- |
| W-B02a / #973 | [PR #1109](https://github.com/hungngodev/desk-robot-remix/pull/1109) merged as `2b9bee774d8caa1e5c01944883ccae14326ae0f3`, with 275 local tests and all six exact-head checks passing. Native F3 remains separate. |
| W-B11 / #974 | [PR #1110](https://github.com/hungngodev/desk-robot-remix/pull/1110) merged as `b8d0fae5ae152d2b9b7050d88a0a1c03555655b2`, after 679 neighboring tests, focused integration checks, independent review and all six exact-head checks. |
| W-B02b / #344 | [Reviewed implementation](https://github.com/hungngodev/desk-robot-remix/commit/5c387dab404ee26a53224173067e1dbe9f137031): 20 focused cases and 933 neighboring tests passed. Merged via [#1111](https://github.com/hungngodev/desk-robot-remix/pull/1111) as `bc2d8668` after all six exact-head checks passed. |
| W-B12 / #1005 | [Reviewed implementation](https://github.com/hungngodev/desk-robot-remix/commit/4b14cf5e36dc5ab8d3a236ffdf5e91049c4f724a): 716 neighboring tests passed; comparison-only NFC preserves original text. Awaiting integrated PR checks. |
| W-B07a / #743 | [Reviewed partial repair](https://github.com/hungngodev/desk-robot-remix/commit/92c4d77d26fcfd8a8926eb4bf48b51628025870d): 205 tests passed for cancellation diagnostics and retained worker ownership. Other proactive/voice worker paths and #775 remain open. |
| W-B03 / #623 | [Reviewed implementation](https://github.com/hungngodev/desk-robot-remix/commit/b9cf32b221d0e01d9e03e10b91a423b2c3a3165b): 430 listener/server/runtime tests passed with the pinned upstream fixture. Awaiting integrated PR checks; handler-state replacement is not a physical or subprocess-restart trial. |

The prepared units are published for inspection, not marked complete. Their existing issues carry detailed evidence and ownership. No unit changes purchase approval or physical qualification.

Do not repeat #604/#878 (decoder-bound fuel expiry), #625/#896 (seeded proactive replay), #865 (traction API), #903 (full wheel-interval traction coverage), or #925 (cross-loop cooldown and timing fixes).
The original #333 pre-entry/factory capacity leaks are covered by current terminal reconciliation. Its cross-process native propagation remains distinct.
Current INA226 re-prime behavior partly covers #327; compare current callers/tests before changing it.
The remaining traction requirement is an independently qualified production producer and commissioning path, not another attestation helper.

### Parent units with separate closure predicates

- **W-B01:** #1107 addresses #312 lifecycle replacement. #983 requires a separate Coordinator/dispatcher retirement check; do not close it from the lifespan fix alone.
- **W-B02a:** #973 owns synchronous current-fault revocation of Runtime optional leases and current-reader admission.
- **W-B02b:** #344 owns urgent typed touch/bumper handling before optional persistence, preserving ordinary-touch audio policy.
- **W-B02c:** remaining #333 F3 owns authenticated propagation to the separate native scheduler and actual speech/tool sinks. A Runtime-only callback does not close it.
- **W-C09/P10/P12:** device and physical-procedure cases retain independent pass predicates and publication units.

### Execution rules and accepted scope

Preserve the complete robot/dock/shared station, eventual five distinct pets, accepted proactive/conversation/tool/memory/sensor/manipulation behavior, stepper/ULN2003 allocation, eight isolated range lanes, lift/grip servos, selected optional profiles and current $300 cap.
WROOM retains physical inhibition/watchdog/rearm; Mac orchestration, Xiaozhi physical speech, per-robot privacy and one camera/speech owner remain authoritative.

For each unit: refresh source and issue and read actual callers. For behavior-changing units, reproduce at the agreed public seam and add a meaningful failing regression; for inventory/documentation units, verify preservation and consistency invariants. Make the smallest owning change, inspect the full diff, run focused/neighbor checks, obtain independent review, publish a coherent PR, require every exact-head check, record evidence and advance.
Use pstack verifiable-unit/subtraction principles and stage-matched TDD, diagnosis, test-behavior, architecture and benchmark workflows. Do not bulk-load skills or add an orchestration framework.
While CI runs, independent read-only triage/document reconciliation may continue. Do not supersede pending verification gratuitously.
New findings are classified as confirmed defect, missing integration, coverage, selection/docs, physical, fixed, duplicate, superseded or investigation. Close duplicates only with canonical evidence and preserved unique cases.

Hardware selections live in the machine plan, reviewed payments in the prior-paid ledger, code/license provenance in the source map, measurements in verification/trial records and task status in GitHub Issues. Generated views are retained where they answer distinct builder questions. No new worker-card forest or second editable BOM.
There are no byte-identical nonempty tracked duplicates or tracked cache/build artifacts in the inspected baseline. Untracked/ignored local caches are not grounds for deleting tracked source or provenance.

### Approved work units

Each row is a verifiable result. Device/procedure subcases that fail independently receive separate coherent PRs even when grouped under one parent unit.
Dependencies reference W-units. Physical measurements and purchases retain their own authorization; software checks and synthetic positive fixtures cannot grant them.
#### Wave A

| Unit / issues | Owning boundary and implementation | Decisive check / dependency |
| --- | --- | --- |
| **W-A01 — Recover local work**<br>Current accepted requirements | **Recovery inventory.** Preserve index/worktree patches, untracked project files, modes and local refs outside Git. | Complete: 29 locations captured; three dirty tracked sources rebuilt in disposable indexes; untracked bytes verified; four dirty sources unchanged.<br>After: None. |
| **W-A02 — Refresh canonical audit**<br>Current accepted requirements | **This document.** Record current source, merged fixes, local contributions and approved queue; retain dated findings. | Current continuation is distinguishable from historical sections; no competing plan file.<br>After: A01. |
| **W-A03 — Disposition every current issue**<br>Current accepted requirements | **GitHub Issues and section 16.** Read batches of 25; compare current owners and source; distinguish defect, integration, coverage, selection, physical, fixed, duplicate and superseded. | All current IDs have an evidence-backed disposition. Initial indexing is not completion.<br>After: A01. |
| **W-A04 — Verify locked environment**<br>Current accepted requirements | **Current verification workflow.** Use Python 3.11 locked dev environment; record import origins, source and toolchains. | Exact base CI green; focused local commands reproducible; changed inputs checked at proposed head.<br>After: A01. |
| **W-A05 — Maintain one ready queue**<br>Current accepted requirements | **Implementing owner.** One implementation owner, independent reviews, one coherent publication at a time. | Next unit, dependencies, active SHA, checks and blocker are saved after each checkpoint.<br>After: A02 and disposition of the relevant A03 batch. |

#### Wave B

| Unit / issues | Owning boundary and implementation | Decisive check / dependency |
| --- | --- | --- |
| **W-B01 — Retain failed shutdown ownership**<br>[#312](https://github.com/hungngodev/desk-robot-remix/issues/312), [#983](https://github.com/hungngodev/desk-robot-remix/issues/983) | **runtime_lifespan / Runtime.close.** Fence readiness and factory invocation until actual aggregate retirement; preserve cancellation and primary/fatal errors. | PR #1107 merged after six exact-head checks; 144 local focused/neighbor/identity tests pass. #983 remains separate.<br>After: A01,A04. |
| **W-B02 — Revoke optional work on accepted fault**<br>[#973](https://github.com/hungngodev/desk-robot-remix/issues/973), [#333](https://github.com/hungngodev/desk-robot-remix/issues/333), [#344](https://github.com/hungngodev/desk-robot-remix/issues/344) | **Coordinator / Runtime scheduler.** Invoke existing synchronous optional revocation after local fault fences; reject retired preflight receipts before fault admission. Keep native F3 and touch ordering explicit. | Held, queued, swallowed-cancel and completed leases cannot publish; wrong/retired robot receipt cannot revoke a newer owner; peer and coordinator jobs survive.<br>After: A01–A05. |
| **W-B03 — Bind voice replay to producer session**<br>[#623](https://github.com/hungngodev/desk-robot-remix/issues/623) | **VoiceEventListener / bridge events.** Bind cursor, callbacks and ACKs to bridge session and sequence. | Restart below/equal/above prior cursor, pending old ACK, malformed reply and fresh VAD recovery.<br>After: A01–A05. |
| **W-B04 — Retain admitted source dependencies**<br>[#977](https://github.com/hungngodev/desk-robot-remix/issues/977) | **GroupContextConsent / Conversation.** Carry source robot, listener/runtime session epoch and voice generation through provider, speech and derived history. | Provider barrier plus revoke/reconnect with same numerical generation rejects old work; unrelated peer survives.<br>After: B03. |
| **W-B05 — Filter live voice memory by authority**<br>[#955](https://github.com/hungngodev/desk-robot-remix/issues/955) | **Voice context API.** Pass requested robot and runtime session/generation authority to existing ASR grant helper. | Old turn, missing map and monitor loss reject live ASR; current transcript and historical records keep their semantics.<br>After: B03,B04. |
| **W-B06 — Retire private turn metadata**<br>[#1027](https://github.com/hungngodev/desk-robot-remix/issues/1027) | **Runtime generations / frame hub.** Retire old private tool question/receipt metadata with visible history; retain replay fences and transmitted evidence. | Generation advance, monitor loss and same-number reconnect retire only affected metadata.<br>After: B04,B05. |
| **W-B07 — Own actual SQLite worker lifetime**<br>[#743](https://github.com/hungngodev/desk-robot-remix/issues/743), [#775](https://github.com/hungngodev/desk-robot-remix/issues/775) | **Tracked memory reads.** Reuse one tracked-read mechanism; bound actual workers until exit and recheck authority before subsequent queries. | Cancelled waiter cannot free a live worker slot; shutdown joins real work; obsolete second/third SQL never starts; consume gather cancellation.<br>After: B01. |
| **W-B08 — Bind signed receipts to exact request**<br>[#948](https://github.com/hungngodev/desk-robot-remix/issues/948) | **API ingress / signed tool client.** Version 2 preserves receipt fields and signs SHA256 of final raw query and body. Prepare once, publish bounded ingress bytes, verify once per request. Protected tool routes reject absent/v1/unknown/invalid receipts without diagnostic downgrade; operator diagnostics remain. | Byte tampering, Unicode/encoding/order/repeated keys, chunking, empty input, request-local repeat verification and cross-request replay; zero unauthorized reads.<br>After: A01–A05. |
| **W-B09 — Use strict JSON at bridge ingress**<br>[#1051](https://github.com/hungngodev/desk-robot-remix/issues/1051) | **Existing strict decoder / bridge.** Reject duplicate keys and nonfinite values before lease, speech, interruption or ACK effects. | Ambiguous identity/lease/ACK changes no state; valid messages and bounded STOP remain usable.<br>After: A01–A05. |
| **W-B10 — Prioritize P2 over idle P3 reservation**<br>[#1034](https://github.com/hungngodev/desk-robot-remix/issues/1034) | **Bridge lease / native floor.** Separate reserved-idle, transmitting and draining states; retire only matching idle passive reservation. | P2 admitted before P3 START; active output follows existing STOP discipline; stale release cannot clear replacement.<br>After: A01–A05. |
| **W-B11 — Retain distinct attention cue kinds**<br>[#974](https://github.com/hungngodev/desk-robot-remix/issues/974) | **brain_context.** Distinguish valid continuity and habituation identities under existing context budgets. | Both survive when space permits; safety/current human intent retain priority; invalid provenance rejected.<br>After: A01–A05. |
| **W-B12 — Normalize text for comparison only**<br>[#1005](https://github.com/hungngodev/desk-robot-remix/issues/1005) | **Memory diversity / spontaneous repetition.** Reuse NFC comparison normalization without changing stored/rendered text or stripping accents. | NFC/NFD Vietnamese equivalence, distinct accents/facts, ranked diversity and original text preservation.<br>After: A01–A05. |

#### Wave C

| Unit / issues | Owning boundary and implementation | Decisive check / dependency |
| --- | --- | --- |
| **W-C01 — Make traction replay idempotent**<br>[#919](https://github.com/hungngodev/desk-robot-remix/issues/919) | **BodyControl::attest_ground_traction.** Equal acquisition timestamp cannot enlarge duration/coverage; new observations advance. | Identical/altered replay, rollover, and all merged #903 full-interval negatives.<br>After: A01–A05. |
| **W-C02 — Keep IMU acquisition expiry retired**<br>[#699](https://github.com/hungngodev/desk-robot-remix/issues/699) | **BodyControl IMU acquisition.** Expired cached evidence cannot regain freshness from equal raw data or full counter wrap. | Exact 200/201 boundary, full uint32 period, ordinary rollover and genuinely fresh recovery; no automatic rearm.<br>After: A01–A05. |
| **W-C03 — Preserve wheel interval endpoints**<br>[#635](https://github.com/hungngodev/desk-robot-remix/issues/635) | **WheelPairCapture / WheelPoseIntegrator.** Carry start/end provenance; reject or degrade unqualified asynchronous interval uncertainty. | Unequal starts/equal ends, alternating skew, no movement, reversal, expiry and rollover.<br>After: A01–A05. |
| **W-C04 — Represent trajectory uncertainty**<br>[#633](https://github.com/hungngodev/desk-robot-remix/issues/633) | **WheelPoseIntegrator.** Do not claim equal certainty from equal net increments with different internal trajectories. | Independent geometry oracle distinguishes pivot/travel order; missing bound leaves XY unavailable.<br>After: C03. |
| **W-C05 — Exercise actual two-wheel output**<br>[#1091](https://github.com/hungngodev/desk-robot-remix/issues/1091), [#277](https://github.com/hungngodev/desk-robot-remix/issues/277) | **main output adapter / BodyPins.** Test independently expected asymmetric masks and explicit drivetrain selection; retain supported profiles. | Swapped arrays/crossed demand/shared array fail; STOP/disarm zero all eight outputs.<br>After: A01–A05. |
| **W-C06 — Tie step timing to committed output**<br>[#656](https://github.com/hungngodev/desk-robot-remix/issues/656) | **StepperDrive / output adapter.** Expire stale phases before writes and prevent accumulated debt after pauses. | Advance time between wheel commits, permit expiry, rollover, pause and immediate coast.<br>After: C05. |
| **W-C07 — Verify INA226 conversion mode**<br>[#1100](https://github.com/hungngodev/desk-robot-remix/issues/1100), [#327](https://github.com/hungngodev/desk-robot-remix/issues/327), [#1061](https://github.com/hungngodev/desk-robot-remix/issues/1061) | **AccessorySensors gauge service.** Verify supported combined shunt/bus continuous mode, averaging and conversion timing; invalidate/re-prime on mismatch. Reconcile already-implemented re-prime first. | Bus-only stale shunt, shunt-only stale bus, mode change, overflow, bus fault, re-prime and combined positive.<br>After: A01–A05. |
| **W-C08 — Correct adapted TWIM error retirement**<br>[#1088](https://github.com/hungngodev/desk-robot-remix/issues/1088) | **Station driver adaptation.** Model W1C error bits, NACK classes, DMA lengths and bounded STOP/SUSPEND in actual adapted paths. | Zero/partial/full transfers, repeated RX/TX, NACK variants, stopped/stalled STOP and rollover on XIAO/reference profiles.<br>After: A01–A05. |
| **W-C09 — Repair station acquisition by device**<br>[#1067](https://github.com/hungngodev/desk-robot-remix/issues/1067), [#1065](https://github.com/hungngodev/desk-robot-remix/issues/1065), [#1070](https://github.com/hungngodev/desk-robot-remix/issues/1070), [#1042](https://github.com/hungngodev/desk-robot-remix/issues/1042), [#1106](https://github.com/hungngodev/desk-robot-remix/issues/1106), [#1060](https://github.com/hungngodev/desk-robot-remix/issues/1060), [#1052](https://github.com/hungngodev/desk-robot-remix/issues/1052), [#1072](https://github.com/hungngodev/desk-robot-remix/issues/1072), [#1075](https://github.com/hungngodev/desk-robot-remix/issues/1075) | **Radar / SCD40 / BME688 / optional soil.** Use separate device PRs: valid zero time/header age; SCD first sample/recovery/ASC policy; BME collection clock; bounded soil burst/freshness. | Exercise each real firmware caller, selected/unselected optional profiles, deadlines and rollover; no freshness from poll time alone.<br>After: A01–A05. |

#### Wave D

| Unit / issues | Owning boundary and implementation | Decisive check / dependency |
| --- | --- | --- |
| **W-D01 — Validate route before accounting**<br>[#1092](https://github.com/hungngodev/desk-robot-remix/issues/1092) | **Object search / route receipt.** Validate strict bounded cells, requested start/end, contiguous edges and heading before attempts or dispatch. | Wrong-start stationary route and malformed edge cause no retry, arrival, accounting or motion.<br>After: A01–A05. |
| **W-D02 — Keep planning off orchestration loop**<br>[#904](https://github.com/hungngodev/desk-robot-remix/issues/904) | **Spatial planning / controller.** Use bounded immutable worker snapshots and revalidate owner/epoch/deadline/preemption on return. | Blocked planner does not block STOP/VAD; stale result cannot charge attempts or dispatch.<br>After: A01–A05. |
| **W-D03 — Require anchored-write qualification**<br>[#1094](https://github.com/hungngodev/desk-robot-remix/issues/1094) | **SpatialMemory / MemoryStore.** Separate persisted-row shape from write receipt validation; missing receipt fails before DB access. | Real store positive/negative guards, no partial write, restart/deletion fences and peer isolation.<br>After: A01–A05. |
| **W-D04 — Bound relative frame correction**<br>[#741](https://github.com/hungngodev/desk-robot-remix/issues/741), [#1087](https://github.com/hungngodev/desk-robot-remix/issues/1087) | **spatial_frames.** Compute valid bounded correction without unnecessary unrepresentable inverse; use independent expected geometry. | Receipt types, cycle tolerance, coordinates and meaningful reported mutants; valid correction survives.<br>After: A01–A05. |
| **W-D05 — Give cliff archive one sync owner**<br>[#749](https://github.com/hungngodev/desk-robot-remix/issues/749) | **SpatialRuntime / SpatialGrid.** Empty current archive removes obsolete entries; avoid nonempty-only copies. | Clear final border, reset/rebind restores unknown; unrelated qualified borders survive.<br>After: A01–A05. |
| **W-D06 — Bind stationary bracket fully**<br>[#920](https://github.com/hungngodev/desk-robot-remix/issues/920) | **Stationary projection.** Bind body boot/origin, capture owner, map, anchor/calibration, camera grant/stream/motion and host boot; recheck around waits. | Origin/map/calibration/grant changes deny affected result; unrelated peer stays valid.<br>After: A01–A05. |
| **W-D07 — Carry capture interval and uncertainty**<br>[#742](https://github.com/hungngodev/desk-robot-remix/issues/742), [#750](https://github.com/hungngodev/desk-robot-remix/issues/750) | **ObjectEvidence / targets.** Retain interval, uncertainty and frame provenance through projection, selection and serialization. | Freshness/query boundaries inside interval, malformed bounds, multi-cell errors and supported legacy exact capture.<br>After: D06. |
| **W-D08 — Make expiry durable under rollback**<br>[#1055](https://github.com/hungngodev/desk-robot-remix/issues/1055), [#342](https://github.com/hungngodev/desk-robot-remix/issues/342) | **Calibration expiry state.** Require complete existing sidecar schema; distinguish missing from corrupt; persist monotonic-only expiry atomically. | Exact deadline, incomplete state, stalled/rolled-back wall, replacement, write failure and fresh valid receipt.<br>After: A01–A05. |
| **W-D09 — Move calibration IO off owner loop**<br>[#674](https://github.com/hungngodev/desk-robot-remix/issues/674), [#883](https://github.com/hungngodev/desk-robot-remix/issues/883) | **Pickup/dock calibration dispatch.** Prepare disk/lock work outside loop; return immutable identity/deadline and recheck after each consuming await. | Held lock preserves STOP/VAD; expiry/replacement during detection/planning/dispatch denies motion.<br>After: D08. |

#### Wave E

| Unit / issues | Owning boundary and implementation | Decisive check / dependency |
| --- | --- | --- |
| **W-E01 — Preserve one body receipt authority**<br>[#1093](https://github.com/hungngodev/desk-robot-remix/issues/1093) | **Body observers / SideRangeEvents.** Capture paired clocks and original generation once; preserve through optional persistence and vote admission. | Continuous +30s/awake +50ms barrier denies stale cue/speech/cooldown; fresh postwake recovers.<br>After: A01–A05. |
| **W-E02 — Wire production odometry commissioning**<br>Current accepted requirements | **Firmware setup / body pose.** Trace actual setup and load validated wheel capture/skew/geometry/origin evidence. Independent real traction producer remains required. | Real entry reaches acquisition; missing/wrong/stale commissioning stays explicitly unavailable; no UART blanket traction flag.<br>After: C01–C06. |
| **W-E03 — Wire live anchoring and map production**<br>Current accepted requirements | **Existing spatial / camera / memory owners.** Connect qualified map/calibration, stationary capture, measured anchor, uncertain projection and anchored persistence. | Real application path with controlled boundary fixtures; absent measured inputs remain explicit; no second map/camera/motion owner.<br>After: D03,D04,D06,D07,E02 qualified inputs. |
| **W-E04 — Preserve recall relevance and evidence**<br>[#410](https://github.com/hungngodev/desk-robot-remix/issues/410), [#24](https://github.com/hungngodev/desk-robot-remix/issues/24), [#32](https://github.com/hungngodev/desk-robot-remix/issues/32), [#119](https://github.com/hungngodev/desk-robot-remix/issues/119) | **Memory search / target recall.** Keep explicit-match versus recent fallback, relevant IDs/ranks/spans and consent through packing. Benchmark pinned detector before considering replacement. | Old relevant second/third hits survive unrelated recent items; no-hit stays no-hit; source/license/latency/relevance evidence.<br>After: B07; anchored path also D03,E03. |
| **W-E05 — Resolve active-response progress**<br>[#610](https://github.com/hungngodev/desk-robot-remix/issues/610) | **Native provider progress owner.** Reproduce connected-without-progress, stalled active response, missing terminal and legitimate listen; consume existing deadlines through current cancel/STOP. | Deliver current-path regression or supersession evidence; any absent timeout contract is decided explicitly before implementation.<br>After: A01–A05. |

#### Wave P

| Unit / issues | Owning boundary and implementation | Decisive check / dependency |
| --- | --- | --- |
| **W-P01 — Make selected hardware determine demand**<br>[#492](https://github.com/hungngodev/desk-robot-remix/issues/492), [#497](https://github.com/hungngodev/desk-robot-remix/issues/497), [#498](https://github.com/hungngodev/desk-robot-remix/issues/498), [#1004](https://github.com/hungngodev/desk-robot-remix/issues/1004) | **Machine plan / role ownership.** Bind actual XIAO implementation, regulator/USB children and conditional PIR; count selected station once. | Selected/unselected fixtures and wrong XIAO/Feather mapping; unresolved required child blocks completeness.<br>After: A01–A05. |
| **W-P02 — Represent package/MOQ/availability truth**<br>[#1103](https://github.com/hungngodev/desk-robot-remix/issues/1103), [#654](https://github.com/hungngodev/desk-robot-remix/issues/654), [#557](https://github.com/hungngodev/desk-robot-remix/issues/557), [#722](https://github.com/hungngodev/desk-robot-remix/issues/722), [#1028](https://github.com/hungngodev/desk-robot-remix/issues/1028) | **Procurement / landed cost.** Structure demand, package/MOQ, ordered units, surplus, availability/blockers and one accounting date. | Wrong pack, minimum five versus demanded one/two, backorder/rationing, midnight and orderable positive.<br>After: A01–A05. |
| **W-P03 — Reconcile full delivered spend**<br>[#83](https://github.com/hungngodev/desk-robot-remix/issues/83), [#36](https://github.com/hungngodev/desk-robot-remix/issues/36), [#73](https://github.com/hungngodev/desk-robot-remix/issues/73), [#684](https://github.com/hungngodev/desk-robot-remix/issues/684), [#686](https://github.com/hungngodev/desk-robot-remix/issues/686), [#1033](https://github.com/hungngodev/desk-robot-remix/issues/1033) | **Payment ledger / strict CLI.** Integer-cent prior spend, stock allocation, packages, seller fees, destination tax/discount/duty; ZIP 01002 without inventing street address. | Actual receipts appear once; unknown stays unknown; complete synthetic and independent missing-child/fee negatives; actual checkout evidence.<br>After: P01,P02,P04–P07. |
| **W-P04 — Select exact protected pack/harness**<br>[#25](https://github.com/hungngodev/desk-robot-remix/issues/25), [#72](https://github.com/hungngodev/desk-robot-remix/issues/72), [#642](https://github.com/hungngodev/desk-robot-remix/issues/642) | **Protected-pack and harness records.** Number mating face B+/B-/NTC, connector/terminal ratings, wire, protection, thermistor curve and serviceable envelope. | Reject housing-only compatibility, insufficient ampacity/unknown polarity/nominal 10k substitution; separate received-part inspection.<br>After: A01–A05. |
| **W-P05 — Resolve charger/rails/current carrier**<br>[#94](https://github.com/hungngodev/desk-robot-remix/issues/94), [#156](https://github.com/hungngodev/desk-robot-remix/issues/156), [#157](https://github.com/hungngodev/desk-robot-remix/issues/157), [#487](https://github.com/hungngodev/desk-robot-remix/issues/487), [#500](https://github.com/hungngodev/desk-robot-remix/issues/500), [#1068](https://github.com/hungngodev/desk-robot-remix/issues/1068) | **BQ24075 / power plan.** Exact PCB/TS/current defaults, power-path and rails, protected amplifier feed and true Kelvin INA carrier. | Complete circuit/BOM matches selected pack/stepper and obtainable children; paper versus measured evidence separate.<br>After: P04. |
| **W-P06 — Complete passive assemblies**<br>[#150](https://github.com/hungngodev/desk-robot-remix/issues/150), [#162](https://github.com/hungngodev/desk-robot-remix/issues/162), [#503](https://github.com/hungngodev/desk-robot-remix/issues/503), [#509](https://github.com/hungngodev/desk-robot-remix/issues/509) | **Wiring / assembly BOM.** Electrodes, FSR divider/termination, haptic passives/protection, connectors, cord/P1J, magnets, mounts, insulation and fasteners. | No required accessory assumed free; shared parts counted once; included versus separate purchases explicit.<br>After: A01–A05. |
| **W-P07 — Close exact variants and stock**<br>[#46](https://github.com/hungngodev/desk-robot-remix/issues/46), [#47](https://github.com/hungngodev/desk-robot-remix/issues/47) | **Inventory / selected roles.** Reconcile photo/order/received/inspected/allocated states; sample/remainder ToF revision; amp pack surplus; unsupported owned boards remain spares. | No photo or package double-count; no incompatible owned substitution; source/wiring/code trace for actual selected variant.<br>After: A01–A05. |
| **W-P08 — Bind CAD fit to selected geometry**<br>[#1090](https://github.com/hungngodev/desk-robot-remix/issues/1090), [#664](https://github.com/hungngodev/desk-robot-remix/issues/664), [#930](https://github.com/hungngodev/desk-robot-remix/issues/930), [#1084](https://github.com/hungngodev/desk-robot-remix/issues/1084) | **Export fit kit / Fusion scaffold.** Bind role/SKU/PCB/count/envelope, exclude prices, consume one verified geometry snapshot. | Hardware/count mutation invalidates; price-only does not; provisional coupon and eight ToF copies preserved.<br>After: P01,P04–P07. |
| **W-P09 — Bind measurements to installed build**<br>[#1095](https://github.com/hungngodev/desk-robot-remix/issues/1095), [#1105](https://github.com/hungngodev/desk-robot-remix/issues/1105), [#145](https://github.com/hungngodev/desk-robot-remix/issues/145) | **Trial/print manifests.** Robot, assembly/input digest, part revision, load-bearing print material/profile/orientation. | Wrong revision rejected; matching positive; recipe change invalidates affected qualification; old evidence stays historical.<br>After: P08. |
| **W-P10 — Qualify actual dock sensing**<br>[#1098](https://github.com/hungngodev/desk-robot-remix/issues/1098), [#490](https://github.com/hungngodev/desk-robot-remix/issues/490), [#1045](https://github.com/hungngodev/desk-robot-remix/issues/1045), [#1101](https://github.com/hungngodev/desk-robot-remix/issues/1101), [#718](https://github.com/hungngodev/desk-robot-remix/issues/718), [#556](https://github.com/hungngodev/desk-robot-remix/issues/556) | **Dock switches / IR procedures.** Keep contact wetting/harness/open-wire and per-light-condition/baffle IR procedures independent. | Each lighting condition meets fresh pair/outage criteria; pooled totals cannot hide failure; seat observation never replaces hardware interlock.<br>After: P05,P06,P09. |
| **W-P11 — Qualify installed shared station**<br>[#1106](https://github.com/hungngodev/desk-robot-remix/issues/1106), [#1089](https://github.com/hungngodev/desk-robot-remix/issues/1089), [#529](https://github.com/hungngodev/desk-robot-remix/issues/529), [#840](https://github.com/hungngodev/desk-robot-remix/issues/840) | **Station firmware / assembly.** Explicit ASC startup/recovery policy and confidence; selected power, airflow, radar cover/zone, enclosure and USB. | Configured/unknown/mismatch; no EEPROM write per retry or assumed-air calibration; separate installed power/airflow/radar receipts.<br>After: C08,C09,P01,P05,P09. |
| **W-P12 — Close physical requirements separately**<br>[#1104](https://github.com/hungngodev/desk-robot-remix/issues/1104), [#1102](https://github.com/hungngodev/desk-robot-remix/issues/1102), [#1097](https://github.com/hungngodev/desk-robot-remix/issues/1097), [#1099](https://github.com/hungngodev/desk-robot-remix/issues/1099), [#1096](https://github.com/hungngodev/desk-robot-remix/issues/1096), [#171](https://github.com/hungngodev/desk-robot-remix/issues/171), [#187](https://github.com/hungngodev/desk-robot-remix/issues/187), [#179](https://github.com/hungngodev/desk-robot-remix/issues/179), [#170](https://github.com/hungngodev/desk-robot-remix/issues/170), [#184](https://github.com/hungngodev/desk-robot-remix/issues/184), [#233](https://github.com/hungngodev/desk-robot-remix/issues/233), [#220](https://github.com/hungngodev/desk-robot-remix/issues/220), [#189](https://github.com/hungngodev/desk-robot-remix/issues/189), [#190](https://github.com/hungngodev/desk-robot-remix/issues/190), [#200](https://github.com/hungngodev/desk-robot-remix/issues/200), [#185](https://github.com/hungngodev/desk-robot-remix/issues/185), [#194](https://github.com/hungngodev/desk-robot-remix/issues/194) | **Existing physical-trial owners.** Separate thermal bond, servo holding-loss containment, FSR area/current, all-emitter ToF, stuck mux, cutoff, geometry, acoustics, pickups, returns and fleet trials. | Each has assembly/prerequisite/instrument/pass predicate/failure action. Preparing code/procedures does not authorize purchases or powered trials.<br>After: Required exact parts and independent authorization. |

#### Wave Q

| Unit / issues | Owning boundary and implementation | Decisive check / dependency |
| --- | --- | --- |
| **W-Q01 — Extract pure Pet policy seam**<br>[#360](https://github.com/hungngodev/desk-robot-remix/issues/360) | **Pet consideration / initiative policy.** Immutable budget/receptivity inputs and typed allow/suppress/defer; effects/reservation remain in shell. | Reason/counter/deferred-order parity; no await before required atomic reservation; delete replaced branches.<br>After: Stable relevant B units. |
| **W-Q02 — Make resource projections authoritative**<br>[#290](https://github.com/hungngodev/desk-robot-remix/issues/290) | **Existing region snapshots / leases.** Migrate lifecycle intent vs retirement, owner tokens, explicit context dependencies and floor projections one seam at a time. | Draining never closed; stale completion/release cannot clear replacement; uncertain STOP denies optional grant; priorities preserved.<br>After: B01–B04,B10,Q01. |
| **W-Q03 — Simplify large owners by real seam**<br>Current accepted requirements | **Pet / Conversation / native / controller / multimodal.** Reuse deep tracked-read, signing, sender, context, policy and calibration boundaries; migrate callers then remove old paths. | Fewer competing registries/decisions, real production callers, no moved monolith or wrapper-only abstraction.<br>After: Relevant behavior fixes and Q01/Q02. |
| **W-Q04 — Consolidate behavioral test ownership**<br>[#585](https://github.com/hungngodev/desk-robot-remix/issues/585), [#1073](https://github.com/hungngodev/desk-robot-remix/issues/1073) | **Existing subsystem tests.** Same application loop, explicit startup IO fakes, independent expectations; retain necessary pin/profile/license/build contracts. | Distinct failure per retained case; meaningful mutants fail for intended reason; shared fixture lifetimes are correct.<br>After: A01–A05. |
| **W-Q05 — Consolidate active documentation**<br>[#273](https://github.com/hungngodev/desk-robot-remix/issues/273), [#295](https://github.com/hungngodev/desk-robot-remix/issues/295), [#320](https://github.com/hungngodev/desk-robot-remix/issues/320), [#370](https://github.com/hungngodev/desk-robot-remix/issues/370), [#495](https://github.com/hungngodev/desk-robot-remix/issues/495), [#502](https://github.com/hungngodev/desk-robot-remix/issues/502), [#573](https://github.com/hungngodev/desk-robot-remix/issues/573), [#804](https://github.com/hungngodev/desk-robot-remix/issues/804), [#813](https://github.com/hungngodev/desk-robot-remix/issues/813), [#853](https://github.com/hungngodev/desk-robot-remix/issues/853), [#858](https://github.com/hungngodev/desk-robot-remix/issues/858), [#879](https://github.com/hungngodev/desk-robot-remix/issues/879), [#1049](https://github.com/hungngodev/desk-robot-remix/issues/1049) | **Existing canonical docs/generators.** Remove repeated dynamic totals/counts/current-head claims and absent-report links after migrating unique facts. | Active links resolve; selected facts have one source; original features/provenance and immutable history remain.<br>After: A01–A05. |
| **W-Q06 — Publish installation/config recoverably**<br>[#289](https://github.com/hungngodev/desk-robot-remix/issues/289), [#950](https://github.com/hungngodev/desk-robot-remix/issues/950), [#280](https://github.com/hungngodev/desk-robot-remix/issues/280) | **Overlay installer / configure.** Separate installer transaction from listener/advertised-port repair; stage complete owned set, reject directories, preserve unknown/private files. | Injected intermediate failure restores usable old set; success has no mixed version; custom ports roundtrip; invalid config publishes nothing.<br>After: A01–A05. |
| **W-Q07 — Verify exact build provenance**<br>[#278](https://github.com/hungngodev/desk-robot-remix/issues/278), [#396](https://github.com/hungngodev/desk-robot-remix/issues/396), [#558](https://github.com/hungngodev/desk-robot-remix/issues/558), [#567](https://github.com/hungngodev/desk-robot-remix/issues/567), [#570](https://github.com/hungngodev/desk-robot-remix/issues/570), [#571](https://github.com/hungngodev/desk-robot-remix/issues/571), [#613](https://github.com/hungngodev/desk-robot-remix/issues/613), [#641](https://github.com/hungngodev/desk-robot-remix/issues/641), [#799](https://github.com/hungngodev/desk-robot-remix/issues/799), [#935](https://github.com/hungngodev/desk-robot-remix/issues/935), [#959](https://github.com/hungngodev/desk-robot-remix/issues/959), [#1009](https://github.com/hungngodev/desk-robot-remix/issues/1009), [#1010](https://github.com/hungngodev/desk-robot-remix/issues/1010), [#1018](https://github.com/hungngodev/desk-robot-remix/issues/1018), [#1047](https://github.com/hungngodev/desk-robot-remix/issues/1047) | **Current workflow / locked build tools.** Verify checkout, SDK, backend, import origins, station dependencies, profiles, shell failures and executed steps. | Emit-then-fail, wrong SDK/package/profile and masked exit negatives; real locked builds; preserve per-job concurrency and all required lanes.<br>After: A01–A05. |
| **W-Q08 — Delete only proven dead paths**<br>Current accepted requirements | **Current source owners and provenance.** Inspect all callers/config/docs/profiles; classify ownership JSON as source despite generated_from wording; remove tautologies/resolved TODOs. | Every deletion has surviving responsibility/evidence; legitimate count-floor changes preserve partial-tree/sparse negatives; no padding files.<br>After: A01–A05. |

#### Wave Z

| Unit / issues | Owning boundary and implementation | Decisive check / dependency |
| --- | --- | --- |
| **W-Z01 — Exercise integrated failure matrix**<br>Current accepted requirements | **Real orchestration entrypoints.** Replay fault/tool/speech, VAD/Opus, session reuse, revoke/regrant, SQL shutdown, fuel expiry, response replacement, calibration/pickup/map/dock/station races. | Both denial and valid recovery; preserve already merged replay coverage.<br>After: Relevant implementation units. |
| **W-Z02 — Trace every selected component**<br>Current accepted requirements | **Source map / machine plan / live paths.** Role/variant→profile→init/acquisition→transport→parser→consumer/actuator→fault→wiring→verification→physical predicate. | No helper/import/dead-call/store-only integration claim; passive parts use assembly/electrical trace.<br>After: Selected-role and integration units. |
| **W-Z03 — Walk clean-checkout builder route**<br>Current accepted requirements | **Existing build and assembly guides.** Restore pins, install locks, build supported profiles, regenerate shopping/harness/CAD and walk connector/flash/calibration sequence. | Exact missing part/drawing/evidence assigned to canonical owner; no duplicate checklist.<br>After: Q05–Q07,P units and applicable E units. |
| **W-Z04 — Close refreshed execution snapshot**<br>Current accepted requirements | **GitHub Issues / this audit.** Refresh source/issues; record PRs, dispositions, deletions, feature/part traces, gates, file count and clean integration checkout. | Every residual item names owner/blocker/next action/closing observation; physical gates never closed by host tests.<br>After: Z01–Z03. |
### Verification and completion

From `code/`, use locked Python 3.11 dev setup, exact current Ruff scope, host/head tests, Mac regression, body sanitizers, selected/affected WROOM profiles, station/dock builds, Sense variants and required security checks from the current workflow.
Record source/interpreter/import origins, command/result and evidence. Preserve repository-tree, sparse-checkout, upstream-license and feature/procurement ownership checks. A legitimate consolidation that crosses a count floor needs reviewed integrity-contract updates; never add padding or remove integrity checks simply to turn CI green.
Performance claims require fixed baseline/treatment, fixture/runtime/configuration, repeated warm/cold measurements, concurrency conditions, correctness parity and raw evidence. Digital STOP/VAD responsiveness is not acoustic latency or stopping distance.

Independent reviews check behavior; ownership/fault/cancellation/privacy across awaits; and subtraction/test quality. The implementer resolves applicable findings and reruns affected evidence.
The first ready implementation sequence is W-B01, W-B02, W-B03–B06, W-B07, W-B08/B09 and firmware acquisition/output defects. Independent context fixes, sourcing and documentation can advance without sharing owners.

The real order review has 49 parent roles and 14 overlapping linked decisions, not 63 automatic purchases. Its $233.87 is a priced subset; $13.67 is a known prior-paid floor; exact landed cost and complete purchase approval remain unknown/false. Use 01002 for estimates, no invented street address. Separate engineering selection, checkout evidence, received stock, calibration and physical qualification. Do not hold a coherent selection solely for later calibration; identify exact unresolved electrical/fit/sourcing facts where they prevent a decision.

Completion requires current dispositions for the refreshed backlog, verified actionable software repairs, real accepted-feature reachability or precise dependencies, justified subtraction, recoverable local contributions, consistent builder/shopping outputs, exact-head checks and explicit residual gates. Every remaining item names owner, blocker, next action and closing observation. Preserve historical IDs, the 200-feature register, source rights and trial history.

The following numbered sections retain historical findings and evidence. This approved continuation owns new implementation order; linked issues own live task state.

## Recorded morning continuation — 2026-12-06 06:51 EST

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

**December 7 reconciliation:** #865/#903 integrated explicit attestation and complete wheel-interval coverage. W-C01/C03/C04 and W-E02/E03 own remaining replay/uncertainty/production integration. The following older trace is historical; no physical traction qualification is inferred.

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

**December 7 reconciliation:** #878 closed #604 with decoder-bound fuel expiry. The old saved-commit instruction below is historical; verify remaining fact-freshness reports against the integrated path rather than cherry-picking it again.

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

The earlier unrestricted-Hatchling finding is superseded: current `code/pyproject.toml` pins `hatchling==1.33.0` with build constraints. Remaining work is exact build-isolation, wheel/import origin and SDK provenance, including #1018 / W-Q07.

**Current assignment:** Verify the resolved backend, wheel/sdist inputs and import origins under the existing locked policy. Preserve the historical dependency finding; do not reapply a pin that is already present.

[#459](https://github.com/hungngodev/desk-robot-remix/issues/459)

### Q06 — Exercise the selected profile in every verifier

The selected XIAO profiles were absent from the common verifier and CI before #486. Audit declared environments, common verifier jobs, workflow compile steps, dependency checks and builder defaults as one set. Include profile-specific package inheritance, board identity and supported optional combinations.

**Closure:** Every declared supported environment has the intended verification path. A newly added environment missing from that path fails an inventory test. Preserve reference profiles deliberately.

### Q07 — Make errors and diagnostics truthful at the consumer

Apply the A04 and A05 distinctions across status, acquisition, action and evidence APIs. A missing Boolean must remain unknown or be rejected. A command request, successful transport, actuator output, sensor observation and physical result need distinct states where the product depends on that difference.

**Closure:** Failure and partial-completion cases cannot produce the same successful consumer claim as the real positive path. No additional state is needed where existing fields already express the distinction.

### Q08 — Use a single reviewable recovery record for local work

Historical snapshots, prepared fixes and current default code overlap. A filename hash is a starting point. Classify each behavior as equivalent, carried forward, combined, superseded, retained locally, or blocked.

**Closure:** Every accepted change has a current owner and evidence. Unrelated editor indexes, private files, recovered patches and generated dependencies stay outside the project diff. Use the current recovery inventory above. The original 349-pending-path observation belongs to its recorded morning snapshot.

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

## 12. Recorded earlier repair sequence and dependencies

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
2. Compare the register with the union of preserved historical IDs and the recorded current open snapshot. Require every open ID and preserve non-open historical rows.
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

## 16. Issue coverage register with recorded GitHub snapshot

Snapshot: 2026-12-07 07:27 EST; programme source baseline `ff2c7ed08529fc251567f50861495571de100be1`.
The register preserves all 425 earlier IDs and adds 410 newly indexed open IDs: **835 unique rows = 788 open + 47 historical/non-open**.
Historical/non-open means absent from the recorded open query; it does not create new closure evidence or qualify hardware.
The previous review-status text is retained. A primary stream and candidate W-unit guide investigation, not a claim that its report was reverified or fixed. Unmapped reports enter W-A03; link them to a specific owning unit after reading source and comments. No current open ID is omitted.

### Workstream counts

| Primary workstream | Recorded issues |
| --- | ---: |
| Body sensing and safety | 121 |
| Brain, voice and lifecycle | 211 |
| CAD and builder documents | 31 |
| CI and reproducibility | 38 |
| Head firmware and transport | 39 |
| Memory and privacy | 43 |
| Physical commissioning | 28 |
| Purchasing and hardware roles | 72 |
| Spatial, dock and motion | 78 |
| Test quality and contracts | 73 |
| Tracking and reconciliation | 101 |
| **Total** | **835** |

### Issue-by-issue disposition

| Issue | Original title | Primary workstream | Recorded review status | Current snapshot | Candidate work unit |
| --- | --- | --- | --- | --- | --- |
| [#19](https://github.com/hungngodev/desk-robot-remix/issues/19) | DRR-013 · Collect proof of same-feature use | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#24](https://github.com/hungngodev/desk-robot-remix/issues/24) | DRR-077 · Benchmark local detector candidates | Spatial, dock and motion | Indexed | Open | W-E04 |
| [#25](https://github.com/hungngodev/desk-robot-remix/issues/25) | DRR-087 · Resolve the exact protected 1S path | Purchasing and hardware roles | Indexed | Open | W-P04 |
| [#32](https://github.com/hungngodev/desk-robot-remix/issues/32) | DRR-079 · Verify target and hard-negative fixtures | Test quality and contracts | Indexed | Open | W-E04 |
| [#46](https://github.com/hungngodev/desk-robot-remix/issues/46) | DRR-014 · Verify the exact GY-530 carrier | Purchasing and hardware roles | Indexed | Open | W-P07 |
| [#47](https://github.com/hungngodev/desk-robot-remix/issues/47) | DRR-016 · Confirm the selected playback pair | Purchasing and hardware roles | Indexed | Open | W-P07 |
| [#72](https://github.com/hungngodev/desk-robot-remix/issues/72) | DRR-125 · Resolve the exact protected pack and connector | Purchasing and hardware roles | Indexed | Open | W-P04 |
| [#83](https://github.com/hungngodev/desk-robot-remix/issues/83) | DRR-020 · Compute landed cost and prior spend | Purchasing and hardware roles | Indexed | Open | W-P03 |
| [#94](https://github.com/hungngodev/desk-robot-remix/issues/94) | DRR-126 · Resolve the exact charger and temperature input | Purchasing and hardware roles | Indexed | Open | W-P05 |
| [#119](https://github.com/hungngodev/desk-robot-remix/issues/119) | DRR-078 · Pin the selected detector’s provenance | Spatial, dock and motion | Indexed | Open | W-E04 |
| [#131](https://github.com/hungngodev/desk-robot-remix/issues/131) | DRR-146 · Confirm stocked WROOM, OLED and positional servos | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#145](https://github.com/hungngodev/desk-robot-remix/issues/145) | DRR-166 · Verify the final print pack contents against actual measurements | Physical commissioning | Physical, sections 8/9/14 | Open | W-P09 |
| [#150](https://github.com/hungngodev/desk-robot-remix/issues/150) | DRR-171 · Resolve purchase role touch_electrodes | Purchasing and hardware roles | Indexed | Open | W-P06 |
| [#156](https://github.com/hungngodev/desk-robot-remix/issues/156) | DRR-178 · Resolve purchase role cap_power | Purchasing and hardware roles | Indexed | Open | W-P05 |
| [#157](https://github.com/hungngodev/desk-robot-remix/issues/157) | DRR-179 · Resolve purchase role switch_power | Purchasing and hardware roles | Indexed | Open | W-P05 |
| [#162](https://github.com/hungngodev/desk-robot-remix/issues/162) | DRR-184 · Resolve purchase role haptic_driver | Purchasing and hardware roles | Indexed | Open | W-P06 |
| [#169](https://github.com/hungngodev/desk-robot-remix/issues/169) | DRR-091 · Verify passive dock fit | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#170](https://github.com/hungngodev/desk-robot-remix/issues/170) | DRR-051 · Measure optical capture lag | Physical commissioning | Physical, sections 8/9/14 | Open | W-P12 |
| [#171](https://github.com/hungngodev/desk-robot-remix/issues/171) | DRR-090 · Prove independent cutoff under CPU stall | Physical commissioning | Physical, sections 8/9/14 | Open | W-P12 |
| [#172](https://github.com/hungngodev/desk-robot-remix/issues/172) | DRR-043 · Qualify fitted lift and jaw endpoints | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#174](https://github.com/hungngodev/desk-robot-remix/issues/174) | DRR-100 · Verify pack restraint and connector fit | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#175](https://github.com/hungngodev/desk-robot-remix/issues/175) | DRR-101 · Verify all eight optical paths and retention | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#176](https://github.com/hungngodev/desk-robot-remix/issues/176) | DRR-102 · Verify servo sweep and interference | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#177](https://github.com/hungngodev/desk-robot-remix/issues/177) | DRR-103 · Verify the speaker and microphone openings | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#178](https://github.com/hungngodev/desk-robot-remix/issues/178) | DRR-121 · Verify the exact complete delivered cart | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#179](https://github.com/hungngodev/desk-robot-remix/issues/179) | DRR-034 · Measure the swept stopping envelope | Physical commissioning | Physical, sections 8/9/14 | Open | W-P12 |
| [#180](https://github.com/hungngodev/desk-robot-remix/issues/180) | DRR-067 · Calibrate camera intrinsics per resolution | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#181](https://github.com/hungngodev/desk-robot-remix/issues/181) | DRR-069 · Verify tag identity and actual placement | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#182](https://github.com/hungngodev/desk-robot-remix/issues/182) | DRR-094 · Measure net charge and thermal faults | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#183](https://github.com/hungngodev/desk-robot-remix/issues/183) | DRR-108 · Walk the complete assembly and commissioning route | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#184](https://github.com/hungngodev/desk-robot-remix/issues/184) | DRR-142 · Qualify real fitted-head barge-in | Physical commissioning | Physical, sections 8/9/14 | Open | W-P12 |
| [#185](https://github.com/hungngodev/desk-robot-remix/issues/185) | DRR-065 · Measure concurrent Mac and Xiaozhi sessions | Physical commissioning | Physical, sections 8/9/14 | Open | W-P12 |
| [#186](https://github.com/hungngodev/desk-robot-remix/issues/186) | DRR-033 · Qualify mounted IMU pickup and put-down | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#187](https://github.com/hungngodev/desk-robot-remix/issues/187) | DRR-038 · Measure wheel radius and track width | Physical commissioning | Physical, sections 8/9/14 | Open | W-P12 |
| [#188](https://github.com/hungngodev/desk-robot-remix/issues/188) | DRR-054 · Qualify fitted OLED and deliberate touch | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#189](https://github.com/hungngodev/desk-robot-remix/issues/189) | DRR-044 · Qualify keys and wrapped candy separately | Physical commissioning | Physical, sections 8/9/14 | Open | W-P12 |
| [#190](https://github.com/hungngodev/desk-robot-remix/issues/190) | DRR-086 · Qualify re-anchor and moved-start returns | Physical commissioning | Physical, sections 8/9/14 | Open | W-P12 |
| [#191](https://github.com/hungngodev/desk-robot-remix/issues/191) | DRR-143 · Qualify dock approach before electrical tests | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#192](https://github.com/hungngodev/desk-robot-remix/issues/192) | DRR-120 · Trace physical acceptance to one assembly | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#193](https://github.com/hungngodev/desk-robot-remix/issues/193) | DRR-124 · Gate expansion on the complete first unit | Physical commissioning | Physical, sections 8/9/14 | Open | W-A03 |
| [#194](https://github.com/hungngodev/desk-robot-remix/issues/194) | DRR-150 · Qualify real five-pet stationary behavior | Physical commissioning | Physical, sections 8/9/14 | Open | W-P12 |
| [#200](https://github.com/hungngodev/desk-robot-remix/issues/200) | DRR-164 · Verify physical station controller and transport | Physical commissioning | Physical, sections 8/9/14 | Open | W-P12 |
| [#220](https://github.com/hungngodev/desk-robot-remix/issues/220) | DRX-2117 RFC: fitted-head AEC delay confidence and contiguous 600-second echo stability evidence | Physical commissioning | Physical, sections 8/9/14 | Open | W-P12 |
| [#233](https://github.com/hungngodev/desk-robot-remix/issues/233) | DRX-2201 RFC: end-to-end audible STOP deadline and per-hop latency evidence | Brain, voice and lifecycle | Finding A05 | Open | W-P12 |
| [#240](https://github.com/hungngodev/desk-robot-remix/issues/240) | Chat audit: November 30–December 1 findings and verification receipts | Tracking and reconciliation | Tracker | Open | W-A03 |
| [#265](https://github.com/hungngodev/desk-robot-remix/issues/265) | Batch 13 Audit & Research Ledger (DRX-2279..DRX-3014) | Tracking and reconciliation | Tracker | Open | W-A03 |
| [#266](https://github.com/hungngodev/desk-robot-remix/issues/266) | [DRX-2280] Wire async read lifecycle to live turn and P0 authority after fixing scheduler retirement | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#267](https://github.com/hungngodev/desk-robot-remix/issues/267) | [DRX-2279] Wire overlap arbitration and correlated STOP telemetry into live runtime | Brain, voice and lifecycle | Finding A05 | Open | W-A03 |
| [#268](https://github.com/hungngodev/desk-robot-remix/issues/268) | [DRX-2281] Wire orthogonal brain arbitration into live preemption boundaries and test mixed triggers | Test quality and contracts | Indexed | Open | W-A03 |
| [#269](https://github.com/hungngodev/desk-robot-remix/issues/269) | [DRX-2282] Wire abrupt-turn and consent retirement into proactive bid ownership | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#270](https://github.com/hungngodev/desk-robot-remix/issues/270) | [DRX-2283] Bind claim grants to actual acquisition and turn epochs at publication | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#271](https://github.com/hungngodev/desk-robot-remix/issues/271) | [DRX-2284] Preserve suspend-aware proactive receipt and turn epochs across wake and barge-in | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#272](https://github.com/hungngodev/desk-robot-remix/issues/272) | [DRX-2285] Consolidate concurrent cancellation ownership and bound provider stream teardown | Brain, voice and lifecycle | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#273](https://github.com/hungngodev/desk-robot-remix/issues/273) | [DRX-2286] Shopping guide assertions miss role, quantity, price and release-state mutations | Purchasing and hardware roles | Finding Q03/Q04 | Open | W-Q05 |
| [#274](https://github.com/hungngodev/desk-robot-remix/issues/274) | [DRX-2287] Strengthen brain arbitration tests against independent fence mutations and interleaved preemption | Test quality and contracts | Indexed | Open | W-A03 |
| [#276](https://github.com/hungngodev/desk-robot-remix/issues/276) | [DRX-2288] Preserve consecutive read-to-clear MPU6050 low-g receipts | Body sensing and safety | Indexed | Open | W-A03 |
| [#277](https://github.com/hungngodev/desk-robot-remix/issues/277) | [DRX-2289] Require explicit drivetrain selection or stepper-first header default | Body sensing and safety | Indexed | Open | W-C05 |
| [#278](https://github.com/hungngodev/desk-robot-remix/issues/278) | [DRX-2290] Fail closed on procurement CI pipeline failures and migrate stale release source authority | CI and reproducibility | Indexed | Open | W-Q07 |
| [#279](https://github.com/hungngodev/desk-robot-remix/issues/279) | [DRX-2291] Distinguish provisional battery fit coupon from final CAD cavity and release CLI from review | CAD and builder documents | Indexed | Open | W-A03 |
| [#280](https://github.com/hungngodev/desk-robot-remix/issues/280) | [DRX-2292] configure.py can publish inconsistent listener and advertised WebSocket ports | CI and reproducibility | Indexed | Open | W-Q06 |
| [#281](https://github.com/hungngodev/desk-robot-remix/issues/281) | [DRX-2293] Wire scoped proactive bid outcomes and evidence grants into PetController | Brain, voice and lifecycle | Closed on GitHub; Finding B02 | Historical/non-open; consult issue | W-A03 |
| [#282](https://github.com/hungngodev/desk-robot-remix/issues/282) | [DRX-2294] Bind extended proactive receipts to source freshness and consent through speech | Brain, voice and lifecycle | Closed on GitHub; Finding B03 | Historical/non-open; consult issue | W-A03 |
| [#283](https://github.com/hungngodev/desk-robot-remix/issues/283) | [DRX-2297] Bound proactive penalty state and isolate evidence snapshots under burst load | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#284](https://github.com/hungngodev/desk-robot-remix/issues/284) | [DRX-2300] Assert proactive receipt contents and interleaved cancellation at real publication boundaries | Test quality and contracts | Indexed | Open | W-A03 |
| [#285](https://github.com/hungngodev/desk-robot-remix/issues/285) | [DRX-2301] Strengthen duplex mutation oracles at real speech, privacy and STOP boundaries | Test quality and contracts | Indexed | Open | W-A03 |
| [#286](https://github.com/hungngodev/desk-robot-remix/issues/286) | [DRX-2302] MPU6050 read-to-clear low-g evidence can be undercounted across consecutive polls | Body sensing and safety | Indexed | Open | W-A03 |
| [#287](https://github.com/hungngodev/desk-robot-remix/issues/287) | [DRX-2304] Reject ambiguous lift calibration inputs and lock the example readiness contract | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#288](https://github.com/hungngodev/desk-robot-remix/issues/288) | [DRX-2305] PLAN Stage 1/3 lacks canonical Fusion measurement and independent stepper cutoff gates | CAD and builder documents | Indexed | Open | W-A03 |
| [#289](https://github.com/hungngodev/desk-robot-remix/issues/289) | [DRX-2306] Existing Xiaozhi overlay refresh lacks recovery after write failure | Head firmware and transport | Indexed | Open | W-Q06 |
| [#290](https://github.com/hungngodev/desk-robot-remix/issues/290) | [DRX-2307] Brain orchestration RFC: authoritative statechart regions and scoped resource retirement | Brain, voice and lifecycle | Indexed | Open | W-Q02 |
| [#291](https://github.com/hungngodev/desk-robot-remix/issues/291) | [DRX-2308] Revalidate live receptivity at P3 delivery and define consent-scoped interruptibility | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#292](https://github.com/hungngodev/desk-robot-remix/issues/292) | [DRX-2309] Extract pure backoff metadata parsing and qualitative claim predicates | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#293](https://github.com/hungngodev/desk-robot-remix/issues/293) | [DRX-2310] Overlap deadline releases P3 before resolution; native caller ignores classification | Brain, voice and lifecycle | Finding A06 | Open | W-A03 |
| [#294](https://github.com/hungngodev/desk-robot-remix/issues/294) | [DRX-2313] Touch burst overflow bypasses protected attention eviction and leaks timestamp metadata | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#295](https://github.com/hungngodev/desk-robot-remix/issues/295) | [DRX-2315] Complete active shopping identity mutation matrix and projection contract coverage | Purchasing and hardware roles | Finding Q04 | Open | W-Q05 |
| [#296](https://github.com/hungngodev/desk-robot-remix/issues/296) | [DRX-2316] Separate MAX17048 register-read freshness from physical conversion freshness before motor recovery | Body sensing and safety | Indexed | Open | W-A03 |
| [#297](https://github.com/hungngodev/desk-robot-remix/issues/297) | [DRX-2319] Clarify SparkFun mux dimensional datums and verify CAD envelope parity | CAD and builder documents | Indexed | Open | W-A03 |
| [#298](https://github.com/hungngodev/desk-robot-remix/issues/298) | [DRX-2320] Launcher preflight needs executable failure-path contract coverage | CI and reproducibility | Indexed | Open | W-A03 |
| [#299](https://github.com/hungngodev/desk-robot-remix/issues/299) | [DRX-2321] Preserve pickup and barge-in audio continuity across speaker cleanup and pre-roll overflow | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#300](https://github.com/hungngodev/desk-robot-remix/issues/300) | [DRX-2323] Fence mic pre-roll acquisition and overlap callbacks against retired epochs | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#301](https://github.com/hungngodev/desk-robot-remix/issues/301) | [DRX-2327] Close strict head drain receipt mismatch and fence wake/barge speaker handoff | Head firmware and transport | Indexed | Open | W-A03 |
| [#302](https://github.com/hungngodev/desk-robot-remix/issues/302) | [DRX-2328] Strengthen conversation mutation oracles for lease waits, head receipts and real VAD interleavings | Test quality and contracts | Indexed | Open | W-A03 |
| [#303](https://github.com/hungngodev/desk-robot-remix/issues/303) | [DRX-2329] Cover real Runtime.close repeated cancellation at the API lifespan seam | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#304](https://github.com/hungngodev/desk-robot-remix/issues/304) | [DRX-2330] Fence yaw continuity on missed low-g evidence and expired acquisition lifetime | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#305](https://github.com/hungngodev/desk-robot-remix/issues/305) | [DRX-2333] Specify selected 5V stepper fit datums and independent cutoff gate in Fusion assembly guide | CAD and builder documents | Indexed | Open | W-A03 |
| [#306](https://github.com/hungngodev/desk-robot-remix/issues/306) | [DRX-2334] Bound passive dock IR observation across head-lock wait and adapter cancellation | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#307](https://github.com/hungngodev/desk-robot-remix/issues/307) | [DRX-2336] Scope semantic claim versions and atomically consolidate evidence before voice recall | Memory and privacy | Indexed | Open | W-A03 |
| [#308](https://github.com/hungngodev/desk-robot-remix/issues/308) | [DRX-2340] Isolate VAD preemption from optional attention failures and retain uncertain lease recovery | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#309](https://github.com/hungngodev/desk-robot-remix/issues/309) | [DRX-2342] Strengthen memory route mutation oracles and required-write interleaving coverage | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#310](https://github.com/hungngodev/desk-robot-remix/issues/310) | [DRX-2343] Strengthen readonly planner interleaving tests with production callback parity and bounded failure recovery | Test quality and contracts | Indexed | Open | W-A03 |
| [#311](https://github.com/hungngodev/desk-robot-remix/issues/311) | [DRX-2345] Centralize ToF driver cache expiry and controller freshness boundaries | Body sensing and safety | Indexed | Open | W-A03 |
| [#312](https://github.com/hungngodev/desk-robot-remix/issues/312) | [DRX-2348] Failed runtime shutdown permits replacement while prior cleanup is still pending | Brain, voice and lifecycle | Integrated #1107 merge fb55bdb8; 144 local tests and six exact-head checks | Historical/non-open; merged #1107 | W-B01 |
| [#313](https://github.com/hungngodev/desk-robot-remix/issues/313) | [DRX-2349] Bind native speech receipts and attention mutations to the authoritative scoped turn lease | Test quality and contracts | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#314](https://github.com/hungngodev/desk-robot-remix/issues/314) | [DRX-2350] Add bounded visual-first proactive bid escalation without blocking the speech floor | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#315](https://github.com/hungngodev/desk-robot-remix/issues/315) | [DRX-2354] Fence body receipt epochs across pickup, touch burst, putdown and immediate VAD | Body sensing and safety | Indexed | Open | W-A03 |
| [#316](https://github.com/hungngodev/desk-robot-remix/issues/316) | [DRX-2355] Preserve consumed touch burst when proactive speaker cancellation times out | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#317](https://github.com/hungngodev/desk-robot-remix/issues/317) | [DRX-2356] Strengthen spatial pose response and interleaved memory regression assertions | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#318](https://github.com/hungngodev/desk-robot-remix/issues/318) | [DRX-2357] Attention test coverage gaps in authenticated VAD provenance, owner fencing, and cancellation teardown | Test quality and contracts | Indexed | Open | W-A03 |
| [#319](https://github.com/hungngodev/desk-robot-remix/issues/319) | [DRX-2358] Bound UART reply serialization and reject empty payloads | Head firmware and transport | Indexed | Open | W-A03 |
| [#320](https://github.com/hungngodev/desk-robot-remix/issues/320) | [DRX-2361] Rounded CAD concept and product definition retain superseded procurement and sensor assumptions | CAD and builder documents | Finding P01 | Open | W-Q05 |
| [#321](https://github.com/hungngodev/desk-robot-remix/issues/321) | [DRX-2362] Validate robot status response before admitting telemetry receipts | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#322](https://github.com/hungngodev/desk-robot-remix/issues/322) | [DRX-2364] Pre-roll overflow and variable frame capacity can silently truncate barge-in audio | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#323](https://github.com/hungngodev/desk-robot-remix/issues/323) | [DRX-2367] Extract proactive memory receipt payload from consent-fenced IO (RFC) | Memory and privacy | Indexed | Open | W-A03 |
| [#324](https://github.com/hungngodev/desk-robot-remix/issues/324) | [DRX-2369] Touch receipt loses suspend clock and turn fence across pickup/putdown awaits | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#325](https://github.com/hungngodev/desk-robot-remix/issues/325) | [DRX-2370] Preserve original ASR sleep-clock provenance in delayed pickup reconciliation and strengthen lift tests | Test quality and contracts | Indexed | Open | W-A03 |
| [#326](https://github.com/hungngodev/desk-robot-remix/issues/326) | [DRX-2371] Add independent reset high-water and generation mutation witnesses | Test quality and contracts | Indexed | Open | W-A03 |
| [#327](https://github.com/hungngodev/desk-robot-remix/issues/327) | [DRX-2373] Retire latched INA226 conversion-ready evidence across shared accessory bus faults | Body sensing and safety | Indexed | Open | W-C07 |
| [#328](https://github.com/hungngodev/desk-robot-remix/issues/328) | [DRX-2372] Recover CliffGuard acquisition after a silent lane exceeds the uint32 half-range | Body sensing and safety | Indexed | Open | W-A03 |
| [#329](https://github.com/hungngodev/desk-robot-remix/issues/329) | [DRX-2374] Make CLI default robot template stepper-first and pin disarmed example contract | Body sensing and safety | Indexed | Open | W-A03 |
| [#330](https://github.com/hungngodev/desk-robot-remix/issues/330) | [DRX-2376] Reject targetless navigation before voice deferral consumes a permit | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#331](https://github.com/hungngodev/desk-robot-remix/issues/331) | [DRX-2377] Retire pre-start cancelled tool leases and verify end-to-end obsolete-result fences | Brain, voice and lifecycle | Partial/current check B04/B05 | Open | W-A03 |
| [#332](https://github.com/hungngodev/desk-robot-remix/issues/332) | [DRX-2378] Fence abrupt user corrections from reservation entry through recall and speech | Memory and privacy | Indexed | Open | W-A03 |
| [#333](https://github.com/hungngodev/desk-robot-remix/issues/333) | [DRX-2379] Fix pre-entry tool cancellation and factory-failure capacity leaks; verify cross-owner P0 fence | Brain, voice and lifecycle | Indexed | Open | W-B02 |
| [#334](https://github.com/hungngodev/desk-robot-remix/issues/334) | [DRX-2380] Retire pre-start cancelled tool leases and fence abrupt consent/turn changes | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#335](https://github.com/hungngodev/desk-robot-remix/issues/335) | [DRX-2382] Fence rapid quiet/focus ABA transitions with monotonic revisions and chaos regressions | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#336](https://github.com/hungngodev/desk-robot-remix/issues/336) | [DRX-2383] Bound handling boot high-water retention across pet restarts and cover burst overflow | Memory and privacy | Indexed | Open | W-A03 |
| [#337](https://github.com/hungngodev/desk-robot-remix/issues/337) | [DRX-2384] Independently test resumption consent grants, exact expiry boundaries and provenance | Test quality and contracts | Indexed | Open | W-A03 |
| [#338](https://github.com/hungngodev/desk-robot-remix/issues/338) | [DRX-2390] Preserve auxiliary acquisition replay fences across invalid samples | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#339](https://github.com/hungngodev/desk-robot-remix/issues/339) | [DRX-2391] RFC: deterministic utility arbitration among eligible P3 speech candidates | Brain, voice and lifecycle | Closed on GitHub; Finding B02 | Historical/non-open; consult issue | W-A03 |
| [#340](https://github.com/hungngodev/desk-robot-remix/issues/340) | [DRX-2392] Wire verified proactive bid outcomes and restart-safe exponential backoff | Brain, voice and lifecycle | Closed on GitHub; Finding B02 | Historical/non-open; consult issue | W-A03 |
| [#341](https://github.com/hungngodev/desk-robot-remix/issues/341) | [DRX-2399] Strengthen PCM format, packet pacing and camera receipt mutation witnesses | Test quality and contracts | Indexed | Open | W-A03 |
| [#342](https://github.com/hungngodev/desk-robot-remix/issues/342) | [DRX-2404] Persist monotonic calibration expiry and reject singular projection domains | Spatial, dock and motion | Indexed | Open | W-D08 |
| [#343](https://github.com/hungngodev/desk-robot-remix/issues/343) | [DRX-2405] Explicit wake edge and stale work fencing across Sense face HSM and Mac turn arbitration | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#344](https://github.com/hungngodev/desk-robot-remix/issues/344) | [DRX-2408] Prioritize host touch and bumper safety revocation before optional body persistence | Body sensing and safety | Indexed | Open | W-B02 |
| [#345](https://github.com/hungngodev/desk-robot-remix/issues/345) | [DRX-2409] Fence social decision consent and reject stale sound receipts before memory admission | Memory and privacy | Indexed | Open | W-A03 |
| [#346](https://github.com/hungngodev/desk-robot-remix/issues/346) | [DRX-2410] Preserve cancellation and surface unconfirmed speaker lease retirement across pickup chaos | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#347](https://github.com/hungngodev/desk-robot-remix/issues/347) | [DRX-2412] Cover generation-only fanout mutants, cancellation and post-edit write attempts | Memory and privacy | Indexed | Open | W-A03 |
| [#348](https://github.com/hungngodev/desk-robot-remix/issues/348) | [DRX-2413] Strengthen ambient freshness mutation and overlapping turn coverage | Test quality and contracts | Indexed | Open | W-A03 |
| [#349](https://github.com/hungngodev/desk-robot-remix/issues/349) | [DRX-2414] CAP1188 poll admits noise-invalid and reset-default touch evidence | Body sensing and safety | Indexed | Open | W-A03 |
| [#350](https://github.com/hungngodev/desk-robot-remix/issues/350) | [DRX-2418] Bind hardware CLI requests to hardware runtime mode | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#351](https://github.com/hungngodev/desk-robot-remix/issues/351) | [DRX-2419] Preserve semantic read-only planner capacity and enforce closed JSON intent envelopes | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#352](https://github.com/hungngodev/desk-robot-remix/issues/352) | [DRX-2420] Preserve SQLite writer leases across MemoryStore file validation and qualify WAL contention | Memory and privacy | Indexed | Open | W-A03 |
| [#353](https://github.com/hungngodev/desk-robot-remix/issues/353) | [DRX-2421] Carry original visual preemption epoch through buffered candidates and P3 speech delivery | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#354](https://github.com/hungngodev/desk-robot-remix/issues/354) | [DRX-2422] Fence unrelated proactive speech against live jobs and ground physical action claims | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#355](https://github.com/hungngodev/desk-robot-remix/issues/355) | [DRX-2423] Retain proactive head read ownership until actual retirement and fence receipt commits | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#356](https://github.com/hungngodev/desk-robot-remix/issues/356) | [DRX-2425] Bound retired visual HTTP tool ownership across repeated barge-in and prove server teardown | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#357](https://github.com/hungngodev/desk-robot-remix/issues/357) | [DRX-2426] Missing independent false-VAD and actuator subgate mutation assertions in acoustic trial tests | Test quality and contracts | Indexed | Open | W-A03 |
| [#358](https://github.com/hungngodev/desk-robot-remix/issues/358) | [DRX-2427] Strengthen consent and memory test oracles at real speech, migration and regrant boundaries | Memory and privacy | Indexed | Open | W-A03 |
| [#359](https://github.com/hungngodev/desk-robot-remix/issues/359) | [DRX-2430] Require complete polling coverage for audio benchmark CLI success | Test quality and contracts | Indexed | Open | W-A03 |
| [#360](https://github.com/hungngodev/desk-robot-remix/issues/360) | [DRX-2433] RFC: Incrementally separate PetController policy decisions from async IO | Brain, voice and lifecycle | Indexed | Open | W-Q01 |
| [#361](https://github.com/hungngodev/desk-robot-remix/issues/361) | [DRX-2434] Freeze visual episode provenance across deferred speech and bound recurring nuisance suppression | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#362](https://github.com/hungngodev/desk-robot-remix/issues/362) | [DRX-2435] Drain the latest fleet cooldown snapshot before PetController shutdown | Test quality and contracts | Indexed | Open | W-A03 |
| [#363](https://github.com/hungngodev/desk-robot-remix/issues/363) | [DRX-2437] Decouple external speaker STOP from blocked native peer invalidation | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#364](https://github.com/hungngodev/desk-robot-remix/issues/364) | [DRX-2438] Bound barge-in send-lock retirement without blocking fresh audio admission | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#365](https://github.com/hungngodev/desk-robot-remix/issues/365) | [DRX-2439] Close suspend-aware visual receipt and queued deadline gaps across Xiaozhi and Mac | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#366](https://github.com/hungngodev/desk-robot-remix/issues/366) | [DRX-2440] Strengthen battery voice receipt mutation and interleaving coverage | Test quality and contracts | Indexed | Open | W-A03 |
| [#367](https://github.com/hungngodev/desk-robot-remix/issues/367) | [DRX-2441] Exercise actual deferred battery dock dispatch and kill battery trigger mutants | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#368](https://github.com/hungngodev/desk-robot-remix/issues/368) | [DRX-2442] Define framed STOP/HALT receipt overflow semantics on head UART | Head firmware and transport | Indexed | Open | W-A03 |
| [#369](https://github.com/hungngodev/desk-robot-remix/issues/369) | [DRX-2443] Haptic motion recovery is anchored to pre-I2C timestamps instead of verified edge completion | Body sensing and safety | Indexed | Open | W-A03 |
| [#370](https://github.com/hungngodev/desk-robot-remix/issues/370) | [DRX-2445] Route archival SMARS README to the selected stepper CAD and BOM | CAD and builder documents | Indexed | Open | W-Q05 |
| [#371](https://github.com/hungngodev/desk-robot-remix/issues/371) | [DRX-2447] Make semantic withdrawal and topic replacement revoke obsolete turn work | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#372](https://github.com/hungngodev/desk-robot-remix/issues/372) | [DRX-2448] Finalize retiring native playback generations and reconcile model history after barge-in | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#373](https://github.com/hungngodev/desk-robot-remix/issues/373) | [DRX-2449] Reject nullable quiet authorization and fence queued native media across consent epochs | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#374](https://github.com/hungngodev/desk-robot-remix/issues/374) | [DRX-2450] Fence native microphone commit and TTS control continuations after preemption | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#375](https://github.com/hungngodev/desk-robot-remix/issues/375) | [DRX-2451] Native proactive speaker can preempt direct peer replies; shared initiative admission gap | Brain, voice and lifecycle | Closed on GitHub; Finding B01 | Historical/non-open; consult issue | W-A03 |
| [#376](https://github.com/hungngodev/desk-robot-remix/issues/376) | [DRX-2454] Strengthen audio benchmark mutation oracles, receipt parity and cancellation timing | Test quality and contracts | Indexed | Open | W-A03 |
| [#377](https://github.com/hungngodev/desk-robot-remix/issues/377) | [DRX-2455] Strengthen audio bench exception boundary with deterministic recovery and cancellation regressions | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#378](https://github.com/hungngodev/desk-robot-remix/issues/378) | [DRX-2460] Fence dock dwell continuity on failed reads, robot identity and clock faults | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#379](https://github.com/hungngodev/desk-robot-remix/issues/379) | [DRX-2461] Extend signed power/status/aux receipt turn-fence and combined-context validation | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#380](https://github.com/hungngodev/desk-robot-remix/issues/380) | [DRX-2462] Preserve explicit memory admission, coalesced receipt identity and shutdown ownership | Memory and privacy | Indexed | Open | W-A03 |
| [#381](https://github.com/hungngodev/desk-robot-remix/issues/381) | [DRX-2463] Native Omni tool scheduler can retain cancelled queued leases and outlive retirement timeout | Brain, voice and lifecycle | Closed on GitHub; Partial/current check B04/B05 | Historical/non-open; consult issue | W-A03 |
| [#382](https://github.com/hungngodev/desk-robot-remix/issues/382) | [DRX-2464] Define atomic transcript admission under native Omni queue pressure and explicit shutdown ownership | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#383](https://github.com/hungngodev/desk-robot-remix/issues/383) | [DRX-2466] Carry visual consent and question provenance through final legacy dialogue admission | Brain, voice and lifecycle | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#384](https://github.com/hungngodev/desk-robot-remix/issues/384) | [DRX-2468] Strengthen room bench callback authority and deadline mutation coverage | Test quality and contracts | Indexed | Open | W-A03 |
| [#385](https://github.com/hungngodev/desk-robot-remix/issues/385) | [DRX-2469] Jaw force policy source assertions accept inactive firmware wiring | Test quality and contracts | Indexed | Open | W-A03 |
| [#386](https://github.com/hungngodev/desk-robot-remix/issues/386) | [DRX-2474] Passive dock IR status omits transport age from freshness validation | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#387](https://github.com/hungngodev/desk-robot-remix/issues/387) | [DRX-2475] Bound shared direct and proactive VLM retirement capacity; isolate P1 admission from STOP ACK | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#388](https://github.com/hungngodev/desk-robot-remix/issues/388) | [DRX-2476] Context-aware proactive novelty: paraphrase suppression, fresh facts, and bounded utterance history | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#389](https://github.com/hungngodev/desk-robot-remix/issues/389) | [DRX-2477] Preserve sensor wake generation across in-flight JPEG commits and bind fault detail to its receipt | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#390](https://github.com/hungngodev/desk-robot-remix/issues/390) | [DRX-2478] Fence stale speech sampler cleanup across question pivots, consent changes and close | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#391](https://github.com/hungngodev/desk-robot-remix/issues/391) | [DRX-2479] Fence retired snapshot acquisition and final live JPEG delivery with original turn ownership | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#392](https://github.com/hungngodev/desk-robot-remix/issues/392) | [DRX-2480] Human barge-in can bypass urgent head flush on optional native adapter failure | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#393](https://github.com/hungngodev/desk-robot-remix/issues/393) | [DRX-2481] Exercise real Xiaozhi look cancellation, VAD reask and late VLM receipt across the signed ASGI boundary | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#394](https://github.com/hungngodev/desk-robot-remix/issues/394) | [DRX-2482] Strengthen brain context mutation oracles and proactive tool signature coverage | Test quality and contracts | Indexed | Open | W-A03 |
| [#395](https://github.com/hungngodev/desk-robot-remix/issues/395) | [DRX-2483] Freeze brain context identifier test clock and strengthen validation mutation oracles | Test quality and contracts | Indexed | Open | W-A03 |
| [#396](https://github.com/hungngodev/desk-robot-remix/issues/396) | [DRX-2486] Head build accepts dirty SDK and rewritten component lock; align CLI and CI receipts | Brain, voice and lifecycle | Indexed | Open | W-Q07 |
| [#397](https://github.com/hungngodev/desk-robot-remix/issues/397) | [DRX-2488] Make dock detector warmup readiness observable and cover exact IPC boundaries | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#398](https://github.com/hungngodev/desk-robot-remix/issues/398) | [DRX-2489] Preserve host high-water and delayed handling ASR provenance across out-of-order callbacks | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#399](https://github.com/hungngodev/desk-robot-remix/issues/399) | [DRX-2491] Align proactive frame wake watermark with quiet-epoch admission to avoid repeated false wakeups | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#400](https://github.com/hungngodev/desk-robot-remix/issues/400) | [DRX-2492] Source-only turn invalidation does not promptly cancel in-flight visual tool | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#401](https://github.com/hungngodev/desk-robot-remix/issues/401) | [DRX-2493] Retire completed native JPEG futures and room consent listeners after camera shutdown | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#402](https://github.com/hungngodev/desk-robot-remix/issues/402) | [DRX-2494] Bind room observations to their original acquisition consent epoch before callback handoff | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#403](https://github.com/hungngodev/desk-robot-remix/issues/403) | [DRX-2495] Prevent repeated voice cancellation from interrupting owned teardown during room and memory overlap | Memory and privacy | Indexed | Open | W-A03 |
| [#404](https://github.com/hungngodev/desk-robot-remix/issues/404) | [DRX-2496] Close independent attention-guard mutation gaps in brain context refactor tests | Test quality and contracts | Indexed | Open | W-A03 |
| [#405](https://github.com/hungngodev/desk-robot-remix/issues/405) | [DRX-2497] Exercise real core-memory edits across active dialogue and stale recall publication | Memory and privacy | Indexed | Open | W-A03 |
| [#406](https://github.com/hungngodev/desk-robot-remix/issues/406) | [DRX-2498] Strengthen cliff test oracles at replacement expiry, half-range ordering and masked lane expiry | Test quality and contracts | Indexed | Open | W-A03 |
| [#407](https://github.com/hungngodev/desk-robot-remix/issues/407) | [DRX-2500] Define dock camera CLI failure and publication receipt contract | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#408](https://github.com/hungngodev/desk-robot-remix/issues/408) | [DRX-2502] Align dock approach progress metric with chassis stop-origin assessment | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#409](https://github.com/hungngodev/desk-robot-remix/issues/409) | [DRX-2503] Qualify shared tool receipt authorization and adapter integration contract | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#410](https://github.com/hungngodev/desk-robot-remix/issues/410) | [DRX-2504] Preserve topical evidence and distinguish no-hit recall; benchmark hybrid memory ranking | Memory and privacy | Indexed | Open | W-E04 |
| [#411](https://github.com/hungngodev/desk-robot-remix/issues/411) | [DRX-2505] Extract pure camera admission and event selection policies without changing ownership | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#412](https://github.com/hungngodev/desk-robot-remix/issues/412) | [DRX-2506] Exercise mixed trigger preemption and bound proactive STOP ownership | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#413](https://github.com/hungngodev/desk-robot-remix/issues/413) | [DRX-2507] Revalidate conversation ownership at final session exit and preserve interrupted cleanup | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#414](https://github.com/hungngodev/desk-robot-remix/issues/414) | [DRX-2509] Room station evidence and USB deadlines remain fresh across macOS suspend | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#415](https://github.com/hungngodev/desk-robot-remix/issues/415) | [DRX-2510] Strengthen retrieval test oracles and deterministic trigger interleavings | Test quality and contracts | Indexed | Open | W-A03 |
| [#416](https://github.com/hungngodev/desk-robot-remix/issues/416) | [DRX-2511] Calibration threshold tests do not distinguish a fitted result from constant defaults | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#417](https://github.com/hungngodev/desk-robot-remix/issues/417) | [DRX-2514] Handling calibration CLI lacks end-to-end output and exit contract coverage | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#419](https://github.com/hungngodev/desk-robot-remix/issues/419) | [DRX-2516] Enforce positive dock receipt work budget after awaited camera identity check | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#420](https://github.com/hungngodev/desk-robot-remix/issues/420) | [DRX-2517] Qualify shared logical intent ownership across Ollama and native duplex planners | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#421](https://github.com/hungngodev/desk-robot-remix/issues/421) | [DRX-2518] Scope proactive spoken claims to actual sensor receipts and gate native audio | Brain, voice and lifecycle | Closed on GitHub; Finding B03 | Historical/non-open; consult issue | W-A03 |
| [#422](https://github.com/hungngodev/desk-robot-remix/issues/422) | [DRX-2524] Prove camera consent grant forwarding and late-stage action fences with mutation-sensitive tests | Test quality and contracts | Indexed | Open | W-A03 |
| [#423](https://github.com/hungngodev/desk-robot-remix/issues/423) | [DRX-2525] Camera/audio window tests mask independent codec counter mutations and rely on wall-clock scheduling | Test quality and contracts | Indexed | Open | W-A03 |
| [#424](https://github.com/hungngodev/desk-robot-remix/issues/424) | [DRX-2528] Bind jaw FSR candidate geometry to the sampled robot before manual capture | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#425](https://github.com/hungngodev/desk-robot-remix/issues/425) | [DRX-2526] Yaw capture tests miss three timestamp and low-g provenance mutations | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#426](https://github.com/hungngodev/desk-robot-remix/issues/426) | [DRX-2530] Hold docking decisions when plausible planar tag poses disagree at approach boundaries | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#427](https://github.com/hungngodev/desk-robot-remix/issues/427) | [DRX-2531] RFC: separate anonymous room arrivals from active voice and tool ownership | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#428](https://github.com/hungngodev/desk-robot-remix/issues/428) | [DRX-2532] Scope native Opus encoder state to decoder reset and test pacing discontinuities | Head firmware and transport | Indexed | Open | W-A03 |
| [#429](https://github.com/hungngodev/desk-robot-remix/issues/429) | [DRX-2533] Own and bound in-flight group memory reads across cancellation and shutdown | Memory and privacy | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#430](https://github.com/hungngodev/desk-robot-remix/issues/430) | [DRX-2534] Extract pure conversation prompt and receipt helpers without moving async ownership | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#433](https://github.com/hungngodev/desk-robot-remix/issues/433) | [DRX-3019] Charge IMU receipt latency once and admit touch edges before optional persistence | Body sensing and safety | Indexed | Open | W-A03 |
| [#434](https://github.com/hungngodev/desk-robot-remix/issues/434) | [DRX-3020] Preserve suspend-inclusive acquisition and human-turn fences for delayed touch bids | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#435](https://github.com/hungngodev/desk-robot-remix/issues/435) | [DRX-3022] Neutralize all eight stepper phase GPIOs in the isolated servo centering fixture | Body sensing and safety | Indexed | Open | W-A03 |
| [#436](https://github.com/hungngodev/desk-robot-remix/issues/436) | [DRX-3024] Propagate CAP1188 and PulsePad mux integrity faults to the existing cliff safety latch | Body sensing and safety | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#437](https://github.com/hungngodev/desk-robot-remix/issues/437) | [DRX-3025] Model TCA9548A last-byte semantics and uncertain STOP completion in shared Wire fake | Body sensing and safety | Indexed | Open | W-A03 |
| [#438](https://github.com/hungngodev/desk-robot-remix/issues/438) | [P2] Keep optional OLED unpublished until LVGL registration is ready | Head firmware and transport | Indexed | Open | W-A03 |
| [#439](https://github.com/hungngodev/desk-robot-remix/issues/439) | [DRX-3029] Reject coerced camera geometry scalars in copied calibration examples | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#440](https://github.com/hungngodev/desk-robot-remix/issues/440) | [DRX-3036] Preserve scheduled bid clock/turn provenance and actively expire group awaits after Mac wake | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#441](https://github.com/hungngodev/desk-robot-remix/issues/441) | [DRX-3037] Guard servo pulse configuration and distinguish LEDC output failure from applied-state receipts | Body sensing and safety | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#442](https://github.com/hungngodev/desk-robot-remix/issues/442) | [DRX-3039] Require cumulative VL53L0X startup transport integrity before boot-health admission | Body sensing and safety | Indexed | Open | W-A03 |
| [#443](https://github.com/hungngodev/desk-robot-remix/issues/443) | [DRX-3040] Cover VL53L0X result-stage timeout separately from readiness and pin Wire fake HAL semantics | Body sensing and safety | Indexed | Open | W-A03 |
| [#444](https://github.com/hungngodev/desk-robot-remix/issues/444) | [DRX-3041] Pin simulation calibration and reconcile synthetic servo endpoint semantics | Body sensing and safety | Indexed | Open | W-A03 |
| [#445](https://github.com/hungngodev/desk-robot-remix/issues/445) | [DRX-3042] Align generic fleet personality profiles with full hardware configuration and guard template parity | Test quality and contracts | Indexed | Open | W-A03 |
| [#446](https://github.com/hungngodev/desk-robot-remix/issues/446) | [DRX-3043] Expose independent peer memory fanout consent in the hardware fleet template | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#447](https://github.com/hungngodev/desk-robot-remix/issues/447) | [DRX-3044] Isolate simulated fleet SQLite memory from physical pet memory and repair demo fixture isolation | Body sensing and safety | Indexed | Open | W-A03 |
| [#449](https://github.com/hungngodev/desk-robot-remix/issues/449) | [DRX-3049] Recover HandlingGate after a suspend-spanning uint32 IMU rollover outside the narrow wrap window | Body sensing and safety | Indexed | Open | W-A03 |
| [#450](https://github.com/hungngodev/desk-robot-remix/issues/450) | [DRX-3050] Split touch burst context across Mac suspend and retain original clock pairs through bounce storms | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#452](https://github.com/hungngodev/desk-robot-remix/issues/452) | [DRX-3052] Make ToF configured wait-budget assertions nonwrapping and reject zero call counts | Body sensing and safety | Indexed | Open | W-A03 |
| [#453](https://github.com/hungngodev/desk-robot-remix/issues/453) | [DRX-3053] Enforce exact C++11/C++17 ToF host parity and cover retained five-lane configuration | Body sensing and safety | Indexed | Open | W-A03 |
| [#454](https://github.com/hungngodev/desk-robot-remix/issues/454) | [DRX-3054] Validate AS5600 raw register integrity before renewing angle acquisition provenance | Body sensing and safety | Closed on GitHub; Finding A14 | Historical/non-open; consult issue | W-A03 |
| [#455](https://github.com/hungngodev/desk-robot-remix/issues/455) | [DRX-3055] Preserve accepted MAX17048 payload on rejected register pairs and enforce accessory host parity | Body sensing and safety | Indexed | Open | W-A03 |
| [#456](https://github.com/hungngodev/desk-robot-remix/issues/456) | [DRX-3056] Preserve private pet memory continuity across starter and fleet hardware templates | Memory and privacy | Indexed | Open | W-A03 |
| [#457](https://github.com/hungngodev/desk-robot-remix/issues/457) | [DRX-3057] Make simulation demo exit nonzero on failed or cancelled pickup | Body sensing and safety | Indexed | Open | W-A03 |
| [#458](https://github.com/hungngodev/desk-robot-remix/issues/458) | [DRX-3058] Validate selected Xiaozhi provider mappings before publishing the local voice configuration | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#459](https://github.com/hungngodev/desk-robot-remix/issues/459) | [DRX-3059] Constrain isolated Hatchling build dependencies independently of the runtime lock | CI and reproducibility | Closed on GitHub; Finding Q05 | Historical/non-open; consult issue | W-A03 |
| [#461](https://github.com/hungngodev/desk-robot-remix/issues/461) | [DRX-3065] Fence pending proactive utterance memory publication across wake, barge-in and consent revision | Memory and privacy | Closed on GitHub; Partial/current check B04/B05 | Historical/non-open; consult issue | W-A03 |
| [#462](https://github.com/hungngodev/desk-robot-remix/issues/462) | [DRX-3067] Retry initial PN532 probe after transient NACK without requiring consent toggle | Body sensing and safety | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#463](https://github.com/hungngodev/desk-robot-remix/issues/463) | [DRX-3068] Exercise INA226 math-overflow rejection through the shared Wire host fake | Body sensing and safety | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#464](https://github.com/hungngodev/desk-robot-remix/issues/464) | [DRX-3069] Separate accessory mux discovery from completed startup before polling | Body sensing and safety | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#465](https://github.com/hungngodev/desk-robot-remix/issues/465) | [DRX-3070] Exercise fitted BMP280 startup and sampling through the shared Wire host fake | Body sensing and safety | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#466](https://github.com/hungngodev/desk-robot-remix/issues/466) | [DRX-3073] Reject invalid or impossible BOOT privacy trial timing before operator instructions and report preflight | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#467](https://github.com/hungngodev/desk-robot-remix/issues/467) | [DRX-3072] Distinguish camera benchmark deadline expiry from nested stream and scoring timeouts | Head firmware and transport | Indexed | Open | W-A03 |
| [#468](https://github.com/hungngodev/desk-robot-remix/issues/468) | [DRX-3074] Separate room station USB continuity from strict nominal frame rate diagnostics | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#469](https://github.com/hungngodev/desk-robot-remix/issues/469) | [DRX-3077] Preserve elapsed idle-decay intervals across irregular proactive arbitration polls | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#470](https://github.com/hungngodev/desk-robot-remix/issues/470) | [DRX-3079] Fence first post-qualification IMU conversion against samples received while disabled | Body sensing and safety | Indexed | Open | W-A03 |
| [#471](https://github.com/hungngodev/desk-robot-remix/issues/471) | [DRX-3082] Establish APDS9960 saturation observability before publishing proximity evidence | Body sensing and safety | Indexed | Open | W-A03 |
| [#472](https://github.com/hungngodev/desk-robot-remix/issues/472) | [DRX-3084] Distinguish BMP280 diagnostic pressure plausibility from datasheet-range ambient evidence | Body sensing and safety | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#474](https://github.com/hungngodev/desk-robot-remix/issues/474) | Use the active head profile’s GPIO map for bridge UART initialization | Head firmware and transport | Closed on GitHub; Saved work, section 13 | Historical/non-open; consult issue | W-A03 |
| [#475](https://github.com/hungngodev/desk-robot-remix/issues/475) | Validate print derivatives for the gripper rack and servo case | CAD and builder documents | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#476](https://github.com/hungngodev/desk-robot-remix/issues/476) | Separate CJVL53L0XV2 seller voltage claims from the 3.3 V wiring rule | Purchasing and hardware roles | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#477](https://github.com/hungngodev/desk-robot-remix/issues/477) | Distinguish pilot quantities from purchasable pack totals | Purchasing and hardware roles | Closed on GitHub; Saved work, section 13 | Historical/non-open; consult issue | W-A03 |
| [#478](https://github.com/hungngodev/desk-robot-remix/issues/478) | Track which ToF pilot boards count toward the eight installed lanes | Purchasing and hardware roles | Closed on GitHub; Saved work, section 13 | Historical/non-open; consult issue | W-A03 |
| [#479](https://github.com/hungngodev/desk-robot-remix/issues/479) | Add CJVL53L0XV2 mount datums to the first-unit fit record | CAD and builder documents | Closed on GitHub; Saved work, section 13 | Historical/non-open; consult issue | W-A03 |
| [#480](https://github.com/hungngodev/desk-robot-remix/issues/480) | Give the selected head amp carrier its own fit record | Purchasing and hardware roles | Closed on GitHub; Saved work, section 13 | Historical/non-open; consult issue | W-A03 |
| [#481](https://github.com/hungngodev/desk-robot-remix/issues/481) | Lead the charging guide with the current BQ24075 architecture | Purchasing and hardware roles | Closed on GitHub; Saved work, section 13 | Historical/non-open; consult issue | W-A03 |
| [#482](https://github.com/hungngodev/desk-robot-remix/issues/482) | Reject ambiguous JSON in the MG90S assembly sweep screen | CAD and builder documents | Closed on GitHub; Saved work, section 13 | Historical/non-open; consult issue | W-A03 |
| [#483](https://github.com/hungngodev/desk-robot-remix/issues/483) | Make the selected XIAO the room-station builder route | Purchasing and hardware roles | Closed on GitHub; Saved work, section 13 | Historical/non-open; consult issue | W-A03 |
| [#484](https://github.com/hungngodev/desk-robot-remix/issues/484) | Compile and dependency-check both selected XIAO room targets in CI | CI and reproducibility | Closed on GitHub; Saved work, section 13 | Historical/non-open; consult issue | W-A03 |
| [#485](https://github.com/hungngodev/desk-robot-remix/issues/485) | Fix XIAO room profiles that resolve to an unknown PlatformIO board | CI and reproducibility | Closed on GitHub; Saved work, section 13 | Historical/non-open; consult issue | W-A03 |
| [#487](https://github.com/hungngodev/desk-robot-remix/issues/487) | Select or design the exact 5 mΩ Kelvin INA226 pack-current carrier | Purchasing and hardware roles | Indexed | Open | W-P05 |
| [#489](https://github.com/hungngodev/desk-robot-remix/issues/489) | Change the room-station default after the selected XIAO bench target builds | Purchasing and hardware roles | Closed on GitHub; Saved work, section 13 | Historical/non-open; consult issue | W-A03 |
| [#490](https://github.com/hungngodev/desk-robot-remix/issues/490) | Finish the selected non-magnetic dock contact mount and cold-contact interlock design | Spatial, dock and motion | Indexed | Open | W-P10 |
| [#491](https://github.com/hungngodev/desk-robot-remix/issues/491) | Finish the fitted head enclosure for the selected rectangular speaker | CAD and builder documents | Indexed | Open | W-A03 |
| [#492](https://github.com/hungngodev/desk-robot-remix/issues/492) | Track the required XIAO station power assembly as an unpriced purchase dependency | Purchasing and hardware roles | Indexed | Open | W-P01 |
| [#493](https://github.com/hungngodev/desk-robot-remix/issues/493) | Define a guarded stepper build path for signed INA226 pack-current evidence | Body sensing and safety | Closed on GitHub; Finding A12 | Historical/non-open; consult issue | W-A03 |
| [#494](https://github.com/hungngodev/desk-robot-remix/issues/494) | Round the listed order estimate to purchasable pack sizes | Purchasing and hardware roles | Closed on GitHub; Finding A03 | Historical/non-open; consult issue | W-A03 |
| [#495](https://github.com/hungngodev/desk-robot-remix/issues/495) | Use the canonical first-unit cap in the shopping agent checklist | Purchasing and hardware roles | Finding P01 | Open | W-Q05 |
| [#496](https://github.com/hungngodev/desk-robot-remix/issues/496) | Derive the first-unit reuse checklist from current stock and part choices | Purchasing and hardware roles | Finding P01 | Open | W-A03 |
| [#497](https://github.com/hungngodev/desk-robot-remix/issues/497) | Make the selected XIAO purchase row point to XIAO implementation evidence | Purchasing and hardware roles | Indexed | Open | W-P01 |
| [#498](https://github.com/hungngodev/desk-robot-remix/issues/498) | Keep the lab-only body PIR out of unconditional purchase requirements | Purchasing and hardware roles | Indexed | Open | W-P01 |
| [#499](https://github.com/hungngodev/desk-robot-remix/issues/499) | Qualify the selected MAX98357A carrier by its actual SD_MODE and gain straps | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#500](https://github.com/hungngodev/desk-robot-remix/issues/500) | Bind the protected MAX98357A supply branch to the purchase ledger | Purchasing and hardware roles | Indexed | Open | W-P05 |
| [#501](https://github.com/hungngodev/desk-robot-remix/issues/501) | Make fit-kit export and Fusion preflight runnable in a clean checkout | CAD and builder documents | Closed on GitHub; Saved work, section 13 | Historical/non-open; consult issue | W-A03 |
| [#502](https://github.com/hungngodev/desk-robot-remix/issues/502) | Align the builder shopping checklist with the selected short-tail FSR402 | Purchasing and hardware roles | Saved work, section 13 | Open | W-Q05 |
| [#503](https://github.com/hungngodev/desk-robot-remix/issues/503) | Track both force-sensor divider assemblies in the parts list | Purchasing and hardware roles | Indexed | Open | W-P06 |
| [#504](https://github.com/hungngodev/desk-robot-remix/issues/504) | Model bundled AS5600 magnets before requiring separate replacements | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#505](https://github.com/hungngodev/desk-robot-remix/issues/505) | Align the optional Sense RGB add-on with first-unit purchase and release gates | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#506](https://github.com/hungngodev/desk-robot-remix/issues/506) | Offer the selected SparkFun mux in the first-unit bench pilot worksheet | Purchasing and hardware roles | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#507](https://github.com/hungngodev/desk-robot-remix/issues/507) | Verify ES-13522 connector pitch before claiming direct Qwiic compatibility | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#508](https://github.com/hungngodev/desk-robot-remix/issues/508) | Track per-profile actuator reset-bias parts in the first-unit harness BOM | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#509](https://github.com/hungngodev/desk-robot-remix/issues/509) | Track the separately required dock power cord and P1J mating harness in checkout | Purchasing and hardware roles | Indexed | Open | W-P06 |
| [#510](https://github.com/hungngodev/desk-robot-remix/issues/510) | Align the first-unit dock beacon checklist with the selected Nano SKU and upload path | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#511](https://github.com/hungngodev/desk-robot-remix/issues/511) | Mark the jaw FSR and ToF aperture prints as temporary fit references in the CAD manifest | CAD and builder documents | Closed on GitHub; Indexed | Historical/non-open; consult issue | W-A03 |
| [#512](https://github.com/hungngodev/desk-robot-remix/issues/512) | Record the actual XIAO Sense camera module instead of assuming OV5640 autofocus | Head firmware and transport | Indexed | Open | W-A03 |
| [#513](https://github.com/hungngodev/desk-robot-remix/issues/513) | Stop treating a 500 mA regulator nameplate as XIAO station rail qualification | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#514](https://github.com/hungngodev/desk-robot-remix/issues/514) | Preserve A5 trial history when the same robot is rebuilt or retested | Test quality and contracts | Closed on GitHub; Finding A08 | Historical/non-open; consult issue | W-A03 |
| [#515](https://github.com/hungngodev/desk-robot-remix/issues/515) | Bind measured first-unit procedure receipts to the fitted unit and build | Brain, voice and lifecycle | Closed on GitHub; Finding A09 | Historical/non-open; consult issue | W-A03 |
| [#516](https://github.com/hungngodev/desk-robot-remix/issues/516) | Do not report the WROOM disarmed when USB status lacks a valid armed flag | Body sensing and safety | Closed on GitHub; Finding A04 | Historical/non-open; consult issue | W-A03 |
| [#519](https://github.com/hungngodev/desk-robot-remix/issues/519) | Document the selected Grove PN532 as a four-wire, I2C-converted assembly | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#520](https://github.com/hungngodev/desk-robot-remix/issues/520) | Record the actual MPU6050 bus address separately from WHO_AM_I at GY-521 intake | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#521](https://github.com/hungngodev/desk-robot-remix/issues/521) | Define the GPIO34 touch-stop state when its head lead or supply is lost | Body sensing and safety | Finding A10 | Open | W-A03 |
| [#522](https://github.com/hungngodev/desk-robot-remix/issues/522) | Qualify ADS1115 divider rail faults separately from ADC full-scale clipping | Body sensing and safety | Finding A11 | Open | W-A03 |
| [#523](https://github.com/hungngodev/desk-robot-remix/issues/523) | Include MAX30102 FIFO dwell in the optical paw sample age | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#524](https://github.com/hungngodev/desk-robot-remix/issues/524) | Qualify 3.3 V PWM at the actual MG90S lift and jaw inputs | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#525](https://github.com/hungngodev/desk-robot-remix/issues/525) | Require an end-to-end loaded VIN bound in the 1S power preflight | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#526](https://github.com/hungngodev/desk-robot-remix/issues/526) | Align the commissioning wiring guide with the WROOM battery stop and recovery floors | Body sensing and safety | Indexed | Open | W-A03 |
| [#527](https://github.com/hungngodev/desk-robot-remix/issues/527) | Qualify MAX17048 SoC across the chosen pack's temperature and load range | Body sensing and safety | Indexed | Open | W-A03 |
| [#528](https://github.com/hungngodev/desk-robot-remix/issues/528) | Bind XIAO isolation trial limits to the reviewed board and harness | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#529](https://github.com/hungngodev/desk-robot-remix/issues/529) | Define the fitted SCD40 air path and thermal clearance in the shared station enclosure | Brain, voice and lifecycle | Indexed | Open | W-P11 |
| [#530](https://github.com/hungngodev/desk-robot-remix/issues/530) | Specify and verify SCD40 self-calibration for a continuously occupied room | CI and reproducibility | Indexed | Open | W-A03 |
| [#531](https://github.com/hungngodev/desk-robot-remix/issues/531) | Verify the fitted LD2410C Bluetooth interface is disabled for USB-only station use | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#532](https://github.com/hungngodev/desk-robot-remix/issues/532) | Verify the selected BME688 variant independently of the station I²C address | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#533](https://github.com/hungngodev/desk-robot-remix/issues/533) | Pass measured battery lead relief into the integrated fit screen | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#554](https://github.com/hungngodev/desk-robot-remix/issues/554) | Separate the battery body from the tray envelope on the A4 fit sheet | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#555](https://github.com/hungngodev/desk-robot-remix/issues/555) | Reject conflicting I²C pull-up rail evidence before reporting a paper pass | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#556](https://github.com/hungngodev/desk-robot-remix/issues/556) | Qualify the dock IR LED driver independently of firmware carrier duty | Brain, voice and lifecycle | Indexed | Open | W-P10 |
| [#557](https://github.com/hungngodev/desk-robot-remix/issues/557) | Apply LCSC order minimums to the first dock’s IR component totals | Body sensing and safety | Indexed | Open | W-P02 |
| [#558](https://github.com/hungngodev/desk-robot-remix/issues/558) | Verify locked registry owners in the resolved room-station library inventory | Brain, voice and lifecycle | Indexed | Open | W-Q07 |
| [#563](https://github.com/hungngodev/desk-robot-remix/issues/563) | Qualify shared-station signal levels when one power rail is off | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#565](https://github.com/hungngodev/desk-robot-remix/issues/565) | [DRX-3093] Require explicit JTAG/reset isolation acceptance for GPIO13/14 stepper phases | CI and reproducibility | Indexed | Open | W-A03 |
| [#566](https://github.com/hungngodev/desk-robot-remix/issues/566) | [DRX-3090] Distinguish unconfirmed physical-action outcomes from ordinary tool transport errors | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#567](https://github.com/hungngodev/desk-robot-remix/issues/567) | [DRX-3096] Propagate final tracked-worktree inventory errors in all host verification lanes | Brain, voice and lifecycle | Indexed | Open | W-Q07 |
| [#568](https://github.com/hungngodev/desk-robot-remix/issues/568) | [DRX-3104] Retire passive dock observation when its requesting client disconnects | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#569](https://github.com/hungngodev/desk-robot-remix/issues/569) | [DRX-3107] Require exact VL53L0X new-sample-ready status and correct the shared Wire fake | Body sensing and safety | Indexed | Open | W-A03 |
| [#570](https://github.com/hungngodev/desk-robot-remix/issues/570) | [DRX-3110] Distinguish local dev tests from fixture-complete CI and document command roots | CI and reproducibility | Indexed | Open | W-Q07 |
| [#571](https://github.com/hungngodev/desk-robot-remix/issues/571) | [DRX-3111] Distinguish README baseline host tests from fixture-complete CI evidence | CI and reproducibility | Indexed | Open | W-Q07 |
| [#573](https://github.com/hungngodev/desk-robot-remix/issues/573) | [DRX-3112] Replace merged PR #17 live CI links in the README verification route | CI and reproducibility | Indexed | Open | W-Q05 |
| [#574](https://github.com/hungngodev/desk-robot-remix/issues/574) | [DRX-3116] Measure ingress phase latency and characterize successful ASGI request replay | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#575](https://github.com/hungngodev/desk-robot-remix/issues/575) | [DRX-3119] Recheck peer P2 reservations at Mac passive decoder admission after lease grant | Brain, voice and lifecycle | Fix in PR #688; CI/merge pending | Historical/non-open; consult issue | W-A03 |
| [#576](https://github.com/hungngodev/desk-robot-remix/issues/576) | [DRX-3125] Align copied pickup calibration guide with required robot identity and hold interval | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#578](https://github.com/hungngodev/desk-robot-remix/issues/578) | [DRX-3126] Diagnose invalid simulation calibration before pickup and normalize file-read failures | Body sensing and safety | Indexed | Open | W-A03 |
| [#580](https://github.com/hungngodev/desk-robot-remix/issues/580) | [DRX-3129] Propagate optional CAP1188 and PulsePad startup mux faults before later bus clients | Body sensing and safety | Indexed | Open | W-A03 |
| [#581](https://github.com/hungngodev/desk-robot-remix/issues/581) | [DRX-3131] Apply live context eligibility before bounded cue ranking | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#583](https://github.com/hungngodev/desk-robot-remix/issues/583) | [DRX-3139] Clarify fleet device ID whitespace rejection and test copied TOML input | Test quality and contracts | Indexed | Open | W-A03 |
| [#584](https://github.com/hungngodev/desk-robot-remix/issues/584) | [DRX-3140] Keep private head build commands bound to the same fleet configuration as the Mac | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#585](https://github.com/hungngodev/desk-robot-remix/issues/585) | [DRX-3142] B02 HTTP arbitration regression crosses event-loop owners and skips hardware startup | Brain, voice and lifecycle | Indexed | Open | W-Q04 |
| [#586](https://github.com/hungngodev/desk-robot-remix/issues/586) | [DRX-3143] Normalize malformed MG90S keepout containers to documented HOLD exit | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#587](https://github.com/hungngodev/desk-robot-remix/issues/587) | [DRX-3145] Enroll spatial recall in runtime-owned memory read lifecycle | Memory and privacy | Indexed | Open | W-A03 |
| [#588](https://github.com/hungngodev/desk-robot-remix/issues/588) | [DRX-3147] Preserve neutral bid outcome reasons and expose STOP trace recorder degradation | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#589](https://github.com/hungngodev/desk-robot-remix/issues/589) | [DRX-3149] Verify MCP23017 input polarity before trusting dock and optional GPIO evidence | Body sensing and safety | Indexed | Open | W-A03 |
| [#590](https://github.com/hungngodev/desk-robot-remix/issues/590) | [DRX-3152] Correct stale Feather soil pin instructions in the hardware fleet template after XIAO migration | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#591](https://github.com/hungngodev/desk-robot-remix/issues/591) | [DRX-3153] Correct stale Feather soil pin instructions in the selected XIAO hardware fleet template | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#592](https://github.com/hungngodev/desk-robot-remix/issues/592) | [DRX-3154] Decouple standalone simulation demo from private hardware credential loading | Body sensing and safety | Indexed | Open | W-A03 |
| [#593](https://github.com/hungngodev/desk-robot-remix/issues/593) | [DRX-3156] Settle proactive feedback once per complete ASR item, not per storage chunk | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#594](https://github.com/hungngodev/desk-robot-remix/issues/594) | [DRX-3158] Reject expired handling evidence when preserving fresh ASR across wake | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#595](https://github.com/hungngodev/desk-robot-remix/issues/595) | [DRX-3162] Keep proactive playback confirmation deadlines immutable across replay and reconnect | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#596](https://github.com/hungngodev/desk-robot-remix/issues/596) | [DRX-3164] Pin both conservative attitude norm rounding boundaries in guarded ARM and recovery tests | Test quality and contracts | Indexed | Open | W-A03 |
| [#597](https://github.com/hungngodev/desk-robot-remix/issues/597) | [DRX-3167] Reject silently ignored doctor robot selectors and clarify local versus live diagnostics | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#598](https://github.com/hungngodev/desk-robot-remix/issues/598) | [DRX-3165] Require accepted MAX17048 acquisition identity before publishing fuel telemetry | Body sensing and safety | Indexed | Open | W-A03 |
| [#599](https://github.com/hungngodev/desk-robot-remix/issues/599) | [DRX-3169] Preserve valid proactive cooldown snapshots across short writes, corrupt timestamps and clock changes | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#600](https://github.com/hungngodev/desk-robot-remix/issues/600) | [DRX-3170] Align proactive restart snapshot age cutoff with multi-hour idle decay | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#601](https://github.com/hungngodev/desk-robot-remix/issues/601) | Separate clean speech headroom from the MAX98357A distortion-limit power figure | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#602](https://github.com/hungngodev/desk-robot-remix/issues/602) | [DRX-3172] Bound retired group memory reads before new dialogue admission | Memory and privacy | Indexed | Open | W-A03 |
| [#603](https://github.com/hungngodev/desk-robot-remix/issues/603) | [DRX-3174] Preserve split current-turn ASR intent and requested receipt omissions under cue saturation | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#604](https://github.com/hungngodev/desk-robot-remix/issues/604) | [DRX-3175] Carry fuel claim expiry through Mac HTTP bridge to actual decoder send | Brain, voice and lifecycle | Integrated via #878; preserve historical evidence | Historical/non-open; consult issue | W-A03 |
| [#605](https://github.com/hungngodev/desk-robot-remix/issues/605) | [DRX-3177] Register six omitted body host scenarios and verify CTest dispatcher coverage | Test quality and contracts | Indexed | Open | W-A03 |
| [#606](https://github.com/hungngodev/desk-robot-remix/issues/606) | [DRX-3179] Enforce optical consent at BodyControl ingestion and telemetry boundaries | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#607](https://github.com/hungngodev/desk-robot-remix/issues/607) | [DRX-3180] Validate single-robot simulation demo eligibility before runtime startup | Body sensing and safety | Indexed | Open | W-A03 |
| [#608](https://github.com/hungngodev/desk-robot-remix/issues/608) | [DRX-3185] Remove contradictory upright floor-loss test vector and verify qualification caller coverage | Test quality and contracts | Indexed | Open | W-A03 |
| [#609](https://github.com/hungngodev/desk-robot-remix/issues/609) | [DRX-3186] Fence stale passive dock pose publication and carry explicit observation freshness | CI and reproducibility | Indexed | Open | W-A03 |
| [#610](https://github.com/hungngodev/desk-robot-remix/issues/610) | [DRX-3190] Bound native model response stalls independently of WebSocket liveness | Brain, voice and lifecycle | Indexed | Open | W-E05 |
| [#611](https://github.com/hungngodev/desk-robot-remix/issues/611) | [DRX-3192] Exercise real paired DC duty ramps in output-path regression and verify coast on reversal | CI and reproducibility | Indexed | Open | W-A03 |
| [#612](https://github.com/hungngodev/desk-robot-remix/issues/612) | [DRX-3193] Account for intersample gyro integration uncertainty before qualifying yaw pose | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#613](https://github.com/hungngodev/desk-robot-remix/issues/613) | [DRX-3196] Keep builder guide uv sync commands locked to the CI Python contract | CI and reproducibility | Indexed | Open | W-Q07 |
| [#614](https://github.com/hungngodev/desk-robot-remix/issues/614) | [DRX-3199] Distinguish selected single-lane mux quotes from historical evaluation accounting after #543 | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#615](https://github.com/hungngodev/desk-robot-remix/issues/615) | [DRX-3200] Reconcile partial autonomous peer exchanges with rolling dialogue admission and speech evidence | CI and reproducibility | Indexed | Open | W-A03 |
| [#616](https://github.com/hungngodev/desk-robot-remix/issues/616) | [DRX-3202] Require directional coherence in the stationary IMU handling reference window | Body sensing and safety | Indexed | Open | W-A03 |
| [#617](https://github.com/hungngodev/desk-robot-remix/issues/617) | [DRX-3198] Independently exercise all negative proactive no-response qualification guards | CI and reproducibility | Indexed | Open | W-A03 |
| [#618](https://github.com/hungngodev/desk-robot-remix/issues/618) | [DRX-3206] Qualify heartbeat GPIO commit timing and stale-edge suppression on CPU resume | Body sensing and safety | Indexed | Open | W-A03 |
| [#619](https://github.com/hungngodev/desk-robot-remix/issues/619) | [DRX-3208] Separate audio benchmark startup rejection from measured integrity failure | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#620](https://github.com/hungngodev/desk-robot-remix/issues/620) | [DRX-3210] Repair stale live camera bench command and validate sampling periods before preflight | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#621](https://github.com/hungngodev/desk-robot-remix/issues/621) | [DRX-3213] Preserve current human ASR intent after overlap deadline without issuing a second STOP | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#622](https://github.com/hungngodev/desk-robot-remix/issues/622) | Distinguish the selected SHT41 ambient feature from unqualified breath interaction | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#623](https://github.com/hungngodev/desk-robot-remix/issues/623) | [DRX-3216] Scope voice replay cursors and pending interruption receipts to the bridge session | Brain, voice and lifecycle | Indexed | Open | W-B03 |
| [#624](https://github.com/hungngodev/desk-robot-remix/issues/624) | [DRX-3215] Retire same-epoch audio admission after terminal playback without losing drain cancellation | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#625](https://github.com/hungngodev/desk-robot-remix/issues/625) | [DRX-3218] Replay seeded proactive bid, fuel expiry and native peer admission interleavings | Brain, voice and lifecycle | Integrated via #896; preserve historical evidence | Historical/non-open; consult issue | W-A03 |
| [#626](https://github.com/hungngodev/desk-robot-remix/issues/626) | [DRX-3219] Prevent due servo step from being committed by STOP or HALT dispatch | Body sensing and safety | Indexed | Open | W-A03 |
| [#627](https://github.com/hungngodev/desk-robot-remix/issues/627) | [DRX-3220] Distinguish AT42QT1010 timeout recalibration from verified physical touch release | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#628](https://github.com/hungngodev/desk-robot-remix/issues/628) | [DRX-3224] Separate active BOOT counter bench from pending-connection privacy trials in live docs and CI | CI and reproducibility | Indexed | Open | W-A03 |
| [#629](https://github.com/hungngodev/desk-robot-remix/issues/629) | [DRX-3222] Align combined camera/audio benchmark activity claims with measured counter coverage | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#630](https://github.com/hungngodev/desk-robot-remix/issues/630) | [DRX-3225] Mutation-test persisted proactive idle-age bounds and independent fleet restart decay | Test quality and contracts | Indexed | Open | W-A03 |
| [#631](https://github.com/hungngodev/desk-robot-remix/issues/631) | [DRX-3227] Compile actual UART board selector in head pin mapping regression | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#632](https://github.com/hungngodev/desk-robot-remix/issues/632) | [DRX-3232] Serialize retired provider advance and async generator close after bounded conversation cancellation | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#633](https://github.com/hungngodev/desk-robot-remix/issues/633) | [DRX-3235] Bound within-pair curvature uncertainty before qualifying wheel XY odometry | Brain, voice and lifecycle | Indexed | Open | W-C04 |
| [#634](https://github.com/hungngodev/desk-robot-remix/issues/634) | [DRX-3233] Bound AS5600 acquisition timing uncertainty before accepting signed wheel deltas | Body sensing and safety | Indexed | Open | W-A03 |
| [#635](https://github.com/hungngodev/desk-robot-remix/issues/635) | [DRX-3234] Carry paired wheel interval timing uncertainty into pose qualification | Spatial, dock and motion | Indexed | Open | W-C03 |
| [#636](https://github.com/hungngodev/desk-robot-remix/issues/636) | [DRX-3237] Align the selected XIAO room USB capture guide and CLI help with CI coverage | CI and reproducibility | Indexed | Open | W-A03 |
| [#637](https://github.com/hungngodev/desk-robot-remix/issues/637) | [DRX-3238] Make head build wrapper help read-only and available before SDK preflight | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#638](https://github.com/hungngodev/desk-robot-remix/issues/638) | [DRX-3243] Preserve benign personality speech when conservative numeric claim gate rejects it | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#639](https://github.com/hungngodev/desk-robot-remix/issues/639) | [DRX-3246] Expire native pending overlap across Mac suspend before semantic ASR resolution | Memory and privacy | Indexed | Open | W-A03 |
| [#640](https://github.com/hungngodev/desk-robot-remix/issues/640) | [DRX-3247] Verify VL53L0X interrupt retirement before renewing CliffGuard acquisition evidence | Body sensing and safety | Indexed | Open | W-A03 |
| [#641](https://github.com/hungngodev/desk-robot-remix/issues/641) | [DRX-3250] Link head board build READMEs to pinned SDK and upstream setup; test recovery guidance | Test quality and contracts | Indexed | Open | W-Q07 |
| [#642](https://github.com/hungngodev/desk-robot-remix/issues/642) | Require thermistor curve evidence before a battery pack clears the paper purchase screen | Purchasing and hardware roles | Indexed | Open | W-P04 |
| [#643](https://github.com/hungngodev/desk-robot-remix/issues/643) | [DRX-3259] Expire historical group dialogue context across Mac suspend before proactive context assembly | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#644](https://github.com/hungngodev/desk-robot-remix/issues/644) | [DRX-3257] Negotiate native MiniCPM cancellation semantics before advancing the server epoch fence | CI and reproducibility | Indexed | Open | W-A03 |
| [#645](https://github.com/hungngodev/desk-robot-remix/issues/645) | [DRX-3266] Align jaw calibration guide with strict physical ADC sample acceptance | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#646](https://github.com/hungngodev/desk-robot-remix/issues/646) | [DRX-3264] Preserve transport timing coverage in MPU6050 calibration candidate JSON | Body sensing and safety | Indexed | Open | W-A03 |
| [#647](https://github.com/hungngodev/desk-robot-remix/issues/647) | [DRX-3271] Preserve external sound provenance across camera and attention context | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#648](https://github.com/hungngodev/desk-robot-remix/issues/648) | [DRX-3272] Preserve suspend clock provenance and normalize clock acquisition failures | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#649](https://github.com/hungngodev/desk-robot-remix/issues/649) | [DRX-3275] Fence MAX30102 ambient overflow quarantine against FIFO writes between pointer and status reads | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#650](https://github.com/hungngodev/desk-robot-remix/issues/650) | [DRX-3276] Separate PulsePad hardware shutdown from software consent invalidation | Body sensing and safety | Indexed | Open | W-A03 |
| [#651](https://github.com/hungngodev/desk-robot-remix/issues/651) | [DRX-3280] Align side-range calibration cadence, CI fixtures and runtime vote documentation | CAD and builder documents | Indexed | Open | W-A03 |
| [#652](https://github.com/hungngodev/desk-robot-remix/issues/652) | [DRX-3282] Independently reject foreign, unknown and finalized proactive engagement receipts | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#653](https://github.com/hungngodev/desk-robot-remix/issues/653) | [DRX-3283] Bind A5 trial CSV digest and scored rows to one immutable snapshot | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#654](https://github.com/hungngodev/desk-robot-remix/issues/654) | Require the selected ToF pack size in the pilot landed-cost worksheet | Brain, voice and lifecycle | Indexed | Open | W-P02 |
| [#655](https://github.com/hungngodev/desk-robot-remix/issues/655) | [DRX-3286] Preserve natural multilingual sentence boundaries in streamed Ollama speech | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#656](https://github.com/hungngodev/desk-robot-remix/issues/656) | [DRX-3290] Qualify per-wheel stepper GPIO commit spacing and suppress stale phase writes after a pause | CI and reproducibility | Indexed | Open | W-C06 |
| [#657](https://github.com/hungngodev/desk-robot-remix/issues/657) | [DRX-3292] Align terminal IR calibration guide with private evidence directory requirements | Spatial, dock and motion | Indexed | Open | W-A03 |
| [#658](https://github.com/hungngodev/desk-robot-remix/issues/658) | [DRX-3294] Separate interactive checkerboard prompts from the JSON capture receipt | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#659](https://github.com/hungngodev/desk-robot-remix/issues/659) | [DRX-3298] Preserve configured streaming ASR endpointing across manual to automatic listen transitions | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#660](https://github.com/hungngodev/desk-robot-remix/issues/660) | [DRX-3304] Make TerminalIr RX capacity and upstream packet loss explicit before accepting dock evidence | CI and reproducibility | Indexed | Open | W-A03 |
| [#661](https://github.com/hungngodev/desk-robot-remix/issues/661) | [DRX-3305] Release TerminalIr RMT ownership on receiver teardown and enforce exclusive fake installation | Body sensing and safety | Indexed | Open | W-A03 |
| [#662](https://github.com/hungngodev/desk-robot-remix/issues/662) | [DRX-3307] Validate handling capture CLI before physical prompts and align output bounds | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#663](https://github.com/hungngodev/desk-robot-remix/issues/663) | [DRX-3308] Align IMU handling capture guide with replay filtering and current evidence schema | Body sensing and safety | Indexed | Open | W-A03 |
| [#664](https://github.com/hungngodev/desk-robot-remix/issues/664) | [DRX-3311] Bind Fusion imports to one verified CAD snapshot across concurrent fit-kit publication | CAD and builder documents | Indexed | Open | W-P08 |
| [#665](https://github.com/hungngodev/desk-robot-remix/issues/665) | [DRX-3314] Verify configured Kokoro voice availability separately from Xiaozhi launcher preflight | CI and reproducibility | Indexed | Open | W-A03 |
| [#666](https://github.com/hungngodev/desk-robot-remix/issues/666) | [DRX-3313] Qualify native tool speech text/audio correspondence before recording answered facts | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#667](https://github.com/hungngodev/desk-robot-remix/issues/667) | [DRX-3312] Retire superseded response PCM within the native Opus frame drain | Brain, voice and lifecycle | Indexed | Historical/non-open; consult issue | W-A03 |
| [#668](https://github.com/hungngodev/desk-robot-remix/issues/668) | [DRX-3319] Reject unresolved competing IMU identity reads before startup family selection | Body sensing and safety | Indexed | Open | W-A03 |
| [#669](https://github.com/hungngodev/desk-robot-remix/issues/669) | [DRX-3320] Reject Sense AEC READY receipts arriving after the polling deadline | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#670](https://github.com/hungngodev/desk-robot-remix/issues/670) | [DRX-3322] Reject invalid side-range capture CLI configuration before physical setup prompts | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#671](https://github.com/hungngodev/desk-robot-remix/issues/671) | [DRX-3323] Scope scheduled P3 habituation to relevant stimuli and calibrate B02 timing against interruptibility | Body sensing and safety | Indexed | Open | W-A03 |
| [#672](https://github.com/hungngodev/desk-robot-remix/issues/672) | [DRX-3325] Isolate power preflight Decimal context to prevent inconsistent paper approval | CI and reproducibility | Indexed | Open | W-A03 |
| [#673](https://github.com/hungngodev/desk-robot-remix/issues/673) | [DRX-3326] Preserve independent APDS9960 proximity and gesture acquisition lifetimes through Mac admission | Body sensing and safety | Indexed | Open | W-A03 |
| [#674](https://github.com/hungngodev/desk-robot-remix/issues/674) | [DRX-3327] Keep calibration expiry lock and disk IO off the shared async pickup control loop | Spatial, dock and motion | Indexed | Open | W-D09 |
| [#675](https://github.com/hungngodev/desk-robot-remix/issues/675) | [DRX-3331] Retire ToF diagnostic epoch on rejected initialization retry | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#676](https://github.com/hungngodev/desk-robot-remix/issues/676) | [DRX-3335] Preserve valid UTF-8 JSONL record framing in acoustic trial checker | Purchasing and hardware roles | Indexed | Open | W-A03 |
| [#677](https://github.com/hungngodev/desk-robot-remix/issues/677) | [DRX-3332] Preserve raw VL53L0X rejection status and optical quality in bench receipts | Body sensing and safety | Indexed | Open | W-A03 |
| [#678](https://github.com/hungngodev/desk-robot-remix/issues/678) | [DRX-3336] Align acoustic trial checker operator commands with the locked Python environment and CI | CI and reproducibility | Indexed | Open | W-A03 |
| [#679](https://github.com/hungngodev/desk-robot-remix/issues/679) | [DRX-3340] Make command grammar subset and decimal boundary expectations explicit across Mac and firmware tests | CI and reproducibility | Indexed | Open | W-A03 |
| [#682](https://github.com/hungngodev/desk-robot-remix/issues/682) | [DRX-3346] Distinguish optional mux probe timeout from absence before VL53L0X bench admission | Body sensing and safety | Indexed | Open | W-A03 |
| [#683](https://github.com/hungngodev/desk-robot-remix/issues/683) | [DRX-3345] Enforce or qualify servo centering 400 ms output deadline independently of loop service | Body sensing and safety | Indexed | Open | W-A03 |
| [#684](https://github.com/hungngodev/desk-robot-remix/issues/684) | [DRX-3348] Normalize malformed budget fee arguments to exit 2 without Decimal tracebacks | CI and reproducibility | Indexed | Open | W-P03 |
| [#685](https://github.com/hungngodev/desk-robot-remix/issues/685) | [DRX-3347] Cover above-ceiling clear, red and green APDS optical quality regressions | Body sensing and safety | Indexed | Open | W-A03 |
| [#686](https://github.com/hungngodev/desk-robot-remix/issues/686) | [DRX-3349] Give canonical budget failures the same CLI exit contract as historical inputs | Brain, voice and lifecycle | Indexed | Open | W-P03 |
| [#687](https://github.com/hungngodev/desk-robot-remix/issues/687) | [DRX-3350] Normalize out-of-range A5 manifest integer duration errors across both validators | Brain, voice and lifecycle | Indexed | Open | W-A03 |
| [#689](https://github.com/hungngodev/desk-robot-remix/issues/689) | [DRX-3356] Bound optional AprilTag spawn startup without losing native owner retirement | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#691](https://github.com/hungngodev/desk-robot-remix/issues/691) | [DRX-3359] BMP280 full-accuracy flag loses sub-quantization boundary information | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#692](https://github.com/hungngodev/desk-robot-remix/issues/692) | [DRX-3360] Add asymmetric CRC-valid SHT41 humidity frame regression | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#693](https://github.com/hungngodev/desk-robot-remix/issues/693) | [DRX-3363] Normalize cliff mount preflight measurement input failures to clean CLI diagnostics | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#694](https://github.com/hungngodev/desk-robot-remix/issues/694) | [DRX-3364] Make cliff mount builder commands use the locked project environment and test the documented invocation | CAD and builder documents | Indexed; current-source verification required | Open | W-A03 |
| [#695](https://github.com/hungngodev/desk-robot-remix/issues/695) | [DRX-3368] Require meaningful measured dock approach progress before resetting stall budget | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#696](https://github.com/hungngodev/desk-robot-remix/issues/696) | [DRX-3369] Preserve suspend-inclusive dock observation lifetime from stream receipt through assessment | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#697](https://github.com/hungngodev/desk-robot-remix/issues/697) | Resolve or document the residual face crossings in the repaired servo-case STL | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#698](https://github.com/hungngodev/desk-robot-remix/issues/698) | [DRX-3372] Retain WROOM body status child ownership until actual cancellation retirement | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#699](https://github.com/hungngodev/desk-robot-remix/issues/699) | [DRX-3374] Retire expired BodyControl IMU evidence across full timestamp rollover | Body sensing and safety | Indexed; current-source verification required | Open | W-C02 |
| [#700](https://github.com/hungngodev/desk-robot-remix/issues/700) | [DRX-3377] Run documented wiring harness regeneration in the locked environment and CI | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#701](https://github.com/hungngodev/desk-robot-remix/issues/701) | [DRX-3378] Reject nonfinite capture receipt metadata in the AEC delay estimator | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#702](https://github.com/hungngodev/desk-robot-remix/issues/702) | [DRX-3375] Reserve framed UART reply overhead and handle failed transaction wrapping | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#704](https://github.com/hungngodev/desk-robot-remix/issues/704) | [DRX-3383] Preserve tactile hold freshness through pickup lift dispatch | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#705](https://github.com/hungngodev/desk-robot-remix/issues/705) | [DRX-3384] Make finite JSON float decoding consistent across Mac and Xiaozhi helpers | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#706](https://github.com/hungngodev/desk-robot-remix/issues/706) | [DRX-3391] Validate printer build volume before export mutates candidate artifacts | CI and reproducibility | Indexed; current-source verification required | Open | W-A03 |
| [#707](https://github.com/hungngodev/desk-robot-remix/issues/707) | [DRX-3392] Make fit kit recovery commands cwd-independent and align CAD guide with CI interpreter | CAD and builder documents | Indexed; current-source verification required | Open | W-A03 |
| [#708](https://github.com/hungngodev/desk-robot-remix/issues/708) | [DRX-3396] Bound model provenance verification inside the object detector worker and recheck receipt freshness | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#709](https://github.com/hungngodev/desk-robot-remix/issues/709) | [DRX-3398] Preserve object search hint capture expiry through viewpoint planning | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#710](https://github.com/hungngodev/desk-robot-remix/issues/710) | [DRX-3397] Rank remembered-object search viewpoints using qualified target location | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#711](https://github.com/hungngodev/desk-robot-remix/issues/711) | [DRX-3400] Preserve explicit quiet-control disposition when typed touch backlog exceeds the gesture cap | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#712](https://github.com/hungngodev/desk-robot-remix/issues/712) | [DRX-3401] Separate VL53L0X fake fault injection from per-sensor timeout receipts | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#713](https://github.com/hungngodev/desk-robot-remix/issues/713) | [DRX-3405] Make dock SVG byte verification match the guide and deterministic output contract | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#714](https://github.com/hungngodev/desk-robot-remix/issues/714) | [DRX-3403] Model I2C pin matrix attachment independently of released GPIO lines in host recovery tests | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#715](https://github.com/hungngodev/desk-robot-remix/issues/715) | [DRX-3404] Normalize dock tag CLI errors and test the actual operator entry point | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#716](https://github.com/hungngodev/desk-robot-remix/issues/716) | [DRX-3408] Require attributable human presence before learning proactive no-response backoff | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#717](https://github.com/hungngodev/desk-robot-remix/issues/717) | [DRX-3410] Apply original dual-clock receipt budget before queued proactive vision inference | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#718](https://github.com/hungngodev/desk-robot-remix/issues/718) | Include terminal dock receiver clearance in fitted costume checks | Spatial, dock and motion | Indexed; current-source verification required | Open | W-P10 |
| [#719](https://github.com/hungngodev/desk-robot-remix/issues/719) | [DRX-3415] Make servo bench GPIO teardown checks sensitive to missing LOW and OUTPUT restoration | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#720](https://github.com/hungngodev/desk-robot-remix/issues/720) | [DRX-3411] Preserve explicit operation revocation independently of asyncio cancellation count | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#721](https://github.com/hungngodev/desk-robot-remix/issues/721) | [DRX-3417] Match legacy RMT configuration field widths and validate receiver startup in host fake | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#722](https://github.com/hungngodev/desk-robot-remix/issues/722) | [DRX-3419] Use one accounting date for supplier quote freshness across calendar rollover | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-P02 |
| [#723](https://github.com/hungngodev/desk-robot-remix/issues/723) | [DRX-3420] Align pilot landed cost procedure coverage and locked CI command with the canonical $300 policy | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#724](https://github.com/hungngodev/desk-robot-remix/issues/724) | [DRX-3423] Preserve fuel acquisition age in shared multimodal tool context | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#725](https://github.com/hungngodev/desk-robot-remix/issues/725) | [DRX-3412] Distinguish private text publication from durable persistence receipts | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#726](https://github.com/hungngodev/desk-robot-remix/issues/726) | [DRX-3431] Make VL53 bench Serial fake verify distance, timestamp and rendered receipt format | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#727](https://github.com/hungngodev/desk-robot-remix/issues/727) | [DRX-3429] Preserve terminal IR observation recovery after half-range clock inactivity | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#728](https://github.com/hungngodev/desk-robot-remix/issues/728) | [DRX-3432] Prevent native duplex smoke CLI from overwriting input recordings and prior evidence | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#729](https://github.com/hungngodev/desk-robot-remix/issues/729) | [DRX-3433] Distinguish native duplex AV submission from model processing in smoke CI evidence | CI and reproducibility | Indexed; current-source verification required | Open | W-A03 |
| [#730](https://github.com/hungngodev/desk-robot-remix/issues/730) | [DRX-3434] Distinguish invalid physical trial ledger input from unmet target in CLI exit status | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#731](https://github.com/hungngodev/desk-robot-remix/issues/731) | [DRX-3435] Reconcile A09 commissioned playbook identity with canonical physical run and XIAO station trace | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#732](https://github.com/hungngodev/desk-robot-remix/issues/732) | [DRX-3439] Preserve side-range acquisition history across calibration admission epochs | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#733](https://github.com/hungngodev/desk-robot-remix/issues/733) | [DRX-3438] Normalize WROOM serial open failures after device preflight | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#734](https://github.com/hungngodev/desk-robot-remix/issues/734) | [DRX-3440] Model applied commands with lost acknowledgments in simulator fault injection | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#735](https://github.com/hungngodev/desk-robot-remix/issues/735) | [DRX-3443] Make standalone VL53L0X bench fake observe startup configuration and stage-specific failures | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#736](https://github.com/hungngodev/desk-robot-remix/issues/736) | [DRX-3446] Run documented A5 physical ledger command in the locked project environment | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#737](https://github.com/hungngodev/desk-robot-remix/issues/737) | [DRX-3447] Normalize power preflight CLI validation errors to exit 2 without tracebacks | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#738](https://github.com/hungngodev/desk-robot-remix/issues/738) | [DRX-3448] Align first-robot power gate documentation and CI contract with BQ24075 buck-boost architecture | CI and reproducibility | Indexed; current-source verification required | Open | W-A03 |
| [#739](https://github.com/hungngodev/desk-robot-remix/issues/739) | [DRX-3451] Reconcile archived A5 manifest firmware and calibration with historical trial rows | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#740](https://github.com/hungngodev/desk-robot-remix/issues/740) | [DRX-3452] Preserve soil calibration range qualification in shared brain observations | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#741](https://github.com/hungngodev/desk-robot-remix/issues/741) | [DRX-3454] Compute bounded map-to-odom correction without rejecting valid intermediate inverses | Tracking and reconciliation | Indexed; current-source verification required | Open | W-D04 |
| [#742](https://github.com/hungngodev/desk-robot-remix/issues/742) | [DRX-3453] Preserve stationary camera capture interval in object freshness and query admission | Head firmware and transport | Indexed; current-source verification required | Open | W-D07 |
| [#743](https://github.com/hungngodev/desk-robot-remix/issues/743) | [DRX-3456] Retain proactive SQLite read ownership through speech cancellation and runtime shutdown | Memory and privacy | Indexed; current-source verification required | Open | W-B07 |
| [#744](https://github.com/hungngodev/desk-robot-remix/issues/744) | [DRX-3457] Exercise haptic MCP23017 bus recovery across uint32_t rollover with bounded scan helper | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#745](https://github.com/hungngodev/desk-robot-remix/issues/745) | Qualify the D2F-01L3 bumper contacts at the GPIO35 loop’s actual current | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#746](https://github.com/hungngodev/desk-robot-remix/issues/746) | [DRX-3460] Reject explicitly reviewed single-channel ADS1113 and ADS1114 in the four-channel ADC role | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#747](https://github.com/hungngodev/desk-robot-remix/issues/747) | [DRX-3462] Validate ordering quote evidence kind and normalize order review CLI schema errors | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#748](https://github.com/hungngodev/desk-robot-remix/issues/748) | [DRX-3464] Isolate incomplete A09 build receipt fields across physical gate regression cases | CI and reproducibility | Indexed; current-source verification required | Open | W-A03 |
| [#749](https://github.com/hungngodev/desk-robot-remix/issues/749) | [DRX-3466] Preserve last cleared anchored cliff border deletion across spatial runtime rebind | Spatial, dock and motion | Indexed; current-source verification required | Open | W-D05 |
| [#750](https://github.com/hungngodev/desk-robot-remix/issues/750) | [DRX-3468] Preserve calibrated floor projection uncertainty through object evidence and metric target selection | Tracking and reconciliation | Indexed; current-source verification required | Open | W-D07 |
| [#751](https://github.com/hungngodev/desk-robot-remix/issues/751) | [DRX-3469] Bound optional sound report admission independently of speech habituation | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#752](https://github.com/hungngodev/desk-robot-remix/issues/752) | [DRX-3472] Exercise live guarded stepper bumper stop during invalid MCP GPIOB evidence and rollover | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#753](https://github.com/hungngodev/desk-robot-remix/issues/753) | [DRX-3476] Isolate EVA concept renders from the archived Sparky documentation and test output provenance | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#754](https://github.com/hungngodev/desk-robot-remix/issues/754) | [DRX-3475] Isolate concept renderer variants and reject incomplete render publication | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#755](https://github.com/hungngodev/desk-robot-remix/issues/755) | [DRX-3481] Preserve WROOM optical snapshot age across HTTP receipt and later multimodal use | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#756](https://github.com/hungngodev/desk-robot-remix/issues/756) | [DRX-3483] Qualify stable putdown against current IMU evidence before publishing recovery context | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#757](https://github.com/hungngodev/desk-robot-remix/issues/757) | [DRX-3485] Cover guarded 200 ms host-silence to motor heartbeat authority handoff | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#758](https://github.com/hungngodev/desk-robot-remix/issues/758) | [DRX-3487] Model ADS1115 conversion identity independently and exercise force deadlines across rollover | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#759](https://github.com/hungngodev/desk-robot-remix/issues/759) | [DRX-3489] Bind Xiaozhi deployment guidance to the restored server commit and test documentation pin parity | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#760](https://github.com/hungngodev/desk-robot-remix/issues/760) | [DRX-3490] Make fixed assembly mass and center consistency independent of pose order | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#761](https://github.com/hungngodev/desk-robot-remix/issues/761) | Commission belly squeeze from fitted AIN0 readings instead of an unchecked raw threshold | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#762](https://github.com/hungngodev/desk-robot-remix/issues/762) | [DRX-3494] Reject ambiguous visual model JSON before accepting current observations | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#763](https://github.com/hungngodev/desk-robot-remix/issues/763) | [DRX-3496] Reconcile stale connected microphone VAD with Mac speech-floor snapshots | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#764](https://github.com/hungngodev/desk-robot-remix/issues/764) | [DRX-3500] Specify PN532 RDY status policy and cover reserved-bit handling at the Wire boundary | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#765](https://github.com/hungngodev/desk-robot-remix/issues/765) | [DRX-3499] Reject zero-voltage current conversion for unknown shunt profiles in regression tests | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#766](https://github.com/hungngodev/desk-robot-remix/issues/766) | [DRX-3502] Run documented assembly stability commands in the locked project environment | CAD and builder documents | Indexed; current-source verification required | Open | W-A03 |
| [#767](https://github.com/hungngodev/desk-robot-remix/issues/767) | [DRX-3503] Reject dock seat travel endpoints when a positive reserve rounds away | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#768](https://github.com/hungngodev/desk-robot-remix/issues/768) | [DRX-3504] Run documented dock seat commands inside the locked project environment and test the actual guide invocations | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#769](https://github.com/hungngodev/desk-robot-remix/issues/769) | [DRX-3506] Make A09 receipt calendar boundary regressions deterministic | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#770](https://github.com/hungngodev/desk-robot-remix/issues/770) | [DRX-3511] Fence delayed native read admission against obsolete turn and source generation | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#771](https://github.com/hungngodev/desk-robot-remix/issues/771) | [DRX-3516] Reject ambiguous terminal-role JSON and retain battery screen input provenance | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#772](https://github.com/hungngodev/desk-robot-remix/issues/772) | [DRX-3514] Cross VL53L0X rejected status with nonzero ambient readings in range scan regression | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#773](https://github.com/hungngodev/desk-robot-remix/issues/773) | [DRX-3518] Distinguish omitted and explicit serial bench sample counts in command mode | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#774](https://github.com/hungngodev/desk-robot-remix/issues/774) | [DRX-3510] Preserve independent read-only requests across completed ASR sentence boundaries | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#775](https://github.com/hungngodev/desk-robot-remix/issues/775) | [DRX-3525] Fence obsolete voice recall SQL admission and retain native read ownership through VLM preemption | Memory and privacy | Indexed; current-source verification required | Open | W-B07 |
| [#776](https://github.com/hungngodev/desk-robot-remix/issues/776) | [DRX-3529] Exercise production cliff calibration persistence failures and exact C++ language modes | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#777](https://github.com/hungngodev/desk-robot-remix/issues/777) | [DRX-3528] Assert first reverse step deadline relative to exact zero-rate epoch across rollover | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#778](https://github.com/hungngodev/desk-robot-remix/issues/778) | [DRX-3531] Preserve row-level receipt diagnostics for malformed evidence_scope types | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#779](https://github.com/hungngodev/desk-robot-remix/issues/779) | [DRX-3533] Preserve A09 source comparison lookup failure diagnostics in physical receipt audit | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#780](https://github.com/hungngodev/desk-robot-remix/issues/780) | [DRX-3535] Preserve mux bench accessory and pull-up qualification context in pilot cost outputs | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#781](https://github.com/hungngodev/desk-robot-remix/issues/781) | [DRX-3538] Retain native transcript generation cleanup when HTTP task is cancelled during SQLite write | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#782](https://github.com/hungngodev/desk-robot-remix/issues/782) | [DRX-3544] Preserve scoped procurement receipt diagnostics for incomplete extra measurement rows | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#783](https://github.com/hungngodev/desk-robot-remix/issues/783) | [DRX-3542] Cross terminal IR receipt coincidence boundaries with asymmetric windows and clock rollover | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#784](https://github.com/hungngodev/desk-robot-remix/issues/784) | [DRX-3546] Reject conflicting room station install and adapted-driver verification CLI modes | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#785](https://github.com/hungngodev/desk-robot-remix/issues/785) | [DRX-3547] Isolate synthetic A09 receipt fixtures from future canonical ledger promotions | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#786](https://github.com/hungngodev/desk-robot-remix/issues/786) | [DRX-3548] Make A09 receipt lookup test doubles enforce exact revision and path | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#787](https://github.com/hungngodev/desk-robot-remix/issues/787) | [DRX-3541] Exercise rejected dock identity and atomic receiver admission through production RMT polling | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#788](https://github.com/hungngodev/desk-robot-remix/issues/788) | [DRX-3556] Specify wheel angle capture recovery across half-range acquisition outages | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#789](https://github.com/hungngodev/desk-robot-remix/issues/789) | [DRX-3564] Bound operator pose diagnostic admission ahead of shared body status transport | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#790](https://github.com/hungngodev/desk-robot-remix/issues/790) | Dock diagnostics mistake an inactive BQ24075 CHG pin for no charging | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#791](https://github.com/hungngodev/desk-robot-remix/issues/791) | [DRX-3570] Bound consented loopback PCM capture across host suspend | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#792](https://github.com/hungngodev/desk-robot-remix/issues/792) | [DRX-3572] Bound safety suite permutation subprocesses and retain timeout diagnostics | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#793](https://github.com/hungngodev/desk-robot-remix/issues/793) | [DRX-3571] Reject ambiguous head overlay CLI modes and make failed pinned checkout recoverable | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#794](https://github.com/hungngodev/desk-robot-remix/issues/794) | [DRX-3574] Preflight verification report paths before builds and document a Mac-compatible destination | CI and reproducibility | Indexed; current-source verification required | Open | W-A03 |
| [#795](https://github.com/hungngodev/desk-robot-remix/issues/795) | [DRX-3584] Qualify modular S3 RGB565 software JPEG streaming under concurrent WiFi and audio | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#796](https://github.com/hungngodev/desk-robot-remix/issues/796) | [DRX-3585] Exercise concurrent camera explain configuration clear and heap-backed replacement with separate race detection | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#797](https://github.com/hungngodev/desk-robot-remix/issues/797) | [DRX-3586] Bind local firmware verification to the locked PlatformIO Core and documented environment | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#798](https://github.com/hungngodev/desk-robot-remix/issues/798) | [DRX-3587] Keep PLAN software gate aligned with selected XIAO room station build coverage | CI and reproducibility | Indexed; current-source verification required | Open | W-A03 |
| [#799](https://github.com/hungngodev/desk-robot-remix/issues/799) | [DRX-3588] Reconcile PLAN software gate with selected XIAO room station CI profiles | CI and reproducibility | Indexed; current-source verification required | Open | W-Q07 |
| [#800](https://github.com/hungngodev/desk-robot-remix/issues/800) | [DRX-3594] Fence passive dock identity and source verification at original camera grant admission | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#801](https://github.com/hungngodev/desk-robot-remix/issues/801) | [DRX-3593] Preserve admitted handling transitions before redundant camera cue fill | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#802](https://github.com/hungngodev/desk-robot-remix/issues/802) | [DRX-3598] Extend camera lease host coverage across timer width and exact renewal boundaries | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#803](https://github.com/hungngodev/desk-robot-remix/issues/803) | [DRX-3597] Add allocation-backed JPEG size-boundary witnesses to camera frame envelope tests | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#804](https://github.com/hungngodev/desk-robot-remix/issues/804) | [DRX-3601] Route continuing decision-log writes to the live issue ledger and guard archived links in CI | Spatial, dock and motion | Indexed; current-source verification required | Open | W-Q05 |
| [#805](https://github.com/hungngodev/desk-robot-remix/issues/805) | [DRX-3602] Specify a single cross-distance acoustic trial clock and strict interval boundaries in audio guide | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#806](https://github.com/hungngodev/desk-robot-remix/issues/806) | [DRX-3599] Specify idle gaze admission and recovery across subtitle suppression | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#807](https://github.com/hungngodev/desk-robot-remix/issues/807) | [DRX-3604] Normalize A09 ledger decoder depth failures to the CLI rejection contract | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#808](https://github.com/hungngodev/desk-robot-remix/issues/808) | Add signal-harness isolation to the WROOM USB upload checklist | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#809](https://github.com/hungngodev/desk-robot-remix/issues/809) | [DRX-3611] Preserve OLED wake intent for notifications admitted between face power polls | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#810](https://github.com/hungngodev/desk-robot-remix/issues/810) | [DRX-3612] Guard the nonfinite gaze contract against finite-only compiler assumptions | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#811](https://github.com/hungngodev/desk-robot-remix/issues/811) | [DRX-3613] Preserve transient OLED wake admission across idle power polling | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#812](https://github.com/hungngodev/desk-robot-remix/issues/812) | [DRX-3615] Gate documented Sense private compilation on successful provisioning | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#813](https://github.com/hungngodev/desk-robot-remix/issues/813) | [DRX-3616] Extend builder guide CI link checks to build.md targets and heading fragments | CAD and builder documents | Indexed; current-source verification required | Open | W-Q05 |
| [#814](https://github.com/hungngodev/desk-robot-remix/issues/814) | [DRX-3619] Pin inclusive A5 measurement envelope endpoints with selected-run boundary regressions | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#815](https://github.com/hungngodev/desk-robot-remix/issues/815) | [DRX-3620] Freeze sound habituation classification before asynchronous observation persistence | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#816](https://github.com/hungngodev/desk-robot-remix/issues/816) | [DRX-3622] Preserve deliberate interaction salience when coalescing busy-floor optional speech | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#817](https://github.com/hungngodev/desk-robot-remix/issues/817) | [DRX-3625] Cover expired mood morph retarget before the next steady render | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#818](https://github.com/hungngodev/desk-robot-remix/issues/818) | [DRX-3627] Preserve face task unavailable status when startup display lock times out | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#819](https://github.com/hungngodev/desk-robot-remix/issues/819) | [DRX-3630] Document canonical A5 current-run selector precedence and manifest flag behavior | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#820](https://github.com/hungngodev/desk-robot-remix/issues/820) | [DRX-3636] Bound durable core memory reservation ledger without weakening pending edit fences | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#821](https://github.com/hungngodev/desk-robot-remix/issues/821) | [DRX-3640] Keep current WROOM fault and dock status observable when cosmetic touch epoch storage exhausts | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#822](https://github.com/hungngodev/desk-robot-remix/issues/822) | [DRX-3641] Release heap-backed HALT replies before FreeRTOS task deletion | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#823](https://github.com/hungngodev/desk-robot-remix/issues/823) | [DRX-3643] Quote fleet memory query URLs and propagate curl HTTP failures in operator examples | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#824](https://github.com/hungngodev/desk-robot-remix/issues/824) | [DRX-3644] Align five-robot guide with selected stepper profile and guard live acceptance links | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#825](https://github.com/hungngodev/desk-robot-remix/issues/825) | [DRX-3647] Cover mirrored MG90S sweep contact and exact geometry boundaries with mutation witnesses | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#826](https://github.com/hungngodev/desk-robot-remix/issues/826) | [DRX-3652] Retain idle-path memory drain ownership through shutdown deadline and retry | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#827](https://github.com/hungngodev/desk-robot-remix/issues/827) | [DRX-3653] Keep bridge worker admission slots owned until asynchronous HTTP request retirement | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#828](https://github.com/hungngodev/desk-robot-remix/issues/828) | [DRX-3658] Align IMU capture and calibration cumulative clock admission before success receipt | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#829](https://github.com/hungngodev/desk-robot-remix/issues/829) | [DRX-3659] Align playbook body build matrix and selected stepper evidence with actual verification lanes | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#830](https://github.com/hungngodev/desk-robot-remix/issues/830) | [DRX-3660] Enforce procedure-specific physical fleet population in A09 receipt validation | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#831](https://github.com/hungngodev/desk-robot-remix/issues/831) | [DRX-3663] Skip robot-local proactive bid backoff without freezing eligible fleet rotation | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#832](https://github.com/hungngodev/desk-robot-remix/issues/832) | [DRX-3664] Contain SQLite read errors at the proactive memory receipt boundary | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#833](https://github.com/hungngodev/desk-robot-remix/issues/833) | [DRX-3667] Reject non-unicast Mac server addresses before private head provisioning | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#834](https://github.com/hungngodev/desk-robot-remix/issues/834) | [DRX-3669] Revalidate WROOM face status at OLED render admission after asynchronous delay | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#835](https://github.com/hungngodev/desk-robot-remix/issues/835) | [DRX-3671] Align Mac pose API version, closed schema and continuity documentation with v2 decoder | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#836](https://github.com/hungngodev/desk-robot-remix/issues/836) | [DRX-3672] Align interface guide pose v2 compatibility and link its regression contract | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#837](https://github.com/hungngodev/desk-robot-remix/issues/837) | [DRX-3676] Count native listen decisions once per server event sequence after preemption | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#838](https://github.com/hungngodev/desk-robot-remix/issues/838) | [DRX-3677] Preserve exact room conversion expiry across repeated USB reports | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#839](https://github.com/hungngodev/desk-robot-remix/issues/839) | [DRX-3684] Document jaw candidate floor clearance invalidation and requalification | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#840](https://github.com/hungngodev/desk-robot-remix/issues/840) | Qualify the room station’s USB power budget against its 100 mA descriptor | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-P11 |
| [#841](https://github.com/hungngodev/desk-robot-remix/issues/841) | [DRX-3685] Document jaw candidate floor-clearance invalidation and enforce guide contract in CI | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#842](https://github.com/hungngodev/desk-robot-remix/issues/842) | [DRX-3686] Recheck selected live observation freshness after awaited flush before dispatch | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#843](https://github.com/hungngodev/desk-robot-remix/issues/843) | [DRX-3689] Pin floor-loss lane and disabled-epoch timestamp boundaries against surviving test mutants | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#844](https://github.com/hungngodev/desk-robot-remix/issues/844) | [DRX-3693] Bind single-pet room-derived speech to original receipt epoch and test concurrent private writes | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#845](https://github.com/hungngodev/desk-robot-remix/issues/845) | [DRX-3696] Separate Sense RX overflow event admission from saturated lifetime telemetry | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#846](https://github.com/hungngodev/desk-robot-remix/issues/846) | [DRX-3697] Preserve Sense audio activity diagnostics beyond uint32 frame counter saturation | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#847](https://github.com/hungngodev/desk-robot-remix/issues/847) | [DRX-3699] Correct local AI guide’s spoken camera setup and test detector/VLM consent distinction | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#848](https://github.com/hungngodev/desk-robot-remix/issues/848) | [DRX-3704] Fence retired and duplicate spatial sightings before search cooldown or cache mutation | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#849](https://github.com/hungngodev/desk-robot-remix/issues/849) | [DRX-3705] Preserve cooperative cancellation during buffered Ollama speech frame bursts | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#850](https://github.com/hungngodev/desk-robot-remix/issues/850) | [DRX-3709] Clarify Sense speaker snapshot language compatibility and test capture closure ordering | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#851](https://github.com/hungngodev/desk-robot-remix/issues/851) | [DRX-3707] Surface room station terminal and disconnect callback failures without blocking private memory or voice | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#852](https://github.com/hungngodev/desk-robot-remix/issues/852) | [DRX-3712] Align modular head camera bench report instructions with private exclusive output contract | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#853](https://github.com/hungngodev/desk-robot-remix/issues/853) | [DRX-3713] Replace stale PR-head wording in modular head CI contract with exact revision evidence links | Head firmware and transport | Indexed; current-source verification required | Open | W-Q05 |
| [#854](https://github.com/hungngodev/desk-robot-remix/issues/854) | [DRX-3714] Preserve operator vision error bodies and document unavailable versus successful look responses | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#855](https://github.com/hungngodev/desk-robot-remix/issues/855) | [DRX-3716] Align offline A09 physical receipt structure checks with mandatory review policy | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#856](https://github.com/hungngodev/desk-robot-remix/issues/856) | [DRX-3718] Retire stale legacy intent classification before sentence ID assignment or ordinary chat fallback | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#857](https://github.com/hungngodev/desk-robot-remix/issues/857) | [DRX-3725] Pin cosmetic and person cue expiry tick boundaries across uint32 rollover | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#858](https://github.com/hungngodev/desk-robot-remix/issues/858) | [DRX-3726] Replace stale multimodal guide CI failure claims with exact revision evidence and locked test commands | CI and reproducibility | Indexed; current-source verification required | Open | W-Q05 |
| [#859](https://github.com/hungngodev/desk-robot-remix/issues/859) | [DRX-3727] Preserve urgent STOP failure in builder shell example and exercise non-errexit paths | CAD and builder documents | Indexed; current-source verification required | Open | W-A03 |
| [#860](https://github.com/hungngodev/desk-robot-remix/issues/860) | [DRX-3727] Correct stale Feather room station in the builder architecture diagram | CAD and builder documents | Indexed; current-source verification required | Open | W-A03 |
| [#861](https://github.com/hungngodev/desk-robot-remix/issues/861) | [DRX-3732] Preserve cooperative cancellation during buffered native model HTTP completions | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#862](https://github.com/hungngodev/desk-robot-remix/issues/862) | [DRX-3737] Cover dedicated touch default burst cap at three and four edges | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#863](https://github.com/hungngodev/desk-robot-remix/issues/863) | [DRX-3739] Pin exact-cap AEC silence phase retention across the 32-bit clock boundary | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#864](https://github.com/hungngodev/desk-robot-remix/issues/864) | [DRX-3742] Make Sense AEC capture and estimator guide repeatable without reusing private trial paths | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#866](https://github.com/hungngodev/desk-robot-remix/issues/866) | [DRX-3745] Reject mutually consistent malformed PEP 440 build pins in Q05 policy tests | CI and reproducibility | Indexed; current-source verification required | Open | W-A03 |
| [#867](https://github.com/hungngodev/desk-robot-remix/issues/867) | [DRX-3748] Pin same-operation numeric ACK mismatches across command framing and preemption | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#868](https://github.com/hungngodev/desk-robot-remix/issues/868) | [DRX-3755] Document and test the measured side-range calibration artifact handoff | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#869](https://github.com/hungngodev/desk-robot-remix/issues/869) | [DRX-3753] Distinguish raw and prepared RGB565 buffers in snapshot adapter regression tests | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#870](https://github.com/hungngodev/desk-robot-remix/issues/870) | [DRX-3751] Add exact PCM callback gap, signed phase and first-read deadline regression witnesses | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#871](https://github.com/hungngodev/desk-robot-remix/issues/871) | [DRX-3758] Reject reversed XIAO station pin mappings and unsafe rail guidance in README regressions | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#872](https://github.com/hungngodev/desk-robot-remix/issues/872) | [DRX-3760] Serialize consent flag and generation transitions across concurrent revoke/regrant | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#874](https://github.com/hungngodev/desk-robot-remix/issues/874) | [DRX-3764] Prevent rejected native transcript writes from evicting previously authorized private episodes | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#875](https://github.com/hungngodev/desk-robot-remix/issues/875) | [DRX-3772] Reconcile selected XIAO soil procedure with deferred procurement and continuity-gated Mac observations | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#876](https://github.com/hungngodev/desk-robot-remix/issues/876) | [DRX-3774] Carry suspend-inclusive NEC dock IR age through guarded motion dispatch | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#877](https://github.com/hungngodev/desk-robot-remix/issues/877) | [DRX-3776] Fence dock progress observations to the preceding guarded pulse STOP receipt | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#879](https://github.com/hungngodev/desk-robot-remix/issues/879) | [DRX-3782] Route spatial worker contract to live issue and CI authority; guard historical PR link drift | Spatial, dock and motion | Indexed; current-source verification required | Open | W-Q05 |
| [#880](https://github.com/hungngodev/desk-robot-remix/issues/880) | [DRX-3785] Bind selected XIAO station regression tests to effective board and feature flags | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#881](https://github.com/hungngodev/desk-robot-remix/issues/881) | [DRX-3786] Exercise failed thermal chunks at the station frame boundary, not only in the I2C helper | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#882](https://github.com/hungngodev/desk-robot-remix/issues/882) | [DRX-3779] Add a late privacy epoch regression witness after PCM timer arm | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#883](https://github.com/hungngodev/desk-robot-remix/issues/883) | [DRX-3789] Preserve dock camera calibration expiry through pose consumption and guarded dispatch | Spatial, dock and motion | Indexed; current-source verification required | Open | W-D09 |
| [#884](https://github.com/hungngodev/desk-robot-remix/issues/884) | [DRX-3787] Bind canonical A5 CLI scoring to commissioned selector path across same-day retests | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#885](https://github.com/hungngodev/desk-robot-remix/issues/885) | [DRX-3792] Retain native overlap deadline task ownership until actual teardown after WebSocket EOF | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#886](https://github.com/hungngodev/desk-robot-remix/issues/886) | [DRX-3794] Stop retired camera acquisitions before further framebuffer dequeues | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#887](https://github.com/hungngodev/desk-robot-remix/issues/887) | [DRX-3797] Kill group conversation admission boundary mutants at the direct helper and API seams | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#888](https://github.com/hungngodev/desk-robot-remix/issues/888) | [DRX-3806] Preserve suspend-inclusive microphone age across pre-roll drain and native input commit | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#889](https://github.com/hungngodev/desk-robot-remix/issues/889) | [DRX-3808] Sample camera lease time inside permission ownership to prevent delayed renewal revival | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#890](https://github.com/hungngodev/desk-robot-remix/issues/890) | [DRX-3809] Kill camera priority comment masking and missing HALT worker priority mutants | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#891](https://github.com/hungngodev/desk-robot-remix/issues/891) | [DRX-3811] Independently falsify malformed attention speech receipt identity guards | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#892](https://github.com/hungngodev/desk-robot-remix/issues/892) | [DRX-3817] Reject conflicting acquisition timestamps for identical object camera frames | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#893](https://github.com/hungngodev/desk-robot-remix/issues/893) | [DRX-3812] Kill acoustic distance, noise, turn bounds and independent band coverage mutants | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#894](https://github.com/hungngodev/desk-robot-remix/issues/894) | [DRX-3821] Independently falsify Sense codec configuration guards and exact capture delay boundary | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#895](https://github.com/hungngodev/desk-robot-remix/issues/895) | [DRX-3822] Execute the real Sense cosmetic name mapping instead of trusting regex case text | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#897](https://github.com/hungngodev/desk-robot-remix/issues/897) | [DRX-3827] Remove active Feather wiring instructions from selected XIAO station builder guide | CAD and builder documents | Indexed; current-source verification required | Open | W-A03 |
| [#898](https://github.com/hungngodev/desk-robot-remix/issues/898) | [DRX-3826] Kill independent room bench source SHA validation and Git timeout mutants | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#899](https://github.com/hungngodev/desk-robot-remix/issues/899) | [DRX-3832] Preserve range caveats when bounded cue ranking retains visual guesses | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#900](https://github.com/hungngodev/desk-robot-remix/issues/900) | [DRX-3835] Kill decoder frame-size and format admission mutants and test actual PCM enqueue | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#901](https://github.com/hungngodev/desk-robot-remix/issues/901) | [DRX-3836] Kill linear interpolation mutant in cubic eye easing boundary tests | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#902](https://github.com/hungngodev/desk-robot-remix/issues/902) | [DRX-3830] Reject invalid paired clock samples at bounded operation and drive dispatch boundaries | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#904](https://github.com/hungngodev/desk-robot-remix/issues/904) | [DRX-3844] Bound route search off the orchestration loop and fence queued preemption before proposal consumption | Spatial, dock and motion | Indexed; current-source verification required | Open | W-D02 |
| [#905](https://github.com/hungngodev/desk-robot-remix/issues/905) | [DRX-3852] Kill recall diversity bypass and inclusive future timestamp boundary mutants | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#906](https://github.com/hungngodev/desk-robot-remix/issues/906) | [DRX-3859] Preserve elapsed simulated drive at body replay regardless of polling order | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#907](https://github.com/hungngodev/desk-robot-remix/issues/907) | [DRX-3865] Exercise suppressed mood rendering, not just mailbox drain, under OLED contention | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#908](https://github.com/hungngodev/desk-robot-remix/issues/908) | [DRX-3863] Keep cosmetic HSM Talking aligned with sustained Xiaozhi Speaking | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#909](https://github.com/hungngodev/desk-robot-remix/issues/909) | [DRX-3866] Kill equal-receipt and exact polling-budget mutants in handling capture tests | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#910](https://github.com/hungngodev/desk-robot-remix/issues/910) | [DRX-3864] Kill false OFF success mutant in OLED idle power retry tests | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#911](https://github.com/hungngodev/desk-robot-remix/issues/911) | [DRX-3870] Reject duplicate shared-station allocation records and contradictory authority in ownership regression | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#912](https://github.com/hungngodev/desk-robot-remix/issues/912) | [DRX-3871] Bind selected mux pilot brand and bench instructions to the exact listing identity | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#913](https://github.com/hungngodev/desk-robot-remix/issues/913) | [DRX-3869] Bind shared station ownership test to selected XIAO SKU, linked decision and single-unit quantity | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#914](https://github.com/hungngodev/desk-robot-remix/issues/914) | [DRX-3879] Specify expired-touch ordering at the 5001 ms cosmetic interaction boundary | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#915](https://github.com/hungngodev/desk-robot-remix/issues/915) | [DRX-3882] Kill negative range, boolean distance and blank sight claim mutants in repair regressions | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#916](https://github.com/hungngodev/desk-robot-remix/issues/916) | [DRX-3880] Kill first-room-stamp renewal and independent consent guard mutants in conversation tests | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#917](https://github.com/hungngodev/desk-robot-remix/issues/917) | [DRX-3886] Fence in-flight pose replies across handling and safety invalidation generations | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#918](https://github.com/hungngodev/desk-robot-remix/issues/918) | [DRX-3881] Kill wrong-head STOP and preaudio hardware latch mutants in conversation regression tests | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#919](https://github.com/hungngodev/desk-robot-remix/issues/919) | Do not extend traction coverage without a new observation | Body sensing and safety | Indexed; current-source verification required | Open | W-C01 |
| [#920](https://github.com/hungngodev/desk-robot-remix/issues/920) | [DRX-3887] Fence stationary floor projections against map rebind and capture ownership changes | Spatial, dock and motion | Indexed; current-source verification required | Open | W-D06 |
| [#921](https://github.com/hungngodev/desk-robot-remix/issues/921) | [DRX-3892] Reject sleeps inside successful OLED render lock in face budget regression | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#922](https://github.com/hungngodev/desk-robot-remix/issues/922) | [DRX-3894] Kill independent pending STOP guard mutants before and after speaker grant | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#923](https://github.com/hungngodev/desk-robot-remix/issues/923) | [DRX-3893] Kill 32-bit speech-envelope age truncation mutant at rollover boundary | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#924](https://github.com/hungngodev/desk-robot-remix/issues/924) | [DRX-3895] Kill future-token acceptance and signed-64-bit generation boundary mutants in core memory race tests | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#926](https://github.com/hungngodev/desk-robot-remix/issues/926) | [DRX-3899] Fence UART reply acceptance at the documented 350 ms deadline | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#927](https://github.com/hungngodev/desk-robot-remix/issues/927) | [DRX-3904] Preserve valid native ASR when final commit acknowledgement precedes sender state publication | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#928](https://github.com/hungngodev/desk-robot-remix/issues/928) | [DRX-3907] Kill escaped NUL guard mutant at the real face token HTTP boundary | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#929](https://github.com/hungngodev/desk-robot-remix/issues/929) | [DRX-3908] Reject unreserved retained-episode tokens after sealing and exercise delayed DELETE conflicts | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#930](https://github.com/hungngodev/desk-robot-remix/issues/930) | [DRX-3909] Independently falsify fit-kit positive provenance, installed-count type and source-label guards | Tracking and reconciliation | Indexed; current-source verification required | Open | W-P08 |
| [#931](https://github.com/hungngodev/desk-robot-remix/issues/931) | [DRX-3910] Kill fictional memory owner and recorded-time mutants; cover both aliases at provenance boundaries | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#932](https://github.com/hungngodev/desk-robot-remix/issues/932) | [DRX-3915] Revalidate fallback Opus send admission after lock wait and human preemption | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#933](https://github.com/hungngodev/desk-robot-remix/issues/933) | [DRX-3916] Revalidate native passive speech against peer P2 work at the physical send boundary | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#934](https://github.com/hungngodev/desk-robot-remix/issues/934) | [DRX-3921] Exercise camera permission HTTP admission before device lease mutation | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#935](https://github.com/hungngodev/desk-robot-remix/issues/935) | [DRX-3920] Bind pinned ESP-IDF revision checks to the actual SDK checkout, not ambient Git metadata | CI and reproducibility | Indexed; current-source verification required | Open | W-Q07 |
| [#936](https://github.com/hungngodev/desk-robot-remix/issues/936) | [DRX-3924] Kill six surviving servo stationarity oracle mutations in test_handling.py | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#937](https://github.com/hungngodev/desk-robot-remix/issues/937) | [DRX-3917] Carry body safety preemption authority through native reconnect and pre-roll admission | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#938](https://github.com/hungngodev/desk-robot-remix/issues/938) | [DRX-3925] Reject false station power qualification and unsafe rail mutations in the full-profile regression | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#939](https://github.com/hungngodev/desk-robot-remix/issues/939) | [DRX-3926] Reject independently false room station power qualification and rail mutations | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#940](https://github.com/hungngodev/desk-robot-remix/issues/940) | [DRX-3928] Reject duplicate JSON members before shared Xiaozhi tool receipt validation | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#941](https://github.com/hungngodev/desk-robot-remix/issues/941) | [DRX-3930] Reject invalid marked voice receipts on latest pickup status before returning job data | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#942](https://github.com/hungngodev/desk-robot-remix/issues/942) | [DRX-3932] Retain P0 HALT ownership and fault context when the body observer is cancelled | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#943](https://github.com/hungngodev/desk-robot-remix/issues/943) | [DRX-3933] Separate HTTP Connection close header from actual asynchronous socket retirement | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#944](https://github.com/hungngodev/desk-robot-remix/issues/944) | [DRX-3938] Kill surviving optical identity outer whitespace guard mutant | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#945](https://github.com/hungngodev/desk-robot-remix/issues/945) | [DRX-3941] Expire coordinated speech leases across Mac suspend and recheck at physical send admission | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#946](https://github.com/hungngodev/desk-robot-remix/issues/946) | [DRX-3935] Kill 11 surviving modular GPIO and SCCB configuration mutants; fence unqualified boot strap assignments | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#947](https://github.com/hungngodev/desk-robot-remix/issues/947) | [DRX-3940] Distinguish configured XIAO room profile completeness from optional sensor freshness | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#948](https://github.com/hungngodev/desk-robot-remix/issues/948) | [DRX-3943] Bind signed voice tool receipts to exact request body and query | Body sensing and safety | Indexed; current-source verification required | Open | W-B08 |
| [#949](https://github.com/hungngodev/desk-robot-remix/issues/949) | [DRX-3946] Preserve original suspend-inclusive expiry through voice-deferred operator motion admission | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#950](https://github.com/hungngodev/desk-robot-remix/issues/950) | [DRX-3949] Skip directory entries in modular overlay source planning and remove masked regression | Tracking and reconciliation | Indexed; current-source verification required | Open | W-Q06 |
| [#951](https://github.com/hungngodev/desk-robot-remix/issues/951) | [DRX-3947] Independently falsify head UART STOP admission latch after urgent request retirement | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#952](https://github.com/hungngodev/desk-robot-remix/issues/952) | [DRX-3951] Independently kill the post-open SQLite WAL runtime guard deletion mutant | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#953](https://github.com/hungngodev/desk-robot-remix/issues/953) | [DRX-3952] Kill 11 surviving camera provenance chronology and device identity guard mutants | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#954](https://github.com/hungngodev/desk-robot-remix/issues/954) | [DRX-3954] Exercise zero-progress CDC writes after positive FIFO capacity in the station USB regression | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#955](https://github.com/hungngodev/desk-robot-remix/issues/955) | [DRX-3956] Apply authenticated ASR generation fencing to voice memory context publication | Memory and privacy | Indexed; current-source verification required | Open | W-B05 |
| [#956](https://github.com/hungngodev/desk-robot-remix/issues/956) | [DRX-3961] Distinguish P3 host player cancellation from EOF drain and exercise pending audio | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#957](https://github.com/hungngodev/desk-robot-remix/issues/957) | [DRX-3959] Fence stale fault-kind replacement during sub-20ms safety receipt storms | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#958](https://github.com/hungngodev/desk-robot-remix/issues/958) | [DRX-3950] Kill eight surviving LiveTurns lifecycle, FIFO, media validation and freshness boundary mutants | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#959](https://github.com/hungngodev/desk-robot-remix/issues/959) | [DRX-3963] Reject skipped required pinned power and startup host regressions | Tracking and reconciliation | Indexed; current-source verification required | Open | W-Q07 |
| [#960](https://github.com/hungngodev/desk-robot-remix/issues/960) | [DRX-3964] Independently falsify writer lease removal at all four private memory edit application paths | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#961](https://github.com/hungngodev/desk-robot-remix/issues/961) | [DRX-3965] Independently falsify memory root pre-open permission and parent ancestry guards | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#962](https://github.com/hungngodev/desk-robot-remix/issues/962) | [DRX-3966] Independently falsify legacy secondhand memory identity migration guard | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#963](https://github.com/hungngodev/desk-robot-remix/issues/963) | [DRX-3969] Exercise actual 0x71 fault propagation at clock rollover and through repeated UART safety checkpoints | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#964](https://github.com/hungngodev/desk-robot-remix/issues/964) | [DRX-3972] Preserve original private memory consent across voice-deferred object navigation | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#965](https://github.com/hungngodev/desk-robot-remix/issues/965) | [DRX-3970] Reject explicit camera prohibitions before semantic read-only planner admission | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#966](https://github.com/hungngodev/desk-robot-remix/issues/966) | [DRX-3975] Exercise actual UART reply admission to kill three surviving pose wire gate mutations | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#967](https://github.com/hungngodev/desk-robot-remix/issues/967) | [DRX-3978] Independently falsify memory identifier grammar guards and exact length boundaries | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#968](https://github.com/hungngodev/desk-robot-remix/issues/968) | [DRX-3983] Bound MG90S sweep JSON intake and preserve HOLD on decoder depth faults | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#969](https://github.com/hungngodev/desk-robot-remix/issues/969) | [DRX-3987] Keep P0 HALT ownership and expose failed optional tool preemption when the STOP callback raises | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#970](https://github.com/hungngodev/desk-robot-remix/issues/970) | [DRX-3990] Falsify retired touch boot identity coverage at every slot and nonmonotonic epoch | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#971](https://github.com/hungngodev/desk-robot-remix/issues/971) | [DRX-3993] Kill surviving memory search identity guard mutant on tokenless queries | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#972](https://github.com/hungngodev/desk-robot-remix/issues/972) | [DRX-3992] Falsify retention-masked deletion replay and equal-timestamp eviction ordering | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#973](https://github.com/hungngodev/desk-robot-remix/issues/973) | [DRX-3988] Revoke optional tool leases on first Coordinator WROOM fault receipt, independent of pet and station | Brain, voice and lifecycle | Current-source review; focused implementation queued | Open | W-B02 |
| [#974](https://github.com/hungngodev/desk-robot-remix/issues/974) | [DRX-3998] Preserve conversation continuity alongside session habituation in bounded brain context | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-B11 |
| [#975](https://github.com/hungngodev/desk-robot-remix/issues/975) | [DRX-3994] Independently falsify memory text blank guards, control ranges and per-caller length limits | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#976](https://github.com/hungngodev/desk-robot-remix/issues/976) | [DRX-3997] Screen shared 1S pack fuse against reserved charging current as well as discharge | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#977](https://github.com/hungngodev/desk-robot-remix/issues/977) | [DRX-4000] Revalidate admitted group voice receipt generations across model and speech awaits | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-B04 |
| [#978](https://github.com/hungngodev/desk-robot-remix/issues/978) | [DRX-4003] Reject collision-free Waveshare DVP camera pin permutations in the GPIO contract | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#979](https://github.com/hungngodev/desk-robot-remix/issues/979) | [DRX-4007] Kill surviving nonjoining OptionalMemoryWriter.close mutation with an in-flight write oracle | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#980](https://github.com/hungngodev/desk-robot-remix/issues/980) | [DRX-4002] Reject incomplete replayed safety cues before fault deduplication and qualify P0 dialogue interleaving | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#981](https://github.com/hungngodev/desk-robot-remix/issues/981) | [DRX-4010] Fence queued thermal USB reports on consent withdrawal and test partial-write recovery | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#982](https://github.com/hungngodev/desk-robot-remix/issues/982) | [DRX-4013] Distinguish compatibility dock JPEG diagnostics from authenticated live pose receipts | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#983](https://github.com/hungngodev/desk-robot-remix/issues/983) | [DRX-4016] Keep Coordinator shutdown unconfirmed while cancelled motion children or dispatcher own resources | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-B01 |
| [#984](https://github.com/hungngodev/desk-robot-remix/issues/984) | [DRX-4018] Kill surviving Sense playback commit partial-write and exact-frame guard mutations | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#985](https://github.com/hungngodev/desk-robot-remix/issues/985) | [DRX-4020] Kill native startup fleet-sharing ABA and revision upper-bound mutants | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#986](https://github.com/hungngodev/desk-robot-remix/issues/986) | [DRX-4019] Reject collision-free Sense camera and OLED signal permutations in the native pin contract | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#987](https://github.com/hungngodev/desk-robot-remix/issues/987) | [DRX-4025] Recover or explicitly requalify HandlingGate after multiple disabled-epoch WROOM reboots | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#988](https://github.com/hungngodev/desk-robot-remix/issues/988) | [DRX-4022] Make native Xiaozhi loopback verify nonzero PCM and exact Opus payloads | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#989](https://github.com/hungngodev/desk-robot-remix/issues/989) | [DRX-4024] Distinguish AMG8833 register readiness from stabilized thermal output | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#990](https://github.com/hungngodev/desk-robot-remix/issues/990) | [DRX-4029] Bound authenticated Mac ingress and concurrent STOP ownership without throttling P0 fault preemption | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#991](https://github.com/hungngodev/desk-robot-remix/issues/991) | [DRX-4021] Kill five surviving native HTTP origin, Base64 and JSON decoder guard mutations | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#992](https://github.com/hungngodev/desk-robot-remix/issues/992) | [DRX-4031] Kill surviving 32-bit timestamp narrowing mutants in Sense echo evidence tests | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#993](https://github.com/hungngodev/desk-robot-remix/issues/993) | [DRX-4028] Define and enforce suspend-inclusive habituation decay across Mac sleep | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#994](https://github.com/hungngodev/desk-robot-remix/issues/994) | [DRX-4035] Kill native transcript grant, timestamp and future-session boundary mutants | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#995](https://github.com/hungngodev/desk-robot-remix/issues/995) | [DRX-4032] Reject effective OLED timeout overwrite and failed-lock render admission mutations | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#996](https://github.com/hungngodev/desk-robot-remix/issues/996) | [DRX-4036] Kill eight surviving PCM type admission and packet-clock validation mutants | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#997](https://github.com/hungngodev/desk-robot-remix/issues/997) | [DRX-4040] Distinguish continuous shake evidence from distinct handling episode onsets | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#998](https://github.com/hungngodev/desk-robot-remix/issues/998) | [DRX-4041] Reject future and malformed proactive turn generations at admission and dispatch | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#999](https://github.com/hungngodev/desk-robot-remix/issues/999) | [DRX-4038] Reject unsafe room station builder guide regressions independently of firmware profile checks | CAD and builder documents | Indexed; current-source verification required | Open | W-A03 |
| [#1000](https://github.com/hungngodev/desk-robot-remix/issues/1000) | Define and verify the optional AMG8833’s optical path through the station enclosure | CAD and builder documents | Indexed; current-source verification required | Open | W-A03 |
| [#1001](https://github.com/hungngodev/desk-robot-remix/issues/1001) | [DRX-4043] Track terminal HALT receipts in host STOP state before dialogue and fleet recovery | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#1002](https://github.com/hungngodev/desk-robot-remix/issues/1002) | [DRX-4044] Track job-owned terminal HALT receipts atomically with fault and fleet dialogue evidence | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#1003](https://github.com/hungngodev/desk-robot-remix/issues/1003) | [DRX-4049] Kill eight surviving isolated WAV, URL and JPEG smoke validation mutants | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#1004](https://github.com/hungngodev/desk-robot-remix/issues/1004) | [DRX-4052] Align required XIAO station shopping dependencies and correct regulator headroom comparison | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-P01 |
| [#1005](https://github.com/hungngodev/desk-robot-remix/issues/1005) | [DRX-4055] Normalize canonically equivalent Vietnamese memory and spontaneous speech before duplicate comparison | Memory and privacy | Indexed; current-source verification required | Open | W-B12 |
| [#1006](https://github.com/hungngodev/desk-robot-remix/issues/1006) | [DRX-4057] Preserve compound WROOM fault and unconfirmed STOP evidence without claiming physical halt | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#1007](https://github.com/hungngodev/desk-robot-remix/issues/1007) | [DRX-4062] Falsify optional memory context propagation and submission slot cleanup with independent regression oracles | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#1008](https://github.com/hungngodev/desk-robot-remix/issues/1008) | [DRX-4061] Kill surviving seven-slot and ordinary overwrite mutants in StackChan queue overflow tests | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#1009](https://github.com/hungngodev/desk-robot-remix/issues/1009) | [DRX-4066] Gate selected XIAO station builder upload on locked dependency and adapted-driver verification | CAD and builder documents | Indexed; current-source verification required | Open | W-Q07 |
| [#1010](https://github.com/hungngodev/desk-robot-remix/issues/1010) | [DRX-4065] Reject skipped and failure-masked selected XIAO station CI build steps | CI and reproducibility | Indexed; current-source verification required | Open | W-Q07 |
| [#1011](https://github.com/hungngodev/desk-robot-remix/issues/1011) | [DRX-4070] Reject partial numeric suffix matches in personality battery receipt validation | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#1012](https://github.com/hungngodev/desk-robot-remix/issues/1012) | [DRX-4069] Align ASR replay horizon with source acceptance and gate proactive feedback on fresh admission | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1013](https://github.com/hungngodev/desk-robot-remix/issues/1013) | [DRX-4072] Flush aborted Mac group speech on direct task cancellation before retiring the decoder lease | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1014](https://github.com/hungngodev/desk-robot-remix/issues/1014) | [DRX-4071] Fence deferred fleet peer cancellation and same-device speaker cleanup by claim incarnation | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1015](https://github.com/hungngodev/desk-robot-remix/issues/1015) | [DRX-4074] Inject UART transmit failure and transaction ID rollover into the production transaction regression | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#1016](https://github.com/hungngodev/desk-robot-remix/issues/1016) | [DRX-4076] Independently falsify current-epoch admission and retired-ID membership at the pet boot cap | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#1017](https://github.com/hungngodev/desk-robot-remix/issues/1017) | [DRX-4073] Exercise opposite-level GPIO resampling within one millisecond in touch boot epoch tests | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#1018](https://github.com/hungngodev/desk-robot-remix/issues/1018) | [DRX-4081] Verify installed wheel provenance and editable transition in host CI | Body sensing and safety | Indexed; current-source verification required | Open | W-Q07 |
| [#1019](https://github.com/hungngodev/desk-robot-remix/issues/1019) | [DRX-4075] Kill seven surviving Waveshare AEC, SCCB and console compile guard mutations | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#1020](https://github.com/hungngodev/desk-robot-remix/issues/1020) | [DRX-4083] Preserve full object identity before joining proactive spatial recall receipts | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#1021](https://github.com/hungngodev/desk-robot-remix/issues/1021) | [DRX-4082] Reject peripheral-only proactive receipts from unadmitted WROOM boot epochs at replay capacity | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1022](https://github.com/hungngodev/desk-robot-remix/issues/1022) | [DRX-4089] Reject Waveshare dual RGB565 frame buffers against pinned camera driver guidance | Head firmware and transport | Indexed; current-source verification required | Open | W-A03 |
| [#1023](https://github.com/hungngodev/desk-robot-remix/issues/1023) | [DRX-4090] Kill three surviving NFC poller fault and timeout mutations in proactive consent tests | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1024](https://github.com/hungngodev/desk-robot-remix/issues/1024) | [DRX-4088] Enforce positive matching Waveshare BoxAudioCodec duplex sample rates at compile time | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1025](https://github.com/hungngodev/desk-robot-remix/issues/1025) | [DRX-4096] Charge first-receipt USB buffering against room sensor freshness | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#1026](https://github.com/hungngodev/desk-robot-remix/issues/1026) | [DRX-4095] Bind measured speech claim kinds to their own immutable freshness ceilings | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1027](https://github.com/hungngodev/desk-robot-remix/issues/1027) | [DRX-4097] Retire private tool receipt metadata with the owning runtime voice turn | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-B06 |
| [#1028](https://github.com/hungngodev/desk-robot-remix/issues/1028) | [DRX-4092] Independently falsify ordering quote date and published compatibility guards | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-P02 |
| [#1029](https://github.com/hungngodev/desk-robot-remix/issues/1029) | [DRX-4099] Reject punctuated peer vocatives before native ASR clause splitting and tool admission | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1030](https://github.com/hungngodev/desk-robot-remix/issues/1030) | [DRX-4100] Bound authenticated speech admission before WAV decoding and speaker-lock wait | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1031](https://github.com/hungngodev/desk-robot-remix/issues/1031) | [DRX-4102] Bind room station PRE driver loading to target-local source and verify actual middleware registration | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#1032](https://github.com/hungngodev/desk-robot-remix/issues/1032) | [DRX-4086] Define suspend-inclusive rolling fleet dialogue allowance and verify post-wake addressed-turn isolation | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1033](https://github.com/hungngodev/desk-robot-remix/issues/1033) | [DRX-4106] Bind each power checkout quote to rendered date and stock evidence; make child oracle independent | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-P03 |
| [#1034](https://github.com/hungngodev/desk-robot-remix/issues/1034) | [DRX-4109] Retire idle passive Mac reservations before blocking newly pending native P2 speech | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-B10 |
| [#1035](https://github.com/hungngodev/desk-robot-remix/issues/1035) | [DRX-4116] Reject out-of-range LD2410C target energy before renewing radar evidence | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#1036](https://github.com/hungngodev/desk-robot-remix/issues/1036) | [DRX-4115] Preserve radar candidate-start age across completed room station reports | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#1037](https://github.com/hungngodev/desk-robot-remix/issues/1037) | [DRX-4117] Bound radar UART receipt age before renewing the sample clock | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#1038](https://github.com/hungngodev/desk-robot-remix/issues/1038) | [DRX-4119] Kill prior spend receipt validation mutants and exercise strict CLI HOLD before rendering | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#1039](https://github.com/hungngodev/desk-robot-remix/issues/1039) | [DRX-4121] Assert complete ordered thermal frame serialization instead of a pixel prefix | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#1040](https://github.com/hungngodev/desk-robot-remix/issues/1040) | [DRX-4120] Kill stock carrier linked disposition and silent invalid-row mutations | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#1041](https://github.com/hungngodev/desk-robot-remix/issues/1041) | [DRX-4123] Reject missing measured archive populations in A5 current-run ledger | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#1042](https://github.com/hungngodev/desk-robot-remix/issues/1042) | [DRX-4131] Exercise SCD stop/start 500 ms interlock in the real recovery caller | Body sensing and safety | Indexed; current-source verification required | Open | W-C09 |
| [#1043](https://github.com/hungngodev/desk-robot-remix/issues/1043) | [DRX-4130] Kill SCD40 range-boundary mutants and distinguish sensor-qualified temperature from generic plausibility | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#1044](https://github.com/hungngodev/desk-robot-remix/issues/1044) | [DRX-4132] Kill five surviving native duplex handshake type and truthiness guard mutations | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#1045](https://github.com/hungngodev/desk-robot-remix/issues/1045) | Use measured left and right switch X coordinates in the passive dock fit screen | Spatial, dock and motion | Indexed; current-source verification required | Open | W-P10 |
| [#1046](https://github.com/hungngodev/desk-robot-remix/issues/1046) | [DRX-4137] Cover MAX30102 mode-register transport failure combined with mux-close failure | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#1047](https://github.com/hungngodev/desk-robot-remix/issues/1047) | [DRX-4134] Kill four surviving room station dependency revision and registry owner mutations | CI and reproducibility | Indexed; current-source verification required | Open | W-Q07 |
| [#1048](https://github.com/hungngodev/desk-robot-remix/issues/1048) | [DRX-4133] Kill room station stale-sample, half-range and soil endpoint guard mutants | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#1049](https://github.com/hungngodev/desk-robot-remix/issues/1049) | [DRX-4136] Bind builder pilot preview counts and cost scope to canonical procurement output | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-Q05 |
| [#1050](https://github.com/hungngodev/desk-robot-remix/issues/1050) | [DRX-4140] Preserve approved native model HTTP origin across tool speech requests | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1051](https://github.com/hungngodev/desk-robot-remix/issues/1051) | [DRX-4138] Reject ambiguous speech lease and interruption JSON before dispatch | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-B09 |
| [#1052](https://github.com/hungngodev/desk-robot-remix/issues/1052) | [DRX-4143] Bound optional soil ADC burst duration and qualify XIAO acquisition timing | Body sensing and safety | Indexed; current-source verification required | Open | W-C09 |
| [#1053](https://github.com/hungngodev/desk-robot-remix/issues/1053) | [DRX-4148] Kill fitted thermal scan cadence, readiness and report-consent guard mutations | CAD and builder documents | Indexed; current-source verification required | Open | W-A03 |
| [#1054](https://github.com/hungngodev/desk-robot-remix/issues/1054) | [DRX-4151] Preserve conservative MG90S sweep bounds at floating-point tangency | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#1055](https://github.com/hungngodev/desk-robot-remix/issues/1055) | [DRX-4154] Reject incomplete persisted calibration expiry state instead of resetting prior evidence | Spatial, dock and motion | Indexed; current-source verification required | Open | W-D08 |
| [#1056](https://github.com/hungngodev/desk-robot-remix/issues/1056) | [DRX-4153] Require explicit belly acquisition provenance before proactive squeeze events | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1057](https://github.com/hungngodev/desk-robot-remix/issues/1057) | [DRX-4156] Bound and drain native fleet VAD fanout tasks across repeated addressed turns | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1058](https://github.com/hungngodev/desk-robot-remix/issues/1058) | [DRX-4162] Assert exact latest cooldown snapshot and foreign-worker retirement after cross-loop persistence | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1059](https://github.com/hungngodev/desk-robot-remix/issues/1059) | [DRX-4161] Kill nine surviving room station watchdog startup, fail-closed and ordering mutants | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#1060](https://github.com/hungngodev/desk-robot-remix/issues/1060) | [DRX-4159] Kill stale BME collection-clock mutation with delayed endReading regression | Body sensing and safety | Indexed; current-source verification required | Open | W-C09 |
| [#1061](https://github.com/hungngodev/desk-robot-remix/issues/1061) | [DRX-4165] Report standalone INA226 OVF without renewing conversion evidence; bound nominal shunt assumptions | Body sensing and safety | Indexed; current-source verification required | Open | W-C07 |
| [#1062](https://github.com/hungngodev/desk-robot-remix/issues/1062) | [DRX-4163] Qualify protected-pack upper voltage separately from MAX17048 telemetry and motor recovery | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#1063](https://github.com/hungngodev/desk-robot-remix/issues/1063) | [DRX-4160] Kill USB single-terminator normalization mutant and assert causal recovery after extra CR | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#1064](https://github.com/hungngodev/desk-robot-remix/issues/1064) | [DRX-4167] Qualify same-command ACK freshness at the adapter invocation boundary | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#1065](https://github.com/hungngodev/desk-robot-remix/issues/1065) | [DRX-4171] Preserve replacement radar header age when discarding an abandoned candidate | Body sensing and safety | Indexed; current-source verification required | Open | W-C09 |
| [#1066](https://github.com/hungngodev/desk-robot-remix/issues/1066) | [DRX-4168] Preserve validated fleet social cooldown across runtime settings assignment | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1067](https://github.com/hungngodev/desk-robot-remix/issues/1067) | [DRX-4172] Test valid radar acquisition at exact uint32 clock zero | Body sensing and safety | Indexed; current-source verification required | Open | W-C09 |
| [#1068](https://github.com/hungngodev/desk-robot-remix/issues/1068) | [DRX-4177] Reconcile BQ24075 charging guide, regulated sensor rail and guarded stepper shunt procurement | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-P05 |
| [#1069](https://github.com/hungngodev/desk-robot-remix/issues/1069) | [DRX-4178] Align charger guide sensor rail and INA226 lab profile with selected power net | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#1070](https://github.com/hungngodev/desk-robot-remix/issues/1070) | [DRX-4173] Kill SCD40 first-sample deadline mutation across uint32 rollover | Body sensing and safety | Indexed; current-source verification required | Open | W-C09 |
| [#1071](https://github.com/hungngodev/desk-robot-remix/issues/1071) | [DRX-4175] Unshadow real cooldown writer oracle and kill three persistence guard mutants | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1072](https://github.com/hungngodev/desk-robot-remix/issues/1072) | [DRX-4186] Kill soil profile freshness deadline and zero-timestamp mutations across uint32 rollover | Body sensing and safety | Indexed; current-source verification required | Open | W-C09 |
| [#1073](https://github.com/hungngodev/desk-robot-remix/issues/1073) | [DRX-4188] Reject import-only, dead-call and store-only SOTA wiring oracle survivors | Test quality and contracts | Indexed; current-source verification required | Open | W-Q04 |
| [#1074](https://github.com/hungngodev/desk-robot-remix/issues/1074) | [DRX-4189] Kill async acknowledgement guard mutants and assert actual coalesced memory writes | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#1075](https://github.com/hungngodev/desk-robot-remix/issues/1075) | [DRX-4187] Kill four soil telemetry validity, expiry and moisture-claim mutants at the firmware caller | Body sensing and safety | Indexed; current-source verification required | Open | W-C09 |
| [#1076](https://github.com/hungngodev/desk-robot-remix/issues/1076) | [DRX-4192] Bind Fusion fit coupon labels to exact mesh identity and reject ambiguous catalog purpose | CAD and builder documents | Indexed; current-source verification required | Open | W-A03 |
| [#1077](https://github.com/hungngodev/desk-robot-remix/issues/1077) | [DRX-4194] Fence in-flight dock pose publication when standby retirement latches pool fault | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#1078](https://github.com/hungngodev/desk-robot-remix/issues/1078) | [DRX-4193] Qualify upright floor loss against the current three-axis gravity reference | Tracking and reconciliation | Indexed; current-source verification required | Open | W-A03 |
| [#1079](https://github.com/hungngodev/desk-robot-remix/issues/1079) | [DRX-4197] Retire queued peer dialogue across transient body safety readiness loss and recovery | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#1080](https://github.com/hungngodev/desk-robot-remix/issues/1080) | [DRX-4201] Kill USB epoch overflow quarantine mutant with valid suffix and token preservation regression | Test quality and contracts | Indexed; current-source verification required | Open | W-A03 |
| [#1081](https://github.com/hungngodev/desk-robot-remix/issues/1081) | [DRX-4198] Replay addressed fleet VAD, rolling dialogue claims and coordinated speaker lease interleavings | Brain, voice and lifecycle | Indexed; current-source verification required | Open | W-A03 |
| [#1082](https://github.com/hungngodev/desk-robot-remix/issues/1082) | [DRX-4207] Bind pilot stock evidence to the selected product, not just supplier hostname | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-A03 |
| [#1083](https://github.com/hungngodev/desk-robot-remix/issues/1083) | [DRX-4200] Assert AMG8833 repeated START and zero I2C side effects on rejected chunk requests | Body sensing and safety | Indexed; current-source verification required | Open | W-A03 |
| [#1084](https://github.com/hungngodev/desk-robot-remix/issues/1084) | [DRX-4206] Independently reject missing, numeric and conflicting CAD coupon tags through verifier and Fusion | CAD and builder documents | Indexed; current-source verification required | Open | W-P08 |
| [#1085](https://github.com/hungngodev/desk-robot-remix/issues/1085) | [DRX-4209] Bind MemoryStore ownership and fleet identity validation to one immutable ID snapshot | Memory and privacy | Indexed; current-source verification required | Open | W-A03 |
| [#1086](https://github.com/hungngodev/desk-robot-remix/issues/1086) | [DRX-4210] Bind grasp contact confirmations to acquisition time and commanded dwell | Spatial, dock and motion | Indexed; current-source verification required | Open | W-A03 |
| [#1087](https://github.com/hungngodev/desk-robot-remix/issues/1087) | [DRX-4203] Kill eleven spatial frame receipt, cycle and coordinate guard mutants | Spatial, dock and motion | Indexed; current-source verification required | Open | W-D04 |
| [#1088](https://github.com/hungngodev/desk-robot-remix/issues/1088) | [DRX-4214] Retire TWIM read error source and test NACK classification with W1C-aware pinned-driver fake | Body sensing and safety | Indexed; current-source verification required | Open | W-C08 |
| [#1089](https://github.com/hungngodev/desk-robot-remix/issues/1089) | Qualify the LD2410C radar behind the actual station enclosure before freezing the mount | CAD and builder documents | Indexed; current-source verification required | Open | W-P11 |
| [#1090](https://github.com/hungngodev/desk-robot-remix/issues/1090) | [DRX-4220] Bind provisional CAD fit receipts to selected sensor variants across merged hardware changes | CAD and builder documents | Indexed; current-source verification required | Open | W-P08 |
| [#1091](https://github.com/hungngodev/desk-robot-remix/issues/1091) | [DRX-4215] Verify actual left/right stepper GPIO routing with asymmetric two-wheel host regression | Body sensing and safety | Indexed; current-source verification required | Open | W-C05 |
| [#1092](https://github.com/hungngodev/desk-robot-remix/issues/1092) | [DRX-4224] Bind object search route receipts to requested start and well-formed contiguous cells | Spatial, dock and motion | Indexed; current-source verification required | Open | W-D01 |
| [#1093](https://github.com/hungngodev/desk-robot-remix/issues/1093) | [DRX-4226] Preserve suspend-inclusive side-range votes and original receipt authority through persistence | Body sensing and safety | Indexed; current-source verification required | Open | W-E01 |
| [#1094](https://github.com/hungngodev/desk-robot-remix/issues/1094) | [DRX-4230] Reject missing anchored receipt and kill 14 spatial memory guard mutants | Spatial, dock and motion | Indexed; current-source verification required | Open | W-D03 |
| [#1095](https://github.com/hungngodev/desk-robot-remix/issues/1095) | Bind the static stability report to the measured robot and assembly revision | CAD and builder documents | Indexed; current-source verification required | Open | W-P09 |
| [#1096](https://github.com/hungngodev/desk-robot-remix/issues/1096) | Document the manual recovery boundary for a persistently stuck TCA9548A lane | Tracking and reconciliation | Indexed; current-source verification required | Open | W-P12 |
| [#1097](https://github.com/hungngodev/desk-robot-remix/issues/1097) | Check the mounted FSR contact area against divider current before calibration | Spatial, dock and motion | Indexed; current-source verification required | Open | W-P12 |
| [#1098](https://github.com/hungngodev/desk-robot-remix/issues/1098) | Qualify dock seat switch contacts at the expander’s weak pull-up current | Spatial, dock and motion | Indexed; current-source verification required | Open | W-P10 |
| [#1099](https://github.com/hungngodev/desk-robot-remix/issues/1099) | Compare cliff readings with a single VL53L0X versus all installed emitters active | Body sensing and safety | Indexed; current-source verification required | Open | W-P12 |
| [#1100](https://github.com/hungngodev/desk-robot-remix/issues/1100) | Require INA226 shunt-and-bus conversion mode before renewing signed pack-current evidence | Body sensing and safety | Indexed; current-source verification required | Open | W-C07 |
| [#1101](https://github.com/hungngodev/desk-robot-remix/issues/1101) | Separate fitted dock IR calibration by ambient lighting condition | Spatial, dock and motion | Indexed; current-source verification required | Open | W-P10 |
| [#1102](https://github.com/hungngodev/desk-robot-remix/issues/1102) | Qualify the loaded lift and jaw when servo holding power is lost | Tracking and reconciliation | Indexed; current-source verification required | Open | W-P12 |
| [#1103](https://github.com/hungngodev/desk-robot-remix/issues/1103) | Preserve backorder and rationing evidence in priced purchase lines | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-P02 |
| [#1104](https://github.com/hungngodev/desk-robot-remix/issues/1104) | Qualify the pack thermistor’s thermal bond separately from its electrical curve | Purchasing and hardware roles | Indexed; current-source verification required | Open | W-P12 |
| [#1105](https://github.com/hungngodev/desk-robot-remix/issues/1105) | Tie loaded gripper trials to the actual print recipe and part revision | CAD and builder documents | Indexed; current-source verification required | Open | W-P09 |
| [#1106](https://github.com/hungngodev/desk-robot-remix/issues/1106) | Make SCD40 self-calibration policy explicit for installed room stations | Spatial, dock and motion | Indexed; current-source verification required | Open | W-C09, W-P11 |
