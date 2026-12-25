# Fast physical force pad calibration after assembly

The Mac's `guarded_grasp()` logic already uses the real jaw ADS1115 FSR (channel 1), 4 degree stepped closure, a fresh conversion sequence after each step and a separate WROOM local guard. The final two jaw thresholds and sign must be measured on the robot; a raw ADC value cannot reveal mechanical force in newtons.

The WROOM now caps jaw movement to four commanded degrees for each distinct, fresh ADS1115 channel 1 conversion and cancels a pending target on sensor replay. The Mac calibration and guarded grasp enforce `grip_step_deg` at **1 through 4 degrees**, not the older 10-degree ceiling, so commanded increments cannot outrun firmware permission. The Mac waits 180 ms after a closing command, then polls for a new same-boot ADC conversion within a 450 ms deadline, at 75 ms intervals and at most six attempts. A repeated conversion never grants another step. Contact confirmation uses two distinct readings at the same commanded angle, separated by a 150 ms no-motion dwell. These are source limits, not measured servo position or jaw force.

The new `code/scripts/calibrate_jaw_fsr.py` is an **interactive operator-only no-motion tool**. It
polls the existing authenticated Mac `/v1/robots/robot-01/aux` endpoint for three sets of *eight
different hardware conversion IDs*: (1) unloaded, (2) gentle contact on the representative object,
(3) stronger but non-damaging hand pressure. It rejects high noise, duplicate readings, weak contact
or narrow threshold margins. It proposes `grip_force_delta_raw`, `grip_force_limit_raw`,
`grip_force_sign` and `grip_step_deg`. The optional `--samples` count must be an integer from 5 to
40 per phase (default 8); an out-of-range count is rejected before any manual pressure prompt.
While generic ADS1115 two's-complement hardware conversions span signed 16-bit codes,
the current `calibrate_jaw_fsr.py` manual trial policy strictly requires integer codes
`1` through `32766` in all three phases (`0`, negative values, and clipped `+32767`
abort the trial; keep servos and wheels unpowered and inspect the physical divider and
wiring rather than guessing an open or short or loosening validator bounds). At the ADS1115 `±4.096 V` PGA setting (`125
µV/LSB`), the `3.3 V` supply rail corresponds to roughly `26,400` counts rather than `+32,767`
clipping, and a stuck-at-ground fault can read `0`. The current conversion helper excludes converter
endpoints; acceptance of `1`–`32766` never establishes a healthy sensor or force in newtons. The fitted divider must separately characterize supply-rail, ground, and open-lead
faults, including any overlap with legitimate unloaded readings. The contact threshold and stop
ceiling are relative raw ADC deltas, not absolute readings or newtons. The candidate uses 55% of the
median representative contact delta (clamped to 50 through 20000 counts) and 80% of the median upper
delta (capped at 30000 counts), truncated to integers. It rejects insufficient noise margins and a
ceiling that overlaps representative contact. Every sampled contact must reach the threshold
and stay strictly below the ceiling against any sampled unloaded baseline, for either polarity.
These formulas do not establish a mechanically safe
force.

After [Local AI setup](local-ai.md), start the Mac coordinator and confirm the configured robot ID. The helper defaults to the coordinator at `http://127.0.0.1:8765`. Use the generated private `config/local.env` and the coordinator’s operator token (`DESK_ROBOT_API_TOKEN` by default), not the model tool token. Keep the wheels and servos physically unpowered during hand-applied force sampling; logic and ADC power must remain stable.

From the repository root, enter `code/`. Use your existing private per-unit calibration JSON. If starting with the unmeasured example, copy it to `config/local.calibration.json` without overwriting any prior measurements:

```bash
cd code
cp -n config/calibration.example.json config/local.calibration.json
uv run --no-sync --env-file config/local.env python scripts/calibrate_jaw_fsr.py \
  --url http://127.0.0.1:8765 --token-env DESK_ROBOT_API_TOKEN \
  --calibration config/local.calibration.json --robot robot-01
```

If you changed the coordinator port or operator token environment name, pass the matching `--url` or `--token-env`. The token file must be private; do not put token values in commands or commit them. The script requires a single nonzero WROOM boot identity across all three phases, fresh valid jaw samples and distinct forward conversion sequences; a reboot or clipped ADC requires a new trial.

It creates a **new** `<input-stem>.jaw_candidate.json` file (such as `config/local.calibration.jaw_candidate.json`, ignored by Git), preserves any valid integer `grip_step_deg` (`1`–`4`, defaulting to `4` only if absent), never overwrites the input or an earlier candidate, explicitly removes `pickup_floor_clearance_mm` (force-only sampling does not measure motion and cannot inherit prior clearance), and always leaves `measured=false`. Review results and satisfy the [independent review requirement](pickup-and-two-robots.md) with fresh evidence of a positive, finite lower bound for the loaded sweep after desk, assembly, and measurement tolerances (an old value, a flag flip, or geometry alone is never sufficient), alongside camera homography, actual horn travel, and lifting tests before changing `measured`. Independently qualify the WROOM mounted jaw baseline, sign, exclusive closing limit and measured endpoints; this candidate does not set those firmware limits. No code can prove safe squeezing of candy, keys or fingers without the physical jaw and force response.

The tool **does not move the servo**, open the charger or grant motor permissions. The operator keeps the mechanism stationary while sampling the pressure pad. Source is original code reusing the repo's existing force ADC validator; no extra third-party driver is added.
