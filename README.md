# Desk Robot Remix

Expressive desk robot with camera, speech, OLED eyes, tracks, lifting claw, dedicated dock, and shared read-only room station. **100% local Mac runtime — zero paid cloud infrastructure. Single-pet first.**

Physical qualification and purchasing remain **HOLD**; passing host CI or firmware builds never certifies hardware safety or charging.

## Documentation

- [Handbook & quickstart](docs/README.md) — setup, local AI stack, tests, firmware builds, repo map
- [Product & acceptance](docs/PRODUCT.md) — Unit 1 requirements, A1–A12 + spatial retrieval, controls, safety, privacy
- [Brain architecture](docs/BRAIN.md) — 100%-local loop, Model Endpoint abstraction, privacy fence, tools, CLI self-tuning
- [Hardware & commissioning](docs/HARDWARE.md) — MCUs, sensors, power, PlatformIO profiles, guided calibration
- [Decisions (ADRs)](docs/DECISIONS.md) — Q1–Q43, hardware supersessions, pinned archive (`7323a2e47`)

Preserved references: [wiring map](docs/hardware/wiring.md) · [component plan](docs/hardware/full-feature-plan.json) · [physical trial ledger](docs/records/physical-trials.csv) · [CI workflow](.github/workflows/host-verification.yml) · [code README](code/README.md).
