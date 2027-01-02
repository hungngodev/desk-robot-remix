# Round 12 W5: tool outcomes, actual cancellation owners, and flat JSON parity

Baseline: d38096cc279665b5fb2019cc87660a3e2575c609. These are synthetic,
host-only checks. No production edits, new dependencies, device connection,
hosted/local model generation, physical playback, or motion qualification.

## New manual probes

From code/ with the locked Python 3.11 dev environment already present:

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 GIT_OPTIONAL_LOCKS=0
export PYTHONPATH="$PWD/laptop/src:$PWD/tests:$PWD/scripts:$PWD"
uv run --no-sync python -m pytest -p pytest_asyncio.plugin -p no:cacheprovider \
  -vv -ra tests/round12/probe_overlay_parity.py tests/round12/probe_seven_tools.py
uv run --no-sync ruff check --no-cache tests/round12/probe_overlay_parity.py \
  tests/round12/probe_seven_tools.py
```

Overlay parity requires a pristine server checkout at
upstream/xiaozhi-esp32-server,
d9c2e8c5d92627b670dec57d72a07a4226a410a3. R12_UPSTREAM may point to another
checkout of the same commit. It calls the real pinned installer verify_upstream,
files, and managed publication to a disposable projection; it does not clone
the whole upstream or launch the server. The fixture replaces only the flat
JSON module in a second disposable projection. The two loaders must agree on
16 decode traces, numerical helper behavior, and six actual receipt formatter
outputs (the unrelated bridge/registration imports are stubbed).
A negative control removes the flat module and checks that the generated arbiter
can no longer import. Keep the flat module ABI, inventory and generated imports.
This supports one canonical source, not deleting the standalone module.

The seven-tool probe runs actual authenticated UI turns with native scripted
tool proposals. Look captures the virtual blue key; Inspect is read-only
simulated status; Recall returns one exact own-pet episode; Express receipts
record a simulated face event; Remind writes one armed private revision-1 row
(no delivery); Idea writes one revision-1 project. Replay of the two mutations
causes no additional planner call or row. Approach is explicitly refused when
Motion is off. No speech claimed or sent; no positive arrival/motion claim.

Exact manual probes: 9 passed, 0 skipped in 5.09 s on Debian x86-64,
Python 3.11.18, pytest 9.2.0. Ruff clean. The earlier individual runs of the
previous probe versions were separate diagnostics, not additional unique cases.

## Pinned donor reproduction (do not copy donor code into production)

Requires the three exact donor Git blobs locally available. If not present,
obtain the listed commits through the repository's normal Git workflow first;
do not silently substitute a branch head. Run the following in code/ on a
clean disposable parent/candidate environment. The donor files themselves stay
outside the checkout, and the same pinned helper files are read from the
selected checkout. Keep the result separate from the new manual probes.

```sh
(
set -eu
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
a=bea158db00d4d2991caec394107f0f7020ec7824
b=bcd278e681e25bd0fe4eea83e58d3a4874aa842c
git show "$a:code/tests/test_first_save_reopen.py" > "$work/test_first_save_reopen.py"
git show "$b:code/tests/test_local_recall_exact_read.py" > "$work/test_local_recall_exact_read.py"
git show "$b:code/tests/test_forgotten_turn_replay.py" > "$work/test_forgotten_turn_replay.py"
test "$(git hash-object "$work/test_first_save_reopen.py")" = \
  cd608a6909db728aeea611e2169fb7d37749ab6f
test "$(git hash-object "$work/test_local_recall_exact_read.py")" = \
  a0bb728e76cb4ad43fd469272f8438b4b0e3c9c3
test "$(git hash-object "$work/test_forgotten_turn_replay.py")" = \
  190715d4eff16780a6cdf9d212f53bf9e5504095
export PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 GIT_OPTIONAL_LOCKS=0
export PYTHONPATH="$PWD/laptop/src:$PWD/tests:$PWD/scripts:$PWD"
uv run --no-sync python -m pytest -p pytest_asyncio.plugin -p no:cacheprovider -p conftest \
  -c pyproject.toml --basetemp "$work/run" -vv -ra \
  "$work/test_first_save_reopen.py" \
  "$work/test_local_recall_exact_read.py::test_explicit_read_allows_urgent_simulated_halt_before_sqlite_release" \
  "$work/test_local_recall_exact_read.py::test_explicit_read_retires_held_worker_without_next_id" \
  "$work/test_local_recall_exact_read.py::test_scheduled_recall_during_operator_stop" \
  "$work/test_forgotten_turn_replay.py::test_completed_recall_retry_boundary"
)
```

For a positive proof, independently preserve JUnit output outside the checkout
using --junitxml, as well as the exact tested revision. The executed reproduction
used the three blob-verified files retrieved from GitHub and these selections:
27 cases, 22 passed, 5 failed, 0 skipped, 39.19 seconds.

- #2325 locked first save callback +735.27ms vs independent lock holder release
  +652.37ms, operation return +735.14ms. Locked profile read callback +734.00ms vs
  release +649.66ms, operation return +732.98ms. Both unlocked controls passed.
  These are responsiveness defects, not estimated actual latency or measured
  physical STOP. Six saved-project final-answer-loss/deadline/resume cases passed.
- The corrected favorite-game test already stored "Practice chess" after the
  operator changed chess to checkers; unchanged control passed. Recheck the
  relevant automatic preference revision before a dependent write, not after.
- #2340 both held/settled read STOP arms, all six targeted worker-retirement arms,
  and both scheduled STOP arms passed. Retain worker ownership until real
  completion, independently retire the calling turn.
- Completed Recall reopened and capacity-evicted event replays each performed
  2 model calls, 1 receipt, 1 TTS, 1 play, where expected was zero. Retained
  completed retry and both genuinely failed-final-answer retries passed.
  Keep truthful retry distinction. Do not suppress fresh equal-word events.

Separate existing owner controls (17 passed, no skips, 7.39 seconds):

```sh
uv run --no-sync python -m pytest -p pytest_asyncio.plugin -p no:cacheprovider -vv -ra \
  tests/test_native_omni_xiaozhi.py::test_one_cancelled_native_tool_does_not_discard_other_observation \
  tests/test_native_omni_xiaozhi.py::test_native_barge_cancels_entire_inflight_compound_tool_batch \
  tests/test_native_omni_xiaozhi.py::test_native_readonly_batch_cancels_unretired_scheduler_call_on_timeout \
  tests/test_live_voice_shutdown.py \
  tests/test_sota_end_to_end_wiring.py::test_async_tool_scheduler_wired_in_runtime_stop_and_native_omni_batch \
  tests/test_operator_stop_brain_turn.py \
  tests/test_phase1_brain_reconciliation.py::test_approach_requires_current_healthy_body_poll \
  tests/test_phase4_tools_and_memory.py::test_approach_max_steps_bounds_and_unavailable_planner
```

The native batch exercises its actual scheduler with a mock transport; the
local SOTA fixture injects a scheduler lease rather than proving a live Mac
tool-admission caller. The API STOP/Recall and donor tests use actual turn,
memory and simulated HALT ownership. Native scheduler and callback cleanup
must not be removed along with a seemingly unused Mac allocation. The
approach_motion_ready forwarder is currently exercised by existing tests;
redirect them to the existing canonical pet_brain function if removing the
forwarder and preserve positive fresh and negative stale/fault/STOP paths.
