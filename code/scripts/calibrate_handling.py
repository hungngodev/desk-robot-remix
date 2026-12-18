"""Fit candidate MPU6050 handling thresholds from real labeled WROOM samples.

Read-only analysis using the canonical desk_robot.handling raw scaling and
xioTechnologies/Fusion-style stationary gravity baseline. This does not
authorize motors, modify firmware, certify a physical rig or replace a
temperature/axis-mount calibration. Do not use simulated data for release.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

from desk_robot.handling import (
    GYRO_COUNTS_PER_DPS,
    MAX_IMU_GAP_MS,
    gravity_reference,
    raw_mpu6050,
    trial_low_g_counter,
)
from desk_robot.json_strict import (
    is_finite_number,
    make_nonfinite_rejector,
    make_unique_pairs_hook,
)

_unique_handling_trial_fields = make_unique_pairs_hook("Duplicate handling trial JSON field: ")
_reject_nonfinite_handling_json = make_nonfinite_rejector(
    "Nonfinite handling trial JSON constant: ",
)


def load_trial_rows(path: Path) -> list[dict]:
    """Read a bounded, complete JSONL capture without discarding corrupt rows."""
    with path.open("rb") as stream:
        payload = stream.read(300001)
    if len(payload) > 300000:
        raise ValueError("Oversized handling trial log")
    if not payload or not payload.endswith(b"\n"):
        raise ValueError("Incomplete handling trial log")
    records = []
    for row in payload.decode("utf-8").split("\n")[:-1]:
        if not row.strip():
            raise ValueError("Blank handling trial record")
        record = json.loads(
            row, object_pairs_hook=_unique_handling_trial_fields,
            parse_constant=_reject_nonfinite_handling_json,
        )
        if not isinstance(record, dict):
            raise ValueError("Handling trial record must be an object")
        records.append(record)
    return records


class _TrialError(ValueError):
    """The supplied trial is unsuitable for analysis."""


def analyze(records: list[dict]) -> dict:
    """Require real independent WROOM acquisitions from one mounted unit."""
    if not isinstance(records, list) or not 16 <= len(records) <= 500:
        raise _TrialError("Need 16..500 actual labeled independent MPU6050 samples")
    groups: dict[str, list[tuple[tuple[float, ...], tuple[float, ...]]]] = {
        "upright": [], "tilted": [], "shaking": [],
    }
    boot_id = firmware = mount = robot_id = None
    last_sample = last_time = None
    previous_low_g_seq = None
    first_sample = first_time = None
    for index, record in enumerate(records):
        if (not isinstance(record, dict)
                or type(record.get("label")) is not str
                or record["label"] not in groups):
            raise _TrialError("Use upright, tilted or shaking measured labels")
        observed = record.get("time_monotonic_s")
        if not is_finite_number(observed) or observed < 0:
            raise _TrialError("Require monotonic physical acquisition time")
        body = record.get("body")
        # Legacy operator logs may omit transport timing; newer captures
        # preserve it so offline analysis enforces the live freshness budget.
        decoded = raw_mpu6050(
            body, request_elapsed_ms=record.get("request_elapsed_ms", 0.0),
        )
        if decoded is None:
            raise _TrialError("Each frame needs fresh stationary WROOM MPU6050 evidence")
        observed_robot = body.get("robot_id")
        if "robot_id" in body and (
            type(observed_robot) is not str
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", observed_robot)
        ):
            raise _TrialError("Invalid measured-trial robot identity")
        if first_sample is None:
            robot_id = observed_robot
        elif observed_robot != robot_id:
            raise _TrialError("Do not mix robot identities or unidentified trials")
        imu = body["imu"]
        try:
            seq = trial_low_g_counter(imu)
        except ValueError as exc:
            raise _TrialError(str(exc)) from exc
        if last_sample is not None and seq != previous_low_g_seq:
            raise _TrialError("Native low-g status changed during handling trial")
        previous_low_g_seq = seq
        if boot_id is None:
            boot_id = imu["boot_id"]
        if imu["boot_id"] != boot_id:
            raise _TrialError("Do not mix WROOM boot identities")
        stamp = imu["sample_ms"]
        if last_time is not None:
            if observed <= last_time or stamp == last_sample:
                raise _TrialError("No repeated, reversed or stale IMU conversions")
            if stamp < last_sample:
                # Legitimate near-0xffffffff rollover in same boot context
                is_rollover = (last_sample >= 0xffff0000 and stamp <= 0xffff
                               and ((stamp - last_sample) & 0xffffffff) < 0x7fffffff)
                if not is_rollover:
                    raise _TrialError("No repeated, reversed or stale IMU conversions")
            elif stamp - last_sample > 0x7fffffff:
                # Replay of a pre-wrap packet arriving after rollover
                raise _TrialError("No repeated, reversed or stale IMU conversions")
        # Device uptime and Mac receipt clocks have different origins, but
        # source acquisition cannot advance by minutes during milliseconds
        # of host observation. Compare cumulative progress, not individual
        # pairs, so repeated small clock jumps cannot evade this check.
        if first_sample is not None:
            source_elapsed_ms = (stamp - first_sample) & 0xffffffff
            host_elapsed_ms = (observed - first_time) * 1000.0
            if source_elapsed_ms > host_elapsed_ms * 1.001 + 3000:
                raise _TrialError(
                    "WROOM acquisition clock outpaced host receipt time"
                )
        else:
            first_sample, first_time = stamp, observed
        if record["label"] == "upright" and groups["upright"] and (
            records[index - 1]["label"] != "upright"
            or observed - last_time > MAX_IMU_GAP_MS / 1000
            or ((stamp - last_sample) & 0xffffffff) > MAX_IMU_GAP_MS
        ):
            raise _TrialError("Capture upright samples in one continuous window")
        last_time, last_sample = observed, stamp
        for name, old in (("firmware_commit", firmware), ("mount_id", mount)):
            value = record.get(name)
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= 128:
                raise _TrialError(f"Missing measured-trial provenance {name}")
            if old is not None and value != old:
                raise _TrialError("Do not combine firmware builds or IMU mount geometry")
        firmware = record["firmware_commit"]
        mount = record["mount_id"]
        accel = decoded[0]
        # The runtime HandlingGate refuses implausible accelerations even
        # with otherwise valid raw bytes. Calibration must be at least as
        # strict as the consumer it proposes to tune.
        if not 0.5 <= math.hypot(*accel) <= 3.5:
            raise _TrialError("Implausible MPU6050 acceleration in trial log")
        gyro = tuple(raw / GYRO_COUNTS_PER_DPS for raw in imu["gyro"])
        groups[record["label"]].append((accel, gyro))

    if any(len(groups[label]) < count for label, count in (
            ("upright", 8), ("tilted", 4), ("shaking", 4))):
        raise _TrialError("Need at least 8 upright, 4 tilted and 4 shaking trials")
    upright = groups["upright"]
    # The normal baseline is calibrated only while roughly 1g and quiet,
    # rather than learning an intentionally inverted or moving pose.
    if any(not 0.91 <= math.hypot(*acc) <= 1.09
           or math.hypot(*gyro) > 7 for acc, gyro in upright):
        raise _TrialError("Upright reference is not stationary and near 1g")
    baseline = gravity_reference([acc for acc, _ in upright])
    if baseline is None:
        raise _TrialError("Upright reference has conflicting gravity vectors")
    bias = tuple(sum(gyro[i] for _, gyro in upright) / len(upright)
                 for i in range(3))
    if any(abs(gyro[i] - bias[i]) > 1.0
           for _, gyro in upright for i in range(3)):
        raise _TrialError("Gyroscope offset is not stationary across baseline")

    def rotation(gyro: tuple[float, ...]) -> float:
        return math.hypot(*(value - center for value, center
                            in zip(gyro, bias, strict=True)))

    def angle(acc: tuple[float, ...]) -> float:
        magnitude = math.hypot(*acc)
        dot = sum(a * b for a, b in zip(acc, baseline, strict=True)) / magnitude
        return math.degrees(math.acos(max(-1.0, min(1.0, dot))))

    normal_angles = [angle(acc) for acc, _ in upright]
    tilted = groups["tilted"]
    if any(not 0.75 <= math.hypot(*acc) <= 1.25 or rotation(gyro) > 70
           for acc, gyro in tilted):
        raise _TrialError("Tilt trials contain dynamic acceleration or gyro motion")
    tilt_angles = [angle(acc) for acc, _ in tilted]
    min_tilt = min(tilt_angles)
    max_normal = max(normal_angles)
    tilt_choice = max(25.0, (max_normal + min_tilt) / 2)
    if min_tilt - max_normal < 10 or not 25 <= tilt_choice <= 75 or (
            tilt_choice > min_tilt - 5):
        raise _TrialError("Measured upright and tilted angles do not separate")

    shake_records = groups["shaking"]
    if any(rotation(gyro) < 50 for _, gyro in shake_records):
        raise _TrialError("Shake must contain actual gyro motion")
    shake_deviations = [
        abs(math.hypot(*acc) - 1.0) * 1000
        for acc, _ in shake_records
    ]
    normal_deviations = [
        abs(math.hypot(*acc) - 1.0) * 1000
        for acc, _ in upright
    ]
    lower = min(shake_deviations)
    upper = max(normal_deviations)
    shake_choice = max(300.0, (lower + upper) / 2)
    if lower - upper < 100 or not 300 <= shake_choice <= 1400 or (
            shake_choice > lower - 50):
        raise _TrialError("Measured normal and shaken acceleration do not separate")
    return {
        "robot_id": robot_id,
        "firmware_commit": firmware,
        "mount_id": mount,
        "wroom_boot_id": boot_id,
        "sample_counts": {name: len(group) for name, group in groups.items()},
        "samples_with_request_elapsed_ms": sum("request_elapsed_ms" in row for row in records),
        "gyro_bias_dps": [round(v, 3) for v in bias],
        "tilt_threshold_deg_candidate": round(tilt_choice, 2),
        "shake_delta_mg_candidate": round(shake_choice),
        "normal_tilt_max_deg": round(max_normal, 2),
        "positive_tilt_min_deg": round(min_tilt, 2),
        "normal_accel_deviation_max_mg": round(upper),
        "positive_shake_deviation_min_mg": round(lower),
        "physical_measurements_operator_supplied_not_attested": True,
        "calibrated": False,  # Candidate fit is not independent physical attestation.
        "thresholds_physically_qualified": False,
        "motor_authorization": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, epilog="Invalid logs exit with status 2 and no candidate JSON.",
    )
    parser.add_argument("jsonl", type=Path)
    args = parser.parse_args()
    try:
        if not args.jsonl.is_file() or args.jsonl.stat().st_size > 300000:
            parser.error("Missing or oversized handling trial log")
        records = load_trial_rows(args.jsonl)
    except OSError:
        parser.error("Cannot read handling trial log")
    except UnicodeDecodeError:
        parser.error("Expected a UTF-8 handling trial log")
    except json.JSONDecodeError:
        parser.error("Invalid JSON in handling trial log")
    except ValueError as exc:
        # Strict decoder diagnostics can include a field from the supplied log.
        parser.error(str(exc).partition(":")[0])

    try:
        report = analyze(records)
    except _TrialError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
