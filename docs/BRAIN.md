# Brain Architecture — 100% Local, Single-Pet First

Interactive diagram: **[Interactive Brain Map](brain-map.html)** (100% offline single HTML file — zero external URLs/CDNs).

## Principles

- **100% local runtime:** Zero paid cloud infrastructure, SDKs, streaming profiles (`aliyun-volcengine` removed), API subscriptions, or silent cloud fallbacks. Local Mac runs STT (FunASR / Whisper), TTS (Kokoro), LLM/VLM (Ollama default), and SQLite memory.
- **Single-pet first:** One head, one body, one session, one SQLite database. Multi-pet scaling reuses per-pet seams (`robot_id`, separate SQLite file, `speaker_lock_for(device_id)`, `pet._speech_tasks[robot_id]`) without rewriting the loop.
- **One decision loop:** Simulation (`SimulatedChat`) and live models (`OllamaChat`) share the exact same `TurnState` → `PetBrain` → `ActiveToolRegistry` → `BrainDecision` contract, tool schemas, cancellation rules, and safety boundaries.
- **Default to discretion (zero behavioral cages):** Ship zero mandatory social rules, zero `"prefer silence"` prompt bias, zero rotation orders, zero sentence quotas, and zero forced cooldown timers. Optional constraints exist in `BehaviorConstraints` with all limits **inactive by default**. `deep_focus` and Mac attention are **advisory only**, never hard vetoes.

```mermaid
flowchart TD
  S["Voice • camera • touch • body • room station • activity"] --> TS["TurnState\nmonotonic turn_generation • active_target"]
  I["Standing intents • expiring ideas • reminders"] --> PB["PetBrain (run_brain_turn)"]
  M[("Per-pet SQLite\nFTS5 + BM25 + ACT-R Petrov O(1)")] -->|2-step search-then-read| PB
  TS --> PB
  PB --> D["OllamaChat / SimulatedChat\n(model_endpoint_url: ollama | openai)"]
  D -->|typed tool call| T["7 Active Tools\nlook • inspect • recall • express • remind • idea • approach"]
  T -->|fresh generation-tagged result| PB
  D -->|reply + mood| H["Head (XIAO Sense)\nOLED + ExpressionStyle (NVS dr_expr) • MAX98357A • optional RGB mood LED"]
  H -->|sent • playback_completed_seq • interrupted| PB
  T -->|bounded navigate proposal| K["Coordinator.approach → navigate (pickup_authorized=False)"]
  K -->|bounded step| W["WROOM32 safety guard + latch"]
  PB -->|metadata only, 7 days| O["Brief outcome log"]
  U["Human speech / kVadOnset"] -->|P1 preempt + listening eyes| H
  U -->|advance turn_generation, cancel tools| TS
  X["STOP / local fault"] -->|P0 inhibit| W
```

## What a complete pet must demonstrate

Pip is one individual with one local decision loop. Its physical body is the product. The virtual desk gives developers repeatable inputs, rendered views and a way to compare intended actions with observed results. The following are acceptance scenarios. A working helper or a passing fixture covers only its own part of a scenario.

| Interaction | Required outcome | Control case |
|---|---|---|
| A quiet desk | Character, experience and context can prompt an original thought, a game, a glance, a tool call or no reaction. Focus is advice. | Five minutes of requested silence blocks playback. Private reflection may continue. An explicitly paused project stays paused. |
| “The red ones” during a lookup | Yield immediately, preserve the subject, inspect the corrected target and retire obsolete results. Retain the first syllable. | A late tool response, old connection or revoked grant cannot resume speech. STOP takes priority even when another output fails. |
| A tap, sound, person and two views | Attribute observations to a pet, source, time and turn. Let Pip choose how to respond. Keep the eyes responsive offline. | Disabling real capture leaves simulated sight available. A demonstration in the real camera cannot silently satisfy an unrelated search. |
| “Ask me when you see my keys” | Save a clear request immediately. Keep an uncertain sighting open. Allow edits, cancellation and a discreet private cue. | No implied ownership from a similar object. No duplicate delivery after uncertain playback. Model outage leaves the reminder pending. |
| A project revisited next week | Remember a compact intention and useful outcomes. Reconsider from fresh evidence. Keep habits visible and resettable separately from the character. | No learned permissions. Forgetting removes linked material within the requested scope. Preserve private facts locally and keep brief outcome history separate. |
| “Put the key beside the mug” | One request covers searching, approaching, handling, carrying, placing and verifying that object. Update the user from observation. | Independent curiosity can lead to an approach, never an unsolicited pickup. Lost localization, a stall or slip invalidates the corresponding success claim. |
| Change bodies or restart | Preserve identity, preferences and meaningful memories. Restore Camera and Mic independently. Start with Motion off. | Discard old jobs, sensor samples, map anchors and actuator permissions. A virtual measurement cannot qualify physical hardware. |

**Where the proof currently ends.** The interactive navigation tests supply a qualified grid and localization transform. They vary wheel stall and elapsed time on both backends. A fresh launch must still establish that map from observations, recover after pickup and demonstrate the whole manipulation sequence. A tool receipt proves queue admission only. A movement claim needs a measured pose, an object claim needs a fresh sighting, and a playback claim needs the output device’s acknowledgment.

## Distilled open-source patterns

| Source pattern | How we apply it |
| --- | --- |
| **OpenClaw** | **2-step search-then-read** recall (compact index hits before full record reads), **standing intents** with atomic SQLite CAS lifecycle, and **heartbeat** reconsideration over unfinished work and expiring ideas — all inside the existing Mac runtime and SQLite, no extra daemon. |
| **Hermes Agent** | Typed JSON tool schemas (`TOOL_SCHEMAS` for all 7 active tools) and a **unified endpoint transport** (`model_endpoint_url`, `ollama` or OpenAI-compatible `/v1/chat/completions`) shared across live and simulated turns. |
| **ACT-R Petrov O(1)** | `petrov_base_level_activation(created_at, last_access_at, access_count, now, decay=0.5)` in `code/laptop/src/desk_robot/memory.py` (`lag_1 ** -d` plus integral tail approximation `(n - 1) * (lag_n ** (1 - d) - lag_1 ** (1 - d)) / ((1 - d) * span)` under `log`) scores recurring and recent SQLite records in O(1) without unbounded timestamp arrays. |
| **Pipecat** | Strict numeric priority isolation (`PRIORITY_STOP=0`, `PRIORITY_HUMAN_SPEECH=1`, `PRIORITY_TOOL_REPLY=2`, `PRIORITY_INITIATIVE=3`) ensures background initiative never starves human speech, tool replies, or stop signals. |
| **Qwen-Live-Harness / Gemini Live** | Speech onset (`kVadOnset`) immediately advances `turn_generation` and cancels queued model/tool work; stale results are dropped. Separate **playback receipts** distinguish transmitted bytes (`physical_playback_verified=False` on bridge `/speak`) from confirmation for the exact utterance so unconfirmed reminders become `ambiguous`, never blindly repeated. |
| **Reachy Mini / Microduck** | Head-local `ExpressionStyle` (`blink_cadence_s`, `gaze_curiosity`, `resting_mood`) persisted in ESP-IDF NVS (`dr_expr`) drives autonomous blink/gaze offline, and mid-speech `kVadOnset` immediately shifts eyes into attentive listening without waiting for a Mac round-trip. |

## Default runtime invariants

| Setting / model | Default | Rule |
| --- | --- | --- |
| `motion_enabled` | `False` | **Fresh-tap startup invariant (Q7 `L190553` — user-confirmed safety rule):** motors always boot disarmed after restart/reboot/reconnect. Rearm never auto-resumes motion. |
| `camera_enabled` / `mic_enabled` | `True` (config defaults) | For the single interactive virtual pet, successful owner choices persist independently in the pet's private settings and are restored before media starts. TOML is not rewritten; an unset choice uses its config default. Motion is never saved as part of these choices. |
| `host_audio_cues_enabled` (hardware permissions API and dashboard) | `True` | Controls the existing host audio event context preference, not physical head microphone capture. Hardware `mic_enabled` and `mic_available` status are unknown (`null`); software microphone changes are unsupported. Use the head's physical BOOT mute. The hardware Host audio cues choice uses the existing `mic_enabled` config default without a second stored setting. |
| `pet_autostart_enabled` | `True` | Head/Mac pet brain loop starts automatically when runtime prerequisites and consents are present (never arms motion). |
| `fleet_text_auto_fanout_enabled` | `False` | **Q41 private by default:** memories stay private to the owning pet unless explicit attributed sharing is opted in (`witnessed=False` for secondhand reports). |
| `mac_attention_enabled` | `False` | **Q15 opt-in only:** when opted in on loopback endpoints, `PetController.refresh_mac_attention()` collects Mac HID idle time and Focus status only via `mac_attention.py` (preserving fresh `/v1/pet/{id}/attention` manual overrides for 300 s; zero app names, titles, keystrokes, or screen text; clean no-op on Linux). |
| `deep_focus` & `mac_attention_advisory` | Advisory only | Never hard vetoes in `api.py`, `brain_arbiter.py`, or `pet_proactive.py`; inform discretion only. |
| Zero `"prefer silence"` bias | Enforced | `pet_proactive.py` prompts do not bias routine events or motion toward mandatory silence. |

### Inactive-by-default per-pet constraints (`BehaviorConstraints`)

Optional per-pet guardrails live in frozen `BehaviorConstraints` (persisted alongside `pet_behavior_revisions`, editable via `desk-robot pet constraints <robot>` or `POST /v1/pet/{id}/constraints`, and synced live into `pet.proactive_bids` on startup, `POST /constraints`, and `POST /behavior/undo`). Every field ships **inactive/lenient by default**:

| Field | Default | Effect when explicitly configured |
| --- | --- | --- |
| `backoff_enabled` | `False` | Enables `ProactiveBidTracker` exponential P3 backoff (`120, 240, 480, 960, 1800 s`) on unanswered bids/declines. |
| `dedup_window_s` | `0.0` | Suppresses duplicate proactive cues inside the configured window (seconds). |
| `max_utterance_chars` | `None` | Optional soft length cap on proactive speech when set. |
| `activity_interval_s` | `None` | Optional per-pet override for activity reconsideration cadence. |

When one pet is enabled, recent interaction or an allowed scene change can bring its next decision forward. That decision can be silent. A live interval override takes precedence. Another pet cannot inherit the cue. See [activity clock tests](../code/tests/test_pet_state_ownership.py).

Behavior constraints and profile edits never grant `motion`, `pickup`, `camera`, `mic`, `quiet`, `budget`, or `cutoff` permissions.

## Single Model Endpoint & Remote-URL Privacy Fence

A loopback address identifies the server. [Ollama can also route local API calls to cloud models](https://docs.ollama.com/cloud). Pip starts managed Ollama with `OLLAMA_NO_CLOUD=1`. For an existing service, use [local-only mode](https://docs.ollama.com/faq) and restart that service. Pip leaves personal server settings alone.

Before sending a loopback chat, stream or vision request, the production client checks that the same service reports `cloud.disabled: true` at `/api/status`. The probe sends no prompt or image. If the status is unavailable or ambiguous, launch diagnostics report `local_execution_unverified`. This also applies to local OpenAI-compatible servers, which must provide that status to receive these requests. The check trusts the installed server and does not independently attest its execution environment.

One unified endpoint configuration replaces separate local/cloud provider stacks (paid profiles such as `aliyun-volcengine`, `DASHSCOPE_API_KEY`, `VOLCENGINE_TTS_*`, and `aliyunbl_stream.py` are removed):

| Field | Default | Notes |
| --- | --- | --- |
| `model_endpoint_url` | `http://127.0.0.1:11434` | Loopback Ollama default. LAN hosts such as `*.local` remain usable, but do not receive private context. |
| `model_api_format` | `ollama` | `ollama` or `openai` (OpenAI-compatible `/v1/chat/completions`). |
| `model_api_key_env` | `None` | Optional env var name for an authenticated endpoint. Never store keys in TOML or Git. |

### Remote-URL privacy fence

For model endpoints other than this machine’s loopback addresses, `redact_context_for_endpoint()` and `pet_brain.py` strip private saved context before calling the model:
- **Blocked keys (`PRIVATE_CONTEXT_KEYS`):** `mac_attention_advisory`, `preferences`, `habits`, `ideas`, `memories`, `standing_intents`, `memory_recall`, `historical_context`, `reminders`, `operator_curated_preferences`, `mac_context`, `interaction_cues`.
- **Q21 local recall on remote endpoints:** when a turn invokes `recall` (or asks about saved local memory) while using a non-loopback endpoint, retrieval runs strictly on local SQLite and returns the grounded local answer directly without forwarding recalled memory text, tool traces, or spoken readbacks into subsequent remote turns.
- **No silent switching:** if the configured endpoint is unreachable, due reminders remain pending and the pet stays honest (`provider unavailable`). Never fall back to another endpoint.
- **Camera inference stays on loopback:** explicit Look and background scene comparison require a loopback model endpoint. A LAN or other non-loopback endpoint can still handle text, but never receives camera frames.

## Memory, Standing-Intent CAS & Linked Forgetting

Each pet owns one SQLite file (`FTS5` + `BM25` + ACT-R Petrov O(1) decay, single-writer admission controller, tombstones against stale replay):

| Store / record | Lifetime | Rules |
| --- | --- | --- |
| **Curated facts & episodes** | Until edited/deleted | Tagged `witnessed` vs secondhand report, source robot, event ID, revision, privacy class. Whole-label matching preserves numbered locations (`drawer 1` vs `drawer 10`). Negation preserved on preferences. |
| **Standing intents / reminders** | Until delivered, canceled, or explicit deadline | Saved immediately on clear spoken request; acknowledged after commit. Survive restart. Unverified later edits/cancellations require Mac confirmation (Q10). Bystander presence shows neutral cue (Q11). |
| **Long-term projects (`pet_projects`)** | Until completed or forgotten | Optimistic CAS `revision` CRUD surviving past the 7-day outcome retention window; linked-forgotten by `source_event_id`. |
| **Short-lived ideas** | Expiring TTL (`reconsider_at`) | Created spontaneously, ranked due-first on heartbeat reconsideration, dismissed/expired cleanly. Creates no obligation or motion authority. |
| **Timing habits** | Resettable separately from character | Learned across days, visible in `show`/`habits`, never promoted to permanent rules without asking. Silence alone proves nothing. |
| **Outcome history** | **7 days** (`604800 s`) | Brief cue + chosen action + outcome + event ID + settings revision only (`attach_outcome_feedback` supports single-outcome `outcome_id`). Zero raw audio, images, or transcripts. |
| **Scoped review selections** | Until revoked, expired, or forgotten | Local read-only `/v1/review/{selection_id}` exposing only the chosen outcome and revision; purged on `/forget` or episode deletion. Remote-capable review receives no selection ID. |

### Correcting a spoken reminder

After saving “Remind me when you see the keys,” Pip can take “Actually, the red ones” even during the acknowledgment. The next utterance must come from the same local voice session within 60 seconds and refer to that unchanged reminder. A transport retry keeps its original event ID. A new utterance has a different ID.

A reconnect, skipped phrase, conflicting edit or changed privacy scope ends this shortcut. Later unverified edits need Mac confirmation. The store checks the selected revision again when writing, so a late edit or cancellation cannot replace a newer choice.

### When a reminder becomes due

“Remind me in five minutes to check the tea” schedules one timer. “Remind me when you see the tea” waits for an observation. Seeing tea cannot trigger the timer. For a new spoken timer, explicit relative delays use the same duration parser as timed Quiet and support up to 24 hours.

- A timer has a `due_at` in Unix seconds. An optional `deadline_at` sets the expiry. A prior record with only an expiry must be given a due time before it can fire.
- The reminder API takes an absolute `due_at`, not a relative delay. The `remind` tool also uses an absolute `due_at` when editing a timer. Omit an unchanged timestamp; `deadline_at: null` clears the expiry. Check `GET /v1/pet/{id}/reminders` for the stored times rather than inferring them from an acknowledgment.
- The activity loop checks for due timers about once a second. It can recover an overdue timer after restart. Human speech, Quiet and STOP take priority. A canceled, changed or expired reminder cannot use an older delivery attempt.
- Before claiming a due timer, the local HTTP adapter checks the selected model in the provider’s catalog. If the endpoint is remote, unreachable or missing that model, the timer stays armed. A listing cannot guarantee that inference will succeed. See the [outage and restart tests](../code/tests/test_standing_intents_and_actr.py).
- On the local Mac, try “Remind me in a bit to stir the tea.” After Pip asks for the delay, “In five minutes” can finish that request. A spoken question needs a matching playback receipt. Answer in the same conversation on the very next turn within 60 seconds. An intervening turn, STOP, forgetting the request or restarting discards the question. The [reminder tool](../code/laptop/src/desk_robot/pet_brain.py) links a successful save to the original request.
- The [Xiaozhi bridge](../code/laptop/server/overlay/desk_robot_native_omni.py) and Mac use the [same request parser](../code/laptop/src/desk_robot/spoken_requests.py). A matching Mac receipt lets the native voice confirm the save or ask for missing timing. On the bridge, repeat the whole request with the duration. A Mac question cannot authorize a bridge answer.
- A new voice turn retires the old readback through queued playback. The [bridge replay](../code/tests/test_native_omni_xiaozhi.py) checks which packets would be sent. The selected reply text must match the save or clarification result. These checks do not establish what came out of the physical speaker.

### Standing-intent atomic CAS state machine

Claims and attempt settlements in `memory.py` use `BEGIN IMMEDIATE` compare-and-swap SQL updates keyed by `(robot_id, id, revision)`, with state and attempt guards and an unexpired deadline required at claim. Each successful row mutation advances the revision, so a cue can claim only the reminder snapshot it matched:

```text
armed ──claim_standing_intent──▶ claimed
  ▲                                ├──mark_standing_intent_delivered──▶ delivered (or armed if delivery_count + 1 < max_deliveries)
  ├──release_standing_intent_claim─┤
  │                                └──mark_standing_intent_ambiguous──▶ ambiguous ──reserve_standing_intent_checkin (checkin_count=0 → 1)──▶ max 1 check-in
armed | claimed | ambiguous ──cancel_standing_intent──▶ canceled
armed (deadline_at <= now)  ──expire_due_intents──────▶ expired
```

- A retained automatic firsthand observation captures the matching armed reminder revisions in its original SQLite insert transaction. Its single original owner may wait for the group to release the floor; social deferral does not rematch it. Only its own definitely-unsent claim release can resume the same cue against the exact returned armed revision. A claim must still identify that retained firsthand episode with its original summary and unchanged edit generation in the claim transaction. Its original receipt age, device/source grant and exact pending or accepted operator episode mutation gate the first possible speech transfer. This source check does not retract audio already handed off.
- Mark a reminder `delivered` when its speaker confirms the matching attempt. The virtual Mac speaker requires the current clip and a matching device completion.
- A bridge transmission or head-wide playback counter alone leaves a physical reminder `ambiguous`. Interruption during delivery also leaves it ambiguous. Reserve **at most one** discreet check-in (“Did you catch my earlier reminder?”). A reservation can be refunded before an attempt or after a denied local handoff when no player took the clip. An uncertain hardware handoff stays spent.

### Linked forgetting cascade

The `pet forget` command calls `POST /v1/pet/{id}/forget`. It clears linked context but **retains the stored episode**. To delete the episode itself and clear linked context, use `DELETE /v1/pet/{id}/memories/{event_id}` with operator access. The [session tests](../code/tests/test_phase7_virtual_sessions.py) check both outcomes.

`"don't remember this"` / `"keep this between us"` (and `forget_episode` / `POST /v1/pet/{id}/forget`) invoke `_forget_linked_context_tx()` inside one atomic transaction:
1. Deletes matching rows from `short_lived_ideas` (`source_event_id IN (...)`).
2. Removes matching rows from `standing_intents` (`source_event_id IN (...)`).
3. Clears `cue = ''` and `feedback = NULL` in `interaction_outcomes` (`event_id IN (...)`).
4. Deletes matching rows from `pet_projects` (`source_event_id IN (...)`), records tombstones blocking delayed stale writes across restarts, and purges any scoped review selections referencing forgotten episodes/outcomes.

Deleting an older shared memory that backs a reminder excludes disputed evidence immediately and pauses the reminder pending Mac confirmation (Q24).

## Unified Decision Loop & 7 Active Tools

`PetBrain` (`code/laptop/src/desk_robot/pet_brain.py`) is the single canonical decision loop across directed voice/CLI turns, live proactive camera/touch/body/room/activity turns (`PetController._speak()`), and simulation (`SimulatedChat`). All turns share `TurnState` → `OllamaChat.decide()` / `SimulatedChat.decide()` → `ActiveToolRegistry` (zero legacy `proactive_decision()` path):

| Tool | Read/Write | Purpose & boundary |
| --- | --- | --- |
| `look` | Read (concurrent) | Capture/inspect a fresh camera frame from the enabled sensor (checked for age & consent; `verified_motion=False`). |
| `inspect` | Read (concurrent) | Fetch bounded read-only hardware/job receipts (`target`: `status`, `aux_status`, `pickup_status`) with `FUEL_SAMPLE_MAX_AGE_MS` freshness enforcement, `head_unreachable` handling, and truthfulness vetoes (`verified_motion=False`, `verified_charging=False`). |
| `recall` | Read (concurrent) | Use `search` with `scope` set to `all`, `memory` or `spatial`. Use `read` with nonempty `event_ids` for full episode details. A spatial sighting records history, not current presence. The Q21 local-answer rule still applies on remote endpoints. |
| `express` | Write (serial) | Send `/api/face` mood cue and optionally push compact `ExpressionStyle` via `POST /api/expression_style` (NVS `dr_expr`; head owns offline blink/listening/gaze). |
| `remind` | Write (serial) | Full CRUD (`create`/`update`/`cancel`/`list`) for standing intents (`scope`: `private` or `shared`, directed requests only; Q10 Mac confirmation for unverified later edits/cancels; Q11 neutral cue for bystander). |
| `idea` | Write (serial) | Use `save`, `revisit` or `retire` for short-lived ideas. Use `promote_project` for a new project and `update_project`, `pause_project` or `retire_project` with `project_id` for an existing one. None grants motion authority. |
| `approach` | Write (serial) | The tool passes the target and step budget to `Coordinator.approach()`, which checks the current turn and authorizes one job before calling `navigate()`. The coordinator owns localization, planning, movement and cancellation. A queued job retains `pickup_authorized=False` and `verified_motion=False`. |

Every await preserves `robot_id`, `turn_generation`, `consent_revision`, and `call_id`. Read-only tools (`look`, `inspect`, `recall`) run concurrently; write tools execute serially and stop immediately if `turn_generation` advances.

### What Pip can tell from a tap, a sound and a sequence of images

Suppose you tap Pip, clap and ask “What changed?” The [decision loop](../code/laptop/src/desk_robot/pet_brain.py) can request `look` and `inspect` together. Each result has its own call ID. For a current view, Pip uses the latest eligible image. A comparison can include two endpoints or preserve a brief intervening event as a third image. The wording heuristic still needs testing with real speech.

On the simulated desk, Pip can call `look` without a subject to find visible objects. Parallel searches in one batch share an image. A later focused search takes a fresh image. Pip can report a sighting if that search uniquely confirms one of the objects from the survey. An unsupported label leaves presence unknown. A sighting alone grants no permission to pick up or move an object.

```mermaid
flowchart LR
    A["WROOM event / voice onset / reported sound"] --> H["One pet's recent events"]
    C["Head camera"] --> V["Camera owner selects fresh frames"]
    V --> L["Local vision answer, frame count and ages"]
    B["Body status / AUX / pickup"] --> I["Read-only inspect result"]
    H --> P["Next local decision"]
    L --> P
    I --> P
    P --> R{"Still current?"}
    R -->|yes| O["Reply, expression or another tool"]
    R -->|interrupted or retired| X["Drop obsolete answer"]
```

- The [camera and event service](../code/laptop/src/desk_robot/multimodal.py) supplies up to six recent events from the last eight seconds. A tap, a voice onset and an externally reported clap have different sources. Muting removes voice and sound cues from this context. A clap report says nothing about who made the sound. The model gets event summaries and visual descriptions. The JPEGs go to the vision provider.
- A movement request can ask the same camera owner for a fresh image even in a still scene. A stale or replaced subscription invalidates the result through command dispatch. Optical paw changes can inform curiosity without claiming a person touched Pip.
- [Reminder matching](../code/laptop/src/desk_robot/memory.py) checks where evidence came from at observation and again when claiming the reminder. A sound report mentioning red keys cannot act as a camera sighting. Existing records without a known origin remain readable. They cannot trigger a new automatic delivery. A real sighting still needs separate checks for context, identity and private disclosure.
- Camera checks continue after the vision call. On reboot, connection loss, grant change, interruption or expiry of the oldest selected frame, Pip discards the stale answer. A retry of a completed turn that used `look`, `inspect` or `recall` gets a silent acknowledgment without repeating the tool or disclosing its previous answer. Frame times measure receipt on the Mac. They do not establish exact exposure time or prove a sound caused a movement.
- The body read has its own source and lifetime. For example, a fuel sample includes sensor and transport delay, with a 500 ms freshness limit. A slow second decision can invalidate the percentage. Neither a picture nor a successful status read proves travel, pickup or charging.
- The [virtual desk](../code/laptop/src/desk_robot/virtual_desk.py) supplies rendered pixels. Move or hide the keys to change what the detector can see. Camera Off stops real capture while simulated vision remains available. A webcam view cannot localize objects on that synthetic desk. The [3D desk](../code/README.md#inspect-the-3d-desk) uses one scene for Pip’s onboard image and eight range rays. Its overhead image is for the operator alone. Changing bodies retires previous observations, speech and movement while keeping the pet's saved projects.
- The [Mac session](../code/laptop/src/desk_robot/mac_voice.py) connects the [native audio device](../code/laptop/src/desk_robot/MacVoice.swift) to the same decision loop. A corrected lookup carries the pending subject across a human interruption. It must read the scene again before describing what is visible. STOP retires the pending subject.
- The [dashboard](../code/laptop/src/desk_robot/api_virtual_ui.py) handles text, permission changes, optional webcam frames and desk controls. Opening another tab never opens another microphone. Closing all tabs leaves the Mac voice session running.

### Talk to the virtual pet on a Mac

From `code/`, run `uv run --no-sync desk-robot launch --check-only`. The check makes a synthetic text request and validates a short WAV when the configured endpoints return HTTP 200. It never opens the microphone or plays sound. Check `model_decision` and `voice_synthesis` separately. If unavailable, check that Ollama serves the selected `qwen3:8b` on port 11434 and Kokoro serves `af_heart` on port 8880. If synthesis is unavailable, typed chat can still work with a running model.

Run `uv run --no-sync desk-robot launch --no-browser`. The first launch builds the helper with Apple's command line tools. Allow Microphone and Speech Recognition when prompted. The Mac must have on-device recognition for its locale. If unavailable, Pip reports that condition and never requests cloud recognition. Use the Pip menu bar item to see the mic state and toggle mute. Control-C stops the local session. A clear timed Quiet request takes effect before model selection. Quiet suppresses speech and Mic controls listening independently.

The Mac streams echo-processed microphone audio to Apple's local recognizer before speech begins. A short acknowledgment such as “yeah” can leave a clip playing. If recognition extends it into “yeah, actually…”, Pip stops the old clip and processes the full correction once. A clear STOP can act on a partial result before the recognizer finishes. The Sense bridge still uses its own PCM pre-roll. Native recognition avoids routing Mac capture through the separate Xiaozhi service and its model assets. The two paths share turn ownership. Their acoustic performance needs separate measurements.

### Replay the digital voice path

With the local services above running, install the lab dependencies with `uv sync --locked --extra dev --extra lab --python 3.11` and run `uv run --no-sync python scripts/bench_mac_voice.py` from `code/`. This replay requires macOS 26, Swift 6.2 and installed English speech assets. It uses a temporary profile and MuJoCo. It never opens a mic, speaker or browser.

The replay transcribes four synthetic phrases with Apple's file transcriber, passes them through the Mac voice session, checks the interrupted clip and STOP, verifies a fresh red-key tool result and transcribes Kokoro’s output buffers. Inspect the two replies for accuracy. The test device returns no audible playback credit. Live recognition uses a different Apple input API. This replay cannot score room echo or speaker cutoff.

### Check real Mac interruptions

Keep the dashboard closed and use one rebased audio clock for human onset and the last audible sample of the old reply. Check each sound separately before testing overlap. If echo suppression hides the speaker, use an independent reference mic with permission. Discard raw samples after scoring. An app timestamp or a successful clip receipt cannot prove audible cutoff.

Score local measurements from `code/` with `uv run --no-sync python scripts/check_barge_in_trials.py --mac trials.jsonl`. Use one JSON object per line. Every row carries the full Git SHA in `revision`, `model`, `voice`, `robot_id`, `audio_config_id` and `browser_closed=true`. Keep an audio setup identifier that distinguishes the mic, speaker, settings and versions. Keep this file local.

| kind | Required observations |
| --- | --- |
| `human` × 20 | Unique `id`, chronological `human_onset_ms`, `audible_stop_ms`, `uncertainty_ms` and booleans `audible_robot_speech_at_onset`, `new_utterance_captured`, `utterance_beginning_intelligible`, `new_intent_correct`, `obsolete_audio_never_resumed`. Count at least 19 stops within 500 ms including uncertainty and 18 correctly understood requests. |
| `robot_only` × 1 | Use the existing ten-minute echo control. Record `duration_seconds`, `audible_robot_speech_observed`, `robot_speech_seconds`, ten values for `robot_speech_seconds_by_minute`, `robot_speech_volumes_observed` covering low, medium and high, `false_vad_starts` and `self_interruptions`. Include at least 120 seconds of speech with at least five seconds each minute. Both activation counts must be zero. |
| `quiet` × 1 | Record `duration_seconds` of at least 600, `quiet_mode_enabled=true`, `unsolicited_speech_events` and `unsolicited_motion_events`. Exercise ordinary triggers and require both counts to be zero. |

Run [the tool regressions](../code/tests/test_phase4_tools_and_memory.py) to reproduce the camera and body cases. [The session suite](../code/tests/test_phase7_virtual_sessions.py) exercises the virtual desk, interruption, review revocation, body swap and playback failures.

### Private initiative and speech

When no one has spoken and no event is pending, Pip can explore, stay
quiet immediately or offer a line through the local Ollama adapter’s
`speak` response. Only the regular speech path can play that line. Private
drafts and empty completions stay off the speaker. Directed messages and
sensor events keep their existing response format.

A reminder needs a directed request. During initiative the planner sees
`approach` only while the existing motion and pose checks pass. The handler
checks again before dispatch.

For a single project creation or update, Pip can include an optional
`on_success` choice of `silence` or `speak` with text. The runtime consumes
this choice only when the same turn confirms that exact write. A duplicate
or stale edit cannot release the line. Speech still needs current evidence
and yields to interruptions. Omitting the choice lets Pip inspect the result
before deciding. The original deadline covers all these steps.

A recurring self-started proposal with the same normalized title reuses the
active project. Pausing it also prevents recreation under that title.
Only an owner request can supply a verified step through the idea tool.
A facial expression at the start of a scheduled check spends one of the
three research slots. Pip can still look, investigate and save within the
same ten seconds. A repeated unsupported query with an unchanged scene
ends further camera reads. A final choice between speech and silence keeps
the observed labels and actual effects, omitting image dimensions and boxes.

To keep one unambiguous virtual sighting, Pip may supply the preceding
`look_call_id` with `idea.promote_project` or a revisioned `idea.update_project`.
During free time the runtime supplies the revision that the model saw.
A concurrent edit still rejects the stale write. When a survey finds
several objects, Pip can also pass one exact
`observed_label` from that look’s `selectable_labels`. Only an unambiguous
detection from the same frame qualifies. Omitting the choice leaves a
multi-object survey unrecorded. The writer rechecks the view under the database lock. A new project and its
first observation share a source for Forget. Reopening a project shows the
sighting as history. A new experiment is a proposal.

From `code/`, run `python tests/test_project_week.py` with the local provider
ready. The [week replay](../code/tests/test_project_week.py) tests seven
opportunities without a human save, then correction, pause and resume in a
separate week. Add `--mujoco` for a changing desk and a second independent
character trial. Compare what Pip chose to look at, what it saved and what
it recalled after restart. Check whether the next experiment actually changed.
The replay records tool results directly, including the last write in a turn.
It reports local model load time separately. Normal launch starts that empty
request alongside Mac voice startup, so the UI can open while weights load.

Run `python tests/test_project_week.py --compare-history` for the same MuJoCo
trial with additional restarts. When Pip starts a project before recording a
sighting, the replay copies its closed temporary store. Each copy sees a
different object or an empty desk. A fourth copy forgets the first saved
sighting, if any. Compare the first search on identical desks after restart
and on day 15. Check `other_context_changes` for competing explanations.
An empty list alone cannot prove the memory affected the choice. A skipped
comparison means the model left no eligible project for those object controls.

The replay also repeats the first opportunity and the first day after a
self-started project on separate copies of the ordinary desk and store.
Check `same_request` and `same_frame` before comparing the subsequent tools
and results. When Pip skips looking, the scored frame is a control only.
`quiet_after_tools_days` requires an explicit choice. Blank completions have
their own count, and a missed deadline is a deferral.

For the first isolated sighting, the replay sends two synthetic first-turn
requests per condition in mirrored order. It keeps the original observation,
substitutes a different object at the same timestamp, then omits the
observation. It skips labels mentioned elsewhere in the request. Read the
`choices` by condition, not as independent weeks. Compare `first_choice`
before interpreting `target`: a valid desk Look with a null target matched
neither label. It need not be a survey. A different choice, including
deliberate silence, is not a failed search. Check for a fixed preference
by comparing both substitutions with the no-observation control.
The proposals execute no tools. Advancing a project still requires an actual
later decision and a verified result during the autonomous week.

After the ordinary week, the replay makes a disposable copy for pause,
resume and Forget. Each action uses the operator API and a fresh restart.
The project must disappear from planning while paused, return on resume
and stay gone after Forget. These checks run on an empty virtual desk and
cannot change the scores for the ordinary week. The owner-requested week
also stays separate.

The replay uses a simulated speaker. For file-based speech input and output on
a supported Mac, use `python scripts/bench_mac_voice.py`.

## Barge-in, Priority Ladder & Playback Receipts

```text
P0  STOP / local fault        -> immediate WROOM inhibit; cancels all in-flight tasks
P1  Human speech (kVadOnset)  -> immediate head listening eyes + speaker DMA flush + advance turn_generation
P2  Active tool reply         -> delivered only if turn_generation & evidence still current
P3  Initiative / heartbeat    -> ambient ideas, observations, activity reconsideration
```

- **Head mid-speech listening eyes:** `FaceWakeKind::kVadOnset` is accepted during `kDeviceStateSpeaking` so eyes react immediately before a Mac round-trip.
- **Head playback receipt:** `/api/status` exposes monotonic `playback_completed_seq` (incremented on actual `kDeviceStateSpeaking -> !kDeviceStateSpeaking` completion). `KokoroHeadSpeaker` probes `playback_completed_seq` (with uint32 wrap handling) to track head-wide progress. Neither that counter nor bridge `/speak` transmission (`physical_playback_verified=False`) confirms a particular reminder attempt.
- **Optional RGB LED mood link:** when `CONFIG_DESK_ROBOT_RGB_HEART_ENABLED` is fitted, mood color tracks idle/listening state separately from highest-priority mic-mute/privacy and fault LEDs.
- **Per-device audio ownership:** `speaker_lock_for(device_id)` and `pet._speech_tasks[robot_id]` isolate speakers across pets while strictly serializing each single head.
- **Tool-authenticated voice-turn routing:** Xiaozhi overlay `startToChat` runs `handle_user_intent()` first and then routes registered robot utterances directly via `desk_robot_bridge.forward_unified_turn()` to `POST /v1/pet/{robot_id}/voice-turn` whenever `unified_turn_configured()` is true (loopback Mac URL + distinct `DESK_ROBOT_TOOL_TOKEN` and HMAC `DESK_ROBOT_SPEECH_TOKEN`; never reads operator tokens; zero feature flag).

## CLI / API Self-Tuning

From `code/`, keep `uv run --no-sync desk-robot launch` running in one terminal. Use the `pet` commands below in another terminal with the same bundled virtual profile. For a running paired pet, use the same profile it was started with instead (pairing creates `config/local.toml` by default). If you launched on a different port (for example `launch --port 8766`), add `--url http://127.0.0.1:8766` before `pet`.

Commands follow the parser in `code/laptop/src/desk_robot/cli.py`; replace `<...>` placeholders and omit the brackets around optional arguments. Use `--json` for compact output. The `pet` commands use the existing Mac operator API; never edit SQLite directly.

### CLI commands (implemented in `cli.py`)

```sh
uv run --no-sync desk-robot launch [--check-only] [--port <port>] [--memory-dir <path>] [--no-browser] [--start-ollama]
uv run --no-sync desk-robot --config config/virtual-pet.toml pet list
uv run --no-sync desk-robot --config config/virtual-pet.toml pet show <robot>
uv run --no-sync desk-robot --config config/virtual-pet.toml pet history <robot> --since-days 2
uv run --no-sync desk-robot --config config/virtual-pet.toml pet feedback <robot> <event_id> <text> [--outcome-id <outcome_id>]
uv run --no-sync desk-robot --config config/virtual-pet.toml pet inspect-outcome <robot> <outcome_id>
uv run --no-sync desk-robot --config config/virtual-pet.toml pet projects <robot>
uv run --no-sync desk-robot --config config/virtual-pet.toml pet edit <robot> --expected-revision <rev> [--name <name>] [--voice <voice-id>] [--character <text>] [--preference <pref> ...] [--note <text>] [--dry-run]
uv run --no-sync desk-robot --config config/virtual-pet.toml pet apply <robot> <file>
uv run --no-sync desk-robot --config config/virtual-pet.toml pet undo <robot> <target_revision>
uv run --no-sync desk-robot --config config/virtual-pet.toml pet reset-habits <robot>
uv run --no-sync desk-robot --config config/virtual-pet.toml pet reminders <robot> [--state <state> ...]
uv run --no-sync desk-robot --config config/virtual-pet.toml pet reminders <robot> --add --trigger-kind <kind> --trigger-query <query> --message <msg> [--due-at <ts>] [--deadline-at <ts>] [--max-deliveries <n>]
uv run --no-sync desk-robot --config config/virtual-pet.toml pet reminders <robot> --cancel <intent_id>
uv run --no-sync desk-robot --config config/virtual-pet.toml pet turn <robot> <text> [--target <target>] [--role human|observation|initiative] [--undirected]
uv run --no-sync desk-robot --config config/virtual-pet.toml pet context <robot>
uv run --no-sync desk-robot --config config/virtual-pet.toml pet ideas <robot>
uv run --no-sync desk-robot --config config/virtual-pet.toml pet habits <robot> [--key <key> --value <json-or-text>]
uv run --no-sync desk-robot --config config/virtual-pet.toml pet forget <robot> <event_id> [<event_id> ...]
uv run --no-sync desk-robot --config config/virtual-pet.toml pet attention <robot> [--idle-seconds <s>] [--app-switch-count <n>] [--focus-active]
uv run --no-sync desk-robot --config config/virtual-pet.toml pet constraints <robot>
uv run --no-sync desk-robot --config config/virtual-pet.toml pet constraints <robot> --expected-revision <revision> [--backoff-enabled true|false] [--dedup-window-s <s>] [--max-utterance-chars <n>] [--activity-interval-s <s>] [--note <text>]
```

Use `pet feedback` to rate a specific response. If an event has several outcomes, select one with `--outcome-id`. “Helpful, but badly timed” records both judgments. “Not right now” only affects timing. “Withdraw my rating” keeps the annotation and removes the selected outcome’s contribution to advice and recall. Other ratings and operator overrides survive.

Read the current revision before editing constraints. The update replaces the full constraint set; omitted options reset to their defaults.

### Mac Operator, Review, Virtual UI & Tool API routes (`api_pet_routes.py`, `api_virtual_ui.py`)

- Operator (`DESK_ROBOT_API_TOKEN`): `GET /v1/pets`, `GET /v1/pet/{id}/profile`, `GET /v1/pet/{id}/outcomes`, `GET /v1/pet/{id}/outcomes/{outcome_id}`, `POST /v1/pet/{id}/feedback`, `POST /v1/pet/{id}/behavior`, `POST /v1/pet/{id}/behavior/undo`, `POST /v1/pet/{id}/habits/reset`, `GET/POST /v1/pet/{id}/reminders`, `DELETE /v1/pet/{id}/reminders/{intent_id}`, `POST /v1/pet/{id}/turn`, `POST /v1/pet/{id}/forget`, `DELETE /v1/pet/{id}/memories/{event_id}`, `POST /v1/pet/{id}/attention`, `GET /v1/pet/{id}/context`, `GET/POST /v1/pet/{id}/ideas`, `DELETE /v1/pet/{id}/ideas/{idea_id}`, `GET /v1/pet/{id}/projects`, `POST /v1/pet/{id}/projects/{project_id}`, `GET/POST /v1/pet/{id}/habits`, `GET/POST /v1/pet/{id}/constraints`, `POST /v1/pet/{id}/review-selection`, `DELETE /v1/pet/{id}/review-selection/{selection_id}`, `GET /v1/review/{selection_id}` (read-only scoped review, purged on `/forget`)
- Remote-capable assistant review: the operator's `POST /v1/pet/{id}/review-selection` with `remote_inference: true` returns a wholly made-up example, without a selection ID, original interaction details, or real timing or status. Review and edit the example before manually sharing it. It does not diagnose the actual selected interaction, and nothing is shared automatically. For an entirely local assistant, select the actual outcome with `remote_inference: false` instead.
- Virtual UI (CSRF-protected loopback session): `GET /ui`, `GET /ui/api/pet/{id}/state`, `POST /ui/api/pet/{id}/turn`, `POST /ui/api/pet/{id}/permissions`, `POST /ui/api/pet/{id}/quiet`, `POST /ui/api/pet/{id}/stop`, `POST /ui/api/pet/{id}/start` (virtual interactive pet resume; if a switched body remains paused, use **Resume pet** once the prior task finishes; Motion stays off), `GET /ui/api/pet/{id}/desk`, `POST /ui/api/pet/{id}/desk/action`
- Signed voice-turn bridge (`DESK_ROBOT_TOOL_TOKEN` + HMAC `DESK_ROBOT_SPEECH_TOKEN` receipt, rejects operator token): `POST /v1/pet/{robot_id}/voice-turn` (`motor_authorized=False`, `pickup_authorized=False`)
- Head firmware routes: `GET /api/status` (includes `playback_completed_seq`), `GET/POST /api/expression_style` (NVS `dr_expr`)

## Deferred Multi-Pet Seam

Single-pet runs with no group scheduler while keeping clean expansion seams:
- Separate `robot_id` and per-pet SQLite database file.
- Per-device `speaker_lock_for(device_id)` and per-robot `pet._speech_tasks[robot_id]`.
- Private by default (`fleet_text_auto_fanout_enabled=False`, Q41); explicit attributed sharing tags secondhand reports `witnessed=False` and deduplicates by event ID.
- Motion remains serialized (one moving pet at a time) until multi-robot collision/localization is qualified.
