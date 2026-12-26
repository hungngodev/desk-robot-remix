# Five copies of one core

The core retains the Mac brain, XIAO ESP32S3 Sense camera/PDM mic, owned
SSD1306, amplifier/speaker, ESP32 WROOM32 body safety, two positional MG90S
servos, lift/gripper, and regulated power. The selected eight VL53L0X layout has
four downward cliff sensors, one forward obstacle sensor and three read-only
side/rear sensors. The selected first-unit drivetrain uses two 5 V `28BYJ-48`
steppers with `ULN2003` drivers (`esp32_full` in
[the build guide](build.md#private-sense-build-and-isolated-usb-commissioning)),
which remain held off behind an independent unqualified motor cutoff gate and
physical HOLD (`DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED=0`). The alternative
guarded `DRV8833` DC option (`esp32_dc_full`, using `LOW/LOW` coast rather than
active braking with separate watchdog and `nFAULT` gates) is **not** selected
for the current core, and DC coast wording is not evidence for stepper cutoff or
stopping distance. Keep the physical HOLD and the canonical first-unit $300.00
delivered-cost cap
([full-feature-plan.json](../hardware/full-feature-plan.json), raised from the
historical $50 cap on 2026-11-30). Copy the first **physically
validated** build four times. Hats and costumes are removable covers; keep lens, acoustic
ports, OLED, USB, antenna area, power switch and full arm/track travel clear.
Avoid heavy or tall decorations that tip the rover. No costume CAD has been made.

## Software available now

From the repository root:

```sh
cd code
uv run desk-robot --config config/fleet.simulation.toml demo
```

This uses generated camera images and mock conversation/speech, then reports
`physical_acceptance_pass=false`. It exercises a simulated pickup and **ten total
utterances**, robot-01 through robot-05 twice. It does not run the real LLM/audio
models or verify physical robot interaction.

Both shipped simulation configs keep demo memories between runs in
`code/data/private/simulation-memory/`, separate from the hardware examples.
This does not move or remove earlier records. If you use a custom simulation
config, set `memory_dir` to a different directory from your physical pets.

With one simulated robot, `demo` still reports the pickup result. It skips group
chat and returns `"conversation": []` and `"conversation_skipped_reason": "single_robot"`.

Check the exit code as well as the JSON. The demo exits 1 if pickup did not
finish with verified simulated placement or the group did not complete all
turns in order. A failed pickup still leaves the group transcript available for diagnosis.

A session supports two to five distinct IDs. Defaults and hard limits are six
utterances for two/three, eight for four, ten for five, with a five-minute overall
timeout. One awake-only monotonic rolling five-minute allowance (does not reset across host sleep) is shared by all group sessions,
including autonomous peer dialogue. Each logical utterance consumes one slot at
its first speaker attempt, even if interrupted; audio chunks do not each consume
a slot. Changing topics or participants does not reset the counter. The current
participant count determines the ceiling; requests are shortened to the remaining
allowance or return an empty transcript when exhausted. Individual human replies
are not subject to this peer-dialogue limit. The allowance is in-process only.
Each robot has its own persona/history; every spoken line is delivered
digitally to all the other histories. One transmission at a time, with all
participating microphones suppressed during coordinated speech. Stop/disconnect
paths are tested; measured sound/playback timing still needs physical tests.

## Optional witnessed versus told peer memories

The existing Mac `PetController` can now propagate **text-only** camera scene
changes and touch events to each of the five private local SQLite databases.
Every observation has one event ID and one source robot. The observing pet keeps
`witnessed=true`; the other four store `witnessed=false` with
`source_robot` identifying the reporting pet. The existing conversational
memory builder tells a pet whether it witnessed a fact or was told by a peer.
This does not pretend five cameras saw the exact same thing.

To enable sharing explicitly, set `fleet_text_sharing_enabled = true` at the
top of a private `config/local.toml`, not inside an individual robot section.
The default and the public example are `false` to protect room privacy.
The separate `fleet_text_auto_fanout_enabled` switch defaults to `true`,
preserving automatic sharing **only after** the operator enables text sharing.
For strictly selective memory transfer, set `fleet_text_sharing_enabled = true`
and `fleet_text_auto_fanout_enabled = false`: new observations stay on their
witness robot until an operator copies a particular event to a named peer.
This still never grants any motion authority.
Neither images, audio, video files, raw model prompts nor motor permissions are
propagated between heads; the shared Mac only persists a bounded observation
description. Only a separately enabled robot's camera or touch produces its
own firsthand observation. If five cameras see a change at once, they still
have individually witnessed events, while the existing global speech owner
serializes responses and applies spontaneous cooldown.

### Operator selected one event relay, recovered from historical PR #4

Use the private operator token on the Mac and the exact configured robot IDs.
A model or tool token cannot read or share these memories. First list robot-01's
recent text memories. Keep the URL quoted so zsh passes the query to curl.

```sh
curl --fail-with-body -sS 'http://127.0.0.1:8765/v1/pet/robot-01/memories?limit=12' \
  -H "Authorization: Bearer $DESK_ROBOT_API_TOKEN"
```

Check `$?` immediately after **each** curl command, including group stop below.
Only treat the JSON as a result if curl exits 0. On curl 7.76.0 or newer,
`--fail-with-body` keeps the error body on HTTP failure. On older versions,
replace `--fail-with-body -sS` with `-fsS`; errors omit the body.

**Do not share** if the read failed or `records` is empty. Sharing requires
`fleet_text_sharing_enabled = true`. For selective sharing with robot-03,
also set `fleet_text_auto_fanout_enabled = false` as described above.
Replace `<existing-event-id>` with an `event_id` from a record where
`witnessed=true` and `source_robot` matches the sender (here `robot-01`).

```sh
curl --fail-with-body -sS -X POST 'http://127.0.0.1:8765/v1/pet/robot-01/share' \
  -H "Authorization: Bearer $DESK_ROBOT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"to_robot":"robot-03","event_id":"<existing-event-id>"}'
```

On success, `stored=false` means no new copy was needed, not a failed request.
The recipient stores the text, origin and observation time with `witnessed=false`.
When auto fanout has already delivered that event, a manual share does not
duplicate it.

The former PR #4 could reforward secondhand stories with an explicit teller
chain. Our current schema preserves **origin identity** but does not store
intermediate tellers; to avoid falsified provenance, manual relay only accepts
firsthand source records until teller-chain support is properly designed.
Sharing does not speak, move, rearm or make recipients claim they saw a scene.

This is implemented host software with provenance tests, not measured five-head
optical overlap, physical Wi-Fi load or acoustics. `fleet_text_sharing_enabled`
should be enabled only when the user explicitly chooses local peer memory
sharing and understands these memories persist in the Mac private directory.
Turning off fleet sharing blocks stored secondhand stories from new proactive
context, voice recall, and native startup context, while preserving the pet's
own memories when their independent memory permission allows retrieval.
The operator can still inspect or explicitly forget retained private rows.
Revoke/regrant during those reads invalidates the outstanding read. The
shared historical prompt labels the originating pet and includes observation
age and confidence; a camera classification remains an unverified model guess.

Relative `memory_dir` paths start at the configuration file’s directory.
All three shipped hardware examples select the same private folder:

| Hardware template | Top-level `memory_dir` |
| --- | --- |
| `robots.example.toml` | `../data/private/memory` |
| `fleet.example.toml` | `../data/private/memory` (setting omitted; uses the default) |
| `fleet.hardware.example.toml` | `../data/private/memory` |

With `code/config/local.toml`, the default files are
`code/data/private/memory/robot-01.sqlite3` through
`robot-05.sqlite3`. The memory directory must be owner-only; database files
are protected with mode 0600. Do not rename, swap or directly edit these files
while the coordinator is running. Use the authenticated operator memory API.
Each private SQLite database is bound to its persistent robot ID. Renaming or
swapping already bound databases cannot make one pet inherit another's memories.
Legacy databases without a binding are migrated under their configured identity;
contradictory firsthand provenance is rejected. A legacy database containing only
preferences has no independent proof of its former identity, so verify its backup
and filename before migration. An operator correction or deletion invalidates
in-flight group speech derived from that private context, including a pending
speech memory write. This cannot undo previously audible speech or independently
stored peer copies. A completed speech receipt must not be duplicated as an
interrupted fragment when sharing consent is revoked.


The Mac now supports **explicitly consented, event-triggered two-pet social
dialogue** as well as manually requested two-to-five-pet conversation. Set
`fleet_text_sharing_enabled = true` and
`fleet_social_autonomy_enabled = true` together in the private hardware config
after confirming that every participating head can be interrupted by real
Xiaozhi VAD. The source selects a quiet, enabled peer for a recent witnessed
key, candy, object, hand-wave, petting or NFC event, rotates eligible partners,
uses the existing exclusive speaker lease, and limits the exchange to two turns.
The listening pet is told explicitly which peer witnessed the event and must
not pretend it saw that scene. A separate cooldown suppresses repetitive
invitations: both the configured invitation start interval and the normal
speech cooldown plus 20 seconds after the latest fleet speech transmission
must elapse. A transmission is not verified audible playback. Default consent
stays false; see
[the authoritative multimedia and social contract](multimodal-voice-video-orchestration.md).

### Optional daily quiet hours

In private `config/local.toml`, set `pet_quiet_hours = ["22:00", "07:00"]`
to silence unsolicited fleet speech using the Mac's actual local clock. This is
an example, not a default. The start is inclusive and the end is exclusive;
overnight windows and local daylight-saving changes follow the system clock.
An omitted window disables scheduling. Invalid or equal endpoints are rejected.
The manual per-pet quiet flag is independent and remains set after the window
ends. Explicitly requested conversation remains available; safety monitoring and
operator-owned motion permissions are unchanged. Optional speech is rechecked
before synthesis and transmission, and the existing activity task requests
cancellation of active optional speech on the next one-second policy check.
This is a host policy, not measured acoustic STOP latency.

A word game such as “Take turns naming an animal without repetition” is still
only a prompted language activity, **not** a deterministic scored game referee.
The software does not currently prove autonomous collision-safe chasing,
coordinated physical object handoff, visually verified joint manipulation or
a physical five-head acoustic trial. Pickup remains separately supervised.

## Identities and setup after one passes

Start from `config/fleet.example.toml` for a new private `config/local.toml`.
If `local.toml` already exists, add only the extra robot sections. Keep the
existing IDs, addresses, calibration paths and chosen `memory_dir`, including
any custom path. Changing folders can make earlier memories appear missing
without deleting them. If both folders contain histories or earlier demos
may have used the same folder, stop and identify the intended store before
starting the fleet. Do not overwrite the setup or combine histories.

| Robot | Example name | Head token environment name | Native Kokoro voice | Hardware `personality_profile` |
| --- | --- | --- | --- | --- |
| robot-01 | Pip | DESK_ROBOT_HEAD_01_TOKEN | `af_heart` | `curious` |
| robot-02 | Dot | DESK_ROBOT_HEAD_02_TOKEN | `am_adam` | `calm` |
| robot-03 | Chip | DESK_ROBOT_HEAD_03_TOKEN | `af_bella` | `dramatic` |
| robot-04 | Byte | DESK_ROBOT_HEAD_04_TOKEN | `am_michael` | `calm` |
| robot-05 | Bob | DESK_ROBOT_HEAD_05_TOKEN | `af_nicole` | `balanced` |

The `fleet.simulation.toml` fixture omits `personality_profile` so every simulated
robot defaults to `balanced`.

Names/personas may change without changing the core. Keep each configured
`id` stable: it selects the robot in CLI/API requests and private memory.
Robot IDs must contain 1 to 40 ASCII letters, digits, underscores or hyphens;
Windows-reserved names (CON, PRN, AUX, NUL, COM1 through COM9, LPT1 through
LPT9) are rejected, regardless of case. IDs must be distinct even after
case folding. For example, `robot-01` and `ROBOT-01` cannot coexist.
Use the exact configured spelling for routing; the collision check does
not create case-insensitive aliases.

Set actual LAN addresses and unique Xiaozhi `device_id` values, then reference
separately measured calibration files. The Mac rejects whitespace anywhere
in a configured ID, even inside quotes: use `device_id = "Head-A"`, not
`device_id = " Head-A "`. The standalone Xiaozhi launcher does not validate
the full Mac configuration.

Only the collision comparison helper trims outer whitespace and case-folds.
MAC-shaped IDs in compact, colon-separated, or hyphen-separated form compare
as the same twelve hexadecimal digits.
For example, `AABBCCDDEEFF` and `aa:bb:cc:dd:ee:ff` are duplicates.
Non-MAC IDs retain their separators for comparison. This normalization is
only for collision detection; preserve the actual device ID for wire routing.
Hardware configurations also require distinct head hosts, credential
environment names, and nonblank distinct voices. Unbuilt siblings may retain
an empty `device_id`.

Hardware examples keep motion disabled. An identical printed core does not
imply identical camera pose, motor polarity or servo endpoints. The selected
`config/fleet.hardware.example.toml` and both generic `fleet.example.toml`
and `robots.example.toml` assign the five distinct voices above. Do not
flash a second pet using the first pet's identity.
[Local AI setup](local-ai.md) explains the one Xiaozhi `CustomTTS` voice
owner, the unsupported provider hold and the required actual speaker
verification. Five distinct configured voice strings do not prove five
different physical voices until the heads are tested.

Extend credentials without rotating the original head/operator/model tokens:

```sh
uv run desk-robot --config config/local.toml secrets --add-missing
```

Values stay in ignored `config/local.env`, permissions 0600, hidden from output.
**The Sense source build target exists. Check the exact commit's CI result;
physical peripheral and fit tests remain open regardless of CI status.** After
it is qualified, prepare each head using its own configured identity,
rebuilding one private binary at a time. Follow the
[private Sense prerequisites](build.md#private-sense-build-and-isolated-usb-commissioning).
From `code/`, set `MAC_LAN_IP` in this shell to the Mac’s reachable LAN IPv4
address. This example is for `robot-05`. Stop on any failure.

```sh
uv run --no-sync python firmware/head/private_config.py --config config/local.toml --board sense --robot robot-05 --server-ip "${MAC_LAN_IP:?Set MAC_LAN_IP to the Mac LAN IPv4}" &&
bash scripts/build_head.sh --board sense --private
```

The private-config helper looks up that robot's exact token environment name.
Never flash the last robot's private binary onto another unit. No devices have
been selected or flashed. The separate Sense camera/PDM/SSD1306/8 MB build is available. It must still pass
actual camera, OLED, microphone, speaker, UART, power and case tests per unit.

After local speech/model setup and individual head audio tests, explicitly
set the top-level `fleet_text_sharing_enabled = true` in the private hardware
configuration before starting the coordinator. Without this consent, the
hardware conversation endpoint rejects group dialogue with HTTP 409. Automatic
social initiation is not required for manual chat; it can remain disabled.
Run the following commands from `code/`:

```sh
uv run desk-robot --config config/local.toml serve
uv run desk-robot --config config/local.toml chat robot-01 robot-02 robot-03 robot-04 robot-05 --topic "Take turns naming an animal without repeating one"
```

Run the chat in a second terminal while the coordinator is running. The CLI
posts to `POST /v1/conversation` using the configured operator credential.
Use exact configured robot IDs; an otherwise valid request containing an
unconfigured ID returns HTTP 404. The optional CLI `--turns` argument is
bounded by the group-size limit described above. Stop group speech with the
authenticated POST endpoint (not the per-robot
motion-stop CLI command). Supply the operator token from the private environment:

```sh
curl --fail-with-body -sS -X POST 'http://127.0.0.1:8765/v1/conversation/stop' \
  -H "Authorization: Bearer $DESK_ROBOT_API_TOKEN"
```

After a zero exit status, `stopped=true` confirms only the Mac conversation
stop request, not acoustic silence or a physical motor STOP. Group chat does
not drive the robots. Movement and pickup still require an operator permit and the
watchdog/bounded-command path. Planned pet mode uses a separate expiring
operator lease, never model-authorized arming.

## Physical acceptance before the group plays

1. Build one, pass the gripper/power/head and 8/10-per-category pickup tests.
2. For each duplicate, prove identity isolation: status, audio, bounded movement
   and stop reach only the intended unit. A wrong mapping is a failed test.
3. With all five stationary, verify ten-turn ordering, one audible speaker at a
   time and microphone suppression. Check normal completion, stop during speech,
   one head disconnecting and coordinator loss. Verify normal listening resumes.
4. Qualify the proposed local cliff interlock and sensor geometry before table
   activity. Only one robot moves at a time in a reserved contained patch; peers
   may animate/talk. Front ToF is not all-direction collision avoidance.
5. Later, qualify simultaneous motion before allowing all-five free roaming,
   chasing or physical object handoff. These are not implemented capabilities.

Exact owned board/bank counts and five-unit delivered costs are unresolved. Use
[the quantity sheet](../hardware/fleet-components.csv) and
[inventory](../hardware/fleet-inventory.json); buy multiples after one passes.
The strict first-unit and fleet procurement release paths both require the
`first_robot_a12_sound_lighting_acceptance` scoped physical receipt. Record
the first robot’s installed sound and lighting options, applicable measured
A12 trials, or the reviewed disabled-feature disposition. Fleet integration
and observer receipts cannot replace this first-unit decision. See
[acceptance A12](../records/verification.md#canonical-product-tests-a1a12-not-negotiable).

## Planned initiative, not only replies

The [original active-pet plan](https://github.com/hungngodev/desk-robot-remix/blob/c2f33df35d8e65c9e36780b10ea4aeda97039e81/docs/plans/2026-11-03-active-desk-pet.md) is
historical design context. The present implementation has the Mac witnessed
event and bounded social initiation gate, sensor-triggered camera capture, five
independent memories and the pinned Stackchan OLED state machine. It is **not**
an unconditionally awake or physically qualified animal-like robot: spontaneous
speech requires live authenticated Xiaozhi human-turn monitoring, opt-in,
fresh source evidence, available speech floor and cooldown. A model must never
command autonomous movement based on a social prompt. RoboEyes GPL3 is not
bundled or imported. The unbuilt power path and mechanical assembly still
prevent a claim of assembly-only readiness.


## Persistent operator-enabled exploration using the existing body controller

The Mac `POST /v1/robots/{robot_id}/explore` endpoint now starts an explicitly
operator approved, persistent exploration job after the normal one-use permit.
It never renews a two-minute operator token. It reuses the existing Coordinator
one-runner-per-robot, authenticated live XIAO MJPEG frames, WROOM 100ms pulse,
500ms watchdog, local five-channel cliff stop, touch interlock and IMU heartbeat;
it stops to reobserve after each pulse. Hardware requires a fresh, newer live
frame; synthetic snapshots are for simulation only. A disarm, status failure, missing forward clearance,
pressed touch, local stop, quiet mode or network loss cancels the job. `/stop`
remains callable with the authenticated tool token, so voice stop can preempt
exploration. Only one hardware moving job is admitted across the fleet.

For actual hardware, `exploration_qualified` defaults to false and physical
operation is refused until swept-path, side-obstacle, wheel-slip and stopping
trials support enabling it. The initial compiled navigation uses short forward
segments only. Reverse and turns are not silently inferred safe from a single
forward optical beam. Full autonomous route choice remains part of the complete
product requirement and needs verified swept-space coverage and state estimation
before enabling unrestricted traversals. The simulation tests persistent
start/stop and recovery logic; they do not establish that desk navigation is safe.
