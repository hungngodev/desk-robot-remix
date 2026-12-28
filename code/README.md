# Implementation

- `firmware/` contains the robot’s head and body software.
- `laptop/` contains the Mac coordinator and speech-server integration.
- `config/` and `scripts/` contain settings and build or validation tools.
- `tests/` contains automated checks for the Mac software, simulator and
  budget and trial tools. Firmware-specific checks live with the firmware.
- `upstream/` holds local copies of the pinned source projects.

Run development commands from this folder. From the repository root, use
`cd code`. Install the locked environment with
`uv sync --extra dev --python 3.11 --locked`, then run the local baseline with
`uv run --no-sync pytest -q -ra`. The summary shows skip reasons; it does not
make skipped tests fail.
See the [handbook](../docs/README.md) and [hardware reference](../docs/HARDWARE.md) for board-specific steps.

## Launch one virtual pet locally

Run the single local virtual pet (`robot-01`, Pip) with no physical hardware,
Motion defaulting **off** on startup, and 100% local defaults (`config/virtual-pet.toml`):

```sh
uv run --no-sync desk-robot launch
```

Useful options:
- `--check-only` — probe local model/speech readiness, auto-create missing `0600` credentials, and print status JSON without starting the server.
- `--port <port>` — bind to another loopback port if `8765` is busy.
- `--memory-dir <path>` — isolate virtual replay data from your owner profile.
- `--no-browser` — start the server without opening the `/ui` view automatically.
- `--start-ollama` — optionally start local `ollama serve` if unreachable (only session-started processes stop on exit).

## Host test coverage

The baseline collects the same test directories as the **Python and head host
tests** job in [Host verification](../.github/workflows/host-verification.yml),
but the dev dependencies alone do not supply all its fixtures. For comparable
coverage, follow that job’s lint and environment checks:

- Use the [hash-pinned headless OpenCV wheels](requirements-ci-opencv.txt)
  only on Linux x86-64. Confirm `cv2` imports and the installed package matches
  the pin. The vision extra is not a substitute. On a Mac, use the Linux CI
  result for that revision rather than installing these wheels.
- Verify both Xiaozhi checkouts (server and device) at the commits in the
  workflow. The host tests also need OpenSCAD, cJSON headers and pkg-config.

From `code/`, run `uv run --no-sync pytest -q -ra tests firmware/head/tests`.
Report missing fixtures and skipped checks. A skipped required test leaves
that coverage unverified. Host results do not cover the firmware builds.

Read the [handbook](../docs/README.md) for the build order, parts, [brain guide](../docs/BRAIN.md), and
[physical trial records](../docs/records/physical-trials.csv).

## Verification & hardware checks

After the locked setup above, run these from `code/`:

```sh
# Restore pinned Xiaozhi source checkouts (required for full host tests & Sense builds)
uv run --no-sync python scripts/restore_upstreams.py

# Run verification suites (python, body, wroom, sense, room, dock, virtual, or all)
uv run --no-sync python scripts/verify_system.py --suite body --report /tmp/body-report.json

# Run deterministic hardware-free whole-session virtual replay (S01–S15 + Phases 2–6)
uv run --no-sync python scripts/verify_system.py --suite virtual --report "$(cd "$(mktemp -d)" && pwd -P)/virtual-report.json"

# Read-only WROOM USB inspection (motors disconnected / on stand)
uv run --no-sync python scripts/serial_bench.py --port /dev/ttyUSB0 --inspect --samples 10

# Inspect selected interaction outcomes and long-term projects
uv run --no-sync desk-robot --config config/virtual-pet.toml pet projects robot-01
uv run --no-sync desk-robot --config config/virtual-pet.toml pet inspect-outcome robot-01 <outcome_id>
```

The machine plan [full-feature-plan.json](../docs/hardware/full-feature-plan.json) and
[wiring.md](../docs/hardware/wiring.md) own component allocation and pin/bus/power wiring.
Follow the current [verification workflow](../.github/workflows/host-verification.yml)
for the locked dependencies, OpenCV fixture, sanitizer, and firmware build commands.
