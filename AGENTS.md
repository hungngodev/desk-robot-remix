# Working on Desk Robot Remix

Canonical docs: [handbook](docs/README.md) · [interactive brain map](docs/brain-map.html) · [product](docs/PRODUCT.md) · [brain](docs/BRAIN.md) · [hardware](docs/HARDWARE.md) · [decisions](docs/DECISIONS.md).
Preserved hardware data: [full-feature-plan.json](docs/hardware/full-feature-plan.json) · [wiring.md](docs/hardware/wiring.md) · [physical-trials.csv](docs/records/physical-trials.csv).
Retired research/audit docs live in Git history at [`7323a2e47`](https://github.com/hungngodev/desk-robot-remix/tree/7323a2e477a59699e3b51a78c74e65644c2b40bc).

## Core rules

- **100% local infra, zero paid cloud APIs/SDKs.** `aliyun-volcengine` and cloud streaming profiles are removed. Default `model_endpoint_url` is `http://127.0.0.1:11434` (`ollama | openai` format). Non-loopback endpoints enforce the strict memory privacy fence (`mac_attention_advisory`, `preferences`, `habits`, `ideas`, `memories`, `standing_intents` + Q21 local recall answer; see [BRAIN.md](docs/BRAIN.md#single-model-endpoint--remote-url-privacy-fence)). Never silently switch providers.
- **Single-pet first.** Build and qualify one complete pet before multi-pet scheduling. Preserve per-pet seams (`robot_id`, separate SQLite file, `speaker_lock_for(device_id)`, `pet._speech_tasks[robot_id]`).
- **Default to discretion, zero behavioral cages.** `pet_autostart_enabled=True`, `fleet_text_auto_fanout_enabled=False` (Q41 private by default), `mac_attention_enabled=False` (Q15 opt-in). `deep_focus` and Mac attention are **advisory only**; zero `"prefer silence"` prompt bias. `BehaviorConstraints` ships all inactive by default (`backoff_enabled=False`, `dedup_window_s=0.0`, `max_utterance_chars=None`, `activity_interval_s=None`).
- **One canonical path, zero compat shims.** Delete superseded v1/v2 code, aliases, legacy flags, and fallback branches; update all callers, siblings, and tests together.
- **Subtract before you add.** Validate external data once at the boundary into typed models (`NamedTuple` / `@dataclass(frozen=True, slots=True)`). Avoid deep `if/elif` trees and micro-churn PRs.
- **Mandatory sibling & caller sweep:** grep every caller and duplicate helper across `code/` before editing any signature, return shape, regex, CLI option, or error string.
- **Deterministic tests only:** no real wall-clock `asyncio.sleep`, tight sub-second timeouts, or un-mocked disk latency in unit tests.
- **Full-tree Git hygiene:** work on an isolated branch, inspect every changed/deleted path before committing, preserve hidden files, licenses, and [partial-tree recovery reference](https://github.com/hungngodev/desk-robot-remix/commit/46561a373011be5eaa4fd184e9832de2c3225294).

## Runtime & hardware boundaries

- **Mac** owns the single canonical `PetBrain` orchestration loop (`TurnState`, 7-tool `ActiveToolRegistry`: `look`, `inspect`, `recall`, `express`, `remind`, `idea`, `approach`), per-pet SQLite memory (FTS5 + ACT-R Petrov O(1) + standing-intent CAS), opt-in `collect_mac_attention()` advisory polling, live `BehaviorConstraints` sync, speech priority (`STOP 0 > human speech 1 > tool reply 2 > initiative 3`), live `KokoroHeadSpeaker` playback-receipt tracking (`last_playback_confirmed` / `playback_completed_seq` with uint32 wrap), tool-authenticated voice-turn routing (`POST /v1/pet/{robot_id}/voice-turn`), and operator permissions.
- **XIAO ESP32S3 Sense** owns camera, PDM mic/AEC (16 kHz), MAX98357A speaker (32 kHz), OLED eyes (`GET/POST /api/expression_style` NVS `dr_expr`, mid-speech `kVadOnset` listening eyes, optional RGB mood LED separate from privacy/fault LED), `playback_completed_seq` in `/api/status`, and UART bridge.
- **ESP32-WROOM-32** owns local motor inhibition, watchdogs (500 ms / 200 ms moving), 250 ms drive pulse cap, NC bumper, fuel/dock lockouts, safe optional-accessory auto-discovery, `<1904`-byte UART status frames (`kReplyCapacity=1904`), and USB-only `rearm`.
- **Startup motion invariant (Q7 `L190553`):** `motion_enabled=False` on startup; pickup is always request-only (`pickup_authorized=False`).
- **Drivetrain:** retain **28BYJ-48 + ULN2003** with `DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED=0` (and DC cutoff flag `0`) until independent fail-low rail cutoff is physically measured. All 8 `VL53L0X` lanes (`0x70`) and `0x71` accessory separation stay intact.
- **No new Adafruit hardware purchases.** Use $300 delivered as a flexible target for Unit 1. Prefer common, compatible parts and explain any premium over the cheapest viable basket.
- **Privacy:** raw audio/video persistence OFF by default; `"don't remember this"` cascades `forget_linked_context` (`short_lived_ideas`, `standing_intents`, `interaction_outcomes`); 7-day brief outcome history; models supply evidence only, never motor authority.

## Verification

From `code/`:

```sh
uv sync --extra dev --python 3.11 --locked
uv run --no-sync ruff check --no-cache <changed-files>
uv run --no-sync ruff check --no-cache --select F401,F821 laptop/src
uv run --no-sync pytest -q -ra <affected-tests>
```

Full CI matrix (including Xiaozhi checkouts, OpenSCAD, cJSON, pinned headless OpenCV, Body CMake UBSan, PlatformIO, and ESP-IDF 6.1 Sense build) is defined in [.github/workflows/host-verification.yml](.github/workflows/host-verification.yml). Distinguish source/compile evidence from physical measurements in [physical-trials.csv](docs/records/physical-trials.csv).
