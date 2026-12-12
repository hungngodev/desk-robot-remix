# Desk Robot Remix completion and repair guide

Updated December 8, 2026. This is the active implementation queue for one complete
robot, its dock and the shared station. GitHub Issues own task progress. The
product definition and machine plan own requirements and hardware selections.

- [Product requirements](../product-definition.md)
- [Builder route](../PLAN.md)
- [Hardware selections](../hardware/full-feature-plan.json)
- [Generated first-unit cart](../hardware/first-robot-order-review.md)
- [Wiring](../hardware/wiring.md)
- [Commissioning and verification](../records/verification.md)
- [Current issues](https://github.com/hungngodev/desk-robot-remix/issues)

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
| 02 | Finish wheel-only arming and bounded status transport | #1168 merged as `fc6531ba` after all six checks passed at `29e80183`. Reply capacity repaired; 104 targeted tests and 66 body sanitizer checks passed locally. Independent joint setup/recovery remain separate units. |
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

## Verified baseline and retained work

The starting default branch was `6a600c06`; #1168 is now merged as `fc6531ba`. There are
927 tracked files. File count is a guardrail, not a reason to delete useful
implementation or behavioral coverage.

| Delivered change | Evidence |
| --- | --- |
| Urgent body events before optional persistence | #1111, merged as `bc2d8668`, all six required checks passed. |
| NFC reactions without a manual qualification switch | #1112, merged as `24f0e9f8`, all six checks passed. This does not connect the firmware collection opt-in. |
| Guided installed IMU setup and persistent record | #1113, merged as `6a600c06`, all six checks passed. Remaining joint/geometry stages are open. |
| Wheel-only arming follow-up | #1168 merged as `fc6531ba` after all six exact-head checks passed at `29e80183`; 104 targeted tests, 15 inventory checks and 66 body sanitizer checks passed locally. |
| Runtime interface cleanup | `dabec236`: 2,907 neighboring tests and full Ruff passed; independent review found no blocker. Supported simulator fallback retained. Publication checks pending. |

The original recovery captured 29 locations and preserved staged/unstaged patches,
untracked project files, modes and refs outside Git. Four dirty sources still
retain 38 pending paths at the recorded snapshot. Those contributions are not all
reconciled merely because the main checkout is clean. Unit01 must compare their
actual current state before carrying forward anything.

Previously reviewed candidates for Unicode comparison (`4b14cf5e`), voice producer
session handling (`b9cf32b2`) and partial SQLite worker ownership (`92c4d77d`) need
current equivalence checks before integration. Their review evidence remains in
the pinned record below; they are not claimed merged here.

## Historical ID migration

Historical findings remain attributable. Use these groups to find their current
owning unit, then inspect the actual present source. A historical issue title or
mutation score does not establish a current defect.

| Earlier units | Current owners |
| --- | --- |
| U01–U08 | Units01–23 expand the same approved product, without parallel queues. |
| W-A01–W-A05 | 01: recovery, current source, issue dispositions and publication order. |
| W-B01–W-B12 | 04,20,21: lifetime, consent, requests, speech priority, cues and memory. Preserve already merged fixes. |
| W-C01–W-C09 | 10–14,21: actual acquisition/output, estimated motion, timing and station devices. The old traction-attestation requirement is superseded by unit12. |
| W-D01–W-D09 | 04,07,12,15–17: route/accounting, anchoring, capture and persistent setup. Acquisition expiry remains distinct from unchanged geometry. |
| W-E01–W-E05 | 04,11,16,17,20: one receipt owner, live odometry/map/recall and response progress. |
| W-P01–W-P12 | 09,10,19,21,22: exact assemblies, complete cost, fit and separate commissioning. |
| W-Q01–W-Q08 | 03,04,20,23: actual ownership seams, test/doc consolidation and reproducible builds. |
| W-Z01–W-Z04 | Integrated checks, part traceability, clean-checkout builder route and final current issue disposition across all units. |

The [December8 pre-consolidation snapshot](https://github.com/hungngodev/desk-robot-remix/blob/29e8018344c33c5f306252334d5db8cf53160d5d/docs/plans/repository-audit.md)
preserves the original 64 work units, all historical IDs, review evidence, local
recovery inventory, detailed checks and dated issue register. It is a historical
source, not another active queue. Older issue counts and hardware assertions in
that snapshot must not override current requirements or current source.

## Repair and completion rules

- Read the local contribution against its original base and the current owner;
  retain, combine, supersede, keep local or name the exact unresolved dependency.
- One coherent change per commit. Do not overwrite another checkout's edits or
  force-push a shared branch. Check related review comments before merge.
- Delete duplicate attestations, speculative fallbacks and obsolete source-text
  oracles when the real implementation and behavioral checks cover the purpose.
- Preserve external/device trust boundaries, current identity and consent,
  cancellation ownership, local physical guards and required build inputs.
- No broad exception may fabricate success. Keep bounded cleanup and deliberate
  device/storage failure handling; preserve cancellation and the primary error.
- Reuse pinned upstream sources. New dependencies need source, revision, license,
  compatibility and fallback review. A chip or an unnamed carrier is not a SKU.
- Run focused regressions first, then relevant neighboring suites and the exact
  workflow checks. Record source SHA, command, result and honest unavailable checks.
- Every newly reachable capability needs a positive real-entrypoint demonstration
  plus relevant stale/invalid, identity, revocation, cancellation and fault cases.
- A full cart includes robot, dock, shared station, passive assemblies, packaging,
  existing stock allocation, prior spend and delivered costs to01002. Unknown
  prices or a budget overage stay visible. No purchase is implied by this guide.
- After-delivery checks cover revision/polarity, printed tolerances, optics,
  acoustic behavior, loaded force/stopping, power/thermal faults and charging.
  They belong in the commissioning ledger, not scattered audit blockers.

The final handoff identifies integrated commits, omitted/equivalent local work,
remaining engineering or commissioning constraints, exact CI/source identities,
and local/remote synchronization. Never report all features or physical trials
complete based only on passing refusal tests.
