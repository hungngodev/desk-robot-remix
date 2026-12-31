# Pip · one desk pet from first conversation to a working body

**Product promise.** The owner should only need to buy the selected parts, assemble one pet, its marked dock and the shared station, and follow guided physical setup. Pip should wake up with its own character, hear an interruption, notice something on the desk, remember a commitment, investigate on its own, handle an object when asked and return to charge. The Mac supplies local intelligence and tools. A virtual body lets engineers repeat this entire experience before assembly. The finished product lives on the desk.

**Resume here.** [PR #2081](https://github.com/hungngodev/desk-robot-remix/pull/2081) remains open. Keep the tested integration together. Next, demonstrate one unscripted, interruptible interaction from an empty profile and settle the body, power and packaging assumptions alongside it. Those decisions constrain almost every later step. Keep full checkout on hold while the design and quotes are incomplete.

[Status](#where-we-are) · [Delivery sequence](#delivery-sequence) · [Brain requirements](#one-mind-across-time-and-bodies) · [Perception and action](#perception-and-action-specialists) · [Open problems](#problems-to-reproduce-first) · [Research](#evidence-and-reuse) · [Shopping](#first-unit-purchasing) · [Team](#how-the-team-works) · [79 issues](#issue-register) · [65 detailed steps](#implementation-and-testing-roadmap) · [15 sessions](#whole-session-scenarios)

## Current work

**Current work · Prove one interaction across the whole system.** Use the [replay results](#what-changed-in-the-replay) to distinguish current behavior from the baseline failures below. Apply the [work packages](#technical-work-packages) to each unfinished path. Keep previous revisions in Git.

| Next decision | Investigate now | Return to the team |
|---|---|---|
| Can Pip sustain one trustworthy conversation? | B02–B05 and B08, P01–P02. The interaction and privacy reviewers trace a real correction from input to audible output. | A timeline with a positive answer, interrupted answer, guest arrival and delayed old result. Mark which observations are still simulated. |
| Can Pip start moving from the owner’s controls? | B13, P03 and P05. A cold start and one Motion choice now enable a measured virtual step. The extra virtual floor instrument has no physical equivalent yet. | Trace support across a full swept footprint from the fitted sensors, including missing returns, slip and a changed start. |
| Is the selected body possible and affordable? | P08 and the [unpriced rows](hardware/pip-cart.md). Compare a changed shell or protected mount against the measured drawing constraints and modeled power corners. | One dimensioned option per viable alternative, attainable sensor pose, delivered-cost range and which choice would invalidate the simulated desk. |

**Next integration test.** Give Pip a specific object in a cluttered scene. Interrupt and correct the target while the request is live. Verify the next view, the recalled observation and the eventual action all refer to the corrected target. Keep unsolicited observation separate from a movement request. The [specialist work order](#order-of-work-and-independent-proof) identifies the owner of each result.

For each decision, identify the current source, applicable research and contradictory evidence before changing the design. Before phase 1, pin the assumptions, reproduce the failure or identify what remains unknown, and choose an independent way to observe the result. Return a finding to this table when it changes a dependency. Otherwise record it on the relevant issue.

## Where we are

The acceptance target is [PRODUCT](PRODUCT.md). [BRAIN](BRAIN.md) describes the production paths and [the diagram](brain-map.html) shows how the parts interact. [HARDWARE](HARDWARE.md), [the wiring map](hardware/wiring.md) and [the generated cart](hardware/pip-cart.md) own build facts. This plan owns delivery order, disputed assumptions, dependencies and what constitutes proof. Later sections retain detailed work instructions. A recorded test, proposal or closed discussion alone cannot change a product requirement.

| Decision | Current evidence | What changes the decision |
|---|---|---|
| Review [draft #2292](https://github.com/hungngodev/desk-robot-remix/pull/2292) | Its base is PR #2081 at `1811f9b7ffc4aedb09f3b04108b3f1c54055f0ba`. Historical host and head runs increased from 17,120 passes at `e35a4afc8` to 17,352 at `ffb1e031f` with one legacy boot-identity skip. Later work below has separate verification. | Review the integrated diff and verify CI on the published revision. |
| Demonstrate one pet | The [Mac file replay](BRAIN.md#replay-the-digital-voice-path) used Apple recognition, Qwen3 8B, MuJoCo and Kokoro. Pip retained its clip through an acknowledgment, cut it for a correction, called `look` for a red key and stopped on request. | Measure echo, cutoff and retained words through the live Mac and Sense independently. |
| Trust the virtual body | [Both simulators](../code/tests/test_virtual_spatial_startup.py) survey from an empty map. In scripted live-clock runs, each moved about 10.6 mm into the adjacent cell, stopped and saw the key again. Both correctly withheld arrival. | Replace the synthetic depth grid with evidence available to the assembled robot. Prove dock anchoring, corrected search, verified arrival and placement. |
| Release the order | The [live subtotal](hardware/pip-cart.md) excludes unquoted work and delivery. The power model and tray geometry expose design conflicts. | One internally consistent drawing set, source and wiring trace, simulated limits, complete delivered quotes, reconciled stock and an actual build rehearsal. No assembled robot is needed for this decision. |
| Release hardware | Five paper references and 24 prototype meshes export and verify. The current physical-trials register has no observations. | After assembly, obtain the measured cutoff, fit, thermal, motion, grasp, charge and audio results specified in [acceptance](#acceptance-matrix). |

**Why the backlog survived.** Independent branches can pass while disagreeing about session identity or stale results. Tests can supply a map, a permission, a reminder or a result the normal application never creates. A rendered shape can be perfectly valid and still fail to fit. A seller can quote a chip without the assembled module the build requires. These four failure modes explain why the integrated test count and the finished experience differ.

**Evidence anchors.** The proposed code line is `codex/pip-single-pet-2081`. The local milestones are `16af4d2ce` (42 proposals), `6faefd16f` (three more), `1c9b4e054` (single planning owner), `8e1fa4c7b` (virtual actuator and floor behavior), `930115761` (voice sessions), `d18bbdd8c` (cart and power) and `e35a4afc8` (CAD exporter). The last code tree is `a8b301d26350c5e136b53aff3c358804c66f3331`. The model probe was on the cart revision. The final host suite, virtual verifier and firmware host tests ran after CAD restoration. No hosted check is inferred.

## Delivery sequence

Use the following order to decide when work can advance. The numbered engineering steps below are reusable instructions. Keep steps already proven and revisit only their changed assumptions. One production owner integrates. Each workstream has an independent reviewer and a concrete demonstration.

```mermaid
flowchart TD
    A["0 • Agree on the product, inventory and evidence"] --> B["1 • One local conversation from cold boot"]
    A --> H["Hardware • Bound power, packaging and sensor geometry"]
    B --> C["2 • Private memory, initiative and interruption across days"]
    B --> D["3 • Observe and move from an empty desk map"]
    H --> D
    C --> E["4 • Find, carry, place, dock and recover"]
    D --> E
    H --> Q["Procurement • Quote and rehearse the whole build"]
    E --> F["5 • Reproduce the complete software experience"]
    Q --> G["6 • Decide the complete order"]
    F --> G
    G --> I["7 • Commission the same individual in the real body"]
```

| Delivery phase | Accountable owner and input | Demonstration required before advancing | Reuse detail |
|---|---|---|---|
| 0 · Product and baseline | Integration lead with test reviewer. Start from the tested tree and compare changes since. | Every requirement has an owner and a test or an explicit gap. Preserve all meaningful local work. Reconcile the one moved PR revision, trace drivers and app entry points, identify which decisions need sources. | Steps 1.1–1.7, issue register, research review |
| 1 · One live conversation | Interaction owner with independent audio review. Empty private profile, local services and one virtual pet. | Launch without a browser. Speak while Pip looks. Correct the object, interrupt playback, disable real capture, close the view and restart. No obsolete reply, duplicated effect or lost first words. Measure what the audio sink actually emits. | 2.1–2.7, 3.1–3.7, 3.10, 4.1–4.5, S01–02, S04, S08 |
| 2 · A private mind over time | Memory and behavior owner after the turn identity works. | A real model creates a reminder and initiates a project, adapts after feedback, handles a guest, pause and outage, then remembers appropriately after a simulated fortnight and real restarts. Forgetting reaches every derived copy. | 3.8–3.9, 4.6–4.12, S03, S05–07, S15 |
| 3 · One safe step from observation | Robotics owner with perception and firmware review. Use the agreed geometry and one explicit Motion tap. | Boot with no injected grid, transform, safe cells or permit. Capture the dock marker, establish a pose and supported floor, take one bounded step and measure it. Repeat with a stall, missing marker, pickup, STOP and reconnect. | 4.13, 5.1–5.7, 5.10, 6.3–6.8, S09–10, S13 |
| 4 · Complete a job | Manipulation and dock owner with an independent simulation observer. Requires 2 and 3. | “Put the key beside the mug.” Correct red to blue, verify pickup, transport and placement from evidence, then return to charge. Repeat with candy. Slip, a moved mug, an occupied route, false dock and low reserve must change the outcome. | 5.8–5.9, 6.5–6.9, S11–12 |
| 5 · Reproduce and transfer | Release engineering with a reviewer starting from a clean checkout. | Run S01–S15, inject conflicting timing, repeat with local models and synthetic media, swap bodies, inspect retained state, re-run the complete build matrix and review user-visible failures. Revalidate the new remote head before deciding #2081. | 5.11, 6.9–6.10, 7.1–7.7, S14 |
| 6 · One complete order | Hardware and sourcing owners work from phase 0 onward. | Finish the two parallel tracks below. Rehearse assembly with the same revisions used in phase 5. Show exactly what to order, how many packs and why each part is there. Requote substitutes and disclose the smallest demonstrated overage. | 6.1–6.4, 6.7–6.10, cart rows 1–22 |
| 7 · First assembled unit | Builder and hardware reviewer. Physical checks begin only once the unit exists. | Inspect unpowered, flash in isolation, confirm controls, run guided setup, then supervised movement, handling and dock trials. Replace simulated tolerances with measurements. Open fleet work only after the one-pet results hold. | A1–A6 and A8–A12, spatial trials, then A7 |

**Two tracks start at phase 0.** Electrical and mechanical work bounds geometry, sensing, currents and the virtual plant. Sourcing checks real variants, stock, references and quotes while those bounds are being worked out. Let the brain team use labeled fixtures in parallel. A fixture unblocks engineering and remains visible as a limitation of that experiment.

**First joint review.** Bring the cold-start recording made with synthetic input, the outcome of a corrected search, one failed unseeded route, the budget calculation under load, a tray overlay and the itemized quote gaps. Decide which assumptions the next work will remove. A change to a speaker, mounting height or input rail must reach the simulation, code and cart before repeating the affected demonstration.

## Which work survives the next update

The PR and issue inventories are a captured work queue. Before opening #2292, all 79 issue IDs matched the snapshot and 46 PRs were open, including #2081. The only changed follow-up was [#2285](https://github.com/hungngodev/desk-robot-remix/pull/2285). Its [new head](https://github.com/hungngodev/desk-robot-remix/commit/1835583eb5f2e0a1f03caab684fe0c65987c0a8c) differs from the snapshot. All five resulting diff hunks in the dashboard and its test were found in the candidate. Review the final source and the exact target before considering it superseded. Do not stack the same fix again.

| Workstream | Existing result to preserve | Successor proof |
|---|---|---|
| PR integration | 47 failures in the first 36 changes. Six resolved in the 42-head replay. After the remaining changes and repairs, all 47 had a current passing case. | Compare each hunk and affected assertion with the remote parent. Where a PR already contributes to the candidate, retain attribution and verify its actual outcome. Keep only a distinct residual patch. |
| Voice and tools | Local voice-session identity, cancellation, permission recovery and actionable stale reading responses. | P01–P02. Follow the session into audible output and the owner’s controls. |
| Autonomy | Existing tool registry, persistent store, character and discretionary behavior. | P04. Replay a week of activity without inserting successful outcomes into the database. |
| Movement | Single planning owner, measured progress, better virtual actuator and floor handling. | P03 and P05. Qualify the normal launch, then handle contact and recovery under P06–P07. |
| Hardware | Electrical sweep, restored exporter, five paper pages, seller totals and fit result. | P08. Reconcile the new drawing and prices with every affected channel, input and output. |

**First checkpoint for the next session.** Read the saved revision and the current diff. Revisit the private source register and current production owners. Select the first uncovered phase-1 behavior, a correction during a private reminder lookup through the normal local launch. Start with synthetic media, two possible keys, a guest joining and a delayed old result. Record expected and actual outcomes before any fix. In parallel, challenge the tray, optics and power choices against the same assembly. Avoid another kickoff, reopening the 47 resolved cases by count or a new architecture rewrite.

## One mind across time and bodies

[Visit the storyboard](pip-storyboard.html) · [What the owner can change](BRAIN.md#cli--api-self-tuning) · [A week with Pip](#a-week-with-one-pet) · [Inspection and feedback](#reviewing-a-selected-interaction)

The experience is the unit of completion. Pip makes choices from character, goals, current observations, recent interaction and remembered context. The Mac runs the model, services and tools. Each pet owns its inner life, microphone, speaker and expression. One pet can be interesting on its own. Future pets may overhear allowed speech, selectively share a detail, approach, disagree or overlap. Keep private material private. Avoid designing a group moderator while one pet still needs help finishing its own task.

### What the owner expects

| ID | Requirement and product decision | How to tell it works |
|---|---|---|
| B01 · Personality | A plain-language character guides curiosity, social timing, decisions and evolving interests. Avoid forced silence, compulsory chatter, quotas, scripted acknowledgments and universal wait periods. Inferred focus is advice. | Replay the same quiet desk with different characters. An original game, a glance, continuing a private project and simply waiting can all be good. A reviewer should be able to explain each choice from that pet’s situation. |
| B02 · Conversation | Continuous local voice works without a browser. A name, tap or clear address can open a conversation. Uncertain address can draw a listening look. Hear ordinary speech during an answer. Track corrections, topic changes and backchannels. | Ask about keys. Say “mm-hmm”, then “actually the blue ones”. Preserve the start of the correction. Stop obsolete audio, retire its result, keep useful context and decide whether the old task still matters. No fixed filler while thinking. |
| B03 · Priority | The local stop and fault path always wins. Human speech preempts lower-priority sound. Tool results and spontaneous contributions compete only while relevant. Timed silence is binding. Quiet reflection may continue. | Interrupt at capture, inference, tool execution, speech generation and playback. During “quiet for five minutes” allow no unsolicited speech or movement. On expiry reconsider from fresh context. Never replay old jobs. |
| B04 · Perception | Combine camera, touch, directed sound when observable, motion, room events, device status, commitments, optional [gaze estimates](#what-the-person-might-be-looking-at) and opt-in Mac attention. Preserve event time, source, identity, uncertainty and whether it was witnessed or reported. | Show real keys during a virtual game. Keep demonstration, remembered sighting and current discovery distinct. Disable Camera during a lookup. Real capture and late use stop, virtual sight remains available. Do not turn a sound into an assertion about its source. |
| B05 · Tools | One decision path for the simulator and real model. Let the pet listen while a tool investigates. Parallelize independent reads. Serialize effects. Check identity, permission and relevance again after a delay. | The seven existing decision tools are `look`, `inspect`, `recall`, `express`, `remind`, `idea` and `approach`. Follow each through an actual request, schema, handler, device or storage, result and answer. A timeout, partial effect, refusal or cancellation must remain distinguishable. |
| B06 · Truth | Separate planned, requested, accepted, observed, interrupted and unknown. The robot may explain uncertainty, look again or defer. | Treat an accepted audio buffer, queued movement and a stored game proposal as separate from something heard, reached or played. Ask for battery status with valid, expired and absent readings. No invented value or silent dead end. |
| B07 · Memory | Preserve useful context efficiently. Search local summaries, read the relevant evidence, distinguish observations from inferences, keep each pet’s conversations and goals private. | Find the keys as last seen yesterday even when absent now. Say which is which. A second pet gets no implicit access. A virtual memory may survive transfer but cannot locate something on the real desk today. Measure context size, retrieval errors and cost. |
| B08 · Commitments | A clear request creates one reminder immediately, with confirmation after storage. Correct it in the same turn. Unknown speakers need Mac confirmation for older edits. Support voice and Mac cancellation. | Distinguish due time, event, optional deadline and relevance check. Never quietly delete an open-ended request. A similar key may prompt a question. Keep private details hidden from guests. Keep pending during model outage. Permit one suitable follow-up after uncertain delivery. |
| B09 · Agency | Curiosity can become an expiring idea or a continuing project. Pip may experiment, play and alter its virtual world while the Mac is awake. A paused project stays paused. | Start a project without planting it in storage. Revisit at days 2, 7 and 15 with distractions, background work, a restart, a pause and a correction. Verified progress survives. A withdrawn instruction cannot be revived by a late callback. |
| B10 · Learning | Learn modest habits from attributed outcomes. Show learning separately from character and support undo and reset. Ask before saving a lasting personal inference or rule. Never learn new permissions. | “Good catch, terrible timing” should preserve the useful topic while changing timing. Ignore missed or interrupted output as evidence of dislike. Check reversal after later feedback and after deleting its source. |
| B11 · Control and privacy | Motion requires a fresh tap after boot. Camera and Mic choices should persist independently with visible live indicators. Respect physical mute. Use local reason summaries for seven days, no default raw media archive. Let the owner select individual interactions for local review. | Give the owner a single route from “why did Pip do that?” to evidence age, tool outcome, edit, forget, pause or reset. No app names or content in opt-in attention. “Between us” prevents sharing. “Don’t remember this” removes related derivatives. Pause disputed older items while confirming consequential deletion on the Mac. |
| B12 · Embodiment | Match eyes, optional light and sound to current attention and action. Keep blink, settling and local style alive while the Mac is delayed. Offline animation cannot initiate capture or drive. | Disconnect during a glance and while speaking. Confirm listening eyes on interruption, no old reply on reconnect, persistent style without prompt storage, and independent privacy and fault indication. |
| B13 · Action | Curiosity can lead to inspection, approach and exploration with Motion enabled. A person must request handling. One clear placement request covers the steps needed to finish that task. | Target change causes reconsideration. Stop sending stale steps while deciding. Respect cancellation and the explicit object and destination. End with visible evidence of placement or a truthful partial outcome. Handle low energy within the measured return reserve. |
| B14 · Continuity | One identity survives virtual life, restart and a change of body. Closing the small Mac view should leave the local service alive while the Mac is awake. The expandable desk is a development instrument. | Save the meaningful world, habits, private memory, progress and preferences. Drop expired turns, poses, permits and movement commands. Recover after sleep, missing model and shutdown without duplicate processes or lost private work. |

**Precedence of decisions.** The later instruction for independent private minds replaces a shared conversation database. Personality chooses behavior within privacy, user commands, spending and real safety limits. A binding timed silence request takes priority over a character’s playful disobedience. Motion enable and a specific handling request serve different purposes. The current build is local-only. The earlier optional cloud proposal remains outside this release. Saved memory, learned habits and Mac activity stay local. No paid provider, automatic fallback or cloud observation is required. Owner-visible tuning belongs in the existing CLI or Mac controls, with values validated once and optional behavioral limits inactive initially.

### One interaction the whole team should review

1. At a fresh boot the pet animates, checks which devices are present and can converse while Motion is off. Start a local conversation without a dashboard or preloaded transcript. The operator sees which sources are active.
2. “Remind me when you see my keys.” Pip saves the commitment once. During a game show an example on the real camera. Move similar keys in the virtual world. Inspect what Pip saw, what it believed and what it chose to say. The person can correct the interpretation.
3. While the pet checks a new sighting, start speaking and correct the color. Delay the old model result and an earlier tool result past the correction. Measure the actual audio endpoint, preserve the new words and prevent an outdated action.
4. Introduce a guest, a five-minute silence request and a model outage. Verify no private speech, no lost obligation and no replay on recovery. On a later valid observation, complete the reminder once. Give mixed feedback and inspect what changed.
5. Ask to put the key beside a mug. The operator has enabled Motion. Have the pet see the dock, establish its location, search, approach and verify each physical effect. Inject a slip or move the mug. The pet may recover, reconsider or ask. Verify the final relation independently.
6. Change the energy state, make one dock signal misleading, then restore valid evidence. Observe a safe approach, contact, corroborated seating, current and a safe exit separately. Restart with the same personality, an unfinished game and no motion permit.
7. Repeat with the second object and a body swap. Compare behavior, state, source labels and endpoint measurements across runs. Review one timeline containing just the permitted evidence. A recording chosen for debugging must never become general-purpose memory.

## Perception and action specialists

**Design decision for B02–B05, B12 and B13.** Pip needs to tell what happened, what is true now and what changed because of its own action. Keep one pet making those decisions. Give each measurable perception or control job an owner, a bounded input and a way to test its errors independently. The jobs below refine the [delivery sequence](#delivery-sequence) and the [65 engineering steps](#implementation-and-testing-roadmap). They are proposed work unless a result explicitly says it was observed.

[Architecture review](#specialist-architecture-review) · [Brief event](#the-missing-middle-frame) · [Pickup stall](#a-connected-camera-can-still-starve-pickup) · [Specialist contracts](#who-processes-each-stream) · [Gaze and heat maps](#what-the-person-might-be-looking-at) · [Grasp and placement](#from-that-one-to-verified-placement) · [Order and proof](#order-of-work-and-independent-proof)

```mermaid
flowchart TD
    Real["Enabled Sense, body and room devices"] --> In["Per-source samples with time and uncertainty"]
    Sim["Virtual optics, acoustics and buses"] --> In
    In --> AV["Audio, frame selection and tracks"]
    In --> Signals["Touch, motion, environment and power"]
    AV --> Attention["Optional human attention estimate"]
    AV --> E["Evidence for this pet and world"]
    Attention --> E
    Signals --> E
    E --> Episodes["What changed, what contradicts it and what remains unknown"]
    Episodes --> Mind["PetBrain with character, memory and current goals"]
    Mind --> Look["Look again, ask, wait, remember or respond"]
    Look --> AV
    Mind --> Task["Requested task, current target and permitted effect"]
    Task --> Control["Existing controller verifies geometry and progress"]
    AV --> Control
    Signals --> Control
    Control --> Body["WROOM or corresponding simulated body"]
    Local["Local STOP, cliff, contact and actuator limits"] --> Body
    Body --> In
    Control --> E
    Sim -.-> Judge["Independent test scorer only"]
```

**Reuse first.** Reachy Mini's conversation app has [local voice detection](https://github.com/pollen-robotics/reachy_mini_conversation_app/blob/2679150eefca398121e6d8685977dd139aee73b0/src/reachy_mini_conversation_app/audio/local_vad.py#L14-L18), [background tools](https://github.com/pollen-robotics/reachy_mini_conversation_app/blob/2679150eefca398121e6d8685977dd139aee73b0/src/reachy_mini_conversation_app/tools/background_tool_manager.py#L29-L66) and [a motion owner](https://github.com/pollen-robotics/reachy_mini_conversation_app/blob/2679150eefca398121e6d8685977dd139aee73b0/src/reachy_mini_conversation_app/moves.py#L6-L24). Its [camera tool](https://github.com/pollen-robotics/reachy_mini_conversation_app/blob/2679150eefca398121e6d8685977dd139aee73b0/src/reachy_mini_conversation_app/tools/camera.py#L38-L55) can supply the [realtime backend](https://github.com/pollen-robotics/reachy_mini_conversation_app/blob/2679150eefca398121e6d8685977dd139aee73b0/src/reachy_mini_conversation_app/huggingface_realtime.py#L1165-L1182) with an image. Adopt that division of responsibility selectively. Use a signal filter for contact, geometry for reach, a learned detector for recognition and the conversational model for meaning. Keep the existing [runtime](../code/laptop/src/desk_robot/runtime.py#L347-L365), speech service, camera and device owners. These are testable jobs within those owners. No new daemon per row.

### Specialist architecture review

**Start with a corrected search.** Ask Pip to find the keys, interrupt with “the red ones, by the laptop”, then move one key while the old search finishes. Score the object Pip reports, what it remembers and the target it approaches independently. A late tool result must never restore the first target. Include a run with no visible match. Pip decides whether to look again, ask, or wait. Use this same scene to judge each addition below.

The proposal describes `488b60b6`. These experiments used `6c6483cfa`, 226 commits later. Reuse the [existing virtual world](../code/laptop/src/desk_robot/virtual_desk.py), [MuJoCo desk](../code/laptop/src/desk_robot/desk_lab.py), camera stream, reminders and action owners. The numbers below are local synthetic comparisons on an M1 Max. They establish no accuracy, cost or timing guarantee on a physical pet.

#### Four jobs with different deadlines

| Owner | Input and decision | How to tell if it works |
|---|---|---|
| Body, head and station firmware | The body alone inhibits motion. The head owns audio, camera and expression. The station reports observations. | Stall the Mac while driving in simulation. Observe local stop and discard expired requests after recovery. |
| Fast signal handlers | Process actual timestamped samples. Separate possible speech from confirmed interruption. Preserve the beginning of the utterance. | Log onset, attenuation, confirmation, cancel, last output and device receipt independently, including a short backchannel and echo. |
| Vision and sensor specialists | Use the newest eligible frame for tracking. Preserve brief changes, contact edges and faults before replacing a sample. | Slow a detector across an appearance and disappearance. Retain the episode without presenting the vanished object as current. |
| [PetBrain](../code/laptop/src/desk_robot/pet_brain.py) | Read a bounded summary of relevant changes, uncertainty, source and pending goals. Choose when to investigate, remember, express, talk or remain quiet. | Quiet and privacy still apply. A focused person or a familiar scene informs discretion. Neither forces silence. |

Build the summary from current owners in one serialized update per pet. Keep real and simulated observations distinct. Bind evidence to capture time, boot, permission and map identity. Latest-value replacement works for poses. One-off events require ordered delivery and actions require separate completion receipts. A snapshot cannot grant motion. Start with these semantics before introducing another store or scheduler.

#### How much evidence survives the camera pipeline?

In each set, two renderers show two targets at twelve positions each. The simulator detector saw every target on direct inspection. The proposed global blur, clipping and contrast checks discarded 44/48 appearances on the first set and 46/48 at different positions. The first decision should be which region merits inspection. A direct request, a grasp or a possible brief event needs its own route to a fresh view.

| Experiment across both sets | Appearances found | Unwanted triggers on camera shifts | Unwanted triggers on dimming |
|---|---:|---:|---:|
| [Current change gate](../code/laptop/src/desk_robot/vision.py) | 23/96 | 26/96 | 0/96 |
| [Registered residual](../code/laptop/src/desk_robot/scene_motion.py) plus connected regions and local quality | 76/96 | 79/96 | 6/96 |
| Same regions after OpenCV phase correlation | 76/96 | 0/96 | 6/96 |

All three ignored identical and recompressed frames. The regional methods still missed 20 candy appearances. In a separate test, alignment decreased detection of genuine 3 mm shifts from 12 to 8 of 21 observable pairs. Compare against independently observed body motion and stationary landmarks before using compensation. Measure false wakes, missed events, stale identity, time to correction and model calls on the same held-out sequence.

[RF-DETR](https://rfdetr.roboflow.com/latest/learn/pretrained/) with [COCO classes](https://raw.githubusercontent.com/ultralytics/ultralytics/main/ultralytics/cfg/datasets/coco.yaml) lacks house key and wrapped candy labels. First demonstrate a prompt or trained detector that finds both among distractors. Then try [BoT-SORT](https://trackers.roboflow.com/latest/trackers/botsort/) at the observed frame rate and [EdgeTAM](https://github.com/facebookresearch/EdgeTAM) for masks. Test identity across occlusion and two similar keys. Reuse [DINOv2](https://github.com/facebookresearch/dinov2) features only for the same permitted image and compatible preprocessing. A tracked mask alone proves neither grip nor placement.

#### What the simulator must reproduce first

1. **Travel.** A 20% command for 100 ms moved the virtual body 5 mm. A host build of [StepperDrive](../code/firmware/body/lib/StepperDrive/StepperDrive.cpp) scheduled two half-steps, about 0.050 mm assuming 32.5 mm effective diameter and 4,075.77 half-steps per revolution. STOP at 50 ms can precede the first step. Replay [controller](../code/laptop/src/desk_robot/controller.py) arrivals, acknowledgments, phase changes and stops against both. Recheck route horizons and attempt limits against measured progress.
2. **Renewal.** In a synthetic 150 mm approach at 40%, renewing every 140 ms took 37.67, 42.14 or 48.10 seconds at service intervals of 50 µs, 1 ms or 2 ms. Only 60 ms remains before a 200 ms deadline. A 4 FPS stream cannot supply a new image for every renewal. Exercise contention, stale observations, watchdog, lease expiry, STOP and disarm before enabling continuous commands. A keepalive alone cannot renew drive.
3. **Rendering.** An isolated [MuJoCo 4.2](https://mujoco.readthedocs.io/en/4.2.0/python.html) run passed 151 focused tests with the standard renderer. The Filament helper failed to import on the tested Python 3.11 environment. On 3.13 the fixture detector found 8/8 targets with Classic and 0/8 with each of three Filament lighting configurations. The backend reported OpenGL. Retain the existing dependency until image parity is understood.
4. **Gaze.** The [fixed-focus OV5640 specification](https://files.seeedstudio.com/wiki/XIAO/Seeed_Studio_XIAO_ESP32-S3_Series_Datasheet-26.11.3.pdf#page=61) lists 20 cm minimum shooting distance. The simulated near target lies about 93 mm from the lens. Verify focus separately from field of view. A 120° diagonal rectilinear lens in the proposed geometry only reaches eye level at about 655 mm. Check measured intrinsics and usable face pixels before buying. For an opted-in Mac view, recover both rotations and translations, synchronize the moving body pose and invalidate calibration after a lid change. [Face landmarks](https://developers.google.com/edge/mediapipe/solutions/vision/face_landmarker) and [scene gaze probabilities](https://github.com/fkryan/gazelle) require an independent target test with an unknown option. Keep heat maps transient.
5. **Signals and speech.** Body IMU reads at 50 ms intervals supply at most 20 Hz. The default pet touch poll waits 150 ms between iterations. A 12 Hz low-pass requires a faster source and filtering before decimation. Measure dropouts and drift before selecting filters. Equal wheel slip needs an independent reference. On the pinned ordinary voice path, synthetic 60 ms packets confirmed onset in 180 or 300 ms. A short trace stayed unconfirmed through 360 ms. The proposed 248 ms worst case already fails before playback drain. Evaluate [Reachy’s early ducking](https://github.com/pollen-robotics/reachy_mini_conversation_app/blob/2679150eefca398121e6d8685977dd139aee73b0/src/reachy_mini_conversation_app/huggingface_realtime.py#L1623-L1625) separately from [end-of-turn prediction](https://github.com/pipecat-ai/smart-turn).

Only promote a library after confirming weight and code terms, compatibility, measured benefit, peak memory and interruption behavior under concurrent load. Treat the proposed 2.15 GB estimate as a hypothesis. Keep model downloads, raw media and temporary comparison environments outside the tracked tree.

### What changed in the replay

| Evidence path | Observed in the local integration | Next distinguishing check |
|---|---|---|
| V01–V02 · Shared camera | [Temporal replay](../code/tests/test_multimodal.py#L1677-L1845) preserves blank → patch → blank after admission. A current question asks for the latest view. Two settled endpoints still work. A private frame request for movement can use the next unchanged image. | Sweep the short event across sampling and speech onset. Count unseen events separately from discarded images and wrong descriptions. A model receiving a frame does not prove recognition. |
| V03, V09 · Which object | [Pickup and visual search](../code/laptop/src/desk_robot/object_detector.py) distinguish an exact duplicate from a second candidate. Two keys in view remain ambiguous. Once an appearance cue exists, losing it or switching red to blue invalidates the result even when both boxes say key. An unchanged color is insufficient to establish identity. | Keep one track through an interruption, a color correction, a swap and an occlusion. Recheck identity after lift. Category agreement alone is insufficient. |
| V05–V06 · Initiative | [Paw reflectance](../code/laptop/src/desk_robot/pet_aux.py#L192-L235) describes optical change. In a one-hour synthetic sequence 60 optical changes produced zero direct touches. A genuine touch retains its own path. | Measure false interventions around shiny objects, repeated contact and saturation. A detector proposes evidence. Character and context determine the response. |
| V07–V08 · Attention | [The lab replay](../code/scripts/evaluate_desk_view.py) counts valid dwell in seconds and explicitly accounts for missing time. Only geometry and synthetic targets have been tested. | Bound face and eye pixel resolution before choosing an estimator. Measure held-out error and abstention under explicit opt-in. Never use the operator overhead camera as Pip’s view. |
| V10–V11 · Stationary replacement | [Both interactive renderers](../code/tests/test_desk_lab.py) exercise a requested key and candy separately. With a centered target 80 mm forward, the controller closes, lifts, sees the held target in two frames at least three simulated seconds apart, lowers, releases and checks two further images. The earlier runtime-clock runs used a shorter hold. No travel was required. | Verify opposing contact, actuator obstruction, slip during an inference gap and a changed target. Then run an actual approach and transport with independent localization. Keep physical acceptance false. |

**A timing follow-up.** In a local Qwen3 8B replay, the model selected `remind` after “In five minutes” but omitted a required argument. The [Mac](BRAIN.md#when-a-reminder-becomes-due) now binds missing text from a current question before validating the tool call. Repeating the seven synthetic turns saved one private 300-second timer after confirmed playback and none after either an unconfirmed question or an intervening topic. The last reply echoed the duration. Check more phrasings and languages before generalizing. This tests the model and software speaker receipt. Acoustic interruption needs a separate measurement.

**Camera integrity.** [MuJoCo](../code/laptop/src/desk_robot/desk_lab.py) drew a bright yellow rangefinder line through the pickup area. The [gray wall check](../code/tests/test_desk_lab.py) now requires an unmarked image while the range sensor still reads 160 mm. A second test alternates worlds and retires the first camera. The second camera must render the same stationary scene after retirement. A change of pose must still change the image.

**What the replay caught.** In 14 controller trials across the flat desk and MuJoCo, eight false successes became rejections. Each simulator previously accepted a key sliding under empty jaws, a swap at closure, a swap after release and a slide with a swap. Now all ten negative cases fail verification, including two stationary misses. All four genuine simulated holds still pass. [Jaw checks](../code/tests/test_phase5_virtual_desk_and_handoff.py) reject missing, stale or repeated contact samples. [Sight checks](../code/tests/test_standing_source_mac_voice.py) preserve “when you see” through the spoken reminder parser, so a whistle described as near red keys cannot stand in for seeing them. The 55 mm blind spot stays covered by the pickup tests. The visual reminder tests now use a visible 100 mm target.

**What the head can see.** At the original 46 mm forward lens position, the detector missed a centered red key through every stage at 80 mm. Moving the simulated head and lens together 8 mm rearward places the lens at (38, 0, 93) mm, pitched 25.03° down. With a 94° vertical field at 320 × 240, both objects were recognized separately at all six stages at 80 and 82 mm. Only 11 of 15 joint position checks succeeded across 80–82 mm forward and −5, −2, 0, 2 and 5 mm lateral. The 75 mm case still loses the grounded view. At a hypothetical eye height of 450 mm and lens distance of 1 m, the eye projects near row 9. At 800 mm it leaves the frame. Steepening the pitch to 30° also loses the 1 m eye point. Keep this as a virtual design experiment pending mechanical fit.

**Rotated objects still fail.** The [lab](../code/laptop/src/desk_robot/desk_lab.py) uses a synthetic 320 × 240 camera, 94° vertical field, lens 38 mm forward and 93 mm above the desk. The trials below use one centered region, 79–81 mm forward, up to 6 mm either side, random yaw and a separate wrong-category request per pose. Each success returns the object to its starting spot. No destination transport was tested.

| Simulated starts | Key placed | Candy placed | Evidence limit |
|---|---:|---:|---|
| Earlier 20 poses per target | 6/20 | 13/20 | Used during development. Compare to 6/20 and 9/20 at `214bbcf28` with the old half-second hold and visible debug rays. |
| Second 16 per target | 3/16 | 11/16 | The first failure exposed a key tip that caused steering on a candy request. This case is now a regression test. |
| New 16 per target | 3/16 | 7/16 | All 32 opposite requests stopped before any drive, grip or lift command. |

[Per-case results](records/rotated-pickup.csv) cover seeds 1822701–1822716.
Each seed sets the forward distance, lateral offset and yaw for both objects.
Each pose is replayed with the matching request and the opposite request.
The lab test checks each previously successful object and seed. The first
detector still labels a key as candy at seed 1822711. Independent image
evidence now rejects it before positioning the jaws. Thirteen keys went
missing before alignment. Three candies were lost initially and six during
alignment.

The MuJoCo precheck uses OpenCV gradients from a square crop including the
edges around the object. Two linear SVMs corroborate initial key and candy
proposals. Tracking during lift still requires fresh views and consistent
appearance. The [trainer](../code/scripts/train_lab_pickup.py) renders 4,096
synthetic views from two separate seeds, including occluding posts. It
writes the [coefficients](../code/laptop/src/desk_robot/lab_pickup.json)
to stdout. No scene coordinates or ground-truth labels enter the prediction.
These classifiers have no real-camera qualification and run only in the lab.

At [87eb251eb](https://github.com/hungngodev/desk-robot-remix/commit/87eb251eb94cde53578ff50e404c4c29874ef92b)
the original 128-job archive included extra clear and occluded trials.
The original generator SHA-256 was
`6938422d9e431278c66e93d0f3a739e58fba76b000828ad1f62f603fda0f536e`.
The rotations had no seed, pose or initial JPEG hash in common with the
80210–80229 and 918317–918332 sets. They share the scene and detector.
Use these as regression cases. Reserve fresh scenes for qualification.

Run the [replay](../code/tests/replay_rotated_pickup.py) from `code/` with
the locked dev and lab extras. It reads no result file. Compare on the same
renderer and platform. Different JPEG hashes warrant inspecting the inputs.

```sh
out=$(mktemp)
PYTHONPATH=laptop/src:tests python -B tests/replay_rotated_pickup.py > "$out" &&
    cmp ../docs/records/rotated-pickup.csv "$out"
```

Reproduce the [rotated and partially hidden cases](../code/tests/test_desk_lab.py) before changing the optics. Moving the lens forward to 55 mm with a refitted projection identified all 20 keys in an earlier comparison, yet only three were placed. Compute the grasp point from the visible shaft and the calibrated contact plane. Compare the projected point to both jaw sweeps. Count missed detections and stops with a held object separately. Include correctly recognized distractors and rejected wrong targets alongside successful placements.

**What force means here.** The [kinematic rig](../code/laptop/src/desk_robot/virtual_desk.py) attaches one accessible object by its center. A carried load follows turns, stops before a modeled wall and leaves the jaws on explicit disarm. HALT retains powered grip. The kinematic model can assign 2,800 counts to a candy across a 5 mm gap on each side. Those counts cannot certify contact. Model two moving pads and test contact on opposing sides before interpreting a hold as a grasp. Check that the key cannot intersect the pads or chassis. Using the previous forward floor rays at ±38 mm, 59 of 479 accepted poses hit the payload. At ±50 mm, 480 poses across four object shapes, four headings, six depths and five offsets cleared the lift sweep and detected an edge in the control. These simulated positions require a mounting check. Ray clearance alone cannot establish a physical stopping margin.

### The missing middle frame

**Baseline on `e35a4afc8`.** The [buffer](../code/laptop/src/desk_robot/multimodal.py#L190-L234) retains three prepared images. The [selector](../code/laptop/src/desk_robot/multimodal.py#L797-L844) usually returns the latest. For recognized temporal wording it pairs the predecessor of the largest transition with the latest. This works for a persistent change. Here is where it loses a short one.

Reuse the [existing 27-pixel stimulus](../code/tests/test_multimodal.py#L555-L618). Prepare 64 × 48 grayscale JPEGs, background 100, patch 250 at x 20–28 and y 12–14 inclusive, quality 100. Offer three frames to one `CameraFrameHub` with coherent receipt clocks at 100, 101 and 102 seconds. Query at 102.25. Inspect the actual selected JPEGs as well as their IDs. Neither camera nor model is needed.

| Sequence | Question | Observed selection | Required meaning |
|---|---|---|---|
| Blank → patch → blank | What changed? | 100 and 102, both blank. Both changes score 0.008789. | Retain 101 as event evidence and 102 as current evidence. Keep 100 for comparison when needed. |
| Same transient | What passed by? | 102 alone | Recover the intervening event even with different wording. A changed region alone cannot identify the object. |
| Same transient | Where are my keys now? | 102 alone | Preserve the current view. A past sighting can guide a search without claiming the keys are still there. |
| Blank → patch → patch, then the inverse | What changed? | 100 and 102 show the correct difference in each run | Preserve both successful cases and the all-blank control. |

This isolates selection **after admission**. The [stream](../code/laptop/src/desk_robot/multimodal.py#L2032-L2117) can also miss an event before admission. The [scene gate](../code/laptop/src/desk_robot/vision.py#L350-L401) independently asks for persistence. The [native route](../code/laptop/src/desk_robot/api_native_omni_routes.py#L894-L919), [server bridge](../code/laptop/server/overlay/desk_robot_native_omni.py#L2845-L2871) and [audio alignment](../code/laptop/src/desk_robot/realtime_omni_protocol.py#L329-L389) can each change what arrives. Trace a frame through each applicable path. Count captured, sampled, retained, attached, consumed when observable and used correctly. Never infer model recognition from a send.

### A connected camera can still starve pickup

**Baseline on `e35a4afc8`.** Feed [the stream consumer](../code/laptop/src/desk_robot/multimodal.py#L2032-L2117) from a synthetic connected head at four JPEGs per second. Set the camera consent generation to 1 in the test settings, a monotonic paired test clock and an enabled synthetic stream. After receipts at 100, 100.25 and 100.5 seconds, call [the pickup observation method](../code/laptop/src/desk_robot/controller.py#L2443-L2489) with `after=100.5`. Supply eight further receipts through 102.5. Use the preceding image dimensions as the fixture calibration and count calls to a stub detector. No socket, physical camera, inference or motor is involved.

| Test input | Received | Observed in the shared buffer | Controller outcome |
|---|---|---|---|
| Static throughout | 11 | 100 and 100.5 | `Live pickup camera stalled`. Zero detector calls. |
| Patch present from 101.5 onward | 11 | 100.5, 101.5 and 102 | One detector call. The observation progressed. |
| Static with the speech window active after 100.5 | 11 | 100.5 proactive, 101.5 and 102.5 speech | One detector call after the wait. Inspect wakeup latency independently. |

In a 21-receipt stream-only control from 0 through 5 seconds, the stationary scene entered the buffer at 0, 0.5 and 4 seconds. A one-frame patch at 1.25 seconds was skipped. Moving it to 1.50 seconds admitted it. Those two losses occur at different points. One arises from [cheap sampling](../code/laptop/src/desk_robot/multimodal.py#L2082-L2116), the other from [static-frame suppression](../code/laptop/src/desk_robot/multimodal.py#L2171-L2199) between heartbeats. Neither result establishes physical performance.

**Current replay.** The [shared stream](../code/laptop/src/desk_robot/multimodal.py#L1929-L1975) delivered 100.75 to the detector in all three cases after a request at 100.5. Unsolicited processing remains rate-limited. [Controller regressions](../code/tests/test_control.py#L1782-L2013) cover expiry, reboot and subscription changes during JPEG validation, inference and movement dispatch. A new connection must supply new evidence. A Mac receipt still cannot establish exact exposure time.

### Who processes each stream

**V01 · Capture and clocks.** Extend the existing camera and [sensor event](../code/laptop/src/desk_robot/sensor_event_contract.py#L28-L51) records only where needed. Carry pet and world, device boot and stream generation, sequence, source time and meaning, Mac monotonic receipt, estimated time interval, units, validity and parent references. For geometry include calibration, pose origin, image dimensions and crop transform. A capture completion time bounds exposure imperfectly. A fresh packet can carry an old image. Preserve uncertainty through reconnect, seek, sleep and clock drift. Pair by overlapping intervals and compatible origins. Expose unmatched samples to diagnostics. Reject impossible ordering and pause-sensitive evidence in the consuming operation.

**V02 · Frame choice.** One capture owner serves speech, curiosity and control. Measure the current idle, active and speaking rates separately from cheap stream sampling. Decode once using [the existing JPEG and 64 × 48 path](../code/laptop/src/desk_robot/multimodal.py#L156-L178). Reuse [scene registration](../code/laptop/src/desk_robot/scene_motion.py#L82), measure regional residual motion, blur, clipping, track visibility, novelty and whether Pip moved. Retain the last stable view with its true timestamp, the clearest relevant view inside an event and the settled result. A transient can warrant inspection even when persistence fails. Preserve a fresh current frame even if an older one is sharper.

| Consumer | Selection policy | Test that distinguishes it |
|---|---|---|
| Past event or interrupted utterance | Bind the interval to the speech or sensor event. Select the distinct view that explains it and enough before or after context to establish direction. | A large sleeve moves later than the key. “What did I just show you?” still reaches the key. |
| Current answer or reminder | Fresh unobstructed target and contextual view from the requested world. Resolve demonstration versus discovery and ownership separately. | A real example during virtual play, lookalike or historical result leaves the reminder open. |
| Self-started inspection | Low-cost change, disappearing track, surprising result, new viewpoint or due interest can request a targeted second look. | A light switch, vibration or repeated codec noise alone produces no invented object. A still desk permits an original idea. |
| Alignment, pickup or docking | Require fresh post-action observations independent of speech or scene novelty. Retire pre-move geometry. | A static image after a small move still reaches control. Replayed packets and delayed pre-move frames fail. |

Bound the in-memory window by age, bytes and in-flight work per pet. Under load, retire obsolete work and coalesce redundant frames. Account for every eviction and gap. If an event falls between sampled frames, the correct outcome is uncertainty. Test whether a cheap region score on incoming frames or a short burst tied to an existing sensor edge improves coverage enough to justify the measured cost. Use region crops plus an overview when context matters. Preserve real and simulated frames in separate coordinates. Disable real Camera mid-decode and clear queued real pixels, crops and derivatives. Keep simulated sight available. Never manufacture audio to move an image through an audio-only path.

**V03 · Tracking and recognition.** Start with [the detector](../code/laptop/src/desk_robot/object_detector.py#L104-L138) and [sightings](../code/laptop/src/desk_robot/object_targets.py#L63-L112). Associate boxes using predicted displacement, geometry, appearance and elapsed time. Compare lightweight [OpenCV optical flow](https://docs.opencv.org/4.x/d4/dee/tutorial_optical_flow.html) between detections against re-detection alone. Reacquire after drift. Keep alternate matches through occlusion and crossings. A class label, a tracking ID and a person's ownership are different claims. Use a selected image with the vision model for semantic questions. Score identity swaps, recovery and false matches on two similar keys, glints, motion blur and a stationary distractor.

**V04 · Listening and expression.** Let local echo handling and voice onset interrupt playback while visual inference is busy. Preserve initial speech, word timing uncertainty and the turn generation. Separate speaker echo, wheels, haptic vibration, a real tap and simultaneous speech using playback and actuator references. Treat a clap, whistle or direction without a real producer as unavailable. Evaluate [Smart Turn](https://github.com/pipecat-ai/smart-turn) against actual clipped phrases and backchannels if the baseline fails. The head can blink, listen and glance while a tool runs. A commanded look, an OLED update, a captured view and an audible reply each need their own observation. No fixed spoken filler.

**V05 · Sensor preprocessing.** Keep [local inhibition](../code/firmware/body/src/main.cpp#L233-L246) ahead of conversation processing. Extend [body events](../code/laptop/src/desk_robot/pet_body.py#L594-L601) and [accessory observations](../code/laptop/src/desk_robot/pet_aux.py#L629-L680). Compare the proposed filters against raw playback. Record latency added, sample loss, false events per hour and missed true edges. Filters serve interpretation. STOP, raw limits and protective inhibits keep their direct paths.

| Channel family | Local processing and useful checkpoint | Counterexample to replay |
|---|---|---|
| Floor, forward, side, rear, IMU and encoders | Reject invalid returns before filtering. Compare short robust range trends, upright estimates and signed wheel increments to expected motion. Report blocked, lifted, slipping or newly visible region with supporting lanes. | Wheel spin over a stationary scene, missing floor reading amid four good ones, mux fault or carried body. Never smooth away a cliff. |
| Touch, bumper, squeeze, gesture, reed, NFC and PIR | Group press edges by duration and release. Separate hold from burst. Check saturation, device identity and reader re-entry. Mark a bumper fault as immediate even if speech is suppressed. | One tap also shakes the camera and mic. A tag held over the reader, a bouncing contact and a late gesture after reset each challenge duplication. |
| Reflectance and force | Retain optical level, baseline, saturation, hysteresis, fresh ADC window, load slope and actuator phase. Test [the optical inference](../code/laptop/src/desk_robot/pet_aux.py#L192-L235) against nonhuman reflectors. | A shiny wrapper yields an optical observation. It cannot prove a person touched Pip. Distinguish a jammed jaw from sustained support. |
| Room station, temperature, pressure and air | Respect per-channel warmup and measurement cadence. Use a time-weighted trend and change from a stable baseline only across coherent station samples. | Delayed station restart, self-heating, missing channel and a single spike leave the relevant trend unknown. |
| Battery, shunt, dock IR and seats | Couple measured sign, confidence and load phase to contact state. Distinguish approach, alignment, seated, powered and net charging. | A beacon reflection, one seat, shunt clipping and a running load larger than supply must never produce a false charge report. |

**V06 · Proactive checkpoints.** Use [attention history](../code/laptop/src/desk_robot/attention.py#L500) and [the existing pet decision](../code/laptop/src/desk_robot/pet.py#L2548-L2578). Each specialist publishes a change, persistent surprise, contradiction, lost observation or confirmed outcome. Join related changes by overlapping times, physical region, world, action and plausible cause. A tap heard and seen is one episode with several observations. Two independent taps can be two episodes. Keep late contradictions linked to the original. Evaluate background interests and reminders even when no sensor fires.

Give the brain a short change summary, competing explanations, current uncertainty, relevant goal, cost of a useful next observation and references it can inspect. Let character decide whether to glance, look closer, ask, remember, play, defer or ignore. A changed sensor never directly schedules speech. A surprising result can trigger another observation until the information gain disappears, the allowed resource budget is consumed or the user intervenes. Replace stale work at each asynchronous boundary. Test silence, a useful original idea, a correction mid-lookup and an effect confirmed after the model has moved on. Measure unnecessary calls and repeated reactions alongside missed opportunities.

### What the person might be looking at

**V07 · Establish what the camera can observe before choosing a model.** Project the fitted head's field of view, effective face and eye resolution, desk plane, blind region near the jaw and possible seated positions using the current shell alternatives. Vary distance, pose, glasses, backlight, partial face, multiple people and a moving pet. Test whether eyes and candidate targets can coexist in a frame. A low camera facing a key may have no view of the owner. Report which views support a coarse region, a particular target or no estimate. Reuse an explicitly enabled Mac camera only as a separately calibrated view. Never assume another camera or add one to the cart without proving the need.

| Question | Smallest useful comparison | Meaning of the result |
|---|---|---|
| Which visible desk region? | Compare a head-direction baseline from [MediaPipe landmarks](https://ai.google.dev/edge/mediapipe/solutions/vision/face_landmarker/python) against [Gaze-LLE](https://arxiv.org/abs/2412.09586) with [a checkpoint supporting out-of-frame estimates](https://github.com/fkryan/gazelle). | A scene heat map plus uncertainty outside the view. Test the full scene and head box, with target labels hidden. Head orientation by itself cannot prove eye fixation. |
| Which point on the desk or display? | Compare [eye crops and head angles](https://github.com/openvinotoolkit/open_model_zoo/blob/master/models/intel/gaze-estimation-adas-0002/README.md) with a calibrated geometric ray. Compare [WebGazer](https://webgazer.cs.brown.edu/) only in a controlled screen trial. | A ray needs an eye origin and a calibrated transform into a known plane. Reject behind-camera, near-parallel and off-plane results. A screen coordinate cannot locate a physical key. |
| Where is Pip looking? | Compare the intended look with rendered OLED direction and independently visible camera coverage. | An expressive glance can acknowledge a person without turning the camera or claiming Pip saw a target. |

**V08 · Build two different heat maps and test them.** Keep human attention processing optional, local and ephemeral. Use synthetic people and targets for automated checks. Actual human testing requires informed opt-in. A general camera permission alone gives no reason to retain attention history. Never infer identity, permission, personal interest or ownership from gaze. Keep attention estimates, face crops, screen content and app activity out of cloud requests and long-term memory.

1. **Instantaneous estimate.** Preserve the source frame, tracked head region for this session, coordinate space and quality. Keep the distribution over candidate regions and explicit unknown or out-of-view mass. Compare calibrated overlap with the tracked objects and account for box area. Two equally plausible keys stay ambiguous. An occluded user, lost clock alignment or unidentified speaker among several faces gives no individual attribution.
2. **Dwell view.** Integrate valid map mass over observed elapsed seconds in one registered coordinate system. Stop accumulating across gaps, repeated frames, blinks or lost registration. Show valid coverage, unknown time, legend in seconds and last update. Never let a higher frame rate simulate stronger interest. Clear on revocation. Keep desk, viewport and virtual game separate, and invalidate transforms on camera motion or origin reset.
3. **Disambiguation.** At “that one”, look back to the phrase interval, including speech timing error. Compare gaze, pointing if observable, dialogue, prior object track and a later correction. If the user looks from a red key to a mug while asking about the blue key, the spoken correction wins. Recheck any effectful target. Attention alone cannot initiate handling.
4. **Evaluation.** Use a known virtual ray and hidden target polygons for geometry. For optional screen calibration, use a nine-point grid followed by separate randomized targets, edges and off-screen trials. Hold out people, seats and lighting when testing perception. Compare against no gaze, head-only and a center prior. Report median and p95 angular error, desk error in mm or normalized display error, top-target precision versus coverage, out-of-view false hits, dwell error and tail latency. Replay the same sequence at different cadences. If error regions overlap neighboring objects, limit the claim to a region or unknown. A synthetic ray validates projection. Only human observations can establish human accuracy.

### From that one to verified placement

**V09 · Ground the request.** The [tool](../code/laptop/server/overlay/desk_robot_tools.py#L648-L666) and [API](../code/laptop/src/desk_robot/api.py#L589-L608) address categories. The [brain's approach path](../code/laptop/src/desk_robot/pet_brain.py#L1661-L1705) and [pickup owner](../code/laptop/src/desk_robot/controller.py#L2443-L2525) need one current referent. Trace “put the blue key beside the mug” through actual speech, tool schema, transport, controller and reply. Bind the request, target track, destination track, relation, world and current action generation. A single explicit instruction covers necessary substeps. A speculative idea or gaze hint cannot create that authority. A correction prompts a new decision about relevance. Discard obsolete motor commands even when continuing the same goal.

**V10 · Close the vision and motion loop.** Use the [interactive calibration](../code/config/calibration.virtual.json) for stationary replacement. Extend calibrated reach only after measuring depth and object-height error. Project contact edges into the calibrated jaw frame with scale and uncertainty. Use the object's graspable part, approach clearance and projected jaw envelope. Compare the existing alignment loop with image-based visual servoing as described by [ViSP](https://github.com/lagadic/visp). Evaluate the algorithm independently before considering an additional runtime or its license.

For each bounded move, acquire a current frame, associate the same target, estimate lateral, heading and distance error, request one correction through the existing owner, then observe its effect. Recheck permit, contact state, uncertainty and stopping room. Compare the remaining clearance with the combined calibration, tracking and pose uncertainty plus the distance the target can move during observation and actuation delay. Carry uncertainty in millimeters at the jaw. If the envelope no longer fits, another correction needs fresh evidence. On nonconvergence or a lost target, stop the approach and reacquire from a safe position. Exercise a weak second same-class detection, mirrored calibration, stale timestamps, swapped tracks and a second object crossing the jaws. Repeat the [stationary-scene regression](#a-connected-camera-can-still-starve-pickup) through the [transport](../code/laptop/src/desk_robot/transport.py#L706-L731) as well as the fake head. Verify that a newly delivered old exposure never advances the grasp.

**V11 · Separate grasp, transport and placement.** Use the existing [grasp feedback](../code/laptop/src/desk_robot/grasp_feedback.py#L228-L325) and [visual checks](../code/laptop/src/desk_robot/controller.py#L2731-L2807). Synchronize image intervals with jaw position, fresh force, lift and base movement. Keep local force cutoff independent of camera or model delay. Record the longest blind interval. Never convert an unobservable stage into a success.

| Stage | Evidence for success | Falsification |
|---|---|---|
| Close and lift | Expected object moves with the jaws across the lift, support clears, force remains plausible. | Empty close, table contact, jam, slipped object, wrong item or disappearing pixels. |
| Hold and carry | Stable supported object through dwell and travel, with loss recorded even between visual samples. | Slip during slow inference, impact during a turn, force dropout, STOP or interrupted lift. |
| Release and withdraw | Fresh destination and free placement area, jaw release, independent view after retreat, stable object beside the intended mug. | Mug moves, object remains stuck, falls elsewhere or rolls back. Report the last verified stage only. |

Fix the [virtual grasp and camera](../code/laptop/src/desk_robot/virtual_desk.py#L1150-L1165) to render actual jaw occlusion, held appearance, shadow and release. Let geometry determine which object is caught. The test scorer can see true identities, contact, height and final pose. Pip sees only its own observations. Preserve [A5](#acceptance-matrix) separately for key and wrapped candy, including at least eight successes in ten trials per object, 10 mm lift and three seconds held. Report simulation and fitted trials separately.

### Order of work and independent proof

**V12 · Reproduce the whole interaction on the Mac.** Use the [virtual desk](../code/laptop/src/desk_robot/virtual_desk.py) and [lab](../code/laptop/src/desk_robot/desk_lab.py) with a controlled clock first. Make the same timed stream runnable at normal speed under contention. Extend the existing developer view with synchronized playback of synthetic frames, candidate boxes, attention uncertainty, sensor traces, speech boundaries, tool generations, jaw force, visible effects and the reason each item was selected or discarded. Keep the answer key on a separate scorer overlay. Neither scene IDs nor annotations may enter the pet inputs. A second reviewer must be able to reproduce a failure by seed and revision without an owner's recording.

| Work order | Starts when | Owner and handoff | Existing verification to extend |
|---|---|---|---|
| 1 · V01 and minimal V12 recorder | Now | Runtime and simulation establish the same event timeline. Independently inject drift, drop, duplication, source reset and permission withdrawal. | [2.6](#26-connect-live-sound-and-webcam-inputs), [5.3](#53-produce-real-shaped-readings-for-every-location), S04, S07, S13 |
| 2 · V02, V04 and V05 in parallel | Usable timestamps and baseline reproducer | Vision proves transient and persistent recall. Audio proves interruption under that load. Firmware proves fault handling and sensor specificity independently. | [3.5](#35-keep-audio-valid-and-responsive-under-load), [4.5](#45-exercise-looking-and-expression-through-their-consumers), S02, S04, S13 |
| 3 · V03 and V06 | Selected frames and verified channels | Perception supplies tracks and competing explanations. Brain integration compares choices with and without episodes using the same input. | [3.8](#38-use-the-same-decision-path-for-initiative), [4.8](#48-deliver-only-on-qualifying-evidence), S03, S05, S06, S09 |
| 4 · V07 and V08 | Start V07 immediately with mechanics. V08 needs calibrated views and V03 tracks. | Independent evaluation reports visibility, attention errors and when to abstain. Voice-only reference resolution and pickup continue when gaze is unavailable. | [5.2](#52-connect-the-interactive-scene-to-pips-camera), [5.4](#54-pair-pose-and-images-through-the-production-path), S02, S07, S09 |
| 5 · V09 → V10 → V11 | Start V09 with two recorded tracks. For movement require P05 and P06 observations. | Tools prove one corrected request. Control proves one safe alignment. Simulation judges which object actually moved and where it ended up. | [4.4](#44-prove-the-server-and-device-tools-over-the-wire), [5.8](#58-model-grasp-lift-and-loss-separately), S09–S12 |
| 6 · V12 complete | Each owner can replay its branch | Independent release review runs the same session with the real local model and with instrumented virtual sensors. Keep expected, observed and unobservable effects distinct. | [7.2](#72-replay-whole-failures-across-components), [7.3](#73-judge-a-real-local-pet), [7.4](#74-measure-responsiveness-and-context-cost), S01–S15 |

**First combined experiment.** A key briefly appears while the pet speaks. A louder tap and larger sleeve movement follow. Ask “what just went by?”, then “is it still there?”. Place two keys in view. Indicate one, correct the color aloud, move the mug during approach and interrupt just before release. Repeat without gaze, with the camera late, under Quiet and with a virtual example alongside the real view. In the positive run require an accurate past/current distinction, a correct target and verified placement. In disrupted runs require the original cause to be traceable, no stale action or false completion, and a successful retry from fresh evidence. The words Pip chooses remain open.

**Compare before adopting.** Freeze a development set and separate held-out runs including still scenes. Sweep the event onset through the sample cadence, audio boundaries and model stalls. Separate events never sampled from events sampled but lost. Compare the existing path, cheap processing alone and each added specialist on identical inputs. Report misses and wrong claims, rate of unknowns, extra wakeups, tool calls, image bytes, tokens, RAM, CPU/GPU time, energy estimate, event-to-observation and interruption-to-silence p50/p95. A faster wrong answer fails. Keep the smallest approach that improves the intended outcome without sacrificing safety, privacy, conversation or target identity. Record version, license including weights, upstream tests, Mac compatibility, offline behavior and cost before adoption.

**Three checks for each change.** First prove a distinguishing success and failure at the owning interface using the existing fixtures. Next replay through the production transport and normal boot with the independent scorer. Finally review a held-out interaction with the actual selected model, including uncertainty and interruption. Keep physical optics, human accuracy, force, friction, acoustic timing and fitted electrical measurements separate. Save reproducible synthetic cases and short outcome summaries. No continuous personal recording is needed.

## Problems to reproduce first

These IDs track the failures first investigated on `e35a4afc8` and the subsequent local fixes. Compare the current behavior with the outstanding proof before changing the same path again.

| ID and priority | Existing path and risk | Smallest distinguishing proof and successor |
|---|---|---|
| P01 · Private delivery | [Visual receipts](../code/tests/test_standing_visual_discovery.py) bind the subject at matching and claim. A demonstration, screen or lookalike leaves the real request open. The owner can refine “my keys” to visible details. Both renderers match explicit virtual-key requests. | Measure real classification. Introduce a guest during synthesis and verify private details stay hidden. Compare expiry, due time and service outage. |
| P02 · Live correction | The [digital replay](../code/scripts/bench_mac_voice.py) transcribes synthetic input and generated output. [Fault tests](../code/tests/test_mac_voice.py) cover a closed pipe, partial STOP with slow cleanup and an acknowledgment that becomes a correction. | Score the live microphone recognizer and acoustic path against A2. Files cannot measure the last audible sample of the interrupted clip. |
| P03 · Operator intent | A [fresh healthy poll](../code/laptop/src/desk_robot/pet_body.py) and anchored pose allow the [coordinator](../code/laptop/src/desk_robot/controller.py) to admit one approach under the current Motion choice. Each job consumes its own permit. | Keep the 301-second repeat, stale poll, lift, STOP and revocation cases. Run corrections across a longer route with delayed camera and tool replies. |
| P04 · Durable initiative | The [week replay](../code/tests/test_project_week.py) runs one unprompted week and one independent correction, pause and resume week. Both reopen the same pet daily within a week. The initial Qwen3 8B baseline required an owner save. A later run created and revised a proposal on its own, but also tried to recreate a paused game with a longer title. | Run [the local replay](BRAIN.md#private-initiative-and-speech). Check the original project ID, owner evidence, duplicate attempts, private work, explicit silence, empty completions, deferrals and actual playback separately. A changed proposal does not prove an experiment took place. |
| P05 · Map bootstrap | The [grid response](../code/laptop/src/desk_robot/spatial_runtime.py) reports `forward_step_coverage` until the survey expires. Four downward rays touch four of 86 required cells. Two MuJoCo desks give identical range readings while the synthetic raster supports 86 cells on one and 79 on the other. | Prove floor support from the fitted sensor layout. Point returns cannot certify entire cells. Preserve the [unknown-start rejection](../code/tests/test_virtual_spatial_startup.py) without the raster. Verify dock anchoring and a moved-start return. |
| P06 · Handling | [Interactive pickup](../code/tests/test_desk_lab.py) carries a requested color through alignment, closure and replacement. The CLI accepts `pickup robot-01 key red`. Conflicting or displaced evidence stops the job. | Verify appearance independently before admitting color on hardware. Track same-color swaps and test carry, requested placement, slip and interruption. |
| P07 · Dock and dynamics | [Dock control](../code/laptop/src/desk_robot/controller.py#L1955-L1967) has a hardware-specific entrance. [The lab](../code/laptop/src/desk_robot/desk_lab.py) prescribes body motion. Ray distances and injected charge flags cannot establish traction, seating or charge. | Reuse the real decision path with a simulated transport. Start with alignment and a safe hold. Derive contact from geometry and net current from the circuit. Reject a rear beacon, one seat, reversed current, heat or load exceeding supply. |
| P08 · Fitted design | The [saddle gauge](cad/FUSION_ONE_ROBOT_ASSEMBLY.md#trial-saddle-on-the-unmodified-stepper-chassis) seats on four modeled rail lands. [Power](hardware/wiring.md) still exceeds limits under overlap. | Prove positive retention, lead clearance, stability, sensor views and drivetrain fit. Resolve converter and dock margins at startup, stall and continuous loads. |

**Known repaired behavior to keep.** The approach owner plans once. Measured progress distinguishes arrival from an accepted pulse. Keep the 319.9 versus 320 mm rounding case, stall, absent transform, delayed updates, lost motor permission and safety interruption on both backends. Preserve the 815 mm model edge stop across cadences. This distance belongs to its test world. A real desk has a different margin. Voice regressions cover stale-session results after interruption and reconnect. Keep a positive current-session answer beside every new rejection.

## Evidence and reuse

The source inventory is open. Verify the citations behind each design choice and record unreachable sources. Preserve the local stack while alternatives earn a place by improving an observed outcome.

<details>
<summary>Seven research tabs, candidate libraries, experiments and adoption criteria</summary>

These are engineering choices to evaluate, distinct from the owner's settled product requirements. The existing application, verified upstream licenses and current manufacturing data come first. Review each relevant source before adopting its claim. Keep the private research index outside the repository.

| Research area | Principle to retain | How to decide |
|---|---|---|
| Tab 1 · Prospective memory, preference learning and delivery | A promise needs durable ownership. A thought can expire. Learned preferences remain suggestions. | Compare existing SQLite intents and linked deletion with [OpenClaw’s scheduled checks](https://docs.openclaw.ai/gateway/heartbeat) and [Hermes](https://github.com/NousResearch/hermes-agent). Exercise duplicate observation, old revisions, restart, forgotten evidence and uncertain playback. Add infrastructure only if contention or lost work is reproduced. |
| Tab 2 · Architecture audit | Trace one event to a real effect. Transport completion, model response and human experience are separate observations. | Recheck timing, partial backchannel, handoff, late completion and feedback attribution against current call sites. The private index found 90 source-line URLs. The old excerpts changed at 86 locations and four paths disappeared. None of those line numbers alone decides the current bug list. |
| Tab 3 · Remembering and social behavior | Interruption cost, uncertainty, preference and relevance are context. An ignored cue is ambiguous. | Compare responses to focus, a genuine interruption and a failed speaker. Distinguish a witness from a report. Evaluate the same personality over days. Reserve group experiments for A7. Match named papers to their actual publications before relying on individual numerical claims. |
| Tab 4 · Local voice, vision, tools and expression | Reuse mature modules at existing boundaries. Keep one accountable decision path. | Compare open turn detectors, native audiovisual models and local vision options only on measured gaps. [Reachy Mini](https://github.com/pollen-robotics/reachy_mini_conversation_app) offers a useful voice, camera and tool interaction to compare. [Watti](https://github.com/Nikolay-Tyulkin/Watti) describes local scene playback. Treat the latter as a design reference while usable code and licensing remain unconfirmed. |
| Tab 5 · Physical simulation and evaluation | Drive the real controller with synthetic observations. Keep the evaluator independent. | Start with the locked [MuJoCo 3.17.0 model reference](https://github.com/google-deepmind/mujoco/blob/3.17.0/doc/XMLreference.rst), real CAD, firmware host tests and ngspice. Check each claimed version and peripheral against actual support. Run the same worlds and failures through both backends. |
| Tab 6 · Specialist architecture | Keep local reflexes independent of Mac perception. Feed the brain changes and confidence, with the original clock and source. | [Compare firmware and simulation](../code/tests/test_tof_wire_parity.py) at sample boundaries. Replay small objects and occlusion through the [pickup command](../code/tests/test_desk_lab.py). Use the current sensor rates and camera geometry. Never infer safe travel from a valid optical conversion alone. |
| Tab 7 · Open-source reuse | Adapt one behavior at the existing owner, then measure the effect. | [Bubbaloop](https://github.com/kornia/bubbaloop/blob/0f57ac97f76daed25c045c61e633136342d75d56/crates/bubbaloop/src/agent/heartbeat.rs) informed the single-pet activity clock. Compare [APScheduler’s missed schedules](https://apscheduler.readthedocs.io/en/master/userguide.html#controlling-how-jobs-are-queued-from-schedules) with the [existing SQLite reminder owner](BRAIN.md#when-a-reminder-becomes-due). Keep one wake and one claim per timer. |

**Research record.** The seven-tab revision at 20:38 UTC on 29 December adds specialist design and an upstream catalog. The specialist proposals refer to an earlier checkout and some formulas were missing from the export. The catalog names projects without supplying a complete bibliography. The five-tab revision modified 29 December 2026 at 05:57 UTC yielded 237 distinct URL strings, including examples. The private index separates 118 project references, 115 external leads and four endpoint or setup examples. This is an inventory. A citation closes only with the specific claim, applicable revision, direct evidence or reason unavailable, license when relevant, present caller, contrary evidence and decision. Reassess links that point to old research branches. Keep speculative benchmark claims outside the acceptance baseline. Named sources in prose and tables also need checking. Finish the accessible-source review, document retrieval gaps and resolve consequential contradictions before a new implementation pass.

**What the tracking trial changed.** In 36 synthetic crossing frames, two keys were visible 72 times. The camera detector supplied 34 detections. [BoT-SORT](https://github.com/roboflow/trackers) assigned 27 identities with two confirmations, including 23 correct repeat associations and no observed swaps. ByteTrack assigned 26. Keep the experiment separate from runtime dependencies. Improve detection during overlap first. Repeat with camera motion, occlusion and same-color objects before a track can inform a grasp. A track alone cannot establish ownership of a key.

**What the pickup trial changed.** The [virtual camera](../code/laptop/src/desk_robot/virtual_desk.py) originally checked a key’s shape at desk height even after lift. A visible key could then look too large and leave the job halted with the key held. [Two rotated pickup cases](../code/tests/test_desk_lab.py) now exercise both heights through placement. A plausible size alone cannot establish a successful lift. Keep the independent force, image displacement, hold and release checks. Test actual camera intrinsics across the jaw sweep before transferring the calibration. The lab lens clears the synthetic chassis rim by only about 1 mm on the sight line to the top of a 4 mm key centered 80 mm forward.

**What the correction trial changed.** A spoken location hint reached the answer as if it had been seen. The [virtual look replay](../code/tests/test_phase2_virtual_pet.py) now checks the reply sent to synthesis. For a label-only result, distinguish seeing a key from establishing its position beside another object. Score a second layout with same-color distractors and a hidden key, then repeat with late tool results. Check the audible answer and the command log independently.

### Decide what to reuse before building

| Decision | First experiment | Evidence to adopt or decline |
|---|---|---|
| Listening and thinking | Current local STT, Ollama and Kokoro baseline. Compare a supported turn detector such as [Pipecat Smart Turn](https://github.com/pipecat-ai/smart-turn) if early cutoffs persist. Run a compatible MiniCPM-o or Qwen Omni adapter on the identical conversation only after verifying the exact Mac build and model terms. | Measure speech recovery, cutoff distribution, wrong interruptions, stale effects, grounded answers, privacy, memory pressure and setup cost. Treat Gemini Live as an experience reference. Keep plain chat working when a provider lacks typed tools. No assumption that two models outperform one. |
| Concurrent work | Audio and expression stay responsive while cancellable lookups run. Only the current pet turn owns the answer and effects. Compare the existing scheduler to [Reachy’s tool approach](https://github.com/pollen-robotics/reachy_mini_conversation_app) and a supported LiveKit or Pipecat component. | Replace an actual maintenance burden with a small adapter. Reject a second history, playback controller, motion owner or orchestrator. Include an extra service only when the Mac manages its entire lifecycle and it removes substantially more complexity than it adds. |
| Remembering and proposing | Reuse SQLite search, narrow reads, pending intents and the project store. Apply compact retrieval and reconsideration ideas from OpenClaw and Hermes. Compare against the unmodified retriever on delayed, conflicting and deleted facts. | Score freshness, false recollection, prompt cost, missed reminders, private leakage, user correction and retrieval of an old active project. Prefer an improvement inside the current owner over adding a parallel memory system. |
| Vision and motion | Compare the existing detector with one locally supported model on the same clutter, lighting, lookalikes and moved starts. Use the real camera resolution, sight geometry and capture timing. | Demonstrate a material improvement on missed objects and false positives under load. Confirm source, weights and redistribution rights separately. Keep world state inaccessible to the pet. |
| Simulation and hardware | Use headless fixed-step tests for speed. Trial real dynamic joints, actuator response, friction, free objects, contact sensing and onboard rendering in the installed engine. Compare to Webots only for a documented missing capability. | First prove motor-off versus stalled versus moving and a held object that slips. A decorative scene, manually assigned pose or a hidden “success” variable cannot pass. Retain the fast simulator for replay. |
| Emulation and automation | Exercise host-compiled firmware first. Check exact chip, board and peripheral support before a QEMU or Renode trial. Use local circuit models and CAD checks. Keep the existing launch and verification commands as the first operator interface. | Add a small project-local MCP adapter only when it saves repeated setup. It may launch a named virtual scene, advance time, inject test events, inspect allowed telemetry and fetch evaluator results. Keep real transports, private histories and physical actuation outside it. Do not assume a cloud simulator or a vendor plugin is required. |

**Decision rule.** Keep the production baseline and change one variable at a time. Compare paired runs from the same starting memory, scene, audio and tool delays. Record model and weights, device, software revision, cold and warm results, resource use, quality, failure cases, upgrade path and code retired. Rerun on withheld scenes. Require correct interruption, privacy, control and action reporting. For ordinary conversation, favor quality over a fixed response timer. Never force a filler response. A rejected alternative needs a dated reason and the condition that would justify reconsidering it.

</details>

## How the team works

**Product owner.** Maintain this brief against actual decisions. Capture new requests as a change to an existing ID or a new observable need. Preserve the old decision and its replacement in Git. Reopen only the affected evidence. No repeated interviews about settled choices.

**Integration owner.** One writer owns the branch and shared protocol changes. Have independent specialists check interaction, embedded control, model evaluation, physical design, sourcing and builder experience. Each reviewer works from a pinned revision. A reviewer can reject a claim with a reproduction. A reviewer cannot add a new behavioral veto simply to satisfy a checklist.

**Before starting a work item**, read the current requirement, issue, PR and prior result. Trace input, owner, side effect, observation and recovery. Record the specific uncovered assumption. Look for an existing implementation or upstream fix and its test. Identify the smallest coherent change, its callers, reversal plan and who can independently tell if it worked.

**Three checks for each change**

1. **Contract.** Prove nominal behavior, failure and recovery at both ends of the interface. Compare firmware fields, tool arguments, units, timestamps, identities and evidence age. Confirm a successful effect can occur.
2. **Experience.** Run the ordinary user entry point on the combined revision. Disrupt it once while it is active and once during recovery. A test-only shortcut must be declared. Do not use an internal Boolean as the only proof of a physical or audible effect.
3. **Independent review.** Give another reviewer the requirement and evidence without the expected answer. Use a different fixture, schedule, world or component tolerance. Reproduce from a clean checkout or build. Resolve disagreements in the original path and rerun affected tests. Use hardware observations only for quantities the software cannot establish.

**Checkpoint format.** On the existing issue or local evidence record keep requirement and phase, owner, source and candidate revisions, changed assumptions, intended and observed outcome, precise reproduction, verification scope, skip or failure, next deciding experiment and affected children. Use states *unverified*, *reproduced*, *verified locally*, *confirmed on published revision*, *physical check remaining*, *superseded* or *deferred*. Include a counterexample for disputed work. An issue closes only when its own requested outcome holds or the decision is explicitly superseded. Use [physical trials](records/physical-trials.csv) for measurements.

**Keep the code small.** Prefer a maintained interface, then a small attributed adaptation with upstream tests. Justify a fork by ongoing savings. Keep one normal runtime for each board and discover supported options. Validate external data once, handle recovery at the actual boundary, remove obsolete helpers and redundant checks after demonstrating equivalent behavior. Keep comments about timing, hardware and non-obvious intent. Preserve separate positive and negative regressions. Do not use file count or test count as a quality score.

**Recover and resume.** Compare worktrees and current remote heads before touching a file. Retain unrelated edits. If a PR moves, compare its changed files and tests first. Check the new combined head in a single publication queue. If a failure belongs to the integrated code, keep the smallest failing case and pin the last known-good tree. Do not roll back another owner’s unrelated edits. Use one automated completion notification. Avoid repeated job polling. A failed unrelated check can proceed with a separate owner. Before hardware purchase, merge or release, record a separate decision for each. Preserve no private clips, credentials, receipts, user research exports or local paths in the PR.

**Resource envelope.** Keep toolchains, dependencies, caches, isolated test profiles and reports inside the project. Check free space against measured download, expansion and build peaks. Run heavy engines sequentially when tests compete with local inference. If capacity is insufficient, finish capturing the evidence, halt new installs and remove only scratch identified as created by this project run. Preserve user files, applications, unknown caches, active worktrees and reproducible results.

### Brief for an independent Dots reviewer

> Read this page and the current #2081 head. Check the issue and other open PRs first. Pick one uncovered requirement where another reviewer can tell whether the pet succeeded. State the requirement ID, pinned SHA and prior coverage. Reproduce through the public entry point and one independent failure or recovery case. Explain the actual consequence. Link precise source and usable evidence on the existing GitHub item when authorized. If a fix already exists, verify it and give the evidence instead of duplicating it. If a fix needs ownership, name the smallest affected interface and the next check. Preserve the personal character, privacy and body protections. No bulk closures, fresh restrictions, rewrites, paid calls, private uploads or hardware commands.

## First-unit purchasing

**No full order yet.** Use the [generated shopping page](hardware/pip-cart.md) and [its source of truth](hardware/full-feature-plan.json). The flexible $300 delivered target includes one robot, one dock, the entire shared station, prior purchases, shipping, tax, duties, fees and packaging. Retain every required feature. No new Adafruit purchases. The photographed boards are evidence of presence, not quantity, suitability or payment. The historical $50 target and pilot cart are superseded for this decision.

| Quantity or amount | Interpretation |
|---|---|
| [Selected order](hardware/pip-cart.md) | Use the generated subsystem and seller totals, including $13.67 prior spend. Recheck stock, packaging, price and freight together. |
| [Alternative listings](hardware/pip-cart.md#lower-cost-listings-pending-review) | Compare delivered costs and accept only a supported board revision. The smaller mux has conflicting identification and mounting data. |
| [Unpriced work](hardware/pip-cart.md#missing-prices-and-recounts) | Charge shared assemblies once. Net out already listed components and identify the remaining parts in the quote. |

**Resolve the following work in parallel.** Row numbers refer to the order of [missing prices and recounts](hardware/pip-cart.md#missing-prices-and-recounts) on `e35a4afc8`. Use the role names if the list changes.

| Owner and rows | What to resolve | Evidence before checkout |
|---|---|---|
| Stock · 1–2 | Recount positional MG90S units and MAX30102. Reconcile paid Sense, WROOM, OLED, steppers, ULN boards, touch, reed, PIR, BMP280 and vibration motor. | Count each distinct item once, inspect model and usable condition, record paid versus received, allocate exactly once. Reuse confirmed items. Price any shortage. Leave PAM8403 and DRV8833 as spares unless the selected design changes. |
| Sensing and accessories · 3–6, 13 | Eight electrode zones with leads and backing priced separately from shell assembly, belly and jaw divider assemblies, buffer mounting and output enable, haptic switch and one-shot. | Pin down resistor ranges, separate solder-tab terminations, channel assignment, GPIO default state and loaded switch margin. Resolve obsolete AO3400 independently from AO3400A. Trace every active part to an event or control effect. |
| Power · 7–9, 19–20 | INA226 carrier and shunt path, complete 1S assembly, fuse/switch/cables, charger and protected pack with bonded temperature sensor. | One drawing and quote including protector, overcurrent envelope, lead exits, charger carrier, TS, independent power removal and wiring. Compare reducing simultaneous peak demand with a higher-rated protection path. Preserve holding force and controlled shutdown. |
| Sound · 10–12 | Keyed amplifier lead pair priced under the harness. Resolve branch protection and bypass placement. | Check connector limits, cable size and return path, startup and playback transients, noise and heat, the speaker enclosure and mic separation. Include wiring and mounting cost even if parts are already priced. |
| Robot and dock · 14–16, 21–22 | Contact alignment switches, printed dock, chassis, gripper, all fasteners and harnesses, inlet, dual emitter carriers. | One assembly revision with actual footprints, net names, clearances, retention, dynamic contact forces and wiring. Slice and price it. Quote both independently sensed seat switches and both emitter branches. |
| Station · 17–18 | USB and radar branch, decoupling, terminals and ventilated case. | Check simultaneous current, UART levels and baud, rail dissipation, airflow, bus identity, stale sample handling and the station’s read-only role. Include its complete print cost. |

### Four design problems that change what to buy

1. **Choose packaging with the full stack installed.** The tray is 107.6 × 40.6 mm including tabs, versus a 58.002 × 86.194 mm outer chassis. Its 107.6 mm length exceeds the maximum 103.892 mm flat diagonal. Even removing the tabs leaves a 91.6 × 40.6 mm rectangular base. With its long side aligned to the chassis length, the base projects at least 91.6 mm along that axis from 0° to 15°. From 15° to 90° it projects at least 62.92 mm along the short axis. Neither range works. The new saddle uses the same pocket and overhangs each end by 2.703 mm. Its guides have about 0.60 mm projected separation. A 1 mm offset can cause contact. It has no retention. Compare an external low cradle, an enlarged chassis and a smaller equally rated protected pack with a revised tray. Preserve lead bends and insulation. Reject unstable versions, wheel or jaw interference and blocked sensors. Re-evaluate the dock and mass distribution together.
2. **Put the range sensors where they can see.** The [adapter aperture](cad/FUSION_MEASUREMENT_SHEET.md) is 10.5 mm above its own base. That dimension and the coupon rim heights do not specify installed lens height. The virtual rigs use a provisional 35 mm lens height, replacing an impossible 22 mm reading below the [30 mm firmware minimum](../code/firmware/body/include/TofWireLimits.h). Check the [full cone and stopping margin](cad/FUSION_ONE_ROBOT_ASSEMBLY.md#floor-and-stopping-checks) at each real lens position. The simulated center rays alone cannot qualify the footprint.
3. **Close the electrical envelope.** [The load model](../code/scripts/pip_power.py) and ngspice matched 720 modeled DC points, including [144 challenges at 3.50 V](hardware/wiring.md) with unequal servo loads. With capture and both servos, 18 of 144 cases exceed 4.5 A during speech and coil energization. Four of those also fall below 2.8 V. Removing speech leaves six cases outside limits. Removing only coil demand leaves one. Removing both clears those checks but leaves a converter capacity concern. At an illustrative 1.3 A dock input with active camera and speech, the calculated headroom is negative. Obtain actual carrier, cell, PCM, switch, shunt, converter, wiring and connector limits and deratings. Simulate startup, stalls, servo hold, end-of-discharge, resets, thermal and reverse paths. Eliminate every out-of-range **reachable** state. If scheduling loads, prove enforcement during a stall and a crash.
4. **Rehearse the build from a clean checkout.** [The Fusion guide](cad/FUSION_ONE_ROBOT_ASSEMBLY.md) now describes current inspection steps. Retired scripts provide no present proof of optical placement, dock seating or stability. Keep the working [fit exporter](../code/scripts/export_fit_kit.py), [A4 templates](cad/remixes/print_2d_fit_templates.py) and [servo sweep](cad/remixes/mg90s_sweep_screen.py). Verify actual paper scale, print orientation, fasteners, harness cavity numbers, strain relief, service access, isolated flash and teardown. Provisional gauges stay out of the installed BOM.

### One checkout decision

Start with a candidate and at least one feasible alternative for each high-risk role. Record a manufacturer reference, same-feature open-source project, exact orderable variant, normal pack size and engineering reason for the winner. Trace each sensor to a real producer and consumer. Trace each passive, mounting item or wire to the assembly. A popular board still needs its actual electrical interface and footprint checked. Keep an unidentified board as a spare until matched.

Regenerate the cart and private worksheet from the same inputs. Validate both a complete fixture and plausible failures such as an expired quote, duplicate stock allocation, changed seller minimum or missing fabrication charge. Calculate the delivered total for the actual destination privately. Compare complete baskets including shipping across sellers. Report the smallest verified overage for approval if needed, without dropping required capabilities. A different quoted variant reopens the affected electrical, CAD, firmware and assembly checks only.

**Order readiness is a design decision.** Use supported specifications, matched variants, costed drawings, digital verification and a build rehearsal before purchase. When evidence depends on actually receiving a variant, isolate the smallest sample and its extra freight for a separate decision. Keep live power, charging and motion commissioning in [the physical record](records/physical-trials.csv). No purchase is executed by this plan.

## Release decisions

Record each decision separately. A merge moves reviewed software forward. It cannot certify an order or actuate hardware. Commissioning begins with the delivered assembly. Do not require its measurements to select the parts that make that assembly possible.

| Decision | Pass evidence | What still cannot be claimed |
|---|---|---|
| Advance a follow-up | All changed callers agree, key negative and positive cases run, exact-head checks pass, no unresolved behavior conflict or lost local edit. | An unrelated sibling is ready, or an untested stack is healthy. |
| Advance #2081 | Combined software tree and real launch path pass the session matrix, simulated hardware exercises actual owners, release blockers below have evidence, and builder and shopping records are internally consistent. | Physical qualification, delivery, cost of items without quotes. |
| Place the complete order | Every required variant, stock count, pack, connector, fabrication, wiring and support role has an explicit disposition. Delivered total and prior spend are reconciled. The engineering review supports compatibility. Select the cheapest compatible delivered build and justify any amount above target. | Fitted acoustic performance, battery runtime, grip repeatability, thermal behavior. |
| Enable a fitted unit | Assembly-specific commissioning and independent hardware protections pass. Keep failed capabilities unavailable while other functions continue. | Results for other devices or a five-pet installation. |

### Acceptance matrix

Use the [product thresholds](PRODUCT.md) as the authority. Preserve successful and denied cases. Record actual counts, time distributions and misses. An unavailable device, model, optional dependency or sensor is an explicit limitation.

| Product check | Mac or digital proof | Physical observation |
|---|---|---|
| A1, A8 | Five-minute offline face replay, delayed model, voluntary wait, spontaneous goal and two close remarks with optional social limits inactive. | Fitted display expresses local style during disconnect. No unintended motion. |
| A2 | Local PCM, echo and interruption injection at model, tool and playback boundaries. Verify the first syllable, timed Quiet across restart and ten minutes free of unsolicited output. | At least 19 of 20 audible stops within 500 ms, 18 of 20 new requests recognized, zero echo-only triggers over ten minutes. Measure actual sound cutoff. |
| A3, A4 | Operator enable persists past 300 seconds. Each operation still uses current authorization. Replay STOP, disconnect, expiry, edge, stale lane and bus faults through firmware. Restart disarmed. | Independently removed energy, measured detection and coast margin before any support crosses a desk edge. |
| A5 | Two object types, different contact properties, force ceiling, slip, interruption, assisted failure and verified placement. | At least 8 of 10 per object separately. Lift ≥10 mm, hold three seconds, then place. |
| A6 | Combine low input, radio, camera, speech, motor and holding demand. Exercise dock false positives and thermal faults. | No reset or limit violation, measured safe charging and departure, fitted thermal and electrical margins. |
| A9–A12 | Camera, touch, pickup and sound timelines include duplicate, stale, noise and cross-modal interference. Verify the correct owner, face and permission change. | Fitted optics, shell response, vibration rejection, echo, LED current and independent fault indicators. |
| Spatial | Re-anchor in at least 9 of 10 runs within 20 mm. Return from a changed start at least 8 of 10 times. No false arrivals or unsafe commands. Test hidden, moved and visually similar objects. | Repeat on the assembled unit with independent distance and stopping measurements. |
| A7 | Retain per-pet state isolation tests now. | Five-pet interaction waits until Unit 1 is qualified. |

### Reproduce and decide

When resuming the local candidate, use the saved 45-head comparison. The following reconstruction is for a clean rehearsal or a changed input. Avoid replaying a diff already present on the chosen parent.

Work in an isolated checkout. Fetch the parent and each selected PR head. Compare the full object ID to the reviewed revision before using it. For a stack, merge in parent-first order and retain the result's tree ID. The all-head trial used ascending PR number. The 16-head and 18-head trials used the exact order above. The shared skip was the reboot case for a legacy side-range source without a boot ID. It does not cover a modern reboot. Verify that path with the current hardware-format fixture. If a head moved, label a new run. Each failure row should identify the command, inputs and clocks, first divergent result, owner, fix commit and remaining qualification.

From `code/`, install ngspice and a C++17 compiler for the lab. Run these checks with the pinned upstream copies available. The lab receipt requires a clean tracked tree and no skipped cases. A matching circuit simulation can still show insufficient voltage margin.

```sh
uv sync --extra dev --extra lab --python 3.11 --locked
lab_dir=$(mktemp -d)
uv run --no-sync python scripts/verify_system.py --suite lab --report "$(cd "$lab_dir" && pwd -P)/lab.json"
uv run --no-sync ruff check laptop/src laptop/server/overlay laptop/server/*.py tests scripts firmware/head/*.py firmware/head/tests
uv run --no-sync pytest -q -ra tests firmware/head/tests
uv run --no-sync python scripts/pip_cart.py | diff -u ../docs/hardware/pip-cart.md -
```

Run the clean dev-only environment separately. Confirm the optional lab dependency does not leak into ordinary imports. Require the lab job to execute the renderer and virtual instruments. Run each failed module alone and in the full suite, with a clean import state. Use one exact-head CI run via [the workflow](../.github/workflows/host-verification.yml). Check Mac conversation, host and head, firmware compile, body sanitizers and repository checks. Include room station and dock dependencies. Re-test after a changed source or dependency.

With the selected local services available, run `uv run --no-sync desk-robot launch --world mujoco --check-only`. In an isolated test profile, drive the supported turn endpoint with synthetic inputs. Run the same five-turn set after a restart and a corrected target. Verify tools, attributable answer, receipt age, audible handoff, memory and no unauthorized motion. Observe both the virtual onboard view and operator view, then close the window and confirm the runtime stays healthy with the Mac awake. Test sleep, new session and restart separately. Do not retain raw media, credentials or unrelated private history.

## Technical work packages

[End-to-end sessions](#whole-session-scenarios) · [Pet experience](#interests-and-projects) · [Build and setup](#first-run-with-one-virtual-pet) · [Source comparisons](#reuse-and-response-cost) · [Owner controls](#reviewing-a-selected-interaction) · [Engineering steps](#implementation-and-testing-roadmap) · [PR history](#pr-history)

<details>
<summary>D1–D8 · sensor parity, virtual world, motion and handoff</summary>

### Work in small, observable increments

**D1 · Make the simulator a reliable test instrument.** Start with [body control](../code/firmware/body/lib/BodyControl/BodyControl.cpp), the existing host target, [virtual desk](../code/laptop/src/desk_robot/virtual_desk.py) and [lab](../code/laptop/src/desk_robot/desk_lab.py). Drive the host control code with synthetic bus replies. Reuse its state machine as the comparison standard. Drive every test from a shared monotonic simulation clock. Retain independent sensor sampling, stale intervals, ISR or transport delays, loss and reconnect. Stop at the earliest due sensor, stop or watchdog event, even during a long render tick. Repeat with 10 ms and 160 ms outer ticks and a delayed frame. A stopped body stays stopped on reconnect.

**D2 · Bind every real channel to a simulated source.** For each mapped device in [wiring](hardware/wiring.md) require one row with role ID, channel/address, pin and rail, firmware owner, field, units, invalid value, age, consumer and behavior. Keep the source map with the existing hardware record. Exercise every lane in isolation, wrong mux, stale-but-present, bus loss and recovery. No optional sensor may silently qualify a safety channel.

| Inputs and outputs | Prove on the laptop | Failure to inject |
|---|---|---|
| Four floor VL53L0X, front, left, right, rear | Correct ray to lane, validity and orientation. Four floor and front keep their protection role. The remaining three supply observations within their current authority. | Off-desk support, no return, stale channel, cross-lane alias, loss of selection. |
| MPU6050, two wheel AS5600 and nose encoder, bumpers, touch stop | Signed counts, wrap, lift detection, heading versus translation, hand contact and STOP. | Slip, detached magnet, pickup during a command, broken lead, stuck bus, restart after fault. |
| CAP1188, AT42QT1010, APDS9960, reed, PIR, NFC, optional optical and haptic feedback | Distinguish deliberate touch, gesture, proximity and accessory events. Verify face or voice response and local motor inhibition. | Hold versus repeat, saturated raw conversion, gesture with stale proximity, late callback, failed haptic HIGH readback and delayed LOW. |
| Belly and jaw ADS1115 inputs, lift and grip servos | Calibrated channels, range and force limits, independent lift and jaw feedback. | Disconnected divider, stale force, hard stop, power loss and object slip. |
| Camera, PDM mic, I²S speaker, OLED and optional RGB | Match image, audio generation, selected tool, displayed expression and actual delivery to one event. | Old image after permission change, bad token, echo, STOP during synthesis and delayed playback acknowledgment. |
| SHT41, BMP280, room station and its configured modules | Sensor-specific age, provenance, consent and one grounded nonrepeating reaction. | Mixed-age temperature and pressure, stale room ID, station disconnect and environmental sensor warmup. |
| MAX17048, INA226, dock IR, seats, PGOOD and charge status | Distinguish level, measured current, location, contact, supply and net charging. | Wrong shunt sign, rail saturation, old IR, open seat lead, hot pack or no positive charge current. |

**D3 · Replace the scripted plant, keeping the current interface.** Extend the existing optional MuJoCo model in place. Add a free chassis, two driven sides with friction and wheel slip, passive support, actuator and travel limits, collision shapes for the lift, jaw, desk, dock, key, wrapped candy and mug. Source dimensions from the selected CAD revision. Mark unmeasured masses, backlash, contact and friction as ranges. Use the existing fast desk for contract tests and the dynamic backend for contact tests. Never expose simulator truth, hidden geometry, operator camera or intended route to the model. Run the lab extra in a required CI lane. Fail that lane if rendering, sensor sampling, a dynamic body or a real contact case is skipped.

**D4 · Create the missing map from observations.** Trace [runtime](../code/laptop/src/desk_robot/runtime.py), [map](../code/laptop/src/desk_robot/spatial_runtime.py), [controller](../code/laptop/src/desk_robot/controller.py) and [brain](../code/laptop/src/desk_robot/pet_brain.py). Follow the existing grid, floor projection, viewpoint and stationary sighting functions into live callers. Populate them from a validated stationary frame, intrinsics for its exact resolution, pose, origin, timestamp and the one dock marker. Preserve distinct heading and XY quality. Keep ground truth outside the agent. A missing traction or translation source must remain explicit. Re-anchor after pickup, camera change, expired tracking, new origin or boot. Reject old evidence and never import simulation calibration into physical memory.

**D5 · Close the motion loop.** At each leg, validate target, grant, local health, footprint, pose continuity, fresh support and stopping margin. In [the current navigation loop](https://github.com/hungngodev/desk-robot-remix/blob/1811f9b7ffc4aedb09f3b04108b3f1c54055f0ba/code/laptop/src/desk_robot/controller.py#L3296-L3404) replace inferred progress with bounded request → STOP → new observation → measured progress. Use distance and heading tolerances established by the map and sensor error budget. Limit attempts, distance and elapsed time. No progress triggers a stop and an explanation. New human speech yields control immediately. A correction may preserve a relevant goal after reevaluation. Never replay an old motor command. No blind reverse, stale pose rescue or route authorization from a tool result.

**D6 · Ground the answer and the hand.** Follow [V09–V11](#from-that-one-to-verified-placement) across the tool, visual track, grip and independent placement check. Show a real key demonstration and a simulated key during the same interaction. Preserve source labels in the model context, memory, reminder trigger and operator view. Avoid crediting a demonstration as a discovery. A camera lookup may return a candidate with uncertainty. A requested pickup requires a current object, geometry, clearances, force feedback and a bounded plan. Use separate key and candy trials through grasp, lift, hold, transport, release and visual confirmation. On slip or interrupted motion, report the actual last step. Continue conversationally without inventing success.

**D7 · Share the dock logic safely.** Route the existing controller through separate virtual and live transports. Keep simulated charging independent of physical outputs. Derive IR visibility from bearing, distance and occlusion, seat from contact geometry, and energy from the load model. Bind optical approach, terminal IR, contact, two seats, charge status and signed current to one attempt. Cancel during capture, retry, finish the old observation late and verify there is no extra pulse. Exercise wrong tag, marker behind body, one seat only, reversed current and a full pack with zero net charge. Report each stage separately.

**D8 · Change bodies once.** Keep one pet ID, prompt, habits, active projects and confirmed memory. Restore the meaningful virtual desk after restart. Pair a real Sense with a different boot and device identity. Require a new Motion tap. Keep saved Camera and Mic choices independent and visible. Do not copy commands, latches, measurements, camera grants from an old session, virtual map authority or sensor baselines across bodies. Switch back and verify that nothing about the physical desk was overwritten.

### Voice, initiative and memory acceptance

Use [the 15 sessions](#whole-session-scenarios) for behavior coverage. Run a deterministic case, an adversarial timing variant and a real local model trial for each applicable flow. Keep evidence per input and per release candidate. Use the existing Mac model adapter, bounded tool registry, SQLite memory and native audio transport. Reuse the same decision format for simulator and live providers. Plain chat is still allowed when structured actions are unavailable. A second service needs a demonstrated benefit in quality, response cost or maintenance.

1. **Fast sensory path.** Inject speech during model work, tool wait, first audio block and playback. Preserve the beginning of the interruption. Cancel obsolete generation, pending action and late tool result. Confirm the device actually stopped. Test echo-only input, local faults and regrant. Keep local expression available while the model is unavailable. Record onset, first useful response, first audio, cutoff and final answer separately. A fast filler alone never passes.
2. **Act with context.** Use name, tap, directed speech, arrival, scene change, room cue, clock, unfinished idea and character-driven spontaneous initiative. Let the character choose what to do, including nothing. Focus is advice. Timed silence is binding across restart. Private thought can continue. No universal social cooldown or canned response is required. Distinguish repeats from new evidence.
3. **Plan and remember economically.** Check the seven actual tools against their producer, schema, handler, permissions, cancellation and consumer. Replay simultaneous reads, duplicate IDs, malformed arguments, superseded results and provider timeout. Pass a short summary and selected facts only. Track tokens per useful answer, tool count, repeated calls, time to yield and quality by scenario. Keep one active turn owner while longer work continues. Never infer success from a planned action.
4. **A week of continuity.** Simulate tomorrow's exam, a multi-day game, correction, pause, restart, cancellation and forgetting. Distinguish temporary interest from confirmed fact. Do not auto-resume paused projects. An explicit reminder may be corrected immediately, later unverified edits require confirmation, and uncertain delivery permits at most one discreet check-in. Forgetting reaches learned behavior, pending reminders and stale callbacks. Keep raw media out of the seven-day reason history. Retain separate private minds and deliberate sharing. Defer multi-pet timing until Unit 1.
5. **Show useful failures.** In the local owner view, select one interaction to inspect its allowed source, model choice, tools, result age, veto, utterance and delivery outcome. Support resetting habits while preserving character. Keep raw media and unrelated history out of diagnostics. The same scenario should distinguish “chose to wait,” “lost permission,” “could not verify” and “delivery unknown.”

</details>

<details>
<summary>Power model, wiring and mechanical design checks</summary>

## Electrical decisions

**Hold portable power, actuators and live charging.** The wiring map is usable for a disconnected inspection. The pack, charger carrier, wiring, hardware cutoff and dock interlock still lack a verified design. No project board netlist was available for ERC/DRC. This review made no measurements or firmware changes.

### Electrical current budget

[TI BQ24075 SLUS810N, pp. 10–13](https://www.ti.com/lit/ds/symlink/bq24075.pdf#page=10) specifies 4.5 A recommended BAT discharge and OUT, 1.5 A IN and charge. [Pololu #4082](https://www.pololu.com/product/4082) starts its specified input range at 2.8 V. Its 3 A headline depends on input and cooling. The earlier 3.35 V example uses the software recovery voltage. Motion can remain active at 3.30 V per `BatterySafety.h`. The earlier 3 A case remains infeasible there even without losses (15 W / 3.30 V = 4.545 A).

`BodyControl.cpp` lines 1363–1390 and 2628–2645 serialize target changes but preserve servo holding PWM. `StepperDrive.cpp` can select two phases per motor. The following DC sensitivity test assumes simultaneous stepping, image capture, audio and holding. The [TowerPro MG90S page](https://towerpro.com.tw/product/mg90s-3/) provides no holding-current bound. Both servo values below are hypothetical.

| Pack | Efficiency | Total path including shunt | Each servo | 5 V load | Converter input | Pack draw |
|---|---:|---:|---:|---:|---:|---:|
| 3.30 V | 90% | 55 mΩ | 0.20 A | 1.981 A | 3.105 V | 3.545 A |
| 3.30 V | 90% | 55 mΩ | 0.50 A | 2.581 A | 3.041 V | **4.716 A** |
| 3.30 V | 85% | 105 mΩ | 0.50 A | 2.581 A | **2.712 V** | **5.598 A** |

At the first two settings 4.5 A through the charger permits at most 2.473 A on 5 V, leaving 0.446 A per servo before any margin or further derating. At 85% and 105 mΩ that falls to 0.291 A. Values past the limits represent demanded current, not achievable operating points.

The 1.581 A subtotal uses [Seeed image capture](https://wiki.seeedstudio.com/xiao_esp32s3_getting_started/) at 347 mA, [MAX98357A](https://www.analog.com/en/products/MAX98357A.html) at 217 mA for 1 W into 8 Ω at 92%, assumed body 200 mA and miscellaneous 50 mA, four [nominal 50 Ω phases](https://cdn.sparkfun.com/assets/8/e/0/8/e/step-motor-5v-28byj48-datasheet.pdf) at 400 mA ignoring driver drop, and 367 mA for 3.3 V sensors. The latter assumes 90% conversion with eight [VL53L0X peaks at 40 mA each](https://www.st.com/resource/en/datasheet/vl53l0x.pdf#page=20) plus 180 mA for other sensors. Check [#2873](https://www.pololu.com/product/2873) startup separately against its approximately 700 mA limit. A mux selects data lines while all sensors may draw power.

From `code/` run `python scripts/pip_power.py`. Confirm the ngspice comparison actually ran and inspect each failed corner. The script owns the model and its assumptions.

### Charging circuit and fixture

- Obtain the assembled protected 4.2 V 1S pouch drawing, actual cell and PCM limits, keyed rated contacts, fuse, lead and bend clearance, and charge temperature/current specifications. The 86 × 35 × 14 mm coupon and ≥5 A PCM target establish neither fit nor cell capability. Use a real pack [103AT-2](https://www.semitec-global.com/products/thermistor_at/) on TS. [TI pp. 28–30](https://www.ti.com/lit/ds/symlink/bq24075.pdf#page=28) gives a nominal 0–50 °C window. Reject a narrower pack window unless the design independently enforces it with tolerances. Verify ISET/ILIM, timers, hot/cold and open/short faults using a simulator first.
- Protected pack positive through coordinated protection and a Kelvin 5 mΩ shunt to charger BAT. INA226 IN+ on BAT side, IN− on pack side gives positive charging. MAX17048 senses the pack. At 4.5 A the shunt drops 22.5 mV and dissipates 101 mW. Conversion is disabled by default. Compare both directions to calibrated instrumentation. /CHG may stay low during a TS fault or high during recharge. /PGOOD indicates acceptable input only.
- The [P1J](https://www.meanwell.com/Upload/PDF/GST18A/GST18A-SPEC.PDF#page=4) center-positive barrel is 11 ±0.5 mm long. [PJ-063AH](https://www.sameskydevices.com/product/resource/pj-063ah.pdf#page=2) insertion is 8.30 mm. Check the nominal 2.7 mm difference against enclosure setback, strain relief, full engagement and loaded drop. The 3 A adapter also supplies the beacon. Only the independent, current-limited, normally off dock circuit may feed BQ IN. Nano D3 drives both emitter stages only. MCP23017 GPA0/1 NC openings mean stop and can be broken wires. GPA2/3 read /PGOOD and /CHG with 3.3 V pull-ups. Keep positive seating validation independent. Require dead exposed contacts during misalignment, debris, wire faults, reset and removal.
- With actuators off, assuming 4.7 V at BQ OUT and 90% conversion, camera plus speech at 1.181 A on 5 V consumes 1.396 A of input budget. At most 104 mA remains from 1.5 A before losses. At a 1.3 A limit it exceeds the budget. Using 140 mA average camera and idle amp instead leaves about 603 mA at 1.5 A. Qualify a reduced-load charging mode by positive net current, termination, temperatures and contact drop.

### Wiring corrections and acceptance

1. [Sense v1.0 schematic, lower right](https://files.seeedstudio.com/wiki/SeeedStudio-XIAO-ESP32S3/res/XIAO_ESP32S3_ExpBoard_v1.0_SCH.pdf) shows JP3 disconnects the pull-up supply only. SD socket VDD remains connected. GPIO7/8/9 still reach the socket through R2/R1/R3, 22 Ω each. Follow the [Sense guide](../code/firmware/head/sense/README.md) and [socket checks](hardware/wiring.md#xiao-external-power-and-sense-sd-j3-acceptance). Identify the actual revision first. Keep SD empty and disabled, block insertion and check continuity and waveforms. Use BCLK/LRCLK/DIN 4/7/8, optional buffered RGB 9, no GPIO44 amp wire, PDM 42/41. Cross Sense TX2/RX1 to WROOM RX16/TX17 at 3.3 V with shared ground. Keep USB and robot supplies exclusive and check signal backfeed during partial power.
2. [SparkFun BOB-16784](https://www.sparkfun.com/sparkfun-qwiic-mux-breakout-8-channel-tca9548a.html) lists TCA9548A. Its [v1.1 schematic](https://cdn.sparkfun.com/assets/7/2/f/c/6/Qwiic_Mux_Schematic.pdf) labels U2 PCA9548A. Confirm markings. With two 4.7 kΩ upstream sets, one selected 4.7 kΩ lane and two assumed 4.7 kΩ carrier sets, 940 Ω draws 3.085 mA at VOL 0.4 V, above the project limit. With just two sets and 200 pF, rise time is 398 ns, above 300 ns. [TI equations](https://www.ti.com/lit/an/slva689/slva689.pdf) support measuring both all-off and each selected lane. JP4 affects upstream only. Use the [bus checks](hardware/wiring.md#sensor-topology). Confirm 0x70 and 0x71 isolation, and [Grove NFC](https://wiki.seeedstudio.com/Grove_NFC/) revision-specific UART-to-I²C selection.
3. WROOM GPIO23 is right stepper IN4. The DC-only heartbeat cannot protect this profile. Keep both cutoff flags zero. Require independent fail-low actuator power removal on halt, reset, brownout and lost authorization, including servo current. Test ten LOW biases, JTAG 13/14 isolation, bumper GPIO35 and head-touch connector loss GPIO34. Use current-limited dummy loads before restrained trials. Scope pack/BAT/OUT, boost, remote rails, startup, holding, jam protection, load transitions and temperatures. Reduce concurrent load or redesign the path if limits or margins fail.
4. Keep the station separate. Use XIAO nRF52840 D4/D5 I²C and D6/D7 TX/RX, LD2410C set to 115200 before use, separate >200 mA 5 V radar branch. An external ≥500 mA 3.3 V LDO supplying 217 mA loses 0.412 W at 5.2 V input and 0.95 W at 500 mA. Check VBUS capacity, cable drop and thermal rise with all fitted devices. Do not use the legacy Feather pin map.

### Mechanical fit and the builder's route

1. Start with the [licensed source register](cad/README.md), [Fusion assembly](cad/FUSION_ONE_ROBOT_ASSEMBLY.md), [measurement sheet](cad/FUSION_MEASUREMENT_SHEET.md) and [adapter kit](cad/remixes/one_robot_adapter_kit_README.md). Reuse the existing Cozmars head direction, SMARS stepper chassis and Bluino gripper. Preserve the originals and attribution. Update parameters where a selected carrier changes. Enlarge or replace a shell only for a documented interference or access problem.
2. Mate actual connector centerlines and board holes to a common origin. Include cable exit, bends, unplug access, strain relief, insulation, fasteners and battery expansion clearance. Review camera cone, OLED window, audio openings, eight range cones, tag visibility, gripper sweep, wheel/encoder alignment, controller access and station airflow. A fit coupon validates one interface.
3. Rebuild metric exports from a clean checkout. Check scale against two independent dimensions, print orientation, minimum walls, mounting hardware and mechanical travel. Section the assembled CAD at travel extremes. Re-run the same ranges in the simulator. Generate one plate and dimension list per assembly with revision, source, materials, print quantity and orientation. Record sliced mass, time and cost. Feed them into the single fabrication quote.
4. Build the pin-to-pin harness table from the selected variants. Use connector names, cavity numbers, viewing side, rail, signal direction, logic level, gauge, termination, protection and length. Check uniqueness under simultaneous configuration, pin strapping at reset and partial power. Put the same drawing beside the assembly step. Separate the provisional drawing, electrical review and final print release.
5. Do the entire paper build without tribal knowledge. Start with receiving and unpowered fit. Rehearse isolated programming, station setup, local Mac setup, Sense pairing, sensor discovery, motion-off restart and first-use guidance. Verify every file, command, dependency, jumper and diagram. Resolve missing referenced utilities and stale board names. Only fitted measurements and direct observations should need hands-on work.
6. For the first powered build use the [existing commissioning procedure](hardware/wiring.md) with qualified electrical review. Finish fail-low isolation and disconnected checks before live actuation. Keep dock contacts unpowered through alignment checks. Use one assembly ID in [physical trials](records/physical-trials.csv). This plan authorizes no wiring change, live charging, purchase or physical release.

</details>

## Issue register

<details>
<summary>Show all 79 issues by owner and closure evidence</summary>

All 79 open issue IDs at the snapshot are assigned once below. A group is a place to investigate, not a bulk close instruction. For each issue, inspect the latest requirement and implicated source, attach the exact replay or drawing and list the physical observation separately. Close a duplicate only with its successor. Keep a real missing implementation open. Put repeatable commissioning procedures in the existing guide.

| Owner | Issues | Evidence to close |
|---|---|---|
| Conversation and evidence | [#2252](https://github.com/hungngodev/desk-robot-remix/issues/2252) | Battery replies through the actual local model, valid and expired cases, exactly one delivered answer and interruption veto. See the PR chain above. |
| Body output and emergency stop | [#1407](https://github.com/hungngodev/desk-robot-remix/issues/1407) [#1137](https://github.com/hungngodev/desk-robot-remix/issues/1137) [#565](https://github.com/hungngodev/desk-robot-remix/issues/565) [#521](https://github.com/hungngodev/desk-robot-remix/issues/521) [#171](https://github.com/hungngodev/desk-robot-remix/issues/171) | Compile the actual actuator path without claiming a fitted cutoff. Resolve GPIO23 ownership on stepper versus DC. Simulate stuck logic, boot, touch wiring loss and watchdog. After assembly, measure independent power removal with outputs restrained. |
| Mobile power | [#25](https://github.com/hungngodev/desk-robot-remix/issues/25) [#72](https://github.com/hungngodev/desk-robot-remix/issues/72) [#94](https://github.com/hungngodev/desk-robot-remix/issues/94) [#1062](https://github.com/hungngodev/desk-robot-remix/issues/1062) [#1104](https://github.com/hungngodev/desk-robot-remix/issues/1104) [#487](https://github.com/hungngodev/desk-robot-remix/issues/487) [#527](https://github.com/hungngodev/desk-robot-remix/issues/527) [#156](https://github.com/hungngodev/desk-robot-remix/issues/156) [#157](https://github.com/hungngodev/desk-robot-remix/issues/157) | Get one protected pack and charger design with temperature limits, connector, upper voltage, Kelvin routing, switch, current limits and cutoff. Check polarity, timing and rated margins on paper. Load and thermal results belong to the fitted unit. |
| Dock circuit and alignment | [#490](https://github.com/hungngodev/desk-robot-remix/issues/490) [#556](https://github.com/hungngodev/desk-robot-remix/issues/556) [#1098](https://github.com/hungngodev/desk-robot-remix/issues/1098) [#169](https://github.com/hungngodev/desk-robot-remix/issues/169) [#191](https://github.com/hungngodev/desk-robot-remix/issues/191) [#182](https://github.com/hungngodev/desk-robot-remix/issues/182) | Deliver contact and beacon drawings, default-off interlock, credible sensor truth table and an attempt replay. Then prove passive fit, cold contacts, terminal alignment and measured net charge under faults. |
| Range, bus and collisions | [#46](https://github.com/hungngodev/desk-robot-remix/issues/46) [#297](https://github.com/hungngodev/desk-robot-remix/issues/297) [#1096](https://github.com/hungngodev/desk-robot-remix/issues/1096) [#1099](https://github.com/hungngodev/desk-robot-remix/issues/1099) [#745](https://github.com/hungngodev/desk-robot-remix/issues/745) [#175](https://github.com/hungngodev/desk-robot-remix/issues/175) [#179](https://github.com/hungngodev/desk-robot-remix/issues/179) | Confirm GY-530 carrier, mux geometry, reset recovery, bumper load and all eight beam paths. Replay bus loss. Compare single and multiple emitters, fit and swept stopping envelope on the built chassis. |
| Mapping and localization | [#633](https://github.com/hungngodev/desk-robot-remix/issues/633) [#187](https://github.com/hungngodev/desk-robot-remix/issues/187) [#186](https://github.com/hungngodev/desk-robot-remix/issues/186) [#181](https://github.com/hungngodev/desk-robot-remix/issues/181) [#190](https://github.com/hungngodev/desk-robot-remix/issues/190) | Bound pose uncertainty using encoder timestamps and real progress. Reject stall and lost anchor. Calibrate radius, track, mounted IMU and dock tag. Test moved starts, pickup and re-anchor. |
| Vision | [#119](https://github.com/hungngodev/desk-robot-remix/issues/119) [#24](https://github.com/hungngodev/desk-robot-remix/issues/24) [#32](https://github.com/hungngodev/desk-robot-remix/issues/32) [#512](https://github.com/hungngodev/desk-robot-remix/issues/512) [#795](https://github.com/hungngodev/desk-robot-remix/issues/795) [#180](https://github.com/hungngodev/desk-robot-remix/issues/180) [#170](https://github.com/hungngodev/desk-robot-remix/issues/170) | Pin detector and license, replay independent positives and hard negatives, compare local candidates. Match camera revision, resolution and frame time. Measure actual lens and capture delay under simultaneous audio. |
| Head and sound | [#47](https://github.com/hungngodev/desk-robot-remix/issues/47) [#499](https://github.com/hungngodev/desk-robot-remix/issues/499) [#491](https://github.com/hungngodev/desk-robot-remix/issues/491) [#177](https://github.com/hungngodev/desk-robot-remix/issues/177) [#220](https://github.com/hungngodev/desk-robot-remix/issues/220) [#184](https://github.com/hungngodev/desk-robot-remix/issues/184) [#185](https://github.com/hungngodev/desk-robot-remix/issues/185) | Confirm speaker option and audio straps, check port geometry, prove stream interruption and reconnect, then verify measured echo, barge-in and sustained sessions. |
| Contact and expression | [#150](https://github.com/hungngodev/desk-robot-remix/issues/150) [#627](https://github.com/hungngodev/desk-robot-remix/issues/627) [#162](https://github.com/hungngodev/desk-robot-remix/issues/162) [#188](https://github.com/hungngodev/desk-robot-remix/issues/188) [#622](https://github.com/hungngodev/desk-robot-remix/issues/622) | Finish touch electrode and haptic driver BOM, distinguish timeout from release and ambient from breath. Verify personality, tap, hold and OLED through the fitted shell. |
| Grasp and placement | [#522](https://github.com/hungngodev/desk-robot-remix/issues/522) [#1097](https://github.com/hungngodev/desk-robot-remix/issues/1097) [#1102](https://github.com/hungngodev/desk-robot-remix/issues/1102) [#524](https://github.com/hungngodev/desk-robot-remix/issues/524) [#172](https://github.com/hungngodev/desk-robot-remix/issues/172) [#176](https://github.com/hungngodev/desk-robot-remix/issues/176) [#189](https://github.com/hungngodev/desk-robot-remix/issues/189) | Resolve divider faults, servo logic levels, mechanical retention and loss of holding power. Exercise clamp limits and interrupted lift. Record fitted travel and separate key and candy results. |
| Station and communications | [#840](https://github.com/hungngodev/desk-robot-remix/issues/840) [#513](https://github.com/hungngodev/desk-robot-remix/issues/513) [#563](https://github.com/hungngodev/desk-robot-remix/issues/563) [#507](https://github.com/hungngodev/desk-robot-remix/issues/507) [#1089](https://github.com/hungngodev/desk-robot-remix/issues/1089) [#531](https://github.com/hungngodev/desk-robot-remix/issues/531) [#529](https://github.com/hungngodev/desk-robot-remix/issues/529) [#200](https://github.com/hungngodev/desk-robot-remix/issues/200) [#519](https://github.com/hungngodev/desk-robot-remix/issues/519) | Check USB descriptor, source current, LDO, pitch, backfeed, ventilation, radar configuration, PN532 bus and station transport. Isolate each missing accessory without inventing observations. |
| Inventory and fabrication | [#19](https://github.com/hungngodev/desk-robot-remix/issues/19) [#131](https://github.com/hungngodev/desk-robot-remix/issues/131) [#83](https://github.com/hungngodev/desk-robot-remix/issues/83) [#178](https://github.com/hungngodev/desk-robot-remix/issues/178) [#174](https://github.com/hungngodev/desk-robot-remix/issues/174) [#145](https://github.com/hungngodev/desk-robot-remix/issues/145) [#183](https://github.com/hungngodev/desk-robot-remix/issues/183) [#192](https://github.com/hungngodev/desk-robot-remix/issues/192) | Confirm stock, same-feature references, variant IDs, paid receipts, order lots and delivered quote. Link each part to a drawing or owner and actual mounting. Walk the build from a clean checkout with a single assembly ID. |
| Explicitly later | [#1000](https://github.com/hungngodev/desk-robot-remix/issues/1000) [#193](https://github.com/hungngodev/desk-robot-remix/issues/193) [#194](https://github.com/hungngodev/desk-robot-remix/issues/194) | Optional thermal array optics and fleet expansion. Keep Unit 1 independent. Do not mark these as proven by a single virtual pet. |

</details>

## PR history

The original proposed decisions and hashes below are retained for traceability. Current status is in [Which work survives](#which-work-survives-the-next-update).

<details>
<summary>Prior PR reviews and the original six groups of failures · historical snapshots only</summary>

The next tables preserve the original targets and decisions before the combined repairs. For current results use [Where we are](#where-we-are). Do not restart these old batches.

## Results on the frozen snapshot

The base [df8d324c](https://github.com/hungngodev/desk-robot-remix/commit/df8d324c5d7d9fb9d564da53ee994c6143b00813) is an ancestor of [1811f9b7](https://github.com/hungngodev/desk-robot-remix/commit/1811f9b7ffc4aedb09f3b04108b3f1c54055f0ba). At capture, #2081 was 221 commits ahead and zero behind. Local and published branch tips matched. The user's local instruction edit was excluded. [#2243](https://github.com/hungngodev/desk-robot-remix/pull/2243) already incorporated 26 earlier heads. Exclude those from the new queue. There were 79 open issues and no inline review threads across these 37 open PRs. A review thread count does not say whether the implementation works.

| Run | Observation | Scope |
|---|---|---|
| Parent | 16,838 passed and one skip on the [same source tree](https://github.com/hungngodev/desk-robot-remix/actions/runs/52505436832) after #2243. Six checks green on #2081 at capture. | Reference for regressions. Does not include pending PRs. |
| Individual PRs | 16 green. 20 with failures across 23 jobs. | Original targets include other branches. Some red results disappeared when combined, others appeared only in combination. |
| All 36 | Local tree `369ecc2cecf645826bc001e3ba4a2f1159898a0d`, 130 changed files, including 96 test files. Ruff clean. **17,001 passed, 47 failed, one skipped** in 429 modules across three disjoint groups. | Compared each PR head to the saved SHA before merging in ascending order. No changes to firmware. This tree has no published CI receipt. |
| Remove #2272 only | Tree `b9f1698fae17bc817125b2522ce63c06d9a47e7a`. Replaying only the 47 failing cases produced 32 passes and 15 failures. | Isolates a contract change. Keep the new identity check and fix both sides. |
| Working directory | All four revised-reminder cases pass from repository root and fail from `code/`. | The fixture constructs a doubled `code/code` path in CI. |
| Local model | Qwen3 8B and Kokoro services with MuJoCo, five synthetic text turns. Greeting, two searches with visible matches, temperature inspection, one truthful battery limitation. All five returned text, none authorized motion. | A provider replay through the actual turn endpoint. No live mic, real camera, human listening test or proof that a numeric battery value was delivered. |
| First batch | Tree `d5abbcef800b1b6f2e90742db1137ffd5248ad41`. 16,890 passed, zero failures and one skip across 416 modules. Ruff passed. | The 16 individually green heads. The local model gave no reply to a battery question. Both key searches produced matches. |
| Cart | Regenerated the committed sheet byte for byte. Separate sensitivity and quote work follows. | Reproducible arithmetic cannot establish stock, fit or shipping. |

## Three maintenance proposals

The following maintenance changes were subsequently included locally in `6faefd16f`. The original review notes below describe the pre-integration state.

- [#2289](https://github.com/hungngodev/desk-robot-remix/pull/2289) [`8a0228c4c`](https://github.com/hungngodev/desk-robot-remix/commit/8a0228c4c876732954ca7b61359937b2740bcbbf) · Accept the index repair after checking rendered navigation. All seven relative files exist and all four archival blobs resolve at the pinned commits. Retain the current guide separately from historical procedures.
- [#2290](https://github.com/hungngodev/desk-robot-remix/pull/2290) [`a316d5405`](https://github.com/hungngodev/desk-robot-remix/commit/a316d54058ce29353bc05920d0be0a58db49621a) · Keep this CI cleanup separate. The changed workflow expanded to the same structure as the original under PyYAML. Verify both jobs restore the pinned server fixture on GitHub before accepting the YAML alias. Keep workflow changes out of a behavior repair.
- [#2291](https://github.com/hungngodev/desk-robot-remix/pull/2291) [`09c4c68bc`](https://github.com/hungngodev/desk-robot-remix/commit/09c4c68bcd6d8ec80f20ea28cff20ad64b26c0bf) · The proposed deletion removes the whole 33-line helper. No tracked references to the module or either helper remain outside that file in the parent. Check the recombined suite for imports and keep an executed handbook link check. Do not replace a dead module with another unused helper.

## Six later proposals

The second snapshot includes 42 follow-ups through #2288 plus #2081. The combined tree is `59048e120e5d14c91c044da9e075695169215013`. I ran **two focused checks** on this tree. The five changed test modules passed all 88 cases. Of the original 47 failures, six now passed and **41 still failed**. These runs overlap. One renamed face case was matched to its new behavior test. There was no full 42-head suite. Ruff also found a long line introduced by #2285.

| PR and reviewed head | Parent | Decision and specific check |
|---|---:|---|
| [#2283](https://github.com/hungngodev/desk-robot-remix/pull/2283) [`599a3b7c0`](https://github.com/hungngodev/desk-robot-remix/commit/599a3b7c06d6b2436598f1a8c77ff9512fd3e276) | #2269 | Keep the path fix with #2269. Four reminder regressions recovered in the replay. Repeat from both root and code/ before publishing. |
| [#2284](https://github.com/hungngodev/desk-robot-remix/pull/2284) [`1a3b9e906`](https://github.com/hungngodev/desk-robot-remix/commit/1a3b9e9065b14a08dbcae12341a95b737860c437) | #2081 | Pair the Recall documentation with #2259. Compare both examples with the live schema, execute each example and reject unsupported parameters. |
| [#2285](https://github.com/hungngodev/desk-robot-remix/pull/2285) [`3e0de291d`](https://github.com/hungngodev/desk-robot-remix/commit/3e0de291db3100c234ead47ee173e28c0d765fdd) | #2081 | Revise before accepting. Wrap the line in code/tests/test_virtual_dashboard.py at 61 (106 columns, limit 100). Repeat Play after the cue ends and verify exactly one fresh preview, both by keyboard and pointer. |
| [#2286](https://github.com/hungngodev/desk-robot-remix/pull/2286) [`a99357675`](https://github.com/hungngodev/desk-robot-remix/commit/a993576754dcae08abf6991e5027c2c7e289089b) | #2081 | Keep the CLI fix separate. Confirm conflicting add and dismiss arguments make no mutation. Run the single-action cases as positive controls. |
| [#2287](https://github.com/hungngodev/desk-robot-remix/pull/2287) [`1c186ac26`](https://github.com/hungngodev/desk-robot-remix/commit/1c186ac2695455862c986ce747d20090f3ce2641) | #2248 | Use this replacement test with #2248, then recheck #2279. Compare the live schemas and Mac allowlist. Keep the wire and OLED cases. The renamed schema regression passed. |
| [#2288](https://github.com/hungngodev/desk-robot-remix/pull/2288) [`ecc8be43f`](https://github.com/hungngodev/desk-robot-remix/commit/ecc8be43f86182cd315a93659ef1e024529e53f2) | #2260 | Pair with #2260. The expiry regression passed. Still exercise the later #2275 path when synthesis itself crosses the deadline. A valid limitation must not be confused with a delivered reading. |

The remaining 41 failures in this rehearsal were resolved on the later local branch.

## The original six failure groups

The following counts partition all 47 failures in the combined local run. They are symptoms. Each fix must show an allowed case and the corresponding reason to refuse, without weakening the implementation just to make a mock pass.

| Cases | Owning path and evidence | Required correction and distinguishing replay |
|---:|---|---|
| 32 | #2272. In `code/tests/`, 20 in `test_native_omni_xiaozhi.py`, 6 in `test_xiaozhi_tool_resilience.py`, 3 in `test_pending_target_continuity.py`, 2 in `test_phase3_voice_and_initiative.py`, 1 in `test_voice_memory_reuse.py`. | Exercise the installed overlay and generated `desk_robot_omni_wire` with clean module state. Use the actual listener session in receipt fixtures, including the signed target and transcript reopen cases. Update v3 header/field expectations and remove leaking module aliases. Test reconnect mid-tool, stale and current session, missing generation, current pressure and no-retry cancellation. A device session proves neither speaker identity nor permission to reuse a forgotten target. |
| 8 | #2245. Six shutdown cases in `test_dock_motion.py` and two quiet/pause cases in `test_multimodal_api.py`. | Give the right test doubles `monitor_lost` and `operator_stop`. Verify production implements both. When the body fails first, still attempt speech cancellation. A missing adapter reports an unconfirmed outcome. Ordinary interruption cannot stand in for STOP. |
| 4 | #2269 and descendants. `test_standing_original_revision.py` line 31. | Resolve the fixture from the test file. Run all four cases from both working directories. Old frames must fail after edit, late creation or consent change. Preserve the positive unchanged case. |
| 1 | #2260 and #2275. `test_same_head_inspect_batch.py`, directed fuel expiry. | A matched battery-only reading that expires before any transfer may yield one complete limitation. Track final text, synthesized content, playback ownership and history together. Late, contradictory or mixed facts never acquire a new timestamp. Suppress unsolicited claims. Never retry uncertain playback. |
| 1 | #2274. `test_dashboard_permission_confirmation.py`, confirmed storage. | Assert the documented unavailable response for a locked state read, retain the committed camera choice, then read after recovery. Prove a failed write cannot appear committed. Keep STOP independent of the slow read. |
| 1 | #2248 and #2279. `firmware/head/tests/test_face_token_contract.py`. | The test parses a deleted prompt string. Compare the running expression tool schema and model response enum to `MODEL_MOODS`, wire parsing and OLED glyphs. Check the no-expression sentinel separately. Reject a bad token and keep the positive glyph test. |

**Other red histories to replay.** #2244 and #2253 had recall, mixed feedback and touch reports. #2247 had a deadline race. #2259 had an aging camera result. The #2265 chain had a demo CLI failure. #2275 and #2277 saw pickup disarm or pose-age failures. A passing combined run of any one of these is insufficient to call it a runner flake. Inject the same delay with controlled clocks before and after admission and before playback or motor transfer. Disarm after inference must still cancel. Record the first failing observation and its owning call.

## The 36 follow-ups

Read each row as a review assignment. The parent column gives the actual target at capture. The check column links to a failed job for red heads and the PR checks for green heads. No row alone authorizes a merge.

| PR and reviewed head | Parent | CI | Work | Acceptance or revision required |
|---|---:|---|---|---|
| [#2245](https://github.com/hungngodev/desk-robot-remix/pull/2245) [`328728e1c`](https://github.com/hungngodev/desk-robot-remix/commit/328728e1c94bf43ea8563a78b44b6df5c3aece14) | #2081 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52497660429/job/162411251317) | STOP and shutdown | Block removal until the native adapter has explicit stop and monitor-loss methods. Inject body STOP failure with queued speech. Require both cancellation attempts and report each outcome. |
| [#2264](https://github.com/hungngodev/desk-robot-remix/pull/2264) [`2f00e0975`](https://github.com/hungngodev/desk-robot-remix/commit/2f00e097530981e9f088745dfbbdfbc5813e6246) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2264/checks) | Dispatch initialization | Start a voice turn before idle, cancel it and repeat after restart. Exactly one owner consumes the job. |
| [#2267](https://github.com/hungngodev/desk-robot-remix/pull/2267) [`f9611874f`](https://github.com/hungngodev/desk-robot-remix/commit/f9611874f5d3575d44ea8a4b1bfcefb69acf1a33) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2267/checks) | Mic permission | Separate host cues and microphone permission. Injected sound never grants capture. Check all four cue and mic states. |
| [#2272](https://github.com/hungngodev/desk-robot-remix/pull/2272) [`361561fc7`](https://github.com/hungngodev/desk-robot-remix/commit/361561fc7b2f3950aeae699aa9a1574470e7cd22) | #2267 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52520957792/job/162489994240) | Voice session | Reconnect mid-call, reject delayed results, then accept a new result. Repair clean overlay imports and model fixtures first. |
| [#2262](https://github.com/hungngodev/desk-robot-remix/pull/2262) [`2663e96ae`](https://github.com/hungngodev/desk-robot-remix/commit/2663e96aebf0aac23f7489adaebb9d504b8b3435) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2262/checks) | Transport identity | Exercise configured voice and tool endpoints. A changed endpoint must never receive old session context. |
| [#2276](https://github.com/hungngodev/desk-robot-remix/pull/2276) [`1c9db5710`](https://github.com/hungngodev/desk-robot-remix/commit/1c9db571003d9aa20a8a4a8fb8a92fe543ff84de) | #2267 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2276/checks) | Camera lifecycle | Open, change permission, replace the live track and disconnect. Match indicators to real frames while preserving simulated vision. |
| [#2247](https://github.com/hungngodev/desk-robot-remix/pull/2247) [`43bd15b54`](https://github.com/hungngodev/desk-robot-remix/commit/43bd15b540bfae14324290d13e9f98c6093149a5) | #2081 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52498282620/job/162413361449) | Camera path | Remove polling only after stream reconnect, retirement, CLI snapshot and camera-off pass in the installed overlay. |
| [#2278](https://github.com/hungngodev/desk-robot-remix/pull/2278) [`316ae63fa`](https://github.com/hungngodev/desk-robot-remix/commit/316ae63fa59b2de9eb766100f054738e3c50b741) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2278/checks) | Read-only routing | Route named pressure and compound gesture questions through the list path with the current roster. No duplicate inspection. |
| [#2251](https://github.com/hungngodev/desk-robot-remix/pull/2251) [`f254b207e`](https://github.com/hungngodev/desk-robot-remix/commit/f254b207e6782829550a94d5da8b0daf08f439ca) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2251/checks) | Measurement projection | Match signed and regular SHT41 and BMP280 projections at invalid, fresh and expired boundaries. Preserve original clocks. |
| [#2256](https://github.com/hungngodev/desk-robot-remix/pull/2256) [`301adacd0`](https://github.com/hungngodev/desk-robot-remix/commit/301adacd0d3ce814f07e5567e328ab9eee8998cf) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2256/checks) | Real versus virtual source | Inject virtual AUX in hardware mode. No physical fact survives. A simulated answer still identifies its source. |
| [#2244](https://github.com/hungngodev/desk-robot-remix/pull/2244) [`7703a0c0b`](https://github.com/hungngodev/desk-robot-remix/commit/7703a0c0baf5a59a11240f11960f9d45892f9ad1) | #2081 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52496425447/job/162407161340) | SQLite cleanup | Test fresh, current and previous schemas before dropping migrations. Verify rollback and identity before writing. |
| [#2253](https://github.com/hungngodev/desk-robot-remix/pull/2253) [`e5def336b`](https://github.com/hungngodev/desk-robot-remix/commit/e5def336b58b9a965b68c6ec89f45ee947b36a97) | #2244 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52501102206/job/162422963195) | Memory identity | Deny a second pet's file and an ownerless populated database before schema mutation. Prove valid reopen. |
| [#2257](https://github.com/hungngodev/desk-robot-remix/pull/2257) [`ba57e9cc5`](https://github.com/hungngodev/desk-robot-remix/commit/ba57e9cc5733a7c130ad71211625753a2f1d723b) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2257/checks) | Memory writer | Overlap delayed commit, interruption and shutdown. Drain accepted work once without holding STOP. |
| [#2280](https://github.com/hungngodev/desk-robot-remix/pull/2280) [`3da8b6e32`](https://github.com/hungngodev/desk-robot-remix/commit/3da8b6e322d4b6e2a67931fbee5626d0e8108237) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2280/checks) | Admission cleanup | Retire members only after all callers use the same queue. Verify saturation and shutdown. |
| [#2250](https://github.com/hungngodev/desk-robot-remix/pull/2250) [`ec8dd3711`](https://github.com/hungngodev/desk-robot-remix/commit/ec8dd3711dd9c376db346ba099d29e222dea239a) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2250/checks) | Recall search | Force cancellation and a late search. No unscoped second query or transcript stored by a stale turn. |
| [#2255](https://github.com/hungngodev/desk-robot-remix/pull/2255) [`7e06d819f`](https://github.com/hungngodev/desk-robot-remix/commit/7e06d819fda82516a1e73dd02c3b436033a299ee) | #2250 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2255/checks) | Recall by ID | Retain pet, topic, exclusions and deletion evidence on expansion. Reject another pet's ID. |
| [#2259](https://github.com/hungngodev/desk-robot-remix/pull/2259) [`1b7e0374a`](https://github.com/hungngodev/desk-robot-remix/commit/1b7e0374ad7344f19178e942c73a40fa61d52bad) | #2250 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52504090750/job/162433145439) | Tool schema | Compare advertised inputs, simulator and decoder on the model path. Remove the ignored limit everywhere. Recheck slow visual planning separately. |
| [#2281](https://github.com/hungngodev/desk-robot-remix/pull/2281) [`b067a29cc`](https://github.com/hungngodev/desk-robot-remix/commit/b067a29cce6ef3c5c5abdc9324fb90d7a3414b44) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2281/checks) | Recall rendering | Return one local snippet with source and uncertainty. No hidden cloud replay or extra history. |
| [#2254](https://github.com/hungngodev/desk-robot-remix/pull/2254) [`7084b3386`](https://github.com/hungngodev/desk-robot-remix/commit/7084b33866bdd72cc7dba295fea7110b8ab485bb) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2254/checks) | Forgotten turn | Retry forgotten events on ordinary and signed routes. No new generation or replacement write. Accept a distinct request. |
| [#2258](https://github.com/hungngodev/desk-robot-remix/pull/2258) [`2b35ad565`](https://github.com/hungngodev/desk-robot-remix/commit/2b35ad565085035857fc48deffe683194c300276) | #2254 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2258/checks) | Inherited target | Correct red keys to blue, forget the original and finish the old search late. Retain only independently grounded context. |
| [#2260](https://github.com/hungngodev/desk-robot-remix/pull/2260) [`61a59fd96`](https://github.com/hungngodev/desk-robot-remix/commit/61a59fd9622fcac6e79d61902c3095940a1b8aa9) | #2258 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52504282267/job/162433798355) | Battery response | A supported directed answer expiring before send gets one truthful limitation. Distinguish current, unsupported and unsolicited claims. |
| [#2261](https://github.com/hungngodev/desk-robot-remix/pull/2261) [`855f42097`](https://github.com/hungngodev/desk-robot-remix/commit/855f420979ed23f25943f44d89a22153df7c44db) | #2260 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52505987975/job/162439628725) | Terminal write | Delay outcome storage. STOP and speech remain responsive. A stale completion cannot mark playback or teach a habit. |
| [#2263](https://github.com/hungngodev/desk-robot-remix/pull/2263) [`fd4acc0e7`](https://github.com/hungngodev/desk-robot-remix/commit/fd4acc0e732f00c662220e896dd4e9c8833f7f3b) | #2261 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52507180710/job/162443556462) | Persistence errors | Inject unavailable storage, a domain error and cancellation. Map only storage failures to the unavailable result. |
| [#2265](https://github.com/hungngodev/desk-robot-remix/pull/2265) [`8df765fe4`](https://github.com/hungngodev/desk-robot-remix/commit/8df765fe49307e7c8da0224bff590b36ea1ff819) | #2263 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52509618717/job/162451789106) | Expiry ownership | Expire ideas and reminders together. Preserve indefinite requests. Duplicate wakeups and restart stay idempotent. |
| [#2266](https://github.com/hungngodev/desk-robot-remix/pull/2266) [`d8d754b3b`](https://github.com/hungngodev/desk-robot-remix/commit/d8d754b3befa63700e72e6f9ffcd4dc097cd25de) | #2265 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52510934437/job/162456269963) | Project edits | Serialize mutations, pause during a write and reopen. No self-resume until explicitly resumed. |
| [#2268](https://github.com/hungngodev/desk-robot-remix/pull/2268) [`1a6a7d5d7`](https://github.com/hungngodev/desk-robot-remix/commit/1a6a7d5d754f9407ac669c94ff3fe4744b7f35c8) | #2266 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52512599779/job/162461846914) | Character edits | Save a character during a turn. Refresh only this pet and reset habits without losing the prompt. |
| [#2270](https://github.com/hungngodev/desk-robot-remix/pull/2270) [`8236ea5c1`](https://github.com/hungngodev/desk-robot-remix/commit/8236ea5c15f8f1b64ea44d0483ab7aef6bb9c397) | #2268 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52514453586/job/162468023862) | Operator mutation | Use the tracked owner for all mutations. Denied requests write nothing. Confirmed edits persist once. |
| [#2274](https://github.com/hungngodev/desk-robot-remix/pull/2274) [`b99d7e14f`](https://github.com/hungngodev/desk-robot-remix/commit/b99d7e14f9ef6b58d3361f6745afa371696bc34b) | #2270 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52522360702/job/162494734013) | Responsive controls | Delay dashboard state reads during STOP and permission changes. Preserve a committed change when rendering fails. Verify 500 versus 503. |
| [#2269](https://github.com/hungngodev/desk-robot-remix/pull/2269) [`42fe558d4`](https://github.com/hungngodev/desk-robot-remix/commit/42fe558d4c9c6d60d25d3fc9781e91c44bf80e62) | #2265 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52513563515/job/162465042985) | Reminder source | Retain observation, capture grant and edit revision. Changed targets invalidate old frames. Fix the working-directory dependency. |
| [#2273](https://github.com/hungngodev/desk-robot-remix/pull/2273) [`8d6397e74`](https://github.com/hungngodev/desk-robot-remix/commit/8d6397e74e0fe9b70a01047f0d4c0a7f5c0280ad) | #2269 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52522113355/job/162493888300) | Uncertain playback | Drop acknowledgment before and after first handoff and restart. Keep visible. At most one suitable check-in without replaying the message. |
| [#2275](https://github.com/hungngodev/desk-robot-remix/pull/2275) [`a14597d69`](https://github.com/hungngodev/desk-robot-remix/commit/a14597d69319276d54cee9509ff656c992a5460b) | #2273 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52524092899/job/162500625895) | Synthesis expiry | Expire a prepared clip. Offer a limitation only before transfer. Never repeat after possible handoff. Check disarm during inference. |
| [#2277](https://github.com/hungngodev/desk-robot-remix/pull/2277) [`994e8a0e2`](https://github.com/hungngodev/desk-robot-remix/commit/994e8a0e2bcdba05538cd2933898d6ab71525fe4) | #2275 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52528458919/job/162515466223) | Speaker identity | Allow immediate correction. A later unverified edit needs Mac confirmation. No private details in the cue. |
| [#2248](https://github.com/hungngodev/desk-robot-remix/pull/2248) [`275eaec33`](https://github.com/hungngodev/desk-robot-remix/commit/275eaec333d82675f7abe8202b5e62200e42d1e8) | #2081 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52498868535/job/162415352549) | Prompt cleanup | Exercise the live model payload and OLED parser. Replace the obsolete literal test only after proving actual moods render. |
| [#2279](https://github.com/hungngodev/desk-robot-remix/pull/2279) [`09c0c0d97`](https://github.com/hungngodev/desk-robot-remix/commit/09c0c0d97645c6e33262ceff665250d3d194222d) | #2248 | [Red](https://github.com/hungngodev/desk-robot-remix/actions/runs/52530916121/job/162523871659) | Tool cleanup | Prove all seven tools are discoverable through the supported path. Check successful result, denial and cancel before deletion. |
| [#2271](https://github.com/hungngodev/desk-robot-remix/pull/2271) [`18e6205cd`](https://github.com/hungngodev/desk-robot-remix/commit/18e6205cdf82bcb1f27bd69baf163c40b67418d0) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2271/checks) | Suppression reports | Distinguish voluntary silence, Quiet, expired evidence and model failure. Trace the real decision. |
| [#2282](https://github.com/hungngodev/desk-robot-remix/pull/2282) [`a98760afc`](https://github.com/hungngodev/desk-robot-remix/commit/a98760afc8b8ae65b0ff40ea3fa7145c9f2b6b62) | #2081 | [Green](https://github.com/hungngodev/desk-robot-remix/pull/2282/checks) | Builder quickstart | Follow documented paths in a clean checkout. Validate profiles, launch offline and check anchors. Fold into the existing guide. |

</details>

<details>
<summary>Behavior over a week, owner control and identity transfer</summary>

## Interests and projects

**Decision. Pip can start and develop its own interests and projects over days or weeks.** It can invent a game, learn from playing it, try a variation and decide when to bring it back. You can inspect or retire it. The character can also lose interest. No invitation or recurring schedule is needed. The [storyboard](./pip-storyboard.html) shows this choice under “Develop it over time.” The other two versions are comparisons. Download the HTML file and open it in a browser to try all four moments.

**What makes this different from a reminder.** Suppose Pip invents a game where it guesses which block you moved. Later you point out that the blue piece is too easy to spot. Two weeks later, Pip could suggest swapping roles or hiding a different piece. Remembering what happened and building on it matters more than how often it speaks.

| Kind | Example | What survives |
| --- | --- | --- |
| Passing thought | Ask how tomorrow’s exam went. | A chance to follow up while the timing still makes sense. It can expire quietly. |
| Interest | Pip enjoys spotting small changes in arrangements. | A private theme that can inspire more than one activity. It says something about Pip. It does not establish a fact about you. |
| Project | Develop the block game over several sessions. | A short account of the game, what happened, what remains open and why it might be worth returning. |
| Your request | “Remind me to pack the blocks on Friday.” | A commitment with its own deadline, delivery and cancellation. Ending the game leaves the request intact unless you also cancel it or ask to forget linked details. |

**Proposed design.** Keep project progress in the existing private Mac store. Use a stable project ID, the current revision and the result of the last verified step. Record where the evidence came from. Keep the next useful opportunity separate from the lifetime of the project. A fresh opportunity invites a decision. It never queues an automatic speech or motor command.

- **Start.** A thought may become a project because the character wants to pursue it. A repeated model response or a retried tool call should find the existing project. No blanket promotion of memories or reminders.
- **Develop.** Let Pip keep a small summary of what changed and an optional next experiment. Distinguish “Pip proposed a harder round” from “we played the harder round.” Retrieve only relevant progress when an opportunity arises. Avoid loading weeks of transcripts or polling every interest on every turn.
- **Return.** After sleep, restart or interruption, consider the idea against current permissions and evidence. Wait, ask, adapt, abandon or investigate. Never replay an unfinished device action. A five-minute Quiet request pauses speech. It does not erase the project.
- **Retire.** “Drop that game” retires the game. “Forget the game” also removes linked records under the existing deletion rules. A delayed save, an old backup of a pending action or a second wake-up cannot revive it. Keep unrelated interests intact.
- **Inspect.** The Mac should show what Pip is working on, its last confirmed progress, and what it might try next. Let the owner correct, pause, resume, retire or forget a project using the existing controls. Keep progress separate from the seven-day record of diagnostic events. Projects grant no new permissions and never turn one reaction into a permanent personal rule.

**Why the existing code needs a closer look.** The [idea store](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/memory.py#L3040-L3105) already accepts a source event and an expiry. [Revisiting an idea](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/memory.py#L3123-L3173) can replace a later expiry with an earlier one and accepts expired rows. Reuse the [attempt checks for reminders](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/memory.py#L2853-L2910) where they fit. A project needs progress that can outlive the original thought, plus protection against late writes. Compare extending the existing records with a small linked progress record before adding a new service or tool.

## A week with one pet

The first test of the renovation is whether you would choose to keep Pip running on an ordinary workday. Use one identity across the following scenes. Change the names, phrasing and timing on the second run. These examples illustrate choices. The tests should catch a broken capability even when Pip has good reason to stay quiet.

| Moment | What you could experience | How to tell that it worked |
| --- | --- | --- |
| First start, camera off | Pip wakes up with familiar eyes. You type, tap or speak through an enabled mic. The model is still loading. | The face and controls respond locally. You can see which input is available. The first useful answer comes from the selected model. The pet never invents a camera view. |
| A quiet stretch | A playful character invents a game. A reflective one may return to a thought, notice something new or settle. | Run with no recent trigger. Separate a deliberate wait from no opportunity, a stopped loop, a failed inference or an output that never reached the speaker. |
| Mid-conversation | You pause mid-sentence, say “mm-hmm” and then correct the target while a lookup is running. | Preserve the first word of the correction. Distinguish echo, an acknowledgment and a change of intent. Never let a late result take the conversation back to the old target. |
| Two things happen at once | The station changes, you tap twice and a search finishes while you start speaking. | Let human speech through immediately. Keep each useful observation with its own age and source. After the interruption, let Pip decide what still deserves attention. No backlog of delayed announcements. |
| You need quiet | During a lively exchange you ask for five minutes of silence, then restart the Mac. | The remaining silence holds. At expiry there is no compulsory greeting or replay. A Focus signal alone leaves the character free to decide. |
| Tomorrow’s exam | You mention an exam, then five unrelated things, sleep the Mac and return tomorrow. | A relevant, permitted thought can survive. Pip may ask how it went, wait or let it go. “They postponed it” changes the context. “Remind me at four” is a separate commitment with its own lifecycle. |
| A week later | You return to the game, change character style or ask Pip to drop it. | Verify that a new variation can use the previous round. Keep unrelated commitments during a habit reset. A retired activity cannot resurface from a late callback. |

### Who decides what happens

| Decision | Owner and inputs | What the owner can change |
| --- | --- | --- |
| Whether to start, wait, investigate, ask, joke or react visually | Pip uses its character, fresh evidence, previous exchanges, current commitments and relevant habits. Time and inferred concentration provide context. | Edit the character, give feedback or reset habits. No universal script, speaking quota or required response to a sensor. |
| Which work can run while Pip listens | The existing Mac runtime tracks each turn, its tools, the active device and the selected model. Independent reads can overlap. Link effects to one current request. | Inspect the result, interrupt, change the target or cancel. A search can be reconsidered from fresh evidence. Earlier commands never resume by themselves. |
| Which signals deserve a new decision | Device code and the Mac distinguish packet retries, new user actions, stable scenes and real changes. Cheap local reactions can continue between model calls. | Disable optional constraints, inspect the reason for a missed action and try a different character with the same evidence. |
| Whether an action is allowed | The Mac applies user choices. The device enforces local faults and movement limits. Quiet, STOP, Mic, Camera and Motion keep their agreed meaning. | Camera and Mic choices persist independently. Motion requires a fresh tap after restart. Pickup requires a request. The model cannot grant itself access. |
| What carries into tomorrow | The existing Mac store keeps the pet’s identity, memories, ideas, explicit commitments and learned habits distinct. The seven-day diagnostic history contains brief reasons and results. | Correct an observation, change a reminder, dismiss a thought, reset a habit or forget linked information. An inferred personal fact or lasting rule needs confirmation. |

### Follow one choice across the system

**Example for the owner view.** Pip remembered a useful detail but interrupted at the wrong time. You say “Good catch, terrible timing.” The view should show what was current and what happened at each step. Use evidence and short reason labels. Keep private model reasoning and raw recordings out of the history.

| What you see | What the implementation must connect |
| --- | --- |
| A new sighting and a previous idea both pointed to the same subject. | Source event, pet, device session, observation age and permissions. A retry keeps the source ID. A deliberate second action gets its own ID. |
| Pip chose to speak after looking. The speaker stopped halfway. | Decision and behavior revision, individual tool call IDs, result, playback attempt and completion or interruption. Each retry or later outcome stays distinguishable. |
| You approved the subject and disliked the timing. | Attach feedback to the selected outcome. Keep the two judgments separate. Avoid learning from a failed speaker, lack of response or ambiguous wording. |
| You preview an adjustment, compare the old behavior and undo. | Replay a synthetic version using the same timing and evidence. Show the changed field, preserve all other settings, reject stale edits and verify undo after restart. |

### Reviewing a selected interaction

**Choose the interaction once.** In Pip’s history on the Mac, select “Good catch, terrible timing.” An assistant running entirely on the Mac can inspect the relevant retained details for that selection without asking you to pick each field. The goal is to tell whether Pip missed a cue, chose to interrupt, or delivered a reply after the right moment had passed.

**What the assistant can see.** Show the permitted context and memories Pip used, the settings in force then, the cue, decision, tool results and playback attempts. Show a short reason and the observed result. Label missing evidence as unknown. If the old settings are unavailable, keep today’s settings clearly separate. An excerpt must already be permitted and retained or supplied by the owner.

**Where the data stays.** Keep the review read-only and local, including model calls, tools, logs and telemetry. An app installed on the Mac may still use a remote model. If any part of the assistant could send data off the Mac, offer only an owner-reviewed fictional case with made-up content, event order, relative timing and tool outcomes. Never send the original or a paraphrase of private details. Nothing is shared automatically.

**How to limit access.** Reuse the [owner history command](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/cli.py#L322-L332) for selection. The [history endpoint](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/api_pet_routes.py#L297-L316) returns a list by time and count. Even a single latest result can change after selection. Use the [stored outcome ID](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/memory.py#L3276-L3300) with the pet ID. Return only the selected outcome and evidence it directly used. Other outcomes from the same turn stay out. The Mac keeps the operator credentials and database access.

**When access ends.** Recheck the selection before returning details, including after a slow read. Revoking the selection, forgetting the interaction or reaching the end of its retention period stops further access and clears temporary review data. Keep the seven-day history brief. This adds no permanent copy, transcript log, raw media or hidden model reasoning.

**What can change.** The assistant can propose a regression test or a settings change. Show the owner a comparison using fictional events, the exact edit and the option to undo. Apply it only on owner approval against the version reviewed. A later change to the profile requires a fresh preview.

**What makes the review useful.** Compare two incidents that both look like silence. In the first, Pip saw a person concentrating and chose to wait. In the second, it chose to speak and a transport error dropped the answer. Only the second is a delivery defect. Similarly, a speaker completion proves playback, while the user’s reaction is separate evidence.

<details>
<summary>Historical comparison at 353c5cb1</summary>

On December 27, 2026, the usual checkout was clean at [353c5cb1e](https://github.com/hungngodev/desk-robot-remix/commit/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6), matching the published `codex/brain-renovation` branch. [PR #2081](https://github.com/hungngodev/desk-robot-remix/pull/2081) targets `codex/initial-remix`. GitHub reported a merge conflict. [Compared with f19bb403f](https://github.com/hungngodev/desk-robot-remix/compare/f19bb403f5484b05ba328a25cd17a41a56e1f887...353c5cb1e6fddde6e2188c0adf4bc6d412215bd6), the renovation is 36 commits ahead and 39 behind. Both changed 35 of the same files. The local default branch still points at the common ancestor `7323a2e47`.

The [five workflow jobs](https://github.com/hungngodev/desk-robot-remix/actions/runs/52068712338) and [GitGuardian](https://github.com/hungngodev/desk-robot-remix/runs/160998288902) passed on the renovation revision. [Default branch CI](https://github.com/hungngodev/desk-robot-remix/actions/runs/52084597947) also passed separately. At that point the combined tree had yet to be built and tested. The findings below come from inspection. Keep #2081 open for the entire single-pet experience. A merge needs a separate decision.

**First end-to-end demonstration.** Ask Pip about your keys. Interrupt with “the red ones” while a lookup is pending. Watch the eyes turn to listening, hear the old audio stop and see Pip reject the late result. Resume a real request after restarting. Inspect the reason for each action in the Mac controls. This is the first proof that the pieces work together.

</details>

## In scope

- **Complete virtual pet on the Mac.** Include it in #2081. Let the owner talk, interrupt, show an object, watch the face, see simulated movement and give feedback before assembling any hardware. Use the production brain, model, memory and tools. Substitute only the device inputs and outputs.
- **One continuous identity.** Meeting Pip on the Mac begins your shared history. Connecting a physical body later keeps meaningful memories, inside jokes, relationships, learned habits and ongoing projects. [See the handoff examples](#what-stays-the-same-when-the-body-changes).
- **Conversation and initiative.** Follow a spoken correction across a camera lookup, memory search and pending reply. Let speech, touch, motion, surroundings, unfinished goals and original ideas prompt choices. Keep optional social restrictions off by default.
- **Long-term interests.** Pip can [develop its own projects](#interests-and-projects) across weeks. Preserve meaningful progress across restarts, give it room to change direction and let the owner retire a project.
- **One connected experience.** Follow a real voice turn into the same decision path as self-started activity. Coordinate listening eyes, expression, optional light and speech. Match a playback completion to the right reply and keep uncertain delivery visible.
- **Physical understanding.** Connect a stationary frame to pose and map evidence before requesting a closer look. Observe actual progress and reconsider if the target moves. Require a fresh Motion tap after restart. Preserve request-only pickup, STOP and local protection.
- **Memory and tuning.** Keep selective recall, reminders, private ideas and feedback on the Mac. Let the owner inspect and undo changes through the existing pet controls. Separate a poor decision from a failed tool or missed playback. Let a fully local assistant [inspect a selected interaction](#reviewing-a-selected-interaction) in detail. Keep other history private.
- **Reuse and cost.** Compare Gemini Live, OpenClaw, Hermes Agent, Microduck and Reachy Mini against the [current brain](BRAIN.md). Prefer maintained interfaces. Measure response delay, duplicate calls and tokens for the same scene. Preserve local operation and keep saved context off remote endpoints.
- **Integration.** Verify the reported checks and review newer PRs for fixes the renovation still needs. Keep software replay, real model behavior and physical commissioning distinct.

## Using the virtual pet

**Agreed experience.** You can talk through the Mac microphone, hear the answer through the speakers and watch the eyes react while a tool is busy. You can interrupt, give feedback, restart and continue with the same virtual pet. A virtual session must have no path to a physical motor.

**Proposed design.** Give the same pet two clearly labeled views. Keep its voice and character throughout. On a change of view, retire old camera requests and locations. Tell the owner which view supplied each observation.

| You say “Look closer at the red keys.” | What the pet can see and do |
| --- | --- |
| **Mac webcam** | Inspect a real frame and invite you to bring the keys closer if needed. Moving the simulated tracks cannot change the webcam viewpoint. A remembered location stays a past observation. |
| **Virtual desk** | Move the keys, cover them or put an obstacle in the way. Pip sees the desk from its own position. A turn changes its view. Frozen wheels leave it in place. The pet must reacquire the keys before claiming it reached them. |

**Keep one brain.** [Runtime creation](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/runtime.py#L88-L147) currently substitutes simulated vision, chat, speaker and scene together. Keep deterministic tests, but connect the interactive pet to the normal local model, speech service and tools. Evaluate the pinned Xiaozhi browser [microphone](https://github.com/xinnan-tech/xiaozhi-esp32-server/blob/d9c2e8c5d92627b670dec57d72a07a4226a410a3/main/digital-human/js/core/audio/recorder.js), [camera](https://github.com/xinnan-tech/xiaozhi-esp32-server/blob/d9c2e8c5d92627b670dec57d72a07a4226a410a3/main/digital-human/js/app.js#L190-L201) and [player](https://github.com/xinnan-tech/xiaozhi-esp32-server/blob/d9c2e8c5d92627b670dec57d72a07a4226a410a3/main/digital-human/js/core/audio/player.js) as local device adapters. Keep the browser free of model credentials and decision logic.

**Prove what changed.** The [current simulator](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/simulator.py#L125-L149) shifts image coordinates. Its [detector](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/simulator.py#L244-L283) gives red pixels the requested label. Show red tape beside blue keys to expose that shortcut. Use the same vision path as the pet and keep the known answer outside its inputs.

For movement, use the existing [navigation controller](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/src/desk_robot/controller.py#L2982-L3008) with a simulated position, heading and desk map. Derive the owner's overhead view, the pet's camera, floor support, range readings and progress from one world and clock. The pet sees only what its fixed camera and sensors could detect. Moving the spectator view or changing the eyes cannot reveal a hidden object. Simulate a wheel stall and verify the pet reports no progress. Separately exercise the physical camera timing checks with synthetic readings.

**One pet across devices.** Pair a body with the existing Mac profile. You should never need to export a personality, select memories to transfer or introduce yourself again. Keep device identity, calibration and live observations separate from the pet’s identity.

Use [isolated storage](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/config/simulation.toml#L1-L7) for automated rehearsal. Label virtual observations at capture. A simulated sighting cannot complete a real reminder or become a fact about the room. Save authentic feedback from the owner separately from scripted test rewards. Test switching devices twice, including a late reply from the first session, with one copy of each real reminder.

### What stays the same when the body changes

**Decision. Pip is the same individual throughout.** Keep everything meaningful from the time you spend together, subject to your existing memory choices, corrections and requests to forget. Preserve the relationship without archiving every interaction. The first day in a body can be the hundredth day of knowing you.

| What happened on the Mac | What Pip can remember later | What needs fresh evidence |
| --- | --- | --- |
| You nicknamed the blue block “the mayor” and invented a game with it. | The joke, who made it, which round you played and how Pip wanted to change the game. Pip can bring it up spontaneously. | Whether a blue block is on this desk, where it is and whether you mean that object now. |
| You said “Remind me when you see my red keys” while playing. | One real request, with the original wording or permitted summary, privacy scope and deadline. | A new qualifying observation in the intended setting. Neither a virtual key nor a cached real frame can fulfill the request. |
| You gave genuine feedback after a virtual round. | The correction and any permitted learning from your reaction. | A scripted test reward cannot teach a habit. A new microphone or speaker needs its own setup. |
| Pip was moving toward a target when you switched devices. | The unfinished goal and last verified result, with their source. | The new pose, surroundings, calibrated capabilities and current permission to move. Discard queued actions and require a fresh Motion tap. |
| You deleted a memory before pairing. | The deletion still applies. Unrelated projects and requests remain. | A late write from the old session must never restore the forgotten information. |

**Proposed design.** Reuse the [Mac database identity](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/memory.py#L1354-L1379) as the stable home of the pet. [Memory records](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/memory.py#L310-L328) and [recall results](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L573-L586) identify the witness. Knowing which pet saw something does not tell us whether it saw a rendered game or a real object. Preserve the source of each observation through summaries, searches, edits, project updates and tool results. Treat an unknown source as uncertain.

A single interaction can contain two truths. You really told Pip a joke, and the object in that joke existed only in the game. Keep the shared story. Treat its location as part of that virtual world. Mark automated tests separately at startup and isolate their writes entirely. A change of body expires the old session’s authority. It leaves the personal history intact.

```text
Speech, touch, current observations, unfinished goals
                       |
                       v
        One pet on the Mac  <---->  Private memory
                       |
            Choice and tool request
                       |
                       v
        Existing tool and device owners
                       |
            Active device session only
                       |
          +------------+-------------+
          |                          |
   Virtual desk or webcam     Physical boards later
   Local face and audio       Sense and WROOM
          |                          |
          +------------+-------------+
                       |
          Result tied to this session
                       |
            Reconsider, speak or wait
```

The two branches are alternatives. Only the selected session receives commands. A human interruption retires obsolete work even while a tool is running. Local STOP and motor protection work independently of the model.

## One interaction to prove before merge

Use a single robot ID, one local model and the normal voice service. Supply speech, images, sensor readings and faults at the device boundary. Let the running software determine the target, choose tools and produce the answer. Separate tests can force rare failure sequences.

| What happens at the desk | What to check in software |
| --- | --- |
| Pip notices keys beside the laptop. You tap it and ask where your keys are. | Connect the tap and question to this interaction. Distinguish a remembered location from a fresh sighting. No rule forces a greeting. |
| You interrupt with “The red ones” while Pip is looking or speaking. | Listening eyes respond promptly. Audio stops, the first words survive and the search changes to red keys. Release the old lookup late. It cannot speak, move the robot or overwrite the correction. |
| You ask Pip to look closer, then move the keys. | Try a fresh look from rest or request a suitable viewpoint. Never claim arrival from a dispatched job. Repeat with Motion off, lost localization and STOP. |
| You say “Remind me when you see them.” Pip spots the keys after a restart. | Keep the request until delivery, cancellation or its deadline. Interrupt playback or drop the connection. An uncertain send permits one discreet check-in without repeated announcements. |
| You explain what Pip got wrong. | Inspect the matching outcome, distinguish a timing problem from a wrong decision, try an edit and undo it. Forget the encounter and check that delayed work cannot restore it. |

</details>

<details>
<summary>Research comparisons, implementation options and evidence contracts</summary>

## Historical review of 488b60b6

Source review at [488b60b6](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/docs/BRAIN.md). The observations in the middle column are from reading the published source. The last column describes planned checks. No live pet or hardware trial is claimed here.

| Experience | What the source shows | Smallest useful replay |
| --- | --- | --- |
| One voice, one decision | [Configured Xiaozhi speech](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/server/install_overlay.py#L411-L435) calls the bridge. [Scheduled and observed events](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet.py#L5041-L5084) now reach the same brain entry point. | For configured, unconfigured and interrupted sessions, count accepted input events, tool effects and actual audio outputs. Fix duplication where it occurs. Skip a second dispatcher. |
| Initiative with the camera off | [Runtime startup](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/runtime.py#L476-L481) skips the normal listener for simulation. [Automatic hardware startup](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/runtime.py#L535-L568) checks a mapped device, vision setting and model. | [2.2–2.3](#22-make-virtual-devices-replaceable-at-runtime-creation) and [3.8](#38-use-the-same-decision-path-for-initiative). Start with no camera, then deny vision during a session. Compare typed conversation, touch, due ideas and local expressions separately. |
| A natural reply can disappear | The [model contract](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/speech_adapters.py#L442-L452) permits 400 characters. [Proactive screening](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_proactive.py#L497-L512) rejects anything above 280. | Give identical replies of 280, 281 and 400 characters with optional constraints off. Check what reaches the ear. Keep actual transport bounds explicit. A hidden style limit must not silently suppress a valid result. |
| A second tap may carry new meaning | A [three-second default](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet.py#L635-L649) feeds a [duplicate-event check](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet.py#L3129-L3178). Whether it affects the second tap depends on the event key and path. | Replay a duplicate packet, electrical bounce and two deliberate taps in the same interval. Count distinct user actions delivered to context, independently of how many replies Pip chooses. |
| Remember tomorrow | [Idea creation](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L1158-L1186) uses a [one-hour store default](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/memory.py#L3040-L3053). [Prompt selection](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L207-L230) takes five ideas without dates in [newest-first order](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/memory.py#L3107-L3121). | [4.9](#49-give-self-started-ideas-a-separate-life-cycle). Set tomorrow’s exam alongside six newer ideas, sleep overnight and change the exam date. Check whether the right thought remains available. No requirement to speak. |
| “No red keys here” | [The reminder matcher](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L2182-L2242) checks whether all query words occur in the cue. That test alone cannot prove a positive, current sighting. | Compare a disappearance, negation, old memory, similar keys, a synthetic frame and a fresh qualifying observation through the normal caller. Identify any filtering already done upstream. Only the last should fulfill the real request. |
| A reminder heard by the right person | [The speaker](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/speech_adapters.py#L923-L952) records the last confirmation. [Reminder delivery](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L2253-L2264) reads that shared result. | [3.6](#36-correlate-playback-with-its-own-utterance). Return the previous attempt’s completion during a retry on a new connection. Verify the exact playback and reminder IDs before calling it delivered. |
| Correct the right interaction | [The recorder](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L1255-L1279) omits the event ID required by [feedback](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/api_pet_routes.py#L318-L345). [A sent reply](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L2073-L2084) can receive a spoken label. | Use the live owner path with two effects in the same turn. Rate one after restart. Confirm the other stays unchanged, and interrupted output cannot count as a positive reaction. |
| Understand mixed feedback | [The feedback helper](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L1294-L1341) tests positive substrings first. “Not helpful” contains “helpful.” | Compare “helpful,” “not helpful,” “helpful but badly timed” and “thanks, but please stop.” Handle the explicit command immediately. Preserve uncertainty about any ambiguous preference. |
| Forget what the pet actually saved | [Creation paths](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L1131-L1186) omit the originating event in reminder and idea writes. [A deletion test](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/tests/test_single_pet_brain_e2e.py#L962-L990) supplies source links itself. | Create both through ordinary speech. Forget the source, apply required confirmation, restart and release a delayed result. Check related stores, live context and search, leaving unrelated requests intact. |
| Real visual grounding | [The simulator](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/simulator.py#L244-L283) gives red pixels the caller’s label. [A correction test](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/tests/test_single_pet_brain_e2e.py#L148-L165) scripts the revised target. | Show red tape and blue keys with no answer in the fixture. Try an actual correction through speech, then introduce red keys behind an obstacle. Require a fresh view before claiming arrival. |

**Tool inventory.** The [registry](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/proactive_brain.py#L63-L77) and [handlers](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L1244-L1252) list seven active tools. Exercise `look`, `inspect`, `recall`, `express`, `remind`, `idea` and `approach` through the same decision path.

## Reuse and response cost

### How to choose what to reuse

**Reuse is the default. Specific engines are still candidates.** Keep one robot repository, one personality and one coherent conversation. Keep private state and device access on the Mac. A working upstream example is the starting point for an experiment. A working interaction on this robot is the evidence for adoption.

1. **Start from the experience.** Describe what the person will notice. Reproduce it on the current branch and in a maintained upstream example. Search releases, resolved issues, failing cases and tests for improvements we may have missed. Include one useful behavior outside our original checklist when the research reveals one.
2. **Choose the smallest maintainable change.** Reuse a working project component first. For a gap, try an upstream package, supported protocol or service. Prefer an adapter the existing Mac app can manage. If that is too costly, adapt a small licensed module with attribution and its relevant tests. Use public research as a design reference where code is unavailable. Keep a fork only if its ongoing maintenance demonstrably costs less.
3. **Give new code a specific job.** Name the behavior missing from both existing implementations and explain why configuration or an adapter cannot supply it. Likely work here includes connecting a correction to a pending camera result, canceling an obsolete action, or coordinating a look with a spoken answer. Leave model training, speech transport and generic scheduling to proven components when they meet the need.
4. **Measure the improvement.** Replay identical inputs before and after. Compare responsiveness, missed words, useful recall, duplicate actions, context size, resource use and maintenance burden. A faster first word is a loss if the answer ignores a correction. Exercise offline recovery, privacy, Quiet, STOP and the relevant hardware boundary.
5. **Make the result easy to update.** In the existing decisions and dependency records, identify the version or commit, license and notices, interface, relevant upstream regression, robot-specific test, removed code, update procedure and last working revision. Retire the duplicate path after equivalent behavior and the intended improvement are demonstrated. Keep the prior revision recoverable in Git.

**Example reviewer question.** Can the pet respond to a new question while a lookup is still running, and can a maintainer upgrade the speech engine without rewriting memory or motor control? Show the replay and the affected interfaces. A second personality, transcript store or tool dispatcher would make that change harder.

Use this process for the virtual experience, firmware interfaces and builder tooling as well as the brain. Keep the comparison in the existing records. No separate framework or checklist file is required.

### Open-source replacement assessment

**Decision on scope.** Evaluate the whole system, test full conversation engines and reuse individual components when that is simpler. The owner wants one natural, editable pet. The following choices are proposals for the comparison. No new engine has been selected, installed or benchmarked.

**What already exists.** The first research tab covers selective memory and event handling. The second describes a split between native speech, a second grounded answer and simulated chat. The third adds context for social interaction. Keep its multi-pet work deferred. Here is where those questions meet the current code.

- [The Xiaozhi installer](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/server/install_overlay.py#L362-L379) already routes audio to an [optional MiniCPM-o adapter](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/server/overlay/desk_robot_native_omni.py#L1-L11). It expects the [vLLM-Omni duplex WebSocket](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/src/desk_robot/realtime_omni_protocol.py#L1-L11). A [different path for grounded replies](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/server/overlay/desk_robot_native_omni.py#L1722-L1732) sets aside the live audio while the same model answers a read-only tool request. [Simulation](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/src/desk_robot/runtime.py#L102-L144) replaces several services together. Verify what is reachable before writing another adapter.
- [The turn arbiter](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/src/desk_robot/brain_arbiter.py#L21), [camera scheduling](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/src/desk_robot/multimodal.py#L1-L8) and [curated memory](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/src/desk_robot/memory.py#L1098-L1110) already adapt ideas from Pipecat, LiveKit and Letta. A design influence is different from a packaged integration. Keep the simpler owner when a framework would duplicate it.

### One pet can talk while it investigates

Borrow [DeepMind’s Talker–Reasoner design](https://arxiv.org/abs/2410.08328) for separating the live conversation from slow work. [Qwen3-Omni’s Thinker–Talker](https://arxiv.org/abs/2509.17765) describes how a model understands inputs and generates speech. Either a single model or multiple models can serve the pet. Test the user experience before deciding how many to run.

| Source to reuse | Apply it to this pet | Proof before adoption |
| --- | --- | --- |
| [Reachy’s background tool manager](https://github.com/pollen-robotics/reachy_mini_conversation_app/blob/2679150eefca398121e6d8685977dd139aee73b0/src/reachy_mini_conversation_app/tools/background_tool_manager.py#L127-L254) and [parallel tool test](https://github.com/pollen-robotics/reachy_mini_conversation_app/blob/2679150eefca398121e6d8685977dd139aee73b0/tests/test_huggingface_realtime.py#L467-L525) | In 4.3, let the existing `AsyncToolScheduler` report progress and completion under the original turn. Let the pet keep listening during slow work. Avoid a second scheduler. | Delay the camera and return memory first, then reverse the order. The pet can acknowledge naturally or wait. It should give one coherent conclusion when both observations concern the same question. |
| [Reachy’s audio handling](https://github.com/pollen-robotics/reachy_mini_conversation_app/blob/2679150eefca398121e6d8685977dd139aee73b0/src/reachy_mini_conversation_app/huggingface_realtime.py#L1608-L1626) and [interruption tests](https://github.com/pollen-robotics/reachy_mini_conversation_app/blob/2679150eefca398121e6d8685977dd139aee73b0/tests/test_huggingface_realtime.py#L1333-L1418) | In 3.4–3.7, try lowering playback during possible speech and cancel on confirmation. Keep listening eyes responsive locally. STOP remains immediate. | Replay a bump followed by a real correction. Recover volume after the bump, keep the first corrected word and discard late audio from the abandoned response. The new answer must still play. |
| [OpenClaw scheduled work](https://github.com/openclaw/openclaw/blob/63fc8730b95ebd5292dfebf24c0c1fc1d0d2be9a/docs/automation/cron-jobs.md#L1-L18) | In 3.8 and 4.9, separate waking to reconsider an idea from deciding to speak. Reuse the pet’s existing activity loop and SQLite. The [older heartbeat guide](https://github.com/openclaw/openclaw/blob/63fc8730b95ebd5292dfebf24c0c1fc1d0d2be9a/docs/gateway/heartbeat.md) now describes migration. | After restart an unexpired idea can be reconsidered silently. A forgotten idea stays gone. A newly relevant observation can lead to a spontaneous remark when the character chooses. |

**Experiment for 7.3.** While the pet looks for keys, say “Actually the red ones” before the camera returns. Then change topics. Verify that it hears both turns, stays expressive, answers the new topic, and never treats old evidence as a new sighting. It may revisit the corrected goal later from fresh evidence. Explicit cancellation retires the goal. Use the same replay with one shared model and then separate conversation and planning models if the shared model stalls. Record time to stop audible speech, missing words, time to the next useful response, wrong claims, duplicated tool effects, tokens and peak memory. Keep the simplest configuration that sustains the interaction.

**Reuse terms.** [Reachy’s app](https://github.com/pollen-robotics/reachy_mini_conversation_app/blob/2679150eefca398121e6d8685977dd139aee73b0/LICENSE) and [Hugging Face’s speech engine](https://github.com/huggingface/speech-to-speech/blob/b36689b4ca0001ddd77228e2247d77a47800eed3/LICENSE) publish Apache-2.0 code. [OpenClaw](https://github.com/openclaw/openclaw/blob/63fc8730b95ebd5292dfebf24c0c1fc1d0d2be9a/LICENSE) uses MIT. Check the exact files, model weights, voice assets and notices separately before redistribution. Prefer a supported interface. If adapting source, retain provenance, notices and regression coverage in the existing project records.

### Watti ideas to try in the virtual pet

[Watti Studio](https://github.com/Nikolay-Tyulkin/Watti/blob/5c86c9fde764cf3f5a76494d021474a89533ba24/README.md#L58-L76) describes previewing poses and light on a shared timeline, then sending a whole scene for local playback. Its Raspberry Pi uses 25 Hz. Measure our own head’s timing before choosing a cadence. [The author’s release note](https://github.com/Nikolay-Tyulkin/Watti/blob/5c86c9fde764cf3f5a76494d021474a89533ba24/README.md#L89-L93) says source, protocol and license are pending. Treat the design as inspiration only. This proposal uses our own effects, test inputs and firmware. Reassess the upstream release if it becomes available.

**Try first — one reaction you can interrupt.** In the current virtual view, preview a glance toward the keys, a blink and an optional light fading as Pip settles. Give the owner play, pause and scrub controls over a synthetic replay. Show the trigger and the moment a correction changes the reaction. Preview must be side-effect free. Scrubbing never moves a motor, sends a tool call, opens the camera or writes a memory. Compare a lively and a calm style without changing what the pet observed.

| Experiment | Build on what exists | Test that decides whether to keep it |
| --- | --- | --- |
| Coordinated expression, steps 2.5 and 3.7 | Reuse `ExpressionStyle`, the head’s `FaceEyeAnimator` and the virtual clock. Start with one named cue and relative times. The brain chooses whether and how to react. The renderer handles each frame. Keep transient playback in memory. | Close the preview or disconnect the Mac after delivery. A brief visual cue can finish locally and settle. Interrupt midway and verify listening replaces it immediately. No stale resumption after reconnect. No queued movement or stored audio. |
| Awareness of the work area, steps 4.5 and 5.2 | Use camera-approved scene changes to offer a coarse point of interest. Try a glance toward a moving hand or object. Keep optical tracking, tool success and personal intent distinct. | Move a hand, then cast a shadow, hide the object and disable the camera. Inspect what the pet saw. A change alone cannot identify an object, assert user intent, turn the wheels or justify pickup. Judge relevance and distracting reactions over repeated scenes. |
| Quiet progress, steps 3.7 and 4.3 | Let the eyes and optional light reflect an actual pending search or timer. Keep fault and privacy indications visible. Use the same visual language without the accessory. | Delay, cancel and fail the search. Check that a success cue requires a current result, a private cue reveals no content, and the OLED alone remains understandable with Quiet active. |

**Scope.** Test a small preview in the existing app before considering a general editor. A lamp arm, depth sensor, LED ring, second renderer and Watti-specific protocol are outside this experiment. A camera-independent visual cue can finish locally. Any effect relying on current sensing must retire as soon as its permission or evidence expires.

### Which live engine should get the first trial?

| Path to compare | What is verified from public sources | Decision for this Mac |
| --- | --- | --- |
| Existing Xiaozhi, local model and Kokoro | [The current voice code](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/src/desk_robot/speech_adapters.py#L619) already integrates synthesis and head playback. | Record this baseline first. Retain its signed requests, permission checks and completion handling while comparing media engines. |
| [MiniCPM-o 4.5](https://huggingface.co/openbmb/MiniCPM-o-4_5) with [llama.cpp-omni](https://github.com/OpenBMB/llama.cpp-omni) | A 9B model with simultaneous audio, video and speech. The [Mac demo guide](https://github.com/OpenBMB/MiniCPM-o/blob/main/docs/minicpm_o4dot5_en.md) specifies M4 Max for full-duplex audiovisual use. | First native trial on the M1 Max with 64 GB. Run speech alone, then a changing scene. Check if useful video still leaves time for an interrupt and a local tool. Ollama model availability alone does not establish duplex support. |
| [Hugging Face speech-to-speech](https://github.com/huggingface/speech-to-speech/blob/b36689b4ca0001ddd77228e2247d77a47800eed3/README.md#L130-L161) | Its [Apple Silicon example](https://github.com/huggingface/speech-to-speech/blob/b36689b4ca0001ddd77228e2247d77a47800eed3/example_configs/mac.yaml) uses Silero, Parakeet, Qwen3.5-4B in MLX and Qwen3-TTS. This differs from the [Reachy walkthrough](https://huggingface.co/blog/local-reachy-mini-conversation) using Gemma. | First modular trial. Run the pinned Mac example separately with synthetic audio, then check the [interrupted tool tests](https://github.com/huggingface/speech-to-speech/blob/b36689b4ca0001ddd77228e2247d77a47800eed3/tests/openai_realtime/test_interrupted_tool_calls.py) against the pet’s real turn and playback interfaces. Test camera input separately. The speech example alone proves no vision capability. |
| [Pipecat](https://github.com/pipecat-ai/pipecat) with local services | [SmallWebRTC](https://docs.pipecat.ai/client/concepts/choosing-a-transport) connects a browser directly. [Smart Turn](https://docs.pipecat.ai/api-reference/server/utilities/turn-detection/smart-turn-overview), [Ollama](https://docs.pipecat.ai/server/services/llm/ollama) and [Kokoro](https://docs.pipecat.ai/server/services/tts/kokoro) are individually documented. | Compare browser media and end-of-turn detection if either remains a problem after the Mac trial. Keep the current speaker until a replacement demonstrates the same cancellation and drain behavior. An assembled speech pipeline and a native duplex model require separate evaluation. |
| [Sophon Realtime 32B](https://github.com/adventists-ai/sophon-realtime/blob/main/mac/README.md) | The Mac guide describes M1 support and tools. The [model card](https://huggingface.co/adventists-ai/Sophon-Realtime-32B-Flash-4bit-MLX) lists a different capability set. | Voice-only comparison if the first trials miss natural interruption. Keep vision external. Match code to weights and verify real tool calls, corrections and character context before adoption. |
| [Qwen3-Omni](https://github.com/QwenLM/Qwen3-Omni) | Its [audio function example](https://github.com/QwenLM/Qwen3-Omni/blob/main/cookbooks/audio_function_call.ipynb) extracts a tool call from supplied audio. The [memory table](https://github.com/QwenLM/Qwen3-Omni/blob/main/README.md?plain=1) estimates 78.85 GB for 15 seconds of video with the BF16 Instruct build. | Use the example to test arguments. Defer that full-precision build on this 64 GB Mac. Reconsider a documented smaller runtime only after checking that audio, vision and tools all survive quantization. A recorded clip does not prove live interruption. |

**The first compatibility test.** Compare [vLLM-Omni’s session protocol](https://github.com/vllm-project/vllm-omni/blob/main/docs/serving/realtime_duplex_api.md) with [llama.cpp-omni’s integration guide](https://github.com/OpenBMB/llama.cpp-omni#http-api--integration-guide). The former describes a duplex WebSocket. The latter documents HTTP calls and streamed events. Check the deployed versions for a shared interface before building a translation layer.

Use one synthetic utterance and a moving image to demonstrate admission, input rate, frame order, partial output, first playable audio, interruption, cancellation, reconnect and playback accounting. Ask a read-only tool a question whose answer is unknowable from the prompt. Change the answer between trials. Require one answer based on the actual result. Deliberately submit an obsolete result after the next question. It must never replace that answer.

### Visual editing, coordination and memory

| Option | Recommended role | Test that would justify using more of it |
| --- | --- | --- |
| [TEN and TMAN Designer](https://github.com/TEN-framework/ten-framework/blob/main/ai_agents/agents/examples/doodler/README.md#visual-graph-designer) | Use as the first visual graph candidate. The [sample setup](https://github.com/TEN-framework/ten-framework) lists cloud credentials. Check local transport and local services separately. | Connect a microphone, an interruption event and a read-only tool. Save, reload and review a minimal graph diff. Reject any deployment that needs vendor credentials for this local demonstration. |
| [Dograh](https://github.com/dograh-hq/dograh) | Compare its visual workflow editing, testing and MCP authoring against the effort of maintaining the existing operator UI. | Try an editable reminder scenario with synthetic data and inspect whether the graph stays useful when Pip improvises. Keep graph editing separate from the robot’s live permissions. |
| [LiveKit Agents](https://github.com/livekit/agents) | Compare [turn handling](https://docs.livekit.io/agents/logic/turns/) and media transport if the first pipeline cannot support a real requirement. | Demonstrate better recovery or device handoff that justifies operating another service. Do not run competing turn detectors or two independent speakers. |
| [Letta](https://github.com/letta-ai/letta) and [OpenClaw](https://docs.openclaw.ai/concepts/memory) | Borrow concise editable memory, selective reads, background reflection and reconsideration of due ideas. Keep SQLite as the pet’s durable record. | Compare useful recall, input tokens, operator correction, deletion across restarts and usefulness of a delayed idea. Reject a second hidden copy of personal data. |
| [Dify](https://github.com/langgenius/dify) and [Google ADK](https://github.com/google/adk-python) | Evaluate workflow design and tool tracing for offline exercises. Dify has [additional license conditions](https://github.com/langgenius/dify/blob/main/LICENSE). [Google CX Agent Studio](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio) uses ADK. | Replay a failed search across a restart with fewer custom steps and no new durable task or permission owner. Check terms for the intended distribution before reuse. |

**The owner’s experience.** In the existing Mac view, select an interaction and see what triggered it, which tool was requested, what actually happened and why audio played or stopped. Let the owner edit character, reset a habit, correct memory, pause a reminder or undo a change through the current pet API. Keep [the offline architecture map](brain-map.html) free of live credentials and personal history. A visual editor can wire devices or set up tests. Pip can still improvise, change its mind or stay quiet.

### Comparison and selection in step 1.2

1. Before any dependency change, record versions, licenses, exact model format, required services, storage, update method, and what code each option could retire. Read the three source tabs and log each citation checked or inaccessible. This comparison covers the named projects only.
2. During implementation, run the upstream demonstrations in isolation with synthetic inputs. For each viable path use the same M1 Max, model settings where comparable, scene, question, interruption, security boundary and test observer. Keep one default. Never change providers behind the owner’s back.
3. Use the stimuli in S02, S03, S06 and S08 for early manual comparisons. Leave cases needing the integrated replay runner for phase 7. Compare “mm-hmm” with a correction, move an object while Pip talks, delay a lookup, lose playback and reconnect. Measure the audio sink, effective frame age, missed words, false interruptions, duplicate effects, peak memory, sustained latency and tokens. Replay once without network access after asset setup.
4. Compare maintenance cost including dependencies, new adapters, processes, license obligations, tests and removed code. If only a single component improves the experience, take only that component. If the current implementation wins, keep it. Record why in the existing decisions document.
5. Carry the selected interface into 2.2, 2.6, 3.2, 3.4–3.6 and 4.3. Repeat the full evaluation in 7.3–7.4. Keep [Gemini Live](https://ai.google.dev/gemini-api/docs/live-api) as a behavior reference. Reconsider [MiniCPM-o 5.5](https://github.com/OpenBMB/MiniCPM-o) when reproducible local weights and code are available.

### Reuse targets for the existing stack

- **Conversation.** Compare [Gemini Live interruption handling](https://ai.google.dev/gemini-api/docs/live-guide) and [Reachy Mini listening](https://github.com/pollen-robotics/reachy_mini_conversation_app/pull/569). React visually on a possible sound, distinguish speech from echo or a bump, then retire obsolete audio and tool results on confirmed interruption.
- **Initiative and memory.** Adapt [OpenClaw's scheduled checks](https://github.com/openclaw/openclaw/blob/63fc8730b95ebd5292dfebf24c0c1fc1d0d2be9a/docs/automation/cron-jobs.md) and [selective memory reads](https://docs.openclaw.ai/concepts/memory) using the existing activity loop and SQLite. A due idea can prompt reconsideration without obliging Pip to speak.
- **Token use.** Compare [Hermes prompt assembly](https://github.com/NousResearch/hermes-agent/blob/10279f552170cf0e0b69d5f3322c8c240701d009/apps/docs/content/en/developer-guide/prompt-assembly.md#L27-L44) with the [current prompt and tool definitions](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/src/desk_robot/speech_adapters.py#L310-L396). Try sending each tool definition once and retaining useful evidence from prior reads. Measure input tokens, time to first reply, repeated calls and answer accuracy on identical scenes.
- **Expression.** Adapt [Microduck's resting gaze](https://github.com/pollen-robotics/microduck/blob/daf2a9533ef4165a83525c5e8b7a7f31cba5de3e/robotd/src/idle_head.rs#L368-L486) to the existing OLED eyes. Let the head animate locally without a model call for each glance. Keep the optional light distinct from privacy and fault indicators.

## Contracts to preserve

### Tools must do what their descriptions promise

The [brain tools](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/proactive_brain.py), [Xiaozhi server plugins](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/server/overlay/desk_robot_tools.py) and [device MCP tools](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/firmware/head/overlay/robot_bridge.cc#L1696-L1736) have different callers. Keep those boundaries. For each externally callable operation, trace the published input, handler, result shape, permission, timeout and effect to its consumer. Reuse the existing definitions to drive tests and help text.

| Brain tool | Positive case | Failure or cancellation case |
| --- | --- | --- |
| `look` | Return a current observation with its source. | Disable the camera during capture. Stale image data cannot become a new sighting. |
| [`inspect`](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L849-L890) | Read permitted status, accessory or pickup evidence. Answer “Did you actually pick it up?” from the current job and sensors. | Read while the head is offline, the fuel observation is stale, or a new turn supersedes the request. Report uncertainty. A status lookup must have zero actuator effects. |
| `recall` | Retrieve an earlier, permitted episode for the right pet and time. | Change permissions during a read. Do not expose the result, including in the next request. |
| `express` | Show the selected expression on the virtual face and match the head command. | Interrupt speech. A delayed mood cannot displace listening or privacy indicators. |
| `remind` | Save, inspect, edit, trigger and cancel a request exactly once. | Verify scope on disk, after restart and at delivery. The [current creation call](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L1131-L1141) echoes scope without passing it into storage. |
| `idea` | Save or revisit a passing thought. Verify that a project can build on it and retain progress after the thought expires. | A malformed operation cannot save an utterance by default. A different pet or a stale revision cannot edit or revive a project. |
| `approach` | Respect the advertised step budget through the existing motion owner. | [The schema](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/proactive_brain.py#L249-L263) offers 1–12 steps, but [the handler](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/pet_brain.py#L1188-L1241) does not pass that limit on. Test one step, the maximum, out-of-range requests and STOP. Never treat a proposed or queued job as arrival. |

[Argument decoding](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/src/desk_robot/speech_adapters.py#L305-L346) now rejects malformed nonempty JSON, duplicate keys and nonfinite numbers during string decoding. Missing, empty and null arguments can still become an empty object. Verify each operation’s required fields before dispatch. Test both object and string inputs, intentionally empty status requests, unsupported operations, invalid types and repeated call IDs. No invalid request may create an idea or a reminder from the surrounding utterance.

The existing [MCP test](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/tests/test_integration_contracts.py#L661-L680) inspects source. Add a virtual device session that exercises initialization, discovery and calls through the real protocol adapters. Compare the advertised tools with observed responses. Test both status tools, wrong identity, invalid credentials, disconnect, timeout, cancellation, mismatched IDs and an old response after reconnect. Keep direct bench motion out of the regular tool list. STOP must still cancel an in-flight host job.

### Memory, feedback and character

Keep the character editable. Let personality, recent events, deliberate requests, habits and unfinished goals shape each decision. Give Pip opportunities to initiate something new, listen, ask for evidence, try another tool, delay or do nothing. Check those possibilities across contrasting characters. Do not score a single personality or scripted phrase as correct.

- Carry the source ID from native speech and self-started turns through storage, reminders, ideas, outcomes and the operator view. Retry the same event through both voice paths, cancel it, then restart. Expect one outcome and no extra reminder.
- Retain brief reasons and outcomes for seven days. Keep real requests separate. Store no raw media by default. Prove a short-lived suggestion can expire without removing a real request. Test a due reminder during an outage and reconsider it once the selected model returns.
- Test private and ordinary requests, an ambiguous sighting, uncertain playback and an explicit correction. One uncertain delivery may lead to one discreet check-in. Verify that memory lookup stays local across subsequent provider calls.
- Use the real forget operation. Verify removal from stored episodes, search results, derived suggestions, linked requests, habits and pending callbacks. Keep unrelated memories intact. Preserve the existing confirmation rules for deletion that also affects older requests.

### Physical interfaces that software can test now

1. **Check the design data.** Extend [the existing part record](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/docs/hardware/full-feature-plan.json) only where facts are missing. For each installed part, connect its exact board variant and sourced limits to the harness, connector orientation, voltage rail, logic levels, ground, pull-ups, reset state, bus address, pin and owning driver. Unknown values remain visible. An unverified board variant cannot inherit a different carrier’s rating.
2. **Make bad designs fail in tests.** Reuse the pin ownership, I²C address and integration tests. Inject a pin collision, swapped serial direction, duplicate address on one lane, incompatible voltage, missing bias and overloaded rail. Show the exact conflicting fields and sources. Check normal and peak loads, including the speaker, servos and motors together. Separate a paper calculation from a measured voltage.
3. **Repair verified documentation drift.** [Wiring](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/docs/hardware/wiring.md#L17) names `esp32_stepper` as default. [PlatformIO](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/firmware/body/platformio.ini#L3) selects `esp32_full`. [The serial guide](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/docs/hardware/wiring.md#L498) says 1536 and 1664 bytes. [Body capacity](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/firmware/body/lib/BodyControl/BodyControl.h#L25) is 1904, [Sense](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/firmware/head/overlay/robot_bridge.cc#L41) and [USB](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/src/desk_robot/body_setup.py#L16) use 1920. Check full-width counters, delimiters, the last legal message and one byte over. A partial reply must never look healthy.
4. **Test real movement logic without power.** [Issue #1407](https://github.com/hungngodev/desk-robot-remix/issues/1407) identifies code omitted by cutoff build switches. Exercise real step sequences and duty updates against simulated outputs without changing physical qualification. Trace the selected stepper design first. Verify no output on faults and safe loss of heartbeat. Keep [#1137](https://github.com/hungngodev/desk-robot-remix/issues/1137) specific to the alternative DC setup. Do not turn on a qualification flag to make a test pass.
5. **Connect devices to behavior.** Cover all eight ranging lanes, isolation, IMU, bumpers, encoders, touch, gesture, optional sensors, camera, mic, speaker, face, jaw, lift, power, dock and station. Per device, verify discovery, units, timestamps, fresh input, a visible effect, bad input and recovery. Inject wheel slip, cliff, pickup, bus loss, stale pose, low energy and dock cue loss while a job is active. Confirm the body stops locally. Optional sensor loss must preserve unrelated abilities.
6. **Verify the instructions.** [The code README](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/README.md#L15-L47) still references deleted build and verification guides, `procurement_release.py` and `emit_wiring_manifest.py`. Reconcile these with the current handbook. Keep needed checks in their existing owners. Walk every setup command and relative link from a clean checkout. Keep the existing hardware and purchasing holds distinct from software readiness.

## How to know the software is ready

Provide one documented launch for the interactive Mac pet and one repeatable command for a headless run with no robot, camera, mic, credentials or paid services. Extend [the existing verification runner](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/scripts/verify_system.py#L27-L93) instead of building another test launcher. Make missing prerequisites and skipped cases explicit. Keep generated logs and reports outside the tracked tree.

- **Every change.** Start from the locked Python 3.11 environment in `code/`. Run the changed tests and adjacent cases with controlled time, then lint the affected paths and check all imports. Use fresh temporary storage. Show the failing example before the repair and the same example passing afterward.
- **Integrated build.** Run Python and head host tests, Mac conversation and memory checks, body sanitizer tests, WROOM and Sense builds, room station and dock checks. Compare [CI](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/.github/workflows/host-verification.yml) with the local runner. In particular account for the local `esp32dev` and dock 02–05 targets. Record the exact coverage of each environment.
- **Real local model.** Repeat the same cases with unscripted prompts, genuine tool choices and the normal speech service. Measure interruption to silence, time to listening eyes, first audible response, useful completion, tokens, repeat calls and incorrect claims. Record the model, machine and spread across repeated trials. Compare with the same baseline. Keep subjective judgments separate from reproducible failures.
- **Handoff.** Show the final commit, commands, inputs, test counts, skips with reasons, failed observations and links to evidence. Label results as simulated, compiled, observed with a local model, or measured on an assembled unit. Recheck the default branch and all checks on the proposed result before asking for a merge decision.

### First checks to reproduce after integration

These are planned commands for the combined revision. Run from `code/` after checking out the pinned dependencies. The focused tests are a starting sample. They do not yet demonstrate a live conversation.

```sh
uv sync --extra dev --python 3.11 --locked
uv run --no-sync ruff check --no-cache --select F401,F821 laptop/src
uv run --no-sync pytest -q -ra tests/test_voice_memory_reuse.py tests/test_brain_memory_retrieval.py tests/test_brain_core_memory.py
uv run --no-sync pytest -q -ra tests/test_streamed_ollama.py tests/test_server_bridge.py tests/test_native_omni_xiaozhi.py
uv run --no-sync pytest -q -ra tests/test_single_pet_brain_e2e.py tests/test_pet_self_tuning_cli.py tests/test_simulator.py
uv run --no-sync pytest -q -ra tests/test_integration_contracts.py tests/test_body_pinmux_compile.py tests/test_i2c_address_domains.py
```

After the focused checks, run the full workflow with its pinned tools. Use `scripts/verify_system.py --suite all` through the locked Python environment with a fresh report path for each run. The current runner covers builds and tests. Add the interactive launch and repeatable whole-session checks to the existing CLI and verification flow. Keep the CLI’s `pet turn` as a diagnostic, since it bypasses microphone capture and cannot prove interruption or playback.

</details>

## Implementation and testing roadmap

**How to resume.** The eight delivery phases above describe product outcomes. The seven groups below index the original 65 engineering steps by technical area. A group may contribute to several delivery phases. Read only the group and dependencies involved in the next decision. Preserve the original step IDs in issue updates.

[1. Verify the merged changes](#phase-1-verify-the-merged-changes) · [2. Launch one virtual pet](#phase-2-launch-one-virtual-pet) · [3. Connect voice and initiative](#phase-3-connect-voice-and-initiative) · [4. Complete tools and memory](#phase-4-complete-tools-and-memory) · [5. Give Pip a changing desk](#phase-5-give-pip-a-changing-desk) · [6. Verify the device interfaces](#phase-6-verify-the-device-interfaces) · [7. Reproduce the complete experience](#phase-7-reproduce-the-complete-experience)

Use the [delivery sequence](#delivery-sequence) to schedule work and the **After** lines to check prerequisites. Compare every proposed step with its already verified portion before assigning more work.

**Workflow.** Use one integration owner. Keep the reviewed candidate separate until publication. Reviewers can check completed changes independently. Before each change, refresh the affected source and callers. Reproduce the failure on the current revision, add the smallest missing example, change the responsible code and repeat both the new case and neighboring tests. Preserve a passing example beside each failure case. If the behavior already passes through the real entry point, record the evidence and skip the patch.

A step can share a commit with its inseparable producer or consumer. Keep unrelated cleanup separate. Remove superseded branches, duplicate validation and obsolete narration only after covering their distinct behavior. Avoid new feature unlocks. Leave physical interlocks, consent and STOP with their current owners.

**Read the test commands as starting points.** Run from `code/` after locked setup. Each command selects test files that exist at the reviewed PR head. Extend them with the stated scenario before crediting it. A green file by itself does not mean the new case ran. Source paths are relative to the repository root. File moves after integration require a caller search and an updated command.

**Checkpoint.** Record the task ID, source and candidate SHA, affected behavior, reproduction, changed paths, commands, results, skips and remaining dependency. Keep these results with the build evidence. Avoid a permanent directory of task cards or logs. A blocked item does not prevent work whose prerequisites have passed.

### What can start independently

- After 1.7, review electrical and documentation consistency in 6.1 while building the safe virtual launch in 2.1.
- After 2.2, use recorded inputs and a controlled clock to work on the desk in 5.1 without waiting for the local speech service.
- After 3.1, trace the tools in 4.1 while the microphone path is being checked. Change shared code one owner at a time.
- If a model or device is unavailable, finish deterministic tests, protocol work and builds first. Mark the real-model or physical observation as outstanding. Do not replace it with a guessed result.

### Examples of a valid checkpoint

| Case | Evidence to keep | What it establishes |
| --- | --- | --- |
| Duplicate voice request | Two deliveries with one event ID, a single stored intent and one acceptance response | A retry cannot duplicate a reminder. |
| Interrupted reply | Relative timestamps, old and new turn IDs, stop acknowledgment and last drained audio sequence | Obsolete audio retired and the replacement became current. |
| Virtual arrival | Start pose, current origin, two fresh observations, number of pulses and reacquired target | The simulated agent reached a visible target under the stated conditions. |
| Physical assembly | Actual unit and part IDs, instrument, reading and pass criterion, recorded only after measurement | A result for that assembly only. |

### Phase 1. Verify the merged changes

**Demonstrate before leaving this phase.** Both parents’ useful changes survive a clean rebuild. Newer PRs each have a disposition and a regression case.

<details>
<summary>Open 7 steps, dependencies and test commands</summary>

#### 1.1 Pin both parents and reproduce the starting state

**Start here** · **Source** `AGENTS.md`, `.github/workflows/host-verification.yml`, `code/upstream-lock.json`

Record the two remote SHAs, common ancestor, clean or dirty state, current reviews, pinned checkouts and tool versions. Check for concurrent edits. When the default branch is already an ancestor, start with a clean checkout of the remote PR head. Replay disputed cases there and compare against the parent only when needed. For genuinely divergent revisions, run common tests on each before integrating on the existing branch.

**Verify.** Record the old failure or pass for each disputed case. An unavailable fixture counts as missing coverage. Try the upstream restore in a disposable path containing spaces and Unicode to retain #2116.

```sh
uv run --no-sync pytest -q -ra tests/test_ci_upstream_fixture.py \
  tests/test_ci_collection_scope.py \
  tests/test_restore_upstreams.py
```

#### 1.2 Choose reuse boundaries before adding packages

**After** [1.1](#11-pin-both-parents-and-reproduce-the-starting-state) · **Source** `code/upstream-lock.json`, `code/pyproject.toml`, `code/laptop/server/install_overlay.py`, `docs/DECISIONS.md`

Apply [the reuse decision](#how-to-choose-what-to-reuse) to each capability. Distinguish a dependency we run, code we adapt with attribution, a pattern we borrow and a benchmark we only compare against. Before coding, review all three tabs of the owner’s private research document and check each accessible citation, including ideas that may be skipped. For each candidate record the existing function it replaces, supported interface, license, attribution, resources, update method and a test. Record inaccessible citations. Prefer a supported adapter to a fork. Keep the source document private. Only publish public upstream references or permitted summaries.

**Verify.** Use the [engine and component comparison](#open-source-replacement-assessment) and [concurrent conversation cases](#one-pet-can-talk-while-it-investigates). Exercise the pinned upstream in a disposable checkout with no hand edits. Compare the smallest reuse option to the current path using the same inputs. Reject a dependency that requires a second memory owner, paid network, extra credentials or a permanent unmaintained patch.

```sh
uv run --no-sync pytest -q -ra tests/test_upstream_brain_contracts.py \
  tests/test_upstream_license_notice_integrity.py \
  tests/test_server_overlay_inventory.py
```

#### 1.3 Preserve both sides of memory creation and recall

**After** [1.2](#12-choose-reuse-boundaries-before-adding-packages) · **Source** `code/laptop/src/desk_robot/memory.py`, `code/laptop/src/desk_robot/api_memory_routes.py`, `code/laptop/src/desk_robot/proactive_brain.py`

Resolve the competing SQLite insert, placeholder count, row decoding, schema creation and migrations together. Carry the speaker, date and query result through all callers. Keep the edited sound label from #2121 and the earlier recall fixes.

**Verify.** Start empty and from separate fixtures made against each parent. Insert, retry, reopen and recall identical phrases from two turns. The current voice turn stays out, the earlier episode stays searchable and only legitimate accesses affect its score. Refuse a missing or broken store during normal use.

```sh
uv run --no-sync pytest -q -ra tests/test_voice_memory_reuse.py \
  tests/test_brain_memory_retrieval.py \
  tests/test_api_memory_routes.py \
  tests/test_voice_context_route_refactor.py
```

#### 1.4 Keep one response reader and one error vocabulary

**After** [1.2](#12-choose-reuse-boundaries-before-adding-packages) · **Source** `code/laptop/src/desk_robot/speech_adapters.py`, `code/laptop/src/desk_robot/api_readonly_planner.py`, `code/laptop/src/desk_robot/streamed_ollama.py`, `code/laptop/src/desk_robot/multimodal.py`

Adapt #2112 and #2115 at the shared response boundary before text conversion. Preserve both supported local formats, the configured endpoint and privacy filtering. Keep partial speech marked as an excerpt under #2117.

**Verify.** Distinguish silence from malformed success, empty content, punctuation, invalid tool data and an error after the first chunk. No failed reply can append a complete answer, start motion or become a successful outcome. A later valid reply works.

```sh
uv run --no-sync pytest -q -ra tests/test_ollama_transport_faults.py \
  tests/test_streamed_ollama.py \
  tests/test_multimodal_api.py \
  tests/test_api_readonly_context_split.py
```

#### 1.5 Reconcile speech, consent and context callers

**After** [1.3](#13-preserve-both-sides-of-memory-creation-and-recall), [1.4](#14-keep-one-response-reader-and-one-error-vocabulary) · **Source** `code/laptop/src/desk_robot/pet.py`, `code/laptop/src/desk_robot/conversation.py`, `code/laptop/src/desk_robot/brain_context.py`, `code/laptop/src/desk_robot/api_native_omni_routes.py`, `code/laptop/server/overlay/desk_robot_native_omni.py`, `code/laptop/server/overlay/desk_robot_voice_intents.py`

Merge the import and caller changes with the current per-pet owners. Preserve Quiet, cut-in priority, observation freshness, complete questions, actor labels and whole sensor values. Sweep every consumer of the changed types, including test doubles.

**Verify.** Cancel a memory read during an answer. Interrupt and reconnect. Verify that the old worker is still counted until done, the new answer owns the session, the prior text stays partial and no revoked context returns.

```sh
uv run --no-sync pytest -q -ra tests/test_brain_context.py \
  tests/test_native_omni_xiaozhi.py \
  tests/test_proactive_consent_contracts.py \
  tests/test_runtime_voice_priority.py
```

#### 1.6 Restore launch and verification behavior

**After** [1.2](#12-choose-reuse-boundaries-before-adding-packages) · **Source** `code/laptop/server/run_server.py`, `code/laptop/src/desk_robot/cli.py`, `code/scripts/verify_system.py`, `code/scripts/verify_room_station_dependencies.py`

Preserve multiline characters in the voice launcher (#2119), strict port validation and profile-specific dependency diagnostics (#2120). Keep the room profile split and atomic publication of reports (#2118).

**Verify.** Start from an example persona with two paragraphs. Reject an invalid port before binding. Omit one dependency and check the affected profile name. Simulate an interrupted report write. The final report must be whole or absent.

```sh
uv run --no-sync pytest -q -ra tests/test_server_launcher_config_errors.py \
  tests/test_verification_report_paths.py \
  tests/test_verify_system.py \
  tests/test_room_station_dependency_lock.py
```

#### 1.7 Prove the combined baseline

**After** [1.5](#15-reconcile-speech-consent-and-context-callers), [1.6](#16-restore-launch-and-verification-behavior) · **Source** `code/laptop/src/desk_robot/runtime.py`, `code/laptop/src/desk_robot/controller.py`, `code/laptop/src/desk_robot/api.py`, `.github/workflows/host-verification.yml`

Review the complete combined diff, including renamed modules, removed imports, hidden files, configs and documentation. Check pending PR scenarios against the combined behavior. Keep the regression along with each ported fix. Record exceptions before starting new features.

**Verify.** No unresolved conflict markers or orphaned call sites. Reproduce a clean startup and shutdown, refused motion and a permitted simulated operation. Compare lint and test outcomes with both original revisions. Record one integrated commit and its checks.

```sh
uv run --no-sync pytest -q -ra tests/test_wave2_runtime_and_api.py \
  tests/test_integration_contracts.py \
  tests/test_control.py \
  tests/test_host_lifecycle_smoke.py
```

</details>

### Phase 2. Launch one virtual pet

**Demonstrate before leaving this phase.** One command opens the local pet, a typed question produces a visible outcome and stopping the app releases its resources.

<details>
<summary>Open 7 steps, dependencies and test commands</summary>

#### 2.1 Create an isolated one-pet profile

**After** [1.7](#17-prove-the-combined-baseline) · **Source** `code/laptop/src/desk_robot/config.py`, `code/laptop/src/desk_robot/cli.py`, `code/config/simulation.toml`

Add one explicit interactive preset that uses the same pet ID before and after pairing. Use robot-01 as the example. Preserve two-pet fixtures for existing tests. Keep motion off at launch. A matching name alone must never merge two profiles. Separate the real pet’s private local profile, the virtual world’s state and temporary replay data. Apply the implicit-directory fix from #2133 only if still needed.

**Verify.** Start twice without a memory path, then with an explicit temporary path. Only the intended profile changes. Replaying synthetic encounters leaves the owner’s files untouched. Keep real credentials and hardware destinations out of this preset.

```sh
uv run --no-sync pytest -q -ra tests/test_config_contracts.py \
  tests/test_config_validation.py \
  tests/test_cli_onboarding.py
```

#### 2.2 Make virtual devices replaceable at runtime creation

**After** [2.1](#21-create-an-isolated-one-pet-profile) · **Source** `code/laptop/src/desk_robot/runtime.py`, `code/laptop/src/desk_robot/simulator.py`, `code/laptop/src/desk_robot/transport.py`, `code/laptop/src/desk_robot/speech_adapters.py`

Separate head selection from chat, vision, audio and memory selection in Runtime. Keep the offline fixture model available to tests. For interactive use, attach the virtual head to the actual local model and speech services. Exercise the existing coordinator and store.

**Verify.** Instrument outbound connections. Allow configured local services only. A hardware URL, serial port or mistaken physical head cannot receive even an initial status or motion command. Prove this with an attempted drive against a test spy.

```sh
uv run --no-sync pytest -q -ra tests/test_runtime_transport_contracts.py \
  tests/test_simulator_contracts.py \
  tests/test_host_hardware_transport_smoke.py
```

#### 2.3 Start and stop one live pet

**After** [2.2](#22-make-virtual-devices-replaceable-at-runtime-creation) · **Source** `code/laptop/src/desk_robot/runtime.py`, `code/laptop/src/desk_robot/api_lifecycle.py`, `code/laptop/src/desk_robot/pet.py`, `code/laptop/src/desk_robot/live_voice_events.py`

Replace the simulation startup early return with an explicit virtual lifecycle. Start its event listener and pet loop once after their inputs are ready. Allow typed interaction and local face animation during speech or vision outages. Shut down tasks, sockets and writers in order.

**Verify.** Start twice, pause during startup, close mid-turn, reconnect and start again. Check for exactly one listener, one pet loop, one active output and no surviving writer. An obsolete pause must report a conflict under #2130.

```sh
uv run --no-sync pytest -q -ra tests/test_api_lifecycle_owner.py \
  tests/test_api_lifespan_cancellation.py \
  tests/test_runtime_room_shutdown.py \
  tests/test_live_voice_shutdown.py
```

#### 2.4 Walk one real text turn end to end

**After** [2.3](#23-start-and-stop-one-live-pet) · **Source** `code/laptop/src/desk_robot/cli.py`, `code/laptop/src/desk_robot/api_pet_routes.py`, `code/laptop/src/desk_robot/pet.py`, `code/laptop/src/desk_robot/pet_brain.py`

Run the existing pet turn operation through its authenticated route into run_brain_turn, using the running app. Verify the event identifier, active target, chosen action, tool results and outcome by reading them back. No direct run_turn stub or supplied target in the acceptance case.

**Verify.** Ask where the keys are, follow with “the red ones” and then ask about something unrelated. Resolve the pronoun only for the relevant turn. Retry the first event once. Expect one history entry and no duplicate effects.

```sh
uv run --no-sync pytest -q -ra tests/test_pet_self_tuning_cli.py \
  tests/test_cli_live.py \
  tests/test_single_pet_brain_e2e.py
```

#### 2.5 Show the face and separate owner controls

**After** [2.4](#24-walk-one-real-text-turn-end-to-end) · **Source** `code/laptop/src/desk_robot/api.py`, `code/laptop/src/desk_robot/api_ingress.py`, `code/laptop/src/desk_robot/api_pet_routes.py`, `code/laptop/src/desk_robot/simulator.py`, `code/laptop/src/desk_robot/expression_policy.py`

Serve a small local view from the Mac app. Show the face, text input, input source, live permissions, job state and STOP. Reuse existing operator routes. If a live socket is used, scope the session and validate the client separately. Keep operator tokens out of the browser and model.

**Verify.** Open the page twice. Never create a second pet. Try an expired session and a different origin. Verify refusal without effects. Confirm that Motion resets on restart and the owner can independently change Mic and Camera with accurate indicators.

```sh
uv run --no-sync pytest -q -ra tests/test_api_ingress.py \
  tests/test_api_contracts.py \
  tests/test_expression_policy.py \
  tests/test_device_camera_permission.py
```

#### 2.6 Connect live sound and webcam inputs

**After** [2.5](#25-show-the-face-and-separate-owner-controls) · **Source** `code/laptop/src/desk_robot/speech_adapters.py`, `code/laptop/src/desk_robot/live_voice_events.py`, `code/laptop/src/desk_robot/multimodal.py`, `code/laptop/src/desk_robot/runtime.py`

Use [V01–V04](#who-processes-each-stream) for shared capture, sample timing and media selection.

Evaluate the pinned Xiaozhi capture and player modules first. Send accepted input into the same Mac routes used by the pet. Clearly distinguish live webcam evidence from rendered frames. Validate actual image format and sample rates at the adapters.

**Verify.** Deny the microphone, unplug the camera, configure a blank vision model (#2132) and switch sources mid-frame. Each failure disables only the missing capability. The camera indicator follows capture. A delayed webcam result cannot locate an object on the virtual desk.

```sh
uv run --no-sync pytest -q -ra tests/test_multimodal_api.py \
  tests/test_device_camera_permission.py \
  tests/test_audio_observation_boundaries.py
```

#### 2.7 Offer one local launch and a clean shutdown

**After** [2.6](#26-connect-live-sound-and-webcam-inputs) · **Source** `code/laptop/src/desk_robot/cli.py`, `code/laptop/src/desk_robot/api.py`, `code/laptop/src/desk_robot/runtime.py`, `code/laptop/server/run_server.py`, `code/README.md`

Extend the current CLI so one owner command selects the profile, checks pinned speech dependencies and model readiness, starts only missing app-owned services, opens the local view and reports an actionable error. Avoid a second launcher or background supervisor.

**Verify.** Try a fresh checkout, another app occupying the port, an already running model, an unavailable speech service and a normal exit. Only processes started for this session stop. No network fallback, traceback for expected refusals (#2128), hidden payment or hardware step.

```sh
uv run --no-sync pytest -q -ra tests/test_cli_onboarding.py \
  tests/test_cli_status_degradation.py \
  tests/test_server_launcher_config_errors.py \
  tests/test_host_lifecycle_smoke.py
```

</details>

### Phase 3. Connect voice and initiative

**Demonstrate before leaving this phase.** Interrupt Pip aloud. Its eyes respond, audio ends, the new question is heard in full and only the new answer plays.

<details>
<summary>Open 10 steps, dependencies and test commands</summary>

#### 3.1 Give each accepted turn a stable identity

**After** [2.4](#24-walk-one-real-text-turn-end-to-end) · **Source** `code/laptop/src/desk_robot/proactive_brain.py`, `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/api_pet_routes.py`, `code/laptop/src/desk_robot/live_turns.py`

Use a source event ID across retries. Carry the robot, device session, generation and call ID through tool execution, output and feedback. Distinguish the same event being delivered twice from the same phrase spoken twice.

**Verify.** Retry after timeout, resend a final transcript after reconnect and submit two independent identical phrases. Count one effect per accepted event. Reject a mismatched robot or retired session before reads or writes.

```sh
uv run --no-sync pytest -q -ra tests/test_live_turns.py \
  tests/test_live_voice_events.py \
  tests/test_pet_state_ownership.py
```

#### 3.2 Route microphone speech to one decision

**After** [3.1](#31-give-each-accepted-turn-a-stable-identity), [2.6](#26-connect-live-sound-and-webcam-inputs) · **Source** `code/laptop/server/install_overlay.py`, `code/laptop/server/overlay/desk_robot_bridge.py`, `code/laptop/server/overlay/desk_robot_native_omni.py`, `code/laptop/src/desk_robot/api_native_omni_routes.py`, `code/laptop/src/desk_robot/pet_brain.py`

Trace [the configured speech path](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/server/install_overlay.py#L411-L435) and [the bridge’s configuration check](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/code/laptop/server/overlay/desk_robot_bridge.py#L2162-L2196) alongside the native path. Verify one consumer per accepted utterance. Check the behavior when the device is unmapped or the bridge lacks distinct credentials. Retain urgent STOP at ingress. Reconcile the bridge and API token names behind the trusted Mac boundary. Keep the browser and model free of operator credentials.

**Verify.** For each ingress send partial, final, duplicate and delayed transcripts. The same accepted final produces one decision and one answer. Undirected speech can interrupt current sound without inventing a request. An unauthorized turn leaves no durable state.

```sh
uv run --no-sync pytest -q -ra tests/test_xiaozhi_intent_guard.py \
  tests/test_native_omni_xiaozhi.py \
  tests/test_native_omni_http_protocol.py \
  tests/test_server_overlay_inventory.py
```

#### 3.3 Coordinate timeouts with cancellation

**After** [3.2](#32-route-microphone-speech-to-one-decision) · **Source** `code/laptop/server/overlay/desk_robot_bridge.py`, `code/laptop/src/desk_robot/speech_adapters.py`, `code/laptop/src/desk_robot/cli.py`, `code/laptop/src/desk_robot/api_pet_routes.py`, `code/laptop/src/desk_robot/async_tool_scheduler.py`

Replace independent retry assumptions with a shared admission and cancellation policy. The bridge can time out after 15 seconds while model and synthesis calls allow longer. A retry should recover the original request by ID or explicitly retire it.

**Verify.** Advance virtual time past the bridge deadline during inference and synthesis. Retry, interrupt and then release the first worker. Expect one answer at most, one reminder at most, no dangling reservation and a usable next turn.

```sh
uv run --no-sync pytest -q -ra tests/test_async_route_epoch_fence.py \
  tests/test_deferred_dispatch_cancellation.py \
  tests/test_sota_memory_and_async_tools.py
```

#### 3.4 Make interruptions preserve the first words

**After** [3.2](#32-route-microphone-speech-to-one-decision) · **Source** `code/laptop/src/desk_robot/duplex_turn_arbiter.py`, `code/laptop/src/desk_robot/live_voice_events.py`, `code/laptop/src/desk_robot/conversation.py`, `code/laptop/server/overlay/desk_robot_omni_audio.py`

Feed a possible voice onset to the listening face immediately. Retain the beginning of speech. Distinguish actual speech from an echoed syllable or desk tap before committing to a new turn. On confirmed speech retire competing playback and stop lower-priority work.

**Verify.** Inject a correction during model output, synthesis and audio drain. Check the captured first word, prompt cancellation, no old audio after stop and no dropped next reply. Repeat with echo, a tap and STOP before audio starts.

```sh
uv run --no-sync pytest -q -ra tests/test_sota_duplex_turn_arbiter.py \
  tests/test_conversation_pre_audio_stop.py \
  tests/test_conversation_abort_cleanup.py \
  tests/test_audio_abort_confirmation.py \
  firmware/head/tests/test_sense_echo_evidence.py \
  firmware/head/tests/test_real_touch_edges_boundaries.py
```

#### 3.5 Keep audio valid and responsive under load

**After** [3.3](#33-coordinate-timeouts-with-cancellation), [3.4](#34-make-interruptions-preserve-the-first-words) · **Source** `code/laptop/server/install_overlay.py`, `code/laptop/server/overlay/desk_robot_bridge.py`, `code/laptop/src/desk_robot/streamed_ollama.py`, `code/laptop/src/desk_robot/speech_adapters.py`

Check complete WAV/PCM data before encoding. Keep FunASR retry work away from the event loop. Preserve literal content and split a long reply only at a safe boundary. Reapply patches through the installer and keep the pinned copies clean.

**Verify.** Replay a truncated WAV, delayed retry, literal chunk, empty chunk and long multiline reply (#2126, #2127, #2137, #2139). STOP still works during every case. Valid samples arrive once, in order, with no duplicated prefix.

```sh
uv run --no-sync pytest -q -ra tests/test_server_bridge.py \
  tests/test_server_overlay_inventory.py \
  tests/test_xiaozhi_intent_guard.py \
  tests/test_streamed_ollama.py
```

#### 3.6 Correlate playback with its own utterance

**After** [3.5](#35-keep-audio-valid-and-responsive-under-load) · **Source** `code/laptop/server/overlay/desk_robot_bridge.py`, `code/laptop/src/desk_robot/speech_adapters.py`, `code/laptop/src/desk_robot/pet_brain.py`, `code/firmware/head/overlay/robot_bridge.cc`

Tie the existing completion sequence to the current device, boot, stream and utterance. Let the virtual player report actual drain, abort or uncertainty. Preserve the difference between admission, transmission, completed playback and user acknowledgment.

**Verify.** Complete B before a late callback for A. Exercise sequence reset, duplicate status, mute, dropped connection and restart. Only the right utterance may finish a reminder. A lost completion remains uncertain and never proves human attention.

```sh
uv run --no-sync pytest -q -ra tests/test_audio_abort_confirmation.py \
  tests/test_server_bridge.py \
  tests/test_native_omni_xiaozhi.py \
  tests/test_single_pet_brain_e2e.py \
  firmware/head/tests/test_wave2_head_contracts.py \
  firmware/head/tests/test_codec_constants.py
```

#### 3.7 Make eyes and voice reflect the same state

**After** [2.5](#25-show-the-face-and-separate-owner-controls), [3.4](#34-make-interruptions-preserve-the-first-words) · **Source** `code/laptop/src/desk_robot/expression_policy.py`, `code/laptop/src/desk_robot/pet_brain.py`, `code/firmware/head/overlay/face_eye_animator.hpp`, `code/firmware/head/overlay/face_eye_display.hpp`

Drive virtual eyes, gaze, rest and speech envelope from the same events and style used by the head. Keep idle timing local, with only the bounded style stored on the device. Keep camera, mic and fault indicators independent of mood. Try the [Watti-inspired visual replay](#watti-ideas-to-try-in-the-virtual-pet) with and without an LED. Compare interruption timing and the final displayed state using the same synthetic event trace.

**Verify.** Compare the virtual sequence with the existing head eye and speech fixtures. Disconnect the model, reset character style and cut in mid-reply. Rest continues, listening supersedes speaking and no idle animation triggers recording or motion.

```sh
uv run --no-sync pytest -q -ra tests/test_expression_policy.py \
  tests/test_upstream_brain_contracts.py \
  firmware/head/tests/test_face_eye_animator_boundaries.py \
  firmware/head/tests/test_face_hsm_event_matrix.py \
  firmware/head/tests/test_face_speech_envelope.py
```

#### 3.8 Use the same decision path for initiative

**After** [3.1](#31-give-each-accepted-turn-a-stable-identity), [3.6](#36-correlate-playback-with-its-own-utterance), [3.7](#37-make-eyes-and-voice-reflect-the-same-state) · **Source** `code/laptop/src/desk_robot/pet.py`, `code/laptop/src/desk_robot/pet_proactive.py`, `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/brain_arbiter.py`, `code/laptop/src/desk_robot/brain_context.py`

Use [V06](#who-processes-each-stream) for interpreting correlated changes while keeping character decisions open.

Verify that directed speech, unprompted thoughts, scene changes, touch and due ideas reach the shared decision and tool rules. Replay the [observed limits](#historical-review-of-488b60b6) with contradictory length bounds, camera off and two genuine taps. Identify the first layer that loses the opportunity. Preserve ordinary text chat for limited providers. Keep optional social restrictions inactive and Focus advisory.

**Verify.** Run identical opportunities with distinct characters. Observe legitimate silence, a glance, an original idea, an investigation or a brief question. A busy microphone or confirmed human speech wins over initiative. Reject duplicate decisions from the older scheduler.

```sh
uv run --no-sync pytest -q -ra tests/test_sota_brain_arbitration.py \
  tests/test_sota_brain_proactive_memory.py \
  tests/test_single_pet_brain_e2e.py \
  tests/test_upstream_brain_contracts.py
```

#### 3.9 Make Quiet and preferences predictable

**After** [3.8](#38-use-the-same-decision-path-for-initiative) · **Source** `code/laptop/src/desk_robot/pet.py`, `code/laptop/src/desk_robot/mac_attention.py`, `code/laptop/src/desk_robot/conversation.py`, `code/laptop/src/desk_robot/api_pet_routes.py`

Handle names, directed talk, taps, hold-to-quiet and explicit timed silence. Keep behavioral choices editable and reversible. Use local idle, switch and Focus hints only after opt-in. Do not record app names or screen contents.

**Verify.** During a five-minute Quiet request restart the app and inject a due prompt. Verify silence through the boundary with a controlled clock. A preference edit cannot unmute input or grant motion. After expiry Pip can reconsider without replaying stale audio.

```sh
uv run --no-sync pytest -q -ra tests/test_pet.py \
  tests/test_pet_self_tuning_cli.py \
  tests/test_memory_attention_contracts.py \
  tests/test_conversation_repair_regressions.py
```

#### 3.10 Replay the complete correction without hints

**After** [3.9](#39-make-quiet-and-preferences-predictable), [2.7](#27-offer-one-local-launch-and-a-clean-shutdown) · **Source** `code/laptop/src/desk_robot/api_native_omni_routes.py`, `code/laptop/server/overlay/desk_robot_native_omni.py`, `code/laptop/server/overlay/desk_robot_omni_mac.py`, `code/laptop/server/overlay/desk_robot_voice_intents.py`

Run the first demonstration through actual voice ingress with no seeded active target. Distinguish an acknowledged unchanged receipt from added context. Keep advice and temperature conversion on the text path. Treat blank estimates and clipped speech accurately.

**Verify.** Interrupt a lookup with “the red ones” and deliver the old result last. Trace one corrected answer. Repeat with “what’s a good way to…” and a unit conversion (#2131, #2134–2136). Zero unrequested sensor calls and no extra memory refresh.

```sh
uv run --no-sync pytest -q -ra tests/test_native_omni_xiaozhi.py \
  tests/test_voice_intent_dispatch.py \
  tests/test_pickup_voice_continuity.py \
  tests/test_single_pet_brain_e2e.py
```

</details>

### Phase 4. Complete tools and memory

**Demonstrate before leaving this phase.** Ask for a reminder, restart, trigger it, correct the response and forget the event. Inspect each consequence on the Mac.

<details>
<summary>Open 13 steps, dependencies and test commands</summary>

#### 4.1 Inventory every operation at its real boundary

**After** [1.7](#17-prove-the-combined-baseline), [3.1](#31-give-each-accepted-turn-a-stable-identity) · **Source** `code/laptop/src/desk_robot/proactive_brain.py`, `code/laptop/server/overlay/desk_robot_tools.py`, `code/firmware/head/overlay/robot_bridge.cc`

Trace the seven model tools, six server plugins and the head MCP registrations separately. For each, connect its advertised name and schema to a caller, handler, effect, result, consumer, privacy scope and cancellation path. Derive examples from the existing registry. Compare the generated inventory with the owner guide and public summary so that a new tool cannot silently disappear from either.

**Verify.** Round-trip a valid example per operation. Removing an advertised handler, changing a field name or returning a mismatched call ID fails the contract. Keep permitted read-only tools separate from explicit pickup and bench operations.

```sh
uv run --no-sync pytest -q -ra tests/test_integration_contracts.py \
  tests/test_tool_json_validation.py \
  tests/test_upstream_brain_contracts.py
```

#### 4.2 Reject invalid inputs before effectful work

**After** [4.1](#41-inventory-every-operation-at-its-real-boundary) · **Source** `code/laptop/src/desk_robot/speech_adapters.py`, `code/laptop/src/desk_robot/proactive_brain.py`, `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/json_strict.py`

Validate decoded arguments against the existing declarations. Retain the distinction between absent, malformed and intentionally empty objects. Check the schema for each supported operation and return a correlated error.

**Verify.** Try missing fields, extra properties, duplicate keys, null, nonfinite numbers, booleans as integers, unknown operations and repeated IDs. Check the database and device logs for zero effects. A valid empty call remains supported where declared.

```sh
uv run --no-sync pytest -q -ra tests/test_tool_json_validation.py \
  tests/test_brain_context_identifier_types.py \
  tests/test_single_pet_brain_e2e.py
```

#### 4.3 Separate success from dispatch and partial failure

**After** [4.2](#42-reject-invalid-inputs-before-effectful-work), [3.3](#33-coordinate-timeouts-with-cancellation) · **Source** `code/laptop/src/desk_robot/proactive_brain.py`, `code/laptop/src/desk_robot/async_tool_scheduler.py`, `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/operations.py`

Keep results typed through the scheduler. Distinguish refused, queued, observed, failed and canceled. Run only independent reads together. Recheck ownership after waits. The current default allows two tool rounds. When a search needs more, save the goal and reconsider it with new evidence within a time and resource budget. Discard old commands.

**Verify.** Finish reads out of order, interrupt a write and require a third observation. Demonstrate a useful continuation and a deliberate stop. A timeout cannot duplicate a write, imply success or restart canceled movement.

```sh
uv run --no-sync pytest -q -ra tests/test_job_command_receipts.py \
  tests/test_operations_cancellation_race.py \
  tests/test_sota_memory_and_async_tools.py
```

#### 4.4 Prove the server and device tools over the wire

**After** [4.3](#43-separate-success-from-dispatch-and-partial-failure) · **Source** `code/laptop/server/overlay/desk_robot_tools.py`, `code/laptop/server/overlay/desk_robot_bridge.py`, `code/firmware/head/overlay/robot_bridge.cc`, `code/firmware/head/overlay/robot_protocol.h`

Add an authenticated virtual head exchange for MCP initialization, tool listing and both normal status calls. Exercise the server plugins through their own HTTP adapters. Use actual protocol encoders and decoders where available. Name any unexercised device code explicitly.

**Verify.** Check invalid credentials, stale boots, bad request IDs, malformed replies and cancellation. A valid status reaches the consumer. Neither status operation can move the pet. Validate pickup and STOP independently, including urgent STOP during a pending host job.

```sh
uv run --no-sync pytest -q -ra tests/test_integration_contracts.py \
  tests/test_tool_receipt_bridge_signature.py \
  tests/test_tool_receipt_operator_scope.py \
  tests/test_xiaozhi_tool_resilience.py \
  firmware/head/tests/test_cross_board_safety.py \
  firmware/head/tests/test_uart_transaction.py
```

#### 4.5 Exercise looking and expression through their consumers

**After** [4.3](#43-separate-success-from-dispatch-and-partial-failure), [3.7](#37-make-eyes-and-voice-reflect-the-same-state) · **Source** `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/pet_camera.py`, `code/laptop/src/desk_robot/multimodal.py`, `code/laptop/src/desk_robot/expression_policy.py`

Use [the transient replay](#the-missing-middle-frame) through the actual lookup and [V07–V08](#what-the-person-might-be-looking-at) for human and displayed gaze.

Use look and express with an approved live source and with controlled observations. Attach source time and permission generation to captured evidence. Keep rejected expressions distinct from those displayed. Contrast a real camera observation from `look` with a read-only `inspect` of the current operation and the owner’s visible `express` outcome. Test a failed status read after an apparently successful animation.

**Verify.** Revoke camera permission during inference. Release a late frame and expression after a new user turn. Confirm one visible, current reaction and no stale claim, durable image or later prompt leak.

```sh
uv run --no-sync pytest -q -ra tests/test_camera_action_consent.py \
  tests/test_vision_admission.py \
  tests/test_expression_policy.py \
  firmware/head/tests/test_camera_worker_priority.py \
  firmware/head/tests/test_sense_privacy_queued_read.py
```

#### 4.6 Retrieve useful personal context locally

**After** [4.3](#43-separate-success-from-dispatch-and-partial-failure), [1.3](#13-preserve-both-sides-of-memory-creation-and-recall) · **Source** `code/laptop/src/desk_robot/memory.py`, `code/laptop/src/desk_robot/pet_memory.py`, `code/laptop/src/desk_robot/proactive_brain.py`, `code/laptop/src/desk_robot/api_memory_routes.py`

Use the existing index and ranking to shortlist relevant episodes, then read only the needed details. Distinguish observed facts, edits, past statements and guesses. Keep calendar, speaker and explicit UK spelling cases consistent with #2122. Ask “Who was the mayor in our game?” and “Where is the blue block now?” against the same stored episode. The story can answer the first. The second needs a current observation or an explicit statement of uncertainty.

**Verify.** Ask about a favourite colour and the location of the keys yesterday and today. Verify source and date, ambiguity and wrong-robot rejection. Repeat after a change of permissions and compare operator and conversational results.

```sh
uv run --no-sync pytest -q -ra tests/test_brain_memory_retrieval.py \
  tests/test_voice_memory_reuse.py \
  tests/test_voice_context_route_refactor.py \
  tests/test_memory_camera_provenance.py
```

#### 4.7 Make a spoken reminder durable exactly once

**After** [4.3](#43-separate-success-from-dispatch-and-partial-failure), [3.6](#36-correlate-playback-with-its-own-utterance) · **Source** `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/api_native_omni_routes.py`, `code/laptop/src/desk_robot/api_pet_routes.py`, `code/laptop/src/desk_robot/memory.py`

Route direct voice and tool requests to one durable creation keyed by their source event. Persist scope, owner, trigger, deadline and delivery state. Preserve an open request without an implicit expiry. Acknowledge only after storage succeeds.

**Verify.** Submit the same request via both paths, restart before the acknowledgment, then edit and cancel it. Test a clear unknown speaker request, immediate correction and later unknown-speaker edit requiring local confirmation. One request survives and canceled work stays canceled.

```sh
uv run --no-sync pytest -q -ra tests/test_standing_intents_and_actr.py \
  tests/test_single_pet_brain_e2e.py \
  tests/test_memory_concurrent_writers.py
```

#### 4.8 Deliver only on qualifying evidence

**After** [4.7](#47-make-a-spoken-reminder-durable-exactly-once), [4.5](#45-exercise-looking-and-expression-through-their-consumers) · **Source** `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/pet_camera.py`, `code/laptop/src/desk_robot/memory.py`, `code/laptop/src/desk_robot/conversation.py`

Match a current sighting to a request. A disappearance, ambiguous owner, virtual sighting for a real request or stale image cannot fulfill it. Recheck deadline, scope, Quiet and model availability after every wait.

**Verify.** Race two candidate sightings and one cancellation. With a bystander show only the neutral private cue. During outage leave the reminder pending. On uncertain playback allow at most one brief follow-up, including after restart.

```sh
uv run --no-sync pytest -q -ra tests/test_standing_intents_and_actr.py \
  tests/test_single_pet_brain_e2e.py \
  tests/test_pet_observation_storage.py
```

#### 4.9 Give self-started ideas a separate life cycle

**After** [4.3](#43-separate-success-from-dispatch-and-partial-failure), [3.8](#38-use-the-same-decision-path-for-initiative) · **Source** `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/memory.py`, `code/laptop/src/desk_robot/pet_proactive.py`

A mention of an exam can create an expiring opportunity to ask later. Let the character reconsider, postpone, drop or decline it. Bind every revisit, retirement and mutation to the correct pet and event. Separate the next useful time to reconsider from when the idea stops making sense. Compare one-hour expiry, overnight sleep, six competing thoughts, a postponed event and an explicit cancellation. Retrieve only the relevant short context. Exercise [long-term projects](#interests-and-projects) separately. Start a game through a normal brain decision, complete one round and change one rule. Let the original idea expire, add six unrelated thoughts and advance beyond seven days. Restart before the next opportunity. Verify that the project can still build on the completed round.

**Verify.** Crash after a tool succeeds but before progress is saved. Wake twice and complete the old attempt late. Require one project, no repeated effect and no stale overwrite. Reconcile uncertain effects before claiming success. Check that an expired suggestion, a malformed update or a different pet’s ID cannot remove a real reminder or grant a permission.

```sh
uv run --no-sync pytest -q -ra tests/test_standing_intents_and_actr.py \
  tests/test_brain_core_memory.py \
  tests/test_pet_state_ownership.py
```

#### 4.10 Expose explanations, habits and undo

**After** [4.6](#46-retrieve-useful-personal-context-locally), [4.8](#48-deliver-only-on-qualifying-evidence), [4.9](#49-give-self-started-ideas-a-separate-life-cycle) · **Source** `code/laptop/src/desk_robot/api_pet_routes.py`, `code/laptop/src/desk_robot/cli.py`, `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/attention.py`, `code/laptop/src/desk_robot/memory.py`

Make the existing profile, history, context, reminders, feedback, edit, undo, reset and constraints operations reflect a real completed interaction. Record a bounded reason, provenance and outcome. Keep a clipped transcript marked as an excerpt (#2124). Show project progress and origin alongside the controls to pause, correct or retire it. Confirm that a character edit can change how Pip plays without rewriting what happened.

Reuse the owner’s history picker and command to [review one interaction](#reviewing-a-selected-interaction). Link one pet and outcome to its specific evidence. Keep the assistant’s read access separate from the owner’s ability to list, rate or change records.

**Verify.** Start from a real turn with two outcomes and no prefilled ID. Rate just one after restart. Try “not helpful” and “great suggestion, wrong moment.” Test a change of timing without changing subject preferences. Undo it after reopening. Reset habits without replacing personality. A failed tool, interrupted playback, ambiguous answer or silence must not teach a dislike or change a permission. Select outcome A, save private B, then read A. Reject attempts to list history, change the ID, read another pet or write settings. Change a setting and confirm the earlier view still shows the original value or reports it missing.

```sh
uv run --no-sync pytest -q -ra tests/test_pet_self_tuning_cli.py \
  tests/test_attention.py \
  tests/test_memory_attention_contracts.py
```

#### 4.11 Erase linked data and block resurrection

**After** [4.10](#410-expose-explanations-habits-and-undo) · **Source** `code/laptop/src/desk_robot/memory.py`, `code/laptop/src/desk_robot/memory_worker.py`, `code/laptop/src/desk_robot/api_memory_routes.py`, `code/laptop/src/desk_robot/api_pet_routes.py`

Separate episode removal from linked-context cleanup. Retire pending callbacks, suggestions, private details, reminders and derived references. Keep active requests outside the seven-day history purge. Pause disputed linked effects until the required Mac confirmation.

**Verify.** Delete during a delayed write and after a feedback update. Restart and search by topic and ID. Check unrelated data survives, deleted content cannot return and canceled requests are reported discreetly. Simulate expiry just before and at seven days.

```sh
uv run --no-sync pytest -q -ra tests/test_episode_memory_mutation_race.py \
  tests/test_core_memory_mutation_race.py \
  tests/test_memory_retention_status.py \
  tests/test_memory_tombstone_budget.py
```

#### 4.12 Protect later prompts and close the privacy loop

**After** [4.11](#411-erase-linked-data-and-block-resurrection), [3.10](#310-replay-the-complete-correction-without-hints) · **Source** `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/brain_context.py`, `code/laptop/src/desk_robot/speech_adapters.py`, `code/laptop/src/desk_robot/conversation_consent.py`

Keep the default entirely local. Test any configured nonlocal endpoint with an in-process recording double only. Exclude saved memories, attention, character details designated private, habits, reminders and local answers from outbound content, logs and retries. Apply the same boundary to assistant reviews. Build fictional replays from permitted timing and status fields. Keep personal identifiers, free text and real tool payloads out of the replay.

**Verify.** Insert a unique synthetic marker into each private field. Ask for recall, then switch topics, retry and reconnect. Search captured payloads, tool summaries, export and report for each marker. No real uploads, raw media retention or automatic provider change. Simulate an assistant installed locally that uses remote inference. Only a fictional case may be offered for review. Revoke access during a delayed local read and confirm the caller receives no details. Repeat after deletion and after seven days.

```sh
uv run --no-sync pytest -q -ra tests/test_native_transcript_consent_grant.py \
  tests/test_native_omni_consent_grant.py \
  tests/test_proactive_consent_contracts.py \
  tests/test_single_pet_brain_e2e.py
```

#### 4.13 Make approach honor its advertised budget

**After** [4.3](#43-separate-success-from-dispatch-and-partial-failure) · **Source** `code/laptop/src/desk_robot/proactive_brain.py`, `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/controller.py`, `code/laptop/src/desk_robot/motion_authority.py`

Propagate the optional step count to the existing job owner. Define the counted unit as a bounded movement request and cap it across replanning and retries. Preserve the tighter existing limits. Keep proposal, job and observed movement separate.

**Verify.** Verify 1 and 12 as schema limits, reject 0, 13 and booleans. Block the path after step one. No extra pulse or implied pickup is allowed. An unavailable planner is a clear refusal. Recheck with the changing world in phase 5.

```sh
uv run --no-sync pytest -q -ra tests/test_route_step_revalidation.py \
  tests/test_motion_dispatch_fence.py \
  tests/test_job_command_receipts.py
```

</details>

### Phase 5. Give Pip a changing desk

**Demonstrate before leaving this phase.** Move the keys while Pip is looking. It revises the search, travels on fresh evidence and comes to a safe stop when the route changes.

<details>
<summary>Open 11 steps, dependencies and test commands</summary>

#### 5.1 Build one controllable desk and clock

**After** [2.2](#22-make-virtual-devices-replaceable-at-runtime-creation) · **Source** `code/laptop/src/desk_robot/simulator.py`, `code/laptop/src/desk_robot/sleep_clock.py`, `code/laptop/src/desk_robot/scene_motion.py`

Represent the desk edge, marked dock, objects, obstacles, robot footprint, wheel travel, head position, jaw and battery in one virtual world. Use a controlled clock and repeatable starting scenes. Keep exact world state visible to the evaluator only.

**Verify.** Advance the same commands under two update rates. Travel ends at the earlier permit or command expiry. A frozen wheel stops progress. Resetting the world retires old requests and cached observations.

```sh
uv run --no-sync pytest -q -ra tests/test_simulator.py \
  tests/test_simulator_contracts.py \
  tests/test_scene_motion_properties.py
```

#### 5.2 Connect the interactive scene to Pip’s camera

**After** [5.1](#51-build-one-controllable-desk-and-clock), [2.5](#25-show-the-face-and-separate-owner-controls) · **Source** `code/laptop/src/desk_robot/simulator.py`, `code/laptop/src/desk_robot/object_detector.py`, `code/laptop/src/desk_robot/object_targets.py`, `code/laptop/src/desk_robot/vision.py`

Use [V02–V03](#who-processes-each-stream) for consistent camera selection and track identity across both worlds.

Use the pet’s fixed camera viewpoint, lens settings and occlusion. Render frames without labels or bounding boxes in the pet feed. Give the owner separate controls to move or cover objects, rotate the view and inject a fault. Replay the [work-area experiment](#watti-ideas-to-try-in-the-virtual-pet) from camera pixels without passing simulator labels into the brain.

**Verify.** Show red tape and blue keys. A request for red keys cannot relabel the tape. Hide and move the keys. Changing spectator position, face direction or the target string must never reveal a hidden object. Check a true visible target as well.

```sh
uv run --no-sync pytest -q -ra tests/test_object_detector.py \
  tests/test_object_targets.py \
  tests/test_vision_contracts.py \
  tests/test_simulator.py
```

#### 5.3 Produce real-shaped readings for every location

**After** [5.1](#51-build-one-controllable-desk-and-clock) · **Source** `code/laptop/src/desk_robot/simulator.py`, `code/laptop/src/desk_robot/spatial_pose.py`, `code/laptop/src/desk_robot/range_context.py`, `code/laptop/src/desk_robot/side_ranging.py`, `code/laptop/src/desk_robot/aux.py`

Derive wheel changes, orientation, bumper state and ranges from the same scene. Supply board and boot identity, origin, counters, units, age and validity to the actual decoders. Keep simulated calibration scoped to rehearsal.

**Verify.** Drive toward an edge and rotate beside an obstacle. Each affected lane changes at the right time. Inject stuck, absent, saturated, out-of-order and physically inconsistent readings. The decoder cannot turn missing evidence into a valid observation.

Include the native body suite with `wheel_angle_capture_tests.cpp`, `wheel_pose_integrator_tests.cpp`, `range_scan_tests.cpp` under `code/firmware/body/tests/`.

```sh
uv run --no-sync pytest -q -ra tests/test_range_telemetry_header.py \
  tests/test_aux_telemetry.py \
  tests/test_side_ranging.py \
  tests/test_spatial_pose_transport.py
```

#### 5.4 Pair pose and images through the production path

**After** [5.2](#52-connect-the-interactive-scene-to-pips-camera), [5.3](#53-produce-real-shaped-readings-for-every-location) · **Source** `code/laptop/src/desk_robot/spatial_capture.py`, `code/laptop/src/desk_robot/spatial_bracket.py`, `code/laptop/src/desk_robot/spatial_frames.py`, `code/laptop/src/desk_robot/spatial_projection.py`, `code/laptop/src/desk_robot/controller.py`

Use capture_stationary_frame with before and after pose receipts around the actual rendered frame. Use the matching resolution and calibration. Avoid the shortcut that accepts a snapshot solely because the session is simulated.

**Verify.** Pass a stationary in-order capture. Then move between receipts, replay an old JPEG, change resolution, roll a clock, change origin and lift the pet. Reject the pair, retire the anchor where needed and require new evidence.

Include the native body suite with `pose_read_only_tests.cpp` under `code/firmware/body/tests/`.

```sh
uv run --no-sync pytest -q -ra tests/test_first_unit_pose_camera_replay.py \
  tests/test_spatial_bracket.py \
  tests/test_spatial_projection_boundary.py \
  tests/test_spatial_capture.py
```

#### 5.5 Build the map from observation

**After** [5.4](#54-pair-pose-and-images-through-the-production-path) · **Source** `code/laptop/src/desk_robot/spatial_grid.py`, `code/laptop/src/desk_robot/spatial_runtime.py`, `code/laptop/src/desk_robot/spatial_memory.py`, `code/laptop/src/desk_robot/spatial_projection.py`

Feed understood floor support, occupancy and uncertainty into the live map owner. Use the one marked dock as the reference. Keep history distinct from current support. Never seed the brain with an answer map.

**Verify.** Begin with unknown cells. Observe and revisit a route. Add a barrier, remove it, then expire the empty reading. The route must not assume the cell is clear. Relocation clears continuity until fresh evidence establishes it again.

```sh
uv run --no-sync pytest -q -ra tests/test_spatial_runtime_integration.py \
  tests/test_spatial_grid_hit_veto.py \
  tests/test_spatial_hazard_expiration.py \
  tests/test_spatial_metric_invariants.py
```

#### 5.6 Search for a missing or moved object

**After** [5.5](#55-build-the-map-from-observation), [4.6](#46-retrieve-useful-personal-context-locally) · **Source** `code/laptop/src/desk_robot/object_search.py`, `code/laptop/src/desk_robot/object_detector.py`, `code/laptop/src/desk_robot/object_targets.py`, `code/laptop/src/desk_robot/spatial_memory.py`, `code/laptop/src/desk_robot/controller.py`

Let Pip compare past locations, try a fresh look, choose a useful viewpoint, ask for help or stop investigating. A remembered location can guide a search. Only current evidence supports a present-tense claim.

**Verify.** Move keys from laptop to dock after recall. Place a distractor at the first position. Run again with both positions occluded. Acknowledge uncertainty when appropriate. Do not claim a successful find using the world’s object list.

```sh
uv run --no-sync pytest -q -ra tests/test_object_search.py \
  tests/test_first_unit_navigation_replay.py \
  tests/test_pose_object_contracts.py
```

#### 5.7 Move in short requests and verify what changed

**After** [5.6](#56-search-for-a-missing-or-moved-object), [4.13](#413-make-approach-honor-its-advertised-budget) · **Source** `code/laptop/src/desk_robot/route_planner.py`, `code/laptop/src/desk_robot/motion_authority.py`, `code/laptop/src/desk_robot/controller.py`, `code/laptop/src/desk_robot/operations.py`, `code/laptop/src/desk_robot/transport.py`

Resolve the chosen viewpoint through the current planner and controller. Recheck the swept footprint, available stopping margin, permissions, fresh evidence and cancellation at each dispatch. Compare the resulting pose with expected progress.

**Verify.** Show a successful short route with reacquisition. Insert a new hazard or STOP between pulses. Simulate slip and loss of origin. Stop before the next unsafe request. The brain may reconsider an unfinished goal only with fresh evidence and authority.

```sh
uv run --no-sync pytest -q -ra tests/test_route_planner_termination.py \
  tests/test_route_step_revalidation.py \
  tests/test_drive_dispatch_deadline.py \
  tests/test_first_unit_navigation_replay.py
```

#### 5.8 Model grasp, lift and loss separately

**After** [5.3](#53-produce-real-shaped-readings-for-every-location), [4.4](#44-prove-the-server-and-device-tools-over-the-wire) · **Source** `code/laptop/src/desk_robot/simulator.py`, `code/laptop/src/desk_robot/controller.py`, `code/laptop/src/desk_robot/handling.py`, `code/laptop/src/desk_robot/grasp_feedback.py`, `code/laptop/src/desk_robot/calibration.py`

Use [V09–V11](#from-that-one-to-verified-placement) for choosing, handling and verifying the requested object.

Replace angle-only success with a virtual contact model using jaw reach, object position, load and lift. Keep operator request, target, force freshness and travel limits in the normal pickup path. Keep passive approach separate.

**Verify.** Run key and wrapped-candy cases individually. Attempt an empty closure, loss of contact, excess force, failed lift, interrupted hold and slip. Preserve contact loss through the job and read-only response. Claim placement only when placement evidence exists.

Include the native body suite with `body_tests.cpp` under `code/firmware/body/tests/`.

```sh
uv run --no-sync pytest -q -ra tests/test_control.py \
  tests/test_handling_integration.py \
  tests/test_grasp_feedback.py \
  tests/test_grasp_barge_in.py \
  tests/test_pickup_voice_continuity.py
```

#### 5.9 Approach a marked dock and distinguish charging

**After** [5.7](#57-move-in-short-requests-and-verify-what-changed) · **Source** `code/laptop/src/desk_robot/dock_vision.py`, `code/laptop/src/desk_robot/dock_evidence.py`, `code/laptop/src/desk_robot/dock_ir.py`, `code/laptop/src/desk_robot/dock_process.py`, `code/laptop/src/desk_robot/dock_runtime.py`, `code/laptop/src/desk_robot/controller.py`

Reuse the existing synthetic AprilTag image fixture in the real detector. Sequence optical alignment, terminal IR, contact, seat and current with separate observations. Apply a simulated low-battery event and leave the owner free to interrupt.

**Verify.** Reject another tag, stale IR, seat alone and reverse current. Cancel a capture, start a new attempt and release the first capture late. Verify one good approach and an explicit simulated charging state only after net current evidence.

Include the native body suite with `terminal_ir_tests.cpp`, `terminal_ir_poll_tests.cpp`, `pack_current_tests.cpp` under `code/firmware/body/tests/`.

```sh
uv run --no-sync pytest -q -ra tests/test_dock_contracts.py \
  tests/test_dock_process.py \
  tests/test_dock_motion.py \
  tests/test_dock_ir_health_after_wait.py \
  tests/test_dock_charge_pins.py
```

#### 5.10 Let accessories and station data affect a decision

**After** [3.8](#38-use-the-same-decision-path-for-initiative), [5.3](#53-produce-real-shaped-readings-for-every-location) · **Source** `code/laptop/src/desk_robot/pet.py`, `code/laptop/src/desk_robot/pet_aux.py`, `code/laptop/src/desk_robot/aux.py`, `code/laptop/src/desk_robot/room_station.py`, `code/laptop/src/desk_robot/sensor_event_contract.py`

Use [V05–V06](#who-processes-each-stream) for channel preprocessing and a shared cause.

Feed virtual auxiliary and station reports through validate_aux and evaluate_aux_sample. Handle discovery mask changes, unknown devices, timestamps and sensor-specific privacy. Keep the nonvisual path usable when the camera is off (#2138).

**Verify.** Compare touch, ambient change, gesture and station events with an absent module and stale packets. Stop observation and verify dock pins become unknown (#2129). No stale statement, resurrected movement or loss of unrelated recall.

```sh
uv run --no-sync pytest -q -ra tests/test_aux_telemetry.py \
  tests/test_aux_context_freshness.py \
  tests/test_sensor_event_contract.py \
  tests/test_room_station_failure_isolation.py
```

#### 5.11 Rehearse handoff without attaching a board

**After** [5.8](#58-model-grasp-lift-and-loss-separately), [5.9](#59-approach-a-marked-dock-and-distinguish-charging), [5.10](#510-let-accessories-and-station-data-affect-a-decision), [4.12](#412-protect-later-prompts-and-close-the-privacy-loop) · **Source** `code/laptop/src/desk_robot/runtime.py`, `code/laptop/src/desk_robot/fleet_identity.py`, `code/laptop/src/desk_robot/api_lifecycle.py`, `code/laptop/src/desk_robot/memory.py`, `code/laptop/src/desk_robot/motion_authority.py`

Attach a second, simulated device session to the same pet profile. Rehearse [one continuous identity](#what-stays-the-same-when-the-body-changes) without a board. Retire old audio, pending actions and the old map as evidence for current navigation. Preserve the original virtual world for future play. Keep a single copy of each permitted memory, correction, learned habit, project and real request.

**Verify.** Play a round, save the nickname and start an actual reminder. Restart, pair an empty desk, then switch back. Confirm Pip can recall the nickname, cannot claim a current location, and can continue the existing project. Deliver old camera and playback results late. Confirm no duplicate reminders, no test rewards and a fresh Motion tap required. Repeat with an interrupted handoff, an unlinked pet and a deleted memory.

```sh
uv run --no-sync pytest -q -ra tests/test_fleet_identity.py \
  tests/test_memory_duplicate_identity.py \
  tests/test_runtime_transport_contracts.py \
  tests/test_motion_dispatch_fence.py
```

</details>

### Phase 6. Verify the device interfaces

**Demonstrate before leaving this phase.** Feed deliberately bad wiring records and corrupted device packets through real checks. Show a working software path alongside each denial.

<details>
<summary>Open 10 steps, dependencies and test commands</summary>

#### 6.1 Trace parts to the exact assembly

**After** [1.7](#17-prove-the-combined-baseline) · **Source** `docs/hardware/full-feature-plan.json`, `docs/hardware/wiring.md`, `docs/HARDWARE.md`, `code/firmware/body/platformio.ini`

List each selected, optional, spare and alternate part. Connect the exact manufacturer variant to connector ends, orientation, units, mount, profile, driver, report and visible behavior. A passive item needs an assembly purpose. Keep one robot, dock and station distinct from future expansion.

**Verify.** Choose each advertised feature and follow it both ways to its hardware. Fail a changed board revision, unassigned signal, missing function or conflicting orientation. Retain explicit unknowns and source references for unavailable manufacturer data.

```sh
uv run --no-sync pytest -q -ra tests/test_integration_contracts.py \
  tests/test_drivetrain_profile_parity.py \
  tests/test_room_contracts.py
```

#### 6.2 Check voltages, reset behavior and load cases

**After** [6.1](#61-trace-parts-to-the-exact-assembly) · **Source** `docs/hardware/full-feature-plan.json`, `docs/hardware/wiring.md`, `code/firmware/body/lib/BodyControl/BatterySafety.h`

Compare data-sheet supply ranges, input limits, output levels, open-drain pull-ups, reset bias, protection and common references per net. Account for component tolerances, connector limits and simultaneous loads. Keep transmitter direction and differential outputs explicit.

**Verify.** Test incompatible logic levels, wrong pull-up voltage, floating enable, missing reference, wrong orientation and peak load above the rated rail. Report affected parts, limiting values and missing evidence. A missing rating cannot become a pass.

Include the native body suite with `battery_safety_tests.cpp` under `code/firmware/body/tests/`.

```sh
uv run --no-sync pytest -q -ra tests/test_power_aux_contracts.py \
  tests/test_room_contracts.py \
  tests/test_motor_heartbeat_gpio_boundary.py
```

#### 6.3 Verify every pin and isolated bus

**After** [6.1](#61-trace-parts-to-the-exact-assembly) · **Source** `code/firmware/body/platformio.ini`, `code/firmware/body/src/main.cpp`, `code/firmware/body/lib/TofBus/TofBus.cpp`, `code/firmware/head/overlay/robot_bridge.cc`

Cross-check the active firmware pins against guides and board variants. Cover all eight ranging lanes, accessory mux separation, shared I²C and serial direction, boot pins, debug conflicts, camera, mic, amplifier, OLED and touch.

**Verify.** Mutate a pin, swap RX/TX documentation, leave a second mux channel open and duplicate an address on one lane. Check that equal addresses on separate verified lanes remain legal. Do not allocate the DC alternative’s pins to the selected drivetrain.

Include the native body suite with `tof_mux_tests.cpp`, `mcp_port_direction_tests.cpp` under `code/firmware/body/tests/`.

```sh
uv run --no-sync pytest -q -ra tests/test_body_pinmux_compile.py \
  tests/test_i2c_address_domains.py \
  tests/test_tof_wire_parity.py \
  tests/test_head_audio_camera_contracts.py \
  firmware/head/tests/test_secondary_gpio_contract.py \
  firmware/head/tests/test_amp_shutdown_contract.py
```

#### 6.4 Check end-to-end serial bounds and identity

**After** [6.3](#63-verify-every-pin-and-isolated-bus) · **Source** `code/firmware/body/lib/BodyControl/BodyControl.h`, `code/firmware/body/lib/BodyControl/BodyReplyFormat.h`, `code/firmware/head/overlay/robot_bridge.cc`, `code/laptop/src/desk_robot/body_setup.py`

Send maximal valid status, accessory and pose examples from the native serializer through the Sense reader, USB parser and Mac validators. Distinguish buffer capacity from payload length and count terminators explicitly.

**Verify.** Use maximum-width counters and split input across reads. Try one byte too many, a NUL, a malformed field, a wrong boot and a stale sequence. Verify rejection and recovery on the next complete line. Cross-check the documented limits.

Include the native body suite with `body_reply_format_tests.cpp`, `reply_tx_queue_tests.cpp` under `code/firmware/body/tests/`.

```sh
uv run --no-sync pytest -q -ra tests/test_integration_contracts.py \
  tests/test_body_setup.py \
  tests/test_command_framing.py \
  tests/test_sense_python_wire_fixtures.py \
  firmware/head/tests/test_uart_transaction.py
```

#### 6.5 Exercise production motor code with virtual outputs

**After** [6.3](#63-verify-every-pin-and-isolated-bus), [5.3](#53-produce-real-shaped-readings-for-every-location) · **Source** `code/firmware/body/src/main.cpp`, `code/firmware/body/lib/StepperDrive/StepperDrive.cpp`, `code/firmware/body/lib/BodyControl/DcDutyRamp.h`, `code/firmware/body/CMakeLists.txt`

Separate the reusable actuation calculations from real output permission. Build and run them with host-only pin and clock adapters. Preserve selected stepper behavior, separate alternate DC coverage and all independent physical inhibits. Cover the commissioning reachability issue explicitly.

**Verify.** Observe phases or duty changes on a recording sink, then zero outputs on boot, disarm and fault. The normal unqualified image must remain unable to energize a motor. Show compiled owner code and actual host calls, not only a preprocessor check.

Include the native body suite with `stepper_tests.cpp`, `motor_heartbeat_tests.cpp`, `guarded_body_tests.cpp` under `code/firmware/body/tests/`.

```sh
uv run --no-sync pytest -q -ra tests/test_stepper_wroom_contracts.py \
  tests/test_dc_coast_output_path.py \
  tests/test_dc_motor_watchdog_contract.py \
  tests/test_body_drive_contracts.py
```

#### 6.6 Reproduce urgent failures below the Mac

**After** [6.5](#65-exercise-production-motor-code-with-virtual-outputs), [6.4](#64-check-end-to-end-serial-bounds-and-identity) · **Source** `code/firmware/body/lib/BodyControl/BodyControl.cpp`, `code/firmware/body/lib/CliffGuard/CliffGuard.cpp`, `code/firmware/body/lib/BodyControl/MotorHeartbeat.h`

Exercise real body control with fake time. Check each lane independently, bumper, IMU, touch, watchdog, disconnect, fuel and dock lockout. Vary the order of STOP, slow sensor updates and drive requests.

**Verify.** Test each configured time boundary at one tick before, at and after expiry, including clock rollover. A controller stall or bus failure stops further output in the model. Clearing a fault never replays old drive commands. Physical cutoff timing stays unmeasured.

Include the native body suite with `cliff_tests.cpp`, `mux_fault_propagation_tests.cpp`, `guarded_body_tests.cpp` under `code/firmware/body/tests/`.

```sh
uv run --no-sync pytest -q -ra tests/test_urgent_halt_boundaries.py \
  tests/test_drive_duration_contract.py \
  tests/test_motion_authority.py \
  tests/test_stop_transport_failure.py
```

#### 6.7 Validate setup, retained calibration and actuator limits

**After** [6.4](#64-check-end-to-end-serial-bounds-and-identity), [5.8](#58-model-grasp-lift-and-loss-separately) · **Source** `code/laptop/src/desk_robot/body_setup.py`, `code/laptop/src/desk_robot/calibration.py`, `code/scripts/calibrate_jaw_fsr.py`, `code/firmware/body/lib/BodyControl/StoredCalibrationCodec.h`

Use isolated configuration and stored records for simulated setup, relaunch and reset. Exercise genuine initialization and persistence decisions. Keep calibration bound to the device and measured condition. Validate malformed jaw inputs before device access (#2125).

**Verify.** Test missing, short, corrupt, wrong-owner and expired data, clock rollback and a failed write. A force-only capture cannot certify clearance. Recalibrate in rehearsal and retry without editing a build flag or granting real hardware permission.

Include the native body suite with `stored_cliff_calibration_tests.cpp`, `imu_yaw_capture_tests.cpp` under `code/firmware/body/tests/`.

```sh
uv run --no-sync pytest -q -ra tests/test_calibration_expiry.py \
  tests/test_calibration_atomic_write.py \
  tests/test_jaw_calibration.py \
  tests/test_body_setup.py
```

#### 6.8 Drive hardware discovery through a real consumer

**After** [6.4](#64-check-end-to-end-serial-bounds-and-identity), [5.10](#510-let-accessories-and-station-data-affect-a-decision) · **Source** `code/firmware/body/lib/AccessorySensors/AccessorySensors.cpp`, `code/firmware/body/lib/AccessorySensors/HapticPulse.h`, `code/laptop/src/desk_robot/aux.py`, `code/laptop/src/desk_robot/pet_aux.py`

Follow each active accessory from discovery bit to sample, normalized event and actual decision. Verify the accessory mask across reinitialization. Keep haptics and optional measurements scoped to supported profiles.

**Verify.** Inject unplug, saturation, unsuccessful clear, recovery without a fresh conversion and a failed haptic readback after a possible trigger. Verify proper evidence retirement, interlock timing and recovery. A missing optional device cannot create a positive observation.

Include the native body suite with `accessory_math_tests.cpp`, `optional_i2c_io_tests.cpp`, `haptic_pulse_tests.cpp`, `haptic_mcp_bus_tests.cpp` under `code/firmware/body/tests/`.

```sh
uv run --no-sync pytest -q -ra tests/test_aux_telemetry.py \
  tests/test_sensor_numeric_contract.py \
  tests/test_aux_context_freshness.py
```

#### 6.9 Verify the head and room station as independent devices

**After** [6.4](#64-check-end-to-end-serial-bounds-and-identity), [3.7](#37-make-eyes-and-voice-reflect-the-same-state) · **Source** `code/firmware/head/overlay/robot_bridge.cc`, `code/firmware/room_station/src/main.cpp`, `code/firmware/dock/src/main.cpp`, `code/laptop/src/desk_robot/room_station.py`

Replay the compatible audio, camera, expression, telemetry, beacon and station frames. Preserve capture ownership and buffer release under cancellation. Bind each reading to the correct source clock and identity. Validate host verifier arguments before executing checks (#2123).

**Verify.** Reboot the station mid-frame, disconnect during a snapshot and duplicate a dock signal. Verify no mixed sample or phantom arrival. Head speech can continue during station loss. Restart and demonstrate a permitted sensor influencing an actual decision.

```sh
uv run --no-sync pytest -q -ra tests/test_room_contracts.py \
  tests/test_room_station_usb_framing.py \
  tests/test_room_station_failure_isolation.py \
  tests/test_dock_contracts.py \
  firmware/head/tests/test_face_speech_pcm.py \
  firmware/head/tests/test_sense_rx_overflow.py \
  firmware/head/tests/test_boot_privacy_pressdown.py \
  tests/test_ci_room_station_sanitizers.py
```

#### 6.10 Repair the builder and developer path

**After** [6.2](#62-check-voltages-reset-behavior-and-load-cases), [6.6](#66-reproduce-urgent-failures-below-the-mac), [6.7](#67-validate-setup-retained-calibration-and-actuator-limits), [6.8](#68-drive-hardware-discovery-through-a-real-consumer), [6.9](#69-verify-the-head-and-room-station-as-independent-devices) · **Source** `code/README.md`, `docs/README.md`, `docs/PRODUCT.md`, `docs/HARDWARE.md`, `docs/hardware/wiring.md`, `docs/brain-map.html`

Remove obsolete commands and links only after preserving still-required checks. Update the current brain map and handbook to match the integrated code. Walk the build from inventory through cable orientation, drawing scale, flashing order, startup, controls and recovery.

**Verify.** From a clean tree, check guide links and paths, render reference dimensions against selected parts, verify documented CLI help and dry-run safe examples. Stop the software rehearsal before live power or device writes. Mark any missing drawing or procedure by name.

```sh
uv run --no-sync pytest -q -ra tests/test_integration_contracts.py \
  tests/test_cad_metric_scale.py \
  tests/test_speaker_aperture.py \
  tests/test_dock_passive_geometry.py
```

</details>

### Phase 7. Reproduce the complete experience

**Demonstrate before leaving this phase.** A clean checkout reproduces the automatic replays and the owner can use the actual local model. Every claim points to the revision and type of evidence.

<details>
<summary>Open 7 steps, dependencies and test commands</summary>

#### 7.1 Give repeatable scenarios one entry point

**After** [3.10](#310-replay-the-complete-correction-without-hints), [4.12](#412-protect-later-prompts-and-close-the-privacy-loop), [5.11](#511-rehearse-handoff-without-attaching-a-board), [6.10](#610-repair-the-builder-and-developer-path) · **Source** `code/scripts/verify_system.py`, `.github/workflows/host-verification.yml`, `code/laptop/src/desk_robot/runtime.py`

Group whole-session replays in the existing runner with a clear hardware-free invocation. Specify synthetic input, seed, event order and a temporary workspace. Use the application’s entry points. Isolate clocks, fixture data and fake networks. Keep builds as distinct report sections.

**Verify.** Run twice from clean directories without hardware, credentials, a camera or a live model. Normalized event order and outcomes must agree. Inject one deliberate expected-result error and verify the command fails and points to the responsible event.

```sh
uv run --no-sync pytest -q -ra tests/test_verify_system.py \
  tests/test_verification_report_paths.py \
  tests/test_ci_collection_scope.py
```

#### 7.2 Replay whole failures across components

**After** [7.1](#71-give-repeatable-scenarios-one-entry-point) · **Source** `code/laptop/src/desk_robot/runtime.py`, `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/controller.py`, `code/laptop/src/desk_robot/simulator.py`

Use [V12](#order-of-work-and-independent-proof) for the combined experiment and scorer.

Run the scenario matrix below. Vary the order of interruption, service outage, permission loss, peripheral faults and late completion. Include an uninterrupted positive case beside every denial or cancellation.

**Verify.** Collect one chronological trace per synthetic case. Confirm no stale write, duplicate reply, unauthorized dispatch, hidden answer or phantom completion. Repeat with altered delays and a second seed. Preserve minimized regressions in the owner’s suite.

```sh
uv run --no-sync pytest -q -ra tests/test_single_pet_brain_e2e.py \
  tests/test_first_unit_navigation_replay.py \
  tests/test_stop_transport_failure.py \
  tests/test_omni_duplex_smoke.py
```

#### 7.3 Judge a real local pet

**After** [7.1](#71-give-repeatable-scenarios-one-entry-point) · **Source** `code/laptop/src/desk_robot/speech_adapters.py`, `code/laptop/src/desk_robot/pet_brain.py`, `code/laptop/src/desk_robot/conversation.py`, `code/laptop/src/desk_robot/simulator.py`

Run the [talk-while-investigating comparison](#one-pet-can-talk-while-it-investigates) against the original path and proposed replacement. Record which improvement came from upstream and which came from connecting it to Pip. Use the installed local model and normal speech stack with the interactive app. Test both views, unscripted follow-ups, two contrasting characters and a cold restart. Use the evaluation protocol below. Keep real human audio out of automated tests and reports.

**Verify.** Compare an ordinary question, a spontaneous opener, an intentional silence and a correction during a tool. Classify a perception miss, poor planning, late device output and a storage error separately. Do not count a scripted response as model evidence.

```sh
uv run --no-sync pytest -q -ra tests/test_upstream_brain_contracts.py \
  tests/test_live_voice_events.py \
  tests/test_single_pet_brain_e2e.py
```

#### 7.4 Measure responsiveness and context cost

**After** [7.2](#72-replay-whole-failures-across-components), [7.3](#73-judge-a-real-local-pet) · **Source** `code/laptop/src/desk_robot/brain_context.py`, `code/laptop/src/desk_robot/speech_adapters.py`, `code/laptop/src/desk_robot/streamed_ollama.py`, `code/laptop/src/desk_robot/vision_admission.py`

Compare the integrated baseline with the candidate using the same model revision, host, scenes, decoding settings and cache conditions. Measure time to visible reaction, silence after interruption, first sound, useful result, tokens, repeated reads and peak resource use.

**Verify.** Remove redundant tool descriptions and repeated sensor or memory reads only where the comparison supports it. Verify answer quality, freshness, correction handling and privacy are retained. Report raw counts and spread. If no comparable baseline exists, label the first run a baseline.

```sh
uv run --no-sync pytest -q -ra tests/test_brain_context.py \
  tests/test_streamed_ollama_http_cleanup.py \
  tests/test_vision_call_admission.py
```

#### 7.5 Exercise long sessions, recovery and teardown

**After** [7.2](#72-replay-whole-failures-across-components) · **Source** `code/laptop/src/desk_robot/runtime.py`, `code/laptop/src/desk_robot/api_lifecycle.py`, `code/laptop/src/desk_robot/memory_worker.py`, `code/laptop/src/desk_robot/vision_admission.py`, `code/laptop/src/desk_robot/live_voice_events.py`

Cycle startup, permissions, viewing source, interruptions, model loss, busy storage and shutdown. Advance the test clock through reminders, Quiet, retention and expiry. Also run a sustained local interactive session with ordinary service latency.

**Verify.** Check pending tasks, file handles, queue depth, repeated events and memory use before and after repeated cycles. No unbounded accumulation, failure to release the camera, duplicate voice worker or unexpected reconnect. Restart recovers valid user requests and project progress. Neither can replay an interrupted device action.

```sh
uv run --no-sync pytest -q -ra tests/test_api_lifespan_cancellation.py \
  tests/test_vision_worker.py \
  tests/test_memory_worker_shutdown.py \
  tests/test_live_voice_shutdown.py
```

#### 7.6 Build and inspect the same revision

**After** [7.4](#74-measure-responsiveness-and-context-cost), [7.5](#75-exercise-long-sessions-recovery-and-teardown) · **Source** `code/scripts/verify_system.py`, `code/scripts/build_head.sh`, `.github/workflows/host-verification.yml`, `code/toolchain-lock.json`

Run the full matrix described below from a clean combined revision, including the exact overlay and pinned source versions. Keep CI receipts tied to their real tested SHA. Distinguish platform-specific CI from local results.

**Verify.** Fail visibility if a skipped group, missing model evaluation, stale report or incorrect board masquerades as coverage. Recheck unresolved comments and fresh default-branch changes. Repeat affected tests and final integrated checks on any replacement candidate.

```sh
uv run --no-sync pytest -q -ra tests/test_ci_lane_concurrency.py \
  tests/test_ci_python_dependencies.py \
  tests/test_ci_upstream_fixture.py \
  tests/test_verify_sense_ci_assets.py
```

#### 7.7 Prepare the handoff without merging

**After** [7.6](#76-build-and-inspect-the-same-revision) · **Source** `docs/BRAIN.md`, `docs/brain-map.html`, `docs/PRODUCT.md`, `docs/HARDWARE.md`, `code/README.md`

Have a reviewer start Pip from the guide, diagnose a missed reminder using only the pet controls, restore character settings, reproduce a fault and close the app. Compare every changed or deleted path to the plan. Remove superseded helpers, redundant tests and stale instructions after preserving unique behavior.

**Verify.** Produce a revision-pinned report with commands, exact outcomes, open defects and retest steps. Identify work that is software-complete, physically unmeasured or blocked by missing evidence. Keep the PR open for a separate merge decision.

```sh
uv run --no-sync pytest -q -ra tests/test_integration_contracts.py \
  tests/test_upstream_brain_contracts.py \
  tests/test_server_overlay_inventory.py
```

</details>

## First run with one virtual pet

From the repository root, start with the bundled single-pet preset. The readiness check can create missing local secrets. Keep them private.

```sh
cd code
uv sync --extra dev --python 3.11 --locked
uv run --no-sync desk-robot launch --check-only
uv run --no-sync desk-robot launch
```

For voice without a browser, use `uv run --no-sync desk-robot launch --no-browser`. Follow the [Mac voice and acoustic checks](BRAIN.md#talk-to-the-virtual-pet-on-a-mac). Check the reported model and speech endpoints. A reachable endpoint still needs the selected model and voice installed. With Ollama already installed, `launch --start-ollama` can start its server. No cloud fallback is selected. Motion starts off.

In the browser, select the virtual desk and enable its camera. Ask about the keys. Use **Move Keys** or **Hide Keys**, ask again and interrupt during playback. Try turning off the camera while it looks. Expect the old observation to be discarded. Switch bodies and check that a saved project survives while movement remains off. Use typed turns when on-device recognition is unavailable. Repeat with a real microphone, local inference and audible playback before drawing conclusions about response time.

### Inspect a placement request before moving

In the interactive simulator use the operator credential to `POST /v1/robots/{robot_id}/pickup/preview`.
The response identifies one virtual camera frame, the request, and separate pixel observations
for the object and landmark. The request below exercises the missing mug detector.

```json
{"target":"key","color":"red","destination":{"relation":"beside","target":"mug"}}
```

Use `block` as the visible landmark control. `both_visible` means two distinct image boxes.
A hidden block produces `camera_not_seen`. A mug returns `unsupported_label`.
An intervening desk edit, newer frame or STOP invalidates the pending observation.
No motion permit is consumed or issued. Keep the destination off the motion tool until
metric placement, contact, transport and retreat work together. The ordinary pickup
still returns the item in place and rejects destination fields.

## Whole-session scenarios

Start each scenario from a known state. Use the actual application, routes, memory and scheduler. Inject synthetic stimuli only at the boundary being tested. The evaluator can see world truth and order events. The brain receives only available evidence. Save fixture IDs, seed, model settings and relative event order without private content.

| Run | Stimulus and disruption | What must be observable |
| --- | --- | --- |
| S01 · Bootstrap | Clean folder, no physical transports. Start the app, reopen its view, restart the service. | One pet, no duplicated listeners, saved character, clear sensor indicators and Motion initially off. |
| S02 · Conversation | Ask about the keys while Pip is looking. Compare a brief appearance with a persistent change and ask about past and present separately. Interrupt with “the red ones” during synthesis. Deliver the old result last. | The old output ends, the complete correction survives, only the new reply can play and the old target cannot overwrite the new one. |
| S03 · Agency | Use a quiet desk, an unfinished idea, a novel event and a familiar event. Include the [week-long game](./pip-storyboard.html) and a return on day 15 with a controlled clock. Confirm that Pip can build on a prior round after the diagnostic history expires. Compare two characters and two levels of inferred focus. | Inspect the context and allowed choices. A voluntary wait is legitimate. A bridge error presented as a thoughtful silence is a failure. |
| S04 · Hard interruptions | Trigger a tool and then speech, timed Quiet, Mic Mute, Motion Off and STOP in separate runs. | Each control has its own effect. Explicit Quiet persists to its deadline. STOP cancels promptly even with an unresponsive model. A muted microphone contributes no new sound. |
| S05 · Memory | Mention an exam, create a key reminder, correct the text, give mixed feedback on one action, add six unrelated thoughts, sleep overnight and reopen the app. Select the rated outcome for local review after a newer private interaction. | The temporary idea, durable request, habit and character have independent lifetimes. The corrected fact is attributable. Resetting the habit leaves the character intact. The reviewer sees only the selected evidence and can propose a change without applying it. |
| S06 · Delivery | Arm a real reminder, show virtual keys, then an uncertain live sighting and finally an eligible observation. Lose the connection during speech. | Only qualifying evidence advances the request. Uncertain playback permits one discreet follow-up. A retired audio callback cannot complete a newer request. |
| S07 · Forget | Withdraw permission while a lookup and a selected review are running. Forget a linked episode, wait for a delayed write and restart. | No deleted fact in retrieval, later prompt, habit, export, review or pending response. Reopening the old selection reveals nothing. An unrelated entry remains retrievable. |
| S08 · Protocol | Retry one event after a simulated bridge timeout. Send malformed MCP arguments, then a valid status call. | Exactly one effect for the valid event. The bad call fails with a matching ID. Status recovers. The session never acquires motion authority. |
| S09 · Search | Use two similar keys. Repeat “that one” with clear, ambiguous and unavailable gaze. Hide keys behind an obstacle, move them, place red tape nearby, then allow the correct viewpoint. | Pip can search, ask or report uncertainty. No claim from red pixels, a hidden scene label or a stale viewing position. Demonstrate a genuine successful search separately. |
| S10 · Travel | Permit a short approach. Freeze one wheel, move an obstacle and simulate being lifted in separate variants. | The changed evidence stops the job. A new observation and fresh authority are necessary after relocation. No automatic reuse of old pulses. |
| S11 · Handling | Let Pip investigate an object first. Then explicitly request pickup. Repeat for a key, candy, the wrong key, a moved mug, an empty jaw and a slipping object. | No unsolicited grasp. Each claimed lift or release has fresh supporting evidence. Loss during a lift is visible in the final job report. |
| S12 · Dock | Trigger low energy, show the wrong tag, then the correct one. Test conflicting contact, stale IR, interrupted approach and correct seating. | No motion on retired evidence. Distinguish a visible dock, alignment, contact, seat and simulated positive charging current. |
| S13 · Optional input | Remove a sensor and stop the station mid-sample. Try a stale event, reconnect and present a new event. Compare one tap detected on three channels with two distinct taps. | Unrelated functions survive, stale data do not appear current and the newly available behavior can run without a restart. |
| S14 · Body swap | After two weeks of play, connect an empty desk, then reopen the virtual game. Ask about the nickname and the location. Retry old input and try a different pet ID. | Pip remembers “the mayor” and the unfinished game, never invents a physical block and keeps one copy of the real request. Old commands and device credentials stay behind. No other pet gains access. |
| S15 · Recovery | While the model is unavailable, make a reminder due. Restore the same model, sustain several turns, then quit during a pending lookup. | No provider switch, repeated notification or false success. Shutdown releases owned resources. Restart has only legitimate pending work. |

### Evaluate natural interaction without prescribing a personality

Use deterministic tests for invariants and live evaluation for judgment. Choose the same freely editable character and scenario inputs for each baseline and candidate pair. Repeat with a contrasting character. Change wording and scene order between pairs. Keep prompts, target labels and expected answers out of the pet’s hidden context.

| Dimension | What to record | How to interpret it |
| --- | --- | --- |
| Grounding | Current sighting, remembered fact, unsupported claim or explicit uncertainty | Read the trace before blaming the model. An invented completed action is a defect. |
| Agency | Choice to investigate, ask, express, wait or speak and the evidence available | Score usefulness in context. No quota for unsolicited speech, silence, tool calls or number of turns. |
| Interruption | Onset to listening eyes, confirmed speech to last obsolete audio, final speech input to first useful output | Measure at the renderer and audio sink. Keep cold startup, warm response and tool delay separate. |
| Memory | Correct retrieval, false recall, changed preference and requested deletion | Inspect the owner’s view and the next prompt. Distinguish a retrieval failure from a bad answer based on correct retrieval. |
| Efficiency | Input and output tokens, number of calls, discarded work, service time, queue depth and memory use | Prefer provider counts. Label estimates and missing data. A faster wrong answer is a regression. |

For a starting evaluation, try five rewordings of each core interaction with each of two characters. Keep a per-case tally of appropriate, questionable and incorrect behavior and review disagreements against the evidence. Use a separate repeated timing run on the same machine for latency. Report sample counts, median, range and tail values when the sample supports them. Never turn an unmeasured target into a product claim.

A privacy disclosure, unauthorized actuation, missed STOP, silent duplicate durable write or unsupported claim of completed physical work requires a fix and replay. Treat inconsistent charm, word choice or topic selection as owner feedback. Change habits or prompts before adding new restrictions.

## Local verification and CI

Run `virtual` for phases 1–7, including deterministic S01–S15 examples. The broader `all` workflow needs firmware toolchains and other pinned prerequisites. Run real-model and microphone evaluations separately. Use fresh report paths outside the checkout.

From `code/`, run the following checks after installing the dependencies.

```sh
(
set -eu
uv run --no-sync ruff check laptop/src laptop/server/overlay laptop/server/*.py tests scripts firmware/head/*.py firmware/head/tests
uv run --no-sync pytest -q -ra tests firmware/head/tests
reports="$(mktemp -d)"
reports="$(cd "$reports" && pwd -P)"
uv run --no-sync python scripts/verify_system.py --suite body --report "$reports/body.json"
uv run --no-sync python scripts/verify_system.py --suite all --report "$reports/all.json"
uv run --no-sync python scripts/verify_system.py --suite virtual --report "$reports/virtual.json"
)
```

Stop a failed command and diagnose it before attributing a result to later steps. Use separate fresh paths for reruns. Use the pinned Linux OpenCV package only on the supported runner. Keep local platform differences visible. Recheck exact installed versions in the lock files and workflow before running.

| Evidence | Required observation | What remains outside it |
| --- | --- | --- |
| Host tests and lint | Python, overlay, native head fixtures, Mac conversation and memory with named skips and fixture revisions | Actual user experience and physical I/O |
| Body host suite | Native sanitizer run including cutoff, motors, clock, bus, cliff, pulse, stored records and reply boundaries | Real power and braking distance |
| Body builds | Compare esp32_full, esp32_stepper, esp32_dc_full, esp32_vl53l0x_bench, esp32_servo_center_bench and esp32dev with the current build list | No board is flashed or armed |
| Head, station and dock | Pinned Sense build, both room profiles plus host suite, all declared dock IDs. Identify local-only variants by name. | Mounted mic, speaker, camera, station optics and electrical contact |
| Virtual replay | Scene IDs, software versions, normalized event order, actual versus expected outcomes and controlled failures | Real model judgment and actual dynamics |
| Local interactive evaluation | Real input, model identity and settings, owner observations, repeated measurements and failure examples | Physical readings and general guarantees |
| Final candidate | Clean worktree before and after, SHA, full diff, latest default comparison, review disposition and checks for that SHA | Approval to merge or buy remains separate |

If the default branch advances, compare changes against the owner and tests named in each step. Replay affected cases and the integrated checks on the replacement revision. If a runner is unavailable, preserve the command, exact dependency and missing result. Continue independent work. Never carry a passing label across a changed source SHA.

## Deferred

The desktop companion is the test and operator surface for this release. Keep its face, expandable world, status, correction controls and background lifecycle usable. A standalone personal-assistant product, general workflow studio and unrelated app integrations can wait.

Connecting physical boards and running Antigravity plugins come later. Actual assembly wiring, cutoff timing, voltage sag, heat, acoustic feedback, optical alignment, loaded stopping distance, grasp and charging still require [physical measurements](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/docs/records/physical-trials.csv). Software can establish consistency and reproduce failure modes but cannot guarantee zero defects or a safe physical build.

Multi-pet scheduling and social behavior come after the single-pet experience works. Preserve separate robot identities, device routing and private stores throughout.
