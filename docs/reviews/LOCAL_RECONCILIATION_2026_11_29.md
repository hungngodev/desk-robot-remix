# Local reconciliation on November 29, 2026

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

## Remaining execution

Compare all saved contributions. Recover body sensing and haptic interlocks,
pose quality end to end, durable expiry, controller and dock checks, voice and
consent changes, and canonical shopping facts. Review the older staged and
backup sources for independent behavior. Run focused checks before commits,
then integrated checks, source-state verification, and live-head comparison.

Remote publication is a separate step. Physical and purchasing qualification
must use actual evidence for the assembled unit and delivered cart.
