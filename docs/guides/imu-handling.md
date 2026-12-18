# Real MPU6050 handling reactions from already-integrated WROOM telemetry

## Guided installed orientation setup

The WROOM now saves its installed MPU6050 upright vector and attitude limits
in its own `imusafety` NVS namespace. No per-unit C++ attitude defines or
recompilation are needed. From `code/`, with the exact WROOM USB port:

```sh
uv sync --extra setup --python 3.11 --locked
uv run --no-sync desk-robot setup --port /dev/cu.usbserial-YOUR-WROOM
```

Place the empty robot upright on a flat support and clear its actuators before
continuing the prompt. The guide disarms, collects eight distinct quiet MPU6050
conversions from one boot, rejects motion/low-g/replayed data, and saves the mean
installed vector. It never arms, rearms, drives or energizes a servo. Failed or
uncertain writes are reported without retrying the command.

The default guard policy is 38 degrees from the measured upright vector and
0.75–1.25 g acceleration magnitude. Those are product limits, not measurements
or a claim of physical stopping performance. The local firmware checks them and
requires new upright conversions and explicit recovery after setup. Other
actuator and cutoff prerequisites remain separately visible during this rollout.

The owner-bound, versioned record is read back before commit is acknowledged;
corrupt, incompatible or wrong-owner records require setup again. Remounting or
replacing the IMU requires rerunning setup. Restart loads measurements without
restoring a movement session or pre-restart sensor samples.

The USB protocol beneath the guide is `calimu x y z`,
`calimubounds projection min_norm max_norm`, `calimucommit`, `calimuabort`, and
`calimureset`. These commands are rejected on head UART/network paths. Reset
clears only the IMU setup namespace and keeps other fault latches intact.

Physical orientation and response thresholds still need confirmation on the assembled robot.

## No new board, bus, motor owner or IMU driver

The first pet already uses an MPU6050 on the WROOM upstream 3.3V I2C bus (SDA GPIO21, SCL GPIO22). Existing code `code/firmware/body/lib/BerryImu/BerryImu.cpp` reads raw acceleration/rotation at up to 20Hz, using the actual MPU6050 manufacturer's registers. It wakes the board, configures `ACCEL_CONFIG 0x00` as ±2g, `GYRO_CONFIG 0x00` as ±250 degrees/s, and publishes `imu.family=4`, `imu.valid`, `imu.age_ms`, `imu.acc[3]`, `imu.gyro[3]` in the already authenticated WROOM body status. This data exists **independently of video and network inference**.

The new `code/laptop/src/desk_robot/handling.py` consumes those exact values and physical scales (16,384 counts/g, 131 counts per degree per second). It adapts the physically grounded distinction used by [xioTechnologies/Fusion](https://github.com/xioTechnologies/Fusion) between a gravity orientation measurement under low rotation and movement where dynamic acceleration makes tilt inference unreliable. **We do not copy or pretend to run its full calibrated AHRS**, because the robot has not measured body axes, temperature drift, or magnetic heading. The read-only handler now computes a provisional per-session gyro zero-rate offset from eight fresh quiet MPU6050 samples. It rejects calibration if any gyro axis wanders more than 1 degree per second from its eight-sample mean, and subtracts the stable bias from subsequent rotation magnitude checks. This is software stationarity screening only, not a measured factory bias, qualified orientation or temperature-compensated AHRS.

## Event path and behavior

1. The existing WROOM safety loop polls local cliff/obstacle/bumper/touch and remains the sole motor authority.
2. The same WROOM firmware separately samples MPU6050 raw six-axis values. No new `Wire.begin()`, mux lane, busy-wait or GPIO is needed.
3. The XIAO head forwards the existing body status. The Mac evaluates relative attitude once per receipt and defers handling notifications and storage until urgent stops have run.
4. The Mac demands `family == 4`, `gyro_id == 0x68`, actual source `valid == true`, signed 16-bit integer axis arrays, a nonzero uint32 `boot_id`, a uint32 `sample_ms`, and both commanded wheels at zero with `drive_ms == 0`. The freshness budget is 200 ms total: `age_ms + request_elapsed_ms <= 200`, including the caller-supplied request duration. The canonical `motor.m0/m1` fields take precedence; the decoder also accepts legacy flat `left/right` when the nested motor value is absent or null, and rejects conflicting representations when the nested object is present. These are command-state checks, not independent proof that the wheels or chassis are physically stationary.
5. Eight consecutive distinct quiet conversions with acceleration magnitude between 0.91 and 1.09 g and raw gyro magnitude at most 7 degrees/s establish a relative gravity reference and a local zero-rate gyro bias estimate. The operator must place the robot upright; the decoder cannot independently certify that physical pose. The runtime and offline checker reject windows with any vector more than 12.5 degrees from the mean direction, half the minimum supported tilt setting. The eight upright readings must stay together. A gap over one second on either the sensor clock or the Mac receipt clock restarts the window. Pauses between trial phases are fine. Confirm the angle and timing bounds on the mounted unit. Continuous motion or any stale/disconnected source resets that reference.
6. Two subsequent sustained samples outside a chosen orientation angle generate a single `handling_tilt` edge. Returning within half that angle clears the event latch. This is a *relative pose change*, not a calibrated absolute axis/roll and not proof that someone picked it up.
7. Two distinct conversions with both acceleration departure and rotation start a shake episode. Continued movement retires spatial evidence without repeating a social cue. A quiet sample (0.91–1.09 g and at most 7 degrees/s after bias correction) ends the episode. A new onset also needs three seconds since the previous cue.
8. `PetController` records an honestly attributed first-hand sensor observation, optionally suggests a short spontaneous reaction when the existing pet speaker lease permits, and triggers the **same** camera frame scheduler through `handling_tilt` or `handling_shake`. That is the intended sensor + camera + speech fusion. No camera image or memory can operate the motors.

## Lift and return context

A floor fault still stops the robot. The Mac adds a possible lift cue only when two fresh downward lanes exceed 120 mm and the same receipt supplies a new stationary conversion within half the tilt threshold of the measured startup vector. Dynamic magnitude outside 0.75–1.25 g or corrected rotation above 70 degrees/s rules out that cue.

The guarded WROOM reports a cliff fault ahead of touch. Touch can therefore appear when the floor fault clears. An upright touch preserves the pending observation. A ready report needs fresh support from all four downward lanes and a fresh upright sample against the same baseline to emit a single return cue. A new baseline, contradictory evidence or an unsupported clear discards the candidate. Neither cue grants motion.

## Physical setup and exact operator procedure

During assembly, use the original firmware's read-only USB status and verify the actual labelled MPU6050 breakout, level shifter/pullups (3.3V bus), board orientation, wiring security and stable 1g resting magnitude. Do not assume the photo of a BerryIMU uses MPU6050 sensitivity.

Optional sensitivity settings in the robot section of `code/config/local.toml` default to the values below. Remove obsolete handling approval keys from old configurations.

```toml
handling_tilt_threshold_deg = 38
handling_shake_delta_mg = 550
```

Place the pet upright on a stable desk with actuator power disconnected. Hold still for eight distinct fresh conversions. Tilt slowly and return to neutral. Check the handling timeline before testing a short shake. Hardware mode learns a new relative baseline automatically. Simulation cannot produce a physical handling memory.

The example thresholds above are **not factory safety settings**; they are software bounds that still require tuning against measured data from the actual hardware. A failed/offline IMU, commands in motion, invalid types, a long sample gap or unknown BerryIMU family must yield **no handling event**. No motor stop, servo permit, automatic roaming or charging result is based on these gestures.

## Reproducible threshold candidate from real WROOM frames

After collecting actual read-only WROOM status JSON from **one** stationary
mounted robot, prepare a JSON Lines file with at least 8 independent upright
conversions, 4 deliberate held tilts and 4 actual gentle shakes, plus the
separate repeat trials below. Each line has a physical label, host monotonic
receipt time, flashed firmware revision, mechanical IMU mount revision
and the **unchanged real body status object**, including motor and IMU fields:

```json
{"label":"upright","time_monotonic_s":100.0,"request_elapsed_ms":12.5,"firmware_commit":"actual-flashed-sha","mount_id":"actual-imu-mount","body":{"robot_id":"robot-01","drive_ms":0,"motor":{"m0":0,"m1":0},"imu":{"family":4,"gyro_id":104,"valid":true,"age_ms":20,"boot_id":123,"sample_ms":100000,"acc":[0,0,16384],"gyro":[0,0,0]}}}
```

That row is a **synthetic illustrative format only**, not proof of a captured MPU6050
conversion; do not submit copied or synthetic rows as physical evidence.
Legacy trial files lacking `body.robot_id` or `request_elapsed_ms` remain operator-supplied
unattested inputs without measured transport freshness.
Capture genuine GPIO/I2C body status from the currently flashed WROOM, maintain
forward `sample_ms` progression within one boot (including a valid uint32 rollover), and retain the raw log, unit identity,
mounting orientation and physical rig notes. During all these observations,
wheel command and drive permit must be zero; use controlled benchtop handling
without loaded wheel movement.

The repository also provides an optional **read-only** capture helper which
polls the existing authenticated Mac WROOM status route and refuses moving
wheels, wrong robot identity, stale acquisitions and rebooted WROOM epochs.
The operator must physically establish each labeled condition when prompted;
the helper never moves or arms the robot. From `code/`, after configuring the
private API token through [Local AI setup](local-ai.md). Use the actual coordinator
URL (default port 8765, not the capture helper's historical 8008 default) and
its operator bearer environment name, not the model tool credential. Keep
actuator power disconnected for these hand-applied trials. Save the trial in a
new ignored private directory/file, and substitute the actual flashed firmware
SHA, mount identity and robot ID:

```bash
uv run --no-sync --env-file config/local.env python scripts/capture_handling_trials.py \
  --url http://127.0.0.1:8765 --token-env DESK_ROBOT_API_TOKEN \
  --robot robot-01 --firmware-commit ACTUAL_FLASHED_SHA --mount-id ACTUAL_MOUNT \
  --output config/local.handling-trials.jsonl
uv run --no-sync python scripts/calibrate_handling.py config/local.handling-trials.jsonl
```

If the private coordinator configuration uses a different port or token name,
pass the actual value. The capture helper rejects an existing output path;
retain each raw trial under its own private filename. Preserve all native
low-g metadata in the original IMU object when present: `low_g_valid` must be
true, `low_g_irq` false, and `low_g_seq` unchanged across all three phases.
The recorder rejects invalid status or a reboot before comparing conversions.
It discards isolated duplicate or backward/delayed conversions without counting
them toward the batch, and aborts if it exhausts the polling limit, receives
conflicting native low-g evidence on a duplicate, sees invalid status, or
detects a reboot. It checks native low-g evidence on new conversions and on
duplicates of the last accepted sample; conflicting evidence on a duplicate
always fails the trial.

The analyzer rejects repeated or reversed conversions **in the saved log**.
A valid `sample_ms` rollover within one boot is not a reversal. Native low-g
events and mixed metadata still invalidate the trial.

New captures include host sleep in `time_monotonic_s` and request duration
where the OS provides a continuous clock; older logs cannot recover missing
sleep time.

The JSONL records a host monotonic **receipt time**, not a synchronized IMU
conversion clock. New captures record `request_elapsed_ms` separately; capture
and analysis reject samples when that duration plus firmware `age_ms` exceeds
200 ms. Legacy logs without this field remain operator-supplied, unattested
candidates without measured transport freshness.
Compare `samples_with_request_elapsed_ms` with the sum of `sample_counts`.
A reported zero counts; an omitted duration is unknown, not zero.
Only actual `imu.sample_ms`
and `imu.boot_id` establish
conversion sequence and physical boot provenance. Preserve the separate
hardware stopwatch/thermal notes rather than inventing timestamps.

You can also collect real status evidence independently and run from `code/`:

```bash
uv run --no-sync python scripts/calibrate_handling.py path/to/actual-trials.jsonl
```

The checker shares the existing MPU6050 raw decoder and manufacturer scales.
It rejects mixed mounts or firmware, boot resets, repeated/stale samples,
unstable stationary gyro offsets, implausible acceleration and overlapping
positive versus negative angle or shake distributions. It reports separate
candidate tilt degrees and shake delta milligravity within runtime bounds,
together with observed class separation, **not** a physical certificate.
Use the repeatability trials below to tune the optional sensitivity values. Adjusting them never grants motion authority.

The automated tests of this checker use synthetic frames exclusively to prove
its failure conditions. Its JSON always reports
`calibrated=false`, `thresholds_physically_qualified=false` and
`motor_authorization=false` even if supplied samples separate perfectly.

## Acceptance checklist

* Use an actual serial trace from the real WROOM with at least 8 stationary frames from the physically upright mounted MPU6050, verified axes, counts, temperature, freshness and startup gyro zero-rate bias. Repeat startup after cold and warm operation and record drift; the source does not yet perform temperature compensation. A different six-axis breakout requires its own scaling and version check.
* Repeat 10 stationary quiet episodes, 10 deliberate body tilts (return to neutral each time), 10 actual hand movements, 10 robot self-driven motor turns, and 10 deliberately stale/disconnected or forged status frames.
* Require that the Mac reports motion only on the operator-qualified cases, never invents a person's identity, pickup, gesture or visual observation, and never authorizes motion. Record false positives, missed events and VLM first-response latency.
* Verify new triggered camera frames reflect the **same physical robot** and do not interrupt urgent WROOM safety or the human's own speech.
* Store the measurements in `docs/records/` and link the actual hardware test commit before marking `BENCH_VERIFIED`.

## Source and test map

`code/laptop/src/desk_robot/handling.py` is the small new read-only classifier. `code/laptop/src/desk_robot/pet.py` connects it to the real head status, provenance memory, existing group speech lease and camera hub. `code/laptop/src/desk_robot/multimodal.py` accepts the two kinds as selected frame triggers. `code/tests/test_handling.py` checks the pure raw scaling, fresh status rules, hysteresis, timing, startup posture and inert behavior by default. `code/tests/test_handling_integration.py` checks the real pet to memory/trigger route with a simulated WROOM payload, no robot body or audio hardware. Neither file is a real board test.

**Reused references:** [xioTechnologies Fusion, MIT](https://github.com/xioTechnologies/Fusion), [jrowberg i2cdevlib MPU6050 registers](https://github.com/jrowberg/i2cdevlib), [InvenSense MPU6000/6050 specification](https://jensd.dk/edu/space/cansat/gy80gy87gy88gy91/datasheet/MPU6050.pdf). We reuse actual firmware register/scales and conservative measurement concepts rather than transcribing unrelated full fusion state machines.

Trial files are bounded to 300,000 bytes and must contain one JSON object per
line, including a terminating newline for the final record. Blank records,
unterminated captures and malformed JSON are rejected rather than skipped.
