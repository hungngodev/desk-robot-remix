# Desk Robot Remix

Expressive desk robot with camera, speech, OLED eyes, tracks, lifting claw, dedicated dock, and shared read-only room station. **100% local Mac runtime — zero paid cloud infrastructure (`aliyun-volcengine` removed). Single-pet first. Motors boot disarmed (`motion_enabled=False`).**

Physical qualification and purchasing remain **HOLD**; passing host CI or firmware builds never certifies hardware safety or charging.

## Documentation

- [Handbook & quickstart](docs/README.md) — setup, local AI stack, tests, firmware builds, repo map
- [Interactive brain map](docs/brain-map.html) — offline SVG explorer (Live Loop, Tools, Privacy & Priority Ladder, CAS & Forgetting)
- [Product & acceptance](docs/PRODUCT.md) — Unit 1 requirements, startup defaults, A1–A12 + spatial retrieval, safety, privacy
- [Brain architecture](docs/BRAIN.md) — 100%-local loop, open-source patterns, privacy fence, tool contracts, `BehaviorConstraints`, CLI
- [Hardware & commissioning](docs/HARDWARE.md) — MCUs, `ExpressionStyle` NVS, `playback_completed_seq`, WROOM auto-discovery, calibration
- [Decisions (ADRs)](docs/DECISIONS.md) — ADR-01..08, Q1–Q43, hardware supersessions, pinned archive (`7323a2e47`)

Preserved references: [wiring map](docs/hardware/wiring.md) · [component plan](docs/hardware/full-feature-plan.json) · [physical trial ledger](docs/records/physical-trials.csv) · [CI workflow](.github/workflows/host-verification.yml) · [code README](code/README.md).
