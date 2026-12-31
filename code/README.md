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

## Prepare local speech and reasoning on a Mac

Skip installation if both services already pass the launch check. Downloads
need internet access. Inference runs locally. Keep both service terminals open.

1. Install [Ollama for Mac](https://ollama.com/download/mac). With its desktop
   server closed, start a [local-only server](https://docs.ollama.com/faq)
   in the first terminal. The tested server was 0.40.26.

   ```sh
   OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 ollama serve
   ```

2. From `code/` in a second terminal, download [Qwen3 8B](https://ollama.com/library/qwen3:8b)
   and prepare [Kokoro-FastAPI v0.11.0](https://github.com/remsky/Kokoro-FastAPI/tree/38426e128e7cd3282ebd25e37bbe213304785256)
   once. The release includes the preset voice `af_heart`.

   ```sh
   OLLAMA_HOST=127.0.0.1:11434 ollama pull qwen3:8b
   mkdir -p ../.tools
   git clone --depth 1 --branch v0.11.0 https://github.com/remsky/Kokoro-FastAPI.git ../.tools/kokoro
   cd ../.tools/kokoro
   uv sync --locked --extra cpu --python 3.11
   .venv/bin/python docker/scripts/download_model.py --output api/src/models/v1_0
   ```

3. Start the CPU voice service from that Kokoro directory. On later launches
   skip the downloads and use `cd ../.tools/kokoro` from `code/`.

   ```sh
   USE_GPU=false PYTHONPATH="$PWD:$PWD/api" MODEL_DIR=src/models \
   VOICES_DIR=src/voices/v1_0 WEB_PLAYER_PATH="$PWD/web" \
   HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1 \
   .venv/bin/python -m uvicorn api.src.main:app --host 127.0.0.1 --port 8880
   ```

4. From `code/` in a third terminal, run `uv run --no-sync desk-robot launch --check-only`.
   Confirm a model decision and `voice_synthesis` set to `wav` before using
   personal inputs. If the local check fails, verify that the service on port
   11434 reports `cloud.disabled` as true at `/api/status`. For a speech
   failure, check port 8880, the model files and voice. The check does not
   test acoustics. Use Control-C to stop each service you started.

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

### Choose a name, voice and character

Pip works with the defaults. To personalize the pet, leave the app running
and use a second terminal in `code/`. Check the current revision with
`show`. The example assumes a new profile at revision 0.

```sh
uv run --no-sync desk-robot --config config/virtual-pet.toml pet show robot-01
uv run --no-sync desk-robot --config config/virtual-pet.toml pet edit robot-01 \
  --expected-revision 0 --name Mochi --voice af_bella \
  --character "You are Mochi, an observant desk companion." --dry-run
```

The preview prints the proposed settings and saves nothing. Stop here to
cancel. Choose a voice installed in your local Kokoro service. Remove
`--dry-run` to save. A stale revision leaves the newer edit intact. Use
`show` again before retrying. Reload the dashboard to see the new title.
The name and voice follow the same pet ID after restart. Motion stays off.
Restore the original settings with
`uv run --no-sync desk-robot --config config/virtual-pet.toml pet undo robot-01 0`.
[The full command list](../docs/BRAIN.md#cli-commands-implemented-in-clipy)
also covers preferences, reminders and history.

### Inspect the 3D desk

Install the optional lab once. Run these commands in `code/` with the same
local model and speech services as the normal pet.

```sh
uv sync --extra dev --extra lab --python 3.11 --locked
uv run --no-sync desk-robot launch --world mujoco --check-only
uv run --no-sync desk-robot launch --world mujoco
```

The check renders a disposable desk, requests a model decision and synthesizes
a sample without opening the microphone. Look for `virtual_world=mujoco`, a
model decision and `voice_synthesis=wav`. This does not test audible playback.
With the UI open, choose **Inspect simulated cameras**. Compare Pip's view with
the operator's overhead image, move or hide the keys and inspect again. Leave
the real Camera off to try this with no webcam. Only the onboard view feeds
simulated vision. The Mac voice session can run with `--no-browser`.

For isolated experiments add `--memory-dir data/private/lab` to both launches.
After a normal shutdown the desk restores its objects and obstacles. Previous
motion, sensor evidence and docking state expire. MuJoCo supplies the images
and eight range rays. Motion uses the bounded virtual controller. Grip forces,
slip, electrical loads and stopping distances still require independent checks.

### Check visibility and pickup without devices

After installing the lab, run these commands from `code/`. They require no model, camera, microphone or robot.

```sh
uv run --no-sync python scripts/evaluate_desk_view.py --hz 30
uv run --no-sync python scripts/evaluate_desk_view.py --hz 30 --eye-distance-mm 800
uv run --no-sync pytest -q tests/test_desk_lab.py tests/test_spatial_projection.py
```

The seven-second synthetic trace credits 1.75 and 1.25 seconds to two 100 mm cells. A gap, clipped point, occlusion and off-desk target account for the other four seconds. At 800 mm the hypothetical eye leaves the view and all seven seconds remain unknown. This measures geometric visibility only.

The interactive [pickup fixture](config/calibration.virtual.json) uses both renderers’ 320 × 240 lens geometry. The four pixel correspondences project a 10 mm reference plane at ±20 mm lateral and 70 and 110 mm forward. The small acceptance region covers stationary pickup and replacement. The 200 × 200 [scripted fixture](config/calibration.simulation.json) stays separate. Both are simulation-only.

Run the [controller replay](tests/test_desk_lab.py) with one centered red key or wrapped candy 80 mm ahead. Each scenario checks fresh simulated jaw readings, consistent appearance, upward movement in the image and a stable position after release. Multiple keys and targets outside the calibrated area fail before closing. The [experiment notes](../docs/brain-renovation-plan.md#what-changed-in-the-replay) explain why a simulated hold cannot establish actual contact, grip strength or travel with a load.

## Pair and start one physical Pip

Run these commands from `code/`. Use the actual Sense Wi-Fi **station** MAC and
its reserved private LAN IPv4 address. Set `SENSE_MAC` and `SENSE_IP` to those
values. Set `MAC_LAN_IP` to the Mac’s LAN IPv4 address. The two addresses have
different jobs. The Mac contacts the Sense on port 8081. The Sense gets
Xiaozhi connection settings from the Mac on port 8003.

### Prepare the local profile offline

```sh
uv run --no-sync desk-robot pair --check-only \
  --head-ip "${SENSE_IP:?Set SENSE_IP}" --device-id "${SENSE_MAC:?Set SENSE_MAC}"
uv run --no-sync desk-robot pair --head-ip "$SENSE_IP" --device-id "$SENSE_MAC"
uv run --no-sync desk-robot serve --check-only
```

The first check writes nothing. Pairing creates an owner-only `config/local.toml`
for `robot-01` and adds missing generated credentials to `config/local.env`.
It preserves existing tokens and refuses to replace an existing profile.
If already paired, skip both pair commands. Review the existing profile and
run `serve --check-only`. This validates local configuration and credentials
without opening a socket, starting the server, probing the head or verifying
physical connectivity. Keep both files private. Always boot with `motion_enabled = false`.
Leave the motor backend unset until the physical checks in the
[hardware guide](../docs/HARDWARE.md) are complete.

### Prepare the Sense and speech server

Restore the pinned upstreams once. The firmware wrapper uses a clean ESP-IDF
checkout at the [locked revision](toolchain-lock.json) and the project-local
`.tools/esp-idf`, `.tools/idf-tools` and `.tools/sdk-bootstrap/bin/python`
under the repository root. For fresh build directories, run

```sh
uv run --no-sync python scripts/restore_upstreams.py
uv run --no-sync python firmware/head/install_overlay.py \
  --upstream upstream/xiaozhi-esp32 --output firmware/head/build/xiaozhi-sense
uv run --no-sync python laptop/server/install_overlay.py \
  --upstream upstream/xiaozhi-esp32-server --output laptop/server/build/xiaozhi
uv run --no-sync python laptop/server/configure.py --server-ip "${MAC_LAN_IP:?Set MAC_LAN_IP}"
uv run --no-sync python firmware/head/private_config.py \
  --robot robot-01 --server-ip "${MAC_LAN_IP:?Set MAC_LAN_IP}"
bash scripts/build_head.sh --private
```

Sense is the default for all three head commands. Other boards need an
explicit `--board` at each step and their own build copies. For an existing
Sense copy, [check the overlay](firmware/head/sense/README.md#build-only)
and preserve any private settings before refreshing it. Skip `configure.py`
if the server’s private `data/.config.yaml` already exists. Keep device
authentication enabled with an empty bypass list and verify the Mac’s LAN IPv4
in its WebSocket URL. The server’s private auth key is separate from the
head bearer in `local.env`. The private image embeds that bearer. Keep the
image and build tree private. This command compiles only. Continuous microphone
and raw PCM capture remain off. A public build without `--private` lacks
Pip’s bearer.

### Start and check the coordinator

After separate hardware commissioning, start the local model and voice
services described in the [handbook](../docs/README.md#local-ai-stack-100-local-zero-paid-apis).
Use the Xiaozhi environment containing its server dependencies, Silero VAD and
SenseVoiceSmall models. Set `XIAOZHI_PYTHON` to that environment’s Python
executable. Run the first two commands in separate terminals and keep both
running. The last command requests live status.

```sh
"${XIAOZHI_PYTHON:?Set XIAOZHI_PYTHON}" laptop/server/run_server.py
uv run --no-sync desk-robot serve
uv run --no-sync desk-robot status robot-01
```

Bare `serve` requires a single paired hardware profile. Use `--config PATH`
before `serve` to select an explicit fleet or simulation. Remove unbuilt
heads from hardware profiles. Never use an example file as a live fleet.
Stop the coordinator first so it can request motor halt and speaker flush
while the speech bridge is still available.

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
- Check that Node.js is on your PATH with `node --version`. The generated
  dashboard JavaScript tests skip when Node.js is unavailable. They run
  without an npm install.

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
(
set -eu
reports="$(mktemp -d)"
reports="$(cd "$reports" && pwd -P)"
uv run --no-sync python scripts/verify_system.py --suite body --report "$reports/body.json"

# Run deterministic hardware-free whole-session virtual replay (S01–S15 + Phases 2–6)
uv run --no-sync python scripts/verify_system.py --suite virtual --report "$reports/virtual.json"
)

# Read-only WROOM USB inspection (motors disconnected / on stand)
uv run --no-sync python scripts/serial_bench.py --port /dev/ttyUSB0 --inspect --samples 10

# Inspect long-term projects
uv run --no-sync desk-robot --config config/virtual-pet.toml pet projects robot-01
```

To inspect one interaction, set `outcome_id` to its actual ID and run the following command.

```sh
uv run --no-sync desk-robot --config config/virtual-pet.toml pet inspect-outcome robot-01 "${outcome_id:?Set outcome_id first}"
```

The machine plan [full-feature-plan.json](../docs/hardware/full-feature-plan.json) and
[wiring.md](../docs/hardware/wiring.md) own component allocation and pin/bus/power wiring.
Follow the current [verification workflow](../.github/workflows/host-verification.yml)
for the locked dependencies, OpenCV fixture, sanitizer, and firmware build commands.
