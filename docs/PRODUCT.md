# Product Definition — Unit 1 First

**Status:** No complete robot has been assembled, flashed, or physically accepted. Passing host CI or firmware compilation is software evidence only — never physical release approval.

## Scope

Build **one complete desk pet first**:
- **Head:** XIAO ESP32S3 Sense — camera, PDM mic with playback-reference AEC, 128×64 monochrome OLED face (`ExpressionStyle` persisted in NVS `dr_expr`, mid-speech `kVadOnset` listening eyes), MAX98357A + 8 Ω/2 W speaker (monotonic `playback_completed_seq` in `/api/status`), capacitive touch, optional RGB mood LED (separate from privacy/fault LED).
- **Body:** ESP32-WROOM-32 — tracked SMARS 28BYJ-48/ULN2003 drivetrain, 2×MG90S positional servos (lift + closing gripper; fixed head, no pan/tilt), 8×VL53L0X ranging, MPU6050 IMU, NC bumper, dock/fuel monitors, safe runtime optional-accessory auto-discovery.
- **Dedicated dock:** One passive-seat IR-guided charging dock per robot (normally unpowered contacts, protected charge, NTC, measured net charge — **PHYSICAL HOLD**).
- **Shared room station:** One read-only XIAO nRF52840 environmental/presence node (no motion or charging authority).
- **Mac brain:** **100% local** open-source orchestration, STT (FunASR/Whisper), TTS (Kokoro), LLM/VLM (Ollama default), SQLite memory, controls. Zero paid cloud APIs, SDKs, or streaming profiles (`aliyun-volcengine` removed).

Multi-pet (eventually 5 identical cores with distinct voices/cosmetics/memories) is deferred until Unit 1 passes end-to-end.

**Explicitly excluded from Unit 1:** unrestricted SLAM, arbitrary person-coordinate following, force control beyond A5, simultaneous roaming/chasing, physical object handoff.

## Startup defaults, controls & readiness

Normal operation exposes **three controls**:
- **Motion (`motion_enabled=False` on startup — Q7 `L190553`):** fresh-tap startup invariant. Motors always boot disarmed; operator enable lasts until paused/stopped (no recurring 120/300 s renewal). Reboot, disconnect, and faults retire old movement; rearm never auto-resumes.
- **Camera:** enables observation/fresh JPEG capture (~1 fps starting point). Boot default requires active device-owned grant with <=3 s expiry without renewal.
- **Mic Mute:** hardware/BOOT mute. Default startup keeps no raw audio persisted.

Brain defaults (see [BRAIN.md](BRAIN.md)):
- `pet_autostart_enabled=True` (autostart never arms motion).
- `fleet_text_auto_fanout_enabled=False` (Q41 private by default).
- `mac_attention_enabled=False` (Q15 opt-in only; advisory, zero hard vetoes).
- `deep_focus` is **advisory only**; zero `"prefer silence"` prompt bias.
- `BehaviorConstraints` are **all inactive by default** (`backoff_enabled=False`, `dedup_window_s=0.0`, `max_utterance_chars=None`, `activity_interval_s=None`).

**Grasping/pickup is request-only (`pickup_authorized=False`).** Autonomous exploration, curiosity, `approach` proposals, or model suggestions never authorize pickup.

Derive readiness from supported hardware, persisted first-run setup measurements, runtime optional-accessory auto-discovery, and fresh telemetry — replacing manual `*_qualified` attestation flags for normal setup. Missing optional equipment degrades only its dependent feature (wheel readiness never waits on lift/gripper). Local cliff, obstacle, attitude, force, power, and watchdog protections are always enforced.

## Hardware safety invariants

| Invariant | Rule |
| --- | --- |
| Drivetrain | Selected Unit 1 drivetrain is **28BYJ-48 + ULN2003**. Default `esp32_full` sets `DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED=0` (and `esp32_dc_full` sets `DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED=0`) until an independent fail-low rail cutoff is physically measured. |
| Local guard & latch | WROOM owns local edge stop, NC bumper (GPIO35), 250 ms max drive pulse, 500 ms watchdog (200 ms while wheel output is nonzero), and fault latch. Missing/invalid/stale range (`0x70` ch 0–4), IMU, dock monitor (`0x71` ch 5), or fuel gauge (`0x71` ch 4; stop <3300 mV or <3% SoC, clear >=3350 mV and >=5% SoC) fails closed. No blind reverse. |
| Recovery | Ordinary `arm` cannot clear a latch. Only direct local WROOM USB `rearm` with healthy fresh sensors clears it — leaving motors **disarmed**. |
| UART framing | Body status JSON stays strictly **<1904 bytes** (`kReplyCapacity = 1904`; truncated/malformed frames fail closed). |
| Authority | Models and read-only tools return evidence only. Only the operator-authorized controller may issue bounded physical requests. |
| Dock contacts | Normally unpowered. Energize only on qualified independent seat detection + pack protection + NTC + measured charge acceptance. |
| Reset bias | Actuator power isolated during flashing/JTAG (`GPIO13/14` JTAG overlap + `GPIO14` weak pullup). External LOW pulldowns required on driver/servo inputs. |

## Privacy & timed silence

- **No-retention phrases:** `"don't remember this"` / `"keep this between us"` apply immediately across the active conversation — linked forgetting cascades across `short_lived_ideas`, `standing_intents`, and `interaction_outcomes` cues/feedback; confirm cancellation without repeating private content.
- **No raw archives:** Zero raw audio, images, or full transcripts stored by default. Outcome history retains **7 days** of brief cues/actions/outcomes only; open commitments live separately.
- **Remote-URL privacy fence:** non-loopback `model_endpoint_url` strips `mac_attention_advisory`, `preferences`, `habits`, `ideas`, `memories`, and `standing_intents`. Local recall answers stay local (Q21).
- **Discreet cues:** On suspected bystander presence, show a neutral cue on the head and defer details to the Mac or explicit private request (Q11).
- **Targeted vs private deletion:** Shared facts can be deleted by voice; private/bulk deletion and linked-reminder cancellation require Mac confirmation (excluding disputed evidence immediately and pausing linked reminders, Q24).
- **Explicit timed silence:** e.g., `"stay quiet for 5 minutes"` binds every addressed pet for the entire interval (survives delayed callbacks/tool completions). Character shapes the acknowledgment. Expiry restores discretion without forcing speech.
- **Opt-in attention:** Only local idle time, app-switch count, and Focus status (`mac_attention_enabled=False` default). Discard app identity; never collect keystrokes, window titles, or screen content.
- **NFC tags (PN532):** Anonymous presentation events only; never grant identity, pairing, or motor authority.

## Acceptance criteria (A1–A12)

| ID | Pass condition |
| --- | --- |
| A1 Face/offline | 5-min stationary test: local OLED blink/glance/mood (`dr_expr` NVS `ExpressionStyle`) works during Mac delay/disconnect; zero unintended motion. |
| A2 Voice/quiet | Multi-turn speech with ordinary-speech interruption (no button/wake phrase): **>=19/20 audible stops <=500 ms**, **>=18/20 recognized new requests**, zero echo-only triggers in 10 min. 10-min quiet test: zero unsolicited speech/motion. |
| A3 Control ownership | Operator enable lasts >300 s without renewal. Pause/STOP, manual/pickup preemption, and link loss cancel active/queued motion. Model commands, reconnect, and restart never arm motion (`motion_enabled=False` startup). One fleet motion owner at a time. |
| A4 Local edge stop | Tether/catch tray test of every sensor disconnect, invalid/stale reading, bus fault, and edge approach. Log detection latency and coast distance; require measured margin before support crosses edge. |
| A5 Manipulation | Unassisted **>=8/10 flat keys** and **>=8/10 wrapped candies**: lift >=10 mm, hold 3 s, controlled placement. Record mass/dimensions/slips. |
| A6 Power/mechanics | Loaded drive/lift/grip + Wi-Fi/audio without resets or over-rating; peak I/V and thermal logged. Dedicated dock: safe approach, seated alignment, normally unpowered contacts, NTC + protected charge, measured net charge, bounded retries, safe departure. |
| A7 Peers (deferred post-Unit-1) | 5 stationary pets with distinct voices: natural timing/overlap, interrupt 2 outputs simultaneously, no duplicate reminder, echo loop, or leaked private memory. |
| A8 Initiative | 5-min stationary trial: self-started activity without prompt; also replay choosing silence and two remarks <120 s apart with zero optional social rules. |
| A9 Proactive camera | Visible change without prompt triggers fresh reaction; duplicate event does not duplicate delivery; quiet/stale/disconnected frames suppressed. |
| A10 Touch | Pat/tap/hold through real shell with bounce rejection; touch during exploration pauses locally before speech; no gesture rearms motors. |
| A11 Handling | Detect tilt/shake/suspected pickup rejecting motor/servo vibration; unsafe/held state inhibits tracks; putdown/reconnect/reboot never resumes motion. |
| A12 Sound/lighting | External sound reactions without self-speech/motor startle loops; optional RGB level/current/quiet-mode qualified if fitted (separate from privacy/fault LED). |

### First-unit spatial retrieval acceptance (in addition to A1–A12)

Find and remember supported stationary objects (key, wrapped candy), localize on a calibrated map, plan only over verified safe desk support, and return from a changed start pose:
- **>=9/10 reanchors** within **20 mm** translation error.
- **>=8/10 stationary-target returns** from moved starts.
- **Zero false arrivals or unsafe commands** in negative trials (blocked path, moved target, stale map, lost origin).
- No automatic reverse or blind spins. Route proposals never authorize movement directly.

## Enclosure direction

Rounded head shell with inset OLED bezel, contrasting side panels, fixed head above a low tracked SMARS chassis with front Bluino/SMARS lift + closing gripper. **Cozmars** head packaging is primary comparison; **Sparky v0.1.0** is fallback. Costumes must keep optics, mic, speaker, antenna, USB, cooling, switch, and moving parts clear.

![Rounded-head layout study](cad/concepts/2026-11-03-rounded/proposed-robot.png)
