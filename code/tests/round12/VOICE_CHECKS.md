# Round 12 independent voice and timing checks

Baseline: `d38096cc279665b5fb2019cc87660a3e2575c609`.
Host Linux/Python 3.11.18, pytest 9.2.0, locked dev+lab environment.
No credentials, network model, microphone, physical head, paid service, or production edits.
Use a disposable environment with a fully synced/pinned checkout. Do not use a live pet's memory.
These modules intentionally have non-default pytest filenames.

## Reproduce

From the repository's `code/` directory, with the existing locked virtual environment
and FFmpeg containing its Flite audio source filter (the recorded build was Debian
FFmpeg 7.1.6):

```sh
ffmpeg -hide_banner -filters | grep flite
export PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
export PYTHONPATH=.:laptop/src:tests:scripts:tests/round12
.venv/bin/ruff check --no-cache --config pyproject.toml \
  tests/round12/voice_checks.py tests/round12/prelift_trace.py
.venv/bin/python -m pytest --asyncio-mode=auto -p pytest_asyncio.plugin \
  -p no:cacheprovider -p prelift_trace -vv -ra -s --durations=0 \
  tests/round12/voice_checks.py \
  tests/test_control.py::test_hardware_pickup_fails_promptly_on_slip_during_lift_and_hold
```

No generated audio is written to disk. The FFmpeg source is a finite deterministic
synthetic English input, not a substitute for online or native recognition.
A missing Flite filter is an explicit dependency failure, not a skipped success.

For actual installed Xiaozhi path controls, **also require the pinned upstream
Xiaozhi server checkout** (`d9c2e8c5d92627b670dec57d72a07a4226a410a3`).
Do not let the test create changes in that checkout; its installer fixture copies
the flat files to pytest's disposable temporary directory.

```sh
.venv/bin/python -m pytest --asyncio-mode=auto -p pytest_asyncio.plugin \
  -p no:cacheprovider -vv -ra --durations=0 \
  tests/test_native_omni_xiaozhi.py::test_possible_speech_ducks_only_current_native_pcm_until_release \
  tests/test_server_bridge.py::test_pinned_silero_window_stops_once_without_losing_opening_pcm
```

Those eight unchanged controls passed with the pinned upstream present. Earlier five
FileNotFoundError failures when upstream was absent were setup failures, not gain
or cancellation failures. Their underlying VAD probability responses and codec
paths are fakes: they prove installed dispatch/voting/PCM gain logic, not learned
detector accuracy or digital/acoustic device cutoff.

## Evidence boundaries

- Synthetic streams: English Flite speech, zero silence, a 416 ms internal pause,
  playback-only echo, speech mixed with playback, exact additive echo subtraction,
  and single-frame reference misalignment. The RMS comparator supplies strict
  Boolean votes; the real bridge's 3-of-5 vote input, duck candidate and interruption
  functions then run. The exact synthetic reference is an intentionally favorable
  oracle, **not an implemented or qualified AEC**. At 32 ms frame offsets:
  clean first human activity was 256, speech start 320 and end 3488. The
  robot-only raw-energy case sent a synthetic STOP at 64, exact subtraction
  suppressed it, and a misaligned reference again falsely stopped. Overlap with
  exact subtraction had first duck candidate at 256 and STOP at 320 while
  preserving opening PCM in the real pre-roll buffer. Media offsets are not
  wall-clock latency; the recorded host monotonic stages are separate. Socket
  send is not device receipt or physical silence.
- First launch: actual authenticated ASGI routes, SQLite, same single pet and
  fresh Runtime. Save Unicode profile and preference; independent Camera/Mic
  permissions persist while Motion resets OFF. Empty selected-model inventory
  and provider 503 do not fabricate output, optional optical pulse absence
  remains unavailable without preventing the voice session; typed timer creates
  once despite exact retry and remains private and armed after reopen. Synthetic
  MacVoice ASR envelope creates and corrects a separate reminder, suppresses
  same phrase replay, retains only current playback receipt despite stale
  completion, and a backchannel becoming a correction stops the current clip.
  The provider and playback completion are scripted; the Mac audio stack and
  actual model remain unverified.
- Held search: a real FTS5 search of a witnessed synthetic row finishes on the
  worker but its result is held before return. A newer native correction reaches
  fresh playback and confirmation before release; old result cannot speak and
  the independently stored witness remains. This is a held storage result, not
  a real disk-lock contention benchmark.
- Quiet diagnostic: the same scheduler opportunity without Quiet reaches two
  model requests, creates one private project and emits no audio. Manual Quiet
  currently defers before model admission with zero requests and projects.
  This pins observed behavior, not a decision to forbid private work in future;
  if approved semantics change, revise this comparison intentionally.
- Keepalive: 5 repetitions per arm in alternating order. Each guard arm uses
  a fresh fixture and unchanged deadlines on one perf_counter clock. Missing
  ACK stalls the command; a 450 ms non-yielding interval starts after the first
  real host ACK; 50 ms is the passing control. Reported 5/5 expected outcomes
  per arm; both delayed failures fail and HALT is acknowledged by the fake.
  The deliberate loop sleep isolates scheduling; does not attribute the duration
  of real MuJoCo rendering to rendering rather than OS/driver/load.
  No physical UART or WROOM timing was measured.

Illustrative run of the alternating discriminator, ms (setup and teardown also
printed separately by pytest; these are admission-to-terminal, not suite speed):

| Case | Repetition 0 | 1 | 2 | 3 | 4 | Median / range |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Stalled command | 401.426 | 402.366 | 404.383 | 429.486 | 402.116 | 402.366 / 401.426–429.486 |
| 450 ms loop block | 451.109 | 480.529 | 451.337 | 451.440 | 451.868 | 451.440 / 451.109–480.529 |
| 50 ms loop block | 2002.875 | 2004.257 | 2001.640 | 2001.248 | 2017.166 | 2002.875 / 2001.248–2017.166 |

Long-block second host ACK gap 450.597–473.603 ms (median 450.771);
second virtual command service only 0.021–0.861 ms (median 0.026).
Stalled command produced no ACK at all. Short-block second ACK gap
100.739–101.023 ms (median 100.814). No safety threshold change or
performance speedup is inferred from these unlike outcome durations.

The traced original pre-lift slip fixture of both arms reaches `lift 110`
and the original slip-failure assertions. In one run lift entries were
286.990/318.507 ms, so the earlier pre-lift timeout was not reproduced
and cannot be ascribed to the injected slip. Do not remove the real ACK
negative or conflate the fixture's virtual grasp clock with wall-time deadlines.

Round 11's release-only speaker queue comparison and task-specific dock-hook
replacement are separately retained in the Round 11 tracker. They were not
re-benchmarked unchanged here. Do not freeze the shared inference clock before
confirmed speaker entry, or remove the delayed/expired/control pairs.
