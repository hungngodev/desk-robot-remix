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
See the [firmware build guide](../docs/guides/build.md) for board-specific steps.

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

Read the [handbook](../docs/README.md) for the build order, parts and
[physical trial records](../docs/records/verification.md).

## Generated records

After the locked setup above, run these from `code/` for read-only views.

```sh
uv run --no-sync python scripts/procurement_release.py --format first-robot-markdown
uv run --no-sync python scripts/procurement_release.py --format pilot-cart-markdown
uv run --no-sync python scripts/procurement_release.py --format markdown
uv run --no-sync python scripts/procurement_release.py --format csv
uv run --no-sync python scripts/emit_wiring_manifest.py
```

The machine plan owns component allocation. CI compares the generated shopping
views with their tracked copies. Follow the current [verification workflow](../.github/workflows/host-verification.yml)
for the locked dependencies, OpenCV fixture, sanitizer and firmware commands.

## Updating generated shopping views

After the locked setup above, run from `code/`.
Generate both views before replacing either tracked output; a generator failure
keeps the existing records intact.

```sh
(
set -eu
tmp_md=''
tmp_csv=''
trap 'rm -f "$tmp_md" "$tmp_csv"' EXIT
tmp_md="$(mktemp ../docs/hardware/.complete-shopping-checklist.md.XXXXXX)"
tmp_csv="$(mktemp ../docs/hardware/.fleet-components.csv.XXXXXX)"
uv run --no-sync python scripts/procurement_release.py --format markdown > "$tmp_md"
uv run --no-sync python scripts/procurement_release.py --format csv > "$tmp_csv"
if mv "$tmp_md" ../docs/hardware/complete-shopping-checklist.md &&
   mv "$tmp_csv" ../docs/hardware/fleet-components.csv &&
   uv run --no-sync python -m pytest tests/test_procurement_release.py; then
    :
else
    printf '%s\n' 'Review both generated files; restore or regenerate the pair before committing.' >&2
    exit 1
fi
)
```

Each replacement is atomic separately; the pair is not a transaction. A move or
post-replacement validation failure requires reviewing both files. Preserve intended
edits before restoring from Git, or fix the cause and rerun the complete block.
