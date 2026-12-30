# Decisions (ADR Log)

Compact log of durable architecture, product, and hardware decisions.

## Core ADRs

| ADR | Decision & rationale |
| --- | --- |
| **ADR-01 · 100% local infra** | **Zero paid cloud APIs, SDKs, or external inference subscriptions.** `aliyun-volcengine`, `DASHSCOPE_API_KEY`, `VOLCENGINE_TTS_*`, and `aliyunbl_stream.py` removed. Mac runs STT (FunASR/Whisper), TTS (Kokoro), VLM, and LLM (Ollama default). Single `model_endpoint_url` abstraction (`ollama \| openai` format, optional `model_api_key_env`) enables pointing at any compatible server without duplicating provider stacks. Non-loopback URLs hit a hard memory privacy fence (`mac_attention_advisory`, `preferences`, `habits`, `ideas`, `memories`, `standing_intents` + Q21 local recall answer). Supersedes earlier cloud-mode proposals (Q17/Q20/Q22/Q23). |
| **ADR-02 · Single-pet first** | Build, test, and physically qualify **one complete pet** (+ dock + shared room station) before multi-pet behavior. Retain per-pet seams (`robot_id`, per-pet SQLite, `speaker_lock_for(device_id)`, `pet._speech_tasks[robot_id]`, attributed sharing with `fleet_text_auto_fanout_enabled=False`) without maintaining premature fleet orchestration bloat. |
| **ADR-03 · Zero compat shims** | Project has not shipped. Maintain **one canonical path per feature**; delete superseded v1/v2 aliases, dead flags, and fallback branches, updating all callers and tests together. |
| **ADR-04 · Great Cut (2026-12-27)** | Collapsed 60+ sprawling docs/guides/plans/audits into 5 canonical docs (`README`, `PRODUCT`, `BRAIN`, `HARDWARE`, `DECISIONS`) plus offline [brain-map.html](brain-map.html), keeping CAD, licenses, `full-feature-plan.json`, `wiring.md`, and `physical-trials.csv`. Deleted 21 procurement/audit/preflight-theater scripts (45 → 24) and 10 superseded PlatformIO lab/Feather profiles. Eliminated CI ledger-diff theater while preserving real build, sanitizer, privacy, and integrity checks. |
| **ADR-05 · Guided setup > manual flags** | Normal operation exposes `Motion`, `Camera`, `Mic Mute`. Replace manual `*_qualified` attestation flags with persisted first-run setup measurements and WROOM runtime optional-accessory auto-discovery, while keeping local WROOM safety/cutoff/watchdog enforcement unchanged. |
| **ADR-06 · Safety & authority split** | Mac owns orchestration, memory, and scheduling. XIAO Sense owns camera/PDM/AEC/OLED/speaker (`dr_expr` NVS `ExpressionStyle`, mid-speech `kVadOnset` listening eyes, `playback_completed_seq`, optional RGB mood LED separate from privacy/fault LED). WROOM32 owns local motor inhibition, watchdog, cliff/bumper/fuel/dock interlocks, and USB-only `rearm`. **`motion_enabled=False` fresh-tap startup invariant (Q7 `L190553`)** always disarms on boot. Models never arm motors or authorize pickup (`pickup_authorized=False`). |
| **ADR-07 · Adopted open-source patterns** | **OpenClaw** (2-step search-then-read recall, standing-intent atomic CAS, heartbeat revisit); **Hermes Agent** (typed tool schemas for all 7 active tools including read-only `inspect`, unified endpoint transport); **ACT-R Petrov O(1)** SQLite decay; **Pipecat** numeric priority isolation (`0 > 1 > 2 > 3`); **Qwen-Live-Harness / Gemini Live** transmitted-vs-confirmed playback receipts (`playback_completed_seq` -> `KokoroHeadSpeaker.last_playback_confirmed`) + barge-in/tool cancellation; **Reachy Mini / Microduck** head-local `ExpressionStyle` + mid-speech listening eyes. |
| **ADR-08 · Discretion without cages** | Default runtime sets `pet_autostart_enabled=True`, `fleet_text_auto_fanout_enabled=False` (Q41), `mac_attention_enabled=False` (Q15), zero `"prefer silence"` prompt bias, `deep_focus` and Mac attention **advisory only**, and all `BehaviorConstraints` **inactive by default** (`backoff_enabled=False`, `dedup_window_s=0.0`, `max_utterance_chars=None`, `activity_interval_s=None`), synced live into `pet.proactive_bids` on startup, `POST /constraints`, and `/behavior/undo`. |

## Settled brain design decisions (Q1–Q43)

| ID | Settled decision |
| --- | --- |
| Q1 | Mac owns brain; adapt OpenClaw patterns inside it (no extra daemon). |
| Q2 | Short-lived, privacy-scoped ideas survive restart, expire cleanly; no obligation/permission. |
| Q3 | Verify primary citations and separate evidence from proposals before runtime work. |
| Q4 | Reuse existing modules/libraries; extra processes must save substantial custom work. |
| Q5 | Save clear spoken reminders immediately; brief ack after commit; edit/cancel by voice or Mac. |
| Q6 | Uncertain identity prompts a question; reminder stays open until established & delivered. |
| Q7 | Shared request delivered once across eligible pets; witness attributed; personal histories separate. (**Startup rule Q7 `L190553`:** `motion_enabled=False` fresh-tap invariant on boot.) |
| Q8 | Keep delivery `ambiguous` until playback can be attributed to the reminder attempt. The bridge reports `physical_playback_verified=False` and `playback_completed_seq` is head-wide. Allow **at most one** discreet check-in without repeating the reminder. |
| Q9 | Timing habits adapt across days; visible/resettable separately from character; ask before making permanent rules. |
| Q10 | Ordinary creation & same-turn corrections accepted; later unverified edits/cancels need Mac confirmation. |
| Q11 | Suspected bystander → neutral cue on head; details on Mac or explicit private request. |
| Q12 | Honor explicit deadlines; otherwise keep until delivered/canceled (relevance check cannot silently delete). |
| Q13 | `"don't remember this"` purges linked ideas, standing intents, and outcome cues/feedback immediately without repeating content. |
| Q14 | **7-day** brief outcome/reason history; no raw audio/images/transcripts; open requests stored separately. |
| Q15 | Opt-in local attention (`mac_attention_enabled=False` default) refreshes via `mac_attention.py` (`collect_mac_attention()`) on loopback endpoints while preserving fresh `/v1/pet/{id}/attention` operator overrides (300 s); uses idle time and Focus only; no app IDs/keystrokes/titles/screen; advisory only. |
| Q16 | Multi-step investigations bounded by budget; yield immediately to human; discard stale results. |
| Q17 | *Superseded by ADR-01 (100% local).* Any future remote endpoint allows zero personal data outbound. |
| Q18 | **Privacy fence:** `mac_attention_advisory`, `preferences`, `habits`, `ideas`, `memories`, `standing_intents` (and derived summaries/Mac context) stay on local Mac SQLite. |
| Q19 | Targeted deletion of shared memory allowed by voice; private/bulk deletion requires Mac confirmation. |
| Q20 | *Superseded by ADR-01.* Background observation always local; no passive media streaming. |
| Q21 | Local recall stays local even with a non-loopback endpoint; synthesize locally and exclude recall answers from later remote turns. |
| Q22 | *Superseded by ADR-01.* Local Ollama default behind single `model_endpoint_url` abstraction (`ollama \| openai`). |
| Q23 | *Superseded by ADR-01.* Zero paid autonomous cloud calls/spend; `aliyun-volcengine` removed. |
| Q24 | Deleting older shared memory backing a reminder immediately excludes disputed evidence, pauses reminder, requires Mac confirmation. |
| Q25 | Keep brain docs and code aligned on active branch; label proposals separately from implemented behavior. |
| Q26 | Local head expression (blink/glance/settle, mid-speech `kVadOnset` listening eyes) survives Mac outage; never starts speech/capture/motion. |
| Q27 | Inferred focus is advisory only; explicit Quiet, timed silence, and human speech always win. |
| Q28 | Name addresses household; eligible pet may answer, credit actual witness, keep private details with owner. |
| Q29 | Interrupted search yields immediately, discards old command; resume only with fresh evidence & authority; STOP retires task. |
| Q30 | Sim, live proactive (`PetController._speak()`), and signed voice turns (`startToChat -> forward_unified_turn() -> POST /v1/pet/{robot_id}/voice-turn`) share one decision loop (`PetBrain` / `TurnState` / 7-tool `ActiveToolRegistry`), tool schemas, limits, and cancellation rules; legacy `proactive_decision()` removed. |
| Q31 | Upstream interface first, then small licensed module; forks only with strong ongoing-maintenance justification. |
| Q32 | Save compact `ExpressionStyle` locally in ESP-IDF NVS `dr_expr` (timing/movement prefs only; zero prompts/history on head). |
| Q33 | Original ideas allowed on quiet desk; never present an invention as witnessed fact. |
| Q34 | Peer gossip (deferred post-Unit-1): voluntary, no fixed rotation/line count; human interruption preempts group. |
| Q35 | Selected model unavailable → leave due reminder pending; no silent provider switch or fallback alert. |
| Q36 | Replay synthetic interactions offline on every change; evaluate real models separately; CI needs zero paid calls/PII. |
| Q37 | Approach proposals require `motion_enabled=True`, anchored pose, clear route, one moving pet at a time via `Coordinator.navigate`; `pickup_authorized=False`. |
| Q38 | Conflicting accounts: compare silently, discuss, or re-check; credit witnesses and state uncertainty. |
| Q39 | Audience-appropriate topic choice (including silence); exclude private/forgotten/disputed material from social turns. |
| Q40 | Individual minds share one model with separate context, history, goals, opinions, and habits. |
| Q41 | Memory private by default (`fleet_text_auto_fanout_enabled=False`); selective attributed sharing only (`witnessed=False`). |
| Q42 | Natural timing/overlap (deferred post-Unit-1); human speech always takes priority. |
| Q43 | Permitted hearing remembers what a pet actually heard via its mic; hearing ≠ witnessing. |

## Hardware & scope supersessions

| Decision | Superseded | Active choice |
| --- | --- | --- |
| Edge/obstacle ToF | VL6180X, VL53L4CD | **8× generic VL53L0X (GY-530)** on `0x70` ch 0–7 (ch 0–4 guard, ch 5–7 read-only). |
| Power / charger | Consumer USB bank, IP5306, MCP73871 | Protected 1S LiPo pouch (`<=14 mm`) + **Semitec `103AT-2`** NTC + **TI `BQ24075`** power-path. |
| 5 V regulator | Generic `XL63070`/`TPS63070` clones | **Pololu `#4082` (`S13V30F5`)** buck-boost (pending low-VIN qualification). |
| Speaker | `2030` 4 Ω | **Challenge `CS20-02P110-04-1X`** 8 Ω/2 W (`20×16` pocket). |
| Dock contacts | Unshrouded magnetic pogo | Non-magnetic recessed spring contacts preferred; magnetic pogo gated on shroud + pull test. |
| IMU | Owned BerryIMU V1 | **MPU6050 (GY-521)** upstream `GPIO21/22` (`0` owned stock; BerryIMU spare only). |
| Room station MCU | Adafruit Feather nRF52840 | **Seeed XIAO nRF52840 (`102010448`)** + external `>=500 mA` 3.3 V regulator off USB 5 V. |
| Soil probe (`SEN0193`) | Wave-1 required | Deferred optional (`ROOM_SOIL_FITTED=1` retained in `room_full`). |
| First-unit delivered target | Historical `$50` prototype cap | **$300.00 USD** is flexible, including $13.67 spent on Sense, dock and station costs. Prefer common parts and the cheapest compatible delivered basket. **No new Adafruit purchases.** |
| Head face engine | GPLv3 RoboEyes | MIT Stackchan HSM + original local LVGL eye overlay (`face_eye_animator.hpp`, `ExpressionStyle` NVS `dr_expr`). |
| Docking & spatial retrieval | Originally deferred expansions | Required in Unit 1 (dedicated dock A6 + spatial recall 9/10 reanchor <=20 mm, 8/10 return). |
| Motion session | 120/300 s renewal | Active until user pauses/stops (always boots `motion_enabled=False`; short per-drive deadlines & watchdog retained). |
| Voice barge-in | HTML 18/20 @ 700 ms | **>=19/20 audible stops <=500 ms**, **>=18/20 new requests**, zero echo triggers/10 min. |

## Retired historical archives

- **Pre-Great-Cut docs, research, audits & scripts:** pinned at commit [`7323a2e47`](https://github.com/hungngodev/desk-robot-remix/tree/7323a2e477a59699e3b51a78c74e65644c2b40bc) (`docs/guides/`, `docs/plans/`, `docs/research/`, `docs/reviews/`, `docs/source-map.md`, `docs/ATTRIBUTION.md`, `docs/PLAN.md`, `docs/product-definition.md`, `docs/decision-log.md`, `docs/records/verification.md`, `docs/records/requirements-coverage.md`, `docs/records/reports/`, redundant `docs/hardware/*`, 21 procurement/audit scripts).
- **Earlier pre-cleanup snapshot:** [`c2f33df35`](https://github.com/hungngodev/desk-robot-remix/tree/c2f33df35d8e65c9e36780b10ea4aeda97039e81).
- **Partial-tree recovery reference:** [`46561a373`](https://github.com/hungngodev/desk-robot-remix/commit/46561a373011be5eaa4fd184e9832de2c3225294).
