# All eight VL53L0X directions: real sensor telemetry to proactive perception

Status November 10 2026. The body firmware ALREADY operates a real TCA9548A 0x70 with five critical cliff/forward channels (0..4) plus three supplemental read-only channels (5..7, left/right/rear) in the `esp32_full` profile. The new work uses those **actual** three readings in Mac pet behavior rather than inventing another driver, assuming all eight are one safety policy, or treating a shopping list as a hardware test.

## Reused existing code

* `code/firmware/body/lib/TofBus/TofBus.cpp` reuses pinned Pololu VL53L0X initialization and nonblocking checked I2C reads. `DESK_ROBOT_EXTRA_RANGERS` determines whether the three extras are present.
* `code/firmware/body/src/main.cpp` forwards fresh extra raw distance, validity and timestamp to WROOM `BodyControl::sample_side_range`. It also compares the shared `TofBus` error counter before and after each poll and invalidates **all three published optional valid flags immediately** when a new mux or I2C fault occurs. Raw values and prior presence remain diagnostic only; the Mac source gate already resets invalid channels rather than treating cached samples as new events.
* `code/firmware/body/lib/BodyControl/BodyControl.cpp` already publishes an authenticated read-only `side_ranges` block: `mm[3]`, `age_ms[3]`, `present_mask`, `valid_mask`, `motion_certified=false`.
* `code/laptop/src/desk_robot/side_ranging.py` now parses those original values, requires real valid samples younger than 350 ms, at least 60 ms between accepted WROOM conversion timestamps in hardware mode (host-derived estimates are legacy/simulation only) and two consecutive near samples to generate a change. Two clearly far samples rearm a channel. Missing, stale, malformed or disconnected channels reset that channel's baseline.
* The real pet `_touch_from_body` status poll now passes authenticated status to `_observe_side_ranges`. This stores one original `side_object` memory with exact WROOM direction and triggers the existing shared camera sampling/voice cooldown. No motor command is added. The five critical local WROOM cliff paths are unchanged.

## Calibration gating

Review the assembled left/right/rear sensor angles, track occlusion and bracket
geometry before choosing a threshold. Collect actual near/far readings with a
book or cup at 10, 15, 20 and 30 cm, and verify that each direction separates at
least 95% of valid near/far trials. Account for cross-reflections, ambient light
and normal WiFi/Mac polling delays. A guessed or synthetic value is not a
measured threshold.

Use `code/scripts/calibrate_side_ranges.py` to analyze 20 independently recorded near and 20 far readings **for each** of left, right and rear (120 total labeled readings). The input is a JSONL file; each line includes `robot_id`, `direction`, `label` (near or far), `sample_id`, and the unmodified authenticated WROOM `side_ranges` object from `GET /v1/robots/{id}/status`. The analyzer rejects stale, invalid, duplicate and overlapping measurements, suggests a single shared threshold and leaves `physical_acceptance_pass=false`. Keep all three `sample_ms` values and the nonzero WROOM `boot_id` in the unmodified object. Use a single boot epoch, strictly advancing conversion timestamps for each direction (uint32 rollover is supported), a positive unique integer `sample_id` per direction, valid/present masks, and `motion_certified=false`. The runtime also requires at least 60 ms between accepted conversions; collect trials at that spacing or longer. Operator-supplied sample IDs alone do not prove independent physical ToF conversions, so review the original serial timestamps and actual ruler distances.

The read-only `code/scripts/capture_side_ranges.py` utility accepts `--firmware-commit`, `--mount-id` and optional `--surface-condition` (for example `matte black, indoor lighting`). Record each distinct surface/lighting condition in a separate capture file, keeping the mounted geometry and firmware constant throughout each six-phase session. Capture and analysis share the firmware's inclusive 30..1300 mm valid range. Capture preserves raw WROOM `age_ms` and separately records `request_elapsed_ms`; analysis checks their sum against 350 ms when that field is available. The analyzer rejects mixed or partially recorded capture metadata and reports `capture_provenance` without certifying it. Legacy untagged files remain candidate-only, with unknown provenance; absent surface tags or transport timing are explicitly unknown or unrecorded. Tags describe operator claims, not authenticated firmware measurements or physical acceptance. Review the worst condition separately before opting in.

```bash
cd code
uv run --no-sync python scripts/calibrate_side_ranges.py \
  --robot robot-01 --input /path/to/labeled-side-ranges.jsonl \
  --output config/local.side-range-candidate.robot-01.json
```

### Measured artifact handoff

Use a fresh filename for each candidate; the command's output path is an
example because `--output` replaces any file already at that path.
The separate `--output` file is a **candidate report**, not a runtime
calibration. Keep it and the original capture as private evidence. Do not point
`side_calibration` at the candidate or promote it by renaming its threshold.

After independently reviewing the assembled robot's measurements, prepare a
separate `SideRangeCalibration` JSON record: `schema_version` is `1`, `robot_id`
must match the selected robot's `id`, and `head_device_id` must match its
`device_id` when one is configured. Use the reviewed integer
`side_near_threshold_mm` (35–1000 mm) and a future timezone-aware `expires_at`.
Set `measured` to `true` **only for actually measured and reviewed evidence**.
Save with the existing
[`SideRangeCalibration.save(path)`](../../code/laptop/src/desk_robot/side_ranging.py)
owner-only writer in a trusted directory. No candidate or example supplies
this record for you.

In the selected `[[robots]]` table of your private Mac TOML, leave the path
commented out to disable proactive side observations on the Mac. This does not
stop WROOM ranging. Uncomment it only after checking the robot/head identity,
reviewed threshold and expiry in the separate file:

```toml
# side_calibration = "local.side-range.robot-01.json"
```

A relative `side_calibration` resolves against the TOML file's directory, not
the shell's working directory. The TOML `side_near_threshold_mm` is optional:
omit it to use the file's threshold; if set, it must match that threshold
exactly. If side observations stay inactive, check the path and the pet's
`Side calibration rejected` status for
an unreadable, mismatched or expired artifact; retain the guard and review the
measurements again when the installation changes or the artifact expires.

A camera/VLM may describe the triggered image but cannot claim a motor can safely turn or drive from these extra direction readings. Only channels 0..4 and the existing local verified WROOM safety guard are motion critical. No "motion certified" bit becomes true because the model noticed an object.

## Acceptance tests and limits

`code/tests/test_side_ranging.py` tests independently updated real time samples, no double counting of one body status frame, invalid masks, reconnection baseline, hysteresis rearm and strict no-motor observation. That is **mock evidence only**, not real VL53L0X geometry or sensor reliability.

At physical acceptance, confirm the original safety five still fail closed when the optional mux bus NACKs, present/valid mask and 350ms age from real serial, and at least 20 left/right/rear approach/retraction trials per direction. Check known surface materials, reflectivity, side walls and angles before enabling proactive camera prompts. Do not multiply by five purchased sets until one full pet is validated.

This is a full-feature sensor integration without discarding any of the other per-robot sensor, voice, vision, grasp, charging, dock, key/candy or peer conversation scope.

### November 12 shared I2C failure integration

A newly observed TCA9548A select/readback failure or bounded I2C transaction fault must invalidate optional side/rear readings across BOTH owners: `TofBus::failed` clears the adapter's cached optional validity, and WROOM `main.cpp` calls `BodyControl::invalidate_side_ranges` when `TofBus::errors()` advances. The WROOM `status.side_ranges.valid_mask` becomes zero immediately. The Mac `SideRangeEvents` owner already rejects a cleared valid bit and requires independent fresh readings before another event. No LLM or optional extra sensor gains motor authorization.

Source commits `dc9fb75`, `999f6f2`, `5006f24`, `034b346`, `81bb36d`, `84c58b4`, `77064ba`, and the C++ test string correction `aa63924`. Existing `tof_mux_tests.cpp` covered mux NACK, wrong/stuck readback and optional mux contention before this integration; do not add a duplicate driver or test file. New regressions cover invalid cached extras and WROOM published masks, but these specific tests remain **unexecuted** pending the full host CMake/fake Wire build and firmware compile. The real eight sensor wiring and geometry remain physically unqualified.
