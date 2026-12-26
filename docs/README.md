# Handbook

Start with [the complete robot builder route](guides/one-complete-robot.md).
The first complete unit includes one robot, its dock and one shared station.

**Not assembled or certified.** Check the [live host verification workflow](https://github.com/hungngodev/desk-robot-remix/actions/workflows/host-verification.yml).
CI must be assessed at the exact PR head. A passed host job cannot qualify
physical hardware. Keep bulk purchases, loaded robot movement and powered charging on HOLD
until their independent physical gates pass.

| Need | Current source |
| --- | --- |
| Requirements and accepted features | [Product definition](product-definition.md) |
| Build order and open release gates | [Project plan](PLAN.md) |
| Component choices, wiring and shopping | [Machine plan](hardware/full-feature-plan.json), [shopping checklist](hardware/complete-shopping-checklist.md), [wiring](hardware/wiring.md) |
| First-unit buying decision | [Order review](hardware/first-robot-order-review.md) |
| Firmware and Mac setup | [Build guide](guides/build.md), [developer entry point](../code/README.md) |
| Printable source and fit | [CAD guide](cad/README.md) |
| How the brain decides, remembers and speaks | [Architecture and debugging](guides/brain-architecture.md) · [Interactive diagrams](guides/brain-map.html) (open locally) · [Library choices](source-map.md#brain-reuse-register) · [Design decisions](product-definition.md#brain-behavior) |
| Voice, vision and initiative ownership | [Multimodal guide](guides/multimodal-voice-video-orchestration.md) |
| Measured acceptance | [Verification](records/verification.md), [physical trials](records/physical-trials.csv) |
| Upstream and feature provenance | [Source map](source-map.md), [attribution](ATTRIBUTION.md), [requirements coverage](records/requirements-coverage.md) |
| Design decisions and history | [Decision log](decision-log.md) |
| Remaining work | [GitHub issue index](../agents/README.md) |

## Full final project contract and scope

The [product definition](product-definition.md) includes the complete robot, dock,
shared station, five-pet behavior and A1–A12 acceptance criteria.
The [200 feature register](source-map.md#original-html-feature-and-sensor-idea-register)
retains accepted requirements and historical ideas with their dispositions.
Use the [build sequence](PLAN.md) to work toward the complete first unit.

[Verification](records/verification.md) records source checks and physical
measurements at their recorded revisions. Current buying decisions come from
the machine plan and generated order review.
