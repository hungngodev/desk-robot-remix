# Desk Robot Remix — Handbook

One complete expressive desk pet first (camera, speech, OLED eyes, tracks, lifting claw, dedicated dock, shared read-only room station). **100% local Mac runtime — zero paid cloud infrastructure (`aliyun-volcengine` removed).** Multi-pet scaling is deferred until Unit 1 passes physical acceptance.

## Canonical docs

| Doc | Scope |
| --- | --- |
| [PRODUCT.md](PRODUCT.md) | Unit 1 requirements, startup defaults (`motion_enabled=False`), A1–A12 + spatial retrieval acceptance, safety, privacy |
| [BRAIN.md](BRAIN.md) | 100%-local brain architecture, open-source patterns, privacy fence, 7 tools, `BehaviorConstraints`, CAS state machine, CLI |
| [brain-map.html](brain-map.html) | Offline interactive SVG brain map (Live Loop, 7 Tools, Privacy & Priority Ladder, Standing-Intent CAS & Forgetting) |
| [HARDWARE.md](HARDWARE.md) | Unit 1 BOM/MCU roles, head `ExpressionStyle`/NVS `dr_expr`/`playback_completed_seq`, WROOM auto-discovery, calibration |
| [DECISIONS.md](DECISIONS.md) | Settled ADRs (ADR-01..08, Q1–Q43, 100%-local policy, zero shims, Great Cut, pinned history at `7323a2e47`) |

Preserved non-prose assets: [hardware/full-feature-plan.json](hardware/full-feature-plan.json) (component allocation), [hardware/wiring.md](hardware/wiring.md) (pin/bus/power wiring reference), [records/physical-trials.csv](records/physical-trials.csv) (physical trial ledger), `cad/` (meshes/STL/3MF/renders/reviews), `licenses/`.

[Try the 3D desk](../code/README.md#inspect-the-3d-desk) · [Check the first-unit cart](hardware/pip-cart.md) · [Pair a Sense](../code/README.md#pair-and-start-one-physical-pip)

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
- **Speech input:** The virtual pet uses the native Mac helper. The Sense bridge has a separate recognition path. See [local setup](../code/README.md#prepare-local-speech-and-reasoning-on-a-mac).
- **TTS:** Kokoro local synthesis.
- **CLI:** Start `uv run --no-sync desk-robot launch` (single virtual pet, `/ui` face & desk controls, Motion off). While it runs, use another terminal in `code/` for `uv run --no-sync desk-robot --config config/virtual-pet.toml pet list` and the other [self-tuning commands](BRAIN.md#cli--api-self-tuning). For a running paired pet, use the same profile it was started with instead (pairing creates `config/local.toml` by default).
- **Startup defaults:** `motion_enabled=False` (Q7 `L190553`), `pet_autostart_enabled=True`, `fleet_text_auto_fanout_enabled=False` (Q41), `mac_attention_enabled=False` (Q15).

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

Read-only WROOM USB inspection from `code/` (motors disconnected/on stand):
`uv run --extra dev python scripts/serial_bench.py --port /dev/ttyUSB0 --inspect --samples 10`

## Repo map

| Path | Responsibility |
| --- | --- |
| `code/laptop/src/desk_robot/` | Unified `PetBrain`, `TurnState`, `ActiveToolRegistry`, SQLite FTS5/ACT-R memory, `mac_attention`, vision, route planner, API, CLI |
| `code/laptop/server/` | 100%-local Xiaozhi server overlay, per-`device_id` speaker lock bridge, Kokoro binding |
| `code/firmware/head/` | XIAO ESP32S3 Sense ESP-IDF 6.1 overlay (OLED eyes, `dr_expr` NVS `ExpressionStyle`, `kVadOnset`, `playback_completed_seq`, PDM/AEC, MAX98357A, camera, UART) |
| `code/firmware/body/` | ESP32-WROOM-32 PlatformIO firmware (28BYJ-48/ULN2003, 2×MG90S, 8×VL53L0X, MPU6050, optional-accessory auto-discovery, safety latch) |
| `code/firmware/room_station/` | Shared read-only XIAO nRF52840 station (SCD40, BME688, LD2410C, optional soil) |
| `code/firmware/dock/` | Classic NEC IR dock beacon (`bench_nano_dock_01..05`) |
| `code/scripts/` | Hardware bench, calibration, capture, upstream restore, verification scripts |
| `code/tests/` | Host pytest suite (unit, integration, concurrency, CI invariants) |
| `.github/workflows/host-verification.yml` | CI: mac-fast, python-and-head-host, body-platformio, body-host, sense-idf |
| `docs/` | 5 canonical docs + offline `brain-map.html` + `hardware/`, `records/`, `cad/`, `licenses/` |

Historical research, audits, procurement scripts, and retired guides live in Git history at [`7323a2e47`](https://github.com/hungngodev/desk-robot-remix/tree/7323a2e477a59699e3b51a78c74e65644c2b40bc).
