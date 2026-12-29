# One desk robot that listens, remembers and acts

Build one pet that can follow a changing conversation while it sees, thinks, moves and responds. If you interrupt “I saw your keys…” with “The red ones, by the laptop,” it should stop the old reply, keep the goal, change its search and tell you what it actually found.

**Planning document for [PR #2081](https://github.com/hungngodev/desk-robot-remix/pull/2081).** The steps and session scenarios below describe work to verify. For current behavior, see the [brain guide](./BRAIN.md).

**Goal for #2081. Finish the Mac pet even if you never build a body.** You should be able to live with it, test it and tune it entirely on the Mac. If you connect hardware later, you keep the same pet. Antigravity is optional future work.

**Design decision for every phase.** Build on the best maintained work we can verify. Spend custom engineering on the experience that emerges when conversation, memory, vision and the body work together. In the keys example, the useful improvement is that Pip can keep listening while it looks, change its mind when corrected and revisit an unfinished search without repeating an old action.

**Start here** — [One pet across bodies](#what-stays-the-same-when-the-body-changes) · [Review an interaction](#reviewing-a-selected-interaction) · [Pip’s projects](#interests-and-projects) · [A week with Pip](#a-week-with-one-pet) · [Try the storyboard](./pip-storyboard.html) · [Current gaps](#what-needs-work-on-this-revision) · [How to choose what to reuse](#how-to-choose-what-to-reuse) · [Branch comparison](#starting-point) · [Open PRs](#open-prs-to-check-before-coding) · [65 implementation steps](#implementation-and-testing-roadmap) · [First launch](#first-run-after-the-launch-work-lands) · [15 session tests](#whole-session-scenarios) · [Local verification](#local-verification-and-ci)

## Implementation checkpoint

The [current signal flow](./BRAIN.md#what-pip-can-tell-from-a-tap-a-sound-and-two-images) describes how a tool answer reaches Pip. [Launch one virtual pet](#first-run-after-the-launch-work-lands) or [run the deterministic suites](#local-verification-and-ci). The original review below is a historical comparison. Its open PR list and proposed interfaces describe that earlier revision.

| What to exercise | Executable examples | What the examples leave open |
| --- | --- | --- |
| [3D desk](../code/README.md#inspect-the-3d-desk), camera isolation and restart | [Onboard and operator images](../code/tests/test_desk_lab.py) and [sensor cadence](../code/tests/test_virtual_sensor_parity.py) | Contact dynamics, true optics, electrical limits and fitted calibration |
| Startup, interruption, agency and Quiet | [S01–S04](../code/tests/test_phase7_virtual_sessions.py) and [voice decisions](../code/tests/test_phase3_voice_and_initiative.py) | Natural timing, personality and barge-in with a real local model, microphone and speaker |
| Private recall, delivery, forgetting, protocol and concurrent tools | [S05–S08](../code/tests/test_phase7_virtual_sessions.py) and [tool calls](../code/tests/test_phase4_tools_and_memory.py) | Real provider tool choice, uncertain spoken delivery, authentic timing of fitted sensors |
| Finding, moving, handling and docking | [S09–S12](../code/tests/test_phase7_virtual_sessions.py) and [desk and handoff](../code/tests/test_phase5_virtual_desk_and_handoff.py) | Detector benchmarks, measured traction, grip, braking and charging |
| Missing sensors, identity and recovery | [S13–S15](../code/tests/test_phase7_virtual_sessions.py) and [interfaces](../code/tests/test_phase6_device_interfaces_and_docs.py) | A real body swap, device loss under load and extended local-model runs |

Each scenario has an automated example. Several examples exercise a component in isolation. Use the detailed scenario table below to compare actual results before claiming full-session coverage.

<details>
<summary>Open issue map at the review of d36145ab · 78 issues</summary>

GitHub owns the live status. These groups locate the remaining work and the evidence to look for. The [physical trial record](./records/physical-trials.csv) is for measurements on an identified unit. No issue closes solely because the virtual suite passes.

| Owner | Issues | Next evidence |
| --- | --- | --- |
| Body firmware | [#1407](https://github.com/hungngodev/desk-robot-remix/issues/1407) [#1137](https://github.com/hungngodev/desk-robot-remix/issues/1137) | Demonstrate both actuator paths in the production build, a separate disconnected DC test and safe defaults. Compiling both branches leaves the output decision fixed at build time. |
| Drive and localization | [#633](https://github.com/hungngodev/desk-robot-remix/issues/633) [#565](https://github.com/hungngodev/desk-robot-remix/issues/565) [#745](https://github.com/hungngodev/desk-robot-remix/issues/745) [#1099](https://github.com/hungngodev/desk-robot-remix/issues/1099) [#179](https://github.com/hungngodev/desk-robot-remix/issues/179) [#187](https://github.com/hungngodev/desk-robot-remix/issues/187) [#186](https://github.com/hungngodev/desk-robot-remix/issues/186) [#190](https://github.com/hungngodev/desk-robot-remix/issues/190) [#171](https://github.com/hungngodev/desk-robot-remix/issues/171) | Bound curvature error in software. Measure wheel dimensions, reset isolation, cutoff, bumper response, optical interference, pickup, stopping and return on a fitted unit. |
| Camera and perception | [#795](https://github.com/hungngodev/desk-robot-remix/issues/795) [#512](https://github.com/hungngodev/desk-robot-remix/issues/512) [#180](https://github.com/hungngodev/desk-robot-remix/issues/180) [#170](https://github.com/hungngodev/desk-robot-remix/issues/170) [#119](https://github.com/hungngodev/desk-robot-remix/issues/119) [#32](https://github.com/hungngodev/desk-robot-remix/issues/32) [#24](https://github.com/hungngodev/desk-robot-remix/issues/24) | Pin the detector and dataset and compare false positives. Record the installed sensor, optics, intrinsics, stream stability and exposure timing. |
| Head and sound | [#513](https://github.com/hungngodev/desk-robot-remix/issues/513) [#507](https://github.com/hungngodev/desk-robot-remix/issues/507) [#499](https://github.com/hungngodev/desk-robot-remix/issues/499) [#491](https://github.com/hungngodev/desk-robot-remix/issues/491) [#220](https://github.com/hungngodev/desk-robot-remix/issues/220) [#185](https://github.com/hungngodev/desk-robot-remix/issues/185) [#184](https://github.com/hungngodev/desk-robot-remix/issues/184) [#177](https://github.com/hungngodev/desk-robot-remix/issues/177) [#47](https://github.com/hungngodev/desk-robot-remix/issues/47) | Confirm parts and power under load. Measure fitted speaker, mic, echo and interruption with the native session active. |
| Touch and accessories | [#1096](https://github.com/hungngodev/desk-robot-remix/issues/1096) [#627](https://github.com/hungngodev/desk-robot-remix/issues/627) [#622](https://github.com/hungngodev/desk-robot-remix/issues/622) [#521](https://github.com/hungngodev/desk-robot-remix/issues/521) [#519](https://github.com/hungngodev/desk-robot-remix/issues/519) [#188](https://github.com/hungngodev/desk-robot-remix/issues/188) [#162](https://github.com/hungngodev/desk-robot-remix/issues/162) [#150](https://github.com/hungngodev/desk-robot-remix/issues/150) | Check wiring and recovery guidance, timeout and disconnected states. Verify fitted touch, display and haptic behavior and the sensor claims against the selected modules. |
| Handling | [#1102](https://github.com/hungngodev/desk-robot-remix/issues/1102) [#1097](https://github.com/hungngodev/desk-robot-remix/issues/1097) [#524](https://github.com/hungngodev/desk-robot-remix/issues/524) [#522](https://github.com/hungngodev/desk-robot-remix/issues/522) [#189](https://github.com/hungngodev/desk-robot-remix/issues/189) [#176](https://github.com/hungngodev/desk-robot-remix/issues/176) [#172](https://github.com/hungngodev/desk-robot-remix/issues/172) | Verify divider faults, servo signals, loss of hold, jaw force, clearance and loaded endpoints. Record key and candy separately. |
| Energy | [#1104](https://github.com/hungngodev/desk-robot-remix/issues/1104) [#1062](https://github.com/hungngodev/desk-robot-remix/issues/1062) [#527](https://github.com/hungngodev/desk-robot-remix/issues/527) [#487](https://github.com/hungngodev/desk-robot-remix/issues/487) [#182](https://github.com/hungngodev/desk-robot-remix/issues/182) [#157](https://github.com/hungngodev/desk-robot-remix/issues/157) [#156](https://github.com/hungngodev/desk-robot-remix/issues/156) [#94](https://github.com/hungngodev/desk-robot-remix/issues/94) [#72](https://github.com/hungngodev/desk-robot-remix/issues/72) [#25](https://github.com/hungngodev/desk-robot-remix/issues/25) | Match the pack, thermistor, charger, switch, capacitance and shunt. Measure temperatures, pack voltage, SoC and signed current through faults. |
| Dock | [#1098](https://github.com/hungngodev/desk-robot-remix/issues/1098) [#556](https://github.com/hungngodev/desk-robot-remix/issues/556) [#490](https://github.com/hungngodev/desk-robot-remix/issues/490) [#191](https://github.com/hungngodev/desk-robot-remix/issues/191) [#181](https://github.com/hungngodev/desk-robot-remix/issues/181) [#169](https://github.com/hungngodev/desk-robot-remix/issues/169) | Check fit, contact mechanics and switch levels. Prove tag placement, IR and alignment before electrical charging trials. |
| Station | [#1089](https://github.com/hungngodev/desk-robot-remix/issues/1089) [#1000](https://github.com/hungngodev/desk-robot-remix/issues/1000) [#840](https://github.com/hungngodev/desk-robot-remix/issues/840) [#563](https://github.com/hungngodev/desk-robot-remix/issues/563) [#531](https://github.com/hungngodev/desk-robot-remix/issues/531) [#529](https://github.com/hungngodev/desk-robot-remix/issues/529) [#200](https://github.com/hungngodev/desk-robot-remix/issues/200) | Check air and optical paths, radar radio state, USB power and partial-power behavior. Trace a fresh sample through the physical transport. |
| Parts and assembly | [#297](https://github.com/hungngodev/desk-robot-remix/issues/297) [#192](https://github.com/hungngodev/desk-robot-remix/issues/192) [#183](https://github.com/hungngodev/desk-robot-remix/issues/183) [#178](https://github.com/hungngodev/desk-robot-remix/issues/178) [#175](https://github.com/hungngodev/desk-robot-remix/issues/175) [#174](https://github.com/hungngodev/desk-robot-remix/issues/174) [#145](https://github.com/hungngodev/desk-robot-remix/issues/145) [#131](https://github.com/hungngodev/desk-robot-remix/issues/131) [#83](https://github.com/hungngodev/desk-robot-remix/issues/83) [#46](https://github.com/hungngodev/desk-robot-remix/issues/46) [#19](https://github.com/hungngodev/desk-robot-remix/issues/19) | Verify part provenance and actual quantities, total delivered cost, print pack, mux and sensor fit, battery restraint and a complete build against one unit ID. |
| Later expansion | [#194](https://github.com/hungngodev/desk-robot-remix/issues/194) [#193](https://github.com/hungngodev/desk-robot-remix/issues/193) | Qualify the first unit before measuring five stationary pets. Keep per-pet behavior independent. |

</details>

## Starting point

**Reviewed baseline.** [PR #2081](https://github.com/hungngodev/desk-robot-remix/pull/2081) was reviewed at [488b60b6](https://github.com/hungngodev/desk-robot-remix/commit/488b60b6a253931cb8c94e721d18bdb1dbf8df34). [a19ced55](https://github.com/hungngodev/desk-robot-remix/commit/a19ced5548b144b04e2a3f3eba5cc304fe8d13e9) integrated the default branch. [Compared with f19bb403](https://github.com/hungngodev/desk-robot-remix/compare/f19bb403f5484b05ba328a25cd17a41a56e1f887...488b60b6a253931cb8c94e721d18bdb1dbf8df34), the PR was 38 commits ahead and zero behind. All six [checks](https://github.com/hungngodev/desk-robot-remix/pull/2081/checks) passed, including [five host and firmware jobs](https://github.com/hungngodev/desk-robot-remix/actions/runs/52180074437).

**Start from GitHub.** Check the latest PR head and preserve any local edits before updating your checkout. Verify the existing merge. The 18 follow-up PRs listed below were still open at this review. The source review and the [15 session tests](#whole-session-scenarios) describe different levels of evidence. The latter still need execution on the final candidate.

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

## How the new changes affect the plan

**Verify the integrated branch before changing it.** The items below explain which changes from each parent must survive. They describe the earlier comparison. Use the linked regression cases to find any behavior still missing at the latest head. Reconcile again only if the default branch advances.

At this snapshot the default branch contains #2082–2102 and #2104–2121. [#2108](https://github.com/hungngodev/desk-robot-remix/pull/2108) replaces the closed [#2103](https://github.com/hungngodev/desk-robot-remix/pull/2103). This includes nine merges since the earlier comparison. Keep their tests when resolving the shared files. Recheck the 18 open changes below at implementation time.

| Area | What to keep from the new work | How to catch a bad integration |
| --- | --- | --- |
| Private memory | [#2084](https://github.com/hungngodev/desk-robot-remix/pull/2084) adds `native_heard_turn` to the same [SQLite insert](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/src/desk_robot/memory.py#L1715) where renovation adds `last_access_at` and `access_count`. Preserve all three across creation and upgrade. | Say the same words on two turns. Recall the earlier turn once and exclude the one in progress. Check access counts, restart and try again. Cancel a read while storage is busy and confirm capacity returns only when it ends. |
| Recall and editing | Keep the new three-part speaker, day and query result from [#2093](https://github.com/hungngodev/desk-robot-remix/pull/2093) in both the operator and brain paths. Retain edit attribution. Preserve [missing database handling](https://github.com/hungngodev/desk-robot-remix/pull/2104) and compare [#2110](https://github.com/hungngodev/desk-robot-remix/pull/2110) for invalid files. | Ask both routes what you said yesterday. Compare results with an edited episode. A missing or invalid store must give a clear, private error without silently creating an empty replacement. |
| Speech and feedback | Keep [session rebinding](https://github.com/hungngodev/desk-robot-remix/pull/2099), [timed Quiet across restart](https://github.com/hungngodev/desk-robot-remix/pull/2090), and [feedback after transmission](https://github.com/hungngodev/desk-robot-remix/pull/2089). Preserve prompt cancellation and release of revoked tool work. | Interrupt before send, after send and during playback. Late receipts cannot teach a preference or finish the next reminder. Sleep and reconnect while Quiet is active. |
| Tool and sensor context | Keep complete tool results, omit expired fuel, camera and room evidence, and retain useful recall on optional sensor loss. Carry both native and tool reply fixes from [#2101](https://github.com/hungngodev/desk-robot-remix/pull/2101) and [#2108](https://github.com/hungngodev/desk-robot-remix/pull/2108). Keep [#2113](https://github.com/hungngodev/desk-robot-remix/pull/2113). | Try 180 and 181 character questions, audio-only replies and a long sensor value at the prompt boundary. Keep a complete value with its unit or drop it. Expire a reading while the model thinks and retry the decision. |
| Model failures | Preserve [vision errors](https://github.com/hungngodev/desk-robot-remix/pull/2106). Adapt [#2112](https://github.com/hungngodev/desk-robot-remix/pull/2112) and [#2115](https://github.com/hungngodev/desk-robot-remix/pull/2115) to the existing [shared response path](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/code/laptop/src/desk_robot/speech_adapters.py#L559) where applicable. | Separate a valid empty plan, punctuation alone, malformed data and a provider error midstream. Only valid requests can run tools. Show an unavailable service honestly and recover on the next healthy turn. |
| Startup and controls | Check [spatial validation](https://github.com/hungngodev/desk-robot-remix/pull/2109), [startup ports](https://github.com/hungngodev/desk-robot-remix/pull/2111) and [pickup contact loss](https://github.com/hungngodev/desk-robot-remix/pull/2114) in the current owners. | Reject malformed position values, fail invalid startup before service side effects and preserve the reason for a lost grip through the operator response. |

### Open PRs to check before coding

Preserve the behavior of each applicable fix on the renovation branch. First try its regression against the integrated tree. Record whether the change was merged upstream, already covered, adapted or superseded and why. A matching file name cannot settle that decision. Keep unrelated changes with their owners.

| PR | Step | Case | Existing test module under `code/tests/` |
| --- | --- | --- | --- |
| [#2122](https://github.com/hungngodev/desk-robot-remix/pull/2122) | [4.6](#46-retrieve-useful-personal-context-locally) | Explicit “favourite colour” recall | `test_voice_context_route_refactor.py` |
| [#2123](https://github.com/hungngodev/desk-robot-remix/pull/2123) | [6.9](#69-verify-the-head-and-room-station-as-independent-devices) | Room verifier rejects bad arguments before a build | `test_ci_room_station_sanitizers.py` |
| [#2124](https://github.com/hungngodev/desk-robot-remix/pull/2124) | [4.10](#410-expose-explanations-habits-and-undo) | Shortened attention transcript stays labeled | `test_attention.py` |
| [#2125](https://github.com/hungngodev/desk-robot-remix/pull/2125) | [6.7](#67-validate-setup-retained-calibration-and-actuator-limits) | Bad jaw setup input never opens a device | `test_body_setup.py` |
| [#2126](https://github.com/hungngodev/desk-robot-remix/pull/2126) | [3.5](#35-keep-audio-valid-and-responsive-under-load) | Short speech WAV rejected before encoding | `test_server_bridge.py` |
| [#2127](https://github.com/hungngodev/desk-robot-remix/pull/2127) | [3.5](#35-keep-audio-valid-and-responsive-under-load) | Recognition retry leaves the event loop responsive | `test_server_overlay_inventory.py` |
| [#2128](https://github.com/hungngodev/desk-robot-remix/pull/2128) | [2.7](#27-offer-one-local-launch-and-a-clean-shutdown) | Expected simulated motion refusal has a usable explanation | `test_cli_onboarding.py` |
| [#2129](https://github.com/hungngodev/desk-robot-remix/pull/2129) | [5.10](#510-let-accessories-and-station-data-affect-a-decision) | Stopped observation retires dock pin evidence | `test_pet.py` |
| [#2130](https://github.com/hungngodev/desk-robot-remix/pull/2130) | [2.3](#23-start-and-stop-one-live-pet) | A restarted pet wins over an old pause | `test_api_contracts.py` |
| [#2131](https://github.com/hungngodev/desk-robot-remix/pull/2131) | [3.10](#310-replay-the-complete-correction-without-hints) | Acknowledged duplicate speech does not refresh context | `test_native_omni_xiaozhi.py` |
| [#2132](https://github.com/hungngodev/desk-robot-remix/pull/2132) | [2.6](#26-connect-live-sound-and-webcam-inputs) | Blank vision model shows as unconfigured | `test_multimodal_api.py` |
| [#2133](https://github.com/hungngodev/desk-robot-remix/pull/2133) | [2.1](#21-create-an-isolated-one-pet-profile) | Separate simulation defaults with explicit path overrides | `test_config_contracts.py` |
| [#2134](https://github.com/hungngodev/desk-robot-remix/pull/2134) | [3.10](#310-replay-the-complete-correction-without-hints) | Typographic apostrophes in advice requests keep the text route | `test_native_omni_xiaozhi.py` |
| [#2135](https://github.com/hungngodev/desk-robot-remix/pull/2135) | [3.10](#310-replay-the-complete-correction-without-hints) | Conversion follow-ups avoid fresh sensor calls | `test_native_omni_xiaozhi.py` |
| [#2136](https://github.com/hungngodev/desk-robot-remix/pull/2136) | [3.10](#310-replay-the-complete-correction-without-hints) | Blank spoken transcript uses the available text estimate | `test_native_omni_xiaozhi.py` |
| [#2137](https://github.com/hungngodev/desk-robot-remix/pull/2137) | [3.5](#35-keep-audio-valid-and-responsive-under-load) | Literal model output survives the installed overlay | `test_xiaozhi_intent_guard.py` |
| [#2138](https://github.com/hungngodev/desk-robot-remix/pull/2138) | [5.10](#510-let-accessories-and-station-data-affect-a-decision) | One timeline filter for nonvisual evidence with camera off | `test_sensor_event_contract.py` |
| [#2139](https://github.com/hungngodev/desk-robot-remix/pull/2139) | [3.5](#35-keep-audio-valid-and-responsive-under-load) | A complete newline can release a long streamed reply | `test_streamed_ollama.py` |

## Recommended order for the software work

Start by confirming the integrated baseline on the same branch. Then make one real conversation work from input to feedback before expanding the world. Each row below describes a result to demonstrate. These are planned changes and checks.

| Order | What should work | What would disprove it |
| --- | --- | --- |
| 1. [Verify the merged changes](#phase-1-verify-the-merged-changes) | The combined revision preserves the new fixes above and every current single-pet entry point. Compare both parents, imports, deleted paths, fixtures and CI. | The current utterance appears as its own memory, a caller still expects an old return value, a deleted tool is still documented or a required test silently skips. |
| 2. [Launch one virtual pet](#phase-2-launch-one-virtual-pet) | Extend the existing CLI and runtime. One documented local launch opens Pip’s face, connects the chosen model and speech services, reports readiness and offers the two views. Use the virtual transport exclusively. | Missing model, denied webcam or busy microphone appears healthy, there is a silent provider switch, or the session opens a real board connection. |
| 3. [Connect voice and initiative](#phase-3-connect-voice-and-initiative) | Run the red-keys conversation through the real voice bridge. A single event ID connects input, model decision, tool attempts, observation, expression, speech, feedback and cancellation. | A late result wins, a second voice path responds, an old boot confirms new audio or a correction loses its first word. |
| 4. [Complete tools and memory](#phase-4-complete-tools-and-memory) | Exercise all seven brain tools, server plugins and device calls. Let a real request survive restart. Show what Pip tried, learned and forgot in the existing controls. | Malformed input causes a write, a retry duplicates an effect, an unrelated event receives feedback or forgotten material returns. |
| 5. [Give Pip a changing desk](#phase-5-give-pip-a-changing-desk) | Run the same interaction in a changing desk scene. Drive, turn, stop, search, pick up on request and return to the marked dock using real control decisions and simulated devices. | A command proves travel, a camera result survives a moved target, a stall reports arrival or seat contact alone proves charging. |
| 6. [Verify the device interfaces](#phase-6-verify-the-device-interfaces) | Build all supported targets and compare the selected configuration, pin and power records, packets and builder instructions. Run electrical and protocol fault cases. | A conflicting bus, out-of-range signal, missing ground, truncated reply or invalid guide command passes without explanation. |
| 7. [Reproduce the complete experience](#phase-7-reproduce-the-complete-experience) | From a clean checkout run the deterministic suite and a separate recorded evaluation of the real local model. Repeat after restart and a service outage. Review a single report for the combined revision. | A manual database edit, an unavailable sensor, a scripted model answer or a green check from another commit is required to claim success. |

## In scope

- **Complete virtual pet on the Mac.** Include it in #2081. Let the owner talk, interrupt, show an object, watch the face, see simulated movement and give feedback before assembling any hardware. Use the production brain, model, memory and tools. Substitute only the device inputs and outputs.
- **One continuous identity.** Meeting Pip on the Mac begins your shared history. Connecting a physical body later keeps meaningful memories, inside jokes, relationships, learned habits and ongoing projects. [See the handoff examples](#what-stays-the-same-when-the-body-changes).
- **Conversation and initiative.** Follow a spoken correction across a camera lookup, memory search and pending reply. Let speech, touch, motion, surroundings, unfinished goals and original ideas prompt choices. Keep optional social restrictions off by default.
- **Long-term interests.** Pip can [develop its own projects](#interests-and-projects) across weeks. Preserve meaningful progress across restarts, give it room to change direction and let the owner retire a project.
- **One connected experience.** Follow a real voice turn into the same decision path as self-started activity. Coordinate listening eyes, expression, optional light and speech. Match a playback completion to the right reply and keep uncertain delivery visible.
- **Physical understanding.** Connect a stationary frame to pose and map evidence before requesting a closer look. Observe actual progress and reconsider if the target moves. Require a fresh Motion tap after restart. Preserve request-only pickup, STOP and local protection.
- **Memory and tuning.** Keep selective recall, reminders, private ideas and feedback on the Mac. Let the owner inspect and undo changes through the existing pet controls. Separate a poor decision from a failed tool or missed playback. Let a fully local assistant [inspect a selected interaction](#reviewing-a-selected-interaction) in detail. Keep other history private.
- **Reuse and cost.** Compare Gemini Live, OpenClaw, Hermes Agent, Microduck and Reachy Mini against the [current brain](https://github.com/hungngodev/desk-robot-remix/blob/488b60b6a253931cb8c94e721d18bdb1dbf8df34/docs/BRAIN.md). Prefer maintained interfaces. Measure response delay, duplicate calls and tokens for the same scene. Preserve local operation and keep saved context off remote endpoints.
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

## What needs work on this revision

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

**The owner’s experience.** In the existing Mac view, select an interaction and see what triggered it, which tool was requested, what actually happened and why audio played or stopped. Let the owner edit character, reset a habit, correct memory, pause a reminder or undo a change through the current pet API. Keep [the offline architecture map](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/docs/brain-map.html) free of live credentials and personal history. A visual editor can wire devices or set up tests. Pip can still improvise, change its mind or stay quiet.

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

## Implementation and testing roadmap

[1. Verify the merged changes](#phase-1-verify-the-merged-changes) · [2. Launch one virtual pet](#phase-2-launch-one-virtual-pet) · [3. Connect voice and initiative](#phase-3-connect-voice-and-initiative) · [4. Complete tools and memory](#phase-4-complete-tools-and-memory) · [5. Give Pip a changing desk](#phase-5-give-pip-a-changing-desk) · [6. Verify the device interfaces](#phase-6-verify-the-device-interfaces) · [7. Reproduce the complete experience](#phase-7-reproduce-the-complete-experience)

The seven phases contain 65 proposed changes. They are small enough to diagnose one failure at a time. The phase numbers are the recommended reading order. The **After** line lists the actual prerequisites. All outcomes below are targets until demonstrated.

**Workflow.** Use one implementing owner on `codex/brain-renovation`. Reviewers can check completed changes independently. Before each change, refresh the affected source and callers. Reproduce the failure on the current revision, add the smallest missing example, change the responsible code and repeat both the new case and neighboring tests. Preserve a passing example beside each failure case. If the behavior already passes through the real entry point, record the evidence and skip the patch.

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

### Phase 2. Launch one virtual pet

**Demonstrate before leaving this phase.** One command opens the local pet, a typed question produces a visible outcome and stopping the app releases its resources.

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

### Phase 3. Connect voice and initiative

**Demonstrate before leaving this phase.** Interrupt Pip aloud. Its eyes respond, audio ends, the new question is heard in full and only the new answer plays.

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

Verify that directed speech, unprompted thoughts, scene changes, touch and due ideas reach the shared decision and tool rules. Replay the [observed limits](#what-needs-work-on-this-revision) with contradictory length bounds, camera off and two genuine taps. Identify the first layer that loses the opportunity. Preserve ordinary text chat for limited providers. Keep optional social restrictions inactive and Focus advisory.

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

### Phase 4. Complete tools and memory

**Demonstrate before leaving this phase.** Ask for a reminder, restart, trigger it, correct the response and forget the event. Inspect each consequence on the Mac.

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

### Phase 5. Give Pip a changing desk

**Demonstrate before leaving this phase.** Move the keys while Pip is looking. It revises the search, travels on fresh evidence and comes to a safe stop when the route changes.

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

### Phase 6. Verify the device interfaces

**Demonstrate before leaving this phase.** Feed deliberately bad wiring records and corrupted device packets through real checks. Show a working software path alongside each denial.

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

### Phase 7. Reproduce the complete experience

**Demonstrate before leaving this phase.** A clean checkout reproduces the automatic replays and the owner can use the actual local model. Every claim points to the revision and type of evidence.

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

## Whole-session scenarios

Start each scenario from a known state. Use the actual application, routes, memory and scheduler. Inject synthetic stimuli only at the boundary being tested. The evaluator can see world truth and order events. The brain receives only available evidence. Save fixture IDs, seed, model settings and relative event order without private content.

| Run | Stimulus and disruption | What must be observable |
| --- | --- | --- |
| S01 · Bootstrap | Clean folder, no physical transports. Start the app, reopen its view, restart the service. | One pet, no duplicated listeners, saved character, clear sensor indicators and Motion initially off. |
| S02 · Conversation | Ask about the keys while Pip is looking. Interrupt with “the red ones” during synthesis. Deliver the old result last. | The old output ends, the complete correction survives, only the new reply can play and the old target cannot overwrite the new one. |
| S03 · Agency | Use a quiet desk, an unfinished idea, a novel event and a familiar event. Include the [week-long game](./pip-storyboard.html) and a return on day 15 with a controlled clock. Confirm that Pip can build on a prior round after the diagnostic history expires. Compare two characters and two levels of inferred focus. | Inspect the context and allowed choices. A voluntary wait is legitimate. A bridge error presented as a thoughtful silence is a failure. |
| S04 · Hard interruptions | Trigger a tool and then speech, timed Quiet, Mic Mute, Motion Off and STOP in separate runs. | Each control has its own effect. Explicit Quiet persists to its deadline. STOP cancels promptly even with an unresponsive model. A muted microphone contributes no new sound. |
| S05 · Memory | Mention an exam, create a key reminder, correct the text, give mixed feedback on one action, add six unrelated thoughts, sleep overnight and reopen the app. Select the rated outcome for local review after a newer private interaction. | The temporary idea, durable request, habit and character have independent lifetimes. The corrected fact is attributable. Resetting the habit leaves the character intact. The reviewer sees only the selected evidence and can propose a change without applying it. |
| S06 · Delivery | Arm a real reminder, show virtual keys, then an uncertain live sighting and finally an eligible observation. Lose the connection during speech. | Only qualifying evidence advances the request. Uncertain playback permits one discreet follow-up. A retired audio callback cannot complete a newer request. |
| S07 · Forget | Withdraw permission while a lookup and a selected review are running. Forget a linked episode, wait for a delayed write and restart. | No deleted fact in retrieval, later prompt, habit, export, review or pending response. Reopening the old selection reveals nothing. An unrelated entry remains retrievable. |
| S08 · Protocol | Retry one event after a simulated bridge timeout. Send malformed MCP arguments, then a valid status call. | Exactly one effect for the valid event. The bad call fails with a matching ID. Status recovers. The session never acquires motion authority. |
| S09 · Search | Hide keys behind an obstacle, move them, place red tape nearby, then allow the correct viewpoint. | Pip can search, ask or report uncertainty. No claim from red pixels, a hidden scene label or a stale viewing position. Demonstrate a genuine successful search separately. |
| S10 · Travel | Permit a short approach. Freeze one wheel, move an obstacle and simulate being lifted in separate variants. | The changed evidence stops the job. A new observation and fresh authority are necessary after relocation. No automatic reuse of old pulses. |
| S11 · Handling | Let Pip investigate an object first. Then explicitly request pickup. Repeat for a key, candy, an empty jaw and a slipping object. | No unsolicited grasp. Each claimed lift or release has fresh supporting evidence. Loss during a lift is visible in the final job report. |
| S12 · Dock | Trigger low energy, show the wrong tag, then the correct one. Test conflicting contact, stale IR, interrupted approach and correct seating. | No motion on retired evidence. Distinguish a visible dock, alignment, contact, seat and simulated positive charging current. |
| S13 · Optional input | Remove a sensor and stop the station mid-sample. Try a stale event, reconnect and present a new event. | Unrelated functions survive, stale data do not appear current and the newly available behavior can run without a restart. |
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

Connecting physical boards and running Antigravity plugins come later. Actual assembly wiring, cutoff timing, voltage sag, heat, acoustic feedback, optical alignment, loaded stopping distance, grasp and charging still require [physical measurements](https://github.com/hungngodev/desk-robot-remix/blob/353c5cb1e6fddde6e2188c0adf4bc6d412215bd6/docs/records/physical-trials.csv). Software can establish consistency and reproduce failure modes but cannot guarantee zero defects or a safe physical build.

Multi-pet scheduling and social behavior come after the single-pet experience works. Preserve separate robot identities, device routing and private stores throughout.
