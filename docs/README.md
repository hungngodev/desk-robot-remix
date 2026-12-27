# Desk Robot Remix — Handbook

One complete expressive desk pet first (camera, speech, OLED eyes, tracks, lifting claw, dedicated dock, shared read-only room station). **100% local Mac runtime — zero paid cloud infrastructure.** Multi-pet scaling is deferred until Unit 1 passes physical acceptance.

## Canonical docs

| Doc | Scope |
| --- | --- |
| [PRODUCT.md](PRODUCT.md) | Unit 1 requirements, A1–A12 + spatial retrieval acceptance, controls, safety, privacy, timed silence |
| [BRAIN.md](BRAIN.md) | 100%-local brain architecture, Model Endpoint abstraction, privacy fence, tool contract, barge-in, CLI self-tuning |
| [HARDWARE.md](HARDWARE.md) | Unit 1 BOM/MCU roles, power, PlatformIO profiles, guided first-run calibration, preserved hardware assets |
| [DECISIONS.md](DECISIONS.md) | Settled ADRs (Q1–Q43, 100%-local policy, zero shims, Great Cut, pinned history at `7323a2e47`) |

Preserved non-prose assets: [hardware/full-feature-plan.json](hardware/full-feature-plan.json) (component allocation), [hardware/wiring.md](hardware/wiring.md) (pin/bus/power wiring reference), [records/physical-trials.csv](records/physical-trials.csv) (physical trial ledger), `cad/` (meshes/STL/3MF/renders/reviews), `licenses/`.

## Quickstart

All Python commands run from `code/`:

```sh
cd code
uv sync --extra dev --python 3.11 --locked

# Restore pinned Xiaozhi checkouts (required for full host tests & Sense builds)
uv run --no-sync python scripts/restore_upstreams.py

# Run baseline host tests & lint
uv run --no-sync pytest -q -ra tests firmware/head/tests
uv run --no-sync ruff check laptop/src laptop/server/overlay laptop/server/*.py tests scripts firmware/head/*.py firmware/head/tests
```

### Local AI stack (100% local, zero paid APIs)

- **LLM / VLM:** Ollama at `http://127.0.0.1:11434` (configured via `model_endpoint_url` / `model_api_format = "ollama" | "openai"`).
- **STT:** FunASR or local Whisper.
- **TTS:** Kokoro local synthesis.
- **CLI:** `uv run --no-sync desk-robot --config config/local.toml status robot-01` (self-tuning commands in [BRAIN.md](BRAIN.md#cli--api-self-tuning)).

### Firmware builds (from repo root)

```sh
# WROOM32 body (Unit 1 targets)
uvx --from platformio==6.1.18 pio run -d code/firmware/body -e esp32_full
uvx --from platformio==6.1.18 pio run -d code/firmware/body -e esp32_stepper
uvx --from platformio==6.1.18 pio run -d code/firmware/body -e esp32_dc_full
uvx --from platformio==6.1.18 pio run -d code/firmware/body -e esp32_vl53l0x_bench
uvx --from platformio==6.1.18 pio run -d code/firmware/body -e esp32_servo_center_bench

# XIAO nRF52840 shared room station
python3 code/scripts/verify_room_station_dependencies.py --install-transitives xiao_nrf52840_room_bench xiao_nrf52840_room_full
uvx --from platformio==6.1.18 pio run -d code/firmware/room_station -e xiao_nrf52840_room_bench
uvx --from platformio==6.1.18 pio run -d code/firmware/room_station -e xiao_nrf52840_room_full
python3 code/scripts/verify_room_station_dependencies.py --verify-adapted-drivers xiao_nrf52840_room_bench xiao_nrf52840_room_full

# Dock IR beacon
uvx --from platformio==6.1.18 pio run -d code/firmware/dock -e bench_nano_dock_01

# XIAO ESP32S3 Sense head (requires pinned ESP-IDF 6.1 environment)
bash code/scripts/build_head.sh --board sense

# Body & room station C++ host sanitizer checks
cmake -S code/firmware/body -B /tmp/body-host -DBODY_SANITIZERS=ON -DCMAKE_BUILD_TYPE=Debug
cmake --build /tmp/body-host --parallel 2 && ctest --test-dir /tmp/body-host --output-on-failure --no-tests=error
python3 code/scripts/verify_room_station_host.py
```

Read-only WROOM USB inspection (motors disconnected/on stand):
`uv run --extra dev python scripts/serial_bench.py --port /dev/ttyUSB0 --inspect --samples 10`

## Repo map

| Path | Responsibility |
| --- | --- |
| `code/laptop/src/desk_robot/` | Mac brain, memory (SQLite FTS5), runtime, attention, vision, route planner, API, CLI |
| `code/laptop/server/` | Xiaozhi server overlay, native voice/tool bridge, Kokoro binding |
| `code/firmware/head/` | XIAO ESP32S3 Sense ESP-IDF 6.1 overlay (OLED eyes, PDM/AEC, MAX98357A, camera, UART) |
| `code/firmware/body/` | ESP32-WROOM-32 PlatformIO firmware (28BYJ-48/ULN2003, 2×MG90S, 8×VL53L0X, MPU6050, safety latch) |
| `code/firmware/room_station/` | Shared read-only XIAO nRF52840 station (SCD40, BME688, LD2410C, optional soil) |
| `code/firmware/dock/` | Classic NEC IR dock beacon (`bench_nano_dock_01..05`) |
| `code/scripts/` | Hardware bench, calibration, capture, upstream restore, verification scripts |
| `code/tests/` | Host pytest suite (unit, integration, concurrency, CI invariants) |
| `.github/workflows/host-verification.yml` | CI: mac-fast, python-and-head-host, body-platformio, body-host, sense-idf |
| `docs/` | 5 canonical docs + `hardware/`, `records/`, `cad/`, `licenses/` |

Historical research, audits, procurement scripts, and retired guides live in Git history at [`7323a2e47`](https://github.com/hungngodev/desk-robot-remix/tree/7323a2e477a59699e3b51a78c74e65644c2b40bc).
