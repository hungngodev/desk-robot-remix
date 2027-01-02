# Voice latency: wall-clock wait vs CPU work

One actual Python `MacVoice` directed turn through the application Runtime, local
chat adapter, synthetic WAV adapter, and correlated synthetic completion.
Matched input and scripted output per arm, fresh runtime and database, three
alternating pairs (0 and 250 ms async provider delay). No native microphone,
ASR, model inference, physical playback or network service.

Use the existing pinned Python 3.11 environment. From `code/`, after placing
`voice_profile.py` in `tests/round12/` (or replace that path with the
disposable artifact's location):

```sh
PROFILE_DIR=$(mktemp -d)
export PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
export PYTHONPATH=.:laptop/src:tests:scripts:tests/round12
.venv/bin/python -m pytest --asyncio-mode=auto -p pytest_asyncio.plugin \
  -p no:cacheprovider -vv -ra -s --durations=0 \
  --basetemp="$PROFILE_DIR/pytest" tests/round12/voice_profile.py
```

The command creates a fresh, disposable directory outside the checkout
before running pytest. A profile file at each case's pytest temp
path is intentionally not a repo artifact. Avoid reusing a nonempty
pytest base temp directory. All payloads are synthetic. Do not commit or
publish raw profiles, which can contain machine paths.

To examine a generated profile interactively:

```sh
PROFILE_PATH=$(find "$PROFILE_DIR" -name voice.prof -print -quit)
.venv/bin/python -m pstats "$PROFILE_PATH"
# At the pstats prompt:
# sort time
# stats 20
# sort cumulative
# stats 20
# callers poll
# quit
```

Or invoke pstats noninteractively:

```sh
.venv/bin/python -c 'import pstats,sys; pstats.Stats(sys.argv[1]).sort_stats("tottime").print_stats(20)' "$PROFILE_PATH"
```

The timer covers onset -> confirmed synthetic playback -> settled turn, not
launch. Setup and cleanup are timed separately. The code records real
provider-entry and exit, synthetic TTS return, output handoff, synthetic receipt,
and turn settlement. Expected response, exact request count, and matched
playback confirmation are verified before reporting timing.

## Observed paired timings

At d38096cc279665b5fb2019cc87660a3e2575c609, CPython 3.11.18 / pytest 9.2.0,
Linux with the existing locked environment. Six cases pass; no skips.
Units are milliseconds. Wall differences reflect the deliberately injected delay,
not an optimization of the application.

| Pair | No wait wall | Wait wall | No wait process CPU | Wait process CPU | No wait poll self | Wait poll self |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 25.159 | 272.943 | 25.143 | 23.049 | 5.801 | 254.854 |
| 1 | 17.023 | 267.926 | 17.036 | 17.620 | 3.436 | 253.201 |
| 2 | 20.714 | 269.563 | 20.725 | 19.344 | 3.421 | 254.214 |
| Median | 20.714 | 269.563 | 20.725 | 19.344 | 3.436 | 254.214 |

Paired wall deltas: 247.784, 250.903, 248.849. Measured provider wait
250.665–250.752; main-thread CPU median 17.215 vs 15.342.
Setup varied 64.974–248.700 and cleanup 1.927–95.765, which explains why
whole-test timing is not interchangeable with profiled turn duration.

## Interpretation and use

- Wall-clock cProfile attributes time to `select.epoll.poll`. Its self time
  rose about as much as the injected provider wait, while process and main
  thread CPU remained within overlapping ranges. This is waiting, not a hot
  application function that should be refactored.
- The profiler sees only the instrumented Python thread; `process_time` also
  includes CPU in the process's memory workers, so it can exceed wall time.
  `thread_time` is main-thread CPU. Do not subtract cumulative pstats totals
  from wall time or sum overlapping cumulative call trees. Default cProfile
  wall timings include time inside blocking C functions and event-loop polls.
- For future candidate comparisons, profile stages with matched providers,
  payloads, clock and completion evidence; repeat alternating order; retain
  the no-wait arm. If the CPU column rises materially, profile that bounded
  stage and specific worker instead of optimizing the event-loop wait.
  If it is a provider or storage wait, instrument entry/return and independent
  completion/cancellation first. Native decoding, inference, device I/O,
  first-token streaming, Apple audio and acoustic cutoff need their own
  actual measures. Do not extrapolate from these three pairs to tail latencies,
  product responsiveness on the Mac, or full-suite runtime.
