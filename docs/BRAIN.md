# Brain Architecture — 100% Local, Single-Pet First

## Principles

- **100% local runtime:** Zero paid cloud infrastructure, API subscriptions, or silent cloud fallbacks. Local Mac runs STT (FunASR / Whisper), TTS (Kokoro), LLM/VLM (Ollama default), and SQLite memory.
- **Single-pet first:** One head, one body, one session, one SQLite database. Multi-pet coordination uses the existing per-pet seam later without rewriting the loop.
- **One decision loop:** Simulation and live models share the same decision contract, tool budgets, cancellation rules, and safety boundaries.
- **Default to discretion:** Ship zero mandatory social rules, rotation orders, sentence quotas, or forced cooldown timers. Character, context, and owner feedback drive whether a pet speaks, acts, investigates, or stays silent.

```mermaid
flowchart TD
  S["Mic • camera • touch • pose • body • room station"] --> C["Active interaction & turn state"]
  I["Standing intents • expiring ideas • reminders"] --> C
  M[("Per-pet SQLite\nFTS5 + ACT-R decay")] -->|search-then-read| C
  C --> D["Model Endpoint\n(Ollama / OpenAI-compat)"]
  D -->|tool call| T["look • recall • express • remind • idea • approach"]
  T -->|fresh tagged result| C
  D -->|reply| H["Head: OLED eyes + MAX98357A speaker"]
  H -->|sent • interrupted • uncertain| C
  T -->|approach proposal| K["Coordinator (Motion owner)"]
  K -->|bounded step| W["WROOM32 safety guard"]
  U["Human speech / cut-in"] -->|P1 preempt| H
  U -->|retire stale turn & tools| C
  X["STOP / local fault"] -->|P0 inhibit| W
```

## Distilled design patterns

Core patterns adapted from architecture research (Google Doc `1rCSoSKsQbZklQIGQk4Vr_8xZ1Wqn2--Ie_c0_KidCEM`):

| Source pattern | How we apply it |
| --- | --- |
| **OpenClaw** | Standing intents (durable goals/reminders revisited across cycles), **search-then-read** memory access (index lookup before fetching full records), and **heartbeat** reconsideration loop over unfinished work — all inside the existing Mac runtime and SQLite, no extra daemon. |
| **ACT-R Petrov O(1) decay** | Memory activation uses Petrov's O(1) power-law approximation (`B_i = ln(n * t_n^-d / (1 - d))`, or combined exact recent tail + tail count/span) so recall relevance decays naturally with recency and frequency without storing unbounded per-access timestamp arrays. |
| **Pipecat numeric priority** | Strict numeric priority lanes isolate urgent frames/tasks so low-priority background work (initiative, ambient polling) never starves high-priority speech, tool replies, or stop signals. |
| **Qwen / Gemini-Live barge-in** | Speech onset immediately retires the active generation ID and cancels queued model/tool calls; late completions matching an old generation are dropped. Separate **playback receipts** distinguish `sent` vs `interrupted` vs `uncertain` vs `confirmed` — sending bytes never proves the user heard them. |

## Single Model Endpoint abstraction

One unified endpoint configuration replaces separate local/cloud provider stacks:

| Field | Default | Notes |
| --- | --- | --- |
| `model_endpoint_url` | `http://127.0.0.1:11434` | Localhost Ollama by default. |
| `model_api_format` | `ollama` | `ollama` or `openai` (OpenAI-compatible `/v1/chat/completions`). |
| `model_api_key_env` | unset (`None`) | Optional env var name when pointing at an authenticated endpoint. Never store keys in TOML or Git. |

### Remote-URL memory privacy fence

Whenever `model_endpoint_url` resolves to a **non-loopback host**, enforce a hard outbound fence:
- **Never leave localhost:** saved SQLite memories, derived summaries, learned timing habits, reminders, and Mac attention context stay strictly on Mac SQLite.
- **No chained leakage:** local recall answers and their spoken readbacks are excluded from subsequent remote prompts, tool traces, and history payloads.
- **No silent switching:** if the configured endpoint is unreachable, reminders remain pending and the pet stays honest (`provider unavailable`). Never fall back to another endpoint.
- Background camera observation stays local; only active opted-in conversation frames from enabled sensors may be used.

## Memory & lifecycle

Each pet owns one SQLite file (`FTS5` + `BM25` + ACT-R Petrov O(1) decay, single-writer admission controller, tombstones against stale replay):

| Store / record | Lifetime | Rules |
| --- | --- | --- |
| **Curated facts & episodes** | Until edited/deleted | Tagged with `witnessed` vs secondhand report, source robot, event ID, revision, privacy class. Whole-label matching preserves numbered locations (`drawer 1` vs `drawer 10`). Negation preserved on preferences. |
| **Standing intents / reminders** | Until delivered, canceled, or explicit deadline | Saved immediately on clear spoken request; acknowledged after commit. Survive restart. Unverified later edits/cancellations require Mac confirmation. Uncertain playback allows **one** discreet check-in, never blind repeat. |
| **Short-lived ideas** | Expiring TTL | Created spontaneously (e.g., asking about an exam), revisited on heartbeat, expired cleanly. Creates no obligation or permission. |
| **Timing habits** | Resettable separately from character | Learned across days, visible in `show`, never turned into lasting personal facts/rules without asking. Silence alone proves nothing. |
| **Outcome history** | **7 days** | Brief reason + outcome + event ID + settings revision. Excludes raw audio, images, and transcripts. Forgetting removes linked records sooner. |

Deletion rules: `"don't remember this"` purges active-conversation material immediately across affected records; deleting an older shared memory that backs a reminder immediately excludes disputed evidence and pauses the reminder pending Mac confirmation.

## Unified decision & tool contract

All autonomous decisions execute through one bounded loop with six canonical tools:

| Tool | Purpose & boundary |
| --- | --- |
| `look` | Request a fresh observation/frame from the enabled camera (checked for age & consent). |
| `recall` | Search-then-read query against local per-pet SQLite (FTS5 + ACT-R decay; respects revision/consent/privacy fence). |
| `express` | Request OLED mood/expression (head owns immediate blink/listening/gaze transitions and continues offline). |
| `remind` | Create/update/inspect durable standing intents (committed before acknowledgment; Mac confirmation for unverified later edits/cancels). |
| `idea` | Record, revisit, or retire a short-lived privacy-scoped idea (zero obligation or motion authority). |
| `approach` | Propose a bounded movement goal with pose/map evidence to the Motion Coordinator (never drives motors directly; never implies grasping). |

Every await preserves `robot_id`, `connection_epoch`, `turn_epoch`, `consent_revision`, and call ID. Recheck freshness and permissions at consumption and before delivering speech or motion.

## Barge-in & priority model

```text
P0  STOP / local fault        -> immediate WROOM inhibit; preempts everything
P1  Human speech (VAD/onset)  -> flush speaker DMA & retire active turn/tools immediately
P2  Active tool completion    -> deliver only if turn/generation & evidence still current
P3  Initiative / heartbeat    -> ambient ideas, comments, exploration proposals
```

- Camera yields to new human speech before waiting on slow speaker stop.
- Tool reservation suppresses competing audio while keeping the human question alive.
- Delayed/stale tool completions never resurrect canceled turns or trigger duplicate replies.
- Audio output tracking separates: `sent` (transmitted to transport), `interrupted`, `uncertain` (may have started), and `confirmed`.

## CLI / API self-tuning

Inspect and adjust one pet through the same settings reader/writer backing the authenticated Mac API (never edit SQLite directly; behavior edits never grant permissions or override STOP/privacy):

```sh
desk-robot pet list
desk-robot pet <id> show
desk-robot pet <id> history [--since 2d]
desk-robot pet <id> feedback --event <event_id>
desk-robot pet <id> edit [character|preferences]
desk-robot pet <id> apply <proposal_id>
desk-robot pet <id> undo --revision <rev>
desk-robot pet <id> reset-habits
desk-robot pet <id> reminders
```

## Deferred multi-pet seam

Single-pet runs with no group scheduler, yet preserves the clean boundary for future multi-pet expansion:
- Separate `robot_id` and per-pet SQLite database file.
- Per-device `device_id` speaker lock (replacing global audio serialization when multiple physical speakers exist).
- Selective, attributed sharing (`witnessed=False` for secondhand reports; hearing ≠ witnessing; deduplicate by event ID).
- Shared reminders reserve delivery once across eligible pets in a single Mac transaction.
- Motion remains serialized (one moving pet at a time) until multi-robot collision/localization is qualified.
