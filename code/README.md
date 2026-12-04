# Implementation

- `firmware/` contains the robot’s head and body software.
- `laptop/` contains the Mac coordinator and speech-server integration.
- `config/` and `scripts/` contain settings and build or validation tools.
- `tests/` contains automated checks for the Mac software, simulator and
  budget and trial tools. Firmware-specific checks live with the firmware.
- `upstream/` holds local copies of the pinned source projects.

Run development commands from this folder. From the repository root, use
`cd code`. Run the main test suite with `uv run --extra dev pytest -q`.
See the [firmware build guide](../docs/guides/build.md) for board-specific steps.

Read the [handbook](../docs/README.md) for the build order, parts and
[physical trial records](../docs/records/verification.md).

## Generated records

Run these from the repository root for read-only views.

```sh
python3 code/scripts/procurement_release.py --format first-robot-markdown
python3 code/scripts/procurement_release.py --format markdown
python3 code/scripts/procurement_release.py --format csv
python3 code/scripts/emit_wiring_manifest.py
```

The machine plan owns component allocation. CI compares the generated shopping
views with their tracked copies. Follow the current [verification workflow](../.github/workflows/host-verification.yml)
for the locked dependencies, OpenCV fixture, sanitizer and firmware commands.

## Updating generated shopping views

With the locked development environment active, run from the repository root.
Generate both views before replacing either tracked output; a generator failure
keeps the existing records intact.

```sh
tmp_md="$(mktemp docs/hardware/.complete-shopping-checklist.md.XXXXXX)" && \
tmp_csv="$(mktemp docs/hardware/.fleet-components.csv.XXXXXX)" && \
trap 'rm -f "$tmp_md" "$tmp_csv"' EXIT && \
python3 code/scripts/procurement_release.py --format markdown > "$tmp_md" && \
python3 code/scripts/procurement_release.py --format csv > "$tmp_csv" && \
mv "$tmp_md" docs/hardware/complete-shopping-checklist.md && \
mv "$tmp_csv" docs/hardware/fleet-components.csv && \
trap - EXIT && \
python3 -m pytest code/tests/test_procurement_release.py
```
