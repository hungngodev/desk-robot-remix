# Working on Desk Robot Remix

Start with [the handbook](docs/README.md), [requirements](docs/product-definition.md),
[decisions](docs/decision-log.md), and the [build plan](docs/PLAN.md).
Current work and completion evidence live in [GitHub Issues](https://github.com/hungngodev/desk-robot-remix/issues).
The [source map](docs/source-map.md) identifies implementation owners and upstream licenses.

## Changes

- Refresh the actual base and PR head. Preserve existing edits and local commits.
- Use an isolated branch. Inspect callers before deleting or moving a public interface.
- Reuse the existing implementation and pinned upstream before adding a dependency.
- Keep one coherent change per commit. Record the actual command, source SHA and result.
- Preserve the full Git tree, hidden files, source licenses and required build inputs.
  Before publication, fetch the live head and root tree. A Git Database update must
  use that root as `base_tree`; a Contents update must use the current file blob SHA.
  Inspect the candidate root and compare every changed path, mode and deletion
  against the authorized changes before committing. Advance refs without force and
  with expected-head protection where supported; abort and reconcile if head moves.
  Read back the published commit and verify no unintended removals or mode changes.
  Preserve the [partial-tree recovery reference](https://github.com/hungngodev/desk-robot-remix/commit/46561a373011be5eaa4fd184e9832de2c3225294).
- Check all required CI jobs against the proposed head. A historical pass establishes
  evidence for its recorded revision.
- Update the canonical record when a fact changes. Retired source material remains
  available through pinned history links in the decision log and coverage record.
- **One canonical implementation per feature.** Remove superseded v1/v2/legacy paths
  instead of keeping them side-by-side.
- **No unsolicited backward-compatibility shims.** This project has not shipped yet;
  delete dead flags, aliases, and legacy format branches and update callers and tests
  in the same change.
- **Subtract before you add.** Remove dead code and redundant checks first; validate
  external data once at the seam into typed models and prefer early returns or
  dispatch tables over deep `if/elif` trees.

## Automated PR & Code Quality Guardrails

- **One canonical path, zero compat shims:** Do not introduce legacy aliases, fallback
  branches, or default-kwarg compatibility parameters (e.g. `missing_ok=True`) unless
  an active caller requires that contract. Delete superseded code and update all callers
  and tests together.
- **Mandatory sibling & caller sweep:** Before editing any function signature, return
  shape, regex, error string, CLI option, or helper, grep every caller, duplicate helper,
  and assertion across `code/` and update all siblings in the same PR (do not patch one
  script or one regex while leaving identical copies behind).
- **Typed boundaries over positional tuples & substrings:** Prefer `NamedTuple` or
  `@dataclass(frozen=True, slots=True)` over 3+ element tuple returns; validate types
  (e.g. `isinstance`) at module boundaries before string operations; keep error handling
  structured instead of matching prose substrings where practical.
- **No low-leverage micro-churn:** Batch related edits within a subsystem instead of
  emitting single-line wording or formatting PRs. Every PR should fix a real bug,
  close a safety/contract gap, remove dead code, or deduplicate logic shared by 2+ files.
- **Mandatory local gate before pushing:** Rebase on latest `origin/codex/initial-remix`,
  run `ruff check --no-cache` on changed files plus
  `ruff check --no-cache --select F401,F821 laptop/src` (from `code/`), and run **every**
  test file matching any touched symbol, helper, or error message before pushing.
- **Deterministic tests only:** Do not rely on real wall-clock `asyncio.sleep`, tight
  sub-second timeouts, or un-mocked disk latency in unit tests; freeze clocks or
  coordinate tasks with explicit `asyncio.Event` / `threading.Event` barriers.

## Runtime ownership

- The Mac owns orchestration, per-robot SQLite memory, tool scheduling and speech priority.
- Xiaozhi and the XIAO ESP32S3 Sense own the microphone, AEC, camera and physical speaker path.
- WROOM32 owns local motor inhibition, bounded motion, watchdogs and explicit rearm.
- Local safety and STOP preempt human turns, current tools and optional initiative.
  Human speech preempts optional speech and camera work across the fleet.
- Preserve robot identity, connection, consent and turn generations through every await.
  Check source freshness at consumption and before delivering speech or movement.
- Keep one physical speech owner and camera hub. Follow current module owners in
  [the multimodal guide](docs/guides/multimodal-voice-video-orchestration.md).
- Keep the MAX98357A head output at 32 kHz and the PDM/AEC path at 16 kHz.
  Reuse pinned Xiaozhi resampling and generation cancellation.

## Hardware and evidence

- Use [the machine plan](docs/hardware/full-feature-plan.json) for selected hardware.
  Shopping views and harness exports derive from it.
- Treat `code/scripts/procurement_release.py --format ...` outputs (including
  `--format first-robot-markdown` and `--format order-review-markdown`) as read-only
  planning/review projections, never buying or safety approval. Only strict
  `--require-first-robot` or `--require-release` with verified live receipts enforce
  purchasing gates. See [the first-robot order review](docs/hardware/first-robot-order-review.md)
  for battery packaging warnings: 86 × 35 × 14 mm denotes nominal provisional
  fit-coupon parameters (not a final CAD cavity); battery pack, NTC, and enclosure
  qualification remain HOLD.
- Retain the selected 28BYJ-48 and ULN2003 first-robot drivetrain. DC profile
  watchdog coverage does not establish stepper cutoff protection.
- Buy only cost-justified generic VL53L0X variants qualified by the machine plan.
  Budget, prior spend and current totals belong in the canonical procurement records.
- Preserve all eight isolated VL53L0X lanes and the selected profile's local safety gates.
  A known accessory mux must be isolated before critical ranging.
- Preserve cutoff, bumper, fuel, dock, force and cliff requirements of each profile.
  Record optional hardware degradation explicitly.
- Models and read-only tools supply evidence. Only the existing operator-authorized
  controller may request physical actions.
- Keep operator and tool permissions distinct. Preserve per-robot private memory,
  deletion fences and consent. Raw microphone/video persistence requires explicit consent.
- Source checks, compiled firmware and physical measurements have different evidence.
  Record measurements in [verification](docs/records/verification.md) and
  [the trial ledger](docs/records/physical-trials.csv).
- Preserve the complete first-unit robot, dock and shared station boundary.
  Full buying and release decisions use the current procurement and acceptance records.

## Verification

Run commands from `code/`. Install the locked development dependencies with
`uv sync --extra dev --python 3.11 --locked`, then run the **baseline** host suite
with `uv run --no-sync pytest -q -ra`. Full fixture-complete CI also requires
restoring both pinned Xiaozhi checkouts (`scripts/restore_upstreams.py`), OpenSCAD,
cJSON headers, pkg-config, Linux-only hash-pinned headless OpenCV (`requirements-ci-opencv.txt`),
and repo-root Body CMake / station checks.
Use [the CI workflow](.github/workflows/host-verification.yml) and
[the code README](code/README.md#host-test-coverage) for exact lint, host,
firmware and pinned OpenCV commands. Run focused regressions before broader suites.
Keep safety, interruption, stale data, retry, cancellation and identity checks at real entry points.
Update [the source inventory](docs/source-map.md) when source modules change.
