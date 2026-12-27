# How the pet thinks, remembers and speaks

[Walk one pet through a live correction](brain-map.html#solo) · [Trace the existing code](brain-map.html) · [Decisions Q1–Q43](../product-definition.md#brain-behavior) · [Transport details](multimodal-voice-video-orchestration.md) · [Handbook](../README.md)

Open `docs/guides/brain-map.html` in a browser from your checkout. It works offline.
On GitHub, the diagrams below render directly. Both describe [source at
`7323a2e4`](https://github.com/hungngodev/desk-robot-remix/tree/7323a2e477a59699e3b51a78c74e65644c2b40bc).
This is a software walkthrough. Device playback and motion need separate evidence.

**How to keep this plan current.** Work on `codex/brain-renovation` in the primary
checkout. Before changing a plan or implementation, check GitHub’s default
branch (currently `codex/initial-remix`), fetch its tip and compare the
affected callers and tests with the revision above. Refresh the source links,
diagram anchors and relevant test results together. The **Today** view follows
that default-branch revision. Keep work unique to this branch in **Proposed**
or **Repairs** until it lands upstream.

## One pet first

**First target.** Run the following scene with a single robot configured.
The Mac supplies inference, memory, device routing and tools. The character
chooses what is worth doing. No second robot, group scheduler or scripted
exchange is needed. The scene exercises the design, not a required script.

> A key ring slides into view. Pip glances down. You tap it and ask,
> “Where did I leave my keys?” It recalls the laptop and looks again.
> Mid-answer you say, “No, the red ones. Can you get a closer look?”
> Pip stops speaking, keeps the reference to the keys and changes its search.
> You move the ring while it approaches. Pip notices, stops and looks again.
> Later you ask, “Did you ever find them?” It knows what it actually saw.

**Proposed loop.** Audio input, local expression and body feedback continue
while the model or a tool is busy. A new message can change the plan at any
point. Only the parts of the old plan that depended on the changed fact expire.

```mermaid
flowchart TD
  A["Mic • camera • touch • pose • device events"] --> B["Pip's current interaction"]
  I["Idea • due request • unfinished goal"] --> B
  M[("Private memory")] -->|relevant recall| B
  B --> C["Character considers the next step"]
  C -->|inspect| T["Camera • recall • map • status"]
  T -->|new observation| B
  C -->|express or answer| H["Eyes • optional light • voice"]
  C -->|approach| N["Localize and propose a route"]
  N --> J["Coordinator requests a bounded step"]
  J --> W["WROOM senses and drives"]
  W -->|pose • fault • actual progress| B
  H -->|sent • interrupted • uncertain| B
  C -->|wait| D["Revisit when the situation changes"]
  D -.-> I
  B -->|selected outcome| M
  U["Human cut-in or correction"] -->|replace obsolete work| B
  U -->|interrupt playback| H
  X["STOP • local fault"] -->|immediate inhibition| W
```

### How to build the first interaction

Each row delivers one visible improvement. Use the production entry points
with one simulated head and body first. Keep the same scenario for hardware.
Use the [source register](../source-map.md#brain-reuse-register) and complete
the [research review](../product-definition.md#initiative-and-learning) before
changing runtime code. The right column describes work to verify or finish.

| Order | What exists on the reviewed default branch | What to connect and demonstrate |
| --- | --- | --- |
| 1 · Hear the correction | [Native voice](../../code/laptop/server/overlay/desk_robot_native_omni.py) accepts committed speech. [Mac ingress](../../code/laptop/src/desk_robot/api_native_omni_routes.py) records heard events in attention and transient context. | Start with a real incoming message. Use speech onset to cut obsolete audio immediately. Commit “the red ones” once. Resolve “ones” against the prior target. Preserve the question even if the old answer never finished. Repeat through the ordinary Xiaozhi path. |
| 2 · Connect the senses | [Camera](../../code/laptop/src/desk_robot/pet_camera.py), [body observations](../../code/laptop/src/desk_robot/pet.py) and [attention](../../code/laptop/src/desk_robot/attention.py) already provide time and origin. | Associate the tap, image and speech using observation times. Let a late frame enrich the same interaction only when relevant. A duplicate tap packet cannot create a second request. A real second tap remains meaningful. |
| 3 · Keep one working context | [Context composition](../../code/laptop/src/desk_robot/brain_context.py) and [private recall](../../code/laptop/src/desk_robot/memory.py) serve different time spans. | Keep the active target, new correction, current observations, outstanding calls and known outcomes together. Retrieve only relevant saved evidence. An old laptop location can guide a search. It cannot establish where the red keys are now. |
| 4 · Choose and use tools | [Proactive tools](../../code/laptop/src/desk_robot/proactive_brain.py) expose up to five reads. The [native tool worker](../../code/laptop/server/overlay/desk_robot_native_omni.py) follows another path. | Let the same model decision request a fresh look, compare a memory, ask, act or wait. Run independent reads together. Tag results with their interaction and call IDs. Reconsider on completion without generating a second answer for the same request. Cancel a slow lookup, then deliver its late result to prove it stays retired. |
| 5 · Make thinking visible | [Camera and model cues](../../code/laptop/src/desk_robot/pet_camera.py) reach [the head](../../code/firmware/head/overlay/robot_bridge.cc) via `/api/face`. [Expression policy](../../code/laptop/src/desk_robot/expression_policy.py) currently names four moods. | Let the model suggest an expression. The head handles immediate listening, blink, gaze transition and speech rhythm. On cut-in, return to listening without waiting for a model reply. A failed display must leave conversation usable. |
| 6 · Ground a closer look | [Spatial capture](../../code/laptop/src/desk_robot/spatial_capture.py), [pose and map](../../code/laptop/src/desk_robot/spatial_runtime.py) and [planning](../../code/laptop/src/desk_robot/route_planner.py) are separate from proactive reads. | Associate frame, camera calibration, pose, map origin and target. Try another view from rest if that suffices. A 2D detection alone does not establish a destination. If a better viewpoint requires movement, propose a goal with its evidence to the existing action owner. |
| 7 · Move and observe | [Coordinator.navigate](../../code/laptop/src/desk_robot/controller.py) can recheck a route before a bounded drive. [BodyControl](../../code/firmware/body/lib/BodyControl/BodyControl.cpp) reports translation and heading quality separately. | Connect an accepted goal through the current Motion owner. Trace request, head command, wheel response and fresh pose. Recheck the target after moving. A moved object, pickup, blocked path or lost origin invalidates affected travel. STOP takes effect without a model round trip. A request to look closer never implies grasping. |
| 8 · Answer and remember | Native playback tracks transmitted audio. A successful send alone cannot establish what the user heard. | Let Pip report the latest observation and remaining uncertainty. Keep proposal, dispatch, measured progress, target reacquisition and delivery distinct. Reboot and ask the follow-up. Preserve a permitted observation without replaying an old action. Correct or forget the observation and repeat. |
| 9 · Start something independently | The [activity loop](../../code/laptop/src/desk_robot/pet.py) can reconsider without a sensor event. Durable requests are a separate gap. | Repeat with no question. Pip may look, comment, create an idea, investigate within its resources or let the moment pass. A later change can revive an idea. A clear “remind me when you see them” survives restart and ends only through the agreed reminder lifecycle. |

### What can change the pet's mind

- **New speech or text.** A partial utterance can redirect attention. A
  committed correction replaces the relevant detail. An unrelated message
  can start a new topic. A recalled message, replay after reconnect or
  transcription of the pet's own voice must not create a new human turn.
- **The physical desk.** Vision, a sound, a tap, a tilt, being lifted, a
  bumper, a range change, a dock contact or a battery update can matter
  together. Keep source and freshness. A local stop happens immediately
  even when the pet decides to say nothing about it.
- **Unfinished business.** Tool completion, a newly visible target, a
  reminder, an expiring idea, an idle moment or explicit feedback can prompt
  another decision. A storage write alone must never create a feedback loop.
  Give the pet room for original ideas without requiring a periodic greeting.

**Eyes and light are different outputs.** The [Sense face task and LED driver](../../code/firmware/head/sense/desk_robot_sense.cc)
own local rendering. The optional RGB heart follows device state when fitted
and enabled. A mood acknowledgment does not prove the OLED changed or the
LED followed. Keep a visible privacy indication separate from optional
character effects. Test OLED present, OLED absent, light absent and an
interrupted response. Check the physical display and light independently.

**Where reuse saves work.** Follow [Gemini Live interruption handling](https://ai.google.dev/gemini-api/docs/live-guide)
and [tool cancellation](https://ai.google.dev/gemini-api/docs/live-tools)
for retiring old generation and matching pending calls. Clear local buffered
audio too. A canceled cloud call cannot undo motion already sent. Borrow
[OpenClaw's proactive check](https://docs.openclaw.ai/gateway/heartbeat)
for revisiting unfinished work and its [search then read](https://docs.openclaw.ai/concepts/memory)
pattern for recall. Use the existing activity loop and private SQLite store.
These references do not require an additional service or a provider change.

**How to evaluate the result.** Replay the scene with fast, slow, failed and
out-of-order reads. Record microphone onset to listening face, interruption
to last old audio, end of user speech to first relevant response, frame age
at use, and action request to observed movement or stop. Compare median and
slow cases on the same setup. Record missing device acknowledgments as
unknown. Run once with the camera off, once with Motion off and once without
network access. The pet should still use whatever remains available.

**Later work.** Keep multi-pet behavior below as a future extension. A
second pet cannot be required for any of the demonstrations above.

[Adjust one pet](#adjusting-one-pet) · [Reuse decisions and experiments](#what-to-reuse-first) · [Upstream code and licenses](../source-map.md#brain-reuse-register) · [Debugging](#debug-a-symptom)

## Five speakers, one model

Every pet has its own microphone and physical speaker. The [parts list](../hardware/fleet-components.csv)
allocates five speakers and five MAX98357A amplifiers for five pets. The
[Mac audio adapter](../../code/laptop/src/desk_robot/speech_adapters.py)
sends each synthesized line to a specific `device_id`. The restriction on
two pets talking at once comes from software.

**Proposed design.** Pip and Bean illustrate two of the five independent pets.
The shared model processes each request with that pet’s own context.

```mermaid
flowchart TB
  P["Pip’s memory, goals and character"] --> A["Pip decides"]
  B["Bean’s memory, goals and character"] --> C["Bean decides"]
  A <-->|Pip context| M["Mac inference"]
  C <-->|Bean context| M
  A -->|chosen detail| S["Attributed message"]
  S -->|to Bean only| C
  A --> PA["Pip’s amplifier and speaker"]
  C --> BA["Bean’s amplifier and speaker"]
  H["Human interruption"] --> PA
  H --> BA
```

If Pip sees the keys, Bean starts out unaware. Pip might tell Bean one
detail. Bean could instead hear Pip describe them through an enabled mic
when that conversation is shareable. Either way, Bean learned a report.
Only a separate observation would make Bean an eyewitness. Keep these paths
distinct and deduplicate an utterance heard and received digitally.

## Who decides who speaks?

**Current code.** The [Mac runtime](../../code/laptop/src/desk_robot/runtime.py)
creates a shared conversation service and, in the local setup, one model
adapter. Each pet has a separate character, dialogue history and SQLite
file. In [group dialogue](../../code/laptop/src/desk_robot/conversation.py),
the program picks `robots[index % len(robots)]` before asking for the next
line. That enforces a fixed order. It does not show the pets independently
deciding when to yield.

**Design direction.** Let each character decide whether it has something to
say, wants to listen or should leave the conversation. The other pet owes
no reply. They may speak over each other according to personality, context
and your instructions. They might also deliberately wait. Human speech, STOP,
permissions and cancellation remain enforceable even during a lively exchange.

### Why the current code feels scripted

The [original two-pet integration](https://github.com/hungngodev/desk-robot-remix/commit/134961ddd)
reused the existing audio path for a short, event-triggered exchange.
[Later changes](https://github.com/hungngodev/desk-robot-remix/commit/6ec6dd3f2)
kept invitations apart after playback and [bounded the lifetime of an event](https://github.com/hungngodev/desk-robot-remix/commit/24841a8bc).
These solve different problems. Retain the evidence checks while separating
them from choices about personality.

| Current behavior on the pinned revision | Renovation |
| --- | --- |
| [Peer selection](../../code/laptop/src/desk_robot/pet.py) tests a six-kind event list, [a default 300-second gap](../../code/laptop/src/desk_robot/config.py), focus and partner rotation before an invitation. | Offer elapsed time, attention and recent activity as context. Let the pets choose whether to engage, with whom and about what. |
| [The prompt](../../code/laptop/src/desk_robot/pet_proactive.py) calls every character an unobtrusive companion. | Keep the character the user wrote. Distinguish a new idea from an observation. |
| The automatic exchange asks for two lines. The group loop picks the next pet and serializes playback. | Let each pet decide independently. Track outstanding audio by pet and device. Prevent duplicate sends on one head. Allow others to speak concurrently. |
| Text sharing can automatically distribute observations. | Keep personal records private. Send only a selected, permitted detail with its source. Never expose unrelated prompts to a peer. |
| Quiet, consent, device identity, stale work, human interruption and body safety can deny an action. | Keep these promises at their real enforcement points. An expired sighting invalidates that evidence. It does not forbid a pet from thinking of something else. |

**Why editing the character alone falls short.** The [example prompts](../../code/config/robots.example.toml)
tell the pets to take turns and speak one short sentence. The [profile timing
function](../../code/laptop/src/desk_robot/personality_policy.py) can lengthen
the minimum delay but cannot shorten it. The [settings validator](../../code/laptop/src/desk_robot/config.py)
rejects a zero social interval. Even a beautifully written character cannot
recover a decision the controller already discarded.

## Current paths

```mermaid
flowchart TB
    H["Human voice"] --> V["Xiaozhi voice handling"]
    C["Sensor event"] --> E["Admit event"]
    T["Fleet wake timer"] --> W["Reconsider"]
  V -->|configured local stack| Z["FunASR, Ollama and Kokoro"]
  Z --> L
  V -->|native mode| N["Native session and turn"]
  N -->|ordinary response| A["Native audio queue"]
  N -->|read requested| B["Read-only batch"]
  B --> R["Mac routes validate current evidence"]
  R -->|grounded tool answer| A
  E --> G["Camera, body and accessory handlers"]
  G --> P["Pet context"]
  W --> P
  M[("Per-pet SQLite")] -->|scoped recall| R
  M -->|allowed history| P
  P --> D["Solo decision or social turn"]
  D -->|optional bounded read| P2["Check evidence"]
  P2 --> D
  D --> F["Eyes or silence"]
  D -->|speak| S["Mac synthesizes a voice"]
  A --> L["Current software lock"]
  S --> L
  L --> X["Selected pet’s own speaker"]
  V -.->|cut-in| S
  O["Operator permit"] --> K["Coordinator"]
  K -->|bounded request| U["WROOM guards"]
```

The arrows show responsibility, including replies across processes. The bottom
motion path is separate. Read a job's status through the brain. Trace a physical
request through the [coordinator](../../code/laptop/src/desk_robot/controller.py)
and body instead. A visual guess, tool reply or memory cannot authorize travel.

[Runtime](../../code/laptop/src/desk_robot/runtime.py) selects the model, camera and speech adapters. Trace the five extracted pet modules before editing the controller. [Camera](../../code/laptop/src/desk_robot/pet_camera.py), [body](../../code/laptop/src/desk_robot/pet_body.py) and [accessories](../../code/laptop/src/desk_robot/pet_aux.py) interpret observations. [Memory](../../code/laptop/src/desk_robot/pet_memory.py) stores and distributes them. [Proactive policy](../../code/laptop/src/desk_robot/pet_proactive.py) checks claims before speech. In native mode the [Mac context parser](../../code/laptop/server/overlay/desk_robot_omni_mac.py) and [read-only result filter](../../code/laptop/server/overlay/desk_robot_omni_readonly.py) now sit alongside the session owner.

### Follow a single interaction

| Starting point | What actually runs | Where a bug can hide |
| --- | --- | --- |
| You ask a question | [Overlay installation](../../code/laptop/server/install_overlay.py) wires voice interruption before native routing. In opted-in [native sessions](../../code/laptop/server/overlay/desk_robot_native_omni.py), `route_audio` accepts mic audio. `_receive_model` processes a committed transcript. | Verify the registered device, session and current turn first. A pet ID identifies the listener. It cannot prove who spoke. Other configurations can use the upstream Xiaozhi path. |
| The question needs a tool | `_queue_readonly_tool` → `_reserve_tool_speech` → `_run_readonly_batch` → [allowlisted calls](../../code/laptop/server/overlay/desk_robot_tools.py). [Voice intents](../../code/laptop/server/overlay/desk_robot_voice_intents.py) ground the result. `_speak_tool_results` generates a separate answer for the same audio queue. | Reserving the answer suppresses competing audio while keeping the human question alive. Check both the audio generation and the human turn. The native batch excludes the legacy plugin's action tools. |
| You interrupt | [Bridge](../../code/laptop/server/overlay/desk_robot_bridge.py) `record_human_voice` advances the turn. [Voice events](../../code/laptop/src/desk_robot/live_voice_events.py) reach [Runtime](../../code/laptop/src/desk_robot/runtime.py) `_on_voice_interrupt`. The camera yields to the new turn before waiting for speaker cleanup. | Distinguish stopping optional speech, retiring a tool result, stopping exploration and an explicit STOP. Speech end alone should leave the current answer intact. |
| Something changes | [PetController](../../code/laptop/src/desk_robot/pet.py) `_observe` or a body/sound handler offers an event to `_consider_speech`. It may coalesce, defer or suppress it. The separate `_activity_loop` rotates eligible pets and can enter `_speak` without a new event. | A timer grants a chance to think. It cannot prove a sighting. Preserve the original receipt time through storage delays and deferred taps. |
| The pet considers a response | `_load_proactive_context` combines relevant history, current jobs, attention and live cues. [Cue ranking](../../code/laptop/src/desk_robot/cue_ranking.py) chooses evidence for [context composition](../../code/laptop/src/desk_robot/brain_context.py). The solo structured decision allows up to three model calls. A second distinct [read](../../code/laptop/src/desk_robot/proactive_brain.py) is possible only after memory or spatial recall first. | Cue ranking selects information. It does not choose the speaker. Check whether the decision was silence, a face cue, speech or an optional social turn. The social and unstructured paths differ from this solo loop. |
| The pet speaks | `_dispatch_single_proactive_turn` calls [Conversation.say_proactive](../../code/laptop/src/desk_robot/conversation.py). Social turns use `Conversation.run`. The [Mac speaker](../../code/laptop/src/desk_robot/speech_adapters.py) and native path coordinate exclusive access to the head. | A successful send can still be interrupted. [Bid tracking](../../code/laptop/src/desk_robot/brain_arbiter.py) needs independent delivery evidence. The reviewed production speaker has no positive playback-confirmation producer. Silence after an uncertain send must remain neutral. |

**Priority during a collision** is local faults and STOP, human speech, current
tool replies, then optional activity. Preserve the first words of an interruption.
Check ownership again after waiting for a camera, query, model or speaker.

Two objects can have the same class and different lifetimes. [Runtime](../../code/laptop/src/desk_robot/runtime.py)
owns a Mac [AsyncToolScheduler](../../code/laptop/src/desk_robot/async_tool_scheduler.py)
with stop and shutdown hooks. A native session can instantiate its own scheduler
inside the overlay. Its queue and cancellation are local to that session. The
proactive inspection loop uses its own bounded calls. Debug the instance that
accepted the work before changing its limits.

**Local expression.** The [head animator](../../code/firmware/head/overlay/face_eye_animator.hpp)
already times blinks locally and processes gaze and mood separately. The
[boundary test](../../code/firmware/head/tests/test_face_eye_animator_boundaries.py)
covers animation logic. Character-specific behavior through a Mac outage is a
separate acceptance case below.

### How two pets talk today

Follow **Today → Peer chat** in the [interactive map](brain-map.html#peers).
For an eligible event, [PetController](../../code/laptop/src/desk_robot/pet.py)
uses `_social_peer` to rotate among available peers. It checks sharing, quiet,
focus, safety, timing and both pets’ availability. The structured model
can decline the invitation. `_speak_social` requests two utterances from
[Conversation.run](../../code/laptop/src/desk_robot/conversation.py) with
`origin="autonomous_social"`. Permission is checked again while the pair
takes turns. This limit belongs to that invitation path. Other group sessions
have their own budgets. Inviting a peer issues no drive command.

### Where memory goes

```mermaid
flowchart TB
  E["Pet A sees an object"] --> A[("A · eyewitness")]
  H["Heard speech"] -->|memory and transcript consent| A
  A -->|permitted sharing| B[("B · told by A")]
  A --> R["A reads curated facts and episodes"]
  B --> S["B reads with attribution"]
  R --> J["Recheck owner, revision and consent"]
  S --> J
  J -->|current| C["Allowed dialogue context"]
  J -->|obsolete| D["Discard"]
  X["Operator deletes A's episode"] --> Y["A tombstone and live context invalidation"]
  Y -.->|reject late A replay| A
```

- **Storage.** [MemoryStore](../../code/laptop/src/desk_robot/memory.py) binds a SQLite file to each configured pet. `_store_observation` persists the eyewitness first. A manual share or enabled automatic fanout preserves source and event ID with `witnessed=False` for the recipient. A peer's statement is different from a pet's own observation.
- **What travels today.** [Settings](../../code/laptop/src/desk_robot/config.py) default to sharing off. With sharing and automatic distribution enabled, [pet memory](../../code/laptop/src/desk_robot/pet_memory.py) can copy an eligible observation without asking a character to select it. In hardware mode, group participants may also store an attributed copy of a spoken line when sharing is permitted. A separate database alone cannot guarantee selective sharing.
- **Writing.** [MemoryAdmissionController](../../code/laptop/src/desk_robot/memory_worker.py) separates required mutations from optional work. Some eyewitness writes use a tracked off-loop path. A completed [native transcript](../../code/laptop/src/desk_robot/api_native_omni_routes.py) can enter temporary context without becoming a stored episode. The native spoken route is volatile.
- **Reading.** A targeted proactive read checks curated facts, rechecks its deadline and grants, then searches episodes. A general read can use recent episodes. Distinguish “no matching evidence” from “memory access revoked.” FTS candidate ranking preserves complete numbered locations such as drawer 1 versus drawer 10. Curated preference retrieval distinguishes liking from disliking. Group recall deduplicates overlapping history by event ID, so similar descriptions can still represent different events.
- **Forgetting.** The [operator routes](../../code/laptop/src/desk_robot/api_memory_routes.py) reserve mutations, update the local store and invalidate affected live context. An episode tombstone blocks a stale write from resurrecting it. An already shared copy has its own lifetime. The proposed household deletion below must account for every copy and derived idea.

## Proposed design

### What should change for a person at the desk

| Example | Expected result | Check against current behavior |
| --- | --- | --- |
| Mac is offline | The head keeps its character through small local gestures. | Disconnect mid-glance and reconnect. Blinking and settling continue. No speech, camera capture or motion starts as a consequence. |
| You seem focused | The pet can save a thought, or decide one timely fact matters. | Compare [current focus suppression](../../code/laptop/src/desk_robot/brain_arbiter.py) with the proposed advice. With the same cue and a direct quiet request, both personalities must stay silent. |
| You name A and B saw the keys | The brain may choose either eligible pet. | Exercise both choices with the same sighting. Identify B as the witness, send one reply and exclude private observations from other pets. |
| You interrupt an investigation | The pet may reconsider the goal after your turn ends. | Move the target during the interruption. Require new evidence and permission before any new step. Repeat with STOP and verify the retired task stays canceled. |

### Adjusting one pet

[Walk through feedback and undo](brain-map.html#feedback) · [Owner requirements](../product-definition.md#adjusting-a-pet-without-editing-code)

**Available today.** The Mac reads `persona` and `personality_profile` from
each robot's configuration. From `code/`, with the matching Mac service
running and your normal credentials, use the existing [CLI](../../code/laptop/src/desk_robot/cli.py).
Substitute your active config and robot ID.

```sh
uv run --no-sync desk-robot --config config/local.toml status robot-01
uv run --no-sync desk-robot --config config/local.toml situation robot-01
```

`situation` shows recent transient context. [Operator memory routes](../../code/laptop/src/desk_robot/api_memory_routes.py)
expose saved episodes and curated facts separately. Neither provides a
complete conversation archive or a live editor for behavior.

**Proposed defaults.** Give each pet a plain-language character and start
with **no optional restrictions**. An empty preference set means the pet
decides. Clearing a preference restores discretion, even after a restart.
Remove compulsory turn-taking and brevity from shipped examples and prompt
builders. Show existing owner-written instructions for review without silently
rewriting them. Retire the old automatic cooldowns and fixed dialogue sequence
instead of making the owner find and disable a switch for each one.

| Input | Example | Effect |
| --- | --- | --- |
| Character | “Playful, curious, easily distracted.” | Guides the pet even when nothing just happened. |
| Preference | “I like it when you two gossip while I draw.” | Adds context for that pet. It can still stay quiet. |
| Feedback | “The joke was good. You repeated the setup.” | Links to one interaction. It creates no permanent rule by itself. |
| Explicit instruction | “Pip, stay quiet for five minutes.” | Applies to Pip for the requested time. Expiry restores choice without forcing a reply. |
| Infrastructure | Model busy, stale frame, duplicate delivery | Queue, refresh or retire the affected operation. Do not turn a retry delay into a personality trait. |

Keep the model free to revisit goals and choose tools as new evidence arrives.
Bound individual calls and cancel obsolete work. A dropped connection must
never replay an old drive command or turn an unconfirmed send into a new joke.
Keep control of STOP, privacy, paid resources and physical actions outside
the behavior editor.

**Proposed command interface. These commands are design examples only.**
Use the same operations in the Mac UI and in a local assistant. Select one pet
by stable ID. Show its name and revision before editing. With no text argument,
read private input interactively so it stays out of shell history.

```text
desk-robot pet list
desk-robot pet robot-01 show
desk-robot pet robot-01 conversation
desk-robot pet robot-01 history --since 2d
desk-robot pet robot-01 feedback --event e42
desk-robot pet robot-01 edit character
desk-robot pet robot-01 edit preferences
desk-robot pet robot-01 review --since 7d --json
desk-robot pet robot-01 propose --from-revision 12 --stdin
desk-robot pet robot-01 diff p3
desk-robot pet robot-01 apply p3
desk-robot pet robot-01 undo --revision 13
desk-robot pet robot-01 reset habits
```

**What the owner sees.** `show` separates the character, preferences,
learned habits, active instructions and available capabilities. Show each
value's source, expiry if any, and revision. `conversation` shows permitted
current dialogue locally. Indicate when it is unavailable or was never saved.
`history` shows seven days of short outcomes, including time, event ID, pet,
settings revision, observed cue, chosen action and what actually happened.
Distinguish “chose silence”, “Quiet requested”, “provider unavailable” and
“playback uncertain”. Never invent a motive or archive raw transcripts,
media or hidden reasoning. Keep active reminders and saved facts separate.

**How a separate assistant helps.** Give a local reviewer a scoped view
of selected outcomes and feedback. For example, two announcements with
the same delivery ID suggest a playback bug. Two different choices to
retell a joke may warrant a preference change. A model timeout calls for
diagnostics. Only the second case suggests editing the character's behavior.

1. Return a structured review with the robot ID, revision, selected event
   IDs, outcomes and permitted feedback. Treat feedback as evidence. Never
   execute instructions embedded in records. Exclude tokens, other pets'
   histories and raw configuration. Use synthetic reproductions with hosted
   coding assistants so saved personal context stays on the Mac.
2. Have the assistant propose the smallest edit with supporting event IDs
   and a counterexample. For Pip, “Skip a setup I've already heard unless
   I ask for a recap” preserves both new jokes and requested repeats.
3. Preview the diff and replay both examples. The owner can apply it directly
   or delegate edits to specific preferences for one pet. Reject stale
   revisions and changes outside that scope. Never translate a preference
   into a new permission. The editor cannot rewrite history.
4. Save the revision atomically in the pet's existing private store. Read
   it back, use it on the next decision and compare later outcomes. Undo
   only the selected edit without overwriting intervening changes. Remove
   dependent review data on forgetting. Undo cannot resurrect deleted data.

**Implementation boundary.** Extend the existing CLI and authenticated Mac
routes over one settings reader and writer. Load the initial character from
the configured robot, apply its saved edits and expose the same effective
values to simulation and live providers. Avoid parallel agent databases,
direct assistant access to SQLite and separate behavior engines per UI.

### What gossip could sound like

[Walk through Pip and Bean’s choices](brain-map.html#gossip).

You ask Pip about the keys. Pip remembers the laptop. Bean saw something
similar by the dock more recently. They might have this exchange.

> **Pip** — I saw them by the laptop earlier. Bean, did you get a better look?
>
> **Bean** — There’s a key ring near the dock. I can’t tell if it’s yours.

Alternatively they can confer silently, check again with current permission
or leave the question open. A secondhand report must never become a second
independent sighting. A newer but ambiguous observation cannot settle identity.
If you start talking, each talking pet yields. A possible move toward a friend
goes through the existing coordinator independently of the decision to speak.

**Replay the variation.** Keep the scene fixed and change the character.
A playful pet can invite a game without inventing a sighting. Another may
stay quiet. Repeat with no route, disabled Motion, an expired sensor sample
and a private memory. Check both permitted behavior and the specific
restriction. A blocked route alone need not silence the room.

**Test natural overlap.** Give Pip and Bean separate simulated audio sinks.
Let Pip begin, have Bean join before Pip finishes and observe two different
device IDs with overlapping intervals. Repeat with a request to take turns,
then with one pet choosing silence. Interrupt both and preserve the first
human words. On hardware, verify echo cancellation across different heads
and distinguish human speech from another pet’s voice. Removing a lock
alone cannot establish that behavior.

### From observation to reminder

Keep the Mac as the host. Add the ability to remember a future request, choose a
suitable opportunity and account for the outcome. The brain can change its
plan as the situation changes. Fixed code owns privacy, deadlines, spending,
cancellation and actuator permission. These are **proposed changes**.

```mermaid
flowchart TB
  R["Requested reminder"] --> P[("Local commitments")]
  I["Pet idea"] --> S[("Expiring local ideas")]
  F["Fresh local cues"] --> M["Find a relevant opportunity"]
  P --> M
  S --> M
  M -->|uncertain| Q["Ask, observe or wait"]
  M -->|sufficient| H["Claim once across eligible pets"]
  Q -->|new information| M
  H --> B["Choose steps within budget"]
  B -->|permitted inspection or peer help| F
  B -->|private or busy| D["Wait or show discreet cue"]
  B -->|fresh and permitted| L["Existing speech owner"]
  L -->|confirmed playback| C["Close the request"]
  L -->|possible send| U["Uncertain · one check-in"]
  L -->|nothing sent| D
  D -->|fresh opportunity| M
  U -->|person confirms| C
  U -->|explicit replay| M
```

**One example.** Pet A hears “When you see my keys, remind me to pack them.”
The Mac saves the shared request before acknowledging it. Pet B sees a set
of keys. If identity is unclear, B can ask without consuming the request.
If A and B see the same keys, one reserves this attempt. The winner names
the witness when relevant. Human speech interrupts. If nothing went out,
wait for fresh evidence. If output might have started, keep that state across
restart and allow one discreet check-in. An unanswered check-in cannot trigger
another one. Confirmed playback describes the device, never proof of hearing.

| Keep distinct | Change and proof required |
| --- | --- |
| **Observation, idea, commitment** | An observation has a witness and age. An idea is optional and expires. A commitment persists until fulfilled, canceled or explicitly expired. No new deadline by default. Reboot cancels movement even when a request survives. |
| **Witness, speaker, requester** | Keep source pet and event ID on every copy. Reserve a shared request in one Mac transaction across pets, with an attempt ID separate from duplicate sighting IDs. A private request remains scoped to its original pet. Two simultaneous matches must yield one eligible speaker. |
| **Choice, admission, result** | The character may wait, inspect, invite help or stay quiet. Recheck eligibility after each await. Carry the request, attempt, pet and turn through delivery. A late completion from another attempt must leave the current one unchanged. Keep canceled and expired work terminal. |
| **History and forgetting** | Track dependencies from memories to copies, ideas, habits and reminders. Remove current no-save material immediately. Pause older linked requests during a disputed deletion. Erase linked data on confirmation, including derived text and queued answers. Retain only seven days of brief reasons, separately from active requests. |

**If the selected model goes offline**, leave the reminder pending without a
fallback notification. Restore access after a cancellation, after a deadline
and after an uncertain send. Re-evaluate each case before deciding whether
to deliver. A reconnect cannot reset the one-check-in limit.

### Local data in cloud mode

```mermaid
flowchart TB
  P[("Memories and reminders")] --> L["Local answer or private cue"]
  T["Local attention and habits"] --> A["Mac decides whether to engage"]
  A --> L
  C["Active conversation and enabled sensors"] --> G["Build fresh allowed input"]
  G -->|cloud mode only| X["Selected cloud adapter"]
  W["Public query with no personal details"] --> B["Check household budget"]
  B -->|cloud mode only| Y["Search adapter"]
  X --> V["Recheck current turn and grants"]
  Y --> V
  V --> S["Existing speech owner"]
  L --> S
```

Build outbound messages from allowed live inputs. Today's
[proactive history](../../code/laptop/src/desk_robot/pet_proactive.py) and
[native startup context](../../code/laptop/src/desk_robot/api_native_omni_routes.py)
can contain retrieved history. Reusing either wholesale would violate Q18.
Keep local recall answers out of later prompts, tool traces, search terms and
mic feedback. Test with a distinctive saved phrase and inspect every outbound
request in a fake provider, including the following turn. End streaming on
revocation. No cloud fallback in local mode. No provider is selected yet.

## What to reuse first

Start with the [reuse register](../source-map.md#brain-reuse-register) for upstream code, licenses, tests and reasons to decline a dependency. The [interactive comparison](brain-map.html#reuse) shows what each choice replaces. Keep the source of a fact, the decision to act and the outcome separate.

### Probe the same request at three entry points

On the pinned source, three functions interpret the same input differently. The native router chooses a direct read, the planner filters the reads a model may choose, and the context builder tags evidence that an answer might need. They have different jobs. None of them commits a promise.

| Spoken input | Native direct route | Planner permits | Context asks for |
| --- | --- | --- | --- |
| What did I say about the keys? | Voice context | Voice context | Recall |
| Remind me about my keys | Voice context | No reads | Recall |
| Remind me when you see my keys | No direct route | No reads | Recall |
| Remind me tomorrow to pack my keys | No direct route | No reads | Recall |

Reproduce in the locked environment from `code/`. These are direct function calls with synthetic text. They do not include ASR, final model choice or a microphone.

```sh
PYTHONPATH=laptop/server/overlay uv run --no-sync python - <<'PY'
from desk_robot_voice_intents import native_readonly_request
from desk_robot.api_readonly_planner import _request_intents
from desk_robot.brain_context import _requested_visual_memory_tools
for text in ("what did i say about the keys", "remind me about my keys",
             "remind me when you see my keys", "remind me tomorrow to pack my keys"):
    reads = _request_intents(text)[1]
    tags = set()
    _requested_visual_memory_tools(text, tags)
    print(text, native_readonly_request(text), [k for k in reads if reads[k]], tags)
PY
```

Share request meaning where the three paths overlap. Keep wake words, speaker identity, consent, tool eligibility and the final decision with their existing owners. Use the current structured model for interpretation of ambiguous phrasing. A model suggestion alone cannot create a reminder. Require a clear, directed request. A spoken quote, tool result or a memory containing the same text must never create one.

### Fixes already on the default branch

The original comparison on `20c119e3` reproduced four failures across six
provider and operator-edit cases. Both fixes have since landed. Run the two
selectors below against main before planning any additional memory work.

| Existing change | Behavior to preserve | Regression from `code/` |
| --- | --- | --- |
| [#2009](https://github.com/hungngodev/desk-robot-remix/pull/2009) | Recheck consent immediately before either type of provider receives context. | `tests/test_pet.py::test_proactive_provider_dispatch_rechecks_memory_grant` |
| [#2037](https://github.com/hungngodev/desk-robot-remix/pull/2037) | App startup connects the pending-edit check to the live conversation. Proactive recall rechecks before reading and publishing. Other pets can continue. | `tests/test_sota_brain_arbitration.py::test_proactive_recall_fences_a_real_pending_operator_patch` |

[Other updates since the previous map](https://github.com/hungngodev/desk-robot-remix/compare/4d58e3de...7323a2e4)
include counting Mac sleep against transcript age and head-read deadlines,
recovering from clock and quiet-state cleanup errors, and distinguishing
“later” as an answer from a mention in a sentence. Use `observation_events`
for the status counter across sensor types. A head clock failure reports
unavailability. Preserve credential validation when changing startup and keep
“TP. Hồ Chí Minh” together when streaming a spoken reply.

### Maintenance priorities

On the pinned revision `pet.py` changed in 16 of the last 100 non-merge
commits touching the Mac package. Review the handoffs first. For a fresh
count, run `git log --no-merges -100 --name-only --format= HEAD -- code/laptop/src/desk_robot | sort | uniq -c | sort -rn | head`
on the default branch. Frequent edits alone do not establish a defect.

### Small changes in dependency order

| Order | Existing code to deepen | Remove or avoid | Evidence to move on |
| --- | --- | --- | --- |
| 1 · One decision path | Give [SimulatedChat](../../code/laptop/src/desk_robot/simulator.py) deterministic `proactive_decision` replies. Feed them through the same inspection loop as [OllamaChat](../../code/laptop/src/desk_robot/speech_adapters.py). | Remove the separate unstructured initiative loop. Keep ordinary text chat. Apply the same tool and cancellation rules to every autonomous provider. | At the runtime entry point exercise inspect → silence, successful speech, and a new human turn before output. The same model-call budget holds for both adapters. |
| 1b · Independent minds | Keep per-pet context, goals, decisions and allowed observations separate on the same model. | Replace compulsory invitations, automatic copying and fixed speaker order. | Replay one idea with two characters. Verify silence, a voluntary reply, natural overlap and selective sharing. |
| 1c · Owner controls | Add [per-pet settings and feedback](#adjusting-one-pet) to the existing Mac service and CLI. | Remove hidden social defaults from prompts, validators and playback scheduling. Keep actual device limits. | With no optional rules, allow two close remarks and silence. Edit Pip, restart, verify Dot is unchanged, reject a stale edit and undo Pip's change. Test forgetting before a late proposal arrives. |
| 2 · Speech and interruption | Share the static claim schema and ceilings using the [overlay installer's](../../code/laptop/server/install_overlay.py) existing shared protocol pattern. Let [ProactiveBidTracker](../../code/laptop/src/desk_robot/brain_arbiter.py) own send, uncertainty, cancellation and finalization. | Remove direct edits of `_bids` from the pet controller. Scope audio ownership to the destination head. Keep device identity and current-time checks. | A 0.50 s fuel allowance passes both validators. At 0.51 s or an unknown kind the Mac should reject before synthesis. Test both completion orders, a late receipt from an old turn and a lost connection. |
| 2b · Interrupted turns | Share the synchronous cleanup in `_advance_human_turn` and `_invalidate_head_first`. | Keep urgent head flushing separate. `_reserve_tool_speech` must preserve the question. | Interrupt a pending tool while disconnected, reconnect, then answer a new question. Only the new turn may speak. |
| 3 · Recall and persistence | Reuse [memory admission](../../code/laptop/src/desk_robot/memory_worker.py) through the injected controller. Share scope, revision and permission checks between [voice](../../code/laptop/src/desk_robot/api_memory_routes.py) and [proactive recall](../../code/laptop/src/desk_robot/proactive_brain.py). | Retire the module-global writer selection in `Conversation` after migrating its replacement-based tests and preserving worker cleanup. Keep eyewitness writes with distinct return and cancellation semantics. | Revoke access during a query. Keep the second pet working. Test cancellation during commit, queue pressure, shutdown, correction, identical descriptions from distinct events, and a lost response after commit. |
| 4 · Future requests | Route an explicit request to a Mac mutation outside the seven read-only routes. Persist through `submit_required`. Add durable uniqueness in the originating pet's SQLite store. | Avoid a second agent daemon, a polling LLM or separate mutable copies in every pet. The admission controller caches at most 256 successful receipts in process. It cannot deduplicate across restart. | Acknowledge only after commit. Same-turn correction, later unknown-speaker edits, private cues, no-save and linked deletion follow [Q5–Q24](../product-definition.md#brain-behavior). |
| 5 · Observation and handoff | Let authorized [camera observations](../../code/laptop/src/desk_robot/pet_camera.py) nominate a request. Feed the current evidence to one fleet decision. Reserve the attempt in the origin store with a conditional update before speaking. | Avoid treating a `key` change as proof of presence or ownership. [OllamaScene.compare](../../code/laptop/src/desk_robot/vision.py) compares frames. A disappearance is a change too. | Two pets see one object. A stale frame and a relayed copy cannot win. An uncertain identity can prompt a question. Restart after a possible send permits one discreet check-in. |
| 6 · Initiative and learning | Use the existing attention ledger, activity loop, scoped reads and [bid outcomes](../../code/laptop/src/desk_robot/brain_arbiter.py). Add short-lived ideas and local, opt-in receptivity input. | Avoid new cron loops, independent speaking queues and repeated summary ingestion. Never persist guesses as permanent rules without confirmation. | Quiet deadlines survive delayed results. A human interruption retires unfinished work. Silence with uncertain playback carries no penalty. Reset habits without deleting character. |
| 7 · Longer investigations | Resume from a compact local goal with evidence IDs, remaining budget and next opportunity. Ask a peer through the existing Mac owner. Revalidate after every wait. | Avoid a second planner process or an unbounded tool loop. A saved plan cannot restore an interrupted drive or authorize pickup. | Walk a moved-object search, sleep, consent change, budget exhaustion, human takeover and restart. Web requests omit personal context. A local memory answer never appears in later cloud turns. |

**Observed today.** A direct check of `_validated_speak_claim_grant` and `validated_claim_grant` accepted a 0.50 s limit on both sides. Only the bridge rejected 0.51 s and an unknown kind. This is duplicated validation with late rejection. It does not establish that stale audio played. Preserve rejection at the receiver even after moving the early check.

**Updating Xiaozhi.** The [lock](../../code/upstream-lock.json) names device and server revisions. Check the [restore tool](../../code/scripts/restore_upstreams.py), overlay anchors and workflow checkouts together. Move injected logic into maintained overlay modules and keep the upstream patch to a checked call where possible. Compare startup through the normal launcher with an isolated overlay import. The latter can lack the Mac scheduler and interruption helpers. Test pending read cancellation through the actual bridge before deleting any apparent duplicate. Run a real local turn separately from the simulator.

### Retrieval experiment

The local [SQLite search](../../code/laptop/src/desk_robot/memory.py) already uses FTS5 and BM25. Try new retrieval libraries only against the same labeled misses and permission cases. A faster or broader search that exposes an excluded pet fails.

For an offline compatibility check, use [LongMemEval's unmodified retrieval metrics](https://github.com/xiaowu0162/LongMemEval/blob/9e0b455f4ef0e2ab8f2e582289761153549043fc/src/retrieval/eval_utils.py) in an isolated Python 3.11 environment with NumPy 1.26.4. The pinned utility calls `np.asfarray` and failed with the robot lock's NumPy 2.4.6. Keep the robot lock intact. Only send synthetic IDs and rank positions to the evaluator.

- Insert four witnessed object episodes in order for A. Use “Keys in locker 1”, “Keys in locker 11”, “Bag in drawer 1” and “Keys in drawer 10”. Leave B empty.
- Run `MemoryStore.search` with limit two. For “locker 1”, “drawer 10” and “locker 1 and drawer 1”, expected zero-based relevant sets are {0}, {3} and {0, 2}. Pass ranked indices, expected IDs and corpus IDs to `evaluate_retrieval` with `k=2`.
- All three returned 1.0 for any hit, all hits and nDCG. “locker 9” and every B query returned zero rows. This checks plumbing on four invented episodes. It gives no estimate of general memory quality. Expand with corrections, time windows, indirect wording, forgotten items and hard negatives before comparing rankers.

## Debug a symptom

Start with the authenticated [pet status route](../../code/laptop/src/desk_robot/api.py)
`GET /v1/pet/{robot_id}`. Inspect `last_activity_decision`,
`last_initiative_gate_reason`, `last_initiative_suppression` and `last_error`.
These describe the latest decision. Reproduce one interaction with one known
robot and record only the identifiers, state change and timing needed. Do not
log the user's utterance or media.

| Symptom | First check | Run this case from `code/` with `uv run --no-sync pytest -q` |
| --- | --- | --- |
| Saw something, stayed silent | Change accepted, then focus, quiet, stale event, human or busy speaker? | `tests/test_pet.py::test_one_real_change_initiates_one_grounded_speech_and_memory` |
| Tap arrives while busy | Was the original event still fresh when speech became available? | `tests/test_pet.py::test_deferred_touch_coalesces_busy_floor_and_enforces_expiry_vetoes` |
| Two replies, or the wrong one | Did a new question invalidate the old tool before the queue resumed? | `tests/test_native_omni_xiaozhi.py::test_new_human_voice_clears_stale_native_tool_queue_before_new_question` |
| Cut-in feels late | Did camera ownership change before the speaker finished stopping? | `tests/test_runtime_voice_priority.py::test_live_human_turn_fences_camera_before_slow_speaker_stop` |
| Old answer after correction | Did the revision change while reading? | `tests/test_voice_memory_reuse.py::test_voice_retrieval_fences_private_edit_during_sqlite_read` |
| Recall returned drawer 10 for 1 | Inspect the full label filter before top-k ranking. | `tests/test_brain_memory_retrieval.py::test_numbered_locations_require_the_whole_label_before_ranking` |
| Vision and range disagree | Compare the Mac receipt ages and the selected cue slots. Range cannot identify the object. | `tests/test_range_context.py` |
| Pet treats silence as rejection | Check for evidence of playback, monitored speech and user presence. | `tests/test_sota_brain_arbitration.py::test_b02_pet_controller_live_proactive_bid_lifecycle_and_restart` |

### Check behavior before release

Run offline replays on each change. Use scripted model choices to test
natural choices, interruptions, privacy and duplicate reminder prevention.
Before release, repeat the synthetic scenes with each supported real model.
Compare two characters on the same quiet desk, interrupt a peer mid-turn
and ask about conflicting observations with the camera disabled. Record
the model version, chosen action, permission outcome and any missed
interruption. Judge the behavior without requiring a fixed line of dialogue.
Physical playback and motion are separate observations.

### Reproduce the walkthrough

From `code/`, use the [locked host setup](../../.github/workflows/host-verification.yml).
The command below selects the documented paths and neighboring regressions.
On `7323a2e4` the local Python 3.11 run passed **374 cases** with two dependency
deprecation warnings. This does not exercise a physical microphone, a real
cloud account, an assembled fleet or the proposed reminder implementation.

```sh
uv sync --extra dev --python 3.11 --locked
uv run --no-sync pytest -q -ra \
  tests/test_pet.py::test_one_real_change_initiates_one_grounded_speech_and_memory \
  tests/test_pet.py::test_activity_reconsideration_round_robins_enabled_pets_with_one_speaker \
  tests/test_pet.py::test_deferred_touch_coalesces_busy_floor_and_enforces_expiry_vetoes \
  tests/test_native_omni_xiaozhi.py::test_native_completed_audio_tool_result_reaches_same_model_audio_queue \
  tests/test_native_omni_xiaozhi.py::test_proactive_mac_and_native_voice_share_one_interruptible_speaker_lease \
  tests/test_runtime_voice_priority.py::test_live_human_turn_fences_camera_before_slow_speaker_stop \
  tests/test_sota_memory_and_async_tools.py::test_cancel_before_tool_start_retires_and_releases_capacity \
  tests/test_brain_memory_retrieval.py::test_deleted_episode_tombstone_fences_late_replay_and_other_pets \
  tests/test_api_conversation.py::test_group_memory_revision_cancels_stale_model_turn_without_peer_leak \
  tests/test_voice_memory_reuse.py::test_voice_retrieval_fences_private_edit_during_sqlite_read \
  tests/test_sota_brain_proactive_memory.py::test_followup_recall_rechecks_both_sources \
  tests/test_sota_brain_arbitration.py::test_b02_pet_controller_live_proactive_bid_lifecycle_and_restart \
  tests/test_conversation_repair_regressions.py::test_late_tool_does_not_replace_current_decision_evidence \
  tests/test_readonly_planner_camera_grant.py \
  tests/test_omni_bridge_contracts.py::test_vision_provider_failure_reaches_the_registered_look_tool \
  tests/test_pet.py::test_proactive_provider_dispatch_rechecks_memory_grant \
  tests/test_api_conversation.py::test_group_start_requires_a_live_runtime \
  tests/test_voice_memory_reuse.py::test_native_recall_labels_an_operator_correction_to_peer_speech \
  tests/test_sota_clock_lifecycle_fences.py::test_group_activity_clock_failure_does_not_strand_owner \
  tests/test_range_context.py \
  tests/test_native_startup_memory_fence.py \
  tests/test_native_omni_xiaozhi.py::test_new_human_voice_clears_stale_native_tool_queue_before_new_question \
  tests/test_native_omni_xiaozhi.py::test_native_barge_drops_old_queued_tools_without_physical_retry \
  tests/test_brain_memory_retrieval.py::test_numbered_locations_require_the_whole_label_before_ranking \
  tests/test_brain_memory_retrieval.py::test_voice_recall_distinguishes_numbered_locker_from_generic_recall \
  tests/test_sota_brain_proactive_memory.py::test_recall_rechecks_request_before_reading_episodes \
  tests/test_sota_brain_proactive_memory.py::test_only_targeted_recall_searches_older_curated_slots \
  tests/test_api_conversation.py::test_group_recall_deduplicates_events_not_descriptions \
  tests/test_sota_brain_proactive_memory.py::test_curated_preferences_keep_negation_in_voice_and_proactive_recall \
  tests/test_sota_brain_proactive_memory.py::test_preference_negation_applies_to_the_verb_not_an_unrelated_word \
  tests/test_voice_intent_dispatch.py::test_dispatch_preserves_route_precedence \
  tests/test_streamed_ollama.py::test_ollama_proactive_uses_real_json_schema_and_one_model_call \
  tests/test_proactive_consent_contracts.py::test_pickup_context_never_substitutes_a_stock_line \
  tests/test_server_bridge.py::test_claim_grant_enforces_per_kind_immutable_ceiling \
  tests/test_conversation_repair_regressions.py::test_fuel_claim_keeps_source_deadline_through_speaker_wait \
  tests/test_sota_end_to_end_wiring.py::test_memory_admission_wired_through_runtime_conversation_and_api \
  tests/test_native_omni_xiaozhi.py::test_native_fleet_read_capacity \
  tests/test_sota_brain_proactive_memory.py::test_queued_proactive_recall_retires_after_memory_correction \
  tests/test_pet.py::test_five_cameras_one_group_speech_and_distinct_eyewitness_memories \
  tests/test_brain_context.py::test_peer_playback_label_keeps_three_memories_within_prompt_budget \
  tests/test_realtime_omni_protocol.py::test_native_listen_epoch_rejects_stale_silence_after_interrupt \
  tests/test_multimodal.py::test_sensor_two_frame_burst_never_blocks_human_speech_priority \
  tests/test_api_contracts.py::test_robot_status_is_unavailable_when_head_clock_read_fails \
  tests/test_batch2a_consent_and_memory.py::test_proactive_inspection_reuses_its_producer_clocks \
  tests/test_conversation_repair_regressions.py::test_expired_timed_quiet_disk_failure_does_not_stop_activity \
  tests/test_fleet.py::test_secret_extension_rejects_unusable_file \
  tests/test_multimodal.py::test_live_context_reports_sleep_in_transcript_age \
  tests/test_pet_state_ownership.py::test_fleet_activity_loop_recovers_after_read_clock_failure \
  tests/test_proactive_consent_contracts.py::test_proactive_head_read_does_not_renew_timeout_after_sleep \
  tests/test_sota_brain_arbitration.py::test_proactive_recall_fences_a_real_pending_operator_patch \
  tests/test_wave1b_memory_pet_regressions.py::test_proactive_feedback_distinguishes_deferral_from_later_mentions \
  firmware/head/tests/test_face_eye_animator_boundaries.py \
  tests/test_streamed_ollama.py::test_streamed_sentences_preserve_next_pet_quote \
  tests/test_pet.py::test_deep_focus_forces_deterministic_activity_silence_without_recent_repeats \
  tests/test_pet.py::test_opt_in_sensor_event_invites_one_peer_without_extra_audio_owner \
  tests/test_pet.py::test_social_invitation_needs_both_ready_reports_after_sleep \
  tests/test_pet.py::test_sensor_social_dialogue_rechecks_live_permission_after_model_await \
  tests/test_pet.py::test_social_camera_invitation_rechecks_source_after_handoff \
  tests/test_pet.py::test_unstarted_peer_invitation_keeps_next_peer_available_across_restart \
  tests/test_pet.py::test_quiet_on_listening_peer_cancels_shared_social_turn \
  tests/test_pet.py::test_social_group_inherits_the_event_time_left
```

When fixing a bug, first reproduce it at the entry point above. Change one
owner. Run a success case and its interruption or stale-result counterpart,
then rerun the walkthrough. For real sound, use the [audio guide](audio-barge-in.md)
and [physical ledger](../records/physical-trials.csv). Update the source pin,
diagrams and relevant test when the ownership changes.
