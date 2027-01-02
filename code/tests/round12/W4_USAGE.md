# Round 12 W4: manual probes

These files are not named `test_*.py` intentionally: execute separately rather than
adding expected baseline failures to normal CI. No production source changes.
Run with the locked Python 3.11 dev+Lab environment, a C++11 compiler, and the
existing headless EGL/Mesa renderer from the Lab job. From the repository code
directory:

```sh
sh tests/round12/run_w4.sh "$(mktemp -d)"
```

The script uses `PYTHONPATH=tests:laptop/src:scripts`, no pytest plugin autoload
except asyncio, no bytecode/cache, a disposable home/tmp and a bounded renderer.
Logs and host binary are kept outside the tracked source directory. No hardware,
network, model inference, or installation. Baseline `d38096cc279665b5fb2019cc87660a3e2575c609`:

- Host phase transitions and ideal, **synthetic** mirrored encoder/gyro inputs:
  spin +/-306 mrad, arc +/-68 mrad, straight/reverse +/-15 mm and 0 yaw.
  Opposite synthetic gyro is rejected at 100 ms. This does not qualify wheel
  wiring, fitted odometry, traction, or an actual gyro.
- Paired virtual spin and arc: 16 failures, 10 passes (straight, reverse and
  stale frame controls), both renderers and translated/rotated starts. Virtual
  turn and independent marker centroid reverse the firmware nominal convention.
  Stale replay rejected, fresh post-motion JPEG accepted.
- Boundaries: 2 failures, 7 passes. Real parsed AUX at identical world time
  advances optional jaw sequence (no new conversion); same-frame MuJoCo duplicate
  detections both project, then one point disappears from tool Recall. Controls
  cover clock reset/boot, independent floor instruments, contradictory
  dock diagnostic and guarded motion, destination preview vs execution for key
  and candy, and one-object Recall. Virtual CHG is modeled, not a measured pin.
- Destination execution rejects the extra field despite visible item/landmark
  and Motion permission: no carry or placed-delivery capability established.
  No physical acceptance claim.
